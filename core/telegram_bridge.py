import argparse
import json
import pathlib
import sys
import time
from typing import Any

import requests

from .config import DATA_DIR, MEDIA_DIR

BRIDGE_CFG_FILE = DATA_DIR / "telegram_bridge.json"
TG_IN_DIR = MEDIA_DIR / "telegram_in"


def load_bridge_config() -> dict[str, Any]:
    if not BRIDGE_CFG_FILE.is_file():
        return {}
    return json.loads(BRIDGE_CFG_FILE.read_text(encoding="utf-8"))


def save_bridge_config(cfg: dict[str, Any]) -> None:
    BRIDGE_CFG_FILE.parent.mkdir(parents=True, exist_ok=True)
    BRIDGE_CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _api_url(token: str, method: str) -> str:
    return f"https://api.telegram.org/bot{token}/{method}"


def _require_cfg(need_chat: bool = True) -> dict[str, Any]:
    cfg = load_bridge_config()
    if not cfg.get("bot_token"):
        raise RuntimeError(f"Thiếu bot_token trong {BRIDGE_CFG_FILE}")
    if need_chat and not cfg.get("chat_id"):
        raise RuntimeError("Chưa có chat_id. Hãy nhắn /start cho bot Telegram trước.")
    return cfg


def _record_sent_link(
    sent_obj: Any,
    chat_id: int,
    task_id: str = "",
    agent_type: str = "",
    role: str = "bot_result",
    extra: dict[str, Any] | None = None,
) -> None:
    if not task_id or not isinstance(sent_obj, dict):
        return
    mid = sent_obj.get("message_id")
    if not mid:
        return
    try:
        from .store import STORE

        STORE.link_tg_message(
            message_id=int(mid),
            task_id=task_id,
            agent_type=agent_type or "research",
            chat_id=int(chat_id or 0),
            role=role,
            extra=extra,
        )
    except Exception:
        pass


def send_chat_action(action: str = "typing", chat_id: int | None = None) -> None:
    cfg = _require_cfg(need_chat=(chat_id is None))
    cid = chat_id or cfg["chat_id"]
    try:
        requests.post(
            _api_url(cfg["bot_token"], "sendChatAction"),
            json={"chat_id": cid, "action": action},
            timeout=8,
        )
    except Exception:
        pass


