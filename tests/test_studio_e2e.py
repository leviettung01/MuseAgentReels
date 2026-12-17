import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

# Keep test run clean and fast (no background keepalive thread, no auto legacy import)
os.environ["MUSE_DISABLE_BG"] = "1"
os.environ["MUSE_SKIP_LEGACY_IMPORT"] = "1"

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import find_ffmpeg, load_settings  # noqa: E402
from core.orchestrator import ORCHESTRATOR  # noqa: E402
from core.post_processor import probe_video  # noqa: E402
from core.product_crawler import extract_product_id  # noqa: E402
from core.proxy_forwarder import parse_proxy_line  # noqa: E402
from core.store import STORE, parse_cookie_input  # noqa: E402
import server  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(server.app) as c:
        yield c


@pytest.fixture(scope="module")
def auth_headers():
    st = load_settings()
    return {"Authorization": f"Bearer {st['api_key']}"}


@pytest.fixture(scope="module")
def mcp_headers():
    st = load_settings()
    return {"Authorization": f"Bearer {st['mcp_token']}"}


def test_repo_characters_seeded_and_images_exist(client, auth_headers):
    r = client.get("/api/v1/characters", headers=auth_headers)
    assert r.status_code == 200
    chars = r.json()["characters"]
    ids = {c["id"] for c in chars}
    for k in [f"nv{i}" for i in range(1, 10)]:
        assert k in ids, f"Thiếu nhân vật mẫu {k}"
    for c in chars:
        if c["id"].startswith("nv"):
            assert c["ref_images"], f"{c['id']} không có ref_images"
            img_p = pathlib.Path(c["ref_images"][0])
            assert img_p.is_file(), f"Thiếu tệp ảnh {img_p}"
            fr = client.get(f"/api/v1/file?path={img_p}")
            assert fr.status_code == 200
            assert len(fr.content) > 1000


def test_repo_templates_catalog_complete(client, auth_headers):
    s = client.get("/api/v1/templates/summary", headers=auth_headers).json()
    assert s["video_templates"] >= 8
    assert s["role_skills"] >= 9
    assert s["character_sheets"] >= 7
    assert s["subtitles"] >= 16
    assert s["thumbnails"] >= 24
    assert s["fashion_ootd"] >= 250
    assert s["saved_workflows"] >= 12

    det = client.get("/api/v1/templates/video/001_nha_xuong", headers=auth_headers)
    assert det.status_code == 200
    d = det.json()
    assert d["code"] == "001"
    assert "docs_content" in d and len(d["docs_content"]) >= 1


def test_security_auth_and_sanitization(client, auth_headers):
    # Missing/wrong auth rejected
    assert client.get("/api/v1/accounts").status_code == 401
    assert client.get("/api/v1/accounts", headers={"Authorization": "Bearer wrong_key"}).status_code == 401
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401

    # Path traversal blocked
    assert client.get(r"/api/v1/file?path=C:\Windows\System32\drivers\etc\hosts").status_code == 403

    # Account secret sanitization
    r_add = client.post(
        "/api/v1/accounts",
        headers=auth_headers,
        json={
            "label": "__pytest_temp_acc__",
            "cookie_header": "hatch_sess=secret_sess_val; hatch_vml=secret_vml; hatch_gw=g1; hatch_native_auth_device=d1",
            "totp_secret": "JBSWY3DPEHPK3PXP",
        },
    )
    assert r_add.status_code == 200
    aid = r_add.json()["account"]["id"]
    try:
        lst = client.get("/api/v1/accounts", headers=auth_headers).json()["accounts"]
        found = next(a for a in lst if a["id"] == aid)
        assert "cookies" not in found
        assert "totp_secret" not in found
        assert "secret_sess_val" not in str(found)
        assert found["essential_ok"] is True
    finally:
        client.delete(f"/api/v1/accounts/{aid}", headers=auth_headers)


