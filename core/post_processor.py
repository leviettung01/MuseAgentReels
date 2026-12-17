import array
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Any

_SEEDVC_LOCK = threading.Lock()

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import detect_gpu_encoder, find_ffmpeg, find_ffprobe, load_settings, numbers_to_vietnamese_words, push_log
from .template_registry import REGISTRY

POWER_KEYWORDS = {
    "XƯỞNG", "GIỎ", "HÀNG", "MIỄN", "PHÍ", "SHIP", "SỐC", "NGAY", "COMBO",
    "TẶNG", "GIẢM", "TRỢ", "GIÁ", "CHÍNH", "HÃNG", "SIÊU", "PHẨM", "RẺ", "DEAL",
}


def probe_video(path: str | pathlib.Path) -> dict[str, Any]:
    ffp = find_ffprobe()
    cmd = [ffp, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe thất bại cho {path}: {r.stderr[:200]}")
    data = json.loads(r.stdout or "{}")
    v_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v_stream:
        raise RuntimeError(f"Tệp không có stream video hợp lệ: {path}")
    dur = float((data.get("format") or {}).get("duration") or v_stream.get("duration") or 0.0)
    w = int(v_stream.get("width") or 0)
    h = int(v_stream.get("height") or 0)
    return {
        "duration": dur,
        "width": w,
        "height": h,
        "has_audio": a_stream is not None,
        "codec": v_stream.get("codec_name", ""),
        "size_bytes": pathlib.Path(path).stat().st_size,
    }


def extract_end_frame(video_path: str | pathlib.Path, out_png: str | pathlib.Path) -> str:
    ff = find_ffmpeg()
    dst = pathlib.Path(out_png)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-sseof", "-0.08", "-i", str(video_path), "-frames:v", "1", str(dst)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if r.returncode != 0 or not dst.is_file():
        raise RuntimeError(f"Không trích xuất được khung cuối từ {video_path}: {r.stderr[:200]}")
    return str(dst)


def _hex_to_ass_color(hex_rgb: str, alpha_pct: float = 0.0) -> str:
    h = (hex_rgb or "#FFFFFF").strip().lstrip("#")
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = h[0:2], h[2:4], h[4:6]
    # ASS alpha: 00 opaque -> FF transparent
    a_val = max(0, min(255, int(round((alpha_pct / 100.0) * 255))))
    return f"&H{a_val:02X}{b}{g}{r}".upper()


def _fmt_ass_ts(sec: float) -> str:
    cs_total = max(0, int(round(sec * 100)))
    h = cs_total // 360000
    cs_total %= 360000
    m = cs_total // 6000
    cs_total %= 6000
    s = cs_total // 100
    cs = cs_total % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _fmt_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000)))
    h = ms_total // 3600000
    ms_total %= 3600000
    m = ms_total // 60000
    ms_total %= 60000
    s = ms_total // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape_ffmpeg_path(p: str) -> str:
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _format_karaoke_text(text: str, dur: float, anim: str, fade_in: int, fade_out: int, hi_ass: str) -> str:
    clean = re.sub(r"\[[0-9.\-s]+\]", "", text).strip()
    if not clean:
        return ""
    words = clean.split()
    total_cs = max(10, int(round(dur * 100)))
    if anim == "karaoke_word":
        tot_len = sum(max(1, len(w)) for w in words)
        parts = [f"{{\\k{max(5, int(round(total_cs * max(1, len(w)) / tot_len)))}}}{w}" for w in words]
        return f"{{\\fad({fade_in},{fade_out})}}" + " ".join(parts)
    if anim == "karaoke_smooth":
        tot_len = sum(max(1, len(w)) for w in words)
        parts = [f"{{\\kf{max(5, int(round(total_cs * max(1, len(w)) / tot_len)))}}}{w}" for w in words]
        return f"{{\\fad({fade_in},{fade_out})}}" + " ".join(parts)
    if anim == "pop_karaoke":
        tot_len = sum(max(1, len(w)) for w in words)
        parts = [f"{{\\kf{max(5, int(round(total_cs * max(1, len(w)) / tot_len)))}}}{w}" for w in words]
        return f"{{\\fad({fade_in},{fade_out})\\fscx112\\fscy112\\t(0,150,\\fscx100\\fscy100)}}" + " ".join(parts)
    if anim == "glow_neon":
        tot_len = sum(max(1, len(w)) for w in words)
        parts = [f"{{\\kf{max(5, int(round(total_cs * max(1, len(w)) / tot_len)))}}}{w}" for w in words]
        return f"{{\\fad({fade_in},{fade_out})\\blur1.6}}" + " ".join(parts)
    if anim == "keyword_highlight":
        out_w = []
        for w in words:
            bare = re.sub(r"[^\wÀ-ỹ]", "", w).upper()
            if bare in POWER_KEYWORDS or re.search(r"\d", w):
                out_w.append(f"{{\\c{hi_ass}\\fscx110\\fscy110}}{w}{{\\r}}")
            else:
                out_w.append(w)
        return f"{{\\fad({fade_in},{fade_out})}}" + " ".join(out_w)
    if anim == "dual_line_split" and len(words) >= 4:
        mid = len(words) // 2
        return f"{{\\fad({fade_in},{fade_out})}}{' '.join(words[:mid])}\\N{{\\c{hi_ass}}}{' '.join(words[mid:])}"
    return f"{{\\fad({fade_in},{fade_out})}}{clean}"


def auto_build_product_dimension_strip(product: dict[str, Any] | None) -> str:
    """
    Standard #20 (TikTok Shop AIGC Compliance — Bottom-Corner OCR Badge):
    Automatically extract real physical dimensions / specs with units (cm/mm/m/ml/g/size)
    from product metadata (title + description + specifications) into the crisp compact format
    `KT: 5x5x5cm` (displayed in the bottom corner, Fontsize 34, dark translucent badge)
    so TikTok's AI OCR scanner reliably detects declared real dimensions.
    """
    if not isinstance(product, dict):
        return ""
    title = str(product.get("title") or "")
    desc = str(product.get("description") or "")
    specs = product.get("specifications") or []
    spec_text = " ; ".join(
        f"{s.get('name', '')}: {s.get('value', '')}"
        for s in specs if isinstance(s, dict)
    ) if isinstance(specs, list) else str(specs or "")
    blob = f"{title}\n{desc}\n{spec_text}"
    if not blob.strip():
        return ""

    def _fmt_num(s: str) -> str:
        val = s.strip().replace(",", ".")
        return val[:-2] if val.endswith(".0") else val

    # 1. Explicit 3D dimensions: e.g. 5x5x5cm / 11.2 x 9 x 1.5 cm / 20cm × 4cm × 2cm
    m3 = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(cm|mm|m)?\s*[x×*]\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|m)?\s*[x×*]\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b",
        blob, re.IGNORECASE,
    )
    if m3:
        unit = (m3.group(6) or m3.group(4) or m3.group(2) or "cm").lower()
        return f"KT: {_fmt_num(m3.group(1))}x{_fmt_num(m3.group(3))}x{_fmt_num(m3.group(5))}{unit}"

    # 2. Named 2D/3D pot/bowl dimensions: miệng 36cm x cao 20cm
    m_pot = re.search(
        r"miệng\s*(\d+(?:[.,]\d+)?)\s*(cm|mm)\s*[x×*]\s*cao\s*(\d+(?:[.,]\d+)?)\s*(cm|mm)",
        blob, re.IGNORECASE,
    )
    if m_pot:
        u1, u2 = m_pot.group(2).lower(), m_pot.group(4).lower()
        if u1 == u2:
            return f"KT: {_fmt_num(m_pot.group(1))}x{_fmt_num(m_pot.group(3))}{u1}"
        return f"KT: {_fmt_num(m_pot.group(1))}{u1}x{_fmt_num(m_pot.group(3))}{u2}"

    # 3. Multi-line named measurements (dài, rộng, cao, đường kính)
    m_len = re.search(r"(?:tổng\s*)?(?:chiều\s*)?dài[^0-9\n]{0,16}(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b", blob, re.IGNORECASE)
    m_dia = re.search(r"đường\s*kính(?:\s*mặt)?[^0-9\n]{0,16}(\d+(?:[.,]\d+)?)\s*(cm|mm)\b", blob, re.IGNORECASE)
    m_wid = re.search(r"(?:chiều\s*)?rộng(?:\s*dây)?[^0-9\n]{0,16}(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b", blob, re.IGNORECASE)
    m_hgt = re.search(r"(?:chiều\s*)?cao[^0-9\n]{0,16}(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b", blob, re.IGNORECASE)
    if m_len and m_wid and m_hgt:
        u = m_hgt.group(2).lower()
        return f"KT: {_fmt_num(m_len.group(1))}x{_fmt_num(m_wid.group(1))}x{_fmt_num(m_hgt.group(1))}{u}"
    if m_len and m_dia:
        u_l, u_d = m_len.group(2).lower(), m_dia.group(2).lower()
        extra = f" (Dây {_fmt_num(m_wid.group(1))}{m_wid.group(2).lower()})" if m_wid else ""
        return f"KT: Dài {_fmt_num(m_len.group(1))}{u_l} • Mặt {_fmt_num(m_dia.group(1))}{u_d}{extra}"
    if m_len and (m_wid or m_hgt):
        other = m_wid or m_hgt
        u = other.group(2).lower()
        return f"KT: {_fmt_num(m_len.group(1))}x{_fmt_num(other.group(1))}{u}"

    # 4. Explicit 2D dimensions: e.g. 16 x 8 cm / 36cm x 20cm
    m2 = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(cm|mm|m)?\s*[x×*]\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b",
        blob, re.IGNORECASE,
    )
    if m2:
        unit = (m2.group(4) or m2.group(2) or "cm").lower()
        return f"KT: {_fmt_num(m2.group(1))}x{_fmt_num(m2.group(3))}{unit}"

    # 5. Single explicit physical dimension (e.g. Chảo 28cm, Cao 120cm, Dài 45cm)
    if m_dia:
        return f"KT: Ø{_fmt_num(m_dia.group(1))}{m_dia.group(2).lower()}"
    if m_len:
        return f"KT: Dài {_fmt_num(m_len.group(1))}{m_len.group(2).lower()}"
    if m_hgt:
        return f"KT: Cao {_fmt_num(m_hgt.group(1))}{m_hgt.group(2).lower()}"
    if m_wid:
        return f"KT: Rộng {_fmt_num(m_wid.group(1))}{m_wid.group(2).lower()}"

    # 6. Footwear / apparel size range + optional sole/heel height
    m_sz = re.search(r"size\s*(\d{2})\s*(?:-|–|đến|tới)\s*(\d{2})\b", blob, re.IGNORECASE)
    if m_sz:
        extra = ""
        m_sole = re.search(r"(?:đế\s*(?:dày|cao)|gót\s*cao)\s*(\d+(?:[.,]\d+)?)\s*(cm|mm)\b", blob, re.IGNORECASE)
        if m_sole:
            extra = f" (Đế {_fmt_num(m_sole.group(1))}{m_sole.group(2).lower()})"
        return f"KT: Size {m_sz.group(1)}-{m_sz.group(2)}{extra}"

    # 7. Volume / Weight / Capsule count (ml, lít, g, kg, viên)
    m_vol = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(ml|lít|kg|gram|gr|g)\b", blob, re.IGNORECASE)
    m_cnt = re.search(r"(?:hộp|lọ|chai|vỉ|set|bộ)\s*(\d+)\s*(viên|gói|cái|chiếc|bao|miếng)\b", title, re.IGNORECASE)
    if m_vol and m_cnt:
        return f"KT: {_fmt_num(m_vol.group(1))}{m_vol.group(2).lower()} • {m_cnt.group(0).strip()}"
    if m_vol:
        return f"KT: {_fmt_num(m_vol.group(1))}{m_vol.group(2).lower()}"
    if m_cnt:
        return f"KT: {m_cnt.group(0).strip()}"
    return ""


