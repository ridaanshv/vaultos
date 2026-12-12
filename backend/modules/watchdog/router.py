from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, authenticate_websocket_admin, require_admin, require_tailnet
from modules.watchdog.service import DEVICE_TELEMETRY_TTL_SECONDS

router = APIRouter(prefix="/api/watchdog", tags=["watchdog"])

_ACTIVE_TERMINALS = 0
_MAX_CONCURRENT_TERMINALS = 3
_MAX_CMD_CHARS = 4096


class PowerModeRequest(BaseModel):
    power_source: Literal["AC_MAINS", "BATTERY_UPS", "AUTO"] = "AC_MAINS"
    battery_percent: float | None = Field(default=None, ge=0.0, le=100.0)


class DeviceProcessItem(BaseModel):
    pid: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=64)
    cpu_percent: float = Field(default=0.0, ge=0.0, le=10000.0)
    memory_percent: float = Field(default=0.0, ge=0.0, le=100.0)


class DeviceTelemetryPayload(BaseModel):
    device_name: str | None = Field(default=None, max_length=80)
    os: str | None = Field(default=None, max_length=80)
    cpu_percent: float = Field(ge=0.0, le=100.0)
    cpu_per_core: list[float] = Field(default_factory=list, max_length=128)
    cpu_temp_celsius: float | None = Field(default=None, ge=-50.0, le=150.0)
    ram_used_percent: float = Field(ge=0.0, le=100.0)
    ram_total_gb: float = Field(default=0.0, ge=0.0, le=16384.0)
    swap_used_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    disk_vault_free_gb: float = Field(default=0.0, ge=0.0)
    disk_vault_total_gb: float = Field(default=0.0, ge=0.0)
    disk_label: str | None = Field(default=None, max_length=48)
    disk_smart_healthy: bool | None = None
    disk_smart_status: Literal["HEALTHY", "UNHEALTHY", "UNKNOWN"] | None = None
    disk_smart_summary: str | None = Field(default=None, max_length=120)
    power_source: Literal["AC_MAINS", "BATTERY_UPS", "UNKNOWN"] = "AC_MAINS"
    battery_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    lan_gateway_ping_ms: float | None = Field(default=None, ge=0.0, le=60000.0)
    isp_wan_ping_ms: float | None = Field(default=None, ge=0.0, le=60000.0)
    top_processes: list[DeviceProcessItem] = Field(default_factory=list, max_length=12)


