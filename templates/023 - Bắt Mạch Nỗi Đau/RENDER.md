# RENDER & HẬU KỲ — Template `023 - Bắt Mạch Nỗi Đau & Chốt Mềm`

## 1. Thông Số Post-Production Khóa Chuẩn (Khớp Nhịp Người Thật `94–98%` Speech Duty)
```json
{
  "target_resolution": "1080x1920",
  "fps": 30,
  "encoder": "auto",
  "audio_loudnorm": true,
  "subtitle": { "enabled": false, "template_id": "SUB-001" },
  "product_slide_overlay": {
    "enabled": false,
    "layout": "health_center_showcase",
    "box_size": 650,
    "images": []
  },
  "comment_card": { "enabled": false },
  "health_disclaimer": {
    "enabled": false,
    "text": "Thực phẩm này không phải là thuốc và không có tác dụng thay thế thuốc chữa bệnh. Kết quả tùy cơ địa mỗi người."
  },
  "bgm": { "enabled": false, "file": "", "volume": 0.16 },
  "playback_speed": 1.07,
  "trim_scene_silence": true,
  "max_internal_pause_sec": 0.34,
  "smooth_transitions": false,
  "video_crossfade": false,
  "voice_clone_unify": true,
  "voice_clone_f0": true,
  "voice_clone_steps": 24,
  "voice_clone_cfg_rate": 0.55,
  "voice_consistency_match": true
}
```

## 2. Lưu Ý Quan Trọng Khi Render
1. **Giọng tự nhiên có hồn (`cfg_rate: 0.55`):** Hạ `voice_clone_cfg_rate` về `0.55` (`steps: 24`, `f0: true`) để giữ trọn độ ấm, nhấn nhá cảm xúc người thật mà không bị mượt giả kiểu AI.
2. **Bắt buộc `smooth_transitions: false` + `max_internal_pause_sec: 0.34`:** Tránh `post_processor.py` tự nâng khoảng lặng lên `0.95s`, giữ nhịp nói liên mạch sắc gọn (`94–98%` speech duty, nghỉ trung bình `0.23–0.28s`).
3. **Với nhóm Sức khỏe / TPCN:** Bật `health_disclaimer.enabled = true`. Nếu cần khung ảnh chứng minh/cận sản phẩm kiểu `@daumegym31`, bật `product_slide_overlay` với layout `health_center_showcase` (hoặc chèn ảnh cận hộp sản phẩm ở 2–3 giây cuối khi chốt giỏ hàng).
4. **QA 10/10 bắt buộc trước khi gửi:** Xuất lưới 12 khung hình + nghe trọn file MP3 từ đầu đến cuối; kiểm tra màu trang phục, độ chắc tay cầm (0% trôi nổi), 0% lặp chữ, 0% từ cấm chính sách.
