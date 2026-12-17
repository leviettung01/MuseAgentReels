# 05 — ĐẶC TẢ GIAO DIỆN QUẢN TRỊ TỐI GIẢN (MINIMALIST ADMIN UI)

> **Triết lý thiết kế:** Công việc tạo video, viết kịch bản, chọn template và chạy lô SLL được giao chủ yếu cho **AI Agent điều khiển qua API / MCP**. Do đó, giao diện Web Local (`http://127.0.0.1:18620`) **không nhồi nhét form chỉnh sửa thủ công phức tạp** — chỉ cần bố cục **sạch, dễ nhìn, 1 thanh điều hướng trái gồm 7 mục**, tập trung vào 3 việc: **(1) Nạp sẵn tài nguyên nền (Acc/Proxy/Nhân vật/Template)**, **(2) Giám sát tiến độ chạy SLL của AI Agent theo thời gian thực**, và **(3) Can thiệp nhanh 1 chạm khi có ngoại lệ**.

---

## 1. Bố Cục Tổng Thể (Clean Sidebar Layout)

```text
+-----------------------+---------------------------------------------------------------+
|  MUSE AI AGENT STUDIO |  [● API: ON :18620]  [● MCP: ON]  [Acc Sống: 10/12]  [25 Luồng] |
+-----------------------+---------------------------------------------------------------+
| 1. Tổng Quan          |                                                               |
| 2. Tài Khoản & Proxy  |                  VÙNG HIỂN THỊ CHÍNH                          |
| 3. Nhân Vật (KOC)     |   - Thẻ chỉ số gọn (4 KPI tối đa/hàng)                        |
| 4. Sản Phẩm & Crawl   |   - Bảng dữ liệu có lọc nhanh & nút thao tác 1 chạm           |
| 5. Kho Template       |   - Panel Nhật ký thời gian thực (WebSocket /ws/logs) có thể  |
| 6. Hàng Chờ SLL (Live)|     thu gọn ở cạnh dưới                                       |
| 7. API & AI Agent     |                                                               |
+-----------------------+---------------------------------------------------------------+
```

---

## 2. Danh Mục Chức Năng Theo 7 Màn Hình

### Màn hình 1 — Tổng Quan Hệ Thống (Dashboard)
- **4 thẻ KPI tổng quan:** Số tài khoản Muse đang sống / tổng số; Số luồng đang chạy / giới hạn tối đa; Số video hoàn tất trong ngày; Dung lượng ổ trống & bộ mã hóa đang dùng (NVIDIA NVENC / AMD AMF / CPU).
- **Trạng thái dịch vụ lõi:** Đèn báo sống/chết của Muse Pool, Proxy Forwarder, FFmpeg, MCP Server.
- **Nút hành động nhanh:** `Gia hạn toàn bộ Cookie (Keepalive)`, `Kiểm tra Quota toàn Pool`, `Tạm dừng toàn bộ hàng chờ`, `Mở thư mục xuất Video`.

### Màn hình 2 — Quản Lý Tài Khoản Muse & Proxy Pool
- **Tab Tài khoản Muse:**
  - Nhập hàng loạt nhiều tài khoản (`mail|2fa` hoặc `mail|2fa|proxy`) và bấm **Auto-Login Hàng Loạt** (hiện thanh tiến trình 4 bước: `Email → OTP → 2FA → Cookie`).
  - Nhập hàng loạt từ Cookie JSON / Extension 1 chạm.
  - Bảng tài khoản hiển thị gọn: `Tên/Email`, `Trạng thái` (Sống / Nghỉ Quota / Hết hạn Cookie / Lỗi Proxy), `% Quota tuần & giờ reset`, `Hạn hatch_vml còn lại`, `Proxy đang gán`, `Số luồng đang chạy`.
  - Thao tác nhanh trên từng dòng: `Bật/Tắt`, `Mở Chrome thủ công` (có sẵn proxy + cookie để xử lý xác minh), `Sync Cookie từ Chrome`, `Test phiên`, `Reset Profile`, `Xóa`.
- **Tab Proxy Pool:**
  - Nhập danh sách proxy SLL (`ip:port:user:pass`, `http://...`, `socks5://...`).
  - Nút **Test toàn bộ Proxy** (hiện độ trễ ms + quốc gia `US`/`CA` + trạng thái cổng `LocalProxyForwarder`).
  - Nút **Gán Proxy tự động** (chia đều proxy sống cho tất cả tài khoản).

### Màn hình 3 — Kho Nhân Vật (KOC) & Ảnh Tham Chiếu
- **Danh sách thẻ Nhân vật:** Hiện ảnh đại diện, `character_id` (ví dụ `nv1`, `nv5`, `nv8`), giới tính, mô tả nhận diện ngắn và giọng đọc mặc định (`voice_id`).
- **Tạo / Sửa Nhân vật:** Tải lên ảnh có sẵn hoặc bấm **Tạo Character Sheet 2K bằng Muse** (chọn 1 trong 7 mẫu bảng 6 góc / lookbook / 3D).
- **Sao chép nhanh `character_id`:** 1 chạm để dán vào câu lệnh giao việc cho AI Agent.

