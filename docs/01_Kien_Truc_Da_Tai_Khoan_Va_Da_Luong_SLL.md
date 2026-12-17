# 01 — KIẾN TRÚC ĐĂNG NHẬP ĐA TÀI KHOẢN, QUẢN LÝ QUOTA & CHẠY ĐA LUỒNG SLL

Tài liệu này mô tả chi tiết cơ chế kỹ thuật để nạp, duy trì sống lâu dài và khai thác song song hàng chục tài khoản **Muse.ai** ở quy mô sản xuất video số lượng lớn (SLL), tổng hợp từ mã nguồn thực tế của `muse2api`, `muse_studio`, `muse_login_extension` và `ToolMuse (Hành Trình Studio)`.

---

## 1. Cấu Trúc Phiên Đăng Nhập (Session) Của Muse.ai

Một tài khoản Muse.ai hợp lệ được xác thực qua **4 HttpOnly Cookie cốt lõi** trên domain `.muse.ai` và `muse.ai`:

| Tên Cookie | Vai trò | Thời hạn tiêu chuẩn | Ghi chú vận hành |
| :--- | :--- | :--- | :--- |
| **`hatch_sess`** | Token phiên đăng nhập chính (Session ID) | ~30 ngày (tự gia hạn khi gọi `/api/session`) | Bắt buộc phải có; thiếu cookie này coi như chưa đăng nhập. |
| **`hatch_vml`** | Token gắn kết máy ảo làm việc (Workspace VM Lease) | **~48 giờ (`172800s`)** | **Quyết định tuổi thọ thực tế của phiên.** Cần được gia hạn định kỳ trước khi hết hạn để tránh phải đăng nhập lại. |
| **`hatch_native_auth_device`** | Định danh thiết bị xác thực tin cậy | ~30 ngày | Giúp giảm tần suất bị yêu cầu xác minh lại thiết bị/OTP. |
| **`hatch_gw`** | Cookie định tuyến cổng gateway | ~1 năm | Đảm bảo kết nối ổn định về cụm gateway của Meta/Muse. |

> **Lưu ý kỹ thuật về `expires_at` (từ `muse2api/store.py`):** Hệ thống tính hạn sống theo thứ tự ưu tiên: mốc hết hạn thực của `hatch_vml` → `expiry_anchor + 48 giờ` → `min(expires)` của 4 cookie lõi. Không bao giờ tự ý cộng thêm 48 giờ ảo khi kiểm tra mạng lỗi; chỉ cập nhật `expires_at` từ `Set-Cookie` thực tế do `GET https://muse.ai/api/session` trả về.

---

## 2. Cơ Chế Nạp & Đăng Nhập Sẵn Nhiều Tài Khoản SLL

Hệ thống hỗ trợ **3 phương thức nạp tài khoản**, phù hợp từ quy mô nhỏ (5–10 nick) đến SLL (50–200+ nick):

### Phương thức A — Auto-Login Hàng Loạt Qua CDP (Khuyên Dùng Cho SLL)
Triển khai dựa trên `muse_studio/core/auto_login.py` và `muse2api/tools/auto_login_muse.py`:
- **Định dạng đầu vào (mỗi dòng 1 tài khoản):**
  ```text
  email@domain.com|BASE32_2FA_SECRET
  email@domain.com|BASE32_2FA_SECRET|http://user:pass@ip:port
  email@domain.com|BASE32_2FA_SECRET|ip:port:user:pass
  ```
