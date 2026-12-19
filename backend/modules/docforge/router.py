from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_tailnet

router = APIRouter(prefix="/api/docforge", tags=["docforge"])

JobType = Literal[
    "OCR_EXTRACT",
    "PDF_MERGE",
    "PDF_SPLIT",
    "PDF_COMPRESS",
    "IMAGE_REMBG",
    "IMAGE_CONVERT",
    "EXIF_STRIP",
    "SNAPRECEIPT_PARSE",
    "LINKROT_ARCHIVE",
    "AUDIO_CONDENSE_TRANSCRIBE",
]


class EnqueueJobRequest(BaseModel):
    job_type: JobType
    priority: Literal["CRITICAL", "INTERACTIVE", "BATCH_HEAVY"] = "INTERACTIVE"
    input_payload: dict[str, Any] = Field(default_factory=dict)
    run_immediately: bool = False


class ManualExpenseRequest(BaseModel):
    merchant: str = Field(min_length=1, max_length=120)
    amount_inr: float = Field(ge=0.0)
    category: str = Field(default="General", max_length=48)
    raw_text: str = Field(default="", max_length=8000)


@router.post("/jobs", status_code=202)
async def create_docforge_job(
    body: EnqueueJobRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    worker = request.app.state.docforge_worker
    payload = {**body.input_payload, "device": identity.hostname, "role": identity.role}
    job = await worker.enqueue_job(body.job_type, payload, priority=body.priority)
    if body.run_immediately:
        try:
            await worker.execute_job_id(job["job_id"])
            updated = await worker.get_job(job["job_id"])
            return {"job": updated}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"job": job}


@router.get("/jobs")
async def list_docforge_jobs(
    request: Request,
    limit: int = Query(default=40, ge=1, le=200),
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    worker = request.app.state.docforge_worker
    jobs = await worker.list_jobs(limit=limit)
    return {"jobs": jobs, "count": len(jobs)}


@router.get("/jobs/{job_id}")
async def get_docforge_job(
    job_id: str,
    request: Request,
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    worker = request.app.state.docforge_worker
    job = await worker.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="DocForge job not found.")
    return {"job": job}


@router.get("/expenses")
async def list_expenses(
    request: Request,
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    _: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    db = request.app.state.db
    async with db.connect() as conn:
        if month:
            cur = await conn.execute(
                "SELECT * FROM expenses_ledger WHERE transaction_date LIKE ? ORDER BY created_at DESC",
                (f"{month}%",),
            )
        else:
            cur = await conn.execute("SELECT * FROM expenses_ledger ORDER BY created_at DESC LIMIT 100")
        rows = [dict(r) for r in await cur.fetchall()]

    total_inr = round(sum(float(r["amount_inr"]) for r in rows), 2)
    by_category: dict[str, float] = {}
    for r in rows:
        cat = str(r["category"])
        by_category[cat] = round(by_category.get(cat, 0.0) + float(r["amount_inr"]), 2)

    return {
        "month": month,
        "total_inr": total_inr,
        "by_category": by_category,
        "expenses": rows,
        "count": len(rows),
    }


@router.post("/expenses", status_code=201)
async def create_manual_expense(
    body: ManualExpenseRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    worker = request.app.state.docforge_worker
    job = await worker.enqueue_job(
        "SNAPRECEIPT_PARSE",
        {
            "merchant": body.merchant.strip(),
            "amount_inr": body.amount_inr,
            "category": body.category.strip(),
            "raw_text": body.raw_text.strip() or f"{body.merchant} Total INR {body.amount_inr:.2f}",
            "device": identity.hostname,
        },
        priority="INTERACTIVE",
    )
    result = await worker.execute_job_id(job["job_id"])
    return {"expense": result, "job_id": job["job_id"]}
