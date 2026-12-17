"""
Direct Chrome DevTools Protocol (CDP) Driver for Facebook VIA profiles (no Extension required!).
Works seamlessly with:
  - Clean isolated local Chrome profiles (`chrome_cdp`)
  - GPM Login Local API (`gpm_api`)
  - AdsPower Local API (`adspower_api`)
Uses official CDP `Page.setInterceptFileChooserDialog` + `DOM.setFileInputFiles` so file uploads
succeed natively on detached React `<input type="file">` with ZERO OS picker dialogs and ZERO
base64 IPC overhead! Reuses the shared JS parsers (`content_scan.js`, `content_analytics.js`,
`content_spy_fb.js`) from `fb_reels_extension/`.
"""

from __future__ import annotations

import json
import pathlib
import random
import time
import urllib.parse
from typing import Any

import requests
from websockets.sync.client import connect as ws_connect

from .config import REELS_EXT_DIR


class CdpTab:
    def __init__(self, cdp_address: str, url: str = "about:blank") -> None:
        self.cdp_address = cdp_address.replace("http://", "").replace("https://", "").strip("/")
        self.tab_id = ""
        self.ws_url = ""
        self.ws: Any = None
        self._seq = 0
        self._events: list[dict[str, Any]] = []
        enc_u = urllib.parse.quote(url, safe=":/?&=%#-_.~")
        r = requests.put(f"http://{self.cdp_address}/json/new?{enc_u}", timeout=10)
        if r.status_code != 200:
            r = requests.get(f"http://{self.cdp_address}/json/new?{enc_u}", timeout=10)
        r.raise_for_status()
        info = r.json()
        self.tab_id = str(info["id"])
        self.ws_url = str(info["webSocketDebuggerUrl"])
        self.ws = ws_connect(self.ws_url, max_size=32 * 1024 * 1024, open_timeout=10)
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("DOM.enable")

    def send(self, method: str, params: dict[str, Any] | None = None, timeout: float = 35.0) -> dict[str, Any]:
        self._seq += 1
        cid = self._seq
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv(timeout=max(0.5, deadline - time.time()))
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}
            self._events.append(msg)
        raise TimeoutError(f"CDP timeout waiting for {method}")

    def pop_event(self, method: str) -> dict[str, Any] | None:
        for i, ev in enumerate(self._events):
            if ev.get("method") == method:
                return self._events.pop(i)
        return None

    def wait_event(self, method: str, timeout: float = 8.0) -> dict[str, Any] | None:
        ex = self.pop_event(method)
        if ex:
            return ex
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                raw = self.ws.recv(timeout=min(1.0, max(0.1, deadline - time.time())))
            except TimeoutError:
                continue
            msg = json.loads(raw)
            if msg.get("method") == method:
                return msg
            self._events.append(msg)
        return None

    def navigate(self, url: str, wait_sec: float = 4.0) -> None:
        self._events.clear()
        self.send("Page.navigate", {"url": url})
        self.wait_event("Page.loadEventFired", timeout=35.0)
        time.sleep(wait_sec)

    def eval_js(self, expr: str, await_promise: bool = True, timeout: float = 60.0) -> Any:
        res = self.send(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": await_promise},
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            txt = (res["exceptionDetails"].get("exception") or {}).get("description") or res["exceptionDetails"].get("text") or "JS error"
            raise RuntimeError(str(txt)[:300])
        return (res.get("result") or {}).get("value")

    def close(self, keep_tab: bool = False) -> None:
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass
        if not keep_tab and self.tab_id:
            try:
                requests.get(f"http://{self.cdp_address}/json/close/{self.tab_id}", timeout=5)
            except Exception:
                pass


def _read_ext_script(name: str) -> str:
    return (REELS_EXT_DIR / name).read_text(encoding="utf-8")


_SHARED_DOM_HELPERS = r"""
const _norm = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "d").toLowerCase().replace(/\s+/g, " ").trim();
const _accName = (el) => {
  if (!el) return "";
  const ids = (el.getAttribute("aria-labelledby") || "").trim().split(/\s+/).filter(Boolean);
  const labelled = ids.map((i) => document.getElementById(i)?.innerText || "").join(" ");
  return _norm([el.getAttribute("aria-label") || "", labelled, el.innerText || ""].join(" "));
};
const _isVis = (el) => {
  if (!el) return false;
  const r = el.getBoundingClientRect();
  const st = getComputedStyle(el);
  return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none" && st.opacity !== "0";
};
const _isDis = (el) => !el || Boolean(el.disabled || el.getAttribute("aria-disabled") === "true" || el.closest('[aria-disabled="true"]'));
const _findBtn = (pats, { exact = false, footerOnly = false, excludeStepper = false, exclude = [] } = {}) => {
  const hits = [];
  for (const el of document.querySelectorAll('div[role="button"], button, span[role="button"], a[role="button"], [role="menuitem"]')) {
    if (!_isVis(el)) continue;
    if (excludeStepper && el.closest('[role="tablist"], [role="navigation"], [role="tab"]')) continue;
    const r = el.getBoundingClientRect();
    if (footerOnly && r.top < window.innerHeight * 0.45) continue;
    if (excludeStepper && r.top < 200) continue;
    const t = _norm(el.innerText || el.getAttribute("aria-label") || "");
    if (!t || t.length > 80) continue;
    if (exclude.some((ex) => t.includes(_norm(ex)))) continue;
    if (pats.some((p) => (exact ? t === _norm(p) : t.includes(_norm(p))))) hits.push({ el, top: r.top });
  }
  if (!hits.length) return null;
  if (footerOnly || excludeStepper) hits.sort((a, b) => b.top - a.top);
  return hits[0].el;
};
"""


def cdp_selector_health(cdp_address: str, page_name: str, mbs_asset_id: str, bm_id: str = "") -> dict[str, Any]:
    aid = urllib.parse.quote(mbs_asset_id)
    bid = f"&business_id={urllib.parse.quote(bm_id)}" if bm_id else ""
    tab = CdpTab(cdp_address)
    try:
        def probe(url: str) -> dict[str, Any]:
            tab.navigate(url, wait_sec=3.5)
            js = f"""(() => {{ {_SHARED_DOM_HELPERS}
              const exp = _norm({json.dumps(page_name)});
              const bt = _norm(document.body.innerText || "");
              const combos = Array.from(document.querySelectorAll('[role="combobox"], button[aria-haspopup="listbox"], div[role="button"][aria-haspopup="listbox"]'));
              const hasCombo = combos.some((c) => {{ const n = _accName(c); return (/(dang len|post to)/.test(n) || (exp && n.includes(exp))); }});
              const hasCaption = Array.from(document.querySelectorAll('[aria-label], [aria-placeholder]')).some((el) => {{
                const a = _norm((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("aria-placeholder") || ""));
                return a.includes("hay viet vao o hop thoai de them van ban") || a.includes("cho nguoi xem biet thuoc phim");
              }});
              const hasScheduleSwitch = Array.from(document.querySelectorAll('input[role="switch"], div[role="switch"]')).some((sw) => {{
                const c = sw.closest("div, label, section")?.parentElement || sw.parentElement;
                return /(dat ngay va gio|set date and time)/.test(_accName(sw) + " " + _norm(c?.innerText || ""));
              }});
              const hasAddMedia = bt.includes("them video") || bt.includes("them anh/video") || bt.includes("add video");
              return {{ url: location.href, hasCombo, hasCaption, hasAddMedia, hasScheduleSwitch, fileInputs: document.querySelectorAll('input[type="file"]').length }};
            }})()"""
            return tab.eval_js(js, await_promise=False)

        reels = probe(f"https://business.facebook.com/latest/reels_composer?asset_id={aid}{bid}")
        feed = probe(f"https://business.facebook.com/latest/composer?asset_id={aid}{bid}")
        broken = []
        for k, obj in (("reels", reels), ("feed", feed)):
            if not obj.get("hasCombo"):
                broken.append(f"{k}.combobox_dang_len")
            if not obj.get("hasCaption"):
                broken.append(f"{k}.caption_aria_label")
            if not obj.get("hasAddMedia"):
                broken.append(f"{k}.add_media_btn")
        return {"ok": len(broken) == 0, "driver": "cdp", "broken": broken, "reels": reels, "feed": feed}
    finally:
        tab.close()


def cdp_scan_pages(cdp_address: str, on_progress: Any = None) -> dict[str, Any]:
    scan_js = _read_ext_script("content_scan.js")
    tab = CdpTab(cdp_address)
    all_pages: list[dict[str, Any]] = []
    groups_summary: list[dict[str, Any]] = []
    warnings: list[str] = []
    dbg: dict[str, Any] = {"driver": "cdp", "scanner_version": "2.0"}
    def _emit(stage: str, msg: str, pct: int) -> None:
        if callable(on_progress):
            try:
                on_progress(stage, msg, pct)
            except Exception:
                pass
    try:
        steps = (
            ("your_pages", "https://www.facebook.com/pages/?category=your_pages&ref=bookmarks", "Bước 1/2: Đang mở Facebook 'Trang bạn quản lý'...", 25, 55),
            ("mbs_home", "https://business.facebook.com/latest/home", "Bước 2/2: Đang mở Meta Business Suite Asset Switcher...", 65, 92),
        )
        for label, url, start_msg, p_start, p_end in steps:
            try:
                _emit(label, start_msg, p_start)
                tab.navigate(url, wait_sec=3.5)
                r = tab.eval_js(scan_js, await_promise=True, timeout=80.0) or {}
                found = r.get("pages") or []
                all_pages.extend(found)
                groups_summary.extend(r.get("groups_summary") or [])
                warnings.extend(r.get("warnings") or [])
                dbg[label] = r.get("debug") or {}
                _emit(f"{label}_done", f"Xong {label}: tìm thấy {len(found)} mục.", p_end)
            except Exception as exc:
                dbg[f"{label}_err"] = str(exc)
                warnings.append(f"Không quét được {label}: {exc}")
        return {
            "scanner_version": "2.0",
            "pages": all_pages,
            "groups_summary": groups_summary,
            "warnings": warnings,
            "debug": dbg,
        }
    finally:
        tab.close()


def cdp_sync_metrics(cdp_address: str, mbs_asset_id: str, bm_id: str = "", limit: int = 25) -> dict[str, Any]:
    aid = urllib.parse.quote(mbs_asset_id)
    bid = f"&business_id={urllib.parse.quote(bm_id)}" if bm_id else ""
    script = _read_ext_script("content_analytics.js")
    tab = CdpTab(cdp_address)
    try:
        tab.navigate(f"https://business.facebook.com/latest/posts/published_posts/?asset_id={aid}{bid}", wait_sec=4.0)
        tab.eval_js(f"window.__MUSE_METRICS_LIMIT__ = {int(limit or 25)};", await_promise=False)
        return tab.eval_js(script, await_promise=True, timeout=60.0) or {"ok": False, "rows": []}
    finally:
        tab.close()


def cdp_spy_fb_page(cdp_address: str, target_url: str, limit: int = 20) -> dict[str, Any]:
    script = _read_ext_script("content_spy_fb.js")
    tab = CdpTab(cdp_address)
    try:
        tab.navigate(target_url, wait_sec=4.0)
        tab.eval_js(f"window.__MUSE_SPY_LIMIT__ = {int(max(5, min(30, limit or 20)))};", await_promise=False)
        return tab.eval_js(script, await_promise=True, timeout=80.0) or {"ok": False, "posts": []}
    finally:
        tab.close()


def _attach_files_cdp(tab: CdpTab, abs_files: list[str], add_patterns: list[str]) -> str:
    """Attach files using official CDP Page.setInterceptFileChooserDialog (works on detached React inputs!)."""
    tab.send("Page.setInterceptFileChooserDialog", {"enabled": True})
    try:
        tab._events.clear()
        clicked = tab.eval_js(
            f"""(() => {{ {_SHARED_DOM_HELPERS}
              const b = _findBtn({json.dumps(add_patterns)});
              if (!b || _isDis(b)) return false;
              b.scrollIntoView({{block:'center'}}); b.click(); return true;
            }})()""",
            await_promise=False,
        )
        ev = tab.wait_event("Page.fileChooserOpened", timeout=5.0)
        if not ev and clicked:
            # Feed "Thêm ảnh/video" may open a submenu ("Tải từ máy tính" / "Thêm video")
            tab.eval_js(
                f"""(() => {{ {_SHARED_DOM_HELPERS}
                  const sub = _findBtn(["tai tu may", "tai len tu thiet bi", "upload from desktop", "them video", "them anh"]);
                  if (sub && !_isDis(sub)) sub.click();
                }})()""",
                await_promise=False,
            )
            ev = tab.wait_event("Page.fileChooserOpened", timeout=5.0)
        if ev:
            bn = (ev.get("params") or {}).get("backendNodeId")
            if bn:
                tab.send("DOM.setFileInputFiles", {"backendNodeId": int(bn), "files": abs_files})
                return "cdp_file_chooser"
        # Fallback: direct DOM.querySelectorAll('input[type="file"]')
        doc = tab.send("DOM.getDocument", {"depth": -1})
        q = tab.send("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": 'input[type="file"]'})
        nid = q.get("nodeId") or 0
        if nid:
            tab.send("DOM.setFileInputFiles", {"nodeId": int(nid), "files": abs_files})
            return "cdp_dom_input"
        raise RuntimeError("CDP không bắt được file chooser hoặc <input type='file'>.")
    finally:
        try:
            tab.send("Page.setInterceptFileChooserDialog", {"enabled": False})
        except Exception:
            pass


