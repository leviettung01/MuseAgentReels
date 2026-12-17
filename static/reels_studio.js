/* FB Reels Factory (Template + Video Clone + Shopee/TikTok Crawler) & Shopee Affiliate Link Converter */
const RS_STUDIO = {
  mode: "product", // "product" | "clone"
  loaded: false,
  product: null,
  clone: null,
  lastAff: null,
  lastBatchConverted: [],
};

function _rsCopy(el) {
  const txt = el?.dataset?.copy || "";
  if (!txt) return;
  navigator.clipboard.writeText(txt).then(() => toast("Đã copy!")).catch(() => toast("Không copy được.", "err"));
}

async function initReelsStudioPane() {
  if (!RS_STUDIO.loaded) {
    RS_STUDIO.loaded = true;
    await Promise.all([_rsLoadTemplates(), _rsLoadCharacters(), _rsLoadExistingProducts()]);
  }
  _rsCheckMuseAccountsWarn();
}

async function _rsCheckMuseAccountsWarn() {
  const box = document.getElementById("rs-acc-warn");
  if (!box) return;
  try {
    const h = await api("/api/v1/health");
    const live = Number(h.accounts_live || 0);
    if (live <= 0) {
      box.style.display = "";
      box.innerHTML = `⚠️ Hiện có <b>0 tài khoản Muse AI đang sống</b> (tổng ${h.accounts_total || 0}). Bạn vẫn có thể bóc tách SP / phân tích video / đổi link Aff trước; trước khi bấm <b>Tạo Video</b> hãy vào tab <b>Tài khoản &amp; Proxy</b> nạp/keepalive tài khoản Muse.`;
    } else {
      box.style.display = "none";
    }
  } catch (_) {}
}

async function _rsLoadTemplates() {
  const sel = document.getElementById("rs-template");
  if (!sel) return;
  try {
    const r = await api("/api/v1/templates/video");
    const list = r.templates || r.items || [];
    sel.innerHTML = list.map((t) => `<option value="${esc(t.id)}">${esc(t.name || t.id)}</option>`).join("") || `<option value="010_gia_dung">010_gia_dung</option>`;
  } catch (_) {}
}

async function _rsLoadCharacters() {
  const sel = document.getElementById("rs-character");
  if (!sel) return;
  try {
    const r = await api("/api/v1/characters");
    const list = r.characters || r.items || [];
    sel.innerHTML = `<option value="">— Không mặt / Cận tay (POV) —</option>` + list.map((c) => `<option value="${esc(c.id)}">${esc(c.name || c.id)}</option>`).join("");
  } catch (_) {}
}

async function _rsLoadExistingProducts() {
  const sel = document.getElementById("rs-prod-existing");
  if (!sel) return;
  try {
    const r = await api("/api/v1/products");
    const list = r.products || r.items || [];
    sel.innerHTML = `<option value="">— Chọn sản phẩm đã bóc tách (${list.length}) —</option>` + list.map((p) => {
      const tag = String(p.product_id || "").startsWith("shopee_") ? "[Shopee] " : "[TikTok] ";
      return `<option value="${esc(p.product_id)}">${esc(tag + (p.title || p.product_id).slice(0, 72))}</option>`;
    }).join("");
  } catch (_) {}
}

function setReelsStudioMode(mode) {
  RS_STUDIO.mode = mode === "clone" ? "clone" : "product";
  document.getElementById("btn-rs-mode-product")?.classList.toggle("active", RS_STUDIO.mode === "product");
  document.getElementById("btn-rs-mode-clone")?.classList.toggle("active", RS_STUDIO.mode === "clone");
  const pm = document.getElementById("rs-mode-product");
  const cm = document.getElementById("rs-mode-clone");
  if (pm) pm.style.display = RS_STUDIO.mode === "product" ? "" : "none";
  if (cm) cm.style.display = RS_STUDIO.mode === "clone" ? "" : "none";
}

