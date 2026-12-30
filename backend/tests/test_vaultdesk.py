from __future__ import annotations

import json
from pathlib import Path
import struct

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from core.config import VaultOSConfig
from main import create_app
from modules.vaultdesk.capture import FRAME_HEADER_FMT, FRAME_HEADER_SIZE, FRAME_MAGIC, FRAME_VERSION
from modules.vaultdesk.input_win32 import (
    VD_OP_KEY_DOWN,
    VD_OP_KEY_UP,
    VD_OP_POINTER_DOWN,
    VD_OP_POINTER_MOVE,
    VD_OP_POINTER_UP,
    VD_OP_SCROLL,
    VD_PROTO_VERSION,
    DeskInputController,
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
            "database_filename": "vaultos_vaultdesk_test.db",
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
        vaultdesk={
            "enabled": True,
            "enable_input_injection": True,
            "default_fps": 15,
            "max_sessions": 3,
        },
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    if recorded_events is not None:
        app.state.vaultdesk._input_sink_factory = lambda: recorded_events.append
    return app


def test_vaultdesk_binary_input_protocol_scancodes_seq_and_release():
    events: list[dict] = []
    ctrl = DeskInputController(bounds=(0, 0, 1920, 1080), enabled=True, event_sink=events.append)

    # Scan code table fidelity (standard + E0 extended + reserved Pause)
    assert scan_code_for_dom("KeyA") == 0x1E
    assert scan_code_for_dom("Digit0") == 0x0B
    assert scan_code_for_dom("F12") == 0x58
    assert scan_code_for_dom("ArrowUp") == 0xC8
    assert scan_code_for_dom("MetaLeft") == 0xDB
    assert scan_code_for_dom("Pause") == 0x45
    assert scan_code_for_dom("UnknownKeyXYZ") == 0

    # Invalid protocol version must be rejected
    assert ctrl.receive_binary(struct.pack("<BBBHHI", 0x99, VD_OP_POINTER_MOVE, 0, 32768, 32768, 1)) is False
    assert ctrl.receive_binary(b"\x01") is False

    # 0x10 pointer move + monotonic sequence drop of stale out-of-order packets
    assert ctrl.receive_binary(struct.pack("<BBBHHI", VD_PROTO_VERSION, VD_OP_POINTER_MOVE, 0, 32768, 32768, 10)) is True
    assert ctrl.receive_binary(struct.pack("<BBBHHI", VD_PROTO_VERSION, VD_OP_POINTER_MOVE, 0, 1000, 1000, 9)) is False
    assert ctrl.receive_binary(struct.pack("<BBBHHI", VD_PROTO_VERSION, VD_OP_POINTER_MOVE, 0, 65535, 65535, 11)) is True

    # 0x11 / 0x12 pointer down/up
    assert ctrl.receive_binary(struct.pack("<BBBBHHI", VD_PROTO_VERSION, VD_OP_POINTER_DOWN, 0, 0, 16384, 16384, 12)) is True
    assert ctrl.receive_binary(struct.pack("<BBBBHHI", VD_PROTO_VERSION, VD_OP_POINTER_UP, 0, 0, 16384, 16384, 13)) is True

    # 0x13 scroll (finite check + clamping)
    assert ctrl.receive_binary(struct.pack("<BBBBHHff", VD_PROTO_VERSION, VD_OP_SCROLL, 0, 0x03, 32768, 32768, 120.0, -240.0)) is True
    assert ctrl.receive_binary(struct.pack("<BBBBHHff", VD_PROTO_VERSION, VD_OP_SCROLL, 0, 0x03, 0, 0, float("nan"), 0.0)) is False

    # 0x14 / 0x15 key down/up + held-key release_all()
    code_a = b"KeyA"
    code_meta = b"MetaLeft"
    assert ctrl.receive_binary(struct.pack("<BBBBB", VD_PROTO_VERSION, VD_OP_KEY_DOWN, 0, 0, len(code_a)) + code_a) is True
    assert ctrl.receive_binary(struct.pack("<BBBBB", VD_PROTO_VERSION, VD_OP_KEY_DOWN, 8, 0, len(code_meta)) + code_meta) is True
    assert ctrl.receive_binary(struct.pack("<BBBBB", VD_PROTO_VERSION, VD_OP_KEY_UP, 0, 0, len(code_a)) + code_a) is True

    # JSON text injection + oversized drop
    assert ctrl.receive_json(json.dumps({"type": "text", "text": "Hello VaultOS"})) is True
    assert ctrl.receive_json("x" * 9000) is False

    # MetaLeft is still held; release_all() must emit its key-up cleanly
    released = ctrl.release_all()
    assert released == 1
    assert any(e.get("kind") == "key" and e.get("scan") == 0x5B and e.get("up") is True for e in events)
    assert any(e.get("kind") == "text" and e.get("text") == "Hello VaultOS" for e in events)


def test_vaultdesk_rest_rbac_clipboard_upload_qr_and_omnibar(tmp_path: Path):
    app = _make_app(tmp_path)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # ADMIN status includes displays, QR SVG, and zero legacy peer probe fields
        st = tc.get("/api/desk/status")
        assert st.status_code == 200
        sdata = st.json()
        assert len(sdata["displays"]) >= 1
        assert "<svg" in sdata["qr_svg"]
        assert sdata["connect_url"].endswith("/desk")
        assert "native_peer_port" not in sdata
        for peer in sdata["peers"]:
            assert "native_online" not in peer
            assert "native_url" not in peer

        # Spine status includes vaultdesk summary
        spine_st = tc.get("/api/spine/status")
        assert spine_st.status_code == 200
        assert spine_st.json()["vaultdesk"]["displays"] >= 1

        # Display modes endpoint
        disp_id = sdata["displays"][0]["id"]
        modes = tc.get(f"/api/desk/displays/{disp_id}/modes")
        assert modes.status_code == 200
        assert len(modes.json()["modes"]) >= 1

        # Clipboard push & pull
        cp_push = tc.post("/api/desk/clipboard", json={"text": "VaultDesk synced clipboard"})
        assert cp_push.status_code == 200
        cp_pull = tc.get("/api/desk/clipboard")
        assert cp_pull.status_code == 200
        assert cp_pull.json()["text"] == "VaultDesk synced clipboard"

        # Drag-and-drop file upload with path-traversal sanitization
        up = tc.post(
            "/api/desk/files/upload",
            files={"file": ("../../evil_note.txt", b"safe-payload", "text/plain")},
            data={"destination": "downloads"},
        )
        assert up.status_code == 201
        saved = up.json()["file"]
        assert saved["name"] == "evil_note.txt"
        assert Path(saved["path"]).read_bytes() == b"safe-payload"

        # Omnibar /desk command
        cmd = tc.post("/api/omnibar/command", json={"command": "/desk"})
        assert cmd.status_code == 200
        assert cmd.json()["status"] == "ok"
        assert cmd.json()["data"]["route"] == "/desk"

        # RBAC: MEMBER is allowed on VaultDesk; PUBLIC_FUNNEL strictly blocked (403)
        m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "family@tailnet"}
        assert tc.get("/api/desk/status", headers=m_headers).status_code == 200
        m_sess = tc.post("/api/desk/sessions", json={"fps": 15}, headers=m_headers)
        assert m_sess.status_code == 201
        assert tc.delete(f"/api/desk/sessions/{m_sess.json()['session']['session_id']}", headers=m_headers).status_code == 200
        assert tc.get("/api/desk/clipboard", headers=m_headers).status_code == 200
        assert tc.post("/api/omnibar/command", json={"command": "/desk"}, headers=m_headers).status_code == 200

        funnel_headers = {"Tailscale-Funnel-Request": "1"}
        assert tc.get("/api/desk/status", headers=funnel_headers).status_code == 403
        assert tc.post("/api/desk/sessions", json={"fps": 15}, headers=funnel_headers).status_code == 403


