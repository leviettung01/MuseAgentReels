"""
Final Video Overview Catalog & Cached Thumbnail Service for Muse Agent Studio.

Scans `data/final_videos/**/*.mp4` on disk, enriches every video with SQLite job,
product, character, and template metadata, computes studio-level production
analytics (totals, storage, KOC/template distribution, 14-day trend), and generates
disk-cached 360px JPEG poster thumbnails via FFmpeg for lag-free gallery browsing.
"""

from __future__ import annotations

import hashlib
import pathlib
import re
import subprocess
import threading
import time
from typing import Any

from .config import DATA_DIR, MEDIA_DIR, OUTPUT_DIR, TEMPLATES_DIR, find_ffmpeg, load_settings
from .store import STORE
from .template_registry import REGISTRY

VIDEO_THUMBS_DIR = MEDIA_DIR / "video_thumbs"
VIDEO_THUMBS_DIR.mkdir(parents=True, exist_ok=True)
_THUMB_SEM = threading.Semaphore(4)


def _resolved_output_root() -> pathlib.Path:
    st = load_settings()
    p = pathlib.Path(st.get("output_dir") or OUTPUT_DIR)
    p.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def _parse_video_filename(p: pathlib.Path, out_root: pathlib.Path) -> dict[str, str]:
    """Extract product_id, character_id, and version_tag from final video path/name."""
    stem = p.stem
    parent_char = ""
    try:
        rel = p.relative_to(out_root)
        if len(rel.parts) >= 2 and re.fullmatch(r"nv\d{1,2}|char_[a-z0-9]+|pov", rel.parts[0], re.I):
            parent_char = rel.parts[0].lower()
    except Exception:
        pass

    pid = ""
    cid = parent_char
    ver = ""

    m_full = re.match(r"^(\d{12,25})_(nv\d{1,2}|char_[a-z0-9]+|pov)_(v\d+(?:_[a-z0-9_-]+)?)$", stem, re.I)
    if m_full:
        pid = m_full.group(1)
        cid = m_full.group(2).lower()
        ver = m_full.group(3)
    else:
        m_pid = re.search(r"\b(\d{15,22})\b", stem)
        if m_pid:
            pid = m_pid.group(1)
        if not cid:
            m_c = re.search(r"\b(nv\d{1,2})\b", stem, re.I)
            if m_c:
                cid = m_c.group(1).lower()
        m_v = re.search(r"_(v\d+(?:_[a-z0-9_-]+)?)$", stem, re.I)
        if m_v:
            ver = m_v.group(1)
    return {"product_id": pid, "character_id": cid or "other", "version_tag": ver}


