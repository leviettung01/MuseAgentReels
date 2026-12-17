/* Quản Lý Up Reels — 100% Browser Automation UI Controller */

const REELS = {
  subTab: "pages",
  status: null,
  pagesView: "selected", // "selected" | "all"
  pages: [],
  totalAll: 0,
  totalSelected: 0,
  videoFilter: "all",
  videos: [],
  selectedVideoPaths: new Set(),
  queue: [],
  batchPickedPageIds: new Set(),
  batchDrafts: {}, // video_path -> { caption, comment_text }
  lastScanPreview: null,
  scanPollTimer: null,
  viaProfiles: [],
  pollTimer: null,
  vidTimer: null,
  qTimer: null,
};

function initReelsTab() {
  loadReelsStatus();
  if (REELS.subTab === "pages") loadReelsPages();
  else if (REELS.subTab === "schedule") loadReelsVideos();
  else if (REELS.subTab === "queue") loadReelsQueue();
  else if (typeof loadFbSuiteSubTab === "function") loadFbSuiteSubTab(REELS.subTab);
  if (!REELS.pollTimer) {
    REELS.pollTimer = setInterval(() => {
      if (STATE.currentTab === "reels") {
        loadReelsStatus();
        if (REELS.subTab === "queue") loadReelsQueue(true);
      } else {
        loadReelsBadgeOnly();
      }
    }, 6000);
  }
}

const _FBS_GROUP_MAP = {
  pages: "pages",
  groups: "pages",
  studio: "publish",
  schedule: "publish",
  feed: "publish",
  queue: "queue",
  links: "links",
  analytics: "analytics",
  spy: "analytics",
  antiloc: "analytics",
  inbox: "inbox",
  vias: "vias",
};

function switchReelsSubTab(sub) {
  REELS.subTab = sub;
  const grp = _FBS_GROUP_MAP[sub] || sub;
  document.querySelectorAll("#reels-subtabs .fbs-nav-item").forEach((b) => b.classList.toggle("active", b.dataset.group === grp));
  document.querySelectorAll("#tab-reels .fbs-group").forEach((g) => g.classList.toggle("active", g.id === `fbs-grp-${grp}`));
  const grpEl = document.getElementById(`fbs-grp-${grp}`);
  if (grpEl) {
    grpEl.querySelectorAll(".fbs-seg-btn[data-sub]").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    grpEl.querySelectorAll(".reels-pane").forEach((p) => p.classList.toggle("active", p.id === `reels-pane-${sub}`));
  }
  if (sub === "pages") loadReelsPages();
  else if (sub === "studio") { if (typeof initReelsStudioPane === "function") initReelsStudioPane(); }
  else if (sub === "schedule") loadReelsVideos();
  else if (sub === "queue") loadReelsQueue();
  else if (typeof loadFbSuiteSubTab === "function") loadFbSuiteSubTab(sub);
}

async function loadReelsBadgeOnly() {
  try {
    const st = await api("/api/v1/reels/status");
    const b = document.getElementById("badge-reels");
    if (b) b.textContent = String((st.summary?.pending || 0) + (st.summary?.active || 0));
  } catch (_) {}
}

async function loadReelsStatus() {
  try {
    const st = await api("/api/v1/reels/status");
    REELS.status = st;
    const sum = st.summary || {};
    const b = document.getElementById("badge-reels");
    if (b) b.textContent = String((sum.pending || 0) + (sum.active || 0));

    const bar = document.getElementById("reels-clients-bar");
    if (bar) {
      const cls = st.clients || [];
      if (!cls.length) {
        bar.innerHTML = `<span class="reels-client-pill off" style="cursor:pointer" onclick="openReelsExtGuide()">⚪ Chưa có Chrome Extension kết nối — Bấm để cài</span>`;
      } else {
        bar.innerHTML = cls
          .map((c) => {
            const clsName = c.busy ? "busy" : "on";
            const ver = c.ext_version ? ` v${esc(c.ext_version)}` : "";
            const outdated = c.ext_version && _verLt(c.ext_version, "1.4.1") ? " ⚠" : "";
            const label = c.busy ? `🟡 ${esc(c.profile_name)} · Đang đăng ${esc(c.current_task_id)}` : `🟢 ${esc(c.profile_name)}${ver}${outdated}`;
            return `<span class="reels-client-pill ${clsName}" title="${outdated ? "Vào chrome://extensions bấm Reload để lên v1.4.0 (Page Scanner v2.0)" : ""}">${label}</span>`;
          })
          .join("");
      }
    }
    const prevBtn = document.getElementById("btn-rp-last-preview");
    const prevCnt = document.getElementById("rp-preview-cnt");
    if (prevBtn) {
      prevBtn.style.display = st.has_scan_preview ? "" : "none";
      if (prevCnt) prevCnt.textContent = String(st.scan_preview_count || 0);
    }
    _refreshScanProfilePicker(st.clients || []);
    if (st.scan_state && st.scan_state.running && !REELS.scanPollTimer) {
      _renderScanBanner(st.scan_state);
      _startScanProgressPoll(true);
    }

    const dot = document.getElementById("reels-sched-dot");
    const txt = document.getElementById("reels-sched-text");
    const btn = document.getElementById("btn-reels-toggle");
    const on = !!st.scheduler_enabled;
    if (dot) dot.className = "dot" + (on ? " live" : "");
    const nxtStr = sum.next_item ? ` · Kế tiếp: ${sum.next_item.scheduled_str}` : "";
    if (txt) txt.textContent = `${on ? "Đang chạy" : "Đang tắt"} · Đã đăng: ${sum.published || 0} · Chờ: ${sum.pending || 0}${nxtStr}`;
    if (btn) {
      btn.textContent = on ? "⏹ Dừng" : "▶ Bắt đầu";
      btn.className = on ? "btn btn-danger btn-sm" : "btn btn-primary btn-sm";
    }
    const subQ = document.getElementById("rs-sub-queue");
    if (subQ) subQ.textContent = `${sum.pending || 0} chờ · ${sum.published || 0} đã đăng · ${sum.failed || 0} lỗi`;
    const navQ = document.getElementById("rs-nav-queue");
    if (navQ) navQ.textContent = String((sum.pending || 0) + (sum.active || 0));
    const extBox = document.getElementById("reels-ext-path-box");
    if (extBox && st.extension_dir) extBox.textContent = st.extension_dir;
  } catch (err) {
    console.warn("loadReelsStatus:", err);
  }
}

async function toggleReelsScheduler() {
  const want = !(REELS.status && REELS.status.scheduler_enabled);
  try {
    await api("/api/v1/reels/scheduler", { method: "POST", body: JSON.stringify({ enabled: want }) });
    toast(want ? "Đã BẬT Local Scheduler Up Reels!" : "Đã DỪNG Local Scheduler.");
    await loadReelsStatus();
  } catch (e) {
    toast(e.message || "Lỗi bật/tắt scheduler", "err");
  }
}

