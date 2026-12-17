const STATE = {
  apiKey: "",
  mcpToken: "",
  currentTab: "overview",
  tplSubTab: "video",
  ttapiSubTab: "kalodata",
  mcpCfgTab: "json",
  jobMode: "single",
  accounts: [],
  proxies: [],
  characters: [],
  products: [],
  videoTemplates: [],
  subtitles: [],
  jobs: [],
  mcpConfigs: null,
  activeTplDetail: null,
  activeTplFile: "",
  openJobId: null,
  logCount: 0,
  ttapiEndpoints: [],
  ttapiEpTags: [],
  ttapiActiveTag: "",
  lastKaloMarkdown: "",
  kaloPollTimer: null,
  videoOverview: null,
  overviewVideos: [],
  galleryVideos: [],
  videoPageOffset: 0,
  videoPageLimit: 36,
  videoSearchTimer: null,
  cinemaList: [],
  cinemaIdx: 0,
  tplFilterCat: "",
  tplSearchQ: "",
  showcaseTpl: null,
  showcaseTab: "overview",
  showcaseDocFile: "",
  showcaseDocEditing: false,
  showcaseDemoIdx: 0,
};

const TAB_TITLES = {
  overview: "Tổng Quan Hệ Thống",
  videos: "Tổng Quát Video Final (Thư Viện & Trình Phát 1080p)",
  accounts: "Quản Lý Tài Khoản Muse & Proxy",
  characters: "Kho Nhân Vật KOC (nv1–nv9)",
  products: "Sản Phẩm & Auto-Crawl Theo ID",
  research: "Research TikTok API (KaloData + ChoCode 145 Endpoints)",
  templates: "Kho Template Skill-Video-Veo & Video Demo",
  jobs: "Hàng Chờ Sản Xuất Video SLL",
  reels: "FB Automation Studio — Reels, Feed, Affiliate & VIA",
  agent: "API & Kết Nối AI Agent (MCP)",
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

function fileUrl(p) {
  if (!p) return "";
  return `/api/v1/file?path=${encodeURIComponent(p)}`;
}

function thumbUrl(p) {
  if (!p) return "";
  return `/api/v1/videos/thumb?path=${encodeURIComponent(p)}`;
}

function toast(msg, kind = "ok") {
  const wrap = document.getElementById("toast-wrap");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function copyText(txt) {
  try {
    await navigator.clipboard.writeText(txt);
    toast("Đã copy vào bộ nhớ tạm!");
  } catch {
    toast("Không thể tự copy — hãy bôi đen copy thủ công.", "err");
  }
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (STATE.apiKey) headers["Authorization"] = `Bearer ${STATE.apiKey}`;
  if (opts.body && !(opts.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const r = await fetch(path, { ...opts, headers });
  const text = await r.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
  if (!r.ok) {
    throw new Error(data.detail || data.error || `HTTP ${r.status}`);
  }
  return data;
}

// ---------------- Navigation ----------------
function switchTab(tab) {
  STATE.currentTab = tab;
  document.querySelectorAll("#sidebar-nav .nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  document.getElementById("topbar-title").textContent = TAB_TITLES[tab] || tab;
  if (tab === "overview") loadVideoOverview(0, true);
  if (tab === "videos") loadVideoOverview(STATE.videoPageOffset, false);
  if (tab === "research") {
    loadTikTokApiStatus(false);
    switchTikTokSubTab(STATE.ttapiSubTab);
  }
  if (tab === "templates") loadTemplateSubTab(STATE.tplSubTab);
  if (tab === "reels" && typeof initReelsTab === "function") initReelsTab();
  if (tab === "agent") { loadAgentSettings(); loadMuseTunnel(); loadFbPages(); loadMcpAudit(); loadTelegramTasks(); if (typeof loadAgentBridge === "function") loadAgentBridge(false); }
}

document.querySelectorAll("#sidebar-nav .nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.querySelectorAll("#ttapi-subtabs .subtab").forEach((btn) => {
  btn.addEventListener("click", () => switchTikTokSubTab(btn.dataset.sub));
});

document.querySelectorAll("#tpl-subtabs .subtab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#tpl-subtabs .subtab").forEach((b) => b.classList.toggle("active", b === btn));
    STATE.tplSubTab = btn.dataset.sub;
    loadTemplateSubTab(btn.dataset.sub);
  });
});

document.querySelectorAll("#mcp-cfg-tabs .subtab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#mcp-cfg-tabs .subtab").forEach((b) => b.classList.toggle("active", b === btn));
    STATE.mcpCfgTab = btn.dataset.cfg;
    renderMcpCfgCode();
  });
});

// ---------------- Bootstrap & Refresh ----------------
async function bootstrap() {
  try {
    const b = await fetch("/api/v1/ui-bootstrap").then((r) => r.json());
    STATE.apiKey = b.api_key || "";
    STATE.mcpToken = b.mcp_token || "";
  } catch (e) {
    console.error("Bootstrap lỗi:", e);
  }
  connectLogWS();
  await refreshAll();
  setInterval(() => {
    loadHealth();
    loadJobs(true);
  }, 5000);
}

async function refreshAll() {
  await Promise.allSettled([
    loadHealth(),
    loadAccounts(),
    loadProxies(),
    loadCharacters(),
    loadProducts(),
    loadCoreTemplates(),
    loadJobs(),
    loadVideoOverview(0, true),
  ]);
  if (STATE.currentTab === "templates") loadTemplateSubTab(STATE.tplSubTab);
  if (STATE.currentTab === "agent") { loadAgentSettings(); loadMuseTunnel(); loadFbPages(); loadMcpAudit(); loadTelegramTasks(); }
}

async function loadHealth() {
  try {
    const h = await api("/api/v1/health");
    const fvEl = document.getElementById("kpi-final-videos");
    if (fvEl) fvEl.textContent = `${h.final_videos_count ?? 0} video`;
    const fvMeta = document.getElementById("kpi-final-videos-meta");
    if (fvMeta) fvMeta.textContent = `${h.final_videos_size_gb ?? 0} GB · Thuần .mp4 (không SRT)`;
    const ovBtn = document.getElementById("ov-total-vid-btn");
    if (ovBtn) ovBtn.textContent = h.final_videos_count ?? 0;

    document.getElementById("kpi-accs").textContent = `${h.accounts_live} / ${h.accounts_total}`;
    document.getElementById("kpi-accs-meta").textContent = `Proxy: ${h.proxies_total} · Backend: ${h.resolved_backend}`;
    document.getElementById("kpi-jobs").textContent = `${h.active_jobs} job · ${h.active_muse_slots} luồng`;
    document.getElementById("kpi-jobs-meta").textContent = `Tổng: ${h.jobs_total} · Hoàn tất: ${h.jobs_completed}`;
    document.getElementById("kpi-assets").textContent = `${h.characters_count} KOC · ${h.products_count} SP`;
    if (document.getElementById("kpi-gpu")) document.getElementById("kpi-gpu").textContent = h.gpu_encoder || "libx264";
    document.getElementById("kpi-disk").textContent = `Ổ trống: ${h.disk_free_gb} GB · ${h.gpu_encoder || "libx264"} · MCP ${h.mcp_enabled ? "BẬT" : "TẮT"}`;

    document.getElementById("sb-backend").textContent = `Backend: ${h.resolved_backend}`;
    document.getElementById("sb-gpu").textContent = `Encoder: ${h.gpu_encoder}`;
    document.getElementById("dot-gpu").className = `dot ${h.gpu_encoder && h.gpu_encoder !== "libx264" ? "live" : "warn"}`;

    if (document.getElementById("badge-videos")) document.getElementById("badge-videos").textContent = h.final_videos_count ?? 0;
    document.getElementById("badge-accounts").textContent = h.accounts_total;
    document.getElementById("badge-chars").textContent = h.characters_count;
    document.getElementById("badge-prods").textContent = h.products_count;
    document.getElementById("badge-tpls").textContent = h.templates.video_templates;
    document.getElementById("badge-jobs").textContent = h.jobs_total;
    if (document.getElementById("tpl-video-tab-lbl")) {
      document.getElementById("tpl-video-tab-lbl").textContent = `🎬 Video Templates (${h.templates.video_templates})`;
    }
    if (h.tiktok_api && document.getElementById("badge-ttapi")) {
      const ready = (h.tiktok_api.kalodata_configured ? 1 : 0) + (h.tiktok_api.chocode_configured ? 1 : 0);
      document.getElementById("badge-ttapi").textContent = ready > 0 ? `${ready}/2` : String(h.tiktok_api.chocode_endpoints || 145);
    }
  } catch (e) {
    document.getElementById("dot-server").className = "dot err";
  }
}

// ---------------- Accounts & Proxies ----------------
async function loadAccounts() {
  const res = await api("/api/v1/accounts");
  STATE.accounts = res.accounts || [];
  const tbody = document.getElementById("accounts-tbody");
  if (!STATE.accounts.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">Chưa có tài khoản Muse. Nhấn <b>"Đồng bộ từ muse_studio / muse2api"</b> hoặc <b>"+ Nạp Cookie"</b>.</td></tr>`;
    return;
  }
  tbody.innerHTML = STATE.accounts.map((a) => {
    let pill = `<span class="pill">Chưa kiểm</span>`;
    if (!a.enabled) pill = `<span class="pill">Đang tắt</span>`;
    else if (a.resting) pill = `<span class="pill amber">Đang nghỉ</span>`;
    else if (a.ok === true) pill = `<span class="pill green">Sống · Sẵn sàng</span>`;
    else if (a.ok === false) pill = `<span class="pill red">Hết phiên (401)</span>`;
    const hrs = a.remaining_sec ? `${Math.round(a.remaining_sec / 3600)}h` : "—";
    return `<tr>
      <td><b>${esc(a.label)}</b><div class="card-sub mono">${esc(a.email || a.id)}</div></td>
      <td>${pill}</td>
      <td class="mono">${a.cookie_count} ck · ${hrs}</td>
      <td class="mono" style="font-size:11.5px">${esc(a.proxy ? a.proxy.split("@").pop().slice(0, 22) : "Direct")}</td>
      <td class="mono">${a.img_threads} ảnh / ${a.vid_threads} vid</td>
      <td style="max-width:200px;font-size:12px;color:var(--muted)">${esc(a.note || "")}</td>
      <td>
        <div class="flex-row">
          <button class="btn btn-sm" onclick="keepaliveOne('${a.id}')">⚡ Test</button>
          <button class="btn btn-cyan btn-sm" onclick="openManualChrome('${a.id}')">Chrome</button>
          <button class="btn btn-amber btn-sm" onclick="syncManualChrome('${a.id}')">Sync</button>
          <button class="btn btn-danger btn-sm" onclick="deleteAccount('${a.id}')">✕</button>
        </div>
      </td>
    </tr>`;
  }).join("");
}

async function importLegacyAccounts() {
  try {
    const r = await api("/api/v1/accounts/import-legacy", { method: "POST" });
    toast(`Đã đồng bộ +${r.accounts_synced} tài khoản Muse và +${r.proxies_synced} proxy!`);
    await refreshAll();
  } catch (e) { toast(e.message, "err"); }
}

async function triggerKeepaliveAll() {
  toast("Đang giữ phiên (keepalive) tất cả tài khoản Muse...");
  try {
    const r = await api("/api/v1/accounts/keepalive?force=true", { method: "POST" });
    const okN = (r.refreshed || []).filter((x) => x.ok).length;
    toast(`Keepalive xong: ${okN}/${r.refreshed_count} tài khoản hoạt động!`);
    await loadAccounts();
    await loadHealth();
  } catch (e) { toast(e.message, "err"); }
}

async function keepaliveOne(id) {
  try {
    const r = await api(`/api/v1/accounts/${id}/keepalive`, { method: "POST" });
    toast(r.ok ? `Acc ${r.label} sống (VM: ${r.vm_state})` : `Lỗi: ${r.error}`, r.ok ? "ok" : "err");
    await loadAccounts();
  } catch (e) { toast(e.message, "err"); }
}

async function openManualChrome(id) {
  try {
    const r = await api(`/api/v1/accounts/${id}/manual-chrome/open`, { method: "POST" });
    toast(r.message || "Đã mở Chrome!");
  } catch (e) { toast(e.message, "err"); }
}

async function syncManualChrome(id) {
  try {
    const r = await api(`/api/v1/accounts/${id}/manual-chrome/sync`, { method: "POST" });
    toast(`Đã bắt được ${r.cookie_count} cookies từ Chrome!`);
    await loadAccounts();
  } catch (e) { toast(e.message, "err"); }
}

async function deleteAccount(id) {
  if (!confirm("Xóa tài khoản này khỏi hệ thống?")) return;
  await api(`/api/v1/accounts/${id}`, { method: "DELETE" });
  toast("Đã xóa tài khoản.");
  await loadAccounts();
  await loadHealth();
}

function openAddAccountModal() { openModal("modal-add-account"); }
function setAccModalTab(t) {
  document.getElementById("acc-tab-cookie").classList.toggle("active", t === "cookie");
  document.getElementById("acc-tab-auto").classList.toggle("active", t === "auto");
  document.getElementById("acc-panel-cookie").style.display = t === "cookie" ? "block" : "none";
  document.getElementById("acc-panel-auto").style.display = t === "auto" ? "block" : "none";
}

async function submitAddCookieAccount() {
  try {
    const raw = document.getElementById("ma-cookie").value.trim();
    const body = { label: document.getElementById("ma-label").value.trim(), proxy: document.getElementById("ma-proxy").value.trim() };
    if (raw.startsWith("{") || raw.startsWith("[")) body.cookies = raw;
    else body.cookie_header = raw;
    await api("/api/v1/accounts", { method: "POST", body: JSON.stringify(body) });
    closeModal("modal-add-account");
    toast("Đã thêm tài khoản Muse!");
    await loadAccounts();
    await loadHealth();
  } catch (e) { toast(e.message, "err"); }
}

async function submitBulkAutoLogin() {
  try {
    toast("Đang chạy Auto-Login SLL...");
    const r = await api("/api/v1/accounts/auto-login", {
      method: "POST",
      body: JSON.stringify({
        accounts_text: document.getElementById("ma-bulk-lines").value,
        enforce_us_ca: document.getElementById("ma-usca").checked,
        headless: false,
      }),
    });
    const okN = (r.results || []).filter((x) => x.ok).length;
    toast(`Hoàn tất Auto-Login: ${okN}/${r.count} thành công.`);
    closeModal("modal-add-account");
    await loadAccounts();
  } catch (e) { toast(e.message, "err"); }
}

async function loadProxies() {
  const res = await api("/api/v1/proxies");
  STATE.proxies = res.proxies || [];
  const tbody = document.getElementById("proxies-tbody");
  if (!STATE.proxies.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">Chưa có proxy nào.</td></tr>`;
    return;
  }
  tbody.innerHTML = STATE.proxies.map((p) => {
    const pill = p.status === "live" ? `<span class="pill green">Live</span>` : (p.status === "dead" ? `<span class="pill red">Dead</span>` : `<span class="pill">Chưa check</span>`);
    return `<tr>
      <td class="mono">${esc(p.host)}:${p.port}</td>
      <td class="mono">${esc(p.protocol)}${p.has_auth ? " · auth" : ""}</td>
      <td>${pill}</td>
      <td>${esc(p.country_code || p.country || "—")}</td>
      <td class="mono">${p.latency_ms ? p.latency_ms + " ms" : "—"}</td>
      <td><button class="btn btn-danger btn-sm" onclick="deleteProxy('${esc(p.id)}')">✕</button></td>
    </tr>`;
  }).join("");
}

async function importProxies() {
  const txt = document.getElementById("proxies-input").value.trim();
  if (!txt) return;
  const r = await api("/api/v1/proxies/import", { method: "POST", body: JSON.stringify({ proxies_text: txt }) });
  document.getElementById("proxies-input").value = "";
  toast(`Đã nạp ${r.count} proxy!`);
  await loadProxies();
}

async function checkAllProxies() {
  toast("Đang kiểm tra toàn bộ proxy...");
  const r = await api("/api/v1/proxies/check-all", { method: "POST" });
  toast(`Đã check xong ${r.checked} proxy!`);
  await loadProxies();
}

async function autoAssignProxies() {
  try {
    const r = await api("/api/v1/proxies/auto-assign", { method: "POST" });
    toast(`Đã gán proxy 1-1 cho ${r.assigned} tài khoản!`);
    await loadAccounts();
  } catch (e) { toast(e.message, "err"); }
}

async function deleteProxy(id) {
  await api(`/api/v1/proxies/${encodeURIComponent(id)}`, { method: "DELETE" });
  await loadProxies();
}

// ---------------- Characters (nv1..nv9) ----------------
async function loadCharacters() {
  const res = await api("/api/v1/characters");
  STATE.characters = res.characters || [];
  const grid = document.getElementById("characters-grid");
  grid.innerHTML = STATE.characters.map((c) => {
    const img = c.ref_images && c.ref_images[0] ? fileUrl(c.ref_images[0]) : "";
    return `<div class="char-card">
      <div class="char-img-wrap">
        ${img ? `<img src="${img}" alt="${esc(c.name)}" loading="lazy" />` : `<div class="empty-state">Chưa có ảnh</div>`}
        <span class="char-id-pill">${esc(c.id)}</span>
      </div>
      <div class="char-body">
        <div class="char-name">${esc(c.name)}</div>
        <div class="char-meta">${esc([c.gender, c.region, c.tone].filter(Boolean).join(" · "))}</div>
        <div class="flex-row">
          <span class="pill cyan mono">${esc(c.subtitle_preset || "SUB-001")}</span>
          <span class="pill">${esc(c.source || "repo")}</span>
        </div>
        <div class="char-actions">
          <button class="btn btn-sm" onclick="copyText('${esc(c.id)}')">Copy ID</button>
          <button class="btn btn-primary btn-sm" style="flex:1" onclick="openCreateJobModal({character_id:'${esc(c.id)}'})">🎬 Dùng Tạo Video</button>
        </div>
      </div>
    </div>`;
  }).join("");
}

