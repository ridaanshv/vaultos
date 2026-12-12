from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
import yaml

from core.config import MemoryConfig, ServerConfig, StorageConfig, TailscaleConfig, VaultOSConfig
from main import create_app
from modules.home_vault.admin_server import create_home_vault_admin_app
from modules.home_vault.share_validation import validate_candidate_share


def _make_config(tmp_path: Path) -> VaultOSConfig:
    repo_root = tmp_path / "vaultos_repo"
    (repo_root / "config").mkdir(parents=True)
    cfg_file = repo_root / "config" / "vaultos.yaml"
    cfg_file.write_text(yaml.safe_dump({"server": {"host": "127.0.0.1", "port": 8480}}), encoding="utf-8")

    initial_share = tmp_path / "initial_share"
    initial_share.mkdir(parents=True)
    return VaultOSConfig(
        repo_root=repo_root,
        config_file_path=cfg_file,
        server=ServerConfig(host="127.0.0.1", port=8480, dev_mode=True),
        storage=StorageConfig(
            data_dir=str(tmp_path / "vault_data"),
            database_filename="vaultos_admin_test.db",
            obsidian_subpath="storage/ObsidianVault",
            home_vault_roots={"Initial": str(initial_share)},
        ),
        tailscale=TailscaleConfig(admin_logins=[]),
        memory=MemoryConfig(hindsight_url="http://127.0.0.1:19999", hindsight_bank_id="test"),
        watchdog={"fast_interval_seconds": 60, "enable_network_probes": False, "enable_web_terminal": False},
        lan_radar={"scan_interval_seconds": 120, "broadcast_ip": "127.0.0.1"},
        netlens={"enable_udp_listener": False, "enable_upstream_network": False},
    )


def test_main_port_blocks_admin_routes_and_admin_listener_enforces_localhost_security(tmp_path: Path):
    cfg = _make_config(tmp_path)
    main_app = create_app(cfg)
    main_app.state.vaultgate.enable_cli_funnel = False

    with TestClient(main_app) as main_tc:
        assert main_tc.portal is not None
        main_tc.portal.call(main_app.state.lan_radar.stop)
        assert main_tc.get("/admin").status_code == 404
        assert main_tc.get("/admin-api/session").status_code == 404
        assert main_tc.post("/admin-api/login", json={"password": "x"}).status_code == 404

    admin_app = create_home_vault_admin_app(
        cfg,
        main_app.state.home_vault,
        main_app.state.event_bus,
        expected_port=8481,
        allow_testclient=True,
    )
    csrf = {"X-Vault-CSRF": "1"}

    with TestClient(admin_app) as adm:
        # Rejects proxy / Tailscale headers
        assert adm.get("/admin-api/session", headers={"X-Forwarded-For": "100.64.0.1"}).status_code == 403
        assert adm.get("/admin-api/session", headers={"Tailscale-User-Login": "user@ts"}).status_code == 403
        # Rejects bad Host / Origin (DNS rebinding)
        assert adm.get("/admin-api/session", headers={"Host": "evil.example.com:8481"}).status_code == 403
        assert adm.get("/admin-api/session", headers={"Origin": "https://evil.example.com"}).status_code == 403
        # Rejects missing CSRF header on mutations
        assert adm.post("/admin-api/setup", json={"password": "StrongAdminPass123"}).status_code == 403

        # Setup -> Login -> Rate limit -> Add/Remove share
        s0 = adm.get("/admin-api/session")
        assert s0.status_code == 200 and s0.json()["initialized"] is False

        r_setup = adm.post("/admin-api/setup", json={"password": "StrongAdminPass123"}, headers=csrf)
        assert r_setup.status_code == 200
        assert r_setup.json()["authenticated"] is True

        # Add a valid external share
        extra_dir = tmp_path / "family_media"
        extra_dir.mkdir(parents=True)
        (extra_dir / "keep_me.txt").write_text("precious", encoding="utf-8")

        r_add = adm.post(
            "/admin-api/shares/add",
            json={"name": "Family Media", "path": str(extra_dir), "password": "StrongAdminPass123"},
            headers=csrf,
        )
        assert r_add.status_code == 200
        assert "Family Media" in cfg.storage.home_vault_roots

        # Verify persisted to config/vaultos.yaml
        saved_yaml = yaml.safe_load(cfg.config_file_path.read_text(encoding="utf-8"))
        assert "Family Media" in saved_yaml["storage"]["home_vault_roots"]

        # Remove share WITHOUT deleting files on disk
        r_rem = adm.post(
            "/admin-api/shares/remove",
            json={"name": "Family Media", "password": "StrongAdminPass123"},
            headers=csrf,
        )
        assert r_rem.status_code == 200
        assert "Family Media" not in cfg.storage.home_vault_roots
        assert (extra_dir / "keep_me.txt").exists()

        # Logout revokes session, and 5 failed logins trigger 429 rate limit
        adm.post("/admin-api/logout", headers=csrf)
        assert adm.get("/admin-api/shares").status_code == 401
        for _ in range(5):
            r_bad = adm.post("/admin-api/login", json={"password": "WrongPassword999"}, headers=csrf)
            assert r_bad.status_code == 401
        r_429 = adm.post("/admin-api/login", json={"password": "WrongPassword999"}, headers=csrf)
        assert r_429.status_code == 429


def test_share_validation_blocks_dangerous_paths(tmp_path: Path):
    cfg = _make_config(tmp_path)
    bad_targets = [
        ("UNC", "\\\\server\\share"),
        ("ADS", str(tmp_path / "initial_share") + ":stream"),
        ("Reserved", "C:\\CON"),
        ("RepoSelf", str(cfg.repo_root)),
        ("DataDir", str(cfg.data_dir_path)),
    ]
    if os.name == "nt":
        bad_targets.extend(
            [
                ("DriveRoot", "C:\\"),
                ("UsersRoot", "C:\\Users"),
                ("WinDir", "C:\\Windows"),
            ]
        )

    for name, raw in bad_targets:
        res = validate_candidate_share(
            name,
            raw,
            repo_root=cfg.repo_root,
            data_dir=cfg.data_dir_path,
            existing_roots=cfg.storage.home_vault_roots,
        )
        assert res["valid"] is False, f"Expected {name} ({raw}) to be rejected"