def cdp_publish_post(cdp_address: str, task: dict[str, Any]) -> dict[str, Any]:
    ctype = str(task.get("content_type") or "reel")
    is_reel = ctype == "reel"
    is_feed = ctype.startswith("feed_")
    is_group = ctype == "group_post"
    dry_run = bool(task.get("dry_run", False))
    aid = str(task.get("mbs_asset_id") or task.get("fb_page_id") or "").strip()
    bid = str(task.get("bm_id") or "").strip()
    if is_group:
        url = str(task.get("group_url") or "")
    else:
        ep = "composer" if is_feed else "reels_composer"
        url = f"https://business.facebook.com/latest/{ep}?asset_id={urllib.parse.quote(aid)}" + (f"&business_id={urllib.parse.quote(bid)}" if bid else "")

    mpaths = [str(pathlib.Path(p).resolve()) for p in (task.get("media_paths") or []) if p and pathlib.Path(p).is_file()]
    if not mpaths and task.get("video_path") and pathlib.Path(task["video_path"]).is_file():
        mpaths = [str(pathlib.Path(task["video_path"]).resolve())]

    tab = CdpTab(cdp_address)
    keep_open = dry_run
    try:
        tab.navigate(url, wait_sec=4.0)
        if is_group:
            tab.eval_js(
                f"""(() => {{ {_SHARED_DOM_HELPERS}
                  const b = _findBtn(["ban viet gi di", "write something", "tao bai viet"]);
                  if (b) b.click();
                }})()""",
                await_promise=False,
            )
            time.sleep(2.5)
        else:
            # 3-layer WRONG_PAGE_GUARD
            guard = tab.eval_js(
                f"""(() => {{ {_SHARED_DOM_HELPERS}
                  const expName = _norm({json.dumps(task.get('page_name',''))});
                  const expAid = {json.dumps(aid)};
                  const curAid = new URL(location.href).searchParams.get("asset_id") || "";
                  if (expAid && curAid && curAid !== expAid) return "WRONG_PAGE_GUARD[URL]: " + curAid;
                  if (expName && !_norm(document.body.innerText).includes(expName)) return "WRONG_PAGE_GUARD[PREVIEW]: missing " + expName;
                  return "OK";
                }})()""",
                await_promise=False,
            )
            if guard != "OK":
                raise RuntimeError(guard)

        attach_method = "none"
        if mpaths:
            pats = ["them video", "add video"] if is_reel else ["them anh/video", "them anh hoac video", "add photo/video", "them video", "them anh"]
            attach_method = _attach_files_cdp(tab, mpaths, pats)
            time.sleep(3.5)

        cap = str(task.get("caption") or "").strip()
        if cap:
            focused = tab.eval_js(
                f"""(() => {{ {_SHARED_DOM_HELPERS}
                  const els = Array.from(document.querySelectorAll('div[contenteditable="true"], [role="textbox"], div[role="combobox"][aria-label]')).filter(_isVis);
                  const b = els.find((e) => _accName(e).includes("hay viet vao o hop thoai") || _accName(e).includes("cho nguoi xem biet thuoc phim"))
                         || els.find((e) => e.getAttribute("contenteditable") === "true" && !_accName(e).includes("tim kiem"));
                  if (!b) return false;
                  b.scrollIntoView({{block:'center'}}); b.click(); b.focus(); return true;
                }})()""",
                await_promise=False,
            )
            if focused:
                for ch in cap:
                    if ch == "\n":
                        tab.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "modifiers": 8})
                        tab.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "modifiers": 8})
                    else:
                        tab.send("Input.insertText", {"text": ch})
                    time.sleep(random.uniform(0.025, 0.065))
                time.sleep(0.8)

        if is_reel and not is_group:
            for _ in range(3):
                for _w in range(90):
                    act = tab.eval_js(
                        f"""(() => {{ {_SHARED_DOM_HELPERS}
                          const nxt = _findBtn(["tiep", "next", "tiep tuc"], {{exact:true, excludeStepper:true}});
                          if (nxt && !_isDis(nxt)) {{ nxt.click(); return "next"; }}
                          const pub = _findBtn(["chia se", "share", "dang", "publish"], {{exact:true, footerOnly:true, excludeStepper:true, exclude:["len lich","schedule","hoan tat sau","nhap"]}});
                          if (pub && !_isDis(pub)) return "pub";
                          return "wait";
                        }})()""",
                        await_promise=False,
                    )
                    if act in ("next", "pub"):
                        break
                    time.sleep(1.5)
                if act == "next":
                    time.sleep(2.5)
                    continue
                break

        # Ensure schedule switch OFF & toggle AI label if requested
        ai_toggled = tab.eval_js(
            f"""(async () => {{ {_SHARED_DOM_HELPERS}
              for (const sw of document.querySelectorAll('input[role="switch"], div[role="switch"]')) {{
                const t = _accName(sw) + " " + _norm(sw.closest("div,label,section")?.parentElement?.innerText || "");
                if (/(dat ngay va gio|set date and time)/.test(t) && (sw.checked || sw.getAttribute("aria-checked") === "true")) {{
                  sw.click(); await new Promise(r=>setTimeout(r,400));
                }}
              }}
              if (!{json.dumps(bool(task.get('mark_ai_generated')))}) return false;
              const findAi = () => Array.from(document.querySelectorAll('input[role="switch"], div[role="switch"], input[type="checkbox"]')).find((sw) => {{
                const t = _accName(sw) + " " + _norm(sw.closest("div,label,section")?.parentElement?.innerText || "");
                return /(them nhan ai|nhan ai|ai info|ai label|noi dung do ai)/.test(t) && !_isDis(sw);
              }});
              let sw = findAi();
              if (!sw) {{
                for (const b of document.querySelectorAll('div[role="button"], button, [aria-expanded="false"]')) {{
                  if (!_isVis(b) || b.getBoundingClientRect().left < 160) continue;
                  const bt = _norm(b.innerText || b.getAttribute("aria-label") || "");
                  if (/^(hien thi them|xem them|show more|see more|cai dat|settings|tuy chon khac)/.test(bt)) {{
                    b.click(); await new Promise(r=>setTimeout(r,450));
                  }}
                }}
                sw = findAi();
              }}
              if (sw) {{
                if (!(sw.checked || sw.getAttribute("aria-checked") === "true")) {{ sw.click(); await new Promise(r=>setTimeout(r,500)); }}
                return true;
              }}
              return false;
            }})()""",
            await_promise=True,
        )

        pub_label = tab.eval_js(
            f"""(() => {{ {_SHARED_DOM_HELPERS}
              const b = _findBtn(["chia se", "share", "dang", "post", "publish"], {{exact:true, footerOnly:{json.dumps(not is_group)}, excludeStepper:{json.dumps(not is_group)}, exclude:["len lich","schedule","hoan tat sau","nhap","huy"]}});
              if (!b || _isDis(b)) return "";
              b.scrollIntoView({{block:'center'}});
              if ({json.dumps(dry_run)}) {{ b.style.outline="4px solid #10b981"; b.style.boxShadow="0 0 24px #10b981"; }}
              return (b.innerText || b.getAttribute("aria-label") || "Đăng").trim();
            }})()""",
            await_promise=False,
        )
        if not pub_label:
            raise RuntimeError("Không tìm thấy nút Đăng/Chia sẻ hợp lệ đang bật.")

        if dry_run:
            return {"ok": True, "dry_run": True, "driver": "cdp", "attach_method": attach_method, "ai_label_toggled": bool(ai_toggled), "publish_btn_text": pub_label, "message": f"CDP Dry-run OK (attach={attach_method}) — dừng trước nút '{pub_label}'!"}

        tab.eval_js(
            f"""(() => {{ {_SHARED_DOM_HELPERS}
              const b = _findBtn(["chia se", "share", "dang", "post", "publish"], {{exact:true, footerOnly:{json.dumps(not is_group)}, excludeStepper:{json.dumps(not is_group)}, exclude:["len lich","schedule","hoan tat sau","nhap","huy"]}});
              if (b && !_isDis(b)) b.click();
            }})()""",
            await_promise=False,
        )
        post_url = ""
        for _ in range(30):
            time.sleep(2.5)
            cur = str(tab.eval_js("location.href", await_promise=False) or "")
            if any(k in cur for k in ("/reel/", "/posts/", "/videos/", "/permalink/")):
                post_url = cur.split("?")[0]
                break
            if not is_group and "composer" not in cur:
                break
        return {"ok": True, "dry_run": False, "driver": "cdp", "attach_method": attach_method, "post_url": post_url, "post_verified": bool(post_url)}
    finally:
        tab.close(keep_tab=keep_open)
