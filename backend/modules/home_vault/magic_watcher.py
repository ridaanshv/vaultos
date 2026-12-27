from __future__ import annotations

import asyncio
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from core.config import VaultOSConfig, now_ist_iso
from core.event_bus import EventBus, SystemEvent
from core.memory_router import MemoryRouter
from modules.docforge import engine


class MagicFolderWatcher:
    """Async polling watcher for Home Vault Virtual Magic Folders (SMB and NTFS safe)."""

    def __init__(
        self,
        config: VaultOSConfig,
        memory_router: MemoryRouter,
        event_bus: EventBus,
        poll_interval: float = 3.0,
    ) -> None:
        self.config = config
        self.memory_router = memory_router
        self.event_bus = event_bus
        self.poll_interval = poll_interval
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._scan_lock = threading.Lock()
        self.last_scan_at: str | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="magic-folder-watcher")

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
                await self.scan_once()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(self.poll_interval)

    def _archive_source(self, src: Path) -> Path | None:
        if not src.exists():
            return None
        processed_dir = self.config.magic_root_path / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)
        dest = processed_dir / src.name
        if dest.exists():
            dest = processed_dir / f"{src.stem}-{int(time.time())}-{uuid.uuid4().hex[:6]}{src.suffix}"
        try:
            shutil.move(str(src), str(dest))
        except FileNotFoundError:
            return None
        return dest

    async def scan_once(self) -> list[dict[str, Any]]:
        await asyncio.to_thread(self._scan_lock.acquire)
        try:
            magic = self.config.magic_root_path
            ready_dir = magic / "ready"
            ready_dir.mkdir(parents=True, exist_ok=True)
            results: list[dict[str, Any]] = []

            # 1. Magic/to-pdf/
            to_pdf_dir = magic / "to-pdf"
            if to_pdf_dir.exists():
                for item in sorted(to_pdf_dir.iterdir()):
                    if not item.exists():
                        continue
                    if not item.is_file() or item.is_symlink() or item.name.startswith("."):
                        continue
                    if item.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".txt", ".md"}:
                        out_pdf = ready_dir / f"{item.stem}.pdf"
                        try:
                            await asyncio.to_thread(engine.images_or_text_to_pdf, [item], out_pdf)
                            self._archive_source(item)
                            results.append({"folder": "to-pdf", "input": item.name, "output": out_pdf.name})
                        except FileNotFoundError:
                            continue

            # 2. Magic/ocr-notes/
            ocr_dir = magic / "ocr-notes"
            if ocr_dir.exists():
                for item in sorted(ocr_dir.iterdir()):
                    if not item.exists():
                        continue
                    if not item.is_file() or item.is_symlink() or item.name.startswith("."):
                        continue
                    if item.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".pdf"}:
                        try:
                            ocr = await engine.extract_ocr_text(item)
                            note = await self.memory_router.write_obsidian_note(
                                folder="02_DocForge_OCR",
                                title=f"Magic OCR: {item.name}",
                                body=f"Magic Folder Source: `{item.name}`\nEngine: `{ocr['engine']}`\n\n{ocr['text'] or '(No text detected)'}",
                                source_module="magic_ocr_notes",
                                tailscale_device="vaultos-server",
                                tags=["vaultos/magic", "vaultos/ocr"],
                            )
                            self._archive_source(item)
                            results.append({"folder": "ocr-notes", "input": item.name, "output": note["relative_path"]})
                        except FileNotFoundError:
                            continue

            # 3. Magic/compress-media/
            comp_dir = magic / "compress-media"
            if comp_dir.exists():
                for item in sorted(comp_dir.iterdir()):
                    if not item.exists():
                        continue
                    if not item.is_file() or item.is_symlink() or item.name.startswith("."):
                        continue
                    if item.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp"}:
                        out_webp = ready_dir / f"{item.stem}-compressed.webp"
                        try:
                            await asyncio.to_thread(engine.convert_image, item, out_webp, "WEBP", 80)
                            self._archive_source(item)
                            results.append({"folder": "compress-media", "input": item.name, "output": out_webp.name})
                        except FileNotFoundError:
                            continue

            # 4. Magic/bg-remove/
            bg_dir = magic / "bg-remove"
            if bg_dir.exists():
                for item in sorted(bg_dir.iterdir()):
                    if not item.exists():
                        continue
                    if not item.is_file() or item.is_symlink() or item.name.startswith("."):
                        continue
                    if item.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
                        out_png = ready_dir / f"{item.stem}-nobg.png"
                        try:
                            await asyncio.to_thread(engine.remove_background, item, out_png)
                            self._archive_source(item)
                            results.append({"folder": "bg-remove", "input": item.name, "output": out_png.name})
                        except FileNotFoundError:
                            continue

            self.last_scan_at = now_ist_iso()
            if results:
                await self.event_bus.emit(
                    SystemEvent(
                        source_module="home_vault_magic",
                        event_type="MAGIC_FOLDERS_PROCESSED",
                        severity="INFO",
                        payload={"count": len(results), "items": results, "message": f"Processed {len(results)} Magic Folder file(s)."},
                    )
                )
            return results
        finally:
            self._scan_lock.release()

    def get_status(self) -> dict[str, Any]:
        magic = self.config.magic_root_path
        ready_dir = magic / "ready"
        ready_files = []
        if ready_dir.exists():
            for p in sorted(ready_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                if p.is_file() and not p.is_symlink():
                    ready_files.append(
                        {"name": p.name, "size_bytes": p.stat().st_size, "updated_at": now_ist_iso()}
                    )
        counts: dict[str, int] = {}
        folders_detail: dict[str, dict[str, Any]] = {}
        for sub in ("to-pdf", "ocr-notes", "compress-media", "bg-remove", "ready", "processed"):
            d = magic / sub
            cnt = sum(1 for p in d.iterdir() if p.is_file()) if d.exists() else 0
            counts[sub] = cnt
            if sub != "processed":
                folders_detail[sub] = {"path": str(d), "file_count": cnt}
        return {
            "magic_root": str(magic),
            "running": bool(self._task is not None and not self._task.done()),
            "folders": folders_detail,
            "processed_count": counts.get("processed", 0),
            "last_scan_at": self.last_scan_at,
            "counts": counts,
            "ready_files": ready_files[:30],
        }
