from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel, Field

from core.tailscale_auth import (
    Identity,
    authenticate_websocket_admin,
    require_admin,
)
from modules.tailremote.capture import capture_display_jpeg, pack_frame_packet

router = APIRouter(prefix="/api/remote", tags=["tailremote"])

_MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class CreateSessionRequest(BaseModel):
    display_id: str | None = None
    fps: int = Field(default=30, ge=5, le=60)
    mode: Literal["maxxing", "data_saver"] = "maxxing"
    view_only: bool = True
    show_cursor: bool = True


class UpdateStreamRequest(BaseModel):
    fps: int | None = Field(default=None, ge=5, le=60)
    mode: Literal["maxxing", "data_saver"] | None = None
    view_only: bool | None = None
    show_cursor: bool | None = None


class SwitchDisplayRequest(BaseModel):
    display_id: str = Field(min_length=1, max_length=64)


class ClipboardPushRequest(BaseModel):
    text: str = Field(max_length=262_144)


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
async def get_remote_status(
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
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
async def refresh_remote_peers(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    peers = await svc.discover_peers(force=True)
    return {"peers": peers, "count": len(peers)}


@router.get("/displays/{display_id}/modes")
async def get_display_modes(
    display_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    try:
        modes = svc.list_display_modes(display_id)
        return {"display_id": display_id, "modes": modes}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions", status_code=201)
async def create_remote_session(
    body: CreateSessionRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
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
        )
        return {"session": session.to_dict()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/stats")
async def get_remote_session_stats(
    session_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    sess = svc.get_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Remote session not found.")
    return {"session": sess.to_dict()}


@router.post("/sessions/{session_id}/stream")
async def update_remote_stream(
    session_id: str,
    body: UpdateStreamRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    try:
        sess = svc.update_stream(
            session_id=session_id,
            fps=body.fps,
            mode=body.mode,
            view_only=body.view_only,
            show_cursor=body.show_cursor,
        )
        return {"session": sess.to_dict()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/display")
async def switch_remote_display(
    session_id: str,
    body: SwitchDisplayRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    try:
        sess = svc.switch_display(session_id=session_id, display_id=body.display_id)
        return {"session": sess.to_dict()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/sessions/{session_id}")
async def delete_remote_session(
    session_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    closed = await svc.close_session(session_id)
    if not closed:
        raise HTTPException(status_code=404, detail="Remote session not found.")
    return {"closed": True, "session_id": session_id}


@router.get("/clipboard")
async def pull_host_clipboard(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    return {"text": svc.get_host_clipboard()}


@router.post("/clipboard")
async def push_host_clipboard(
    body: ClipboardPushRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    try:
        await svc.set_host_clipboard(body.text)
        return {"ok": True, "chars": len(body.text)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/files/upload", status_code=201)
async def upload_remote_file(
    request: Request,
    file: UploadFile = File(...),
    destination: Literal["downloads", "desktop", "vault"] = Form(default="downloads"),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    buf = bytearray()
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded file exceeds 50 MB limit.")
    try:
        saved = await svc.save_dropped_file(
            filename=file.filename or "drop.bin",
            data=bytes(buf),
            destination=destination,
        )
        return {"file": saved}
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/wake")
async def wake_remote_peer(
    body: WakePeerRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.tailremote
    try:
        return await svc.wake_peer(body.target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.websocket("/ws/{session_id}")
async def remote_desktop_ws(websocket: WebSocket, session_id: str) -> None:
    identity = await authenticate_websocket_admin(websocket)
    svc = websocket.app.state.tailremote
    session = svc.get_session(session_id)
    if session is None or session.owner_node != identity.node_id:
        await websocket.close(code=1008, reason="Unknown or unauthorized TailRemote session.")
        return
    if session.connected:
        await websocket.close(code=1008, reason="TailRemote session is already connected.")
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
            # Skip static duplicate frames unless keyframe requested or 3s heartbeat elapsed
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
