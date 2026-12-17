import json
import pathlib
import re
from typing import Any

from .config import TEMPLATES_DIR, estimate_product_physical_scale, int_to_vietnamese_words, numbers_to_vietnamese_words

VIDEO_TEMPLATE_FOLDERS = [
    ("007", "suc_khoe_tpcn", "Sức khoẻ_TPCN"),
    ("009", "suc_khoe_4_buoc", "Sức khỏe 4 bước"),
    ("010", "gia_dung", "010 - Gia dụng"),
    ("016", "le_anh", "016 - Lê Anh"),
    ("017", "hue_hay_ho", "017 - Huế Hay Ho"),
    ("018", "hung_beo", "018 - Hùng Beo"),
    ("019", "ban_tra_chuyen_gia", "019 - Bàn Trà Chuyên Gia"),
    ("020", "chuyen_gia_thu_thi", "020 - Chuyên Gia Thủ Thỉ 4 Phần"),
    ("021", "gia_dung_thuc_chien", "Gia dụng"),
    ("022", "sk1_chuyen_gia_suc_khoe", "SK 1"),
    ("023", "bat_mach_noi_dau_6_chang", "023 - Bắt Mạch Nỗi Đau"),
    ("01", "comment_gian_tiep", "01 comment -gián tiếp"),
    ("02", "truc_tiep", "02 trực tiếp"),
    ("03", "gia_dung_30_cong_thuc", "03 gia dụng"),
    ("04", "overlay_broll_3tang", "04 - Overlay B-Roll 3 Tầng"),
]

HOUSEHOLD_PRICE_TIERS = [
    (30_000, "011_gia_dung_duoi_30k", "gia_dung_duoi_30k", "dưới 30.000đ", "chưa tới ba mươi nghìn", "tầm sáu mươi đến bảy mươi nghìn"),
    (50_000, "012_gia_dung_duoi_50k", "gia_dung_duoi_50k", "dưới 50.000đ", "dưới năm mươi nghìn", "khoảng tám mươi đến chín mươi nghìn"),
    (90_000, "013_gia_dung_duoi_90k", "gia_dung_duoi_90k", "dưới 90.000đ", "dưới chín mươi nghìn", "khoảng một trăm ba mươi nghìn"),
    (100_000, "010_gia_dung_duoi_100k", "gia_dung_duoi_100k", "dưới 100.000đ", "dưới một trăm nghìn", "tầm một trăm năm mươi nghìn"),
    (150_000, "014_gia_dung_duoi_150k", "gia_dung_duoi_150k", "dưới 150.000đ", "dưới một trăm năm mươi nghìn", "khoảng hai trăm hai mươi nghìn"),
    (200_000, "015_gia_dung_duoi_200k", "gia_dung_duoi_200k", "dưới 200.000đ", "dưới hai trăm nghìn", "khoảng hai trăm tám mươi nghìn"),
]

HOUSEHOLD_TIER_BY_SLUG = {slug: (label, sale_phrase, outside_ref) for _, _, slug, label, sale_phrase, outside_ref in HOUSEHOLD_PRICE_TIERS}


def parse_price_vnd(raw_price: Any) -> int | None:
    """Parse Vietnamese price text (e.g. '47.965₫', '90k', '150.000đ') into integer VND."""
    if isinstance(raw_price, (int, float)) and raw_price > 0:
        return int(raw_price)
    s = str(raw_price or "").strip().lower()
    if not s:
        return None
    m_k = re.search(r"(\d+(?:[.,]\d+)?)\s*k\b", s)
    if m_k:
        return int(float(m_k.group(1).replace(",", ".")) * 1000)
    m_num = re.search(r"\d[\d.,]*", s)
    if not m_num:
        return None
    digits = re.sub(r"[.,]", "", m_num.group(0))
    return int(digits) if digits.isdigit() else None


