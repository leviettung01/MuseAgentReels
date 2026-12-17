"""
Facebook Public Page Spy storage & Outlier detector (read-only public Reels/Posts).
- Reads ONLY public competitor Page content (no private Groups, no personal user data/UIDs).
- Computes per-Page average views and `outlier_ratio = views / avg_views` so viral hits
  stand out immediately for Anti-LOC rewriting into 100% original scripts.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

from .analytics_spy import parse_vn_metric_number
from .config import push_log
from .store import STORE


def normalize_fb_spy_url(raw_url: str, mode: str = "reels") -> str:
    s = str(raw_url or "").strip()
    if not s:
        raise ValueError("Cần nhập link hoặc username Fanpage Facebook công khai.")
    if not s.startswith(("http://", "https://")):
        s = "https://www.facebook.com/" + s.lstrip("@/")
    s = s.split("#")[0].rstrip("/")
    if "/groups/" in s:
        raise ValueError("Chỉ hỗ trợ đọc Fanpage Facebook công khai — không quét Group.")
    if mode == "reels" and not s.endswith("/reels") and "sk=reels_tab" not in s and "/search/" not in s:
        if "profile.php?id=" in s:
            s = s + "&sk=reels_tab"
        else:
            s = s + "/reels/"
    return s


def save_spy_posts(source_page_url: str, source_page_name: str, rows: list[dict[str, Any]], spy_profile: str = "") -> dict[str, Any]:
    src_u = str(source_page_url or "").strip()
    src_name = str(source_page_name or "").strip()[:140] or src_u
    now = int(time.time())
    saved = 0
    with STORE._lock:
        for raw in rows or []:
            if not isinstance(raw, dict):
                continue
            purl = str(raw.get("post_url") or "").strip()
            cap = str(raw.get("caption") or "").strip()[:1000]
            if not purl and not cap:
                continue
            pkey = purl.split("?")[0] if purl else hashlib.sha1(f"{src_u}|{cap[:80]}".encode("utf-8")).hexdigest()[:16]
            pid = f"spy_{hashlib.sha1(pkey.encode('utf-8')).hexdigest()[:12]}"
            ctype = "reel" if ("/reel/" in purl or raw.get("content_type") == "reel") else "post"
            views = int(parse_vn_metric_number(raw.get("views")))
            likes = int(parse_vn_metric_number(raw.get("likes")))
            comments = int(parse_vn_metric_number(raw.get("comments")))
            shares = int(parse_vn_metric_number(raw.get("shares")))
            pub = str(raw.get("published_str") or "").strip()[:60]
            STORE._conn.execute(
                """
                INSERT INTO fb_spy_posts (
                    id, source_page_url, source_page_name, post_url, post_key, content_type,
                    caption, views, likes, comments, shares, outlier_ratio, published_str, spy_profile, captured_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,1.0,?,?,?)
                ON CONFLICT(post_key) DO UPDATE SET
                    source_page_name=excluded.source_page_name,
                    caption=CASE WHEN excluded.caption!='' THEN excluded.caption ELSE fb_spy_posts.caption END,
                    views=MAX(fb_spy_posts.views, excluded.views),
                    likes=MAX(fb_spy_posts.likes, excluded.likes),
                    comments=MAX(fb_spy_posts.comments, excluded.comments),
                    shares=MAX(fb_spy_posts.shares, excluded.shares),
                    published_str=CASE WHEN excluded.published_str!='' THEN excluded.published_str ELSE fb_spy_posts.published_str END,
                    captured_at=excluded.captured_at
                """,
                (pid, src_u, src_name, purl or src_u, pkey[:180], ctype, cap, views, likes, comments, shares, pub, spy_profile, now),
            )
            saved += 1

        # Recompute outlier_ratio per source_page_url using average views (fallback likes)
        page_rows = STORE._conn.execute("SELECT id, views, likes FROM fb_spy_posts WHERE source_page_url=?", (src_u,)).fetchall()
        vals = [int(r["views"] or 0) for r in page_rows if int(r["views"] or 0) > 0]
        use_likes = False
        if not vals:
            vals = [int(r["likes"] or 0) for r in page_rows if int(r["likes"] or 0) > 0]
            use_likes = True
        avg_v = (sum(vals) / len(vals)) if vals else 0.0
        for r in page_rows:
            v = int((r["likes"] if use_likes else r["views"]) or 0)
            ratio = round(v / avg_v, 2) if avg_v > 0 else 1.0
            STORE._conn.execute("UPDATE fb_spy_posts SET outlier_ratio=? WHERE id=?", (ratio, r["id"]))
        STORE._conn.commit()
    push_log(f"FB Spy ({spy_profile or 'default'}): đã lưu {saved} bài công khai từ {src_name} (avg={'like ' if use_likes else 'view '}{int(avg_v)}).", "info", "spy")
    return {"ok": True, "source_page_name": src_name, "saved": saved, "avg_baseline": round(avg_v, 1)}


def list_spy_posts(q: str = "", min_outlier: float = 0.0, sort: str = "outlier", limit: int = 100) -> list[dict[str, Any]]:
    clauses: list[str] = []
    vals: list[Any] = []
    if q:
        lk = f"%{q.strip()}%"
        clauses.append("(source_page_name LIKE ? OR caption LIKE ? OR source_page_url LIKE ?)")
        vals.extend([lk, lk, lk])
    if min_outlier and float(min_outlier) > 0:
        clauses.append("outlier_ratio >= ?")
        vals.append(float(min_outlier))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    order = "views DESC" if sort == "views" else ("captured_at DESC" if sort == "newest" else "outlier_ratio DESC, views DESC")
    vals.append(max(1, min(500, int(limit or 100))))
    with STORE._lock:
        rows = STORE._conn.execute(f"SELECT * FROM fb_spy_posts{where} ORDER BY {order} LIMIT ?", vals).fetchall()
    return [dict(r) for r in rows]


def delete_spy_post(pid: str) -> bool:
    with STORE._lock:
        cur = STORE._conn.execute("DELETE FROM fb_spy_posts WHERE id=?", (pid,))
        STORE._conn.commit()
        return cur.rowcount > 0
