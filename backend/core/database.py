from __future__ import annotations

import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import aiosqlite

SCHEMA_SQL = """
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
    file_id TEXT PRIMARY KEY,
    relative_path TEXT NOT NULL UNIQUE,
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
    clip_id TEXT PRIMARY KEY,
    clip_type TEXT NOT NULL CHECK (clip_type IN ('TEXT', 'CODE', 'URL', 'IMAGE', 'FILE', 'AUDIO')),
    title TEXT,
    text_content TEXT,
    file_path TEXT,
    mime_type TEXT,
    content_hash TEXT NOT NULL,
    ocr_extracted_text TEXT,
    obsidian_note_path TEXT,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    is_clipboard_auto INTEGER NOT NULL DEFAULT 0,
    source_node TEXT REFERENCES tailnet_devices(node_id),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_clips_created_at ON clips(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_clips_hash ON clips(content_hash);

-- 4. MOD-03: DocForge Async Worker Jobs & SnapReceipt Expense Ledger
CREATE TABLE IF NOT EXISTS docforge_jobs (
    job_id TEXT PRIMARY KEY,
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
    expense_id TEXT PRIMARY KEY,
    clip_id TEXT REFERENCES clips(clip_id),
    merchant TEXT NOT NULL,
    amount_inr REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    category TEXT NOT NULL DEFAULT 'General',
    payment_mode TEXT,
    payment_ref TEXT,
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
    query_type TEXT NOT NULL,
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
    custom_label TEXT,
    trust_state TEXT NOT NULL CHECK (trust_state IN ('TRUSTED_ADMIN', 'FAMILY_PRESENCE', 'KNOWN_IOT', 'UNKNOWN_UNTRUSTED')) DEFAULT 'UNKNOWN_UNTRUSTED',
    supports_wol INTEGER NOT NULL DEFAULT 0,
    tailscale_node_id TEXT REFERENCES tailnet_devices(node_id),
    is_currently_online INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

-- 8. MOD-07: Dead-Drop Encrypted Secret Vault (ZERO PLAINTEXT SECRETS)
CREATE TABLE IF NOT EXISTS deaddrop_secrets (
    secret_id TEXT PRIMARY KEY,
    project_scope TEXT NOT NULL,
    secret_key_name TEXT NOT NULL,
    secret_type TEXT NOT NULL CHECK (secret_type IN ('KEY_VALUE', 'DOTENV_BUNDLE', 'SSH_KEY', 'RECOVERY_NOTE')),
    ciphertext_b64 TEXT NOT NULL,
    nonce_b64 TEXT NOT NULL,
    auth_tag_b64 TEXT NOT NULL,
    salt_b64 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_accessed_by_node TEXT,
    UNIQUE(project_scope, secret_key_name)
);

-- 9. MOD-11: VaultGate (Tailscale Funnel Ephemeral External Shares)
CREATE TABLE IF NOT EXISTS vaultgate_shares (
    share_id TEXT PRIMARY KEY,
    share_token TEXT NOT NULL UNIQUE,
    share_mode TEXT NOT NULL CHECK (share_mode IN ('FILE_DOWNLOAD', 'CLIP_VIEW', 'UPLOAD_DROPBOX')) DEFAULT 'FILE_DOWNLOAD',
    target_file_id TEXT REFERENCES vault_files(file_id),
    target_clip_id TEXT REFERENCES clips(clip_id),
    served_file_path TEXT,
    display_title TEXT NOT NULL,
    pin_hash TEXT,
    failed_pin_attempts INTEGER NOT NULL DEFAULT 0,
    max_downloads INTEGER,
    download_count INTEGER NOT NULL DEFAULT 0,
    max_upload_bytes INTEGER DEFAULT 104857600,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by_node TEXT REFERENCES tailnet_devices(node_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vaultgate_token ON vaultgate_shares(share_token, is_active);
CREATE INDEX IF NOT EXISTS idx_vaultgate_expiry ON vaultgate_shares(is_active, expires_at);

CREATE TABLE IF NOT EXISTS vaultgate_access_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    share_id TEXT NOT NULL REFERENCES vaultgate_shares(share_id),
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('PAGE_VIEW', 'PIN_FAILED', 'DOWNLOAD_SUCCESS', 'UPLOAD_RECEIVED', 'AUTO_REVOKED')),
    visitor_ip_hash TEXT,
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
    source_module UNINDEXED,
    title,
    body_text,
    tags,
    created_at UNINDEXED,
    tokenize = 'porter unicode61'
);
"""

