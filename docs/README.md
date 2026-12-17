# BỘ TÀI LIỆU KIẾN TRÚC & VẬN HÀNH HỆ THỐNG SẢN XUẤT VIDEO SLL BẰNG MUSE AI (AGENT-FIRST)

> **Mục tiêu:** Tổng hợp toàn bộ năng lực của hệ sinh thái công cụ **Muse AI** (`muse2api`, `muse_studio`, `ToolMuse / Hành Trình Studio`, `muse_login_extension`, `museflow`) kết hợp với **hệ thống Template kịch bản & hậu kỳ từ repo `Skill-Video-Veo`** (chuyển đổi hoàn toàn từ luồng Veo 3 / Google Flow sang luồng Muse AI) để xây dựng và vận hành một hệ thống **tạo video số lượng lớn (SLL), đa tài khoản, đa luồng, giao việc chính qua AI Agent bằng API**.

---

## 1. Danh Mục Bộ Tài Liệu

| Tài liệu | Nội dung trọng tâm | Đối tượng sử dụng |
| :--- | :--- | :--- |
| **[README.md](./README.md)** *(tệp hiện tại)* | Tổng quan hệ sinh thái công cụ Muse AI hiện có, so sánh năng lực và kiến trúc hợp nhất hướng AI Agent. | Chủ hệ thống, Kỹ sư kiến trúc |
| **[01 — Kiến Trúc Đa Tài Khoản & Đa Luồng SLL](./01_Kien_Truc_Da_Tai_Khoan_Va_Da_Luong_SLL.md)** | Quản lý pool nhiều tài khoản Muse, 4 cookie lõi, tự động đăng nhập (Email OTP + 2FA TOTP), Proxy Forwarder, gia hạn phiên 48h, chạy song song 25+ luồng, Tail-Racing & QC tự động. | Dev Backend, Vận hành SLL |
| **[02 — Đặc Tả API Điều Khiển Cho AI Agent](./02_Dac_Ta_API_Dieu_Khien_Cho_AI_Agent.md)** | Đặc tả REST API & MCP (`JSON-RPC 2.0`) đầy đủ giúp một AI Agent bên ngoài điều khiển toàn trình: tài khoản, crawl sản phẩm, nhân vật, template, gọi Muse, batch SLL và hậu kỳ. | Dev API, AI Agent Integrator |
| **[03 — Thư Viện Template Video Chuyển Đổi Sang Muse AI](./03_Thu_Vien_Template_Video_Chuyen_Doi_Sang_Muse_AI.md)** | Chuyển đổi trọn bộ 7 Template chính (`#001`–`#007`), 9 Role Skill mở rộng, 7 Character Sheet, 16 Phụ đề Karaoke ASS, 24 Thumbnail, 252 mẫu OOTD & 12 Workflow từ `Skill-Video-Veo` sang chuẩn Muse AI (10s/cảnh, ảnh tham chiếu). | Content Director, AI Agent |
| **[04 — Pipeline Tự Động Hóa Toàn Trình & Hậu Kỳ FFmpeg](./04_Pipeline_San_Xuat_Tu_Dong_Va_Hau_Ky_FFmpeg.md)** | Luồng kỹ thuật từ `Product ID` → Crawl web lấy ảnh & thông tin → Ghép ảnh tham chiếu KOC + SP → Sinh chuỗi clip 10s trên Muse → Nối clip, Upscale 1080p, đốt phụ đề ASS, slide ảnh SP góc màn hình & Remux nhanh 2 giây. | Dev Pipeline, Media Engineer |
| **[05 — Đặc Tả Giao Diện Quản Trị Tối Giản](./05_Dac_Ta_Giao_Dien_Quan_Tri_Toi_Gian.md)** | Liệt kê gọn, dễ nhìn 7 phân hệ chức năng cho giao diện Web UI quản trị nền (tài khoản, proxy, nhân vật, sản phẩm, template, hàng chờ SLL, khóa API/MCP) phục vụ giám sát khi AI Agent chạy chính. | UI/UX, Chủ hệ thống |
| **[06 — Playbook Tác Chiến Cho AI Agent Điều Phối](./06_Playbook_Van_Hanh_Cho_AI_Agent.md)** | Tài liệu hướng dẫn chuẩn (`SKILL` / Runbook) nạp thẳng cho AI Agent điều khiển (Antigravity, Claude Code, Codex, Cursor...) kèm JSON payload mẫu chạy SLL và quy tắc kiểm duyệt/xử lý lỗi. | AI Agent điều phối |

---

