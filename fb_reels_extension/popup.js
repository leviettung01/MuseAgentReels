const el = (id) => document.getElementById(id);

async function renderState() {
  const data = await chrome.storage.local.get(["serverUrl", "profileName", "autoCloseTab", "wsConnected", "activeTaskId", "logs"]);
  if (document.activeElement !== el("profileName")) el("profileName").value = data.profileName || "VIA_01";
  if (document.activeElement !== el("serverUrl")) el("serverUrl").value = data.serverUrl || "http://127.0.0.1:18630";
  el("autoCloseTab").checked = data.autoCloseTab !== false;

  const pill = el("status-pill");
  if (data.activeTaskId) {
    pill.textContent = "ĐANG ĐĂNG";
    pill.className = "pill busy";
  } else if (data.wsConnected) {
    pill.textContent = "ĐÃ KẾT NỐI";
    pill.className = "pill on";
  } else {
    pill.textContent = "MẤT KẾT NỐI";
    pill.className = "pill off";
  }

  const logs = data.logs || [];
  el("logBox").innerHTML = logs.length
    ? logs.slice(-20).reverse().map((l) => `<div class="${l.level || ""}">[${l.ts}] ${l.msg.replace(/</g, "&lt;")}</div>`).join("")
    : "Chưa có hoạt động nào.";
}

el("btnSave").addEventListener("click", async () => {
  await chrome.storage.local.set({
    profileName: el("profileName").value.trim() || "VIA_01",
    serverUrl: el("serverUrl").value.trim() || "http://127.0.0.1:18630",
    autoCloseTab: el("autoCloseTab").checked,
  });
  chrome.runtime.sendMessage({ type: "popup_reconnect" }, () => setTimeout(renderState, 500));
});

el("btnScan").addEventListener("click", async () => {
  el("btnScan").disabled = true;
  el("btnScan").textContent = "⏳ Đang quét sâu...";
  chrome.runtime.sendMessage({ type: "popup_scan_pages" }, (r) => {
    el("btnScan").disabled = false;
    el("btnScan").textContent = r && r.ok ? "✅ Xong — mở Studio để duyệt" : "🔍 Quét toàn bộ Page";
    setTimeout(() => { el("btnScan").textContent = "🔍 Quét toàn bộ Page"; }, 3500);
    renderState();
  });
});

el("btnScanCur").addEventListener("click", async () => {
  el("btnScanCur").disabled = true;
  el("btnScanCur").textContent = "⏳ Đang quét tab...";
  chrome.runtime.sendMessage({ type: "popup_scan_current_tab" }, (r) => {
    el("btnScanCur").disabled = false;
    el("btnScanCur").textContent = r && r.ok ? `✅ Xong (${r.count || 0} Page)` : "⚡ Quét tab FB/BM đang mở";
    setTimeout(() => { el("btnScanCur").textContent = "⚡ Quét tab FB/BM đang mở"; }, 2500);
    renderState();
  });
});

el("btnOpenStudio").addEventListener("click", () => {
  const base = (el("serverUrl").value.trim() || "http://127.0.0.1:18630").replace(/\/+$/, "");
  chrome.tabs.create({ url: `${base}/#reels` });
});

chrome.storage.onChanged.addListener(() => renderState());
renderState();
