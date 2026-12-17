# 02 — ĐẶC TẢ API ĐIỀU KHIỂN CHO AI AGENT (REST API & MCP CONTROL PLANE)

Tài liệu này định nghĩa chuẩn giao tiếp **Agent-First** cho phép một AI Agent bên ngoài (Antigravity, Claude Code, Codex, Cursor, OpenClaw, n8n, hoặc script Python) điều khiển toàn bộ công cụ Muse AI từ khâu kiểm tra tài khoản, crawl sản phẩm theo ID, tạo ảnh tham chiếu, sinh hàng loạt phân cảnh video 10s cho đến dựng hậu kỳ 1080p hoàn chỉnh — **100% không cần thao tác giao diện**.

---

## 1. Quy Ước Chung, Bảo Mật & Chống Tạo Trùng

- **Base URL mặc định:**
  - Cổng Control Plane hợp nhất (Muse Studio Agent API): `http://127.0.0.1:18620`
  - Cổng Raw Muse Engine tương thích OpenAI (`muse2api`): `http://127.0.0.1:18610`
  - Cổng MCP Streamable HTTP: `POST http://127.0.0.1:18620/mcp` (JSON-RPC 2.0, chuẩn `2025-03-26`)
- **Xác thực (Authentication):**
  ```http
  Authorization: Bearer <MUSE_AGENT_API_KEY>
  Content-Type: application/json
  ```
- **Chống tạo trùng tốn Credit (`Idempotency-Key`):**
  - Mọi yêu cầu `POST` tạo ảnh, tạo clip hoặc tạo lô video SLL đều hỗ trợ header `Idempotency-Key: <chuỗi_duy_nhất_tối_đa_256_ký_tự>` (ví dụ: `job_1731538566295553898_tpl001_v1`).
  - Gửi lại cùng key + cùng payload → trả về `202` kèm `job_id` / `task_id` đang tồn tại, **không sinh lại**.
  - Gửi cùng key + khác payload → trả về `409 Conflict`.
- **Ràng buộc an toàn cho AI Agent (kế thừa từ `mcp_bridge_service.py`):**
  - Mặc định chỉ lắng nghe `127.0.0.1` / `localhost` (kiểm tra `Host` header chống DNS rebinding).
  - Tự động **ẩn sạch dữ liệu nhạy cảm** (`cookies`, `hatch_sess`, `hatch_vml`, `password`, `proxy_auth`, `api_key`, `2fa_secret`) khỏi mọi phản hồi trả cho AI Agent.
- **Định dạng lỗi thống nhất:**
  ```json
  {
    "ok": false,
    "error": {
      "code": "QUOTA_EXHAUSTED | AUTH_EXPIRED | QUEUE_FULL | INVALID_TEMPLATE | CRAWL_FAILED",
      "message": "Mô tả lỗi ngắn gọn, dễ xử lý tự động",
      "retryable": true
    }
  }
  ```

---

## 2. Nhóm API 1 — Quản Lý Hệ Thống, Pool Tài Khoản & Proxy

| Method | Endpoint | Mục đích |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Kiểm tra tổng quan hệ thống: số tài khoản sống, số luồng rảnh/bận, FFmpeg/GPU sẵn sàng, dung lượng ổ trống. |
| `GET` | `/api/v1/accounts` | Liệt kê danh sách tài khoản Muse (trạng thái `live`/`expired`/`resting`, % quota tuần, hạn `hatch_vml`, proxy gán, số luồng hiện chạy). **Không lộ raw cookie.** |
| `POST` | `/api/v1/accounts/auto-login/bulk` | Nạp và tự đăng nhập hàng loạt tài khoản dạng `email\|2fa` hoặc `email\|2fa\|proxy`. |
| `POST` | `/api/v1/accounts/import-cookies` | Nạp hàng loạt tài khoản đã có sẵn Cookie (`JSON` hoặc chuỗi `label \| k=v; ...`). |
| `POST` | `/api/v1/accounts/keepalive` | Kích hoạt gia hạn cookie 48h (`/api/session`) + đánh thức VM (`/api/hatch/vm/wake`) trên toàn bộ Pool. |
| `POST` | `/api/v1/accounts/check-quota` | Quét hạn mức tuần & thời điểm reset của toàn bộ Pool. |
| `POST` | `/api/v1/accounts/auto-assign-proxies` | Tự động phân bổ đều các proxy sống (`US`/`CA`) cho các tài khoản. |
| `POST` | `/api/v1/proxies/import` | Nhập danh sách proxy SLL (`ip:port:user:pass` hoặc `http://user:pass@ip:port`) và kiểm tra sống/quốc gia. |