function openAddCharModal() { openModal("modal-add-char"); }
async function submitAddChar() {
  try {
    let refPath = "";
    const fInp = document.getElementById("mc-file");
    if (fInp.files && fInp.files[0]) {
      const fd = new FormData();
      fd.append("file", fInp.files[0]);
      fd.append("character_id", document.getElementById("mc-id").value.trim());
      const up = await api("/api/v1/characters/upload-ref", { method: "POST", body: fd });
      refPath = up.path;
    }
    const payload = {
      id: document.getElementById("mc-id").value.trim() || undefined,
      name: document.getElementById("mc-name").value.trim(),
      region: document.getElementById("mc-region").value.trim(),
      tone: document.getElementById("mc-tone").value.trim(),
      appearance_en: document.getElementById("mc-app").value.trim(),
      voice_prompt_en: document.getElementById("mc-voice").value.trim(),
      ref_images: refPath ? [refPath] : [],
    };
    await api("/api/v1/characters", { method: "POST", body: JSON.stringify(payload) });
    closeModal("modal-add-char");
    toast("Đã lưu nhân vật KOC!");
    await loadCharacters();
    await loadHealth();
  } catch (e) { toast(e.message, "err"); }
}

// ---------------- Products & Crawl by ID ----------------
async function loadProducts() {
  const res = await api("/api/v1/products");
  STATE.products = res.products || [];
  const dl = document.getElementById("dl-products");
  dl.innerHTML = STATE.products.map((p) => `<option value="${esc(p.product_id)}">${esc(p.title.slice(0, 60))}</option>`).join("");

  const grid = document.getElementById("products-grid");
  if (!STATE.products.length) {
    grid.innerHTML = `<div class="card empty-state" style="grid-column:1/-1">Chưa có sản phẩm nào. Hãy nhập <b>Product ID TikTok Shop</b> ở trên để tự động crawl ảnh & mô tả!</div>`;
    return;
  }
  grid.innerHTML = STATE.products.map((p) => {
    const thumbs = (p.images || []).slice(0, 6).map((im) => `<img src="${fileUrl(im)}" loading="lazy" />`).join("");
    return `<div class="prod-card">
      <div class="flex-row" style="justify-content:space-between">
        <span class="pill green mono">${esc(p.product_id)}</span>
        <span class="pill">${esc(p.source || "crawl")} · ${(p.images || []).length} ảnh</span>
      </div>
      <div class="prod-thumbs">${thumbs || '<span class="card-sub">Chưa có ảnh</span>'}</div>
      <div class="prod-title">${esc(p.title || "(Không tiêu đề)")}</div>
      <div class="card-sub">${esc([p.price, p.sold_count ? "Đã bán: " + p.sold_count : "", p.shop_name].filter(Boolean).join(" · "))}</div>
      <div class="flex-row" style="margin-top:auto">
        <button class="btn btn-primary btn-sm" style="flex:1" onclick="openCreateJobModal({product_id:'${esc(p.product_id)}'})">🎬 Tạo Video</button>
        <button class="btn btn-cyan btn-sm" onclick="jumpToChoCodeProduct('${esc(p.product_id)}')">🔎 Soi</button>
        <button class="btn btn-sm" onclick="copyText('${esc(p.product_id)}')">Copy ID</button>
        <button class="btn btn-danger btn-sm" onclick="deleteProduct('${esc(p.product_id)}')">✕</button>
      </div>
    </div>`;
  }).join("");
}

async function runCrawlProducts() {
  const txt = document.getElementById("crawl-input").value.trim();
  if (!txt) { toast("Hãy nhập ít nhất 1 Product ID hoặc link TikTok Shop.", "err"); return; }
  const btn = document.getElementById("btn-crawl");
  btn.disabled = true; btn.textContent = "⏳ Đang crawl...";
  try {
    const r = await api("/api/v1/products/crawl-batch", {
      method: "POST",
      body: JSON.stringify({
        product_inputs_text: txt,
        method: document.getElementById("crawl-method").value,
        force_refresh: document.getElementById("crawl-force").checked,
      }),
    });
    const okN = (r.results || []).filter((x) => x.ok).length;
    const errs = (r.results || []).filter((x) => !x.ok).map((x) => x.error || (x.product && x.product.message) || "Lỗi");
    toast(`Crawl xong: ${okN}/${r.count} sản phẩm thành công.` + (errs.length ? " " + errs[0] : ""), okN > 0 ? "ok" : "err");
    await loadProducts();
    await loadHealth();
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "🔍 Crawl Sản Phẩm Ngay";
  }
}

async function openTiktokChrome() {
  try {
    const raw = (document.getElementById("crawl-input").value || "").trim().split(/\r?\n/)[0] || "";
    const m = raw.match(/\b(\d{15,22})\b/);
    const r = await api("/api/v1/products/open-tiktok-chrome", {
      method: "POST",
      body: JSON.stringify({ product_id: m ? m[1] : "" }),
    });
    toast(`Đã mở Chrome TikTok (CDP :${r.cdp_port}). Đăng nhập/xác minh xong bấm Crawl Ngay!`);
  } catch (e) { toast(e.message, "err"); }
}

function openManualProdModal() { openModal("modal-manual-prod"); }
async function submitManualProd() {
  try {
    const fd = new FormData();
    fd.append("product_id", document.getElementById("mp-id").value.trim());
    fd.append("title", document.getElementById("mp-title").value.trim());
    fd.append("price", document.getElementById("mp-price").value.trim());
    fd.append("description", document.getElementById("mp-desc").value.trim());
    const fl = document.getElementById("mp-files").files;
    for (let i = 0; i < fl.length; i++) fd.append("files", fl[i]);
    await api("/api/v1/products/manual", { method: "POST", body: fd });
    closeModal("modal-manual-prod");
    toast("Đã thêm sản phẩm thủ công!");
    await loadProducts();
  } catch (e) { toast(e.message, "err"); }
}

async function deleteProduct(pid) {
  if (!confirm(`Xóa sản phẩm ${pid}?`)) return;
  await api(`/api/v1/products/${encodeURIComponent(pid)}`, { method: "DELETE" });
  await loadProducts();
}

// ---------------- Templates Hub ----------------
async function loadCoreTemplates() {
  const [vRes, sRes] = await Promise.all([
    api("/api/v1/templates/video"),
    api("/api/v1/templates/subtitles"),
  ]);
  STATE.videoTemplates = vRes.templates || [];
  STATE.subtitles = sRes.templates || [];
}

async function loadTemplateSubTab(sub) {
  const box = document.getElementById("tpl-content");
  if (sub === "video") {
    if (!STATE.videoTemplates.length) {
      try { await loadCoreTemplates(); } catch {}
    }
    const cats = [...new Set(STATE.videoTemplates.map((t) => t.category || "Tổng hợp"))];
    const chipHtml = [
      `<button class="chip-btn ${!STATE.tplFilterCat ? "active" : ""}" onclick="setTplCatFilter('')">Tất cả (${STATE.videoTemplates.length})</button>`,
      ...cats.map((c) => {
        const cnt = STATE.videoTemplates.filter((t) => (t.category || "Tổng hợp") === c).length;
        return `<button class="chip-btn ${STATE.tplFilterCat === c ? "active" : ""}" onclick="setTplCatFilter('${esc(c).replace(/'/g, "\\'")}')">${esc(c)} (${cnt})</button>`;
      }),
    ].join("");
    box.innerHTML = `
      <div class="card" style="margin-bottom:14px">
        <div class="flex-row" style="justify-content:space-between;margin-bottom:10px">
          <div>
            <h3 class="card-title">🎬 Kho Video Templates Chuyên Sâu &amp; Video Demo Thực Tế</h3>
            <div class="card-sub">Bấm vào ảnh Demo hoặc "Xem Chi Tiết &amp; Demo" để xem video mẫu, cấu trúc từng phân cảnh, bối cảnh, quy tắc kịch bản &amp; gắn demo tùy chỉnh</div>
          </div>
          <input class="input" id="tpl-search-input" style="max-width:290px" value="${esc(STATE.tplSearchQ || "")}" placeholder="🔍 Tìm mã #023, tên mẫu, tag..." oninput="onTplSearchInput(this.value)" />
        </div>
        <div class="chip-row" id="tpl-cat-chips" style="margin-bottom:0">${chipHtml}</div>
      </div>
      <div class="tpl-pro-grid" id="tpl-pro-grid"></div>`;
    renderVideoTemplatesGrid();
  } else if (sub === "subtitles") {
    box.innerHTML = `<div class="tpl-grid">${STATE.subtitles.map((s) => {
      const st = s.settings || s;
      const pcol = st.primary_color || "#FFFFFF";
      const scol = st.secondary_color || "#FFE066";
      const ocol = st.outline_color || "#000000";
      const isBox = Number(st.border_style) === 3;
      const boxBg = st.box_bg_color || "#000000";
      const innerStyle = isBox
        ? `background:${boxBg};padding:4px 10px;border-radius:6px;display:inline-block;`
        : `text-shadow:0 0 3px ${ocol}, 1px 1px 0 ${ocol}, -1px -1px 0 ${ocol};`;
      return `<div class="card">
        <div class="flex-row" style="justify-content:space-between">
          <span class="pill green mono">${esc(s.code || s.id)}</span>
          <span class="pill">${esc(st.animation_style || "karaoke")}</span>
        </div>
        <div style="font-weight:600;margin-top:6px">${esc(s.name || s.id)}</div>
        <div class="sub-preview" style="color:${pcol}">
          <span style="${innerStyle}">SÀN ĐANG <span style="color:${scol}">TRỢ GIÁ</span> CỰC HỜI</span>
        </div>
        <div class="card-sub">${esc(st.font_family || st.font_name || "Arial")} · ${st.font_size || 48}px · ${esc(s.description || "")}</div>
      </div>`;
    }).join("")}</div>`;
  } else if (sub === "role_skills") {
    const r = await api("/api/v1/templates/role-skills");
    box.innerHTML = `<div class="tpl-grid">${(r.role_skills || []).map((f) => `
      <div class="card">
        <div class="card-title mono">${esc(f.filename)}</div>
        <div class="card-sub" style="margin:6px 0 12px">${(f.size / 1024).toFixed(1)} KB</div>
        <button class="btn btn-sm" onclick="viewRoleSkill('${esc(f.filename)}')">📖 Đọc Nội Dung</button>
      </div>`).join("")}</div>`;
  } else if (sub === "char_sheets") {
    const r = await api("/api/v1/templates/character-sheets");
    box.innerHTML = `<div class="tpl-grid">${(r.templates || []).map((c) => `
      <div class="card">
        <span class="pill cyan mono">${esc(c.id || c.code || "")}</span>
        <h3 class="card-title" style="margin:8px 0 4px">${esc(c.name || c.title || "")}</h3>
        <div class="card-sub">${esc((c.description || c.prompt || "").slice(0, 140))}</div>
      </div>`).join("")}</div>`;
  } else if (sub === "thumbnails") {
    const r = await api("/api/v1/templates/thumbnails");
    box.innerHTML = `<div class="card-sub" style="margin-bottom:12px">Tổng ${r.total} mẫu Thumbnail + ${(r.ai_styles || []).length} phong cách AI</div>
      <div class="tpl-grid">${(r.templates || []).map((t) => `
      <div class="card">
        <div class="flex-row" style="justify-content:space-between">
          <span class="pill amber mono">${esc(t.id || "")}</span>
          <span class="pill">${esc(t.category || "")}</span>
        </div>
        <h3 class="card-title" style="margin:8px 0 4px">${esc(t.name || t.title || "")}</h3>
        <div class="card-sub">${esc((t.description || t.layout || "").slice(0, 140))}</div>
      </div>`).join("")}</div>`;
  } else if (sub === "fashion") {
    box.innerHTML = `<div class="flex-row" style="margin-bottom:12px">
      <input class="input" id="fashion-q" style="max-width:340px" placeholder="Tìm OOTD theo từ khóa (áo dài, công sở, streetwear...)" oninput="searchFashion()" />
      <span class="card-sub" id="fashion-count"></span>
    </div><div class="tpl-grid" id="fashion-grid"></div>`;
    searchFashion();
  } else if (sub === "workflows") {
    const r = await api("/api/v1/templates/workflows");
    box.innerHTML = `<div class="tpl-grid">${(r.workflows || []).map((w) => `
      <div class="card">
        <span class="pill green mono">${esc(w.id)}</span>
        <h3 class="card-title" style="margin:8px 0 4px">${esc(w.name)}</h3>
        <div class="card-sub">${w.node_count} nodes · ${esc(w.filename)}</div>
      </div>`).join("")}</div>`;
  }
}

async function searchFashion() {
  const q = (document.getElementById("fashion-q") || {}).value || "";
  const r = await api(`/api/v1/templates/fashion?search=${encodeURIComponent(q)}&limit=36`);
  document.getElementById("fashion-count").textContent = `Hiển thị ${(r.items || []).length} / ${r.total} mẫu OOTD`;
  document.getElementById("fashion-grid").innerHTML = (r.items || []).map((x) => `
    <div class="card">
      <span class="pill cyan mono">${esc(x.id || "")}</span>
      <div style="font-weight:600;margin:6px 0 4px">${esc(x.name || x.title || "")}</div>
      <div class="card-sub">${esc((x.category || "") + " · " + (x.description || x.prompt || "").slice(0, 110))}</div>
    </div>`).join("");
}

async function viewRoleSkill(fn) {
  const r = await api(`/api/v1/templates/role-skills/${encodeURIComponent(fn)}`);
  STATE.activeTplDetail = null;
  document.getElementById("td-title").textContent = fn;
  document.getElementById("td-sub").textContent = "Role Skill Markdown (chỉ xem)";
  document.getElementById("td-file-tabs").innerHTML = "";
  document.getElementById("td-content").value = r.content || "";
  openModal("modal-tpl-doc");
}

async function openTemplateDocModal(tid) {
  const d = await api(`/api/v1/templates/video/${encodeURIComponent(tid)}`);
  STATE.activeTplDetail = d;
  document.getElementById("td-title").textContent = `#${d.code} — ${d.name}`;
  document.getElementById("td-sub").textContent = `Thư mục: templates/${d.folder}`;
  const files = [...Object.keys(d.docs_content || {}), "template_config.json"];
  const tabs = document.getElementById("td-file-tabs");
  tabs.innerHTML = files.map((f, i) => `<button class="subtab ${i === 0 ? "active" : ""}" onclick="selectTplDocFile('${esc(f)}', this)">${esc(f)}</button>`).join("");
  selectTplDocFile(files[0]);
  openModal("modal-tpl-doc");
}

function selectTplDocFile(fn, btn) {
  STATE.activeTplFile = fn;
  if (btn) document.querySelectorAll("#td-file-tabs .subtab").forEach((b) => b.classList.toggle("active", b === btn));
  const d = STATE.activeTplDetail;
  if (!d) return;
  document.getElementById("td-content").value = fn === "template_config.json"
    ? JSON.stringify(d.config || {}, null, 2)
    : (d.docs_content[fn] || "");
}

async function saveTemplateDoc() {
  if (!STATE.activeTplDetail || !STATE.activeTplFile) { closeModal("modal-tpl-doc"); return; }
  try {
    await api(`/api/v1/templates/video/${encodeURIComponent(STATE.activeTplDetail.id)}/doc`, {
      method: "PUT",
      body: JSON.stringify({ filename: STATE.activeTplFile, content: document.getElementById("td-content").value }),
    });
    toast(`Đã lưu ${STATE.activeTplFile}!`);
    closeModal("modal-tpl-doc");
  } catch (e) { toast(e.message, "err"); }
}

// ---------------- Jobs & Create Job Modal ----------------
async function loadJobs(silent = false) {
  const f = (document.getElementById("jobs-filter") || {}).value || "";
  const res = await api(`/api/v1/jobs${f ? "?status=" + encodeURIComponent(f) : ""}`);
  STATE.jobs = res.jobs || [];
  renderJobsTable();
  renderOverviewRecentJobs();
  if (STATE.openJobId && !silent) openJobDrawer(STATE.openJobId);
}

function statusPill(st) {
  if (st === "completed") return `<span class="pill green">Hoàn tất</span>`;
  if (st === "running") return `<span class="pill cyan">Đang chạy</span>`;
  if (st === "queued") return `<span class="pill amber">Đang chờ</span>`;
  if (st === "failed") return `<span class="pill red">Lỗi</span>`;
  return `<span class="pill">${esc(st)}</span>`;
}

function renderJobsTable() {
  const tb = document.getElementById("jobs-tbody");
  if (!STATE.jobs.length) {
    tb.innerHTML = `<tr><td colspan="6" class="empty-state">Chưa có job nào. Nhấn <b>"+ Tạo Video / Lô SLL"</b> để bắt đầu!</td></tr>`;
    return;
  }
  tb.innerHTML = STATE.jobs.map((j) => `
    <tr style="cursor:pointer" onclick="openJobDrawer('${j.id}')">
      <td><b>${esc(j.job_name)}</b><div class="card-sub mono">${esc(j.id)}${j.batch_id ? " · " + esc(j.batch_id) : ""}</div></td>
      <td class="mono">${esc(j.template_id)}</td>
      <td class="mono" style="font-size:12px">${esc(j.product_id || "—")} / ${esc(j.character_id || "POV")}</td>
      <td>${statusPill(j.status)}<div class="card-sub">${esc((j.stage_msg || "").slice(0, 42))}</div></td>
      <td style="min-width:120px">
        <div class="prog-bar"><div class="prog-fill" style="width:${Math.min(100, j.progress || 0)}%"></div></div>
        <div class="card-sub mono">${Math.round(j.progress || 0)}%</div>
      </td>
      <td onclick="event.stopPropagation()">
        <div class="flex-row">
          <button class="btn btn-cyan btn-sm" onclick="openJobDrawer('${j.id}')">Chi tiết</button>
          ${j.status === "running" || j.status === "queued" ? `<button class="btn btn-amber btn-sm" onclick="stopJob('${j.id}')">Dừng</button>` : ""}
          <button class="btn btn-danger btn-sm" onclick="deleteJob('${j.id}')">✕</button>
        </div>
      </td>
    </tr>`).join("");
}

