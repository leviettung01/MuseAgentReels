/* Muse Auto Upload — Meta Business Suite Published Posts Analytics Reader (READ-ONLY)
 * Target URL (verified 17/12/2026):
 *   https://business.facebook.com/latest/posts/published_posts/?asset_id=...
 * Reads role="grid" ("Bài viết đã đăng") across up to 18 VN/EN columns using dynamic
 * header-text mapping (no hardcoded column indices) and detects type markers in title:
 *   "Thước phim • <Page>" | "Ảnh • <Page>" | "Video • <Page>"
 */

(async () => {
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

  const limit = Number(window.__MUSE_METRICS_LIMIT__ || 25);

  function mapHeaderKey(raw) {
    const h = norm(raw);
    if (!h) return "";
    if (h.includes("tieu de") || h === "title" || h.includes("bai viet")) return "title";
    if (h.includes("ngay dang") || h.includes("date published") || h.includes("published")) return "published_str";
    if (h.includes("trang thai") || h === "status") return "status";
    if (h.includes("nguoi tiep can") || h === "reach") return "reach";
    if (h.includes("toi thieu 3 giay") || h.includes("3-second") || h.includes("3 second")) return "views_3s";
    if (h.includes("thoi gian phat") || h.includes("average") || h.includes("trung binh")) return "avg_watch_sec";
    if (h.includes("thoi gian xem") || h.includes("watch time") || h.includes("minutes viewed")) return "watch_time_sec";
    if (h === "luot xem" || h === "views" || h === "plays") return "views";
    if (h === "nguoi xem" || h === "viewers") return "viewers";
    if (h.includes("theo doi") || h.includes("followers")) return "followers_gained";
    if (h.includes("thich va cam xuc") || h.includes("reactions") || h === "likes") return "likes";
    if (h.includes("binh luan") || h.includes("comments")) return "comments";
    if (h.includes("chia se") || h.includes("shares")) return "shares";
    if (h.includes("luot luu") || h === "saves") return "saves";
    if (h.includes("click vao lien ket") || h.includes("link clicks")) return "link_clicks";
    if (h.includes("tuong tac") || h.includes("engagement") || h.includes("interactions")) return "engagement";
    if (h.includes("thu nhap") || h.includes("earnings") || h.includes("revenue")) return "est_earnings";
    return "";
  }

  // Wait up to 15s for role="grid" to render
  let grid = null;
  for (let i = 0; i < 30; i++) {
    grid = document.querySelector('[role="grid"], table');
    if (grid && grid.querySelectorAll('[role="row"], tr').length >= 2) break;
    await sleep(500);
  }
  if (!grid) {
    return { ok: false, error: "Không tìm thấy bảng role='grid' trên published_posts (có thể Page chưa có bài hoặc chưa đăng nhập).", columns: [], rows: [] };
  }

  // Light scroll to load up to `limit` rows from virtualized list (never infinite)
  const scrollers = [document.scrollingElement || document.documentElement];
  for (const d of Array.from(grid.querySelectorAll("div"))) {
    if (d.scrollHeight > d.clientHeight + 80 && /(auto|scroll)/.test(getComputedStyle(d).overflowY)) {
      scrollers.push(d);
    }
  }
  for (let round = 0; round < 6; round++) {
    const curRows = grid.querySelectorAll('[role="row"], tr').length;
    if (curRows >= limit + 2) break;
    for (const sc of scrollers) {
      try { sc.scrollTop = sc.scrollHeight; } catch (_) {}
    }
    await sleep(800);
  }
  for (const sc of scrollers) {
    try { sc.scrollTop = 0; } catch (_) {}
  }

  const allRows = Array.from(grid.querySelectorAll('[role="row"], tr'));
  const headerCells = Array.from(grid.querySelectorAll('[role="columnheader"], th'));
  const columns = headerCells.map((c) => (c.innerText || c.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim());
  const colKeys = columns.map(mapHeaderKey);

  const out = [];
  for (const row of allRows) {
    if (row.querySelector('[role="columnheader"], th')) continue;
    const cells = Array.from(row.querySelectorAll('[role="gridcell"], td'));
    if (cells.length < 3) continue;
    const rec = { source: "extension" };
    cells.forEach((cell, idx) => {
      const key = colKeys[idx] || "";
      const txt = (cell.innerText || "").replace(/\s+/g, " ").trim();
      if (key && !rec[key]) rec[key] = txt;
      if (idx <= 2 && !rec.post_url) {
        const a = cell.querySelector('a[href*="/reel/"], a[href*="/posts/"], a[href*="/videos/"], a[href*="permalink"], a[href*="facebook.com/"]');
        if (a && a.href && !a.href.includes("business.facebook.com/latest/home")) {
          rec.post_url = a.href.split("?")[0];
        }
      }
    });
    if (!rec.title) {
      const firstTxt = (cells[0].innerText || "").replace(/\s+/g, " ").trim() || (cells[1]?.innerText || "").replace(/\s+/g, " ").trim();
      rec.title = firstTxt;
    }
    if (!rec.title && !rec.published_str) continue;
    const tn = norm(rec.title);
    if (tn.includes("thuoc phim") || tn.includes("reel") || (rec.post_url || "").includes("/reel/")) {
      rec.content_type = "reel";
    } else if (tn.includes("anh ") || tn.includes("photo")) {
      rec.content_type = "feed_photo";
    } else if (tn.includes("video")) {
      rec.content_type = "feed_video";
    } else {
      rec.content_type = "feed_post";
    }
    out.push(rec);
    if (out.length >= limit) break;
  }

  return { ok: true, url: location.href, columns, rows: out };
})();
