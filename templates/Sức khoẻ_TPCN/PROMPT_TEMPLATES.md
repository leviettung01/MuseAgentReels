# CẤU TRÚC KỊCH BẢN & THAM SỐ TUỲ BIẾN — TEMPLATE #007 SỨC KHOẺ & TPCN (V2.0)

Xem tài liệu chi tiết tại `ROLE_SKILL.md` và cấu trúc 6 kịch bản mẫu cho AI tại `KICH_BAN.md`.

## Các tham số tuỳ biến chính trong `template_config.json` / `template_options`
- `"script_mode"`:
  - `"auto_diverse"` *(Mặc định)*: Tự động xoay vòng đa dạng cả 6 khung kịch bản (xen kẽ Hook Trực Tiếp Không CMT & Rep CMT Postfully).
  - `"all_no_cmt"`: Chỉ dùng 3 khung Hook Trực Tiếp không chèn ảnh CMT (`challenge_dare`, `mistake_warning`, `symptom_checklist`).
  - `"all_with_cmt"`: Chỉ dùng 3 khung Rep CMT khách hàng có Sticker Postfully (`reverse_complaint_cmt`, `pain_confession_cmt`, `skeptic_deal_cmt`).
  - Hoặc khoá cứng 1 khung cụ thể: `"challenge_dare"`, `"reverse_complaint_cmt"`, `"pain_confession_cmt"`, `"skeptic_deal_cmt"`, `"mistake_warning"`, `"symptom_checklist"`.
- `"comment_card_style"`:
  - `"postfully_reply"` *(Mặc định)*: Sticker trắng chuẩn 100% `https://postfully.app/tools/tiktok-comment-generator/` (đuôi vát 45° sát mép trái, avatar `#CCD6DD`, auto-fit width, Emoji màu).
  - `"postfully_reply_dark"`: Phiên bản nền tối Dark Mode chuẩn Postfully.
  - `"tiktok_white_clean"`: Hộp quote trắng bo tròn căn giữa màn hình (kiểu câu trích dẫn gọn).
- `"comment_header_lang"`: `"vi"` (`Trả lời bình luận của ...`) hoặc `"en"` (`Reply to ...'s comment`).
- `"comment_pos_x"` / `"comment_pos_y"`: Mặc định `"48"` (căn trái tự nhiên như gắn sticker thật trên TikTok) và `840` (ngang ngực trên bàn tư vấn, không che mặt).
- `"skip_thumbnail"`: `true` (Vào thẳng cảnh 1 tự nhiên, không chèn Thumbnail 0.1s).
- `"postprocess_speech_continuity"`: `true` (Tự chạy Whisper + RMS 10ms cắt khoảng lặng & lọc từ lặp khi ghép Final 60FPS).
- `"trim_scene_silence"`: `true` (`max_internal_pause_sec = 0.16`) — cắt gọn khoảng lặng cuối cảnh để dứt câu chuyển cảnh luôn.
- **Biểu cảm & Giọng đọc chuẩn hệ thống**: Gương mặt tươi tắn rạng rỡ, phấn khởi, giàu năng lượng lôi cuốn (không nhăn mày), nói rõ ràng dứt khoát và tuyệt đối không cười thành tiếng.
