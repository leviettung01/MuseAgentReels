"""
Affiliate & Traffic Link Engine (Phase 2 — RFC v3).
- Generates tracked short links (/r/{slug}) with per-Page / per-Post / per-Hook sub_id & UTM.
- Supports optional custom bridge domain (e.g. Cloudflare Worker proxy).
- Records clicks (referrer + coarse UA kind), computes CTR/RPM with CSV conversion import.
- Concurrent Link Health Checker detects 404/5xx/out-of-stock links before wasting viral traffic.
"""

from __future__ import annotations

import concurrent.futures
import csv
import hashlib
import io
import json
import re
import secrets
import time
import urllib.parse
import uuid
from typing import Any

import requests

from .config import HOST, PORT, load_settings, push_log
from .muse_tunnel import MUSE_TUNNEL
from .store import STORE

_OOS_PATTERNS = re.compile(
    r"(het hang|hết hàng|san pham khong ton tai|sản phẩm không tồn tại|sold out|out of stock|product not found|khong tim thay san pham|không tìm thấy sản phẩm)",
    re.I,
)


def _slugify(raw: str, max_len: int = 24) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", STORE._norm_page_name(raw or "")).strip("-")
    return s[:max_len] or "p"


def detect_platform(url: str) -> str:
    u = str(url or "").lower()
    if "shopee." in u or "shp.ee" in u or "shope.ee" in u:
        return "shopee"
    if "tiktok.com" in u or "vt.tiktok" in u:
        return "tiktok_shop"
    if "lazada." in u:
        return "lazada"
    if "accesstrade" in u or "go.isclix" in u:
        return "accesstrade"
    if u.startswith(("http://", "https://")):
        return "web"
    return "other"


def build_tagged_target_url(
    target_url: str,
    platform: str = "",
    sub_id: str = "",
    page_slug: str = "",
    content_type: str = "reel",
    slug: str = "",
) -> str:
    raw = str(target_url or "").strip()
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    try:
        pu = urllib.parse.urlparse(raw)
        qs = urllib.parse.parse_qsl(pu.query, keep_blank_values=True)
        existing_keys = {k.lower() for k, _ in qs}
        plat = platform or detect_platform(raw)
        eff_sub = re.sub(r"[^a-zA-Z0-9_\-]+", "_", sub_id or f"{page_slug or 'fb'}_{slug}")[:64]
        additions: list[tuple[str, str]] = []
        if "utm_source" not in existing_keys:
            additions.append(("utm_source", "facebook"))
        if "utm_medium" not in existing_keys:
            additions.append(("utm_medium", content_type or "reel"))
        if page_slug and "utm_campaign" not in existing_keys:
            additions.append(("utm_campaign", page_slug))
        if eff_sub and "utm_content" not in existing_keys:
            additions.append(("utm_content", eff_sub))
        if plat == "shopee" and eff_sub and "sub_id" not in existing_keys:
            additions.append(("sub_id", eff_sub))
        elif plat == "lazada" and eff_sub and "sub_id1" not in existing_keys:
            additions.append(("sub_id1", eff_sub))
        elif plat == "accesstrade" and eff_sub and "aff_sid" not in existing_keys:
            additions.append(("aff_sid", eff_sub))
        new_q = urllib.parse.urlencode(qs + additions)
        return urllib.parse.urlunparse((pu.scheme, pu.netloc, pu.path, pu.params, new_q, pu.fragment))
    except Exception:
        return raw


def public_short_url(link: dict[str, Any]) -> str:
    slug = str(link.get("slug") or "").strip()
    if not slug:
        return str(link.get("target_url") or "")
    dom = str(link.get("custom_domain") or "").strip().rstrip("/")
    if not dom:
        dom = str(load_settings().get("link_custom_domain") or "").strip().rstrip("/")
    if dom:
        if not dom.startswith(("http://", "https://")):
            dom = "https://" + dom
        return f"{dom}/r/{slug}"
    pub = MUSE_TUNNEL.get_public_base()
    if pub:
        return f"{pub.rstrip('/')}/r/{slug}"
    return f"http://{HOST}:{PORT}/r/{slug}"


