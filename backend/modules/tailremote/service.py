from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Literal
import uuid

import httpx
import segno

from core.config import VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from modules.tailremote.displays import (
    DisplayInfo,
    enumerate_displays,
    list_display_modes,
)
from modules.tailremote.input_win32 import RemoteInputController

StreamMode = Literal["maxxing", "data_saver"]
DropDestination = Literal["downloads", "desktop", "vault"]

_MAX_CLIPBOARD_CHARS = 262_144
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_DESKTOP_OS = {"windows", "macos", "linux"}
_SAFE_DNS_RE = re.compile(r"^[A-Za-z0-9.-]+$")
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_INVALID_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass
class RemoteSession:
    session_id: str
    owner_node: str
    owner_ip: str
    display: DisplayInfo
    fps: int
    mode: StreamMode
    view_only: bool
    show_cursor: bool
    input_ctrl: RemoteInputController
    created_at: str = field(default_factory=now_ist_iso)
    last_activity_mono: float = field(default_factory=time.monotonic)
    connected: bool = False
    frames_encoded: int = 0
    bytes_sent: int = 0
    capture_fps: float = 0.0
    avg_encode_ms: float = 0.0
    width: int = 0
    height: int = 0
    keyframe_event: asyncio.Event = field(default_factory=asyncio.Event)
    display_changed_event: asyncio.Event = field(default_factory=asyncio.Event)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "owner_node": self.owner_node,
            "display_id": self.display.id,
            "display_name": self.display.name,
            "fps": self.fps,
            "mode": self.mode,
            "view_only": self.view_only,
            "show_cursor": self.show_cursor,
            "connected": self.connected,
            "frames_encoded": self.frames_encoded,
            "bytes_sent": self.bytes_sent,
            "capture_fps": round(self.capture_fps, 1),
            "avg_encode_ms": round(self.avg_encode_ms, 1),
            "width": self.width or self.display.pixel_width,
            "height": self.height or self.display.pixel_height,
            "created_at": self.created_at,
        }


def _sanitize_filename(raw: str) -> str:
    base = Path(raw.replace("\\", "/")).name.strip()
    clean = _INVALID_WIN_CHARS_RE.sub("_", base).strip(". ")
    if not clean or clean in {".", ".."}:
        return f"drop-{uuid.uuid4().hex[:8]}.bin"
    return clean[:180]


def _win32_get_clipboard_text() -> str:
    if sys.platform != "win32":
        return ""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    CF_UNICODETEXT = 13
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    if not user32.OpenClipboard(0):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)[:_MAX_CLIPBOARD_CHARS]
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _win32_set_clipboard_text(text: str) -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    encoded = (text[:_MAX_CLIPBOARD_CHARS] + "\0").encode("utf-16-le")
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE

    if not user32.OpenClipboard(0):
        return False
    hmem = None
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            kernel32.GlobalFree(hmem)
            return False
        hmem = None  # owned by Windows clipboard now
        return True
    finally:
        user32.CloseClipboard()