### Ví dụ phản hồi `GET /api/v1/health`
```json
{
  "ok": true,
  "status": "ready",
  "accounts": {
    "total": 12,
    "live": 10,
    "resting_quota": 1,
    "expired": 1,
    "estimated_clips_remaining_24h": 1840
  },
  "concurrency": {
    "max_global_threads": 25,
    "active_threads": 6,
    "queued_scenes": 14
  },
  "media_engine": {
    "ffmpeg": "7.1",
    "gpu_encoder": "h264_nvenc",
    "disk_free_gb": 142.6
  }
}
```

### Ví dụ nạp hàng loạt tài khoản `POST /api/v1/accounts/auto-login/bulk`
```json
{
  "accounts_text": "acc01@luuvan.site|JBSWY3DPEHPK3PXP|http://u:p@1.2.3.4:8000\nacc02@fviamail.work|EFM6LDJN3ETRLSFV",
  "enforce_us_ca": true,
  "headless": true,
  "auto_assign_proxy": true
}
```

---

## 3. Nhóm API 2 — Crawl Thông Tin & Ảnh Sản Phẩm Theo Product ID

| Method | Endpoint | Mục đích |
| :--- | :--- | :--- |
| `POST` | `/api/v1/products/crawl` | Nhận `product_id` (15–22 số) hoặc URL (`shop.tiktok.com/vn/pdp/{id}`, `vt.tiktok.com/...`), tự lấy thông tin và tải toàn bộ ảnh sản phẩm về thư mục cục bộ. |
| `POST` | `/api/v1/products/crawl/batch` | Crawl SLL danh sách nhiều `product_id` / URL một lần (chạy theo hàng đợi, ưu tiên cache cục bộ). |
| `GET` | `/api/v1/products/{product_id}` | Đọc `info.json` + danh sách đường dẫn ảnh đã chuẩn hoá (`prod_1.jpg`..`prod_N.jpg`). |
| `GET` | `/api/v1/products` | Liệt kê toàn bộ sản phẩm đã crawl sẵn sàng làm video. |

### Ví dụ `POST /api/v1/products/crawl`
**Request:**
```json
{
  "input": "1731538566295553898",
  "method": "auto",
  "max_images": 12,
  "force_refresh": false,
  "filter_human_faces": false
}
```
> `method`: `"auto"` (Local Cache → SPAI Auto API → Chrome CDP phiên đã đăng nhập), `"spaiauto"`, hoặc `"browser"`.

**Response (`200 OK`):**
```json
{
  "ok": true,
  "product_id": "1731538566295553898",
  "source": "spaiauto",
  "pdp_url": "https://shop.tiktok.com/vn/pdp/1731538566295553898",
  "title": "Bánh Pía Mini Mix Vị Trứng Chảy, Môn, Dứa, Đậu Trứng Muối Cô An (1Kg ~ 50 Bánh)",
  "shop_name": "Đặc Sản Sóc Trăng Cô An",
  "price": "89.000₫",
  "original_price": "145.000₫",
  "sold_count": "12.4K",
  "description": "1kg bánh pía mini mix vị nhân mềm béo, đóng gói từng chiếc riêng biệt...",
  "variations": ["Túi 500g", "Túi 1Kg (~50 bánh)"],
  "images": [
    "projects/1731538566295553898/product_images/prod_1.jpg",
    "projects/1731538566295553898/product_images/prod_2.jpg",
    "projects/1731538566295553898/product_images/prod_3.jpg"
  ],
  "info_path": "projects/1731538566295553898/product_images/info.json"
}
```