def _enrich_link(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["clicks"] = int(d.get("clicks") or 0)
    d["orders"] = int(d.get("orders") or 0)
    d["revenue"] = float(d.get("revenue") or 0.0)
    d["short_url"] = public_short_url(d)
    d["cvr_pct"] = round((d["orders"] / d["clicks"]) * 100.0, 2) if d["clicks"] > 0 else 0.0
    d["created_str"] = time.strftime("%d/%m %H:%M", time.localtime(int(d.get("created_at") or 0))) if d.get("created_at") else ""
    d["last_checked_str"] = time.strftime("%d/%m %H:%M", time.localtime(int(d.get("last_checked_at") or 0))) if d.get("last_checked_at") else ""
    return d


def create_link(
    target_url: str,
    title: str = "",
    page_id: str = "",
    post_queue_id: str = "",
    hook_id: str = "",
    platform: str = "",
    slug: str = "",
    sub_id: str = "",
    custom_domain: str = "",
    content_type: str = "reel",
    notes: str = "",
) -> dict[str, Any]:
    raw_url = str(target_url or "").strip()
    if not raw_url:
        raise ValueError("Cần nhập link đích (target_url).")
    if not raw_url.startswith(("http://", "https://")):
        raw_url = "https://" + raw_url
    plat = str(platform or "").strip().lower() or detect_platform(raw_url)
    page = STORE.get_fb_page(page_id) if page_id else None
    page_slug = _slugify(page["page_name"]) if page else "gen"
    clean_slug = re.sub(r"[^a-zA-Z0-9_\-]+", "", str(slug or "").strip()).lower()[:32]
    if not clean_slug:
        clean_slug = f"{page_slug[:6]}-{secrets.token_hex(3)}"
    eff_sub = re.sub(r"[^a-zA-Z0-9_\-]+", "_", str(sub_id or f"{page_slug}_{clean_slug}").strip())[:64]
    lid = f"lnk_{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    dom = str(custom_domain or "").strip().rstrip("/")
    with STORE._lock:
        ex = STORE._conn.execute("SELECT id FROM tracking_links WHERE slug=?", (clean_slug,)).fetchone()
        if ex:
            clean_slug = f"{clean_slug[:24]}-{secrets.token_hex(2)}"
        STORE._conn.execute(
            """
            INSERT INTO tracking_links (
                id, slug, target_url, platform, page_id, post_queue_id, hook_id,
                sub_id, custom_domain, title, clicks, orders, revenue,
                health_status, http_status, last_checked_at, notes, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,0,0,0.0,'unknown',0,0,?,?,?)
            """,
            (
                lid, clean_slug, raw_url, plat, page["id"] if page else str(page_id or ""),
                str(post_queue_id or ""), str(hook_id or ""), eff_sub, dom,
                str(title or "").strip()[:160] or urllib.parse.urlparse(raw_url).netloc,
                str(notes or "").strip()[:300], now, now,
            ),
        )
        STORE._conn.commit()
        row = STORE._conn.execute("SELECT * FROM tracking_links WHERE id=?", (lid,)).fetchone()
    res = _enrich_link(row)
    res["tagged_url"] = build_tagged_target_url(raw_url, plat, eff_sub, page_slug, content_type, clean_slug)
    push_log(f"Đã tạo tracking link {res['short_url']} (sub_id={eff_sub})", "info", "links")
    return res


_SHOPEE_STRIP_PARAMS = {
    "mmp_pid", "uls_trackid", "af_siteid", "af_sub1", "af_sub2", "af_sub3", "af_sub4", "af_sub5",
    "af_click_lookback", "af_viewthrough_lookback", "af_dp", "af_force_deeplink", "af_reengagement_window",
    "pid", "c", "smtt", "sp_atk", "xptdk", "fbclid", "gclid", "affiliate_id", "sub_id", "sub_id1",
    "sub_id2", "sub_id3", "sub_id4", "sub_id5", "deep_and_deferred", "is_from_login", "extraparams",
    "exp_group", "gads_t_sig", "gads_t_v", "publish_id", "share_channel_code",
}
_SHOPEE_SHORT_HOSTS = {"s.shopee.vn", "shp.ee", "vn.shp.ee", "shope.ee"}
_SHOPEE_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)


