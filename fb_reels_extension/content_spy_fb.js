/* Facebook Public Page Spy Reader (READ-ONLY — shared by Extension & CDP)
 * Reads ONLY public Reels (/reels/ or sk=reels_tab) or public Posts on a Fanpage.
 * Strictly capped at `window.__MUSE_SPY_LIMIT__` (default 20, max 30) with gentle pacing.
 * Does NOT read private Groups, comments' personal profiles, or UIDs.
 */

(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const limit = Math.max(5, Math.min(30, Number(window.__MUSE_SPY_LIMIT__ || 20)));
  const norm = (s) =>
    String(s || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/đ/g, "d")
      .replace(/Đ/g, "d")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();

  if (location.href.includes("/groups/")) {
    return { ok: false, error: "Chỉ hỗ trợ đọc Fanpage công khai — không quét Group.", posts: [] };
  }

  const h1 = document.querySelector("h1");
  const pageName = (h1 ? h1.innerText : document.title.replace(/\s*\|\s*Facebook.*$/i, "")).replace(/\s+/g, " ").trim();
  const isReelsTab = location.href.includes("/reels") || location.href.includes("sk=reels_tab");

  // Gentle scroll (max 6 rounds, 1.4s delay — human pace)
  for (let i = 0; i < 6; i++) {
    const cnt = isReelsTab
      ? document.querySelectorAll('a[href*="/reel/"]').length
      : document.querySelectorAll('[role="article"], a[href*="/posts/"]').length;
    if (cnt >= limit) break;
    window.scrollTo(0, document.body.scrollHeight);
    await sleep(1300 + Math.floor(Math.random() * 500));
  }
  window.scrollTo(0, 0);

  const posts = [];
  const seen = new Set();

  if (isReelsTab) {
    const links = Array.from(document.querySelectorAll('a[href*="/reel/"]'));
    for (const a of links) {
      const m = (a.href || "").match(/https:\/\/www\.facebook\.com\/reel\/\d+/);
      if (!m) continue;
      const purl = m[0];
      if (seen.has(purl)) continue;
      seen.add(purl);
      const card = a.closest("div")?.parentElement || a;
      const rawTxt = (card.innerText || a.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
      const lines = (a.innerText || card.innerText || "").split("\n").map((x) => x.trim()).filter(Boolean);
      const viewLine = lines.find((l) => /^\d[\d.,]*\s*(k|m|b|trieu|nghin|ngan|ng)?$/i.test(norm(l))) || "";
      const caption = lines.filter((l) => l !== viewLine && l.length > 6).join(" ").slice(0, 600) || (a.getAttribute("aria-label") || "").slice(0, 600);
      posts.push({ post_url: purl, content_type: "reel", views: viewLine, caption });
      if (posts.length >= limit) break;
    }
  } else {
    const articles = Array.from(document.querySelectorAll('[role="article"]'));
    for (const art of articles) {
      const link = art.querySelector('a[href*="/posts/"], a[href*="/reel/"], a[href*="/videos/"], a[href*="permalink"]');
      if (!link || !link.href) continue;
      const purl = link.href.split("?")[0];
      if (seen.has(purl)) continue;
      seen.add(purl);
      const msgEl = art.querySelector('[data-ad-preview="message"], [data-ad-comet-preview="message"], div[dir="auto"]');
      const caption = (msgEl ? msgEl.innerText : art.innerText || "").replace(/\s+/g, " ").trim().slice(0, 800);
      const fullTxt = norm(art.innerText || "");
      const mViews = fullTxt.match(/(\d[\d.,]*\s*(?:k|m|trieu|nghin|ngan)?)\s*(?:luot xem|views)/);
      const mCmt = fullTxt.match(/(\d[\d.,]*\s*(?:k|m)?)\s*(?:binh luan|comments)/);
      const mShr = fullTxt.match(/(\d[\d.,]*\s*(?:k|m)?)\s*(?:luot chia se|shares)/);
      const pubStr = (link.innerText || link.getAttribute("aria-label") || "").trim().slice(0, 50);
      posts.push({
        post_url: purl,
        content_type: purl.includes("/reel/") ? "reel" : "post",
        caption,
        views: mViews ? mViews[1] : "",
        comments: mCmt ? mCmt[1] : "",
        shares: mShr ? mShr[1] : "",
        published_str: pubStr,
      });
      if (posts.length >= limit) break;
    }
  }

  return { ok: true, source_page_url: location.href, source_page_name: pageName, posts };
})();
