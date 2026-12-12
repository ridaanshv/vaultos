from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any
import zipfile

import httpx
from ulid import ULID

from core.config import IST, VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent

_SAFE_UPLOAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_TS_NET_HOST_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.ts\.net$", re.IGNORECASE)
_SKIP_DIR_NAMES = frozenset(
    {
        ".trash",
        ".git",
        "node_modules",
        "$recycle.bin",
        "system volume information",
        "vault_data",
        "__pycache__",
    }
)
_MAX_LIST_ENTRIES = 400
_MAX_TEXT_EDIT_BYTES = 2 * 1024 * 1024  # 2 MB
_MAX_ZIP_FILES = 2000
_MAX_ZIP_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
_MAX_SEARCH_SCAN = 5000


class ConflictError(Exception):
    """Raised when optimistic concurrency check (e.g. mtime) fails."""


def sanitize_filename(name: str) -> str:
    base = Path(name).name.strip()
    cleaned = _UNSAFE_FILENAME_RE.sub("_", base).strip(". ")
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("Invalid filename.")
    return cleaned[:180]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def _disk_usage_safe(path: Path) -> dict[str, int | None]:
    try:
        usage = shutil.disk_usage(path)
        return {"free_bytes": int(usage.free), "total_bytes": int(usage.total)}
    except OSError:
        return {"free_bytes": None, "total_bytes": None}


