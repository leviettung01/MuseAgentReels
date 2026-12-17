import collections
import hashlib
import hmac
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time
from typing import Any

import requests

from .config import DATA_DIR, HOST, PORT, load_settings, push_log, save_settings

BIN_DIR = DATA_DIR / "bin"
BIN_DIR.mkdir(parents=True, exist_ok=True)
CLOUDFLARED_EXE = BIN_DIR / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
TUNNEL_STATE_FILE = DATA_DIR / "tunnel_state.json"
TUNNEL_LOG_FILE = BIN_DIR / "cloudflared.log"
CLOUDFLARED_WIN_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
_TRYCF_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.I)
_LHR_HOST_RE = re.compile(r"\b[a-z0-9-]+\.lhr\.life\b", re.I)


def _pid_alive(pid: int, expected_name: str = "") -> bool:
    try:
        pid_i = int(pid or 0)
    except Exception:
        return False
    if pid_i <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_i)
            if not h:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != STILL_ACTIVE:
                    return False
                if expected_name:
                    buf = ctypes.create_unicode_buffer(512)
                    sz = ctypes.c_ulong(512)
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                        if expected_name.lower() not in buf.value.lower():
                            return False
                return True
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid_i, 0)
        return True
    except Exception:
        return False


def _kill_pid(pid: int) -> None:
    try:
        pid_i = int(pid or 0)
    except Exception:
        return
    if pid_i <= 0:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid_i), "/F", "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
                creationflags=0x08000000,
            )
        except Exception:
            pass
    else:
        import signal

        try:
            os.kill(pid_i, signal.SIGTERM)
        except Exception:
            pass


def sign_media_token(filename: str, exp_ts: int, secret: str) -> str:
    msg = f"{filename}:{exp_ts}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:24]
    return f"{exp_ts}.{sig}"


def verify_media_token(filename: str, token: str, secret: str) -> bool:
    try:
        exp_str, sig = str(token or "").split(".", 1)
        exp_ts = int(exp_str)
        if exp_ts < int(time.time()):
            return False
        expected = sign_media_token(filename, exp_ts, secret).split(".", 1)[1]
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False


