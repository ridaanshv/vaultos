from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Any

from core.config import VaultOSConfig, now_ist_iso
from core.event_bus import EventBus, SystemEvent
from core.memory_router import MemoryRouter
from modules.deaddrop.service import DeadDropService

_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MAX_CONTEXT_FILE_BYTES = 512 * 1024  # 512 KB
_MAX_TOTAL_SYNC_BYTES = 4 * 1024 * 1024  # 4 MB


def _sanitize_repo_name(raw: str) -> str:
    clean = raw.strip()
    if clean.endswith(".git"):
        clean = clean[:-4]
    if not _SLUG_RE.match(clean) or clean in {".", ".."}:
        raise ValueError("Repository name must match ^[A-Za-z0-9._-]{1,64}$.")
    return clean


def _sanitize_project_scope(raw: str) -> str:
    clean = raw.strip()
    if not _SLUG_RE.match(clean) or clean in {".", ".."}:
        raise ValueError("Project scope must match ^[A-Za-z0-9._-]{1,64}$.")
    return clean


class DevBridgeService:
    """MOD-09: Bare Git mirror relay, Antigravity context sync, and Dead-Drop .env binding."""

    def __init__(
        self,
        config: VaultOSConfig,
        memory_router: MemoryRouter,
        event_bus: EventBus,
        deaddrop: DeadDropService,
    ) -> None:
        self.config = config
        self.memory_router = memory_router
        self.event_bus = event_bus
        self.deaddrop = deaddrop

    async def init_bare_repo(self, repo_name: str, created_by: str = "vaultos-server") -> dict[str, Any]:
        slug = _sanitize_repo_name(repo_name)
        repos_root = self.config.devbridge_repos_path
        repos_root.mkdir(parents=True, exist_ok=True)
        repo_dir = (repos_root / f"{slug}.git").resolve()
        if not repo_dir.is_relative_to(repos_root.resolve()):
            raise PermissionError("Invalid repository path.")

        already_exists = (repo_dir / "HEAD").exists()
        if not already_exists:
            repo_dir.mkdir(parents=True, exist_ok=True)
            proc = await asyncio.create_subprocess_exec(
                "git", "init", "--bare", str(repo_dir),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode != 0:
                raise RuntimeError(f"git init --bare failed: {stderr.decode('utf-8', errors='replace').strip()}")

            await self.event_bus.emit(
                SystemEvent(
                    source_module="devbridge",
                    event_type="BARE_REPO_CREATED",
                    severity="INFO",
                    payload={
                        "repo_name": slug,
                        "created_by": created_by,
                        "message": f"Initialized DevBridge bare Git mirror '{slug}.git'.",
                    },
                )
            )

        return {
            "repo_name": slug,
            "path": str(repo_dir),
            "already_existed": already_exists,
            "remote_add_cmd": f'git remote add vaultos "{repo_dir}"',
        }

    async def _inspect_repo_refs(self, repo_dir: Path) -> list[dict[str, str]]:
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                "--git-dir",
                str(repo_dir),
                "for-each-ref",
                "--sort=-committerdate",
                "--format=%(refname:short)|%(objectname:short)|%(committerdate:iso-strict)|%(authorname)",
                "refs/heads",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
            if proc.returncode != 0 or not stdout:
                return []
            refs: list[dict[str, str]] = []
            for line in stdout.decode("utf-8", errors="replace").splitlines():
                parts = line.split("|", 3)
                if len(parts) == 4:
                    refs.append(
                        {
                            "branch": parts[0],
                            "commit": parts[1],
                            "date": parts[2],
                            "author": parts[3],
                        }
                    )
            return refs[:10]
        except Exception:
            return []

    async def list_workspaces(self) -> dict[str, Any]:
        repos_root = self.config.devbridge_repos_path
        ctx_root = self.config.devbridge_antigravity_path
        secret_counts = await self.deaddrop.count_by_scope()

        repos: list[dict[str, Any]] = []
        if repos_root.exists():
            for d in sorted(repos_root.iterdir(), key=lambda p: p.name.lower()):
                if d.is_dir() and not d.is_symlink() and d.name.endswith(".git"):
                    slug = d.name[:-4]
                    refs = await self._inspect_repo_refs(d)
                    repos.append(
                        {
                            "repo_name": slug,
                            "path": str(d),
                            "remote_add_cmd": f'git remote add vaultos "{d}"',
                            "branches": refs,
                            "bound_secret_count": secret_counts.get(slug, 0),
                        }
                    )

        def _scan_context_scopes_sync() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            if ctx_root.exists():
                for d in sorted(ctx_root.iterdir(), key=lambda p: p.name.lower()):
                    if d.is_dir() and not d.is_symlink():
                        files = [p for p in d.rglob("*") if p.is_file() and not p.is_symlink()]
                        found.append(
                            {
                                "project_scope": d.name,
                                "file_count": len(files),
                                "bound_secret_count": secret_counts.get(d.name, 0),
                            }
                        )
            return found

        context_scopes = await asyncio.to_thread(_scan_context_scopes_sync)

        return {
            "repos": repos,
            "context_scopes": context_scopes,
            "deaddrop_unlocked": self.deaddrop.is_unlocked(),
        }

    async def sync_context(
        self,
        project_scope: str,
        files: list[dict[str, str]],
        source_host: str,
    ) -> dict[str, Any]:
        scope = _sanitize_project_scope(project_scope)
        root_res = self.config.devbridge_antigravity_path.resolve()
        scope_dir = (root_res / scope).resolve()
        if not scope_dir.is_relative_to(root_res):
            raise PermissionError("Invalid project_scope path.")
        if scope_dir.exists() and scope_dir.is_symlink():
            raise PermissionError("Symlink project_scope directory blocked.")

        # Phase 1: Validate the entire batch before mutating any file on disk
        prepared: list[tuple[Path, str, bytes, str]] = []
        total_bytes = 0
        for entry in files:
            rel_raw = str(entry.get("relative_path") or "").strip().replace("\\", "/").lstrip("/")
            content = str(entry.get("content") or "")
            if not rel_raw or ".." in Path(rel_raw).parts:
                raise ValueError(f"Unsafe relative_path: {rel_raw}")
            encoded = content.encode("utf-8")
            if len(encoded) > _MAX_CONTEXT_FILE_BYTES:
                raise ValueError(f"Context file '{rel_raw}' exceeds 512 KB limit.")
            total_bytes += len(encoded)
            if total_bytes > _MAX_TOTAL_SYNC_BYTES:
                raise ValueError("Total context sync payload exceeds 4 MB limit.")
            cur_p = scope_dir
            for part in Path(rel_raw).parts:
                cur_p = cur_p / part
                if cur_p.exists() and cur_p.is_symlink():
                    raise PermissionError(f"Symlink target blocked for '{rel_raw}'.")
            dest = (scope_dir / rel_raw).resolve()
            if not dest.is_relative_to(scope_dir):
                raise PermissionError(f"Path traversal blocked for '{rel_raw}'.")
            prepared.append(
                (
                    dest,
                    dest.relative_to(scope_dir).as_posix(),
                    encoded,
                    hashlib.sha256(encoded).hexdigest(),
                )
            )

        # Phase 2: Write validated batch off the event loop
        def _write_batch_sync() -> list[dict[str, Any]]:
            scope_dir.mkdir(parents=True, exist_ok=True)
            written: list[dict[str, Any]] = []
            for dest, rel_posix, encoded, digest in prepared:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(encoded)
                written.append(
                    {
                        "relative_path": rel_posix,
                        "size_bytes": len(encoded),
                        "sha256": digest,
                    }
                )
            return written

        written_files = await asyncio.to_thread(_write_batch_sync)

        file_list_md = "\n".join(f"- `{f['relative_path']}` ({f['size_bytes']} B)" for f in written_files)
        note = await self.memory_router.write_obsidian_note(
            folder="06_Projects_DevBridge",
            title=f"DevBridge Context Sync: {scope}",
            body=f"Synced {len(written_files)} Antigravity context file(s) from `{source_host}`.\n\n{file_list_md}",
            source_module="devbridge",
            tailscale_device=source_host,
            tags=["vaultos/devbridge", f"project/{scope.lower()}"],
        )

        return {
            "project_scope": scope,
            "synced_count": len(written_files),
            "files": written_files,
            "obsidian_note_path": note["relative_path"],
            "synced_at": now_ist_iso(),
        }

    def _read_context_sync(
        self,
        scope: str,
        offset: int,
        limit: int,
        relative_path: str | None,
        max_bytes: int,
    ) -> dict[str, Any]:
        root_res = self.config.devbridge_antigravity_path.resolve()
        scope_dir = (root_res / scope).resolve()
        if not scope_dir.is_relative_to(root_res):
            raise PermissionError("Invalid project_scope path.")
        if not scope_dir.exists() or not scope_dir.is_dir() or scope_dir.is_symlink():
            return {
                "project_scope": scope,
                "files": [],
                "count": 0,
                "total_files": 0,
                "offset": offset,
                "next_offset": None,
                "has_more": False,
            }

        if relative_path is not None:
            rel_clean = relative_path.strip().replace("\\", "/").lstrip("/")
            if not rel_clean or ".." in Path(rel_clean).parts:
                raise ValueError(f"Unsafe relative_path: {relative_path}")
            cur_p = scope_dir
            for part in Path(rel_clean).parts:
                cur_p = cur_p / part
                if cur_p.exists() and cur_p.is_symlink():
                    raise PermissionError(f"Symlink target blocked for '{rel_clean}'.")
            target = (scope_dir / rel_clean).resolve()
            if not target.is_relative_to(scope_dir):
                raise PermissionError(f"Path traversal blocked for '{rel_clean}'.")
            if not target.exists() or not target.is_file() or target.is_symlink():
                raise FileNotFoundError(f"Context file not found: {rel_clean}")
            st_size = target.stat().st_size
            if st_size > max_bytes:
                raise ValueError(f"Context file '{rel_clean}' exceeds {max_bytes} byte response limit.")
            raw = target.read_bytes()
            item = {
                "relative_path": target.relative_to(scope_dir).as_posix(),
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "content": raw.decode("utf-8", errors="replace"),
            }
            return {
                "project_scope": scope,
                "files": [item],
                "count": 1,
                "total_files": 1,
                "offset": 0,
                "next_offset": None,
                "has_more": False,
            }

        all_files = [p for p in sorted(scope_dir.rglob("*")) if p.is_file() and not p.is_symlink()]
        total_files = len(all_files)
        items: list[dict[str, Any]] = []
        bytes_read = 0
        for p in all_files[offset:]:
            if len(items) >= limit:
                break
            st_size = p.stat().st_size
            if st_size > max_bytes:
                raise ValueError(f"Context file '{p.relative_to(scope_dir).as_posix()}' exceeds {max_bytes} byte response limit.")
            if items and bytes_read + st_size > max_bytes:
                break
            raw = p.read_bytes()
            bytes_read += len(raw)
            items.append(
                {
                    "relative_path": p.relative_to(scope_dir).as_posix(),
                    "size_bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "content": raw.decode("utf-8", errors="replace"),
                }
            )

        consumed = len(items)
        has_more = (offset + consumed) < total_files
        return {
            "project_scope": scope,
            "files": items,
            "count": consumed,
            "total_files": total_files,
            "offset": offset,
            "next_offset": (offset + consumed) if has_more else None,
            "has_more": has_more,
        }

    async def get_context(
        self,
        project_scope: str,
        offset: int = 0,
        limit: int = 50,
        relative_path: str | None = None,
        max_bytes: int = _MAX_TOTAL_SYNC_BYTES,
    ) -> dict[str, Any]:
        scope = _sanitize_project_scope(project_scope)
        return await asyncio.to_thread(
            self._read_context_sync,
            scope,
            max(0, offset),
            max(1, min(limit, 200)),
            relative_path,
            max_bytes,
        )