def is_shopee_url(raw: str) -> bool:
    s = str(raw or "").strip().lower()
    if not s:
        return False
    if re.match(r"^shopee_\d+_\d+$", s):
        return True
    return any(h in s for h in ("shopee.vn", "s.shopee.vn", "shp.ee", "shope.ee", "shopee.com"))


def extract_shopee_ids(url: str) -> tuple[str, str]:
    """Return (shop_id, item_id) from any Shopee product URL (or shopee_<shop>_<item>)."""
    s = str(url or "").strip()
    if not s:
        return "", ""
    m_id = re.match(r"^shopee_(\d{4,15})_(\d{6,18})$", s, re.I)
    if m_id:
        return m_id.group(1), m_id.group(2)
    try:
        dec = urllib.parse.unquote(s)
    except Exception:
        dec = s
    for text in (s, dec):
        m = re.search(r"-i\.(\d{4,15})\.(\d{6,18})(?:[/?#&]|$)", text)
        if m:
            return m.group(1), m.group(2)
        m2 = re.search(r"/(?:universal-link/)?(?:product|item)/(\d{4,15})/(\d{6,18})(?:[/?#&]|$)", text, re.I)
        if m2:
            return m2.group(1), m2.group(2)
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
            sid = (qs.get("shopid") or qs.get("shop_id") or [""])[0]
            iid = (qs.get("itemid") or qs.get("item_id") or [""])[0]
            if re.fullmatch(r"\d{4,15}", sid) and re.fullmatch(r"\d{6,18}", iid):
                return sid, iid
        except Exception:
            pass
    return "", ""


def _strip_shopee_tracking(url: str) -> str:
    try:
        pu = urllib.parse.urlparse(url)
        # Unwrap an_redir origin_link first
        if "an_redir" in pu.path.lower():
            qs = urllib.parse.parse_qs(pu.query)
            orig = (qs.get("origin_link") or [""])[0]
            if orig:
                return _strip_shopee_tracking(urllib.parse.unquote(orig))
        path = re.sub(r"^/universal-link/", "/", pu.path, flags=re.I)
        kept = []
        for k, v in urllib.parse.parse_qsl(pu.query, keep_blank_values=False):
            kl = k.lower()
            if kl in _SHOPEE_STRIP_PARAMS or kl.startswith(("utm_", "af_", "gads_")):
                continue
            kept.append((k, v))
        return urllib.parse.urlunparse((pu.scheme or "https", pu.netloc, path, "", urllib.parse.urlencode(kept), ""))
    except Exception:
        return url