- **Luồng 7 bước tự động hoàn toàn:**
  1. **Tạo Chrome Profile độc lập:** Gán thư mục `data/chrome_profiles/profile_{account_id}` và cấp phát cổng CDP trống (`9520+`).
  2. **Kiểm tra Proxy (tùy chọn `enforce_us_ca=true`):** Gọi `http://ip-api.com/json` (dự phòng `ipinfo.io`) kiểm tra sống/chết, độ trễ và quốc gia (`US`/`CA`). Bật cổng `LocalProxyForwarder` nếu proxy có user/pass.
  3. **Khởi chạy Chrome cô lập:** Kèm cờ `--disable-blink-features=AutomationControlled`, tiêm script ẩn `navigator.webdriver`. Nếu profile đã còn `hatch_sess` hợp lệ trên trang chính → bỏ qua bước OTP/2FA.
  4. **Điền Email & Chụp mốc hòm thư:** Chụp danh sách ID email hiện có trước khi bấm tiếp tục (`email_submit_epoch = now - 5s`) để tránh đọc nhầm mã OTP cũ; điền email qua CDP `Input.insertText` và bấm `button[data-pel-click="login_contact_continue_click"]`.
  5. **Tự động nhận OTP Email đa nhà cung cấp (polling 2–2.5s, timeout 60s):**
     - Hòm thư `luuvan.site` (40+ domain như `animee.tokyo`, `n0ai.cloud`, `vibecoder.io.vn`...): gọi `GET https://luuvan.site/api/public/inbox?address=...` (dự phòng `/mailboxes/{email}/messages` kèm Bearer key).
     - Hòm thư `tuan89.site`: gọi `tuan89.site/api/temp-mail/inbox` (dự phòng `generator.email`).
     - Hòm thư `fviainboxes.com` (mặc định khác): gọi `GET https://fviainboxes.com/messages?username=...&domain=...` và đọc chi tiết `/message?...`.
     - Lọc mã 6 chữ số `\b(\d{6})\b` từ thư mới nhất sau `email_submit_epoch`, gõ từng phím qua `Input.dispatchKeyEvent`. Nếu gặp báo mã hết hạn → bấm *Resend code* và lấy mã mới.
  6. **Tự giải mã 2FA TOTP (RFC 6238):** Giải mã Base32 khóa bí mật, băm `HMAC-SHA1` theo khung thời gian 30 giây sinh mã 6 số, điền vào ô `Confirmation code` và bấm `button[data-pel-click="login_two_factor_submit_click"]`. *(Nếu gặp màn hình xác minh tương tác/checkpoint bảo mật, hệ thống tạm dừng và bật thông báo để người vận hành hoàn tất trực tiếp trên cửa sổ Chrome của profile đó).*
  7. **Thu hoạch HttpOnly Cookie & Đồng bộ Pool:** Đọc `Storage.getCookies` qua CDP Browser target; nếu có `hatch_sess` nhưng chưa có `hatch_vml`, thực thi `fetch('/api/session', {credentials: 'include'})` trong trang cho đến khi đủ 4 cookie lõi, sau đó lưu vào cơ sở dữ liệu tài khoản.

### Phương thức B — Mở Chrome Thủ Công Có Proxy & Sync Cookie 1 Chạm
Dựa trên `muse_studio/core/manual_chrome.py`:
- Mở cửa sổ Chrome thực tương ứng đúng `profile_{account_id}` và đúng proxy đã gán (tự tạo tệp `Mo_Chrome_Thu_Cong.bat` trong thư mục profile).
- Người dùng đăng nhập thủ công hoặc xử lý xác minh bảo mật khi cần, sau đó gọi `POST /api/v1/accounts/{id}/sync-chrome-cookie` để trích toàn bộ `HttpOnly` cookie qua CDP `Storage.getCookies` vào Pool.

### Phương thức C — Nhập Cookie Hàng Loạt Qua Extension / API JSON
- Dùng `muse_login_extension` (hoặc `muse2api/extension`) bấm 1 chạm trên trình duyệt đang đăng nhập `muse.ai` để copy JSON 4 cookie hoặc gửi trực tiếp lên `POST /api/v1/accounts/import-cookies`.
- Hỗ trợ nhận đồng thời 4 định dạng: Dict JSON `{name: value}`, mảng EditThisCookie, chuỗi Cookie header `k1=v1; k2=v2`, hoặc danh sách nhiều dòng `label | k1=v1; k2=v2`.

