from __future__ import annotations

import asyncio
import json
from pathlib import Path
import struct
import time
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from core.tailscale_auth import (
    Identity,
    authenticate_websocket_tailnet,
    require_tailnet,
)
from modules.vaultdesk.capture import (
    FRAME_HEADER_FMT,
    FRAME_HEADER_SIZE,
    FRAME_MAGIC,
    FRAME_VERSION,
    capture_display_jpeg,
    pack_frame_packet,
)

router = APIRouter(prefix="/api/desk", tags=["vaultdesk"])

_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_AGENT_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "vaultdesk_host_agent.ps1"


class CreateSessionRequest(BaseModel):
    host_id: str = Field(default="local", min_length=1, max_length=128)
    display_id: str | None = None
    fps: int = Field(default=30, ge=5, le=60)
    mode: Literal["high_quality", "bandwidth_saver"] = "high_quality"
    view_only: bool = True
    show_cursor: bool = True


class UpdateStreamRequest(BaseModel):
    fps: int | None = Field(default=None, ge=5, le=60)
    mode: Literal["high_quality", "bandwidth_saver"] | None = None
    view_only: bool | None = None
    show_cursor: bool | None = None


class SwitchDisplayRequest(BaseModel):
    display_id: str = Field(min_length=1, max_length=64)


class ClipboardPushRequest(BaseModel):
    text: str = Field(max_length=262_144)
    host_id: str = Field(default="local", min_length=1, max_length=128)


class WakePeerRequest(BaseModel):
    target: str = Field(min_length=1, max_length=120)


def _resolve_base_url(request: Request) -> str:
    host_hdr = request.headers.get("host", "").strip()
    fwd_proto = request.headers.get("x-forwarded-proto", "").strip().lower()
    if host_hdr:
        scheme = "https" if (fwd_proto == "https" or ".ts.net" in host_hdr.lower()) else request.url.scheme
        return f"{scheme}://{host_hdr}"
    return str(request.base_url).rstrip("/")


