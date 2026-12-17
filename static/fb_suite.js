/* RFC v3 Suite UI Controller: Feed/Album, Link Engine, Analytics & Spy/Anti-LOC, Inbox & Groups */
const SUITE = {
  feedMedia: [],
  pages: [],
  links: [],
  lastOriginality: null,
};

async function _suiteEnsurePages() {
  try {
    const r = await api("/api/v1/reels/pages?status=not_blocked");
    SUITE.pages = r.pages || [];
  } catch (_) {}
  const opts = SUITE.pages.map((p) => `<option value="${esc(p.id)}">${esc(p.page_name)}</option>`).join("");
  for (const id of ["an-sync-page", "ib-page"]) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = opts || `<option value="">(Chưa có Page)</option>`;
  }
  for (const id of ["lk-page", "grp-page", "sp-page"]) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = `<option value="">— Chọn Page (tùy chọn) —</option>` + opts;
  }
  const fpList = document.getElementById("fp-pages-list");
  if (fpList) {
    fpList.innerHTML = SUITE.pages.map((p) => `
      <label class="rp-pick-card" style="padding:6px 8px">
        <input type="checkbox" class="fp-page-chk" value="${esc(p.id)}" ${p.selected ? "checked" : ""} />
        <span style="font-size:12px">${esc(p.page_name)}</span>
      </label>`).join("") || `<div class="muted">Chưa có Fanpage (hoặc tất cả đang bị chặn).</div>`;
  }
}

async function loadFbSuiteSubTab(sub) {
  await _suiteEnsurePages();
  if (sub === "feed") await loadLinksUi(true);
  if (sub === "groups") await loadGroupsUi();
  if (sub === "links") await loadLinksUi(false);
  if (sub === "analytics" || sub === "antiloc") await loadAnalyticsAndSpy();
  if (sub === "spy") await loadFbSpyPostsUi();
  if (sub === "inbox") await loadInboxUi();
  if (sub === "vias") await loadViasAndProxiesUi();
}

