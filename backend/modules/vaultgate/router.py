from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin

router = APIRouter(prefix="/api/vaultgate", tags=["vaultgate"])


class CreateShareRequest(BaseModel):
    share_mode: Literal["FILE_DOWNLOAD", "CLIP_VIEW", "UPLOAD_DROPBOX"] = "FILE_DOWNLOAD"
    file_id: str | None = None
    relative_vault_path: str | None = None
    clip_id: str | None = None
    display_title: str | None = Field(default=None, max_length=160)
    ttl_minutes: int = Field(default=60, ge=1, le=10080)
    max_downloads: int | None = Field(default=1, ge=1, le=1000)
    pin: str | None = Field(default=None, max_length=6)
    strip_exif: bool = True
    max_upload_bytes: int = Field(default=104_857_600, ge=1024, le=104_857_600)


@router.post("/shares", status_code=201)
async def create_vaultgate_share(
    body: CreateShareRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.vaultgate
    try:
        share = await svc.create_share(
            share_mode=body.share_mode,
            created_by_node=identity.node_id,
            ttl_minutes=body.ttl_minutes,
            max_downloads=body.max_downloads,
            pin=body.pin,
            strip_exif=body.strip_exif,
            file_id=body.file_id,
            relative_vault_path=body.relative_vault_path,
            clip_id=body.clip_id,
            display_title=body.display_title,
            max_upload_bytes=body.max_upload_bytes,
        )
        return {"share": share}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/shares")
async def list_vaultgate_shares(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.vaultgate
    shares = await svc.list_shares()
    active_count = sum(1 for s in shares if s["is_active"])
    return {
        "shares": shares,
        "count": len(shares),
        "active_count": active_count,
        "funnel_cli_status": svc.last_funnel_cli_status,
    }


@router.get("/shares/{share_id}/logs")
async def get_vaultgate_logs(
    share_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.vaultgate
    logs = await svc.get_share_logs(share_id)
    return {"share_id": share_id, "logs": logs}


@router.delete("/shares/{share_id}")
async def revoke_vaultgate_share(
    share_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.vaultgate
    return await svc.revoke_share(share_id)


@router.post("/killswitch")
async def trigger_funnel_killswitch(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.vaultgate
    return await svc.killswitch_all()