function _rsRenderProductPreview(p) {
  const box = document.getElementById("rs-prod-preview");
  if (!box) return;
  if (!p) { box.style.display = "none"; return; }
  RS_STUDIO.product = p;
  const imgs = (p.images || []).slice(0, 8);
  const strip = imgs.map((fp) => `<img src="/api/v1/file?path=${encodeURIComponent(fp)}" alt="SP" loading="lazy" />`).join("");
  const plat = String(p.product_id || "").startsWith("shopee_") ? "Shopee" : "TikTok Shop";
  box.style.display = "";
  box.innerHTML = `
    <div style="font-weight:600;color:#f8fafc;font-size:12.5px">${esc(p.title || p.product_id)}</div>
    <div class="fbs-id-chips" style="margin-top:4px">
      <span class="fbs-id-chip ok">${esc(plat)}</span>
      <span class="fbs-id-chip">${esc(p.product_id)}</span>
      ${p.price ? `<span class="fbs-id-chip warn">${esc(p.price)}</span>` : ""}
      ${p.shop_name ? `<span class="fbs-id-chip">${esc(p.shop_name)}</span>` : ""}
      <span class="fbs-id-chip">${esc(p.source || "cache")} · ${imgs.length} ảnh</span>
    </div>
    ${strip ? `<div class="fbs-thumb-strip">${strip}</div>` : `<div class="muted" style="font-size:11px;margin-top:4px">Chưa tải được ảnh sản phẩm.</div>`}
  `;
  const topic = document.getElementById("rs-topic");
  if (topic && !topic.value.trim()) {
    topic.value = `Review ngắn gọn, thực tế sản phẩm: ${p.title || p.product_id}${p.price ? ` (giá ${p.price})` : ""}. Nhấn mạnh công dụng chính, cận cảnh chi tiết sản phẩm, kết bằng CTA xem link ở bình luận đầu tiên.`;
  }
  if (plat === "Shopee" && p.pdp_url) {
    const su = document.getElementById("rs-shopee-url");
    if (su && !su.value.trim()) su.value = p.pdp_url;
  }
}

