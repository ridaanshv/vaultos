from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import time
from typing import Any

import psutil

from core.config import VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent

DEVICE_TELEMETRY_TTL_SECONDS = 45.0


async def _probe_tcp_ms(host: str, port: int = 53, timeout: float = 0.8) -> float | None:
    if not host:
        return None
    started = time.perf_counter()
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return round((time.perf_counter() - started) * 1000.0, 2)
    except Exception:
        return None


class WatchdogService:
    """MOD-05: System vitals, thermal/SMART/UPS power-cut governor, and telemetry blackbox."""

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        event_bus: EventBus,
        docforge_worker: Any,
        deaddrop: Any | None = None,
        hindsight: Any | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.docforge_worker = docforge_worker
        self.deaddrop = deaddrop
        self.hindsight = hindsight

        self.simulated_power_source: str | None = None
        self.simulated_battery_percent: float | None = None
        self.current_power_source: str = "AC_MAINS"
        self.current_battery_percent: float | None = None
        self.disk_smart_healthy: int = -1
        self.disk_smart_summary: str = "Unknown (pending SMART check)"
        self.last_lan_ping_ms: float | None = None
        self.last_wan_ping_ms: float | None = None
        self._last_deep_check: float = 0.0
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._device_telemetry: dict[str, dict[str, Any]] = {}
        self._device_alias_index: dict[str, str] = {}

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="watchdog-telemetry")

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
                await self.record_sample()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(max(5, self.config.watchdog.fast_interval_seconds))

    def _read_cpu_temp(self) -> float | None:
        if hasattr(psutil, "sensors_temperatures"):
            try:
                temps = psutil.sensors_temperatures()
                for entries in temps.values():
                    if entries:
                        return round(float(entries[0].current), 1)
            except Exception:
                pass
        return None

    def _detect_power_state(self) -> tuple[str, float | None]:
        if self.simulated_power_source is not None:
            return self.simulated_power_source, self.simulated_battery_percent
        try:
            batt = psutil.sensors_battery()
            if batt is not None:
                source = "AC_MAINS" if batt.power_plugged else "BATTERY_UPS"
                return source, round(float(batt.percent), 1)
        except Exception:
            pass
        return "AC_MAINS", None

    @staticmethod
    async def _run_probe_cmd(*args: str, timeout: float = 3.0) -> tuple[int | None, bytes]:
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return proc.returncode, stdout or b""
        except Exception:
            return None, b""
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()

    async def _probe_smart_health(self) -> tuple[int, str]:
        try:
            smartctl = shutil.which("smartctl")
            if smartctl:
                _, scan_out = await self._run_probe_cmd(smartctl, "--scan", "--json", timeout=3.0)
                if scan_out:
                    try:
                        scan_data = json.loads(scan_out.decode("utf-8", errors="replace"))
                    except Exception:
                        scan_data = {}
                    devices = [
                        str(d.get("name") or "").strip()
                        for d in (scan_data.get("devices") or [])
                        if isinstance(d, dict) and str(d.get("name") or "").strip()
                    ]
                    if devices:
                        passed_count = 0
                        failed_count = 0
                        for dev_name in devices:
                            _, h_out = await self._run_probe_cmd(smartctl, "-H", "--json", dev_name, timeout=3.0)
                            if not h_out:
                                continue
                            try:
                                h_data = json.loads(h_out.decode("utf-8", errors="replace"))
                            except Exception:
                                continue
                            smart_st = h_data.get("smart_status")
                            if isinstance(smart_st, dict) and isinstance(smart_st.get("passed"), bool):
                                if smart_st["passed"]:
                                    passed_count += 1
                                else:
                                    failed_count += 1
                        if failed_count > 0:
                            return 0, f"UNHEALTHY ({failed_count} disk(s) failing SMART)"
                        if passed_count == len(devices):
                            return 1, f"SMART healthy ({passed_count} disk(s))"

            if os.name == "nt":
                rc, ps_out = await self._run_probe_cmd(
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "Get-PhysicalDisk | Select-Object FriendlyName,HealthStatus | ConvertTo-Json -Compress",
                    timeout=4.0,
                )
                if rc == 0 and ps_out:
                    raw = ps_out.decode("utf-8", errors="replace").strip()
                    if raw:
                        parsed = json.loads(raw)
                        disks = [d for d in (parsed if isinstance(parsed, list) else [parsed]) if isinstance(d, dict)]
                        if disks:
                            statuses = [str(d.get("HealthStatus") or "").strip().lower() for d in disks]
                            degraded = sum(1 for s in statuses if s in {"unhealthy", "warning", "degraded", "failed"})
                            if degraded > 0:
                                return 0, f"DEGRADED ({degraded} disk(s))"
                            if all(s == "healthy" for s in statuses):
                                return 1, f"Healthy ({len(disks)} physical disk(s))"
        except Exception:
            pass
        return -1, "Unknown (SMART probe unavailable)"

    async def apply_power_state(self, power_source: str, battery_percent: float | None = None) -> dict[str, Any]:
        normalized = power_source.upper()
        if normalized not in {"AC_MAINS", "BATTERY_UPS", "UNKNOWN"}:
            raise ValueError("power_source must be AC_MAINS, BATTERY_UPS, or UNKNOWN.")

        prev = self.current_power_source
        self.current_power_source = normalized
        self.current_battery_percent = battery_percent

        paused_jobs = 0
        resumed_jobs = 0
        wal_flushed = False
        deaddrop_locked = False

        if normalized == "BATTERY_UPS":
            self.docforge_worker.power_on_battery = True
            if self.hindsight is not None:
                self.hindsight.power_on_battery = True
            async with self.db.connect() as conn:
                cur = await conn.execute(
                    "UPDATE docforge_jobs SET status = 'PAUSED_POWER' WHERE status = 'QUEUED' AND priority = 'BATCH_HEAVY'"
                )
                paused_jobs = cur.rowcount
                await conn.commit()

            if prev != "BATTERY_UPS" or paused_jobs > 0:
                await self.event_bus.emit(
                    SystemEvent(
                        source_module="watchdog",
                        event_type="POWER_STATE_CHANGED",
                        severity="WARN",
                        payload={
                            "on_battery": True,
                            "power_source": normalized,
                            "battery_percent": battery_percent,
                            "paused_jobs": paused_jobs,
                            "message": (
                                f"Server running on backup power ({battery_percent if battery_percent is not None else 'N/A'}%). "
                                f"Paused {paused_jobs} BATCH_HEAVY DocForge job(s)."
                            ),
                        },
                    )
                )

            if battery_percent is not None and battery_percent <= self.config.watchdog.low_battery_threshold:
                async with self.db.connect() as conn:
                    await conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    await conn.commit()
                wal_flushed = True
                if self.deaddrop is not None and self.deaddrop.is_unlocked():
                    self.deaddrop.lock(reason="watchdog_low_battery")
                    deaddrop_locked = True
                await self.event_bus.emit(
                    SystemEvent(
                        source_module="watchdog",
                        event_type="LOW_BATTERY_CHECKPOINT_FLUSHED",
                        severity="CRITICAL",
                        payload={
                            "battery_percent": battery_percent,
                            "wal_flushed": True,
                            "deaddrop_locked": deaddrop_locked,
                            "message": f"Battery at {battery_percent}% (<= {self.config.watchdog.low_battery_threshold}%). Flushed SQLite WAL checkpoint and locked sensitive vaults.",
                        },
                    )
                )
        else:
            self.docforge_worker.power_on_battery = False
            if self.hindsight is not None:
                self.hindsight.power_on_battery = False
            async with self.db.connect() as conn:
                cur = await conn.execute(
                    "UPDATE docforge_jobs SET status = 'QUEUED' WHERE status = 'PAUSED_POWER'"
                )
                resumed_jobs = cur.rowcount
                await conn.commit()
            if prev == "BATTERY_UPS":
                await self.event_bus.emit(
                    SystemEvent(
                        source_module="watchdog",
                        event_type="POWER_RESTORED",
                        severity="INFO",
                        payload={
                            "on_battery": False,
                            "power_source": normalized,
                            "resumed_jobs": resumed_jobs,
                            "message": f"AC mains restored. Resumed {resumed_jobs} paused DocForge job(s).",
                        },
                    )
                )

        return {
            "power_source": normalized,
            "battery_percent": battery_percent,
            "power_saver_lockdown": normalized == "BATTERY_UPS",
            "paused_jobs": paused_jobs,
            "resumed_jobs": resumed_jobs,
            "wal_flushed": wal_flushed,
            "deaddrop_locked": deaddrop_locked,
        }

    async def set_simulated_power(self, power_source: str | None, battery_percent: float | None = None) -> dict[str, Any]:
        self.simulated_power_source = power_source
        self.simulated_battery_percent = battery_percent
        eff_source, eff_batt = self._detect_power_state()
        return await self.apply_power_state(eff_source, eff_batt)

    def _top_processes(self, limit: int = 8) -> list[dict[str, Any]]:
        procs: list[dict[str, Any]] = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
            try:
                info = p.info
                procs.append(
                    {
                        "pid": int(info["pid"]),
                        "name": str(info.get("name") or "unknown")[:48],
                        "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                        "memory_percent": round(float(info.get("memory_percent") or 0.0), 1),
                    }
                )
            except Exception:
                continue
        procs.sort(key=lambda x: (x["memory_percent"], x["cpu_percent"]), reverse=True)
        return procs[:limit]

    async def record_sample(self) -> dict[str, Any]:
        now_m = time.monotonic()
        if now_m - self._last_deep_check >= self.config.watchdog.deep_interval_seconds:
            self.disk_smart_healthy, self.disk_smart_summary = await self._probe_smart_health()
            self._last_deep_check = now_m

        if self.config.watchdog.enable_network_probes:
            self.last_lan_ping_ms = await _probe_tcp_ms(self.config.watchdog.lan_gateway_ip, port=80, timeout=0.6)
            self.last_wan_ping_ms = await _probe_tcp_ms(self.config.watchdog.wan_canary_host, port=53, timeout=0.8)

        power_source, batt_pct = self._detect_power_state()
        await self.apply_power_state(power_source, batt_pct)

        cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
        cpu_temp = self._read_cpu_temp()
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage(str(self.config.data_dir_path))
        disk_free_gb = round(disk.free / (1024**3), 2)
        ts = now_ist_iso()

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO watchdog_metrics (
                    timestamp, cpu_percent, cpu_temp_celsius, ram_used_percent,
                    disk_vault_free_gb, disk_smart_healthy, power_source,
                    battery_percent, lan_gateway_ping_ms, isp_wan_ping_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    cpu_pct,
                    cpu_temp,
                    round(float(mem.percent), 1),
                    disk_free_gb,
                    self.disk_smart_healthy,
                    power_source,
                    batt_pct,
                    self.last_lan_ping_ms,
                    self.last_wan_ping_ms,
                ),
            )
            await conn.commit()

        return {
            "timestamp": ts,
            "cpu_percent": cpu_pct,
            "cpu_temp_celsius": cpu_temp,
            "ram_used_percent": round(float(mem.percent), 1),
            "disk_vault_free_gb": disk_free_gb,
            "disk_smart_healthy": True if self.disk_smart_healthy == 1 else (False if self.disk_smart_healthy == 0 else None),
            "disk_smart_status": "HEALTHY" if self.disk_smart_healthy == 1 else ("UNHEALTHY" if self.disk_smart_healthy == 0 else "UNKNOWN"),
            "disk_smart_summary": self.disk_smart_summary,
            "power_source": power_source,
            "battery_percent": batt_pct,
            "lan_gateway_ping_ms": self.last_lan_ping_ms,
            "isp_wan_ping_ms": self.last_wan_ping_ms,
        }

    async def collect_vitals(self, include_admin_details: bool = True) -> dict[str, Any]:
        power_source, batt_pct = self._detect_power_state()
        cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
        per_core = [round(float(x), 1) for x in psutil.cpu_percent(percpu=True)]
        mem = psutil.virtual_memory()
        try:
            swap_pct = round(float(psutil.swap_memory().percent), 1)
        except Exception:
            swap_pct = 0.0
        disk = psutil.disk_usage(str(self.config.data_dir_path))

        out: dict[str, Any] = {
            "timestamp": now_ist_iso(),
            "cpu_percent": cpu_pct,
            "cpu_per_core": per_core,
            "cpu_temp_celsius": self._read_cpu_temp(),
            "ram_used_percent": round(float(mem.percent), 1),
            "ram_total_gb": round(mem.total / (1024**3), 1),
            "swap_used_percent": swap_pct,
            "disk_vault_free_gb": round(disk.free / (1024**3), 1),
            "disk_vault_total_gb": round(disk.total / (1024**3), 1),
            "disk_smart_healthy": True if self.disk_smart_healthy == 1 else (False if self.disk_smart_healthy == 0 else None),
            "disk_smart_status": "HEALTHY" if self.disk_smart_healthy == 1 else ("UNHEALTHY" if self.disk_smart_healthy == 0 else "UNKNOWN"),
            "disk_smart_summary": self.disk_smart_summary,
            "power_source": power_source,
            "battery_percent": batt_pct,
            "power_saver_lockdown": power_source == "BATTERY_UPS",
            "simulated_power_override": self.simulated_power_source is not None,
            "lan_gateway_ping_ms": self.last_lan_ping_ms,
            "isp_wan_ping_ms": self.last_wan_ping_ms,
            "web_terminal_enabled": self.config.watchdog.enable_web_terminal,
        }
        if include_admin_details:
            out["top_processes"] = self._top_processes(limit=8)
        return out

    async def get_history(self, limit: int = 30) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM watchdog_metrics ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            return [dict(r) for r in await cur.fetchall()]

    def _prune_stale_device_telemetry(self) -> None:
        cutoff = time.monotonic() - (DEVICE_TELEMETRY_TTL_SECONDS * 4.0)
        stale_keys = [
            key
            for key, snap in self._device_telemetry.items()
            if float(snap.get("received_mono", 0.0)) < cutoff
        ]
        for key in stale_keys:
            self._device_telemetry.pop(key, None)
        if stale_keys:
            stale_set = set(stale_keys)
            self._device_alias_index = {
                alias: target
                for alias, target in self._device_alias_index.items()
                if target not in stale_set
            }

    def ingest_device_telemetry(self, identity: Any, payload: dict[str, Any]) -> dict[str, Any]:
        self._prune_stale_device_telemetry()
        node_key = str(getattr(identity, "node_id", "") or "").strip() or str(getattr(identity, "tailscale_ip", "unknown"))
        ts_ip = str(getattr(identity, "tailscale_ip", "") or "").strip()
        hostname = str(getattr(identity, "hostname", "") or ts_ip or node_key).strip()
        device_name = str(payload.get("device_name") or hostname).strip() or hostname
        smart_healthy = payload.get("disk_smart_healthy")
        smart_status = payload.get("disk_smart_status")
        if not smart_status:
            smart_status = "HEALTHY" if smart_healthy is True else ("UNHEALTHY" if smart_healthy is False else "UNKNOWN")

        procs_raw = payload.get("top_processes") or []
        top_processes = [
            {
                "pid": int(p.get("pid", 0)),
                "name": str(p.get("name") or "unknown")[:48],
                "cpu_percent": round(float(p.get("cpu_percent") or 0.0), 1),
                "memory_percent": round(float(p.get("memory_percent") or 0.0), 1),
            }
            for p in procs_raw[:8]
            if isinstance(p, dict)
        ]

        power_source = str(payload.get("power_source") or "AC_MAINS").upper()
        if power_source not in {"AC_MAINS", "BATTERY_UPS", "UNKNOWN"}:
            power_source = "UNKNOWN"

        snapshot: dict[str, Any] = {
            "received_mono": time.monotonic(),
            "timestamp": now_ist_iso(),
            "node_id": node_key,
            "tailscale_ip": ts_ip,
            "hostname": hostname,
            "device_name": device_name,
            "os": str(payload.get("os") or "Unknown OS")[:80],
            "cpu_percent": round(float(payload.get("cpu_percent") or 0.0), 1),
            "cpu_per_core": [round(float(x), 1) for x in (payload.get("cpu_per_core") or [])[:128]],
            "cpu_temp_celsius": (
                round(float(payload["cpu_temp_celsius"]), 1)
                if payload.get("cpu_temp_celsius") is not None
                else None
            ),
            "ram_used_percent": round(float(payload.get("ram_used_percent") or 0.0), 1),
            "ram_total_gb": round(float(payload.get("ram_total_gb") or 0.0), 1),
            "swap_used_percent": round(float(payload.get("swap_used_percent") or 0.0), 1),
            "disk_vault_free_gb": round(float(payload.get("disk_vault_free_gb") or 0.0), 1),
            "disk_vault_total_gb": round(float(payload.get("disk_vault_total_gb") or 0.0), 1),
            "disk_label": str(payload.get("disk_label") or "System Drive")[:48],
            "disk_smart_healthy": smart_healthy if isinstance(smart_healthy, bool) else None,
            "disk_smart_status": str(smart_status),
            "disk_smart_summary": str(payload.get("disk_smart_summary") or "Client disk telemetry")[:120],
            "power_source": power_source,
            "battery_percent": (
                round(float(payload["battery_percent"]), 1)
                if payload.get("battery_percent") is not None
                else None
            ),
            "lan_gateway_ping_ms": (
                round(float(payload["lan_gateway_ping_ms"]), 2)
                if payload.get("lan_gateway_ping_ms") is not None
                else None
            ),
            "isp_wan_ping_ms": (
                round(float(payload["isp_wan_ping_ms"]), 2)
                if payload.get("isp_wan_ping_ms") is not None
                else None
            ),
            "top_processes": top_processes,
        }
        self._device_telemetry[node_key] = snapshot
        if ts_ip:
            self._device_alias_index[f"ip:{ts_ip}"] = node_key
        if hostname:
            self._device_alias_index[f"host:{hostname.lower()}"] = node_key
        if device_name:
            self._device_alias_index[f"host:{device_name.lower()}"] = node_key
        return snapshot

    def get_fresh_device_telemetry(self, identity: Any) -> dict[str, Any] | None:
        node_key = str(getattr(identity, "node_id", "") or "").strip()
        ts_ip = str(getattr(identity, "tailscale_ip", "") or "").strip()
        hostname = str(getattr(identity, "hostname", "") or "").strip().lower()

        snap = self._device_telemetry.get(node_key)
        if snap is None and ts_ip:
            mapped = self._device_alias_index.get(f"ip:{ts_ip}")
            if mapped:
                snap = self._device_telemetry.get(mapped)
        if snap is None and hostname:
            mapped = self._device_alias_index.get(f"host:{hostname}")
            if mapped:
                snap = self._device_telemetry.get(mapped)
        if snap is None:
            return None
        if (time.monotonic() - float(snap.get("received_mono", 0.0))) > DEVICE_TELEMETRY_TTL_SECONDS:
            return None
        return snap

    @staticmethod
    def is_host_identity(identity: Any, self_node: dict[str, str] | None) -> bool:
        source = str(getattr(identity, "source", "") or "")
        if source in {"tailscale_status_self", "loopback_fallback", "dev_role_override"}:
            return True
        if not self_node:
            return False
        id_node = str(getattr(identity, "node_id", "") or "")
        id_ip = str(getattr(identity, "tailscale_ip", "") or "")
        id_host = str(getattr(identity, "hostname", "") or "").lower()
        self_id = str(self_node.get("node_id") or "")
        self_ip = str(self_node.get("tailscale_ip") or "")
        self_host = str(self_node.get("hostname") or "").lower()
        if self_id and id_node == self_id:
            return True
        if self_ip and id_ip == self_ip:
            return True
        if self_host and id_host == self_host:
            return True
        return False

    async def collect_vitals_for_identity(
        self,
        identity: Any,
        self_node: dict[str, str] | None,
        include_admin_details: bool = True,
        scope: str = "auto",
    ) -> dict[str, Any]:
        server_hostname = str((self_node or {}).get("hostname") or socket.gethostname())
        is_host = self.is_host_identity(identity, self_node)
        snap = self.get_fresh_device_telemetry(identity)

        if scope != "server" and not is_host and snap is not None:
            out: dict[str, Any] = {
                "timestamp": snap["timestamp"],
                "cpu_percent": snap["cpu_percent"],
                "cpu_per_core": snap["cpu_per_core"],
                "cpu_temp_celsius": snap["cpu_temp_celsius"],
                "ram_used_percent": snap["ram_used_percent"],
                "ram_total_gb": snap["ram_total_gb"],
                "swap_used_percent": snap["swap_used_percent"],
                "disk_vault_free_gb": snap["disk_vault_free_gb"],
                "disk_vault_total_gb": snap["disk_vault_total_gb"],
                "disk_smart_healthy": snap["disk_smart_healthy"],
                "disk_smart_status": snap["disk_smart_status"],
                "disk_smart_summary": snap["disk_smart_summary"],
                "power_source": snap["power_source"],
                "battery_percent": snap["battery_percent"],
                "power_saver_lockdown": self.current_power_source == "BATTERY_UPS",
                "simulated_power_override": self.simulated_power_source is not None,
                "lan_gateway_ping_ms": snap["lan_gateway_ping_ms"],
                "isp_wan_ping_ms": snap["isp_wan_ping_ms"],
                "web_terminal_enabled": self.config.watchdog.enable_web_terminal,
                "telemetry_source": "client_agent",
                "device_hostname": snap["device_name"],
                "server_hostname": server_hostname,
                "device_os": snap["os"],
                "client_agent_online": True,
            }
            if include_admin_details:
                out["top_processes"] = snap["top_processes"]
            return out

        out = await self.collect_vitals(include_admin_details=include_admin_details)
        out["telemetry_source"] = "host_server" if (is_host or scope == "server") else "server_fallback"
        out["device_hostname"] = server_hostname if (is_host or scope == "server") else str(getattr(identity, "hostname", server_hostname))
        out["server_hostname"] = server_hostname
        out["client_agent_online"] = bool(snap is not None) if not is_host else False
        return out