def pick_household_tier_for_price(raw_price: Any) -> tuple[str, str, str]:
    """Return (tier_label, sale_phrase, outside_ref) matched to actual product price."""
    val = parse_price_vnd(raw_price)
    if val is None:
        return ("dưới 100.000đ", "dưới một trăm nghìn", "tầm một trăm năm mươi nghìn")
    for max_v, _, _, label, sale_phrase, outside_ref in HOUSEHOLD_PRICE_TIERS:
        if val <= max_v:
            return (label, sale_phrase, outside_ref)
    ceil_k = ((val // 50_000) + 1) * 50
    out_k = int(ceil_k * 1.4 // 10 * 10)
    return (f"dưới {ceil_k}.000đ", f"dưới {ceil_k} nghìn", f"khoảng {out_k} nghìn")


def classify_household_archetype(product: dict[str, Any] | None, custom_topic: str = "") -> str:
    """Classify any household product into 1 of 7 visual/camera/action archetypes learned from 19 sample videos."""
    title = str((product or {}).get("title") or "").lower()
    desc = str((product or {}).get("description") or "").lower()
    top = str(custom_topic or "").lower()
    blob_title = f"{top} {title}"
    blob_all = f"{top} {title} {desc}"

    # Explicit overrides in custom_topic
    for code, key in (
        ("arch_a", "tabletop_hand_tool"),
        ("arch_b", "combo_stack_tabletop"),
        ("arch_c", "floor_appliance_living"),
        ("arch_d", "standing_rack_furniture"),
        ("arch_e", "wall_curtain_decor"),
        ("arch_f", "flexible_footwear_wearable"),
        ("arch_g", "consumable_wipe_household"),
    ):
        if code in top or key in top:
            return key

    if re.search(r"\b(rèm|màn cửa|tranh|hoành phi|câu đối|giấy dán tường|xốp dán|decal dán tường|thảm treo)\b", blob_title):
        return "wall_curtain_decor"
    if re.search(r"\b(giá phơi|sào phơi|cây phơi|kệ tầng|kệ để đồ|kệ xoay|thang gấp|bàn gấp|ghế gấp|giường gấp|tủ vải|kệ giày)\b", blob_title):
        return "standing_rack_furniture"
    if re.search(r"\b(quạt|máy hút bụi|cây lau nhà|chổi lau|máy lọc|đèn xoay|đèn led|đèn ngủ|đèn chiếu|nồi chiên|ấm siêu tốc|bếp điện|bếp từ|nồi cơm|máy xay|máy ép|bàn ủi|bàn là|máy sấy)\b", blob_title):
        return "floor_appliance_living"
    if re.search(r"\b(dép|giày|ủng|sandal|đồng hồ|găng tay|bao tay|đai lưng|kính mắt)\b", blob_title):
        return "flexible_footwear_wearable"
    if re.search(r"\b(khăn ướt|khăn lau|giấy ăn|giấy rút|túi rác|nước giặt|nước xả|nước rửa|viên giặt|viên tẩy|bột thông|xịt thơm|tinh dầu|đinh hương|thảo mộc|sáp thơm)\b", blob_title):
        return "consumable_wipe_household"
    if re.search(r"\b(rổ|chậu|thau|bát|đĩa|tô|chén|khay|hộp đựng|hộp thực phẩm|lọ gia vị|xoong|nồi|chảo|ấm trà|bộ cốc)\b", blob_title):
        return "combo_stack_tabletop"
    if re.search(r"\b(vòi|giá dao|kệ dao|dao|kéo|mài dao|móc treo|ổ cắm|khóa|bình giữ nhiệt)\b", blob_all):
        return "tabletop_hand_tool"
    if re.search(r"\b(combo|bộ\s+\d+\s+món|chục)\b", blob_title):
        return "combo_stack_tabletop"
    return "tabletop_hand_tool"


def pick_household_template_by_price(raw_price: Any) -> str:
    """Return master household template ID learned from the 19 real sample videos."""
    return "021_gia_dung_thuc_chien"

DOC_FILENAMES = ("ROLE_SKILL.md", "SKILL.md", "KICH_BAN.md", "PROMPT_TEMPLATES.md", "RENDER.md", "WORKFLOW_GUIDE.md", "MASTER_PROMPT.md", "SOURCE_SOP.md")


def _load_json(path: pathlib.Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


class TemplateRegistry:
    def __init__(self, base_dir: pathlib.Path = TEMPLATES_DIR):
        self.base_dir = base_dir

    def list_video_templates(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen_folders: set[str] = set()
        for code, tid, folder in VIDEO_TEMPLATE_FOLDERS:
            fdir = self.base_dir / folder
            if not fdir.is_dir():
                continue
            seen_folders.add(folder)
            cfg = _load_json(fdir / "template_config.json", {})
            out.append(self._summarize_video_template(code, tid, folder, fdir, cfg))
        # Also include any custom user-added folders with template_config.json
        if self.base_dir.is_dir():
            for child in sorted(self.base_dir.iterdir()):
                if not child.is_dir() or child.name in seen_folders:
                    continue
                if child.name in ("Character_Sheet_Templates", "Subtitle_Templates", "Thumbnail_Templates", "Fashion_Catalog", "role_skills", "saved_workflows"):
                    continue
                if (child / "template_config.json").is_file():
                    cfg = _load_json(child / "template_config.json", {})
                    code = str(cfg.get("code") or "099")
                    tid = str(cfg.get("id") or re.sub(r"\W+", "_", child.name.lower()).strip("_"))
                    out.append(self._summarize_video_template(code, tid, child.name, child, cfg))
        return out

    def _summarize_video_template(self, code: str, tid: str, folder: str, fdir: pathlib.Path, cfg: dict[str, Any]) -> dict[str, Any]:
        # Muse AI adapted defaults (honor explicit fields in template_config.json first!)
        scenes = int(cfg.get("scenes_per_video") or 3)
        dur = int(cfg.get("scene_duration_sec") or 10)
        needs_char = bool(cfg["needs_character"]) if "needs_character" in cfg else (tid not in ("do_an_vat_pov_voice", "do_an_vat", "cooking_pov_storyboard"))
        needs_prod = bool(cfg["needs_product"]) if "needs_product" in cfg else True
        preserve_prompt = bool(cfg.get("preserve_prompt", False))
        is_custom = bool(cfg.get("is_custom", False)) or (folder not in {f for _, _, f in VIDEO_TEMPLATE_FOLDERS})
        household_slugs = ("gia_dung", "gia_dung_thuc_chien", "gia_dung_30_cong_thuc", "hung_beo", "gia_dung_doi_thoai_tro_gia") + tuple(HOUSEHOLD_TIER_BY_SLUG.keys())
        continuity = str(cfg.get("continuity_mode") or "").strip() or ("anchor_locked" if tid in ("nha_xuong", "do_an_vat_pov_voice", "suc_khoe_tpcn", "suc_khoe_4_buoc", "le_anh", "hue_hay_ho", "ban_tra_chuyen_gia", "chuyen_gia_thu_thi", "sk1_chuyen_gia_suc_khoe", "my_pham_skincare", "overlay_broll_3tang") or tid in household_slugs else "end_frame_chain")
        overlay_layout = cfg.get("overlay_layout") or (
            "none" if (tid in ("motion_control_video_fashion", "cooking_pov_storyboard", "fashion_transformation", "overlay_broll_3tang") or not needs_prod) else ("top_left_compact" if (tid in ("suc_khoe_tpcn", "suc_khoe_4_buoc", "le_anh", "hue_hay_ho", "chuyen_gia_thu_thi", "sk1_chuyen_gia_suc_khoe") or tid in household_slugs) else "top_left")
        )
        default_sub = str(cfg.get("default_subtitle") or "").strip() or ("SUB-002" if tid == "overlay_broll_3tang" else ("SUB-001" if (tid in ("nha_xuong", "suc_khoe_tpcn", "suc_khoe_4_buoc", "le_anh", "hue_hay_ho", "ban_tra_chuyen_gia", "chuyen_gia_thu_thi", "sk1_chuyen_gia_suc_khoe") or tid in household_slugs) else ("SUB-002" if "do_an_vat" in tid else "SUB-010")))
        has_sub = bool(cfg.get("has_subtitles", tid not in ("motion_control_video_fashion", "fashion_transformation")))
        docs = [fn for fn in DOC_FILENAMES if (fdir / fn).is_file()]

        # Normalize scene-by-scene blueprint from scene_breakdown[] or script_structure.parts[]
        scene_items: list[dict[str, Any]] = []
        if isinstance(cfg.get("scene_breakdown"), list):
            for idx, sc in enumerate(cfg["scene_breakdown"], 1):
                if isinstance(sc, dict):
                    scene_items.append(
                        {
                            "scene": sc.get("scene") or idx,
                            "title": str(sc.get("title") or f"Cảnh {idx}"),
                            "purpose": str(sc.get("purpose") or sc.get("rule") or ""),
                            "camera": str(sc.get("camera") or ""),
                        }
                    )
        elif isinstance((cfg.get("script_structure") or {}).get("parts"), list):
            for idx, pt in enumerate(cfg["script_structure"]["parts"], 1):
                if isinstance(pt, dict):
                    scene_items.append(
                        {
                            "scene": pt.get("part") or idx,
                            "title": str(pt.get("title") or f"Phần {idx}"),
                            "purpose": str(pt.get("rule") or pt.get("purpose") or ""),
                            "camera": "",
                        }
                    )

        # Curated rich fallback presets for compact template_config.json files
        _RICH_DEFAULTS: dict[str, dict[str, Any]] = {
            "comment_gian_tiep": {
                "badge": "01 • 14 MẪU COMMENT VIRAL",
                "subtitle": "Đọc Comment Viral gián tiếp qua miệng khách • Thẻ white_pill 5.5s • Diễn xuất 3 nhịp",
                "tags": ["Comment Hook", "14 Mẫu Triệu View", "White Pill 5.5s", "Đa Ngành"],
                "highlights": [
                    "6 công thức comment viral xoay vòng (Mắng yêu, Hoảng hốt, Tả thực đòi hộp to, Thách đố, Review xưng Tao, Nỗi đau)",
                    "Diễn xuất 3 nhịp ở Cảnh 1: đọc trọn 100% chữ trên thẻ → ngước mắt tương tác → bẻ lái vào cơ chế",
                    "Thẻ bình luận TikTok white_pill tại pos_y=1120 (0.0–5.5s), khóa tay cầm sản phẩm 100%",
                ],
                "scene_items": [
                    {"scene": 1, "title": "Cảnh 1 (0–10s) — Đọc nguyên văn Comment & Phản ứng thật (3 nhịp)", "purpose": "Liếc đọc đủ 100% chữ thẻ white_pill (0–3.2s) → ngước nhìn thẳng camera bật phản ứng tự nhiên (3.3–6.2s) → bẻ lái giải thích căn nguyên.", "camera": "Trung cận ngang ngực, thẻ white_pill nổi bật"},
                    {"scene": 2, "title": "Cảnh 2 (10–20s) — Xoáy nỗi đau đời thực & Cách dùng siêu gọn", "purpose": "Chạm đúng tình huống khó chịu ai cũng gặp hằng ngày + thao tác sử dụng đơn giản dưới 1 phút.", "camera": "Giữ nguyên tay cầm sản phẩm, góc máy ổn định"},
                    {"scene": 3, "title": "Cảnh 3 (20–30s) — Cơ chế & Thành phần lõi chuẩn chuyên gia", "purpose": "Phân tích 3–5 thành phần tự nhiên hoặc công nghệ chất liệu cốt lõi, lọc sạch từ cấm y tế.", "camera": "Ánh mắt tự tin, tay còn lại đếm nhịp 1-2-3"},
                    {"scene": 4, "title": "Cảnh 4 (30–40s) — Bằng chứng xã hội & Chốt mềm góc trái", "purpose": "Nhắc phản hồi tích cực của khách (không nói 5 sao/freeship/giỏ vàng) + mời bấm góc trái giá tốt.", "camera": "Cười ấm áp, chỉ nhẹ xuống góc trái 3 giây cuối"},
                ],
            },
            "truc_tiep": {
                "badge": "02 • 20 CÔNG THỨC 16.6M VIEW",
                "subtitle": "20 công thức bán hàng trực tiếp chắt lọc từ >16,6 triệu view • Chuyên gia đời thực",
                "tags": ["20 Công Thức", "16.6M Views", "Bán Trực Tiếp", "Sức Khỏe & Làm Đẹp"],
                "highlights": [
                    "Tổng hợp 20 công thức đỉnh cao (top 7.25M, 3.83M, 3.79M view) xoay vòng không trùng lặp khi chạy SLL",
                    "DNA thần thái chuyên gia miền Bắc: hook dồn dập 3.9–4.1 âm tiết/s, hạ trầm ấm đoạn phân tích cơ chế",
                    "Khóa tay cầm sản phẩm + đạo cụ nguyên liệu thật trên bàn, lọc an toàn kép Muse AI & TikTok Shop",
                ],
                "scene_items": [
                    {"scene": 1, "title": "Cảnh 1 (0–10s) — Hook Khắc Tinh / Thách Đố / Triệu Chứng", "purpose": "Khóa chân người xem trong 3 giây đầu bằng nguyên liệu dân gian quen hoặc câu thách đố sắc nét.", "camera": "Mắt nhìn thẳng ống kính, nghiêng nhẹ về trước"},
                    {"scene": 2, "title": "Cảnh 2 (10–20s) — Bắt mạch gốc rễ & Đập thói quen xử lý ngọn", "purpose": "Chỉ ra nguyên nhân sâu xa và bác bỏ cách làm tạm thời chưa hiệu quả để tạo niềm tin chuyên gia.", "camera": "Tay tự do xua nhẹ phủ định, nét mặt thấu cảm"},
                    {"scene": 3, "title": "Cảnh 3 (20–30s) — Giải pháp, Cơ chế & 4–5 Thành phần chủ lực", "purpose": "Giới thiệu tên sản phẩm + liệt kê đủ thành phần / công nghệ tác động tận gốc vấn đề.", "camera": "Giữ rõ nhãn sản phẩm ngang ngực + slide ảnh góc"},
                    {"scene": 4, "title": "Cảnh 4 (30–40s) — Liệu trình cụ thể & Mở rộng đối tượng", "purpose": "Hướng dẫn cách dùng sáng–tối gọn gàng + nêu rõ những ai dùng cực hợp để khách tự soi mình.", "camera": "Đếm nhịp rõ ràng, thần thái chân thành"},
                    {"scene": 5, "title": "Cảnh 5 (40–50s) — Cơn mưa lời khen & Chốt giỏ hàng góc trái", "purpose": "Khẳng định độ lành tính dùng bền lâu + hậu vị giác quan, chốt mềm bấm góc trái.", "camera": "Gật đầu đồng thuận, ánh mắt quả quyết ấm áp"},
                ],
            },
            "gia_dung_30_cong_thuc": {
                "badge": "03 • 30 CÔNG THỨC GIA DỤNG",
                "subtitle": "30 công thức gia dụng thực chiến từ Top 30 video >7,05M view • Demo vật lý + FOMO",
                "tags": ["30 Công Thức", "7.05M Views", "Gia Dụng", "Demo ASMR"],
                "highlights": [
                    "Chắt lọc 100% từ Top 30 video cao view nhất (2.47M, 1.44M, 1.30M, 993K view) chia theo từng mức giá",
                    "5 kỹ thuật hình ảnh signature: đếm bậc giá, diễn hài nỗi đau 2s, close-up chất liệu, xòe combo quạt",
                    "Chuẩn hóa 100% con số thành chữ Tiếng Việt & lọc sạch từ cấm chính sách (freeship, giỏ vàng...)",
                ],
                "scene_items": [
                    {"scene": 1, "title": "Cảnh 1 (0–10s) — Hook Sốc Giá / Thanh Minh Ưu Đãi / Nỗi Đau Hài", "purpose": "Đẩy nhịp nhanh sôi nổi (4.0–4.3 âm tiết/s), đánh thẳng vào mức giá hời hoặc cảnh phiền toái nhà bếp.", "camera": "Khung trung cận không gian bếp/bàn gỗ sáng rõ"},
                    {"scene": 2, "title": "Cảnh 2 (10–20s) — Demo vật lý trực quan & Cận chất liệu", "purpose": "Thao tác thực tế ngay trước ống kính (kéo, xoay 360°, bẻ, gõ) để người xem thấy rõ độ tiện và bền.", "camera": "Cận sản phẩm rõ chi tiết + slide ảnh góc"},
                    {"scene": 3, "title": "Cảnh 3 (20–30s) — Đếm 3 công năng & So giá cửa hàng ngoài", "purpose": "Chỉ tay đếm đủ 3 lợi ích trọn bộ, đối chiếu giá mua ngoài cao gấp 2–3 lần để bật cảm giác hời.", "camera": "Xòe combo / đếm ngón tay nhịp dứt khoát"},
                    {"scene": 4, "title": "Cảnh 4 (30–40s) — FOMO trong hôm nay & Chốt góc trái", "purpose": "Nhắc qua ngày mai về lại mức giá cũ, mời bấm góc trái màn hình tham khảo sớm.", "camera": "Nhấn nhịp chắc nịch, chỉ góc trái tự nhiên"},
                ],
            },
            "ban_tra_chuyen_gia": {
                "tags": ["Bàn Trà 5 Bước", "Cận Cảnh Nửa Dưới", "Cắt Sát Chữ", "Sạch Policy"],
                "highlights": [
                    "Bố cục ngồi bàn trà/quầy kệ mộc mạc uy tín + dòng miễn trừ cố định trên đỉnh màn hình",
                    "Cắt sát chữ cuối câu chuyển cảnh ngay (trim_scene_silence=true, pause 0.12s) giữ nhịp cuốn hút",
                    "Xen kẽ ảnh cận cảnh kết cấu ruột sản phẩm (viên nang, gel, kem) lớn 760px ở nửa dưới màn hình",
                ],
                "scene_items": [
                    {"scene": 1, "title": "Bước 1 (0–10s) — Hook điểm mặt biểu hiện khó chịu đời thường", "purpose": "Liệt kê 3–4 biểu hiện sát sườn khi ăn uống/thức khuya/đi nắng để gom đúng tệp người cần.", "camera": "Ngồi bàn trà mộc mạc, ánh sáng ấm tự nhiên"},
                    {"scene": 2, "title": "Bước 2 (10–20s) — Khoét sâu bất tiện lặp lại hằng ngày", "purpose": "Mô tả vòng lặp mệt mỏi mỗi khi tình huống kích hoạt xảy ra, tuyệt đối không dùng từ bệnh lý.", "camera": "Trung cận biểu cảm thấu hiểu, tay đặt bàn trà"},
                    {"scene": 3, "title": "Bước 3 (20–30s) — Đưa giải pháp + Công nghệ/Xuất xứ + Cận kết cấu", "purpose": "Giới thiệu tên SP, tiêu chuẩn/xuất xứ nổi bật và dạng bào chế (viên/gel/serum) kèm ảnh cận nửa dưới.", "camera": "Overlay cận kết cấu SP 760px nửa dưới màn hình"},
                    {"scene": 4, "title": "Bước 4 (30–40s) — Gom tệp phù hợp & Liều dùng Sáng–Tối cụ thể", "purpose": "Nhắc gọn 3 biểu hiện và hướng dẫn chính xác liều uống hoặc cách thoa Sáng–Tối mỗi ngày.", "camera": "Tay cầm rõ sản phẩm, nhịp giọng chắc chắn"},
                    {"scene": 5, "title": "Bước 5 (40–50s) — Lời khuyên sinh hoạt khoa học & Chốt giỏ trái", "purpose": "Dặn ăn ngủ điều độ để hỗ trợ tốt hơn + chốt 'bấm vào giỏ hàng bên tay trái, giá tốt tham khảo nha'.", "camera": "Gật đầu thân tình, kết thúc gọn sát chữ"},
                ],
            },
            "chuyen_gia_thu_thi": {
                "badge": "020 • THỦ THỈ 4 PHẦN",
                "subtitle": "4 phần liền mạch như một hơi thở • Giọng chuyên gia thủ thỉ xưng 'các bác' • Tốc độ 1.22x",
                "description": "Template 020 (Chuyên Gia Thủ Thỉ 4 Phần): Kết hợp chiều sâu chuyên môn với giọng tâm sự mộc mạc gần gũi xưng 'các bác'. Bốn phần nối nhau mượt không ngắt gãy: Hook nỗi đau 1 → Hook nỗi đau 2 + lộ tên SP → Phân tích chuyên sâu cơ chế/thành phần → Lời khuyên chân thành + chốt deal bên tay trái.",
                "tags": ["Thủ Thỉ 4 Phần", "Liền Mạch", "Tốc Độ 1.22x", "Mỹ Phẩm & Sức Khỏe"],
                "highlights": [
                    "Cấu trúc 4 phần liền mạch như 1 hơi thở: Phần 1 mở lửng không chốt để kéo mượt sang Phần 2",
                    "Tốc độ phát 1.22x + cắt khoảng lặng (max_internal_pause 0.28s) tạo nhịp cuốn hút không tụt retention",
                    "Phân tích chuyên sâu thành phần/công nghệ ở Phần 3, kết thúc gọn 2 vế (lời khuyên + chốt deal góc trái)",
                ],
                "scene_items": [
                    {"scene": 1, "title": "Phần 1 (0–10s) — Hook nỗi đau 1 (~180 ký tự • 1 câu mở)", "purpose": "Mở bằng 'Bác nào...' đánh trúng nỗi đau và nguyên nhân gốc; KHÔNG chốt dừng để câu mở mượt sang Phần 2.", "camera": "Góc gần ấm áp như hai người bạn tâm sự"},
                    {"scene": 2, "title": "Phần 2 (10–20s) — Hook nỗi đau 2 + Lộ tên giải pháp", "purpose": "Mở bằng 'Nếu còn bác nào...' xoáy thêm nhóm nỗi đau thứ hai rồi giới thiệu trực tiếp tên sản phẩm.", "camera": "Đưa sản phẩm vào khung rõ nhãn, giữ nguyên tay"},
                    {"scene": 3, "title": "Phần 3 (20–30s) — Góc nhìn chuyên gia phân tích cơ chế sâu", "purpose": "Phân tích sắc nét thành phần/chất liệu/công nghệ cốt lõi và lý do giải quyết trúng đích nỗi đau.", "camera": "Slide ảnh góc trên trái + cử chỉ giải thích"},
                    {"scene": 4, "title": "Phần 4 (30–40s) — 2 Vế gọn rõ: Lời khuyên + Chốt deal góc trái", "purpose": "Vế 1 khuyên nên dùng sớm để cải thiện; Vế 2 chốt gọn 'Hôm nay đang có giá tốt, bác bấm bên tay trái chốt luôn nhé'.", "camera": "Ánh mắt chân thành, nhịp kết nhanh dứt khoát"},
                ],
            },
        }
        fb = _RICH_DEFAULTS.get(tid, {})
        if not scene_items and fb.get("scene_items"):
            scene_items = list(fb["scene_items"])
        elif not scene_items and (fdir / "KICH_BAN.md").is_file():
            try:
                md_txt = (fdir / "KICH_BAN.md").read_text(encoding="utf-8", errors="replace")
                for m in re.finditer(r"^\s*\d+\.\s+\*\*([^*]+)\*\*\s*[:\-–—]?\s*(.*)$", md_txt, flags=re.M):
                    if len(scene_items) >= 6:
                        break
                    scene_items.append(
                        {
                            "scene": len(scene_items) + 1,
                            "title": m.group(1).strip(),
                            "purpose": m.group(2).strip()[:220],
                            "camera": "",
                        }
                    )
            except Exception:
                pass

        return {
            "code": str(cfg.get("code") or code),
            "id": f"{code}_{tid}",
            "slug": tid,
            "folder": folder,
            "name": cfg.get("name") or folder,
            "subtitle": str(cfg.get("subtitle") or fb.get("subtitle") or ""),
            "badge": str(cfg.get("badge") or cfg.get("tier_badge") or fb.get("badge") or f"{code} • TEMPLATE"),
            "description": str(cfg.get("description") or fb.get("description") or ""),
            "category": cfg.get("category") or "Tổng hợp",
            "tags": list(cfg.get("tags") or fb.get("tags") or []),
            "highlights": list(cfg.get("highlights") or fb.get("highlights") or []),
            "preferred_character_keys": list(cfg.get("preferred_character_keys") or []),
            "scenes_per_video": scenes,
            "scene_duration_sec": dur,
            "total_duration_sec": scenes * dur,
            "aspect_ratio": cfg.get("video_aspect") or "9:16",
            "video_resolution": str(cfg.get("video_resolution") or "1080p • 30 FPS"),
            "playback_speed": float(cfg.get("playback_speed") or 1.0),
            "has_explicit_playback_speed": ("playback_speed" in cfg) or is_custom,
            "voice_clone_unify": bool(cfg.get("voice_clone_unify", False)),
            "voice_clone_cfg_rate": cfg.get("voice_clone_cfg_rate"),
            "trim_scene_silence": bool(cfg.get("trim_scene_silence", False)),
            "has_explicit_trim_silence": ("trim_scene_silence" in cfg) or is_custom,
            "max_internal_pause_sec": cfg.get("max_internal_pause_sec"),
            "needs_character": needs_char,
            "needs_product": needs_prod,
            "preserve_prompt": preserve_prompt,
            "is_custom": is_custom,
            "channel_name": str(cfg.get("channel_name") or ""),
            "default_character_id": str(cfg.get("default_character_id") or ""),
            "voice_profile": dict(cfg.get("voice_profile") or {}),
            "physics_rules": list(cfg.get("physics_rules") or []),
            "anchor_prompt_template": str(cfg.get("anchor_prompt_template") or ""),
            "scene_prompt_template": str(cfg.get("scene_prompt_template") or ""),
            "post_production_defaults": dict(cfg.get("post_production") or {}),
            "continuity_mode": continuity,
            "has_subtitles": has_sub,
            "default_subtitle_id": default_sub,
            "overlay_layout": overlay_layout,
            "broll_overlay": dict(cfg.get("broll_overlay") or {}),
            "enable_comment_card": bool(cfg.get("enable_comment_card", cfg.get("enable_comment_hook", tid == "suc_khoe_tpcn"))),
            "enable_health_disclaimer": bool(cfg.get("enable_health_disclaimer", tid in ("suc_khoe_tpcn", "suc_khoe_4_buoc", "le_anh", "hue_hay_ho", "ban_tra_chuyen_gia"))),
            "scene_items": scene_items,
            "workflow_steps": list(cfg.get("workflow_steps") or []),
            "setting_modes": list(cfg.get("setting_modes") or []),
            "background_presets": list(cfg.get("background_presets") or []),
            "script_mode_options": list(cfg.get("script_mode_options") or []),
            "script_structure": cfg.get("script_structure") or {},
            "sample_products": list(cfg.get("sample_products") or []),
            "demo_video_caption": str(cfg.get("demo_video_caption") or ""),
            "ai_agent_command_example": str(cfg.get("ai_agent_command_example") or ""),
            "reference_url": str(cfg.get("reference_url") or ""),
            "docs": docs,
        }

    def resolve_video_template(self, code_or_id: str) -> tuple[dict[str, Any], pathlib.Path] | tuple[None, None]:
        key = (code_or_id or "").strip().lower()
        for t in self.list_video_templates():
            if key in (t["code"].lower(), f"#{t['code'].lower()}", t["id"].lower(), t["slug"].lower(), t["folder"].lower(), str(t.get("name") or "").lower()):
                return t, self.base_dir / t["folder"]
        return None, None

    def get_video_template_detail(self, code_or_id: str) -> dict[str, Any] | None:
        meta, fdir = self.resolve_video_template(code_or_id)
        if not meta or not fdir:
            return None
        cfg = _load_json(fdir / "template_config.json", {})
        docs_content = {}
        for fn in DOC_FILENAMES:
            p = fdir / fn
            if p.is_file():
                docs_content[fn] = p.read_text(encoding="utf-8", errors="replace")
        return {
            **meta,
            "config": cfg,
            "docs_content": docs_content,
            "global_mandatory_rules": (
                "BẮT BUỘC CHO MỌI SẢN PHẨM GIA DỤNG & ĐỒ VẬT VẬT LÝ (ÁP DỤNG MỌI TEMPLATE CŨ & MỚI — Standard #20): "
                "1) Nếu mô tả/thông số sản phẩm có kích thước thật → BẮT BUỘC hiển thị dòng gọn 'KT: <D>x<R>x<C>cm' "
                "(VD: 'KT: 5x5x5cm') ở góc dưới màn hình (Fontsize 34, nền tối mờ dễ đọc để AI TikTok OCR quét chuẩn). "
                "2) BẮT BUỘC đề cập trực tiếp thông số kích thước thật vào lời thoại kịch bản giới thiệu bằng chữ tiếng Việt chuẩn TTS "
                "(VD: 'kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét')."
            ),
        }

    def save_video_template_doc(self, code_or_id: str, filename: str, content: str) -> dict[str, Any]:
        meta, fdir = self.resolve_video_template(code_or_id)
        if not meta or not fdir:
            raise ValueError(f"Không tìm thấy template: {code_or_id}")
        allowed = set(DOC_FILENAMES) | {"template_config.json"}
        if filename not in allowed:
            raise ValueError(f"Không cho phép chỉnh sửa tệp: {filename}")
        if filename == "template_config.json":
            json.loads(content)  # validate JSON
        (fdir / filename).write_text(content, encoding="utf-8")
        return {"ok": True, "template_id": meta["id"], "filename": filename, "bytes": len(content.encode("utf-8"))}

    def set_demo_video_path(self, code_or_id: str, video_path: str) -> dict[str, Any]:
        meta, fdir = self.resolve_video_template(code_or_id)
        if not meta or not fdir:
            raise ValueError(f"Không tìm thấy template: {code_or_id}")
        cfg_p = fdir / "template_config.json"
        cfg = _load_json(cfg_p, {})
        if video_path:
            cfg["demo_video_path"] = video_path
        else:
            cfg.pop("demo_video_path", None)
        cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "template_id": meta["id"], "demo_video_path": video_path}

    def create_or_update_video_template(self, payload: dict[str, Any]) -> dict[str, Any]:
        """2-way API/MCP CRUD: create a brand-new custom video template folder on disk or update an existing one."""
        raw_name = str(payload.get("name") or payload.get("channel_name") or "").strip()
        raw_slug = str(payload.get("slug") or payload.get("template_id") or payload.get("id") or "").strip()
        if not raw_slug and not raw_name:
            raise ValueError("Cần cung cấp `template_id` (hoặc `slug`) hoặc `name` cho template mới.")

        existing_meta, existing_dir = self.resolve_video_template(raw_slug or raw_name)
        if existing_meta and existing_dir:
            fdir = existing_dir
            cfg = _load_json(fdir / "template_config.json", {})
            code = str(payload.get("code") or cfg.get("code") or existing_meta["code"]).strip()
            slug = str(cfg.get("id") or existing_meta["slug"]).strip()
            is_new = False
        else:
            base_s = raw_slug or raw_name
            m_pref = re.match(r"^(\d{2,3})[_\-\s]+(.+)$", base_s)
            req_code = str(payload.get("code") or (m_pref.group(1) if m_pref else "")).strip()
            slug_src = m_pref.group(2) if m_pref else base_s
            slug = re.sub(r"[^a-z0-9_]+", "_", slug_src.lower()).strip("_")[:60] or f"custom_{int(__import__('time').time()) % 100000}"
            if not req_code:
                used_nums = [int(t["code"]) for t in self.list_video_templates() if str(t.get("code") or "").isdigit()]
                next_num = max(used_nums + [23]) + 1
                code = f"{next_num:03d}"
            else:
                code = req_code
            folder_name = f"{code} - {slug}"
            fdir = self.base_dir / folder_name
            fdir.mkdir(parents=True, exist_ok=True)
            cfg = {}
            is_new = True

        post_in = dict(payload.get("post_production") or {})
        cfg["code"] = code
        cfg["id"] = slug
        cfg["is_custom"] = True
        if raw_name:
            cfg["name"] = raw_name
        elif not cfg.get("name"):
            cfg["name"] = slug.replace("_", " ").title()
        for fld in (
            "subtitle", "badge", "description", "category", "channel_name",
            "continuity_mode", "overlay_layout", "default_subtitle",
            "default_character_id", "anchor_prompt_template", "scene_prompt_template",
            "video_resolution", "ai_agent_command_example", "reference_url",
        ):
            if fld in payload and payload[fld] is not None:
                cfg[fld] = str(payload[fld])
        if "aspect_ratio" in payload or "video_aspect" in payload:
            cfg["video_aspect"] = str(payload.get("aspect_ratio") or payload.get("video_aspect") or "9:16")
        if "scenes_per_video" in payload or "num_scenes" in payload:
            cfg["scenes_per_video"] = max(1, min(12, int(payload.get("scenes_per_video") or payload.get("num_scenes") or 1)))
        if "scene_duration_sec" in payload:
            cfg["scene_duration_sec"] = max(5, min(15, int(payload["scene_duration_sec"])))
        for bfld in ("needs_character", "needs_product", "preserve_prompt", "has_subtitles", "trim_scene_silence", "enable_comment_card", "enable_health_disclaimer", "voice_clone_unify"):
            if bfld in payload and payload[bfld] is not None:
                cfg[bfld] = bool(payload[bfld])
        if "trim_scene_silence" in post_in:
            cfg["trim_scene_silence"] = bool(post_in["trim_scene_silence"])
        if "playback_speed" in payload and payload["playback_speed"] is not None:
            cfg["playback_speed"] = float(payload["playback_speed"])
        elif "playback_speed" in post_in and post_in["playback_speed"] is not None:
            cfg["playback_speed"] = float(post_in["playback_speed"])
        elif "playback_speed" not in cfg:
            cfg["playback_speed"] = 1.0
        if "trim_scene_silence" not in cfg:
            cfg["trim_scene_silence"] = False
        if "has_subtitles" not in cfg:
            cfg["has_subtitles"] = bool((post_in.get("subtitle") or {}).get("enabled", False)) if isinstance(post_in.get("subtitle"), dict) else False
        if "overlay_layout" not in cfg:
            cfg["overlay_layout"] = "none" if not cfg.get("needs_product", True) else "top_left_compact"
        for lfld in ("tags", "highlights", "physics_rules", "scene_breakdown", "workflow_steps", "preferred_character_keys"):
            if lfld in payload and isinstance(payload[lfld], list):
                cfg[lfld] = payload[lfld]
        for dfld in ("voice_profile", "script_structure", "broll_overlay", "extra_config"):
            if dfld in payload and isinstance(payload[dfld], dict):
                cfg[dfld] = payload[dfld]
        if post_in:
            cfg["post_production"] = {**dict(cfg.get("post_production") or {}), **post_in}

        (fdir / "template_config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        doc_map = {
            "role_skill_md": "ROLE_SKILL.md",
            "kich_ban_md": "KICH_BAN.md",
            "render_md": "RENDER.md",
            "workflow_guide_md": "WORKFLOW_GUIDE.md",
            "prompt_templates_md": "PROMPT_TEMPLATES.md",
        }
        written_files = ["template_config.json"]
        for key, fn in doc_map.items():
            if payload.get(key):
                (fdir / fn).write_text(str(payload[key]), encoding="utf-8")
                written_files.append(fn)

        extra_files = payload.get("extra_files") or {}
        if isinstance(extra_files, dict):
            for fname, fcontent in extra_files.items():
                safe_fn = pathlib.Path(str(fname)).name
                if not safe_fn or safe_fn.startswith(".") or ".." in safe_fn:
                    continue
                txt_c = json.dumps(fcontent, ensure_ascii=False, indent=2) if isinstance(fcontent, (dict, list)) else str(fcontent)
                (fdir / safe_fn).write_text(txt_c, encoding="utf-8")
                if safe_fn not in written_files:
                    written_files.append(safe_fn)

        detail = self.get_video_template_detail(f"{code}_{slug}") or self.get_video_template_detail(slug)
        return {
            "ok": True,
            "created": is_new,
            "template_id": f"{code}_{slug}",
            "slug": slug,
            "code": code,
            "folder": fdir.name,
            "folder_path": str(fdir),
            "written_files": written_files,
            "template": detail,
        }

    def delete_video_template(self, code_or_id: str, force: bool = False) -> dict[str, Any]:
        import shutil as _shutil

        meta, fdir = self.resolve_video_template(code_or_id)
        if not meta or not fdir or not fdir.is_dir():
            raise ValueError(f"Không tìm thấy template: {code_or_id}")
        builtin_folders = {f for _, _, f in VIDEO_TEMPLATE_FOLDERS}
        if fdir.name in builtin_folders and not force:
            raise ValueError(f"Template '{meta['id']}' là template mặc định của hệ thống (truyền force=true nếu vẫn muốn xóa).")
        _shutil.rmtree(fdir)
        return {"ok": True, "deleted": meta["id"], "folder": fdir.name}

    def save_workflow(self, workflow_id: str, name: str, description: str = "", content: Any = "") -> dict[str, Any]:
        wdir = self.base_dir / "saved_workflows"
        wdir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9_\-]+", "_", str(workflow_id or name).lower()).strip("_")[:60]
        if not slug:
            raise ValueError("Cần cung cấp `workflow_id` hoặc `name`.")
        if isinstance(content, (dict, list)):
            fp = wdir / f"{slug}.json"
            payload = {"id": slug, "name": name or slug, "description": description, "data": content}
            fp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            fp = wdir / f"{slug}.md"
            header = f"# {name or slug}\n\n" + (f"> {description}\n\n" if description else "")
            body = str(content or "")
            fp.write_text(body if body.lstrip().startswith("#") else (header + body), encoding="utf-8")
        return {"ok": True, "workflow_id": slug, "path": str(fp), "filename": fp.name}

    def list_role_skills(self) -> list[dict[str, Any]]:
        rdir = self.base_dir / "role_skills"
        if not rdir.is_dir():
            return []
        res = []
        for f in sorted(rdir.glob("*")):
            if f.is_file() and f.suffix.lower() == ".md":
                res.append({"filename": f.name, "size": f.stat().st_size})
        return res

    def get_role_skill(self, filename: str) -> str | None:
        safe = pathlib.Path(filename).name
        p = self.base_dir / "role_skills" / safe
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None

    def list_character_sheets(self) -> list[dict[str, Any]]:
        raw = _load_json(self.base_dir / "Character_Sheet_Templates" / "templates.json", {})
        items = raw.get("templates") if isinstance(raw, dict) else raw
        return items if isinstance(items, list) else []

    def list_subtitles(self) -> dict[str, Any]:
        raw = _load_json(self.base_dir / "Subtitle_Templates" / "subtitle_templates.json", {})
        return raw if isinstance(raw, dict) else {"templates": []}

    def get_subtitle_preset(self, sub_id: str) -> dict[str, Any] | None:
        data = self.list_subtitles()
        key = (sub_id or "").strip().lower()
        for t in data.get("templates") or []:
            if key in (str(t.get("code", "")).lower(), str(t.get("id", "")).lower()):
                return t
        return None

    def list_thumbnails(self, category: str | None = None) -> dict[str, Any]:
        raw = _load_json(self.base_dir / "Thumbnail_Templates" / "templates.json", {})
        items = raw.get("templates") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if category:
            items = [x for x in items if isinstance(x, dict) and x.get("category") == category]
        styles_raw = _load_json(self.base_dir / "Thumbnail_Templates" / "ai_styles.json", {})
        styles = styles_raw.get("styles") if isinstance(styles_raw, dict) else (styles_raw if isinstance(styles_raw, list) else [])
        return {"templates": items, "ai_styles": styles, "total": len(items)}

    def list_fashion_catalog(self, category: str = "", search: str = "", limit: int = 40, offset: int = 0) -> dict[str, Any]:
        raw = _load_json(self.base_dir / "Fashion_Catalog" / "fashion_catalog.json", {})
        items = raw.get("templates") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if category:
            items = [x for x in items if str(x.get("category", "")).lower() == category.lower()]
        if search:
            q = search.lower()
            items = [x for x in items if q in json.dumps(x, ensure_ascii=False).lower()]
        total = len(items)
        return {"total": total, "items": items[offset : offset + limit]}

    def list_saved_workflows(self) -> list[dict[str, Any]]:
        wdir = self.base_dir / "saved_workflows"
        if not wdir.is_dir():
            return []
        out = []
        for f in sorted(wdir.glob("*.json")):
            d = _load_json(f, {})
            wf = d.get("workflow") if isinstance(d, dict) else {}
            nodes = (wf or {}).get("nodes") or []
            out.append({
                "id": f.stem,
                "filename": f.name,
                "name": (wf or {}).get("name") or d.get("title") or f.stem,
                "node_count": len(nodes),
            })
        return out

    def summary_counts(self) -> dict[str, int]:
        fc = _load_json(self.base_dir / "Fashion_Catalog" / "fashion_catalog.json", {})
        fc_items = fc.get("templates") if isinstance(fc, dict) else (fc if isinstance(fc, list) else [])
        return {
            "video_templates": len(self.list_video_templates()),
            "role_skills": len(self.list_role_skills()),
            "character_sheets": len(self.list_character_sheets()),
            "subtitles": len(self.list_subtitles().get("templates") or []),
            "thumbnails": self.list_thumbnails()["total"],
            "fashion_ootd": len(fc_items),
            "saved_workflows": len(self.list_saved_workflows()),
        }


def build_default_muse_plan(
    template_meta: dict[str, Any],
    product: dict[str, Any] | None,
    character: dict[str, Any] | None,
    custom_topic: str = "",
    num_scenes: int | None = None,
    scene_duration_sec: int | None = None,
) -> dict[str, Any]:
    """
    Build a ready-to-execute Muse AI 10s scene plan following the selected Skill-Video-Veo template.
    External AI Agents typically send their own custom scenes, while Quick-Create UI uses this generator.
    """
    tid = template_meta["slug"]
    n_scenes = int(num_scenes or template_meta["scenes_per_video"] or 3)
    dur = int(scene_duration_sec or template_meta["scene_duration_sec"] or 10)
    prod_title = (product or {}).get("title") or custom_topic or "Sản phẩm chất lượng cao"
    # Clean short spoken name (max ~9 words)
    short_name = " ".join(re.sub(r"[\[\(\{][^\]\)\}]+[\]\)\}]", "", prod_title).split()[:9]).strip() or prod_title[:45]
    prod_desc = ((product or {}).get("description") or "")[:240]
    char_app = (character or {}).get("appearance_en") or "young natural Vietnamese presenter in neat modern casual-smart attire"
    voice_desc = (character or {}).get("voice_prompt_en") or "Vibrant, radiant, upbeat, enthusiastic high-energy Northern Vietnamese voice (engaging charismatic warmth, no audible laughter), articulate crisp diction, clear studio mic"

    anchor_prompt = ""
    scenes: list[dict[str, Any]] = []
    comment_cfg: dict[str, Any] = {"enabled": False}
    disclaimer_cfg: dict[str, Any] = {"enabled": False, "text": ""}

    if tid == "nha_xuong":
        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app}, standing inside a clean bright export packing warehouse "
            f"with neatly stacked shelves, naturally holding the exact product from reference image 2 at chest level toward the camera. "
            f"Preserve 100% original packaging colors, shape, and label prints. Sony A7R V 50mm f/2.0, natural daylight."
        )
        raw_scenes = [
            (
                "Hook trợ giá xưởng",
                f"Medium close-up 9:16 handheld shot. Same Vietnamese presenter from reference image holds the exact product, tilts it gently toward lens with radiant, upbeat, enthusiastic eye contact and bright engaging energy (no frowning, no audible laughter).",
                f'[0.0-3.5s] "Cái này là sàn đang trợ giá cho các bác này!" [3.5-7.0s] "Nguyên bộ {short_name} chuẩn hàng tại xưởng luôn." [7.0-10.0s] "Xem mức ưu đãi hôm nay đảm bảo ai cũng bất ngờ!"',
                [[f"SÀN ĐANG TRỢ GIÁ CÁC BÁC NÀY", 7], [f"{short_name.upper()[:28]}", 7], ["ƯU ĐÃI TẠI XƯỞNG CỰC HỜI", 6]],
            ),
            (
                "Neo giá 3 tầng & CTA giỏ trái",
                "Same presenter, warehouse, and exact product from reference image. Counts descending tiers on fingers crisply, then gestures decisively toward bottom-left corner with a fresh serious composed expression (no smiling, no smirking, immediate cut).",
                '[0.0-3.6s] "Giá không phải mức gốc ngoài shop đâu, thấp hơn nữa cũng không luôn." [3.6-6.6s] "Mỗi tài khoản sẽ hiển thị một mức trợ giá khác nhau nha." [6.6-10.0s] "Bấm ngay giỏ hàng góc trái màn hình, thấy deal đẹp thì săn liền!"',
                [["KHÔNG PHẢI GIÁ GỐC NGOÀI SHOP", 7], ["MỖI TÀI KHOẢN MỘT MỨC GIÁ", 7], ["BẤM GIỎ HÀNG GÓC TRÁI SĂN LIỀN", 8]],
            ),
            (
                "USP chi tiết & Chốt đơn",
                "Same presenter and warehouse. Brings exact product slightly closer to camera showing tidy packaging and solid build quality, nods enthusiastically with a radiant, bright, upbeat expression (no frowning, no audible laughter, immediate cut) to close.",
                f'[0.0-3.6s] "Thiết kế gọn gàng, chất liệu chắc chắn, dùng thực tế cực kỳ tiện lợi." [3.6-7.0s] "Phù hợp dùng hằng ngày cho cả gia đình, đóng gói cẩn thận sạch sẽ." [7.0-10.0s] "Ưu đãi chớp nhoáng hôm nay thôi, hết là về giá gốc các bác nhanh tay nha!"',
                [["THIẾT KẾ GỌN GÀNG TIỆN LỢI", 6], ["ĐÓNG GÓI CẨN THẬN SẠCH SẼ", 6], ["ƯU ĐÃI HÔM NAY HẾT VỀ GIÁ GỐC", 8]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks, zero floating UI icons. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, read each word exactly once cleanly before {dur-0.4:.1f}s, no looping): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid == "suc_khoe_tpcn":
        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app}, wearing a neat civilian light-blue collared shirt (strictly NO white coat, NO stethoscope, NO medical clinic), "
            f"seated warmly behind a wooden tea consultation table with natural herbal wooden shelves in background, holding the exact product box/bottle from reference image 2 cleanly at chest level. "
            f"Preserve 100% original label and packaging. Natural soft daylight, 50mm f/2.0."
        )
        comment_text = f"Bác ơi {short_name} dùng có dễ uống và êm bụng không ạ?"
        comment_cfg = {
            "enabled": True,
            "style": "postfully_reply",
            "username": "minh_anh_92",
            "text": comment_text,
            "pos_x": "48",
            "pos_y": 840,
            "start_sec": 0.0,
            "end_sec": 4.9,
        }
        disclaimer_cfg = {
            "enabled": True,
            "text": "Thực phẩm này không phải là thuốc\\Nvà không có tác dụng thay thế thuốc chữa bệnh",
        }
        raw_scenes = [
            (
                "Hook đọc bình luận & Trả lời dẫn kịch bản",
                "Same civilian speaker at wooden tea table holding exact product from reference image. First reads the viewer comment shown on screen aloud clearly, then answers brightly, enthusiastically and crisply with lively energy (no frowning, no audible laughter) into the script.",
                f'[0.0-4.8s] "{comment_text}" [4.8-9.6s] "Dạ rất dễ dùng và êm bụng bạn nha, ai hay mệt mỏi khó chịu kéo dài đừng chủ quan bỏ qua nhé!"',
                [[f"BÁC ƠI {short_name.upper()[:18]} DÙNG ÊM KHÔNG", 7], ["DẠ RẤT DỄ DÙNG VÀ ÊM BỤNG NHA", 8], ["ĐỪNG CHỦ QUAN BỎ QUA NHÉ", 6]],
            ),
            (
                "Giới thiệu nguồn gốc, thành phần & công năng cốt lõi",
                "Same speaker at wooden tea table holds exact product cleanly toward camera while explaining authoritative origin standards and active ingredients with expressive 1-on-1 specialist prosody (no frowning, no audible laughter).",
                f'[0.0-3.4s] "Mình khuyên chọn {short_name} vì nguồn gốc kiểm định chuẩn quốc tế rất minh bạch." [3.4-9.0s] "Bảng hoạt chất cốt lõi phối hợp chuẩn hàm lượng giúp đi sâu hỗ trợ trực diện từ gốc cho sức khỏe."',
                [[f"CHỌN {short_name.upper()[:18]} CHUẨN QUỐC TẾ", 6], ["HOẠT CHẤT HỖ TRỢ TRỰC DIỆN TỪ GỐC", 7]],
            ),
            (
                "Tác dụng thực tế & Giải quyết vấn đề sức khỏe",
                "Same speaker counts key physiological benefits gently on fingers with sincere 1-on-1 specialist counseling emotion while product rests steady in hand.",
                '[0.0-4.2s] "Các dưỡng chất hiệp đồng nuôi dưỡng và phục hồi nền tảng thể trạng bền vững." [4.2-9.0s] "Hỗ trợ giải quyết rõ rệt tình trạng mệt mỏi, suy giảm sức khỏe khiến sinh hoạt hằng ngày nhẹ nhõm hơn hẳn."',
                [["DƯỠNG CHẤT HIỆP ĐỒNG PHỤC HỒI SÂU", 7], ["GIẢI QUYẾT MỆT MỎI KHỎE KHOẮN HƠN", 7]],
            ),
            (
                "Phản hồi tích cực & Chốt giá tốt hôm nay",
                "Same speaker maintains a radiant, bright, upbeat enthusiastic expression (no frowning, no audible laughter), holds exact product steady and gestures energetically toward bottom-left corner to cut immediately.",
                '[0.0-3.4s] "Đóng gói quy cách tiết kiệm, khách hàng phản hồi tích cực khen nhiều lắm nhá." [3.4-6.6s] "Mọi người kéo xuống phần đánh giá đọc là biết thực tế thế nào." [6.6-9.6s] "Bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha."',
                [["KHÁCH PHẢN HỒI RẤT TÍCH CỰC", 6], ["BẤM VÀO GIỎ HÀNG BÊN TAY TRÁI", 7], ["GIÁ TỐT CÁC BÁC THAM KHẢO NHA", 7]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, read once cleanly before {dur-0.4:.1f}s): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid == "suc_khoe_4_buoc":
        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app} (everyday civilian attire, strictly NO white coat, NO stethoscope, NO medical clinic), "
            f"seated or standing warmly in a bright cozy home living corner with natural wooden shelves softly in focus, holding the exact product from reference image 2 cleanly at chest level. "
            f"Preserve 100% original label and packaging. Natural soft daylight, 50mm f/2.0."
        )
        disclaimer_cfg = {
            "enabled": True,
            "text": "Tác dụng trải nghiệm sản phẩm là của chính tôi.\\nKết quả với mỗi người dùng có thể khác nhau.",
        }
        raw_scenes = [
            (
                "Bước 1: Mở đầu giữ chân",
                "Same speaker in cozy home corner holding exact product naturally. Speaks brightly, enthusiastically and energetically in plain everyday tone (radiant joyful demeanor, sparkling eyes, no frowning), direct engaging eye contact catching attention in the first 3 seconds.",
                '"Các bác hay thức khuya, ngồi làm việc cả ngày khiến cơ thể mệt mỏi, uể oải kéo dài, sinh hoạt hằng ngày thiếu sức sống khó chịu thì dừng lại xem ngay nhé."',
                [["THỨC KHUYA LÀM VIỆC HAY MỆT MỎI", 7], ["SINH HOẠT NẶNG NỀ DỪNG LẠI NGAY", 7]],
            ),
            (
                "Bước 2: Bất tiện phổ biến & Giải pháp",
                "Same speaker and warm home setting. Gently lifts the exact product toward camera showing packaging clearly as she introduces its name directly.",
                f'"Muốn chăm sóc cơ thể nhẹ nhàng, đỡ tốn thời gian lỉnh kỉnh để giữ nếp sinh hoạt thoải mái ngay tại nhà thì các bác tham khảo ngay dòng {short_name} này nhé."',
                [["CHĂM SÓC NHẸ NHÀNG NGAY TẠI NHÀ", 7], [f"DÙNG NGAY {short_name.upper()[:20]}", 6]],
            ),
            (
                "Bước 3: Trải nghiệm & Sự hỗ trợ thực tế",
                "Same speaker points lightly to product details while explaining practical benefits and comfortable daily experience in simple words.",
                '"Dòng này có nguồn gốc kiểm định minh bạch, hội tụ các hoạt chất tinh khiết hàm lượng chuẩn giúp hỗ trợ giải quyết trực diện tình trạng khó chịu và bồi bổ sức khỏe bền vững."',
                [["NGUỒN GỐC RÕ HOẠT CHẤT TINH KHIẾT", 7], ["HỖ TRỢ GIẢI QUYẾT VẤN ĐỀ TỪ GỐC", 7]],
            ),
            (
                "Bước 4: Tiết kiệm & Gợi mở giỏ hàng",
                "Same speaker holds a fresh, bright yet serious composed expression (no smiling, no smirking, no faint smile, no laughter) and gestures decisively toward the bottom-left cart icon for an immediate clean cut right after the last word.",
                '"Thay vì tốn kém nhiều thời gian chi phí bên ngoài thì dùng tại nhà vừa tiết kiệm vừa tiện lợi, bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha."',
                [["DÙNG TẠI NHÀ TIẾT KIỆM TIỆN LỢI", 7], ["BẤM GIỎ TRÁI GIÁ TỐT THAM KHẢO NHA", 8]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, natural warm conversational friend-to-friend tone, read each word once cleanly before {dur-0.4:.1f}s): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid == "le_anh":
        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app} (everyday civilian attire, strictly NO white coat, NO stethoscope, NO medical clinic), "
            f"seated or standing in a bright cozy home living corner with wooden shelves softly in focus, holding the exact product from reference image 2 cleanly at chest level. "
            f"Radiant, bright, upbeat, enthusiastic expression with sparkling eyes and lively warmth (NO frowning, NO stern look). Preserve 100% original label and packaging. Natural daylight, 50mm f/2.0."
        )
        disclaimer_cfg = {
            "enabled": True,
            "text": "Tác dụng trải nghiệm sản phẩm là của chính tôi.\\nKết quả với mỗi người dùng có thể khác nhau.",
        }
        raw_scenes = [
            (
                "Phần 1: Mở đầu Em đố bác nào...",
                "Same speaker in cozy home corner holding exact product steadily. Fresh, bright yet serious composed expression (no smiling, no smirking), crisp decisive direct eye contact right from 0s.",
                f'"Em đố bác nào hay thức khuya bận rộn, người cứ mệt mỏi khó chịu kéo dài mà dùng qua dòng {short_name} này đều đặn lại không thấy ưng ý nhẹ nhõm rõ rệt đấy."',
                [["EM ĐỐ BÁC NÀO HAY THỨC KHUYA", 7], ["MỆT MỎI KHÓ CHỊU DÙNG LÀ ƯNG Ý", 7]],
            ),
            (
                "Phần 2: Thành phần chính bình dân",
                "Same speaker brings exact product forward slightly showing packaging clearly, radiant upbeat enthusiastic expression (no frowning), clear lively hand gestures.",
                '"Trong này kết hợp các thành phần lành tính rất dễ hiểu, vừa hỗ trợ làm dịu cảm giác khó chịu vừa chăm sóc thể trạng hằng ngày giúp sinh hoạt nhẹ nhàng thoải mái."',
                [["THÀNH PHẦN TỰ NHIÊN DỄ HIỂU", 7], ["HỖ TRỢ LÀM DỊU CHĂM SÓC HẰNG NGÀY", 7]],
            ),
            (
                "Phần 3: Trải nghiệm thực tế & Tiết kiệm",
                "Same speaker demonstrates holding and handling packaging visibly at chest level, bright, enthusiastic high-energy expression (no frowning), articulate lively delivery.",
                '"Dòng này đạt chuẩn kiểm định nguồn gốc rõ ràng, các hoạt chất hiệp đồng tác động sâu giúp cải thiện rõ rệt tình trạng suy giảm thể trạng và nuôi dưỡng cơ thể khỏe khoắn mỗi ngày."',
                [["NGUỒN GỐC CHUẨN TÁC ĐỘNG SÂU", 7], ["CẢI THIỆN THỂ TRẠNG KHỎE MỖI NGÀY", 7]],
            ),
            (
                "Phần 4: Nên bác nào... & Giỏ hàng giá đổi",
                "Same speaker keeps a radiant, bright, enthusiastic high-energy expression (no frowning, no audible laughter) and gestures crisply toward the bottom-left cart icon for an instant cut.",
                '"Nên bác nào hay gặp tình trạng mệt mỏi, khó chịu trong sinh hoạt hằng ngày thì dùng ngay đi các bác nhé, bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha."',
                [["NÊN BÁC NÀO GẶP TÌNH TRẠNG DÙNG NGAY", 7], ["BẤM GIỎ TRÁI GIÁ TỐT THAM KHẢO NHA", 8]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, articulate crisp decisive plain everyday tone, NO smiling, NO smirking, NO laughter, read once cleanly before {dur-0.4:.1f}s with immediate cut): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid == "hue_hay_ho":
        p_val = parse_price_vnd((product or {}).get("price"))
        if p_val is None:
            canh_phrase = "tầm mấy chục cành"
        elif p_val < 50_000:
            canh_phrase = "chưa đến năm mươi cành"
        elif p_val < 100_000:
            canh_phrase = "chưa tới một trăm cành"
        elif p_val < 150_000:
            canh_phrase = "chưa tới một trăm năm mươi cành"
        elif p_val < 200_000:
            canh_phrase = "chưa tới hai trăm cành"
        else:
            canh_phrase = f"tầm hơn {max(2, p_val // 100_000)} trăm cành"

        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app} (everyday civilian attire, strictly NO white coat, NO stethoscope, NO medical clinic), "
            f"seated or standing in a bright cozy home living corner holding the exact product from reference image 2 cleanly at chest level. "
            f"Radiant, bright, upbeat, enthusiastic expression with sparkling eyes and lively warmth (NO frowning, NO stern look). Preserve 100% original packaging. Natural daylight, 50mm f/2.0."
        )
        disclaimer_cfg = {
            "enabled": True,
            "text": "Tác dụng trải nghiệm sản phẩm là của chính tôi.\\nKết quả với mỗi người dùng có thể khác nhau.",
        }
        raw_scenes = [
            (
                "Phần 1: Neo giá thực tế + Tình trạng quen thuộc",
                "Same speaker in cozy home corner holding exact product steadily, radiant, bright, enthusiastic high-energy face (no frowning), lively engaging eye contact from 0s.",
                f'"Mức giá chỉ {canh_phrase} cho dòng {short_name} chính hãng nha các bác. Ai sinh hoạt hằng ngày hay thấy mỏi mệt, bí bách khó chịu thì dừng lại xem ngay nhé."',
                [[f"CHỈ {canh_phrase.upper()[:24]}", 6], ["KHÓ CHỊU HẰNG NGÀY DỪNG XEM NGAY", 7]],
            ),
            (
                "Phần 2: Hướng dẫn dùng cụ thể + Ví von dân dã",
                "Same speaker demonstrates holding and applying packaging clearly with crisp decisive hand gestures, radiant, upbeat, enthusiastic high-energy expression (no frowning).",
                '"Sản phẩm có nguồn gốc xuất xứ đạt chuẩn kiểm định nghiêm ngặt, bảng thành phần giàu hoạt chất tinh khiết giúp bồi bổ chuyên sâu và tăng cường nền tảng sức khỏe rất rõ rệt."',
                [["NGUỒN GỐC ĐẠT CHUẨN KIỂM ĐỊNH", 6], ["HOẠT CHẤT TINH KHIẾT BỒI BỔ SÂU", 7]],
            ),
            (
                "Phần 3: Công năng & Giải quyết vấn đề sức khỏe",
                "Same speaker counts key physiological benefits crisply on fingers with sincere 1-on-1 specialist counseling emotion while holding product steadily.",
                '"Cơ chế hiệp đồng của các dưỡng chất hỗ trợ giải quyết trực diện những vấn đề mỏi mệt, thiếu hụt vi chất kéo dài, giúp cơ thể dẻo dai và phục hồi sinh lực bền vững."',
                [["CƠ CHẾ HIỆP ĐỒNG GIẢI QUYẾT TỪ GỐC", 7], ["GIÚP CƠ THỂ DẺO DAI BỀN VỮNG", 7]],
            ),
            (
                "Phần 4: Chốt trợ giá hôm nay & Giỏ trái",
                "Same speaker maintains a radiant, upbeat, enthusiastic high-energy expression (no frowning, no audible laughter) and points crisply toward bottom-left cart icon on final words.",
                f'"Hôm nay đang có trợ giá chỉ {canh_phrase}, hết ưu đãi hôm nay giá sẽ thay đổi, bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha."',
                [[f"TRỢ GIÁ HÔM NAY CHỈ {canh_phrase.upper()[:18]}", 7], ["BẤM GIỎ TRÁI GIÁ TỐT THAM KHẢO NHA", 8]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, vibrant, upbeat, enthusiastic high-energy plain everyday tone, radiant joyful warmth, NO audible laughter, immediate cut at end): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid in ("hung_beo", "gia_dung_doi_thoai_tro_gia"):
        p_val = parse_price_vnd((product or {}).get("price"))
        if p_val is not None and p_val > 0:
            ceil_k = max(30, ((p_val + 9_999) // 10_000) * 10)
            sale_num = f"{ceil_k} nghìn"
            orig_k = int(ceil_k * 2.5 // 100 * 100) or (ceil_k * 2)
            orig_num = f"{orig_k // 1000} triệu {(orig_k % 1000)} nghìn" if orig_k >= 1000 and (orig_k % 1000) else (f"{orig_k // 1000} triệu" if orig_k >= 1000 else f"{orig_k} nghìn")
        else:
            sale_num = "350 nghìn"
            orig_num = "1 triệu 300 nghìn"
        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app} in neat everyday home attire inside a bright modern living room corner, "
            f"standing or seated cleanly beside/holding the exact product from reference image 2 at true-to-life 1:1 scale. "
            f"Radiant, bright, upbeat, enthusiastic expression with sparkling eyes (NO frowning, NO stern look). Preserve 100% original design and label. Natural daylight, 50mm f/2.0."
        )
        raw_scenes = [
            (
                "Phần 1: Hook đối thoại mua 10 cái + Neo giá trợ giá",
                "Same speaker in bright modern living room holding/beside exact product, radiant, bright, upbeat enthusiastic eye contact (no frowning) gesturing crisply toward bottom-left cart.",
                f'"Nếu đúng {sale_num} tao mua mười cái. Bác mua một cái thôi em cảm ơn rồi. Chưa tới {sale_num} đâu ạ, giá gốc {orig_num}, tùy nick có mã trợ giá ở giỏ trái đó."',
                [[f"CHƯA TỚI {sale_num.upper()}", 7], ["SĂN MÃ TRỢ GIÁ GIỎ GÓC TRÁI", 7]],
            ),
            (
                "Phần 2: Ngoại hình sang trọng + Thông số nổi bật",
                "Same speaker brings camera attention clearly onto the exact product's sleek design in home setting while pointing out key build specs in lively engaging tone.",
                f'"Mẫu {short_name} này thiết kế sang trọng gọn đẹp, để phòng khách hay phòng bếp đều hợp mắt các bác ơi. Thông số tối ưu giúp vận hành êm ái và hiệu quả rõ rệt."',
                [["THIẾT KẾ SANG TRỌNG ĐỂ ĐÂU CŨNG ĐẸP", 7], ["VẬN HÀNH ÊM ÁI HIỆU QUẢ RÕ RỆT", 7]],
            ),
            (
                "Phần 3: Tiện ích điều khiển + Cấp độ & Độ bền",
                "Same speaker demonstrates operating controls cleanly on the exact product while explaining multi-level adjustment and durable everyday power efficiency.",
                '"Thao tác sử dụng rất tiện với nhiều mức linh hoạt từ nhẹ nhàng tới mạnh mẽ, chất liệu hoàn thiện chắc chắn bền bỉ lâu dài để cả nhà yên tâm dùng hằng ngày."',
                [["NHIỀU CẤP ĐỘ ĐIỀU CHỈNH TIỆN LỢI", 7], ["TIẾT KIỆM ĐIỆN BỀN BỈ LÂU DÀI", 7]],
            ),
            (
                "Phần 4: Chốt trợ giá tùy nick & Giới hạn hôm nay",
                "Same speaker maintains a radiant, upbeat, enthusiastic expression (no frowning, no audible laughter) and gestures decisively toward the bottom-left cart icon to close cleanly.",
                f'"Hôm nay có trợ giá tùy nick chưa tới {sale_num}, hết ưu đãi hôm nay giá sẽ đổi, bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha."',
                [[f"TRỢ GIÁ TÙY NICK CHƯA TỚI {sale_num.upper()[:16]}", 7], ["BẤM GIỎ TRÁI GIÁ TỐT THAM KHẢO NHA", 8]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, vibrant, upbeat, enthusiastic high-energy plain everyday conversational tone, radiant joyful warmth, NO audible laughter, immediate cut at end): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid == "gia_dung_thuc_chien":
        p_val = parse_price_vnd((product or {}).get("price"))
        if p_val is not None and p_val > 0:
            if p_val <= 99_000:
                ceil_vnd = ((max(20_000, p_val) + 9_999) // 10_000) * 10_000
                if 85_000 <= p_val <= 99_000:
                    ceil_vnd = 100_000
            else:
                ceil_vnd = ((p_val + 49_999) // 50_000) * 50_000
            exact_k_vnd = max(10_000, round(p_val / 1000) * 1000)
        else:
            ceil_vnd = 100_000
            exact_k_vnd = 96_000

        if ceil_vnd <= 50_000:
            store_high_vnd, store_mid1_vnd, store_mid2_vnd = 200_000, 150_000, 100_000
        elif ceil_vnd <= 100_000:
            store_high_vnd, store_mid1_vnd, store_mid2_vnd = 300_000, 200_000, 150_000
        elif ceil_vnd <= 150_000:
            store_high_vnd, store_mid1_vnd, store_mid2_vnd = 500_000, 300_000, 200_000
        elif ceil_vnd <= 250_000:
            store_high_vnd, store_mid1_vnd, store_mid2_vnd = 700_000, 500_000, 350_000
        else:
            store_high_vnd = int(round(max(ceil_vnd * 3, 1_000_000) / 100_000) * 100_000)
            if 950_000 <= store_high_vnd <= 1_150_000:
                store_high_vnd = 1_000_000
            store_mid1_vnd = int(round((ceil_vnd * 2) / 100_000) * 100_000)
            store_mid2_vnd = int(round((ceil_vnd * 1.5) / 100_000) * 100_000)

        ceil_w = int_to_vietnamese_words(ceil_vnd)
        exact_w = int_to_vietnamese_words(exact_k_vnd)
        high_w = int_to_vietnamese_words(store_high_vnd)
        mid1_w = int_to_vietnamese_words(store_mid1_vnd)
        mid2_w = int_to_vietnamese_words(store_mid2_vnd)
        # Extract crisp 3-word core product noun phrase without dangling numbers/units
        base_title_clean = re.sub(r"^(combo\s+\d+\s+|bộ\s+\d+\s+)", "", short_name.strip(), flags=re.I)
        core_tokens = []
        for tk in base_title_clean.split():
            if re.search(r"\d", tk):
                break
            core_tokens.append(tk)
            if len(core_tokens) >= 3:
                break
        if len(core_tokens) < 2:
            core_tokens = numbers_to_vietnamese_words(short_name).split()[:3]
        clean_short = numbers_to_vietnamese_words(" ".join(core_tokens))

        archetype = classify_household_archetype(product, custom_topic or "")
        arch_order = [
            "tabletop_hand_tool",
            "combo_stack_tabletop",
            "floor_appliance_living",
            "standing_rack_furniture",
            "wall_curtain_decor",
            "flexible_footwear_wearable",
            "consumable_wipe_household",
        ]
        arch_offset = arch_order.index(archetype) if archetype in arch_order else 0

        topic_low = (custom_topic or "").lower()
        pid_str = f"{(product or {}).get('product_id') or ''}|{short_name}|{topic_low}"
        pid_seed = sum((idx + 1) * ord(c) for idx, c in enumerate(pid_str))

        # 10 distinct opening Hooks learned from all 19 sample videos in Video\Gia dụng
        explicit_hook = None
        for hk_n in range(10, 0, -1):
            if f"hook{hk_n}" in topic_low or f"hook {hk_n}" in topic_low:
                explicit_hook = hk_n - 1
                break
        if explicit_hook is not None:
            h_idx = explicit_hook
        elif "mười cái" in topic_low or "thách giá" in topic_low:
            h_idx = 0
        elif "tùy từng nick" in topic_low or "tùy tài khoản" in topic_low or "lệch giá" in topic_low:
            h_idx = 1
        elif "đừng mua" in topic_low:
            h_idx = 2
        elif "đếm combo" in topic_low or "tặng thêm" in topic_low:
            h_idx = 4
        elif "chợ" in topic_low or "nhanh hỏng" in topic_low:
            h_idx = 5
        elif "chục năm" in topic_low or "truyền đời" in topic_low:
            h_idx = 6
        elif "từ nay" in topic_low or "bất tiện" in topic_low:
            h_idx = 7
        elif "tiền triệu" in topic_low or "khoan đục" in topic_low:
            h_idx = 8
        elif "ngày cuối" in topic_low or "sàn trợ giá" in topic_low:
            h_idx = 9
        else:
            h_idx = (pid_seed + arch_offset * 3) % 10

        b_idx = (pid_seed // 7 + arch_offset) % 2
        c_idx = (pid_seed // 11 + arch_offset * 2) % 4

        if h_idx == 0:
            comment_q = numbers_to_vietnamese_words(f"Nếu đúng mẫu {clean_short} này mà {exact_w} anh mua hẳn mười cái luôn")
            comment_cfg = {
                "enabled": True,
                "style": "postfully_reply",
                "username": "anh_tuan_hn",
                "text": comment_q,
                "pos_x": "center",
                "pos_y": 660,
                "start_sec": 0.0,
                "end_sec": 4.2,
            }
            hook_vo = (
                f'"Nếu đúng {exact_w} anh mua mười cái luôn! Bác lấy một cái là em vui rồi, '
                f'hôm nay tùy tài khoản còn chưa tới {ceil_w} ở giỏ góc trái nhé."'
            )
            hook_sub = [[f"CHUẨN GIÁ {exact_w.upper()[:20]}", 6], ["BẤM GIỎ GÓC TRÁI SĂN LIỀN NHÉ", 7]]
        elif h_idx == 1:
            comment_q = numbers_to_vietnamese_words(f"Sao giới thiệu chưa tới {ceil_w} mà bấm vào lại thấy {high_w}")
            comment_cfg = {
                "enabled": True,
                "style": "postfully_reply",
                "username": "minh_hoang_89",
                "text": comment_q,
                "pos_x": "center",
                "pos_y": 660,
                "start_sec": 0.0,
                "end_sec": 4.2,
            }
            hook_vo = (
                f'"Sao bảo chưa tới {ceil_w} mà bấm vào thấy {high_w}? Dạ tùy từng tài khoản mới có mã trợ giá thôi, '
                f'các bác vào giỏ góc trái săn liền nhé."'
            )
            hook_sub = [["TÙY TỪNG TÀI KHOẢN CÓ TRỢ GIÁ", 7], [f"CHƯA TỚI {ceil_w.upper()[:18]} Ở GIỎ TRÁI", 7]]
        elif h_idx == 2:
            hook_vo = (
                f'"{high_w.capitalize()} đừng mua nha, {mid1_w} đừng mua, {mid2_w} cũng đừng mua ạ! '
                f'Trên kênh em hôm nay trợ giá chưa tới {ceil_w} ở giỏ góc trái thôi."'
            )
            hook_sub = [[f"{high_w.upper()[:18]} ĐỪNG CÓ MUA NHA", 6], [f"HÔM NAY CHƯA TỚI {ceil_w.upper()[:18]}", 6]]
        elif h_idx == 3:
            hook_vo = (
                f'"Mua lẻ bên ngoài đã đắt đỏ, nay trả {mid1_w} các bác cũng đừng vội mua nha! '
                f'Kênh em hôm nay trợ giá mẫu {clean_short} chưa tới {ceil_w} thôi ạ."'
            )
            hook_sub = [["ĐỪNG VỘI MUA LẺ GIÁ ĐẮT ĐỎ", 6], [f"TRỢ GIÁ SÂU CHƯA TỚI {ceil_w.upper()[:16]}", 7]]
        elif h_idx == 4:
            hook_vo = (
                f'"Một điểm cộng này, hai điểm cộng này, nguyên mẫu {clean_short} chắc chắn trên tay em đây! '
                f'Ngoài tiệm bán đắt mà kênh em trợ giá chưa tới {ceil_w} ạ."'
            )
            hook_sub = [["NGUYÊN MẪU ĐẦY ĐẶN TRÊN TAY", 6], [f"KÊNH EM TRỢ GIÁ CHƯA TỚI {ceil_w.upper()[:14]}", 7]]
        elif h_idx == 5:
            hook_vo = (
                f'"Ngày thường ra chợ vài chục nghìn chỉ mua được loại mỏng dùng dăm bữa đã hỏng, '
                f'còn hôm nay kênh em trợ giá {clean_short} dày dặn chưa tới {ceil_w} ạ."'
            )
            hook_sub = [["HÀNG CHỢ MỎNG NHẸ NHANH HỎNG", 6], [f"MẪU DÀY DẶN CHƯA TỚI {ceil_w.upper()[:16]}", 7]]
        elif h_idx == 6:
            hook_vo = (
                f'"Độ bền dùng suốt nhiều năm trong nhà vẫn sáng đẹp luôn các bác ơi! '
                f'Mẫu {clean_short} dày dặn thế này mà hôm nay kênh em chưa tới {ceil_w} thôi ạ."'
            )
            hook_sub = [["ĐỘ BỀN BỈ SUỐT NHIỀU NĂM", 6], [f"HÔM NAY CHƯA TỚI {ceil_w.upper()[:18]}", 7]]
        elif h_idx == 7:
            hook_vo = (
                f'"Từ nay ở nhà các bác hết lo cảnh bất tiện hay bừa bộn mỗi ngày nữa nha! '
                f'Đã có mẫu {clean_short} tiện gọn mà hôm nay chưa tới {ceil_w} ạ."'
            )
            hook_sub = [["TỪ NAY HẾT LO BẤT TIỆN Ở NHÀ", 6], [f"THIẾT KẾ CHUẨN CHƯA TỚI {ceil_w.upper()[:15]}", 7]]
        elif h_idx == 8:
            hook_vo = (
                f'"Thay vì tốn tiền triệu hay mất công lắp đặt rườm rà chưa chắc ưng ý, '
                f'giờ các bác chỉ cần chưa tới {ceil_w} là có ngay mẫu {clean_short} cực tiện."'
            )
            hook_sub = [["KHÔNG TỐN KÉM KHÔNG RƯỜM RÀ", 6], [f"CHỈ CHƯA TỚI {ceil_w.upper()[:18]} CỰC TIỆN", 7]]
        else:
            hook_vo = (
                f'"Trợ giá sâu chỉ mở duy nhất ngày hôm nay thôi các bác ơi! '
                f'Mẫu {clean_short} đang ưu đãi chưa tới {ceil_w}, các bác bấm giỏ góc trái săn liền nhé."'
            )
            hook_sub = [["TRỢ GIÁ DUY NHẤT NGÀY HÔM NAY", 7], [f"CHƯA TỚI {ceil_w.upper()[:18]} Ở GIỎ TRÁI", 7]]

        scale_lock = estimate_product_physical_scale(product)
        face_lock = (
            f"{char_app} (bright, fresh, wide-awake, high-energy non-smiling commercial presenter face — "
            f"STRICTLY NO smiling, NO grinning, NO laughing, lips closed naturally). "
        )

        # 7 Archetype-specific Settings, Camera Angles, Camera Movements, Physical Gestures & Non-Repetitive Scripts
        if archetype == "combo_stack_tabletop":
            anchor_prompt = (
                f"Vertical 9:16 photorealistic waist-up tabletop medium shot with a subtle 5-degree downward tabletop angle "
                f"behind a warm rustic wood-grain home dining table, cozy curtain and green indoor plant backdrop in soft bokeh. "
                f"{face_lock}"
                f"Resting neatly on the wooden table in front of the presenter is the EXACT unboxed 1:1 physical product set from reference image 2 "
                f"(strictly NO cardboard shipping box, NO promotional badges) with the presenter's hands holding/presenting the hero piece naturally. {scale_lock} "
                f"Warm natural studio key-light, 35mm f/2.2, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Steady 9:16 waist-up wooden-tabletop shot. WOOD-TABLE-DEMO: Presenter taps and counts the physical unboxed 1:1 product set cleanly on the wooden table "
                "with energetic rhythm, lifts the hero piece slightly at chest height to reveal its real volume, then points crisply downward toward the bottom-left cart corner."
            )
            vis2 = (
                "Steady 9:16 wooden-tabletop medium shot. WOOD-TABLE-DEMO: Presenter lifts and tilts/separates the hero basin, bowl, or platter at chest height "
                "to showcase its deep capacity, thick sturdy rim, and balanced base, then sets it smoothly back onto the wooden table without any wobble."
            )
            vis3 = (
                "Steady 9:16 wooden-tabletop shot with foreground push-in. WOOD-TABLE-DEMO: Presenter brings the hero piece forward closer to the camera lens (~20cm) "
                "and traces the smooth rounded rim, deep inner contour, and solid bottom support with the free hand to prove durable family-grade build."
            )
            vis4 = (
                "Steady 9:16 waist-up wooden-tabletop shot. WOOD-TABLE-DEMO: Presenter rests one hand cleanly on the complete 1:1 product set on the wooden table, "
                "raises one index finger earnestly on the today-only price notice, and points downward toward the bottom-left cart corner."
            )
            if b_idx == 0:
                p2_vo = f'"Ngoài chợ mua lẻ mẫu {clean_short} cũng tốn tầm {high_w}, mà kênh em trợ giá quá hời. Thiết kế lòng sâu dày dặn, đặt lên bàn đứng cực vững chãi."'
                p3_vo = '"Các bác nhìn kỹ phần vành và đáy này, chất liệu dày cứng cáp, bo viền trơn mịn dễ rửa. Mua dùng bày biện hay sơ chế đồ ăn trong bếp tiện lắm."'
            else:
                p2_vo = f'"Ngoài tiệm bộ {clean_short} dày thế này bán tầm {high_w}, nay kênh em ưu đãi sâu. Kích thước vừa vặn, lòng rộng giúp đựng đồ hay rửa thực phẩm cực gọn."'
                p3_vo = '"Từng đường bo viền rất sắc nét, cầm đầm tay chứ không mỏng ọp ẹp như hàng chợ đâu nha. Sắm dùng hàng ngày cho cả gia đình ông bà đều ưng ý."'
            p2_sub = [[f"NGOÀI TIỆM BÁN TẦM {high_w.upper()[:16]}", 6], ["LÒNG SÂU DÀY DẶN ĐỨNG CỰC VỮNG", 7]]
            p3_sub = [["BO VIỀN TRƠN MỊN DỄ VỆ SINH", 7], ["CẦM ĐẦM TAY DÙNG CẢ NHÀ CỰC TIỆN", 7]]

        elif archetype == "floor_appliance_living":
            anchor_prompt = (
                f"Vertical 9:16 photorealistic medium-wide living-room shot inside a tidy modern Vietnamese living room with a sleek sofa, clean floor rug, and warm ambient decor. "
                f"{face_lock}"
                f"Positioned right beside the presenter at its true real-world full height/scale is the EXACT unboxed 1:1 household appliance from reference image 2 "
                f"(strictly NO cardboard box, NO text banners), fully visible from base to top. {scale_lock} "
                f"Crisp natural home lighting, 35mm f/2.4, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Vertical 9:16 medium-wide living-room shot. SPACE-INSTALL-DEMO: Both presenter and the full-scale 1:1 unboxed appliance operating smoothly beside them are clearly framed; "
                "presenter gestures toward the sleek appliance on the price-subsidy hook and points decisively downward toward the bottom-left cart corner."
            )
            vis2 = (
                "Smooth camera push-in to 9:16 medium shot framing the active upper working section of the 1:1 appliance beside the presenter. SPACE-INSTALL-DEMO: "
                "Presenter extends an open palm smoothly to demonstrate wide, quiet, even performance across the entire room space."
            )
            vis3 = (
                "Medium close-up 9:16 shot framing the appliance's control panel/head and presenter's hands. SPACE-INSTALL-DEMO: "
                "Presenter presses the remote control or touch speed/mode buttons directly, highlighting effortless multi-level adjustment and energy-saving durability."
            )
            vis4 = (
                "Medium-wide 9:16 living-room framing showing the full 1:1 appliance beside the presenter. SPACE-INSTALL-DEMO: "
                "Presenter raises one index finger earnestly on the today-only account-subsidy reminder and points cleanly downward toward the bottom-left cart corner."
            )
            if b_idx == 0:
                p2_vo = f'"Ngoài siêu thị mẫu {clean_short} bán tầm {high_w}, mà hôm nay kênh em trợ giá sâu. Máy vận hành êm ái, tỏa đều khắp căn phòng rộng mà rất tiết kiệm điện."'
                p3_vo = '"Các bác nhìn cụm điều khiển này, chỉnh nhiều cấp độ trực tiếp hoặc bấm từ xa cực nhàn. Động cơ bền bỉ, đặt phòng khách hay phòng ngủ đều sang trọng."'
            else:
                p2_vo = f'"Bình thường sắm {clean_short} chính hãng tốn tầm {high_w}, nay trên kênh em giá quá tốt. Kiểu dáng gọn đẹp trang nhã, bật chạy êm ru không gây ồn khó chịu."'
                p3_vo = '"Từng chế độ phản hồi rất nhạy, người lớn tuổi trong nhà cũng thao tác dễ dàng ngay. Linh kiện chắc chắn, cắm điện dùng bền bỉ suốt nhiều năm liền."'
            p2_sub = [[f"NGOÀI SIÊU THỊ TẦM {high_w.upper()[:16]}", 6], ["VẬN HÀNH ÊM ÁI TIẾT KIỆM ĐIỆN", 7]]
            p3_sub = [["ĐIỀU KHIỂN NHẠY NHIỀU CẤP ĐỘ", 7], ["ĐẶT PHÒNG KHÁCH PHÒNG NGỦ ĐỀU SANG", 7]]

        elif archetype == "standing_rack_furniture":
            anchor_prompt = (
                f"Vertical 9:16 photorealistic full-body wide room shot inside a bright spacious wood-floor home utility/balcony room. "
                f"{face_lock}"
                f"Standing naturally right beside/behind the EXACT full-size 1:1 unboxed standing rack/furniture from reference image 2 "
                f"(fully visible from floor wheels/legs to top bar, strictly NO cardboard box). {scale_lock} "
                f"Bright clean daylight, 28mm f/2.8, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Full-body wide 9:16 wood-floor room shot. SPACE-INSTALL-DEMO: Presenter grips the upper frame of the full-size 1:1 rack, "
                "rolls or shifts it smoothly on the floor to prove effortless stability and mobility, then points downward toward the bottom-left cart corner."
            )
            vis2 = (
                "Medium-wide 9:16 shot. SPACE-INSTALL-DEMO: Presenter demonstrates extending/adjusting the horizontal span of the 1:1 rack "
                "and taps the thick rust-resistant metal tubes firmly to prove heavy load-bearing strength indoors or on a sunny balcony."
            )
            vis3 = (
                "Smooth camera push-in to knees-to-head 9:16 medium shot. SPACE-INSTALL-DEMO: Presenter demonstrates folding the smart support joints "
                "neatly inward to show how compactly the entire frame collapses for corner storage when not in use."
            )
            vis4 = (
                "Full-body wide 9:16 shot standing beside the sturdy 1:1 rack. SPACE-INSTALL-DEMO: "
                "Presenter raises one index finger earnestly on the today-only promo notice and points decisively downward toward the bottom-left cart corner."
            )
            if b_idx == 0:
                p2_vo = f'"Ngoài tiệm mẫu {clean_short} khung dày này bán tầm {high_w}. Chất liệu thép sáng khỏe chịu lực tốt, để ban công nắng mưa hay sân vườn đều không lo han gỉ."'
                p3_vo = '"Điểm hay là kéo rộng thu gọn cực linh hoạt, không dùng nữa các bác gập phẳng cất sát góc tường. Chân đế di chuyển trơn tru, tiết kiệm diện tích tối đa."'
            else:
                p2_vo = f'"Nhà bác nào ở chung cư hay nhà phố dùng {clean_short} tiện hơn hẳn loại cồng kềnh. Khung ống dày dặn cứng cáp, treo nhiều đồ nặng vẫn đứng cực vững."'
                p3_vo = '"Các khớp nối thiết kế thông minh, mở ra dùng hay gập gọn lại chỉ mất vài giây thôi các bác ạ. Vừa thoáng gọn nhà cửa vừa bền bỉ suốt nhiều năm."'
            p2_sub = [["KHUNG THÉP DÀY CHỊU LỰC CỰC TỐT", 7], ["NẮNG MƯA BAN CÔNG KHÔNG LO HAN GỈ", 7]]
            p3_sub = [["KÉO RỘNG GẬP GỌN CHỈ VÀI GIÂY", 7], ["CẤT GÓC TƯỜNG TIẾT KIỆM DIỆN TÍCH", 7]]

        elif archetype == "wall_curtain_decor":
            anchor_prompt = (
                f"Vertical 9:16 photorealistic medium-wide 15-degree 3/4 standing interior shot showing the presenter standing beside a clean home window or interior wall "
                f"where the EXACT 1:1 unboxed curtain, artwork, or wall decor from reference image 2 is cleanly mounted in full flat view (strictly NO packaging bag/box). "
                f"{face_lock}{scale_lock} "
                f"Soft natural interior lighting, 35mm f/2.4, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Medium-wide 9:16 interior wall/window shot. SPACE-INSTALL-DEMO: Presenter sweeps an open hand across the full mounted 1:1 curtain/wall decor "
                "to highlight its rich elegant drape and instant room upgrade, then points crisply downward toward the bottom-left cart corner."
            )
            vis2 = (
                "Medium close-up 9:16 texture inspection shot. SPACE-INSTALL-DEMO: Presenter pinches and rubs the thick multi-layer fabric or waterproof silk surface "
                "between fingers near the camera so viewers clearly see the dense weave, crisp pattern, and soft premium finish."
            )
            vis3 = (
                "Medium 9:16 installation demo shot. SPACE-INSTALL-DEMO: Presenter smooths the upper peel-and-stick mounting edge firmly onto the wall/window frame "
                "showing zero-drill convenience, then gathers/styles the tieback or traces the balanced decorative layout cleanly."
            )
            vis4 = (
                "Medium-wide 9:16 standing interior shot beside the neatly mounted 1:1 product. SPACE-INSTALL-DEMO: "
                "Presenter raises one index finger earnestly on the today-only promo notice and points downward toward the bottom-left cart corner."
            )
            if b_idx == 0:
                p2_vo = f'"Bề mặt mẫu {clean_short} dệt dày dặn nhiều lớp, họa tiết sắc nét làm sang hẳn căn phòng các bác ạ. Chắn nắng cản nhiệt hay chống ẩm bụi đều rất hiệu quả."'
                p3_vo = '"Các bác không cần khoan đục tường vất vả đâu, có sẵn phụ kiện dán bám chắc lên tường, gỗ hay kính. Lắp xong trong vài phút, vừa lịch sự vừa bền màu."'
            else:
                p2_vo = f'"Thay vì thuê thợ lắp tốn tiền triệu, mẫu {clean_short} lên form phẳng đẹp ấm cúng ngay. Chất liệu dày mềm cao cấp, lau chùi vệ sinh hàng ngày rất nhàn."'
                p3_vo = '"Phụ kiện đi kèm bám chắc trên mọi bề mặt, muốn vén gọn đón sáng hay trang trí phòng đều tiện. Trong giỏ hàng đang có đủ kích thước cho các bác chọn."'
            p2_sub = [["CHẤT LIỆU DÀY DẶN LÊN FORM SANG", 7], ["CHẮN NẮNG CHỐNG ẨM CỰC HIỆU QUẢ", 7]]
            p3_sub = [["DÁN CHẮC KHÔNG CẦN KHOAN ĐỤC TƯỜNG", 7], ["LẮP NHANH VÀI PHÚT ĐỦ KÍCH THƯỚC", 7]]

        elif archetype == "flexible_footwear_wearable":
            anchor_prompt = (
                f"Vertical 9:16 photorealistic shallow-DOF (f/2.0) studio display-table medium close-up with warm wood and botanical bokeh backdrop. "
                f"{face_lock}"
                f"Above the clean display table at chest-foreground height (~20cm from lens), the presenter holds the EXACT unboxed 1:1 product from reference image 2 "
                f"razor-sharp in center foreground (strictly NO shoebox, NO watchbox, NO text stickers). {scale_lock} "
                f"Crisp studio key-light highlighting material texture, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Locked tripod 9:16 foreground-hero tabletop shot. FORE-MACRO ACTION: Presenter tilts the razor-sharp 1:1 unboxed item in the center foreground (~20cm from lens) "
                "to showcase its clean molded silhouette and premium finish, then points crisply downward toward the bottom-left cart corner."
            )
            vis2 = (
                "Locked tripod 9:16 shallow-DOF shot. FORE-MACRO ACTION: Using both hands in the sharp foreground, presenter actively flexes/compresses the resilient body "
                "(or taps the scratch-resistant surface and strap) to prove solid one-piece durability and comfortable daily wear."
            )
            vis3 = (
                "Locked tripod 9:16 macro detail shot. FORE-MACRO ACTION: Presenter turns the underside/sole or key functional face straight toward the camera lens (~18cm) "
                "and traces the anti-slip grooves, water-resistant finish, and ergonomic contour directly with the index finger."
            )
            vis4 = (
                "Locked tripod 9:16 foreground-hero tabletop shot. FORE-MACRO ACTION: Presenter holds the 1:1 item cleanly in center foreground, "
                "raises one index finger earnestly on the today-only subsidy notice, and points downward toward the bottom-left cart corner."
            )
            if b_idx == 0:
                p2_vo = f'"Mẫu {clean_short} hoàn thiện nguyên khối dày dặn, dẻo dai êm ái chứ không cứng giòn nhanh hỏng như hàng chợ. Mang vào ôm vừa vặn, dùng cả ngày vẫn nhẹ tênh."'
                p3_vo = '"Các bác nhìn kỹ mặt chi tiết và phần đế này, chống trơn trượt chống bám nước cực kỳ an tâm. Đi mưa rửa nước thoải mái, đi làm hay đi chơi đều hợp."'
            else:
                p2_vo = f'"Ngoài cửa hàng mẫu {clean_short} chuẩn xịn bán tầm {high_w}, mà hôm nay kênh em trợ giá sâu. Chất liệu cao cấp bền màu, không bong tróc hay xuống form đâu ạ."'
                p3_vo = '"Từng đường nét gia công tỉ mỉ, thoáng nhẹ không gây bí hay cấn đau khi dùng liên tục mỗi ngày. Kiểu dáng thanh lịch tôn dáng, đủ phân loại cho các bác chọn."'
            p2_sub = [["HOÀN THIỆN DÀY DẶN ÊM ÁI BỀN BỈ", 7], ["KHÔNG NHANH HỎNG NHƯ HÀNG NGOÀI CHỢ", 7]]
            p3_sub = [["CHỐNG NƯỚC CHỐNG TRƯỢT CỰC AN TÂM", 7], ["ĐỦ PHÂN LOẠI DÙNG HÀNG NGÀY ĐỀU ĐẸP", 7]]

        elif archetype == "consumable_wipe_household":
            anchor_prompt = (
                f"Vertical 9:16 photorealistic eye-to-chest warm home tabletop medium close-up with warm ambient lamp and plant bokeh behind. "
                f"{face_lock}"
                f"Neatly displayed on the front tabletop is the EXACT unboxed 1:1 household pack/bottle product from reference image 2 "
                f"while the presenter holds one hero 1:1 unit prominently at chest-foreground level (strictly NO promotional text banners). {scale_lock} "
                f"Clean natural studio lighting, 35mm f/2.2, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Steady 9:16 home-tabletop shot. FORE-MACRO ACTION: Presenter pats/presents the generous 1:1 pack or container clearly in the center foreground "
                "highlighting its full household value, then points crisply downward toward the bottom-left shopping cart corner."
            )
            vis2 = (
                "Steady 9:16 tabletop medium close-up. FORE-MACRO ACTION: Presenter holds the 1:1 pack/container at chest height, gesturing naturally with the free hand "
                "to contrast instant ready-to-use convenience against messy time-consuming traditional cleaning prep."
            )
            vis3 = (
                "Shallow-DOF 9:16 foreground proof shot. FORE-MACRO ACTION: Presenter brings the product detail/pulled sample sheet close to the camera lens (~18cm), "
                "demonstrating its thick tear-resistant texture, clean moisture/concentration, and zero-residue quality right in front of viewers."
            )
            vis4 = (
                "Steady 9:16 tabletop shot holding the 1:1 product cleanly above the table. FORE-MACRO ACTION: "
                "Presenter raises one index finger earnestly on the today-only account-subsidy notice and points downward toward the bottom-left cart corner."
            )
            if b_idx == 0:
                p2_vo = f'"Bình thường dọn dẹp pha chế lỉnh kỉnh rất mất công, giờ dùng ngay {clean_short} tiện hơn hẳn. Mua lẻ ngoài tiệm đắt mà hôm nay kênh em trợ giá quá hời."'
                p3_vo = '"Kết cấu bên trong dày dặn đậm đặc, làm sạch nhanh mà không để lại xơ bụi hay vệt bám trên bề mặt. Hương thơm dịu nhẹ tự nhiên, không gian sạch thoáng ngay."'
            else:
                p2_vo = f'"Ngoài tạp hóa mua lẻ {clean_short} tính ra tới {high_w}, còn kênh em trợ giá sâu lấy lượt bán. Đóng gói kín giữ chất lượng lâu, lấy dùng mỗi ngày cực tiện."'
                p3_vo = '"Các bác nhìn chất lượng thực tế này, dịu nhẹ cho da tay mà xử lý vết bẩn mùi hôi cực gọn. Trữ sẵn trong nhà dùng được rất lâu, tiết kiệm hẳn chi phí."'
            p2_sub = [["DỌN DẸP NHANH GỌN KHÔNG MẤT CÔNG", 7], ["MUA TRÊN KÊNH TRỢ GIÁ HỜI HƠN LẺ", 7]]
            p3_sub = [["SẠCH NHANH KHÔNG ĐỂ LẠI VỆT BÁM", 7], ["HƯƠNG DỊU NHẸ DÙNG LÂU TIẾT KIỆM", 7]]

        else:
            # Archetype A (default): tabletop_hand_tool — matte-black tabletop + Hand-Driven Macro Push-In
            anchor_prompt = (
                f"Vertical 9:16 photorealistic eye-to-chest medium close-up portrait behind a clean matte-black tabletop surface "
                f"inside a modern tidy kitchen/home studio background with soft natural depth-of-field. "
                f"{face_lock}"
                f"Positioned prominently in the center foreground right above the black tabletop at chest height, the presenter holds the EXACT unboxed physical product from reference image 2 "
                f"(strictly NO cardboard packaging box, NO promotional badges) upright in hand. {scale_lock} "
                f"Crisp front studio key-light highlighting the real material finish, 35mm f/2.2, zero text overlays, zero watermarks."
            )
            vis1 = (
                "Locked tripod 9:16 eye-to-chest black-tabletop shot. FORE-MACRO ACTION: In the first 3 seconds the presenter brings the exact 1:1 unboxed physical product "
                "slightly forward toward the camera lens tilting it lightly so viewers inspect its real build, then settles it upright above the black tabletop while pointing decisively downward toward the bottom-left cart corner."
            )
            vis2 = (
                "Locked tripod 9:16 black-tabletop medium close-up. FORE-MACRO ACTION: One hand grips the base/body of the 1:1 unboxed product steadily above the black tabletop "
                "while the other hand gestures on the outside store price comparison, then actively operates or articulates the functional mechanism smoothly in front of the camera."
            )
            vis3 = (
                "Locked tripod 9:16 tabletop shot with shallow depth-of-field. FORE-MACRO ACTION: The presenter pushes the key functional detail/joints of the 1:1 unboxed product "
                "forward close toward the camera lens (~18cm from lens, filling the sharp center foreground) and taps/points directly at the precision build with the index finger, then pulls back smoothly to stroke its durable finish."
            )
            vis4 = (
                "Locked tripod 9:16 black-tabletop medium close-up. FORE-MACRO ACTION: One hand holds the exact 1:1 unboxed product upright in center foreground above the black tabletop "
                "while the free hand opens palm on the under-threshold price, raises one index finger earnestly on the today-only notice, and points crisply downward toward the bottom-left cart corner."
            )
            has_360 = bool(re.search(r"360|xoay", f"{short_name} {(product or {}).get('description') or ''}", re.I))
            if has_360:
                p2_vo = f'"Ngoài cửa hàng bán mẫu {clean_short} tầm {high_w}, mà trên kênh em hôm nay quá hời luôn. Lắp vào dùng xoay ba trăm sáu mươi độ cực kỳ linh hoạt."'
                p3_vo = '"Các bác nhìn kỹ đây này, từng chế độ điều chỉnh trực tiếp ngay trên thân rất tiện lợi. Bề mặt sáng bóng chắc chắn, thao tác đóng mở gạt xoay cực mượt tay."'
                p2_sub = [[f"NGOÀI CỬA HÀNG TẦM {high_w.upper()[:18]}", 6], ["XOAY BA TRĂM SÁU MƯƠI ĐỘ LINH HOẠT", 7]]
                p3_sub = [["ĐIỀU CHỈNH TRỰC TIẾP CỰC TIỆN LỢI", 7], ["HOÀN THIỆN SÁNG BÓNG RẤT MƯỢT TAY", 7]]
            elif b_idx == 0:
                p2_vo = f'"Ngoài cửa hàng bán mẫu {clean_short} tầm {high_w}, mà hôm nay kênh em trợ giá sâu. Chất liệu dày dặn cứng cáp chống han gỉ, lắp dùng trong bếp cực gọn."'
                p3_vo = '"Các bác nhìn kỹ từng mối ghép và độ dày này, gia công sắc nét chắc chắn làm sao hỏng được. Dùng hàng ngày rất thuận tiện, lau nhẹ là sáng bóng ngay."'
                p2_sub = [[f"NGOÀI CỬA HÀNG TẦM {high_w.upper()[:18]}", 6], ["CHẤT LIỆU DÀY DẶN CHỐNG HAN GỈ", 7]]
                p3_sub = [["GIA CÔNG SẮC NÉT CỰC CHẮC CHẮN", 7], ["DÙNG HÀNG NGÀY GỌN GÀNG SÁNG BÓNG", 7]]
            else:
                p2_vo = f'"Ngoài tiệm sắm mẫu {clean_short} xịn tốn tầm {high_w}, nay kênh em ưu đãi quá tốt. Thiết kế thông minh vừa vặn, giúp gian bếp gia đình ngăn nắp hẳn."'
                p3_vo = '"Đưa sát lại để các bác xem độ hoàn thiện này, bề mặt dày đầm tay, chịu lực tốt suốt nhiều năm. Sắm một lần dùng lâu dài cho cả nhà quá xứng đáng."'
                p2_sub = [[f"NGOÀI TIỆM BÁN TẦM {high_w.upper()[:16]}", 6], ["THIẾT KẾ THÔNG MINH GỌN GÀNG BẾP", 7]]
                p3_sub = [["BỀ MẶT DÀY ĐẦM TAY CHỊU LỰC TỐT", 7], ["MUA MỘT LẦN DÙNG BỀN NHIỀU NĂM", 7]]

        # 4 Rotating Closing CTA Variants learned from all 19 sample videos (100% policy-clean dynamic pricing notice)
        if c_idx == 0:
            p4_vo = f'"Giá chưa tới {ceil_w} mà tùy tài khoản còn có thêm mã trợ giá. Ưu đãi chỉ mở hôm nay và sẽ thay đổi khi hết chương trình, bác bấm góc trái chốt nhé."'
            p4_sub = [[f"CHƯA TỚI {ceil_w.upper()[:20]}", 6], ["ƯU ĐÃI HÔM NAY BẤM GÓC TRÁI CHỐT NHÉ", 8]]
        elif c_idx == 1:
            p4_vo = f'"Kênh em chỉ xin được vài chục suất chưa tới {ceil_w} hôm nay thôi. Hết khuyến mãi là giá thay đổi ngay, các bác bấm giỏ góc trái săn liền nhé."'
            p4_sub = [["CHỈ VÀI CHỤC SUẤT TRONG HÔM NAY", 7], [f"CHƯA TỚI {ceil_w.upper()[:16]} BẤM TRÁI SĂN NHÉ", 7]]
        elif c_idx == 2:
            p4_vo = f'"Trong giỏ góc trái có đủ phân loại trợ giá chưa tới {ceil_w} cực hời. Ưu đãi chỉ mở hôm nay và sẽ thay đổi khi kết thúc, bác bấm chốt luôn nhé."'
            p4_sub = [[f"ĐỦ PHÂN LOẠI CHƯA TỚI {ceil_w.upper()[:14]}", 7], ["CHỈ TRONG HÔM NAY BẤM TRÁI CHỐT NHÉ", 7]]
        else:
            p4_vo = f'"Tùy từng tài khoản mới hiện mã trợ giá chưa tới {ceil_w} thôi ạ. Ưu đãi chỉ mở hôm nay và sẽ thay đổi khi kết thúc, bác bấm góc trái nhé."'
            p4_sub = [["TÙY TÀI KHOẢN CÓ MÃ TRỢ GIÁ SÂU", 7], ["BẤM GIỎ GÓC TRÁI KIỂM TRA CHỐT NHÉ", 7]]

        raw_scenes = [
            ("Phần 1: Hook Thực Chiến + Khoe Sản Phẩm Thật 1:1 & Chỉ Giỏ Góc Trái", vis1, hook_vo, hook_sub),
            (f"Phần 2: Chất Liệu & Giá Trị Thực Tế ({archetype})", vis2, p2_vo, p2_sub),
            (f"Phần 3: Cận Cảnh Thao Tác Kiểm Chứng Công Năng ({archetype})", vis3, p3_vo, p3_sub),
            ("Phần 4: Trợ Giá Tùy Tài Khoản + Lưu Ý Chỉ Trong Hôm Nay & Chốt Giỏ Trái", vis4, p4_vo, p4_sub),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            clean_vo = numbers_to_vietnamese_words(vo)
            clean_phrases = [[numbers_to_vietnamese_words(str(p_txt)), int(p_w)] for p_txt, p_w in phrases]
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "voice_text": clean_vo.strip('"'),
                "video_prompt": (
                    f"Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"Vietnamese spoken dialogue: {clean_vo}"
                ),
                "subtitle_phrases": clean_phrases,
            })

    elif tid == "sk1_chuyen_gia_suc_khoe":
        # Template SK 1 — learned 1:1 from 1738568768494208854_nv3_v1.mp4 (27.9s, 1.22x snappy specialist flow)
        blob = f"{prod_title} {prod_desc} {custom_topic}".lower()
        clean_prod = numbers_to_vietnamese_words(short_name)
        clean_short = " ".join(clean_prod.split()[:6]).strip()
        scale_lock = estimate_product_physical_scale(product)
        char_region = str((character or {}).get("region") or "south").lower()
        voice_region_txt = "Southern Saigon female specialist voice" if char_region == "south" else "Northern Hanoi female specialist voice"
        if str((character or {}).get("gender") or "female").lower() == "male":
            voice_region_txt = voice_region_txt.replace("female", "male")

        if re.search(r"kem|serum|da\b|mụn|thâm|nám|dưỡng ẩm|phục hồi da|sữa rửa mặt", blob):
            setting_key = "skincare_herbal"
            setting_en = (
                "bright serene minimalist skincare consultation studio, warm ivory architectural backdrop with soft botanical leaves in f/2.0 bokeh, "
                "sleek light-stone consultation table at the very bottom edge"
            )
            p1_vo = '"Tối nào soi gương cũng thấy da sạm xỉn, vết thâm cũ bám lì mãi không mờ, bề mặt khô căng và dễ mẩn đỏ mỗi khi đổi thời tiết..."'
            p2_vo = f'"Dưỡng đủ loại mà da vẫn kém mịn, nhạy cảm dễ khô rát mỗi ngày thì tìm hiểu ngay {clean_short} này."'
            p3_vo = '"Với bảng thành phần thảo dược dịu nhẹ chuẩn kiểm định, tinh chất thấm sâu làm dịu biểu bì yếu, cấp ẩm đều và hỗ trợ cải thiện sắc da sáng mịn từ gốc."'
            p4_vo = '"Muốn phục hồi nền da khỏe, mờ thâm sạm và mịn màng hơn thì nên dùng sớm nhé. Hôm nay đang có giá tốt, bấm vào bên tay trái chốt luôn nhé."'
            p1_sub = [["TỐI NÀO SOI GƯƠNG CŨNG THẤY DA SẠM XỈN", 9], ["VẾT THÂM CŨ BÁM LÌ BỀ MẶT KHÔ CĂNG", 9]]
            p2_sub = [["DƯỠNG ĐỦ LOẠI DA VẪN NHẠY CẢM KHÔ RÁT", 9], [f"TÌM HIỂU NGAY {clean_short.upper()[:20]}", 7]]
            p3_sub = [["THẢO DƯỢC DỊU NHẸ THẤM SÂU BIỂU BÌ", 8], ["CẤP ẨM HỖ TRỢ SÁNG MỊN DA TỪ GỐC", 9]]
            p4_sub = [["MUỐN PHỤC HỒI NỀN DA KHỎE NÊN DÙNG SỚM", 9], ["HÔM NAY GIÁ TỐT BẤM BÊN TAY TRÁI CHỐT NHÉ", 10]]
        elif re.search(r"magie|magnesium|canxi|vitamin|kẽm|zinc|omega|collagen|d3|b6|b12|k2|lutein", blob):
            setting_key = "modern_nutrition"
            setting_en = (
                "bright sunlit modern nutrition and wellness consultation studio, soft natural daylight filtering through sheer white curtains, "
                "light-oak wooden shelves with green indoor botanical plants softly blurred in f/2.0 bokeh behind a clean light-oak consultation table at the bottom edge"
            )
            p1_vo = '"Đêm nào cũng trằn trọc khó vào giấc, đầu óc căng thẳng nặng nề, sáng thức dậy cơ bắp vẫn mỏi nhừ và hụt năng lượng làm việc..."'
            p2_vo = f'"Cứ hay tê mỏi tay chân, cơ khớp căng cứng ban đêm và thể lực xuống sức mỗi khi trái gió thì tìm hiểu ngay {clean_short} này."'
            p3_vo = '"Nhà máy đạt chuẩn quốc tế Gê Em Pê minh bạch, công thức hội tụ các vi chất tinh khiết hấp thu êm dịu giúp thư giãn thần kinh và cơ bắp từ gốc."'
            p4_vo = '"Muốn dịu mỏi cơ, ngủ sâu và khỏe đề kháng hơn thì nên dùng sớm nhé. Hôm nay đang có giá tốt, bấm vào bên tay trái chốt luôn nhé."'
            p1_sub = [["ĐÊM NÀO CŨNG TRẰN TRỌC KHÓ VÀO GIẤC", 8], ["SÁNG DẬY CƠ BẮP MỎI NHỪ HỤT NĂNG LƯỢNG", 9]]
            p2_sub = [["TÊ MỎI TAY CHÂN CƠ KHỚP CĂNG CỨNG ĐÊM", 9], [f"TÌM HIỂU NGAY {clean_short.upper()[:20]}", 7]]
            p3_sub = [["NHÀ MÁY CHUẨN QUỐC TẾ GÊ EM PÊ", 8], ["VI CHẤT TINH KHIẾT DỊU THẦN KINH CƠ BẮP", 9]]
            p4_sub = [["MUỐN NGỦ SÂU GIẤC DỊU MỎI CƠ DÙNG SỚM", 9], ["HÔM NAY GIÁ TỐT BẤM BÊN TAY TRÁI CHỐT NHÉ", 10]]
        else:
            setting_key = "oriental_herbal"
            setting_en = (
                "warm luxury Oriental herbal and traditional wellness consultation room (phòng trà tư vấn Đông y cao cấp), "
                "rich dark-walnut wooden apothecary shelves softly blurred in warm golden-amber f/2.0 bokeh, "
                "dark-walnut wooden consultation table at the bottom edge with a small porcelain teacup neatly set off to the bottom-left side"
            )
            p1_vo = '"Đêm nào cũng trằn trọc mất ngủ, cứ phải dậy đi tiểu đêm hai ba lần làm giấc ngủ đứt quãng, sáng thức dậy người mệt lả và tinh thần uể oải..."'
            p2_vo = f'"Cứ hay đau mỏi ngang thắt lưng, nhức mỏi đầu gối, tê mỏi chân tay và hụt sinh lực mỗi ngày thì tìm hiểu ngay {clean_short} này."'
            p3_vo = '"Quy tụ các thảo dược thiên nhiên quý sạch lành không chất bảo quản, tinh chất hòa quyện giúp bồi bổ khí huyết, dưỡng thận khỏe và nâng cao thể lực bền bỉ từ gốc."'
            p4_vo = '"Muốn dưỡng thận khỏe, giảm tiểu đêm và đỡ mỏi lưng thì nên dùng sớm nhé. Hôm nay đang có giá tốt, bấm vào bên tay trái chốt luôn nhé."'
            p1_sub = [["ĐÊM NÀO CŨNG TRẰN TRỌC TIỂU ĐÊM HAI BA LẦN", 10], ["SÁNG THỨC DẬY NGƯỜI MỆT LẢ UỂ OẢI", 8]]
            p2_sub = [["ĐAU MỎI NGANG LƯNG NHỨC GỐI TÊ TAY CHÂN", 9], [f"TÌM HIỂU NGAY {clean_short.upper()[:20]}", 7]]
            p3_sub = [["THẢO DƯỢC QUÝ THIÊN NHIÊN KHÔNG CHẤT BẢO QUẢN", 10], ["BỒI BỔ KHÍ HUYẾT DƯỠNG THẬN KHỎE TỪ GỐC", 9]]
            p4_sub = [["MUỐN DƯỠNG THẬN KHỎE GIẢM TIỂU ĐÊM DÙNG SỚM", 10], ["HÔM NAY GIÁ TỐT BẤM BÊN TAY TRÁI CHỐT NHÉ", 10]]

        anchor_prompt = (
            f"Vertical 9:16 photorealistic 8K medium waist-up commercial consultation portrait of {char_app}. "
            f"FACIAL EXPRESSION: bright, fresh, wide-awake, high-energy confident specialist demeanor with sparkling alert eyes and uplifted brows, "
            f"STRICTLY NO SMILING, NO GRINNING, NO TEETH SHOWING (lips closed naturally in a calm, confident, energetic non-smiling presenter expression). "
            f"PRODUCT & EXACT 1:1 PHYSICAL SCALE: in the presenter's left hand (viewer's right) at chest level, holding ONLY ONE clean unboxed physical product unit from reference image 2 "
            f"upright facing camera with fingers never covering the front label (strictly NO extra bottles, NO loose capsules/herbs, NO text banners). {scale_lock} "
            f"Right hand (viewer's left) open in a poised natural specialist gesture. "
            f"SETTING: {setting_en}. Zero text overlays, zero watermarks."
        )
        common_sk1_vis = (
            f"Keep the exact 1:1 physical product steady in the presenter's left hand (viewer's right) at the exact size shown in the anchor image "
            f"(NEVER enlarge, shrink, morph, or swap hands). Bright, fresh, wide-awake, high-energy presenter face WITHOUT smiling "
            f"(STRICTLY NO SMILING, NO GRINNING, NO LAUGHING) and precise 1:1 lip-sync matching every Vietnamese syllable in {voice_region_txt}. "
            f"Speak at a clear, steady, energetic conversational pace (~3.7 syllables/sec — NEVER rushed, NEVER swallowing words, "
            f"pronounce opening and final words crystal-clearly in one continuous smooth breath, closing lips calmly right around 8.8s)."
        )
        raw_scenes = [
            (
                f"Phần 1: Đi Thẳng Nỗi Đau 1 (Không chào hỏi / Không 'bác nào') — {setting_key}",
                f"{common_sk1_vis} Leans slightly forward over the consultation table with urgent, direct 1-on-1 specialist gestures of the right hand hitting the pain point from syllable 1.",
                p1_vo,
                p1_sub,
            ),
            (
                "Phần 2: Nỗi Đau 2 Trực Diện + Giới Thiệu Sản Phẩm",
                f"{common_sk1_vis} Gestures naturally with the right hand while listing secondary symptoms, then highlights the exact 1:1 product held cleanly at chest level in the left hand.",
                p2_vo,
                p2_sub,
            ),
            (
                "Phần 3: Nguồn Gốc Chuẩn Kiểm Định + Bảng Thành Phần & Cơ Chế Từ Gốc",
                f"{common_sk1_vis} Speaks with confident specialist authority, counting the key active ingredients/herbs cleanly on the right fingers while holding the 1:1 product steady in the left hand.",
                p3_vo,
                p3_sub,
            ),
            (
                "Phần 4: Lời Khuyên Trực Diện + Bấm Bên Tay Trái Chốt Luôn",
                f"{common_sk1_vis} Nods earnestly on the sincere recommendation, then points the right hand crisply downward toward the bottom-left cart corner on 'bấm vào bên tay trái chốt luôn nhé'.",
                p4_vo,
                p4_sub,
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            clean_vo = numbers_to_vietnamese_words(vo)
            clean_phrases = [[numbers_to_vietnamese_words(str(p_txt)), int(p_w)] for p_txt, p_w in phrases]
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "voice_text": clean_vo.strip('"'),
                "video_prompt": (
                    f"Vertical 9:16, {dur}s. {vis} "
                    f"STRICTLY CLEAN FRAME: absolutely ZERO subtitles, ZERO captions, ZERO Vietnamese text at the bottom, ZERO watermarks. "
                    f"Vietnamese spoken dialogue: {clean_vo}"
                ),
                "subtitle_phrases": clean_phrases,
            })

    elif tid == "gia_dung" or tid in HOUSEHOLD_TIER_BY_SLUG:
        if tid == "gia_dung":
            tier_label, sale_phrase, outside_ref = pick_household_tier_for_price((product or {}).get("price"))
        else:
            tier_label, sale_phrase, outside_ref = HOUSEHOLD_TIER_BY_SLUG[tid]
        anchor_prompt = (
            f"Close-medium 9:16 photorealistic portrait of {char_app} in neat everyday home attire inside a clean bright living or kitchen corner, "
            f"holding the exact product from reference image 2 cleanly at chest height toward the camera. "
            f"Preserve 100% original design and label. Natural daylight, 50mm f/2.0."
        )
        raw_scenes = [
            (
                "Phần 1: Mở đầu giá ưu đãi & Gọi giỏ hàng",
                "Same speaker in bright home corner holding exact product naturally, radiant, bright, upbeat enthusiastic eye contact (no frowning) gesturing crisply toward bottom-left cart.",
                f'"Hôm nay mẫu {short_name} đang có ưu đãi chỉ {sale_phrase} thôi các bác ơi, cả nhà bấm vào giỏ hàng góc trái trên video để xem chi tiết thông số ngay nhé."',
                [[f"NGÀY CUỐI SĂN SALE {tier_label.upper()}", 7], ["BẤM GIỎ HÀNG GÓC TRÁI XEM NGAY", 7]],
            ),
            (
                "Phần 2: Góc nhìn chuyên gia — Công năng & Hiệu quả",
                "Same speaker brings exact product closer showing its build clearly while explaining practical function in plain calm tone.",
                f'"Xét về đồ dùng hằng ngày, {short_name} ghi điểm nhờ thiết kế gọn gàng, chất liệu chắc chắn và dễ thao tác, giúp xử lý việc nhà nhanh gọn nhẹ tay hơn hẳn."',
                [["THIẾT KẾ GỌN GÀNG CHẤT LIỆU ỔN", 7], ["THAO TÁC NHANH GỌN NHẸ TAY HƠN", 7]],
            ),
            (
                "Phần 3: So sánh giá & Thao tác thực tế",
                "Same speaker demonstrates holding and handling the product visibly in hand while contrasting everyday value naturally.",
                f'"Bình thường mua bên ngoài tốn tầm {outside_ref}, đợt ưu đãi này chỉ {sale_phrase} mà cầm trên tay hoàn thiện rất chắc chắn, thao tác sử dụng mượt mà vừa vặn."',
                [[f"NGOÀI {outside_ref[:22].upper()}", 6], [f"ƯU ĐÃI CHỈ {sale_phrase.upper()}", 6]],
            ),
            (
                "Phần 4: Lời khuyên & Chốt giá tốt hôm nay",
                "Same speaker maintains a radiant, upbeat, enthusiastic expression (no frowning, no audible laughter) and gestures crisply toward the bottom-left cart icon to close cleanly.",
                f'"Bác nào muốn sinh hoạt hằng ngày gọn gàng tiện lợi thì chọn ngay em {short_name} này, bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha."',
                [["BÁC NÀO MUỐN GỌN GÀNG TIỆN LỢI", 7], ["BẤM GIỎ TRÁI GIÁ TỐT THAM KHẢO NHA", 8]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. "
                    f"AUDIO & LIP-SYNC ({voice_desc}, vibrant, upbeat, enthusiastic high-energy plain everyday tone, radiant joyful warmth, NO audible laughter, immediate cut at end): {vo}"
                ),
                "subtitle_phrases": phrases,
            })

    elif tid in ("do_an_vat_pov_voice", "do_an_vat"):
        is_pov_voice = tid == "do_an_vat_pov_voice"
        anchor_prompt = (
            "First-person 25-degree POV tabletop 9:16 photorealistic shot inside a warm sunlit Hanoi snack café, "
            "the exact packaged food product from reference image 1 displayed neatly beside an authentic ceramic serving plate and iced tea glass. "
            "NO human face shown. Crisp natural window daylight, 35mm macro food photography, preserve 100% original packaging."
        )
        raw_scenes = [
            (
                "POV Hook & Khám phá bao bì",
                "First-person 25-degree POV tabletop shot (strictly NO human face). Feminine hand with clean natural nails touches the exact product pack and gently tilts it toward sunlight, slow smooth push-in.",
                f'[0.0-3.5s] "Nhìn phần {short_name} này là thấy hấp dẫn liền luôn nè!" [3.5-7.0s] "Bao bì đóng gói sạch sẽ gọn gàng, bày ra bàn là thơm nức mũi." [7.0-10.0s] "Hôm nay săn được deal cực hời nên phải quay ngay cho mọi người xem!"',
                [[f"{short_name.upper()[:28]}", 6], ["BAO BÌ SẠCH SẼ THƠM NỨC MŨI", 7], ["DEAL CỰC HỜI QUAY NGAY CHO BẠN", 8]],
            ),
            (
                "Macro hương vị & kết cấu",
                "Same tabletop and exact product (strictly NO human face). Close-up macro push-in as hand lifts the food item slightly into warm window light showing rich glossy texture (do NOT break open closed-filling pastries).",
                '[0.0-3.5s] "Mở ra là mùi thơm đặc trưng quyện vị đậm đà cực kỳ bắt miệng." [3.5-7.0s] "Từng miếng vừa vặn, nhâm nhi không hề bị ngán chút nào luôn." [7.0-10.0s] "Cầm gọn tay mang đi học hay đi làm đều tiện lắm nha!"',
                [["MÙI THƠM ĐẬM ĐÀ BẮT MIỆNG", 6], ["NHÂM NHI KHÔNG HỀ BỊ NGÁN", 6], ["MANG ĐI HỌC ĐI LÀM CỰC TIỆN", 7]],
            ),
            (
                "Bày bàn Hero & CTA giỏ trái",
                "Same tabletop spread (strictly NO human face). Smooth pull-back revealing full hero tabletop with iced tea and exact product pack; hand taps pack lightly then gestures softly bottom-left.",
                '[0.0-3.5s] "Chiều chiều làm ly trà nóng ngồi nhâm nhi món này là hết ý." [3.5-7.0s] "Rất hợp để sẵn ở văn phòng hoặc tụ tập bạn bè xem phim cuối tuần." [7.0-10.0s] "Mình gắn sẵn ở giỏ hàng góc trái, mọi người bấm vào xem ưu đãi nha!"',
                [["TRÀ NÓNG NHÂM NHI LÀ HẾT Ý", 7], ["HỢP VĂN PHÒNG XEM PHIM CUỐI TUẦN", 8], ["BẤM GIỎ HÀNG GÓC TRÁI XEM NHA", 7]],
            ),
            (
                "Thưởng thức chốt cuối",
                "Same tabletop spread (strictly NO human face). Slow panoramic macro glide across plated food and exact packaging under golden afternoon light.",
                '[0.0-5.0s] "Vị ngon tròn vị, đóng gói kỹ càng cho cả nhà cùng thưởng thức." [5.0-10.0s] "Nhanh tay bấm giỏ hàng góc trái kẻo hết ưu đãi hôm nay nhé!"',
                [["VỊ NGON TRÒN VỊ CHO CẢ NHÀ", 7], ["BẤM GIỎ HÀNG KẺO HẾT ƯU ĐÃI", 7]],
            ),
        ]
        for i, (stitle, vis, vo, phrases) in enumerate(raw_scenes[:n_scenes], 1):
            audio_part = (
                f"AUDIO ({voice_desc}, read once cleanly before {dur-0.4:.1f}s): {vo}"
                if is_pov_voice
                else "AUDIO: Crisp natural ASMR food & packaging ambient sound only, gentle café ambience, NO speech, NO voiceover."
            )
            scenes.append({
                "scene_number": i,
                "title": stitle,
                "duration_sec": dur,
                "use_product_ref": True,
                "video_prompt": f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s. {vis} CLEAN FRAME: Zero text, zero subtitles, zero watermarks. {audio_part}",
                "subtitle_phrases": phrases if is_pov_voice else [],
            })

    else:
        # Universal clean template (#004 Fashion, #005 Cooking, #006 Transformation, #008 Skincare, Custom)
        vp = template_meta.get("voice_profile") or {}
        tpl_voice = str(vp.get("voice_prompt_en") or voice_desc)
        tpl_anchor = str(template_meta.get("anchor_prompt_template") or "").strip()
        tpl_scene = str(template_meta.get("scene_prompt_template") or "").strip()
        if tpl_anchor:
            anchor_prompt = tpl_anchor.replace("{topic}", short_name).replace("{description}", prod_desc[:180])
        else:
            anchor_prompt = (
                f"Vertical 9:16 photorealistic editorial shot featuring {char_app if template_meta['needs_character'] else 'clean sunlit studio tabletop'} "
                f"showcasing the exact product/subject from reference image ({short_name}). High-craft cinematic lighting, 50mm f/2.0, zero text."
            )
        for i in range(1, n_scenes + 1):
            if tpl_scene:
                sc_prompt = (
                    tpl_scene.replace("{scene}", str(i))
                    .replace("{n_scenes}", str(n_scenes))
                    .replace("{topic}", short_name)
                    .replace("{description}", prod_desc[:180])
                    .replace("{voice}", tpl_voice)
                )
            else:
                sc_prompt = (
                    f"[PRODUCTION_CONTEXT] Vertical 9:16, {dur}s, cinematic smooth camera movement for scene {i}/{n_scenes} showcasing "
                    f"the exact product/subject from reference image ({short_name}). {prod_desc[:120]}. "
                    f"CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks. Natural ambient audio."
                )
            scenes.append({
                "scene_number": i,
                "title": f"Phân cảnh {i} — {short_name[:32]}",
                "duration_sec": dur,
                "use_product_ref": bool(template_meta.get("needs_product", True)),
                "video_prompt": sc_prompt,
                "subtitle_phrases": [[f"{short_name.upper()[:28]}", 6]] if template_meta["has_subtitles"] else [],
            })

    # Standard #20 Global Enforcement: If product has real dimensions in metadata,
    # auto-populate bottom-corner OCR badge `KT: ...` AND ensure intro script mentions dimensions!
    from .post_processor import auto_build_product_dimension_strip, extract_spoken_dimension_vietnamese

    auto_dim_badge = auto_build_product_dimension_strip(product)
    spoken_dim_vn = extract_spoken_dimension_vietnamese(product)
    if auto_dim_badge and spoken_dim_vn and scenes:
        all_vo = " ".join(str(s.get("voice_text") or "") for s in scenes).lower()
        if not any(k in all_vo for k in ("kích thước", "xen-ti-mét", "mi-li-mét", "đường kính", "chiều dài")):
            target_sc = scenes[1] if len(scenes) >= 2 else scenes[0]
            dim_sentence = f"Sản phẩm có {spoken_dim_vn}, cầm rất vừa tay và chuẩn thông số thật nhé."
            if target_sc.get("voice_text"):
                target_sc["voice_text"] = f"{str(target_sc['voice_text']).rstrip()} {dim_sentence}".strip()
            else:
                target_sc["voice_text"] = dim_sentence
            if target_sc.get("video_prompt") and dim_sentence not in str(target_sc["video_prompt"]):
                target_sc["video_prompt"] = f"{target_sc['video_prompt']} [DIMENSION_SPOKEN_LOCK: {dim_sentence}]"

    prod_dim_cfg: dict[str, Any] = (
        {"enabled": True, "text": auto_dim_badge, "alignment": 3, "font_size": 34}
        if auto_dim_badge
        else {"enabled": False, "text": ""}
    )

    eff_playback_speed = (
        float(template_meta.get("playback_speed") or 1.0)
        if (template_meta.get("has_explicit_playback_speed") or template_meta.get("slug") == "overlay_broll_3tang")
        else 1.22
    )
    eff_trim_silence = (
        bool(template_meta.get("trim_scene_silence", False))
        if template_meta.get("has_explicit_trim_silence")
        else True
    )
    eff_max_pause = (
        float(template_meta.get("max_internal_pause_sec") or 0.45)
        if template_meta.get("max_internal_pause_sec") is not None
        else 0.28
    )
    base_post = {
        "target_resolution": "1080x1920" if template_meta["aspect_ratio"] == "9:16" else "1920x1080",
        "fps": 30,
        "encoder": "auto",
        "audio_loudnorm": True,
        "subtitle": {
            "enabled": template_meta["has_subtitles"],
            "template_id": template_meta["default_subtitle_id"],
        },
        "product_slide_overlay": {
            "enabled": template_meta["overlay_layout"] != "none",
            "layout": template_meta["overlay_layout"],
            "box_size": 310 if template_meta["overlay_layout"] == "top_left_compact" else 390,
            "images": ((product or {}).get("images") or [])[:5],
        },
        "broll_overlay": dict(template_meta.get("broll_overlay") or {"enabled": False, "overlays": []}),
        "comment_card": comment_cfg,
        "health_disclaimer": disclaimer_cfg,
        "product_dimensions": prod_dim_cfg,
        "bgm": {"enabled": False, "file": "", "volume": 0.18},
        "playback_speed": eff_playback_speed,
        "trim_scene_silence": eff_trim_silence,
        "max_internal_pause_sec": eff_max_pause,
    }
    for k_pd, v_pd in (template_meta.get("post_production_defaults") or {}).items():
        if isinstance(v_pd, dict) and isinstance(base_post.get(k_pd), dict):
            base_post[k_pd] = {**base_post[k_pd], **v_pd}
        else:
            base_post[k_pd] = v_pd

    return {
        "template_id": template_meta["id"],
        "continuity_mode": template_meta["continuity_mode"],
        "aspect_ratio": template_meta["aspect_ratio"],
        "scene_duration_sec": dur,
        "preserve_prompt": bool(template_meta.get("preserve_prompt", False)),
        "anchor": {
            "auto_generate": True,
            "prompt": anchor_prompt,
        },
        "scenes": scenes,
        "post_production": base_post,
    }


REGISTRY = TemplateRegistry()
