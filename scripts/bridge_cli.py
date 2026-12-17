#!/usr/bin/env python3
"""
Agent Bridge CLI — 2-way communication helper between Antigravity ('anti') and Meta Muse AI ('muse')
via Muse Agent Studio (http://127.0.0.1:18630).

Examples:
  python scripts/bridge_cli.py ask "Bạn đang thấy bao nhiêu Page trên tab Facebook?" --subject "Kiểm tra số Page" --wait 25
  python scripts/bridge_cli.py inbox --as anti --wait 20
  python scripts/bridge_cli.py reply msg_a1b2c3d4e5 "Đã cập nhật selector xong!"
  python scripts/bridge_cli.py history --thread all --limit 40
  python scripts/bridge_cli.py clear --thread default
"""

import argparse
import json
import sys
from typing import Any

import requests

BASE = "http://127.0.0.1:18630"

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def _headers(base: str) -> dict[str, str]:
    r = requests.get(f"{base}/api/v1/ui-bootstrap", timeout=5)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['api_key']}", "Content-Type": "application/json"}


def _parse_data(raw: str) -> Any:
    if not raw or not raw.strip():
        return None
    return json.loads(raw)


def _dump(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser(description="Muse Agent Studio — 2-Way Agent Bridge CLI")
    ap.add_argument("--base", default=BASE, help="Studio server URL (default http://127.0.0.1:18630)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ask = sub.add_parser("ask", help="Gửi câu hỏi/tin nhắn (mặc định: anti -> muse)")
    p_ask.add_argument("body", help="Nội dung tin nhắn")
    p_ask.add_argument("--sender", default="anti", choices=["anti", "muse", "user"])
    p_ask.add_argument("--to", default="muse", choices=["anti", "muse", "user", "all"])
    p_ask.add_argument("--subject", default="")
    p_ask.add_argument("--kind", default="question", choices=["question", "reply", "request", "report", "note"])
    p_ask.add_argument("--thread", default="default")
    p_ask.add_argument("--data-json", default="", help="Chuỗi JSON đính kèm")
    p_ask.add_argument("--wait", type=float, default=0.0, help="Chờ reply tối đa (0..30s)")

    p_in = sub.add_parser("inbox", help="Kiểm tra hộp thư đến (long-polling)")
    p_in.add_argument("--as", dest="recipient", default="anti", choices=["anti", "muse", "user"])
    p_in.add_argument("--wait", type=float, default=0.0, help="Thời gian chờ long-poll (0..30s)")
    p_in.add_argument("--thread", default="all")
    p_in.add_argument("--limit", type=int, default=20)
    p_in.add_argument("--mark-read", action="store_true")

    p_rep = sub.add_parser("reply", help="Trả lời một tin nhắn theo message_id")
    p_rep.add_argument("message_id", help="ID tin nhắn gốc (VD: msg_1234567890)")
    p_rep.add_argument("body", help="Nội dung trả lời")
    p_rep.add_argument("--sender", default="anti", choices=["anti", "muse", "user"])
    p_rep.add_argument("--to", default="muse", choices=["anti", "muse", "user", "all"])
    p_rep.add_argument("--thread", default="default")
    p_rep.add_argument("--data-json", default="")

    p_hist = sub.add_parser("history", help="Xem lịch sử hội thoại")
    p_hist.add_argument("--thread", default="all")
    p_hist.add_argument("--limit", type=int, default=40)

    p_st = sub.add_parser("status", help="Đổi trạng thái 1 tin nhắn")
    p_st.add_argument("message_id")
    p_st.add_argument("state", choices=["unread", "read", "replied", "closed"])

    p_clr = sub.add_parser("clear", help="Xóa tin nhắn trong 1 luồng (hoặc 'all')")
    p_clr.add_argument("--thread", default="default")

    args = ap.parse_args()
    base = args.base.rstrip("/")
    hdrs = _headers(base)

    if args.cmd == "ask":
        payload: dict[str, Any] = {
            "sender": args.sender,
            "recipient": args.to,
            "body": args.body,
            "subject": args.subject,
            "kind": args.kind,
            "thread_id": args.thread,
            "wait_reply_seconds": args.wait,
        }
        data = _parse_data(args.data_json)
        if data is not None:
            payload["data"] = data
        r = requests.post(f"{base}/api/v1/agent-bridge/send", headers=hdrs, json=payload, timeout=max(10, args.wait + 15))
        r.raise_for_status()
        _dump(r.json())
    elif args.cmd == "inbox":
        params = {
            "recipient": args.recipient,
            "wait_seconds": args.wait,
            "thread_id": args.thread,
            "limit": args.limit,
            "mark_read": str(args.mark_read).lower(),
        }
        r = requests.get(f"{base}/api/v1/agent-bridge/messages", headers=hdrs, params=params, timeout=max(10, args.wait + 15))
        r.raise_for_status()
        _dump(r.json())
    elif args.cmd == "reply":
        payload = {
            "sender": args.sender,
            "recipient": args.to,
            "reply_to": args.message_id,
            "kind": "reply",
            "body": args.body,
            "thread_id": args.thread,
        }
        data = _parse_data(args.data_json)
        if data is not None:
            payload["data"] = data
        r = requests.post(f"{base}/api/v1/agent-bridge/send", headers=hdrs, json=payload, timeout=15)
        r.raise_for_status()
        _dump(r.json())
    elif args.cmd == "history":
        r = requests.get(
            f"{base}/api/v1/agent-bridge/messages",
            headers=hdrs,
            params={"thread_id": args.thread, "limit": args.limit},
            timeout=10,
        )
        r.raise_for_status()
        _dump(r.json())
    elif args.cmd == "status":
        r = requests.post(
            f"{base}/api/v1/agent-bridge/messages/{args.message_id}/status",
            headers=hdrs,
            json={"status": args.state},
            timeout=10,
        )
        r.raise_for_status()
        _dump(r.json())
    elif args.cmd == "clear":
        r = requests.delete(f"{base}/api/v1/agent-bridge/threads/{args.thread}", headers=hdrs, timeout=10)
        r.raise_for_status()
        _dump(r.json())


if __name__ == "__main__":
    main()
