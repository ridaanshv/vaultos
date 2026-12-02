from __future__ import annotations

from collections import deque
import hashlib
import hmac
import secrets
import time
from typing import Any

import httpx

from core.config import VaultOSConfig, now_ist_iso
from core.event_bus import EventBus, SystemEvent

_BLOCKED_NOTIFICATION_MODULES = frozenset({"deaddrop", "pinghub"})


class NotifierService:
    """SPINE-04: Offline Push & Two-Way Alert Bridge with HMAC-signed callback action tokens."""

    def __init__(self, config: VaultOSConfig, event_bus: EventBus) -> None:
        self.config = config
        self.event_bus = event_bus
        self._hmac_key = secrets.token_bytes(32)
        self._dispatches: deque[dict[str, Any]] = deque(maxlen=50)
        self.event_bus.subscribe(self.on_system_event)

    def make_action_token(self, action: str, target: str = "", ttl_seconds: int = 900) -> str:
        exp = int(time.time()) + ttl_seconds
        payload = f"{action}|{target}|{exp}"
        sig = hmac.new(self._hmac_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{action}|{target}|{exp}|{sig}"

    def verify_action_token(self, token: str) -> tuple[str, str] | None:
        try:
            action, target, exp_s, sig = token.split("|", 3)
            exp = int(exp_s)
            if exp < int(time.time()):
                return None
            payload = f"{action}|{target}|{exp}"
            expected = hmac.new(self._hmac_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, expected):
                return None
            return action, target
        except Exception:
            return None

    async def on_system_event(self, event: SystemEvent) -> None:
        if event.source_module.lower() in _BLOCKED_NOTIFICATION_MODULES:
            return
        if event.severity not in {"WARN", "CRITICAL"}:
            return
        msg = str(event.payload.get("message") or event.event_type)
        await self.dispatch(
            title=f"[{event.severity}] {event.source_module}: {event.event_type}",
            message=msg,
            severity=event.severity,
            source_module=event.source_module,
        )

    async def dispatch(
        self,
        title: str,
        message: str,
        severity: str = "WARN",
        source_module: str = "spine",
    ) -> dict[str, Any]:
        if source_module.lower() in _BLOCKED_NOTIFICATION_MODULES:
            return {"status": "blocked_secret_module"}

        channels: list[str] = []
        ntfy_url = self.config.notifier.ntfy_url.strip()
        if ntfy_url and ntfy_url.startswith(("http://", "https://")):
            try:
                topic = self.config.notifier.ntfy_topic.strip() or "vaultos-alerts"
                target_url = f"{ntfy_url.rstrip('/')}/{topic}"
                async with httpx.AsyncClient(timeout=4.0) as client:
                    await client.post(
                        target_url,
                        content=message.encode("utf-8"),
                        headers={"Title": title[:120], "Priority": "high" if severity == "CRITICAL" else "default"},
                    )
                channels.append("ntfy")
            except Exception:
                channels.append("ntfy_failed")

        tg_token = self.config.notifier.telegram_bot_token.strip()
        tg_chat = self.config.notifier.telegram_chat_id.strip()
        if tg_token and tg_chat:
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    await client.post(
                        f"https://api.telegram.org/bot{tg_token}/sendMessage",
                        json={"chat_id": tg_chat, "text": f"{title}\n{message}"},
                    )
                channels.append("telegram")
            except Exception:
                channels.append("telegram_failed")

        record = {
            "timestamp": now_ist_iso(),
            "severity": severity,
            "source_module": source_module,
            "title": title[:160],
            "message": message[:500],
            "channels": channels or ["local_ring_buffer"],
        }
        self._dispatches.appendleft(record)
        return record

    def list_dispatches(self, limit: int = 30) -> list[dict[str, Any]]:
        return list(self._dispatches)[:limit]
