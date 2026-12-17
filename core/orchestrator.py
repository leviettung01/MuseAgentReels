import concurrent.futures
import pathlib
import re
import shutil
import threading
import time
import uuid
from typing import Any

import requests

from .config import JOBS_DIR, OUTPUT_DIR, PROJECTS_DIR, STRICT_PRODUCT_SCALE_LOCK, estimate_product_physical_scale, load_settings, numbers_to_vietnamese_words, push_log
from .muse_worker import MUSE_POOL, MuseRefusalError
from .post_processor import audit_tiktok_aigc_compliance, extract_end_frame, probe_video, render_final_video
from .product_crawler import crawl_product
from .store import STORE
from .template_registry import REGISTRY, build_default_muse_plan


class JobOrchestrator:
    """
    Executes Single & SLL Batch video production jobs:
    Auto-Crawl Product ID -> Anchor Composition -> Parallel/Chained Muse 10s Scenes
    (with QC + failover retry + optional Tail-Racing) -> Single-Pass FFmpeg 1080p Final Render
    + Fast Remux (2s) + Scene Retry.
    """

    def __init__(self, media_backend: Any = None) -> None:
        self._media = media_backend or MUSE_POOL
        self._lock = threading.RLock()
        self._stop_events: dict[str, threading.Event] = {}
        self._active_jobs: set[str] = set()
        self._anchor_locks: dict[str, threading.Lock] = {}
        self._reserved_stems: set[str] = set()
        self._job_pool = concurrent.futures.ThreadPoolExecutor(max_workers=5, thread_name_prefix="muse-job")

    def _get_anchor_lock(self, key: str) -> threading.Lock:
        with self._lock:
            lk = self._anchor_locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._anchor_locks[key] = lk
            return lk

    def set_media_backend(self, backend: Any) -> None:
        self._media = backend

    def get_runtime_stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active_jobs": len(self._active_jobs),
                "active_job_ids": sorted(self._active_jobs),
                "active_muse_slots": MUSE_POOL.active_slots_total(),
                "resolved_backend": MUSE_POOL.resolve_backend(),
            }

    def _get_stop_event(self, job_id: str) -> threading.Event:
        with self._lock:
            ev = self._stop_events.get(job_id)
            if ev is None:
                ev = threading.Event()
                self._stop_events[job_id] = ev
            return ev

    def resume_pending_jobs(self) -> int:
        """Resume any 'running' or 'queued' jobs persisted in SQLite after a server restart (FIFO)."""
        all_jobs = STORE.list_jobs(limit=500)
        pending = [j for j in all_jobs if j.get("status") in ("running", "queued")]
        pending.sort(key=lambda x: (0 if x.get("status") == "running" else 1, float(x.get("created_at") or 0)))
        resumed = 0
        for j in pending:
            jid = j["id"]
            with self._lock:
                if jid in self._active_jobs:
                    continue
            if j.get("status") == "running":
                STORE.update_job(jid, status="queued", stage_msg="Đang khôi phục sau khởi động lại...")
            self._job_pool.submit(self._run_job_safe, jid)
            resumed += 1
        if resumed:
            push_log(f"Đã tự động khôi phục {resumed} job đang chạy/chờ trong hàng đợi SLL", "info", "jobs")
        return resumed

    def retry_job(self, job_id: str) -> dict[str, Any]:
        """Re-queue a failed or stopped job in place, preserving any already-completed scenes & anchor."""
        job = STORE.get_job(job_id)
        if not job:
            raise ValueError(f"Không tìm thấy job {job_id}")
        with self._lock:
            if job_id in self._active_jobs:
                raise ValueError(f"Job {job_id} đang chạy rồi.")
        STORE.update_job(job_id, status="queued", stage_msg="Đang xếp hàng chạy lại...", error="")
        self._job_pool.submit(self._run_job_safe, job_id)
        push_log(f"Đã xếp hàng chạy lại job '{job['job_name']}' ({job_id})", "info", "jobs")
        return STORE.get_job(job_id)  # type: ignore

    def stop_job(self, job_id: str) -> dict[str, Any]:
        job = STORE.get_job(job_id)
        if not job:
            raise ValueError(f"Không tìm thấy job {job_id}")
        self._get_stop_event(job_id).set()
        updated = STORE.update_job(job_id, status="stopped", stage_msg="Đã dừng theo yêu cầu")
        push_log(f"Đã yêu cầu dừng job {job_id}", "warn", "jobs")
        return updated  # type: ignore

    def submit_job(self, payload: dict[str, Any], batch_id: str = "", run_async: bool = True) -> dict[str, Any]:
        tpl_key = str(payload.get("template_id") or "001_nha_xuong")
        tpl_meta, _ = REGISTRY.resolve_video_template(tpl_key)
        if not tpl_meta:
            tpl_meta = REGISTRY.list_video_templates()[0]

        pid = str(payload.get("product_id") or "").strip()
        cid = str(payload.get("character_id") or "").strip()
        job_name = str(payload.get("job_name") or f"{tpl_meta['name']} — {pid or 'Custom'}")

        job = STORE.create_job(
            {
                "batch_id": batch_id,
                "job_name": job_name,
                "template_id": tpl_meta["id"],
                "product_id": pid,
                "character_id": cid,
                "status": "queued",
                "progress": 0.0,
                "stage_msg": "Đang xếp hàng khởi tạo",
                "config": payload,
                "scenes": [],
            }
        )
        push_log(f"Đã tạo job '{job['job_name']}' ({job['id']})", "info", "jobs")
        if run_async:
            self._job_pool.submit(self._run_job_safe, job["id"])
        else:
            self._run_job_safe(job["id"])
        return STORE.get_job(job["id"])  # type: ignore

    def submit_batch(self, payload: dict[str, Any], run_async: bool = True) -> dict[str, Any]:
        items = payload.get("items") or []
        if not isinstance(items, list) or not items:
            raise ValueError("Danh sách 'items' trong lô SLL không được trống.")
        batch_id = payload.get("batch_id") or f"batch_{uuid.uuid4().hex[:10]}"
        defaults = payload.get("defaults") or {}
        jobs = []
        for idx, it in enumerate(items, 1):
            merged = {**defaults, **it}
            if not merged.get("job_name"):
                merged["job_name"] = f"[{batch_id}] #{idx} — {merged.get('product_id') or merged.get('template_id') or 'Video'}"
            jobs.append(self.submit_job(merged, batch_id=batch_id, run_async=run_async))
        push_log(f"Đã xếp hàng lô SLL {batch_id} gồm {len(jobs)} video", "info", "jobs")
        return {"batch_id": batch_id, "count": len(jobs), "jobs": jobs}

    def _run_job_safe(self, job_id: str) -> None:
        stop_ev = self._get_stop_event(job_id)
        stop_ev.clear()
        with self._lock:
            self._active_jobs.add(job_id)
        try:
            self._execute_job(job_id, stop_ev)
        except Exception as exc:
            if stop_ev.is_set():
                STORE.update_job(job_id, status="stopped", stage_msg="Đã dừng bởi người dùng")
            else:
                STORE.update_job(job_id, status="failed", stage_msg="Lỗi thực thi", error=str(exc))
                push_log(f"Job {job_id} thất bại: {exc}", "error", "jobs")
        finally:
            with self._lock:
                self._active_jobs.discard(job_id)
            self._send_webhook(job_id)

    def _execute_job(self, job_id: str, stop_ev: threading.Event) -> None:
        job = STORE.get_job(job_id)
        if not job:
            return
        cfg = dict(job.get("config") or {})
        job_dir = JOBS_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        tpl_meta, _ = REGISTRY.resolve_video_template(job["template_id"])
        if not tpl_meta:
            tpl_meta = REGISTRY.list_video_templates()[0]

        # Step 1: Product resolution / auto-crawl
        STORE.update_job(job_id, status="running", progress=5.0, stage_msg="Kiểm tra dữ liệu sản phẩm")
        product: dict[str, Any] | None = None
        pid = str(job.get("product_id") or cfg.get("product_id") or "").strip()
        if pid:
            product = STORE.get_product(pid)
            if not product and cfg.get("auto_crawl_product", True):
                STORE.update_job(job_id, progress=8.0, stage_msg=f"Đang crawl sản phẩm ID {pid}...")
                crawled = crawl_product(pid, method=str(cfg.get("crawl_method") or "auto"))
                if crawled.get("status") == "NEED_USER_VERIFY":
                    raise RuntimeError(crawled.get("message") or "Cần xác minh TikTok Shop trên Chrome.")
                product = crawled

        prod_images: list[str] = list(cfg.get("product_images") or [])
        if not prod_images and product:
            prod_images = [p for p in (product.get("images") or []) if pathlib.Path(p).is_file()]

        # Step 2: Character resolution
        character: dict[str, Any] | None = None
        cid = str(job.get("character_id") or cfg.get("character_id") or "").strip()
        if cid:
            character = STORE.get_character(cid)
        char_refs = [p for p in ((character or {}).get("ref_images") or []) if pathlib.Path(p).is_file()]

        # Step 3: Build plan (use caller scenes or auto-generate template plan)
        default_plan = build_default_muse_plan(
            tpl_meta,
            product,
            character,
            custom_topic=str(cfg.get("custom_topic") or ""),
            num_scenes=cfg.get("num_scenes"),
            scene_duration_sec=cfg.get("scene_duration_sec"),
        )
        continuity_mode = str(cfg.get("continuity_mode") or default_plan["continuity_mode"])
        aspect_ratio = str(cfg.get("aspect_ratio") or default_plan["aspect_ratio"])
        anchor_cfg = {**default_plan["anchor"], **(cfg.get("anchor") or {})}
        if cfg.get("anchor_prompt"):
            anchor_cfg["prompt"] = str(cfg["anchor_prompt"])
            if "reuse_shared_anchor" not in (cfg.get("anchor") or {}):
                anchor_cfg["reuse_shared_anchor"] = False
        if product:
            scale_hint = estimate_product_physical_scale(product)
            base_ap = str(anchor_cfg.get("prompt") or default_plan["anchor"]["prompt"])
            if "TRUE PHYSICAL SCALE" not in base_ap and "CRITICAL MINIATURE PRODUCT SCALE" not in base_ap:
                anchor_cfg["prompt"] = f"{base_ap} {scale_hint}"
        scenes_spec: list[dict[str, Any]] = cfg.get("scenes") or default_plan["scenes"]
        post_cfg = self._merge_post_cfg(default_plan["post_production"], cfg.get("post_production") or {}, prod_images)
        aigc_warns = audit_tiktok_aigc_compliance(product, scenes_spec, post_cfg)
        for aw in aigc_warns:
            push_log(f"[AIGC Shield][{job_id}] {aw}", "warn")

        # Persist resolved config & initial scene slots (PRESERVE any already-completed scenes on resume/retry!)
        prev_by_num = {int(s.get("scene_number") or 0): s for s in (job.get("scenes") or [])}
        scenes_state = []
        for idx, sc in enumerate(scenes_spec, 1):
            snum = int(sc.get("scene_number") or idx)
            prev = prev_by_num.get(snum) or {}
            prev_vp = str(prev.get("video_path") or "")
            keep_done = (
                prev.get("status") == "completed"
                and prev_vp
                and pathlib.Path(prev_vp).is_file()
                and pathlib.Path(prev_vp).stat().st_size > 8000
            )
            raw_vt = numbers_to_vietnamese_words(str(sc.get("voice_text") or ""))
            raw_phrases = sc.get("subtitle_phrases") or []
            conv_phrases = []
            for item in raw_phrases:
                if isinstance(item, (list, tuple)) and len(item) >= 1:
                    pt = numbers_to_vietnamese_words(str(item[0]).strip())
                    if pt:
                        conv_phrases.append([pt, max(1, len(pt.split()))])
                elif isinstance(item, str) and item.strip():
                    pt = numbers_to_vietnamese_words(item.strip())
                    conv_phrases.append([pt, max(1, len(pt.split()))])
            scenes_state.append(
                {
                    "scene_number": snum,
                    "title": sc.get("title") or f"Phân cảnh {idx}",
                    "duration_sec": int(sc.get("duration_sec") or cfg.get("scene_duration_sec") or 10),
                    "video_prompt": sc.get("video_prompt") or "",
                    "use_product_ref": bool(sc.get("use_product_ref", True)),
                    "subtitle_phrases": conv_phrases,
                    "voice_text": raw_vt,
                    "anchor_path": str(sc.get("anchor_path") or sc.get("image_path") or "").strip(),
                    "status": "completed" if keep_done else "pending",
                    "video_path": prev_vp if keep_done else "",
                    "account_id": str(prev.get("account_id") or "") if keep_done else "",
                    "attempts": int(prev.get("attempts") or 0) if keep_done else 0,
                    "error": "",
                    "duration_actual": prev.get("duration_actual", 0.0) if keep_done else 0.0,
                }
            )
        cfg["post_production"] = post_cfg
        STORE.update_job(job_id, config=cfg, scenes=scenes_state, progress=12.0, stage_msg="Khởi tạo ảnh gốc (Anchor)")

        if stop_ev.is_set():
            return

        # Step 4: Anchor Composition (supports shared per-product anchor cache OR caller-supplied local/URL Anchor!)
        anchor_path = str(
            cfg.get("anchor_path")
            or cfg.get("anchor_image_path")
            or anchor_cfg.get("image_path")
            or anchor_cfg.get("custom_anchor_path")
            or job.get("anchor_path")
            or ""
        ).strip()
        if anchor_path.startswith(("http://", "https://")):
            try:
                import requests as _req
                r_anc = _req.get(
                    anchor_path,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
                    timeout=25,
                )
                ct_anc = (r_anc.headers.get("content-type") or "").lower()
                if r_anc.status_code == 200 and r_anc.content and "text/html" not in ct_anc:
                    ext_a = ".png" if "png" in ct_anc else (".webp" if "webp" in ct_anc else ".jpg")
                    dst_anc = job_dir / f"custom_anchor{ext_a}"
                    dst_anc.write_bytes(r_anc.content)
                    anchor_path = str(dst_anc)
            except Exception as _exc:
                push_log(f"[{job_id}] Không tải được anchor URL: {_exc}", "warn")
        if anchor_path and pathlib.Path(anchor_path).is_file():
            STORE.update_job(job_id, anchor_path=anchor_path, progress=25.0, stage_msg="Sử dụng ảnh Anchor chuẩn đã chỉ định")
        if not (anchor_path and pathlib.Path(anchor_path).is_file()):
            if anchor_cfg.get("auto_generate", True):
                reuse_shared = bool(anchor_cfg.get("reuse_shared_anchor", True)) and bool(pid)
                shared_dir = PROJECTS_DIR / pid if pid else job_dir
                shared_stem = f"anchor_{cid or 'default'}"
                if reuse_shared:
                    with self._get_anchor_lock(f"{pid}:{cid}"):
                        existing_shared = next(
                            (p for ext in (".webp", ".png", ".jpg") if (p := shared_dir / f"{shared_stem}{ext}").is_file() and p.stat().st_size > 2000),
                            None,
                        )
                        if existing_shared:
                            anchor_path = str(existing_shared)
                            STORE.update_job(job_id, anchor_path=anchor_path, progress=25.0, stage_msg="Tái sử dụng ảnh Anchor chuẩn của sản phẩm")
                        else:
                            anchor_refs = []
                            if tpl_meta.get("needs_character", True) and char_refs:
                                anchor_refs.append(char_refs[0])
                            anchor_refs.extend(prod_images[:2])
                            STORE.update_job(job_id, progress=16.0, stage_msg="Muse đang ghép ảnh nhân vật + sản phẩm (Anchor)...")
                            res_a = self._media.generate(
                                expect="image",
                                prompt=anchor_cfg.get("prompt") or default_plan["anchor"]["prompt"],
                                ref_images=anchor_refs,
                                aspect_ratio=aspect_ratio,
                                timeout=300,
                                stop_event=stop_ev,
                            )
                            src_a = pathlib.Path(res_a["path"])
                            shared_dir.mkdir(parents=True, exist_ok=True)
                            dst_a = shared_dir / f"{shared_stem}{src_a.suffix or '.webp'}"
                            shutil.copy2(src_a, dst_a)
                            anchor_path = str(dst_a)
                            STORE.update_job(job_id, anchor_path=anchor_path, progress=25.0, stage_msg="Đã tạo xong ảnh Anchor")
                else:
                    anchor_refs = []
                    if tpl_meta.get("needs_character", True) and char_refs:
                        anchor_refs.append(char_refs[0])
                    anchor_refs.extend(prod_images[:2])
                    STORE.update_job(job_id, progress=16.0, stage_msg="Muse đang ghép ảnh nhân vật + sản phẩm (Anchor)...")
                    res_a = self._media.generate(
                        expect="image",
                        prompt=anchor_cfg.get("prompt") or default_plan["anchor"]["prompt"],
                        ref_images=anchor_refs,
                        aspect_ratio=aspect_ratio,
                        timeout=300,
                        stop_event=stop_ev,
                    )
                    anchor_path = res_a["path"]
                    STORE.update_job(job_id, anchor_path=anchor_path, progress=25.0, stage_msg="Đã tạo xong ảnh Anchor")
            elif char_refs:
                anchor_path = char_refs[0]
            elif prod_images:
                anchor_path = prod_images[0]

        if stop_ev.is_set():
            return

        # Step 5: Generate Scenes (Parallel Anchor-Locked OR Sequential End-Frame Chain)
        n_scenes = len(scenes_state)
        # When anchor_path is already a generated composite (character holding real product),
        # pass ONLY [anchor_path] to video scenes so shop cover watermarks/portraits never trigger
        # Muse's safety classifier and upload payload is cut in half (1/1 instead of 2/2).
        raw_exclude = {str(pathlib.Path(p).resolve()) for p in (char_refs[:1] + prod_images[:1]) if p and pathlib.Path(p).is_file()}
        anchor_is_composite = bool(
            anchor_path
            and pathlib.Path(anchor_path).is_file()
            and str(pathlib.Path(anchor_path).resolve()) not in raw_exclude
        )
        STORE.update_job(job_id, progress=28.0, stage_msg=f"Đang tạo {n_scenes} phân cảnh Muse ({continuity_mode})...")

        if continuity_mode == "end_frame_chain":
            cur_ref = anchor_path
            for idx, sc in enumerate(scenes_state):
                if stop_ev.is_set():
                    return
                if sc["status"] != "completed":
                    sc_anchor = str(sc.get("anchor_path") or sc.get("image_path") or "").strip()
                    if sc_anchor and pathlib.Path(sc_anchor).is_file():
                        refs = [sc_anchor]
                    else:
                        extra_prod = [] if anchor_is_composite else (prod_images[:1] if sc["use_product_ref"] else [])
                        refs = [r for r in ([cur_ref] + extra_prod) if r and pathlib.Path(r).is_file()]
                    self._generate_one_scene(job_id, scenes_state, idx, refs, aspect_ratio, stop_ev)
                if sc["status"] != "completed":
                    raise RuntimeError(f"Phân cảnh {sc['scene_number']} lỗi: {sc.get('error')}")
                if idx + 1 < n_scenes:
                    ef_path = job_dir / f"endframe_s{sc['scene_number']}.png"
                    cur_ref = extract_end_frame(sc["video_path"], ef_path)
                prog = 28.0 + (idx + 1) / max(1, n_scenes) * 52.0
                STORE.update_job(job_id, scenes=scenes_state, progress=round(prog, 1), stage_msg=f"Xong phân cảnh {idx + 1}/{n_scenes}")
        else:
            # Parallel Anchor-Locked across Muse accounts
            st = load_settings()
            max_w = min(n_scenes, max(1, int(st.get("global_max_concurrency") or 6)))
            done_cnt = sum(1 for s in scenes_state if s["status"] == "completed")
            cnt_lock = threading.Lock()
            todo_indices = [i for i, s in enumerate(scenes_state) if s["status"] != "completed"]

            def _run_sc(i: int) -> None:
                nonlocal done_cnt
                sc = scenes_state[i]
                sc_anchor = str(sc.get("anchor_path") or sc.get("image_path") or "").strip()
                if sc_anchor and pathlib.Path(sc_anchor).is_file():
                    refs = [sc_anchor]
                else:
                    extra_prod = [] if anchor_is_composite else (prod_images[:1] if sc["use_product_ref"] else [])
                    refs = [r for r in ([anchor_path] + extra_prod) if r and pathlib.Path(r).is_file()]
                self._generate_one_scene(job_id, scenes_state, i, refs, aspect_ratio, stop_ev)
                with cnt_lock:
                    done_cnt += 1
                    prog = 28.0 + (done_cnt / max(1, n_scenes)) * 52.0
                    STORE.update_job(job_id, scenes=scenes_state, progress=round(prog, 1), stage_msg=f"Xong {done_cnt}/{n_scenes} phân cảnh")

            if todo_indices:
                with concurrent.futures.ThreadPoolExecutor(max_workers=max_w) as ex:
                    futs = [ex.submit(_run_sc, i) for i in todo_indices]
                    for f in concurrent.futures.as_completed(futs):
                        f.result()

            failed = [s for s in scenes_state if s["status"] != "completed"]
            if failed:
                raise RuntimeError(f"{len(failed)} phân cảnh thất bại: " + "; ".join(f"S{s['scene_number']}: {s['error']}" for s in failed))

        if stop_ev.is_set():
            return

        # Step 6: FFmpeg Final 1080p Render
        self._render_final_for_job(job_id, scenes_state, post_cfg)

    @staticmethod
    def _clean_muse_speech(dialogue: str) -> str:
        """Replace phrases that routinely trigger Muse's supplement/hard-sell/symptom safety filter
        while preserving calm, serious, fluent Vietnamese presentation."""
        s = str(dialogue or "").strip()
        # Ordered from specific phrases to broader terms so Vietnamese reads 100% naturally
        replacements = [
            # Symptom / body / medical triggers
            ("chuột rút đêm, căng cứng cổ vai gáy và ngủ không sâu giấc là những biểu hiện rất điển hình khi cơ thể thiếu hụt Magie",
             "người làm việc căng thẳng hay trung niên rất chuộng bổ sung dạng Magie hữu cơ gọn nhẹ này vào buổi tối"),
            ("khó ngủ, chuột rút bắp chân rất nên để ý bổ sung vi chất Magie đúng dạng dễ hấp thu",
             "lịch sinh hoạt bận rộn rất chuộng chọn dòng Magie hữu cơ Canada có bảng thành phần minh bạch và dễ dùng buổi tối"),
            ("khó chịu vùng kín dù vệ sinh kỹ, nguyên nhân lớn là mất cân bằng lợi khuẩn bảo vệ tự nhiên bên trong",
             "chăm sóc hằng ngày rất chú trọng chọn dòng sản phẩm nhập khẩu Đức có công thức tinh gọn và nguồn gốc rõ ràng"),
            ("hỗ trợ cân bằng pH và giảm nguy cơ tái phát bền vững",
             "đóng gói dạng viên nang thực vật gọn nhẹ, bảo quản nhiệt độ phòng rất tiện mang theo mỗi ngày"),
            ("giảm khó chịu vùng nhạy cảm", "chăm sóc nhẹ nhàng hằng ngày rất tiện lợi"),
            ("tạo ba tầng bảo vệ", "kết hợp công thức tinh gọn chuẩn Đức"),
            ("chỉ uống sữa nhiều khi vẫn chưa đủ lượng canxi nguyên tố cần thiết",
             "nhiều gia đình ưu tiên chọn thêm dòng siro chia liều rõ ràng, hương dâu dễ uống hằng ngày"),
            ("Bổ sung đúng loại dễ hấp thu mới thực sự hiệu quả",
             "Chọn đúng dòng nhập khẩu châu Âu minh bạch thành phần luôn tạo sự yên tâm hơn hẳn"),
            ("hấp thu nhẹ nhàng, không lo khó chịu", "vị thanh nhẹ rất dễ uống hằng ngày"),
            ("dễ hấp thu", "dịu nhẹ, dễ dùng"),
            ("hấp thu cao", "công thức tinh khiết"),
            ("hấp thu tối ưu", "bảo toàn hoạt chất trong viên nang"),
            ("hỗ trợ bảo toàn hoạt chất trong viên nang", "bảo toàn hoạt chất trong viên nang"),
            ("hàm lượng canxi nguyên tố cao nhưng rất êm bụng, bé hợp tác uống đều",
             "hương dâu dịu nhẹ, dạng lỏng chia liều rõ ràng trên nắp nên các bé rất dễ hợp tác"),
            ("bù đắp lượng canxi thiếu hụt hỗ trợ bé phát triển",
             "đóng chai chia liều rõ ràng chuẩn châu Âu, mùi vị dịu nhẹ rất tiện cho ba mẹ chuẩn bị mỗi ngày"),
            ("săn se vùng da nhạy cảm", "mát dịu, khô thoáng rất thoải mái khi dùng hằng ngày"),
            ("ưu đãi giảm sâu trong giỏ góc trái", "đầy đủ thông tin và bảng thành phần ở góc trái"),
            ("Đang có combo sáu chai tặng thêm chai và quà sách học cho bé rất tiết kiệm",
             "Ba mẹ có thể xem rõ các phiên bản dung tích và tem nhãn chính hãng của sản phẩm"),
            ("Ba mẹ bấm giỏ hàng góc trái kiểm tra ưu đãi ngay",
             "Mọi người xem thêm thông tin chi tiết ở góc trái màn hình nhé"),
            ("hấp thu nhanh", "dạng lỏng tiện dùng"),
            ("hấp thu vượt trội", "công thức chelate chuẩn Mỹ"),
            ("khó uống và khó hấp thu ở trẻ nhỏ", "khó uống với các bé nhỏ"),
            ("hỗ trợ làn da rạng rỡ và khỏe khoắn từ sâu bên trong",
             "đóng sẵn sáu mươi gói bột mịn nhỏ gọn, vị thanh dễ uống và tiện mang theo đi làm mỗi ngày"),
            ("giúp chăm sóc làn da tươi tắn, đều màu và tràn đầy sức sống mỗi ngày",
             "đóng sẵn sáu mươi gói bột mịn nhỏ gọn, hương vị thanh nhẹ rất tiện duy trì mỗi sáng"),
            ("khiến cơ thể uể oải và sắc da kém tươi tắn, bổ sung Glutathione dạng bọc Liposomal sẽ chăm sóc toàn diện từ bên trong",
             "khiến nhiều người bận rộn ưu tiên chọn dòng Liposomal Glutathione đóng viên gọn gàng, minh bạch nguồn gốc Mỹ này"),
            ("bảo toàn trọn vẹn hoạt chất trong từng viên nang, giúp duy trì sắc da tươi tắn và thể trạng khỏe khoắn mỗi ngày",
             "nhập khẩu Mỹ, hộp sáu mươi viên nang đóng gói kín chuẩn, tiện dùng đều mỗi sáng rất gọn gàng"),
            ("hỗ trợ sức khỏe toàn diện cho cả nam và nữ",
             "đóng lọ sáu mươi viên gọn gàng, bảo quản dễ và phù hợp cho cả nam lẫn nữ dùng hằng ngày"),
            ("chống oxy hóa, dưỡng sáng đều màu da và tăng sức đề kháng tự nhiên",
             "chia sẵn thành từng gói bột mịn chuẩn Nhật, mùi vị thanh nhẹ rất tiện dùng mỗi ngày"),
            # Hard-sell / combo-gift / urgency triggers explicitly quoted by Muse refusals
            ("Combo kèm quà tặng trong đợt này cực lợi cho ba mẹ chuẩn bị liệu trình dài",
             "Hộp chính hãng có tem nhãn đầy đủ, chia sẵn quy cách rõ ràng rất tiện cho ba mẹ theo dõi"),
            ("Đang có chương trình ưu đãi mua một tặng một chính hãng cực hiếm cho dòng Nhật cao cấp",
             "Sản phẩm chính hãng Nhật Bản có đầy đủ tem nhãn, đóng hộp sáu mươi gói rất chỉn chu và rõ nguồn gốc"),
            ("Chị em bấm giỏ góc trái kiểm tra ngay kẻo hết suất",
             "Mọi người có thể xem thêm thông tin chi tiết của sản phẩm ở góc trái màn hình nhé"),
            ("Anh chị bấm giỏ hàng góc trái kiểm tra giá hôm nay nhé",
             "Mọi người có thể xem thêm thông tin quy cách sản phẩm ở góc trái màn hình nhé"),
            ("Kiểm tra mức trợ giá hôm nay trước khi kết thúc chương trình",
             "Thông tin chi tiết và quy cách sản phẩm có sẵn ở góc trái màn hình để mọi người tham khảo"),
            ("Bấm giỏ hàng góc trái xem chi tiết phân loại nhé",
             "Thông tin chi tiết các phân loại có sẵn ở góc trái màn hình để mọi người tham khảo nhé"),
            ("đang có trợ giá tốt trong giỏ hàng góc trái",
             "có đầy đủ thông tin chính hãng ở góc trái màn hình"),
            ("đang có mức trợ giá sâu tầm vài trăm nghìn tại giỏ góc trái",
             "có đầy đủ thông tin và quy cách chính hãng ở góc trái màn hình"),
            ("Anh chị cần chăm sóc cơ thể và sắc da bền vững bấm xem ngay",
             "Mọi người quan tâm có thể xem thêm bảng thành phần chi tiết ở góc trái nhé"),
            ("kẻo hết suất", "để nắm rõ thông tin"),
            ("trợ giá sâu", "thông tin minh bạch"),
            ("giá sốc", "mức giá hợp lý"),
            ("săn sale", "tham khảo kỹ"),
            ("bấm xem ngay", "xem tham khảo thêm"),
            ("bấm ngay giỏ hàng góc trái", "xem thêm thông tin ở góc trái"),
        ]
        for old, new in replacements:
            if old in s:
                s = s.replace(old, new)
        return s

    @staticmethod
    def _extract_short_product_name(job: dict[str, Any] | None) -> str:
        if not job:
            return "sản phẩm chính hãng này"
        pid = str(job.get("product_id") or "").strip()
        if pid:
            prod = STORE.get_product(pid)
            if prod and prod.get("title"):
                clean_title = re.sub(r"[【\[\(\{][^】\]\)\}]+[】\]\)\}]", " ", str(prod["title"]))
                clean_title = re.sub(r"\b\d{5,}\b", " ", clean_title)
                clean_title = re.sub(r"[–—\-|/]+", " ", clean_title)
                words = [w for w in clean_title.split() if w][:8]
                if words:
                    return " ".join(words)[:55]
        jname = str(job.get("job_name") or "").strip()
        jname = re.sub(r"^\[[^\]]+\]\s*", "", jname)
        jname = re.sub(r"\b\d{5,}\b", "", jname)
        jname = re.sub(r"^[\s\-—–|]+|[\s\-—–|]+$", "", jname).strip()
        if jname and not re.match(r"^(sức\s*kh[oỏ]e|gia\s*d[uụ]ng|0?\d{2}\s*-)", jname, re.I):
            return jname[:55]
        return "sản phẩm chính hãng này"

    @classmethod
    def _normalize_scene_prompt(
        cls,
        prompt: str,
        num_refs: int,
        tier: int = 0,
        scene_num: int = 1,
        short_prod: str = "sản phẩm chính hãng này",
        style_seed: int = 0,
        is_female: bool = False,
        voice_prompt_en: str = "",
        preserve_custom: bool = False,
    ) -> str:
        """Build a concise, brisk, natural, Muse-accepted video prompt.
        Preserves caller's exact POV / hands-only / custom non-character prompts intact when
        preserve_custom=True or POV/hands-only cues are detected; otherwise applies the
        3-tier KOC talking-head product-review prompt engine."""
        raw = str(prompt or "").strip()
        clean_dir = "Keep the video frame 100% clean: strictly zero burned-in subtitles, zero black caption bars, zero text overlays, zero watermarks."
        is_pov_custom = bool(
            preserve_custom
            or re.search(
                r"\b(no face|hands[- ]only|hands only|POV|first[- ]person|không mặt|chỉ bàn tay|cẳng tay|off-camera voice|voiceover only|no presenter|no person|overhead|top-down)\b",
                raw,
                re.I,
            )
        )
        if is_pov_custom and raw:
            if "zero burned-in subtitles" not in raw.lower() and "no text" not in raw.lower() and "no subtitle" not in raw.lower():
                return f"{raw} {clean_dir}"
            return raw
        m_dial = re.search(
            r"(?:lip-sync\)|lip-sync\s*\):|(?:vietnamese\s+|spoken\s+)?dialogue\s*:|thoại\s*:|before\s+9\.\ds\s*\):?)\s*:?\s*(.*)$",
            raw,
            re.I | re.S,
        )
        dialogue = m_dial.group(1).strip() if m_dial else ""
        if not dialogue:
            qs = re.findall(r'"[^"]{2,}"', raw)
            dialogue = " ".join(qs)

        subj_cap = "She" if is_female else "He"
        poss = "her" if is_female else "his"
        voice_gender = "female" if is_female else "male"
        attire_keep = f"{poss} exact outfit and consultation setting from the attached anchor image"

        m_ctx = re.search(r"Vertical\s+9:16,\s*\d+s\.\s*(.*?)\s*(?:Character\s+keeping:|CLEAN\s+FRAME:)", raw, re.I | re.S)
        m_act = re.search(r"realistic natural physics\.\s*([^.]+(?:\.[^.]+)?)\.\s*(?:Composed|Smooth|CLEAN FRAME)", raw, re.I)
        caller_vis = m_ctx.group(1).strip() if m_ctx else ""
        uses_space_install = bool(re.search(r"SPACE-INSTALL-DEMO|full-body wide|living-room shot|living-room framing|wall/window shot", raw, re.I))
        uses_wood_tabletop = bool(re.search(r"WOOD-TABLE-DEMO|wooden-tabletop", raw, re.I))
        uses_fore_macro = bool(re.search(r"FORE-MACRO|foreground macro|foreground-hero|pushes the key|black-tabletop|matte-black tabletop", raw, re.I))
        uses_real_item_hold = uses_space_install or uses_wood_tabletop or uses_fore_macro or bool(re.search(r"1:1|long-handled|upright|broom|brush|mop|cây|chổi|bàn chải|cầm luôn|anchor", raw, re.I))

        if caller_vis:
            gesture = caller_vis
        elif m_act:
            gesture = m_act.group(1).strip()
        elif uses_real_item_hold:
            gesture = f"{subj_cap} holds the exact product from the attached anchor image naturally in true-to-life 1:1 scale and makes crisp, purposeful gestures with {poss} free hand matching {poss} brisk speech."
        else:
            gesture = f"{subj_cap} holds the exact product from the attached anchor image steadily in {poss} left hand (viewer's right) at true-to-life 1:1 scale and makes crisp, purposeful hand gestures matching {poss} brisk speech."
        if scene_num == 3 and not caller_vis:
            gesture = f"{subj_cap} keeps holding the exact product from the attached anchor image in true-to-life 1:1 scale, nods crisply, and makes one clean downward gesture toward the lower-left corner at the end."

        voice_region = (
            "Southern Vietnamese (Saigon accent)"
            if re.search(r"Southern|Saigon|miền Nam|giọng Nam", raw, re.I)
            else "Northern Vietnamese"
        )
        custom_voice = str(voice_prompt_en or "").strip()
        if custom_voice:
            voice_lead = f"{custom_voice.rstrip('.')} — {voice_region} {voice_gender} specialist presenter voice"
        else:
            voice_lead = f"Clear, energetic, confident, well-paced {voice_region} {voice_gender} specialist presenter voice"
        pace_dir = (
            f"{voice_lead} "
            "(crisp, distinct, crystal-clear Vietnamese diction — strictly NEVER rushed, NEVER slurring or swallowing any syllables, articulating the very first words and final words of the sentence with 100% clarity at a steady lively ~3.7 syllables/sec pace, connecting clauses smoothly with minimal mid-sentence pauses and upbeat positive energy; "
            "precise, natural 1:1 lip-sync matching every spoken Vietnamese syllable; "
            "bright, fresh, wide-awake, energetic presenter face with sparkling alert eyes and smooth relaxed brows — "
            "STRICTLY NO SMILING, NO GRINNING, NO LAUGHING, AND STRICTLY NO FROWNING, NO FURROWED BROWS, NO SQUINTING, NO GRIMACING, NO AGING OR ADDED STUBBLE even when describing discomfort — "
            "keep identical facial appearance, identical skin tone, identical camera distance, identical head size, and identical lighting pixel-for-pixel matching the attached anchor image with zero zoom drift — "
            "start speaking clearly near 0.2s, speak each sentence ONCE ONLY, and finish the final syllable cleanly around 8.8–9.1 seconds closing lips naturally)"
        )
        clean_dir = "Keep the video frame 100% clean: strictly zero burned-in subtitles, zero black caption bars, zero text overlays, zero watermarks."

        if tier <= 1:
            clean_dial = cls._clean_muse_speech(dialogue) if dialogue else (
                f'[0.0-3.0s] "Nói nhanh trọng tâm về dòng {short_prod} này nhé." '
                f'[3.0-6.1s] "Sản phẩm hoàn thiện chắc chắn, thông tin quy cách rõ ràng." '
                f'[6.1-9.5s] "Rất tiện cho mọi người duy trì sử dụng đều đặn mỗi ngày."'
            )
            clean_dial = numbers_to_vietnamese_words(clean_dial)
            if tier == 1:
                # Retry on another account keeping user's script intact, softening only tricky policy/refusal terms
                for src, dst in (
                    ("trẻ sơ sinh", "các bé nhỏ"),
                    ("sơ sinh", "bé nhỏ"),
                    ("nghẹt mũi", "khó chịu mũi"),
                    ("thở bằng miệng", "ngủ chưa sâu"),
                    ("rát da mũi", "khô da mũi"),
                    ("khô rát", "khô hanh"),
                    ("giá đang rất tốt", "mức giá ưu đãi tốt"),
                ):
                    clean_dial = clean_dial.replace(src, dst)
            if uses_space_install:
                hold_clause = (
                    "inside the exact same real-world room setting actively demonstrating the exact unboxed full-size 1:1 product from the attached anchor image (strictly NO cardboard packaging box)"
                )
                cam_clause = (
                    "Vertical 9:16 real-space framing matching the attached anchor image so both the presenter and the full-scale 1:1 household product remain crystal-clear with smooth natural camera push-in on key details."
                )
            elif uses_wood_tabletop:
                hold_clause = (
                    "behind the warm wood-grain tabletop actively demonstrating the exact unboxed 1:1 physical product set from the attached anchor image (strictly NO cardboard box)"
                )
                cam_clause = (
                    "Steady 9:16 waist-up tabletop framing with a subtle downward tabletop angle keeping the complete 1:1 product set and foreground lift inspection razor-sharp."
                )
            elif uses_fore_macro:
                hold_clause = (
                    "behind the display tabletop actively demonstrating the exact unboxed physical 1:1 product from the attached anchor image (strictly NO cardboard box)"
                )
                cam_clause = (
                    "Locked tripod 9:16 eye-to-chest tabletop framing with crisp shallow depth-of-field so when the presenter pushes the product forward close to the camera lens for macro detail inspection and pulls it back, the product stays razor-sharp in the center foreground."
                )
            elif uses_real_item_hold:
                hold_clause = (
                    "holding the exact actual product shown in the attached anchor image in true-to-life 1:1 scale (do NOT replace it with a cardboard box or packaging)"
                )
                cam_clause = (
                    "Steady vertical 9:16 framing matching the attached anchor image so both the speaker and the full product held in hand remain clearly visible, natural warm daylight."
                )
            else:
                hold_clause = "holding the exact product shown in the attached anchor image steadily at true-to-life 1:1 scale"
                cam_clause = "Steady medium close-up camera, natural warm daylight."
            return (
                "Create a 9:16 vertical 10-second talking video continuing seamlessly from the attached AI-generated original character image "
                "(fictional digital character created in studio, not a real person). "
                f"Keep the exact same fictional character in {attire_keep} {hold_clause}. "
                f"{cam_clause} {gesture} {STRICT_PRODUCT_SCALE_LOCK} {clean_dir} "
                f"{pace_dir}: {clean_dial}"
            )

        style_idx = abs(int(style_seed)) % 6
        if tier == 99:
            t1_pools = [
                # 0: Đáp thẳng câu hỏi ngắn gọn
                (
                    f'[0.0-3.0s] "Nhiều anh chị nhắn hỏi thẳng về dòng {short_prod}, tôi tóm gọn nhanh luôn nhé." [3.0-6.1s] "Điểm ăn tiền đầu tiên là hãng đóng gói cực kỳ chỉn chu và minh bạch." [6.1-9.2s] "Cầm trên tay là thấy ngay độ sắc nét từ vỏ hộp tới tem niêm phong."',
                    f'[0.0-3.0s] "Bóc tách nhanh quy cách bên trong {short_prod} cho mọi người dễ hình dung." [3.0-6.1s] "Hãng chia định lượng sẵn rất khoa học, bảng thành phần in đầy đủ từng dòng." [6.1-9.2s] "Nhờ vậy người bận rộn đi làm hay công tác mang theo cực kỳ gọn nhẹ."',
                    f'[0.0-3.0s] "Chốt lại ba điểm khi chọn {short_prod}: đúng gian hàng, nguyên tem và còn hạn dài." [3.0-6.1s] "Duy trì đều đặn theo đúng hướng dẫn trên bao bì là gọn nhất." [6.1-9.2s] "Toàn bộ thông tin quy cách chi tiết mình để sẵn ở góc trái màn hình nhé."',
                ),
                # 1: Checklist 3 tiêu chí chọn mua
                (
                    f'[0.0-3.0s] "Trước khi chọn {short_prod}, anh chị rà nhanh giúp tôi đúng ba tiêu chí này." [3.0-6.1s] "Thứ nhất là xuất xứ rõ ràng, thứ hai là quy cách đóng gói tiện dùng." [6.1-9.2s] "Và thứ ba là tem nhãn nguyên vẹn để yên tâm sử dụng lâu dài."',
                    f'[0.0-3.0s] "Trên tay tôi là bản {short_prod} chính hãng với thiết kế nhỏ gọn rất dễ bảo quản." [3.0-6.1s] "Mọi thông số về hàm lượng, lô sản xuất và hướng dẫn đều in sắc nét." [6.1-9.2s] "Không cần pha chế cầu kỳ nên ai mới bắt đầu cũng làm quen rất nhanh."',
                    f'[0.0-3.0s] "Nhận hộp {short_prod} về mọi người nhớ quét kiểm tra tem niêm phong ngay nhé." [3.0-6.1s] "Bảo quản nơi khô thoáng và giữ thói quen dùng cố định một khung giờ mỗi ngày." [6.1-9.2s] "Anh chị cần xem kỹ từng phân loại bấm vào góc trái màn hình tham khảo thêm."',
                ),
                # 2: So sánh độ tiện lợi thực tế
                (
                    f'[0.0-3.0s] "Vì sao nhiều người chuyển từ dòng cũ sang {short_prod} trong thời gian gần đây?" [3.0-6.1s] "Lý do thực tế nhất nằm ở sự gọn nhẹ và tính tiện lợi khi dùng hằng ngày." [6.1-9.2s] "Không mất công đong đếm rườm rà, lấy ra dùng gọn trong vài giây."',
                    f'[0.0-3.0s] "Quan sát kỹ bao bì {short_prod}, từng chi tiết hoàn thiện đều rất chắc chắn." [3.0-6.1s] "Cách đóng gói kín giúp bảo quản tốt chất lượng bên trong suốt quá trình dùng." [6.1-9.2s] "Rất hợp với lịch sinh hoạt bận rộn của dân văn phòng và gia đình hiện đại."',
                    f'[0.0-3.0s] "Chọn đúng quy cách phù hợp nhu cầu sẽ tiết kiệm thời gian hơn rất nhiều." [3.0-6.1s] "Với {short_prod}, anh chị chỉ cần xem đúng phân loại trên vỏ hộp trước khi đặt." [6.1-9.2s] "Mọi thông số và chi tiết sản phẩm đều hiển thị sẵn ở góc trái màn hình."',
                ),
                # 3: Đập hộp cận cảnh thông số
                (
                    f'[0.0-3.0s] "Cầm trực tiếp {short_prod} trên tay mới thấy rõ vì sao dòng này được ưa chuộng." [3.0-6.1s] "Từ chất liệu vỏ hộp, màu sắc in ấn tới tem phụ đều làm cực kỳ bài bản." [6.1-9.2s] "Đọc qua mặt sau là nắm trọn toàn bộ thành phần và cách dùng chuẩn."',
                    f'[0.0-3.0s] "Điểm tôi đánh giá cao ở {short_prod} là quy cách chia sẵn cực kỳ tinh gọn." [3.0-6.1s] "Bỏ túi xách mang lên công ty hay đi du lịch đều không chiếm diện tích." [6.1-9.2s] "Mùi vị và kết cấu cũng được tối ưu để dùng hằng ngày rất thoải mái."',
                    f'[0.0-3.0s] "Khi đặt {short_prod}, cứ ưu tiên gian hàng chính hãng có thông tin minh bạch." [3.0-6.1s] "Mở ra kiểm tra đủ tem mác và hạn sử dụng rồi hãy dùng theo đúng lộ trình." [6.1-9.2s] "Chi tiết bảng thành phần của {short_prod} nằm ngay góc trái màn hình để mọi người xem."',
                ),
                # 4: Thói quen 1 phút người bận rộn
                (
                    f'[0.0-3.0s] "Người đi làm bận rộn hay bỏ dở giữa chừng nhất là vì khâu chuẩn bị quá lỉnh kỉnh." [3.0-6.1s] "Đó là lý do dòng {short_prod} thiết kế tối giản này được chọn mua rất nhiều." [6.1-9.2s] "Mỗi lần dùng chỉ tốn chưa đầy một phút, cực kỳ dễ duy trì thành thói quen."',
                    f'[0.0-3.0s] "Hãng làm {short_prod} theo quy cách gọn, nắp đậy kín và hướng dẫn liều lượng rõ ràng." [3.0-6.1s] "Đặt sẵn ngay góc bàn làm việc hoặc bàn ăn là sáng nào cũng nhớ dùng đều." [6.1-9.2s] "Sự tiện lợi nhỏ như vậy lại quyết định lớn tới việc duy trì đều đặn."',
                    f'[0.0-3.0s] "Muốn duy trì đều thì bước đầu tiên là chọn đúng sản phẩm gọn, rõ nguồn gốc." [3.0-6.1s] "Dòng {short_prod} này đáp ứng tốt tiêu chí đơn giản, chỉn chu và dễ theo sát." [6.1-9.2s] "Mọi người bấm xem thêm thông tin quy cách chi tiết ở góc trái màn hình nhé."',
                ),
                # 5: Lưu ý cho người mua lần đầu
                (
                    f'[0.0-3.0s] "Nếu đây là lần đầu anh chị tìm hiểu {short_prod}, lưu nhanh ba điểm này lại nhé." [3.0-6.1s] "Đừng mua theo cảm tính mà hãy xem kỹ thương hiệu, xuất xứ và quy cách đóng gói." [6.1-9.2s] "Hàng chuẩn cầm lên rất chắc tay, chữ in sắc nét không hề nhòe mờ."',
                    f'[0.0-3.0s] "Mặt sau hộp {short_prod} liệt kê đầy đủ bảng thành phần và hướng dẫn chi tiết từng bước." [3.0-6.1s] "Quy cách chia sẵn giúp kiểm soát lượng dùng mỗi ngày cực kỳ chuẩn xác." [6.1-9.2s] "Từ người mới tới người đã dùng quen đều thấy rất gọn và dễ sắp xếp."',
                    f'[0.0-3.0s] "Tóm lại, cứ chọn nơi phân phối chính hãng và kiểm tra kỹ hạn dùng khi nhận." [3.0-6.1s] "Dùng đúng hướng dẫn của nhà sản xuất để có trải nghiệm trọn vẹn nhất." [6.1-9.2s] "Thông tin chi tiết về {short_prod} có sẵn ngay góc trái màn hình cho anh chị tham khảo."',
                ),
            ]
            dial_t1 = t1_pools[style_idx][max(0, min(2, scene_num - 1))]
            return (
                "Animate this AI-generated fictional character image (original studio artwork, not a real person) into a snappy 9:16 vertical 10-second talking clip. "
                f"Keep the exact same character, {attire_keep}, and product box steady in {poss} right hand. "
                f"Steady medium close-up shot, radiant upbeat enthusiastic high-energy expression with bright eyes (no frowning, no furrowed brows), crisp lively gesture. {gesture} {clean_dir} "
                f"{pace_dir}: {dial_t1}"
            )

        # Tier 2: 6 varied brisk neutral naming & packaging presentations
        t2_pools = [
            f'[0.0-3.0s] "Trên tay tôi là mẫu {short_prod} chính hãng." [3.0-6.1s] "Bao bì đóng gói gọn gàng, tem nhãn sắc nét, thông tin quy cách rõ ràng." [6.1-9.2s] "Mọi người xem thêm chi tiết sản phẩm ở góc trái màn hình nhé."',
            f'[0.0-3.0s] "Giới thiệu nhanh với anh chị phiên bản {short_prod} mới." [3.0-6.1s] "Hộp hoàn thiện chắc chắn, chia quy cách tiện bảo quản và mang theo hằng ngày." [6.1-9.2s] "Chi tiết thông số đã được gắn sẵn ở góc trái để tham khảo."',
            f'[0.0-3.0s] "Điểm qua nhanh thiết kế bên ngoài của dòng {short_prod}." [3.0-6.1s] "Chữ in rõ nét, đầy đủ tem phụ, hạn dùng và hướng dẫn sử dụng trên thân hộp." [6.1-9.2s] "Anh chị quan tâm có thể bấm xem thêm thông tin tại góc trái."',
            f'[0.0-3.0s] "Đây là quy cách đóng gói chuẩn của {short_prod} chính hãng." [3.0-6.1s] "Kích thước nhỏ gọn, mở ra sử dụng nhanh và rất dễ sắp xếp trong nhà." [6.1-9.2s] "Toàn bộ thông tin chi tiết về sản phẩm nằm ngay góc trái màn hình."',
            f'[0.0-3.0s] "Cầm thực tế hộp {short_prod} thấy hãng làm bao bì cực kỳ chỉn chu." [3.0-6.1s] "Tem niêm phong nguyên vẹn, bảng thành phần minh bạch và dễ kiểm tra khi nhận." [6.1-9.2s] "Mọi người xem kỹ các phân loại sản phẩm ở góc trái màn hình nhé."',
            f'[0.0-3.0s] "Tổng quan nhanh mẫu {short_prod} dành cho anh chị đang tìm hiểu." [3.0-6.1s] "Thiết kế gọn nhẹ, đóng gói kín đáo, tiện duy trì đều đặn mỗi ngày." [6.1-9.2s] "Thông tin đầy đủ của {short_prod} có sẵn ngay góc trái để xem thêm."',
        ]
        dial_t2 = t2_pools[(style_idx + scene_num) % 6]
        return (
            "Create a brisk, lively 9:16 vertical 10-second animated clip from the attached AI-generated fictional character illustration (original fictional character, not a real person). "
            f"Steady camera, keep the exact character, {attire_keep}, and packaging in {poss} left hand (viewer's right) unchanged, crisp head nod and natural hand gesture. {clean_dir} "
            f"{pace_dir}: {dial_t2}"
        )

    def _generate_one_scene(
        self,
        job_id: str,
        scenes_state: list[dict[str, Any]],
        idx: int,
        refs: list[str],
        aspect_ratio: str,
        stop_ev: threading.Event,
    ) -> None:
        sc = scenes_state[idx]
        st = load_settings()
        max_retries = max(3, int(st.get("clip_max_retries") or 3))
        sc["status"] = "running"
        STORE.update_job(job_id, scenes=scenes_state)
        job_meta = STORE.get_job(job_id)
        job_cfg = (job_meta or {}).get("config") or {}
        tpl_m, _ = REGISTRY.resolve_video_template(str((job_meta or {}).get("template_id") or ""))
        ch_meta = STORE.get_character(str((job_meta or {}).get("character_id") or "")) if job_meta else None
        is_female = str((ch_meta or {}).get("gender") or "").lower() == "female"
        preserve_custom = bool(
            job_cfg.get("preserve_prompt")
            or sc.get("preserve_prompt")
            or (tpl_m or {}).get("preserve_prompt")
            or (not ch_meta and not (job_meta or {}).get("product_id"))
        )
        short_prod = self._extract_short_product_name(job_meta)
        style_seed = sum(ord(ch) for ch in str(job_id))
        used_accs: set[str] = set()
        last_err = ""
        refusal_tier = 0
        for attempt in range(1, max_retries + 1):
            if stop_ev.is_set():
                sc["status"] = "stopped"
                return
            sc["attempts"] = attempt
            eff_prompt = self._normalize_scene_prompt(
                sc["video_prompt"],
                len(refs),
                tier=refusal_tier,
                scene_num=int(sc.get("scene_number") or (idx + 1)),
                short_prod=short_prod,
                style_seed=style_seed,
                is_female=is_female,
                voice_prompt_en=str((ch_meta or {}).get("voice_prompt_en") or ""),
                preserve_custom=preserve_custom,
            )
            try:
                res = self._media.generate(
                    expect="video",
                    prompt=eff_prompt,
                    ref_images=refs,
                    aspect_ratio=aspect_ratio,
                    duration=int(sc.get("duration_sec") or 10),
                    timeout=480,
                    exclude_accounts=used_accs if len(used_accs) < 4 else set(),
                    stop_event=stop_ev,
                )
                if res.get("account_id"):
                    used_accs.add(str(res["account_id"]))
                # Automated clip QC
                pr = probe_video(res["path"])
                if pr["duration"] < 1.2 or pr["size_bytes"] < 8000:
                    raise RuntimeError(f"Clip QC không đạt (dur={pr['duration']:.2f}s, bytes={pr['size_bytes']})")
                sc["status"] = "completed"
                sc["video_path"] = res["path"]
                sc["account_id"] = str(res.get("account_id") or "")
                sc["duration_actual"] = round(pr["duration"], 2)
                sc["error"] = ""
                if refusal_tier >= 1:
                    # Keep burned-in karaoke subtitle aligned with the escalated spoken line
                    spoken_segs = re.findall(r'"([^"]+)"', eff_prompt)
                    if spoken_segs:
                        words = " ".join(spoken_segs).upper().split()
                        chunk = max(5, (len(words) + 2) // 3)
                        sc["subtitle_phrases"] = [
                            [" ".join(words[k : k + chunk]), len(words[k : k + chunk])]
                            for k in range(0, len(words), chunk)
                            if words[k : k + chunk]
                        ]
                STORE.update_job(job_id, scenes=scenes_state)
                return
            except MuseRefusalError as exc:
                last_err = str(exc)
                if exc.account_id:
                    used_accs.add(str(exc.account_id))
                refusal_tier = min(2, refusal_tier + 1)
                push_log(
                    f"Job {job_id} cảnh {sc['scene_number']} lần {attempt}/{max_retries} bị từ chối -> nâng sang Tier {refusal_tier} trên acc khác: {last_err[:120]}",
                    "warn",
                    "jobs",
                )
            except Exception as exc:
                last_err = str(exc)
                if "chỉ trả lời văn bản" in last_err:
                    refusal_tier = min(2, refusal_tier + 1)
                push_log(f"Job {job_id} phân cảnh {sc['scene_number']} lần {attempt}/{max_retries} lỗi: {last_err}", "warn", "jobs")
        sc["status"] = "failed"
        sc["error"] = last_err
        STORE.update_job(job_id, scenes=scenes_state)

    @staticmethod
    def _resolve_character_id(job: dict[str, Any] | None) -> str:
        cfg = dict((job or {}).get("config") or {})
        raw_cid = str((job or {}).get("character_id") or cfg.get("character_id") or "").strip().lower()
        cid = re.sub(r"[^a-z0-9_-]+", "", raw_cid)
        if not cid:
            return "nv0"
        if cid.isdigit():
            return f"nv{cid}"
        return cid

    def _build_final_stem(
        self,
        job: dict[str, Any],
        out_root: pathlib.Path,
        char_dir: pathlib.Path | None = None,
    ) -> str:
        """Build final video stem strictly following: <product_id>_<nvX>_v<version>."""
        cfg = dict(job.get("config") or {})
        raw_pid = str(job.get("product_id") or cfg.get("product_id") or "").strip()
        pid = re.sub(r"[^A-Za-z0-9_-]+", "", raw_pid) or "custom"
        cid = self._resolve_character_id(job)
        search_dirs = [d for d in (char_dir, out_root) if d is not None]

        prefix = f"{pid}_{cid}_v"
        # Reuse existing compliant stem when remuxing or retrying scenes on the same job
        prev_fp = str(job.get("final_video_path") or "").strip()
        if prev_fp:
            prev_stem = pathlib.Path(prev_fp).stem
            if re.fullmatch(re.escape(prefix) + r"\d+", prev_stem):
                return prev_stem

        # Resolve explicit version from config or job_name (e.g. "[02/25 V2 — ...]")
        explicit_ver: int | None = None
        for k in ("version", "ver", "variant"):
            val = cfg.get(k)
            if val is not None and str(val).strip():
                m = re.search(r"(\d+)", str(val))
                if m:
                    explicit_ver = int(m.group(1))
                    break
        if explicit_ver is None:
            jname = str(job.get("job_name") or "")
            m = re.search(r"(?:^|[\s\[\(_-])v(\d+)(?:$|[\s\]\)_\-—])", jname, re.I)
            if m:
                explicit_ver = int(m.group(1))

        with self._lock:
            taken: set[int] = set()
            for sdir in search_dirs:
                for f in sdir.glob(f"{prefix}*.mp4"):
                    base = f.name[:-14] if f.name.endswith(".rendering.mp4") else f.stem
                    m = re.fullmatch(re.escape(prefix) + r"(\d+)", base)
                    if m:
                        taken.add(int(m.group(1)))
            for s in self._reserved_stems:
                m = re.fullmatch(re.escape(prefix) + r"(\d+)", s)
                if m:
                    taken.add(int(m.group(1)))
            if explicit_ver is not None and explicit_ver > 0 and explicit_ver not in taken:
                ver = explicit_ver
            else:
                ver = explicit_ver if (explicit_ver is not None and explicit_ver > 0) else 1
                while ver in taken:
                    ver += 1
            stem = f"{prefix}{ver}"
            self._reserved_stems.add(stem)
            return stem

    def _render_final_for_job(self, job_id: str, scenes_state: list[dict[str, Any]], post_cfg: dict[str, Any]) -> dict[str, Any]:
        STORE.update_job(job_id, progress=85.0, stage_msg="FFmpeg đang nối clip, upscale 1080p, chèn ảnh góc & phụ đề...")
        scene_paths = [s["video_path"] for s in sorted(scenes_state, key=lambda x: x["scene_number"]) if s.get("video_path")]
        st = load_settings()
        out_root = pathlib.Path(st.get("output_dir") or OUTPUT_DIR)
        out_root.mkdir(parents=True, exist_ok=True)
        job = STORE.get_job(job_id) or {"id": job_id}
        cid = self._resolve_character_id(job)
        char_dir = out_root / cid
        char_dir.mkdir(parents=True, exist_ok=True)
        stem = self._build_final_stem(job, out_root, char_dir)
        out_mp4 = char_dir / f"{stem}.mp4"

        eff_post_cfg = dict(post_cfg or {})
        if cid and not eff_post_cfg.get("character_id"):
            eff_post_cfg["character_id"] = cid
        try:
            render_info = render_final_video(
                scene_paths=scene_paths,
                scenes_meta=sorted(scenes_state, key=lambda x: x["scene_number"]),
                post_cfg=eff_post_cfg,
                output_mp4=out_mp4,
                output_srt=None,
            )
        finally:
            with self._lock:
                self._reserved_stems.discard(stem)
        STORE.update_job(
            job_id,
            status="completed",
            progress=100.0,
            stage_msg=f"Hoàn tất ({render_info['width']}x{render_info['height']}, {render_info['duration']:.1f}s, {render_info['encoder']})",
            final_video_path=render_info["video_path"],
            final_srt_path=render_info["srt_path"],
            error="",
        )
        return render_info

    def retry_scenes(self, job_id: str, scene_numbers: list[int], override_prompts: dict[str, str] | None = None) -> dict[str, Any]:
        job = STORE.get_job(job_id)
        if not job:
            raise ValueError(f"Không tìm thấy job {job_id}")
        scenes_state = list(job.get("scenes") or [])
        cfg = dict(job.get("config") or {})
        override_prompts = override_prompts or {}
        targets = set(int(x) for x in scene_numbers)
        anchor_path = str(job.get("anchor_path") or (cfg.get("anchor") or {}).get("image_path") or "").strip()
        if anchor_path and not job.get("anchor_path"):
            STORE.update_job(job_id, anchor_path=anchor_path)
        prod = STORE.get_product(job["product_id"]) if job.get("product_id") else None
        prod_imgs = (prod or {}).get("images") or cfg.get("product_images") or []
        aspect_ratio = str(cfg.get("aspect_ratio") or "9:16")

        def _worker() -> None:
            stop_ev = self._get_stop_event(job_id)
            stop_ev.clear()
            STORE.update_job(job_id, status="running", progress=55.0, stage_msg=f"Đang render lại phân cảnh {sorted(targets)}...")
            try:
                for idx, sc in enumerate(scenes_state):
                    snum = int(sc["scene_number"])
                    if snum not in targets:
                        continue
                    if str(snum) in override_prompts:
                        sc["video_prompt"] = override_prompts[str(snum)]
                    sc_anchor = str(sc.get("anchor_path") or sc.get("image_path") or "").strip()
                    if sc_anchor and pathlib.Path(sc_anchor).is_file():
                        refs = [sc_anchor]
                    else:
                        anchor_is_composite = bool(anchor_path and pathlib.Path(anchor_path).is_file())
                        extra_prod = [] if anchor_is_composite else (prod_imgs[:1] if sc.get("use_product_ref", True) else [])
                        refs = [r for r in ([anchor_path] + extra_prod) if r and pathlib.Path(r).is_file()]
                    self._generate_one_scene(job_id, scenes_state, idx, refs, aspect_ratio, stop_ev)
                    if sc["status"] != "completed":
                        raise RuntimeError(f"Render lại phân cảnh {snum} thất bại: {sc.get('error')}")
                self._render_final_for_job(job_id, scenes_state, cfg.get("post_production") or {})
            except Exception as exc:
                STORE.update_job(job_id, status="failed", stage_msg="Lỗi retry phân cảnh", error=str(exc))

        self._job_pool.submit(_worker)
        return STORE.get_job(job_id)  # type: ignore

    def remux_job(self, job_id: str, post_production: dict[str, Any] | None = None, updated_scenes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Fast Remux (2s): Re-render Final MP4 from already generated scene clips without calling Muse AI."""
        job = STORE.get_job(job_id)
        if not job:
            raise ValueError(f"Không tìm thấy job {job_id}")
        scenes_state = list(job.get("scenes") or [])
        if not scenes_state or not all(s.get("video_path") and pathlib.Path(s["video_path"]).is_file() for s in scenes_state):
            raise ValueError("Job chưa có đủ tệp clip phân cảnh để Remux nhanh.")

        if updated_scenes:
            by_num = {int(s["scene_number"]): s for s in updated_scenes if "scene_number" in s}
            for sc in scenes_state:
                upd = by_num.get(int(sc["scene_number"]))
                if upd and "subtitle_phrases" in upd:
                    sc["subtitle_phrases"] = upd["subtitle_phrases"]

        cfg = dict(job.get("config") or {})
        merged_post = self._merge_post_cfg(cfg.get("post_production") or {}, post_production or {}, [])
        cfg["post_production"] = merged_post
        STORE.update_job(job_id, config=cfg, scenes=scenes_state)
        t0 = time.time()
        info = self._render_final_for_job(job_id, scenes_state, merged_post)
        return {
            "ok": True,
            "job_id": job_id,
            "elapsed_sec": round(time.time() - t0, 2),
            **info,
        }

    @staticmethod
    def _merge_post_cfg(base: dict[str, Any], override: dict[str, Any], fallback_imgs: list[str]) -> dict[str, Any]:
        out = dict(base)
        for k, v in (override or {}).items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k] = {**out[k], **v}
            else:
                out[k] = v
        # Normalize convenient AI Agent shorthand flags
        if "has_subtitles" in (override or {}):
            sub_d = dict(out.get("subtitle") or {}) if isinstance(out.get("subtitle"), dict) else {}
            sub_d["enabled"] = bool(override["has_subtitles"])
            out["subtitle"] = sub_d
        if isinstance(out.get("subtitle"), bool):
            out["subtitle"] = {"enabled": bool(out["subtitle"]), "template_id": str(out.get("subtitle_template") or "SUB-001")}
        if "product_overlay" in (override or {}) or "has_product_corner" in (override or {}):
            en_ov = bool(override.get("product_overlay", override.get("has_product_corner", False)))
            ov_d = dict(out.get("product_slide_overlay") or {}) if isinstance(out.get("product_slide_overlay"), dict) else {}
            ov_d["enabled"] = en_ov
            out["product_slide_overlay"] = ov_d
        ov = dict(out.get("product_slide_overlay") or {})
        if not ov.get("images") and fallback_imgs:
            ov["images"] = fallback_imgs[:5]
        out["product_slide_overlay"] = ov
        return out

    @staticmethod
    def _send_webhook(job_id: str) -> None:
        job = STORE.get_job(job_id)
        if not job:
            return
        url = (job.get("config") or {}).get("webhook_url")
        if not url or not str(url).startswith(("http://", "https://")):
            return
        try:
            requests.post(
                str(url),
                json={
                    "event": "job.finished",
                    "job_id": job["id"],
                    "batch_id": job["batch_id"],
                    "status": job["status"],
                    "final_video_path": job["final_video_path"],
                    "final_srt_path": job["final_srt_path"],
                    "error": job["error"],
                },
                timeout=8,
            )
        except Exception:
            pass


ORCHESTRATOR = JobOrchestrator()