@router.get("/vitals")
async def get_watchdog_vitals(
    request: Request,
    scope: Literal["auto", "device", "server"] = Query(default="auto"),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.watchdog
    resolver = request.app.state.whois_resolver
    self_node = await resolver.get_local_self_node()
    return await svc.collect_vitals_for_identity(
        identity,
        self_node=self_node,
        include_admin_details=(identity.role == "ADMIN"),
        scope=scope,
    )


@router.post("/device-telemetry")
async def ingest_watchdog_device_telemetry(
    body: DeviceTelemetryPayload,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.watchdog
    svc.ingest_device_telemetry(identity, body.model_dump())
    return {
        "accepted": True,
        "node_id": identity.node_id,
        "hostname": identity.hostname,
        "ttl_seconds": DEVICE_TELEMETRY_TTL_SECONDS,
    }


@router.get("/agent-script", response_class=PlainTextResponse)
async def download_watchdog_agent_script(
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> PlainTextResponse:
    cfg = request.app.state.config
    script_path = Path(cfg.repo_root) / "backend" / "scripts" / "device_telemetry_agent.ps1"
    if not script_path.exists():
        raise HTTPException(status_code=404, detail="Client telemetry agent script not found.")
    raw = script_path.read_text(encoding="utf-8")
    host_hdr = request.headers.get("host", "").strip()
    fwd_proto = request.headers.get("x-forwarded-proto", "").strip().lower()
    if host_hdr:
        scheme = "https" if (fwd_proto == "https" or ".ts.net" in host_hdr.lower()) else request.url.scheme
        base_url = f"{scheme}://{host_hdr}"
    else:
        base_url = str(request.base_url).rstrip("/")
    rendered = raw.replace("https://your-vaultos-host.ts.net:8480", base_url)
    return PlainTextResponse(
        content=rendered,
        headers={"Content-Disposition": 'attachment; filename="device_telemetry_agent.ps1"'},
    )


@router.get("/history")
async def get_watchdog_history(
    request: Request,
    limit: int = Query(default=30, ge=1, le=200),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.watchdog
    rows = await svc.get_history(limit=limit)
    return {"samples": rows, "count": len(rows)}


@router.post("/power-mode")
async def set_watchdog_power_mode(
    body: PowerModeRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.watchdog
    if body.power_source == "AUTO":
        return await svc.set_simulated_power(None, None)
    return await svc.set_simulated_power(body.power_source, body.battery_percent)


@router.websocket("/terminal")
async def watchdog_web_terminal(websocket: WebSocket) -> None:
    global _ACTIVE_TERMINALS
    identity = await authenticate_websocket_admin(websocket)
    cfg = websocket.app.state.config
    if not cfg.watchdog.enable_web_terminal:
        await websocket.close(code=1008, reason="Web terminal is disabled in config.")
        return
    if _ACTIVE_TERMINALS >= _MAX_CONCURRENT_TERMINALS:
        await websocket.close(code=1008, reason="Maximum concurrent terminal sessions reached.")
        return

    await websocket.accept()
    _ACTIVE_TERMINALS += 1
    cwd = Path(cfg.repo_root)
    try:
        await websocket.send_json(
            {
                "type": "banner",
                "cwd": str(cwd),
                "output": f"VaultOS Watchdog Admin Shell connected as {identity.hostname} ({identity.role}). Type commands or 'exit'.",
            }
        )

        while True:
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=900.0)
            if len(raw) > _MAX_CMD_CHARS:
                await websocket.send_json(
                    {
                        "type": "output",
                        "cwd": str(cwd),
                        "exit_code": 1,
                        "output": f"Command rejected: exceeds {_MAX_CMD_CHARS} character limit.",
                    }
                )
                continue

            cmd = raw.strip()
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and "command" in parsed:
                    cmd = str(parsed["command"]).strip()
            except Exception:
                pass

            if not cmd:
                continue
            if len(cmd) > _MAX_CMD_CHARS:
                await websocket.send_json(
                    {
                        "type": "output",
                        "cwd": str(cwd),
                        "exit_code": 1,
                        "output": f"Command rejected: exceeds {_MAX_CMD_CHARS} character limit.",
                    }
                )
                continue
            if cmd.lower() in {"exit", "quit"}:
                await websocket.send_json({"type": "closed", "output": "Session closed."})
                await websocket.close(code=1000)
                return

            if cmd.lower().startswith("cd "):
                target_arg = cmd[3:].strip().strip('"').strip("'")
                next_dir = (cwd / target_arg).resolve() if not Path(target_arg).is_absolute() else Path(target_arg).resolve()
                if next_dir.exists() and next_dir.is_dir():
                    cwd = next_dir
                    await websocket.send_json({"type": "output", "cwd": str(cwd), "exit_code": 0, "output": f"Changed directory to {cwd}"})
                else:
                    await websocket.send_json({"type": "output", "cwd": str(cwd), "exit_code": 1, "output": f"Directory not found: {target_arg}"})
                continue

            if os.name == "nt":
                args = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", cmd]
            else:
                args = ["/bin/sh", "-c", cmd]

            proc: asyncio.subprocess.Process | None = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    cwd=str(cwd),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
                combined = (stdout or b"").decode("utf-8", errors="replace")
                err_txt = (stderr or b"").decode("utf-8", errors="replace")
                full_out = (combined + ("\n" + err_txt if err_txt else "")).strip()
                await websocket.send_json(
                    {
                        "type": "output",
                        "cwd": str(cwd),
                        "exit_code": proc.returncode,
                        "output": full_out[:16384] or "(no output)",
                    }
                )
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "output", "cwd": str(cwd), "exit_code": 124, "output": "Command timed out after 30s."})
            except Exception as exc:
                await websocket.send_json({"type": "output", "cwd": str(cwd), "exit_code": 1, "output": f"Execution error: {exc}"})
            finally:
                if proc is not None and proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    await proc.wait()
    except (WebSocketDisconnect, asyncio.TimeoutError):
        return
    finally:
        _ACTIVE_TERMINALS = max(0, _ACTIVE_TERMINALS - 1)