def extract_spoken_dimension_vietnamese(product: dict[str, Any] | None) -> str:
    """
    Convert the product's real dimensions into natural Vietnamese TTS-safe spoken text
    (Standard #7 + #20) so intro scripts explicitly mention the exact dimensions.
    Example: 'KT: 5x5x5cm' -> 'kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét'
    """
    compact = auto_build_product_dimension_strip(product)
    if not compact:
        return ""
    body = re.sub(r"^KT:\s*", "", compact, flags=re.IGNORECASE).strip()
    unit_map = {
        "cm": "xen-ti-mét",
        "mm": "mi-li-mét",
        "m": "mét",
        "ml": "mi-li-lít",
        "lít": "lít",
        "kg": "ki-lô-gam",
        "g": "gam",
        "gr": "gam",
        "gram": "gam",
    }
    m3 = re.match(r"^(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(cm|mm|m)$", body, re.IGNORECASE)
    if m3:
        u = unit_map.get(m3.group(4).lower(), m3.group(4))
        raw = f"kích thước thực tế dài {m3.group(1)}, rộng {m3.group(2)}, cao {m3.group(3)} {u}"
        return numbers_to_vietnamese_words(raw)
    m2 = re.match(r"^(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(cm|mm|m)$", body, re.IGNORECASE)
    if m2:
        u = unit_map.get(m2.group(3).lower(), m2.group(3))
        raw = f"kích thước thực tế {m2.group(1)} nhân {m2.group(2)} {u}"
        return numbers_to_vietnamese_words(raw)
    m1 = re.match(r"^(?:Ø|Dài|Cao|Rộng)\s*(\d+(?:\.\d+)?)(cm|mm|m)$", body, re.IGNORECASE)
    if m1:
        u = unit_map.get(m1.group(2).lower(), m1.group(2))
        lbl = "đường kính" if body.startswith("Ø") else body.split()[0].lower()
        return numbers_to_vietnamese_words(f"kích thước thực tế {lbl} {m1.group(1)} {u}")
    spoken = body.replace("•", ",").replace("Ø", "đường kính ").replace("(", ", ").replace(")", "")
    spoken = re.sub(r"\bsize\b", "sai", spoken, flags=re.IGNORECASE)
    spoken = re.sub(r"(\d)\s*[-–]\s*(\d)", r"\1 đến \2", spoken)
    for k, v in unit_map.items():
        spoken = re.sub(rf"(\d)\s*{k}\b", rf"\1 {v}", spoken, flags=re.IGNORECASE)
    return numbers_to_vietnamese_words(f"kích thước thực tế {spoken}")


_SPOKEN_DIM_MARKERS = (
    "kích thước", "xen-ti-mét", "mi-li-mét", "đường kính", "chiều dài", "chiều rộng",
    "chiều cao", "dài ", "rộng ", "cao ", "cm", "mm", "size", "sai ", "mi-li-lít",
    "lít", "gam", "ki-lô-gam", "ký", "viên", "gói",
)


_AIGC_BANNED_PHRASES = (
    "chữa khỏi", "đặc trị", "trị dứt điểm", "khỏi 100%", "hết hẳn 100%",
    "cam kết khỏi", "thần dược", "thay thế thuốc", "khỏi bệnh",
    "bác sĩ khuyên dùng", "bác sĩ chỉ định", "trị mụn vĩnh viễn",
    "sạch nám", "hết nám sau", "trắng bật tông", "giảm cân cấp tốc",
    "xóa nếp nhăn tức thì", "shopee", "lazada", "tiki", "zalo", "facebook",
)
_HEALTH_SUPP_HINTS = (
    "thực phẩm bảo vệ sức khỏe", "tpbvsk", "viên uống", "viên nang",
    "bổ gan", "niệu bảo", "omega", "hoạt huyết", "xương khớp", "dạ dày",
)


def audit_tiktok_aigc_compliance(
    product: dict[str, Any] | None,
    scenes: list[dict[str, Any]],
    post_cfg: dict[str, Any],
) -> list[str]:
    """
    Pre-flight TikTok Shop AIGC compliance shield (Standard #20):
    1. Auto-populates post_cfg['product_dimensions'] from product metadata if missing.
    2. Auto-enables health_disclaimer for health supplement products if missing.
    3. Flags banned medical/off-platform phrases in scene dialogue/subtitles.
    """
    warnings: list[str] = []
    # 1. Auto-populate product_dimensions unless explicitly disabled
    dim_existing = post_cfg.get("product_dimensions")
    explicitly_disabled = isinstance(dim_existing, dict) and dim_existing.get("enabled") is False
    has_dim_text = (
        (isinstance(dim_existing, str) and bool(dim_existing.strip()))
        or (isinstance(dim_existing, dict) and bool(str(dim_existing.get("text") or "").strip()))
    )
    auto_dim = auto_build_product_dimension_strip(product)
    if not explicitly_disabled and not has_dim_text:
        if auto_dim:
            post_cfg["product_dimensions"] = {
                "enabled": True,
                "text": auto_dim,
                "alignment": 2,
                "font_size": 175,
            }
        else:
            warnings.append("Chưa trích xuất được kích thước sản phẩm tự động — cần kiểm tra bổ sung thủ công (Standard #20).")

    # 1b. Verify intro script explicitly mentions dimensions when product metadata has dimensions
    if auto_dim and scenes:
        all_script = " ".join(
            f"{sc.get('voice_text', '')} {sc.get('video_prompt', '')} {sc.get('subtitle_phrases', '')}"
            for sc in scenes
        ).lower()
        if not any(m in all_script for m in _SPOKEN_DIM_MARKERS):
            spoken_hint = extract_spoken_dimension_vietnamese(product)
            warnings.append(
                f"Standard #20: Sản phẩm có kích thước thật ({auto_dim}) nhưng kịch bản giới thiệu chưa đề cập thông số! "
                f"Gợi ý đọc: '{spoken_hint}'."
            )

    # 2. Auto-enable health disclaimer on health supplements
    title_desc = f"{(product or {}).get('title', '')} {(product or {}).get('description', '')}".lower()
    if any(k in title_desc for k in _HEALTH_SUPP_HINTS):
        disc = dict(post_cfg.get("health_disclaimer") or {})
        if not disc.get("enabled"):
            disc["enabled"] = True
            disc["text"] = disc.get("text") or "Thực phẩm này không phải là thuốc và không có tác dụng thay thế thuốc chữa bệnh."
            post_cfg["health_disclaimer"] = disc

    # 3. Scan dialogues for high-risk medical / off-platform terms
    for idx, sc in enumerate(scenes or [], 1):
        txt = f"{sc.get('voice_text', '')} {sc.get('subtitle_phrases', '')}".lower()
        for bad in _AIGC_BANNED_PHRASES:
            if bad in txt:
                warnings.append(f"Cảnh {idx} chứa cụm từ rủi ro TikTok Shop: '{bad}'")
    return warnings


def build_ass_and_srt(
    scene_durations: list[float],
    scenes: list[dict[str, Any]],
    sub_template_id: str,
    width: int,
    height: int,
    ass_out: pathlib.Path,
    srt_out: pathlib.Path | None = None,
    health_disclaimer: dict[str, Any] | None = None,
    product_dimensions: dict[str, Any] | str | None = None,
) -> list[tuple[float, float, str]]:
    raw_preset = REGISTRY.get_subtitle_preset(sub_template_id) or REGISTRY.get_subtitle_preset("SUB-001") or {}
    preset = {**raw_preset, **(raw_preset.get("settings") or {})}
    font_name = str(preset.get("font_family") or preset.get("font_name") or "Arial")
    if font_name.lower() == "dejavu sans":
        font_name = "Arial"
    font_size = int(round(float(preset.get("font_size") or 48) * (1.0 if height >= width else 0.90)))
    bold = -1 if preset.get("bold", True) else 0
    uppercase = bool(preset.get("uppercase", True))
    prim_hex = preset.get("primary_color") or "#FFFFFF"
    sec_hex = preset.get("secondary_color") or "#FFE066"
    out_hex = preset.get("outline_color") or "#000000"
    back_hex = preset.get("back_color") or preset.get("box_bg_color") or "#000000"
    back_opacity = float(preset.get("box_bg_opacity", preset.get("back_opacity", preset.get("box_opacity", 0))))
    border_style = int(preset.get("border_style") or 1)
    outline_w = float(preset.get("outline_width", preset.get("outline", 3.0)))
    shadow_d = float(preset.get("shadow_depth", preset.get("shadow", 0.0)))
    alignment = int(preset.get("alignment") or 2)
    margin_h = int(preset.get("margin_h") or 36)
    margin_v = int(preset.get("margin_v") or (225 if height >= width else 80))
    fade_in = int(preset.get("fade_in_ms") or 150)
    fade_out = int(preset.get("fade_out_ms") or 150)
    anim = str(preset.get("animation_style") or "karaoke_word")

    # Note: in ASS karaoke \k, SecondaryColour is un-sung and PrimaryColour is sung,
    # OR keep Primary=White & Secondary=Highlight cleanly for \k fill.
    prim_ass = _hex_to_ass_color(sec_hex if anim in ("karaoke_word", "karaoke_smooth", "pop_karaoke", "glow_neon") else prim_hex, 0)
    sec_ass = _hex_to_ass_color(prim_hex, 0)
    hi_ass = _hex_to_ass_color(sec_hex, 0)
    out_ass = _hex_to_ass_color(out_hex if border_style == 1 else back_hex, 0 if border_style == 1 else (100 - max(20, back_opacity)))
    back_ass = _hex_to_ass_color(back_hex, 100 - back_opacity if back_opacity > 0 else 75)

    has_health = bool(health_disclaimer and health_disclaimer.get("enabled") and health_disclaimer.get("text"))
    dim_text = ""
    dim_align = 2  # Bottom-center giant condensed white-outlined KT style (locked msg_id 1526-1529)
    dim_font_size = 175
    if isinstance(product_dimensions, str):
        dim_text = product_dimensions.strip()
    elif isinstance(product_dimensions, dict) and product_dimensions.get("enabled", True):
        dim_text = str(product_dimensions.get("text") or "").strip()
        if product_dimensions.get("alignment") in (1, 2, 3):
            dim_align = int(product_dimensions["alignment"])
        if product_dimensions.get("font_size"):
            dim_font_size = max(120, min(220, int(product_dimensions["font_size"])))
    dim_margin_v = 86 if has_health else 26

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{font_size},{prim_ass},{sec_ass},{out_ass},{back_ass},{bold},0,0,0,100,100,0,0,{border_style},{outline_w:.1f},{shadow_d:.1f},{alignment},{margin_h},{margin_h},{margin_v},1",
        f"Style: HealthDisc,Arial,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,2.6,0,2,36,36,42,1",
        f"Style: DimSpec,Arial,{dim_font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,62,100,0,0,1,7.0,0,{dim_align},24,24,{dim_margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    total_dur = sum(scene_durations)
    if has_health:
        dtxt = str(health_disclaimer["text"]).replace("\n", "\\N")
        lines.append(f"Dialogue: 1,{_fmt_ass_ts(0.0)},{_fmt_ass_ts(total_dur)},HealthDisc,,0,0,0,,{dtxt}")
    if dim_text:
        dim_ass = dim_text.replace("\n", "\\N")
        lines.append(f"Dialogue: 1,{_fmt_ass_ts(0.0)},{_fmt_ass_ts(total_dur)},DimSpec,,0,0,0,,{dim_ass}")

    cues: list[tuple[float, float, str]] = []
    t_cursor = 0.0
    for idx, dur in enumerate(scene_durations):
        sc = scenes[idx] if idx < len(scenes) else {}
        phrases = sc.get("subtitle_phrases") or []
        if not phrases and sc.get("voice_text"):
            raw_clauses = [c.strip() for c in re.split(r"[.,!?;]+", str(sc["voice_text"])) if c.strip()]
            # Smart CapCut chunking: break long clauses (>6 words) into crisp 4-6 word visual beats
            phrases = []
            for cl in raw_clauses:
                ws = cl.split()
                if len(ws) <= 6:
                    phrases.append([cl, max(1, len(ws))])
                else:
                    n_parts = max(2, math.ceil(len(ws) / 5.0))
                    step_w = math.ceil(len(ws) / n_parts)
                    for k in range(0, len(ws), step_w):
                        sub_ws = ws[k : k + step_w]
                        if sub_ws:
                            phrases.append([" ".join(sub_ws), len(sub_ws)])
        if phrases:
            norm_p = []
            for item in phrases:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    ptxt = numbers_to_vietnamese_words(str(item[0]).strip())
                    norm_p.append((ptxt, max(1, len(ptxt.split()))))
                elif isinstance(item, str) and item.strip():
                    ptxt = numbers_to_vietnamese_words(item.strip())
                    norm_p.append((ptxt, max(1, len(ptxt.split()))))
            tot_w = sum(w for _, w in norm_p) or 1
            usable = max(0.6, dur - 0.20)
            cur = t_cursor + 0.08
            for txt, w in norm_p:
                seg = usable * (w / tot_w)
                t0 = cur
                t1 = min(t_cursor + dur - 0.05, cur + max(0.4, seg - 0.02))
                disp = txt.upper() if uppercase else txt
                formatted = _format_karaoke_text(disp, max(0.3, t1 - t0), anim, fade_in, fade_out, hi_ass)
                lines.append(f"Dialogue: 0,{_fmt_ass_ts(t0)},{_fmt_ass_ts(t1)},Default,,0,0,0,,{formatted}")
                cues.append((t0, t1, txt))
                cur += seg
        t_cursor += dur

    ass_out.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    if srt_out is not None:
        srt_blocks = [f"{i}\n{_fmt_srt_ts(t0)} --> {_fmt_srt_ts(t1)}\n{txt}\n" for i, (t0, t1, txt) in enumerate(cues, 1)]
        srt_out.write_text("\n".join(srt_blocks), encoding="utf-8")
    return cues


