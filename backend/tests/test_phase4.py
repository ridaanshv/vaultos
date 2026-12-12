from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import socket
import struct

from fastapi.testclient import TestClient
import pytest

from core.config import VaultOSConfig
from main import create_app
from modules.netlens.dns_wire import (
    build_dns_query,
    build_dns_response,
    extract_first_dns_ip,
    parse_dns_question,
)


@pytest.fixture()
def client(tmp_path: Path):
    # Copy real blocklists into tmp_path so NetLens loads the curated tracker & focus lists
    repo_root = Path(__file__).resolve().parents[2]
    src_bl = repo_root / "config" / "blocklists"
    dst_bl = tmp_path / "config" / "blocklists"
    dst_bl.mkdir(parents=True, exist_ok=True)
    for f in src_bl.glob("*.txt"):
        (dst_bl / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server={
            "host": "127.0.0.1",
            "port": 8480,
            "dev_mode": True,
            "funnel_path_prefix": "/public/s",
        },
        storage={
            "data_dir": "data",
            "database_filename": "vaultos_phase4_test.db",
            "obsidian_subpath": "storage/ObsidianVault",
        },
        memory={
            "hindsight_url": "http://127.0.0.1:19999",
            "hindsight_bank_id": "vaultos-phase4-test",
        },
        watchdog={
            "fast_interval_seconds": 60,
            "enable_network_probes": False,
            "enable_web_terminal": False,
        },
        lan_radar={
            "scan_interval_seconds": 120,
            "broadcast_ip": "127.0.0.1",
        },
        netlens={
            "enable_udp_listener": False,
            "enable_upstream_network": False,
            "local_rewrite_ip": "100.64.0.10",
            "blocklists_dir": "config/blocklists",
        },
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)
        yield tc


