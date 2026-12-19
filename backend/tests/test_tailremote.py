from __future__ import annotations

import json
from pathlib import Path
import struct

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from core.config import VaultOSConfig
from main import create_app
from modules.tailremote.input_win32 import (
    BIN_KEY_DOWN,
    BIN_KEY_UP,
    BIN_MOUSE_DOWN,
    BIN_MOUSE_MOVE,
    BIN_MOUSE_UP,
    BIN_WHEEL,
    RemoteInputController,
    scan_code_for_dom,
)


def _make_app(tmp_path: Path, recorded_events: list[dict] | None = None):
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
            "database_filename": "vaultos_tailremote_test.db",
            "obsidian_subpath": "storage/ObsidianVault",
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
        },
        tailremote={
            "enabled": True,
            "enable_input_injection": True,
            "default_fps": 15,
            "max_sessions": 3,
            "enable_peer_probes": False,
        },
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    if recorded_events is not None:
        app.state.tailremote._input_sink_factory = lambda: recorded_events.append
    return app


def test_tailremote_binary_input_protocol_scancodes_seq_and_release():
    events: list[dict] = []
    ctrl = RemoteInputController(bounds=(0, 0, 1920, 1080), enabled=True, event_sink=events.append)

    # Scan code table fidelity (standard + E0 extended + reserved Pause)
    assert scan_code_for_dom("KeyA") == 0x1E
    assert scan_code_for_dom("Digit0") == 0x0B
    assert scan_code_for_dom("F12") == 0x58
    assert scan_code_for_dom("ArrowUp") == 0xC8
    assert scan_code_for_dom("MetaLeft") == 0xDB
    assert scan_code_for_dom("Pause") == 0x45
    assert scan_code_for_dom("UnknownKeyXYZ") == 0

    # 0x01 mouse move + monotonic sequence drop of stale out-of-order packets
    assert ctrl.receive_binary(struct.pack("<BBHHI", BIN_MOUSE_MOVE, 0, 32768, 32768, 10)) is True
    assert ctrl.receive_binary(struct.pack("<BBHHI", BIN_MOUSE_MOVE, 0, 1000, 1000, 9)) is False
    assert ctrl.receive_binary(struct.pack("<BBHHI", BIN_MOUSE_MOVE, 0, 65535, 65535, 11)) is True

    # 0x02 / 0x03 mouse down/up
    assert ctrl.receive_binary(struct.pack("<BBBHHI", BIN_MOUSE_DOWN, 0, 0, 16384, 16384, 12)) is True
    assert ctrl.receive_binary(struct.pack("<BBBHHI", BIN_MOUSE_UP, 0, 0, 16384, 16384, 13)) is True

    # 0x04 wheel (finite check + clamping)
    assert ctrl.receive_binary(struct.pack("<BBBHHff", BIN_WHEEL, 0, 0x03, 32768, 32768, 120.0, -240.0)) is True
    assert ctrl.receive_binary(struct.pack("<BBBHHff", BIN_WHEEL, 0, 0x03, 0, 0, float("nan"), 0.0)) is False

    # 0x05 / 0x06 key down/up + held-key release_all()
    code_a = b"KeyA"
    code_meta = b"MetaLeft"
    assert ctrl.receive_binary(struct.pack("<BBBB", BIN_KEY_DOWN, 0, 0, len(code_a)) + code_a) is True
    assert ctrl.receive_binary(struct.pack("<BBBB", BIN_KEY_DOWN, 8, 0, len(code_meta)) + code_meta) is True
    assert ctrl.receive_binary(struct.pack("<BBBB", BIN_KEY_UP, 0, 0, len(code_a)) + code_a) is True

    # JSON text injection + oversized drop
    assert ctrl.receive_json(json.dumps({"type": "text", "text": "Hello VaultOS"})) is True
    assert ctrl.receive_json("x" * 9000) is False

    # MetaLeft is still held; release_all() must emit its key-up cleanly
    released = ctrl.release_all()
    assert released == 1
    assert any(e.get("kind") == "key" and e.get("scan") == 0x5B and e.get("up") is True for e in events)
    assert any(e.get("kind") == "text" and e.get("text") == "Hello VaultOS" for e in events)