---

## 4. Nhóm API 3 — Thư Viện Nhân Vật (KOC) & Ảnh Tham Chiếu

| Method | Endpoint | Mục đích |
| :--- | :--- | :--- |
| `GET` | `/api/v1/characters` | Liệt kê hồ sơ nhân vật có sẵn (gồm `character_id`, giới tính, mô tả ngoại hình, ảnh gốc, `default_voice_id`). |
| `POST` | `/api/v1/characters` | Tạo/cập nhật nhân vật mới kèm ảnh tham chiếu. |
| `POST` | `/api/v1/characters/generate-sheet` | Gọi `muse-image` tạo Bảng Nhân Vật đa góc 2K theo 1 trong 7 mẫu `Character_Sheet_Templates`. |
| `POST` | `/api/v1/media/compose-anchor` | Gọi `muse-image` ghép **Ảnh Nhân Vật + Ảnh Sản Phẩm gốc** thành 1 ảnh Anchor duy nhất (9:16 hoặc 16:9) khóa khuôn mặt, trang phục, bối cảnh và tỷ lệ sản phẩm thật. |

### Ví dụ `POST /api/v1/media/compose-anchor`
```json
{
  "character_id": "nv1",
  "product_id": "1731538566295553898",
  "product_image": "projects/1731538566295553898/product_images/prod_1.jpg",
  "aspect_ratio": "9:16",
  "prompt": "Medium close-up portrait of the Vietnamese woman from reference image 1 wearing a neat navy blazer in a bright export packing warehouse, naturally holding the exact product from reference image 2 at chest level toward the camera. Preserve 100% original packaging colors, shape, and label prints. Photorealistic 50mm f/2.0 lens, soft natural daylight.",
  "candidates": 1
}
```
> Đặt `"candidates": 3` khi cần chế độ "Làm kỹ" (tạo 3 phương án và chọn bản chuẩn nhất).

---

## 5. Nhóm API 4 — Kho Template & Sinh Kịch Bản

| Method | Endpoint | Mục đích |
| :--- | :--- | :--- |
| `GET` | `/api/v1/templates` | Liệt kê tất cả Video Template (`#001`–`#007`), Role Skill mở rộng, 16 Subtitle (`SUB-001`–`SUB-016`), 7 Character Sheet, 24 Thumbnail và 252 OOTD. |
| `GET` | `/api/v1/templates/{code_or_id}` | Trả về đầy đủ `template_config.json`, `ROLE_SKILL.md`, `KICH_BAN.md`, `PROMPT_TEMPLATES.md` và `RENDER.md` để AI Agent đọc trước khi viết kịch bản. |
| `POST` | `/api/v1/scripts/generate` | Nhờ backend (hoặc `muse-spark`) gợi ý nhanh bản nháp kịch bản theo `template_id` + `product_id` (tùy chọn; khuyến nghị AI Agent bên ngoài tự soạn kịch bản từ `ROLE_SKILL.md` để đạt chất lượng cao nhất). |

---

## 6. Nhóm API 5 — Tầng Gọi Thô Muse Engine (Tương Thích OpenAI — `muse2api`)

AI Agent hoặc Orchestrator có thể gọi trực tiếp tầng lõi Muse khi muốn kiểm soát từng lời gọi lẻ:

