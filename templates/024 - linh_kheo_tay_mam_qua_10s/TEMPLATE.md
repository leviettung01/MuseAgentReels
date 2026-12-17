# Linh Khéo Tay — Mâm quả cận tay 10s

Template cố định cho kênh Linh Khéo Tay. Mỗi video chỉ **1 cảnh, 10 giây**, dọc 9:16, máy cố định chính diện hơi cao, cận tay thao tác, không thấy mặt, không chữ trên hình. Tay xếp liên tục theo nhịp tăng tốc, giây 8 rút tay, 2 giây cuối giữ thành phẩm.

## Voice khóa cứng
Một giọng duy nhất cho mọi video: nữ Việt khoảng 28 tuổi, ấm/dịu/thân mật, tiếng Bắc rõ, đúng dấu, nhịp vừa, mỉm cười nhẹ; không giọng quảng cáo/hô bán hàng. Mỗi video đúng 1 câu voice 24–28 từ, đọc đúng nguyên văn 1 lần, kết thúc trước 9.0s.

## Cách dùng nhanh hôm sau
1. Chọn 1 chủ đề xếp được trong 10 giây.
2. Lấy 1 ảnh thật tham chiếu; chỉ truyền link file trực tiếp `.jpg/.png/.webp` vào `ref_images`.
3. Tạo file chủ đề JSON theo `topic.example.json`, chạy:
   `python3 build_payloads.py topic.json`
   Script sinh `anchor-args.json` và `job-args.template.json` (job còn thiếu `anchor_path`, điền sau khi compose Anchor).
4. `muse_compose_anchor`: không truyền `character_id`, `aspect_ratio: "9:16"`.
5. QC Anchor qua `public_preview_url` nếu backend trả link xem được.
6. `muse_job_create`: `template_id: "010_gia_dung"`, `character_id: ""`, `anchor_path` từ Anchor, `continuity_mode: "end_frame_chain"`, `preserve_prompt: true`, đúng 1 scene.
7. Poll job → tải final → QC frame/audio/transcript → đăng Reel bật nhãn AI → ghi publish log.

## Timeline chuẩn
- 0–1s: khay/đế trống, tay đưa vật đầu tiên vào khung.
- 1–3s: đặt đế/lớp nền + vật lớn làm điểm tựa.
- 3–6s: xếp vật vừa/nhỏ xen màu, cân hai bên.
- 6–8s: điểm hoa/chi tiết cuối, chỉnh cân.
- 8–10s: rút tay, giữ thành phẩm.

## Khóa vật lý
Mọi vật phải được cầm lên trước khi di chuyển, được đỡ chống trọng lực, chạm xuống có bóng tiếp xúc và lún/ổn định nhẹ. Cấm lơ lửng, teleport, morph, nhân đôi, xuyên qua nhau, thừa ngón.
