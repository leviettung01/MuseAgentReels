# 04 — PIPELINE SẢN XUẤT TỰ ĐỘNG TOÀN TRÌNH & HẬU KỲ FFMPEG

Tài liệu này mô tả chi tiết từng công đoạn kỹ thuật trong chuỗi sản xuất **End-to-End** của hệ thống Muse AI SLL: từ lúc nhận 1 (hoặc 100) **Product ID** cho tới khi xuất ra file `.mp4` hoàn chỉnh chuẩn **1080p**, có phụ đề Karaoke ASS, có ảnh sản phẩm chạy slide ở góc màn hình và sẵn sàng đăng tải.

---

## 1. Sơ Đồ Luồng Xử Lý Toàn Trình (6 Giai Đoạn)

```mermaid
flowchart LR
    S1["1. Input và Crawl SP (Product ID -> prod_1..N.jpg + info.json)"]
    S2["2. Nhân Vật và Anchor (KOC + prod_1 -> muse-image 2K)"]
    S3["3. Kịch Bản và Prompt (ROLE_SKILL -> JSON N cảnh x 10s)"]
    S4["4. Sinh Clip Đa Luồng (Pool N tài khoản -> scene_01..N.mp4)"]
    S5["5. QC và Auto-Retry (Check ffprobe và tỉ lệ -> Quay lại lỗi)"]
    S6["6. Hậu Kỳ FFmpeg (Concat + 1080p + Corner Slide + ASS Sub)"]

    S1 --> S2 --> S3 --> S4 --> S5 --> S6
    S5 -.->|"Lỗi cảnh k"| S4
```

---

## 2. Giai Đoạn 1 — Lấy Thông Tin & Ảnh Sản Phẩm Từ Product ID

Kế thừa quy trình từ `product_crawler_bridge.py` + `tiktok_crawler/` và nâng cấp thành dịch vụ chuẩn hóa cho AI Agent:

### 2.1 Chuẩn hóa Đầu vào & Tách `product_id`
Hệ thống nhận bất kỳ chuỗi nào (ID trần, link rút gọn `vt.tiktok.com` / `vm.tiktok.com`, hoặc link PDP đầy đủ):
1. Nếu là link rút gọn (`vt.tiktok.com`, `vm.tiktok.com`, `/t/`): gửi `GET` với `allow_redirects=True` (timeout 4s, Desktop Chrome UA, `Accept-Language: vi-VN`) để lấy URL đích và dự phòng thẻ `og:title`.
2. Dùng Regex trích `product_id` (12–25 chữ số):
   - `product[/_]?id=([0-9]{12,25})`, `/product/([0-9]{12,25})`, `/pdp/([0-9]{12,25})`, `/p/([0-9]{12,25})`, hoặc chuỗi số đứng độc lập `\b([0-9]{15,22})\b`.
3. Tạo URL chuẩn hóa trang sản phẩm (PDP):
   ```text
   https://shop.tiktok.com/vn/pdp/{product_id}
   ```

### 2.2 Chuỗi Lấy Dữ Liệu 3 Tầng (Ưu tiên Nhanh → Bền vững)
1. **Tầng 1 — Cache cục bộ (0ms):** Kiểm tra `projects/{pid}/product_images/info.json` + `prod_*.jpg` và kho `data/tiktok_crawler/data/tiktok-product-research.json`. Nếu đã đủ dữ kiện hợp lệ và không bật `force_refresh`, dùng ngay.
2. **Tầng 2 — REST Extractor API (Nhanh ~2–5s, khuyên dùng cho SLL):**
   - Gọi `POST https://tools.spaiauto.com/api.php` (timeout 12s):
     ```json
     {
       "action": "extract_product",
       "url": "https://shop.tiktok.com/vn/pdp/{product_id}",
       "recaptcha_token": ""
     }
     ```
   - Trả về trực tiếp JSON `data`: `title`, `shop_name`, `price`, `original_price`, `sold_count`, `description`, `images[]`, `description_images[]`, `variations[]`.
