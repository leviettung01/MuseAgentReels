/* Muse Auto Upload — Chrome Extension MV3 Service Worker
 * Connects to local Muse Agent Studio over WebSocket (ws://127.0.0.1:18630/ws/fb-extension)
 * and executes 100% real-browser Facebook Reels publishing, commenting, and Page scanning.
 */

const EXT_VERSION = (chrome.runtime && chrome.runtime.getManifest && chrome.runtime.getManifest().version) || "1.2.0";
const DEFAULT_CFG = {
  serverUrl: "http://127.0.0.1:18630",
  profileName: "VIA_01",
  token: "",
  autoCloseTab: true,
};

let ws = null;
let wsConnected = false;
let reconnectDelayMs = 2000;
let reconnectTimer = null;
let pingTimer = null;
let activeTaskId = "";
let cfgCache = { ...DEFAULT_CFG };

async function loadCfg() {
  const res = await chrome.storage.local.get(Object.keys(DEFAULT_CFG));
  cfgCache = { ...DEFAULT_CFG, ...res };
  return cfgCache;
}

async function addLog(msg, level = "info") {
  const ts = new Date().toLocaleTimeString("vi-VN", { hour12: false });
  const entry = `[${ts}] ${msg}`;
  console.log(`[MuseReels][${level}]`, entry);
  const { logs = [] } = await chrome.storage.local.get("logs");
  logs.push({ ts, level, msg });
  if (logs.length > 40) logs.splice(0, logs.length - 40);
  await chrome.storage.local.set({ logs, wsConnected, activeTaskId, lastUpdate: Date.now() });
}

function setBadge(connected, busy = false) {
  if (busy) {
    chrome.action.setBadgeText({ text: "UP" });
    chrome.action.setBadgeBackgroundColor({ color: "#f59e0b" });
  } else if (connected) {
    chrome.action.setBadgeText({ text: "ON" });
    chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
  } else {
    chrome.action.setBadgeText({ text: "OFF" });
    chrome.action.setBadgeBackgroundColor({ color: "#ef4444" });
  }
}

function wsSend(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
    return true;
  }
  return false;
}

function buildWsUrl(cfg) {
  const base = (cfg.serverUrl || DEFAULT_CFG.serverUrl).replace(/\/+$/, "").replace(/^http/i, "ws");
  const qs = new URLSearchParams({ profile: cfg.profileName || "VIA_01" });
  if (cfg.token) qs.set("token", cfg.token);
  return `${base}/ws/fb-extension?${qs.toString()}`;
}

async function connectWs(force = false) {
  const cfg = await loadCfg();
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    if (!force) return;
    try { ws.close(); } catch (_) {}
  }
  clearTimeout(reconnectTimer);
  clearInterval(pingTimer);

  const url = buildWsUrl(cfg);
  try {
    ws = new WebSocket(url);
  } catch (err) {
    await addLog(`Lỗi tạo WebSocket: ${err.message}`, "error");
    scheduleReconnect();
    return;
  }

  ws.onopen = async () => {
    wsConnected = true;
    reconnectDelayMs = 2000;
    setBadge(true, Boolean(activeTaskId));
    wsSend({ type: "hello", profile_name: cfg.profileName, ext_version: EXT_VERSION });
    await addLog(`Đã kết nối tới Studio (${cfg.profileName})`);
    pingTimer = setInterval(() => {
      wsSend({ type: "ping", ts: Date.now() });
    }, 20000);
  };

  ws.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (!msg || !msg.type) return;
    if (msg.type === "welcome" || msg.type === "pong") return;
    if (msg.type === "publish_reel") {
      handlePublishReel(msg).catch(async (err) => {
        wsSend({ type: "task_error", task_id: msg.task_id, error: String(err?.message || err), dry_run: !!msg.dry_run, dom_snapshots: err?.dom_snapshots || [] });
        activeTaskId = "";
        setBadge(wsConnected, false);
      });
    } else if (msg.type === "scan_pages") {
      handleScanPages(msg.req_id || "").catch(async (err) => {
        wsSend({ type: "scan_pages_result", req_id: msg.req_id || "", error: String(err?.message || err), pages: [] });
        await addLog(`Lỗi quét Page: ${err.message}`, "error");
      });
    } else if (msg.type === "selector_health") {
      handleSelectorHealth(msg).catch((err) => {
        wsSend({ type: "selector_health_result", req_id: msg.req_id || "", ok: false, error: String(err?.message || err) });
      });
    } else if (msg.type === "sync_metrics") {
      handleSyncMetrics(msg).catch((err) => {
        wsSend({ type: "sync_metrics_result", req_id: msg.req_id || "", ok: false, error: String(err?.message || err) });
      });
    } else if (msg.type === "sync_inbox") {
      handleSyncInbox(msg).catch((err) => {
        wsSend({ type: "sync_inbox_result", req_id: msg.req_id || "", ok: false, error: String(err?.message || err) });
      });
    } else if (msg.type === "send_inbox_reply") {
      handleSendInboxReply(msg).catch((err) => {
        wsSend({ type: "inbox_reply_result", req_id: msg.req_id || "", ok: false, error: String(err?.message || err) });
      });
    } else if (msg.type === "spy_fb_page") {
      handleSpyFbPage(msg).catch((err) => {
        wsSend({ type: "spy_fb_page_result", req_id: msg.req_id || "", ok: false, error: String(err?.message || err), posts: [] });
      });
    }
  };

  ws.onclose = async () => {
    wsConnected = false;
    clearInterval(pingTimer);
    setBadge(false, false);
    await addLog("Mất kết nối Studio — đang tự thử kết nối lại...", "warn");
    scheduleReconnect();
  };

  ws.onerror = () => {
    try { ws.close(); } catch (_) {}
  };
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(() => {
    reconnectDelayMs = Math.min(12000, Math.round(reconnectDelayMs * 1.5));
    connectWs(false);
  }, reconnectDelayMs);
}

