# MuseAgentReels — FB Automation Studio + Multi-Account Muse AI

Hệ thống tự động hóa trọn gói **tạo video ngắn (Muse AI đa luồng, đa tài khoản) → đổi link Shopee Affiliate → quản lý & đăng Facebook Reels / Feed / Group 100% trình duyệt thật** (không dùng Graph API để đăng bài, không bấm nút Lên lịch gốc của Facebook).

---

## Điểm nổi bật (bản FB Automation Studio · Extension `v1.4.1`)

### 1. Quản lý đa Fanpage & Page Scanner v2.0 (chống quét rác)
- **Quét Page ngay trong tool** (chọn Chrome Extension hoặc Chrome sạch CDP) kèm **banner tiến độ trực tiếp** (từng bước, `%`, thời gian chạy).
- **Page Scanner v2.0 (Whitelist-only):** bỏ hẳn quét JSON tham lam; chỉ hợp nhất 2 nguồn chính danh (`facebook.com/pages/?category=your_pages` + **MBS Asset Switcher** duyệt từng nhóm BM & cá nhân, hỗ trợ danh sách ảo 50–100 Page).
- **Modal xem trước trước khi nhập:** tách riêng `fb_page_id` (NPE) / `mbs_asset_id` (MBS) / `bm_id` / `bm_name`; chỉ tick sẵn Page **khớp 2 nguồn**; Page 1 nguồn (Task Access) để người dùng tự duyệt tay.
- **Công tắc `Bật` & Chặn vĩnh viễn (`🚫`):** 4 bộ lọc `Đang bật | Tạm tắt | Đã chặn | Tất cả`. Page bị chặn vĩnh viễn được khóa cứng ở cả UI lẫn backend (hủy bài pending, từ chối enqueue/dispatch, không bị tự bật lại khi quét lại).
- **Xác thực quyền đăng thật (`🩺`):** mở composer MBS ở chế độ chỉ-đọc để kiểm tra combobox `Đăng lên <Page>` & gắn badge `✓ Chuẩn`.

### 2. Đăng bài 100% trình duyệt thật + Chrome Extension `v1.4.1` / CDP
- Hỗ trợ **Reels SLL**, **Feed (chữ / ảnh / album / video)** và **Group** (chỉ cho phép vai trò `Admin` / `Mod`).
- **Local Scheduler** tại SQLite: tự chia khung giờ, giới hạn bài/ngày, cooldown ngẫu nhiên, jitter, chống đăng trùng (theo Page hoặc theo VIA), tự bật **Nhãn AI** (tùy từng Page), và tự **comment link đầu tiên** sau khi lấy được link bài đã đăng.
- **2 chế độ đăng:** `MBS (Khuyên dùng)` (Meta Business Suite — dùng tốt cho **cả Page cá nhân lẫn Page BM**) và `Trang FB trực tiếp` (dự phòng).
- **Quản lý đa VIA & Proxy dân cư tách riêng:** hỗ trợ Chrome Extension, **Chrome sạch CDP** (tự chạy local proxy forwarder, không popup nhập mật khẩu proxy), **GPM API** (`:19995`), **AdsPower API** (`:50325`). Kho proxy Facebook (`fb_proxies`) tách hoàn toàn khỏi kho proxy Muse AI (`proxies`).

### 3. Luồng riêng cho FB Reels (`Tạo & Đăng → Tạo / Clone Video`)
- **Bóc tách sản phẩm Shopee & TikTok Shop:** hỗ trợ link rút gọn `s.shopee.vn` / `shp.ee` / `shopee.vn` và ID/link TikTok Shop; ưu tiên **SpaiAuto** miễn phí, tự chuyển sang **ChoCode Shopee API** (`shopee-api.chocode.com.vn`) hoặc **ChoCode TikTok API** (145 endpoints) khi cần *(không vượt CAPTCHA)*.
- **Clone nhịp từ link Video công khai:** dán link **Facebook Reels / TikTok / YouTube Shorts** → `yt-dlp` + `ffmpeg` tách metadata, thời lượng, 5 khung hình mẫu, phụ đề (nếu có) và gợi ý **kịch bản remake mới hoàn toàn** (Anti-LOC, kết hợp nhân vật KOC & sản phẩm của bạn).
- **Sản xuất video Muse AI SLL:** đa tài khoản, đa luồng, Shared Anchor Cache, 16 Video Templates, kho nhân vật KOC, hậu kỳ FFmpeg `1080×1920` (hỗ trợ GPU `h264_nvenc` / `h264_amf` / `libx264`).

### 4. Link Affiliate, Shopee Converter, Analytics, FB Spy & Inbox
- **Đổi link Shopee người khác → Link Affiliate của bạn:** giải link rút gọn (`s.shopee.vn`, `shp.ee`), gỡ sạch mã tracking cũ (`affiliate_id`, `sub_id*`, `utm_*`, `af_*`, `mmp_pid`…), hỗ trợ 2 cách chính chủ:
  - **`an_redir` (miễn phí, 0 API):** chỉ cần `affiliate_id` từ Shopee Affiliate Portal → *Liên kết tùy chỉnh*.
  - **Shopee Open API:** `App ID` + `Secret` gọi GraphQL `generateShortLink` ký SHA256.
- **Link Engine (`/r/{slug}`):** hỗ trợ domain riêng (Cloudflare Worker template), đếm click thật (lọc `facebookexternalhit`), kiểm tra link chết/hết hàng, import CSV đơn hàng.
- **Analytics & FB Spy (chỉ-đọc):** đọc bảng hiệu suất MBS (`published_posts`), cảnh báo tụt reach, Meta Ad Library, Spy Page công khai (5–30 bài, chặn `/groups/`), kiểm tra trùng lặp **Anti-LOC** (n-gram + OpenCV dHash).
- **Inbox & Group:** phân loại ý định comment/tin nhắn tiếng Việt (`xin_link`, `hoi_gia`, `khen`, `khieu_nai`, `spam`), tự để trống nháp khi `khieu_nai`, duyệt gửi 1 bấm qua Extension có giới hạn ngày.

