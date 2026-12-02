from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import mimetypes
import re
from pathlib import Path
from typing import Any

from ulid import ULID

from core.config import IST, VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from modules.home_vault.service import sanitize_filename
from modules.vaultgate.service import VaultGateService, generate_qr_svg

_SECRET_HEURISTIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"-----BEGIN\s+[A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9\-_\.]{20,}\b", re.IGNORECASE),
)


def contains_likely_secret(text: str) -> bool:
    for pattern in _SECRET_HEURISTIC_PATTERNS:
        if pattern.search(text):
            return True
    return False


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ClipDropService:
    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        event_bus: EventBus,
        vaultgate: VaultGateService,
    ) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.vaultgate = vaultgate

    async def create_text_clip(
        self,
        clip_type: str,
        text_content: str,
        source_node: str,
        title: str | None = None,
        is_clipboard_auto: bool = False,
        auto_pipeline: bool = False,
    ) -> dict[str, Any]:
        clean_text = text_content.strip()
        if not clean_text:
            raise ValueError("text_content cannot be empty.")

        if is_clipboard_auto and contains_likely_secret(clean_text):
            return {"status": "skipped_secret_heuristic", "skipped": True}

        content_hash = sha256_bytes(clean_text.encode("utf-8"))
        if is_clipboard_auto:
            async with self.db.connect() as conn:
                dup = await (
                    await conn.execute(
                        "SELECT clip_id FROM clips WHERE content_hash = ? AND is_clipboard_auto = 1 LIMIT 1",
                        (content_hash,),
                    )
                ).fetchone()
            if dup:
                return {"status": "duplicate_skipped", "skipped": True, "clip_id": str(dup["clip_id"])}

        clip_id = f"clp_{ULID()}"
        created_at = now_ist_iso()
        expires_at = (
            (datetime.now(IST) + timedelta(days=30)).isoformat(timespec="seconds")
            if is_clipboard_auto
            else None
        )
        resolved_title = (title or clean_text.splitlines()[0][:80]).strip()
        mime_type = "text/uri-list" if clip_type == "URL" else "text/plain"

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO clips (
                    clip_id, clip_type, title, text_content, file_path, mime_type,
                    content_hash, is_pinned, is_clipboard_auto, source_node, created_at, expires_at
                ) VALUES (?, ?, ?, ?, NULL, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    clip_id,
                    clip_type,
                    resolved_title,
                    clean_text,
                    mime_type,
                    content_hash,
                    1 if is_clipboard_auto else 0,
                    source_node,
                    created_at,
                    expires_at,
                ),
            )
            await conn.commit()

        await self.db.upsert_fts(
            item_id=f"clip:{clip_id}",
            source_module="clip",
            title=resolved_title,
            body_text=clean_text,
            tags=f"clip {clip_type.lower()}" + (" clipboard" if is_clipboard_auto else ""),
            created_at=created_at,
        )

        clip_record = {
            "clip_id": clip_id,
            "clip_type": clip_type,
            "title": resolved_title,
            "text_content": clean_text,
            "file_path": None,
            "mime_type": mime_type,
            "is_pinned": False,
            "is_clipboard_auto": is_clipboard_auto,
            "source_node": source_node,
            "created_at": created_at,
            "expires_at": expires_at,
        }

        await self.event_bus.emit(
            SystemEvent(
                source_module="clipdrop",
                event_type="CLIP_CREATED",
                severity="INFO",
                payload={
                    "clip_id": clip_id,
                    "clip_type": clip_type,
                    "mime_type": mime_type,
                    "text_content": clean_text if clip_type == "URL" else "",
                    "auto_pipeline": auto_pipeline,
                    "message": f"ClipDrop {clip_type} saved: '{resolved_title[:60]}'.",
                },
            )
        )
        return clip_record

    async def create_file_clip(
        self,
        filename: str,
        data: bytes,
        source_node: str,
        clip_type: str | None = None,
        title: str | None = None,
        content_type: str | None = None,
        auto_pipeline: bool = False,
    ) -> dict[str, Any]:
        safe_name = sanitize_filename(filename)
        clip_id = f"clp_{ULID()}"
        created_at = now_ist_iso()
        dest = self.config.clipdrop_storage_path / f"{clip_id}-{safe_name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

        guessed_mime, _ = mimetypes.guess_type(safe_name)
        mime_type = content_type or guessed_mime or "application/octet-stream"
        resolved_type = clip_type
        if not resolved_type:
            if mime_type.startswith("image/"):
                resolved_type = "IMAGE"
            elif mime_type.startswith("audio/"):
                resolved_type = "AUDIO"
            else:
                resolved_type = "FILE"

        resolved_title = (title or safe_name).strip()
        content_hash = sha256_bytes(data)

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO clips (
                    clip_id, clip_type, title, text_content, file_path, mime_type,
                    content_hash, is_pinned, is_clipboard_auto, source_node, created_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, 0, 0, ?, ?)
                """,
                (
                    clip_id,
                    resolved_type,
                    resolved_title,
                    str(dest),
                    mime_type,
                    content_hash,
                    source_node,
                    created_at,
                ),
            )
            await conn.commit()

        await self.db.upsert_fts(
            item_id=f"clip:{clip_id}",
            source_module="clip",
            title=resolved_title,
            body_text=f"ClipDrop {resolved_type} attachment {safe_name} ({mime_type}, {len(data)} bytes)",
            tags=f"clip {resolved_type.lower()}",
            created_at=created_at,
        )

        record = {
            "clip_id": clip_id,
            "clip_type": resolved_type,
            "title": resolved_title,
            "text_content": None,
            "file_path": str(dest),
            "mime_type": mime_type,
            "size_bytes": len(data),
            "is_pinned": False,
            "is_clipboard_auto": False,
            "source_node": source_node,
            "created_at": created_at,
        }

        await self.event_bus.emit(
            SystemEvent(
                source_module="clipdrop",
                event_type="CLIP_CREATED",
                severity="INFO",
                payload={
                    "clip_id": clip_id,
                    "clip_type": resolved_type,
                    "mime_type": mime_type,
                    "file_path": str(dest),
                    "auto_pipeline": auto_pipeline,
                    "message": f"ClipDrop {resolved_type} uploaded: '{resolved_title}'.",
                },
            )
        )
        return record

    async def list_feed(self, filter_type: str, role: str, limit: int = 50) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if role != "ADMIN":
            clauses.append("is_clipboard_auto = 0")

        ft = filter_type.strip().lower()
        if ft == "clipboard":
            if role != "ADMIN":
                return []
            clauses.append("is_clipboard_auto = 1")
        elif ft == "text":
            clauses.append("clip_type IN ('TEXT', 'CODE') AND is_clipboard_auto = 0")
        elif ft == "url":
            clauses.append("clip_type = 'URL'")
        elif ft == "image":
            clauses.append("clip_type IN ('IMAGE', 'FILE')")
        elif ft == "audio":
            clauses.append("clip_type = 'AUDIO'")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM clips {where_sql} ORDER BY is_pinned DESC, created_at DESC LIMIT ?"
        params.append(limit)

        async with self.db.connect() as conn:
            cur = await conn.execute(sql, tuple(params))
            rows = [dict(r) for r in await cur.fetchall()]

        for r in rows:
            r["is_pinned"] = bool(r["is_pinned"])
            r["is_clipboard_auto"] = bool(r["is_clipboard_auto"])
            r["has_file"] = bool(r["file_path"])
        return rows

    async def get_clip(self, clip_id: str) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            row = await (await conn.execute("SELECT * FROM clips WHERE clip_id = ?", (clip_id,))).fetchone()
        return dict(row) if row else None

    async def toggle_pin(self, clip_id: str) -> dict[str, Any]:
        clip = await self.get_clip(clip_id)
        if not clip:
            raise FileNotFoundError("Clip not found.")
        next_pin = 0 if int(clip["is_pinned"]) else 1
        async with self.db.connect() as conn:
            await conn.execute("UPDATE clips SET is_pinned = ? WHERE clip_id = ?", (next_pin, clip_id))
            await conn.commit()
        return {"clip_id": clip_id, "is_pinned": bool(next_pin)}

    async def delete_clip(self, clip_id: str) -> dict[str, Any]:
        clip = await self.get_clip(clip_id)
        if not clip:
            raise FileNotFoundError("Clip not found.")
        if clip.get("file_path"):
            fp = Path(str(clip["file_path"]))
            if fp.exists() and fp.is_file():
                fp.unlink(missing_ok=True)
        async with self.db.connect() as conn:
            await conn.execute("DELETE FROM clips WHERE clip_id = ?", (clip_id,))
            await conn.commit()
        await self.db.delete_fts(f"clip:{clip_id}")
        return {"deleted": True, "clip_id": clip_id}

    async def build_qr(self, clip_id: str, mode: str, created_by_node: str, tailscale_ip: str) -> dict[str, Any]:
        clip = await self.get_clip(clip_id)
        if not clip:
            raise FileNotFoundError("Clip not found.")
        if mode == "funnel":
            share = await self.vaultgate.create_share(
                share_mode="CLIP_VIEW",
                created_by_node=created_by_node,
                ttl_minutes=15,
                max_downloads=1,
                clip_id=clip_id,
                display_title=str(clip["title"] or f"Clip {clip_id[-6:]}"),
                strip_exif=True,
            )
            return {
                "clip_id": clip_id,
                "mode": "funnel",
                "url": share["public_url"],
                "target_url": share["public_url"],
                "local_url": share["local_url"],
                "share_id": share["share_id"],
                "share_token": share["token"],
                "expires_at": share["expires_at"],
                "svg": share["qr_svg"],
                "qr_svg": share["qr_svg"],
            }

        host = tailscale_ip if tailscale_ip and tailscale_ip != "external" else "127.0.0.1"
        target_url = f"http://{host}:{self.config.server.port}/clipdrop?clip={clip_id}"
        svg_str = generate_qr_svg(target_url)
        return {
            "clip_id": clip_id,
            "mode": "tailnet",
            "url": target_url,
            "target_url": target_url,
            "svg": svg_str,
            "qr_svg": svg_str,
        }