def resolve_shopee_clean_url(raw_url: str, max_hops: int = 6) -> dict[str, Any]:
    """Resolve short Shopee/affiliate links via redirect headers and strip opponent tracking params.
    Never bypasses CAPTCHA/anti-bot gates; reads Location headers only for shortlink hops.
    """
    raw = str(raw_url or "").strip()
    if not raw:
        raise ValueError("Link Shopee không được để trống.")
    m_code = re.match(r"^shopee_(\d{4,15})_(\d{6,18})$", raw, re.I)
    if m_code:
        sid, iid = m_code.group(1), m_code.group(2)
        return {"original_url": raw, "clean_url": f"https://shopee.vn/product/{sid}/{iid}", "shop_id": sid, "item_id": iid, "hops": 0}

    url_m = re.search(r"https?://[^\s]+", raw)
    cur = (url_m.group(0) if url_m else ("https://" + raw if not raw.startswith("http") else raw)).rstrip(".,;)>]}")
    cur = _strip_shopee_tracking(cur)
    sid, iid = extract_shopee_ids(cur)
    hops = 0

    if not (sid and iid):
        for _ in range(max_hops):
            pu = urllib.parse.urlparse(cur)
            host = (pu.hostname or "").lower()
            if host not in _SHOPEE_SHORT_HOSTS and "an_redir" not in pu.path.lower() and "/universal-link" not in pu.path.lower():
                break
            try:
                r = requests.get(
                    cur,
                    allow_redirects=False,
                    timeout=8,
                    headers={"User-Agent": _SHOPEE_UA, "Accept-Language": "vi-VN,vi;q=0.9"},
                )
            except Exception as exc:
                return {"original_url": raw, "clean_url": _strip_shopee_tracking(cur), "shop_id": "", "item_id": "", "hops": hops, "warning": f"Không mở được link rút gọn: {exc}"}
            hops += 1
            loc = r.headers.get("Location") or r.headers.get("location") or ""
            if loc:
                nxt = urllib.parse.urljoin(cur, loc.strip())
                sid, iid = extract_shopee_ids(nxt)
                if sid and iid:
                    return {"original_url": raw, "clean_url": f"https://shopee.vn/product/{sid}/{iid}", "shop_id": sid, "item_id": iid, "hops": hops}
                cur = _strip_shopee_tracking(nxt)
                sid, iid = extract_shopee_ids(cur)
                if sid and iid:
                    return {"original_url": raw, "clean_url": f"https://shopee.vn/product/{sid}/{iid}", "shop_id": sid, "item_id": iid, "hops": hops}
                continue
            # Rare HTML redirect without Location header (do not follow if captcha)
            if r.status_code == 200 and r.text:
                low = r.text[:4000].lower()
                if "captcha" in low or "verify/traffic" in low:
                    return {"original_url": raw, "clean_url": _strip_shopee_tracking(cur), "shop_id": "", "item_id": "", "hops": hops, "warning": "Shopee yêu cầu xác minh CAPTCHA khi giải link ngắn — hãy mở link trên trình duyệt và dán link shopee.vn đầy đủ."}
                m_href = re.search(r"https?://(?:www\.)?shopee\.vn/[^\"'\s<>]+", r.text[:8000])
                if m_href:
                    cand = _strip_shopee_tracking(m_href.group(0))
                    sid, iid = extract_shopee_ids(cand)
                    if sid and iid:
                        return {"original_url": raw, "clean_url": f"https://shopee.vn/product/{sid}/{iid}", "shop_id": sid, "item_id": iid, "hops": hops}
                    cur = cand
            break

    clean_url = f"https://shopee.vn/product/{sid}/{iid}" if (sid and iid) else _strip_shopee_tracking(cur)
    return {"original_url": raw, "clean_url": clean_url, "shop_id": sid, "item_id": iid, "hops": hops}


def build_shopee_openapi_auth_header(app_id: str, app_secret: str, payload_str: str, timestamp: int | None = None) -> str:
    """Official Shopee Affiliate Open API SHA256 Authorization header."""
    ts = int(timestamp if timestamp is not None else time.time())
    factor = f"{app_id}{ts}{payload_str}{app_secret}"
    sig = hashlib.sha256(factor.encode("utf-8")).hexdigest()
    return f"SHA256 Credential={app_id}, Timestamp={ts}, Signature={sig}"