3. **Tầng 3 — Trình duyệt Chrome CDP phiên đã đăng nhập (Dự phòng khi Tầng 2 không trả ảnh/thông tin):**
   - Kết nối Chrome Debug Port cục bộ (`127.0.0.1:9222`, profile lưu đăng nhập TikTok Shop thực của người dùng).
   - Truy cập tuần tự `https://www.tiktok.com/shop/pdp/{pid}` → `https://shop.tiktok.com/vn/pdp/{pid}`.
   - Đọc dữ liệu có cấu trúc từ thẻ `<script>` nhúng trong trang theo thứ tự: `#__MODERN_ROUTER_DATA__` → `#__UNIVERSAL_DATA_FOR_WEB__` → `#RENDER_DATA` → `#__NEXT_DATA__` (quét khóa `product_base` / `product_info` / `seller` / `sale_props`), kết hợp fallback CSS DOM (`h1`, `[data-testid*="product-title"]`, `[data-testid*="price"]`, ảnh từ CDN `ibyteimg.com` / `tiktokcdn.com` có `naturalWidth >= 180`, loại bỏ `avatar`, `icon`, `logo`, `badge`, `.svg`, `.gif`).
   - *(Lưu ý vận hành sạch: Nếu trang hiển thị cổng xác minh bảo mật / CAPTCHA, crawler phải dừng và báo trạng thái `NEED_USER_VERIFY` để người dùng xác thực trực tiếp trên cửa sổ trình duyệt Chrome đang mở, hoặc bổ sung dữ kiện bằng screenshot/API chính thức — không dùng cơ chế vượt xác minh trái phép).*

### 2.3 Chuẩn Hóa Thư Mục Sản Phẩm Đầu Ra
Toàn bộ ảnh tải về (tối đa 12–15 ảnh, header `Referer: https://www.tiktok.com/`) được chuẩn hoá qua Pillow sang `RGB JPEG (quality=93)`, loại bỏ file hỏng (`<= 2000 bytes`) và lưu cố định:
```text
projects/{product_id}/
└── product_images/
    ├── info.json         # title, shop_name, price, original_price, sold_count, description, variations, pdp_url
    ├── prod_1.jpg        # Ảnh chính sạch nhất (ưu tiên chọn làm ref tạo ảnh Anchor)
    ├── prod_2.jpg        # Ảnh cận chi tiết / góc nghiêng (dùng cho Slide góc màn hình)
    ├── ...
    └── prod_N.jpg
```

---

## 3. Giai Đoạn 2 — Chuẩn Bị Nhân Vật & Tạo Ảnh Tham Chiếu Gốc (Anchor)

1. **Chọn hồ sơ nhân vật (KOC):**
   - Với Template có người dẫn (`#001`, `#004`, `#006`, `#007`, `MC Giới thiệu`): lấy ảnh từ thư viện `data/media/characters/{character_id}` (khuyên dùng **Character Sheet 2K** tạo từ 1 trong 7 mẫu ở Tài liệu 03 để giữ 100% khuôn mặt ở mọi góc xoay).
   - Với Template POV/UGC không hiện mặt (`#002`, `#003`, `#005`): bỏ qua bước chọn KOC, chỉ khóa 3 khối văn bản (`FIXED BACKGROUND`, `FIXED HAND`, `FIXED PRODUCT`).
2. **Tạo Ảnh Ghép Tham Chiếu (Anchor Image) qua `muse-image`:**
   - Gọi `POST /v1/images/tasks` kèm `reference_images: [character_ref, prod_1.jpg]` (tối đa 3 ảnh).
   - **Quy tắc sống còn khi viết prompt Anchor:**
     - Mô tả rõ nhân vật, trang phục, bối cảnh (kho xưởng, phòng trà, bàn ăn POV...), ánh sáng, ống kính (`50mm f/2.0`, `35mm f/4.5`).
     - Với sản phẩm: **CHỈ ghi `"the exact product from reference image 2"`**, tuyệt đối **không tự mô tả lại màu sắc/chữ trên bao bì** và **không viết `"no logo"` / `"no text"`** để Muse giữ nguyên vẹn tem nhãn gốc.
   - Lưu ảnh kết quả vào `projects/{pid}/anchors/{job_id}_anchor.png`.

