from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin, require_tailnet
from modules.clipdrop.service import _UNSET

router = APIRouter(prefix="/api/clipdrop", tags=["clipdrop"])

_XSS_ATTACH_EXTS = {".html", ".htm", ".svg", ".js", ".mjs", ".xml"}


class TextDropRequest(BaseModel):
    clip_type: Literal["AUTO", "TEXT", "CODE", "URL", "OTP"] = "AUTO"
    title: str | None = Field(default=None, max_length=160)
    text_content: str = Field(min_length=1, max_length=100_000)
    auto_pipeline: bool = False
    ttl_seconds: int | None = Field(default=None, ge=0, le=604800)
    pinned: bool = False


class UpdateClipRequest(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    pinned: bool | None = None
    ttl_seconds: int | None = Field(default=None, ge=0, le=604800)
    clear_expiry: bool = False


class ClipboardHistoryRequest(BaseModel):
    text_content: str = Field(min_length=1, max_length=100_000)
    title: str | None = Field(default=None, max_length=160)


@router.get("/stream")
async def stream_clipdrop_events(
    request: Request,
    identity: Identity = Depends(require_tailnet),
):
    svc = request.app.state.clipdrop
    try:
        sub_entry = svc.subscribe_sse(identity.role)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    q, _ = sub_entry

    async def _event_gen():
        try:
            yield f"event: connected\ndata: {json.dumps({'status': 'connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=25.0)
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            svc.unsubscribe_sse(sub_entry)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/feed")
async def get_clipdrop_feed(
    request: Request,
    type: str = Query(default="all"),
    q: str = Query(default="", max_length=200),
    pinned: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    items = await svc.list_feed(
        filter_type=type,
        role=identity.role,
        limit=limit,
        search_query=q,
        pinned_only=pinned,
    )
    bridge = await svc.get_bridge_status(role=identity.role)
    redacted = [svc.redact_clip_for_role(item, identity.role) for item in items]
    return {"clips": redacted, "count": len(redacted), "bridge": bridge}


@router.get("/latest")
async def get_latest_clip(
    request: Request,
    type: str = Query(default="all"),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    clip = await svc.get_latest(role=identity.role, filter_type=type)
    if not clip:
        raise HTTPException(status_code=404, detail="No clips available.")
    return {"clip": svc.redact_clip_for_role(clip, identity.role)}


@router.post("/drop", status_code=201)
async def drop_text_clip(
    body: TextDropRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    try:
        clip = await svc.create_text_clip(
            clip_type=body.clip_type,
            text_content=body.text_content,
            source_node=identity.node_id,
            title=body.title,
            is_clipboard_auto=False,
            auto_pipeline=body.auto_pipeline,
            ttl_seconds=body.ttl_seconds,
            pinned=body.pinned,
        )
        return {"clip": svc.redact_clip_for_role(clip, identity.role)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_MAX_CLIP_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB


@router.post("/drop-file", status_code=201)
async def drop_file_clip(
    request: Request,
    file: UploadFile = File(...),
    clip_type: str | None = Form(default=None),
    title: str | None = Form(default=None),
    auto_pipeline: bool = Form(default=False),
    ttl_seconds: int | None = Form(default=None),
    pinned: bool = Form(default=False),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    buf = bytearray()
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > _MAX_CLIP_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="ClipDrop file upload exceeds 50 MB limit.")
    data = bytes(buf)
    try:
        clip = await svc.create_file_clip(
            filename=file.filename or "clip.bin",
            data=data,
            source_node=identity.node_id,
            clip_type=clip_type,
            title=title,
            content_type=file.content_type,
            auto_pipeline=auto_pipeline,
            ttl_seconds=ttl_seconds,
            pinned=pinned,
        )
        return {"clip": svc.redact_clip_for_role(clip, identity.role)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/clipboard-history", status_code=201)
async def ingest_clipboard_history(
    body: ClipboardHistoryRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    res = await svc.create_text_clip(
        clip_type="TEXT",
        text_content=body.text_content,
        source_node=identity.node_id,
        title=body.title,
        is_clipboard_auto=True,
        auto_pipeline=False,
    )
    return res


@router.patch("/{clip_id}")
async def update_clip(
    clip_id: str,
    body: UpdateClipRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    clip = await svc.get_clip(clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found.")
    if (int(clip["is_clipboard_auto"]) == 1 or clip.get("otp_code")) and identity.role != "ADMIN":
        raise HTTPException(status_code=403, detail="ADMIN role required.")
    ttl_arg: Any = _UNSET
    if body.clear_expiry:
        ttl_arg = 0
    elif body.ttl_seconds is not None:
        ttl_arg = body.ttl_seconds
    updated = await svc.update_clip(
        clip_id,
        title=body.title,
        pinned=body.pinned,
        ttl_seconds=ttl_arg,
    )
    return {"clip": svc.redact_clip_for_role(updated, identity.role)}


@router.patch("/{clip_id}/pin")
async def pin_clip(
    clip_id: str,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    clip = await svc.get_clip(clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found.")
    if (int(clip["is_clipboard_auto"]) == 1 or clip.get("otp_code")) and identity.role != "ADMIN":
        raise HTTPException(status_code=403, detail="ADMIN role required.")
    return await svc.toggle_pin(clip_id)


@router.delete("/clear")
async def clear_clips(
    request: Request,
    all: bool = Query(default=False),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    return await svc.clear_clips(clear_all=all)


@router.delete("/{clip_id}")
async def delete_clip(
    clip_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.clipdrop
    try:
        return await svc.delete_clip(clip_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{clip_id}/raw")
async def get_clip_raw_file(
    clip_id: str,
    request: Request,
    identity: Identity = Depends(require_tailnet),
):
    svc = request.app.state.clipdrop
    clip = await svc.get_clip(clip_id)
    if not clip or not clip.get("file_path"):
        raise HTTPException(status_code=404, detail="Clip attachment not found.")
    if (int(clip["is_clipboard_auto"]) == 1 or clip.get("otp_code")) and identity.role != "ADMIN":
        raise HTTPException(status_code=403, detail="ADMIN role required.")
    fp = Path(str(clip["file_path"]))
    if not fp.exists() or not fp.is_file():
        raise HTTPException(status_code=404, detail="Attachment missing on disk.")
    force_attach = fp.suffix.lower() in _XSS_ATTACH_EXTS
    disp = f'attachment; filename="{fp.name}"' if force_attach else f'inline; filename="{fp.name}"'
    return FileResponse(
        str(fp),
        media_type=str(clip.get("mime_type") or "application/octet-stream"),
        headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": disp},
    )


@router.get("/{clip_id}/qr")
async def get_clip_qr(
    clip_id: str,
    request: Request,
    mode: Literal["tailnet", "funnel"] = Query(default="tailnet"),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    if mode == "funnel" and identity.role != "ADMIN":
        raise HTTPException(status_code=403, detail="ADMIN role required to create a public Funnel QR.")
    svc = request.app.state.clipdrop
    clip = await svc.get_clip(clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found.")
    if (int(clip["is_clipboard_auto"]) == 1 or clip.get("otp_code")) and identity.role != "ADMIN":
        raise HTTPException(status_code=403, detail="ADMIN role required.")
    try:
        return await svc.build_qr(
            clip_id=clip_id,
            mode=mode,
            created_by_node=identity.node_id,
            tailscale_ip=identity.tailscale_ip,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
