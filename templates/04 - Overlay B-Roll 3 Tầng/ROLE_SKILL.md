# ROLE SKILL — Template `04 - Overlay B-Roll 3 Tầng Pro`

## 1. Bản Chất & Mục Tiêu
- **Kết hợp 2 sức mạnh:** (1) KOC AI ngồi bối cảnh chuyên gia giữ nhận diện kênh xuyên suốt 4 cảnh (`anchor_locked`, 100% giọng gốc thống nhất Seed-VC) + (2) **Lớp phủ B-Roll 3 Tầng** bo góc viền trắng đổ bóng chuẩn CapCut Affiliate đồng bộ từng nhịp lời thoại để tăng mạnh độ tin cậy và tỷ lệ giữ chân (retention).
- **Tối ưu 0 API mới:** Dùng duy nhất **ChoCode TikTok API** có sẵn (4–6 calls/SP, tải **6–10 video gốc** qua CDN trực tiếp) + kho tái sử dụng `data/broll_library/` + ảnh PDP thật (Ken Burns) + bộ lọc mặt **OpenCV YuNet chạy offline 0đ**.

## 2. Năm Điều Khoản Sắt Bắt Buộc (Zero-Tolerance Rules)
1. **KHÔNG CHE MẶT NHÂN VẬT ĐANG NÓI (Speaker Face-Safe Shield):**
   - Khung B-Roll (`680×560`, bo góc `34px`) **TUYỆT ĐỐI KHÔNG** chạm vào cằm hoặc khuôn mặt KOC đang nói.
   - Hệ thống tự động đo tọa độ `chin_y` của nhân vật bằng OpenCV trên các frame gốc và khóa cứng `card_y >= chin_y + 68px`, đồng thời giữ khoảng trống tối thiểu `>= 68px` phía trên phụ đề Karaoke CapCut (tự thu chiều cao card nếu khoảng trống hẹp).
   - Khi thiết kế ảnh Anchor cho Template `04`, luôn bố cục đầu & vai KOC nằm gọn ở nửa trên khung hình (`y = 160..820`), tạo khoảng ngực/bàn thoáng ở nửa dưới (`y = 850..1500`) để thẻ B-Roll nổi bật tự nhiên.
2. **TRÁNH TỐI ĐA LỘ MẶT NGƯỜI KHÁC TRONG B-ROLL (`0% Other-Person Face`):**
   - Mọi clip B-Roll tải về đều đi qua `scan_broll_clip_segments()` (OpenCV YuNet): **loại bỏ ngay các khoảng giây phát hiện khuôn mặt người khác**.
   - Ưu tiên tuyệt đối các góc quay: **POV bàn tay mở hộp (hands-only)**, **cận vỉ/viên/tem nhãn**, **cận cảnh thảo mộc/nguyên liệu**, **góc quay sau lưng / bóng mờ (back-view / silhouette)**, **mô phỏng 3D sạch** hoặc **ảnh thật PDP chạy Ken Burns**.
3. **CHỐNG TRÙNG LẶP GIỮA 3–5 VIDEO CÙNG SẢN PHẨM (Pool 6–10 Video):**
   - Mỗi sản phẩm tải **6–10 video nguồn** (VD: 5 video sản phẩm + 2 triệu chứng + 2 nguyên liệu) thay vì bám chặt 1–2 clip.
   - Hàm `allocate_broll_for_variants()` tự động cắt **mỗi nguồn chỉ 1–2 đoạn ngắn (`1.8s–3.0s`)** và xoay vòng nguồn/timestamp khác nhau giữa các biến thể V1–V5 của cùng sản phẩm, kết hợp đổi tốc độ nhẹ (`1.04x–1.08x`), tắt 100% âm gốc (`-an`) và cân nhẹ màu (`eq`) để tránh quét Reused/Unoriginal Content.