---

## 4. Giai Đoạn 3 — Tạo Chuỗi Phân Cảnh Video 10s Trên Muse AI

Mỗi video theo kịch bản Template được chia thành **$N$ phân cảnh 10 giây** (ví dụ: `#001` và `#002` là **3 × 10s = 30s**; `#007` là **4 × 10s = 40s**; `MC Giới thiệu` là **5 × 10s = 50s**; `#003` và `#005` là **3–6 × 8–10s**).

### 4.1 Hai Chiến Lược Sinh Chuỗi Phân Cảnh
| Chiến lược | Cách truyền ảnh tham chiếu | Tốc độ SLL | Khi nào sử dụng |
| :--- | :--- | :--- | :--- |
| **`anchor_locked` (Song song tuyệt đối)** | Cả $N$ phân cảnh đều nhận `reference_images: [anchor_img, prod_1.jpg]`. | **Rất nhanh** — đẩy cả 3–4 cảnh của 1 video lên 3–4 tài khoản Muse chạy cùng lúc (~90s xong trọn bộ clip). | `#001` Nhà xưởng, `#002` Đồ ăn vặt POV, `#007` Sức khoẻ TPCN, `MC Giới thiệu`. |
| **`end_frame_chain` (Nối tiếp khung cuối)** | Cảnh 1 nhận `[anchor_img, prod_1.jpg]`. Sau khi xong Cảnh $k$, FFmpeg trích khung hình cuối (`sseof -0.05`) lưu thành `s{k}_end.png` rồi truyền `[s{k}_end.png, prod_1.jpg]` kèm lệnh `CONTINUITY LOCK` làm ảnh đầu Cảnh $k+1$. | Chạy tuần tự giữa các cảnh trong 1 video, nhưng **chạy song song 10–30 video khác nhau trên các tài khoản khác nhau**. | `#003` Đồ ăn vặt UGC (mở gói → bày đĩa → ăn), `#004` Lookbook, `#005` Nấu ăn POV, `#006` Biến hình. |

### 4.2 Cấu Trúc Prompt Video Chuẩn Cho Muse 10s
Để Muse hiểu đúng và không bị lặp thoại / chèn chữ rác vào khung hình:
- Mở đầu bằng `[PRODUCTION_CONTEXT]` (bỏ qua lớp bọc prompt mặc định của `muse2api`).
- Khai báo khung hình & chuyển động camera cụ thể theo giây (`[0.0-3.5s]`, `[3.5-7.0s]`, `[7.0-10.0s]`).
- Luôn kèm dòng khóa sạch khung hình:
  ```text
  CLEAN FRAME: Zero burned-in text, zero subtitles, zero watermarks, zero floating UI icons, zero logos added.
  ```
- **Xử lý Giọng đọc (2 chế độ):**
  - *Chế độ A — Voice Native trong Muse (`muse_native`)*: Ghi rõ giọng vùng miền + lời thoại tiếng Việt chia 3 nhịp có dấu thời gian, kết thúc gọn trước `9.6s`, kèm lệnh `"Read each word exactly once — no repetition, no looping"`. Ngân sách từ: **28–32 từ** (nhịp thường) hoặc **42–48 từ** (nhịp sôi nổi).
  - *Chế độ B — Voice Ngoài (`vbee_tts` / `muse_tts`, khuyên dùng cho chiến dịch cần 100% đồng giọng & chuẩn tên riêng)*:
    - Trong prompt video Muse ghi: `Ambient natural sound only. No spoken words, no speech, no voiceover.`
    - Sinh file MP3 bằng **Vbee API** (hoặc Muse TTS) trước → đo thời lượng thực từng đoạn → chia cảnh khớp theo độ dài voice.
    - **Quy tắc vàng cho Vbee TTS (từ `tpcn-sales-video-agent`):** Tách 2 trường `dialogue` (chính tả chuẩn làm phụ đề) và `voice_text` (gửi Vbee: **viết thường 100% không viết hoa kể cả đầu câu**, đổi toàn bộ số và đơn vị thành chữ như `10 ml` → `mười mi li lít`, phiên âm từ tiếng Anh sang cách đọc tiếng Việt).

