import json
import pathlib
import shutil
import time
import urllib.parse
from typing import Any

from .agent_bridge import AGENT_BRIDGE
from . import analytics_spy as ANALYTICS_SPY
from . import fb_spy as FB_SPY
from . import fb_via_manager as FB_VIA
from . import inbox_groups as INBOX_GROUPS
from . import link_engine as LINK_ENGINE
from .broll_researcher import allocate_broll_for_variants, list_broll_vault_summary, research_product_broll
from .config import MCP_AUDIT_FILE, OUTPUT_DIR, detect_gpu_encoder, load_settings
from .muse_tunnel import MUSE_TUNNEL, sign_media_token
from .muse_worker import MUSE_POOL
from .orchestrator import ORCHESTRATOR
from .post_processor import apply_broll_overlay_to_video
from .product_crawler import crawl_product
from .reels_hub import REELS_HUB
from .store import STORE, parse_cookie_input
from .telegram_orchestrator import TELEGRAM_ORCHESTRATOR, analyze_incoming_routing
from .template_registry import REGISTRY
from .tiktok_api import (
    CHOCODE,
    KALO,
    crawl_to_both_warehouses,
    enrich_product_with_chocode,
    extract_no_watermark_url,
    extract_shop_anchors,
    get_chocode_status,
    get_kalodata_status,
    get_tiktok_api_summary,
    list_chocode_endpoints,
    push_to_web_vault,
    save_chocode_api_key,
    save_kalodata_token,
    scan_creator_top_videos_and_crawl,
)

MCP_PROTOCOL_VERSION = "2025-03-26"
SECRET_KEYS = {
    "cookies",
    "cookies_exp",
    "totp_secret",
    "graph_page_token",
    "fb_graph_read_token",
    "meta_ad_library_token",
    "api_key",
    "mcp_token",
    "password",
    "vbee_token",
    "muse2api_key",
    "kalodata_token",
    "chocode_api_key",
    "chocode_shopee_api_key",
    "shopee_app_secret",
    "cloudflare_tunnel_token",
}


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items() if k not in SECRET_KEYS}
    if isinstance(obj, list):
        return [_sanitize(x) for x in obj]
    return obj


def _audit(tool_name: str, ok: bool, elapsed_ms: int, note: str = "") -> None:
    entry = {
        "ts": int(time.time()),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tool": tool_name,
        "ok": ok,
        "elapsed_ms": elapsed_ms,
        "note": note[:200],
    }
    try:
        with MCP_AUDIT_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_mcp_audit(limit: int = 50) -> list[dict[str, Any]]:
    if not MCP_AUDIT_FILE.is_file():
        return []
    lines = MCP_AUDIT_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return list(reversed(out))


