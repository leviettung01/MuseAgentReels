"""
Unified Analytics (Extension-first + optional Read-Only Graph API),
Meta Ad Library Spy, Anti-LOC Originality Guard, and Winning Hooks Vault (Phase 3 — RFC v3).
"""

from __future__ import annotations

import hashlib
import math
import pathlib
import re
import time
import uuid
from typing import Any

import requests

from .config import load_settings, push_log
from .store import STORE
from .video_catalog import scan_final_videos_overview


def parse_vn_metric_number(raw: Any) -> float:
    if raw is None or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or s in ("-", "—", "–", "--", "N/A", "Không có"):
        return 0.0
    # Duration HH:MM:SS or MM:SS -> seconds
    m_dur = re.match(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$", s)
    if m_dur:
        hh = int(m_dur.group(1) or 0)
        mm = int(m_dur.group(2) or 0)
        ss = int(m_dur.group(3) or 0)
        return float(hh * 3600 + mm * 60 + ss)
    # "1 phút 12 giây" / "42 giây" / "1m 12s"
    if re.search(r"(giay|giây|phut|phút|gio|giờ)\b", s, re.I):
        h = sum(float(x) for x in re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:gio|giờ)", s, re.I))
        m = sum(float(x) for x in re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:phut|phút)", s, re.I))
        sec = sum(float(x) for x in re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:giay|giây)", s, re.I))
        return h * 3600 + m * 60 + sec

    sl = STORE._norm_page_name(s)
    mult = 1.0
    if "ty" in sl or re.search(r"\db\b", sl):
        mult = 1_000_000_000.0
    elif "trieu" in sl or re.search(r"\dm\b", sl):
        mult = 1_000_000.0
    elif "nghin" in sl or "ngan" in sl or re.search(r"\d\s*k\b", sl) or sl.endswith("k"):
        mult = 1_000.0

    m_num = re.search(r"(\d[\d.,]*)", s)
    if not m_num:
        return 0.0
    num_s = m_num.group(1)
    if mult > 1.0:
        # "1,2K" -> 1.2
        num_s = num_s.replace(",", ".")
        if num_s.count(".") > 1:
            parts = num_s.split(".")
            num_s = "".join(parts[:-1]) + "." + parts[-1]
    else:
        # "1.234" (VN thousands) vs "12.50" (decimal)
        if re.match(r"^\d{1,3}(\.\d{3})+$", num_s):
            num_s = num_s.replace(".", "")
        elif re.match(r"^\d{1,3}(,\d{3})+$", num_s):
            num_s = num_s.replace(",", "")
        else:
            num_s = num_s.replace(",", ".")
    try:
        return float(num_s) * mult
    except Exception:
        return 0.0


def upsert_post_metrics(page_id: str, rows: list[dict[str, Any]], source: str = "extension") -> dict[str, Any]:
    page = STORE.get_fb_page(page_id)
    if not page:
        raise ValueError(f"Không tìm thấy Page: {page_id}")
    pid = page["id"]
    aid = str(page.get("mbs_asset_id") or "")
    src = "graph" if source == "graph" else "extension"
    now = int(time.time())
    saved = 0
    with STORE._lock:
        for raw in rows or []:
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title") or "").strip()[:300]
            post_url = str(raw.get("post_url") or "").strip()
            pub_str = str(raw.get("published_str") or raw.get("published_at") or "").strip()[:60]
            raw_key = str(raw.get("post_key") or raw.get("id") or post_url or "").strip()
            if not raw_key:
                raw_key = hashlib.sha1(f"{pid}|{title}|{pub_str}".encode("utf-8")).hexdigest()[:16]
            ctype = str(raw.get("content_type") or "").strip().lower()
            if not ctype:
                tl = STORE._norm_page_name(title)
                if "thuoc phim" in tl or "reel" in tl or "/reel/" in post_url:
                    ctype = "reel"
                elif "anh" in tl or "photo" in tl:
                    ctype = "feed_photo"
                elif "video" in tl:
                    ctype = "feed_video"
                else:
                    ctype = "feed_post"
            mid = f"pm_{hashlib.sha1(f'{pid}|{raw_key}'.encode('utf-8')).hexdigest()[:12]}"
            STORE._conn.execute(
                """
                INSERT INTO post_metrics (
                    id, page_id, mbs_asset_id, post_url, post_key, content_type, title, published_str,
                    source, reach, views, viewers, followers_gained, engagement, likes, comments,
                    shares, saves, link_clicks, watch_time_sec, avg_watch_sec, views_3s, est_earnings,
                    tracking_link_id, hook_id, synced_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(page_id, post_key) DO UPDATE SET
                    post_url=CASE WHEN excluded.post_url!='' THEN excluded.post_url ELSE post_metrics.post_url END,
                    content_type=excluded.content_type,
                    title=CASE WHEN excluded.title!='' THEN excluded.title ELSE post_metrics.title END,
                    published_str=CASE WHEN excluded.published_str!='' THEN excluded.published_str ELSE post_metrics.published_str END,
                    source=excluded.source,
                    reach=excluded.reach,
                    views=excluded.views,
                    viewers=excluded.viewers,
                    followers_gained=excluded.followers_gained,
                    engagement=excluded.engagement,
                    likes=excluded.likes,
                    comments=excluded.comments,
                    shares=excluded.shares,
                    saves=excluded.saves,
                    link_clicks=excluded.link_clicks,
                    watch_time_sec=excluded.watch_time_sec,
                    avg_watch_sec=excluded.avg_watch_sec,
                    views_3s=excluded.views_3s,
                    est_earnings=excluded.est_earnings,
                    synced_at=excluded.synced_at,
                    updated_at=excluded.updated_at
                """,
                (
                    mid, pid, aid, post_url, raw_key[:160], ctype, title, pub_str, src,
                    int(parse_vn_metric_number(raw.get("reach"))),
                    int(parse_vn_metric_number(raw.get("views"))),
                    int(parse_vn_metric_number(raw.get("viewers"))),
                    int(parse_vn_metric_number(raw.get("followers_gained"))),
                    int(parse_vn_metric_number(raw.get("engagement"))),
                    int(parse_vn_metric_number(raw.get("likes"))),
                    int(parse_vn_metric_number(raw.get("comments"))),
                    int(parse_vn_metric_number(raw.get("shares"))),
                    int(parse_vn_metric_number(raw.get("saves"))),
                    int(parse_vn_metric_number(raw.get("link_clicks"))),
                    round(parse_vn_metric_number(raw.get("watch_time_sec")), 1),
                    round(parse_vn_metric_number(raw.get("avg_watch_sec")), 1),
                    int(parse_vn_metric_number(raw.get("views_3s"))),
                    round(parse_vn_metric_number(raw.get("est_earnings")), 2),
                    str(raw.get("tracking_link_id") or ""),
                    str(raw.get("hook_id") or ""),
                    now, now,
                ),
            )
            saved += 1
        STORE._conn.commit()
    push_log(f"Analytics ({src}): đã đồng bộ {saved} bài viết cho {page['page_name']}.", "info", "analytics")
    return {"ok": True, "page_id": pid, "page_name": page["page_name"], "source": src, "synced": saved}


def sync_page_metrics_graph_readonly(page_id: str, limit: int = 25) -> dict[str, Any]:
    """
    Strictly READ-ONLY Facebook Graph API sync (optional accelerator when a Page Access Token exists).
    NEVER performs POST/publish calls.
    """
    page = STORE.get_fb_page(page_id)
    if not page:
        raise ValueError(f"Không tìm thấy Page: {page_id}")
    st = load_settings()
    with STORE._lock:
        raw_tok_row = STORE._conn.execute("SELECT graph_page_token FROM fb_pages WHERE id=?", (page["id"],)).fetchone()
    tok = str((raw_tok_row["graph_page_token"] if raw_tok_row else "") or st.get("fb_graph_read_token") or "").strip()
    if not tok:
        raise RuntimeError("Chưa cấu hình Graph API Read-Only Token cho Page này. Hãy nhập token trong Cài đặt hoặc dùng Extension Sync (không cần token).")
    graph_id = str(page.get("mbs_asset_id") or page.get("fb_page_id") or "").strip()
    if not graph_id:
        raise ValueError("Page chưa có mbs_asset_id / fb_page_id.")

    lim = max(1, min(100, int(limit or 25)))
    base = "https://graph.facebook.com/v21.0"
    r = requests.get(
        f"{base}/{graph_id}/posts",
        params={
            "fields": "id,message,created_time,permalink_url,shares,likes.summary(true),comments.summary(true)",
            "limit": lim,
            "access_token": tok,
        },
        timeout=20,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Graph API GET /posts trả HTTP {r.status_code}: {r.text[:220]}")
    data = r.json().get("data") or []
    rows: list[dict[str, Any]] = []
    for item in data:
        post_id = str(item.get("id") or "")
        reach_v = 0
        views_v = 0
        try:
            ri = requests.get(
                f"{base}/{post_id}/insights",
                params={"metric": "post_impressions_unique,post_video_views", "access_token": tok},
                timeout=10,
            )
            if ri.status_code == 200:
                for m in ri.json().get("data") or []:
                    vals = m.get("values") or []
                    v0 = vals[0].get("value", 0) if vals else 0
                    if m.get("name") == "post_impressions_unique":
                        reach_v = int(v0 or 0)
                    elif m.get("name") == "post_video_views":
                        views_v = int(v0 or 0)
        except Exception:
            pass
        rows.append({
            "post_key": post_id,
            "post_url": str(item.get("permalink_url") or ""),
            "title": str(item.get("message") or "").replace("\n", " ")[:240] or post_id,
            "published_str": str(item.get("created_time") or "")[:19].replace("T", " "),
            "reach": reach_v,
            "views": views_v,
            "likes": int(((item.get("likes") or {}).get("summary") or {}).get("total_count") or 0),
            "comments": int(((item.get("comments") or {}).get("summary") or {}).get("total_count") or 0),
            "shares": int((item.get("shares") or {}).get("count") or 0),
        })
    return upsert_post_metrics(page["id"], rows, source="graph")


def get_page_report(page_id: str = "", days: int = 30) -> dict[str, Any]:
    cutoff = int(time.time()) - max(1, int(days or 30)) * 86400
    d3_cut = int(time.time()) - 3 * 86400
    d14_cut = int(time.time()) - 17 * 86400
    pages = [STORE.get_fb_page(page_id)] if page_id else STORE.list_fb_pages()
    pages = [p for p in pages if p]
    pmap = {p["id"]: p for p in pages}

    with STORE._lock:
        if page_id and pages:
            mrows = STORE._conn.execute("SELECT * FROM post_metrics WHERE page_id=? AND synced_at>=? ORDER BY views DESC, reach DESC", (pages[0]["id"], cutoff)).fetchall()
            lrows = STORE._conn.execute("SELECT * FROM tracking_links WHERE page_id=?", (pages[0]["id"],)).fetchall()
        else:
            mrows = STORE._conn.execute("SELECT * FROM post_metrics WHERE synced_at>=? ORDER BY views DESC, reach DESC", (cutoff,)).fetchall()
            lrows = STORE._conn.execute("SELECT * FROM tracking_links").fetchall()

    per_page: dict[str, dict[str, Any]] = {}
    for p in pages:
        per_page[p["id"]] = {
            "page_id": p["id"],
            "page_name": p["page_name"],
            "posts": 0,
            "reach": 0,
            "views": 0,
            "likes": 0,
            "comments": 0,
            "shares": 0,
            "fb_link_clicks": 0,
            "tracked_clicks": 0,
            "orders": 0,
            "revenue": 0.0,
            "reach_recent_3d": [],
            "reach_prior_14d": [],
        }

    posts_out: list[dict[str, Any]] = []
    for r in mrows:
        d = dict(r)
        pid = d["page_id"]
        d["page_name"] = pmap[pid]["page_name"] if pid in pmap else pid
        posts_out.append(d)
        if pid not in per_page:
            continue
        b = per_page[pid]
        b["posts"] += 1
        b["reach"] += int(d.get("reach") or 0)
        b["views"] += int(d.get("views") or 0)
        b["likes"] += int(d.get("likes") or 0)
        b["comments"] += int(d.get("comments") or 0)
        b["shares"] += int(d.get("shares") or 0)
        b["fb_link_clicks"] += int(d.get("link_clicks") or 0)
        ts = int(d.get("synced_at") or 0)
        if ts >= d3_cut:
            b["reach_recent_3d"].append(int(d.get("reach") or 0))
        elif ts >= d14_cut:
            b["reach_prior_14d"].append(int(d.get("reach") or 0))

    for lr in lrows:
        pid = str(lr["page_id"] or "")
        if pid in per_page:
            per_page[pid]["tracked_clicks"] += int(lr["clicks"] or 0)
            per_page[pid]["orders"] += int(lr["orders"] or 0)
            per_page[pid]["revenue"] += float(lr["revenue"] or 0.0)

    totals = {"posts": 0, "reach": 0, "views": 0, "likes": 0, "comments": 0, "shares": 0, "clicks": 0, "orders": 0, "revenue": 0.0}
    alerts: list[dict[str, Any]] = []
    page_rows: list[dict[str, Any]] = []
    for b in per_page.values():
        eff_clicks = max(b["tracked_clicks"], b["fb_link_clicks"])
        b["clicks"] = eff_clicks
        denom = b["views"] or b["reach"]
        b["ctr_pct"] = round((eff_clicks / denom) * 100.0, 2) if denom > 0 else 0.0
        b["rpm"] = round((b["revenue"] / denom) * 1000.0, 2) if denom > 0 else 0.0
        b["revenue"] = round(b["revenue"], 2)
        r3 = b.pop("reach_recent_3d")
        r14 = b.pop("reach_prior_14d")
        if r3 and r14:
            avg3 = sum(r3) / len(r3)
            avg14 = sum(r14) / len(r14)
            if avg14 >= 200 and avg3 < avg14 * 0.5:
                drop_pct = round((1.0 - avg3 / avg14) * 100.0, 1)
                alerts.append({
                    "kind": "reach_drop",
                    "page_id": b["page_id"],
                    "page_name": b["page_name"],
                    "drop_pct": drop_pct,
                    "avg_recent_3d": int(avg3),
                    "avg_prior_14d": int(avg14),
                    "message": f"{b['page_name']} tụt {drop_pct}% reach (TB 3 ngày {int(avg3)} vs 14 ngày trước {int(avg14)}) — kiểm tra lại domain/link vừa gắn!",
                })
        for k in ("posts", "reach", "views", "likes", "comments", "shares", "clicks", "orders", "revenue"):
            totals[k] += b[k]
        page_rows.append(b)

    t_denom = totals["views"] or totals["reach"]
    totals["revenue"] = round(totals["revenue"], 2)
    totals["ctr_pct"] = round((totals["clicks"] / t_denom) * 100.0, 2) if t_denom > 0 else 0.0
    totals["rpm"] = round((totals["revenue"] / t_denom) * 1000.0, 2) if t_denom > 0 else 0.0
    page_rows.sort(key=lambda x: (x["revenue"], x["clicks"], x["views"]), reverse=True)
    return {"ok": True, "days": days, "totals": totals, "pages": page_rows, "top_posts": posts_out[:15], "alerts": alerts}


def suggest_queue_plan(days: int = 3, max_per_page: int = 5) -> dict[str, Any]:
    pages = [p for p in STORE.list_fb_pages() if p.get("status") == "active" and p.get("selected")]
    if not pages:
        pages = [p for p in STORE.list_fb_pages() if p.get("status") == "active"][:3]
    status_map = STORE.get_queue_video_status_map()
    vids = [v for v in (scan_final_videos_overview(limit=200).get("videos") or []) if status_map.get(v.get("filename", ""), "unscheduled") == "unscheduled"]
    hooks = list_hooks(limit=30)
    rep = get_page_report(days=14)
    score_map = {p["page_id"]: (p["revenue"] * 10 + p["clicks"] * 5 + p["views"] * 0.01) for p in rep["pages"]}
    pages.sort(key=lambda p: score_map.get(p["id"], 0.0), reverse=True)
    plan: list[dict[str, Any]] = []
    v_idx = 0
    for p in pages:
        need = min(max_per_page, max(1, int(p.get("daily_quota") or 1) * max(1, int(days or 1))))
        assigned = vids[v_idx:v_idx + need]
        v_idx += len(assigned)
        niche_l = STORE._norm_page_name(p.get("niche") or p.get("page_name") or "")
        matching_hook = next((h for h in hooks if STORE._norm_page_name(h.get("niche") or "") in niche_l or not h.get("niche")), hooks[0] if hooks else None)
        plan.append({
            "page_id": p["id"],
            "page_name": p["page_name"],
            "daily_quota": p.get("daily_quota", 1),
            "next_free_slot": p.get("next_free_slot_str", ""),
            "recommended_count": len(assigned),
            "videos": [v.get("filename") for v in assigned],
            "suggested_hook": (matching_hook or {}).get("hook_text", ""),
        })
    return {"ok": True, "days": days, "unscheduled_videos_available": len(vids), "plan": plan}


def search_meta_ad_library(query: str, country: str = "VN", min_active_days: int = 14, limit: int = 20) -> dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        raise ValueError("Cần nhập từ khóa tìm kiếm (VD: máy hút bụi, mâm ngũ quả, gia dụng).")
    tok = str(load_settings().get("meta_ad_library_token") or "").strip()
    if not tok:
        return {
            "ok": False,
            "needs_token": True,
            "error": "Chưa cấu hình Meta Ad Library Access Token (miễn phí tại developers.facebook.com/tools/explorer hoặc facebook.com/ads/library/api).",
            "setup_hint": "Vào Cài đặt (⚙ Nhịp đăng & API) → dán Meta Ad Library Token. Bạn vẫn có thể dùng KaloData + ChoCode (145 endpoints) trong tab Research TikTok API ngay lập tức.",
            "ads": [],
        }
    r = requests.get(
        "https://graph.facebook.com/v21.0/ads_archive",
        params={
            "search_terms": q,
            "ad_reached_countries": f'["{country.upper()}"]',
            "ad_active_status": "ACTIVE",
            "ad_type": "ALL",
            "fields": "id,page_name,ad_creation_time,ad_delivery_start_time,ad_creative_bodies,ad_creative_link_titles,ad_snapshot_url,publisher_platforms",
            "limit": max(1, min(50, int(limit or 20))),
            "access_token": tok,
        },
        timeout=20,
    )
    if r.status_code != 200:
        return {"ok": False, "http_status": r.status_code, "error": r.text[:260], "ads": []}
    now_ts = time.time()
    out: list[dict[str, Any]] = []
    for ad in r.json().get("data") or []:
        st_str = str(ad.get("ad_delivery_start_time") or ad.get("ad_creation_time") or "")
        days_active = 0
        if len(st_str) >= 10:
            try:
                t_start = time.mktime(time.strptime(st_str[:10], "%Y-%m-%d"))
                days_active = max(0, int((now_ts - t_start) // 86400))
            except Exception:
                pass
        if days_active < int(min_active_days or 0):
            continue
        bodies = ad.get("ad_creative_bodies") or []
        titles = ad.get("ad_creative_link_titles") or []
        out.append({
            "id": ad.get("id", ""),
            "page_name": ad.get("page_name", ""),
            "start_date": st_str[:10],
            "days_active": days_active,
            "headline": titles[0][:140] if titles else "",
            "body": bodies[0][:400] if bodies else "",
            "platforms": ad.get("publisher_platforms") or [],
            "snapshot_url": ad.get("ad_snapshot_url", ""),
        })
    out.sort(key=lambda x: x["days_active"], reverse=True)
    return {"ok": True, "query": q, "country": country.upper(), "count": len(out), "ads": out}


def _word_tokens(text: str) -> list[str]:
    norm = STORE._norm_page_name(text or "")
    return re.findall(r"[a-z0-9]+", norm)


def _ngrams(tokens: list[str], n: int) -> set[tuple[str, ...]]:
    if len(tokens) < n:
        return set()
    return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}


def _longest_common_streak(a: list[str], b: list[str]) -> int:
    if not a or not b:
        return 0
    b_idx: dict[str, list[int]] = {}
    for j, w in enumerate(b):
        b_idx.setdefault(w, []).append(j)
    best = 0
    prev: dict[int, int] = {}
    for w in a:
        cur: dict[int, int] = {}
        for j in b_idx.get(w, ()):
            v = prev.get(j - 1, 0) + 1
            cur[j] = v
            if v > best:
                best = v
        prev = cur
    return best


def _video_dhashes(video_path: str, sample_count: int = 8) -> list[int]:
    p = pathlib.Path(str(video_path or ""))
    if not p.is_file():
        return []
    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(p))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            cap.release()
            return []
        hashes: list[int] = []
        for i in range(sample_count):
            idx = int((i + 0.5) * total / sample_count)
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(total - 1, idx))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
            diff = small[:, 1:] > small[:, :-1]
            h = 0
            for bit in diff.flatten():
                h = (h << 1) | int(bool(bit))
            hashes.append(h)
        cap.release()
        return hashes
    except Exception:
        return []


def check_originality(
    draft_text: str,
    reference_text: str,
    draft_video_path: str = "",
    ref_video_path: str = "",
) -> dict[str, Any]:
    """
    Anti-LOC (Limited Originality of Content) guard:
    - Compares Vietnamese-normalized 3-gram & 5-gram containment + longest exact word streak.
    - Optional 8x8 dHash visual fingerprint similarity when both video paths are provided.
    """
    ta = _word_tokens(draft_text)
    tb = _word_tokens(reference_text)
    g3a, g3b = _ngrams(ta, 3), _ngrams(tb, 3)
    g5a, g5b = _ngrams(ta, 5), _ngrams(tb, 5)
    contain_3 = (len(g3a & g3b) / len(g3a)) if g3a else 0.0
    contain_5 = (len(g5a & g5b) / len(g5a)) if g5a else 0.0
    jaccard_3 = (len(g3a & g3b) / len(g3a | g3b)) if (g3a or g3b) else 0.0
    streak = _longest_common_streak(ta, tb)
    text_sim = round(max(contain_3, contain_5), 4)

    visual_sim: float | None = None
    if draft_video_path and ref_video_path:
        ha = _video_dhashes(draft_video_path, 8)
        hb = _video_dhashes(ref_video_path, 8)
        if ha and hb:
            sims = []
            for x in ha:
                best_s = max(1.0 - ((x ^ y).bit_count() / 64.0) for y in hb)
                sims.append(best_s)
            visual_sim = round(sum(sims) / len(sims), 4)

    reasons: list[str] = []
    verdict = "PASS"
    if text_sim >= 0.35 or streak >= 12 or (visual_sim is not None and visual_sim >= 0.85):
        verdict = "BLOCK"
        if text_sim >= 0.35:
            reasons.append(f"Tỷ lệ trùng n-gram văn bản cao ({text_sim*100:.1f}% >= 35%).")
        if streak >= 12:
            reasons.append(f"Có đoạn trùng nguyên văn dài {streak} từ liên tiếp (>= 12).")
        if visual_sim is not None and visual_sim >= 0.85:
            reasons.append(f"Hình ảnh khung hình giống video gốc {visual_sim*100:.1f}% (>= 85%).")
    elif text_sim >= 0.18 or streak >= 7 or (visual_sim is not None and visual_sim >= 0.72):
        verdict = "WARN"
        reasons.append("Độ tương đồng ở mức trung bình — nên viết lại hook/câu mở đầu tự nhiên hơn.")
    else:
        reasons.append("An toàn — nội dung khác biệt tốt so với nguồn tham chiếu.")

    return {
        "ok": True,
        "verdict": verdict,
        "text_similarity": text_sim,
        "jaccard_3gram": round(jaccard_3, 4),
        "longest_common_words": streak,
        "visual_similarity": visual_sim,
        "reasons": reasons,
    }


def save_hook(data: dict[str, Any]) -> dict[str, Any]:
    hook_text = str(data.get("hook_text") or "").strip()
    if not hook_text:
        raise ValueError("Cần nhập nội dung hook (hook_text).")
    hid = str(data.get("id") or "").strip() or f"hk_{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with STORE._lock:
        ex = STORE._conn.execute("SELECT created_at FROM winning_hooks WHERE id=?", (hid,)).fetchone()
        created = int(ex["created_at"]) if ex else now
        STORE._conn.execute(
            """
            INSERT INTO winning_hooks (
                id, niche, hook_text, body_structure, cta_text, template_id,
                source_ref, source_platform, similarity_score, status, notes, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                niche=excluded.niche,
                hook_text=excluded.hook_text,
                body_structure=excluded.body_structure,
                cta_text=excluded.cta_text,
                template_id=excluded.template_id,
                source_ref=excluded.source_ref,
                source_platform=excluded.source_platform,
                similarity_score=excluded.similarity_score,
                status=excluded.status,
                notes=excluded.notes,
                updated_at=excluded.updated_at
            """,
            (
                hid,
                str(data.get("niche") or "").strip()[:100],
                hook_text[:500],
                str(data.get("body_structure") or "").strip()[:1000],
                str(data.get("cta_text") or "").strip()[:300],
                str(data.get("template_id") or "").strip()[:80],
                str(data.get("source_ref") or "").strip()[:300],
                str(data.get("source_platform") or "").strip()[:40],
                float(data.get("similarity_score") or 0.0),
                str(data.get("status") or "active").strip()[:20],
                str(data.get("notes") or "").strip()[:400],
                created, now,
            ),
        )
        STORE._conn.commit()
        row = STORE._conn.execute("SELECT * FROM winning_hooks WHERE id=?", (hid,)).fetchone()
    return dict(row)


def list_hooks(niche: str = "", limit: int = 100) -> list[dict[str, Any]]:
    clauses: list[str] = []
    vals: list[Any] = []
    if niche:
        clauses.append("LOWER(niche) LIKE ?")
        vals.append(f"%{niche.strip().lower()}%")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    vals.append(max(1, min(500, int(limit or 100))))
    with STORE._lock:
        rows = STORE._conn.execute(
            f"SELECT * FROM winning_hooks{where} ORDER BY total_revenue DESC, total_clicks DESC, created_at DESC LIMIT ?",
            vals,
        ).fetchall()
    return [dict(r) for r in rows]


def delete_hook(hook_id: str) -> bool:
    with STORE._lock:
        cur = STORE._conn.execute("DELETE FROM winning_hooks WHERE id=?", (hook_id,))
        STORE._conn.commit()
        return cur.rowcount > 0