def convert_shopee_affiliate_link(
    raw_url: str,
    mode: str = "auto",
    sub_id: str = "",
    page_id: str = "",
    wrap_short: bool = False,
    title: str = "",
    affiliate_id: str = "",
    app_id: str = "",
    app_secret: str = "",
) -> dict[str, Any]:
    """Convert ANY Shopee link (including another affiliate's s.shopee.vn/shp.ee link) into YOUR Shopee Affiliate link.
    Supports:
      - 'openapi': Official Shopee Affiliate Open API GraphQL `generateShortLink` (returns s.shopee.vn/shope.ee short link).
      - 'an_redir': Official Shopee VN Universal Affiliate Link `https://s.shopee.vn/an_redir?origin_link=...&affiliate_id=...&sub_id=...` (0 API calls, free).
    """
    resolved = resolve_shopee_clean_url(raw_url)
    clean_url = resolved["clean_url"]
    sid = resolved.get("shop_id") or ""
    iid = resolved.get("item_id") or ""
    if not clean_url.startswith(("http://", "https://")) or "shopee" not in clean_url.lower():
        raise ValueError(f"Không nhận diện được link Shopee hợp lệ từ: {raw_url[:80]}")

    st = load_settings()
    aff_id = str(affiliate_id or st.get("shopee_affiliate_id") or "").strip()
    aid = str(app_id or st.get("shopee_app_id") or "").strip()
    asec = str(app_secret or st.get("shopee_app_secret") or "").strip()

    page = STORE.get_fb_page(page_id) if page_id else None
    page_slug = _slugify(page["page_name"]) if page else ""
    eff_sub = re.sub(r"[^a-zA-Z0-9_\-]+", "-", str(sub_id or page_slug or "").strip()).strip("-")[:64]

    want = str(mode or "auto").strip().lower()
    if want == "auto":
        want = "openapi" if (aid and asec) else "an_redir"

    affiliate_url = ""
    used_mode = want
    if want == "openapi":
        if not (aid and asec):
            raise ValueError("Chưa nhập Shopee Open API App ID / Secret (vào Cài đặt hoặc chọn chế độ an_redir chỉ cần Affiliate ID).")
        sub_parts = [p[:32] for p in eff_sub.split("-") if p][:5] if eff_sub else []
        sub_arg = f", subIds: {json.dumps(sub_parts)}" if sub_parts else ""
        query = f'mutation {{ generateShortLink(input: {{ originUrl: {json.dumps(clean_url)}{sub_arg} }}) {{ shortLink }} }}'
        payload_str = json.dumps({"query": query}, separators=(",", ":"), ensure_ascii=False)
        auth_hdr = build_shopee_openapi_auth_header(aid, asec, payload_str)
        r = requests.post(
            "https://open-api.affiliate.shopee.vn/graphql",
            data=payload_str.encode("utf-8"),
            headers={"Authorization": auth_hdr, "Content-Type": "application/json"},
            timeout=12,
        )
        if r.status_code != 200:
            raise RuntimeError(f"Shopee Open API trả HTTP {r.status_code}: {r.text[:180]}")
        j = r.json()
        if j.get("errors"):
            raise RuntimeError(f"Shopee Open API lỗi: {j['errors'][0].get('message') or j['errors']}")
        short_link = str(((j.get("data") or {}).get("generateShortLink") or {}).get("shortLink") or "").strip()
        if not short_link:
            raise RuntimeError("Shopee Open API không trả về shortLink.")
        affiliate_url = short_link
    elif want == "an_redir":
        if not aff_id:
            raise ValueError(
                "Chưa nhập Shopee Affiliate ID. Hãy vào Shopee Affiliate Portal → Liên kết tùy chỉnh (Custom Link) lấy mã affiliate_id rồi dán vào ô cài đặt."
            )
        q_parts = [
            f"origin_link={urllib.parse.quote(clean_url, safe='')}",
            f"affiliate_id={urllib.parse.quote(aff_id, safe='')}",
        ]
        if eff_sub:
            q_parts.append(f"sub_id={urllib.parse.quote(eff_sub, safe='')}")
        affiliate_url = "https://s.shopee.vn/an_redir?" + "&".join(q_parts)
    else:
        raise ValueError(f"Chế độ đổi link không hợp lệ: {mode}")

    wrapped: dict[str, Any] | None = None
    if wrap_short:
        wrapped = create_link(
            target_url=affiliate_url,
            title=title or (f"Shopee {iid}" if iid else "Shopee Affiliate"),
            page_id=page_id,
            platform="shopee",
            sub_id=eff_sub,
            notes=f"Converted from {raw_url[:140]}",
        )

    return {
        "ok": True,
        "original_url": raw_url,
        "clean_url": clean_url,
        "shop_id": sid,
        "item_id": iid,
        "product_id": f"shopee_{sid}_{iid}" if (sid and iid) else "",
        "mode": used_mode,
        "sub_id": eff_sub,
        "affiliate_url": affiliate_url,
        "short_url": wrapped["short_url"] if wrapped else affiliate_url,
        "tracking_link_id": wrapped["id"] if wrapped else "",
        "warning": resolved.get("warning", ""),
    }