def test_parsers_and_script_generator(client, auth_headers):
    assert extract_product_id("1731538566295553898") == "1731538566295553898"
    assert extract_product_id("https://shop.tiktok.com/vn/pdp/1731538566295553898?foo=1") == "1731538566295553898"
    assert extract_product_id("https://www.tiktok.com/view/product/1731538566295553898") == "1731538566295553898"
    assert extract_product_id("?product_id=1731538566295553898") == "1731538566295553898"

    p1 = parse_proxy_line("1.2.3.4:8080:myuser:mypw")
    assert p1 and p1["host"] == "1.2.3.4" and p1["port"] == 8080 and p1["username"] == "myuser"
    p2 = parse_proxy_line("socks5://u2:p2@5.6.7.8:1080")
    assert p2 and p2["protocol"] == "socks5" and p2["host"] == "5.6.7.8" and p2["port"] == 1080

    ck, exp = parse_cookie_input([{"name": "hatch_sess", "value": "abc", "expirationDate": 1999999999}])
    assert ck["hatch_sess"] == "abc" and exp["hatch_sess"] == 1999999999

    r = client.post(
        "/api/v1/scripts/generate",
        headers=auth_headers,
        json={"template_id": "001_nha_xuong", "character_id": "nv4", "custom_topic": "Bộ nồi inox 304 xuất khẩu"},
    )
    assert r.status_code == 200
    plan = r.json()["plan"]
    assert len(plan["scenes"]) == 3
    assert plan["scenes"][0]["video_prompt"].startswith("[PRODUCTION_CONTEXT]")


def test_mcp_jsonrpc_server(client, mcp_headers):
    r_init = client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r_init.status_code == 200
    assert r_init.json()["result"]["protocolVersion"] == "2025-03-26"

    r_list = client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tools = r_list.json()["result"]["tools"]
    assert len(tools) == 37
    tool_names = {t["name"] for t in tools}
    assert {
        "muse_get_health",
        "muse_product_crawl",
        "muse_job_create",
        "muse_job_batch_create",
        "muse_job_remux",
        "kalodata_ask",
        "kalodata_submit",
        "kalodata_get_result",
        "kalodata_token_status",
        "chocode_creator",
        "chocode_video",
        "chocode_shop_product",
        "chocode_search",
        "chocode_call_api",
        "chocode_list_endpoints",
        "chocode_key_status",
        "tiktok_enrich_product",
        "tiktok_scan_creator_and_crawl",
        "tiktok_push_web_vault",
        "telegram_tasks_list",
        "telegram_dispatch_command",
    }.issubset(tool_names)

    r_call = client.post(
        "/mcp",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "muse_characters_list", "arguments": {}}},
    )
    assert r_call.status_code == 200
    assert r_call.json()["result"]["isError"] is False
    assert "nv1" in r_call.json()["result"]["content"][0]["text"]

    r_res = client.post(
        "/mcp",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "muse://templates"}},
    )
    assert r_res.status_code == 200
    assert "001_nha_xuong" in r_res.json()["result"]["contents"][0]["text"]


