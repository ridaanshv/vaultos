from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
from typing import Any
import uuid

import httpx
from ulid import ULID

from core.config import IST, VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from modules.clipdrop.parser import (
    MAX_CLIP_TTL_SECONDS,
    detect_clip_metadata,
    verify_image_magic_bytes,
)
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
_UUID_V4_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_LIVE_IMAGE_EXT_BY_MIME: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
_LIVE_MAX_CLIPS = 100
_MAX_SSE_SUBSCRIBERS = 50
_UNSET = object()


def contains_likely_secret(text: str) -> bool:
    for pattern in _SECRET_HEURISTIC_PATTERNS:
        if pattern.search(text):
            return True
    return False


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _is_live_expired(item: dict[str, Any]) -> bool:
    if item.get("pinned"):
        return False
    dt = _parse_iso_utc(item.get("expiresAt"))
    if dt is None:
        return False
    return dt <= datetime.now(timezone.utc)


class ClipDropService:
    """MOD-02 ClipDrop with SSE broadcast, TTL expiry sweeper, OTP/URL auto-detect, and live bridge."""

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
        self._live_lock = asyncio.Lock()
        self._sse_subscribers: set[tuple[asyncio.Queue[dict[str, Any]], str]] = set()
        self._sweeper_task: asyncio.Task[None] | None = None

    def subscribe_sse(self, role: str) -> tuple[asyncio.Queue[dict[str, Any]], str]:
        if len(self._sse_subscribers) >= _MAX_SSE_SUBSCRIBERS:
            raise RuntimeError("Too many active ClipDrop stream connections.")
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        entry = (q, role)
        self._sse_subscribers.add(entry)
        return entry

    def unsubscribe_sse(self, entry: tuple[asyncio.Queue[dict[str, Any]], str]) -> None:
        self._sse_subscribers.discard(entry)

    def redact_clip_for_role(self, clip: dict[str, Any], role: str) -> dict[str, Any]:
        if role == "ADMIN":
            return clip
        return {
            **clip,
            "file_path": None,
            "has_file": bool(clip.get("has_file") or clip.get("file_path")),
        }

    def _broadcast_sse(self, event_name: str, payload: dict[str, Any], *, admin_only: bool = False) -> None:
        admin_msg = {"event": event_name, "data": payload}
        for q, sub_role in list(self._sse_subscribers):
            if admin_only and sub_role != "ADMIN":
                continue
            if sub_role != "ADMIN" and isinstance(payload.get("clip"), dict):
                msg = {
                    "event": event_name,
                    "data": {**payload, "clip": self.redact_clip_for_role(payload["clip"], sub_role)},
                }
            else:
                msg = admin_msg
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                pass

    def start_sweeper(self, interval_seconds: float = 15.0) -> None:
        if self._sweeper_task is not None:
            return

        async def _loop() -> None:
            while True:
                try:
                    await asyncio.sleep(interval_seconds)
                    await self.prune_expired()
                except asyncio.CancelledError:
                    break
                except Exception:
                    continue

        self._sweeper_task = asyncio.create_task(_loop(), name="clipdrop-expiry-sweeper")

    async def stop_sweeper(self) -> None:
        if self._sweeper_task is not None:
            self._sweeper_task.cancel()
            try:
                await self._sweeper_task
            except asyncio.CancelledError:
                pass
            self._sweeper_task = None

    async def prune_expired(self) -> list[str]:
        now_utc = datetime.now(timezone.utc)
        expired_rows: list[dict[str, Any]] = []
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT clip_id, file_path, is_clipboard_auto, expires_at FROM clips WHERE is_pinned = 0 AND expires_at IS NOT NULL"
            )
            for r in await cur.fetchall():
                dt = _parse_iso_utc(r["expires_at"])
                if dt is not None and dt <= now_utc:
                    expired_rows.append(dict(r))

            for row in expired_rows:
                await conn.execute("DELETE FROM clips WHERE clip_id = ?", (row["clip_id"],))
            if expired_rows:
                await conn.commit()

        deleted_ids: list[str] = []
        for row in expired_rows:
            cid = str(row["clip_id"])
            if row.get("file_path"):
                fp = Path(str(row["file_path"]))
                if fp.exists() and fp.is_file():
                    fp.unlink(missing_ok=True)
            await self.db.delete_fts(f"clip:{cid}")
            deleted_ids.append(cid)
            self._broadcast_sse(
                "clip:deleted",
                {"clip_id": cid, "reason": "expired"},
                admin_only=bool(row.get("is_clipboard_auto")),
            )
        return deleted_ids

    @property
    def _live_dir(self) -> Path | None:
        return self.config.clipdrop_live_path

    @property
    def _live_data_file(self) -> Path | None:
        return (self._live_dir / "data" / "clips.json") if self._live_dir else None

    @property
    def _live_blobs_dir(self) -> Path | None:
        return (self._live_dir / "data" / "blobs") if self._live_dir else None

    @property
    def _live_api_url(self) -> str:
        return self.config.storage.clipdrop_server_url.strip().rstrip("/")

    def _live_api_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._live_api_url:
            headers["Origin"] = self._live_api_url
        token = os.environ.get("CLIPDROP_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _is_live_api_online(self) -> bool:
        if not self._live_api_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=0.6) as client:
                r = await client.get(f"{self._live_api_url}/api/health", headers=self._live_api_headers())
                return r.status_code == 200
        except Exception:
            return False

    async def get_bridge_status(self, role: str) -> dict[str, Any]:
        live_dir = self._live_dir
        if live_dir is None:
            return {
                "live_connected": False,
                "mode": "internal_sqlite",
                "live_dir": None,
                "server_url": None,
                "server_online": False,
            }
        api_online = await self._is_live_api_online()
        disk_ok = live_dir.exists()
        mode = "live_api" if api_online else ("live_disk" if disk_ok else "live_offline")
        return {
            "live_connected": api_online or disk_ok,
            "mode": mode,
            "live_dir": str(live_dir) if role == "ADMIN" else None,
            "server_url": self._live_api_url if (role == "ADMIN" and self._live_api_url) else None,
            "server_online": api_online,
        }

    def _read_live_json_sync(self) -> list[dict[str, Any]]:
        data_file = self._live_data_file
        if not data_file or not data_file.exists():
            return []
        try:
            parsed = json.loads(data_file.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(parsed, list):
                return []
            return [c for c in parsed if isinstance(c, dict) and _UUID_V4_RE.match(str(c.get("id") or "")) and not _is_live_expired(c)]
        except Exception:
            return []

    def _write_live_json_sync(self, items: list[dict[str, Any]]) -> None:
        data_file = self._live_data_file
        if not data_file:
            return
        data_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = data_file.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(items[:_LIVE_MAX_CLIPS], indent=2) + "\n", encoding="utf-8")
        try:
            os.replace(tmp, data_file)
        except OSError:
            data_file.write_text(json.dumps(items[:_LIVE_MAX_CLIPS], indent=2) + "\n", encoding="utf-8")
            tmp.unlink(missing_ok=True)

    def _normalize_live_item(self, item: dict[str, Any]) -> dict[str, Any]:
        clip_id = str(item["id"])
        raw_type = str(item.get("type") or "text").lower()
        blobs_dir = self._live_blobs_dir
        blob_file = str(item.get("blobFile") or item.get("blobPath") or "").strip()
        file_path: str | None = None
        if raw_type == "image" and blobs_dir:
            if blob_file:
                cand = (blobs_dir / Path(blob_file).name).resolve()
                if cand.is_relative_to(blobs_dir.resolve()) and cand.exists():
                    file_path = str(cand)
            if not file_path:
                for ext in ("png", "jpg", "webp", "gif"):
                    cand = blobs_dir / f"{clip_id}.{ext}"
                    if cand.exists():
                        file_path = str(cand)
                        break

        if raw_type == "url":
            clip_type = "URL"
        elif raw_type == "image":
            clip_type = "IMAGE"
        else:
            clip_type = "TEXT"

        content = "" if raw_type == "image" else str(item.get("content") or "")
        label = str(item.get("label") or item.get("title") or "").strip()
        otp_val = str(item.get("otp") or "").strip() or None
        url_val = str(item.get("url") or "").strip() or None
        if not otp_val and raw_type == "otp" and content:
            try:
                otp_val = detect_clip_metadata(content, "AUTO").get("otp_code")
            except Exception:
                otp_val = None

        if label:
            title = label
        elif raw_type == "otp" and otp_val:
            title = f"OTP {otp_val}"
        elif raw_type == "image":
            title = f"Image {clip_id[:8]}"
        else:
            title = (content.splitlines()[0] if content else clip_id[:8])[:80]

        mime = str(item.get("imageMime") or ("text/uri-list" if clip_type == "URL" else "text/plain"))
        size_bytes = int(item.get("imageSize") or len(content.encode("utf-8")))
        return {
            "clip_id": clip_id,
            "clip_type": clip_type,
            "live_type": raw_type,
            "title": title,
            "text_content": None if raw_type == "image" else content,
            "file_path": file_path,
            "mime_type": mime,
            "size_bytes": size_bytes,
            "content_hash": sha256_bytes((content or clip_id).encode("utf-8")),
            "otp_code": otp_val,
            "detected_url": url_val,
            "is_otp": bool(otp_val or raw_type == "otp"),
            "source_node": str(item.get("device") or "ClipDrop"),
            "is_pinned": bool(item.get("pinned")),
            "is_clipboard_auto": False,
            "has_file": bool(file_path),
            "created_at": str(item.get("createdAt") or now_ist_iso()),
            "expires_at": item.get("expiresAt"),
        }

    async def _fetch_live_raw_items(self) -> list[dict[str, Any]]:
        if await self._is_live_api_online():
            try:
                async with httpx.AsyncClient(timeout=1.5) as client:
                    r = await client.get(
                        f"{self._live_api_url}/api/clips?compact=1",
                        headers=self._live_api_headers(),
                    )
                    if r.status_code == 200:
                        data = r.json()
                        clips = data.get("clips")
                        if isinstance(clips, list):
                            return [c for c in clips if isinstance(c, dict) and _UUID_V4_RE.match(str(c.get("id") or ""))]
            except Exception:
                pass
        return await asyncio.to_thread(self._read_live_json_sync)

    async def _sync_live_to_cache(self) -> list[dict[str, Any]]:
        """Mirror non-OTP live ClipDrop items into SQLite clips + FTS5 so VaultGate/Omnibar/DocForge stay unified."""
        if self._live_dir is None:
            return []
        raw_items = await self._fetch_live_raw_items()
        normalized = [self._normalize_live_item(item) for item in raw_items]
        non_otp = [c for c in normalized if c["live_type"] != "otp" and not c["otp_code"]]
        otp_items = [c for c in normalized if c["live_type"] == "otp" or c["otp_code"]]
        live_ids = {c["clip_id"] for c in non_otp}

        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT clip_id FROM clips WHERE is_clipboard_auto = 0")
            existing_ids = {str(r["clip_id"]) for r in await cur.fetchall()}
            known_nodes = {
                str(r["node_id"])
                for r in await (await conn.execute("SELECT node_id FROM tailnet_devices")).fetchall()
            }

            for stale_id in existing_ids:
                if _UUID_V4_RE.match(stale_id) and stale_id not in live_ids:
                    await conn.execute("DELETE FROM clips WHERE clip_id = ?", (stale_id,))
                    await self.db.delete_fts(f"clip:{stale_id}")

            for c in non_otp:
                fk_source_node = c["source_node"] if c["source_node"] in known_nodes else None
                await conn.execute(
                    """
                    INSERT INTO clips (
                        clip_id, clip_type, title, text_content, file_path, mime_type,
                        content_hash, otp_code, detected_url, is_pinned, is_clipboard_auto, source_node, created_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    ON CONFLICT(clip_id) DO UPDATE SET
                        clip_type = excluded.clip_type,
                        title = excluded.title,
                        text_content = excluded.text_content,
                        file_path = excluded.file_path,
                        mime_type = excluded.mime_type,
                        otp_code = excluded.otp_code,
                        detected_url = excluded.detected_url,
                        is_pinned = excluded.is_pinned,
                        source_node = excluded.source_node,
                        expires_at = excluded.expires_at
                    """,
                    (
                        c["clip_id"],
                        c["clip_type"],
                        c["title"],
                        c["text_content"],
                        c["file_path"],
                        c["mime_type"],
                        c["content_hash"],
                        c.get("otp_code"),
                        c.get("detected_url"),
                        1 if c["is_pinned"] else 0,
                        fk_source_node,
                        c["created_at"],
                        c["expires_at"],
                    ),
                )
            await conn.commit()

        for c in non_otp:
            body_text = c["text_content"] or f"ClipDrop {c['clip_type']} {c['title']}"
            if not contains_likely_secret(body_text):
                await self.db.upsert_fts(
                    item_id=f"clip:{c['clip_id']}",
                    source_module="clip",
                    title=c["title"],
                    body_text=body_text,
                    tags=f"clip {c['clip_type'].lower()}",
                    created_at=c["created_at"],
                )
        return otp_items

    def _compute_expires_at(
        self,
        *,
        pinned: bool,
        ttl_seconds: int | None,
        auto_ttl_seconds: int | None,
        is_clipboard_auto: bool,
    ) -> str | None:
        if pinned:
            return None
        if is_clipboard_auto and ttl_seconds is None:
            return (datetime.now(IST) + timedelta(days=30)).isoformat(timespec="seconds")
        if ttl_seconds is not None:
            if ttl_seconds <= 0:
                return None
            clamped = min(int(ttl_seconds), MAX_CLIP_TTL_SECONDS)
            return (datetime.now(timezone.utc) + timedelta(seconds=clamped)).isoformat().replace("+00:00", "Z")
        if auto_ttl_seconds and auto_ttl_seconds > 0:
            return (datetime.now(timezone.utc) + timedelta(seconds=auto_ttl_seconds)).isoformat().replace("+00:00", "Z")
        return None

    async def create_text_clip(
        self,
        clip_type: str,
        text_content: str,
        source_node: str,
        title: str | None = None,
        is_clipboard_auto: bool = False,
        auto_pipeline: bool = False,
        ttl_seconds: int | None = None,
        pinned: bool = False,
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

        if is_clipboard_auto:
            meta = {
                "clip_type": "TEXT",
                "text_content": clean_text,
                "otp_code": None,
                "detected_url": None,
                "auto_ttl_seconds": None,
            }
        else:
            meta = detect_clip_metadata(clean_text, clip_type)

        resolved_clip_type = meta["clip_type"]
        otp_code = meta["otp_code"]
        detected_url = meta["detected_url"]
        expires_at = self._compute_expires_at(
            pinned=pinned,
            ttl_seconds=ttl_seconds,
            auto_ttl_seconds=meta["auto_ttl_seconds"],
            is_clipboard_auto=is_clipboard_auto,
        )

        if self._live_dir is not None and not is_clipboard_auto:
            live_type = "otp" if otp_code else ("url" if resolved_clip_type == "URL" else "text")
            created_live: dict[str, Any] | None = None
            if await self._is_live_api_online():
                try:
                    payload_api: dict[str, Any] = {
                        "content": clean_text,
                        "type": live_type,
                        "label": (title or "")[:120],
                        "device": source_node[:60],
                        "pinned": bool(pinned),
                    }
                    if ttl_seconds is not None:
                        payload_api["ttlSeconds"] = ttl_seconds
                    async with httpx.AsyncClient(timeout=2.0) as client:
                        resp = await client.post(
                            f"{self._live_api_url}/api/clips",
                            headers=self._live_api_headers(),
                            json=payload_api,
                        )
                        if resp.status_code == 201 and isinstance(resp.json().get("clip"), dict):
                            created_live = resp.json()["clip"]
                except Exception:
                    created_live = None

            if created_live is None:
                async with self._live_lock:
                    existing = await asyncio.to_thread(self._read_live_json_sync)
                    created_live = {
                        "id": str(uuid.uuid4()),
                        "type": live_type,
                        "content": clean_text,
                        "otp": otp_code,
                        "url": detected_url,
                        "label": (title or "")[:120],
                        "device": source_node[:60] or "VaultOS",
                        "pinned": bool(pinned),
                        "expiresAt": expires_at,
                        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    }
                    existing.insert(0, created_live)
                    await asyncio.to_thread(self._write_live_json_sync, existing)

            await self._sync_live_to_cache()
            clip_record = self._normalize_live_item(created_live)
            self._broadcast_sse("clip:created", {"clip": clip_record}, admin_only=bool(otp_code))
            await self.event_bus.emit(
                SystemEvent(
                    source_module="clipdrop",
                    event_type="CLIP_CREATED",
                    severity="INFO",
                    payload={
                        "clip_id": clip_record["clip_id"],
                        "clip_type": clip_record["clip_type"],
                        "mime_type": clip_record["mime_type"],
                        "text_content": clean_text if clip_record["clip_type"] == "URL" else "",
                        "url": detected_url or "",
                        "auto_pipeline": auto_pipeline,
                        "message": f"ClipDrop {clip_record['clip_type']} saved to live ClipDrop: '{clip_record['title'][:60]}'.",
                    },
                )
            )
            return clip_record

        clip_id = f"clp_{ULID()}"
        created_at = now_ist_iso()
        resolved_title = (title or (f"OTP {otp_code}" if otp_code else clean_text.splitlines()[0][:80])).strip()
        mime_type = "text/uri-list" if resolved_clip_type == "URL" else "text/plain"

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO clips (
                    clip_id, clip_type, title, text_content, file_path, mime_type,
                    content_hash, otp_code, detected_url, is_pinned, is_clipboard_auto, source_node, created_at, expires_at
                ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clip_id,
                    resolved_clip_type,
                    resolved_title,
                    clean_text,
                    mime_type,
                    content_hash,
                    otp_code,
                    detected_url,
                    1 if pinned else 0,
                    1 if is_clipboard_auto else 0,
                    source_node,
                    created_at,
                    expires_at,
                ),
            )
            await conn.commit()

        if not otp_code and not contains_likely_secret(clean_text):
            await self.db.upsert_fts(
                item_id=f"clip:{clip_id}",
                source_module="clip",
                title=resolved_title,
                body_text=clean_text,
                tags=f"clip {resolved_clip_type.lower()}" + (" clipboard" if is_clipboard_auto else ""),
                created_at=created_at,
            )

        clip_record = {
            "clip_id": clip_id,
            "clip_type": resolved_clip_type,
            "title": resolved_title,
            "text_content": clean_text,
            "file_path": None,
            "mime_type": mime_type,
            "otp_code": otp_code,
            "detected_url": detected_url,
            "is_otp": bool(otp_code),
            "is_pinned": bool(pinned),
            "is_clipboard_auto": is_clipboard_auto,
            "has_file": False,
            "source_node": source_node,
            "created_at": created_at,
            "expires_at": expires_at,
        }

        self._broadcast_sse("clip:created", {"clip": clip_record}, admin_only=bool(is_clipboard_auto or otp_code))
        await self.event_bus.emit(
            SystemEvent(
                source_module="clipdrop",
                event_type="CLIP_CREATED",
                severity="INFO",
                payload={
                    "clip_id": clip_id,
                    "clip_type": resolved_clip_type,
                    "mime_type": mime_type,
                    "text_content": clean_text if resolved_clip_type == "URL" else "",
                    "url": detected_url or "",
                    "auto_pipeline": auto_pipeline,
                    "message": f"ClipDrop {resolved_clip_type} saved: '{resolved_title[:60]}'.",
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
        ttl_seconds: int | None = None,
        pinned: bool = False,
    ) -> dict[str, Any]:
        safe_name = sanitize_filename(filename)
        guessed_mime, _ = mimetypes.guess_type(safe_name)
        mime_type = (content_type or guessed_mime or "application/octet-stream").split(";", 1)[0].strip().lower()
        resolved_type = clip_type
        if not resolved_type:
            if mime_type.startswith("image/"):
                resolved_type = "IMAGE"
            elif mime_type.startswith("audio/"):
                resolved_type = "AUDIO"
            else:
                resolved_type = "FILE"

        if resolved_type == "IMAGE" and mime_type in _LIVE_IMAGE_EXT_BY_MIME:
            if not verify_image_magic_bytes(data, mime_type):
                raise ValueError("Image data does not match its declared PNG/JPEG/WEBP/GIF header.")

        expires_at = self._compute_expires_at(
            pinned=pinned,
            ttl_seconds=ttl_seconds,
            auto_ttl_seconds=None,
            is_clipboard_auto=False,
        )

        if (
            self._live_dir is not None
            and resolved_type == "IMAGE"
            and mime_type in _LIVE_IMAGE_EXT_BY_MIME
            and len(data) <= 10 * 1024 * 1024
        ):
            ext = _LIVE_IMAGE_EXT_BY_MIME[mime_type]
            norm_mime = "image/jpeg" if mime_type == "image/jpg" else mime_type
            created_live: dict[str, Any] | None = None
            if await self._is_live_api_online():
                try:
                    data_uri = f"data:{norm_mime};base64,{base64.b64encode(data).decode('ascii')}"
                    async with httpx.AsyncClient(timeout=4.0) as client:
                        resp = await client.post(
                            f"{self._live_api_url}/api/clips",
                            headers=self._live_api_headers(),
                            json={
                                "content": data_uri,
                                "type": "image",
                                "label": (title or safe_name)[:120],
                                "device": source_node[:60],
                                "pinned": bool(pinned),
                            },
                        )
                        if resp.status_code == 201 and isinstance(resp.json().get("clip"), dict):
                            created_live = resp.json()["clip"]
                except Exception:
                    created_live = None

            if created_live is None:
                async with self._live_lock:
                    clip_uuid = str(uuid.uuid4())
                    blob_name = f"{clip_uuid}.{ext}"
                    blobs_dir = self._live_blobs_dir
                    assert blobs_dir is not None
                    blobs_dir.mkdir(parents=True, exist_ok=True)
                    await asyncio.to_thread((blobs_dir / blob_name).write_bytes, data)
                    existing = await asyncio.to_thread(self._read_live_json_sync)
                    created_live = {
                        "id": clip_uuid,
                        "type": "image",
                        "content": "",
                        "otp": None,
                        "url": None,
                        "label": (title or safe_name)[:120],
                        "device": source_node[:60] or "VaultOS",
                        "pinned": bool(pinned),
                        "expiresAt": expires_at,
                        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "blobFile": blob_name,
                        "imageMime": norm_mime,
                        "imageSize": len(data),
                        "imageUrl": f"/api/clips/{clip_uuid}/image",
                    }
                    existing.insert(0, created_live)
                    await asyncio.to_thread(self._write_live_json_sync, existing)

            await self._sync_live_to_cache()
            record = self._normalize_live_item(created_live)
            self._broadcast_sse("clip:created", {"clip": record})
            await self.event_bus.emit(
                SystemEvent(
                    source_module="clipdrop",
                    event_type="CLIP_CREATED",
                    severity="INFO",
                    payload={
                        "clip_id": record["clip_id"],
                        "clip_type": "IMAGE",
                        "mime_type": norm_mime,
                        "storage_path": record["file_path"] or "",
                        "file_path": record["file_path"] or "",
                        "auto_pipeline": auto_pipeline,
                        "message": f"ClipDrop IMAGE saved to live ClipDrop: '{record['title']}'.",
                    },
                )
            )
            return record

        clip_id = f"clp_{ULID()}"
        created_at = now_ist_iso()
        dest = self.config.clipdrop_storage_path / f"{clip_id}-{safe_name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(dest.write_bytes, data)

        resolved_title = (title or safe_name).strip()
        content_hash = sha256_bytes(data)

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO clips (
                    clip_id, clip_type, title, text_content, file_path, mime_type,
                    content_hash, is_pinned, is_clipboard_auto, source_node, created_at, expires_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    clip_id,
                    resolved_type,
                    resolved_title,
                    str(dest),
                    mime_type,
                    content_hash,
                    1 if pinned else 0,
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
            "otp_code": None,
            "detected_url": None,
            "is_otp": False,
            "is_pinned": bool(pinned),
            "is_clipboard_auto": False,
            "has_file": True,
            "source_node": source_node,
            "created_at": created_at,
            "expires_at": expires_at,
        }

        self._broadcast_sse("clip:created", {"clip": record})
        await self.event_bus.emit(
            SystemEvent(
                source_module="clipdrop",
                event_type="CLIP_CREATED",
                severity="INFO",
                payload={
                    "clip_id": clip_id,
                    "clip_type": resolved_type,
                    "mime_type": mime_type,
                    "storage_path": str(dest),
                    "file_path": str(dest),
                    "auto_pipeline": auto_pipeline,
                    "message": f"ClipDrop {resolved_type} uploaded: '{resolved_title}'.",
                },
            )
        )
        return record

    def _hydrate_row(self, r: dict[str, Any]) -> dict[str, Any]:
        r["is_pinned"] = bool(r["is_pinned"])
        r["is_clipboard_auto"] = bool(r["is_clipboard_auto"])
        r["has_file"] = bool(r["file_path"])
        r["is_otp"] = bool(r.get("otp_code"))
        return r

    async def list_feed(
        self,
        filter_type: str,
        role: str,
        limit: int = 50,
        search_query: str = "",
        pinned_only: bool = False,
    ) -> list[dict[str, Any]]:
        await self.prune_expired()
        otp_items: list[dict[str, Any]] = []
        if self._live_dir is not None:
            otp_items = await self._sync_live_to_cache()

        clauses: list[str] = []
        params: list[Any] = []

        if role != "ADMIN":
            clauses.append("is_clipboard_auto = 0")
            clauses.append("(otp_code IS NULL OR otp_code = '')")

        ft = filter_type.strip().lower()
        if ft == "clipboard":
            if role != "ADMIN":
                return []
            clauses.append("is_clipboard_auto = 1")
        elif ft == "otp":
            if role != "ADMIN":
                return []
            clauses.append("otp_code IS NOT NULL AND otp_code != ''")
        elif ft == "text":
            clauses.append("clip_type IN ('TEXT', 'CODE') AND is_clipboard_auto = 0")
        elif ft == "url":
            clauses.append("clip_type = 'URL'")
        elif ft == "image":
            clauses.append("clip_type IN ('IMAGE', 'FILE')")
        elif ft == "audio":
            clauses.append("clip_type = 'AUDIO'")

        if pinned_only:
            clauses.append("is_pinned = 1")

        sq = search_query.strip().lower()
        if sq:
            like = f"%{sq}%"
            clauses.append(
                "(LOWER(COALESCE(title,'')) LIKE ? OR LOWER(COALESCE(text_content,'')) LIKE ? "
                "OR LOWER(COALESCE(source_node,'')) LIKE ? OR LOWER(COALESCE(otp_code,'')) LIKE ? "
                "OR LOWER(COALESCE(detected_url,'')) LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM clips {where_sql} ORDER BY is_pinned DESC, created_at DESC LIMIT ?"
        params.append(limit)

        async with self.db.connect() as conn:
            cur = await conn.execute(sql, tuple(params))
            rows = [self._hydrate_row(dict(r)) for r in await cur.fetchall()]

        if role == "ADMIN" and otp_items and ft in {"all", "text", "otp"}:
            filtered_otp = otp_items
            if pinned_only:
                filtered_otp = [c for c in filtered_otp if c.get("is_pinned")]
            if sq:
                filtered_otp = [
                    c
                    for c in filtered_otp
                    if sq in str(c.get("title") or "").lower()
                    or sq in str(c.get("text_content") or "").lower()
                    or sq in str(c.get("otp_code") or "").lower()
                ]
            merged = filtered_otp + rows
            merged.sort(key=lambda c: (bool(c.get("is_pinned")), str(c.get("created_at") or "")), reverse=True)
            return merged[:limit]
        return rows

    async def get_latest(self, role: str, filter_type: str = "all") -> dict[str, Any] | None:
        items = await self.list_feed(filter_type=filter_type, role=role, limit=1)
        return items[0] if items else None

    async def get_clip(self, clip_id: str) -> dict[str, Any] | None:
        await self.prune_expired()
        if self._live_dir is not None and _UUID_V4_RE.match(clip_id):
            await self._sync_live_to_cache()
        async with self.db.connect() as conn:
            row = await (await conn.execute("SELECT * FROM clips WHERE clip_id = ?", (clip_id,))).fetchone()
        return self._hydrate_row(dict(row)) if row else None

    async def update_clip(
        self,
        clip_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        ttl_seconds: Any = _UNSET,
    ) -> dict[str, Any]:
        clip = await self.get_clip(clip_id)
        if not clip:
            raise FileNotFoundError("Clip not found.")

        next_title = clip["title"] if title is None else (title.strip()[:160] or clip["title"])
        next_pinned = bool(clip["is_pinned"]) if pinned is None else bool(pinned)
        next_expires = clip["expires_at"]

        if next_pinned:
            next_expires = None
        elif ttl_seconds is not _UNSET:
            if ttl_seconds is None or ttl_seconds == 0:
                next_expires = None
            else:
                clamped = min(max(int(ttl_seconds), 1), MAX_CLIP_TTL_SECONDS)
                next_expires = (datetime.now(timezone.utc) + timedelta(seconds=clamped)).isoformat().replace("+00:00", "Z")

        if self._live_dir is not None and _UUID_V4_RE.match(clip_id):
            patched_api = False
            if await self._is_live_api_online():
                try:
                    patch_body: dict[str, Any] = {}
                    if pinned is not None:
                        patch_body["pinned"] = next_pinned
                    if title is not None:
                        patch_body["label"] = next_title
                    if ttl_seconds is not _UNSET:
                        patch_body["ttlSeconds"] = ttl_seconds
                    async with httpx.AsyncClient(timeout=1.5) as client:
                        r = await client.patch(
                            f"{self._live_api_url}/api/clips/{clip_id}",
                            headers=self._live_api_headers(),
                            json=patch_body,
                        )
                        patched_api = r.status_code == 200
                except Exception:
                    patched_api = False
            if not patched_api:
                async with self._live_lock:
                    items = await asyncio.to_thread(self._read_live_json_sync)
                    for item in items:
                        if str(item.get("id") or "").lower() == clip_id.lower():
                            item["pinned"] = next_pinned
                            if title is not None:
                                item["label"] = next_title
                            item["expiresAt"] = next_expires
                            break
                    await asyncio.to_thread(self._write_live_json_sync, items)

        async with self.db.connect() as conn:
            await conn.execute(
                "UPDATE clips SET title = ?, is_pinned = ?, expires_at = ? WHERE clip_id = ?",
                (next_title, 1 if next_pinned else 0, next_expires, clip_id),
            )
            await conn.commit()

        updated = await self.get_clip(clip_id)
        if updated and not updated.get("otp_code") and not contains_likely_secret(str(updated.get("text_content") or "")):
            body_text = updated.get("text_content") or f"ClipDrop {updated['clip_type']} {updated['title']}"
            await self.db.upsert_fts(
                item_id=f"clip:{clip_id}",
                source_module="clip",
                title=str(updated["title"] or clip_id),
                body_text=str(body_text),
                tags=f"clip {str(updated['clip_type']).lower()}",
                created_at=str(updated["created_at"]),
            )
        if updated:
            self._broadcast_sse(
                "clip:updated",
                {"clip": updated},
                admin_only=bool(updated.get("is_clipboard_auto") or updated.get("otp_code")),
            )
        return updated or {**clip, "title": next_title, "is_pinned": next_pinned, "expires_at": next_expires}

    async def toggle_pin(self, clip_id: str) -> dict[str, Any]:
        clip = await self.get_clip(clip_id)
        if not clip:
            raise FileNotFoundError("Clip not found.")
        next_pin = not bool(clip["is_pinned"])
        updated = await self.update_clip(clip_id, pinned=next_pin)
        return {"clip_id": clip_id, "is_pinned": bool(updated["is_pinned"])}

    async def delete_clip(self, clip_id: str) -> dict[str, Any]:
        clip = await self.get_clip(clip_id)
        if not clip and not (self._live_dir is not None and _UUID_V4_RE.match(clip_id)):
            raise FileNotFoundError("Clip not found.")

        if self._live_dir is not None and _UUID_V4_RE.match(clip_id):
            deleted_api = False
            if await self._is_live_api_online():
                try:
                    async with httpx.AsyncClient(timeout=1.5) as client:
                        r = await client.delete(
                            f"{self._live_api_url}/api/clips/{clip_id}",
                            headers=self._live_api_headers(),
                        )
                        deleted_api = r.status_code in {200, 404}
                except Exception:
                    deleted_api = False
            if not deleted_api:
                async with self._live_lock:
                    items = await asyncio.to_thread(self._read_live_json_sync)
                    kept: list[dict[str, Any]] = []
                    for item in items:
                        if str(item.get("id") or "").lower() == clip_id.lower():
                            blob_file = str(item.get("blobFile") or "").strip()
                            if blob_file and self._live_blobs_dir:
                                cand = (self._live_blobs_dir / Path(blob_file).name).resolve()
                                if cand.is_relative_to(self._live_blobs_dir.resolve()):
                                    cand.unlink(missing_ok=True)
                        else:
                            kept.append(item)
                    await asyncio.to_thread(self._write_live_json_sync, kept)
        elif clip and clip.get("file_path"):
            fp = Path(str(clip["file_path"]))
            if fp.exists() and fp.is_file():
                fp.unlink(missing_ok=True)

        async with self.db.connect() as conn:
            await conn.execute("DELETE FROM clips WHERE clip_id = ?", (clip_id,))
            await conn.commit()
        await self.db.delete_fts(f"clip:{clip_id}")
        self._broadcast_sse("clip:deleted", {"clip_id": clip_id})
        return {"deleted": True, "clip_id": clip_id}

    async def clear_clips(self, *, clear_all: bool = False) -> dict[str, Any]:
        if self._live_dir is not None:
            async with self._live_lock:
                items = await asyncio.to_thread(self._read_live_json_sync)
                kept: list[dict[str, Any]] = []
                for item in items:
                    if not clear_all and item.get("pinned"):
                        kept.append(item)
                    else:
                        blob_file = str(item.get("blobFile") or "").strip()
                        if blob_file and self._live_blobs_dir:
                            cand = (self._live_blobs_dir / Path(blob_file).name).resolve()
                            if cand.is_relative_to(self._live_blobs_dir.resolve()):
                                cand.unlink(missing_ok=True)
                await asyncio.to_thread(self._write_live_json_sync, kept)

        async with self.db.connect() as conn:
            if clear_all:
                cur = await conn.execute("SELECT clip_id, file_path FROM clips")
                rows = [dict(r) for r in await cur.fetchall()]
                await conn.execute("DELETE FROM clips")
            else:
                cur = await conn.execute("SELECT clip_id, file_path FROM clips WHERE is_pinned = 0")
                rows = [dict(r) for r in await cur.fetchall()]
                await conn.execute("DELETE FROM clips WHERE is_pinned = 0")
            rem_row = await (await conn.execute("SELECT COUNT(*) AS cnt FROM clips")).fetchone()
            remaining = int(rem_row["cnt"]) if rem_row else 0
            await conn.commit()

        for row in rows:
            if row.get("file_path") and self._live_dir is None:
                fp = Path(str(row["file_path"]))
                if fp.exists() and fp.is_file():
                    fp.unlink(missing_ok=True)
            await self.db.delete_fts(f"clip:{row['clip_id']}")

        self._broadcast_sse("clip:cleared", {"removed_count": len(rows), "remaining_count": remaining})
        return {"cleared": True, "removed_count": len(rows), "remaining_count": remaining}

    async def ingest_pwa_share(
        self,
        *,
        title: str | None,
        text: str | None,
        url: str | None,
        file_bytes: bytes | None,
        filename: str | None,
        content_type: str | None,
        source_node: str,
    ) -> dict[str, Any]:
        if file_bytes:
            return await self.create_file_clip(
                filename=filename or "shared-image.png",
                data=file_bytes,
                source_node=source_node,
                title=title or filename,
                content_type=content_type,
            )
        parts: list[str] = []
        for raw in (url, text, title):
            s = (raw or "").strip()
            if s and s not in parts:
                parts.append(s)
        combined = "\n".join(parts).strip()
        if not combined:
            raise ValueError("Nothing shared.")
        return await self.create_text_clip(
            clip_type="AUTO",
            text_content=combined,
            source_node=source_node,
            title=title.strip() if title and title.strip() and title.strip() != combined else None,
        )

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