def convert_shopee_links_batch(
    urls: list[str],
    mode: str = "auto",
    sub_id: str = "",
    page_id: str = "",
    wrap_short: bool = False,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    ok_cnt = 0
    for u in urls or []:
        s = str(u or "").strip()
        if not s:
            continue
        try:
            r = convert_shopee_affiliate_link(s, mode=mode, sub_id=sub_id, page_id=page_id, wrap_short=wrap_short)
            results.append(r)
            ok_cnt += 1
        except Exception as exc:
            results.append({"ok": False, "original_url": s, "error": str(exc)})
    return {"ok": True, "total": len(results), "converted": ok_cnt, "failed": len(results) - ok_cnt, "results": results}


def get_link(key: str) -> dict[str, Any] | None:
    k = str(key or "").strip()
    if not k:
        return None
    with STORE._lock:
        row = STORE._conn.execute("SELECT * FROM tracking_links WHERE id=? OR slug=? OR sub_id=?", (k, k, k)).fetchone()
    return _enrich_link(row) if row else None


def list_links(page_id: str = "", health_status: str = "", q: str = "", limit: int = 200) -> list[dict[str, Any]]:
    clauses: list[str] = []
    vals: list[Any] = []
    if page_id:
        clauses.append("page_id=?")
        vals.append(page_id)
    if health_status and health_status != "all":
        clauses.append("health_status=?")
        vals.append(health_status)
    if q:
        lk = f"%{q.strip()}%"
        clauses.append("(title LIKE ? OR slug LIKE ? OR sub_id LIKE ? OR target_url LIKE ?)")
        vals.extend([lk, lk, lk, lk])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    vals.append(max(1, min(1000, int(limit or 200))))
    with STORE._lock:
        rows = STORE._conn.execute(f"SELECT * FROM tracking_links{where} ORDER BY created_at DESC LIMIT ?", vals).fetchall()
    return [_enrich_link(r) for r in rows]


def delete_link(link_id: str) -> bool:
    with STORE._lock:
        cur = STORE._conn.execute("DELETE FROM tracking_links WHERE id=? OR slug=?", (link_id, link_id))
        STORE._conn.execute("DELETE FROM link_clicks WHERE link_id=? OR slug=?", (link_id, link_id))
        STORE._conn.commit()
        return cur.rowcount > 0


def record_click_and_resolve(slug: str, referrer: str = "", user_agent: str = "") -> str | None:
    s = str(slug or "").strip().lower()
    if not s:
        return None
    now = int(time.time())
    ua_l = str(user_agent or "").lower()
    if "facebookexternalhit" in ua_l or "bot" in ua_l or "crawler" in ua_l:
        ua_kind = "bot"
    elif "mobile" in ua_l or "android" in ua_l or "iphone" in ua_l or "fban" in ua_l or "fbav" in ua_l:
        ua_kind = "mobile"
    else:
        ua_kind = "desktop"
    ref_host = ""
    try:
        ref_host = urllib.parse.urlparse(referrer or "").netloc[:120]
    except Exception:
        ref_host = ""

    with STORE._lock:
        row = STORE._conn.execute("SELECT * FROM tracking_links WHERE slug=?", (s,)).fetchone()
        if not row:
            return None
        d = dict(row)
        # Skip counting obvious link-preview bots (e.g. facebookexternalhit) so CTR stays accurate
        if ua_kind != "bot":
            STORE._conn.execute("UPDATE tracking_links SET clicks=clicks+1, updated_at=? WHERE id=?", (now, d["id"]))
            STORE._conn.execute(
                "INSERT INTO link_clicks (link_id, slug, ts, referrer, ua_kind) VALUES (?,?,?,?,?)",
                (d["id"], s, now, ref_host, ua_kind),
            )
            STORE._conn.commit()
    page = STORE.get_fb_page(d["page_id"]) if d.get("page_id") else None
    page_slug = _slugify(page["page_name"]) if page else "fb"
    return build_tagged_target_url(d["target_url"], d.get("platform", ""), d.get("sub_id", ""), page_slug, "reel", s)


def resolve_link_placeholder(text: str, link_id: str) -> str:
    s = str(text or "")
    if "{{link}}" not in s or not link_id:
        return s
    lnk = get_link(link_id)
    if not lnk:
        return s
    return s.replace("{{link}}", lnk["short_url"])


def _probe_single_link(link: dict[str, Any]) -> tuple[str, str, int]:
    url = str(link.get("target_url") or "")
    lid = link["id"]
    hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"}
    try:
        r = requests.head(url, headers=hdrs, allow_redirects=True, timeout=10)
        code = int(r.status_code)
        if code in (403, 405, 429) or code >= 400:
            r = requests.get(url, headers=hdrs, allow_redirects=True, timeout=12, stream=True)
            code = int(r.status_code)
            snippet = r.raw.read(32768, decode_content=True).decode("utf-8", errors="ignore")
        else:
            snippet = ""
        if code in (404, 410) or code >= 500:
            return lid, "dead", code
        if snippet and _OOS_PATTERNS.search(snippet):
            return lid, "oos", code
        return lid, "ok", code
    except Exception:
        return lid, "dead", 0


def check_link_health(link_id: str = "", limit: int = 30) -> dict[str, Any]:
    targets = [get_link(link_id)] if link_id else list_links(limit=limit)
    targets = [t for t in targets if t]
    if not targets:
        return {"ok": True, "checked": 0, "counts": {"ok": 0, "dead": 0, "oos": 0}}
    results: list[tuple[str, str, int]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(targets))) as ex:
        for res in ex.map(_probe_single_link, targets):
            results.append(res)
    now = int(time.time())
    counts = {"ok": 0, "dead": 0, "oos": 0}
    with STORE._lock:
        for lid, hst, code in results:
            counts[hst] = counts.get(hst, 0) + 1
            STORE._conn.execute(
                "UPDATE tracking_links SET health_status=?, http_status=?, last_checked_at=?, updated_at=? WHERE id=?",
                (hst, code, now, now, lid),
            )
        STORE._conn.commit()
    if counts["dead"] or counts["oos"]:
        push_log(f"Link Health: {counts['ok']} OK, {counts['dead']} DEAD, {counts['oos']} hết hàng.", "warn", "links")
    return {"ok": True, "checked": len(results), "counts": counts}


