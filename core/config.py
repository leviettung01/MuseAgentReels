import asyncio
import collections
import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import threading
import time
from typing import Any

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
ASSETS_DIR = ROOT_DIR / "assets"
CHARACTERS_ASSET_DIR = ASSETS_DIR / "characters"
TEMPLATES_DIR = ROOT_DIR / "templates"
STATIC_DIR = ROOT_DIR / "static"
REELS_EXT_DIR = ROOT_DIR / "fb_reels_extension"
PROJECTS_DIR = DATA_DIR / "projects"
JOBS_DIR = DATA_DIR / "jobs"
MEDIA_DIR = DATA_DIR / "media"
PROFILES_DIR = DATA_DIR / "chrome_profiles"
FB_VIA_PROFILES_DIR = DATA_DIR / "fb_via_profiles"
OUTPUT_DIR = DATA_DIR / "final_videos"
RESEARCH_DOWNLOADS_DIR = DATA_DIR / "research_downloads"
BROLL_LIBRARY_DIR = DATA_DIR / "broll_library"
MODELS_DIR = ASSETS_DIR / "models"
SETTINGS_FILE = DATA_DIR / "settings.json"
DB_FILE = DATA_DIR / "studio.db"
MCP_AUDIT_FILE = DATA_DIR / "mcp_audit.jsonl"

for _d in (
    DATA_DIR,
    PROJECTS_DIR,
    JOBS_DIR,
    MEDIA_DIR,
    MEDIA_DIR / "anchors",
    MEDIA_DIR / "scenes",
    MEDIA_DIR / "characters",
    MEDIA_DIR / "thumbnails",
    PROFILES_DIR,
    FB_VIA_PROFILES_DIR,
    OUTPUT_DIR,
    RESEARCH_DOWNLOADS_DIR,
    BROLL_LIBRARY_DIR,
    BROLL_LIBRARY_DIR / "products",
    BROLL_LIBRARY_DIR / "symptoms",
    BROLL_LIBRARY_DIR / "ingredients",
    MODELS_DIR,
):
    _d.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("MUSE_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MUSE_AGENT_PORT", "18630"))

DEFAULT_SETTINGS: dict[str, Any] = {
    "api_key": "",
    "mcp_enabled": True,
    "mcp_token": "",
    "execution_backend": "auto",  # "auto" | "multi_profile_cdp" | "muse2api"
    "muse2api_base": "http://127.0.0.1:18610",
    "muse2api_key": "m2a_muse2api_secret_key_2026",
    "global_max_concurrency": 15,
    "img_threads_per_account": 1,
    "vid_threads_per_account": 2,
    "enable_tail_racing": True,
    "clip_max_retries": 3,
    "image_candidates": 1,
    "keepalive_interval_sec": 900,
    "enforce_us_ca_proxy": False,
    "headless_workers": True,
    "video_encoder": "auto",  # "auto" | "h264_nvenc" | "h264_amf" | "libx264"
    "default_fps": 30,
    "default_resolution": "1080x1920",
    "tiktok_chrome_cdp_port": 9222,
    "luuvan_api_key": "",
    "vbee_app_id": "",
    "vbee_token": "",
    "vbee_voice_code": "n_hanoi_female_vanpi_news_vc",
    "kalodata_token": "",
    "kalodata_trial_mode": True,
    "chocode_api_key": "",
    "chocode_shopee_api_key": "",
    "shopee_affiliate_id": "",
    "shopee_app_id": "",
    "shopee_app_secret": "",
    "web_vault_capture_url": "",
    "cloudflare_tunnel_token": "",
    "public_mcp_base_url": "",
    "auto_start_muse_tunnel": False,
    "reels_scheduler_enabled": False,
    "reels_cooldown_min_sec": 90,
    "reels_cooldown_max_sec": 180,
    "reels_jitter_max_sec": 60,
    "reels_comment_delay_min_sec": 15,
    "reels_comment_delay_max_sec": 40,
    "reels_dedupe_scope": "page",  # "page" | "profile" | "none"
    "link_custom_domain": "",
    "fb_graph_read_token": "",
    "meta_ad_library_token": "",
    "inbox_max_replies_per_page_day": 25,
    "spy_profile_name": "",
    "gpm_api_base": "http://127.0.0.1:19995",
    "adspower_api_base": "http://local.adspower.net:50325",
    "output_dir": str(OUTPUT_DIR),
}

_SETTINGS_LOCK = threading.RLock()
_SETTINGS_CACHE: dict[str, Any] | None = None


