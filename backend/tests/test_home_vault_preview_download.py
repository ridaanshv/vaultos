from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from core.config import MemoryConfig, ServerConfig, StorageConfig, TailscaleConfig, VaultOSConfig
from main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    vault_root = tmp_path / "home_vault_mount"
    shared_root = vault_root / "Shared"
    shared_root.mkdir(parents=True)
    (vault_root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
    (vault_root / "café résumé — test.txt").write_text("unicode content", encoding="utf-8")
    (shared_root / "page.html").write_text("<script>alert(1)</script>", encoding="utf-8")

    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server=ServerConfig(host="127.0.0.1", port=8480, dev_mode=True),
        storage=StorageConfig(
            data_dir=str(tmp_path / "vault_data"),
            database_filename="vaultos_hv_test.db",
            obsidian_subpath="storage/ObsidianVault",
            home_vault_roots={
                "Main": str(vault_root),
                "Shared": str(shared_root),
            },
        ),
        tailscale=TailscaleConfig(),
        memory=MemoryConfig(hindsight_url="http://127.0.0.1:19999", hindsight_bank_id="vaultos-hv-test"),
        watchdog={"fast_interval_seconds": 60, "enable_network_probes": False, "enable_web_terminal": False},
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    with TestClient(app) as tc:
        yield tc


def test_home_vault_preview_download_unicode_and_errors(client: TestClient):
    # 1. Listing populates non-empty modified_at for existing in-place files
    lst = client.get("/api/vault/list", params={"path": "Main"})
    assert lst.status_code == 200
    entries_by_name = {e["name"]: e for e in lst.json()["entries"]}
    assert entries_by_name["photo.png"]["modified_at"] != ""

    # 2. Default download URL serves inline for previewing images
    inline_res = client.get("/api/vault/download", params={"path": "Main/photo.png"})
    assert inline_res.status_code == 200
    assert inline_res.headers["content-type"].startswith("image/png")
    assert inline_res.headers["content-disposition"].startswith("inline;")

    # 3. ?download=1 forces attachment disposition
    attach_res = client.get("/api/vault/download", params={"path": "Main/photo.png", "download": "1"})
    assert attach_res.status_code == 200
    assert attach_res.headers["content-disposition"].startswith("attachment;")

    # 4. HTML always forces attachment even without ?download=1
    html_res = client.get("/api/vault/download", params={"path": "Shared/page.html"})
    assert html_res.status_code == 200
    assert html_res.headers["content-disposition"].startswith("attachment;")

    # 5. Non-ASCII Unicode filename downloads cleanly with RFC 5987 filename*
    uni_res = client.get(
        "/api/vault/download",
        params={"path": "Main/café résumé — test.txt", "download": "1"},
    )
    assert uni_res.status_code == 200
    assert uni_res.text == "unicode content"
    assert "filename*=UTF-8''" in uni_res.headers["content-disposition"]

    # 6. Missing file and unknown mount return 404 (not 500)
    missing_file = client.get("/api/vault/download", params={"path": "Main/nope.png"})
    assert missing_file.status_code == 404
    missing_mount = client.get("/api/vault/download", params={"path": "UnknownMount/nope.png"})
    assert missing_mount.status_code == 404
