/* Muse Auto Upload — Meta Business Suite Inbox Reader & Single-Reply Worker
 * Target URL: https://business.facebook.com/latest/inbox/all?asset_id=...
 * Mode 1 (read-only): scans up to `limit` visible threads (comment + DM) into Studio.
 * Mode 2 (reply): finds the 1 matching thread by sender_name + message snippet, types
 *                 the user-approved draft with human-like pacing, and sends ONCE.
 */

(async () => {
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

  const cfg = window.__MUSE_INBOX_CFG__ || { mode: "read", limit: 25 };

  // Wait for inbox list pane
  for (let i = 0; i < 25; i++) {
    if (document.querySelector('[role="listitem"], [role="option"], [role="row"], [data-pagelet*="Inbox"]')) break;
    await sleep(500);
  }
  await sleep(1500);

  function collectThreadRows() {
    const cands = Array.from(document.querySelectorAll('div[role="button"], div[role="listitem"], div[role="option"], a[href*="/latest/inbox"]'));
    const out = [];
    const seen = new Set();
    for (const el of cands) {
      const r = el.getBoundingClientRect();
      // MBS thread list sits in the left-middle pane (roughly x: 60..520, height: 48..140)
      if (r.width < 160 || r.width > 520 || r.height < 42 || r.height > 150 || r.left < 40 || r.left > 520) continue;
      const lines = (el.innerText || "").split("\n").map((x) => x.trim()).filter(Boolean);
      if (lines.length < 2) continue;
      const sender = lines[0];
      const msg = lines.slice(1).filter((l) => !/^(\d+\s*(p|phút|giờ|ngày|m|h|d|tuần)|hôm qua|vừa xong)$/i.test(l)).join(" ");
      if (!sender || !msg || sender.length > 90) continue;
      const key = `${norm(sender)}|${norm(msg).slice(0, 60)}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const hasCmtHint = /(binh luan|comment|da binh luan)/i.test(norm(el.innerText + " " + (el.getAttribute("aria-label") || "")));
      const href = el.tagName === "A" ? el.href : (el.querySelector("a[href]")?.href || "");
      out.push({
        el,
        sender_name: sender,
        message_text: msg.slice(0, 600),
        channel: hasCmtHint || href.includes("facebook") && href.includes("comment") ? "comment" : "dm",
        post_ref: href || "",
      });
    }
    return out;
  }

  if (cfg.mode === "read") {
    const rows = collectThreadRows().slice(0, Number(cfg.limit || 25));
    return {
      ok: true,
      url: location.href,
      items: rows.map(({ el, ...rest }) => rest),
    };
  }

  if (cfg.mode === "reply") {
    const targetSender = norm(cfg.sender_name || "");
    const targetSnippet = norm(cfg.message_text || "").slice(0, 40);
    const replyText = String(cfg.reply_text || "").trim();
    if (!replyText) return { ok: false, error: "Nội dung trả lời trống." };
    const rows = collectThreadRows();
    const hit = rows.find((r) => targetSender && norm(r.sender_name).includes(targetSender) && (!targetSnippet || norm(r.message_text).includes(targetSnippet)))
      || rows.find((r) => targetSender && norm(r.sender_name).includes(targetSender));
    if (!hit) {
      return { ok: false, error: `Không tìm thấy hội thoại của '${cfg.sender_name}' trên màn hình MBS Inbox.` };
    }
    hit.el.scrollIntoView({ block: "center" });
    hit.el.click();
    await sleep(2000);

    // Find reply input (contenteditable or textarea on the right pane)
    let box = null;
    for (let i = 0; i < 20; i++) {
      const tbs = Array.from(document.querySelectorAll('div[contenteditable="true"], textarea, [role="textbox"]'));
      box = tbs.find((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 160 && r.height > 20 && r.left > 350;
      });
      if (box) break;
      await sleep(400);
    }
    if (!box) return { ok: false, error: "Không tìm thấy ô nhập trả lời trong MBS Inbox." };

    box.scrollIntoView({ block: "center" });
    box.click();
    box.focus();
    await sleep(randInt(250, 500));
    for (const ch of Array.from(replyText)) {
      if (box.tagName === "TEXTAREA") {
        box.value += ch;
        box.dispatchEvent(new Event("input", { bubbles: true }));
      } else {
        try { document.execCommand("insertText", false, ch); } catch (_) { box.textContent += ch; }
      }
      await sleep(randInt(25, 65));
    }
    await sleep(randInt(400, 900));

    // Try clicking Send button, fallback Enter
    const sendBtn = Array.from(document.querySelectorAll('div[role="button"], button')).find((b) => {
      const r = b.getBoundingClientRect();
      if (r.width === 0 || r.height === 0 || r.left < 400) return false;
      const t = norm(b.innerText || b.getAttribute("aria-label") || "");
      return t === "gui" || t === "send" || t.includes("nhan enter de gui");
    });
    if (sendBtn) {
      sendBtn.click();
    } else {
      box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
      box.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
    }
    await sleep(2500);
    return { ok: true, sent_to: hit.sender_name };
  }

  return { ok: false, error: "Chế độ không hợp lệ." };
})();
