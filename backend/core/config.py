from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

IST = timezone(timedelta(hours=5, minutes=30))

OBSIDIAN_FOLDERS: tuple[str, ...] = (
    "00_Daily",
    "01_Clips",
    "02_DocForge_OCR",
    "03_Receipts_Ledger",
    "04_Web_Archive",
    "05_Lectures_Audio",
    "06_Projects_DevBridge",
)

MAGIC_SUBFOLDERS: tuple[str, ...] = (
    "to-pdf",
    "ocr-notes",
    "compress-media",
    "bg-remove",
    "ready",
    "processed",
)


def now_ist_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def today_ist_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8480
    dev_mode: bool = True
    funnel_path_prefix: str = "/public/s"


class StorageConfig(BaseModel):
    data_dir: str = "./vault_data"
    database_filename: "str" = "vaultos.db"
    obsidian_subpath: str = "storage/ObsidianVault"


class TailscaleConfig(BaseModel):
    admin_logins: list[str] = Field(default_factory=list)
    admin_nodes: list[str] = Field(default_factory=list)
    whois_cache_ttl_seconds: int = 60
    linux_socket_path: str = "/var/run/tailscale/tailscaled.sock"


class MemoryConfig(BaseModel):
    hindsight_url: str = "http://127.0.0.1:8888"
    hindsight_bank_id: str = "vaultos-main"
    timezone_offset: str = "+05:30"


class WatchdogConfig(BaseModel):
    fast_interval_seconds: int = 15
    deep_interval_seconds: int = 300
    lan_gateway_ip: str = "192.168.1.1"
    wan_canary_host: str = "1.1.1.1"
    low_battery_threshold: float = 20.0
    enable_web_terminal: bool = True
    enable_network_probes: bool = True


class LanRadarConfig(BaseModel):
    scan_interval_seconds: int = 60
    main_pc_mac: str = ""
    main_pc_ip: str = ""
    main_pc_tailscale_ip: str = ""
    main_pc_sleep_webhook_url: str = ""
    broadcast_ip: str = "255.255.255.255"
    broadcast_port: int = 9


class DeadDropConfig(BaseModel):
    session_ttl_seconds: int = 900
    argon2_time_cost: int = 3
    argon2_memory_cost: int = 65536
    argon2_parallelism: int = 4


class NotifierConfig(BaseModel):
    ntfy_url: str = ""
    ntfy_topic: str = "vaultos-alerts"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""


class BackupConfig(BaseModel):
    backup_dir_subpath: str = "backups"
    main_pc_sync_path: str = ""


class NetLensConfig(BaseModel):
    enable_udp_listener: bool = False
    bind_host: str = "127.0.0.1"
    bind_port: int = 5353
    doh_url: str = "https://cloudflare-dns.com/dns-query"
    upstream_dns_ip: str = "1.1.1.1"
    local_rewrite_ip: str = "127.0.0.1"
    enable_upstream_network: bool = True
    blocklists_dir: str = "config/blocklists"


class VaultTunnelConfig(BaseModel):
    container_url: str = ""
    session_ttl_seconds: int = 1800
    max_sessions: int = 8
    max_page_bytes: int = 2_097_152
    max_download_bytes: int = 26_214_400