def test_mod04_netlens_blocklist_focus_custom_rules_udp_wire_and_rbac(client: TestClient):
    # 1. Tracker sinkhole, subdomain suffix match, built-in .tail rewrite, and allowed domain
    r_ad = client.post("/api/netlens/resolve-test", json={"domain": "ads.doubleclick.net", "query_type": "A"})
    assert r_ad.status_code == 200
    assert r_ad.json()["action"] == "BLOCKED_LIST"
    assert r_ad.json()["resolved_ip"] == "0.0.0.0"

    r_local = client.post("/api/netlens/resolve-test", json={"domain": "vault.tail", "query_type": "A"})
    assert r_local.status_code == 200
    assert r_local.json()["action"] == "LOCAL_REWRITE"
    assert r_local.json()["resolved_ip"] == "100.64.0.10"

    r_ok = client.post("/api/netlens/resolve-test", json={"domain": "example.com", "query_type": "A"})
    assert r_ok.status_code == 200
    assert r_ok.json()["action"] == "ALLOWED"

    # 2. Focus-Mode Network Shield toggle
    f_on = client.post("/api/netlens/focus", json={"enabled": True, "duration_minutes": 45})
    assert f_on.status_code == 200
    assert f_on.json()["focus_mode"]["active"] is True

    r_ig = client.post("/api/netlens/resolve-test", json={"domain": "www.instagram.com", "query_type": "A"})
    assert r_ig.status_code == 200
    assert r_ig.json()["action"] == "BLOCKED_FOCUS"

    f_off = client.post("/api/netlens/focus", json={"enabled": False, "duration_minutes": 1})
    assert f_off.status_code == 200
    assert f_off.json()["focus_mode"]["active"] is False

    r_ig_after = client.post("/api/netlens/resolve-test", json={"domain": "www.instagram.com", "query_type": "A"})
    assert r_ig_after.json()["action"] == "ALLOWED"

    # 3. Custom rules: ALLOW override, REWRITE_IP validation, and delete
    allow_r = client.post(
        "/api/netlens/rules",
        json={"domain_pattern": "analytics.tiktok.com", "rule_type": "ALLOW"},
    )
    assert allow_r.status_code == 201
    rule_id = allow_r.json()["rule"]["rule_id"]
    assert client.post("/api/netlens/resolve-test", json={"domain": "analytics.tiktok.com"}).json()["action"] == "ALLOWED"

    bad_ip_rule = client.post(
        "/api/netlens/rules",
        json={"domain_pattern": "nas.lan", "rule_type": "REWRITE_IP", "target_ip": "not-an-ip"},
    )
    assert bad_ip_rule.status_code == 400

    rw_rule = client.post(
        "/api/netlens/rules",
        json={"domain_pattern": "nas.lan", "rule_type": "REWRITE_IP", "target_ip": "192.168.1.200"},
    )
    assert rw_rule.status_code == 201
    r_nas = client.post("/api/netlens/resolve-test", json={"domain": "nas.lan"})
    assert r_nas.json()["action"] == "LOCAL_REWRITE"
    assert r_nas.json()["resolved_ip"] == "192.168.1.200"

    assert client.delete(f"/api/netlens/rules/{rule_id}").status_code == 200

    # 4. Real binary RFC 1035 UDP DNS listener + malformed compression-pointer loop defense
    assert client.portal is not None
    host, port = client.portal.call(client.app.state.netlens.start_udp_server, "127.0.0.1", 0)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.settimeout(2.0)

            # Query vault.tail -> LOCAL_REWRITE 100.64.0.10
            tid1, pkt1 = build_dns_query("vault.tail", qtype=1)
            udp.sendto(pkt1, (host, port))
            resp1, _ = udp.recvfrom(1024)
            r_tid1, r_flags1, _qd1, r_an1, _, _ = struct.unpack("!HHHHHH", resp1[:12])
            assert r_tid1 == tid1
            assert (r_flags1 & 0x8000) == 0x8000
            assert r_an1 == 1
            assert socket.inet_ntoa(resp1[-4:]) == "100.64.0.10"

            # Query doubleclick.net -> BLOCKED_LIST 0.0.0.0
            tid2, pkt2 = build_dns_query("doubleclick.net", qtype=1)
            udp.sendto(pkt2, (host, port))
            resp2, _ = udp.recvfrom(1024)
            r_tid2, _, _, r_an2, _, _ = struct.unpack("!HHHHHH", resp2[:12])
            assert r_tid2 == tid2
            assert r_an2 == 1
            assert socket.inet_ntoa(resp2[-4:]) == "0.0.0.0"

            # Query example.com with upstream disabled -> SERVFAIL (RCODE 2), not empty NOERROR
            tid3, pkt3 = build_dns_query("example.com", qtype=1)
            udp.sendto(pkt3, (host, port))
            resp3, _ = udp.recvfrom(1024)
            r_tid3, r_flags3, _, r_an3, _, _ = struct.unpack("!HHHHHH", resp3[:12])
            assert r_tid3 == tid3
            assert (r_flags3 & 0x000F) == 2
            assert r_an3 == 0

            # Single-label query rejected by normalize_domain_pattern -> explicit NXDOMAIN (RCODE 3)
            tid4, pkt4 = build_dns_query("printer", qtype=1)
            udp.sendto(pkt4, (host, port))
            resp4, _ = udp.recvfrom(1024)
            r_tid4, r_flags4, _, r_an4, _, _ = struct.unpack("!HHHHHH", resp4[:12])
            assert r_tid4 == tid4
            assert (r_flags4 & 0x000F) == 3
            assert r_an4 == 0

            # Malformed self-referencing compression pointer must raise ValueError cleanly
            bad_loop_pkt = struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + b"\xc0\x0c\x00\x01\x00\x01"
            with pytest.raises(ValueError):
                parse_dns_question(bad_loop_pkt)

            # extract_first_dns_ip parses A and AAAA wire responses accurately
            _, q_a = build_dns_query("example.com", qtype=1)
            tid_a, _, qt_a, _, qs_a = parse_dns_question(q_a)
            resp_a = build_dns_response(tid_a, qs_a, qt_a, "LOCAL_REWRITE", "93.184.216.34")
            assert extract_first_dns_ip(resp_a, expected_qtype=1) == "93.184.216.34"
            _, q_aaaa = build_dns_query("doubleclick.net", qtype=28)
            tid_aa, _, qt_aa, _, qs_aa = parse_dns_question(q_aaaa)
            resp_aa = build_dns_response(tid_aa, qs_aa, qt_aa, "BLOCKED_LIST", None)
            assert extract_first_dns_ip(resp_aa, expected_qtype=28) == "::"
    finally:
        client.portal.call(client.app.state.netlens.stop_udp_server)

    # 5. MEMBER RBAC privacy redaction
    mem_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    mem_stats = client.get("/api/netlens/stats", headers=mem_headers)
    assert mem_stats.status_code == 200
    ms = mem_stats.json()
    assert ms["privacy_redacted"] is True
    assert ms["recent_queries"] == []
    assert ms["per_device"] == []
    assert client.post("/api/netlens/focus", headers=mem_headers, json={"enabled": True, "duration_minutes": 10}).status_code == 403


