# ROLE SKILL — Template `019 - Bàn Trà Chuyên Gia (Sức khỏe & Mỹ phẩm)`

## 1. Tổng Quan & Kịch Bản Áp Dụng
- Template 019 (Phân tích từ bố cục Bàn Trà Chuyên Gia): Liệt kê trực diện biểu hiện sinh hoạt đời thường → Khoét sâu bất tiện lặp lại → Đưa tên SP + Công nghệ/Xuất xứ + Cận cảnh kết cấu viên/kem → Hướng dẫn liều dùng Sáng–Tối cụ thể → Dặn sinh hoạt khoa học & chốt 'bấm vào giỏ hàng bên tay trái, giá tốt các bác tham khảo nha'. Hết chữ cắt cảnh ngay lập tức.
- Luôn tuân thủ trọn vẹn Bộ Quy Tắc Sản Xuất Chuẩn (`data/tts_vietnamese_rules.md`: Standard #7 TTS 6 nhóm, #8 Khẩu ngữ 8–15 chữ/câu, #13 5 giây đầu rõ chữ, #14 Khóa chính tả nhãn 100%, #16 Khóa tỷ lệ thực tế 1:1, #20 Kích thước sản phẩm gia dụng/đồ vật).
- Xem khung kịch bản chi tiết tại `KICH_BAN.md` trong cùng thư mục template.

---

## QUY TẮC BẮT BUỘC KÍCH THƯỚC SẢN PHẨM GIA DỤNG & ĐỒ VẬT (Standard #20 — Áp Dụng Mọi Template Cũ & Mới)

Đối với **TẤT CẢ sản phẩm gia dụng, đồ vật vật lý** (đồ bếp, hộp/kệ/chậu, ví da, đồng hồ, giày dép, phụ kiện, đồ chơi, đèn, dụng cụ...) nếu trong **mô tả sản phẩm / thông số kỹ thuật có Kích thước thực tế**, BẮT BUỘC tuân thủ đủ **2 yêu cầu sau** (chống vi phạm TikTok Shop AI *"Thiếu kích thước sản phẩm"*):

1. **Gắn dòng thông số `KT:` cố định ở GÓC DƯỚI màn hình (AI TikTok OCR quét được 100%):**
   - Định dạng ngắn gọn đúng thông số thật từ mô tả sản phẩm: **`KT: 5x5x5cm`** *(VD: `KT: 11.2x9x1.5cm`, `KT: 36x20cm`, `KT: Dài 40cm`, `KT: Ø28cm`, `KT: Size 38-42 (Đế 3cm)` — tuyệt đối không bịa số đo sai lệch)*.
   - Hiển thị xuyên suốt video ở **góc dưới màn hình** (`post_production.product_dimensions`: `alignment: 3` góc dưới phải, `font_size: 34`, chữ trắng đậm trên nền tối mờ bán trong suốt `BorderStyle=3`), **không quá to che hình nhưng đủ sắc nét để AI TikTok quét nhận diện ngay lập tức**.
2. **Đề cập trực tiếp thông số kích thước trong lời thoại kịch bản giới thiệu:**
   - BẮT BUỘC nhắc rõ thông số kích thước thực tế trong phần giới thiệu sản phẩm (Cảnh 1 hoặc Cảnh 2) bằng **khẩu ngữ tiếng Việt chuẩn TTS** (Standard #7: viết chữ đầy đủ `xen-ti-mét`, `mi-li-mét`, `mét`, không viết tắt `cm`/`mm` trong `voice_text`).
   - *Ví dụ:* *"Mẫu này có kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét, cầm rất vừa tay và chuẩn form y như mô tả nhé."*
