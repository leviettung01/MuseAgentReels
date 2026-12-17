"""
Unified Dual-Platform TikTok & TikTok Shop API Module for Muse Agent Studio.

Integrates `leviettung01/tiktok-api` (zero external dependencies — stdlib urllib):
  1. KaloData (KaloPilot AI): macro market analytics, 7d/30d winning product
     discovery, order-to-video ratio, ad ROAS, script breakdowns, trial-mode guard.
  2. ChoCode TikTok App API (145 real-time endpoints): product PDP/SKUs,
     affiliate commissions, buyer reviews, creator profiles/videos/affiliate GMV,
     live rooms, search, and no-watermark MP4 video downloads.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Sequence, Union

from .config import DATA_DIR, RESEARCH_DOWNLOADS_DIR, load_settings, push_log, save_settings

# ---------------- KaloData Constants ----------------
KALODATA_BASE_URL = "https://www.kalodata.com/api/pilot/skill/ext/v1"
KALOPILOT_DIR = pathlib.Path.home() / ".kalopilot"
KALODATA_TOKEN_FILE = KALOPILOT_DIR / "token"
KALODATA_TASK_FILE = KALOPILOT_DIR / "task_id"
LOCAL_KALODATA_TASK_FILE = DATA_DIR / "kalodata_last_task_id.txt"

TRIAL_PRIVILEGE_NOTE = (
    "\n\n[Lưu ý giới hạn đặc quyền gói hiện tại: khi gọi bất kỳ công cụ nào "
    "(Product Rankings, Video Rankings, Shop Rankings...), chỉ truyền tối đa 1 danh mục "
    "(1 category_id duy nhất) và đặt số lượng trả về tối đa 10 dòng/sản phẩm/video "
    "(limit <= 10 / page_size <= 10) cho mỗi lần gọi công cụ.]"
)

TRIAL_RETRY_PROMPT = (
    "Tiếp tục với các đặc quyền hiện tại của gói tài khoản: khi gọi bất kỳ công cụ nào "
    "(Product Rankings, Video Rankings, Shop Rankings, Creator Rankings...), BẮT BUỘC chỉ "
    "truyền tối đa 1 danh mục duy nhất (1 category_id) và đặt giới hạn kết quả mỗi lần gọi "
    "tối đa 10 mục (limit <= 10 / page_size <= 10). Nếu đã lấy đủ dữ liệu sản phẩm ở các "
    "bước trước thì không gọi vượt quota video nữa mà hãy tổng hợp và xuất ngay báo cáo "
    "kết quả cuối cùng theo đúng yêu cầu ban đầu."
)

# ---------------- ChoCode Constants ----------------
CHOCODE_BASE_URL = "https://tiktok-app.chocode.com.vn"
CHOCODE_DIR = pathlib.Path.home() / ".chocode"
CHOCODE_KEY_FILE = CHOCODE_DIR / "api_key"
CHOCODE_OPENAPI_PATH = pathlib.Path(__file__).resolve().parent / "schemas" / "chocode_openapi.json"

_CACHED_OPENAPI_SPEC: dict[str, Any] | None = None


def _mask_secret(secret: str, head: int = 6, tail: int = 6) -> str:
    s = (secret or "").strip()
    if not s:
        return ""
    if len(s) <= head + tail + 3:
        return s[:3] + "..." + s[-2:] if len(s) > 5 else "***"
    return f"{s[:head]}...{s[-tail:]}"


# ---------------- Credential Helpers (Synced: settings.json + ENV + ~/.home) ----------------
def resolve_kalodata_token(custom_token: str | None = None) -> tuple[str, str]:
    """Return (token, source) without raising."""
    if custom_token and custom_token.strip():
        return custom_token.strip(), "explicit"
    st = load_settings()
    st_tok = str(st.get("kalodata_token") or "").strip()
    if st_tok:
        return st_tok, "settings"
    env_tok = os.environ.get("KALODATA_TOKEN", "").strip()
    if env_tok:
        return env_tok, "env"
    if KALODATA_TOKEN_FILE.is_file():
        try:
            ftok = KALODATA_TOKEN_FILE.read_text(encoding="utf-8").strip()
            if ftok:
                return ftok, str(KALODATA_TOKEN_FILE)
        except Exception:
            pass
    return "", ""


def load_kalodata_token(custom_token: str | None = None) -> str:
    tok, _ = resolve_kalodata_token(custom_token)
    if not tok:
        raise FileNotFoundError(
            "Chưa cấu hình KaloData Bearer Token. Hãy nhập mã 64 ký tự hex trong tab "
            "'Research TikTok API' hoặc đặt KALODATA_TOKEN / ~/.kalopilot/token."
        )
    return tok


def save_kalodata_token(new_token: str) -> dict[str, Any]:
    clean = (new_token or "").strip()
    if not clean:
        raise ValueError("KaloData token không được để trống.")
    save_settings({"kalodata_token": clean})
    synced_home = False
    try:
        KALOPILOT_DIR.mkdir(parents=True, exist_ok=True)
        KALODATA_TOKEN_FILE.write_text(clean, encoding="utf-8")
        try:
            os.chmod(KALODATA_TOKEN_FILE, 0o600)
        except OSError:
            pass
        synced_home = True
    except Exception:
        pass
    push_log("Đã cập nhật KaloData Bearer Token mới.", "info", "tiktok_api")
    return {
        "updated": True,
        "token_preview": _mask_secret(clean, 6, 6),
        "token_length": len(clean),
        "synced_home_file": str(KALODATA_TOKEN_FILE) if synced_home else "",
    }


def load_last_kalodata_task_id() -> str | None:
    for p in (LOCAL_KALODATA_TASK_FILE, KALODATA_TASK_FILE):
        if p.is_file():
            try:
                val = p.read_text(encoding="utf-8").strip()
                if val:
                    return val
            except Exception:
                pass
    return None


def save_last_kalodata_task_id(task_id: str) -> None:
    tid = (task_id or "").strip()
    if not tid:
        return
    try:
        LOCAL_KALODATA_TASK_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_KALODATA_TASK_FILE.write_text(tid, encoding="utf-8")
    except Exception:
        pass
    try:
        KALOPILOT_DIR.mkdir(parents=True, exist_ok=True)
        KALODATA_TASK_FILE.write_text(tid, encoding="utf-8")
    except Exception:
        pass


def resolve_chocode_api_key(custom_key: str | None = None) -> tuple[str, str]:
    """Return (api_key, source) without raising."""
    if custom_key and custom_key.strip():
        return custom_key.strip(), "explicit"
    st = load_settings()
    st_key = str(st.get("chocode_api_key") or "").strip()
    if st_key:
        return st_key, "settings"
    env_key = os.environ.get("CHOCODE_API_KEY", "").strip()
    if env_key:
        return env_key, "env"
    if CHOCODE_KEY_FILE.is_file():
        try:
            fkey = CHOCODE_KEY_FILE.read_text(encoding="utf-8").strip()
            if fkey:
                return fkey, str(CHOCODE_KEY_FILE)
        except Exception:
            pass
    return "", ""


def load_chocode_api_key(custom_key: str | None = None) -> str:
    key, _ = resolve_chocode_api_key(custom_key)
    if not key:
        raise FileNotFoundError(
            "Chưa cấu hình ChoCode X-API-Key. Hãy nhập khóa 'tk_live_...' trong tab "
            "'Research TikTok API' hoặc đặt CHOCODE_API_KEY / ~/.chocode/api_key."
        )
    return key


def save_chocode_api_key(new_key: str) -> dict[str, Any]:
    clean = (new_key or "").strip()
    if not clean:
        raise ValueError("ChoCode API key không được để trống.")
    save_settings({"chocode_api_key": clean})
    synced_home = False
    try:
        CHOCODE_DIR.mkdir(parents=True, exist_ok=True)
        CHOCODE_KEY_FILE.write_text(clean, encoding="utf-8")
        try:
            os.chmod(CHOCODE_KEY_FILE, 0o600)
        except OSError:
            pass
        synced_home = True
    except Exception:
        pass
    push_log("Đã cập nhật ChoCode X-API-Key mới.", "info", "tiktok_api")
    return {
        "updated": True,
        "key_preview": _mask_secret(clean, 10, 6),
        "key_length": len(clean),
        "synced_home_file": str(CHOCODE_KEY_FILE) if synced_home else "",
    }


# ---------------- OpenAPI Spec Helpers (145 ChoCode Endpoints Offline) ----------------
def load_chocode_openapi_spec() -> dict[str, Any] | None:
    global _CACHED_OPENAPI_SPEC
    if _CACHED_OPENAPI_SPEC is not None:
        return _CACHED_OPENAPI_SPEC
    if CHOCODE_OPENAPI_PATH.is_file():
        try:
            _CACHED_OPENAPI_SPEC = json.loads(CHOCODE_OPENAPI_PATH.read_text(encoding="utf-8"))
        except Exception:
            _CACHED_OPENAPI_SPEC = None
    return _CACHED_OPENAPI_SPEC


def count_chocode_endpoints() -> int:
    spec = load_chocode_openapi_spec()
    return len((spec or {}).get("paths") or {})


def normalize_endpoint_path(endpoint: str) -> str:
    raw = (endpoint or "").strip()
    if not raw:
        raise ValueError("Endpoint không được để trống.")
    if raw in ("/health", "health"):
        return "/health"
    if raw.startswith("/v1/"):
        return raw
    if raw.startswith("v1/"):
        return f"/{raw}"
    if raw.startswith("/"):
        return raw
    return f"/v1/tiktok/{raw}"


def detect_http_method(normalized_path: str, fallback: str = "GET") -> str:
    spec = load_chocode_openapi_spec()
    item = ((spec or {}).get("paths") or {}).get(normalized_path)
    if not item:
        return fallback
    if "get" in item and "post" not in item:
        return "GET"
    if "post" in item and "get" not in item:
        return "POST"
    return fallback


def list_chocode_endpoints(
    tag: str | None = None,
    keyword: str | None = None,
    endpoint: str | None = None,
) -> dict[str, Any]:
    """Browse or search all 145 ChoCode TikTok App API endpoints offline (0 quota)."""
    spec = load_chocode_openapi_spec()
    if not spec or not spec.get("paths"):
        return {"error": "Không tìm thấy tệp schema OpenAPI cục bộ.", "count": 0, "endpoints": [], "tags": []}

    schemas = (spec.get("components") or {}).get("schemas") or {}
    if endpoint and endpoint.strip():
        norm = normalize_endpoint_path(endpoint)
        op_obj = spec["paths"].get(norm)
        # Resolve $ref schema for requestBody if present so UI/Agent sees exact fields
        resolved_body_schema = None
        if isinstance(op_obj, dict):
            for m_obj in op_obj.values():
                if not isinstance(m_obj, dict):
                    continue
                rb = (((m_obj.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
                if isinstance(rb, dict):
                    ref = rb.get("$ref")
                    if not ref and isinstance(rb.get("anyOf"), list):
                        for item in rb["anyOf"]:
                            if isinstance(item, dict) and item.get("$ref"):
                                ref = item["$ref"]
                                break
                    if ref and ref.startswith("#/components/schemas/"):
                        sname = ref.rsplit("/", 1)[-1]
                        resolved_body_schema = schemas.get(sname)
        return {
            "path": norm,
            "spec": op_obj,
            "request_body_schema": resolved_body_schema,
        }

    kw = (keyword or "").strip().lower()
    tag_filter = (tag or "").strip().lower()
    all_tags: dict[str, int] = {}
    matches: list[dict[str, Any]] = []

    for path_key, methods in spec["paths"].items():
        if not isinstance(methods, dict):
            continue
        for m, op in methods.items():
            if m not in ("get", "post") or not isinstance(op, dict):
                continue
            op_tags = op.get("tags") or ["Other"]
            for t in op_tags:
                all_tags[t] = all_tags.get(t, 0) + 1
            if tag_filter and not any(t.lower() == tag_filter for t in op_tags):
                continue
            summary = str(op.get("summary") or "")
            desc = str(op.get("description") or "")
            if kw and kw not in path_key.lower() and kw not in summary.lower() and kw not in desc.lower():
                continue
            query_params = [prm.get("name") for prm in (op.get("parameters") or []) if isinstance(prm, dict) and prm.get("name")]
            short_name = path_key.removeprefix("/v1/tiktok/")
            matches.append(
                {
                    "name": short_name,
                    "method": m.upper(),
                    "path": path_key,
                    "tags": op_tags,
                    "summary": summary,
                    "description": desc[:220],
                    "query_params": query_params,
                    "has_json_body": bool(op.get("requestBody")),
                }
            )

    tag_summary = [{"tag": k, "count": v} for k, v in sorted(all_tags.items(), key=lambda x: (-x[1], x[0]))]
    return {"count": len(matches), "total_endpoints": len(spec["paths"]), "tags": tag_summary, "endpoints": matches}


# ---------------- Extraction & Formatting Helpers ----------------
def format_kalodata_markdown(result: dict[str, Any]) -> str:
    status = result.get("status")
    if status == "error":
        err = result.get("error") or {}
        code = f"[{err.get('code')}] " if err.get("code") else ""
        msg = err.get("message") or "Unknown error"
        return f"ERROR: {code}{msg}"
    if status != "completed":
        return f"Status: {status} (task_id: {result.get('task_id')})"

    parts: list[str] = []
    if result.get("text"):
        parts.append(str(result["text"]).strip())
    if result.get("report"):
        parts.append(str(result["report"]).strip())
    if result.get("report_url"):
        parts.append(f"Xem báo cáo đầy đủ: {result['report_url']}")

    meta = [f"task_id: {result.get('task_id')}"]
    if result.get("credits_consumed") is not None:
        meta.append(f"credits_consumed: {result['credits_consumed']}")
    parts.append(f"\n---\n*({' | '.join(meta)})*")
    return "\n\n".join(parts)


def extract_ids_from_text(text: str) -> dict[str, list[str]]:
    """Extract likely TikTok Shop product_ids and TikTok video aweme_ids from a report/text."""
    if not text:
        return {"product_ids": [], "video_ids": []}
    s = str(text)
    prod_ids: list[str] = []
    vid_ids: list[str] = []
    seen_p: set[str] = set()
    seen_v: set[str] = set()

    # Explicit product URLs/patterns first
    for pat in (
        r"(?:product[/_]?id=|/pdp/|/product/|/p/)([0-9]{12,25})",
        r"\b(17[0-9]{15,20})\b",
    ):
        for m in re.finditer(pat, s, re.IGNORECASE):
            pid = m.group(1)
            if pid not in seen_p:
                seen_p.add(pid)
                prod_ids.append(pid)

    # Explicit video URLs/patterns
    for pat in (
        r"(?:/video/|aweme_id=)([0-9]{15,22})",
        r"\b(7[0-9]{17,19})\b",
    ):
        for m in re.finditer(pat, s, re.IGNORECASE):
            vid = m.group(1)
            if vid not in seen_v and vid not in seen_p:
                seen_v.add(vid)
                vid_ids.append(vid)

    return {"product_ids": prod_ids[:30], "video_ids": vid_ids[:30]}


def extract_aweme_id(raw_input: str) -> str:
    """Extract aweme_id (15-22 digits) from a raw video ID or TikTok URL."""
    s = (raw_input or "").strip()
    if not s:
        return ""
    for pat in (
        r"/video/([0-9]{15,22})",
        r"/photo/([0-9]{15,22})",
        r"aweme_id=([0-9]{15,22})",
        r"\b([0-9]{15,22})\b",
    ):
        m = re.search(pat, s, re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def extract_shop_anchors(aweme: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(aweme, dict):
        return []
    found: list[dict[str, Any]] = []
    for anc in aweme.get("anchors") or []:
        if not isinstance(anc, dict):
            continue
        if anc.get("type") == 35 and anc.get("extra"):
            try:
                items = json.loads(anc["extra"]) if isinstance(anc["extra"], str) else anc["extra"]
                if not isinstance(items, list):
                    items = [items]
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    ie = (
                        json.loads(it["extra"])
                        if isinstance(it.get("extra"), str)
                        else (it.get("extra") or it)
                    )
                    if not isinstance(ie, dict):
                        continue
                    pid = str(ie.get("product_id") or "")
                    if not pid:
                        continue
                    found.append(
                        {
                            "product_id": pid,
                            "seller_id": str(ie["seller_id"]) if ie.get("seller_id") else None,
                            "title": (ie.get("title") or "").strip(),
                            "seo_url": ie.get("seo_url") or f"https://shop.tiktok.com/vn/pdp/{pid}?source=anchor",
                            "web_url": f"https://www.tiktok.com/view/product/{pid}",
                            "cover_url": ie.get("cover_url"),
                            "sku_ids": [str(s.get("sku_id")) for s in (ie.get("skus") or []) if isinstance(s, dict) and s.get("sku_id")],
                            "categories": [
                                c.get("category_name")
                                for c in (ie.get("categories") or [])
                                if isinstance(c, dict) and c.get("category_name")
                            ],
                        }
                    )
            except Exception:
                pass
    return found


def extract_no_watermark_url(video_resp: dict[str, Any]) -> str | None:
    if not isinstance(video_resp, dict):
        return None
    for key in ("no_watermark_url", "no_watermark_play_url", "play_url"):
        if video_resp.get(key):
            return str(video_resp[key])
    data = video_resp.get("data")
    if isinstance(data, dict):
        for key in ("no_watermark_url", "no_watermark_play_url", "play_url"):
            if data.get(key):
                return str(data[key])
    urls = (
        (((video_resp.get("aweme_detail") or {}).get("video") or {}).get("play_addr") or {}).get("url_list")
        or (((video_resp.get("video") or {}).get("play_addr") or {}).get("url_list"))
        or []
    )
    return str(urls[0]) if urls else None


def _format_vnd_price(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, dict):
        for k in ("format_price", "real_price", "sale_price", "price_str", "min_price", "price"):
            if val.get(k):
                return _format_vnd_price(val[k])
        return ""
    if isinstance(val, (int, float)):
        if val <= 0:
            return ""
        return f"{int(val):,}₫".replace(",", ".")
    return str(val).strip()


def _collect_image_urls(obj: Any, out: list[str], depth: int = 0) -> None:
    if depth > 8 or obj is None or len(out) >= 30:
        return
    if isinstance(obj, str):
        if obj.startswith("http") and any(
            h in obj.lower() for h in ("ibyteimg", "tiktokcdn", "ttcdn", "tos-", ".jpg", ".jpeg", ".png", ".webp")
        ):
            out.append(obj)
        return
    if isinstance(obj, list):
        for item in obj:
            _collect_image_urls(item, out, depth + 1)
        return
    if isinstance(obj, dict):
        # Prioritize explicit image containers
        for key in (
            "gallery_images",
            "images",
            "product_images",
            "main_images",
            "sku_images",
            "cover_url",
            "cover",
            "image",
            "thumb_url_list",
            "url_list",
            "url",
        ):
            if key in obj and obj[key]:
                val = obj[key]
                if key == "url_list" and isinstance(val, list) and val:
                    _collect_image_urls(val[0], out, depth + 1)
                else:
                    _collect_image_urls(val, out, depth + 1)


def extract_product_record_from_chocode(
    pid: str,
    detail_resp: dict[str, Any] | None = None,
    skus_resp: dict[str, Any] | None = None,
    aff_resp: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    Normalize ChoCode TikTok Shop responses (get_product_detail / get_product_skus /
    get_product_affiliate_info) into the standard product_crawler dict schema.
    """
    title = ""
    shop_name = ""
    price = ""
    original_price = ""
    sold_count = ""
    description = ""
    variations: list[str] = []
    image_urls: list[str] = []
    commission_note = ""

    sources = [x for x in (detail_resp, aff_resp, skus_resp) if isinstance(x, dict)]
    if not sources:
        return None

    def _walk(o: Any, depth: int = 0) -> None:
        nonlocal title, shop_name, price, original_price, sold_count, description, commission_note
        if depth > 10 or not isinstance(o, dict):
            return
        # Title
        if not title:
            for k in ("title", "product_name", "name"):
                v = o.get(k)
                if isinstance(v, str) and len(v.strip()) >= 3:
                    # Avoid grabbing shop/seller name as product title
                    if k != "name" or any(pk in o for pk in ("product_id", "skus", "price", "images", "gallery_images")):
                        title = v.strip()
                        break
        # Shop / Seller
        if not shop_name:
            if isinstance(o.get("seller"), dict) and o["seller"].get("name"):
                shop_name = str(o["seller"]["name"]).strip()
            elif isinstance(o.get("shop"), dict) and o["shop"].get("name"):
                shop_name = str(o["shop"]["name"]).strip()
            else:
                for k in ("shop_name", "seller_name", "store_name"):
                    if isinstance(o.get(k), str) and o[k].strip():
                        shop_name = o[k].strip()
                        break
        # Price
        if not price:
            for k in ("sale_price", "real_price", "format_price", "price", "min_price"):
                if o.get(k):
                    p_str = _format_vnd_price(o[k])
                    if p_str:
                        price = p_str
                        break
        if not original_price:
            for k in ("original_price", "market_price", "origin_price"):
                if o.get(k):
                    op_str = _format_vnd_price(o[k])
                    if op_str:
                        original_price = op_str
                        break
        # Sold count
        if not sold_count:
            for k in ("sold_count_str", "sold_count", "sold_total_label", "sold", "sales"):
                v = o.get(k)
                if v not in (None, "", 0, "0"):
                    sold_count = str(v).strip()
                    break
        # Description
        if not description:
            for k in ("desc_detail", "product_description", "description"):
                v = o.get(k)
                if isinstance(v, str) and len(v.strip()) > 10:
                    description = v.strip()[:2500]
                    break
        # Affiliate commission note
        if not commission_note and o.get("commission_rate") not in (None, ""):
            rate = o.get("commission_rate")
            est = o.get("estimated_commission") or ""
            commission_note = f"Hoa hồng Affiliate: {rate}" + (f" (ước tính {est})" if est else "")

        # SKUs / variations
        for sk_key in ("skus", "sku_list", "variations"):
            sks = o.get(sk_key)
            if isinstance(sks, list):
                for sk in sks[:20]:
                    if isinstance(sk, str) and sk.strip() and sk.strip() not in variations:
                        variations.append(sk.strip())
                    elif isinstance(sk, dict):
                        spec = str(sk.get("sku_specification") or sk.get("title") or sk.get("name") or sk.get("sale_props_str") or "").strip()
                        sk_p = _format_vnd_price(sk.get("price") or sk.get("sale_price"))
                        lbl = f"{spec} ({sk_p})" if spec and sk_p else (spec or sk_p)
                        if lbl and lbl not in variations:
                            variations.append(lbl)
                        _collect_image_urls(sk, image_urls, depth=0)

        # Images
        for im_key in ("gallery_images", "images", "product_images", "main_images", "cover_url"):
            if o.get(im_key):
                _collect_image_urls(o[im_key], image_urls, depth=0)

        for k, v in o.items():
            if k in ("reviews", "review_list", "comments", "affiliate_videos", "videos", "aweme_list"):
                continue
            if isinstance(v, dict):
                _walk(v, depth + 1)
            elif isinstance(v, list):
                for sub in v[:10]:
                    if isinstance(sub, dict):
                        _walk(sub, depth + 1)

    for src in sources:
        _walk(src, 0)

    # Deduplicate image URLs
    dedup_imgs: list[str] = []
    seen_u: set[str] = set()
    for u in image_urls:
        if u not in seen_u:
            seen_u.add(u)
            dedup_imgs.append(u)

    if not title and not dedup_imgs:
        return None

    desc_parts = [p for p in [description, commission_note, ("Phân loại SKU: " + ", ".join(variations[:10])) if variations and not description else ""] if p]
    return {
        "product_id": str(pid),
        "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}",
        "title": title,
        "shop_name": shop_name,
        "price": price,
        "original_price": original_price,
        "sold_count": sold_count,
        "description": "\n".join(desc_parts).strip(),
        "variations": variations,
        "image_urls": dedup_imgs,
        "source": "chocode",
    }


