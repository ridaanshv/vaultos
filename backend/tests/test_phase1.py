from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from core.config import IST, MemoryConfig, ServerConfig, StorageConfig, TailscaleConfig, VaultOSConfig
from core.database import EXPECTED_CORE_TABLES
from core.memory_router import parse_markdown_frontmatter
from main import create_app


@pytest.fixture()
def test_app(tmp_path: Path):
    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server=ServerConfig(host="127.0.0.1", port=8480, dev_mode=True),
        storage=StorageConfig(
            data_dir=str(tmp_path / "vault_data"),
            database_filename="vaultos.db",
            obsidian_subpath="storage/ObsidianVault",
        ),
        tailscale=TailscaleConfig(),
        memory=MemoryConfig(hindsight_url="http://127.0.0.1:19999", hindsight_bank_id="vaultos-test"),
    )
    return create_app(cfg)


@pytest.fixture()
def client(test_app):
    with TestClient(test_app) as tc:
        yield tc


def test_sqlite_wal_and_all_section7_tables_initialized(client: TestClient):
    res = client.get("/api/spine/status")
    assert res.status_code == 200
    data = res.json()
    assert data["sqlite"]["journal_mode"] == "WAL"
    assert data["sqlite"]["table_count"] == len(EXPECTED_CORE_TABLES)
    for table in EXPECTED_CORE_TABLES:
        assert table in data["sqlite"]["table_counts"]
    assert data["funnel"]["status"] == "OFF"
    assert data["sqlite"]["fts5_indexed_docs"] >= 1


def test_funnel_jail_blocks_private_routes_and_allows_public_airlock(client: TestClient):
    funnel_headers = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "198.51.100.10"}

    for blocked in ["/", "/api/spine/whoami", "/api/spine/status", "/api/omnibar/search?q=boot", "/api/memory/obsidian/recent"]:
        resp = client.get(blocked, headers=funnel_headers)
        assert resp.status_code == 403, f"Expected 403 for {blocked} over Funnel, got {resp.status_code}"
        assert resp.json()["role"] == "PUBLIC_FUNNEL"

    airlock = client.get("/public/s/nonexistentToken123", headers=funnel_headers)
    assert airlock.status_code == 404
    assert "Share link unavailable" in airlock.text
    assert airlock.headers.get("x-content-type-options") == "nosniff"
    assert airlock.headers.get("referrer-policy") == "no-referrer"
    assert airlock.headers.get("cache-control") == "no-store"
    assert "default-src 'none'" in (airlock.headers.get("content-security-policy") or "")


def test_role_guard_admin_vs_member_sec03(client: TestClient):
    who_admin = client.get("/api/spine/whoami")
    assert who_admin.status_code == 200
    assert who_admin.json()["role"] == "ADMIN"

    member_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    who_member = client.get("/api/spine/whoami", headers=member_headers)
    assert who_member.status_code == 200
    assert who_member.json()["role"] == "MEMBER"

    # SEC-03: MEMBER cannot access private Obsidian Vault, Hindsight Queue, or write notes
    assert client.get("/api/memory/obsidian/recent", headers=member_headers).status_code == 403
    assert client.get("/api/memory/hindsight/queue", headers=member_headers).status_code == 403
    assert client.post(
        "/api/memory/obsidian/notes",
        json={"folder": "06_Projects_DevBridge", "title": "Denied", "body": "Nope"},
        headers=member_headers,
    ).status_code == 403
    assert client.post("/api/memory/obsidian/reindex", headers=member_headers).status_code == 403
    assert client.post("/api/memory/hindsight/sync", headers=member_headers).status_code == 403
    assert client.post("/api/spine/events/test", json={"severity": "INFO", "message": "test"}, headers=member_headers).status_code == 403
    assert client.post("/api/omnibar/command", json={"command": "/note Test | Body"}, headers=member_headers).status_code == 403

    # SEC-03: MEMBER /api/spine/status redacts host filesystem paths
    member_status = client.get("/api/spine/status", headers=member_headers)
    assert member_status.status_code == 200
    assert member_status.json()["sqlite"]["database_path"] == "[REDACTED_ADMIN_ONLY]"
    assert member_status.json()["obsidian"]["vault_path"] == "[REDACTED_ADMIN_ONLY]"

    # SEC-03: MEMBER Omnibar search filters out private obsidian_note entries
    member_search = client.get("/api/omnibar/search", params={"q": "Spine", "mode": "fast"}, headers=member_headers)
    assert member_search.status_code == 200
    assert all(hit["source_module"] != "obsidian_note" for hit in member_search.json()["results"])