def send_text(
    text: str,
    chat_id: int | None = None,
    parse_mode: str | None = None,
    reply_to_message_id: int | None = None,
    task_id: str = "",
    agent_type: str = "",
    role: str = "bot_result",
    extra: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    cfg = _require_cfg(need_chat=(chat_id is None))
    cid = chat_id or cfg["chat_id"]
    token = cfg["bot_token"]
    chunks = [text[i : i + 3900] for i in range(0, len(text), 3900)] or [""]
    results = []
    for idx, chunk in enumerate(chunks):
        payload: dict[str, Any] = {"chat_id": cid, "text": chunk}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_to_message_id and idx == 0:
            payload["reply_to_message_id"] = int(reply_to_message_id)
            payload["allow_sending_without_reply"] = True
        r = requests.post(_api_url(token, "sendMessage"), json=payload, timeout=20)
        data = r.json()
        if not data.get("ok") and parse_mode:
            payload.pop("parse_mode", None)
            r = requests.post(_api_url(token, "sendMessage"), json=payload, timeout=20)
            data = r.json()
        if not data.get("ok") and payload.get("reply_to_message_id"):
            payload.pop("reply_to_message_id", None)
            payload.pop("allow_sending_without_reply", None)
            r = requests.post(_api_url(token, "sendMessage"), json=payload, timeout=20)
            data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram sendMessage lỗi: {data}")
        msg_res = data["result"]
        _record_sent_link(msg_res, cid, task_id=task_id, agent_type=agent_type, role=role, extra=extra)
        results.append(msg_res)
    return results


def send_photo(
    path: str,
    caption: str = "",
    chat_id: int | None = None,
    reply_to_message_id: int | None = None,
    task_id: str = "",
    agent_type: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = _require_cfg(need_chat=(chat_id is None))
    cid = chat_id or cfg["chat_id"]
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy ảnh: {path}")
    send_chat_action("upload_photo", cid)
    form_data: dict[str, Any] = {"chat_id": str(cid), "caption": caption[:1000]}
    if reply_to_message_id:
        form_data["reply_to_message_id"] = str(int(reply_to_message_id))
        form_data["allow_sending_without_reply"] = "true"
    with p.open("rb") as f:
        r = requests.post(
            _api_url(cfg["bot_token"], "sendPhoto"),
            data=form_data,
            files={"photo": (p.name, f)},
            timeout=60,
        )
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram sendPhoto lỗi: {data}")
    _record_sent_link(data["result"], cid, task_id=task_id, agent_type=agent_type, role="bot_photo", extra=extra)
    return data["result"]


def _format_video_caption(p: pathlib.Path, caption: str, cfg: dict[str, Any], task_tag: str = "") -> str:
    mode = cfg.get("video_caption_mode")
    prefix = f"{task_tag}\n" if task_tag and task_tag not in (caption or "") else ""
    if mode == "filename_only":
        return f"{prefix}{p.name}"[:1000]
    if mode == "filename_pid_title":
        pid = p.name.split("_", 1)[0] if "_" in p.name else ""
        title = ""
        if pid and pid.isdigit():
            try:
                import sqlite3

                db_p = DATA_DIR / "studio.db"
                if db_p.is_file():
                    with sqlite3.connect(str(db_p)) as conn:
                        row = conn.execute("SELECT title FROM products WHERE product_id=?", (pid,)).fetchone()
                        if row and row[0]:
                            title = str(row[0]).strip()
            except Exception:
                pass
        lines = []
        if pid and pid.isdigit():
            lines.append(f"🆔 ID: {pid}")
        if title:
            lines.append(f"📦 Sản phẩm: {title[:300]}")
        elif caption and caption != p.name:
            lines.append(caption)
        if not lines:
            lines.append(p.name)
        return "\n".join(lines)[:1000]
    return f"{prefix}{caption or p.name}"[:1000]


def send_video(
    path: str,
    caption: str = "",
    chat_id: int | None = None,
    reply_to_message_id: int | None = None,
    task_id: str = "",
    agent_type: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = _require_cfg(need_chat=(chat_id is None))
    cid = chat_id or cfg["chat_id"]
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy video: {path}")
    tag = f"[🎬 {task_id}]" if (task_id and agent_type == "render") else (f"[🔎 {task_id}]" if task_id else "")
    caption_final = _format_video_caption(p, caption, cfg, task_tag=tag)
    send_chat_action("upload_video", cid)
    size_mb = p.stat().st_size / (1024 * 1024)
    method = "sendVideo" if size_mb <= 49.0 else "sendDocument"
    field = "video" if method == "sendVideo" else "document"
    form_data: dict[str, Any] = {"chat_id": str(cid), "caption": caption_final[:1000]}
    if method == "sendVideo":
        form_data["supports_streaming"] = "true"
        try:
            import subprocess as _sp
            _out = _sp.check_output(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(p)],
                text=True, timeout=8,
            ).strip()
            if "x" in _out:
                _w, _h = _out.split("x", 1)
                form_data["width"] = str(int(_w))
                form_data["height"] = str(int(_h))
        except Exception:
            pass
    if reply_to_message_id:
        form_data["reply_to_message_id"] = str(int(reply_to_message_id))
        form_data["allow_sending_without_reply"] = "true"
    with p.open("rb") as f:
        r = requests.post(
            _api_url(cfg["bot_token"], method),
            data=form_data,
            files={field: (p.name, f)},
            timeout=180,
        )
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} lỗi: {data}")
    _record_sent_link(data["result"], cid, task_id=task_id, agent_type=agent_type or "render", role="bot_video", extra=extra)
    return data["result"]


def send_videos_batch(
    paths: list[str],
    chat_id: int | None = None,
    reply_to_message_id: int | None = None,
    task_id: str = "",
    agent_type: str = "render",
    extra: dict[str, Any] | None = None,
) -> list[Any]:
    """Send all videos for a completed product together in one burst (sendMediaGroup <=22MB chunks, with send_video fallback)."""
    cfg = _require_cfg(need_chat=(chat_id is None))
    cid = chat_id or cfg["chat_id"]
    valid = [pathlib.Path(p) for p in paths if p and pathlib.Path(p).is_file()]
    if not valid:
        return []
    if len(valid) == 1 or any(p.stat().st_size / (1024 * 1024) > 49.0 for p in valid):
        return [
            send_video(
                str(p),
                caption=p.name,
                chat_id=cid,
                reply_to_message_id=reply_to_message_id,
                task_id=task_id,
                agent_type=agent_type,
                extra=extra,
            )
            for p in valid
        ]

    tag = f"[🎬 {task_id}]" if task_id else ""
    chunks: list[list[pathlib.Path]] = []
    cur: list[pathlib.Path] = []
    cur_bytes = 0
    max_bytes = 22 * 1024 * 1024
    for p in valid:
        sz = p.stat().st_size
        if cur and (len(cur) >= 10 or cur_bytes + sz > max_bytes):
            chunks.append(cur)
            cur, cur_bytes = [], 0
        cur.append(p)
        cur_bytes += sz
    if cur:
        chunks.append(cur)

    results: list[Any] = []
    send_chat_action("upload_video", cid)
    for batch in chunks:
        if len(batch) == 1:
            results.append(
                send_video(
                    str(batch[0]),
                    caption=batch[0].name,
                    chat_id=cid,
                    reply_to_message_id=reply_to_message_id,
                    task_id=task_id,
                    agent_type=agent_type,
                    extra=extra,
                )
            )
            continue
        media = []
        files = {}
        handles = []
        try:
            for idx, p in enumerate(batch):
                key = f"vid_{idx}"
                f = p.open("rb")
                handles.append(f)
                files[key] = (p.name, f)
                media.append(
                    {
                        "type": "video",
                        "media": f"attach://{key}",
                        "caption": _format_video_caption(p, p.name, cfg, task_tag=tag),
                        "supports_streaming": True,
                    }
                )
            form_data: dict[str, Any] = {"chat_id": str(cid), "media": json.dumps(media, ensure_ascii=False)}
            if reply_to_message_id:
                form_data["reply_to_message_id"] = str(int(reply_to_message_id))
                form_data["allow_sending_without_reply"] = "true"
            r = requests.post(
                _api_url(cfg["bot_token"], "sendMediaGroup"),
                data=form_data,
                files=files,
                timeout=300,
            )
            data = r.json()
            if not data.get("ok"):
                raise RuntimeError(f"Telegram sendMediaGroup lỗi: {data}")
            for m_res in data["result"]:
                _record_sent_link(m_res, cid, task_id=task_id, agent_type=agent_type, role="bot_video", extra=extra)
            results.extend(data["result"])
        except Exception:
            for p in batch:
                results.append(
                    send_video(
                        str(p),
                        caption=p.name,
                        chat_id=cid,
                        reply_to_message_id=reply_to_message_id,
                        task_id=task_id,
                        agent_type=agent_type,
                        extra=extra,
                    )
                )
        finally:
            for h in handles:
                try:
                    h.close()
                except Exception:
                    pass
    return results


def send_document(
    path: str,
    caption: str = "",
    chat_id: int | None = None,
    reply_to_message_id: int | None = None,
    task_id: str = "",
    agent_type: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = _require_cfg(need_chat=(chat_id is None))
    cid = chat_id or cfg["chat_id"]
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp: {path}")
    send_chat_action("upload_document", cid)
    form_data: dict[str, Any] = {"chat_id": str(cid), "caption": caption[:1000]}
    if reply_to_message_id:
        form_data["reply_to_message_id"] = str(int(reply_to_message_id))
        form_data["allow_sending_without_reply"] = "true"
    with p.open("rb") as f:
        r = requests.post(
            _api_url(cfg["bot_token"], "sendDocument"),
            data=form_data,
            files={"document": (p.name, f)},
            timeout=120,
        )
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram sendDocument lỗi: {data}")
    _record_sent_link(data["result"], cid, task_id=task_id, agent_type=agent_type, role="bot_doc", extra=extra)
    return data["result"]


def _download_tg_file(token: str, file_id: str, prefix: str, default_ext: str) -> str:
    r = requests.get(_api_url(token, "getFile"), params={"file_id": file_id}, timeout=20).json()
    if not r.get("ok"):
        return ""
    fp = r["result"]["file_path"]
    ext = pathlib.Path(fp).suffix or default_ext
    TG_IN_DIR.mkdir(parents=True, exist_ok=True)
    dst = TG_IN_DIR / f"{prefix}_{int(time.time())}{ext}"
    raw = requests.get(f"https://api.telegram.org/file/bot{token}/{fp}", timeout=60).content
    dst.write_bytes(raw)
    return str(dst)


def _normalize_update(upd: dict[str, Any], cfg: dict[str, Any], ack: bool = True) -> dict[str, Any] | None:
    token = cfg["bot_token"]
    uid = int(upd["update_id"])
    cfg["last_update_id"] = uid
    save_bridge_config(cfg)

    msg = upd.get("message") or upd.get("edited_message")
    if not msg:
        return None

    sender = msg.get("from") or {}
    chat = msg.get("chat") or {}
    sender_id = sender.get("id")
    chat_id = chat.get("id")
    sender_name = " ".join(x for x in [sender.get("first_name"), sender.get("last_name")] if x).strip()

    first_bind = False
    if not cfg.get("chat_id"):
        cfg["chat_id"] = chat_id
        cfg["allowed_user_id"] = sender_id
        cfg["owner_name"] = sender_name or sender.get("username") or str(sender_id)
        save_bridge_config(cfg)
        first_bind = True
    elif cfg.get("allowed_user_id") and sender_id != cfg["allowed_user_id"]:
        return None

    attachments: list[dict[str, str]] = []
    if msg.get("photo"):
        best = msg["photo"][-1]
        lp = _download_tg_file(token, best["file_id"], f"photo_{uid}", ".jpg")
        if lp:
            attachments.append({"type": "photo", "path": lp})
    if msg.get("document"):
        doc = msg["document"]
        fname = doc.get("file_name") or "file.bin"
        ext = pathlib.Path(fname).suffix or ".bin"
        lp = _download_tg_file(token, doc["file_id"], f"doc_{uid}", ext)
        if lp:
            attachments.append({"type": "document", "name": fname, "path": lp})
    if msg.get("video"):
        vid = msg["video"]
        lp = _download_tg_file(token, vid["file_id"], f"video_{uid}", ".mp4")
        if lp:
            attachments.append({"type": "video", "path": lp})

    text = (msg.get("text") or msg.get("caption") or "").strip()
    if ack:
        if first_bind:
            send_text(
                f"✅ Đã kết nối 2 chiều giữa Telegram (@{cfg.get('bot_username')}) "
                f"và Muse Agent Studio Multi-Subagent!\n"
                f"👤 Chủ phiên: {cfg['owner_name']} (chat_id: {chat_id})",
                chat_id=chat_id,
            )
        else:
            send_chat_action("typing", chat_id=chat_id)

    reply_info = None
    rtm = msg.get("reply_to_message")
    if isinstance(rtm, dict):
        reply_info = {
            "message_id": rtm.get("message_id"),
            "text": (rtm.get("text") or rtm.get("caption") or "").strip(),
            "video_file_name": (rtm.get("video") or {}).get("file_name", ""),
            "document_file_name": (rtm.get("document") or {}).get("file_name", ""),
        }

    routing = None
    if text or reply_info:
        try:
            from .telegram_orchestrator import analyze_incoming_routing

            routing = analyze_incoming_routing(text, reply_info)
        except Exception:
            routing = None

    return {
        "update_id": uid,
        "message_id": msg.get("message_id"),
        "chat_id": chat_id,
        "user_id": sender_id,
        "username": sender.get("username", ""),
        "sender_name": sender_name,
        "first_bind": first_bind,
        "text": text,
        "reply_to": reply_info,
        "attachments": attachments,
        "timestamp": msg.get("date"),
        "routing": routing,
    }


def wait_next_message(ack: bool = True) -> dict[str, Any]:
    """Long-poll Telegram getUpdates until an authorized message arrives, then return it."""
    cfg = _require_cfg(need_chat=False)
    token = cfg["bot_token"]
    try:
        requests.post(_api_url(token, "deleteWebhook"), json={"drop_pending_updates": False}, timeout=10)
    except Exception:
        pass

    offset = int(cfg.get("last_update_id") or 0) + 1
    while True:
        try:
            resp = requests.get(
                _api_url(token, "getUpdates"),
                params={"offset": offset, "timeout": 45, "allowed_updates": json.dumps(["message", "edited_message"])},
                timeout=55,
            )
            data = resp.json()
        except Exception:
            time.sleep(3)
            continue

        if not data.get("ok"):
            time.sleep(3)
            continue

        updates = data.get("result") or []
        if not updates:
            continue

        for upd in updates:
            offset = int(upd["update_id"]) + 1
            norm = _normalize_update(upd, cfg, ack=ack)
            if norm is not None:
                return norm


def wait_pending_messages(ack: bool = True, poll_timeout: int = 45) -> list[dict[str, Any]]:
    """
    Long-poll until at least one authorized message arrives, then drain ALL updates
    in the same batch so concurrent user commands can be dispatched in parallel!
    """
    cfg = _require_cfg(need_chat=False)
    token = cfg["bot_token"]
    try:
        requests.post(_api_url(token, "deleteWebhook"), json={"drop_pending_updates": False}, timeout=10)
    except Exception:
        pass

    offset = int(cfg.get("last_update_id") or 0) + 1
    while True:
        try:
            resp = requests.get(
                _api_url(token, "getUpdates"),
                params={"offset": offset, "timeout": poll_timeout, "allowed_updates": json.dumps(["message", "edited_message"])},
                timeout=poll_timeout + 10,
            )
            data = resp.json()
        except Exception:
            time.sleep(3)
            continue

        if not data.get("ok"):
            time.sleep(3)
            continue

        updates = data.get("result") or []
        if not updates:
            continue

        batch: list[dict[str, Any]] = []
        for upd in updates:
            offset = int(upd["update_id"]) + 1
            norm = _normalize_update(upd, cfg, ack=ack)
            if norm is not None:
                batch.append(norm)
        if batch:
            return batch


def sync_bot_commands() -> dict[str, Any]:
    """Register slash commands menu on Telegram via setMyCommands."""
    from .telegram_bot_handler import BOT_COMMANDS

    cfg = _require_cfg(need_chat=False)
    r = requests.post(
        _api_url(cfg["bot_token"], "setMyCommands"),
        json={"commands": BOT_COMMANDS},
        timeout=15,
    )
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram setMyCommands lỗi: {data}")
    return {"ok": True, "count": len(BOT_COMMANDS), "commands": BOT_COMMANDS}


def run_bot_daemon() -> None:
    """
    Standalone 24/7 Concurrent Multi-Subagent Telegram Bot Daemon.
    Main polling loop NEVER blocks: receives multiple commands simultaneously and
    routes them in parallel to isolated Research Subagent & Render Subagent pools
    with full Telegram reply-to-message context tracking.
    """
    from .telegram_orchestrator import TELEGRAM_ORCHESTRATOR

    try:
        sync_bot_commands()
    except Exception:
        pass
    cfg = _require_cfg(need_chat=False)
    print(
        f"[TG-ORCH] Đang chạy Multi-Subagent Telegram Bot @{cfg.get('bot_username') or 'bot'} "
        f"(Research Pool: 4 luồng · Render Pool: 4 luồng · Reply Router: BẬT)...",
        flush=True,
    )
    while True:
        try:
            messages = wait_pending_messages(ack=True, poll_timeout=40)
            for msg in messages:
                txt = (msg.get("text") or "").strip()
                if not txt:
                    continue
                print(
                    f"[TG-ORCH] Nhận msg#{msg.get('message_id')} "
                    f"(reply={((msg.get('reply_to') or {}).get('message_id') or '-')}) "
                    f"từ {msg.get('sender_name')}: {txt[:120]}",
                    flush=True,
                )
                TELEGRAM_ORCHESTRATOR.submit_incoming_message(msg, send_tg=True, run_async=True)
        except KeyboardInterrupt:
            print("[TG-ORCH] Đã dừng Multi-Subagent Bot.", flush=True)
            break
        except Exception as exc:
            print(f"[TG-ORCH] Lỗi vòng lặp: {exc}", flush=True)
            time.sleep(3)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Two-way Telegram bridge & Multi-Subagent Bot for Muse Agent Studio")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_wait = sub.add_parser("wait-next")
    p_wait.add_argument("--no-ack", action="store_true")

    p_wb = sub.add_parser("wait-batch")
    p_wb.add_argument("--no-ack", action="store_true")

    p_txt = sub.add_parser("send-text")
    p_txt.add_argument("text", nargs="?", default="")
    p_txt.add_argument("--file", default="")
    p_txt.add_argument("--reply-to", type=int, default=0)
    p_txt.add_argument("--task-id", default="")
    p_txt.add_argument("--agent", default="")

    p_ph = sub.add_parser("send-photo")
    p_ph.add_argument("path")
    p_ph.add_argument("--caption", default="")
    p_ph.add_argument("--reply-to", type=int, default=0)
    p_ph.add_argument("--task-id", default="")
    p_ph.add_argument("--agent", default="")

    p_vd = sub.add_parser("send-video")
    p_vd.add_argument("path")
    p_vd.add_argument("--caption", default="")
    p_vd.add_argument("--reply-to", type=int, default=0)
    p_vd.add_argument("--task-id", default="")
    p_vd.add_argument("--agent", default="render")

    p_vb = sub.add_parser("send-videos-batch")
    p_vb.add_argument("paths", nargs="+")
    p_vb.add_argument("--reply-to", type=int, default=0)
    p_vb.add_argument("--task-id", default="")
    p_vb.add_argument("--agent", default="render")

    p_dc = sub.add_parser("send-doc")
    p_dc.add_argument("path")
    p_dc.add_argument("--caption", default="")
    p_dc.add_argument("--reply-to", type=int, default=0)
    p_dc.add_argument("--task-id", default="")
    p_dc.add_argument("--agent", default="")

    sub.add_parser("sync-commands")
    sub.add_parser("run-bot")

    p_disp = sub.add_parser("dispatch")
    p_disp.add_argument("text", nargs="?", default="")
    p_disp.add_argument("--file", default="")
    p_disp.add_argument("--msg-id", type=int, default=0)
    p_disp.add_argument("--reply-to", type=int, default=0)
    p_disp.add_argument("--reply-text", default="")
    p_disp.add_argument("--no-send", action="store_true")

    p_ht = sub.add_parser("handle-text")
    p_ht.add_argument("text", nargs="?", default="")
    p_ht.add_argument("--file", default="")
    p_ht.add_argument("--no-send", action="store_true")

    p_ts = sub.add_parser("tasks")
    p_ts.add_argument("--limit", type=int, default=20)

    p_sc = sub.add_parser("scan-creator")
    p_sc.add_argument("username")
    p_sc.add_argument("--limit", type=int, default=20)
    p_sc.add_argument("--days", type=int, default=7)
    p_sc.add_argument("--sort", choices=["views", "newest"], default="views")
    p_sc.add_argument("--no-local", action="store_true")
    p_sc.add_argument("--no-web", action="store_true")
    p_sc.add_argument("--web-url", default="")
    p_sc.add_argument("--send-tg", action="store_true")

    p_cr = sub.add_parser("crawl-dual")
    p_cr.add_argument("targets", nargs="+")
    p_cr.add_argument("--web-url", default="")
    p_cr.add_argument("--send-tg", action="store_true")

    args = parser.parse_args()
    if args.cmd == "wait-next":
        res = wait_next_message(ack=not args.no_ack)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "wait-batch":
        res = wait_pending_messages(ack=not args.no_ack)
        print(json.dumps({"count": len(res), "messages": res}, ensure_ascii=False, indent=2))
    elif args.cmd == "send-text":
        body = pathlib.Path(args.file).read_text(encoding="utf-8") if args.file else args.text
        send_text(
            body,
            reply_to_message_id=args.reply_to or None,
            task_id=args.task_id,
            agent_type=args.agent,
        )
        print("SENT_TEXT_OK")
    elif args.cmd == "send-photo":
        send_photo(
            args.path,
            caption=args.caption,
            reply_to_message_id=args.reply_to or None,
            task_id=args.task_id,
            agent_type=args.agent,
        )
        print("SENT_PHOTO_OK")
    elif args.cmd == "send-video":
        send_video(
            args.path,
            caption=args.caption,
            reply_to_message_id=args.reply_to or None,
            task_id=args.task_id,
            agent_type=args.agent,
        )
        print("SENT_VIDEO_OK")
    elif args.cmd == "send-videos-batch":
        send_videos_batch(
            args.paths,
            reply_to_message_id=args.reply_to or None,
            task_id=args.task_id,
            agent_type=args.agent,
        )
        print("SENT_VIDEOS_BATCH_OK")
    elif args.cmd == "send-doc":
        send_document(
            args.path,
            caption=args.caption,
            reply_to_message_id=args.reply_to or None,
            task_id=args.task_id,
            agent_type=args.agent,
        )
        print("SENT_DOC_OK")
    elif args.cmd == "sync-commands":
        print(json.dumps(sync_bot_commands(), ensure_ascii=False, indent=2))
    elif args.cmd == "run-bot":
        run_bot_daemon()
    elif args.cmd == "dispatch":
        from .telegram_orchestrator import TELEGRAM_ORCHESTRATOR

        body = pathlib.Path(args.file).read_text(encoding="utf-8") if args.file else args.text
        reply_obj = {"message_id": args.reply_to, "text": args.reply_text} if (args.reply_to or args.reply_text) else None
        out = TELEGRAM_ORCHESTRATOR.submit_incoming_message(
            {"text": body, "message_id": args.msg_id or None, "reply_to": reply_obj},
            send_tg=not args.no_send,
            run_async=False,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "handle-text":
        from .telegram_orchestrator import TELEGRAM_ORCHESTRATOR

        body = pathlib.Path(args.file).read_text(encoding="utf-8") if args.file else args.text
        out = TELEGRAM_ORCHESTRATOR.submit_incoming_message(
            {"text": body},
            send_tg=not args.no_send,
            run_async=False,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "tasks":
        from .telegram_orchestrator import TELEGRAM_ORCHESTRATOR

        print(json.dumps(TELEGRAM_ORCHESTRATOR.get_dashboard(limit=args.limit), ensure_ascii=False, indent=2))
    elif args.cmd == "scan-creator":
        from .tiktok_api import scan_creator_top_videos_and_crawl
        from .telegram_bot_handler import format_scan_creator_report, save_tg_session

        res = scan_creator_top_videos_and_crawl(
            username=args.username,
            limit=args.limit,
            days=args.days if args.days > 0 else None,
            sort_by=args.sort,
            crawl_local=not args.no_local,
            sync_web=not args.no_web,
            capture_url=args.web_url or None,
        )
        pmap = {p["product_id"]: p for p in res.get("unique_products") or []}
        save_tg_session(
            {
                "last_creator": res["username"],
                "last_product_ids": res.get("product_ids") or [],
                "last_products": pmap,
                "last_videos": [
                    {"aweme_id": v["aweme_id"], "video_url": v["video_url"], "play_count": v["play_count"]}
                    for v in (res.get("videos") or [])
                ],
            }
        )
        report = format_scan_creator_report(res)
        if args.send_tg:
            send_text(report)
        print(report)
    elif args.cmd == "crawl-dual":
        from .tiktok_api import crawl_to_both_warehouses

        out = [crawl_to_both_warehouses(t, capture_url=args.web_url or None) for t in args.targets]
        txt = json.dumps(out, ensure_ascii=False, indent=2)
        if args.send_tg:
            lines = ["✅ KẾT QUẢ CRAWL 2 KHO:"]
            for it in out:
                lines.append(
                    f"• {it['product_id']} — {(it.get('local_product') or {}).get('title','')[:60]} | "
                    f"Tool:{'✅' if it['local_ok'] else '❌'} | Web:{'✅' if it['web_ok'] else '❌'}"
                )
            send_text("\n".join(lines))
        print(txt)


if __name__ == "__main__":
    main()