def test_tailremote_rest_rbac_clipboard_upload_qr_and_omnibar(tmp_path: Path):
    app = _make_app(tmp_path)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # ADMIN status includes displays, QR SVG, and engine metadata
        st = tc.get("/api/remote/status")
        assert st.status_code == 200
        sdata = st.json()
        assert len(sdata["displays"]) >= 1
        assert "<svg" in sdata["qr_svg"]
        assert sdata["connect_url"].endswith("/remote")

        # Spine status includes tailremote summary
        spine_st = tc.get("/api/spine/status")
        assert spine_st.status_code == 200
        assert spine_st.json()["tailremote"]["displays"] >= 1

        # Display modes endpoint
        disp_id = sdata["displays"][0]["id"]
        modes = tc.get(f"/api/remote/displays/{disp_id}/modes")
        assert modes.status_code == 200
        assert len(modes.json()["modes"]) >= 1

        # Clipboard push & pull
        cp_push = tc.post("/api/remote/clipboard", json={"text": "TailRemote synced clipboard"})
        assert cp_push.status_code == 200
        cp_pull = tc.get("/api/remote/clipboard")
        assert cp_pull.status_code == 200
        assert cp_pull.json()["text"] == "TailRemote synced clipboard"

        # Drag-and-drop file upload with path-traversal sanitization
        up = tc.post(
            "/api/remote/files/upload",
            files={"file": ("../../evil_note.txt", b"safe-payload", "text/plain")},
            data={"destination": "downloads"},
        )
        assert up.status_code == 201
        saved = up.json()["file"]
        assert saved["name"] == "evil_note.txt"
        assert Path(saved["path"]).read_bytes() == b"safe-payload"

        # Omnibar /remote command
        cmd = tc.post("/api/omnibar/command", json={"command": "/remote"})
        assert cmd.status_code == 200
        assert cmd.json()["status"] == "ok"
        assert cmd.json()["data"]["route"] == "/remote"

        # RBAC: MEMBER and PUBLIC_FUNNEL strictly blocked (403)
        m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "family@tailnet"}
        assert tc.get("/api/remote/status", headers=m_headers).status_code == 403
        assert tc.post("/api/remote/sessions", json={"fps": 15}, headers=m_headers).status_code == 403
        assert tc.get("/api/remote/clipboard", headers=m_headers).status_code == 403
        assert tc.post("/api/omnibar/command", json={"command": "/remote"}, headers=m_headers).status_code == 403

        funnel_headers = {"Tailscale-Funnel-Request": "1"}
        assert tc.get("/api/remote/status", headers=funnel_headers).status_code == 403


def test_tailremote_ws_stream_cswsh_and_view_only_enforcement(tmp_path: Path):
    recorded: list[dict] = []
    app = _make_app(tmp_path, recorded_events=recorded)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # Create session in View-Only mode
        cr = tc.post("/api/remote/sessions", json={"fps": 15, "mode": "maxxing", "view_only": True})
        assert cr.status_code == 201
        sid = cr.json()["session"]["session_id"]

        # Security: CSWSH untrusted Origin rejected (1008)
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(
                f"/api/remote/ws/{sid}",
                headers={"Origin": "https://evil.example.com"},
            ):
                pass

        # Security: MEMBER rejected on WebSocket (1008)
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(
                f"/api/remote/ws/{sid}",
                headers={"X-VaultOS-Dev-Role": "MEMBER"},
            ):
                pass

        # Live ADMIN WebSocket stream receives TR binary JPEG frame
        with tc.websocket_connect(f"/api/remote/ws/{sid}") as ws:
            frame = ws.receive_bytes()
            assert frame[:2] == b"TR"
            w, h, seq, _enc_ms = struct.unpack("<HHII", frame[2:14])
            assert w >= 2 and h >= 2 and seq == 1
            assert frame[14:16] == b"\xff\xd8"  # valid JPEG SOI marker

            ws.send_text("video-ready")

            # While view_only=True, binary input must NOT reach sink
            key_down = struct.pack("<BBBB", BIN_KEY_DOWN, 0, 0, 4) + b"KeyA"
            ws.send_bytes(key_down)
            ws.send_text(json.dumps({"type": "set-view-only", "view_only": False}))
            # Now interactive: key down reaches sink
            ws.send_bytes(key_down)
            # Request keyframe + receive next binary frame (skipping any JSON stats text frames)
            ws.send_text("request-keyframe")
            next_frame = b""
            for _ in range(5):
                raw_msg = ws.receive()
                if raw_msg.get("bytes"):
                    next_frame = raw_msg["bytes"]
                    break
            assert next_frame[:2] == b"TR"

        # Disconnecting WebSocket must automatically release held KeyA!
        assert any(e.get("kind") == "key" and e.get("scan") == 0x1E and e.get("up") is False for e in recorded)
        assert any(e.get("kind") == "key" and e.get("scan") == 0x1E and e.get("up") is True for e in recorded)

        # Update stream mode & switch display & delete session
        upd = tc.post(f"/api/remote/sessions/{sid}/stream", json={"mode": "data_saver", "fps": 10})
        assert upd.status_code == 200
        assert upd.json()["session"]["mode"] == "data_saver"

        disp_id = tc.get("/api/remote/status").json()["displays"][0]["id"]
        sw = tc.post(f"/api/remote/sessions/{sid}/display", json={"display_id": disp_id})
        assert sw.status_code == 200

        dl = tc.delete(f"/api/remote/sessions/{sid}")
        assert dl.status_code == 200
        assert dl.json()["closed"] is True


