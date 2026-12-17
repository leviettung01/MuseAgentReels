# RENDER SPEC — GIA DỤNG PRO (`021_gia_dung_thuc_chien`)

- **Khung hình & Tốc độ khung**: `1080x1920` (`9:16`), `30 FPS`, H.264 (`libx264` / NVENC).
- **Chế độ liên kết cảnh**: `anchor_locked` (khóa đồng nhất nhân vật + sản phẩm thật `1:1` đã bóc hộp + bối cảnh đặc trưng theo 7 Archetype A–G xuyên suốt 4 cảnh).
- **Tự động phân luồng 7 Archetype & Xoay vòng 10 Hook + 4 Chốt Deal**:
  - Phân tích `product.title`, `product.description` và `custom_topic` để chọn đúng 1 trong 7 Archetype (`tabletop_hand_tool`, `combo_stack_tabletop`, `floor_appliance_living`, `standing_rack_furniture`, `wall_curtain_decor`, `flexible_footwear_wearable`, `consumable_wipe_household`).
  - Xoay vòng 10 mẫu Hook mở đầu và 4 mẫu Chốt Deal bằng tổ hợp hash định danh + nhóm sản phẩm để sản xuất hàng loạt không bao giờ trùng lặp kịch bản.
  - Khi rơi vào `Hook 1` (thách giá mua 10 cái) hoặc `Hook 2` (hỏi lệch giá tùy nick), tự động kích hoạt `comment_card` (`0.0–4.2s`) chuẩn TikTok Reply.
- **Tốc độ phát (`playback_speed`)**: `1.0` (`31–35 chữ/cảnh`, phát âm tròn vành rõ chữ, khớp `100%` khẩu hình).
- **Hậu kỳ cắt âm (`_extract_speech_segments`)**:
  - `trim_scene_silence = true`, ngưỡng `-34.5 dBFS`, đệm bảo vệ âm đầu `85ms` & âm cuối `95ms`, `max_internal_pause_sec = 0.45`.
- **Chữ số → Chữ Tiếng Việt**: Tự động chuyển `100%` con số sang chữ Tiếng Việt trên cả lời thoại AI và phụ đề Karaoke (`SUB-001`).
- **Ảnh góc sản phẩm (`product_slide_overlay`)**: `top_left_compact` (`300px`), hiển thị từ Cảnh 2 đến hết video.
