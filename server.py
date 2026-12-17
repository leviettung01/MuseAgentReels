import asyncio
import json
import os
import pathlib
import re
import secrets
import shutil
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from core.config import (
    ASSETS_DIR,
    CHARACTERS_ASSET_DIR,
    DATA_DIR,
    HOST,
    MEDIA_DIR,
    OUTPUT_DIR,
    PORT,
    PROFILES_DIR,
    PROJECTS_DIR,
    REELS_EXT_DIR,
    STATIC_DIR,
    TEMPLATES_DIR,
    detect_gpu_encoder,
    find_chrome,
    get_logs,
    load_settings,
    push_log,
    register_ws,
    save_settings,
    set_main_loop,
    unregister_ws,
)
from core.agent_bridge import AGENT_BRIDGE
from core import analytics_spy as ANALYTICS_SPY
from core import fb_spy as FB_SPY
from core import fb_via_manager as FB_VIA
from core import inbox_groups as INBOX_GROUPS
from core import link_engine as LINK_ENGINE
from core.broll_researcher import allocate_broll_for_variants, list_broll_vault_summary, research_product_broll
from core.mcp_server import handle_mcp_rpc, read_mcp_audit
from core.muse_tunnel import MUSE_TUNNEL, sign_media_token, verify_media_token
from core.muse_worker import MUSE_POOL
from core.orchestrator import ORCHESTRATOR
from core.post_processor import apply_broll_overlay_to_video
from core.product_crawler import crawl_product
from core.proxy_forwarder import check_proxy_health, parse_proxy_line
from core.reels_hub import REELS_HUB
from core.store import STORE, parse_bulk_cookie_lines, parse_cookie_input
from core.telegram_orchestrator import TELEGRAM_ORCHESTRATOR, analyze_incoming_routing
from core.template_registry import REGISTRY, build_default_muse_plan
from core.video_catalog import (
    attach_template_demos,
    delete_final_video_file,
    get_final_videos_quick_counts,
    get_or_create_video_thumb,
    scan_final_videos_overview,
)
from core.tiktok_api import (
    CHOCODE,
    KALO,
    TRIAL_RETRY_PROMPT,
    crawl_to_both_warehouses,
    delete_research_download,
    enrich_product_with_chocode,
    extract_aweme_id,
    extract_no_watermark_url,
    extract_shop_anchors,
    get_chocode_status,
    get_kalodata_status,
    get_tiktok_api_summary,
    get_web_vault_capture_url,
    list_chocode_endpoints,
    list_research_downloads,
    push_to_web_vault,
    save_chocode_api_key,
    save_kalodata_token,
    save_web_vault_capture_url,
    scan_creator_top_videos_and_crawl,
)

_BOOT_TS = int(time.time())


@asynccontextmanager
async def lifespan(_app: FastAPI):
    set_main_loop(asyncio.get_running_loop())
    threading.Thread(target=detect_gpu_encoder, daemon=True).start()
    if os.environ.get("MUSE_SKIP_LEGACY_IMPORT") != "1" and not STORE.list_accounts():
        try:
            STORE.import_legacy_accounts_and_proxies()
        except Exception:
            pass
    if os.environ.get("MUSE_DISABLE_BG") != "1":
        MUSE_POOL.start_background_daemons()
        REELS_HUB.start(asyncio.get_running_loop())
        threading.Thread(target=ORCHESTRATOR.resume_pending_jobs, daemon=True).start()
        adopted = MUSE_TUNNEL.try_adopt_running()
        if not adopted and load_settings().get("auto_start_muse_tunnel"):
            threading.Thread(target=lambda: MUSE_TUNNEL.start(), daemon=True).start()
    else:
        REELS_HUB._loop = asyncio.get_running_loop()
    push_log(f"Muse Agent Studio sẵn sàng tại http://{HOST}:{PORT}", "info", "system")
    yield
    REELS_HUB.stop()
    FB_VIA.FB_VIA_MANAGER.stop_all()
    MUSE_TUNNEL.detach_on_shutdown()
    MUSE_POOL.stop_background_daemons()


