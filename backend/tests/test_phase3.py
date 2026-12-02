from __future__ import annotations

import asyncio
from pathlib import Path
import socket
import sqlite3

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from core.config import VaultOSConfig
from main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server={
            "host": "127.0.0.1",
            "port": 8080,
            "dev_mode": True,
            "funnel_path_prefix": "/public/s",
        },
        storage={
            "data_dir": "data",
            "database_filename": "vaultos_phase3_test.db",
            "obsidian_subpath": "storage/ObsidianVault",
        },
        memory={
            "hindsight_url": "http://127.0.0.1:19999",
            "hindsight_bank_id": "vaultos-phase3-test",
        },
        watchdog={
            "fast_interval_seconds": 60,
            "enable_network_probes": False,
            "enable_web_terminal": True,
        },
        lan_radar={
            "scan_interval_seconds": 120,
            "main_pc_mac": "AA:BB:CC:DD:EE:FF",
            "broadcast_ip": "127.0.0.1",
        },
        deaddrop={
            "session_ttl_seconds": 900,
            "argon2_time_cost": 1,
            "argon2_memory_cost": 8192,
            "argon2_parallelism": 1,
        },
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    with TestClient(app) as tc:
        yield tc


def test_mod05_watchdog_vitals_power_cut_governor_and_ws_terminal(client: TestClient):
    # 1. Vitals available for ADMIN and redacted for MEMBER
    v_admin = client.get("/api/watchdog/vitals")
    assert v_admin.status_code == 200
    assert "top_processes" in v_admin.json()

    v_member = client.get("/api/watchdog/vitals", headers={"X-VaultOS-Dev-Role": "MEMBER"})
    assert v_member.status_code == 200
    assert "top_processes" not in v_member.json()

    # 2. Enqueue a BATCH_HEAVY DocForge job and trigger BATTERY_UPS (15%) lockdown
    job = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "LINKROT_ARCHIVE",
            "priority": "BATCH_HEAVY",
            "input_payload": {"url": "https://example.com"},
            "run_immediately": False,
        },
    )
    assert job.status_code == 202
    job_id = job.json()["job"]["job_id"]

    # Force job to QUEUED in case worker hasn't claimed it or check power-cut transition
    pwr = client.post(
        "/api/watchdog/power-mode",
        json={"power_source": "BATTERY_UPS", "battery_percent": 15.0},
    )
    assert pwr.status_code == 200
    assert pwr.json()["power_saver_lockdown"] is True
    assert pwr.json()["wal_flushed"] is True
    assert client.app.state.docforge_worker.power_on_battery is True

    # Restore AC_MAINS
    restored = client.post("/api/watchdog/power-mode", json={"power_source": "AC_MAINS"})
    assert restored.status_code == 200
    assert restored.json()["power_saver_lockdown"] is False
    assert client.app.state.docforge_worker.power_on_battery is False
    assert job_id.startswith("dfj_")

    # 3. WebSocket Terminal: reject Funnel, Cross-Origin, and MEMBER; allow ADMIN
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/watchdog/terminal",
            headers={"Tailscale-Funnel-Request": "?1"},
        ):
            pass

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/watchdog/terminal",
            headers={"Origin": "https://evil.attacker.example"},
        ):
            pass

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/watchdog/terminal",
            headers={"X-VaultOS-Dev-Role": "MEMBER"},
        ):
            pass

    with client.websocket_connect("/api/watchdog/terminal") as ws:
        banner = ws.receive_json()
        assert banner["type"] == "banner"
        ws.send_json({"command": "echo VAULTOS_WS_OK"})
        out = ws.receive_json()
        assert out["exit_code"] == 0
        assert "VAULTOS_WS_OK" in out["output"]


def test_mod06_lan_radar_scan_unknown_mac_alert_trust_and_wol(client: TestClient):
    # 1. Inject ARP scan with an unknown MAC and verify WARN event
    res = asyncio.run(
        client.app.state.lan_radar.scan_once(
            injected_entries=[("DC:A6:32:11:22:33", "192.168.1.42")]
        )
    )
    assert res["online_count"] == 1
    assert res["new_unknown_count"] == 1

    events = client.get("/api/spine/events").json()["events"]
    assert any(e["event_type"] == "UNKNOWN_MAC_DETECTED" and e["severity"] == "WARN" for e in events)

    # 2. Trust device and assign label
    upd = client.patch(
        "/api/lan/devices/DC:A6:32:11:22:33",
        json={"custom_label": "Lab Pi", "trust_state": "TRUSTED_ADMIN", "supports_wol": True},
    )
    assert upd.status_code == 200
    assert upd.json()["device"]["custom_label"] == "Lab Pi"
    assert upd.json()["device"]["vendor_oui"] == "Raspberry Pi"

    # MEMBER sees masked MAC / redacted IP
    mem_lan = client.get("/api/lan/devices", headers={"X-VaultOS-Dev-Role": "MEMBER"})
    assert mem_lan.status_code == 200
    assert mem_lan.json()["devices"][0]["last_ip"] == "[REDACTED]"

    # 3. Real 102-byte UDP Wake-on-LAN Magic Packet captured on loopback UDP socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(2.0)
        port = listener.getsockname()[1]

        wol = client.post(
            "/api/lan/wake",
            json={"mac_address": "AA:BB:CC:DD:EE:FF", "broadcast_ip": "127.0.0.1", "port": port},
        )
        assert wol.status_code == 200
        assert wol.json()["packet_bytes"] == 102

        packet, _ = listener.recvfrom(256)
        assert len(packet) == 102
        assert packet[:6] == b"\xff" * 6
        assert packet[6:] == bytes.fromhex("AABBCCDDEEFF") * 16