MCP_TOOLS: list[dict[str, Any]] = [
    {"name": "muse_get_health", "description": "Kiểm tra sức khỏe hệ thống, số tài khoản Muse sống, GPU encoder và luồng đang chạy.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_accounts_list", "description": "Liệt kê toàn bộ tài khoản Muse AI (đã ẩn cookie/bí mật), trạng thái hạn mức và proxy.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_accounts_keepalive", "description": "Chạy giữ phiên (/api/session + wake VM) cho tất cả hoặc một tài khoản Muse.", "inputSchema": {"type": "object", "properties": {"account_id": {"type": "string"}, "force": {"type": "boolean"}}}},
    {"name": "muse_accounts_import_or_login", "description": "Nạp cookie tài khoản Muse mới, đồng bộ tài khoản cũ (import_legacy=true) hoặc chạy auto-login theo email.", "inputSchema": {"type": "object", "properties": {"import_legacy": {"type": "boolean"}, "label": {"type": "string"}, "cookie_header": {"type": "string"}, "proxy": {"type": "string"}}}},
    {"name": "muse_product_crawl", "description": "Tự động crawl thông tin & ảnh sản phẩm TikTok Shop theo Product ID (12-25 chữ số) hoặc URL (hỗ trợ SPAI Auto, ChoCode TikTok App API, Catalog, PDP Meta, Chrome CDP).", "inputSchema": {"type": "object", "required": ["product_input"], "properties": {"product_input": {"type": "string"}, "method": {"type": "string", "enum": ["auto", "spaiauto", "chocode", "catalog", "meta", "browser"]}, "force_refresh": {"type": "boolean"}}}},
    {"name": "muse_product_get", "description": "Đọc thông tin sản phẩm & đường dẫn ảnh đã crawl theo Product ID.", "inputSchema": {"type": "object", "required": ["product_id"], "properties": {"product_id": {"type": "string"}}}},
    {"name": "muse_products_list", "description": "Liệt kê tất cả sản phẩm đã lưu trong kho.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_characters_list", "description": "Liệt kê kho nhân vật KOC có sẵn từ Skill-Video-Veo (nv1..nv9) và nhân vật tự tạo.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_character_save", "description": "Tạo mới hoặc cập nhật hồ sơ nhân vật KOC (tên, ngoại hình, giọng đọc, ảnh tham chiếu).", "inputSchema": {"type": "object", "required": ["name"], "properties": {"id": {"type": "string"}, "name": {"type": "string"}, "gender": {"type": "string"}, "region": {"type": "string"}, "tone": {"type": "string"}, "appearance_en": {"type": "string"}, "voice_prompt_en": {"type": "string"}, "ref_images": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "muse_character_generate_sheet", "description": "Dùng Muse AI tạo bảng nhân vật (Character Sheet) từ mô tả theo mẫu Character_Sheet_Templates.", "inputSchema": {"type": "object", "required": ["prompt"], "properties": {"character_id": {"type": "string"}, "template_id": {"type": "string"}, "prompt": {"type": "string"}, "ref_images": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "muse_compose_anchor", "description": "Ghép hoặc tạo ảnh gốc (Anchor Image 9:16) từ ảnh tham chiếu cục bộ hoặc URL ảnh trực tiếp (.jpg/.png/.webp), có thể không cần nhân vật/sản phẩm (phù hợp cả POV bàn tay). Trả về local path + public_preview_url để QC trực tiếp.", "inputSchema": {"type": "object", "required": ["prompt"], "properties": {"prompt": {"type": "string"}, "character_id": {"type": "string"}, "product_id": {"type": "string"}, "ref_images": {"type": "array", "items": {"type": "string"}, "description": "Danh sách đường dẫn cục bộ hoặc URL ảnh trực tiếp (.jpg/.png/.webp)."}, "aspect_ratio": {"type": "string"}}}},
    {"name": "muse_templates_list", "description": "Liệt kê các Video Template (#001..#008), Role Skills, Character Sheets, Thumbnails, Fashion Catalog, Workflows.", "inputSchema": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["video", "role_skills", "character_sheets", "subtitles", "thumbnails", "fashion", "workflows", "all"]}}}},
    {"name": "muse_template_get_detail", "description": "Đọc trọn vẹn ROLE_SKILL.md, KICH_BAN.md, RENDER.md và template_config.json của một Video Template.", "inputSchema": {"type": "object", "required": ["template_id"], "properties": {"template_id": {"type": "string"}}}},
    {
        "name": "muse_template_save",
        "description": "Thao tác 2 chiều: TẠO MỚI hoặc CẬP NHẬT trực tiếp một Video Template trên ổ cứng backend (template_config.json, ROLE_SKILL.md, KICH_BAN.md, RENDER.md, extra_files, voice_profile, post_production, preserve_prompt). Ngay sau khi lưu có thể dùng trực tiếp template_id này trong muse_job_create và hiển thị ngay trên UI Studio.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "template_id": {"type": "string", "description": "Slug hoặc mã template (VD: 'linh_kheo_tay_mam_qua_10s' hoặc '024_linh_kheo_tay_mam_qua_10s'). Để trống sẽ tự sinh từ name."},
                "code": {"type": "string", "description": "Mã số (VD: '024'). Để trống hệ thống tự cấp số kế tiếp."},
                "name": {"type": "string", "description": "Tên hiển thị của template (VD: 'Linh Khéo Tay — Mâm quả cận tay 10s')."},
                "channel_name": {"type": "string", "description": "Tên kênh Facebook/TikTok gắn với template."},
                "subtitle": {"type": "string"},
                "description": {"type": "string"},
                "category": {"type": "string"},
                "aspect_ratio": {"type": "string", "default": "9:16"},
                "scenes_per_video": {"type": "integer", "default": 1},
                "scene_duration_sec": {"type": "integer", "default": 10},
                "continuity_mode": {"type": "string", "enum": ["anchor_locked", "end_frame_chain"], "default": "end_frame_chain"},
                "needs_character": {"type": "boolean", "default": False},
                "needs_product": {"type": "boolean", "default": False},
                "preserve_prompt": {"type": "boolean", "default": True},
                "default_character_id": {"type": "string", "description": "Character ID mặc định (để rỗng nếu POV không mặt)."},
                "has_subtitles": {"type": "boolean", "default": False},
                "overlay_layout": {"type": "string", "default": "none"},
                "playback_speed": {"type": "number", "default": 1.0},
                "trim_scene_silence": {"type": "boolean", "default": False},
                "voice_profile": {"type": "object", "description": "Khóa giọng đồng bộ: {voice_id, character_id, voice_prompt_en, language, tone}."},
                "physics_rules": {"type": "array", "items": {"type": "string"}},
                "scene_breakdown": {"type": "array", "items": {"type": "object"}},
                "tags": {"type": "array", "items": {"type": "string"}},
                "highlights": {"type": "array", "items": {"type": "string"}},
                "anchor_prompt_template": {"type": "string"},
                "scene_prompt_template": {"type": "string"},
                "post_production": {"type": "object", "description": "Mặc định hậu kỳ FFmpeg (playback_speed, trim_scene_silence, subtitle, product_slide_overlay, fps, target_resolution)."},
                "role_skill_md": {"type": "string"},
                "kich_ban_md": {"type": "string"},
                "render_md": {"type": "string"},
                "extra_files": {"type": "object", "description": "Map tên file -> nội dung lưu thêm vào thư mục template (VD: {'TEMPLATE.md': '...', 'topic.example.json': {...}, 'build_payloads.py': '...'})."},
            },
        },
    },
    {
        "name": "muse_template_delete",
        "description": "Xóa một Video Template tùy chỉnh đã tạo trên backend.",
        "inputSchema": {
            "type": "object",
            "required": ["template_id"],
            "properties": {
                "template_id": {"type": "string"},
                "force": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "muse_workflow_save",
        "description": "Lưu một SOP / Workflow tái sử dụng (.md hoặc .json) vào kho saved_workflows của backend.",
        "inputSchema": {
            "type": "object",
            "required": ["workflow_id", "name", "content"],
            "properties": {
                "workflow_id": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "content": {},
            },
        },
    },
    {
        "name": "muse_media_inspect",
        "description": "QC trực tiếp ảnh Anchor hoặc Video Final/Scene ngay qua MCP (không lo VM bị chặn tải): trả về thông số ffprobe chính xác (duration, width, height, fps, has_audio, size_mb), link tải HTTPS có chữ ký mới nhất (hỗ trợ cả thư mục con nv0/anchors/scenes) VÀ tự cắt sẵn ảnh khung hình (keyframes JPEG) trả về trực tiếp để AI nhìn và QC bằng mắt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "ID job cần QC (tự lấy final_video_path hoặc anchor_path)."},
                "target": {"type": "string", "enum": ["final", "anchor", "scene_1", "scene_2", "scene_3"], "default": "final"},
                "path": {"type": "string", "description": "Đường dẫn file cục bộ hoặc tên file (VD: custom_nv0_v1.mp4)."},
                "extract_frames": {"type": "boolean", "default": True, "description": "Trả về ảnh keyframe JPEG trực tiếp qua MCP để AI nhìn QC."},
                "num_frames": {"type": "integer", "default": 5, "description": "Số lượng keyframe trích từ video (1..8)."},
            },
        },
    },
    {"name": "muse_job_create", "description": "Khởi tạo 1 job tạo video Muse AI đầy đủ (Anchor có sẵn hoặc tự tạo -> N phân cảnh 10s -> FFmpeg 1080p). Hỗ trợ cả video KOC sản phẩm lẫn video POV/thủ công không mặt nhân vật (để trống character_id, truyền anchor_path và continuity_mode='end_frame_chain' để nối mượt khung cuối cảnh trước sang khung đầu cảnh sau).", "inputSchema": {"type": "object", "required": ["template_id"], "properties": {"job_name": {"type": "string"}, "template_id": {"type": "string"}, "product_id": {"type": "string"}, "character_id": {"type": "string"}, "anchor_path": {"type": "string", "description": "Đường dẫn cục bộ hoặc URL ảnh Anchor đã QC dùng làm first frame (bỏ qua bước tạo lại Anchor)."}, "anchor": {"type": "object", "description": "Cấu hình Anchor tùy chọn: {image_path, auto_generate, prompt}."}, "preserve_prompt": {"type": "boolean", "description": "Bật true để giữ nguyên 100% prompt cảnh POV/tùy chỉnh (tự động bật khi không có character_id)."}, "continuity_mode": {"type": "string", "enum": ["anchor_locked", "end_frame_chain"], "description": "Dùng 'end_frame_chain' cho video thao tác liên tục 0-10s -> 10-20s -> 20-30s (lấy khung cuối cảnh trước làm khung đầu cảnh sau)."}, "scenes": {"type": "array", "items": {"type": "object"}}, "post_production": {"type": "object"}, "webhook_url": {"type": "string"}}}},
    {"name": "muse_job_batch_create", "description": "Chạy SLL (hàng loạt) nhiều video song song trên nhiều tài khoản Muse AI.", "inputSchema": {"type": "object", "required": ["items"], "properties": {"batch_id": {"type": "string"}, "defaults": {"type": "object"}, "items": {"type": "array", "items": {"type": "object"}}}}},
    {"name": "muse_job_status", "description": "Xem tiến độ, trạng thái từng phân cảnh 10s và đường dẫn video Final 1080p của job.", "inputSchema": {"type": "object", "required": ["job_id"], "properties": {"job_id": {"type": "string"}}}},
    {"name": "muse_job_retry_scene", "description": "Render lại chỉ 1 hoặc vài phân cảnh bị lỗi mà không phải chạy lại cả video.", "inputSchema": {"type": "object", "required": ["job_id", "scene_numbers"], "properties": {"job_id": {"type": "string"}, "scene_numbers": {"type": "array", "items": {"type": "integer"}}, "override_prompts": {"type": "object"}}}},
    {"name": "muse_job_remux", "description": "Fast Remux (2 giây): Đổi kiểu phụ đề SUB-001..016, đổi bố cục ảnh góc, thẻ bình luận hoặc BGM không tốn credit Muse.", "inputSchema": {"type": "object", "required": ["job_id"], "properties": {"job_id": {"type": "string"}, "post_production": {"type": "object"}, "updated_scenes": {"type": "array", "items": {"type": "object"}}}}},
    {"name": "muse_job_stop", "description": "Dừng khẩn cấp một job đang chạy.", "inputSchema": {"type": "object", "required": ["job_id"], "properties": {"job_id": {"type": "string"}}}},
    {"name": "muse_thumbnail_generate", "description": "Sinh ảnh Thumbnail viral từ mẫu Thumbnail_Templates bằng Muse AI.", "inputSchema": {"type": "object", "required": ["prompt"], "properties": {"prompt": {"type": "string"}, "product_id": {"type": "string"}, "character_id": {"type": "string"}, "aspect_ratio": {"type": "string"}}}},
    {"name": "muse_subtitles_list", "description": "Liệt kê toàn bộ 16 mẫu phụ đề ASS Karaoke (SUB-001..SUB-016) kèm cấu hình màu và hiệu ứng.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_broll_vault_list", "description": "Liệt kê kho B-Roll 3 tầng tái sử dụng cục bộ (data/broll_library: products, symptoms, ingredients).", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "muse_broll_research", "description": "Tìm & lọc B-Roll 3 tầng (Template 04) bằng ChoCode TikTok API (6-10 video, tải CDN 0 quota) + OpenCV YuNet lọc 0% mặt người khác & sạch Policy TikTok, tự chia timeline chống trùng cho 3-5 video.", "inputSchema": {"type": "object", "properties": {"product_id": {"type": "string"}, "product_name": {"type": "string"}, "symptom_queries": {"type": "array", "items": {"type": "string"}}, "ingredient_queries": {"type": "array", "items": {"type": "string"}}, "target_total_videos": {"type": "integer"}, "variant_count": {"type": "integer"}, "video_duration_sec": {"type": "number"}, "has_comment_card": {"type": "boolean"}, "beats_per_video": {"type": "integer"}, "force_refresh": {"type": "boolean"}}}},
    {"name": "muse_broll_apply", "description": "Ghép lớp phủ B-Roll 3 tầng bo góc viền trắng lên video MP4 có sẵn (Fast Remux không tốn credit Muse), tự đo vị trí cằm KOC bằng OpenCV để TUYỆT ĐỐI không che mặt nhân vật đang nói.", "inputSchema": {"type": "object", "required": ["base_video_path", "overlays"], "properties": {"base_video_path": {"type": "string"}, "output_mp4": {"type": "string"}, "character_id": {"type": "string"}, "overlays": {"type": "array", "items": {"type": "object"}}, "has_subtitles": {"type": "boolean"}, "has_comment_card": {"type": "boolean"}, "avoid_speaker_face": {"type": "boolean"}, "subtitle": {"type": "object"}}}},
    # --- Integrated TikTok & TikTok Shop Dual-Platform API (KaloData + ChoCode 145 Endpoints) ---
    {
        "name": "kalodata_ask",
        "description": "Phân tích thị trường TikTok Shop (sản phẩm thắng, shop, creator, video, livestream, tỷ lệ đơn/video, ads ROAS) qua KaloData KaloPilot AI và chờ báo cáo Markdown hoàn chỉnh. Tự động hỗ trợ giới hạn gói Trial (1 category, <=10 dòng).",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "description": "Câu hỏi phân tích thị trường/sản phẩm bằng tiếng Việt hoặc tiếng Anh."},
                "task_id": {"type": "string", "description": "task_id trước đó để hỏi nối tiếp multi-turn giữ nguyên ngữ cảnh."},
                "trial_mode": {"type": "boolean", "default": True, "description": "Bật mặc định để an toàn với gói Dùng thử (1 category_id, limit <= 10)."},
                "max_wait_seconds": {"type": "number", "default": 180, "description": "Thời gian chờ tối đa (giây)."},
            },
        },
    },
    {
        "name": "kalodata_submit",
        "description": "Gửi câu hỏi phân tích KaloData bất đồng bộ và nhận ngay task_id (không cần chờ). Dùng kèm kalodata_get_result.",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string"},
                "task_id": {"type": "string"},
                "trial_mode": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "kalodata_get_result",
        "description": "Kiểm tra hoặc chờ kết quả báo cáo KaloData theo task_id (bỏ trống để lấy task_id gần nhất).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "wait_until_done": {"type": "boolean", "default": True},
                "max_wait_seconds": {"type": "number", "default": 120},
            },
        },
    },
    {
        "name": "kalodata_token_status",
        "description": "Kiểm tra trạng thái KaloData Bearer Token hoặc cập nhật nóng mã 64 ký tự hex mới (đồng bộ settings + ~/.kalopilot/token).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "new_token": {"type": "string", "description": "Mã KaloData Bearer Token mới (64 ký tự hex)."},
            },
        },
    },
    {
        "name": "chocode_creator",
        "description": "Quét hồ sơ Creator TikTok, danh sách video gắn giỏ hàng mới nhất hoặc thống kê GMV Affiliate theo @username qua ChoCode TikTok App API.",
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {"type": "string"},
                "mode": {"type": "string", "enum": ["profile", "videos", "affiliate"], "default": "profile"},
                "limit": {"type": "number", "default": 20},
                "since": {"type": "number"},
            },
        },
    },
    {
        "name": "chocode_video",
        "description": "Tra cứu link không logo, chi tiết video + sản phẩm gắn giỏ, batch nhiều aweme_id, bình luận, hoặc tải thẳng file MP4 gốc không watermark về ổ cứng.",
        "inputSchema": {
            "type": "object",
            "required": ["aweme_id"],
            "properties": {
                "action": {"type": "string", "enum": ["play_url", "detail", "batch", "comments", "download"], "default": "play_url"},
                "aweme_id": {"type": "string", "description": "aweme_id hoặc URL video TikTok (hoặc danh sách cách nhau dấu phẩy khi action='batch')."},
                "save_mp4_to": {"type": "string", "description": "Đường dẫn lưu file .mp4 khi action='download' (bỏ trống sẽ lưu vào data/research_downloads/)."},
                "count": {"type": "number", "default": 20},
                "cursor": {"type": "number", "default": 0},
            },
        },
    },
    {
        "name": "chocode_shop_product",
        "description": "Truy xuất thời gian thực từ TikTok App: hoa hồng Affiliate, chi tiết PDP, phân loại SKU & giá, đánh giá khách mua (reviews), video KOL gắn giỏ, link chia sẻ theo product_id.",
        "inputSchema": {
            "type": "object",
            "required": ["product_id"],
            "properties": {
                "action": {"type": "string", "enum": ["affiliate_info", "detail", "skus", "reviews", "affiliate_videos", "share_link"], "default": "affiliate_info"},
                "product_id": {"type": "string"},
                "seller_id": {"type": "string"},
                "aweme_id": {"type": "string"},
                "keyword": {"type": "string"},
                "count": {"type": "number", "default": 20},
            },
        },
    },
    {
        "name": "chocode_search",
        "description": "Tìm kiếm thời gian thực trên TikTok: sản phẩm Shop, sản phẩm Affiliate, video gắn giỏ, KOL Affiliate, video chung, người dùng hoặc phòng Live.",
        "inputSchema": {
            "type": "object",
            "required": ["keyword"],
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["shop_products", "affiliate_products", "affiliate_videos", "affiliate_creators", "videos", "general", "users", "live"],
                    "default": "shop_products",
                },
                "keyword": {"type": "string"},
                "count": {"type": "number", "default": 20},
                "offset": {"type": "number", "default": 0},
            },
        },
    },
    {
        "name": "chocode_call_api",
        "description": "Gọi trực tiếp BẤT KỲ endpoint nào trong 145 endpoints ChoCode TikTok App API (/v1/tiktok/<method>), tự nhận diện GET/POST theo OpenAPI.",
        "inputSchema": {
            "type": "object",
            "required": ["endpoint"],
            "properties": {
                "endpoint": {"type": "string"},
                "method": {"type": "string", "enum": ["AUTO", "GET", "POST"], "default": "AUTO"},
                "params": {"type": "object"},
                "body": {"type": "object"},
            },
        },
    },
    {
        "name": "chocode_list_endpoints",
        "description": "Tra cứu offline toàn bộ 145 endpoints ChoCode & schema OpenAPI theo tag/từ khóa (tốn 0 quota).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag": {"type": "string"},
                "keyword": {"type": "string"},
                "endpoint": {"type": "string"},
            },
        },
    },
    {
        "name": "chocode_key_status",
        "description": "Kiểm tra trạng thái ChoCode X-API-Key, kết nối /health và quota còn lại, hoặc cập nhật nóng X-API-Key mới.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "new_api_key": {"type": "string", "description": "Khóa ChoCode X-API-Key mới (tk_live_...)."},
            },
        },
    },
    {
        "name": "tiktok_enrich_product",
        "description": "Quy trình hợp nhất 2 nền tảng: Đào sâu product_id qua ChoCode (Affiliate + SKU + Video KOL + tùy chọn PDP/Reviews/Tải MP4 không logo) và tùy chọn lưu thẳng vào kho sản phẩm Muse Studio sẵn sàng tạo video.",
        "inputSchema": {
            "type": "object",
            "required": ["product_id"],
            "properties": {
                "product_id": {"type": "string"},
                "seller_id": {"type": "string"},
                "keyword": {"type": "string"},
                "include_detail": {"type": "boolean", "default": False},
                "include_reviews": {"type": "boolean", "default": False},
                "video_count": {"type": "number", "default": 10},
                "download_videos": {"type": "boolean", "default": False},
                "max_downloads": {"type": "number", "default": 3},
                "save_to_warehouse": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tiktok_scan_creator_and_crawl",
        "description": "Quét top N video mới & nhiều view nhất của kênh @username trong N ngày qua, trích xuất link sản phẩm & Product ID gắn giỏ, tự động crawl về CẢ 2 KHO (kho Muse Studio local + kho Web tt.leviettung01.workers.dev) và trả danh sách Product ID sẵn sàng tạo video.",
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {"type": "string", "description": "TikTok @username, VD: daumegym31"},
                "limit": {"type": "number", "default": 20},
                "days": {"type": "number", "default": 7, "description": "Số ngày gần nhất (7 = tuần qua, 0 = không giới hạn)."},
                "sort_by": {"type": "string", "enum": ["views", "newest"], "default": "views"},
                "crawl_local": {"type": "boolean", "default": True},
                "sync_web": {"type": "boolean", "default": True},
                "capture_url": {"type": "string", "description": "Tùy chọn URL webhook kho Web (mặc định dùng URL đã cấu hình trong settings)."},
            },
        },
    },
    {
        "name": "tiktok_push_web_vault",
        "description": "Đẩy 1 hoặc nhiều Product ID / URL TikTok lên kho Web (VD: https://tt.leviettung01.workers.dev/c/...) và tùy chọn crawl đồng thời về kho local Muse Studio.",
        "inputSchema": {
            "type": "object",
            "required": ["items"],
            "properties": {
                "items": {"type": "array", "items": {"type": "string"}, "description": "Danh sách Product ID hoặc URL TikTok Shop."},
                "crawl_local": {"type": "boolean", "default": True},
                "capture_url": {"type": "string"},
            },
        },
    },
    {
        "name": "telegram_tasks_list",
        "description": "Xem trạng thái các Subagent chạy song song (Research Subagent & Render Subagent) và danh sách tác vụ Telegram gần nhất kèm mã RES-xxx / RND-xxx.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "number", "default": 20},
            },
        },
    },
    {
        "name": "telegram_dispatch_command",
        "description": "Phân tách nhiều lệnh trong 1 câu, nhận diện chính xác ngữ cảnh Telegram Reply (reply_to_message_id) và định tuyến song song sang Research Subagent hoặc Render Subagent.",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string", "description": "Nội dung câu lệnh tiếng Việt hoặc lệnh / (hỗ trợ nhiều tác vụ cùng lúc)."},
                "reply_to_message_id": {"type": "number", "description": "Telegram message_id đang được reply để tự động khớp đúng tác vụ & subagent."},
                "reply_text": {"type": "string", "description": "Tùy chọn nội dung tin nhắn được reply."},
                "send_tg": {"type": "boolean", "default": True, "description": "Gửi kết quả & video hoàn thiện về Telegram."},
                "run_async": {"type": "boolean", "default": True, "description": "Chạy nền song song không chặn."},
                "dry_run": {"type": "boolean", "default": False, "description": "Chỉ phân tích định tuyến subagent & reply context mà chưa thực thi."},
            },
        },
    },
    # --- Facebook Multi-Page & Browser Publishing Coordination (for Muse Brain + Chrome Extension) ---
    {
        "name": "muse_fb_pages_list",
        "description": "Liệt kê danh sách các Facebook Page đã đăng ký kèm Profile trình duyệt (Chrome/GPM/AdsPower), ngành hàng, chỉ tiêu bài/ngày (daily_quota), số bài đã đăng hôm nay và cờ needs_post_today để Muse chọn Page cần đăng tiếp theo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "only_needing_posts": {"type": "boolean", "default": False, "description": "Chỉ trả về các Page đang active chưa đủ chỉ tiêu đăng hôm nay."},
                "niche": {"type": "string", "description": "Lọc theo từ khóa ngành hàng (VD: suc khoe, gia dung)."},
            },
        },
    },
    {
        "name": "muse_fb_page_save",
        "description": "Thêm mới hoặc cập nhật thông tin 1 Facebook Page vào sổ quản lý đa Page (tên Page, URL Page, Meta Business Suite URL, tên Profile Chrome/GPM, ngành hàng, chỉ tiêu bài/ngày).",
        "inputSchema": {
            "type": "object",
            "required": ["page_name"],
            "properties": {
                "id": {"type": "string", "description": "Mã Page (để trống nếu tạo mới)."},
                "page_name": {"type": "string", "description": "Tên hiển thị của Facebook Page."},
                "fb_page_id": {"type": "string", "description": "ID trang/profile Facebook (VD NPE 615.../1000...), tách biệt với mbs_asset_id."},
                "mbs_asset_id": {"type": "string", "description": "asset_id / delegate_page_id dùng trong Meta Business Suite (business.facebook.com)."},
                "bm_id": {"type": "string", "description": "business_id của Business Manager (nếu Page nằm trong BM)."},
                "bm_name": {"type": "string", "description": "Tên Business Manager (tùy chọn)."},
                "page_url": {"type": "string", "description": "Link trang Facebook Page."},
                "meta_business_url": {"type": "string", "description": "Link Meta Business Suite (business.facebook.com/latest/home?asset_id=...) để Muse mở trực tiếp."},
                "profile_name": {"type": "string", "description": "Tên Profile Chrome / GPM / AdsPower chứa tài khoản quản trị Page này."},
                "profile_tool": {"type": "string", "default": "Chrome", "description": "Trình duyệt đang dùng (Chrome | GPM | AdsPower | Hidemyacc)."},
                "publish_mode": {"type": "string", "enum": ["mbs", "fb_direct"], "description": "Chế độ đăng: mbs (Meta Business Suite) hoặc fb_direct."},
                "mark_ai_generated": {"type": "boolean", "description": "Mặc định bật công tắc 'Thêm nhãn AI' khi đăng lên Page này."},
                "selected": {"type": "boolean", "description": "Đánh dấu Page đang hoạt động trong tab 'Page đã chọn'."},
                "schedule_slots": {"type": "array", "items": {"type": "string"}, "description": "Các mốc giờ HH:MM (VD: ['07:30','11:30','18:30'])."},
                "niche": {"type": "string", "description": "Ngành hàng / chủ đề nội dung của Page."},
                "daily_quota": {"type": "integer", "default": 3, "description": "Số bài/video mục tiêu mỗi ngày."},
                "default_template_id": {"type": "string", "description": "Template video mặc định của Page."},
                "default_comment": {"type": "string", "description": "Bình luận mặc định (hỗ trợ spintax)."},
                "status": {"type": "string", "enum": ["active", "paused"], "default": "active"},
                "notes": {"type": "string", "description": "Ghi chú thêm (khung giờ đăng, giọng điệu caption...)."},
            },
        },
    },
    {
        "name": "muse_publish_list_ready_videos",
        "description": "Liệt kê các video Final 1080p đã render xong trong data/final_videos sẵn sàng đăng lên Facebook (tự động lọc bỏ các video đã đăng lên page_id để CHỐNG ĐĂNG TRÙNG), kèm local_path, link tải có chữ ký HTTPS và gợi ý caption.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string", "description": "ID Page Facebook đích (nếu truyền sẽ tự lọc bỏ video đã đăng lên Page này)."},
                "product_id": {"type": "string", "description": "Lọc theo Product ID cụ thể."},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "muse_publish_log_record",
        "description": "Ghi nhận kết quả sau khi Muse điều khiển trình duyệt đăng hoặc lên lịch bài viết/Reels lên Facebook Page để cập nhật chỉ tiêu ngày và khóa chống đăng trùng.",
        "inputSchema": {
            "type": "object",
            "required": ["page_id"],
            "properties": {
                "page_id": {"type": "string", "description": "ID Page Facebook (từ muse_fb_pages_list)."},
                "job_id": {"type": "string", "description": "Mã job video nếu có."},
                "video_path": {"type": "string", "description": "Đường dẫn hoặc tên file video Final đã đăng."},
                "caption": {"type": "string", "description": "Nội dung caption đã đăng."},
                "post_url": {"type": "string", "description": "Link bài đăng Facebook sau khi xuất bản (nếu có)."},
                "platform": {"type": "string", "default": "facebook", "description": "facebook | facebook_reels | tiktok | youtube_shorts"},
                "status": {"type": "string", "enum": ["published", "scheduled", "failed"], "default": "published"},
                "notes": {"type": "string"},
            },
        },
    },
    {
        "name": "muse_reels_status",
        "description": "Xem trạng thái bộ máy Up Reels tự động 100% trình duyệt (Chrome Extension MV3 đang kết nối, scheduler bật/tắt, số lượng bài chờ/đang đăng/đã đăng/lỗi và lịch kế tiếp).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "muse_reels_schedule_batch",
        "description": "Lên lịch đăng hàng loạt video Reels lên 1 hoặc nhiều Fanpage Facebook (lưu lịch cục bộ — KHÔNG dùng Graph API và KHÔNG bấm nút Lên lịch của Facebook; đến đúng giờ Chrome Extension thật mới mở Page bấm Đăng trực tiếp + tự comment link Affiliate). Tự động nối đuôi sau slot trống cuối cùng của từng Page.",
        "inputSchema": {
            "type": "object",
            "required": ["videos", "page_ids"],
            "properties": {
                "videos": {
                    "type": "array",
                    "description": "Danh sách video: [{video_path, caption, comment_text, job_id, mark_ai_generated}]. Hỗ trợ spintax dạng {Link mua|Xem chi tiết}.",
                    "items": {"type": "object"},
                },
                "page_ids": {"type": "array", "items": {"type": "string"}, "description": "Danh sách ID Page (hoặc fb_page_id số)."},
                "mode": {"type": "string", "enum": ["distribute", "all_pages"], "default": "distribute", "description": "'distribute' = chia đều video cho các Page; 'all_pages' = gán toàn bộ video cho mỗi Page."},
                "dedupe_scope": {"type": "string", "enum": ["page", "profile", "none"], "default": "page", "description": "'page' = không trùng trên cùng Page; 'profile' = 1 video chỉ đăng 1 Page trên toàn VIA."},
                "start_after_ts": {"type": "integer", "description": "Unix timestamp tối thiểu bắt đầu xếp lịch (tùy chọn)."},
                "preview_only": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "muse_reels_queue_list",
        "description": "Xem danh sách hàng đợi Up Reels cục bộ (chờ đăng, đang đăng, đã đăng kèm Link Reel, hoặc lỗi) cùng bộ đếm tổng.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["all", "pending", "active", "published", "failed", "cancelled"], "default": "all"},
                "page_id": {"type": "string"},
                "profile_name": {"type": "string"},
                "limit": {"type": "integer", "default": 100},
            },
        },
    },
    {
        "name": "muse_reels_control",
        "description": "Điều khiển bộ máy Up Reels 100% trình duyệt: bật/tắt Scheduler, đẩy đăng ngay 1 mục (hỗ trợ dry_run=true để chạy thử tới trước nút Đăng), thử lại bài lỗi, xóa mục hàng đợi, hoặc ra lệnh Chrome Extension quét danh sách Fanpage.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["start_scheduler", "stop_scheduler", "dispatch_now", "retry", "delete", "scan_pages"]},
                "queue_id": {"type": "string"},
                "profile_name": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "muse_bridge_inbox",
        "description": "Đọc hộp thư đến (long-polling) dành cho Meta Muse AI từ Antigravity ('anti') và người dùng ('user') trong phòng chat 2 chiều Agent Bridge. Gọi với wait_seconds=20..30 để lắng nghe câu hỏi/yêu cầu kiểm tra mới; nếu có tin sẽ trả về ngay lập tức.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "wait_seconds": {"type": "number", "default": 20, "minimum": 0, "maximum": 30},
                "thread_id": {"type": "string", "default": "", "description": "Để trống hoặc 'all' để lấy mọi luồng."},
                "mark_read": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "name": "muse_bridge_ask_anti",
        "description": "Gửi câu hỏi, báo cáo lỗi DOM/selector, hoặc yêu cầu sửa code từ Meta Muse AI sang Antigravity ('anti'). Đặt wait_reply_seconds=20..30 nếu muốn chờ Antigravity trả lời ngay trong cùng lệnh gọi.",
        "inputSchema": {
            "type": "object",
            "required": ["body"],
            "properties": {
                "body": {"type": "string", "description": "Nội dung câu hỏi hoặc yêu cầu gửi Antigravity."},
                "subject": {"type": "string", "default": ""},
                "kind": {"type": "string", "enum": ["question", "request", "report", "note"], "default": "question"},
                "thread_id": {"type": "string", "default": "default"},
                "data": {"type": "object", "description": "Dữ liệu JSON đính kèm (VD: selector, số lượng page, log lỗi). Không gửi cookie/mật khẩu."},
                "wait_reply_seconds": {"type": "number", "default": 0, "minimum": 0, "maximum": 30},
            },
        },
    },
    {
        "name": "muse_bridge_reply",
        "description": "Trả lời trực tiếp một tin nhắn (theo message_id) từ Antigravity hoặc người dùng trong Agent Bridge. Tự động đánh dấu tin gốc là 'replied' và đánh thức phía đang chờ.",
        "inputSchema": {
            "type": "object",
            "required": ["message_id", "body"],
            "properties": {
                "message_id": {"type": "string", "description": "ID tin nhắn gốc (VD: msg_a1b2c3d4e5)."},
                "body": {"type": "string", "description": "Nội dung trả lời (chỉ chia sẻ dữ liệu kiểm tra đọc-only/DOM/count, không gửi cookie/mật khẩu)."},
                "data": {"type": "object"},
                "thread_id": {"type": "string", "default": "default"},
            },
        },
    },
    {
        "name": "muse_bridge_history",
        "description": "Xem lịch sử hội thoại 2 chiều gần đây giữa Antigravity, Meta Muse AI và người dùng trong Agent Bridge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string", "default": "default", "description": "Dùng 'all' để xem toàn bộ các luồng."},
                "limit": {"type": "integer", "default": 40, "minimum": 1, "maximum": 200},
            },
        },
    },
    {
        "name": "muse_fb_dry_run_publish",
        "description": "Chạy thử (dry_run=true — KHÔNG bấm Đăng công khai) 1 mục trong publish_queue hoặc tạo tạm 1 bài Reels/Feed rồi dừng ngay trước nút Đăng để chụp DOM snapshot (data/last_dry_run_dom.json).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "queue_id": {"type": "string", "description": "ID mục hàng đợi sẵn có (hoặc bỏ trống để chỉ định page_id + content_type)."},
                "page_id": {"type": "string"},
                "content_type": {"type": "string", "enum": ["reel", "feed_text", "feed_photo", "feed_album", "feed_video"], "default": "reel"},
                "media_paths": {"type": "array", "items": {"type": "string"}},
                "caption": {"type": "string"},
                "mark_ai_generated": {"type": "boolean", "default": True},
                "read_last_snapshot": {"type": "boolean", "default": False, "description": "Chỉ đọc data/last_dry_run_dom.json gần nhất mà không mở tab mới."},
            },
        },
    },
    {
        "name": "muse_selector_health",
        "description": "Kiểm tra CHỈ-ĐỌC các selector quan trọng trên cả MBS Reels composer và Feed composer (combobox 'Đăng lên <Page>', caption aria-label, nút thêm media, switch 'Đặt ngày và giờ'). Tự báo về Agent Bridge nếu lệch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "profile_name": {"type": "string"},
            },
        },
    },
    {
        "name": "muse_fb_scan_coverage",
        "description": "Xem báo cáo độ phủ quét Fanpage (tổng Page, số Page đã chọn, đã có fb_page_id/mbs_asset_id/bm_id, bật Nhãn AI, danh sách Page thiếu mbs_asset_id và debug lần quét cuối).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "muse_fb_page_report",
        "description": "Xem báo cáo hiệu suất hợp nhất (Views, Reach, Tương tác, Clicks, Đơn, Doanh thu, CTR, RPM, Top bài, cảnh báo tụt reach >50%) hoặc kích hoạt đồng bộ từ published_posts / Graph API chỉ-đọc.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["report", "sync", "telegram_report"], "default": "report"},
                "page_id": {"type": "string"},
                "days": {"type": "integer", "default": 30},
                "source": {"type": "string", "enum": ["auto", "extension", "graph"], "default": "auto"},
                "send_telegram": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "muse_fb_queue_plan",
        "description": "Gợi ý kế hoạch phân bổ video chưa lên lịch cho các Fanpage đang bật dựa trên chỉ tiêu daily_quota, hiệu suất doanh thu/view gần đây và kho winning_hooks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "default": 3},
                "max_per_page": {"type": "integer", "default": 5},
            },
        },
    },
    {
        "name": "muse_link_manage",
        "description": "Quản lý Link Engine Affiliate & Tracking (/r/{slug} gắn sub_id/UTM, kiểm tra link chết/hết hàng, import CSV đơn hàng, xem thống kê).",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "check_health", "import_csv", "stats", "delete"]},
                "target_url": {"type": "string"},
                "title": {"type": "string"},
                "page_id": {"type": "string"},
                "hook_id": {"type": "string"},
                "slug": {"type": "string"},
                "sub_id": {"type": "string"},
                "link_id": {"type": "string"},
                "csv_text": {"type": "string"},
            },
        },
    },
    {
        "name": "muse_spy_and_originality",
        "description": "Tìm quảng cáo đối thủ đang chạy lâu qua Meta Ad Library API (chính thức), kiểm tra độ khác biệt chống trùng nội dung (Anti-LOC n-gram + video dHash), và lưu/xem kho winning_hooks.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["ad_library", "check_originality", "save_hook", "list_hooks"]},
                "query": {"type": "string"},
                "country": {"type": "string", "default": "VN"},
                "min_active_days": {"type": "integer", "default": 14},
                "draft_text": {"type": "string"},
                "reference_text": {"type": "string"},
                "draft_video_path": {"type": "string"},
                "ref_video_path": {"type": "string"},
                "hook_text": {"type": "string"},
                "niche": {"type": "string"},
                "body_structure": {"type": "string"},
                "cta_text": {"type": "string"},
                "source_ref": {"type": "string"},
                "similarity_score": {"type": "number"},
            },
        },
    },
    {
        "name": "muse_inbox_and_groups",
        "description": "Quản lý Unified Inbox bán tự động (Comment/DM phân loại xin_link/hoi_gia/khieu_nai, soạn nháp — KHÔNG tự gửi hàng loạt) và sổ Facebook Group liên kết (chỉ admin/mod).",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["inbox_list", "inbox_sync", "inbox_draft", "groups_list", "group_save"]},
                "page_id": {"type": "string"},
                "intent": {"type": "string", "default": "all"},
                "status": {"type": "string", "default": "all"},
                "thread_id": {"type": "string"},
                "draft_reply": {"type": "string"},
                "tracking_link_id": {"type": "string"},
                "group_name": {"type": "string"},
                "group_url": {"type": "string"},
                "linked_page_id": {"type": "string"},
                "role": {"type": "string", "enum": ["admin", "mod", "member"], "default": "admin"},
            },
        },
    },
    {
        "name": "muse_via_and_proxies",
        "description": "Quản lý hồ sơ VIA Facebook (Chrome sạch độc lập không cần extension, GPM Login, AdsPower, hoặc Extension) và kho Proxy dân cư sạch riêng biệt (không trộn proxy Muse AI).",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["vias_list", "via_save", "via_open", "via_close", "proxies_list", "proxies_import", "proxies_check", "proxies_auto_assign"]},
                "via_id": {"type": "string"},
                "profile_name": {"type": "string"},
                "driver": {"type": "string", "enum": ["chrome_cdp", "extension", "gpm_api", "adspower_api"]},
                "role": {"type": "string", "enum": ["operator", "bm_holder", "spy"]},
                "proxy_id": {"type": "string"},
                "external_profile_id": {"type": "string"},
                "api_base": {"type": "string"},
                "auto_close_after_task": {"type": "boolean"},
                "bulk_text": {"type": "string"},
                "proxy_type": {"type": "string", "enum": ["residential", "mobile_4g", "isp"]},
                "label": {"type": "string"},
            },
        },
    },
    {
        "name": "muse_fb_spy_public",
        "description": "Đọc CHỈ-ĐỌC tối đa 30 Reels/bài viết công khai của 1 Fanpage đối thủ Facebook (qua profile phụ hoặc CDP/Extension), tự tính tỷ lệ Outlier (vượt trung bình Page) để đẩy sang Anti-LOC viết lại kịch bản gốc. KHÔNG cào Group kín hay dữ liệu cá nhân.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["scan", "list"]},
                "url": {"type": "string"},
                "mode": {"type": "string", "enum": ["reels", "posts"], "default": "reels"},
                "limit": {"type": "integer", "default": 20, "minimum": 5, "maximum": 30},
                "profile_name": {"type": "string"},
                "min_outlier": {"type": "number", "default": 0},
                "q": {"type": "string"},
            },
        },
    },
]