### 4.3 Kiểm Duyệt Tự Động Từng Clip (Auto-QC)
Mỗi clip tải về (`scene_01.mp4`..`scene_N.mp4`) phải vượt qua kiểm tra trước khi ghép:
1. `ffprobe` xác nhận có stream video hợp lệ, thời lượng $\ge 5.0\text{s}$ (với clip 10s chuẩn là `9.5–10.0s`).
2. Tỉ lệ khung hình khớp thiết kế (`|log((w/h) / expected_ratio)| <= 0.09`), loại bỏ trường hợp Muse trả ảnh tĩnh hoặc nhầm ngang/dọc.
3. Nếu lỗi hoặc AI từ chối → tự thử lại trên tài khoản khác tối đa `clip_max_retries = 2` lần (kèm `SAFE EQUIVALENT RETRY` nếu bị từ chối nội dung).

---

## 5. Giai Đoạn 4 — Hậu Kỳ FFmpeg Tự Động (Single-Pass Render)

Sau khi đủ $N$ phân cảnh (`scene_01.mp4` .. `scene_N.mp4`), FFmpeg thực hiện trọn gói **6 thao tác trong 1 lần mã hóa duy nhất (single-pass `filter_complex`)** để bảo toàn độ nét cao nhất và tối ưu tốc độ:

### 5.1 Chuẩn Hóa, Upscale Lên 1080p & Nối Phân Cảnh
Clip gốc từ Muse có độ phân giải `1248×704` (ngang) hoặc `704×1248` (dọc), `24 fps`.
- **Upscale lên Full HD 1080p:**
  - Video dọc TikTok/Reels/Shorts (`9:16`): **`1080×1920`** (`scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1` hoặc `flags=lanczos` + nhẹ `unsharp` / `cas` làm nét chi tiết).
  - Video ngang YouTube (`16:9`): **`1920×1080`** (hoặc `3840×2160` 4K khi cần chuẩn nén VP9/AV1 trên YouTube; hỗ trợ tùy chọn **Real-ESRGAN Vulkan AI** tỷ lệ pha `ai_blend=0.7`).
- **Tốc độ khung hình:** `30 fps` (chuẩn nhẹ cho Affiliate SLL) hoặc `60 fps` (chuẩn mượt của `build_final.py`) hoặc giữ nguyên `24 fps` (chuẩn điện ảnh tránh chèn khung lặp cho phim dài).
- **Nối clip bằng `concat` filter (KHÔNG dùng `concat` demuxer):** Đảm bảo đồng bộ tuyệt đối PTS video + audio stereo `44100 Hz` (nếu phân cảnh nào thiếu audio, tự bơm `anullsrc` câm đúng bằng thời lượng clip đó để không vỡ lệnh ghép).

### 5.2 Chèn Ảnh Sản Phẩm Dạng Slide Ở Góc Màn Hình (Corner Product Slideshow)
Hỗ trợ tối đa **5 ảnh sản phẩm thật** (`prod_1.jpg`..`prod_5.jpg`) tự động xoay vòng đều nhau trong cửa sổ thời gian đã cấu hình theo **4 bố cục chuẩn từ `build_final.py` + `video_editor.py`**:

