"""
Unified Inbox (semi-auto Comment + DM), Owned Facebook Groups Registry,
and Daily Telegram Report Builder (Phase 4 — RFC v3).
- Public replies are NEVER mass-blasted automatically; each reply is drafted and
  approved by the user (1 click) and dispatched via the real Chrome Extension with
  a strict per-Page/day cap.
- Complaints ('khieu_nai') are always flagged for human handling.
- Groups only allow posting/sharing when role is 'admin' or 'mod' (no mass joining/spamming).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from typing import Any

from .analytics_spy import get_page_report
from .config import load_settings, push_log
from .link_engine import get_links_summary, resolve_link_placeholder
from .store import STORE

_RX_COMPLAINT = re.compile(
    r"(lua dao|lừa đảo|hong|hỏng|vo|vỡ|khieu nai|khiếu nại|hoan tien|hoàn tiền|doi tra|đổi trả|te qua|tệ quá|gia mao|giả mạo|bao cong an|báo công an|mat tien|mất tiền|scam|fake|refund|broken|complaint)",
    re.I,
)
_RX_ASK_LINK = re.compile(
    r"(xin link|gui link|gửi link|link dau|link đâu|link sp|link mua|link shopee|link tiktok|cho em link|cho minh link|cho xin link|link di|drop link|send link|\blink\b\s*\?)",
    re.I,
)
_RX_ASK_PRICE = re.compile(
    r"(bao nhieu|bao nhiêu|gia sao|giá sao|gia bao|giá bao|may tien|mấy tiền|mua o dau|mua ở đâu|tu van|tư vấn|dat hang|đặt hàng|inbox|check ib|\bib\b|how much|price)",
    re.I,
)
_RX_SPAM = re.compile(
    r"(vay tien|vay tiền|tuyen dung|tuyển dụng|nha cai|nhà cái|ca cuoc|cá cược|slot|tai xiu|tài xỉu|kiem tien tai nha|kiếm tiền tại nhà|zalo\s*0\d{8,})",
    re.I,
)
_RX_PRAISE = re.compile(
    r"(dep qua|đẹp quá|hay qua|hay quá|tuyet voi|tuyệt vời|xinh qua|xinh quá|kheo tay|khéo tay|cam on|cảm ơn|thich qua|thích quá|huu ich|hữu ích|nice|love this|amazing)",
    re.I,
)

DEFAULT_GROUP_CHECKLIST = [
    {"key": "linked_page", "label": "Liên kết trực tiếp với Fanpage chính (Trang liên kết)", "done": False},
    {"key": "rules", "label": "Thiết lập bộ quy tắc nhóm (cấm spam link, lịch sự)", "done": False},
    {"key": "questions", "label": "Tạo 3 câu hỏi duyệt thành viên để thu insight khách hàng", "done": False},
    {"key": "pinned_hub", "label": "Ghim bài chào mừng + tổng hợp link web / catalogue sản phẩm", "done": False},
    {"key": "admin_assist", "label": "Bật Admin Assist (Trợ lý quản trị gốc của FB) duyệt & chặn spam miễn phí", "done": False},
    {"key": "first_posts", "label": "Đăng sẵn 3–5 bài hữu ích (mẹo / hướng dẫn) trước khi kéo thành viên", "done": False},
]


def classify_vn_intent(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return "khac"
    if _RX_COMPLAINT.search(s):
        return "khieu_nai"
    if _RX_SPAM.search(s):
        return "spam"
    if _RX_ASK_LINK.search(s):
        return "xin_link"
    if _RX_ASK_PRICE.search(s):
        return "hoi_gia"
    if _RX_PRAISE.search(s):
        return "khen"
    return "khac"


def suggest_safe_draft(thread: dict[str, Any]) -> str:
    intent = str(thread.get("intent") or "khac")
    name = str(thread.get("sender_name") or "bạn").strip().split()[0] if thread.get("sender_name") else "bạn"
    has_link = bool(thread.get("tracking_link_id"))
    link_tok = " {{link}}" if has_link else ""
    if intent == "khieu_nai":
        return ""  # Always require human review for complaints!
    if intent == "xin_link":
        return f"Dạ chào {name}, mình gửi link chi tiết ở đây để bạn xem nhanh nhé:{link_tok or ' (dán link tracking vào đây)'} Cần thêm thông tin cứ nhắn mình ạ!"
    if intent == "hoi_gia":
        return f"Chào {name}, giá và ưu đãi mới nhất đang cập nhật trực tiếp tại đây ạ:{link_tok or ' (dán link tracking vào đây)'} Bạn xem nếu cần tư vấn chọn phân loại nhắn mình nhé!"
    if intent == "khen":
        return f"Cảm ơn {name} nhiều lắm ạ! Nếu thích chủ đề này, bạn theo dõi Page để xem thêm các bài mới nha 💛"
    return ""


def _enrich_thread(r: Any, pmap: dict[str, str] | None = None) -> dict[str, Any]:
    d = dict(r)
    d["page_name"] = (pmap or {}).get(d["page_id"], d["page_id"])
    d["time_str"] = time.strftime("%d/%m %H:%M", time.localtime(int(d.get("created_at") or 0))) if d.get("created_at") else ""
    d["resolved_reply"] = resolve_link_placeholder(d.get("draft_reply") or "", d.get("tracking_link_id") or "")
    return d


def upsert_inbox_threads(page_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    page = STORE.get_fb_page(page_id)
    if not page:
        raise ValueError(f"Không tìm thấy Page: {page_id}")
    pid = page["id"]
    now = int(time.time())
    created = 0
    updated = 0
    with STORE._lock:
        for raw in items or []:
            if not isinstance(raw, dict):
                continue
            sender = str(raw.get("sender_name") or "").strip()[:120]
            msg = str(raw.get("message_text") or raw.get("snippet") or "").strip()[:1000]
            if not sender and not msg:
                continue
            ch = "dm" if str(raw.get("channel") or "").lower() in ("dm", "messenger", "message") else "comment"
            post_ref = str(raw.get("post_ref") or raw.get("post_url") or "").strip()[:240]
            tkey = str(raw.get("thread_key") or "").strip()
            if not tkey:
                tkey = hashlib.sha1(f"{pid}|{ch}|{sender}|{msg[:80]}".encode("utf-8")).hexdigest()[:16]
            intent = classify_vn_intent(msg)
            ex = STORE._conn.execute("SELECT id, status, draft_reply FROM inbox_threads WHERE page_id=? AND thread_key=?", (pid, tkey)).fetchone()
            if ex:
                STORE._conn.execute(
                    "UPDATE inbox_threads SET message_text=?, intent=?, post_ref=CASE WHEN ?!='' THEN ? ELSE post_ref END, updated_at=? WHERE id=?",
                    (msg, intent, post_ref, post_ref, now, ex["id"]),
                )
                updated += 1
            else:
                tid = f"ibx_{uuid.uuid4().hex[:10]}"
                draft = suggest_safe_draft({"intent": intent, "sender_name": sender, "tracking_link_id": ""})
                init_st = "drafted" if draft else "new"
                STORE._conn.execute(
                    """
                    INSERT INTO inbox_threads (
                        id, page_id, thread_key, channel, sender_name, post_ref, message_text,
                        intent, draft_reply, status, tracking_link_id, sent_at, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?, '', 0, ?, ?)
                    """,
                    (tid, pid, tkey, ch, sender, post_ref, msg, intent, draft, init_st, now, now),
                )
                created += 1
        STORE._conn.commit()
    return {"ok": True, "page_id": pid, "created": created, "updated": updated}


def list_inbox(page_id: str = "", intent: str = "", status: str = "", channel: str = "", limit: int = 100) -> dict[str, Any]:
    clauses: list[str] = []
    vals: list[Any] = []
    if page_id:
        clauses.append("page_id=?")
        vals.append(page_id)
    if intent and intent != "all":
        clauses.append("intent=?")
        vals.append(intent)
    if status and status != "all":
        clauses.append("status=?")
        vals.append(status)
    if channel and channel != "all":
        clauses.append("channel=?")
        vals.append(channel)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    vals.append(max(1, min(500, int(limit or 100))))
    pmap = {p["id"]: p["page_name"] for p in STORE.list_fb_pages()}
    with STORE._lock:
        rows = STORE._conn.execute(
            f"SELECT * FROM inbox_threads{where} ORDER BY CASE intent WHEN 'khieu_nai' THEN 0 WHEN 'xin_link' THEN 1 WHEN 'hoi_gia' THEN 2 ELSE 3 END, created_at DESC LIMIT ?",
            vals,
        ).fetchall()
        cnt_rows = STORE._conn.execute(
            "SELECT intent, COUNT(*) AS c FROM inbox_threads WHERE status IN ('new','drafted','approved') GROUP BY intent"
        ).fetchall()
    counts = {str(r["intent"]): int(r["c"]) for r in cnt_rows}
    return {"items": [_enrich_thread(r, pmap) for r in rows], "pending_counts": counts, "total_pending": sum(counts.values())}


def get_inbox_thread(tid: str) -> dict[str, Any] | None:
    pmap = {p["id"]: p["page_name"] for p in STORE.list_fb_pages()}
    with STORE._lock:
        r = STORE._conn.execute("SELECT * FROM inbox_threads WHERE id=?", (tid,)).fetchone()
    return _enrich_thread(r, pmap) if r else None


def update_inbox_thread(tid: str, draft_reply: str | None = None, tracking_link_id: str | None = None, status: str | None = None) -> dict[str, Any] | None:
    ex = get_inbox_thread(tid)
    if not ex:
        return None
    nd = ex["draft_reply"] if draft_reply is None else str(draft_reply)
    nl = ex["tracking_link_id"] if tracking_link_id is None else str(tracking_link_id)
    ns = ex["status"]
    if status and status in ("new", "drafted", "approved", "sent", "ignored"):
        ns = status
    elif draft_reply is not None and nd.strip() and ns == "new":
        ns = "drafted"
    now = int(time.time())
    with STORE._lock:
        STORE._conn.execute(
            "UPDATE inbox_threads SET draft_reply=?, tracking_link_id=?, status=?, updated_at=? WHERE id=?",
            (nd, nl, ns, now, tid),
        )
        STORE._conn.commit()
    return get_inbox_thread(tid)


def can_send_reply_for_page(page_id: str) -> tuple[bool, int, int]:
    cap = max(1, int(load_settings().get("inbox_max_replies_per_page_day") or 25))
    today0 = STORE._today_start_ts()
    with STORE._lock:
        used = int(
            STORE._conn.execute(
                "SELECT COUNT(*) AS c FROM inbox_threads WHERE page_id=? AND status='sent' AND sent_at>=?",
                (page_id, today0),
            ).fetchone()["c"]
        )
    return (used < cap), used, cap


def mark_inbox_sent(tid: str, ok: bool, error: str = "") -> None:
    now = int(time.time())
    with STORE._lock:
        if ok:
            STORE._conn.execute("UPDATE inbox_threads SET status='sent', sent_at=?, updated_at=? WHERE id=?", (now, now, tid))
        else:
            STORE._conn.execute("UPDATE inbox_threads SET status='drafted', updated_at=? WHERE id=?", (now, tid))
        STORE._conn.commit()
    if not ok and error:
        push_log(f"[Inbox][{tid}] Gửi trả lời lỗi: {error[:160]}", "warn", "inbox")


# ---------------- Owned Facebook Groups Registry ----------------
def _enrich_group(r: Any, pmap: dict[str, str] | None = None) -> dict[str, Any]:
    d = dict(r)
    try:
        cl = json.loads(d.pop("setup_checklist_json", "[]") or "[]")
        if not isinstance(cl, list) or not cl:
            cl = [dict(x) for x in DEFAULT_GROUP_CHECKLIST]
    except Exception:
        cl = [dict(x) for x in DEFAULT_GROUP_CHECKLIST]
    d["setup_checklist"] = cl
    d["checklist_done"] = sum(1 for x in cl if x.get("done"))
    d["checklist_total"] = len(cl)
    d["linked_page_name"] = (pmap or {}).get(d.get("linked_page_id") or "", "")
    return d


def save_fb_group(data: dict[str, Any]) -> dict[str, Any]:
    name = str(data.get("group_name") or "").strip()
    if not name:
        raise ValueError("Cần nhập tên Facebook Group (group_name).")
    gurl = str(data.get("group_url") or "").strip()
    g_num = str(data.get("group_id") or "").strip()
    if not g_num and gurl:
        m = re.search(r"facebook\.com/groups/([^/?#]+)", gurl)
        if m:
            g_num = m.group(1)
    if not gurl and g_num:
        gurl = f"https://www.facebook.com/groups/{g_num}"
    role = str(data.get("role") or "admin").strip().lower()
    if role not in ("admin", "mod", "member"):
        role = "member"
    gid = str(data.get("id") or "").strip() or f"fbg_{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with STORE._lock:
        ex = STORE._conn.execute("SELECT created_at, setup_checklist_json FROM fb_groups WHERE id=?", (gid,)).fetchone()
        created = int(ex["created_at"]) if ex else now
        cl_json = ex["setup_checklist_json"] if ex else json.dumps(DEFAULT_GROUP_CHECKLIST, ensure_ascii=False)
        if "setup_checklist" in data and isinstance(data["setup_checklist"], list):
            cl_json = json.dumps(data["setup_checklist"], ensure_ascii=False)
        STORE._conn.execute(
            """
            INSERT INTO fb_groups (
                id, group_id, group_name, group_url, linked_page_id, profile_name, role,
                member_count, daily_post_limit, pending_requests, setup_checklist_json,
                status, notes, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                group_id=excluded.group_id,
                group_name=excluded.group_name,
                group_url=excluded.group_url,
                linked_page_id=excluded.linked_page_id,
                profile_name=excluded.profile_name,
                role=excluded.role,
                member_count=excluded.member_count,
                daily_post_limit=excluded.daily_post_limit,
                pending_requests=excluded.pending_requests,
                setup_checklist_json=excluded.setup_checklist_json,
                status=excluded.status,
                notes=excluded.notes,
                updated_at=excluded.updated_at
            """,
            (
                gid, g_num, name[:160], gurl[:300],
                str(data.get("linked_page_id") or "").strip(),
                str(data.get("profile_name") or "VIA_01").strip(),
                role,
                int(data.get("member_count") or 0),
                max(1, min(5, int(data.get("daily_post_limit") or 1))),
                int(data.get("pending_requests") or 0),
                cl_json,
                str(data.get("status") or "active").strip(),
                str(data.get("notes") or "").strip()[:400],
                created, now,
            ),
        )
        STORE._conn.commit()
        row = STORE._conn.execute("SELECT * FROM fb_groups WHERE id=?", (gid,)).fetchone()
    pmap = {p["id"]: p["page_name"] for p in STORE.list_fb_pages()}
    return _enrich_group(row, pmap)


def list_fb_groups() -> list[dict[str, Any]]:
    pmap = {p["id"]: p["page_name"] for p in STORE.list_fb_pages()}
    with STORE._lock:
        rows = STORE._conn.execute("SELECT * FROM fb_groups ORDER BY created_at DESC").fetchall()
    return [_enrich_group(r, pmap) for r in rows]


def get_fb_group(gid: str) -> dict[str, Any] | None:
    pmap = {p["id"]: p["page_name"] for p in STORE.list_fb_pages()}
    with STORE._lock:
        r = STORE._conn.execute("SELECT * FROM fb_groups WHERE id=? OR group_id=?", (gid, gid)).fetchone()
    return _enrich_group(r, pmap) if r else None


def toggle_group_checklist(gid: str, key: str, done: bool) -> dict[str, Any] | None:
    g = get_fb_group(gid)
    if not g:
        return None
    cl = g["setup_checklist"]
    for item in cl:
        if item.get("key") == key:
            item["done"] = bool(done)
    g["setup_checklist"] = cl
    return save_fb_group(g)


def delete_fb_group(gid: str) -> bool:
    with STORE._lock:
        cur = STORE._conn.execute("DELETE FROM fb_groups WHERE id=?", (gid,))
        STORE._conn.commit()
        return cur.rowcount > 0


# ---------------- Daily Telegram Report ----------------
def build_telegram_daily_report(days: int = 7) -> str:
    rep = get_page_report(days=days)
    ls = get_links_summary()
    ib = list_inbox(status="all", limit=5)
    qs = STORE.get_publish_queue_summary()
    t = rep["totals"]
    lines = [
        f"📊 BÁO CÁO MUSE AUTO UPLOAD ({days} ngày)",
        f"• Bài đã đồng bộ: {t['posts']} | Hàng đợi: {qs.get('pending',0)} chờ · {qs.get('published_today',0)} đã đăng hôm nay",
        f"• Reach: {t['reach']:,} | Views: {t['views']:,} | Tương tác: {t['likes']:,} like · {t['comments']:,} cmt · {t['shares']:,} share",
        f"• Link Affiliate ({ls['total']} link): {ls['clicks']:,} click | {ls['orders']} đơn | Doanh thu: {ls['revenue']:,.0f}",
        f"• CTR: {t['ctr_pct']}% | RPM: {t['rpm']:,.0f}/1k view",
        f"• Inbox chờ duyệt: {ib['total_pending']} (xin link: {ib['pending_counts'].get('xin_link',0)}, hỏi giá: {ib['pending_counts'].get('hoi_gia',0)}, khiếu nại: {ib['pending_counts'].get('khieu_nai',0)})",
    ]
    if ls["dead"] or ls["oos"]:
        lines.append(f"⚠️ CẢNH BÁO LINK: {ls['dead']} link DEAD, {ls['oos']} hết hàng!")
    for al in rep["alerts"][:5]:
        lines.append(f"⚠️ {al['message']}")
    if rep["top_posts"]:
        lines.append("\n🏆 Top bài nổi bật:")
        for tp in rep["top_posts"][:3]:
            lines.append(f"  - [{tp['page_name']}] {(tp.get('title') or '')[:55]} ({tp.get('views',0):,} view)")
    return "\n".join(lines)


def send_telegram_daily_report(days: int = 7, send: bool = False) -> dict[str, Any]:
    text = build_telegram_daily_report(days=days)
    sent = False
    err = ""
    if send:
        try:
            from .telegram_bridge import load_bridge_config, send_text
            cfg = load_bridge_config()
            if cfg.get("bot_token") and cfg.get("chat_id"):
                send_text(text)
                sent = True
            else:
                err = "Chưa cấu hình Telegram Bot (data/telegram_bridge.json)."
        except Exception as exc:
            err = str(exc)
    return {"ok": True, "sent": sent, "error": err, "report": text}
