import hashlib
import json
import pathlib
import re
import sqlite3
import threading
import time
import uuid
from typing import Any

from .config import CHARACTERS_ASSET_DIR, DB_FILE, ROOT_DIR, push_log

ESSENTIAL_COOKIES = ("hatch_sess", "hatch_vml", "hatch_native_auth_device", "hatch_gw")
VML_TTL = 48 * 3600


def _now() -> int:
    return int(time.time())


def parse_cookie_input(cookies: Any = None, cookie_header: str | None = None) -> tuple[dict[str, str], dict[str, int]]:
    out: dict[str, str] = {}
    exp: dict[str, int] = {}
    if isinstance(cookies, str):
        s = cookies.strip()
        if s.startswith("{") or s.startswith("["):
            try:
                cookies = json.loads(s)
            except Exception:
                cookie_header = s
                cookies = None
        else:
            cookie_header = s
            cookies = None
    if isinstance(cookies, list):
        has_muse_domain = any(
            isinstance(item, dict) and "muse.ai" in str(item.get("domain", "")).lower()
            for item in cookies
        )
        for item in cookies:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            dom = str(item.get("domain", "")).lower()
            if has_muse_domain and dom and "muse.ai" not in dom:
                continue
            name = str(item["name"]).strip()
            val = str(item.get("value", "")).strip()
            if not val:
                continue
            # Prefer .muse.ai over bare muse.ai if both exist and already set, else store
            if name not in out or dom == ".muse.ai":
                out[name] = val
            ex = item.get("expirationDate") or item.get("expires")
            if ex and float(ex) > 0:
                exp[name] = int(float(ex))
    elif isinstance(cookies, dict):
        for k, v in cookies.items():
            if k and v is not None:
                out[str(k).strip()] = str(v).strip()
    if cookie_header:
        for part in cookie_header.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                k, v = k.strip(), v.strip()
                if k:
                    out[k] = v
    return out, exp


def parse_bulk_cookie_lines(text: str) -> list[dict[str, Any]]:
    """
    Parse pipe-delimited account exports such as:
    mail|pass|2fa|invite|tier|uses|rem|vm|[{cookie_json}]|timestamp
    Returns list of dicts with email, label, totp_secret, cookies, cookies_exp, note.
    """
    parsed: list[dict[str, Any]] = []
    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln or ln.lower().startswith("mail|"):
            continue
        m_arr = ln.find("[{")
        if m_arr >= 0:
            # Find matching closing bracket of JSON cookie array
            end_arr = ln.rfind("}]")
            if end_arr > m_arr:
                json_part = ln[m_arr : end_arr + 2]
                prefix = ln[:m_arr].rstrip("|")
                parts = [p.strip() for p in prefix.split("|") if p.strip() != ""]
                email = parts[0] if parts and "@" in parts[0] else ""
                totp = ""
                if len(parts) >= 3 and parts[2].upper() not in ("NO_2FA", "NONE", "-", "N/A"):
                    totp = parts[2]
                meta_tags = [p for p in parts[3:] if p]
                ck, cexp = parse_cookie_input(cookies=json_part)
                if ck:
                    parsed.append({
                        "email": email,
                        "label": email or f"Muse_{len(parsed) + 1}",
                        "totp_secret": totp,
                        "cookies": ck,
                        "cookies_exp": cexp,
                        "note": " · ".join(meta_tags[:4]) if meta_tags else "Bulk Cookie Import",
                    })
                    continue
    return parsed


def compute_expires_at(cookies_exp: dict[str, int], anchor_ts: int | None) -> int | None:
    vml = cookies_exp.get("hatch_vml")
    if vml and int(vml) > 0:
        return int(vml)
    if anchor_ts and int(anchor_ts) > 0:
        return int(anchor_ts) + VML_TTL
    pos = [int(cookies_exp[k]) for k in ESSENTIAL_COOKIES if cookies_exp.get(k) and int(cookies_exp[k]) > 0]
    return min(pos) if pos else None


