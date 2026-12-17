# 03 — THƯ VIỆN TEMPLATE VIDEO CHUYỂN ĐỔI TỪ `Skill-Video-Veo` SANG LUỒNG MUSE AI

Tài liệu này trích xuất **toàn bộ hệ thống Template kịch bản và thư viện tài nguyên từ repo `https://github.com/leviettung01/Skill-Video-Veo.git`**, tách bỏ hoàn toàn phần đặc thù của Google Flow / Veo 3 / Nano Banana và **chuyển đổi 100% sang luồng thực thi của Muse AI** (`muse-spark` + `muse-image` + `muse-video` 10s + FFmpeg).

---

## 1. Bảng Chuyển Đổi Tư Duy: Luồng Veo 3 / Google Flow → Luồng Muse AI

| Thành phần | Luồng gốc trong `Skill-Video-Veo` (Veo 3 / Flow) | Luồng đích trên **Muse AI** (Bắt buộc áp dụng) |
| :--- | :--- | :--- |
| **Tạo ảnh tham chiếu / Anchor 2K** | `Nano Banana 2.1` (BELUGA) + tải 2K qua `SPrCad` + upload lại lấy UUID chip | `muse-image` (`/v1/images/tasks` với `reference_images: [char_ref, prod_ref]`), đầu ra gốc ~2K (`2048×1152` hoặc `1152×2048`). |
| **Tạo clip phân cảnh** | `Veo 3.1 Fast / Lite` (8s) hoặc `Omni 1.1 Flash` (`abra_r2v_10s` / `abra_i2v_10s` / `abra_edit`) | `muse-video` (`/v1/videos` truyền `duration: 10` hoặc `8`, đầu ra gốc **10.0s, 24fps, `1248×704` hoặc `704×1248`**). |
| **Truyền ảnh tham chiếu** | Inline media chip UUID (`[[ref_uuid]]`, `[[prod_uuid]]`) | Upload trực tiếp tối đa 3 ảnh qua `reference_images` (`[anchor_img, prod_1]` hoặc `[prev_end_frame, prod_1]`). |
| **Khóa giọng đọc (Voice Lock)** | Chip `[[voice_id]]` riêng của Flow Omni Flash | **2 phương án trên Muse:**<br>1. *Muse Native Lip-Sync*: ghi rõ phong cách giọng + 3 nhịp thoại tiếng Việt trong prompt video.<br>2. *Voice Ngoài Chuẩn Đồng Nhất (Khuyên dùng cho SLL chuyên nghiệp & TPCN)*: sinh giọng bằng **Vbee TTS** hoặc **Muse TTS**, tắt lời thoại AI trong prompt video (`No speech / ambient SFX only`) và ghép/sync bằng FFmpeg. |
| **Tính liên tục cảnh (Continuity)** | `abra_i2v_10s` (First-Frame) hoặc kéo chip ảnh ref giống nhau | 2 chế độ: **`anchor_locked`** (tất cả phân cảnh chạy song song đa tài khoản từ cùng 1 ảnh Anchor) hoặc **`end_frame_chain`** (trích khung cuối cảnh $N$ nối làm ảnh đầu cảnh $N+1$ theo cơ chế `museflow`). |
| **Motion Control theo video mẫu (`#004`)** | `Omni Flash abra_edit` truyền file video ref qua Scotty | Trên Muse AI: **chia cảnh theo nhịp beat nhạc** (FFmpeg `scdet` + audio onset), dùng `muse-image` tạo ảnh nhân vật mặc sẵn từng bộ đồ trên cùng 1 bối cảnh phòng → quay `muse-video` từng phân cảnh 8–10s → cắt ghép đúng mốc beat + ghép file nhạc gốc `ref_master_audio.m4a` bằng FFmpeg. |
| **Upscale & Hậu kỳ** | Upsampler 1080p của Flow + `build_final.py` | **FFmpeg 100% cục bộ** (`scale=1080:1920:flags=lanczos` + GPU `h264_nvenc`/`h264_amf`, tùy chọn Real-ESRGAN AI 70% blend + 3D LUT) + đốt ASS Subtitle + Slide ảnh sản phẩm góc màn hình. |

---

## 2. Chi Tiết 7 Video Template Chính Thức (`#001` → `#007`) Chuyển Đổi Sang Muse AI

> *(Ghi chú từ khảo sát repo gốc: thư mục `Template/Biến hình Làm nông, Bán cá` chỉ là stub 19 byte trùng mã `007`; toàn bộ nội dung biến hình nằm trong `#006 Bien Hinh Thoi Trang`, còn `#007` chuẩn là `Sức khoẻ_TPCN`.)*