---

## 3. Cô Lập Proxy Cho Từng Tài Khoản (`LocalProxyForwarder`)

Khi chạy nhiều tài khoản Muse cùng lúc, **không dùng chung 1 IP cho quá nhiều tài khoản** để tránh bị giới hạn lưu lượng (HTTP `429` / `403`) và tránh Chrome bật cửa sổ hỏi mật khẩu proxy.

- **Cơ chế `LocalProxyForwarder` (từ `muse_studio/core/proxy_forwarder.py`):**
  - Mỗi proxy có xác thực (`http://user:pass@ip:port`) được ánh xạ sang một cổng TCP cục bộ cố định trên máy chủ: `local_port = upstream_port + 10000` (nếu `< 55000`, ngược lại để hệ điều hành cấp cổng rảnh).
  - Forwarder lắng nghe `127.0.0.1:{local_port}`, tự động gắn header `Proxy-Authorization: Basic <base64>` cho cả gói `HTTP` lẫn tunnel `HTTPS CONNECT` và chuyển tiếp luồng 2 chiều (buffer 64 KB).
  - Chrome chỉ cần tham số `--proxy-server=http://127.0.0.1:{local_port}` → **không cần cài extension MV2/MV3 proxy**, không hiện hộp thoại đăng nhập, không rò rỉ IP thật.
- **Tự động phân bổ Proxy:** API `POST /api/v1/accounts/auto-assign-proxies` gán đều vòng tròn (round-robin) danh sách proxy còn sống (`US`/`CA`) cho toàn bộ tài khoản, ghi nhận `assigned_count` (khuyến nghị **1–3 tài khoản / 1 proxy sạch**).

---

## 4. Kiến Trúc Chạy Đa Luồng SLL — So Sánh 2 Mô Hình & Thiết Kế Đích

Kinh nghiệm thực chiến từ `muse2api` và `ToolMuse (Hành Trình Studio)` chỉ ra sự khác biệt rất lớn về thông lượng:

| Tiêu chí | Mô hình A: 1 Chromium dùng chung (`muse2api` mặc định) | Mô hình B: Multi-Profile Worker Pool (`HanhTrinhStudio` + Proxy) — **Khuyên dùng SLL** |
| :--- | :--- | :--- |
| **Cách cô lập tài khoản** | 1 tiến trình Chromium + `Target.createBrowserContext` (tab ẩn danh) | **Mỗi tài khoản 1 tiến trình Chromium độc lập** (`--user-data-dir=profiles/acc_N`, chạy offscreen) |
| **Proxy riêng từng tài khoản** | Khó gán proxy khác nhau cho từng context trong 1 tiến trình Chrome | **Gán 100% proxy riêng** qua `--proxy-server=http://127.0.0.1:{local_port}` cho từng tài khoản |
| **Luồng đồng thời thực tế** | 2–4 luồng (trên `muse_studio` phải khoá `Semaphore(2)` để tránh nghẽn) | **3–5 luồng/tài khoản** (tạo nhiều chat thread độc lập trên cùng 1 acc). Đã kiểm chứng thực tế: **10 tài khoản đạt đỉnh 25 luồng song song, 0 lỗi** |
| **Mức tiêu thụ RAM** | Thấp (~0.6–1.2 GB) | Trung bình (~250–400 MB/profile đang hoạt động; **tự đóng trình duyệt sau 10 phút rảnh** để trả RAM) |
| **Phù hợp với** | Máy cấu hình thấp (8 GB RAM), dưới 20 video/ngày | **Sản xuất SLL (50–500+ video/ngày)**, máy 16–64 GB RAM |