def render_comment_card_png(cfg: dict[str, Any], out_png: pathlib.Path) -> pathlib.Path:
    """Render TikTok comment/hook overlays at 4x supersampling.

    Supported `style` values:
    - `white_pill`: High-CTR stacked rounded white pills with ultra-bold black centered text (86% width)
    - `black_pill`: High-CTR stacked rounded black pills with ultra-bold white centered text (86% width)
    - `big_reply`: Large 86%-width TikTok Native white Reply Card with bold 44px body text
    - `light` / `dark`: Standard compact Postfully reply bubble (backward-compatible)
    """
    ss = 4
    style_raw = str(cfg.get("style") or "light").strip().lower()
    win_fonts = pathlib.Path(r"C:\Windows\Fonts")
    f_hdr_p = win_fonts / "segoeui.ttf"
    f_body_p = win_fonts / "segoeuib.ttf"

    raw_text = str(cfg.get("text") or "Sản phẩm này dùng có tốt không ạ?").strip()
    preserve_digits = bool(cfg.get("preserve_digits", style_raw in ("white_pill", "black_pill", "big_reply")))
    body = raw_text if preserve_digits else numbers_to_vietnamese_words(raw_text)

    # 1. TikTok stacked rounded pill blocks (white_pill / black_pill)
    if style_raw in ("white_pill", "black_pill"):
        is_blk = style_raw == "black_pill"
        pill_bg = (14, 15, 22, 242) if is_blk else (255, 255, 255, 248)
        txt_col = (255, 255, 255, 255) if is_blk else (16, 18, 26, 255)
        font_sz = int(cfg.get("font_size") or 46)
        f_pill = ImageFont.truetype(str(f_body_p if f_body_p.is_file() else "arialbd.ttf"), font_sz * ss) if f_body_p.is_file() else ImageFont.load_default()
        max_tw = int(cfg.get("max_width") or 860) * ss
        pad_x = 24 * ss
        pad_y = 11 * ss
        radius = 18 * ss
        margin = 16 * ss

        dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        wrapped: list[str] = []
        for para in body.splitlines():
            cur = ""
            for w in para.split():
                cand = (cur + " " + w).strip()
                if dummy.textlength(cand, font=f_pill) <= max_tw:
                    cur = cand
                else:
                    if cur:
                        wrapped.append(cur)
                    cur = w
            if cur:
                wrapped.append(cur)
        if not wrapped:
            wrapped = [body]

        line_metrics: list[tuple[str, int, int]] = []
        max_box_w = 0
        row_h = int(font_sz * 1.24) * ss
        for ln in wrapped:
            tw = int(math.ceil(dummy.textlength(ln, font=f_pill)))
            bw = tw + 2 * pad_x
            line_metrics.append((ln, tw, bw))
            if bw > max_box_w:
                max_box_w = bw

        overlap = 6 * ss
        pill_h = row_h + 2 * pad_y
        full_w = max_box_w + 2 * margin
        full_h = margin * 2 + pill_h + max(0, len(line_metrics) - 1) * (pill_h - overlap)
        canvas = Image.new("RGBA", (full_w, full_h), (0, 0, 0, 0))

        # Subtle soft drop shadow behind stacked pills
        sh = Image.new("RGBA", (full_w, full_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        for i, (_, _, bw) in enumerate(line_metrics):
            bx0 = (full_w - bw) // 2
            by0 = margin + i * (pill_h - overlap)
            sd.rounded_rectangle([bx0, by0 + 4 * ss, bx0 + bw, by0 + pill_h + 4 * ss], radius=radius, fill=(0, 0, 0, 52))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=8 * ss))
        canvas.alpha_composite(sh)

        d = ImageDraw.Draw(canvas)
        for i, (_, _, bw) in enumerate(line_metrics):
            bx0 = (full_w - bw) // 2
            by0 = margin + i * (pill_h - overlap)
            d.rounded_rectangle([bx0, by0, bx0 + bw, by0 + pill_h], radius=radius, fill=pill_bg)
        for i, (ln, tw, _) in enumerate(line_metrics):
            by0 = margin + i * (pill_h - overlap)
            tx = (full_w - tw) // 2
            ty = by0 + pad_y - int(font_sz * 0.08) * ss
            d.text((tx, ty), ln, font=f_pill, fill=txt_col)

        final_im = canvas.resize((full_w // ss, full_h // ss), Image.Resampling.LANCZOS)
        final_im.save(str(out_png), format="PNG")
        return out_png

    # 2. TikTok Native Reply Bubble (big_reply / light / dark)
    is_big = style_raw == "big_reply"
    dark = "dark" in style_raw
    bg_col = (22, 24, 35, 255) if dark else (255, 255, 255, 255)
    hdr_col = (162, 166, 174, 255) if dark else (105, 108, 114, 255)
    txt_col = (255, 255, 255, 255) if dark else (18, 20, 29, 255)

    username = str(cfg.get("username") or "khach_hang").strip()
    header = str(cfg.get("header") or (f"Reply to {username}'s comment" if is_big else f"Trả lời bình luận của {username}"))

    hdr_sz = (27 if is_big else 22) * ss
    body_sz = (int(cfg.get("font_size") or (44 if is_big else 32))) * ss
    f_hdr = ImageFont.truetype(str(f_hdr_p if f_hdr_p.is_file() else "arial.ttf"), hdr_sz) if f_hdr_p.is_file() else ImageFont.load_default()
    f_body = ImageFont.truetype(str(f_body_p if f_body_p.is_file() else "arialbd.ttf"), body_sz) if f_body_p.is_file() else ImageFont.load_default()

    card_w = (880 if is_big else 720) * ss
    pad_x = (30 if is_big else 26) * ss
    av_sz = (84 if is_big else 68) * ss
    text_x = pad_x + av_sz + (22 if is_big else 18) * ss
    max_tw = card_w - text_x - pad_x

    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    words = body.split()
    wrapped, cur = [], ""
    for w in words:
        cand = (cur + " " + w).strip()
        if dummy.textlength(cand, font=f_body) <= max_tw:
            cur = cand
        else:
            if cur:
                wrapped.append(cur)
            cur = w
    if cur:
        wrapped.append(cur)

    line_h = int((body_sz / ss) * 1.32) * ss
    body_h = max(1, len(wrapped)) * line_h
    top_body = (68 if is_big else 56) * ss
    bubble_h = max(av_sz + 48 * ss, top_body + body_h + (30 if is_big else 26) * ss)
    tail_h = (34 if is_big else 30) * ss
    margin = 20 * ss

    full_w = card_w + 2 * margin
    full_h = bubble_h + tail_h + 2 * margin
    canvas = Image.new("RGBA", (full_w, full_h), (0, 0, 0, 0))

    # Drop shadow
    sh = Image.new("RGBA", (full_w, full_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.rounded_rectangle([margin, margin + 6 * ss, margin + card_w, margin + bubble_h + 6 * ss], radius=24 * ss, fill=(0, 0, 0, 62))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=10 * ss))
    canvas.alpha_composite(sh)

    # Bubble + bottom-left tail
    d = ImageDraw.Draw(canvas)
    x0, y0, x1, y1 = margin, margin, margin + card_w, margin + bubble_h
    d.rounded_rectangle([x0, y0, x1, y1], radius=24 * ss, fill=bg_col)
    d.polygon([(x0, y1 - 24 * ss), (x0, y1 + tail_h), (x0 + 40 * ss, y1)], fill=bg_col)

    # Circular avatar silhouette
    ax, ay = x0 + pad_x, y0 + 26 * ss
    d.ellipse([ax, ay, ax + av_sz, ay + av_sz], fill=(204, 214, 221, 255))
    d.ellipse([ax + int(av_sz * 0.29), ay + int(av_sz * 0.20), ax + int(av_sz * 0.71), ay + int(av_sz * 0.62)], fill=(101, 119, 134, 255))
    d.pieslice([ax + int(av_sz * 0.14), ay + int(av_sz * 0.62), ax + int(av_sz * 0.86), ay + int(av_sz * 1.20)], 180, 360, fill=(101, 119, 134, 255))

    # Texts
    d.text((x0 + text_x, y0 + 24 * ss), header, font=f_hdr, fill=hdr_col)
    for i, ln in enumerate(wrapped):
        d.text((x0 + text_x, y0 + top_body + i * line_h), ln, font=f_body, fill=txt_col)

    final_im = canvas.resize((full_w // ss, full_h // ss), Image.Resampling.LANCZOS)
    final_im.save(str(out_png), format="PNG")
    return out_png


def _compute_overlay_schedule(layout: str, scene_durations: list[float], n_ov: int, box_size_override: int | None = None, start_override: float | None = None, end_override: float | None = None) -> tuple[int, str, list[tuple[float, float]]]:
    total = sum(scene_durations)
    s1 = scene_durations[0] if scene_durations else 0.0
    if layout == "top_left_compact":
        box = int(box_size_override or 310)
        xy = "28:34"
        t_start = s1 if len(scene_durations) >= 2 else 0.0
        t_end = total
    elif layout == "top_right_compact":
        box = int(box_size_override or 310)
        xy = "W-w-28:34"
        ov_win = min(20.0, max(total - s1, total * 0.66))
        t_start = max(0.0, total - ov_win)
        t_end = total
    elif layout == "cta_white_card":
        box = int(box_size_override or 260)
        xy = "42:120"
        cta_dur = min(6.0, max(2.8, total * 0.36))
        t_start = max(0.4, total - cta_dur - 0.15)
        t_end = total - 0.10
    elif layout == "health_center_showcase" and len(scene_durations) >= 3:
        box = int(box_size_override or 800)
        xy = "(W-w)/2:835"
        t_start = s1 + scene_durations[1] * 0.35
        t_end = sum(scene_durations[:-1])
        if t_end - t_start <= 2.5:
            t_start, t_end = s1, total * 0.82
    else:  # default top_left
        box = int(box_size_override or 390)
        xy = "30:30"
        ov_win = min(20.0, max(total - s1, total * 0.66))
        t_start = max(0.0, total - ov_win)
        t_end = total

    if start_override is not None:
        t_start = max(0.0, float(start_override))
    if end_override is not None:
        t_end = min(total, float(end_override))
    if t_end <= t_start + 0.3:
        t_start, t_end = 0.0, total

    step = (t_end - t_start) / max(1, n_ov)
    marks = [(round(t_start + i * step, 2), round(t_start + (i + 1) * step, 2)) for i in range(n_ov)]
    return box, xy, marks


def _detect_repeated_tail_audio(
    ff: str,
    path: str | pathlib.Path,
    islands: list[tuple[float, float]],
    dur: float,
    is_final_scene: bool = False,
) -> list[tuple[float, float]]:
    """Drop ONLY verified long acoustically repeated tail phrases (Muse loop-back >=1.25s).
    NEVER drop short trailing speech islands ('nha', 'nhé', 'tham khảo nha') so zero words are ever lost!
    """
    if len(islands) < 2 or is_final_scene:
        return islands
    try:
        cleaned = list(islands)
        if cleaned[-1][0] < max(3.2, dur * 0.48):
            return cleaned

        cmd = [
            ff, "-v", "error", "-i", str(path),
            "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=15)
        if r.returncode != 0 or len(r.stdout) < 16000:
            return cleaned
        pcm = array.array("h")
        pcm.frombytes(r.stdout[: (len(r.stdout) // 2) * 2])
        sr = 8000
        hop = 200  # 25ms frame

        def _feats(t_start: float, t_end: float) -> tuple[list[float], list[float]]:
            i0 = max(0, min(len(pcm) - hop, int(t_start * sr)))
            i1 = max(i0 + hop, min(len(pcm), int(t_end * sr)))
            env: list[float] = []
            zcr: list[float] = []
            for k in range(i0, i1 - hop + 1, hop):
                seg = pcm[k : k + hop]
                e = math.log1p(sum(abs(x) for x in seg) / hop)
                z = sum(1 for a, b in zip(seg, seg[1:]) if (a >= 0) != (b >= 0)) / hop
                env.append(e)
                zcr.append(z)
            return env, zcr

        def _corr(a: list[float], b: list[float]) -> float:
            n = len(a)
            if n < 20 or len(b) < n:
                return 0.0
            ma = sum(a) / n
            va = math.sqrt(sum((x - ma) ** 2 for x in a))
            if va < 1e-6:
                return 0.0
            best = 0.0
            step = 2
            for off in range(0, len(b) - n + 1, step):
                w = b[off : off + n]
                mw = sum(w) / n
                vw = math.sqrt(sum((x - mw) ** 2 for x in w))
                if vw < 1e-6:
                    continue
                c = sum((x - ma) * (y - mw) for x, y in zip(a, w)) / (va * vw)
                if c > best:
                    best = c
            return best

        while len(cleaned) >= 2:
            prev_s, prev_e = cleaned[-2]
            last_s, last_e = cleaned[-1]
            gap = last_s - prev_e
            last_len = last_e - last_s
            # Never touch short words/clauses (<1.25s); only check full repeated sentences
            if last_s < max(3.2, dur * 0.48) or gap < 0.25 or last_len < 1.25 or last_len > max(4.8, dur * 0.55):
                break
            tail_env, tail_zcr = _feats(last_s, last_e)
            if len(tail_env) < 24:
                break
            ref_start = cleaned[0][0]
            ref_end = min(last_s - 0.05, max(ref_start + last_len + 0.6, prev_e))
            if ref_end - ref_start < last_len:
                break
            ref_env, ref_zcr = _feats(ref_start, ref_end)
            c_env = _corr(tail_env, ref_env)
            c_zcr = _corr(tail_zcr, ref_zcr)
            if c_env >= 0.87 and c_zcr >= 0.76:
                push_log(f"Phát hiện & cắt đoạn lặp ngôn ngữ cuối clip ({last_s:.2f}s–{last_e:.2f}s, corr={c_env:.2f})", "info", "ffmpeg")
                cleaned.pop()
                continue
            break
        return cleaned
    except Exception:
        return islands


def _extract_speech_segments(
    ff: str,
    path: str | pathlib.Path,
    dur: float,
    max_internal_pause: float = 0.45,
    is_final_scene: bool = False,
) -> list[tuple[float, float]]:
    """
    Zero-Clip Lip-Sync-Preserving 16kHz PCM Speech Slicer:
    1) Uses sensitive -34.5 dBFS RMS floor + 85ms lead-in / 95ms tail-out protection so opening consonants ('B-', 'N-', 'Ch-')
       and closing words ('nhé', 'nha', 'gần') are NEVER clipped.
    2) Keeps natural intra-scene flow intact (only slicing abnormal dead-air stalls > 0.45s) so 1:1 lip-sync never jump-cuts mid-sentence.
    3) Cuts dead silence before the first word and right after the final word (and drops verified post-sentence laugh blips).
    """
    if dur <= 1.8:
        return [(0.0, dur)]
    try:
        cmd = [
            ff, "-v", "error", "-i", str(path),
            "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=20)
        if r.returncode != 0 or len(r.stdout) < 8000:
            return [(0.0, dur)]

        pcm = array.array("h")
        pcm.frombytes(r.stdout[: (len(r.stdout) // 2) * 2])
        hop = 400  # 25ms at 16kHz
        n_frames = len(pcm) // hop
        if n_frames < 20:
            return [(0.0, dur)]

        dbs: list[float] = []
        zcrs: list[float] = []
        for k in range(n_frames):
            seg = pcm[k * hop : (k + 1) * hop]
            rms = math.sqrt(sum(x * x for x in seg) / hop)
            db = 20.0 * math.log10(max(1.0, rms) / 32768.0)
            zcr = sum(1 for a, b in zip(seg, seg[1:]) if (a >= 0) != (b >= 0)) / hop
            dbs.append(db)
            zcrs.append(zcr)

        floor_db = -34.5
        active = [
            (db >= floor_db) and not (db < -29.5 and z >= 0.27)
            for db, z in zip(dbs, zcrs)
        ]
        # Bridge 1-2 frame (25-50ms) stop-consonant closures
        for k in range(1, n_frames - 1):
            if not active[k] and active[k - 1] and active[k + 1]:
                active[k] = True

        islands: list[tuple[float, float]] = []
        k = 0
        while k < n_frames:
            if not active[k]:
                k += 1
                continue
            k0 = k
            while k < n_frames and active[k]:
                k += 1
            k1 = k
            peak_db = max(dbs[k0:k1])
            voiced_frames = sum(1 for m in range(k0, k1) if dbs[m] >= -27.5 and zcrs[m] < 0.27)
            if peak_db >= -27.0 and voiced_frames >= 2:
                islands.append((k0 * 0.025, min(dur, k1 * 0.025)))

        if not islands:
            return [(0.0, dur)]

        # Trim quiet leading inhale / whoosh ramps (>=0.25s below speech floor) attached to the start of islands[0]
        all_peaks = sorted(
            max(dbs[max(0, int(round(s0 / 0.025))) : max(1, int(round(e0 / 0.025)))])
            for s0, e0 in islands
        )
        clip_ref_peak = all_peaks[int(len(all_peaks) * 0.75)] if all_peaks else -14.0
        onset_thresh = max(-23.5, clip_ref_peak - 10.5)
        f0_s, f0_e = islands[0]
        k_start = max(0, min(n_frames - 1, int(round(f0_s / 0.025))))
        k_end = max(k_start + 1, min(n_frames, int(round(f0_e / 0.025))))
        k_on = k_start
        while k_on < k_end and dbs[k_on] < onset_thresh:
            k_on += 1
        if k_on < k_end and (k_on - k_start) >= 10:  # >= 0.25s quiet whoosh/inhale ramp before speech onset
            new_f0_s = round(k_on * 0.025, 3)
            push_log(
                f"Cắt phần dẫn whoosh/hít thở đầu clip ({f0_s:.2f}s–{new_f0_s:.2f}s, thresh={onset_thresh:.1f}dB)",
                "info",
                "ffmpeg",
            )
            islands[0] = (new_f0_s, f0_e)

        # Drop leading inhale / whoosh / room-noise blips before the first actual spoken word
        while len(islands) >= 2:
            first_s, first_e = islands[0]
            next_s, _ = islands[1]
            gap = next_s - first_e
            first_len = first_e - first_s
            k0 = max(0, min(n_frames - 1, int(round(first_s / 0.025))))
            k1 = max(k0 + 1, min(n_frames, int(round(first_e / 0.025))))
            mean_z = sum(zcrs[k0:k1]) / (k1 - k0)
            peak_first = max(dbs[k0:k1])
            mean_first = sum(dbs[k0:k1]) / (k1 - k0)
            rest_peaks = sorted(
                max(dbs[max(0, int(round(s0 / 0.025))) : max(1, int(round(e0 / 0.025)))])
                for s0, e0 in islands[1:]
            )
            rest_ref = rest_peaks[int(len(rest_peaks) * 0.75)] if rest_peaks else -14.0
            if first_e <= 2.2 and first_len <= 1.2 and (
                (peak_first < rest_ref - 8.5 and mean_first < -25.0)
                or (gap >= 0.18 and (mean_first < -25.0 or peak_first < -23.0 or mean_z >= 0.22))
            ):
                push_log(
                    f"Cắt âm thở/whoosh đầu clip ({first_s:.2f}s–{first_e:.2f}s, peak={peak_first:.1f}dB)",
                    "info",
                    "ffmpeg",
                )
                islands.pop(0)
                continue
            break

        # Drop post-sentence aspirate snicker / exhale / room-noise blips after a dead pause near clip end
        if len(islands) >= 2:
            prev_peaks = sorted(
                max(dbs[max(0, int(round(s0 / 0.025))) : max(1, int(round(e0 / 0.025)))])
                for s0, e0 in islands[:-1]
            )
            speech_ref_peak = prev_peaks[int(len(prev_peaks) * 0.75)] if prev_peaks else -14.0
        else:
            speech_ref_peak = -14.0
        while len(islands) >= 2:
            prev_s, prev_e = islands[-2]
            last_s, last_e = islands[-1]
            gap = last_s - prev_e
            last_len = last_e - last_s
            k0 = max(0, min(n_frames - 1, int(round(last_s / 0.025))))
            k1 = max(k0 + 1, min(n_frames, int(round(last_e / 0.025))))
            mean_z = sum(zcrs[k0:k1]) / (k1 - k0)
            peak_last = max(dbs[k0:k1])
            mean_last = sum(dbs[k0:k1]) / (k1 - k0)
            is_short_blip = last_s >= dur * 0.82 and gap >= 0.24 and last_len < 0.35 and (mean_z >= 0.22 or peak_last < -22.5)
            is_trailing_breath = (
                last_s >= dur * 0.80
                and gap >= 0.42
                and last_len <= 0.75
                and (mean_last < -23.5 or peak_last < speech_ref_peak - 5.5 or mean_z >= 0.20)
            )
            is_late_stray_tail = last_s >= dur * 0.90 and gap >= 0.48 and last_len <= 0.60
            if is_short_blip or is_trailing_breath or is_late_stray_tail:
                push_log(
                    f"Cắt âm thừa sau câu thoại ({last_s:.2f}s–{last_e:.2f}s, gap={gap:.2f}s, mean={mean_last:.1f}dB)",
                    "info",
                    "ffmpeg",
                )
                islands.pop()
                continue
            break

        islands = _detect_repeated_tail_audio(ff, path, islands, dur, is_final_scene=is_final_scene)

        # 65ms lead-in & 70ms tail-out: ZERO clipped consonants while keeping natural tight TikTok pacing
        merged: list[tuple[float, float]] = []
        for idx, (is0, ie0) in enumerate(islands):
            pad_in = 0.065 if idx == 0 else 0.055
            pad_out = 0.070 if idx == len(islands) - 1 else 0.055
            seg_s = max(0.0, is0 - pad_in)
            seg_e = min(dur, ie0 + pad_out)
            if merged and (seg_s - merged[-1][1]) <= max(0.06, max_internal_pause - 0.11):
                merged[-1] = (merged[-1][0], max(merged[-1][1], seg_e))
            else:
                merged.append((round(seg_s, 3), round(seg_e, 3)))

        tot_kept = sum(b - a for a, b in merged)
        if tot_kept < min(dur, 2.2):
            return [(0.0, dur)]
        return merged
    except Exception:
        return [(0.0, dur)]


_RUBBERBAND_AVAIL: bool | None = None


def _has_rubberband(ff: str) -> bool:
    """Check once whether FFmpeg was compiled with librubberband for formant-preserving pitch matching."""
    global _RUBBERBAND_AVAIL
    if _RUBBERBAND_AVAIL is not None:
        return _RUBBERBAND_AVAIL
    try:
        r = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=10)
        _RUBBERBAND_AVAIL = "rubberband" in (r.stdout or "")
    except Exception:
        _RUBBERBAND_AVAIL = False
    return _RUBBERBAND_AVAIL


def _analyze_scene_voice(ff: str, path: str, start_s: float, end_s: float) -> dict[str, float]:
    """Measure median voiced F0 (Hz), active speech loudness (dBFS), and spectral brightness proxy."""
    out = {"f0": 0.0, "rms_db": -99.0, "bright_db": -99.0}
    dur_s = max(0.3, end_s - start_s)
    try:
        cmd = [
            ff, "-hide_banner", "-loglevel", "error",
            "-ss", f"{max(0.0, start_s):.3f}", "-t", f"{dur_s:.3f}",
            "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1",
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=20)
        if r.returncode != 0 or len(r.stdout) < 4096:
            return out
        pcm = array.array("h")
        pcm.frombytes(r.stdout[: (len(r.stdout) // 2) * 2])
        n_samp = len(pcm)
        win = 512   # 32ms @ 16kHz
        hop = 256   # 16ms
        if n_samp < win * 3:
            return out

        frames_rms: list[tuple[int, float]] = []
        peak_rms = 0.0
        for st in range(0, n_samp - win, hop):
            s_sq = 0.0
            for k in range(st, st + win):
                v = pcm[k]
                s_sq += v * v
            rms = math.sqrt(s_sq / win)
            frames_rms.append((st, rms))
            if rms > peak_rms:
                peak_rms = rms

        if peak_rms < 250.0:
            return out
        thr = max(320.0, peak_rms * 0.16)
        active = [(st, rms) for st, rms in frames_rms if rms >= thr]
        if len(active) < 6:
            return out

        rms_vals = sorted(r_v for _, r_v in active)
        med_rms = rms_vals[len(rms_vals) // 2]
        out["rms_db"] = 20.0 * math.log10(max(1.0, med_rms) / 32768.0)

        f0_list: list[float] = []
        bright_list: list[float] = []
        # 8kHz decimated autocorrelation lags: 26..106 -> ~75Hz..308Hz (covers deep male & bright female voices)
        min_lag, max_lag = 26, 106
        for st, rms in active:
            # High-frequency energy proxy via first difference at 16kHz
            d_sq = 0.0
            prev = pcm[st]
            for k in range(st + 1, st + win):
                cur = pcm[k]
                diff = cur - prev
                d_sq += diff * diff
                prev = cur
            diff_rms = math.sqrt(d_sq / (win - 1))
            if diff_rms > 1.0:
                bright_list.append(20.0 * math.log10(diff_rms / max(1.0, rms)))

            # 2x decimate to 8kHz (256 samples) and remove DC
            sub = [float(pcm[st + 2 * i]) for i in range(win // 2)]
            mean_sub = sum(sub) / len(sub)
            sub = [x - mean_sub for x in sub]
            m_len = len(sub)
            # Compute normalized autocorrelation
            corrs: list[float] = []
            max_c = 0.0
            for lag in range(min_lag, max_lag + 1):
                n_ov = m_len - lag
                num = 0.0
                e1 = 0.0
                e2 = 0.0
                for j in range(n_ov):
                    a = sub[j]
                    b = sub[j + lag]
                    num += a * b
                    e1 += a * a
                    e2 += b * b
                denom = math.sqrt(e1 * e2)
                c = (num / denom) if denom > 1e-6 else 0.0
                corrs.append(c)
                if c > max_c:
                    max_c = c
            if max_c >= 0.56:
                # Pick first strong local peak (>= 88% of global max) to prevent half-pitch octave errors
                chosen_lag = 0
                for idx_c in range(1, len(corrs) - 1):
                    cv = corrs[idx_c]
                    if cv >= max_c * 0.88 and cv >= corrs[idx_c - 1] and cv >= corrs[idx_c + 1]:
                        chosen_lag = min_lag + idx_c
                        break
                if chosen_lag > 0:
                    f0_list.append(8000.0 / chosen_lag)

        if len(f0_list) >= 6:
            f0_list.sort()
            out["f0"] = f0_list[len(f0_list) // 2]
        if bright_list:
            bright_list.sort()
            out["bright_db"] = bright_list[len(bright_list) // 2]
        return out
    except Exception:
        return out


def _compute_voice_match_plan(
    ff: str,
    scene_paths: list[str],
    probes: list[dict[str, Any]],
    scene_subsegs: list[list[tuple[float, float]]],
) -> list[dict[str, float]]:
    """Compute per-scene formant-preserving pitch, brightness, and gain locks to unify multi-scene voices."""
    stats: list[dict[str, float]] = []
    for sp, pr, segs in zip(scene_paths, probes, scene_subsegs):
        if pr.get("has_audio") and segs:
            stats.append(_analyze_scene_voice(ff, sp, segs[0][0], segs[-1][1]))
        else:
            stats.append({"f0": 0.0, "rms_db": -99.0, "bright_db": -99.0})

    valid_f0 = sorted(s["f0"] for s in stats if s["f0"] >= 75.0)
    valid_rms = sorted(s["rms_db"] for s in stats if s["rms_db"] > -60.0)
    valid_br = sorted(s["bright_db"] for s in stats if s["bright_db"] > -40.0)

    ref_f0 = valid_f0[len(valid_f0) // 2] if len(valid_f0) >= 2 else 0.0
    ref_rms = valid_rms[len(valid_rms) // 2] if len(valid_rms) >= 2 else -99.0
    ref_br = valid_br[len(valid_br) // 2] if len(valid_br) >= 2 else -99.0

    plan: list[dict[str, float]] = []
    summary_bits: list[str] = []
    for i, s in enumerate(stats):
        pitch_ratio = 1.0
        if ref_f0 > 0.0 and s["f0"] >= 75.0:
            raw_r = ref_f0 / s["f0"]
            pitch_ratio = max(0.85, min(1.18, raw_r))
            if abs(pitch_ratio - 1.0) < 0.015:
                pitch_ratio = 1.0

        gain_db = 0.0
        if ref_rms > -60.0 and s["rms_db"] > -60.0:
            gain_db = max(-4.5, min(4.5, ref_rms - s["rms_db"]))
            if abs(gain_db) < 0.35:
                gain_db = 0.0

        treble_db = 0.0
        if ref_br > -40.0 and s["bright_db"] > -40.0:
            treble_db = max(-2.8, min(2.8, (ref_br - s["bright_db"]) * 0.65))
            if abs(treble_db) < 0.45:
                treble_db = 0.0

        plan.append({"pitch_ratio": pitch_ratio, "gain_db": gain_db, "treble_db": treble_db, "raw_f0": s["f0"]})
        if s["f0"] > 0:
            summary_bits.append(f"S{i+1}:{s['f0']:.0f}Hz→x{pitch_ratio:.3f}({gain_db:+.1f}dB)")

    if summary_bits and ref_f0 > 0:
        push_log(f"Voice-Lock mục tiêu F0={ref_f0:.1f}Hz | " + ", ".join(summary_bits), "info", "ffmpeg")
    return plan


def _unify_scene_voices_seedvc(
    ff: str,
    scene_paths: list[str],
    probes: list[dict[str, Any]],
    scene_subsegs: list[list[tuple[float, float]]],
    work_dir: pathlib.Path,
    post_cfg: dict[str, Any],
) -> list[str | None]:
    """
    Zero-Shot Speech-to-Speech Voice Unifier (Seed-VC 44.1kHz RMVPE):
    Clones Scene 1's exact vocal identity & timbre onto Scenes 2..N while preserving
    100% Vietnamese pronunciation, 6 lexical tones, and 0.000s-exact 1:1 lip-sync.
    Thread-safe on 3GB VRAM GPUs; gracefully returns [None, ...] if unavailable.
    """
    none_list: list[str | None] = [None] * len(scene_paths)
    if len(scene_paths) < 2 or not probes[0].get("has_audio"):
        return none_list
    studio_root = pathlib.Path(__file__).resolve().parent.parent
    vc_py = studio_root / "tools" / "seed-vc" / ".venv" / "Scripts" / "python.exe"
    vc_script = studio_root / "tools" / "seed-vc" / "unify_scenes.py"
    if not (vc_py.is_file() and vc_script.is_file()):
        return none_list

    vc_dir = work_dir / "seedvc"
    vc_dir.mkdir(parents=True, exist_ok=True)
    ref_wav = vc_dir / "ref_s1.wav"
    s1_segs = scene_subsegs[0] or [(0.0, probes[0]["duration"])]
    ref_start = max(0.0, float(s1_segs[0][0]))
    ref_end = min(float(probes[0]["duration"]), float(s1_segs[-1][1]))
    if ref_end - ref_start < 1.2:
        ref_start, ref_end = 0.0, float(probes[0]["duration"])

    try:
        subprocess.run(
            [
                ff, "-y", "-v", "error",
                "-ss", f"{ref_start:.3f}", "-to", f"{ref_end:.3f}",
                "-i", str(scene_paths[0]),
                "-vn", "-ac", "1", "-ar", "44100", str(ref_wav),
            ],
            check=True,
            timeout=25,
        )
        target_indices: list[int] = []
        src_wavs: list[str] = []
        out_wavs: list[str] = []
        for idx in range(1, len(scene_paths)):
            if not probes[idx].get("has_audio"):
                continue
            sw = vc_dir / f"src_s{idx + 1}.wav"
            ow = vc_dir / f"vc_s{idx + 1}.wav"
            subprocess.run(
                [ff, "-y", "-v", "error", "-i", str(scene_paths[idx]), "-vn", "-ac", "1", "-ar", "44100", str(sw)],
                check=True,
                timeout=25,
            )
            target_indices.append(idx)
            src_wavs.append(str(sw))
            out_wavs.append(str(ow))
        if not src_wavs:
            return none_list

        steps = int(post_cfg.get("voice_clone_steps") or 25)
        cfg_rate = float(post_cfg.get("voice_clone_cfg_rate") or 0.65)
        use_f0 = bool(post_cfg.get("voice_clone_f0", True))
        cmd = [
            str(vc_py), "-u", str(vc_script),
            "--ref", str(ref_wav),
            "--sources", *src_wavs,
            "--outputs", *out_wavs,
            "--steps", str(max(10, min(40, steps))),
            "--cfg-rate", f"{cfg_rate:.2f}",
        ]
        if use_f0:
            cmd.append("--f0-condition")

        push_log(f"Seed-VC 44.1kHz đang đồng nhất âm sắc {len(src_wavs)} phân cảnh theo giọng cảnh 1...", "info", "ffmpeg")
        with _SEEDVC_LOCK:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=360)
        if proc.returncode != 0:
            err_tail = (proc.stderr or proc.stdout or "")[-300:]
            push_log(f"Seed-VC lỗi (fallback rubberband): {err_tail}", "warn", "ffmpeg")
            return none_list

        result: list[str | None] = [None] * len(scene_paths)
        for idx, ow_str in zip(target_indices, out_wavs):
            p_ow = pathlib.Path(ow_str)
            if p_ow.is_file() and p_ow.stat().st_size > 16000:
                result[idx] = ow_str
            else:
                push_log(f"Seed-VC thiếu file đầu ra cảnh {idx + 1}, fallback bản gốc.", "warn", "ffmpeg")
                return none_list
        push_log(f"Seed-VC đồng nhất giọng 44.1kHz hoàn tất ({len(src_wavs)} cảnh khớp giọng cảnh 1).", "info", "ffmpeg")
        return result
    except Exception as exc:
        push_log(f"Seed-VC ngoại lệ (fallback rubberband): {exc}", "warn", "ffmpeg")
        return none_list


def render_final_video(
    scene_paths: list[str],
    scenes_meta: list[dict[str, Any]],
    post_cfg: dict[str, Any],
    output_mp4: pathlib.Path,
    output_srt: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    Single-pass FFmpeg assembler:
    normalize + 1080p upscale + concat filter + corner product slideshow (5 layouts)
    + optional Postfully comment card + ASS karaoke subtitles (16 presets) + health disclaimer
    + loudnorm -16 LUFS + optional BGM/external voiceover + GPU auto-encode (with CPU fallback).
    """
    if not scene_paths:
        raise ValueError("Danh sách clip phân cảnh trống.")
    for sp in scene_paths:
        if not pathlib.Path(sp).is_file():
            raise FileNotFoundError(f"Thiếu tệp phân cảnh: {sp}")

    res_str = str(post_cfg.get("target_resolution") or "1080x1920").lower()
    m_res = re.match(r"(\d+)\s*[x×]\s*(\d+)", res_str)
    W, H = (int(m_res.group(1)), int(m_res.group(2))) if m_res else (1080, 1920)
    fps = int(post_cfg.get("fps") or 30)

    probes = [probe_video(p) for p in scene_paths]
    speed = min(1.5, max(0.8, float(post_cfg.get("playback_speed") or 1.0)))
    use_speed = abs(speed - 1.0) > 0.01
    ff = find_ffmpeg()
    trim_silence = bool(post_cfg.get("trim_scene_silence", True))
    smooth_trans = bool(post_cfg.get("smooth_transitions", True))
    # Preserve natural 0.2–0.75s breathing/3-beat nod pauses while trimming awkward dead-air stalls > 0.95s
    raw_max_pause = float(post_cfg.get("max_internal_pause_sec") or 0.45)
    max_pause = max(raw_max_pause, 0.95) if smooth_trans else raw_max_pause
    n_scenes_tot = len(scene_paths)
    scene_subsegs: list[list[tuple[float, float]]] = [
        _extract_speech_segments(
            ff,
            p,
            pr["duration"],
            max_internal_pause=max_pause,
            is_final_scene=(sc_i == n_scenes_tot - 1),
        )
        if (trim_silence and pr["has_audio"])
        else [(0.0, pr["duration"])]
        for sc_i, (p, pr) in enumerate(zip(scene_paths, probes))
    ]
    seg_out_durs: list[float] = []
    for segs in scene_subsegs:
        for b0, b1 in segs:
            seg_out_durs.append(max(0.25, (b1 - b0) / speed))

    # Talking-head TikTok videos transition most naturally with clean hard video cuts
    # (no opacity xfade double-exposure ghosting) paired with gentle 15ms audio micro-fades
    # and preserved natural breathing pauses. Only use video xfade if explicitly requested.
    use_video_xfade = bool(post_cfg.get("video_crossfade", False))
    req_xf = float(post_cfg.get("scene_transition_sec", 0.14)) if (smooth_trans and use_video_xfade) else 0.0
    use_xfade = smooth_trans and use_video_xfade and req_xf >= 0.04 and len(seg_out_durs) > 1 and min(seg_out_durs) > req_xf * 3.0
    xf_dur = round(min(0.25, req_xf), 3) if use_xfade else 0.0

    # Compute effective per-scene durations accounting for xfade overlap so ASS subs & overlays stay frame-accurate
    raw_scene_durs = [max(0.25, sum((b1 - b0) / speed for b0, b1 in segs)) for segs in scene_subsegs]
    if use_xfade:
        scene_durs = []
        seg_cursor = 0
        tot_segs = len(seg_out_durs)
        for sc_i, segs in enumerate(scene_subsegs):
            k_s = len(segs)
            raw_d = raw_scene_durs[sc_i]
            # Subtract xf_dur for every transition boundary owned by this scene's segments (except the final segment)
            n_bounds = sum(1 for m in range(k_s) if (seg_cursor + m) < tot_segs - 1)
            scene_durs.append(max(0.25, raw_d - n_bounds * xf_dur))
            seg_cursor += k_s
    else:
        scene_durs = raw_scene_durs
    total_dur = sum(scene_durs)

    ext_vo_preview = str(post_cfg.get("external_voice_path") or "").strip()
    voice_clone_req = bool(post_cfg.get("voice_clone_unify", True)) and not ext_vo_preview and len(scene_paths) > 1
    voice_match = bool(post_cfg.get("voice_consistency_match", True)) and not ext_vo_preview and len(scene_paths) > 1

    work_dir = pathlib.Path(tempfile.mkdtemp(prefix="muse_ff_"))
    try:
        vc_audio_paths: list[str | None] = (
            _unify_scene_voices_seedvc(ff, scene_paths, probes, scene_subsegs, work_dir, post_cfg)
            if voice_clone_req
            else [None] * len(scene_paths)
        )
        vc_applied = any(p is not None for p in vc_audio_paths)

        eff_audio_sources = [vc_audio_paths[i] or scene_paths[i] for i in range(len(scene_paths))]
        if vc_applied:
            # Seed-VC RMVPE already unified speaker timbre + F0 median to Scene 1;
            # keep gentle RMS loudness matching only (zero rubberband pitch distortion).
            rms_vals: list[float] = []
            for a_src_p, pr, segs in zip(eff_audio_sources, probes, scene_subsegs):
                if pr.get("has_audio") and segs:
                    st_a = _analyze_scene_voice(ff, a_src_p, segs[0][0], segs[-1][1])
                    rms_vals.append(st_a.get("rms_db", -99.0))
                else:
                    rms_vals.append(-99.0)
            ref_rms = rms_vals[0] if rms_vals and rms_vals[0] > -60.0 else -16.0
            voice_plan = [
                {
                    "pitch_ratio": 1.0,
                    "gain_db": max(-5.0, min(5.0, ref_rms - r_db)) if (i > 0 and r_db > -60.0 and abs(ref_rms - r_db) >= 0.35) else 0.0,
                    "treble_db": 0.0,
                    "raw_f0": 0.0,
                }
                for i, r_db in enumerate(rms_vals)
            ]
            has_rb = False
        else:
            has_rb = _has_rubberband(ff) if voice_match else False
            voice_plan = _compute_voice_match_plan(ff, scene_paths, probes, scene_subsegs) if voice_match else [
                {"pitch_ratio": 1.0, "gain_db": 0.0, "treble_db": 0.0, "raw_f0": 0.0} for _ in scene_paths
            ]

        inputs: list[str] = []
        fparts: list[str] = []
        for sp in scene_paths:
            inputs.extend(["-i", str(sp)])
        n_sc = len(scene_paths)
        next_in = n_sc
        a_in_indices: list[int] = list(range(n_sc))
        for idx, vc_p in enumerate(vc_audio_paths):
            if vc_p:
                inputs.extend(["-i", str(vc_p)])
                a_in_indices[idx] = next_in
                next_in += 1

        # 1. Scene inputs + trim dead air + normalize + upscale to 1080p + voice consistency lock
        v_spd = f"setpts=PTS/{speed:.4f}," if use_speed else ""
        a_spd = f",atempo={speed:.4f}" if use_speed else ""
        flat_v_labels: list[str] = []
        flat_a_labels: list[str] = []
        sub_idx = 0
        for idx, (sp, pr, segs) in enumerate(zip(scene_paths, probes, scene_subsegs)):
            a_idx = a_in_indices[idx]
            vp = voice_plan[idx] if idx < len(voice_plan) else {"pitch_ratio": 1.0, "gain_db": 0.0, "treble_db": 0.0}
            p_ratio = float(vp.get("pitch_ratio") or 1.0)
            g_db = float(vp.get("gain_db") or 0.0)
            t_db = float(vp.get("treble_db") or 0.0)
            k_seg = len(segs)
            if k_seg > 1:
                v_splits = "".join(f"[vsp_{idx}_{m}]" for m in range(k_seg))
                fparts.append(f"[{idx}:v]split={k_seg}{v_splits}")
                if pr["has_audio"]:
                    a_splits = "".join(f"[asp_{idx}_{m}]" for m in range(k_seg))
                    fparts.append(f"[{a_idx}:a]asplit={k_seg}{a_splits}")
            for m, (b0, b1) in enumerate(segs):
                seg_out_dur = max(0.08, (b1 - b0) / speed)
                afade_d = 0.015 if smooth_trans else 0.006
                fade_out_st = max(0.0, seg_out_dur - afade_d)
                vlbl = f"v{sub_idx}"
                albl = f"a{sub_idx}"
                v_src = f"[vsp_{idx}_{m}]" if k_seg > 1 else f"[{idx}:v]"
                a_src = f"[asp_{idx}_{m}]" if k_seg > 1 else f"[{a_idx}:a]"
                tb_fix = ",settb=AVTB" if use_xfade else ""
                fparts.append(
                    f"{v_src}trim=start={b0:.3f}:end={b1:.3f},setpts=PTS-STARTPTS,"
                    f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={W}:{H},setsar=1,{v_spd}fps={fps},format=yuv420p{tb_fix}[{vlbl}]"
                )
                if pr["has_audio"]:
                    # Combine tempo + formant-preserving pitch match in a single studio-quality rubberband pass
                    use_rb_seg = has_rb and seg_out_dur >= 0.35 and (abs(p_ratio - 1.0) >= 0.015 or (voice_match and use_speed))
                    if use_rb_seg:
                        a_time_pitch = (
                            f",rubberband=tempo={speed:.4f}:pitch={p_ratio:.4f}"
                            f":formant=preserved:pitchq=consistency:transients=mixed:channels=together"
                        )
                    else:
                        a_time_pitch = a_spd
                    a_tone = ""
                    if voice_match:
                        a_tone += ",highpass=f=85,equalizer=f=230:t=q:w=1.2:g=0.6,equalizer=f=3000:t=q:w=1.5:g=0.9"
                        if abs(t_db) >= 0.45:
                            a_tone += f",treble=g={t_db:+.1f}:f=2500"
                        if abs(g_db) >= 0.35:
                            a_tone += f",volume={g_db:+.2f}dB"
                    if use_xfade:
                        fparts.append(
                            f"{a_src}aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                            f"atrim=start={b0:.3f}:end={b1:.3f},asetpts=PTS-STARTPTS{a_time_pitch}{a_tone}[{albl}]"
                        )
                    else:
                        fparts.append(
                            f"{a_src}aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                            f"atrim=start={b0:.3f}:end={b1:.3f},asetpts=PTS-STARTPTS{a_time_pitch}{a_tone},"
                            f"afade=t=in:st=0:d={afade_d:.3f},afade=t=out:st={fade_out_st:.3f}:d={afade_d:.3f}[{albl}]"
                        )
                else:
                    fparts.append(
                        f"anullsrc=channel_layout=stereo:sample_rate=44100,"
                        f"atrim=0:{seg_out_dur:.3f},asetpts=PTS-STARTPTS[{albl}]"
                    )
                flat_v_labels.append(f"[{vlbl}]")
                flat_a_labels.append(f"[{albl}]")
                sub_idx += 1

        if sub_idx > 1 and use_xfade:
            # Silky-smooth micro-dissolve (xfade + acrossfade) eliminating abrupt visual/audio jerks
            cur_v = "v0"
            cur_a = "a0"
            cum_d = seg_out_durs[0]
            for j in range(1, sub_idx):
                off = max(0.05, cum_d - xf_dur)
                nv = f"vxf{j}" if j < sub_idx - 1 else "vcat"
                na = f"axf{j}" if j < sub_idx - 1 else "acat"
                fparts.append(f"[{cur_v}][v{j}]xfade=transition=fade:duration={xf_dur:.3f}:offset={off:.3f}[{nv}]")
                fparts.append(f"[{cur_a}][a{j}]acrossfade=d={xf_dur:.3f}:c1=tri:c2=tri[{na}]")
                cur_v, cur_a = nv, na
                cum_d = off + seg_out_durs[j]
            v_cur, a_cur = "vcat", "acat"
        elif sub_idx > 1:
            v_in = "".join(flat_v_labels)
            a_in = "".join(flat_a_labels)
            fparts.append(f"{v_in}concat=n={sub_idx}:v=1:a=0[vcat]")
            fparts.append(f"{a_in}concat=n={sub_idx}:v=0:a=1[acat]")
            v_cur, a_cur = "vcat", "acat"
        else:
            v_cur, a_cur = "v0", "a0"

        # 2. Corner Product Slideshow Overlay (up to 5 real product images)
        ov_cfg = post_cfg.get("product_slide_overlay") or {}
        ov_layout = str(ov_cfg.get("layout") or "top_left")
        ov_imgs = [p for p in (ov_cfg.get("images") or []) if isinstance(p, str) and pathlib.Path(p).is_file()][:5]
        if ov_cfg.get("enabled", True) and ov_layout != "none" and ov_imgs:
            box, xy, marks = _compute_overlay_schedule(
                ov_layout,
                scene_durs,
                len(ov_imgs),
                ov_cfg.get("box_size"),
                ov_cfg.get("start_sec"),
                ov_cfg.get("end_sec"),
            )
            border_pad = 12 if ov_layout in ("cta_white_card", "top_left", "top_left_compact", "top_right_compact") else 0
            for j, img_p in enumerate(ov_imgs):
                inputs.extend(["-loop", "1", "-t", f"{total_dur:.2f}", "-i", img_p])
                t_s, t_e = marks[j]
                fade_d = min(0.25, max(0.05, (t_e - t_s) / 6.0))
                if border_pad:
                    pad_c = "white@0.94"
                    fparts.append(
                        f"[{next_in}:v]scale={box}:{box}:force_original_aspect_ratio=decrease,"
                        f"pad={box + border_pad}:{box + border_pad}:(ow-iw)/2:(oh-ih)/2:color={pad_c},"
                        f"format=rgba,fade=t=in:st={t_s:.2f}:d={fade_d:.2f}:alpha=1,"
                        f"fade=t=out:st={max(t_s, t_e - fade_d):.2f}:d={fade_d:.2f}:alpha=1[ov{j}]"
                    )
                else:
                    fparts.append(
                        f"[{next_in}:v]scale={box}:{box}:force_original_aspect_ratio=decrease,"
                        f"pad={box}:{box}:(ow-iw)/2:(oh-ih)/2:color=black@0.0,format=rgba[ov{j}]"
                    )
                fparts.append(
                    f"[{v_cur}][ov{j}]overlay={xy}:eof_action=repeat:enable='between(t,{t_s:.2f},{t_e:.2f})'[vm{j}]"
                )
                v_cur = f"vm{j}"
                next_in += 1

        # 2.5. Dynamic 3-Layer B-Roll Video/Image Card Overlay (Template 04 / Standard #19)
        # Strictly enforces Speaker Face-Safe placement (NEVER covers speaking KOC face/chin, comment card, or subtitles).
        broll_cfg = post_cfg.get("broll_overlay") or {}
        broll_items = [
            it for it in (broll_cfg.get("overlays") or [])
            if isinstance(it, dict) and str(it.get("src") or "").strip() and pathlib.Path(str(it["src"])).is_file()
        ]
        broll_box_info: dict[str, Any] = {}
        if broll_cfg.get("enabled", bool(broll_items)) and broll_items:
            from .broll_researcher import compute_face_safe_card_box, detect_speaker_face_bounds

            cmt_peek = post_cfg.get("comment_card") or {}
            cmt_end_guard = float(cmt_peek.get("end_sec") or 5.5) + 0.10 if cmt_peek.get("enabled") else 0.0
            sub_peek = post_cfg.get("subtitle") or {}
            disc_peek = post_cfg.get("health_disclaimer") or {}
            dim_peek = post_cfg.get("product_dimensions")
            has_dim_peek = bool(
                (isinstance(dim_peek, str) and dim_peek.strip())
                or (isinstance(dim_peek, dict) and dim_peek.get("enabled", True) and str(dim_peek.get("text") or "").strip())
            )
            avoid_face = bool(broll_cfg.get("avoid_speaker_face", True))
            char_id_hint = str(broll_cfg.get("character_id") or post_cfg.get("character_id") or "")
            if avoid_face:
                face_info = detect_speaker_face_bounds(scene_paths, target_w=W, target_h=H, character_id=char_id_hint)
                chin_y = int(face_info["chin_y"])
            else:
                chin_y = int(broll_cfg.get("chin_y") or 780)

            broll_box_info = compute_face_safe_card_box(
                chin_y=chin_y,
                canvas_w=W,
                canvas_h=H,
                requested_w=int(broll_cfg.get("card_w") or 680),
                requested_h=int(broll_cfg.get("card_h") or 560),
                has_subtitles=bool(sub_peek.get("enabled", True)),
                has_health_disclaimer=bool(disc_peek.get("enabled")),
                has_product_dimensions=has_dim_peek,
                min_chin_clearance=int(broll_cfg.get("min_chin_clearance") or 68),
                min_sub_clearance=int(broll_cfg.get("min_sub_clearance") or 68),
                explicit_cy=broll_cfg.get("card_y"),
            )
            cw_b = broll_box_info["cw"]
            ch_b = broll_box_info["ch"]
            cx_b = broll_box_info["cx"]
            cy_b = broll_box_info["cy"]
            radius_b = int(broll_cfg.get("radius") or 34)
            pad_b = int(broll_cfg.get("shadow_pad") or 28)
            fade_b = float(broll_cfg.get("fade_sec") or 0.25)

            # Filter/clamp any B-Roll beat that collides with the active Comment Card window or exceeds total_dur
            valid_beats: list[dict[str, Any]] = []
            for it in broll_items[:12]:
                os_t = float(it.get("out_start") or 0.0)
                od_t = max(0.8, float(it.get("out_dur") or 2.4))
                if cmt_end_guard > 0 and os_t < cmt_end_guard:
                    shift = cmt_end_guard - os_t
                    if od_t - shift < 1.0:
                        continue
                    os_t = cmt_end_guard
                    od_t = round(od_t - shift, 2)
                if os_t >= total_dur - 0.8:
                    continue
                od_t = round(min(od_t, total_dur - os_t - 0.15), 2)
                if od_t < 0.7:
                    continue
                valid_beats.append({**it, "_os": os_t, "_od": od_t})

            if valid_beats:
                mask_p, frame_p = _make_broll_mask_and_frame(cw_b, ch_b, work_dir, radius=radius_b, pad=pad_b)
                b_in_indices: list[int] = []
                for it in valid_beats:
                    src_p = pathlib.Path(str(it["src"]))
                    is_img = str(it.get("media_type") or "").lower() == "image" or src_p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                    if is_img:
                        inputs.extend(["-loop", "1", "-t", f"{it['_od']:.2f}", "-i", str(src_p)])
                    else:
                        ss_t = max(0.0, float(it.get("ss") or 0.0))
                        pts_m = max(0.5, min(2.0, float(it.get("pts_mult") or 1.05)))
                        rd_t = max(0.5, float(it.get("read_dur") or (it["_od"] * pts_m + 0.2)))
                        inputs.extend(["-ss", f"{ss_t:.2f}", "-t", f"{rd_t:.2f}", "-i", str(src_p)])
                    b_in_indices.append(next_in)
                    next_in += 1

                inputs.extend(["-loop", "1", "-i", str(mask_p)])
                m_idx = next_in
                next_in += 1
                inputs.extend(["-loop", "1", "-i", str(frame_p)])
                f_idx = next_in
                next_in += 1

                n_b = len(valid_beats)
                if n_b == 1:
                    fparts.append(f"[{m_idx}:v]format=gray[brm1]")
                    fparts.append(f"[{f_idx}:v]format=rgba[brf1]")
                else:
                    fparts.append(f"[{m_idx}:v]format=gray,split={n_b}" + "".join(f"[brm{i}]" for i in range(1, n_b + 1)))
                    fparts.append(f"[{f_idx}:v]format=rgba,split={n_b}" + "".join(f"[brf{i}]" for i in range(1, n_b + 1)))

                for i, (it, bin_i) in enumerate(zip(valid_beats, b_in_indices), 1):
                    src_p = pathlib.Path(str(it["src"]))
                    is_img = str(it.get("media_type") or "").lower() == "image" or src_p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                    os_t = it["_os"]
                    od_t = it["_od"]
                    oe_t = os_t + od_t
                    fo_st = max(fade_b + 0.05, od_t - fade_b)
                    crop_e = str(it.get("crop_expr") or "").strip()
                    crop_prefix = f"{crop_e}," if crop_e else ""
                    if is_img:
                        # Smooth Ken Burns subtle zoom-in (1.0 -> 1.07x) for static product/illustration B-Roll
                        n_fr = max(15, int(round(od_t * fps)))
                        fparts.append(
                            f"[{bin_i}:v]{crop_prefix}"
                            f"scale={cw_b * 2}:{ch_b * 2}:force_original_aspect_ratio=increase:flags=lanczos,"
                            f"crop={cw_b * 2}:{ch_b * 2},"
                            f"zoompan=z='min(1.08,1.0+0.07*on/{n_fr})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n_fr}:s={cw_b}x{ch_b}:fps={fps},"
                            f"trim=duration={od_t:.2f},setpts=PTS-STARTPTS,eq=contrast=1.02:saturation=1.04,format=rgba[brc{i}_rgb]"
                        )
                    else:
                        pts_m = max(0.5, min(2.0, float(it.get("pts_mult") or 1.05)))
                        pts_expr = f"(PTS-STARTPTS)/{pts_m:.3f}" if abs(pts_m - 1.0) > 0.005 else "PTS-STARTPTS"
                        fparts.append(
                            f"[{bin_i}:v]{crop_prefix}"
                            f"scale={cw_b}:{ch_b}:force_original_aspect_ratio=increase:flags=lanczos,"
                            f"crop={cw_b}:{ch_b},setpts={pts_expr},fps={fps},trim=duration={od_t:.2f},"
                            f"eq=contrast=1.03:saturation=1.05,format=rgba[brc{i}_rgb]"
                        )
                    fparts.append(f"[brc{i}_rgb][brm{i}]alphamerge[brc{i}_rnd]")
                    fparts.append(
                        f"[brc{i}_rnd]fade=t=in:st=0:d={fade_b:.2f}:alpha=1,"
                        f"fade=t=out:st={fo_st:.2f}:d={fade_b:.2f}:alpha=1,"
                        f"setpts=PTS+{os_t:.2f}/TB[brc{i}_rdy]"
                    )
                    fparts.append(
                        f"[brf{i}]trim=duration={od_t:.2f},fps={fps},setpts=PTS-STARTPTS,"
                        f"fade=t=in:st=0:d={fade_b:.2f}:alpha=1,"
                        f"fade=t=out:st={fo_st:.2f}:d={fade_b:.2f}:alpha=1,"
                        f"setpts=PTS+{os_t:.2f}/TB[brf{i}_rdy]"
                    )
                    fparts.append(
                        f"[{v_cur}][brc{i}_rdy]overlay={cx_b}:{cy_b}:enable='between(t,{os_t:.2f},{oe_t:.2f})':eof_action=pass[brtmp{i}]"
                    )
                    fparts.append(
                        f"[brtmp{i}][brf{i}_rdy]overlay={cx_b - pad_b}:{cy_b - pad_b}:enable='between(t,{os_t:.2f},{oe_t:.2f})':eof_action=pass[brv{i}]"
                    )
                    v_cur = f"brv{i}"
                push_log(
                    f"[B-Roll] Đã ghép {n_b} nhịp overlay 3 tầng an toàn mặt KOC (chin_y={broll_box_info['chin_y']}, card={cw_b}x{ch_b} tại y={cy_b}, gap={broll_box_info['chin_gap']}px).",
                    "info",
                    "ffmpeg",
                )

        # 3. TikTok Postfully Comment Card Overlay
        cmt_cfg = post_cfg.get("comment_card") or {}
        if cmt_cfg.get("enabled"):
            cmt_png = work_dir / "comment_card.png"
            render_comment_card_png(cmt_cfg, cmt_png)
            inputs.extend(["-loop", "1", "-t", f"{total_dur:.2f}", "-i", str(cmt_png)])
            cx = str(cmt_cfg.get("pos_x") or "48")
            if cx == "center":
                cx = "(W-w)/2"
            cy = str(cmt_cfg.get("pos_y") or 840)
            cs = float(cmt_cfg.get("start_sec") or 0.0)
            ce = float(cmt_cfg.get("end_sec") or min(4.9, total_dur))
            fparts.append(f"[{next_in}:v]scale='min(960,iw)':-1,format=rgba[vcmt]")
            fparts.append(f"[{v_cur}][vcmt]overlay={cx}:{cy}:eof_action=repeat:enable='between(t,{cs:.2f},{ce:.2f})'[vcmt_out]")
            v_cur = "vcmt_out"
            next_in += 1

        # 4. ASS Karaoke Subtitles + Optional Health Disclaimer + Product Dimensions Strip (Standard #20)
        sub_cfg = post_cfg.get("subtitle") or {}
        disc_cfg = post_cfg.get("health_disclaimer") or {}
        dim_cfg = post_cfg.get("product_dimensions")
        has_dim = bool(
            (isinstance(dim_cfg, str) and dim_cfg.strip())
            or (isinstance(dim_cfg, dict) and dim_cfg.get("enabled", True) and str(dim_cfg.get("text") or "").strip())
        )
        if sub_cfg.get("enabled", True) or disc_cfg.get("enabled") or has_dim:
            ass_p = work_dir / "subs.ass"
            build_ass_and_srt(
                scene_durs,
                scenes_meta if sub_cfg.get("enabled", True) else [],
                str(sub_cfg.get("template_id") or "SUB-001"),
                W,
                H,
                ass_p,
                srt_out=output_srt,
                health_disclaimer=disc_cfg if disc_cfg.get("enabled") else None,
                product_dimensions=dim_cfg if has_dim else None,
            )
            fparts.append(f"[{v_cur}]ass='{_escape_ffmpeg_path(str(ass_p))}'[vsub]")
            v_cur = "vsub"

        # 5. Audio: optional external voiceover, optional BGM, loudnorm -16 LUFS
        ext_vo = str(post_cfg.get("external_voice_path") or "")
        if ext_vo and pathlib.Path(ext_vo).is_file():
            inputs.extend(["-i", ext_vo])
            fparts.append(
                f"[{next_in}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f}[aext]"
            )
            fparts.append(f"[{a_cur}]volume=0.18[aorig_low]")
            fparts.append(f"[aext][aorig_low]amix=inputs=2:duration=first:normalize=0[avo_mix]")
            a_cur = "avo_mix"
            next_in += 1

        bgm_cfg = post_cfg.get("bgm") or {}
        bgm_file = str(bgm_cfg.get("file") or "")
        if bgm_cfg.get("enabled") and bgm_file and pathlib.Path(bgm_file).is_file():
            inputs.extend(["-stream_loop", "-1", "-i", bgm_file])
            bvol = float(bgm_cfg.get("volume") or 0.18)
            fparts.append(
                f"[{next_in}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"atrim=0:{total_dur:.3f},afade=t=out:st={max(0.0, total_dur - 1.2):.2f}:d=1.2,volume={bvol:.2f}[abgm]"
            )
            fparts.append(f"[{a_cur}][abgm]amix=inputs=2:duration=first:normalize=0[abgm_mix]")
            a_cur = "abgm_mix"
            next_in += 1

        if post_cfg.get("audio_loudnorm", True):
            fparts.append(f"[{a_cur}]loudnorm=I=-16:TP=-1.5:LRA=11[aout]")
            a_cur = "aout"

        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = output_mp4.with_suffix(".rendering.mp4")

        st = load_settings()
        req_enc = str(post_cfg.get("encoder") or st.get("video_encoder") or "auto")
        chosen_enc = detect_gpu_encoder() if req_enc == "auto" else req_enc

        def _build_enc_args(enc: str) -> list[str]:
            if enc == "h264_nvenc":
                return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20", "-pix_fmt", "yuv420p"]
            if enc == "h264_amf":
                return ["-c:v", "h264_amf", "-usage", "high_quality", "-quality", "quality", "-b:v", "12M", "-pix_fmt", "yuv420p"]
            if enc == "h264_qsv":
                return ["-c:v", "h264_qsv", "-global_quality", "20", "-pix_fmt", "yuv420p"]
            return ["-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p"]

        fc_str = ";".join(fparts)
        used_enc = chosen_enc
        for attempt_enc in ([chosen_enc, "libx264"] if chosen_enc != "libx264" else ["libx264"]):
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "warning",
                *inputs,
                "-filter_complex", fc_str,
                "-map", f"[{v_cur}]", "-map", f"[{a_cur}]",
                *_build_enc_args(attempt_enc),
                "-r", str(fps),
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                "-movflags", "+faststart",
                str(tmp_out),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=360)
            if r.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 1000:
                used_enc = attempt_enc
                break
            if attempt_enc == "libx264":
                raise RuntimeError(f"FFmpeg render thất bại: {r.stderr[-600:]}")
            push_log(f"GPU encoder {attempt_enc} lỗi, tự động chuyển sang libx264 CPU.", "warn", "ffmpeg")

        os.replace(tmp_out, output_mp4)
        final_probe = probe_video(output_mp4)
        push_log(
            f"Xuất Final {output_mp4.name} ({final_probe['width']}x{final_probe['height']}, {final_probe['duration']:.1f}s, {used_enc})",
            "info",
            "ffmpeg",
        )
        return {
            "video_path": str(output_mp4),
            "srt_path": str(output_srt) if output_srt and output_srt.is_file() else "",
            "encoder": used_enc,
            "broll_box": broll_box_info,
            **final_probe,
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _make_broll_mask_and_frame(
    cw: int,
    ch: int,
    work_dir: pathlib.Path,
    radius: int = 34,
    pad: int = 28,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Build rounded-corner alpha mask + crisp white border + soft drop shadow frame PNGs."""
    mask_img = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(mask_img).rounded_rectangle([0, 0, cw - 1, ch - 1], radius=radius, fill=255)
    mask_path = work_dir / f"broll_mask_{cw}x{ch}.png"
    mask_img.save(mask_path)

    fw, fh = cw + 2 * pad, ch + 2 * pad
    shadow = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [pad, pad + 6, pad + cw - 1, pad + ch - 1 + 6],
        radius=radius,
        fill=(0, 0, 0, 145),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14))
    sp = shadow.load()
    mp = mask_img.load()
    for y in range(ch):
        for x in range(cw):
            if mp[x, y] > 200:
                sp[pad + x, pad + y] = (0, 0, 0, 0)

    border = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        [pad - 2, pad - 2, pad + cw + 1, pad + ch + 1],
        radius=radius + 2,
        outline=(255, 255, 255, 242),
        width=5,
    )
    frame_path = work_dir / f"broll_frame_{cw}x{ch}.png"
    Image.alpha_composite(shadow, border).save(frame_path)
    return mask_path, frame_path


def apply_broll_overlay_to_video(
    base_video_path: str | pathlib.Path,
    output_mp4: str | pathlib.Path,
    overlays: list[dict[str, Any]],
    character_id: str = "",
    has_subtitles: bool = True,
    has_comment_card: bool = False,
    comment_card_end_sec: float = 5.5,
    card_w: int = 680,
    card_h: int = 560,
    avoid_speaker_face: bool = True,
    subtitle_cfg: dict[str, Any] | None = None,
    scenes_meta: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Fast-Remux standalone utility: apply 3-layer face-safe B-Roll overlays (and optional
    ASS Karaoke subtitles) onto ANY already-rendered MP4 video without touching Muse AI.
    """
    base_p = pathlib.Path(base_video_path)
    out_p = pathlib.Path(output_mp4)
    if not base_p.is_file():
        raise FileNotFoundError(f"Không tìm thấy video gốc: {base_p}")
    pr = probe_video(base_p)
    post_cfg: dict[str, Any] = {
        "target_resolution": f"{pr['width']}x{pr['height']}",
        "fps": 30,
        "playback_speed": 1.0,
        "trim_scene_silence": False,
        "smooth_transitions": False,
        "voice_clone_unify": False,
        "voice_consistency_match": False,
        "audio_loudnorm": False,
        "product_slide_overlay": {"enabled": False, "layout": "none", "images": []},
        "comment_card": {"enabled": False, "end_sec": comment_card_end_sec if has_comment_card else 0.0},
        "subtitle": subtitle_cfg or {"enabled": False},
        "broll_overlay": {
            "enabled": True,
            "character_id": character_id,
            "avoid_speaker_face": avoid_speaker_face,
            "card_w": card_w,
            "card_h": card_h,
            "overlays": overlays,
        },
    }
    if has_comment_card:
        # Preserve comment window guard without re-drawing an already burned-in comment card
        for it in post_cfg["broll_overlay"]["overlays"]:
            if float(it.get("out_start") or 0.0) < comment_card_end_sec + 0.1:
                it["out_start"] = round(comment_card_end_sec + 0.1, 2)
    return render_final_video(
        scene_paths=[str(base_p)],
        scenes_meta=scenes_meta or [],
        post_cfg=post_cfg,
        output_mp4=out_p,
        output_srt=None,
    )
