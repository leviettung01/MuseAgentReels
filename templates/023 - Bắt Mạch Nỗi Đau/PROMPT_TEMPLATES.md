# PROMPT TEMPLATES — Template `023 - Bắt Mạch Nỗi Đau & Chốt Mềm`

## 1. Quy Tắc Tạo Ảnh Gốc Khóa Cứng (`anchor_locked`)
- **Tỉ lệ:** `9:16` dọc, medium close-up bán thân qua bàn tư vấn/bàn nhà ở thật.
- **Tín nhiệm trong 0.5 giây đầu (Authority Backdrop):**
  - Nhóm thảo dược/sức khỏe: kệ gỗ trưng hũ thảo mộc / phòng tư vấn gọn sáng; bàn trước mặt đặt hộp sản phẩm dựng thẳng rõ nhãn + ly/chén trà hoặc vỉ sản phẩm thật.
  - Nhóm gia dụng: không gian bếp/phòng khách thật sáng thoáng, đặt sẵn bối cảnh ứng dụng thực tế trên bàn.
- **Quy tắc tay cầm 1:1:** 1 tay giữ chắc sản phẩm thật ở tầm ngực (ngón cái và các ngón tay tiếp xúc vật lý rõ ràng vào thân/viền sản phẩm — KHÔNG cầm 2 tay cứng đơ như nâng tạ); tay còn lại để **HOÀN TOÀN TỰ DO** phục vụ diễn xuất khớp câu thoại.
- **Không vẽ chữ/phụ đề rác** vào ảnh gốc.

## 2. Cấu Trúc Video Prompt Chuẩn Cho Từng Cảnh (`S1–S5`, 10s/cảnh)

```text
Vertical 9:16, 10s. Strictly locked tripod medium close-up camera (ZERO zoom-in, ZERO scene switch, ZERO background shift, ZERO outfit change) matching {LOCKED_ENV_FROM_ANCHOR} identically.

LOCKED EYE-HAND-PRODUCT INTERPLAY: Throughout ALL 10 seconds with ZERO floating props, {HOLDING_HAND} keeps continuous real physical fingertip grip on {PRODUCT_NAME} at chest height (never releasing into mid-air, never spawning duplicate items), while {FREE_HAND} performs lively, authentic body language strictly synced to each spoken phrase and warm eye glances between product and camera.

SCENE {N} PERFORMANCE: {SCENE_SPECIFIC_ACTION}

Speaking directly to the camera with genuine soulful real-human warmth, everyday conversational intimacy, crisp Vietnamese enunciation, and exact lip-sync in a {VOICE_PROFILE} (natural warm friend/mentor sharing real experience, brisk continuous flow ~4.0-4.2 syllables/sec, zero robotic AI stiffness, zero monotone reading):
[0.0-3.3s] ({EMOTION_1}): "{CLAUSE_1_8_TO_15_WORDS}"
[3.45-6.6s] ({EMOTION_2}): "{CLAUSE_2_8_TO_15_WORDS}"
[6.75-9.4s] ({EMOTION_3}): "{CLAUSE_3_8_TO_15_WORDS}"

NO robotic AI tone, NO dead pauses, NO repeated/stuttered words, NO floating product, NO extra duplicate objects appearing, NO text or subtitles rendered inside the generated video.
```

## 3. Gợi Ý Hành Động Từng Cảnh (`SCENE_SPECIFIC_ACTION`)
- **Cảnh 1 (Bắt triệu chứng & Chẩn gốc):** Ánh mắt đồng cảm nhìn thẳng; tay rảnh chỉ nhẹ vào đúng vị trí bất tiện (cổ vai, vùng má, hoặc chỉ xuống món đồ trên bàn) hoặc thực hiện thao tác mở màn tự nhiên (nghiêng/rót/khoe cận) ở 0–3s đầu.
- **Cảnh 2 (Phá thói quen sai):** Nhíu nhẹ mày chân thành, tay rảnh làm nhanh cử chỉ mô phỏng thói quen sai rồi xua nhẹ dứt khoát; tay giữ sản phẩm nâng nhẹ 3–5cm giới thiệu giải pháp.
- **Cảnh 3 (Cơ chế & Đếm 3–5 điểm thật):** Nét mặt điềm đạm tự tin; mắt liếc nhanh xuống sản phẩm rồi quay lại ống kính; tay rảnh giơ lên đếm dứt khoát từng đầu ngón tay khớp với 3–5 thành phần/chi tiết đang đọc.
- **Cảnh 4 (Lặp chân dung & Neo độ dôi):** Gật đầu khẳng định nhẹ, tay rảnh mở lòng bàn tay hướng về sản phẩm trên bàn rồi làm cử chỉ nhấn số ngày/độ tiện lợi rõ ràng.
- **Cảnh 5 (Gỡ nỗi lo & Chốt mềm):** Nụ cười ấm áp chân thành, gật nhẹ tạo cảm giác an tâm tuyệt đối; 2.5 giây cuối tay rảnh lướt mềm chỉ xuống góc trái phía dưới màn hình (vị trí giỏ hàng).

## 4. Quy Tắc Phòng Lỗi Bắt Buộc Trong Prompt
1. **KHÔNG viết từ tiếng Việt trong dấu ngoặc chỉ dẫn tiếng Anh** (tránh Muse đọc nhầm thành lời thoại phụ).
2. **KHÔNG dùng từ khóa phủ định gây hiệu ứng "voi hồng"** (VD: muốn giữ áo kem thì chỉ mô tả đúng màu kem ấm, không nhắc từ "xanh/rêu" ngay cả sau chữ NEVER).
3. **Mỗi cảnh đúng `33–37` âm tiết tiếng Việt**, chia 3 nhịp cách nhau `0.15s` (`0.0–3.3s`, `3.45–6.6s`, `6.75–9.4s`) để hậu kỳ đạt mật độ lời `94–98%`.
