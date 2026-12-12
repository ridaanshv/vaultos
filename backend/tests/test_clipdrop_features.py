from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from core.config import MemoryConfig, ServerConfig, StorageConfig, TailscaleConfig, VaultOSConfig
from main import create_app


@pytest.fixture()
def cd_client(tmp_path: Path):
    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server=ServerConfig(host="127.0.0.1", port=8480, dev_mode=True),
        storage=StorageConfig(
            data_dir=str(tmp_path / "vault_data"),
            database_filename="vaultos_cd_feat.db",
            obsidian_subpath="storage/ObsidianVault",
        ),
        tailscale=TailscaleConfig(admin_logins=[]),
        memory=MemoryConfig(hindsight_url="http://127.0.0.1:19999", hindsight_bank_id="test"),
        watchdog={"fast_interval_seconds": 60, "enable_network_probes": False, "enable_web_terminal": False},
        lan_radar={"scan_interval_seconds": 120, "broadcast_ip": "127.0.0.1"},
        netlens={"enable_udp_listener": False, "enable_upstream_network": False},
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)
        yield tc, app


def test_otp_url_autodetect_ttl_edit_search_clear_and_sse(cd_client):
    tc, app = cd_client

    # Reject dangerous URL schemes
    r_xss = tc.post("/api/clipdrop/drop", json={"clip_type": "URL", "text_content": "javascript:alert(1)"})
    assert r_xss.status_code == 400

    # Auto-detect OTP & assign 15m TTL; OTP stays hidden from MEMBER and excluded from FTS5
    r_otp = tc.post("/api/clipdrop/drop", json={"clip_type": "AUTO", "text_content": "Your login code is 482910."})
    assert r_otp.status_code == 201
    otp_clip = r_otp.json()["clip"]
    assert otp_clip["otp_code"] == "482910"
    assert otp_clip["expires_at"] is not None

    m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "member@tailnet"}
    mem_feed = tc.get("/api/clipdrop/feed", headers=m_headers).json()["clips"]
    assert all(c["clip_id"] != otp_clip["clip_id"] for c in mem_feed)
    assert len(tc.get("/api/omnibar/search", params={"q": "482910", "mode": "fast"}).json()["results"]) == 0

    # Auto-detect URL & search/latest/edit
    r_url = tc.post("/api/clipdrop/drop", json={"clip_type": "AUTO", "text_content": "https://example.org/docs?a=1"})
    assert r_url.status_code == 201
    url_clip = r_url.json()["clip"]
    assert url_clip["clip_type"] == "URL"
    assert url_clip["detected_url"] == "https://example.org/docs?a=1"

    r_latest = tc.get("/api/clipdrop/latest", params={"type": "url"})
    assert r_latest.status_code == 200
    assert r_latest.json()["clip"]["clip_id"] == url_clip["clip_id"]

    # Edit title + pin clears expiry
    r_patch = tc.patch(
        f"/api/clipdrop/{otp_clip['clip_id']}",
        json={"title": "Bank OTP", "pinned": True},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["clip"]["title"] == "Bank OTP"
    assert r_patch.json()["clip"]["is_pinned"] is True
    assert r_patch.json()["clip"]["expires_at"] is None

    # Search & pinned filter
    r_q = tc.get("/api/clipdrop/feed", params={"q": "example.org"})
    assert r_q.status_code == 200 and len(r_q.json()["clips"]) == 1
    r_pin = tc.get("/api/clipdrop/feed", params={"pinned": "true"})
    assert r_pin.status_code == 200 and len(r_pin.json()["clips"]) == 1

    # Clear unpinned keeps pinned clip, clear all removes everything
    r_clr = tc.delete("/api/clipdrop/clear", params={"all": "false"})
    assert r_clr.status_code == 200 and r_clr.json()["remaining_count"] == 1
    r_clr_all = tc.delete("/api/clipdrop/clear", params={"all": "true"})
    assert r_clr_all.status_code == 200 and r_clr_all.json()["remaining_count"] == 0

    # SSE subscriber queue receives events (and hides admin_only from MEMBER)
    admin_sub = app.state.clipdrop.subscribe_sse("ADMIN")
    mem_sub = app.state.clipdrop.subscribe_sse("MEMBER")
    try:
        tc.post("/api/clipdrop/drop", json={"clip_type": "TEXT", "text_content": "SSE public clip"})
        assert admin_sub[0].get_nowait()["event"] == "clip:created"
        assert mem_sub[0].get_nowait()["event"] == "clip:created"

        tc.post("/api/clipdrop/drop", json={"clip_type": "OTP", "text_content": "918273"})
        assert admin_sub[0].get_nowait()["event"] == "clip:created"
        assert mem_sub[0].empty()
    finally:
        app.state.clipdrop.unsubscribe_sse(admin_sub)
        app.state.clipdrop.unsubscribe_sse(mem_sub)


def test_clipdrop_pwa_share_target_and_expiry_sweeper(cd_client):
    tc, app = cd_client

    # PWA /share text target redirects cleanly
    r_share = tc.post(
        "/share",
        data={"title": "Shared Link", "url": "https://example.org/shared"},
        follow_redirects=False,
    )
    assert r_share.status_code == 303
    assert r_share.headers["location"] == "/clipdrop?shared=1"

    # Rejects spoofed PNG magic bytes
    r_bad_img = tc.post(
        "/api/clipdrop/drop-file",
        files={"file": ("fake.png", b"NOT_A_PNG_HEADER", "image/png")},
    )
    assert r_bad_img.status_code == 400

    # Sweeper prunes expired clips
    r_eph = tc.post(
        "/api/clipdrop/drop",
        json={"clip_type": "TEXT", "text_content": "ephemeral note", "ttl_seconds": 60},
    )
    assert r_eph.status_code == 201
    assert tc.portal is not None

    async def _force_expire_and_sweep():
        async with app.state.db.connect() as conn:
            await conn.execute("UPDATE clips SET expires_at = '2020-01-01T00:00:00Z' WHERE text_content = 'ephemeral note'")
            await conn.commit()
        return await app.state.clipdrop.prune_expired()

    pruned = tc.portal.call(_force_expire_and_sweep)
    assert len(pruned) == 1