4. **SẠCH 100% CHÍNH SÁCH TIKTOK SHOP (Policy & Sensitive Visual Guard):**
   - **Cấm tuyệt đối trong B-Roll:** hình ảnh nội tạng/giải phẫu ghê rợn, máu, vết thương hở, mụn mủ/nấm da cận cảnh quá đà, kim tiêm/thuốc kê đơn, bác sĩ giả danh, da thịt hở hang quá mức, Before/After phi thực tế, logo TikTok/Shopee/Lazada/Zalo/SĐT hoặc chữ cấm burn-in (*"chữa khỏi 100%", "đặc trị", "freeship", "giỏ vàng"*).
   - Với các triệu chứng nhạy cảm (da liễu nặng, phụ khoa, trĩ...), **KHÔNG lấy clip TikTok thô** mà dùng ảnh minh họa ẩn dụ sạch Policy + hiệu ứng Ken Burns.
   - **Cấm tuyệt đối trong lời thoại:** tuân thủ trọn vẹn Standard #7 (TTS 6 nhóm), #8 (Khẩu ngữ 8–15 chữ/câu), #13 (5s đầu đọc từ tốn rõ chữ), #14 (khóa chính tả nhãn 100%), #16 (khóa kích thước thật 1:1), #20 (hiển thị thanh kích thước thực tế AIGC).
5. **PHỤ ĐỀ CAPCUT CHUYÊN NGHIỆP LUÔN BẬT (`SUB-002`):**
   - Mặc định bật `"has_subtitles": true` với preset **`SUB-002` (CapCut Mint Pop-In Karaoke)** hoặc **`SUB-001` / `SUB-014`**, tự động ngắt cụm gọn **4–6 từ/nhịp** để không bao giờ tràn 2–3 dòng lộn xộn và không bị thẻ B-Roll che khuất.

---

## QUY TẮC BẮT BUỘC KÍCH THƯỚC SẢN PHẨM GIA DỤNG & ĐỒ VẬT (Standard #20 — Áp Dụng Mọi Template Cũ & Mới)

Đối với **TẤT CẢ sản phẩm gia dụng, đồ vật vật lý** (đồ bếp, hộp/kệ/chậu, ví da, đồng hồ, giày dép, phụ kiện, đồ chơi, đèn, dụng cụ...) nếu trong **mô tả sản phẩm / thông số kỹ thuật có Kích thước thực tế**, BẮT BUỘC tuân thủ đủ **2 yêu cầu sau** (chống vi phạm TikTok Shop AI *"Thiếu kích thước sản phẩm"*):

1. **Gắn dòng thông số `KT:` cố định ở GÓC DƯỚI màn hình (AI TikTok OCR quét được 100%):**
   - Định dạng ngắn gọn đúng thông số thật từ mô tả sản phẩm: **`KT: 5x5x5cm`** *(VD: `KT: 11.2x9x1.5cm`, `KT: 36x20cm`, `KT: Dài 40cm`, `KT: Ø28cm`, `KT: Size 38-42 (Đế 3cm)` — tuyệt đối không bịa số đo sai lệch)*.
   - Hiển thị xuyên suốt video ở **góc dưới màn hình** (`post_production.product_dimensions`: `alignment: 3` góc dưới phải, `font_size: 34`, chữ trắng đậm trên nền tối mờ bán trong suốt `BorderStyle=3`), **không quá to che hình nhưng đủ sắc nét để AI TikTok quét nhận diện ngay lập tức**.
2. **Đề cập trực tiếp thông số kích thước trong lời thoại kịch bản giới thiệu:**
   - BẮT BUỘC nhắc rõ thông số kích thước thực tế trong phần giới thiệu sản phẩm (Cảnh 1 hoặc Cảnh 2) bằng **khẩu ngữ tiếng Việt chuẩn TTS** (Standard #7: viết chữ đầy đủ `xen-ti-mét`, `mi-li-mét`, `mét`, không viết tắt `cm`/`mm` trong `voice_text`).
   - *Ví dụ:* *"Mẫu này có kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét, cầm rất vừa tay và chuẩn form y như mô tả nhé."*