// MV3 Service Worker keepalive alarm (every 24s)
chrome.alarms.create("muse-ws-keepalive", { periodInMinutes: 0.4 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "muse-ws-keepalive") {
    if (!wsConnected || !ws || ws.readyState !== WebSocket.OPEN) {
      connectWs(false);
    } else {
      wsSend({ type: "heartbeat", ts: Date.now() });
    }
  }
});

chrome.runtime.onInstalled.addListener(() => connectWs(true));
chrome.runtime.onStartup.addListener(() => connectWs(true));

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "popup_reconnect") {
    connectWs(true).then(() => sendResponse({ ok: true }));
    return true;
  }
  if (msg?.type === "popup_scan_pages") {
    handleScanPages(`popup_${Date.now()}`)
      .then((res) => sendResponse({ ok: true, ...res }))
      .catch((err) => sendResponse({ ok: false, error: String(err?.message || err) }));
    return true;
  }
  if (msg?.type === "popup_scan_current_tab") {
    handleScanCurrentTab(`popup_cur_${Date.now()}`)
      .then((res) => sendResponse({ ok: true, ...res }))
      .catch((err) => sendResponse({ ok: false, error: String(err?.message || err) }));
    return true;
  }
  if (msg?.type === "popup_status") {
    sendResponse({ wsConnected, activeTaskId, cfg: cfgCache });
    return true;
  }
});

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function waitTabComplete(tabId, timeoutMs = 45000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(listener);
      reject(new Error("Timeout tải trang Facebook."));
    }, timeoutMs);
    function listener(id, info) {
      if (id === tabId && info.status === "complete") {
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve();
      }
    }
    chrome.tabs.get(tabId, (tab) => {
      if (chrome.runtime.lastError) {
        clearTimeout(timer);
        reject(new Error(chrome.runtime.lastError.message));
        return;
      }
      if (tab && tab.status === "complete") {
        clearTimeout(timer);
        resolve();
      } else {
        chrome.tabs.onUpdated.addListener(listener);
      }
    });
  });
}

