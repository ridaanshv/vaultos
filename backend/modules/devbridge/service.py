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


def _sanitize_slug(raw: str) -> str:
    clean = raw.strip()
    if clean.endswith(".git"):
        clean = clean[:-4]
    if not _SLUG_RE.match(clean) or clean in {".", ".."}:
        raise ValueError("Repository or project scope must match ^[A-Za-z0-9._-]{1,64}$.")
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
        slug = _sanitize_slug(repo_name)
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

        context_scopes: list[dict[str, Any]] = []
        if ctx_root.exists():
            for d in sorted(ctx_root.iterdir(), key=lambda p: p.name.lower()):
                if d.is_dir() and not d.is_symlink():
                    files = [p for p in d.rglob("*") if p.is_file() and not p.is_symlink()]
                    context_scopes.append(
                        {
                            "project_scope": d.name,
                            "file_count": len(files),
                            "bound_secret_count": secret_counts.get(d.name, 0),
                        }
                    )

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
        scope = _sanitize_slug(project_scope)
        scope_dir = (self.config.devbridge_antigravity_path / scope).resolve()
        root_res = self.config.devbridge_antigravity_path.resolve()
        if not scope_dir.is_relative_to(root_res):
            raise PermissionError("Invalid project_scope path.")
        scope_dir.mkdir(parents=True, exist_ok=True)

        written_files: list[dict[str, Any]] = []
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
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(encoded)
            written_files.append(
                {
                    "relative_path": dest.relative_to(scope_dir).as_posix(),
                    "size_bytes": len(encoded),
                    "sha256": hashlib.sha256(encoded).hexdigest(),
                }
            )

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

    def get_context(self, project_scope: str) -> dict[str, Any]:
        scope = _sanitize_slug(project_scope)
        scope_dir = (self.config.devbridge_antigravity_path / scope).resolve()
        if not scope_dir.exists() or not scope_dir.is_dir():
            return {"project_scope": scope, "files": [], "count": 0}
        items: list[dict[str, Any]] = []
        for p in sorted(scope_dir.rglob("*")):
            if p.is_file() and not p.is_symlink():
                raw = p.read_bytes()
                items.append(
                    {
                        "relative_path": p.relative_to(scope_dir).as_posix(),
                        "size_bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "content": raw.decode("utf-8", errors="replace"),
                    }
                )
        return {"project_scope": scope, "files": items, "count": len(items)}