function openReelsExtGuide() {
  loadReelsStatus();
  openModal("modal-reels-ext-guide");
}

async function openReelsExtFolder() {
  try {
    const r = await api("/api/v1/reels/extension/open-folder", { method: "POST" });
    toast(`Đã mở thư mục: ${r.path}`);
  } catch (e) {
    toast(e.message, "err");
  }
}

function openReelsSettingsModal() {
  const s = (REELS.status && REELS.status.settings) || {};
  document.getElementById("rs-cmin").value = s.cooldown_min_sec ?? 90;
  document.getElementById("rs-cmax").value = s.cooldown_max_sec ?? 180;
  document.getElementById("rs-jitter").value = s.jitter_max_sec ?? 60;
  document.getElementById("rs-dmin").value = s.comment_delay_min_sec ?? 15;
  document.getElementById("rs-dmax").value = s.comment_delay_max_sec ?? 40;
  document.getElementById("rs-dedupe").value = s.dedupe_scope || "page";
  const cd = document.getElementById("rs-custom-domain"); if (cd) cd.value = s.link_custom_domain || "";
  const ic = document.getElementById("rs-inbox-cap"); if (ic) ic.value = s.inbox_max_replies_per_page_day ?? 25;
  const gt = document.getElementById("rs-graph-token"); if (gt) { gt.value = ""; gt.placeholder = s.has_graph_read_token ? "Đã lưu token (để trống = giữ nguyên)" : "Để trống = dùng Extension đọc (an toàn)"; }
  const at = document.getElementById("rs-adlib-token"); if (at) { at.value = ""; at.placeholder = s.has_meta_ad_library_token ? "Đã lưu token (để trống = giữ nguyên)" : "Dùng để tìm quảng cáo đối thủ chạy lâu"; }
  const sa = document.getElementById("rs-shopee-aff-id"); if (sa) sa.value = s.shopee_affiliate_id || "";
  const si = document.getElementById("rs-shopee-app-id"); if (si) si.value = s.shopee_app_id || "";
  const ss = document.getElementById("rs-shopee-app-secret"); if (ss) { ss.value = ""; ss.placeholder = s.has_shopee_app_secret ? "Đã lưu Secret (trống = giữ nguyên)" : "Để trống = giữ nguyên"; }
  const sc = document.getElementById("rs-chocode-shopee-key"); if (sc) { sc.value = ""; sc.placeholder = s.has_chocode_shopee_key ? "Đã có ChoCode Key" : "Trống = dùng key TikTok"; }
  openModal("modal-reels-settings");
}