def test_mod07_deaddrop_argon2id_aesgcm_isolation_and_dotenv(client: TestClient):
    member_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    assert client.get("/api/deaddrop/status", headers=member_headers).status_code == 403

    # Locked vault rejects secret creation with 423
    locked_put = client.post(
        "/api/deaddrop/secrets",
        json={"project_scope": "hometwin3d", "secret_key_name": "API_KEY", "value": "top-secret"},
    )
    assert locked_put.status_code == 423

    # Initialize & unlock with Argon2id Master Passphrase
    u1 = client.post("/api/deaddrop/unlock", json={"passphrase": "vaultos-master-passphrase-2026"})
    assert u1.status_code == 200
    assert u1.json()["unlocked"] is True

    sentinel_secret = "SUPER_SECRET_SENTINEL_VALUE_991122"
    saved = client.post(
        "/api/deaddrop/secrets",
        json={
            "project_scope": "hometwin3d",
            "secret_key_name": "GEMINI_API_KEY",
            "secret_type": "KEY_VALUE",
            "value": sentinel_secret,
        },
    )
    assert saved.status_code == 201
    secret_id = saved.json()["secret"]["secret_id"]

    # Reveal & .env export
    rev = client.get(f"/api/deaddrop/secrets/{secret_id}/reveal")
    assert rev.status_code == 200
    assert rev.json()["value"] == sentinel_secret

    dotenv = client.get("/api/deaddrop/dotenv?scope=hometwin3d")
    assert dotenv.status_code == 200
    assert f'GEMINI_API_KEY="{sentinel_secret}"' in dotenv.json()["dotenv"]

    # ZERO PLAINTEXT PROOF: sentinel_secret must NOT appear anywhere in SQLite or ObsidianVault
    db_path = client.app.state.config.database_path
    with sqlite3.connect(str(db_path)) as conn:
        for table in ("deaddrop_secrets", "global_search_fts", "system_events", "hindsight_sync_queue"):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            for r in rows:
                assert sentinel_secret not in str(r)

    obs_root = client.app.state.config.obsidian_vault_path
    for md in obs_root.rglob("*.md"):
        assert sentinel_secret not in md.read_text(encoding="utf-8")

    # Lock wipes RAM key; wrong passphrase fails with 401
    assert client.post("/api/deaddrop/lock").status_code == 200
    assert client.get(f"/api/deaddrop/secrets/{secret_id}/reveal").status_code == 423
    assert client.post("/api/deaddrop/unlock", json={"passphrase": "wrong-passphrase-123"}).status_code == 401


def test_mod10_pinghub_ephemeral_otp_zero_persistence(client: TestClient):
    otp_digits = "849201"
    ing = client.post(
        "/api/pinghub/ingest",
        json={"sender": "HDFC Bank", "text": f"Your HDFC Bank OTP is {otp_digits}. Do not share."},
    )
    assert ing.status_code == 201
    assert ing.json()["accepted"] is True
    assert ing.json()["otp"]["otp_code"] == otp_digits
    ping_id = ing.json()["otp"]["ping_id"]

    # ADMIN sees active OTP; MEMBER gets 403
    act = client.get("/api/pinghub/active")
    assert act.status_code == 200
    assert any(i["otp_code"] == otp_digits for i in act.json()["items"])
    assert client.get("/api/pinghub/active", headers={"X-VaultOS-Dev-Role": "MEMBER"}).status_code == 403

    # ZERO PERSISTENCE PROOF: OTP digits must NOT exist in SQLite or ObsidianVault
    db_path = client.app.state.config.database_path
    with sqlite3.connect(str(db_path)) as conn:
        for table in ("system_events", "global_search_fts", "hindsight_sync_queue", "clips"):
            for r in conn.execute(f"SELECT * FROM {table}").fetchall():
                assert otp_digits not in str(r)

    for md in client.app.state.config.obsidian_vault_path.rglob("*.md"):
        assert otp_digits not in md.read_text(encoding="utf-8")

    # Dismiss removes immediately from RAM
    assert client.delete(f"/api/pinghub/active/{ping_id}").status_code == 200
    assert all(i["ping_id"] != ping_id for i in client.get("/api/pinghub/active").json()["items"])


