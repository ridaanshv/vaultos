from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from ulid import ULID

from core.config import OBSIDIAN_FOLDERS, VaultOSConfig, now_ist_iso, today_ist_str
from core.database import DatabaseManager
from core.hindsight_client import HindsightClient

FORBIDDEN_MEMORY_MODULES: frozenset[str] = frozenset(
    {"deaddrop", "deaddrop_secret", "deaddrop_secrets", "pinghub", "pinghub_otp"}
)

MAX_FRONTMATTER_BYTES = 16384
_SLUG_RE = re.compile(r"[^a-zA-Z0-9]+")


def slugify(text: str) -> str:
    cleaned = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return cleaned[:60] or "note"


def parse_markdown_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    if not raw_text.startswith("---"):
        return {}, raw_text
    parts = raw_text.split("---", 2)
    if len(parts) < 3:
        return {}, raw_text
    if len(parts[1].encode("utf-8")) > MAX_FRONTMATTER_BYTES:
        return {}, parts[2].lstrip("\r\n")
    try:
        meta = yaml.safe_load(parts[1]) or {}
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    return meta, parts[2].lstrip("\r\n")


def render_markdown_frontmatter(frontmatter: dict[str, Any], body: str) -> str:
    yaml_block = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{yaml_block}\n---\n\n{body.strip()}\n"