class StudioStore:
    def __init__(self, db_path: pathlib.Path = DB_FILE):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()
        self._seed_repo_characters()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    email TEXT DEFAULT '',
                    totp_secret TEXT DEFAULT '',
                    cookies_json TEXT DEFAULT '{}',
                    cookies_exp_json TEXT DEFAULT '{}',
                    expires_at INTEGER,
                    expiry_anchor INTEGER,
                    enabled INTEGER DEFAULT 1,
                    ok INTEGER,
                    note TEXT DEFAULT '',
                    proxy TEXT DEFAULT '',
                    proxy_country TEXT DEFAULT '',
                    img_threads INTEGER DEFAULT 1,
                    vid_threads INTEGER DEFAULT 2,
                    weekly_used_pct REAL DEFAULT 0.0,
                    weekly_reset_at TEXT DEFAULT '',
                    vid_rest_until INTEGER DEFAULT 0,
                    use_count INTEGER DEFAULT 0,
                    last_used REAL DEFAULT 0,
                    last_keepalive INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS proxies (
                    id TEXT PRIMARY KEY,
                    raw TEXT NOT NULL,
                    protocol TEXT DEFAULT 'http',
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL,
                    username TEXT DEFAULT '',
                    password TEXT DEFAULT '',
                    status TEXT DEFAULT 'unknown',
                    country TEXT DEFAULT '',
                    country_code TEXT DEFAULT '',
                    latency_ms INTEGER DEFAULT 0,
                    local_port INTEGER DEFAULT 0,
                    assigned_count INTEGER DEFAULT 0,
                    checked_at INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS characters (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    gender TEXT DEFAULT '',
                    region TEXT DEFAULT '',
                    tone TEXT DEFAULT '',
                    appearance_en TEXT DEFAULT '',
                    voice_name TEXT DEFAULT '',
                    voice_prompt_en TEXT DEFAULT '',
                    subtitle_preset TEXT DEFAULT 'SUB-001',
                    ref_images_json TEXT DEFAULT '[]',
                    source TEXT DEFAULT 'repo',
                    enabled INTEGER DEFAULT 1,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS products (
                    product_id TEXT PRIMARY KEY,
                    title TEXT DEFAULT '',
                    shop_name TEXT DEFAULT '',
                    price TEXT DEFAULT '',
                    original_price TEXT DEFAULT '',
                    sold_count TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    variations_json TEXT DEFAULT '[]',
                    images_json TEXT DEFAULT '[]',
                    pdp_url TEXT DEFAULT '',
                    source TEXT DEFAULT '',
                    info_path TEXT DEFAULT '',
                    fetched_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    batch_id TEXT DEFAULT '',
                    job_name TEXT NOT NULL,
                    template_id TEXT DEFAULT '001_nha_xuong',
                    product_id TEXT DEFAULT '',
                    character_id TEXT DEFAULT '',
                    status TEXT DEFAULT 'queued',
                    progress REAL DEFAULT 0.0,
                    stage_msg TEXT DEFAULT '',
                    config_json TEXT DEFAULT '{}',
                    anchor_path TEXT DEFAULT '',
                    scenes_json TEXT DEFAULT '[]',
                    final_video_path TEXT DEFAULT '',
                    final_srt_path TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS idempotency (
                    key_hash TEXT PRIMARY KEY,
                    request_hash TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS research_history (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    action TEXT DEFAULT '',
                    query TEXT DEFAULT '',
                    task_id TEXT DEFAULT '',
                    status TEXT DEFAULT 'completed',
                    summary TEXT DEFAULT '',
                    payload_json TEXT DEFAULT '{}',
                    meta_info TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tg_tasks (
                    id TEXT PRIMARY KEY,
                    agent_type TEXT NOT NULL,
                    intent TEXT DEFAULT '',
                    parent_task_id TEXT DEFAULT '',
                    chat_id INTEGER DEFAULT 0,
                    user_msg_id INTEGER DEFAULT 0,
                    prompt_text TEXT DEFAULT '',
                    status TEXT DEFAULT 'queued',
                    stage_msg TEXT DEFAULT '',
                    context_json TEXT DEFAULT '{}',
                    result_summary TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tg_msg_links (
                    message_id INTEGER PRIMARY KEY,
                    chat_id INTEGER DEFAULT 0,
                    task_id TEXT NOT NULL,
                    agent_type TEXT NOT NULL,
                    role TEXT DEFAULT 'bot_result',
                    extra_json TEXT DEFAULT '{}',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fb_pages (
                    id TEXT PRIMARY KEY,
                    page_name TEXT NOT NULL,
                    page_url TEXT DEFAULT '',
                    meta_business_url TEXT DEFAULT '',
                    profile_name TEXT DEFAULT '',
                    profile_tool TEXT DEFAULT 'Chrome',
                    niche TEXT DEFAULT '',
                    daily_quota INTEGER DEFAULT 3,
                    status TEXT DEFAULT 'active',
                    notes TEXT DEFAULT '',
                    last_posted_at INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS publish_logs (
                    id TEXT PRIMARY KEY,
                    page_id TEXT NOT NULL,
                    page_name TEXT DEFAULT '',
                    job_id TEXT DEFAULT '',
                    video_path TEXT DEFAULT '',
                    video_filename TEXT DEFAULT '',
                    caption TEXT DEFAULT '',
                    post_url TEXT DEFAULT '',
                    platform TEXT DEFAULT 'facebook',
                    status TEXT DEFAULT 'published',
                    notes TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS publish_queue (
                    id TEXT PRIMARY KEY,
                    page_id TEXT NOT NULL,
                    fb_page_id TEXT DEFAULT '',
                    bm_id TEXT DEFAULT '',
                    page_name TEXT DEFAULT '',
                    profile_name TEXT DEFAULT 'default',
                    publish_mode TEXT DEFAULT 'mbs',
                    job_id TEXT DEFAULT '',
                    video_path TEXT NOT NULL,
                    video_filename TEXT DEFAULT '',
                    caption TEXT DEFAULT '',
                    comment_text TEXT DEFAULT '',
                    mark_ai_generated INTEGER DEFAULT 0,
                    scheduled_at INTEGER NOT NULL,
                    status TEXT DEFAULT 'pending',
                    stage_msg TEXT DEFAULT '',
                    post_url TEXT DEFAULT '',
                    comment_status TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    attempts INTEGER DEFAULT 0,
                    max_attempts INTEGER DEFAULT 3,
                    started_at INTEGER DEFAULT 0,
                    published_at INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_publish_queue_status_sched ON publish_queue(status, scheduled_at);
                CREATE INDEX IF NOT EXISTS idx_publish_queue_page ON publish_queue(page_id, scheduled_at);
                CREATE TABLE IF NOT EXISTS agent_bridge_messages (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT DEFAULT 'default',
                    sender TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    reply_to TEXT DEFAULT '',
                    kind TEXT DEFAULT 'question',
                    subject TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    data_json TEXT DEFAULT '{}',
                    status TEXT DEFAULT 'unread',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bridge_recipient_status ON agent_bridge_messages(recipient, status, created_at);
                CREATE INDEX IF NOT EXISTS idx_bridge_thread ON agent_bridge_messages(thread_id, created_at);
                """
            )
            # Safe additive migrations for fb_pages (multi-page Reels automation)
            fb_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(fb_pages)").fetchall()}
            for col_name, col_def in (
                ("fb_page_id", "TEXT DEFAULT ''"),
                ("mbs_asset_id", "TEXT DEFAULT ''"),
                ("bm_id", "TEXT DEFAULT ''"),
                ("bm_name", "TEXT DEFAULT ''"),
                ("schedule_slots", "TEXT DEFAULT '[\"07:30\",\"11:30\",\"14:30\",\"18:30\",\"21:00\"]'"),
                ("selected", "INTEGER DEFAULT 1"),
                ("publish_mode", "TEXT DEFAULT 'mbs'"),
                ("mark_ai_generated", "INTEGER DEFAULT 0"),
                ("default_template_id", "TEXT DEFAULT ''"),
                ("default_comment", "TEXT DEFAULT ''"),
                ("graph_page_token", "TEXT DEFAULT ''"),
                ("scan_sources", "TEXT DEFAULT ''"),
                ("has_instagram", "INTEGER DEFAULT 0"),
                ("publish_verified", "TEXT DEFAULT 'unknown'"),
                ("publish_verified_at", "INTEGER DEFAULT 0"),
            ):
                if col_name not in fb_cols:
                    self._conn.execute(f"ALTER TABLE fb_pages ADD COLUMN {col_name} {col_def}")
            pq_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(publish_queue)").fetchall()}
            for col_name, col_def in (
                ("mbs_asset_id", "TEXT DEFAULT ''"),
                ("content_type", "TEXT DEFAULT 'reel'"),
                ("media_paths", "TEXT DEFAULT '[]'"),
                ("hook_id", "TEXT DEFAULT ''"),
                ("tracking_link_id", "TEXT DEFAULT ''"),
                ("post_verified", "INTEGER DEFAULT 0"),
                ("group_id", "TEXT DEFAULT ''"),
            ):
                if col_name not in pq_cols:
                    self._conn.execute(f"ALTER TABLE publish_queue ADD COLUMN {col_name} {col_def}")
            # RFC v3 Phase 2-4 tables (Link Engine, Analytics, Hooks, Unified Inbox, Owned Groups)
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tracking_links (
                    id TEXT PRIMARY KEY,
                    slug TEXT UNIQUE NOT NULL,
                    target_url TEXT NOT NULL,
                    platform TEXT DEFAULT 'web',
                    page_id TEXT DEFAULT '',
                    post_queue_id TEXT DEFAULT '',
                    hook_id TEXT DEFAULT '',
                    sub_id TEXT DEFAULT '',
                    custom_domain TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    clicks INTEGER DEFAULT 0,
                    orders INTEGER DEFAULT 0,
                    revenue REAL DEFAULT 0.0,
                    health_status TEXT DEFAULT 'unknown',
                    http_status INTEGER DEFAULT 0,
                    last_checked_at INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tlinks_page ON tracking_links(page_id);
                CREATE INDEX IF NOT EXISTS idx_tlinks_sub ON tracking_links(sub_id);

                CREATE TABLE IF NOT EXISTS link_clicks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    link_id TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    referrer TEXT DEFAULT '',
                    ua_kind TEXT DEFAULT 'mobile'
                );
                CREATE INDEX IF NOT EXISTS idx_lclicks_link_ts ON link_clicks(link_id, ts);

                CREATE TABLE IF NOT EXISTS post_metrics (
                    id TEXT PRIMARY KEY,
                    page_id TEXT NOT NULL,
                    mbs_asset_id TEXT DEFAULT '',
                    post_url TEXT DEFAULT '',
                    post_key TEXT NOT NULL,
                    content_type TEXT DEFAULT 'reel',
                    title TEXT DEFAULT '',
                    published_str TEXT DEFAULT '',
                    source TEXT DEFAULT 'extension',
                    reach INTEGER DEFAULT 0,
                    views INTEGER DEFAULT 0,
                    viewers INTEGER DEFAULT 0,
                    followers_gained INTEGER DEFAULT 0,
                    engagement INTEGER DEFAULT 0,
                    likes INTEGER DEFAULT 0,
                    comments INTEGER DEFAULT 0,
                    shares INTEGER DEFAULT 0,
                    saves INTEGER DEFAULT 0,
                    link_clicks INTEGER DEFAULT 0,
                    watch_time_sec REAL DEFAULT 0.0,
                    avg_watch_sec REAL DEFAULT 0.0,
                    views_3s INTEGER DEFAULT 0,
                    est_earnings REAL DEFAULT 0.0,
                    tracking_link_id TEXT DEFAULT '',
                    hook_id TEXT DEFAULT '',
                    synced_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(page_id, post_key)
                );
                CREATE INDEX IF NOT EXISTS idx_pmetrics_page_sync ON post_metrics(page_id, synced_at);

                CREATE TABLE IF NOT EXISTS winning_hooks (
                    id TEXT PRIMARY KEY,
                    niche TEXT DEFAULT '',
                    hook_text TEXT NOT NULL,
                    body_structure TEXT DEFAULT '',
                    cta_text TEXT DEFAULT '',
                    template_id TEXT DEFAULT '',
                    source_ref TEXT DEFAULT '',
                    source_platform TEXT DEFAULT '',
                    similarity_score REAL DEFAULT 0.0,
                    uses_count INTEGER DEFAULT 0,
                    total_views INTEGER DEFAULT 0,
                    total_clicks INTEGER DEFAULT 0,
                    total_orders INTEGER DEFAULT 0,
                    total_revenue REAL DEFAULT 0.0,
                    status TEXT DEFAULT 'active',
                    notes TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS inbox_threads (
                    id TEXT PRIMARY KEY,
                    page_id TEXT NOT NULL,
                    thread_key TEXT NOT NULL,
                    channel TEXT DEFAULT 'comment',
                    sender_name TEXT DEFAULT '',
                    post_ref TEXT DEFAULT '',
                    message_text TEXT DEFAULT '',
                    intent TEXT DEFAULT 'khac',
                    draft_reply TEXT DEFAULT '',
                    status TEXT DEFAULT 'new',
                    tracking_link_id TEXT DEFAULT '',
                    sent_at INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(page_id, thread_key)
                );
                CREATE INDEX IF NOT EXISTS idx_inbox_page_st ON inbox_threads(page_id, status, intent);

                CREATE TABLE IF NOT EXISTS fb_groups (
                    id TEXT PRIMARY KEY,
                    group_id TEXT DEFAULT '',
                    group_name TEXT NOT NULL,
                    group_url TEXT DEFAULT '',
                    linked_page_id TEXT DEFAULT '',
                    profile_name TEXT DEFAULT 'VIA_01',
                    role TEXT DEFAULT 'admin',
                    member_count INTEGER DEFAULT 0,
                    daily_post_limit INTEGER DEFAULT 1,
                    pending_requests INTEGER DEFAULT 0,
                    setup_checklist_json TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'active',
                    notes TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fb_proxies (
                    id TEXT PRIMARY KEY,
                    raw TEXT NOT NULL,
                    protocol TEXT DEFAULT 'http',
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL,
                    username TEXT DEFAULT '',
                    password TEXT DEFAULT '',
                    label TEXT DEFAULT '',
                    proxy_type TEXT DEFAULT 'residential',
                    status TEXT DEFAULT 'unknown',
                    country TEXT DEFAULT '',
                    country_code TEXT DEFAULT '',
                    exit_ip TEXT DEFAULT '',
                    latency_ms INTEGER DEFAULT 0,
                    assigned_via_id TEXT DEFAULT '',
                    checked_at INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_fb_proxies_status ON fb_proxies(status, country_code);

                CREATE TABLE IF NOT EXISTS fb_via_profiles (
                    id TEXT PRIMARY KEY,
                    profile_name TEXT UNIQUE NOT NULL,
                    driver TEXT DEFAULT 'chrome_cdp',
                    role TEXT DEFAULT 'operator',
                    proxy_id TEXT DEFAULT '',
                    proxy_raw TEXT DEFAULT '',
                    profile_dir TEXT DEFAULT '',
                    external_profile_id TEXT DEFAULT '',
                    api_base TEXT DEFAULT '',
                    auto_close_after_task INTEGER DEFAULT 0,
                    fb_user_name TEXT DEFAULT '',
                    status TEXT DEFAULT 'idle',
                    last_opened_at INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fb_spy_posts (
                    id TEXT PRIMARY KEY,
                    source_page_url TEXT NOT NULL,
                    source_page_name TEXT DEFAULT '',
                    post_url TEXT NOT NULL,
                    post_key TEXT UNIQUE NOT NULL,
                    content_type TEXT DEFAULT 'reel',
                    caption TEXT DEFAULT '',
                    views INTEGER DEFAULT 0,
                    likes INTEGER DEFAULT 0,
                    comments INTEGER DEFAULT 0,
                    shares INTEGER DEFAULT 0,
                    outlier_ratio REAL DEFAULT 1.0,
                    published_str TEXT DEFAULT '',
                    spy_profile TEXT DEFAULT '',
                    captured_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_fb_spy_page ON fb_spy_posts(source_page_url, outlier_ratio DESC);
                """
            )
            # One-time safe backfill: separate mbs_asset_id (from meta_business_url) from fb_page_id (NPE profile ID)
            for r in self._conn.execute("SELECT id, page_url, meta_business_url, fb_page_id, mbs_asset_id, bm_id FROM fb_pages").fetchall():
                cur_aid = str(r["mbs_asset_id"] or "").strip()
                cur_fid = str(r["fb_page_id"] or "").strip()
                cur_bid = str(r["bm_id"] or "").strip()
                ef, ea, eb = self._extract_all_fb_ids(r["page_url"] or "", r["meta_business_url"] or "")
                new_aid = cur_aid or ea
                new_bid = cur_bid or eb
                new_fid = cur_fid
                # If fb_page_id was previously overwritten by MBS asset_id, restore NPE/profile ID from page_url or fbp_<npe>
                if new_aid and (not new_fid or new_fid == new_aid):
                    if ef and ef != new_aid:
                        new_fid = ef
                    else:
                        m_pk = re.match(r"^fbp_((?:615|1000)\d{7,16})$", str(r["id"] or ""))
                        if m_pk:
                            new_fid = m_pk.group(1)
                if new_aid != cur_aid or new_fid != cur_fid or new_bid != cur_bid:
                    self._conn.execute(
                        "UPDATE fb_pages SET fb_page_id=?, mbs_asset_id=?, bm_id=? WHERE id=?",
                        (new_fid, new_aid, new_bid, r["id"]),
                    )
            self._conn.commit()

    def _seed_repo_characters(self) -> None:
        vc_path = CHARACTERS_ASSET_DIR / "voices_and_characters.json"
        if not vc_path.is_file():
            return
        try:
            vc = json.loads(vc_path.read_text(encoding="utf-8"))
        except Exception:
            return
        chars = vc.get("characters") or {}
        with self._lock:
            existing = {r[0] for r in self._conn.execute("SELECT id FROM characters").fetchall()}
            if existing:
                return
            for cid, c in chars.items():
                if not isinstance(c, dict) or cid in existing:
                    continue
                ref_file = pathlib.Path(str(c.get("ref_image_file") or "")).name
                refs = []
                if ref_file and (CHARACTERS_ASSET_DIR / ref_file).is_file():
                    refs.append(str(CHARACTERS_ASSET_DIR / ref_file))
                else:
                    for ext in (".jpg", ".png", ".webp"):
                        cand = CHARACTERS_ASSET_DIR / f"{cid}_ref{ext}"
                        if cand.is_file():
                            refs.append(str(cand))
                            break
                sub_val = c.get("subtitle")
                if isinstance(sub_val, dict):
                    sub_preset = sub_val.get("template_id") or sub_val.get("id") or "SUB-001"
                else:
                    sub_preset = str(sub_val or "SUB-001")
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO characters
                    (id, name, gender, region, tone, appearance_en, voice_name, voice_prompt_en, subtitle_preset, ref_images_json, source, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'skill-video-veo', ?, ?)
                    """,
                    (
                        cid,
                        c.get("name") or cid.upper(),
                        c.get("voice_gender") or "",
                        c.get("voice_region") or "",
                        c.get("voice_tone") or "",
                        c.get("appearance_en") or "",
                        c.get("voice_name") or "",
                        c.get("voice_prompt_en") or "",
                        sub_preset,
                        json.dumps(refs, ensure_ascii=False),
                        1,
                        _now(),
                    ),
                )
            self._conn.commit()

    # ---------------- Accounts ----------------
    def _row_to_account(self, row: sqlite3.Row, include_secrets: bool = False) -> dict[str, Any]:
        d = dict(row)
        cookies = json.loads(d.pop("cookies_json", "{}") or "{}")
        cexp = json.loads(d.pop("cookies_exp_json", "{}") or "{}")
        d["enabled"] = bool(d["enabled"])
        d["ok"] = None if d["ok"] is None else bool(d["ok"])
        d["cookie_count"] = len(cookies)
        d["essential_ok"] = all(bool(cookies.get(k)) for k in ESSENTIAL_COOKIES)
        d["has_session"] = bool(cookies.get("hatch_sess"))
        d["expires_estimated"] = not bool(cexp.get("hatch_vml"))
        d["remaining_sec"] = max(0, int(d["expires_at"] - _now())) if d.get("expires_at") else 0
        d["resting"] = bool(d.get("vid_rest_until") and d["vid_rest_until"] > _now())
        if include_secrets:
            d["cookies"] = cookies
            d["cookies_exp"] = cexp
        else:
            d.pop("totp_secret", None)
        return d

    def list_accounts(self, include_secrets: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM accounts ORDER BY created_at ASC").fetchall()
            return [self._row_to_account(r, include_secrets=include_secrets) for r in rows]

    def get_account(self, aid: str, include_secrets: bool = True) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
            return self._row_to_account(row, include_secrets=include_secrets) if row else None

    def upsert_account(
        self,
        label: str,
        cookies: dict[str, str],
        cookies_exp: dict[str, int] | None = None,
        email: str = "",
        totp_secret: str = "",
        proxy: str = "",
        aid: str | None = None,
        enabled: bool = True,
        ok: bool | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        now = _now()
        cexp = dict(cookies_exp or {})
        anchor = None if cexp.get("hatch_vml") else now
        exp_at = compute_expires_at(cexp, anchor)
        with self._lock:
            existing = None
            if aid:
                existing = self._conn.execute("SELECT id FROM accounts WHERE id=?", (aid,)).fetchone()
            elif email:
                existing = self._conn.execute("SELECT id FROM accounts WHERE email=? AND email!=''", (email,)).fetchone()
            elif label:
                existing = self._conn.execute("SELECT id FROM accounts WHERE label=?", (label,)).fetchone()
            if existing:
                real_id = existing["id"]
                cur_row = self._conn.execute("SELECT proxy, proxy_country, enabled FROM accounts WHERE id=?", (real_id,)).fetchone()
                cur_proxy = (cur_row["proxy"] or "").strip() if cur_row else ""
                eff_proxy = (proxy or "").strip()
                eff_cc = ""
                if not eff_proxy and not cur_proxy and enabled:
                    auto_p = self._pick_best_proxy_locked(exclude_account_id=real_id)
                    if auto_p:
                        eff_proxy = auto_p["raw"]
                        eff_cc = auto_p.get("country_code", "")
                self._conn.execute(
                    """
                    UPDATE accounts SET label=?, email=COALESCE(NULLIF(?,''), email),
                    totp_secret=COALESCE(NULLIF(?,''), totp_secret),
                    cookies_json=?, cookies_exp_json=?, expires_at=?, expiry_anchor=?,
                    proxy=COALESCE(NULLIF(?,''), proxy),
                    proxy_country=CASE WHEN ?!='' THEN ? ELSE proxy_country END,
                    ok=?, note=?
                    WHERE id=?
                    """,
                    (
                        label or real_id,
                        email,
                        totp_secret,
                        json.dumps(cookies, ensure_ascii=False),
                        json.dumps(cexp, ensure_ascii=False),
                        exp_at,
                        anchor,
                        eff_proxy,
                        eff_cc,
                        eff_cc,
                        None if ok is None else (1 if ok else 0),
                        note[:300],
                        real_id,
                    ),
                )
            else:
                real_id = aid or uuid.uuid4().hex[:12]
                eff_proxy = (proxy or "").strip()
                eff_cc = ""
                if not eff_proxy and enabled:
                    auto_p = self._pick_best_proxy_locked(exclude_account_id=real_id)
                    if auto_p:
                        eff_proxy = auto_p["raw"]
                        eff_cc = auto_p.get("country_code", "")
                self._conn.execute(
                    """
                    INSERT INTO accounts (id, label, email, totp_secret, cookies_json, cookies_exp_json, expires_at, expiry_anchor, enabled, ok, note, proxy, proxy_country, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        real_id,
                        label or email or f"acc_{real_id[:6]}",
                        email,
                        totp_secret,
                        json.dumps(cookies, ensure_ascii=False),
                        json.dumps(cexp, ensure_ascii=False),
                        exp_at,
                        anchor,
                        1 if enabled else 0,
                        None if ok is None else (1 if ok else 0),
                        note[:300],
                        eff_proxy,
                        eff_cc,
                        now,
                    ),
                )
            self._sync_proxy_assigned_counts_locked()
            self._conn.commit()
            return self.get_account(real_id, include_secrets=False)  # type: ignore

    def patch_account(self, aid: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "label", "enabled", "ok", "note", "proxy", "proxy_country",
            "img_threads", "vid_threads", "weekly_used_pct", "weekly_reset_at",
            "vid_rest_until", "last_used", "use_count", "last_keepalive",
            "cookies_json", "cookies_exp_json", "expires_at", "expiry_anchor",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_account(aid, include_secrets=False)
        if "enabled" in updates and isinstance(updates["enabled"], bool):
            updates["enabled"] = 1 if updates["enabled"] else 0
        if "ok" in updates and isinstance(updates["ok"], bool):
            updates["ok"] = 1 if updates["ok"] else 0
        cols = ", ".join(f"{k}=?" for k in updates)
        with self._lock:
            self._conn.execute(f"UPDATE accounts SET {cols} WHERE id=?", (*updates.values(), aid))
            if "proxy" in updates or "enabled" in updates:
                self._sync_proxy_assigned_counts_locked()
            self._conn.commit()
            return self.get_account(aid, include_secrets=False)

    def delete_account(self, aid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
            self._sync_proxy_assigned_counts_locked()
            self._conn.commit()
            return cur.rowcount > 0

    def import_legacy_accounts_and_proxies(self) -> dict[str, int]:
        """Non-destructively import existing Muse accounts & proxies from sibling tools in d:\\Muse AI."""
        added_acc = 0
        added_prx = 0
        parent = ROOT_DIR.parent
        # 1. Proxies from muse_studio/data/proxies.json
        prx_file = parent / "muse_studio" / "data" / "proxies.json"
        if prx_file.is_file():
            try:
                raw_prx = json.loads(prx_file.read_text(encoding="utf-8"))
                items = raw_prx if isinstance(raw_prx, list) else raw_prx.get("proxies", [])
                for p in items:
                    if isinstance(p, dict) and p.get("host") and p.get("port"):
                        pid = f"{p['host']}:{p['port']}"
                        self.upsert_proxy({
                            "id": pid,
                            "raw": p.get("raw") or f"{p.get('protocol','http')}://{p['host']}:{p['port']}",
                            "protocol": p.get("protocol", "http"),
                            "host": p["host"],
                            "port": int(p["port"]),
                            "username": p.get("username", ""),
                            "password": p.get("password", ""),
                            "status": p.get("status", "unknown"),
                            "country": p.get("country", ""),
                            "country_code": p.get("country_code", ""),
                            "latency_ms": int(p.get("latency_ms") or 0),
                        })
                        added_prx += 1
            except Exception:
                pass
        # 2. Accounts from muse_studio & muse2api
        for src_p in (parent / "muse_studio" / "data" / "accounts.json", parent / "muse2api" / "data" / "accounts.json"):
            if not src_p.is_file():
                continue
            try:
                raw_a = json.loads(src_p.read_text(encoding="utf-8"))
                items = raw_a if isinstance(raw_a, list) else raw_a.get("accounts", [])
                for a in items:
                    if not isinstance(a, dict):
                        continue
                    ck = a.get("cookies") or {}
                    if not isinstance(ck, dict) or not ck.get("hatch_sess"):
                        continue
                    cexp = a.get("cookies_exp") or a.get("expires") or {}
                    label = a.get("label") or a.get("email") or a.get("id") or "Imported Account"
                    self.upsert_account(
                        label=label,
                        cookies=ck,
                        cookies_exp={k: int(v) for k, v in cexp.items() if str(v).isdigit()} if isinstance(cexp, dict) else {},
                        email=a.get("email", ""),
                        totp_secret=a.get("totp_secret") or a.get("two_fa") or "",
                        proxy=a.get("proxy", ""),
                        enabled=bool(a.get("enabled", True)),
                        ok=a.get("ok"),
                        note=f"Imported from {src_p.parent.parent.name}",
                    )
                    added_acc += 1
            except Exception:
                pass
        push_log(f"Đồng bộ tài nguyên cũ: +{added_acc} tài khoản Muse, +{added_prx} proxy", "info", "accounts")
        return {"accounts_synced": added_acc, "proxies_synced": added_prx}

    # ---------------- Proxies ----------------
    def list_proxies(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM proxies ORDER BY id ASC").fetchall()]

    def upsert_proxy(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO proxies (id, raw, protocol, host, port, username, password, status, country, country_code, latency_ms, local_port, assigned_count, checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    raw=excluded.raw, protocol=excluded.protocol, username=excluded.username, password=excluded.password,
                    status=excluded.status, country=excluded.country, country_code=excluded.country_code,
                    latency_ms=excluded.latency_ms, local_port=COALESCE(NULLIF(excluded.local_port,0), proxies.local_port),
                    checked_at=excluded.checked_at
                """,
                (
                    item["id"],
                    item["raw"],
                    item.get("protocol", "http"),
                    item["host"],
                    int(item["port"]),
                    item.get("username", ""),
                    item.get("password", ""),
                    item.get("status", "unknown"),
                    item.get("country", ""),
                    item.get("country_code", ""),
                    int(item.get("latency_ms", 0)),
                    int(item.get("local_port", 0)),
                    int(item.get("assigned_count", 0)),
                    int(item.get("checked_at", 0)),
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM proxies WHERE id=?", (item["id"],)).fetchone()
            return dict(row)

    def delete_proxy(self, pid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM proxies WHERE id=?", (pid,))
            self._conn.commit()
            return cur.rowcount > 0

    def _sync_proxy_assigned_counts_locked(self) -> None:
        rows = self._conn.execute("SELECT proxy FROM accounts WHERE enabled=1 AND proxy!=''").fetchall()
        counts: dict[str, int] = {}
        for r in rows:
            raw = (r["proxy"] or "").strip()
            if raw:
                counts[raw] = counts.get(raw, 0) + 1
        self._conn.execute("UPDATE proxies SET assigned_count=0")
        for raw, cnt in counts.items():
            self._conn.execute("UPDATE proxies SET assigned_count=? WHERE raw=?", (cnt, raw))

    def _pick_best_proxy_locked(self, exclude_account_id: str | None = None) -> dict[str, Any] | None:
        proxies = [dict(r) for r in self._conn.execute("SELECT * FROM proxies WHERE status!='dead'").fetchall()]
        if not proxies:
            return None
        # Count active usage per exact proxy AND per host IP so accounts spread across distinct IPs
        raw_to_host = {p["raw"]: p["host"] for p in proxies}
        used_exact: dict[str, int] = {}
        used_host: dict[str, int] = {}
        q = "SELECT id, proxy FROM accounts WHERE enabled=1 AND proxy!=''"
        for r in self._conn.execute(q).fetchall():
            if exclude_account_id and r["id"] == exclude_account_id:
                continue
            prx = (r["proxy"] or "").strip()
            if not prx:
                continue
            used_exact[prx] = used_exact.get(prx, 0) + 1
            host = raw_to_host.get(prx)
            if not host:
                hp = prx.rsplit("@", 1)[-1].split("://")[-1]
                host = hp.rsplit(":", 1)[0]
            used_host[host] = used_host.get(host, 0) + 1

        def _score(p: dict[str, Any]) -> tuple:
            st = (p.get("status") or "unknown").lower()
            st_rank = 0 if st == "live" else 1
            ex_cnt = used_exact.get(p["raw"], 0)
            host_cnt = used_host.get(p["host"], 0)
            cc = (p.get("country_code") or "").upper()
            cc_rank = 0 if cc in ("US", "CA") else (1 if cc else 2)
            lat = int(p.get("latency_ms") or 0)
            lat_rank = lat if lat > 0 else 9999
            return (st_rank, ex_cnt, host_cnt, cc_rank, lat_rank, p["id"])

        proxies.sort(key=_score)
        return proxies[0]

    def pick_best_proxy_for_account(self, exclude_account_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            return self._pick_best_proxy_locked(exclude_account_id=exclude_account_id)

    def auto_assign_proxies(self, only_enabled: bool = True, reassign_all: bool = True) -> dict[str, Any]:
        """Distribute live proxies 1-to-1 across accounts, maximizing host IP diversity and preferring US/CA + low latency."""
        with self._lock:
            proxies = [dict(r) for r in self._conn.execute("SELECT * FROM proxies WHERE status!='dead'").fetchall()]
            if not proxies:
                return {"assigned": 0, "assignments": []}
            if only_enabled:
                accs = [dict(r) for r in self._conn.execute("SELECT id, label, proxy, enabled FROM accounts WHERE enabled=1 ORDER BY created_at ASC, id ASC").fetchall()]
            else:
                accs = [dict(r) for r in self._conn.execute("SELECT id, label, proxy, enabled FROM accounts ORDER BY enabled DESC, created_at ASC, id ASC").fetchall()]

            if reassign_all:
                # Clear existing proxy on target accounts before clean diverse-IP redistribution
                for a in accs:
                    self._conn.execute("UPDATE accounts SET proxy='', proxy_country='' WHERE id=?", (a["id"],))

            live_raws = {p["raw"] for p in proxies if p.get("status") != "dead"}
            assignments = []
            for a in accs:
                if not reassign_all and (a.get("proxy") or "").strip() in live_raws:
                    continue
                picked = self._pick_best_proxy_locked(exclude_account_id=a["id"])
                if not picked:
                    continue
                self._conn.execute(
                    "UPDATE accounts SET proxy=?, proxy_country=? WHERE id=?",
                    (picked["raw"], picked.get("country_code", ""), a["id"]),
                )
                assignments.append({
                    "account_id": a["id"],
                    "label": a["label"],
                    "proxy_id": picked["id"],
                    "host": picked["host"],
                    "country_code": picked.get("country_code", ""),
                    "latency_ms": picked.get("latency_ms", 0),
                })
            self._sync_proxy_assigned_counts_locked()
            self._conn.commit()
            return {"assigned": len(assignments), "assignments": assignments}

    # ---------------- Characters ----------------
    def _row_to_char(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["ref_images"] = json.loads(d.pop("ref_images_json", "[]") or "[]")
        d["enabled"] = bool(d["enabled"])
        return d

    def list_characters(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM characters ORDER BY id ASC").fetchall()
            return [self._row_to_char(r) for r in rows]

    def get_character(self, cid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM characters WHERE id=?", (cid,)).fetchone()
            return self._row_to_char(row) if row else None

    def upsert_character(self, data: dict[str, Any]) -> dict[str, Any]:
        cid = (data.get("id") or "").strip() or f"char_{uuid.uuid4().hex[:8]}"
        refs = data.get("ref_images") or []
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO characters (id, name, gender, region, tone, appearance_en, voice_name, voice_prompt_en, subtitle_preset, ref_images_json, source, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name, gender=excluded.gender, region=excluded.region, tone=excluded.tone,
                    appearance_en=excluded.appearance_en, voice_name=excluded.voice_name,
                    voice_prompt_en=excluded.voice_prompt_en, subtitle_preset=excluded.subtitle_preset,
                    ref_images_json=excluded.ref_images_json, enabled=excluded.enabled
                """,
                (
                    cid,
                    data.get("name") or cid,
                    data.get("gender", ""),
                    data.get("region", ""),
                    data.get("tone", ""),
                    data.get("appearance_en", ""),
                    data.get("voice_name", ""),
                    data.get("voice_prompt_en", ""),
                    data.get("subtitle_preset", "SUB-001"),
                    json.dumps(refs, ensure_ascii=False),
                    data.get("source", "custom"),
                    1 if data.get("enabled", True) else 0,
                    _now(),
                ),
            )
            self._conn.commit()
            return self.get_character(cid)  # type: ignore

    def delete_character(self, cid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM characters WHERE id=?", (cid,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------------- Products ----------------
    def _row_to_product(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["variations"] = json.loads(d.pop("variations_json", "[]") or "[]")
        d["images"] = json.loads(d.pop("images_json", "[]") or "[]")
        return d

    def list_products(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM products ORDER BY fetched_at DESC").fetchall()
            return [self._row_to_product(r) for r in rows]

    def get_product(self, pid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM products WHERE product_id=?", (pid,)).fetchone()
            return self._row_to_product(row) if row else None

    def upsert_product(self, data: dict[str, Any]) -> dict[str, Any]:
        pid = str(data["product_id"]).strip()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO products (product_id, title, shop_name, price, original_price, sold_count, description, variations_json, images_json, pdp_url, source, info_path, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    title=excluded.title, shop_name=excluded.shop_name, price=excluded.price,
                    original_price=excluded.original_price, sold_count=excluded.sold_count,
                    description=excluded.description, variations_json=excluded.variations_json,
                    images_json=excluded.images_json, pdp_url=excluded.pdp_url,
                    source=excluded.source, info_path=excluded.info_path, fetched_at=excluded.fetched_at
                """,
                (
                    pid,
                    data.get("title", ""),
                    data.get("shop_name", ""),
                    str(data.get("price", "")),
                    str(data.get("original_price", "")),
                    str(data.get("sold_count", "")),
                    data.get("description", ""),
                    json.dumps(data.get("variations") or [], ensure_ascii=False),
                    json.dumps(data.get("images") or [], ensure_ascii=False),
                    data.get("pdp_url", ""),
                    data.get("source", ""),
                    data.get("info_path", ""),
                    int(data.get("fetched_at") or _now()),
                ),
            )
            self._conn.commit()
            return self.get_product(pid)  # type: ignore

    def delete_product(self, pid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM products WHERE product_id=?", (pid,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------------- Jobs ----------------
    def _row_to_job(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["config"] = json.loads(d.pop("config_json", "{}") or "{}")
        d["scenes"] = json.loads(d.pop("scenes_json", "[]") or "[]")
        return d

    def create_job(self, data: dict[str, Any]) -> dict[str, Any]:
        jid = data.get("id") or f"job_{uuid.uuid4().hex[:12]}"
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (id, batch_id, job_name, template_id, product_id, character_id, status, progress, stage_msg, config_json, anchor_path, scenes_json, final_video_path, final_srt_path, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    jid,
                    data.get("batch_id", ""),
                    data.get("job_name") or jid,
                    data.get("template_id", "001_nha_xuong"),
                    str(data.get("product_id", "")),
                    str(data.get("character_id", "")),
                    data.get("status", "queued"),
                    float(data.get("progress", 0.0)),
                    data.get("stage_msg", "Đang chờ xử lý"),
                    json.dumps(data.get("config") or {}, ensure_ascii=False),
                    data.get("anchor_path", ""),
                    json.dumps(data.get("scenes") or [], ensure_ascii=False),
                    data.get("final_video_path", ""),
                    data.get("final_srt_path", ""),
                    data.get("error", ""),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_job(jid)  # type: ignore

    def get_job(self, jid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            return self._row_to_job(row) if row else None

    def list_jobs(self, status: str | None = None, batch_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        clauses, params = [], []
        if status:
            clauses.append("status=?")
            params.append(status)
        if batch_id:
            clauses.append("batch_id=?")
            params.append(batch_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM jobs {where} ORDER BY created_at DESC LIMIT ?", (*params, limit)).fetchall()
            return [self._row_to_job(r) for r in rows]

    def update_job(self, jid: str, **fields: Any) -> dict[str, Any] | None:
        if "config" in fields:
            fields["config_json"] = json.dumps(fields.pop("config"), ensure_ascii=False)
        if "scenes" in fields:
            fields["scenes_json"] = json.dumps(fields.pop("scenes"), ensure_ascii=False)
        fields["updated_at"] = _now()
        allowed = {"status", "progress", "stage_msg", "config_json", "anchor_path", "scenes_json", "final_video_path", "final_srt_path", "error", "updated_at", "product_id", "character_id", "template_id", "job_name"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_job(jid)
        cols = ", ".join(f"{k}=?" for k in updates)
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*updates.values(), jid))
            self._conn.commit()
            return self.get_job(jid)

    def delete_job(self, jid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM jobs WHERE id=?", (jid,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------------- Idempotency ----------------
    def check_idempotency(self, key: str, payload: Any) -> tuple[str, dict[str, Any] | None]:
        """Returns ('miss', None) | ('hit', saved_response) | ('conflict', None)."""
        kh = hashlib.sha256(key.encode("utf-8")).hexdigest()
        rh = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        with self._lock:
            row = self._conn.execute("SELECT request_hash, response_json FROM idempotency WHERE key_hash=?", (kh,)).fetchone()
            if not row:
                return "miss", None
            if row["request_hash"] != rh:
                return "conflict", None
            return "hit", json.loads(row["response_json"])

    def save_idempotency(self, key: str, payload: Any, response: dict[str, Any]) -> None:
        kh = hashlib.sha256(key.encode("utf-8")).hexdigest()
        rh = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO idempotency (key_hash, request_hash, response_json, created_at) VALUES (?, ?, ?, ?)",
                (kh, rh, json.dumps(response, ensure_ascii=False), _now()),
            )
            self._conn.commit()

    # ---------------- TikTok API Research History ----------------
    def _row_to_research(self, row: sqlite3.Row, include_payload: bool = True) -> dict[str, Any]:
        d = dict(row)
        raw_p = d.pop("payload_json", "{}") or "{}"
        if include_payload:
            try:
                d["payload"] = json.loads(raw_p)
            except Exception:
                d["payload"] = {}
        return d

    def save_research_item(self, data: dict[str, Any]) -> dict[str, Any]:
        rid = str(data.get("id") or "").strip() or f"res_{uuid.uuid4().hex[:12]}"
        now = _now()
        payload_str = json.dumps(data.get("payload") or {}, ensure_ascii=False)
        # Keep DB tidy: cap stored raw payload to 180 KB per record
        if len(payload_str) > 180_000:
            payload_str = json.dumps(
                {"truncated": True, "preview": payload_str[:160_000]},
                ensure_ascii=False,
            )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO research_history (id, platform, action, query, task_id, status, summary, payload_json, meta_info, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status, summary=excluded.summary, payload_json=excluded.payload_json,
                    meta_info=excluded.meta_info, task_id=COALESCE(NULLIF(excluded.task_id,''), research_history.task_id)
                """,
                (
                    rid,
                    str(data.get("platform") or "chocode"),
                    str(data.get("action") or ""),
                    str(data.get("query") or "")[:1000],
                    str(data.get("task_id") or ""),
                    str(data.get("status") or "completed"),
                    str(data.get("summary") or "")[:800],
                    payload_str,
                    str(data.get("meta_info") or "")[:300],
                    int(data.get("created_at") or now),
                ),
            )
            self._conn.commit()
            return self.get_research_item(rid)  # type: ignore

    def get_research_item(self, rid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM research_history WHERE id=?", (rid,)).fetchone()
            return self._row_to_research(row, include_payload=True) if row else None

    def get_research_by_task_id(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM research_history WHERE task_id=? ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            return self._row_to_research(row, include_payload=True) if row else None

    def list_research_history(
        self,
        platform: str | None = None,
        limit: int = 40,
        include_payload: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if platform:
                rows = self._conn.execute(
                    "SELECT * FROM research_history WHERE platform=? ORDER BY created_at DESC LIMIT ?",
                    (platform, max(1, min(200, limit))),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM research_history ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(200, limit)),),
                ).fetchall()
            return [self._row_to_research(r, include_payload=include_payload) for r in rows]

    def delete_research_item(self, rid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM research_history WHERE id=?", (rid,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------------- Telegram Multi-Subagent Tasks & Reply Links ----------------
    def _row_to_tg_task(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["context"] = json.loads(d.pop("context_json", "{}") or "{}")
        except Exception:
            d["context"] = {}
        return d

    def create_tg_task(self, data: dict[str, Any]) -> dict[str, Any]:
        agent = str(data.get("agent_type") or "research").lower()
        prefix = "RES" if agent == "research" else ("RND" if agent == "render" else "SYS")
        tid = str(data.get("id") or "").strip() or f"{prefix}-{uuid.uuid4().hex[:6]}"
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tg_tasks (
                    id, agent_type, intent, parent_task_id, chat_id, user_msg_id,
                    prompt_text, status, stage_msg, context_json, result_summary, error, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    agent,
                    str(data.get("intent") or ""),
                    str(data.get("parent_task_id") or ""),
                    int(data.get("chat_id") or 0),
                    int(data.get("user_msg_id") or 0),
                    str(data.get("prompt_text") or "")[:2000],
                    str(data.get("status") or "queued"),
                    str(data.get("stage_msg") or "Đang xếp hàng")[:400],
                    json.dumps(data.get("context") or {}, ensure_ascii=False),
                    str(data.get("result_summary") or "")[:2000],
                    str(data.get("error") or "")[:1000],
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_tg_task(tid)  # type: ignore

    def get_tg_task(self, tid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tg_tasks WHERE id=?", (tid,)).fetchone()
            return self._row_to_tg_task(row) if row else None

    def update_tg_task(self, tid: str, **fields: Any) -> dict[str, Any] | None:
        if "context" in fields:
            # Merge context cleanly when updating
            cur = self.get_tg_task(tid)
            merged = dict((cur or {}).get("context") or {})
            if isinstance(fields["context"], dict):
                merged.update(fields["context"])
            fields["context_json"] = json.dumps(merged, ensure_ascii=False)
            fields.pop("context")
        fields["updated_at"] = _now()
        allowed = {"status", "stage_msg", "context_json", "result_summary", "error", "updated_at", "intent", "parent_task_id"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_tg_task(tid)
        cols = ", ".join(f"{k}=?" for k in updates)
        with self._lock:
            self._conn.execute(f"UPDATE tg_tasks SET {cols} WHERE id=?", (*updates.values(), tid))
            self._conn.commit()
            return self.get_tg_task(tid)

    def list_tg_tasks(
        self,
        agent_type: str | None = None,
        status: str | None = None,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_type:
            clauses.append("agent_type=?")
            params.append(agent_type)
        if status:
            clauses.append("status=?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM tg_tasks {where} ORDER BY created_at DESC LIMIT ?",
                (*params, max(1, min(200, limit))),
            ).fetchall()
            return [self._row_to_tg_task(r) for r in rows]

    def delete_tg_task(self, tid: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM tg_msg_links WHERE task_id=?", (tid,))
            cur = self._conn.execute("DELETE FROM tg_tasks WHERE id=?", (tid,))
            self._conn.commit()
            return cur.rowcount > 0

    def link_tg_message(
        self,
        message_id: int,
        task_id: str,
        agent_type: str,
        chat_id: int = 0,
        role: str = "bot_result",
        extra: dict[str, Any] | None = None,
    ) -> None:
        if not message_id or not task_id:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO tg_msg_links (message_id, chat_id, task_id, agent_type, role, extra_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(message_id),
                    int(chat_id or 0),
                    str(task_id),
                    str(agent_type or "research"),
                    str(role or "bot_result"),
                    json.dumps(extra or {}, ensure_ascii=False),
                    _now(),
                ),
            )
            self._conn.commit()

    def get_tg_msg_link(self, message_id: int) -> dict[str, Any] | None:
        if not message_id:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM tg_msg_links WHERE message_id=?", (int(message_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["extra"] = json.loads(d.pop("extra_json", "{}") or "{}")
            except Exception:
                d["extra"] = {}
            task = self.get_tg_task(d["task_id"])
            if task:
                d["task"] = task
            return d

    # ---------------- Facebook Pages & Multi-Page Publish History ----------------
    DEFAULT_REELS_SLOTS = ["07:30", "11:30", "14:30", "18:30", "21:00"]

    @staticmethod
    def _extract_all_fb_ids(page_url: str = "", mbs_url: str = "") -> tuple[str, str, str]:
        """Return (fb_page_id, mbs_asset_id, bm_id) strictly keeping MBS asset_id separate from FB profile/page ID."""
        import urllib.parse as _up
        fb_id = ""
        asset_id = ""
        bm_id = ""
        ms = str(mbs_url or "").strip()
        ps = str(page_url or "").strip()
        for u in (ms, ps):
            if not u:
                continue
            try:
                pu = _up.urlparse(u)
                qs = _up.parse_qs(pu.query)
                if not asset_id:
                    ca = (qs.get("asset_id") or [""])[0].strip()
                    if ca.isdigit():
                        asset_id = ca
                if not bm_id:
                    cb = (qs.get("business_id") or [""])[0].strip()
                    if cb.isdigit():
                        bm_id = cb
                if not fb_id and "business.facebook.com" not in u:
                    cf = (qs.get("id") or [""])[0].strip()
                    if cf.isdigit():
                        fb_id = cf
            except Exception:
                pass
        if not fb_id and ps and "business.facebook.com" not in ps:
            m = re.search(r"facebook\.com/(?:profile\.php\?id=|pages/[^/]+/|people/[^/]+/|)(\d{8,22})(?:[/?#]|$)", ps)
            if m:
                fb_id = m.group(1)
        return fb_id, asset_id, bm_id

    @classmethod
    def _extract_fb_ids_from_urls(cls, page_url: str = "", mbs_url: str = "") -> tuple[str, str]:
        fb_id, asset_id, bm_id = cls._extract_all_fb_ids(page_url, mbs_url)
        return (asset_id or fb_id), bm_id

    @classmethod
    def _normalize_slots(cls, raw_slots: Any, daily_quota: int = 5) -> list[str]:
        items: list[str] = []
        if isinstance(raw_slots, str):
            s = raw_slots.strip()
            if s.startswith("["):
                try:
                    raw_slots = json.loads(s)
                except Exception:
                    raw_slots = [x.strip() for x in re.split(r"[,;\s]+", s) if x.strip()]
            else:
                raw_slots = [x.strip() for x in re.split(r"[,;\s]+", s) if x.strip()]
        if isinstance(raw_slots, (list, tuple)):
            for x in raw_slots:
                m = re.match(r"^(\d{1,2}):(\d{2})$", str(x or "").strip())
                if m:
                    hh, mm = int(m.group(1)), int(m.group(2))
                    if 0 <= hh <= 23 and 0 <= mm <= 59:
                        items.append(f"{hh:02d}:{mm:02d}")
        if not items:
            items = list(cls.DEFAULT_REELS_SLOTS)
        items = sorted(set(items))
        return items

    @staticmethod
    def _build_composer_urls(mbs_asset_id: str, bm_id: str, page_url: str = "", mbs_url: str = "", fb_page_id: str = "") -> tuple[str, str]:
        aid = str(mbs_asset_id or fb_page_id or "").strip()
        bid = str(bm_id or "").strip()
        if aid:
            q = f"asset_id={aid}" + (f"&business_id={bid}" if bid else "")
            return (
                f"https://business.facebook.com/latest/reels_composer?{q}",
                f"https://business.facebook.com/latest/composer?{q}",
            )
        if mbs_url and "business.facebook.com" in mbs_url:
            return (mbs_url, mbs_url)
        return (page_url or "", page_url or "")

    @staticmethod
    def resolve_spintax(text: str) -> str:
        import random as _rnd
        s = str(text or "")
        if "{" not in s or "|" not in s:
            return s
        pat = re.compile(r"\{([^{}]+)\}")
        for _ in range(5):
            if not pat.search(s):
                break
            s = pat.sub(lambda m: _rnd.choice(m.group(1).split("|")) if "|" in m.group(1) else m.group(0), s)
        return s

    def _today_start_ts(self) -> int:
        lt = time.localtime()
        return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, lt.tm_wday, lt.tm_yday, lt.tm_isdst)))

    def _compute_next_slots_locked(self, page: dict[str, Any], count: int, start_after_ts: int | None = None, jitter_sec: int = 0) -> list[int]:
        import datetime as _dt
        import random as _rnd
        pid = page["id"]
        dq = max(1, min(30, int(page.get("daily_quota") or 5)))
        slots = self._normalize_slots(page.get("schedule_slots"), dq)
        # If daily_quota > len(slots), spread evenly across 07:00..22:00
        if dq > len(slots):
            step = max(15, (15 * 60) // dq)
            extra = [f"{(7 * 60 + i * step) // 60:02d}:{(7 * 60 + i * step) % 60:02d}" for i in range(dq)]
            slots = sorted(set(slots + extra))[:dq]

        now_ts = int(time.time())
        floor_ts = max(now_ts + 30, int(start_after_ts)) if start_after_ts else (now_ts + 30)

        # Gather occupied timestamps & per-day counts from publish_queue (excluding cancelled)
        rows = self._conn.execute(
            "SELECT scheduled_at FROM publish_queue WHERE page_id=? AND status IN ('pending','dispatching','uploading','commenting','published') AND scheduled_at >= ?",
            (pid, self._today_start_ts()),
        ).fetchall()
        occupied_day_counts: dict[str, int] = {}
        occupied_slot_keys: set[str] = set()
        for r in rows:
            ts = int(r["scheduled_at"])
            dt = _dt.datetime.fromtimestamp(ts)
            dkey = dt.strftime("%Y-%m-%d")
            occupied_day_counts[dkey] = occupied_day_counts.get(dkey, 0) + 1
            occupied_slot_keys.add(dt.strftime("%Y-%m-%d %H:%M"))

        out: list[int] = []
        base_date = _dt.datetime.fromtimestamp(floor_ts).date()
        for day_off in range(0, 120):
            cur_date = base_date + _dt.timedelta(days=day_off)
            dkey = cur_date.strftime("%Y-%m-%d")
            used_today = occupied_day_counts.get(dkey, 0)
            if used_today >= dq:
                continue
            for sl in slots:
                if used_today >= dq or len(out) >= count:
                    break
                hh, mm = int(sl[:2]), int(sl[3:5])
                cand_dt = _dt.datetime(cur_date.year, cur_date.month, cur_date.day, hh, mm, 0)
                cand_ts = int(cand_dt.timestamp())
                skey = f"{dkey} {sl}"
                if cand_ts < floor_ts or skey in occupied_slot_keys:
                    continue
                if jitter_sec > 0:
                    cand_ts += _rnd.randint(0, int(jitter_sec))
                out.append(cand_ts)
                occupied_slot_keys.add(skey)
                used_today += 1
            occupied_day_counts[dkey] = used_today
            if len(out) >= count:
                break
        return out

    def _enrich_fb_page_locked(self, d: dict[str, Any], today_map: dict[str, int], queued_map: dict[str, int]) -> dict[str, Any]:
        import datetime as _dt
        pid = d["id"]
        pt = today_map.get(pid, 0)
        qc = queued_map.get(pid, 0)
        dq = max(1, int(d.get("daily_quota") or 5))
        fb_id = str(d.get("fb_page_id") or "").strip()
        asset_id = str(d.get("mbs_asset_id") or "").strip()
        bm_id = str(d.get("bm_id") or "").strip()
        if not fb_id or not asset_id or not bm_id:
            ef, ea, eb = self._extract_all_fb_ids(d.get("page_url", ""), d.get("meta_business_url", ""))
            fb_id = fb_id or ef
            asset_id = asset_id or ea
            bm_id = bm_id or eb
        slots = self._normalize_slots(d.get("schedule_slots"), dq)
        reels_url, post_url = self._build_composer_urls(asset_id, bm_id, d.get("page_url", ""), d.get("meta_business_url", ""), fb_page_id=fb_id)
        d["fb_page_id"] = fb_id
        d["mbs_asset_id"] = asset_id
        d["bm_id"] = bm_id
        d["bm_name"] = str(d.get("bm_name") or "").strip()
        d["daily_quota"] = dq
        d["schedule_slots"] = slots
        d["selected"] = bool(int(d.get("selected", 1) if d.get("selected") is not None else 1))
        d["publish_mode"] = str(d.get("publish_mode") or "mbs").strip() or "mbs"
        d["mark_ai_generated"] = bool(int(d.get("mark_ai_generated") or 0))
        d["default_template_id"] = str(d.get("default_template_id") or "")
        d["default_comment"] = str(d.get("default_comment") or "")
        d["has_graph_token"] = bool(str(d.pop("graph_page_token", "") or "").strip())
        raw_src = str(d.get("scan_sources") or "").strip()
        d["scan_sources"] = [s for s in raw_src.split(",") if s] if raw_src else []
        d["has_instagram"] = bool(int(d.get("has_instagram") or 0))
        d["publish_verified"] = str(d.get("publish_verified") or "unknown").strip() or "unknown"
        d["publish_verified_at"] = int(d.get("publish_verified_at") or 0)
        d["reels_composer_url"] = reels_url
        d["post_composer_url"] = post_url
        d["posted_today"] = pt
        d["queued_count"] = qc
        d["remaining_today"] = max(0, dq - pt)
        d["needs_post_today"] = (d.get("status") == "active") and d["selected"] and (pt < dq)
        next_slots = self._compute_next_slots_locked(d, 1)
        d["next_free_slot_ts"] = next_slots[0] if next_slots else 0
        d["next_free_slot_str"] = _dt.datetime.fromtimestamp(next_slots[0]).strftime("%d/%m %H:%M") if next_slots else ""
        return d

    def list_fb_pages(self, status: str | None = None, selected: bool | None = None, profile_name: str | None = None) -> list[dict[str, Any]]:
        today0 = self._today_start_ts()
        with self._lock:
            clauses = []
            vals: list[Any] = []
            if status:
                clauses.append("status=?")
                vals.append(status)
            if selected is not None:
                clauses.append("selected=?")
                vals.append(1 if selected else 0)
            if profile_name:
                clauses.append("LOWER(profile_name)=LOWER(?)")
                vals.append(str(profile_name).strip())
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = self._conn.execute(f"SELECT * FROM fb_pages{where} ORDER BY selected DESC, created_at ASC", vals).fetchall()
            counts_rows = self._conn.execute(
                "SELECT page_id, COUNT(*) AS cnt FROM publish_logs WHERE status IN ('published','scheduled') AND created_at >= ? GROUP BY page_id",
                (today0,),
            ).fetchall()
            today_map = {str(r["page_id"]): int(r["cnt"]) for r in counts_rows}
            q_rows = self._conn.execute(
                "SELECT page_id, COUNT(*) AS cnt FROM publish_queue WHERE status IN ('pending','dispatching','uploading','commenting') GROUP BY page_id"
            ).fetchall()
            queued_map = {str(r["page_id"]): int(r["cnt"]) for r in q_rows}
            return [self._enrich_fb_page_locked(dict(r), today_map, queued_map) for r in rows]

    def get_fb_page(self, page_id: str) -> dict[str, Any] | None:
        today0 = self._today_start_ts()
        with self._lock:
            key = str(page_id).strip()
            row = self._conn.execute(
                "SELECT * FROM fb_pages WHERE id=? OR (fb_page_id!='' AND fb_page_id=?) OR (mbs_asset_id!='' AND mbs_asset_id=?)",
                (key, key, key),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            pt = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM publish_logs WHERE page_id=? AND status IN ('published','scheduled') AND created_at >= ?",
                (d["id"], today0),
            ).fetchone()["cnt"]
            qc = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM publish_queue WHERE page_id=? AND status IN ('pending','dispatching','uploading','commenting')",
                (d["id"],),
            ).fetchone()["cnt"]
            return self._enrich_fb_page_locked(d, {d["id"]: int(pt)}, {d["id"]: int(qc)})

    def upsert_fb_page(self, data: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        raw_page_url = str(data.get("page_url") or "").strip()
        raw_mbs_url = str(data.get("meta_business_url") or "").strip()
        ext_fb_id, ext_asset_id, ext_bm_id = self._extract_all_fb_ids(raw_page_url, raw_mbs_url)
        in_fb_id = str(data.get("fb_page_id") or data.get("profile_id") or ext_fb_id or "").strip()
        in_asset_id = str(data.get("mbs_asset_id") or data.get("asset_id") or data.get("delegate_page_id") or ext_asset_id or "").strip()
        bm_id = str(data.get("bm_id") or data.get("business_id") or ext_bm_id or "").strip()

        pid = str(data.get("id") or "").strip()
        existing = (
            (self.get_fb_page(pid) if pid else None)
            or (self.get_fb_page(in_asset_id) if in_asset_id else None)
            or (self.get_fb_page(in_fb_id) if in_fb_id else None)
        )
        if existing:
            pid = existing["id"]
        else:
            canon = in_fb_id or in_asset_id
            pid = pid or (f"fbp_{canon}" if canon else f"fbp_{uuid.uuid4().hex[:10]}")

        created_at = int(existing["created_at"]) if existing else now
        page_name = str(data.get("page_name") or (existing or {}).get("page_name") or "").strip()
        if not page_name:
            raise ValueError("Cần nhập tên Page Facebook (page_name).")
        ex_fb = str((existing or {}).get("fb_page_id") or "").strip()
        ex_aid = str((existing or {}).get("mbs_asset_id") or "").strip()
        # Never overwrite an existing distinct NPE fb_page_id with an MBS asset_id unless caller explicitly sent fb_page_id
        if "fb_page_id" in data and str(data.get("fb_page_id") or "").strip():
            fb_page_id = str(data["fb_page_id"]).strip()
        else:
            fb_page_id = in_fb_id or ex_fb
        if "mbs_asset_id" in data and str(data.get("mbs_asset_id") or "").strip():
            mbs_asset_id = str(data["mbs_asset_id"]).strip()
        else:
            mbs_asset_id = in_asset_id or ex_aid
        if ex_fb and ex_fb.startswith(("615", "1000")) and fb_page_id == mbs_asset_id and ex_fb != mbs_asset_id:
            fb_page_id = ex_fb
        bm_id = bm_id or str((existing or {}).get("bm_id") or "").strip()
        in_bm_name = str(data.get("bm_name") or "").strip() if "bm_name" in data else ""
        ex_bm_name = str((existing or {}).get("bm_name") or "").strip()
        bm_name = in_bm_name if in_bm_name else ("" if data.get("clear_bm_name") else ex_bm_name)
        page_url = str(data.get("page_url") if "page_url" in data else (existing or {}).get("page_url", "")).strip()
        if not page_url and fb_page_id:
            page_url = f"https://www.facebook.com/{fb_page_id}"
        mbs_url = str(data.get("meta_business_url") if "meta_business_url" in data else (existing or {}).get("meta_business_url", "")).strip()
        eff_aid = mbs_asset_id or fb_page_id
        if eff_aid and (not mbs_url or (bm_id and "business_id=" not in mbs_url and "business.facebook.com/latest/home" in mbs_url)):
            mbs_url = f"https://business.facebook.com/latest/home?asset_id={eff_aid}" + (f"&business_id={bm_id}" if bm_id else "")
        dq = max(1, min(30, int(data.get("daily_quota") if "daily_quota" in data else (existing or {}).get("daily_quota", 5) or 5)))
        slots_src = data.get("schedule_slots") if "schedule_slots" in data else (existing or {}).get("schedule_slots", self.DEFAULT_REELS_SLOTS)
        slots_json = json.dumps(self._normalize_slots(slots_src, dq))
        status_val = str(data.get("status") if "status" in data else (existing or {}).get("status", "active")).strip().lower() or "active"
        if status_val not in ("active", "paused", "blocked", "inactive"):
            status_val = "active"
        selected_val = 0 if status_val == "blocked" else (1 if bool(data.get("selected") if "selected" in data else (existing or {}).get("selected", True)) else 0)
        publish_mode = str(data.get("publish_mode") if "publish_mode" in data else (existing or {}).get("publish_mode", "mbs")).strip() or "mbs"
        if publish_mode not in ("mbs", "fb_direct"):
            publish_mode = "mbs"
        mark_ai = 1 if bool(data.get("mark_ai_generated") if "mark_ai_generated" in data else (existing or {}).get("mark_ai_generated", False)) else 0
        def_tpl = str(data.get("default_template_id") if "default_template_id" in data else (existing or {}).get("default_template_id", "")).strip()
        def_cmt = str(data.get("default_comment") if "default_comment" in data else (existing or {}).get("default_comment", "")).strip()
        if "scan_sources" in data:
            ss_raw = data.get("scan_sources")
            if isinstance(ss_raw, (list, tuple, set)):
                scan_sources_str = ",".join(sorted({str(x).strip() for x in ss_raw if str(x).strip()}))
            else:
                scan_sources_str = str(ss_raw or "").strip()
        else:
            ex_ss = (existing or {}).get("scan_sources") or []
            scan_sources_str = ",".join(ex_ss) if isinstance(ex_ss, list) else str(ex_ss or "").strip()
        has_ig_val = 1 if bool(data.get("has_instagram") if "has_instagram" in data else (existing or {}).get("has_instagram", False)) else 0
        pub_ver = str(data.get("publish_verified") if "publish_verified" in data else (existing or {}).get("publish_verified", "unknown")).strip() or "unknown"
        if pub_ver not in ("unknown", "verified", "failed"):
            pub_ver = "unknown"
        pub_ver_at = int(data.get("publish_verified_at") if "publish_verified_at" in data else (existing or {}).get("publish_verified_at", 0) or 0)

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO fb_pages (
                    id, page_name, page_url, meta_business_url, profile_name, profile_tool,
                    niche, daily_quota, status, notes, last_posted_at, created_at, updated_at,
                    fb_page_id, mbs_asset_id, bm_id, bm_name, schedule_slots, selected, publish_mode, mark_ai_generated,
                    default_template_id, default_comment, scan_sources, has_instagram, publish_verified, publish_verified_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    page_name=excluded.page_name,
                    page_url=excluded.page_url,
                    meta_business_url=excluded.meta_business_url,
                    profile_name=excluded.profile_name,
                    profile_tool=excluded.profile_tool,
                    niche=excluded.niche,
                    daily_quota=excluded.daily_quota,
                    status=excluded.status,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at,
                    fb_page_id=excluded.fb_page_id,
                    mbs_asset_id=excluded.mbs_asset_id,
                    bm_id=excluded.bm_id,
                    bm_name=excluded.bm_name,
                    schedule_slots=excluded.schedule_slots,
                    selected=excluded.selected,
                    publish_mode=excluded.publish_mode,
                    mark_ai_generated=excluded.mark_ai_generated,
                    default_template_id=excluded.default_template_id,
                    default_comment=excluded.default_comment,
                    scan_sources=excluded.scan_sources,
                    has_instagram=excluded.has_instagram,
                    publish_verified=excluded.publish_verified,
                    publish_verified_at=excluded.publish_verified_at
                """,
                (
                    pid,
                    page_name,
                    page_url,
                    mbs_url,
                    str(data.get("profile_name") if "profile_name" in data else (existing or {}).get("profile_name", "VIA_01")).strip() or "VIA_01",
                    str(data.get("profile_tool") if "profile_tool" in data else (existing or {}).get("profile_tool", "Chrome")).strip() or "Chrome",
                    str(data.get("niche") if "niche" in data else (existing or {}).get("niche", "")).strip(),
                    dq,
                    status_val,
                    str(data.get("notes") if "notes" in data else (existing or {}).get("notes", "")).strip(),
                    int((existing or {}).get("last_posted_at") or 0),
                    created_at,
                    now,
                    fb_page_id,
                    mbs_asset_id,
                    bm_id,
                    bm_name,
                    slots_json,
                    selected_val,
                    publish_mode,
                    mark_ai,
                    def_tpl,
                    def_cmt,
                    scan_sources_str,
                    has_ig_val,
                    pub_ver,
                    pub_ver_at,
                ),
            )
            self._conn.commit()
        if "graph_page_token" in data and data.get("graph_page_token") is not None:
            tok_v = str(data.get("graph_page_token") or "").strip()
            with self._lock:
                self._conn.execute("UPDATE fb_pages SET graph_page_token=?, updated_at=? WHERE id=?", (tok_v, now, pid))
                self._conn.commit()
        return self.get_fb_page(pid)  # type: ignore

    _JUNK_FB_PAGE_NAMES = {
        "trang chu", "home", "tao", "create", "tao bai viet", "create post", "tao thuoc phim", "create reel",
        "tao trang moi", "create new page", "tao quang cao", "create ad", "quang cao", "quang ba", "promote",
        "boost", "chuyen ngay", "chuyen", "switch now", "switch", "xem them", "see more", "xem tat ca", "see all",
        "hien thi them", "show more", "xem trang", "view page", "quan ly", "manage", "quan ly trang", "manage page",
        "cai dat", "settings", "hop thu", "inbox", "thong bao", "notifications", "thong tin chi tiet", "insights",
        "meta business suite", "business suite", "trinh quan ly quang cao", "ads manager", "cong cu lap ke hoach",
        "noi dung", "content", "kiem tien", "monetization", "trang", "pages", "trang cua ban", "your pages",
        "trang duoc moi", "invites", "trang ban thich", "liked pages", "kham pha", "discover", "tat ca", "all",
        "tro giup", "help", "tim kiem", "search", "dang xuat", "log out", "menu", "them", "more", "chinh sua",
        "gui tin nhan", "send message", "tin nhan", "messages", "ban be", "friends", "nhom", "groups", "video",
        "reels", "thuoc phim", "marketplace", "tro choi", "gaming", "su kien", "events", "facebook", "meta",
        "instagram", "whatsapp", "messenger", "threads", "xem tat ca trang ca nhan", "see all profiles", "dang", "post",
    }

    @staticmethod
    def _norm_page_name(name: str) -> str:
        import unicodedata as _ud
        s = _ud.normalize("NFD", str(name or ""))
        s = "".join(ch for ch in s if _ud.category(ch) != "Mn")
        s = s.replace("đ", "d").replace("Đ", "d").lower()
        return re.sub(r"\s+", " ", s).strip()

    @staticmethod
    def _strip_page_paren(name: str) -> str:
        t = str(name or "").strip()
        m = re.match(r"^(.{3,}?)\s*\([^()]{2,}\)\s*$", t)
        return m.group(1).strip() if m else t

    @staticmethod
    def _vanity_from_url(url: str) -> str:
        import urllib.parse as _up
        try:
            u = _up.urlparse(str(url or "").strip())
            if "facebook.com" not in (u.hostname or "") or "business.facebook.com" in (u.hostname or ""):
                return ""
            segs = [s for s in u.path.split("/") if s]
            if not segs or segs[0].lower() in ("profile.php", "pages", "people", "settings", "groups"):
                return ""
            if re.fullmatch(r"\d{8,22}", segs[0]):
                return ""
            return segs[0].lower()
        except Exception:
            return ""

    def bulk_upsert_fb_pages(self, items: list[dict[str, Any]], selected_default: bool = False, profile_name: str = "") -> dict[str, Any]:
        existing_all = self.list_fb_pages()
        by_name: dict[str, dict[str, Any]] = {}
        by_base_counts: dict[str, int] = {}
        by_base: dict[str, dict[str, Any]] = {}
        by_vanity: dict[str, dict[str, Any]] = {}
        by_fbid: dict[str, dict[str, Any]] = {}
        by_aid: dict[str, dict[str, Any]] = {}
        for ep in existing_all:
            nk = self._norm_page_name(ep.get("page_name", ""))
            bk = self._norm_page_name(self._strip_page_paren(ep.get("page_name", "")))
            if nk and (nk not in by_name or ep.get("selected")):
                by_name[nk] = ep
            if bk:
                by_base_counts[bk] = by_base_counts.get(bk, 0) + 1
                by_base[bk] = ep
            vk = self._vanity_from_url(ep.get("page_url", ""))
            if vk:
                by_vanity[vk] = ep
            fid0 = str(ep.get("fb_page_id") or "").strip()
            aid0 = str(ep.get("mbs_asset_id") or "").strip()
            if fid0:
                by_fbid[fid0] = ep
            if aid0:
                by_aid[aid0] = ep
        for bk, cnt in list(by_base_counts.items()):
            if cnt > 1:
                by_base.pop(bk, None)

        saved: list[dict[str, Any]] = []
        created_n = 0
        skipped_junk = 0
        for raw in items or []:
            if not isinstance(raw, dict):
                continue
            pname = str(raw.get("page_name") or "").strip()
            nk = self._norm_page_name(pname)
            if not pname or len(pname) < 2 or len(pname) > 120 or nk in self._JUNK_FB_PAGE_NAMES:
                skipped_junk += 1
                continue
            if any(nk.startswith(pref) for pref in ("tao ", "create ", "quang ba ", "promote ", "xem them", "see more", "chuyen sang ", "switch to ")):
                skipped_junk += 1
                continue

            fb_id = str(raw.get("fb_page_id") or raw.get("profile_id") or "").strip()
            asset_id = str(raw.get("mbs_asset_id") or raw.get("asset_id") or raw.get("delegate_page_id") or "").strip()
            van = str(raw.get("vanity_slug") or self._vanity_from_url(raw.get("page_url") or "")).strip().lower()
            bk = self._norm_page_name(self._strip_page_paren(pname))
            ex = (
                (by_aid.get(asset_id) if asset_id else None)
                or (by_fbid.get(fb_id) if fb_id else None)
                or (by_vanity.get(van) if van else None)
                or by_name.get(nk)
                or (by_base.get(bk) if bk else None)
            )
            payload = dict(raw)
            if ex:
                payload["id"] = ex["id"]
                ex_status = str(ex.get("status") or "active").strip().lower()
                # Never auto-unblock a permanently blocked Page during bulk scan/import!
                if ex_status == "blocked" and not raw.get("unblock"):
                    payload["status"] = "blocked"
                    payload["selected"] = False
                elif "selected" not in payload:
                    payload["selected"] = ex["selected"]
                if ex.get("profile_name") and not raw.get("force_profile"):
                    payload["profile_name"] = ex["profile_name"]
                # Keep distinct fb_page_id (NPE/profile) and mbs_asset_id (MBS delegate) without overwriting!
                old_fid = str(ex.get("fb_page_id") or "").strip()
                old_aid = str(ex.get("mbs_asset_id") or "").strip()
                if old_fid and (not fb_id or (fb_id == asset_id and old_fid.startswith(("615", "1000")))):
                    payload["fb_page_id"] = old_fid
                if old_aid and not asset_id:
                    payload["mbs_asset_id"] = old_aid
                # Preserve existing vanity page_url if incoming is numeric or empty
                old_purl = str(ex.get("page_url") or "").strip()
                new_purl = str(raw.get("page_url") or "").strip()
                if old_purl and (not new_purl or ("profile.php?id=" in new_purl and "profile.php?id=" not in old_purl)):
                    payload["page_url"] = old_purl
            else:
                if profile_name and not payload.get("profile_name"):
                    payload["profile_name"] = profile_name
                if "selected" not in payload:
                    payload["selected"] = selected_default
                created_n += 1

            rec = self.upsert_fb_page(payload)
            saved.append(rec)
            by_name[self._norm_page_name(rec["page_name"])] = rec
            rv = self._vanity_from_url(rec.get("page_url") or "")
            if rv:
                by_vanity[rv] = rec
            if rec.get("fb_page_id"):
                by_fbid[str(rec["fb_page_id"])] = rec
            if rec.get("mbs_asset_id"):
                by_aid[str(rec["mbs_asset_id"])] = rec
        return {"ok": True, "total_processed": len(saved), "created": created_n, "skipped_junk": skipped_junk, "pages": saved}

    def delete_unselected_fb_pages(self) -> int:
        with self._lock:
            # Preserve permanently blocked Pages so future scans never re-import/re-enable them!
            cur = self._conn.execute("DELETE FROM fb_pages WHERE selected=0 AND LOWER(COALESCE(status,'active')) != 'blocked'")
            self._conn.commit()
            return cur.rowcount

    def delete_fb_page(self, page_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM fb_pages WHERE id=?", (str(page_id).strip(),))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------------- Local Reels Publish Queue (100% Browser Scheduler) ----------------
    def get_queue_video_status_map(self) -> dict[str, str]:
        """Map video filename -> highest-priority status (published > pending/uploading > failed)."""
        prio = {"failed": 1, "pending": 2, "dispatching": 3, "uploading": 3, "commenting": 3, "published": 4}
        out: dict[str, str] = {}
        with self._lock:
            for r in self._conn.execute("SELECT video_filename, status FROM publish_queue WHERE status != 'cancelled'").fetchall():
                fn = str(r["video_filename"] or "").strip()
                st = str(r["status"] or "")
                if fn and prio.get(st, 0) >= prio.get(out.get(fn, ""), 0):
                    out[fn] = "scheduled" if st in ("pending", "dispatching", "uploading", "commenting") else st
            for r in self._conn.execute("SELECT video_filename, status FROM publish_logs WHERE status='published'").fetchall():
                fn = str(r["video_filename"] or "").strip()
                if fn:
                    out[fn] = "published"
        return out

    def preview_or_enqueue_reels_batch(
        self,
        videos: list[dict[str, Any]],
        page_ids: list[str],
        mode: str = "distribute",
        start_after_ts: int | None = None,
        dedupe_scope: str = "page",
        jitter_sec: int = 0,
        commit: bool = True,
    ) -> dict[str, Any]:
        import datetime as _dt
        pages_raw = [self.get_fb_page(pid) for pid in page_ids]
        pages = [p for p in pages_raw if p and str(p.get("status") or "active").lower() != "blocked"]
        blocked_pages = [p for p in pages_raw if p and str(p.get("status") or "active").lower() == "blocked"]
        if not pages:
            if blocked_pages:
                raise ValueError("Các Fanpage bạn chọn đều đang bị chặn đăng vĩnh viễn.")
            raise ValueError("Cần chọn ít nhất 1 Fanpage đích.")
        clean_vids = []
        for v in (videos or []):
            if not isinstance(v, dict):
                continue
            ct = str(v.get("content_type") or "reel").strip().lower()
            vp = str(v.get("video_path") or v.get("path") or "").strip()
            mpaths = [str(x).strip() for x in (v.get("media_paths") or []) if str(x).strip()]
            cap_v = str(v.get("caption") or "").strip()
            if vp or mpaths or (ct in ("feed_text", "group_post") and cap_v):
                clean_vids.append(v)
        if not clean_vids:
            raise ValueError("Cần chọn ít nhất 1 video/ảnh hoặc nhập nội dung bài viết để lên lịch.")

        # Build (page, video) pair list
        per_page_pairs: dict[str, list[dict[str, Any]]] = {p["id"]: [] for p in pages}
        if mode == "all_pages":
            for p in pages:
                per_page_pairs[p["id"]].extend(clean_vids)
        else:
            # Distribute evenly round-robin across selected pages
            for idx, v in enumerate(clean_vids):
                per_page_pairs[pages[idx % len(pages)]["id"]].append(v)

        planned: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = [
            {"page_id": bp["id"], "page_name": bp["page_name"], "video_filename": "*", "reason": "Page đang bị chặn đăng vĩnh viễn"}
            for bp in blocked_pages
        ]
        now = _now()

        with self._lock:
            # Collect existing posted/queued filenames for dedupe
            seen_by_page: dict[str, set[str]] = {}
            seen_by_profile: dict[str, set[str]] = {}
            for r in self._conn.execute("SELECT page_id, profile_name, video_filename FROM publish_queue WHERE status != 'cancelled'").fetchall():
                fn = str(r["video_filename"] or "").strip()
                if fn:
                    seen_by_page.setdefault(str(r["page_id"]), set()).add(fn)
                    seen_by_profile.setdefault(str(r["profile_name"] or "").lower(), set()).add(fn)
            for r in self._conn.execute("SELECT page_id, video_filename FROM publish_logs WHERE status='published'").fetchall():
                fn = str(r["video_filename"] or "").strip()
                if fn:
                    seen_by_page.setdefault(str(r["page_id"]), set()).add(fn)

            for p in pages:
                vlist = per_page_pairs[p["id"]]
                accepted: list[dict[str, Any]] = []
                prof_key = str(p.get("profile_name") or "VIA_01").lower()
                for v in vlist:
                    vp = str(v.get("video_path") or v.get("path") or "").strip()
                    fn = str(v.get("video_filename") or v.get("filename") or pathlib.Path(vp).name).strip()
                    if fn and dedupe_scope == "profile" and fn in seen_by_profile.get(prof_key, set()):
                        skipped.append({"page_id": p["id"], "page_name": p["page_name"], "video_filename": fn, "reason": "Trùng video trên cùng VIA/Profile"})
                        continue
                    if fn and dedupe_scope in ("page", "profile") and fn in seen_by_page.get(p["id"], set()):
                        skipped.append({"page_id": p["id"], "page_name": p["page_name"], "video_filename": fn, "reason": "Đã đăng/lên lịch trên Page này"})
                        continue
                    if fn:
                        seen_by_page.setdefault(p["id"], set()).add(fn)
                        seen_by_profile.setdefault(prof_key, set()).add(fn)
                    accepted.append(v)

                if not accepted:
                    continue
                slot_ts_list = self._compute_next_slots_locked(p, len(accepted), start_after_ts=start_after_ts, jitter_sec=(jitter_sec if commit else 0))
                for v, sts in zip(accepted, slot_ts_list):
                    vp = str(v.get("video_path") or v.get("path") or "").strip()
                    mpaths = [str(x).strip() for x in (v.get("media_paths") or []) if str(x).strip()]
                    if not vp and mpaths:
                        vp = mpaths[0]
                    if vp and vp not in mpaths:
                        mpaths = [vp] + mpaths
                    ctype = str(v.get("content_type") or "reel").strip().lower()
                    if ctype not in ("reel", "feed_text", "feed_photo", "feed_album", "feed_video", "group_post"):
                        ctype = "reel"
                    fn = str(v.get("video_filename") or v.get("filename") or (pathlib.Path(vp).name if vp else f"{ctype}_{uuid.uuid4().hex[:6]}")).strip()
                    raw_cap = str(v.get("caption") or "").strip()
                    raw_cmt = str(v.get("comment_text") if "comment_text" in v else (v.get("comment") or p.get("default_comment") or "")).strip()
                    tlink_id = str(v.get("tracking_link_id") or "").strip()
                    if tlink_id and ("{{link}}" in raw_cap or "{{link}}" in raw_cmt):
                        try:
                            from .link_engine import resolve_link_placeholder
                            raw_cap = resolve_link_placeholder(raw_cap, tlink_id)
                            raw_cmt = resolve_link_placeholder(raw_cmt, tlink_id)
                        except Exception:
                            pass
                    eff_cap = self.resolve_spintax(raw_cap) if commit else raw_cap
                    eff_cmt = self.resolve_spintax(raw_cmt) if commit else raw_cmt
                    mark_ai = bool(v["mark_ai_generated"]) if "mark_ai_generated" in v else bool(p.get("mark_ai_generated", False))
                    pmode = str(v.get("publish_mode") or p.get("publish_mode") or "mbs").strip()
                    qid = f"rq_{uuid.uuid4().hex[:10]}"
                    row_obj = {
                        "id": qid,
                        "page_id": p["id"],
                        "fb_page_id": str(p.get("fb_page_id") or ""),
                        "mbs_asset_id": str(p.get("mbs_asset_id") or ""),
                        "bm_id": str(p.get("bm_id") or ""),
                        "page_name": p["page_name"],
                        "profile_name": str(v.get("profile_name") or p.get("profile_name") or "VIA_01").strip(),
                        "publish_mode": pmode if pmode in ("mbs", "fb_direct") else "mbs",
                        "content_type": ctype,
                        "media_paths": mpaths,
                        "hook_id": str(v.get("hook_id") or "").strip(),
                        "tracking_link_id": tlink_id,
                        "group_id": str(v.get("group_id") or "").strip(),
                        "job_id": str(v.get("job_id") or "").strip(),
                        "video_path": vp,
                        "video_filename": fn,
                        "caption": eff_cap,
                        "comment_text": eff_cmt,
                        "mark_ai_generated": 1 if mark_ai else 0,
                        "post_verified": 0,
                        "scheduled_at": sts,
                        "scheduled_str": _dt.datetime.fromtimestamp(sts).strftime("%Y-%m-%d %H:%M"),
                        "status": "pending",
                        "stage_msg": "Đang chờ tới giờ đăng",
                        "post_url": "",
                        "comment_status": "",
                        "error": "",
                        "attempts": 0,
                        "max_attempts": 3,
                        "started_at": 0,
                        "published_at": 0,
                        "created_at": now,
                        "updated_at": now,
                    }
                    planned.append(row_obj)
                    if commit:
                        self._conn.execute(
                            """
                            INSERT INTO publish_queue (
                                id, page_id, fb_page_id, mbs_asset_id, bm_id, page_name, profile_name, publish_mode,
                                content_type, media_paths, hook_id, tracking_link_id, group_id, post_verified,
                                job_id, video_path, video_filename, caption, comment_text, mark_ai_generated,
                                scheduled_at, status, stage_msg, post_url, comment_status, error,
                                attempts, max_attempts, started_at, published_at, created_at, updated_at
                            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                qid, row_obj["page_id"], row_obj["fb_page_id"], row_obj["mbs_asset_id"], row_obj["bm_id"], row_obj["page_name"],
                                row_obj["profile_name"], row_obj["publish_mode"],
                                ctype, json.dumps(mpaths, ensure_ascii=False), row_obj["hook_id"], tlink_id, row_obj["group_id"], 0,
                                row_obj["job_id"], row_obj["video_path"],
                                row_obj["video_filename"], row_obj["caption"], row_obj["comment_text"], row_obj["mark_ai_generated"],
                                row_obj["scheduled_at"], "pending", row_obj["stage_msg"], "", "", "", 0, 3, 0, 0, now, now,
                            ),
                        )
            if commit:
                self._conn.commit()
        planned.sort(key=lambda x: x["scheduled_at"])
        return {"ok": True, "committed": commit, "count": len(planned), "skipped_count": len(skipped), "items": planned, "skipped": skipped}

    def list_publish_queue(self, status: str | None = None, page_id: str | None = None, profile_name: str | None = None, q: str = "", limit: int = 500) -> list[dict[str, Any]]:
        import datetime as _dt
        clauses = []
        vals: list[Any] = []
        if status and status != "all":
            if status == "active":
                clauses.append("status IN ('dispatching','uploading','commenting')")
            else:
                clauses.append("status=?")
                vals.append(status)
        if page_id:
            clauses.append("page_id=?")
            vals.append(page_id)
        if profile_name:
            clauses.append("LOWER(profile_name)=LOWER(?)")
            vals.append(profile_name)
        if q:
            like = f"%{q.strip()}%"
            clauses.append("(page_name LIKE ? OR video_filename LIKE ? OR caption LIKE ? OR comment_text LIKE ?)")
            vals.extend([like, like, like, like])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        vals.append(max(1, min(2000, int(limit or 500))))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM publish_queue{where} ORDER BY CASE status WHEN 'uploading' THEN 0 WHEN 'commenting' THEN 0 WHEN 'dispatching' THEN 0 WHEN 'pending' THEN 1 WHEN 'failed' THEN 2 ELSE 3 END, scheduled_at ASC LIMIT ?",
                vals,
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["mark_ai_generated"] = bool(d.get("mark_ai_generated"))
            d["post_verified"] = bool(d.get("post_verified"))
            d["content_type"] = str(d.get("content_type") or "reel")
            try:
                d["media_paths"] = json.loads(d.get("media_paths") or "[]") if isinstance(d.get("media_paths"), str) else (d.get("media_paths") or [])
            except Exception:
                d["media_paths"] = []
            d["scheduled_str"] = _dt.datetime.fromtimestamp(int(d["scheduled_at"])).strftime("%Y-%m-%d %H:%M") if d.get("scheduled_at") else ""
            out.append(d)
        return out

    def get_queue_item(self, qid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM publish_queue WHERE id=?", (str(qid).strip(),)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["content_type"] = str(d.get("content_type") or "reel")
            try:
                d["media_paths"] = json.loads(d.get("media_paths") or "[]") if isinstance(d.get("media_paths"), str) else (d.get("media_paths") or [])
            except Exception:
                d["media_paths"] = []
            return d

    def update_queue_item(self, qid: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "caption", "comment_text", "scheduled_at", "status", "stage_msg",
            "post_url", "comment_status", "error", "attempts", "started_at",
            "published_at", "mark_ai_generated", "publish_mode", "profile_name",
            "content_type", "post_verified", "tracking_link_id", "hook_id",
        }
        upd = {k: v for k, v in (fields or {}).items() if k in allowed}
        if not upd:
            return self.get_queue_item(qid)
        if "mark_ai_generated" in upd and isinstance(upd["mark_ai_generated"], bool):
            upd["mark_ai_generated"] = 1 if upd["mark_ai_generated"] else 0
        upd["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in upd)
        with self._lock:
            self._conn.execute(f"UPDATE publish_queue SET {cols} WHERE id=?", (*upd.values(), str(qid).strip()))
            self._conn.commit()
        return self.get_queue_item(qid)

    def delete_queue_item(self, qid: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM publish_queue WHERE id=?", (str(qid).strip(),))
            self._conn.commit()
            return cur.rowcount > 0

    def get_publish_queue_summary(self) -> dict[str, Any]:
        import datetime as _dt
        today0 = self._today_start_ts()
        with self._lock:
            counts = {r["status"]: int(r["cnt"]) for r in self._conn.execute("SELECT status, COUNT(*) AS cnt FROM publish_queue GROUP BY status").fetchall()}
            pub_today = int(self._conn.execute("SELECT COUNT(*) AS cnt FROM publish_queue WHERE status='published' AND published_at >= ?", (today0,)).fetchone()["cnt"])
            nxt = self._conn.execute("SELECT id, page_name, scheduled_at FROM publish_queue WHERE status='pending' ORDER BY scheduled_at ASC LIMIT 1").fetchone()
        pending_n = counts.get("pending", 0)
        active_n = counts.get("dispatching", 0) + counts.get("uploading", 0) + counts.get("commenting", 0)
        pub_n = counts.get("published", 0)
        fail_n = counts.get("failed", 0)
        return {
            "pending": pending_n,
            "active": active_n,
            "published": pub_n,
            "published_today": pub_today,
            "failed": fail_n,
            "total": pending_n + active_n + pub_n + fail_n,
            "next_item": {
                "id": nxt["id"],
                "page_name": nxt["page_name"],
                "scheduled_at": int(nxt["scheduled_at"]),
                "scheduled_str": _dt.datetime.fromtimestamp(int(nxt["scheduled_at"])).strftime("%d/%m %H:%M"),
            } if nxt else None,
        }

    def record_publish_log(self, data: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        lid = str(data.get("id") or "").strip() or f"pub_{uuid.uuid4().hex[:10]}"
        page_id = str(data.get("page_id") or "").strip()
        page = self.get_fb_page(page_id) if page_id else None
        page_name = str(data.get("page_name") or (page or {}).get("page_name") or page_id or "Unknown Page").strip()
        vpath = str(data.get("video_path") or "").strip()
        vfile = str(data.get("video_filename") or (pathlib.Path(vpath).name if vpath else "")).strip()
        status = str(data.get("status") or "published").strip() or "published"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO publish_logs (id, page_id, page_name, job_id, video_path, video_filename, caption, post_url, platform, status, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    page_id,
                    page_name,
                    str(data.get("job_id") or "").strip(),
                    vpath,
                    vfile,
                    str(data.get("caption") or "").strip(),
                    str(data.get("post_url") or "").strip(),
                    str(data.get("platform") or "facebook").strip() or "facebook",
                    status,
                    str(data.get("notes") or "").strip(),
                    now,
                ),
            )
            if page and status in ("published", "scheduled"):
                self._conn.execute("UPDATE fb_pages SET last_posted_at=?, updated_at=? WHERE id=?", (now, now, page_id))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM publish_logs WHERE id=?", (lid,)).fetchone()
            return dict(row) if row else {"id": lid}

    def list_publish_logs(self, page_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if page_id:
                rows = self._conn.execute(
                    "SELECT * FROM publish_logs WHERE page_id=? ORDER BY created_at DESC LIMIT ?",
                    (str(page_id).strip(), max(1, min(200, limit))),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM publish_logs ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(200, limit)),),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_posted_video_keys_for_page(self, page_id: str) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT job_id, video_filename, video_path FROM publish_logs WHERE page_id=? AND status IN ('published','scheduled')",
                (str(page_id).strip(),),
            ).fetchall()
            keys: set[str] = set()
            for r in rows:
                for col in ("job_id", "video_filename", "video_path"):
                    v = str(r[col] or "").strip()
                    if v:
                        keys.add(v)
            return keys


STORE = StudioStore()
