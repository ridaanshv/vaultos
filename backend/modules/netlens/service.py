from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import ipaddress
import re
import socket
import struct
import time
from pathlib import Path
from typing import Any

import httpx
from ulid import ULID

from core.config import IST, VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from modules.netlens.dns_wire import (
    QTYPE_BY_NAME,
    QTYPE_NAMES,
    build_dns_error_response,
    build_dns_query,
    build_dns_response,
    extract_first_dns_ip,
    parse_dns_question,
)

_DOMAIN_PATTERN_RE = re.compile(r"^[a-z0-9._-]{1,253}$")
_BUILTIN_LOCAL_DOMAINS = frozenset({"vault.tail", "clip.tail", "docs.tail", "vaultos.tail"})
_MAX_QUERY_ROWS = 10_000


def normalize_domain_pattern(raw: str) -> str:
    clean = raw.strip().lower().strip(".")
    if clean.startswith("*."):
        clean = clean[2:]
    if not clean or "." not in clean or ".." in clean or not _DOMAIN_PATTERN_RE.match(clean):
        raise ValueError("Domain pattern must be a valid hostname (e.g. example.com or *.ads.example.com).")
    return clean


def _load_hosts_file_sync(path: Path) -> set[str]:
    domains: set[str] = set()
    if not path.exists() or not path.is_file() or path.is_symlink():
        return domains
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        clean = line.split("#", 1)[0].strip()
        if not clean:
            continue
        parts = clean.split()
        candidate = parts[1] if len(parts) >= 2 and parts[0] in {"0.0.0.0", "127.0.0.1", "::", "::1"} else parts[0]
        candidate = candidate.strip().lower().strip(".")
        if candidate and "." in candidate and candidate not in {"localhost", "localhost.localdomain"}:
            domains.add(candidate)
    return domains