def _read_sibling_muse2api_key() -> str:
    env_p = ROOT_DIR.parent / "muse2api" / ".env"
    if env_p.is_file():
        for ln in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.strip().startswith("MUSE2API_KEY="):
                val = ln.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    return DEFAULT_SETTINGS["muse2api_key"]


def load_settings() -> dict[str, Any]:
    global _SETTINGS_CACHE
    with _SETTINGS_LOCK:
        if _SETTINGS_CACHE is not None:
            return dict(_SETTINGS_CACHE)
        st = dict(DEFAULT_SETTINGS)
        st["muse2api_key"] = _read_sibling_muse2api_key()
        if SETTINGS_FILE.is_file():
            try:
                saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    st.update(saved)
            except Exception:
                pass
        changed = False
        if not st.get("api_key"):
            st["api_key"] = "mas_" + secrets.token_hex(20)
            changed = True
        if not st.get("mcp_token"):
            st["mcp_token"] = "skv_muse_mcp_" + secrets.token_hex(16)
            changed = True
        if os.environ.get("MUSE_AGENT_API_KEY"):
            st["api_key"] = os.environ["MUSE_AGENT_API_KEY"]
        if os.environ.get("MUSE_MCP_TOKEN"):
            st["mcp_token"] = os.environ["MUSE_MCP_TOKEN"]
        _SETTINGS_CACHE = dict(st)
        if changed or not SETTINGS_FILE.is_file():
            save_settings(st)
        return dict(_SETTINGS_CACHE)


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    global _SETTINGS_CACHE
    with _SETTINGS_LOCK:
        cur = load_settings() if _SETTINGS_CACHE is None else dict(_SETTINGS_CACHE)
        for k, v in patch.items():
            if k in DEFAULT_SETTINGS:
                cur[k] = v
        tmp = SETTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_FILE)
        _SETTINGS_CACHE = dict(cur)
        return dict(cur)


def find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def find_ffprobe() -> str:
    return shutil.which("ffprobe") or "ffprobe"


def find_chrome() -> str:
    env_p = os.environ.get("MUSE_CHROME_PATH", "")
    if env_p and pathlib.Path(env_p).is_file():
        return env_p
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(pathlib.Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome") or "",
        shutil.which("chromium") or "",
    ]
    for c in candidates:
        if c and pathlib.Path(c).is_file():
            return c
    return ""


_DETECTED_ENCODER: str | None = None