EXPECTED_CORE_TABLES: tuple[str, ...] = (
    "tailnet_devices",
    "vault_files",
    "clips",
    "docforge_jobs",
    "expenses_ledger",
    "netlens_queries",
    "netlens_custom_rules",
    "watchdog_metrics",
    "lan_devices",
    "deaddrop_secrets",
    "vaultgate_shares",
    "vaultgate_access_logs",
    "system_events",
    "hindsight_sync_queue",
)

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def sanitize_fts_query(raw_query: str) -> str:
    """Convert raw user search text into a safe SQLite FTS5 MATCH expression."""
    tokens = _FTS_TOKEN_RE.findall(raw_query.strip())
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"*' for tok in tokens[:12])


class DatabaseManager:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._wal_unsupported = False

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(str(self.db_path))
        conn.row_factory = aiosqlite.Row
        if not self._wal_unsupported:
            try:
                await conn.execute("PRAGMA journal_mode = WAL;")
                await conn.execute("PRAGMA synchronous = NORMAL;")
            except sqlite3.OperationalError:
                self._wal_unsupported = True
                await conn.execute("PRAGMA journal_mode = DELETE;")
                await conn.execute("PRAGMA synchronous = FULL;")
        else:
            await conn.execute("PRAGMA journal_mode = DELETE;")
            await conn.execute("PRAGMA synchronous = FULL;")
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.execute("PRAGMA busy_timeout = 5000;")
        try:
            yield conn
        finally:
            await conn.close()

    async def initialize(self) -> None:
        async with self.connect() as conn:
            await conn.executescript(SCHEMA_SQL)
            cur = await conn.execute("PRAGMA table_info(clips);")
            existing_cols = {str(r["name"]) for r in await cur.fetchall()}
            if "otp_code" not in existing_cols:
                await conn.execute("ALTER TABLE clips ADD COLUMN otp_code TEXT;")
            if "detected_url" not in existing_cols:
                await conn.execute("ALTER TABLE clips ADD COLUMN detected_url TEXT;")
            await conn.commit()

    async def upsert_fts(
        self,
        item_id: str,
        source_module: str,
        title: str,
        body_text: str,
        tags: str,
        created_at: str,
    ) -> None:
        async with self.connect() as conn:
            await conn.execute("DELETE FROM global_search_fts WHERE item_id = ?", (item_id,))
            await conn.execute(
                """
                INSERT INTO global_search_fts (item_id, source_module, title, body_text, tags, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (item_id, source_module, title, body_text, tags, created_at),
            )
            await conn.commit()

    async def delete_fts(self, item_id: str) -> None:
        async with self.connect() as conn:
            await conn.execute("DELETE FROM global_search_fts WHERE item_id = ?", (item_id,))
            await conn.commit()

    async def search_fts(self, query: str, limit: int = 25) -> list[dict[str, Any]]:
        fts_expr = sanitize_fts_query(query)
        if not fts_expr:
            return []
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                SELECT
                    item_id,
                    source_module,
                    title,
                    snippet(global_search_fts, 3, '[', ']', '...', 18) AS snippet,
                    tags,
                    created_at,
                    bm25(global_search_fts) AS rank
                FROM global_search_fts
                WHERE global_search_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (fts_expr, limit),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def get_wal_stats(self) -> dict[str, Any]:
        async with self.connect() as conn:
            mode_row = await (await conn.execute("PRAGMA journal_mode;")).fetchone()
            journal_mode = mode_row[0] if mode_row else "unknown"

            fts_row = await (await conn.execute("SELECT COUNT(*) FROM global_search_fts;")).fetchone()
            fts_count = int(fts_row[0]) if fts_row else 0

            table_counts: dict[str, int] = {}
            for table in EXPECTED_CORE_TABLES:
                cur = await conn.execute(f"SELECT COUNT(*) FROM {table};")
                row = await cur.fetchone()
                table_counts[table] = int(row[0]) if row else 0

            return {
                "journal_mode": str(journal_mode).upper(),
                "database_path": str(self.db_path),
                "fts5_indexed_docs": fts_count,
                "table_count": len(EXPECTED_CORE_TABLES),
                "table_counts": table_counts,
            }
