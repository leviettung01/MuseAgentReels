#!/usr/bin/env python3
"""
Standalone Cloudflare Tunnel daemon for Muse Agent Studio.
Runs cloudflared.exe in its own process lifecycle (separate from server.py) and
writes data/tunnel_state.json so server.py automatically adopts the exact same
HTTPS MCP URL across unlimited server restarts.
"""

import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import DATA_DIR, HOST, PORT, load_settings
from core.muse_tunnel import BIN_DIR, MUSE_TUNNEL, TUNNEL_LOG_FILE, TUNNEL_STATE_FILE, _TRYCF_RE


def _write_state(pid: int, mode: str, pub: str, started_at: int) -> None:
    tmp = TUNNEL_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(
            {
                "pid": pid,
                "mode": mode,
                "public_base_url": pub.rstrip("/"),
                "started_at": started_at,
                "saved_at": int(time.time()),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    os.replace(tmp, TUNNEL_STATE_FILE)


def main() -> None:
    exe = MUSE_TUNNEL.ensure_binary()
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    st = load_settings()
    token = str(st.get("cloudflare_tunnel_token") or "").strip()
    custom_url = str(st.get("public_mcp_base_url") or "").strip().rstrip("/")
    target_local = f"http://{HOST}:{PORT}"

    if token:
        mode = "named"
        cmd = [exe, "tunnel", "--no-autoupdate", "run", "--token", token]
    else:
        mode = "quick"
        cmd = [exe, "tunnel", "--no-autoupdate", "--url", target_local, "--protocol", "http2"]

    creationflags = 0x08000000 if os.name == "nt" else 0
    started_at = int(time.time())
    with TUNNEL_LOG_FILE.open("wb") as log_fh:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log_fh,
            creationflags=creationflags,
        )
        print(f"Started cloudflared ({mode}) PID={proc.pid}", flush=True)
        pub = custom_url if mode == "named" else ""
        if mode == "named":
            _write_state(proc.pid, mode, pub, started_at)
        saved = mode == "named"
        try:
            while proc.poll() is None:
                if not saved and TUNNEL_LOG_FILE.is_file():
                    raw = TUNNEL_LOG_FILE.read_bytes()[-65536:].decode("utf-8", errors="replace")
                    m = _TRYCF_RE.search(raw)
                    if m:
                        pub = m.group(0).rstrip("/")
                        _write_state(proc.pid, mode, pub, started_at)
                        saved = True
                        print(f"TUNNEL_READY={pub}", flush=True)
                time.sleep(0.5)
        except KeyboardInterrupt:
            proc.terminate()
        finally:
            try:
                proc.wait(timeout=4)
            except Exception:
                proc.kill()
            if TUNNEL_STATE_FILE.is_file():
                try:
                    cur = json.loads(TUNNEL_STATE_FILE.read_text(encoding="utf-8"))
                    if int(cur.get("pid") or 0) == proc.pid:
                        TUNNEL_STATE_FILE.unlink(missing_ok=True)
                except Exception:
                    pass


if __name__ == "__main__":
    main()
