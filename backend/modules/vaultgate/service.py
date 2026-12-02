from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
import hashlib
import hmac
import io
import json
import secrets
import shutil
import string
import time
import zipfile
from pathlib import Path
from typing import Any

import segno
from ulid import ULID

from core.config import IST, VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from modules.docforge import engine as docforge_engine

_BASE62_ALPHABET = string.ascii_letters + string.digits
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def generate_share_token(length: int = 22) -> str:
    return "".join(secrets.choice(_BASE62_ALPHABET) for _ in range(length))


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_pin_hash(pin: str, stored_hash: str) -> bool:
    try:
        scheme, salt_b64, dk_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_qr_svg(url: str) -> str:
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=5, border=2, dark="#18191B", light="#FFFFFF", xmldecl=False)
    return buf.getvalue().decode("utf-8")


def hash_visitor_ip(ip_str: str) -> str:
    return hashlib.sha256((ip_str or "unknown").encode("utf-8")).hexdigest()[:16]


def is_not_expired(expires_at_str: str) -> bool:
    try:
        exp = datetime.fromisoformat(expires_at_str)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=IST)
        return exp > datetime.now(IST)
    except Exception:
        return False


class VaultGateService:
    """Manages ephemeral VaultGate shares, PIN cookies, EXIF scrubbing, and Tailscale Funnel lifecycle."""

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        event_bus: EventBus,
        enable_cli_funnel: bool = True,
    ) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.enable_cli_funnel = enable_cli_funnel
        self._cookie_secret = secrets.token_bytes(32)
        self._tailscale_dns_name: str | None = None
        self._sweeper_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self.last_funnel_cli_status: str = "OFF"

    def start_sweeper(self) -> None:
        if self._sweeper_task is None or self._sweeper_task.done():
            self._stop_event.clear()
            self._sweeper_task = asyncio.create_task(self._sweeper_loop(), name="vaultgate-sweeper")

    async def stop_sweeper(self) -> None:
        self._stop_event.set()
        if self._sweeper_task and not self._sweeper_task.done():
            self._sweeper_task.cancel()
            try:
                await self._sweeper_task
            except asyncio.CancelledError:
                pass

    async def _sweeper_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.sweep_expired_shares()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(60.0)

    def make_pin_cookie_value(self, share_id: str, ttl_seconds: int = 900) -> str:
        exp = int(time.time()) + ttl_seconds
        msg = f"{share_id}:{exp}".encode("utf-8")
        sig = hmac.new(self._cookie_secret, msg, hashlib.sha256).hexdigest()
        return f"{exp}.{sig}"

    def verify_pin_cookie_value(self, share_id: str, cookie_val: str | None) -> bool:
        if not cookie_val or "." not in cookie_val:
            return False
        try:
            exp_s, sig = cookie_val.split(".", 1)
            exp = int(exp_s)
            if exp < int(time.time()):
                return False
            msg = f"{share_id}:{exp}".encode("utf-8")
            expected = hmac.new(self._cookie_secret, msg, hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig, expected)
        except Exception:
            return False

    async def _get_tailscale_dns_name(self) -> str | None:
        if self._tailscale_dns_name is not None:
            return self._tailscale_dns_name or None
        try:
            proc = await asyncio.create_subprocess_exec(
                "tailscale",
                "status",
                "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
            if proc.returncode == 0 and stdout:
                data = json.loads(stdout.decode("utf-8", errors="replace"))
                dns = str((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
                self._tailscale_dns_name = dns
                return dns or None
        except Exception:
            pass
        self._tailscale_dns_name = ""
        return None

    async def _run_funnel_cli(self, *args: str) -> tuple[bool, str]:
        if not self.enable_cli_funnel:
            return False, "cli_disabled_in_test"
        try:
            proc = await asyncio.create_subprocess_exec(
                "tailscale",
                "funnel",
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=2.5)
            out = (stdout or stderr).decode("utf-8", errors="replace").strip()
            return proc.returncode == 0, out or ("ok" if proc.returncode == 0 else "failed")
        except Exception as exc:
            return False, str(exc)

    async def enable_funnel(self) -> tuple[bool, str]:
        prefix = self.config.server.funnel_path_prefix
        target = f"http://127.0.0.1:{self.config.server.port}{prefix}"
        ok, msg = await self._run_funnel_cli("--bg", f"--set-path={prefix}", target)
        self.last_funnel_cli_status = "ENABLED" if ok else f"LOCAL_ONLY ({msg[:80]})"
        return ok, msg

    async def disable_funnel(self) -> tuple[bool, str]:
        prefix = self.config.server.funnel_path_prefix
        ok, msg = await self._run_funnel_cli(f"--set-path={prefix}", "off")
        self.last_funnel_cli_status = "OFF"
        return ok, msg

    async def active_share_count(self) -> int:
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT COUNT(*) FROM vaultgate_shares WHERE is_active = 1;")
            ).fetchone()
            return int(row[0]) if row else 0

    async def log_access(
        self,
        share_id: str,
        event_type: str,
        visitor_ip: str,
        user_agent: str | None = None,
    ) -> None:
        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO vaultgate_access_logs (share_id, timestamp, event_type, visitor_ip_hash, user_agent)
                VALUES (?, ?, ?, ?, ?)
                """,
                (share_id, now_ist_iso(), event_type, hash_visitor_ip(visitor_ip), (user_agent or "")[:200]),
            )
            await conn.commit()

    def _assert_shareable_source_path(self, candidate: Path) -> Path:
        allowed_roots = (
            self.config.home_vault_path.resolve(),
            self.config.clipdrop_storage_path.resolve(),
            self.config.docforge_output_path.resolve(),
        )
        if candidate.is_symlink():
            raise PermissionError("Symlink sharing is forbidden.")
        resolved = candidate.resolve()
        if not any(resolved.is_relative_to(r) for r in allowed_roots):
            raise PermissionError("Only Home Vault, ClipDrop, and DocForge files may be shared via VaultGate.")
        return resolved

    async def create_share(
        self,
        share_mode: str,
        created_by_node: str,
        ttl_minutes: int = 60,
        max_downloads: int | None = 1,
        pin: str | None = None,
        strip_exif: bool = True,
        file_id: str | None = None,
        relative_vault_path: str | None = None,
        clip_id: str | None = None,
        display_title: str | None = None,
        max_upload_bytes: int = 104_857_600,
    ) -> dict[str, Any]:
        if ttl_minutes < 1 or ttl_minutes > 10080:
            raise ValueError("ttl_minutes must be between 1 and 10080 (7 days max).")
        if max_downloads is not None and max_downloads < 1:
            raise ValueError("max_downloads must be at least 1 or omitted.")
        if pin is not None and pin != "":
            if not (4 <= len(pin) <= 6 and pin.isdigit()):
                raise ValueError("PIN must be 4 to 6 digits.")
        if max_upload_bytes < 1024 or max_upload_bytes > 104_857_600:
            raise ValueError("max_upload_bytes must be between 1 KB and 100 MB.")

        share_id = f"shr_{ULID()}"
        token = generate_share_token(22)
        created_at = now_ist_iso()
        expires_at = (datetime.now(IST) + timedelta(minutes=ttl_minutes)).isoformat(timespec="seconds")
        pin_hash = hash_pin(pin) if pin else None

        served_path: Path | None = None
        resolved_file_id: str | None = None
        resolved_clip_id: str | None = None
        title = (display_title or "").strip()

        if share_mode == "FILE_DOWNLOAD":
            src_path: Path | None = None
            if file_id:
                async with self.db.connect() as conn:
                    row = await (
                        await conn.execute("SELECT file_id, relative_path, filename FROM vault_files WHERE file_id = ?", (file_id,))
                    ).fetchone()
                if not row:
                    raise FileNotFoundError(f"Home Vault file_id not found: {file_id}")
                resolved_file_id = str(row["file_id"])
                src_path = self.config.home_vault_path / str(row["relative_path"])
                title = title or str(row["filename"])
            elif relative_vault_path:
                clean = relative_vault_path.strip().replace("\\", "/").lstrip("/")
                src_path = self.config.home_vault_path / clean
                title = title or src_path.name
            else:
                raise ValueError("FILE_DOWNLOAD share requires file_id or relative_vault_path.")

            safe_src = self._assert_shareable_source_path(src_path)
            if not safe_src.exists():
                raise FileNotFoundError("Target file or folder does not exist.")

            if safe_src.is_dir():
                max_zip_bytes = 200 * 1024 * 1024
                total_zip_bytes = 0
                zip_dst = self.config.vaultgate_staging_path / f"{share_id}.zip"
                try:
                    with zipfile.ZipFile(zip_dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        for item in safe_src.rglob("*"):
                            if item.is_file() and not item.is_symlink():
                                total_zip_bytes += item.stat().st_size
                                if total_zip_bytes > max_zip_bytes:
                                    raise ValueError("Folder exceeds 200 MB VaultGate zip limit.")
                                zf.write(item, arcname=item.relative_to(safe_src).as_posix())
                except Exception:
                    zip_dst.unlink(missing_ok=True)
                    raise
                served_path = zip_dst
                title = title if title.endswith(".zip") else f"{title}.zip"
            elif strip_exif and safe_src.suffix.lower() in _IMAGE_EXTS:
                clean_dst = self.config.vaultgate_staging_path / f"{share_id}{safe_src.suffix.lower()}"
                await asyncio.to_thread(docforge_engine.strip_exif_image, safe_src, clean_dst)
                served_path = clean_dst
            else:
                served_path = safe_src

        elif share_mode == "CLIP_VIEW":
            if not clip_id:
                raise ValueError("CLIP_VIEW share requires clip_id.")
            async with self.db.connect() as conn:
                row = await (await conn.execute("SELECT * FROM clips WHERE clip_id = ?", (clip_id,))).fetchone()
            if not row:
                raise FileNotFoundError(f"Clip not found: {clip_id}")
            if int(row["is_clipboard_auto"]) == 1:
                raise PermissionError("Auto-captured clipboard history items cannot be shared publicly via VaultGate.")
            resolved_clip_id = str(row["clip_id"])
            title = title or str(row["title"] or f"Clip {clip_id[-6:]}")
            if row["file_path"]:
                safe_src = self._assert_shareable_source_path(Path(str(row["file_path"])))
                if safe_src.exists():
                    if strip_exif and safe_src.suffix.lower() in _IMAGE_EXTS:
                        clean_dst = self.config.vaultgate_staging_path / f"{share_id}{safe_src.suffix.lower()}"
                        await asyncio.to_thread(docforge_engine.strip_exif_image, safe_src, clean_dst)
                        served_path = clean_dst
                    else:
                        served_path = safe_src

        elif share_mode == "UPLOAD_DROPBOX":
            title = title or f"File Upload Request ({share_id[-6:]})"
            (self.config.funnel_inbox_path / share_id).mkdir(parents=True, exist_ok=True)
        else:
            raise ValueError(f"Unsupported share_mode: {share_mode}")

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO vaultgate_shares (
                    share_id, share_token, share_mode, target_file_id, target_clip_id,
                    served_file_path, display_title, pin_hash, failed_pin_attempts,
                    max_downloads, download_count, max_upload_bytes, is_active,
                    created_by_node, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, ?, 1, ?, ?, ?)
                """,
                (
                    share_id,
                    token,
                    share_mode,
                    resolved_file_id,
                    resolved_clip_id,
                    str(served_path) if served_path else None,
                    title,
                    pin_hash,
                    max_downloads,
                    max_upload_bytes,
                    created_by_node,
                    created_at,
                    expires_at,
                ),
            )
            await conn.commit()

        funnel_ok, funnel_msg = await self.enable_funnel()
        dns_name = await self._get_tailscale_dns_name()
        local_url = f"/public/s/{token}"
        public_url = f"https://{dns_name}{local_url}" if dns_name else f"http://127.0.0.1:{self.config.server.port}{local_url}"
        qr_svg = generate_qr_svg(public_url)

        await self.event_bus.emit(
            SystemEvent(
                source_module="vaultgate",
                event_type="SHARE_CREATED",
                severity="INFO",
                payload={
                    "share_id": share_id,
                    "share_mode": share_mode,
                    "display_title": title,
                    "expires_at": expires_at,
                    "pin_protected": pin_hash is not None,
                    "message": f"Created VaultGate {share_mode} share '{title}' (TTL {ttl_minutes}m).",
                },
            )
        )

        return {
            "share_id": share_id,
            "share_token": token,
            "token": token,
            "share_mode": share_mode,
            "display_title": title,
            "pin_protected": pin_hash is not None,
            "has_pin": pin_hash is not None,
            "strip_exif": strip_exif,
            "max_downloads": max_downloads,
            "download_count": 0,
            "max_upload_bytes": max_upload_bytes,
            "is_active": True,
            "created_at": created_at,
            "expires_at": expires_at,
            "local_url": local_url,
            "public_url": public_url,
            "qr_svg": qr_svg,
            "funnel_cli_active": funnel_ok,
            "funnel_cli_message": funnel_msg,
        }

    async def list_shares(self, limit: int = 60) -> list[dict[str, Any]]:
        await self.sweep_expired_shares()
        dns_name = await self._get_tailscale_dns_name()
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM vaultgate_shares ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        out: list[dict[str, Any]] = []
        for r in rows:
            token = str(r["share_token"])
            local_url = f"/public/s/{token}"
            public_url = f"https://{dns_name}{local_url}" if dns_name else f"http://127.0.0.1:{self.config.server.port}{local_url}"
            out.append(
                {
                    "share_id": r["share_id"],
                    "share_token": token,
                    "token": token,
                    "share_mode": r["share_mode"],
                    "display_title": r["display_title"],
                    "pin_protected": bool(r["pin_hash"]),
                    "has_pin": bool(r["pin_hash"]),
                    "strip_exif": True,
                    "failed_pin_attempts": int(r["failed_pin_attempts"]),
                    "max_downloads": r["max_downloads"],
                    "download_count": int(r["download_count"]),
                    "max_upload_bytes": int(r["max_upload_bytes"] or 0),
                    "is_active": bool(r["is_active"]),
                    "created_at": r["created_at"],
                    "expires_at": r["expires_at"],
                    "revoked_at": r["revoked_at"],
                    "local_url": local_url,
                    "public_url": public_url,
                }
            )
        return out

    async def get_share_logs(self, share_id: str) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM vaultgate_access_logs WHERE share_id = ? ORDER BY timestamp DESC LIMIT 50",
                (share_id,),
            )
            return [dict(r) for r in await cur.fetchall()]

    async def revoke_share(self, share_id: str, reason: str = "manual_revoke") -> dict[str, Any]:
        now = now_ist_iso()
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "UPDATE vaultgate_shares SET is_active = 0, revoked_at = ? WHERE share_id = ? AND is_active = 1",
                (now, share_id),
            )
            changed = cur.rowcount
            await conn.commit()

        remaining = await self.active_share_count()
        funnel_disabled = False
        if remaining == 0:
            await self.disable_funnel()
            funnel_disabled = True

        if changed:
            await self.event_bus.emit(
                SystemEvent(
                    source_module="vaultgate",
                    event_type="SHARE_REVOKED",
                    severity="INFO",
                    payload={
                        "share_id": share_id,
                        "reason": reason,
                        "remaining_active": remaining,
                        "message": f"Revoked VaultGate share {share_id} ({reason}). Active shares: {remaining}.",
                    },
                )
            )
        return {"revoked": changed > 0, "share_id": share_id, "remaining_active": remaining, "funnel_disabled": funnel_disabled}

    async def killswitch_all(self) -> dict[str, Any]:
        now = now_ist_iso()
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "UPDATE vaultgate_shares SET is_active = 0, revoked_at = ? WHERE is_active = 1",
                (now,),
            )
            revoked_count = cur.rowcount
            await conn.commit()
        _, msg = await self.disable_funnel()
        await self.event_bus.emit(
            SystemEvent(
                source_module="vaultgate",
                event_type="FUNNEL_KILLSWITCH_ACTIVATED",
                severity="WARN",
                payload={
                    "revoked_count": revoked_count,
                    "message": f"Emergency Funnel Kill-Switch revoked {revoked_count} active share(s) and shut off Funnel.",
                },
            )
        )
        return {
            "revoked_count": revoked_count,
            "funnel_status": "OFF",
            "funnel_cli_message": msg,
            "message": f"Kill-switch complete: revoked {revoked_count} active share(s) and disabled Tailscale Funnel.",
        }

    async def sweep_expired_shares(self) -> dict[str, Any]:
        expired_ids: list[str] = []
        now = now_ist_iso()
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT share_id, expires_at, max_downloads, download_count FROM vaultgate_shares WHERE is_active = 1"
            )
            active_rows = await cur.fetchall()
            for r in active_rows:
                burned = r["max_downloads"] is not None and int(r["download_count"]) >= int(r["max_downloads"])
                if burned or not is_not_expired(str(r["expires_at"])):
                    expired_ids.append(str(r["share_id"]))

            for sid in expired_ids:
                await conn.execute(
                    "UPDATE vaultgate_shares SET is_active = 0, revoked_at = ? WHERE share_id = ?",
                    (now, sid),
                )
                await conn.execute(
                    """
                    INSERT INTO vaultgate_access_logs (share_id, timestamp, event_type, visitor_ip_hash, user_agent)
                    VALUES (?, ?, 'AUTO_REVOKED', 'sweeper', 'vaultgate-sweeper')
                    """,
                    (sid, now),
                )
            await conn.commit()

        remaining = await self.active_share_count()
        if expired_ids and remaining == 0:
            await self.disable_funnel()
        for sid in expired_ids:
            await self.event_bus.emit(
                SystemEvent(
                    source_module="vaultgate",
                    event_type="SHARE_EXPIRED",
                    severity="INFO",
                    payload={"share_id": sid, "remaining_active": remaining, "message": f"VaultGate share {sid} expired and auto-closed."},
                )
            )
        return {"expired_count": len(expired_ids), "remaining_active": remaining}