function uint8ToBase64(bytes) {
  let binary = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

async function fetchMediaBytes(url) {
  const resp = await fetch(url, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Không tải được tệp media từ Studio (HTTP ${resp.status})`);
  const buf = await resp.arrayBuffer();
  if (buf.byteLength < 100) throw new Error("Tệp media quá nhỏ hoặc rỗng.");
  return new Uint8Array(buf);
}

function targetUrlForTask(task) {
  const ctype = String(task.content_type || "reel");
  if (ctype === "group_post") {
    if (task.group_url) return task.group_url;
    throw new Error("Thiếu group_url cho bài đăng Group.");
  }
  const aid = (task.mbs_asset_id || "").trim();
  const fid = (task.fb_page_id || "").trim();
  const bid = (task.bm_id || "").trim();
  if (task.publish_mode === "fb_direct") {
    if (task.page_url) return task.page_url;
    if (fid) return `https://www.facebook.com/${fid}`;
  }
  const mbsId = aid || fid;
  const endpoint = ctype.startsWith("feed_") ? "composer" : "reels_composer";
  if (mbsId) {
    return `https://business.facebook.com/latest/${endpoint}?asset_id=${encodeURIComponent(mbsId)}${bid ? `&business_id=${encodeURIComponent(bid)}` : ""}`;
  }
  if (task.meta_business_url && task.meta_business_url.includes("business.facebook.com")) {
    return task.meta_business_url;
  }
  if (task.page_url) return task.page_url;
  throw new Error("Page chưa có mbs_asset_id / fb_page_id / page_url / meta_business_url.");
}

async function attachFilesViaMainWorld(tabId, loadedMedia, addPatterns) {
  // Stage media chunks inside MAIN world without exceeding IPC limits
  await chrome.scripting.executeScript({
    target: { tabId },
    world: "MAIN",
    func: (count) => { window.__MUSE_MAIN_STAGE__ = Array.from({ length: count }, () => ({ filename: "", mime: "", chunks: [] })); },
    args: [loadedMedia.length],
  });
  const CHUNK = 1500 * 1024;
  for (let fi = 0; fi < loadedMedia.length; fi++) {
    const item = loadedMedia[fi];
    const total = Math.ceil(item.bytes.length / CHUNK);
    for (let i = 0; i < total; i++) {
      const slice = item.bytes.subarray(i * CHUNK, Math.min(item.bytes.length, (i + 1) * CHUNK));
      const b64 = uint8ToBase64(slice);
      await chrome.scripting.executeScript({
        target: { tabId },
        world: "MAIN",
        func: (idx, fn, mime, data) => {
          const st = window.__MUSE_MAIN_STAGE__ && window.__MUSE_MAIN_STAGE__[idx];
          if (st) { st.filename = fn; st.mime = mime; st.chunks.push(data); }
        },
        args: [fi, item.filename, item.mime, b64],
      });
    }
  }
  const execArr = await chrome.scripting.executeScript({
    target: { tabId },
    world: "MAIN",
    func: async (patterns) => {
      const norm = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "d").toLowerCase().replace(/\s+/g, " ").trim();
      const stage = window.__MUSE_MAIN_STAGE__ || [];
      const dt = new DataTransfer();
      for (const rec of stage) {
        const arrs = rec.chunks.map((b64) => {
          const bin = atob(b64);
          const u8 = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
          return u8;
        });
        dt.items.add(new File([new Blob(arrs, { type: rec.mime || "video/mp4" })], rec.filename || "media.mp4", { type: rec.mime || "video/mp4", lastModified: Date.now() }));
      }
      delete window.__MUSE_MAIN_STAGE__;

      const origClick = HTMLInputElement.prototype.click;
      let intercepted = false;
      HTMLInputElement.prototype.click = function (...args) {
        if (this && this.type === "file") {
          try {
            this.files = dt.files;
            this.dispatchEvent(new Event("input", { bubbles: true }));
            this.dispatchEvent(new Event("change", { bubbles: true }));
            intercepted = true;
            return; // suppress blocking OS file picker!
          } catch (_) {}
        }
        return origClick.apply(this, args);
      };
      try {
        const btns = Array.from(document.querySelectorAll('div[role="button"], button, span[role="button"], [role="menuitem"]'));
        const btn = btns.find((b) => {
          const r = b.getBoundingClientRect();
          if (r.width === 0 || r.height === 0) return false;
          if (b.disabled || b.getAttribute("aria-disabled") === "true") return false;
          const t = norm(b.innerText || b.getAttribute("aria-label") || "");
          return patterns.some((p) => t.includes(norm(p)));
        });
        if (btn) {
          btn.click();
          await new Promise((r) => setTimeout(r, 900));
          // If clicking opened a menu (e.g. Feed "Tải ảnh/video lên"), click the first upload menuitem
          if (!intercepted) {
            const sub = Array.from(document.querySelectorAll('[role="menuitem"], div[role="button"], button')).find((b) => {
              const r = b.getBoundingClientRect();
              if (r.width === 0 || r.height === 0) return false;
              const t = norm(b.innerText || b.getAttribute("aria-label") || "");
              return /(tai tu may|tai len tu thiet bi|upload from desktop|tai anh len|tai video len|them video|them anh)/.test(t) && b !== btn;
            });
            if (sub) {
              sub.click();
              await new Promise((r) => setTimeout(r, 900));
            }
          }
        }
        if (!intercepted) {
          // Check if clicking mounted a new file input into DOM
          const ins = Array.from(document.querySelectorAll('input[type="file"]'));
          const target = ins.find((i) => /video|image|\*/i.test(i.getAttribute("accept") || "")) || ins[0];
          if (target) {
            target.files = dt.files;
            target.dispatchEvent(new Event("input", { bubbles: true }));
            target.dispatchEvent(new Event("change", { bubbles: true }));
            intercepted = true;
            return { ok: true, intercepted: true, method: "post_click_dom" };
          }
        }
        return { ok: intercepted, intercepted, method: intercepted ? "click_hook" : "none", foundBtn: Boolean(btn) };
      } finally {
        HTMLInputElement.prototype.click = origClick;
      }
    },
    args: [addPatterns || ["them video", "add video"]],
  });
  return (execArr && execArr[0] && execArr[0].result) || { ok: false };
}