## 2. Bản Đồ Hệ Sinh Thái Công Cụ Muse AI Hiện Có Trong Workspace

Qua khảo sát mã nguồn và dữ liệu thực tế tại `d:\Muse AI\`, hệ sinh thái hiện tại gồm **5 công cụ bổ trợ lẫn nhau** cùng các gói skill rời:

| Công cụ / Thư mục | Vai trò cốt lõi | Cơ chế kết nối Muse.ai | Điểm mạnh nổi bật cần kế thừa | Giới hạn khi chạy SLL |
| :--- | :--- | :--- | :--- | :--- |
| **`muse2api`** (`:18610`) | Backend API tương thích chuẩn OpenAI (`/v1/chat/completions`, `/v1/responses`, `/v1/images/*`, `/v1/videos`) | 1 tiến trình Headless Chromium dùng `Target.createBrowserContext` qua CDP (`:19210`) | Chuẩn hoá REST API, `Idempotency-Key`, hàng đợi ảnh bất đồng bộ (`/v1/images/tasks`), tự gia hạn cookie 48h (`/api/session`) + đánh thức VM (`/api/hatch/vm/wake`), quản lý pool tài khoản & failover. | Dùng chung 1 tiến trình Chromium; mặc định `MUSE2API_CONCURRENCY=2` và thiếu proxy riêng cho từng context. |
| **`muse_studio`** (`:18620`) | Web Studio sản xuất Video Affiliate & Kho Template (75 route FastAPI) | Gọi `muse2api` (`:18610`) làm tầng AI + tự vận hành Chrome cho đăng nhập/proxy | Đã tích hợp **Local Proxy Forwarder** (`127.0.0.1:<port+10000>`), Auto-Login đa nhà cung cấp OTP + TOTP, quản lý KOC/Character, kho Template (`#001`–`#005`, 252 OOTD, 16 ASS Sub, 24 Thumb), FFmpeg nối cảnh + đốt sub + thẻ ảnh SP góc trái + **Remux 2 giây**. | Tầng `task_runner` đang khoá `_backend_sem = Semaphore(2)` theo `muse2api`; crawler sản phẩm hiện chỉ đọc `og:image`/`og:title` sơ bộ; chưa có API chuẩn cho AI Agent bên ngoài + MCP. |
| **`ToolMuse` (`HanhTrinhStudio-1.3.0.exe`)** | Studio làm phim tài liệu du lịch 4K đa tài khoản (SQLite + FastAPI `:8863`) | **Mỗi tài khoản 1 Chrome Profile độc lập** (`data/profiles/acc_N`, chạy offscreen) | Đã kiểm chứng thực tế trên máy: **10 tài khoản × 5 luồng/tài khoản → đỉnh 25 luồng song song (0 lỗi)**; có **Tail-Racing (`chạy đua`)** ở các cảnh cuối; chọn ảnh 3 phiên bản (`3-candidate judging`); QC tự quay lại clip 2 lần; cân màu + 3D LUT + nén GPU (`h264_amf`/`nvenc`) + Real-ESRGAN AI; chịu mất điện (`.dungdo_*`). | Thiết kế chuyên biệt cho phim tài liệu dọc theo file voice dài, chưa phục vụ luồng Product ID Affiliate / Template thương mại / API điều khiển ngoài. |
| **`muse_login_extension`** | Tiện ích Chrome/Edge MV3 hỗ trợ đăng nhập & lấy Cookie | DOM automation + `chrome.cookies.getAll` (`HttpOnly`) | Tự điền email, lấy OTP `fviainboxes.com` / `luuvan.site`, giải mã 2FA TOTP (RFC 6238 Web Crypto), xuất JSON 4 cookie lõi 1 chạm (hỗ trợ cả đơn lẻ và hàng loạt). | Chạy tuần tự trên 1 cửa sổ trình duyệt, phục vụ khâu nạp tài khoản ban đầu. |
| **`museflow` (26Flow)** | Tiện ích Chrome Node Canvas + Timeline Editor (FFmpeg WASM) | Content-script DOM Bridge trực tiếp lên tab `muse.ai` | Cơ chế **Continuity Lock (nối khung hình cuối)** trích xuất `endFrame` của clip trước làm ảnh tham chiếu đầu cảnh sau; mẫu kịch bản 5 khối khóa (`[STYLE/CHAR/SET LOCK]`, `[VIDEO SUFFIX]`, `[NEGATIVE]`). | Phụ thuộc 1 tab trình duyệt đang mở, không chạy đa tài khoản SLL, không có API điều khiển. |

---

## 3. Kiến Trúc Hợp Nhất Đích: Muse AI Agent Video Studio

Để giải quyết trọn vẹn bài toán **chạy SLL đa tài khoản, đa luồng, giao việc qua AI Agent, tuân thủ đầy đủ template từ `Skill-Video-Veo` nhưng chạy thuần trên luồng Muse AI**, kiến trúc đích hợp nhất thế mạnh của cả 5 công cụ theo mô hình **4 tầng tách biệt**:

```mermaid
flowchart TB
    subgraph L1["Tầng 1 — Bộ Não Điều Phối (AI Agent Bên Ngoài)"]
        AG["AI Agent (Antigravity / Claude Code / Codex / Cursor / n8n)"]
        UI["Admin Web UI Tối Giản (Giám sát, Nạp Acc/Proxy, Duyệt Template)"]
    end

    subgraph L2["Tầng 2 — Control Plane API & MCP Gateway"]
        API["Unified REST API (:18620/api/v1/*) + Auth Bearer + Idempotency"]
        MCP["MCP Server (:18620/mcp — JSON-RPC 2.0)"]
        CRW["Product Crawler Service (Product ID → TikTok PDP / SPAI Auto / Chrome CDP)"]
        TPL["Template & Role Skill Registry (#001–#007, 16 Sub, 7 Sheet, 252 OOTD)"]
    end

    subgraph L3["Tầng 3 — Muse Multi-Account Execution Pool (Chạy SLL Đa Luồng)"]
        SCH["Smart Scheduler (Account Pool + Quota Tracker + Tail-Racing + Auto-Failover)"]
        PRX["Local Proxy Forwarder Pool (127.0.0.1:10000+ · US/CA)"]
        W1["Chrome Profile Acc #1 (3-5 luồng)"]
        W2["Chrome Profile Acc #2 (3-5 luồng)"]
        WN["Chrome Profile Acc #N (3-5 luồng)"]
        KA["Keepalive Daemon (15 phút: /api/session + /api/hatch/vm/wake)"]
    end

    subgraph L4["Tầng 4 — Media Engine & Hậu Kỳ FFmpeg"]
        QC["Media Validator & Auto-Retry (Kiểm tra tỉ lệ, không lời thừa, QC 2 lần)"]
        FF["FFmpeg Post-Production (Concat Filter + Upscale 1080p + Corner Slide + ASS Sub + Audio Mix)"]
        RMX["Fast Remux 2s (Đổi Sub / Slide / BGM không tốn lượt Muse)"]
    end

    AG -->|"REST JSON / MCP Tool Call"| API
    AG -->|"MCP"| MCP
    UI --> API
    API --> CRW
    API --> TPL
    API --> SCH
    MCP --> API
    SCH --> PRX
    PRX --> W1
    PRX --> W2
    PRX --> WN
    KA -.->|"Gia hạn hatch_vml 48h"| SCH
    W1 & W2 & WN -->|"Ảnh 2K + Clip Muse 10s"| QC
    QC -->|"Đạt chuẩn"| FF
    QC -.->|"Lỗi / Từ chối"| SCH
    FF --> RMX
```

### Nguyên tắc thiết kế cốt lõi
1. **AI Agent là bộ não, Tool là cánh tay thực thi SLL:** AI Agent đọc `info.json` + ảnh sản phẩm thật + `ROLE_SKILL.md` của template, soạn kịch bản và prompt chuẩn xác, sau đó gọi 1–2 API để đẩy cả lô hàng chục/hàng trăm video vào hàng chờ đa tài khoản.
2. **Tách biệt hoàn toàn khâu sinh tài nguyên (Muse AI) và khâu hậu kỳ (FFmpeg):** Mọi phân cảnh 10s sinh từ Muse đều giữ khung hình sạch (không đốt chữ, không phụ đề AI, không logo giả). Toàn bộ phụ đề Karaoke ASS, ảnh sản phẩm dạng slide góc màn hình, thẻ bình luận, nhạc nền và upscale 1080p được dựng bằng FFmpeg — giúp sửa sub/slide chỉ mất **2 giây (Fast Remux)** mà không tốn thêm bất kỳ credit Muse nào.
3. **Cô lập tuyệt đối ở cấp tài khoản + proxy:** Mỗi tài khoản Muse vận hành trên một thư mục Chrome Profile riêng và một cổng `LocalProxyForwarder` riêng (khắc phục điểm nghẽn 2 luồng của 1 Chromium chia sẻ trong `muse2api`), cho phép mở rộng tuyến tính từ 5 đến 50+ tài khoản.