def get_or_create_video_thumb(raw_path: str) -> pathlib.Path | None:
    """Return cached 360px JPEG thumbnail for a video inside DATA_DIR or TEMPLATES_DIR."""
    p = pathlib.Path(raw_path).resolve()
    allowed = [DATA_DIR.resolve(), TEMPLATES_DIR.resolve(), _resolved_output_root()]
    if not any(p == r or r in p.parents for r in allowed) or not p.is_file():
        return None
    st = p.stat()
    key = hashlib.sha1(f"{p}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:24]
    dst = VIDEO_THUMBS_DIR / f"{key}.jpg"
    if dst.is_file() and dst.stat().st_size > 500:
        return dst

    ff = find_ffmpeg()
    tmp = VIDEO_THUMBS_DIR / f"{key}.tmp.jpg"
    with _THUMB_SEM:
        if dst.is_file() and dst.stat().st_size > 500:
            return dst
        for seek in ("0.8", "0.1", "0.0"):
            try:
                r = subprocess.run(
                    [
                        ff, "-y", "-hide_banner", "-loglevel", "error",
                        "-ss", seek,
                        "-i", str(p),
                        "-frames:v", "1",
                        "-vf", "scale=360:-2",
                        "-q:v", "4",
                        str(tmp),
                    ],
                    capture_output=True,
                    timeout=12,
                )
                if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 500:
                    tmp.replace(dst)
                    return dst
            except Exception:
                continue
        tmp.unlink(missing_ok=True)
    return None


def _load_all_jobs_index() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[tuple[str, str], dict[str, Any]], list[dict[str, Any]]]:
    """
    Build fast lookup indices across ALL jobs in SQLite (no 200-row cap!):
      - by_path: resolved lowercase final_video_path -> job dict
      - by_stem: lowercase filename stem (and base stem without _overlay/_3layer) -> job dict
      - by_pid_char: (product_id, character_id) -> latest completed job dict
    """
    jobs = STORE.list_jobs(limit=5000)
    by_path: dict[str, dict[str, Any]] = {}
    by_stem: dict[str, dict[str, Any]] = {}
    by_pid_char: dict[tuple[str, str], dict[str, Any]] = {}
    for j in jobs:
        fp = str(j.get("final_video_path") or "").strip()
        if fp:
            norm_p = str(pathlib.Path(fp)).lower()
            by_path.setdefault(norm_p, j)
            st_name = pathlib.Path(fp).stem.lower()
            by_stem.setdefault(st_name, j)
            base_st = re.sub(r"_(?:overlay|3layer|remux|clean)$", "", st_name)
            by_stem.setdefault(base_st, j)
        pid = str(j.get("product_id") or "").strip()
        cid = str(j.get("character_id") or "").strip().lower()
        if pid:
            by_pid_char.setdefault((pid, cid), j)
            by_pid_char.setdefault((pid, ""), j)
    return by_path, by_stem, by_pid_char, jobs


def get_final_videos_quick_counts() -> dict[str, Any]:
    """Fast disk count & GB size of all final MP4 videos for /api/v1/health."""
    out_root = _resolved_output_root()
    total = 0
    total_bytes = 0
    for p in out_root.rglob("*.mp4"):
        if not p.is_file() or p.name.endswith(".rendering.mp4"):
            continue
        total += 1
        try:
            total_bytes += p.stat().st_size
        except OSError:
            pass
    return {
        "final_videos_count": total,
        "final_videos_size_gb": round(total_bytes / (1024**3), 2),
    }