### Bảng Tra Cứu Nhanh 7 Template Chính

| Mã | `template_id` | Tên Template & Ngành hàng | Số cảnh × Thời lượng (Muse) | Tổng dài | Nhân vật (KOC) | Voice & Phụ đề | Layout Slide Ảnh SP Góc | Chế độ nối cảnh Muse |
| :--- | :--- | :--- | :---: | :---: | :--- | :--- | :--- | :--- |
| **`#001`** | `nha_xuong` | **Nhà Xưởng (Xả Kho & QC)** — Gia dụng, phụ kiện | **3 × 10s** | **30s** | Bắt buộc (`nv1`–`nv5`) | Voice nhanh (42–48 từ/10s) + `SUB-001` | `top_left` (`390×390`, `30:30`, 10s→30s) | `anchor_locked` *(song song 3 cảnh)* |
| **`#002`** | `do_an_vat_pov_voice` | **Đồ Ăn Vặt POV (Có Voice)** — F&B, ăn vặt | **3 × 10s** | **30s** | **Không hiện mặt** (chỉ tay POV) | Voice foodie (32–42 từ/10s) + `SUB-002` | `top_left` (`390×390`, 10s→30s) | `anchor_locked` hoặc `end_frame_chain` |
| **`#003`** | `do_an_vat` | **Đồ Ăn Vặt & Đồ Uống UGC** — F&B, topping, ăn liền | **4–6 × 8–10s** | **32–48s** | **Không hiện mặt** (tay sơn gel trắng / tay tự nhiên) | ASMR tự nhiên hoặc Voice + `SUB-002` | Tùy chọn `top_left` | `end_frame_chain` *(vòng đời món ăn)* |
| **`#004`** | `motion_control_video_fashion` | **Lookbook Thời Trang Thay Đồ Theo Nhạc** — Fashion OOTD | **2–3 × 8–10s** | **16–30s** | Bắt buộc (Character Sheet NV5 + 4 bộ đồ) | Nhạc gốc (không sub) | `none` | `beat_cut_per_outfit` *(1 ảnh ref/bộ đồ)* |
| **`#005`** | `cooking_pov_storyboard` | **Nấu Ăn POV Storyboard 6 Ô** — Công thức nấu ăn | **3–6 × 8–10s** | **24–48s** | **Không hiện mặt** (chỉ tay nấu ăn) | ASMR hoặc Voice 3 nhịp (6–10 từ/nhịp) | `none` *(đầu vào là tên món ăn)* | `storyboard_6panel_ref` *(1 storyboard 2K/clip)* |
| **`#006`** | `fashion_transformation` | **Biến Hình Thời Trang (Làm Nông / Bán Cá)** — Fashion Viral | **2 × 8–10s** | **16–20s** | Bắt buộc (ảnh Before + ảnh Reveal 2K) | Nhạc trend + thoại mở đầu (nếu Bán cá), không sub | `none` | `lens_blackout_wipe` *(che đen giây 7–8)* |
| **`#007`** | `suc_khoe_tpcn` | **Sức Khoẻ & TPCN (6 Khung + Sticker CMT)** — TPCN, Đông y | **4 × 10s** | **40s** | Bắt buộc (dân sự, **cấm áo blouse**) | Voice tâm sự (44–49 từ/10s) + `SUB-001` + **Disclaimer Layer 1** | `top_left_compact` (`310×310`, `28:34`, S2→S4) + **Comment Card S1** | `anchor_locked` *(song song 4 cảnh)* |

---

### Chi Tiết Thiết Kế Từng Template Khi Chạy Trên Muse AI

