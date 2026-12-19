from __future__ import annotations

import platform
import sys
from typing import Any, Literal

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.config import OBSIDIAN_FOLDERS, now_ist_iso
from core.event_bus import BUILTIN_PIPELINES, SystemEvent
from core.tailscale_auth import Identity, require_admin, require_tailnet

router = APIRouter(prefix="/api/spine", tags=["spine"])


def detect_os_label() -> str:
    if sys.platform == "win32":
        try:
            ver = sys.getwindowsversion()
            if ver.major == 10 and ver.build >= 22000:
                return "Windows 11"
        except Exception:
            pass
    return f"{platform.system()} {platform.release()}"


class DiagnosticEventRequest(BaseModel):
    severity: Literal["INFO", "WARN"] = "INFO"
    event_type: str = Field(default="DIAGNOSTIC_CHECK", min_length=2, max_length=64)
    message: str = Field(default="Manual Phase 1 EventBus diagnostic ping", min_length=2, max_length=300)


@router.get("/whoami")
async def whoami(identity: Identity = Depends(require_tailnet)) -> dict[str, Any]:
    return identity.model_dump()


@router.get("/status")
async def spine_status(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    cfg = request.app.state.config
    db = request.app.state.db
    hindsight = request.app.state.hindsight

    wal_stats = await db.get_wal_stats()
    hindsight_health = await hindsight.health_check()
    pending_queue = await hindsight.pending_count()

    disk_usage = psutil.disk_usage(str(cfg.data_dir_path))
    mem = psutil.virtual_memory()
    cpu_pct = psutil.cpu_percent(interval=None)

    watchdog = getattr(request.app.state, "watchdog", None)
    resolver = getattr(request.app.state, "whois_resolver", None)
    self_node = await resolver.get_local_self_node() if resolver is not None else None
    server_hostname = (self_node or {}).get("hostname") or platform.node()
    is_host = watchdog.is_host_identity(identity, self_node) if watchdog is not None else True
    client_snap = (
        watchdog.get_fresh_device_telemetry(identity)
        if (watchdog is not None and not is_host)
        else None
    )

    if client_snap is not None:
        host_block = {
            "os": client_snap["os"],
            "cpu_percent": client_snap["cpu_percent"],
            "ram_used_percent": client_snap["ram_used_percent"],
            "ram_total_gb": client_snap["ram_total_gb"],
            "disk_free_gb": client_snap["disk_vault_free_gb"],
            "disk_total_gb": client_snap["disk_vault_total_gb"],
            "telemetry_source": "client_agent",
            "device_hostname": client_snap["device_name"],
            "server_hostname": server_hostname,
        }
    else:
        host_block = {
            "os": detect_os_label(),
            "cpu_percent": round(float(cpu_pct), 1),
            "ram_used_percent": round(float(mem.percent), 1),
            "ram_total_gb": round(mem.total / (1024**3), 1),
            "disk_free_gb": round(disk_usage.free / (1024**3), 1),
            "disk_total_gb": round(disk_usage.total / (1024**3), 1),
            "telemetry_source": "host_server" if is_host else "server_fallback",
            "device_hostname": server_hostname if is_host else identity.hostname,
            "server_hostname": server_hostname,
        }

    async with db.connect() as conn:
        row = await (
            await conn.execute("SELECT COUNT(*) FROM vaultgate_shares WHERE is_active = 1;")
        ).fetchone()
        active_funnel_shares = int(row[0]) if row else 0

    is_admin = identity.role == "ADMIN"
    sqlite_info = {
        **wal_stats,
        "database_path": wal_stats["database_path"] if is_admin else "[REDACTED_ADMIN_ONLY]",
    }

    netlens = getattr(request.app.state, "netlens", None)
    vault_tunnel = getattr(request.app.state, "vault_tunnel", None)
    tailremote = getattr(request.app.state, "tailremote", None)
    focus_st = netlens.focus_status() if netlens is not None else {"active": False, "remaining_seconds": 0, "expires_at": None}
    tunnel_sessions = len(vault_tunnel.list_sessions()) if vault_tunnel is not None else 0
    remote_sessions = len(tailremote.list_sessions()) if tailremote is not None else 0
    remote_displays = len(tailremote.list_displays()) if tailremote is not None else 0

    return {
        "timestamp": now_ist_iso(),
        "phase": "Phase 4: Complete 12-Module Personal Server OS (v1.0.0)",
        "identity": identity.model_dump(),
        "host": host_block,
        "sqlite": sqlite_info,
        "obsidian": {
            "vault_path": str(cfg.obsidian_vault_path) if is_admin else "[REDACTED_ADMIN_ONLY]",
            "folders": list(OBSIDIAN_FOLDERS),
        },
        "hindsight": {
            **hindsight_health,
            "pending_queue": pending_queue,
            "paused_power": bool(getattr(hindsight, "power_on_battery", False)),
        },
        "funnel": {
            "status": "ACTIVE" if active_funnel_shares > 0 else "OFF",
            "active_shares": active_funnel_shares,
            "jailed_prefix": cfg.server.funnel_path_prefix,
        },
        "netlens": {
            "focus_active": focus_st["active"],
            "focus_remaining_seconds": focus_st["remaining_seconds"],
        },
        "vault_tunnel": {
            "active_sessions": tunnel_sessions,
        },
        "tailremote": {
            "active_sessions": remote_sessions,
            "displays": remote_displays,
        },
        "pipelines_registered": len(BUILTIN_PIPELINES),
    }


@router.get("/devices")
async def list_devices(
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    db = request.app.state.db
    async with db.connect() as conn:
        cur = await conn.execute(
            """
            SELECT node_id, tailscale_ip, hostname, user_login, role, last_seen_at, user_agent, is_online
            FROM tailnet_devices
            ORDER BY last_seen_at DESC
            """
        )
        rows = [dict(r) for r in await cur.fetchall()]
    return {"devices": rows, "count": len(rows)}


@router.get("/events")
async def list_events(
    request: Request,
    limit: int = Query(default=40, ge=1, le=200),
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    event_bus = request.app.state.event_bus
    events = await event_bus.list_events(limit=limit)
    return {"events": events, "count": len(events)}


@router.post("/events/test")
async def emit_diagnostic_event(
    body: DiagnosticEventRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    event_bus = request.app.state.event_bus
    evt = SystemEvent(
        source_module="spine_diagnostics",
        event_type=body.event_type.strip().upper().replace(" ", "_"),
        severity=body.severity,
        payload={
            "message": body.message.strip(),
            "device": identity.hostname,
            "triggered_by": identity.user_login,
        },
    )
    saved = await event_bus.emit(evt)
    return {
        "event": saved.model_dump(),
        "daily_digest_updated": body.severity == "WARN",
    }


@router.get("/pipelines")
async def list_pipelines(_: Identity = Depends(require_tailnet)) -> dict[str, Any]:
    return {"pipelines": BUILTIN_PIPELINES, "count": len(BUILTIN_PIPELINES)}


class TriggerBackupRequest(BaseModel):
    passphrase: str | None = Field(default=None, max_length=256)


@router.post("/backup/trigger", status_code=201)
async def trigger_cold_backup(
    request: Request,
    body: TriggerBackupRequest | None = None,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    daemon = request.app.state.backup_daemon
    try:
        result = await daemon.trigger_backup(passphrase=body.passphrase if body else None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"backup": result}


@router.get("/backup/list")
async def list_cold_backups(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    daemon = request.app.state.backup_daemon
    items = daemon.list_backups()
    return {
        "backups": items,
        "count": len(items),
        "pending_main_pc_sync": daemon.pending_main_pc_sync,
    }


@router.get("/notifications")
async def list_notifications(
    request: Request,
    limit: int = Query(default=30, ge=1, le=50),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    notifier = request.app.state.notifier
    items = notifier.list_dispatches(limit=limit)
    return {"notifications": items, "count": len(items)}
