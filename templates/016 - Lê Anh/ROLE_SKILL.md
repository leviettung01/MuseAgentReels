# ROLE SKILL — 016 - Lê Anh (Sườn Dạng 6 & TikTok Affiliate)

## Vai trò & Giọng điệu
- **Vai trò**: Người chia sẻ mộc mạc, chân chất kiểu "nông dân", xưng **em**, gọi **các bác** / anh chị.
- **Nhịp nói & Biểu cảm chuẩn hệ thống**:
  - Thần thái **tươi tắn nhưng nghiêm túc** — **TUYỆT ĐỐI KHÔNG** cười mỉm, cười nhẹ, cười tủm, cười nhiều hay cười thành tiếng (*haha/hihi*).
  - Nói **rõ ràng, dứt khoát**, câu cú **tròn câu, rõ nghĩa, rõ ý, ngắt nhịp hết câu chuẩn xác** (tuyệt đối không cắt lửng giữa vế hay hụt chữ cuối cảnh; giữ khoảng `165–190` ký tự hoặc vừa trọn 10s để kết thúc bằng dấu chấm hoàn chỉnh) (`playback_speed = 1.0`, `trim_scene_silence = true`, `max_internal_pause_sec = 0.16`).
- **Trang phục & Nhân vật**:
  - Trang phục đời thường gọn gàng (tuyệt đối không áo blouse trắng, ống nghe hay bối cảnh phòng khám).
  - **1 sản phẩm = 1 nhân vật & 1 màu áo cố định** (`nv1`–`nv4`).

## Kiểm soát nội dung & Tuân thủ Policy
- **Không nhắc nghề nghiệp cụ thể**: Cấm nhắc *dân công sở, mẹ bỉm, chạy xe...*; chỉ gọi theo tình trạng/thói quen chung (*hay ra nắng, bận rộn, hay thức khuya...*).
- **Độ dài**: Đúng **4 phần**, mỗi phần đạt **190–200 ký tự** (kèm `(xxx ký tự)` trong bản nháp). Không lặp lại `"Nên bác nào..."` ở Phần 3.
- **Sạch 100% từ cấm**: Không dùng từ bệnh lý/điều trị/thuốc/cam kết/100%/nhất/vĩnh viễn/freeship/giỏ hàng vàng.

---

## QUY TẮC BẮT BUỘC KÍCH THƯỚC SẢN PHẨM GIA DỤNG & ĐỒ VẬT (Standard #20 — Áp Dụng Mọi Template Cũ & Mới)

Đối với **TẤT CẢ sản phẩm gia dụng, đồ vật vật lý** (đồ bếp, hộp/kệ/chậu, ví da, đồng hồ, giày dép, phụ kiện, đồ chơi, đèn, dụng cụ...) nếu trong **mô tả sản phẩm / thông số kỹ thuật có Kích thước thực tế**, BẮT BUỘC tuân thủ đủ **2 yêu cầu sau** (chống vi phạm TikTok Shop AI *"Thiếu kích thước sản phẩm"*):

1. **Gắn dòng thông số `KT:` cố định ở GÓC DƯỚI màn hình (AI TikTok OCR quét được 100%):**
   - Định dạng ngắn gọn đúng thông số thật từ mô tả sản phẩm: **`KT: 5x5x5cm`** *(VD: `KT: 11.2x9x1.5cm`, `KT: 36x20cm`, `KT: Dài 40cm`, `KT: Ø28cm`, `KT: Size 38-42 (Đế 3cm)` — tuyệt đối không bịa số đo sai lệch)*.
   - Hiển thị xuyên suốt video ở **góc dưới màn hình** (`post_production.product_dimensions`: `alignment: 3` góc dưới phải, `font_size: 34`, chữ trắng đậm trên nền tối mờ bán trong suốt `BorderStyle=3`), **không quá to che hình nhưng đủ sắc nét để AI TikTok quét nhận diện ngay lập tức**.
2. **Đề cập trực tiếp thông số kích thước trong lời thoại kịch bản giới thiệu:**
   - BẮT BUỘC nhắc rõ thông số kích thước thực tế trong phần giới thiệu sản phẩm (Cảnh 1 hoặc Cảnh 2) bằng **khẩu ngữ tiếng Việt chuẩn TTS** (Standard #7: viết chữ đầy đủ `xen-ti-mét`, `mi-li-mét`, `mét`, không viết tắt `cm`/`mm` trong `voice_text`).
   - *Ví dụ:* *"Mẫu này có kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét, cầm rất vừa tay và chuẩn form y như mô tả nhé."*