#### Template `#001` — Nhà Xưởng (Xả Kho Tận Gốc & Kiểm Định QC)
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **3 phân cảnh × 10 giây** (30s).
- **Ảnh tham chiếu Muse:** Sinh 1 ảnh Anchor (`muse-image`, `reference_images=[char_ref, prod_1]`) nhân vật mặc blazer/đồng phục xưởng đứng trong 1 trong các bối cảnh thật (dây chuyền lắp ráp, kho pallet, phòng kiểm định QC, khu đóng gói xuất khẩu, showroom R&D), tay cầm đúng sản phẩm ở ngang ngực. **Tuyệt đối không mô tả lại màu sắc/hoa văn sản phẩm bằng chữ** để Muse giữ nguyên 100% ảnh gốc.
- **Cấu trúc kịch bản 3 phân cảnh 10s (42–48 âm tiết/cảnh, chia 3 nhịp `[0–3.6s]`, `[3.6–7.0s]`, `[7.0–10.0s]`):**
  1. **Cảnh 1 (0–10s) — Hook Trợ Giá / Giá Sốc:** Chọn 1 trong 6 mẫu Hook (A: Trợ giá sàn *"Cái này là cho các bác này..."*; B: Giới hạn 1 lượt/tài khoản; C: Giá sốc tận xưởng; D: Nỗi đau + cam kết dùng thử an toàn; E: Báo động lô mới tận xưởng; F: Khoan vội lướt). Dùng tên ngắn gọn 4–9 từ cho sản phẩm.
  2. **Cảnh 2 (10–20s) — Neo Giá 3 Tầng & CTA Giỏ Hàng Trái:** Hạ bậc giá giảm dần (*"Không phải X đâu, không phải Y, Z cũng không luôn"* → *"mỗi tài khoản một giá khác nhau"* → *"bấm giỏ hàng góc trái thấy dưới Z thì săn liền"*). **Cấm tuyệt đối khẳng định 1 mức giá bán cố định.**
  3. **Cảnh 3 (20–30s) — USP Chi Tiết & Chốt Đơn:** Đọc thông số thật từ `info.json` (chất liệu, dung tích, công dụng *"chỉ cần... giúp..."*), luân phiên 2 câu chốt (freeship hoặc ưu đãi chớp nhoáng về giá gốc).
- **Biến thể đa phong cách (từ `FlowFinalPipeline.MD`):**
  - *Style 1 (Xưởng/Kho)*: blazer xanh navy + kho xưởng.
  - *Style 2 (Quà tặng Luxury)*: blazer trắng + hộp quà nhung (áp dụng cho combo Mua 1 Tặng 1 — ảnh Anchor phải có đủ cả sản phẩm chính lẫn quà tặng).
  - *Style 3 (Macro B-Roll + Presenter)*: `[0–3.5s]` cận cảnh macro sản phẩm → `[3.5–10s]` chuyển trung cảnh người dẫn.
- **Cấm chính sách:** Cấm nêu `"TikTok"`, `"Shopee"`, `"Lazada"`, `"100%"`, `"chữa bệnh"`, `"nhất thế giới"`, câu từ phản cảm.
- **Hậu kỳ FFmpeg:** Phụ đề 1 dòng IN HOA `SUB-001` (≤28 ký tự/cụm), slide tối đa 5 ảnh `prod_1..5.jpg` góc trên trái `390×390` (`x=30, y=30`) trong 20 giây cuối (`10s–30s`).

#### Template `#002` — Đồ Ăn Vặt POV (Có Voice Review • Không Hiện Mặt)
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **3 phân cảnh × 10 giây** (30s).
- **Ảnh tham chiếu Muse:** Không có nhân vật (`character_id = ""`, cấm hiện mặt người). Chọn ngẫu nhiên 1 trong **8 bối cảnh ẩm thực** (tiệm ăn vặt Hà Nội, bàn học GenZ, đảo bếp đá marble, bàn café sân vườn, pantry văn phòng, bàn trà sofa, ban công chung cư, quầy bánh thủ công). Tạo 1 ảnh bàn ăn góc POV 25° đặt gói sản phẩm nguyên bản kèm **món ăn bày biện đi kèm (Creative Culinary Staging)** — ví dụ kho quẹt bày cạnh niêu đất + rau luộc + cơm cháy; topping bày cạnh ly đá + sữa chua.
- **Cấu trúc kịch bản 3 phân cảnh 10s (Dual-Timeline Sync: 32–42 từ/cảnh chia đều 3 nhịp `[0–3.5s]`, `[3.5–7.0s]`, `[7.0–10.0s]`):**
  1. **Cảnh 1 (0–10s) — POV Hook & Khám Phá:** Góc rộng POV 25°, tay chạm bao bì, múc/khuấy thử, giới thiệu deal hời.
  2. **Cảnh 2 (10–20s) — Kế Thừa C1, Macro Hương Vị & Kết Cấu:** Đẩy máy cận cảnh, nhấc món lên 2cm đón nắng hoặc chấm cơm cháy/rau, tả mùi thơm – độ giòn/dẻo – bao bì sạch sẽ.
  3. **Cảnh 3 (20–30s) — Kế Thừa C2, Ngữ Cảnh Dùng & CTA Giỏ Trái:** Kéo máy rộng toàn bàn ăn, tả dịp dùng (xem phim, học bài, ăn cơm nóng) và tay chỉ nhẹ góc dưới trái chốt đơn.
- **Luật bảo vệ ảnh thực phẩm:** Với bánh nhân kín (bánh pía, bánh trung thu, mochi), **cấm prompt bẻ đôi/cắt nhân** để tránh AI tự bịa sai màu nhân bên trong. Cấm khẳng định giảm cân/không béo/ngon nhất thế giới.