function renderOverviewRecentJobs() {
  const el = document.getElementById("overview-recent-jobs");
  if (!STATE.jobs.length) { el.innerHTML = `<div class="empty-state">Chưa có video nào được tạo.</div>`; return; }
  el.className = "";
  el.innerHTML = STATE.jobs.slice(0, 5).map((j) => `
    <div style="display:flex;align-items:center;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border);cursor:pointer" onclick="openJobDrawer('${j.id}')">
      <div><b>${esc(j.job_name.slice(0, 46))}</b><div class="card-sub">${esc(j.stage_msg || "")}</div></div>
      <div>${statusPill(j.status)}</div>
    </div>`).join("");
}

function openCreateJobModal(prefill = {}) {
  const tplSel = document.getElementById("cj-template");
  tplSel.innerHTML = STATE.videoTemplates.map((t) => `<option value="${esc(t.id)}">#${esc(t.code)} — ${esc(t.name)} (${t.scenes_per_video}×${t.scene_duration_sec}s)</option>`).join("");
  if (prefill.template_id) tplSel.value = prefill.template_id;

  const chSel = document.getElementById("cj-char");
  chSel.innerHTML = `<option value="">— Không dùng nhân vật (POV / Sản phẩm) —</option>` +
    STATE.characters.map((c) => `<option value="${esc(c.id)}">${esc(c.id)} — ${esc(c.name)} (${esc(c.region || c.tone)})</option>`).join("");
  chSel.value = prefill.character_id !== undefined ? prefill.character_id : (STATE.characters[0] ? "nv4" : "");

  const subSel = document.getElementById("cj-sub");
  subSel.innerHTML = STATE.subtitles.map((s) => `<option value="${esc(s.code || s.id)}">${esc(s.code || s.id)} — ${esc(s.name)}</option>`).join("");

  if (prefill.product_id) document.getElementById("cj-product").value = prefill.product_id;
  document.getElementById("cj-scenes-json").value = "";
  setJobMode("single");
  onJobTemplateChange();
  openModal("modal-create-job");
}

function setJobMode(mode) {
  STATE.jobMode = mode;
  document.querySelectorAll("#job-mode-tabs .subtab").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  document.getElementById("cj-single-box").style.display = mode === "single" ? "block" : "none";
  document.getElementById("cj-batch-box").style.display = mode === "batch" ? "block" : "none";
  document.getElementById("cj-script-section").style.display = mode === "single" ? "block" : "none";
}

function onJobTemplateChange() {
  const tid = document.getElementById("cj-template").value;
  const t = STATE.videoTemplates.find((x) => x.id === tid);
  if (!t) return;
  document.getElementById("cj-nscenes").value = t.scenes_per_video || 3;
  document.getElementById("cj-dur").value = t.scene_duration_sec || 10;
  document.getElementById("cj-continuity").value = t.continuity_mode || "anchor_locked";
  document.getElementById("cj-overlay").value = t.overlay_layout || "top_left";
  if (t.default_subtitle_id) document.getElementById("cj-sub").value = t.default_subtitle_id;
  document.getElementById("cj-comment-en").checked = !!t.enable_comment_card;
  document.getElementById("cj-disc-en").checked = !!t.enable_health_disclaimer;
  if (!t.needs_character) document.getElementById("cj-char").value = "";
}

async function previewAutoScript() {
  try {
    const r = await api("/api/v1/scripts/generate", {
      method: "POST",
      body: JSON.stringify({
        template_id: document.getElementById("cj-template").value,
        product_id: document.getElementById("cj-product").value.trim(),
        character_id: document.getElementById("cj-char").value,
        num_scenes: parseInt(document.getElementById("cj-nscenes").value, 10) || 3,
        scene_duration_sec: parseInt(document.getElementById("cj-dur").value, 10) || 10,
      }),
    });
    document.getElementById("cj-scenes-json").value = JSON.stringify(r.plan.scenes, null, 2);
    toast("Đã sinh kịch bản mẫu 10s! Bạn có thể chỉnh sửa trực tiếp trước khi chạy.");
  } catch (e) { toast(e.message, "err"); }
}

async function submitCreateJob() {
  const basePost = {
    subtitle: { enabled: true, template_id: document.getElementById("cj-sub").value },
    product_slide_overlay: { enabled: document.getElementById("cj-overlay").value !== "none", layout: document.getElementById("cj-overlay").value },
    comment_card: { enabled: document.getElementById("cj-comment-en").checked },
    health_disclaimer: { enabled: document.getElementById("cj-disc-en").checked, text: "Thực phẩm này không phải là thuốc\\Nvà không có tác dụng thay thế thuốc chữa bệnh" },
  };
  const common = {
    template_id: document.getElementById("cj-template").value,
    character_id: document.getElementById("cj-char").value,
    num_scenes: parseInt(document.getElementById("cj-nscenes").value, 10) || 3,
    scene_duration_sec: parseInt(document.getElementById("cj-dur").value, 10) || 10,
    continuity_mode: document.getElementById("cj-continuity").value,
    post_production: basePost,
  };
  try {
    if (STATE.jobMode === "batch") {
      const pids = document.getElementById("cj-batch-pids").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      if (!pids.length) { toast("Cần nhập ít nhất 1 Product ID để chạy SLL.", "err"); return; }
      const r = await api("/api/v1/jobs/batch", {
        method: "POST",
        body: JSON.stringify({ defaults: common, items: pids.map((pid) => ({ product_id: pid })) }),
      });
      toast(`Đã tạo lô SLL ${r.batch_id} gồm ${r.count} video!`);
    } else {
      const payload = {
        ...common,
        product_id: document.getElementById("cj-product").value.trim(),
        job_name: document.getElementById("cj-name").value.trim() || undefined,
      };
      const rawSc = document.getElementById("cj-scenes-json").value.trim();
      if (rawSc) payload.scenes = JSON.parse(rawSc);
      const r = await api("/api/v1/jobs", { method: "POST", body: JSON.stringify(payload) });
      toast(`Đã xếp hàng job ${r.job.id}!`);
    }
    closeModal("modal-create-job");
    switchTab("jobs");
    await loadJobs();
  } catch (e) { toast(e.message, "err"); }
}

async function openJobDrawer(jid) {
  STATE.openJobId = jid;
  const j = await api(`/api/v1/jobs/${jid}`);
  const subOpts = STATE.subtitles.map((s) => `<option value="${esc(s.code || s.id)}" ${(j.config?.post_production?.subtitle?.template_id === (s.code || s.id)) ? "selected" : ""}>${esc(s.code || s.id)} — ${esc(s.name)}</option>`).join("");
  const curLay = j.config?.post_production?.product_slide_overlay?.layout || "top_left";
  const body = document.getElementById("drawer-job-body");
  body.innerHTML = `
    <div class="card-header">
      <div>
        <h2 class="card-title">${esc(j.job_name)}</h2>
        <div class="card-sub mono">${esc(j.id)} · ${esc(j.template_id)} · ${esc(j.stage_msg)}</div>
      </div>
      <button class="btn btn-sm" onclick="closeJobDrawer()">✕</button>
    </div>
    <div class="flex-row" style="margin-bottom:14px">
      ${statusPill(j.status)}
      <span class="pill mono">${Math.round(j.progress || 0)}%</span>
      ${j.product_id ? `<span class="pill">SP: ${esc(j.product_id)}</span>` : ""}
      ${j.character_id ? `<span class="pill cyan">KOC: ${esc(j.character_id)}</span>` : ""}
    </div>
    ${j.error ? `<div class="card" style="border-color:var(--danger);color:#fca5a5;margin-bottom:14px"><b>Lỗi:</b> ${esc(j.error)}</div>` : ""}

    ${j.final_video_path ? `
      <div class="card" style="margin-bottom:14px">
        <div class="card-header"><h3 class="card-title">🎥 Video Final 1080p</h3><a class="btn btn-cyan btn-sm" href="${fileUrl(j.final_video_path)}" download>⬇ Tải MP4</a></div>
        <video controls style="width:100%;max-height:380px;border-radius:8px;background:#000" src="${fileUrl(j.final_video_path)}&t=${Date.now()}"></video>
      </div>
      <div class="card" style="margin-bottom:14px">
        <h3 class="card-title" style="margin-bottom:10px">⚡ Fast Remux 2s (Đổi Sub / Ảnh Góc Không Gọi Lại Muse)</h3>
        <div class="form-row">
          <div><label class="label">Mẫu phụ đề mới</label><select class="select" id="rmx-sub">${subOpts}</select></div>
          <div><label class="label">Bố cục ảnh góc</label>
            <select class="select" id="rmx-ov">
              <option value="top_left" ${curLay==="top_left"?"selected":""}>Góc trên trái (390px)</option>
              <option value="top_left_compact" ${curLay==="top_left_compact"?"selected":""}>Góc trên trái gọn (310px)</option>
              <option value="top_right_compact" ${curLay==="top_right_compact"?"selected":""}>Góc trên phải (310px)</option>
              <option value="cta_white_card" ${curLay==="cta_white_card"?"selected":""}>Thẻ trắng CTA</option>
              <option value="health_center_showcase" ${curLay==="health_center_showcase"?"selected":""}>Giữa màn hình (800px)</option>
              <option value="none" ${curLay==="none"?"selected":""}>Tắt ảnh góc</option>
            </select>
          </div>
        </div>
        <button class="btn btn-primary btn-sm" onclick="runFastRemux('${j.id}')">⚡ Remux Lại Ngay (~2s)</button>
      </div>` : ""}

    ${j.anchor_path ? `<div class="card" style="margin-bottom:14px"><h3 class="card-title" style="margin-bottom:8px">🖼️ Ảnh Gốc (Anchor)</h3><img src="${fileUrl(j.anchor_path)}" style="max-height:220px;border-radius:8px" /></div>` : ""}

    <h3 class="card-title" style="margin-bottom:8px">🎞️ Các Phân Cảnh 10s (${(j.scenes || []).length})</h3>
    ${(j.scenes || []).map((s) => `
      <div class="card" style="margin-bottom:10px">
        <div class="flex-row" style="justify-content:space-between;margin-bottom:6px">
          <b>Cảnh #${s.scene_number}: ${esc(s.title)}</b>
          <div class="flex-row">
            ${statusPill(s.status)}
            <button class="btn btn-amber btn-sm" onclick="retryScene('${j.id}', ${s.scene_number})">↻ Retry Cảnh</button>
          </div>
        </div>
        <div class="card-sub" style="margin-bottom:6px">${esc((s.video_prompt || "").slice(0, 180))}...</div>
        ${s.video_path ? `<video controls style="width:100%;max-height:200px;border-radius:6px;background:#000" src="${fileUrl(s.video_path)}"></video>` : ""}
        ${s.error ? `<div style="color:#fca5a5;font-size:12px;margin-top:4px">${esc(s.error)}</div>` : ""}
      </div>`).join("")}
  `;
  document.getElementById("drawer-job").classList.add("open");
}

function closeJobDrawer() {
  STATE.openJobId = null;
  document.getElementById("drawer-job").classList.remove("open");
}

async function retryScene(jid, snum) {
  try {
    await api(`/api/v1/jobs/${jid}/retry-scene`, { method: "POST", body: JSON.stringify({ scene_numbers: [snum] }) });
    toast(`Đang render lại phân cảnh #${snum}...`);
    await loadJobs();
  } catch (e) { toast(e.message, "err"); }
}

async function runFastRemux(jid) {
  toast("Đang Fast Remux 1080p...");
  try {
    const r = await api(`/api/v1/jobs/${jid}/remux`, {
      method: "POST",
      body: JSON.stringify({
        post_production: {
          subtitle: { enabled: true, template_id: document.getElementById("rmx-sub").value },
          product_slide_overlay: { enabled: document.getElementById("rmx-ov").value !== "none", layout: document.getElementById("rmx-ov").value },
        },
      }),
    });
    toast(`Fast Remux xong trong ${r.elapsed_sec}s!`);
    await openJobDrawer(jid);
  } catch (e) { toast(e.message, "err"); }
}

async function stopJob(jid) {
  await api(`/api/v1/jobs/${jid}/stop`, { method: "POST" });
  toast("Đã gửi lệnh dừng job.");
  await loadJobs();
}

async function deleteJob(jid) {
  if (!confirm("Xóa job này?")) return;
  await api(`/api/v1/jobs/${jid}`, { method: "DELETE" });
  await loadJobs();
}

// ---------------- Agent / MCP Tab ----------------
async function loadAgentSettings() {
  const [st, cfgs] = await Promise.all([api("/api/v1/settings"), api("/api/v1/mcp/configs")]);
  STATE.mcpConfigs = cfgs;
  if (!STATE.mcpCfgTab || STATE.mcpCfgTab === "json") {
    const activeBtn = document.querySelector("#mcp-cfg-tabs .subtab.active");
    STATE.mcpCfgTab = activeBtn ? activeBtn.dataset.cfg : "muse_bearer";
  }
  document.getElementById("cfg-api-key").value = st.api_key || "";
  document.getElementById("cfg-mcp-token").value = st.mcp_token || "";
  document.getElementById("cfg-backend").value = st.execution_backend || "auto";
  document.getElementById("cfg-encoder").value = st.video_encoder || "auto";
  document.getElementById("cfg-concurrency").value = st.global_max_concurrency || 12;
  document.getElementById("cfg-mcp-enabled").value = String(!!st.mcp_enabled);
  const pb = document.getElementById("cfg-public-base");
  if (pb) pb.value = st.public_mcp_base_url || "";
  const at = document.getElementById("cfg-auto-tunnel");
  if (at) at.checked = !!st.auto_start_muse_tunnel;
  renderMcpCfgCode();
}

function renderMcpCfgCode() {
  const c = STATE.mcpConfigs;
  if (!c) return;
  const el = document.getElementById("mcp-cfg-code");
  if (STATE.mcpCfgTab === "muse_bearer") el.textContent = c.muse_prompt_bearer || "";
  else if (STATE.mcpCfgTab === "muse_url") el.textContent = c.muse_prompt_url_token || "";
  else if (STATE.mcpCfgTab === "muse_fb") el.textContent = c.muse_fb_workflow_prompt || "";
  else if (STATE.mcpCfgTab === "toml") el.textContent = c.codex_toml || "";
  else if (STATE.mcpCfgTab === "curl") el.textContent = c.curl_sample || "";
  else el.textContent = c.antigravity_claude_cursor_json || "";
}

async function loadMuseTunnel() {
  try {
    const t = await api("/api/v1/mcp/tunnel/status");
    const pill = document.getElementById("muse-tunnel-pill");
    const bStart = document.getElementById("btn-tunnel-start");
    const bStop = document.getElementById("btn-tunnel-stop");
    const u1 = document.getElementById("tunnel-mcp-url");
    const u2 = document.getElementById("tunnel-mcp-url-token");
    if (pill) {
      if (t.running && t.is_public_https) {
        pill.className = "pill green mono";
        pill.textContent = `ONLINE HTTPS (${t.mode})`;
      } else if (t.running) {
        pill.className = "pill cyan mono";
        pill.textContent = `RUNNING (${t.mode})`;
      } else {
        pill.className = "pill mono";
        pill.textContent = "OFFLINE (Localhost)";
      }
    }
    if (bStart) bStart.style.display = t.running ? "none" : "";
    if (bStop) bStop.style.display = t.running ? "" : "none";
    if (u1) u1.value = t.is_public_https ? t.mcp_url : "";
    if (u2) u2.value = t.is_public_https ? t.mcp_url_with_token : "";
  } catch (e) {
    console.warn("loadMuseTunnel:", e);
  }
}

async function startMuseTunnel() {
  const pill = document.getElementById("muse-tunnel-pill");
  const msg = document.getElementById("tunnel-verify-msg");
  if (pill) { pill.className = "pill cyan mono"; pill.textContent = "ĐANG BẬT TUNNEL..."; }
  if (msg) msg.textContent = "Đang khởi tạo Cloudflare HTTPS Tunnel (lần đầu sẽ tự tải cloudflared.exe ~35MB)...";
  try {
    const cfTok = (document.getElementById("cfg-cf-token")?.value || "").trim();
    const pubBase = (document.getElementById("cfg-public-base")?.value || "").trim();
    const payload = {};
    if (cfTok) payload.cloudflare_tunnel_token = cfTok;
    if (pubBase) payload.public_mcp_base_url = pubBase;
    const r = await api("/api/v1/mcp/tunnel/start", { method: "POST", body: JSON.stringify(payload) });
    toast("Đã bật HTTPS MCP Tunnel cho Muse AI!");
    if (msg) msg.textContent = `✅ Tunnel sẵn sàng: ${r.mcp_url} — hãy copy Prompt ở ô bên dưới dán vào Muse Chrome Extension!`;
    await Promise.all([loadMuseTunnel(), loadAgentSettings()]);
  } catch (e) {
    if (msg) msg.textContent = `❌ Lỗi bật Tunnel: ${e.message || e}`;
    toast("Lỗi bật HTTPS Tunnel: " + (e.message || e), "error");
    await loadMuseTunnel();
  }
}

async function stopMuseTunnel() {
  await api("/api/v1/mcp/tunnel/stop", { method: "POST", body: "{}" });
  toast("Đã tắt HTTPS Tunnel");
  const msg = document.getElementById("tunnel-verify-msg");
  if (msg) msg.textContent = "Đã tắt HTTPS Tunnel.";
  await Promise.all([loadMuseTunnel(), loadAgentSettings()]);
}