class MuseTunnelManager:
    """
    Manages a public HTTPS tunnel (Cloudflare Quick Tunnel or Named Tunnel) so that
    Meta Muse Web & the 'Muse from Meta' Chrome Extension (whose AI brain runs in Meta's cloud)
    can directly connect to this local Muse Agent Studio MCP server over Streamable HTTP / SSE.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[Any] | None = None
        self._adopted_pid: int = 0
        self._reader_thread: threading.Thread | None = None
        self._mode: str = "stopped"  # "stopped" | "quick" | "named" | "external"
        self._public_base_url: str = ""
        self._started_at: int = 0
        self._last_error: str = ""
        self._throttled: bool = False
        self._want_running: bool = False
        self._watchdog_thread: threading.Thread | None = None
        self._watchdog_stop = threading.Event()
        self._logs: collections.deque[str] = collections.deque(maxlen=60)

    def find_binary(self) -> str:
        if CLOUDFLARED_EXE.is_file() and CLOUDFLARED_EXE.stat().st_size > 1_000_000:
            return str(CLOUDFLARED_EXE)
        found = shutil.which("cloudflared")
        if found:
            return found
        return ""

    def ensure_binary(self) -> str:
        existing = self.find_binary()
        if existing:
            return existing
        if os.name != "nt":
            raise RuntimeError("Chưa có cloudflared trong PATH. Hãy cài cloudflared trước.")
        push_log("Đang tự động tải cloudflared chính thức (Cloudflare) vào data/bin/cloudflared.exe...", "info", "mcp")
        tmp = CLOUDFLARED_EXE.with_suffix(".exe.part")
        with requests.get(CLOUDFLARED_WIN_URL, stream=True, timeout=120) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_content(chunk_size=131072):
                    if chunk:
                        f.write(chunk)
        if tmp.stat().st_size < 1_000_000:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("Tải cloudflared không hoàn chỉnh (file quá nhỏ).")
        os.replace(tmp, CLOUDFLARED_EXE)
        push_log(f"Đã tải xong cloudflared ({CLOUDFLARED_EXE.stat().st_size // (1024 * 1024)} MB)", "info", "mcp")
        return str(CLOUDFLARED_EXE)

    def _current_pid(self) -> int:
        if self._proc is not None and self._proc.poll() is None:
            return int(self._proc.pid or 0)
        return int(self._adopted_pid or 0)

    def _is_proc_alive(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if self._adopted_pid > 0:
            exp = "cloudflared" if self._mode in ("quick", "named") else ""
            if _pid_alive(self._adopted_pid, expected_name=exp):
                return True
            self._adopted_pid = 0
        return False

    def _save_state_locked(self) -> None:
        pid = self._current_pid()
        if self._mode not in ("quick", "named") or pid <= 0:
            return
        payload = {
            "pid": pid,
            "mode": self._mode,
            "public_base_url": self._public_base_url,
            "started_at": self._started_at or int(time.time()),
            "saved_at": int(time.time()),
        }
        try:
            tmp = TUNNEL_STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, TUNNEL_STATE_FILE)
        except Exception:
            pass

    def _clear_state_locked(self) -> None:
        try:
            TUNNEL_STATE_FILE.unlink(missing_ok=True)
        except Exception:
            pass

    @staticmethod
    def _read_log_tail(max_lines: int = 20) -> list[str]:
        try:
            if not TUNNEL_LOG_FILE.is_file():
                return []
            raw = TUNNEL_LOG_FILE.read_bytes()
            if len(raw) > 65536:
                raw = raw[-65536:]
            lines = [ln.strip()[:260] for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.strip()]
            return lines[-max_lines:]
        except Exception:
            return []

    @staticmethod
    def _spawn_detached_cloudflared(cmd: list[str]) -> subprocess.Popen[Any]:
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        log_fh = TUNNEL_LOG_FILE.open("wb")
        base_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": log_fh,
            "close_fds": True,
        }
        try:
            if os.name == "nt":
                # Standard Windows detach: survives parent Ctrl+C / single-process restart
                return subprocess.Popen(
                    cmd,
                    creationflags=0x00000008 | 0x00000200,
                    **base_kwargs,
                )
            return subprocess.Popen(cmd, start_new_session=True, **base_kwargs)
        finally:
            try:
                log_fh.close()
            except Exception:
                pass

    def try_adopt_running(self) -> bool:
        with self._lock:
            if self._is_proc_alive() and (self._public_base_url or self._mode == "named"):
                return True
            if not TUNNEL_STATE_FILE.is_file():
                return False
            try:
                data = json.loads(TUNNEL_STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                self._clear_state_locked()
                return False
            pid = int(data.get("pid") or 0)
            mode = str(data.get("mode") or "").strip()
            pub = str(data.get("public_base_url") or "").strip().rstrip("/")
            started_at = int(data.get("started_at") or int(time.time()))
            if mode not in ("quick", "named") or not _pid_alive(pid, expected_name="cloudflared"):
                self._clear_state_locked()
                return False
            if mode == "quick" and not pub.startswith("https://"):
                self._clear_state_locked()
                return False
            self._proc = None
            self._adopted_pid = pid
            self._mode = mode
            self._public_base_url = pub
            self._started_at = started_at
            self._last_error = ""
            self._throttled = False
            self._want_running = True
            self._logs.clear()
            for ln in self._read_log_tail(20):
                self._logs.append(ln)
            self._ensure_watchdog()
        push_log(
            f"Đã nhận lại HTTPS MCP Tunnel (Cloudflare {mode}, PID {pid}) đang chạy độc lập: {pub}/mcp",
            "info",
            "mcp",
        )
        return True

    def _read_stream_loop(self, proc: subprocess.Popen[str], stream: Any) -> None:
        try:
            for raw_ln in iter(stream.readline, ""):
                ln = raw_ln.strip()
                if not ln:
                    continue
                with self._lock:
                    self._logs.append(ln[:260])
                    if self._mode == "localhost_run" and "tunnel.throttled" in ln:
                        self._throttled = True
                        self._last_error = "localhost.run đã bị throttle (502) — đang tự chuyển lại Cloudflare Tunnel..."
                        push_log(self._last_error, "warn", "mcp")
                    if not self._public_base_url:
                        if self._mode == "quick":
                            m = _TRYCF_RE.search(ln)
                            if m:
                                self._public_base_url = m.group(0).rstrip("/")
                                push_log(f"HTTPS MCP Tunnel (Cloudflare) sẵn sàng cho Muse: {self._public_base_url}/mcp", "info", "mcp")
                        elif self._mode == "localhost_run":
                            found_host = ""
                            if ln.startswith("{"):
                                try:
                                    ev = json.loads(ln)
                                    data_obj = ev.get("data") if isinstance(ev.get("data"), dict) else ev
                                    addr = str(data_obj.get("address") or "").strip()
                                    if addr and "admin." not in addr:
                                        found_host = addr.replace("https://", "").replace("http://", "").strip("/")
                                except Exception:
                                    pass
                            if not found_host:
                                m = _LHR_HOST_RE.search(ln)
                                if m:
                                    found_host = m.group(0)
                            if found_host:
                                self._public_base_url = f"https://{found_host}"
                                push_log(f"HTTPS MCP Tunnel (localhost.run) sẵn sàng cho Muse: {self._public_base_url}/mcp", "info", "mcp")
        except Exception:
            pass

    def _start_ssh_localhost_run(self, wait_timeout: float = 18.0) -> bool:
        ssh_exe = shutil.which("ssh")
        if not ssh_exe:
            return False
        null_hosts = "NUL" if os.name == "nt" else "/dev/null"
        cmd = [
            ssh_exe,
            "-T",
            "-o", "StrictHostKeyChecking=no",
            "-o", f"UserKnownHostsFile={null_hosts}",
            "-o", "ServerAliveInterval=30",
            "-o", "ExitOnForwardFailure=yes",
            "-R", f"80:{HOST}:{PORT}",
            "nokey@localhost.run",
            "--", "--output", "json",
        ]
        creationflags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        with self._lock:
            self._proc = proc
            self._mode = "localhost_run"
            self._public_base_url = ""
            self._started_at = int(time.time())
            self._reader_thread = threading.Thread(target=self._read_stream_loop, args=(proc, proc.stdout), daemon=True)
            self._reader_thread.start()

        deadline = time.time() + wait_timeout
        while time.time() < deadline:
            with self._lock:
                if self._public_base_url:
                    return True
                if not self._is_proc_alive():
                    return False
            time.sleep(0.25)
        with self._lock:
            self._stop_locked()
        return False

    def start(
        self,
        named_token: str | None = None,
        custom_public_url: str | None = None,
        wait_timeout: float = 16.0,
    ) -> dict[str, Any]:
        with self._lock:
            st = load_settings()
            eff_token = (named_token if named_token is not None else st.get("cloudflare_tunnel_token") or "").strip()
            eff_custom = (custom_public_url if custom_public_url is not None else st.get("public_mcp_base_url") or "").strip().rstrip("/")
            if eff_custom and not eff_custom.startswith(("http://", "https://")):
                eff_custom = "https://" + eff_custom

            patch: dict[str, Any] = {}
            if named_token is not None:
                patch["cloudflare_tunnel_token"] = eff_token
            if custom_public_url is not None:
                patch["public_mcp_base_url"] = eff_custom
            if patch:
                save_settings(patch)

            if named_token is None and custom_public_url is None:
                if not (self._is_proc_alive() and self._public_base_url):
                    self.try_adopt_running()

            if self._is_proc_alive() and self._public_base_url:
                return self.status()

            self._stop_locked()
            self._last_error = ""
            self._logs.clear()

        # Mode 0: External reverse-proxy domain
        if eff_custom and not eff_token:
            with self._lock:
                self._mode = "external"
                self._public_base_url = eff_custom
                self._started_at = int(time.time())
            push_log(f"Đã gắn URL HTTPS MCP công khai: {eff_custom}/mcp", "info", "mcp")
            return self.status()

        # Mode 1: Cloudflare Named Tunnel (permanent custom domain, detached across restarts)
        if eff_token:
            exe = self.ensure_binary()
            cmd = [exe, "tunnel", "--no-autoupdate", "run", "--token", eff_token]
            proc = self._spawn_detached_cloudflared(cmd)
            with self._lock:
                self._proc = proc
                self._adopted_pid = int(proc.pid or 0)
                self._mode = "named"
                self._public_base_url = eff_custom
                self._started_at = int(time.time())
                self._reader_thread = None
            time.sleep(2.5)
            with self._lock:
                if not self._is_proc_alive():
                    self._last_error = "Named Tunnel thoát sớm — hãy kiểm tra Cloudflare Tunnel Token."
                    self._mode = "stopped"
                    self._clear_state_locked()
                    raise RuntimeError(self._last_error)
                self._want_running = True
                self._save_state_locked()
                self._ensure_watchdog()
            push_log(f"Đã bật Cloudflare Named Tunnel chạy độc lập (PID {proc.pid}, {eff_custom or 'custom domain'})", "info", "mcp")
            return self.status()

        # Mode 2: Free Zero-Account Quick Tunnel (detached cloudflared — survives server.py restart!)
        cf_err = ""
        exe = ""
        try:
            exe = self.ensure_binary()
        except Exception as exc:
            cf_err = str(exc)

        if exe:
            target_local = f"http://{HOST}:{PORT}"
            cf_profiles = (
                [exe, "tunnel", "--no-autoupdate", "--url", target_local, "--protocol", "http2"],
                [exe, "tunnel", "--no-autoupdate", "--url", target_local, "--protocol", "quic"],
                [exe, "tunnel", "--no-autoupdate", "--url", target_local],
            )
            for attempt_idx, cmd in enumerate(cf_profiles, 1):
                try:
                    with self._lock:
                        self._stop_locked()
                        self._throttled = False
                    proc = self._spawn_detached_cloudflared(cmd)
                    with self._lock:
                        self._proc = proc
                        self._adopted_pid = int(proc.pid or 0)
                        self._mode = "quick"
                        self._public_base_url = ""
                        self._started_at = int(time.time())
                        self._reader_thread = None
                    deadline = time.time() + max(18.0, wait_timeout)
                    while time.time() < deadline:
                        tail = self._read_log_tail(40)
                        found_url = ""
                        for ln in tail:
                            m = _TRYCF_RE.search(ln)
                            if m:
                                found_url = m.group(0).rstrip("/")
                                break
                        with self._lock:
                            if tail:
                                self._logs.clear()
                                self._logs.extend(tail[-30:])
                            if found_url:
                                self._public_base_url = found_url
                                self._want_running = True
                                self._save_state_locked()
                                self._ensure_watchdog()
                                push_log(
                                    f"HTTPS MCP Tunnel (Cloudflare, PID {proc.pid}, chạy độc lập) sẵn sàng cho Muse: {found_url}/mcp",
                                    "info",
                                    "mcp",
                                )
                                return self.status()
                            if not self._is_proc_alive():
                                cf_err = " | ".join(tail[-3:])
                                break
                        time.sleep(0.3)
                    if not self._public_base_url:
                        with self._lock:
                            cf_err = cf_err or " | ".join(list(self._logs)[-3:]) or "timeout"
                            self._stop_locked()
                except Exception as exc:
                    cf_err = str(exc)
                if attempt_idx < len(cf_profiles):
                    time.sleep(3.0)

        # Auto-failover to localhost.run SSH HTTPS Tunnel only if all Cloudflare Quick attempts fail
        with self._lock:
            self._stop_locked()
            self._throttled = False
        push_log(f"Cloudflare Quick Tunnel tạm lỗi sau 3 lần thử ({cf_err[:100]}), tạm dùng localhost.run HTTPS Tunnel...", "warn", "mcp")
        if self._start_ssh_localhost_run(wait_timeout=18.0):
            with self._lock:
                self._want_running = True
            self._ensure_watchdog()
            return self.status()

        with self._lock:
            self._last_error = f"Không tạo được HTTPS Tunnel (Cloudflare: {cf_err[:120]}; localhost.run: {' | '.join(list(self._logs)[-3:])})"
        raise RuntimeError(self._last_error)

    def _ensure_watchdog(self) -> None:
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            return
        self._watchdog_stop.clear()
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name="muse-tunnel-watchdog")
        self._watchdog_thread.start()

    def _watchdog_loop(self) -> None:
        fail_streak = 0
        while not self._watchdog_stop.wait(45.0):
            with self._lock:
                if not self._want_running or self._mode in ("stopped", "external"):
                    fail_streak = 0
                    continue
                pub = self._public_base_url
                mode = self._mode
                alive = self._is_proc_alive()
                throttled = self._throttled
            if not alive or throttled:
                fail_streak = 2
            elif pub:
                try:
                    r = requests.get(f"{pub}/api/v1/health", timeout=10)
                    if r.status_code == 200:
                        fail_streak = 0
                    else:
                        fail_streak += 1
                except Exception:
                    fail_streak += 1
            if fail_streak >= 2:
                fail_streak = 0
                push_log(f"Tunnel ({mode}) mất kết nối hoặc trả 502 — đang tự khôi phục Cloudflare Tunnel...", "warn", "mcp")
                try:
                    with self._lock:
                        self._stop_locked()
                    self.start(wait_timeout=20.0)
                except Exception as exc:
                    push_log(f"Tự khôi phục Tunnel thất bại: {str(exc)[:140]}", "error", "mcp")

    def _stop_locked(self) -> None:
        killed_pids: set[int] = set()
        if self._proc is not None:
            pid = int(self._proc.pid or 0)
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(timeout=3)
                    except Exception:
                        self._proc.kill()
                if pid > 0:
                    killed_pids.add(pid)
            except Exception:
                pass
            self._proc = None
        if self._adopted_pid > 0 and self._adopted_pid not in killed_pids:
            if _pid_alive(self._adopted_pid):
                _kill_pid(self._adopted_pid)
        self._adopted_pid = 0
        self._mode = "stopped"
        self._public_base_url = ""
        self._started_at = 0
        self._clear_state_locked()

    def detach_on_shutdown(self) -> None:
        with self._lock:
            self._watchdog_stop.set()
            if self._mode in ("quick", "named") and self._is_proc_alive():
                self._save_state_locked()
                pid = self._current_pid()
                pub = self._public_base_url
                push_log(
                    f"Giữ nguyên Cloudflare Tunnel chạy độc lập (PID {pid}) khi server khởi động lại: {pub}/mcp",
                    "info",
                    "mcp",
                )
                return
            self._want_running = False
            self._stop_locked()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._want_running = False
            self._throttled = False
            self._stop_locked()
        push_log("Đã tắt HTTPS MCP Tunnel cho Muse AI", "info", "mcp")
        return self.status()

    def get_public_base(self) -> str:
        with self._lock:
            if self._mode == "external" and self._public_base_url:
                return self._public_base_url
            if self._is_proc_alive() and self._public_base_url:
                return self._public_base_url
        st = load_settings()
        return str(st.get("public_mcp_base_url") or "").strip().rstrip("/")

    def build_muse_connector_prompts(self) -> dict[str, Any]:
        st = load_settings()
        tok = st["mcp_token"]
        local_base = f"http://{HOST}:{PORT}"
        pub_base = self.get_public_base()
        active_base = pub_base or local_base
        mcp_url = f"{active_base}/mcp"
        mcp_url_embedded = f"{active_base}/mcp/{tok}"

        # Mode A: Official Meta Muse Secure Credentials Store (Bearer Header)
        muse_prompt_bearer = (
            "Create a Custom Connector for a remote MCP server with these exact details:\n"
            "- Name: Muse Agent Studio\n"
            "- Transport: Remote Streamable HTTP\n"
            f"- URL: {mcp_url}\n"
            "- Authentication: Bearer token in the Authorization header\n"
            "- Prompt me via the Secure Credentials Store to enter the Bearer token, then call `muse_get_health` and `muse_fb_pages_list` to verify the connection."
        )

        # Mode B: 1-Line Zero-Header URL Token (if Muse Custom Connector does not prompt for custom headers)
        muse_prompt_url_token = (
            "Create a Custom Connector for a remote MCP server with these exact details:\n"
            "- Name: Muse Agent Studio\n"
            "- Transport: Remote Streamable HTTP\n"
            f"- URL: {mcp_url_embedded}\n"
            "- Authentication: None (token is embedded in the private URL path)\n"
            "- Connect now and call `muse_get_health` to confirm you can see all Muse Agent Studio tools."
        )

        # Mode C: Full End-to-End Muse Brain Prompt (Create Video + Upload Facebook via Muse Chrome Extension)
        muse_fb_workflow_prompt = (
            "Sử dụng Custom Connector `Muse Agent Studio` kết hợp quyền điều khiển trình duyệt Chrome Extension của bạn để thực hiện quy trình tự động:\n"
            "1. Gọi `muse_fb_pages_list` để kiểm tra Page Facebook nào chưa đủ chỉ tiêu đăng hôm nay.\n"
            "2. Gọi `muse_publish_list_ready_videos(page_id='<PAGE_ID>')` để lấy video Final 1080p chưa từng đăng lên Page đó (nếu chưa có video sẵn, gọi `muse_job_create` để tạo mới bằng kho đa tài khoản của Studio và chờ `muse_job_status` hoàn tất).\n"
            "3. Mở tab Meta Business Suite / Facebook Page tương ứng trên trình duyệt Chrome của tôi, tải tệp từ `local_path` (hoặc link tải), điền caption tự nhiên hấp dẫn rồi đăng/lên lịch bài.\n"
            "4. Sau khi đăng thành công, gọi `muse_publish_log_record` để lưu lịch sử chống đăng trùng."
        )

        return {
            "is_public_https": bool(pub_base and pub_base.startswith("https://")),
            "public_base_url": pub_base,
            "mcp_url": mcp_url,
            "mcp_url_with_token": mcp_url_embedded,
            "sse_url": f"{active_base}/mcp/sse?token={tok}",
            "muse_prompt_bearer": muse_prompt_bearer,
            "muse_prompt_url_token": muse_prompt_url_token,
            "muse_fb_workflow_prompt": muse_fb_workflow_prompt,
        }

    def verify_public_mcp(self) -> dict[str, Any]:
        pub = self.get_public_base()
        if not pub:
            return {"ok": False, "error": "Chưa bật HTTPS Tunnel hoặc chưa nhập URL công khai."}
        st = load_settings()
        tok = st["mcp_token"]
        t0 = time.time()
        try:
            headers = {
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            r1 = requests.post(
                f"{pub}/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "muse-verify", "version": "1.0"}}},
                timeout=15,
            )
            if r1.status_code != 200:
                return {"ok": False, "http_status": r1.status_code, "error": f"Initialize thất bại: {r1.text[:200]}"}
            sess_id = r1.headers.get("Mcp-Session-Id", "")
            if sess_id:
                headers["Mcp-Session-Id"] = sess_id
            r2 = requests.post(
                f"{pub}/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                timeout=15,
            )
            if r2.status_code != 200:
                return {"ok": False, "http_status": r2.status_code, "error": f"tools/list thất bại: {r2.text[:200]}"}
            data = r2.json()
            tools = (data.get("result") or {}).get("tools") or []
            return {
                "ok": True,
                "url": f"{pub}/mcp",
                "tools_count": len(tools),
                "session_id": sess_id,
                "latency_ms": int((time.time() - t0) * 1000),
            }
        except Exception as exc:
            return {"ok": False, "url": f"{pub}/mcp", "error": str(exc)}

    def status(self) -> dict[str, Any]:
        with self._lock:
            alive = self._mode == "external" or self._is_proc_alive()
            if not alive and self._mode == "stopped" and TUNNEL_STATE_FILE.is_file():
                if self.try_adopt_running():
                    alive = True
            if not alive and self._mode in ("quick", "named", "localhost_run"):
                self._mode = "stopped"
                self._public_base_url = ""
                self._adopted_pid = 0
                self._clear_state_locked()
            recent = self._read_log_tail(10) if (alive and self._mode in ("quick", "named") and TUNNEL_LOG_FILE.is_file()) else list(self._logs)[-10:]
            st = load_settings()
            prompts = self.build_muse_connector_prompts()
            return {
                "running": alive,
                "mode": self._mode,
                "pid": self._current_pid() if alive else 0,
                "detached": bool(alive and self._mode in ("quick", "named")),
                "binary_ready": bool(self.find_binary()),
                "binary_path": self.find_binary(),
                "public_base_url": self._public_base_url if alive else str(st.get("public_mcp_base_url") or "").strip(),
                "has_named_token": bool(st.get("cloudflare_tunnel_token")),
                "started_at": self._started_at,
                "uptime_sec": int(time.time() - self._started_at) if (alive and self._started_at) else 0,
                "last_error": self._last_error,
                "recent_logs": recent,
                **prompts,
            }


MUSE_TUNNEL = MuseTunnelManager()