def test_sec01_reverse_proxy_loopback_cannot_escalate_to_admin(client: TestClient):
    # Proxied Tailscale peer via X-Forwarded-For must NOT inherit local loopback ADMIN
    proxied_tailnet = client.get(
        "/api/spine/whoami",
        headers={"X-Forwarded-For": "100.64.0.99", "X-VaultOS-Dev-Role": "ADMIN"},
    )
    assert proxied_tailnet.status_code == 200
    assert proxied_tailnet.json()["role"] == "MEMBER"

    # Proxied non-Tailnet external IP without Funnel header must be jailed (403 on /api/*)
    proxied_external = client.get(
        "/api/spine/whoami",
        headers={"X-Forwarded-For": "203.0.113.5"},
    )
    assert proxied_external.status_code == 403
    assert proxied_external.json()["role"] == "PUBLIC_FUNNEL"


def test_sec02_dns_rebinding_and_cross_site_csrf_blocked(client: TestClient):
    rebind = client.get("/api/spine/status", headers={"Host": "rebind.attacker.example:8480"})
    assert rebind.status_code == 403
    assert "DNS rebinding" in rebind.json()["detail"]

    cross_site = client.post(
        "/api/memory/obsidian/notes",
        json={"folder": "01_Clips", "title": "CSRF", "body": "Blocked"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site.status_code == 403

    bad_origin = client.post(
        "/api/memory/obsidian/notes",
        json={"folder": "01_Clips", "title": "Origin", "body": "Blocked"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403


def test_sec04_symlink_escape_skipped_in_vault_scans(test_app, client: TestClient, tmp_path: Path):
    memory_router = test_app.state.memory_router
    vault_root = test_app.state.config.obsidian_vault_path
    outside_md = tmp_path / "outside_secret.md"
    outside_md.write_text("---\ntitle: Outside Secret\n---\n\nTOP_SECRET_EXTERNAL", encoding="utf-8")

    # Test deterministic symlink guard even on Windows without Developer Mode elevation
    dummy_inside = vault_root / "01_Clips" / "linked_secret.md"
    dummy_inside.write_text("# Link", encoding="utf-8")
    orig_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        if self.name == "linked_secret.md":
            return True
        return orig_is_symlink(self)

    with patch.object(Path, "is_symlink", fake_is_symlink):
        notes = memory_router.list_recent_notes()
        assert all("linked_secret.md" not in n["relative_path"] for n in notes)
        read_resp = client.get("/api/memory/obsidian/note", params={"path": "01_Clips/linked_secret.md"})
        assert read_resp.status_code == 403


def test_sec05_funnel_rate_limit_and_expired_share_enforcement(test_app, client: TestClient):
    # Insert an already-expired share that still has is_active = 1
    expired_ts = (datetime.now(IST) - timedelta(minutes=10)).isoformat(timespec="seconds")
    now_ts = datetime.now(IST).isoformat(timespec="seconds")

    async def _seed_expired():
        async with test_app.state.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO vaultgate_shares (
                    share_id, share_token, share_mode, display_title, is_active, created_at, expires_at
                ) VALUES ('shr_exp1', 'expiredTokenXYZ', 'FILE_DOWNLOAD', 'Secret Expired Title', 1, ?, ?)
                """,
                (now_ts, expired_ts),
            )
            await conn.commit()

    asyncio.run(_seed_expired())

    headers = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "198.51.100.77"}
    exp_resp = client.get("/public/s/expiredTokenXYZ", headers=headers)
    assert exp_resp.status_code == 404
    assert "Secret Expired Title" not in exp_resp.text

    # Remaining 9 requests (total 10) succeed with 404; 11th request hits 429 rate limit
    for _ in range(9):
        r = client.get("/public/s/rateTestToken", headers=headers)
        assert r.status_code == 404

    limited = client.get("/public/s/rateTestToken", headers=headers)
    assert limited.status_code == 429
    assert limited.headers.get("retry-after") == "60"


def test_sec06_oversized_yaml_frontmatter_ignored():
    huge_yaml = "key: " + ("a" * 20000)
    raw = f"---\n{huge_yaml}\n---\n\nSafe body content"
    meta, body = parse_markdown_frontmatter(raw)
    assert meta == {}
    assert body == "Safe body content"


def test_memory_router_writes_yaml_indexes_fts5_queues_hindsight_and_blocks_secrets(client: TestClient):
    create_res = client.post(
        "/api/memory/obsidian/notes",
        json={
            "folder": "06_Projects_DevBridge",
            "title": "Laser Diode Power Calculation",
            "body": "Tested 650nm laser diode module at 5V with 120 ohm resistor.",
            "tags": ["electronics", "lab"],
        },
    )
    assert create_res.status_code == 201
    note = create_res.json()["note"]
    assert note["relative_path"].startswith("06_Projects_DevBridge/")
    assert note["hindsight_queued"] is True

    read_res = client.get("/api/memory/obsidian/note", params={"path": note["relative_path"]})
    assert read_res.status_code == 200
    detail = read_res.json()
    assert detail["frontmatter"]["title"] == "Laser Diode Power Calculation"
    assert detail["frontmatter"]["id"].startswith("vlt_")
    assert "650nm laser diode" in detail["body"]

    search_res = client.get("/api/omnibar/search", params={"q": "laser-diode 650nm", "mode": "fast"})
    assert search_res.status_code == 200
    hits = search_res.json()["results"]
    assert any(h["item_id"] == note["relative_path"] for h in hits)

    hs_res = client.get("/api/omnibar/search", params={"q": "?laser diode", "mode": "hindsight"})
    assert hs_res.status_code == 200
    hs_data = hs_res.json()
    assert hs_data["fallback"] == "sqlite_fts5"
    assert hs_data["hindsight_reachable"] is False
    assert any(h["item_id"] == note["relative_path"] for h in hs_data["results"])

    traversal = client.get("/api/memory/obsidian/note", params={"path": "../../vaultos.db"})
    assert traversal.status_code == 403

    for forbidden_module in ["deaddrop", "deaddrop_secret", "pinghub", "pinghub_otp"]:
        bad = client.post(
            "/api/memory/obsidian/notes",
            json={
                "folder": "01_Clips",
                "title": "Should Fail",
                "body": "SUPER_SECRET_TOKEN",
                "source_module": forbidden_module,
            },
        )
        assert bad.status_code == 403


def test_event_bus_and_omnibar_slash_commands(client: TestClient):
    evt_res = client.post(
        "/api/spine/events/test",
        json={"severity": "WARN", "event_type": "THERMAL_CHECK", "message": "CPU fan curve test"},
    )
    assert evt_res.status_code == 200
    assert evt_res.json()["daily_digest_updated"] is True

    events = client.get("/api/spine/events").json()["events"]
    assert any(e["event_type"] == "THERMAL_CHECK" for e in events)

    status_cmd = client.post("/api/omnibar/command", json={"command": "/status"})
    assert status_cmd.status_code == 200
    assert status_cmd.json()["status"] == "ok"
    assert "WAL" in status_cmd.json()["message"]

    note_cmd = client.post(
        "/api/omnibar/command",
        json={"command": "/note 01_Clips Quick Architecture Memo | Verified via pytest"},
    )
    assert note_cmd.status_code == 200
    assert note_cmd.json()["status"] == "ok"
    assert note_cmd.json()["data"]["folder"] == "01_Clips"

    focus_on = client.post("/api/omnibar/command", json={"command": "/focus 60"})
    assert focus_on.status_code == 200
    assert focus_on.json()["status"] == "ok"
    assert focus_on.json()["data"]["focus_mode"]["active"] is True

    focus_off = client.post("/api/omnibar/command", json={"command": "/focus off"})
    assert focus_off.status_code == 200
    assert focus_off.json()["data"]["focus_mode"]["active"] is False