async function handlePublishReel(task) {
  const tid = task.task_id;
  const ctype = String(task.content_type || "reel");
  activeTaskId = tid;
  setBadge(wsConnected, true);
  await addLog(`Bắt đầu ${task.dry_run ? "[DRY-RUN] " : ""}[${ctype}] ${task.video_filename} → ${task.page_name}`);
  wsSend({ type: "task_progress", task_id: tid, stage: "opening_page", message: `Đang tải media (${ctype}) từ Studio...` });

  const mediaSpec = Array.isArray(task.media_files) && task.media_files.length
    ? task.media_files
    : (task.video_download_url ? [{ filename: task.video_filename || "reel.mp4", download_url: task.video_download_url, mime: "video/mp4" }] : []);
  const loadedMedia = [];
  for (const mf of mediaSpec) {
    const bytes = await fetchMediaBytes(mf.download_url);
    loadedMedia.push({ filename: mf.filename || "media.mp4", mime: mf.mime || "video/mp4", bytes });
  }
  const startUrl = targetUrlForTask(task);
  const tab = await chrome.tabs.create({ url: startUrl, active: true });

  try {
    wsSend({ type: "task_progress", task_id: tid, stage: "opening_page", message: `Đang mở trang đăng (${task.publish_mode === "fb_direct" ? "FB Direct" : "Meta Business Suite"})...` });
    await waitTabComplete(tab.id, 45000);
    await sleep(3000);

    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_fb.js"] });
    await sleep(400);

    const publishResult = await new Promise((resolve, reject) => {
      const port = chrome.tabs.connect(tab.id, { name: "muse-reels-worker" });
      let settled = false;
      const timer = setTimeout(() => {
        if (!settled) {
          settled = true;
          try { port.disconnect(); } catch (_) {}
          reject(new Error("Timeout đăng Reels (quá 9 phút)."));
        }
      }, 9 * 60 * 1000);

      port.onMessage.addListener(async (m) => {
        if (m.type === "progress") {
          wsSend({ type: "task_progress", task_id: tid, stage: m.stage, message: m.message });
          addLog(`[${tid}] ${m.message}`);
        } else if (m.type === "attach_via_main_world") {
          try {
            const res = await attachFilesViaMainWorld(tab.id, loadedMedia, m.addPatterns);
            port.postMessage({ type: "attach_via_main_world_result", rid: m.rid, result: res });
          } catch (e) {
            port.postMessage({ type: "attach_via_main_world_result", rid: m.rid, result: { ok: false, error: String(e?.message || e) } });
          }
        } else if (m.type === "done" && !settled) {
          settled = true;
          clearTimeout(timer);
          resolve(m);
        } else if (m.type === "error" && !settled) {
          settled = true;
          clearTimeout(timer);
          const err = new Error(m.error || "Lỗi content script");
          err.dom_snapshots = m.dom_snapshots || [];
          reject(err);
        }
      });

      port.onDisconnect.addListener(() => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(new Error("Tab Facebook vừa tải lại hoặc bị đóng trong lúc đăng."));
        }
      });

      // Stream all media files in 1.5 MB base64 chunks to avoid Chrome IPC limit
      const CHUNK = 1500 * 1024;
      for (let fi = 0; fi < loadedMedia.length; fi++) {
        const mf = loadedMedia[fi];
        const totalChunks = Math.ceil(mf.bytes.length / CHUNK);
        port.postMessage({ type: "file_start", fileIndex: fi, filename: mf.filename, mime: mf.mime, totalChunks, totalBytes: mf.bytes.length });
        for (let i = 0; i < totalChunks; i++) {
          const slice = mf.bytes.subarray(i * CHUNK, Math.min(mf.bytes.length, (i + 1) * CHUNK));
          port.postMessage({ type: "file_chunk", fileIndex: fi, index: i, data: uint8ToBase64(slice) });
        }
      }
      port.postMessage({ type: "run_publish", task });
    });

    if (task.dry_run) {
      wsSend({
        type: "task_done",
        task_id: tid,
        dry_run: true,
        post_url: "",
        comment_status: "skipped",
        ai_label_toggled: Boolean(publishResult.ai_label_toggled),
        publish_btn_text: publishResult.publish_btn_text || "",
        dom_snapshots: publishResult.dom_snapshots || [],
        message: publishResult.message || "Đã kiểm tra sẵn sàng tới nút Đăng",
      });
      await addLog(`Dry-run OK: ${task.page_name} (giữ tab để bạn kiểm tra)`);
      return;
    }

    let postUrl = publishResult.post_url || "";
    // Fallback: locate latest published Reel URL on Page if not captured directly
    if (!postUrl && (task.page_url || task.fb_page_id || task.mbs_asset_id)) {
      wsSend({ type: "task_progress", task_id: tid, stage: "waiting_reel_url", message: "Đang lấy link Reel vừa xuất bản..." });
      await sleep(8000);
      let reelsTabUrl = "";
      if (task.page_url && task.page_url.includes("facebook.com/")) {
        const cleanP = task.page_url.replace(/\/+$/, "");
        reelsTabUrl = cleanP.includes("profile.php?id=") ? `${cleanP}&sk=reels_tab` : `${cleanP}/reels/`;
      } else {
        const navId = task.fb_page_id || task.mbs_asset_id;
        reelsTabUrl = `https://www.facebook.com/${encodeURIComponent(navId)}/reels/`;
      }
      await chrome.tabs.update(tab.id, { url: reelsTabUrl });
      await waitTabComplete(tab.id, 35000);
      await sleep(3000);
      const resArr = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => {
          const links = Array.from(document.querySelectorAll('a[href*="/reel/"]'));
          for (const a of links) {
            const m = (a.href || "").match(/https:\/\/www\.facebook\.com\/reel\/\d+/);
            if (m) return m[0];
          }
          return "";
        },
      });
      postUrl = (resArr && resArr[0] && resArr[0].result) || "";
    }

    // Optional: Auto-comment 1 time right after publish
    let commentStatus = "skipped";
    const cmt = (task.comment_text || "").trim();
    if (cmt && postUrl) {
      const waitSec = Math.max(8, Number(task.comment_delay_sec || 20));
      wsSend({ type: "task_progress", task_id: tid, stage: "commenting_link", message: `Đợi ${waitSec}s rồi tự comment link Affiliate...` });
      await sleep(waitSec * 1000);
      await chrome.tabs.update(tab.id, { url: postUrl });
      await waitTabComplete(tab.id, 35000);
      await sleep(3500);
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_fb.js"] });
      await sleep(400);
      try {
        const cmtRes = await new Promise((resolve, reject) => {
          const port = chrome.tabs.connect(tab.id, { name: "muse-reels-worker" });
          const tmr = setTimeout(() => reject(new Error("Timeout comment")), 60000);
          port.onMessage.addListener((m) => {
            if (m.type === "done") { clearTimeout(tmr); resolve(m); }
            else if (m.type === "error") { clearTimeout(tmr); reject(new Error(m.error)); }
          });
          port.postMessage({ type: "run_comment", comment_text: cmt, typing_min_ms: task.typing_min_ms || 35, typing_max_ms: task.typing_max_ms || 95 });
        });
        commentStatus = cmtRes.comment_status || "posted";
      } catch (cerr) {
        commentStatus = "failed";
        await addLog(`Cảnh báo: Đã đăng Reel nhưng comment lỗi (${cerr.message})`, "warn");
      }
    }

    wsSend({ type: "task_done", task_id: tid, post_url: postUrl, post_verified: Boolean(postUrl), comment_status: commentStatus, dry_run: false });
    await addLog(`HOÀN TẤT ${task.page_name} → ${postUrl || "(đã đăng)"} [comment=${commentStatus}]`);
    if (cfgCache.autoCloseTab) {
      await sleep(5000);
      try { await chrome.tabs.remove(tab.id); } catch (_) {}
    }
  } finally {
    activeTaskId = "";
    setBadge(wsConnected, false);
  }
}

