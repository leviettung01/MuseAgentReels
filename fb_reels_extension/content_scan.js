/* Page Scanner v2.0 — Whitelist-Only Facebook / Meta Business Suite Page Scanner.
 * Co-designed with live Chrome DOM verification (Antigravity + Meta Muse AI).
 *
 * STRICT RULES (zero junk / zero unrelated public Pages):
 *  1. NEVER discover or create a new Page from <script type="application/json">.
 *  2. Discovery is 100% strict DOM whitelist on ONLY two official surfaces:
 *     - Mode 1: www.facebook.com/pages/?category=your_pages
 *       Anchors bottom-up from strict management action controls ("Tạo bài viết" /
 *       "Create post" / "Quảng cáo" page_id= / "Chuyển ngay") inside div[role="main"],
 *       requiring an avatar + clean Page title link + single-card boundary.
 *       Extracts mbs_asset_id from "Quảng cáo" (?page_id=...) and "Tin nhắn" (?asset_id=...).
 *     - Mode 2: business.facebook.com/latest/* (MBS Asset Switcher)
 *       Opens the top-left [role="combobox"] ("Facebook <Page>"), anchors the role-less
 *       popover strictly via its search textbox ("Tìm kiếm tài sản doanh nghiệp" /
 *       "Search business assets"), iterates EVERY left-column group (BM & Personal),
 *       and incrementally scrolls the virtualized right column collecting ONLY
 *       [role="row"] > [role="gridcell"] > [role="radio"] rows whose subtitle explicitly
 *       contains "Trang Facebook" / "Facebook Page" (supports bundled IG+FB, rejects
 *       IG-only / WhatsApp / Ad Accounts / Pixels).
 *  3. JSON is used ONLY for read-only enrichment of ALREADY-WHITELISTED items:
 *     - Look up NPE fb_page_id (615.../1000...) ONLY when delegate_page.id or
 *       profile_plus_delegate_page_id matches a whitelisted card's mbs_asset_id.
 *     - Look up business_id ONLY when a Business/BusinessAccount node's exact normalized
 *       name matches a whitelisted MBS left-column BM group name.
 *     - Look up mbs_asset_id for an MBS-only Page ONLY on exact normalized name +
 *       explicit "page" asset_type/__typename (no default fallback to "page"!).
 */