class TailRemoteService:
    """VaultOS native TailRemote desktop host + Tailnet peer discovery & bridge."""

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        event_bus: EventBus,
        lan_radar: Any = None,
        home_vault: Any = None,
        input_sink_factory: Callable[[], Callable[[dict[str, Any]], None] | None] | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.lan_radar = lan_radar
        self.home_vault = home_vault
        self._input_sink_factory = input_sink_factory
        self._sessions: dict[str, RemoteSession] = {}
        self._peers_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._cached_peer_macs: dict[str, dict[str, Any]] = {}
        self._mem_clipboard: str = ""

    def list_displays(self) -> list[DisplayInfo]:
        return enumerate_displays()

    def get_display(self, display_id: str | None) -> DisplayInfo:
        displays = self.list_displays()
        if display_id:
            for d in displays:
                if d.id == display_id:
                    return d
            raise FileNotFoundError(f"Display '{display_id}' is not available.")
        return displays[0]

    def list_display_modes(self, display_id: str) -> list[dict[str, int]]:
        disp = self.get_display(display_id)
        return list_display_modes(disp.id)

    def stream_params_for(self, session: RemoteSession) -> tuple[int, int, int, int]:
        """Returns (max_width, max_height, quality, effective_fps) for the session mode."""
        cfg = self.config.tailremote
        if session.mode == "data_saver":
            return (
                min(1280, cfg.max_width),
                min(720, cfg.max_height),
                cfg.jpeg_quality_saver,
                min(session.fps, 15),
            )
        return (
            cfg.max_width,
            cfg.max_height,
            cfg.jpeg_quality_maxxing,
            session.fps,
        )

    def _prune_stale_sessions(self, ttl_seconds: float = 60.0) -> int:
        now = time.monotonic()
        stale = [
            sid
            for sid, sess in self._sessions.items()
            if not sess.connected and (now - sess.last_activity_mono) > ttl_seconds
        ]
        for sid in stale:
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                sess.input_ctrl.release_all()
        return len(stale)

    async def create_session(
        self,
        owner_node: str,
        owner_ip: str,
        display_id: str | None = None,
        fps: int | None = None,
        mode: StreamMode = "maxxing",
        view_only: bool = True,
        show_cursor: bool = True,
    ) -> RemoteSession:
        self._prune_stale_sessions()
        if len(self._sessions) >= self.config.tailremote.max_sessions:
            raise RuntimeError(f"Maximum concurrent remote sessions ({self.config.tailremote.max_sessions}) reached.")

        disp = self.get_display(display_id)
        clamped_fps = max(5, min(60, int(fps or self.config.tailremote.default_fps)))
        sink = self._input_sink_factory() if self._input_sink_factory else None
        input_ctrl = RemoteInputController(
            bounds=disp.bounds,
            enabled=self.config.tailremote.enable_input_injection,
            event_sink=sink,
        )
        sid = str(uuid.uuid4())
        session = RemoteSession(
            session_id=sid,
            owner_node=owner_node,
            owner_ip=owner_ip,
            display=disp,
            fps=clamped_fps,
            mode=mode,
            view_only=view_only,
            show_cursor=show_cursor,
            input_ctrl=input_ctrl,
            width=disp.pixel_width,
            height=disp.pixel_height,
        )
        session.keyframe_event.set()
        self._sessions[sid] = session

        await self.event_bus.emit(
            SystemEvent(
                source_module="tailremote",
                event_type="REMOTE_SESSION_STARTED",
                severity="INFO",
                payload={
                    "session_id": sid,
                    "display_id": disp.id,
                    "mode": mode,
                    "view_only": view_only,
                    "owner_node": owner_node,
                    "message": f"TailRemote session started on {disp.id} ({mode}, view_only={view_only}).",
                },
            )
        )
        return session

    def get_session(self, session_id: str) -> RemoteSession | None:
        return self._sessions.get(session_id)

    def list_sessions(self) -> list[dict[str, Any]]:
        self._prune_stale_sessions()
        return [s.to_dict() for s in self._sessions.values()]

    def update_stream(
        self,
        session_id: str,
        fps: int | None = None,
        mode: StreamMode | None = None,
        view_only: bool | None = None,
        show_cursor: bool | None = None,
    ) -> RemoteSession:
        sess = self._sessions.get(session_id)
        if sess is None:
            raise FileNotFoundError("Remote session not found.")
        if fps is not None:
            sess.fps = max(5, min(60, int(fps)))
        if mode is not None:
            sess.mode = mode
        if view_only is not None:
            if view_only and not sess.view_only:
                sess.input_ctrl.release_all()
            sess.view_only = view_only
        if show_cursor is not None:
            sess.show_cursor = show_cursor
        sess.keyframe_event.set()
        return sess

    def switch_display(self, session_id: str, display_id: str) -> RemoteSession:
        sess = self._sessions.get(session_id)
        if sess is None:
            raise FileNotFoundError("Remote session not found.")
        disp = self.get_display(display_id)
        sess.input_ctrl.release_all()
        sess.display = disp
        sess.input_ctrl.update_bounds(disp.bounds)
        sess.width = disp.pixel_width
        sess.height = disp.pixel_height
        sess.keyframe_event.set()
        sess.display_changed_event.set()
        return sess

    async def close_session(self, session_id: str) -> bool:
        sess = self._sessions.pop(session_id, None)
        if sess is None:
            return False
        sess.connected = False
        sess.input_ctrl.release_all()
        await self.event_bus.emit(
            SystemEvent(
                source_module="tailremote",
                event_type="REMOTE_SESSION_ENDED",
                severity="INFO",
                payload={
                    "session_id": session_id,
                    "frames_encoded": sess.frames_encoded,
                    "bytes_sent": sess.bytes_sent,
                    "message": f"TailRemote session ended ({sess.frames_encoded} frames).",
                },
            )
        )
        return True

    async def stop_all(self) -> None:
        for sid in list(self._sessions.keys()):
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                sess.connected = False
                sess.input_ctrl.release_all()

    async def _probe_native_peer(self, dns: str, port: int) -> dict[str, Any] | None:
        if not dns or not _SAFE_DNS_RE.match(dns):
            return None
        url = f"https://{dns}:{port}/api/device"
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=1.2, verify=True, follow_redirects=False, trust_env=False) as client:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return None
                data = resp.json()
                if isinstance(data, dict) and data.get("service") == "tailremote":
                    elapsed = max(1, round((time.perf_counter() - started) * 1000))
                    return {
                        "native_online": True,
                        "native_url": f"https://{dns}:{port}",
                        "latency_ms": elapsed,
                        "viewing": bool(data.get("viewing", False)),
                        "device_type": str(data.get("deviceType") or "desktop"),
                        "lan": data.get("lan") if isinstance(data.get("lan"), list) else [],
                    }
        except Exception:
            return None
        return None

    async def discover_peers(self, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if not force and self._peers_cache and (now - self._peers_cache[0]) < 20.0:
            return self._peers_cache[1]

        if os.environ.get("PYTEST_CURRENT_TEST"):
            self._peers_cache = (now, [])
            return []

        raw_peers: list[dict[str, Any]] = []
        try:
            proc = await asyncio.create_subprocess_exec(
                "tailscale",
                "status",
                "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.5)
            if proc.returncode == 0 and stdout:
                data = json.loads(stdout.decode("utf-8", errors="replace"))
                peer_map = data.get("Peer") or {}
                for node in peer_map.values():
                    if not isinstance(node, dict):
                        continue
                    os_name = str(node.get("OS") or "").lower()
                    if os_name not in _DESKTOP_OS:
                        continue
                    dns = str(node.get("DNSName") or "").rstrip(".")
                    hostname = str(node.get("HostName") or dns or "peer")
                    ips = [str(ip) for ip in (node.get("TailscaleIPs") or []) if ip]
                    online = bool(node.get("Online", False))
                    cur_addr = str(node.get("CurAddr") or "")
                    relay = str(node.get("Relay") or "")
                    net_path = "direct" if cur_addr else (f"relay:{relay}" if relay else ("offline" if not online else "idle"))
                    raw_peers.append(
                        {
                            "id": str(node.get("ID") or dns or hostname),
                            "name": hostname,
                            "dns": dns,
                            "os": os_name,
                            "ips": ips,
                            "online": online,
                            "network_path": net_path,
                            "native_online": False,
                            "native_url": f"https://{dns}:{self.config.tailremote.native_peer_port}" if dns else None,
                            "latency_ms": None,
                            "viewing": False,
                            "mac": None,
                            "last_seen": str(node.get("LastSeen") or ""),
                        }
                    )
        except Exception:
            raw_peers = []

        if self.config.tailremote.enable_peer_probes and raw_peers:
            port = self.config.tailremote.native_peer_port
            online_targets = [p for p in raw_peers if p["online"] and p["dns"]]
            if online_targets:
                results = await asyncio.gather(
                    *(self._probe_native_peer(p["dns"], port) for p in online_targets),
                    return_exceptions=True,
                )
                for peer, probe in zip(online_targets, results):
                    if isinstance(probe, dict):
                        peer["native_online"] = probe["native_online"]
                        peer["native_url"] = probe["native_url"]
                        peer["latency_ms"] = probe["latency_ms"]
                        peer["viewing"] = probe["viewing"]
                        lan_list = probe.get("lan") or []
                        if lan_list and isinstance(lan_list[0], dict) and lan_list[0].get("mac"):
                            mac = str(lan_list[0]["mac"]).upper()
                            peer["mac"] = mac
                            self._cached_peer_macs[peer["name"].lower()] = {
                                "mac": mac,
                                "broadcast": str(lan_list[0].get("broadcast") or ""),
                                "dns": peer["dns"],
                            }

        for peer in raw_peers:
            if not peer["mac"]:
                cached = self._cached_peer_macs.get(peer["name"].lower())
                if cached:
                    peer["mac"] = cached["mac"]

        raw_peers.sort(key=lambda p: (not p["native_online"], not p["online"], p["name"].lower()))
        self._peers_cache = (now, raw_peers)
        return raw_peers

    async def wake_peer(self, target: str) -> dict[str, Any]:
        clean = target.strip()
        if not clean:
            raise ValueError("Provide a peer hostname or MAC address.")

        mac: str | None = None
        if _MAC_RE.match(clean):
            mac = clean.replace("-", ":").upper()
        else:
            cached = self._cached_peer_macs.get(clean.lower())
            if cached and cached.get("mac"):
                mac = str(cached["mac"])
            elif self.config.lan_radar.main_pc_mac and clean.lower() in {"main", "main-pc", "ridaansh-pc"}:
                mac = self.config.lan_radar.main_pc_mac

        if not mac:
            raise FileNotFoundError(
                f"No MAC address cached for '{clean}'. Provide a MAC address (XX:XX:XX:XX:XX:XX) or wake via LAN Radar."
            )

        if self.lan_radar is not None:
            res = await self.lan_radar.send_wol(mac=mac)
            return {"ok": True, "mac": mac, "relayed": False, "via": "lan_radar", "detail": res}
        return {"ok": True, "mac": mac, "relayed": False, "via": "direct"}

    def get_host_clipboard(self) -> str:
        if os.environ.get("PYTEST_CURRENT_TEST") or sys.platform != "win32":
            return self._mem_clipboard
        return _win32_get_clipboard_text()

    async def set_host_clipboard(self, text: str) -> None:
        if len(text) > _MAX_CLIPBOARD_CHARS:
            raise ValueError(f"Clipboard text exceeds {_MAX_CLIPBOARD_CHARS} character limit.")
        self._mem_clipboard = text
        if not os.environ.get("PYTEST_CURRENT_TEST") and sys.platform == "win32":
            ok = _win32_set_clipboard_text(text)
            if not ok:
                raise RuntimeError("Windows clipboard is currently locked by another process.")
        await self.event_bus.emit(
            SystemEvent(
                source_module="tailremote",
                event_type="REMOTE_CLIPBOARD_SYNC",
                severity="INFO",
                payload={"chars": len(text), "message": f"TailRemote pushed {len(text)} chars to host clipboard."},
            )
        )

    async def save_dropped_file(
        self,
        filename: str,
        data: bytes,
        destination: DropDestination = "downloads",
    ) -> dict[str, Any]:
        if len(data) > _MAX_UPLOAD_BYTES:
            raise ValueError("Uploaded file exceeds 50 MB limit.")
        safe_name = _sanitize_filename(filename)

        if destination == "desktop":
            target_dir = Path.home() / "Desktop"
        elif destination == "vault":
            target_dir = self.config.home_vault_path / "Downloads"
        else:
            target_dir = Path.home() / "Downloads"

        if os.environ.get("PYTEST_CURRENT_TEST"):
            target_dir = self.config.data_dir_path / "remote_drops" / destination

        target_dir.mkdir(parents=True, exist_ok=True)
        dest = (target_dir / safe_name).resolve()
        if not dest.is_relative_to(target_dir.resolve()):
            raise PermissionError("Invalid upload path.")

        if dest.exists():
            stem, suffix = dest.stem, dest.suffix
            dest = target_dir / f"{stem}-{uuid.uuid4().hex[:6]}{suffix}"

        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, dest)

        await self.event_bus.emit(
            SystemEvent(
                source_module="tailremote",
                event_type="REMOTE_FILE_DROPPED",
                severity="INFO",
                payload={
                    "filename": dest.name,
                    "destination": destination,
                    "size_bytes": len(data),
                    "message": f"TailRemote saved '{dest.name}' ({len(data)} B) to {destination}.",
                },
            )
        )
        return {
            "name": dest.name,
            "destination": destination,
            "path": str(dest),
            "size_bytes": len(data),
        }

    def build_connect_qr(self, base_url: str) -> dict[str, str]:
        clean_base = base_url.rstrip("/")
        url = f"{clean_base}/remote"
        qr = segno.make(url)
        svg = qr.svg_inline(scale=5, dark="#1C1917", light="#FFFFFF")
        return {"url": url, "qr_svg": svg}

    async def get_status(self, base_url: str, is_same_device: bool) -> dict[str, Any]:
        displays = [d.to_dict() for d in self.list_displays()]
        peers = await self.discover_peers(force=False)
        qr = self.build_connect_qr(base_url)
        return {
            "enabled": self.config.tailremote.enabled,
            "input_injection_enabled": self.config.tailremote.enable_input_injection,
            "same_device": is_same_device,
            "default_fps": self.config.tailremote.default_fps,
            "max_sessions": self.config.tailremote.max_sessions,
            "native_peer_port": self.config.tailremote.native_peer_port,
            "engine": "Win32 GDI BitBlt + TailRemote Binary Input (0x01-0x06)",
            "displays": displays,
            "sessions": self.list_sessions(),
            "peers": peers,
            "connect_url": qr["url"],
            "qr_svg": qr["qr_svg"],
        }
