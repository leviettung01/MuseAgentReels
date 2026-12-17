# RENDER SPEC — SK 1 (`022_sk1_chuyen_gia_suc_khoe`)

- **Video tham chiếu chuẩn**: `1738568768494208854_nv3_v1.mp4` (`27.9s`, `1080x1920`, `30 FPS`).
- **Khung hình & Tốc độ khung**: `1080x1920` (`9:16`), `30 FPS`, H.264 (`libx264` / NVENC).
- **Chế độ liên kết cảnh**: `anchor_locked` (khóa chặt khuôn mặt, trang phục, bối cảnh phòng tư vấn và 1 sản phẩm thật tỉ lệ `1:1` trên tay trái xuyên suốt 4 cảnh).
- **Tốc độ xuất hậu kỳ (`playback_speed`)**: **`1.22`** (đồng bộ `setpts=PTS/1.22` + `atempo=1.22` bảo toàn cao độ giọng tự nhiên, rút gọn 4 cảnh 10s xuống **`~27.5–28.5s`** nhanh gọn cuốn hút, khớp `100%` khẩu hình và phụ đề Karaoke).
- **Cắt khoảng lặng 16kHz PCM (`_extract_speech_segments`)**:
  - `trim_scene_silence = true`, ngưỡng `-34.5 dBFS`, đệm bảo vệ âm đầu `85ms` & âm cuối `95ms` (tuyệt đối không cắt mất chữ đầu/cuối).
  - `max_internal_pause_sec = 0.28` (siết mượt nhịp nghỉ giữa câu cho hơi thở chuyên gia liền mạch không hụt nhịp).
- **Chữ số → Chữ Tiếng Việt**: Tự động quy đổi `100%` con số thành chữ Tiếng Việt trên cả lời thoại AI và phụ đề Karaoke (`SUB-001`).
- **Ảnh góc sản phẩm (`product_slide_overlay`)**: `top_left_compact` (`310px`), viền trắng gọn, trình chiếu tối đa 3 ảnh sản phẩm/thành phần/giấy kiểm định sạch policy (không mặt người lạ, không chữ cấm) từ Cảnh 2 đến hết video.
