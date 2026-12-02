from __future__ import annotations

import asyncio
from datetime import datetime
import os
import secrets
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.config import IST, VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent

_BAK_MAGIC = b"VAULTOS_BAK1"


def _sqlite_online_backup(src_db: Path, dst_db: Path) -> None:
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_db))
    dst_conn = sqlite3.connect(str(dst_db))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _encrypt_backup_bytes(raw_zip: bytes, passphrase: str) -> bytes:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=salt,
        time_cost=2,
        memory_cost=32768,
        parallelism=2,
        hash_len=32,
        type=Type.ID,
    )
    ct = AESGCM(key).encrypt(nonce, raw_zip, _BAK_MAGIC)
    return _BAK_MAGIC + salt + nonce + ct


class BackupDaemon:
    """SPINE-05: Automated Off-Box '3-2-1' Cold Backup (SQLite online backup + Obsidian + DeadDrop metadata)."""

    def __init__(self, config: VaultOSConfig, db: DatabaseManager, event_bus: EventBus) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.pending_main_pc_sync: bool = False
        self.last_backup_path: Path | None = None

    def _build_backup_sync(self, passphrase: str | None) -> dict[str, Any]:
        if passphrase is not None and 0 < len(passphrase.strip()) < 8:
            raise ValueError("Backup encryption passphrase must be at least 8 characters (or omit for unencrypted zip).")
        self.config.backups_path.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(IST).strftime("%Y%m%d-%H%M%S")
        key_str = (passphrase or os.environ.get("VAULTOS_BACKUP_KEY") or "").strip()

        with tempfile.TemporaryDirectory(prefix="vaultos_bak_") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            db_snap = tmp_dir / "vaultos_snapshot.db"
            if self.db.db_path.exists():
                _sqlite_online_backup(self.db.db_path, db_snap)

            zip_tmp = tmp_dir / f"vaultos-backup-{stamp}.zip"
            file_count = 0
            with zipfile.ZipFile(zip_tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                if db_snap.exists():
                    zf.write(db_snap, arcname="vaultos_snapshot.db")
                    file_count += 1
                obs_root = self.config.obsidian_vault_path
                if obs_root.exists():
                    for p in obs_root.rglob("*"):
                        if p.is_file() and not p.is_symlink():
                            zf.write(p, arcname=f"ObsidianVault/{p.relative_to(obs_root).as_posix()}")
                            file_count += 1
                if self.config.deaddrop_meta_path.exists():
                    zf.write(self.config.deaddrop_meta_path, arcname="deaddrop_vault_meta.json")
                    file_count += 1
                cfg_yaml = self.config.repo_root / "config" / "vaultos.yaml"
                if cfg_yaml.exists():
                    zf.write(cfg_yaml, arcname="config/vaultos.yaml")
                    file_count += 1

            raw_zip = zip_tmp.read_bytes()
            if key_str:
                enc_bytes = _encrypt_backup_bytes(raw_zip, key_str)
                final_path = self.config.backups_path / f"vaultos-backup-{stamp}.zip.enc"
                final_path.write_bytes(enc_bytes)
                encrypted = True
            else:
                final_path = self.config.backups_path / f"vaultos-backup-{stamp}.zip"
                final_path.write_bytes(raw_zip)
                encrypted = False
            try:
                os.chmod(final_path, 0o600)
            except OSError:
                pass

        synced_to_main = False
        sync_target = self.config.backup.main_pc_sync_path.strip()
        if sync_target:
            target_dir = Path(sync_target)
            if target_dir.exists() and target_dir.is_dir():
                shutil.copy2(final_path, target_dir / final_path.name)
                synced_to_main = True
                self.pending_main_pc_sync = False
            else:
                self.pending_main_pc_sync = True

        self.last_backup_path = final_path
        return {
            "filename": final_path.name,
            "path": str(final_path),
            "size_bytes": final_path.stat().st_size,
            "file_count": file_count,
            "encrypted": encrypted,
            "cipher": "Argon2id+AES-256-GCM" if encrypted else "plain_zip",
            "synced_to_main_pc": synced_to_main,
            "pending_main_pc_sync": self.pending_main_pc_sync,
            "created_at": now_ist_iso(),
        }

    async def trigger_backup(self, passphrase: str | None = None) -> dict[str, Any]:
        result = await asyncio.to_thread(self._build_backup_sync, passphrase)
        await self.event_bus.emit(
            SystemEvent(
                source_module="spine_backup",
                event_type="COLD_BACKUP_COMPLETED",
                severity="INFO",
                payload={
                    "filename": result["filename"],
                    "size_bytes": result["size_bytes"],
                    "encrypted": result["encrypted"],
                    "message": (
                        f"SPINE-05 backup '{result['filename']}' created ({result['size_bytes']} B, "
                        + ("AES-256-GCM encrypted" if result["encrypted"] else "unencrypted zip")
                        + ")."
                    ),
                },
            )
        )
        return result

    async def sync_latest_to_main_pc(self) -> bool:
        sync_target = self.config.backup.main_pc_sync_path.strip()
        if not sync_target or not self.last_backup_path or not self.last_backup_path.exists():
            return False
        target_dir = Path(sync_target)
        if not target_dir.exists() or not target_dir.is_dir():
            return False
        await asyncio.to_thread(shutil.copy2, self.last_backup_path, target_dir / self.last_backup_path.name)
        self.pending_main_pc_sync = False
        return True

    def list_backups(self) -> list[dict[str, Any]]:
        bdir = self.config.backups_path
        if not bdir.exists():
            return []
        items: list[dict[str, Any]] = []
        for p in sorted(bdir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and not p.is_symlink():
                st = p.stat()
                items.append(
                    {
                        "filename": p.name,
                        "size_bytes": st.st_size,
                        "encrypted": p.name.endswith(".enc"),
                        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=IST).isoformat(timespec="seconds"),
                    }
                )
        return items[:30]