| Method | Endpoint | Kiểu trả về | Tham số đặc trưng của Muse AI |
| :--- | :--- | :--- | :--- |
| `POST` | `/v1/chat/completions` | Sync / SSE | `model: "muse-spark"`, `messages`, `stream` — dùng phân tích ảnh/viết kịch bản miễn phí qua Muse. |
| `POST` | `/v1/images/tasks` | **Async (`202`)** | `prompt`, `aspect_ratio` (`9:16`/`16:9`/`1:1`/`4:3`/`3:4`), `reference_images: [...]` (hỗ trợ URL, Data URL, đường dẫn file nội bộ), header `Idempotency-Key`. Poll bằng `GET /v1/images/tasks/{task_id}`. |
| `POST` | `/v1/videos` | **Async (`200`)** | `prompt`, `duration: 10` (hỗ trợ `5`/`6`/`8`/`10`), `aspect_ratio` (`9:16`/`16:9`), `reference_images: [...]` (tối đa 3 ảnh: Anchor + Product / End-Frame cảnh trước), `timeout: 600`. Poll bằng `GET /v1/videos/{task_id}`. |
| `GET` | `/v1/media/{filename}` | Binary File | Tải trực tiếp file ảnh `.webp/.png` hoặc clip `.mp4` đã sinh. |

> **Mẹo Bypass bộ lọc tự động bọc prompt của `muse2api` (`app.py:723`):** Khi AI Agent tự viết prompt đầy đủ cấu trúc (như `[PRODUCTION_CONTEXT]`, `[MUSE_VIDEO_AGENT_DIRECTIVE]`, hoặc `[STORY_CONTINUITY]`), đặt một trong 3 thẻ này ở đầu `prompt` để `muse2api` truyền nguyên văn prompt xuống Muse mà không tự chèn thêm câu tiếng Trung mặc định.

---

## 7. Nhóm API 6 — Điều Phối Video Hoàn Chỉnh & Lô SLL (End-to-End Job Orchestrator)

Đây là **nhóm API quan trọng nhất cho AI Agent**: Agent gửi trọn gói mô tả (sản phẩm, nhân vật, template, danh sách phân cảnh 10s, cấu hình hậu kỳ) → Tool tự động phân phối đa tài khoản, tạo ảnh tham chiếu, tạo đủ phân cảnh 10s, nối FFmpeg, upscale 1080p, thêm phụ đề và slide ảnh sản phẩm góc màn hình.

| Method | Endpoint | Mục đích |
| :--- | :--- | :--- |
| `POST` | `/api/v1/jobs/create` | Tạo và chạy ngay 1 video hoàn chỉnh từ kịch bản chi tiết do AI Agent gửi xuống. |
| `POST` | `/api/v1/jobs/batch` | Gửi **lô SLL (10–200+ video)** vào hàng chờ đa luồng đa tài khoản; hỗ trợ `Idempotency-Key` và `webhook_url`. |
| `GET` | `/api/v1/jobs/{job_id}` | Tra cứu tiến độ chi tiết từng bước (`crawling` → `anchor` → `scenes_generating` → `qc` → `rendering` → `completed`), kèm danh sách từng phân cảnh và đường dẫn `final_video_path`. |
| `POST` | `/api/v1/jobs/{job_id}/retry-scene` | Quay lại duy nhất 1 hoặc vài phân cảnh lỗi (`scene_numbers: [2]`), giữ nguyên các phân cảnh đạt chuẩn rồi tự động render lại. |
| `POST` | `/api/v1/jobs/{job_id}/remux` | **Hậu kỳ lại trong 2 giây** (đổi mẫu phụ đề `SUB-xxx`, sửa chữ phụ đề, đổi layout slide góc màn hình, đổi nhạc nền BGM) mà **không gọi lại Muse**. |
| `POST` | `/api/v1/jobs/{job_id}/stop` | Dừng khẩn cấp job đang chạy. |