function unpackScanResult(execArr) {
  const raw = execArr && execArr[0] ? execArr[0].result : null;
  if (Array.isArray(raw)) return { scanner_version: "1.0", source: "legacy", pages: raw, groups_summary: [], bm_ids: [], warnings: [], debug: {} };
  if (raw && typeof raw === "object") {
    return {
      scanner_version: String(raw.scanner_version || "1.0"),
      source: String(raw.source || "unknown"),
      pages: raw.pages || [],
      groups_summary: raw.groups_summary || [],
      bm_ids: raw.bm_ids || [],
      warnings: raw.warnings || [],
      debug: raw.debug || {},
    };
  }
  return { scanner_version: "1.0", source: "empty", pages: [], groups_summary: [], bm_ids: [], warnings: [], debug: {} };
}

async function handleScanCurrentTab(reqId) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const u = (tab && tab.url) || "";
  const isYourPages = u.includes("www.facebook.com/pages") && !/category=(invites|liked|discover|top)/i.test(u);
  const isMbs = u.includes("business.facebook.com/") && !u.includes("/settings");
  if (!isYourPages && !isMbs) {
    throw new Error("Chỉ quét trên facebook.com/pages/?category=your_pages hoặc business.facebook.com/latest/home để tránh dính Page lạ.");
  }
  await addLog(`Đang quét trực tiếp tab đang mở (v2.0): ${u.slice(0, 60)}...`);
  const r = unpackScanResult(await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_scan.js"] }));
  wsSend({
    type: "scan_pages_result",
    req_id: reqId,
    scanner_version: r.scanner_version,
    pages: r.pages,
    groups_summary: r.groups_summary,
    warnings: r.warnings,
    debug: { current_tab: r.debug },
  });
  await addLog(`Quét tab hiện tại xong: ${r.pages.length} ứng viên Page (mở Studio để xem trước & xác nhận).`);
  return { count: r.pages.length };
}

