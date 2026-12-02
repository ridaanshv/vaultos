from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin, require_tailnet

router = APIRouter(prefix="/api/netlens", tags=["netlens"])


class FocusModeRequest(BaseModel):
    enabled: bool = True
    duration_minutes: int = Field(default=60, ge=1, le=720)


class CreateRuleRequest(BaseModel):
    domain_pattern: str = Field(min_length=3, max_length=253)
    rule_type: Literal["ALLOW", "BLOCK_ALWAYS", "BLOCK_FOCUS_MODE", "REWRITE_IP"]
    target_ip: str | None = Field(default=None, max_length=64)


class ResolveTestRequest(BaseModel):
    domain: str = Field(min_length=3, max_length=253)
    query_type: Literal["A", "AAAA", "CNAME", "TXT", "HTTPS"] = "A"


@router.get("/stats")
async def netlens_stats(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.netlens
    watchdog = getattr(request.app.state, "watchdog", None)
    isp_ping = watchdog.last_wan_ping_ms if watchdog is not None else None
    return await svc.get_stats(role=identity.role, isp_wan_ping_ms=isp_ping)


@router.post("/focus")
async def netlens_focus(
    body: FocusModeRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.netlens
    return {"focus_mode": await svc.set_focus_mode(enabled=body.enabled, duration_minutes=body.duration_minutes)}


@router.get("/rules")
async def netlens_list_rules(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    rules = await request.app.state.netlens.list_rules()
    return {"rules": rules, "count": len(rules)}


@router.post("/rules", status_code=201)
async def netlens_upsert_rule(
    body: CreateRuleRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        saved = await request.app.state.netlens.upsert_rule(
            domain_pattern=body.domain_pattern,
            rule_type=body.rule_type,
            target_ip=body.target_ip,
        )
        return {"rule": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/rules/{rule_id}")
async def netlens_delete_rule(
    rule_id: str,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return await request.app.state.netlens.delete_rule(rule_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/resolve-test")
async def netlens_resolve_test(
    body: ResolveTestRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    try:
        res = await request.app.state.netlens.resolve_and_record(
            domain=body.domain,
            qtype=body.query_type,
            client_ip=identity.tailscale_ip,
            client_hostname=identity.hostname,
        )
        res.pop("wire_response", None)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
