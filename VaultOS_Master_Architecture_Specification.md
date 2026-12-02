# VaultOS (TailCore): Master System Architecture, Engineering Specification & Antigravity Build Blueprint

**Project Codename:** `VaultOS` / `TailCore`

**Deployment Target:** Secondary Home Server PC (Accessible across a private Tailscale Mesh / Tailnet, with scoped on-demand external ingress via **VaultGate / Tailscale Funnel**)

**Client Targets:** Primary Desktop PC, Secondary Server PC, Android Mobile Devices (PWA + Background Webhook Relay), Family/Guest Tailnet Nodes, and Scoped External Share Recipients

**AI Development Environment:** Google Antigravity (Multi-PC synchronized workspace)

## 1. Executive Summary & Architectural Philosophy

**VaultOS (`TailCore`)** consolidates and evolves two existing standalone home server applications—**Home Vault** (personal cloud file storage) and **ClipDrop** (instant cross-device link, text, screenshot, and file sharing)—into a unified, modular **Personal Server Operating System**. Rather than running a fragmented collection of disconnected web apps across random ports, VaultOS operates as a **Modular Monolith** serving a single unified Progressive Web App (PWA) dashboard, a shared event bus, a background worker queue, and a **3-Tier Shared Memory Architecture**.

### 1.1 Core Design Principles for Google Antigravity

When generating code, refactoring modules, or iterating on features in Google Antigravity, the agent must enforce five foundational rules:

1. **Tailnet-First Security with Scoped Ephemeral Funneling (`VaultGate`):** The core VaultOS administration dashboard, database, and internal APIs bind strictly to the server PC's Tailscale interface (`100.x.y.z`) and localhost (`127.0.0.1`). When external sharing with non-Tailscale users is required, **VaultGate (`MOD-11`)** exposes *only* an isolated, read-only `/public/s/<token>` sub-path via **Tailscale Funnel** with mandatory TTL expiration, optional PIN protection, download count caps, and automatic Funnel teardown once the last link expires.

2. **Zero-Login Identity via Tailscale `WhoIs`:** For all Tailnet traffic, authentication is handled automatically at the middleware layer by querying the local `tailscaled` Unix socket (`/var/run/tailscale/tailscaled.sock` or local API port) to resolve the connecting client's Tailscale IP, node hostname, and user profile—while explicitly rejecting any request arriving bearing the `Tailscale-Funnel-Request: ?1` header on non-`/public/s/*` routes.

3. **Power & Hardware Awareness:** Because the server runs on a repurposed home PC, background compute tasks (OCR, PDF rendering, Whisper audio transcription, vector indexing, and workspace backups) are governed by live hardware telemetry from the **Watchdog** module. If home mains power fails (running on UPS/laptop battery) or CPU temperature exceeds thresholds, heavy worker queues pause automatically.