@router.get("/status")
async def get_desk_status(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    resolver = getattr(request.app.state, "whois_resolver", None)
    self_node = await resolver.get_local_self_node() if resolver is not None else None
    is_same = identity.source in {
        "dev_loopback",
        "tailscale_status_self",
        "loopback_fallback",
        "dev_role_override",
    } or (
        self_node is not None
        and (
            (bool(self_node.get("node_id")) and identity.node_id == self_node.get("node_id"))
            or (bool(self_node.get("tailscale_ip")) and identity.tailscale_ip == self_node.get("tailscale_ip"))
        )
    )
    return await svc.get_status(base_url=_resolve_base_url(request), is_same_device=is_same)


@router.post("/peers/refresh")
async def refresh_desk_peers(
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    raw_peers = await svc.discover_peers(force=True)
    peers = svc._enrich_peers_with_agents(raw_peers)
    return {"peers": peers, "count": len(peers)}


@router.get("/agent-script", response_class=PlainTextResponse)
async def get_desk_agent_script(
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> PlainTextResponse:
    if not _AGENT_SCRIPT_PATH.exists():
        raise HTTPException(status_code=404, detail="VaultDesk host agent script not found on server.")
    base_url = _resolve_base_url(request).rstrip("/")
    content = _AGENT_SCRIPT_PATH.read_text(encoding="utf-8").replace("__VAULTOS_BASE_URL__", base_url)
    return PlainTextResponse(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="vaultdesk_host_agent.ps1"'},
    )


@router.get("/agent-install.ps1", response_class=PlainTextResponse)
async def get_desk_agent_installer(
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> PlainTextResponse:
    base_url = _resolve_base_url(request).rstrip("/")
    script_url = f"{base_url}/api/desk/agent-script"
    installer = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$VaultUrl = '{base_url}'\n"
        f"$ScriptUrl = '{script_url}'\n"
        "$InstallDir = Join-Path $env:LOCALAPPDATA 'VaultOS'\n"
        "New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null\n"
        "$AgentPath = Join-Path $InstallDir 'vaultdesk_host_agent.ps1'\n"
        "Write-Host '[VaultOS] Downloading VaultDesk Host Agent from' $ScriptUrl\n"
        "Invoke-RestMethod -Uri $ScriptUrl -OutFile $AgentPath\n"
        "$VbsPath = Join-Path $InstallDir 'launch_vaultdesk_host.vbs'\n"
        "$PsCmd = \"powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `\"$AgentPath`\" -VaultOSUrl `\"$VaultUrl`\"\"\n"
        "$VbsBody = 'CreateObject(\"WScript.Shell\").Run \"' + $PsCmd.Replace('\"', '\"\"') + '\", 0, False'\n"
        "Set-Content -Path $VbsPath -Value $VbsBody -Encoding ASCII\n"
        "$RunKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'\n"
        "Set-ItemProperty -Path $RunKey -Name 'VaultOS-VaultDeskHost' -Value \"wscript.exe `\"$VbsPath`\"\"\n"
        "try {\n"
        "  Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*vaultdesk_host_agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\n"
        "} catch {}\n"
        "Start-Process -FilePath 'wscript.exe' -ArgumentList \"`\"$VbsPath`\"\"\n"
        "Write-Host \"[VaultOS] VaultDesk Host Agent installed (no admin required) & running on $env:COMPUTERNAME!\"\n"
        "Write-Host \"[VaultOS] Open $VaultUrl/desk on any device to view & control $env:COMPUTERNAME.\"\n"
    )
    return PlainTextResponse(content=installer, media_type="text/plain; charset=utf-8")


@router.get("/displays/{display_id}/modes")
async def get_display_modes(
    display_id: str,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    try:
        modes = svc.list_display_modes(display_id)
        return {"display_id": display_id, "modes": modes}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions", status_code=201)
async def create_desk_session(
    body: CreateSessionRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    client_ip = request.client.host if request.client else "127.0.0.1"
    try:
        session = await svc.create_session(
            owner_node=identity.node_id,
            owner_ip=identity.tailscale_ip or client_ip,
            display_id=body.display_id,
            fps=body.fps,
            mode=body.mode,
            view_only=body.view_only,
            show_cursor=body.show_cursor,
            host_id=body.host_id,
        )
        return {"session": session.to_dict()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/stats")
async def get_desk_session_stats(
    session_id: str,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    sess = svc.get_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="VaultDesk session not found.")
    return {"session": sess.to_dict()}


@router.post("/sessions/{session_id}/stream")
async def update_desk_stream(
    session_id: str,
    body: UpdateStreamRequest,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    try:
        sess = svc.update_stream(
            session_id=session_id,
            fps=body.fps,
            mode=body.mode,
            view_only=body.view_only,
            show_cursor=body.show_cursor,
        )
        if sess.host_id != "local":
            agent = svc.get_agent(sess.host_id)
            if agent is not None and agent.active_session_id == session_id:
                max_w, max_h, quality, eff_fps = svc.stream_params_for(sess)
                await svc.send_agent_json(
                    agent,
                    {
                        "type": "update-stream",
                        "session_id": session_id,
                        "fps": eff_fps,
                        "max_w": max_w,
                        "max_h": max_h,
                        "quality": quality,
                        "mode": sess.mode,
                        "view_only": sess.view_only,
                        "show_cursor": sess.show_cursor,
                    },
                )
        return {"session": sess.to_dict()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/display")
async def switch_desk_display(
    session_id: str,
    body: SwitchDisplayRequest,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    try:
        sess = svc.switch_display(session_id=session_id, display_id=body.display_id)
        if sess.host_id != "local":
            agent = svc.get_agent(sess.host_id)
            if agent is not None and agent.active_session_id == session_id:
                await svc.send_agent_json(
                    agent,
                    {
                        "type": "switch-display",
                        "session_id": session_id,
                        "display_id": sess.display.id,
                    },
                )
        return {"session": sess.to_dict()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/sessions/{session_id}")
async def delete_desk_session(
    session_id: str,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    closed = await svc.close_session(session_id)
    if not closed:
        raise HTTPException(status_code=404, detail="VaultDesk session not found.")
    return {"closed": True, "session_id": session_id}


@router.get("/clipboard")
async def pull_host_clipboard(
    request: Request,
    host_id: str = Query(default="local", min_length=1, max_length=128),
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    try:
        text = await svc.get_clipboard(host_id=host_id)
        return {"text": text}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/clipboard")
async def push_host_clipboard(
    body: ClipboardPushRequest,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    try:
        await svc.set_clipboard(body.text, host_id=body.host_id)
        return {"ok": True, "chars": len(body.text)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/files/upload", status_code=201)
async def upload_desk_file(
    request: Request,
    file: UploadFile = File(...),
    destination: Literal["downloads", "desktop", "vault"] = Form(default="downloads"),
    host_id: str = Form(default="local"),
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    buf = bytearray()
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded file exceeds 50 MB limit.")
    try:
        saved = await svc.drop_file(
            filename=file.filename or "drop.bin",
            data=bytes(buf),
            destination=destination,
            host_id=host_id,
        )
        return {"file": saved}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/wake")
async def wake_desk_peer(
    body: WakePeerRequest,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.vaultdesk
    try:
        return await svc.wake_peer(body.target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.websocket("/agent/ws")
async def desk_host_agent_ws(websocket: WebSocket) -> None:
    identity = await authenticate_websocket_tailnet(websocket)
    svc = websocket.app.state.vaultdesk
    await websocket.accept()

    agent = None
    fps_window_start = time.monotonic()
    fps_window_frames = 0
    try:
        raw_hello = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
        hello = json.loads(raw_hello)
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            await websocket.close(code=1008, reason="Expected hello registration message.")
            return

        hostname = str(hello.get("hostname") or identity.node_id or "remote-pc").strip()[:64]
        node_key = str(hello.get("node_id") or identity.node_id or hostname).strip()[:64]
        os_name = str(hello.get("os") or "windows").strip()[:32]
        displays_raw = hello.get("displays") if isinstance(hello.get("displays"), list) else []
        agent = svc.register_agent(
            node_id=node_key,
            hostname=hostname,
            tailscale_ip=identity.tailscale_ip or "",
            os_name=os_name,
            displays_raw=displays_raw,
            ws=websocket,
        )
        await svc.send_agent_json(
            agent,
            {"type": "registered", "agent_id": agent.agent_id, "hostname": agent.hostname},
        )

        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break
            now = time.monotonic()
            agent.last_seen_mono = now

            raw_bytes = msg.get("bytes")
            if raw_bytes is not None:
                if (
                    len(raw_bytes) >= FRAME_HEADER_SIZE
                    and raw_bytes[:2] == FRAME_MAGIC
                    and raw_bytes[2] == FRAME_VERSION
                ):
                    viewer_ws = agent.active_viewer_ws
                    sid = agent.active_session_id
                    if viewer_ws is not None and sid:
                        sess = svc.get_session(sid)
                        if sess is not None and sess.connected:
                            _, _ver, fw, fh, _seq, enc_ms = struct.unpack(
                                FRAME_HEADER_FMT, raw_bytes[:FRAME_HEADER_SIZE]
                            )
                            sess.last_activity_mono = now
                            sess.frames_encoded += 1
                            sess.bytes_sent += len(raw_bytes)
                            sess.width = fw
                            sess.height = fh
                            sess.avg_encode_ms = (
                                float(enc_ms)
                                if sess.frames_encoded == 1
                                else (sess.avg_encode_ms * 0.8 + float(enc_ms) * 0.2)
                            )
                            fps_window_frames += 1
                            if now - fps_window_start >= 1.0:
                                sess.capture_fps = fps_window_frames / (now - fps_window_start)
                                fps_window_start = now
                                fps_window_frames = 0
                            try:
                                await viewer_ws.send_bytes(raw_bytes)
                            except Exception:
                                agent.active_viewer_ws = None
                continue

            raw_text = msg.get("text")
            if not raw_text:
                continue
            try:
                obj = json.loads(raw_text)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            mtype = obj.get("type")
            if mtype == "ping":
                await svc.send_agent_json(agent, {"type": "pong"})
            elif mtype == "rpc-result":
                rpc_id = str(obj.get("id") or "")
                svc.resolve_agent_rpc(
                    agent,
                    rpc_id=rpc_id,
                    ok=bool(obj.get("ok", False)),
                    data=obj.get("data") if isinstance(obj.get("data"), dict) else {},
                    error=str(obj.get("error") or "") or None,
                )
            elif mtype == "displays-updated":
                dlist = obj.get("displays")
                if isinstance(dlist, list):
                    svc.update_agent_displays(agent, dlist)
            elif mtype == "display-changed":
                viewer_ws = agent.active_viewer_ws
                if viewer_ws is not None:
                    try:
                        await viewer_ws.send_text(raw_text)
                    except Exception:
                        agent.active_viewer_ws = None
    except (WebSocketDisconnect, asyncio.TimeoutError, json.JSONDecodeError):
        pass
    finally:
        if agent is not None:
            svc.unregister_agent(agent.agent_id, ws=websocket)


@router.websocket("/ws/{session_id}")
async def vaultdesk_ws(websocket: WebSocket, session_id: str) -> None:
    identity = await authenticate_websocket_tailnet(websocket)
    svc = websocket.app.state.vaultdesk
    session = svc.get_session(session_id)
    if session is None or session.owner_node != identity.node_id:
        await websocket.close(code=1008, reason="Unknown or unauthorized VaultDesk session.")
        return
    if session.connected:
        await websocket.close(code=1008, reason="VaultDesk session is already connected.")
        return

    if session.host_id != "local":
        agent = svc.get_agent(session.host_id)
        if agent is None:
            await websocket.close(code=1008, reason="Remote host agent is offline.")
            return
        await websocket.accept()
        session.connected = True
        session.last_activity_mono = time.monotonic()
        agent.active_session_id = session_id
        agent.active_viewer_ws = websocket

        max_w, max_h, quality, eff_fps = svc.stream_params_for(session)
        await svc.send_agent_json(
            agent,
            {
                "type": "start-stream",
                "session_id": session_id,
                "display_id": session.display.id,
                "fps": eff_fps,
                "max_w": max_w,
                "max_h": max_h,
                "quality": quality,
                "mode": session.mode,
                "show_cursor": session.show_cursor,
                "view_only": session.view_only,
            },
        )

        stop_relay = asyncio.Event()

        async def _stats_pusher() -> None:
            while not stop_relay.is_set() and session.connected:
                await asyncio.sleep(1.0)
                if stop_relay.is_set() or not session.connected:
                    break
                if svc.get_agent(session.host_id) is not agent:
                    try:
                        await websocket.close(code=1011, reason="Remote host agent disconnected.")
                    except Exception:
                        pass
                    break
                try:
                    await websocket.send_text(json.dumps({"type": "stats", "session": session.to_dict()}))
                except Exception:
                    break

        stats_task = asyncio.create_task(_stats_pusher())
        try:
            while True:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                session.last_activity_mono = time.monotonic()
                if svc.get_agent(session.host_id) is not agent:
                    break
                raw_bytes = msg.get("bytes")
                if raw_bytes is not None:
                    if not session.view_only:
                        await svc.send_agent_bytes(agent, raw_bytes)
                    continue
                raw_text = msg.get("text")
                if raw_text is None:
                    continue
                if raw_text in {"video-ready", "request-keyframe"}:
                    await svc.send_agent_json(agent, {"type": raw_text})
                    continue
                if raw_text.startswith("{"):
                    try:
                        obj = json.loads(raw_text)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    mtype = obj.get("type")
                    if mtype == "release-all":
                        await svc.send_agent_json(agent, {"type": "release-all"})
                    elif mtype == "set-view-only":
                        vo = bool(obj.get("view_only", True))
                        session.view_only = vo
                        await svc.send_agent_json(agent, {"type": "set-view-only", "view_only": vo})
                    elif not session.view_only:
                        await svc.send_agent_json(agent, obj)
        except WebSocketDisconnect:
            pass
        finally:
            stop_relay.set()
            session.connected = False
            session.last_activity_mono = time.monotonic()
            stats_task.cancel()
            try:
                await stats_task
            except asyncio.CancelledError:
                pass
            if agent.active_session_id == session_id:
                agent.active_session_id = None
                agent.active_viewer_ws = None
                await svc.send_agent_json(agent, {"type": "stop-stream", "session_id": session_id})
                await svc.send_agent_json(agent, {"type": "release-all"})
        return

    await websocket.accept()
    session.connected = True
    session.last_activity_mono = time.monotonic()
    max_in_flight = 2
    in_flight = 0
    credit_ready = asyncio.Event()
    credit_ready.set()
    stop_event = asyncio.Event()

    async def _producer() -> None:
        nonlocal in_flight
        seq = 0
        last_digest = ""
        last_sent_at = 0.0
        fps_window_start = time.monotonic()
        fps_window_frames = 0
        stats_tick = 0.0

        while not stop_event.is_set() and session.connected:
            if in_flight >= max_in_flight:
                try:
                    await asyncio.wait_for(credit_ready.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue

            if stop_event.is_set() or not session.connected:
                break

            if session.display_changed_event.is_set():
                session.display_changed_event.clear()
                last_digest = ""
                try:
                    await websocket.send_text(
                        json.dumps({"type": "display-changed", "display": session.display.to_dict()})
                    )
                except Exception:
                    break

            max_w, max_h, quality, eff_fps = svc.stream_params_for(session)
            frame_interval = 1.0 / max(1, eff_fps)
            t0 = time.monotonic()

            jpeg_bytes, fw, fh, digest, encode_ms = await asyncio.to_thread(
                capture_display_jpeg,
                session.display,
                max_w,
                max_h,
                quality,
                session.show_cursor,
            )

            force_key = session.keyframe_event.is_set()
            if force_key:
                session.keyframe_event.clear()

            now = time.monotonic()
            if not force_key and digest == last_digest and (now - last_sent_at) < 3.0:
                await asyncio.sleep(min(0.05, frame_interval))
                continue

            seq = (seq + 1) & 0xFFFFFFFF
            packet = pack_frame_packet(fw, fh, seq, int(round(encode_ms)), jpeg_bytes)
            try:
                await websocket.send_bytes(packet)
            except Exception:
                break

            in_flight += 1
            if in_flight >= max_in_flight:
                credit_ready.clear()

            last_digest = digest
            last_sent_at = now
            session.last_activity_mono = now
            session.frames_encoded += 1
            session.bytes_sent += len(packet)
            session.width = fw
            session.height = fh
            session.avg_encode_ms = (
                encode_ms if session.frames_encoded == 1 else (session.avg_encode_ms * 0.8 + encode_ms * 0.2)
            )
            fps_window_frames += 1
            if now - fps_window_start >= 1.0:
                session.capture_fps = fps_window_frames / (now - fps_window_start)
                fps_window_start = now
                fps_window_frames = 0

            if now - stats_tick >= 1.0:
                stats_tick = now
                try:
                    await websocket.send_text(json.dumps({"type": "stats", "session": session.to_dict()}))
                except Exception:
                    break

            elapsed = time.monotonic() - t0
            sleep_for = frame_interval - elapsed
            if sleep_for > 0.002:
                await asyncio.sleep(sleep_for)

    producer_task = asyncio.create_task(_producer())
    try:
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break
            session.last_activity_mono = time.monotonic()
            raw_bytes = msg.get("bytes")
            if raw_bytes is not None:
                if not session.view_only:
                    session.input_ctrl.receive_binary(raw_bytes)
                continue
            raw_text = msg.get("text")
            if raw_text is None:
                continue
            if raw_text == "video-ready":
                if in_flight > 0:
                    in_flight -= 1
                if in_flight < max_in_flight:
                    credit_ready.set()
                continue
            if raw_text == "request-keyframe":
                session.keyframe_event.set()
                continue
            if raw_text.startswith("{"):
                try:
                    obj = json.loads(raw_text)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                mtype = obj.get("type")
                if mtype == "release-all":
                    session.input_ctrl.release_all()
                elif mtype == "set-view-only":
                    vo = bool(obj.get("view_only", True))
                    if vo and not session.view_only:
                        session.input_ctrl.release_all()
                    session.view_only = vo
                elif not session.view_only:
                    session.input_ctrl.receive_json(raw_text)
    except WebSocketDisconnect:
        pass
    finally:
        stop_event.set()
        session.connected = False
        session.last_activity_mono = time.monotonic()
        credit_ready.set()
        producer_task.cancel()
        try:
            await producer_task
        except asyncio.CancelledError:
            pass
        session.input_ctrl.release_all()
