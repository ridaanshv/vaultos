from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.config import OBSIDIAN_FOLDERS
from core.tailscale_auth import Identity, require_tailnet

router = APIRouter(prefix="/api/omnibar", tags=["omnibar"])

_TTL_PRESET_MINUTES: dict[str, int] = {
    "15m": 15,
    "1h": 60,
    "24h": 1440,
    "7d": 10080,
}


class OmnibarCommandRequest(BaseModel):
    command: str = Field(min_length=1, max_length=500)


@router.get("/search")
async def omnibar_search(
    request: Request,
    q: str = Query(default="", max_length=256),
    mode: Literal["fast", "hindsight"] = Query(default="fast"),
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    started = time.perf_counter()
    db = request.app.state.db
    hindsight = request.app.state.hindsight

    clean_q = q.strip()
    if clean_q.startswith("?"):
        clean_q = clean_q[1:].strip()
        mode = "hindsight"

    raw_fts = await db.search_fts(clean_q, limit=20) if clean_q else []
    if identity.role == "ADMIN":
        fts_results = raw_fts
    else:
        # SEC-08: MEMBER can only search Shared/ Home Vault files and non-auto ClipDrop items
        async with db.connect() as conn:
            cur = await conn.execute("SELECT clip_id FROM clips WHERE is_clipboard_auto = 1")
            private_clip_ids = {f"clip:{r['clip_id']}" for r in await cur.fetchall()}
        fts_results = []
        for hit in raw_fts:
            mod = str(hit.get("source_module") or "")
            item_id = str(hit.get("item_id") or "")
            if mod == "vault_file" and item_id.startswith("vault:Shared/"):
                fts_results.append(hit)
            elif mod == "clip" and item_id not in private_clip_ids:
                fts_results.append(hit)

    if mode == "fast":
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return {
            "query": clean_q,
            "mode": "fast",
            "elapsed_ms": elapsed_ms,
            "fallback": None,
            "reflection": None,
            "results": fts_results,
        }

    if identity.role != "ADMIN":
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return {
            "query": clean_q,
            "mode": "hindsight",
            "hindsight_reachable": False,
            "fallback": "sqlite_fts5",
            "elapsed_ms": elapsed_ms,
            "reflection": "Private Obsidian and Hindsight recall require ADMIN role.",
            "hindsight_items": [],
            "results": fts_results,
        }

    recall = await hindsight.recall_memory(clean_q, limit=10) if clean_q else {
        "reachable": False,
        "mode": "fallback_fts5",
        "items": [],
    }
    reflection = await hindsight.reflect_on_memory(clean_q, fts_results) if clean_q else None

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    return {
        "query": clean_q,
        "mode": "hindsight",
        "hindsight_reachable": bool(recall.get("reachable")),
        "fallback": None if recall.get("reachable") else "sqlite_fts5",
        "elapsed_ms": elapsed_ms,
        "reflection": reflection.get("summary") if reflection else None,
        "hindsight_items": recall.get("items", []),
        "results": fts_results,
    }


@router.post("/command")
async def omnibar_command(
    payload: OmnibarCommandRequest,
    request: Request,
    identity: Identity = Depends(require_tailnet),
) -> dict[str, Any]:
    raw = payload.command.strip()
    if not raw.startswith("/"):
        raise HTTPException(status_code=400, detail="Commands must begin with '/'.")

    parts = raw.split(maxsplit=1)
    cmd = parts[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/whoami":
        return {
            "status": "ok",
            "command": raw,
            "title": "Resolved Tailscale Identity",
            "message": f"{identity.hostname} ({identity.tailscale_ip}) authenticated as {identity.role} via {identity.source}.",
            "data": identity.model_dump(),
        }

    if cmd == "/status":
        db = request.app.state.db
        hindsight = request.app.state.hindsight
        vaultgate = request.app.state.vaultgate
        watchdog = request.app.state.watchdog
        deaddrop = request.app.state.deaddrop
        netlens = request.app.state.netlens
        vault_tunnel = request.app.state.vault_tunnel
        wal = await db.get_wal_stats()
        hs_health = await hindsight.health_check()
        pending = await hindsight.pending_count()
        active_shares = await vaultgate.active_share_count()
        focus_st = netlens.focus_status()
        dd_unlocked = deaddrop.is_unlocked()
        tunnel_session_count = len(vault_tunnel.list_sessions())
        funnel_label = f"ACTIVE ({active_shares})" if active_shares > 0 else "OFF"
        dd_label = "UNLOCKED" if dd_unlocked else "LOCKED"
        focus_label = f"ON ({focus_st['remaining_seconds']}s)" if focus_st["active"] else "OFF"
        return {
            "status": "ok",
            "command": raw,
            "title": "VaultOS v1.0.0 Status (All 11 Modules Live)",
            "message": (
                f"SQLite {wal['journal_mode']} ({wal['fts5_indexed_docs']} FTS5 docs) | "
                f"Power: {watchdog.current_power_source} | Funnel: {funnel_label} | "
                f"Focus Shield: {focus_label} | Dead-Drop: {dd_label} | "
                f"Tunnel Sessions: {tunnel_session_count} | Hindsight: {hs_health['status']} ({pending} queued)."
            ),
            "data": {
                "sqlite": wal,
                "hindsight": hs_health,
                "pending_queue": pending,
                "funnel": funnel_label,
                "active_shares": active_shares,
                "power_source": watchdog.current_power_source,
                "deaddrop_unlocked": dd_unlocked,
                "focus_mode": focus_st,
                "tunnel_sessions": tunnel_session_count,
            },
        }

    if cmd == "/sync":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to flush Hindsight sync queue.")
        hindsight = request.app.state.hindsight
        res = await hindsight.flush_queue()
        return {
            "status": "ok",
            "command": raw,
            "title": "Hindsight Queue Sync",
            "message": res["message"],
            "data": res,
        }

    if cmd == "/note":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to write Obsidian notes.")
        if not args:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /note [folder] <title> | <body>",
                "message": f"Provide a title (and optional '| body'). Valid folders: {', '.join(OBSIDIAN_FOLDERS)}.",
            }
        memory_router = request.app.state.memory_router
        folder = "06_Projects_DevBridge"
        remainder = args
        first_token = args.split(maxsplit=1)[0]
        if first_token in OBSIDIAN_FOLDERS:
            folder = first_token
            remainder = args[len(first_token) :].strip()

        if "|" in remainder:
            title, body = [seg.strip() for seg in remainder.split("|", 1)]
        else:
            title = remainder
            body = f"Captured via Ctrl+K Omnibar on {identity.hostname}."

        if not title:
            return {
                "status": "error",
                "command": raw,
                "title": "Missing note title",
                "message": "Provide a note title after the folder name.",
            }

        note = await memory_router.write_obsidian_note(
            folder=folder,
            title=title,
            body=body,
            source_module="omnibar_command",
            tailscale_device=identity.hostname,
            tags=["vaultos/omnibar", f"folder/{folder.lower()}"],
        )
        return {
            "status": "ok",
            "command": raw,
            "title": "Obsidian Note Created",
            "message": f"Saved {note['relative_path']} and indexed in SQLite FTS5.",
            "data": note,
        }

    if cmd == "/clip":
        if not args:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /clip <text or url>",
                "message": "Provide text or an http(s) URL to drop into ClipDrop.",
            }
        clipdrop = request.app.state.clipdrop
        is_url = args.startswith("http://") or args.startswith("https://")
        clip_type = "URL" if is_url else "TEXT"
        clip = await clipdrop.create_text_clip(
            clip_type=clip_type,
            text_content=args,
            source_node=identity.node_id,
            auto_pipeline=False,
        )
        return {
            "status": "ok",
            "command": raw,
            "title": f"ClipDrop {clip_type} Saved",
            "message": f"Saved clip {clip['clip_id']} from {identity.hostname} and indexed in FTS5.",
            "data": clip,
        }

    if cmd == "/share":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to create VaultGate shares.")
        if not args:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /share <vault-path | last-clip> [15m|1h|24h|7d] [pin]",
                "message": "Example: /share Shared/report.pdf 1h 4829 or /share last-clip 15m",
            }
        tokens = args.split()
        target_arg = tokens[0]
        ttl_minutes = 60
        pin: str | None = None
        for tok in tokens[1:]:
            lower_tok = tok.lower()
            if lower_tok in _TTL_PRESET_MINUTES:
                ttl_minutes = _TTL_PRESET_MINUTES[lower_tok]
            elif tok.isdigit() and 4 <= len(tok) <= 6:
                pin = tok

        vaultgate = request.app.state.vaultgate
        try:
            if target_arg.lower() == "last-clip":
                clipdrop = request.app.state.clipdrop
                recent = await clipdrop.list_feed(filter_type="all", role="ADMIN", limit=1)
                if not recent:
                    return {
                        "status": "error",
                        "command": raw,
                        "title": "No Clips Found",
                        "message": "Drop a clip in ClipDrop first before running /share last-clip.",
                    }
                latest = recent[0]
                share = await vaultgate.create_share(
                    share_mode="CLIP_VIEW",
                    created_by_node=identity.node_id,
                    ttl_minutes=ttl_minutes,
                    max_downloads=1,
                    pin=pin,
                    strip_exif=True,
                    clip_id=str(latest["clip_id"]),
                )
            else:
                share = await vaultgate.create_share(
                    share_mode="FILE_DOWNLOAD",
                    created_by_node=identity.node_id,
                    ttl_minutes=ttl_minutes,
                    max_downloads=1,
                    pin=pin,
                    strip_exif=True,
                    relative_vault_path=target_arg,
                )
        except (FileNotFoundError, ValueError, PermissionError) as exc:
            return {
                "status": "error",
                "command": raw,
                "title": "Share Creation Failed",
                "message": str(exc),
            }

        return {
            "status": "ok",
            "command": raw,
            "title": "VaultGate Share Created",
            "message": f"Local URL: {share['local_url']} | Public URL: {share['public_url']}",
            "data": share,
        }

    if cmd == "/funnel":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to control Tailscale Funnel.")
        if args.lower() != "off":
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /funnel off",
                "message": "Run '/funnel off' to immediately revoke all active VaultGate shares and disable Funnel.",
            }
        vaultgate = request.app.state.vaultgate
        res = await vaultgate.killswitch_all()
        return {
            "status": "ok",
            "command": raw,
            "title": "VaultGate Emergency Kill-Switch Executed",
            "message": f"Revoked {res.get('revoked_count', 0)} active share(s). Funnel CLI status: {vaultgate.last_funnel_cli_status}.",
            "data": res,
        }

    if cmd == "/ocr":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to run DocForge OCR.")
        if not args:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /ocr <relative_vault_path>",
                "message": "Provide a Home Vault file path (image or PDF), e.g. /ocr Shared/receipt.png",
            }
        home_vault = request.app.state.home_vault
        docforge_worker = request.app.state.docforge_worker
        try:
            resolved, norm_rel = home_vault.resolve_safe_path(args, "ADMIN")
            if not resolved.exists() or not resolved.is_file():
                raise FileNotFoundError(f"File not found in Home Vault: {args}")
        except (PermissionError, FileNotFoundError) as exc:
            return {
                "status": "error",
                "command": raw,
                "title": "OCR Target Unavailable",
                "message": str(exc),
            }
        job = await docforge_worker.enqueue_job(
            "OCR_EXTRACT",
            {"source_path": str(resolved), "relative_path": norm_rel},
            priority="INTERACTIVE",
        )
        return {
            "status": "ok",
            "command": raw,
            "title": "DocForge OCR Job Queued",
            "message": f"Queued OCR job {job['job_id']} for {norm_rel}. Check DocForge (/docforge) for output.",
            "data": job,
        }

    if cmd == "/pdf":
        return {
            "status": "ok",
            "command": raw,
            "title": "DocForge PDF Studio",
            "message": "Open DocForge (/docforge) -> PDF Tools tab to merge, split, or compress PDFs locally.",
            "data": {"route": "/docforge"},
        }

    if cmd == "/wake":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to send Wake-on-LAN packets.")
        lan_radar = request.app.state.lan_radar
        mac_arg = None if (not args or args.lower() == "main") else args.strip()
        try:
            res = await lan_radar.send_wol(mac_raw=mac_arg)
            return {
                "status": "ok",
                "command": raw,
                "title": "Wake-on-LAN Magic Packet Sent",
                "message": f"Broadcasted {res['packet_bytes']}-byte Magic Packet to {res['mac_address']} ({res['broadcast_ip']}:{res['port']}).",
                "data": res,
            }
        except ValueError as exc:
            return {
                "status": "error",
                "command": raw,
                "title": "Wake-on-LAN Configuration Required",
                "message": str(exc),
            }

    if cmd == "/sleep":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to sleep Main PC.")
        lan_radar = request.app.state.lan_radar
        res = await lan_radar.sleep_main_pc()
        return {
            "status": "ok" if res.get("sent") else "error",
            "command": raw,
            "title": "Main PC Sleep Command",
            "message": str(res.get("message") or "Sleep request processed."),
            "data": res,
        }

    if cmd == "/secret":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to access Dead-Drop.")
        deaddrop = request.app.state.deaddrop
        st = await deaddrop.get_status()
        if not st["unlocked"]:
            return {
                "status": "ok",
                "command": raw,
                "title": "Dead-Drop Vault Locked",
                "message": "Open Dead-Drop (/deaddrop) and enter your Argon2id Master Passphrase to unlock and reveal secrets.",
                "data": {"route": "/deaddrop", "unlocked": False},
            }
        items = await deaddrop.list_secrets()
        query_lower = args.lower()
        matches = [
            f"{i['project_scope']}/{i['secret_key_name']}"
            for i in items
            if not query_lower or query_lower in i["secret_key_name"].lower() or query_lower in i["project_scope"].lower()
        ]
        return {
            "status": "ok",
            "command": raw,
            "title": "Dead-Drop Vault Unlocked",
            "message": (
                f"{len(matches)} matching secret key(s): {', '.join(matches[:8])}. Open /deaddrop to reveal or copy securely."
                if matches
                else "Vault is unlocked. No matching secret keys found; open /deaddrop to store one."
            ),
            "data": {"route": "/deaddrop", "unlocked": True, "matches": matches[:12]},
        }

    if cmd == "/focus":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to toggle NetLens Focus Shield.")
        netlens = request.app.state.netlens
        if args.lower() in {"off", "stop", "0", "disable"}:
            st = await netlens.set_focus_mode(enabled=False, duration_minutes=0)
            return {
                "status": "ok",
                "command": raw,
                "title": "NetLens Focus Shield Disabled",
                "message": "Distraction domain sinkholing has been lifted across your Tailnet.",
                "data": {"focus_mode": st},
            }
        try:
            mins = int(args) if args else 60
        except ValueError:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /focus <minutes | off>",
                "message": "Provide a duration in minutes (1 to 720) or 'off', e.g. /focus 60.",
            }
        st = await netlens.set_focus_mode(enabled=True, duration_minutes=mins)
        return {
            "status": "ok",
            "command": raw,
            "title": "NetLens Focus-Mode Network Shield Active",
            "message": f"Focus Shield enabled for {max(1, min(mins, 720))} minute(s). Distraction domains will be sinkholed.",
            "data": {"focus_mode": st},
        }

    if cmd == "/dns":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to test NetLens DNS policy.")
        if not args:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /dns <domain>",
                "message": "Example: /dns doubleclick.net or /dns vault.tail",
            }
        netlens = request.app.state.netlens
        try:
            res = await netlens.resolve_and_record(
                domain=args.split()[0],
                qtype="A",
                client_ip=identity.tailscale_ip,
                client_hostname=identity.hostname,
            )
            res.pop("wire_response", None)
            return {
                "status": "ok",
                "command": raw,
                "title": f"NetLens Policy: {res['action']}",
                "message": f"{res['domain']} -> {res['action']} (IP: {res['resolved_ip'] or 'upstream'}, rule: {res['matched_rule']}).",
                "data": res,
            }
        except ValueError as exc:
            return {
                "status": "error",
                "command": raw,
                "title": "Invalid Domain",
                "message": str(exc),
            }

    if cmd == "/tunnel":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to launch VaultTunnel.")
        if not args:
            return {
                "status": "error",
                "command": raw,
                "title": "Usage: /tunnel <https://url>",
                "message": "Provide a public http(s) URL to open inside an isolated VaultTunnel session.",
            }
        vault_tunnel = request.app.state.vault_tunnel
        try:
            session = await vault_tunnel.launch_url(
                url=args.split()[0],
                client_ip=identity.tailscale_ip,
                client_hostname=identity.hostname,
            )
            return {
                "status": "ok",
                "command": raw,
                "title": "VaultTunnel Session Launched",
                "message": f"Opened '{session['title']}' in isolated session {session['session_id']}. Visit /tunnel to inspect or clip.",
                "data": {"route": "/tunnel", "session_id": session["session_id"], "url": session["url"]},
            }
        except (PermissionError, ValueError) as exc:
            return {
                "status": "error",
                "command": raw,
                "title": "VaultTunnel Navigation Blocked",
                "message": str(exc),
            }

    if cmd == "/remote":
        if identity.role != "ADMIN":
            raise HTTPException(status_code=403, detail="ADMIN role required to access TailRemote.")
        tr = request.app.state.tailremote
        displays = tr.list_displays()
        sessions = tr.list_sessions()
        return {
            "status": "ok",
            "command": raw,
            "title": "TailRemote Desktop Ready",
            "message": f"{len(displays)} display(s) detected, {len(sessions)} active session(s). Open /remote to stream or control this host.",
            "data": {"route": "/remote", "displays": [d.to_dict() for d in displays], "sessions": sessions},
        }

    return {
        "status": "unknown",
        "command": raw,
        "title": f"Unknown command: {cmd}",
        "message": "Available commands: /status, /whoami, /note, /sync, /clip, /share, /funnel off, /ocr, /pdf, /wake, /sleep, /secret, /focus, /dns, /tunnel, /remote.",
    }
