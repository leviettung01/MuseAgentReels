# RENDER & HẬU KỲ — Template `04 - Overlay B-Roll 3 Tầng Pro`

## 1. Quy Trình 2 Bước Tự Động (0 API Mới • Chạy Offline 0đ)

### Bước 1 — Research & Lọc B-Roll 6–10 Video (ChoCode có sẵn + OpenCV YuNet Offline)
Gọi REST `POST /api/v1/broll/research` hoặc MCP `muse_broll_research`:
- Tải **6–10 video nguồn** cho sản phẩm (mặc định: `5` sản phẩm + `2` triệu chứng + `2` nguyên liệu) từ chỉ **4–6 ChoCode API calls** (tải thẳng qua CDN URL, không tốn thêm quota).
- Tự động quét OpenCV YuNet từng giây: loại sạch mọi đoạn có mặt người khác (`face_free=true`), tự tính `crop_expr` tránh chữ burn-in trên/dưới, và lưu vào kho dùng lại `data/broll_library/`.
- Gọi `allocate_broll_for_variants(variant_count=3..5)` để chia đều thành **3–5 timeline B-Roll khác nhau** (mỗi video nguồn chỉ lấy 1–2 đoạn ngắn `1.8–3.0s`, không bị trùng lặp 100% giữa các video cùng sản phẩm).

### Bước 2 — Render Final 1080p (Hoặc Fast Remux 10s Trên Video Có Sẵn)
```json
{
  "target_resolution": "1080x1920",
  "fps": 30,
  "encoder": "auto",
  "audio_loudnorm": true,
  "playback_speed": 1.04,
  "trim_scene_silence": true,
  "max_internal_pause_sec": 0.44,
  "smooth_transitions": false,
  "video_crossfade": false,
  "voice_clone_unify": true,
  "voice_clone_f0": true,
  "voice_clone_steps": 24,
  "voice_clone_cfg_rate": 0.55,
  "voice_consistency_match": true,
  "product_slide_overlay": {
    "enabled": false,
    "layout": "none",
    "images": []
  },
  "broll_overlay": {
    "enabled": true,
    "avoid_speaker_face": true,
    "card_w": 680,
    "card_h": 560,
    "radius": 34,
    "shadow_pad": 28,
    "fade_sec": 0.25,
    "min_chin_clearance": 68,
    "min_sub_clearance": 68,
    "overlays": []
  },
  "subtitle": {
    "enabled": true,
    "template_id": "SUB-002"
  },
  "comment_card": {
    "enabled": false
  },
  "health_disclaimer": {
    "enabled": false,
    "text": "Thực phẩm này không phải là thuốc và không có tác dụng thay thế thuốc chữa bệnh."
  }
}
```

## 2. Cơ Chế Khóa An Toàn Khung Hình `1080×1920`
- **Chống che mặt KOC (`avoid_speaker_face: true`):** `post_processor.py` tự quét `chin_y` của nhân vật đang nói trên các clip phân cảnh (có bảng dự phòng chuẩn cho `nv1..nv9`) và luôn khóa `card_y >= chin_y + 68px`.
- **Chống che phụ đề & thanh kích thước:** Tự chừa đáy an toàn `>= 68px` phía trên phụ đề ASS Karaoke (`SUB-002`, tự ngắt 4–6 từ/nhịp) và thanh kích thước thực tế Standard #20 (`DimSpec`).
- **Chống đè thẻ Comment:** Nếu bật `comment_card` (`0.0–5.5s`), mọi nhịp B-Roll trước `5.6s` sẽ tự động bị đẩy sang sau `5.6s` hoặc bỏ qua.
- **Fast Remux không tốn credit Muse:** Có thể gọi `POST /api/v1/jobs/{jid}/remux` (hoặc `POST /api/v1/broll/apply`) để gắn/đổi bộ B-Roll 3 tầng hoặc bật/đổi phụ đề chuyên nghiệp (`SUB-001`..`SUB-016`) trên bất kỳ video Final nào trong vài giây.
