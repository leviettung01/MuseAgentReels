---
name: muse-agent-studio
description: Điều khiển Muse Agent Studio (http://127.0.0.1:18630) qua REST API hoặc MCP Server (/mcp — 33 công cụ) để research sản phẩm thắng bằng KaloData AI + ChoCode (145 endpoints TikTok App, tải MP4 không logo), crawl sản phẩm theo Product ID, chọn KOC nv1..nv9 & Template Skill-Video-Veo, chạy SLL đa tài khoản Muse AI và xuất video Final 1080p (<product_id>_<nvX>_v<ver>.mp4) kèm phụ đề ASS + ảnh sản phẩm góc màn hình.
---

# Muse Agent Studio — Agent Runbook

## 1. Kết Nối
- **Base URL REST**: `http://127.0.0.1:18630/api/v1` (Header: `Authorization: Bearer <API_KEY>` hoặc `X-API-Key: <API_KEY>`)
- **MCP Endpoint (JSON-RPC 2.0 — 37 công cụ)**: `POST http://127.0.0.1:18630/mcp` (Header: `Authorization: Bearer <MCP_TOKEN>`)
  - **21 công cụ Muse Video Studio** (`muse_*`)
  - **14 công cụ Research TikTok API & Web Vault** (`kalodata_*`, `chocode_*`, `tiktok_enrich_product`, `tiktok_scan_creator_and_crawl`, `tiktok_push_web_vault`)
  - **2 công cụ Điều phối Đa Subagent Telegram** (`telegram_tasks_list`, `telegram_dispatch_command`)
- **Kiến trúc Đa Subagent Song Song trên Telegram (`core/telegram_orchestrator.py` + `core/telegram_bridge.py`)**:
  - **2 nhóm Subagent độc lập chạy song song không chặn nhau**:
    1. **`🔎 Research Subagent` (`[🔎 RES-xxxxxx]` — 4 luồng)**: Quét kênh `@user`, lọc KaloData (single + multi-turn), soi SP/SKU/Review, tìm kiếm, crawl song song 2 kho (Tool + Web `tt.leviettung01.workers.dev/c/...`), tải MP4 không logo.
    2. **`🎬 Render Subagent` (`[🎬 RND-xxxxxx]` — 4 luồng)**: Tạo video Muse AI đơn & SLL, theo dõi job & tự gửi MP4 1080p, Fast Remux 2s (đổi phụ đề/ảnh góc), Retry cảnh lỗi, Dừng job.
  - **Nhận nhiều tác vụ cùng lúc & định tuyến chuẩn theo Reply Telegram**:
    - Dùng `python -u -m core.telegram_bridge run-bot` (hoặc `run_telegram_bot.bat`) cho chế độ Bot tự động đa luồng 24/7 (**0 token Antigravity** — Python xử lý toàn bộ `/scan`, `/kalo`, `/sp`, `/crawl`, `/dl`, `/video`, `/remux`, `/tasks`, `/status` mà không cần đánh thức AI Agent).
    - **Tối ưu 0-Token Antigravity Guardian (`scripts/studio_guardian.py` / `run_studio_guardian.bat`)**: thay thế hoàn toàn các cron đánh thức AI Agent (báo cáo tiến độ ban ngày `08:00–20:00 VN`, tự cảnh báo khi tài khoản Muse live `< 5`, quét kênh theo dõi `scripts/check_daumegym31.py` mỗi 2 giờ) — giữ AI Agent ngủ ở mức **0 token** trong lúc render hoặc nhàn rỗi.
    - Nếu điều phối bằng **AI Coordinator Agent (Antigravity)**: dùng `python -u -m core.telegram_bridge wait-batch` để gom nhận đồng thời nhiều tin nhắn trong 1 lượt (giảm số vòng gọi LLM), đọc trường `routing.reply_resolved` (khớp chính xác `reply_to.message_id` → `task_id`, `agent_type`, `product_ids`, `kalodata_task_id`, `job_ids`) và `routing.subtasks` để giao song song cho **Research Subagent** và **Render Subagent** tách biệt!
    - Khi gửi phản hồi/video về Telegram, luôn truyền `--reply-to <user_msg_id> --task-id <RES/RND-xxxxxx> --agent <research|render>` để SQLite `tg_msg_links` lưu lại chính xác cho các lượt Reply sau của người dùng.
    - Bộ chuẩn sản xuất thực chiến (19 tiêu chuẩn TTS tiếng Việt, Comment Hook Viral, tỷ lệ sản phẩm 1:1, caption gọn & B-roll 3 tầng): xem tại `data/tts_vietnamese_rules.md` và `data/viral_comment_hooks_14.md`.
- Mở giao diện quản trị `http://127.0.0.1:18630` → Tab **API & AI Agent** để copy `API_KEY`, `MCP_TOKEN` và cấu hình MCP cho Antigravity / Claude Code / Cursor / Codex.

## 2. Quy Trình 7 Bước Chuẩn (Research Sản Phẩm → Tạo Video SLL)
0. **Research Sản Phẩm Thắng 2 Nền Tảng (KaloData + ChoCode 145 Endpoints)** *(xem chi tiết tại `.agents/skills/research-san-pham-tiktok-api/SKILL.md`)*:
   - Nạp/kiểm tra khóa qua `kalodata_token_status` & `chocode_key_status` (hoặc Tab **Research TikTok API** trên Web UI; tự đồng bộ `data/settings.json` và `~/.kalopilot/token`, `~/.chocode/api_key`).
   - **Tầng 1 (KaloData)**: gọi `kalodata_ask(query="...", trial_mode=true)` để lọc sản phẩm ngách tiềm năng (lượt bán `< 5000`, `đơn/video > 3`, có tín hiệu Ads).
   - **Tầng 2 (ChoCode)**: gọi `tiktok_enrich_product(product_id="<PID>", include_reviews=true, download_videos=true, save_to_warehouse=true)` hoặc `chocode_shop_product` / `chocode_creator` / `chocode_video` để lấy hoa hồng Affiliate thực tế, SKU, nỗi đau từ đánh giá khách mua và tải video KOL gốc không logo vào `data/research_downloads/`.
1. **Kiểm tra sức khỏe & tài khoản Muse**: gọi `muse_get_health` hoặc `GET /api/v1/health`. Nếu `accounts_live == 0`, nạp cookie hàng loạt tại `POST /api/v1/accounts/import-bulk` rồi chạy `POST /api/v1/accounts/keepalive`.
2. **Crawl sản phẩm theo Product ID**: gọi `muse_product_crawl(product_input="<PRODUCT_ID_OR_URL>", method="auto"|"spaiauto"|"chocode")` → tự động thử SPAI Auto → Catalog 221 SP → **ChoCode TikTok App API** → PDP Meta → Chrome CDP → nhận `title`, `price`, `description`, và mảng ảnh `images` (`prod_1.jpg`..`prod_N.jpg`).
3. **Chọn Nhân vật KOC (`nv1`..`nv9`) & Template (`#01`..`#04`, `#007`..`#023`, 15 templates có sẵn Video Demo — bao gồm Template `04 - Overlay B-Roll 3 Tầng Pro`)**:
   - **BẮT BUỘC cho MỌI sản phẩm gia dụng & đồ vật (tất cả Template cũ & mới — Standard #20):** nếu mô tả sản phẩm có kích thước thật → phải hiển thị dòng **`KT: <D>x<R>x<C>cm`** (VD: `KT: 5x5x5cm`, `Fontsize 34`, góc dưới màn hình dễ quét OCR TikTok) **VÀ** đề cập trực tiếp thông số kích thước bằng khẩu ngữ tiếng Việt chuẩn TTS trong lời thoại kịch bản giới thiệu.
   - `muse_characters_list()` để xem 9 nhân vật KOC có sẵn (`nv1`..`nv9`).
   - `muse_template_get_detail(template_id="007_suc_khoe_tpcn")` để đọc `ROLE_SKILL.md`, `KICH_BAN.md`, `RENDER.md`.
4. **Soạn kịch bản phân cảnh 10s tối ưu cho Muse AI**:
   - Sử dụng lời thoại tự nhiên, ngắn gọn, nhịp nhanh **3 nhịp** (`[0.0-3.0s]`, `[3.0-6.1s]`, `[6.1-9.2s]`, ~40–46 từ/10s), tránh từ nhạy cảm y tế/chữa bệnh và lời thúc giục mua hàng gắt.
   - Orchestrator tự động bọc khung nhân vật AI gốc, dùng **1 ảnh Anchor sạch**, tự phát hiện từ chối trong 2 giây và leo thang 3 tầng (`Tier 0 → Tier 1 → Tier 2`) trên tài khoản khác.
   - Đặt `post_production.playback_speed = 1.15` để giọng đọc nhanh gọn sắc nét mà vẫn giữ chuẩn tông giọng.
5. **Khởi tạo Job đơn hoặc Lô SLL**:
   - 1 video: `muse_job_create` / `POST /api/v1/jobs` (kèm `Idempotency-Key`).
   - Chạy SLL nhiều sản phẩm song song: `muse_job_batch_create` / `POST /api/v1/jobs/batch`.
   - File xuất Final tự động đặt tên chuẩn **`<product_id>_<nvX>_v<version>.mp4`** trong `data/final_videos/` (phụ đề được burn trực tiếp qua `.ass` tạm trong `work_dir`, không xuất file `.srt` vào `data/final_videos/`).
6. **Theo dõi, Retry giữ cảnh đã xong, hoặc Fast Remux**:
   - Poll `muse_job_status(job_id=...)` tới khi `status == "completed"`.
   - Chạy lại job lỗi (giữ nguyên các phân cảnh đã xong trên đĩa): `POST /api/v1/jobs/{jid}/retry`.
   - Chạy lại đúng 1 phân cảnh: `muse_job_retry_scene(job_id=..., scene_numbers=[2])`.
   - Đổi kiểu phụ đề (`SUB-001`..`SUB-016`), tốc độ `playback_speed` hoặc bố cục ảnh góc trong vài giây không tốn credit Muse: `muse_job_remux(job_id=..., post_production=...)`.