def import_conversions_csv(csv_text: str) -> dict[str, Any]:
    raw = str(csv_text or "").strip()
    if not raw:
        raise ValueError("Nội dung CSV trống.")
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames:
        raise ValueError("CSV không có dòng tiêu đề (cần cột sub_id/slug, orders, revenue/commission).")
    fields_l = {f.strip().lower(): f for f in reader.fieldnames if f}

    def pick_col(cands: tuple[str, ...]) -> str:
        for c in cands:
            if c in fields_l:
                return fields_l[c]
        return ""

    c_key = pick_col(("sub_id", "subid", "slug", "utm_content", "aff_sid", "sub_id1"))
    c_ord = pick_col(("orders", "order_count", "quantity", "don", "so_don"))
    c_rev = pick_col(("revenue", "commission", "payout", "hoa_hong", "doanh_thu", "amount", "gmv"))
    if not c_key:
        raise ValueError("Thiếu cột định danh (sub_id / slug / utm_content / aff_sid).")

    matched = 0
    unmatched = 0
    tot_ord = 0
    tot_rev = 0.0
    now = int(time.time())
    with STORE._lock:
        for row in reader:
            key = str(row.get(c_key) or "").strip()
            if not key:
                continue
            try:
                ord_v = int(float(re.sub(r"[^\d.\-]", "", str(row.get(c_ord) or "1")) or "1")) if c_ord else 1
            except Exception:
                ord_v = 1
            try:
                rev_v = float(re.sub(r"[^\d.\-]", "", str(row.get(c_rev) or "0")) or "0") if c_rev else 0.0
            except Exception:
                rev_v = 0.0
            cur = STORE._conn.execute(
                "UPDATE tracking_links SET orders=orders+?, revenue=revenue+?, updated_at=? WHERE sub_id=? OR slug=? OR id=?",
                (ord_v, rev_v, now, key, key.lower(), key),
            )
            if cur.rowcount > 0:
                matched += 1
                tot_ord += ord_v
                tot_rev += rev_v
            else:
                unmatched += 1
        STORE._conn.commit()
    return {"ok": True, "matched": matched, "unmatched": unmatched, "added_orders": tot_ord, "added_revenue": round(tot_rev, 2)}


