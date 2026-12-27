from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx
from ulid import ULID

from core.config import now_ist_iso, today_ist_str
from core.database import DatabaseManager

_DATE_HINT_RE = re.compile(r"\b(20\d{2}-\d{2}(?:-\d{2})?)\b")


class HindsightClient:
    """Async Tier-3 Hindsight client with power-aware background sync and temporal FTS5 fallback."""

    def __init__(self, base_url: str, bank_id: str, db: DatabaseManager) -> None:
        self.base_url = base_url.rstrip("/")
        self.bank_id = bank_id
        self.db = db
        self.power_on_battery: bool = False
        self._flush_lock = asyncio.Lock()
        self._worker_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    def start_worker(self, interval_seconds: int = 45) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._stop_event.clear()
            self._worker_task = asyncio.create_task(
                self._sync_loop(max(10, interval_seconds)),
                name="hindsight-sync-worker",
            )

    async def stop_worker(self) -> None:
        self._stop_event.set()
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    async def _sync_loop(self, interval_seconds: int) -> None:
        while not self._stop_event.is_set():
            try:
                if not self.power_on_battery and await self.pending_count() > 0:
                    await self.flush_queue()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                continue

    async def health_check(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=1.2, trust_env=False) as client:
                resp = await client.get(f"{self.base_url}/health")
                reachable = 200 <= resp.status_code < 400
                return {
                    "reachable": reachable,
                    "url": self.base_url,
                    "bank_id": self.bank_id,
                    "status": "ONLINE" if reachable else f"HTTP_{resp.status_code}",
                }
        except Exception:
            return {
                "reachable": False,
                "url": self.base_url,
                "bank_id": self.bank_id,
                "status": "OFFLINE_FALLBACK",
            }

    async def _enqueue(self, content: str, metadata: dict[str, Any], bank_id: str) -> str:
        queue_id = f"hsq_{ULID()}"
        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO hindsight_sync_queue (queue_id, bank_id, content_text, metadata_json, status, created_at)
                VALUES (?, ?, ?, ?, 'PENDING', ?)
                """,
                (queue_id, bank_id, content, json.dumps(metadata), now_ist_iso()),
            )
            await conn.commit()
        return queue_id

    async def retain_memory(
        self,
        content: str,
        metadata: dict[str, Any],
        bank_id: str | None = None,
    ) -> dict[str, Any]:
        target_bank = bank_id or self.bank_id
        payload = {"bank_id": target_bank, "content": content, "metadata": metadata}
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                resp = await client.post(f"{self.base_url}/v1/default/banks/{target_bank}/memories", json=payload)
                if 200 <= resp.status_code < 300:
                    return {"synced": True, "queued": False, "bank_id": target_bank}
        except Exception:
            pass

        queue_id = await self._enqueue(content, metadata, target_bank)
        return {"synced": False, "queued": True, "queue_id": queue_id, "bank_id": target_bank}

    async def recall_memory(
        self,
        query: str,
        bank_id: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        target_bank = bank_id or self.bank_id
        try:
            async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/default/banks/{target_bank}/memories/recall",
                    json={"query": query, "limit": limit},
                )
                if 200 <= resp.status_code < 300:
                    data = resp.json()
                    items = data.get("results") or data.get("memories") or []
                    return {
                        "reachable": True,
                        "mode": "hindsight_live",
                        "items": items,
                    }
        except Exception:
            pass

        return {
            "reachable": False,
            "mode": "fallback_fts5",
            "items": [],
        }

    async def reflect_on_memory(
        self,
        query: str,
        fts_hits: list[dict[str, Any]],
        bank_id: str | None = None,
    ) -> dict[str, Any]:
        target_bank = bank_id or self.bank_id
        try:
            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/default/banks/{target_bank}/reflect",
                    json={"query": query},
                )
                if 200 <= resp.status_code < 300:
                    data = resp.json()
                    return {
                        "reachable": True,
                        "mode": "hindsight_live",
                        "summary": data.get("answer") or data.get("text") or "",
                    }
        except Exception:
            pass

        date_prefix: str | None = None
        if "today" in query.lower():
            date_prefix = today_ist_str()
        else:
            m_date = _DATE_HINT_RE.search(query)
            if m_date:
                date_prefix = m_date.group(1)

        filtered_hits = (
            [h for h in fts_hits if str(h.get("created_at") or "").startswith(date_prefix)]
            if date_prefix
            else fts_hits
        )

        expense_note = ""
        if any(k in query.lower() for k in ("spend", "spent", "expense", "receipt", "cost", "inr", "rupee", "order")):
            try:
                async with self.db.connect() as conn:
                    if date_prefix:
                        row = await (
                            await conn.execute(
                                "SELECT COUNT(*) AS cnt, COALESCE(SUM(amount_inr), 0) AS total FROM expenses_ledger WHERE transaction_date LIKE ?",
                                (f"{date_prefix}%",),
                            )
                        ).fetchone()
                    else:
                        row = await (
                            await conn.execute(
                                "SELECT COUNT(*) AS cnt, COALESCE(SUM(amount_inr), 0) AS total FROM expenses_ledger"
                            )
                        ).fetchone()
                    if row and int(row["cnt"]) > 0:
                        expense_note = f" Matched {int(row['cnt'])} SnapReceipt expense(s) totaling INR {float(row['total']):,.2f}."
            except Exception:
                expense_note = ""

        if filtered_hits:
            citations = ", ".join(
                f"{hit['title']} [{hit.get('source_module', 'memory')}]"
                for hit in filtered_hits[:3]
            )
            summary = (
                f"Hindsight container is offline ({self.base_url}). "
                f"Showing {len(filtered_hits)} matching record(s) from SQLite FTS5 and Obsidian: {citations}.{expense_note}"
            )
        else:
            summary = (
                f"Hindsight container is offline ({self.base_url}) and no local SQLite FTS5 "
                f"records matched this query yet.{expense_note}"
            )
        return {
            "reachable": False,
            "mode": "fallback_fts5",
            "summary": summary,
        }

    async def list_queue(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                """
                SELECT queue_id, bank_id, content_text, metadata_json, status, created_at, synced_at
                FROM hindsight_sync_queue
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = await cur.fetchall()
            result = []
            for row in rows:
                item = dict(row)
                try:
                    item["metadata"] = json.loads(item.pop("metadata_json"))
                except Exception:
                    item["metadata"] = {}
                result.append(item)
            return result

    async def pending_count(self) -> int:
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT COUNT(*) FROM hindsight_sync_queue WHERE status = 'PENDING';")
            ).fetchone()
            return int(row[0]) if row else 0

    async def flush_queue(self) -> dict[str, Any]:
        async with self._flush_lock:
            pending = await self.pending_count()
            if self.power_on_battery:
                return {
                    "hindsight_reachable": False,
                    "paused_power": True,
                    "attempted": 0,
                    "synced": 0,
                    "remaining": pending,
                    "message": f"Hindsight sync paused while running on BATTERY_UPS ({pending} item(s) queued).",
                }
            health = await self.health_check()
            if not health["reachable"]:
                return {
                    "hindsight_reachable": False,
                    "attempted": 0,
                    "synced": 0,
                    "remaining": pending,
                    "message": f"Hindsight is not reachable at {self.base_url}. {pending} item(s) remain safely queued in SQLite.",
                }

            attempted = 0
            synced = 0
            async with self.db.connect() as conn:
                cur = await conn.execute(
                    "SELECT queue_id, bank_id, content_text, metadata_json FROM hindsight_sync_queue WHERE status = 'PENDING' ORDER BY created_at ASC"
                )
                rows = [dict(r) for r in await cur.fetchall()]

            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                for row in rows:
                    attempted += 1
                    try:
                        metadata = json.loads(row["metadata_json"])
                    except Exception:
                        metadata = {}
                    try:
                        resp = await client.post(
                            f"{self.base_url}/v1/default/banks/{row['bank_id']}/memories",
                            json={
                                "bank_id": row["bank_id"],
                                "content": row["content_text"],
                                "metadata": metadata,
                            },
                        )
                        if 200 <= resp.status_code < 300:
                            async with self.db.connect() as conn:
                                await conn.execute(
                                    "UPDATE hindsight_sync_queue SET status = 'SYNCED', synced_at = ? WHERE queue_id = ?",
                                    (now_ist_iso(), row["queue_id"]),
                                )
                                await conn.commit()
                            synced += 1
                    except Exception:
                        break

            remaining = await self.pending_count()
            return {
                "hindsight_reachable": True,
                "attempted": attempted,
                "synced": synced,
                "remaining": remaining,
                "message": f"Synced {synced} of {attempted} queued memory item(s) to Hindsight.",
            }