def test_vaultdesk_ws_stream_cswsh_and_view_only_enforcement(tmp_path: Path):
    recorded: list[dict] = []
    app = _make_app(tmp_path, recorded_events=recorded)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # Create session in View-Only mode
        cr = tc.post("/api/desk/sessions", json={"fps": 15, "mode": "high_quality", "view_only": True})
        assert cr.status_code == 201
        sid = cr.json()["session"]["session_id"]

        # Security: CSWSH untrusted Origin rejected (1008)
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(
                f"/api/desk/ws/{sid}",
                headers={"Origin": "https://evil.example.com"},
            ):
                pass

        # Security: PUBLIC_FUNNEL rejected on WebSocket (1008)
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(
                f"/api/desk/ws/{sid}",
                headers={"Tailscale-Funnel-Request": "1"},
            ):
                pass

        # Live WebSocket stream receives 15-byte VaultDesk v1 binary JPEG frame
        with tc.websocket_connect(f"/api/desk/ws/{sid}") as ws:
            frame = ws.receive_bytes()
            assert FRAME_HEADER_SIZE == 15
            magic, ver, w, h, seq, _enc_ms = struct.unpack(FRAME_HEADER_FMT, frame[:FRAME_HEADER_SIZE])
            assert magic == FRAME_MAGIC
            assert ver == FRAME_VERSION
            assert w >= 2 and h >= 2 and seq == 1
            assert frame[FRAME_HEADER_SIZE : FRAME_HEADER_SIZE + 2] == b"\xff\xd8"  # valid JPEG SOI marker

            ws.send_text("video-ready")

            # While view_only=True, binary input must NOT reach sink
            key_down = struct.pack("<BBBBB", VD_PROTO_VERSION, VD_OP_KEY_DOWN, 0, 0, 4) + b"KeyA"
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
            assert next_frame[:2] == FRAME_MAGIC and next_frame[2] == FRAME_VERSION

        # Disconnecting WebSocket must automatically release held KeyA
        assert any(e.get("kind") == "key" and e.get("scan") == 0x1E and e.get("up") is False for e in recorded)
        assert any(e.get("kind") == "key" and e.get("scan") == 0x1E and e.get("up") is True for e in recorded)

        # Update stream mode & switch display & delete session
        upd = tc.post(f"/api/desk/sessions/{sid}/stream", json={"mode": "bandwidth_saver", "fps": 10})
        assert upd.status_code == 200
        assert upd.json()["session"]["mode"] == "bandwidth_saver"

        disp_id = tc.get("/api/desk/status").json()["displays"][0]["id"]
        sw = tc.post(f"/api/desk/sessions/{sid}/display", json={"display_id": disp_id})
        assert sw.status_code == 200

        dl = tc.delete(f"/api/desk/sessions/{sid}")
        assert dl.status_code == 200
        assert dl.json()["closed"] is True