def test_mod09_devbridge_bare_git_context_sync_and_spine05_backup(client: TestClient):
    # 1. Bare Git mirror init
    repo = client.post("/api/devbridge/repos", json={"repo_name": "hometwin3d"})
    assert repo.status_code == 201
    assert Path(repo.json()["repo"]["path"], "HEAD").exists()

    # 2. Antigravity context sync push & pull
    push = client.post(
        "/api/devbridge/sync-context",
        json={
            "project_scope": "hometwin3d",
            "files": [{"relative_path": "RULES.md", "content": "# HomeTwin3D Rules\nUse local LAN presence."}],
        },
    )
    assert push.status_code == 201
    assert push.json()["synced_count"] == 1

    pull = client.get("/api/devbridge/context/hometwin3d")
    assert pull.status_code == 200
    assert pull.json()["count"] == 1
    assert "HomeTwin3D Rules" in pull.json()["files"][0]["content"]

    # 3. SPINE-05 AES-256-GCM Encrypted Cold Backup
    bak = client.post("/api/spine/backup/trigger", json={"passphrase": "backup-encryption-pass-2026"})
    assert bak.status_code == 201
    bdata = bak.json()["backup"]
    assert bdata["encrypted"] is True
    assert bdata["filename"].endswith(".zip.enc")
    bak_file = Path(bdata["path"])
    assert bak_file.exists()
    assert bak_file.read_bytes().startswith(b"VAULTOS_BAK1")

    lst = client.get("/api/spine/backup/list")
    assert lst.status_code == 200
    assert any(b["filename"] == bdata["filename"] for b in lst.json()["backups"])

    # 4. Phase 3 Omnibar /status and /secret commands
    st_cmd = client.post("/api/omnibar/command", json={"command": "/status"})
    assert st_cmd.status_code == 200
    assert "Power:" in st_cmd.json()["message"]

    sec_cmd = client.post("/api/omnibar/command", json={"command": "/secret"})
    assert sec_cmd.status_code == 200
    assert sec_cmd.json()["status"] == "ok"


def test_phase3_security_hardening(client: TestClient):
    # SEC-12: Dead-Drop brute-force lockout after 5 failed Master Passphrase attempts
    u_init = client.post("/api/deaddrop/unlock", json={"passphrase": "correct-master-pass-2026"})
    assert u_init.status_code == 200
    assert client.post("/api/deaddrop/lock").status_code == 200

    for idx in range(1, 5):
        r = client.post("/api/deaddrop/unlock", json={"passphrase": f"wrong-attempt-000{idx}"})
        assert r.status_code == 401

    r5 = client.post("/api/deaddrop/unlock", json={"passphrase": "wrong-attempt-0005"})
    assert r5.status_code == 429

    # Even the correct passphrase is blocked during the 60s lockout window
    r_correct_during_lockout = client.post("/api/deaddrop/unlock", json={"passphrase": "correct-master-pass-2026"})
    assert r_correct_during_lockout.status_code == 429

    events = client.get("/api/spine/events").json()["events"]
    assert any(e["event_type"] == "DEADDROP_UNLOCK_LOCKOUT" and e["severity"] == "WARN" for e in events)
    assert all("wrong-attempt" not in str(e) for e in events)

    # SEC-13: LAN Radar WoL SSRF & port validation
    wol_pub = client.post(
        "/api/lan/wake",
        json={"mac_address": "AA:BB:CC:DD:EE:FF", "broadcast_ip": "8.8.8.8", "port": 9},
    )
    assert wol_pub.status_code == 400

    wol_bad_port = client.post(
        "/api/lan/wake",
        json={"mac_address": "AA:BB:CC:DD:EE:FF", "broadcast_ip": "192.168.1.255", "port": 4444},
    )
    assert wol_bad_port.status_code == 400

    # SEC-14: PingHub ADMIN-only ingest & bounded 32-item RAM cap
    mem_ing = client.post(
        "/api/pinghub/ingest",
        headers={"X-VaultOS-Dev-Role": "MEMBER"},
        json={"sender": "Spoof", "text": "Your OTP is 123456"},
    )
    assert mem_ing.status_code == 403

    for i in range(40):
        ok = client.post(
            "/api/pinghub/ingest",
            json={"sender": "Bank", "text": f"Verification code {100000 + i}"},
        )
        assert ok.status_code == 201
    active_items = client.get("/api/pinghub/active").json()["items"]
    assert len(active_items) <= 32

    # SEC-17: Short backup passphrase rejected with 400
    bad_bak = client.post("/api/spine/backup/trigger", json={"passphrase": "short"})
    assert bad_bak.status_code == 400

    # SEC-16: Watchdog WebSocket terminal rejects oversized (>4096 char) commands
    with client.websocket_connect("/api/watchdog/terminal") as ws:
        banner = ws.receive_json()
        assert banner["type"] == "banner"
        ws.send_text("a" * 5000)
        resp = ws.receive_json()
        assert resp["exit_code"] == 1
        assert "4096" in resp["output"]
