from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin

router = APIRouter(prefix="/api/pinghub", tags=["pinghub"])


class IngestOtpRequest(BaseModel):
    sender: str = Field(default="Android", max_length=64)
    text: str = Field(min_length=4, max_length=1000)


@router.post("/ingest", status_code=201)
async def pinghub_ingest(
    body: IngestOtpRequest,
    request: Request,
    response: Response,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.pinghub
    return svc.ingest_notification(sender=body.sender, text=body.text, source_node=identity.hostname)


@router.get("/active")
async def pinghub_active(
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.pinghub
    items = svc.list_active()
    return {"items": items, "count": len(items), "ttl_seconds": svc.ttl_seconds}


@router.delete("/active/{ping_id}")
async def pinghub_dismiss(
    ping_id: str,
    request: Request,
    response: Response,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    svc = request.app.state.pinghub
    if not svc.dismiss(ping_id):
        raise HTTPException(status_code=404, detail="OTP item expired or not found.")
    return {"dismissed": True, "ping_id": ping_id}


@router.get("/stream")
async def pinghub_sse_stream(
    request: Request,
    _: Identity = Depends(require_admin),
):
    svc = request.app.state.pinghub
    try:
        queue = svc.subscribe()
    except OverflowError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    async def _gen():
        try:
            yield ": pinghub-connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            svc.unsubscribe(queue)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )
