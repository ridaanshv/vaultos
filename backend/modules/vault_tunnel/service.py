from __future__ import annotations

import asyncio
import hashlib
import mimetypes
from pathlib import Path
import re
import secrets
import time
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import httpx
from ulid import ULID

from core.config import VaultOSConfig, now_ist_iso, today_ist_str
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from core.memory_router import MemoryRouter
from modules.docforge.engine import assert_safe_public_url, sanitize_archived_html
from modules.netlens.service import NetLensService

_DANGEROUS_DOWNLOAD_EXTS = frozenset(
    {
        ".exe", ".dll", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse",
        ".mjs", ".msi", ".msp", ".msix", ".appx", ".appinstaller", ".application",
        ".scr", ".com", ".hta", ".jar", ".sh", ".reg", ".pif", ".cpl", ".ws", ".wsf",
        ".wsh", ".lnk", ".iso", ".img", ".msc", ".scf", ".url", ".pyw", ".xll",
    }
)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_DOWNLOAD_NAME_LEN = 120


def _extract_links(raw_html: str, base_url: str, limit: int = 40) -> list[dict[str, str]]:
    soup = BeautifulSoup(raw_html[:524_288], "html.parser")
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        try:
            resolved = urljoin(base_url, href)
            parsed = urlparse(resolved)
            scheme = parsed.scheme
            hostname = parsed.hostname
        except ValueError:
            continue
        if scheme not in {"http", "https"} or not hostname:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        text = " ".join(a.get_text(" ", strip=True).split())[:100] or resolved
        links.append({"text": text, "url": resolved})
        if len(links) >= limit:
            break
    return links


def _sanitize_download_name(url: str, content_type: str = "") -> str:
    parsed = urlparse(url)
    leaf = Path(parsed.path or "").name.strip()
    if not leaf or leaf in {".", ".."}:
        ext = mimetypes.guess_extension(content_type.split(";", 1)[0].strip()) or ".bin"
        leaf = f"tunnel-download-{str(ULID())[:8]}{ext}"
    cleaned = _SAFE_FILENAME_RE.sub("_", leaf).strip("._") or f"download-{str(ULID())[:8]}"
    raw_path = Path(cleaned)
    suffix = raw_path.suffix.lower()
    stem = raw_path.stem
    if len(suffix) > 20:
        stem = cleaned
        suffix = ""
    max_stem = max(1, _MAX_DOWNLOAD_NAME_LEN - len(suffix))
    short_stem = (stem[:max_stem].rstrip("._") or "download")[:max_stem]
    final_name = f"{short_stem}{suffix}"
    final_ext = Path(final_name).suffix.lower()
    if final_ext in _DANGEROUS_DOWNLOAD_EXTS:
        raise ValueError(f"Blocked potentially dangerous executable file extension: '{final_ext}'.")
    return final_name


def _write_exclusive_download(downloads_dir: Path, filename: str, data_bytes: bytes) -> Path:
    downloads_dir.mkdir(parents=True, exist_ok=True)
    root = downloads_dir.resolve()
    base_path = Path(filename)
    stem = base_path.stem
    suffix = base_path.suffix

    for attempt in range(16):
        if attempt == 0:
            cand_name = filename
        else:
            token = secrets.token_hex(4)
            max_stem = max(1, _MAX_DOWNLOAD_NAME_LEN - len(suffix) - len(token) - 1)
            short_stem = (stem[:max_stem].rstrip("._") or "download")[:max_stem]
            cand_name = f"{short_stem}-{token}{suffix}"
        candidate = (root / cand_name).resolve()
        if not candidate.is_relative_to(root):
            raise PermissionError("Invalid download destination path.")
        try:
            with candidate.open("xb") as fh:
                fh.write(data_bytes)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError("Unable to reserve a unique download filename.")


class VaultTunnelService:
    """
    MOD-08: Sandboxed Remote Web Browser controller with hardwired NetLens DNS policy gate,
    SSRF protection on every redirect hop, ephemeral RAM sessions, and 1-click Obsidian clipping.
    """

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        memory_router: MemoryRouter,
        event_bus: EventBus,
        netlens: NetLensService,
    ) -> None:
        self.config = config
        self.db = db
        self.memory_router = memory_router
        self.event_bus = event_bus
        self.netlens = netlens
        self._sessions: dict[str, dict[str, Any]] = {}

    def _purge_expired(self) -> None:
        now_m = time.monotonic()
        expired = [sid for sid, item in self._sessions.items() if item["_expires_mono"] <= now_m]
        for sid in expired:
            self._sessions.pop(sid, None)

    def _public_session_summary(self, item: dict[str, Any]) -> dict[str, Any]:
        remaining = max(0, int(item["_expires_mono"] - time.monotonic()))
        return {
            "session_id": item["session_id"],
            "url": item["url"],
            "title": item["title"],
            "status_code": item["status_code"],
            "content_bytes": item["content_bytes"],
            "link_count": len(item["links"]),
            "created_at": item["created_at"],
            "expires_in_seconds": remaining,
        }

    def _public_session_detail(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            **self._public_session_summary(item),
            "sanitized_html": item["sanitized_html"],
            "markdown_preview": item["markdown_preview"],
            "links": item["links"],
        }

    async def _validate_hop(
        self,
        url: str,
        client_ip: str,
        client_hostname: str,
    ) -> str:
        parsed = urlparse(url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Only public http:// and https:// URLs are allowed.")
        if parsed.scheme == "http" and (
            parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or "")
        ):
            raise ValueError("Credentials in cleartext HTTP URLs are blocked.")

        host = parsed.hostname.strip().lower()
        # Evaluate NetLens blocklist & Focus-Mode Shield BEFORE any OS DNS lookup
        if "." in host and not host.endswith((".local", ".ts.net")):
            try:
                nl = await self.netlens.resolve_and_record(
                    domain=host,
                    qtype="A",
                    client_ip=client_ip,
                    client_hostname=client_hostname,
                    perform_upstream=False,
                )
            except ValueError:
                nl = None
            if nl and nl["action"] in {"BLOCKED_LIST", "BLOCKED_FOCUS"}:
                raise PermissionError(
                    f"VaultTunnel blocked navigation to '{host}' via NetLens ({nl['action']}: {nl['matched_rule']})."
                )

        return await asyncio.to_thread(assert_safe_public_url, url)

    async def container_status(self) -> dict[str, Any]:
        c_url = self.config.vault_tunnel.container_url.strip()
        if not c_url:
            return {
                "mode": "builtin_zero_js_airlock",
                "sidecar_status": "unconfigured",
                "container_configured": False,
                "container_reachable": False,
                "container_url": None,
            }
        reachable = False
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(c_url)
                reachable = r.status_code < 500
        except Exception:
            reachable = False
        return {
            "mode": "builtin_zero_js_airlock",
            "sidecar_status": "reachable" if reachable else "unreachable",
            "container_configured": True,
            "container_reachable": reachable,
            "container_url": c_url if reachable else None,
        }

    async def launch_url(
        self,
        url: str,
        client_ip: str = "127.0.0.1",
        client_hostname: str = "vaultos-admin",
    ) -> dict[str, Any]:
        self._purge_expired()
        max_bytes = self.config.vault_tunnel.max_page_bytes
        max_redirects = 3
        raw_bytes = bytearray()
        final_status = 0
        completed_fetch = False

        try:
            async with asyncio.timeout(15.0):
                current_url = await self._validate_hop(url, client_ip, client_hostname)
                async with httpx.AsyncClient(
                    timeout=10.0,
                    follow_redirects=False,
                    headers={"User-Agent": "VaultOS-VaultTunnel/1.0", "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"},
                ) as client:
                    for hop in range(max_redirects + 1):
                        async with client.stream("GET", current_url) as resp:
                            final_status = resp.status_code
                            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                                if hop >= max_redirects:
                                    raise ValueError(f"Exceeded maximum redirect limit ({max_redirects}).")
                                next_url = urljoin(current_url, resp.headers["location"])
                                current_url = await self._validate_hop(next_url, client_ip, client_hostname)
                                continue
                            if resp.status_code >= 400:
                                raise ValueError(f"Remote page returned HTTP {resp.status_code}.")
                            async for chunk in resp.aiter_bytes(65536):
                                raw_bytes.extend(chunk)
                                if len(raw_bytes) > max_bytes:
                                    raise ValueError(f"Remote page exceeds {max_bytes} byte VaultTunnel cap.")
                            completed_fetch = True
                            break
        except TimeoutError as exc:
            raise ValueError("Remote page fetch timed out.") from exc
        except httpx.HTTPError as exc:
            raise ValueError(f"Remote page transport error: {exc.__class__.__name__}.") from exc

        if not completed_fetch or final_status < 200 or final_status >= 400:
            raise ValueError(f"Unable to fetch remote page (HTTP {final_status or 'no_response'}).")

        raw_html = raw_bytes.decode("utf-8", errors="replace")
        soup_title = BeautifulSoup(raw_html[:65536], "html.parser")
        title = (soup_title.title.string.strip() if soup_title.title and soup_title.title.string else current_url)[:140]
        sanitized_html, blocks = sanitize_archived_html(raw_html, title)
        links = _extract_links(raw_html, current_url)
        markdown_preview = f"Source URL: {current_url}\n\n" + "\n\n".join(blocks[:120])

        max_sessions = max(1, self.config.vault_tunnel.max_sessions)
        if len(self._sessions) >= max_sessions:
            oldest_id = min(self._sessions, key=lambda k: self._sessions[k]["_expires_mono"])
            self._sessions.pop(oldest_id, None)

        session_id = f"vtn_{ULID()}"
        session_obj = {
            "session_id": session_id,
            "url": current_url,
            "title": title,
            "status_code": final_status,
            "content_bytes": len(raw_bytes),
            "sanitized_html": sanitized_html,
            "markdown_preview": markdown_preview,
            "links": links,
            "created_at": now_ist_iso(),
            "_expires_mono": time.monotonic() + self.config.vault_tunnel.session_ttl_seconds,
        }
        self._sessions[session_id] = session_obj

        await self.event_bus.emit(
            SystemEvent(
                source_module="vault_tunnel",
                event_type="TUNNEL_SESSION_LAUNCHED",
                severity="INFO",
                payload={
                    "session_id": session_id,
                    "url": current_url,
                    "title": title,
                    "message": f"VaultTunnel opened isolated session for {current_url}.",
                },
            )
        )
        return self._public_session_detail(session_obj)

    def list_sessions(self) -> list[dict[str, Any]]:
        self._purge_expired()
        ordered = sorted(self._sessions.values(), key=lambda x: x["_expires_mono"], reverse=True)
        return [self._public_session_summary(item) for item in ordered]

    def get_session(self, session_id: str) -> dict[str, Any]:
        self._purge_expired()
        item = self._sessions.get(session_id)
        if not item:
            raise FileNotFoundError(f"VaultTunnel session not found or expired: {session_id}")
        return self._public_session_detail(item)

    def close_session(self, session_id: str) -> dict[str, Any]:
        self._purge_expired()
        removed = self._sessions.pop(session_id, None)
        if removed is None:
            raise FileNotFoundError(f"VaultTunnel session not found or expired: {session_id}")
        return {"closed": True, "session_id": session_id}

    async def clip_session_to_obsidian(
        self,
        session_id: str | None = None,
        tailscale_device: str = "vaultos-admin",
    ) -> dict[str, Any]:
        self._purge_expired()
        item: dict[str, Any] | None = None
        if session_id:
            item = self._sessions.get(session_id)
        elif self._sessions:
            latest_id = max(self._sessions, key=lambda k: self._sessions[k]["_expires_mono"])
            item = self._sessions[latest_id]
        if item is None:
            raise FileNotFoundError("No active VaultTunnel session to clip.")

        self.config.web_archive_path.mkdir(parents=True, exist_ok=True)
        snap_name = f"{today_ist_str()}-{item['session_id']}.html"
        snap_path = self.config.web_archive_path / snap_name
        await asyncio.to_thread(snap_path.write_text, item["sanitized_html"], "utf-8")

        note = await self.memory_router.write_obsidian_note(
            folder="04_Web_Archive",
            title=item["title"],
            body=item["markdown_preview"],
            source_module="vault_tunnel",
            tailscale_device=tailscale_device,
            tags=["vaultos/vault_tunnel", "vaultos/web_archive"],
            extra_frontmatter={
                "source_url": item["url"],
                "html_snapshot_path": str(snap_path),
            },
        )

        await self.event_bus.emit(
            SystemEvent(
                source_module="vault_tunnel",
                event_type="TUNNEL_PAGE_CLIPPED",
                severity="INFO",
                payload={
                    "session_id": item["session_id"],
                    "url": item["url"],
                    "obsidian_note_path": note["relative_path"],
                    "message": f"Clipped '{item['title']}' from VaultTunnel to {note['relative_path']}.",
                },
            )
        )
        return {
            "session_id": item["session_id"],
            "obsidian_note_path": note["relative_path"],
            "html_snapshot_path": str(snap_path),
            "hindsight_queued": note.get("hindsight_queued", False),
        }

    async def download_to_home_vault(
        self,
        url: str,
        client_ip: str = "127.0.0.1",
        client_hostname: str = "vaultos-admin",
        uploaded_by_node: str | None = None,
    ) -> dict[str, Any]:
        max_dl = self.config.vault_tunnel.max_download_bytes
        max_redirects = 3
        raw_bytes = bytearray()
        content_type = "application/octet-stream"
        final_status = 0
        completed_fetch = False

        try:
            async with asyncio.timeout(25.0):
                current_url = await self._validate_hop(url, client_ip, client_hostname)
                async with httpx.AsyncClient(
                    timeout=15.0,
                    follow_redirects=False,
                    headers={"User-Agent": "VaultOS-VaultTunnel/1.0"},
                ) as client:
                    for hop in range(max_redirects + 1):
                        async with client.stream("GET", current_url) as resp:
                            final_status = resp.status_code
                            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                                if hop >= max_redirects:
                                    raise ValueError(f"Exceeded maximum redirect limit ({max_redirects}).")
                                next_url = urljoin(current_url, resp.headers["location"])
                                current_url = await self._validate_hop(next_url, client_ip, client_hostname)
                                continue
                            if resp.status_code >= 400:
                                raise ValueError(f"Remote download returned HTTP {resp.status_code}.")
                            content_type = resp.headers.get("content-type", "application/octet-stream").split(";", 1)[0].strip()
                            async for chunk in resp.aiter_bytes(65536):
                                raw_bytes.extend(chunk)
                                if len(raw_bytes) > max_dl:
                                    raise ValueError(f"Download exceeds {max_dl} byte VaultTunnel cap.")
                            completed_fetch = True
                            break
        except TimeoutError as exc:
            raise ValueError("Remote download timed out.") from exc
        except httpx.HTTPError as exc:
            raise ValueError(f"Remote download transport error: {exc.__class__.__name__}.") from exc

        if not completed_fetch or final_status < 200 or final_status >= 400:
            raise ValueError(f"Download failed (HTTP {final_status or 'no_response'}).")

        filename = _sanitize_download_name(current_url, content_type)
        downloads_dir = self.config.downloads_vault_path
        data_bytes = bytes(raw_bytes)
        dest = await asyncio.to_thread(_write_exclusive_download, downloads_dir, filename, data_bytes)
        sha256 = hashlib.sha256(data_bytes).hexdigest()
        inner_rel = dest.relative_to(self.config.home_vault_path.resolve()).as_posix()
        mount_prefix = self.config.primary_vault_mount_name
        rel_path = f"{mount_prefix}/{inner_rel}" if mount_prefix else inner_rel
        now = now_ist_iso()
        file_id = f"vf_{ULID()}"

        try:
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    INSERT INTO vault_files (
                        file_id, relative_path, filename, extension, mime_type,
                        size_bytes, sha256_hash, is_magic_output, uploaded_by_node, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        file_id,
                        rel_path,
                        dest.name,
                        dest.suffix.lower(),
                        content_type or "application/octet-stream",
                        len(data_bytes),
                        sha256,
                        uploaded_by_node,
                        now,
                        now,
                    ),
                )
                await conn.commit()
        except BaseException:
            await asyncio.to_thread(dest.unlink, True)
            raise

        await self.db.upsert_fts(
            item_id=f"vault:{rel_path}",
            source_module="vault_file",
            title=dest.name,
            body_text=f"Downloaded via VaultTunnel from {current_url} into {rel_path}",
            tags="vault_file vault_tunnel download",
            created_at=now,
        )

        await self.event_bus.emit(
            SystemEvent(
                source_module="vault_tunnel",
                event_type="TUNNEL_FILE_DOWNLOADED",
                severity="INFO",
                payload={
                    "relative_path": rel_path,
                    "size_bytes": len(data_bytes),
                    "url": current_url,
                    "message": f"Saved VaultTunnel download '{dest.name}' ({len(data_bytes)} B) to Home Vault.",
                },
            )
        )
        return {
            "file_id": file_id,
            "relative_path": rel_path,
            "filename": dest.name,
            "size_bytes": len(data_bytes),
            "sha256_hash": sha256,
            "mime_type": content_type,
        }
