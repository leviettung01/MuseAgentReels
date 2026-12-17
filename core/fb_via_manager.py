"""
Clean Residential Proxy Pool & Isolated Facebook VIA Browser Profile Manager.
- Strictly SEPARATED from Muse AI's US/CA datacenter `proxies` table (warns if an IP
  overlaps Muse's proxy pool or resolves outside VN!).
- Supports 4 drivers per VIA profile:
    * `chrome_cdp`: launches a clean, isolated local Chrome profile (`data/fb_via_profiles/via_<id>`)
      with a dedicated local auth-injecting proxy forwarder (`FORWARDER_MGR`) so Chrome
      NEVER pops up a proxy username/password dialog! No extension required.
    * `gpm_api`: opens/closes profile via GPM Login Local API (default http://127.0.0.1:19995).
    * `adspower_api`: opens/closes profile via AdsPower Local API (default http://local.adspower.net:50325).
    * `extension`: existing Chrome Extension MV3 WebSocket worker.
- Never exposes raw proxy passwords in public API/MCP responses.
"""

from __future__ import annotations

import concurrent.futures
import os
import pathlib
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import uuid
from typing import Any

import requests

from .config import FB_VIA_PROFILES_DIR, find_chrome, load_settings, push_log
from .proxy_forwarder import FORWARDER_MGR, check_proxy_health, parse_proxy_line
from .store import STORE


def _pick_free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return int(port)


def _muse_proxy_hosts() -> set[str]:
    try:
        with STORE._lock:
            rows = STORE._conn.execute("SELECT host FROM proxies").fetchall()
        return {str(r["host"] or "").strip() for r in rows if r["host"]}
    except Exception:
        return set()


def _public_fb_proxy(r: Any, via_name_map: dict[str, str] | None = None, muse_hosts: set[str] | None = None) -> dict[str, Any]:
    d = dict(r)
    d.pop("raw", None)
    pwd = d.pop("password", "")
    user = d.pop("username", "") or ""
    d["has_auth"] = bool(user or pwd)
    d["username_masked"] = (user[:3] + "***") if len(user) > 3 else ("***" if user else "")
    d["endpoint"] = f"{d.get('protocol','http')}://{d.get('host')}:{d.get('port')}"
    cc = str(d.get("country_code") or "").upper()
    d["is_non_vn"] = bool(cc and cc != "VN")
    d["overlaps_muse_pool"] = bool(muse_hosts and str(d.get("host") or "") in muse_hosts)
    d["assigned_via_name"] = (via_name_map or {}).get(str(d.get("assigned_via_id") or ""), "")
    d["checked_str"] = time.strftime("%d/%m %H:%M", time.localtime(int(d.get("checked_at") or 0))) if d.get("checked_at") else ""
    return d


def import_fb_proxies_bulk(bulk_text: str, proxy_type: str = "residential", label: str = "") -> dict[str, Any]:
    ptype = proxy_type if proxy_type in ("residential", "mobile_4g", "isp") else "residential"
    lbl = str(label or "").strip()[:80]
    muse_hosts = _muse_proxy_hosts()
    now = int(time.time())
    added = 0
    updated = 0
    invalid = 0
    overlaps: list[str] = []
    with STORE._lock:
        for ln in str(bulk_text or "").splitlines():
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            item = parse_proxy_line(s)
            if not item:
                invalid += 1
                continue
            if item["host"] in muse_hosts:
                overlaps.append(item["id"])
            ex = STORE._conn.execute("SELECT id FROM fb_proxies WHERE id=?", (item["id"],)).fetchone()
            STORE._conn.execute(
                """
                INSERT INTO fb_proxies (
                    id, raw, protocol, host, port, username, password, label, proxy_type,
                    status, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,'unknown',?,?)
                ON CONFLICT(id) DO UPDATE SET
                    raw=excluded.raw, protocol=excluded.protocol, username=excluded.username,
                    password=excluded.password, label=CASE WHEN excluded.label!='' THEN excluded.label ELSE fb_proxies.label END,
                    proxy_type=excluded.proxy_type, updated_at=excluded.updated_at
                """,
                (item["id"], item["raw"], item["protocol"], item["host"], item["port"], item["username"], item["password"], lbl, ptype, now, now),
            )
            if ex:
                updated += 1
            else:
                added += 1
        STORE._conn.commit()
    warn = f"Cảnh báo: {len(overlaps)} proxy trùng IP với kho proxy Muse (datacenter) — không nên dùng cho VIA FB!" if overlaps else ""
    if warn:
        push_log(warn, "warn", "via")
    return {"ok": True, "added": added, "updated": updated, "invalid": invalid, "overlaps_muse_pool": overlaps, "warning": warn}