async function runSelectorHealthCheck() {
  toast("Đang kiểm tra selector trên MBS Reels & Feed composer...");
  try {
    const r = await api("/api/v1/reels/selector-health", { method: "POST", body: JSON.stringify({}) });
    if (r.ok) {
      toast("✅ Tất cả selector Reels & Feed composer đều khớp!");
    } else {
      toast(`⚠️ Phát hiện selector lệch: ${(r.broken || []).join(", ")} (đã báo Agent Bridge)`, "err");
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

async function runTelegramSuiteReport(sendNow) {
  try {
    const r = await api("/api/v1/analytics/telegram-report", { method: "POST", body: JSON.stringify({ days: 7, send: !!sendNow }) });
    if (!sendNow) {
      const okSend = confirm(r.report + "\n\nBấm OK để gửi báo cáo này qua Telegram Bot ngay?");
      if (okSend) await runTelegramSuiteReport(true);
    } else if (r.sent) {
      toast("Đã gửi báo cáo qua Telegram!");
    } else {
      toast(r.error || "Chưa gửi được Telegram.", "warn");
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---------------- SUB-TAB 4: FEED / ALBUM ---------------- */
async function uploadFeedMediaFiles(inp) {
  if (!inp.files || !inp.files.length) return;
  const fd = new FormData();
  for (const f of inp.files) fd.append("files", f);
  try {
    const r = await api("/api/v1/reels/upload-media", { method: "POST", body: fd });
    SUITE.feedMedia.push(...(r.files || []));
    renderFeedMediaChips();
    toast(`Đã tải ${r.files.length} tệp media!`);
  } catch (e) {
    toast(e.message, "err");
  }
  inp.value = "";
}

function renderFeedMediaChips() {
  const wrap = document.getElementById("fp-media-chips");
  if (!wrap) return;
  wrap.innerHTML = SUITE.feedMedia.map((f, i) =>
    `<span class="suite-tag">${esc(f.filename)} <a href="#" style="color:#f87171;margin-left:4px" onclick="event.preventDefault();SUITE.feedMedia.splice(${i},1);renderFeedMediaChips()">✕</a></span>`
  ).join("");
}

async function submitFeedPost(dryRunNow) {
  const pageIds = Array.from(document.querySelectorAll(".fp-page-chk:checked")).map((c) => c.value);
  if (!pageIds.length) return toast("Chọn ít nhất 1 Fanpage đích.", "warn");
  const ctype = document.getElementById("fp-type").value;
  const caption = document.getElementById("fp-caption").value.trim();
  const comment = document.getElementById("fp-comment").value.trim();
  const linkId = document.getElementById("fp-link-id").value;
  const aiLabel = document.getElementById("fp-ai-label").checked;
  try {
    const r = await api("/api/v1/reels/queue/feed-post", {
      method: "POST",
      body: JSON.stringify({
        content_type: ctype,
        page_ids: pageIds,
        media_paths: SUITE.feedMedia.map((x) => x.path),
        caption,
        comment_text: comment,
        tracking_link_id: linkId,
        mark_ai_generated: aiLabel,
      }),
    });
    toast(`Đã xếp lịch ${r.count} bài ${ctype}!`);
    SUITE.feedMedia = [];
    renderFeedMediaChips();
    if (dryRunNow && r.items && r.items.length) {
      await dispatchReelsNow(r.items[0].id, true);
    }
    switchReelsSubTab("queue");
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---------------- SUB-TAB 5: LINK ENGINE ---------------- */
async function loadLinksUi(dropdownOnly = false) {
  try {
    const r = await api("/api/v1/links?limit=200");
    SUITE.links = r.links || [];
    const s = r.summary || {};
    const sub = document.getElementById("rs-sub-links");
    if (sub) sub.textContent = `${s.total || 0} link · ${s.clicks || 0} click`;
    const navL = document.getElementById("rs-nav-links");
    if (navL) navL.textContent = String(s.total || 0);
    const fpSel = document.getElementById("fp-link-id");
    if (fpSel) {
      fpSel.innerHTML = `<option value="">— Không gắn —</option>` + SUITE.links.map((l) => `<option value="${esc(l.id)}">${esc(l.title)} (${esc(l.slug)})</option>`).join("");
    }
    if (dropdownOnly) return;
    const set = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = String(v); };
    set("lk-k-total", s.total || 0);
    set("lk-k-clicks", (s.clicks || 0).toLocaleString());
    set("lk-k-orders", `${s.orders || 0} (${s.cvr_pct || 0}%)`);
    set("lk-k-rev", `${Math.round(s.revenue || 0).toLocaleString()} · ${s.dead || 0}/${s.oos || 0}`);
    const tb = document.getElementById("lk-tbody");
    if (!tb) return;
    tb.innerHTML = SUITE.links.map((l) => {
      const hCls = l.health_status === "ok" ? "ok" : (l.health_status === "dead" ? "bad" : (l.health_status === "oos" ? "warn" : ""));
      return `<tr>
        <td>
          <div style="font-weight:700">${esc(l.title)}</div>
          <div class="mono" style="font-size:11px"><a href="${esc(l.short_url)}" target="_blank">${esc(l.short_url)}</a> <button class="btn btn-sm" style="padding:1px 6px;font-size:10px" onclick="copyText(${esc(JSON.stringify(l.short_url))})">Copy</button></div>
        </td>
        <td class="mono" style="font-size:11px">${esc(l.platform)}<br>${esc(l.sub_id)}</td>
        <td>${l.clicks}</td>
        <td>${l.orders}</td>
        <td>${Math.round(l.revenue || 0).toLocaleString()}</td>
        <td><span class="suite-tag ${hCls}">${esc(l.health_status)} ${l.http_status ? `(${l.http_status})` : ""}</span></td>
        <td><button class="btn btn-sm" style="color:#f87171" onclick="deleteTrackingLink('${esc(l.id)}')">✕</button></td>
      </tr>`;
    }).join("") || `<tr><td colspan="7" class="muted" style="text-align:center;padding:18px">Chưa có link nào.</td></tr>`;
  } catch (e) {
    if (!dropdownOnly) toast(e.message, "err");
  }
}

async function createTrackingLink() {
  const url = document.getElementById("lk-url").value.trim();
  if (!url) return toast("Nhập link đích trước.", "warn");
  try {
    const r = await api("/api/v1/links", {
      method: "POST",
      body: JSON.stringify({
        target_url: url,
        title: document.getElementById("lk-title").value.trim(),
        page_id: document.getElementById("lk-page").value,
        slug: document.getElementById("lk-slug").value.trim(),
        sub_id: document.getElementById("lk-sub").value.trim(),
      }),
    });
    document.getElementById("lk-url").value = "";
    document.getElementById("lk-title").value = "";
    document.getElementById("lk-slug").value = "";
    document.getElementById("lk-sub").value = "";
    toast(`Đã tạo: ${r.link.short_url}`);
    loadLinksUi(false);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function deleteTrackingLink(id) {
  await api(`/api/v1/links/${encodeURIComponent(id)}`, { method: "DELETE" });
  loadLinksUi(false);
}

async function checkAllLinksHealth() {
  toast("Đang ping kiểm tra các link...");
  try {
    const r = await api("/api/v1/links/check-health", { method: "POST", body: JSON.stringify({}) });
    toast(`Xong: ${r.counts.ok} OK · ${r.counts.dead} DEAD · ${r.counts.oos} hết hàng`);
    loadLinksUi(false);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function importLinksCsv() {
  const csv_text = document.getElementById("lk-csv-text").value;
  try {
    const r = await api("/api/v1/links/import-csv", { method: "POST", body: JSON.stringify({ csv_text }) });
    toast(`Khớp ${r.matched} dòng (+${r.added_orders} đơn, +${Math.round(r.added_revenue).toLocaleString()}). Bỏ qua ${r.unmatched}.`);
    document.getElementById("lk-csv-box").style.display = "none";
    loadLinksUi(false);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function copyCloudflareWorkerTemplate() {
  const r = await api("/api/v1/links/worker-template");
  await copyText(r.worker_js);
}

/* ---------------- SUB-TAB 6: ANALYTICS, SPY & ANTI-LOC ---------------- */
async function loadAnalyticsAndSpy() {
  try {
    const rep = await api("/api/v1/analytics/report?days=30");
    const t = rep.totals || {};
    const set = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = String(v); };
    set("an-k-views", `${(t.reach || 0).toLocaleString()} / ${(t.views || 0).toLocaleString()}`);
    set("an-k-eng", `${((t.likes || 0) + (t.comments || 0) + (t.shares || 0)).toLocaleString()}`);
    set("an-k-ctr", `${t.clicks || 0} (${t.ctr_pct || 0}%)`);
    set("an-k-rpm", `${Math.round(t.revenue || 0).toLocaleString()} · ${Math.round(t.rpm || 0).toLocaleString()}/1k`);
    const al = document.getElementById("an-alerts");
    if (al) {
      al.innerHTML = (rep.alerts || []).map((a) => `<div class="suite-item" style="border-color:rgba(239,68,68,.5);color:#fca5a5;margin-bottom:8px">⚠️ ${esc(a.message)}</div>`).join("");
    }
    const tb = document.getElementById("an-pages-tbody");
    if (tb) {
      tb.innerHTML = (rep.pages || []).map((p) => `<tr>
        <td><b>${esc(p.page_name)}</b></td><td>${p.posts}</td><td>${(p.reach || 0).toLocaleString()}</td>
        <td>${(p.views || 0).toLocaleString()}</td><td>${p.clicks}</td><td>${p.ctr_pct}%</td>
        <td>${p.orders}</td><td>${Math.round(p.rpm || 0).toLocaleString()}</td>
      </tr>`).join("");
    }
    const hr = await api("/api/v1/hooks?limit=30");
    const hl = document.getElementById("hooks-list");
    if (hl) {
      hl.innerHTML = (hr.hooks || []).map((h) => `<div class="suite-item" style="margin-bottom:6px">
        <div style="display:flex;justify-content:space-between"><b>${esc(h.niche || "Chung")}</b><span class="suite-tag">sim ${(h.similarity_score * 100).toFixed(0)}%</span></div>
        <div style="margin-top:3px">${esc(h.hook_text)}</div>
      </div>`).join("") || `<div class="muted">Chưa có hook nào trong kho.</div>`;
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

async function syncPageMetricsUi(source) {
  const pid = document.getElementById("an-sync-page")?.value;
  if (!pid) return toast("Chọn Fanpage cần đồng bộ.", "warn");
  toast("Đang đồng bộ chỉ số (chỉ-đọc)...");
  try {
    const r = await api("/api/v1/analytics/sync", { method: "POST", body: JSON.stringify({ page_id: pid, source }) });
    toast(`Đã đồng bộ ${r.synced} bài viết cho ${r.page_name} (${r.source})!`);
    loadAnalyticsAndSpy();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function searchMetaAdLibUi() {
  const query = document.getElementById("spy-q").value.trim();
  const min_active_days = Number(document.getElementById("spy-days").value || 14);
  const box = document.getElementById("spy-results");
  box.textContent = "Đang tìm...";
  try {
    const r = await api("/api/v1/spy/ad-library", { method: "POST", body: JSON.stringify({ query, min_active_days }) });
    if (!r.ok) {
      box.innerHTML = `<div style="color:#fbbf24">${esc(r.error || "Lỗi")}<br><span class="muted">${esc(r.setup_hint || "")}</span></div>`;
      return;
    }
    box.innerHTML = (r.ads || []).map((a) => `<div class="suite-item" style="margin-bottom:6px">
      <div style="display:flex;justify-content:space-between"><b>${esc(a.page_name)}</b><span class="suite-tag ok">${a.days_active} ngày</span></div>
      <div style="margin-top:3px">${esc(a.body || a.headline)}</div>
    </div>`).join("") || "Không thấy quảng cáo phù hợp.";
  } catch (e) {
    box.textContent = e.message;
  }
}

async function checkOriginalityUi() {
  const reference_text = document.getElementById("loc-ref").value;
  const draft_text = document.getElementById("loc-draft").value;
  const r = await api("/api/v1/spy/check-originality", { method: "POST", body: JSON.stringify({ reference_text, draft_text }) });
  SUITE.lastOriginality = r;
  const el = document.getElementById("loc-verdict");
  const color = r.verdict === "PASS" ? "#34d399" : (r.verdict === "WARN" ? "#fbbf24" : "#f87171");
  el.style.color = color;
  el.textContent = `${r.verdict} (${(r.text_similarity * 100).toFixed(1)}%, chuỗi ${r.longest_common_words} từ)`;
  toast(r.reasons.join(" "), r.verdict === "BLOCK" ? "err" : "ok");
}

async function saveHookFromDraftUi() {
  const hook_text = document.getElementById("loc-draft").value.trim();
  if (!hook_text) return toast("Nhập kịch bản/hook trước.", "warn");
  await api("/api/v1/hooks", {
    method: "POST",
    body: JSON.stringify({
      hook_text,
      niche: "Chung",
      similarity_score: SUITE.lastOriginality ? SUITE.lastOriginality.text_similarity : 0,
    }),
  });
  toast("Đã lưu vào Kho Hook!");
  loadAnalyticsAndSpy();
}

/* ---------------- SUB-TAB 7: INBOX & GROUPS ---------------- */
async function loadInboxUi() {
  const intent = document.getElementById("ib-intent")?.value || "all";
  try {
    const r = await api(`/api/v1/inbox?intent=${encodeURIComponent(intent)}&limit=80`);
    const sub = document.getElementById("rs-sub-inbox");
    if (sub) sub.textContent = `${r.total_pending || 0} chờ duyệt`;
    const navI = document.getElementById("rs-nav-inbox");
    if (navI) navI.textContent = String(r.total_pending || 0);
    const box = document.getElementById("ib-list");
    if (!box) return;
    box.innerHTML = (r.items || []).map((it) => {
      const iCls = it.intent === "khieu_nai" ? "bad" : (it.intent === "xin_link" ? "ok" : (it.intent === "hoi_gia" ? "warn" : ""));
      return `<div class="suite-item">
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
          <b>${esc(it.sender_name || "Khách")}</b>
          <span class="suite-tag ${iCls}">${esc(it.intent)}</span>
          <span class="muted">${esc(it.channel)} · ${esc(it.page_name)} · ${esc(it.status)}</span>
        </div>
        <div style="margin:5px 0">${esc(it.message_text)}</div>
        ${it.status !== "sent" ? `
          <textarea class="input" id="ib-d-${esc(it.id)}" rows="2" placeholder="${it.intent === "khieu_nai" ? "⚠️ Khiếu nại — nhập tay để người xử lý..." : "Nháp trả lời..."}">${esc(it.draft_reply || "")}</textarea>
          <div class="flex-row" style="gap:6px;margin-top:5px;justify-content:flex-end">
            <button class="btn btn-sm" onclick="ignoreInboxUi('${esc(it.id)}')">Bỏ qua</button>
            <button class="btn btn-primary btn-sm" onclick="approveSendInboxUi('${esc(it.id)}')">✓ Duyệt &amp; Gửi (Extension)</button>
          </div>` : `<div class="muted">Đã gửi: ${esc(it.resolved_reply || it.draft_reply)}</div>`}
      </div>`;
    }).join("") || `<div class="muted" style="text-align:center;padding:18px">Chưa có tin nhắn/comment. Bấm Sync MBS Inbox.</div>`;
  } catch (e) {
    toast(e.message, "err");
  }
}

async function syncInboxUi() {
  const pid = document.getElementById("ib-page")?.value;
  if (!pid) return toast("Chọn Fanpage trước.", "warn");
  toast("Đang quét MBS Inbox (chỉ-đọc)...");
  try {
    const r = await api("/api/v1/inbox/sync", { method: "POST", body: JSON.stringify({ page_id: pid, limit: 25 }) });
    toast(`Đã đồng bộ: +${r.created} mới, ${r.updated} cập nhật.`);
    loadInboxUi();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function ignoreInboxUi(id) {
  await api(`/api/v1/inbox/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ status: "ignored" }) });
  loadInboxUi();
}

async function approveSendInboxUi(id) {
  const draft = document.getElementById(`ib-d-${id}`)?.value || "";
  try {
    const r = await api(`/api/v1/inbox/${encodeURIComponent(id)}/approve-send`, { method: "POST", body: JSON.stringify({ draft_reply: draft }) });
    toast(`Đã gửi trả lời! (${r.used_today}/${r.daily_cap} hôm nay)`);
    loadInboxUi();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function loadGroupsUi() {
  const r = await api("/api/v1/groups");
  const box = document.getElementById("grp-list");
  if (!box) return;
  box.innerHTML = (r.groups || []).map((g) => {
    const pct = g.checklist_total ? Math.round((g.checklist_done / g.checklist_total) * 100) : 0;
    return `<div class="suite-item">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <div><b>${esc(g.group_name)}</b> <span class="suite-tag ${g.role === "admin" || g.role === "mod" ? "ok" : "warn"}">${esc(g.role)}</span> <span class="muted">${g.checklist_done}/${g.checklist_total} (${pct}%)</span></div>
      <button class="btn btn-sm" style="color:#f87171" onclick="deleteGroupUi('${esc(g.id)}')">✕</button>
    </div>
    <div class="fbs-prog"><div class="fbs-prog-bar" style="width:${pct}%"></div></div>
    <div class="muted" style="font-size:11px;margin:3px 0">${esc(g.group_url)} ${g.linked_page_name ? `· Page: ${esc(g.linked_page_name)}` : ""}</div>
    <div style="display:flex;flex-direction:column;gap:4px;margin-top:6px">
      ${(g.setup_checklist || []).map((c) => `<label style="display:flex;gap:6px;align-items:center;font-size:11.5px;cursor:pointer">
        <input type="checkbox" ${c.done ? "checked" : ""} onchange="toggleGroupCheckUi('${esc(g.id)}','${esc(c.key)}',this.checked)" /> ${esc(c.label)}
      </label>`).join("")}
    </div>
  </div>`;
  }).join("") || `<div class="fbs-empty" style="grid-column:1/-1">Chưa đăng ký Group nào. Chỉ mở khi Page đã có follower/tương tác thật.</div>`;
}

async function saveGroupUi() {
  const group_name = document.getElementById("grp-name").value.trim();
  const group_url = document.getElementById("grp-url").value.trim();
  if (!group_name) return toast("Nhập tên Group.", "warn");
  await api("/api/v1/groups", {
    method: "POST",
    body: JSON.stringify({
      group_name,
      group_url,
      linked_page_id: document.getElementById("grp-page").value,
      role: document.getElementById("grp-role").value,
    }),
  });
  document.getElementById("grp-name").value = "";
  document.getElementById("grp-url").value = "";
  toast("Đã thêm Group!");
  loadGroupsUi();
}

async function toggleGroupCheckUi(gid, key, done) {
  await api(`/api/v1/groups/${encodeURIComponent(gid)}/checklist`, { method: "POST", body: JSON.stringify({ key, done }) });
  loadGroupsUi();
}

async function deleteGroupUi(gid) {
  await api(`/api/v1/groups/${encodeURIComponent(gid)}`, { method: "DELETE" });
  loadGroupsUi();
}

/* ---------------- FB PUBLIC PAGE SPY ---------------- */
async function _refreshSpyProfileDropdown() {
  const sel = document.getElementById("fbspy-prof");
  if (!sel) return;
  try {
    const r = await api("/api/v1/fb-vias");
    const vias = r.vias || [];
    sel.innerHTML = `<option value="">Profile mặc định (Extension)</option>` + vias.map((v) =>
      `<option value="${esc(v.profile_name)}">${esc(v.profile_name)} (${esc(v.role)} · ${esc(v.driver)})</option>`
    ).join("");
  } catch (_) {}
}

async function scanFbSpyPageUi() {
  const url = document.getElementById("fbspy-url").value.trim();
  if (!url) return toast("Nhập link hoặc username Fanpage FB công khai.", "warn");
  const mode = document.getElementById("fbspy-mode").value;
  const limit = Number(document.getElementById("fbspy-limit").value || 20);
  const profile_name = document.getElementById("fbspy-prof").value;
  toast("Đang đọc bài công khai (chỉ-đọc, nhịp chậm an toàn)...");
  try {
    const r = await api("/api/v1/spy/fb-page", { method: "POST", body: JSON.stringify({ url, mode, limit, profile_name }) });
    toast(`Đã lưu ${r.saved} bài từ ${r.source_page_name} (${r.driver})!`);
    loadFbSpyPostsUi();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function loadFbSpyPostsUi() {
  await _refreshSpyProfileDropdown();
  const minOut = Number(document.getElementById("fbspy-minout")?.value || 0);
  const box = document.getElementById("fbspy-list");
  if (!box) return;
  try {
    const r = await api(`/api/v1/spy/fb-posts?min_outlier=${minOut}&sort=outlier&limit=60`);
    const rows = r.posts || [];
    box.innerHTML = rows.map((p) => {
      const oCls = p.outlier_ratio >= 3 ? "ok" : (p.outlier_ratio >= 1.5 ? "warn" : "");
      return `<div class="suite-item">
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
          <b>${esc(p.source_page_name)}</b>
          <span class="suite-tag">${esc(p.content_type)}</span>
          <span class="suite-tag ${oCls}">${p.outlier_ratio}x outlier</span>
          <span class="muted">Views: ${(p.views || 0).toLocaleString()} · Cmt: ${p.comments || 0} · Share: ${p.shares || 0}</span>
          <span style="margin-left:auto;display:flex;gap:4px">
            <button class="btn btn-cyan btn-sm" style="padding:2px 7px;font-size:11px" onclick="sendSpyToAntiLoc(${esc(JSON.stringify(p.caption || ""))})">→ Anti-LOC</button>
            <a class="btn btn-sm" style="padding:2px 7px;font-size:11px" href="${esc(p.post_url)}" target="_blank">Mở</a>
            <button class="btn btn-sm" style="padding:2px 6px;font-size:11px;color:#f87171" onclick="deleteFbSpyPostUi('${esc(p.id)}')">✕</button>
          </span>
        </div>
        <div style="margin-top:4px;color:#cbd5e1">${esc((p.caption || "(không có caption)").slice(0, 260))}</div>
      </div>`;
    }).join("") || `<div class="muted" style="text-align:center;padding:12px">Chưa có bài FB Spy nào.</div>`;
  } catch (e) {
    box.textContent = e.message;
  }
}

function sendSpyToAntiLoc(caption) {
  if (typeof switchReelsSubTab === "function") switchReelsSubTab("antiloc");
  const ref = document.getElementById("loc-ref");
  if (ref) {
    ref.value = caption;
    setTimeout(() => ref.focus(), 100);
    toast("Đã chép vào ô nguồn Anti-LOC — hãy viết lại kịch bản gốc rồi bấm Kiểm tra trùng!");
  }
}

async function deleteFbSpyPostUi(id) {
  await api(`/api/v1/spy/fb-posts/${encodeURIComponent(id)}`, { method: "DELETE" });
  loadFbSpyPostsUi();
}

/* ---------------- SUB-TAB 8: VIA PROFILES & RESIDENTIAL PROXIES ---------------- */
async function loadViasAndProxiesUi() {
  try {
    const [pr, vr] = await Promise.all([api("/api/v1/fb-proxies"), api("/api/v1/fb-vias")]);
    const proxies = pr.proxies || [];
    const vias = vr.vias || [];
    const sub = document.getElementById("rs-sub-vias");
    if (sub) sub.textContent = `${vias.length} VIA · ${proxies.length} proxy`;
    const navV = document.getElementById("rs-nav-vias");
    if (navV) navV.textContent = String(vias.length);

    const sel = document.getElementById("via-proxy");
    if (sel) {
      sel.innerHTML = `<option value="">IP máy trực tiếp (không proxy)</option>` + proxies.map((p) => {
        const tag = p.assigned_via_name ? ` [đang gắn: ${p.assigned_via_name}]` : "";
        const warn = p.overlaps_muse_pool ? " ⚠️TRÙNG MUSE" : (p.is_non_vn ? ` ⚠️${p.country_code}` : ` ${p.country_code || ""}`);
        return `<option value="${esc(p.id)}">${esc(p.endpoint)}${esc(warn)}${p.label ? ` · ${esc(p.label)}` : ""}${esc(tag)}</option>`;
      }).join("");
    }

    const ptb = document.getElementById("fbpx-tbody");
    if (ptb) {
      ptb.innerHTML = proxies.map((p) => {
        const stCls = p.status === "live" ? "ok" : (p.status === "dead" ? "bad" : "");
        const warn = p.overlaps_muse_pool
          ? `<span class="suite-tag bad">TRÙNG MUSE</span>`
          : (p.is_non_vn ? `<span class="suite-tag warn">IP ${esc(p.country_code)}</span>` : "");
        return `<tr>
          <td class="mono" style="font-size:11px"><b>${esc(p.host)}:${p.port}</b> ${p.has_auth ? "🔒" : ""}<br><span class="muted">${esc(p.proxy_type)}${p.label ? ` · ${esc(p.label)}` : ""}</span></td>
          <td><span class="suite-tag ${stCls}">${esc(p.status)}</span> ${esc(p.country_code || "")} ${p.latency_ms ? `${p.latency_ms}ms` : ""} ${warn}</td>
          <td style="font-size:11px">${esc(p.assigned_via_name || "—")}</td>
          <td><button class="btn btn-sm" style="color:#f87171" onclick="deleteFbProxyUi('${esc(p.id)}')">✕</button></td>
        </tr>`;
      }).join("") || `<tr><td colspan="4" class="muted" style="text-align:center;padding:16px">Chưa có proxy dân cư FB nào.</td></tr>`;
    }

    const vlist = document.getElementById("via-list");
    if (vlist) {
      vlist.innerHTML = vias.map((v) => {
        const rCls = v.role === "spy" ? "warn" : (v.role === "bm_holder" ? "" : "ok");
        const pWarn = v.proxy_overlaps_muse ? `<span class="suite-tag bad">⚠️ TRÙNG MUSE</span>` : (v.proxy_is_non_vn ? `<span class="suite-tag warn">⚠️ IP NGOÀI VN</span>` : "");
        return `<div class="suite-item">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
            <b>${esc(v.profile_name)}</b>
            <span class="suite-tag">${esc(v.driver)}</span>
            <span class="suite-tag ${rCls}">${esc(v.role)}</span>
            ${v.is_running ? `<span class="suite-tag ok">● ĐANG MỞ (${esc(v.cdp_address)})</span>` : `<span class="muted">đang đóng</span>`}
            <span class="muted">· ${v.pages_count || 0} Page</span>
            <span style="margin-left:auto;display:flex;gap:4px">
              ${v.driver !== "extension" ? (v.is_running
                ? `<button class="btn btn-sm" onclick="closeViaUi('${esc(v.id)}')">⏹ Đóng</button>`
                : `<button class="btn btn-primary btn-sm" onclick="openViaUi('${esc(v.id)}')">▶ Mở Chrome</button>`) : ""}
              <button class="btn btn-sm" style="color:#f87171" onclick="deleteViaUi('${esc(v.id)}')">✕</button>
            </span>
          </div>
          <div class="mono muted" style="font-size:11px;margin-top:4px">Proxy: ${esc(v.proxy_label)} ${pWarn} ${v.auto_close_after_task ? "· tự đóng sau task" : ""}</div>
        </div>`;
      }).join("") || `<div class="muted" style="text-align:center;padding:18px">Chưa tạo VIA profile nào. Tạo VIA đầu tiên ở khung trên!</div>`;
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

async function saveViaUi() {
  const profile_name = document.getElementById("via-name").value.trim();
  if (!profile_name) return toast("Nhập tên VIA.", "warn");
  try {
    await api("/api/v1/fb-vias", {
      method: "POST",
      body: JSON.stringify({
        profile_name,
        driver: document.getElementById("via-driver").value,
        role: document.getElementById("via-role").value,
        proxy_id: document.getElementById("via-proxy").value,
        external_profile_id: document.getElementById("via-extid").value.trim(),
        api_base: document.getElementById("via-apibase").value.trim(),
        auto_close_after_task: document.getElementById("via-autoclose").checked,
      }),
    });
    document.getElementById("via-name").value = "";
    toast(`Đã lưu VIA ${profile_name}!`);
    loadViasAndProxiesUi();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function openViaUi(id) {
  toast("Đang khởi động trình duyệt sạch + gắn proxy...");
  try {
    const r = await api(`/api/v1/fb-vias/${encodeURIComponent(id)}/open`, { method: "POST", body: JSON.stringify({ start_url: "https://www.facebook.com" }) });
    toast(`Đã mở ${r.profile_name} (proxy: ${r.proxy_used || "direct"}, CDP: ${r.cdp_address})!`);
    loadViasAndProxiesUi();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function closeViaUi(id) {
  await api(`/api/v1/fb-vias/${encodeURIComponent(id)}/close`, { method: "POST" });
  loadViasAndProxiesUi();
}

async function deleteViaUi(id) {
  if (!confirm("Xóa hồ sơ VIA này khỏi danh sách? (Thư mục cookie Chrome trên ổ đĩa được giữ lại an toàn.)")) return;
  await api(`/api/v1/fb-vias/${encodeURIComponent(id)}`, { method: "DELETE" });
  loadViasAndProxiesUi();
}

async function importFbProxiesUi() {
  const bulk_text = document.getElementById("fbpx-bulk").value;
  if (!bulk_text.trim()) return toast("Dán danh sách proxy trước.", "warn");
  const r = await api("/api/v1/fb-proxies/import", {
    method: "POST",
    body: JSON.stringify({
      bulk_text,
      proxy_type: document.getElementById("fbpx-type").value,
      label: document.getElementById("fbpx-label").value.trim(),
    }),
  });
  document.getElementById("fbpx-bulk").value = "";
  toast(`Đã nhập +${r.added} mới, cập nhật ${r.updated}, lỗi ${r.invalid}.${r.warning ? " " + r.warning : ""}`, r.warning ? "warn" : "ok");
  loadViasAndProxiesUi();
}

async function checkFbProxiesUi() {
  toast("Đang kiểm tra sống/chết & quốc gia kho proxy FB...");
  const r = await api("/api/v1/fb-proxies/check", { method: "POST", body: JSON.stringify({}) });
  toast(`Xong: ${r.live} LIVE · ${r.dead} DEAD · ${r.non_vn} IP ngoài VN`);
  loadViasAndProxiesUi();
}

async function autoAssignFbProxiesUi() {
  const r = await api("/api/v1/fb-proxies/auto-assign", { method: "POST" });
  toast(`Đã tự gắn 1-1 cho ${r.assigned} VIA (ưu tiên proxy VN & LIVE).`);
  loadViasAndProxiesUi();
}

async function deleteFbProxyUi(id) {
  await api(`/api/v1/fb-proxies/${encodeURIComponent(id)}`, { method: "DELETE" });
  loadViasAndProxiesUi();
}