class HomeVaultService:
    def __init__(self, config: VaultOSConfig, db: DatabaseManager, event_bus: EventBus) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus

    def _has_symlink(self, target: Path, root: Path) -> bool:
        cur = target
        while True:
            if cur.is_symlink():
                return True
            if cur == root or cur.parent == cur:
                break
            cur = cur.parent
        return False

    def _all_accessible_roots(self, role: str) -> dict[str, Path]:
        roots = self.config.configured_vault_roots
        if roots:
            if role == "ADMIN":
                return roots
            return {"Shared": roots["Shared"]} if "Shared" in roots else {}
        base = self.config.home_vault_path
        if role == "ADMIN":
            return {"HomeVault": base}
        return {"Shared": base / "Shared"}

    def _root_for_norm_rel(self, norm_rel: str) -> tuple[str, Path]:
        roots = self.config.configured_vault_roots
        if roots:
            mount_name = norm_rel.split("/", 1)[0]
            if mount_name not in roots:
                raise FileNotFoundError(f"Unknown Home Vault mount: {mount_name}")
            return mount_name, roots[mount_name].resolve()
        return "HomeVault", self.config.home_vault_path.resolve()

    def _root_by_name(self, root_name: str) -> Path:
        roots = self.config.configured_vault_roots
        if roots:
            if root_name not in roots:
                raise FileNotFoundError(f"Unknown Home Vault mount: {root_name}")
            return roots[root_name].resolve()
        if root_name in {"", "HomeVault"}:
            return self.config.home_vault_path.resolve()
        raise FileNotFoundError(f"Unknown Home Vault root: {root_name}")

    def _strip_mount_prefix(self, norm_rel: str, root_name: str) -> str:
        roots = self.config.configured_vault_roots
        if roots:
            prefix = f"{root_name}/"
            if norm_rel == root_name:
                return ""
            if norm_rel.startswith(prefix):
                return norm_rel[len(prefix) :]
        return norm_rel

    def resolve_safe_path(self, rel_path: str, role: str) -> tuple[Path, str]:
        roots = self.config.configured_vault_roots
        clean_rel = rel_path.strip().replace("\\", "/").lstrip("/")

        if roots:
            if role != "ADMIN":
                if "Shared" not in roots:
                    raise PermissionError("Shared folder mount is not configured.")
                if not clean_rel:
                    clean_rel = "Shared"
                elif clean_rel != "Shared" and not clean_rel.startswith("Shared/"):
                    raise PermissionError("MEMBER role is restricted to the Shared/ folder in Home Vault.")
            if not clean_rel:
                raise ValueError("Select a mounted Home Vault folder first.")
            mount_name, _, sub_rel = clean_rel.partition("/")
            if mount_name not in roots:
                raise FileNotFoundError(f"Unknown Home Vault mount: {mount_name}")
            mount_root = roots[mount_name]
            if not mount_root.exists():
                raise FileNotFoundError(f"Live Home Vault mount '{mount_name}' is currently offline.")
            root_resolved = mount_root.resolve()
            unres = mount_root / sub_rel if sub_rel else mount_root
            if self._has_symlink(unres, mount_root):
                raise PermissionError("Symlink traversal inside HomeVault is forbidden.")
            resolved = unres.resolve()
            if not resolved.is_relative_to(root_resolved):
                raise PermissionError("Path traversal outside HomeVault is forbidden.")
            inner_rel = "" if resolved == root_resolved else resolved.relative_to(root_resolved).as_posix()
            norm_rel = f"{mount_name}/{inner_rel}" if inner_rel else mount_name
            return resolved, norm_rel

        root = self.config.home_vault_path.resolve()
        if role != "ADMIN":
            if not clean_rel:
                clean_rel = "Shared"
            elif clean_rel != "Shared" and not clean_rel.startswith("Shared/"):
                raise PermissionError("MEMBER role is restricted to the Shared/ folder in Home Vault.")

        unres = self.config.home_vault_path / clean_rel if clean_rel else self.config.home_vault_path
        if self._has_symlink(unres, self.config.home_vault_path):
            raise PermissionError("Symlink traversal inside HomeVault is forbidden.")

        resolved = unres.resolve()
        if not resolved.is_relative_to(root):
            raise PermissionError("Path traversal outside HomeVault is forbidden.")

        norm_rel = "" if resolved == root else resolved.relative_to(root).as_posix()
        return resolved, norm_rel

    async def get_bridge_status(self, role: str) -> dict[str, Any]:
        roots = self.config.configured_vault_roots
        mounts: list[dict[str, Any]] = []
        for name, path in roots.items():
            if role != "ADMIN" and name != "Shared":
                continue
            online = path.exists()
            usage = _disk_usage_safe(path) if online else {"free_bytes": None, "total_bytes": None}
            item: dict[str, Any] = {
                "name": name,
                "online": online,
                "free_bytes": usage["free_bytes"],
                "total_bytes": usage["total_bytes"],
            }
            if role == "ADMIN":
                item["path"] = str(path)
            mounts.append(item)

        local_3000_online = False
        if role == "ADMIN" and self.config.storage.home_vault_server_url:
            try:
                async with httpx.AsyncClient(timeout=0.6) as client:
                    r = await client.get("http://127.0.0.1:3000/health")
                    local_3000_online = r.status_code < 400
            except Exception:
                local_3000_online = False

        return {
            "live_mode": bool(roots),
            "mounts": mounts,
            "server_url": self.config.storage.home_vault_server_url.strip() if role == "ADMIN" else None,
            "local_port_3000_online": local_3000_online,
            "admin_port": (
                self.config.home_vault_admin.port
                if (role == "ADMIN" and self.config.home_vault_admin.enabled)
                else None
            ),
        }

    async def list_directory(
        self,
        rel_path: str,
        role: str,
        sort_by: str = "name",
        sort_dir: str = "asc",
    ) -> dict[str, Any]:
        roots = self.config.configured_vault_roots
        clean_req = rel_path.strip().replace("\\", "/").lstrip("/")
        sort_field = sort_by.strip().lower() if sort_by.strip().lower() in {"name", "size", "date"} else "name"
        reverse = sort_dir.strip().lower() == "desc"

        if roots and role == "ADMIN" and not clean_req:
            entries: list[dict[str, Any]] = []
            folders: list[dict[str, Any]] = []
            for name, path in roots.items():
                online = path.exists()
                usage = _disk_usage_safe(path) if online else {"free_bytes": None, "total_bytes": None}
                folders.append({"name": name, "relative_path": name})
                entries.append(
                    {
                        "name": name,
                        "relative_path": name,
                        "is_dir": True,
                        "is_mount": True,
                        "mount_online": online,
                        "free_bytes": usage["free_bytes"],
                        "total_bytes": usage["total_bytes"],
                        "size_bytes": 0,
                        "mime_type": None,
                        "sha256_hash": None,
                        "modified_at": "",
                        "file_id": None,
                        "is_duplicate": False,
                    }
                )
            return {
                "path": "",
                "current_path": "",
                "breadcrumbs": [{"label": "Home Vault", "path": ""}],
                "entries": entries,
                "count": len(entries),
                "folders": folders,
                "files": [],
            }

        target_dir, norm_rel = self.resolve_safe_path(rel_path, role)
        if not target_dir.exists() or not target_dir.is_dir():
            raise FileNotFoundError(f"Directory not found: {norm_rel or '/'}")

        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT file_id, relative_path, sha256_hash, is_magic_output, uploaded_by_node, created_at FROM vault_files"
            )
            db_rows = [dict(r) for r in await cur.fetchall()]

        by_path = {r["relative_path"]: r for r in db_rows}
        hash_paths: dict[str, list[str]] = {}
        for r in db_rows:
            hash_paths.setdefault(r["sha256_hash"], []).append(r["relative_path"])

        folders = []
        files: list[dict[str, Any]] = []
        if roots:
            mount_name = norm_rel.split("/", 1)[0]
            root = roots[mount_name].resolve()
        else:
            mount_name = ""
            root = self.config.home_vault_path.resolve()

        def _scan_dir() -> list[Path]:
            items = [p for p in target_dir.iterdir() if p.name.lower() not in _SKIP_DIR_NAMES]
            items.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
            return items[:_MAX_LIST_ENTRIES]

        for entry in await asyncio.to_thread(_scan_dir):
            if entry.is_symlink():
                continue
            try:
                res = entry.resolve()
                if not res.is_relative_to(root):
                    continue
                inner_rel = res.relative_to(root).as_posix()
                entry_rel = f"{mount_name}/{inner_rel}" if mount_name else inner_rel
                if entry.is_dir():
                    stat = entry.stat()
                    folders.append(
                        {
                            "name": entry.name,
                            "relative_path": entry_rel,
                            "_mtime": stat.st_mtime,
                            "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=IST).isoformat(timespec="seconds"),
                        }
                    )
                elif entry.is_file():
                    stat = entry.stat()
                    meta = by_path.get(entry_rel)
                    sha = meta["sha256_hash"] if meta else None
                    dups = [p for p in hash_paths.get(sha, []) if p != entry_rel] if sha else []
                    mime, _ = mimetypes.guess_type(entry.name)
                    mtime_iso = datetime.fromtimestamp(stat.st_mtime, tz=IST).isoformat(timespec="seconds")
                    files.append(
                        {
                            "file_id": meta["file_id"] if meta else None,
                            "name": entry.name,
                            "relative_path": entry_rel,
                            "extension": entry.suffix.lower(),
                            "mime_type": mime or "application/octet-stream",
                            "size_bytes": stat.st_size,
                            "sha256_hash": sha,
                            "is_duplicate": len(dups) > 0,
                            "duplicate_of": dups[0] if dups else None,
                            "is_magic_output": bool(meta["is_magic_output"]) if meta else False,
                            "created_at": meta["created_at"] if meta else "",
                            "modified_at": (meta["created_at"] if meta else "") or mtime_iso,
                            "_mtime": stat.st_mtime,
                        }
                    )
            except OSError:
                continue

        if sort_field == "date":
            folders.sort(key=lambda d: (d.get("_mtime", 0.0), d["name"].lower()), reverse=reverse)
            files.sort(key=lambda f: (f.get("_mtime", 0.0), f["name"].lower()), reverse=reverse)
        elif sort_field == "size":
            folders.sort(key=lambda d: d["name"].lower(), reverse=reverse)
            files.sort(key=lambda f: (int(f["size_bytes"]), f["name"].lower()), reverse=reverse)
        else:
            folders.sort(key=lambda d: d["name"].lower(), reverse=reverse)
            files.sort(key=lambda f: f["name"].lower(), reverse=reverse)

        for d in folders:
            d.pop("_mtime", None)
        for fi in files:
            fi.pop("_mtime", None)

        breadcrumbs: list[dict[str, str]] = (
            [{"label": "Home Vault", "path": ""}] if role == "ADMIN" else [{"label": "Shared", "path": "Shared"}]
        )
        if norm_rel:
            parts = norm_rel.split("/")
            acc: list[str] = []
            for part in parts:
                acc.append(part)
                joined = "/".join(acc)
                if role != "ADMIN" and joined == "Shared":
                    continue
                breadcrumbs.append({"label": part, "path": joined})

        entries = []
        for f in folders:
            entries.append(
                {
                    "name": f["name"],
                    "relative_path": f["relative_path"],
                    "is_dir": True,
                    "size_bytes": 0,
                    "mime_type": None,
                    "sha256_hash": None,
                    "modified_at": f.get("modified_at", ""),
                    "file_id": None,
                    "is_duplicate": False,
                }
            )
        for fi in files:
            entries.append(
                {
                    **fi,
                    "is_dir": False,
                    "modified_at": fi.get("modified_at") or fi.get("created_at") or "",
                }
            )

        return {
            "path": norm_rel,
            "current_path": norm_rel,
            "breadcrumbs": breadcrumbs,
            "entries": entries,
            "count": len(entries),
            "folders": folders,
            "files": files,
        }

    def mkdir(self, rel_path: str, role: str) -> dict[str, Any]:
        target, norm_rel = self.resolve_safe_path(rel_path, role)
        if not norm_rel:
            raise ValueError("Folder name is required.")
        target.mkdir(parents=True, exist_ok=True)
        return {"relative_path": norm_rel, "created": True}

    def _relative_path_for_file(self, resolved: Path) -> str:
        roots = self.config.configured_vault_roots
        if roots:
            ordered = sorted(
                ((name, path.resolve()) for name, path in roots.items() if path.exists()),
                key=lambda item: len(str(item[1])),
                reverse=True,
            )
            for name, root in ordered:
                if resolved.is_relative_to(root):
                    inner = resolved.relative_to(root).as_posix()
                    return f"{name}/{inner}"
            raise PermissionError("File outside configured Home Vault roots cannot be indexed.")
        root = self.config.home_vault_path.resolve()
        if not resolved.is_relative_to(root):
            raise PermissionError("File outside HomeVault cannot be indexed.")
        return resolved.relative_to(root).as_posix()

    async def index_existing_file(
        self,
        full_path: Path,
        uploaded_by_node: str | None = None,
        is_magic_output: bool = False,
    ) -> dict[str, Any]:
        resolved = full_path.resolve()
        rel_path = self._relative_path_for_file(resolved)
        sha = sha256_file(resolved)
        size_bytes = resolved.stat().st_size
        mime, _ = mimetypes.guess_type(resolved.name)
        mime_type = mime or "application/octet-stream"
        now = now_ist_iso()
        file_id = f"vf_{ULID()}"

        async with self.db.connect() as conn:
            existing = await (
                await conn.execute("SELECT file_id FROM vault_files WHERE relative_path = ?", (rel_path,))
            ).fetchone()
            if existing:
                file_id = str(existing["file_id"])
                await conn.execute(
                    """
                    UPDATE vault_files
                    SET filename = ?, extension = ?, mime_type = ?, size_bytes = ?, sha256_hash = ?,
                        is_magic_output = ?, updated_at = ?
                    WHERE file_id = ?
                    """,
                    (
                        resolved.name,
                        resolved.suffix.lower(),
                        mime_type,
                        size_bytes,
                        sha,
                        1 if is_magic_output else 0,
                        now,
                        file_id,
                    ),
                )
            else:
                await conn.execute(
                    """
                    INSERT INTO vault_files (
                        file_id, relative_path, filename, extension, mime_type, size_bytes,
                        sha256_hash, is_magic_output, uploaded_by_node, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        file_id,
                        rel_path,
                        resolved.name,
                        resolved.suffix.lower(),
                        mime_type,
                        size_bytes,
                        sha,
                        1 if is_magic_output else 0,
                        uploaded_by_node,
                        now,
                        now,
                    ),
                )
            dup_cur = await conn.execute(
                "SELECT relative_path FROM vault_files WHERE sha256_hash = ? AND relative_path != ?",
                (sha, rel_path),
            )
            dups = [str(r["relative_path"]) for r in await dup_cur.fetchall()]
            await conn.commit()

        await self.db.upsert_fts(
            item_id=f"vault:{rel_path}",
            source_module="vault_file",
            title=resolved.name,
            body_text=f"Home Vault file {rel_path} ({mime_type}, {size_bytes} bytes)",
            tags=f"vault_file {resolved.suffix.lower().lstrip('.')}",
            created_at=now,
        )

        return {
            "file_id": file_id,
            "relative_path": rel_path,
            "filename": resolved.name,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "sha256_hash": sha,
            "is_duplicate": len(dups) > 0,
            "duplicate_of": dups[0] if dups else None,
            "created_at": now,
        }

    async def _remap_db_paths(self, old_rel: str, new_rel: str, is_dir: bool) -> None:
        now = now_ist_iso()
        async with self.db.connect() as conn:
            if not is_dir:
                new_name = Path(new_rel).name
                new_ext = Path(new_rel).suffix.lower()
                row = await (
                    await conn.execute(
                        "SELECT mime_type, size_bytes FROM vault_files WHERE relative_path = ?",
                        (old_rel,),
                    )
                ).fetchone()
                await conn.execute(
                    """
                    UPDATE vault_files
                    SET relative_path = ?, filename = ?, extension = ?, updated_at = ?
                    WHERE relative_path = ?
                    """,
                    (new_rel, new_name, new_ext, now, old_rel),
                )
                await conn.commit()
                await self.db.delete_fts(f"vault:{old_rel}")
                if row:
                    await self.db.upsert_fts(
                        item_id=f"vault:{new_rel}",
                        source_module="vault_file",
                        title=new_name,
                        body_text=f"Home Vault file {new_rel} ({row['mime_type']}, {row['size_bytes']} bytes)",
                        tags=f"vault_file {new_ext.lstrip('.')}",
                        created_at=now,
                    )
                return

            prefix = f"{old_rel}/"
            cur = await conn.execute(
                "SELECT file_id, relative_path, filename, extension, mime_type, size_bytes FROM vault_files WHERE relative_path LIKE ?",
                (f"{prefix}%",),
            )
            rows = [dict(r) for r in await cur.fetchall()]
            for r in rows:
                updated_rel = f"{new_rel}/{r['relative_path'][len(prefix):]}"
                await conn.execute(
                    "UPDATE vault_files SET relative_path = ?, updated_at = ? WHERE file_id = ?",
                    (updated_rel, now, r["file_id"]),
                )
                await self.db.delete_fts(f"vault:{r['relative_path']}")
                await self.db.upsert_fts(
                    item_id=f"vault:{updated_rel}",
                    source_module="vault_file",
                    title=r["filename"],
                    body_text=f"Home Vault file {updated_rel} ({r['mime_type']}, {r['size_bytes']} bytes)",
                    tags=f"vault_file {str(r['extension'] or '').lstrip('.')}",
                    created_at=now,
                )
            await conn.commit()

    async def _delete_db_paths(self, norm_rel: str, is_dir: bool) -> None:
        to_delete_fts: list[str] = []
        async with self.db.connect() as conn:
            if not is_dir:
                await conn.execute("DELETE FROM vault_files WHERE relative_path = ?", (norm_rel,))
                to_delete_fts.append(f"vault:{norm_rel}")
            else:
                prefix = f"{norm_rel}/"
                cur = await conn.execute(
                    "SELECT relative_path FROM vault_files WHERE relative_path LIKE ?",
                    (f"{prefix}%",),
                )
                to_delete_fts.extend(f"vault:{r['relative_path']}" for r in await cur.fetchall())
                await conn.execute("DELETE FROM vault_files WHERE relative_path LIKE ?", (f"{prefix}%",))
            await conn.commit()
        for fts_id in to_delete_fts:
            await self.db.delete_fts(fts_id)

    async def rename_entry(self, rel_path: str, new_name: str, role: str = "ADMIN") -> dict[str, Any]:
        if "/" in new_name or "\\" in new_name:
            raise ValueError("New name must not contain path separators.")
        safe_name = sanitize_filename(new_name)
        target, norm_rel = self.resolve_safe_path(rel_path, role)
        if not norm_rel or (self.config.configured_vault_roots and "/" not in norm_rel):
            raise ValueError("Cannot rename a Home Vault mount root.")
        if not target.exists():
            raise FileNotFoundError(f"Item not found: {norm_rel}")
        dest = target.parent / safe_name
        if dest.exists():
            raise FileExistsError(f"An item named '{safe_name}' already exists in this folder.")
        is_dir = target.is_dir()
        await asyncio.to_thread(target.rename, dest)
        parent_rel = norm_rel.rsplit("/", 1)[0] if "/" in norm_rel else ""
        new_rel = f"{parent_rel}/{safe_name}" if parent_rel else safe_name
        await self._remap_db_paths(norm_rel, new_rel, is_dir=is_dir)
        return {"renamed": True, "old_path": norm_rel, "new_path": new_rel, "name": safe_name}

    async def move_entries(self, paths: list[str], dest_dir: str, role: str = "ADMIN") -> dict[str, Any]:
        if not paths:
            raise ValueError("At least one path is required to move.")
        dest_path, dest_norm = self.resolve_safe_path(dest_dir, role)
        if not dest_path.exists() or not dest_path.is_dir():
            raise FileNotFoundError(f"Destination folder not found: {dest_norm or '/'}")
        dest_resolved = dest_path.resolve()

        moved: list[dict[str, str]] = []
        for raw in paths:
            src_path, src_norm = self.resolve_safe_path(raw, role)
            if not src_norm or (self.config.configured_vault_roots and "/" not in src_norm):
                raise ValueError("Cannot move a Home Vault mount root.")
            if not src_path.exists():
                raise FileNotFoundError(f"Source item not found: {src_norm}")
            src_resolved = src_path.resolve()
            is_dir = src_resolved.is_dir()
            if is_dir and dest_resolved.is_relative_to(src_resolved):
                raise ValueError(f"Cannot move folder '{src_path.name}' into itself or a subfolder.")
            target_dest = dest_resolved / src_resolved.name
            if target_dest == src_resolved:
                continue
            if target_dest.exists():
                raise FileExistsError(f"Destination already contains '{src_resolved.name}'.")
            await asyncio.to_thread(shutil.move, str(src_resolved), str(target_dest))
            new_rel = f"{dest_norm}/{src_resolved.name}" if dest_norm else src_resolved.name
            await self._remap_db_paths(src_norm, new_rel, is_dir=is_dir)
            moved.append({"from_path": src_norm, "to_path": new_rel})

        return {"moved": moved, "count": len(moved)}

    async def save_single_upload(
        self,
        rel_dir: str,
        filename: str,
        data: bytes,
        role: str,
        uploaded_by_node: str | None,
    ) -> dict[str, Any]:
        safe_name = sanitize_filename(filename)
        target_dir, _ = self.resolve_safe_path(rel_dir, role)
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / safe_name
        dest.write_bytes(data)
        record = await self.index_existing_file(dest, uploaded_by_node=uploaded_by_node)
        await self.event_bus.emit(
            SystemEvent(
                source_module="home_vault",
                event_type="FILE_UPLOADED",
                severity="INFO",
                payload={
                    "relative_path": record["relative_path"],
                    "size_bytes": record["size_bytes"],
                    "is_duplicate": record["is_duplicate"],
                    "message": f"Uploaded {record['relative_path']} ({record['size_bytes']} B).",
                },
            )
        )
        return record

    async def save_chunk_upload(
        self,
        rel_dir: str,
        filename: str,
        upload_id: str,
        chunk_index: int,
        total_chunks: int,
        chunk_data: bytes,
        role: str,
        uploaded_by_node: str | None,
    ) -> dict[str, Any]:
        if not _SAFE_UPLOAD_ID_RE.match(upload_id):
            raise ValueError("Invalid upload_id format.")
        if chunk_index < 0 or total_chunks < 1 or total_chunks > 10000 or chunk_index >= total_chunks:
            raise ValueError("Invalid chunk_index or total_chunks bounds.")

        safe_name = sanitize_filename(filename)
        target_dir, _ = self.resolve_safe_path(rel_dir, role)
        chunk_dir = self.config.upload_chunks_path / upload_id
        chunk_dir.mkdir(parents=True, exist_ok=True)
        (chunk_dir / f"{chunk_index:06d}.part").write_bytes(chunk_data)

        received = sorted(chunk_dir.glob("*.part"))
        if len(received) < total_chunks:
            return {
                "completed": False,
                "upload_id": upload_id,
                "received_chunks": len(received),
                "total_chunks": total_chunks,
            }

        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / safe_name
        with dest.open("wb") as out_fh:
            for idx in range(total_chunks):
                part = chunk_dir / f"{idx:06d}.part"
                if not part.exists():
                    return {
                        "completed": False,
                        "upload_id": upload_id,
                        "received_chunks": len(received),
                        "total_chunks": total_chunks,
                    }
                out_fh.write(part.read_bytes())

        shutil.rmtree(chunk_dir, ignore_errors=True)
        record = await self.index_existing_file(dest, uploaded_by_node=uploaded_by_node)
        return {"completed": True, "file": record}

    def _dir_size_bytes(self, path: Path) -> int:
        total = 0
        for root_dir, _, filenames in os.walk(path):
            for fn in filenames:
                try:
                    total += (Path(root_dir) / fn).stat().st_size
                except OSError:
                    continue
        return total

    async def delete_file(self, rel_path: str) -> dict[str, Any]:
        target, norm_rel = self.resolve_safe_path(rel_path, role="ADMIN")
        if not norm_rel or (self.config.configured_vault_roots and "/" not in norm_rel):
            raise ValueError("Cannot delete a Home Vault mount root.")
        if not target.exists():
            raise FileNotFoundError(f"Item not found: {norm_rel}")

        is_dir = target.is_dir()
        root_name, root_path = self._root_for_norm_rel(norm_rel)
        trash_root = root_path / ".trash"
        trash_id = f"{int(time.time())}_{ULID()}_{sanitize_filename(target.name)}"
        entry_dir = trash_root / trash_id
        entry_dir.mkdir(parents=True, exist_ok=True)

        size_bytes = await asyncio.to_thread(self._dir_size_bytes, target) if is_dir else target.stat().st_size
        inner_rel = self._strip_mount_prefix(norm_rel, root_name)
        meta = {
            "id": trash_id,
            "root": root_name,
            "name": target.name,
            "original_rel_path": inner_rel,
            "relative_path": norm_rel,
            "is_dir": is_dir,
            "size_bytes": size_bytes,
            "deleted_at": now_ist_iso(),
        }
        item_dest = entry_dir / "item"
        await asyncio.to_thread(shutil.move, str(target), str(item_dest))
        (entry_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

        await self._delete_db_paths(norm_rel, is_dir=is_dir)
        return {
            "deleted": True,
            "trashed": True,
            "trash_id": trash_id,
            "root": root_name,
            "relative_path": norm_rel,
        }

    async def delete_entries(self, paths: list[str]) -> dict[str, Any]:
        deleted: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for p in paths:
            try:
                deleted.append(await self.delete_file(p))
            except Exception as exc:
                errors.append({"path": p, "error": str(exc)})
        if not deleted and errors:
            raise ValueError(errors[0]["error"])
        return {"deleted": deleted, "errors": errors}

    def _iter_trash_roots(self, root_filter: str | None = None) -> list[tuple[str, Path]]:
        roots = self.config.configured_vault_roots
        items = list(roots.items()) if roots else [("HomeVault", self.config.home_vault_path)]
        if root_filter:
            items = [(n, p) for n, p in items if n == root_filter]
        return [(n, p.resolve()) for n, p in items if p.exists()]

    async def list_trash(self, root_filter: str | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for root_name, root_path in self._iter_trash_roots(root_filter):
            trash_dir = root_path / ".trash"
            if not trash_dir.exists() or not trash_dir.is_dir():
                continue
            for child in trash_dir.iterdir():
                if child.is_dir():
                    meta_file = child / "meta.json"
                    if not meta_file.exists():
                        continue
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                        meta.setdefault("id", child.name)
                        meta.setdefault("root", root_name)
                        results.append(meta)
                    except Exception:
                        continue
                elif child.is_file():
                    stat = child.stat()
                    orig_name = child.name.split("_", 1)[1] if "_" in child.name else child.name
                    results.append(
                        {
                            "id": child.name,
                            "root": root_name,
                            "name": orig_name,
                            "original_rel_path": orig_name,
                            "relative_path": f"{root_name}/{orig_name}" if self.config.configured_vault_roots else orig_name,
                            "is_dir": False,
                            "size_bytes": stat.st_size,
                            "deleted_at": datetime.fromtimestamp(stat.st_mtime, tz=IST).isoformat(timespec="seconds"),
                            "_legacy": True,
                        }
                    )
        results.sort(key=lambda x: str(x.get("deleted_at") or ""), reverse=True)
        return results

    def _resolve_trash_entry(self, root_name: str, trash_id: str) -> tuple[Path, Path]:
        if not trash_id or "/" in trash_id or "\\" in trash_id or ".." in trash_id or "\x00" in trash_id or trash_id.startswith("."):
            raise ValueError("Invalid trash item ID.")
        root_path = self._root_by_name(root_name)
        trash_dir = (root_path / ".trash").resolve()
        entry = (trash_dir / trash_id).resolve()
        if not entry.is_relative_to(trash_dir) or entry == trash_dir or not entry.exists():
            raise FileNotFoundError("Trash item not found.")
        return root_path, entry

    async def restore_from_trash(self, root_name: str, trash_id: str) -> dict[str, Any]:
        root_path, entry = self._resolve_trash_entry(root_name, trash_id)
        if entry.is_file():
            orig_name = entry.name.split("_", 1)[1] if "_" in entry.name else entry.name
            dest = (root_path / sanitize_filename(orig_name)).resolve()
            src_payload = entry
            is_dir = False
            inner_rel = dest.relative_to(root_path).as_posix()
        else:
            meta_file = entry / "meta.json"
            src_payload = entry / "item"
            if not meta_file.exists() or not src_payload.exists():
                raise FileNotFoundError("Corrupted or missing trash item payload.")
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            orig_rel = str(meta.get("original_rel_path") or meta.get("name") or "restored_item").lstrip("/")
            is_dir = bool(meta.get("is_dir"))
            dest = (root_path / orig_rel).resolve()
            if not dest.is_relative_to(root_path) or dest == root_path:
                raise PermissionError("Invalid restore destination outside vault root.")
            inner_rel = dest.relative_to(root_path).as_posix()

        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            stem = dest.stem
            suffix = dest.suffix
            idx = 1
            while True:
                cand = dest.parent / (f"{dest.name} (restored-{idx})" if is_dir else f"{stem} (restored-{idx}){suffix}")
                if not cand.exists():
                    dest = cand
                    break
                idx += 1
            inner_rel = dest.relative_to(root_path).as_posix()

        await asyncio.to_thread(shutil.move, str(src_payload), str(dest))
        if entry.is_dir():
            await asyncio.to_thread(shutil.rmtree, str(entry), True)

        if dest.is_file():
            await self.index_existing_file(dest)

        restored_rel = f"{root_name}/{inner_rel}" if self.config.configured_vault_roots else inner_rel
        return {"restored": True, "root": root_name, "restored_path": restored_rel}

    async def delete_from_trash_forever(self, root_name: str, trash_id: str) -> dict[str, Any]:
        _, entry = self._resolve_trash_entry(root_name, trash_id)
        if entry.is_dir():
            await asyncio.to_thread(shutil.rmtree, str(entry), False)
        else:
            entry.unlink()
        return {"deleted": True, "root": root_name, "id": trash_id}

    async def empty_trash(self, root_filter: str | None = None) -> dict[str, Any]:
        removed = 0
        for _, root_path in self._iter_trash_roots(root_filter):
            trash_dir = root_path / ".trash"
            if not trash_dir.exists() or not trash_dir.is_dir():
                continue
            for child in list(trash_dir.iterdir()):
                if child.is_dir():
                    await asyncio.to_thread(shutil.rmtree, str(child), True)
                    removed += 1
                elif child.is_file():
                    child.unlink(missing_ok=True)
                    removed += 1
        return {"emptied": True, "removed_count": removed}

    async def read_text_file(self, rel_path: str, role: str) -> dict[str, Any]:
        target, norm_rel = self.resolve_safe_path(rel_path, role)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {norm_rel}")
        stat = target.stat()
        if stat.st_size > _MAX_TEXT_EDIT_BYTES:
            raise ValueError("File exceeds 2 MB in-browser text editor limit.")
        raw = await asyncio.to_thread(target.read_bytes)
        if b"\x00" in raw:
            raise ValueError("Binary file cannot be opened in the text editor.")
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("File is not valid UTF-8 text.") from exc
        return {
            "relative_path": norm_rel,
            "name": target.name,
            "content": text,
            "size_bytes": stat.st_size,
            "mtime_ms": int(stat.st_mtime * 1000),
        }

    async def save_text_file(
        self,
        rel_path: str,
        content: str,
        expected_mtime_ms: int | None,
        role: str = "ADMIN",
    ) -> dict[str, Any]:
        target, norm_rel = self.resolve_safe_path(rel_path, role)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {norm_rel}")
        encoded = content.encode("utf-8")
        if len(encoded) > _MAX_TEXT_EDIT_BYTES:
            raise ValueError("Text content exceeds 2 MB editor limit.")

        if expected_mtime_ms is not None:
            current_mtime_ms = int(target.stat().st_mtime * 1000)
            if abs(current_mtime_ms - expected_mtime_ms) > 50:
                raise ConflictError("File was modified on disk since you opened it. Reload before saving.")

        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        await asyncio.to_thread(tmp.write_bytes, encoded)
        await asyncio.to_thread(os.replace, str(tmp), str(target))
        await self.index_existing_file(target)
        stat = target.stat()
        return {
            "saved": True,
            "relative_path": norm_rel,
            "name": target.name,
            "size_bytes": stat.st_size,
            "mtime_ms": int(stat.st_mtime * 1000),
        }

    async def build_zip_archive(self, paths: list[str], role: str) -> tuple[Path, str]:
        if not paths:
            raise ValueError("At least one path is required for ZIP download.")
        unique_paths = list(dict.fromkeys(p.strip() for p in paths if p.strip()))
        resolved_items: list[tuple[Path, str, bool]] = []
        for p in unique_paths:
            target, norm_rel = self.resolve_safe_path(p, role)
            if not target.exists():
                raise FileNotFoundError(f"Item not found: {norm_rel}")
            arc_base = target.name or norm_rel or "HomeVault"
            resolved_items.append((target.resolve(), arc_base, target.is_dir()))

        archive_name = (
            f"{resolved_items[0][1]}.zip"
            if len(resolved_items) == 1
            else "homevault-selection.zip"
        )
        self.config.upload_chunks_path.mkdir(parents=True, exist_ok=True)
        zip_path = self.config.upload_chunks_path / f"zip-{ULID()}.zip"

        def _create_zip() -> None:
            file_count = 0
            total_bytes = 0
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
                for base_path, arc_base, is_dir in resolved_items:
                    if not is_dir:
                        sz = base_path.stat().st_size
                        file_count += 1
                        total_bytes += sz
                        if file_count > _MAX_ZIP_FILES or total_bytes > _MAX_ZIP_BYTES:
                            raise ValueError("ZIP selection exceeds safety limits.")
                        zf.write(base_path, arcname=arc_base)
                        continue

                    wrote_any = False
                    for root_dir, dirnames, filenames in os.walk(base_path, followlinks=False):
                        dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIR_NAMES and not (Path(root_dir) / d).is_symlink()]
                        rel_root = Path(root_dir).relative_to(base_path)
                        for fn in filenames:
                            if fn.lower() in _SKIP_DIR_NAMES:
                                continue
                            fp = Path(root_dir) / fn
                            if fp.is_symlink():
                                continue
                            try:
                                sz = fp.stat().st_size
                            except OSError:
                                continue
                            file_count += 1
                            total_bytes += sz
                            if file_count > _MAX_ZIP_FILES or total_bytes > _MAX_ZIP_BYTES:
                                raise ValueError("ZIP selection exceeds safety limits.")
                            arc = Path(arc_base) / rel_root / fn
                            zf.write(fp, arcname=arc.as_posix())
                            wrote_any = True
                    if not wrote_any:
                        zf.writestr(f"{arc_base}/", "")

        try:
            await asyncio.to_thread(_create_zip)
        except Exception:
            zip_path.unlink(missing_ok=True)
            raise
        return zip_path, archive_name

    async def search_files(self, query: str, role: str, limit: int = 100) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        roots = self._all_accessible_roots(role)
        use_mount_prefix = bool(self.config.configured_vault_roots)

        def _scan() -> list[dict[str, Any]]:
            matches: list[dict[str, Any]] = []
            visited = 0
            for root_name, root_dir in roots.items():
                if not root_dir.exists() or not root_dir.is_dir():
                    continue
                root_res = root_dir.resolve()
                for dirpath, dirnames, filenames in os.walk(root_res, followlinks=False):
                    dirnames[:] = [
                        d
                        for d in dirnames
                        if d.lower() not in _SKIP_DIR_NAMES and not (Path(dirpath) / d).is_symlink()
                    ]
                    rel_dir = Path(dirpath).relative_to(root_res).as_posix()
                    rel_dir = "" if rel_dir == "." else rel_dir

                    for d in dirnames:
                        visited += 1
                        if visited > _MAX_SEARCH_SCAN:
                            return matches
                        inner = f"{rel_dir}/{d}" if rel_dir else d
                        full_rel = f"{root_name}/{inner}" if (use_mount_prefix or role != "ADMIN") else inner
                        if q in d.lower() or q in full_rel.lower():
                            matches.append(
                                {
                                    "name": d,
                                    "relative_path": full_rel,
                                    "root": root_name,
                                    "is_dir": True,
                                    "size_bytes": 0,
                                    "modified_at": "",
                                }
                            )
                            if len(matches) >= limit:
                                return matches

                    for fn in filenames:
                        visited += 1
                        if visited > _MAX_SEARCH_SCAN:
                            return matches
                        if fn.lower() in _SKIP_DIR_NAMES:
                            continue
                        fp = Path(dirpath) / fn
                        if fp.is_symlink():
                            continue
                        inner = f"{rel_dir}/{fn}" if rel_dir else fn
                        full_rel = f"{root_name}/{inner}" if (use_mount_prefix or role != "ADMIN") else inner
                        if q in fn.lower() or q in full_rel.lower():
                            try:
                                st = fp.stat()
                                mtime_iso = datetime.fromtimestamp(st.st_mtime, tz=IST).isoformat(timespec="seconds")
                                sz = st.st_size
                            except OSError:
                                mtime_iso = ""
                                sz = 0
                            matches.append(
                                {
                                    "name": fn,
                                    "relative_path": full_rel,
                                    "root": root_name,
                                    "is_dir": False,
                                    "size_bytes": sz,
                                    "modified_at": mtime_iso,
                                }
                            )
                            if len(matches) >= limit:
                                return matches
            return matches

        return await asyncio.to_thread(_scan)

    def _read_pins_raw(self) -> list[dict[str, str]]:
        pins_file = self.config.home_vault_pins_path
        if not pins_file.exists():
            return []
        try:
            raw = json.loads(pins_file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [p for p in raw if isinstance(p, dict) and isinstance(p.get("relative_path"), str)]
        except Exception:
            pass
        return []

    def _write_pins_raw(self, pins: list[dict[str, str]]) -> None:
        pins_file = self.config.home_vault_pins_path
        pins_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = pins_file.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(pins, indent=2), encoding="utf-8")
        os.replace(tmp, pins_file)

    def list_pins(self, role: str) -> list[dict[str, str]]:
        raw = self._read_pins_raw()
        valid: list[dict[str, str]] = []
        for item in raw:
            rel = str(item.get("relative_path") or "").strip()
            if not rel:
                continue
            try:
                target, norm = self.resolve_safe_path(rel, role)
                if target.exists() and target.is_dir():
                    valid.append({"relative_path": norm, "label": str(item.get("label") or Path(norm).name or norm)})
            except Exception:
                continue
        return valid

    def add_pin(self, rel_path: str, role: str = "ADMIN") -> list[dict[str, str]]:
        target, norm = self.resolve_safe_path(rel_path, role)
        if not norm or not target.exists() or not target.is_dir():
            raise ValueError("Only an existing folder can be pinned.")
        pins = self._read_pins_raw()
        if not any(p.get("relative_path") == norm for p in pins):
            pins.append({"relative_path": norm, "label": target.name or norm})
            self._write_pins_raw(pins)
        return self.list_pins(role)

    def remove_pin(self, rel_path: str, role: str = "ADMIN") -> list[dict[str, str]]:
        clean = rel_path.strip().replace("\\", "/").strip("/")
        pins = [p for p in self._read_pins_raw() if p.get("relative_path") != clean]
        self._write_pins_raw(pins)
        return self.list_pins(role)

    def build_explorer_connector_zip(self, host_header: str = "") -> Path:
        connector_dir = self.config.repo_root / "backend" / "scripts" / "explorer_connector"
        allowed_files = (
            "install-homevault-explorer.ps1",
            "uninstall-homevault-explorer.ps1",
            "Install-HomeVault-Explorer.bat",
            "Uninstall-HomeVault-Explorer.bat",
            "setup-host-smb.ps1",
            "homevault.ico",
            "README.txt",
        )
        host_only = host_header.split(":", 1)[0].strip()
        ts_host = host_only if _TS_NET_HOST_RE.match(host_only) else None

        self.config.upload_chunks_path.mkdir(parents=True, exist_ok=True)
        zip_path = self.config.upload_chunks_path / f"connector-{ULID()}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for name in allowed_files:
                fp = connector_dir / name
                if not fp.exists() or not fp.is_file():
                    continue
                if ts_host and name.endswith((".ps1", ".txt")):
                    text = fp.read_text(encoding="utf-8").replace("your-host.ts.net", ts_host)
                    zf.writestr(name, text)
                else:
                    zf.write(fp, arcname=name)
        return zip_path
