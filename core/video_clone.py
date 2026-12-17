"""
Video Reference Clone Analyzer (FB Reels / TikTok / YouTube Shorts / Instagram).
- Uses public `yt-dlp` metadata + lightweight MP4 download (<= 720p, <= 60 MB, <= 180s)
  and `ffmpeg` to extract 4–6 evenly spaced keyframes + optional subtitle transcript.
- Generates a structured REMAKE blueprint (hook, scene count, outline) so the user can
  create a brand-new original video with their own character, voice, and product via Muse AI
  (NOT raw re-uploading).
- Strictly public URLs only; never bypasses login walls, CAPTCHAs, or anti-bot checks.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import uuid
from typing import Any

from .config import DATA_DIR, push_log

CLONES_DIR = DATA_DIR / "reels_clones"
_ALLOWED_HOSTS = (
    "facebook.com", "fb.watch", "m.facebook.com", "www.facebook.com", "web.facebook.com",
    "tiktok.com", "www.tiktok.com", "vt.tiktok.com", "vm.tiktok.com", "m.tiktok.com",
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "instagram.com", "www.instagram.com",
)


def _detect_video_platform(url: str) -> str:
    u = str(url or "").lower()
    if "facebook.com" in u or "fb.watch" in u:
        return "facebook"
    if "tiktok.com" in u:
        return "tiktok"
    if "youtube.com" in u or "youtu.be" in u:
        return "youtube"
    if "instagram.com" in u:
        return "instagram"
    return "other"


def _strip_vtt(vtt_text: str) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for raw in (vtt_text or "").splitlines():
        s = raw.strip()
        if not s or s.upper().startswith(("WEBVTT", "KIND:", "LANGUAGE:", "NOTE")):
            continue
        if "-->" in s or re.fullmatch(r"\d+", s):
            continue
        s = re.sub(r"<[^>]+>", "", s).strip()
        if not s or s in seen:
            continue
        seen.add(s)
        lines.append(s)
    return " ".join(lines)[:2500]


def _run_cmd(cmd: list[str], timeout: int = 90) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _build_remake_blueprint(title: str, description: str, duration: float, transcript: str, platform: str) -> dict[str, Any]:
    dur = max(6.0, float(duration or 15.0))
    # Cap recommended Muse AI scenes to 1..4 (10s each) for fast FB Reels
    rec_scenes = max(1, min(4, int(math.ceil(min(dur, 40.0) / 10.0))))
    raw_hook = (transcript.split(".")[0] if transcript else "") or title or description.splitlines()[0] if description else ""
    hook = re.sub(r"#\S+", "", str(raw_hook or "")).strip()[:140]
    clean_desc = re.sub(r"https?://\S+", "", str(description or "")).strip()[:400]

    outline: list[str] = []
    if rec_scenes == 1:
        outline.append("Cảnh 1 (0–10s): Hook mở đầu mạnh → trình diễn cận cảnh điểm đắt giá → kết quả & CTA xem bình luận.")
    else:
        for i in range(1, rec_scenes + 1):
            t_start = (i - 1) * 10
            t_end = i * 10
            if i == 1:
                role = "Hook giữ chân 2s đầu + nêu vấn đề/tò mò"
            elif i == rec_scenes:
                role = "Thành phẩm / kết quả trước-sau + CTA chốt link ở bình luận"
            else:
                role = f"Minh họa thao tác / bằng chứng / công dụng chính (phần {i - 1})"
            outline.append(f"Cảnh {i} ({t_start}–{t_end}s): {role}")

    topic_parts = [f"Remake theo cấu trúc nhịp video tham chiếu ({platform}, ~{int(round(dur))}s):"]
    if hook:
        topic_parts.append(f"- Ý tưởng hook gốc (viết lại mới hoàn toàn, tránh trùng câu chữ): {hook}")
    if clean_desc and clean_desc.lower() != hook.lower():
        topic_parts.append(f"- Bối cảnh gốc: {clean_desc[:220]}")
    if transcript:
        topic_parts.append(f"- Tóm lược lời thoại gốc (để tham khảo nhịp nói, viết lại lời mới): {transcript[:420]}")
    topic_parts.append("- Khung cảnh gợi ý:\n" + "\n".join(outline))
    topic_parts.append("- Lưu ý Anti-LOC: Tạo mới 100% với nhân vật, giọng đọc, bối cảnh và sản phẩm của bạn; không dùng lại khung hình/nhạc có bản quyền.")

    return {
        "recommended_scenes": rec_scenes,
        "recommended_duration_sec": 10,
        "suggested_hook": hook,
        "scene_outline": outline,
        "suggested_topic": "\n".join(topic_parts),
    }


def analyze_reference_video(raw_url: str, max_keyframes: int = 5) -> dict[str, Any]:
    """Inspect a public FB Reels / TikTok / YouTube / IG video link and extract keyframes + remake blueprint."""
    url_m = re.search(r"https?://[^\s]+", str(raw_url or "").strip())
    if not url_m:
        raise ValueError("Cần dán link video hợp lệ (Facebook Reels, TikTok hoặc YouTube Shorts).")
    url = url_m.group(0).rstrip(".,;)>]}")
    pu = urllib.parse.urlparse(url)
    host = (pu.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in _ALLOWED_HOSTS):
        raise ValueError(f"Chỉ hỗ trợ link công khai từ Facebook Reels, TikTok, YouTube hoặc Instagram (nhận: {host}).")

    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        for cand_name in ("yt-dlp.exe", "yt-dlp"):
            cand_p = pathlib.Path(sys.executable).resolve().parent / cand_name
            if cand_p.is_file():
                ytdlp = str(cand_p)
                break
    ffmpeg = shutil.which("ffmpeg")
    if not ytdlp:
        raise RuntimeError("Chưa tìm thấy công cụ `yt-dlp` trên máy.")
    platform = _detect_video_platform(url)

    push_log(f"Đang phân tích video tham chiếu ({platform}): {url[:70]}...", "info", "reels")
    rc, out, err = _run_cmd(
        [ytdlp, "--dump-single-json", "--no-warnings", "--no-playlist", "--skip-download", "--socket-timeout", "20", url],
        timeout=45,
    )
    if rc != 0 or not out.strip():
        low_err = (err or "").lower()
        if any(k in low_err for k in ("login", "sign in", "cookie", "private", "captcha", "verify", "blocked", "403")):
            raise RuntimeError(
                "Video này yêu cầu đăng nhập / riêng tư hoặc bị nền tảng chặn tải tự động. "
                "Hãy chọn 1 link video công khai khác (công cụ không vượt đăng nhập hay CAPTCHA)."
            )
        raise RuntimeError(f"Không đọc được thông tin video ({err.strip()[:200] or 'lỗi yt-dlp'}).")

    info = json.loads(out)
    duration = float(info.get("duration") or 0.0)
    if duration > 300:
        raise ValueError(f"Video dài {int(duration)}s (> 5 phút). Vui lòng chọn video ngắn (Reels/Shorts/TikTok <= 300s) để clone hiệu quả.")

    clone_id = f"clone_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    cdir = CLONES_DIR / clone_id
    cdir.mkdir(parents=True, exist_ok=True)

    # Download lightweight MP4 (<= 720p, <= 60 MB) + optional auto/manual vi/en subtitles
    video_tpl = str(cdir / "ref.%(ext)s")
    dl_cmd = [
        ytdlp,
        "--no-warnings",
        "--no-playlist",
        "--socket-timeout", "20",
        "--max-filesize", "60M",
        "-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b[height<=720]/b",
        "--merge-output-format", "mp4",
        "--write-subs", "--write-auto-subs", "--sub-langs", "vi,en", "--sub-format", "vtt",
        "-o", video_tpl,
        url,
    ]
    dl_rc, _, dl_err = _run_cmd(dl_cmd, timeout=90)
    video_path = ""
    for cand in sorted(cdir.glob("ref.*")):
        if cand.suffix.lower() in (".mp4", ".webm", ".mkv", ".mov") and cand.stat().st_size > 1024:
            video_path = str(cand)
            break

    transcript = ""
    for vtt in sorted(cdir.glob("*.vtt")):
        try:
            txt = _strip_vtt(vtt.read_text(encoding="utf-8", errors="ignore"))
            if len(txt) > len(transcript):
                transcript = txt
        except Exception:
            pass

    keyframes: list[str] = []
    if video_path and ffmpeg:
        k_cnt = max(2, min(8, int(max_keyframes or 5)))
        eff_dur = duration if duration > 1.0 else 10.0
        for i in range(k_cnt):
            ts = round(eff_dur * (i + 0.5) / k_cnt, 2)
            kf = cdir / f"frame_{i + 1}.jpg"
            frc, _, _ = _run_cmd(
                [ffmpeg, "-y", "-ss", str(ts), "-i", video_path, "-vframes", "1", "-vf", "scale=540:-2", "-q:v", "3", str(kf)],
                timeout=20,
            )
            if frc == 0 and kf.is_file() and kf.stat().st_size > 500:
                keyframes.append(str(kf))

    title = str(info.get("title") or info.get("fulltitle") or "").strip()
    description = str(info.get("description") or "").strip()
    blueprint = _build_remake_blueprint(title, description, duration, transcript, platform)

    record = {
        "ok": True,
        "clone_id": clone_id,
        "url": url,
        "platform": platform,
        "title": title,
        "uploader": str(info.get("uploader") or info.get("channel") or info.get("creator") or ""),
        "duration": round(duration, 1),
        "width": int(info.get("width") or 0),
        "height": int(info.get("height") or 0),
        "view_count": int(info.get("view_count") or 0),
        "like_count": int(info.get("like_count") or 0),
        "thumbnail": str(info.get("thumbnail") or ""),
        "video_path": video_path,
        "download_ok": bool(video_path),
        "download_warning": "" if video_path else f"Chỉ lấy được metadata (chưa tải được file MP4: {(dl_err or '').strip()[:140]}).",
        "keyframes": keyframes,
        "transcript": transcript,
        "blueprint": blueprint,
        "created_at": int(time.time()),
    }
    (cdir / "meta.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    push_log(f"Phân tích video xong ({clone_id}): '{title[:45]}' — {round(duration,1)}s, {len(keyframes)} keyframes.", "info", "reels")
    return record


def list_cloned_references(limit: int = 20) -> list[dict[str, Any]]:
    if not CLONES_DIR.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for meta in sorted(CLONES_DIR.glob("clone_*/meta.json"), reverse=True):
        try:
            items.append(json.loads(meta.read_text(encoding="utf-8")))
        except Exception:
            continue
        if len(items) >= max(1, min(100, int(limit or 20))):
            break
    return items
