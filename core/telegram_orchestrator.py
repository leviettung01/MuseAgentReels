"""
Concurrent Multi-Subagent Telegram Coordinator & Reply-Thread Router.

Architecture:
  - Coordinator receives incoming Telegram messages (single or compound multi-task),
    resolves exact reply context via SQLite `tg_msg_links` + `tg_tasks` (and regex
    fallback for legacy messages), splits multi-task prompts into independent
    subtasks, and dispatches them concurrently to isolated worker subagent pools:
      1. `research` Subagent Pool (4 parallel workers):
         Creator Top-Video Scan, KaloData AI (single & multi-turn), ChoCode Product
         Inspector (Affiliate/SKU/Reviews/Videos), TikTok Search, Dual-Warehouse Crawl
         (Local Muse Studio + Web Vault), No-Watermark MP4 Download.
      2. `render` Subagent Pool (4 parallel workers):
         Muse AI Single & SLL Video Creation, Job Watcher + Automatic Telegram MP4
         Delivery, Surgical Scene Retry, Job Retry, 2s Fast Remux (Subtitle/Overlay),
         and Job Stop.
      3. `system` Instant Coordinator:
         /tasks (live parallel subagent monitor), /cancel, /status, /list, /templates,
         /setweb, /setkey, /help, and per-task progress checks via Telegram Reply.
"""

from __future__ import annotations

import concurrent.futures
import json
import pathlib
import re
import threading
import time
from typing import Any

from .config import HOST, PORT, push_log
from .store import STORE
from .telegram_bot_handler import (
    _extract_web_capture_url,
    _fmt_num,
    _mark_job_sent,
    _resolve_character_from_text,
    _resolve_pids_from_tokens,
    _resolve_template_from_text,
    _studio_api,
    detect_telegram_intent,
    format_scan_creator_report,
    load_tg_session,
    save_tg_session,
)
from .telegram_bridge import (
    send_chat_action,
    send_text,
    send_video,
    send_videos_batch,
)
from .template_registry import REGISTRY
from .tiktok_api import (
    CHOCODE,
    KALO,
    crawl_to_both_warehouses,
    extract_aweme_id,
    extract_ids_from_text,
    get_chocode_status,
    get_kalodata_status,
    get_web_vault_capture_url,
    save_chocode_api_key,
    save_kalodata_token,
    save_web_vault_capture_url,
    scan_creator_top_videos_and_crawl,
)

RESEARCH_INTENTS = {
    "scan_creator",
    "kalodata",
    "product_info",
    "search",
    "crawl",
    "download_video",
}
RENDER_INTENTS = {
    "create_video",
    "remux_job",
    "retry_scene",
    "retry_job",
    "stop_job",
}
SYSTEM_INTENTS = {
    "help",
    "status",
    "list_ids",
    "list_templates",
    "tasks_list",
    "cancel_task",
    "task_status",
    "set_web_url",
    "set_key",
}


def classify_agent(intent: str | None) -> str:
    if intent in RESEARCH_INTENTS:
        return "research"
    if intent in RENDER_INTENTS:
        return "render"
    return "system"


def _agent_badge(agent_type: str, task_id: str, parent_task_id: str = "") -> str:
    icon = "🔎" if agent_type == "research" else ("🎬" if agent_type == "render" else "⚙️")
    link = f" ↩ {parent_task_id}" if parent_task_id else ""
    return f"[{icon} {task_id}{link}]"


# ---------------- Reply Context Resolution ----------------
def resolve_reply_context(reply_to: dict[str, Any] | None) -> dict[str, Any] | None:
    """
    Identify WHICH subagent & task a Telegram reply belongs to using:
      1) Exact DB lookup on `tg_msg_links(reply_to.message_id)` -> `tg_tasks`
      2) Task ID tag regex (`RES-xxxxxx` / `RND-xxxxxx`) in replied text
      3) Muse `job_xxxxxxxxxxxx` or `<pid>_<nvX>_v<N>.mp4` match in `STORE.list_jobs()`
      4) Fallback Product ID / KaloData task_id extraction from replied text
    """
    if not isinstance(reply_to, dict):
        return None
    mid = int(reply_to.get("message_id") or 0)
    rtext = str(reply_to.get("text") or "").strip()
    vname = str(reply_to.get("video_file_name") or reply_to.get("document_file_name") or "").strip()

    # 1. Exact DB message link lookup
    if mid:
        link = STORE.get_tg_msg_link(mid)
        if link:
            task = link.get("task") or {}
            ctx = dict(task.get("context") or {})
            extra = dict(link.get("extra") or {})
            job_ids = list(ctx.get("job_ids") or [])
            if extra.get("job_id") and extra["job_id"] not in job_ids:
                job_ids.insert(0, str(extra["job_id"]))
            pids = list(ctx.get("product_ids") or [])
            if extra.get("product_id") and extra["product_id"] not in pids:
                pids.insert(0, str(extra["product_id"]))
            return {
                "found": True,
                "source": "db_link",
                "replied_message_id": mid,
                "task_id": link["task_id"],
                "agent_type": link["agent_type"],
                "role": link.get("role", ""),
                "intent": task.get("intent", ""),
                "status": task.get("status", ""),
                "product_ids": pids,
                "products": ctx.get("products") or {},
                "videos": ctx.get("videos") or [],
                "kalodata_task_id": ctx.get("kalodata_task_id") or "",
                "job_ids": job_ids,
                "username": ctx.get("username") or "",
                "extra": extra,
            }

    # 2. Task ID tag inside replied message text (e.g. [🔎 RES-a1b2c3] or [🎬 RND-d4e5f6])
    m_tid = re.search(r"\b((?:RES|RND|SYS)-[a-f0-9]{6})\b", rtext)
    if m_tid:
        tid = m_tid.group(1)
        task = STORE.get_tg_task(tid)
        if task:
            ctx = dict(task.get("context") or {})
            return {
                "found": True,
                "source": "tag_lookup",
                "replied_message_id": mid,
                "task_id": tid,
                "agent_type": task["agent_type"],
                "intent": task.get("intent", ""),
                "status": task.get("status", ""),
                "product_ids": list(ctx.get("product_ids") or []),
                "products": ctx.get("products") or {},
                "videos": ctx.get("videos") or [],
                "kalodata_task_id": ctx.get("kalodata_task_id") or "",
                "job_ids": list(ctx.get("job_ids") or []),
                "username": ctx.get("username") or "",
                "extra": {},
            }

    # 3. Muse job_id or rendered MP4 filename match in replied text/video
    job_ids = list(dict.fromkeys(re.findall(r"\b(job_[a-f0-9]{12})\b", rtext)))
    probe_name = vname or rtext
    m_mp4 = re.search(r"(\d{15,22}_[A-Za-z0-9_-]+\.mp4)", probe_name)
    if not job_ids and m_mp4:
        fname = m_mp4.group(1)
        for j in STORE.list_jobs(limit=80):
            fp = str(j.get("final_video_path") or "")
            if fp and pathlib.Path(fp).name == fname:
                job_ids.append(str(j["id"]))
                break

    ext_ids = extract_ids_from_text(f"{rtext}\n{vname}")
    m_kalo = re.search(r"task_id:\s*([A-Za-z0-9_-]{8,64})", rtext)
    kalo_tid = m_kalo.group(1) if m_kalo else ""

    if job_ids:
        return {
            "found": True,
            "source": "job_match",
            "replied_message_id": mid,
            "task_id": "",
            "agent_type": "render",
            "intent": "create_video",
            "status": "",
            "product_ids": ext_ids.get("product_ids") or [],
            "products": {},
            "videos": [],
            "kalodata_task_id": "",
            "job_ids": job_ids,
            "username": "",
            "extra": {"video_file_name": vname},
        }

    if ext_ids.get("product_ids") or ext_ids.get("video_ids") or kalo_tid:
        return {
            "found": True,
            "source": "text_extract",
            "replied_message_id": mid,
            "task_id": "",
            "agent_type": "research",
            "intent": "kalodata" if kalo_tid else "scan_creator",
            "status": "",
            "product_ids": ext_ids.get("product_ids") or [],
            "products": {},
            "videos": [{"aweme_id": v} for v in (ext_ids.get("video_ids") or [])],
            "kalodata_task_id": kalo_tid,
            "job_ids": [],
            "username": "",
            "extra": {},
        }

    return None


