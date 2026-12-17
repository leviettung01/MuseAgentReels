# ROLE SKILL — SK 1 (CHUYÊN GIA TƯ VẤN SỨC KHỎE 1-1 • BÁN THÂN BÀN TƯ VẤN • NHỊP NHANH 1.22X)

1. **Hình tượng nhân vật & Bối cảnh thích ứng theo từng dòng sản phẩm sức khỏe**:
   - Đứng hoặc ngồi tư thế thẳng thanh lịch sau bàn tư vấn (`waist-up medium consultation portrait`), khóa đồng nhất 100% nhân vật và hậu cảnh xuyên suốt 4 cảnh (`anchor_locked`).
   - Tự động chọn đúng không gian theo bản chất sản phẩm:
     - *Đông y / Trà thảo mộc / Dưỡng sinh*: Phòng trà tư vấn Đông y gỗ óc chó ấm cúng, ánh đèn vàng nhẹ bokeh sâu, có chén trà sứ nhỏ gọn phía góc dưới mặt bàn.
     - *Vitamin / Khoáng chất / Dinh dưỡng hiện đại*: Studio tư vấn dinh dưỡng sáng thoáng, ánh nắng dịu qua rèm voan trắng, kệ gỗ sồi cùng cây xanh tự nhiên bokeh `f/2.0`.
     - *Mỹ phẩm / Kem phục hồi da thảo dược*: Không gian tư vấn da liễu – thảo dược thanh nhã, bàn đá sáng tối giản.

2. **Tỉ lệ sản phẩm thật `1:1` & Cử chỉ khóa tay xuyên suốt 4 cảnh**:
   - **Tay trái (phía phải màn hình)** giữ gọn và ổn định **duy nhất 1 lọ/hộp sản phẩm thật đã bóc màng co** ở đúng kích thước vật lý `1:1` tham chiếu với bàn tay và khuôn mặt nhân vật, nhãn chính hướng thẳng về ống kính không bị ngón tay che khuất.
   - **Tay phải (phía trái màn hình)** dẫn dắt toàn bộ cảm xúc lời thoại:
     - *Cảnh 1*: Hơi nghiêng người đồng cảm, cử chỉ mở bàn tay nhấn nhịp nỗi đau.
     - *Cảnh 2*: Liệt kê nhóm triệu chứng thứ hai rồi xoay lòng bàn tay giới thiệu thẳng sản phẩm trên tay trái.
     - *Cảnh 3*: Phong thái chuyên gia sắc sảo, đếm nhẹ các đầu ngón tay tương ứng từng hoạt chất/thảo dược chủ chốt.
     - *Cảnh 4*: Gật đầu chân thành khuyên dùng sớm rồi **chỉ ngón tay dứt khoát xuống góc dưới bên trái màn hình** khi chốt *"bấm vào bên tay trái chốt luôn nhé"*.

3. **Biểu cảm & Nhịp giọng chuẩn SK 1**:
   - Gương mặt sáng, tỉnh táo, tràn đầy năng lượng chuyên gia **nhưng tuyệt đối KHÔNG cười nhe răng, KHÔNG cười mỉm kéo dài, KHÔNG cười thành tiếng**.
   - Phát âm tròn vành rõ chữ ở mức `32–35 chữ/cảnh` (nhịp nói gốc đều mượt ~`3.7 âm tiết/giây` kết thúc trước `9.2s`), sau đó hậu kỳ tăng tốc đồng bộ `1.22x` (`max_internal_pause_sec = 0.28`) tạo cảm giác dứt khoát, cuốn hút, khớp `100%` khẩu hình trong **`~28 giây`**.

---

## QUY TẮC BẮT BUỘC KÍCH THƯỚC SẢN PHẨM GIA DỤNG & ĐỒ VẬT (Standard #20 — Áp Dụng Mọi Template Cũ & Mới)

Đối với **TẤT CẢ sản phẩm gia dụng, đồ vật vật lý** (đồ bếp, hộp/kệ/chậu, ví da, đồng hồ, giày dép, phụ kiện, đồ chơi, đèn, dụng cụ...) nếu trong **mô tả sản phẩm / thông số kỹ thuật có Kích thước thực tế**, BẮT BUỘC tuân thủ đủ **2 yêu cầu sau** (chống vi phạm TikTok Shop AI *"Thiếu kích thước sản phẩm"*):

1. **Gắn dòng thông số `KT:` cố định ở GÓC DƯỚI màn hình (AI TikTok OCR quét được 100%):**
   - Định dạng ngắn gọn đúng thông số thật từ mô tả sản phẩm: **`KT: 5x5x5cm`** *(VD: `KT: 11.2x9x1.5cm`, `KT: 36x20cm`, `KT: Dài 40cm`, `KT: Ø28cm`, `KT: Size 38-42 (Đế 3cm)` — tuyệt đối không bịa số đo sai lệch)*.
   - Hiển thị xuyên suốt video ở **góc dưới màn hình** (`post_production.product_dimensions`: `alignment: 3` góc dưới phải, `font_size: 34`, chữ trắng đậm trên nền tối mờ bán trong suốt `BorderStyle=3`), **không quá to che hình nhưng đủ sắc nét để AI TikTok quét nhận diện ngay lập tức**.
2. **Đề cập trực tiếp thông số kích thước trong lời thoại kịch bản giới thiệu:**
   - BẮT BUỘC nhắc rõ thông số kích thước thực tế trong phần giới thiệu sản phẩm (Cảnh 1 hoặc Cảnh 2) bằng **khẩu ngữ tiếng Việt chuẩn TTS** (Standard #7: viết chữ đầy đủ `xen-ti-mét`, `mi-li-mét`, `mét`, không viết tắt `cm`/`mm` trong `voice_text`).
   - *Ví dụ:* *"Mẫu này có kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét, cầm rất vừa tay và chuẩn form y như mô tả nhé."*