(async () => {
  const t0 = Date.now();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const norm = (s) =>
    String(s || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/đ/g, "d")
      .replace(/Đ/g, "d")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();

  const stripParen = (s) => {
    const t = String(s || "").trim();
    const m = t.match(/^(.{3,}?)\s*\([^()]{2,}\)\s*$/);
    return m ? m[1].trim() : t;
  };

  const isGoodId = (id) => /^\d{8,22}$/.test(String(id || "").trim());

  const accName = (el) => {
    if (!el) return "";
    const parts = [];
    const al = el.getAttribute("aria-label");
    if (al) parts.push(al);
    const alb = (el.getAttribute("aria-labelledby") || "").trim();
    if (alb) {
      for (const id of alb.split(/\s+/)) {
        const ref = document.getElementById(id);
        if (ref) parts.push(ref.innerText || ref.textContent || "");
      }
    }
    const ph = el.getAttribute("placeholder");
    if (ph) parts.push(ph);
    parts.push(el.innerText || "");
    return norm(parts.join(" "));
  };

  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none" && parseFloat(st.opacity || "1") > 0.01;
  };

  const JUNK_EXACT = new Set([
    "trang chu", "home", "tao", "create", "tao bai viet", "create post", "tao thuoc phim", "create reel",
    "tao trang moi", "create new page", "tao quang cao", "create ad", "quang cao", "quang ba", "promote", "boost",
    "advertise", "chuyen ngay", "chuyen", "switch now", "switch", "xem them", "see more", "xem tat ca", "see all",
    "hien thi them", "show more", "xem trang", "view page", "quan ly", "manage", "cai dat", "settings",
    "hop thu", "inbox", "thong bao", "notifications", "thong tin chi tiet", "insights", "tin nhan", "messages",
    "gui tin nhan", "send message", "trang", "pages", "trang cua ban", "your pages", "trang ban quan ly",
    "pages you manage", "meta business suite", "business suite", "tai khoan kinh doanh", "business accounts",
    "tai khoan cua ban", "your account", "tim kiem", "search", "facebook", "meta", "instagram", "whatsapp",
    "messenger", "threads", "dang", "post", "menu", "them", "more", "tro giup", "help",
    "trang facebook", "facebook page", "trang instagram", "instagram account",
  ]);

  const BAD_TITLE_HREF = [
    "/ad_center", "/ads/", "/adsmanager", "/boost", "/promote", "/composer", "/reels_composer",
    "/inbox", "/messages", "/insights", "/settings", "/notifications", "/help", "/policies",
    "/privacy", "/terms", "/billing", "/payments", "/events", "/groups/", "/marketplace",
    "/gaming", "/friends", "/watch", "/photo", "/photos", "/videos", "/posts/", "/story",
    "/stories", "/pages/creation", "/pages/category", "category=invites", "category=liked", "category=top", "category=discover",
    "/sharer", "/share.php", "/dialog/", "/login", "/recover", "l.facebook.com",
    "/monetization", "/content_calendar", "/planner", "/latest/",
  ];

  const FORBIDDEN_SECTION_RE = /^(loi moi|trang duoc moi|invites|page invites|trang ban thich|liked pages|goi y|suggested|kham pha|discover)/i;

  function isJunkName(raw) {
    const s = String(raw || "").split("\n")[0].replace(/\s+/g, " ").trim();
    if (!s || s.length < 2 || s.length > 120) return true;
    if (/^https?:\/\//i.test(s)) return true;
    const n = norm(s);
    if (!n || JUNK_EXACT.has(n)) return true;
    if (/^\d[\d.,\s]*(k|m|b|trieu|nghin|ngan|ng)?$/i.test(n)) return true;
    if (/^\d+\s*(tai san|assets?|thong bao|tin nhan|luot thich|nguoi theo doi|followers?|notifications?|messages?|likes?|new)\b/i.test(n)) return true;
    return false;
  }

  function unwrapUrl(raw) {
    try {
      const u = new URL(raw, location.origin);
      if (u.hostname === "l.facebook.com" && u.searchParams.get("u")) {
        return new URL(u.searchParams.get("u"));
      }
      return u;
    } catch (_) {
      return null;
    }
  }

  function cleanFbPageUrl(raw) {
    const u = unwrapUrl(raw);
    if (!u || !u.hostname.includes("facebook.com") || u.hostname.includes("business.facebook.com")) {
      return { url: "", vanity: "", profileId: "" };
    }
    const p = u.pathname.replace(/\/+$/, "");
    if (p === "/profile.php") {
      const id = (u.searchParams.get("id") || "").trim();
      if (isGoodId(id)) return { url: `https://www.facebook.com/profile.php?id=${id}`, vanity: "", profileId: id };
      return { url: "", vanity: "", profileId: "" };
    }
    const mNum = p.match(/^\/(?:pages\/[^/]+\/|people\/[^/]+\/)?(\d{8,22})$/);
    if (mNum) {
      return { url: `https://www.facebook.com/${mNum[1]}`, vanity: "", profileId: mNum[1] };
    }
    const segs = p.split("/").filter(Boolean);
    if (segs.length >= 1) {
      const slug = segs[0];
      if (!slug || /^(pages|people|profile\.php|settings|help|ads|ad_center|business|home|watch|groups|events|marketplace|gaming|friends|bookmarks|messages|notifications|reel|reels|story|stories|photo|photos|videos|login|recover)$/i.test(slug)) {
        return { url: "", vanity: "", profileId: "" };
      }
      return { url: `https://www.facebook.com/${slug}`, vanity: slug.toLowerCase(), profileId: "" };
    }
    return { url: "", vanity: "", profileId: "" };
  }

  function getScrollables(root = document.body) {
    const out = [];
    if (root === document.body) out.push(document.scrollingElement || document.documentElement);
    const all = Array.from(root.querySelectorAll("div"));
    for (const el of all) {
      if (el.scrollHeight > el.clientHeight + 40 && el.clientHeight > 120) {
        const st = getComputedStyle(el);
        if (/(auto|scroll|overlay)/.test(st.overflowY)) out.push(el);
      }
    }
    return out;
  }

  // Strictly READ-ONLY enrichment of already-whitelisted IDs/names from SSR JSON.
  // NEVER adds or creates any Page!
  function enrichFromEmbeddedJson({ wantedAssetIds = new Set(), wantedBmNames = new Map(), wantedMbsOnlyNames = new Map() }) {
    const assetToNpe = new Map();
    const bmNameToId = new Map();
    const mbsNameToAsset = new Map();

    const needleList = [];
    wantedAssetIds.forEach((id) => needleList.push(id));
    if (!needleList.length && !wantedBmNames.size && !wantedMbsOnlyNames.size) {
      return { assetToNpe, bmNameToId, mbsNameToAsset };
    }

    const scripts = Array.from(document.querySelectorAll('script[type="application/json"]'));
    const visited = new WeakSet();

    function walk(node, depth) {
      if (!node || typeof node !== "object" || depth > 28 || visited.has(node)) return;
      visited.add(node);
      if (Array.isArray(node)) {
        for (let i = 0; i < node.length; i++) walk(node[i], depth + 1);
        return;
      }

      // 1) asset_id -> NPE fb_page_id (615.../1000...)
      if (wantedAssetIds.size) {
        const delId = String((node.delegate_page && node.delegate_page.id) || node.profile_plus_delegate_page_id || "").trim();
        if (delId && wantedAssetIds.has(delId) && !assetToNpe.has(delId)) {
          const nid = String(node.id || "").trim();
          if (isGoodId(nid) && nid !== delId && /^(615|1000)/.test(nid)) {
            assetToNpe.set(delId, nid);
          }
        }
      }

      // 2) exact whitelisted BM name -> business_id
      if (wantedBmNames.size && typeof node.name === "string") {
        const tn = String(node.__typename || "");
        const nn = norm(node.name);
        if (wantedBmNames.has(nn) && !bmNameToId.has(nn)) {
          const isBizNode = tn === "Business" || tn === "BusinessAccount" || tn === "ExtendedCreditAllocationConfig" || tn === "XFBBusiness";
          const candId = String(node.business_id || (isBizNode ? node.id : "") || "").trim();
          if (isGoodId(candId)) {
            bmNameToId.set(nn, candId);
          }
        }
      }

      // 3) exact whitelisted MBS-only Page name -> mbs_asset_id (ONLY explicit page type, NO default "page"!)
      if (wantedMbsOnlyNames.size && typeof node.name === "string") {
        const nn = norm(node.name);
        if (wantedMbsOnlyNames.has(nn) && !mbsNameToAsset.has(nn)) {
          const tn = String(node.__typename || "");
          const at = String(node.asset_type || "");
          const isExplicitPage = /page/i.test(at) || tn === "Page" || tn === "FBPage" || Boolean(node.delegate_page && isGoodId(node.delegate_page.id));
          if (isExplicitPage) {
            const candAid = String((node.delegate_page && node.delegate_page.id) || node.asset_id || node.page_id || (tn === "Page" ? node.id : "") || "").trim();
            if (isGoodId(candAid)) {
              mbsNameToAsset.set(nn, candAid);
            }
          }
        }
      }

      for (const v of Object.values(node)) {
        if (v && typeof v === "object") walk(v, depth + 1);
      }
    }

    const asciiEscape = (s) =>
      String(s || "").replace(/[^\x20-\x7e]/g, (ch) => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0"));

    const textMayContainName = (txt, txtLower, orig) => {
      if (!orig) return false;
      if (txtLower.includes(orig.toLowerCase())) return true;
      const esc = asciiEscape(orig).toLowerCase();
      if (esc !== orig.toLowerCase() && txtLower.includes(esc)) return true;
      const asciiWords = norm(orig).split(/[^a-z0-9]+/).filter((w) => w.length >= 4);
      if (asciiWords.length && asciiWords.every((w) => txtLower.includes(w))) return true;
      return false;
    };

    for (const sc of scripts) {
      const txt = sc.textContent || "";
      if (txt.length < 40 || txt.length > 10_000_000) continue;
      let relevant = false;
      for (const id of needleList) {
        if (txt.includes(id)) { relevant = true; break; }
      }
      if (!relevant && wantedBmNames.size) {
        if (/(Business|BusinessAccount|business_id)/i.test(txt)) {
          const tl = txt.toLowerCase();
          for (const orig of wantedBmNames.values()) {
            if (textMayContainName(txt, tl, orig)) { relevant = true; break; }
          }
        }
      }
      if (!relevant && wantedMbsOnlyNames.size) {
        if (/(asset_id|delegate_page|"__typename":"Page"|asset_type)/i.test(txt)) {
          const tl = txt.toLowerCase();
          for (const orig of wantedMbsOnlyNames.values()) {
            if (textMayContainName(txt, tl, orig)) { relevant = true; break; }
          }
        }
      }
      if (!relevant) continue;
      try {
        walk(JSON.parse(txt), 0);
      } catch (_) {}
    }

    return { assetToNpe, bmNameToId, mbsNameToAsset };
  }

  const host = location.hostname;
  const path = location.pathname;
  const searchParams = new URLSearchParams(location.search);
  const debug = { url: location.href, mode: "unsupported", scrolls: 0, cards_found: 0, enriched_fb_ids: 0, enriched_bm_ids: 0, enriched_mbs_ids: 0 };
  const warnings = [];
  const groupsSummary = [];
  const discoveredBmIds = new Set();

  // ============================================================================
  // MODE 1: www.facebook.com/pages/?category=your_pages
  // ============================================================================
  const cat = norm(searchParams.get("category") || "");
  if (host.includes("www.facebook.com") && path.includes("/pages") && !/^(invites|liked|discover|top)$/.test(cat)) {
    debug.mode = "your_pages";
    const main = document.querySelector('div[role="main"]') || document.body;

    const isCreatePostBtn = (el) => {
      const t = accName(el);
      return /^(tao bai viet|create post)$/.test(t);
    };
    const isManageActionEl = (el) => {
      if (!isVisible(el)) return false;
      const t = accName(el);
      if (/^(tao bai viet|create post|chuyen ngay|switch now|quang cao|quang ba|promote|advertise)$/.test(t)) return true;
      if (el.tagName === "A" && el.href && /[?&](page_id|asset_id)=\d{8,22}/.test(el.href)) return true;
      return false;
    };

    const countActionAnchors = () => {
      const els = main.querySelectorAll('button, [role="button"], a[href]');
      let c = 0;
      for (const el of els) {
        if (isCreatePostBtn(el)) c++;
        else if (el.tagName === "A" && el.href && /[?&]page_id=\d{8,22}/.test(el.href)) c++;
      }
      return c;
    };

    // Scroll & click "Xem thêm" / "See more" until anchor count stabilizes for 3 consecutive ticks
    let stableTicks = 0;
    let lastCount = -1;
    for (let i = 0; i < 36; i++) {
      const btns = Array.from(main.querySelectorAll('button, [role="button"]'));
      for (const b of btns) {
        if (!isVisible(b)) continue;
        const t = norm(b.innerText);
        if (/^(xem them trang|see more pages|hien thi them|show more|xem tat ca trang|see all pages)$/.test(t)) {
          try { b.click(); await sleep(800); } catch (_) {}
        }
      }
      for (const sc of getScrollables(document.body)) {
        try { sc.scrollTop = sc.scrollHeight; } catch (_) {}
      }
      window.scrollTo(0, document.body.scrollHeight);
      debug.scrolls++;
      await sleep(950);
      const curCount = countActionAnchors();
      if (curCount === lastCount && curCount > 0) {
        stableTicks++;
        if (stableTicks >= 3) break;
      } else if (curCount === 0 && i >= 6) {
        break;
      } else {
        stableTicks = 0;
        lastCount = curCount;
      }
    }
    window.scrollTo(0, 0);
    await sleep(300);

    // Detect if a forbidden section heading ("Lời mời" / "Gợi ý" / "Trang bạn thích") exists inside main
    let forbiddenTop = Infinity;
    for (const el of Array.from(main.querySelectorAll("span, div, h2, h3, h4"))) {
      if (el.children.length > 0) continue;
      const t = norm(el.innerText);
      if (t && t.length < 40 && FORBIDDEN_SECTION_RE.test(t) && isVisible(el)) {
        const y = el.getBoundingClientRect().top + window.scrollY;
        if (y > 200 && y < forbiddenTop) forbiddenTop = y;
      }
    }

    function isGoodTitleLink(a) {
      if (!a || !a.href) return false;
      const href = a.href;
      if (!href.includes("facebook.com/") || href.includes("business.facebook.com")) return false;
      if (BAD_TITLE_HREF.some((bp) => href.includes(bp))) return false;
      const txt = (a.innerText || "").split("\n")[0].replace(/\s+/g, " ").trim();
      if (isJunkName(txt)) return false;
      const cleaned = cleanFbPageUrl(href);
      return Boolean(cleaned.url);
    }

    function countDistinctCreateBtns(container) {
      const btns = container.querySelectorAll('button, [role="button"]');
      let n = 0;
      for (const b of btns) {
        if (isCreatePostBtn(b)) n++;
      }
      return n;
    }

    function countDistinctPageIdLinks(container) {
      const ids = new Set();
      for (const a of container.querySelectorAll('a[href]')) {
        const m = (a.href || "").match(/[?&]page_id=(\d{8,22})/);
        if (m) ids.add(m[1]);
      }
      return ids.size;
    }

    const anchors = Array.from(main.querySelectorAll('button, [role="button"], a[href]')).filter(isManageActionEl);
    const seenCards = new WeakSet();
    const cards = [];

    for (const act of anchors) {
      const actY = act.getBoundingClientRect().top + window.scrollY;
      if (actY >= forbiddenTop) continue;

      let cur = act.parentElement;
      let matched = null;
      for (let up = 0; up < 9 && cur && cur !== main && cur !== document.body; up++) {
        // Stop immediately if this container spans multiple cards
        if (countDistinctCreateBtns(cur) > 1 || countDistinctPageIdLinks(cur) > 1) break;
        const hasAvatar = Boolean(cur.querySelector('svg image, img[src*="scontent"], img[width], img[height], image'));
        if (!hasAvatar) { cur = cur.parentElement; continue; }
        const titleLink = Array.from(cur.querySelectorAll("a[href]")).find(isGoodTitleLink);
        if (titleLink) {
          matched = { card: cur, titleLink };
          break;
        }
        cur = cur.parentElement;
      }
      if (!matched || seenCards.has(matched.card)) continue;
      // Also verify we didn't match an ancestor/descendant of another matched card by checking if a parent was already seen
      let ancestorSeen = false;
      let p = matched.card.parentElement;
      while (p && p !== main) {
        if (seenCards.has(p)) { ancestorSeen = true; break; }
        p = p.parentElement;
      }
      if (ancestorSeen) continue;
      seenCards.add(matched.card);

      const { card, titleLink } = matched;
      const pageName = (titleLink.innerText || "").split("\n")[0].replace(/\s+/g, " ").trim();
      if (isJunkName(pageName)) continue;

      const cleaned = cleanFbPageUrl(titleLink.href);
      let mbsAssetId = "";
      let bmId = "";
      let hasCreatePost = false;

      for (const b of card.querySelectorAll('button, [role="button"]')) {
        if (isCreatePostBtn(b)) { hasCreatePost = true; break; }
      }

      // Extract mbs_asset_id strictly from "Quảng cáo" (?page_id=...) and "Tin nhắn"/MBS (?asset_id=...) inside THIS card
      for (const sa of card.querySelectorAll("a[href]")) {
        const u = unwrapUrl(sa.href);
        if (!u) continue;
        const pid = (u.searchParams.get("page_id") || "").trim();
        const aid = (u.searchParams.get("asset_id") || "").trim();
        const bid = (u.searchParams.get("business_id") || "").trim();
        if (isGoodId(pid) && !mbsAssetId) mbsAssetId = pid;
        if (isGoodId(aid) && !mbsAssetId) mbsAssetId = aid;
        if (isGoodId(bid) && !bmId) { bmId = bid; discoveredBmIds.add(bid); }
      }

      // Require at least an explicit ID (mbsAssetId or profileId) OR a "Tạo bài viết" button + clean vanity URL
      if (!mbsAssetId && !cleaned.profileId && !(hasCreatePost && cleaned.vanity)) continue;

      cards.push({
        page_name: pageName,
        base_name: stripParen(pageName),
        fb_page_id: cleaned.profileId || "",
        mbs_asset_id: mbsAssetId || "",
        bm_id: bmId || "",
        bm_name: "",
        account_owner: "",
        is_bm: Boolean(bmId),
        page_url: cleaned.url,
        vanity_slug: cleaned.vanity,
        has_instagram: false,
        has_create_post_btn: hasCreatePost,
        sources: ["your_pages"],
      });
    }

    // Deduplicate cards by mbs_asset_id / vanity_slug / fb_page_id / exact norm(page_name)
    const uniqMap = new Map();
    for (const c of cards) {
      const k = c.mbs_asset_id ? `aid:${c.mbs_asset_id}` : (c.fb_page_id ? `fid:${c.fb_page_id}` : (c.vanity_slug ? `van:${c.vanity_slug}` : `nm:${norm(c.page_name)}`));
      const ex = uniqMap.get(k);
      if (!ex) {
        uniqMap.set(k, c);
      } else {
        if (!ex.mbs_asset_id && c.mbs_asset_id) ex.mbs_asset_id = c.mbs_asset_id;
        if (!ex.fb_page_id && c.fb_page_id) ex.fb_page_id = c.fb_page_id;
        if (!ex.vanity_slug && c.vanity_slug) { ex.vanity_slug = c.vanity_slug; ex.page_url = c.page_url; }
        if (!ex.bm_id && c.bm_id) ex.bm_id = c.bm_id;
        ex.has_create_post_btn = ex.has_create_post_btn || c.has_create_post_btn;
      }
    }
    const finalPages = Array.from(uniqMap.values());
    debug.cards_found = finalPages.length;

    // Strict ID-anchored enrichment: fill NPE fb_page_id (615.../1000...) ONLY for whitelisted mbs_asset_ids
    const wantedAssetIds = new Set(finalPages.filter((p) => p.mbs_asset_id && !p.fb_page_id).map((p) => p.mbs_asset_id));
    if (wantedAssetIds.size) {
      const { assetToNpe } = enrichFromEmbeddedJson({ wantedAssetIds });
      for (const p of finalPages) {
        if (p.mbs_asset_id && !p.fb_page_id && assetToNpe.has(p.mbs_asset_id)) {
          p.fb_page_id = assetToNpe.get(p.mbs_asset_id);
          debug.enriched_fb_ids++;
        }
      }
    }

    if (finalPages.length === 0) {
      warnings.push("Không tìm thấy card Page hợp lệ trên facebook.com/pages/?category=your_pages (kiểm tra lại đã đăng nhập đúng nick chưa hoặc đổi ngôn ngữ/giao diện).");
    }

    debug.elapsed_ms = Date.now() - t0;
    return {
      scanner_version: "2.0",
      source: "your_pages",
      pages: finalPages,
      groups_summary: groupsSummary,
      bm_ids: Array.from(discoveredBmIds),
      warnings,
      debug,
    };
  }

  // ============================================================================
  // MODE 2: business.facebook.com/latest/* (MBS Asset Switcher ONLY)
  // ============================================================================
  if (host.includes("business.facebook.com") && !path.includes("/settings")) {
    debug.mode = "mbs_switcher";
    const curUrlAssetId = (searchParams.get("asset_id") || "").trim();
    const curUrlBmId = (searchParams.get("business_id") || "").trim();
    if (isGoodId(curUrlBmId)) discoveredBmIds.add(curUrlBmId);

    const findSwitcherBtn = () => {
      const cands = Array.from(document.querySelectorAll('[role="combobox"]')).filter((el) => {
        if (!isVisible(el)) return false;
        const r = el.getBoundingClientRect();
        return r.top >= 0 && r.top <= 180 && r.left >= 0 && r.left <= 340 && r.width >= 70 && r.height >= 24;
      });
      if (!cands.length) return null;
      const byFb = cands.find((el) => /facebook/.test(accName(el)));
      return byFb || cands[0];
    };

    const findSearchInput = () => {
      const inputs = Array.from(document.querySelectorAll('input, [role="textbox"], [role="searchbox"]')).filter(isVisible);
      // Primary: exact MBS asset switcher placeholder/label
      let hit = inputs.find((el) => {
        const an = accName(el);
        return /tim kiem tai san|search business assets|search assets|search for business assets/.test(an);
      });
      if (hit) return hit;
      // Secondary: visible search input near top-left after clicking switcher
      hit = inputs.find((el) => {
        const r = el.getBoundingClientRect();
        const an = accName(el);
        return r.left < 520 && r.top < 320 && /(tim kiem|search)/.test(an);
      });
      return hit || null;
    };

    const findPopoverFromInput = (inp) => {
      if (!inp) return null;
      let cur = inp.parentElement;
      for (let up = 0; up < 10 && cur && cur !== document.body; up++) {
        const r = cur.getBoundingClientRect();
        const rows = cur.querySelectorAll('[role="row"]').length;
        const radios = cur.querySelectorAll('[role="radio"]').length;
        if (r.width >= 280 && r.width < window.innerWidth * 0.9 && r.height >= 160 && (rows >= 2 || radios >= 1)) {
          // Climb 1-2 more levels if the right column (radios) isn't inside yet
          if (radios >= 1) return cur;
          let probe = cur.parentElement;
          for (let k = 0; k < 4 && probe && probe !== document.body; k++) {
            const pr = probe.getBoundingClientRect();
            if (pr.width >= window.innerWidth * 0.92) break;
            if (probe.querySelectorAll('[role="radio"]').length >= 1) return probe;
            probe = probe.parentElement;
          }
          return cur;
        }
        cur = cur.parentElement;
      }
      return null;
    };

    const switcher = findSwitcherBtn();
    let initialActivePageName = "";
    if (switcher) {
      const swTxt = (switcher.innerText || "").split("\n").map((x) => x.trim()).filter(Boolean);
      const swAcc = accName(switcher);
      if (swTxt.length) {
        const nonFb = swTxt.find((x) => norm(x) !== "facebook");
        initialActivePageName = nonFb || swTxt[0];
      } else if (swAcc.startsWith("facebook ")) {
        initialActivePageName = swAcc.slice("facebook ".length).trim();
      }
    } else {
      warnings.push("Không tìm thấy nút combobox chuyển tài sản (MBS Asset Switcher) ở góc trên trái.");
    }

    const ensurePopoverOpen = async () => {
      let inp = findSearchInput();
      if (inp) {
        const pop = findPopoverFromInput(inp);
        if (pop) return pop;
      }
      const btn = findSwitcherBtn();
      if (!btn) return null;
      try { btn.click(); } catch (_) {}
      for (let i = 0; i < 20; i++) {
        await sleep(250);
        inp = findSearchInput();
        if (inp) {
          const pop = findPopoverFromInput(inp);
          if (pop) return pop;
        }
      }
      return null;
    };

    const collectedPages = new Map();
    const wantedBmNames = new Map();

    const pop0 = switcher ? await ensurePopoverOpen() : null;
    if (!pop0 && switcher) {
      warnings.push("Đã bấm MBS Asset Switcher nhưng không thấy ô 'Tìm kiếm tài sản doanh nghiệp'.");
    }

    if (pop0) {
      await sleep(500);
      const parseGroupRowInfo = (row, sectionKind) => {
        const rawText = (row.innerText || "").trim();
        if (!rawText) return null;
        const cntRe = /\(?\s*(\d+)\s*(?:tài sản|tai san|assets?)\s*\)?/i;
        const mCnt = rawText.match(cntRe);
        if (!mCnt) return null; // skip pure section headers without asset count
        const expected = parseInt(mCnt[1], 10) || 0;
        const lines = rawText
          .split("\n")
          .map((x) => x.replace(cntRe, "").replace(/[·•|,\-–—]+$/g, "").trim())
          .filter(Boolean);
        const label = lines.find((ln) => {
          const n = norm(ln);
          if (!n) return false;
          if (/^(tai khoan kinh doanh|business accounts?|tai khoan cua ban|your account|business portfolios?|danh muc kinh doanh)$/.test(n)) return false;
          return true;
        });
        if (!label) return null;
        return {
          label,
          normLabel: norm(label),
          expected,
          is_bm: sectionKind !== "personal",
        };
      };

      const detectSectionHeaders = (pop) => {
        let personalTop = Infinity;
        let bizTop = Infinity;
        for (const el of pop.querySelectorAll("span, div, h3, h4, h5")) {
          if (el.children.length > 1 || !isVisible(el)) continue;
          const rawT = (el.innerText || "").trim();
          if (!rawT || rawT.length > 48) continue;
          const n = norm(rawT);
          const y = el.getBoundingClientRect().top;
          if (/^(tai khoan cua ban|your account|personal account)$/.test(n)) {
            if (y < personalTop) personalTop = y;
          } else if (/^(tai khoan kinh doanh|business accounts?|danh muc kinh doanh|business portfolios?)$/.test(n)) {
            if (y < bizTop) bizTop = y;
          }
        }
        return { personalTop, bizTop };
      };

      const getLeftRows = (pop) => {
        const allRows = Array.from(pop.querySelectorAll('[role="row"]')).filter(isVisible);
        const { personalTop, bizTop } = detectSectionHeaders(pop);
        const left = [];
        for (const r of allRows) {
          if (r.querySelector('[role="radio"]')) continue; // right column row
          if (!r.querySelector('[role="gridcell"]')) continue;
          const rect = r.getBoundingClientRect();
          // Determine section by comparing y against "Tài khoản của bạn" vs "Tài khoản kinh doanh"
          let sec = "business";
          if (personalTop < Infinity && rect.top > personalTop) {
            if (bizTop < personalTop || rect.top < bizTop) sec = "personal";
          } else if (bizTop === Infinity && personalTop === Infinity) {
            // Single unlabelled personal section if no BM header exists and only 1 row
            sec = "unknown";
          }
          const info = parseGroupRowInfo(r, sec);
          if (info) left.push({ el: r, info });
        }
        if (left.length === 1 && bizTop === Infinity && personalTop === Infinity) {
          left[0].info.is_bm = false;
        }
        return left;
      };

      const getRightScroller = (pop) => {
        const firstRadio = pop.querySelector('[role="radio"]');
        if (firstRadio) {
          let cur = firstRadio.parentElement;
          while (cur && cur !== pop) {
            const st = getComputedStyle(cur);
            if (/(auto|scroll|overlay)/.test(st.overflowY) && cur.scrollHeight >= cur.clientHeight) {
              return cur;
            }
            cur = cur.parentElement;
          }
        }
        const grids = Array.from(pop.querySelectorAll('[role="grid"]')).filter(isVisible);
        if (grids.length >= 2) {
          grids.sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
          return grids[grids.length - 1];
        }
        return pop;
      };

      const harvestRightRows = (pop, groupInfo, bucket) => {
        let added = 0;
        const rows = Array.from(pop.querySelectorAll('[role="row"]')).filter((r) => isVisible(r) && r.querySelector('[role="radio"]'));
        for (const r of rows) {
          const h4 = r.querySelector('h4, h3, [role="heading"]');
          const lines = (r.innerText || "").split("\n").map((x) => x.trim()).filter(Boolean);
          const name = (h4 ? (h4.innerText || "").split("\n")[0] : (lines[0] || "")).replace(/\s+/g, " ").trim();
          if (isJunkName(name)) continue;

          // Subtitle = lines other than the exact title line
          const subLines = lines.filter((ln) => norm(ln) !== norm(name) && norm(ln) !== "facebook");
          const subtitle = norm(subLines.join(" "));
          // STRICT: must explicitly say "Trang Facebook" or "Facebook Page" (allows bundled IG!)
          if (!/(trang facebook|facebook page)/.test(subtitle)) continue;

          const hasInstagram = /instagram/.test(subtitle);
          let aid = "";
          let bid = "";
          for (const a of r.querySelectorAll("a[href]")) {
            const u = unwrapUrl(a.href);
            if (!u) continue;
            const ca = (u.searchParams.get("asset_id") || "").trim();
            const cb = (u.searchParams.get("business_id") || "").trim();
            if (isGoodId(ca) && !aid) aid = ca;
            if (isGoodId(cb) && !bid) bid = cb;
          }

          const gKey = `${norm(name)}|${groupInfo.is_bm ? groupInfo.normLabel : "personal"}`;
          if (!bucket.has(gKey)) {
            bucket.set(gKey, {
              page_name: name,
              base_name: stripParen(name),
              fb_page_id: "",
              mbs_asset_id: aid,
              bm_id: bid,
              bm_name: groupInfo.is_bm ? groupInfo.label : "",
              account_owner: groupInfo.is_bm ? "" : groupInfo.label,
              is_bm: groupInfo.is_bm,
              page_url: "",
              vanity_slug: "",
              has_instagram: hasInstagram,
              sources: ["mbs_switcher"],
            });
            added++;
          }
        }
        return added;
      };

      // Discover all left-column groups (scroll left grid if many BMs)
      const discoveredGroups = new Map();
      const leftInitial = getLeftRows(pop0);
      for (const g of leftInitial) discoveredGroups.set(g.info.normLabel, g.info);
      const grids = Array.from(pop0.querySelectorAll('[role="grid"]')).filter(isVisible);
      if (grids.length >= 2) {
        grids.sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
        const leftGrid = grids[0];
        for (let s = 0; s < 15 && leftGrid.scrollHeight > leftGrid.clientHeight + 20; s++) {
          leftGrid.scrollTop += Math.max(160, Math.floor(leftGrid.clientHeight * 0.75));
          await sleep(220);
          for (const g of getLeftRows(pop0)) {
            if (!discoveredGroups.has(g.info.normLabel)) discoveredGroups.set(g.info.normLabel, g.info);
          }
          if (leftGrid.scrollTop + leftGrid.clientHeight >= leftGrid.scrollHeight - 4) break;
        }
        leftGrid.scrollTop = 0;
        await sleep(200);
      }

      const groupList = Array.from(discoveredGroups.values()).slice(0, 30);
      debug.mbs_groups_found = groupList.length;

      // Fallback: if no left groups detected (e.g. brand-new minimal MBS), harvest right column once
      if (!groupList.length) {
        const fallbackGroup = { label: "", normLabel: "personal", expected: 0, is_bm: false };
        const bucket = new Map();
        harvestRightRows(pop0, fallbackGroup, bucket);
        bucket.forEach((v, k) => collectedPages.set(k, v));
      } else {
        for (const gInfo of groupList) {
          if (gInfo.is_bm) wantedBmNames.set(gInfo.normLabel, gInfo.label);
          const pop = await ensurePopoverOpen();
          if (!pop) break;

          // Find and click the matching left group row
          let targetRow = getLeftRows(pop).find((x) => x.info.normLabel === gInfo.normLabel);
          if (!targetRow) {
            const curGrids = Array.from(pop.querySelectorAll('[role="grid"]')).filter(isVisible);
            if (curGrids.length >= 2) {
              curGrids.sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
              const lg = curGrids[0];
              lg.scrollTop = 0;
              for (let s = 0; s < 15; s++) {
                targetRow = getLeftRows(pop).find((x) => x.info.normLabel === gInfo.normLabel);
                if (targetRow) break;
                lg.scrollTop += Math.max(160, Math.floor(lg.clientHeight * 0.75));
                await sleep(200);
              }
            }
          }
          if (!targetRow) continue;

          const prevUrlBmId = (() => {
            try { return (new URL(location.href).searchParams.get("business_id") || "").trim(); } catch (_) { return ""; }
          })();
          const clickTarget = targetRow.el.querySelector('[role="gridcell"]') || targetRow.el;
          try { clickTarget.click(); } catch (_) {}
          await sleep(750);

          // Ensure popover stayed open (if it closed on click, skip without looping forever)
          const popAfter = findPopoverFromInput(findSearchInput());
          if (!popAfter) {
            warnings.push(`Popover MBS đóng lại sau khi bấm nhóm '${gInfo.label}'.`);
            break;
          }

          // Incrementally scroll virtualized right column
          const rScroller = getRightScroller(popAfter);
          const bucket = new Map();
          try { rScroller.scrollTop = 0; } catch (_) {}
          await sleep(200);

          let noNewTicks = 0;
          for (let step = 0; step < 50; step++) {
            const added = harvestRightRows(popAfter, gInfo, bucket);
            debug.scrolls++;
            if (added > 0) noNewTicks = 0;
            else noNewTicks++;

            const atBottom = rScroller.scrollTop + rScroller.clientHeight >= rScroller.scrollHeight - 4;
            if (atBottom && noNewTicks >= 2) break;
            if (noNewTicks >= 5 && (!gInfo.expected || bucket.size >= gInfo.expected)) break;

            const prevTop = rScroller.scrollTop;
            const delta = Math.max(180, Math.floor((rScroller.clientHeight || 320) * 0.72));
            try { rScroller.scrollTop = prevTop + delta; } catch (_) {}
            await sleep(220);
            if (rScroller.scrollTop === prevTop && noNewTicks >= 2) break;
          }

          // Only adopt business_id from URL if it actually changed on click (or only 1 BM exists & URL carries it)
          let detectedBmId = "";
          try {
            const uNow = new URL(location.href);
            const bNow = (uNow.searchParams.get("business_id") || "").trim();
            const bmCount = groupList.filter((x) => x.is_bm).length;
            if (gInfo.is_bm && isGoodId(bNow) && (bNow !== prevUrlBmId || bmCount === 1)) detectedBmId = bNow;
          } catch (_) {}

          bucket.forEach((rec, k) => {
            if (detectedBmId && !rec.bm_id) rec.bm_id = detectedBmId;
            collectedPages.set(k, rec);
          });

          groupsSummary.push({
            label: gInfo.label,
            is_bm: gInfo.is_bm,
            bm_id: detectedBmId,
            expected_count: gInfo.expected,
            collected_count: bucket.size,
          });
          if (gInfo.expected > 0 && bucket.size < gInfo.expected) {
            warnings.push(`Nhóm '${gInfo.label}' hiển thị ${gInfo.expected} tài sản nhưng gom được ${bucket.size} Trang Facebook (có thể gồm tài sản không phải Page hoặc chưa cuộn hết).`);
          }
        }
      }

      // Close popover cleanly
      try {
        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
        await sleep(150);
        if (findSearchInput()) {
          const btn = findSwitcherBtn();
          if (btn) btn.click();
        }
      } catch (_) {}
    }

    const finalPages = Array.from(collectedPages.values());
    debug.cards_found = finalPages.length;

    // Attach active URL asset_id/business_id ONLY to the matching whitelisted Page
    if (isGoodId(curUrlAssetId) && initialActivePageName) {
      const nInit = norm(initialActivePageName);
      const hit = finalPages.find((p) => norm(p.page_name) === nInit || norm(p.base_name) === nInit);
      if (hit) {
        if (!hit.mbs_asset_id) hit.mbs_asset_id = curUrlAssetId;
        if (hit.is_bm && isGoodId(curUrlBmId) && !hit.bm_id) {
          hit.bm_id = curUrlBmId;
          const gs = groupsSummary.find((g) => g.is_bm && g.label === hit.bm_name);
          if (gs && !gs.bm_id) gs.bm_id = curUrlBmId;
        }
      }
    }

    // Strict READ-ONLY enrichment for whitelisted BM names & MBS-only Page names (ZERO new Pages!)
    const wantedMbsOnlyNames = new Map();
    for (const p of finalPages) {
      if (!p.mbs_asset_id) {
        wantedMbsOnlyNames.set(norm(p.page_name), p.page_name);
        if (p.base_name && p.base_name !== p.page_name) wantedMbsOnlyNames.set(norm(p.base_name), p.base_name);
      }
    }
    const { bmNameToId, mbsNameToAsset } = enrichFromEmbeddedJson({ wantedBmNames, wantedMbsOnlyNames });
    for (const gs of groupsSummary) {
      if (gs.is_bm && !gs.bm_id && bmNameToId.has(norm(gs.label))) {
        gs.bm_id = bmNameToId.get(norm(gs.label));
        discoveredBmIds.add(gs.bm_id);
        debug.enriched_bm_ids++;
      }
    }
    for (const p of finalPages) {
      if (p.is_bm && p.bm_name && !p.bm_id && bmNameToId.has(norm(p.bm_name))) {
        p.bm_id = bmNameToId.get(norm(p.bm_name));
        discoveredBmIds.add(p.bm_id);
      }
      if (!p.mbs_asset_id) {
        const aid = mbsNameToAsset.get(norm(p.page_name)) || mbsNameToAsset.get(norm(p.base_name));
        if (aid) {
          p.mbs_asset_id = aid;
          p.id_source = "mbs_json_exact";
          debug.enriched_mbs_ids++;
        }
      }
    }

    debug.elapsed_ms = Date.now() - t0;
    return {
      scanner_version: "2.0",
      source: "mbs_switcher",
      pages: finalPages,
      groups_summary: groupsSummary,
      bm_ids: Array.from(discoveredBmIds),
      warnings,
      debug,
    };
  }

  // ============================================================================
  // UNSUPPORTED SURFACE — refuse to scan to guarantee zero junk
  // ============================================================================
  warnings.push("Trang hiện tại không phải facebook.com/pages/?category=your_pages hoặc business.facebook.com/latest/home — bỏ qua để tránh quét nhầm Page lạ.");
  debug.elapsed_ms = Date.now() - t0;
  return {
    scanner_version: "2.0",
    source: "unsupported",
    pages: [],
    groups_summary: [],
    bm_ids: [],
    warnings,
    debug,
  };
})();