# ---------------- Reply-Aware Intent Parser & Multi-Task Splitter ----------------
def parse_single_command(text: str, reply_ctx: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """
    Parse one command string into a routed intent dict with `agent_type`.
    Takes `reply_ctx` into account so short replies (e.g. "đổi sub SUB-006",
    "retry cảnh 2", "dừng", "xong chưa", "phân tích sâu hơn SP 1") automatically
    bind to the exact subagent & task being replied to!
    """
    raw = (text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    first = raw.split()[0].lower()
    cmd = first.split("@", 1)[0] if first.startswith("/") else ""
    rest = raw[len(first):].strip() if cmd else raw

    # Explicit coordinator / render slash commands
    if cmd in ("/tasks", "/queue", "/jobs"):
        return {"intent": "tasks_list", "agent_type": "system", "raw": raw}
    if cmd in ("/cancel", "/stop"):
        m_tid = re.search(r"\b((?:RES|RND|SYS)-[a-f0-9]{6}|job_[a-f0-9]{12})\b", rest, re.IGNORECASE)
        target = m_tid.group(1) if m_tid else (rest.strip() or (reply_ctx or {}).get("task_id") or "")
        if target.lower().startswith("job_"):
            return {"intent": "stop_job", "agent_type": "render", "job_ids": [target], "raw": raw}
        return {"intent": "cancel_task", "agent_type": "system", "target": target.upper() if target else "", "raw": raw}
    if cmd == "/remux":
        return {"intent": "remux_job", "agent_type": "render", "raw": raw}
    if cmd == "/retry":
        nums = [int(x) for x in re.findall(r"(?:cảnh|canh|scene)\s*#?(\d+)", low)]
        if nums:
            return {"intent": "retry_scene", "agent_type": "render", "scene_numbers": nums, "raw": raw}
        return {"intent": "retry_job", "agent_type": "render", "raw": raw}

    # Natural coordinator commands (no reply needed)
    if re.search(r"\b(đang chạy gì|dang chay gi|xem tác vụ|xem tac vu|danh sách tác vụ|danh sach tac vu|subagent đang chạy)\b", low):
        return {"intent": "tasks_list", "agent_type": "system", "raw": raw}

    # Reply-context-aware short commands!
    if reply_ctx and reply_ctx.get("found"):
        r_agent = reply_ctx.get("agent_type")
        r_jobs = reply_ctx.get("job_ids") or []
        r_tid = reply_ctx.get("task_id") or ""

        # Cancel / Stop replied task or job
        if re.match(r"^(?:hủy|huy|dừng|dung|stop|cancel)(?:\s+đi|\s+lại|\s+nhé|\s+giúp)?[.!]?$", low):
            if r_agent == "render" and r_jobs and not r_tid:
                return {"intent": "stop_job", "agent_type": "render", "job_ids": r_jobs, "raw": raw}
            return {"intent": "cancel_task", "agent_type": "system", "target": r_tid, "job_ids": r_jobs, "raw": raw}

        # Progress check on replied task/job
        if re.search(r"\b(xong chưa|xong chua|tiến độ|tien do|tới đâu|toi dau|trạng thái|trang thai|check tiến độ)\b", low) and len(raw) < 70:
            return {"intent": "task_status", "agent_type": "system", "target_task_id": r_tid, "job_ids": r_jobs, "raw": raw}

        # Render-specific reply operations (remux, retry scene, retry job)
        if r_agent == "render" or r_jobs:
            if any(w in low for w in ("remux", "đổi sub", "doi sub", "đổi phụ đề", "doi phu de", "phụ đề", "sub-", "ảnh góc", "anh goc", "tắt ảnh", "tat anh", "bố cục", "bo cuc")):
                return {"intent": "remux_job", "agent_type": "render", "raw": raw}
            m_sc = re.findall(r"(?:cảnh|canh|scene)\s*#?(\d+)", low)
            if m_sc and any(w in low for w in ("retry", "làm lại", "lam lai", "render lại", "render lai", "chạy lại", "chay lai", "sửa", "sua")):
                return {"intent": "retry_scene", "agent_type": "render", "scene_numbers": [int(x) for x in m_sc], "raw": raw}
            if re.search(r"\b(retry|chạy lại|chay lai|render lại|render lai|làm lại job)\b", low):
                return {"intent": "retry_job", "agent_type": "render", "raw": raw}
            if re.search(r"\b(tạo thêm|tao them|làm thêm|lam them|thêm bản|them ban)\b", low):
                return {"intent": "create_video", "agent_type": "render", "raw": raw}

    # Standard parser from telegram_bot_handler
    base = detect_telegram_intent(raw)
    if base:
        base["agent_type"] = classify_agent(base.get("intent"))
        base.setdefault("raw", raw)
        return base

    # Reply fallback when base parser didn't match an explicit keyword:
    if reply_ctx and reply_ctx.get("found"):
        # 1) Reply to KaloData report -> automatic multi-turn KaloData follow-up!
        if reply_ctx.get("kalodata_task_id"):
            return {
                "intent": "kalodata",
                "agent_type": "research",
                "query": raw,
                "task_id": reply_ctx["kalodata_task_id"],
                "crawl": any(w in low for w in ("crawl", "lưu kho", "luu kho")),
                "capture_url": _extract_web_capture_url(raw),
                "raw": raw,
            }
        # 2) Reply to a Creator Scan / Search with just indices like "1, 2" or "số 1 nv4" -> create video
        if reply_ctx.get("product_ids") and re.search(r"\b(nv\d|mẫu|mau|template|gia dụng|tpcn|sức khỏe)\b", low):
            return {"intent": "create_video", "agent_type": "render", "raw": raw}

    return None


def split_multi_tasks(text: str, reply_ctx: dict[str, Any] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """
    Split a compound Telegram message into multiple parallel (chunk_text, parsed_intent) items.
    Only splits when multiple distinct recognized intents exist so single complex commands
    (like '@daumegym31 ... crawl về kho ...') stay intact as ONE cohesive task!
    """
    raw = (text or "").strip()
    if not raw:
        return []

    # 1. Try multi-line split (numbered items "1. ... \n 2. ..." or multiple slash/command lines)
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) >= 2:
        cleaned_lines = [re.sub(r"^(?:\d+[.)]\s+|[-*•]\s+)", "", ln).strip() for ln in lines]
        parsed_lines = [parse_single_command(ln, reply_ctx=reply_ctx) for ln in cleaned_lines]
        if all(p is not None for p in parsed_lines):
            # Ensure we don't split a /crawl + list-of-IDs block accidentally (all lines have distinct valid intents)
            return list(zip(cleaned_lines, parsed_lines))  # type: ignore

    # 2. Try explicit parallel Vietnamese separators on single paragraph
    sep_pat = r"(?:\s*;\s*|\s*,?\s*\b(?:đồng thời|dong thoi|song song|tiện thể|tien the|ngoài ra|ngoai ra|cùng lúc|cung luc)\b\s*)"
    if re.search(sep_pat, raw, re.IGNORECASE):
        parts = [p.strip(" ,.;") for p in re.split(sep_pat, raw, flags=re.IGNORECASE) if p.strip(" ,.;")]
        if len(parts) >= 2:
            parsed_parts = [parse_single_command(p, reply_ctx=reply_ctx) for p in parts]
            if all(p is not None for p in parsed_parts):
                return list(zip(parts, parsed_parts))  # type: ignore

    # 3. Single cohesive command
    single = parse_single_command(raw, reply_ctx=reply_ctx)
    return [(raw, single)] if single else []


def analyze_incoming_routing(text: str, reply_to: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read-only routing summary attached to `wait-next` / `wait-batch` output for AI Coordinators."""
    reply_ctx = resolve_reply_context(reply_to)
    subtasks = split_multi_tasks(text, reply_ctx=reply_ctx)
    return {
        "reply_resolved": reply_ctx,
        "subtasks_count": len(subtasks),
        "subtasks": [
            {
                "agent_type": p["agent_type"],
                "intent": p["intent"],
                "text": chunk,
                "parsed": {k: v for k, v in p.items() if k != "raw"},
            }
            for chunk, p in subtasks
        ],
        "has_parallel_lanes": len({p["agent_type"] for _, p in subtasks}) > 1 or len(subtasks) > 1,
    }


# ---------------- Scoped Session Builder ----------------
def _build_scoped_session(reply_ctx: dict[str, Any] | None) -> dict[str, Any]:
    """
    When user REPLIES to a specific task message, scope Product IDs & Videos strictly
    to THAT task first (falling back to global telegram_session only if empty).
    """
    global_sess = load_tg_session()
    if reply_ctx and reply_ctx.get("found"):
        scoped = dict(global_sess)
        if reply_ctx.get("product_ids"):
            scoped["last_product_ids"] = list(reply_ctx["product_ids"])
        if reply_ctx.get("products"):
            scoped["last_products"] = dict(reply_ctx["products"])
        if reply_ctx.get("videos"):
            scoped["last_videos"] = list(reply_ctx["videos"])
        if reply_ctx.get("kalodata_task_id"):
            scoped["last_kalodata_task_id"] = reply_ctx["kalodata_task_id"]
        return scoped
    return global_sess


# ---------------- Concurrent Multi-Subagent Orchestrator ----------------
class TelegramOrchestrator:
    def __init__(self, research_workers: int = 4, render_workers: int = 4):
        self.research_max_workers = research_workers
        self.render_max_workers = render_workers
        self._research_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=research_workers, thread_name_prefix="tg-research"
        )
        self._render_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=render_workers, thread_name_prefix="tg-render"
        )
        self._lock = threading.RLock()
        self._active_research: set[str] = set()
        self._active_render: set[str] = set()
        self._cancel_events: dict[str, threading.Event] = {}

    def get_dashboard(self, limit: int = 30) -> dict[str, Any]:
        tasks = STORE.list_tg_tasks(limit=limit)
        with self._lock:
            ar = sorted(self._active_research)
            ad = sorted(self._active_render)
        return {
            "subagents": {
                "research": {
                    "label": "🔎 Research Subagent",
                    "max_workers": self.research_max_workers,
                    "active_count": len(ar),
                    "active_task_ids": ar,
                },
                "render": {
                    "label": "🎬 Render Subagent",
                    "max_workers": self.render_max_workers,
                    "active_count": len(ad),
                    "active_task_ids": ad,
                },
            },
            "tasks": tasks,
        }

    def cancel_task(self, tid: str) -> dict[str, Any]:
        target = (tid or "").strip().upper()
        if not target:
            return {"ok": False, "error": "Thiếu mã tác vụ (VD: RES-xxxxxx hoặc RND-xxxxxx)."}
        task = STORE.get_tg_task(target)
        if not task:
            return {"ok": False, "error": f"Không tìm thấy tác vụ {target}."}
        with self._lock:
            ev = self._cancel_events.get(target)
            if ev:
                ev.set()
        stopped_jobs: list[str] = []
        for jid in (task.get("context") or {}).get("job_ids") or []:
            try:
                _studio_api("POST", f"/api/v1/jobs/{jid}/stop", {}, timeout=10)
                stopped_jobs.append(jid)
            except Exception:
                pass
        STORE.update_tg_task(target, status="cancelled", stage_msg="Đã hủy theo yêu cầu người dùng")
        return {"ok": True, "task_id": target, "stopped_jobs": stopped_jobs}

    # --- Public Entrypoint ---
    def submit_incoming_message(
        self,
        msg: dict[str, Any],
        send_tg: bool = True,
        run_async: bool = True,
    ) -> dict[str, Any]:
        text = str(msg.get("text") or "").strip()
        chat_id = msg.get("chat_id")
        user_msg_id = int(msg.get("message_id") or 0) or None
        reply_ctx = resolve_reply_context(msg.get("reply_to"))

        subtasks = split_multi_tasks(text, reply_ctx=reply_ctx)
        if not subtasks:
            unmatched_msg = (
                "🤖 Chưa nhận diện được lệnh này.\n"
                "• Bấm /help để xem bảng lệnh đa subagent song song.\n"
                "• Bạn có thể gửi nhiều lệnh cùng lúc (xuống dòng hoặc ngăn cách bằng `;` / `đồng thời`) "
                "hoặc Reply trực tiếp vào bất kỳ báo cáo / video nào!"
            )
            if send_tg:
                send_text(unmatched_msg, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": False, "handled": False, "reply_resolved": reply_ctx, "reply": unmatched_msg}

        parent_tid = str((reply_ctx or {}).get("task_id") or "")
        created: list[dict[str, Any]] = []
        futures: list[concurrent.futures.Future[Any]] = []
        instant_outputs: list[dict[str, Any]] = []

        # Create tasks & launch parallel workers
        bg_items: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
        for chunk_text, parsed in subtasks:
            agent = parsed["agent_type"]
            if agent == "system":
                out = self._run_system_intent(parsed, reply_ctx, chat_id, user_msg_id, send_tg=send_tg)
                instant_outputs.append(out)
                continue

            task = STORE.create_tg_task(
                {
                    "agent_type": agent,
                    "intent": parsed["intent"],
                    "parent_task_id": parent_tid,
                    "chat_id": chat_id or 0,
                    "user_msg_id": user_msg_id or 0,
                    "prompt_text": chunk_text,
                    "status": "queued",
                    "stage_msg": f"Đã nhận trên {'Research' if agent == 'research' else 'Render'} Subagent",
                    "context": {
                        "parent_task_id": parent_tid,
                        "replied_agent": (reply_ctx or {}).get("agent_type", ""),
                    },
                }
            )
            created.append(task)
            bg_items.append((task, chunk_text, parsed))
            if user_msg_id and len(subtasks) == 1:
                STORE.link_tg_message(user_msg_id, task["id"], agent, chat_id=chat_id or 0, role="user_cmd")

        # Send crisp threaded acknowledgement so user immediately sees parallel routing & Task IDs
        if send_tg and bg_items:
            if len(bg_items) > 1:
                ack_lines = [f"⚡ Đã nhận & chạy song song {len(bg_items)} tác vụ:"]
                for tk, ctxt, pr in bg_items:
                    sub_lbl = "Research Subagent" if tk["agent_type"] == "research" else "Render Subagent"
                    ack_lines.append(f"• {_agent_badge(tk['agent_type'], tk['id'], parent_tid)} ({sub_lbl}): {ctxt[:85]}")
                ack_lines.append("💡 Bạn có thể tiếp tục nhắn thêm lệnh khác hoặc Reply vào từng kết quả!")
                # Link ack to first task; each subagent will also send its own tagged result linked to its own task_id
                send_text(
                    "\n".join(ack_lines),
                    chat_id=chat_id,
                    reply_to_message_id=user_msg_id,
                    task_id=bg_items[0][0]["id"],
                    agent_type=bg_items[0][0]["agent_type"],
                    role="bot_ack",
                )
            else:
                tk, ctxt, pr = bg_items[0]
                sub_lbl = "🔎 Research Subagent" if tk["agent_type"] == "research" else "🎬 Render Subagent"
                ctx_note = f"\n📎 Bám ngữ cảnh reply từ `{parent_tid}` ({(reply_ctx or {}).get('intent') or (reply_ctx or {}).get('agent_type')})" if parent_tid else ""
                send_text(
                    f"{_agent_badge(tk['agent_type'], tk['id'], parent_tid)} {sub_lbl} đã nhận lệnh: {ctxt[:120]}{ctx_note}\n"
                    f"⏳ Đang xử lý song song — bạn có thể gửi tiếp tác vụ khác hoặc `/tasks` để theo dõi.",
                    chat_id=chat_id,
                    reply_to_message_id=user_msg_id,
                    task_id=tk["id"],
                    agent_type=tk["agent_type"],
                    role="bot_ack",
                )

        for tk, chunk_text, parsed in bg_items:
            ev = threading.Event()
            with self._lock:
                self._cancel_events[tk["id"]] = ev
            pool = self._research_pool if tk["agent_type"] == "research" else self._render_pool
            fut = pool.submit(
                self._execute_worker_task,
                tk["id"],
                tk["agent_type"],
                parsed,
                reply_ctx,
                chat_id,
                user_msg_id,
                send_tg,
                ev,
            )
            futures.append(fut)

        worker_results: list[Any] = []
        if not run_async and futures:
            for fut in concurrent.futures.as_completed(futures):
                worker_results.append(fut.result())

        return {
            "ok": True,
            "handled": True,
            "parallel_count": len(bg_items),
            "reply_resolved": reply_ctx,
            "tasks": [STORE.get_tg_task(t["id"]) or t for t in created],
            "instant_outputs": instant_outputs,
            "worker_results": worker_results,
        }

    # --- Instant System Coordinator Commands ---
    def _run_system_intent(
        self,
        parsed: dict[str, Any],
        reply_ctx: dict[str, Any] | None,
        chat_id: int | None,
        user_msg_id: int | None,
        send_tg: bool,
    ) -> dict[str, Any]:
        intent = parsed["intent"]

        if intent == "tasks_list":
            dash = self.get_dashboard(limit=15)
            rs = dash["subagents"]["research"]
            rd = dash["subagents"]["render"]
            lines = [
                "🤖 TRẠNG THÁI CÁC SUBAGENT SONG SONG",
                f"• {rs['label']}: {rs['active_count']}/{rs['max_workers']} đang chạy"
                + (f" ({', '.join(rs['active_task_ids'])})" if rs["active_task_ids"] else ""),
                f"• {rd['label']}: {rd['active_count']}/{rd['max_workers']} đang chạy"
                + (f" ({', '.join(rd['active_task_ids'])})" if rd["active_task_ids"] else ""),
                "",
                "📋 TÁC VỤ GẦN ĐÂY:",
            ]
            if not dash["tasks"]:
                lines.append("• Chưa có tác vụ nào.")
            for t in dash["tasks"][:12]:
                st_ic = {"running": "⏳", "queued": "🕒", "completed": "✅", "failed": "❌", "cancelled": "🛑"}.get(t["status"], "•")
                lines.append(
                    f"{st_ic} {_agent_badge(t['agent_type'], t['id'], t.get('parent_task_id', ''))} "
                    f"[{t['intent']}] {t['prompt_text'][:58]}\n   ↳ {t['stage_msg'][:90]}"
                )
            lines.append("\n💡 Reply vào bất kỳ báo cáo/video nào để thao tác đúng tác vụ đó, hoặc `/cancel <MÃ>` để hủy.")
            reply = "\n".join(lines)
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply, "dashboard": dash}

        if intent == "cancel_task":
            target = parsed.get("target") or (reply_ctx or {}).get("task_id") or ""
            if target:
                res = self.cancel_task(target)
                reply = (
                    f"🛑 Đã hủy tác vụ `{target}`"
                    + (f" (đã dừng jobs: {', '.join(res['stopped_jobs'])})" if res.get("stopped_jobs") else "")
                    if res.get("ok")
                    else f"⚠️ {res.get('error')}"
                )
            elif parsed.get("job_ids"):
                stopped = []
                for jid in parsed["job_ids"]:
                    try:
                        _studio_api("POST", f"/api/v1/jobs/{jid}/stop", {}, timeout=10)
                        stopped.append(jid)
                    except Exception:
                        pass
                reply = f"🛑 Đã gửi lệnh dừng job: {', '.join(stopped)}" if stopped else "⚠️ Không dừng được job."
            else:
                reply = "⚠️ Hãy truyền mã tác vụ (`/cancel RES-xxxxxx`) hoặc Reply `hủy` vào tin nhắn tác vụ muốn dừng."
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        if intent == "task_status":
            tid = parsed.get("target_task_id") or (reply_ctx or {}).get("task_id") or ""
            jids = list(parsed.get("job_ids") or (reply_ctx or {}).get("job_ids") or [])
            lines: list[str] = []
            if tid:
                tk = STORE.get_tg_task(tid)
                if tk:
                    lines.append(f"{_agent_badge(tk['agent_type'], tk['id'])} Trạng thái: {tk['status']} — {tk['stage_msg']}")
                    for jid in (tk.get("context") or {}).get("job_ids") or []:
                        if jid not in jids:
                            jids.append(jid)
            for jid in jids[:6]:
                try:
                    j = _studio_api("GET", f"/api/v1/jobs/{jid}", timeout=10)
                    lines.append(f"• {jid} ({j.get('job_name')}): {j.get('status')} · {round(j.get('progress') or 0)}% — {j.get('stage_msg')}")
                except Exception as exc:
                    lines.append(f"• {jid}: lỗi kiểm tra ({exc})")
            reply = "\n".join(lines) if lines else "ℹ️ Không tìm thấy tiến độ cho tin nhắn này. Dùng `/tasks` để xem toàn bộ."
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        if intent == "help":
            web_u = get_web_vault_capture_url() or "(chưa cấu hình)"
            reply = (
                "🤖 MUSE AGENT STUDIO — HỆ THỐNG ĐA SUBAGENT SONG SONG\n\n"
                "⚡ 2 NHÓM SUBAGENT CHẠY SONG SONG KHÔNG NGHẼN:\n"
                "• 🔎 Research Subagent (`[🔎 RES-xxxxxx]` — 4 luồng): `/scan`, `/kalo`, `/sp`, `/search`, `/crawl`, `/dl`\n"
                "• 🎬 Render Subagent (`[🎬 RND-xxxxxx]` — 4 luồng): `/video`, `/remux`, `/retry`, dừng job & tự gửi MP4 1080p\n\n"
                "📌 GỬI NHIỀU TÁC VỤ CÙNG LÚC:\n"
                "• Nhắn liên tiếp nhiều tin nhắn, HOẶC gộp 1 tin nhắn (xuống dòng / ngăn cách bằng `;` hoặc `đồng thời`):\n"
                "  `1. Quét kênh @daumegym31 20 video tuần qua crawl 2 kho`\n"
                "  `2. Tạo video 1738295463181518357 mẫu Gia dụng nv4`\n\n"
                "↩️ VUỐT REPLY VÀO BẤT KỲ BÁO CÁO / VIDEO NÀO:\n"
                "• Reply vào báo cáo `@daumegym31` → `tạo video 1, 2 mẫu TPCN nv4` hoặc `soi review số 1` hoặc `tải video 1`\n"
                "• Reply vào báo cáo KaloData → hỏi nối tiếp multi-turn hoặc `crawl hết`\n"
                "• Reply vào Video / Job render → `đổi sub SUB-006`, `retry cảnh 2`, `tiến độ`, `dừng`\n\n"
                f"🌐 Kho Web đồng bộ: {web_u}\n"
                "• /tasks · /cancel · /list · /templates · /status"
            )
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        if intent == "status":
            dash = self.get_dashboard(limit=5)
            kalo_st = get_kalodata_status()
            cho_st = get_chocode_status(check_health=True)
            web_u = get_web_vault_capture_url()
            studio_line = "⚠️ Chưa kết nối được server localhost:18630"
            try:
                h = _studio_api("GET", "/api/v1/health", timeout=8)
                studio_line = (
                    f"✅ Online · Acc Muse: {h.get('accounts_live')}/{h.get('accounts_total')} · "
                    f"Job đang render: {h.get('active_jobs')} · Kho SP: {h.get('products_count')} · "
                    f"Ổ trống: {h.get('disk_free_gb')} GB"
                )
            except Exception:
                pass
            rs = dash["subagents"]["research"]
            rd = dash["subagents"]["render"]
            reply = (
                "📊 TRẠNG THÁI MUSE STUDIO & MULTI-SUBAGENT\n"
                f"• Studio Server: {studio_line}\n"
                f"• 🔎 Research Subagent: {rs['active_count']}/{rs['max_workers']} luồng đang chạy\n"
                f"• 🎬 Render Subagent: {rd['active_count']}/{rd['max_workers']} luồng đang chạy\n"
                f"• KaloData AI: {'✅ OK (' + kalo_st['token_preview'] + ')' if kalo_st['configured'] else '❌ Chưa có Token'}\n"
                f"• ChoCode (145 API): {'✅ Health OK (' + cho_st['key_preview'] + ')' if cho_st.get('health_ok') else '⚠️ Chưa sẵn sàng'}\n"
                f"• Quota ChoCode còn: {cho_st.get('quota_remaining') or '—'}\n"
                f"• Kho Web đồng bộ: {web_u or 'Chưa cấu hình'}"
            )
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        if intent == "list_ids":
            sess = _build_scoped_session(reply_ctx)
            pids = sess.get("last_product_ids") or []
            pmap = sess.get("last_products") or {}
            if not pids:
                reply = "📭 Chưa có danh sách Product ID nào. Hãy chạy `/scan @daumegym31` hoặc `/search <từ khóa>`."
            else:
                lines = [f"📋 DANH SÁCH {len(pids)} PRODUCT ID:"]
                for i, pid in enumerate(pids, 1):
                    info = pmap.get(pid) or {}
                    lines.append(f"#{i} `{pid}` — {(info.get('title') or '')[:65]}")
                lines.append("\n📋 Copy nhanh:\n" + "\n".join(pids))
                reply = "\n".join(lines)
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply, "product_ids": pids}

        if intent == "list_templates":
            tpls = REGISTRY.list_video_templates()
            lines = ["📚 DANH SÁCH VIDEO TEMPLATES:"]
            for t in tpls:
                lines.append(f"• #{t.get('code')} — {t.get('name')} (`{t.get('id')}`) · {t.get('scenes_per_video')}×{t.get('scene_duration_sec')}s")
            try:
                chars = _studio_api("GET", "/api/v1/characters", timeout=8).get("characters") or []
                lines.append("\n🧑 NHÂN VẬT KOC:")
                for c in chars:
                    lines.append(f"• `{c['id']}` — {c.get('name')} ({c.get('region') or c.get('tone') or ''})")
            except Exception:
                pass
            reply = "\n".join(lines)
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        if intent == "set_web_url":
            url = parsed.get("url") or ""
            if not url.startswith("http"):
                reply = "⚠️ Cú pháp: `/setweb https://tt.leviettung01.workers.dev/c/<api_key>`"
            else:
                save_web_vault_capture_url(url)
                reply = f"✅ Đã lưu link Web Vault: {url}"
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        if intent == "set_key":
            prov = parsed.get("provider", "")
            val = parsed.get("value", "")
            try:
                if prov in ("kalo", "kalodata"):
                    r = save_kalodata_token(val)
                    reply = f"✅ Đã cập nhật KaloData Token ({r['token_preview']})"
                elif prov in ("cho", "chocode"):
                    r = save_chocode_api_key(val)
                    reply = f"✅ Đã cập nhật ChoCode API Key ({r['key_preview']})"
                else:
                    reply = "⚠️ Cú pháp: `/setkey kalo <token>` hoặc `/setkey chocode <api_key>`"
            except Exception as exc:
                reply = f"❌ Lỗi lưu khóa: {exc}"
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id)
            return {"ok": True, "intent": intent, "reply": reply}

        return {"ok": False, "intent": intent, "reply": ""}

    # --- Parallel Subagent Worker Execution ---
    def _execute_worker_task(
        self,
        tid: str,
        agent_type: str,
        parsed: dict[str, Any],
        reply_ctx: dict[str, Any] | None,
        chat_id: int | None,
        user_msg_id: int | None,
        send_tg: bool,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        active_set = self._active_research if agent_type == "research" else self._active_render
        with self._lock:
            active_set.add(tid)
        parent_tid = str((reply_ctx or {}).get("task_id") or "")
        badge = _agent_badge(agent_type, tid, parent_tid)
        try:
            STORE.update_tg_task(tid, status="running", stage_msg="Đang thực thi...")
            push_log(f"{badge} Bắt đầu tác vụ {parsed['intent']}", "info", f"tg_{agent_type}")
            if agent_type == "research":
                out = self._run_research_worker(tid, badge, parsed, reply_ctx, chat_id, user_msg_id, send_tg, cancel_event)
            else:
                out = self._run_render_worker(tid, badge, parsed, reply_ctx, chat_id, user_msg_id, send_tg, cancel_event)

            if cancel_event.is_set():
                STORE.update_tg_task(tid, status="cancelled", stage_msg="Đã hủy")
            elif out.get("ok", True):
                STORE.update_tg_task(
                    tid,
                    status="completed",
                    stage_msg=out.get("stage_msg") or "Hoàn tất",
                    result_summary=(out.get("reply") or "")[:1800],
                    context=out.get("context") or {},
                )
            else:
                STORE.update_tg_task(
                    tid,
                    status="failed",
                    stage_msg="Thất bại",
                    error=str(out.get("error") or out.get("reply") or "Lỗi"),
                )
            return {"task_id": tid, "agent_type": agent_type, **out}
        except Exception as exc:
            err_txt = f"{badge} ❌ Lỗi thực thi ({parsed.get('intent')}): {exc}"
            STORE.update_tg_task(tid, status="failed", stage_msg="Lỗi ngoại lệ", error=str(exc))
            if send_tg:
                try:
                    send_text(err_txt, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type=agent_type)
                except Exception:
                    pass
            return {"ok": False, "task_id": tid, "agent_type": agent_type, "error": str(exc), "reply": err_txt}
        finally:
            with self._lock:
                active_set.discard(tid)
                self._cancel_events.pop(tid, None)

    # --- 🔎 Research Subagent Worker ---
    def _run_research_worker(
        self,
        tid: str,
        badge: str,
        parsed: dict[str, Any],
        reply_ctx: dict[str, Any] | None,
        chat_id: int | None,
        user_msg_id: int | None,
        send_tg: bool,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        intent = parsed["intent"]
        sess = _build_scoped_session(reply_ctx)

        if intent == "scan_creator":
            uname = parsed["username"]
            cap_url = parsed.get("capture_url")
            if cap_url:
                save_web_vault_capture_url(cap_url)
            STORE.update_tg_task(tid, stage_msg=f"Đang quét @{uname} & crawl 2 kho (Tool + Web)...")
            if send_tg:
                send_chat_action("typing", chat_id=chat_id)
            res = scan_creator_top_videos_and_crawl(
                username=uname,
                limit=parsed.get("limit", 20),
                days=parsed.get("days"),
                sort_by=parsed.get("sort_by", "views"),
                crawl_local=parsed.get("crawl_local", True),
                sync_web=parsed.get("sync_web", True),
                capture_url=cap_url,
                source_label=f"🤖 TG {tid} @{uname}",
            )
            pmap = {p["product_id"]: p for p in res.get("unique_products") or []}
            vids_slim = [
                {"aweme_id": v["aweme_id"], "video_url": v["video_url"], "play_count": v["play_count"]}
                for v in (res.get("videos") or [])
            ]
            ctx = {
                "username": uname,
                "product_ids": res.get("product_ids") or [],
                "products": pmap,
                "videos": vids_slim,
            }
            save_tg_session({"last_creator": uname, "last_product_ids": ctx["product_ids"], "last_products": pmap, "last_videos": vids_slim})
            reply = f"{badge}\n" + format_scan_creator_report(res)
            reply += "\n💡 Vuốt Reply tin nhắn này để tạo video / soi SP / tải MP4 đúng danh sách này!"
            if send_tg and not cancel_event.is_set():
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
            # Optional immediate chained video creation if user explicitly commanded "tạo video luôn"
            if parsed.get("auto_video") and ctx["product_ids"] and not cancel_event.is_set():
                self.submit_incoming_message(
                    {
                        "text": parsed.get("raw") or "tạo video tất cả",
                        "chat_id": chat_id,
                        "message_id": user_msg_id,
                        "reply_to": {"message_id": 0, "text": f"{badge}\n" + "\n".join(ctx["product_ids"])},
                    },
                    send_tg=send_tg,
                    run_async=True,
                )
            return {
                "ok": True,
                "stage_msg": f"Xong @{uname}: {res['returned_videos_count']} vid · {len(ctx['product_ids'])} SP",
                "reply": reply,
                "context": ctx,
            }

        if intent == "kalodata":
            query = (parsed.get("query") or "").strip()
            kalo_tid = parsed.get("task_id") or (reply_ctx or {}).get("kalodata_task_id") or None
            if not query:
                reply = f"{badge} ⚠️ Thiếu câu hỏi phân tích cho KaloData."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
                return {"ok": False, "reply": reply}
            STORE.update_tg_task(tid, stage_msg=f"Đang hỏi KaloData AI{' (multi-turn)' if kalo_tid else ''}...")
            res = KALO.ask(query, task_id=kalo_tid, trial_mode=True, auto_fallback_trial=True, max_wait_sec=180.0)
            md = res.get("markdown") or ""
            pids = (res.get("extracted_ids") or {}).get("product_ids") or []
            pmap = {pid: {"product_id": pid, "title": "", "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}"} for pid in pids}
            crawl_lines: list[str] = []
            if pids and parsed.get("crawl"):
                STORE.update_tg_task(tid, stage_msg=f"Đang crawl {len(pids)} SP từ KaloData về 2 kho...")
                for pid in pids[:15]:
                    cr = crawl_to_both_warehouses(pid, capture_url=parsed.get("capture_url"), source_label=f"🤖 TG {tid}")
                    t = (cr.get("local_product") or {}).get("title") or ""
                    pmap[pid]["title"] = t
                    crawl_lines.append(f"• `{pid}` {t[:50]} | Tool:{'✅' if cr['local_ok'] else '❌'} | Web:{'✅' if cr['web_ok'] else '❌'}")
            ctx = {"kalodata_task_id": res.get("task_id") or "", "product_ids": pids, "products": pmap}
            if pids:
                save_tg_session({"last_product_ids": pids, "last_products": pmap, "last_kalodata_task_id": ctx["kalodata_task_id"]})
            reply = f"{badge}\n{md}"
            if pids:
                reply += "\n\n📋 PRODUCT ID PHÁT HIỆN:\n" + "\n".join(f"#{i} {p}" for i, p in enumerate(pids, 1))
                if crawl_lines:
                    reply += "\n\n🛍️ KẾT QUẢ CRAWL 2 KHO:\n" + "\n".join(crawl_lines)
            reply += "\n\n💡 Vuốt Reply tin nhắn này để hỏi nối tiếp KaloData, `crawl hết`, hoặc `tạo video 1, 2`!"
            if send_tg and not cancel_event.is_set():
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
            return {"ok": res.get("status") != "error", "stage_msg": f"KaloData xong ({len(pids)} SP)", "reply": reply, "context": ctx}

        if intent == "product_info":
            pids = _resolve_pids_from_tokens(parsed.get("target") or "", sess)
            if not pids:
                reply = f"{badge} ⚠️ Không xác định được Product ID. Hãy truyền ID hoặc Reply vào danh sách SP."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
                return {"ok": False, "reply": reply}
            pid = pids[0]
            action = parsed.get("action") or "affiliate_info"
            STORE.update_tg_task(tid, stage_msg=f"Soi ChoCode ({action}) cho SP {pid}...")
            if action == "detail":
                data = CHOCODE.get_product_detail(pid)
            elif action == "skus":
                data = CHOCODE.get_product_skus(pid)
            elif action == "reviews":
                data = CHOCODE.get_product_reviews(pid, size=20)
            elif action == "affiliate_videos":
                data = CHOCODE.get_product_affiliate_videos(pid, count=10)
            elif action == "share_link":
                data = CHOCODE.get_affiliate_share_link(pid)
            else:
                data = CHOCODE.get_product_affiliate_info(pid)
            pretty = json.dumps(data, ensure_ascii=False, indent=2)
            reply = (
                f"{badge} 🛍️ CHOCODE ({action}) — SP `{pid}`\n"
                f"🔗 https://shop.tiktok.com/vn/pdp/{pid} · Quota còn: {CHOCODE.last_quota_remaining or '—'}\n\n"
                f"{pretty[:3100]}"
            )
            if send_tg and not cancel_event.is_set():
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
            return {"ok": True, "stage_msg": f"Đã soi {action} SP {pid}", "reply": reply, "context": {"product_ids": [pid]}}

        if intent == "search":
            kw = (parsed.get("keyword") or "").strip()
            STORE.update_tg_task(tid, stage_msg=f"Tìm kiếm '{kw}' trên TikTok Shop...")
            data = CHOCODE.search_shop_products(kw, count=int(parsed.get("count") or 15))
            items = data.get("products") or data.get("items") or (data.get("data") if isinstance(data.get("data"), list) else []) or []
            found_ids: list[str] = []
            pmap: dict[str, dict[str, Any]] = {}
            lines = [f"{badge} 🔎 TÌM KIẾM TIKTOK SHOP: '{kw}' (Quota còn: {CHOCODE.last_quota_remaining or '—'})"]
            for it in items[:15]:
                if not isinstance(it, dict):
                    continue
                pid = str(it.get("product_id") or it.get("id") or "")
                if not pid:
                    continue
                if pid not in found_ids:
                    found_ids.append(pid)
                title = str(it.get("title") or it.get("product_name") or "")[:75]
                pmap[pid] = {"product_id": pid, "title": title, "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}"}
                lines.append(f"#{len(found_ids)} `{pid}` — {title}\n   🔗 https://shop.tiktok.com/vn/pdp/{pid}")
            if not found_ids:
                for pid in (extract_ids_from_text(json.dumps(data, ensure_ascii=False)).get("product_ids") or [])[:15]:
                    found_ids.append(pid)
                    pmap[pid] = {"product_id": pid, "title": "", "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}"}
                    lines.append(f"#{len(found_ids)} `{pid}` — https://shop.tiktok.com/vn/pdp/{pid}")
            if found_ids:
                save_tg_session({"last_product_ids": found_ids, "last_products": pmap})
                lines.append("\n📋 Copy nhanh ID:\n" + "\n".join(found_ids))
                lines.append("\n💡 Reply tin nhắn này với `crawl tất cả` hoặc `tạo video 1, 2`!")
            reply = "\n".join(lines)
            if send_tg and not cancel_event.is_set():
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
            return {"ok": True, "stage_msg": f"Tìm thấy {len(found_ids)} SP", "reply": reply, "context": {"product_ids": found_ids, "products": pmap}}

        if intent == "crawl":
            raw = parsed.get("raw") or ""
            pids = _resolve_pids_from_tokens(raw, sess)
            cap_url = parsed.get("capture_url")
            if cap_url:
                save_web_vault_capture_url(cap_url)
            url_m = re.findall(r"https?://(?:vt|vm|shop|www)\.tiktok\.com/[^\s]+", raw)
            targets = pids or url_m
            if not targets:
                reply = f"{badge} ⚠️ Không tìm thấy Product ID/Link để crawl."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
                return {"ok": False, "reply": reply}
            STORE.update_tg_task(tid, stage_msg=f"Đang crawl {len(targets)} SP về 2 kho (Tool + Web)...")
            lines = [f"{badge} ✅ KẾT QUẢ CRAWL {len(targets)} SẢN PHẨM (TOOL + WEB):"]
            new_pids: list[str] = []
            pmap: dict[str, dict[str, Any]] = dict(sess.get("last_products") or {})
            for idx, t in enumerate(targets, 1):
                if cancel_event.is_set():
                    break
                cr = crawl_to_both_warehouses(t, capture_url=cap_url, source_label=f"🤖 TG {tid}")
                pid = cr["product_id"]
                if pid and pid not in new_pids:
                    new_pids.append(pid)
                lp = cr.get("local_product") or {}
                if pid:
                    pmap[pid] = {
                        "product_id": pid,
                        "title": lp.get("title") or (pmap.get(pid) or {}).get("title", ""),
                        "price": lp.get("price", ""),
                        "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}",
                    }
                lines.append(
                    f"#{idx} `{pid}` — {(lp.get('title') or '')[:65]}\n"
                    f"   • Tool: {'✅ ' + str(lp.get('images_count', 0)) + ' ảnh' if cr['local_ok'] else '❌ ' + cr['local_error'][:50]} | "
                    f"Web: {'✅' if cr['web_ok'] else '❌ ' + cr['web_error'][:40]}"
                )
            if new_pids:
                save_tg_session({"last_product_ids": new_pids, "last_products": pmap})
                lines.append("\n📋 Copy nhanh ID:\n" + "\n".join(new_pids))
                lines.append("\n💡 Reply tin nhắn này với `tạo video tất cả` hoặc `tạo video 1, 2`!")
            reply = "\n".join(lines)
            if send_tg and not cancel_event.is_set():
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
            return {"ok": True, "stage_msg": f"Đã crawl {len(new_pids)} SP", "reply": reply, "context": {"product_ids": new_pids, "products": pmap}}

        if intent == "download_video":
            raw = parsed.get("raw") or ""
            aid = extract_aweme_id(raw)
            if not aid:
                m_idx = re.search(r"\b(\d{1,2})\b", raw)
                vids = sess.get("last_videos") or []
                if m_idx and 1 <= int(m_idx.group(1)) <= len(vids):
                    aid = str(vids[int(m_idx.group(1)) - 1].get("aweme_id") or "")
            if not aid:
                reply = f"{badge} ⚠️ Thiếu aweme_id, link TikTok hoặc STT video."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="research")
                return {"ok": False, "reply": reply}
            STORE.update_tg_task(tid, stage_msg=f"Đang tải MP4 không logo #{aid}...")
            dl = CHOCODE.download_video_no_watermark(aid)
            reply = f"{badge} ✅ Đã tải MP4 không logo `{dl['aweme_id']}` ({dl['size_mb']} MB)\n📁 {dl['saved_to']}"
            if send_tg and not cancel_event.is_set():
                send_video(
                    dl["saved_to"],
                    caption=f"🎬 Video không logo #{dl['aweme_id']} ({dl['size_mb']} MB)",
                    chat_id=chat_id,
                    reply_to_message_id=user_msg_id,
                    task_id=tid,
                    agent_type="research",
                    extra={"aweme_id": dl["aweme_id"]},
                )
            return {"ok": True, "stage_msg": f"Đã tải MP4 #{aid}", "reply": reply, "context": {"videos": [{"aweme_id": dl["aweme_id"]}]}}

        return {"ok": False, "error": f"Intent research không hỗ trợ: {intent}"}

    # --- 🎬 Render Subagent Worker ---
    def _run_render_worker(
        self,
        tid: str,
        badge: str,
        parsed: dict[str, Any],
        reply_ctx: dict[str, Any] | None,
        chat_id: int | None,
        user_msg_id: int | None,
        send_tg: bool,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        intent = parsed["intent"]
        raw_text = parsed.get("raw") or ""
        sess = _build_scoped_session(reply_ctx)

        if intent == "stop_job":
            jids = list(parsed.get("job_ids") or (reply_ctx or {}).get("job_ids") or [])
            if not jids:
                reply = f"{badge} ⚠️ Không tìm thấy job_id để dừng. Hãy Reply vào tin nhắn/video job cần dừng."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="render")
                return {"ok": False, "reply": reply}
            stopped = []
            for jid in jids:
                try:
                    _studio_api("POST", f"/api/v1/jobs/{jid}/stop", {}, timeout=12)
                    stopped.append(jid)
                except Exception:
                    pass
            reply = f"{badge} 🛑 Đã dừng các job: {', '.join(stopped)}"
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="render")
            return {"ok": True, "stage_msg": f"Đã dừng {len(stopped)} job", "reply": reply, "context": {"job_ids": stopped}}

        if intent == "remux_job":
            jids = list((reply_ctx or {}).get("job_ids") or re.findall(r"\b(job_[a-f0-9]{12})\b", raw_text))
            if not jids:
                reply = f"{badge} ⚠️ Hãy Reply vào video/job muốn Remux hoặc truyền `job_xxx` (VD: `/remux SUB-006 top_right_compact`)."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="render")
                return {"ok": False, "reply": reply}
            jid = jids[0]
            pp: dict[str, Any] = {}
            m_sub = re.search(r"\b(SUB-\d{3})\b", raw_text, re.IGNORECASE)
            if m_sub:
                pp["subtitle"] = {"enabled": True, "template_id": m_sub.group(1).upper()}
            for lay in ("top_left_compact", "top_right_compact", "top_left", "cta_white_card", "health_center_showcase", "none"):
                if lay in raw_text.lower():
                    pp["product_slide_overlay"] = {"enabled": lay != "none", "layout": lay}
                    break
            if any(w in raw_text.lower() for w in ("tắt ảnh", "tat anh", "bỏ ảnh góc", "bo anh goc")):
                pp["product_slide_overlay"] = {"enabled": False, "layout": "none"}
            STORE.update_tg_task(tid, stage_msg=f"Đang Fast Remux 2s cho {jid}...")
            rmx = _studio_api("POST", f"/api/v1/jobs/{jid}/remux", {"post_production": pp}, timeout=60)
            vpath = rmx.get("video_path") or ""
            reply = f"{badge} ⚡ Fast Remux xong trong {rmx.get('elapsed_sec', '?')}s cho `{jid}`!"
            if send_tg:
                if vpath and pathlib.Path(vpath).is_file():
                    send_video(
                        vpath,
                        caption=f"⚡ Remux {jid}",
                        chat_id=chat_id,
                        reply_to_message_id=user_msg_id,
                        task_id=tid,
                        agent_type="render",
                        extra={"job_id": jid},
                    )
                else:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="render")
            return {"ok": True, "stage_msg": f"Remux xong {jid}", "reply": reply, "context": {"job_ids": [jid]}}

        if intent in ("retry_scene", "retry_job"):
            jids = list((reply_ctx or {}).get("job_ids") or re.findall(r"\b(job_[a-f0-9]{12})\b", raw_text))
            if not jids:
                reply = f"{badge} ⚠️ Hãy Reply vào video/job muốn Retry hoặc truyền `job_xxx`."
                if send_tg:
                    send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="render")
                return {"ok": False, "reply": reply}
            jid = jids[0]
            if intent == "retry_scene":
                snums = parsed.get("scene_numbers") or [1]
                STORE.update_tg_task(tid, stage_msg=f"Đang retry cảnh {snums} của {jid}...")
                _studio_api("POST", f"/api/v1/jobs/{jid}/retry-scene", {"scene_numbers": snums}, timeout=30)
                note = f"đã gửi lệnh render lại cảnh {snums} của `{jid}`"
            else:
                STORE.update_tg_task(tid, stage_msg=f"Đang chạy lại job {jid} (giữ cảnh đã xong)...")
                _studio_api("POST", f"/api/v1/jobs/{jid}/retry", {}, timeout=30)
                note = f"đã gửi lệnh chạy lại `{jid}` (giữ lại các cảnh đã xong)"
            if send_tg:
                send_text(
                    f"{badge} ↻ {note}. Đang theo dõi và sẽ tự gửi video mới khi xong!",
                    chat_id=chat_id,
                    reply_to_message_id=user_msg_id,
                    task_id=tid,
                    agent_type="render",
                    extra={"job_id": jid},
                )
            watch_out = self._wait_and_deliver_jobs(tid, badge, [jid], chat_id, user_msg_id, send_tg, cancel_event, allow_resend=True)
            return {"ok": True, "stage_msg": f"Retry hoàn tất {jid}", "reply": watch_out["summary"], "context": {"job_ids": [jid]}}

        # Default Render Intent: create_video
        pids = _resolve_pids_from_tokens(raw_text, sess)
        if not pids:
            reply = (
                f"{badge} ⚠️ Chưa xác định được Product ID cần tạo video.\n"
                "Hãy Reply vào một báo cáo quét kênh/KaloData (VD: `tạo video 1, 2` hoặc `tạo video tất cả`) "
                "hoặc gửi trực tiếp `/video 1737975084187616629`."
            )
            if send_tg:
                send_text(reply, chat_id=chat_id, reply_to_message_id=user_msg_id, task_id=tid, agent_type="render")
            return {"ok": False, "reply": reply}

        versions = 1
        m_ver = re.search(r"(\d)\s*(?:bản|ban|phiên bản|phien ban|ver|version)", raw_text.lower())
        if m_ver:
            versions = max(1, min(3, int(m_ver.group(1))))

        last_prods = sess.get("last_products") or {}
        first_title = (last_prods.get(pids[0]) or {}).get("title", "")
        tpl_id, tpl_name = _resolve_template_from_text(raw_text, sample_title=first_title)
        char_id = _resolve_character_from_text(raw_text)

        items: list[dict[str, Any]] = []
        for pid in pids:
            for v_idx in range(1, versions + 1):
                items.append(
                    {
                        "product_id": pid,
                        "template_id": tpl_id,
                        "character_id": char_id,
                        "job_name": f"{pid}_{char_id}_v{v_idx}",
                    }
                )

        STORE.update_tg_task(
            tid,
            stage_msg=f"Đang gửi {len(items)} job ({tpl_name} · {char_id}) sang Muse Studio...",
            context={"product_ids": pids, "template_id": tpl_id, "character_id": char_id},
        )
        if len(items) == 1:
            resp = _studio_api("POST", "/api/v1/jobs", {**items[0], "run_async": True}, timeout=30)
            created_jobs = [resp["job"]]
        else:
            resp = _studio_api(
                "POST",
                "/api/v1/jobs/batch",
                {"defaults": {"template_id": tpl_id, "character_id": char_id}, "items": items, "run_async": True},
                timeout=30,
            )
            created_jobs = resp.get("jobs") or []

        jids = [str(j["id"]) for j in created_jobs if isinstance(j, dict) and j.get("id")]
        ctx = {
            "product_ids": pids,
            "products": {pid: last_prods.get(pid) or {"product_id": pid} for pid in pids},
            "job_ids": jids,
            "template_id": tpl_id,
            "character_id": char_id,
        }
        STORE.update_tg_task(tid, stage_msg=f"Đang render {len(jids)} video ({tpl_name} · {char_id})...", context=ctx)

        queued_lines = [
            f"{badge} 🎬 Đã xếp hàng {len(jids)} video trên Muse Studio!",
            f"• Mẫu: {tpl_name} (`{tpl_id}`) · KOC: `{char_id}`",
        ]
        for j in created_jobs:
            queued_lines.append(f"• `{j.get('id')}` — {j.get('job_name')}")
        queued_lines.append("💡 Reply tin nhắn này để hỏi `tiến độ`, `dừng`, hoặc sau khi ra video có thể Reply `đổi sub SUB-006` / `retry cảnh 2`!")
        if send_tg:
            send_text(
                "\n".join(queued_lines),
                chat_id=chat_id,
                reply_to_message_id=user_msg_id,
                task_id=tid,
                agent_type="render",
                role="bot_queued",
                extra={"job_id": jids[0] if len(jids) == 1 else ""},
            )

        if not send_tg:
            summary = f"Đã xếp hàng {len(jids)} video ({tpl_name} · {char_id})"
            return {
                "ok": True,
                "stage_msg": summary,
                "reply": "\n".join(queued_lines),
                "context": ctx,
                "job_ids": jids,
            }

        # Watch jobs concurrently inside this Render Subagent worker thread and deliver MP4s as they finish
        watch_out = self._wait_and_deliver_jobs(tid, badge, jids, chat_id, user_msg_id, send_tg, cancel_event)
        return {
            "ok": watch_out["completed_count"] > 0 or not jids,
            "stage_msg": watch_out["summary"],
            "reply": watch_out["summary"],
            "context": ctx,
            "job_ids": jids,
        }

    def _wait_and_deliver_jobs(
        self,
        tid: str,
        badge: str,
        job_ids: list[str],
        chat_id: int | None,
        user_msg_id: int | None,
        send_tg: bool,
        cancel_event: threading.Event,
        allow_resend: bool = False,
    ) -> dict[str, Any]:
        pending = list(job_ids)
        done_jobs: list[str] = []
        failed_notes: list[str] = []
        deadline = time.time() + 3600 * 3

        while pending and time.time() < deadline and not cancel_event.is_set():
            time.sleep(10)
            if cancel_event.is_set():
                break
            prog_parts: list[str] = []
            for jid in list(pending):
                try:
                    j = _studio_api("GET", f"/api/v1/jobs/{jid}", timeout=15)
                except Exception:
                    continue
                st = j.get("status")
                if st == "completed":
                    pending.remove(jid)
                    done_jobs.append(jid)
                    vpath = j.get("final_video_path") or ""
                    if send_tg and vpath and pathlib.Path(vpath).is_file():
                        if allow_resend or _mark_job_sent(jid):
                            try:
                                send_video(
                                    vpath,
                                    caption=f"{j.get('job_name') or jid}",
                                    chat_id=chat_id,
                                    reply_to_message_id=user_msg_id,
                                    task_id=tid,
                                    agent_type="render",
                                    extra={"job_id": jid, "product_id": str(j.get("product_id") or "")},
                                )
                            except Exception as exc:
                                failed_notes.append(f"Gửi MP4 {jid} lỗi: {exc}")
                elif st in ("failed", "stopped"):
                    pending.remove(jid)
                    failed_notes.append(f"❌ `{jid}` ({j.get('product_id') or j.get('job_name')}): {j.get('error') or st}")
                else:
                    prog_parts.append(f"{jid[-4:]}:{round(j.get('progress') or 0)}%")
            if prog_parts:
                STORE.update_tg_task(
                    tid,
                    stage_msg=f"Hoàn tất {len(done_jobs)}/{len(job_ids)} · Đang chạy: {', '.join(prog_parts[:4])}",
                )

        summary = f"Hoàn tất {len(done_jobs)}/{len(job_ids)} video" + (f" · Lỗi: {len(failed_notes)}" if failed_notes else "")
        if send_tg and failed_notes and not cancel_event.is_set():
            send_text(
                f"{badge} ⚠️ Có job chưa hoàn tất:\n" + "\n".join(failed_notes) + "\n💡 Reply `chạy lại` hoặc `retry cảnh <số>` để xử lý tiếp.",
                chat_id=chat_id,
                reply_to_message_id=user_msg_id,
                task_id=tid,
                agent_type="render",
            )
        return {"completed_count": len(done_jobs), "failed_count": len(failed_notes), "summary": summary}


TELEGRAM_ORCHESTRATOR = TelegramOrchestrator()