async function handleScanPages(reqId) {
  const sendProg = (stage, message, percent) => {
    wsSend({ type: "scan_progress", req_id: reqId, stage, message, percent });
  };
  await addLog("Bắt đầu quét Fanpage chuẩn v2.0 (Bước 1/2: Facebook Trang bạn quản lý)...");
  sendProg("your_pages", "Bước 1/2: Đang mở Facebook 'Trang bạn quản lý'...", 20);
  const allRawPages = [];
  const groupsSummary = [];
  const warnings = [];
  const bmSet = new Set();
  const debugInfo = { scanner_version: "2.0" };
  const tab = await chrome.tabs.create({ url: "https://www.facebook.com/pages/?category=your_pages&ref=bookmarks", active: true });
  try {
    // Stage 1: www.facebook.com/pages/?category=your_pages (strict DOM cards + ID-anchored enrichment)
    await waitTabComplete(tab.id, 45000);
    sendProg("your_pages_scroll", "Bước 1/2: Đang cuộn & đọc từng card Fanpage trên Facebook...", 38);
    await sleep(3000);
    const s1 = unpackScanResult(await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_scan.js"] }));
    allRawPages.push(...s1.pages);
    s1.bm_ids.forEach((b) => bmSet.add(b));
    warnings.push(...s1.warnings);
    debugInfo.your_pages = s1.debug;
    await addLog(`Bước 1 xong: ${s1.pages.length} card Page trên your_pages.`);
    sendProg("your_pages_done", `Bước 1/2 xong: tìm thấy ${s1.pages.length} Fanpage. Đang chuyển sang Meta Business Suite...`, 55);

    // Stage 2: business.facebook.com/latest/home (MBS Asset Switcher popover — iterates every BM & personal group)
    try {
      await addLog("Bước 2/2: Đang quét MBS Asset Switcher (tách nhóm BM & cá nhân)...");
      await chrome.tabs.update(tab.id, { url: "https://business.facebook.com/latest/home" });
      await waitTabComplete(tab.id, 45000);
      sendProg("mbs_switcher", "Bước 2/2: Đang mở bộ chuyển tài sản MBS để tách nhóm BM & cá nhân...", 75);
      await sleep(3500);
      const s2 = unpackScanResult(await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_scan.js"] }));
      allRawPages.push(...s2.pages);
      groupsSummary.push(...s2.groups_summary);
      s2.bm_ids.forEach((b) => bmSet.add(b));
      warnings.push(...s2.warnings);
      debugInfo.mbs_home = s2.debug;
      await addLog(`Bước 2 xong: ${s2.pages.length} Trang Facebook trong ${s2.groups_summary.length} nhóm MBS.`);
      sendProg("merging", `Bước 2/2 xong: ${s2.pages.length} Page / ${s2.groups_summary.length} nhóm MBS. Đang đối chiếu...`, 92);
    } catch (e2) {
      debugInfo.mbs_err = String(e2?.message || e2);
      warnings.push(`Không quét được MBS Asset Switcher: ${debugInfo.mbs_err}`);
    }

    // Backend (core/reels_hub.py) performs canonical 2-source union merge & returns a Staging Preview (never silently inserts!)
    wsSend({
      type: "scan_pages_result",
      req_id: reqId,
      scanner_version: "2.0",
      pages: allRawPages,
      groups_summary: groupsSummary,
      warnings,
      debug: debugInfo,
    });
    await addLog(`QUÉT HOÀN TẤT (v2.0): ${allRawPages.length} bản ghi thô từ 2 nguồn (${bmSet.size} BM). Mở Studio để xem trước & xác nhận nhập.`);
    if (cfgCache.autoCloseTab) {
      await sleep(2000);
      try { await chrome.tabs.remove(tab.id); } catch (_) {}
    }
    return { count: allRawPages.length, debug: debugInfo };
  } catch (err) {
    wsSend({ type: "scan_pages_result", req_id: reqId, scanner_version: "2.0", error: String(err?.message || err), pages: [], warnings });
    throw err;
  }
}

async function handleSelectorHealth(msg) {
  const aid = encodeURIComponent(msg.mbs_asset_id || "");
  const bid = msg.bm_id ? `&business_id=${encodeURIComponent(msg.bm_id)}` : "";
  const pageName = String(msg.page_name || "");
  const probe = async (tabId, expectedPage) => {
    const resArr = await chrome.scripting.executeScript({
      target: { tabId },
      func: (exp) => {
        const norm = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "d").toLowerCase().replace(/\s+/g, " ").trim();
        const accName = (el) => {
          const ids = (el.getAttribute("aria-labelledby") || "").trim().split(/\s+/).filter(Boolean);
          const labelled = ids.map((i) => document.getElementById(i)?.innerText || "").join(" ");
          return norm([el.getAttribute("aria-label") || "", labelled, el.innerText || ""].join(" "));
        };
        const bt = norm(document.body.innerText || "");
        const combos = Array.from(document.querySelectorAll('[role="combobox"], button[aria-haspopup="listbox"], div[role="button"][aria-haspopup="listbox"]'));
        const hasCombo = combos.some((c) => {
          const al = accName(c);
          return (/(dang len|post to)/.test(al) || (exp && al.includes(norm(exp))));
        });
        const hasCaption = Array.from(document.querySelectorAll('[aria-label], [aria-placeholder]')).some((el) => {
          const al = norm((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("aria-placeholder") || ""));
          return al.includes("hay viet vao o hop thoai de them van ban") || al.includes("cho nguoi xem biet thuoc phim");
        });
        const hasScheduleSwitch = Array.from(document.querySelectorAll('input[role="switch"], div[role="switch"]')).some((sw) => {
          const c = sw.closest("div, label, section")?.parentElement || sw.parentElement;
          return /(dat ngay va gio|set date and time)/.test(norm((sw.getAttribute("aria-label") || "") + " " + (c ? c.innerText : "")));
        });
        const hasAddMedia = bt.includes("them video") || bt.includes("them anh/video") || bt.includes("add video");
        return { url: location.href, hasCombo, hasCaption, hasAddMedia, hasScheduleSwitch, fileInputs: document.querySelectorAll('input[type="file"]').length };
      },
      args: [expectedPage],
    });
    return (resArr && resArr[0] && resArr[0].result) || {};
  };
  const tab = await chrome.tabs.create({ url: `https://business.facebook.com/latest/reels_composer?asset_id=${aid}${bid}`, active: false });
  try {
    await waitTabComplete(tab.id, 40000);
    await sleep(3000);
    const reels = await probe(tab.id, pageName);
    await chrome.tabs.update(tab.id, { url: `https://business.facebook.com/latest/composer?asset_id=${aid}${bid}` });
    await waitTabComplete(tab.id, 40000);
    await sleep(3000);
    const feed = await probe(tab.id, pageName);
    const broken = [];
    if (!reels.hasCombo) broken.push("reels.combobox_dang_len");
    if (!reels.hasCaption) broken.push("reels.caption_aria_label");
    if (!reels.hasAddMedia) broken.push("reels.add_media_btn");
    if (!feed.hasCombo) broken.push("feed.combobox_dang_len");
    if (!feed.hasCaption) broken.push("feed.caption_aria_label");
    if (!feed.hasAddMedia) broken.push("feed.add_media_btn");
    wsSend({ type: "selector_health_result", req_id: msg.req_id, ok: broken.length === 0, broken, reels, feed });
  } finally {
    try { await chrome.tabs.remove(tab.id); } catch (_) {}
  }
}

async function handleSyncMetrics(msg) {
  const aid = encodeURIComponent(msg.mbs_asset_id || "");
  const bid = msg.bm_id ? `&business_id=${encodeURIComponent(msg.bm_id)}` : "";
  const url = `https://business.facebook.com/latest/posts/published_posts/?asset_id=${aid}${bid}`;
  const tab = await chrome.tabs.create({ url, active: false });
  try {
    await waitTabComplete(tab.id, 45000);
    await sleep(3500);
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: (lim) => { window.__MUSE_METRICS_LIMIT__ = lim; }, args: [Number(msg.limit || 25)] });
    const resArr = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_analytics.js"] });
    const r = (resArr && resArr[0] && resArr[0].result) || { ok: false, error: "Không đọc được kết quả." };
    wsSend({ type: "sync_metrics_result", req_id: msg.req_id, ...r });
  } finally {
    try { await chrome.tabs.remove(tab.id); } catch (_) {}
  }
}