| Tên Layout | Kích thước hộp | Tọa độ (`x:y`) | Thời gian hiển thị mặc định | Phù hợp cho |
| :--- | :---: | :---: | :--- | :--- |
| **`top_left`** *(mặc định)* | `390×390` | `30:30` | 20 giây cuối (`10.0s → 30.0s` với video 30s), chia đều cho 3–5 ảnh | `#001` Nhà xưởng, `#002` Đồ ăn vặt POV |
| **`top_left_compact`** | `310×310` | `28:34` | Từ đầu Cảnh 2 đến hết video (`S2 → SN`) | `#007` Sức khoẻ TPCN (không che mặt KOC) |
| **`top_right_compact`** | `310×310` | `W-w-28:34` | 20 giây cuối hoặc `S2 → SN` | Khi góc trái trên đã có logo/nhãn chương |
| **`cta_white_card`** *(từ `muse_studio`)* | `260×260` + viền trắng `8px` (`white@0.95`) | `42:120` | 36% thời lượng cuối (`2.8s–5.5s` chốt đơn), luân phiên 2 ảnh | Video Affiliate tối giản |
| **`health_center_showcase`** | `800×800` | `(W-w)/2:835` | Giữa Cảnh 2 đến hết Cảnh 3 | Nhịp trưng bày cận cảnh nhãn sản phẩm |

- **Hiệu ứng nâng cao khuyến nghị:** Thêm viền mảnh bo góc / bóng đổ mềm (render nền thẻ bằng Pillow 1 lần) và hiệu ứng chuyển ảnh mượt `fade=t=in:st=t_s:d=0.25:alpha=1,fade=t=out:st=t_e-0.25:d=0.25:alpha=1` cho từng slide thay vì cắt cứng.

### 5.3 Chèn Sticker Bình Luận TikTok (`comment_card`) & Miễn Trừ Trách Nhiệm (`health_disclaimer`)
- **Comment Card (`postfully_reply`):** Render bằng Pillow supersampling 4× (nền `#FFFFFF` hoặc `#161823`, đuôi bong bóng 45° góc dưới trái, avatar tròn `72×72`, hỗ trợ emoji màu `seguiemj.ttf`), chèn ở `x=48, y=840` (`scale='min(820,iw)':-1`) trong `0.0–4.9s` đầu Cảnh 1.
- **Health Disclaimer:** Ghi trực tiếp làm `Layer 1` trong file ASS (`Style: HealthDisc`, `DejaVu Sans 30`, trắng viền đen `2.6px`, `MarginV=46`, hiển thị `0:00 → hết video`).

### 5.4 Đốt Phụ Đề Karaoke ASS (`SUB-001` → `SUB-016`)
- Tách câu tiếng Việt tối đa **7 từ / ≤ 28–36 ký tự** (1 dòng IN HOA dễ đọc trên điện thoại), gộp từ mồ côi vào cụm trước.
- Tính mốc thời gian tỷ lệ chính xác theo độ dài thực đo bằng `ffprobe` của từng clip (hoặc theo timestamp thực từ Whisper/Vbee nếu dùng voice ngoài).
- **Quy tắc tránh lỗi Windows `libass`:** Luôn ghi file `.ass` bằng mã hóa **`utf-8-sig`** vào thư mục tạm có đường dẫn thuần ASCII (`tempfile.mkdtemp(prefix="muse_ff_")/subs.ass`) và escape ký tự `:` thành `\:` trong bộ lọc `ass='...'`.

### 5.5 Xử Lý Âm Thanh & Xuất File Chuẩn Phần Cứng
- **Chuẩn hoá âm lượng:** `loudnorm=I=-16:TP=-1.5:LRA=11` (chuẩn broadcast mạng xã hội, không quá to/nhỏ giữa các phân cảnh).
- **Trộn nhạc nền BGM (tùy chọn):** Lặp vô hạn `-stream_loop -1`, giảm âm lượng `0.15–0.20` (hoặc `sidechaincompress` tự dìm nhạc khi có giọng nói), fade-out `1.2s` cuối video.
- **Tăng tốc mã hóa GPU tự động (có fallback CPU an toàn):**
  - Có NVIDIA GPU: `-c:v h264_nvenc -preset p4 -cq 20`
  - Có AMD GPU: `-c:v h264_amf -usage high_quality -quality quality -b:v 12M`
  - CPU dự phòng: `-c:v libx264 -preset fast -crf 19 -pix_fmt yuv420p`
  - Âm thanh & luồng phát nhanh: `-c:a aac -b:a 192k -ar 44100 -ac 2 -movflags +faststart`