async function rsPickExistingProduct(pid) {
  if (!pid) return;
  try {
    const r = await api(`/api/v1/products`);
    const found = (r.products || r.items || []).find((x) => x.product_id === pid);
    if (found) _rsRenderProductPreview(found);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function rsCrawlProduct() {
  const raw = (document.getElementById("rs-prod-input")?.value || "").trim();
  const method = document.getElementById("rs-prod-method")?.value || "auto";
  if (!raw) return toast("Hãy dán link Shopee, s.shopee.vn hoặc link/ID TikTok Shop.", "warn");
  const btn = document.getElementById("btn-rs-crawl");
  if (btn) { btn.disabled = true; btn.textContent = "⏳ Đang bóc tách..."; }
  try {
    const r = await api("/api/v1/products/crawl", {
      method: "POST",
      body: JSON.stringify({ product_input: raw, method }),
    });
    if (r.product && r.product.status === "NEED_USER_VERIFY") {
      toast(r.product.message || "Cần xác minh trên trình duyệt.", "warn");
      return;
    }
    _rsRenderProductPreview(r.product);
    toast(`Đã bóc tách SP: ${(r.product?.title || "").slice(0, 48)} (${(r.product?.images || []).length} ảnh)!`);
    _rsLoadExistingProducts();
  } catch (e) {
    toast(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "⚡ Bóc tách SP"; }
  }
}

async function rsAnalyzeCloneVideo() {
  const url = (document.getElementById("rs-clone-url")?.value || "").trim();
  if (!url) return toast("Hãy dán link video công khai Facebook Reels / TikTok / YouTube Shorts.", "warn");
  const btn = document.getElementById("btn-rs-clone");
  if (btn) { btn.disabled = true; btn.textContent = "⏳ Đang phân tích..."; }
  toast("Đang tải metadata & tách keyframe video tham chiếu (10–30 giây)...", "ok");
  try {
    const r = await api("/api/v1/reels/clone-analyze", {
      method: "POST",
      body: JSON.stringify({ url, max_keyframes: 5 }),
    });
    RS_STUDIO.clone = r;
    const box = document.getElementById("rs-clone-preview");
    if (box) {
      const strip = (r.keyframes || []).map((fp) => `<img src="/api/v1/file?path=${encodeURIComponent(fp)}" alt="frame" style="height:96px;width:54px" />`).join("");
      box.style.display = "";
      box.innerHTML = `
        <div style="font-weight:600;color:#f8fafc;font-size:12.5px">${esc(r.title || r.url)}</div>
        <div class="fbs-id-chips" style="margin-top:4px">
          <span class="fbs-id-chip ok">${esc(r.platform)}</span>
          <span class="fbs-id-chip">${r.duration || 0}s</span>
          ${r.uploader ? `<span class="fbs-id-chip">${esc(r.uploader)}</span>` : ""}
          ${r.view_count ? `<span class="fbs-id-chip">${Number(r.view_count).toLocaleString()} views</span>` : ""}
          <span class="fbs-id-chip">${(r.keyframes || []).length} keyframes</span>
        </div>
        ${r.download_warning ? `<div class="muted" style="font-size:11px;color:#fcd34d;margin-top:4px">⚠️ ${esc(r.download_warning)}</div>` : ""}
        ${strip ? `<div class="fbs-thumb-strip">${strip}</div>` : ""}
        ${r.transcript ? `<div class="muted" style="font-size:11px;margin-top:6px;max-height:70px;overflow:auto"><b>Lời thoại gốc:</b> ${esc(r.transcript.slice(0, 360))}</div>` : ""}
      `;
    }
    const bp = r.blueprint || {};
    const topic = document.getElementById("rs-topic");
    if (topic && bp.suggested_topic) topic.value = bp.suggested_topic;
    const sc = document.getElementById("rs-scenes");
    if (sc && bp.recommended_scenes) sc.value = String(bp.recommended_scenes);
    toast(`Phân tích xong (${r.duration || 0}s, ${(r.keyframes || []).length} khung hình) — đã điền sẵn kịch bản remake!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🔬 Phân tích Video"; }
  }
}

async function rsConvertQuickShopee() {
  const url = (document.getElementById("rs-shopee-url")?.value || "").trim();
  if (!url) return toast("Dán link Shopee vào ô trước khi đổi.", "warn");
  const btn = document.getElementById("btn-rs-aff");
  if (btn) { btn.disabled = true; btn.textContent = "⏳ Đang đổi..."; }
  try {
    const r = await api("/api/v1/links/shopee-convert", {
      method: "POST",
      body: JSON.stringify({ url, mode: "auto", wrap_short: true }),
    });
    const it = (r.results || [])[0];
    if (!it || !it.ok) {
      toast(it?.error || "Không đổi được link Shopee.", "err");
      return;
    }
    RS_STUDIO.lastAff = it;
    const out = document.getElementById("rs-shopee-out");
    const cmt = `Mua đúng mẫu chính hãng tại đây nha: ${it.short_url}`;
    if (out) {
      out.style.display = "";
      out.innerHTML = `
        <div style="color:#6ee7b7;font-weight:600">✅ Đã đổi (${esc(it.mode)}): <span class="mono" style="word-break:break-all">${esc(it.short_url)}</span></div>
        <div class="muted mono" style="font-size:10.5px;margin-top:3px;word-break:break-all">Aff gốc: ${esc(it.affiliate_url)}</div>
        <div class="flex-row" style="gap:6px;margin-top:6px">
          <button class="btn btn-sm" data-copy="${esc(it.short_url)}" onclick="_rsCopy(this)">📋 Copy link</button>
          <button class="btn btn-sm" data-copy="${esc(cmt)}" onclick="_rsCopy(this)">💬 Copy comment mẫu</button>
        </div>
      `;
    }
    toast("Đã đổi sang link Shopee Affiliate của bạn & lưu vào kho Link!");
  } catch (e) {
    toast(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🔄 Đổi link Aff"; }
  }
}

async function rsSubmitReelsJob() {
  const tpl = document.getElementById("rs-template")?.value || "010_gia_dung";
  const cid = document.getElementById("rs-character")?.value || "";
  const topic = (document.getElementById("rs-topic")?.value || "").trim();
  const variants = Math.max(1, Math.min(5, Number(document.getElementById("rs-variants")?.value || 1)));
  const numScenes = Math.max(1, Math.min(4, Number(document.getElementById("rs-scenes")?.value || 2)));
  const dur = Number(document.getElementById("rs-dur")?.value || 10);
  const cont = document.getElementById("rs-cont")?.value || "end_frame_chain";
  const pid = RS_STUDIO.product?.product_id || "";

  if (!pid && !topic) {
    return toast("Hãy bóc tách 1 sản phẩm, phân tích 1 video clone, hoặc nhập ý tưởng kịch bản trước.", "warn");
  }
  const btn = document.getElementById("btn-rs-submit");
  if (btn) { btn.disabled = true; btn.textContent = "⏳ Đang gửi job..."; }
  try {
    const baseCfg = {
      template_id: tpl,
      product_id: pid,
      character_id: cid,
      custom_topic: topic,
      num_scenes: numScenes,
      scene_duration_sec: dur,
      continuity_mode: cont,
      aspect_ratio: "9:16",
      job_name: `[FB Reels] ${(RS_STUDIO.product?.title || RS_STUDIO.clone?.title || topic).slice(0, 42)}`,
    };
    if (RS_STUDIO.clone?.clone_id) baseCfg.source_clone_id = RS_STUDIO.clone.clone_id;
    if (RS_STUDIO.lastAff?.short_url) baseCfg.affiliate_short_url = RS_STUDIO.lastAff.short_url;

    let createdIds = [];
    if (variants === 1) {
      const r = await api("/api/v1/jobs", { method: "POST", body: JSON.stringify(baseCfg) });
      if (r.job?.id) createdIds.push(r.job.id);
    } else {
      const items = Array.from({ length: variants }, (_, i) => ({
        ...baseCfg,
        job_name: `${baseCfg.job_name} (v${i + 1})`,
      }));
      const r = await api("/api/v1/jobs/batch", { method: "POST", body: JSON.stringify({ items }) });
      createdIds = (r.jobs || []).map((j) => j.id);
    }
    const resBox = document.getElementById("rs-job-result");
    if (resBox) {
      resBox.style.display = "";
      resBox.innerHTML = `
        <div style="color:#7dd3fc;font-weight:600">✅ Đã tạo ${createdIds.length} job FB Reels: <span class="mono">${esc(createdIds.join(", "))}</span></div>
        <div class="flex-row" style="gap:8px;margin-top:8px">
          <button class="btn btn-sm btn-cyan" onclick="switchTab('jobs')">📋 Mở Hàng chờ SLL</button>
          <button class="btn btn-sm" onclick="switchReelsSubTab('schedule')">🎞️ Sang Lên lịch Reels SLL</button>
        </div>
      `;
    }
    toast(`Đã gửi ${createdIds.length} job tạo video FB Reels!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🚀 Tạo Video FB Reels"; }
  }
}

/* ---------------- SHOPEE AFFILIATE BULK CONVERTER (TAB LINK AFFILIATE) ---------------- */
function loadShopeeSettingsIntoDrawer() {
  const s = (REELS.status && REELS.status.settings) || {};
  const a = document.getElementById("sp-cfg-affid"); if (a) a.value = s.shopee_affiliate_id || "";
  const id = document.getElementById("sp-cfg-appid"); if (id) id.value = s.shopee_app_id || "";
  const sec = document.getElementById("sp-cfg-secret"); if (sec) { sec.value = ""; sec.placeholder = s.has_shopee_app_secret ? "Đã lưu Secret (trống = giữ nguyên)" : "Để trống = giữ nguyên"; }
  const ck = document.getElementById("sp-cfg-chocode"); if (ck) { ck.value = ""; ck.placeholder = s.has_chocode_shopee_key ? "Đã có ChoCode Key" : "Để trống = dùng chung key TikTok"; }
}

async function saveShopeeSettingsFromDrawer() {
  const body = {
    shopee_affiliate_id: (document.getElementById("sp-cfg-affid")?.value || "").trim(),
    shopee_app_id: (document.getElementById("sp-cfg-appid")?.value || "").trim(),
  };
  const sec = (document.getElementById("sp-cfg-secret")?.value || "").trim();
  if (sec) body.shopee_app_secret = sec;
  const ck = (document.getElementById("sp-cfg-chocode")?.value || "").trim();
  if (ck) body.chocode_shopee_api_key = ck;
  try {
    await api("/api/v1/reels/scheduler", { method: "POST", body: JSON.stringify(body) });
    toast("✅ Đã lưu cài đặt Shopee Affiliate!");
    loadReelsStatus();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function convertShopeeLinksBulk() {
  const raw = (document.getElementById("sp-in-urls")?.value || "").trim();
  if (!raw) return toast("Hãy dán ít nhất 1 link Shopee để đổi.", "warn");
  const mode = document.getElementById("sp-mode")?.value || "auto";
  const page_id = document.getElementById("sp-page")?.value || "";
  const sub_id = (document.getElementById("sp-sub")?.value || "").trim();
  const wrap_short = !!document.getElementById("sp-wrap")?.checked;
  const btn = document.getElementById("btn-sp-convert");
  if (btn) { btn.disabled = true; btn.textContent = "⏳ Đang đổi..."; }
  try {
    const r = await api("/api/v1/links/shopee-convert", {
      method: "POST",
      body: JSON.stringify({ urls: raw, mode, page_id, sub_id, wrap_short }),
    });
    const list = r.results || [];
    RS_STUDIO.lastBatchConverted = list.filter((x) => x.ok).map((x) => x.short_url);
    const box = document.getElementById("sp-results");
    if (box) {
      box.style.display = "";
      const rows = list.map((it) => {
        if (!it.ok) {
          return `<tr><td class="mono muted" style="font-size:11px;word-break:break-all">${esc(it.original_url)}</td><td colspan="2" style="color:#fca5a5;font-size:12px">✗ ${esc(it.error)}</td></tr>`;
        }
        return `<tr>
          <td class="mono muted" style="font-size:11px;word-break:break-all">${esc(it.clean_url || it.original_url)}</td>
          <td class="mono" style="font-size:11px;color:#6ee7b7;word-break:break-all">${esc(it.short_url)}<div class="muted" style="font-size:10px">${esc(it.mode)}${it.sub_id ? ` · sub_id=${esc(it.sub_id)}` : ""}${it.warning ? ` · ⚠️ ${esc(it.warning)}` : ""}</div></td>
          <td style="text-align:right;white-space:nowrap"><button class="btn btn-sm" data-copy="${esc(it.short_url)}" onclick="_rsCopy(this)">📋</button></td>
        </tr>`;
      }).join("");
      box.innerHTML = `
        <div class="flex-row" style="justify-content:space-between;align-items:center;margin-bottom:6px">
          <span style="font-size:12px">Thành công: <b style="color:#6ee7b7">${r.converted || 0}</b> / ${r.total || 0}</span>
          ${RS_STUDIO.lastBatchConverted.length ? `<button class="btn btn-sm btn-cyan" onclick="navigator.clipboard.writeText(RS_STUDIO.lastBatchConverted.join('\\n'));toast('Đã copy ${RS_STUDIO.lastBatchConverted.length} link!')">📋 Copy tất cả (${RS_STUDIO.lastBatchConverted.length})</button>` : ""}
        </div>
        <div class="table-wrap fbs-table-wrap"><table class="table fbs-table">
          <thead><tr><th>Link gốc đã làm sạch</th><th>Link Affiliate của bạn</th><th style="width:44px"></th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>
      `;
    }
    if (wrap_short && (r.converted || 0) > 0 && typeof loadLinksUi === "function") loadLinksUi(false);
    toast(`Đã đổi ${r.converted || 0}/${r.total || 0} link Shopee!`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🔄 Đổi link ngay"; }
  }
}