def get_links_summary() -> dict[str, Any]:
    with STORE._lock:
        r = STORE._conn.execute(
            """
            SELECT COUNT(*) AS total,
                   COALESCE(SUM(clicks),0) AS clicks,
                   COALESCE(SUM(orders),0) AS orders,
                   COALESCE(SUM(revenue),0.0) AS revenue,
                   SUM(CASE WHEN health_status='dead' THEN 1 ELSE 0 END) AS dead,
                   SUM(CASE WHEN health_status='oos' THEN 1 ELSE 0 END) AS oos
            FROM tracking_links
            """
        ).fetchone()
    clicks = int(r["clicks"] or 0)
    orders = int(r["orders"] or 0)
    return {
        "total": int(r["total"] or 0),
        "clicks": clicks,
        "orders": orders,
        "revenue": round(float(r["revenue"] or 0.0), 2),
        "cvr_pct": round((orders / clicks) * 100.0, 2) if clicks > 0 else 0.0,
        "dead": int(r["dead"] or 0),
        "oos": int(r["oos"] or 0),
    }


def get_cloudflare_worker_template(studio_origin: str = "") -> str:
    origin = (studio_origin or MUSE_TUNNEL.get_public_base() or f"https://YOUR-TUNNEL.trycloudflare.com").rstrip("/")
    return f"""// Cloudflare Worker — Bridge Domain cho Muse Auto Upload Link Engine
// Deploy miễn phí lên Cloudflare Workers và gắn custom domain (VD: go.tenmiencuaban.com).
// Khi chạy xong, nhập https://go.tenmiencuaban.com vào Cài đặt -> Link Custom Domain trong Studio.
export default {{
  async fetch(request, env) {{
    const url = new URL(request.url);
    const origin = (env && env.STUDIO_ORIGIN) ? env.STUDIO_ORIGIN.replace(/\\/+$/, "") : "{origin}";
    if (url.pathname.startsWith("/r/") && url.pathname.length > 3) {{
      const upstream = origin + url.pathname + url.search;
      const resp = await fetch(upstream, {{
        method: "GET",
        redirect: "manual",
        headers: {{
          "User-Agent": request.headers.get("User-Agent") || "",
          "Referer": request.headers.get("Referer") || "",
        }},
      }});
      const loc = resp.headers.get("Location");
      if (loc && resp.status >= 300 && resp.status < 400) {{
        return Response.redirect(loc, 302);
      }}
      return new Response("Link không tồn tại hoặc tạm ngưng.", {{ status: 404 }});
    }}
    return new Response("OK", {{ status: 200 }});
  }},
}};
"""
