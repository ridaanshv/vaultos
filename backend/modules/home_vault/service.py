from __future__ import annotations

import hashlib
import mimetypes
import re
import shutil
from pathlib import Path
from typing import Any

from ulid import ULID

from core.config import VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent

_SAFE_UPLOAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str) -> str:
    base = Path(name).name.strip()
    cleaned = _UNSAFE_FILENAME_RE.sub("_", base).strip(". ")
    if not cleaned:
        raise ValueError("Invalid filename.")
    return cleaned[:180]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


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

    def resolve_safe_path(self, rel_path: str, role: str) -> tuple[Path, str]:
        root = self.config.home_vault_path.resolve()
        clean_rel = rel_path.strip().replace("\\", "/").lstrip("/")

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

    async def list_directory(self, rel_path: str, role: str) -> dict[str, Any]:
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

        folders: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        root = self.config.home_vault_path.resolve()

        for entry in sorted(target_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if entry.is_symlink():
                continue
            res = entry.resolve()
            if not res.is_relative_to(root):
                continue
            entry_rel = res.relative_to(root).as_posix()
            if entry.is_dir():
                folders.append({"name": entry.name, "relative_path": entry_rel})
            elif entry.is_file():
                stat = entry.stat()
                meta = by_path.get(entry_rel)
                sha = meta["sha256_hash"] if meta else None
                dups = [p for p in hash_paths.get(sha, []) if p != entry_rel] if sha else []
                mime, _ = mimetypes.guess_type(entry.name)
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
                    }
                )

        breadcrumbs: list[dict[str, str]] = (
            [{"label": "HomeVault", "path": ""}] if role == "ADMIN" else [{"label": "Shared", "path": "Shared"}]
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

        entries: list[dict[str, Any]] = []
        for f in folders:
            entries.append(
                {
                    "name": f["name"],
                    "relative_path": f["relative_path"],
                    "is_dir": True,
                    "size_bytes": 0,
                    "mime_type": None,
                    "sha256_hash": None,
                    "modified_at": "",
                    "file_id": None,
                    "is_duplicate": False,
                }
            )
        for fi in files:
            entries.append(
                {
                    **fi,
                    "is_dir": False,
                    "modified_at": fi.get("created_at") or "",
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

    async def index_existing_file(
        self,
        full_path: Path,
        uploaded_by_node: str | None = None,
        is_magic_output: bool = False,
    ) -> dict[str, Any]:
        root = self.config.home_vault_path.resolve()
        resolved = full_path.resolve()
        if not resolved.is_relative_to(root):
            raise PermissionError("File outside HomeVault cannot be indexed.")
        rel_path = resolved.relative_to(root).as_posix()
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

    async def delete_file(self, rel_path: str) -> dict[str, Any]:
        target, norm_rel = self.resolve_safe_path(rel_path, role="ADMIN")
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {norm_rel}")
        target.unlink()
        async with self.db.connect() as conn:
            await conn.execute("DELETE FROM vault_files WHERE relative_path = ?", (norm_rel,))
            await conn.commit()
        await self.db.delete_fts(f"vault:{norm_rel}")
        return {"deleted": True, "relative_path": norm_rel}