def test_vaultdesk_double_ws_attach_stale_eviction_and_smb_wal_fallback(tmp_path: Path, monkeypatch):
    import sqlite3
    import time
    from core.database import DatabaseManager

    app = _make_app(tmp_path)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # 1. Double WebSocket attach to an already-connected session must be rejected (1008)
        sid = tc.post("/api/desk/sessions", json={"fps": 15, "view_only": True}).json()["session"]["session_id"]
        with tc.websocket_connect(f"/api/desk/ws/{sid}") as ws1:
            _ = ws1.receive_bytes()
            with pytest.raises(WebSocketDisconnect):
                with tc.websocket_connect(f"/api/desk/ws/{sid}"):
                    pass

        # 2. Stale disconnected sessions older than TTL are pruned so max_sessions is never leaked
        sess = app.state.vaultdesk.get_session(sid)
        assert sess is not None and not sess.connected
        sess.last_activity_mono = time.monotonic() - 120.0
        assert app.state.vaultdesk.list_sessions() == []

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


def test_vaultdesk_same_device_detection_under_tailscale_proxy(tmp_path: Path):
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
        local_st = tc.get("/api/desk/status")
        assert local_st.status_code == 200
        assert local_st.json()["same_device"] is True

        # Remote Tailnet peer proxied through tailscale serve (client IP is 127.0.0.1, XFF is peer IP)
        remote_st = tc.get("/api/desk/status", headers={"X-Forwarded-For": "100.107.251.51"})
        assert remote_st.status_code == 200
        assert remote_st.json()["same_device"] is False

        # Session owner_ip records the peer's Tailscale IP rather than loopback
        sess_res = tc.post(
            "/api/desk/sessions",
            headers={"X-Forwarded-For": "100.107.251.51"},
            json={"fps": 15, "view_only": False},
        )
        assert sess_res.status_code == 201
        sid = sess_res.json()["session"]["session_id"]
        sess = app.state.vaultdesk.get_session(sid)
        assert sess is not None
        assert sess.owner_ip == "100.107.251.51"