def list_fb_proxies() -> list[dict[str, Any]]:
    muse_hosts = _muse_proxy_hosts()
    with STORE._lock:
        vmap = {str(r["id"]): str(r["profile_name"]) for r in STORE._conn.execute("SELECT id, profile_name FROM fb_via_profiles").fetchall()}
        rows = STORE._conn.execute("SELECT * FROM fb_proxies ORDER BY CASE WHEN country_code='VN' THEN 0 ELSE 1 END, status ASC, created_at DESC").fetchall()
    return [_public_fb_proxy(r, vmap, muse_hosts) for r in rows]


def _get_fb_proxy_raw(proxy_id: str) -> dict[str, Any] | None:
    if not proxy_id:
        return None
    with STORE._lock:
        r = STORE._conn.execute("SELECT * FROM fb_proxies WHERE id=?", (proxy_id,)).fetchone()
    return dict(r) if r else None


def delete_fb_proxy(proxy_id: str) -> bool:
    with STORE._lock:
        STORE._conn.execute("UPDATE fb_via_profiles SET proxy_id='', proxy_raw='' WHERE proxy_id=?", (proxy_id,))
        cur = STORE._conn.execute("DELETE FROM fb_proxies WHERE id=?", (proxy_id,))
        STORE._conn.commit()
        return cur.rowcount > 0


def check_fb_proxies(proxy_id: str = "") -> dict[str, Any]:
    with STORE._lock:
        if proxy_id:
            rows = STORE._conn.execute("SELECT * FROM fb_proxies WHERE id=?", (proxy_id,)).fetchall()
        else:
            rows = STORE._conn.execute("SELECT * FROM fb_proxies").fetchall()
    items = [dict(r) for r in rows]
    if not items:
        return {"ok": True, "checked": 0, "live": 0, "dead": 0, "non_vn": 0}
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(items))) as ex:
        for res in ex.map(lambda it: check_proxy_health(it, timeout=10), items):
            results.append(res)
    now = int(time.time())
    live = dead = non_vn = 0
    with STORE._lock:
        for res in results:
            st = res.get("status") or "dead"
            cc = str(res.get("country_code") or "").upper()
            if st == "live":
                live += 1
                if cc and cc != "VN":
                    non_vn += 1
            else:
                dead += 1
            STORE._conn.execute(
                "UPDATE fb_proxies SET status=?, country=?, country_code=?, exit_ip=?, latency_ms=?, checked_at=?, updated_at=? WHERE id=?",
                (st, res.get("country", ""), cc, res.get("exit_ip", ""), int(res.get("latency_ms") or 0), now, now, res["id"]),
            )
        STORE._conn.commit()
    return {"ok": True, "checked": len(results), "live": live, "dead": dead, "non_vn": non_vn}


