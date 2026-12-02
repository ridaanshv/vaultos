from __future__ import annotations

import json
from typing import Any

import httpx
from ulid import ULID

from core.config import now_ist_iso
from core.database import DatabaseManager


class HindsightClient:
    """Async Tier-3 Hindsight client with SQLite offline queue and graceful FTS5 fallback."""

    def __init__(self, base_url: str, bank_id: str, db: DatabaseManager) -> None:
        self.base_url = base_url.rstrip("/")
        self.bank_id = bank_id
        self.db = db

    async def health_check(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=1.2) as client:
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
            async with httpx.AsyncClient(timeout=2.0) as client:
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
            async with httpx.AsyncClient(timeout=2.5) as client:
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
            async with httpx.AsyncClient(timeout=3.0) as client:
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

        if fts_hits:
            titles = ", ".join(hit["title"] for hit in fts_hits[:3])
            summary = (
                f"Hindsight container is offline ({self.base_url}). "
                f"Showing {len(fts_hits)} matching record(s) from SQLite FTS5 and Obsidian: {titles}."
            )
        else:
            summary = (
                f"Hindsight container is offline ({self.base_url}) and no local SQLite FTS5 "
                "records matched this query yet."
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
        health = await self.health_check()
        pending = await self.pending_count()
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
            rows = await cur.fetchall()
            async with httpx.AsyncClient(timeout=3.0) as client:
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
                            await conn.execute(
                                "UPDATE hindsight_sync_queue SET status = 'SYNCED', synced_at = ? WHERE queue_id = ?",
                                (now_ist_iso(), row["queue_id"]),
                            )
                            synced += 1
                    except Exception:
                        break
            await conn.commit()

        remaining = await self.pending_count()
        return {
            "hindsight_reachable": True,
            "attempted": attempted,
            "synced": synced,
            "remaining": remaining,
            "message": f"Synced {synced} of {attempted} queued memory item(s) to Hindsight.",
        }