#### Template `#003` — Đồ Ăn Vặt & Đồ Uống UGC (Vòng Đời Sản Phẩm)
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **4–6 phân cảnh × 8–10 giây** (32–48s).
- **Quy tắc 3 Khối Khóa Tự Chứa (bắt buộc dán nguyên văn vào MỌI prompt cảnh):**
  1. `FIXED BACKGROUND BLOCK` (1 trong 8 bối cảnh ẩm thực ở `#002`).
  2. `FIXED HAND BLOCK` (Tay nữ sơn trắng nhũ bóng HOẶC tay sạch móng ngắn tự nhiên).
  3. `FIXED PRODUCT BLOCK` (khóa ảnh gốc `prod_1..N.jpg`, không crop cắt bao bì).
- **Quy tắc hạn mức Packshot:** Tối đa **≤ 2 cảnh** chỉ quay bao bì; các cảnh còn lại phải có tương tác chế biến/bày biện/thưởng thức.
- **3 Nhóm Vòng Đời Tự Động:**
  - *Nhóm A (Snack / Bánh đóng gói)*: C1 Hero bao bì → C2 Mở gói/unbox → C3 Bày đĩa cận kết cấu (Food Porn) → C4 Thưởng thức cạnh ly trà nóng + bao bì.
  - *Nhóm B (Topping / Cốt pha chế)*: C1 Ly đá + hũ → C2 Mở nắp múc sốt sánh nhỏ giọt → C3 Múc topping vào ly & rót trà/sữa → C4 Hero ly thành phẩm + tô sữa chua + hũ.
  - *Nhóm C (Đồ ăn liền 5 phút)*: C1 Hộp/gói → C2 Mở ly xếp gói gia vị & chế nước sôi bốc khói → C3 Khuấy nước dùng & gắp sợi/nhân cận cảnh → C4 Tô nóng nghi ngút cạnh hộp.
- **Âm thanh:** Mặc định âm thanh ASMR tự nhiên (xé gói, lách tách đá, rót nước, khuấy muỗng) hoặc gắn Voice Review + `SUB-002`.

#### Template `#004` — Thời Trang Lookbook & Thay Đồ Theo Nhạc (Chuyển Đổi Sang Muse AI)
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **2–3 phân cảnh × 8–10 giây** (16–30s).
- **Chuẩn bị 3 tầng ảnh tham chiếu 2K trên Muse Image:**
  1. **Character Sheet nhân vật mẫu** (`sheet_fashion_model_turnaround_5poses` hoặc `sheet_wardrobe_4looks_accessories`).
  2. **Ảnh Product Flat-Lay tách nền trắng `#FFFFFF`** (`sheet_deconstructed_product_flatlay`) cho từng bộ đồ (`Outfit 1..N`: cột trái áo + quần/váy, cột phải 3–4 phụ kiện xếp dọc).
  3. **Ảnh nhân vật mặc từng bộ đồ trong cùng 1 phòng/bối cảnh cố định** (`room_base.png`, `room_outfit_1.png`, `room_outfit_2.png`, `room_outfit_3.png`).
- **Quy trình dựng trên Muse AI (thay cho `abra_edit` của Veo/Flow):**
  - Phân tích file nhạc/video mẫu bằng FFmpeg lấy đúng mốc rơi beat đổi đồ (ví dụ `0:04.0`, `0:11.0`, `0:14.0`).
  - Dùng `muse-video` quay riêng từng đoạn chuyển động tạo dáng (`8–10s`, không thoại, tắt sub) từ ảnh `room_outfit_k.png` tương ứng.
  - FFmpeg cắt đúng khung hình tại nhịp beat rơi (hiệu ứng hard cut khớp beat hoặc flash nhẹ `0.15s`) và ghép track nhạc gốc (`-c:a aac -b:a 192k`).

