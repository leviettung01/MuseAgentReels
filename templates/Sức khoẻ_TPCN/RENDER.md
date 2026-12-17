# HƯỚNG DẪN RENDER & CHỌN KỊCH BẢN — TEMPLATE #007 SỨC KHOẺ & TPCN (V2.0)

1. **Khởi tạo dự án & Sinh kịch bản đa dạng (Mặc định xoay vòng 6 khung kịch bản AI)**:
   ```powershell
   python flow_final_pipeline/scripts/product_crawler_bridge.py 1738158146037843775 --template 007 --videos-per-char 6 --force-prompts
   ```
2. **Tuỳ chọn khoá riêng 1 chế độ kịch bản cụ thể (`--script-mode`)**:
   - Chỉ tạo kịch bản Hook Trực Tiếp (Không CMT):
     ```powershell
     python flow_final_pipeline/scripts/product_crawler_bridge.py 1738158146037843775 --template 007 --script-mode all_no_cmt --force-prompts
     ```
   - Chỉ tạo kịch bản Thách đố tự tin (`challenge_dare`) hoặc Rep CMT Trách yêu (`reverse_complaint_cmt`):
     ```powershell
     python flow_final_pipeline/scripts/product_crawler_bridge.py 1738158146037843775 --template 007 --script-mode reverse_complaint_cmt --force-prompts
     ```
3. **Render Ảnh Ref 2K + 4 Phân cảnh 10s Đa Luồng Đa Tài Khoản (Mỗi tài khoản gắn Proxy riêng)**:
   ```powershell
   python flow_final_pipeline/scripts/run_all_7_videos_mt.py 1738158146037843775
   ```
4. **Hậu kỳ tự động trong `build_final.py`**:
   - Phân tích lại giọng nói từng cảnh bằng `speech_continuity_postproc.py` (Whisper `word_timestamps` + RMS 10ms), cắt bỏ khoảng lặng đầu/cuối/giữa câu và cắt từ lặp.
   - Với các biến thể có CMT (`reverse_complaint_cmt`, `pain_confession_cmt`, `skeptic_deal_cmt`), đóng bộ Sticker Bình Luận chuẩn `postfully.app` (`tiktok_comment_card.py`) căn lề trái khớp đúng thời lượng đọc câu hỏi ở Cảnh 1.
   - Đóng khung Slide Bảng thành phần góc trên trái ở Cảnh 2–4 + Phụ đề Karaoke + Khuyến cáo TPCN chuẩn Policy ở 1080p 60FPS.