async function handleSyncInbox(msg) {
  const aid = encodeURIComponent(msg.mbs_asset_id || "");
  const bid = msg.bm_id ? `&business_id=${encodeURIComponent(msg.bm_id)}` : "";
  const url = `https://business.facebook.com/latest/inbox/all?asset_id=${aid}${bid}`;
  const tab = await chrome.tabs.create({ url, active: false });
  try {
    await waitTabComplete(tab.id, 45000);
    await sleep(3500);
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: (c) => { window.__MUSE_INBOX_CFG__ = c; }, args: [{ mode: "read", limit: Number(msg.limit || 25) }] });
    const resArr = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_inbox.js"] });
    const r = (resArr && resArr[0] && resArr[0].result) || { ok: false, error: "Không đọc được Inbox." };
    wsSend({ type: "sync_inbox_result", req_id: msg.req_id, ...r });
  } finally {
    try { await chrome.tabs.remove(tab.id); } catch (_) {}
  }
}

async function handleSendInboxReply(msg) {
  const aid = encodeURIComponent(msg.mbs_asset_id || "");
  const bid = msg.bm_id ? `&business_id=${encodeURIComponent(msg.bm_id)}` : "";
  const url = `https://business.facebook.com/latest/inbox/all?asset_id=${aid}${bid}`;
  const tab = await chrome.tabs.create({ url, active: true });
  try {
    await waitTabComplete(tab.id, 45000);
    await sleep(3500);
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (c) => { window.__MUSE_INBOX_CFG__ = c; },
      args: [{ mode: "reply", sender_name: msg.sender_name, message_text: msg.message_text, reply_text: msg.reply_text }],
    });
    const resArr = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_inbox.js"] });
    const r = (resArr && resArr[0] && resArr[0].result) || { ok: false, error: "Không gửi được trả lời." };
    wsSend({ type: "inbox_reply_result", req_id: msg.req_id, ...r });
  } finally {
    if (cfgCache.autoCloseTab) {
      await sleep(2500);
      try { await chrome.tabs.remove(tab.id); } catch (_) {}
    }
  }
}

async function handleSpyFbPage(msg) {
  const url = String(msg.target_url || "");
  const limit = Number(msg.limit || 20);
  const tab = await chrome.tabs.create({ url, active: false });
  try {
    await waitTabComplete(tab.id, 45000);
    await sleep(3500);
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: (lim) => { window.__MUSE_SPY_LIMIT__ = lim; }, args: [limit] });
    const resArr = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content_spy_fb.js"] });
    const r = (resArr && resArr[0] && resArr[0].result) || { ok: false, posts: [], error: "Không đọc được trang công khai." };
    wsSend({ type: "spy_fb_page_result", req_id: msg.req_id, ...r });
  } finally {
    try { await chrome.tabs.remove(tab.id); } catch (_) {}
  }
}

connectWs(false);