#### Template `#005` — Nấu Ăn POV Storyboard 6 Ô
- **Đầu vào:** Tên món ăn hoặc công thức JSON (`recipe.json`) — không dùng crawler sản phẩm, không chèn slide giá/thumbnail bán hàng.
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **3–6 phân cảnh × 8–10 giây**.
- **Luồng thực thi trên Muse AI:**
  1. Với mỗi clip (ví dụ Clip 1: Phi thơm & nước dùng; Clip 2: Nêm gia vị & rau củ; Clip 3: Hải sản/thịt & hoàn thành), dùng `muse-image` vẽ **1 bảng Storyboard 2 cột × 3 hàng (6 ô cận cảnh macro)** trên cùng nồi gốm/bếp sáng. Clip $N+1$ truyền bảng Storyboard của Clip $N$ làm ảnh tham chiếu để giữ y nguyên nồi, bếp, ánh sáng cửa sổ trái và đôi tay.
  2. Đưa bảng Storyboard 2K của từng clip vào `muse-video` (`10s`), yêu cầu trình chiếu tuần tự 6 góc quay macro toàn màn hình (`0–1.6s`, `1.6–3.2s`, `3.2–4.8s`, `4.8–6.4s`, `6.4–8.0s`, `8.0–10.0s`), **tuyệt đối không hiện đường kẻ lưới ô trên video**, thức ăn chiếm 85–95% khung hình, luôn quay động tác đang diễn ra (đang rót, đang thả, đang đảo, gắp thành phẩm hướng về ống kính ngay trên nồi).
  3. **Âm thanh:** Chế độ `asmr` (tiếng xèo dầu, băm, sôi sùng sục — không nhạc, không thoại) HOẶC chế độ `voice` (3 nhịp lời dẫn cho 6 cú máy, **6–10 từ tiếng Việt/nhịp**, viết chữ toàn bộ số/đơn vị, không chào bán hàng).
  4. *(Dự phòng khi Muse lỡ hiện lưới 6 ô)*: tự cắt rời 6 ô từ ảnh 2K thành 6 ảnh đơn và quay nối nhanh.

#### Template `#006` — Biến Hình Thời Trang (Làm Nông / Bán Cá → Sang Trọng)
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **2 phân cảnh × 8–10 giây** (16–20s), tốc độ thật `1.0x` (cấm slow-motion lố), không phụ đề.
- **Chuẩn bị 3 ảnh gốc 2K qua `muse-image`:**
  1. `product_2k.jpg`: Tách bộ trang phục lên nền trắng `#FFFFFF`.
  2. `before_2k.jpg`: Nhân vật mặc đồ lao động (cầm cuốc ở vườn rau / đeo găng hồng ở sạp cá).
  3. `reveal_2k.jpg`: Đúng gương mặt & tỷ lệ cơ thể đó mặc bộ `product_2k.jpg` ở bối cảnh sang trọng (biệt thự cửa gỗ nắng chiều hoặc bước xuống xe sang Maybach tỷ lệ thật ~5.4m, 4 vệ sĩ bước ra từ hai bên — không đi xuyên thân xe).
- **Kỹ thuật chuyển cảnh "Che đen ống kính" (Lens Blackout Wipe) trên Muse:**
  - **Cảnh 1 (`before_2k.jpg` → `muse-video` 8–10s):** Hành động lao động / tình huống kịch tính → tại giây cuối (`6.8–8.0s` hoặc `8.5–10.0s`), lưỡi cuốc dính đất hoặc bàn tay đeo găng ướt lao sát áp kín 100% mặt kính ống kính làm khung hình tối đen hoàn toàn.
  - **Cảnh 2 (`reveal_2k.jpg` → `muse-video` 8–10s):** Bắt đầu ngay cú mở khung catwalk đầy tự tin, Steadicam kéo lùi mượt + ánh flash ống kính.
  - **Hậu kỳ FFmpeg:** Nối đúng điểm tối đen khớp chính xác giây rơi điệp khúc nhạc trend (`drop_sec = 8.0s`).

#### Template `#007` — Sức Khoẻ & TPCN (6 Khung Kịch Bản + Sticker CMT Postfully)
- **Tỷ lệ & Định dạng:** `9:16` (`1080×1920`), **4 phân cảnh × 10 giây** (40s).
- **Quy tắc Nhân vật & Bối cảnh BẮT BUỘC (Chính sách y tế/sàn):**
  - Nhân vật chuyên gia/người chia sẻ đời thường mặc áo sơ mi/polo lịch sự ngồi sau bàn trà gỗ hoặc kệ thảo dược/phòng trà (4 preset: `ke_thao_duoc_dong_y`, `phong_tra_duoc_lieu`, `ke_go_meo_than_tai_tra`, `ban_tra_go_chuyen_gia`).
  - **CẤM TUYỆT ĐỐI:** Áo blouse trắng, đồng phục y tế, ống nghe, phòng khám, nhà thuốc.
  - Lọc bỏ ảnh sản phẩm có mặt người khác; tạo 1 ảnh Anchor duy nhất và dùng làm ảnh tham chiếu xuyên suốt cả 4 cảnh (`anchor_locked`) để không bị trôi áo/phòng/lọ sản phẩm.
- **6 Khung Kịch Bản (`script_mode`):**
  - *3 Hook trực tiếp (không CMT):* `challenge_dare` (thách thức tự tin), `mistake_warning` (cảnh báo thói quen sai), `symptom_checklist` (đếm 3 dấu hiệu trên ngón tay).
  - *3 Hook trả lời Sticker Bình Luận (Postfully Reply):* `reverse_complaint_cmt` ("mắng yêu" dùng êm quá), `pain_confession_cmt` (tâm sự nỗi khổ lâu năm), `skeptic_deal_cmt` (khách nghi ngờ thách cược).