class VaultOSConfig(BaseModel):
    repo_root: Path
    server: ServerConfig = Field(default_factory=ServerConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    tailscale: TailscaleConfig = Field(default_factory=TailscaleConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    watchdog: WatchdogConfig = Field(default_factory=WatchdogConfig)
    lan_radar: LanRadarConfig = Field(default_factory=LanRadarConfig)
    deaddrop: DeadDropConfig = Field(default_factory=DeadDropConfig)
    notifier: NotifierConfig = Field(default_factory=NotifierConfig)
    backup: BackupConfig = Field(default_factory=BackupConfig)
    netlens: NetLensConfig = Field(default_factory=NetLensConfig)
    vault_tunnel: VaultTunnelConfig = Field(default_factory=VaultTunnelConfig)

    @property
    def data_dir_path(self) -> Path:
        raw = Path(self.storage.data_dir)
        if raw.is_absolute():
            return raw
        return (self.repo_root / raw).resolve()

    @property
    def database_path(self) -> Path:
        return self.data_dir_path / self.storage.database_filename

    @property
    def obsidian_vault_path(self) -> Path:
        return self.data_dir_path / self.storage.obsidian_subpath

    @property
    def home_vault_path(self) -> Path:
        return self.data_dir_path / "storage" / "HomeVault"

    @property
    def downloads_vault_path(self) -> Path:
        return self.home_vault_path / "Downloads"

    @property
    def blocklists_path(self) -> Path:
        raw = Path(self.netlens.blocklists_dir)
        if raw.is_absolute():
            return raw
        return (self.repo_root / raw).resolve()

    @property
    def magic_root_path(self) -> Path:
        return self.data_dir_path / "storage" / "Magic"

    @property
    def clipdrop_storage_path(self) -> Path:
        return self.data_dir_path / "clipdrop"

    @property
    def docforge_output_path(self) -> Path:
        return self.data_dir_path / "storage" / "DocForge"

    @property
    def web_archive_path(self) -> Path:
        return self.data_dir_path / "storage" / "WebArchive"

    @property
    def audio_archive_path(self) -> Path:
        return self.data_dir_path / "storage" / "AudioArchive"

    @property
    def vaultgate_staging_path(self) -> Path:
        return self.data_dir_path / "storage" / "VaultGateStaging"

    @property
    def funnel_inbox_path(self) -> Path:
        return self.data_dir_path / "storage" / "FunnelInbox"

    @property
    def upload_chunks_path(self) -> Path:
        return self.data_dir_path / "storage" / ".upload_chunks"

    @property
    def devbridge_repos_path(self) -> Path:
        return self.data_dir_path / "devbridge" / "repos"

    @property
    def devbridge_antigravity_path(self) -> Path:
        return self.data_dir_path / "devbridge" / "antigravity"

    @property
    def backups_path(self) -> Path:
        return self.data_dir_path / self.backup.backup_dir_subpath

    @property
    def deaddrop_meta_path(self) -> Path:
        return self.data_dir_path / "deaddrop_vault_meta.json"

    @property
    def frontend_dist_path(self) -> Path:
        return (self.repo_root / "frontend" / "dist").resolve()

    def ensure_directories(self) -> None:
        self.data_dir_path.mkdir(parents=True, exist_ok=True)
        self.obsidian_vault_path.mkdir(parents=True, exist_ok=True)
        for folder in OBSIDIAN_FOLDERS:
            (self.obsidian_vault_path / folder).mkdir(parents=True, exist_ok=True)

        self.home_vault_path.mkdir(parents=True, exist_ok=True)
        (self.home_vault_path / "Shared").mkdir(parents=True, exist_ok=True)
        self.downloads_vault_path.mkdir(parents=True, exist_ok=True)

        self.magic_root_path.mkdir(parents=True, exist_ok=True)
        for sub in MAGIC_SUBFOLDERS:
            (self.magic_root_path / sub).mkdir(parents=True, exist_ok=True)

        for d in (
            self.clipdrop_storage_path,
            self.docforge_output_path,
            self.web_archive_path,
            self.audio_archive_path,
            self.vaultgate_staging_path,
            self.funnel_inbox_path,
            self.upload_chunks_path,
            self.devbridge_repos_path,
            self.devbridge_antigravity_path,
            self.backups_path,
        ):
            d.mkdir(parents=True, exist_ok=True)


def load_config(config_path: str | Path | None = None) -> VaultOSConfig:
    repo_root = Path(__file__).resolve().parents[2]
    resolved_path = Path(
        config_path or os.environ.get("VAULTOS_CONFIG") or (repo_root / "config" / "vaultos.yaml")
    )
    if not resolved_path.is_absolute():
        resolved_path = (repo_root / resolved_path).resolve()

    raw_data: dict[str, Any] = {}
    if resolved_path.exists():
        with resolved_path.open("r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh)
            if isinstance(loaded, dict):
                raw_data = loaded

    cfg = VaultOSConfig(repo_root=repo_root, **raw_data)

    if env_data_dir := os.environ.get("VAULTOS_DATA_DIR"):
        cfg.storage.data_dir = env_data_dir
    if env_port := os.environ.get("VAULTOS_PORT"):
        try:
            cfg.server.port = int(env_port.strip())
        except ValueError:
            pass
    if env_dev_mode := os.environ.get("VAULTOS_DEV_MODE"):
        cfg.server.dev_mode = env_dev_mode.strip().lower() in {"1", "true", "yes", "on"}
    if env_hindsight := os.environ.get("HINDSIGHT_URL"):
        cfg.memory.hindsight_url = env_hindsight.strip()

    return cfg