async function saveTunnelConfig() {
  const patch = {
    public_mcp_base_url: (document.getElementById("cfg-public-base")?.value || "").trim(),
    auto_start_muse_tunnel: !!document.getElementById("cfg-auto-tunnel")?.checked,
  };
  const cfTok = (document.getElementById("cfg-cf-token")?.value || "").trim();
  if (cfTok) patch.cloudflare_tunnel_token = cfTok;
  await api("/api/v1/settings", { method: "PATCH", body: JSON.stringify(patch) });
  toast("Đã lưu cấu hình Tunnel!");
  await Promise.all([loadMuseTunnel(), loadAgentSettings()]);
}

async function verifyMuseTunnel() {
  const msg = document.getElementById("tunnel-verify-msg");
  if (msg) msg.textContent = "Đang gọi thử initialize + tools/list qua HTTPS công khai...";
  try {
    const r = await api("/api/v1/mcp/tunnel/verify", { method: "POST", body: "{}" });
    if (r.ok) {
      if (msg) msg.textContent = `✅ KẾT NỐI MCP CÔNG KHAI THÀNH CÔNG! URL: ${r.url} · ${r.tools_count} tools · ${r.latency_ms} ms`;
      toast(`MCP công khai OK (${r.tools_count} tools, ${r.latency_ms}ms)`);
    } else {
      if (msg) msg.textContent = `❌ Kiểm tra thất bại: ${r.error || "Unknown"}`;
      toast("Test MCP thất bại: " + (r.error || ""), "error");
    }
  } catch (e) {
    if (msg) msg.textContent = `❌ Lỗi kiểm tra: ${e.message || e}`;
  }
}

async function loadFbPages() {
  try {
    const r = await api("/api/v1/fb-pages");
    const tb = document.getElementById("fb-pages-tbody");
    if (!tb) return;
    const rows = r.pages || [];
    if (!rows.length) {
      tb.innerHTML = `<tr><td colspan="7" class="empty-state">Chưa khai báo Facebook Page nào. Thêm Page ở form trên để Muse gọi MCP tự phân bổ đăng bài.</td></tr>`;
      return;
    }
    tb.innerHTML = rows.map((p) => `<tr>
      <td class="mono">${esc(p.id)}</td>
      <td><b>${esc(p.page_name)}</b>${p.meta_business_url ? `<div class="mono" style="font-size:11px;color:#94a3b8">${esc(p.meta_business_url.slice(0, 56))}</div>` : ""}</td>
      <td><span class="pill cyan">${esc(p.profile_tool || "Chrome")}</span> ${esc(p.profile_name || "-")}</td>
      <td>${esc(p.niche || "-")}</td>
      <td class="mono">${p.posted_today || 0} / ${p.daily_quota || 3}</td>
      <td>${p.needs_post_today ? '<span class="pill green">Cần đăng</span>' : '<span class="pill">Đủ bài hôm nay</span>'}</td>
      <td><button class="btn btn-danger btn-sm" onclick="deleteFbPage('${esc(p.id)}')">Xóa</button></td>
    </tr>`).join("");
  } catch (e) {
    console.warn("loadFbPages:", e);
  }
}

async function addFbPage() {
  const name = (document.getElementById("fbp-name")?.value || "").trim();
  if (!name) { toast("Hãy nhập Tên Facebook Page!", "error"); return; }
  const url = (document.getElementById("fbp-url")?.value || "").trim();
  const isBiz = url.includes("business.facebook.com");
  await api("/api/v1/fb-pages", {
    method: "POST",
    body: JSON.stringify({
      page_name: name,
      page_url: isBiz ? "" : url,
      meta_business_url: isBiz ? url : "",
      profile_name: (document.getElementById("fbp-profile")?.value || "").trim(),
      profile_tool: document.getElementById("fbp-tool")?.value || "Chrome",
      niche: (document.getElementById("fbp-niche")?.value || "").trim(),
      daily_quota: parseInt(document.getElementById("fbp-quota")?.value || "3", 10) || 3,
    }),
  });
  document.getElementById("fbp-name").value = "";
  document.getElementById("fbp-url").value = "";
  toast("Đã thêm Facebook Page vào sổ quản lý!");
  await loadFbPages();
}

async function deleteFbPage(pid) {
  if (!confirm(`Xóa Page ${pid}?`)) return;
  await api(`/api/v1/fb-pages/${encodeURIComponent(pid)}`, { method: "DELETE" });
  toast("Đã xóa Page");
  await loadFbPages();
}

async function saveAgentSettings() {
  await api("/api/v1/settings", {
    method: "PATCH",
    body: JSON.stringify({
      execution_backend: document.getElementById("cfg-backend").value,
      video_encoder: document.getElementById("cfg-encoder").value,
      global_max_concurrency: parseInt(document.getElementById("cfg-concurrency").value, 10) || 12,
      mcp_enabled: document.getElementById("cfg-mcp-enabled").value === "true",
    }),
  });
  toast("Đã lưu cấu hình!");
  await loadHealth();
}

async function rotateKeys() {
  if (!confirm("Xoay mới API Key & MCP Token? Các AI Agent cũ sẽ cần cập nhật key mới.")) return;
  const r = await api("/api/v1/settings/rotate-keys", { method: "POST", body: "{}" });
  STATE.apiKey = r.api_key;
  STATE.mcpToken = r.mcp_token;
  toast("Đã tạo mới API Key & MCP Token!");
  await loadAgentSettings();
}

async function loadMcpAudit() {
  const r = await api("/api/v1/mcp/audit");
  const tb = document.getElementById("mcp-audit-tbody");
  const rows = r.audit || [];
  if (!rows.length) { tb.innerHTML = `<tr><td colspan="5" class="empty-state">Chưa có lệnh MCP nào được gọi.</td></tr>`; return; }
  tb.innerHTML = rows.map((x) => `<tr>
    <td class="mono">${esc(x.time)}</td>
    <td class="mono">${esc(x.tool)}</td>
    <td>${x.ok ? '<span class="pill green">OK</span>' : '<span class="pill red">Lỗi</span>'}</td>
    <td class="mono">${x.elapsed_ms} ms</td>
    <td>${esc(x.note || "")}</td>
  </tr>`).join("");
}

async function loadTelegramTasks() {
  try {
    const r = await api("/api/v1/telegram/tasks?limit=25");
    const sub = r.subagents || {};
    const rs = sub.research || { active_count: 0, max_workers: 4 };
    const rd = sub.render || { active_count: 0, max_workers: 4 };
    const pills = document.getElementById("tg-subagent-pills");
    if (pills) {
      pills.innerHTML = `
        <span class="pill cyan mono">🔎 Research Subagent: ${rs.active_count}/${rs.max_workers} đang chạy</span>
        <span class="pill green mono">🎬 Render Subagent: ${rd.active_count}/${rd.max_workers} đang chạy</span>`;
    }
    const tb = document.getElementById("tg-tasks-tbody");
    if (!tb) return;
    const rows = r.tasks || [];
    if (!rows.length) {
      tb.innerHTML = `<tr><td colspan="6" class="empty-state">Chưa có tác vụ Telegram Subagent nào.</td></tr>`;
      return;
    }
    tb.innerHTML = rows.map((t) => {
      const aBadge = t.agent_type === "research" ? '<span class="pill cyan">🔎 Research</span>' : (t.agent_type === "render" ? '<span class="pill green">🎬 Render</span>' : '<span class="pill">⚙️ System</span>');
      const pLink = t.parent_task_id ? `<div class="card-sub mono">↩ Reply từ ${esc(t.parent_task_id)}</div>` : "";
      const canCancel = t.status === "running" || t.status === "queued";
      return `<tr>
        <td class="mono"><b>${esc(t.id)}</b>${pLink}</td>
        <td>${aBadge}<div class="card-sub mono">${esc(t.intent || "")}</div></td>
        <td style="max-width:260px">${esc((t.prompt_text || "").slice(0, 95))}</td>
        <td>${statusPill(t.status)}</td>
        <td style="max-width:240px;font-size:12px;color:var(--muted)">${esc((t.stage_msg || t.error || "").slice(0, 100))}</td>
        <td>${canCancel ? `<button class="btn btn-danger btn-sm" onclick="cancelTelegramTask('${esc(t.id)}')">Hủy</button>` : "—"}</td>
      </tr>`;
    }).join("");
  } catch {}
}

async function cancelTelegramTask(tid) {
  try {
    await api(`/api/v1/telegram/tasks/${encodeURIComponent(tid)}/cancel`, { method: "POST" });
    toast(`Đã hủy tác vụ ${tid}`);
    await loadTelegramTasks();
  } catch (e) { toast(e.message, "err"); }
}

// ---------------- Live WebSocket Log Dock ----------------
function connectLogWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/logs`);
  ws.onmessage = (ev) => {
    try { appendLogLine(JSON.parse(ev.data)); } catch {}
  };
  ws.onclose = () => setTimeout(connectLogWS, 4000);
}

function appendLogLine(e) {
  const body = document.getElementById("log-dock-body");
  const div = document.createElement("div");
  div.className = `log-line ${e.level || "info"}`;
  div.innerHTML = `<span class="log-time">[${esc(e.time)}]</span><span class="log-cat">[${esc(e.category)}]</span><span>${esc(e.msg)}</span>`;
  body.appendChild(div);
  if (body.children.length > 250) body.removeChild(body.firstChild);
  body.scrollTop = body.scrollHeight;
  STATE.logCount += 1;
  document.getElementById("log-count").textContent = STATE.logCount;
}

function toggleLogDock() {
  const d = document.getElementById("log-dock");
  const open = d.classList.toggle("open");
  document.getElementById("log-toggle-lbl").textContent = open ? "▼ Thu gọn" : "▲ Mở rộng";
}

function openModal(id) { document.getElementById(id).classList.add("open"); }
function closeModal(id) { document.getElementById(id).classList.remove("open"); }

// ---------------- Research TikTok API (KaloData + ChoCode 145 Endpoints) ----------------
function switchTikTokSubTab(sub) {
  STATE.ttapiSubTab = sub;
  document.querySelectorAll("#ttapi-subtabs .subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
  document.querySelectorAll(".ttapi-panel").forEach((p) => { p.style.display = p.id === `ttapi-panel-${sub}` ? "block" : "none"; });
  if (sub === "kalodata") loadTikTokHistory();
  if (sub === "video") loadResearchDownloads();
  if (sub === "endpoints" && !STATE.ttapiEndpoints.length) loadChoCodeEndpoints();
}

function jumpToChoCodeProduct(pid, action = "affiliate_info") {
  switchTab("research");
  switchTikTokSubTab("product");
  document.getElementById("cho-prod-id").value = pid || "";
  document.getElementById("cho-prod-action").value = action;
}

function jumpToChoCodeVideo(awemeId, action = "download") {
  switchTab("research");
  switchTikTokSubTab("video");
  document.getElementById("cho-vid-id").value = awemeId || "";
  document.getElementById("cho-vid-action").value = action;
}

async function loadTikTokApiStatus(checkHealth = false) {
  try {
    const r = await api(`/api/v1/tiktok-api/status?check_health=${checkHealth ? "true" : "false"}`);
    const k = r.kalodata || {};
    const c = r.chocode || {};

    const kPill = document.getElementById("ttapi-kalo-pill");
    if (k.configured) {
      kPill.className = "pill green mono";
      kPill.textContent = `KaloData: OK (${k.token_preview})${k.trial_mode ? " · Trial" : ""}`;
    } else {
      kPill.className = "pill amber";
      kPill.textContent = "KaloData: Chưa có Token";
    }
    if (k.last_task_id && !document.getElementById("kalo-task-id").value) {
      document.getElementById("kalo-task-id").value = k.last_task_id;
    }
    document.getElementById("kalo-trial-mode").checked = k.trial_mode !== false;
    document.getElementById("mk-kalo-trial").checked = k.trial_mode !== false;

    const cPill = document.getElementById("ttapi-cho-pill");
    if (c.configured) {
      cPill.className = c.health_ok === false ? "pill red mono" : "pill green mono";
      cPill.textContent = `ChoCode: ${c.health_ok === false ? "Lỗi Health" : "OK"} (${c.key_preview})`;
    } else {
      cPill.className = "pill amber";
      cPill.textContent = "ChoCode: Chưa có API Key";
    }
    document.getElementById("ttapi-ep-pill").textContent = `${c.endpoints_count || 145} Endpoints`;
    updateQuotaPill(c.quota_remaining);
    STATE.webVaultUrl = r.web_vault_capture_url || "";
    const wPill = document.getElementById("ttapi-web-pill");
    if (wPill) {
      if (STATE.webVaultUrl) {
        wPill.className = "pill green mono";
        wPill.textContent = `Kho Web: OK (${STATE.webVaultUrl.split("/c/").pop()})`;
      } else {
        wPill.className = "pill";
        wPill.textContent = "Kho Web: Chưa gắn";
      }
    }
    if (checkHealth) {
      if (c.health_ok) toast(`ChoCode Health OK! Quota còn lại: ${c.quota_remaining ?? "—"}`);
      else if (c.health_error) toast(`ChoCode Health lỗi: ${c.health_error}`, "err");
      else toast("Đã cập nhật trạng thái khóa TikTok API.");
    }
  } catch (e) {
    if (checkHealth) toast(e.message, "err");
  }
}

function updateQuotaPill(q) {
  const qPill = document.getElementById("ttapi-quota-pill");
  if (!qPill) return;
  if (q !== null && q !== undefined && String(q) !== "") {
    qPill.className = "pill green mono";
    qPill.textContent = `Quota ChoCode còn: ${q}`;
  } else {
    qPill.className = "pill";
    qPill.textContent = "Quota: —";
  }
}

function openTikTokKeysModal() {
  document.getElementById("mk-kalo-token").value = "";
  document.getElementById("mk-cho-key").value = "";
  document.getElementById("mk-web-url").value = STATE.webVaultUrl || "";
  openModal("modal-ttapi-keys");
}

async function saveTikTokKeys() {
  try {
    const payload = {
      kalodata_trial_mode: document.getElementById("mk-kalo-trial").checked,
      web_vault_capture_url: document.getElementById("mk-web-url").value.trim(),
      verify: true,
    };
    const kt = document.getElementById("mk-kalo-token").value.trim();
    const ck = document.getElementById("mk-cho-key").value.trim();
    if (kt) payload.kalodata_token = kt;
    if (ck) payload.chocode_api_key = ck;
    const r = await api("/api/v1/tiktok-api/keys", { method: "POST", body: JSON.stringify(payload) });
    closeModal("modal-ttapi-keys");
    toast("Đã lưu & đồng bộ khóa TikTok API + Kho Web!");
    await loadTikTokApiStatus(false);
    await loadHealth();
    if (r.chocode && r.chocode.quota_remaining) updateQuotaPill(r.chocode.quota_remaining);
  } catch (e) {
    toast(e.message, "err");
  }
}

function fillKaloPreset(txt) {
  document.getElementById("kalo-query").value = txt;
}

function renderSimpleMarkdown(md) {
  const safe = esc(md || "");
  const lines = safe.split(/\r?\n/);
  const out = [];
  let inList = false;
  let inTable = false;

  const fmtInline = (s) => s
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>')
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/\*([^*]+)\*/g, "<i>$1</i>");

  const closeBlocks = () => {
    if (inList) { out.push("</ul>"); inList = false; }
    if (inTable) { out.push("</tbody></table></div>"); inTable = false; }
  };

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const t = raw.trim();
    if (!t) { closeBlocks(); continue; }
    if (/^---+$/.test(t)) { closeBlocks(); out.push("<hr style='border:none;border-top:1px solid var(--border);margin:10px 0' />"); continue; }

    // Markdown table
    if (t.startsWith("|") && t.endsWith("|")) {
      const cells = t.slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-+:?$/.test(c))) continue;
      if (!inTable) {
        if (inList) { out.push("</ul>"); inList = false; }
        const nextT = (lines[i + 1] || "").trim();
        const hasSep = nextT.startsWith("|") && nextT.includes("---");
        out.push("<div class='table-wrap'><table>");
        if (hasSep) {
          out.push("<thead><tr>" + cells.map((c) => `<th>${fmtInline(c)}</th>`).join("") + "</tr></thead><tbody>");
        } else {
          out.push("<tbody><tr>" + cells.map((c) => `<td>${fmtInline(c)}</td>`).join("") + "</tr>");
        }
        inTable = true;
      } else {
        out.push("<tr>" + cells.map((c) => `<td>${fmtInline(c)}</td>`).join("") + "</tr>");
      }
      continue;
    }
    if (inTable) { out.push("</tbody></table></div>"); inTable = false; }

    const hm = t.match(/^(#{1,4})\s+(.+)$/);
    if (hm) {
      closeBlocks();
      const lvl = hm[1].length;
      out.push(`<h${lvl}>${fmtInline(hm[2])}</h${lvl}>`);
      continue;
    }
    const lm = t.match(/^[-*•]\s+(.+)$/) || t.match(/^\d+\.\s+(.+)$/);
    if (lm) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${fmtInline(lm[1])}</li>`);
      continue;
    }
    closeBlocks();
    out.push(`<p style="margin:6px 0">${fmtInline(t)}</p>`);
  }
  closeBlocks();
  return out.join("\n");
}

