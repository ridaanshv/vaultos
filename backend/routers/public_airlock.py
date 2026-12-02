from __future__ import annotations

import asyncio
import html
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from core.config import now_ist_iso
from core.event_bus import SystemEvent
from modules.home_vault.service import sanitize_filename
from modules.vaultgate.service import is_not_expired, verify_pin_hash

router = APIRouter(prefix="/public/s", tags=["public-airlock"])

AIRLOCK_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
}


def _visitor_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _cookie_name(share_token: str) -> str:
    return f"vg_pin_{share_token[:10]}"


def _render_card(title: str, body_inner: str, status_code: int = 200) -> HTMLResponse:
    safe_title = html.escape(title)
    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="color-scheme" content="light dark" />
  <title>{safe_title}</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, -apple-system, sans-serif; }}
    body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px; background: light-dark(#F4F2EC, #121315); color: light-dark(#18191B, #EFECE6); }}
    main {{ width: 100%; max-width: 500px; background: light-dark(#FFFFFF, #1C1E21); border: 1px solid light-dark(#D5D0C5, #2E3238); border-radius: 4px; padding: 24px; }}
    h1 {{ font-size: 21px; margin: 0 0 10px; line-height: 1.25; }}
    p {{ font-size: 14px; color: light-dark(#52555A, #A3A7AE); margin: 0 0 14px; line-height: 1.5; }}
    .meta {{ font-family: ui-monospace, monospace; font-size: 12px; padding: 10px 12px; background: light-dark(#ECE9E0, #25282D); border: 1px solid light-dark(#D5D0C5, #2E3238); border-radius: 3px; margin-bottom: 16px; }}
    .btn {{ display: inline-block; padding: 10px 16px; border-radius: 4px; border: 1px solid light-dark(#A83B18, #E0724A); background: light-dark(#A83B18, #E0724A); color: light-dark(#FFFFFF, #121315); font-weight: 600; font-size: 14px; text-decoration: none; cursor: pointer; }}
    .input {{ width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 4px; border: 1px solid light-dark(#9C9689, #525862); background: light-dark(#F4F2EC, #121315); color: inherit; font-size: 14px; margin-bottom: 12px; }}
    pre {{ white-space: pre-wrap; font-family: ui-monospace, monospace; font-size: 13px; padding: 12px; border-radius: 4px; background: light-dark(#F4F2EC, #121315); border: 1px solid light-dark(#D5D0C5, #2E3238); overflow-x: auto; }}
  </style>
</head>
<body>
  <main>{body_inner}</main>
</body>
</html>"""
    return HTMLResponse(content=doc, status_code=status_code, headers=AIRLOCK_SECURITY_HEADERS)


async def _load_active_share(request: Request, share_token: str) -> dict | None:
    db = request.app.state.db
    async with db.connect() as conn:
        row = await (
            await conn.execute("SELECT * FROM vaultgate_shares WHERE share_token = ?", (share_token,))
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    if int(item["is_active"]) != 1 or not is_not_expired(str(item["expires_at"])):
        return None
    if item["max_downloads"] is not None and int(item["download_count"]) >= int(item["max_downloads"]):
        return None
    return item


@router.get("/{share_token}", response_class=HTMLResponse)
async def public_share_airlock(share_token: str, request: Request) -> HTMLResponse:
    vg = request.app.state.vaultgate
    safe_token = html.escape(share_token[:64])
    share = await _load_active_share(request, share_token)

    if not share:
        return _render_card(
            "VaultGate Airlock: Link Unavailable",
            (
                "<h1>Share link unavailable</h1>"
                "<p>No active VaultGate share matches this token. Links expire automatically and Tailscale Funnel traffic is strictly isolated to this airlock path.</p>"
                f"<div class='meta'>Token: {safe_token} | Status: 404 Not Found</div>"
            ),
            status_code=404,
        )

    await vg.log_access(share["share_id"], "PAGE_VIEW", _visitor_ip(request), request.headers.get("user-agent"))
    title = html.escape(str(share["display_title"]))

    # Enforce PIN gate if configured
    if share["pin_hash"]:
        cookie_val = request.cookies.get(_cookie_name(share_token))
        if not vg.verify_pin_cookie_value(share["share_id"], cookie_val):
            remaining_tries = max(0, 3 - int(share["failed_pin_attempts"]))
            return _render_card(
                f"VaultGate PIN Required: {title}",
                (
                    f"<h1>{title}</h1>"
                    f"<p>This VaultGate share is PIN protected. Remaining attempts before auto-revocation: {remaining_tries}.</p>"
                    f"<form method='post' action='/public/s/{safe_token}/verify-pin'>"
                    "<input class='input' type='password' name='pin' inputmode='numeric' minlength='4' maxlength='6' required placeholder='Enter 4 to 6 digit PIN' />"
                    "<button class='btn' type='submit'>Unlock Share</button>"
                    "</form>"
                ),
                status_code=200,
            )

    max_dl = share["max_downloads"]
    dl_info = f"{share['download_count']} / {max_dl}" if max_dl is not None else f"{share['download_count']} / Unlimited"
    meta_html = f"<div class='meta'>Expires: {html.escape(str(share['expires_at']))} | Uses: {dl_info}</div>"

    if share["share_mode"] == "UPLOAD_DROPBOX":
        cap_mb = round(int(share["max_upload_bytes"] or 104_857_600) / (1024 * 1024), 1)
        return _render_card(
            f"VaultGate DropBox: {title}",
            (
                f"<h1>{title}</h1>"
                f"<p>Upload a file directly into the owner's quarantined FunnelInbox (maximum {cap_mb} MB).</p>"
                f"{meta_html}"
                f"<form method='post' action='/public/s/{safe_token}/upload' enctype='multipart/form-data'>"
                "<input class='input' type='file' name='file' required />"
                "<button class='btn' type='submit'>Upload File</button>"
                "</form>"
            ),
            status_code=200,
        )

    if share["share_mode"] == "CLIP_VIEW":
        clip_text = ""
        if share["target_clip_id"]:
            async with request.app.state.db.connect() as conn:
                crow = await (
                    await conn.execute("SELECT text_content FROM clips WHERE clip_id = ?", (share["target_clip_id"],))
                ).fetchone()
                if crow and crow["text_content"]:
                    clip_text = str(crow["text_content"])
        text_block = f"<pre>{html.escape(clip_text)}</pre>" if clip_text else ""
        dl_btn = (
            f"<p><a class='btn' href='/public/s/{safe_token}/download'>Download Attachment</a></p>"
            if share["served_file_path"]
            else ""
        )
        return _render_card(
            f"VaultGate Clip: {title}",
            f"<h1>{title}</h1>{meta_html}{text_block}{dl_btn}",
            status_code=200,
        )

    size_text = ""
    if share["served_file_path"] and Path(str(share["served_file_path"])).exists():
        size_bytes = Path(str(share["served_file_path"])).stat().st_size
        size_text = f" | Size: {size_bytes} bytes"

    return _render_card(
        f"VaultGate Share: {title}",
        (
            f"<h1>{title}</h1>"
            f"<p>Ephemeral VaultGate file airlock. Images are automatically EXIF-scrubbed before transfer.</p>"
            f"<div class='meta'>Expires: {html.escape(str(share['expires_at']))} | Downloads: {dl_info}{size_text}</div>"
            f"<a class='btn' href='/public/s/{safe_token}/download'>Download File</a>"
        ),
        status_code=200,
    )


@router.post("/{share_token}/verify-pin")
async def verify_share_pin(share_token: str, request: Request):
    vg = request.app.state.vaultgate
    db = request.app.state.db
    share = await _load_active_share(request, share_token)
    if not share:
        raise HTTPException(status_code=404, detail="Share link unavailable or expired.")

    pin_value = ""
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        body = await request.json()
        pin_value = str(body.get("pin") or "").strip()
    else:
        form = await request.form()
        pin_value = str(form.get("pin") or "").strip()

    wants_json = "application/json" in request.headers.get("accept", "").lower() or "application/json" in content_type

    pin_ok = not share["pin_hash"] or await asyncio.to_thread(verify_pin_hash, pin_value, str(share["pin_hash"]))
    if pin_ok:
        async with db.connect() as conn:
            await conn.execute(
                "UPDATE vaultgate_shares SET failed_pin_attempts = 0 WHERE share_id = ? AND is_active = 1",
                (share["share_id"],),
            )
            await conn.commit()
        cookie_val = vg.make_pin_cookie_value(share["share_id"])
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
        resp = (
            JSONResponse({"verified": True}, headers=AIRLOCK_SECURITY_HEADERS)
            if wants_json
            else RedirectResponse(url=f"/public/s/{share_token}", status_code=303, headers=AIRLOCK_SECURITY_HEADERS)
        )
        resp.set_cookie(
            key=_cookie_name(share_token),
            value=cookie_val,
            max_age=900,
            httponly=True,
            secure=is_https,
            samesite="lax",
            path=f"/public/s/{share_token}",
        )
        return resp

    # Wrong PIN -> atomically increment and permanently burn at 3 failures (SEC-07)
    await vg.log_access(share["share_id"], "PIN_FAILED", _visitor_ip(request), request.headers.get("user-agent"))
    now_iso = now_ist_iso()
    async with db.connect() as conn:
        cur = await conn.execute(
            """
            UPDATE vaultgate_shares
            SET failed_pin_attempts = failed_pin_attempts + 1,
                is_active = CASE WHEN failed_pin_attempts + 1 >= 3 THEN 0 ELSE is_active END,
                revoked_at = CASE WHEN failed_pin_attempts + 1 >= 3 THEN ? ELSE revoked_at END
            WHERE share_id = ? AND is_active = 1
            RETURNING failed_pin_attempts, is_active
            """,
            (now_iso, share["share_id"]),
        )
        updated = await cur.fetchone()
        await conn.commit()
    attempts = int(updated["failed_pin_attempts"]) if updated else 3

    if attempts >= 3:
        await vg.log_access(share["share_id"], "AUTO_REVOKED", _visitor_ip(request), request.headers.get("user-agent"))
        await request.app.state.event_bus.emit(
            SystemEvent(
                source_module="vaultgate",
                event_type="PIN_BRUTEFORCE_LOCKOUT",
                severity="WARN",
                payload={
                    "share_id": share["share_id"],
                    "display_title": share["display_title"],
                    "message": f"VaultGate share '{share['display_title']}' permanently revoked after 3 failed PIN attempts.",
                },
            )
        )
        if await vg.active_share_count() == 0:
            await vg.disable_funnel()
        if wants_json:
            return JSONResponse(
                status_code=403,
                content={"detail": "Share permanently revoked after 3 failed PIN attempts."},
                headers=AIRLOCK_SECURITY_HEADERS,
            )
        return _render_card(
            "VaultGate Share Revoked",
            "<h1>Share permanently revoked</h1><p>This link was locked and closed after 3 failed PIN attempts.</p>",
            status_code=403,
        )

    if wants_json:
        return JSONResponse(
            status_code=401,
            content={"detail": f"Invalid PIN. {3 - attempts} attempt(s) remaining."},
            headers=AIRLOCK_SECURITY_HEADERS,
        )
    return _render_card(
        "Invalid PIN",
        (
            "<h1>Incorrect PIN</h1>"
            f"<p>{3 - attempts} attempt(s) remaining before this link is permanently revoked.</p>"
            f"<a class='btn' href='/public/s/{html.escape(share_token)}'>Try Again</a>"
        ),
        status_code=401,
    )


@router.get("/{share_token}/download")
async def download_public_share(share_token: str, request: Request):
    vg = request.app.state.vaultgate
    db = request.app.state.db
    share = await _load_active_share(request, share_token)
    if not share:
        raise HTTPException(status_code=404, detail="Share link unavailable or expired.")

    if share["pin_hash"]:
        if not vg.verify_pin_cookie_value(share["share_id"], request.cookies.get(_cookie_name(share_token))):
            raise HTTPException(status_code=401, detail="PIN verification required before downloading.")

    served = Path(str(share["served_file_path"] or ""))
    if not share["served_file_path"] or not served.exists() or not served.is_file():
        raise HTTPException(status_code=404, detail="Shared file artifact is missing.")

    # Atomically claim download slot before serving file (SEC-07)
    now_iso = now_ist_iso()
    async with db.connect() as conn:
        cur = await conn.execute(
            """
            UPDATE vaultgate_shares
            SET download_count = download_count + 1,
                is_active = CASE WHEN max_downloads IS NOT NULL AND download_count + 1 >= max_downloads THEN 0 ELSE is_active END,
                revoked_at = CASE WHEN max_downloads IS NOT NULL AND download_count + 1 >= max_downloads THEN ? ELSE revoked_at END
            WHERE share_id = ? AND is_active = 1 AND (max_downloads IS NULL OR download_count < max_downloads)
            RETURNING download_count, is_active
            """,
            (now_iso, share["share_id"]),
        )
        claimed = await cur.fetchone()
        await conn.commit()
    if not claimed:
        raise HTTPException(status_code=404, detail="Share link unavailable or burn limit reached.")
    new_count = int(claimed["download_count"])
    reached_limit = int(claimed["is_active"]) == 0

    await vg.log_access(share["share_id"], "DOWNLOAD_SUCCESS", _visitor_ip(request), request.headers.get("user-agent"))
    remaining_active = await vg.active_share_count()
    if reached_limit and remaining_active == 0:
        await vg.disable_funnel()

    await request.app.state.event_bus.emit(
        SystemEvent(
            source_module="vaultgate",
            event_type="FUNNEL_DOWNLOAD_COMPLETED",
            severity="INFO",
            payload={
                "share_id": share["share_id"],
                "display_title": share["display_title"],
                "download_count": new_count,
                "auto_closed": reached_limit,
                "message": (
                    f"Shared file '{share['display_title']}' downloaded ({new_count}"
                    + (f"/{share['max_downloads']}" if share["max_downloads"] is not None else "")
                    + (") and auto-closed." if reached_limit else ").")
                ),
            },
        )
    )

    safe_download_name = sanitize_filename(str(share["display_title"]))
    return FileResponse(
        str(served),
        media_type="application/octet-stream",
        headers={
            **AIRLOCK_SECURITY_HEADERS,
            "Content-Disposition": f'attachment; filename="{safe_download_name}"',
        },
    )


@router.post("/{share_token}/upload")
async def upload_public_dropbox(
    share_token: str,
    request: Request,
    file: UploadFile = File(...),
):
    vg = request.app.state.vaultgate
    db = request.app.state.db
    share = await _load_active_share(request, share_token)
    if not share or share["share_mode"] != "UPLOAD_DROPBOX":
        raise HTTPException(status_code=404, detail="DropBox upload link unavailable or expired.")

    if share["pin_hash"]:
        if not vg.verify_pin_cookie_value(share["share_id"], request.cookies.get(_cookie_name(share_token))):
            raise HTTPException(status_code=401, detail="PIN verification required before uploading.")

    max_bytes = int(share["max_upload_bytes"] or 104_857_600)
    inbox_dir = request.app.state.config.funnel_inbox_path / str(share["share_id"])
    inbox_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(file.filename or "dropbox_upload.bin")
    dest = inbox_dir / safe_name

    written = 0
    try:
        with dest.open("wb") as out_fh:
            while True:
                chunk = await file.read(65536)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Upload exceeds maximum allowed size ({max_bytes} bytes).",
                    )
                out_fh.write(chunk)
    except HTTPException:
        if dest.exists():
            dest.unlink(missing_ok=True)
        raise

    # Atomically claim download slot before serving file (SEC-07)
    now_iso = now_ist_iso()
    async with db.connect() as conn:
        cur = await conn.execute(
            """
            UPDATE vaultgate_shares
            SET download_count = download_count + 1,
                is_active = CASE WHEN max_downloads IS NOT NULL AND download_count + 1 >= max_downloads THEN 0 ELSE is_active END,
                revoked_at = CASE WHEN max_downloads IS NOT NULL AND download_count + 1 >= max_downloads THEN ? ELSE revoked_at END
            WHERE share_id = ? AND is_active = 1 AND (max_downloads IS NULL OR download_count < max_downloads)
            RETURNING download_count, is_active
            """,
            (now_iso, share["share_id"]),
        )
        claimed = await cur.fetchone()
        await conn.commit()
    if not claimed:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=404, detail="DropBox upload limit reached or link revoked.")
    new_count = int(claimed["download_count"])
    reached_limit = int(claimed["is_active"]) == 0

    await vg.log_access(share["share_id"], "UPLOAD_RECEIVED", _visitor_ip(request), request.headers.get("user-agent"))
    if reached_limit and await vg.active_share_count() == 0:
        await vg.disable_funnel()

    await request.app.state.event_bus.emit(
        SystemEvent(
            source_module="vaultgate",
            event_type="DROPBOX_UPLOAD_RECEIVED",
            severity="INFO",
            payload={
                "share_id": share["share_id"],
                "filename": safe_name,
                "size_bytes": written,
                "message": f"Quarantined DropBox upload '{safe_name}' ({written} B) in FunnelInbox.",
            },
        )
    )

    if "application/json" in request.headers.get("accept", "").lower():
        return JSONResponse(
            {"uploaded": True, "filename": safe_name, "size_bytes": written},
            status_code=201,
            headers=AIRLOCK_SECURITY_HEADERS,
        )

    return _render_card(
        "Upload Received",
        (
            "<h1>File uploaded cleanly</h1>"
            f"<p>Your file <code>{html.escape(safe_name)}</code> ({written} bytes) has been placed in the owner's quarantined FunnelInbox.</p>"
        ),
        status_code=201,
    )
