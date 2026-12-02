from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin

router = APIRouter(prefix="/api/tunnel", tags=["vault-tunnel"])


class TunnelLaunchRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class TunnelClipRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)


class TunnelDownloadRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


@router.get("/sessions")
async def tunnel_list_sessions(
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.vault_tunnel
    sessions = svc.list_sessions()
    c_status = await svc.container_status()
    return {
        "sessions": sessions,
        "count": len(sessions),
        "runtime": c_status,
    }


@router.get("/sessions/{session_id}")
async def tunnel_get_session(
    session_id: str,
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return {"session": request.app.state.vault_tunnel.get_session(session_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/launch", status_code=201)
async def tunnel_launch(
    body: TunnelLaunchRequest,
    request: Request,
    response: Response,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        session = await request.app.state.vault_tunnel.launch_url(
            url=body.url,
            client_ip=identity.tailscale_ip,
            client_hostname=identity.hostname,
        )
        return {"session": session}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/clip-current", status_code=201)
async def tunnel_clip_current(
    request: Request,
    body: TunnelClipRequest | None = None,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return await request.app.state.vault_tunnel.clip_session_to_obsidian(
            session_id=body.session_id if body else None,
            tailscale_device=identity.hostname,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/download-to-vault", status_code=201)
async def tunnel_download_to_vault(
    body: TunnelDownloadRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        saved = await request.app.state.vault_tunnel.download_to_home_vault(
            url=body.url,
            client_ip=identity.tailscale_ip,
            client_hostname=identity.hostname,
            uploaded_by_node=identity.node_id,
        )
        return {"file": saved}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/sessions/{session_id}")
async def tunnel_close_session(
    session_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return request.app.state.vault_tunnel.close_session(session_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