### 5. MCP Server (66 công cụ) + Cloudflare Tunnel độc lập + Agent Bridge 2 chiều
- **Cloudflare Tunnel độc lập** (`scripts/tunnel_daemon.py`): giữ nguyên URL HTTPS khi khởi động lại `server.py`.
- **66 MCP tools** (`/mcp` Streamable HTTP) cho phép AI Agent (Meta Muse AI, Antigravity, Claude Code, Cursor…) điều khiển từ xa; tự che toàn bộ secret (`SECRET_KEYS`).
- **Agent Bridge 2 chiều:** phòng chat & long-polling giữa các AI Agent và người dùng ngay trên tab **API & AI Agent**.

---

## Cài đặt nhanh trên Windows mới

### Yêu cầu
1. **Python 3.10+** (khuyên dùng 3.12 hoặc `uv`).
2. **Google Chrome** bản mới nhất.
3. **FFmpeg & FFprobe** trong `PATH` (`winget install Gyan.FFmpeg`).
4. `yt-dlp` (được cài tự động cùng `requirements.txt` cho tính năng phân tích video clone).

### Bước 1: Clone & cài đặt 1-Click
```powershell
git clone https://github.com/leviettung01/MuseAgentReels.git
cd MuseAgentReels
.\install.bat
```

### Bước 2: Khởi động
Bấm đúp **`run_muse_agent_studio.bat`** (hoặc chạy `.\run_muse_agent_studio.bat`).
- Giao diện Web mở tại: `http://127.0.0.1:18630`
- Lần chạy đầu tự tạo `data/studio.db` và `data/settings.json` mới (kèm `API_KEY` & `MCP_TOKEN` riêng).

### Bước 3: Cài Chrome Extension `Muse Auto Upload` (`v1.4.1`)
*(Tùy chọn — hoặc dùng trực tiếp Chrome sạch CDP trong tab `VIA & Proxy`.)*
1. Mở `chrome://extensions` trên Chrome đang đăng nhập Facebook → bật **Developer mode**.
2. Bấm **Load unpacked** → chọn thư mục `fb_reels_extension/` trong repo này.
3. Mở popup Extension → đặt tên Profile (VD: `VIA_01`) → bấm **Lưu & Kết nối**.

### Bước 4: Cấu hình tùy chọn
- **Shopee Affiliate:** Vào tab **Link Affiliate → Cài đặt mã Shopee** (hoặc nút **⚙** trên header) để nhập `Shopee Affiliate ID` (dùng `an_redir` ngay) hoặc `App ID / Secret` (Open API).
- **ChoCode / KaloData / Telegram / Proxy:** Nhập trực tiếp trên giao diện Web (mọi thông tin nhạy cảm nằm trong `data/` và đã được `.gitignore`).

---

## Cấu trúc thư mục chính
```text
MuseAgentReels/
├── server.py                  # FastAPI server + REST API + MCP /mcp + WebSocket Extension
├── install.bat                # Cài đặt 1-click trên Windows
├── run_muse_agent_studio.bat  # Khởi chạy Studio
├── requirements.txt           # Thư viện Python (kèm yt-dlp)
├── fb_reels_extension/        # Chrome Extension MV3 (v1.4.1) — quét, đăng bài, inbox, spy
├── core/
│   ├── reels_hub.py           # Local scheduler, scan preview 2 nguồn, CDP/Extension router
│   ├── fb_cdp_driver.py       # Điều khiển Chrome sạch trực tiếp qua CDP (không cần extension)
│   ├── fb_via_manager.py      # Quản lý đa VIA & kho proxy dân cư tách riêng
│   ├── proxy_forwarder.py     # Local auth proxy forwarder cho Chrome CDP
│   ├── link_engine.py         # Tracking link /r/{slug} & đổi link Shopee Affiliate
│   ├── product_crawler.py     # Bóc tách sản phẩm Shopee & TikTok Shop (SpaiAuto / ChoCode)
│   ├── video_clone.py         # Phân tích link video công khai (yt-dlp + ffmpeg)
│   ├── analytics_spy.py       # Analytics, Meta Ad Library, Anti-LOC (n-gram + dHash)
│   ├── fb_spy.py              # Spy Fanpage công khai (chỉ-đọc, chặn /groups/)
│   ├── inbox_groups.py        # Phân loại inbox VN, duyệt gửi 1 bấm, quản lý Group
│   ├── muse_tunnel.py         # Quản lý Cloudflare Tunnel độc lập
│   ├── agent_bridge.py        # Cầu nối chat 2 chiều giữa các AI Agent
│   ├── mcp_server.py          # MCP Server (66 công cụ, lọc SECRET_KEYS)
│   ├── orchestrator.py        # Điều phối tạo video Muse AI SLL
│   ├── muse_worker.py         # Worker đa tài khoản Muse AI
│   ├── post_processor.py      # Hậu kỳ FFmpeg 1080×1920
│   ├── store.py               # SQLite WAL
│   └── config.py              # Cấu hình hệ thống
├── scripts/                   # tunnel_daemon.py, bridge_cli.py, bridge_watch.py, guardian...
├── static/                    # Giao diện Web (HTML/CSS/JS)
├── templates/                 # Kho 16 Video Templates, phụ đề ASS, OOTD, workflows
├── assets/                    # Ảnh nhân vật KOC mẫu
└── tests/                     # Kiểm thử tự động
```

---

## Kiểm thử
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
