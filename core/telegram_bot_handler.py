"""
Telegram Bot Command & Natural-Language Dispatcher for Muse Agent Studio.

Supports BOTH explicit slash commands (/scan, /kalo, /sp, /search, /crawl, /dl,
/video, /list, /templates, /status, /help) AND natural Vietnamese instructions
such as:
  - "Lấy 20 video mới và nhiều view nhất của kênh @daumegym31 trong tuần qua,
     kèm theo link sản phẩm và crawl về kho sản phẩm (trên tool và trên web
     https://tt.leviettung01.workers.dev/c/<api_key>), list ra ID sản phẩm"
  - "Tạo video từ các sản phẩm trên mẫu Gia dụng nv4"
  - "Tạo video cho 1737975084187616629 mẫu TPCN nv4"
  - "Dùng KaloData lọc sản phẩm sức khỏe 7 ngày qua đơn < 5000, đơn/video > 3"
"""

from __future__ import annotations

import json
import pathlib
import re
import threading
import time
from typing import Any

import requests

from .config import DATA_DIR, HOST, PORT, load_settings, push_log
from .product_crawler import extract_product_id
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
    push_to_web_vault,
    save_chocode_api_key,
    save_kalodata_token,
    save_web_vault_capture_url,
    scan_creator_top_videos_and_crawl,
)

TG_SESSION_FILE = DATA_DIR / "telegram_session.json"
TG_SENT_JOBS_FILE = DATA_DIR / "tg_sent_jobs.json"
_SESSION_LOCK = threading.Lock()
_SENT_LOCK = threading.Lock()


BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "scan", "description": "[Research] Quét top video @user + crawl 2 kho (Tool & Web)"},
    {"command": "kalo", "description": "[Research] Hỏi KaloData AI lọc SP thắng 7/30 ngày"},
    {"command": "sp", "description": "[Research] Soi hoa hồng Affiliate, SKU, review của SP"},
    {"command": "search", "description": "[Research] Tìm sản phẩm/video TikTok Shop theo từ khóa"},
    {"command": "crawl", "description": "[Research] Crawl 1 hoặc nhiều Product ID về Tool & Web"},
    {"command": "dl", "description": "[Research] Tải video MP4 không logo gửi về Telegram"},
    {"command": "video", "description": "[Render] Tạo video Muse AI SLL từ Product ID / SP vừa quét"},
    {"command": "remux", "description": "[Render] Đổi phụ đề / ảnh góc 2s (reply vào video/job)"},
    {"command": "tasks", "description": "Xem tất cả tác vụ đang chạy song song trên các Subagent"},
    {"command": "cancel", "description": "Hủy tác vụ đang chạy theo mã RES-xxx / RND-xxx"},
    {"command": "list", "description": "Xem lại danh sách Product ID gần nhất vừa quét"},
    {"command": "templates", "description": "Xem danh sách Mẫu Video & Nhân vật KOC (nv1..nv9)"},
    {"command": "status", "description": "Kiểm tra Muse Studio, Subagents, ChoCode & KaloData"},
    {"command": "help", "description": "Hướng dẫn lệnh đa tác vụ song song & trả lời theo Reply"},
]


def _fmt_num(n: Any) -> str:
    try:
        v = int(n)
    except Exception:
        return str(n or "0")
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"{v / 1_000:.1f}K"
    return f"{v:,}"


def load_tg_session() -> dict[str, Any]:
    with _SESSION_LOCK:
        if not TG_SESSION_FILE.is_file():
            return {"last_product_ids": [], "last_products": {}, "last_videos": []}
        try:
            data = json.loads(TG_SESSION_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"last_product_ids": [], "last_products": {}, "last_videos": []}
        except Exception:
            return {"last_product_ids": [], "last_products": {}, "last_videos": []}


def save_tg_session(patch: dict[str, Any]) -> dict[str, Any]:
    with _SESSION_LOCK:
        cur = {}
        if TG_SESSION_FILE.is_file():
            try:
                cur = json.loads(TG_SESSION_FILE.read_text(encoding="utf-8"))
            except Exception:
                cur = {}
        if not isinstance(cur, dict):
            cur = {}
        cur.update(patch)
        cur["updated_at"] = int(time.time())
        TG_SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        TG_SESSION_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        return cur