### Công thức ước tính sản lượng SLL (dựa trên thông số đo thực tế)
- **Hạn mức trung bình 1 tài khoản Muse:** ~**200 clip / 24 giờ** (tương đương ~50–65 video 3 cảnh 10s, hoặc ~40–50 video 4 cảnh 10s).
- **Thời gian sinh trung bình:**
  - Ảnh tham chiếu 2K (`muse-image`): ~20–45 giây/ảnh.
  - Clip video 10s (`muse-video`, `1248×704` hoặc `704×1248`, 24fps): ~60–110 giây/clip.
- **Công suất ước tính theo quy mô Pool (mỗi video = 1 ảnh Anchor + 3 clip 10s):**
  - **5 tài khoản (15 luồng):** ~150–250 video/ngày (~12–18 video/giờ).
  - **10 tài khoản (25–30 luồng):** ~350–500 video/ngày (~25–35 video/giờ).
  - **20 tài khoản (50 luồng, RAM ≥ 32 GB):** ~700–1.000 video/ngày.

---

## 5. Bộ Lập Lịch Thông Minh, Tự Gia Hạn & Chống Lỗi Hàng Loạt

Để AI Agent có thể đẩy 50–100 video cùng lúc và hệ thống tự chạy đến khi hoàn tất không treo giữa chừng, tầng điều phối (Scheduler) áp dụng **6 cơ chế bắt buộc**:

### 5.1 Quản lý Hàng Chờ & Khóa Tranh Chấp (`AccountPoolManager`)
- Mỗi tài khoản có cấu hình `max_img_threads` (mặc định `3–5`) và `max_vid_threads` (mặc định `3–5`), kèm tổng giới hạn toàn máy `global_max_concurrency` tự giảm khi RAM trống < 2 GB.
- **Warm-Tab Affinity + LRU:** Ưu tiên giữ các tác vụ thuộc cùng phiên làm việc gần nhất (dưới 15 lượt) để tái sử dụng kết nối nóng (2–3 giây đầu), sau đó luân chuyển theo chiến lược **LRU (ít dùng gần đây nhất & còn nhiều % quota nhất)** để tiêu hao đều tất cả tài khoản.
- **Tự thu hồi tài nguyên:** Tài khoản không có việc trong 10 phút → tự động đóng tiến trình Chrome của profile đó.

### 5.2 Vòng Lặp Keepalive 15 Phút & Đánh Thức VM
Dựa trên `muse2api/app.py` (`_keepalive_loop`) và `engine.py` (`renew_session_http`):
- Chạy ngầm mỗi **900 giây (15 phút)** cho mọi tài khoản có hạn `expires_at - now < 36h`, chưa check quá 15 phút, hoặc trạng thái chưa xác nhận:
  1. Gửi `GET https://muse.ai/api/session` (tắt `allow_redirects`, đi qua proxy của chính tài khoản đó).
  2. Kiểm tra phản hồi JSON `HTTP 200` có `"status": "assigned"` → hợp nhất `Set-Cookie` mới (`hatch_vml` +48h, `hatch_sess` +30d, `hatch_gw` +1y).
  3. Nếu trả về `vm_id` và `vm_state != "DISABLED"` → gửi `POST https://muse.ai/api/hatch/vm/wake` (`{"vm_id", "retry_count": 0, "connect_attempt_id": "<uuid4>"}`) để giữ VM luôn thức.

### 5.3 Phân Loại Lỗi Chuẩn & Failover 0 Giây
Không bao giờ đánh dấu hỏng tài khoản oan do lỗi mạng tạm thời:

