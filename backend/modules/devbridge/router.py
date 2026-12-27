from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin
from modules.deaddrop.service import DeadDropLockedError

router = APIRouter(prefix="/api/devbridge", tags=["devbridge"])


class InitRepoRequest(BaseModel):
    repo_name: str = Field(min_length=1, max_length=64)


class ContextFileItem(BaseModel):
    relative_path: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=524_288)


class SyncContextRequest(BaseModel):
    project_scope: str = Field(min_length=1, max_length=64)
    files: list[ContextFileItem] = Field(min_length=1, max_length=50)


@router.get("/workspaces")
async def devbridge_list_workspaces(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    return await request.app.state.devbridge.list_workspaces()


@router.post("/repos", status_code=201)
async def devbridge_init_repo(
    body: InitRepoRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        repo = await request.app.state.devbridge.init_bare_repo(body.repo_name, created_by=identity.hostname)
        return {"repo": repo}
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/sync-context", status_code=201)
async def devbridge_sync_context(
    body: SyncContextRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return await request.app.state.devbridge.sync_context(
            project_scope=body.project_scope,
            files=[f.model_dump() for f in body.files],
            source_host=identity.hostname,
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/context/{project_scope}")
async def devbridge_get_context(
    project_scope: str,
    request: Request,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    file: str | None = Query(default=None, max_length=200),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return await request.app.state.devbridge.get_context(
            project_scope,
            offset=offset,
            limit=limit,
            relative_path=file,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/dotenv/{project_scope}")
async def devbridge_bound_dotenv(
    project_scope: str,
    request: Request,
    response: Response,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await request.app.state.deaddrop.export_dotenv(project_scope, node_id=identity.node_id)
    except DeadDropLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc), headers={"Cache-Control": "no-store"}) from exc