- **Cấu trúc 4 phân cảnh 10s (44–49 âm tiết/cảnh):**
  - C1 (0–10s): Hook mạnh (hoặc đọc sticker bình luận) → dẫn vào nỗi đau.
  - C2 (10–20s): Khoét sâu bất tiện đời thường → giơ hộp/lọ sản phẩm → cơ chế hỗ trợ cốt lõi.
  - C3 (20–30s): Điểm thành phần thảo dược tự nhiên theo nhãn thật → hàm lượng/quy cách → cách dùng nhẹ nhàng hằng ngày.
  - C4 (30–40s): Quy cách tiết kiệm → phản hồi tích cực của khách (cấm nói "đánh giá 5 sao") + khoảng giá ước lượng (cấm chốt giá cứng) → chỉ giỏ hàng góc trái.
- **Luật ngôn từ an toàn:** Cấm `"thuốc chữa bệnh"`, `"đặc trị"`, `"khỏi 100%"`, `"dứt điểm"`, `"5 sao"`, giá cố định (`68k`, `148k`) → dùng cách nói mềm hỗ trợ và khoảng giá (*"chưa tới một trăm nghìn"*).
- **Hậu kỳ FFmpeg đặc thù:**
  - Cắt khoảng lặng > `0.25s` & chuẩn hoá `loudnorm -16 LUFS`.
  - Chèn **Sticker Bình Luận Postfully** (`pos_x=48, pos_y=840`, `0.0–4.9s` ở Cảnh 1).
  - Chèn **Slide ảnh SP gọn góc trên trái** `top_left_compact` (`310×310`, `28:34`) từ Cảnh 2–4 (tránh che mặt người nói).
  - Bắt buộc đốt **Dòng miễn trừ trách nhiệm (Health Disclaimer)** ở Layer 1 đáy màn hình (`MarginV=46`, chữ trắng viền đen không hộp nền: *"Thực phẩm này không phải là thuốc và không có tác dụng thay thế thuốc chữa bệnh"*).

---

## 3. 9 Role Skill Mở Rộng Trong `role_skills/` (Ánh Xạ Sang Muse AI)

Ngoài 7 template thư mục chính, repo `Skill-Video-Veo` còn có 9 tệp Role Skill chuyên ngành để AI Agent nạp động:

| Tệp Role Skill gốc | Ngành hàng thực tế | Số cảnh × Thời lượng Muse | Đặc điểm kịch bản & Quy tắc khóa |
| :--- | :--- | :---: | :--- |
| `DoAnVat.MD` | Đồ ăn vặt / F&B UGC | 4–6 × 8–10s | Trùng bộ quy tắc v5 của `#003` (8 bối cảnh + tay cố định + bày biện món đi kèm). |
| `DoAnVat_POV_Voice.MD` | Đồ ăn vặt POV có Voice | 3 × 10s | Trùng bộ quy tắc của `#002` (Dual-Timeline 32–42 từ/10s, không hiện mặt). |
| `FlowFinalPipeline.MD` | Affiliate Xả kho đa biến thể | 3 × 10s | 6 phiên bản/SP (2 KOC × 3 phong cách: Xưởng / Quà Luxury / Macro B-Roll). |
| **`Kịch Bản Video Động Vật.MD`** *(⚠️ Tên file dễ nhầm)* | **Gym / Fitness / Sức khoẻ 3D CG (KHÔNG phải động vật)** | **5–7 × 10s** (`16:9`) | Nhân vật 3D hình người cơ bắp đỏ sẫm, mắt xanh phát sáng, không hiện mặt thật; chia 4 nhịp × 2.5s/cảnh (`Hook → Giải phẫu VFX → Giải pháp + cảnh IMG2VIDEO sản phẩm → Biến đổi + Disclaimer`). Không phụ đề/thoại trong prompt video. |
| `MC Giới thiệu.md` | Showroom / Nội thất / Vật liệu xây dựng | **5 × 10s** (`9:16`) | MC nữ chuyên nghiệp (20–25 từ/cảnh nói nối mạch): C1 Hook → C2 Ngồi cầm mẫu vật liệu → C3 Đứng cạnh phối cảnh → C4 B-Roll 3D 3 phòng mẫu (không MC) → C5 Ngoại cảnh showroom & CTA địa chỉ. |
| `Nhà máy sản xuất.md` | Gia dụng / Inox / Điện gia dụng (Quy trình nhà máy) | **6 × 8–10s** (`9:16`) | Reviewer mặc áo khoác phòng lab + lưới tóc trong dây chuyền robot; giới hạn ≤2 cảnh packshot; đủ 6 chặng: Hero → Dập khuôn/tia lửa → Cánh tay robot → Test thực tế (đổ nước chống dính...) → Hàng loạt trên băng chuyền → Đóng thùng kho pallet. |
| `Quần áo thú cưng.md` | Thời trang & Thức ăn thú cưng | **6–8 × 8–10s** (`9:16`) | **Cấm tiếng Việt, cấm lời thoại/chữ trong prompt video** (chỉ SFX + lo-fi). Khóa 1/6 bối cảnh + giống thú cưng (Poodle/Bichon/Mèo) + tay chủ. Quần áo (8 nhịp: Hook dễ thương → Unbox → Mặc đồ → Mặt trước → Mặt sau → Dạo phố → Đôi → Hero); Thức ăn (6 nhịp: Háo hức → Đổ bát → Macro hạt → Ăn → Liếm mép → Hero). |
| `Đồ ăn vặt 2.MD` | Kit pha chế / Trà sữa tự pha | 4–6 × 8–10s | Đạo diễn ảnh 4 lớp bắt buộc cho trà sữa: Bao bì → Nguyên liệu cận → Pha chế đơn giản → Ly thành phẩm; áp dụng luật đổi biến cảnh. |
| `Đồ ăn vặt sáng tạo.MD` | F&B UGC sáng tạo 10 góc máy | 4–6 × 8–10s | Cấm tham chiếu mơ hồ *"giống cảnh 1"*, bắt buộc nhúng đủ 3 khối khóa + xoay vòng 10 Creative Engine không lặp góc quay. |

---

## 4. Bốn Kho Tài Nguyên Phụ Trợ Tái Sử Dụng 100% Trên Muse AI

### 4.1 7 Mẫu Bảng Nhân Vật & Tách Trang Phục 2K (`Character_Sheet_Templates`)
Dùng trực tiếp cho API `POST /api/v1/characters/generate-sheet` chạy trên `muse-image`:

| # | Mã ID | Tỷ lệ | Cấu trúc khung hình | Ứng dụng tốt nhất |
| :---: | :--- | :---: | :--- | :--- |
| 1 | `sheet_6panel_studio` | `3:2` | Lưới 2×3: 3 toàn thân (Trước/Sau/Nghiêng 90°) + 3 cận mặt (Trước/3/4/Nghiêng) | KOC bán hàng (`#001`, `#007`) |
| 2 | `sheet_3d_pixar_story_15` | `3:4` | Tiểu sử + 12 mẫu màu + 4 góc toàn thân + 4 T-Pose + 4 biểu cảm mặt | Hoạt hình 3D, linh vật thương hiệu |
| 3 | `sheet_fullbody_5detail_zoom` | `16:9` | Nền trắng `#FFFFFF`: 4 góc toàn thân + cột phải 5 ô zoom macro phụ kiện | Thời trang, đồng phục, cosplay cần khóa tiểu tiết |
| 4 | `sheet_portrait_3body_menswear` | `16:9` | Nền trắng `#FFFFFF`: Trái 1 chân dung ngực (38%) + Phải 3 góc toàn thân (62%) | Thời trang nam, phim AI giữ nguyên mặt |
| 5 | `sheet_fashion_model_turnaround_5poses` | `4:5` | 4 góc đồ basic + 1 cận mặt beauty + 5 tư thế lookbook toàn thân | Mẫu gốc thời trang (`NV5`) cho `#004` |
| 6 | `sheet_wardrobe_4looks_accessories` | `4:5` | 3 góc Look 1 + 1 cận mặt + 4 ô Look 1–4 + 6 zoom phụ kiện + 10 chấm màu | Khóa tủ đồ 4 bộ cho `#004` |
| 7 | `sheet_deconstructed_product_flatlay` | `4:5` | Nền trắng `#FFFFFF` knolling 2 cột: Áo/Quần 3D bên trái + 3–4 phụ kiện bên phải | Tách sản phẩm thời trang sạch cho `#004`, `#006` |

### 4.2 16 Mẫu Phụ Đề Karaoke ASS (`Subtitle_Templates` — `SUB-001` → `SUB-016`)
Tất cả chạy thuần FFmpeg `libass` (chuẩn `PlayRes 1080×1920`, `Alignment=2`, `fade 150ms`), hỗ trợ **7 hiệu ứng chuyển động** (`karaoke_word`, `karaoke_smooth`, `pop_karaoke`, `keyword_highlight`, `dual_line_split`, `glow_neon`, `clean_fade`):