def test_mod08_vaulttunnel_ssrf_netlens_gate_sanitization_clip_and_download(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    mem_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    assert client.post("/api/tunnel/launch", headers=mem_headers, json={"url": "https://example.com"}).status_code == 403

    # 1. SSRF & cleartext HTTP credential blocks
    assert client.post("/api/tunnel/launch", json={"url": "http://127.0.0.1:8480/api/spine/status"}).status_code == 403
    assert client.post("/api/tunnel/launch", json={"url": "http://100.100.100.100/"}).status_code == 403
    assert client.post("/api/tunnel/launch", json={"url": "http://user:pass@93.184.216.34/"}).status_code == 400

    # 2. NetLens policy gate blocks tracker domain BEFORE outbound HTTP fetch
    import modules.vault_tunnel.service as vt_mod

    monkeypatch.setattr(vt_mod, "assert_safe_public_url", lambda u: u.strip())

    blocked = client.post("/api/tunnel/launch", json={"url": "https://ads.doubleclick.net/pixel"})
    assert blocked.status_code == 403
    assert "NetLens" in blocked.json()["detail"]

    # 3. Mock outbound httpx stream for clean HTML sanitization, malformed hrefs, redirect limits, clipping & download
    sample_html = (
        b"<html><head><title>Tunnel Security Article</title></head><body>"
        b"<script>alert('xss')</script><svg onload='evil()'></svg>"
        b"<h1>Tunnel Test Article</h1><p>Isolated browser content verified.</p>"
        b"<a href='http://[::1/bad'>Malformed Link</a>"
        b"<a href='https://example.org/next'>Next Page</a></body></html>"
    )

    class _FakeResp:
        def __init__(self, payload: bytes, ctype: str = "text/html", status_code: int = 200, location: str | None = None) -> None:
            self.status_code = status_code
            self.headers = {"content-type": ctype}
            if location:
                self.headers["location"] = location
            self._payload = payload

        async def aiter_bytes(self, _chunk_size: int = 65536):
            yield self._payload

    class _FakeAsyncClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        @asynccontextmanager
        async def stream(self, _method: str, url: str):
            if "connect-error" in url:
                raise vt_mod.httpx.ConnectError("simulated unreachable host")
            if "loop-redirect" in url:
                yield _FakeResp(b"", "text/html", status_code=302, location="https://example.com/loop-redirect")
            elif url.endswith(".txt") or url.endswith(".pdf"):
                yield _FakeResp(b"VaultOS safe download sample text", "text/plain")
            else:
                yield _FakeResp(sample_html, "text/html")

    monkeypatch.setattr(vt_mod.httpx, "AsyncClient", _FakeAsyncClient)

    # 3a. Redirect exhaustion and transport failures must reject with HTTP 400 (not 500 or empty success)
    assert client.post("/api/tunnel/launch", json={"url": "https://example.com/loop-redirect"}).status_code == 400
    assert client.post("/api/tunnel/download-to-vault", json={"url": "https://example.com/loop-redirect"}).status_code == 400
    assert client.post("/api/tunnel/launch", json={"url": "https://example.com/connect-error"}).status_code == 400
    assert client.post("/api/tunnel/download-to-vault", json={"url": "https://example.com/connect-error"}).status_code == 400

    launched = client.post("/api/tunnel/launch", json={"url": "https://example.com/article"})
    assert launched.status_code == 201
    sess = launched.json()["session"]
    sid = sess["session_id"]
    assert sess["title"] == "Tunnel Security Article"
    assert "<script" not in sess["sanitized_html"].lower()
    assert "<svg" not in sess["sanitized_html"].lower()
    assert "onload" not in sess["sanitized_html"].lower()
    assert any(lk["url"] == "https://example.org/next" for lk in sess["links"])

    # 4. 1-click Clip to Obsidian (04_Web_Archive + FTS5 + Hindsight queue)
    clipped = client.post("/api/tunnel/clip-current", json={"session_id": sid})
    assert clipped.status_code == 201
    cdata = clipped.json()
    assert cdata["obsidian_note_path"].startswith("04_Web_Archive/")
    assert Path(cdata["html_snapshot_path"]).exists()

    # 5. Safe Download to Home Vault: block .exe/.ps1, preserve long .pdf extension, exclusive non-overwriting duplicates
    bad_dl = client.post("/api/tunnel/download-to-vault", json={"url": "https://example.com/payload.exe"})
    assert bad_dl.status_code == 400
    bad_ps1 = client.post("/api/tunnel/download-to-vault", json={"url": "https://example.com/script.ps1"})
    assert bad_ps1.status_code == 400

    long_pdf_url = f"https://example.com/{'a' * 140}.pdf"
    long_pdf = client.post("/api/tunnel/download-to-vault", json={"url": long_pdf_url})
    assert long_pdf.status_code == 201
    assert long_pdf.json()["file"]["filename"].endswith(".pdf")
    assert len(long_pdf.json()["file"]["filename"]) <= 120

    good_dl1 = client.post("/api/tunnel/download-to-vault", json={"url": "https://example.com/notes.txt"})
    assert good_dl1.status_code == 201
    rel1 = good_dl1.json()["file"]["relative_path"]
    assert rel1 == "Downloads/notes.txt"

    good_dl2 = client.post("/api/tunnel/download-to-vault", json={"url": "https://example.com/notes.txt"})
    assert good_dl2.status_code == 201
    rel2 = good_dl2.json()["file"]["relative_path"]
    assert rel2 != rel1
    assert rel2.startswith("Downloads/notes-") and rel2.endswith(".txt")

    # 5b. DB insert failure must remove the written download file
    downloads_dir = client.app.state.config.downloads_vault_path
    before_files = {p.name for p in downloads_dir.iterdir()}
    orig_connect = client.app.state.db.connect

    @asynccontextmanager
    async def _failing_connect():
        raise RuntimeError("simulated db failure")
        yield  # pragma: no cover

    monkeypatch.setattr(client.app.state.db, "connect", _failing_connect)
    with pytest.raises(RuntimeError, match="simulated db failure"):
        assert client.portal is not None
        client.portal.call(client.app.state.vault_tunnel.download_to_home_vault, "https://example.com/orphan.txt")
    monkeypatch.setattr(client.app.state.db, "connect", orig_connect)
    after_files = {p.name for p in downloads_dir.iterdir()}
    assert after_files == before_files

    # 6. Wipe ephemeral RAM session
    assert client.delete(f"/api/tunnel/sessions/{sid}").status_code == 200
    assert client.get(f"/api/tunnel/sessions/{sid}").status_code == 404


def test_phase4_hindsight_power_pause_live_mock_and_omnibar(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    # 1. Watchdog BATTERY_UPS pauses Hindsight background sync; AC_MAINS resumes it
    p_batt = client.post("/api/watchdog/power-mode", json={"power_source": "BATTERY_UPS", "battery_percent": 35.0})
    assert p_batt.status_code == 200
    assert client.app.state.hindsight.power_on_battery is True
    paused_flush = client.post("/api/memory/hindsight/sync")
    assert paused_flush.status_code == 200
    assert paused_flush.json().get("paused_power") is True

    p_ac = client.post("/api/watchdog/power-mode", json={"power_source": "AC_MAINS"})
    assert p_ac.status_code == 200
    assert client.app.state.hindsight.power_on_battery is False

    # 1b. Offline reflect_on_memory with date filter must not cite unrelated older FTS hits
    assert client.portal is not None
    stale_hits = [{"title": "Old 2020 Note", "source_module": "obsidian", "created_at": "2020-01-01T10:00:00+05:30"}]
    dated_reflect = client.portal.call(
        client.app.state.hindsight.reflect_on_memory,
        "what did I note today",
        stale_hits,
    )
    assert dated_reflect["mode"] == "fallback_fts5"
    assert "Old 2020 Note" not in dated_reflect["summary"]

    # 2. Live mock Hindsight retain, recall, reflect, and queue flush
    import core.hindsight_client as hs_mod

    class _MockResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class _MockHindsightHttp:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str):
            return _MockResp(200, {"status": "ok"})

        async def post(self, url: str, json: dict):
            if url.endswith("/recall"):
                return _MockResp(200, {"results": [{"content": "Laser diode bought from Robu.in for 1450 INR"}]})
            if url.endswith("/reflect"):
                return _MockResp(200, {"answer": "You purchased the laser diode from Robu.in for INR 1,450."})
            return _MockResp(201, {"stored": True, "bank_id": json.get("bank_id")})

    monkeypatch.setattr(hs_mod.httpx, "AsyncClient", _MockHindsightHttp)

    sync_res = client.post("/api/memory/hindsight/sync")
    assert sync_res.status_code == 200
    assert sync_res.json()["hindsight_reachable"] is True
    assert sync_res.json()["remaining"] == 0

    recall_res = client.get("/api/omnibar/search", params={"q": "?laser diode", "mode": "hindsight"})
    assert recall_res.status_code == 200
    rdata = recall_res.json()
    assert rdata["hindsight_reachable"] is True
    assert "Robu.in" in (rdata["reflection"] or "")
    assert len(rdata["hindsight_items"]) == 1

    # 3. Phase 4 Omnibar /focus, /dns, and /status commands
    f_cmd = client.post("/api/omnibar/command", json={"command": "/focus 30"})
    assert f_cmd.status_code == 200
    assert f_cmd.json()["status"] == "ok"
    assert f_cmd.json()["data"]["focus_mode"]["active"] is True

    dns_cmd = client.post("/api/omnibar/command", json={"command": "/dns doubleclick.net"})
    assert dns_cmd.status_code == 200
    assert dns_cmd.json()["data"]["action"] == "BLOCKED_LIST"

    st_cmd = client.post("/api/omnibar/command", json={"command": "/status"})
    assert st_cmd.status_code == 200
    assert "Focus Shield: ON" in st_cmd.json()["message"]

    assert client.post("/api/omnibar/command", json={"command": "/focus off"}).json()["data"]["focus_mode"]["active"] is False


def test_live_multiroot_home_vault_in_place_and_member_jail(tmp_path: Path):
    vf_dir = tmp_path / "ext_VaultFiles"
    sh_dir = tmp_path / "ext_Shared"
    (vf_dir / "rids").mkdir(parents=True)
    (vf_dir / "rids" / "hello.txt").write_text("live vault file", encoding="utf-8")
    sh_dir.mkdir(parents=True)
    (sh_dir / "family.txt").write_text("shared family file", encoding="utf-8")

    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server={"host": "127.0.0.1", "port": 8480, "dev_mode": True, "funnel_path_prefix": "/public/s"},
        storage={
            "data_dir": "data",
            "database_filename": "vaultos_live_vault_test.db",
            "obsidian_subpath": "storage/ObsidianVault",
            "home_vault_roots": {"VaultFiles": str(vf_dir), "Shared": str(sh_dir)},
            "home_vault_server_url": "https://example-host.ts.net",
        },
        watchdog={"fast_interval_seconds": 60, "enable_network_probes": False, "enable_web_terminal": False},
        lan_radar={"scan_interval_seconds": 120, "broadcast_ip": "127.0.0.1"},
        netlens={"enable_udp_listener": False, "enable_upstream_network": False},
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False

    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # Must NOT create duplicate local HomeVault directory
        assert not (tmp_path / "data" / "storage" / "HomeVault").exists()

        # Bridge status reports live multi-root mounts
        bs = tc.get("/api/vault/bridge-status")
        assert bs.status_code == 200
        bdata = bs.json()
        assert bdata["live_mode"] is True
        assert bdata["server_url"] == "https://example-host.ts.net"
        assert {m["name"] for m in bdata["mounts"]} == {"VaultFiles", "Shared"}

        # ADMIN lists virtual mounts at ""
        r_root = tc.get("/api/vault/list", params={"path": ""})
        assert r_root.status_code == 200
        entries = r_root.json()["entries"]
        assert {e["name"] for e in entries} == {"VaultFiles", "Shared"}
        assert all(e.get("is_mount") is True and e.get("mount_online") is True for e in entries)

        # ADMIN browses VaultFiles/rids and soft-deletes into .trash
        r_rids = tc.get("/api/vault/list", params={"path": "VaultFiles/rids"})
        assert r_rids.status_code == 200
        assert [e["name"] for e in r_rids.json()["entries"]] == ["hello.txt"]

        r_del = tc.delete("/api/vault/file", params={"path": "VaultFiles/rids/hello.txt"})
        assert r_del.status_code == 200
        assert not (vf_dir / "rids" / "hello.txt").exists()
        trash_files = list((vf_dir / ".trash").glob("*hello.txt"))
        assert len(trash_files) == 1

        # MEMBER is jailed to Shared and blocked from VaultFiles
        m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "family@tailnet"}
        r_mroot = tc.get("/api/vault/list", params={"path": ""}, headers=m_headers)
        assert r_mroot.status_code == 200
        assert [e["name"] for e in r_mroot.json()["entries"]] == ["family.txt"]

        r_mforbid = tc.get("/api/vault/list", params={"path": "VaultFiles"}, headers=m_headers)
        assert r_mforbid.status_code == 403


