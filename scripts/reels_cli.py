#!/usr/bin/env python3
"""
Muse Auto Upload — Standalone CLI script for 100% browser-based Facebook Reels automation.
Communicates with the local Muse Agent Studio server (http://127.0.0.1:18630).

Examples:
  python scripts/reels_cli.py status
  python scripts/reels_cli.py scan --profile VIA_01
  python scripts/reels_cli.py import-pages pages.txt --profile VIA_01
  python scripts/reels_cli.py schedule --video "D:\\...\\custom_nv0_v1.mp4" --pages fbp_123 --caption "Mẹo hay" --comment "Link: https://s.shopee.vn/xxx"
  python scripts/reels_cli.py schedule-folder "D:\\Muse AI\\muse_agent_studio\\data\\final_videos\\nv0" --pages fbp_123,fbp_456 --mode distribute --dedupe profile
  python scripts/reels_cli.py queue --status pending
  python scripts/reels_cli.py dispatch rq_abc1234567 --dry-run
  python scripts/reels_cli.py scheduler on
  python scripts/reels_cli.py scheduler off
"""

import argparse
import json
import pathlib
import sys
import requests

BASE = "http://127.0.0.1:18630"


def _headers(base: str) -> dict[str, str]:
    r = requests.get(f"{base}/api/v1/ui-bootstrap", timeout=5)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['api_key']}", "Content-Type": "application/json"}


def main() -> None:
    ap = argparse.ArgumentParser(description="Muse Auto Upload — Reels Browser Automation CLI")
    ap.add_argument("--base", default=BASE, help="Studio server URL (default http://127.0.0.1:18630)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Xem trạng thái scheduler & Chrome Extension đang kết nối")

    p_scan = sub.add_parser("scan", help="Quét danh sách Fanpage từ Chrome Extension đang mở")
    p_scan.add_argument("--profile", default="", help="Tên Chrome profile (VD: VIA_01)")

    p_pages = sub.add_parser("pages", help="Liệt kê danh sách Fanpage trong sổ")
    p_pages.add_argument("--selected", default="all", choices=["all", "1", "0"])

    p_imp = sub.add_parser("import-pages", help="Nhập hàng loạt Fanpage từ file text (Tên|fb_page_id|bm_id|profile|niche|quota)")
    p_imp.add_argument("file", help="Đường dẫn file .txt")
    p_imp.add_argument("--profile", default="VIA_01")

    p_sch = sub.add_parser("schedule", help="Xếp lịch 1 video lên 1 hoặc nhiều Page (nối đuôi slot trống)")
    p_sch.add_argument("--video", required=True, help="Đường dẫn file MP4")
    p_sch.add_argument("--pages", required=True, help="Danh sách page_id ngăn cách dấu phẩy")
    p_sch.add_argument("--caption", default="")
    p_sch.add_argument("--comment", default="")
    p_sch.add_argument("--ai-label", action="store_true")
    p_sch.add_argument("--mode", default="distribute", choices=["distribute", "all_pages"])
    p_sch.add_argument("--dedupe", default="page", choices=["page", "profile", "none"])
    p_sch.add_argument("--preview", action="store_true")

    p_sf = sub.add_parser("schedule-folder", help="Xếp lịch toàn bộ file .mp4 trong 1 thư mục")
    p_sf.add_argument("folder", help="Thư mục chứa file .mp4")
    p_sf.add_argument("--pages", required=True)
    p_sf.add_argument("--caption", default="")
    p_sf.add_argument("--comment", default="")
    p_sf.add_argument("--mode", default="distribute", choices=["distribute", "all_pages"])
    p_sf.add_argument("--dedupe", default="page", choices=["page", "profile", "none"])
    p_sf.add_argument("--preview", action="store_true")

    p_q = sub.add_parser("queue", help="Xem danh sách hàng đợi Up Reels")
    p_q.add_argument("--status", default="all", choices=["all", "pending", "active", "published", "failed", "cancelled"])
    p_q.add_argument("--limit", type=int, default=50)

    p_d = sub.add_parser("dispatch", help="Đẩy đăng ngay 1 mục hàng đợi sang Chrome Extension")
    p_d.add_argument("queue_id")
    p_d.add_argument("--dry-run", action="store_true", help="Chạy thử tới trước nút Đăng, không xuất bản thật")
    p_d.add_argument("--profile", default="")

    p_sc = sub.add_parser("scheduler", help="Bật hoặc tắt Local Scheduler")
    p_sc.add_argument("state", choices=["on", "off"])

    args = ap.parse_args()
    h = _headers(args.base)

    if args.cmd == "status":
        r = requests.get(f"{args.base}/api/v1/reels/status", headers=h, timeout=10)
    elif args.cmd == "scan":
        r = requests.post(f"{args.base}/api/v1/reels/pages/scan", headers=h, json={"profile_name": args.profile}, timeout=60)
    elif args.cmd == "pages":
        r = requests.get(f"{args.base}/api/v1/reels/pages?selected={args.selected}", headers=h, timeout=10)
    elif args.cmd == "import-pages":
        txt = pathlib.Path(args.file).read_text(encoding="utf-8")
        r = requests.post(f"{args.base}/api/v1/reels/pages/bulk", headers=h, json={"text": txt, "profile_name": args.profile}, timeout=20)
    elif args.cmd == "schedule":
        ep = "preview" if args.preview else "batch"
        payload = {
            "videos": [{"video_path": args.video, "caption": args.caption, "comment_text": args.comment, "mark_ai_generated": args.ai_label}],
            "page_ids": [x.strip() for x in args.pages.split(",") if x.strip()],
            "mode": args.mode,
            "dedupe_scope": args.dedupe,
        }
        r = requests.post(f"{args.base}/api/v1/reels/queue/{ep}", headers=h, json=payload, timeout=20)
    elif args.cmd == "schedule-folder":
        ep = "preview" if args.preview else "batch"
        mp4s = sorted(pathlib.Path(args.folder).rglob("*.mp4"))
        if not mp4s:
            print("Không tìm thấy file .mp4 nào trong thư mục.", file=sys.stderr)
            sys.exit(1)
        payload = {
            "videos": [{"video_path": str(p), "caption": args.caption, "comment_text": args.comment} for p in mp4s if not p.name.endswith(".rendering.mp4")],
            "page_ids": [x.strip() for x in args.pages.split(",") if x.strip()],
            "mode": args.mode,
            "dedupe_scope": args.dedupe,
        }
        r = requests.post(f"{args.base}/api/v1/reels/queue/{ep}", headers=h, json=payload, timeout=30)
    elif args.cmd == "queue":
        r = requests.get(f"{args.base}/api/v1/reels/queue?status={args.status}&limit={args.limit}", headers=h, timeout=10)
    elif args.cmd == "dispatch":
        r = requests.post(f"{args.base}/api/v1/reels/queue/{args.queue_id}/dispatch-now", headers=h, json={"dry_run": args.dry_run, "profile_name": args.profile}, timeout=20)
    elif args.cmd == "scheduler":
        r = requests.post(f"{args.base}/api/v1/reels/scheduler", headers=h, json={"enabled": args.state == "on"}, timeout=10)
    else:
        return

    print(f"HTTP {r.status_code}")
    try:
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))
    except Exception:
        print(r.text)


if __name__ == "__main__":
    main()