- **Ghi file nguyên tử (Atomic Write):** Xuất ra `<ten_file>.rendering.mp4` trước rồi mới đổi tên thành `<ten_file>.mp4` qua `os.replace` để không bao giờ để lại file lỗi khi mất điện.

### 5.6 Lệnh FFmpeg Mẫu Đầy Đủ (3 Cảnh 10s + Upscale 1080×1920 + Slide 3 Ảnh Góc Trên Trái + ASS Sub + Loudnorm)
```bash
ffmpeg -y \
  -i scene_01.mp4 -i scene_02.mp4 -i scene_03.mp4 \
  -loop 1 -t 30.0 -i prod_1.jpg \
  -loop 1 -t 30.0 -i prod_2.jpg \
  -loop 1 -t 30.0 -i prod_3.jpg \
  -filter_complex "\
    [0:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1,fps=30,format=yuv420p[v0]; \
    [1:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1,fps=30,format=yuv420p[v1]; \
    [2:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1,fps=30,format=yuv420p[v2]; \
    [0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a0]; \
    [1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a1]; \
    [2:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a2]; \
    [v0][a0][v1][a1][v2][a2]concat=n=3:v=1:a=1[vcat][acat]; \
    [3:v]scale=390:390:force_original_aspect_ratio=decrease,pad=406:406:(ow-iw)/2:(oh-ih)/2:color=white@0.92,format=rgba,fade=t=in:st=10.0:d=0.25:alpha=1,fade=t=out:st=16.4:d=0.25:alpha=1[ov1]; \
    [4:v]scale=390:390:force_original_aspect_ratio=decrease,pad=406:406:(ow-iw)/2:(oh-ih)/2:color=white@0.92,format=rgba,fade=t=in:st=16.6:d=0.25:alpha=1,fade=t=out:st=23.1:d=0.25:alpha=1[ov2]; \
    [5:v]scale=390:390:force_original_aspect_ratio=decrease,pad=406:406:(ow-iw)/2:(oh-ih)/2:color=white@0.92,format=rgba,fade=t=in:st=23.3:d=0.25:alpha=1,fade=t=out:st=29.7:d=0.25:alpha=1[ov3]; \
    [vcat][ov1]overlay=30:30:enable='between(t,10.0,16.65)'[vm1]; \
    [vm1][ov2]overlay=30:30:enable='between(t,16.65,23.30)'[vm2]; \
    [vm2][ov3]overlay=30:30:enable='between(t,23.30,30.00)'[vm3]; \
    [vm3]ass='C\:/temp/muse_ff_work/subs.ass'[vout]; \
    [acat]loudnorm=I=-16:TP=-1.5:LRA=11[aout]" \
  -map "[vout]" -map "[aout]" \
  -c:v libx264 -preset fast -crf 19 -pix_fmt yuv420p \
  -c:a aac -b:a 192k -movflags +faststart \
  FINAL_1731538566295553898_tpl001_v1.mp4
```

### 5.7 Hậu Kỳ Nhanh 2 Giây (`Fast Remux`)
Vì toàn bộ phân cảnh gốc `scene_01.mp4..scene_N.mp4` được lưu sạch (không chữ, không slide), khi AI Agent hoặc người dùng muốn:
- Đổi kiểu phụ đề (`SUB-001` → `SUB-006` Hormozi Pop),
- Sửa lỗi chính tả trên phụ đề,
- Đổi vị trí/ảnh trong góc slide sản phẩm hoặc thêm/tắt nhạc nền BGM,

chỉ cần gọi `POST /api/v1/jobs/{job_id}/remux` → FFmpeg dựng lại bản `*_REMUX.mp4` trong **2–5 giây** mà **không tốn 1 credit Muse nào**.