# ---------------- KaloData Client ----------------
class KaloDataClient:
    def __init__(
        self,
        token: str | None = None,
        base_url: str = KALODATA_BASE_URL,
        timeout: int = 30,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get_token(self) -> str:
        return load_kalodata_token(self.token)

    def submit_query(
        self,
        query: str,
        task_id: str | None = None,
        trial_mode: bool = True,
    ) -> dict[str, Any]:
        if not query or not query.strip():
            raise ValueError("Câu hỏi KaloData không được để trống.")
        token = self.get_token()
        final_query = query.strip()
        if trial_mode and "limit <= 10" not in final_query:
            final_query += TRIAL_PRIVILEGE_NOTE

        payload: dict[str, Any] = {"query": final_query}
        if task_id and task_id.strip():
            payload["task_id"] = task_id.strip()

        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/async/submit",
            data=data_bytes,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {token}",
                "User-Agent": "muse-kalodata-client/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"KaloData HTTP {e.code} khi submit: {err_body[:400]}") from e

        new_task_id = (body.get("data") or {}).get("task_id")
        if not body.get("success") or not new_task_id:
            raise RuntimeError(f"KaloData từ chối submit: {body.get('message') or body}")

        save_last_kalodata_task_id(new_task_id)
        push_log(f"KaloData đã gửi truy vấn (task_id={new_task_id}, trial_mode={trial_mode})", "info", "tiktok_api")
        return {
            "task_id": new_task_id,
            "status": (body.get("data") or {}).get("status", "submitted"),
            "raw": body,
        }

    def get_result(self, task_id: str | None = None) -> dict[str, Any]:
        resolved_id = (task_id or load_last_kalodata_task_id() or "").strip()
        if not resolved_id:
            raise ValueError("Chưa truyền task_id và không có task_id gần nhất.")
        token = self.get_token()
        qs = urllib.parse.urlencode({"task_id": resolved_id})
        req = urllib.request.Request(
            f"{self.base_url}/chat/async/result?{qs}",
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": "muse-kalodata-client/1.0",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"KaloData HTTP {e.code} khi lấy kết quả: {err_body[:400]}") from e

        if not body.get("success") and not body.get("data"):
            raise RuntimeError(f"KaloData lấy kết quả thất bại: {body.get('message') or body}")

        d = body.get("data") or {}
        res = {
            "task_id": d.get("task_id") or resolved_id,
            "status": d.get("status") or "unknown",
            "message_id": d.get("message_id"),
            "text": d.get("text"),
            "report": d.get("report"),
            "report_url": d.get("report_url"),
            "credits_consumed": d.get("credits_consumed"),
            "token_usage": d.get("token_usage"),
            "error": d.get("error"),
            "raw": body,
        }
        res["markdown"] = format_kalodata_markdown(res)
        res["extracted_ids"] = extract_ids_from_text(res["markdown"])
        return res

    def wait_for_result(
        self,
        task_id: str | None = None,
        initial_delay_sec: float = 10.0,
        poll_interval_sec: float = 10.0,
        max_wait_sec: float = 180.0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        start = time.monotonic()
        if initial_delay_sec > 0:
            time.sleep(min(initial_delay_sec, max_wait_sec))

        while True:
            res = self.get_result(task_id)
            if on_progress:
                on_progress(res)
            if res["status"] not in ("running", "submitted"):
                return res
            if time.monotonic() - start >= max_wait_sec:
                return res
            time.sleep(poll_interval_sec)

    def ask(
        self,
        query: str,
        task_id: str | None = None,
        trial_mode: bool = True,
        auto_fallback_trial: bool = True,
        initial_delay_sec: float = 12.0,
        poll_interval_sec: float = 10.0,
        max_wait_sec: float = 180.0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max_wait_sec
        sub = self.submit_query(query, task_id=task_id, trial_mode=trial_mode)
        active_task_id = sub["task_id"]
        fallback_attempts = 0

        while True:
            remaining = max(5.0, deadline - time.monotonic())
            res = self.wait_for_result(
                active_task_id,
                initial_delay_sec=initial_delay_sec,
                poll_interval_sec=poll_interval_sec,
                max_wait_sec=remaining,
                on_progress=on_progress,
            )

            err_code = (res.get("error") or {}).get("code")
            if (
                res["status"] == "error"
                and err_code == "MEMBERSHIP_REQUIRED"
                and auto_fallback_trial
                and fallback_attempts < 2
                and time.monotonic() + 15.0 < deadline
            ):
                fallback_attempts += 1
                push_log(f"KaloData chạm giới hạn Trial ({err_code}) — tự động retry an toàn lần {fallback_attempts}...", "warn", "tiktok_api")
                retry_sub = self.submit_query(TRIAL_RETRY_PROMPT, task_id=active_task_id, trial_mode=False)
                active_task_id = retry_sub["task_id"]
                continue

            res["markdown"] = format_kalodata_markdown(res)
            res["extracted_ids"] = extract_ids_from_text(res["markdown"])
            return res


# ---------------- ChoCode TikTok App Client (145 Endpoints) ----------------
class ChoCodeTikTokClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = CHOCODE_BASE_URL,
        timeout: int = 45,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.last_quota_remaining: str | None = None

    def get_api_key(self) -> str:
        return load_chocode_api_key(self.api_key)

    def call(
        self,
        endpoint: str,
        method: str = "AUTO",
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm_path = normalize_endpoint_path(endpoint)
        resolved_method = (method or "AUTO").upper()
        if resolved_method == "AUTO":
            resolved_method = detect_http_method(norm_path, "POST" if body else "GET")

        url = f"{self.base_url}{norm_path}"
        if params:
            clean_params = {k: str(v) for k, v in params.items() if v is not None and v != ""}
            if clean_params:
                url = f"{url}?{urllib.parse.urlencode(clean_params)}"

        headers = {
            "X-API-Key": self.get_api_key(),
            "User-Agent": "MuseChoCodeSDK/1.0",
        }
        data_bytes: bytes | None = None
        if resolved_method not in ("GET", "HEAD"):
            headers["Content-Type"] = "application/json; charset=utf-8"
            data_bytes = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=resolved_method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                quota = resp.headers.get("x-quota-remaining")
                if quota is not None:
                    self.last_quota_remaining = quota
                raw_text = resp.read().decode("utf-8")
                return json.loads(raw_text)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"ChoCode HTTP {e.code} on {norm_path}: {err_body[:500]}") from e

    # --- System & Auth ---
    def health(self) -> dict[str, Any]:
        return self.call("/health", method="GET")

    def get_cookie_status(self) -> dict[str, Any]:
        return self.call("get_cookie_status", method="GET")

    def set_cookie(self, cookie: str) -> dict[str, Any]:
        return self.call("set_cookie", method="POST", body={"cookie": cookie})

    # --- Creator & User ---
    def get_creator_profile(self, username: str) -> dict[str, Any]:
        return self.call("get_creator_profile", method="GET", params={"username": username.strip().lstrip("@")})

    def get_creator_videos(self, username: str, limit: int = 20, since: int | None = None) -> dict[str, Any]:
        return self.call(
            "get_creator_videos",
            method="GET",
            params={"username": username.strip().lstrip("@"), "limit": limit, "since": since},
        )

    def get_creator_affiliate_profile(self, username: str) -> dict[str, Any]:
        return self.call(
            "get_creator_affiliate_profile",
            method="GET",
            params={"username": username.strip().lstrip("@")},
        )

    def get_creator_affiliate_products(
        self,
        creator_id: str | None = None,
        sec_user_id: str | None = None,
        count: int = 20,
    ) -> dict[str, Any]:
        return self.call(
            "get_creator_affiliate_products",
            method="GET",
            params={"creator_id": creator_id, "sec_user_id": sec_user_id, "count": count},
        )

    def get_user_profile(self, user_id: str | None = None, sec_user_id: str | None = None) -> dict[str, Any]:
        return self.call("get_user_profile", method="GET", params={"user_id": user_id, "sec_user_id": sec_user_id})

    def get_user_posts(
        self,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        count: int = 20,
        max_cursor: int = 0,
    ) -> dict[str, Any]:
        return self.call(
            "get_user_posts",
            method="GET",
            params={"user_id": user_id, "sec_user_id": sec_user_id, "count": count, "max_cursor": max_cursor},
        )

    # --- Video & No-Watermark Download ---
    def get_video_detail(self, aweme_id: Union[str, int]) -> dict[str, Any]:
        return self.call("get_video_detail", method="GET", params={"aweme_id": str(aweme_id).strip()})

    def get_video_batch(self, aweme_ids: Union[str, Sequence[Union[str, int]]]) -> dict[str, Any]:
        ids_str = aweme_ids if isinstance(aweme_ids, str) else ",".join(str(x).strip() for x in aweme_ids)
        return self.call("get_video_batch", method="GET", params={"aweme_ids": ids_str})

    def get_video_play_url(self, aweme_id: Union[str, int]) -> dict[str, Any]:
        return self.call("get_video_play_url", method="GET", params={"aweme_id": str(aweme_id).strip()})

    def get_video_comments(self, aweme_id: Union[str, int], cursor: int = 0, count: int = 20) -> dict[str, Any]:
        return self.call(
            "get_video_comments",
            method="GET",
            params={"aweme_id": str(aweme_id).strip(), "cursor": cursor, "count": count},
        )

    def download_video_no_watermark(
        self,
        aweme_id: Union[str, int],
        output_path: Union[str, pathlib.Path, None] = None,
        prefix: str = "",
    ) -> dict[str, Any]:
        clean_id = extract_aweme_id(str(aweme_id)) or str(aweme_id).strip()
        if not clean_id:
            raise ValueError("Thiếu aweme_id để tải video không logo.")
        info = self.get_video_play_url(clean_id)
        play_url = extract_no_watermark_url(info)
        if not play_url:
            raise RuntimeError(f"Không trích xuất được no_watermark_url cho aweme_id={clean_id}")

        req = urllib.request.Request(
            play_url,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.tiktok.com/"},
        )
        if output_path:
            out = pathlib.Path(output_path).resolve()
        else:
            safe_pref = re.sub(r"[^A-Za-z0-9_-]", "", prefix)
            fname = f"{safe_pref}_{clean_id}.mp4" if safe_pref else f"tiktok_{clean_id}.mp4"
            out = (RESEARCH_DOWNLOADS_DIR / fname).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(req, timeout=120) as r:
            content = r.read()
        out.write_bytes(content)
        push_log(f"Đã tải video TikTok không logo {clean_id} ({round(len(content)/(1024*1024), 2)} MB)", "info", "tiktok_api")
        return {
            "aweme_id": clean_id,
            "filename": out.name,
            "no_watermark_url": play_url,
            "saved_to": str(out),
            "size_bytes": len(content),
            "size_mb": round(len(content) / (1024 * 1024), 2),
            "quota_remaining": self.last_quota_remaining,
        }

    # --- TikTok Shop Products, Affiliate & Reviews ---
    def get_product_detail(
        self,
        product_id: Union[str, int],
        seller_id: Union[str, int, None] = None,
        aweme_id: Union[str, int, None] = None,
        **extra: Any,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"product_id": str(product_id).strip(), **extra}
        if seller_id:
            body["seller_id"] = str(seller_id).strip()
        if aweme_id:
            body["aweme_id"] = str(aweme_id).strip()
        return self.call("get_product_detail", method="POST", body=body)

    def get_product_skus(
        self,
        product_id: Union[str, int],
        seller_id: Union[str, int, None] = None,
        aweme_id: Union[str, int, None] = None,
    ) -> dict[str, Any]:
        return self.call(
            "get_product_skus",
            method="GET",
            params={"product_id": str(product_id).strip(), "seller_id": seller_id, "aweme_id": aweme_id},
        )

    def get_product_reviews(
        self,
        product_id: Union[str, int],
        seller_id: Union[str, int, None] = None,
        page: int = 1,
        size: int = 20,
        cursor: int | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "product_id": str(product_id).strip(),
            "page": page,
            "cursor": cursor if cursor is not None else max(0, (page - 1) * size),
            "size": size,
            **extra,
        }
        if seller_id:
            body["seller_id"] = str(seller_id).strip()
        return self.call("get_product_reviews", method="POST", body=body)

    def get_product_affiliate_info(
        self,
        product_id: Union[str, int],
        seller_id: Union[str, int, None] = None,
        aweme_id: Union[str, int, None] = None,
    ) -> dict[str, Any]:
        return self.call(
            "get_product_affiliate_info",
            method="GET",
            params={"product_id": str(product_id).strip(), "seller_id": seller_id, "aweme_id": aweme_id},
        )

    def get_product_affiliate_videos(
        self,
        product_id: Union[str, int],
        seller_id: Union[str, int, None] = None,
        keyword: str | None = None,
        count: int = 20,
    ) -> dict[str, Any]:
        return self.call(
            "get_product_affiliate_videos",
            method="GET",
            params={"product_id": str(product_id).strip(), "seller_id": seller_id, "keyword": keyword, "count": count},
        )

    def get_affiliate_share_link(
        self,
        product_id: Union[str, int],
        seller_id: Union[str, int, None] = None,
        aweme_id: Union[str, int, None] = None,
    ) -> dict[str, Any]:
        return self.call(
            "get_affiliate_share_link",
            method="GET",
            params={"product_id": str(product_id).strip(), "seller_id": seller_id, "aweme_id": aweme_id},
        )

    def get_shop_products(
        self,
        seller_id: Union[str, int],
        creator_id: Union[str, int, None] = None,
        keyword: str | None = None,
        count: int = 20,
    ) -> dict[str, Any]:
        return self.call(
            "get_shop_products",
            method="GET",
            params={"seller_id": seller_id, "creator_id": creator_id, "keyword": keyword, "count": count},
        )

    def get_shop_homepage(self, seller_id: Union[str, int], **extra: Any) -> dict[str, Any]:
        return self.call("get_shop_homepage", method="POST", body={"seller_id": str(seller_id), **extra})

    # --- Search ---
    def search_shop_products(self, keyword: str, count: int = 20) -> dict[str, Any]:
        return self.call("search_shop_products", method="GET", params={"keyword": keyword, "count": count})

    def search_affiliate_products(self, keyword: str, count: int = 20, **extra: Any) -> dict[str, Any]:
        return self.call("search_affiliate_products", method="POST", body={"keyword": keyword, "count": count, **extra})

    def search_affiliate_videos(self, keyword: str, count: int = 20) -> dict[str, Any]:
        return self.call("search_affiliate_videos", method="GET", params={"keyword": keyword, "count": count})

    def search_affiliate_creators(self, keyword: str, count: int = 20, **extra: Any) -> dict[str, Any]:
        return self.call("search_affiliate_creators", method="POST", body={"keyword": keyword, "count": count, **extra})

    def search_videos(self, keyword: str, count: int = 20, offset: int = 0, sort_type: int = 0) -> dict[str, Any]:
        return self.call(
            "search_videos",
            method="GET",
            params={"keyword": keyword, "count": count, "offset": offset, "sort_type": sort_type},
        )

    def search_general(
        self,
        keyword: str,
        count: int = 20,
        offset: int = 0,
        sort_type: int = 0,
        publish_time: int = 0,
    ) -> dict[str, Any]:
        return self.call(
            "search_general",
            method="GET",
            params={
                "keyword": keyword,
                "count": count,
                "offset": offset,
                "sort_type": sort_type,
                "publish_time": publish_time,
            },
        )

    def search_users(self, keyword: str, count: int = 20, cursor: int = 0) -> dict[str, Any]:
        return self.call("search_users", method="GET", params={"keyword": keyword, "count": count, "cursor": cursor})

    def search_live(self, keyword: str, count: int = 20, offset: int = 0) -> dict[str, Any]:
        return self.call("search_live", method="GET", params={"keyword": keyword, "count": count, "offset": offset})

    # --- Live & DEX ---
    def resolve_live_room(self, target: str) -> dict[str, Any]:
        return self.call("resolve_live_room", method="GET", params={"target": target})

    def get_live_room_info(self, target: str) -> dict[str, Any]:
        return self.call("get_live_room_info", method="GET", params={"target": target})

    def search_dex_catalog(self, q: str, limit: int = 30) -> dict[str, Any]:
        return self.call("search_dex_catalog", method="GET", params={"q": q, "limit": limit})


# Singletons
KALO = KaloDataClient()
CHOCODE = ChoCodeTikTokClient()


# ---------------- Dual-Platform Helpers & Status ----------------
def get_kalodata_status() -> dict[str, Any]:
    tok, src = resolve_kalodata_token()
    st = load_settings()
    return {
        "configured": bool(tok),
        "token_preview": _mask_secret(tok, 6, 6) if tok else "",
        "token_length": len(tok),
        "source": src,
        "trial_mode": bool(st.get("kalodata_trial_mode", True)),
        "last_task_id": load_last_kalodata_task_id(),
        "home_token_file": str(KALODATA_TOKEN_FILE),
    }


def get_chocode_status(check_health: bool = False) -> dict[str, Any]:
    key, src = resolve_chocode_api_key()
    out: dict[str, Any] = {
        "configured": bool(key),
        "key_preview": _mask_secret(key, 10, 6) if key else "",
        "key_length": len(key),
        "source": src,
        "endpoints_count": count_chocode_endpoints(),
        "quota_remaining": CHOCODE.last_quota_remaining,
        "home_key_file": str(CHOCODE_KEY_FILE),
    }
    if check_health and key:
        try:
            out["health"] = CHOCODE.health()
            out["quota_remaining"] = CHOCODE.last_quota_remaining
            out["health_ok"] = True
        except Exception as exc:
            out["health_ok"] = False
            out["health_error"] = str(exc)
    return out


def get_tiktok_api_summary() -> dict[str, Any]:
    ktok, _ = resolve_kalodata_token()
    ckey, _ = resolve_chocode_api_key()
    st = load_settings()
    return {
        "kalodata_configured": bool(ktok),
        "chocode_configured": bool(ckey),
        "chocode_endpoints": count_chocode_endpoints(),
        "chocode_quota_remaining": CHOCODE.last_quota_remaining,
        "web_vault_configured": bool(str(st.get("web_vault_capture_url") or "").strip()),
        "web_vault_capture_url": str(st.get("web_vault_capture_url") or "").strip(),
    }


def get_web_vault_capture_url(custom_url: str | None = None) -> str:
    if custom_url and custom_url.strip():
        return custom_url.strip()
    st = load_settings()
    u = str(st.get("web_vault_capture_url") or "").strip()
    if u:
        return u
    tg_cfg_file = DATA_DIR / "telegram_bridge.json"
    if tg_cfg_file.is_file():
        try:
            tg = json.loads(tg_cfg_file.read_text(encoding="utf-8"))
            u = str(tg.get("web_vault_capture_url") or "").strip()
            if u:
                return u
        except Exception:
            pass
    return ""


def save_web_vault_capture_url(url: str) -> str:
    clean = (url or "").strip()
    save_settings({"web_vault_capture_url": clean})
    tg_cfg_file = DATA_DIR / "telegram_bridge.json"
    if tg_cfg_file.is_file():
        try:
            tg = json.loads(tg_cfg_file.read_text(encoding="utf-8"))
            if isinstance(tg, dict):
                tg["web_vault_capture_url"] = clean
                tg_cfg_file.write_text(json.dumps(tg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    push_log(f"Đã cập nhật Web Vault Capture URL: {clean}", "info", "tiktok_api")
    return clean


def push_to_web_vault(
    text_or_pid: str,
    capture_url: str | None = None,
    source: str = "🤖 Muse Studio",
    timeout: int = 25,
) -> dict[str, Any]:
    """
    Push a Product ID, TikTok Shop URL, or TikTok Video URL to the user's personal
    TikTok Research Team Web Vault capture endpoint (e.g. https://tt.leviettung01.workers.dev/c/<key>).
    """
    url = get_web_vault_capture_url(capture_url)
    if not url:
        return {"ok": False, "skipped": True, "error": "Chưa cấu hình web_vault_capture_url."}
    clean_text = str(text_or_pid or "").strip()
    if not clean_text:
        return {"ok": False, "error": "Thiếu Product ID hoặc URL để đẩy lên kho web."}

    payload = json.dumps({"text": clean_text, "source": source}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "MuseAgentStudio/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
            return {
                "ok": 200 <= resp.status < 300,
                "status_code": resp.status,
                "message": body[:500],
                "capture_url": url,
            }
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace").strip()
        return {
            "ok": False,
            "status_code": e.code,
            "error": err_body[:400] or f"HTTP {e.code}",
            "capture_url": url,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "capture_url": url}


def crawl_to_both_warehouses(
    product_id_or_url: str,
    crawl_method: str = "auto",
    capture_url: str | None = None,
    crawl_local: bool = True,
    sync_web: bool = True,
    force_refresh: bool = False,
    source_label: str = "🤖 Muse Studio",
) -> dict[str, Any]:
    """Crawl product into local Muse Studio warehouse AND push to Web Vault capture URL."""
    from .product_crawler import crawl_product, extract_product_id

    raw = str(product_id_or_url or "").strip()
    pid = extract_product_id(raw) or raw
    out: dict[str, Any] = {
        "input": raw,
        "product_id": pid,
        "local_ok": False,
        "local_product": None,
        "local_error": "",
        "web_ok": False,
        "web_message": "",
        "web_error": "",
    }
    if crawl_local:
        try:
            prod = crawl_product(raw, method=crawl_method, force_refresh=force_refresh)
            if prod.get("status") == "NEED_USER_VERIFY":
                out["local_ok"] = False
                out["local_error"] = prod.get("message") or "NEED_USER_VERIFY"
            else:
                out["local_ok"] = True
                out["local_product"] = {
                    "product_id": prod.get("product_id", pid),
                    "title": prod.get("title", ""),
                    "price": prod.get("price", ""),
                    "shop_name": prod.get("shop_name", ""),
                    "images_count": len(prod.get("images") or []),
                    "source": prod.get("source", ""),
                    "cached": bool(prod.get("cached", False)),
                }
                pid = str(prod.get("product_id") or pid)
                out["product_id"] = pid
        except Exception as exc:
            out["local_error"] = str(exc)

    if sync_web:
        web_res = push_to_web_vault(pid or raw, capture_url=capture_url, source=source_label)
        out["web_ok"] = bool(web_res.get("ok"))
        out["web_message"] = str(web_res.get("message") or "")
        out["web_error"] = str(web_res.get("error") or "")
    return out


def _extract_aweme_list(resp: Any) -> list[dict[str, Any]]:
    if not isinstance(resp, dict):
        return []
    for key in ("aweme_list", "videos", "items"):
        val = resp.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    data = resp.get("data")
    if isinstance(data, dict):
        for key in ("aweme_list", "videos", "items"):
            val = data.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    elif isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def scan_creator_top_videos_and_crawl(
    username: str,
    limit: int = 20,
    days: int | None = 7,
    sort_by: str = "views",
    crawl_local: bool = True,
    sync_web: bool = True,
    capture_url: str | None = None,
    sync_videos_to_web: bool = False,
    source_label: str = "🤖 Muse Creator Scan",
) -> dict[str, Any]:
    """
    Scan a TikTok Creator's recent videos via ChoCode, optionally filter by last N days,
    sort by highest views (or newest), extract attached TikTok Shop product links & IDs,
    and crawl every discovered product into BOTH local Muse Studio warehouse and Web Vault.
    """
    handle = str(username or "").strip().lstrip("@")
    if not handle:
        raise ValueError("Cần truyền @username của kênh TikTok.")
    limit = max(1, min(50, int(limit or 20)))
    now_ts = int(time.time())
    cutoff_ts = (now_ts - int(days) * 86400) if (days is not None and int(days) > 0) else 0

    # Fetch creator videos (request slightly more if filtering by days/views)
    fetch_limit = min(50, max(limit, 30 if cutoff_ts else limit))
    raw_resp = CHOCODE.get_creator_videos(handle, limit=fetch_limit, since=cutoff_ts or None)
    raw_vids = _extract_aweme_list(raw_resp)

    # If first page returned fewer than requested limit and we have sec_user_id + cursor, fetch 1 more page
    if len(raw_vids) < limit and raw_vids:
        author0 = raw_vids[0].get("author") if isinstance(raw_vids[0].get("author"), dict) else {}
        sec_uid = author0.get("sec_uid") or author0.get("sec_user_id")
        uid = author0.get("uid") or raw_vids[0].get("author_user_id")
        # Determine oldest create_time (ms) as cursor if endpoint supports max_cursor
        min_ct = min((int(v.get("create_time") or 0) for v in raw_vids if v.get("create_time")), default=0)
        need_more = (not cutoff_ts) or (min_ct >= cutoff_ts)
        if sec_uid and need_more:
            try:
                more = CHOCODE.get_user_posts(
                    user_id=str(uid) if uid else None,
                    sec_user_id=str(sec_uid),
                    count=min(35, limit + 15),
                    max_cursor=(min_ct * 1000) if min_ct > 0 else 0,
                )
                more_vids = _extract_aweme_list(more)
                seen_ids = {str(v.get("aweme_id") or v.get("id") or "") for v in raw_vids}
                for mv in more_vids:
                    aid = str(mv.get("aweme_id") or mv.get("id") or "")
                    if aid and aid not in seen_ids:
                        seen_ids.add(aid)
                        raw_vids.append(mv)
            except Exception:
                pass

    normalized: list[dict[str, Any]] = []
    for v in raw_vids:
        aid = str(v.get("aweme_id") or v.get("id") or "").strip()
        if not aid:
            continue
        ct = int(v.get("create_time") or 0)
        stats = v.get("statistics") or v.get("stats") or {}
        plays = int(stats.get("play_count") or v.get("play_count") or 0)
        likes = int(stats.get("digg_count") or v.get("digg_count") or 0)
        comments = int(stats.get("comment_count") or v.get("comment_count") or 0)
        shares = int(stats.get("share_count") or v.get("share_count") or 0)
        prods = extract_shop_anchors(v)
        author = v.get("author") if isinstance(v.get("author"), dict) else {}
        uname = str(author.get("unique_id") or handle).lstrip("@")
        created_vn = time.strftime("%d/%m/%Y %H:%M", time.localtime(ct)) if ct > 0 else ""
        normalized.append(
            {
                "aweme_id": aid,
                "video_url": f"https://www.tiktok.com/@{uname}/video/{aid}",
                "desc": str(v.get("desc") or "").strip(),
                "create_time": ct,
                "created_vn": created_vn,
                "play_count": plays,
                "digg_count": likes,
                "comment_count": comments,
                "share_count": shares,
                "no_watermark_url": extract_no_watermark_url(v),
                "products": prods,
            }
        )

    # Filter by timeframe (days)
    fallback_all_time = False
    filtered = [v for v in normalized if (not cutoff_ts or (v["create_time"] and v["create_time"] >= cutoff_ts))]
    if cutoff_ts and not filtered and normalized:
        filtered = list(normalized)
        fallback_all_time = True

    # Sort by views (default) or newest
    if sort_by == "newest":
        filtered.sort(key=lambda x: (x["create_time"], x["play_count"]), reverse=True)
    else:
        filtered.sort(key=lambda x: (x["play_count"], x["create_time"]), reverse=True)

    selected = filtered[:limit]

    # Aggregate unique attached products
    prod_map: dict[str, dict[str, Any]] = {}
    for v in selected:
        for p in v["products"]:
            pid = str(p["product_id"])
            if pid not in prod_map:
                prod_map[pid] = {
                    "product_id": pid,
                    "seller_id": p.get("seller_id"),
                    "title": p.get("title") or "",
                    "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}",
                    "web_url": p.get("web_url") or f"https://www.tiktok.com/view/product/{pid}",
                    "video_count": 0,
                    "total_views": 0,
                    "top_video_views": 0,
                    "top_video_url": "",
                    "top_aweme_id": "",
                }
            entry = prod_map[pid]
            entry["video_count"] += 1
            entry["total_views"] += v["play_count"]
            if v["play_count"] >= entry["top_video_views"]:
                entry["top_video_views"] = v["play_count"]
                entry["top_video_url"] = v["video_url"]
                entry["top_aweme_id"] = v["aweme_id"]

    unique_products = sorted(prod_map.values(), key=lambda x: (x["total_views"], x["video_count"]), reverse=True)

    crawl_results: list[dict[str, Any]] = []
    if (crawl_local or sync_web) and unique_products:
        push_log(
            f"Quét @{handle}: {len(selected)} video · {len(unique_products)} SP gắn giỏ — đang crawl về kho...",
            "info",
            "tiktok_api",
        )
        for up in unique_products:
            pid = up["product_id"]
            cr = crawl_to_both_warehouses(
                pid,
                crawl_method="auto",
                capture_url=capture_url,
                crawl_local=crawl_local,
                sync_web=sync_web,
                source_label=source_label,
            )
            if cr.get("local_product") and cr["local_product"].get("title"):
                up["title"] = cr["local_product"]["title"]
                up["price"] = cr["local_product"].get("price", "")
                up["shop_name"] = cr["local_product"].get("shop_name", "")
                up["images_count"] = cr["local_product"].get("images_count", 0)
            up["local_ok"] = cr["local_ok"]
            up["local_error"] = cr["local_error"]
            up["web_ok"] = cr["web_ok"]
            up["web_message"] = cr["web_message"]
            up["web_error"] = cr["web_error"]
            crawl_results.append(cr)
            # Optionally also push top video right after product so Web Vault auto-binds it
            if sync_web and sync_videos_to_web and up.get("top_video_url"):
                try:
                    push_to_web_vault(up["top_video_url"], capture_url=capture_url, source=source_label)
                except Exception:
                    pass

    return {
        "ok": True,
        "username": handle,
        "days": days,
        "fallback_all_time": fallback_all_time,
        "sort_by": sort_by,
        "limit": limit,
        "scanned_raw_count": len(normalized),
        "returned_videos_count": len(selected),
        "videos": selected,
        "unique_products_count": len(unique_products),
        "product_ids": [p["product_id"] for p in unique_products],
        "unique_products": unique_products,
        "crawl_results": crawl_results,
        "web_vault_url": get_web_vault_capture_url(capture_url),
        "quota_remaining": CHOCODE.last_quota_remaining,
    }


def list_research_downloads() -> list[dict[str, Any]]:
    RESEARCH_DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for p in RESEARCH_DOWNLOADS_DIR.glob("*.mp4"):
        if not p.is_file():
            continue
        st = p.stat()
        items.append(
            {
                "filename": p.name,
                "path": str(p.resolve()),
                "size_bytes": st.st_size,
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "mtime": int(st.st_mtime),
            }
        )
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def delete_research_download(filename: str) -> bool:
    safe_name = pathlib.Path(filename).name
    target = (RESEARCH_DOWNLOADS_DIR / safe_name).resolve()
    if target.parent != RESEARCH_DOWNLOADS_DIR.resolve() or not target.is_file():
        return False
    target.unlink(missing_ok=True)
    return True


def enrich_product_with_chocode(
    product_id: Union[str, int],
    seller_id: Union[str, int, None] = None,
    keyword: str | None = None,
    include_detail: bool = False,
    include_reviews: bool = False,
    video_count: int = 10,
    download_videos: bool = False,
    download_dir: Union[str, pathlib.Path, None] = None,
    max_downloads: int = 3,
) -> dict[str, Any]:
    """
    Dual-platform step 2: Given a product_id (from KaloData or user), fetch
    real-time affiliate commission, SKUs, optional PDP/reviews, and top KOL
    affiliate videos via ChoCode — optionally downloading no-watermark MP4s.
    """
    pid = str(product_id).strip()
    aff_info = CHOCODE.get_product_affiliate_info(product_id=pid, seller_id=seller_id)
    skus = CHOCODE.get_product_skus(product_id=pid, seller_id=seller_id)
    aff_videos = CHOCODE.get_product_affiliate_videos(
        product_id=pid,
        seller_id=seller_id,
        keyword=keyword,
        count=video_count,
    )
    detail = CHOCODE.get_product_detail(product_id=pid, seller_id=seller_id) if include_detail else None
    reviews = CHOCODE.get_product_reviews(product_id=pid, seller_id=seller_id, size=20) if include_reviews else None

    downloaded: list[dict[str, Any]] = []
    if download_videos or download_dir:
        out_folder = pathlib.Path(download_dir).resolve() if download_dir else RESEARCH_DOWNLOADS_DIR.resolve()
        out_folder.mkdir(parents=True, exist_ok=True)
        vid_list = (
            aff_videos.get("videos")
            or aff_videos.get("aweme_list")
            or (aff_videos.get("data") if isinstance(aff_videos.get("data"), list) else None)
            or []
        )
        if isinstance(vid_list, list):
            for v in vid_list[: max(1, min(10, int(max_downloads)))]:
                if not isinstance(v, dict):
                    continue
                aid = v.get("aweme_id") or v.get("id")
                if aid:
                    try:
                        dl = CHOCODE.download_video_no_watermark(aid, out_folder / f"{pid}_{aid}.mp4")
                        downloaded.append(dl)
                    except Exception as exc:
                        downloaded.append({"aweme_id": str(aid), "error": str(exc)})

    out: dict[str, Any] = {
        "product_id": pid,
        "affiliate_info": aff_info,
        "skus": skus,
        "affiliate_videos": aff_videos,
        "downloaded_videos": downloaded,
        "chocode_quota_remaining": CHOCODE.last_quota_remaining,
    }
    if detail is not None:
        out["detail"] = detail
    if reviews is not None:
        out["reviews"] = reviews
    return out
