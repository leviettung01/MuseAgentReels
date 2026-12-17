---
name: research-san-pham-tiktok-api
description: "Research Sản Phẩm TikTok API — Unified 2-platform TikTok & TikTok Shop research skill combining KaloData (KaloPilot AI market analytics, 7d/30d sales, price tiers, order-to-video ratio, ad ROAS) and ChoCode TikTok App API (145 real-time endpoints: product PDP/SKUs, affiliate commissions, 117KB buyer reviews, creator profiles/videos/showcase, live rooms, and no-watermark MP4 video downloads). Trigger whenever the user asks to research TikTok products, analyze shops/creators/videos/ads, download TikTok videos without watermark, or mentions 'research sản phẩm tiktok api', KaloData, KaloPilot, or ChoCode."
---

# Research Sản Phẩm TikTok API (KaloData + ChoCode 2-Platform Suite)

Skill hợp nhất sử dụng đồng thời **2 nền tảng dữ liệu TikTok & TikTok Shop**:
1. **KaloData (`kalodata.com` / KaloPilot AI)**: Phân tích thị trường vĩ mô, lọc sản phẩm tiềm năng theo ngành hàng & phân khúc giá, doanh số/lượt bán 7 ngày (`last7Day`) hoặc 30 ngày (`last30Day`), tỷ lệ chuyển đổi `Đơn hàng / Video gắn giỏ`, tín hiệu chạy quảng cáo (Ads ROAS) và trích xuất kịch bản video.
2. **ChoCode TikTok App API (`https://tiktok-app.chocode.com.vn` — 145 endpoints)**: Truy xuất dữ liệu thời gian thực trực tiếp từ TikTok Mobile App (ký bảo mật `X-Argus`, `X-Gorgon`, `X-Ladon`, `TicketGuard`): chi tiết PDP & biến thể SKU, tỷ lệ hoa hồng Affiliate thực tế, đánh giá khách hàng kèm ảnh chụp, quét kênh/video gắn giỏ của KOL/Creator, phòng Livestream và **tải trực tiếp file video `.mp4` gốc không logo (No Watermark)** về máy.

---

## 1. Thông tin Xác thực (Tự động dùng chung toàn hệ thống)

| Nền tảng | Đường dẫn lưu khóa | Header xác thực | Kiểm tra / Đổi khóa |
|---|---|---|---|
| **KaloData** | `~/.kalopilot/token` | `Authorization: Bearer <token>` | MCP `kalodata_token_status` |
| **ChoCode TikTok** | `~/.chocode/api_key` | `X-API-Key: <api_key>` | MCP `chocode_key_status` (trả kèm `x-quota-remaining`) |

---

## 2. Quy trình Phối hợp 2 Nền tảng khi Research Sản phẩm

Khi người dùng yêu cầu tìm/nghiên cứu sản phẩm thắng (winning products) hoặc phân tích đối thủ:

### Bước 1 — Lọc vĩ mô & Xác định ứng viên trên KaloData
- Dùng công cụ MCP **`kalodata_ask`** (hoặc `kalodata_submit` + `kalodata_get_result`).
- **Quy tắc quan trọng cho gói Dùng thử (Trial) trên KaloData**:
  - Mặc định bật `trial_mode: true` (hoặc ghi rõ trong câu hỏi gửi KaloPilot: chỉ truyền **tối đa `1 category_id`** mỗi lần gọi và đặt **`limit` / `page_size <= 10`** cho mọi công cụ xếp hạng sản phẩm/video/shop) để không bị chặn bởi lỗi `MEMBERSHIP_REQUIRED`.
  - Khi tìm sản phẩm ngách mới chớm win (chưa bão hòa), tránh dùng từ *"dẫn đầu"* đơn thuần (vì KaloPilot sẽ xếp theo GMV cao nhất); hãy nêu rõ điều kiện lọc như: `last7Day`, lượt bán `< 5.000`, có tín hiệu chạy Ads, và công thức tường minh `(Số đơn 7 ngày ÷ Số video gắn giỏ 7 ngày) > 3`.
  - Luôn giữ lại `task_id` để hỏi nối tiếp (multi-turn) trên cùng ngữ cảnh mà không tốn công quét lại từ đầu.

### Bước 2 — Đào sâu thời gian thực & Tải Video bằng ChoCode TikTok API
Từ `product_id`, `seller_id`, `@username` hoặc `aweme_id` tìm được ở Bước 1 (hoặc do người dùng cung cấp trực tiếp):
- **Kiểm tra SKU, giá bán & Hoa hồng Affiliate thực tế**: gọi `chocode_shop_product` với `action="affiliate_info"` hoặc `action="skus"` / `action="detail"`.
- **Phân tích nỗi đau & điểm khen/chê từ người mua thật**: gọi `chocode_shop_product` với `action="reviews"` (lấy đánh giá thực tế kèm tên phân loại SKU khách đã mua).
- **Lấy danh sách Video KOL gắn giỏ sản phẩm**: gọi `chocode_shop_product` với `action="affiliate_videos"` hoặc quét kênh KOL qua `chocode_creator` (`mode="videos"` hoặc `mode="affiliate"`).
- **Tải Video `.mp4` gốc KHÔNG LOGO về ổ cứng**: gọi `chocode_video` với `action="download"` và `save_mp4_to="<đường_dẫn_file.mp4>"`.

---