4. **3-Tier "Write-Once" Shared Memory:** Data is strictly segregated by velocity, privacy, and consumption model across **SQLite (WAL + FTS5)** for structured machine state and encrypted secrets, an **Obsidian-compatible Markdown Vault** on Home Vault for human-readable knowledge, and self-hosted [**Hindsight**](https://github.com/vectorize-io/hindsight) for cross-session AI agent recall and temporal/entity graph reasoning.

5. **Cryptographic Isolation for Secrets:** Credentials, `.env` files, and recovery keys stored in the **Dead-Drop Encrypted Secret Vault** are encrypted at rest using `AES-256-GCM` and are strictly blocked from ever entering the Obsidian Markdown folder, the Hindsight AI memory bank, any LLM context window, or any **VaultGate** Funnel share link.

## 2. Complete System Inventory: The Spine, Shared Memory & 11 Modules

| Layer / Module ID | Name | Primary Responsibility | Primary Storage Tier | 
| ----- | ----- | ----- | ----- | 
| **SPINE-01** | **Tailscale `WhoIs` Identity & Role Guard** | Inspects every incoming HTTP/WebSocket request via local `tailscaled` API; assigns `ADMIN` (owner PCs + owner Android phone), `MEMBER` (family/guest Tailnet devices), or `PUBLIC_FUNNEL` (strictly jailed to `/public/s/*`) roles automatically. | In-Memory Cache + SQLite `tailnet_devices` | 
| **SPINE-02** | **Unified Command Palette (`Ctrl+K` Omnibar)** | Global floating keyboard/mobile bar providing instant search across SQLite, Obsidian `.md` notes, and Hindsight memory, plus direct slash-command execution (`/pdf`, `/secret`, `/wake`, `/dns`, `/tunnel`, `/share`). | Queries SQLite FTS5 + Obsidian + Hindsight | 
| **SPINE-03** | **Cross-Module Event Rules Engine** | Internal pub/sub event bus (`EventBus`) allowing modules to trigger automated pipelines across other modules without tight coupling. | SQLite `automation_rules` & `system_events` | 
| **SPINE-04** | **Offline Push & Two-Way Alert Bridge** | Self-hosted `ntfy` / WebPush / Telegram webhook engine delivering actionable mobile alerts when power drops, unknown LAN devices appear, Funnel links are accessed, or heavy jobs finish. | SQLite `notifications` | 
| **SPINE-05** | **Automated Off-Box 3-2-1 Cold Backup** | Nightly snapshot daemon that packs SQLite WAL databases, Dead-Drop ciphertext, and the Obsidian vault into an `age`-encrypted or `restic` repository and syncs to the Main PC when awake. | Home Vault + Main PC Mirror | 
| **MEM-CORE** | **3-Tier Shared Memory Router** | Coordinates structured telemetry in SQLite, human-readable Markdown notes with YAML frontmatter in the Obsidian folder, and vector/graph retention in self-hosted [Hindsight](https://hindsight.vectorize.io/). | SQLite + Obsidian `.md` + Hindsight PGVector | 
| **MOD-01** | **Home Vault (v2 Core Storage)** | High-speed personal cloud drive with directory browsing, chunked resumable uploads, media streaming, **Virtual Magic Folders**, and automated deduplication. | Filesystem (`/vault/storage`) + SQLite `vault_files` | 
| **MOD-02** | **ClipDrop (v2 Instant Payload Hub)** | Cross-device dropzone for links, text, screenshots, and files upgraded with a **30-Day Clipboard Time Machine**, **QR-Code Walk-Up Handoff**, **Audio Voice-Memo Inbox**, and inline DocForge + VaultGate action buttons. | Filesystem (`/vault/clipdrop`) + SQLite `clips` + Obsidian | 
| **MOD-03** | **DocForge (Document, Image & Media Workstation)** | Asynchronous worker suite for PDF merge/split/compress, local OCR, background removal (`rembg`), EXIF stripping, **SnapReceipt Expense Ledger**, **LinkRot Time Capsule**, and **Smart Lecture Condenser**. | Filesystem + SQLite `docforge_jobs` & `expenses_ledger` + Obsidian + Hindsight | 
| **MOD-04** | **NetLens (Tailscale DNS Sinkhole & Traffic Analytics)** | Acts as the Tailnet DNS nameserver (`:53`), blocking ad/tracker domains across all devices (even on cellular data), providing live query analytics and a **Focus-Mode Network Shield**. | SQLite `netlens_queries` & `netlens_custom_rules` | 
| **MOD-05** | **Watchdog (Hardware, Power, ISP & Terminal Blackbox)** | Monitors mains power/UPS battery state, CPU/disk temperatures, SMART disk health (`smartctl`), and ISP latency; throttles background workers during outages and provides an embedded `xterm.js` web terminal. | SQLite `watchdog_metrics` + Daily Obsidian Digest | 
| **MOD-06** | **LAN Device Radar ("Who's Home" & Main PC Power Deck)** | Periodically scans the local home subnet (`ARP` / `mDNS`) to detect online family phones and IoT devices, alerts on unknown MAC addresses, and provides **Wake-on-LAN (WoL)** + remote sleep for the Main PC. | SQLite `lan_devices` & `presence_logs` | 
| **MOD-07** | **Dead-Drop Encrypted Secret Vault** | Zero-knowledge encrypted store for API keys, `.env` files, SSH keys, Wi-Fi QR codes, and recovery phrases, accessible via the dashboard or a 1-line CLI pull tool on authorized Admin PCs. | SQLite `deaddrop_secrets` (`AES-256-GCM` ciphertext only) | 
| **MOD-08** | **VaultTunnel (Sandboxed Remote Web Browser Tab)** | Runs an isolated, ephemeral server-side browser container streamed to the dashboard over WebSockets/WebRTC so untrusted links or restricted networks can be browsed safely via the home IP and NetLens DNS. | Ephemeral Container RAM + Optional Obsidian Clipper | 
| **MOD-09** | **DevBridge (Two-PC Workspace & Antigravity Sync)** | Keeps coding workspaces, Antigravity project contexts, dotfiles, and local Git mirrors synchronized between the Main PC and Secondary PC using the server as an always-on central hub. | `/vault/devbridge` Bare Git / Syncthing + Dead-Drop `.env` injection | 
| **MOD-10** | **PingHub (Android Notification & OTP Relay)** | Receives incoming verification OTPs and critical notifications from the owner's Android phone over Tailscale and pops them up as a one-click copy toast on active PCs with a 60-second auto-expiry. | In-Memory Ephemeral Store (60s TTL) + WebSockets | 
| **MOD-11** | **VaultGate (Tailscale Funnel Ephemeral Share Proxy)** | Generates temporary, self-destructing public HTTPS links (`https://<node>.<tailnet>.ts.net/public/s/<token>`) for specific Home Vault files, ClipDrop items, or DocForge PDFs—protected by TTL, max-download caps, optional PINs, and auto-shutdown of the Funnel listener when zero shares are active. | SQLite `vaultgate_shares` & `vaultgate_access_logs` | 

## 3. Recommended Tech Stack & Runtime Environment

To maximize reliability on a secondary home server PC while keeping RAM overhead low and iteration speed fast inside Google Antigravity, VaultOS uses a unified stack:

* **Backend Framework (The Spine & API Router):** **Python 3.12+ with FastAPI** (using `uv` for fast package management, `uvicorn` ASGI server, and native `asyncio` background tasks) **OR** **Node.js (v22 LTS) with Fastify** and TypeScript. *(Note: Python FastAPI is recommended as the primary backend because **DocForge** relies heavily on Python-native libraries like `pypdf`, `rembg`, `faster-whisper`, and `PaddleOCR`/`pytesseract`, eliminating cross-language IPC overhead).*

* **Frontend Dashboard (PWA):** **Next.js (App Router, Static Export or Node Server)** or **Vite + React 19 + TypeScript**, styled with **Tailwind CSS**, **Radix UI / shadcn/ui** primitives, **Lucide Icons**, **cmdk** (for the `Ctrl+K` Omnibar), **xterm.js** (for Watchdog web terminal), and **Recharts / uPlot** (for high-frequency NetLens & Watchdog timelines).

* **Primary Structured Database:** **SQLite 3.45+** configured in **WAL (Write-Ahead Logging)** mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;`) with the **FTS5** extension enabled for sub-millisecond full-text search.

* **Background Task & Job Queue:** SQLite-backed asynchronous worker pool (custom Python `asyncio` queue backed by a `docforge_jobs` table, or `Huey` / `ARQ`) with priority levels (`CRITICAL`, `INTERACTIVE`, `BATCH_HEAVY`) that consults **Watchdog** power/thermal state before picking up `BATCH_HEAVY` jobs.

* **DNS Engine (NetLens):** Embedded Python `dnslib` asynchronous DNS proxy server or managed **CoreDNS / AdGuard Home** binary controlled and queried via local REST/socket API on port `53` bound to the Tailscale interface IP.

* **Tailscale Serve & Funnel Controller (`MOD-11`):** Programmatic wrapper around the local `tailscaled` Serve/Funnel API (`tailscale funnel --bg --set-path=/public/s http://127.0.0.1:8480/public/s`) so the public internet can *only* ever reach the `/public/s` path prefix and never the root dashboard `/` or `/api/*`.

* **Shared Knowledge & AI Memory Stack:**

  * **Human Layer:** Plain Markdown (`.md`) files with standardized YAML frontmatter stored in `/vault/storage/ObsidianVault/`, compatible with the native Obsidian desktop and Android apps ([Vault Cortex MCP Pattern](https://forum.obsidian.md/t/vault-cortex-an-open-source-mcp-server-that-gives-ai-tools-read-and-write-access-to-your-obsidian-vault-from-any-device-without-obsidian-running/117995)).

  * **Agentic Layer:** Self-hosted [**Hindsight**](https://github.com/vectorize-io/hindsight) running in Docker (backed by PostgreSQL 14+ with `pgvector`) connected to the Obsidian folder and the VaultOS Memory Router ([Hindsight Installation Guide](https://hindsight.vectorize.io/developer/installation)).

## 4. Deep-Dive Specification: The 3-Tier Shared Memory Architecture

A core requirement of VaultOS is that all modules share a unified memory system without polluting human notes with raw machine spam or exposing sensitive secrets to AI models.

### 4.1 Tier Segregation Rules (The Memory Router Contract)

Every piece of data generated inside VaultOS is routed by the **Memory Router (`core/memory_router.py`)** into one or more of the three tiers according to strict deterministic rules:

| Data Category | Tier 1: SQLite (WAL + FTS5) | Tier 2: Obsidian Vault (`.md` Files) | Tier 3: Hindsight Memory Bank | 
| ----- | ----- | ----- | ----- | 
| **High-Frequency Telemetry** (NetLens DNS logs, Watchdog CPU/Ping/SMART checks, LAN ARP scans) | **YES** (Raw rows + hourly rollups) | **NO** (Never write raw polls to `.md`) | **NO** (Prevents token bloat) | 
| **Significant System Anomalies** (Power outage > 2 min, disk SMART warning, unknown LAN MAC device, VaultGate brute-force PIN attempt) | **YES** (`system_events` table) | **YES** (Appended to `00_Daily/YYYY-MM-DD.md`) | **YES** (`retain_memory` as an episodic event) | 
| **ClipDrop Items** (Saved links, code snippets, text drops, screenshots) | **YES** (Metadata, file path, hash, FTS5 index) | **YES** (If pinned, tagged, or OCR'd into `01_Clips/YYYY-MM/`) | **YES** (Retains summary, URL, entities, and context) | 
| **DocForge Outputs** (OCR text, SnapReceipt invoices, Lecture transcripts, LinkRot articles) | **YES** (Job status, structured expense figures) | **YES** (Full formatted Markdown note with backlinks) | **YES** (Ingests extracted facts & document summary) | 
| **VaultGate Funnel Shares** (Share token, target file, expiry, download audit logs) | **YES** (`vaultgate_shares` & `vaultgate_access_logs`) | **YES** (Optional audit line in `00_Daily/YYYY-MM-DD.md`) | **NO** (No external visitor IPs in AI memory) | 
| **Dead-Drop Encrypted Secrets** (`.env` files, API keys, passwords, recovery phrases) | **YES** (`AES-256-GCM` ciphertext blob only) | **STRICTLY FORBIDDEN** | **STRICTLY FORBIDDEN** | 
| **PingHub Ephemeral OTPs** (6-digit bank/login codes from Android) | **NO** (RAM-only with 60s TTL) | **STRICTLY FORBIDDEN** | **STRICTLY FORBIDDEN** | 

### 4.2 Tier 2 Specification: Obsidian Vault Directory & YAML Frontmatter Schema

The Obsidian Vault lives directly inside Home Vault at `/vault/storage/ObsidianVault/` so it can be synced across PCs and mobile devices via Syncthing, FolderSync, or Home Vault's WebDAV/API while VaultOS reads and writes `.md` files directly on disk even when the Obsidian UI app is closed ([EchoVault Pattern](https://muhammadraza.me/2026/building-local-memory-for-coding-agents/)).

```
/vault/storage/ObsidianVault/
├── 00_Daily/                  # Automated daily digests (Watchdog alerts, ClipDrop summaries, Expense totals, Funnel shares)
│   └── 2026-12-02.md
├── 01_Clips/                  # Markdown notes auto-generated from ClipDrop texts, code snippets, and URLs
├── 02_DocForge_OCR/           # Scanned PDFs, handwritten notes, and image OCR outputs
├── 03_Receipts_Ledger/        # SnapReceipt parsed invoices with structured YAML financial fields
├── 04_Web_Archive/            # LinkRot clean Markdown reader views + links to local SingleFile .html snapshots
├── 05_Lectures_Audio/         # Condensed audio transcripts and voice-memo summaries
└── 06_Projects_DevBridge/     # Antigravity architecture notes, project changelogs, and cross-PC dev logs

```

Every Markdown file written by VaultOS **must** include standardized YAML frontmatter so both Obsidian plugins (like Dataview) and the VaultOS file indexer can parse it deterministically:

```
---
id: "vlt_01JEF9X2K8M4N6P8Q0R2S4T6V8"
title: "UPI Receipt - Electronics Component Order"
source_module: "docforge_snapreceipt"
created_at: "2026-12-02T02:15:00+05:30"
tailscale_device: "ridaansh-android"
tags:
  - vaultos/receipt
  - finance/electronics
amount_inr: 1450.00
merchant: "Robu.in"
attachment_path: "/vault/storage/DocForge/Receipts/2026-12/robu_invoice_1202.pdf"
hindsight_synced: true
---

# UPI Receipt - Electronics Component Order

- **Merchant:** Robu.in
- **Amount:** ₹1,450.00
- **Payment Mode:** UPI (Ref: `633619482019`)
- **Original File:** [[robu_invoice_1202.pdf]]

## Extracted Line Items (OCR)
1. Laser Diode Module 5mW 650nm × 2
2. LM386 Audio Amplifier Board × 1

```

### 4.3 Tier 3 Specification: Self-Hosted Hindsight Integration

[**Hindsight**](https://github.com/vectorize-io/hindsight) provides biomimetic long-term agent memory organized into four logical networks (what the world is, what happened, what was concluded, and evolving mental models) with 4-way parallel retrieval (**Semantic Vector**, **BM25 Keyword**, **Entity/Causal Graph**, and **Temporal Range**) ([Hindsight Documentation](https://hindsight.vectorize.io/)).

1. **Docker Deployment on Server PC:** Run Hindsight locally alongside a PostgreSQL 16 + `pgvector` container bound exclusively to `127.0.0.1:8888` (or the server's Tailscale IP so Google Antigravity on both PCs can connect via MCP) ([Hindsight Self-Hosted Skill](https://github.com/vectorize-io/hindsight/blob/main/skills/hindsight-self-hosted/SKILL.md)).

2. **Three Core Operations Exposed to VaultOS (`core/hindsight_client.py`):**

   * `retain_memory(bank_id="vaultos-main", content=..., context_metadata=...)`: Called asynchronously whenever a new note is written to `01_Clips` through `06_Projects_DevBridge`, or when a major system anomaly is logged.

   * `recall_memory(bank_id="vaultos-main", query=..., time_range=...)`: Called by the `Ctrl+K` Omnibar when the user prefixes a query with `?` (natural language recall) to retrieve raw matching memories across vector, keyword, graph, and temporal indexes ([Hindsight Haystack Integration](https://github.com/deepset-ai/haystack-integrations/blob/main/integrations/hindsight.md)).

   * `reflect_on_memory(bank_id="vaultos-main", query=...)`: Synthesizes a reasoned answer across multiple stored memories and Obsidian citations ([Hindsight Second Brain Guide](https://vectorize.io/articles/hindsight-second-brain-backend)).

3. **Graceful Degradation (Offline Fallback):** If the Hindsight Docker container is stopped (to save RAM or during a power-saving state triggered by Watchdog), the Memory Router queues pending `retain_memory` payloads in SQLite (`hindsight_sync_queue` table) and falls back cleanly to SQLite `FTS5` + Obsidian file search without throwing UI errors.

## 5. Deep-Dive Specification: The System Spine (SPINE-01 to SPINE-05)

### 5.1 SPINE-01: Tailscale `WhoIs` Zero-Login Identity, Funnel Jail & Role Guard

VaultOS eliminates traditional username/password login screens for Tailnet devices by leveraging Tailscale's cryptographic node identity, while strictly jailing external Tailscale Funnel traffic.

* **Dual-Path Ingress Inspection Mechanism:**

  1. **Funnel Header Check (First Line of Defense):** When a request arrives via `tailscaled` reverse proxy from the public internet over Tailscale Funnel, `tailscaled` injects the HTTP header `Tailscale-Funnel-Request: ?1` (alongside `X-Forwarded-For`).

     * If `Tailscale-Funnel-Request` is present: The middleware assigns the role `PUBLIC_FUNNEL` and enforces a **hard path jail**: only `GET /public/s/{token}`, `POST /public/s/{token}/verify-pin`, and `GET /public/s/{token}/download` are permitted. Any attempt to access `/`, `/api/*`, or `/ws/*` over Funnel immediately returns `403 Forbidden` before reaching any router.

  2. **Private Tailnet `WhoIs` Resolution:** If `Tailscale-Funnel-Request` is absent and the peer IP belongs to the Tailscale CGNAT subnet (`100.64.0.0/10` or `fd7a:115c:a1e0::/48`), the middleware checks a 60-second in-memory TTL cache for `remote_addr`.

  3. On cache miss, the middleware makes a local HTTP GET request over `/var/run/tailscale/tailscaled.sock` (`http://local-tailscaled.sock/localapi/v0/whois?addr=<ip>:<port>`) to query `tailscaled`.

  4. The response provides `Node.ComputedName` (e.g., `ridaansh-main-pc`, `ridaansh-android`) and `UserProfile.LoginName` (the authenticated Gmail account).

* **Role Matrix (`config/access_policy.yaml`):**

  * `ADMIN`: Granted when `UserProfile.LoginName` matches the owner's email AND `Node.ComputedName` is in the trusted admin node list. Unlocks all 11 modules, including **Dead-Drop** (still requires master passphrase for decryption), **VaultGate Funnel Creation**, **Watchdog Web Terminal**, **NetLens** rule overrides, and **DevBridge**.

  * `MEMBER` (Family / Secondary Tailnet Devices): Granted to other approved nodes on the Tailnet. Displays a simplified dashboard containing shared **Home Vault** family folders, **ClipDrop** public dropzone, and basic network status, while hiding **Dead-Drop**, **VaultGate Admin**, **Watchdog Terminal**, **DevBridge**, and private **Obsidian** folders.

  * `PUBLIC_FUNNEL` (External Internet Visitors): Strictly locked to the minimal single-file download card at `/public/s/{token}` with rate limiting (`10 req/min` per IP).

### 5.2 SPINE-02: Unified Command Palette (`Ctrl+K` / Mobile Omnibar)

Accessible from any screen via `Ctrl+K` (or `Cmd+K`) on desktop and a persistent top pill on Android PWA.

* **Instant Search Mode (Default Typing):** Queries SQLite `FTS5` (covering filenames, ClipDrop snippets, OCR text, expense merchants, and LAN device names) in `<15ms`. Pressing `Tab` escalates the query to **Hindsight** `recall_memory` / `reflect_on_memory` for semantic and temporal questions (e.g., `?"When did I order the laser diode and how much was it?"`).

* **Slash-Command Execution Mode (`/` prefix):**

  * `/clip <text or url>` — Instantly pushes text or a URL to ClipDrop.

  * `/share <filename or last-clip> [1h|24h] [pin]` — Generates a **VaultGate (`MOD-11`)** public Tailscale Funnel link for the specified file or latest ClipDrop item and copies the public HTTPS URL to your clipboard.

  * `/funnel off` — Emergency kill-switch that immediately revokes all active public share links and disables the Tailscale Funnel listener on the server.

  * `/pdf merge` or `/ocr` — Opens the DocForge quick-drop modal for the selected action.

  * `/secret <key_name>` — Prompts for the Dead-Drop passphrase (if locked) and copies the decrypted secret directly to the clipboard.

  * `/wake main` or `/sleep main` — Sends a Wake-on-LAN Magic Packet or remote suspend signal to the Main PC via LAN Device Radar.

  * `/focus <minutes>` — Activates the NetLens Focus-Mode Network Shield (sinkholing social/video domains across all devices for `<minutes>`).

  * `/tunnel <url>` — Launches `<url>` inside an isolated VaultTunnel remote browser tab.

  * `/status` — Shows a compact inline card of Watchdog CPU temperature, UPS/battery status, disk free space, active Funnel shares, and ISP ping.

### 5.3 SPINE-03: Cross-Module Event Rules Engine

Every module communicates state changes by emitting typed events onto the internal `EventBus`:

```
class SystemEvent(BaseModel):
    event_id: str          # ULID
    timestamp: datetime    # ISO-8601 IST
    source_module: str     # e.g., "clipdrop", "watchdog", "lan_radar", "vaultgate"
    event_type: str        # e.g., "CLIP_CREATED", "POWER_ON_BATTERY", "FUNNEL_LINK_ACCESSED"
    severity: Literal["INFO", "WARN", "CRITICAL"]
    payload: dict[str, Any]

```

**Built-In Default Automation Pipelines (Configurable in UI & SQLite `automation_rules`):**

1. **Smart Screenshot & Receipt Pipeline:**

   * *Trigger:* `clipdrop.CLIP_CREATED` where `mime_type` is `image/*`.

   * *Action 1:* Enqueue `docforge.RUN_OCR` job.

   * *Action 2:* If OCR text matches UPI/Invoice regex (`₹`, `UPI Ref`, `Total`, `GSTIN`, `Invoice`), route to `docforge.PARSE_SNAPRECEIPT`, insert row into `expenses_ledger` table, and create an Obsidian note in `03_Receipts_Ledger/`.

   * *Action 3:* Otherwise, attach extracted OCR text to the ClipDrop item for `FTS5` search and sync to Obsidian `01_Clips/`.

2. **Dead-Link Prevention Pipeline:**

   * *Trigger:* `clipdrop.CLIP_CREATED` where `type == "url"`.

   * *Action:* Enqueue `docforge.ARCHIVE_URL_LINKROT` to save a self-contained HTML snapshot + readable Markdown summary in `04_Web_Archive/` and retain the summary in Hindsight.

3. **Power-Cut Survival Pipeline:**

   * *Trigger:* `watchdog.POWER_STATE_CHANGED` where `on_battery == True` (or home router LAN gateway ping drops while server remains on battery).

   * *Action 1:* Pause all `docforge` and `hindsight` background queues (`BATCH_HEAVY`).

   * *Action 2:* Send high-priority push notification via **SPINE-04** (`"Server running on backup power — heavy queues paused"`).

   * *Action 3:* If battery drops below `20%`, flush SQLite WAL checkpoints (`PRAGMA wal_checkpoint(TRUNCATE);`) and initiate graceful OS shutdown.

4. **Intruder & Presence Pipeline:**

   * *Trigger:* `lan_radar.UNKNOWN_MAC_DETECTED` on home Wi-Fi subnet.

   * *Action:* Log to SQLite, append warning to today's Obsidian daily note, and push interactive alert to owner's Android phone with device MAC, vendor OUI, IP, and a `"Mark as Known"` button.

5. **VaultGate Funnel Audit & Auto-Teardown Pipeline:**

   * *Trigger:* `vaultgate.FUNNEL_DOWNLOAD_COMPLETED` or `vaultgate.SHARE_EXPIRED`.

   * *Action 1:* Send a real-time notification via **SPINE-04** (`"Your shared file 'lab_report.pdf' was downloaded (1/1 remaining) — link auto-closed"`).

   * *Action 2:* Check if `SELECT COUNT(*) FROM vaultgate_shares WHERE is_active = 1` equals `0`. If `0`, automatically execute `tailscale funnel --set-path=/public/s off` so the public Funnel port is closed whenever no files are actively being shared.

### 5.4 SPINE-04: Offline Push & Two-Way Alert Bridge

* **Primary Transport:** Embedded or sidecar **ntfy** server (or WebPush VAPID service worker inside the VaultOS PWA) over Tailscale, plus an optional outbound Telegram Bot webhook for alerts when the phone's Tailscale tunnel is temporarily disconnected.

* **Actionable Notification Payloads:** Notifications include signed callback action tokens so tapping a button on Android executes a safe mutation on the server (e.g., `"Revoke Funnel Link"`, `"Approve Main PC Wake"`, `"Trust LAN Device"`, `"Pause NetLens Focus Mode"`).

### 5.5 SPINE-05: Automated Off-Box "3-2-1" Cold Backup

* **What Gets Backed Up Nightly (03:00 IST):**

  1. Consistent online backup of `vaultos.db` (using SQLite's native `.backup` API so active writes never corrupt the snapshot).

  2. The entire `/vault/storage/ObsidianVault/` directory.

  3. The encrypted Dead-Drop key material and VaultOS configuration files (`/etc/vaultos` or `./config`).

* **Encryption & Sync Flow:**

  1. Compresses and encrypts the snapshot bundle using `age` (with the owner's public key) or `restic`.

  2. Checks **LAN Device Radar** / Tailscale peer status to see if the **Main PC** is online.

  3. If the Main PC is online, pushes the encrypted backup archive to `/VaultOS_Backups/` on the Main PC over Tailscale (`rsync` / SFTP). If the Main PC is asleep, queues the sync for the next time `lan_radar.DEVICE_ONLINE` fires for the Main PC.

## 6. Deep-Dive Module Specifications (MOD-01 to MOD-11)

### 6.1 MOD-01: Home Vault (v2 Core Cloud Storage)

Upgrades your existing Home Vault storage server into the unified file backbone of VaultOS.

* **Core Capabilities:**

  * Fast directory tree browser with grid/list views, breadcrumb navigation, inline media players (video/audio/PDF/Markdown preview), and multi-file drag-and-drop chunked uploads (using `tus` or chunked HTTP Range uploads so multi-gigabyte files never fail mid-transfer over cellular Tailscale).

  * Content-addressable SHA-256 hash tracking in SQLite (`vault_files` table) to detect duplicate uploads across folders and save disk space.

  * Direct **"Share Externally (VaultGate Funnel)"** context-menu action on any file or folder (auto-zips folders before generating the expiring link).

* **Virtual "Magic Folders" Watcher (`watchdog.observers` / `inotify`):**

  * `/vault/storage/Magic/to-pdf/` — Any images (`.jpg`, `.png`, `.webp`) or Office documents dropped here are automatically converted to a clean PDF and placed in `/vault/storage/Magic/ready/`.

  * `/vault/storage/Magic/ocr-notes/` — Any image or scanned PDF dropped here runs through **DocForge** OCR, creating both a searchable PDF and a formatted Markdown file in `ObsidianVault/02_DocForge_OCR/`.

  * `/vault/storage/Magic/compress-media/` — Videos or large image batches dropped here are re-encoded via `ffmpeg` (H.265/AAC) or `libwebp` and output to `/vault/storage/Magic/ready/`.

  * `/vault/storage/Magic/bg-remove/` — Product or project photos dropped here have their background stripped via `rembg` and output as transparent PNGs.

### 6.2 MOD-02: ClipDrop (v2 Instant Cross-Device Payload Hub)

Upgrades your existing ClipDrop app with deep system integration and five power features:

1. **One-Tap Inline DocForge & VaultGate Action Bar:** Every card in the ClipDrop stream renders contextual action pills based on its MIME type:

   * *Image Card:* `[Extract Text (OCR)]` `[Remove BG]` `[Log as Receipt]` `[Convert to PDF]` `[Strip EXIF & Funnel Share]`

   * *URL Card:* `[Archive Snapshot (LinkRot)]` `[Open in VaultTunnel]` `[Download Media]` `[Summarize to Obsidian]`

   * *PDF / File Card:* `[Compress PDF]` `[Split / Merge]` `[OCR & Index]` `[Public Funnel Link (1h)]`

2. **30-Day Clipboard Time Machine:**

   * A lightweight background companion script (50-line Python/PowerShell/Bash tray daemon) on your Main PC and Server PC watches the system clipboard for text/code changes, hashes the content to skip duplicates, skips strings matching password/token heuristics, and pushes them silently to `POST /api/clipdrop/clipboard-history`.

   * Provides a syntax-highlighted, searchable 30-day clipboard timeline across all your devices.

3. **QR-Code Walk-Up Handoff (Dual Mode: Tailnet vs. Public Funnel):**

   * Clicking the QR icon on any ClipDrop item or Home Vault file renders an instant high-contrast QR code:

     * **Mode A (Default - Private Tailnet QR):** Encodes `http://100.x.y.z:8480/c/<clip_id>` for instant transfer to your own Android phone over Tailscale.

     * **Mode B (1-Tap Guest Funnel QR):** Generates a 15-minute, 1-download **VaultGate (`MOD-11`)** Funnel URL (`https://<node>.<tailnet>.ts.net/public/s/<token>`) and encodes it as a QR code on your monitor or phone screen so a classmate, friend, or lab partner standing next to you can scan it with their phone camera and grab the file immediately without needing Tailscale installed.

4. **Audio Voice-Memo Inbox:**

   * A prominent floating microphone button on the mobile ClipDrop UI records voice notes directly in the browser (`MediaRecorder` API, Opus/WebM), uploads the audio to the server PC, triggers **DocForge's** local `faster-whisper` transcription worker, and appends the timestamped text + audio link directly to today's Obsidian note (`00_Daily/YYYY-MM-DD.md`) and `05_Lectures_Audio/`.

### 6.3 MOD-03: DocForge (PDF, Image, Receipt, Web Archive & Audio Workstation)

The heavy-compute engine of VaultOS, running asynchronously on the server PC's CPU/GPU so your phone and primary PC stay cool.

* **Sub-Suite A: PDF & Image Swiss-Army Studio**

  * **PDF Operations (`pypdf` + `qpdf` + `ghostscript` + `pdf2image`):** Visual page-reorder, multi-PDF merge, page range splitting, password removal (when password supplied), and 3-tier Ghostscript compression (`Screen 72dpi`, `eBook 150dpi`, `Printer 300dpi`).

  * **Image Operations (`Pillow` + `rembg` + `piexif`):** Neural background removal (`rembg` with `u2net` or `birefnet-general-lite` ONNX model cached locally), batch format conversion (`HEIC`/`RAW`/`PNG` to `WebP`/`JPG`), and one-tap **Privacy EXIF Stripper** (removes GPS coordinates and camera serials—automatically invoked whenever an image is shared externally via **VaultGate Funnel**).

  * **OCR Engine (`PaddleOCR` or `Tesseract 5`):** Extracts structured text and bounding boxes from screenshots, textbook pages, and lab diagrams.

* **Sub-Suite B: SnapReceipt & Expense Ledger**

  * Parses UPI screenshots (PhonePe, GPay, Paytm), Amazon/Flipkart order screenshots, and paper receipts into structured fields: `date`, `amount_inr`, `merchant`, `category`, `payment_ref`, and `line_items`.

  * Populates a visual monthly spending tracker inside the dashboard and writes a canonical Markdown receipt note into `ObsidianVault/03_Receipts_Ledger/`.

* **Sub-Suite C: LinkRot & Bookmark Time Capsule**

  * When triggered on any URL, runs headless Chromium / `SingleFile` CLI to save a 100% self-contained `.html` file (with all images and CSS inlined) into `/vault/storage/WebArchive/`, extracts clean article prose using `trafilatura` or `readability-lxml`, saves the Markdown copy in `ObsidianVault/04_Web_Archive/`, and indexes the text in SQLite `FTS5` and Hindsight.

* **Sub-Suite D: Smart Media & Lecture Condenser**

  * Accepts long lecture recordings or voice notes, runs `ffmpeg` silence removal (`silenceremove` filter) + dynamic audio normalization (`dynaudnorm`) to cut dead air by 25–40%, transcribes the condensed audio locally using `faster-whisper` (`small` or `medium` int8 model), and outputs a timestamped study guide into `ObsidianVault/05_Lectures_Audio/`.

### 6.4 MOD-04: NetLens (Tailscale DNS Sinkhole & Traffic Analytics)

Turns your server PC into a global privacy shield and network analyzer for every device on your Tailnet—even when your phone is outside the house on 5G or college Wi-Fi.

* **Architecture:**

  * Runs a local DNS resolver/sinkhole bound to `<Server_Tailscale_IP>:53` (and local LAN IP `:53`).

  * Configured in the Tailscale Admin Console under **DNS -> Global Nameservers** (with *"Override local DNS"* enabled), routing all DNS lookups from your phone and PCs through NetLens over the encrypted WireGuard tunnel.

  * Upstream queries forward over **DNS-over-HTTPS (DoH)** or **DNS-over-TLS (DoT)** (Cloudflare `1.1.1.1` / Quad9 `9.9.9.9`) while resolving custom local Tailnet domains (e.g., `vault.tail`, `clip.tail`, `docs.tail`) directly to the server PC.

* **Core Features:**

  * **Live Per-Device Query Stream:** Maps every DNS query (`domain`, `query_type`, `response_code`, `latency_ms`) to the specific Tailscale device name (`ridaansh-android`, `ridaansh-main-pc`) using the client's `100.x.y.z` IP.

  * **Blocklist & Tracker Sinkhole:** Ingests standard hosts/AdGuard blocklists (StevenBlack, OISD, Hagezi) into an in-memory set (`O(1)` lookup in `<0.1ms`), returning `0.0.0.0` or `NXDOMAIN` for ad, telemetry, and malware domains.

  * **Focus-Mode Network Shield (1-Tap Study Mode):** A countdown timer in the UI (or `/focus 90` in the `Ctrl+K` Omnibar) that temporarily loads a custom distraction blocklist (Instagram, YouTube Shorts, Reddit, X, gaming servers) across all your devices and automatically lifts the block when the timer expires.

  * **Correlated Latency Timeline:** Overlays DNS upstream resolution time against **Watchdog's** ISP ping metrics so you can distinguish DNS issues from ISP routing dropouts.

### 6.5 MOD-05: Watchdog (Hardware, Power, ISP & Web Terminal Blackbox)

Provides 24/7 telemetry, power-outage resilience, and direct emergency command access to your server PC.

* **System Probes (10-Second Fast Loop & 5-Minute Deep Loop):**

  * **CPU, RAM & Thermal Probe (`psutil` + `sensors`):** Tracks per-core load, memory pressure, swap usage, and CPU package temperature.

  * **Power & UPS/Battery Probe:** Monitors `/sys/class/power_supply/` (if laptop server or USB-connected UPS via `nut`/`apcupsd`) AND runs a continuous canary ping against your home router's LAN IP (`192.168.1.1`). If the home router disappears or mains AC reports offline, Watchdog enters `POWER_SAVER_LOCKDOWN`.

  * **Disk & SMART Health Probe (`smartctl -j -a`):** Periodically inspects all attached drives hosting **Home Vault** for reallocated sectors, drive temperature, power-on hours, and remaining SSD wear life.

  * **ISP & Tailnet Reachability Probe:** Pings gateway hops and Tailscale DERP relays to log exact timestamps and durations of internet outages.

* **Integrated Browser SSH & Process Deck (`xterm.js` + `pty`):**

  * Admin-only tab rendering a full pseudo-terminal connected via WebSocket to the server shell, plus one-tap cards to restart systemd services, inspect Docker containers (like Hindsight), or kill runaway processes straight from your phone.

### 6.6 MOD-06: LAN Device Radar ("Who's Home" & Main PC Power Deck)

Bridges your encrypted Tailscale overlay network with the physical Layer-2 home Wi-Fi / Ethernet LAN.

* **Subnet Scanner (`arp-scan` / Scapy ARP + `mDNS`/`Avahi` listener):**

  * Every 60 seconds, sweeps the local home subnet (e.g., `192.168.1.0/24`), recording active IP addresses, MAC addresses, manufacturer OUI vendor names, and mDNS hostnames.

  * Compares discovered MACs against SQLite `lan_devices` (`TRUSTED_ADMIN`, `FAMILY_PRESENCE`, `KNOWN_IOT`, `UNKNOWN_UNTRUSTED`).

* **"Who's Home" Presence Timeline:**

  * Tracks when designated family phones connect to or disconnect from home Wi-Fi, providing an at-a-glance presence indicator on the dashboard (and feeding presence state to your planned `HomeTwin 3D` app via WebSocket).

* **Main PC Remote Power Deck (Wake-on-LAN & Sleep):**

  * Stores the MAC address and Tailscale IP of your **Main PC**.

  * Clicking **"Wake Main PC"** dispatches a Layer-2 UDP Magic Packet (`0xFF` × 6 + MAC × 16 on port `9`) onto the local broadcast address, then polls `ICMP` and Tailscale peer status until the Main PC shows `ONLINE` with a live boot timer.

  * Clicking **"Sleep / Suspend Main PC"** invokes a pre-authorized SSH/HTTP command over Tailscale to cleanly suspend the Main PC when you're done working remotely.

### 6.7 MOD-07: Dead-Drop Encrypted Secret Vault

A hardened, zero-knowledge vault for developer secrets, `.env` files, SSH keys, and recovery codes.

* **Cryptographic Architecture:**

  1. **Master Key Derivation:** When you unlock Dead-Drop in a browser session or via the CLI, your Master Passphrase + a server-stored random 32-byte salt are passed through **Argon2id** (`time_cost=3`, `memory_cost=65536`, `parallelism=4`) to derive a 256-bit Key Encryption Key (`KEK`).

  2. **Envelope Encryption (`AES-256-GCM`):** Each secret entry is encrypted with its own unique 96-bit nonce and 256-bit Data Encryption Key (`DEK`), or directly with the derived key + per-record nonce and Additional Authenticated Data (`AAD = secret_id + project_scope`).

  3. **Memory Hygiene:** The derived key resides only in volatile session memory with a configurable auto-lock timer (default: 15 minutes of inactivity) and is wiped immediately on lock or when Watchdog detects a security anomaly.

* **Two-Layer Access Control:**

  * **Layer 1 (Network Identity):** The API route `/api/deaddrop/*` rejects any request where **SPINE-01** (`Tailscale WhoIs`) does not resolve to an explicit `ADMIN` device (and is completely unreachable via **VaultGate Funnel**).

  * **Layer 2 (Cryptographic Unlock):** Requires the Argon2id master passphrase to decrypt payloads.

* **Developer CLI Helper (`vlt secret pull`):**

  * A lightweight CLI script on your Main PC and Secondary PC that fetches the `.env` template for your current project over Tailscale (`vlt secret pull --project hometwin3d > .env`), ensuring your two PCs always share identical environment variables without ever committing secrets to Git.

### 6.8 MOD-08: VaultTunnel (Sandboxed Remote Web Browser Tab)

Lets you open untrusted URLs, test web apps from your home residential IP, or browse cleanly from restricted networks straight inside the VaultOS UI.

* **How It Works:**

  * Uses a containerized headless Chromium/Firefox instance (via **Neko / WebRTC** or **KasmVNC / Playwright screencast** over WebSockets) running in an unprivileged Docker container (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--shm-size=1g`, ephemeral tmpfs profile).

  * Its DNS is hardwired to **NetLens** (`MOD-04`) so ads, trackers, and malicious domains are sinkholed at the network level.

* **Workflow Integrations:**

  * Clicking **"Open in VaultTunnel"** on any link in **ClipDrop** spins up (or wakes) the browser container and navigates to that URL.

  * Includes a **"Clip Page to Obsidian"** button in the tunnel toolbar that sends the current DOM directly to **DocForge LinkRot** (`MOD-03`) to save an offline Markdown + HTML archive, and a **"Download to Home Vault"** handler that intercepts browser file downloads and places them straight into `/vault/storage/Downloads/` after verifying file extensions.

### 6.9 MOD-09: DevBridge (Two-PC Workspace & Antigravity Sync Daemon)

Purpose-built to solve multi-PC development drift when working across your Main PC and Secondary PC with Google Antigravity.

* **3-Part Sync Engine:**

  1. **Bare Git Mirror & Auto-Snapshot Relay (`/vault/devbridge/repos/`):** Hosts private bare Git repositories on the server PC. A tiny daemon on both PCs pushes work-in-progress snapshots to a `wip/<hostname>` branch on file save or session exit, allowing you to switch PCs and run `vlt dev sync` to pull your exact working tree in seconds.

  2. **Antigravity Context & Prompt Sync (`/vault/devbridge/antigravity/`):** Synchronizes your project specification markdown files, custom skills, MCP configurations, and workspace rules across both PCs using real-time bidirectional file syncing (managed Syncthing instance or WebSocket file delta sync) with conflict protection.

  3. **Live `.env` Binding with Dead-Drop:** Maps each workspace repository in DevBridge to a `project_scope` in **Dead-Drop (`MOD-07`)**, automatically injecting or updating `.env.local` files when you pull a workspace onto either PC.

### 6.10 MOD-10: PingHub (Android Notification & OTP Relay)

Bridges your Android phone's notification stream to your desktop screens over Tailscale.

* **Android Side:** Uses a lightweight webhook forwarder (Tasker, MacroDroid, Notification Forwarder, or a minimal custom Android companion service inside the PWA/WebAPK) that filters incoming notifications for OTP keywords (`OTP`, `verification code`, `passcode`, `delivery pin`, bank sender IDs) and sends an HTTP POST to `http://<Server_Tailscale_IP>:8480/api/pinghub/ingest`.

* **Server Side:**

  * Parses the notification text with regex (`\b\d{4,8}\b`) to extract the exact numeric/alphanumeric OTP code, sender app, and summary.

  * Holds the payload **purely in RAM** (never written to SQLite, Obsidian, or Hindsight) with a strict **60-second TTL**.

  * Broadcasts a Server-Sent Event (SSE) / WebSocket event `pinghub.OTP_RECEIVED` to all currently open `ADMIN` desktop browser tabs or desktop tray widgets, displaying a floating toast with a one-click **"Copy OTP"** button (or auto-copying to the desktop clipboard via the ClipDrop tray script).

### 6.11 MOD-11: VaultGate (Tailscale Funnel Ephemeral External Share Proxy)

Provides a secure, self-destructing airlock for sharing specific files from **Home Vault**, **ClipDrop**, or **DocForge** with people outside your Tailnet (classmates, professors, friends) without exposing the rest of VaultOS.

* **Scoped Path-Only Tailscale Funnel Architecture:**

  * VaultGate never exposes the root `/` of VaultOS to Tailscale Funnel. Instead, it configures `tailscaled` to mount Funnel **exclusively** on the `/public/s` sub-path:

    ```
    tailscale funnel --bg --set-path=/public/s http://127.0.0.1:8480/public/s
    
    ```

  * Consequently, any external visitor requesting `https://<server-name>.<tailnet>.ts.net/` receives a `404` from Tailscale's edge, while `https://<server-name>.<tailnet>.ts.net/public/s/<256-bit-random-token>` routes cleanly to the VaultGate controller.

* **Dynamic Funnel Lifecycle ("Zero-Standing-Exposure" Policy):**

  * By default, when `active_shares == 0`, the Tailscale Funnel listener is **completely turned off**.

  * The moment an `ADMIN` creates a share link, VaultGate enables the `/public/s` Funnel mount.

  * A background sweep task checks `vaultgate_shares` every 60 seconds (and immediately after every download). As soon as the last active share expires or hits its `max_downloads` limit, VaultGate runs `tailscale funnel --set-path=/public/s off`, returning the server to 100% private Tailnet-only mode.

* **Security & Privacy Controls per Link:**

  1. **Cryptographic Token:** 22-character URL-safe Base62 token (`128+ bits` of entropy).

  2. **Mandatory Expiration (TTL):** Presets for `15 Minutes` (Walk-up QR handoff), `1 Hour`, `24 Hours`, or `7 Days` (no infinite public links allowed).

  3. **Download Burn-Limit (`max_downloads`):** Can be set to `1` (self-destructs immediately after the recipient finishes downloading) or `N` downloads.

  4. **Optional PIN Lock:** Bcrypt/Argon2-hashed 4–6 digit PIN code with strict brute-force lockout (3 failed PIN attempts permanently revokes the share token and alerts the owner via **SPINE-04**).

  5. **Automatic Privacy Scrubbing:** When creating a share link for an image (`JPG`/`PNG`/`WebP`), VaultGate automatically runs **DocForge's EXIF Stripper** on a temporary copy so your home GPS coordinates are never leaked to external recipients.

  6. **Two-Way Reverse DropBox Mode (Optional):** An `ADMIN` can generate a *"Request File Upload"* Funnel link (`share_mode = 'UPLOAD_DROPBOX'`) with a strict file-size cap (e.g., `100 MB`), allowing a classmate to upload a project file through the clean `/public/s/<token>` web card directly into a quarantined `/vault/storage/FunnelInbox/` folder.

## 7. Complete SQLite Database Schema (`vaultos.db`)

Antigravity should initialize the SQLite database using the following DDL schema (with `PRAGMA journal_mode=WAL;` and `PRAGMA foreign_keys=ON;`):

```
-- ============================================================================
-- VaultOS (TailCore) Master SQLite Schema (WAL Mode + FTS5)
-- ============================================================================
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

-- 1. SPINE-01: Tailscale Authenticated Devices & Role Mapping
CREATE TABLE IF NOT EXISTS tailnet_devices (
    node_id TEXT PRIMARY KEY,
    tailscale_ip TEXT NOT NULL UNIQUE,
    hostname TEXT NOT NULL,
    user_login TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('ADMIN', 'MEMBER', 'BLOCKED')) DEFAULT 'MEMBER',
    last_seen_at TEXT NOT NULL,
    user_agent TEXT,
    is_online INTEGER NOT NULL DEFAULT 1
);

-- 2. MOD-01: Home Vault File Index & Content Deduplication
CREATE TABLE IF NOT EXISTS vault_files (
    file_id TEXT PRIMARY KEY,               -- ULID
    relative_path TEXT NOT NULL UNIQUE,     -- e.g., "Documents/report.pdf"
    filename TEXT NOT NULL,
    extension TEXT,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256_hash TEXT NOT NULL,
    is_magic_output INTEGER NOT NULL DEFAULT 0,
    uploaded_by_node TEXT REFERENCES tailnet_devices(node_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vault_files_sha256 ON vault_files(sha256_hash);
CREATE INDEX IF NOT EXISTS idx_vault_files_path ON vault_files(relative_path);

-- 3. MOD-02: ClipDrop Stream & 30-Day Clipboard Time Machine
CREATE TABLE IF NOT EXISTS clips (
    clip_id TEXT PRIMARY KEY,               -- ULID
    clip_type TEXT NOT NULL CHECK (clip_type IN ('TEXT', 'CODE', 'URL', 'IMAGE', 'FILE', 'AUDIO')),
    title TEXT,
    text_content TEXT,                      -- Raw text, URL, or code snippet
    file_path TEXT,                         -- Path on disk if IMAGE, FILE, or AUDIO
    mime_type TEXT,
    content_hash TEXT NOT NULL,             -- For deduplicating clipboard history
    ocr_extracted_text TEXT,                -- Populated asynchronously by DocForge
    obsidian_note_path TEXT,                -- Relative path in ObsidianVault if exported
    is_pinned INTEGER NOT NULL DEFAULT 0,
    is_clipboard_auto INTEGER NOT NULL DEFAULT 0, -- 1 if from Clipboard Time Machine
    source_node TEXT REFERENCES tailnet_devices(node_id),
    created_at TEXT NOT NULL,
    expires_at TEXT                         -- 30-day expiry for unpinned auto-clipboard items
);
CREATE INDEX IF NOT EXISTS idx_clips_created_at ON clips(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_clips_hash ON clips(content_hash);

-- 4. MOD-03: DocForge Async Worker Jobs & SnapReceipt Expense Ledger
CREATE TABLE IF NOT EXISTS docforge_jobs (
    job_id TEXT PRIMARY KEY,                -- ULID
    job_type TEXT NOT NULL CHECK (job_type IN (
        'OCR_EXTRACT', 'PDF_MERGE', 'PDF_SPLIT', 'PDF_COMPRESS',
        'IMAGE_REMBG', 'IMAGE_CONVERT', 'EXIF_STRIP',
        'SNAPRECEIPT_PARSE', 'LINKROT_ARCHIVE', 'AUDIO_CONDENSE_TRANSCRIBE'
    )),
    priority TEXT NOT NULL CHECK (priority IN ('CRITICAL', 'INTERACTIVE', 'BATCH_HEAVY')) DEFAULT 'INTERACTIVE',
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'PAUSED_POWER', 'COMPLETED', 'FAILED')) DEFAULT 'QUEUED',
    input_payload_json TEXT NOT NULL,
    output_result_json TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_docforge_jobs_status ON docforge_jobs(status, priority);

CREATE TABLE IF NOT EXISTS expenses_ledger (
    expense_id TEXT PRIMARY KEY,            -- ULID
    clip_id TEXT REFERENCES clips(clip_id),
    merchant TEXT NOT NULL,
    amount_inr REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    category TEXT NOT NULL DEFAULT 'General',
    payment_mode TEXT,                      -- e.g., "UPI", "Card", "Cash"
    payment_ref TEXT,                       -- UPI Ref / Order ID
    transaction_date TEXT NOT NULL,
    raw_ocr_text TEXT,
    invoice_file_path TEXT,
    obsidian_note_path TEXT,
    created_at TEXT NOT NULL
);

-- 5. MOD-04: NetLens DNS Query Analytics & Blocklist Rules
CREATE TABLE IF NOT EXISTS netlens_queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    client_tailscale_ip TEXT NOT NULL,
    client_hostname TEXT,
    domain TEXT NOT NULL,
    query_type TEXT NOT NULL,               -- A, AAAA, CNAME, HTTPS
    action TEXT NOT NULL CHECK (action IN ('ALLOWED', 'BLOCKED_LIST', 'BLOCKED_FOCUS', 'LOCAL_REWRITE')),
    upstream_latency_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_netlens_ts ON netlens_queries(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_netlens_domain ON netlens_queries(domain);

CREATE TABLE IF NOT EXISTS netlens_custom_rules (
    rule_id TEXT PRIMARY KEY,
    domain_pattern TEXT NOT NULL UNIQUE,
    rule_type TEXT NOT NULL CHECK (rule_type IN ('ALLOW', 'BLOCK_ALWAYS', 'BLOCK_FOCUS_MODE', 'REWRITE_IP')),
    target_ip TEXT,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

-- 6. MOD-05: Watchdog System, Power, SMART & ISP Telemetry
CREATE TABLE IF NOT EXISTS watchdog_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    cpu_percent REAL NOT NULL,
    cpu_temp_celsius REAL,
    ram_used_percent REAL NOT NULL,
    disk_vault_free_gb REAL NOT NULL,
    disk_smart_healthy INTEGER NOT NULL DEFAULT 1,
    power_source TEXT NOT NULL CHECK (power_source IN ('AC_MAINS', 'BATTERY_UPS', 'UNKNOWN')),
    battery_percent REAL,
    lan_gateway_ping_ms REAL,
    isp_wan_ping_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_watchdog_ts ON watchdog_metrics(timestamp DESC);

-- 7. MOD-06: LAN Device Radar & Presence Tracking
CREATE TABLE IF NOT EXISTS lan_devices (
    mac_address TEXT PRIMARY KEY,
    last_ip TEXT NOT NULL,
    hostname TEXT,
    vendor_oui TEXT,
    custom_label TEXT,                      -- e.g., "Ridaansh Main PC", "Dad's Phone"
    trust_state TEXT NOT NULL CHECK (trust_state IN ('TRUSTED_ADMIN', 'FAMILY_PRESENCE', 'KNOWN_IOT', 'UNKNOWN_UNTRUSTED')) DEFAULT 'UNKNOWN_UNTRUSTED',
    supports_wol INTEGER NOT NULL DEFAULT 0,
    tailscale_node_id TEXT REFERENCES tailnet_devices(node_id),
    is_currently_online INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

-- 8. MOD-07: Dead-Drop Encrypted Secret Vault (ZERO PLAINTEXT SECRETS)
CREATE TABLE IF NOT EXISTS deaddrop_secrets (
    secret_id TEXT PRIMARY KEY,             -- ULID
    project_scope TEXT NOT NULL,            -- e.g., "global", "hometwin3d", "vaultos"
    secret_key_name TEXT NOT NULL,          -- e.g., "OPENAI_API_KEY" or ".env.production"
    secret_type TEXT NOT NULL CHECK (secret_type IN ('KEY_VALUE', 'DOTENV_BUNDLE', 'SSH_KEY', 'RECOVERY_NOTE')),
    ciphertext_b64 TEXT NOT NULL,           -- AES-256-GCM encrypted payload
    nonce_b64 TEXT NOT NULL,                -- 96-bit GCM IV
    auth_tag_b64 TEXT NOT NULL,             -- 128-bit GCM authentication tag
    salt_b64 TEXT NOT NULL,                 -- Argon2id salt
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_accessed_by_node TEXT,
    UNIQUE(project_scope, secret_key_name)
);

-- 9. MOD-11: VaultGate (Tailscale Funnel Ephemeral External Shares)
CREATE TABLE IF NOT EXISTS vaultgate_shares (
    share_id TEXT PRIMARY KEY,              -- ULID
    share_token TEXT NOT NULL UNIQUE,       -- High-entropy 22-char Base62 URL token
    share_mode TEXT NOT NULL CHECK (share_mode IN ('FILE_DOWNLOAD', 'CLIP_VIEW', 'UPLOAD_DROPBOX')) DEFAULT 'FILE_DOWNLOAD',
    target_file_id TEXT REFERENCES vault_files(file_id),
    target_clip_id TEXT REFERENCES clips(clip_id),
    served_file_path TEXT,                  -- Path to EXIF-scrubbed or zipped artifact on disk
    display_title TEXT NOT NULL,
    pin_hash TEXT,                          -- Optional Argon2id hash of 4-6 digit PIN
    failed_pin_attempts INTEGER NOT NULL DEFAULT 0,
    max_downloads INTEGER,                  -- NULL for unlimited until expires_at, or 1..N
    download_count INTEGER NOT NULL DEFAULT 0,
    max_upload_bytes INTEGER DEFAULT 104857600, -- 100 MB cap for UPLOAD_DROPBOX mode
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by_node TEXT REFERENCES tailnet_devices(node_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,               -- Mandatory ISO-8601 expiry timestamp
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vaultgate_token ON vaultgate_shares(share_token, is_active);
CREATE INDEX IF NOT EXISTS idx_vaultgate_expiry ON vaultgate_shares(is_active, expires_at);

CREATE TABLE IF NOT EXISTS vaultgate_access_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    share_id TEXT NOT NULL REFERENCES vaultgate_shares(share_id),
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('PAGE_VIEW', 'PIN_FAILED', 'DOWNLOAD_SUCCESS', 'UPLOAD_RECEIVED', 'AUTO_REVOKED')),
    visitor_ip_hash TEXT,                   -- SHA-256 truncated hash of X-Forwarded-For IP
    user_agent TEXT
);

-- 10. SPINE-03 & MEM-CORE: Automation Rules, Event Logs & Hindsight Sync Queue
CREATE TABLE IF NOT EXISTS system_events (
    event_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    source_module TEXT NOT NULL,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('INFO', 'WARN', 'CRITICAL')),
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hindsight_sync_queue (
    queue_id TEXT PRIMARY KEY,
    bank_id TEXT NOT NULL DEFAULT 'vaultos-main',
    content_text TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'SYNCED', 'FAILED')) DEFAULT 'PENDING',
    created_at TEXT NOT NULL,
    synced_at TEXT
);

-- 11. Unified Global Search Virtual Table (SQLite FTS5)
CREATE VIRTUAL TABLE IF NOT EXISTS global_search_fts USING fts5(
    item_id UNINDEXED,
    source_module UNINDEXED,                -- 'vault_file', 'clip', 'obsidian_note', 'expense', 'lan_device'
    title,
    body_text,
    tags,
    created_at UNINDEXED,
    tokenize = 'porter unicode61'
);

```

## 8. Repository Structure & Antigravity Modular Code Layout

When initializing the repository in Google Antigravity, structure the project as a clean monorepo so frontend and backend types stay synchronized:

```
vaultos/
├── README.md
├── docker-compose.yml              # Optional sidecars: Hindsight + PostgreSQL pgvector, VaultTunnel browser, ntfy
├── .env.example
├── config/
│   ├── vaultos.yaml                # Paths, Tailscale admin node allowlist, thresholds, backup schedules
│   └── blocklists/                 # NetLens DNS hosts lists + focus_mode_domains.txt
├── backend/                        # Python 3.12 + FastAPI Modular Monolith
│   ├── pyproject.toml
│   ├── main.py                     # FastAPI app entry, lifespan hooks, static PWA mount
│   ├── core/
│   │   ├── config.py               # Pydantic settings loader
│   │   ├── database.py             # SQLite WAL connection pool + FTS5 indexer
│   │   ├── tailscale_auth.py       # SPINE-01: tailscaled WhoIs middleware, Funnel path jail & Role Guard
│   │   ├── event_bus.py            # SPINE-03: Async pub/sub rules engine
│   │   ├── memory_router.py        # MEM-CORE: 3-tier router (SQLite + Obsidian YAML/MD + Hindsight)
│   │   ├── hindsight_client.py     # Hindsight retain / recall / reflect async client + offline queue
│   │   ├── notifier.py             # SPINE-04: ntfy / WebPush / Telegram alert dispatcher
│   │   └── backup_daemon.py        # SPINE-05: Nightly SQLite + Obsidian -> age/restic -> Main PC sync
│   ├── modules/
│   │   ├── home_vault/             # MOD-01: File CRUD, chunked upload, Magic Folders inotify watcher
│   │   ├── clipdrop/               # MOD-02: Clips API, Clipboard Time Machine, QR generator, Voice inbox
│   │   ├── docforge/               # MOD-03: Async worker pool, PDF/OCR/rembg, SnapReceipt, LinkRot, Whisper
│   │   ├── netlens/                # MOD-04: Async DNS proxy (:53), blocklist matcher, Focus Mode toggle
│   │   ├── watchdog/               # MOD-05: Hardware/Power/SMART probes, power-cut governor, xterm PTY WS
│   │   ├── lan_radar/              # MOD-06: ARP/mDNS scanner, presence tracker, Wake-on-LAN Magic Packet
│   │   ├── deaddrop/               # MOD-07: Argon2id + AES-256-GCM vault API (isolated from Memory Router)
│   │   ├── vault_tunnel/           # MOD-08: Ephemeral headless browser container controller & clipper bridge
│   │   ├── devbridge/              # MOD-09: Bare Git hook handler, Antigravity context sync, .env injector
│   │   ├── pinghub/                # MOD-10: Ephemeral in-memory Android OTP parser & SSE desktop broadcaster
│   │   └── vaultgate/              # MOD-11: Tailscale Funnel controller, /public/s/<token> airlock & auto-teardown
│   └── cli/
│       └── vlt.py                  # Companion CLI (`vlt secret pull`, `vlt share`, `vlt clip`, `vlt wake`, `vlt dev sync`)
└── frontend/                       # React 19 / Next.js + Tailwind + shadcn/ui PWA
    ├── package.json
    ├── public/
    │   └── manifest.json           # Installable Android & Desktop PWA manifest
    └── src/
        ├── components/
        │   ├── omnibar/            # SPINE-02: Ctrl+K Command Palette & Hindsight Natural Language Recall
        │   ├── bento/              # Unified Bento-Grid Home Dashboard widgets
        │   ├── vaultgate-modal/    # 1-Click Tailscale Funnel link & Walk-Up Guest QR generator modal
        │   ├── pinghub-toast/      # Global floating 60s OTP copy toast notification
        │   └── terminal/           # xterm.js WebSocket terminal drawer
        └── views/                  # Dedicated workspace views for all 11 modules + standalone /public/s/[token] card

```

## 9. REST & WebSocket API Contract

All internal endpoints are served over `http://<Server_Tailscale_IP>:8480` and protected by `TailscaleWhoIsMiddleware`. External Funnel traffic can *only* reach `/public/s/*`.

### 9.1 Spine & Shared Memory Endpoints (Tailnet Only)

* `GET /api/spine/whoami` — Returns current device's Tailscale IP, resolved hostname, user email, and assigned role (`ADMIN` or `MEMBER`).

* `GET /api/omnibar/search?q=<query>&mode=<fast|hindsight>` — Executes instant SQLite `FTS5` search across all modules (`mode=fast`) or invokes **Hindsight** `recall_memory` + `reflect_on_memory` (`mode=hindsight`).

* `POST /api/omnibar/command` — Executes slash commands (`/focus`, `/wake`, `/clip`, `/tunnel`, `/share`, `/funnel off`).

* `GET /api/memory/obsidian/recent` — Lists recently created/modified Markdown notes in `/vault/storage/ObsidianVault/` with parsed YAML frontmatter.

* `POST /api/memory/hindsight/sync` — Manually flushes any queued items in `hindsight_sync_queue` to the Hindsight container.

* `POST /api/spine/backup/trigger` — Manually triggers the **SPINE-05** encrypted cold backup to the Main PC.

### 9.2 Internal Module Endpoints (Tailnet Only)

* **Home Vault (`MOD-01`):**

  * `GET /api/vault/list?path=<rel_path>` — Directory listing with file metadata and SHA-256 duplicate flags.

  * `POST /api/vault/upload` — Chunked resumable file upload.

  * `GET /api/vault/download?path=<rel_path>` — Streams file with HTTP `Range` support.

* **ClipDrop (`MOD-02`):**

  * `GET /api/clipdrop/feed?type=<all|text|image|url|audio|clipboard>` — Paginated ClipDrop stream.

  * `POST /api/clipdrop/drop` — Multipart or JSON endpoint for new text, link, screenshot, file, or voice memo.

  * `POST /api/clipdrop/clipboard-history` — Endpoint for the desktop Clipboard Time Machine daemon.

  * `GET /api/clipdrop/{clip_id}/qr?mode=<tailnet|funnel>` — Returns SVG QR code pointing either to the private Tailscale URL or a 15-minute VaultGate Funnel link.

* **DocForge (`MOD-03`):**

  * `POST /api/docforge/jobs` — Enqueues a job (`OCR_EXTRACT`, `PDF_MERGE`, `IMAGE_REMBG`, `SNAPRECEIPT_PARSE`, `LINKROT_ARCHIVE`, `AUDIO_CONDENSE_TRANSCRIBE`).

  * `GET /api/docforge/jobs/{job_id}` — Polls or streams job progress.

  * `GET /api/docforge/expenses?month=2026-12` — Returns aggregated SnapReceipt expense analytics and category breakdowns.

* **NetLens (`MOD-04`):**

  * `GET /api/netlens/stats` — Queries per minute, block percentage, top blocked domains, and per-device traffic breakdown.

  * `POST /api/netlens/focus` — `{ "duration_minutes": 90, "enabled": true }` toggles the Focus-Mode Network Shield.

  * `POST /api/netlens/rules` — Adds custom domain allow/block/rewrite rules.

* **Watchdog (`MOD-05`):**

  * `GET /api/watchdog/vitals` — Live CPU, RAM, disk free, SMART status, power state (`AC_MAINS` vs `BATTERY_UPS`), active Funnel status, and ISP ping.

  * `WS /api/watchdog/terminal` — Authenticated `ADMIN`-only WebSocket attached to a host PTY shell for `xterm.js`.

* **LAN Device Radar (`MOD-06`):**

  * `GET /api/lan/devices` — Lists all discovered LAN MACs, online presence status, and trust state.

  * `POST /api/lan/wake-main-pc` — Dispatches Layer-2 WoL Magic Packet to the Main PC and streams boot ping status.

  * `POST /api/lan/sleep-main-pc` — Triggers remote suspend on the Main PC.

* **Dead-Drop (`MOD-07` - `ADMIN` Only, Blocked from Funnel):**

  * `POST /api/deaddrop/unlock` — Accepts Master Passphrase, derives Argon2id key in volatile session cache for 15 minutes.

  * `GET /api/deaddrop/secrets?scope=<project_scope>` — Returns decrypted secrets (or `.env` bundle) if unlocked.

  * `POST /api/deaddrop/secrets` — Encrypts and stores a new secret with `AES-256-GCM`.

* **VaultTunnel (`MOD-08`):**

  * `POST /api/tunnel/launch` — `{ "url": "https://..." }` starts or navigates the sandboxed browser container.

  * `POST /api/tunnel/clip-current` — Sends the current page in VaultTunnel to DocForge LinkRot and Obsidian.

* **DevBridge (`MOD-09` - `ADMIN` Only):**

  * `GET /api/devbridge/workspaces` — Lists synced repositories, last push host (`main-pc` vs `server-pc`), and commit hashes.

  * `POST /api/devbridge/sync-context` — Syncs Antigravity rules, prompts, and project docs across machines.

* **PingHub (`MOD-10`):**

  * `POST /api/pinghub/ingest` — Android webhook endpoint for incoming notifications; extracts OTP and stores in 60s RAM cache.

  * `GET /api/pinghub/stream` — SSE stream pushing real-time OTP toast popups to active `ADMIN` PCs.

* **VaultGate Admin Control (`MOD-11` - `ADMIN` Only):**

  * `POST /api/vaultgate/shares` — Creates an ephemeral Funnel share (`file_id` or `clip_id`, `ttl_minutes`, `max_downloads`, optional `pin`, `strip_exif=True`), activates `tailscale funnel --set-path=/public/s`, and returns the public `https://<node>.<tailnet>.ts.net/public/s/<token>` URL + SVG QR code.

  * `GET /api/vaultgate/shares` — Lists active and historical shares with live download counts and remaining TTL.

  * `DELETE /api/vaultgate/shares/{share_id}` — Immediately revokes a share link (and shuts off Tailscale Funnel if no active shares remain).

  * `POST /api/vaultgate/killswitch` — Immediately revokes all active shares and forces Tailscale Funnel off.

### 9.3 Public Funnel Airlock Endpoints (`MOD-11` - Jailed to `/public/s/*`)

* `GET /public/s/{share_token}` — Renders a minimal, zero-JS-framework standalone landing card showing file title, size, expiry countdown, and either a **"Download File"** button (or a 4–6 digit PIN input box if `pin_hash` is set, or a drag-and-drop file upload box if `share_mode == 'UPLOAD_DROPBOX'`).

* `POST /public/s/{share_token}/verify-pin` — Validates the visitor's PIN (rate-limited to 3 attempts total before burning the token) and issues a short-lived signed download cookie.

* `GET /public/s/{share_token}/download` — Streams the file with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`, increments `download_count`, logs the event, fires `vaultgate.FUNNEL_DOWNLOAD_COMPLETED`, and auto-revokes + shuts down Funnel if `download_count >= max_downloads`.

* `POST /public/s/{share_token}/upload` — Used only when `share_mode == 'UPLOAD_DROPBOX'`; streams an externally uploaded file into `/vault/storage/FunnelInbox/` up to `max_upload_bytes`.

## 10. Unified Bento-Grid UI & Frontend Specification

The frontend is a dark-first, responsive Bento-Grid application optimized for both a wide desktop monitor and one-handed Android PWA use:

1. **Top Bar (Always Visible):**

   * **Left:** VaultOS logo + current Tailscale identity badge (`ridaansh-main-pc • ADMIN` with green Tailnet pulse dot).

   * **Center:** **SPINE-02 Omnibar (`Ctrl+K`)** showing placeholder: *"Search files, clips, OCR notes, or type `/` for commands (`/share`, `/wake`, `/focus`), `?` for Hindsight AI recall..."*

   * **Right:** **Watchdog Power/Thermal Pill** (`AC Mains • 44°C • 14ms`), **VaultGate Active Funnel Indicator** (shows `"Funnel: OFF"` in slate gray when closed, or an amber pulsing pill `"Funnel: 1 Active Share • Kill"` when a public link is live), **NetLens Focus Shield Toggle**, and **Dead-Drop Lock Status Icon**.

2. **Bento Grid Home View (6 Cards):**

   * **Card 1 (Top-Left, Wide): ClipDrop & Quick Ingest Zone** — Drag-and-drop area + paste box + Mic Voice Memo button + latest 5 clips with one-tap **DocForge** and **VaultGate** action pills (`[OCR]`, `[No-BG]`, `[Archive]`, `[QR / Funnel Share]`).

   * **Card 2 (Top-Right): Watchdog & Main PC Power Deck** — Live CPU/RAM/Disk gauges, SMART drive health badge, and a prominent **"Wake Main PC"** / **"Main PC Online"** toggle button powered by **LAN Device Radar**.

   * **Card 3 (Middle-Left): DocForge Active Queue & Quick Tools** — One-tap launchers for *Merge PDF*, *Remove Background*, *SnapReceipt Ledger*, and *Lecture Condenser*, plus live progress bars for running jobs.

   * **Card 4 (Middle-Center): NetLens Live Shield & VaultGate Airlock** — Real-time sparkline of DNS queries, blocked tracker percentage, 1-tap **"Start 60m Focus Shield"**, and a quick counter of active **VaultGate** external share links with 1-tap revocation.

   * **Card 5 (Middle-Right): LAN Device Radar ("Who's Home")** — Avatars/badges for currently connected family devices on home Wi-Fi + alert banner if any unknown MAC address is detected.

   * **Card 6 (Bottom, Full-Width): Shared Memory Explorer (Obsidian + Hindsight)** — Split view showing recent auto-generated Obsidian Markdown notes (Receipts, Web Archives, OCR transcripts) on the left and a Hindsight conversational recall box on the right.

## 11. Phased Implementation Roadmap for Google Antigravity

To build and iterate cleanly inside Google Antigravity without breaking existing workflows, follow this 4-Phase sequence. Feed one phase at a time (or reference the phase number) when prompting Antigravity.

### Phase 1: The Spine & 3-Tier Memory Foundation

* **Goal:** Stand up the FastAPI modular monolith, SQLite WAL database, Tailscale `WhoIs` identity middleware (with the `/public/s/*` Funnel jail check), the Memory Router (SQLite `FTS5` + Obsidian Markdown writer), and the React Bento shell with the `Ctrl+K` Omnibar.

* **Deliverables:**

  1. `backend/core/database.py` executing the Section 7 SQLite schema.

  2. `backend/core/tailscale_auth.py` querying `tailscaled` local API, enforcing `ADMIN` vs `MEMBER` roles, and jailing any request with `Tailscale-Funnel-Request: ?1` to `/public/s/*`.

  3. `backend/core/memory_router.py` writing standardized YAML-frontmatter `.md` files into `/vault/storage/ObsidianVault/` and indexing into `global_search_fts`.

  4. Frontend Bento shell + `Ctrl+K` Omnibar connected to `/api/omnibar/search` and `/api/spine/whoami`.

### Phase 2: Storage, Ingest, Document Compute & Funnel Airlock (Home Vault + ClipDrop + DocForge + VaultGate)

* **Goal:** Migrate existing **Home Vault** and **ClipDrop** data into the unified backend, attach the **DocForge** worker pool, and enable **VaultGate** for 1-tap external file sharing.

* **Deliverables:**

  1. **Home Vault (`MOD-01`)** file browser, chunked upload endpoint, and the `inotify` watcher for **Virtual Magic Folders** (`to-pdf`, `ocr-notes`, `compress-media`, `bg-remove`).

  2. **ClipDrop (`MOD-02`)** feed with inline **DocForge** and **VaultGate** action buttons, dual-mode SVG QR-code handoff (Private Tailnet QR + Guest Funnel QR), Voice-Memo recording (`faster-whisper`), and the desktop **Clipboard Time Machine** script.

  3. **DocForge (`MOD-03`)** async worker queue implementing PDF tools (`pypdf`/`ghostscript`), background removal (`rembg`), local OCR, **SnapReceipt** expense parsing, and **LinkRot** web archiving (`SingleFile` + Markdown extraction).

  4. **VaultGate (`MOD-11`)** Tailscale Funnel path controller (`tailscale funnel --bg --set-path=/public/s`), expiring token generator, EXIF privacy scrubber, PIN lock, and automatic Funnel teardown daemon when active shares reach zero.

### Phase 3: Hardware Resilience, LAN Radar, Secrets & Dev Sync (Watchdog + LAN Radar + Dead-Drop + PingHub + DevBridge)

* **Goal:** Turn the server into a self-monitoring security, power, and developer synchronization hub.

* **Deliverables:**

  1. **Watchdog (`MOD-05`)** telemetry loop (CPU, temp, SMART disk, router canary ping, battery/UPS monitor) + automatic pausing of `BATCH_HEAVY` DocForge jobs during power cuts + `xterm.js` web terminal.

  2. **LAN Device Radar (`MOD-06`)** subnet ARP/mDNS scanner, presence timeline, unknown-MAC alert rule, and **Wake-on-LAN** Magic Packet sender for the Main PC.

  3. **Dead-Drop (`MOD-07`)** `Argon2id` + `AES-256-GCM` encrypted secret vault + `vlt secret pull` CLI.

  4. **PingHub (`MOD-10`)** 60-second RAM-only Android OTP webhook + desktop SSE toast popup.

  5. **DevBridge (`MOD-09`)** two-PC bare Git/Syncthing workspace relay + **SPINE-05** nightly encrypted backup (`age`/`restic`) to the Main PC.

### Phase 4: Network Shield, Remote Browser & Agentic Brain (NetLens + VaultTunnel + Hindsight)

* **Goal:** Complete the ecosystem with Tailnet-wide DNS filtering, sandboxed remote browsing, and deep AI memory recall.

* **Deliverables:**

  1. **NetLens (`MOD-04`)** DNS server on `<Tailscale_IP>:53` with blocklist sinkholing, per-device query charts, and the **Focus-Mode Network Shield**.

  2. **VaultTunnel (`MOD-08`)** containerized headless browser streamed into a dashboard tab with 1-click **"Clip to Obsidian"**.

  3. **Hindsight (`MEM-CORE` Tier 3)** Docker deployment (`vectorize-io/hindsight` + `pgvector`) wired to `backend/core/hindsight_client.py` so every Obsidian note and ClipDrop item supports semantic, temporal, and graph-based AI recall across both PCs.

## 12. Ready-to-Paste Kickoff Prompt for Google Antigravity

Copy and paste the block below directly into Google Antigravity when starting the workspace:

```
We are building "VaultOS" (codenamed TailCore), a unified Modular Monolith Personal Server OS running on my home server PC over Tailscale, with scoped on-demand external sharing via VaultGate (Tailscale Funnel).

Read `VaultOS_Master_Architecture_Specification.md` in the root of this workspace as the single source of truth before planning or writing any code.

Strict Architectural Constraints:
1. Tailnet-First Security + Scoped Funnel Airlock (`MOD-11`):
   - Bind internal services and the dashboard to the server's Tailscale IP and localhost.
   - Authenticate Tailnet requests via local `tailscaled` WhoIs socket lookup (`SPINE-01`), mapping devices to `ADMIN` or `MEMBER` roles.
   - Any external request arriving with the `Tailscale-Funnel-Request: ?1` header MUST be assigned the `PUBLIC_FUNNEL` role and strictly jailed to `/public/s/*` (`403 Forbidden` on all other paths).
   - VaultGate (`MOD-11`) must enable Tailscale Funnel exclusively on the `/public/s` sub-path (`tailscale funnel --bg --set-path=/public/s`) when a share is created, strip EXIF metadata from shared images, enforce TTL + max-download limits + optional PINs, and automatically shut off the Funnel listener whenever active shares drop to 0.
2. 3-Tier Memory Contract:
   - Tier 1: SQLite (WAL mode + FTS5) for high-frequency telemetry, job queues, file indexes, VaultGate share tokens, and AES-256-GCM encrypted Dead-Drop secrets.
   - Tier 2: Plain Markdown (`.md`) files with standardized YAML frontmatter written directly to `/vault/storage/ObsidianVault/` for human-readable notes, OCR outputs, receipts, and web archives.
   - Tier 3: Self-hosted Hindsight (`vectorize-io/hindsight`) via async client (`retain`, `recall`, `reflect`) with an offline SQLite fallback queue.
   - CRITICAL: Never send Dead-Drop secrets or PingHub 60-second OTPs to Obsidian, Hindsight, or VaultGate Funnel links.
3. Power-Aware Workers: All heavy DocForge and Hindsight background jobs must check Watchdog power/thermal status and pause automatically when running on battery/UPS.

Let's start with Phase 1 (The Spine & 3-Tier Memory Foundation): scaffold the monorepo directory structure, initialize the SQLite WAL + FTS5 schema (including `vaultgate_shares`), build the Tailscale WhoIs + Funnel-Jail middleware and the Memory Router, and create the unified Bento-Grid frontend shell with the `Ctrl+K` Omnibar.

```