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
    home_vault_roots: dict[str, str] = Field(default_factory=dict)
    home_vault_server_url: str = ""
    clipdrop_live_dir: str = ""
    clipdrop_server_url: str = ""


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


class HomeVaultAdminConfig(BaseModel):
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8481
    mount_dir: str = ""


class TailRemoteConfig(BaseModel):
    enabled: bool = True
    enable_input_injection: bool = True
    default_fps: int = 30
    max_sessions: int = 4
    max_width: int = 1920
    max_height: int = 1080
    jpeg_quality_maxxing: int = 78
    jpeg_quality_saver: int = 50
    native_peer_port: int = 7443
    enable_peer_probes: bool = True


class VaultOSConfig(BaseModel):
    repo_root: Path
    config_file_path: Path | None = None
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
    home_vault_admin: HomeVaultAdminConfig = Field(default_factory=HomeVaultAdminConfig)
    tailremote: TailRemoteConfig = Field(default_factory=TailRemoteConfig)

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
    def configured_vault_roots(self) -> dict[str, Path]:
        return {
            name.strip(): Path(str(raw).strip())
            for name, raw in self.storage.home_vault_roots.items()
            if name.strip() and str(raw).strip()
        }

    @property
    def primary_vault_mount_name(self) -> str | None:
        roots = self.configured_vault_roots
        if not roots:
            return None
        return "VaultFiles" if "VaultFiles" in roots else next(iter(roots))

    @property
    def home_vault_path(self) -> Path:
        mount = self.primary_vault_mount_name
        if mount:
            return self.configured_vault_roots[mount]
        return self.data_dir_path / "storage" / "HomeVault"

    @property
    def downloads_vault_path(self) -> Path:
        return self.home_vault_path / "Downloads"

    @property
    def clipdrop_live_path(self) -> Path | None:
        raw = self.storage.clipdrop_live_dir.strip()
        return Path(raw) if raw else None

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
        if self.clipdrop_live_path is not None:
            return self.clipdrop_live_path / "data" / "blobs"
        return self.data_dir_path / "clipdrop"

    @property
    def allowed_media_roots(self) -> list[Path]:
        candidates: list[Path] = [
            self.data_dir_path,
            self.docforge_output_path,
            self.clipdrop_storage_path,
            self.home_vault_path,
            *self.configured_vault_roots.values(),
        ]
        resolved: list[Path] = []
        seen: set[str] = set()
        for path in candidates:
            try:
                r = path.resolve()
                key = str(r).lower()
                if key not in seen:
                    seen.add(key)
                    resolved.append(r)
            except OSError:
                continue
        return resolved

    def resolve_vault_source(self, rel_path: str) -> Path:
        clean = rel_path.strip().replace("\\", "/").lstrip("/")
        roots = self.configured_vault_roots
        if not roots:
            return self.home_vault_path / clean if clean else self.home_vault_path
        mount_name, _, sub_rel = clean.partition("/")
        if mount_name in roots:
            base = roots[mount_name]
            return base / sub_rel if sub_rel else base
        primary = self.primary_vault_mount_name
        if primary and clean:
            fallback = roots[primary] / clean
            if fallback.exists():
                return fallback
        raise FileNotFoundError(f"Unknown Home Vault mount: {mount_name or '/'}")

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
    def home_vault_admin_auth_path(self) -> Path:
        return self.data_dir_path / "homevault_admin_auth.json"

    @property
    def home_vault_pins_path(self) -> Path:
        return self.data_dir_path / "homevault_pins.json"

    @property
    def frontend_dist_path(self) -> Path:
        return (self.repo_root / "frontend" / "dist").resolve()

    def ensure_directories(self) -> None:
        self.data_dir_path.mkdir(parents=True, exist_ok=True)
        self.obsidian_vault_path.mkdir(parents=True, exist_ok=True)
        for folder in OBSIDIAN_FOLDERS:
            (self.obsidian_vault_path / folder).mkdir(parents=True, exist_ok=True)

        roots = self.configured_vault_roots
        if not roots:
            self.home_vault_path.mkdir(parents=True, exist_ok=True)
            (self.home_vault_path / "Shared").mkdir(parents=True, exist_ok=True)
            self.downloads_vault_path.mkdir(parents=True, exist_ok=True)
        else:
            shared_root = roots.get("Shared")
            if shared_root and shared_root.parent.exists():
                try:
                    shared_root.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
            if self.home_vault_path.exists():
                try:
                    self.downloads_vault_path.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass

        self.magic_root_path.mkdir(parents=True, exist_ok=True)
        for sub in MAGIC_SUBFOLDERS:
            (self.magic_root_path / sub).mkdir(parents=True, exist_ok=True)

        if self.clipdrop_live_path is None:
            self.clipdrop_storage_path.mkdir(parents=True, exist_ok=True)
        elif self.clipdrop_live_path.exists():
            try:
                self.clipdrop_storage_path.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

        for d in (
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

    cfg = VaultOSConfig(repo_root=repo_root, config_file_path=resolved_path, **raw_data)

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
    if env_hv_admin_port := os.environ.get("VAULTOS_HOMEVAULT_ADMIN_PORT"):
        try:
            cfg.home_vault_admin.port = int(env_hv_admin_port.strip())
        except ValueError:
            pass
    if env_hv_admin_enabled := os.environ.get("VAULTOS_HOMEVAULT_ADMIN_ENABLED"):
        cfg.home_vault_admin.enabled = env_hv_admin_enabled.strip().lower() in {"1", "true", "yes", "on"}

    return cfg