def _mark_job_sent(jid: str) -> bool:
    """Return True if not yet sent (and marks it sent), False if already sent."""
    with _SENT_LOCK:
        sent: list[str] = []
        if TG_SENT_JOBS_FILE.is_file():
            try:
                raw = json.loads(TG_SENT_JOBS_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    sent = [str(x) for x in raw]
            except Exception:
                sent = []
        if jid in sent:
            return False
        sent.append(jid)
        TG_SENT_JOBS_FILE.write_text(json.dumps(sent, ensure_ascii=False, indent=2), encoding="utf-8")
        return True


def _studio_api(method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    st = load_settings()
    base = f"http://{HOST}:{PORT}"
    headers = {"Authorization": f"Bearer {st['api_key']}"}
    url = f"{base}{path}"
    if method.upper() == "GET":
        r = requests.get(url, headers=headers, timeout=timeout)
    else:
        r = requests.post(url, headers=headers, json=payload or {}, timeout=timeout)
    if r.status_code >= 400:
        try:
            det = r.json().get("detail") or r.text
        except Exception:
            det = r.text
        raise RuntimeError(f"Muse Studio HTTP {r.status_code}: {det}")
    return r.json()


def _resolve_template_from_text(text: str, sample_title: str = "") -> tuple[str, str]:
    """Match user text against live Video Templates (id, code, name, folder) with smart fallback."""
    tpls = REGISTRY.list_video_templates()
    low = (text or "").lower()
    for t in tpls:
        tid = str(t.get("id") or "")
        code = str(t.get("code") or "")
        name = str(t.get("name") or "")
        folder = str(t.get("folder") or "")
        tokens = [
            tid.lower(),
            f"#{code}".lower() if code else "",
            name.lower(),
            folder.lower(),
        ]
        # Also match key Vietnamese words from folder/name
        if any(tok and len(tok) >= 3 and tok in low for tok in tokens):
            return tid, name
        # Specific short aliases
        if code and re.search(rf"(?:mẫu|mau|template|tpl|#)\s*0*{re.escape(code.lstrip('0') or code)}\b", low):
            return tid, name

    # Keyword alias heuristics
    alias_rules = [
        (["lê anh", "le anh"], "016"),
        (["huế", "hue hay ho"], "017"),
        (["hùng béo", "hung beo"], "018"),
        (["bàn trà", "ban tra"], "019"),
        (["thủ thỉ", "thu thi"], "020"),
        (["sức khỏe 4", "suc khoe 4", "4 bước", "4 buoc"], "suc_khoe_4"),
        (["sk 1", "sk1"], "sk_1"),
        (["tpcn", "thực phẩm chức năng", "sức khỏe", "suc khoe", "viên uống", "trà", "lợi khuẩn", "đại tràng", "dinh dưỡng", "colytis", "anvida"], "tpcn"),
        (["gia dụng", "gia dung", "nhà cửa", "bếp", "máy"], "gia_dung"),
    ]
    probe = low + " " + (sample_title or "").lower()
    for kws, target_sub in alias_rules:
        if any(kw in probe for kw in kws):
            for t in tpls:
                hay = f"{t.get('id','')} {t.get('code','')} {t.get('name','')} {t.get('folder','')}".lower()
                if target_sub in hay:
                    return str(t["id"]), str(t.get("name") or t["id"])

    if tpls:
        return str(tpls[0]["id"]), str(tpls[0].get("name") or tpls[0]["id"])
    return "007_suc_khoe_tpcn", "Sức khỏe TPCN"


def _resolve_character_from_text(text: str) -> str:
    low = (text or "").lower()
    m = re.search(r"\b(nv\d{1,2})\b", low)
    if m:
        return m.group(1)
    try:
        chars = _studio_api("GET", "/api/v1/characters", timeout=10).get("characters") or []
        ids = [c["id"] for c in chars if c.get("enabled", True)]
        if "nv4" in ids:
            return "nv4"
        if ids:
            return str(ids[0])
    except Exception:
        pass
    return "nv4"


def _extract_web_capture_url(text: str) -> str | None:
    m = re.search(r"https?://[^\s)\]>\"']+/c/[A-Za-z0-9_-]+", text or "")
    return m.group(0).rstrip(".,;)") if m else None


def _parse_days_from_text(text: str) -> int | None:
    low = (text or "").lower()
    if any(w in low for w in ("hôm nay", "hom nay", "24h", "24 giờ", "1 ngày")):
        return 1
    m_d = re.search(r"(\d{1,3})\s*(?:ngày|ngay|day|days|d\b)", low)
    if m_d:
        return max(1, min(365, int(m_d.group(1))))
    m_w = re.search(r"(\d{1,2})\s*(?:tuần|tuan|week|weeks)", low)
    if m_w:
        return max(1, min(365, int(m_w.group(1)) * 7))
    if any(w in low for w in ("tuần qua", "tuan qua", "trong tuần", "trong tuan", "tuần này", "tuan nay", "7d")):
        return 7
    if any(w in low for w in ("tháng qua", "thang qua", "trong tháng", "trong thang", "tháng này", "30d")):
        return 30
    return None


def _parse_limit_from_text(text: str, default: int = 20) -> int:
    m = re.search(r"(\d{1,2})\s*(?:video|vid|clip|bài|sp|sản phẩm)", (text or "").lower())
    if m:
        return max(1, min(50, int(m.group(1))))
    return default


def _resolve_pids_from_tokens(text: str, session: dict[str, Any]) -> list[str]:
    """Resolve explicit 15-22 digit Product IDs OR STT indices (1,2,3 / all / các SP trên) from last session."""
    last_ids: list[str] = list(session.get("last_product_ids") or [])
    explicit = re.findall(r"\b(17\d{15,20}|\d{15,22})\b", text or "")
    # Exclude 19-digit aweme video IDs starting with 7 unless explicitly requested
    pids = [x for x in dict.fromkeys(explicit) if not x.startswith("7")]
    if pids:
        return pids

    low = (text or "").lower()
    if any(w in low for w in ("tất cả", "tat ca", "all", "các sản phẩm", "cac san pham", "các sp", "cac sp", "mấy sp", "toàn bộ", "toan bo", "hết")):
        return list(last_ids)

    # Check index selectors like "1,2,3", "sp 1 2", "#1 #2"
    # Strip nvX, vX, template codes like #010, #016, and URLs before parsing small indices
    cleaned = re.sub(r"https?://\S+", " ", low)
    cleaned = re.sub(r"\b(?:nv\d+|v\d+|0\d{2}|#\d{3})\b", " ", cleaned)
    cleaned = re.sub(r"\b\d+\s*(?:bản|phiên bản|video|cảnh|giây|ngày|tuần)\b", " ", cleaned)
    nums = [int(x) for x in re.findall(r"\b(\d{1,2})\b", cleaned)]
    resolved: list[str] = []
    for n in nums:
        if 1 <= n <= len(last_ids):
            pid = last_ids[n - 1]
            if pid not in resolved:
                resolved.append(pid)
    return resolved


# ---------------- Intent Detection ----------------
def detect_telegram_intent(text: str) -> dict[str, Any] | None:
    """
    Parse a Telegram message (slash command or natural Vietnamese) into an executable
    structured intent. Returns None if message doesn't match a TikTok API / Studio command.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    first = raw.split()[0].lower()
    # Strip @botname suffix from slash commands like /scan@my_bot
    cmd = first.split("@", 1)[0] if first.startswith("/") else ""
    rest = raw[len(first):].strip() if cmd else raw

    # 1. Explicit Slash Commands
    if cmd in ("/start", "/help", "/menu"):
        return {"intent": "help"}
    if cmd == "/status":
        return {"intent": "status"}
    if cmd in ("/list", "/ids"):
        return {"intent": "list_ids"}
    if cmd in ("/templates", "/mau", "/koc"):
        return {"intent": "list_templates"}
    if cmd == "/setweb":
        return {"intent": "set_web_url", "url": rest.strip()}
    if cmd == "/setkey":
        parts = rest.split(None, 1)
        if len(parts) == 2:
            return {"intent": "set_key", "provider": parts[0].lower(), "value": parts[1].strip()}
        return {"intent": "help"}
    if cmd == "/scan":
        m_u = re.search(r"@?([A-Za-z0-9_.]{2,40})", rest)
        if not m_u:
            return {"intent": "help", "note": "Cú pháp: /scan @username [số_video] [số_ngày]"}
        uname = m_u.group(1)
        after = rest[m_u.end():].strip()
        nums = [int(x) for x in re.findall(r"\b(\d{1,3})\b", after)]
        limit = nums[0] if len(nums) >= 1 else _parse_limit_from_text(raw, 20)
        days = nums[1] if len(nums) >= 2 else (_parse_days_from_text(raw) or 7)
        return {
            "intent": "scan_creator",
            "username": uname,
            "limit": max(1, min(50, limit)),
            "days": days,
            "sort_by": "newest" if ("mới nhất" in low and "view" not in low) else "views",
            "crawl_local": "không crawl" not in low,
            "sync_web": "không web" not in low,
            "capture_url": _extract_web_capture_url(raw),
        }
    if cmd in ("/kalo", "/kalodata"):
        return {
            "intent": "kalodata",
            "query": rest,
            "crawl": any(w in low for w in ("crawl", "lưu kho", "luu kho")),
            "capture_url": _extract_web_capture_url(raw),
        }
    if cmd in ("/sp", "/product", "/soi"):
        parts = rest.split()
        target = parts[0] if parts else ""
        action = parts[1].lower() if len(parts) >= 2 else "affiliate_info"
        action_map = {
            "aff": "affiliate_info", "affiliate": "affiliate_info", "hoahong": "affiliate_info",
            "detail": "detail", "pdp": "detail", "chitiet": "detail",
            "sku": "skus", "skus": "skus",
            "review": "reviews", "reviews": "reviews", "danhgia": "reviews",
            "video": "affiliate_videos", "videos": "affiliate_videos", "kol": "affiliate_videos",
            "link": "share_link", "share": "share_link",
            "enrich": "enrich", "full": "enrich",
        }
        return {"intent": "product_info", "target": target, "action": action_map.get(action, "affiliate_info")}
    if cmd in ("/search", "/tim"):
        return {"intent": "search", "keyword": rest, "search_type": "shop_products", "count": 15}
    if cmd == "/crawl":
        return {"intent": "crawl", "raw": rest, "capture_url": _extract_web_capture_url(raw)}
    if cmd in ("/dl", "/taivideo", "/download"):
        return {"intent": "download_video", "raw": rest}
    if cmd in ("/video", "/taovideo", "/render"):
        return {"intent": "create_video", "raw": rest}

    # 2. Natural Vietnamese Intents
    # A. Creator Scan: mentions @username or "kênh <username>"
    m_at = re.search(r"@([A-Za-z0-9_.]{2,40})", raw)
    m_kenh = re.search(r"(?:kênh|kenh|channel|creator|kol)\s+@?([A-Za-z0-9_.]{2,40})", raw, re.IGNORECASE)
    if (m_at or m_kenh) and any(
        w in low for w in ("video", "quét", "quet", "lấy", "lay", "scan", "view", "crawl", "tuần", "tuan", "sản phẩm", "san pham", "kênh", "kenh")
    ):
        uname = (m_at.group(1) if m_at else m_kenh.group(1)).strip().rstrip(".,;:")  # type: ignore
        days = _parse_days_from_text(raw)
        if days is None and any(w in low for w in ("tuần", "tuan")):
            days = 7
        sort_by = "newest" if ("mới nhất" in low and "view" not in low) else "views"
        # Detect if user explicitly wants to create videos immediately in the same command (not hypothetical "có thể")
        auto_video = (
            any(w in low for w in ("tạo video luôn", "tao video luon", "tạo video ngay", "tao video ngay", "render luôn"))
            and "có thể" not in low
            and "co the" not in low
        )
        return {
            "intent": "scan_creator",
            "username": uname,
            "limit": _parse_limit_from_text(raw, 20),
            "days": days,
            "sort_by": sort_by,
            "crawl_local": "không crawl" not in low,
            "sync_web": "không web" not in low,
            "capture_url": _extract_web_capture_url(raw),
            "auto_video": auto_video,
            "raw": raw,
        }

    # B. Create Video from scanned or explicit products
    if re.search(r"\b(tạo video|tao video|làm video|lam video|render video|chạy video|chay video|chạy sll|chay sll)\b", low):
        if "có thể" not in low and "co the" not in low:
            return {"intent": "create_video", "raw": raw}

    # C. KaloData query
    if any(w in low for w in ("kalodata", "kalopilot", "lọc sản phẩm thắng", "loc san pham thang", "tỷ lệ đơn/video", "đơn/video")):
        return {
            "intent": "kalodata",
            "query": raw,
            "crawl": any(w in low for w in ("crawl", "lưu kho", "luu kho")),
            "capture_url": _extract_web_capture_url(raw),
        }

    # D. Download no-watermark TikTok video
    if any(w in low for w in ("tải video", "tai video", "không logo", "khong logo", "no watermark", "tải mp4", "tai mp4")):
        return {"intent": "download_video", "raw": raw}

    # E. Soi product (ChoCode)
    if any(
        w in low
        for w in (
            "soi sp",
            "soi sản phẩm",
            "soi san pham",
            "soi review",
            "review sản phẩm",
            "review san pham",
            "review sp",
            "xem review",
            "đọc review",
            "doc review",
            "đánh giá sản phẩm",
            "đánh giá sp",
            "xem đánh giá",
            "hoa hồng",
            "hoa hong",
            "xem sku",
            "phân loại sku",
            "chi tiết sản phẩm",
            "chi tiet san pham",
        )
    ):
        action = "affiliate_info"
        if any(w in low for w in ("review", "đánh giá", "danh gia", "nỗi đau")):
            action = "reviews"
        elif "sku" in low or "phân loại" in low:
            action = "skus"
        elif "video" in low:
            action = "affiliate_videos"
        elif "chi tiết" in low or "pdp" in low:
            action = "detail"
        return {"intent": "product_info", "target": raw, "action": action}

    # F. Crawl Product(s) to Tool & Web
    if any(w in low for w in ("crawl", "lưu kho", "luu kho", "đẩy lên web", "day len web")) and (
        re.search(r"\b\d{15,22}\b", raw)
        or "shop.tiktok.com" in low
        or "vt.tiktok.com" in low
        or any(w in low for w in ("tất cả", "tat ca", "các sp", "các sản phẩm"))
    ):
        return {"intent": "crawl", "raw": raw, "capture_url": _extract_web_capture_url(raw)}

    # G. Search TikTok Shop
    m_s = re.match(r"^(?:tìm kiếm|tim kiem|tìm sp|tim sp|tìm sản phẩm|tim san pham|search)\s+(.+)$", raw, re.IGNORECASE)
    if m_s:
        return {"intent": "search", "keyword": m_s.group(1).strip(), "search_type": "shop_products", "count": 15}

    return None


# ---------------- Background Job Watcher (Auto-Send Videos to Telegram) ----------------
def _watch_jobs_and_send(job_ids: list[str], chat_id: int | None) -> None:
    from .telegram_bridge import send_text, send_videos_batch

    pending = set(job_ids)
    completed_by_pid: dict[str, list[str]] = {}
    failed_msgs: list[str] = []
    deadline = time.time() + 3600 * 3  # up to 3h for SLL batch

    while pending and time.time() < deadline:
        time.sleep(15)
        for jid in list(pending):
            try:
                j = _studio_api("GET", f"/api/v1/jobs/{jid}", timeout=15)
            except Exception:
                continue
            st = j.get("status")
            if st == "completed":
                pending.discard(jid)
                vpath = j.get("final_video_path") or ""
                if vpath and pathlib.Path(vpath).is_file() and _mark_job_sent(jid):
                    pid = str(j.get("product_id") or jid)
                    completed_by_pid.setdefault(pid, []).append(vpath)
                    try:
                        send_videos_batch([vpath], chat_id=chat_id)
                    except Exception as exc:
                        failed_msgs.append(f"Gửi video {jid} lỗi: {exc}")
            elif st in ("failed", "stopped"):
                pending.discard(jid)
                failed_msgs.append(f"❌ Job {jid} ({j.get('product_id') or j.get('job_name')}): {j.get('error') or st}")

    if failed_msgs:
        try:
            send_text("⚠️ Cập nhật job lỗi:\n" + "\n".join(failed_msgs), chat_id=chat_id)
        except Exception:
            pass


# ---------------- Command Executors ----------------
def format_scan_creator_report(res: dict[str, Any]) -> str:
    uname = res["username"]
    days = res.get("days")
    vids = res.get("videos") or []
    prods = res.get("unique_products") or []
    web_url = res.get("web_vault_url") or ""

    time_lbl = f"{days} ngày qua" if days else "gần đây"
    if res.get("fallback_all_time"):
        time_lbl = f"gần nhất (không có video mới trong {days} ngày qua)"

    lines = [
        f"🎬 KẾT QUẢ QUÉT KÊNH @{uname} ({time_lbl})",
        f"• Top {len(vids)} video (sắp xếp theo {'nhiều view nhất' if res.get('sort_by') != 'newest' else 'mới nhất'})",
        f"• Tìm thấy {len(prods)} sản phẩm gắn giỏ · Quota ChoCode còn: {res.get('quota_remaining') or '—'}",
        "",
        "📹 DANH SÁCH VIDEO TOP VIEW:",
    ]

    for idx, v in enumerate(vids, 1):
        desc = re.sub(r"\s+", " ", (v.get("desc") or "").strip())[:75]
        p_info = ""
        if v.get("products"):
            p0 = v["products"][0]
            p_info = f"\n   🛍️ SP: {p0['product_id']} | https://shop.tiktok.com/vn/pdp/{p0['product_id']}"
        lines.append(
            f"{idx}. 👁 {_fmt_num(v.get('play_count'))} | ❤️ {_fmt_num(v.get('digg_count'))} | 🕒 {v.get('created_vn')}\n"
            f"   {desc or '(Không caption)'}\n"
            f"   🔗 {v.get('video_url')}{p_info}"
        )

    lines.append("")
    if prods:
        lines.append("🛍️ KHO SẢN PHẨM ĐÃ CRAWL (TOOL + WEB):")
        for idx, p in enumerate(prods, 1):
            t_st = "✅" if p.get("local_ok") else f"❌({str(p.get('local_error') or 'chưa crawl')[:35]})"
            w_st = "✅" if p.get("web_ok") else (f"❌({str(p.get('web_error') or '')[:35]})" if web_url else "—")
            title = (p.get("title") or "(Chưa có tên)")[:72]
            price_s = f" · {p['price']}" if p.get("price") else ""
            lines.append(
                f"#{idx} [{p['product_id']}] {title}{price_s}\n"
                f"   • {p.get('video_count', 1)} vid · Tổng {_fmt_num(p.get('total_views'))} view | Tool: {t_st} | Web: {w_st}\n"
                f"   • Link SP: {p['pdp_url']}"
            )
        lines.append("")
        lines.append("📋 LIST ID SẢN PHẨM (COPY NHANH):")
        lines.append("\n".join(p["product_id"] for p in prods))
        lines.append("")
        lines.append(
            "👉 Ra lệnh tạo video ngay:\n"
            "• Nhắn: tạo video tất cả [mẫu Gia dụng / TPCN / ...] [nv4]\n"
            "• Hoặc: /video 1,2,3 007_suc_khoe_tpcn nv4\n"
            "• Hoặc: /sp 1 reviews (đọc đánh giá khách mua)"
        )
    else:
        lines.append("⚠️ Các video quét được không có sản phẩm TikTok Shop gắn giỏ.")

    return "\n".join(lines)


def _exec_create_video(raw_text: str, chat_id: int | None, send_tg: bool) -> dict[str, Any]:
    from .telegram_bridge import send_text

    sess = load_tg_session()
    pids = _resolve_pids_from_tokens(raw_text, sess)
    if not pids:
        msg = (
            "⚠️ Chưa xác định được Product ID cần tạo video.\n"
            "Hãy quét kênh trước (`/scan @daumegym31`) hoặc gửi trực tiếp Product ID:\n"
            "`/video 1737975084187616629` hoặc `/video 1,2,3` hoặc `tạo video tất cả`"
        )
        if send_tg:
            send_text(msg, chat_id=chat_id)
        return {"ok": False, "reply": msg}

    # Parse version count (1..3)
    versions = 1
    m_ver = re.search(r"(\d)\s*(?:bản|ban|phiên bản|phien ban|ver|version)", raw_text.lower())
    if m_ver:
        versions = max(1, min(3, int(m_ver.group(1))))

    last_prods = sess.get("last_products") or {}
    first_title = (last_prods.get(pids[0]) or {}).get("title", "")
    tpl_id, tpl_name = _resolve_template_from_text(raw_text, sample_title=first_title)
    char_id = _resolve_character_from_text(raw_text)

    if send_tg:
        send_text(
            f"🎬 Đang khởi tạo hàng đợi tạo video Muse AI:\n"
            f"• Số sản phẩm: {len(pids)} SP × {versions} phiên bản = {len(pids) * versions} video\n"
            f"• Template: {tpl_name} ({tpl_id})\n"
            f"• Nhân vật KOC: {char_id}\n"
            f"• Danh sách ID: {', '.join(pids)}",
            chat_id=chat_id,
        )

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

    try:
        if len(items) == 1:
            resp = _studio_api("POST", "/api/v1/jobs", {**items[0], "run_async": True}, timeout=30)
            created_jobs = [resp["job"]]
        else:
            resp = _studio_api(
                "POST",
                "/api/v1/jobs/batch",
                {
                    "defaults": {"template_id": tpl_id, "character_id": char_id},
                    "items": items,
                    "run_async": True,
                },
                timeout=30,
            )
            created_jobs = resp.get("jobs") or []
    except Exception as exc:
        err_msg = f"❌ Không thể gửi lệnh tạo video tới Muse Studio ({HOST}:{PORT}): {exc}"
        if send_tg:
            send_text(err_msg, chat_id=chat_id)
        return {"ok": False, "error": str(exc), "reply": err_msg}

    jids = [str(j["id"]) for j in created_jobs if isinstance(j, dict) and j.get("id")]
    lines = [
        f"✅ Đã xếp hàng {len(jids)} job tạo video trên Muse Agent Studio!",
        f"• Mẫu: {tpl_name} ({tpl_id}) · KOC: {char_id}",
    ]
    for j in created_jobs:
        lines.append(f"• {j.get('id')} — {j.get('job_name')} ({j.get('status')})")
    lines.append("\n⏳ Hệ thống đang tự động render, khi hoàn tất sẽ tự gửi file MP4 1080p lên Telegram cho bạn!")
    reply = "\n".join(lines)
    if send_tg:
        send_text(reply, chat_id=chat_id)
        if jids:
            threading.Thread(target=_watch_jobs_and_send, args=(jids, chat_id), daemon=True).start()
    return {"ok": True, "job_ids": jids, "template_id": tpl_id, "character_id": char_id, "reply": reply}


def execute_telegram_command(
    text: str,
    chat_id: int | None = None,
    send_tg: bool = True,
) -> dict[str, Any]:
    """
    Execute a Telegram text command (slash or natural Vietnamese).
    Returns {"handled": bool, "intent": str, "reply": str, "data": ...}.
    """
    from .telegram_bridge import send_chat_action, send_text, send_video

    parsed = detect_telegram_intent(text)
    if not parsed:
        return {"handled": False, "intent": None, "reply": ""}

    intent = parsed["intent"]

    if intent == "help":
        web_u = get_web_vault_capture_url() or "(chưa cấu hình)"
        reply = (
            "🤖 MUSE AGENT STUDIO — BOT RESEARCH & TẠO VIDEO AI\n\n"
            "📌 LỆNH NHANH (HOẶC NHẮN TIẾNG VIỆT TỰ NHIÊN):\n"
            "1️⃣ Quét kênh KOL + Crawl 2 kho (Tool & Web) + List ID:\n"
            "   • /scan @daumegym31 20 7\n"
            "   • Hoặc nhắn: Lấy 20 video mới và nhiều view nhất của kênh @daumegym31 trong tuần qua, kèm link SP và crawl về kho\n\n"
            "2️⃣ Hỏi KaloData AI lọc SP thắng:\n"
            "   • /kalo Top 10 SP ngành Sức khỏe 7 ngày qua đơn < 5000, đơn/video > 3\n\n"
            "3️⃣ Soi SP (Hoa hồng / SKU / Review / Video KOL):\n"
            "   • /sp <product_id hoặc STT> [affiliate|detail|skus|reviews|videos]\n\n"
            "4️⃣ Tìm kiếm TikTok Shop:\n"
            "   • /search máy ép chậm\n\n"
            "5️⃣ Crawl SP về cả 2 kho (Tool + Web):\n"
            "   • /crawl <product_id1> <product_id2> (hoặc /crawl all)\n\n"
            "6️⃣ Tải video MP4 gốc KHÔNG LOGO gửi thẳng lên Telegram:\n"
            "   • /dl <aweme_id hoặc link TikTok>\n\n"
            "7️⃣ Ra lệnh tạo video Muse AI SLL:\n"
            "   • /video all (hoặc /video 1,2,3 Gia dụng nv4)\n"
            "   • Hoặc nhắn: tạo video từ các sản phẩm trên mẫu TPCN nv4\n\n"
            f"🌐 Web Vault đang gắn: {web_u}\n"
            "• /list · /templates · /status"
        )
        if parsed.get("note"):
            reply = f"ℹ️ {parsed['note']}\n\n" + reply
        if send_tg:
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply}

    if intent == "status":
        kalo_st = get_kalodata_status()
        cho_st = get_chocode_status(check_health=True)
        web_u = get_web_vault_capture_url()
        studio_line = "⚠️ Chưa kết nối được server localhost:18630"
        try:
            h = _studio_api("GET", "/api/v1/health", timeout=8)
            studio_line = (
                f"✅ Online · Acc Muse sống: {h.get('accounts_live')}/{h.get('accounts_total')} · "
                f"Job đang chạy: {h.get('active_jobs')} · Kho SP: {h.get('products_count')} · "
                f"Ổ trống: {h.get('disk_free_gb')} GB"
            )
        except Exception:
            pass
        reply = (
            "📊 TRẠNG THÁI HỆ THỐNG MUSE AGENT STUDIO\n"
            f"• Studio Server: {studio_line}\n"
            f"• KaloData AI: {'✅ OK (' + kalo_st['token_preview'] + ')' if kalo_st['configured'] else '❌ Chưa có Token'}\n"
            f"• ChoCode (145 API): {'✅ Health OK (' + cho_st['key_preview'] + ')' if cho_st.get('health_ok') else ('⚠️ ' + str(cho_st.get('health_error') or 'Chưa có Key'))}\n"
            f"• Quota ChoCode còn: {cho_st.get('quota_remaining') or '—'}\n"
            f"• Web Vault đồng bộ: {web_u or 'Chưa cấu hình'}"
        )
        if send_tg:
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply}

    if intent == "list_ids":
        sess = load_tg_session()
        pids = sess.get("last_product_ids") or []
        pmap = sess.get("last_products") or {}
        if not pids:
            reply = "📭 Chưa có danh sách Product ID gần nhất. Hãy chạy `/scan @username` hoặc `/search <từ khóa>` trước."
        else:
            lines = [f"📋 DANH SÁCH {len(pids)} PRODUCT ID GẦN NHẤT:"]
            for i, pid in enumerate(pids, 1):
                info = pmap.get(pid) or {}
                lines.append(f"#{i} `{pid}` — {(info.get('title') or '')[:65]}")
            lines.append("\n📋 Copy nhanh:\n" + "\n".join(pids))
            lines.append("\n👉 Nhắn `/video 1,2` hoặc `tạo video tất cả` để dựng video!")
            reply = "\n".join(lines)
        if send_tg:
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply, "product_ids": pids}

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
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply}

    if intent == "set_web_url":
        url = parsed.get("url") or ""
        if not url.startswith("http"):
            reply = "⚠️ URL không hợp lệ. Cú pháp: `/setweb https://tt.leviettung01.workers.dev/c/<api_key>`"
        else:
            save_web_vault_capture_url(url)
            reply = f"✅ Đã lưu link Web Vault đồng bộ: {url}"
        if send_tg:
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply}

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
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply}

    if intent == "scan_creator":
        uname = parsed["username"]
        limit = parsed.get("limit", 20)
        days = parsed.get("days")
        sort_by = parsed.get("sort_by", "views")
        cap_url = parsed.get("capture_url")
        if cap_url:
            save_web_vault_capture_url(cap_url)
        if send_tg:
            send_chat_action("typing", chat_id=chat_id)
            send_text(
                f"🔍 Đang quét {limit} video {'nhiều view nhất' if sort_by == 'views' else 'mới nhất'} "
                f"của kênh @{uname}{f' trong {days} ngày qua' if days else ''}, trích xuất link SP & crawl về 2 kho (Tool + Web)...",
                chat_id=chat_id,
            )
        try:
            res = scan_creator_top_videos_and_crawl(
                username=uname,
                limit=limit,
                days=days,
                sort_by=sort_by,
                crawl_local=parsed.get("crawl_local", True),
                sync_web=parsed.get("sync_web", True),
                capture_url=cap_url,
                source_label=f"🤖 TG Scan @{uname}",
            )
            pmap = {p["product_id"]: p for p in res.get("unique_products") or []}
            save_tg_session(
                {
                    "last_creator": uname,
                    "last_product_ids": res.get("product_ids") or [],
                    "last_products": pmap,
                    "last_videos": [
                        {"aweme_id": v["aweme_id"], "video_url": v["video_url"], "play_count": v["play_count"]}
                        for v in (res.get("videos") or [])
                    ],
                }
            )
            reply = format_scan_creator_report(res)
            if send_tg:
                send_text(reply, chat_id=chat_id)
            if parsed.get("auto_video") and res.get("product_ids"):
                _exec_create_video(parsed.get("raw") or "tạo video tất cả", chat_id=chat_id, send_tg=send_tg)
            return {"handled": True, "intent": intent, "reply": reply, "data": res}
        except Exception as exc:
            reply = f"❌ Lỗi quét kênh @{uname}: {exc}"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "error": str(exc)}

    if intent == "kalodata":
        query = (parsed.get("query") or "").strip()
        if not query:
            reply = "⚠️ Cú pháp: `/kalo <câu hỏi phân tích KaloData>`"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply}
        if send_tg:
            send_chat_action("typing", chat_id=chat_id)
            send_text("✨ Đang gửi truy vấn lên KaloData KaloPilot AI (Trial Mode)... Chờ 15–60 giây.", chat_id=chat_id)
        try:
            res = KALO.ask(query, trial_mode=True, auto_fallback_trial=True, max_wait_sec=180.0)
            md = res.get("markdown") or ""
            ext = res.get("extracted_ids") or {}
            pids = ext.get("product_ids") or []
            crawl_lines: list[str] = []
            if pids:
                pmap = {pid: {"product_id": pid, "title": "", "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}"} for pid in pids}
                if parsed.get("crawl"):
                    for pid in pids[:15]:
                        cr = crawl_to_both_warehouses(pid, capture_url=parsed.get("capture_url"), source_label="🤖 TG KaloData")
                        t = (cr.get("local_product") or {}).get("title") or ""
                        pmap[pid]["title"] = t
                        crawl_lines.append(
                            f"• `{pid}` {t[:50]} | Tool:{'✅' if cr['local_ok'] else '❌'} | Web:{'✅' if cr['web_ok'] else '❌'}"
                        )
                save_tg_session({"last_product_ids": pids, "last_products": pmap, "last_kalodata_task_id": res.get("task_id")})
            reply = md
            if pids:
                reply += "\n\n📋 PRODUCT ID PHÁT HIỆN:\n" + "\n".join(f"#{i} {p}" for i, p in enumerate(pids, 1))
                if crawl_lines:
                    reply += "\n\n🛍️ KẾT QUẢ CRAWL 2 KHO:\n" + "\n".join(crawl_lines)
                reply += "\n\n👉 Nhắn `/crawl all` để crawl về 2 kho hoặc `/video 1,2` để tạo video!"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "data": res}
        except Exception as exc:
            reply = f"❌ Lỗi KaloData: {exc}"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "error": str(exc)}

    if intent == "product_info":
        sess = load_tg_session()
        pids = _resolve_pids_from_tokens(parsed.get("target") or "", sess)
        if not pids:
            reply = "⚠️ Thiếu Product ID (hoặc STT từ danh sách `/list`). VD: `/sp 1737975084187616629` hoặc `/sp 1 reviews`"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply}
        pid = pids[0]
        action = parsed.get("action") or "affiliate_info"
        if send_tg:
            send_chat_action("typing", chat_id=chat_id)
        try:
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
                f"🛍️ CHOCODE ({action}) — SP `{pid}`\n"
                f"🔗 https://shop.tiktok.com/vn/pdp/{pid}\n"
                f"Quota còn: {CHOCODE.last_quota_remaining or '—'}\n\n"
                f"{pretty[:3200]}"
            )
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "data": data}
        except Exception as exc:
            reply = f"❌ Lỗi soi SP {pid}: {exc}"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "error": str(exc)}

    if intent == "search":
        kw = (parsed.get("keyword") or "").strip()
        if not kw:
            reply = "⚠️ Cú pháp: `/search <từ khóa>`"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply}
        if send_tg:
            send_chat_action("typing", chat_id=chat_id)
        try:
            data = CHOCODE.search_shop_products(kw, count=int(parsed.get("count") or 15))
            raw_str = json.dumps(data, ensure_ascii=False)
            pids = extract_ids_from_text(raw_str).get("product_ids") or []
            pmap: dict[str, dict[str, Any]] = {}
            items = data.get("products") or data.get("items") or (data.get("data") if isinstance(data.get("data"), list) else []) or []
            lines = [f"🔎 TÌM KIẾM TIKTOK SHOP: '{kw}' (Quota còn: {CHOCODE.last_quota_remaining or '—'})"]
            found_ids: list[str] = []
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
            if not found_ids and pids:
                found_ids = pids[:15]
                for i, pid in enumerate(found_ids, 1):
                    pmap[pid] = {"product_id": pid, "title": "", "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}"}
                    lines.append(f"#{i} `{pid}` — https://shop.tiktok.com/vn/pdp/{pid}")
            if found_ids:
                save_tg_session({"last_product_ids": found_ids, "last_products": pmap})
                lines.append("\n📋 Copy nhanh ID:\n" + "\n".join(found_ids))
                lines.append("\n👉 Nhắn `/crawl all` để lưu vào 2 kho hoặc `/video 1,2` để tạo video!")
            else:
                lines.append(raw_str[:2500])
            reply = "\n".join(lines)
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "data": data}
        except Exception as exc:
            reply = f"❌ Lỗi tìm kiếm '{kw}': {exc}"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "error": str(exc)}

    if intent == "crawl":
        sess = load_tg_session()
        raw = parsed.get("raw") or ""
        pids = _resolve_pids_from_tokens(raw, sess)
        cap_url = parsed.get("capture_url")
        if cap_url:
            save_web_vault_capture_url(cap_url)
        # Also allow raw TikTok short URLs directly
        url_m = re.findall(r"https?://(?:vt|vm|shop|www)\.tiktok\.com/[^\s]+", raw)
        targets = pids or url_m
        if not targets:
            reply = "⚠️ Cần truyền Product ID, link TikTok Shop hoặc `/crawl all`."
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply}
        if send_tg:
            send_text(f"🛍️ Đang crawl {len(targets)} sản phẩm về cả 2 kho (Tool + Web)...", chat_id=chat_id)
        results = []
        lines = [f"✅ KẾT QUẢ CRAWL {len(targets)} SẢN PHẨM (TOOL + WEB):"]
        new_pids: list[str] = []
        pmap: dict[str, dict[str, Any]] = dict(sess.get("last_products") or {})
        for idx, t in enumerate(targets, 1):
            cr = crawl_to_both_warehouses(t, capture_url=cap_url, source_label="🤖 TG Crawl")
            results.append(cr)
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
            lines.append("\n👉 Nhắn `/video all` hoặc `/video 1,2` để tạo video!")
        reply = "\n".join(lines)
        if send_tg:
            send_text(reply, chat_id=chat_id)
        return {"handled": True, "intent": intent, "reply": reply, "results": results}

    if intent == "download_video":
        sess = load_tg_session()
        raw = parsed.get("raw") or ""
        aid = extract_aweme_id(raw)
        if not aid:
            # Allow selecting by index from last_videos (e.g. "/dl 1")
            m_idx = re.search(r"\b(\d{1,2})\b", raw)
            vids = sess.get("last_videos") or []
            if m_idx and 1 <= int(m_idx.group(1)) <= len(vids):
                aid = str(vids[int(m_idx.group(1)) - 1].get("aweme_id") or "")
        if not aid:
            reply = "⚠️ Cần truyền `aweme_id`, link video TikTok hoặc STT video vừa quét (VD: `/dl 1` hoặc `/dl 7716967467368697109`)."
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply}
        if send_tg:
            send_chat_action("upload_video", chat_id=chat_id)
        try:
            dl = CHOCODE.download_video_no_watermark(aid)
            reply = f"✅ Đã tải video không logo `{dl['aweme_id']}` ({dl['size_mb']} MB)\n📁 {dl['saved_to']}"
            if send_tg:
                send_video(dl["saved_to"], caption=f"🎬 Video không logo #{dl['aweme_id']} ({dl['size_mb']} MB)", chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "data": dl}
        except Exception as exc:
            reply = f"❌ Lỗi tải video {aid}: {exc}"
            if send_tg:
                send_text(reply, chat_id=chat_id)
            return {"handled": True, "intent": intent, "reply": reply, "error": str(exc)}

    if intent == "create_video":
        return {"handled": True, "intent": intent, **_exec_create_video(parsed.get("raw") or "", chat_id=chat_id, send_tg=send_tg)}

    return {"handled": False, "intent": intent, "reply": ""}
