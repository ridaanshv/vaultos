from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, Field
from ulid import ULID

from core.config import now_ist_iso
from core.database import DatabaseManager
from core.memory_router import MemoryRouter

SeverityType = Literal["INFO", "WARN", "CRITICAL"]


class SystemEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: f"evt_{ULID()}")
    timestamp: str = Field(default_factory=now_ist_iso)
    source_module: str
    event_type: str
    severity: SeverityType = "INFO"
    payload: dict[str, Any] = Field(default_factory=dict)


BUILTIN_PIPELINES: list[dict[str, Any]] = [
    {
        "id": "pipe_system_anomaly_digest",
        "name": "System Anomaly to Daily Digest & Hindsight",
        "trigger": "Any WARN or CRITICAL event on SPINE-03 EventBus",
        "actions": [
            "Persist structured event row in SQLite system_events",
            "Append timestamped entry to ObsidianVault/00_Daily/YYYY-MM-DD.md",
            "Retain or queue episodic memory in Hindsight",
        ],
        "phase": "Phase 1",
        "status": "ACTIVE",
    },
    {
        "id": "pipe_screenshot_receipt",
        "name": "Smart Screenshot & Receipt Pipeline",
        "trigger": "clipdrop.CLIP_CREATED (mime_type: image/*)",
        "actions": [
            "Enqueue docforge.RUN_OCR",
            "Route UPI/Invoice matches to docforge.PARSE_SNAPRECEIPT & 03_Receipts_Ledger/",
            "Attach OCR text to ClipDrop FTS5 index",
        ],
        "phase": "Phase 2",
        "status": "ACTIVE",
    },
    {
        "id": "pipe_dead_link_archive",
        "name": "Dead-Link Prevention Pipeline",
        "trigger": "clipdrop.CLIP_CREATED (type == url)",
        "actions": [
            "Enqueue docforge.ARCHIVE_URL_LINKROT",
            "Save self-contained HTML + clean Markdown in 04_Web_Archive/",
        ],
        "phase": "Phase 2",
        "status": "ACTIVE",
    },
    {
        "id": "pipe_power_cut_survival",
        "name": "Power-Cut Survival Pipeline",
        "trigger": "watchdog.POWER_STATE_CHANGED (on_battery == true)",
        "actions": [
            "Pause BATCH_HEAVY DocForge and Hindsight queues",
            "Send high-priority alert via SPINE-04",
            "Flush SQLite WAL checkpoint below 20% battery",
        ],
        "phase": "Phase 3",
        "status": "ACTIVE",
    },
    {
        "id": "pipe_intruder_presence",
        "name": "LAN Intruder & Presence Pipeline",
        "trigger": "lan_radar.UNKNOWN_MAC_DETECTED",
        "actions": [
            "Log unknown MAC + vendor OUI to SQLite",
            "Append warning to ObsidianVault/00_Daily/YYYY-MM-DD.md",
            "Dispatch interactive trust alert to owner Android",
        ],
        "phase": "Phase 3",
        "status": "ACTIVE",
    },
    {
        "id": "pipe_vaultgate_teardown",
        "name": "VaultGate Funnel Audit & Auto-Teardown",
        "trigger": "vaultgate.FUNNEL_DOWNLOAD_COMPLETED or SHARE_EXPIRED",
        "actions": [
            "Notify owner of download completion and remaining count",
            "Run tailscale funnel --set-path=/public/s off when active_shares == 0",
        ],
        "phase": "Phase 2",
        "status": "ACTIVE",
    },
]

Subscriber = Callable[[SystemEvent], Awaitable[None]]


class EventBus:
    def __init__(self, db: DatabaseManager, memory_router: MemoryRouter) -> None:
        self.db = db
        self.memory_router = memory_router
        self._subscribers: list[Subscriber] = []

    def subscribe(self, fn: Subscriber) -> None:
        self._subscribers.append(fn)

    async def emit(self, event: SystemEvent) -> SystemEvent:
        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO system_events (event_id, timestamp, source_module, event_type, severity, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.timestamp,
                    event.source_module,
                    event.event_type,
                    event.severity,
                    json.dumps(event.payload),
                ),
            )
            await conn.commit()

        if event.severity in {"WARN", "CRITICAL"}:
            summary = event.payload.get("message") or json.dumps(event.payload)
            try:
                await self.memory_router.append_daily_digest(
                    heading="System Anomalies & Alerts",
                    line=f"[{event.severity}] {event.event_type}: {summary}",
                    source_module=event.source_module,
                    tailscale_device=str(event.payload.get("device") or "vaultos-server"),
                    retain_in_hindsight=True,
                )
            except PermissionError:
                pass

        for sub in self._subscribers:
            await sub(event)

        return event

    async def list_events(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                """
                SELECT event_id, timestamp, source_module, event_type, severity, payload_json
                FROM system_events
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = await cur.fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                try:
                    item["payload"] = json.loads(item.pop("payload_json"))
                except Exception:
                    item["payload"] = {}
                out.append(item)
            return out