def detect_gpu_encoder() -> str:
    global _DETECTED_ENCODER
    if _DETECTED_ENCODER is not None:
        return _DETECTED_ENCODER
    ff = find_ffmpeg()
    try:
        out = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=6).stdout
    except Exception:
        _DETECTED_ENCODER = "libx264"
        return _DETECTED_ENCODER
    for enc in ("h264_nvenc", "h264_amf", "h264_qsv"):
        if enc in out:
            # Verify encoder can actually initialize with a 1-frame null test
            try:
                test = subprocess.run(
                    [ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.05", "-frames:v", "1", "-c:v", enc, "-f", "null", "-"],
                    capture_output=True,
                    timeout=8,
                )
                if test.returncode == 0:
                    _DETECTED_ENCODER = enc
                    return enc
            except Exception:
                continue
    _DETECTED_ENCODER = "libx264"
    return _DETECTED_ENCODER


# Live log ring buffer + WebSocket broadcaster
_LOG_LOCK = threading.Lock()
_LOG_SEQ = 0
LOG_HISTORY: collections.deque[dict[str, Any]] = collections.deque(maxlen=400)
_WS_CLIENTS: set[Any] = set()
_MAIN_LOOP: asyncio.AbstractEventLoop | None = None


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _MAIN_LOOP
    _MAIN_LOOP = loop


def register_ws(ws: Any) -> None:
    _WS_CLIENTS.add(ws)


def unregister_ws(ws: Any) -> None:
    _WS_CLIENTS.discard(ws)


def push_log(msg: str, level: str = "info", category: str = "system") -> dict[str, Any]:
    global _LOG_SEQ
    with _LOG_LOCK:
        _LOG_SEQ += 1
        entry = {
            "id": _LOG_SEQ,
            "time": time.strftime("%H:%M:%S"),
            "ts": int(time.time()),
            "level": level,
            "category": category,
            "msg": str(msg),
        }
        LOG_HISTORY.append(entry)
    if _MAIN_LOOP is not None and _WS_CLIENTS:
        payload = json.dumps(entry, ensure_ascii=False)
        for ws in list(_WS_CLIENTS):
            try:
                asyncio.run_coroutine_threadsafe(ws.send_text(payload), _MAIN_LOOP)
            except Exception:
                pass
    return entry


def get_logs(limit: int = 120) -> list[dict[str, Any]]:
    with _LOG_LOCK:
        items = list(LOG_HISTORY)
    return items[-max(1, min(400, limit)):]


_DIGITS_VI = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _read_three_digits_vi(n: int, full_hundreds: bool) -> str:
    h = n // 100
    t = (n % 100) // 10
    u = n % 10
    parts: list[str] = []
    if h > 0 or full_hundreds:
        parts.append(f"{_DIGITS_VI[h]} trăm")
    if t == 0:
        if u > 0:
            if h > 0 or full_hundreds:
                parts.append("lẻ")
            parts.append(_DIGITS_VI[u])
    elif t == 1:
        parts.append("mười")
        if u == 5:
            parts.append("lăm")
        elif u > 0:
            parts.append(_DIGITS_VI[u])
    else:
        parts.append(f"{_DIGITS_VI[t]} mươi")
        if u == 1:
            parts.append("mốt")
        elif u == 4:
            parts.append("bốn")
        elif u == 5:
            parts.append("lăm")
        elif u > 0:
            parts.append(_DIGITS_VI[u])
    return " ".join(parts).strip()


def int_to_vietnamese_words(n: int) -> str:
    if n == 0:
        return "không"
    if n < 0:
        return "âm " + int_to_vietnamese_words(-n)
    units = ["", "nghìn", "triệu", "tỷ"]
    groups: list[int] = []
    cur = n
    while cur > 0:
        groups.append(cur % 1000)
        cur //= 1000
    out: list[str] = []
    for idx in range(len(groups) - 1, -1, -1):
        g = groups[idx]
        if g == 0:
            continue
        full_h = idx < (len(groups) - 1)
        w = _read_three_digits_vi(g, full_h)
        u_lbl = units[idx] if idx < len(units) else ""
        out.append(f"{w} {u_lbl}".strip())
    return " ".join(out).strip()


def numbers_to_vietnamese_words(text: str) -> str:
    """Convert ALL numeric digits, prices, codes (120k, 174.129₫, D3, B1, 300mg, 5,2kg, 72h...) into pure Vietnamese words."""
    if not text or not re.search(r"\d", text):
        return text
    s = str(text)

    # Preserve [0.0-3.5s] style timing markers using letter-only tokens so \d+ won't touch them
    markers: list[str] = []

    def _save_marker(m: re.Match[str]) -> str:
        idx = len(markers)
        markers.append(m.group(0))
        tok = "".join(chr(ord("A") + int(ch)) for ch in f"{idx:03d}")
        return f"__TMMK{tok}__"

    s = re.sub(r"\[\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?s[^\]]*\]", _save_marker, s)

    # Common alphanumeric codes: 5in1, D3, B1, B2, B6, B12, K2, Q10, E400
    letter_map = {
        "d": "Đê", "b": "Bê", "k": "Ca", "q": "Quy", "e": "E", "c": "Xê", "a": "A", "v": "Vê",
    }
    s = re.sub(
        r"\b(\d+)\s*in\s*(\d+)\b",
        lambda m: f"{int_to_vietnamese_words(int(m.group(1)))} trong {int_to_vietnamese_words(int(m.group(2)))}",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"\b([A-Za-z])\s*-?\s*(\d{1,4})\b",
        lambda m: f"{letter_map.get(m.group(1).lower(), m.group(1).upper())} {int_to_vietnamese_words(int(m.group(2)))}",
        s,
    )

    # Thousand-grouped numbers/prices: 120.000, 174.129₫, 1.300.000đ
    def _repl_thousand_grouped(m: re.Match[str]) -> str:
        raw_num = re.sub(r"[.,]", "", m.group(1))
        suf = (m.group(2) or "").strip().lower()
        w = int_to_vietnamese_words(int(raw_num))
        if suf in ("đ", "₫", "đồng", "vnd", "vnđ") and not w.endswith("nghìn"):
            return f"{w} đồng"
        return w

    s = re.sub(
        r"(?<!\d)(\d{1,3}(?:[.,]\d{3})+)\s*(đ|₫|đồng|vnd|vnđ)?(?=\s|[.,!?;:\"')\]]|$)",
        _repl_thousand_grouped,
        s,
        flags=re.I,
    )

    # Price shorthand: 120k, 87k, 250K
    s = re.sub(r"\b(\d+)\s*[kK]\b", lambda m: int_to_vietnamese_words(int(m.group(1)) * 1000), s)

    # Numbers attached to units: 5,2kg, 300mg, 100g, 500ml, 72h, 30s, 25cm, 40W, 99%
    unit_map = {
        "kg": "ký", "g": "gam", "gr": "gam", "mg": "mi li gam", "mcg": "mi crô gam",
        "ml": "mi li lít", "l": "lít", "cm": "xăng ti mét", "mm": "mi li mét", "m": "mét",
        "h": "giờ", "s": "giây", "p": "phút", "w": "oát", "%": "phần trăm", "đ": "đồng", "₫": "đồng",
    }

    def _repl_num_unit(m: re.Match[str]) -> str:
        num_part = m.group(1)
        u_raw = m.group(2).lower()
        u_word = unit_map.get(u_raw, u_raw)
        if "," in num_part or "." in num_part:
            a, b = re.split(r"[,.]", num_part, maxsplit=1)
            num_w = f"{int_to_vietnamese_words(int(a))} phẩy {int_to_vietnamese_words(int(b))}"
        else:
            num_w = int_to_vietnamese_words(int(num_part))
        return f"{num_w} {u_word}"

    s = re.sub(
        r"(?<!\w)(\d+(?:[,.]\d+)?)\s*(kg|mg|mcg|gr|ml|cm|mm|g|l|m|h|s|p|w|đ|₫|%)(?=\b|\s|[.,!?;:\"')\]%]|$)",
        _repl_num_unit,
        s,
        flags=re.I,
    )

    # Remaining decimals: 5,2 or 1.25
    s = re.sub(
        r"\b(\d+)[,.](\d+)\b",
        lambda m: f"{int_to_vietnamese_words(int(m.group(1)))} phẩy {int_to_vietnamese_words(int(m.group(2)))}",
        s,
    )

    # Remaining standalone integers
    s = re.sub(r"\d+", lambda m: f" {int_to_vietnamese_words(int(m.group(0)))} ", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    s = re.sub(r"\s+([,.;!?\"')\]])", r"\1", s)
    s = re.sub(r"([\"(\[])\s+", r"\1", s)

    for idx, mk in enumerate(markers):
        tok = "".join(chr(ord("A") + int(ch)) for ch in f"{idx:03d}")
        s = s.replace(f"__TMMK{tok}__", mk)
    return s


STRICT_PRODUCT_SCALE_LOCK = (
    "Strictly preserve the exact real-world size, scale, and proportions of the product (bottle, jar, or box) from the reference image. "
    "Keep the product true-to-scale relative to the human hand, fingers, and surrounding objects, with no size exaggeration or shrinking. "
    "Maintain exact packaging shape, cap/lid, colors, and label details, natural lighting, and realistic physical interaction."
)


def estimate_product_physical_scale(product: dict[str, Any] | None) -> str:
    """
    Analyze product title & description specs (cm/mm/m/phân, g/kg/oz, ml/l, count)
    to produce an explicit anatomical hand-scale instruction so Anchor & Video scenes
    NEVER render oversized or undersized products.
    """
    if not product:
        return "Hold ONLY ONE single clean closed product unit at realistic 1:1 everyday handheld scale (strictly NO extra floating caps, loose pills, or promotional props)."
    blob = f"{product.get('title') or ''}\n{product.get('description') or ''}".lower()

    # 1. Long-handled floor tools / appliances (>= 0.8m or broom/mop/floor brush)
    if re.search(r"\b(1[.,]\d+\s*m|8\d\s*cm|9\d\s*cm|1\d\d\s*cm|cây\s+chà\s+sàn|cây\s+lau\s+nhà|chổi)\b", blob):
        return (
            "TRUE PHYSICAL SCALE (Long-handled household tool ~1.1–1.3m tall): Hold the actual full-size long-handled tool upright by its slim pole/handle "
            "(pole ~2.5cm thick, brush/mop head ~23–28cm wide at the lower end — strictly NOT a cardboard box)."
        )

    # 2. Explicit centimeter / 'phân' dimensions
    m_dim = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:x|×|\*)\s*(\d+(?:[.,]\d+)?)\s*(cm|phân|mm)", blob)
    if m_dim:
        d1, d2, du = m_dim.group(1), m_dim.group(2), m_dim.group(3)
        return (
            f"TRUE PHYSICAL SCALE ({d1}x{d2} {du} exact product dimensions): Render ONLY ONE single closed product unit matching {d1}x{d2} {du} relative to the presenter's palm and fingers "
            "(strictly NO extra detached cap, loose tablets, or oversized enlargement)."
        )

    # 3. Parse net weight (kg / g / oz) and volume (L / ml)
    grams: float | None = None
    m_kg = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:kg|ký|kí)\b", blob)
    if m_kg:
        grams = float(m_kg.group(1).replace(",", ".")) * 1000.0
    else:
        m_oz = re.search(r"(\d+(?:[.,]\d+)?)\s*oz\b", blob)
        m_g = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:g|gam|gr)\b", blob)
        cand_g = []
        if m_oz:
            cand_g.append(float(m_oz.group(1).replace(",", ".")) * 28.35)
        if m_g:
            val_g = float(m_g.group(1).replace(",", "."))
            if val_g >= 3.0:  # ignore mg/mcg fragments
                cand_g.append(val_g)
        if cand_g:
            grams = max(cand_g)

    mls: float | None = None
    m_l = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:lít|lit)\b", blob)
    if m_l:
        mls = float(m_l.group(1).replace(",", ".")) * 1000.0
    else:
        m_ml = re.search(r"(\d+(?:[.,]\d+)?)\s*ml\b", blob)
        if m_ml:
            mls = float(m_ml.group(1).replace(",", "."))

    measure = max(grams or 0.0, mls or 0.0)
    if measure >= 2000:
        return (
            f"TRUE PHYSICAL SCALE (Large family bulk pack ~{measure/1000:.1f}kg/L, ~24cm wide x ~32cm tall): "
            "Large heavy bulk container/pouch noticeably wider than both palms, held firmly with two hands."
        )
    if 0 < measure <= 30:
        return (
            f"TRUE PHYSICAL SCALE (Tiny mini cosmetic ~{measure:.0f}g/ml, ~3–4cm wide x ~4–9cm tall): "
            "Very small fingertip-sized mini jar/tube smaller than 3 fingers, held delicately between thumb and index/middle finger (strictly NOT enlarged)."
        )
    if 30 < measure <= 95:
        return (
            f"TRUE PHYSICAL SCALE (Compact ~{measure:.0f}g/ml supplement/cosmetic jar, ~6cm diameter [3cm radius] x ~7–8cm tall — size of a Xylitol chewing-gum bottle): "
            "Hold ONLY ONE single closed bottle/jar comfortably in one hand — width (~6cm) is ~75% of her palm width and total height (~7.5cm) equals her 4 fingers stacked together (~40% of her face height; "
            "strictly NOT a tiny 2cm vial, NOT an 18cm head-sized jar, and NO extra detached pill-filled cap or loose props)."
        )
    if 95 < measure <= 260:
        return (
            f"TRUE PHYSICAL SCALE (Compact standard palm-sized container ~{measure:.0f}g/ml, ~5–6cm wide x ~12–14cm tall): "
            "Hold ONLY ONE single closed container comfortably in one hand (height roughly half to two-thirds of her face, NO extra detached caps or props)."
        )
    if 260 < measure < 2000:
        return (
            f"TRUE PHYSICAL SCALE (Medium container ~{measure:.0f}g/ml, ~7–9cm wide x ~16–20cm tall): "
            "Hold ONLY ONE single closed product container steadily at true everyday 1:1 proportion — NEVER enlarge, shrink, or distort the product."
        )
    # 4. Capsule / tablet bottle count when weight/ml not listed (e.g. "Lọ 30 viên", "Hộp 60 viên")
    m_cnt = re.search(r"(\d+)\s*(?:viên|vien|capsules?|softgels?|tablets?)\b", blob)
    if m_cnt:
        cnt = int(m_cnt.group(1))
        if cnt <= 45:
            return (
                f"TRUE PHYSICAL SCALE (Small compact {cnt}-capsule supplement bottle ~4.6–5.0cm diameter x ~8.5–9.0cm tall — smaller than an adult palm): "
                "Hold ONLY ONE single closed bottle naturally in one hand — width (~4.8cm) is noticeably narrower than his/her palm and total height (~8.8cm) equals roughly 4 fingers stacked together (~42% of face height). "
                f"{STRICT_PRODUCT_SCALE_LOCK}"
            )
        if cnt <= 100:
            return (
                f"TRUE PHYSICAL SCALE (Standard {cnt}-capsule supplement bottle ~5.5–6.0cm diameter x ~10–11cm tall): "
                f"Hold ONLY ONE single closed bottle naturally in one hand. {STRICT_PRODUCT_SCALE_LOCK}"
            )
    return STRICT_PRODUCT_SCALE_LOCK
