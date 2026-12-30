from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path

import psutil
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from core.backup_daemon import BackupDaemon
from core.config import VaultOSConfig, load_config, today_ist_str
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent
from core.hindsight_client import HindsightClient
from core.memory_router import MemoryRouter
from core.notifier import NotifierService
from core.tailscale_auth import Identity, TailscaleWhoIsMiddleware, TailscaleWhoIsResolver, require_tailnet
from modules.clipdrop.router import router as clipdrop_router
from modules.clipdrop.service import ClipDropService
from modules.deaddrop.router import router as deaddrop_router
from modules.deaddrop.service import DeadDropService
from modules.devbridge.router import router as devbridge_router
from modules.devbridge.service import DevBridgeService
from modules.docforge.router import router as docforge_router
from modules.docforge.worker import DocForgeWorker
from modules.home_vault.admin_server import HomeVaultAdminRunner
from modules.home_vault.magic_watcher import MagicFolderWatcher
from modules.home_vault.router import router as home_vault_router
from modules.home_vault.service import HomeVaultService
from modules.lan_radar.router import router as lan_radar_router
from modules.lan_radar.service import LanRadarService
from modules.netlens.router import router as netlens_router
from modules.netlens.service import NetLensService
from modules.pinghub.router import router as pinghub_router
from modules.pinghub.service import PingHubService
from modules.vaultdesk.router import router as vaultdesk_router
from modules.vaultdesk.service import VaultDeskService
from modules.vault_tunnel.router import router as vault_tunnel_router
from modules.vault_tunnel.service import VaultTunnelService
from modules.vaultgate.router import router as vaultgate_router
from modules.vaultgate.service import VaultGateService
from modules.watchdog.router import router as watchdog_router
from modules.watchdog.service import WatchdogService
from routers import memory, omnibar, public_airlock, spine

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}


