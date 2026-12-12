from __future__ import annotations

import io
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
import pytest

from core.config import MemoryConfig, ServerConfig, StorageConfig, TailscaleConfig, VaultOSConfig
from main import create_app


@pytest.fixture()
def vault_client(tmp_path: Path):
    repo_root = tmp_path / "repo"
    (repo_root / "backend" / "scripts" / "explorer_connector").mkdir(parents=True)
    # Copy real explorer_connector files from VaultOS repo for download test
    real_conn = Path(__file__).resolve().parents[1] / "scripts" / "explorer_connector"
    for f in real_conn.iterdir():
        if f.is_file():
            (repo_root / "backend" / "scripts" / "explorer_connector" / f.name).write_bytes(f.read_bytes())

    vault_files = tmp_path / "ext_roots" / "VaultFiles"
    shared_dir = tmp_path / "ext_roots" / "Shared"
    (vault_files / "docs").mkdir(parents=True)
    (vault_files / "docs" / "notes.txt").write_text("hello line 1\n", encoding="utf-8")
    (vault_files / "docs" / "b_file.txt").write_text("beta content 12345", encoding="utf-8")
    (vault_files / "a_file.txt").write_text("alpha", encoding="utf-8")
    shared_dir.mkdir(parents=True)
    (shared_dir / "family.txt").write_text("shared family note", encoding="utf-8")

    cfg = VaultOSConfig(
        repo_root=repo_root,
        server=ServerConfig(host="127.0.0.1", port=8480, dev_mode=True),
        storage=StorageConfig(
            data_dir=str(tmp_path / "vault_data"),
            database_filename="vaultos_hv_feat.db",
            obsidian_subpath="storage/ObsidianVault",
            home_vault_roots={"VaultFiles": str(vault_files), "Shared": str(shared_dir)},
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
        yield tc, vault_files, shared_dir


def test_rename_move_zip_search_pins_and_sort(vault_client):
    tc, vault_files, _ = vault_client

    # Sorting by size desc
    r_sort = tc.get("/api/vault/list", params={"path": "VaultFiles/docs", "sort": "size", "dir": "desc"})
    assert r_sort.status_code == 200
    names = [e["name"] for e in r_sort.json()["entries"]]
    assert names == ["b_file.txt", "notes.txt"]

    # Rename file
    r_ren = tc.post("/api/vault/rename", json={"path": "VaultFiles/docs/b_file.txt", "new_name": "renamed.txt"})
    assert r_ren.status_code == 200
    assert (vault_files / "docs" / "renamed.txt").exists()
    assert not (vault_files / "docs" / "b_file.txt").exists()

    # Move file + prevent moving folder into itself
    r_mkdir = tc.post("/api/vault/mkdir", json={"path": "VaultFiles/archive"})
    assert r_mkdir.status_code == 201
    r_self = tc.post("/api/vault/move", json={"paths": ["VaultFiles/docs"], "dest_dir": "VaultFiles/docs"})
    assert r_self.status_code == 400

    r_move = tc.post("/api/vault/move", json={"paths": ["VaultFiles/docs/renamed.txt"], "dest_dir": "VaultFiles/archive"})
    assert r_move.status_code == 200
    assert (vault_files / "archive" / "renamed.txt").exists()

    # Folder download as ZIP & multi-item ZIP
    r_dir_zip = tc.get("/api/vault/download", params={"path": "VaultFiles/archive"})
    assert r_dir_zip.status_code == 200
    assert r_dir_zip.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(r_dir_zip.content), "r") as zf:
        assert any("renamed.txt" in n for n in zf.namelist())

    r_multi_zip = tc.post("/api/vault/zip", json={"paths": ["VaultFiles/a_file.txt", "VaultFiles/archive"]})
    assert r_multi_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_multi_zip.content), "r") as zf:
        arc_names = zf.namelist()
        assert "a_file.txt" in arc_names
        assert any("renamed.txt" in n for n in arc_names)

    # Recursive search (ADMIN vs MEMBER scoping)
    r_search = tc.get("/api/vault/search", params={"q": "renamed"})
    assert r_search.status_code == 200
    assert any(hit["name"] == "renamed.txt" for hit in r_search.json()["results"])

    m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "member@tailnet"}
    r_msearch = tc.get("/api/vault/search", params={"q": "renamed"}, headers=m_headers)
    assert r_msearch.status_code == 200
    assert len(r_msearch.json()["results"]) == 0

    # Pins (ADMIN adds VaultFiles/archive and Shared; MEMBER sees only Shared)
    tc.post("/api/vault/pins", json={"path": "VaultFiles/archive"})
    tc.post("/api/vault/pins", json={"path": "Shared"})
    assert len(tc.get("/api/vault/pins").json()["pins"]) == 2
    mem_pins = tc.get("/api/vault/pins", headers=m_headers).json()["pins"]
    assert [p["relative_path"] for p in mem_pins] == ["Shared"]


def test_text_editor_conflict_and_trash_lifecycle_and_connector(vault_client):
    tc, vault_files, _ = vault_client

    # Read & save text with optimistic mtime check
    r_read = tc.get("/api/vault/text", params={"path": "VaultFiles/docs/notes.txt"})
    assert r_read.status_code == 200
    mtime_ms = r_read.json()["mtime_ms"]

    r_conflict = tc.put(
        "/api/vault/text",
        json={"path": "VaultFiles/docs/notes.txt", "content": "stale", "expected_mtime_ms": mtime_ms - 5000},
    )
    assert r_conflict.status_code == 409

    r_save = tc.put(
        "/api/vault/text",
        json={"path": "VaultFiles/docs/notes.txt", "content": "updated content", "expected_mtime_ms": mtime_ms},
    )
    assert r_save.status_code == 200
    assert (vault_files / "docs" / "notes.txt").read_text(encoding="utf-8") == "updated content"

    # Soft-delete folder into .trash, list, restore, then delete forever / empty
    r_del_dir = tc.post("/api/vault/delete-batch", json={"paths": ["VaultFiles/docs"]})
    assert r_del_dir.status_code == 200
    assert not (vault_files / "docs").exists()

    trash_list = tc.get("/api/vault/trash").json()["items"]
    assert len(trash_list) == 1
    tid = trash_list[0]["id"]
    assert trash_list[0]["is_dir"] is True

    r_restore = tc.post("/api/vault/trash/restore", json={"root": "VaultFiles", "id": tid})
    assert r_restore.status_code == 200
    assert (vault_files / "docs" / "notes.txt").exists()

    # Delete a_file.txt and delete permanently
    r_del_file = tc.delete("/api/vault/file", params={"path": "VaultFiles/a_file.txt"})
    assert r_del_file.status_code == 200
    fid = r_del_file.json()["trash_id"]
    r_perm = tc.delete("/api/vault/trash/item", params={"root": "VaultFiles", "id": fid})
    assert r_perm.status_code == 200
    assert len(tc.get("/api/vault/trash").json()["items"]) == 0

    # Explorer connector ZIP download (sanitized host substitution)
    r_conn = tc.get("/api/vault/explorer-connector/download", headers={"Host": "my-box.tail1234.ts.net"})
    assert r_conn.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_conn.content), "r") as zf:
        assert "install-homevault-explorer.ps1" in zf.namelist()
        ps1_text = zf.read("install-homevault-explorer.ps1").decode("utf-8")
        assert "my-box.tail1234.ts.net" in ps1_text
        assert "your-host.ts.net" not in ps1_text