def scan_final_videos_overview(
    search: str = "",
    character: str = "",
    template: str = "",
    date_range: str = "all",
    sort: str = "newest",
    limit: int = 48,
    offset: int = 0,
) -> dict[str, Any]:
    out_root = _resolved_output_root()
    by_path, by_stem, by_pid_char, _ = _load_all_jobs_index()

    chars_map = {str(c["id"]).lower(): c for c in STORE.list_characters()}
    prods_map = {str(p["product_id"]): p for p in STORE.list_products()}
    tpls_list = REGISTRY.list_video_templates()
    tpls_map: dict[str, dict[str, Any]] = {}
    for t in tpls_list:
        tpls_map[t["id"].lower()] = t
        tpls_map[t["slug"].lower()] = t
        tpls_map[t["code"].lower()] = t

    now = time.time()
    today_start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    cutoff_7d = now - 7 * 86400
    cutoff_30d = now - 30 * 86400

    all_items: list[dict[str, Any]] = []
    total_bytes = 0
    unique_pids: set[str] = set()
    videos_today = 0
    videos_7d = 0
    videos_30d = 0
    char_stats: dict[str, dict[str, Any]] = {}
    tpl_stats: dict[str, dict[str, Any]] = {}

    # Prepare 14-day daily trend buckets
    day_keys: list[tuple[str, str]] = []
    day_counts: dict[str, int] = {}
    for back in range(13, -1, -1):
        ts = today_start - back * 86400
        dk = time.strftime("%Y-%m-%d", time.localtime(ts))
        dl = time.strftime("%d/%m", time.localtime(ts))
        day_keys.append((dk, dl))
        day_counts[dk] = 0

    for p in out_root.rglob("*.mp4"):
        if not p.is_file() or p.name.endswith(".rendering.mp4"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        size_b = st.st_size
        mtime = float(st.st_mtime)
        total_bytes += size_b

        parsed = _parse_video_filename(p, out_root)
        norm_p = str(p.resolve()).lower()
        base_stem = re.sub(r"_(?:overlay|3layer|remux|clean)$", "", p.stem.lower())

        job = (
            by_path.get(norm_p)
            or by_stem.get(p.stem.lower())
            or by_stem.get(base_stem)
            or (by_pid_char.get((parsed["product_id"], parsed["character_id"])) if parsed["product_id"] else None)
            or (by_pid_char.get((parsed["product_id"], "")) if parsed["product_id"] else None)
        )

        pid = parsed["product_id"] or str((job or {}).get("product_id") or "")
        cid = parsed["character_id"]
        if cid == "other" and job and job.get("character_id"):
            cid = str(job["character_id"]).lower()

        tid = str((job or {}).get("template_id") or "")
        tpl_obj = tpls_map.get(tid.lower()) if tid else None
        if not tpl_obj and tid:
            # Match by numeric prefix e.g. 007_...
            m_code = re.match(r"^(\d{2,3})_", tid)
            if m_code:
                tpl_obj = tpls_map.get(m_code.group(1))
        tpl_name = (tpl_obj.get("name") if tpl_obj else "") or (tid or "Chưa gắn mẫu")
        tpl_code = (tpl_obj.get("code") if tpl_obj else "") or (tid.split("_")[0] if tid else "")
        tpl_key = (tpl_obj.get("id") if tpl_obj else "") or tid or "unknown"

        prod = prods_map.get(pid) if pid else None
        ch = chars_map.get(cid)
        ch_name = (ch.get("name") if ch else cid.upper()) if cid != "other" else "Khác / POV"
        ch_avatar = (ch.get("ref_images") or [""])[0] if ch else ""

        if pid:
            unique_pids.add(pid)
        if mtime >= today_start:
            videos_today += 1
        if mtime >= cutoff_7d:
            videos_7d += 1
        if mtime >= cutoff_30d:
            videos_30d += 1

        dk = time.strftime("%Y-%m-%d", time.localtime(mtime))
        if dk in day_counts:
            day_counts[dk] += 1

        cs = char_stats.setdefault(cid, {"id": cid, "name": ch_name, "count": 0, "size_bytes": 0, "avatar": ch_avatar})
        cs["count"] += 1
        cs["size_bytes"] += size_b

        ts_ent = tpl_stats.setdefault(tpl_key, {"id": tpl_key, "code": tpl_code, "name": tpl_name, "count": 0})
        ts_ent["count"] += 1

        try:
            rel_path = str(p.relative_to(out_root)).replace("\\", "/")
        except Exception:
            rel_path = p.name

        all_items.append(
            {
                "filename": p.name,
                "rel_path": rel_path,
                "path": str(p.resolve()),
                "size_bytes": size_b,
                "size_mb": round(size_b / (1024 * 1024), 2),
                "created_at": int(mtime),
                "date_str": time.strftime("%d/%m/%Y %H:%M", time.localtime(mtime)),
                "product_id": pid,
                "product_title": (prod or {}).get("title") or ((job or {}).get("job_name") or p.stem),
                "product_price": (prod or {}).get("price") or "",
                "product_thumb": ((prod or {}).get("images") or [""])[0] if prod else "",
                "character_id": cid,
                "character_name": ch_name,
                "version_tag": parsed["version_tag"],
                "job_id": str((job or {}).get("id") or ""),
                "job_name": str((job or {}).get("job_name") or ""),
                "template_id": tpl_key if tpl_key != "unknown" else "",
                "template_code": tpl_code,
                "template_name": tpl_name,
            }
        )

    total_videos = len(all_items)
    by_character = sorted(
        [
            {
                "id": v["id"],
                "name": v["name"],
                "count": v["count"],
                "size_mb": round(v["size_bytes"] / (1024 * 1024), 1),
                "pct": round(v["count"] * 100.0 / total_videos, 1) if total_videos else 0.0,
                "avatar": v["avatar"],
            }
            for v in char_stats.values()
        ],
        key=lambda x: x["count"],
        reverse=True,
    )
    by_template = sorted(
        [
            {
                "id": v["id"],
                "code": v["code"],
                "name": v["name"],
                "count": v["count"],
                "pct": round(v["count"] * 100.0 / total_videos, 1) if total_videos else 0.0,
            }
            for v in tpl_stats.values()
        ],
        key=lambda x: x["count"],
        reverse=True,
    )
    daily_trend = [{"date": dk, "label": dl, "count": day_counts[dk]} for dk, dl in day_keys]

    # Filter items
    q = (search or "").strip().lower()
    f_char = (character or "").strip().lower()
    f_tpl = (template or "").strip().lower()
    filtered = all_items
    if f_char:
        filtered = [x for x in filtered if x["character_id"].lower() == f_char]
    if f_tpl:
        filtered = [
            x
            for x in filtered
            if f_tpl in (x["template_id"].lower(), x["template_code"].lower()) or f_tpl in x["template_name"].lower()
        ]
    if date_range == "today":
        filtered = [x for x in filtered if x["created_at"] >= today_start]
    elif date_range == "7d":
        filtered = [x for x in filtered if x["created_at"] >= cutoff_7d]
    elif date_range == "30d":
        filtered = [x for x in filtered if x["created_at"] >= cutoff_30d]
    if q:
        filtered = [
            x
            for x in filtered
            if q in x["filename"].lower()
            or q in x["product_id"].lower()
            or q in x["product_title"].lower()
            or q in x["job_name"].lower()
            or q in x["template_name"].lower()
            or q in x["character_id"].lower()
        ]

    if sort == "oldest":
        filtered.sort(key=lambda x: x["created_at"])
    elif sort == "largest":
        filtered.sort(key=lambda x: x["size_bytes"], reverse=True)
    elif sort == "smallest":
        filtered.sort(key=lambda x: x["size_bytes"])
    else:
        filtered.sort(key=lambda x: x["created_at"], reverse=True)

    total_matched = len(filtered)
    off = max(0, int(offset or 0))
    lim = max(1, min(120, int(limit or 48)))
    page_items = filtered[off : off + lim]

    return {
        "ok": True,
        "output_dir": str(out_root),
        "stats": {
            "total_videos": total_videos,
            "total_size_bytes": total_bytes,
            "total_size_gb": round(total_bytes / (1024**3), 2),
            "total_size_mb": round(total_bytes / (1024 * 1024), 1),
            "unique_products_count": len(unique_pids),
            "videos_today": videos_today,
            "videos_7d": videos_7d,
            "videos_30d": videos_30d,
            "characters_active": len(by_character),
            "templates_used": sum(1 for t in by_template if t["id"] != "unknown"),
        },
        "by_character": by_character,
        "by_template": by_template,
        "daily_trend": daily_trend,
        "total_matched": total_matched,
        "offset": off,
        "limit": lim,
        "videos": page_items,
    }


def delete_final_video_file(raw_path: str) -> dict[str, Any]:
    out_root = _resolved_output_root()
    p = pathlib.Path(raw_path).resolve()
    if not (p == out_root or out_root in p.parents) or p.suffix.lower() != ".mp4":
        raise ValueError("Chỉ cho phép xóa tệp .mp4 nằm trong thư mục final_videos.")
    if not p.is_file():
        raise FileNotFoundError("Không tìm thấy tệp video.")
    p.unlink()
    return {"ok": True, "deleted": str(p)}


def attach_template_demos(templates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Enrich each video template dict with real demo video(s) + rendered count:
      1) Custom demo in templates/<folder>/demo*.mp4 or cfg['demo_video_path']
      2) Recent completed jobs from SQLite matching this template (id/slug/code)
    """
    _, _, _, all_jobs = _load_all_jobs_index()
    completed = [j for j in all_jobs if j.get("status") == "completed" and j.get("final_video_path")]

    def _resolve_existing_mp4(fp_str: str) -> pathlib.Path | None:
        p = pathlib.Path(fp_str)
        if p.is_file():
            return p
        # Try sibling _overlay / _3layer variant if original was remuxed/replaced
        if p.parent.is_dir():
            for cand in sorted(p.parent.glob(f"{p.stem}*.mp4"), reverse=True):
                if cand.is_file() and not cand.name.endswith(".rendering.mp4"):
                    return cand
        return None

    out: list[dict[str, Any]] = []
    for t in templates:
        item = dict(t)
        fdir = TEMPLATES_DIR / str(item.get("folder") or "")
        cfg = item.get("config") if isinstance(item.get("config"), dict) else {}
        if not cfg and (fdir / "template_config.json").is_file():
            try:
                import json

                cfg = json.loads((fdir / "template_config.json").read_text(encoding="utf-8"))
            except Exception:
                cfg = {}

        demo_videos: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        def _add_demo(p: pathlib.Path, source: str, job: dict[str, Any] | None = None) -> None:
            rp = str(p.resolve())
            if rp.lower() in seen_paths:
                return
            seen_paths.add(rp.lower())
            try:
                sz = round(p.stat().st_size / (1024 * 1024), 2)
                mt = int(p.stat().st_mtime)
            except OSError:
                sz, mt = 0.0, 0
            demo_videos.append(
                {
                    "path": rp,
                    "filename": p.name,
                    "source": source,
                    "is_custom": source == "custom",
                    "size_mb": sz,
                    "created_at": mt,
                    "job_id": str((job or {}).get("id") or ""),
                    "job_name": str((job or {}).get("job_name") or ""),
                    "product_id": str((job or {}).get("product_id") or ""),
                    "character_id": str((job or {}).get("character_id") or ""),
                }
            )

        # Priority 1: Explicit demo_video_path in template_config.json
        cfg_demo = str(cfg.get("demo_video_path") or "").strip()
        if cfg_demo:
            cp = pathlib.Path(cfg_demo)
            if not cp.is_absolute():
                cp = fdir / cp
            if cp.is_file():
                _add_demo(cp, "custom")

        # Priority 2: Any *.mp4 directly inside templates/<folder>/
        if fdir.is_dir():
            for mp4 in sorted(fdir.glob("*.mp4")):
                if mp4.is_file() and mp4.stat().st_size > 1000:
                    _add_demo(mp4, "custom")

        # Priority 3: Matching completed jobs in SQLite
        tid_l = str(item.get("id") or "").lower()
        slug_l = str(item.get("slug") or "").lower()
        code_l = str(item.get("code") or "").lower()
        match_keys = {tid_l, slug_l, f"{code_l}_{slug_l}"} - {"", "_"}

        rendered_count = 0
        for j in completed:
            jtid = str(j.get("template_id") or "").lower()
            matched = (
                jtid in match_keys
                or (code_l and len(code_l) >= 2 and jtid.startswith(f"{code_l}_"))
                or (slug_l and len(slug_l) >= 4 and slug_l in jtid)
            )
            if not matched:
                continue
            rendered_count += 1
            if len(demo_videos) < 6:
                ex_p = _resolve_existing_mp4(str(j["final_video_path"]))
                if ex_p:
                    _add_demo(ex_p, "rendered", job=j)

        item["rendered_count"] = rendered_count
        item["demo_videos"] = demo_videos
        item["demo_video_path"] = demo_videos[0]["path"] if demo_videos else ""
        item["demo_source"] = demo_videos[0]["source"] if demo_videos else ""
        out.append(item)
    return out