def create_app(config: VaultOSConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    db = DatabaseManager(cfg.database_path)
    whois_resolver = TailscaleWhoIsResolver(cfg)
    hindsight = HindsightClient(cfg.memory.hindsight_url, cfg.memory.hindsight_bank_id, db)
    memory_router = MemoryRouter(cfg, db, hindsight)
    event_bus = EventBus(db, memory_router)
    notifier = NotifierService(cfg, event_bus)
    backup_daemon = BackupDaemon(cfg, db, event_bus)

    docforge_worker = DocForgeWorker(cfg, db, memory_router, event_bus)
    home_vault = HomeVaultService(cfg, db, event_bus)
    home_vault_admin_runner = HomeVaultAdminRunner(cfg, home_vault, event_bus)
    magic_watcher = MagicFolderWatcher(cfg, memory_router, event_bus)
    vaultgate = VaultGateService(cfg, db, event_bus)
    clipdrop = ClipDropService(cfg, db, event_bus, vaultgate)

    deaddrop = DeadDropService(cfg, db, event_bus)
    watchdog = WatchdogService(cfg, db, event_bus, docforge_worker, deaddrop=deaddrop, hindsight=hindsight)
    lan_radar = LanRadarService(cfg, db, event_bus, backup_daemon=backup_daemon)
    pinghub = PingHubService(ttl_seconds=60)
    devbridge = DevBridgeService(cfg, memory_router, event_bus, deaddrop)
    netlens = NetLensService(cfg, db, event_bus)
    vault_tunnel = VaultTunnelService(cfg, db, memory_router, event_bus, netlens)
    vaultdesk = VaultDeskService(cfg, db, event_bus, lan_radar=lan_radar, home_vault=home_vault)

    async def _on_system_event(event: SystemEvent) -> None:
        if event.source_module == "clipdrop" and event.event_type == "CLIP_CREATED":
            payload = event.payload or {}
            if not payload.get("auto_pipeline"):
                return
            clip_id = str(payload.get("clip_id") or "")
            clip_type = str(payload.get("clip_type") or "").upper()
            storage_path = str(payload.get("storage_path") or "")
            url = str(payload.get("url") or "")
            if clip_type in {"IMAGE", "FILE"} and storage_path and Path(storage_path).suffix.lower() in _IMAGE_EXTS:
                await docforge_worker.enqueue_job(
                    "OCR_EXTRACT",
                    {"source_path": storage_path, "clip_id": clip_id, "auto_receipt_check": True},
                    priority="INTERACTIVE",
                )
            elif clip_type == "URL" and url:
                await docforge_worker.enqueue_job(
                    "LINKROT_ARCHIVE",
                    {"url": url, "clip_id": clip_id},
                    priority="BATCH_HEAVY",
                )

    event_bus.subscribe(_on_system_event)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        psutil.cpu_percent(interval=None)
        cfg.ensure_directories()
        await db.initialize()

        today_rel = f"00_Daily/{today_ist_str()}.md"
        today_path = cfg.obsidian_vault_path / today_rel
        if not today_path.exists():
            await memory_router.append_daily_digest(
                heading="Spine Boot Log",
                line="VaultOS v1.0.0 initialized (All 12 modules live: VaultDesk, NetLens, VaultTunnel, Hindsight + Phases 1-3).",
                source_module="spine_lifecycle",
                tailscale_device="vaultos-server",
                retain_in_hindsight=True,
            )

        await memory_router.reindex_obsidian_vault()
        await netlens.initialize()
        hindsight.start_worker()
        docforge_worker.start()
        magic_watcher.start()
        clipdrop.start_sweeper()
        vaultgate.start_sweeper()
        watchdog.start()
        lan_radar.start()
        if cfg.home_vault_admin.enabled and not os.environ.get("PYTEST_CURRENT_TEST"):
            await home_vault_admin_runner.start()

        await event_bus.emit(
            SystemEvent(
                source_module="spine_lifecycle",
                event_type="SPINE_BOOTED",
                severity="INFO",
                payload={
                    "message": "VaultOS v1.0.0 server started (All 12 modules MOD-01 through MOD-12 active).",
                    "vault_path": str(cfg.obsidian_vault_path),
                },
            )
        )
        try:
            yield
        finally:
            await home_vault_admin_runner.stop()
            await clipdrop.stop_sweeper()
            await hindsight.stop_worker()
            await netlens.stop()
            await docforge_worker.stop()
            await magic_watcher.stop()
            await vaultgate.stop_sweeper()
            await watchdog.stop()
            await lan_radar.stop()
            await vaultdesk.stop_all()
            deaddrop.lock(reason="server_shutdown")

    app = FastAPI(
        title="VaultOS (TailCore)",
        version="1.0.0",
        description="Personal Server OS Modular Monolith (All 12 Modules Live)",
        lifespan=lifespan,
    )

    app.state.config = cfg
    app.state.db = db
    app.state.whois_resolver = whois_resolver
    app.state.hindsight = hindsight
    app.state.memory_router = memory_router
    app.state.event_bus = event_bus
    app.state.notifier = notifier
    app.state.backup_daemon = backup_daemon
    app.state.docforge_worker = docforge_worker
    app.state.home_vault = home_vault
    app.state.magic_watcher = magic_watcher
    app.state.vaultgate = vaultgate
    app.state.clipdrop = clipdrop
    app.state.deaddrop = deaddrop
    app.state.watchdog = watchdog
    app.state.lan_radar = lan_radar
    app.state.pinghub = pinghub
    app.state.devbridge = devbridge
    app.state.netlens = netlens
    app.state.vault_tunnel = vault_tunnel
    app.state.vaultdesk = vaultdesk

    app.add_middleware(TailscaleWhoIsMiddleware, config=cfg, db=db, resolver=whois_resolver)

    # Register API and Public Airlock routers BEFORE static SPA fallback
    app.include_router(spine.router)
    app.include_router(memory.router)
    app.include_router(omnibar.router)
    app.include_router(home_vault_router)
    app.include_router(clipdrop_router)
    app.include_router(docforge_router)
    app.include_router(vaultgate_router)
    app.include_router(watchdog_router)
    app.include_router(lan_radar_router)
    app.include_router(deaddrop_router)
    app.include_router(pinghub_router)
    app.include_router(devbridge_router)
    app.include_router(netlens_router)
    app.include_router(vault_tunnel_router)
    app.include_router(vaultdesk_router)
    app.include_router(public_airlock.router)

    @app.api_route("/admin", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    @app.api_route("/admin/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    @app.api_route("/admin-api", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    @app.api_route("/admin-api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def block_admin_routes_on_main_port(rest: str = ""):
        raise HTTPException(status_code=404, detail="HomeVault Admin runs exclusively on localhost.")

    @app.post("/share", include_in_schema=False)
    async def pwa_share_target(
        title: str | None = Form(default=None),
        text: str | None = Form(default=None),
        url: str | None = Form(default=None),
        image: UploadFile | None = File(default=None),
        file: UploadFile | None = File(default=None),
        identity: Identity = Depends(require_tailnet),
    ):
        upload = image or file
        file_bytes: bytes | None = None
        filename: str | None = None
        content_type: str | None = None
        if upload is not None:
            raw = await upload.read(10 * 1024 * 1024 + 1)
            if len(raw) > 10 * 1024 * 1024:
                return RedirectResponse(url="/clipdrop?shared=error", status_code=303)
            if raw:
                file_bytes = raw
                filename = upload.filename
                content_type = upload.content_type
        try:
            await clipdrop.ingest_pwa_share(
                title=title,
                text=text,
                url=url,
                file_bytes=file_bytes,
                filename=filename,
                content_type=content_type,
                source_node=identity.node_id,
            )
            return RedirectResponse(url="/clipdrop?shared=1", status_code=303)
        except Exception:
            return RedirectResponse(url="/clipdrop?shared=error", status_code=303)

    dist_dir = cfg.frontend_dist_path
    assets_dir = dist_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api" or full_path.startswith("public/s"):
            raise HTTPException(status_code=404, detail="Endpoint not found.")

        if not dist_dir.exists():
            raise HTTPException(
                status_code=503,
                detail="Frontend bundle not built yet. Run 'npm run build' in frontend/.",
            )

        candidate = (dist_dir / full_path).resolve()
        if full_path and candidate.is_relative_to(dist_dir.resolve()) and candidate.is_file():
            return FileResponse(str(candidate))

        index_html = dist_dir / "index.html"
        if index_html.exists():
            return FileResponse(str(index_html))
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")

    return app


app = create_app()