### Payload chuẩn `POST /api/v1/jobs/create` (AI Agent gửi cho Tool)
```json
{
  "job_name": "1731538566295553898_tpl001_nv1_v1",
  "template_id": "001_nha_xuong",
  "product_id": "1731538566295553898",
  "character_id": "nv1",
  "execution": {
    "aspect_ratio": "9:16",
    "scene_duration_sec": 10,
    "continuity_mode": "anchor_locked",
    "image_candidates": 1,
    "clip_max_retries": 2,
    "account_strategy": "lru_quota_balanced"
  },
  "anchor": {
    "auto_generate": true,
    "character_ref": "data/media/characters/nv1_sheet.jpg",
    "product_ref": "projects/1731538566295553898/product_images/prod_1.jpg",
    "prompt": "Close-medium 9:16 portrait of Vietnamese KOC from ref 1 wearing navy blazer in bright clean packing warehouse, naturally holding exact product pack from ref 2 at chest level. True-to-life scale, 50mm f/2.0, natural daylight."
  },
  "scenes": [
    {
      "scene_number": 1,
      "title": "Hook trợ giá xưởng",
      "duration_sec": 10,
      "use_product_ref": true,
      "video_prompt": "[PRODUCTION_CONTEXT] Vertical 9:16, 10s, natural handheld medium close-up. Vietnamese woman from reference image holds the exact product pack, speaks directly to camera with lively friendly expression, tilts pack gently toward lens. CLEAN FRAME: zero text, zero subtitles, zero watermarks. VOICEOVER (Northern Vietnamese, lively, read once cleanly by 9.6s): [0.0-3.5s] \"Cái này là sàn đang trợ giá cho các bác này!\" [3.5-7.0s] \"Nguyên túi một cân bánh pía mini mix vị cô An tận năm mươi cái.\" [7.0-10.0s] \"Mà giá hôm nay tại xưởng xem xong đảm bảo giật mình luôn!\"",
      "subtitle_phrases": [
        ["SÀN ĐANG TRỢ GIÁ CÁC BÁC NÀY", 7],
        ["NGUYÊN TÚI 1KG BÁNH PÍA MINI", 8],
        ["MIX VỊ TẬN 50 CÁI LUÔN", 6],
        ["GIÁ TẠI XƯỞNG XEM LÀ GIẬT MÌNH", 8]
      ]
    },
    {
      "scene_number": 2,
      "title": "Neo giá 3 tầng & CTA giỏ trái",
      "duration_sec": 10,
      "use_product_ref": true,
      "video_prompt": "[PRODUCTION_CONTEXT] Vertical 9:16, 10s, exact same woman, blazer, warehouse and product from reference image. Counts price tiers on fingers then gestures lightly toward bottom-left corner. CLEAN FRAME: zero text, zero subtitles. VOICEOVER (Northern Vietnamese): [0.0-3.6s] \"Giá không phải một trăm tám đâu, không phải một trăm rưỡi, một trăm nghìn cũng không luôn.\" [3.6-6.6s] \"Mỗi tài khoản sẽ thấy một mức giá khác nhau nha.\" [6.6-10.0s] \"Bấm ngay giỏ hàng góc trái, thấy dưới chín mươi nghìn là săn liền!\"",
      "subtitle_phrases": [
        ["KHÔNG PHẢI 180K HAY 150K", 7],
        ["100K CŨNG KHÔNG LUÔN NHA", 6],
        ["MỖI TÀI KHOẢN MỘT GIÁ KHÁC NHAU", 8],
        ["BẤM GIỎ HÀNG GÓC TRÁI SĂN LIỀN", 8]
      ]
    },
    {
      "scene_number": 3,
      "title": "USP chi tiết & Chốt đơn",
      "duration_sec": 10,
      "use_product_ref": true,
      "video_prompt": "[PRODUCTION_CONTEXT] Vertical 9:16, 10s, exact same woman and warehouse. Brings product slightly closer to show neat individual packs, smiles warmly and nods to close. CLEAN FRAME: zero text, zero subtitles. VOICEOVER (Northern Vietnamese): [0.0-3.6s] \"Mỗi chiếc bánh đóng gói riêng sạch sẽ, vỏ mềm nhiều lớp nhân béo thơm.\" [3.6-7.0s] \"Đủ vị trứng chảy, khoai môn, lá dứa cho cả nhà nhâm nhi uống trà.\" [7.0-10.0s] \"Ưu đãi chớp nhoáng hôm nay thôi, hết là về giá gốc các bác nhanh tay nha!\"",
      "subtitle_phrases": [
        ["ĐÓNG GÓI RIÊNG SẠCH SẼ TIỆN LỢI", 8],
        ["ĐỦ VỊ TRỨNG CHẢY MÔN LÁ DỨA", 8],
        ["ƯU ĐÃI HÔM NAY HẾT VỀ GIÁ GỐC", 9]
      ]
    }
  ],
  "post_production": {
    "target_resolution": "1080x1920",
    "fps": 30,
    "encoder": "auto",
    "audio_loudnorm": true,
    "voice_mode": "muse_native",
    "bgm": {
      "enabled": false,
      "file": "",
      "volume": 0.18
    },
    "subtitle": {
      "enabled": true,
      "template_id": "SUB-001"
    },
    "product_slide_overlay": {
      "enabled": true,
      "layout": "top_left",
      "box_size": 390,
      "images": [
        "projects/1731538566295553898/product_images/prod_1.jpg",
        "projects/1731538566295553898/product_images/prod_2.jpg",
        "projects/1731538566295553898/product_images/prod_3.jpg",
        "projects/1731538566295553898/product_images/prod_4.jpg"
      ],
      "start_sec": 10.0,
      "end_sec": 30.0
    },
    "comment_card": {
      "enabled": false
    },
    "health_disclaimer": {
      "enabled": false
    }
  },
  "webhook_url": "http://127.0.0.1:9000/callbacks/muse-video-done"
}
```

