# 🩺 ROLE SKILL & BỘ HOOK NẶNG VIDEO SỨC KHOẺ / TPCN V2.7 (TEMPLATE #007)

## 1. Nhân Vật NV8 (Voice Mẫu 003), Khóa Frame Đầu I2V & Luật Chống Vi Phạm TikTok

- **Nhân vật mặc định**: **`nv8` — Nam Trung Niên Tư Vấn Sức Khoẻ** kết hợp giọng **`v03_nv8_tu_nhien_mau003`** (Giọng nam trung niên miền Bắc tự nhiên Mẫu 003, ấm rõ chữ, nhịp nói chuẩn 44–49 âm tiết/10s đọc đủ 100% câu chữ + `speech_tempo = 1.0`).
- **Khóa Frame Đầu (`use_first_frame_i2v: true`)**: Mọi cảnh video đều lấy ảnh 2K nhân vật cầm sản phẩm làm Frame đầu tiên (`abra_i2v_10s`), giữ cố định tuyệt đối bối cảnh, áo và sản phẩm.
- **Tuyệt đối tuân thủ chính sách TikTok Shop**:
  - **CẤM 100%** trang phục bác sĩ, áo blouse trắng dược sĩ, áo phẫu thuật scrubs, ống nghe, bảng tên y tế, quầy thuốc tây bệnh viện/phòng khám.
  - Chỉ sử dụng trang phục đời thường lịch sự: áo sơ mi cộc tay xanh nhạt, sơ mi đũi cổ tàu, áo polo trung niên gọn gàng tại bàn trà gỗ, kệ hũ thủy tinh thảo mộc hoặc phòng khách ấm cúng.
  - **CẤM TUYỆT ĐỐI** nói *"toàn đánh giá 5 sao / năm sao / 5*"* trong lời thoại — bắt buộc thay bằng *"khách hàng phản hồi tích cực khen nức nở"*.
  - **CẤM TUYỆT ĐỐI** đọc bất kỳ con số giá tiền hay khoảng giá nào (*68k, 78k, chưa tới 100k...*) — Cảnh 4 chỉ cần chốt nhẹ: *"hôm nay giá tốt, các bác bấm vào giỏ hàng tham khảo nha!"*.
  - **TƯƠI NHƯNG NGHIÊM TÚC & CHUYỂN CẢNH LUÔN**: Nói rõ ràng, dứt khoát; giữ gương mặt tươi tắn rạng rỡ, phấn khởi, giàu năng lượng lôi cuốn (không nhăn mày/cau có) và tuyệt đối không phát ra tiếng cười (*haha/hihi*); dứt câu chuyển cảnh ngay.

## 2. Cấu Trúc 4 Tầng Đời Thường & Bộ 6 Khung Hook Nặng (`video mẫu/hook mới`)

1. **Cảnh 1 (0–10s)**:
   - Nếu là **video đọc comment (có Sticker CMT Postfully ở trên màn hình)**: **PHẢI đọc rõ nguyên văn câu comment đang hiện trên sticker ở 0–5s đầu trước**, sau đó mới đốp chát trả lời và dẫn tiếp vào kịch bản!
   - Nếu là Hook trực tiếp (không có Sticker CMT): Tung **Hook Nặng** dứt khoát (*Thách đố cược thẳng mặt "bao nhiêu cái cũng được luôn" / "không bay bay mới là chuyện lạ đấy"*).
2. **Cảnh 2 (10–20s)**: Trò chuyện dân dã sát nỗi khổ sinh hoạt (*ôm bụng chạy nhà vệ sinh, đánh rắm bùm bụp, đêm bé khò khè sụt sịt há mồm thở, ăn đồ lạnh ê buốt răng...*) & chỉ cách dùng giản dị dễ hiểu.
3. **Cảnh 3 (20–30s)**: Kể thành phần thảo dược tự nhiên theo văn nói mộc mạc (*"thành phần toàn thảo dược lành tính thôi, như là... trong này, đấy có cả... nữa"*) + liều dùng ngắn gọn.
4. **Cảnh 4 (30–40s)**: Nhắc *khách hàng phản hồi tích cực khen nức nở trong giỏ hàng* + trợ giá mở bán *chả đáng bao nhiêu, hết sale giá lại thay đổi* + chỉ giỏ hàng góc trái.

## 3. Đồ Họa Hậu Kỳ Chuẩn Gọn Sạch (`60 FPS`)

- **Ảnh phụ sản phẩm ở góc trên (`top_left_compact`, `310px` tại `28:34`)**: Chỉ hiển thị gọn trên góc trái phía trên từ Cảnh 2 trở đi — **tuyệt đối không đặt ảnh lớn giữa màn hình che khuất người và sản phẩm trên tay nhân vật**.
- **Sticker Bình Luận Postfully (`tiktok_comment_card.py`)**: Bong bóng trắng `#FFFFFF` khử răng cưa `4x`, đuôi thoại vát 45° sát mép trái ở đầu Cảnh 1 cho các kịch bản Rep CMT.
- **Dòng khuyến cáo Random 2 dòng (Chữ trắng `#FFFFFF` viền đen sắc nét, không hộp nền đen)**: Tự động xoay vòng ngẫu nhiên các câu miễn trừ trách nhiệm chuẩn ngành TPCN ở sát đáy khung hình.

---

## QUY TẮC BẮT BUỘC KÍCH THƯỚC SẢN PHẨM GIA DỤNG & ĐỒ VẬT (Standard #20 — Áp Dụng Mọi Template Cũ & Mới)

Đối với **TẤT CẢ sản phẩm gia dụng, đồ vật vật lý** (đồ bếp, hộp/kệ/chậu, ví da, đồng hồ, giày dép, phụ kiện, đồ chơi, đèn, dụng cụ...) nếu trong **mô tả sản phẩm / thông số kỹ thuật có Kích thước thực tế**, BẮT BUỘC tuân thủ đủ **2 yêu cầu sau** (chống vi phạm TikTok Shop AI *"Thiếu kích thước sản phẩm"*):

1. **Gắn dòng thông số `KT:` cố định ở GÓC DƯỚI màn hình (AI TikTok OCR quét được 100%):**
   - Định dạng ngắn gọn đúng thông số thật từ mô tả sản phẩm: **`KT: 5x5x5cm`** *(VD: `KT: 11.2x9x1.5cm`, `KT: 36x20cm`, `KT: Dài 40cm`, `KT: Ø28cm`, `KT: Size 38-42 (Đế 3cm)` — tuyệt đối không bịa số đo sai lệch)*.
   - Hiển thị xuyên suốt video ở **góc dưới màn hình** (`post_production.product_dimensions`: `alignment: 3` góc dưới phải, `font_size: 34`, chữ trắng đậm trên nền tối mờ bán trong suốt `BorderStyle=3`), **không quá to che hình nhưng đủ sắc nét để AI TikTok quét nhận diện ngay lập tức**.
2. **Đề cập trực tiếp thông số kích thước trong lời thoại kịch bản giới thiệu:**
   - BẮT BUỘC nhắc rõ thông số kích thước thực tế trong phần giới thiệu sản phẩm (Cảnh 1 hoặc Cảnh 2) bằng **khẩu ngữ tiếng Việt chuẩn TTS** (Standard #7: viết chữ đầy đủ `xen-ti-mét`, `mi-li-mét`, `mét`, không viết tắt `cm`/`mm` trong `voice_text`).
   - *Ví dụ:* *"Mẫu này có kích thước thực tế dài năm, rộng năm, cao năm xen-ti-mét, cầm rất vừa tay và chuẩn form y như mô tả nhé."*
