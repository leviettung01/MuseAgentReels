"""Lightweight multi-channel checker for new TikTok uploads on all watched creators."""
import json
import pathlib
import re
import time
from core.tiktok_api import CHOCODE, scan_creator_top_videos_and_crawl

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"
CHANNELS_PATH = DATA_DIR / "watch_channels.json"
LEGACY_PATH = DATA_DIR / "watch_daumegym31.json"


def load_watchlist() -> dict:
    if CHANNELS_PATH.is_file():
        return json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    if LEGACY_PATH.is_file():
        d = json.loads(LEGACY_PATH.read_text(encoding="utf-8"))
        return {d.get("username", "daumegym31"): d}
    return {}


def main() -> None:
    watchlist = load_watchlist()
    if not watchlist:
        print("ERR: empty watchlist")
        return

    all_new = []
    summaries = []
    for idx, (uname, state) in enumerate(watchlist.items()):
        if idx > 0:
            time.sleep(6.8)
        username = state.get("username") or uname
        seen = set(str(x) for x in (state.get("seen_aweme_ids") or []))
        baseline_ts = int(state.get("latest_create_time") or 0)

        try:
            res = scan_creator_top_videos_and_crawl(
                username=username,
                limit=10,
                days=None,
                sort_by="newest",
                crawl_local=False,
                sync_web=False,
            )
        except Exception as e:
            summaries.append(f"@{username}:ERR({e})")
            continue

        vids = res.get("videos") or []
        found_here = []
        for v in vids:
            aid = str(v.get("aweme_id") or "")
            ct = int(v.get("create_time") or 0)
            if not aid or aid in seen:
                continue
            if baseline_ts and ct and ct <= baseline_ts:
                continue
            time.sleep(6.8)
            vdet = CHOCODE.get_video_detail(aid)
            vdet_s = json.dumps(vdet, ensure_ascii=False)
            # Prefer explicit product_id fields before falling back to generic 17... IDs (avoiding 100+ SKU IDs)
            pids = list(dict.fromkeys(re.findall(r'"product_id"\s*:\s*"?(17\d{17})"?', vdet_s)))
            if not pids:
                pids = list(dict.fromkeys(re.findall(r"(17\d{17})", vdet_s)))[:5]
            item = {
                "username": username,
                "aweme_id": aid,
                "video_url": f"https://www.tiktok.com/@{username}/video/{aid}",
                "create_time": ct,
                "create_time_str": time.strftime("%Y-%m-%d %H:%M", time.localtime(ct)) if ct else "",
                "play_count": int(v.get("play_count") or 0),
                "digg_count": int(v.get("digg_count") or 0),
                "desc": str(v.get("desc") or "")[:200],
                "product_ids": pids,
                "videos_per_new_post": int(state.get("videos_per_new_post") or 2),
            }
            found_here.append(item)
            all_new.append(item)

        state["last_checked_at"] = int(time.time())
        if found_here:
            for it in found_here:
                seen.add(it["aweme_id"])
                if it["create_time"] > baseline_ts:
                    baseline_ts = it["create_time"]
                    state["latest_aweme_id"] = it["aweme_id"]
                    state["latest_create_time"] = it["create_time"]
                    state["latest_desc"] = it["desc"][:120]
            state["seen_aweme_ids"] = sorted(seen)
        summaries.append(f"@{username}:latest={state.get('latest_aweme_id')}({len(found_here)} new)")

    CHANNELS_PATH.write_text(json.dumps(watchlist, ensure_ascii=False, indent=2), encoding="utf-8")
    if all_new:
        print("NEW_VIDEOS_FOUND:", json.dumps(all_new, ensure_ascii=False, indent=2))
    else:
        print(f"NO_NEW_VIDEO ({' | '.join(summaries)}, checked={time.strftime('%H:%M')})")


if __name__ == "__main__":
    main()
