from __future__ import annotations

import mimetypes
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from core.tailscale_auth import Identity, require_admin, require_tailnet
from modules.home_vault.service import ConflictError

router = APIRouter(prefix="/api/vault", tags=["home-vault"])

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_XSS_FORCE_ATTACHMENT_EXTS = {".html", ".htm", ".svg", ".js", ".mjs", ".xml", ".xhtml"}
_EXTRA_MIME_TYPES: dict[str, str] = {
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".heic": "image/heic",
    ".mkv": "video/x-matroska",
    ".m4v": "video/x-m4v",
    ".mov": "video/quicktime",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".md": "text/markdown; charset=utf-8",
    ".yaml": "text/yaml; charset=utf-8",
    ".yml": "text/yaml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".ts": "text/plain; charset=utf-8",
    ".tsx": "text/plain; charset=utf-8",
    ".py": "text/plain; charset=utf-8",
    ".ps1": "text/plain; charset=utf-8",
    ".sh": "text/plain; charset=utf-8",
}


class MkdirRequest(BaseModel):
    path: str = Field(min_length=1, max_length=300)


class RenameRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    new_name: str = Field(min_length=1, max_length=180)


class MoveRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)
    dest_dir: str = Field(min_length=1, max_length=500)


class BatchDeleteRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)


class ZipDownloadRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)


class SaveTextRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    content: str
    expected_mtime_ms: int | None = None


class TrashRestoreRequest(BaseModel):
    root: str = Field(min_length=1, max_length=80)
    id: str = Field(min_length=1, max_length=120)


class PinRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)


def _unlink_temp_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


@router.get("/list")
async def list_vault_directory(
    request: Request,
    path: str = Query(default=""),
    sort: str = Query(default="name"),
    dir: str = Query(default="asc"),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.list_directory(path, role=identity.role, sort_by=sort, sort_dir=dir)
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


@router.post("/rename")
async def rename_vault_entry(
    body: RenameRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.rename_entry(body.path, body.new_name, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/move")
async def move_vault_entries(
    body: MoveRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.move_entries(body.paths, body.dest_dir, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/delete-batch")
async def delete_vault_batch(
    body: BatchDeleteRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.delete_entries(body.paths)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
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
    download: bool = Query(default=False),
    identity: Identity = Depends(require_tailnet),
):
    svc = request.app.state.home_vault
    try:
        target, _ = svc.resolve_safe_path(path, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not target.exists():
        raise HTTPException(status_code=404, detail="File not found.")

    if target.is_dir():
        try:
            zip_path, archive_name = await svc.build_zip_archive([path], role=identity.role)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(
            str(zip_path),
            media_type="application/zip",
            filename=archive_name,
            background=BackgroundTask(_unlink_temp_file, zip_path),
        )

    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")

    file_size = target.stat().st_size
    ext = target.suffix.lower()
    mime, _ = mimetypes.guess_type(target.name)
    media_type = (
        mime
        if mime and mime != "application/octet-stream"
        else _EXTRA_MIME_TYPES.get(ext, mime or "application/octet-stream")
    )
    force_attach = ext in _XSS_FORCE_ATTACHMENT_EXTS
    disp_type = "attachment" if (force_attach or download) else "inline"
    ascii_name = (
        target.name.encode("ascii", "ignore")
        .decode("ascii")
        .replace('"', "_")
        .replace("\r", "")
        .replace("\n", "")
        or "download"
    )
    disposition = f'{disp_type}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(target.name, safe="")}'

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


@router.post("/zip")
async def download_vault_zip(
    body: ZipDownloadRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
):
    svc = request.app.state.home_vault
    try:
        zip_path, archive_name = await svc.build_zip_archive(body.paths, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return FileResponse(
        str(zip_path),
        media_type="application/zip",
        filename=archive_name,
        background=BackgroundTask(_unlink_temp_file, zip_path),
    )


@router.get("/text")
async def read_vault_text(
    request: Request,
    path: str = Query(..., min_length=1),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.read_text_file(path, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/text")
async def save_vault_text(
    body: SaveTextRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.save_text_file(body.path, body.content, body.expected_mtime_ms, role=identity.role)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/trash")
async def list_vault_trash(
    request: Request,
    root: str | None = Query(default=None),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    items = await svc.list_trash(root_filter=root)
    return {"items": items, "count": len(items)}


@router.post("/trash/restore")
async def restore_vault_trash(
    body: TrashRestoreRequest,
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.restore_from_trash(body.root, body.id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/trash/item")
async def delete_vault_trash_item(
    request: Request,
    root: str = Query(..., min_length=1),
    id: str = Query(..., min_length=1),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return await svc.delete_from_trash_forever(root, id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/trash/empty")
async def empty_vault_trash(
    request: Request,
    root: str | None = Query(default=None),
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    return await svc.empty_trash(root_filter=root)


@router.get("/search")
async def search_vault(
    request: Request,
    q: str = Query(..., min_length=1, max_length=256),
    limit: int = Query(default=100, ge=1, le=200),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    results = await svc.search_files(q, role=identity.role, limit=limit)
    return {"query": q, "results": results, "count": len(results)}


@router.get("/pins")
async def list_vault_pins(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    return {"pins": svc.list_pins(role=identity.role)}


@router.post("/pins", status_code=201)
async def add_vault_pin(
    body: PinRequest,
    request: Request,
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    try:
        return {"pins": svc.add_pin(body.path, role=identity.role)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/pins")
async def remove_vault_pin(
    request: Request,
    path: str = Query(..., min_length=1),
    identity: Identity = Depends(require_admin),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    return {"pins": svc.remove_pin(path, role=identity.role)}


@router.get("/explorer-connector/download")
async def download_explorer_connector(
    request: Request,
    _: Identity = Depends(require_admin),
):
    svc = request.app.state.home_vault
    host_hdr = request.headers.get("host", "")
    zip_path = svc.build_explorer_connector_zip(host_header=host_hdr)
    return FileResponse(
        str(zip_path),
        media_type="application/zip",
        filename="HomeVault-Explorer-Connector.zip",
        headers={"Cache-Control": "no-store"},
        background=BackgroundTask(_unlink_temp_file, zip_path),
    )


@router.get("/bridge-status")
async def get_vault_bridge_status(
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    svc = request.app.state.home_vault
    return await svc.get_bridge_status(role=identity.role)


@router.get("/magic-status")
async def get_magic_status(
    request: Request,
    _: Identity = Depends(require_admin),
) -> dict[str, Any]:
    watcher = request.app.state.magic_watcher
    return watcher.get_status()