| Nhóm ngành | Danh sách mã mẫu | Đặc trưng hiển thị |
| :--- | :--- | :--- |
| **Karaoke Pro** | `SUB-001` (`default_karaoke_gold`), `SUB-002` (`capcut_mint_viral`), `SUB-003` (`fresh_emerald_smooth`) | Chữ trắng nổi viền đen, chạy sáng vàng `#FFE066` / xanh mint `#86EFAC` / ngọc lục bảo `#34D399`. |
| **TikTok Sales** | `SUB-004` (`tiktok_flash_sale_orange`), `SUB-005` (`factory_industrial_amber`), `SUB-006` (`hormozi_keyword_pop`) | Nảy chữ mạnh, tự tô màu vàng `#FACC15` + phóng to `112%` các từ khóa tiền/số/USP (`GIỎ`, `HÀNG`, `XƯỞNG`, `SỐC`, `MIỄN PHÍ`...). |
| **Box Banner** | `SUB-007` (`pill_box_dark_news`), `SUB-008` (`pill_box_red_deal`), `SUB-009` (`highlighter_yellow_black`) | Hộp nền bo (`BorderStyle=3`): xanh đêm 78%, đỏ deal 86%, hoặc nền vàng chữ đen nổi bật. |
| **Fashion Luxury** | `SUB-010` (`pastel_coquette_pink`), `SUB-011` (`luxury_champagne_gold`), `SUB-012` (`genz_purple_pink_pop`) | Tông hồng pastel `#FBCFE8`, vàng champagne `#FCD34D`, hồng tím GenZ. |
| **Tech / Modern** | `SUB-013` (`cyber_neon_cyan`), `SUB-014` (`dual_line_gold_split`), `SUB-015` (`center_product_focus`) | Phóng sáng neon cyan (`\blur1.6`), chia 2 tầng màu vàng/trắng, hoặc đẩy cao `MarginV=420`. |
| **Cinema Clean** | `SUB-016` (`cinema_minimal_warm`) | Giữ chữ thường tự nhiên (`uppercase: false`), chuyển mờ dịu `#FEF08A`. |

### 4.3 24 Mẫu Thumbnail Thương Mại & 16 Phong Cách AI (`Thumbnail_Templates`)
- **24 bố cục thương mại trên 9 ngành hàng:** Gia dụng (5), Giày dép (5), Thời trang nữ (4), Phụ kiện (2), GenZ Cute (2), Nam/Nữ Unisex (2), Túi xách (2), Mỹ phẩm (1), Điện tử & Y tế (1).
- **16 AI Styles (`ai_styles.json`):** `factory_creator_editorial`, `food_macro_magazine`, `luxury_gift_stilllife`, `kawaii_pastel`, `korean_scrapbook`, `fashion_lookbook`, `streetwear_flash`, `skincare_creator`, `kitchen_minimal`...
- **Quy trình trên Muse:** Sinh nền 9:16 bằng `muse-image` (kèm ảnh KOC + SP), FFmpeg ghép thêm khung 3 ảnh chi tiết (`290×290`, viền vàng `#FFE066`) + nhãn tiêu đề & giá đỏ; tùy chọn chèn `0.1s` đầu video làm ảnh bìa TikTok.

### 4.4 252 Mẫu Thời Trang OOTD (`FVT_001`–`FVT_252`) & 12 Visual Workflows (`wf_*.json`)
- **252 mẫu OOTD (`Fashion_Catalog/fashion_catalog.json`):** Phân loại theo 7 chủ đề (Công sở, Hẹn hò, Dự tiệc, Du lịch, Mùa đông Hàn Quốc, Dạo phố, Glow-up) kèm số cảnh, thời lượng, BPM và bối cảnh — chuyển thẳng sang kịch bản `muse-video` 2–4 cảnh.
- **12 Workflow đa bước sẵn có (`WorkFlow/saved_workflows/`):** Bao gồm `wf_factory_2k_3scenes_standard` (Nhà xưởng 3 cảnh chuẩn), `wf_ai_fashion_live_driving`, `wf_ai_fashion_transformation` (dù xoay), `wf_ceiling_fan_outfit_transition` (quạt trần POV), `wf_elevator_fashion_video`, `wf_elevator_mirror_outfit_check`, `wf_escalator_fashion_video`, `wf_office_fashion_lookbook`, `wf_subway_fashion_workflow`, `wf_lipstick_promo_motion`, `wf_building_timelapse` và `wf_cliproxy_gpt_grok_fashion_2k`. Khi chuyển sang Muse AI, mọi nút sinh ảnh/video trong graph JSON này chỉ cần trỏ tới endpoint `/v1/images/tasks` và `/v1/videos` của Muse Pool.
