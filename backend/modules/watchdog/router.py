from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, authenticate_websocket_admin, require_admin, require_tailnet

router = APIRouter(prefix="/api/watchdog", tags=["watchdog"])

_ACTIVE_TERMINALS = 0
_MAX_CONCURRENT_TERMINALS = 3
_MAX_CMD_CHARS = 4096


class PowerModeRequest(BaseModel):
    power_source: Literal["AC_MAINS", "BATTERY_UPS", "AUTO"] = "AC_MAINS"
    battery_percent: float | None = Field(default=None, ge=0.0, le=100.0)


@router.get("/vitals")
async def get_watchdog_vitals(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.watchdog
    return await svc.collect_vitals(include_admin_details=(identity.role == "ADMIN"))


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
