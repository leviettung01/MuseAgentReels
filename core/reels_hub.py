import asyncio
import json
import pathlib
import random
import re
import threading
import time
import urllib.parse
from typing import Any

from .config import DATA_DIR, HOST, PORT, load_settings, push_log, save_settings
from .store import STORE


class ReelsUploadHub:
    """
    100% Browser-Based Facebook Reels Auto-Upload Coordinator & Local Scheduler.
    - Stores schedules locally in SQLite (`publish_queue`); NEVER uses Facebook Graph API
      or Facebook's native bulk Schedule button (prevents reach drop & lets us comment the
      affiliate link immediately once the live Reel URL is published).
    - Dispatches commands over local WebSocket (`ws://127.0.0.1:18630/ws/fb-extension`) to
      lightweight MV3 Chrome Extension worker(s) running inside the user's real Chrome profile(s).
    - Guarantees strictly 1 active upload per Chrome profile + randomized cooldown & jitter.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loop: asyncio.AbstractEventLoop | None = None
        # profile_key (lower) -> client info dict
        self._clients: dict[str, dict[str, Any]] = {}
        # profile_key (lower) -> earliest unix ts next upload can start
        self._next_allowed: dict[str, float] = {}
        # pending scan futures: req_id -> asyncio/threading Event + result
        self._scan_waiters: dict[str, dict[str, Any]] = {}
        self._stop_ev = threading.Event()
        self._sched_thread: threading.Thread | None = None
        self._last_tick: int = 0
        self._last_dispatch_msg: str = ""
        self._last_scan_debug: dict[str, Any] = {}
        self._last_scan_preview: dict[str, Any] | None = None
        self._scan_state: dict[str, Any] = {
            "running": False,
            "profile_name": "",
            "driver": "",
            "stage": "idle",
            "message": "",
            "percent": 0,
            "started_at": 0,
            "updated_at": 0,
            "req_id": "",
            "error": "",
        }

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        if loop is not None:
            self._loop = loop
        if self._sched_thread and self._sched_thread.is_alive():
            return
        self._stop_ev.clear()
        self._sched_thread = threading.Thread(target=self._scheduler_loop, daemon=True, name="reels-scheduler")
        self._sched_thread.start()
        push_log("Reels Local Scheduler đã khởi chạy (100% trình duyệt via Chrome Extension).", "info", "reels")

    def stop(self) -> None:
        self._stop_ev.set()

    # ---------------- Extension Client Registry ----------------
    def register_client(self, profile_name: str, ws: Any, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        pname = str(profile_name or "VIA_01").strip() or "VIA_01"
        key = pname.lower()
        now = int(time.time())
        with self._lock:
            entry = {
                "key": key,
                "profile_name": pname,
                "ws": ws,
                "connected_at": now,
                "last_seen": now,
                "busy": False,
                "current_task_id": "",
                "fb_user_name": str((meta or {}).get("fb_user_name") or ""),
                "fb_user_id": str((meta or {}).get("fb_user_id") or ""),
                "ext_version": str((meta or {}).get("ext_version") or "1.0.0"),
            }
            self._clients[key] = entry
        push_log(f"Chrome Extension Up Reels đã kết nối: {pname}", "info", "reels")
        return self._public_client(entry)

    def unregister_client(self, profile_name: str, ws: Any) -> None:
        key = str(profile_name or "VIA_01").strip().lower()
        with self._lock:
            cur = self._clients.get(key)
            if cur and cur.get("ws") is ws:
                tid = cur.get("current_task_id")
                del self._clients[key]
                push_log(f"Chrome Extension Up Reels ngắt kết nối: {cur['profile_name']}", "warn", "reels")
                if tid:
                    item = STORE.get_queue_item(tid)
                    if item and item.get("status") in ("dispatching", "uploading", "commenting"):
                        STORE.update_queue_item(tid, {
                            "status": "failed",
                            "stage_msg": "Extension ngắt kết nối giữa chừng",
                            "error": f"Chrome profile '{cur['profile_name']}' ngắt kết nối khi đang xử lý.",
                        })

    @staticmethod
    def _public_client(c: dict[str, Any]) -> dict[str, Any]:
        return {
            "profile_name": c["profile_name"],
            "connected_at": c["connected_at"],
            "last_seen": c["last_seen"],
            "busy": bool(c["busy"]),
            "current_task_id": c["current_task_id"],
            "fb_user_name": c["fb_user_name"],
            "fb_user_id": c["fb_user_id"],
            "ext_version": c["ext_version"],
        }

    def list_clients(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._public_client(c) for c in self._clients.values()]

    def _resolve_client_key_locked(self, desired_profile: str) -> str | None:
        dk = str(desired_profile or "").strip().lower()
        if dk and dk in self._clients:
            return dk
        # Fallback if item has default/empty profile and at least 1 client is online
        if dk in ("", "default", "chrome", "via_01") and self._clients:
            return next(iter(self._clients.keys()))
        # Single-client fallback when only 1 Chrome extension is attached
        if len(self._clients) == 1:
            return next(iter(self._clients.keys()))
        return None

    def _send_json_threadsafe(self, ws: Any, payload: dict[str, Any]) -> bool:
        if not self._loop or self._loop.is_closed():
            return False
        try:
            fut = asyncio.run_coroutine_threadsafe(ws.send_text(json.dumps(payload, ensure_ascii=False)), self._loop)
            fut.result(timeout=8.0)
            return True
        except Exception as exc:
            push_log(f"Lỗi gửi lệnh tới Chrome Extension: {exc}", "warn", "reels")
            return False

    # ---------------- Incoming Extension Messages ----------------
    def handle_message(self, profile_name: str, msg: dict[str, Any]) -> None:
        key = str(profile_name or "VIA_01").strip().lower()
        mtype = str(msg.get("type") or "").strip()
        now = int(time.time())
        with self._lock:
            c = self._clients.get(key)
            if c:
                c["last_seen"] = now
                if msg.get("fb_user_name"):
                    c["fb_user_name"] = str(msg["fb_user_name"])
                if msg.get("fb_user_id"):
                    c["fb_user_id"] = str(msg["fb_user_id"])
                if msg.get("ext_version"):
                    c["ext_version"] = str(msg["ext_version"])

        if mtype in ("hello", "heartbeat", "pong"):
            return

        if mtype == "task_progress":
            tid = str(msg.get("task_id") or "").strip()
            stage = str(msg.get("stage") or "uploading").strip()
            detail = str(msg.get("message") or stage).strip()
            st_map = {
                "opening_page": "dispatching",
                "verifying_page": "dispatching",
                "uploading_video": "uploading",
                "typing_caption": "uploading",
                "toggling_ai_label": "uploading",
                "clicking_publish": "uploading",
                "waiting_reel_url": "uploading",
                "commenting_link": "commenting",
            }
            STORE.update_queue_item(tid, {"status": st_map.get(stage, "uploading"), "stage_msg": detail[:240]})
            push_log(f"[Reels][{tid}] {detail}", "info", "reels")
            return

        if mtype == "task_done":
            tid = str(msg.get("task_id") or "").strip()
            post_url = str(msg.get("post_url") or "").strip()
            cmt_status = str(msg.get("comment_status") or ("skipped" if not msg.get("commented") else "posted")).strip()
            dry_run = bool(msg.get("dry_run", False))
            item = STORE.get_queue_item(tid)
            if dry_run:
                snaps = msg.get("dom_snapshots")
                if isinstance(snaps, list) and snaps:
                    try:
                        (DATA_DIR / "last_dry_run_dom.json").write_text(
                            json.dumps(
                                {
                                    "task_id": tid,
                                    "page_name": (item or {}).get("page_name", ""),
                                    "ai_label_toggled": bool(msg.get("ai_label_toggled")),
                                    "publish_btn_text": str(msg.get("publish_btn_text") or ""),
                                    "captured_at": now,
                                    "snapshots": snaps,
                                },
                                ensure_ascii=False,
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                    except Exception:
                        pass
                STORE.update_queue_item(tid, {
                    "status": "pending",
                    "stage_msg": f"Dry-run OK (đã dừng trước nút Đăng) · {msg.get('message', '')}"[:240],
                    "error": "",
                })
                push_log(f"[Reels][{tid}] Dry-run thành công trên {profile_name}!", "info", "reels")
            else:
                post_verified = bool(msg.get("post_verified", False))
                STORE.update_queue_item(tid, {
                    "status": "published",
                    "stage_msg": "Đã đăng thành công" + (" (đã xác minh Page)" if post_verified else "") + (" & đã comment link" if cmt_status == "posted" else ""),
                    "post_url": post_url,
                    "post_verified": 1 if post_verified else 0,
                    "comment_status": cmt_status,
                    "error": "",
                    "published_at": now,
                })
                if item:
                    ctype = str(item.get("content_type") or "reel")
                    STORE.record_publish_log({
                        "page_id": item["page_id"],
                        "page_name": item["page_name"],
                        "job_id": item.get("job_id", ""),
                        "video_path": item["video_path"],
                        "video_filename": item["video_filename"],
                        "caption": item.get("caption", ""),
                        "post_url": post_url,
                        "platform": "facebook_reels" if ctype == "reel" else f"facebook_{ctype}",
                        "status": "published",
                        "notes": f"queue={tid}; type={ctype}; mode={item.get('publish_mode')}; comment={cmt_status}; verified={post_verified}",
                    })
                push_log(f"[Reels][{tid}] ĐÃ ĐĂNG {item['page_name'] if item else ''} → {post_url or '(đang xử lý URL)'}", "info", "reels")
            self._release_client_with_cooldown(key)
            return

        if mtype == "task_error":
            tid = str(msg.get("task_id") or "").strip()
            err_msg = str(msg.get("error") or "Lỗi không xác định từ Chrome Extension").strip()
            retryable = bool(msg.get("retryable", True)) and ("WRONG_PAGE_GUARD" not in err_msg)
            item = STORE.get_queue_item(tid)
            if bool(msg.get("dry_run", False)) and msg.get("dom_snapshots"):
                try:
                    (DATA_DIR / "last_dry_run_dom.json").write_text(
                        json.dumps({"task_id": tid, "error": err_msg, "captured_at": now, "snapshots": msg.get("dom_snapshots")}, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception:
                    pass
            if item:
                att = int(item.get("attempts") or 0) + 1
                max_att = int(item.get("max_attempts") or 3)
                if retryable and att < max_att and not bool(msg.get("dry_run", False)):
                    next_ts = now + 300
                    STORE.update_queue_item(tid, {
                        "status": "pending",
                        "attempts": att,
                        "scheduled_at": next_ts,
                        "stage_msg": f"Lỗi lần {att}/{max_att}, tự thử lại sau 5 phút",
                        "error": err_msg[:400],
                    })
                else:
                    STORE.update_queue_item(tid, {
                        "status": "failed",
                        "attempts": att,
                        "stage_msg": "Thất bại — kiểm tra lỗi & bấm Thử lại",
                        "error": err_msg[:400],
                    })
            push_log(f"[Reels][{tid}] LỖI ({profile_name}): {err_msg[:220]}", "error", "reels")
            self._release_client_with_cooldown(key, short=True)
            return

        if mtype == "scan_progress":
            self._set_scan_state(
                running=True,
                profile_name=profile_name,
                driver="extension",
                stage=str(msg.get("stage") or "scanning"),
                message=str(msg.get("message") or "Đang quét Fanpage..."),
                percent=int(msg.get("percent") or 20),
                req_id=str(msg.get("req_id") or ""),
            )
            return

        if mtype == "scan_pages_result":
            req_id = str(msg.get("req_id") or "").strip()
            pages_raw = msg.get("pages") or []
            err = str(msg.get("error") or "").strip()
            dbg = msg.get("debug") or {}
            groups_summary = msg.get("groups_summary") or []
            warnings = list(msg.get("warnings") or [])
            scanner_ver = str(msg.get("scanner_version") or dbg.get("scanner_version") or "1.0")
            self._last_scan_debug = {"ts": now, "profile_name": profile_name, "scanner_version": scanner_ver, "debug": dbg, "raw_count": len(pages_raw)}

            with self._lock:
                waiter = self._scan_waiters.get(req_id)
                should_commit = bool(waiter and waiter.get("commit"))

            if err:
                res: dict[str, Any] = {"ok": False, "error": err, "count": 0, "debug": dbg}
                self._set_scan_state(running=False, stage="error", message=f"Lỗi quét Page: {err}", percent=0, error=err)
                push_log(f"Lỗi quét Page từ '{profile_name}': {err}", "error", "reels")
            else:
                preview = self.merge_and_classify_scan_results(
                    pages_raw if isinstance(pages_raw, list) else [],
                    groups_summary=groups_summary,
                    warnings=warnings,
                    debug=dbg,
                    profile_name=profile_name,
                    scanner_version=scanner_ver,
                    driver="extension",
                )
                self._last_scan_preview = preview
                sm = preview["summary"]
                self._set_scan_state(
                    running=False,
                    stage="done",
                    message=f"Quét xong {sm['total_candidates']} ứng viên ({sm['matched_both']} khớp 2 nguồn). Đang mở bảng duyệt...",
                    percent=100,
                    error="",
                )
                if should_commit and scanner_ver == "2.0":
                    # Explicit commit requested by API caller — only commit 2-source matched Pages with IDs
                    auto_items = [c for c in preview["candidates"] if c.get("recommended")]
                    commit_res = STORE.bulk_upsert_fb_pages(auto_items, selected_default=False, profile_name=profile_name)
                    res = {"ok": True, "committed": True, "preview": preview, "debug": dbg, **commit_res}
                    push_log(
                        f"Đã quét & lưu {commit_res['total_processed']} Page khớp 2 nguồn từ '{profile_name}' (+{commit_res['created']} mới).",
                        "info",
                        "reels",
                    )
                else:
                    res = {"ok": True, "committed": False, "preview_ready": True, "preview": preview, "debug": dbg}
                    push_log(
                        f"Quét xong (v{scanner_ver}) từ '{profile_name}': {sm['total_candidates']} ứng viên "
                        f"({sm['matched_both']} khớp 2 nguồn, {sm['single_your_pages'] + sm['single_mbs']} cần duyệt tay). "
                        f"Chưa ghi DB — mở Studio để xác nhận nhập.",
                        "info",
                        "reels",
                    )
            with self._lock:
                waiter = self._scan_waiters.get(req_id)
                if waiter:
                    waiter["result"] = res
                    waiter["event"].set()
            return

        if mtype in ("selector_health_result", "sync_metrics_result", "sync_inbox_result", "inbox_reply_result", "spy_fb_page_result"):
            req_id = str(msg.get("req_id") or "").strip()
            with self._lock:
                waiter = self._scan_waiters.get(req_id)
                if waiter:
                    waiter["result"] = msg
                    waiter["event"].set()
            return

    def _release_client_with_cooldown(self, key: str, short: bool = False) -> None:
        st = load_settings()
        cmin = max(15, int(st.get("reels_cooldown_min_sec") or 90))
        cmax = max(cmin, int(st.get("reels_cooldown_max_sec") or 180))
        wait_s = random.randint(25, 45) if short else random.randint(cmin, cmax)
        with self._lock:
            c = self._clients.get(key)
            if c:
                c["busy"] = False
                c["current_task_id"] = ""
            self._next_allowed[key] = time.time() + wait_s

    # ---------------- Dispatch Commands ----------------
    def _build_publish_payload(self, item: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
        st = load_settings()
        dmin = max(5, int(st.get("reels_comment_delay_min_sec") or 15))
        dmax = max(dmin, int(st.get("reels_comment_delay_max_sec") or 40))
        page = STORE.get_fb_page(item["page_id"]) or {}
        ctype = str(item.get("content_type") or "reel")
        vp = str(item.get("video_path") or "")
        mpaths = item.get("media_paths") or []
        if isinstance(mpaths, str):
            try:
                mpaths = json.loads(mpaths)
            except Exception:
                mpaths = []
        if not mpaths and vp:
            mpaths = [vp]
        import mimetypes
        media_files = []
        for mp in mpaths:
            mps = str(mp or "").strip()
            if not mps:
                continue
            mime, _ = mimetypes.guess_type(mps)
            media_files.append({
                "filename": pathlib.Path(mps).name,
                "download_url": f"http://{HOST}:{PORT}/api/v1/file?path={urllib.parse.quote(mps, safe='')}",
                "mime": mime or ("video/mp4" if ctype in ("reel", "feed_video") else "image/jpeg"),
            })
        dl_url = media_files[0]["download_url"] if media_files else ""
        group_url = ""
        gid = str(item.get("group_id") or "").strip()
        if gid:
            try:
                from .inbox_groups import get_fb_group
                grp = get_fb_group(gid)
                if grp:
                    group_url = grp.get("group_url") or ""
            except Exception:
                pass
        return {
            "type": "publish_reel",
            "task_id": item["id"],
            "dry_run": bool(dry_run),
            "content_type": ctype,
            "page_id": item["page_id"],
            "fb_page_id": str(item.get("fb_page_id") or page.get("fb_page_id") or ""),
            "mbs_asset_id": str(item.get("mbs_asset_id") or page.get("mbs_asset_id") or ""),
            "bm_id": str(item.get("bm_id") or page.get("bm_id") or ""),
            "page_name": str(item.get("page_name") or page.get("page_name") or ""),
            "page_url": str(page.get("page_url") or ""),
            "meta_business_url": str(page.get("meta_business_url") or ""),
            "group_id": gid,
            "group_url": group_url,
            "publish_mode": str(item.get("publish_mode") or page.get("publish_mode") or "mbs"),
            "video_path": vp,
            "video_filename": str(item.get("video_filename") or (pathlib.Path(vp).name if vp else ctype)),
            "video_download_url": dl_url,
            "media_files": media_files,
            "caption": str(item.get("caption") or ""),
            "comment_text": str(item.get("comment_text") or ""),
            "mark_ai_generated": bool(item.get("mark_ai_generated")),
            "comment_delay_sec": random.randint(dmin, dmax),
            "typing_min_ms": 35,
            "typing_max_ms": 95,
        }

    def dispatch_now(self, queue_id: str, dry_run: bool = False, profile_override: str = "") -> dict[str, Any]:
        item = STORE.get_queue_item(queue_id)
        if not item:
            raise ValueError(f"Không tìm thấy mục hàng đợi: {queue_id}")
        target_page = STORE.get_fb_page(str(item.get("page_id") or ""))
        if target_page and str(target_page.get("status") or "active").lower() == "blocked":
            STORE.update_queue_item(queue_id, {
                "status": "cancelled",
                "stage_msg": "Đã hủy: Page bị chặn đăng vĩnh viễn",
                "error": f"Page '{target_page['page_name']}' đang ở trạng thái chặn đăng vĩnh viễn.",
            })
            raise ValueError(f"Page '{target_page['page_name']}' đang bị chặn đăng vĩnh viễn.")
        ctype = str(item.get("content_type") or "reel")
        mpaths = item.get("media_paths") or ([item["video_path"]] if item.get("video_path") else [])
        if ctype not in ("feed_text", "group_post") and not mpaths:
            raise ValueError(f"Bài loại '{ctype}' cần ít nhất 1 file media.")
        for mp in mpaths:
            if mp and not pathlib.Path(mp).is_file():
                STORE.update_queue_item(queue_id, {"status": "failed", "error": f"Không tìm thấy file media: {mp}"})
                raise ValueError(f"Không tìm thấy file media trên ổ đĩa: {mp}")
        want_prof = profile_override or item.get("profile_name") or "VIA_01"
        # Auto-route to direct CDP driver (chrome_cdp / gpm_api / adspower_api) when configured!
        from .fb_via_manager import FB_VIA_MANAGER
        cdp_addr, opened_by_us, auto_close = FB_VIA_MANAGER.ensure_cdp_for_task(want_prof)
        if cdp_addr:
            payload = self._build_publish_payload(item, dry_run=dry_run)
            now = int(time.time())
            STORE.update_queue_item(queue_id, {"status": "dispatching", "stage_msg": f"Đang chạy qua CDP ({want_prof})" + (" (DRY-RUN)" if dry_run else ""), "started_at": now, "error": ""})
            def _run_cdp():
                try:
                    from .fb_cdp_driver import cdp_publish_post
                    res = cdp_publish_post(cdp_addr, payload)
                    self.handle_message(want_prof, {"type": "task_done", "task_id": queue_id, **res})
                except Exception as exc:
                    self.handle_message(want_prof, {"type": "task_error", "task_id": queue_id, "error": str(exc), "dry_run": dry_run})
                finally:
                    if auto_close and opened_by_us and not dry_run:
                        FB_VIA_MANAGER.close_profile(want_prof)
            threading.Thread(target=_run_cdp, daemon=True, name=f"cdp-pub-{queue_id}").start()
            return {"ok": True, "task_id": queue_id, "profile_name": want_prof, "driver": "cdp", "dry_run": dry_run}

        with self._lock:
            ckey = self._resolve_client_key_locked(want_prof)
            if not ckey:
                raise RuntimeError(f"Chưa có Chrome Extension nào kết nối cho profile '{want_prof}'. Hãy cài & mở fb_reels_extension trên Chrome.")
            client = self._clients[ckey]
            if client["busy"]:
                raise RuntimeError(f"Chrome '{client['profile_name']}' đang bận xử lý task {client['current_task_id']}.")
            ws = client["ws"]
            client["busy"] = True
            client["current_task_id"] = queue_id
            pname_used = client["profile_name"]

        payload = self._build_publish_payload(item, dry_run=dry_run)
        now = int(time.time())
        STORE.update_queue_item(queue_id, {
            "status": "dispatching",
            "stage_msg": f"Đang gửi tới Chrome '{pname_used}'" + (" (DRY-RUN)" if dry_run else ""),
            "started_at": now,
            "error": "",
        })
        ok = self._send_json_threadsafe(ws, payload)
        if not ok:
            self._release_client_with_cooldown(ckey, short=True)
            STORE.update_queue_item(queue_id, {"status": "failed", "error": "Không gửi được WebSocket tới Extension."})
            raise RuntimeError("Không gửi được lệnh tới Chrome Extension.")
        self._last_dispatch_msg = f"Đã gửi {item['video_filename']} → {item['page_name']} ({pname_used})"
        return {"ok": True, "task_id": queue_id, "profile_name": pname_used, "dry_run": dry_run}

    def merge_and_classify_scan_results(
        self,
        raw_pages: list[dict[str, Any]],
        groups_summary: list[dict[str, Any]] | None = None,
        warnings: list[str] | None = None,
        debug: dict[str, Any] | None = None,
        profile_name: str = "",
        scanner_version: str = "2.0",
        driver: str = "extension",
    ) -> dict[str, Any]:
        """Canonical 2-source union (your_pages identity + MBS switcher BM grouping).
        NEVER writes to SQLite. Prevents substring cross-merges (e.g. 'Shop A' vs 'Shop B (Shop A)').
        """
        norm = STORE._norm_page_name
        strip_p = STORE._strip_page_paren
        van_of = STORE._vanity_from_url

        warn_list = list(warnings or [])
        if scanner_version != "2.0":
            warn_list.insert(
                0,
                f"Extension đang chạy bộ quét cũ (v{scanner_version}). Hãy vào chrome://extensions bấm Reload lên v1.4.0 để dùng Page Scanner v2.0 chống quét rác!",
            )

        yp_rows: list[dict[str, Any]] = []
        mbs_rows: list[dict[str, Any]] = []
        for raw in raw_pages or []:
            if not isinstance(raw, dict):
                continue
            pname = str(raw.get("page_name") or "").strip()
            nk = norm(pname)
            if not pname or len(pname) < 2 or len(pname) > 120 or nk in STORE._JUNK_FB_PAGE_NAMES:
                continue
            srcs = {str(s).strip() for s in (raw.get("sources") or []) if str(s).strip()}
            if not srcs:
                srcs = {"legacy"}
            item = {
                "page_name": pname,
                "base_name": str(raw.get("base_name") or strip_p(pname)).strip(),
                "fb_page_id": str(raw.get("fb_page_id") or "").strip(),
                "mbs_asset_id": str(raw.get("mbs_asset_id") or "").strip(),
                "bm_id": str(raw.get("bm_id") or "").strip(),
                "bm_name": str(raw.get("bm_name") or "").strip(),
                "account_owner": str(raw.get("account_owner") or "").strip(),
                "is_bm": bool(raw.get("is_bm") or raw.get("bm_id") or raw.get("bm_name")),
                "page_url": str(raw.get("page_url") or "").strip(),
                "vanity_slug": str(raw.get("vanity_slug") or van_of(raw.get("page_url") or "")).strip().lower(),
                "has_instagram": bool(raw.get("has_instagram")),
                "id_source": str(raw.get("id_source") or "").strip(),
                "sources": srcs,
            }
            if "your_pages" in srcs or ("legacy" in srcs and item["page_url"]):
                yp_rows.append(item)
            else:
                mbs_rows.append(item)

        # Pass 1: Deduplicate your_pages entries (strongest identity source)
        merged: list[dict[str, Any]] = []
        by_aid: dict[str, dict[str, Any]] = {}
        by_fid: dict[str, dict[str, Any]] = {}
        by_van: dict[str, dict[str, Any]] = {}
        by_name: dict[str, dict[str, Any]] = {}
        base_counts: dict[str, int] = {}
        by_base: dict[str, dict[str, Any]] = {}

        def _index_rec(rec: dict[str, Any]) -> None:
            if rec["mbs_asset_id"]:
                by_aid[rec["mbs_asset_id"]] = rec
            if rec["fb_page_id"]:
                by_fid[rec["fb_page_id"]] = rec
            if rec["vanity_slug"]:
                by_van[rec["vanity_slug"]] = rec
            nk = norm(rec["page_name"])
            if nk:
                by_name[nk] = rec

        def _merge_into(dst: dict[str, Any], src: dict[str, Any]) -> None:
            dst["sources"].update(src["sources"])
            # Preserve your_pages IDs/URL over weaker mbs_json_exact guess
            if src["mbs_asset_id"] and not dst["mbs_asset_id"]:
                dst["mbs_asset_id"] = src["mbs_asset_id"]
                if src["id_source"]:
                    dst["id_source"] = src["id_source"]
            if src["fb_page_id"] and not dst["fb_page_id"]:
                dst["fb_page_id"] = src["fb_page_id"]
            if src["bm_id"] and not dst["bm_id"]:
                dst["bm_id"] = src["bm_id"]
            if src["bm_name"] and not dst["bm_name"]:
                dst["bm_name"] = src["bm_name"]
            if src["account_owner"] and not dst["account_owner"]:
                dst["account_owner"] = src["account_owner"]
            if src["is_bm"]:
                dst["is_bm"] = True
            if src["has_instagram"]:
                dst["has_instagram"] = True
            if src["vanity_slug"] and not dst["vanity_slug"]:
                dst["vanity_slug"] = src["vanity_slug"]
                dst["page_url"] = src["page_url"]
            elif src["page_url"] and not dst["page_url"]:
                dst["page_url"] = src["page_url"]
            # Keep cleaner MBS display name if it lacks trailing parenthetical and matches base_name
            if "mbs_switcher" in src["sources"] and src["page_name"] and "(" in dst["page_name"] and "(" not in src["page_name"]:
                if norm(src["page_name"]) == norm(strip_p(dst["page_name"])):
                    dst["page_name"] = src["page_name"]
            _index_rec(dst)

        for r in yp_rows:
            nk = norm(r["page_name"])
            ex = (
                (by_aid.get(r["mbs_asset_id"]) if r["mbs_asset_id"] else None)
                or (by_fid.get(r["fb_page_id"]) if r["fb_page_id"] else None)
                or (by_van.get(r["vanity_slug"]) if r["vanity_slug"] else None)
                or by_name.get(nk)
            )
            if ex:
                _merge_into(ex, r)
            else:
                merged.append(r)
                _index_rec(r)

        # Build unique base_name index ONLY (never collide two pages sharing the same base_name)
        for rec in merged:
            bk = norm(strip_p(rec["page_name"]))
            if bk:
                base_counts[bk] = base_counts.get(bk, 0) + 1
                by_base[bk] = rec
        for bk, cnt in list(base_counts.items()):
            if cnt > 1:
                by_base.pop(bk, None)

        # Pass 2: Attach MBS Switcher entries (BM grouping + IG badge + Task Access Pages)
        for r in mbs_rows:
            nk = norm(r["page_name"])
            bk = norm(strip_p(r["page_name"]))
            ex = (
                (by_aid.get(r["mbs_asset_id"]) if r["mbs_asset_id"] else None)
                or (by_fid.get(r["fb_page_id"]) if r["fb_page_id"] else None)
                or by_name.get(nk)
                or (by_base.get(bk) if bk else None)
            )
            if ex:
                _merge_into(ex, r)
            else:
                merged.append(r)
                _index_rec(r)
                if bk and base_counts.get(bk, 0) == 0:
                    base_counts[bk] = 1
                    by_base[bk] = r

        # Pass 3: Cross-reference existing DB & build preview candidates
        existing_all = STORE.list_fb_pages()
        ex_aid = {str(p.get("mbs_asset_id") or "").strip(): p for p in existing_all if p.get("mbs_asset_id")}
        ex_fid = {str(p.get("fb_page_id") or "").strip(): p for p in existing_all if p.get("fb_page_id")}
        ex_van = {van_of(p.get("page_url") or ""): p for p in existing_all if van_of(p.get("page_url") or "")}
        ex_nm = {norm(p.get("page_name") or ""): p for p in existing_all if p.get("page_name")}

        candidates: list[dict[str, Any]] = []
        matched_both = 0
        single_yp = 0
        single_mbs = 0
        already_in_db = 0
        missing_ids = 0

        for idx, rec in enumerate(merged):
            srcs = sorted(rec["sources"])
            has_yp = "your_pages" in rec["sources"]
            has_mbs = "mbs_switcher" in rec["sources"]
            has_id = bool(rec["mbs_asset_id"] or rec["fb_page_id"])
            if has_yp and has_mbs:
                match_level = "both"
                matched_both += 1
            elif has_yp:
                match_level = "single_your_pages"
                single_yp += 1
            elif has_mbs:
                match_level = "single_mbs"
                single_mbs += 1
            else:
                match_level = "legacy"

            ex = (
                (ex_aid.get(rec["mbs_asset_id"]) if rec["mbs_asset_id"] else None)
                or (ex_fid.get(rec["fb_page_id"]) if rec["fb_page_id"] else None)
                or (ex_van.get(rec["vanity_slug"]) if rec["vanity_slug"] else None)
                or ex_nm.get(norm(rec["page_name"]))
            )
            if ex:
                already_in_db += 1
                # Inherit already-known verified IDs/URLs if missing in a single-source scan
                if not rec["mbs_asset_id"] and ex.get("mbs_asset_id"):
                    rec["mbs_asset_id"] = str(ex["mbs_asset_id"])
                if not rec["fb_page_id"] and ex.get("fb_page_id"):
                    rec["fb_page_id"] = str(ex["fb_page_id"])
                if not rec["bm_id"] and ex.get("bm_id"):
                    rec["bm_id"] = str(ex["bm_id"])
                if not rec["page_url"] and ex.get("page_url"):
                    rec["page_url"] = str(ex["page_url"])
                    rec["vanity_slug"] = van_of(rec["page_url"])
                has_id = bool(rec["mbs_asset_id"] or rec["fb_page_id"])

            if not has_id:
                missing_ids += 1

            eff_aid = rec["mbs_asset_id"] or rec["fb_page_id"]
            mbs_url = (
                f"https://business.facebook.com/latest/home?asset_id={eff_aid}" + (f"&business_id={rec['bm_id']}" if rec["bm_id"] else "")
                if eff_aid
                else ""
            )
            if not rec["page_url"] and eff_aid:
                rec["page_url"] = f"https://www.facebook.com/{rec['fb_page_id'] or eff_aid}"

            is_blocked = bool(ex and str(ex.get("status") or "active").lower() == "blocked")
            # Auto-recommend ONLY 2-source matched Pages with a valid ID (1-source & blocked left unchecked!)
            recommended = bool(scanner_version == "2.0" and match_level == "both" and has_id and not is_blocked)
            candidates.append({
                "key": f"cand_{idx}_{eff_aid or rec['vanity_slug'] or norm(rec['page_name'])}",
                "page_name": rec["page_name"],
                "fb_page_id": rec["fb_page_id"],
                "mbs_asset_id": rec["mbs_asset_id"],
                "bm_id": rec["bm_id"],
                "bm_name": rec["bm_name"],
                "account_owner": rec["account_owner"],
                "is_bm": rec["is_bm"],
                "page_url": rec["page_url"],
                "vanity_slug": rec["vanity_slug"],
                "meta_business_url": mbs_url,
                "has_instagram": rec["has_instagram"],
                "scan_sources": srcs,
                "id_source": rec["id_source"],
                "match_level": match_level,
                "recommended": recommended,
                "is_blocked": is_blocked,
                "missing_ids": not has_id,
                "already_in_db": bool(ex),
                "existing_page_id": ex["id"] if ex else "",
                "existing_selected": bool(ex["selected"]) if ex else False,
                "publish_verified": str((ex or {}).get("publish_verified") or "unknown"),
                "profile_name": str((ex or {}).get("profile_name") or profile_name or "VIA_01"),
            })

        # Sort: both -> single_your_pages -> single_mbs -> legacy, then already_in_db, then name
        order = {"both": 0, "single_your_pages": 1, "single_mbs": 2, "legacy": 3}
        candidates.sort(key=lambda c: (order.get(c["match_level"], 9), 0 if c["already_in_db"] else 1, norm(c["page_name"])))

        return {
            "ts": int(time.time()),
            "profile_name": profile_name,
            "driver": driver,
            "scanner_version": scanner_version,
            "candidates": candidates,
            "groups_summary": list(groups_summary or []),
            "warnings": warn_list,
            "debug": debug or {},
            "summary": {
                "total_candidates": len(candidates),
                "matched_both": matched_both,
                "single_your_pages": single_yp,
                "single_mbs": single_mbs,
                "already_in_db": already_in_db,
                "new_count": max(0, len(candidates) - already_in_db),
                "missing_ids": missing_ids,
                "raw_count": len(raw_pages or []),
            },
        }

    def _set_scan_state(self, **kwargs: Any) -> None:
        now = int(time.time())
        with self._lock:
            if kwargs.get("running") and not self._scan_state.get("running"):
                self._scan_state["started_at"] = now
            self._scan_state.update(kwargs)
            self._scan_state["updated_at"] = now

    def get_scan_state(self) -> dict[str, Any]:
        with self._lock:
            st = dict(self._scan_state)
        if st.get("running") and st.get("started_at"):
            st["elapsed_sec"] = max(0, int(time.time()) - int(st["started_at"]))
            # Guard against stale running flag (> 4 min)
            if st["elapsed_sec"] > 240:
                st["running"] = False
                st["stage"] = "timeout"
        else:
            st["elapsed_sec"] = 0
        st["has_preview"] = self._last_scan_preview is not None
        st["preview_count"] = len((self._last_scan_preview or {}).get("candidates") or [])
        return st

    def get_last_scan_preview(self) -> dict[str, Any] | None:
        return self._last_scan_preview

    def commit_scan_preview(self, pages: list[dict[str, Any]], profile_name: str = "", select_new: bool = False) -> dict[str, Any]:
        """Explicitly persist only the user-confirmed Pages from the Staging Preview modal."""
        cleaned: list[dict[str, Any]] = []
        skipped_no_id = 0
        for p in pages or []:
            if not isinstance(p, dict):
                continue
            pname = str(p.get("page_name") or "").strip()
            fid = str(p.get("fb_page_id") or "").strip()
            aid = str(p.get("mbs_asset_id") or "").strip()
            if not pname:
                continue
            if not fid and not aid:
                skipped_no_id += 1
                continue
            rec: dict[str, Any] = {
                "page_name": pname,
                "fb_page_id": fid,
                "mbs_asset_id": aid,
                "bm_id": str(p.get("bm_id") or "").strip(),
                "bm_name": str(p.get("bm_name") or "").strip(),
                "page_url": str(p.get("page_url") or "").strip(),
                "vanity_slug": str(p.get("vanity_slug") or "").strip(),
                "meta_business_url": str(p.get("meta_business_url") or "").strip(),
                "has_instagram": bool(p.get("has_instagram")),
                "scan_sources": p.get("scan_sources") or [],
            }
            if p.get("profile_name"):
                rec["profile_name"] = str(p["profile_name"]).strip()
            if p.get("selected") is not None:
                rec["selected"] = bool(p["selected"])
            cleaned.append(rec)
        res = STORE.bulk_upsert_fb_pages(cleaned, selected_default=bool(select_new), profile_name=profile_name)
        res["skipped_no_id"] = skipped_no_id
        push_log(
            f"Đã xác nhận nhập {res['total_processed']} Fanpage (+{res['created']} mới, bỏ {skipped_no_id} thiếu ID).",
            "info",
            "reels",
        )
        return res

    def request_scan_pages(self, profile_name: str = "", timeout: float = 140.0, commit: bool = False) -> dict[str, Any]:
        if profile_name:
            from .fb_via_manager import FB_VIA_MANAGER
            cdp_addr, opened_by_us, auto_close = FB_VIA_MANAGER.ensure_cdp_for_task(profile_name)
            if cdp_addr:
                self._set_scan_state(running=True, profile_name=profile_name, driver="cdp", stage="starting", message=f"Đang mở trình duyệt sạch '{profile_name}' để quét...", percent=8, error="")
                try:
                    from .fb_cdp_driver import cdp_scan_pages
                    def _on_prog(stage: str, message: str, percent: int) -> None:
                        self._set_scan_state(running=True, profile_name=profile_name, driver="cdp", stage=stage, message=message, percent=percent)
                    raw = cdp_scan_pages(cdp_addr, on_progress=_on_prog)
                    preview = self.merge_and_classify_scan_results(
                        raw.get("pages") or [],
                        groups_summary=raw.get("groups_summary") or [],
                        warnings=raw.get("warnings") or [],
                        debug=raw.get("debug") or {},
                        profile_name=profile_name,
                        scanner_version=str(raw.get("scanner_version") or "2.0"),
                        driver="cdp",
                    )
                    self._last_scan_preview = preview
                    self._last_scan_debug = {"ts": int(time.time()), "profile_name": profile_name, "debug": raw.get("debug") or {}, "raw_count": len(raw.get("pages") or [])}
                    sm = preview["summary"]
                    self._set_scan_state(running=False, stage="done", message=f"Quét xong {sm['total_candidates']} ứng viên ({sm['matched_both']} khớp 2 nguồn).", percent=100, error="")
                    if commit:
                        auto_items = [c for c in preview["candidates"] if c.get("recommended")]
                        cres = STORE.bulk_upsert_fb_pages(auto_items, selected_default=False, profile_name=profile_name)
                        return {"ok": True, "profile_name": profile_name, "driver": "cdp", "committed": True, "preview": preview, **cres}
                    return {"ok": True, "profile_name": profile_name, "driver": "cdp", "committed": False, "preview_ready": True, "preview": preview}
                except Exception as exc:
                    self._set_scan_state(running=False, stage="error", message=f"Lỗi quét CDP: {exc}", percent=0, error=str(exc))
                    raise
                finally:
                    if auto_close and opened_by_us:
                        FB_VIA_MANAGER.close_profile(profile_name)
        req_id = f"scan_{int(time.time()*1000)}_{random.randint(100,999)}"
        ev = threading.Event()
        with self._lock:
            ckey = self._resolve_client_key_locked(profile_name)
            if not ckey:
                raise RuntimeError("Chưa có Chrome Extension nào kết nối (hoặc hãy chọn 1 profile Chrome sạch trong danh sách bên cạnh).")
            client = self._clients[ckey]
            ws = client["ws"]
            pname_used = client["profile_name"]
            self._scan_waiters[req_id] = {"event": ev, "result": None, "commit": bool(commit)}
        self._set_scan_state(running=True, profile_name=pname_used, driver="extension", stage="starting", message=f"Đang gửi lệnh quét tới Chrome '{pname_used}'...", percent=10, req_id=req_id, error="")
        if not self._send_json_threadsafe(ws, {"type": "scan_pages", "req_id": req_id}):
            with self._lock:
                self._scan_waiters.pop(req_id, None)
            self._set_scan_state(running=False, stage="error", message="Không gửi được lệnh quét tới Extension.", percent=0, error="WS send failed")
            raise RuntimeError("Không gửi được lệnh quét Page tới Extension.")
        done = ev.wait(timeout=timeout)
        with self._lock:
            waiter = self._scan_waiters.pop(req_id, None) or {}
        if not done or waiter.get("result") is None:
            return {"ok": True, "async": True, "req_id": req_id, "profile_name": pname_used, "message": "Đã gửi lệnh quét v2.0 tới Chrome; khi xong hãy bấm 'Xem kết quả quét' để duyệt trước khi lưu."}
        return {"profile_name": pname_used, **waiter["result"]}

    def _request_ext_rpc(self, msg_type: str, payload: dict[str, Any], profile_name: str = "", timeout: float = 75.0) -> dict[str, Any]:
        req_id = f"rpc_{int(time.time()*1000)}_{random.randint(100,999)}"
        ev = threading.Event()
        with self._lock:
            ckey = self._resolve_client_key_locked(profile_name)
            if not ckey:
                raise RuntimeError("Chưa có Chrome Extension nào kết nối. Hãy mở Chrome và bật Muse Auto Upload.")
            client = self._clients[ckey]
            ws = client["ws"]
            pname_used = client["profile_name"]
            self._scan_waiters[req_id] = {"event": ev, "result": None}
        if not self._send_json_threadsafe(ws, {"type": msg_type, "req_id": req_id, **payload}):
            with self._lock:
                self._scan_waiters.pop(req_id, None)
            raise RuntimeError(f"Không gửi được lệnh '{msg_type}' tới Chrome Extension.")
        done = ev.wait(timeout=timeout)
        with self._lock:
            waiter = self._scan_waiters.pop(req_id, None) or {}
        if not done or waiter.get("result") is None:
            raise RuntimeError(f"Timeout chờ Chrome Extension phản hồi '{msg_type}' ({int(timeout)}s). Hãy đảm bảo extension đã cập nhật v1.3.0.")
        res = dict(waiter["result"])
        res["profile_name"] = pname_used
        if res.get("error"):
            raise RuntimeError(str(res["error"]))
        return res

    def request_selector_health(self, page_id: str = "", profile_name: str = "", timeout: float = 70.0) -> dict[str, Any]:
        page = STORE.get_fb_page(page_id) if page_id else (STORE.list_fb_pages() or [None])[0]
        if not page:
            raise ValueError("Chưa có Fanpage nào trong sổ để kiểm tra selector.")
        prof = profile_name or page.get("profile_name") or ""
        from .fb_via_manager import FB_VIA_MANAGER
        cdp_addr, opened_by_us, auto_close = FB_VIA_MANAGER.ensure_cdp_for_task(prof) if prof else ("", False, False)
        if cdp_addr:
            try:
                from .fb_cdp_driver import cdp_selector_health
                res = cdp_selector_health(cdp_addr, page["page_name"], page.get("mbs_asset_id") or page.get("fb_page_id") or "", page.get("bm_id") or "")
            finally:
                if auto_close and opened_by_us:
                    FB_VIA_MANAGER.close_profile(prof)
        else:
            res = self._request_ext_rpc(
                "selector_health",
                {
                    "page_name": page["page_name"],
                    "mbs_asset_id": page.get("mbs_asset_id") or page.get("fb_page_id") or "",
                    "bm_id": page.get("bm_id") or "",
                },
                profile_name=prof,
                timeout=timeout,
            )
        broken = res.get("broken") or []
        try:
            ver_state = "verified" if not broken else "failed"
            STORE.upsert_fb_page({
                **page,
                "id": page["id"],
                "publish_verified": ver_state,
                "publish_verified_at": int(time.time()),
            })
            res["publish_verified"] = ver_state
        except Exception:
            pass
        if broken:
            try:
                from .agent_bridge import AGENT_BRIDGE
                AGENT_BRIDGE.send(
                    sender="anti",
                    recipient="all",
                    thread_id="fb_debug",
                    kind="report",
                    subject=f"Cảnh báo selector_health: {len(broken)} mục lệch",
                    body="Extension phát hiện selector MBS có thể đã đổi: " + ", ".join(broken),
                    data=res,
                )
            except Exception:
                pass
        return res

    def request_sync_metrics(self, page_id: str, limit: int = 25, profile_name: str = "", timeout: float = 95.0) -> dict[str, Any]:
        from .analytics_spy import upsert_post_metrics
        page = STORE.get_fb_page(page_id)
        if not page:
            raise ValueError(f"Không tìm thấy Page: {page_id}")
        aid = page.get("mbs_asset_id") or page.get("fb_page_id") or ""
        if not aid:
            raise ValueError("Page chưa có mbs_asset_id để mở published_posts.")
        prof = profile_name or page.get("profile_name") or ""
        from .fb_via_manager import FB_VIA_MANAGER
        cdp_addr, opened_by_us, auto_close = FB_VIA_MANAGER.ensure_cdp_for_task(prof) if prof else ("", False, False)
        if cdp_addr:
            try:
                from .fb_cdp_driver import cdp_sync_metrics
                res = cdp_sync_metrics(cdp_addr, aid, page.get("bm_id") or "", int(limit or 25))
            finally:
                if auto_close and opened_by_us:
                    FB_VIA_MANAGER.close_profile(prof)
        else:
            res = self._request_ext_rpc(
                "sync_metrics",
                {"page_name": page["page_name"], "mbs_asset_id": aid, "bm_id": page.get("bm_id") or "", "limit": int(limit or 25)},
                profile_name=prof,
                timeout=timeout,
            )
        saved = upsert_post_metrics(page["id"], res.get("rows") or [], source="extension")
        return {**saved, "columns_detected": res.get("columns") or []}

    def request_sync_inbox(self, page_id: str, limit: int = 25, profile_name: str = "", timeout: float = 95.0) -> dict[str, Any]:
        from .inbox_groups import upsert_inbox_threads
        page = STORE.get_fb_page(page_id)
        if not page:
            raise ValueError(f"Không tìm thấy Page: {page_id}")
        aid = page.get("mbs_asset_id") or page.get("fb_page_id") or ""
        if not aid:
            raise ValueError("Page chưa có mbs_asset_id để mở MBS Inbox.")
        res = self._request_ext_rpc(
            "sync_inbox",
            {"page_name": page["page_name"], "mbs_asset_id": aid, "bm_id": page.get("bm_id") or "", "limit": int(limit or 25)},
            profile_name=profile_name or page.get("profile_name") or "",
            timeout=timeout,
        )
        return upsert_inbox_threads(page["id"], res.get("items") or [])

    def dispatch_inbox_reply(self, thread_id: str, profile_name: str = "", timeout: float = 60.0) -> dict[str, Any]:
        from .inbox_groups import can_send_reply_for_page, get_inbox_thread, mark_inbox_sent, update_inbox_thread
        th = get_inbox_thread(thread_id)
        if not th:
            raise ValueError(f"Không tìm thấy hội thoại inbox: {thread_id}")
        reply_text = str(th.get("resolved_reply") or th.get("draft_reply") or "").strip()
        if not reply_text:
            raise ValueError("Chưa có nội dung trả lời nháp để gửi.")
        allowed, used, cap = can_send_reply_for_page(th["page_id"])
        if not allowed:
            raise RuntimeError(f"Đã đạt giới hạn an toàn {used}/{cap} lượt trả lời hôm nay cho {th['page_name']}.")
        page = STORE.get_fb_page(th["page_id"]) or {}
        update_inbox_thread(thread_id, status="approved")
        try:
            res = self._request_ext_rpc(
                "send_inbox_reply",
                {
                    "page_name": page.get("page_name") or th["page_name"],
                    "mbs_asset_id": page.get("mbs_asset_id") or page.get("fb_page_id") or "",
                    "bm_id": page.get("bm_id") or "",
                    "sender_name": th.get("sender_name") or "",
                    "message_text": th.get("message_text") or "",
                    "channel": th.get("channel") or "comment",
                    "reply_text": reply_text,
                },
                profile_name=profile_name or page.get("profile_name") or "",
                timeout=timeout,
            )
            mark_inbox_sent(thread_id, True)
            return {"ok": True, "thread_id": thread_id, "used_today": used + 1, "daily_cap": cap, **res}
        except Exception as exc:
            mark_inbox_sent(thread_id, False, str(exc))
            raise

    def request_spy_fb_page(self, raw_url: str, mode: str = "reels", limit: int = 20, profile_name: str = "", timeout: float = 95.0) -> dict[str, Any]:
        from .fb_spy import normalize_fb_spy_url, save_spy_posts
        from .fb_via_manager import FB_VIA_MANAGER
        url = normalize_fb_spy_url(raw_url, mode=mode)
        lim = max(5, min(30, int(limit or 20)))
        prof = str(profile_name or load_settings().get("spy_profile_name") or "").strip()
        cdp_addr, opened_by_us, auto_close = FB_VIA_MANAGER.ensure_cdp_for_task(prof) if prof else ("", False, False)
        if cdp_addr:
            try:
                from .fb_cdp_driver import cdp_spy_fb_page
                res = cdp_spy_fb_page(cdp_addr, url, lim)
            finally:
                if auto_close and opened_by_us:
                    FB_VIA_MANAGER.close_profile(prof)
        else:
            res = self._request_ext_rpc("spy_fb_page", {"target_url": url, "limit": lim}, profile_name=prof, timeout=timeout)
        if not res.get("ok") and res.get("error"):
            raise RuntimeError(str(res["error"]))
        saved = save_spy_posts(res.get("source_page_url") or url, res.get("source_page_name") or url, res.get("posts") or [], spy_profile=prof or "default")
        return {**saved, "url": url, "driver": "cdp" if cdp_addr else "extension"}

    def get_scan_coverage_report(self) -> dict[str, Any]:
        pages = STORE.list_fb_pages()
        return {
            "ok": True,
            "total_pages": len(pages),
            "selected_pages": sum(1 for p in pages if p.get("selected")),
            "with_fb_page_id": sum(1 for p in pages if p.get("fb_page_id")),
            "with_mbs_asset_id": sum(1 for p in pages if p.get("mbs_asset_id")),
            "with_bm_id": sum(1 for p in pages if p.get("bm_id")),
            "with_ai_label_enabled": sum(1 for p in pages if p.get("mark_ai_generated")),
            "verified_publish_pages": sum(1 for p in pages if p.get("publish_verified") == "verified"),
            "has_pending_preview": self._last_scan_preview is not None,
            "missing_mbs_asset_id": [p["page_name"] for p in pages if not p.get("mbs_asset_id")],
            "last_scan": self._last_scan_debug,
        }

    # ---------------- Scheduler Loop & Status ----------------
    def set_scheduler(self, enabled: bool | None = None, **kwargs: Any) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if enabled is not None:
            patch["reels_scheduler_enabled"] = bool(enabled)
        for k in (
            "reels_cooldown_min_sec", "reels_cooldown_max_sec", "reels_jitter_max_sec",
            "reels_comment_delay_min_sec", "reels_comment_delay_max_sec", "reels_dedupe_scope",
            "link_custom_domain", "fb_graph_read_token", "meta_ad_library_token", "inbox_max_replies_per_page_day",
            "spy_profile_name", "gpm_api_base", "adspower_api_base",
            "shopee_affiliate_id", "shopee_app_id", "shopee_app_secret", "chocode_shopee_api_key",
        ):
            short_k = k.replace("reels_", "")
            if k in kwargs and kwargs[k] is not None:
                patch[k] = kwargs[k]
            elif short_k in kwargs and kwargs[short_k] is not None:
                patch[k] = kwargs[short_k]
        if patch:
            save_settings(patch)
            if enabled is not None:
                push_log(f"Reels Scheduler đã {'BẬT' if enabled else 'TẮT'}.", "info", "reels")
        return self.status()

    def status(self) -> dict[str, Any]:
        st = load_settings()
        return {
            "scheduler_enabled": bool(st.get("reels_scheduler_enabled", False)),
            "clients": self.list_clients(),
            "clients_online": len(self.list_clients()),
            "summary": STORE.get_publish_queue_summary(),
            "last_tick": self._last_tick,
            "last_dispatch_msg": self._last_dispatch_msg,
            "has_scan_preview": self._last_scan_preview is not None,
            "scan_preview_count": len((self._last_scan_preview or {}).get("candidates") or []),
            "scan_state": self.get_scan_state(),
            "settings": {
                "cooldown_min_sec": int(st.get("reels_cooldown_min_sec") or 90),
                "cooldown_max_sec": int(st.get("reels_cooldown_max_sec") or 180),
                "jitter_max_sec": int(st.get("reels_jitter_max_sec") or 60),
                "comment_delay_min_sec": int(st.get("reels_comment_delay_min_sec") or 15),
                "comment_delay_max_sec": int(st.get("reels_comment_delay_max_sec") or 40),
                "dedupe_scope": str(st.get("reels_dedupe_scope") or "page"),
                "link_custom_domain": str(st.get("link_custom_domain") or ""),
                "inbox_max_replies_per_page_day": int(st.get("inbox_max_replies_per_page_day") or 25),
                "has_graph_read_token": bool(str(st.get("fb_graph_read_token") or "").strip()),
                "has_meta_ad_library_token": bool(str(st.get("meta_ad_library_token") or "").strip()),
                "spy_profile_name": str(st.get("spy_profile_name") or ""),
                "gpm_api_base": str(st.get("gpm_api_base") or "http://127.0.0.1:19995"),
                "adspower_api_base": str(st.get("adspower_api_base") or "http://local.adspower.net:50325"),
                "shopee_affiliate_id": str(st.get("shopee_affiliate_id") or ""),
                "shopee_app_id": str(st.get("shopee_app_id") or ""),
                "has_shopee_app_secret": bool(str(st.get("shopee_app_secret") or "").strip()),
                "has_chocode_shopee_key": bool(str(st.get("chocode_shopee_api_key") or st.get("chocode_api_key") or "").strip()),
            },
        }

    def _scheduler_loop(self) -> None:
        while not self._stop_ev.wait(10.0):
            now = int(time.time())
            self._last_tick = now
            try:
                # 1) Recover stuck tasks (> 12 min without completion)
                for act in STORE.list_publish_queue(status="active", limit=50):
                    upd_at = int(act.get("updated_at") or act.get("started_at") or 0)
                    if upd_at and (now - upd_at) > 720:
                        STORE.update_queue_item(act["id"], {
                            "status": "failed",
                            "stage_msg": "Quá thời gian chờ (12 phút)",
                            "error": "Timeout quá 12 phút không nhận phản hồi từ Chrome Extension.",
                        })
                        with self._lock:
                            for c in self._clients.values():
                                if c.get("current_task_id") == act["id"]:
                                    c["busy"] = False
                                    c["current_task_id"] = ""

                # 2) Dispatch due pending items when scheduler is enabled
                st = load_settings()
                if not st.get("reels_scheduler_enabled", False):
                    continue
                with self._lock:
                    idle_keys = [
                        k for k, c in self._clients.items()
                        if not c["busy"] and time.time() >= self._next_allowed.get(k, 0.0)
                    ]
                if not idle_keys:
                    continue

                due_items = [it for it in STORE.list_publish_queue(status="pending", limit=200) if int(it["scheduled_at"]) <= now]
                if not due_items:
                    continue

                for it in due_items:
                    with self._lock:
                        ckey = self._resolve_client_key_locked(it.get("profile_name") or "")
                        if not ckey or ckey not in idle_keys:
                            continue
                        idle_keys.remove(ckey)
                    try:
                        self.dispatch_now(it["id"], dry_run=False)
                    except Exception as exc:
                        push_log(f"[Reels Scheduler] Bỏ qua {it['id']}: {exc}", "warn", "reels")
                    if not idle_keys:
                        break
            except Exception as exc:
                push_log(f"[Reels Scheduler] Lỗi vòng lặp: {exc}", "error", "reels")


REELS_HUB = ReelsUploadHub()