def auto_assign_fb_proxies_1_to_1() -> dict[str, Any]:
    """Assign 1 distinct free residential proxy (preferring VN & live) to each unassigned VIA."""
    now = int(time.time())
    assigned = 0
    with STORE._lock:
        vias = STORE._conn.execute(
            "SELECT id, profile_name FROM fb_via_profiles WHERE driver IN ('chrome_cdp') AND (proxy_id='' OR proxy_id IS NULL) ORDER BY created_at ASC"
        ).fetchall()
        free_px = STORE._conn.execute(
            """
            SELECT * FROM fb_proxies
            WHERE (assigned_via_id='' OR assigned_via_id IS NULL) AND status != 'dead'
            ORDER BY CASE WHEN country_code='VN' THEN 0 ELSE 1 END,
                     CASE WHEN status='live' THEN 0 ELSE 1 END,
                     latency_ms ASC
            """
        ).fetchall()
        for v, px in zip(vias, free_px):
            STORE._conn.execute("UPDATE fb_via_profiles SET proxy_id=?, proxy_raw='', updated_at=? WHERE id=?", (px["id"], now, v["id"]))
            STORE._conn.execute("UPDATE fb_proxies SET assigned_via_id=?, updated_at=? WHERE id=?", (v["id"], now, px["id"]))
            assigned += 1
        STORE._conn.commit()
    return {"ok": True, "assigned": assigned, "unassigned_vias_remaining": max(0, len(vias) - assigned)}