class _NetLensUDPProtocol(asyncio.DatagramProtocol):
    def __init__(self, service: NetLensService, max_inflight: int = 64) -> None:
        self.service = service
        self.transport: asyncio.DatagramTransport | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._max_inflight = max(1, max_inflight)

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def connection_lost(self, exc: Exception | None) -> None:
        for task in list(self._tasks):
            if not task.done():
                task.cancel()
        self._tasks.clear()

    def _safe_sendto(self, payload: bytes, addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        try:
            self.transport.sendto(payload, addr)
        except OSError:
            pass

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        if len(self._tasks) >= self._max_inflight:
            try:
                tx_id, _domain, _qt, _qc, question_slice = parse_dns_question(data)
                self._safe_sendto(build_dns_error_response(tx_id, question_slice, rcode=5), addr)
            except ValueError:
                pass
            return
        task = asyncio.create_task(self._handle(data, addr))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, data: bytes, addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        try:
            tx_id, domain, qtype_int, _qclass, question_slice = parse_dns_question(data)
        except ValueError:
            if len(data) >= 12:
                tx_id, flags = struct.unpack("!HH", data[:4])
                if (flags & 0x8000) == 0:
                    self._safe_sendto(build_dns_error_response(tx_id, b"", rcode=1), addr)
            return

        qtype_name = QTYPE_NAMES.get(qtype_int, f"TYPE{qtype_int}")
        client_ip = addr[0]
        try:
            result = await self.service.resolve_and_record(
                domain=domain,
                qtype=qtype_name,
                client_ip=client_ip,
                raw_query_packet=data,
            )
            wire_resp = result.get("wire_response")
            if isinstance(wire_resp, (bytes, bytearray)):
                self._safe_sendto(bytes(wire_resp), addr)
            elif str(result["action"]) == "ALLOWED":
                self._safe_sendto(build_dns_error_response(tx_id, question_slice, rcode=2), addr)
            else:
                fallback = build_dns_response(
                    tx_id=tx_id,
                    question_slice=question_slice,
                    qtype=qtype_int,
                    action=str(result["action"]),
                    ip_str=result.get("resolved_ip"),
                )
                self._safe_sendto(fallback, addr)
        except ValueError:
            self._safe_sendto(build_dns_error_response(tx_id, question_slice, rcode=3), addr)
        except Exception:
            self._safe_sendto(build_dns_error_response(tx_id, question_slice, rcode=2), addr)


class NetLensService:
    """MOD-04: Tailscale DNS Sinkhole, DoH Forwarder, Analytics & Focus-Mode Network Shield."""

    def __init__(self, config: VaultOSConfig, db: DatabaseManager, event_bus: EventBus) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus

        self._tracker_domains: set[str] = set()
        self._focus_domains: set[str] = set()
        self._custom_allow: set[str] = set()
        self._custom_block_always: set[str] = set()
        self._custom_block_focus: set[str] = set()
        self._custom_rewrites: dict[str, str] = {}

        self._focus_until_mono: float = 0.0
        self._focus_until_iso: str | None = None
        self._insert_counter: int = 0

        self._udp_transport: asyncio.DatagramTransport | None = None
        self.udp_listening: bool = False
        self.udp_bound_host: str | None = None
        self.udp_bound_port: int | None = None
        self.udp_status_message: str = "Disabled in config (policy & DoH resolver active via API)"

    async def initialize(self) -> None:
        await self.reload_blocklists()
        await self.reload_custom_rules()
        if self.config.netlens.enable_udp_listener:
            try:
                await self.start_udp_server(self.config.netlens.bind_host, self.config.netlens.bind_port)
            except OSError as exc:
                self.udp_listening = False
                self.udp_status_message = f"UDP listener bind failed ({exc}); API resolver still active"

    async def stop(self) -> None:
        await self.stop_udp_server()

    async def start_udp_server(self, host: str = "127.0.0.1", port: int = 5353) -> tuple[str, int]:
        await self.stop_udp_server()
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _NetLensUDPProtocol(self),
            local_addr=(host, port),
        )
        self._udp_transport = transport
        sockname = transport.get_extra_info("sockname")
        self.udp_listening = True
        self.udp_bound_host = str(sockname[0]) if sockname else host
        self.udp_bound_port = int(sockname[1]) if sockname else port
        self.udp_status_message = f"Listening UDP on {self.udp_bound_host}:{self.udp_bound_port}"
        return self.udp_bound_host, self.udp_bound_port

    async def stop_udp_server(self) -> None:
        if self._udp_transport is not None:
            self._udp_transport.close()
            self._udp_transport = None
        self.udp_listening = False

    async def reload_blocklists(self) -> dict[str, int]:
        bdir = self.config.blocklists_path
        tracker_path = bdir / "default_tracker_hosts.txt"
        focus_path = bdir / "focus_mode_domains.txt"
        self._tracker_domains = await asyncio.to_thread(_load_hosts_file_sync, tracker_path)
        self._focus_domains = await asyncio.to_thread(_load_hosts_file_sync, focus_path)
        return {
            "tracker_domains": len(self._tracker_domains),
            "focus_domains": len(self._focus_domains),
        }

    async def reload_custom_rules(self) -> None:
        allow: set[str] = set()
        block_always: set[str] = set()
        block_focus: set[str] = set()
        rewrites: dict[str, str] = {}

        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT domain_pattern, rule_type, target_ip FROM netlens_custom_rules WHERE is_enabled = 1"
            )
            for row in await cur.fetchall():
                pat = str(row["domain_pattern"]).strip().lower().strip(".")
                rtype = str(row["rule_type"])
                tip = str(row["target_ip"] or "").strip()
                if rtype == "ALLOW":
                    allow.add(pat)
                elif rtype == "BLOCK_ALWAYS":
                    block_always.add(pat)
                elif rtype == "BLOCK_FOCUS_MODE":
                    block_focus.add(pat)
                elif rtype == "REWRITE_IP" and tip:
                    rewrites[pat] = tip

        self._custom_allow = allow
        self._custom_block_always = block_always
        self._custom_block_focus = block_focus
        self._custom_rewrites = rewrites

    def is_focus_active(self) -> bool:
        if self._focus_until_mono <= 0.0:
            return False
        if time.monotonic() >= self._focus_until_mono:
            self._focus_until_mono = 0.0
            self._focus_until_iso = None
            return False
        return True

    def focus_status(self) -> dict[str, Any]:
        active = self.is_focus_active()
        remaining = max(0, int(self._focus_until_mono - time.monotonic())) if active else 0
        return {
            "active": active,
            "remaining_seconds": remaining,
            "expires_at": self._focus_until_iso if active else None,
        }

    async def set_focus_mode(self, enabled: bool, duration_minutes: int = 60) -> dict[str, Any]:
        if enabled:
            mins = max(1, min(int(duration_minutes), 720))
            self._focus_until_mono = time.monotonic() + (mins * 60)
            self._focus_until_iso = (datetime.now(IST) + timedelta(minutes=mins)).isoformat(timespec="seconds")
            msg = f"NetLens Focus-Mode Network Shield enabled for {mins} minute(s)."
        else:
            self._focus_until_mono = 0.0
            self._focus_until_iso = None
            msg = "NetLens Focus-Mode Network Shield disabled."

        await self.event_bus.emit(
            SystemEvent(
                source_module="netlens",
                event_type="FOCUS_MODE_CHANGED",
                severity="INFO",
                payload={"enabled": enabled, "duration_minutes": duration_minutes if enabled else 0, "message": msg},
            )
        )
        return self.focus_status()

    @staticmethod
    def _domain_candidates(domain: str) -> list[str]:
        parts = domain.strip().lower().strip(".").split(".")
        if len(parts) < 2:
            return [domain.strip().lower().strip(".")]
        return [".".join(parts[i:]) for i in range(len(parts) - 1)]

    def evaluate_domain(self, raw_domain: str) -> tuple[str, str | None, str]:
        """
        Evaluate NetLens policy for a domain using O(1) suffix walk.
        Returns (action, resolved_ip, matched_rule_reason).
        """
        domain = raw_domain.strip().lower().strip(".")
        candidates = self._domain_candidates(domain)

        for cand in candidates:
            if cand in self._custom_allow:
                return "ALLOWED", None, f"custom_allow:{cand}"

        for cand in candidates:
            if cand in self._custom_rewrites:
                return "LOCAL_REWRITE", self._custom_rewrites[cand], f"custom_rewrite:{cand}"

        if domain in _BUILTIN_LOCAL_DOMAINS:
            return "LOCAL_REWRITE", self.config.netlens.local_rewrite_ip, f"builtin_tailnet:{domain}"

        for cand in candidates:
            if cand in self._custom_block_always:
                return "BLOCKED_LIST", "0.0.0.0", f"custom_block:{cand}"
            if cand in self._tracker_domains:
                return "BLOCKED_LIST", "0.0.0.0", f"tracker_blocklist:{cand}"

        if self.is_focus_active():
            for cand in candidates:
                if cand in self._custom_block_focus:
                    return "BLOCKED_FOCUS", "0.0.0.0", f"custom_focus:{cand}"
                if cand in self._focus_domains:
                    return "BLOCKED_FOCUS", "0.0.0.0", f"focus_shield:{cand}"

        return "ALLOWED", None, "upstream_allowed"

    async def _forward_doh(self, query_packet: bytes) -> tuple[bytes | None, float | None]:
        doh_url = self.config.netlens.doh_url.strip()
        if not doh_url or not doh_url.startswith("https://"):
            return None, None
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.post(
                    doh_url,
                    content=query_packet,
                    headers={
                        "Content-Type": "application/dns-message",
                        "Accept": "application/dns-message",
                    },
                )
                if resp.status_code == 200 and len(resp.content) <= 4096:
                    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                    return resp.content, elapsed_ms
        except Exception:
            pass
        return None, None

    async def _lookup_client_hostname(self, client_ip: str) -> str | None:
        async with self.db.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT hostname FROM tailnet_devices WHERE tailscale_ip = ?",
                    (client_ip,),
                )
            ).fetchone()
            return str(row["hostname"]) if row else None

    async def resolve_and_record(
        self,
        domain: str,
        qtype: str = "A",
        client_ip: str = "127.0.0.1",
        client_hostname: str | None = None,
        raw_query_packet: bytes | None = None,
        perform_upstream: bool = True,
    ) -> dict[str, Any]:
        clean_domain = normalize_domain_pattern(domain)
        qtype_upper = qtype.strip().upper() or "A"
        qtype_int = QTYPE_BY_NAME.get(qtype_upper, 1)

        action, resolved_ip, matched_rule = self.evaluate_domain(clean_domain)
        upstream_latency_ms: float | None = None
        wire_response: bytes | None = None

        if raw_query_packet is not None:
            tx_id, _dom, parsed_qt, _qc, question_slice = parse_dns_question(raw_query_packet)
            if action != "ALLOWED":
                wire_response = build_dns_response(
                    tx_id=tx_id,
                    question_slice=question_slice,
                    qtype=parsed_qt,
                    action=action,
                    ip_str=resolved_ip,
                )
            elif perform_upstream and self.config.netlens.enable_upstream_network:
                wire_response, upstream_latency_ms = await self._forward_doh(raw_query_packet)
        elif action == "ALLOWED" and perform_upstream and self.config.netlens.enable_upstream_network:
            started = time.perf_counter()
            try:
                _, q_pkt = build_dns_query(clean_domain, qtype=qtype_int)
                doh_bytes, doh_ms = await self._forward_doh(q_pkt)
                if doh_bytes is not None:
                    upstream_latency_ms = doh_ms
                    if qtype_int in {1, 28}:
                        resolved_ip = extract_first_dns_ip(doh_bytes, expected_qtype=qtype_int)
                elif qtype_upper in {"A", "AAAA"}:
                    family = socket.AF_INET6 if qtype_upper == "AAAA" else socket.AF_INET
                    infos = await asyncio.to_thread(socket.getaddrinfo, clean_domain, 80, family)
                    if infos:
                        resolved_ip = str(infos[0][4][0])
                    upstream_latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            except Exception:
                upstream_latency_ms = None

        host_label = client_hostname or client_ip
        ts = now_ist_iso()
        try:
            if not client_hostname:
                looked_up = await self._lookup_client_hostname(client_ip)
                if looked_up:
                    host_label = looked_up
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    INSERT INTO netlens_queries (
                        timestamp, client_tailscale_ip, client_hostname, domain,
                        query_type, action, upstream_latency_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ts, client_ip, host_label, clean_domain, qtype_upper, action, upstream_latency_ms),
                )
                self._insert_counter += 1
                if self._insert_counter % 250 == 0:
                    await conn.execute(
                        """
                        DELETE FROM netlens_queries
                        WHERE id NOT IN (SELECT id FROM netlens_queries ORDER BY id DESC LIMIT ?)
                        """,
                        (_MAX_QUERY_ROWS,),
                    )
                await conn.commit()
        except Exception:
            pass

        return {
            "timestamp": ts,
            "domain": clean_domain,
            "query_type": qtype_upper,
            "action": action,
            "resolved_ip": resolved_ip,
            "matched_rule": matched_rule,
            "upstream_latency_ms": upstream_latency_ms,
            "client_hostname": host_label,
            "wire_response": wire_response,
        }

    async def list_rules(self) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM netlens_custom_rules ORDER BY created_at DESC"
            )
            return [dict(r) for r in await cur.fetchall()]

    async def upsert_rule(
        self,
        domain_pattern: str,
        rule_type: str,
        target_ip: str | None = None,
    ) -> dict[str, Any]:
        norm_domain = normalize_domain_pattern(domain_pattern)
        rtype = rule_type.strip().upper()
        if rtype not in {"ALLOW", "BLOCK_ALWAYS", "BLOCK_FOCUS_MODE", "REWRITE_IP"}:
            raise ValueError("Invalid rule_type.")

        clean_ip: str | None = None
        if rtype == "REWRITE_IP":
            if not target_ip or not target_ip.strip():
                raise ValueError("target_ip is required for REWRITE_IP rules.")
            try:
                ip_obj = ipaddress.IPv4Address(target_ip.strip())
                clean_ip = str(ip_obj)
            except ValueError as exc:
                raise ValueError(f"Invalid IPv4 address for REWRITE_IP: {target_ip}") from exc

        now = now_ist_iso()
        rule_id = f"nlr_{ULID()}"
        async with self.db.connect() as conn:
            existing = await (
                await conn.execute(
                    "SELECT rule_id FROM netlens_custom_rules WHERE domain_pattern = ?",
                    (norm_domain,),
                )
            ).fetchone()
            if existing:
                rule_id = str(existing["rule_id"])
                await conn.execute(
                    """
                    UPDATE netlens_custom_rules
                    SET rule_type = ?, target_ip = ?, is_enabled = 1
                    WHERE rule_id = ?
                    """,
                    (rtype, clean_ip, rule_id),
                )
            else:
                await conn.execute(
                    """
                    INSERT INTO netlens_custom_rules (
                        rule_id, domain_pattern, rule_type, target_ip, is_enabled, created_at
                    ) VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    (rule_id, norm_domain, rtype, clean_ip, now),
                )
            await conn.commit()
            saved = dict(
                await (
                    await conn.execute("SELECT * FROM netlens_custom_rules WHERE rule_id = ?", (rule_id,))
                ).fetchone()
            )

        await self.reload_custom_rules()
        return saved

    async def delete_rule(self, rule_id: str) -> dict[str, Any]:
        async with self.db.connect() as conn:
            cur = await conn.execute("DELETE FROM netlens_custom_rules WHERE rule_id = ?", (rule_id,))
            deleted = cur.rowcount > 0
            await conn.commit()
        if not deleted:
            raise FileNotFoundError(f"NetLens rule not found: {rule_id}")
        await self.reload_custom_rules()
        return {"deleted": True, "rule_id": rule_id}

    async def get_stats(self, role: str, isp_wan_ping_ms: float | None = None) -> dict[str, Any]:
        async with self.db.connect() as conn:
            total_row = await (await conn.execute("SELECT COUNT(*) FROM netlens_queries")).fetchone()
            total_queries = int(total_row[0]) if total_row else 0

            blocked_row = await (
                await conn.execute(
                    "SELECT COUNT(*) FROM netlens_queries WHERE action IN ('BLOCKED_LIST', 'BLOCKED_FOCUS')"
                )
            ).fetchone()
            blocked_queries = int(blocked_row[0]) if blocked_row else 0

            avg_row = await (
                await conn.execute(
                    "SELECT AVG(upstream_latency_ms) FROM netlens_queries WHERE upstream_latency_ms IS NOT NULL"
                )
            ).fetchone()
            avg_latency_ms = round(float(avg_row[0]), 2) if (avg_row and avg_row[0] is not None) else None

            top_blocked: list[dict[str, Any]] = []
            per_device: list[dict[str, Any]] = []
            recent_queries: list[dict[str, Any]] = []

            if role == "ADMIN":
                cur_top = await conn.execute(
                    """
                    SELECT domain, COUNT(*) AS hits
                    FROM netlens_queries
                    WHERE action IN ('BLOCKED_LIST', 'BLOCKED_FOCUS')
                    GROUP BY domain
                    ORDER BY hits DESC
                    LIMIT 10
                    """
                )
                top_blocked = [dict(r) for r in await cur_top.fetchall()]

                cur_dev = await conn.execute(
                    """
                    SELECT
                        COALESCE(client_hostname, client_tailscale_ip) AS device,
                        COUNT(*) AS total_queries,
                        SUM(CASE WHEN action IN ('BLOCKED_LIST', 'BLOCKED_FOCUS') THEN 1 ELSE 0 END) AS blocked_queries
                    FROM netlens_queries
                    GROUP BY device
                    ORDER BY total_queries DESC
                    LIMIT 12
                    """
                )
                per_device = [dict(r) for r in await cur_dev.fetchall()]

                cur_rec = await conn.execute(
                    """
                    SELECT id, timestamp, client_tailscale_ip, client_hostname, domain, query_type, action, upstream_latency_ms
                    FROM netlens_queries
                    ORDER BY id DESC
                    LIMIT 40
                    """
                )
                recent_queries = [dict(r) for r in await cur_rec.fetchall()]

        block_pct = round((blocked_queries / total_queries) * 100.0, 1) if total_queries > 0 else 0.0
        return {
            "total_queries": total_queries,
            "blocked_queries": blocked_queries,
            "block_percent": block_pct,
            "avg_upstream_latency_ms": avg_latency_ms,
            "isp_wan_ping_ms": isp_wan_ping_ms,
            "focus_mode": self.focus_status(),
            "blocklists": {
                "tracker_domains": len(self._tracker_domains),
                "focus_domains": len(self._focus_domains),
                "custom_allow": len(self._custom_allow),
                "custom_block_always": len(self._custom_block_always),
                "custom_block_focus": len(self._custom_block_focus),
                "custom_rewrites": len(self._custom_rewrites),
            },
            "udp_listener": {
                "active": self.udp_listening,
                "host": self.udp_bound_host,
                "port": self.udp_bound_port,
                "status": self.udp_status_message,
            },
            "top_blocked_domains": top_blocked,
            "per_device": per_device,
            "recent_queries": recent_queries,
            "privacy_redacted": role != "ADMIN",
        }