async function saveReelsSettings() {
  try {
    const body = {
      cooldown_min_sec: Number(document.getElementById("rs-cmin").value || 90),
      cooldown_max_sec: Number(document.getElementById("rs-cmax").value || 180),
      jitter_max_sec: Number(document.getElementById("rs-jitter").value || 60),
      comment_delay_min_sec: Number(document.getElementById("rs-dmin").value || 15),
      comment_delay_max_sec: Number(document.getElementById("rs-dmax").value || 40),
      dedupe_scope: document.getElementById("rs-dedupe").value,
      link_custom_domain: (document.getElementById("rs-custom-domain")?.value || "").trim(),
      inbox_max_replies_per_page_day: Number(document.getElementById("rs-inbox-cap")?.value || 25),
    };
    const gt = (document.getElementById("rs-graph-token")?.value || "").trim();
    if (gt) body.fb_graph_read_token = gt;
    const at = (document.getElementById("rs-adlib-token")?.value || "").trim();
    if (at) body.meta_ad_library_token = at;
    body.shopee_affiliate_id = (document.getElementById("rs-shopee-aff-id")?.value || "").trim();
    body.shopee_app_id = (document.getElementById("rs-shopee-app-id")?.value || "").trim();
    const ss = (document.getElementById("rs-shopee-app-secret")?.value || "").trim();
    if (ss) body.shopee_app_secret = ss;
    const sc = (document.getElementById("rs-chocode-shopee-key")?.value || "").trim();
    if (sc) body.chocode_shopee_api_key = sc;
    await api("/api/v1/reels/scheduler", { method: "POST", body: JSON.stringify(body) });
    toast("Đã lưu cài đặt nhịp đăng & API!");
    closeModal("modal-reels-settings");
    loadReelsStatus();
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---------------- SUB-TAB 1: PAGES ---------------- */
function setReelsPagesView(v) {
  REELS.pagesView = v;
  const map = { selected: "btn-rp-view-sel", paused: "btn-rp-view-paused", blocked: "btn-rp-view-blocked", all: "btn-rp-view-all" };
  Object.entries(map).forEach(([k, id]) => {
    const el = document.getElementById(id);
    if (el) el.className = "fbs-seg-btn" + (v === k ? " active" : "");
  });
  loadReelsPages();
}

async function _loadViaProfilesForScan() {
  try {
    const vr = await api("/api/v1/fb-vias");
    REELS.viaProfiles = vr.vias || [];
    _refreshScanProfilePicker((REELS.status && REELS.status.clients) || []);
  } catch (_) {}
}

function _refreshScanProfilePicker(clients) {
  const sel = document.getElementById("rp-scan-profile");
  if (!sel) return;
  const prev = sel.value;
  const opts = [];
  const seen = new Set();
  for (const c of clients || []) {
    const nm = c.profile_name || "VIA_01";
    seen.add(nm.toLowerCase());
    opts.push(`<option value="${esc(nm)}">🟢 ${esc(nm)} (Ext)</option>`);
  }
  for (const v of REELS.viaProfiles || []) {
    const nm = v.name || "";
    if (!nm || seen.has(nm.toLowerCase())) continue;
    const drv = v.driver === "extension" ? "Ext" : "CDP";
    opts.push(`<option value="${esc(nm)}">🖥️ ${esc(nm)} (${drv})</option>`);
  }
  if (!opts.length) opts.push(`<option value="">Chưa có Chrome</option>`);
  else opts.unshift(`<option value="">Tự động (Chrome)</option>`);
  sel.innerHTML = opts.join("");
  if (prev && Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
}

async function loadReelsPages() {
  if (!REELS.viaProfiles.length) _loadViaProfilesForScan();
  try {
    const v = REELS.pagesView || "selected";
    let qs = "status=all";
    if (v === "selected") qs = "status=active";
    else if (v === "paused") qs = "status=paused";
    else if (v === "blocked") qs = "status=blocked";
    const r = await api(`/api/v1/reels/pages?${qs}`);
    REELS.pages = r.pages || [];
    REELS.totalAll = r.total_all || 0;
    REELS.totalSelected = r.total_selected || 0;
    const cAll = document.getElementById("rp-cnt-all"); if (cAll) cAll.textContent = String(REELS.totalAll);
    const cSel = document.getElementById("rp-cnt-sel"); if (cSel) cSel.textContent = String(REELS.totalSelected);
    const cPau = document.getElementById("rp-cnt-paused"); if (cPau) cPau.textContent = String(r.total_paused || 0);
    const cBlk = document.getElementById("rp-cnt-blocked"); if (cBlk) cBlk.textContent = String(r.total_blocked || 0);
    document.getElementById("rs-sub-pages").textContent = `${REELS.totalSelected} đang bật · ${r.total_paused || 0} tạm tắt · ${r.total_blocked || 0} đã chặn`;
    const navP = document.getElementById("rs-nav-pages");
    if (navP) navP.textContent = String(REELS.totalSelected);
    renderReelsPagesTable();
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderReelsPagesTable() {
  const tb = document.getElementById("reels-pages-tbody");
  const q = (document.getElementById("rp-search")?.value || "").trim().toLowerCase();
  const rows = REELS.pages.filter((p) => !q || `${p.page_name} ${p.fb_page_id} ${p.mbs_asset_id} ${p.bm_id} ${p.bm_name} ${p.niche}`.toLowerCase().includes(q));
  if (!rows.length) {
    const emptyMsg = REELS.pagesView === "blocked"
      ? "Chưa có Fanpage nào bị chặn đăng vĩnh viễn."
      : "Chưa có Fanpage nào trong mục này. Bấm <b>🔍 Quét Page</b> ngay trên thanh công cụ hoặc chuyển sang <b>Tất cả</b>.";
    tb.innerHTML = `<tr><td colspan="10" class="muted" style="text-align:center;padding:28px">${emptyMsg}</td></tr>`;
    return;
  }
  tb.innerHTML = rows
    .map((p, idx) => {
      const slotsStr = (p.schedule_slots || []).join(", ");
      const isBlocked = String(p.status || "active").toLowerCase() === "blocked";
      const initials = (p.page_name || "P").trim().split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "P";
      const chips = [];
      if (isBlocked) chips.push(`<span class="fbs-id-chip err" title="Đã chặn vĩnh viễn — không bao giờ đăng">🚫 Đã chặn</span>`);
      if (p.fb_page_id) chips.push(`<span class="fbs-id-chip" title="Facebook Page/Profile ID">FB ${esc(p.fb_page_id)}</span>`);
      if (p.mbs_asset_id && p.mbs_asset_id !== p.fb_page_id) chips.push(`<span class="fbs-id-chip" title="MBS Asset ID">MBS ${esc(p.mbs_asset_id)}</span>`);
      else if (!p.fb_page_id) chips.push(`<span class="fbs-id-chip">MBS ${esc(p.mbs_asset_id || "—")}</span>`);
      if (p.bm_id || p.bm_name) chips.push(`<span class="fbs-id-chip bm" title="Business Manager">BM ${esc(p.bm_name || p.bm_id)}</span>`);
      if (p.has_instagram) chips.push(`<span class="fbs-id-chip ig" title="Gộp tài sản Instagram">IG</span>`);
      if (p.publish_verified === "verified") chips.push(`<span class="fbs-id-chip ok" title="Đã xác thực composer MBS">✓ Chuẩn</span>`);
      else if (p.publish_verified === "failed") chips.push(`<span class="fbs-id-chip err" title="Kiểm tra composer MBS báo lỗi">✗ Lỗi quyền</span>`);
      const blockBtn = isBlocked
        ? `<button class="btn btn-sm" style="padding:3px 5px;color:#6ee7b7" onclick="toggleBlockReelsPage('${esc(p.id)}',false)" title="Mở chặn để có thể bật lại Page này">🔓</button>`
        : `<button class="btn btn-sm" style="padding:3px 5px;color:#fbbf24" onclick="toggleBlockReelsPage('${esc(p.id)}',true)" title="Chặn vĩnh viễn — không bao giờ đăng trên Page này (kể cả khi quét lại)">🚫</button>`;
      return `<tr class="${isBlocked ? "fbs-row-blocked" : ""}">
        <td class="muted">${idx + 1}</td>
        <td style="text-align:center">
          <label class="fbs-switch" title="${isBlocked ? "Page đang bị chặn vĩnh viễn — bấm 🔓 để mở chặn trước" : (p.selected ? "Đang bật đăng — bấm để tạm tắt" : "Đang tạm tắt — bấm để bật đăng")}">
            <input type="checkbox" ${p.selected && !isBlocked ? "checked" : ""} ${isBlocked ? "disabled" : ""} onchange="patchReelsPage('${esc(p.id)}',{selected:this.checked})" />
            <span class="fbs-switch-slider"></span>
          </label>
        </td>
        <td>
          <div class="fbs-page-cell">
            <div class="fbs-avatar">${esc(initials)}</div>
            <div style="min-width:0">
              <div style="font-weight:600;color:#f8fafc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(p.page_name)}</div>
              <div class="fbs-id-chips">${chips.join("")}</div>
            </div>
          </div>
        </td>
        <td><input class="input" style="padding:4px 6px;font-size:12px" value="${esc(p.profile_name || "VIA_01")}" onchange="patchReelsPage('${esc(p.id)}',{profile_name:this.value})" ${isBlocked ? "disabled" : ""} /></td>
        <td>
          <select class="input" style="padding:4px 5px;font-size:11.5px" onchange="patchReelsPage('${esc(p.id)}',{publish_mode:this.value})" ${isBlocked ? "disabled" : ""}>
            <option value="mbs" ${p.publish_mode !== "fb_direct" ? "selected" : ""}>MBS (Khuyên dùng)</option>
            <option value="fb_direct" ${p.publish_mode === "fb_direct" ? "selected" : ""}>Trang FB trực tiếp</option>
          </select>
        </td>
        <td><input type="number" min="1" max="30" class="input" style="padding:4px 5px;font-size:12px" value="${p.daily_quota || 5}" onchange="patchReelsPage('${esc(p.id)}',{daily_quota:Number(this.value||5)})" ${isBlocked ? "disabled" : ""} /></td>
        <td><input class="input mono" style="padding:4px 6px;font-size:11.5px" value="${esc(slotsStr)}" onchange="patchReelsPage('${esc(p.id)}',{schedule_slots:this.value})" title="Các mốc giờ cách nhau bằng dấu phẩy" ${isBlocked ? "disabled" : ""} /></td>
        <td style="text-align:center"><input type="checkbox" ${p.mark_ai_generated ? "checked" : ""} onchange="patchReelsPage('${esc(p.id)}',{mark_ai_generated:this.checked})" ${isBlocked ? "disabled" : ""} /></td>
        <td>
          <div style="font-size:12px;color:${isBlocked ? "#f87171" : "#38bdf8"}">${isBlocked ? "Không đăng" : esc(p.next_free_slot_str || "—")}</div>
          <div class="muted" style="font-size:10.5px;white-space:nowrap">Hôm nay: ${p.posted_today || 0}/${p.daily_quota || 5} · Chờ: ${p.queued_count || 0}</div>
        </td>
        <td style="text-align:right;white-space:nowrap">
          <button class="btn btn-sm" style="padding:3px 5px" onclick="verifyReelsPage('${esc(p.id)}')" title="Kiểm tra quyền đăng thật (chỉ-đọc) trên MBS composer" ${isBlocked ? "disabled" : ""}>🩺</button>
          ${blockBtn}
          <button class="btn btn-sm" style="padding:3px 5px;color:#f87171" onclick="deleteReelsPage('${esc(p.id)}')" title="Xóa khỏi sổ">✕</button>
        </td>
      </tr>`;
    })
    .join("");
}

async function patchReelsPage(id, fields) {
  try {
    await api(`/api/v1/reels/pages/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(fields) });
    if ("selected" in fields || "schedule_slots" in fields || "daily_quota" in fields) loadReelsPages();
    else toast("Đã lưu cấu hình Page");
  } catch (e) {
    toast(e.message, "err");
  }
}

async function deleteReelsPage(id) {
  if (!confirm("Xóa Fanpage này khỏi danh sách?")) return;
  try {
    await api(`/api/v1/fb-pages/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast("Đã xóa Page");
    loadReelsPages();
  } catch (e) {
    toast(e.message, "err");
  }
}

function _verLt(a, b) {
  const pa = String(a || "0").split(".").map((n) => parseInt(n, 10) || 0);
  const pb = String(b || "0").split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    if ((pa[i] || 0) < (pb[i] || 0)) return true;
    if ((pa[i] || 0) > (pb[i] || 0)) return false;
  }
  return false;
}

async function toggleBlockReelsPage(id, block) {
  const p = REELS.pages.find((x) => x.id === id);
  const nm = p ? p.page_name : id;
  if (block) {
    if (!confirm(`Chặn vĩnh viễn '${nm}'?\n\n• Page này sẽ bị ẩn khỏi danh sách chọn đăng và KHÔNG BAO GIỜ tự đăng (kể cả khi quét lại hoặc AI Agent gọi).\n• Các bài đang chờ (pending) của Page này cũng sẽ bị hủy.`)) return;
  }
  try {
    const r = await api(`/api/v1/reels/pages/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(block ? { status: "blocked", selected: false, cancel_pending: true } : { status: "active", selected: false }),
    });
    if (block) {
      const extra = r.cancelled_pending ? ` (đã hủy ${r.cancelled_pending} bài đang chờ)` : "";
      toast(`🚫 Đã chặn vĩnh viễn '${nm}'${extra}.`);
    } else {
      toast(`🔓 Đã mở chặn '${nm}' (đang ở mục Tạm tắt — bạn bật công tắc nếu muốn đăng).`);
    }
    loadReelsPages();
  } catch (e) {
    toast(e.message, "err");
  }
}

function _renderScanBanner(st) {
  const ban = document.getElementById("rp-scan-banner");
  if (!ban || !st) return;
  if (!st.running && st.stage === "idle") { ban.style.display = "none"; return; }
  ban.style.display = "";
  ban.className = "fbs-scan-banner" + (st.stage === "error" ? " err" : (st.stage === "done" ? " done" : ""));
  const spin = document.getElementById("rp-scan-spin"); if (spin) spin.style.display = st.running ? "" : "none";
  const msg = document.getElementById("rp-scan-msg"); if (msg) msg.textContent = st.message || (st.running ? "Đang quét Fanpage..." : "Hoàn tất.");
  const elap = document.getElementById("rp-scan-elapsed"); if (elap) elap.textContent = st.running ? `${st.elapsed_sec || 0}s` : (st.stage === "done" ? "Xong" : "");
  const bar = document.getElementById("rp-scan-bar"); if (bar) bar.style.width = `${Math.max(5, Math.min(100, Number(st.percent || 10)))}%`;
  const cls = document.getElementById("rp-scan-close"); if (cls) cls.style.display = st.running ? "none" : "";
}

function _startScanProgressPoll(autoOpenPreview) {
  if (REELS.scanPollTimer) clearInterval(REELS.scanPollTimer);
  REELS.scanPollTimer = setInterval(async () => {
    try {
      const st = await api("/api/v1/reels/pages/scan-status");
      _renderScanBanner(st);
      if (!st.running) {
        clearInterval(REELS.scanPollTimer);
        REELS.scanPollTimer = null;
        if (autoOpenPreview && st.stage === "done" && st.has_preview) {
          openLastScanPreview();
          loadReelsStatus();
        }
      }
    } catch (_) {}
  }, 1000);
}

function _stopScanProgressPoll() {
  if (REELS.scanPollTimer) { clearInterval(REELS.scanPollTimer); REELS.scanPollTimer = null; }
}

async function scanReelsPagesFromChrome() {
  const pickedProf = (document.getElementById("rp-scan-profile")?.value || "").trim();
  const clients = (REELS.status && REELS.status.clients) || [];
  const hasCdpVia = (REELS.viaProfiles || []).some((v) => v.name && v.name.toLowerCase() === pickedProf.toLowerCase() && v.driver !== "extension");
  if (!hasCdpVia && !clients.length) {
    openReelsExtGuide();
    toast("Chưa có Chrome Extension nào kết nối — hãy mở Chrome hoặc chọn 1 Chrome sạch (CDP) trong danh sách!", "warn");
    return;
  }
  if (!hasCdpVia) {
    const cli = clients.find((c) => !pickedProf || c.profile_name.toLowerCase() === pickedProf.toLowerCase()) || clients[0];
    if (cli && cli.ext_version && _verLt(cli.ext_version, "1.4.0")) {
      const go = confirm(
        `Extension '${cli.profile_name}' đang ở bản cũ v${cli.ext_version}.\n` +
        `Hãy mở chrome://extensions bấm Reload lên v1.4.1 (Page Scanner v2.0 + báo tiến độ) trước khi quét!\n\n` +
        `Bạn vẫn muốn chạy thử quét (kết quả chỉ hiện xem trước, không tự lưu)?`
      );
      if (!go) return;
    }
  }
  const btn = document.getElementById("btn-rp-scan");
  if (btn) { btn.disabled = true; btn.textContent = "⏳ Đang quét..."; }
  _renderScanBanner({ running: true, stage: "starting", message: `Đang khởi động quét Fanpage trên '${pickedProf || "Chrome"}' (Bước 1/2: Facebook → Bước 2/2: MBS)...`, percent: 10, elapsed_sec: 0 });
  _startScanProgressPoll(false);
  try {
    const r = await api("/api/v1/reels/pages/scan", { method: "POST", body: JSON.stringify({ profile_name: pickedProf, commit: false }) });
    _stopScanProgressPoll();
    if (r.async) {
      _renderScanBanner({ running: true, stage: "scanning", message: r.message, percent: 45, elapsed_sec: 0 });
      _startScanProgressPoll(true);
      toast(r.message, "warn");
    } else if (r.preview) {
      const sm = r.preview.summary || {};
      _renderScanBanner({ running: false, stage: "done", message: `✅ Quét xong ${sm.total_candidates || 0} ứng viên (${sm.matched_both || 0} khớp 2 nguồn). Chọn Page bên dưới để xác nhận nhập.`, percent: 100 });
      REELS.lastScanPreview = r.preview;
      renderScanPreviewModal(r.preview);
      openModal("modal-reels-scan-preview");
      loadReelsStatus();
    } else if (r.error) {
      _renderScanBanner({ running: false, stage: "error", message: `❌ Lỗi quét Page: ${r.error}`, percent: 0 });
      toast(r.error, "err");
    } else {
      _renderScanBanner({ running: false, stage: "error", message: "Không nhận được dữ liệu xem trước từ trình duyệt.", percent: 0 });
    }
  } catch (e) {
    _stopScanProgressPoll();
    _renderScanBanner({ running: false, stage: "error", message: `❌ ${e.message}`, percent: 0 });
    toast(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🔍 Quét Page"; }
  }
}

async function openLastScanPreview() {
  try {
    const r = await api("/api/v1/reels/pages/scan-preview");
    if (!r.preview) return toast("Chưa có kết quả quét gần nhất nào.", "warn");
    REELS.lastScanPreview = r.preview;
    renderScanPreviewModal(r.preview);
    openModal("modal-reels-scan-preview");
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderScanPreviewModal(prev) {
  const sm = prev.summary || {};
  const sub = document.getElementById("rsp-subtitle");
  if (sub) {
    sub.textContent = `Profile: ${prev.profile_name || "VIA_01"} · Driver: ${prev.driver || "extension"} · Scanner v${prev.scanner_version || "2.0"} · Chỉ Page bạn tick mới được lưu.`;
  }
  const pills = document.getElementById("rsp-summary-pills");
  if (pills) {
    const singleCnt = (sm.single_your_pages || 0) + (sm.single_mbs || 0);
    pills.innerHTML = [
      `<span class="fbs-scan-pill">Tổng ứng viên: <b>${sm.total_candidates || 0}</b></span>`,
      `<span class="fbs-scan-pill ok">✅ Khớp 2 nguồn: <b>${sm.matched_both || 0}</b></span>`,
      singleCnt ? `<span class="fbs-scan-pill warn">⚠️ Khớp 1 nguồn (duyệt tay): <b>${singleCnt}</b></span>` : "",
      `<span class="fbs-scan-pill">Đã có trong sổ: <b>${sm.already_in_db || 0}</b></span>`,
      `<span class="fbs-scan-pill">Mới: <b>${sm.new_count || 0}</b></span>`,
      sm.missing_ids ? `<span class="fbs-scan-pill warn">Thiếu ID: <b>${sm.missing_ids}</b></span>` : "",
    ].filter(Boolean).join("");
  }
  const gbar = document.getElementById("rsp-groups-bar");
  const groups = prev.groups_summary || [];
  if (gbar) {
    if (!groups.length) {
      gbar.innerHTML = "";
    } else {
      gbar.innerHTML = `<span style="margin-right:4px">Nhóm MBS:</span>` + groups.map((g) => {
        const exp = g.expected_count ? `/${g.expected_count}` : "";
        const mismatch = g.expected_count > 0 && g.collected_count < g.expected_count;
        const kind = g.is_bm ? "BM" : "Cá nhân";
        return `<span class="fbs-id-chip ${mismatch ? "warn" : (g.is_bm ? "bm" : "ok")}">${kind}: ${esc(g.label)} (${g.collected_count}${exp})</span>`;
      }).join("");
    }
  }
  const wbox = document.getElementById("rsp-warnings");
  const warns = prev.warnings || [];
  if (wbox) {
    if (warns.length) {
      wbox.style.display = "";
      wbox.innerHTML = warns.map((w) => `<div>⚠️ ${esc(w)}</div>`).join("");
    } else {
      wbox.style.display = "none";
      wbox.innerHTML = "";
    }
  }
  const tb = document.getElementById("rsp-tbody");
  const cands = prev.candidates || [];
  if (!cands.length) {
    tb.innerHTML = `<tr><td colspan="6" class="fbs-empty">Không tìm thấy Fanpage hợp lệ nào. Kiểm tra xem Chrome đã đăng nhập Facebook/MBS chưa.</td></tr>`;
    updateScanPreviewCount();
    return;
  }
  tb.innerHTML = cands.map((c, idx) => {
    const disabled = c.missing_ids ? "disabled" : "";
    const checked = c.recommended && !c.missing_ids ? "checked" : "";
    const ids = [];
    if (c.fb_page_id) ids.push(`<span class="fbs-id-chip">FB ${esc(c.fb_page_id)}</span>`);
    if (c.mbs_asset_id) ids.push(`<span class="fbs-id-chip">MBS ${esc(c.mbs_asset_id)}</span>`);
    if (c.missing_ids) ids.push(`<span class="fbs-id-chip err">⚠️ Thiếu ID</span>`);
    const grpHtml = c.is_bm
      ? `<span class="fbs-id-chip bm">BM ${esc(c.bm_name || c.bm_id || "?")}</span>`
      : `<span class="fbs-id-chip">Cá nhân${c.account_owner ? ` · ${esc(c.account_owner)}` : ""}</span>`;
    let matchHtml = `<span class="fbs-id-chip warn">⚠️ Legacy</span>`;
    if (c.match_level === "both") matchHtml = `<span class="fbs-id-chip ok">✅ 2 nguồn</span>`;
    else if (c.match_level === "single_your_pages") matchHtml = `<span class="fbs-id-chip warn">⚠️ your_pages</span>`;
    else if (c.match_level === "single_mbs") matchHtml = `<span class="fbs-id-chip warn">⚠️ MBS only</span>`;
    const stHtml = c.is_blocked
      ? `<span class="fbs-id-chip err">🚫 Đã chặn</span>`
      : (c.already_in_db
        ? `<span class="fbs-id-chip">${c.existing_selected ? "Đang bật" : "Tạm tắt"}</span>`
        : `<span class="fbs-id-chip ok">Mới</span>`);
    const igHtml = c.has_instagram ? ` <span class="fbs-id-chip ig">IG</span>` : "";
    const linkHtml = c.page_url ? `<a href="${esc(c.page_url)}" target="_blank" rel="noopener" class="muted mono" style="font-size:10.5px;text-decoration:none">${esc(c.vanity_slug || c.page_url.replace(/^https?:\/\/(www\.)?/, ""))}</a>` : "";
    return `<tr>
      <td style="text-align:center"><input type="checkbox" class="rsp-chk" data-idx="${idx}" data-level="${esc(c.match_level)}" data-blocked="${c.is_blocked ? "1" : "0"}" ${checked} ${disabled} onchange="updateScanPreviewCount()" /></td>
      <td>
        <div style="font-weight:600;color:#f8fafc">${esc(c.page_name)}${igHtml}</div>
        ${linkHtml}
      </td>
      <td><div class="fbs-id-chips" style="margin-top:0">${ids.join("")}</div></td>
      <td>${grpHtml}</td>
      <td>${matchHtml}</td>
      <td style="text-align:right">${stHtml}</td>
    </tr>`;
  }).join("");
  updateScanPreviewCount();
}

function toggleScanPreviewAll(mode) {
  document.querySelectorAll("#rsp-tbody .rsp-chk").forEach((chk) => {
    if (chk.disabled) return;
    if (mode === "none") chk.checked = false;
    else if (mode === "all") chk.checked = chk.dataset.blocked !== "1";
    else if (mode === "both") chk.checked = chk.dataset.level === "both" && chk.dataset.blocked !== "1";
  });
  updateScanPreviewCount();
}

function updateScanPreviewCount() {
  const n = document.querySelectorAll("#rsp-tbody .rsp-chk:checked").length;
  const el = document.getElementById("rsp-checked-cnt");
  if (el) el.textContent = String(n);
  const btn = document.getElementById("btn-rsp-commit");
  if (btn) btn.disabled = n === 0;
}

async function commitScanPreview() {
  const prev = REELS.lastScanPreview;
  if (!prev || !prev.candidates) return;
  const picked = [];
  document.querySelectorAll("#rsp-tbody .rsp-chk:checked").forEach((chk) => {
    const idx = parseInt(chk.dataset.idx, 10);
    if (!Number.isNaN(idx) && prev.candidates[idx]) picked.push(prev.candidates[idx]);
  });
  if (!picked.length) return toast("Hãy tick ít nhất 1 Fanpage để nhập.", "warn");
  const selectNew = !!document.getElementById("rsp-select-new")?.checked;
  try {
    const r = await api("/api/v1/reels/pages/scan-commit", {
      method: "POST",
      body: JSON.stringify({ pages: picked, profile_name: prev.profile_name || "", select_new: selectNew }),
    });
    toast(`Đã nhập ${r.total_processed || 0} Fanpage (+${r.created || 0} mới)!`);
    closeModal("modal-reels-scan-preview");
    setReelsPagesView("all");
    loadReelsStatus();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function verifyReelsPage(id) {
  toast("Đang mở MBS composer (chỉ-đọc) để kiểm tra quyền đăng...", "ok");
  try {
    const r = await api(`/api/v1/reels/pages/${encodeURIComponent(id)}/verify`, { method: "POST", body: JSON.stringify({}) });
    if (r.ok) toast("✅ Xác thực thành công: Page mở được Reels & Feed composer chuẩn!");
    else toast(`⚠️ Composer báo lệch: ${(r.broken || []).join(", ")}`, "warn");
    loadReelsPages();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function clearUnselectedReelsPages() {
  if (!confirm("Xóa toàn bộ các Page đang Tạm tắt? (Các Page Đang bật và Đã chặn vĩnh viễn sẽ ĐƯỢC GIỮ NGUYÊN)")) return;
  try {
    const r = await api("/api/v1/reels/pages/clear-unselected", { method: "POST" });
    toast(`Đã xóa ${r.deleted} Page chưa chọn.`);
    loadReelsPages();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function submitReelsPagesImport() {
  const text = document.getElementById("rpi-text").value.trim();
  const profile_name = document.getElementById("rpi-profile").value.trim() || "VIA_01";
  if (!text) return toast("Chưa nhập dòng Page nào.", "warn");
  try {
    const r = await api("/api/v1/reels/pages/bulk", { method: "POST", body: JSON.stringify({ text, profile_name, selected: true }) });
    toast(`Đã lưu ${r.total_processed} Page (+${r.created} mới)!`);
    document.getElementById("rpi-text").value = "";
    closeModal("modal-reels-pages-import");
    loadReelsPages();
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---------------- SUB-TAB 2: SELECT & SCHEDULE ---------------- */
function setReelsVideoFilter(f) {
  REELS.videoFilter = f;
  document.querySelectorAll(".reels-kpi").forEach((c) => c.classList.toggle("active", c.dataset.rf === f));
  loadReelsVideos();
}

function debouncedLoadReelsVideos() {
  clearTimeout(REELS.vidTimer);
  REELS.vidTimer = setTimeout(loadReelsVideos, 260);
}

async function loadReelsVideos() {
  try {
    const q = encodeURIComponent(document.getElementById("rv-search")?.value || "");
    const r = await api(`/api/v1/reels/videos?filter_status=${REELS.videoFilter}&q=${q}&limit=120`);
    REELS.videos = r.videos || [];
    const c = r.counts || {};
    document.getElementById("rv-kpi-all").textContent = String(c.all || 0);
    document.getElementById("rv-kpi-unsched").textContent = String(c.unscheduled || 0);
    document.getElementById("rv-kpi-sched").textContent = String(c.scheduled || 0);
    document.getElementById("rv-kpi-done").textContent = String((c.published || 0) + (c.failed || 0));
    const subS = document.getElementById("rs-sub-schedule");
    if (subS) subS.textContent = `${c.unscheduled || 0} chưa lên lịch`;
    const navS = document.getElementById("rs-nav-schedule");
    if (navS) navS.textContent = String(c.unscheduled || 0);
    renderReelsVideoGrid();
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderReelsVideoGrid() {
  const grid = document.getElementById("reels-video-grid");
  document.getElementById("rv-sel-count").textContent = `Đã chọn: ${REELS.selectedVideoPaths.size} video`;
  if (!REELS.videos.length) {
    grid.innerHTML = `<div class="muted" style="grid-column:1/-1;text-align:center;padding:30px">Không có video nào khớp bộ lọc.</div>`;
    return;
  }
  const stLabels = { unscheduled: "Chưa lịch", scheduled: "Đã lịch", published: "Đã đăng", failed: "Lỗi" };
  grid.innerHTML = REELS.videos
    .map((v) => {
      const p = v.path;
      const sel = REELS.selectedVideoPaths.has(p);
      const qst = v.queue_status || "unscheduled";
      const thumb = v.thumb_url
        ? `<img src="${esc(v.thumb_url)}" loading="lazy" />`
        : `<video src="${esc(fileUrl(p))}#t=0.5" muted preload="metadata"></video>`;
      const dur = v.duration_sec ? `${Number(v.duration_sec).toFixed(1)}s` : "";
      const mb = v.size_mb ? `${v.size_mb} MB` : "";
      return `<div class="rv-card ${sel ? "selected" : ""}" onclick="toggleReelsVideoPick(${esc(JSON.stringify(p))})">
        <div class="rv-thumb-wrap">
          <input type="checkbox" class="rv-chk" ${sel ? "checked" : ""} onclick="event.stopPropagation();toggleReelsVideoPick(${esc(JSON.stringify(p))})" />
          ${thumb}
          <span class="rv-badge ${qst}">${stLabels[qst] || qst}</span>
          ${dur ? `<span class="rv-dur">${dur}</span>` : ""}
        </div>
        <div class="rv-meta">
          <div class="rv-name" title="${esc(v.filename)}">${esc(v.filename)}</div>
          <div class="rv-sub">${esc(v.character || "nv0")} · ${mb}</div>
        </div>
      </div>`;
    })
    .join("");
}

function toggleReelsVideoPick(p) {
  if (REELS.selectedVideoPaths.has(p)) REELS.selectedVideoPaths.delete(p);
  else REELS.selectedVideoPaths.add(p);
  renderReelsVideoGrid();
}
function toggleSelectAllReelsVideos() {
  REELS.videos.forEach((v) => REELS.selectedVideoPaths.add(v.path));
  renderReelsVideoGrid();
}
function clearReelsVideoSelection() {
  REELS.selectedVideoPaths.clear();
  renderReelsVideoGrid();
}

/* ---------------- BATCH SCHEDULE MODAL ---------------- */
async function openReelsBatchModal() {
  if (!REELS.selectedVideoPaths.size) return toast("Hãy tick chọn ít nhất 1 video trước.", "warn");
  const r = await api("/api/v1/reels/pages?selected=1");
  const selPages = r.pages || [];
  if (!selPages.length) {
    toast("Chưa có Page nào ở mục 'Page đã chọn'. Hãy vào tab 1 thêm Page trước!", "warn");
    switchReelsSubTab("pages");
    return;
  }
  REELS._batchPages = selPages;
  if (!REELS.batchPickedPageIds.size) REELS.batchPickedPageIds.add(selPages[0].id);
  else {
    const valid = new Set(selPages.map((p) => p.id));
    REELS.batchPickedPageIds = new Set([...REELS.batchPickedPageIds].filter((id) => valid.has(id)));
    if (!REELS.batchPickedPageIds.size) REELS.batchPickedPageIds.add(selPages[0].id);
  }
  renderBatchPageCards();
  openModal("modal-reels-batch");
  await refreshReelsBatchPreview();
}

function renderBatchPageCards() {
  const box = document.getElementById("rb-page-cards");
  box.innerHTML = (REELS._batchPages || [])
    .map((p) => {
      const picked = REELS.batchPickedPageIds.has(p.id);
      return `<div class="rp-pick-card ${picked ? "picked" : ""}" onclick="toggleBatchPage('${esc(p.id)}')">
        <input type="checkbox" ${picked ? "checked" : ""} onclick="event.stopPropagation();toggleBatchPage('${esc(p.id)}')" style="margin-top:3px" />
        <div style="min-width:0">
          <div style="font-weight:700;font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(p.page_name)}</div>
          <div class="muted" style="font-size:11px">${esc(p.profile_name || "VIA_01")} · ${p.daily_quota || 5}/ngày</div>
          <div style="font-size:11px;color:#38bdf8">Slot kế: ${esc(p.next_free_slot_str || "—")}</div>
        </div>
      </div>`;
    })
    .join("");
}

function toggleBatchPage(id) {
  if (REELS.batchPickedPageIds.has(id)) REELS.batchPickedPageIds.delete(id);
  else REELS.batchPickedPageIds.add(id);
  renderBatchPageCards();
  refreshReelsBatchPreview();
}

function buildBatchVideosPayload() {
  const gCap = document.getElementById("rb-global-cap")?.value || "";
  const gCmt = document.getElementById("rb-global-cmt")?.value || "";
  return [...REELS.selectedVideoPaths].map((vp) => {
    const d = REELS.batchDrafts[vp] || {};
    return {
      video_path: vp,
      caption: d.caption !== undefined ? d.caption : gCap,
      comment_text: d.comment_text !== undefined ? d.comment_text : gCmt,
    };
  });
}

function applyGlobalBatchField(field, val) {
  document.querySelectorAll(`[data-rbf="${field}"]`).forEach((inp) => {
    if (!inp.dataset.touched) {
      inp.value = val;
      const vp = inp.dataset.vp;
      REELS.batchDrafts[vp] = REELS.batchDrafts[vp] || {};
      REELS.batchDrafts[vp][field] = val;
    }
  });
}

function updateBatchDraft(vp, field, inp) {
  inp.dataset.touched = "1";
  REELS.batchDrafts[vp] = REELS.batchDrafts[vp] || {};
  REELS.batchDrafts[vp][field] = inp.value;
}

async function refreshReelsBatchPreview() {
  const list = document.getElementById("rb-preview-list");
  if (!REELS.batchPickedPageIds.size) {
    document.getElementById("rb-preview-cnt").textContent = "0";
    document.getElementById("rb-skip-cnt").textContent = "0";
    list.innerHTML = `<div class="muted" style="padding:12px;text-align:center">Hãy chọn ít nhất 1 Fanpage đích.</div>`;
    return;
  }
  try {
    const r = await api("/api/v1/reels/queue/preview", {
      method: "POST",
      body: JSON.stringify({
        videos: buildBatchVideosPayload(),
        page_ids: [...REELS.batchPickedPageIds],
        mode: document.getElementById("rb-mode").value,
        dedupe_scope: document.getElementById("rb-dedupe").value,
      }),
    });
    document.getElementById("rb-preview-cnt").textContent = String(r.count || 0);
    document.getElementById("rb-skip-cnt").textContent = String(r.skipped_count || 0);
    if (!r.items.length) {
      list.innerHTML = `<div class="muted" style="padding:12px;text-align:center">Tất cả video đều bị bỏ qua do trùng lặp.</div>`;
      return;
    }
    list.innerHTML = r.items
      .map((it) => `<div class="rb-row">
        <div style="min-width:0">
          <div style="font-size:11.5px;font-weight:700;color:#38bdf8">${esc(it.scheduled_str)}</div>
          <div style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.page_name)}</div>
          <div class="mono muted" style="font-size:10.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.video_filename)}</div>
        </div>
        <input class="input" style="padding:5px 7px;font-size:12px" placeholder="Tiêu đề / caption..." data-rbf="caption" data-vp="${esc(it.video_path)}" value="${esc(it.caption || "")}" oninput="updateBatchDraft(${esc(JSON.stringify(it.video_path))},'caption',this)" />
        <input class="input" style="padding:5px 7px;font-size:12px" placeholder="Comment link Affiliate..." data-rbf="comment_text" data-vp="${esc(it.video_path)}" value="${esc(it.comment_text || "")}" oninput="updateBatchDraft(${esc(JSON.stringify(it.video_path))},'comment_text',this)" />
      </div>`)
      .join("");
  } catch (e) {
    list.innerHTML = `<div style="color:#f87171;padding:10px">${esc(e.message)}</div>`;
  }
}

async function commitReelsBatch() {
  if (!REELS.batchPickedPageIds.size) return toast("Chọn ít nhất 1 Page đích.", "warn");
  try {
    const r = await api("/api/v1/reels/queue/batch", {
      method: "POST",
      body: JSON.stringify({
        videos: buildBatchVideosPayload(),
        page_ids: [...REELS.batchPickedPageIds],
        mode: document.getElementById("rb-mode").value,
        dedupe_scope: document.getElementById("rb-dedupe").value,
      }),
    });
    toast(`Đã xếp lịch ${r.count} Reels thành công! (bỏ qua ${r.skipped_count} trùng)`);
    REELS.selectedVideoPaths.clear();
    closeModal("modal-reels-batch");
    loadReelsStatus();
    switchReelsSubTab("queue");
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---------------- SUB-TAB 3: QUEUE TABLE ---------------- */
function debouncedLoadReelsQueue() {
  clearTimeout(REELS.qTimer);
  REELS.qTimer = setTimeout(() => loadReelsQueue(), 260);
}

async function loadReelsQueue(silent = false) {
  try {
    const st = document.getElementById("rq-filter-status")?.value || "all";
    const q = encodeURIComponent(document.getElementById("rq-search")?.value || "");
    const r = await api(`/api/v1/reels/queue?status=${st}&q=${q}&limit=500`);
    REELS.queue = r.items || [];
    document.getElementById("rq-total-title").textContent = String(REELS.queue.length);
    renderReelsQueueTable();
  } catch (e) {
    if (!silent) toast(e.message, "err");
  }
}

function renderReelsQueueTable() {
  const tb = document.getElementById("reels-queue-tbody");
  if (!REELS.queue.length) {
    tb.innerHTML = `<tr><td colspan="10" class="muted" style="text-align:center;padding:26px">Hàng đợi trống.</td></tr>`;
    return;
  }
  const labels = {
    pending: "Chờ đăng",
    dispatching: "Đang mở Page",
    uploading: "Đang upload",
    commenting: "Đang comment",
    published: "Đã đăng",
    failed: "Lỗi",
    cancelled: "Đã hủy",
  };
  tb.innerHTML = REELS.queue
    .map((it, idx) => {
      const linkCell = it.post_url
        ? `<a href="${esc(it.post_url)}" target="_blank" style="color:#38bdf8;font-size:11.5px;word-break:break-all">↗ Mở Reel</a>`
        : `<span class="muted">—</span>`;
      const isBusy = ["dispatching", "uploading", "commenting"].includes(it.status);
      const isDone = it.status === "published";
      const actBtns = isDone
        ? `<button class="btn btn-sm" style="color:#f87171" onclick="deleteReelsQueueItem('${esc(it.id)}')">✕</button>`
        : `
          <button class="btn btn-sm" ${isBusy ? "disabled" : ""} onclick="dispatchReelsNow('${esc(it.id)}', true)" title="Chạy thử tới trước nút Đăng">🧪 Test</button>
          <button class="btn btn-cyan btn-sm" ${isBusy ? "disabled" : ""} onclick="dispatchReelsNow('${esc(it.id)}', false)" title="Đăng ngay qua Chrome Extension">Đăng</button>
          ${it.status === "failed" ? `<button class="btn btn-sm" onclick="retryReelsQueueItem('${esc(it.id)}')">↻</button>` : ""}
          <button class="btn btn-sm" style="color:#f87171" onclick="deleteReelsQueueItem('${esc(it.id)}')">✕</button>
        `;
      return `<tr>
        <td class="muted">${idx + 1}</td>
        <td>
          <div style="font-weight:700">${esc(it.page_name)}</div>
          <div class="muted" style="font-size:10.5px">${esc((it.content_type || "reel").toUpperCase())} · ${it.publish_mode === "fb_direct" ? "FB Direct" : "MBS"} ${it.mark_ai_generated ? "· Nhãn AI" : ""} ${it.post_verified ? "· ✓" : ""}</div>
        </td>
        <td class="mono" style="font-size:11.5px">${esc(it.profile_name || "VIA_01")}</td>
        <td class="mono" style="font-size:11.5px">${esc(it.scheduled_str || "")}</td>
        <td class="mono" style="font-size:11px;max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(it.video_filename)}">${esc(it.video_filename)}</td>
        <td>
          <span class="rq-st ${it.status}">${labels[it.status] || it.status}</span>
          <div class="muted" style="font-size:10.5px;margin-top:2px" title="${esc(it.error || it.stage_msg || "")}">${esc((it.error || it.stage_msg || "").slice(0, 60))}</div>
        </td>
        <td style="max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(it.caption || "")}">${esc(it.caption || "—")}</td>
        <td>${linkCell}</td>
        <td style="max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(it.comment_text || "")}">${esc(it.comment_text || "—")}</td>
        <td style="text-align:right;white-space:nowrap">${actBtns}</td>
      </tr>`;
    })
    .join("");
}

async function dispatchReelsNow(qid, dryRun) {
  if (!REELS.status || !REELS.status.clients_online) {
    openReelsExtGuide();
    return toast("Chưa có Chrome Extension nào kết nối!", "warn");
  }
  try {
    const r = await api(`/api/v1/reels/queue/${encodeURIComponent(qid)}/dispatch-now`, {
      method: "POST",
      body: JSON.stringify({ dry_run: !!dryRun }),
    });
    toast(dryRun ? `Đang chạy thử DRY-RUN trên ${r.profile_name}...` : `Đã gửi lệnh đăng ngay sang ${r.profile_name}!`);
    loadReelsStatus();
    loadReelsQueue();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function retryReelsQueueItem(qid) {
  try {
    await api(`/api/v1/reels/queue/${encodeURIComponent(qid)}/retry`, { method: "POST" });
    toast("Đã đưa bài về hàng chờ thử lại!");
    loadReelsQueue();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function deleteReelsQueueItem(qid) {
  try {
    await api(`/api/v1/reels/queue/${encodeURIComponent(qid)}`, { method: "DELETE" });
    toast("Đã xóa khỏi hàng đợi.");
    loadReelsStatus();
    loadReelsQueue();
  } catch (e) {
    toast(e.message, "err");
  }
}

// Auto-open #reels tab when launched from Chrome Extension popup
window.addEventListener("load", () => {
  if (location.hash === "#reels" && typeof switchTab === "function") {
    setTimeout(() => switchTab("reels"), 350);
  }
  setTimeout(() => loadReelsBadgeOnly(), 1200);
});