# ---------------- VIA Profiles Manager ----------------
class FbViaManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        # via_id -> {"proc": Popen|None, "cdp_address": str, "driver": str, "opened_at": int, "proxy_endpoint": str}
        self._running: dict[str, dict[str, Any]] = {}

    def _public_via(self, r: Any, px_map: dict[str, dict[str, Any]] | None = None, page_counts: dict[str, int] | None = None) -> dict[str, Any]:
        d = dict(r)
        raw_p = d.pop("proxy_raw", "")
        d["auto_close_after_task"] = bool(d.get("auto_close_after_task"))
        pid = str(d.get("proxy_id") or "")
        px = (px_map or {}).get(pid)
        if px:
            d["proxy_label"] = f"{px['endpoint']} ({px.get('country_code') or '?'}{' · ' + px['label'] if px.get('label') else ''})"
            d["proxy_status"] = px.get("status", "unknown")
            d["proxy_is_non_vn"] = px.get("is_non_vn", False)
            d["proxy_overlaps_muse"] = px.get("overlaps_muse_pool", False)
        elif raw_p:
            parsed = parse_proxy_line(raw_p)
            d["proxy_label"] = f"{parsed['host']}:{parsed['port']}" if parsed else "(proxy tùy chỉnh)"
            d["proxy_status"] = "custom"
            d["proxy_is_non_vn"] = False
            d["proxy_overlaps_muse"] = False
        else:
            d["proxy_label"] = "IP máy trực tiếp"
            d["proxy_status"] = "direct"
            d["proxy_is_non_vn"] = False
            d["proxy_overlaps_muse"] = False
        with self._lock:
            rt = self._running.get(d["id"])
            alive = False
            cdp_addr = ""
            if rt:
                if rt["driver"] == "chrome_cdp":
                    alive = rt.get("proc") is not None and rt["proc"].poll() is None
                else:
                    alive = self._cdp_alive(rt.get("cdp_address", ""))
                if alive:
                    cdp_addr = rt.get("cdp_address", "")
                else:
                    self._running.pop(d["id"], None)
        d["is_running"] = alive
        d["cdp_address"] = cdp_addr
        d["pages_count"] = (page_counts or {}).get(str(d.get("profile_name") or "").lower(), 0)
        return d

    @staticmethod
    def _cdp_alive(cdp_address: str) -> bool:
        if not cdp_address:
            return False
        try:
            r = requests.get(f"http://{cdp_address}/json/version", timeout=1.5)
            return r.status_code == 200
        except Exception:
            return False

    def list_profiles(self) -> list[dict[str, Any]]:
        px_map = {p["id"]: p for p in list_fb_proxies()}
        with STORE._lock:
            pc_rows = STORE._conn.execute("SELECT LOWER(profile_name) AS k, COUNT(*) AS c FROM fb_pages GROUP BY LOWER(profile_name)").fetchall()
            page_counts = {str(r["k"]): int(r["c"]) for r in pc_rows}
            rows = STORE._conn.execute("SELECT * FROM fb_via_profiles ORDER BY created_at ASC").fetchall()
        return [self._public_via(r, px_map, page_counts) for r in rows]

    def get_profile(self, key: str) -> dict[str, Any] | None:
        k = str(key or "").strip()
        if not k:
            return None
        px_map = {p["id"]: p for p in list_fb_proxies()}
        with STORE._lock:
            r = STORE._conn.execute("SELECT * FROM fb_via_profiles WHERE id=? OR LOWER(profile_name)=LOWER(?)", (k, k)).fetchone()
        return self._public_via(r, px_map) if r else None

    def save_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        pname = str(data.get("profile_name") or "").strip()
        if not pname:
            raise ValueError("Cần nhập tên VIA / Profile (profile_name).")
        driver = str(data.get("driver") or "chrome_cdp").strip().lower()
        if driver not in ("chrome_cdp", "extension", "gpm_api", "adspower_api"):
            driver = "chrome_cdp"
        role = str(data.get("role") or "operator").strip().lower()
        if role not in ("bm_holder", "operator", "spy"):
            role = "operator"
        vid = str(data.get("id") or "").strip()
        now = int(time.time())
        with STORE._lock:
            ex = STORE._conn.execute("SELECT * FROM fb_via_profiles WHERE id=? OR LOWER(profile_name)=LOWER(?)", (vid, pname)).fetchone()
            if ex:
                vid = ex["id"]
                created = int(ex["created_at"])
                old_pid = str(ex["proxy_id"] or "")
                pdir = str(ex["profile_dir"] or "")
                old_raw = str(ex["proxy_raw"] or "")
            else:
                vid = vid or f"via_{uuid.uuid4().hex[:8]}"
                created = now
                old_pid = ""
                pdir = ""
                old_raw = ""
            if driver == "chrome_cdp" and not pdir:
                pdir = str((FB_VIA_PROFILES_DIR / vid).resolve())
                pathlib.Path(pdir).mkdir(parents=True, exist_ok=True)
            new_pid = str(data.get("proxy_id") if "proxy_id" in data else old_pid).strip()
            new_raw = str(data.get("proxy_raw") if "proxy_raw" in data else old_raw).strip()
            # Keep fb_proxies.assigned_via_id in sync
            if old_pid and old_pid != new_pid:
                STORE._conn.execute("UPDATE fb_proxies SET assigned_via_id='' WHERE id=? AND assigned_via_id=?", (old_pid, vid))
            if new_pid:
                STORE._conn.execute("UPDATE fb_proxies SET assigned_via_id=?, updated_at=? WHERE id=?", (vid, now, new_pid))
            STORE._conn.execute(
                """
                INSERT INTO fb_via_profiles (
                    id, profile_name, driver, role, proxy_id, proxy_raw, profile_dir,
                    external_profile_id, api_base, auto_close_after_task, fb_user_name,
                    status, last_opened_at, notes, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,'idle',0,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    profile_name=excluded.profile_name, driver=excluded.driver, role=excluded.role,
                    proxy_id=excluded.proxy_id, proxy_raw=excluded.proxy_raw, profile_dir=excluded.profile_dir,
                    external_profile_id=excluded.external_profile_id, api_base=excluded.api_base,
                    auto_close_after_task=excluded.auto_close_after_task, fb_user_name=excluded.fb_user_name,
                    notes=excluded.notes, updated_at=excluded.updated_at
                """,
                (
                    vid, pname[:80], driver, role, new_pid, new_raw, pdir,
                    str(data.get("external_profile_id") if "external_profile_id" in data else (ex["external_profile_id"] if ex else "")).strip(),
                    str(data.get("api_base") if "api_base" in data else (ex["api_base"] if ex else "")).strip().rstrip("/"),
                    1 if bool(data.get("auto_close_after_task") if "auto_close_after_task" in data else (ex["auto_close_after_task"] if ex else False)) else 0,
                    str(data.get("fb_user_name") if "fb_user_name" in data else (ex["fb_user_name"] if ex else "")).strip()[:100],
                    str(data.get("notes") if "notes" in data else (ex["notes"] if ex else "")).strip()[:400],
                    created, now,
                ),
            )
            STORE._conn.commit()
        return self.get_profile(vid)  # type: ignore

    def delete_profile(self, vid: str, delete_files: bool = False) -> bool:
        self.close_profile(vid)
        with STORE._lock:
            row = STORE._conn.execute("SELECT id, proxy_id, profile_dir FROM fb_via_profiles WHERE id=?", (vid,)).fetchone()
            if not row:
                return False
            if row["proxy_id"]:
                STORE._conn.execute("UPDATE fb_proxies SET assigned_via_id='' WHERE id=? AND assigned_via_id=?", (row["proxy_id"], vid))
            STORE._conn.execute("DELETE FROM fb_via_profiles WHERE id=?", (vid,))
            STORE._conn.commit()
        if delete_files and row["profile_dir"]:
            p = pathlib.Path(row["profile_dir"])
            if p.is_dir() and str(FB_VIA_PROFILES_DIR.resolve()) in str(p.resolve()):
                shutil.rmtree(p, ignore_errors=True)
        return True

    def open_profile(self, key: str, start_url: str = "https://www.facebook.com") -> dict[str, Any]:
        with STORE._lock:
            r = STORE._conn.execute("SELECT * FROM fb_via_profiles WHERE id=? OR LOWER(profile_name)=LOWER(?)", (key, key)).fetchone()
        if not r:
            raise ValueError(f"Không tìm thấy VIA profile: {key}")
        row = dict(r)
        vid = row["id"]
        driver = row["driver"]
        if driver == "extension":
            raise RuntimeError(f"VIA '{row['profile_name']}' đang dùng chế độ Extension — hãy mở trực tiếp cửa sổ Chrome chứa extension.")

        with self._lock:
            rt = self._running.get(vid)
            if rt and self._cdp_alive(rt.get("cdp_address", "")):
                return {"ok": True, "already_running": True, "via_id": vid, "profile_name": row["profile_name"], "driver": driver, "cdp_address": rt["cdp_address"]}

        st = load_settings()
        cdp_address = ""
        proc = None
        proxy_used = "direct"

        if driver == "gpm_api":
            base = (row.get("api_base") or st.get("gpm_api_base") or "http://127.0.0.1:19995").rstrip("/")
            ext_id = row.get("external_profile_id") or ""
            if not ext_id:
                raise ValueError("Thiếu external_profile_id (ID profile trong GPM Login).")
            resp = requests.get(f"{base}/api/v3/profiles/start/{urllib.parse.quote(ext_id)}", timeout=30).json()
            if not resp.get("success") or not (resp.get("data") or {}).get("remote_debugging_address"):
                raise RuntimeError(f"GPM Login không mở được profile: {resp}")
            cdp_address = str(resp["data"]["remote_debugging_address"]).replace("http://", "").strip()
        elif driver == "adspower_api":
            base = (row.get("api_base") or st.get("adspower_api_base") or "http://local.adspower.net:50325").rstrip("/")
            ext_id = row.get("external_profile_id") or ""
            if not ext_id:
                raise ValueError("Thiếu external_profile_id (user_id trong AdsPower).")
            resp = requests.get(f"{base}/api/v1/browser/start", params={"user_id": ext_id}, timeout=30).json()
            if resp.get("code") != 0:
                raise RuntimeError(f"AdsPower không mở được profile: {resp}")
            d = resp.get("data") or {}
            dp = d.get("debug_port") or ""
            sel = str((d.get("ws") or {}).get("selenium") or "").replace("http://", "").strip()
            cdp_address = sel or (f"127.0.0.1:{dp}" if dp else "")
            if not cdp_address:
                raise RuntimeError(f"AdsPower không trả về debug_port: {resp}")
        else:
            chrome = find_chrome()
            if not chrome:
                raise RuntimeError("Không tìm thấy trình duyệt Chrome trên máy.")
            pdir = pathlib.Path(row.get("profile_dir") or (FB_VIA_PROFILES_DIR / vid))
            pdir.mkdir(parents=True, exist_ok=True)
            for lk in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
                lp = pdir / lk
                if lp.exists():
                    try:
                        lp.unlink()
                    except Exception:
                        pass
            port = _pick_free_port()
            args = [
                chrome,
                f"--remote-debugging-port={port}",
                "--remote-allow-origins=*",
                f"--user-data-dir={pdir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--window-size=1360,900",
            ]
            px_raw = ""
            if row.get("proxy_id"):
                px_obj = _get_fb_proxy_raw(row["proxy_id"])
                if px_obj:
                    px_raw = px_obj["raw"]
                    proxy_used = f"{px_obj['host']}:{px_obj['port']}"
            elif row.get("proxy_raw"):
                px_raw = row["proxy_raw"]
                proxy_used = "custom"
            if px_raw:
                pserver = FORWARDER_MGR.ensure_for_raw(px_raw)
                if pserver:
                    args.append(f"--proxy-server={pserver}")
            args.append(start_url or "about:blank")
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cdp_address = f"127.0.0.1:{port}"
            ready = False
            for _ in range(45):
                if proc.poll() is not None:
                    break
                if self._cdp_alive(cdp_address):
                    ready = True
                    break
                time.sleep(0.4)
            if not ready:
                raise RuntimeError(f"Không khởi động được Chrome sạch cho VIA '{row['profile_name']}'.")

        now = int(time.time())
        with self._lock:
            self._running[vid] = {"proc": proc, "cdp_address": cdp_address, "driver": driver, "opened_at": now, "proxy_endpoint": proxy_used}
        with STORE._lock:
            STORE._conn.execute("UPDATE fb_via_profiles SET last_opened_at=?, status='running', updated_at=? WHERE id=?", (now, now, vid))
            STORE._conn.commit()
        push_log(f"Đã mở VIA '{row['profile_name']}' ({driver}, proxy={proxy_used}, cdp={cdp_address})", "info", "via")
        return {"ok": True, "already_running": False, "via_id": vid, "profile_name": row["profile_name"], "driver": driver, "cdp_address": cdp_address, "proxy_used": proxy_used}

    def close_profile(self, key: str) -> dict[str, Any]:
        with STORE._lock:
            r = STORE._conn.execute("SELECT * FROM fb_via_profiles WHERE id=? OR LOWER(profile_name)=LOWER(?)", (key, key)).fetchone()
        if not r:
            return {"ok": False, "error": "Không tìm thấy VIA."}
        row = dict(r)
        vid = row["id"]
        driver = row["driver"]
        with self._lock:
            rt = self._running.pop(vid, None)
        st = load_settings()
        if driver == "gpm_api" and row.get("external_profile_id"):
            try:
                base = (row.get("api_base") or st.get("gpm_api_base") or "http://127.0.0.1:19995").rstrip("/")
                requests.get(f"{base}/api/v3/profiles/close/{urllib.parse.quote(row['external_profile_id'])}", timeout=10)
            except Exception:
                pass
        elif driver == "adspower_api" and row.get("external_profile_id"):
            try:
                base = (row.get("api_base") or st.get("adspower_api_base") or "http://local.adspower.net:50325").rstrip("/")
                requests.get(f"{base}/api/v1/browser/stop", params={"user_id": row["external_profile_id"]}, timeout=10)
            except Exception:
                pass
        elif rt and rt.get("proc") is not None:
            proc = rt["proc"]
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        with STORE._lock:
            STORE._conn.execute("UPDATE fb_via_profiles SET status='idle', updated_at=? WHERE id=?", (int(time.time()), vid))
            STORE._conn.commit()
        return {"ok": True, "closed": row["profile_name"]}

    def stop_all(self) -> None:
        with self._lock:
            vids = list(self._running.keys())
        for vid in vids:
            self.close_profile(vid)

    def ensure_cdp_for_task(self, profile_name: str) -> tuple[str, bool, bool]:
        """Return (cdp_address, opened_by_us, auto_close) if profile uses a CDP driver; else ('', False, False)."""
        prof = self.get_profile(profile_name)
        if not prof or prof.get("driver") not in ("chrome_cdp", "gpm_api", "adspower_api"):
            return "", False, False
        res = self.open_profile(prof["id"], start_url="about:blank")
        return str(res["cdp_address"]), not bool(res.get("already_running")), bool(prof.get("auto_close_after_task"))


FB_VIA_MANAGER = FbViaManager()
