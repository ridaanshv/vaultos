from __future__ import annotations

import asyncio
from collections.abc import Sequence
import ipaddress
import os
import re
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

from core.config import VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent

_ARP_WIN_RE = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\s+(\w+)")
_ARP_POSIX_RE = re.compile(r"\((\d{1,3}(?:\.\d{1,3}){3})\)\s+at\s+([0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5})")
_MAC_CLEAN_RE = re.compile(r"^[0-9A-F]{12}$")

_OUI_VENDORS: dict[str, str] = {
    "00:1A:11": "Google",
    "3C:5A:B4": "Google",
    "DC:A6:32": "Raspberry Pi",
    "B8:27:EB": "Raspberry Pi",
    "E4:5F:01": "Raspberry Pi",
    "24:6F:28": "Espressif IoT",
    "30:AE:A4": "Espressif IoT",
    "A4:CF:12": "Espressif IoT",
    "00:1B:63": "Apple",
    "F0:18:98": "Apple",
    "3C:22:FB": "Apple",
    "00:16:3E": "Xen / VM",
    "00:50:56": "VMware",
    "08:00:27": "VirtualBox",
    "00:15:5D": "Microsoft Hyper-V",
    "D8:BB:C1": "Micro-Star (MSI)",
    "A8:A1:59": "ASRock / PC",
    "B4:2E:99": "Gigabyte",
    "70:85:C2": "ASRock",
    "1C:1B:0D": "Gigabyte",
    "F4:6D:04": "ASUS",
    "04:D4:C4": "ASUS",
    "50:C7:BF": "TP-Link",
    "C0:25:E9": "TP-Link",
    "64:70:02": "TP-Link",
    "00:1E:C9": "Dell",
    "F8:BC:12": "Dell",
    "38:F9:D3": "Intel",
    "A4:C3:F0": "Intel",
    "00:E0:4C": "Realtek",
}


def normalize_mac(raw: str) -> str:
    cleaned = re.sub(r"[^0-9a-fA-F]", "", raw.strip()).upper()
    if not _MAC_CLEAN_RE.match(cleaned):
        raise ValueError(f"Invalid MAC address: {raw}")
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))


def lookup_vendor_oui(mac: str) -> str:
    prefix = mac[:8].upper()
    return _OUI_VENDORS.get(prefix, "Unknown Vendor")


def parse_arp_output(raw_text: str) -> list[tuple[str, str]]:
    found: dict[str, str] = {}
    for line in raw_text.splitlines():
        m_win = _ARP_WIN_RE.match(line)
        if m_win:
            ip_str, mac_raw = m_win.group(1), m_win.group(2)
        else:
            m_pos = _ARP_POSIX_RE.search(line)
            if not m_pos:
                continue
            ip_str, mac_raw = m_pos.group(1), m_pos.group(2)
            parts = [p.zfill(2) for p in mac_raw.split(":")]
            mac_raw = ":".join(parts)

        try:
            ip_obj = ipaddress.IPv4Address(ip_str)
            if ip_obj.is_multicast or ip_obj.is_loopback or ip_str.endswith(".255"):
                continue
            mac = normalize_mac(mac_raw)
            if mac == "FF:FF:FF:FF:FF:FF" or mac == "00:00:00:00:00:00":
                continue
            found[mac] = ip_str
        except ValueError:
            continue
    return list(found.items())