app = FastAPI(title="Muse Agent Studio", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id", "MCP-Protocol-Version"],
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
if CHARACTERS_ASSET_DIR.is_dir():
    app.mount("/assets/characters", StaticFiles(directory=str(CHARACTERS_ASSET_DIR)), name="character_assets")


@app.middleware("http")
async def _no_stale_static_cache(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


# ---------------- Auth Helpers ----------------
def _extract_bearer(req: Request) -> str:
    auth_h = req.headers.get("authorization") or ""
    if auth_h.lower().startswith("bearer "):
        return auth_h[7:].strip()
    return (req.headers.get("x-api-key") or "").strip()


def require_api_auth(request: Request) -> None:
    st = load_settings()
    tok = _extract_bearer(request)
    valid = {st.get("api_key", ""), st.get("mcp_token", "")} - {""}
    if not tok or tok not in valid:
        raise HTTPException(status_code=401, detail="Thiếu hoặc sai API Key (Authorization: Bearer <api_key>).")


def _is_loopback(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _safe_resolved_file(raw_path: str) -> pathlib.Path:
    p = pathlib.Path(raw_path).resolve()
    out_root = pathlib.Path(load_settings().get("output_dir") or OUTPUT_DIR).resolve()
    allowed_roots = [DATA_DIR.resolve(), ASSETS_DIR.resolve(), TEMPLATES_DIR.resolve(), out_root]
    if not any(p == r or r in p.parents for r in allowed_roots):
        raise HTTPException(status_code=403, detail="Đường dẫn nằm ngoài thư mục dữ liệu cho phép.")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy tệp.")
    return p


# ---------------- Root & Local UI Bootstrap ----------------
@app.get("/", response_class=HTMLResponse)
def ui_index():
    idx = STATIC_DIR / "index.html"
    if not idx.is_file():
        return HTMLResponse("<h1>Muse Agent Studio</h1><p>Thiếu tệp static/index.html</p>")
    html = idx.read_text(encoding="utf-8")
    css_f = STATIC_DIR / "styles.css"
    js_f = STATIC_DIR / "app.js"
    css_v = str(int(css_f.stat().st_mtime)) if css_f.is_file() else str(_BOOT_TS)
    js_v = str(int(js_f.stat().st_mtime)) if js_f.is_file() else str(_BOOT_TS)
    html = re.sub(r'/static/styles\.css(?:\?v=[^"\']*)?', f"/static/styles.css?v={css_v}", html)
    html = re.sub(r'/static/app\.js(?:\?v=[^"\']*)?', f"/static/app.js?v={js_v}", html)
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/api/v1/ui-bootstrap")
def ui_bootstrap(request: Request):
    if not _is_loopback(request):
        raise HTTPException(status_code=403, detail="Chỉ cho phép truy cập bootstrap từ localhost.")
    st = load_settings()
    return {
        "api_key": st["api_key"],
        "mcp_token": st["mcp_token"],
        "mcp_enabled": st["mcp_enabled"],
        "host": HOST,
        "port": PORT,
    }


@app.get("/api/v1/file")
def serve_local_file(path: str = Query(...)):
    p = _safe_resolved_file(path)
    return FileResponse(str(p))


# ---------------- Health, Settings & Logs ----------------
@app.get("/api/v1/health")
def health():
    accs = STORE.list_accounts(include_secrets=False)
    live_accs = [a for a in accs if a["enabled"] and a["ok"] is not False and a["has_session"]]
    jobs = STORE.list_jobs(limit=5000)
    du = shutil.disk_usage(OUTPUT_DIR)
    st = load_settings()
    vid_counts = get_final_videos_quick_counts()
    return {
        "status": "ok",
        "version": "1.0.0",
        "uptime_sec": int(time.time()) - _BOOT_TS,
        "accounts_total": len(accs),
        "accounts_live": len(live_accs),
        "proxies_total": len(STORE.list_proxies()),
        "characters_count": len(STORE.list_characters()),
        "products_count": len(STORE.list_products()),
        "jobs_total": len(jobs),
        "jobs_completed": sum(1 for j in jobs if j["status"] == "completed"),
        "jobs_running": sum(1 for j in jobs if j["status"] in ("running", "queued")),
        "final_videos_count": vid_counts["final_videos_count"],
        "final_videos_size_gb": vid_counts["final_videos_size_gb"],
        "templates": REGISTRY.summary_counts(),
        "tiktok_api": get_tiktok_api_summary(),
        "gpu_encoder": detect_gpu_encoder(),
        "video_encoder_setting": st.get("video_encoder", "auto"),
        "muse2api_healthy": MUSE_POOL.muse2api_healthy(),
        "mcp_enabled": bool(st.get("mcp_enabled", True)),
        "disk_free_gb": round(du.free / (1024**3), 1),
        "keepalive": MUSE_POOL.keepalive_state,
        **ORCHESTRATOR.get_runtime_stats(),
    }


@app.get("/api/v1/settings", dependencies=[Depends(require_api_auth)])
def get_settings_api():
    return load_settings()


@app.patch("/api/v1/settings", dependencies=[Depends(require_api_auth)])
def patch_settings_api(patch: dict[str, Any] = Body(...)):
    updated = save_settings(patch)
    if patch.get("kalodata_token"):
        try:
            save_kalodata_token(str(patch["kalodata_token"]))
        except Exception:
            pass
    if patch.get("chocode_api_key"):
        try:
            save_chocode_api_key(str(patch["chocode_api_key"]))
        except Exception:
            pass
    push_log("Đã cập nhật cấu hình hệ thống.", "info", "system")
    return updated


@app.post("/api/v1/settings/rotate-keys", dependencies=[Depends(require_api_auth)])
def rotate_keys(payload: dict[str, Any] = Body(default={})):
    patch: dict[str, Any] = {}
    if payload.get("rotate_api_key", True):
        patch["api_key"] = "mas_" + secrets.token_hex(20)
    if payload.get("rotate_mcp_token", True):
        patch["mcp_token"] = "skv_muse_mcp_" + secrets.token_hex(16)
    updated = save_settings(patch)
    push_log("Đã xoay mới API Key / MCP Token.", "warn", "security")
    return {"api_key": updated["api_key"], "mcp_token": updated["mcp_token"]}


@app.get("/api/v1/logs", dependencies=[Depends(require_api_auth)])
def api_logs(limit: int = 120):
    return {"logs": get_logs(limit)}


@app.websocket("/ws/logs")
async def ws_logs(ws: WebSocket):
    await ws.accept()
    register_ws(ws)
    try:
        for item in get_logs(60):
            await ws.send_text(json.dumps(item, ensure_ascii=False))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        unregister_ws(ws)


# ---------------- Accounts ----------------
@app.get("/api/v1/accounts", dependencies=[Depends(require_api_auth)])
def list_accounts():
    return {"accounts": STORE.list_accounts(include_secrets=False)}


@app.post("/api/v1/accounts", dependencies=[Depends(require_api_auth)])
def add_or_update_account(payload: dict[str, Any] = Body(...)):
    raw_bulk = str(payload.get("bulk_text") or payload.get("cookie_header") or (payload.get("cookies") if isinstance(payload.get("cookies"), str) else "") or "")
    if "[{" in raw_bulk and "|" in raw_bulk:
        bulk_items = parse_bulk_cookie_lines(raw_bulk)
        if bulk_items:
            saved = []
            for item in bulk_items:
                acc = STORE.upsert_account(
                    label=item["label"],
                    cookies=item["cookies"],
                    cookies_exp=item["cookies_exp"],
                    email=item["email"],
                    totp_secret=item["totp_secret"],
                    proxy=str(payload.get("proxy") or ""),
                    enabled=True,
                    ok=True if item["cookies"].get("hatch_sess") else None,
                    note=item["note"],
                )
                saved.append(acc)
            push_log(f"Đã nạp SLL {len(saved)} tài khoản Muse từ danh sách FullCookie.", "info", "accounts")
            return {"ok": True, "count": len(saved), "accounts": saved, "account": saved[0]}

    cookies, cexp = parse_cookie_input(payload.get("cookies"), payload.get("cookie_header"))
    if not cookies and not payload.get("email"):
        raise HTTPException(status_code=400, detail="Cần nhập Cookie (JSON, Header hoặc danh sách mail|...|[{cookie}]) hoặc Email.")
    acc = STORE.upsert_account(
        label=str(payload.get("label") or payload.get("email") or "Muse Account"),
        cookies=cookies,
        cookies_exp=cexp,
        email=str(payload.get("email") or ""),
        totp_secret=str(payload.get("totp_secret") or ""),
        proxy=str(payload.get("proxy") or ""),
        enabled=bool(payload.get("enabled", True)),
        ok=True if cookies.get("hatch_sess") else None,
        note="Nạp cookie qua API/UI",
    )
    push_log(f"Đã lưu tài khoản '{acc['label']}' ({acc['cookie_count']} cookies)", "info", "accounts")
    return {"ok": True, "account": acc}


@app.patch("/api/v1/accounts/{aid}", dependencies=[Depends(require_api_auth)])
def patch_account(aid: str, payload: dict[str, Any] = Body(...)):
    acc = STORE.patch_account(aid, payload)
    if not acc:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    return {"ok": True, "account": acc}


@app.delete("/api/v1/accounts/{aid}", dependencies=[Depends(require_api_auth)])
def delete_account(aid: str):
    if not STORE.delete_account(aid):
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    return {"ok": True, "deleted": aid}


@app.post("/api/v1/accounts/import-legacy", dependencies=[Depends(require_api_auth)])
def import_legacy_accounts():
    res = STORE.import_legacy_accounts_and_proxies()
    return {"ok": True, **res, "accounts": STORE.list_accounts(include_secrets=False)}


@app.post("/api/v1/accounts/keepalive", dependencies=[Depends(require_api_auth)])
async def keepalive_all_api(force: bool = True):
    return await asyncio.to_thread(MUSE_POOL.keepalive_all, force)


@app.post("/api/v1/accounts/{aid}/keepalive", dependencies=[Depends(require_api_auth)])
async def keepalive_one_api(aid: str):
    return await asyncio.to_thread(MUSE_POOL.keepalive_account, aid)


@app.post("/api/v1/accounts/auto-login", dependencies=[Depends(require_api_auth)])
async def bulk_auto_login(payload: dict[str, Any] = Body(...)):
    raw_lines = str(payload.get("accounts_text") or "").splitlines()
    enforce_us_ca = bool(payload.get("enforce_us_ca", False))
    headless = bool(payload.get("headless", False))
    default_proxy = str(payload.get("proxy") or "").strip()
    results = []
    for ln in raw_lines:
        s = ln.strip()
        if not s or s.startswith("#") or "@" not in s:
            continue
        parts = [p.strip() for p in s.split("|")]
        email = parts[0]
        totp = ""
        prx = default_proxy
        mail_url = ""
        # Support both mail|pass|2fa|mail_url(|proxy) and legacy mail|totp|proxy
        if len(parts) >= 4 or (len(parts) >= 2 and parts[1].upper() == "NO_PASS"):
            totp = parts[2] if len(parts) >= 3 and parts[2].upper() != "NO_PASS" else ""
            cand3 = parts[3] if len(parts) >= 4 else ""
            if cand3.lower().startswith(("http://", "https://")):
                mail_url = cand3
                if len(parts) >= 5 and parts[4]:
                    prx = parts[4]
            elif cand3:
                prx = cand3
        else:
            totp = parts[1] if len(parts) >= 2 and parts[1].upper() != "NO_PASS" else ""
            if len(parts) >= 3 and parts[2]:
                prx = parts[2]
        if not prx:
            picked = STORE.pick_best_proxy_for_account()
            if picked:
                prx = picked["raw"]
        res = await asyncio.to_thread(MUSE_POOL.auto_login_single, email, totp, prx, enforce_us_ca, headless, mail_url)
        results.append(res)
    return {"ok": True, "count": len(results), "results": results}


@app.post("/api/v1/accounts/{aid}/manual-chrome/open", dependencies=[Depends(require_api_auth)])
def manual_chrome_open(aid: str):
    try:
        return MUSE_POOL.open_manual_chrome(aid)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/accounts/{aid}/manual-chrome/sync", dependencies=[Depends(require_api_auth)])
def manual_chrome_sync(aid: str):
    try:
        return MUSE_POOL.sync_manual_chrome_cookies(aid)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/accounts/{aid}/manual-chrome/close", dependencies=[Depends(require_api_auth)])
def manual_chrome_close(aid: str):
    return MUSE_POOL.close_manual_chrome(aid)


# ---------------- Proxies ----------------
@app.get("/api/v1/proxies", dependencies=[Depends(require_api_auth)])
def list_proxies():
    items = STORE.list_proxies()
    for p in items:
        p["has_auth"] = bool(p.get("username"))
        p.pop("password", None)
    return {"proxies": items}


@app.post("/api/v1/proxies/import", dependencies=[Depends(require_api_auth)])
def import_proxies(payload: dict[str, Any] = Body(...)):
    lines = str(payload.get("proxies_text") or "").splitlines()
    added = []
    for ln in lines:
        item = parse_proxy_line(ln)
        if item:
            added.append(STORE.upsert_proxy(item))
    push_log(f"Đã nạp {len(added)} proxy vào kho.", "info", "proxies")
    return {"ok": True, "count": len(added)}


@app.post("/api/v1/proxies/check-all", dependencies=[Depends(require_api_auth)])
async def check_all_proxies():
    from concurrent.futures import ThreadPoolExecutor
    items = STORE.list_proxies()
    def _check_one(p):
        checked = check_proxy_health(p)
        STORE.upsert_proxy(checked)
        return {
            "id": checked["id"],
            "status": checked["status"],
            "country": checked.get("country", ""),
            "country_code": checked.get("country_code", ""),
            "latency_ms": checked.get("latency_ms", 0),
        }
    def _run():
        if not items:
            return []
        with ThreadPoolExecutor(max_workers=min(10, len(items))) as ex:
            return list(ex.map(_check_one, items))
    results = await asyncio.to_thread(_run)
    live_n = sum(1 for r in results if r["status"] == "live")
    push_log(f"Đã kiểm tra {len(results)} proxy: {live_n} LIVE / {len(results) - live_n} DEAD.", "info", "proxies")
    return {"ok": True, "checked": len(results), "live": live_n, "results": results}


@app.post("/api/v1/proxies/auto-assign", dependencies=[Depends(require_api_auth)])
def auto_assign_proxies(payload: dict[str, Any] = Body(default={})):
    only_enabled = bool(payload.get("only_enabled", True)) if isinstance(payload, dict) else True
    reassign_all = bool(payload.get("reassign_all", True)) if isinstance(payload, dict) else True
    res = STORE.auto_assign_proxies(only_enabled=only_enabled, reassign_all=reassign_all)
    if res["assigned"] == 0 and not [p for p in STORE.list_proxies() if p.get("status") != "dead"]:
        raise HTTPException(status_code=400, detail="Không có proxy khả dụng để phân bổ.")
    push_log(f"Đã phân bổ proxy 1-1 trải đều IP cho {res['assigned']} tài khoản Muse.", "info", "proxies")
    return {"ok": True, **res}


@app.delete("/api/v1/proxies/{pid}", dependencies=[Depends(require_api_auth)])
def delete_proxy(pid: str):
    if not STORE.delete_proxy(pid):
        raise HTTPException(status_code=404, detail="Không tìm thấy proxy.")
    return {"ok": True, "deleted": pid}


# ---------------- Characters (nv1..nv9 + Custom) ----------------
@app.get("/api/v1/characters", dependencies=[Depends(require_api_auth)])
def list_characters():
    return {"characters": STORE.list_characters()}


@app.post("/api/v1/characters", dependencies=[Depends(require_api_auth)])
def save_character(payload: dict[str, Any] = Body(...)):
    if not payload.get("name"):
        raise HTTPException(status_code=400, detail="Cần nhập tên nhân vật.")
    ch = STORE.upsert_character(payload)
    push_log(f"Đã lưu nhân vật KOC '{ch['name']}' ({ch['id']})", "info", "characters")
    return {"ok": True, "character": ch}


@app.post("/api/v1/characters/upload-ref", dependencies=[Depends(require_api_auth)])
async def upload_character_ref(file: UploadFile = File(...), character_id: str = Form(default="")):
    ext = pathlib.Path(file.filename or "ref.jpg").suffix.lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ ảnh .jpg, .png, .webp")
    dst_dir = MEDIA_DIR / "characters"
    dst_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{character_id or uuid.uuid4().hex[:8]}_{int(time.time())}{ext}"
    dst = dst_dir / fname
    dst.write_bytes(await file.read())
    if character_id:
        ch = STORE.get_character(character_id)
        if ch:
            refs = [str(dst)] + [r for r in ch.get("ref_images", []) if r != str(dst)]
            STORE.upsert_character({**ch, "ref_images": refs})
    return {"ok": True, "path": str(dst)}


@app.post("/api/v1/characters/generate-sheet", dependencies=[Depends(require_api_auth)])
async def generate_character_sheet(payload: dict[str, Any] = Body(...)):
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Cần nhập mô tả prompt tạo Character Sheet.")
    refs = list(payload.get("ref_images") or [])
    if payload.get("character_id"):
        ch = STORE.get_character(str(payload["character_id"]))
        if ch:
            refs = list(ch.get("ref_images") or []) + refs
    try:
        res = await asyncio.to_thread(MUSE_POOL.generate, "image", prompt, refs[:3], "16:9", 10, 300)
        return {"ok": True, **res}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.delete("/api/v1/characters/{cid}", dependencies=[Depends(require_api_auth)])
def delete_character(cid: str):
    if not STORE.delete_character(cid):
        raise HTTPException(status_code=404, detail="Không tìm thấy nhân vật.")
    return {"ok": True, "deleted": cid}


# ---------------- Products & Auto-Crawl by ID ----------------
@app.get("/api/v1/products", dependencies=[Depends(require_api_auth)])
def list_products():
    return {"products": STORE.list_products()}


@app.get("/api/v1/products/{pid}", dependencies=[Depends(require_api_auth)])
def get_product(pid: str):
    p = STORE.get_product(pid)
    if not p:
        raise HTTPException(status_code=404, detail=f"Chưa có sản phẩm {pid}")
    return p


@app.post("/api/v1/products/open-tiktok-chrome", dependencies=[Depends(require_api_auth)])
def open_tiktok_chrome(payload: dict[str, Any] = Body(default={})):
    import subprocess
    st = load_settings()
    cdp_port = int(st.get("tiktok_chrome_cdp_port") or 9222)
    chrome = find_chrome()
    if not chrome:
        raise HTTPException(status_code=400, detail="Không tìm thấy Chrome/Edge trên máy.")
    pid = str(payload.get("product_id") or "").strip()
    url = f"https://shop.tiktok.com/view/product/{pid}?region=VN&locale=vi-VN" if pid else "https://shop.tiktok.com/vn"
    prof = PROFILES_DIR / "tiktok_shop_cdp"
    prof.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [
            chrome,
            f"--remote-debugging-port={cdp_port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={prof}",
            "--no-first-run",
            "--no-default-browser-check",
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    push_log(f"Đã mở Chrome TikTok Shop (CDP :{cdp_port}) tại {url}", "info", "crawler")
    return {"ok": True, "cdp_port": cdp_port, "url": url}


@app.post("/api/v1/products/crawl", dependencies=[Depends(require_api_auth)])
async def crawl_product_api(payload: dict[str, Any] = Body(...)):
    raw = str(payload.get("product_input") or payload.get("product_id") or payload.get("url") or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Cần nhập Product ID hoặc link Shopee / TikTok Shop.")
    method = str(payload.get("method") or "auto")
    force_refresh = bool(payload.get("force_refresh", False))
    try:
        res = await asyncio.to_thread(crawl_product, raw, method, int(payload.get("max_images") or 12), force_refresh)
        return {"ok": res.get("status") != "NEED_USER_VERIFY", "product": res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/products/crawl-batch", dependencies=[Depends(require_api_auth)])
async def crawl_product_batch_api(payload: dict[str, Any] = Body(...)):
    raw_items = payload.get("items") or [ln.strip() for ln in str(payload.get("product_inputs_text") or "").splitlines() if ln.strip()]
    method = str(payload.get("method") or "auto")
    force_refresh = bool(payload.get("force_refresh", False))
    results = []
    for item in raw_items:
        try:
            r = await asyncio.to_thread(crawl_product, str(item), method, 12, force_refresh)
            results.append({"input": item, "ok": r.get("status") != "NEED_USER_VERIFY", "product": r})
        except Exception as exc:
            results.append({"input": item, "ok": False, "error": str(exc)})
    return {"ok": True, "count": len(results), "results": results}


@app.post("/api/v1/products/manual", dependencies=[Depends(require_api_auth)])
async def create_manual_product(
    product_id: str = Form(...),
    title: str = Form(...),
    price: str = Form(default=""),
    shop_name: str = Form(default=""),
    description: str = Form(default=""),
    files: list[UploadFile] = File(default=[]),
):
    pid = product_id.strip() or f"manual_{uuid.uuid4().hex[:8]}"
    pdir = PROJECTS_DIR / pid / "product_images"
    pdir.mkdir(parents=True, exist_ok=True)
    saved = []
    for idx, f in enumerate(files, 1):
        ext = pathlib.Path(f.filename or "img.jpg").suffix.lower() or ".jpg"
        dst = pdir / f"prod_{idx}{ext}"
        dst.write_bytes(await f.read())
        saved.append(str(dst))
    rec = {
        "product_id": pid,
        "title": title.strip(),
        "shop_name": shop_name.strip(),
        "price": price.strip(),
        "description": description.strip(),
        "images": saved,
        "source": "manual_upload",
        "info_path": str(pdir / "info.json"),
        "fetched_at": int(time.time()),
    }
    (pdir / "info.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    STORE.upsert_product(rec)
    push_log(f"Đã thêm sản phẩm thủ công {pid} ({len(saved)} ảnh)", "info", "crawler")
    return {"ok": True, "product": rec}


@app.delete("/api/v1/products/{pid}", dependencies=[Depends(require_api_auth)])
def delete_product(pid: str):
    if not STORE.delete_product(pid):
        raise HTTPException(status_code=404, detail="Không tìm thấy sản phẩm.")
    return {"ok": True, "deleted": pid}


# ---------------- Templates Hub (Skill-Video-Veo) ----------------
@app.get("/api/v1/templates/summary", dependencies=[Depends(require_api_auth)])
def templates_summary():
    return REGISTRY.summary_counts()


@app.get("/api/v1/templates/video", dependencies=[Depends(require_api_auth)])
def templates_video_list():
    tpls = attach_template_demos(REGISTRY.list_video_templates())
    return {"templates": tpls}


@app.get("/api/v1/templates/video/{tid}", dependencies=[Depends(require_api_auth)])
def templates_video_detail(tid: str):
    d = REGISTRY.get_video_template_detail(tid)
    if not d:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy template {tid}")
    enriched = attach_template_demos([d])[0]
    return enriched


@app.post("/api/v1/templates/video/{tid}/demo-upload", dependencies=[Depends(require_api_auth)])
async def templates_video_demo_upload(tid: str, file: UploadFile = File(...)):
    meta, fdir = REGISTRY.resolve_video_template(tid)
    if not meta or not fdir:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy template {tid}")
    ext = pathlib.Path(file.filename or "demo.mp4").suffix.lower() or ".mp4"
    if ext not in (".mp4", ".mov", ".webm"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ tệp video .mp4, .mov, .webm")
    dst = fdir / f"demo{ext}"
    dst.write_bytes(await file.read())
    REGISTRY.set_demo_video_path(meta["id"], str(dst.resolve()))
    push_log(f"Đã tải lên video demo cho Template #{meta['code']} ({dst.name})", "info", "templates")
    return {"ok": True, "template_id": meta["id"], "demo_video_path": str(dst.resolve())}


@app.post("/api/v1/templates/video/{tid}/demo-select", dependencies=[Depends(require_api_auth)])
def templates_video_demo_select(tid: str, payload: dict[str, Any] = Body(...)):
    raw_p = str(payload.get("video_path") or "").strip()
    if not raw_p:
        raise HTTPException(status_code=400, detail="Cần truyền video_path.")
    p = _safe_resolved_file(raw_p)
    try:
        res = REGISTRY.set_demo_video_path(tid, str(p))
        push_log(f"Đã gắn video demo {p.name} cho Template {tid}", "info", "templates")
        return res
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.delete("/api/v1/templates/video/{tid}/demo-video", dependencies=[Depends(require_api_auth)])
def templates_video_demo_clear(tid: str):
    try:
        return REGISTRY.set_demo_video_path(tid, "")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ---------------- Final Videos Overview & Cached Poster Thumbnails ----------------
@app.get("/api/v1/videos/overview", dependencies=[Depends(require_api_auth)])
async def videos_overview_api(
    search: str = "",
    character: str = "",
    template: str = "",
    date_range: str = "all",
    sort: str = "newest",
    limit: int = 48,
    offset: int = 0,
):
    return await asyncio.to_thread(
        scan_final_videos_overview,
        search,
        character,
        template,
        date_range,
        sort,
        limit,
        offset,
    )


@app.get("/api/v1/videos/thumb")
async def video_thumb_api(path: str = Query(...)):
    thumb = await asyncio.to_thread(get_or_create_video_thumb, path)
    if not thumb or not thumb.is_file():
        raise HTTPException(status_code=404, detail="Không tạo được ảnh thumbnail cho video.")
    return FileResponse(str(thumb), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@app.delete("/api/v1/videos/file", dependencies=[Depends(require_api_auth)])
def delete_final_video_api(path: str = Query(...)):
    try:
        res = delete_final_video_file(path)
        push_log(f"Đã xóa video final: {pathlib.Path(path).name}", "warn", "videos")
        return res
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.put("/api/v1/templates/video/{tid}/doc", dependencies=[Depends(require_api_auth)])
def templates_video_save_doc(tid: str, payload: dict[str, Any] = Body(...)):
    try:
        return REGISTRY.save_video_template_doc(tid, str(payload.get("filename") or ""), str(payload.get("content") or ""))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/templates/role-skills", dependencies=[Depends(require_api_auth)])
def templates_role_skills():
    return {"role_skills": REGISTRY.list_role_skills()}


@app.get("/api/v1/templates/role-skills/{filename}", dependencies=[Depends(require_api_auth)])
def templates_role_skill_detail(filename: str):
    txt = REGISTRY.get_role_skill(filename)
    if txt is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy role skill.")
    return {"filename": filename, "content": txt}


@app.get("/api/v1/templates/character-sheets", dependencies=[Depends(require_api_auth)])
def templates_char_sheets():
    return {"templates": REGISTRY.list_character_sheets()}


@app.get("/api/v1/templates/subtitles", dependencies=[Depends(require_api_auth)])
def templates_subtitles():
    return REGISTRY.list_subtitles()


@app.get("/api/v1/templates/thumbnails", dependencies=[Depends(require_api_auth)])
def templates_thumbnails(category: str | None = None):
    return REGISTRY.list_thumbnails(category=category)


@app.get("/api/v1/templates/fashion", dependencies=[Depends(require_api_auth)])
def templates_fashion(category: str = "", search: str = "", limit: int = 40, offset: int = 0):
    return REGISTRY.list_fashion_catalog(category=category, search=search, limit=limit, offset=offset)


@app.get("/api/v1/templates/workflows", dependencies=[Depends(require_api_auth)])
def templates_workflows():
    return {"workflows": REGISTRY.list_saved_workflows()}


# ---------------- Script Preview & Anchor Compose ----------------
@app.post("/api/v1/scripts/generate", dependencies=[Depends(require_api_auth)])
def generate_script_plan(payload: dict[str, Any] = Body(...)):
    tpl_meta, _ = REGISTRY.resolve_video_template(str(payload.get("template_id") or "001_nha_xuong"))
    if not tpl_meta:
        raise HTTPException(status_code=404, detail="Template không tồn tại.")
    prod = STORE.get_product(str(payload.get("product_id") or "")) if payload.get("product_id") else None
    ch = STORE.get_character(str(payload.get("character_id") or "")) if payload.get("character_id") else None
    plan = build_default_muse_plan(
        tpl_meta,
        prod,
        ch,
        custom_topic=str(payload.get("custom_topic") or ""),
        num_scenes=payload.get("num_scenes"),
        scene_duration_sec=payload.get("scene_duration_sec"),
    )
    return {"ok": True, "plan": plan}


@app.post("/api/v1/media/compose-anchor", dependencies=[Depends(require_api_auth)])
async def compose_anchor(payload: dict[str, Any] = Body(...), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if idempotency_key:
        st, saved = STORE.check_idempotency(idempotency_key, payload)
        if st == "hit" and saved is not None:
            return saved
        if st == "conflict":
            raise HTTPException(status_code=409, detail="Idempotency-Key xung đột với payload khác.")
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Cần nhập prompt ghép ảnh Anchor.")
    refs = list(payload.get("ref_images") or [])
    if payload.get("character_id"):
        ch = STORE.get_character(str(payload["character_id"]))
        if ch and ch.get("ref_images"):
            refs.append(ch["ref_images"][0])
    if payload.get("product_id"):
        pr = STORE.get_product(str(payload["product_id"]))
        if pr and pr.get("images"):
            refs.extend(pr["images"][:2])
    try:
        res = await asyncio.to_thread(MUSE_POOL.generate, "image", prompt, refs[:3], str(payload.get("aspect_ratio") or "9:16"), 10, 300)
        out = {"ok": True, **res}
        if idempotency_key:
            STORE.save_idempotency(idempotency_key, payload, out)
        return out
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ---------------- Jobs & SLL Batch Queue ----------------
@app.get("/api/v1/jobs", dependencies=[Depends(require_api_auth)])
def list_jobs(status: str | None = None, batch_id: str | None = None, limit: int = 100):
    return {"jobs": STORE.list_jobs(status=status, batch_id=batch_id, limit=limit)}


@app.post("/api/v1/jobs", dependencies=[Depends(require_api_auth)])
def create_job(payload: dict[str, Any] = Body(...), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if idempotency_key:
        st, saved = STORE.check_idempotency(idempotency_key, payload)
        if st == "hit" and saved is not None:
            return saved
        if st == "conflict":
            raise HTTPException(status_code=409, detail="Idempotency-Key đã được dùng với payload khác.")
    job = ORCHESTRATOR.submit_job(payload, run_async=bool(payload.get("run_async", True)))
    resp = {"ok": True, "job": job}
    if idempotency_key:
        STORE.save_idempotency(idempotency_key, payload, resp)
    return resp


@app.post("/api/v1/jobs/batch", dependencies=[Depends(require_api_auth)])
def create_batch(payload: dict[str, Any] = Body(...), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if idempotency_key:
        st, saved = STORE.check_idempotency(idempotency_key, payload)
        if st == "hit" and saved is not None:
            return saved
        if st == "conflict":
            raise HTTPException(status_code=409, detail="Idempotency-Key đã được dùng với payload khác.")
    try:
        res = ORCHESTRATOR.submit_batch(payload, run_async=bool(payload.get("run_async", True)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    resp = {"ok": True, **res}
    if idempotency_key:
        STORE.save_idempotency(idempotency_key, payload, resp)
    return resp


@app.get("/api/v1/jobs/{jid}", dependencies=[Depends(require_api_auth)])
def get_job(jid: str):
    j = STORE.get_job(jid)
    if not j:
        raise HTTPException(status_code=404, detail="Không tìm thấy job.")
    return j


@app.post("/api/v1/jobs/{jid}/retry-scene", dependencies=[Depends(require_api_auth)])
def retry_scene_api(jid: str, payload: dict[str, Any] = Body(...)):
    nums = payload.get("scene_numbers") or []
    if not nums:
        raise HTTPException(status_code=400, detail="Cần truyền danh sách scene_numbers.")
    try:
        return {"ok": True, "job": ORCHESTRATOR.retry_scenes(jid, nums, payload.get("override_prompts"))}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/v1/jobs/{jid}/remux", dependencies=[Depends(require_api_auth)])
async def remux_job_api(jid: str, payload: dict[str, Any] = Body(default={})):
    try:
        return await asyncio.to_thread(ORCHESTRATOR.remux_job, jid, payload.get("post_production"), payload.get("updated_scenes"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/v1/jobs/{jid}/retry", dependencies=[Depends(require_api_auth)])
def retry_job_api(jid: str):
    try:
        return {"ok": True, "job": ORCHESTRATOR.retry_job(jid)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/jobs/{jid}/stop", dependencies=[Depends(require_api_auth)])
def stop_job_api(jid: str):
    try:
        return {"ok": True, "job": ORCHESTRATOR.stop_job(jid)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.delete("/api/v1/jobs/{jid}", dependencies=[Depends(require_api_auth)])
def delete_job_api(jid: str):
    if not STORE.delete_job(jid):
        raise HTTPException(status_code=404, detail="Không tìm thấy job.")
    return {"ok": True, "deleted": jid}


# ---------------- B-Roll 3-Layer Overlay Research & Face-Safe Compositor (Template 04) ----------------
@app.get("/api/v1/broll/vault", dependencies=[Depends(require_api_auth)])
def broll_vault_api():
    return {"ok": True, **list_broll_vault_summary()}


@app.post("/api/v1/broll/research", dependencies=[Depends(require_api_auth)])
async def broll_research_api(payload: dict[str, Any] = Body(...)):
    pid = str(payload.get("product_id") or "").strip()
    pname = str(payload.get("product_name") or "").strip()
    if not pid and not pname:
        raise HTTPException(status_code=400, detail="Cần truyền product_id hoặc product_name.")
    prod = STORE.get_product(pid) if pid else None
    if prod and not pname:
        pname = str(prod.get("title") or "")
    prod_imgs = list(payload.get("product_images") or (prod or {}).get("images") or [])
    res = await asyncio.to_thread(
        research_product_broll,
        product_id=pid,
        product_name=pname,
        symptom_queries=payload.get("symptom_queries") or [],
        ingredient_queries=payload.get("ingredient_queries") or [],
        product_images=prod_imgs,
        target_total_videos=int(payload.get("target_total_videos") or 8),
        product_video_quota=int(payload.get("product_video_quota") or 5),
        symptom_video_quota=int(payload.get("symptom_video_quota") if payload.get("symptom_video_quota") is not None else 2),
        ingredient_video_quota=int(payload.get("ingredient_video_quota") if payload.get("ingredient_video_quota") is not None else 2),
        force_refresh=bool(payload.get("force_refresh", False)),
        make_sheets=bool(payload.get("make_sheets", True)),
    )
    n_var = int(payload.get("variant_count") or 3)
    plans = allocate_broll_for_variants(
        segments=res.get("segments") or [],
        variant_count=n_var,
        video_duration_sec=float(payload.get("video_duration_sec") or 34.0),
        has_comment_card=bool(payload.get("has_comment_card", False)),
        beats_per_video=int(payload.get("beats_per_video") or 7),
        pdp_image_segments=res.get("pdp_image_segments") or [],
    )
    res["variant_plans"] = plans
    return res


@app.post("/api/v1/broll/apply", dependencies=[Depends(require_api_auth)])
async def broll_apply_api(payload: dict[str, Any] = Body(...)):
    base_video = str(payload.get("base_video_path") or "").strip()
    out_video = str(payload.get("output_mp4") or "").strip()
    overlays = payload.get("overlays") or []
    if not base_video or not overlays:
        raise HTTPException(status_code=400, detail="Cần truyền base_video_path và danh sách overlays.")
    if not out_video:
        bp = pathlib.Path(base_video)
        out_video = str(bp.with_name(f"{bp.stem}_overlay{bp.suffix}"))
    try:
        info = await asyncio.to_thread(
            apply_broll_overlay_to_video,
            base_video_path=base_video,
            output_mp4=out_video,
            overlays=overlays,
            character_id=str(payload.get("character_id") or ""),
            has_subtitles=bool(payload.get("has_subtitles", True)),
            has_comment_card=bool(payload.get("has_comment_card", False)),
            comment_card_end_sec=float(payload.get("comment_card_end_sec") or 5.5),
            card_w=int(payload.get("card_w") or 680),
            card_h=int(payload.get("card_h") or 560),
            avoid_speaker_face=bool(payload.get("avoid_speaker_face", True)),
            subtitle_cfg=payload.get("subtitle"),
            scenes_meta=payload.get("scenes_meta"),
        )
        return {"ok": True, **info}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------- TikTok & TikTok Shop Dual-Platform API (KaloData + ChoCode 145 Endpoints) ----------------
@app.get("/api/v1/tiktok-api/status", dependencies=[Depends(require_api_auth)])
async def tiktok_api_status(check_health: bool = False):
    kalo_st = get_kalodata_status()
    cho_st = await asyncio.to_thread(get_chocode_status, check_health)
    dls = list_research_downloads()
    web_u = get_web_vault_capture_url()
    return {
        "ok": True,
        "kalodata": kalo_st,
        "chocode": cho_st,
        "web_vault_capture_url": web_u,
        "downloads_count": len(dls),
    }


@app.post("/api/v1/tiktok-api/keys", dependencies=[Depends(require_api_auth)])
async def tiktok_api_save_keys(payload: dict[str, Any] = Body(...)):
    res: dict[str, Any] = {"ok": True}
    if "kalodata_token" in payload and str(payload.get("kalodata_token") or "").strip():
        res["kalodata_saved"] = save_kalodata_token(str(payload["kalodata_token"]))
    if "kalodata_trial_mode" in payload:
        save_settings({"kalodata_trial_mode": bool(payload["kalodata_trial_mode"])})
    if "chocode_api_key" in payload and str(payload.get("chocode_api_key") or "").strip():
        res["chocode_saved"] = save_chocode_api_key(str(payload["chocode_api_key"]))
    if "web_vault_capture_url" in payload:
        res["web_vault_capture_url"] = save_web_vault_capture_url(str(payload.get("web_vault_capture_url") or ""))
    verify = bool(payload.get("verify", False))
    res["kalodata"] = get_kalodata_status()
    res["chocode"] = await asyncio.to_thread(get_chocode_status, verify)
    res["web_vault_capture_url"] = get_web_vault_capture_url()
    return res


@app.post("/api/v1/tiktok-api/scan-creator", dependencies=[Depends(require_api_auth)])
async def tiktok_scan_creator_api(payload: dict[str, Any] = Body(...)):
    username = str(payload.get("username") or "").strip().lstrip("@")
    if not username:
        raise HTTPException(status_code=400, detail="Cần nhập @username kênh TikTok.")
    limit = max(1, min(50, int(payload.get("limit") or 20)))
    days_raw = payload.get("days", 7)
    days = int(days_raw) if (days_raw is not None and str(days_raw).strip() != "" and int(days_raw) > 0) else None
    sort_by = str(payload.get("sort_by") or "views")
    crawl_local = bool(payload.get("crawl_local", True))
    sync_web = bool(payload.get("sync_web", True))
    capture_url = str(payload.get("capture_url") or "").strip() or None
    try:
        res = await asyncio.to_thread(
            scan_creator_top_videos_and_crawl,
            username,
            limit,
            days,
            sort_by,
            crawl_local,
            sync_web,
            capture_url,
            bool(payload.get("sync_videos_to_web", False)),
            f"🤖 Studio Scan @{username}",
        )
        STORE.save_research_item(
            {
                "platform": "dual",
                "action": "scan_creator",
                "query": f"@{username} (limit={limit}, days={days})",
                "status": "completed",
                "summary": f"Quét @{username}: {res['returned_videos_count']} video · {res['unique_products_count']} SP gắn giỏ",
                "payload": res,
                "meta_info": f"quota={res.get('quota_remaining') or ''}",
            }
        )
        return res
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/tiktok-api/web-vault/push", dependencies=[Depends(require_api_auth)])
async def tiktok_web_vault_push_api(payload: dict[str, Any] = Body(...)):
    items = payload.get("items") or ([payload["text"]] if payload.get("text") else [])
    clean_items = [str(x).strip() for x in items if str(x).strip()]
    if not clean_items:
        raise HTTPException(status_code=400, detail="Cần truyền items hoặc text (Product ID / URL).")
    crawl_local = bool(payload.get("crawl_local", True))
    cap_url = str(payload.get("capture_url") or "").strip() or None
    results = []
    for it in clean_items:
        if crawl_local:
            r = await asyncio.to_thread(crawl_to_both_warehouses, it, "auto", cap_url, True, True)
        else:
            r = {"input": it, **(await asyncio.to_thread(push_to_web_vault, it, cap_url))}
        results.append(r)
    return {"ok": True, "count": len(results), "results": results}


@app.post("/api/v1/tiktok-api/kalodata/submit", dependencies=[Depends(require_api_auth)])
async def tiktok_kalodata_submit(payload: dict[str, Any] = Body(...)):
    query = str(payload.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="Cần nhập câu hỏi phân tích cho KaloData.")
    st = load_settings()
    trial_mode = bool(payload.get("trial_mode", st.get("kalodata_trial_mode", True)))
    task_id = str(payload.get("task_id") or "").strip() or None
    try:
        sub = await asyncio.to_thread(KALO.submit_query, query, task_id, trial_mode)
        hist = STORE.save_research_item(
            {
                "platform": "kalodata",
                "action": "ask",
                "query": query,
                "task_id": sub["task_id"],
                "status": sub.get("status", "submitted"),
                "summary": "Đang chờ KaloPilot xử lý...",
                "payload": {"task_id": sub["task_id"], "status": sub.get("status", "submitted"), "trial_mode": trial_mode},
            }
        )
        return {"ok": True, "task_id": sub["task_id"], "status": sub["status"], "history_id": hist["id"]}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/v1/tiktok-api/kalodata/result", dependencies=[Depends(require_api_auth)])
async def tiktok_kalodata_result(
    task_id: str | None = None,
    wait: bool = False,
    max_wait_sec: int = 120,
    auto_retry_trial: bool = True,
):
    try:
        if wait:
            res = await asyncio.to_thread(
                KALO.wait_for_result,
                task_id,
                0.0,
                10.0,
                float(max(5, min(300, max_wait_sec))),
            )
        else:
            res = await asyncio.to_thread(KALO.get_result, task_id)

        err_code = (res.get("error") or {}).get("code")
        if res.get("status") == "error" and err_code == "MEMBERSHIP_REQUIRED" and auto_retry_trial:
            retry_sub = await asyncio.to_thread(KALO.submit_query, TRIAL_RETRY_PROMPT, res["task_id"], False)
            return {
                "ok": True,
                "retried_trial": True,
                "task_id": retry_sub["task_id"],
                "status": "running",
                "message": "Chạm giới hạn gói Trial — đã tự động gửi lại với ràng buộc an toàn (1 category, <=10 dòng).",
            }

        clean_res = {k: v for k, v in res.items() if k != "raw"}
        if res.get("status") not in ("running", "submitted"):
            prev = STORE.get_research_by_task_id(res["task_id"])
            STORE.save_research_item(
                {
                    "id": prev["id"] if prev else "",
                    "platform": "kalodata",
                    "action": "ask",
                    "query": prev["query"] if prev else f"task_id={res['task_id']}",
                    "task_id": res["task_id"],
                    "status": res.get("status", "completed"),
                    "summary": (res.get("markdown") or "")[:360],
                    "payload": clean_res,
                    "meta_info": f"credits={res.get('credits_consumed')}" if res.get("credits_consumed") is not None else "",
                }
            )
        return {"ok": res.get("status") != "error", **clean_res}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/tiktok-api/kalodata/ask", dependencies=[Depends(require_api_auth)])
async def tiktok_kalodata_ask(payload: dict[str, Any] = Body(...)):
    query = str(payload.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="Cần nhập câu hỏi phân tích cho KaloData.")
    st = load_settings()
    trial_mode = bool(payload.get("trial_mode", st.get("kalodata_trial_mode", True)))
    task_id = str(payload.get("task_id") or "").strip() or None
    max_wait = max(15.0, min(300.0, float(payload.get("max_wait_seconds") or 180)))
    try:
        res = await asyncio.to_thread(
            KALO.ask,
            query,
            task_id,
            trial_mode,
            True,
            12.0,
            10.0,
            max_wait,
        )
        clean_res = {k: v for k, v in res.items() if k != "raw"}
        hist = STORE.save_research_item(
            {
                "platform": "kalodata",
                "action": "ask",
                "query": query,
                "task_id": res.get("task_id", ""),
                "status": res.get("status", "completed"),
                "summary": (res.get("markdown") or "")[:360],
                "payload": clean_res,
                "meta_info": f"credits={res.get('credits_consumed')}" if res.get("credits_consumed") is not None else "",
            }
        )
        return {"ok": res.get("status") != "error", "history_id": hist["id"], **clean_res}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/tiktok-api/chocode/search", dependencies=[Depends(require_api_auth)])
async def tiktok_chocode_search(payload: dict[str, Any] = Body(...)):
    keyword = str(payload.get("keyword") or "").strip()
    if not keyword:
        raise HTTPException(status_code=400, detail="Cần nhập từ khóa tìm kiếm.")
    stype = str(payload.get("type") or "shop_products").strip()
    count = max(1, min(50, int(payload.get("count") or 20)))
    offset = max(0, int(payload.get("offset") or 0))
    try:
        def _run():
            if stype == "affiliate_products":
                return CHOCODE.search_affiliate_products(keyword, count=count)
            if stype == "affiliate_videos":
                return CHOCODE.search_affiliate_videos(keyword, count=count)
            if stype == "affiliate_creators":
                return CHOCODE.search_affiliate_creators(keyword, count=count)
            if stype == "videos":
                return CHOCODE.search_videos(keyword, count=count, offset=offset)
            if stype == "general":
                return CHOCODE.search_general(keyword, count=count, offset=offset)
            if stype == "users":
                return CHOCODE.search_users(keyword, count=count, cursor=offset)
            if stype == "live":
                return CHOCODE.search_live(keyword, count=count, offset=offset)
            return CHOCODE.search_shop_products(keyword, count=count)

        data = await asyncio.to_thread(_run)
        STORE.save_research_item(
            {
                "platform": "chocode",
                "action": f"search:{stype}",
                "query": keyword,
                "status": "completed",
                "summary": f"ChoCode search ({stype}): {keyword}",
                "payload": data,
                "meta_info": f"quota={CHOCODE.last_quota_remaining}" if CHOCODE.last_quota_remaining else "",
            }
        )
        return {"ok": True, "type": stype, "keyword": keyword, "quota_remaining": CHOCODE.last_quota_remaining, "data": data}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/tiktok-api/chocode/product", dependencies=[Depends(require_api_auth)])
async def tiktok_chocode_product(payload: dict[str, Any] = Body(...)):
    pid = str(payload.get("product_id") or "").strip()
    if not pid:
        raise HTTPException(status_code=400, detail="Cần nhập product_id TikTok Shop.")
    action = str(payload.get("action") or "affiliate_info").strip()
    seller_id = str(payload.get("seller_id") or "").strip() or None
    aweme_id = str(payload.get("aweme_id") or "").strip() or None
    keyword = str(payload.get("keyword") or "").strip() or None
    count = max(1, min(50, int(payload.get("count") or 20)))
    try:
        def _run():
            if action == "enrich":
                return enrich_product_with_chocode(
                    product_id=pid,
                    seller_id=seller_id,
                    keyword=keyword,
                    include_detail=bool(payload.get("include_detail", False)),
                    include_reviews=bool(payload.get("include_reviews", False)),
                    video_count=count,
                    download_videos=bool(payload.get("download_videos", False)),
                    max_downloads=int(payload.get("max_downloads") or 3),
                )
            if action == "detail":
                return CHOCODE.get_product_detail(pid, seller_id=seller_id, aweme_id=aweme_id)
            if action == "skus":
                return CHOCODE.get_product_skus(pid, seller_id=seller_id, aweme_id=aweme_id)
            if action == "reviews":
                return CHOCODE.get_product_reviews(pid, seller_id=seller_id, size=count)
            if action == "affiliate_videos":
                return CHOCODE.get_product_affiliate_videos(pid, seller_id=seller_id, keyword=keyword, count=count)
            if action == "share_link":
                return CHOCODE.get_affiliate_share_link(pid, seller_id=seller_id, aweme_id=aweme_id)
            return CHOCODE.get_product_affiliate_info(pid, seller_id=seller_id, aweme_id=aweme_id)

        data = await asyncio.to_thread(_run)
        STORE.save_research_item(
            {
                "platform": "dual" if action == "enrich" else "chocode",
                "action": f"product:{action}",
                "query": pid,
                "status": "completed",
                "summary": f"ChoCode product ({action}): {pid}",
                "payload": data,
                "meta_info": f"quota={CHOCODE.last_quota_remaining}" if CHOCODE.last_quota_remaining else "",
            }
        )
        return {"ok": True, "product_id": pid, "action": action, "quota_remaining": CHOCODE.last_quota_remaining, "data": data}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/tiktok-api/chocode/creator", dependencies=[Depends(require_api_auth)])
async def tiktok_chocode_creator(payload: dict[str, Any] = Body(...)):
    username = str(payload.get("username") or "").strip().lstrip("@")
    if not username:
        raise HTTPException(status_code=400, detail="Cần nhập @username của Creator.")
    mode = str(payload.get("mode") or "profile").strip()
    limit = max(1, min(50, int(payload.get("limit") or 20)))
    since = payload.get("since")
    try:
        def _run():
            if mode == "videos":
                return CHOCODE.get_creator_videos(username, limit=limit, since=since)
            if mode == "affiliate":
                return CHOCODE.get_creator_affiliate_profile(username)
            return CHOCODE.get_creator_profile(username)

        data = await asyncio.to_thread(_run)
        STORE.save_research_item(
            {
                "platform": "chocode",
                "action": f"creator:{mode}",
                "query": f"@{username}",
                "status": "completed",
                "summary": f"ChoCode creator @{username} ({mode})",
                "payload": data,
                "meta_info": f"quota={CHOCODE.last_quota_remaining}" if CHOCODE.last_quota_remaining else "",
            }
        )
        return {"ok": True, "username": username, "mode": mode, "quota_remaining": CHOCODE.last_quota_remaining, "data": data}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/v1/tiktok-api/chocode/video", dependencies=[Depends(require_api_auth)])
async def tiktok_chocode_video(payload: dict[str, Any] = Body(...)):
    raw_id = str(payload.get("aweme_id") or "").strip()
    if not raw_id:
        raise HTTPException(status_code=400, detail="Cần nhập aweme_id hoặc URL video TikTok.")
    action = str(payload.get("action") or "play_url").strip()
    count = max(1, min(50, int(payload.get("count") or 20)))
    cursor = max(0, int(payload.get("cursor") or 0))
    prefix = str(payload.get("prefix") or "").strip()
    try:
        def _run():
            if action == "batch":
                data = CHOCODE.get_video_batch(raw_id)
                details = data.get("aweme_details") or []
                videos = [
                    {
                        "aweme_id": aw.get("id") or aw.get("aweme_id"),
                        "desc": aw.get("desc"),
                        "create_time": aw.get("create_time"),
                        "stats": aw.get("statistics") or aw.get("stats"),
                        "no_watermark_url": extract_no_watermark_url(aw),
                        "attached_products": extract_shop_anchors(aw),
                    }
                    for aw in details
                    if isinstance(aw, dict)
                ]
                return {"count": len(videos), "videos": videos, "raw_keys": list(data.keys())}
            aid = extract_aweme_id(raw_id) or raw_id
            if action == "download":
                return CHOCODE.download_video_no_watermark(aid, output_path=None, prefix=prefix)
            if action == "detail":
                data = CHOCODE.get_video_detail(aid)
                aw = data.get("aweme_detail") if isinstance(data.get("aweme_detail"), dict) else data
                return {
                    "no_watermark_url": extract_no_watermark_url(data),
                    "attached_products": extract_shop_anchors(aw),
                    "data": data,
                }
            if action == "comments":
                return CHOCODE.get_video_comments(aid, cursor=cursor, count=count)
            data = CHOCODE.get_video_play_url(aid)
            return {"no_watermark_url": extract_no_watermark_url(data), "data": data}

        out = await asyncio.to_thread(_run)
        return {"ok": True, "action": action, "quota_remaining": CHOCODE.last_quota_remaining, "result": out}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/v1/tiktok-api/chocode/endpoints", dependencies=[Depends(require_api_auth)])
def tiktok_chocode_endpoints(tag: str | None = None, keyword: str | None = None, endpoint: str | None = None):
    return list_chocode_endpoints(tag=tag, keyword=keyword, endpoint=endpoint)


@app.post("/api/v1/tiktok-api/chocode/call", dependencies=[Depends(require_api_auth)])
async def tiktok_chocode_call(payload: dict[str, Any] = Body(...)):
    endpoint = str(payload.get("endpoint") or "").strip()
    if not endpoint:
        raise HTTPException(status_code=400, detail="Cần truyền tên endpoint ChoCode (VD: get_trending_searches).")
    method = str(payload.get("method") or "AUTO").strip()
    params = payload.get("params") if isinstance(payload.get("params"), dict) else None
    body = payload.get("body") if isinstance(payload.get("body"), dict) else None
    try:
        data = await asyncio.to_thread(CHOCODE.call, endpoint, method, params, body)
        return {"ok": True, "endpoint": endpoint, "quota_remaining": CHOCODE.last_quota_remaining, "data": data}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/v1/tiktok-api/history", dependencies=[Depends(require_api_auth)])
def tiktok_api_history(platform: str | None = None, limit: int = 30):
    return {"items": STORE.list_research_history(platform=platform, limit=limit, include_payload=False)}


@app.get("/api/v1/tiktok-api/history/{rid}", dependencies=[Depends(require_api_auth)])
def tiktok_api_history_detail(rid: str):
    item = STORE.get_research_item(rid)
    if not item:
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch sử research.")
    return item


@app.delete("/api/v1/tiktok-api/history/{rid}", dependencies=[Depends(require_api_auth)])
def tiktok_api_history_delete(rid: str):
    if not STORE.delete_research_item(rid):
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch sử research.")
    return {"ok": True, "deleted": rid}


@app.get("/api/v1/tiktok-api/downloads", dependencies=[Depends(require_api_auth)])
def tiktok_api_downloads():
    return {"downloads": list_research_downloads()}


@app.delete("/api/v1/tiktok-api/downloads/{filename}", dependencies=[Depends(require_api_auth)])
def tiktok_api_delete_download(filename: str):
    if not delete_research_download(filename):
        raise HTTPException(status_code=404, detail="Không tìm thấy file video đã tải.")
    return {"ok": True, "deleted": filename}


# ---------------- Telegram Multi-Subagent Orchestrator API ----------------
@app.get("/api/v1/telegram/tasks", dependencies=[Depends(require_api_auth)])
def telegram_tasks_list(limit: int = 30):
    return {"ok": True, **TELEGRAM_ORCHESTRATOR.get_dashboard(limit=limit)}


@app.get("/api/v1/telegram/tasks/{tid}", dependencies=[Depends(require_api_auth)])
def telegram_task_detail(tid: str):
    tk = STORE.get_tg_task(tid)
    if not tk:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tác vụ Telegram {tid}.")
    return {"ok": True, "task": tk}


@app.post("/api/v1/telegram/tasks/{tid}/cancel", dependencies=[Depends(require_api_auth)])
def telegram_task_cancel(tid: str):
    res = TELEGRAM_ORCHESTRATOR.cancel_task(tid)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error") or "Không thể hủy tác vụ.")
    return res


@app.post("/api/v1/telegram/dispatch", dependencies=[Depends(require_api_auth)])
async def telegram_dispatch_api(payload: dict[str, Any] = Body(...)):
    text = str(payload.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Cần truyền nội dung lệnh text.")
    reply_to = payload.get("reply_to")
    if not reply_to and (payload.get("reply_to_message_id") or payload.get("reply_text")):
        reply_to = {
            "message_id": int(payload.get("reply_to_message_id") or 0),
            "text": str(payload.get("reply_text") or ""),
        }
    if payload.get("dry_run"):
        return {"ok": True, "routing": analyze_incoming_routing(text, reply_to)}
    send_tg = bool(payload.get("send_tg", False))
    run_async = bool(payload.get("run_async", True))
    msg = {
        "text": text,
        "chat_id": payload.get("chat_id"),
        "message_id": payload.get("message_id"),
        "reply_to": reply_to,
    }
    return await asyncio.to_thread(TELEGRAM_ORCHESTRATOR.submit_incoming_message, msg, send_tg, run_async)


# ---------------- MCP Server (Streamable HTTP 2025-03-26 + Legacy SSE + Muse Tunnel) ----------------
_MCP_SESSIONS: dict[str, float] = {}
_MCP_SSE_QUEUES: dict[str, asyncio.Queue[str]] = {}


def _verify_mcp_auth(request: Request, url_token: str = "") -> str:
    st = load_settings()
    if not st.get("mcp_enabled", True):
        raise HTTPException(status_code=403, detail="MCP Server đang tắt trong cấu hình.")
    tok = (
        url_token.strip()
        or _extract_bearer(request)
        or (request.query_params.get("token") or "").strip()
        or (request.query_params.get("api_key") or "").strip()
    )
    if not tok or tok != st.get("mcp_token"):
        raise HTTPException(
            status_code=401,
            detail="Sai hoặc thiếu Bearer MCP Token.",
            headers={"WWW-Authenticate": 'Bearer realm="muse-agent-studio"'},
        )
    return tok


async def _handle_mcp_post(request: Request, url_token: str = "") -> Response:
    _verify_mcp_auth(request, url_token)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}}, status_code=400)

    sess_id = (request.headers.get("mcp-session-id") or "").strip()
    is_init = isinstance(body, dict) and body.get("method") == "initialize"
    if is_init or not sess_id:
        sess_id = sess_id or f"ms_{uuid.uuid4().hex[:16]}"
    _MCP_SESSIONS[sess_id] = time.time()

    resp = await asyncio.to_thread(handle_mcp_rpc, body)
    resp_headers = {
        "Mcp-Session-Id": sess_id,
        "MCP-Protocol-Version": "2025-03-26",
        "Cache-Control": "no-store",
    }
    if resp is None:
        return Response(status_code=202, headers=resp_headers)

    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept and "application/json" not in accept:
        payload_str = json.dumps(resp, ensure_ascii=False)
        return Response(
            content=f"event: message\ndata: {payload_str}\n\n",
            media_type="text/event-stream",
            headers=resp_headers,
        )
    return JSONResponse(resp, headers=resp_headers)


async def _handle_mcp_get_stream(request: Request, url_token: str = "") -> StreamingResponse:
    _verify_mcp_auth(request, url_token)
    sess_id = (request.headers.get("mcp-session-id") or "").strip() or f"ms_{uuid.uuid4().hex[:16]}"
    _MCP_SESSIONS[sess_id] = time.time()

    async def _gen():
        yield f": connected session={sess_id}\n\n"
        while True:
            if await request.is_disconnected():
                break
            await asyncio.sleep(20)
            yield ": keepalive\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Mcp-Session-Id": sess_id,
            "MCP-Protocol-Version": "2025-03-26",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/mcp")
async def mcp_endpoint(request: Request):
    return await _handle_mcp_post(request)


@app.get("/mcp")
async def mcp_stream_get(request: Request):
    return await _handle_mcp_get_stream(request)


@app.delete("/mcp")
async def mcp_session_delete(request: Request):
    _verify_mcp_auth(request)
    sid = (request.headers.get("mcp-session-id") or "").strip()
    _MCP_SESSIONS.pop(sid, None)
    return Response(status_code=204)


# Legacy MCP SSE transport (2024-11-05) for clients connecting via SSE URL
@app.get("/mcp/sse")
async def mcp_legacy_sse(request: Request):
    tok = _verify_mcp_auth(request)
    sid = f"sse_{uuid.uuid4().hex[:14]}"
    q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
    _MCP_SSE_QUEUES[sid] = q
    endpoint_uri = f"/mcp/messages?session_id={sid}&token={tok}"

    async def _sse_gen():
        try:
            yield f"event: endpoint\ndata: {endpoint_uri}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"event: message\ndata: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            _MCP_SSE_QUEUES.pop(sid, None)

    return StreamingResponse(
        _sse_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/mcp/messages")
async def mcp_legacy_messages(request: Request, session_id: str = Query(...)):
    _verify_mcp_auth(request)
    q = _MCP_SSE_QUEUES.get(session_id)
    if not q:
        raise HTTPException(status_code=404, detail="Phiên SSE không tồn tại hoặc đã đóng.")
    body = await request.json()
    resp = await asyncio.to_thread(handle_mcp_rpc, body)
    if resp is not None:
        await q.put(json.dumps(resp, ensure_ascii=False))
    return Response(status_code=202)


# Token-in-URL Streamable HTTP routes (zero-header 1-line setup for Meta Muse Custom Connectors)
@app.post("/mcp/{url_token}")
async def mcp_endpoint_token_path(url_token: str, request: Request):
    return await _handle_mcp_post(request, url_token=url_token)


@app.get("/mcp/{url_token}")
async def mcp_stream_get_token_path(url_token: str, request: Request):
    return await _handle_mcp_get_stream(request, url_token=url_token)


@app.delete("/mcp/{url_token}")
async def mcp_session_delete_token_path(url_token: str, request: Request):
    _verify_mcp_auth(request, url_token=url_token)
    sid = (request.headers.get("mcp-session-id") or "").strip()
    _MCP_SESSIONS.pop(sid, None)
    return Response(status_code=204)


# Signed public media download route (for Muse Brain / remote QC & FB uploader over HTTPS tunnel)
def _resolve_public_media_file(safe_name: str) -> pathlib.Path | None:
    """Resolve a media filename safely across OUTPUT_DIR, MEDIA_DIR, and PROJECTS_DIR including nested subfolders (e.g. final_videos/nv0/, media/anchors/, media/scenes/)."""
    matches: list[pathlib.Path] = []
    for base_dir in (OUTPUT_DIR, MEDIA_DIR, PROJECTS_DIR):
        if not base_dir.is_dir():
            continue
        base_res = base_dir.resolve()
        # Fast direct hit first
        direct = (base_dir / safe_name).resolve()
        if str(direct).startswith(str(base_res)) and direct.is_file():
            matches.append(direct)
            continue
        # Recursive subfolder lookup (nv0/, nv8/, anchors/, scenes/, etc.)
        try:
            for cand in base_dir.rglob(safe_name):
                c_res = cand.resolve()
                if str(c_res).startswith(str(base_res)) and c_res.is_file():
                    matches.append(c_res)
        except Exception:
            continue
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


@app.get("/api/v1/public-media/{media_token}/{filename}")
def public_signed_media_download(media_token: str, filename: str):
    import mimetypes
    st = load_settings()
    safe_name = pathlib.Path(filename).name
    if not verify_media_token(safe_name, media_token, st["mcp_token"]):
        raise HTTPException(status_code=403, detail="Link tải media đã hết hạn hoặc chữ ký không hợp lệ.")
    target = _resolve_public_media_file(safe_name)
    if not target:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tệp media: {safe_name}")
    mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    return FileResponse(
        str(target),
        media_type=mime,
        filename=safe_name,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "private, max-age=300",
        },
    )


# ---------------- 2-Way Template CRUD & Media Inspect REST APIs ----------------
@app.post("/api/v1/templates/video", dependencies=[Depends(require_api_auth)])
def create_or_update_video_template_api(payload: dict[str, Any] = Body(...)):
    try:
        res = REGISTRY.create_or_update_video_template(payload)
        push_log(f"Đã lưu Video Template '{res['template_id']}' ({res['folder']}).", "info", "templates")
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/v1/templates/video/{template_id}", dependencies=[Depends(require_api_auth)])
def delete_video_template_api(template_id: str, force: bool = False):
    try:
        res = REGISTRY.delete_video_template(template_id, force=force)
        push_log(f"Đã xóa Video Template '{template_id}'.", "warn", "templates")
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------- Muse Public HTTPS Tunnel Control ----------------
@app.get("/api/v1/mcp/tunnel/status", dependencies=[Depends(require_api_auth)])
def mcp_tunnel_status_api():
    return MUSE_TUNNEL.status()


@app.post("/api/v1/mcp/tunnel/start", dependencies=[Depends(require_api_auth)])
async def mcp_tunnel_start_api(payload: dict[str, Any] = Body(default={})):
    try:
        res = await asyncio.to_thread(
            MUSE_TUNNEL.start,
            payload.get("cloudflare_tunnel_token"),
            payload.get("public_mcp_base_url"),
        )
        return {"ok": True, **res}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/v1/mcp/tunnel/stop", dependencies=[Depends(require_api_auth)])
def mcp_tunnel_stop_api():
    return {"ok": True, **MUSE_TUNNEL.stop()}


@app.post("/api/v1/mcp/tunnel/verify", dependencies=[Depends(require_api_auth)])
async def mcp_tunnel_verify_api():
    return await asyncio.to_thread(MUSE_TUNNEL.verify_public_mcp)


# ---------------- Facebook Pages & Multi-Page Publish History ----------------
@app.get("/api/v1/fb-pages", dependencies=[Depends(require_api_auth)])
def fb_pages_list_api(status: str | None = None):
    return {"pages": STORE.list_fb_pages(status=status)}


@app.post("/api/v1/fb-pages", dependencies=[Depends(require_api_auth)])
def fb_pages_save_api(payload: dict[str, Any] = Body(...)):
    try:
        return {"ok": True, "page": STORE.upsert_fb_page(payload)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/v1/fb-pages/{page_id}", dependencies=[Depends(require_api_auth)])
def fb_pages_delete_api(page_id: str):
    if not STORE.delete_fb_page(page_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy Page Facebook.")
    return {"ok": True, "deleted": page_id}


@app.get("/api/v1/publish-logs", dependencies=[Depends(require_api_auth)])
def publish_logs_list_api(page_id: str | None = None, limit: int = 50):
    return {"logs": STORE.list_publish_logs(page_id=page_id, limit=limit)}


@app.post("/api/v1/publish-logs", dependencies=[Depends(require_api_auth)])
def publish_logs_record_api(payload: dict[str, Any] = Body(...)):
    return {"ok": True, "log": STORE.record_publish_log(payload)}


# ---------------- 100% Browser-Based Reels Auto-Upload (Local WS + Scheduler) ----------------
@app.websocket("/ws/fb-extension")
async def ws_fb_extension(ws: WebSocket, profile: str = Query("VIA_01"), token: str = Query("")):
    st = load_settings()
    # Allow localhost connections seamlessly; if non-loopback, require api_key or mcp_token
    client_host = (ws.client.host if ws.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost") and token not in (st.get("api_key"), st.get("mcp_token")):
        await ws.close(code=1008)
        return
    await ws.accept()
    REELS_HUB._loop = asyncio.get_running_loop()
    pname = str(profile or "VIA_01").strip() or "VIA_01"
    REELS_HUB.register_client(pname, ws)
    try:
        await ws.send_text(json.dumps({
            "type": "welcome",
            "profile_name": pname,
            "server": f"http://{HOST}:{PORT}",
            "scheduler_enabled": bool(st.get("reels_scheduler_enabled", False)),
        }, ensure_ascii=False))
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
                if isinstance(msg, dict):
                    if msg.get("type") == "ping":
                        await ws.send_text(json.dumps({"type": "pong", "ts": int(time.time())}))
                    REELS_HUB.handle_message(pname, msg)
            except Exception as exc:
                push_log(f"WS Extension JSON error ({pname}): {exc}", "warn", "reels")
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        REELS_HUB.unregister_client(pname, ws)


@app.get("/api/v1/reels/status", dependencies=[Depends(require_api_auth)])
def reels_status_api():
    return {
        **REELS_HUB.status(),
        "extension_dir": str(REELS_EXT_DIR),
        "extension_ready": (REELS_EXT_DIR / "manifest.json").is_file(),
    }


@app.post("/api/v1/reels/scheduler", dependencies=[Depends(require_api_auth)])
def reels_scheduler_api(payload: dict[str, Any] = Body(default={})):
    enabled = payload.get("enabled") if "enabled" in payload else None
    return REELS_HUB.set_scheduler(enabled=enabled, **payload)


@app.get("/api/v1/reels/pages", dependencies=[Depends(require_api_auth)])
def reels_pages_list_api(selected: str = "all", status: str = "all", profile_name: str = "", q: str = ""):
    sel_flag: bool | None = None
    if selected in ("1", "true", "selected"):
        sel_flag = True
    elif selected in ("0", "false", "unselected"):
        sel_flag = False
    st_want = str(status or "all").strip().lower()
    all_pages = STORE.list_fb_pages()
    def _is_blk(p: dict[str, Any]) -> bool:
        return str(p.get("status") or "active").strip().lower() == "blocked"
    pages = list(all_pages)
    if st_want == "blocked":
        pages = [p for p in pages if _is_blk(p)]
    elif st_want == "active":
        pages = [p for p in pages if not _is_blk(p) and p["selected"]]
    elif st_want == "paused":
        pages = [p for p in pages if not _is_blk(p) and not p["selected"]]
    elif st_want == "not_blocked":
        pages = [p for p in pages if not _is_blk(p)]
    if sel_flag is not None:
        pages = [p for p in pages if p["selected"] == sel_flag and (not sel_flag or not _is_blk(p))]
    if profile_name:
        pages = [p for p in pages if str(p.get("profile_name") or "").lower() == profile_name.strip().lower()]
    if q:
        ql = q.strip().lower()
        pages = [p for p in pages if ql in (p.get("page_name", "").lower() + " " + p.get("fb_page_id", "") + " " + p.get("mbs_asset_id", "") + " " + p.get("bm_name", "").lower() + " " + p.get("niche", "").lower())]
    selected_count = sum(1 for p in all_pages if p["selected"] and not _is_blk(p))
    blocked_count = sum(1 for p in all_pages if _is_blk(p))
    paused_count = sum(1 for p in all_pages if not p["selected"] and not _is_blk(p))
    return {
        "pages": pages,
        "total_all": len(all_pages),
        "total_selected": selected_count,
        "total_paused": paused_count,
        "total_blocked": blocked_count,
    }


@app.post("/api/v1/reels/pages/bulk", dependencies=[Depends(require_api_auth)])
def reels_pages_bulk_api(payload: dict[str, Any] = Body(...)):
    items: list[dict[str, Any]] = []
    if isinstance(payload.get("pages"), list):
        items = payload["pages"]
    else:
        raw_text = str(payload.get("text") or "").strip()
        def_prof = str(payload.get("profile_name") or "VIA_01").strip()
        for ln in raw_text.splitlines():
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            parts = [x.strip() for x in s.split("|")]
            if len(parts) == 1 and s.startswith("http"):
                fb_id, asset_id, bm_id = STORE._extract_all_fb_ids(s, s)
                items.append({
                    "page_name": f"Page {fb_id or asset_id or len(items)+1}",
                    "fb_page_id": fb_id,
                    "mbs_asset_id": asset_id,
                    "bm_id": bm_id,
                    "meta_business_url": s if "business.facebook.com" in s else "",
                    "page_url": s if "www.facebook.com" in s else "",
                    "profile_name": def_prof,
                    "selected": True,
                })
            else:
                # Format: PageName | fb_page_id_or_url | bm_id | profile_name | niche | daily_quota
                pname = parts[0]
                p1 = parts[1] if len(parts) > 1 else ""
                p2 = parts[2] if len(parts) > 2 else ""
                p3 = parts[3] if len(parts) > 3 else def_prof
                p4 = parts[4] if len(parts) > 4 else ""
                p5 = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 5
                row: dict[str, Any] = {"page_name": pname, "profile_name": p3 or def_prof, "niche": p4, "daily_quota": p5, "selected": True}
                if p1.startswith("http"):
                    if "business.facebook.com" in p1:
                        row["meta_business_url"] = p1
                    else:
                        row["page_url"] = p1
                elif p1:
                    row["fb_page_id"] = p1
                if p2:
                    row["bm_id"] = p2
                items.append(row)
    res = STORE.bulk_upsert_fb_pages(items, selected_default=bool(payload.get("selected", True)), profile_name=str(payload.get("profile_name") or ""))
    return res


@app.post("/api/v1/reels/pages/scan", dependencies=[Depends(require_api_auth)])
async def reels_pages_scan_api(payload: dict[str, Any] = Body(default={})):
    try:
        prof = str(payload.get("profile_name") or "").strip()
        commit = bool(payload.get("commit", False))
        return await asyncio.to_thread(REELS_HUB.request_scan_pages, prof, 140.0, commit)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/reels/pages/scan-status", dependencies=[Depends(require_api_auth)])
def reels_pages_scan_status_api():
    return {"ok": True, **REELS_HUB.get_scan_state()}


@app.get("/api/v1/reels/pages/scan-preview", dependencies=[Depends(require_api_auth)])
def reels_pages_scan_preview_api():
    return {"ok": True, "preview": REELS_HUB.get_last_scan_preview()}


@app.post("/api/v1/reels/pages/scan-commit", dependencies=[Depends(require_api_auth)])
def reels_pages_scan_commit_api(payload: dict[str, Any] = Body(...)):
    pages = payload.get("pages")
    if not isinstance(pages, list):
        raise HTTPException(status_code=400, detail="Thiếu danh sách pages để xác nhận nhập.")
    prof = str(payload.get("profile_name") or "").strip()
    select_new = bool(payload.get("select_new", False))
    return REELS_HUB.commit_scan_preview(pages, profile_name=prof, select_new=select_new)


@app.post("/api/v1/reels/pages/{page_id}/verify", dependencies=[Depends(require_api_auth)])
async def reels_page_verify_api(page_id: str, payload: dict[str, Any] = Body(default={})):
    try:
        prof = str(payload.get("profile_name") or "").strip()
        return await asyncio.to_thread(REELS_HUB.request_selector_health, page_id, prof, 75.0)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/reels/pages/clear-unselected", dependencies=[Depends(require_api_auth)])
def reels_pages_clear_unselected_api():
    n = STORE.delete_unselected_fb_pages()
    return {"ok": True, "deleted": n}


@app.patch("/api/v1/reels/pages/{page_id}", dependencies=[Depends(require_api_auth)])
def reels_page_patch_api(page_id: str, payload: dict[str, Any] = Body(...)):
    ex = STORE.get_fb_page(page_id)
    if not ex:
        raise HTTPException(status_code=404, detail="Không tìm thấy Page Facebook.")
    patch = dict(payload)
    cancel_pending = bool(patch.pop("cancel_pending", False))
    if str(patch.get("status") or "").strip().lower() == "blocked":
        patch["selected"] = False
    merged = {**ex, **patch, "id": ex["id"]}
    saved = STORE.upsert_fb_page(merged)
    cancelled_n = 0
    if cancel_pending and str(saved.get("status") or "").lower() == "blocked":
        with STORE._lock:
            cur = STORE._conn.execute(
                "UPDATE publish_queue SET status='cancelled', stage_msg='Đã hủy do chặn Page vĩnh viễn' WHERE page_id=? AND status='pending'",
                (saved["id"],),
            )
            STORE._conn.commit()
            cancelled_n = cur.rowcount
    return {"ok": True, "page": saved, "cancelled_pending": cancelled_n}


@app.get("/api/v1/reels/videos", dependencies=[Depends(require_api_auth)])
def reels_videos_list_api(filter_status: str = "all", q: str = "", limit: int = 120):
    status_map = STORE.get_queue_video_status_map()
    ov = scan_final_videos_overview(search=q, character="", template="", date_range="all", sort="newest", limit=500, offset=0)
    raw_vids = ov.get("videos") or []
    counts = {"all": 0, "unscheduled": 0, "scheduled": 0, "published": 0, "failed": 0}
    out = []
    for v in raw_vids:
        fn = str(v.get("filename") or pathlib.Path(str(v.get("path") or "")).name)
        qst = status_map.get(fn, "unscheduled")
        counts["all"] += 1
        counts[qst] = counts.get(qst, 0) + 1
        if filter_status != "all":
            if filter_status == "done_or_failed" and qst not in ("published", "failed"):
                continue
            elif filter_status != "done_or_failed" and qst != filter_status:
                continue
        out.append({**v, "filename": fn, "queue_status": qst})
        if len(out) >= limit:
            break
    return {"videos": out, "counts": counts}


@app.post("/api/v1/reels/queue/preview", dependencies=[Depends(require_api_auth)])
def reels_queue_preview_api(payload: dict[str, Any] = Body(...)):
    try:
        return STORE.preview_or_enqueue_reels_batch(
            videos=payload.get("videos") or [],
            page_ids=payload.get("page_ids") or [],
            mode=str(payload.get("mode") or "distribute"),
            start_after_ts=payload.get("start_after_ts"),
            dedupe_scope=str(payload.get("dedupe_scope") or load_settings().get("reels_dedupe_scope") or "page"),
            commit=False,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/reels/queue/batch", dependencies=[Depends(require_api_auth)])
def reels_queue_batch_api(payload: dict[str, Any] = Body(...)):
    try:
        st = load_settings()
        jitter = int(payload.get("jitter_sec") if "jitter_sec" in payload else (st.get("reels_jitter_max_sec") or 60))
        res = STORE.preview_or_enqueue_reels_batch(
            videos=payload.get("videos") or [],
            page_ids=payload.get("page_ids") or [],
            mode=str(payload.get("mode") or "distribute"),
            start_after_ts=payload.get("start_after_ts"),
            dedupe_scope=str(payload.get("dedupe_scope") or st.get("reels_dedupe_scope") or "page"),
            jitter_sec=jitter,
            commit=True,
        )
        push_log(f"Đã xếp lịch {res['count']} Reels vào hàng đợi cục bộ (bỏ qua {res['skipped_count']} trùng).", "info", "reels")
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/reels/queue", dependencies=[Depends(require_api_auth)])
def reels_queue_list_api(status: str = "all", page_id: str = "", profile_name: str = "", q: str = "", limit: int = 500):
    return {
        "items": STORE.list_publish_queue(status=status, page_id=page_id or None, profile_name=profile_name or None, q=q, limit=limit),
        "summary": STORE.get_publish_queue_summary(),
    }


@app.patch("/api/v1/reels/queue/{qid}", dependencies=[Depends(require_api_auth)])
def reels_queue_patch_api(qid: str, payload: dict[str, Any] = Body(...)):
    upd = STORE.update_queue_item(qid, payload)
    if not upd:
        raise HTTPException(status_code=404, detail="Không tìm thấy mục hàng đợi.")
    return {"ok": True, "item": upd}


@app.post("/api/v1/reels/queue/{qid}/dispatch-now", dependencies=[Depends(require_api_auth)])
async def reels_queue_dispatch_now_api(qid: str, payload: dict[str, Any] = Body(default={})):
    try:
        dry_run = bool(payload.get("dry_run", False))
        prof = str(payload.get("profile_name") or "").strip()
        return await asyncio.to_thread(REELS_HUB.dispatch_now, qid, dry_run, prof)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/reels/queue/{qid}/retry", dependencies=[Depends(require_api_auth)])
def reels_queue_retry_api(qid: str):
    item = STORE.get_queue_item(qid)
    if not item:
        raise HTTPException(status_code=404, detail="Không tìm thấy mục hàng đợi.")
    upd = STORE.update_queue_item(qid, {
        "status": "pending",
        "attempts": 0,
        "error": "",
        "scheduled_at": int(time.time()) + 5,
        "stage_msg": "Đã xếp hàng thử lại",
    })
    return {"ok": True, "item": upd}


@app.delete("/api/v1/reels/queue/{qid}", dependencies=[Depends(require_api_auth)])
def reels_queue_delete_api(qid: str):
    if not STORE.delete_queue_item(qid):
        raise HTTPException(status_code=404, detail="Không tìm thấy mục hàng đợi.")
    return {"ok": True, "deleted": qid}


@app.post("/api/v1/reels/extension/open-folder", dependencies=[Depends(require_api_auth)])
def reels_ext_open_folder_api():
    import subprocess
    REELS_EXT_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            subprocess.Popen(["explorer", str(REELS_EXT_DIR)])
        except Exception:
            pass
    return {"ok": True, "path": str(REELS_EXT_DIR)}


# ---------------- RFC v3 Suite: Multi-Format Upload, Link Engine, Analytics, Spy, Inbox & Groups ----------------
@app.get("/r/{slug}")
def public_tracking_redirect(slug: str, request: Request):
    ref = request.headers.get("referer") or ""
    ua = request.headers.get("user-agent") or ""
    target = LINK_ENGINE.record_click_and_resolve(slug, referrer=ref, user_agent=ua)
    if not target:
        raise HTTPException(status_code=404, detail="Link không tồn tại.")
    return RedirectResponse(url=target, status_code=302)


@app.post("/api/v1/reels/upload-media", dependencies=[Depends(require_api_auth)])
async def reels_upload_media_api(files: list[UploadFile] = File(...)):
    dest_dir = MEDIA_DIR / "feed_uploads"
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict[str, str]] = []
    for uf in files[:15]:
        ext = pathlib.Path(uf.filename or "file.bin").suffix.lower() or ".bin"
        if ext not in (".mp4", ".mov", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
            raise HTTPException(status_code=400, detail=f"Định dạng file không hỗ trợ: {ext}")
        fname = f"{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
        out_p = dest_dir / fname
        content = await uf.read()
        out_p.write_bytes(content)
        saved.append({"filename": uf.filename or fname, "path": str(out_p.resolve()), "size": str(len(content))})
    return {"ok": True, "files": saved}


@app.post("/api/v1/reels/queue/feed-post", dependencies=[Depends(require_api_auth)])
def reels_queue_feed_post_api(payload: dict[str, Any] = Body(...)):
    try:
        ctype = str(payload.get("content_type") or "feed_text").strip().lower()
        page_ids = payload.get("page_ids") or ([payload["page_id"]] if payload.get("page_id") else [])
        mpaths = [str(x).strip() for x in (payload.get("media_paths") or []) if str(x).strip()]
        caption = str(payload.get("caption") or "").strip()
        if ctype == "feed_text" and mpaths:
            ctype = "feed_album" if len(mpaths) > 1 else "feed_photo"
        res = STORE.preview_or_enqueue_reels_batch(
            videos=[{
                "content_type": ctype,
                "media_paths": mpaths,
                "video_path": mpaths[0] if mpaths else "",
                "caption": caption,
                "comment_text": str(payload.get("comment_text") or ""),
                "mark_ai_generated": bool(payload.get("mark_ai_generated", False)),
                "tracking_link_id": str(payload.get("tracking_link_id") or ""),
                "hook_id": str(payload.get("hook_id") or ""),
                "group_id": str(payload.get("group_id") or ""),
            }],
            page_ids=page_ids,
            mode="all_pages",
            dedupe_scope="none" if not mpaths else str(payload.get("dedupe_scope") or "page"),
            commit=True,
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/reels/selector-health", dependencies=[Depends(require_api_auth)])
async def reels_selector_health_api(payload: dict[str, Any] = Body(default={})):
    try:
        return await asyncio.to_thread(
            REELS_HUB.request_selector_health,
            str(payload.get("page_id") or ""),
            str(payload.get("profile_name") or ""),
            70.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/reels/scan-coverage", dependencies=[Depends(require_api_auth)])
def reels_scan_coverage_api():
    return REELS_HUB.get_scan_coverage_report()


@app.get("/api/v1/reels/last-dry-run", dependencies=[Depends(require_api_auth)])
def reels_last_dry_run_api():
    fp = DATA_DIR / "last_dry_run_dom.json"
    if not fp.is_file():
        return {"ok": False, "exists": False}
    try:
        return {"ok": True, "exists": True, "data": json.loads(fp.read_text(encoding="utf-8"))}
    except Exception as exc:
        return {"ok": False, "exists": True, "error": str(exc)}


# Links
@app.get("/api/v1/links", dependencies=[Depends(require_api_auth)])
def links_list_api(page_id: str = "", health_status: str = "all", q: str = "", limit: int = 200):
    return {"links": LINK_ENGINE.list_links(page_id=page_id, health_status=health_status, q=q, limit=limit), "summary": LINK_ENGINE.get_links_summary()}


@app.post("/api/v1/links", dependencies=[Depends(require_api_auth)])
def links_create_api(payload: dict[str, Any] = Body(...)):
    try:
        lnk = LINK_ENGINE.create_link(
            target_url=str(payload.get("target_url") or ""),
            title=str(payload.get("title") or ""),
            page_id=str(payload.get("page_id") or ""),
            post_queue_id=str(payload.get("post_queue_id") or ""),
            hook_id=str(payload.get("hook_id") or ""),
            platform=str(payload.get("platform") or ""),
            slug=str(payload.get("slug") or ""),
            sub_id=str(payload.get("sub_id") or ""),
            custom_domain=str(payload.get("custom_domain") or ""),
            content_type=str(payload.get("content_type") or "reel"),
            notes=str(payload.get("notes") or ""),
        )
        return {"ok": True, "link": lnk}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/v1/links/{link_id}", dependencies=[Depends(require_api_auth)])
def links_delete_api(link_id: str):
    if not LINK_ENGINE.delete_link(link_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy link.")
    return {"ok": True, "deleted": link_id}


@app.post("/api/v1/links/shopee-convert", dependencies=[Depends(require_api_auth)])
async def links_shopee_convert_api(payload: dict[str, Any] = Body(...)):
    raw_urls = payload.get("urls")
    if isinstance(raw_urls, str):
        url_list = [ln.strip() for ln in raw_urls.splitlines() if ln.strip()]
    elif isinstance(raw_urls, list):
        url_list = [str(x).strip() for x in raw_urls if str(x).strip()]
    else:
        single = str(payload.get("url") or "").strip()
        url_list = [single] if single else []
    if not url_list:
        raise HTTPException(status_code=400, detail="Cần dán ít nhất 1 link Shopee (hoặc s.shopee.vn / shp.ee).")
    mode = str(payload.get("mode") or "auto").strip()
    sub_id = str(payload.get("sub_id") or "").strip()
    page_id = str(payload.get("page_id") or "").strip()
    wrap_short = bool(payload.get("wrap_short", False))
    return await asyncio.to_thread(LINK_ENGINE.convert_shopee_links_batch, url_list, mode, sub_id, page_id, wrap_short)


@app.post("/api/v1/reels/clone-analyze", dependencies=[Depends(require_api_auth)])
async def reels_clone_analyze_api(payload: dict[str, Any] = Body(...)):
    from core.video_clone import analyze_reference_video
    url = str(payload.get("url") or "").strip()
    max_kf = int(payload.get("max_keyframes") or 5)
    try:
        return await asyncio.to_thread(analyze_reference_video, url, max_kf)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/v1/reels/clone-list", dependencies=[Depends(require_api_auth)])
def reels_clone_list_api(limit: int = 20):
    from core.video_clone import list_cloned_references
    return {"ok": True, "items": list_cloned_references(limit=limit)}


@app.post("/api/v1/links/check-health", dependencies=[Depends(require_api_auth)])
async def links_check_health_api(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(LINK_ENGINE.check_link_health, str(payload.get("link_id") or ""), int(payload.get("limit") or 30))


@app.post("/api/v1/links/import-csv", dependencies=[Depends(require_api_auth)])
def links_import_csv_api(payload: dict[str, Any] = Body(...)):
    try:
        return LINK_ENGINE.import_conversions_csv(str(payload.get("csv_text") or ""))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/links/worker-template", dependencies=[Depends(require_api_auth)])
def links_worker_template_api():
    return {"ok": True, "worker_js": LINK_ENGINE.get_cloudflare_worker_template()}


# Analytics, Spy & Anti-LOC
@app.get("/api/v1/analytics/report", dependencies=[Depends(require_api_auth)])
def analytics_report_api(page_id: str = "", days: int = 30):
    return ANALYTICS_SPY.get_page_report(page_id=page_id, days=days)


@app.post("/api/v1/analytics/sync", dependencies=[Depends(require_api_auth)])
async def analytics_sync_api(payload: dict[str, Any] = Body(...)):
    pid = str(payload.get("page_id") or "").strip()
    source = str(payload.get("source") or "auto").strip().lower()
    limit = int(payload.get("limit") or 25)
    if not pid:
        raise HTTPException(status_code=400, detail="Cần chọn page_id.")
    try:
        if source == "graph":
            return await asyncio.to_thread(ANALYTICS_SPY.sync_page_metrics_graph_readonly, pid, limit)
        if source == "extension":
            return await asyncio.to_thread(REELS_HUB.request_sync_metrics, pid, limit)
        # auto: try graph if token exists, else extension
        page = STORE.get_fb_page(pid)
        if page and (page.get("has_graph_token") or load_settings().get("fb_graph_read_token")):
            try:
                return await asyncio.to_thread(ANALYTICS_SPY.sync_page_metrics_graph_readonly, pid, limit)
            except Exception:
                pass
        return await asyncio.to_thread(REELS_HUB.request_sync_metrics, pid, limit)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/analytics/ingest", dependencies=[Depends(require_api_auth)])
def analytics_ingest_api(payload: dict[str, Any] = Body(...)):
    try:
        return ANALYTICS_SPY.upsert_post_metrics(
            str(payload.get("page_id") or ""),
            payload.get("rows") or [],
            source=str(payload.get("source") or "extension"),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/analytics/queue-plan", dependencies=[Depends(require_api_auth)])
def analytics_queue_plan_api(days: int = 3, max_per_page: int = 5):
    return ANALYTICS_SPY.suggest_queue_plan(days=days, max_per_page=max_per_page)


@app.post("/api/v1/analytics/telegram-report", dependencies=[Depends(require_api_auth)])
async def analytics_tg_report_api(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(
        INBOX_GROUPS.send_telegram_daily_report,
        int(payload.get("days") or 7),
        bool(payload.get("send", False)),
    )


@app.post("/api/v1/spy/ad-library", dependencies=[Depends(require_api_auth)])
async def spy_ad_library_api(payload: dict[str, Any] = Body(...)):
    try:
        return await asyncio.to_thread(
            ANALYTICS_SPY.search_meta_ad_library,
            str(payload.get("query") or ""),
            str(payload.get("country") or "VN"),
            int(payload.get("min_active_days") or 14),
            int(payload.get("limit") or 20),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/spy/check-originality", dependencies=[Depends(require_api_auth)])
async def spy_check_originality_api(payload: dict[str, Any] = Body(...)):
    return await asyncio.to_thread(
        ANALYTICS_SPY.check_originality,
        str(payload.get("draft_text") or ""),
        str(payload.get("reference_text") or ""),
        str(payload.get("draft_video_path") or ""),
        str(payload.get("ref_video_path") or ""),
    )


@app.get("/api/v1/hooks", dependencies=[Depends(require_api_auth)])
def hooks_list_api(niche: str = "", limit: int = 100):
    return {"hooks": ANALYTICS_SPY.list_hooks(niche=niche, limit=limit)}


@app.post("/api/v1/hooks", dependencies=[Depends(require_api_auth)])
def hooks_save_api(payload: dict[str, Any] = Body(...)):
    try:
        return {"ok": True, "hook": ANALYTICS_SPY.save_hook(payload)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/v1/hooks/{hook_id}", dependencies=[Depends(require_api_auth)])
def hooks_delete_api(hook_id: str):
    return {"ok": ANALYTICS_SPY.delete_hook(hook_id)}


# Unified Inbox & Owned Groups
@app.get("/api/v1/inbox", dependencies=[Depends(require_api_auth)])
def inbox_list_api(page_id: str = "", intent: str = "all", status: str = "all", channel: str = "all", limit: int = 100):
    return INBOX_GROUPS.list_inbox(page_id=page_id, intent=intent, status=status, channel=channel, limit=limit)


@app.post("/api/v1/inbox/sync", dependencies=[Depends(require_api_auth)])
async def inbox_sync_api(payload: dict[str, Any] = Body(...)):
    try:
        return await asyncio.to_thread(REELS_HUB.request_sync_inbox, str(payload.get("page_id") or ""), int(payload.get("limit") or 25))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/inbox/ingest", dependencies=[Depends(require_api_auth)])
def inbox_ingest_api(payload: dict[str, Any] = Body(...)):
    try:
        return INBOX_GROUPS.upsert_inbox_threads(str(payload.get("page_id") or ""), payload.get("items") or [])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.patch("/api/v1/inbox/{tid}", dependencies=[Depends(require_api_auth)])
def inbox_patch_api(tid: str, payload: dict[str, Any] = Body(...)):
    upd = INBOX_GROUPS.update_inbox_thread(
        tid,
        draft_reply=payload.get("draft_reply") if "draft_reply" in payload else None,
        tracking_link_id=payload.get("tracking_link_id") if "tracking_link_id" in payload else None,
        status=payload.get("status") if "status" in payload else None,
    )
    if not upd:
        raise HTTPException(status_code=404, detail="Không tìm thấy hội thoại inbox.")
    return {"ok": True, "thread": upd}


@app.post("/api/v1/inbox/{tid}/approve-send", dependencies=[Depends(require_api_auth)])
async def inbox_approve_send_api(tid: str, payload: dict[str, Any] = Body(default={})):
    try:
        if "draft_reply" in payload or "tracking_link_id" in payload:
            INBOX_GROUPS.update_inbox_thread(tid, draft_reply=payload.get("draft_reply"), tracking_link_id=payload.get("tracking_link_id"))
        return await asyncio.to_thread(REELS_HUB.dispatch_inbox_reply, tid, str(payload.get("profile_name") or ""))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/groups", dependencies=[Depends(require_api_auth)])
def groups_list_api():
    return {"groups": INBOX_GROUPS.list_fb_groups()}


@app.post("/api/v1/groups", dependencies=[Depends(require_api_auth)])
def groups_save_api(payload: dict[str, Any] = Body(...)):
    try:
        return {"ok": True, "group": INBOX_GROUPS.save_fb_group(payload)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/groups/{gid}/checklist", dependencies=[Depends(require_api_auth)])
def groups_checklist_api(gid: str, payload: dict[str, Any] = Body(...)):
    upd = INBOX_GROUPS.toggle_group_checklist(gid, str(payload.get("key") or ""), bool(payload.get("done", False)))
    if not upd:
        raise HTTPException(status_code=404, detail="Không tìm thấy Group.")
    return {"ok": True, "group": upd}


@app.post("/api/v1/groups/{gid}/share-winner", dependencies=[Depends(require_api_auth)])
def groups_share_winner_api(gid: str, payload: dict[str, Any] = Body(...)):
    grp = INBOX_GROUPS.get_fb_group(gid)
    if not grp:
        raise HTTPException(status_code=404, detail="Không tìm thấy Group.")
    if grp.get("role") not in ("admin", "mod"):
        raise HTTPException(status_code=403, detail="Chỉ cho phép xếp lịch đăng/chia sẻ vào Group mà bạn là admin hoặc mod (không spam Group ngoài).")
    pid = grp.get("linked_page_id") or str(payload.get("page_id") or "")
    if not pid:
        pages = STORE.list_fb_pages()
        pid = pages[0]["id"] if pages else ""
    if not pid:
        raise HTTPException(status_code=400, detail="Cần gắn linked_page_id trước.")
    caption = str(payload.get("caption") or "").strip()
    if not caption:
        raise HTTPException(status_code=400, detail="Cần nhập nội dung thảo luận kèm link bài thắng.")
    res = STORE.preview_or_enqueue_reels_batch(
        videos=[{
            "content_type": "group_post",
            "caption": caption,
            "media_paths": payload.get("media_paths") or [],
            "group_id": grp["id"],
            "tracking_link_id": str(payload.get("tracking_link_id") or ""),
        }],
        page_ids=[pid],
        mode="all_pages",
        dedupe_scope="none",
        commit=True,
    )
    return res


@app.delete("/api/v1/groups/{gid}", dependencies=[Depends(require_api_auth)])
def groups_delete_api(gid: str):
    return {"ok": INBOX_GROUPS.delete_fb_group(gid)}


# ---------------- FB Residential Proxies, Clean VIA Profiles & FB Public Page Spy ----------------
@app.get("/api/v1/fb-proxies", dependencies=[Depends(require_api_auth)])
def fb_proxies_list_api():
    return {"proxies": FB_VIA.list_fb_proxies()}


@app.post("/api/v1/fb-proxies/import", dependencies=[Depends(require_api_auth)])
def fb_proxies_import_api(payload: dict[str, Any] = Body(...)):
    return FB_VIA.import_fb_proxies_bulk(
        str(payload.get("bulk_text") or ""),
        proxy_type=str(payload.get("proxy_type") or "residential"),
        label=str(payload.get("label") or ""),
    )


@app.post("/api/v1/fb-proxies/check", dependencies=[Depends(require_api_auth)])
async def fb_proxies_check_api(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(FB_VIA.check_fb_proxies, str(payload.get("proxy_id") or ""))


@app.post("/api/v1/fb-proxies/auto-assign", dependencies=[Depends(require_api_auth)])
def fb_proxies_auto_assign_api():
    return FB_VIA.auto_assign_fb_proxies_1_to_1()


@app.delete("/api/v1/fb-proxies/{proxy_id:path}", dependencies=[Depends(require_api_auth)])
def fb_proxies_delete_api(proxy_id: str):
    return {"ok": FB_VIA.delete_fb_proxy(proxy_id)}


@app.get("/api/v1/fb-vias", dependencies=[Depends(require_api_auth)])
def fb_vias_list_api():
    return {"vias": FB_VIA.FB_VIA_MANAGER.list_profiles()}


@app.post("/api/v1/fb-vias", dependencies=[Depends(require_api_auth)])
def fb_vias_save_api(payload: dict[str, Any] = Body(...)):
    try:
        return {"ok": True, "via": FB_VIA.FB_VIA_MANAGER.save_profile(payload)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/fb-vias/{via_id}/open", dependencies=[Depends(require_api_auth)])
async def fb_vias_open_api(via_id: str, payload: dict[str, Any] = Body(default={})):
    try:
        return await asyncio.to_thread(FB_VIA.FB_VIA_MANAGER.open_profile, via_id, str(payload.get("start_url") or "https://www.facebook.com"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/fb-vias/{via_id}/close", dependencies=[Depends(require_api_auth)])
async def fb_vias_close_api(via_id: str):
    return await asyncio.to_thread(FB_VIA.FB_VIA_MANAGER.close_profile, via_id)


@app.delete("/api/v1/fb-vias/{via_id}", dependencies=[Depends(require_api_auth)])
def fb_vias_delete_api(via_id: str, delete_files: bool = False):
    return {"ok": FB_VIA.FB_VIA_MANAGER.delete_profile(via_id, delete_files=delete_files)}


@app.get("/api/v1/spy/fb-posts", dependencies=[Depends(require_api_auth)])
def spy_fb_posts_list_api(q: str = "", min_outlier: float = 0.0, sort: str = "outlier", limit: int = 100):
    return {"posts": FB_SPY.list_spy_posts(q=q, min_outlier=min_outlier, sort=sort, limit=limit)}


@app.post("/api/v1/spy/fb-page", dependencies=[Depends(require_api_auth)])
async def spy_fb_page_api(payload: dict[str, Any] = Body(...)):
    try:
        return await asyncio.to_thread(
            REELS_HUB.request_spy_fb_page,
            str(payload.get("url") or ""),
            str(payload.get("mode") or "reels"),
            int(payload.get("limit") or 20),
            str(payload.get("profile_name") or ""),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/v1/spy/fb-posts/ingest", dependencies=[Depends(require_api_auth)])
def spy_fb_posts_ingest_api(payload: dict[str, Any] = Body(...)):
    return FB_SPY.save_spy_posts(
        str(payload.get("source_page_url") or ""),
        str(payload.get("source_page_name") or ""),
        payload.get("rows") or [],
        spy_profile=str(payload.get("spy_profile") or ""),
    )


@app.delete("/api/v1/spy/fb-posts/{pid}", dependencies=[Depends(require_api_auth)])
def spy_fb_posts_delete_api(pid: str):
    return {"ok": FB_SPY.delete_spy_post(pid)}


# ---------------- Agent Bridge (2-Way Antigravity <-> Meta Muse AI <-> User) ----------------
@app.get("/api/v1/agent-bridge/messages", dependencies=[Depends(require_api_auth)])
async def agent_bridge_messages_api(
    thread_id: str = "default",
    recipient: str = "",
    wait_seconds: float = 0.0,
    limit: int = 100,
    mark_read: bool = False,
):
    rec = str(recipient or "").strip().lower()
    if rec:
        tid_filter = "" if thread_id in ("", "all") else thread_id
        items = await asyncio.to_thread(
            AGENT_BRIDGE.poll_inbox, rec, wait_seconds, tid_filter, limit, mark_read
        )
        return {"messages": items, "unread_count": len(items), "summary": AGENT_BRIDGE.summary()}
    items = await asyncio.to_thread(AGENT_BRIDGE.get_history, thread_id, limit)
    return {"messages": items, "summary": AGENT_BRIDGE.summary()}


@app.post("/api/v1/agent-bridge/send", dependencies=[Depends(require_api_auth)])
async def agent_bridge_send_api(payload: dict[str, Any] = Body(...)):
    try:
        msg = await asyncio.to_thread(
            AGENT_BRIDGE.send,
            sender=str(payload.get("sender") or "anti"),
            recipient=str(payload.get("recipient") or ""),
            body=str(payload.get("body") or ""),
            subject=str(payload.get("subject") or ""),
            kind=str(payload.get("kind") or ("reply" if payload.get("reply_to") else "question")),
            reply_to=str(payload.get("reply_to") or ""),
            thread_id=str(payload.get("thread_id") or "default"),
            data=payload.get("data"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    wait_rep = float(payload.get("wait_reply_seconds") or 0.0)
    reply = None
    if wait_rep > 0:
        reply = await asyncio.to_thread(AGENT_BRIDGE.wait_for_reply, msg["id"], wait_rep)
    return {"ok": True, "message": msg, "reply": reply, "summary": AGENT_BRIDGE.summary()}


@app.post("/api/v1/agent-bridge/messages/{msg_id}/status", dependencies=[Depends(require_api_auth)])
def agent_bridge_status_api(msg_id: str, payload: dict[str, Any] = Body(...)):
    try:
        upd = AGENT_BRIDGE.mark_status(msg_id, str(payload.get("status") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not upd:
        raise HTTPException(status_code=404, detail="Không tìm thấy tin nhắn bridge.")
    return {"ok": True, "message": upd, "summary": AGENT_BRIDGE.summary()}


@app.delete("/api/v1/agent-bridge/threads/{thread_id}", dependencies=[Depends(require_api_auth)])
def agent_bridge_clear_api(thread_id: str):
    n = AGENT_BRIDGE.clear_thread(thread_id)
    return {"ok": True, "deleted": n, "summary": AGENT_BRIDGE.summary()}


@app.get("/api/v1/mcp/audit", dependencies=[Depends(require_api_auth)])
def mcp_audit_api(limit: int = 50):
    return {"audit": read_mcp_audit(limit)}


@app.get("/api/v1/mcp/configs", dependencies=[Depends(require_api_auth)])
def mcp_configs_api():
    st = load_settings()
    base = f"http://{HOST}:{PORT}"
    tok = st["mcp_token"]
    api_key = st["api_key"]
    tunnel_prompts = MUSE_TUNNEL.build_muse_connector_prompts()
    json_cfg = {
        "mcpServers": {
            "muse-agent-studio": {
                "url": f"{base}/mcp",
                "headers": {"Authorization": f"Bearer {tok}"},
            }
        }
    }
    codex_toml = (
        f'[mcp_servers.muse_agent_studio]\n'
        f'url = "{base}/mcp"\n'
        f'bearer_token_env_var = "MUSE_MCP_TOKEN"\n'
        f'# Hoặc header trực tiếp: Authorization: Bearer {tok}\n'
    )
    curl_sample = (
        f'curl -X POST "{base}/api/v1/jobs" \\\n'
        f'  -H "Authorization: Bearer {api_key}" \\\n'
        f'  -H "Content-Type: application/json" \\\n'
        f'  -d \'{{"template_id":"001_nha_xuong","product_id":"1731538566295553898","character_id":"nv4"}}\''
    )
    return {
        "mcp_url": f"{base}/mcp",
        "api_base": f"{base}/api/v1",
        "antigravity_claude_cursor_json": json.dumps(json_cfg, indent=2, ensure_ascii=False),
        "codex_toml": codex_toml,
        "curl_sample": curl_sample,
        **tunnel_prompts,
    }


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
