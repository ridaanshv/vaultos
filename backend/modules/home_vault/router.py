from __future__ import annotations

import mimetypes
import re
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from core.tailscale_auth import Identity, require_admin, require_tailnet

router = APIRouter(prefix="/api/vault", tags=["home-vault"])

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_XSS_FORCE_ATTACHMENT_EXTS = {".html", ".htm", ".svg", ".js", ".mjs", ".xml", ".xhtml"}


class MkdirRequest(BaseModel):
    path: str = Field(min_length=1, max_length=300)


@router.get("/list")
async def list_vault_directory(
    request: Request,
    path: str = Query(default=""),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.list_directory(path, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/mkdir", status_code=201)
async def create_vault_folder(
    body: MkdirRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return svc.mkdir(body.path, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_MAX_SINGLE_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB
_MAX_CHUNK_UPLOAD_BYTES = 16 * 1024 * 1024  # 16 MB


async def _read_upload_bounded(file: UploadFile, max_bytes: int) -> bytes:
    buf = bytearray()
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size ({max_bytes} bytes).",
            )
    return bytes(buf)


@router.post("/upload", status_code=201)
async def upload_vault_file(
    request: Request,
    file: UploadFile = File(...),
    path: str = Form(default=""),
    upload_id: str | None = Form(default=None),
    chunk_index: int | None = Form(default=None),
    total_chunks: int | None = Form(default=None),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    is_chunk = upload_id is not None and chunk_index is not None and total_chunks is not None
    data = await _read_upload_bounded(file, _MAX_CHUNK_UPLOAD_BYTES if is_chunk else _MAX_SINGLE_UPLOAD_BYTES)
    filename = file.filename or "upload.bin"

    try:
        if is_chunk:
            return await svc.save_chunk_upload(
                rel_dir=path,
                filename=filename,
                upload_id=upload_id,
                chunk_index=chunk_index,
                total_chunks=total_chunks,
                chunk_data=data,
                role=identity.role,
                uploaded_by_node=identity.node_id,
            )
        record = await svc.save_single_upload(
            rel_dir=path,
            filename=filename,
            data=data,
            role=identity.role,
            uploaded_by_node=identity.node_id,
        )
        return {"completed": True, "file": record}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/download")
async def download_vault_file(
    request: Request,
    path: str = Query(..., min_length=1),
    identity: Identity = Depends(require_tailnet),
):
    svc = request.app.state.home_vault
    try:
        target, _ = svc.resolve_safe_path(path, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")

    file_size = target.stat().st_size
    mime, _ = mimetypes.guess_type(target.name)
    media_type = mime or "application/octet-stream"
    force_attach = target.suffix.lower() in _XSS_FORCE_ATTACHMENT_EXTS
    disposition = f'attachment; filename="{target.name}"' if force_attach else f'inline; filename="{target.name}"'

    base_headers = {
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": disposition,
    }

    range_header = request.headers.get("range")
    if range_header:
        match = _RANGE_RE.match(range_header.strip())
        if not match:
            raise HTTPException(status_code=416, detail="Invalid Range header.")
        start_s, end_s = match.groups()
        if start_s == "" and end_s == "":
            raise HTTPException(status_code=416, detail="Empty Range header.")
        if start_s == "":
            suffix_len = int(end_s)
            start = max(0, file_size - suffix_len)
            end = file_size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else file_size - 1
        if start >= file_size or end < start:
            raise HTTPException(status_code=416, detail="Requested range not satisfiable.")
        end = min(end, file_size - 1)
        length = end - start + 1

        def _iter_range():
            with target.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(
            _iter_range(),
            status_code=206,
            media_type=media_type,
            headers={
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Content-Length": str(length),
            },
        )

    return FileResponse(str(target), media_type=media_type, headers=base_headers)


@router.delete("/file")
async def delete_vault_file(
    request: Request,
    path: str = Query(..., min_length=1),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.delete_file(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/magic-status")
async def get_magic_status(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    watcher = request.app.state.magic_watcher
    return watcher.get_status()