def test_live_clipdrop_bridge_in_place_and_otp_isolation(tmp_path: Path):
    import json

    cd_dir = tmp_path / "ext_clipdrop"
    blobs_dir = cd_dir / "data" / "blobs"
    blobs_dir.mkdir(parents=True)
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
    (blobs_dir / "img-1111.png").write_bytes(png_bytes)

    initial_clips = [
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "type": "text",
            "content": "Live standalone text clip",
            "title": "Standalone Note",
            "pinned": False,
            "createdAt": 1733000000000,
        },
        {
            "id": "22222222-2222-4222-8222-222222222222",
            "type": "image",
            "filename": "screenshot.png",
            "mime": "image/png",
            "blobPath": "data/blobs/img-1111.png",
            "pinned": False,
            "createdAt": 1733000001000,
        },
        {
            "id": "33333333-3333-4333-8333-333333333333",
            "type": "otp",
            "content": "Your secret code is 994821",
            "pinned": False,
            "createdAt": 1733000002000,
        },
    ]
    (cd_dir / "data" / "clips.json").write_text(json.dumps(initial_clips, indent=2), encoding="utf-8")

    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server={"host": "127.0.0.1", "port": 8480, "dev_mode": True, "funnel_path_prefix": "/public/s"},
        storage={
            "data_dir": "data",
            "database_filename": "vaultos_live_clipdrop_test.db",
            "obsidian_subpath": "storage/ObsidianVault",
            "clipdrop_live_dir": str(cd_dir),
            "clipdrop_server_url": "http://127.0.0.1:19998",
        },
        watchdog={"fast_interval_seconds": 60, "enable_network_probes": False, "enable_web_terminal": False},
        lan_radar={"scan_interval_seconds": 120, "broadcast_ip": "127.0.0.1"},
        netlens={"enable_udp_listener": False, "enable_upstream_network": False},
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False

    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # Must NOT create duplicate local clipdrop directory
        assert not (tmp_path / "data" / "clipdrop").exists()

        # ADMIN sees live feed including OTP, plus live bridge metadata
        r_admin = tc.get("/api/clipdrop/feed")
        assert r_admin.status_code == 200
        adata = r_admin.json()
        assert adata["bridge"]["live_connected"] is True
        assert adata["bridge"]["mode"] == "live_disk"
        ids_admin = {c["clip_id"] for c in adata["clips"]}
        assert "11111111-1111-4111-8111-111111111111" in ids_admin
        assert "22222222-2222-4222-8222-222222222222" in ids_admin
        assert "33333333-3333-4333-8333-333333333333" in ids_admin

        # Raw blob endpoint serves live standalone image blob
        r_raw = tc.get("/api/clipdrop/22222222-2222-4222-8222-222222222222/raw")
        assert r_raw.status_code == 200
        assert r_raw.content == png_bytes

        # MEMBER must NOT see OTP clips
        m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "family@tailnet"}
        r_mem = tc.get("/api/clipdrop/feed", headers=m_headers)
        assert r_mem.status_code == 200
        ids_mem = {c["clip_id"] for c in r_mem.json()["clips"]}
        assert "11111111-1111-4111-8111-111111111111" in ids_mem
        assert "33333333-3333-4333-8333-333333333333" not in ids_mem

        # OTP must NOT be persisted in SQLite FTS5
        r_fts = tc.get("/api/omnibar/search", params={"q": "994821", "mode": "fast"})
        assert r_fts.status_code == 200
        assert len(r_fts.json()["results"]) == 0

        # Drop, pin, and delete write directly back to live clips.json
        r_drop = tc.post("/api/clipdrop/drop", json={"clip_type": "TEXT", "title": "Sync Test", "text_content": "VaultOS live sync"})
        assert r_drop.status_code == 201
        new_id = r_drop.json()["clip"]["clip_id"]

        r_pin = tc.patch(f"/api/clipdrop/{new_id}/pin")
        assert r_pin.status_code == 200
        assert r_pin.json()["is_pinned"] is True

        disk_after_pin = json.loads((cd_dir / "data" / "clips.json").read_text(encoding="utf-8"))
        matched = [c for c in disk_after_pin if c["id"] == new_id]
        assert len(matched) == 1 and matched[0]["pinned"] is True

        r_del = tc.delete(f"/api/clipdrop/{new_id}")
        assert r_del.status_code == 200
        disk_after_del = json.loads((cd_dir / "data" / "clips.json").read_text(encoding="utf-8"))
        assert all(c["id"] != new_id for c in disk_after_del)
