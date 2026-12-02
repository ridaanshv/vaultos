from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin, require_tailnet

router = APIRouter(prefix="/api/lan", tags=["lan-radar"])


class UpdateLanDeviceRequest(BaseModel):
    custom_label: str | None = Field(default=None, max_length=120)
    trust_state: Literal["TRUSTED_ADMIN", "FAMILY_PRESENCE", "KNOWN_IOT", "UNKNOWN_UNTRUSTED"] | None = None
    supports_wol: bool | None = None


class WakeRequest(BaseModel):
    mac_address: str | None = Field(default=None, max_length=32)
    broadcast_ip: str | None = Field(default=None, max_length=64)
    port: int | None = Field(default=None, ge=1, le=65535)


@router.get("/devices")
async def list_lan_devices(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.lan_radar
    devices = await svc.list_devices(role=identity.role)
    online_count = sum(1 for d in devices if int(d.get("is_currently_online") or 0) == 1)
    family_home = [
        d.get("custom_label") or d.get("hostname") or d["mac_address"]
        for d in devices
        if int(d.get("is_currently_online") or 0) == 1
        and d.get("trust_state") in {"TRUSTED_ADMIN", "FAMILY_PRESENCE"}
    ]
    return {
        "devices": devices,
        "count": len(devices),
        "online_count": online_count,
        "family_home": family_home,
        "last_scan_at": svc.last_scan_at,
        "main_pc_mac_configured": bool(request.app.state.config.lan_radar.main_pc_mac.strip()),
    }


@router.post("/scan")
async def scan_lan_subnet(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.lan_radar
    return await svc.scan_once()


@router.patch("/devices/{mac}")
async def update_lan_device(
    mac: str,
    body: UpdateLanDeviceRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.lan_radar
    try:
        updated = await svc.update_device(
            mac_raw=mac,
            custom_label=body.custom_label,
            trust_state=body.trust_state,
            supports_wol=body.supports_wol,
        )
        return {"device": updated}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/wake")
@router.post("/wake-main-pc")
async def wake_lan_device(
    request: Request,
    body: WakeRequest | None = None,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.lan_radar
    try:
        return await svc.send_wol(
            mac_raw=body.mac_address if body else None,
            broadcast_ip=body.broadcast_ip if body else None,
            port=body.port if body else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sleep-main-pc")
async def sleep_main_pc(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.lan_radar
    try:
        return await svc.sleep_main_pc()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
