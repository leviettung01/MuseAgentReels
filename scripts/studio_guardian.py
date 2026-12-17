"""Zero-token background guardian for Muse Agent Studio.
Replaces AI-waking crons (30m status report + 2h 3-channel monitor + account keepalive check)
so the main AI agent sleeps at 0 tokens while jobs render or idle.
"""
import datetime
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

ROOT = str(pathlib.Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.config import load_settings
from core.telegram_bridge import send_text


def _vn_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))


def _api_get(path: str, timeout: int = 15) -> dict:
    key = load_settings()["api_key"]
    req = urllib.request.Request(f"http://127.0.0.1:18630{path}", headers={"X-API-Key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _send_daytime_report() -> None:
    now = _vn_now()
    # Strictly silent 20:00–08:00 VN
    if not (8 <= now.hour < 20):
        return
    try:
        h = _api_get("/api/v1/health")
    except Exception as exc:
        send_text(f"⚠️ Muse Agent Studio health check lỗi ({now:%H:%M} VN): {exc}")
        return
    live = h.get("accounts_live", 0)
    tot = h.get("accounts_total", 0)
    running = h.get("jobs_running", 0)
    comp = h.get("jobs_completed", 0)
    jtot = h.get("jobs_total", 0)
    disk = h.get("disk_free_gb", "?")
    alert = f"\n⚠️ Tài khoản Muse dưới mức 5 live ({live}/{tot}) — anh nạp thêm giúp em nhé!" if live < 5 else ""
    send_text(
        f"📊 TIẾN ĐỘ TỰ ĐỘNG ({now:%H:%M} VN • 0-Token Guardian):\n"
        f"• Studio: OK • Ổ đĩa trống: `{disk} GB` • Muse AI: `{live}/{tot} LIVE`.\n"
        f"• Hàng đợi render: `{running}` đang chạy (`{comp}/{jtot}` đã hoàn tất).{alert}"
    )


def _check_watch_channels() -> None:
    now = _vn_now()
    try:
        env = dict(os.environ, PYTHONPATH=ROOT)
        py = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
        out = subprocess.check_output(
            [py, os.path.join(ROOT, "scripts", "check_daumegym31.py")],
            cwd=ROOT,
            env=env,
            text=True,
            timeout=90,
        ).strip()
        if "NEW_VIDEOS_FOUND" in out and (8 <= now.hour < 20):
            send_text(f"🔔 PHÁT HIỆN VIDEO MỚI TỪ KÊNH THEO DÕI ({now:%H:%M} VN):\n{out[:1200]}")
    except Exception:
        pass


def main() -> None:
    last_report_slot = ""
    last_channel_slot = ""
    print("[studio_guardian] Started (0-token mode: 60m daytime report + 2h channel monitor)", flush=True)
    while True:
        try:
            now = _vn_now()
            # Daytime status report once per hour at :00 (08:00–19:00 VN) when idle or active
            r_slot = f"{now:%Y%m%d_%H}"
            if 8 <= now.hour < 20 and now.minute < 3 and r_slot != last_report_slot:
                last_report_slot = r_slot
                _send_daytime_report()

            # Multi-channel monitor every 2 hours at :15
            c_slot = f"{now:%Y%m%d}_{now.hour // 2}"
            if now.hour % 2 == 0 and 14 <= now.minute <= 18 and c_slot != last_channel_slot:
                last_channel_slot = c_slot
                _check_watch_channels()
        except Exception as exc:
            print(f"[studio_guardian] loop error: {exc}", flush=True)
        time.sleep(45)


if __name__ == "__main__":
    main()