def test_tailremote_double_ws_attach_stale_eviction_and_smb_wal_fallback(tmp_path: Path, monkeypatch):
    import sqlite3
    import time
    from core.database import DatabaseManager

    app = _make_app(tmp_path)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # 1. Double WebSocket attach to an already-connected session must be rejected (1008)
        sid = tc.post("/api/remote/sessions", json={"fps": 15, "view_only": True}).json()["session"]["session_id"]
        with tc.websocket_connect(f"/api/remote/ws/{sid}") as ws1:
            _ = ws1.receive_bytes()
            with pytest.raises(WebSocketDisconnect):
                with tc.websocket_connect(f"/api/remote/ws/{sid}"):
                    pass

        # 2. Stale disconnected sessions older than TTL are pruned so max_sessions is never leaked
        sess = app.state.tailremote.get_session(sid)
        assert sess is not None and not sess.connected
        sess.last_activity_mono = time.monotonic() - 120.0
        assert app.state.tailremote.list_sessions() == []

    # 3. DatabaseManager gracefully falls back from WAL to DELETE on SMB OperationalError
    import asyncio
    import aiosqlite

    db_file = tmp_path / "smb_fallback.db"
    mgr = DatabaseManager(db_file)
    orig_connect = aiosqlite.connect

    class _WalFailConn:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, item):
            return getattr(self._inner, item)

        async def execute(self, sql, parameters=()):
            if "journal_mode = WAL" in sql:
                raise sqlite3.OperationalError("disk I/O error")
            return await self._inner.execute(sql, parameters)

    async def _fake_connect(path, *args, **kwargs):
        inner = await orig_connect(path, *args, **kwargs)
        return _WalFailConn(inner)

    monkeypatch.setattr(aiosqlite, "connect", _fake_connect)

    async def _verify_fallback():
        async with mgr.connect() as conn:
            row = await (await conn.execute("PRAGMA journal_mode;")).fetchone()
            assert str(row[0]).lower() == "delete"
        assert mgr._wal_unsupported is True

    asyncio.run(_verify_fallback())


def test_tailremote_same_device_detection_under_tailscale_proxy(tmp_path: Path):
    from unittest.mock import AsyncMock

    app = _make_app(tmp_path)
    app.state.config.tailscale.admin_logins = ["owner@tailnet.local"]

    async def fake_cli_json(*args: str, timeout: float = 2.0):
        if args[:2] == ("status", "--json"):
            return {
                "Self": {
                    "ID": "node-host",
                    "HostName": "HOST-SERVER",
                    "TailscaleIPs": ["100.114.37.6"],
                    "UserID": "u1",
                },
                "User": {"u1": {"LoginName": "owner@tailnet.local"}},
            }
        if args[:2] == ("whois", "--json") and len(args) >= 3 and args[2] == "100.107.251.51":
            return {
                "Node": {"StableID": "node-laptop", "ComputedName": "my-laptop", "Hostinfo": {"Hostname": "MY-LAPTOP"}},
                "UserProfile": {"LoginName": "owner@tailnet.local"},
            }
        return None

    app.state.whois_resolver._run_tailscale_cli_json = AsyncMock(side_effect=fake_cli_json)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # Direct loopback is the host itself
        local_st = tc.get("/api/remote/status")
        assert local_st.status_code == 200
        assert local_st.json()["same_device"] is True

        # Remote Tailnet peer proxied through tailscale serve (client IP is 127.0.0.1, XFF is peer IP)
        remote_st = tc.get("/api/remote/status", headers={"X-Forwarded-For": "100.107.251.51"})
        assert remote_st.status_code == 200
        assert remote_st.json()["same_device"] is False

        # Session owner_ip records the peer's Tailscale IP rather than loopback
        sess_res = tc.post(
            "/api/remote/sessions",
            headers={"X-Forwarded-For": "100.107.251.51"},
            json={"fps": 15, "view_only": False},
        )
        assert sess_res.status_code == 201
        sid = sess_res.json()["session"]["session_id"]
        sess = app.state.tailremote.get_session(sid)
        assert sess is not None
        assert sess.owner_ip == "100.107.251.51"