def test_vaultdesk_remote_agent_relay_stream_input_clipboard_and_upload(tmp_path: Path):
    import base64
    import threading
    from modules.vaultdesk.capture import pack_frame_packet

    app = _make_app(tmp_path)
    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        # 1. Agent script & installer endpoints (Tailnet ADMIN + MEMBER allowed; Funnel blocked)
        m_headers = {"X-VaultOS-Dev-Role": "MEMBER", "X-VaultOS-Dev-User": "family@tailnet"}
        funnel_headers = {"Tailscale-Funnel-Request": "1"}
        assert tc.get("/api/desk/agent-script", headers=m_headers).status_code == 200
        assert tc.get("/api/desk/agent-install.ps1", headers=m_headers).status_code == 200
        assert tc.get("/api/desk/agent-script", headers=funnel_headers).status_code == 403
        assert tc.get("/api/desk/agent-install.ps1", headers=funnel_headers).status_code == 403

        script_res = tc.get("/api/desk/agent-script")
        assert script_res.status_code == 200
        assert "VaultOSDeskHost" in script_res.text
        assert "__VAULTOS_BASE_URL__" not in script_res.text

        inst_res = tc.get("/api/desk/agent-install.ps1")
        assert inst_res.status_code == 200
        assert "VaultOS-VaultDeskHost" in inst_res.text
        assert "Register-ScheduledTask" not in inst_res.text

        # 2. PUBLIC_FUNNEL cannot register as a remote host agent
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect("/api/desk/agent/ws", headers=funnel_headers):
                pass

        # 3. Connect simulated remote Windows host agent (rids-minipc)
        with tc.websocket_connect("/api/desk/agent/ws") as agent_ws:
            agent_ws.send_text(
                json.dumps(
                    {
                        "type": "hello",
                        "hostname": "rids-minipc",
                        "node_id": "rids-minipc",
                        "os": "windows",
                        "displays": [
                            {
                                "id": "DISPLAY1",
                                "name": "MiniPC Primary (1920x1080)",
                                "is_primary": True,
                                "left": 0,
                                "top": 0,
                                "right": 1920,
                                "bottom": 1080,
                                "pixel_width": 1920,
                                "pixel_height": 1080,
                                "refresh_hz": 60,
                            }
                        ],
                    }
                )
            )
            reg = json.loads(agent_ws.receive_text())
            assert reg["type"] == "registered"
            assert reg["agent_id"] == "agent:rids-minipc"

            # Status lists both local host and rids-minipc
            st = tc.get("/api/desk/status").json()
            host_ids = [h["id"] for h in st["hosts"]]
            assert "local" in host_ids
            assert "agent:rids-minipc" in host_ids

            # Create session targeting rids-minipc
            cr = tc.post(
                "/api/desk/sessions",
                json={"host_id": "agent:rids-minipc", "display_id": "DISPLAY1", "fps": 20, "view_only": False},
            )
            assert cr.status_code == 201
            sid = cr.json()["session"]["session_id"]
            assert cr.json()["session"]["host_id"] == "agent:rids-minipc"

            # Viewer connects -> agent gets start-stream -> relays VD v1 frame -> relays binary key input
            with tc.websocket_connect(f"/api/desk/ws/{sid}") as viewer_ws:
                start_msg = json.loads(agent_ws.receive_text())
                assert start_msg["type"] == "start-stream"
                assert start_msg["display_id"] == "DISPLAY1"

                fake_jpeg = b"\xff\xd8\xff\xe0TESTJPEG\xff\xd9"
                pkt = pack_frame_packet(1280, 720, 1, 14, fake_jpeg)
                agent_ws.send_bytes(pkt)

                relayed_frame = viewer_ws.receive_bytes()
                assert relayed_frame == pkt

                viewer_ws.send_text("video-ready")
                vr = json.loads(agent_ws.receive_text())
                assert vr["type"] == "video-ready"

                key_down = struct.pack("<BBBBB", VD_PROTO_VERSION, VD_OP_KEY_DOWN, 0, 0, 4) + b"KeyA"
                viewer_ws.send_bytes(key_down)
                relayed_input = agent_ws.receive_bytes()
                assert relayed_input == key_down

            # Viewer disconnect triggers stop-stream + release-all on agent
            stop_msgs = [json.loads(agent_ws.receive_text())["type"] for _ in range(2)]
            assert "stop-stream" in stop_msgs
            assert "release-all" in stop_msgs

            # 4. RPC relay: clipboard get/set + file drop
            rpc_seen: list[str] = []

            def _agent_rpc_responder() -> None:
                for _ in range(3):
                    req = json.loads(agent_ws.receive_text())
                    assert req["type"] == "rpc"
                    action = req["action"]
                    rpc_seen.append(action)
                    if action == "clipboard-get":
                        agent_ws.send_text(
                            json.dumps({"type": "rpc-result", "id": req["id"], "ok": True, "data": {"text": "from-minipc"}})
                        )
                    elif action == "clipboard-set":
                        assert req["text"] == "hello-minipc"
                        agent_ws.send_text(
                            json.dumps({"type": "rpc-result", "id": req["id"], "ok": True, "data": {"ok": True}})
                        )
                    elif action == "file-drop":
                        assert base64.b64decode(req["data_b64"]) == b"relayed-bytes"
                        agent_ws.send_text(
                            json.dumps(
                                {
                                    "type": "rpc-result",
                                    "id": req["id"],
                                    "ok": True,
                                    "data": {
                                        "name": req["filename"],
                                        "destination": req["destination"],
                                        "path": f"C:\\Users\\MiniPC\\Downloads\\{req['filename']}",
                                        "size_bytes": 13,
                                    },
                                }
                            )
                        )

            t = threading.Thread(target=_agent_rpc_responder, daemon=True)
            t.start()
            cp_get = tc.get("/api/desk/clipboard", params={"host_id": "agent:rids-minipc"})
            assert cp_get.status_code == 200
            assert cp_get.json()["text"] == "from-minipc"

            cp_set = tc.post("/api/desk/clipboard", json={"text": "hello-minipc", "host_id": "agent:rids-minipc"})
            assert cp_set.status_code == 200

            up = tc.post(
                "/api/desk/files/upload",
                files={"file": ("note.txt", b"relayed-bytes", "text/plain")},
                data={"destination": "downloads", "host_id": "agent:rids-minipc"},
            )
            assert up.status_code == 201
            assert up.json()["file"]["name"] == "note.txt"
            t.join(timeout=5.0)
            assert rpc_seen == ["clipboard-get", "clipboard-set", "file-drop"]

        # 5. Agent disconnected -> removed from hosts[]
        st_after = tc.get("/api/desk/status").json()
        assert [h["id"] for h in st_after["hosts"]] == ["local"]


