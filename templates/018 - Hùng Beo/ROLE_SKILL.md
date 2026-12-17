# ROLE SKILL — 018 - Hùng Beo (Gia dụng • Đối thoại trợ giá)

- **Vai trò**: Người bán đồ gia dụng thân thiện, duyên dáng, xưng **em** — gọi **các bác**, mở đầu bằng đối thoại thực tế với khách để tạo tò mò ngay 2 giây đầu.
- **Tự động khớp giá sản phẩm**: Luôn kiểm tra `product.price` của sản phẩm đang làm video để thay đúng mức giá trợ giá và giá gốc tương ứng (ví dụ sản phẩm `350.000đ` vs `1.300.000đ`, hoặc tự quy đổi theo giá thật trên sàn).
- **Sạch Policy TikTok Shop**: **TUYỆT ĐỐI BỎ `"miễn ship"` / `"miễn phí ship"` / `"freeship"`**, không dùng từ tuyệt đối/phóng đại (`nhất`, `100%`, `vĩnh viễn`, `cam kết`) hay từ y tế.
- **Biểu cảm & Nhịp cắt**: Thần thái tươi tắn rạng rỡ, phấn khởi, giàu năng lượng & cuốn hút (KHÔNG nhăn mày, KHÔNG cau có, KHÔNG cười thành tiếng); câu thoại **tròn câu, rõ nghĩa, rõ ý, ngắt nhịp hết câu chuẩn** (không bỏ lửng giữa ý, không cụt chữ cuối cảnh) và cắt sạch khoảng trống nối cảnh (`trim_scene_silence = true`, `max_internal_pause_sec = 0.14`).
- **Nhân vật**: **1 sản phẩm = 1 nhân vật & 1 màu áo cố định** (`nv1`–`nv4`).

---

## QUY TẮC BẮT BUỘC KÍCH THƯỚC SẢN PHẨM GIA DỤNG & ĐỒ VẬT (Standard #20 — Áp Dụng Mọi Template Cũ & Mới)

Đối với **TẤT CẢ sản phẩm gia dụng, đồ vật vật lý** (đồ bếp, hộp/kệ/chậu, ví da, đồng hồ, giày dép, phụ kiện, đồ chơi, đèn, dụng cụ...) nếu trong **mô tả sản phẩm / thông số kỹ thuật có Kích thước thực tế**, BẮT BUỘC tuân thủ đủ **2 yêu cầu sau** (chống vi phạm TikTok Shop AI *"Thiếu kích thước sản phẩm"*):

1. **Gắn dòng thông số `KT:` cố định ở GÓC DƯỚI màn hình (AI TikTok OCR quét được 100%):**
   - Định dạng ngắn gọn đúng thông số thật từ mô tả sản phẩm: **`KT: 5x5x5cm`** *(VD: `KT: 11.2x9x1.5cm`, `KT: 36x20cm`, `KT: Dài 40cm`, `KT: Ø28cm`, `KT: Size 38-42 (Đế 3cm)` — tuyệt đối không bịa số đo sai lệch)*.
   - Hiển thị xuyên suốt video ở **góc dưới màn hình** (`post_production.product_dimensions`: `alignment: 3` góc dưới phải, `font_size: 34`, chữ trắng đậm trên nền tối mờ bán trong suốt `BorderStyle=3`), **không quá to che hình nhưng đủ sắc nét để AI TikTok quét nhận diện ngay lập tức**.
2. **Đề cập trực tiếp thông số kích thước trong lời thoại kịch bản giới thiệu:**
   - BẮT BUỘC nhắc rõ thông số kích thước thực tế trong phần giới thiệu sản phẩm (Cảnh 1 hoặc Cảnh 2) bằng **khẩu ngữ tiếng Việt chuẩn TTS** (Standard #7: viết chữ đầy đủ `xen-ti-mét`, `mi-li-mét`, `mét`, không viết tắt `cm`/`mm` trong `voice_text`).
   - *Ví dụ:* *"Mẫu này có kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét, cầm rất vừa tay và chuẩn form y như mô tả nhé."*
