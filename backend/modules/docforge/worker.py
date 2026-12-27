from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from ulid import ULID

from core.config import VaultOSConfig, now_ist_iso, today_ist_str
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from core.memory_router import MemoryRouter
from modules.docforge import engine


class DocForgeWorker:
    """Asynchronous SQLite-backed worker queue for MOD-03 DocForge."""

    def __init__(
        self,
        config: VaultOSConfig,
        db: DatabaseManager,
        memory_router: MemoryRouter,
        event_bus: EventBus,
    ) -> None:
        self.config = config
        self.db = db
        self.memory_router = memory_router
        self.event_bus = event_bus
        self.power_on_battery: bool = False
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="docforge-worker")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def enqueue_job(
        self,
        job_type: str,
        input_payload: dict[str, Any],
        priority: str = "INTERACTIVE",
    ) -> dict[str, Any]:
        job_id = f"dfj_{ULID()}"
        created_at = now_ist_iso()
        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO docforge_jobs (job_id, job_type, priority, status, input_payload_json, created_at)
                VALUES (?, ?, ?, 'QUEUED', ?, ?)
                """,
                (job_id, job_type, priority, json.dumps(input_payload), created_at),
            )
            await conn.commit()
        return {
            "job_id": job_id,
            "job_type": job_type,
            "priority": priority,
            "status": "QUEUED",
            "created_at": created_at,
        }

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM docforge_jobs WHERE job_id = ?", (job_id,))
            ).fetchone()
            if not row:
                return None
            return self._decode_job(dict(row))

    async def list_jobs(self, limit: int = 40) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM docforge_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
            return [self._decode_job(dict(r)) for r in await cur.fetchall()]

    @staticmethod
    def _decode_job(item: dict[str, Any]) -> dict[str, Any]:
        try:
            item["input_payload"] = json.loads(item.pop("input_payload_json"))
        except Exception:
            item["input_payload"] = {}
        raw_out = item.pop("output_result_json", None)
        try:
            parsed_out = json.loads(raw_out) if raw_out else None
        except Exception:
            parsed_out = None
        item["output_result"] = parsed_out
        item["output_payload"] = parsed_out
        return item

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                processed = await self.process_next_queued()
                if not processed:
                    await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(1.0)

    async def process_next_queued(self) -> bool:
        async with self.db.connect() as conn:
            if self.power_on_battery:
                await conn.execute(
                    "UPDATE docforge_jobs SET status = 'PAUSED_POWER' WHERE status = 'QUEUED' AND priority = 'BATCH_HEAVY'"
                )
                await conn.commit()
            cur = await conn.execute(
                """
                SELECT * FROM docforge_jobs
                WHERE status = 'QUEUED'
                ORDER BY
                    CASE priority WHEN 'CRITICAL' THEN 1 WHEN 'INTERACTIVE' THEN 2 ELSE 3 END,
                    created_at ASC
                LIMIT 1
                """
            )
            row = await cur.fetchone()
        if not row:
            return False
        await self.execute_job_id(str(row["job_id"]))
        return True

    def _safe_input_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = self.config.resolve_vault_source(raw_path)
        for root in self.config.allowed_media_roots:
            try:
                return engine.assert_path_within_root(candidate, root)
            except PermissionError:
                continue
        raise PermissionError("Input file path is outside allowed VaultOS storage roots.")

    async def execute_job_id(self, job_id: str) -> dict[str, Any]:
        job = await self.get_job(job_id)
        if not job:
            raise FileNotFoundError(f"DocForge job not found: {job_id}")

        async with self.db.connect() as conn:
            await conn.execute(
                "UPDATE docforge_jobs SET status = 'RUNNING', started_at = ? WHERE job_id = ?",
                (now_ist_iso(), job_id),
            )
            await conn.commit()

        try:
            result = await self._run_handler(job["job_type"], job["input_payload"], job_id)
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    UPDATE docforge_jobs
                    SET status = 'COMPLETED', output_result_json = ?, error_message = NULL, completed_at = ?
                    WHERE job_id = ?
                    """,
                    (json.dumps(result), now_ist_iso(), job_id),
                )
                await conn.commit()
            await self.event_bus.emit(
                SystemEvent(
                    source_module="docforge",
                    event_type=f"JOB_COMPLETED_{job['job_type']}",
                    severity="INFO",
                    payload={"job_id": job_id, "message": f"DocForge {job['job_type']} completed."},
                )
            )
            return result
        except Exception as exc:
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    UPDATE docforge_jobs
                    SET status = 'FAILED', error_message = ?, completed_at = ?
                    WHERE job_id = ?
                    """,
                    (str(exc), now_ist_iso(), job_id),
                )
                await conn.commit()
            raise

    def _resolve_vault_rel(self, raw_rel: str, role: str) -> Path:
        rel = str(raw_rel).strip().replace("\\", "/").lstrip("/")
        if not rel or ".." in Path(rel).parts:
            raise PermissionError("Invalid Home Vault relative path.")
        if role == "MEMBER" and rel != "Shared" and not rel.startswith("Shared/"):
            raise PermissionError("MEMBER role can only process files inside Shared/.")
        resolved = self._safe_input_path(rel)
        if not resolved.exists() or not resolved.is_file():
            raise FileNotFoundError(f"File not found in Home Vault: {rel}")
        return resolved

    def _resolve_source_path(self, payload: dict[str, Any]) -> Path:
        role = str(payload.get("role") or "ADMIN")
        if payload.get("source_path"):
            if role == "MEMBER":
                raise PermissionError("MEMBER role must supply relative_vault_path inside Shared/.")
            resolved = self._safe_input_path(str(payload["source_path"]))
            if not resolved.exists() or not resolved.is_file():
                raise FileNotFoundError(f"Input file not found: {payload['source_path']}")
            return resolved
        if payload.get("relative_vault_path"):
            return self._resolve_vault_rel(str(payload["relative_vault_path"]), role)
        raise ValueError("Missing source_path or relative_vault_path in job payload.")

    def _resolve_source_paths(self, payload: dict[str, Any]) -> list[Path]:
        role = str(payload.get("role") or "ADMIN")
        if payload.get("source_paths"):
            if role == "MEMBER":
                raise PermissionError("MEMBER role must supply relative_vault_paths inside Shared/.")
            out_abs: list[Path] = []
            for p in payload["source_paths"]:
                resolved = self._safe_input_path(str(p))
                if not resolved.exists() or not resolved.is_file():
                    raise FileNotFoundError(f"Input file not found: {p}")
                out_abs.append(resolved)
            return out_abs
        if payload.get("relative_vault_paths"):
            return [self._resolve_vault_rel(str(p), role) for p in payload["relative_vault_paths"]]
        raise ValueError("Missing source_paths or relative_vault_paths in job payload.")

    async def _run_handler(self, job_type: str, payload: dict[str, Any], job_id: str) -> dict[str, Any]:
        out_root = self.config.docforge_output_path
        device = str(payload.get("device") or "vaultos-server")

        if job_type == "EXIF_STRIP":
            src = self._resolve_source_path(payload)
            dst = out_root / f"{src.stem}-clean-{job_id[-6:].lower()}{src.suffix}"
            return await asyncio.to_thread(engine.strip_exif_image, src, dst)

        if job_type == "IMAGE_CONVERT":
            src = self._resolve_source_path(payload)
            fmt = str(payload.get("target_format") or "WEBP").upper()
            ext = ".jpg" if fmt in {"JPG", "JPEG"} else f".{fmt.lower()}"
            dst = out_root / f"{src.stem}-{job_id[-6:].lower()}{ext}"
            return await asyncio.to_thread(engine.convert_image, src, dst, fmt, int(payload.get("quality", 85)))

        if job_type == "IMAGE_REMBG":
            src = self._resolve_source_path(payload)
            dst = out_root / f"{src.stem}-nobg-{job_id[-6:].lower()}.png"
            return await asyncio.to_thread(engine.remove_background, src, dst)

        if job_type == "PDF_MERGE":
            paths = self._resolve_source_paths(payload)
            dst = out_root / f"merged-{today_ist_str()}-{job_id[-6:].lower()}.pdf"
            return await asyncio.to_thread(engine.pdf_merge, paths, dst)

        if job_type == "PDF_SPLIT":
            src = self._resolve_source_path(payload)
            ranges = str(payload.get("page_ranges") or payload.get("page_range") or "1")
            split_dir = out_root / f"split-{job_id[-6:].lower()}"
            return await asyncio.to_thread(engine.pdf_split, src, split_dir, ranges)

        if job_type == "PDF_COMPRESS":
            src = self._resolve_source_path(payload)
            preset = str(payload.get("preset") or "ebook")
            dst = out_root / f"{src.stem}-{preset}-{job_id[-6:].lower()}.pdf"
            return await asyncio.to_thread(engine.pdf_compress, src, dst, preset)

        if job_type == "OCR_EXTRACT":
            src = self._resolve_source_path(payload)
            ocr = await engine.extract_ocr_text(src)
            extracted = ocr["text"] or "(No readable text detected in image.)"
            note = await self.memory_router.write_obsidian_note(
                folder="02_DocForge_OCR",
                title=f"OCR Extract: {src.name}",
                body=f"Source File: `{src.name}`\nEngine: `{ocr['engine']}`\n\n## Extracted Text\n\n{extracted}",
                source_module="docforge_ocr",
                tailscale_device=device,
                tags=["vaultos/ocr", "docforge"],
            )
            clip_id = payload.get("clip_id")
            if clip_id:
                async with self.db.connect() as conn:
                    await conn.execute(
                        "UPDATE clips SET ocr_extracted_text = ?, obsidian_note_path = ? WHERE clip_id = ?",
                        (extracted, note["relative_path"], str(clip_id)),
                    )
                    await conn.commit()
            return {**ocr, "obsidian_note_path": note["relative_path"]}

        if job_type == "SNAPRECEIPT_PARSE":
            raw_text = str(payload.get("raw_text") or "").strip()
            src_path_str = payload.get("source_path") or payload.get("relative_vault_path")
            if not raw_text and (payload.get("source_path") or payload.get("relative_vault_path")):
                src = self._resolve_source_path(payload)
                ocr = await engine.extract_ocr_text(src)
                raw_text = ocr["text"]
            parsed = engine.parse_snapreceipt(raw_text, fallback_merchant=str(payload.get("merchant") or "Receipt"))
            if payload.get("amount_inr") is not None:
                parsed["amount_inr"] = float(payload["amount_inr"])
            if payload.get("merchant"):
                parsed["merchant"] = str(payload["merchant"])
            if payload.get("category"):
                parsed["category"] = str(payload["category"])

            expense_id = f"exp_{ULID()}"
            note = await self.memory_router.write_obsidian_note(
                folder="03_Receipts_Ledger",
                title=f"Receipt: {parsed['merchant']} (INR {parsed['amount_inr']:.2f})",
                body=(
                    f"- **Merchant:** {parsed['merchant']}\n"
                    f"- **Amount:** INR {parsed['amount_inr']:.2f}\n"
                    f"- **Category:** {parsed['category']}\n"
                    f"- **Payment Mode:** {parsed['payment_mode']}"
                    + (f" (Ref: `{parsed['payment_ref']}`)" if parsed["payment_ref"] else "")
                    + f"\n- **Date:** {parsed['transaction_date']}\n\n## Raw Receipt Text\n\n{raw_text or '(Manual entry)'}"
                ),
                source_module="docforge_snapreceipt",
                tailscale_device=device,
                tags=["vaultos/receipt", f"finance/{parsed['category'].lower()}"],
                extra_frontmatter={
                    "amount_inr": parsed["amount_inr"],
                    "merchant": parsed["merchant"],
                    "category": parsed["category"],
                    "payment_ref": parsed["payment_ref"],
                },
            )
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    INSERT INTO expenses_ledger (
                        expense_id, clip_id, merchant, amount_inr, currency, category,
                        payment_mode, payment_ref, transaction_date, raw_ocr_text,
                        invoice_file_path, obsidian_note_path, created_at
                    ) VALUES (?, ?, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        expense_id,
                        payload.get("clip_id"),
                        parsed["merchant"],
                        parsed["amount_inr"],
                        parsed["category"],
                        parsed["payment_mode"],
                        parsed["payment_ref"],
                        parsed["transaction_date"],
                        raw_text,
                        str(src_path_str) if src_path_str else None,
                        note["relative_path"],
                        now_ist_iso(),
                    ),
                )
                await conn.commit()
            return {"expense_id": expense_id, **parsed, "obsidian_note_path": note["relative_path"]}

        if job_type == "LINKROT_ARCHIVE":
            url = str(payload["url"])
            archived = await engine.archive_url_linkrot(url, self.config.web_archive_path, job_id[-6:].lower())
            note = await self.memory_router.write_obsidian_note(
                folder="04_Web_Archive",
                title=archived["title"],
                body=f"Snapshot File: `{Path(archived['html_snapshot_path']).name}`\n\n{archived['markdown_body']}",
                source_module="docforge_linkrot",
                tailscale_device=device,
                tags=["vaultos/web-archive", "linkrot"],
                extra_frontmatter={"source_url": archived["final_url"]},
            )
            return {
                "title": archived["title"],
                "final_url": archived["final_url"],
                "html_snapshot_path": archived["html_snapshot_path"],
                "obsidian_note_path": note["relative_path"],
            }

        if job_type == "AUDIO_CONDENSE_TRANSCRIBE":
            src = self._safe_input_path(str(payload["source_path"]))
            audio_res = await asyncio.to_thread(
                engine.process_audio_lecture, src, self.config.audio_archive_path, job_id[-6:].lower()
            )
            note = await self.memory_router.write_obsidian_note(
                folder="05_Lectures_Audio",
                title=f"Voice Memo: {src.stem}",
                body=f"Archived Audio: `{Path(audio_res['archived_path']).name}`\n\n## Transcript / Notes\n\n{audio_res['transcript']}",
                source_module="docforge_audio",
                tailscale_device=device,
                tags=["vaultos/audio", "voice-memo"],
            )
            await self.memory_router.append_daily_digest(
                heading="Voice Memos & Audio",
                line=f"Archived `{src.name}` -> `{note['relative_path']}`",
                source_module="docforge_audio",
                tailscale_device=device,
            )
            return {**audio_res, "obsidian_note_path": note["relative_path"]}

        raise ValueError(f"Unsupported DocForge job_type: {job_type}")
