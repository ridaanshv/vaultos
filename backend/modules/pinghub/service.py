from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from ulid import ULID

from core.config import now_ist_iso

_OTP_KEYWORD_RE = re.compile(
    r"(?:otp|verification\s*code|passcode|security\s*code|login\s*code|delivery\s*pin|pin|code)\D{0,16}(\b\d{4,8}\b)",
    re.IGNORECASE,
)
_OTP_FALLBACK_RE = re.compile(r"\b(\d{4,8})\b")


def extract_otp_code(text: str) -> str | None:
    m = _OTP_KEYWORD_RE.search(text)
    if m:
        return m.group(1)
    m2 = _OTP_FALLBACK_RE.search(text)
    return m2.group(1) if m2 else None


_MAX_ACTIVE_OTPS = 32
_MAX_SSE_SUBSCRIBERS = 16


class PingHubService:
    """
    MOD-10: Ephemeral 60-second RAM-only Android OTP Relay & SSE Broadcaster.
    STRICT ZERO-PERSISTENCE: Never writes to SQLite, Obsidian, Hindsight, or EventBus.
    """

    def __init__(self, ttl_seconds: int = 60) -> None:
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, dict[str, Any]] = {}
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def _purge_expired(self) -> None:
        now_m = time.monotonic()
        expired = [pid for pid, item in self._items.items() if item["_expires_mono"] <= now_m]
        for pid in expired:
            self._items.pop(pid, None)

    def _public_view(self, item: dict[str, Any]) -> dict[str, Any]:
        remaining = max(0, int(item["_expires_mono"] - time.monotonic()))
        return {
            "ping_id": item["ping_id"],
            "otp_code": item["otp_code"],
            "sender": item["sender"],
            "preview": item["preview"],
            "source_node": item["source_node"],
            "received_at": item["received_at"],
            "expires_in_seconds": remaining,
        }

    def ingest_notification(self, sender: str, text: str, source_node: str) -> dict[str, Any]:
        self._purge_expired()
        otp = extract_otp_code(text)
        if not otp:
            return {"accepted": False, "reason": "no_otp_detected"}

        if len(self._items) >= _MAX_ACTIVE_OTPS:
            oldest_id = min(self._items, key=lambda k: self._items[k]["_expires_mono"])
            self._items.pop(oldest_id, None)

        ping_id = f"otp_{ULID()}"
        item = {
            "ping_id": ping_id,
            "otp_code": otp,
            "sender": (sender or "Android Notification").strip()[:64],
            "preview": text.strip()[:160],
            "source_node": source_node,
            "received_at": now_ist_iso(),
            "_expires_mono": time.monotonic() + self.ttl_seconds,
        }
        self._items[ping_id] = item
        view = self._public_view(item)

        for q in list(self._subscribers):
            try:
                q.put_nowait({"event": "otp_received", "data": view})
            except asyncio.QueueFull:
                pass

        return {"accepted": True, "otp": view}

    def list_active(self) -> list[dict[str, Any]]:
        self._purge_expired()
        ordered = sorted(self._items.values(), key=lambda x: x["_expires_mono"], reverse=True)
        return [self._public_view(i) for i in ordered]

    def dismiss(self, ping_id: str) -> bool:
        self._purge_expired()
        return self._items.pop(ping_id, None) is not None

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        if len(self._subscribers) >= _MAX_SSE_SUBSCRIBERS:
            raise OverflowError("Maximum concurrent PingHub SSE streams reached.")
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)