def _dispatch_tool(name: str, args: dict[str, Any]) -> Any:
    if name == "muse_get_health":
        accs = STORE.list_accounts(include_secrets=False)
        du = shutil.disk_usage(OUTPUT_DIR)
        return {
            "status": "ok",
            "accounts_total": len(accs),
            "accounts_live": sum(1 for a in accs if a["enabled"] and a["ok"] is not False and a["has_session"]),
            "characters_count": len(STORE.list_characters()),
            "products_count": len(STORE.list_products()),
            "templates": REGISTRY.summary_counts(),
            "tiktok_api": get_tiktok_api_summary(),
            "gpu_encoder": detect_gpu_encoder(),
            "disk_free_gb": round(du.free / (1024**3), 1),
            **ORCHESTRATOR.get_runtime_stats(),
        }
    if name == "muse_accounts_list":
        return {"accounts": STORE.list_accounts(include_secrets=False)}
    if name == "muse_accounts_keepalive":
        aid = args.get("account_id")
        return MUSE_POOL.keepalive_account(aid) if aid else MUSE_POOL.keepalive_all(force=bool(args.get("force", True)))
    if name == "muse_accounts_import_or_login":
        if args.get("import_legacy"):
            return STORE.import_legacy_accounts_and_proxies()
        ck, cexp = parse_cookie_input(cookie_header=args.get("cookie_header"))
        if not ck:
            raise ValueError("Cần truyền import_legacy=true hoặc cookie_header hợp lệ.")
        return STORE.upsert_account(label=args.get("label") or "Agent Account", cookies=ck, cookies_exp=cexp, proxy=args.get("proxy", ""))
    if name == "muse_product_crawl":
        return crawl_product(args["product_input"], method=args.get("method", "auto"), force_refresh=bool(args.get("force_refresh", False)))
    if name == "muse_product_get":
        p = STORE.get_product(str(args["product_id"]))
        if not p:
            raise ValueError(f"Chưa có sản phẩm ID {args['product_id']}. Hãy gọi muse_product_crawl trước.")
        return p
    if name == "muse_products_list":
        return {"products": STORE.list_products()}
    if name == "muse_characters_list":
        return {"characters": STORE.list_characters()}
    if name == "muse_character_save":
        return STORE.upsert_character(args)
    if name == "muse_character_generate_sheet":
        refs = list(args.get("ref_images") or [])
        if args.get("character_id"):
            ch = STORE.get_character(args["character_id"])
            if ch:
                refs = list(ch.get("ref_images") or []) + refs
        return MUSE_POOL.generate("image", args["prompt"], ref_images=refs[:3], aspect_ratio="16:9")
    if name == "muse_compose_anchor":
        refs = list(args.get("ref_images") or [])
        if args.get("character_id"):
            ch = STORE.get_character(args["character_id"])
            if ch and ch.get("ref_images"):
                refs.append(ch["ref_images"][0])
        if args.get("product_id"):
            pr = STORE.get_product(str(args["product_id"]))
            if pr and pr.get("images"):
                refs.extend(pr["images"][:2])
        res = MUSE_POOL.generate("image", args["prompt"], ref_images=refs[:3], aspect_ratio=args.get("aspect_ratio", "9:16"))
        pub_base = MUSE_TUNNEL.get_public_base()
        if pub_base and res.get("path"):
            fname = pathlib.Path(res["path"]).name
            exp_ts = int(time.time()) + 6 * 3600
            tok = sign_media_token(fname, exp_ts, load_settings()["mcp_token"])
            res["public_preview_url"] = f"{pub_base}/api/v1/public-media/{tok}/{urllib.parse.quote(fname)}"
        return res
    if name == "muse_templates_list":
        k = args.get("kind", "video")
        if k == "video":
            return {"video_templates": REGISTRY.list_video_templates()}
        if k == "role_skills":
            return {"role_skills": REGISTRY.list_role_skills()}
        if k == "character_sheets":
            return {"character_sheets": REGISTRY.list_character_sheets()}
        if k == "subtitles":
            return REGISTRY.list_subtitles()
        if k == "thumbnails":
            return REGISTRY.list_thumbnails()
        if k == "fashion":
            return REGISTRY.list_fashion_catalog(limit=30)
        if k == "workflows":
            return {"workflows": REGISTRY.list_saved_workflows()}
        return {"counts": REGISTRY.summary_counts(), "video_templates": REGISTRY.list_video_templates()}
    if name == "muse_template_get_detail":
        d = REGISTRY.get_video_template_detail(args["template_id"])
        if not d:
            raise ValueError(f"Không tìm thấy template {args['template_id']}")
        return d
    if name == "muse_template_save":
        return REGISTRY.create_or_update_video_template(args)
    if name == "muse_template_delete":
        return REGISTRY.delete_video_template(args["template_id"], force=bool(args.get("force", False)))
    if name == "muse_workflow_save":
        return REGISTRY.save_workflow(args["workflow_id"], args["name"], str(args.get("description") or ""), args.get("content", ""))
    if name == "muse_media_inspect":
        return _inspect_media_for_mcp(args)
    if name == "muse_job_create":
        return ORCHESTRATOR.submit_job(args, run_async=True)
    if name == "muse_job_batch_create":
        return ORCHESTRATOR.submit_batch(args, run_async=True)
    if name == "muse_job_status":
        j = STORE.get_job(args["job_id"])
        if not j:
            raise ValueError(f"Không tìm thấy job {args['job_id']}")
        pub_base = MUSE_TUNNEL.get_public_base()
        if pub_base:
            mcp_tok = load_settings()["mcp_token"]
            exp_ts = int(time.time()) + 6 * 3600
            for key_src, key_dst in (("anchor_path", "anchor_preview_url"), ("final_video_path", "final_video_url")):
                vp = str(j.get(key_src) or "").strip()
                if vp and pathlib.Path(vp).is_file():
                    fn = pathlib.Path(vp).name
                    mt = sign_media_token(fn, exp_ts, mcp_tok)
                    j[key_dst] = f"{pub_base}/api/v1/public-media/{mt}/{urllib.parse.quote(fn)}"
            for sc in (j.get("scenes") or []):
                svp = str(sc.get("video_path") or "").strip()
                if svp and pathlib.Path(svp).is_file():
                    sfn = pathlib.Path(svp).name
                    smt = sign_media_token(sfn, exp_ts, mcp_tok)
                    sc["public_url"] = f"{pub_base}/api/v1/public-media/{smt}/{urllib.parse.quote(sfn)}"
        return j
    if name == "muse_job_retry_scene":
        return ORCHESTRATOR.retry_scenes(args["job_id"], args["scene_numbers"], args.get("override_prompts"))
    if name == "muse_job_remux":
        return ORCHESTRATOR.remux_job(args["job_id"], args.get("post_production"), args.get("updated_scenes"))
    if name == "muse_job_stop":
        return ORCHESTRATOR.stop_job(args["job_id"])
    if name == "muse_thumbnail_generate":
        refs = []
        if args.get("character_id"):
            ch = STORE.get_character(args["character_id"])
            if ch and ch.get("ref_images"):
                refs.append(ch["ref_images"][0])
        if args.get("product_id"):
            pr = STORE.get_product(str(args["product_id"]))
            if pr and pr.get("images"):
                refs.append(pr["images"][0])
        return MUSE_POOL.generate("image", args["prompt"], ref_images=refs[:3], aspect_ratio=args.get("aspect_ratio", "9:16"))
    if name == "muse_subtitles_list":
        return REGISTRY.list_subtitles()
    if name == "muse_broll_vault_list":
        return list_broll_vault_summary()
    if name == "muse_broll_research":
        pid = str(args.get("product_id") or "").strip()
        pname = str(args.get("product_name") or "").strip()
        prod = STORE.get_product(pid) if pid else None
        if prod and not pname:
            pname = str(prod.get("title") or "")
        res = research_product_broll(
            product_id=pid,
            product_name=pname,
            symptom_queries=args.get("symptom_queries") or [],
            ingredient_queries=args.get("ingredient_queries") or [],
            product_images=list(args.get("product_images") or (prod or {}).get("images") or []),
            target_total_videos=int(args.get("target_total_videos") or 8),
            force_refresh=bool(args.get("force_refresh", False)),
        )
        res["variant_plans"] = allocate_broll_for_variants(
            segments=res.get("segments") or [],
            variant_count=int(args.get("variant_count") or 3),
            video_duration_sec=float(args.get("video_duration_sec") or 34.0),
            has_comment_card=bool(args.get("has_comment_card", False)),
            beats_per_video=int(args.get("beats_per_video") or 7),
            pdp_image_segments=res.get("pdp_image_segments") or [],
        )
        return res
    if name == "muse_broll_apply":
        base_v = str(args["base_video_path"])
        out_v = str(args.get("output_mp4") or "")
        if not out_v:
            import pathlib as _pl
            bp = _pl.Path(base_v)
            out_v = str(bp.with_name(f"{bp.stem}_overlay{bp.suffix}"))
        return apply_broll_overlay_to_video(
            base_video_path=base_v,
            output_mp4=out_v,
            overlays=args["overlays"],
            character_id=str(args.get("character_id") or ""),
            has_subtitles=bool(args.get("has_subtitles", True)),
            has_comment_card=bool(args.get("has_comment_card", False)),
            avoid_speaker_face=bool(args.get("avoid_speaker_face", True)),
            subtitle_cfg=args.get("subtitle"),
        )

    # --- Integrated KaloData Tools ---
    if name == "kalodata_token_status":
        new_tok = str(args.get("new_token") or "").strip()
        if new_tok:
            return save_kalodata_token(new_tok)
        return get_kalodata_status()
    if name == "kalodata_submit":
        trial_mode = bool(args.get("trial_mode", True))
        sub = KALO.submit_query(str(args["query"]), task_id=args.get("task_id"), trial_mode=trial_mode)
        STORE.save_research_item(
            {
                "platform": "kalodata",
                "action": "submit",
                "query": str(args["query"]),
                "task_id": sub["task_id"],
                "status": sub.get("status", "submitted"),
                "summary": "Đang chờ KaloPilot xử lý...",
                "payload": {"task_id": sub["task_id"], "status": sub.get("status")},
            }
        )
        return {
            "task_id": sub["task_id"],
            "status": sub["status"],
            "next_step": "Gọi kalodata_get_result với task_id này để nhận báo cáo Markdown.",
        }
    if name == "kalodata_get_result":
        wait_done = bool(args.get("wait_until_done", True))
        max_wait = max(5.0, float(args.get("max_wait_seconds") or 120))
        res = (
            KALO.wait_for_result(args.get("task_id"), initial_delay_sec=0.0, poll_interval_sec=10.0, max_wait_sec=max_wait)
            if wait_done
            else KALO.get_result(args.get("task_id"))
        )
        clean_res = {k: v for k, v in res.items() if k != "raw"}
        prev = STORE.get_research_by_task_id(res["task_id"])
        STORE.save_research_item(
            {
                "id": prev["id"] if prev else "",
                "platform": "kalodata",
                "action": "ask",
                "query": prev["query"] if prev else f"task_id={res['task_id']}",
                "task_id": res["task_id"],
                "status": res.get("status", "completed"),
                "summary": (res.get("markdown") or "")[:360],
                "payload": clean_res,
                "meta_info": f"credits={res.get('credits_consumed')}" if res.get("credits_consumed") is not None else "",
            }
        )
        return clean_res
    if name == "kalodata_ask":
        trial_mode = bool(args.get("trial_mode", True))
        max_wait = max(15.0, float(args.get("max_wait_seconds") or 180))
        res = KALO.ask(
            str(args["query"]),
            task_id=args.get("task_id"),
            trial_mode=trial_mode,
            auto_fallback_trial=True,
            max_wait_sec=max_wait,
        )
        clean_res = {k: v for k, v in res.items() if k != "raw"}
        STORE.save_research_item(
            {
                "platform": "kalodata",
                "action": "ask",
                "query": str(args["query"]),
                "task_id": res.get("task_id", ""),
                "status": res.get("status", "completed"),
                "summary": (res.get("markdown") or "")[:360],
                "payload": clean_res,
                "meta_info": f"credits={res.get('credits_consumed')}" if res.get("credits_consumed") is not None else "",
            }
        )
        return clean_res

    # --- Integrated ChoCode TikTok App API Tools (145 Endpoints) ---
    if name == "chocode_key_status":
        new_key = str(args.get("new_api_key") or "").strip()
        if new_key:
            return save_chocode_api_key(new_key)
        return get_chocode_status(check_health=True)
    if name == "chocode_list_endpoints":
        return list_chocode_endpoints(
            tag=args.get("tag"),
            keyword=args.get("keyword"),
            endpoint=args.get("endpoint"),
        )
    if name == "chocode_creator":
        mode = str(args.get("mode") or "profile")
        username = str(args["username"])
        if mode == "videos":
            data = CHOCODE.get_creator_videos(username, limit=int(args.get("limit") or 20), since=args.get("since"))
        elif mode == "affiliate":
            data = CHOCODE.get_creator_affiliate_profile(username)
        else:
            data = CHOCODE.get_creator_profile(username)
        return {"quota_remaining": CHOCODE.last_quota_remaining, "mode": mode, "username": username.lstrip("@"), "data": data}
    if name == "chocode_video":
        action = str(args.get("action") or "play_url")
        aid = str(args["aweme_id"])
        if action == "download":
            return CHOCODE.download_video_no_watermark(aid, output_path=args.get("save_mp4_to") or None)
        if action == "detail":
            data = CHOCODE.get_video_detail(aid)
            aw = data.get("aweme_detail") if isinstance(data.get("aweme_detail"), dict) else data
            return {
                "quota_remaining": CHOCODE.last_quota_remaining,
                "no_watermark_url": extract_no_watermark_url(data),
                "attached_products": extract_shop_anchors(aw),
                "data": data,
            }
        if action == "batch":
            data = CHOCODE.get_video_batch(aid)
            details = data.get("aweme_details") or []
            summary = [
                {
                    "aweme_id": aw.get("id") or aw.get("aweme_id"),
                    "desc": aw.get("desc"),
                    "create_time": aw.get("create_time"),
                    "stats": aw.get("statistics") or aw.get("stats"),
                    "no_watermark_url": extract_no_watermark_url(aw),
                    "attached_products": extract_shop_anchors(aw),
                }
                for aw in details
                if isinstance(aw, dict)
            ]
            return {"quota_remaining": CHOCODE.last_quota_remaining, "count": len(summary), "videos": summary}
        if action == "comments":
            data = CHOCODE.get_video_comments(aid, cursor=int(args.get("cursor") or 0), count=int(args.get("count") or 20))
            return {"quota_remaining": CHOCODE.last_quota_remaining, "data": data}
        data = CHOCODE.get_video_play_url(aid)
        return {"quota_remaining": CHOCODE.last_quota_remaining, "no_watermark_url": extract_no_watermark_url(data), "data": data}
    if name == "chocode_shop_product":
        action = str(args.get("action") or "affiliate_info")
        pid = str(args["product_id"])
        sid = args.get("seller_id")
        awid = args.get("aweme_id")
        cnt = int(args.get("count") or 20)
        if action == "detail":
            data = CHOCODE.get_product_detail(pid, seller_id=sid, aweme_id=awid)
        elif action == "skus":
            data = CHOCODE.get_product_skus(pid, seller_id=sid, aweme_id=awid)
        elif action == "reviews":
            data = CHOCODE.get_product_reviews(pid, seller_id=sid, size=cnt)
        elif action == "affiliate_videos":
            data = CHOCODE.get_product_affiliate_videos(pid, seller_id=sid, keyword=args.get("keyword"), count=cnt)
        elif action == "share_link":
            data = CHOCODE.get_affiliate_share_link(pid, seller_id=sid, aweme_id=awid)
        else:
            data = CHOCODE.get_product_affiliate_info(pid, seller_id=sid, aweme_id=awid)
        return {"quota_remaining": CHOCODE.last_quota_remaining, "product_id": pid, "action": action, "data": data}
    if name == "chocode_search":
        stype = str(args.get("type") or "shop_products")
        kw = str(args["keyword"])
        cnt = int(args.get("count") or 20)
        off = int(args.get("offset") or 0)
        if stype == "affiliate_products":
            data = CHOCODE.search_affiliate_products(kw, count=cnt)
        elif stype == "affiliate_videos":
            data = CHOCODE.search_affiliate_videos(kw, count=cnt)
        elif stype == "affiliate_creators":
            data = CHOCODE.search_affiliate_creators(kw, count=cnt)
        elif stype == "videos":
            data = CHOCODE.search_videos(kw, count=cnt, offset=off)
        elif stype == "general":
            data = CHOCODE.search_general(kw, count=cnt, offset=off)
        elif stype == "users":
            data = CHOCODE.search_users(kw, count=cnt, cursor=off)
        elif stype == "live":
            data = CHOCODE.search_live(kw, count=cnt, offset=off)
        else:
            data = CHOCODE.search_shop_products(kw, count=cnt)
        return {"quota_remaining": CHOCODE.last_quota_remaining, "type": stype, "keyword": kw, "data": data}
    if name == "chocode_call_api":
        data = CHOCODE.call(
            str(args["endpoint"]),
            method=str(args.get("method") or "AUTO"),
            params=args.get("params"),
            body=args.get("body"),
        )
        return {"quota_remaining": CHOCODE.last_quota_remaining, "endpoint": args["endpoint"], "data": data}
    if name == "tiktok_enrich_product":
        enriched = enrich_product_with_chocode(
            product_id=str(args["product_id"]),
            seller_id=args.get("seller_id"),
            keyword=args.get("keyword"),
            include_detail=bool(args.get("include_detail", False)),
            include_reviews=bool(args.get("include_reviews", False)),
            video_count=int(args.get("video_count") or 10),
            download_videos=bool(args.get("download_videos", False)),
            max_downloads=int(args.get("max_downloads") or 3),
        )
        if args.get("save_to_warehouse"):
            try:
                enriched["warehouse_product"] = crawl_product(str(args["product_id"]), method="auto")
            except Exception as exc:
                enriched["warehouse_error"] = str(exc)
        return enriched
    if name == "tiktok_scan_creator_and_crawl":
        days_arg = args.get("days", 7)
        days_val = int(days_arg) if (days_arg is not None and int(days_arg) > 0) else None
        return scan_creator_top_videos_and_crawl(
            username=str(args["username"]),
            limit=int(args.get("limit") or 20),
            days=days_val,
            sort_by=str(args.get("sort_by") or "views"),
            crawl_local=bool(args.get("crawl_local", True)),
            sync_web=bool(args.get("sync_web", True)),
            capture_url=args.get("capture_url") or None,
        )
    if name == "tiktok_push_web_vault":
        items = [str(x).strip() for x in (args.get("items") or []) if str(x).strip()]
        crawl_local = bool(args.get("crawl_local", True))
        cap_url = args.get("capture_url") or None
        if crawl_local:
            results = [crawl_to_both_warehouses(it, capture_url=cap_url, crawl_local=True, sync_web=True) for it in items]
        else:
            results = [{"input": it, **push_to_web_vault(it, capture_url=cap_url)} for it in items]
        return {"ok": True, "count": len(results), "results": results}
    if name == "telegram_tasks_list":
        return TELEGRAM_ORCHESTRATOR.get_dashboard(limit=int(args.get("limit") or 20))
    if name == "telegram_dispatch_command":
        reply_to = None
        if args.get("reply_to_message_id") or args.get("reply_text"):
            reply_to = {
                "message_id": int(args.get("reply_to_message_id") or 0),
                "text": str(args.get("reply_text") or ""),
            }
        if args.get("dry_run"):
            return {"ok": True, "routing": analyze_incoming_routing(str(args["text"]), reply_to)}
        return TELEGRAM_ORCHESTRATOR.submit_incoming_message(
            {"text": str(args["text"]), "reply_to": reply_to},
            send_tg=bool(args.get("send_tg", True)),
            run_async=bool(args.get("run_async", True)),
        )
    if name == "muse_fb_pages_list":
        pages = STORE.list_fb_pages()
        if args.get("only_needing_posts"):
            pages = [p for p in pages if p.get("needs_post_today")]
        niche_q = str(args.get("niche") or "").strip().lower()
        if niche_q:
            pages = [p for p in pages if niche_q in str(p.get("niche") or "").lower() or niche_q in str(p.get("page_name") or "").lower()]
        return {"count": len(pages), "pages": pages}
    if name == "muse_fb_page_save":
        return {"ok": True, "page": STORE.upsert_fb_page(args)}
    if name == "muse_publish_list_ready_videos":
        import pathlib as _pl

        page_id = str(args.get("page_id") or "").strip()
        pid_filter = str(args.get("product_id") or "").strip()
        limit = max(1, min(100, int(args.get("limit") or 20)))
        posted_keys = STORE.get_posted_video_keys_for_page(page_id) if page_id else set()
        st = load_settings()
        pub_base = MUSE_TUNNEL.get_public_base()
        exp_ts = int(time.time()) + 3600 * 6
        ready: list[dict[str, Any]] = []
        seen_files: set[str] = set()
        # 1. Completed jobs from DB first (rich metadata)
        for j in STORE.list_jobs(status="completed", limit=300):
            vp = str(j.get("final_video_path") or "").strip()
            if not vp or not _pl.Path(vp).is_file():
                continue
            fn = _pl.Path(vp).name
            if fn in seen_files:
                continue
            if pid_filter and str(j.get("product_id") or "") != pid_filter:
                continue
            if page_id and (j["id"] in posted_keys or fn in posted_keys or vp in posted_keys):
                continue
            seen_files.add(fn)
            prod = STORE.get_product(j["product_id"]) if j.get("product_id") else None
            dl_url = ""
            if pub_base:
                mtok = sign_media_token(fn, exp_ts, st["mcp_token"])
                dl_url = f"{pub_base}/api/v1/public-media/{mtok}/{fn}"
            ready.append(
                {
                    "job_id": j["id"],
                    "job_name": j.get("job_name", ""),
                    "product_id": j.get("product_id", ""),
                    "product_title": (prod or {}).get("title", ""),
                    "character_id": j.get("character_id", ""),
                    "filename": fn,
                    "local_path": vp,
                    "size_mb": round(_pl.Path(vp).stat().st_size / (1024 * 1024), 2),
                    "download_url": dl_url,
                    "updated_at": j.get("updated_at", 0),
                }
            )
            if len(ready) >= limit:
                break
        # 2. Also include any MP4s in OUTPUT_DIR and nested subfolders (e.g. final_videos/nv0/)
        if len(ready) < limit and OUTPUT_DIR.is_dir():
            for fp in sorted(OUTPUT_DIR.rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
                if fp.name.endswith(".rendering.mp4") or fp.name in seen_files:
                    continue
                if pid_filter and pid_filter not in fp.name:
                    continue
                if page_id and (fp.name in posted_keys or str(fp) in posted_keys):
                    continue
                seen_files.add(fp.name)
                dl_url = ""
                if pub_base:
                    mtok = sign_media_token(fp.name, exp_ts, st["mcp_token"])
                    dl_url = f"{pub_base}/api/v1/public-media/{mtok}/{fp.name}"
                ready.append(
                    {
                        "job_id": "",
                        "job_name": fp.stem,
                        "product_id": fp.stem.split("_")[0] if "_" in fp.stem else "",
                        "product_title": "",
                        "character_id": "",
                        "filename": fp.name,
                        "local_path": str(fp),
                        "size_mb": round(fp.stat().st_size / (1024 * 1024), 2),
                        "download_url": dl_url,
                        "updated_at": int(fp.stat().st_mtime),
                    }
                )
                if len(ready) >= limit:
                    break
        return {"count": len(ready), "page_id": page_id, "videos": ready}
    if name == "muse_publish_log_record":
        return {"ok": True, "log": STORE.record_publish_log(args)}
    if name == "muse_reels_status":
        return REELS_HUB.status()
    if name == "muse_reels_schedule_batch":
        st = load_settings()
        return STORE.preview_or_enqueue_reels_batch(
            videos=args.get("videos") or [],
            page_ids=args.get("page_ids") or [],
            mode=str(args.get("mode") or "distribute"),
            start_after_ts=args.get("start_after_ts"),
            dedupe_scope=str(args.get("dedupe_scope") or st.get("reels_dedupe_scope") or "page"),
            jitter_sec=int(st.get("reels_jitter_max_sec") or 60),
            commit=not bool(args.get("preview_only", False)),
        )
    if name == "muse_reels_queue_list":
        return {
            "items": STORE.list_publish_queue(
                status=str(args.get("status") or "all"),
                page_id=args.get("page_id") or None,
                profile_name=args.get("profile_name") or None,
                limit=int(args.get("limit") or 100),
            ),
            "summary": STORE.get_publish_queue_summary(),
        }
    if name == "muse_reels_control":
        act = str(args.get("action") or "").strip()
        if act == "start_scheduler":
            return REELS_HUB.set_scheduler(enabled=True)
        if act == "stop_scheduler":
            return REELS_HUB.set_scheduler(enabled=False)
        if act == "dispatch_now":
            return REELS_HUB.dispatch_now(str(args["queue_id"]), dry_run=bool(args.get("dry_run", False)), profile_override=str(args.get("profile_name") or ""))
        if act == "retry":
            upd = STORE.update_queue_item(str(args["queue_id"]), {"status": "pending", "attempts": 0, "error": "", "scheduled_at": int(time.time()) + 5, "stage_msg": "Đã xếp hàng thử lại"})
            return {"ok": bool(upd), "item": upd}
        if act == "delete":
            return {"ok": STORE.delete_queue_item(str(args["queue_id"]))}
        if act == "scan_pages":
            return REELS_HUB.request_scan_pages(str(args.get("profile_name") or ""))
        raise ValueError(f"Hành động không hỗ trợ: {act}")

    if name == "muse_bridge_inbox":
        tid = str(args.get("thread_id") or "").strip()
        if tid == "all":
            tid = ""
        msgs = AGENT_BRIDGE.poll_inbox(
            recipient="muse",
            wait_seconds=float(args.get("wait_seconds") if "wait_seconds" in args else 20.0),
            thread_id=tid,
            limit=int(args.get("limit") or 20),
            mark_read=bool(args.get("mark_read", False)),
        )
        return {"unread_count": len(msgs), "messages": msgs, "summary": AGENT_BRIDGE.summary()}

    if name == "muse_bridge_ask_anti":
        msg = AGENT_BRIDGE.send(
            sender="muse",
            recipient="anti",
            body=str(args.get("body") or ""),
            subject=str(args.get("subject") or ""),
            kind=str(args.get("kind") or "question"),
            thread_id=str(args.get("thread_id") or "default"),
            data=args.get("data"),
        )
        wait_s = float(args.get("wait_reply_seconds") or 0.0)
        reply = AGENT_BRIDGE.wait_for_reply(msg["id"], wait_s) if wait_s > 0 else None
        return {"ok": True, "message": msg, "reply": reply, "summary": AGENT_BRIDGE.summary()}

    if name == "muse_bridge_reply":
        mid = str(args.get("message_id") or "").strip()
        if not mid:
            raise ValueError("Thiếu message_id cần trả lời.")
        msg = AGENT_BRIDGE.send(
            sender="muse",
            recipient="anti",
            body=str(args.get("body") or ""),
            kind="reply",
            reply_to=mid,
            thread_id=str(args.get("thread_id") or "default"),
            data=args.get("data"),
        )
        return {"ok": True, "message": msg, "summary": AGENT_BRIDGE.summary()}

    if name == "muse_bridge_history":
        tid = str(args.get("thread_id") or "default").strip()
        msgs = AGENT_BRIDGE.get_history(thread_id=tid, limit=int(args.get("limit") or 40))
        return {"thread_id": tid, "count": len(msgs), "messages": msgs, "summary": AGENT_BRIDGE.summary()}

    if name == "muse_fb_dry_run_publish":
        if args.get("read_last_snapshot"):
            from .config import DATA_DIR
            fp = DATA_DIR / "last_dry_run_dom.json"
            return {"ok": fp.is_file(), "data": json.loads(fp.read_text(encoding="utf-8")) if fp.is_file() else None}
        qid = str(args.get("queue_id") or "").strip()
        if not qid:
            enq = STORE.preview_or_enqueue_reels_batch(
                videos=[{
                    "content_type": str(args.get("content_type") or "reel"),
                    "media_paths": args.get("media_paths") or [],
                    "caption": str(args.get("caption") or "[DRY-RUN] Kiểm tra selector"),
                    "mark_ai_generated": bool(args.get("mark_ai_generated", True)),
                }],
                page_ids=[str(args.get("page_id") or "")],
                dedupe_scope="none",
                commit=True,
            )
            qid = enq["items"][0]["id"]
        return REELS_HUB.dispatch_now(qid, dry_run=True)

    if name == "muse_selector_health":
        return REELS_HUB.request_selector_health(str(args.get("page_id") or ""), str(args.get("profile_name") or ""))

    if name == "muse_fb_scan_coverage":
        return REELS_HUB.get_scan_coverage_report()

    if name == "muse_fb_page_report":
        act = str(args.get("action") or "report")
        if act == "telegram_report":
            return INBOX_GROUPS.send_telegram_daily_report(int(args.get("days") or 7), bool(args.get("send_telegram", False)))
        if act == "sync":
            pid = str(args.get("page_id") or "")
            src = str(args.get("source") or "auto")
            if src == "graph":
                return ANALYTICS_SPY.sync_page_metrics_graph_readonly(pid, 25)
            return REELS_HUB.request_sync_metrics(pid, 25)
        return ANALYTICS_SPY.get_page_report(str(args.get("page_id") or ""), int(args.get("days") or 30))

    if name == "muse_fb_queue_plan":
        return ANALYTICS_SPY.suggest_queue_plan(int(args.get("days") or 3), int(args.get("max_per_page") or 5))

    if name == "muse_link_manage":
        act = str(args.get("action") or "")
        if act == "create":
            return {"ok": True, "link": LINK_ENGINE.create_link(
                target_url=str(args.get("target_url") or ""), title=str(args.get("title") or ""),
                page_id=str(args.get("page_id") or ""), hook_id=str(args.get("hook_id") or ""),
                slug=str(args.get("slug") or ""), sub_id=str(args.get("sub_id") or ""),
            )}
        if act == "list":
            return {"links": LINK_ENGINE.list_links(page_id=str(args.get("page_id") or "")), "summary": LINK_ENGINE.get_links_summary()}
        if act == "check_health":
            return LINK_ENGINE.check_link_health(str(args.get("link_id") or ""))
        if act == "import_csv":
            return LINK_ENGINE.import_conversions_csv(str(args.get("csv_text") or ""))
        if act == "stats":
            return LINK_ENGINE.get_links_summary()
        if act == "delete":
            return {"ok": LINK_ENGINE.delete_link(str(args.get("link_id") or ""))}
        raise ValueError(f"Hành động không hỗ trợ: {act}")

    if name == "muse_spy_and_originality":
        act = str(args.get("action") or "")
        if act == "ad_library":
            return ANALYTICS_SPY.search_meta_ad_library(str(args.get("query") or ""), str(args.get("country") or "VN"), int(args.get("min_active_days") or 14))
        if act == "check_originality":
            return ANALYTICS_SPY.check_originality(str(args.get("draft_text") or ""), str(args.get("reference_text") or ""), str(args.get("draft_video_path") or ""), str(args.get("ref_video_path") or ""))
        if act == "save_hook":
            return {"ok": True, "hook": ANALYTICS_SPY.save_hook(args)}
        if act == "list_hooks":
            return {"hooks": ANALYTICS_SPY.list_hooks(str(args.get("niche") or ""))}
        raise ValueError(f"Hành động không hỗ trợ: {act}")

    if name == "muse_inbox_and_groups":
        act = str(args.get("action") or "")
        if act == "inbox_list":
            return INBOX_GROUPS.list_inbox(page_id=str(args.get("page_id") or ""), intent=str(args.get("intent") or "all"), status=str(args.get("status") or "all"))
        if act == "inbox_sync":
            return REELS_HUB.request_sync_inbox(str(args.get("page_id") or ""), 25)
        if act == "inbox_draft":
            return {"ok": True, "thread": INBOX_GROUPS.update_inbox_thread(str(args.get("thread_id") or ""), draft_reply=str(args.get("draft_reply") or ""), tracking_link_id=args.get("tracking_link_id"))}
        if act == "groups_list":
            return {"groups": INBOX_GROUPS.list_fb_groups()}
        if act == "group_save":
            return {"ok": True, "group": INBOX_GROUPS.save_fb_group(args)}
        raise ValueError(f"Hành động không hỗ trợ: {act}")

    if name == "muse_via_and_proxies":
        act = str(args.get("action") or "")
        if act == "vias_list":
            return {"vias": FB_VIA.FB_VIA_MANAGER.list_profiles()}
        if act == "via_save":
            return {"ok": True, "via": FB_VIA.FB_VIA_MANAGER.save_profile(args)}
        if act == "via_open":
            return FB_VIA.FB_VIA_MANAGER.open_profile(str(args.get("via_id") or args.get("profile_name") or ""))
        if act == "via_close":
            return FB_VIA.FB_VIA_MANAGER.close_profile(str(args.get("via_id") or args.get("profile_name") or ""))
        if act == "proxies_list":
            return {"proxies": FB_VIA.list_fb_proxies()}
        if act == "proxies_import":
            return FB_VIA.import_fb_proxies_bulk(str(args.get("bulk_text") or ""), str(args.get("proxy_type") or "residential"), str(args.get("label") or ""))
        if act == "proxies_check":
            return FB_VIA.check_fb_proxies(str(args.get("proxy_id") or ""))
        if act == "proxies_auto_assign":
            return FB_VIA.auto_assign_fb_proxies_1_to_1()
        raise ValueError(f"Hành động không hỗ trợ: {act}")

    if name == "muse_fb_spy_public":
        act = str(args.get("action") or "")
        if act == "scan":
            return REELS_HUB.request_spy_fb_page(str(args.get("url") or ""), str(args.get("mode") or "reels"), int(args.get("limit") or 20), str(args.get("profile_name") or ""))
        if act == "list":
            return {"posts": FB_SPY.list_spy_posts(q=str(args.get("q") or ""), min_outlier=float(args.get("min_outlier") or 0.0))}
        raise ValueError(f"Hành động không hỗ trợ: {act}")

    raise ValueError(f"Công cụ MCP không tồn tại: {name}")


def _inspect_media_for_mcp(args: dict[str, Any]) -> dict[str, Any]:
    """Inspect a video or image for remote AI QC: returns ffprobe stats, fresh signed URL, and compact JPEG keyframes."""
    import base64
    import subprocess
    import tempfile
    from .config import MEDIA_DIR, PROJECTS_DIR, find_ffmpeg
    from .post_processor import probe_video

    target_path: pathlib.Path | None = None
    raw_p = str(args.get("path") or "").strip()
    jid = str(args.get("job_id") or "").strip()
    target_kind = str(args.get("target") or "final").strip().lower()

    if raw_p:
        p = pathlib.Path(raw_p)
        if p.is_file():
            target_path = p.resolve()
        else:
            safe_n = p.name
            for bd in (OUTPUT_DIR, MEDIA_DIR, PROJECTS_DIR):
                if bd.is_dir():
                    found = list(bd.rglob(safe_n))
                    if found:
                        found.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                        target_path = found[0].resolve()
                        break
    elif jid:
        j = STORE.get_job(jid)
        if not j:
            raise ValueError(f"Không tìm thấy job {jid}")
        if target_kind == "anchor":
            cand = str(j.get("anchor_path") or "")
        elif target_kind.startswith("scene_"):
            sidx = max(1, int(target_kind.split("_", 1)[1]))
            scs = j.get("scenes") or []
            cand = str((scs[sidx - 1] if sidx <= len(scs) else {}).get("video_path") or "")
        else:
            cand = str(j.get("final_video_path") or "")
        if cand and pathlib.Path(cand).is_file():
            target_path = pathlib.Path(cand).resolve()

    if not target_path or not target_path.is_file():
        raise ValueError("Không tìm thấy tệp media cần kiểm tra (kiểm tra lại job_id/path).")

    fn = target_path.name
    st = load_settings()
    pub_base = MUSE_TUNNEL.get_public_base()
    pub_url = ""
    if pub_base:
        exp_ts = int(time.time()) + 6 * 3600
        tok = sign_media_token(fn, exp_ts, st["mcp_token"])
        pub_url = f"{pub_base}/api/v1/public-media/{tok}/{urllib.parse.quote(fn)}"

    ext = target_path.suffix.lower()
    is_video = ext in (".mp4", ".mov", ".mkv", ".webm")
    meta: dict[str, Any] = {
        "ok": True,
        "filename": fn,
        "local_path": str(target_path),
        "size_bytes": target_path.stat().st_size,
        "size_mb": round(target_path.stat().st_size / (1024 * 1024), 2),
        "public_url": pub_url,
        "media_type": "video" if is_video else "image",
    }

    extract = bool(args.get("extract_frames", True))
    mcp_images: list[dict[str, str]] = []
    frame_timestamps: list[float] = []

    if is_video:
        pr = probe_video(str(target_path))
        meta.update({
            "duration_sec": round(float(pr.get("duration") or 0), 3),
            "width": int(pr.get("width") or 0),
            "height": int(pr.get("height") or 0),
            "fps": round(float(pr.get("fps") or 0), 2),
            "has_audio": bool(pr.get("has_audio", False)),
        })
        if extract and meta["duration_sec"] > 0.2:
            n_frames = max(1, min(8, int(args.get("num_frames") or 5)))
            dur = meta["duration_sec"]
            ff = find_ffmpeg()
            if ff:
                with tempfile.TemporaryDirectory() as td:
                    for i in range(n_frames):
                        t_sec = min(max(0.15, (i + 0.5) * dur / n_frames), max(0.15, dur - 0.15))
                        out_jpg = pathlib.Path(td) / f"f{i}.jpg"
                        subprocess.run(
                            [ff, "-y", "-ss", f"{t_sec:.2f}", "-i", str(target_path), "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "6", str(out_jpg)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=12,
                        )
                        if out_jpg.is_file() and out_jpg.stat().st_size > 500:
                            frame_timestamps.append(round(t_sec, 2))
                            mcp_images.append({
                                "mimeType": "image/jpeg",
                                "data": base64.b64encode(out_jpg.read_bytes()).decode("ascii"),
                            })
    elif extract:
        ff = find_ffmpeg()
        if ff:
            with tempfile.TemporaryDirectory() as td:
                out_jpg = pathlib.Path(td) / "img.jpg"
                subprocess.run(
                    [ff, "-y", "-i", str(target_path), "-vf", "scale='min(540,iw)':-2", "-q:v", "5", str(out_jpg)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=12,
                )
                if out_jpg.is_file() and out_jpg.stat().st_size > 500:
                    mcp_images.append({
                        "mimeType": "image/jpeg",
                        "data": base64.b64encode(out_jpg.read_bytes()).decode("ascii"),
                    })

    if frame_timestamps:
        meta["extracted_frame_timestamps_sec"] = frame_timestamps
    if mcp_images:
        meta["extracted_frames_count"] = len(mcp_images)
        meta["_mcp_images"] = mcp_images
    return meta


def handle_mcp_rpc(body: Any) -> Any:
    # Support JSON-RPC 2.0 batch arrays cleanly (used by some Streamable HTTP MCP clients)
    if isinstance(body, list):
        out = [r for r in (handle_mcp_rpc(item) for item in body) if r is not None]
        return out if out else None
    if not isinstance(body, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC payload"}}

    req_id = body.get("id")
    method = str(body.get("method") or "")
    params = body.get("params") or {}

    if method.startswith("notifications/") or (method == "initialized" and req_id is None):
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok(
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}, "prompts": {"listChanged": False}},
                "serverInfo": {"name": "muse-agent-studio", "version": "1.0.0"},
            }
        )
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": MCP_TOOLS})
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        t0 = time.time()
        try:
            raw_res = _dispatch_tool(tname, targs)
            mcp_imgs = raw_res.pop("_mcp_images", None) if isinstance(raw_res, dict) else None
            res = _sanitize(raw_res)
            _audit(tname, True, int((time.time() - t0) * 1000))
            txt = json.dumps(res, ensure_ascii=False, indent=2)
            if len(txt) > 120_000:
                txt = txt[:120_000] + f"\n... [truncated {len(txt) - 120_000} chars]"
            content_blocks: list[dict[str, Any]] = [{"type": "text", "text": txt}]
            if isinstance(mcp_imgs, list):
                for im in mcp_imgs[:8]:
                    if isinstance(im, dict) and im.get("data"):
                        content_blocks.append({"type": "image", "data": im["data"], "mimeType": im.get("mimeType", "image/jpeg")})
            return ok({"content": content_blocks, "isError": False})
        except Exception as exc:
            _audit(tname, False, int((time.time() - t0) * 1000), str(exc))
            return ok({"content": [{"type": "text", "text": f"Lỗi: {exc}"}], "isError": True})
    if method == "resources/list":
        return ok(
            {
                "resources": [
                    {"uri": "muse://health", "name": "Trạng thái Muse Agent Studio", "mimeType": "application/json"},
                    {"uri": "muse://characters", "name": "Kho nhân vật KOC (nv1..nv9)", "mimeType": "application/json"},
                    {"uri": "muse://templates", "name": "Kho Video Template Skill-Video-Veo", "mimeType": "application/json"},
                    {"uri": "muse://tiktok-api/endpoints", "name": "Danh mục 145 Endpoints ChoCode TikTok App API", "mimeType": "application/json"},
                    {"uri": "muse://fb-pages", "name": "Danh sách Facebook Pages & trạng thái đăng bài hôm nay", "mimeType": "application/json"},
                ]
            }
        )
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if uri == "muse://health":
            payload = _dispatch_tool("muse_get_health", {})
        elif uri == "muse://characters":
            payload = _dispatch_tool("muse_characters_list", {})
        elif uri == "muse://templates":
            payload = _dispatch_tool("muse_templates_list", {"kind": "all"})
        elif uri == "muse://tiktok-api/endpoints":
            payload = list_chocode_endpoints()
        elif uri == "muse://fb-pages":
            payload = _dispatch_tool("muse_fb_pages_list", {})
        else:
            return err(-32602, f"Resource không tồn tại: {uri}")
        return ok({"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(_sanitize(payload), ensure_ascii=False)}]})
    if method == "prompts/list":
        return ok(
            {
                "prompts": [
                    {
                        "name": "muse_make_product_video",
                        "description": "Quy trình chuẩn cho AI Agent tạo video TikTok Affiliate Muse AI từ Product ID + Template + KOC.",
                        "arguments": [
                            {"name": "product_id", "description": "Product ID TikTok Shop", "required": True},
                            {"name": "template_id", "description": "Mã template (#001..#008)", "required": False},
                            {"name": "character_id", "description": "Mã nhân vật (nv1..nv9)", "required": False},
                        ],
                    },
                    {
                        "name": "muse_research_to_video",
                        "description": "Quy trình khép kín 2 nền tảng: Lọc sản phẩm thắng trên KaloData -> Soi SKU/Hoa hồng/Review/Video mẫu bằng ChoCode -> Crawl SP -> Sản xuất video Muse AI.",
                        "arguments": [
                            {"name": "niche", "description": "Ngành hàng / từ khóa nghiên cứu (VD: Sức khỏe > Thực phẩm bổ sung)", "required": True},
                            {"name": "template_id", "description": "Mã template video Muse AI", "required": False},
                            {"name": "character_id", "description": "Mã nhân vật KOC (nv1..nv9)", "required": False},
                        ],
                    },
                    {
                        "name": "muse_create_and_publish_fb",
                        "description": "Quy trình khép kín cho Muse Brain + Chrome Extension: Chọn Facebook Page chưa đủ chỉ tiêu -> Lấy hoặc Tạo mới video 1080p bằng kho đa tài khoản -> Đăng lên Page qua trình duyệt -> Lưu log chống trùng.",
                        "arguments": [
                            {"name": "page_id", "description": "Mã Page Facebook (tùy chọn, bỏ trống để tự chọn Page cần đăng)", "required": False},
                            {"name": "product_id", "description": "Product ID cần tạo video mới nếu chưa có sẵn", "required": False},
                        ],
                    },
                ]
            }
        )
    if method == "prompts/get":
        if params.get("name") == "muse_make_product_video":
            a = params.get("arguments") or {}
            pid = a.get("product_id", "<PRODUCT_ID>")
            tid = a.get("template_id", "001_nha_xuong")
            cid = a.get("character_id", "nv4")
            text = (
                f"Hãy thực hiện tuần tự qua MCP Muse Agent Studio cho sản phẩm {pid}:\n"
                f"1) Gọi muse_product_crawl(product_input='{pid}').\n"
                f"2) Gọi muse_template_get_detail(template_id='{tid}') và muse_characters_list() để lấy đúng văn phong & giọng đọc nhân vật {cid}.\n"
                f"3) Viết kịch bản chia phân cảnh 10s (mỗi cảnh [0.0-3.5s]/[3.5-7.0s]/[7.0-10.0s], tiền tố [PRODUCTION_CONTEXT], CLEAN FRAME không chữ dính trong video).\n"
                f"4) Gọi muse_job_create với template_id='{tid}', product_id='{pid}', character_id='{cid}' cùng scenes và post_production.\n"
                f"5) Theo dõi muse_job_status cho tới khi completed và báo đường dẫn Final 1080p."
            )
            return ok({"messages": [{"role": "user", "content": {"type": "text", "text": text}}]})
        if params.get("name") == "muse_research_to_video":
            a = params.get("arguments") or {}
            niche = a.get("niche", "Sức khỏe > Thực phẩm bổ sung")
            tid = a.get("template_id", "007_suc_khoe_tpcn")
            cid = a.get("character_id", "nv4")
            text = (
                f"Thực hiện quy trình khép kín Research -> Sản xuất Video cho ngành '{niche}':\n"
                f"1) Gọi kalodata_ask(query='Trong ngành {niche} tại Việt Nam 7 ngày qua, tìm sản phẩm lượt bán < 5000, tỷ lệ đơn/video > 3, có chạy Ads', trial_mode=true) để lọc danh sách product_id tiềm năng.\n"
                f"2) Với product_id tiềm năng nhất, gọi tiktok_enrich_product(product_id='<PID>', include_reviews=true, download_videos=true, max_downloads=2, save_to_warehouse=true) để kiểm tra hoa hồng Affiliate, SKU, review khen/chê thật từ khách mua và tự lưu vào kho sản phẩm.\n"
                f"3) Dùng nỗi đau thực tế từ review khách mua + template '{tid}' + KOC '{cid}' để tạo kịch bản và gọi muse_job_create."
            )
            return ok({"messages": [{"role": "user", "content": {"type": "text", "text": text}}]})
        if params.get("name") == "muse_create_and_publish_fb":
            a = params.get("arguments") or {}
            pg = a.get("page_id", "")
            pid = a.get("product_id", "")
            text = (
                "Thực hiện quy trình khép kín Tạo Video & Đăng Facebook Page bằng MCP `Muse Agent Studio` kết hợp Chrome Extension:\n"
                f"1) Gọi `muse_fb_pages_list(only_needing_posts=true)` để chọn Page mục tiêu{' (ưu tiên ' + pg + ')' if pg else ''}.\n"
                f"2) Gọi `muse_publish_list_ready_videos(page_id='<PAGE_ID>')` để lấy video Final 1080p chưa từng đăng lên Page đó.\n"
                f"   Nếu chưa có video sẵn, gọi `muse_product_crawl` + `muse_job_create`{' cho sản phẩm ' + pid if pid else ''} và chờ `muse_job_status` hoàn tất.\n"
                "3) Dùng quyền điều khiển trình duyệt Chrome để mở Meta Business Suite / Facebook Page tương ứng, tải video từ `local_path`, viết caption thu hút đúng ngành hàng và đăng/lên lịch.\n"
                "4) Gọi `muse_publish_log_record(page_id='<PAGE_ID>', job_id='<JOB_ID>', video_path='<LOCAL_PATH>', post_url='<URL>', status='published')` để khóa chống đăng trùng."
            )
            return ok({"messages": [{"role": "user", "content": {"type": "text", "text": text}}]})
        return err(-32602, "Prompt không tồn tại.")

    return err(-32601, f"Phương thức không hỗ trợ: {method}")