| Tín hiệu lỗi từ Muse / HTTP | Phân loại | Hành động của Scheduler |
| :--- | :--- | :--- |
| `/api/session` trả **`HTTP 401`** hoặc DOM chuyển về trang `Log in` / `Sign in` | **Cookie hết hạn / Auth hỏng** | Đánh dấu `ok = false`, đóng profile, **chuyển việc sang tài khoản dự phòng ngay lập tức**, kích hoạt cảnh báo hoặc auto-relogin. |
| `/api/session` trả **`HTTP 403`** | **Chặn IP / Vùng / Proxy** | **KHÔNG đánh dấu hỏng cookie.** Giữ nguyên `ok`, ghi log lỗi proxy/egress, chuyển task sang tài khoản có proxy khác. |
| **`HTTP 429`**, **`5xx`**, Timeout, hoặc `Connecting...` quá hạn | **Quá tải tạm thời** | **KHÔNG ghi đè `ok` hay cookie.** Cho tài khoản nghỉ ngắn (`cooldown 60–120s`), failover task sang tài khoản khác. |
| Nội dung trang có `out of credits` / `额度不足` / `达到上限` / `token limit` | **Hết hạn mức (Quota)** | Đặt `vid_rest_until` / `img_rest_until` tới mốc reset quota tuần/ngày, failover ngay sang tài khoản còn quota. |
| Muse trả lời chữ thay vì tạo ảnh/video hoặc từ chối (`SCENE_REFUSED`) | **Lỗi prompt / Bộ lọc an toàn** | Tự động nhắc lại trong chat (tối đa 2 lần) hoặc kích hoạt 1 lượt `SAFE EQUIVALENT RETRY` (lược bỏ từ nhạy cảm), nếu vẫn lỗi báo trạng thái `scene_failed` cho AI Agent chỉnh prompt. |
| Video trả về chỉ là ảnh poster tĩnh (không có `<video>`/`.mp4`) | **Lỗi bắt nhầm media** | Từ chối nhận tệp ảnh cho tác vụ video (`anti-poster-spoofing`), tự thử lại trên chat thread mới. |

### 5.4 Chạy Đua Đuôi Lô (`Tail-Racing`) — Tăng Tốc Gấp 2× Cuối Lô
Kế thừa trực tiếp từ `ToolMuse (Hành Trình Studio)`:
- Khi một lô SLL chỉ còn ít phân cảnh cuối (ví dụ còn ≤ 8 clip) trong khi Pool còn nhiều luồng rảnh trên các tài khoản khác, Scheduler tự động phát **bản sao dự phòng chạy đua** trên các tài khoản rảnh.
- Tài khoản nào trả về clip hợp lệ trước → nhận kết quả ngay và gửi lệnh dừng (`MUSE_STOP_GENERATION`) hủy toàn bộ bản sao đang chạy chậm.

### 5.5 Kiểm Duyệt Chất Lượng Tự Động (QC & Auto-Retry)
- **Chế độ nhanh (Affiliate SLL tiêu chuẩn):** Sinh 1 ảnh Anchor + 1 clip/phân cảnh, tự động kiểm tra: tệp MP4 mở được qua `ffprobe`, đúng tỉ lệ khung hình (`|log(actual/expected)| <= 0.09`), thời lượng đạt ngưỡng (`>= 5s` hoặc `>= 8s`), không bị đứng hình; lỗi thì thử lại tối đa 2 lần (`clip_tries=2`).
- **Chế độ kỹ (Hero Campaign / Phim chất lượng cao):** Sinh **3 ứng viên ảnh/cảnh** (`img_candidates=3`) để AI chấm chọn bản đúng sản phẩm/nhân vật nhất trước khi đưa vào quay clip 10s, giảm tỷ lệ hỏng clip ở bước sau.

### 5.6 Bền Vững Khi Mất Điện / Khởi Động Lại
- Mọi trạng thái Job, đường dẫn ảnh tham chiếu, từng phân cảnh đã hoàn thành (`scene_01.mp4`..`scene_N.mp4`) và file tạm render đều lưu bền vững trong SQLite / JSON trên đĩa.
- Nếu máy khởi động lại giữa lô 100 video, chỉ các phân cảnh chưa xong mới chạy tiếp; các cảnh đã đạt được tái sử dụng **100% không tốn lại lượt Muse**.
