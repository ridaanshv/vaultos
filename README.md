# VaultOS (TailCore)

VaultOS is a modular monolith Personal Server OS designed to run on a Windows 11 home server over a private Tailscale Tailnet, with scoped external sharing via Tailscale Funnel (`/public/s/*`).

## 1-Click Windows Install (No Git or Node.js Required)

### Option A: One-Line PowerShell Installer
Open PowerShell on Windows 10/11 and run:
```powershell
irm https://raw.githubusercontent.com/ridaanshv/vaultos/main/install.ps1 | iex
```
This downloads the pre-built release, auto-installs `uv` (Python manager) if needed, creates a **VaultOS** Desktop shortcut, and opens `http://127.0.0.1:8480` in your browser.

### Option B: Download & Double-Click
1. Download **`VaultOS-Windows.zip`** from the [Latest GitHub Release](https://github.com/ridaanshv/vaultos/releases/latest).
2. Extract the ZIP folder and double-click **`Start-VaultOS.bat`**.
3. Open **http://127.0.0.1:8480** for VaultOS (and **http://127.0.0.1:8481** on the host PC to add shared folders to Home Vault).

---

## Current Implementation: Phase 1 (The Spine & 3-Tier Memory Foundation)
- **SPINE-01 (`backend/core/tailscale_auth.py`):** Tailscale `WhoIs` identity middleware (native Windows 11 `tailscale` CLI lookup + Linux Unix socket fallback), `ADMIN` vs `MEMBER` role enforcement, and a hard `PUBLIC_FUNNEL` path jail returning `403 Forbidden` for any Funnel request outside `/public/s/*`.
- **SPINE-02 (`frontend/src/components/omnibar/OmnibarDialog.tsx`):** Unified `Ctrl+K` Omnibar with instant SQLite FTS5 search, `?` Hindsight recall with transparent offline fallback, and `/` slash commands.
- **SPINE-03 (`backend/core/event_bus.py`):** Typed async `EventBus` persisting to SQLite `system_events`, exposing the 5 canonical cross-module pipeline definitions, and routing `WARN`/`CRITICAL` anomalies into `00_Daily/YYYY-MM-DD.md`.
- **MEM-CORE (`backend/core/memory_router.py` & `hindsight_client.py`):** 3-tier memory router across SQLite WAL + FTS5 (all 12 Section 7 tables initialized), Obsidian Markdown notes with YAML frontmatter in `./vault_data/storage/ObsidianVault/`, and Hindsight client with automatic SQLite offline queueing (`hindsight_sync_queue`). Strictly blocks `deaddrop` and `pinghub` secrets from leaving Tier 1.

## Quick Start (Windows 11)

### 1. Build the Frontend PWA
```powershell
cd frontend
npm install
npm run build
```

### 2. Run Backend Tests
```powershell
cd backend
# If running from a Windows SMB/network drive (e.g. V:), keep the venv on a local disk:
# $env:UV_PROJECT_ENVIRONMENT = "$env:LOCALAPPDATA\vaultos-venv"
uv sync --extra dev
uv run pytest -v
```

### 3. Start VaultOS (API + Built PWA on Port 8480)
```powershell
cd backend
uv run uvicorn main:app --host 127.0.0.1 --port 8480
```
Open `http://127.0.0.1:8480` in your browser (or bind to your Tailscale IP from `config/vaultos.yaml`).

### 4. Optional Tier 3 Hindsight Sidecar
```powershell
docker compose --profile hindsight up -d
```
When Hindsight is stopped, VaultOS queues memory items in SQLite `hindsight_sync_queue` and falls back cleanly to SQLite FTS5 search.
