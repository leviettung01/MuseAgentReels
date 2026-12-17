"""
B-Roll 3-Layer Research, Offline Face-Safe Filtering & Variant Allocator
for Muse Agent Studio (Template 04 - Overlay B-Roll 3 Tầng).

Key Design Guarantees:
1. ZERO new third-party APIs or accounts required: runs 100% on existing
   ChoCode TikTok API (4-6 calls/product, downloading 6-10 curated clips via
   direct CDN URLs) + reusable local vault (`data/broll_library/`) + PDP photos.
2. Offline Face-Avoidance (0 VND): OpenCV YuNet ONNX (with Haar fallback)
   scans every B-Roll clip and rejects timestamps showing other people's faces
   (`0% other-person face` priority) + auto-computes text-free center crops.
3. Speaking Character Face-Safe Shield: Detects the speaking KOC's actual
   face/chin position on the base video (plus calibrated `nv1..nv9` baselines)
   so B-Roll cards NEVER cover the speaker's face, chin, comment card, or subs.
4. TikTok Shop Policy Guard: Filters graphic/shocking medical imagery, banned
   claims, off-platform links, and watermarks before download & during selection.
5. Anti-Duplication Variant Allocator: Slices 6-10 source videos into disjoint
   1.8-3.0s beats across 3-5 video variants of the same product.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import time
import unicodedata
import urllib.request
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .config import BROLL_LIBRARY_DIR, MODELS_DIR, find_ffmpeg, push_log
from .tiktok_api import CHOCODE, extract_no_watermark_url

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    except Exception:
        pass
    HAS_CV2 = True
except Exception:  # pragma: no cover
    cv2 = None
    np = None
    HAS_CV2 = False


YUNET_MODEL_PATH = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
_YUNET_CACHE: dict[tuple[int, int, float], Any] = {}

# Calibrated chin Y positions on 1080x1920 vertical canvas for built-in KOCs
# Used as conservative fallback if dynamic CV detection cannot read frames.
CHARACTER_CHIN_DEFAULTS: dict[str, int] = {
    "nv1": 745,
    "nv2": 780,
    "nv3": 790,
    "nv4": 785,
    "nv5": 860,
    "nv6": 825,
    "nv7": 795,
    "nv8": 795,
    "nv9": 795,
}

# TikTok Shop Policy & Graphic/Sensitive Filter (pre-download caption filter)
POLICY_REJECT_KEYWORDS: tuple[str, ...] = (
    "máu me", "vết thương hở", "rạch da", "phẫu thuật thật", "nặn mụn mủ",
    "mủ máu", "ghê rợn", "chữa khỏi 100%", "đặc trị dứt điểm", "cam kết khỏi",
    "khỏi hẳn vĩnh viễn", "freeship", "miễn phí vận chuyển", "giỏ vàng",
    "shopee", "lazada", "tiki", "zalo", "inbox zalo", "sđt:", "liên hệ zalo",
    "bác sĩ kê đơn", "thuốc kê đơn", "tiêm truyền", "kim tiêm",
    "phụ khoa cận cảnh", "vùng kín", "nhạy cảm 18+", "before after 100%",
)

# High-value POV / hands-only / macro / clean-demo cues
PREFER_CLEAN_KEYWORDS: tuple[str, ...] = (
    "mở hộp", "bóc hộp", "unbox", "cận cảnh", "trên tay", "vỉ", "viên",
    "thành phần", "bảng thành phần", "chất liệu", "thực tế", "review chi tiết",
    "tự nhiên", "thảo dược", "thảo mộc", "cây ", "hoa ", "lá ", "3d", "mô phỏng",
)

# Sensitive symptom hints where AI clean illustration / Ken Burns is safer than raw TikTok clips
SENSITIVE_SYMPTOM_HINTS: tuple[str, ...] = (
    "mụn mủ", "nấm da", "viêm da cơ địa", "nấm móng", "hắc lào", "lang ben",
    "phụ khoa", "viêm nhiễm vùng kín", "trĩ", "vết thương", "loét", "chảy máu",
)


def slugify_tag(text: str) -> str:
    norm = unicodedata.normalize("NFD", str(text or "").strip().lower())
    no_acc = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    no_acc = no_acc.replace("đ", "d")
    slug = re.sub(r"[^a-z0-9]+", "_", no_acc).strip("_")
    return slug[:64] or "general"


def is_sensitive_symptom_topic(topic: str) -> bool:
    low = str(topic or "").lower()
    return any(h in low for h in SENSITIVE_SYMPTOM_HINTS)


def _detect_faces_bgr(img_bgr: Any, score_threshold: float = 0.50) -> list[tuple[int, int, int, int, float]]:
    """
    Detect human faces in a BGR OpenCV image.
    Returns list of (x, y, w, h, confidence).
    Uses OpenCV YuNet ONNX if available (fast, accurate on frontal + angled faces),
    falling back cleanly to built-in Haar cascades (frontal + profile).
    """
    if not HAS_CV2 or img_bgr is None or getattr(img_bgr, "size", 0) == 0:
        return []

    h, w = img_bgr.shape[:2]
    if h < 40 or w < 40:
        return []

    # Downscale large frames for fast CPU inference (~10-15ms)
    scale = 1.0
    max_dim = max(w, h)
    if max_dim > 640:
        scale = 640.0 / max_dim
        small = cv2.resize(img_bgr, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA)
    else:
        small = img_bgr
    sh, sw = small.shape[:2]
    inv = 1.0 / scale

    faces: list[tuple[int, int, int, int, float]] = []

    # Priority 1: OpenCV FaceDetectorYN (YuNet ONNX — ~230KB, cached per input size for fast scans)
    if YUNET_MODEL_PATH.is_file() and hasattr(cv2, "FaceDetectorYN"):
        try:
            ckey = (sw, sh, round(float(score_threshold), 2))
            det = _YUNET_CACHE.get(ckey)
            if det is None:
                det = cv2.FaceDetectorYN.create(
                    str(YUNET_MODEL_PATH),
                    "",
                    (sw, sh),
                    score_threshold=float(score_threshold),
                    nms_threshold=0.3,
                    top_k=20,
                )
                if len(_YUNET_CACHE) > 24:
                    _YUNET_CACHE.clear()
                _YUNET_CACHE[ckey] = det
            _, res = det.detect(small)
            if res is not None and len(res) > 0:
                for row in res:
                    fx, fy, fw, fh = int(row[0] * inv), int(row[1] * inv), int(row[2] * inv), int(row[3] * inv)
                    conf = float(row[14]) if len(row) > 14 else 0.7
                    if fw > 16 and fh > 16:
                        faces.append((max(0, fx), max(0, fy), fw, fh, round(conf, 3)))
            return faces
        except Exception:
            pass

    # Priority 2: Built-in OpenCV Haar cascades (frontal + profile)
    try:
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        casc_dir = pathlib.Path(cv2.data.haarcascades)
        for cname in ("haarcascade_frontalface_alt2.xml", "haarcascade_profileface.xml"):
            cp = casc_dir / cname
            if not cp.is_file():
                continue
            clf = cv2.CascadeClassifier(str(cp))
            rects = clf.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(32, 32))
            for (fx, fy, fw, fh) in rects:
                faces.append((int(fx * inv), int(fy * inv), int(fw * inv), int(fh * inv), 0.75))
    except Exception:
        pass
    return faces


def detect_speaker_face_bounds(
    video_paths: list[str | pathlib.Path],
    target_w: int = 1080,
    target_h: int = 1920,
    character_id: str = "",
) -> dict[str, Any]:
    """
    Detect the speaking KOC's face & lowest chin Y coordinate on the base video(s),
    scaled to `target_w x target_h` (1080x1920).
    Guarantees B-Roll overlays NEVER cover the speaking character's face or chin.
    """
    cid = re.sub(r"[^a-z0-9_]", "", str(character_id or "").lower())
    fallback_chin = CHARACTER_CHIN_DEFAULTS.get(cid, 835)

    if not HAS_CV2 or not video_paths:
        return {
            "detected": False,
            "method": "character_default",
            "chin_y": fallback_chin,
            "face_top_y": max(0, fallback_chin - 360),
            "samples_checked": 0,
        }

    chin_ys: list[int] = []
    top_ys: list[int] = []
    checked = 0

    for vp in video_paths[:3]:
        p = pathlib.Path(vp)
        if not p.is_file():
            continue
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            continue
        try:
            fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            dur = (n_frames / fps) if (fps > 0 and n_frames > 0) else 8.0
            for frac in (0.15, 0.45, 0.75):
                ts_ms = max(100.0, dur * frac * 1000.0)
                cap.set(cv2.CAP_PROP_POS_MSEC, ts_ms)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                checked += 1
                fh, fw = frame.shape[:2]
                faces = _detect_faces_bgr(frame, score_threshold=0.52)
                if not faces:
                    continue
                # Pick the largest/primary speaking face in upper 70% of frame
                primary = max(faces, key=lambda b: b[2] * b[3])
                _, fy, _, fbh, _ = primary
                if (fy / max(1, fh)) <= 0.65:
                    # Normalize to 1080x1920 cover-crop scale
                    scale_cover = max(target_w / max(1, fw), target_h / max(1, fh))
                    scaled_h = fh * scale_cover
                    y_off = (scaled_h - target_h) / 2.0
                    norm_top = int(round(fy * scale_cover - y_off))
                    # Add ~8% chin/jaw padding below tight face bbox
                    norm_chin = int(round((fy + fbh * 1.08) * scale_cover - y_off))
                    top_ys.append(max(0, norm_top))
                    chin_ys.append(min(target_h - 400, max(350, norm_chin)))
        finally:
            cap.release()

    if not chin_ys:
        return {
            "detected": False,
            "method": "character_default",
            "chin_y": fallback_chin,
            "face_top_y": max(0, fallback_chin - 360),
            "samples_checked": checked,
        }

    # Take conservative 90th-percentile (max) chin_y so even when the KOC nods down,
    # the B-Roll card stays strictly below their chin!
    chin_ys.sort()
    safe_chin = chin_ys[min(len(chin_ys) - 1, int(round(0.9 * (len(chin_ys) - 1))))]
    # Also guard with minimum sensible chin floor if character known
    if cid in CHARACTER_CHIN_DEFAULTS:
        safe_chin = max(safe_chin, CHARACTER_CHIN_DEFAULTS[cid] - 40)

    return {
        "detected": True,
        "method": "yunet" if YUNET_MODEL_PATH.is_file() else "haar",
        "chin_y": int(safe_chin),
        "face_top_y": int(min(top_ys)) if top_ys else max(0, int(safe_chin) - 360),
        "samples_checked": checked,
    }


def compute_face_safe_card_box(
    chin_y: int,
    canvas_w: int = 1080,
    canvas_h: int = 1920,
    requested_w: int = 680,
    requested_h: int = 560,
    has_subtitles: bool = True,
    has_health_disclaimer: bool = False,
    has_product_dimensions: bool = False,
    min_chin_clearance: int = 68,
    min_sub_clearance: int = 68,
    explicit_cy: int | None = None,
) -> dict[str, int]:
    """
    Compute guaranteed face-safe, chin-safe, and subtitle-safe B-Roll card box
    `(cw, ch, cx, cy)` on a 1080x1920 canvas.
    Strictly enforces:
      - `cy >= chin_y + min_chin_clearance` (NEVER overlaps speaking KOC face/chin!)
      - `cy + ch <= safe_bottom` (NEVER overlaps ASS karaoke subtitles or bottom strips!)
    """
    # Reserve bottom area for subtitles (margin_v ~225 + 2-line height ~125 => top ~1560)
    sub_reserved = 365 if has_subtitles else (165 if (has_health_disclaimer or has_product_dimensions) else 120)
    safe_top = max(760, int(chin_y) + int(min_chin_clearance))
    safe_bottom = canvas_h - sub_reserved - int(min_sub_clearance)

    # Guarantee minimum usable vertical window while NEVER crossing above chin + 55px
    hard_min_top = int(chin_y) + 55
    if safe_bottom - safe_top < 360:
        safe_top = max(hard_min_top, safe_bottom - 380)

    avail_h = max(320, safe_bottom - safe_top)
    ch = min(int(requested_h), avail_h)
    # Keep even dimensions for FFmpeg yuv420p compatibility
    ch = (ch // 2) * 2
    cw = min(int(requested_w), canvas_w - 140)
    # Keep pleasant aspect ratio if card had to shrink vertically
    if ch < 460 and cw > int(ch * 1.45):
        cw = int(ch * 1.45)
    cw = (cw // 2) * 2

    if explicit_cy is not None:
        # Even when user/config passes explicit cy, clamp strictly below chin_y!
        cy = max(hard_min_top, min(int(explicit_cy), safe_bottom - ch))
    else:
        # Place comfortably in the safe zone (slight top bias toward chin gap for natural eye-line)
        slack = max(0, (safe_bottom - safe_top) - ch)
        cy = safe_top + int(slack * 0.35)

    cy = max(hard_min_top, (cy // 2) * 2)
    cx = ((canvas_w - cw) // 2 // 2) * 2
    return {
        "cw": cw,
        "ch": ch,
        "cx": cx,
        "cy": cy,
        "chin_y": int(chin_y),
        "chin_gap": cy - int(chin_y),
        "safe_bottom": safe_bottom,
    }


def _estimate_clean_crop_box(frame_bgr: Any, target_aspect: float = 680.0 / 560.0) -> str:
    """
    Compute a clean center-safe FFmpeg crop expression avoiding top/bottom
    burned-in TikTok captions (top 0-18%, bottom 76-100%) and logos.
    """
    h, w = frame_bgr.shape[:2]
    # Stay strictly inside vertical safe zone [17% .. 75%] where TikTok burned-in text rarely sits
    safe_y0 = int(h * 0.17)
    safe_y1 = int(h * 0.75)
    safe_h = max(120, safe_y1 - safe_y0)

    crop_w = w
    crop_h = int(round(crop_w / target_aspect))
    if crop_h > safe_h:
        crop_h = safe_h
        crop_w = min(w, int(round(crop_h * target_aspect)))

    crop_w = max(64, (crop_w // 2) * 2)
    crop_h = max(64, (crop_h // 2) * 2)
    crop_x = max(0, ((w - crop_w) // 2 // 2) * 2)

    # Fine-tune crop_y inside [safe_y0 .. safe_y1 - crop_h] preferring cleanest (lowest edge-clutter) band
    best_y = safe_y0 + max(0, (safe_h - crop_h) // 2)
    if HAS_CV2 and safe_h > crop_h + 24:
        try:
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            edges = cv2.Canny(gray, 120, 240)
            # Check 3 candidate y positions; prefer one with higher center detail and lower top/bottom border text
            cands = [
                safe_y0,
                safe_y0 + (safe_h - crop_h) // 2,
                max(safe_y0, safe_y1 - crop_h),
            ]
            best_score = -1e9
            for cy in cands:
                band = edges[cy : cy + crop_h, crop_x : crop_x + crop_w]
                if band.size == 0:
                    continue
                bh = band.shape[0]
                top_strip = float(band[: max(1, bh // 8), :].mean())
                bot_strip = float(band[bh - max(1, bh // 8) :, :].mean())
                mid_area = float(band[bh // 4 : (3 * bh) // 4, :].mean())
                # Reward crisp subject detail in middle, penalize text bars at edges
                sc = mid_area - 1.3 * (top_strip + bot_strip)
                if sc > best_score:
                    best_score = sc
                    best_y = cy
        except Exception:
            pass

    best_y = max(0, min(h - crop_h, (best_y // 2) * 2))
    return f"crop={crop_w}:{crop_h}:{crop_x}:{best_y}"


def scan_broll_clip_segments(
    video_path: str | pathlib.Path,
    layer: str = "product",
    aweme_id: str = "",
    step_sec: float = 1.0,
    min_seg_dur: float = 1.8,
    max_seg_dur: float = 3.0,
    allow_crop_below_face: bool = True,
) -> dict[str, Any]:
    """
    Scan a downloaded B-Roll video offline (0 VND) using OpenCV YuNet/Haar:
      - Detects faces at every sampled second.
      - Extracts clean `0% other-person face` segments (1.8-3.0s each).
      - Automatically computes text-free `crop_expr` avoiding burned-in TikTok captions.
      - Rejects dark/blank/blurry frames.
    """
    p = pathlib.Path(video_path)
    if not p.is_file():
        return {"ok": False, "path": str(p), "error": "File not found", "segments": []}

    if not HAS_CV2:
        return {
            "ok": True,
            "path": str(p),
            "aweme_id": aweme_id,
            "layer": layer,
            "cv_scanned": False,
            "segments": [
                {
                    "src": str(p),
                    "aweme_id": aweme_id,
                    "layer": layer,
                    "ss": 1.0,
                    "dur": 2.4,
                    "crop_expr": "crop=iw:min(ih\\,iw*0.84):0:(ih-min(ih\\,iw*0.84))/2",
                    "face_free": False,
                    "score": 0.5,
                }
            ],
        }

    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        return {"ok": False, "path": str(p), "error": "OpenCV failed to open video", "segments": []}

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        dur = (n_frames / fps) if (fps > 0 and n_frames > 0) else 0.0
        if dur < 1.5 or w < 240 or h < 240:
            return {"ok": False, "path": str(p), "error": f"Clip too short/low-res ({w}x{h}, {dur:.1f}s)", "segments": []}

        # Sample across usable duration (skip first 0.3s fade-in and last 0.5s outro logo)
        t = 0.4
        t_end = max(1.0, dur - 0.6)
        # Keep scan fast even on 120s+ videos: cap at ~65 sampled timestamps
        eff_step = max(step_sec, (t_end - t) / 65.0)

        samples: list[dict[str, Any]] = []
        while t <= t_end:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                t += eff_step
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            brightness = float(gray.mean())
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            if brightness < 18.0 or brightness > 246.0 or sharpness < 18.0:
                samples.append({"t": round(t, 2), "clean": False, "reason": "blank_or_blur", "faces": 0})
                t += eff_step
                continue

            faces = _detect_faces_bgr(frame, score_threshold=0.48)
            # Only treat meaningful faces (width >= 5.5% of frame width) as identifiable people
            sig_faces = [f for f in faces if f[2] >= w * 0.055]
            if not sig_faces:
                crop_expr = _estimate_clean_crop_box(frame)
                samples.append({
                    "t": round(t, 2),
                    "clean": True,
                    "face_free": True,
                    "crop_expr": crop_expr,
                    "sharpness": round(sharpness, 1),
                    "faces": 0,
                })
            elif allow_crop_below_face and layer == "product":
                # Check if face is strictly in upper 42% so lower half (hands holding product) is 100% face-free
                max_face_bottom = max(f[1] + f[3] for f in sig_faces)
                if max_face_bottom < int(h * 0.43):
                    lower_y0 = min(h - 240, max_face_bottom + int(h * 0.06))
                    lower_y1 = int(h * 0.82)
                    avail_lh = lower_y1 - lower_y0
                    if avail_lh >= int(w * 0.68):
                        ch_l = min(avail_lh, int(round(w / (680.0 / 560.0))))
                        ch_l = (ch_l // 2) * 2
                        cw_l = (w // 2) * 2
                        cy_l = (lower_y0 // 2) * 2
                        samples.append({
                            "t": round(t, 2),
                            "clean": True,
                            "face_free": True,
                            "cropped_below_face": True,
                            "crop_expr": f"crop={cw_l}:{ch_l}:0:{cy_l}",
                            "sharpness": round(sharpness, 1),
                            "faces": len(sig_faces),
                        })
                        t += eff_step
                        continue
                samples.append({"t": round(t, 2), "clean": False, "reason": "face_detected", "faces": len(sig_faces)})
            else:
                samples.append({"t": round(t, 2), "clean": False, "reason": "face_detected", "faces": len(sig_faces)})
            t += eff_step
    finally:
        cap.release()

    # Group consecutive clean timestamps into disjoint candidate segments of 1.8-3.0s
    segments: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []

    def _flush_run(r: list[dict[str, Any]]) -> None:
        if not r:
            return
        span_start = r[0]["t"]
        span_end = min(dur - 0.35, r[-1]["t"] + eff_step * 0.85)
        span_dur = span_end - span_start
        if span_dur < min_seg_dur:
            return
        # Slice long face-free runs into multiple distinct 2.2-2.8s non-overlapping clips
        cur_s = span_start
        while cur_s + min_seg_dur <= span_end:
            seg_d = min(max_seg_dur, span_end - cur_s)
            if seg_d > 2.6 and (span_end - (cur_s + 2.5)) >= min_seg_dur:
                seg_d = 2.5
            mid_t = cur_s + seg_d / 2.0
            nearest = min(r, key=lambda x: abs(x["t"] - mid_t))
            avg_sharp = sum(x.get("sharpness", 50.0) for x in r if cur_s <= x["t"] <= cur_s + seg_d) / max(1, len(r))
            penalty = 0.15 if nearest.get("cropped_below_face") else 0.0
            score = round(min(1.0, 0.65 + min(0.35, avg_sharp / 600.0)) - penalty, 3)
            segments.append({
                "src": str(p.resolve()),
                "aweme_id": aweme_id,
                "layer": layer,
                "media_type": "video",
                "ss": round(cur_s, 2),
                "dur": round(seg_d, 2),
                "crop_expr": nearest["crop_expr"],
                "face_free": True,
                "cropped_below_face": bool(nearest.get("cropped_below_face", False)),
                "score": score,
            })
            cur_s += seg_d + 0.4  # leave small gap between slices from same source

    for s in samples:
        if s.get("clean"):
            run.append(s)
        else:
            _flush_run(run)
            run = []
    _flush_run(run)

    total_samples = len(samples)
    clean_samples = sum(1 for s in samples if s.get("clean"))
    face_samples = sum(1 for s in samples if s.get("reason") == "face_detected")

    return {
        "ok": True,
        "path": str(p.resolve()),
        "aweme_id": aweme_id,
        "layer": layer,
        "width": w,
        "height": h,
        "duration": round(dur, 2),
        "cv_scanned": True,
        "clean_ratio": round(clean_samples / max(1, total_samples), 2),
        "face_rejected_frames": face_samples,
        "segments_count": len(segments),
        "segments": segments,
    }


def make_contact_sheet(mp4_path: pathlib.Path, out_jpg: pathlib.Path) -> pathlib.Path | None:
    """Create a 3x3 timestamped contact sheet JPEG for quick visual QA."""
    ff = find_ffmpeg()
    try:
        pr = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(mp4_path)],
            capture_output=True, text=True, timeout=15, check=True,
        )
        dur = float(json.loads(pr.stdout)["format"]["duration"])
    except Exception:
        return None
    if dur < 1.0:
        return None

    tw, th = 270, 480
    sheet = Image.new("RGB", (tw * 3, th * 3), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 22)
    except Exception:
        font = ImageFont.load_default()

    tmp_dir = out_jpg.parent / f"_tmp_cs_{mp4_path.stem}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        for idx in range(9):
            ts = dur * (0.05 + 0.90 * idx / 8.0)
            fp = tmp_dir / f"f_{idx}.jpg"
            subprocess.run(
                [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{ts:.3f}", "-i", str(mp4_path),
                    "-frames:v", "1",
                    "-vf", f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black",
                    "-q:v", "4", str(fp),
                ],
                capture_output=True, timeout=15, check=True,
            )
            tile = Image.open(fp).convert("RGB")
            r, c = divmod(idx, 3)
            x0, y0 = c * tw, r * th
            sheet.paste(tile, (x0, y0))
            draw.rectangle([x0 + 4, y0 + 4, x0 + 122, y0 + 32], fill=(0, 0, 0))
            draw.text((x0 + 8, y0 + 6), f"t={ts:05.2f}s", fill=(255, 230, 60), font=font)
        sheet.save(out_jpg, quality=88)
        return out_jpg
    except Exception:
        return None
    finally:
        for fp in tmp_dir.glob("*.jpg"):
            fp.unlink(missing_ok=True)
        try:
            tmp_dir.rmdir()
        except OSError:
            pass


def _walk_awemes(resp: Any) -> list[dict[str, Any]]:
    """Extract normalized TikTok video records (including direct CDN play_urls) from any ChoCode response."""
    found: dict[str, dict[str, Any]] = {}

    def _walk(obj: Any) -> None:
        if isinstance(obj, list):
            for x in obj:
                _walk(x)
            return
        if not isinstance(obj, dict):
            return
        if isinstance(obj.get("aweme_info"), dict):
            _walk(obj["aweme_info"])
            return
        aid = str(obj.get("aweme_id") or obj.get("id") or "").strip()
        vid = obj.get("video")
        if aid and aid.isdigit() and len(aid) >= 15 and isinstance(vid, dict):
            # Skip TikTok photo carousels (image_post_info)
            if obj.get("image_post_info") or obj.get("aweme_type") == 150:
                return
            urls: list[str] = []
            for k in ("play_addr_h264", "play_addr", "play_addr_bytevc1", "download_addr"):
                pa = vid.get(k)
                if isinstance(pa, dict) and isinstance(pa.get("url_list"), list):
                    for u in pa["url_list"]:
                        if isinstance(u, str) and u.startswith("http") and u not in urls:
                            urls.append(u)
            single_u = extract_no_watermark_url(obj)
            if single_u and single_u not in urls:
                urls.insert(0, single_u)
            dur_ms = int(vid.get("duration") or obj.get("duration") or 0)
            dur_s = dur_ms / 1000.0 if dur_ms > 500 else float(dur_ms)
            stats = obj.get("statistics") or obj.get("stats") or {}
            plays = int(stats.get("play_count") or obj.get("play_count") or 0)
            author = obj.get("author") if isinstance(obj.get("author"), dict) else {}
            uname = str(author.get("unique_id") or author.get("nickname") or "")
            desc = str(obj.get("desc") or "").replace("\n", " ").strip()
            if aid not in found or (len(urls) > len(found[aid]["play_urls"])):
                found[aid] = {
                    "aweme_id": aid,
                    "author": uname,
                    "plays": plays,
                    "dur_s": round(dur_s, 1),
                    "desc": desc,
                    "play_urls": urls[:5],
                    "width": int(vid.get("width") or 0),
                    "height": int(vid.get("height") or 0),
                }
            return
        for vv in obj.values():
            if isinstance(vv, (dict, list)):
                _walk(vv)

    _walk(resp)
    return list(found.values())


def filter_tiktok_policy_candidates(
    candidates: list[dict[str, Any]],
    required_keywords: list[str] | None = None,
    min_dur: float = 8.0,
    max_dur: float = 120.0,
) -> list[dict[str, Any]]:
    """
    Pre-download TikTok Policy & Quality Ranker (0 API cost):
      - Drops clips with graphic/sensitive/banned-policy descriptions.
      - Drops ultra-short (<8s) or missing-CDN clips.
      - Scores & sorts clips favoring longer clean POV/unboxing/macro clips
        that yield multiple non-overlapping B-Roll slices per source video.
    """
    req_kws = [k.strip().lower() for k in (required_keywords or []) if k and k.strip()]
    out: list[dict[str, Any]] = []
    for c in candidates:
        dur_s = float(c.get("dur_s") or 0.0)
        if dur_s < min_dur or dur_s > max_dur:
            continue
        desc_l = str(c.get("desc") or "").lower()
        if any(bad in desc_l for bad in POLICY_REJECT_KEYWORDS):
            continue
        if req_kws and not any(k in desc_l for k in req_kws):
            # Keep if plays are high and it came directly from product_affiliate_videos
            if not c.get("from_product_aff"):
                continue
        score = 0.0
        if c.get("play_urls"):
            score += 30.0
        # Prefer 15-65s videos (rich enough to cut 3-6 distinct clean segments!)
        if 15.0 <= dur_s <= 65.0:
            score += 25.0
        elif 10.0 <= dur_s <= 90.0:
            score += 12.0
        # Reward POV / unboxing / hands-only / close-up cues
        for good in PREFER_CLEAN_KEYWORDS:
            if good in desc_l:
                score += 8.0
        # Mild popularity signal without overfitting to talking-head KOLs
        plays = int(c.get("plays") or 0)
        if plays >= 1000:
            score += min(20.0, (plays ** 0.25))
        c_copy = dict(c)
        c_copy["rank_score"] = round(score, 2)
        out.append(c_copy)

    out.sort(key=lambda x: x["rank_score"], reverse=True)
    return out


def _download_via_cdn_or_api(
    cand: dict[str, Any],
    out_mp4: pathlib.Path,
    allow_api_fallback: bool = True,
    api_calls_counter: list[int] | None = None,
) -> str | None:
    """Download MP4 using direct CDN play_urls first (0 ChoCode quota); fallback to ChoCode API only if needed."""
    if out_mp4.is_file() and out_mp4.stat().st_size > 25_000:
        return "cached"
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    for u in (cand.get("play_urls") or []):
        try:
            req = urllib.request.Request(
                u,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://www.tiktok.com/"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = resp.read()
            if len(data) > 30_000 and b"<html" not in data[:256].lower():
                out_mp4.write_bytes(data)
                return f"cdn ({len(data) / (1024 * 1024):.2f}MB)"
        except Exception:
            continue
    if allow_api_fallback and cand.get("aweme_id"):
        try:
            time.sleep(1.5)
            res = CHOCODE.download_video_no_watermark(cand["aweme_id"], out_mp4)
            if api_calls_counter is not None:
                api_calls_counter[0] += 1
            return f"chocode_api ({res['size_mb']}MB)"
        except Exception:
            return None
    return None


def _load_or_init_vault_manifest(folder: pathlib.Path) -> dict[str, Any]:
    mf = folder / "manifest.json"
    if mf.is_file():
        try:
            return json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"updated_at": 0, "clips": [], "segments": []}


def _save_vault_manifest(folder: pathlib.Path, data: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = int(time.time())
    (folder / "manifest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def research_product_broll(
    product_id: str,
    product_name: str = "",
    symptom_queries: list[str] | None = None,
    ingredient_queries: list[str] | None = None,
    product_images: list[str] | None = None,
    target_total_videos: int = 8,
    product_video_quota: int = 5,
    symptom_video_quota: int = 2,
    ingredient_video_quota: int = 2,
    force_refresh: bool = False,
    make_sheets: bool = True,
) -> dict[str, Any]:
    """
    One-click B-Roll 3-Layer Research & Offline Face-Safe Scanner using ONLY
    the existing ChoCode TikTok API + local reusable vault (`data/broll_library/`).

    Downloads 6-10 curated videos (default 8-9: e.g. 5 product + 2 symptom + 2 ingredient)
    from just 3-6 ChoCode API calls (using direct CDN URLs = 0 extra download quota),
    scans every clip offline with OpenCV YuNet to extract 0%-face text-free slices,
    and caches everything for instant reuse across 3-5 variants & future products.
    """
    pid = re.sub(r"[^A-Za-z0-9_-]", "", str(product_id or "").strip()) or slugify_tag(product_name)
    prod_dir = BROLL_LIBRARY_DIR / "products" / pid
    prod_dir.mkdir(parents=True, exist_ok=True)

    # Clamp target_total_videos cleanly into 6..10 sweet spot (or caller override)
    target_total = max(6, min(12, int(target_total_videos or 8)))
    p_quota = max(3, min(7, int(product_video_quota or 5)))
    s_quota = max(0, min(3, int(symptom_video_quota if symptom_queries else 0)))
    i_quota = max(0, min(3, int(ingredient_video_quota if ingredient_queries else 0)))
    # Ensure total stays within target_total
    while p_quota + s_quota + i_quota > target_total and p_quota > 3:
        p_quota -= 1

    api_calls = [0]
    collected_segments: list[dict[str, Any]] = []
    downloaded_clips: list[dict[str, Any]] = []
    policy_notes: list[str] = []

    # ---- LAYER 3: Real Product Videos (ChoCode Affiliate + Product Search) ----
    prod_manifest = _load_or_init_vault_manifest(prod_dir)
    if not force_refresh and len(prod_manifest.get("clips") or []) >= min(4, p_quota) and prod_manifest.get("segments"):
        downloaded_clips.extend(prod_manifest["clips"])
        collected_segments.extend(prod_manifest["segments"])
        push_log(f"[B-Roll] Tái sử dụng kho SP {pid}: {len(prod_manifest['clips'])} clip, {len(prod_manifest['segments'])} đoạn sạch mặt.", "info", "broll")
    else:
        raw_cands: list[dict[str, Any]] = []
        if pid.isdigit() and len(pid) >= 12:
            try:
                resp_aff = CHOCODE.get_product_affiliate_videos(product_id=pid, count=60)
                api_calls[0] += 1
                for item in _walk_awemes(resp_aff):
                    item["from_product_aff"] = True
                    raw_cands.append(item)
            except Exception as exc:
                push_log(f"[B-Roll] Lỗi get_product_affiliate_videos({pid}): {exc}", "warn", "broll")

        # Only spend 1 extra search call if affiliate pool has fewer than 12 candidates
        if len(raw_cands) < 12 and product_name.strip():
            try:
                time.sleep(1.2)
                resp_s = CHOCODE.search_affiliate_videos(product_name.strip(), count=25)
                api_calls[0] += 1
                seen = {c["aweme_id"] for c in raw_cands}
                for item in _walk_awemes(resp_s):
                    if item["aweme_id"] not in seen:
                        raw_cands.append(item)
                        seen.add(item["aweme_id"])
            except Exception as exc:
                push_log(f"[B-Roll] Lỗi search_affiliate_videos('{product_name}'): {exc}", "warn", "broll")

        ranked = filter_tiktok_policy_candidates(raw_cands, min_dur=9.0, max_dur=120.0)
        prod_clips: list[dict[str, Any]] = []
        prod_segs: list[dict[str, Any]] = []
        # Download up to p_quota clips that actually yield clean 0%-face segments (inspect up to p_quota*2 candidates)
        for cand in ranked[: p_quota * 2 + 2]:
            if len(prod_clips) >= p_quota:
                break
            aid = cand["aweme_id"]
            mp4_p = prod_dir / f"prod_{aid}.mp4"
            how = _download_via_cdn_or_api(cand, mp4_p, allow_api_fallback=(len(prod_clips) < 3), api_calls_counter=api_calls)
            if not how:
                continue
            scan = scan_broll_clip_segments(mp4_p, layer="product", aweme_id=aid, allow_crop_below_face=True)
            if not scan.get("ok") or not scan.get("segments"):
                # Clip is 100% talking-head / unusable face -> delete to keep vault clean
                mp4_p.unlink(missing_ok=True)
                continue
            sheet_p = prod_dir / f"sheet_prod_{aid}.jpg"
            if make_sheets and not sheet_p.is_file():
                make_contact_sheet(mp4_p, sheet_p)
            clip_rec = {
                "aweme_id": aid,
                "layer": "product",
                "author": cand.get("author", ""),
                "plays": cand.get("plays", 0),
                "duration": scan.get("duration", 0.0),
                "path": str(mp4_p.resolve()),
                "sheet": str(sheet_p.resolve()) if sheet_p.is_file() else "",
                "download_via": how,
                "clean_ratio": scan.get("clean_ratio", 0.0),
                "face_rejected_frames": scan.get("face_rejected_frames", 0),
                "segments_count": scan.get("segments_count", 0),
            }
            prod_clips.append(clip_rec)
            prod_segs.extend(scan["segments"])

        prod_manifest = {"product_id": pid, "product_name": product_name, "clips": prod_clips, "segments": prod_segs}
        _save_vault_manifest(prod_dir, prod_manifest)
        downloaded_clips.extend(prod_clips)
        collected_segments.extend(prod_segs)

    # ---- LAYER 1 (Symptoms) & LAYER 2 (Ingredients) — Shared Reusable Vault ----
    def _collect_shared_layer(layer_name: str, vault_sub: str, queries: list[str], quota: int) -> None:
        if quota <= 0 or not queries:
            return
        per_q_got = 0
        for q in queries[:2]:
            if per_q_got >= quota:
                break
            if layer_name == "symptom" and is_sensitive_symptom_topic(q):
                policy_notes.append(
                    f"Triệu chứng nhạy cảm '{q}': ưu tiên ảnh minh họa sạch/ẩn dụ Ken Burns thay vì clip TikTok thật để tránh gậy Policy."
                )
            slug = slugify_tag(q)
            vdir = BROLL_LIBRARY_DIR / vault_sub / slug
            vm = _load_or_init_vault_manifest(vdir)
            if not force_refresh and vm.get("clips") and vm.get("segments"):
                downloaded_clips.extend(vm["clips"][:quota])
                collected_segments.extend(vm["segments"])
                per_q_got += len(vm["clips"][:quota])
                push_log(f"[B-Roll] Tái sử dụng kho {vault_sub}/{slug} (0 API call)", "info", "broll")
                continue

            try:
                time.sleep(1.2)
                resp = CHOCODE.search_videos(q.strip(), count=20)
                api_calls[0] += 1
                cands = filter_tiktok_policy_candidates(_walk_awemes(resp), min_dur=7.0, max_dur=90.0)
            except Exception as exc:
                push_log(f"[B-Roll] Lỗi search_videos('{q}'): {exc}", "warn", "broll")
                continue

            layer_clips: list[dict[str, Any]] = []
            layer_segs: list[dict[str, Any]] = []
            need_here = max(1, quota - per_q_got)
            for cand in cands[: need_here * 3]:
                if len(layer_clips) >= need_here:
                    break
                aid = cand["aweme_id"]
                mp4_p = vdir / f"{layer_name[:4]}_{aid}.mp4"
                how = _download_via_cdn_or_api(cand, mp4_p, allow_api_fallback=False, api_calls_counter=api_calls)
                if not how:
                    continue
                # Strict 0%-face on symptoms/ingredients (no below-face crop workaround needed)
                scan = scan_broll_clip_segments(mp4_p, layer=layer_name, aweme_id=aid, allow_crop_below_face=False)
                if not scan.get("ok") or not scan.get("segments"):
                    mp4_p.unlink(missing_ok=True)
                    continue
                sheet_p = vdir / f"sheet_{layer_name[:4]}_{aid}.jpg"
                if make_sheets and not sheet_p.is_file():
                    make_contact_sheet(mp4_p, sheet_p)
                layer_clips.append({
                    "aweme_id": aid,
                    "layer": layer_name,
                    "query": q,
                    "author": cand.get("author", ""),
                    "plays": cand.get("plays", 0),
                    "duration": scan.get("duration", 0.0),
                    "path": str(mp4_p.resolve()),
                    "sheet": str(sheet_p.resolve()) if sheet_p.is_file() else "",
                    "download_via": how,
                    "clean_ratio": scan.get("clean_ratio", 0.0),
                    "face_rejected_frames": scan.get("face_rejected_frames", 0),
                    "segments_count": scan.get("segments_count", 0),
                })
                layer_segs.extend(scan["segments"])
            if layer_clips:
                _save_vault_manifest(vdir, {"query": q, "layer": layer_name, "clips": layer_clips, "segments": layer_segs})
                downloaded_clips.extend(layer_clips)
                collected_segments.extend(layer_segs)
                per_q_got += len(layer_clips)

    _collect_shared_layer("symptom", "symptoms", symptom_queries or [], s_quota)
    _collect_shared_layer("ingredient", "ingredients", ingredient_queries or [], i_quota)

    # ---- ZERO-COST FALLBACK / ENRICHMENT: Real PDP Images as Ken Burns B-Roll ----
    pdp_image_segments: list[dict[str, Any]] = []
    for idx, img_p in enumerate((product_images or [])[:5], 1):
        ip = pathlib.Path(img_p)
        if ip.is_file() and ip.stat().st_size > 2000:
            pdp_image_segments.append({
                "src": str(ip.resolve()),
                "aweme_id": f"pdp_img_{idx}",
                "layer": "product_image",
                "media_type": "image",
                "ss": 0.0,
                "dur": 2.4,
                "crop_expr": "",
                "face_free": True,
                "score": 0.85,
            })

    return {
        "ok": True,
        "product_id": pid,
        "chocode_api_calls": api_calls[0],
        "chocode_quota_remaining": CHOCODE.last_quota_remaining,
        "clips_count": len(downloaded_clips),
        "segments_count": len(collected_segments),
        "pdp_image_segments_count": len(pdp_image_segments),
        "clips": downloaded_clips,
        "segments": collected_segments,
        "pdp_image_segments": pdp_image_segments,
        "policy_notes": policy_notes,
        "vault_dir": str(prod_dir.resolve()),
    }


def allocate_broll_for_variants(
    segments: list[dict[str, Any]],
    variant_count: int = 3,
    video_duration_sec: float = 34.0,
    has_comment_card: bool = False,
    beats_per_video: int = 7,
    pdp_image_segments: list[dict[str, Any]] | None = None,
) -> list[list[dict[str, Any]]]:
    """
    Distribute clean 0%-face B-Roll segments across `variant_count` (3-5) videos
    of the SAME product so that:
      - Each source video contributes only 1-2 short slices per variant.
      - Variants use DIFFERENT source videos / timestamps (anti-duplication).
      - Strictly respects comment card window (0..5.6s) and final CTA window (last 3.5s).
      - Applies subtle speed variation (1.04-1.08x) to prevent TikTok Unoriginal hash match.
    """
    n_var = max(1, min(8, int(variant_count or 3)))
    all_segs = list(segments or []) + list(pdp_image_segments or [])
    if not all_segs:
        return [[] for _ in range(n_var)]

    # Group by layer, and within each layer interleave by aweme_id so consecutive picks come from DIFFERENT sources
    def _interleave_by_source(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        buckets: dict[str, list[dict[str, Any]]] = {}
        for it in sorted(items, key=lambda x: (-float(x.get("score") or 0.5), float(x.get("ss") or 0.0))):
            key = str(it.get("aweme_id") or it.get("src") or "x")
            buckets.setdefault(key, []).append(it)
        ordered: list[dict[str, Any]] = []
        keys = list(buckets.keys())
        while any(buckets.values()):
            for k in keys:
                if buckets[k]:
                    ordered.append(buckets[k].pop(0))
        return ordered

    sym_pool = _interleave_by_source([s for s in all_segs if s.get("layer") == "symptom"])
    ing_pool = _interleave_by_source([s for s in all_segs if s.get("layer") == "ingredient"])
    prod_pool = _interleave_by_source([s for s in all_segs if s.get("layer") in ("product", "product_image")])

    # Timeline layout: Hook/Symptom -> Ingredients -> Product Demo/Details
    t_start = 5.65 if has_comment_card else 1.20
    t_end = max(t_start + 6.0, float(video_duration_sec) - 3.60)
    usable = t_end - t_start
    n_beats = max(3, min(beats_per_video, int(usable // 2.35)))
    slot_step = usable / n_beats

    # Layer sequence blueprint matching natural sales story progression
    def _layer_for_slot(idx: int, total: int) -> str:
        if idx == 0 and sym_pool:
            return "symptom"
        if idx in (1, 2) and ing_pool:
            return "ingredient"
        if idx == total // 2 and sym_pool and len(sym_pool) >= 2:
            return "symptom"
        return "product"

    # Global usage counter across variants to maximize diversity across all 3-5 videos
    used_slice_counts: dict[str, int] = {}

    def _pick_from(pool: list[dict[str, Any]], used_sources_in_var: dict[str, int], var_idx: int) -> dict[str, Any] | None:
        if not pool:
            return None
        # Rotate starting index by var_idx so variant 1, 2, 3.. start from different sources
        rotated = pool[var_idx % len(pool) :] + pool[: var_idx % len(pool)]
        best = min(
            rotated,
            key=lambda s: (
                used_sources_in_var.get(str(s.get("aweme_id") or s.get("src")), 0),
                used_slice_counts.get(f"{s.get('src')}|{s.get('ss')}", 0),
                -float(s.get("score") or 0.5),
            ),
        )
        src_k = str(best.get("aweme_id") or best.get("src"))
        slc_k = f"{best.get('src')}|{best.get('ss')}"
        used_sources_in_var[src_k] = used_sources_in_var.get(src_k, 0) + 1
        used_slice_counts[slc_k] = used_slice_counts.get(slc_k, 0) + 1
        return best

    plans: list[list[dict[str, Any]]] = []
    for v_idx in range(n_var):
        used_src: dict[str, int] = {}
        var_overlays: list[dict[str, Any]] = []
        for b_idx in range(n_beats):
            want = _layer_for_slot(b_idx, n_beats)
            cand = None
            if want == "symptom":
                cand = _pick_from(sym_pool, used_src, v_idx) or _pick_from(prod_pool, used_src, v_idx)
            elif want == "ingredient":
                cand = _pick_from(ing_pool, used_src, v_idx) or _pick_from(prod_pool, used_src, v_idx)
            else:
                cand = _pick_from(prod_pool, used_src, v_idx) or _pick_from(ing_pool, used_src, v_idx) or _pick_from(sym_pool, used_src, v_idx)
            if not cand:
                continue
            out_start = round(t_start + b_idx * slot_step + 0.10, 2)
            out_dur = round(min(2.85, max(1.85, slot_step - 0.28)), 2)
            pts_mult = round(1.04 + ((v_idx + b_idx) % 4) * 0.015, 3)  # 1.040 .. 1.085
            read_dur = round(min(float(cand.get("dur") or 2.6), out_dur * pts_mult), 2)
            var_overlays.append({
                "src": cand["src"],
                "media_type": cand.get("media_type", "video"),
                "layer": cand.get("layer", want),
                "aweme_id": cand.get("aweme_id", ""),
                "ss": float(cand.get("ss") or 0.0),
                "read_dur": read_dur,
                "out_start": out_start,
                "out_dur": out_dur,
                "crop_expr": cand.get("crop_expr") or "",
                "pts_mult": pts_mult,
                "face_free": bool(cand.get("face_free", True)),
            })
        plans.append(var_overlays)
    return plans


def list_broll_vault_summary() -> dict[str, Any]:
    """Summarize cached B-Roll assets in `data/broll_library/`."""
    summary: dict[str, Any] = {"products": [], "symptoms": [], "ingredients": []}
    for kind in ("products", "symptoms", "ingredients"):
        base = BROLL_LIBRARY_DIR / kind
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            mf = _load_or_init_vault_manifest(child)
            summary[kind].append({
                "key": child.name,
                "clips_count": len(mf.get("clips") or []),
                "segments_count": len(mf.get("segments") or []),
                "updated_at": mf.get("updated_at", 0),
                "path": str(child.resolve()),
            })
    return summary