function renderKaloResult(res) {
  if (res.task_id) document.getElementById("kalo-task-id").value = res.task_id;
  const md = res.markdown || res.report || res.text || "";
  STATE.lastKaloMarkdown = md;
  document.getElementById("kalo-result-wrap").style.display = md ? "block" : "none";
  document.getElementById("kalo-result-md").innerHTML = renderSimpleMarkdown(md);

  const ext = res.extracted_ids || {};
  const pids = ext.product_ids || [];
  const vids = ext.video_ids || [];
  const bar = document.getElementById("kalo-extracted-bar");
  if (pids.length || vids.length) {
    bar.style.display = "block";
    const pHtml = pids.map((pid) => `
      <span class="id-chip">
        <span class="mono" style="color:#34d399">SP ${esc(pid)}</span>
        <button class="btn btn-cyan btn-sm" onclick="jumpToChoCodeProduct('${esc(pid)}')">Soi</button>
        <button class="btn btn-sm" onclick="crawlFromResearch('${esc(pid)}','auto')">Crawl</button>
        <button class="btn btn-primary btn-sm" onclick="openCreateJobFromResearch('${esc(pid)}')">Video</button>
      </span>`).join("");
    const vHtml = vids.slice(0, 8).map((vid) => `
      <span class="id-chip">
        <span class="mono" style="color:#7dd3fc">VID ${esc(vid)}</span>
        <button class="btn btn-amber btn-sm" onclick="quickDownloadVideo('${esc(vid)}')">⬇ MP4</button>
      </span>`).join("");
    bar.innerHTML = `<div class="label">Phát hiện nhanh từ báo cáo (${pids.length} Product ID · ${vids.length} Video ID):</div><div class="flex-row">${pHtml}${vHtml}</div>`;
  } else {
    bar.style.display = "none";
  }
}

async function runKaloDataAsk() {
  const query = document.getElementById("kalo-query").value.trim();
  if (!query) { toast("Hãy nhập câu hỏi phân tích cho KaloData.", "err"); return; }
  if (STATE.kaloPollTimer) { clearInterval(STATE.kaloPollTimer); STATE.kaloPollTimer = null; }

  const btn = document.getElementById("btn-kalo-ask");
  const stEl = document.getElementById("kalo-status-msg");
  btn.disabled = true;
  btn.textContent = "⏳ Đang gửi KaloPilot...";
  stEl.textContent = "Đang gửi truy vấn lên KaloData KaloPilot AI...";

  try {
    const sub = await api("/api/v1/tiktok-api/kalodata/submit", {
      method: "POST",
      body: JSON.stringify({
        query,
        task_id: document.getElementById("kalo-task-id").value.trim() || undefined,
        trial_mode: document.getElementById("kalo-trial-mode").checked,
      }),
    });
    let activeTaskId = sub.task_id;
    document.getElementById("kalo-task-id").value = activeTaskId;
    const t0 = Date.now();
    stEl.textContent = `Đã gửi thành công (task_id: ${activeTaskId}). Đang chờ KaloPilot phân tích dữ liệu...`;
    loadTikTokHistory();

    let attempts = 0;
    const pollOnce = async () => {
      attempts += 1;
      const elapsed = Math.round((Date.now() - t0) / 1000);
      try {
        const res = await api(`/api/v1/tiktok-api/kalodata/result?task_id=${encodeURIComponent(activeTaskId)}&wait=false&auto_retry_trial=true`);
        if (res.retried_trial && res.task_id) {
          activeTaskId = res.task_id;
          document.getElementById("kalo-task-id").value = activeTaskId;
          stEl.textContent = `⚡ ${res.message} (${elapsed}s)`;
          return;
        }
        if (res.status === "running" || res.status === "submitted") {
          stEl.textContent = `⏳ KaloPilot đang phân tích (task_id: ${activeTaskId} · ${elapsed}s)...`;
          if (elapsed > 240) {
            clearInterval(STATE.kaloPollTimer); STATE.kaloPollTimer = null;
            btn.disabled = false; btn.textContent = "🚀 Gửi KaloPilot & Chờ Báo Cáo";
            stEl.textContent = `Quá 240s vẫn đang chạy — bạn có thể bấm "Kiểm tra Task ID" sau ít giây.`;
          }
          return;
        }
        clearInterval(STATE.kaloPollTimer); STATE.kaloPollTimer = null;
        btn.disabled = false; btn.textContent = "🚀 Gửi KaloPilot & Chờ Báo Cáo";
        renderKaloResult(res);
        stEl.textContent = res.status === "completed"
          ? `✅ Hoàn tất trong ${elapsed}s · task_id: ${res.task_id}${res.credits_consumed != null ? " · credits: " + res.credits_consumed : ""}`
          : `⚠️ Trạng thái: ${res.status}`;
        toast(res.status === "completed" ? "KaloData đã trả về báo cáo!" : `KaloData: ${res.status}`, res.status === "completed" ? "ok" : "err");
        loadTikTokHistory();
      } catch (err) {
        clearInterval(STATE.kaloPollTimer); STATE.kaloPollTimer = null;
        btn.disabled = false; btn.textContent = "🚀 Gửi KaloPilot & Chờ Báo Cáo";
        stEl.textContent = `Lỗi kiểm tra kết quả: ${err.message}`;
        toast(err.message, "err");
      }
    };

    STATE.kaloPollTimer = setInterval(pollOnce, 6000);
    setTimeout(pollOnce, 7000);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = "🚀 Gửi KaloPilot & Chờ Báo Cáo";
    stEl.textContent = `Lỗi: ${e.message}`;
    toast(e.message, "err");
  }
}