class MemoryRouter:
    """MEM-CORE 3-Tier Memory Router (SQLite FTS5 + Obsidian Vault + Hindsight)."""

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        hindsight: HindsightClient,
    ) -> None:
        self.config = config
        self.db = db
        self.hindsight = hindsight

    def _assert_not_secret_module(self, source_module: str) -> None:
        normalized = source_module.strip().lower()
        if normalized in FORBIDDEN_MEMORY_MODULES or "deaddrop" in normalized or "pinghub" in normalized:
            raise PermissionError(
                "Cryptographic isolation violation: Dead-Drop secrets and PingHub OTPs are strictly forbidden from Obsidian and Hindsight."
            )

    def _validate_folder(self, folder: str) -> str:
        if folder not in OBSIDIAN_FOLDERS:
            raise ValueError(
                f"Invalid Obsidian folder '{folder}'. Allowed folders: {', '.join(OBSIDIAN_FOLDERS)}"
            )
        return folder

    def _has_symlink_component(self, target: Path, vault_root: Path) -> bool:
        current = target
        while True:
            if current.is_symlink():
                return True
            if current == vault_root or current.parent == current:
                break
            current = current.parent
        return False

    def _is_safe_vault_file(self, path: Path, vault_root: Path) -> bool:
        try:
            if self._has_symlink_component(path, vault_root):
                return False
            resolved = path.resolve()
            return resolved.is_relative_to(vault_root) and resolved.is_file()
        except Exception:
            return False

    def _resolve_safe_note_path(self, relative_path: str) -> Path:
        vault_root = self.config.obsidian_vault_path.resolve()
        unres = self.config.obsidian_vault_path / relative_path
        if self._has_symlink_component(unres, self.config.obsidian_vault_path):
            raise PermissionError("Symlink traversal inside ObsidianVault is forbidden.")
        candidate = unres.resolve()
        if not candidate.is_relative_to(vault_root):
            raise PermissionError("Path traversal outside ObsidianVault is forbidden.")
        return candidate

    async def write_obsidian_note(
        self,
        folder: str,
        title: str,
        body: str,
        source_module: str,
        tailscale_device: str,
        tags: list[str] | None = None,
        extra_frontmatter: dict[str, Any] | None = None,
        retain_in_hindsight: bool = True,
        filename_override: str | None = None,
    ) -> dict[str, Any]:
        self._assert_not_secret_module(source_module)
        safe_folder = self._validate_folder(folder)

        note_id = f"vlt_{ULID()}"
        created_at = now_ist_iso()
        tag_list = tags or [f"vaultos/{safe_folder.lower()}"]

        frontmatter: dict[str, Any] = {
            "id": note_id,
            "title": title.strip(),
            "source_module": source_module,
            "created_at": created_at,
            "tailscale_device": tailscale_device,
            "tags": tag_list,
            "hindsight_synced": False,
        }
        if extra_frontmatter:
            frontmatter.update(extra_frontmatter)

        if filename_override:
            filename = filename_override if filename_override.endswith(".md") else f"{filename_override}.md"
        else:
            date_prefix = today_ist_str()
            filename = f"{date_prefix}-{slugify(title)}-{note_id[-6:].lower()}.md"

        rel_path = f"{safe_folder}/{filename}"
        full_path = self._resolve_safe_note_path(rel_path)
        full_path.parent.mkdir(parents=True, exist_ok=True)

        full_body = body.strip() if body.strip().startswith("# ") else f"# {title.strip()}\n\n{body.strip()}"

        hindsight_result: dict[str, Any] = {"synced": False, "queued": False}
        if retain_in_hindsight:
            hindsight_result = await self.hindsight.retain_memory(
                content=f"{title.strip()}\n\n{body.strip()}",
                metadata={
                    "id": note_id,
                    "title": title.strip(),
                    "relative_path": rel_path,
                    "source_module": source_module,
                    "tailscale_device": tailscale_device,
                    "tags": tag_list,
                    "created_at": created_at,
                },
            )
            frontmatter["hindsight_synced"] = bool(hindsight_result.get("synced"))

        rendered = render_markdown_frontmatter(frontmatter, full_body)
        full_path.write_text(rendered, encoding="utf-8")

        await self.db.upsert_fts(
            item_id=rel_path,
            source_module="obsidian_note",
            title=title.strip(),
            body_text=body.strip(),
            tags=" ".join(str(t) for t in tag_list),
            created_at=created_at,
        )

        return {
            "id": note_id,
            "relative_path": rel_path,
            "folder": safe_folder,
            "title": title.strip(),
            "source_module": source_module,
            "created_at": created_at,
            "tailscale_device": tailscale_device,
            "tags": tag_list,
            "hindsight_synced": frontmatter["hindsight_synced"],
            "hindsight_queued": bool(hindsight_result.get("queued")),
            "size_bytes": full_path.stat().st_size,
        }

    async def append_daily_digest(
        self,
        heading: str,
        line: str,
        source_module: str,
        tailscale_device: str,
        retain_in_hindsight: bool = False,
    ) -> dict[str, Any]:
        self._assert_not_secret_module(source_module)
        day_str = today_ist_str()
        rel_path = f"00_Daily/{day_str}.md"
        full_path = self._resolve_safe_note_path(rel_path)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = now_ist_iso()

        if not full_path.exists():
            return await self.write_obsidian_note(
                folder="00_Daily",
                title=f"Daily System Digest ({day_str})",
                body=f"## {heading}\n\n- `{stamp}` [{source_module}] {line}",
                source_module=source_module,
                tailscale_device=tailscale_device,
                tags=["vaultos/daily", f"source/{source_module}"],
                retain_in_hindsight=retain_in_hindsight,
                filename_override=f"{day_str}.md",
            )

        existing = full_path.read_text(encoding="utf-8")
        meta, body = parse_markdown_frontmatter(existing)
        entry = f"- `{stamp}` [{source_module}] {line}"
        section_marker = f"## {heading}"
        if section_marker in body:
            updated_body = body.rstrip() + f"\n{entry}"
        else:
            updated_body = body.rstrip() + f"\n\n{section_marker}\n\n{entry}"

        if not meta:
            meta = {
                "id": f"vlt_{ULID()}",
                "title": f"Daily System Digest ({day_str})",
                "source_module": source_module,
                "created_at": stamp,
                "tailscale_device": tailscale_device,
                "tags": ["vaultos/daily"],
                "hindsight_synced": False,
            }

        if retain_in_hindsight:
            res = await self.hindsight.retain_memory(
                content=f"Daily Digest {day_str} - {heading}: {line}",
                metadata={"relative_path": rel_path, "source_module": source_module, "timestamp": stamp},
            )
            meta["hindsight_synced"] = bool(res.get("synced"))

        full_path.write_text(render_markdown_frontmatter(meta, updated_body), encoding="utf-8")
        tags = meta.get("tags") or ["vaultos/daily"]
        await self.db.upsert_fts(
            item_id=rel_path,
            source_module="obsidian_note",
            title=str(meta.get("title") or f"Daily System Digest ({day_str})"),
            body_text=updated_body,
            tags=" ".join(str(t) for t in tags),
            created_at=str(meta.get("created_at") or stamp),
        )
        return {
            "relative_path": rel_path,
            "folder": "00_Daily",
            "title": str(meta.get("title") or f"Daily System Digest ({day_str})"),
            "updated_at": stamp,
        }

    def list_recent_notes(self, folder: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        vault_root = self.config.obsidian_vault_path.resolve()
        if not vault_root.exists():
            return []

        if folder and folder != "ALL":
            safe_folder = self._validate_folder(folder)
            search_root = self.config.obsidian_vault_path / safe_folder
            raw_files = list(search_root.rglob("*.md")) if search_root.exists() else []
        else:
            raw_files = list(self.config.obsidian_vault_path.rglob("*.md"))

        md_files = [p for p in raw_files if self._is_safe_vault_file(p, vault_root)]
        md_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)

        items: list[dict[str, Any]] = []
        for path in md_files[:limit]:
            resolved_path = path.resolve()
            rel = resolved_path.relative_to(vault_root).as_posix()
            top_folder = rel.split("/", 1)[0] if "/" in rel else "root"
            raw = resolved_path.read_text(encoding="utf-8", errors="replace")
            meta, body = parse_markdown_frontmatter(raw)
            stat = resolved_path.stat()
            preview = " ".join(
                line.strip() for line in body.splitlines() if line.strip() and not line.startswith("#")
            )[:180]
            items.append(
                {
                    "id": str(meta.get("id") or rel),
                    "relative_path": rel,
                    "folder": top_folder,
                    "title": str(meta.get("title") or resolved_path.stem),
                    "source_module": str(meta.get("source_module") or "obsidian_vault"),
                    "created_at": str(meta.get("created_at") or ""),
                    "tailscale_device": str(meta.get("tailscale_device") or ""),
                    "tags": meta.get("tags") if isinstance(meta.get("tags"), list) else [],
                    "hindsight_synced": bool(meta.get("hindsight_synced", False)),
                    "size_bytes": stat.st_size,
                    "preview": preview,
                }
            )
        return items

    def read_note(self, relative_path: str) -> dict[str, Any]:
        full_path = self._resolve_safe_note_path(relative_path)
        if not full_path.exists() or not full_path.is_file():
            raise FileNotFoundError(f"Note not found: {relative_path}")
        raw = full_path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_markdown_frontmatter(raw)
        rel = full_path.relative_to(self.config.obsidian_vault_path.resolve()).as_posix()
        return {
            "relative_path": rel,
            "folder": rel.split("/", 1)[0] if "/" in rel else "root",
            "frontmatter": meta,
            "title": str(meta.get("title") or full_path.stem),
            "body": body,
            "size_bytes": full_path.stat().st_size,
        }

    async def reindex_obsidian_vault(self) -> dict[str, Any]:
        vault_root = self.config.obsidian_vault_path.resolve()
        if not vault_root.exists():
            return {"indexed": 0}

        indexed = 0
        for path in self.config.obsidian_vault_path.rglob("*.md"):
            if not self._is_safe_vault_file(path, vault_root):
                continue
            resolved_path = path.resolve()
            rel = resolved_path.relative_to(vault_root).as_posix()
            raw = resolved_path.read_text(encoding="utf-8", errors="replace")
            meta, body = parse_markdown_frontmatter(raw)
            title = str(meta.get("title") or resolved_path.stem)
            tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
            created_at = str(meta.get("created_at") or now_ist_iso())
            await self.db.upsert_fts(
                item_id=rel,
                source_module="obsidian_note",
                title=title,
                body_text=body,
                tags=" ".join(str(t) for t in tags),
                created_at=created_at,
            )
            indexed += 1
        return {"indexed": indexed}