> **`continuity_mode`:**
> - `"anchor_locked"`: Mọi phân cảnh đều dùng chung ảnh Anchor + ảnh SP gốc → **tất cả các cảnh của cùng 1 video có thể chạy song song trên nhiều tài khoản cùng lúc** (nhanh gấp 3×, lý tưởng cho `#001`, `#002`, `#007`).
> - `"end_frame_chain"`: Trích xuất khung hình cuối (`endFrame`) của cảnh $N$ làm ảnh tham chiếu đầu cảnh $N+1$ (kế thừa từ `museflow`) → cảnh nối mượt liên tục cho `#003`, `#004`, `#005`, `#006`.

---

## 8. Tầng MCP Server (`POST /mcp`) — Cắm Trực Tiếp Vào AI Agent

Để AI Agent (Antigravity, Claude Desktop, Claude Code, Cursor, Codex) không cần tự viết lệnh `curl`, tool cung cấp thêm lớp bọc **MCP Server** (`JSON-RPC 2.0`, kế thừa thiết kế 29 tool từ `Skill-Video-Veo/mcp_bridge_service.py` và rút gọn tinh sạch cho hệ sinh thái Muse):

| Nhóm Tool MCP | Danh sách Tool chuẩn cho AI Agent |
| :--- | :--- |
| **Hệ thống & Tài khoản (4)** | `muse_get_health`, `muse_accounts_list`, `muse_accounts_keepalive`, `muse_accounts_import_or_login` |
| **Sản phẩm & Crawler (3)** | `muse_product_crawl`, `muse_product_get`, `muse_products_list` |
| **Nhân vật & Ảnh gốc (4)** | `muse_characters_list`, `muse_character_save`, `muse_character_generate_sheet`, `muse_compose_anchor` |
| **Template & Skill (2)** | `muse_templates_list`, `muse_template_get_detail` |
| **Sản xuất Video & SLL (6)** | `muse_job_create`, `muse_job_batch_create`, `muse_job_status`, `muse_job_retry_scene`, `muse_job_remux`, `muse_job_stop` |
| **Thumbnail & Phụ đề (2)** | `muse_thumbnail_generate`, `muse_subtitles_list` |

### Cấu hình kết nối MCP mẫu (Streamable HTTP)
```json
{
  "mcpServers": {
    "muse-ai-studio": {
      "url": "http://127.0.0.1:18620/mcp",
      "headers": {
        "Authorization": "Bearer skv_muse_mcp_your_secret_token"
      }
    }
  }
}
```