async function checkKaloDataResult() {
  const tid = document.getElementById("kalo-task-id").value.trim();
  try {
    const res = await api(`/api/v1/tiktok-api/kalodata/result?task_id=${encodeURIComponent(tid)}&wait=false`);
    renderKaloResult(res);
    document.getElementById("kalo-status-msg").textContent = `Trạng thái: ${res.status} · task_id: ${res.task_id}`;
    loadTikTokHistory();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function loadTikTokHistory() {
  try {
    const r = await api("/api/v1/tiktok-api/history?platform=kalodata&limit=20");
    const box = document.getElementById("kalo-history-list");
    const items = r.items || [];
    if (!items.length) {
      box.className = "empty-state";
      box.innerHTML = "Chưa có lịch sử truy vấn KaloData.";
      return;
    }
    box.className = "";
    box.innerHTML = items.map((it) => `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:9px 0;border-bottom:1px solid var(--border)">
        <div style="cursor:pointer;flex:1" onclick="openHistoryItem('${esc(it.id)}')">
          <div><b>${esc((it.query || "").slice(0, 110))}</b></div>
          <div class="card-sub mono">${esc(it.task_id || it.id)} · ${esc(it.status)}${it.meta_info ? " · " + esc(it.meta_info) : ""}</div>
        </div>
        <div class="flex-row">
          <button class="btn btn-cyan btn-sm" onclick="openHistoryItem('${esc(it.id)}')">Xem</button>
          <button class="btn btn-danger btn-sm" onclick="deleteHistoryItem('${esc(it.id)}')">✕</button>
        </div>
      </div>`).join("");
  } catch {}
}

async function openHistoryItem(rid) {
  try {
    const it = await api(`/api/v1/tiktok-api/history/${encodeURIComponent(rid)}`);
    if (it.query) document.getElementById("kalo-query").value = it.query;
    if (it.payload) renderKaloResult({ ...it.payload, task_id: it.task_id || it.payload.task_id });
    toast("Đã nạp lại báo cáo từ lịch sử!");
  } catch (e) { toast(e.message, "err"); }
}

async function deleteHistoryItem(rid) {
  await api(`/api/v1/tiktok-api/history/${encodeURIComponent(rid)}`, { method: "DELETE" });
  await loadTikTokHistory();
}

// Smart extractor for ChoCode product/search/creator payloads so user gets instant 1-click actions
function collectChoCodeEntities(data) {
  const products = [];
  const videos = [];
  const reviews = [];
  const seenP = new Set();
  const seenV = new Set();

  const walk = (o, d = 0) => {
    if (!o || typeof o !== "object" || d > 8) return;
    if (Array.isArray(o)) {
      o.slice(0, 40).forEach((x) => walk(x, d + 1));
      return;
    }
    const pid = o.product_id ? String(o.product_id) : "";
    if (pid && /^\d{12,25}$/.test(pid) && !seenP.has(pid) && (o.title || o.product_name || o.commission_rate || o.price || o.sale_price || o.seo_url)) {
      seenP.add(pid);
      products.push({
        product_id: pid,
        title: o.title || o.product_name || "",
        price: typeof o.price === "object" ? (o.price?.format_price || o.price?.real_price || o.price?.sale_price || "") : (o.sale_price || o.format_price || o.price || ""),
        commission: o.commission_rate ?? o.estimated_commission ?? "",
        shop: o.shop_name || o.seller_name || (o.seller && o.seller.name) || "",
      });
    }
    const aid = o.aweme_id ? String(o.aweme_id) : ((o.id && /^7\d{16,20}$/.test(String(o.id))) ? String(o.id) : "");
    if (aid && /^\d{15,22}$/.test(aid) && !seenV.has(aid) && (o.desc !== undefined || o.no_watermark_play_url || o.no_watermark_url || o.play_url || o.statistics || o.stats || o.video)) {
      seenV.add(aid);
      const st = o.statistics || o.stats || {};
      videos.push({
        aweme_id: aid,
        desc: o.desc || o.title || "",
        author: (o.author && (o.author.unique_id || o.author.nickname)) || o.creator || o.username || "",
        plays: st.play_count ?? o.play_count ?? "",
        likes: st.digg_count ?? o.digg_count ?? "",
        play_url: o.no_watermark_play_url || o.no_watermark_url || o.play_url || "",
      });
    }
    if ((o.review_text || o.content || o.text) && (o.rating || o.review_rating || o.sku_specification) && reviews.length < 15) {
      reviews.push({
        rating: o.rating || o.review_rating || "",
        sku: o.sku_specification || o.sku_name || "",
        text: String(o.review_text || o.content || o.text || "").slice(0, 260),
      });
    }
    Object.values(o).forEach((v) => { if (v && typeof v === "object") walk(v, d + 1); });
  };
  walk(data, 0);
  return { products: products.slice(0, 20), videos: videos.slice(0, 20), reviews };
}

function renderChoCodeEntitiesHtml(data, fallbackPid = "") {
  const { products, videos, reviews } = collectChoCodeEntities(data);
  const parts = [];
  if (products.length) {
    parts.push(`<div class="label">Sản phẩm phát hiện (${products.length}):</div>
      <div class="tpl-grid" style="margin-bottom:12px">${products.map((p) => `
        <div class="card" style="background:#0c121d;padding:12px">
          <div class="flex-row" style="justify-content:space-between;margin-bottom:6px">
            <span class="pill green mono">${esc(p.product_id)}</span>
            ${p.commission !== "" ? `<span class="pill amber">HH: ${esc(p.commission)}</span>` : ""}
          </div>
          <div style="font-weight:600;font-size:13px;margin-bottom:4px">${esc(p.title || "(Không tiêu đề)")}</div>
          <div class="card-sub" style="margin-bottom:8px">${esc([p.price, p.shop].filter(Boolean).join(" · "))}</div>
          <div class="flex-row">
            <button class="btn btn-cyan btn-sm" onclick="jumpToChoCodeProduct('${esc(p.product_id)}')">🔎 Soi</button>
            <button class="btn btn-sm" onclick="crawlFromResearch('${esc(p.product_id)}','auto')">🛍️ Crawl Kho</button>
            <button class="btn btn-primary btn-sm" onclick="openCreateJobFromResearch('${esc(p.product_id)}')">🎬 Video</button>
          </div>
        </div>`).join("")}</div>`);
  }
  if (reviews.length) {
    parts.push(`<div class="label">Đánh giá khách mua (${reviews.length} mẫu đầu):</div>
      <div class="card" style="background:#0c121d;margin-bottom:12px;max-height:260px;overflow-y:auto">${reviews.map((rv) => `
        <div style="padding:6px 0;border-bottom:1px solid var(--border);font-size:12.5px">
          <span class="pill amber">${esc(rv.rating)}★</span>
          ${rv.sku ? `<span class="pill" style="margin-left:4px">${esc(rv.sku)}</span>` : ""}
          <div style="margin-top:4px;color:#e2e8f0">${esc(rv.text)}</div>
        </div>`).join("")}</div>`);
  }
  if (videos.length) {
    parts.push(`<div class="label">Video TikTok phát hiện (${videos.length}):</div>
      <div class="tpl-grid" style="margin-bottom:12px">${videos.map((v) => `
        <div class="card" style="background:#0c121d;padding:12px">
          <div class="flex-row" style="justify-content:space-between;margin-bottom:6px">
            <span class="pill cyan mono">${esc(v.aweme_id)}</span>
            ${v.plays !== "" ? `<span class="pill">▶ ${esc(v.plays)}</span>` : ""}
          </div>
          <div style="font-size:12.5px;margin-bottom:6px;color:#e2e8f0">${esc((v.desc || "(Không mô tả)").slice(0, 120))}</div>
          ${v.author ? `<div class="card-sub" style="margin-bottom:8px">@${esc(v.author)}</div>` : ""}
          <div class="flex-row">
            <button class="btn btn-primary btn-sm" onclick="quickDownloadVideo('${esc(v.aweme_id)}','${esc(fallbackPid)}')">⬇ Tải MP4 Không Logo</button>
            <button class="btn btn-sm" onclick="jumpToChoCodeVideo('${esc(v.aweme_id)}','detail')">Chi tiết</button>
          </div>
        </div>`).join("")}</div>`);
  }
  return parts.join("");
}

async function runChoCodeProduct() {
  const pid = document.getElementById("cho-prod-id").value.trim();
  if (!pid) { toast("Cần nhập Product ID TikTok Shop.", "err"); return; }
  const btn = document.getElementById("btn-cho-prod");
  btn.disabled = true; btn.textContent = "⏳ Đang truy xuất...";
  try {
    const action = document.getElementById("cho-prod-action").value;
    const r = await api("/api/v1/tiktok-api/chocode/product", {
      method: "POST",
      body: JSON.stringify({
        product_id: pid,
        action,
        seller_id: document.getElementById("cho-prod-seller").value.trim() || undefined,
        keyword: document.getElementById("cho-prod-kw").value.trim() || undefined,
        count: parseInt(document.getElementById("cho-prod-count").value, 10) || 20,
      }),
    });
    updateQuotaPill(r.quota_remaining);
    document.getElementById("cho-prod-summary").innerHTML = renderChoCodeEntitiesHtml(r.data, pid);
    document.getElementById("cho-prod-json").textContent = JSON.stringify(r.data, null, 2);
    document.getElementById("cho-prod-json-wrap").style.display = "block";
    toast(`Đã truy xuất ChoCode (${action}) cho SP ${pid}!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "🔍 Soi Sản Phẩm Ngay";
  }
}

async function runChoCodeSearch() {
  const kw = document.getElementById("cho-search-kw").value.trim();
  if (!kw) { toast("Hãy nhập từ khóa tìm kiếm.", "err"); return; }
  const btn = document.getElementById("btn-cho-search");
  btn.disabled = true; btn.textContent = "⏳ Đang tìm...";
  try {
    const r = await api("/api/v1/tiktok-api/chocode/search", {
      method: "POST",
      body: JSON.stringify({
        keyword: kw,
        type: document.getElementById("cho-search-type").value,
        count: parseInt(document.getElementById("cho-search-count").value, 10) || 20,
      }),
    });
    updateQuotaPill(r.quota_remaining);
    document.getElementById("cho-search-cards").innerHTML = renderChoCodeEntitiesHtml(r.data);
    document.getElementById("cho-search-json").textContent = JSON.stringify(r.data, null, 2);
    document.getElementById("cho-search-json-wrap").style.display = "block";
    toast(`Tìm kiếm xong (${r.type})!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "🔎 Tìm Kiếm Ngay";
  }
}

async function runCreatorScanAndCrawl() {
  const user = document.getElementById("cho-creator-user").value.trim();
  if (!user) { toast("Hãy nhập @username của Creator.", "err"); return; }
  const btn = document.getElementById("btn-cho-scan-crawl");
  btn.disabled = true; btn.textContent = "⏳ Đang quét & crawl 2 kho...";
  try {
    const r = await api("/api/v1/tiktok-api/scan-creator", {
      method: "POST",
      body: JSON.stringify({
        username: user,
        limit: parseInt(document.getElementById("cho-creator-limit").value, 10) || 20,
        days: parseInt(document.getElementById("cho-creator-days").value, 10) || 0,
        sort_by: "views",
        crawl_local: true,
        sync_web: document.getElementById("cho-scan-web").checked,
      }),
    });
    updateQuotaPill(r.quota_remaining);
    const prods = r.unique_products || [];
    const pidsText = (r.product_ids || []).join("\n");
    STATE.lastScannedPidsText = pidsText;
    const prodCards = prods.map((p, idx) => `
      <div class="card" style="background:#0c121d;padding:12px">
        <div class="flex-row" style="justify-content:space-between;margin-bottom:6px">
          <span class="pill green mono">#${idx + 1} · ${esc(p.product_id)}</span>
          <span class="pill ${p.local_ok ? "green" : "red"}">Tool ${p.local_ok ? "✓" : "✕"}</span>
          <span class="pill ${p.web_ok ? "cyan" : ""}">Web ${p.web_ok ? "✓" : "—"}</span>
        </div>
        <div style="font-weight:600;font-size:13px;margin-bottom:4px">${esc(p.title || "(Không tiêu đề)")}</div>
        <div class="card-sub" style="margin-bottom:8px">${p.video_count} vid · Tổng ${p.total_views.toLocaleString()} view${p.price ? " · " + esc(p.price) : ""}</div>
        <div class="flex-row">
          <button class="btn btn-primary btn-sm" onclick="openCreateJobFromResearch('${esc(p.product_id)}')">🎬 Tạo Video</button>
          <button class="btn btn-cyan btn-sm" onclick="jumpToChoCodeProduct('${esc(p.product_id)}')">🔎 Soi</button>
          <a class="btn btn-sm" href="${esc(p.pdp_url)}" target="_blank" rel="noopener">🔗 Link SP</a>
        </div>
      </div>`).join("");
    const pidStrip = pidsText ? `
      <div class="card" style="background:#0c121d;margin-bottom:12px">
        <div class="flex-row" style="justify-content:space-between;margin-bottom:6px">
          <b>📋 Danh sách ${prods.length} Product ID đã crawl về 2 kho (@${esc(r.username)})</b>
          <div class="flex-row">
            <button class="btn btn-sm" onclick="copyText(STATE.lastScannedPidsText || '')">📋 Copy List ID</button>
            <button class="btn btn-primary btn-sm" onclick="openBatchJobFromPids(STATE.lastScannedPidsText || '')">🎬 Tạo Video SLL Tất Cả</button>
          </div>
        </div>
        <pre class="code-box">${esc(pidsText)}</pre>
      </div>` : "";
    const vidHtml = renderChoCodeEntitiesHtml({ videos: r.videos });
    document.getElementById("cho-creator-cards").innerHTML = `${pidStrip}<div class="tpl-grid" style="margin-bottom:12px">${prodCards}</div>${vidHtml}`;
    document.getElementById("cho-creator-json").textContent = JSON.stringify(r, null, 2);
    document.getElementById("cho-creator-json-wrap").style.display = "block";
    toast(`✅ Quét @${r.username}: ${r.returned_videos_count} video · ${prods.length} SP đã crawl về 2 kho!`);
    await loadProducts();
    await loadHealth();
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "⚡ Quét Top View + Crawl SP Về 2 Kho (Tool + Web)";
  }
}

function openBatchJobFromPids(pidsText) {
  openCreateJobModal({});
  setJobMode("batch");
  document.getElementById("cj-batch-pids").value = pidsText || "";
}

async function runChoCodeCreator() {
  const user = document.getElementById("cho-creator-user").value.trim();
  if (!user) { toast("Hãy nhập @username của Creator.", "err"); return; }
  const btn = document.getElementById("btn-cho-creator");
  btn.disabled = true; btn.textContent = "⏳ Đang quét...";
  try {
    const r = await api("/api/v1/tiktok-api/chocode/creator", {
      method: "POST",
      body: JSON.stringify({
        username: user,
        mode: document.getElementById("cho-creator-mode").value,
        limit: parseInt(document.getElementById("cho-creator-limit").value, 10) || 20,
      }),
    });
    updateQuotaPill(r.quota_remaining);
    document.getElementById("cho-creator-cards").innerHTML = renderChoCodeEntitiesHtml(r.data);
    document.getElementById("cho-creator-json").textContent = JSON.stringify(r.data, null, 2);
    document.getElementById("cho-creator-json-wrap").style.display = "block";
    toast(`Đã quét kênh @${r.username} (${r.mode})!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "👤 Quét Kênh Ngay";
  }
}

async function runChoCodeVideo() {
  const aid = document.getElementById("cho-vid-id").value.trim();
  if (!aid) { toast("Hãy nhập aweme_id hoặc link video TikTok.", "err"); return; }
  const action = document.getElementById("cho-vid-action").value;
  const btn = document.getElementById("btn-cho-vid");
  btn.disabled = true; btn.textContent = "⏳ Đang xử lý...";
  try {
    const r = await api("/api/v1/tiktok-api/chocode/video", {
      method: "POST",
      body: JSON.stringify({ aweme_id: aid, action }),
    });
    updateQuotaPill(r.quota_remaining);
    const out = r.result || {};
    const box = document.getElementById("cho-vid-result");
    if (action === "download" && out.saved_to) {
      box.innerHTML = `
        <div class="card" style="background:#0c121d">
          <div class="flex-row" style="justify-content:space-between;margin-bottom:8px">
            <span class="pill green mono">✅ Đã tải: ${esc(out.filename)} (${out.size_mb} MB)</span>
            <div class="flex-row">
              <button class="btn btn-sm" onclick="copyText('${esc(out.saved_to).replace(/\\/g, "\\\\")}')">Copy Path</button>
              <a class="btn btn-cyan btn-sm" href="${fileUrl(out.saved_to)}" download>⬇ Lưu Về Máy</a>
            </div>
          </div>
          <video controls style="width:100%;max-height:360px;border-radius:8px;background:#000" src="${fileUrl(out.saved_to)}"></video>
        </div>`;
      toast(`Đã tải video không logo (${out.size_mb} MB)!`);
      await loadResearchDownloads();
    } else {
      const ent = renderChoCodeEntitiesHtml(out);
      box.innerHTML = `${ent}<pre class="code-box" style="max-height:420px;overflow:auto">${esc(JSON.stringify(out, null, 2))}</pre>`;
      toast(`Hoàn tất (${action})!`);
    }
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "▶ Thực Thi";
  }
}

async function quickDownloadVideo(awemeId, prefix = "") {
  toast(`Đang tải video không logo ${awemeId}...`);
  try {
    const r = await api("/api/v1/tiktok-api/chocode/video", {
      method: "POST",
      body: JSON.stringify({ aweme_id: awemeId, action: "download", prefix }),
    });
    updateQuotaPill(r.quota_remaining);
    toast(`✅ Đã tải ${r.result.filename} (${r.result.size_mb} MB) vào Kho MP4!`);
    await loadResearchDownloads();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function loadResearchDownloads() {
  try {
    const r = await api("/api/v1/tiktok-api/downloads");
    const items = r.downloads || [];
    document.getElementById("dl-count").textContent = items.length;
    const grid = document.getElementById("ttapi-downloads-grid");
    if (!items.length) {
      grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1">Chưa có video MP4 không logo nào trong <span class="mono">data/research_downloads/</span>.</div>`;
      return;
    }
    grid.innerHTML = items.map((d) => `
      <div class="card" style="background:#0c121d;padding:11px;display:flex;flex-direction:column;gap:8px">
        <div class="flex-row" style="justify-content:space-between">
          <span class="mono" style="font-size:12px;font-weight:600;word-break:break-all">${esc(d.filename)}</span>
          <span class="pill cyan mono">${d.size_mb} MB</span>
        </div>
        <video controls preload="metadata" style="width:100%;max-height:240px;border-radius:7px;background:#000" src="${fileUrl(d.path)}"></video>
        <div class="flex-row" style="margin-top:auto">
          <a class="btn btn-cyan btn-sm" style="flex:1" href="${fileUrl(d.path)}" download>⬇ Tải MP4</a>
          <button class="btn btn-sm" onclick="copyText('${esc(d.path).replace(/\\/g, "\\\\")}')">Copy Path</button>
          <button class="btn btn-danger btn-sm" onclick="deleteResearchDownloadItem('${esc(d.filename)}')">✕</button>
        </div>
      </div>`).join("");
  } catch {}
}

async function deleteResearchDownloadItem(filename) {
  if (!confirm(`Xóa file ${filename}?`)) return;
  await api(`/api/v1/tiktok-api/downloads/${encodeURIComponent(filename)}`, { method: "DELETE" });
  toast("Đã xóa file video.");
  await loadResearchDownloads();
}

async function crawlFromResearch(pid, method = "auto") {
  if (!pid) { toast("Thiếu Product ID.", "err"); return; }
  toast(`Đang crawl SP ${pid} (${method}) vào kho Muse...`);
  try {
    const r = await api("/api/v1/products/crawl", {
      method: "POST",
      body: JSON.stringify({ product_input: pid, method }),
    });
    if (r.ok) {
      toast(`✅ Đã lưu SP '${(r.product.title || pid).slice(0, 45)}' (${(r.product.images || []).length} ảnh) vào Kho!`);
      await loadProducts();
      await loadHealth();
    } else {
      toast(r.product?.message || "Cần xác minh trình duyệt.", "err");
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

function openCreateJobFromResearch(pid) {
  if (!pid) { toast("Thiếu Product ID.", "err"); return; }
  openCreateJobModal({ product_id: pid });
}

// 145 Endpoints Explorer (Offline OpenAPI, 0 Quota)
async function loadChoCodeEndpoints() {
  try {
    const r = await api("/api/v1/tiktok-api/chocode/endpoints");
    STATE.ttapiEndpoints = r.endpoints || [];
    STATE.ttapiEpTags = r.tags || [];
    renderEndpointTagChips();
    filterChoCodeEndpoints();
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderEndpointTagChips() {
  const box = document.getElementById("ep-tag-chips");
  const total = STATE.ttapiEndpoints.length;
  const allBtn = `<button class="chip-btn ${!STATE.ttapiActiveTag ? "active" : ""}" onclick="selectEndpointTag('')">Tất cả (${total})</button>`;
  const tagBtns = STATE.ttapiEpTags.map((t) =>
    `<button class="chip-btn ${STATE.ttapiActiveTag === t.tag ? "active" : ""}" onclick="selectEndpointTag('${esc(t.tag)}')">${esc(t.tag)} (${t.count})</button>`
  ).join("");
  box.innerHTML = allBtn + tagBtns;
}

function selectEndpointTag(tag) {
  STATE.ttapiActiveTag = tag;
  renderEndpointTagChips();
  filterChoCodeEndpoints();
}

function filterChoCodeEndpoints() {
  const kw = (document.getElementById("ep-search-kw")?.value || "").trim().toLowerCase();
  const list = STATE.ttapiEndpoints.filter((ep) => {
    if (STATE.ttapiActiveTag && !(ep.tags || []).includes(STATE.ttapiActiveTag)) return false;
    if (kw && !ep.path.toLowerCase().includes(kw) && !ep.summary.toLowerCase().includes(kw) && !ep.description.toLowerCase().includes(kw)) return false;
    return true;
  });
  const box = document.getElementById("ep-list-box");
  if (!list.length) {
    box.innerHTML = `<div class="empty-state">Không tìm thấy endpoint phù hợp.</div>`;
    return;
  }
  box.innerHTML = list.map((ep) => `
    <div class="ep-item" onclick="selectEndpointForCall('${esc(ep.name)}', this)">
      <div class="flex-row" style="justify-content:space-between;margin-bottom:3px">
        <span class="mono" style="font-size:12.5px;font-weight:600;color:#e2e8f0">${esc(ep.name)}</span>
        <span class="pill ${ep.method === "POST" ? "amber" : "cyan"} mono">${esc(ep.method)}</span>
      </div>
      <div class="card-sub">${esc(ep.summary || ep.path)}</div>
    </div>`).join("");
}

async function selectEndpointForCall(epName, el) {
  document.querySelectorAll("#ep-list-box .ep-item").forEach((x) => x.classList.remove("active"));
  if (el) el.classList.add("active");
  try {
    const r = await api(`/api/v1/tiktok-api/chocode/endpoints?endpoint=${encodeURIComponent(epName)}`);
    const spec = r.spec || {};
    const method = spec.post && !spec.get ? "POST" : "GET";
    const op = spec[method.toLowerCase()] || spec.get || spec.post || {};
    document.getElementById("ep-caller-title").textContent = `${method} ${r.path}`;
    document.getElementById("ep-caller-desc").textContent = op.description || op.summary || "";
    document.getElementById("ep-call-name").value = epName;
    document.getElementById("ep-call-method").value = method;

    const qParams = {};
    (op.parameters || []).forEach((p) => {
      if (p.in === "query" && p.name) qParams[p.name] = p.schema?.default ?? "";
    });
    document.getElementById("ep-call-params").value = Object.keys(qParams).length ? JSON.stringify(qParams, null, 2) : "";

    let bodySample = "";
    if (r.request_body_schema) {
      if (r.request_body_schema.example) bodySample = JSON.stringify(r.request_body_schema.example, null, 2);
      else if (r.request_body_schema.properties) {
        const obj = {};
        Object.entries(r.request_body_schema.properties).forEach(([k, v]) => { obj[k] = v.default ?? ""; });
        bodySample = JSON.stringify(obj, null, 2);
      }
    }
    document.getElementById("ep-call-body").value = bodySample;
  } catch (e) {
    toast(e.message, "err");
  }
}

async function runUniversalChoCodeCall() {
  const endpoint = document.getElementById("ep-call-name").value.trim();
  if (!endpoint) { toast("Cần nhập tên endpoint ChoCode.", "err"); return; }
  const method = document.getElementById("ep-call-method").value;
  let params = null;
  let body = null;
  const rawP = document.getElementById("ep-call-params").value.trim();
  const rawB = document.getElementById("ep-call-body").value.trim();
  try {
    if (rawP) params = JSON.parse(rawP);
    if (rawB) body = JSON.parse(rawB);
  } catch (e) {
    toast("JSON Params hoặc Body không hợp lệ: " + e.message, "err");
    return;
  }
  const btn = document.getElementById("btn-ep-call");
  btn.disabled = true; btn.textContent = "⏳ Đang gọi...";
  try {
    const r = await api("/api/v1/tiktok-api/chocode/call", {
      method: "POST",
      body: JSON.stringify({ endpoint, method, params, body }),
    });
    updateQuotaPill(r.quota_remaining);
    document.getElementById("ep-call-meta").textContent = `OK · ${r.endpoint} · Quota còn: ${r.quota_remaining ?? "—"}`;
    document.getElementById("ep-call-resp").textContent = JSON.stringify(r.data, null, 2);
    document.getElementById("ep-call-resp-wrap").style.display = "block";
    toast(`Gọi ${r.endpoint} thành công!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false; btn.textContent = "🚀 Gọi Endpoint";
  }
}

// ---------------- Video Overview Gallery & Cinema Player ----------------
function debouncedLoadVideos() {
  if (STATE.videoSearchTimer) clearTimeout(STATE.videoSearchTimer);
  STATE.videoSearchTimer = setTimeout(() => loadVideoOverview(0, false), 260);
}

function resetVideoFilters() {
  if (document.getElementById("vo-search")) document.getElementById("vo-search").value = "";
  if (document.getElementById("vo-char")) document.getElementById("vo-char").value = "";
  if (document.getElementById("vo-tpl")) document.getElementById("vo-tpl").value = "";
  if (document.getElementById("vo-date")) document.getElementById("vo-date").value = "all";
  if (document.getElementById("vo-sort")) document.getElementById("vo-sort").value = "newest";
  loadVideoOverview(0, false);
}

function jumpToVideosFilter({ character = "", template = "" } = {}) {
  switchTab("videos");
  setTimeout(() => {
    if (document.getElementById("vo-char")) document.getElementById("vo-char").value = character;
    if (document.getElementById("vo-tpl")) document.getElementById("vo-tpl").value = template;
    loadVideoOverview(0, false);
  }, 50);
}

function buildVideoCardHtml(v, idx, sourceKey) {
  const poster = thumbUrl(v.path);
  const verBadge = v.version_tag ? `<span class="glass-tag cyan mono">${esc(v.version_tag)}</span>` : "";
  const tplLbl = v.template_code ? `#${esc(v.template_code)}` : esc((v.template_name || "").slice(0, 14));
  return `<div class="vid-card">
    <div class="vid-poster" onclick="openVideoPlayer('${sourceKey}', ${idx})">
      <img src="${poster}" alt="${esc(v.filename)}" loading="lazy" onerror="this.style.opacity='0'" />
      <div class="vid-poster-scrim"></div>
      <div class="vid-badge-tl">
        <span class="glass-tag emerald mono">${esc(v.character_id)}</span>
        ${verBadge}
      </div>
      <div class="vid-badge-tr">
        <span class="glass-tag mono">${v.size_mb} MB</span>
      </div>
      <div class="vid-play-btn">▶</div>
      <div class="vid-badge-bl">
        <span class="mono" style="opacity:0.9">${tplLbl || "MP4"}</span>
        <span style="opacity:0.85">${esc((v.date_str || "").split(" ")[0])}</span>
      </div>
    </div>
    <div class="vid-body">
      <div class="vid-title" title="${esc(v.product_title || v.filename)}">${esc(v.product_title || v.filename)}</div>
      <div class="vid-meta-row">
        <span class="mono">${esc(v.product_id || v.filename.slice(0, 18))}</span>
        <span>${esc((v.product_price || "").replace(/\s*\([^)]*\)/g, ""))}</span>
      </div>
      <div class="vid-actions">
        <button class="btn btn-primary btn-sm" style="flex:1" onclick="openVideoPlayer('${sourceKey}', ${idx})">▶ Xem</button>
        <a class="btn btn-cyan btn-sm" href="${fileUrl(v.path)}" download title="Tải MP4">⬇</a>
        ${v.job_id ? `<button class="btn btn-sm" onclick="openJobDrawer('${esc(v.job_id)}')" title="Chi tiết Job & Remux 2s">⚡</button>` : ""}
        <button class="btn btn-danger btn-sm" onclick="deleteFinalVideo('${esc(v.path).replace(/\\/g, "\\\\")}', '${esc(v.filename)}')" title="Xóa video">✕</button>
      </div>
    </div>
  </div>`;
}

function renderOverviewAnalytics(data) {
  const st = data.stats || {};
  const trend = data.daily_trend || [];
  const maxDay = Math.max(1, ...trend.map((d) => d.count));
  const trendBox = document.getElementById("ov-trend-chart");
  if (trendBox) {
    trendBox.innerHTML = trend.map((d) => {
      const hPct = Math.max(4, Math.round((d.count / maxDay) * 100));
      return `<div class="trend-col" title="${esc(d.date)}: ${d.count} video">
        <div class="trend-bar-val">${d.count > 0 ? d.count : ""}</div>
        <div class="trend-bar" style="height:${d.count > 0 ? hPct : 3}%;opacity:${d.count > 0 ? 1 : 0.25}"></div>
        <div class="trend-lbl">${esc(d.label)}</div>
      </div>`;
    }).join("");
  }
  const tSub = document.getElementById("ov-trend-sub");
  if (tSub) tSub.textContent = `Hôm nay: ${st.videos_today || 0} · 7 ngày: ${st.videos_7d || 0} · 30 ngày: ${st.videos_30d || 0} video`;

  const chBox = document.getElementById("ov-char-dist");
  if (chBox) {
    const chs = (data.by_character || []).slice(0, 6);
    chBox.innerHTML = chs.length
      ? chs.map((c) => `
        <div class="dist-row" onclick="jumpToVideosFilter({character:'${esc(c.id)}'})">
          <div class="dist-head">
            <span class="dist-name"><span class="mono" style="color:#34d399">${esc(c.id)}</span> · ${esc(c.name)}</span>
            <span class="dist-meta">${c.count} vid (${c.pct}%) · ${(c.size_mb / 1024).toFixed(2)} GB</span>
          </div>
          <div class="dist-track"><div class="dist-fill" style="width:${Math.max(3, c.pct)}%"></div></div>
        </div>`).join("")
      : `<div class="card-sub">Chưa có video nào.</div>`;
  }

  const tpBox = document.getElementById("ov-tpl-dist");
  if (tpBox) {
    const tps = (data.by_template || []).slice(0, 6);
    tpBox.innerHTML = tps.length
      ? tps.map((t) => `
        <div class="dist-row" onclick="jumpToVideosFilter({template:'${esc(t.id)}'})">
          <div class="dist-head">
            <span class="dist-name">${t.code ? `<span class="mono" style="color:#7dd3fc">#${esc(t.code)}</span> ` : ""}${esc(t.name)}</span>
            <span class="dist-meta">${t.count} vid (${t.pct}%)</span>
          </div>
          <div class="dist-track"><div class="dist-fill cyan" style="width:${Math.max(3, t.pct)}%"></div></div>
        </div>`).join("")
      : `<div class="card-sub">Chưa có dữ liệu mẫu.</div>`;
  }

  STATE.overviewVideos = (data.videos || []).slice(0, 10);
  const ovGrid = document.getElementById("overview-video-grid");
  if (ovGrid) {
    ovGrid.innerHTML = STATE.overviewVideos.length
      ? STATE.overviewVideos.map((v, i) => buildVideoCardHtml(v, i, "overview")).join("")
      : `<div class="empty-state" style="grid-column:1/-1">Chưa có video nào trong <span class="mono">data/final_videos/</span>.</div>`;
  }
}

async function loadVideoOverview(offset = 0, overviewOnly = false) {
  STATE.videoPageOffset = offset;
  const search = overviewOnly ? "" : (document.getElementById("vo-search")?.value || "").trim();
  const character = overviewOnly ? "" : (document.getElementById("vo-char")?.value || "");
  const template = overviewOnly ? "" : (document.getElementById("vo-tpl")?.value || "");
  const dateRange = overviewOnly ? "all" : (document.getElementById("vo-date")?.value || "all");
  const sort = overviewOnly ? "newest" : (document.getElementById("vo-sort")?.value || "newest");
  const limit = overviewOnly ? 12 : STATE.videoPageLimit;

  const qs = new URLSearchParams({
    search,
    character,
    template,
    date_range: dateRange,
    sort,
    limit: String(limit),
    offset: String(offset),
  });

  try {
    const data = await api(`/api/v1/videos/overview?${qs.toString()}`);
    STATE.videoOverview = data;
    const st = data.stats || {};

    if (overviewOnly || (!search && !character && !template && dateRange === "all" && offset === 0)) {
      renderOverviewAnalytics(data);
    }

    // Update Video Overview KPIs & filter controls
    if (document.getElementById("vo-kpi-total")) {
      document.getElementById("vo-kpi-total").textContent = `${st.total_videos || 0} video`;
      document.getElementById("vo-kpi-recent").textContent = `${st.videos_today || 0} / ${st.videos_7d || 0}`;
      document.getElementById("vo-kpi-30d").textContent = `30 ngày gần nhất: ${st.videos_30d || 0} video`;
      document.getElementById("vo-kpi-prods").textContent = `${st.unique_products_count || 0} SP`;
      document.getElementById("vo-kpi-koc-tpl").textContent = `${st.characters_active || 0} KOC · ${st.templates_used || 0} Template`;
      document.getElementById("vo-kpi-size").textContent = `${st.total_size_gb || 0} GB`;
      document.getElementById("vo-kpi-matched").textContent = `Khớp bộ lọc: ${data.total_matched || 0} video`;
    }

    // Populate KOC chips & dropdowns preserving selection
    const curCh = document.getElementById("vo-char")?.value || "";
    const curTp = document.getElementById("vo-tpl")?.value || "";
    const chChips = document.getElementById("vo-char-chips");
    if (chChips) {
      chChips.innerHTML = [
        `<button class="chip-btn ${!curCh ? "active" : ""}" onclick="selectVideoCharChip('')">Tất cả (${st.total_videos || 0})</button>`,
        ...(data.by_character || []).map((c) =>
          `<button class="chip-btn ${curCh === c.id ? "active" : ""}" onclick="selectVideoCharChip('${esc(c.id)}')">${esc(c.id)} · ${esc(c.name)} (${c.count})</button>`
        ),
      ].join("");
    }
    const chSel = document.getElementById("vo-char");
    if (chSel) {
      chSel.innerHTML = `<option value="">Tất cả KOC (${(data.by_character || []).length})</option>` +
        (data.by_character || []).map((c) => `<option value="${esc(c.id)}" ${curCh === c.id ? "selected" : ""}>${esc(c.id)} — ${esc(c.name)} (${c.count})</option>`).join("");
    }
    const tpSel = document.getElementById("vo-tpl");
    if (tpSel) {
      tpSel.innerHTML = `<option value="">Tất cả Template (${(data.by_template || []).length})</option>` +
        (data.by_template || []).map((t) => `<option value="${esc(t.id)}" ${curTp === t.id ? "selected" : ""}>${t.code ? "#" + esc(t.code) + " — " : ""}${esc(t.name)} (${t.count})</option>`).join("");
    }

    if (!overviewOnly || STATE.currentTab === "videos" || !STATE.galleryVideos.length) {
      STATE.galleryVideos = data.videos || [];
      const grid = document.getElementById("vo-video-grid");
      if (grid) {
        grid.innerHTML = STATE.galleryVideos.length
          ? STATE.galleryVideos.map((v, i) => buildVideoCardHtml(v, i, "gallery")).join("")
          : `<div class="card empty-state" style="grid-column:1/-1">Không có video nào khớp bộ lọc hiện tại.</div>`;
      }
      renderVideoPagination(data.total_matched || 0, offset, limit);
    }
  } catch (e) {
    console.error("loadVideoOverview error:", e);
  }
}

function selectVideoCharChip(cid) {
  if (document.getElementById("vo-char")) document.getElementById("vo-char").value = cid;
  loadVideoOverview(0, false);
}

function renderVideoPagination(total, offset, limit) {
  const box = document.getElementById("vo-pagination");
  if (!box) return;
  if (total <= limit) { box.innerHTML = ""; return; }
  const curPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.ceil(total / limit);
  const prevOff = Math.max(0, offset - limit);
  const nextOff = offset + limit;
  box.innerHTML = `
    <button class="btn btn-sm" ${curPage <= 1 ? "disabled" : ""} onclick="loadVideoOverview(${prevOff}, false)">← Trang trước</button>
    <span class="pill mono">Trang ${curPage} / ${totalPages} (${total} video)</span>
    <button class="btn btn-sm" ${curPage >= totalPages ? "disabled" : ""} onclick="loadVideoOverview(${nextOff}, false)">Trang sau →</button>`;
}

function openVideoPlayer(sourceKey, idx) {
  let list = [];
  if (sourceKey === "overview") list = STATE.overviewVideos || [];
  else if (sourceKey === "gallery") list = STATE.galleryVideos || [];
  else if (sourceKey === "tpl_demos") list = (STATE.showcaseTpl?.demo_videos || []).map((d) => ({
    ...d,
    product_title: d.job_name || d.filename,
    template_id: STATE.showcaseTpl?.id || "",
    template_name: STATE.showcaseTpl?.name || "",
    date_str: d.created_at ? new Date(d.created_at * 1000).toLocaleString("vi-VN") : "",
  }));
  if (!list.length) return;
  STATE.cinemaList = list;
  STATE.cinemaIdx = Math.max(0, Math.min(list.length - 1, idx));
  renderCinemaCurrent();
  openModal("modal-video-player");
}

function renderCinemaCurrent() {
  const v = STATE.cinemaList[STATE.cinemaIdx];
  if (!v) return;
  const vidEl = document.getElementById("cinema-video-el");
  vidEl.src = `${fileUrl(v.path)}&t=${Date.now()}`;
  vidEl.play().catch(() => {});

  const tplOpts = STATE.videoTemplates.map((t) =>
    `<option value="${esc(t.id)}" ${t.id === v.template_id ? "selected" : ""}>#${esc(t.code)} — ${esc(t.name)}</option>`
  ).join("");
  const escapedPath = esc(v.path).replace(/\\/g, "\\\\");

  document.getElementById("cinema-inspector").innerHTML = `
    <div class="card-header" style="margin-bottom:4px">
      <div>
        <div class="flex-row" style="margin-bottom:4px">
          <span class="pill green mono">${esc(v.character_id || "KOC")}</span>
          ${v.version_tag ? `<span class="pill cyan mono">${esc(v.version_tag)}</span>` : ""}
          <span class="pill mono">${STATE.cinemaIdx + 1} / ${STATE.cinemaList.length}</span>
        </div>
        <h3 class="card-title">${esc(v.product_title || v.filename)}</h3>
      </div>
      <button class="btn btn-sm" onclick="closeVideoPlayer()">✕</button>
    </div>

    ${v.product_thumb ? `<div class="flex-row" style="background:#0c121d;border:1px solid var(--border);border-radius:9px;padding:8px">
      <img src="${fileUrl(v.product_thumb)}" style="width:52px;height:52px;object-fit:cover;border-radius:7px" />
      <div style="min-width:0;flex:1">
        <div style="font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(v.product_title)}</div>
        <div class="card-sub mono">${esc(v.product_id)} ${v.product_price ? "· " + esc(v.product_price) : ""}</div>
      </div>
    </div>` : ""}

    <div class="meta-kv-grid">
      <div class="meta-kv"><div class="meta-kv-k">Product ID</div><div class="meta-kv-v mono">${esc(v.product_id || "—")}</div></div>
      <div class="meta-kv"><div class="meta-kv-k">Template</div><div class="meta-kv-v">${esc(v.template_name || v.template_id || "—")}</div></div>
      <div class="meta-kv"><div class="meta-kv-k">Dung lượng</div><div class="meta-kv-v mono">${v.size_mb || 0} MB</div></div>
      <div class="meta-kv"><div class="meta-kv-k">Ngày tạo</div><div class="meta-kv-v">${esc(v.date_str || "—")}</div></div>
      <div class="meta-kv" style="grid-column:1/-1"><div class="meta-kv-k">Tên tệp MP4</div><div class="meta-kv-v mono" style="font-size:11.5px">${esc(v.rel_path || v.filename)}</div></div>
    </div>

    <div class="flex-row">
      <a class="btn btn-primary btn-sm" style="flex:1" href="${fileUrl(v.path)}" download>⬇ Tải Video MP4</a>
      ${v.product_id ? `<button class="btn btn-sm" onclick="copyText('${esc(v.product_id)}')">Copy SP ID</button>` : ""}
      <button class="btn btn-sm" onclick="copyText('${escapedPath}')">Copy Path</button>
    </div>

    <div class="flex-row">
      ${v.job_id ? `<button class="btn btn-cyan btn-sm" style="flex:1" onclick="closeVideoPlayer(); openJobDrawer('${esc(v.job_id)}')">⚡ Mở Chi Tiết Job &amp; Remux 2s</button>` : ""}
      ${v.product_id ? `<button class="btn btn-sm" onclick="closeVideoPlayer(); openCreateJobModal({product_id:'${esc(v.product_id)}', template_id:'${esc(v.template_id || "")}', character_id:'${esc(v.character_id || "")}'})">🎬 Tạo Bản Mới</button>` : ""}
    </div>

    <div class="card" style="background:#0c121d;padding:10px 12px">
      <label class="label">⭐ Gắn Video Này Làm Demo Cho Template</label>
      <div class="flex-row" style="flex-wrap:nowrap">
        <select class="select" id="cinema-demo-tpl" style="flex:1">${tplOpts}</select>
        <button class="btn btn-amber btn-sm" onclick="assignCinemaVideoAsDemo('${escapedPath}')">Gắn Demo</button>
      </div>
    </div>

    <div class="flex-row" style="justify-content:flex-end;margin-top:auto">
      <button class="btn btn-danger btn-sm" onclick="deleteFinalVideo('${escapedPath}', '${esc(v.filename)}', true)">🗑️ Xóa Video Này</button>
    </div>
  `;
}

function stepCinemaVideo(delta) {
  if (!STATE.cinemaList.length) return;
  STATE.cinemaIdx = (STATE.cinemaIdx + delta + STATE.cinemaList.length) % STATE.cinemaList.length;
  renderCinemaCurrent();
}

function closeVideoPlayer() {
  const vidEl = document.getElementById("cinema-video-el");
  if (vidEl) { vidEl.pause(); vidEl.removeAttribute("src"); vidEl.load(); }
  closeModal("modal-video-player");
}

async function assignCinemaVideoAsDemo(videoPath) {
  const tid = document.getElementById("cinema-demo-tpl")?.value;
  if (!tid) return;
  try {
    await api(`/api/v1/templates/video/${encodeURIComponent(tid)}/demo-select`, {
      method: "POST",
      body: JSON.stringify({ video_path: videoPath }),
    });
    toast(`✅ Đã gắn làm video demo cho template ${tid}!`);
    await loadCoreTemplates();
    if (STATE.currentTab === "templates") loadTemplateSubTab("video");
  } catch (e) { toast(e.message, "err"); }
}

async function deleteFinalVideo(pathStr, filename, fromCinema = false) {
  if (!confirm(`Xóa vĩnh viễn video ${filename} khỏi thư mục final_videos?`)) return;
  try {
    await api(`/api/v1/videos/file?path=${encodeURIComponent(pathStr)}`, { method: "DELETE" });
    toast(`Đã xóa ${filename}.`);
    if (fromCinema) closeVideoPlayer();
    await loadVideoOverview(STATE.videoPageOffset, false);
    await loadHealth();
  } catch (e) { toast(e.message, "err"); }
}

// ---------------- Rich Templates Grid & Showcase Modal ----------------
function setTplCatFilter(cat) {
  STATE.tplFilterCat = cat;
  loadTemplateSubTab("video");
}

function onTplSearchInput(q) {
  STATE.tplSearchQ = q;
  renderVideoTemplatesGrid();
}

function renderVideoTemplatesGrid() {
  const grid = document.getElementById("tpl-pro-grid");
  if (!grid) return;
  const q = (STATE.tplSearchQ || "").trim().toLowerCase();
  const list = STATE.videoTemplates.filter((t) => {
    if (STATE.tplFilterCat && (t.category || "Tổng hợp") !== STATE.tplFilterCat) return false;
    if (q) {
      const hay = `${t.code} ${t.id} ${t.name} ${t.subtitle || ""} ${t.description || ""} ${(t.tags || []).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  if (!list.length) {
    grid.innerHTML = `<div class="card empty-state" style="grid-column:1/-1">Không có Video Template nào khớp từ khóa.</div>`;
    return;
  }
  grid.innerHTML = list.map((t) => {
    const hasDemo = !!t.demo_video_path;
    const poster = hasDemo ? thumbUrl(t.demo_video_path) : "";
    const kocs = (t.preferred_character_keys || []).slice(0, 4).join(", ");
    const tags = (t.tags || []).slice(0, 3).map((tg) => `<span class="pill" style="font-size:10.5px">${esc(tg)}</span>`).join("");
    return `<div class="tpl-pro-card">
      <div class="tpl-demo-thumb" onclick="openTemplateShowcase('${esc(t.id)}', 'overview')" title="Bấm xem video demo &amp; chi tiết mẫu">
        ${hasDemo
          ? `<img src="${poster}" alt="Demo ${esc(t.name)}" loading="lazy" onerror="this.style.opacity='0'" />
             <div class="vid-poster-scrim"></div>
             <div class="vid-badge-tl"><span class="glass-tag ${t.demo_source === "custom" ? "emerald" : "cyan"}">${t.demo_source === "custom" ? "⭐ Demo Chuẩn" : "▶ Demo Thực Tế"}</span></div>
             <div class="vid-play-btn" style="width:42px;height:42px;font-size:16px">▶</div>
             <div class="vid-badge-bl"><span class="mono">${t.rendered_count || 0} video</span><span>${t.total_duration_sec}s</span></div>`
          : `<div class="tpl-demo-empty"><div style="font-size:24px">🎬</div><div>Chưa có video demo</div><span class="pill">Bấm để tải lên</span></div>`
        }
      </div>
      <div class="tpl-pro-body">
        <div class="flex-row" style="justify-content:space-between">
          <div class="flex-row" style="gap:5px">
            <span class="pill green mono">#${esc(t.code)}</span>
            ${t.badge ? `<span class="pill amber" style="font-size:10.5px">${esc(t.badge.slice(0, 26))}</span>` : ""}
          </div>
          <span class="pill cyan mono">${t.scenes_per_video}×${t.scene_duration_sec}s</span>
        </div>
        <h3 class="card-title" style="font-size:14px;cursor:pointer" onclick="openTemplateShowcase('${esc(t.id)}', 'overview')">${esc(t.name)}</h3>
        ${t.subtitle ? `<div style="font-size:11.5px;color:#7dd3fc;font-weight:500">${esc(t.subtitle.slice(0, 95))}</div>` : ""}
        <div class="tpl-pro-desc">${esc(t.description || `Danh mục: ${t.category} · ${t.continuity_mode} · Overlay: ${t.overlay_layout}`)}</div>
        <div class="tpl-spec-strip">
          <span class="pill" style="font-size:10.5px">${esc(t.category)}</span>
          ${t.playback_speed && t.playback_speed !== 1 ? `<span class="pill cyan mono" style="font-size:10.5px">${t.playback_speed}x</span>` : ""}
          ${t.voice_clone_unify ? `<span class="pill green" style="font-size:10.5px">🎙️ Seed-VC${t.voice_clone_cfg_rate ? " " + t.voice_clone_cfg_rate : ""}</span>` : ""}
          ${kocs ? `<span class="pill mono" style="font-size:10.5px">KOC: ${esc(kocs)}</span>` : ""}
          ${t.enable_comment_card ? `<span class="pill cyan" style="font-size:10.5px">💬 CMT Card</span>` : ""}
          ${t.enable_health_disclaimer ? `<span class="pill amber" style="font-size:10.5px">🩺 TPCN</span>` : ""}
          ${tags}
        </div>
        <div class="flex-row" style="margin-top:auto;padding-top:4px">
          <button class="btn btn-cyan btn-sm" style="flex:1" onclick="openTemplateShowcase('${esc(t.id)}', 'overview')">▶ Chi Tiết &amp; Demo</button>
          <button class="btn btn-primary btn-sm" onclick="openCreateJobModal({template_id:'${esc(t.id)}'})">🎬 Dùng Mẫu</button>
          <button class="btn btn-sm" onclick="openTemplateShowcase('${esc(t.id)}', 'docs')" title="Xem &amp; sửa quy tắc Markdown">📄 ${t.docs.length}</button>
        </div>
      </div>
    </div>`;
  }).join("");
}

async function openTemplateShowcase(tid, initialTab = "overview") {
  try {
    const d = await api(`/api/v1/templates/video/${encodeURIComponent(tid)}`);
    STATE.showcaseTpl = d;
    STATE.showcaseTab = initialTab;
    STATE.showcaseDemoIdx = 0;
    STATE.showcaseDocEditing = false;
    const docKeys = [...Object.keys(d.docs_content || {}), "template_config.json"];
    STATE.showcaseDocFile = docKeys[0] || "template_config.json";
    renderTemplateShowcase();
    openModal("modal-tpl-showcase");
  } catch (e) { toast(e.message, "err"); }
}

function closeTemplateShowcase() {
  const v = document.getElementById("tpl-demo-video-el");
  if (v) { v.pause(); v.removeAttribute("src"); v.load(); }
  closeModal("modal-tpl-showcase");
}

function selectShowcaseDemo(idx) {
  STATE.showcaseDemoIdx = idx;
  renderTemplateShowcase();
}

function switchShowcaseTab(tab) {
  STATE.showcaseTab = tab;
  STATE.showcaseDocEditing = false;
  renderTemplateShowcase();
}

function selectShowcaseDoc(fn) {
  STATE.showcaseDocFile = fn;
  STATE.showcaseDocEditing = false;
  renderTemplateShowcase();
}

function toggleShowcaseDocEdit(editing) {
  STATE.showcaseDocEditing = editing;
  renderTemplateShowcase();
}

async function saveShowcaseDoc() {
  const d = STATE.showcaseTpl;
  if (!d || !STATE.showcaseDocFile) return;
  const content = document.getElementById("sc-doc-textarea")?.value ?? "";
  try {
    await api(`/api/v1/templates/video/${encodeURIComponent(d.id)}/doc`, {
      method: "PUT",
      body: JSON.stringify({ filename: STATE.showcaseDocFile, content }),
    });
    if (STATE.showcaseDocFile === "template_config.json") d.config = JSON.parse(content);
    else d.docs_content[STATE.showcaseDocFile] = content;
    STATE.showcaseDocEditing = false;
    toast(`✅ Đã lưu ${STATE.showcaseDocFile}!`);
    renderTemplateShowcase();
  } catch (e) { toast(e.message, "err"); }
}

async function uploadTemplateDemoFile(inputEl) {
  const d = STATE.showcaseTpl;
  if (!d || !inputEl.files || !inputEl.files[0]) return;
  const fd = new FormData();
  fd.append("file", inputEl.files[0]);
  toast("⏳ Đang tải lên video demo cho template...");
  try {
    await api(`/api/v1/templates/video/${encodeURIComponent(d.id)}/demo-upload`, { method: "POST", body: fd });
    toast("✅ Đã tải lên video demo thành công!");
    await loadCoreTemplates();
    if (STATE.currentTab === "templates") renderVideoTemplatesGrid();
    await openTemplateShowcase(d.id, STATE.showcaseTab);
  } catch (e) { toast(e.message, "err"); }
}

async function clearTemplateCustomDemo() {
  const d = STATE.showcaseTpl;
  if (!d) return;
  await api(`/api/v1/templates/video/${encodeURIComponent(d.id)}/demo-video`, { method: "DELETE" });
  toast("Đã gỡ video demo tùy chỉnh (quay về tự động chọn từ video thực tế).");
  await loadCoreTemplates();
  if (STATE.currentTab === "templates") renderVideoTemplatesGrid();
  await openTemplateShowcase(d.id, STATE.showcaseTab);
}

function renderTemplateShowcase() {
  const d = STATE.showcaseTpl;
  if (!d) return;
  const demos = d.demo_videos || [];
  const curDemo = demos[STATE.showcaseDemoIdx] || demos[0] || null;

  const demoSwitcher = demos.length > 1
    ? `<div class="chip-row" style="margin-bottom:0">${demos.map((dm, i) =>
        `<button class="chip-btn ${i === STATE.showcaseDemoIdx ? "active" : ""}" onclick="selectShowcaseDemo(${i})">${dm.is_custom ? "⭐ Demo" : `Mẫu #${i + 1}`}${dm.character_id ? " · " + esc(dm.character_id) : ""}</button>`
      ).join("")}</div>`
    : "";

  const leftHtml = `
    <div class="tpl-showcase-left">
      <div class="flex-row" style="justify-content:space-between">
        <span class="pill green mono">#${esc(d.code)} · ${d.rendered_count || 0} video đã tạo</span>
        ${curDemo ? `<span class="pill cyan mono">${curDemo.size_mb} MB</span>` : ""}
      </div>
      <div class="tpl-showcase-player">
        ${curDemo
          ? `<video id="tpl-demo-video-el" controls playsinline preload="metadata" poster="${thumbUrl(curDemo.path)}" src="${fileUrl(curDemo.path)}"></video>`
          : `<div class="empty-state">🎬 Chưa có video demo<div class="card-sub" style="margin-top:6px">Tải lên file .mp4 mẫu bên dưới hoặc gắn từ Thư Viện Video</div></div>`
        }
      </div>
      ${curDemo ? `<div class="card-sub" style="line-height:1.45"><b>${esc(curDemo.job_name || curDemo.filename)}</b>${curDemo.product_id ? ` · SP <span class="mono">${esc(curDemo.product_id)}</span>` : ""}</div>` : ""}
      ${demoSwitcher}
      <div class="flex-row">
        <button class="btn btn-primary btn-sm" style="flex:1" onclick="closeTemplateShowcase(); openCreateJobModal({template_id:'${esc(d.id)}'})">🎬 Tạo Video Mẫu Này</button>
        <label class="btn btn-cyan btn-sm" style="cursor:pointer;margin:0">
          📤 Tải Demo
          <input type="file" accept="video/mp4,video/webm,video/quicktime" style="display:none" onchange="uploadTemplateDemoFile(this)" />
        </label>
      </div>
      ${curDemo && curDemo.is_custom ? `<button class="btn btn-sm" onclick="clearTemplateCustomDemo()">↺ Bỏ Demo Tùy Chỉnh</button>` : ""}
    </div>`;

  let rightBody = "";
  if (STATE.showcaseTab === "overview") {
    const kocs = (d.preferred_character_keys || []).join(", ") || "Tự do (nv1..nv9)";
    const hlHtml = (d.highlights || []).length
      ? `<div class="card" style="background:#0c121d"><div class="label">✨ Điểm Nổi Bật Của Mẫu</div><ul style="margin:6px 0 0;padding-left:18px;font-size:12.5px;color:#cbd5e1;line-height:1.55">${d.highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul></div>`
      : "";
    const aiCmd = d.ai_agent_command_example
      ? `<div class="card" style="background:#0c121d"><div class="flex-row" style="justify-content:space-between;margin-bottom:6px"><span class="label" style="margin:0">🤖 Lệnh mẫu cho AI Agent / Telegram</span><button class="btn btn-sm" onclick="copyText('${esc(d.ai_agent_command_example).replace(/'/g, "\\'")}')">Copy</button></div><div class="mono" style="font-size:12px;color:#6ee7b7">${esc(d.ai_agent_command_example)}</div></div>`
      : "";
    rightBody = `
      ${d.description ? `<div style="font-size:13px;line-height:1.6;color:#e2e8f0">${esc(d.description)}</div>` : ""}
      ${(d.tags || []).length ? `<div class="flex-row">${d.tags.map((tg) => `<span class="pill cyan">${esc(tg)}</span>`).join("")}</div>` : ""}
      <div class="meta-kv-grid">
        <div class="meta-kv"><div class="meta-kv-k">Cấu trúc &amp; Thời lượng</div><div class="meta-kv-v">${d.scenes_per_video} cảnh × ${d.scene_duration_sec}s (~${d.total_duration_sec}s)</div></div>
        <div class="meta-kv"><div class="meta-kv-k">Độ phân giải &amp; Tỷ lệ</div><div class="meta-kv-v">${esc(d.video_resolution)} (${esc(d.aspect_ratio)})</div></div>
        <div class="meta-kv"><div class="meta-kv-k">Chế độ nối cảnh</div><div class="meta-kv-v mono">${esc(d.continuity_mode)}</div></div>
        <div class="meta-kv"><div class="meta-kv-k">Tốc độ &amp; Cắt lặng</div><div class="meta-kv-v">${d.playback_speed}x · ${d.trim_scene_silence ? `Trim lặng (${d.max_internal_pause_sec ?? 0.3}s)` : "Giữ nguyên"}</div></div>
        <div class="meta-kv"><div class="meta-kv-k">Đồng nhất giọng (Seed-VC)</div><div class="meta-kv-v">${d.voice_clone_unify ? `✅ Bật (cfg ${d.voice_clone_cfg_rate ?? 0.6})` : "Chuẩn Rubberband / Muse"}</div></div>
        <div class="meta-kv"><div class="meta-kv-k">Bố cục Ảnh Góc &amp; Sub</div><div class="meta-kv-v">${esc(d.overlay_layout)} · ${d.has_subtitles ? esc(d.default_subtitle_id) : "Không sub"}</div></div>
        <div class="meta-kv"><div class="meta-kv-k">KOC khuyên dùng</div><div class="meta-kv-v mono">${esc(kocs)}</div></div>
        <div class="meta-kv"><div class="meta-kv-k">Sticker CMT / TPCN</div><div class="meta-kv-v">${d.enable_comment_card ? "💬 Có Comment Card" : "Không CMT"} · ${d.enable_health_disclaimer ? "🩺 Có Khuyến cáo" : "Không khuyến cáo"}</div></div>
      </div>
      ${hlHtml}
      ${aiCmd}
    `;
  } else if (STATE.showcaseTab === "scenes") {
    const scenesHtml = (d.scene_items || []).length
      ? d.scene_items.map((sc) => `
        <div class="scene-step-card">
          <div class="scene-step-title">${esc(sc.title)}</div>
          ${sc.purpose ? `<div class="scene-step-body">${esc(sc.purpose)}</div>` : ""}
          ${sc.camera ? `<div class="scene-step-cam">🎥 ${esc(sc.camera)}</div>` : ""}
        </div>`).join("")
      : `<div class="card-sub">Mẫu này định nghĩa kịch bản trực tiếp trong tệp <span class="mono">KICH_BAN.md</span> (xem tab Quy Tắc &amp; Prompt).</div>`;

    const wfHtml = (d.workflow_steps || []).length
      ? `<div class="label" style="margin-top:12px">⚙️ Quy Trình Sản Xuất (${d.workflow_steps.length} bước)</div>` +
        d.workflow_steps.map((w) => `
          <div class="scene-step-card cyan">
            <div class="scene-step-title">${esc(w.icon || "•")} ${esc(w.title || "")}</div>
            <div class="scene-step-body">${esc(w.detail || "")}</div>
          </div>`).join("")
      : "";

    const settingsList = (d.setting_modes || []).length ? d.setting_modes : (d.background_presets || []);
    const bgHtml = settingsList.length
      ? `<div class="label" style="margin-top:12px">🏠 Bối Cảnh Quay Chuẩn (${settingsList.length})</div>` +
        settingsList.map((b) => `
          <div class="card" style="background:#0c121d;padding:9px 12px;margin-bottom:6px">
            <div style="font-weight:600;font-size:12.5px;color:#34d399">${esc(b.name || b.style || b.id || "")}</div>
            <div class="card-sub" style="margin-top:3px">${esc(b.setting || b.setting_en || "")}</div>
          </div>`).join("")
      : "";

    const modesHtml = (d.script_mode_options || []).length
      ? `<div class="label" style="margin-top:12px">🎲 Các Biến Thể Kịch Bản (${d.script_mode_options.length})</div>
         <div class="flex-row">${d.script_mode_options.map((m) => `<span class="pill" style="font-size:11px">${esc(m.label || m.id)}</span>`).join("")}</div>`
      : "";

    rightBody = `<div class="label">🎬 Phân Bổ Từng Phân Cảnh</div>${scenesHtml}${wfHtml}${bgHtml}${modesHtml}`;
  } else if (STATE.showcaseTab === "docs") {
    const docKeys = [...Object.keys(d.docs_content || {}), "template_config.json"];
    const curVal = STATE.showcaseDocFile === "template_config.json"
      ? JSON.stringify(d.config || {}, null, 2)
      : (d.docs_content?.[STATE.showcaseDocFile] || "");
    const fTabs = docKeys.map((fn) =>
      `<button class="chip-btn ${fn === STATE.showcaseDocFile ? "active" : ""}" onclick="selectShowcaseDoc('${esc(fn)}')">${esc(fn)}</button>`
    ).join("");
    rightBody = `
      <div class="flex-row" style="justify-content:space-between">
        <div class="chip-row" style="margin-bottom:0">${fTabs}</div>
        <div class="flex-row">
          ${STATE.showcaseDocEditing
            ? `<button class="btn btn-sm" onclick="toggleShowcaseDocEdit(false)">Hủy</button>
               <button class="btn btn-primary btn-sm" onclick="saveShowcaseDoc()">💾 Lưu Thay Đổi</button>`
            : `<button class="btn btn-cyan btn-sm" onclick="toggleShowcaseDocEdit(true)">✏️ Chỉnh Sửa</button>`
          }
        </div>
      </div>
      ${STATE.showcaseDocEditing
        ? `<textarea class="textarea" id="sc-doc-textarea" rows="18">${esc(curVal)}</textarea>`
        : (STATE.showcaseDocFile.endsWith(".json")
          ? `<pre class="code-box" style="max-height:500px;overflow:auto">${esc(curVal)}</pre>`
          : `<div class="md-report" style="max-height:500px">${renderSimpleMarkdown(curVal)}</div>`)
      }`;
  } else if (STATE.showcaseTab === "videos") {
    rightBody = demos.length
      ? `<div class="vid-grid compact">${demos.map((dm, idx) => `
          <div class="vid-card">
            <div class="vid-poster" onclick="selectShowcaseDemo(${idx})">
              <img src="${thumbUrl(dm.path)}" loading="lazy" onerror="this.style.opacity='0'" />
              <div class="vid-poster-scrim"></div>
              <div class="vid-badge-tl"><span class="glass-tag ${dm.is_custom ? "emerald" : "cyan"}">${dm.is_custom ? "⭐ Demo" : esc(dm.character_id || "MP4")}</span></div>
              <div class="vid-badge-tr"><span class="glass-tag mono">${dm.size_mb} MB</span></div>
              <div class="vid-play-btn" style="width:40px;height:40px;font-size:15px">▶</div>
            </div>
            <div class="vid-body">
              <div class="vid-title">${esc(dm.job_name || dm.filename)}</div>
              <div class="flex-row">
                <button class="btn btn-primary btn-sm" style="flex:1" onclick="selectShowcaseDemo(${idx})">▶ Phát Bên Trái</button>
                <button class="btn btn-cyan btn-sm" onclick="openVideoPlayer('tpl_demos', ${idx})">⛶</button>
              </div>
            </div>
          </div>`).join("")}</div>`
      : `<div class="empty-state">Chưa có video nào được tạo từ mẫu này. Hãy bấm <b>Tạo Video Mẫu Này</b> hoặc <b>📤 Tải Demo</b> bên trái!</div>`;
  }

  const rightHtml = `
    <div class="tpl-showcase-right">
      <div class="card-header" style="margin-bottom:2px">
        <div>
          <h2 class="card-title" style="font-size:16.5px">#${esc(d.code)} — ${esc(d.name)}</h2>
          <div class="card-sub">${esc(d.subtitle || `Thư mục: templates/${d.folder}`)}</div>
        </div>
        <button class="btn btn-sm" onclick="closeTemplateShowcase()">✕</button>
      </div>
      <div class="subtabs" style="margin-bottom:4px">
        <button class="subtab ${STATE.showcaseTab === "overview" ? "active" : ""}" onclick="switchShowcaseTab('overview')">📋 Tổng Quan &amp; Thông Số</button>
        <button class="subtab ${STATE.showcaseTab === "scenes" ? "active" : ""}" onclick="switchShowcaseTab('scenes')">🎬 Cấu Trúc Cảnh &amp; Bối Cảnh</button>
        <button class="subtab ${STATE.showcaseTab === "docs" ? "active" : ""}" onclick="switchShowcaseTab('docs')">📖 Quy Tắc &amp; Prompt (${Object.keys(d.docs_content || {}).length})</button>
        <button class="subtab ${STATE.showcaseTab === "videos" ? "active" : ""}" onclick="switchShowcaseTab('videos')">🎥 Video Mẫu (${demos.length})</button>
      </div>
      ${rightBody}
    </div>`;

  document.getElementById("tpl-showcase-body").innerHTML = leftHtml + rightHtml;
}

window.addEventListener("keydown", (ev) => {
  const modalOpen = document.getElementById("modal-video-player")?.classList.contains("open");
  if (!modalOpen) return;
  if (ev.key === "Escape") closeVideoPlayer();
  else if (ev.key === "ArrowLeft") stepCinemaVideo(-1);
  else if (ev.key === "ArrowRight") stepCinemaVideo(1);
});

window.addEventListener("DOMContentLoaded", bootstrap);