def build_wol_magic_packet(mac: str) -> bytes:
    norm = normalize_mac(mac)
    mac_bytes = bytes.fromhex(norm.replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


class LanRadarService:
    """MOD-06: Local subnet ARP scanner, Who's Home presence, intruder alerts, and Wake-on-LAN."""

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        event_bus: EventBus,
        backup_daemon: Any | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.backup_daemon = backup_daemon
        self.last_scan_at: str | None = None
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._scan_lock = asyncio.Lock()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="lan-radar-scanner")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(max(15, self.config.lan_radar.scan_interval_seconds))

    async def _read_system_arp(self) -> list[tuple[str, str]] | None:
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "arp", "-a",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
            if proc.returncode != 0:
                return None
            return parse_arp_output((stdout or b"").decode("utf-8", errors="replace"))
        except Exception:
            return None
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()

    async def _probe_host_reachable(self, ip_str: str) -> bool:
        for port in (445, 80):
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(ip_str, port), timeout=0.35)
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                return True
            except ConnectionRefusedError:
                return True
            except Exception:
                pass

        proc: asyncio.subprocess.Process | None = None
        try:
            cmd = ["ping", "-n", "1", "-w", "400", ip_str] if os.name == "nt" else ["ping", "-c", "1", "-W", "1", ip_str]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=1.2)
            if os.name == "nt":
                return proc.returncode == 0 and b"ttl=" in (stdout or b"").lower()
            return proc.returncode == 0
        except Exception:
            return False
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()

    async def scan_once(
        self,
        injected_entries: Sequence[tuple[str, str] | tuple[str, str, bool]] | None = None,
        verify_reachability: bool | None = None,
    ) -> dict[str, Any]:
        async with self._scan_lock:
            return await self._scan_once_unlocked(
                injected_entries=injected_entries,
                verify_reachability=verify_reachability,
            )

    async def _scan_once_unlocked(
        self,
        injected_entries: Sequence[tuple[str, str] | tuple[str, str, bool]] | None = None,
        verify_reachability: bool | None = None,
    ) -> dict[str, Any]:
        normalized_entries: list[tuple[str, str, bool]] = []
        if injected_entries is None:
            arp_entries = await self._read_system_arp()
            if arp_entries is None:
                async with self.db.connect() as conn:
                    row = await (
                        await conn.execute("SELECT COUNT(*) FROM lan_devices WHERE is_currently_online = 1")
                    ).fetchone()
                    current_online = int(row[0]) if row else 0
                return {
                    "scanned_at": self.last_scan_at,
                    "online_count": current_online,
                    "arp_observed_count": 0,
                    "new_unknown_count": 0,
                    "scan_failed": True,
                }
            should_probe = True if verify_reachability is None else verify_reachability
            if should_probe and arp_entries:
                sem = asyncio.Semaphore(16)

                async def _check(mac_raw: str, ip_str: str) -> tuple[str, str, bool]:
                    async with sem:
                        return mac_raw, ip_str, await self._probe_host_reachable(ip_str)

                normalized_entries = list(await asyncio.gather(*(_check(m, ip) for m, ip in arp_entries)))
            else:
                normalized_entries = [(m, ip, True) for m, ip in arp_entries]
        else:
            for item in injected_entries:
                if len(item) == 3:
                    normalized_entries.append((item[0], item[1], bool(item[2])))
                else:
                    mac_raw, ip_str = item
                    if verify_reachability is True:
                        reachable = await self._probe_host_reachable(ip_str)
                    else:
                        reachable = True
                    normalized_entries.append((mac_raw, ip_str, reachable))

        now = now_ist_iso()
        self.last_scan_at = now

        main_mac_cfg = ""
        if self.config.lan_radar.main_pc_mac.strip():
            try:
                main_mac_cfg = normalize_mac(self.config.lan_radar.main_pc_mac)
            except ValueError:
                main_mac_cfg = ""

        online_macs: set[str] = set()
        new_unknowns: list[dict[str, Any]] = []
        main_pc_came_online = False

        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT mac_address, is_currently_online, trust_state, custom_label FROM lan_devices")
            existing = {str(r["mac_address"]): dict(r) for r in await cur.fetchall()}

            for mac_raw, ip_str, is_reachable in normalized_entries:
                mac = normalize_mac(mac_raw)
                vendor = lookup_vendor_oui(mac)
                if is_reachable:
                    online_macs.add(mac)
                    if mac not in existing:
                        trust = "TRUSTED_ADMIN" if (main_mac_cfg and mac == main_mac_cfg) else "UNKNOWN_UNTRUSTED"
                        await conn.execute(
                            """
                            INSERT INTO lan_devices (
                                mac_address, last_ip, hostname, vendor_oui, custom_label,
                                trust_state, supports_wol, is_currently_online, first_seen_at, last_seen_at
                            ) VALUES (?, ?, NULL, ?, NULL, ?, ?, 1, ?, ?)
                            """,
                            (mac, ip_str, vendor, trust, 1 if mac == main_mac_cfg else 0, now, now),
                        )
                        if trust == "UNKNOWN_UNTRUSTED":
                            new_unknowns.append({"mac_address": mac, "ip": ip_str, "vendor_oui": vendor})
                        if main_mac_cfg and mac == main_mac_cfg:
                            main_pc_came_online = True
                    else:
                        was_online = int(existing[mac]["is_currently_online"]) == 1
                        await conn.execute(
                            """
                            UPDATE lan_devices
                            SET last_ip = ?, vendor_oui = COALESCE(vendor_oui, ?), is_currently_online = 1, last_seen_at = ?
                            WHERE mac_address = ?
                            """,
                            (ip_str, vendor, now, mac),
                        )
                        if not was_online and main_mac_cfg and mac == main_mac_cfg:
                            main_pc_came_online = True
                else:
                    if mac not in existing:
                        trust = "TRUSTED_ADMIN" if (main_mac_cfg and mac == main_mac_cfg) else "UNKNOWN_UNTRUSTED"
                        await conn.execute(
                            """
                            INSERT INTO lan_devices (
                                mac_address, last_ip, hostname, vendor_oui, custom_label,
                                trust_state, supports_wol, is_currently_online, first_seen_at, last_seen_at
                            ) VALUES (?, ?, NULL, ?, NULL, ?, ?, 0, ?, ?)
                            """,
                            (mac, ip_str, vendor, trust, 1 if mac == main_mac_cfg else 0, now, now),
                        )
                        if trust == "UNKNOWN_UNTRUSTED":
                            new_unknowns.append({"mac_address": mac, "ip": ip_str, "vendor_oui": vendor})
                    else:
                        await conn.execute(
                            """
                            UPDATE lan_devices
                            SET last_ip = ?, vendor_oui = COALESCE(vendor_oui, ?), is_currently_online = 0
                            WHERE mac_address = ?
                            """,
                            (ip_str, vendor, mac),
                        )

            for old_mac, info in existing.items():
                if old_mac not in online_macs and int(info["is_currently_online"]) == 1:
                    await conn.execute(
                        "UPDATE lan_devices SET is_currently_online = 0 WHERE mac_address = ?",
                        (old_mac,),
                    )
            await conn.commit()

        for unk in new_unknowns:
            await self.event_bus.emit(
                SystemEvent(
                    source_module="lan_radar",
                    event_type="UNKNOWN_MAC_DETECTED",
                    severity="WARN",
                    payload={
                        "mac_address": unk["mac_address"],
                        "ip": unk["ip"],
                        "vendor_oui": unk["vendor_oui"],
                        "message": f"Unknown LAN device detected: {unk['mac_address']} ({unk['vendor_oui']}) at {unk['ip']}.",
                    },
                )
            )

        if main_pc_came_online:
            await self.event_bus.emit(
                SystemEvent(
                    source_module="lan_radar",
                    event_type="DEVICE_ONLINE",
                    severity="INFO",
                    payload={"mac_address": main_mac_cfg, "message": f"Main PC ({main_mac_cfg}) came online on LAN."},
                )
            )
            if self.backup_daemon is not None and self.backup_daemon.pending_main_pc_sync:
                await self.backup_daemon.sync_latest_to_main_pc()

        return {
            "scanned_at": now,
            "online_count": len(online_macs),
            "arp_observed_count": len(normalized_entries),
            "new_unknown_count": len(new_unknowns),
            "scan_failed": False,
        }

    async def list_devices(self, role: str) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM lan_devices ORDER BY is_currently_online DESC, last_seen_at DESC"
            )
            rows = [dict(r) for r in await cur.fetchall()]

        if role == "ADMIN":
            return rows

        # MEMBER sees presence summary with MAC & IP redacted
        masked: list[dict[str, Any]] = []
        for r in rows:
            if r["trust_state"] not in {"TRUSTED_ADMIN", "FAMILY_PRESENCE"}:
                continue
            mac = str(r["mac_address"])
            masked.append(
                {
                    "mac_address": f"XX:XX:XX:{mac[-8:]}",
                    "last_ip": "[REDACTED]",
                    "hostname": r["hostname"],
                    "vendor_oui": r["vendor_oui"],
                    "custom_label": r["custom_label"] or r["trust_state"],
                    "trust_state": r["trust_state"],
                    "supports_wol": 0,
                    "is_currently_online": r["is_currently_online"],
                    "last_seen_at": r["last_seen_at"],
                }
            )
        return masked

    async def update_device(
        self,
        mac_raw: str,
        custom_label: str | None = None,
        trust_state: str | None = None,
        supports_wol: bool | None = None,
    ) -> dict[str, Any]:
        mac = normalize_mac(mac_raw)
        if trust_state and trust_state not in {"TRUSTED_ADMIN", "FAMILY_PRESENCE", "KNOWN_IOT", "UNKNOWN_UNTRUSTED"}:
            raise ValueError("Invalid trust_state.")

        async with self.db.connect() as conn:
            row = await (await conn.execute("SELECT * FROM lan_devices WHERE mac_address = ?", (mac,))).fetchone()
            if not row:
                raise FileNotFoundError(f"LAN device not found: {mac}")
            next_label = custom_label if custom_label is not None else row["custom_label"]
            next_trust = trust_state if trust_state is not None else row["trust_state"]
            next_wol = (1 if supports_wol else 0) if supports_wol is not None else int(row["supports_wol"])
            await conn.execute(
                """
                UPDATE lan_devices
                SET custom_label = ?, trust_state = ?, supports_wol = ?
                WHERE mac_address = ?
                """,
                (next_label, next_trust, next_wol, mac),
            )
            await conn.commit()
            updated = dict(await (await conn.execute("SELECT * FROM lan_devices WHERE mac_address = ?", (mac,))).fetchone())

        await self.db.upsert_fts(
            item_id=f"lan:{mac}",
            source_module="lan_device",
            title=str(updated.get("custom_label") or updated.get("hostname") or mac),
            body_text=f"LAN device {mac} ({updated.get('vendor_oui')}) IP {updated.get('last_ip')} trust {updated.get('trust_state')}",
            tags=f"lan_device {str(updated.get('trust_state') or '').lower()}",
            created_at=str(updated.get("last_seen_at") or now_ist_iso()),
        )
        return updated

    @staticmethod
    def _validate_wol_target(bcast: str, udp_port: int) -> tuple[str, int]:
        try:
            ip_obj = ipaddress.ip_address(bcast.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid broadcast IP address: {bcast}") from exc
        if not isinstance(ip_obj, ipaddress.IPv4Address) or not (
            ip_obj == ipaddress.IPv4Address("255.255.255.255") or ip_obj.is_private or ip_obj.is_loopback
        ):
            raise ValueError("Wake-on-LAN target IP must be 255.255.255.255, private LAN, or loopback.")
        if not ip_obj.is_loopback and udp_port not in {7, 9}:
            raise ValueError("Wake-on-LAN UDP port must be 7 or 9 for LAN broadcast targets.")
        return str(ip_obj), int(udp_port)

    async def send_wol(
        self,
        mac_raw: str | None = None,
        broadcast_ip: str | None = None,
        port: int | None = None,
    ) -> dict[str, Any]:
        target_mac = mac_raw or self.config.lan_radar.main_pc_mac
        if not target_mac:
            raise ValueError("No target MAC provided and lan_radar.main_pc_mac is not configured in config/vaultos.yaml.")
        norm_mac = normalize_mac(target_mac)
        packet = build_wol_magic_packet(norm_mac)
        bcast = broadcast_ip or self.config.lan_radar.broadcast_ip or "255.255.255.255"
        udp_port = port or self.config.lan_radar.broadcast_port or 9
        bcast, udp_port = self._validate_wol_target(bcast, udp_port)

        def _send_udp() -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(packet, (bcast, udp_port))

        await asyncio.to_thread(_send_udp)
        await self.event_bus.emit(
            SystemEvent(
                source_module="lan_radar",
                event_type="WOL_MAGIC_PACKET_SENT",
                severity="INFO",
                payload={
                    "mac_address": norm_mac,
                    "broadcast_ip": bcast,
                    "port": udp_port,
                    "packet_bytes": len(packet),
                    "message": f"Dispatched 102-byte Wake-on-LAN Magic Packet to {norm_mac} via {bcast}:{udp_port}.",
                },
            )
        )
        return {
            "sent": True,
            "mac_address": norm_mac,
            "broadcast_ip": bcast,
            "port": udp_port,
            "packet_bytes": len(packet),
        }

    async def sleep_main_pc(self) -> dict[str, Any]:
        url = self.config.lan_radar.main_pc_sleep_webhook_url.strip()
        if not url:
            return {
                "sent": False,
                "status": "not_configured",
                "message": "Set lan_radar.main_pc_sleep_webhook_url in config/vaultos.yaml to enable remote Main PC suspend.",
            }
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or not host:
            raise ValueError("main_pc_sleep_webhook_url must use http or https with a valid hostname.")
        if parsed.scheme == "http" and (
            parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or "")
        ):
            raise ValueError("Credentials in main_pc_sleep_webhook_url are forbidden over cleartext HTTP; use HTTPS.")
        allowed_host = host == "localhost" or host.endswith(".ts.net") or host.endswith(".local")
        if not allowed_host:
            try:
                ip_obj = ipaddress.ip_address(host)
                allowed_host = (
                    ip_obj.is_private
                    or ip_obj.is_loopback
                    or (isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in ipaddress.ip_network("100.64.0.0/10"))
                )
            except ValueError:
                allowed_host = False
        if not allowed_host:
            raise ValueError("main_pc_sleep_webhook_url must target a private LAN, loopback, or Tailscale host.")

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(url)
            return {
                "sent": resp.status_code < 400,
                "status_code": resp.status_code,
                "message": f"Main PC sleep hook responded HTTP {resp.status_code}.",
            }
