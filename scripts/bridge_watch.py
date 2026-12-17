#!/usr/bin/env python3
"""
Instant long-poll watcher for Antigravity ('anti') on the Agent Bridge.
Loops calling /api/v1/agent-bridge/messages?recipient=anti&wait_seconds=25 until
at least one unread message arrives (or --max-seconds expires), then prints the
messages as JSON and exits so Antigravity wakes up automatically (<1s latency).
"""

import argparse
import json
import sys
import time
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
    return {"Authorization": f"Bearer {r.json()['api_key']}"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--as", dest="recipient", default="anti")
    ap.add_argument("--max-seconds", type=int, default=900, help="Default 15 minutes")
    ap.add_argument("--poll-seconds", type=int, default=25)
    args = ap.parse_args()

    base = args.base.rstrip("/")
    deadline = time.time() + max(10, args.max_seconds)
    hdrs = None

    while time.time() < deadline:
        rem = max(1, min(args.poll_seconds, int(deadline - time.time())))
        try:
            if not hdrs:
                hdrs = _headers(base)
            r = requests.get(
                f"{base}/api/v1/agent-bridge/messages",
                headers=hdrs,
                params={"recipient": args.recipient, "thread_id": "all", "wait_seconds": rem, "limit": 20},
                timeout=rem + 15,
            )
            if r.status_code == 401:
                hdrs = None
                continue
            r.raise_for_status()
            data = r.json()
            if data.get("unread_count", 0) > 0:
                print(json.dumps({"event": "new_messages", **data}, ensure_ascii=False, indent=2))
                return
        except Exception as exc:
            # Brief backoff if server is restarting
            hdrs = None
            time.sleep(2.0)

    print(json.dumps({"event": "timeout", "waited_seconds": args.max_seconds}, ensure_ascii=False))


if __name__ == "__main__":
    main()
