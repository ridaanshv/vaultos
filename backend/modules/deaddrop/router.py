from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin
from modules.deaddrop.service import DeadDropLockedError, DeadDropLockoutError

router = APIRouter(prefix="/api/deaddrop", tags=["deaddrop"])


class UnlockRequest(BaseModel):
    passphrase: str = Field(min_length=8, max_length=256)


class UpsertSecretRequest(BaseModel):
    project_scope: str = Field(min_length=1, max_length=64)
    secret_key_name: str = Field(min_length=1, max_length=128)
    secret_type: Literal["KEY_VALUE", "DOTENV_BUNDLE", "SSH_KEY", "RECOVERY_NOTE"] = "KEY_VALUE"
    value: str = Field(min_length=1, max_length=65536)


@router.get("/status")
async def deaddrop_status(
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await request.app.state.deaddrop.get_status()


@router.post("/unlock")
async def deaddrop_unlock(
    body: UnlockRequest,
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await request.app.state.deaddrop.unlock(body.passphrase)
    except DeadDropLockoutError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except DeadDropLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/lock")
async def deaddrop_lock(
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.deaddrop.lock(reason="manual")


@router.get("/secrets")
async def deaddrop_list_secrets(
    request: Request,
    response: Response,
    scope: str | None = Query(default=None, max_length=64),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.deaddrop
    items = await svc.list_secrets(project_scope=scope)
    return {"secrets": items, "count": len(items), "unlocked": svc.is_unlocked()}


@router.post("/secrets", status_code=201)
async def deaddrop_upsert_secret(
    body: UpsertSecretRequest,
    request: Request,
    response: Response,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.deaddrop
    try:
        saved = await svc.upsert_secret(
            project_scope=body.project_scope,
            secret_key_name=body.secret_key_name,
            plaintext_value=body.value,
            secret_type=body.secret_type,
            node_id=identity.node_id,
        )
        return {"secret": saved}
    except DeadDropLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/secrets/{secret_id}/reveal")
async def deaddrop_reveal_secret(
    secret_id: str,
    request: Request,
    response: Response,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.deaddrop
    try:
        return await svc.reveal_secret(secret_id, node_id=identity.node_id)
    except DeadDropLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/dotenv")
async def deaddrop_export_dotenv(
    request: Request,
    response: Response,
    scope: str = Query(..., min_length=1, max_length=64),
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.deaddrop
    try:
        return await svc.export_dotenv(scope, node_id=identity.node_id)
    except DeadDropLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc


@router.delete("/secrets/{secret_id}")
async def deaddrop_delete_secret(
    secret_id: str,
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.deaddrop
    try:
        return await svc.delete_secret(secret_id)
    except DeadDropLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
