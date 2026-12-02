from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.config import OBSIDIAN_FOLDERS
from core.tailscale_auth import Identity, require_admin

router = APIRouter(prefix="/api/memory", tags=["memory"])


class CreateNoteRequest(BaseModel):
    folder: str = Field(default="06_Projects_DevBridge")
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=50000)
    tags: list[str] = Field(default_factory=list)
    source_module: str = Field(default="manual_composer", max_length=64)


@router.get("/obsidian/recent")
async def list_obsidian_recent(
    request: Request,
    folder: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    memory_router = request.app.state.memory_router
    try:
        notes = memory_router.list_recent_notes(folder=folder, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "notes": notes,
        "count": len(notes),
        "folders": list(OBSIDIAN_FOLDERS),
    }


@router.get("/obsidian/note")
async def read_obsidian_note(
    request: Request,
    path: str = Query(..., min_length=3),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    memory_router = request.app.state.memory_router
    try:
        return memory_router.read_note(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/obsidian/notes", status_code=201)
async def create_obsidian_note(
    payload: CreateNoteRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    memory_router = request.app.state.memory_router
    try:
        note = await memory_router.write_obsidian_note(
            folder=payload.folder,
            title=payload.title,
            body=payload.body,
            source_module=payload.source_module,
            tailscale_device=identity.hostname,
            tags=payload.tags or None,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"note": note}


@router.post("/obsidian/reindex")
async def reindex_obsidian(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    memory_router = request.app.state.memory_router
    result = await memory_router.reindex_obsidian_vault()
    return {
        **result,
        "message": f"Reindexed {result['indexed']} Obsidian Markdown file(s) into SQLite FTS5.",
    }


@router.get("/hindsight/queue")
async def get_hindsight_queue(
    request: Request,
    limit: int = Query(default=40, ge=1, le=200),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    hindsight = request.app.state.hindsight
    health = await hindsight.health_check()
    items = await hindsight.list_queue(limit=limit)
    pending = await hindsight.pending_count()
    return {
        "health": health,
        "pending_count": pending,
        "items": items,
    }


@router.post("/hindsight/sync")
async def sync_hindsight_queue(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    hindsight = request.app.state.hindsight
    return await hindsight.flush_queue()