### Màn hình 4 — Kho Sản Phẩm & Bộ Crawl Theo Product ID
- **Ô Crawl nhanh:** Dán 1 hoặc nhiều `Product ID` / link TikTok Shop (mỗi dòng 1 link) → chọn phương thức (`Auto` / `SPAI Auto` / `Chrome CDP`) → bấm **Lấy Thông Tin & Ảnh**.
- **Danh sách Sản phẩm đã lưu:** Hiện ảnh đại diện, `product_id`, tên sản phẩm, giá, số lượng ảnh đã tải (`prod_1..N.jpg`).
- **Trình duyệt nhanh sản phẩm:** Xem `info.json`, tick chọn/loại bỏ ảnh lỗi (ví dụ loại ảnh chứa mặt người cho ngành TPCN), sao chép `product_id` cho AI Agent.

### Màn hình 5 — Kho Template & Cấu Hình Hậu Kỳ
- **5 tab con gọn gàng (chỉ duyệt & tinh chỉnh cấu hình):**
  1. **Video Template (`#001`–`#007` + Role Skill):** Xem thông số mặc định (số cảnh × 10s, tỷ lệ, bố cục slide), xem video demo, xem/sửa trực tiếp `ROLE_SKILL.md` và `template_config.json`, tạo template mới (`#008+`).
  2. **Phụ đề Karaoke ASS (`SUB-001`–`SUB-016`):** Xem mẫu hiển thị trực quan 16 kiểu chữ & 7 hiệu ứng, chọn mẫu mặc định theo ngành hàng.
  3. **Character Sheet (7 mẫu):** Xem cấu trúc khung lưới & prompt gốc.
  4. **Thumbnail (24 mẫu & 16 AI Styles):** Xem bố cục theo 9 ngành hàng.
  5. **Thời trang OOTD (252 mẫu `FVT_001`–`FVT_252`):** Tìm kiếm & lọc theo 7 phong cách.

### Màn hình 6 — Hàng Chờ Sản Xuất SLL (Live Queue & Scene Inspector)
- **Bộ lọc nhanh:** `Tất cả` | `Đang chạy` | `Đang chờ` | `Hoàn tất` | `Có lỗi` + lọc theo lô (`batch_id`) hoặc sản phẩm (`product_id`).
- **Bảng Job do AI Agent gửi vào:** Hiện `job_id`, sản phẩm, template, trạng thái từng bước (`Crawl` → `Anchor` → `Clip 1/3..3/3` → `FFmpeg`), tài khoản đang xử lý, thời gian đã chạy.
- **Chi tiết 1 Job (Drawer trượt bên phải):**
  - Xem ảnh Anchor 2K + phát trực tiếp từng clip phân cảnh 10s và video Final 1080p.
  - Nút **Quay lại 1 phân cảnh lỗi (`Retry Scene`)** mà không bỏ các cảnh đã đạt.
  - Nút **⚡ Remux Sub / Slide (2s):** đổi mẫu `SUB-xxx`, bật/tắt/đổi vị trí slide ảnh sản phẩm góc màn hình hoặc sửa chính tả phụ đề rồi xuất lại ngay.
- **Khung Nhật ký Real-Time (WebSocket `/ws/logs`):** Lọc log theo cấp độ (`INFO` / `WARN` / `ERROR`), tự cuộn, có nút tải log.

### Màn hình 7 — Cấu Hình API, Đa Luồng & Kết Nối AI Agent
- **Cấu hình API & MCP:**
  - Hiển thị `Base URL` (`http://127.0.0.1:18620`), `API Key` (ẩn mặc định, có nút `Hiện` / `Copy` / `Xoay vòng Key mới`).
  - Công tắc bật/tắt **MCP Server (`/mcp`)** và danh sách nhật ký gọi API gần nhất từ AI Agent (`mcp_audit.jsonl`).
  - **Nút Copy Config 1 chạm:** Xuất sẵn đoạn JSON/TOML cấu hình kết nối MCP cho **Antigravity, Claude Code, Claude Desktop, Cursor, Codex**.
- **Cấu hình Hiệu năng SLL:**
  - Số luồng tối đa/tài khoản (`img_threads`, `vid_threads`), tổng luồng toàn máy (`global_max_concurrency`), bật/tắt **Tail-Racing (`chạy đua cuối lô`)**, số lượt retry tự động (`clip_max_retries`), chu kỳ Keepalive (`15 phút`).
  - Chọn bộ mã hóa FFmpeg (`Tự động GPU → CPU`, `NVENC`, `AMF`, `CPU`), thư mục lưu video xuất và nút **Dọn tệp tạm (`.dungdo_*` / cache cũ)**.
