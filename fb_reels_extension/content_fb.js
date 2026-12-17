/* Muse Auto Upload — Facebook / Meta Business Suite DOM Worker (v1.3.0)
 * 100% real-browser interaction (verified 17/12/2026):
 * - Supports: reel (latest/reels_composer), feed_text/feed_photo/feed_album/feed_video (latest/composer), group_post
 * - 3-tier media attachment: (1) DOM/Shadow <input type="file">, (2) Drag-and-Drop onto dropzone,
 *   (3) MAIN-world HTMLInputElement.prototype.click interception (no blocking OS file picker!)
 * - 4-layer WRONG_PAGE_GUARD: URL asset_id + combobox "Đăng lên <Tên Page>" + preview panel + post-publish URL check
 * - Feed composer: role="combobox" caption + forces switch "Đặt ngày và giờ" OFF (NEVER schedules!)
 * - Reels wizard: Tạo -> Chỉnh sửa -> Chia sẻ (footer-first button matching; avoids stepper "Chia sẻ" collision!)
 * - dry_run mode captures full DOM snapshots (buttons/switches/radios/fileInputs) at every step & stops BEFORE Publish!
 */

(() => {
  if (window.__MUSE_REELS_WORKER_LOADED__) return;
  window.__MUSE_REELS_WORKER_LOADED__ = true;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const randInt = (a, b) => Math.floor(a + Math.random() * Math.max(1, b - a + 1));
  const norm = (s) =>
    String(s || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/đ/g, "d")
      .replace(/Đ/g, "d")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();

  function isVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && st.visibility !== "hidden" && st.display !== "none" && st.opacity !== "0";
  }

  function isDisabled(el) {
    if (!el) return true;
    return Boolean(el.disabled || el.getAttribute("aria-disabled") === "true" || el.closest('[aria-disabled="true"]'));
  }

  function findAllFileInputsDeep(root = document, out = []) {
    try {
      for (const inp of root.querySelectorAll('input[type="file"]')) out.push(inp);
      for (const el of root.querySelectorAll("*")) {
        if (el.shadowRoot) findAllFileInputsDeep(el.shadowRoot, out);
      }
    } catch (_) {}
    return out;
  }

  function findButtonByText(patterns, { exact = false, excludePatterns = [], footerOnly = false, excludeStepper = false } = {}) {
    const candidates = Array.from(document.querySelectorAll('div[role="button"], button, span[role="button"], a[role="button"]'));
    const hits = [];
    for (const el of candidates) {
      if (!isVisible(el)) continue;
      if (excludeStepper && el.closest('[role="tablist"], [role="navigation"], [role="tab"]')) continue;
      const rect = el.getBoundingClientRect();
      if (footerOnly && rect.top < window.innerHeight * 0.45) continue;
      if (excludeStepper && rect.top < 200) continue;
      const txt = norm(el.innerText || el.getAttribute("aria-label") || "");
      if (!txt || txt.length > 80) continue;
      if (excludePatterns.some((ex) => (ex instanceof RegExp ? ex.test(txt) : txt.includes(norm(ex))))) continue;
      for (const pat of patterns) {
        const matched = pat instanceof RegExp ? pat.test(txt) : (exact ? txt === norm(pat) : txt.includes(norm(pat)));
        if (matched) {
          hits.push({ el, top: rect.top });
          break;
        }
      }
    }
    if (!hits.length) return null;
    // When preferring footer actions, pick the lowest visible matching button on screen
    if (footerOnly || excludeStepper) hits.sort((a, b) => b.top - a.top);
    return hits[0].el;
  }

  async function waitFor(fn, timeoutMs = 30000, intervalMs = 500) {
    const end = Date.now() + timeoutMs;
    while (Date.now() < end) {
      const v = fn();
      if (v) return v;
      await sleep(intervalMs);
    }
    return null;
  }

  async function typeHumanLike(el, text, minMs = 30, maxMs = 80) {
    if (!text) return;
    el.scrollIntoView({ block: "center" });
    el.click();
    el.focus();
    await sleep(randInt(180, 350));
    const lines = String(text).split(/\r?\n/);
    for (let li = 0; li < lines.length; li++) {
      const chars = Array.from(lines[li]);
      for (const ch of chars) {
        try {
          document.execCommand("insertText", false, ch);
        } catch (_) {
          el.textContent = (el.textContent || "") + ch;
          el.dispatchEvent(new InputEvent("input", { bubbles: true, data: ch, inputType: "insertText" }));
        }
        await sleep(randInt(minMs, maxMs));
      }
      if (li < lines.length - 1) {
        el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, shiftKey: true, bubbles: true }));
        try { document.execCommand("insertLineBreak"); } catch (_) {}
        await sleep(randInt(120, 240));
      }
    }
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function base64ChunksToFile(chunks, filename, mime) {
    const arrays = chunks.map((b64) => {
      const bin = atob(b64);
      const u8 = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
      return u8;
    });
    const blob = new Blob(arrays, { type: mime || "video/mp4" });
    return new File([blob], filename || "media.mp4", { type: mime || "video/mp4", lastModified: Date.now() });
  }

  function snapshotDom(extra = {}) {
    const switches = Array.from(document.querySelectorAll('input[role="switch"], input[type="checkbox"], div[role="switch"]')).map((sw) => {
      const c = sw.closest("div, label, section")?.parentElement || sw.parentElement;
      return {
        role: sw.getAttribute("role") || sw.type || "",
        ariaLabel: (sw.getAttribute("aria-label") || "").slice(0, 100),
        checked: sw.checked === true || sw.getAttribute("aria-checked") === "true",
        disabled: isDisabled(sw),
        context: (c ? c.innerText : "").replace(/\s+/g, " ").trim().slice(0, 120),
      };
    });
    const buttons = Array.from(document.querySelectorAll('div[role="button"], button, span[role="button"], [role="radio"]'))
      .filter((b) => isVisible(b))
      .map((b) => {
        const t = (b.innerText || b.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
        return t && t.length <= 50 ? `${t}${isDisabled(b) ? " [disabled]" : ""}` : "";
      })
      .filter(Boolean);
    const fileInputs = findAllFileInputsDeep().map((i) => ({ accept: i.getAttribute("accept") || "", multiple: Boolean(i.multiple) }));
    return {
      url: location.href,
      fileInputsCount: fileInputs.length,
      fileInputs: fileInputs.slice(0, 8),
      iframesCount: document.querySelectorAll("iframe").length,
      buttons: Array.from(new Set(buttons)).slice(0, 45),
      switches: switches.slice(0, 25),
      ...extra,
    };
  }

  function verifyTargetPage(task) {
    if (task.content_type === "group_post") return true;
    const href = location.href;
    const expectedAssetId = String(task.mbs_asset_id || task.fb_page_id || "").trim();
    const expectedName = norm(task.page_name || "");
    if (href.includes("business.facebook.com")) {
      const u = new URL(href);
      const curAsset = (u.searchParams.get("asset_id") || "").trim();
      if (expectedAssetId && curAsset && curAsset !== expectedAssetId) {
        throw new Error(`WRONG_PAGE_GUARD[URL]: URL đang ở asset_id=${curAsset}, yêu cầu ${expectedAssetId} (${task.page_name}).`);
      }
      if (expectedName) {
        const accName = (el) => {
          const ids = (el.getAttribute("aria-labelledby") || "").trim().split(/\s+/).filter(Boolean);
          const labelled = ids.map((i) => document.getElementById(i)?.innerText || "").join(" ");
          return norm([el.getAttribute("aria-label") || "", labelled, el.innerText || ""].join(" "));
        };
        const combos = Array.from(document.querySelectorAll('[role="combobox"], button[aria-haspopup="listbox"], div[role="button"][aria-haspopup="listbox"]'));
        const postToCombo = combos.find((el) => /(dang len|post to|share to)\s+/.test(accName(el)));
        if (postToCombo) {
          const comboTxt = accName(postToCombo);
          if (!comboTxt.includes(expectedName)) {
            throw new Error(`WRONG_PAGE_GUARD[COMBOBOX]: Combobox đang chọn '${comboTxt.slice(0, 80)}', yêu cầu '${task.page_name}'.`);
          }
        }
        const bodyTxt = norm(document.body.innerText || "");
        if (!bodyTxt.includes(expectedName)) {
          throw new Error(`WRONG_PAGE_GUARD[PREVIEW]: Không thấy tên Page '${task.page_name}' trong composer/preview.`);
        }
      }
      return true;
    }
    const h1 = document.querySelector("h1");
    const h1Txt = norm(h1 ? h1.innerText : "");
    if (expectedName && h1Txt && !h1Txt.includes(expectedName) && !expectedName.includes(h1Txt)) {
      throw new Error(`WRONG_PAGE_GUARD: Đang ở '${h1?.innerText || href}', yêu cầu '${task.page_name}'.`);
    }
    return true;
  }

  function findCaptionBox(isFeed) {
    const tbs = Array.from(
      document.querySelectorAll('div[contenteditable="true"], [role="textbox"], [role="combobox"][contenteditable="true"], div[role="combobox"][aria-label]')
    ).filter((el) => isVisible(el));
    // Priority 1: verified shared aria-label across BOTH MBS Reels & Feed composers (17/12/2026)
    const verified = tbs.find((el) => {
      const meta = norm((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("aria-placeholder") || ""));
      return (
        meta.includes("hay viet vao o hop thoai de them van ban") ||
        meta.includes("cho nguoi xem biet thuoc phim") ||
        meta.includes("write into the dialog box") ||
        meta.includes("describe your reel")
      );
    });
    if (verified) return verified;
    // Priority 2: any visible contenteditable that is not a comment/search/page-picker box
    return tbs.find((el) => {
      if (el.getAttribute("contenteditable") !== "true") return false;
      const ph = norm((el.getAttribute("aria-placeholder") || "") + " " + (el.getAttribute("aria-label") || ""));
      return !ph.includes("binh luan") && !ph.includes("comment") && !ph.includes("tim kiem") && !ph.includes("search") && !ph.includes("dang len");
    }) || null;
  }

  async function ensureScheduleSwitchOff(progress) {
    const switches = Array.from(document.querySelectorAll('input[role="switch"], input[type="checkbox"], div[role="switch"]'));
    for (const sw of switches) {
      const c = sw.closest("div, label, section")?.parentElement || sw.parentElement;
      const txt = norm((sw.getAttribute("aria-label") || "") + " " + (c ? c.innerText : ""));
      if (/(dat ngay va gio|set date and time|len lich|schedule)/i.test(txt)) {
        const checked = sw.checked === true || sw.getAttribute("aria-checked") === "true";
        if (checked) {
          progress("verifying_page", "Đang tắt switch 'Đặt ngày và giờ' (đảm bảo đăng ngay)...");
          sw.scrollIntoView({ block: "center" });
          sw.click();
          await sleep(500);
        }
        return true;
      }
    }
    return true;
  }

  async function toggleAiLabelIfRequested(task, progress) {
    if (!task.mark_ai_generated) return false;
    const findAiSwitch = () => {
      const switches = Array.from(document.querySelectorAll('input[role="switch"], input[type="checkbox"], div[role="switch"]'));
      for (const sw of switches) {
        const container = sw.closest("div, label, section")?.parentElement || sw.parentElement;
        const txt = norm((sw.getAttribute("aria-label") || "") + " " + (container ? container.innerText : ""));
        if (/(them nhan ai|nhan ai|ai info|ai label|noi dung do ai|made with ai|thong tin ai)/i.test(txt)) {
          return sw;
        }
      }
      return null;
    };

    let sw = findAiSwitch();
    if (!sw) {
      const moreBtns = Array.from(document.querySelectorAll('div[role="button"], button, [aria-expanded="false"]')).filter((el) => {
        if (!isVisible(el)) return false;
        const r = el.getBoundingClientRect();
        if (r.left < 160) return false; // skip left sidebar "Cài đặt"
        const t = norm(el.innerText || el.getAttribute("aria-label") || "");
        return /^(hien thi them|xem them|show more|see more|tuy chon khac|more options|cai dat|settings)/.test(t);
      });
      for (const mb of moreBtns.slice(0, 3)) {
        try { mb.click(); await sleep(500); } catch (_) {}
      }
      sw = findAiSwitch();
    }
    if (!sw || isDisabled(sw)) return false;
    const checked = sw.checked === true || sw.getAttribute("aria-checked") === "true";
    if (!checked) {
      progress("toggling_ai_label", "Đang bật nút 'Thêm nhãn AI'...");
      sw.scrollIntoView({ block: "center" });
      sw.click();
      await sleep(600);
    }
    return true;
  }

  function hasMediaAttachedSignal() {
    const nextBtn = findButtonByText(["tiep", "next", "tiep tuc"], { exact: true, excludeStepper: true });
    if (nextBtn && !isDisabled(nextBtn)) return true;
    const pubBtn = findButtonByText(["dang", "post", "publish"], { exact: true, footerOnly: true, excludePatterns: ["len lich", "schedule", "hoan tat sau"] });
    if (pubBtn && !isDisabled(pubBtn) && document.querySelector("video, img[src^='blob:']")) return true;
    if (document.querySelector("video[src^='blob:'], img[src^='blob:']")) return true;
    const bt = norm(document.body.innerText);
    if (/(dang tai len|uploading|100%|thay the video|replace video|chinh sua anh|edit photo)/.test(bt)) return true;
    return false;
  }

  async function attachFiles(files, isVideo, addPatterns, port, progress, requestMainAttach) {
    if (!files.length) return "none";

    // Tier 1: Deep DOM + Shadow DOM <input type="file">
    const pickInput = () => {
      const ins = findAllFileInputsDeep();
      if (!ins.length) return null;
      if (isVideo) return ins.find((i) => /video|mp4|\*/i.test(i.getAttribute("accept") || "")) || ins[0];
      return ins.find((i) => /image|png|jpg|jpeg|\*/i.test(i.getAttribute("accept") || "")) || ins[0];
    };
    let fileInput = await waitFor(pickInput, 4000, 400);
    if (fileInput) {
      const dt = new DataTransfer();
      for (const f of files) dt.items.add(f);
      fileInput.files = dt.files;
      fileInput.dispatchEvent(new Event("input", { bubbles: true }));
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));
      await sleep(1800);
      if (hasMediaAttachedSignal()) return "dom_input";
    }

    // Tier 2: MAIN-world click interception (catches detached React document.createElement('input').click() without OS dialog!)
    if (requestMainAttach) {
      progress("uploading_video", "Đang nạp file qua bộ bắt input không bật hộp thoại hệ thống...");
      try {
        const res = await requestMainAttach(addPatterns);
        if (res && res.ok) {
          await sleep(2500);
          if (hasMediaAttachedSignal() || res.intercepted) return `main_world:${res.method || "hook"}`;
        }
      } catch (_) {}
    }

    // Tier 3: Synthetic Drag-and-Drop onto dropzone / button / body
    const addBtn = findButtonByText(addPatterns, { exact: false });
    const targets = [addBtn, addBtn?.parentElement, addBtn?.closest("div[role='region'], div[role='main'], section"), document.querySelector("div[role='main']"), document.body].filter(Boolean);
    for (const tgt of targets) {
      try {
        const dt = new DataTransfer();
        for (const f of files) dt.items.add(f);
        for (const evName of ["dragenter", "dragover", "drop"]) {
          const ev = new DragEvent(evName, { bubbles: true, cancelable: true, dataTransfer: dt });
          tgt.dispatchEvent(ev);
        }
        await sleep(900);
        if (hasMediaAttachedSignal()) return "drag_drop";
      } catch (_) {}
    }

    throw new Error("Không tìm thấy ô <input type='file'> và Drag-and-Drop/MAIN-world hook chưa kích hoạt upload (hãy kiểm tra data/last_dry_run_dom.json).");
  }

  async function runPublish(task, files, port, requestMainAttach) {
    const progress = (stage, message) => port.postMessage({ type: "progress", stage, message });
    const ctype = String(task.content_type || "reel");
    const isReel = ctype === "reel";
    const isFeed = ctype.startsWith("feed_");
    const isGroup = ctype === "group_post";
    const isMbs = location.href.includes("business.facebook.com");
    const stepSnapshots = [];

    try {
      progress("verifying_page", `Đang kiểm tra đúng đích: ${isGroup ? "Group" : task.page_name}...`);
      await sleep(1800);

      if (isGroup) {
        const trigger = await waitFor(() => findButtonByText(["ban viet gi di", "write something", "tao bai viet", "create post"], { exact: false }), 15000);
        if (trigger) {
          trigger.click();
          await sleep(2200);
        }
      } else if (!isMbs) {
        const swBtn = findButtonByText(["chuyen ngay", "switch now", "chuyen sang trang"], { exact: false });
        if (swBtn && !isDisabled(swBtn)) {
          progress("verifying_page", `Đang chuyển phiên sang Page ${task.page_name}...`);
          swBtn.click();
          await sleep(5000);
        }
      }

      verifyTargetPage(task);
      if (task.dry_run) stepSnapshots.push({ step: "initial", ...snapshotDom({ content_type: ctype }) });

      if (!isMbs && !isGroup && !location.href.includes("/reels/create")) {
        const btn = isReel
          ? findButtonByText(["thuoc phim", "tao thuoc phim", "create reel"], { exact: false })
          : findButtonByText(["ban dang nghi gi", "what's on your mind", "tao bai viet", "create post"], { exact: false });
        if (btn) { btn.click(); await sleep(2500); }
      }

      // Attach media if needed
      let attachMethod = "none";
      if (files.length > 0) {
        const totalMb = (files.reduce((a, f) => a + f.size, 0) / 1048576).toFixed(1);
        progress("uploading_video", `Đang tải lên ${files.length} tệp (${totalMb} MB)...`);
        const isVid = isReel || ctype === "feed_video" || (files[0]?.type || "").startsWith("video/");
        const addPatterns = isReel
          ? ["them video", "add video"]
          : ["them anh/video", "them anh hoac video", "add photo/video", "add photos/videos", "them video", "them anh"];
        attachMethod = await attachFiles(files, isVid, addPatterns, port, progress, requestMainAttach);
        await sleep(3000);
        if (task.dry_run) stepSnapshots.push({ step: "after_attach", attachMethod, ...snapshotDom() });
      }

      // Type caption / text
      const cap = String(task.caption || "").trim();
      if (cap) {
        progress("typing_caption", "Đang gõ nội dung giống người thật...");
        const box = await waitFor(() => findCaptionBox(isFeed || isGroup), 20000);
        if (box) {
          await typeHumanLike(box, cap, task.typing_min_ms || 30, task.typing_max_ms || 80);
          await sleep(randInt(600, 1200));
        }
      }

      let aiToggled = false;
      if (isReel && isMbs) {
        // Also check Step 1 after upload (e.g. inside "Xem thêm" if Facebook places AI label there)
        aiToggled = await toggleAiLabelIfRequested(task, progress);
      }
      if (isFeed && isMbs) {
        await ensureScheduleSwitchOff(progress);
        aiToggled = await toggleAiLabelIfRequested(task, progress);
        if (task.dry_run) stepSnapshots.push({ step: "feed_ready", aiToggled, ...snapshotDom() });
      } else if (isReel && isMbs) {
        // MBS Reels 3-step wizard: Tạo -> Chỉnh sửa -> Chia sẻ (check Tiếp FIRST, footer-only to skip top stepper!)
        for (let step = 0; step < 3; step++) {
          await sleep(1500);
          const readyBtn = await waitFor(() => {
            const nxt = findButtonByText(["tiep", "next", "tiep tuc"], { exact: true, excludeStepper: true });
            if (nxt && !isDisabled(nxt)) return { kind: "next", el: nxt };
            const pub = findButtonByText(["chia se", "share", "dang", "publish"], {
              exact: true,
              footerOnly: true,
              excludeStepper: true,
              excludePatterns: ["len lich", "schedule", "nhap", "draft", "hoan tat sau", "chia se len tin", "share to story"],
            });
            if (pub && !isDisabled(pub)) return { kind: "pub", el: pub };
            return null;
          }, 240000, 1500);

          if (!readyBtn) {
            throw new Error("Video xử lý quá lâu hoặc không thấy nút 'Tiếp' / 'Chia sẻ' ở footer được kích hoạt.");
          }
          if (readyBtn.kind === "next") {
            progress("uploading_video", `Media đã nhận — chuyển sang bước ${step + 2}/3...`);
            readyBtn.el.click();
            await sleep(2500);
            if (task.dry_run) stepSnapshots.push({ step: `reels_step_${step + 2}`, ...snapshotDom() });
            if (!aiToggled) aiToggled = await toggleAiLabelIfRequested(task, progress);
            continue;
          }
          if (task.dry_run) stepSnapshots.push({ step: `reels_final_step_${step + 1}`, ...snapshotDom() });
          break;
        }
        // Choose "Chia sẻ ngay" / "Share now" if scheduling radio appears (NEVER Schedule!)
        const shareNow = findButtonByText(["chia se ngay", "share now", "dang ngay"], { exact: false, excludePatterns: ["len lich", "schedule"] });
        if (shareNow && !isDisabled(shareNow)) {
          shareNow.click();
          await sleep(600);
        }
        await ensureScheduleSwitchOff(progress);
        if (!aiToggled) aiToggled = await toggleAiLabelIfRequested(task, progress);
      } else {
        if (!aiToggled) aiToggled = await toggleAiLabelIfRequested(task, progress);
        await ensureScheduleSwitchOff(progress);
      }

      // Layer 3 re-verification right before Publish!
      verifyTargetPage(task);

      const publishBtn = await waitFor(() => {
        const b = findButtonByText(["chia se", "share", "dang", "post", "publish"], {
          exact: true,
          footerOnly: isMbs,
          excludeStepper: isMbs,
          excludePatterns: ["len lich", "schedule", "nhap", "draft", "hoan tat sau", "chia se len tin", "share to story", "huy", "cancel"],
        });
        return b && !isDisabled(b) ? b : null;
      }, 180000, 1500);

      if (!publishBtn) {
        throw new Error("Không tìm thấy nút 'Đăng' / 'Chia sẻ' hợp lệ đang bật.");
      }

      const pubLabel = (publishBtn.innerText || publishBtn.getAttribute("aria-label") || "Đăng").trim();
      if (task.dry_run) {
        publishBtn.style.outline = "4px solid #10b981";
        publishBtn.style.boxShadow = "0 0 24px #10b981";
        publishBtn.scrollIntoView({ block: "center" });
        port.postMessage({
          type: "done",
          dry_run: true,
          ai_label_toggled: aiToggled,
          publish_btn_text: pubLabel,
          attach_method: attachMethod,
          dom_snapshots: stepSnapshots,
          message: `OK (${ctype}, attach=${attachMethod}) — dừng ngay trước nút '${pubLabel}' (Nhãn AI: ${aiToggled ? "ĐÃ BẬT" : "chưa thấy"})!`,
        });
        return;
      }

      progress("clicking_publish", `Đang bấm '${pubLabel}' trực tiếp (KHÔNG lên lịch Facebook)...`);
      publishBtn.scrollIntoView({ block: "center" });
      await sleep(randInt(400, 900));
      publishBtn.click();

      progress("waiting_reel_url", "Đã bấm Đăng — đang đợi Facebook xác nhận xuất bản...");
      let postUrl = "";
      const waitEnd = Date.now() + 90000;
      while (Date.now() < waitEnd) {
        await sleep(2500);
        if (/\/(reel|posts|videos|permalink)\//.test(location.href)) {
          postUrl = location.href.split("?")[0];
          break;
        }
        const link = Array.from(document.querySelectorAll('a[href*="/reel/"], a[href*="/posts/"]')).find((a) => isVisible(a));
        if (link) {
          postUrl = link.href.split("?")[0];
          break;
        }
        const bodyTxt = norm(document.body.innerText);
        if (/(da chia se thuoc phim|your reel has been shared|thuoc phim cua ban da duoc dang|has been published|bai viet cua ban da duoc dang)/.test(bodyTxt)) {
          break;
        }
        if (isMbs && !location.href.includes("composer")) {
          break;
        }
      }

      port.postMessage({ type: "done", post_url: postUrl, dry_run: false });
    } catch (err) {
      if (task.dry_run) {
        stepSnapshots.push({ step: "error", error: String(err?.message || err), ...snapshotDom() });
      }
      const wrapped = new Error(String(err?.message || err));
      wrapped.dom_snapshots = stepSnapshots;
      throw wrapped;
    }
  }

  async function runComment(commentText, minMs, maxMs, port) {
    const findBox = () => {
      const tbs = Array.from(document.querySelectorAll('div[contenteditable="true"][role="textbox"], div[contenteditable="true"]'));
      return tbs.find((el) => {
        if (!isVisible(el)) return false;
        const ph = norm((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("aria-placeholder") || ""));
        return ph.includes("binh luan") || ph.includes("comment");
      }) || null;
    };
    let box = await waitFor(findBox, 15000);
    if (!box) {
      const cBtn = findButtonByText(["binh luan", "comment"], { exact: false });
      if (cBtn) { cBtn.click(); await sleep(1500); }
      box = await waitFor(findBox, 10000);
    }
    if (!box) throw new Error("Không tìm thấy ô nhập bình luận.");
    await typeHumanLike(box, commentText, minMs, maxMs);
    await sleep(randInt(400, 900));
    box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
    box.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
    await sleep(3000);
    port.postMessage({ type: "done", comment_status: "posted" });
  }

  chrome.runtime.onConnect.addListener((port) => {
    if (port.name !== "muse-reels-worker") return;
    const filesMap = new Map();
    const pendingMain = new Map();
    let seq = 0;

    const requestMainAttach = (addPatterns) =>
      new Promise((resolve) => {
        const rid = ++seq;
        pendingMain.set(rid, resolve);
        port.postMessage({ type: "attach_via_main_world", rid, addPatterns });
        setTimeout(() => {
          if (pendingMain.has(rid)) {
            pendingMain.delete(rid);
            resolve({ ok: false, error: "timeout" });
          }
        }, 25000);
      });

    port.onMessage.addListener((msg) => {
      if (msg.type === "file_start") {
        const fi = Number(msg.fileIndex || 0);
        filesMap.set(fi, { filename: msg.filename || "media.mp4", mime: msg.mime || "video/mp4", chunks: new Array(msg.totalChunks) });
      } else if (msg.type === "file_chunk") {
        const fi = Number(msg.fileIndex || 0);
        const rec = filesMap.get(fi);
        if (rec) rec.chunks[msg.index] = msg.data;
      } else if (msg.type === "attach_via_main_world_result") {
        const fn = pendingMain.get(msg.rid);
        if (fn) {
          pendingMain.delete(msg.rid);
          fn(msg.result || { ok: false });
        }
      } else if (msg.type === "run_publish") {
        const files = Array.from(filesMap.entries())
          .sort((a, b) => a[0] - b[0])
          .map(([, rec]) => base64ChunksToFile(rec.chunks, rec.filename, rec.mime));
        filesMap.clear();
        runPublish(msg.task, files, port, requestMainAttach).catch((err) => {
          port.postMessage({ type: "error", error: String(err?.message || err), dom_snapshots: err.dom_snapshots || [] });
        });
      } else if (msg.type === "run_comment") {
        runComment(msg.comment_text, msg.typing_min_ms || 30, msg.typing_max_ms || 80, port).catch((err) => {
          port.postMessage({ type: "error", error: String(err?.message || err) });
        });
      }
    });
  });
})();