def test_vaultdesk_session0_windisc_auto_bridges_to_local_interactive_agent(tmp_path: Path, monkeypatch):
    import socket
    from modules.vaultdesk.capture import pack_frame_packet
    from modules.vaultdesk.displays import DisplayInfo

    app = _make_app(tmp_path)
    windisc = DisplayInfo(
        id="WinDisc",
        name="Display 1 (WinDisc) [Primary]",
        left=0,
        top=0,
        right=1024,
        bottom=768,
        width=1024,
        height=768,
        pixel_width=1024,
        pixel_height=768,
        refresh_rate=60,
        dpi=96,
        primary=True,
        is_virtual=False,
    )
    monkeypatch.setattr(app.state.vaultdesk, "list_displays", lambda: [windisc])
    local_hostname = socket.gethostname()

    with TestClient(app) as tc:
        assert tc.portal is not None
        tc.portal.call(app.state.lan_radar.stop)

        with tc.websocket_connect("/api/desk/agent/ws") as agent_ws:
            agent_ws.send_text(
                json.dumps(
                    {
                        "type": "hello",
                        "hostname": local_hostname,
                        "node_id": local_hostname.lower(),
                        "os": "windows",
                        "displays": [
                            {
                                "id": "DISPLAY1",
                                "name": "Primary (1366x768)",
                                "is_primary": True,
                                "left": 0,
                                "top": 0,
                                "right": 1366,
                                "bottom": 768,
                                "pixel_width": 1366,
                                "pixel_height": 768,
                                "refresh_hz": 60,
                            }
                        ],
                    }
                )
            )
            reg = json.loads(agent_ws.receive_text())
            assert reg["type"] == "registered"

            st = tc.get("/api/desk/status").json()
            assert st["displays"][0]["id"] == "DISPLAY1"
            assert st["displays"][0]["pixel_width"] == 1366
            assert len(st["hosts"]) == 1
            assert st["hosts"][0]["id"] == "local"
            assert st["hosts"][0]["displays"][0]["id"] == "DISPLAY1"

            cr = tc.post(
                "/api/desk/sessions",
                json={"host_id": "local", "display_id": "DISPLAY1", "fps": 15, "view_only": False},
            )
            assert cr.status_code == 201
            sid = cr.json()["session"]["session_id"]

            with tc.websocket_connect(f"/api/desk/ws/{sid}") as viewer_ws:
                start_msg = json.loads(agent_ws.receive_text())
                assert start_msg["type"] == "start-stream"
                assert start_msg["display_id"] == "DISPLAY1"

                pkt = pack_frame_packet(1366, 768, 1, 18, b"\xff\xd8\xff\xe0REAL\xff\xd9")
                agent_ws.send_bytes(pkt)
                assert viewer_ws.receive_bytes() == pkt

                key_down = struct.pack("<BBBBB", VD_PROTO_VERSION, VD_OP_KEY_DOWN, 0, 0, 4) + b"KeyA"
                viewer_ws.send_bytes(key_down)
                assert agent_ws.receive_bytes() == key_down