def test_e2e_orchestrator_real_ffmpeg_1080p_and_fast_remux_and_idempotency(client, auth_headers):
    """
    Real end-to-end test through JobOrchestrator + real FFmpeg 1080x1920 upscale + concat
    + Corner Product Slide + Postfully Comment Card + ASS Karaoke Subtitle + Health Disclaimer
    + Fast Remux (2s) + Idempotency-Key.
    """
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="muse_e2e_"))
    ff = find_ffmpeg()
    orig_backend = ORCHESTRATOR._media
    created_job_id = ""
    try:
        # 1. Create 3 synthetic product images (600x600) & 1 anchor image
        prod_imgs = []
        colors = [(220, 68, 55), (26, 115, 232), (15, 157, 88)]
        for i, col in enumerate(colors, 1):
            im = Image.new("RGB", (600, 600), col)
            d = ImageDraw.Draw(im)
            d.rectangle([30, 30, 570, 570], outline=(255, 255, 255), width=10)
            p = tmp / f"prod_{i}.jpg"
            im.save(p, format="JPEG", quality=92)
            prod_imgs.append(str(p))

        anchor_p = tmp / "anchor.jpg"
        Image.new("RGB", (720, 1280), (24, 34, 52)).save(anchor_p, format="JPEG")

        # 2. Create 3 synthetic 4s 720x1280 MP4 clips with real audio tones
        scene_clips = []
        clip_colors = ["0x1a2639", "0x243b55", "0x1d3557"]
        freqs = [440, 523, 659]
        for idx, (cc, freq) in enumerate(zip(clip_colors, freqs), 1):
            clip_p = tmp / f"scene_{idx}.mp4"
            r = subprocess.run(
                [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=c={cc}:s=720x1280:r=30:d=4",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:duration=4",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k", "-shortest", str(clip_p),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert r.returncode == 0, f"Tạo clip mẫu thất bại: {r.stderr}"
            scene_clips.append(str(clip_p))

        class _MockMuseBackend:
            def __init__(self):
                self.vid_idx = 0

            def generate(self, expect, prompt, ref_images=None, aspect_ratio="9:16", duration=10, timeout=300, exclude_accounts=None, stop_event=None):
                if expect == "image":
                    return {"path": str(anchor_p), "size": anchor_p.stat().st_size, "account_id": "mock_acc_1"}
                idx = self.vid_idx % len(scene_clips)
                self.vid_idx += 1
                return {"path": scene_clips[idx], "size": pathlib.Path(scene_clips[idx]).stat().st_size, "account_id": f"mock_acc_{idx+1}"}

        ORCHESTRATOR.set_media_backend(_MockMuseBackend())

        payload = {
            "job_name": "Pytest E2E TPCN 1080p",
            "template_id": "007_suc_khoe_tpcn",
            "character_id": "nv4",
            "num_scenes": 3,
            "scene_duration_sec": 4,
            "product_images": prod_imgs,
            "custom_topic": "Viên Uống Thảo Mộc An Giấc",
            "run_async": False,
        }
        idem_key = f"pytest-idem-{os.getpid()}-{id(payload)}"
        r1 = client.post("/api/v1/jobs", headers={**auth_headers, "Idempotency-Key": idem_key}, json=payload)
        assert r1.status_code == 200, r1.text
        job = r1.json()["job"]
        created_job_id = job["id"]
        assert job["status"] == "completed", f"Job lỗi: {job.get('error')}"
        assert len(job["scenes"]) == 3
        assert pathlib.Path(job["final_video_path"]).is_file()
        assert not pathlib.Path(job["final_video_path"]).with_suffix(".srt").exists(), "Không được xuất file .srt trong final_videos"

        pr = probe_video(job["final_video_path"])
        assert pr["width"] == 1080 and pr["height"] == 1920
        assert pr["has_audio"] is True
        assert 11.0 <= pr["duration"] <= 13.0

        # Idempotency hit returns same job ID
        r_hit = client.post("/api/v1/jobs", headers={**auth_headers, "Idempotency-Key": idem_key}, json=payload)
        assert r_hit.status_code == 200
        assert r_hit.json()["job"]["id"] == created_job_id

        # Idempotency conflict returns 409
        r_conf = client.post("/api/v1/jobs", headers={**auth_headers, "Idempotency-Key": idem_key}, json={**payload, "job_name": "Different"})
        assert r_conf.status_code == 409

        # Fast Remux (2s) swapping subtitle to SUB-006 & overlay to top_right_compact
        r_rmx = client.post(
            f"/api/v1/jobs/{created_job_id}/remux",
            headers=auth_headers,
            json={
                "post_production": {
                    "subtitle": {"enabled": True, "template_id": "SUB-006"},
                    "product_slide_overlay": {"enabled": True, "layout": "top_right_compact"},
                }
            },
        )
        assert r_rmx.status_code == 200, r_rmx.text
        rmx = r_rmx.json()
        assert rmx["ok"] is True
        assert rmx["width"] == 1080 and rmx["height"] == 1920

        # Extract a verification frame for visual inspection
        scratch_dir = tmp / "verify_frames"
        scratch_dir.mkdir(parents=True, exist_ok=True)
        for ts, fname in [("2.2", "verify_e2e_comment_sub.jpg"), ("6.5", "verify_e2e_slide_sub.jpg")]:
            subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error", "-ss", ts, "-i", rmx["video_path"], "-frames:v", "1", str(scratch_dir / fname)],
                check=True,
                timeout=15,
            )
    finally:
        ORCHESTRATOR.set_media_backend(orig_backend)
        if created_job_id:
            j = STORE.get_job(created_job_id)
            if j:
                for p_str in (j.get("final_video_path"), j.get("final_srt_path")):
                    if p_str:
                        pathlib.Path(p_str).unlink(missing_ok=True)
            STORE.delete_job(created_job_id)
        shutil.rmtree(tmp, ignore_errors=True)


def test_tiktok_api_integration_openapi_parsers_rest_and_mcp(client, auth_headers, mcp_headers, monkeypatch):
    """
    Verify full leviettung01/tiktok-api integration inside Muse Agent Studio:
    - Offline OpenAPI catalog (145 ChoCode endpoints) via REST & MCP (0 quota)
    - Extractors (product_ids, video_ids, aweme_id, shop anchors, no-watermark URL, ChoCode product normalizer)
    - Mocked KaloData + ChoCode REST & MCP end-to-end flows + Research history CRUD
    - Security: raw tokens/API keys never leaked by status endpoints or MCP responses
    """
    from core import tiktok_api as ttapi

    # 1. Offline 145 OpenAPI endpoints (REST + MCP + Resource)
    ep_res = client.get("/api/v1/tiktok-api/chocode/endpoints", headers=auth_headers)
    assert ep_res.status_code == 200
    ep_data = ep_res.json()
    assert ep_data["total_endpoints"] == 145
    assert ep_data["count"] >= 145

    ep_shop = client.get("/api/v1/tiktok-api/chocode/endpoints?tag=Shop&keyword=affiliate", headers=auth_headers)
    assert ep_shop.status_code == 200
    assert any("affiliate" in e["path"] for e in ep_shop.json()["endpoints"])

    ep_det = client.get("/api/v1/tiktok-api/chocode/endpoints?endpoint=get_product_detail", headers=auth_headers)
    assert ep_det.status_code == 200
    assert ep_det.json()["path"] == "/v1/tiktok/get_product_detail"
    assert ep_det.json()["request_body_schema"] is not None

    mcp_ep = client.post(
        "/mcp",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "chocode_list_endpoints", "arguments": {"tag": "Shop"}}},
    )
    assert mcp_ep.status_code == 200
    assert mcp_ep.json()["result"]["isError"] is False
    assert "/v1/tiktok/get_product_detail" in mcp_ep.json()["result"]["content"][0]["text"]

    mcp_res = client.post(
        "/mcp",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 11, "method": "resources/read", "params": {"uri": "muse://tiktok-api/endpoints"}},
    )
    assert mcp_res.status_code == 200
    assert "get_product_affiliate_info" in mcp_res.json()["result"]["contents"][0]["text"]

    # 2. Extractors & ChoCode product record normalizer
    ids = ttapi.extract_ids_from_text(
        "SP hot: https://shop.tiktok.com/vn/pdp/1732173344297682359 và video https://www.tiktok.com/@abc/video/7714567240179272981"
    )
    assert "1732173344297682359" in ids["product_ids"]
    assert "7714567240179272981" in ids["video_ids"]
    assert ttapi.extract_aweme_id("https://www.tiktok.com/@u/video/7714567240179272981?is_from_webapp=1") == "7714567240179272981"

    norm = ttapi.extract_product_record_from_chocode(
        "1732173344297682359",
        detail_resp={
            "data": {
                "title": "Creatine Monohydrate NutraBio 300g",
                "seller": {"name": "NutraBio Official VN"},
                "price": {"format_price": "390.000₫"},
                "sold_count": "1.2K",
                "gallery_images": ["https://p16-oec-va.ibyteimg.com/tos-maliva-i-o3syd03w52-us/test1.jpg"],
                "skus": [{"sku_specification": "Hũ 300g", "price": 390000}],
            }
        },
        aff_resp={"commission_rate": "12%"},
    )
    assert norm is not None
    assert norm["title"] == "Creatine Monohydrate NutraBio 300g"
    assert norm["shop_name"] == "NutraBio Official VN"
    assert norm["price"] == "390.000₫"
    assert norm["source"] == "chocode"
    assert len(norm["image_urls"]) == 1
    assert "12%" in norm["description"]

    # 3. Mocked KaloData + ChoCode REST & MCP calls + History cleanup
    monkeypatch.setattr(ttapi.KALO, "submit_query", lambda q, task_id=None, trial_mode=True: {"task_id": "kalo_test_123", "status": "submitted"})
    monkeypatch.setattr(
        ttapi.KALO,
        "get_result",
        lambda task_id=None: {
            "task_id": task_id or "kalo_test_123",
            "status": "completed",
            "text": "Top SP: `1732173344297682359`",
            "report": "",
            "report_url": "https://www.kalodata.com/report/test",
            "credits_consumed": 1,
            "markdown": "Top SP: `1732173344297682359`\n\nXem báo cáo đầy đủ: https://www.kalodata.com/report/test",
            "extracted_ids": {"product_ids": ["1732173344297682359"], "video_ids": []},
        },
    )
    monkeypatch.setattr(
        ttapi.CHOCODE,
        "get_product_affiliate_info",
        lambda product_id, seller_id=None, aweme_id=None: {"product_id": str(product_id), "commission_rate": "15%", "open_collaboration": True},
    )

    r_sub = client.post("/api/v1/tiktok-api/kalodata/submit", headers=auth_headers, json={"query": "Top SP sức khỏe VN 7 ngày"})
    assert r_sub.status_code == 200
    hist_id = r_sub.json()["history_id"]
    assert r_sub.json()["task_id"] == "kalo_test_123"

    try:
        r_res = client.get("/api/v1/tiktok-api/kalodata/result?task_id=kalo_test_123", headers=auth_headers)
        assert r_res.status_code == 200
        assert r_res.json()["status"] == "completed"
        assert "1732173344297682359" in r_res.json()["extracted_ids"]["product_ids"]

        r_cho = client.post(
            "/api/v1/tiktok-api/chocode/product",
            headers=auth_headers,
            json={"product_id": "1732173344297682359", "action": "affiliate_info"},
        )
        assert r_cho.status_code == 200
        assert r_cho.json()["data"]["commission_rate"] == "15%"

        mcp_cho = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "chocode_shop_product", "arguments": {"product_id": "1732173344297682359", "action": "affiliate_info"}},
            },
        )
        assert mcp_cho.status_code == 200
        assert mcp_cho.json()["result"]["isError"] is False
        assert "15%" in mcp_cho.json()["result"]["content"][0]["text"]

        # Status endpoint never leaks raw keys
        r_st = client.get("/api/v1/tiktok-api/status", headers=auth_headers)
        assert r_st.status_code == 200
        st_json = r_st.json()
        assert "kalodata_token" not in str(st_json)
        assert "chocode_api_key" not in str(st_json)
        assert st_json["chocode"]["endpoints_count"] == 145
    finally:
        # Clean up test research history entries
        for it in STORE.list_research_history(limit=20):
            if it.get("id") == hist_id or it.get("task_id") == "kalo_test_123" or it.get("query") == "1732173344297682359":
                STORE.delete_research_item(it["id"])