## 3. Cách Gọi Công cụ (Theo thứ tự ưu tiên)

### Ưu tiên 1: Gọi trực tiếp qua 2 MCP Servers (`kalodata` & `chocode`)
Nhanh nhất, không bị vướng quyền Sandbox hay lỗi mã hóa UTF-8 trên Windows:

**Bộ MCP `kalodata`:**
- `kalodata_ask(query, task_id?, trial_mode=true, max_wait_seconds=180)`
- `kalodata_submit(query, task_id?, trial_mode=true)`
- `kalodata_get_result(task_id?, wait_until_done=true, max_wait_seconds=120)`
- `kalodata_token_status(new_token?)`

**Bộ MCP `chocode` (145 endpoints):**
- `chocode_creator(username, mode="profile"|"videos"|"affiliate", limit=20, since?)`
- `chocode_video(aweme_id, action="play_url"|"detail"|"batch"|"comments"|"download", save_mp4_to?)`
- `chocode_shop_product(product_id, action="affiliate_info"|"detail"|"skus"|"reviews"|"affiliate_videos"|"share_link", seller_id?, aweme_id?, keyword?, count=20)`
- `chocode_search(keyword, type="shop_products"|"affiliate_products"|"affiliate_videos"|"affiliate_creators"|"videos"|"general"|"users"|"live", count=20)`
- `chocode_list_endpoints(tag?, keyword?, endpoint?)` — tra cứu offline toàn bộ 145 endpoint & schema OpenAPI (0 quota).
- `chocode_call_api(endpoint, method="AUTO"|"GET"|"POST", params?, body?)` — gọi bất kỳ endpoint nào trong 145 endpoint `/v1/tiktok/<method>`.
- `chocode_key_status(new_api_key?)`

---

### Ưu tiên 2: Viết Script / Gọi từ Code Python hoặc Node.js (Xử lý hàng loạt)
Khi cần chạy vòng lặp lớn (ví dụ quét hàng chục sản phẩm, lọc JSON và tải hàng loạt 50–100 video `.mp4` về thư mục dự án), hãy import trực tiếp SDK tại thư mục gốc của repo:

```python
from tiktok_dual_platform import kalo, chocode, enrich_product_with_chocode

# 1) KaloData: Phân tích thị trường / lọc sản phẩm
kalo_res = kalo.ask("Câu hỏi phân tích KaloData...", trial_mode=True)
print(kalo_res["markdown"])

# 2) ChoCode: Lấy thông tin Affiliate, SKU, Video gắn giỏ & tự động tải MP4 không logo
enriched = enrich_product_with_chocode(
    product_id="1732173344297682359",
    keyword="Creatine NutraBio",
    download_dir="./downloads",
    max_downloads=5,
)
```

Hoặc dùng Node.js CLI / Python CLI:
```bash
node ./kalodata_api/kalodata_client.mjs ask "<câu hỏi>"
node ./chocode_api/chocode_client.mjs creator daumegym31
node ./chocode_api/chocode_client.mjs download 7714567240179272981 "./downloads/out.mp4"
```

> **Lưu ý trên Windows khi gọi qua Shell**: Nếu truyền chuỗi tiếng Việt dài qua PowerShell CLI, hãy ghi câu hỏi vào file UTF-8 tạm hoặc viết script `.py` / `.mjs` đọc file UTF-8 để tránh lỗi bảng mã CP1252 của Windows. Nếu dùng `scripts/pilot.sh`, gọi qua `"C:\Program Files\Git\bin\bash.exe"` (hoặc `bash` trên macOS/Linux).

---

## 4. Tài liệu Tham chiếu Chi tiết (`references/`)

Chỉ đọc file tham chiếu tương ứng khi cần tra cứu sâu bộ lọc hoặc tham số endpoint:

- **ChoCode 145 Endpoints (TikTok App & Shop)**: `references/chocode-endpoints.md` (và JSON đầy đủ tại `./chocode_api/schema/openapi.json`)
- **KaloData — Sản phẩm (`Product Rankings/Detail`)**: `references/kalodata-products.md`
- **KaloData — Cửa hàng (`Shops`)**: `references/kalodata-shops.md`
- **KaloData — Nhà sáng tạo (`Creators`)**: `references/kalodata-creators.md`
- **KaloData — Video & Ads ROAS (`Videos`)**: `references/kalodata-videos.md`
- **KaloData — Livestream (`Livestreams`)**: `references/kalodata-livestreams.md`
- **KaloData — Ngành hàng (`Categories`)**: `references/kalodata-categories.md`
- **KaloData — Tiện ích, Link lookup & Credits**: `references/kalodata-utilities.md`

## 5. Quy tắc Hiển thị Kết quả
- Với báo cáo từ KaloData: hiển thị đầy đủ nội dung phân tích (`text` / `report`), **giữ nguyên tuyệt đối các đường dẫn sản phẩm / `report_url` từ server (không bao giờ tự đoán URL)**, và ghi chú số `credits_consumed` ở cuối.
- Với dữ liệu từ ChoCode: hiển thị rõ `product_id`, `seller_id`, `aweme_id`, link tải/đường dẫn file `.mp4` không logo đã lưu, và số `quotaRemaining` còn lại của khóa API khi cần.
- Tuyệt đối không bịa đặt số liệu thị trường; nếu API trả lỗi hoặc chạm giới hạn gói thì thông báo nguyên văn cho người dùng.
