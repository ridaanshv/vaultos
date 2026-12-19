export interface Identity {
  node_id: string;
  tailscale_ip: string;
  hostname: string;
  user_login: string;
  role: 'ADMIN' | 'MEMBER' | 'PUBLIC_FUNNEL' | 'BLOCKED';
  source: string;
}

export interface SpineStatus {
  timestamp: string;
  phase: string;
  identity: Identity;
  host: {
    os: string;
    cpu_percent: number;
    ram_used_percent: number;
    ram_total_gb: number;
    disk_free_gb: number;
    disk_total_gb: number;
    telemetry_source?: 'host_server' | 'client_agent' | 'server_fallback';
    device_hostname?: string;
    server_hostname?: string;
  };
  sqlite: {
    journal_mode: string;
    database_path: string;
    fts5_indexed_docs: number;
    table_count: number;
    table_counts: Record<string, number>;
  };
  obsidian: {
    vault_path: string;
    folders: string[];
  };
  hindsight: {
    reachable: boolean;
    url: string;
    bank_id: string;
    status: string;
    pending_queue: number;
  };
  funnel: {
    status: 'OFF' | 'ACTIVE';
    active_shares: number;
    jailed_prefix: string;
  };
  netlens?: {
    focus_active: boolean;
    focus_remaining_seconds: number;
  };
  vault_tunnel?: {
    active_sessions: number;
  };
  tailremote?: {
    active_sessions: number;
    displays: number;
  };
  pipelines_registered: number;
}

export interface ObsidianNoteSummary {
  id: string;
  relative_path: string;
  folder: string;
  title: string;
  source_module: string;
  created_at: string;
  tailscale_device: string;
  tags: string[];
  hindsight_synced: boolean;
  size_bytes: number;
  preview: string;
}

export interface ObsidianNoteDetail {
  relative_path: string;
  folder: string;
  frontmatter: Record<string, unknown>;
  title: string;
  body: string;
  size_bytes: number;
}

export interface FtsHit {
  item_id: string;
  source_module: string;
  title: string;
  snippet: string;
  tags: string;
  created_at: string;
  rank: number;
}

export interface SearchResponse {
  query: string;
  mode: 'fast' | 'hindsight';
  elapsed_ms: number;
  hindsight_reachable?: boolean;
  fallback: string | null;
  reflection: string | null;
  results: FtsHit[];
}

export interface CommandResponse {
  status: 'ok' | 'upcoming' | 'error' | 'unknown';
  command: string;
  phase?: string;
  title: string;
  message: string;
  data?: Record<string, unknown>;
}

export interface TailnetDevice {
  node_id: string;
  tailscale_ip: string;
  hostname: string;
  user_login: string;
  role: string;
  last_seen_at: string;
  user_agent: string;
  is_online: number;
}

export interface SystemEventItem {
  event_id: string;
  timestamp: string;
  source_module: string;
  event_type: string;
  severity: 'INFO' | 'WARN' | 'CRITICAL';
  payload: Record<string, unknown>;
}

export interface PipelineDefinition {
  id: string;
  name: string;
  trigger: string;
  actions: string[];
  phase: string;
  status: 'ACTIVE' | 'REGISTERED_UPCOMING';
}

export interface HindsightQueueResponse {
  health: {
    reachable: boolean;
    url: string;
    bank_id: string;
    status: string;
  };
  pending_count: number;
  items: Array<{
    queue_id: string;
    bank_id: string;
    content_text: string;
    metadata: Record<string, unknown>;
    status: string;
    created_at: string;
    synced_at: string | null;
  }>;
}

// Home Vault
export interface VaultEntry {
  name: string;
  relative_path: string;
  is_dir: boolean;
  is_mount?: boolean;
  mount_online?: boolean;
  free_bytes?: number | null;
  total_bytes?: number | null;
  size_bytes: number;
  mime_type?: string | null;
  sha256_hash?: string | null;
  modified_at: string;
  file_id?: string | null;
  is_duplicate?: boolean;
}

export interface VaultBridgeStatus {
  live_mode: boolean;
  mounts: Array<{ name: string; online: boolean; path?: string; free_bytes?: number | null; total_bytes?: number | null }>;
  server_url: string | null;
  local_port_3000_online: boolean;
  admin_port?: number | null;
}

export interface VaultTrashItem {
  id: string;
  root: string;
  name: string;
  original_rel_path: string;
  relative_path: string;
  is_dir: boolean;
  size_bytes: number;
  deleted_at: string;
}

export interface VaultPin {
  relative_path: string;
  label: string;
}

export interface VaultSearchHit {
  name: string;
  relative_path: string;
  root: string;
  is_dir: boolean;
  size_bytes: number;
  modified_at: string;
}

export interface VaultTextFile {
  relative_path: string;
  name: string;
  content: string;
  size_bytes: number;
  mtime_ms: number;
}

export interface VaultListResponse {
  path: string;
  breadcrumbs: Array<{ label: string; path: string }>;
  entries: VaultEntry[];
  count: number;
}

export interface MagicFolderStatus {
  magic_root: string;
  running: boolean;
  folders: Record<string, { path: string; file_count: number }>;
  processed_count: number;
  last_scan_at: string | null;
}

// ClipDrop
export interface ClipBridgeStatus {
  live_connected: boolean;
  mode: 'live_api' | 'live_disk' | 'live_offline' | 'internal_sqlite';
  live_dir: string | null;
  server_url: string | null;
  server_online: boolean;
}

export interface ClipItem {
  clip_id: string;
  clip_type: 'TEXT' | 'CODE' | 'URL' | 'IMAGE' | 'FILE' | 'AUDIO';
  title: string | null;
  text_content: string | null;
  file_path: string | null;
  mime_type: string | null;
  size_bytes: number;
  content_hash: string;
  otp_code?: string | null;
  detected_url?: string | null;
  is_otp?: boolean;
  source_node: string;
  is_pinned: number | boolean;
  is_clipboard_auto: number | boolean;
  has_file?: boolean;
  created_at: string;
  expires_at: string | null;
}

export interface ClipQrResponse {
  clip_id: string;
  mode: 'tailnet' | 'funnel';
  url: string;
  local_url?: string;
  qr_svg: string;
  expires_at?: string;
  share_token?: string;
}

// Phase 2: MOD-03 DocForge
export interface DocForgeJob {
  job_id: string;
  job_type: string;
  priority: string;
  status: string;
  input_payload: Record<string, unknown>;
  output_payload: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ExpenseRecord {
  expense_id: string;
  merchant: string;
  amount_inr: number;
  category: string;
  transaction_date: string;
  obsidian_note_path: string | null;
  source_image_path: string | null;
  created_at: string;
}

export interface ExpenseListResponse {
  month: string | null;
  total_inr: number;
  by_category: Record<string, number>;
  expenses: ExpenseRecord[];
  count: number;
}

// Phase 2: MOD-11 VaultGate
export interface VaultGateShare {
  share_id: string;
  token: string;
  share_mode: 'FILE_DOWNLOAD' | 'CLIP_VIEW' | 'UPLOAD_DROPBOX';
  display_title: string;
  target_path: string | null;
  has_pin: boolean;
  max_downloads: number | null;
  download_count: number;
  strip_exif: boolean;
  is_active: boolean;
  created_by_node: string;
  created_at: string;
  expires_at: string;
  local_url: string;
  public_url: string;
  qr_svg?: string;
}

// Phase 3: MOD-05 Watchdog
export interface WatchdogVitals {
  timestamp: string;
  cpu_percent: number;
  cpu_per_core: number[];
  cpu_temp_celsius: number | null;
  ram_used_percent: number;
  ram_total_gb: number;
  swap_used_percent: number;
  disk_vault_free_gb: number;
  disk_vault_total_gb: number;
  disk_smart_healthy: boolean | null;
  disk_smart_status?: 'HEALTHY' | 'UNHEALTHY' | 'UNKNOWN';
  disk_smart_summary: string;
  power_source: 'AC_MAINS' | 'BATTERY_UPS' | 'UNKNOWN';
  battery_percent: number | null;
  power_saver_lockdown: boolean;
  simulated_power_override: boolean;
  lan_gateway_ping_ms: number | null;
  isp_wan_ping_ms: number | null;
  web_terminal_enabled: boolean;
  telemetry_source?: 'host_server' | 'client_agent' | 'server_fallback';
  device_hostname?: string;
  server_hostname?: string;
  device_os?: string;
  client_agent_online?: boolean;
  top_processes?: Array<{ pid: number; name: string; cpu_percent: number; memory_percent: number }>;
}

export interface BackupArchiveItem {
  filename: string;
  size_bytes: number;
  encrypted: boolean;
  modified_at: string;
}

// Phase 3: MOD-06 LAN Device Radar
export interface LanDeviceItem {
  mac_address: string;
  last_ip: string;
  hostname: string | null;
  vendor_oui: string | null;
  custom_label: string | null;
  trust_state: 'TRUSTED_ADMIN' | 'FAMILY_PRESENCE' | 'KNOWN_IOT' | 'UNKNOWN_UNTRUSTED';
  supports_wol: number;
  is_currently_online: number;
  first_seen_at?: string;
  last_seen_at: string;
}

// Phase 3: MOD-07 Dead-Drop
export interface DeadDropStatus {
  initialized: boolean;
  unlocked: boolean;
  expires_in_seconds: number;
  session_ttl_seconds: number;
  secret_count: number;
  scopes: string[];
}

export interface DeadDropSecretMeta {
  secret_id: string;
  project_scope: string;
  secret_key_name: string;
  secret_type: 'KEY_VALUE' | 'DOTENV_BUNDLE' | 'SSH_KEY' | 'RECOVERY_NOTE';
  created_at: string;
  updated_at: string;
  last_accessed_by_node: string | null;
}

// Phase 3: MOD-10 PingHub
export interface PingHubOtpItem {
  ping_id: string;
  otp_code: string;
  sender: string;
  preview: string;
  source_node: string;
  received_at: string;
  expires_in_seconds: number;
}

// Phase 3: MOD-09 DevBridge
export interface DevBridgeRepo {
  repo_name: string;
  path: string;
  remote_add_cmd: string;
  branches: Array<{ branch: string; commit: string; date: string; author: string }>;
  bound_secret_count: number;
}

export interface DevBridgeWorkspacesResponse {
  repos: DevBridgeRepo[];
  context_scopes: Array<{ project_scope: string; file_count: number; bound_secret_count: number }>;
  deaddrop_unlocked: boolean;
}

// Phase 4: MOD-04 NetLens
export interface NetLensFocusState {
  active: boolean;
  remaining_seconds: number;
  expires_at: string | null;
}

export interface NetLensStats {
  total_queries: number;
  blocked_queries: number;
  block_percent: number;
  avg_upstream_latency_ms: number | null;
  isp_wan_ping_ms: number | null;
  focus_mode: NetLensFocusState;
  blocklists: {
    tracker_domains: number;
    focus_domains: number;
    custom_allow: number;
    custom_block_always: number;
    custom_block_focus: number;
    custom_rewrites: number;
  };
  udp_listener: {
    active: boolean;
    host: string | null;
    port: number | null;
    status: string;
  };
  top_blocked_domains: Array<{ domain: string; hits: number }>;
  per_device: Array<{ device: string; total_queries: number; blocked_queries: number }>;
  recent_queries: Array<{
    id: number;
    timestamp: string;
    client_tailscale_ip: string;
    client_hostname: string | null;
    domain: string;
    query_type: string;
    action: 'ALLOWED' | 'BLOCKED_LIST' | 'BLOCKED_FOCUS' | 'LOCAL_REWRITE';
    upstream_latency_ms: number | null;
  }>;
  privacy_redacted: boolean;
}

export interface NetLensRule {
  rule_id: string;
  domain_pattern: string;
  rule_type: 'ALLOW' | 'BLOCK_ALWAYS' | 'BLOCK_FOCUS_MODE' | 'REWRITE_IP';
  target_ip: string | null;
  is_enabled: number;
  created_at: string;
}

// Phase 4: MOD-08 VaultTunnel
export interface VaultTunnelSessionSummary {
  session_id: string;
  url: string;
  title: string;
  status_code: number;
  content_bytes: number;
  link_count: number;
  created_at: string;
  expires_in_seconds: number;
}

export interface VaultTunnelSessionDetail extends VaultTunnelSessionSummary {
  sanitized_html: string;
  markdown_preview: string;
  links: Array<{ text: string; url: string }>;
}

export interface VaultTunnelRuntime {
  mode: 'docker_sidecar' | 'builtin_zero_js_airlock';
  sidecar_status?: 'unconfigured' | 'reachable' | 'unreachable';
  container_configured: boolean;
  container_reachable: boolean;
  container_url: string | null;
}

let _rolePreviewOverride: 'MEMBER' | null = null;

export function setRolePreviewOverride(role: 'MEMBER' | null): void {
  _rolePreviewOverride = role;
}

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== 'undefined' && init?.body instanceof FormData;
  const headers: Record<string, string> = isFormData
    ? { ...((init?.headers as Record<string, string>) ?? {}) }
    : { 'Content-Type': 'application/json', ...((init?.headers as Record<string, string>) ?? {}) };
  if (_rolePreviewOverride) {
    headers['X-VaultOS-Dev-Role'] = _rolePreviewOverride;
  }

  const res = await fetch(url, {
    ...init,
    headers,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === 'string') {
        detail = body.detail;
      }
    } catch {
      // keep status text
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  getWhoAmI: () => apiFetch<Identity>('/api/spine/whoami'),
  getStatus: () => apiFetch<SpineStatus>('/api/spine/status'),
  getDevices: () => apiFetch<{ devices: TailnetDevice[]; count: number }>('/api/spine/devices'),
  getEvents: (limit = 40) =>
    apiFetch<{ events: SystemEventItem[]; count: number }>(`/api/spine/events?limit=${limit}`),
  emitDiagnosticEvent: (payload: { severity: 'INFO' | 'WARN'; event_type: string; message: string }) =>
    apiFetch<{ event: SystemEventItem; daily_digest_updated: boolean }>('/api/spine/events/test', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getPipelines: () => apiFetch<{ pipelines: PipelineDefinition[]; count: number }>('/api/spine/pipelines'),

  getRecentNotes: (folder?: string) => {
    const qs = folder && folder !== 'ALL' ? `?folder=${encodeURIComponent(folder)}` : '';
    return apiFetch<{ notes: ObsidianNoteSummary[]; count: number; folders: string[] }>(
      `/api/memory/obsidian/recent${qs}`
    );
  },
  readNote: (path: string) =>
    apiFetch<ObsidianNoteDetail>(`/api/memory/obsidian/note?path=${encodeURIComponent(path)}`),
  createNote: (payload: { folder: string; title: string; body: string; tags: string[] }) =>
    apiFetch<{ note: ObsidianNoteSummary }>('/api/memory/obsidian/notes', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  reindexObsidian: () =>
    apiFetch<{ indexed: number; message: string }>('/api/memory/obsidian/reindex', {
      method: 'POST',
    }),
  getHindsightQueue: () => apiFetch<HindsightQueueResponse>('/api/memory/hindsight/queue'),
  syncHindsightQueue: () =>
    apiFetch<{
      hindsight_reachable: boolean;
      attempted: number;
      synced: number;
      remaining: number;
      message: string;
    }>('/api/memory/hindsight/sync', { method: 'POST' }),

  searchOmnibar: (q: string, mode: 'fast' | 'hindsight') =>
    apiFetch<SearchResponse>(
      `/api/omnibar/search?q=${encodeURIComponent(q)}&mode=${encodeURIComponent(mode)}`
    ),
  runCommand: (command: string) =>
    apiFetch<CommandResponse>('/api/omnibar/command', {
      method: 'POST',
      body: JSON.stringify({ command }),
    }),

  runFunnelJailSelfTest: async () => {
    const res = await fetch('/api/spine/whoami', {
      headers: { 'Tailscale-Funnel-Request': '?1' },
    });
    const body = await res.json().catch(() => ({}));
    return { status: res.status, body };
  },

  // MOD-01 Home Vault
  listVault: (path = '', sort = 'name', dir: 'asc' | 'desc' = 'asc') =>
    apiFetch<VaultListResponse>(
      `/api/vault/list?path=${encodeURIComponent(path)}&sort=${encodeURIComponent(sort)}&dir=${encodeURIComponent(dir)}`
    ),
  mkdirVault: (path: string) =>
    apiFetch<{ created: boolean; relative_path: string }>('/api/vault/mkdir', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),
  renameVaultEntry: (path: string, newName: string) =>
    apiFetch<{ renamed: boolean; old_path: string; new_path: string; name: string }>('/api/vault/rename', {
      method: 'POST',
      body: JSON.stringify({ path, new_name: newName }),
    }),
  moveVaultEntries: (paths: string[], destDir: string) =>
    apiFetch<{ moved: Array<{ from_path: string; to_path: string }>; count: number }>('/api/vault/move', {
      method: 'POST',
      body: JSON.stringify({ paths, dest_dir: destDir }),
    }),
  deleteVaultBatch: (paths: string[]) =>
    apiFetch<{ deleted: Array<Record<string, unknown>>; errors: Array<{ path: string; error: string }> }>(
      '/api/vault/delete-batch',
      { method: 'POST', body: JSON.stringify({ paths }) }
    ),
  uploadVaultFile: async (
    file: File,
    path = '',
    onProgress?: (pct: number) => void
  ): Promise<{ completed: boolean; file?: Record<string, unknown> }> => {
    const CHUNK_SIZE = 8 * 1024 * 1024;
    if (file.size <= CHUNK_SIZE) {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('path', path);
      const res = await apiFetch<{ completed: boolean; file: Record<string, unknown> }>('/api/vault/upload', {
        method: 'POST',
        body: fd,
      });
      onProgress?.(100);
      return res;
    }
    const uploadId = `u_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    const totalChunks = Math.ceil(file.size / CHUNK_SIZE);
    let lastRes: { completed: boolean; file?: Record<string, unknown> } = { completed: false };
    for (let idx = 0; idx < totalChunks; idx += 1) {
      const slice = file.slice(idx * CHUNK_SIZE, Math.min(file.size, (idx + 1) * CHUNK_SIZE));
      const fd = new FormData();
      fd.append('file', slice, file.name);
      fd.append('path', path);
      fd.append('upload_id', uploadId);
      fd.append('chunk_index', String(idx));
      fd.append('total_chunks', String(totalChunks));
      lastRes = await apiFetch<{ completed: boolean; file?: Record<string, unknown> }>('/api/vault/upload', {
        method: 'POST',
        body: fd,
      });
      onProgress?.(Math.round(((idx + 1) / totalChunks) * 100));
    }
    return lastRes;
  },
  downloadVaultZip: async (paths: string[]) => {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (_rolePreviewOverride) {
      headers['X-VaultOS-Dev-Role'] = _rolePreviewOverride;
    }
    const res = await fetch('/api/vault/zip', {
      method: 'POST',
      headers,
      body: JSON.stringify({ paths }),
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        if (body && typeof body.detail === 'string') detail = body.detail;
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    const blob = await res.blob();
    const disp = res.headers.get('content-disposition') || '';
    const match = disp.match(/filename="?([^";]+)"?/i);
    const filename = match ? match[1] : 'homevault-selection.zip';
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  },
  readVaultText: (path: string) =>
    apiFetch<VaultTextFile>(`/api/vault/text?path=${encodeURIComponent(path)}`),
  saveVaultText: (path: string, content: string, expectedMtimeMs: number | null) =>
    apiFetch<{ saved: boolean; relative_path: string; name: string; size_bytes: number; mtime_ms: number }>(
      '/api/vault/text',
      {
        method: 'PUT',
        body: JSON.stringify({ path, content, expected_mtime_ms: expectedMtimeMs }),
      }
    ),
  deleteVaultFile: (path: string) =>
    apiFetch<{ deleted: boolean; relative_path: string }>(
      `/api/vault/file?path=${encodeURIComponent(path)}`,
      { method: 'DELETE' }
    ),
  listVaultTrash: (root?: string) =>
    apiFetch<{ items: VaultTrashItem[]; count: number }>(
      root ? `/api/vault/trash?root=${encodeURIComponent(root)}` : '/api/vault/trash'
    ),
  restoreVaultTrash: (root: string, id: string) =>
    apiFetch<{ restored: boolean; root: string; restored_path: string }>('/api/vault/trash/restore', {
      method: 'POST',
      body: JSON.stringify({ root, id }),
    }),
  deleteVaultTrashItem: (root: string, id: string) =>
    apiFetch<{ deleted: boolean }>(
      `/api/vault/trash/item?root=${encodeURIComponent(root)}&id=${encodeURIComponent(id)}`,
      { method: 'DELETE' }
    ),
  emptyVaultTrash: (root?: string) =>
    apiFetch<{ emptied: boolean; removed_count: number }>(
      root ? `/api/vault/trash/empty?root=${encodeURIComponent(root)}` : '/api/vault/trash/empty',
      { method: 'DELETE' }
    ),
  searchVaultFiles: (q: string, limit = 100) =>
    apiFetch<{ query: string; results: VaultSearchHit[]; count: number }>(
      `/api/vault/search?q=${encodeURIComponent(q)}&limit=${limit}`
    ),
  listVaultPins: () => apiFetch<{ pins: VaultPin[] }>('/api/vault/pins'),
  addVaultPin: (path: string) =>
    apiFetch<{ pins: VaultPin[] }>('/api/vault/pins', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),
  removeVaultPin: (path: string) =>
    apiFetch<{ pins: VaultPin[] }>(`/api/vault/pins?path=${encodeURIComponent(path)}`, {
      method: 'DELETE',
    }),
  getMagicStatus: () => apiFetch<MagicFolderStatus>('/api/vault/magic-status'),
  getVaultBridgeStatus: () => apiFetch<VaultBridgeStatus>('/api/vault/bridge-status'),

  // ClipDrop
  getClipFeed: (filterType = 'all', limit = 60, q = '', pinnedOnly = false) => {
    const params = new URLSearchParams({
      type: filterType,
      limit: String(limit),
    });
    if (q.trim()) params.set('q', q.trim());
    if (pinnedOnly) params.set('pinned', 'true');
    return apiFetch<{ clips: ClipItem[]; count: number; bridge?: ClipBridgeStatus }>(
      `/api/clipdrop/feed?${params.toString()}`
    );
  },
  getClipLatest: (type = 'all') =>
    apiFetch<{ clip: ClipItem }>(`/api/clipdrop/latest?type=${encodeURIComponent(type)}`),
  dropTextClip: (payload: {
    clip_type: 'AUTO' | 'TEXT' | 'CODE' | 'URL' | 'OTP';
    title?: string;
    text_content: string;
    auto_pipeline?: boolean;
    ttl_seconds?: number | null;
    pinned?: boolean;
  }) =>
    apiFetch<{ clip: ClipItem }>('/api/clipdrop/drop', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  dropFileClip: (
    file: File,
    opts?: { clip_type?: string; title?: string; auto_pipeline?: boolean; ttl_seconds?: number | null; pinned?: boolean }
  ) => {
    const fd = new FormData();
    fd.append('file', file);
    if (opts?.clip_type) fd.append('clip_type', opts.clip_type);
    if (opts?.title) fd.append('title', opts.title);
    if (opts?.auto_pipeline) fd.append('auto_pipeline', 'true');
    if (opts?.ttl_seconds !== undefined && opts?.ttl_seconds !== null) {
      fd.append('ttl_seconds', String(opts.ttl_seconds));
    }
    if (opts?.pinned) fd.append('pinned', 'true');
    return apiFetch<{ clip: ClipItem }>('/api/clipdrop/drop-file', {
      method: 'POST',
      body: fd,
    });
  },
  updateClip: (
    clipId: string,
    payload: { title?: string; pinned?: boolean; ttl_seconds?: number | null; clear_expiry?: boolean }
  ) =>
    apiFetch<{ clip: ClipItem }>(`/api/clipdrop/${encodeURIComponent(clipId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  clearClips: (all = false) =>
    apiFetch<{ cleared: boolean; removed_count: number; remaining_count: number }>(
      `/api/clipdrop/clear?all=${all ? 'true' : 'false'}`,
      { method: 'DELETE' }
    ),
  pinClip: (clipId: string) =>
    apiFetch<{ clip_id: string; is_pinned: boolean }>(`/api/clipdrop/${encodeURIComponent(clipId)}/pin`, {
      method: 'PATCH',
    }),
  deleteClip: (clipId: string) =>
    apiFetch<{ deleted: boolean; clip_id: string }>(`/api/clipdrop/${encodeURIComponent(clipId)}`, {
      method: 'DELETE',
    }),
  getClipQr: (clipId: string, mode: 'tailnet' | 'funnel') =>
    apiFetch<ClipQrResponse>(
      `/api/clipdrop/${encodeURIComponent(clipId)}/qr?mode=${encodeURIComponent(mode)}`
    ),

  // MOD-03 DocForge
  listDocForgeJobs: (limit = 40) =>
    apiFetch<{ jobs: DocForgeJob[]; count: number }>(`/api/docforge/jobs?limit=${limit}`),
  createDocForgeJob: (payload: {
    job_type: string;
    priority?: 'CRITICAL' | 'INTERACTIVE' | 'BATCH_HEAVY';
    input_payload: Record<string, unknown>;
    run_immediately?: boolean;
  }) =>
    apiFetch<{ job: DocForgeJob }>('/api/docforge/jobs', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listExpenses: (month?: string) => {
    const qs = month ? `?month=${encodeURIComponent(month)}` : '';
    return apiFetch<ExpenseListResponse>(`/api/docforge/expenses${qs}`);
  },
  createManualExpense: (payload: {
    merchant: string;
    amount_inr: number;
    category: string;
    raw_text?: string;
  }) =>
    apiFetch<{ expense: Record<string, unknown>; job_id: string }>('/api/docforge/expenses', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // MOD-11 VaultGate
  listVaultGateShares: () =>
    apiFetch<{
      shares: VaultGateShare[];
      count: number;
      active_count: number;
      funnel_cli_status: string;
    }>('/api/vaultgate/shares'),
  createVaultGateShare: (payload: {
    share_mode: 'FILE_DOWNLOAD' | 'CLIP_VIEW' | 'UPLOAD_DROPBOX';
    relative_vault_path?: string;
    clip_id?: string;
    display_title?: string;
    ttl_minutes: number;
    max_downloads: number | null;
    pin?: string | null;
    strip_exif?: boolean;
    max_upload_bytes?: number;
  }) =>
    apiFetch<{ share: VaultGateShare }>('/api/vaultgate/shares', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  revokeVaultGateShare: (shareId: string) =>
    apiFetch<{ revoked: boolean; share_id: string }>(
      `/api/vaultgate/shares/${encodeURIComponent(shareId)}`,
      { method: 'DELETE' }
    ),
  triggerFunnelKillswitch: () =>
    apiFetch<{ revoked_count: number; funnel_disabled: boolean }>('/api/vaultgate/killswitch', {
      method: 'POST',
    }),

  // SPINE-05 Cold Backup
  listBackups: () =>
    apiFetch<{ backups: BackupArchiveItem[]; count: number; pending_main_pc_sync: boolean }>(
      '/api/spine/backup/list'
    ),
  triggerBackup: (passphrase?: string) =>
    apiFetch<{ backup: Record<string, unknown> }>('/api/spine/backup/trigger', {
      method: 'POST',
      body: JSON.stringify({ passphrase: passphrase || null }),
    }),

  // MOD-05 Watchdog
  getWatchdogVitals: (scope?: 'auto' | 'device' | 'server') => {
    const qs = scope ? `?scope=${encodeURIComponent(scope)}` : '';
    return apiFetch<WatchdogVitals>(`/api/watchdog/vitals${qs}`);
  },
  setWatchdogPowerMode: (payload: {
    power_source: 'AC_MAINS' | 'BATTERY_UPS' | 'AUTO';
    battery_percent?: number | null;
  }) =>
    apiFetch<Record<string, unknown>>('/api/watchdog/power-mode', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // MOD-06 LAN Device Radar
  getLanDevices: () =>
    apiFetch<{
      devices: LanDeviceItem[];
      count: number;
      online_count: number;
      family_home: string[];
      last_scan_at: string | null;
      main_pc_mac_configured: boolean;
    }>('/api/lan/devices'),
  scanLanSubnet: () =>
    apiFetch<{ scanned_at: string | null; online_count: number; new_unknown_count: number; scan_failed?: boolean }>('/api/lan/scan', {
      method: 'POST',
    }),
  updateLanDevice: (
    mac: string,
    payload: {
      custom_label?: string;
      trust_state?: LanDeviceItem['trust_state'];
      supports_wol?: boolean;
    }
  ) =>
    apiFetch<{ device: LanDeviceItem }>(`/api/lan/devices/${encodeURIComponent(mac)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  wakeLanDevice: (macAddress?: string) =>
    apiFetch<{ sent: boolean; mac_address: string; broadcast_ip: string; port: number; packet_bytes: number }>(
      '/api/lan/wake-main-pc',
      {
        method: 'POST',
        body: JSON.stringify(macAddress ? { mac_address: macAddress } : {}),
      }
    ),
  sleepMainPc: () =>
    apiFetch<{ sent: boolean; message: string }>('/api/lan/sleep-main-pc', { method: 'POST' }),

  // MOD-07 Dead-Drop
  getDeadDropStatus: () => apiFetch<DeadDropStatus>('/api/deaddrop/status'),
  unlockDeadDrop: (passphrase: string) =>
    apiFetch<DeadDropStatus>('/api/deaddrop/unlock', {
      method: 'POST',
      body: JSON.stringify({ passphrase }),
    }),
  lockDeadDrop: () =>
    apiFetch<{ locked: boolean }>('/api/deaddrop/lock', { method: 'POST' }),
  listDeadDropSecrets: (scope?: string) => {
    const qs = scope ? `?scope=${encodeURIComponent(scope)}` : '';
    return apiFetch<{ secrets: DeadDropSecretMeta[]; count: number; unlocked: boolean }>(
      `/api/deaddrop/secrets${qs}`
    );
  },
  upsertDeadDropSecret: (payload: {
    project_scope: string;
    secret_key_name: string;
    secret_type: DeadDropSecretMeta['secret_type'];
    value: string;
  }) =>
    apiFetch<{ secret: DeadDropSecretMeta }>('/api/deaddrop/secrets', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  revealDeadDropSecret: (secretId: string) =>
    apiFetch<{ secret_id: string; project_scope: string; secret_key_name: string; value: string }>(
      `/api/deaddrop/secrets/${encodeURIComponent(secretId)}/reveal`
    ),
  exportDeadDropDotenv: (scope: string) =>
    apiFetch<{ project_scope: string; count: number; dotenv: string }>(
      `/api/deaddrop/dotenv?scope=${encodeURIComponent(scope)}`
    ),
  deleteDeadDropSecret: (secretId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/deaddrop/secrets/${encodeURIComponent(secretId)}`, {
      method: 'DELETE',
    }),

  // MOD-10 PingHub
  getPingHubActive: () =>
    apiFetch<{ items: PingHubOtpItem[]; count: number; ttl_seconds: number }>('/api/pinghub/active'),
  ingestPingHubOtp: (payload: { sender: string; text: string }) =>
    apiFetch<{ accepted: boolean; otp?: PingHubOtpItem; reason?: string }>('/api/pinghub/ingest', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  dismissPingHubOtp: (pingId: string) =>
    apiFetch<{ dismissed: boolean }>(`/api/pinghub/active/${encodeURIComponent(pingId)}`, {
      method: 'DELETE',
    }),

  // MOD-09 DevBridge
  listDevBridgeWorkspaces: () => apiFetch<DevBridgeWorkspacesResponse>('/api/devbridge/workspaces'),
  initDevBridgeRepo: (repoName: string) =>
    apiFetch<{ repo: { repo_name: string; path: string; remote_add_cmd: string } }>('/api/devbridge/repos', {
      method: 'POST',
      body: JSON.stringify({ repo_name: repoName }),
    }),
  syncDevBridgeContext: (payload: {
    project_scope: string;
    files: Array<{ relative_path: string; content: string }>;
  }) =>
    apiFetch<{ project_scope: string; synced_count: number; obsidian_note_path: string }>(
      '/api/devbridge/sync-context',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  getDevBridgeContext: (projectScope: string) =>
    apiFetch<{
      project_scope: string;
      files: Array<{ relative_path: string; size_bytes: number; sha256: string; content: string }>;
      count: number;
    }>(`/api/devbridge/context/${encodeURIComponent(projectScope)}`),
  getDevBridgeDotenv: (projectScope: string) =>
    apiFetch<{ project_scope: string; count: number; dotenv: string }>(
      `/api/devbridge/dotenv/${encodeURIComponent(projectScope)}`
    ),

  // MOD-04 NetLens
  getNetLensStats: () => apiFetch<NetLensStats>('/api/netlens/stats'),
  setNetLensFocus: (enabled: boolean, durationMinutes = 60) =>
    apiFetch<{ focus_mode: NetLensFocusState }>('/api/netlens/focus', {
      method: 'POST',
      body: JSON.stringify({ enabled, duration_minutes: durationMinutes }),
    }),
  listNetLensRules: () => apiFetch<{ rules: NetLensRule[]; count: number }>('/api/netlens/rules'),
  createNetLensRule: (payload: {
    domain_pattern: string;
    rule_type: NetLensRule['rule_type'];
    target_ip?: string | null;
  }) =>
    apiFetch<{ rule: NetLensRule }>('/api/netlens/rules', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteNetLensRule: (ruleId: string) =>
    apiFetch<{ deleted: boolean; rule_id: string }>(`/api/netlens/rules/${encodeURIComponent(ruleId)}`, {
      method: 'DELETE',
    }),
  testNetLensResolve: (domain: string, queryType: 'A' | 'AAAA' | 'CNAME' | 'TXT' | 'HTTPS' = 'A') =>
    apiFetch<{
      domain: string;
      query_type: string;
      action: string;
      resolved_ip: string | null;
      matched_rule: string;
      upstream_latency_ms: number | null;
    }>('/api/netlens/resolve-test', {
      method: 'POST',
      body: JSON.stringify({ domain, query_type: queryType }),
    }),

  // MOD-08 VaultTunnel
  listTunnelSessions: () =>
    apiFetch<{ sessions: VaultTunnelSessionSummary[]; count: number; runtime: VaultTunnelRuntime }>(
      '/api/tunnel/sessions'
    ),
  getTunnelSession: (sessionId: string) =>
    apiFetch<{ session: VaultTunnelSessionDetail }>(`/api/tunnel/sessions/${encodeURIComponent(sessionId)}`),
  launchTunnelUrl: (url: string) =>
    apiFetch<{ session: VaultTunnelSessionDetail }>('/api/tunnel/launch', {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),
  clipTunnelSession: (sessionId?: string) =>
    apiFetch<{ session_id: string; obsidian_note_path: string; html_snapshot_path: string }>(
      '/api/tunnel/clip-current',
      {
        method: 'POST',
        body: JSON.stringify(sessionId ? { session_id: sessionId } : {}),
      }
    ),
  downloadTunnelToVault: (url: string) =>
    apiFetch<{ file: { file_id: string; relative_path: string; filename: string; size_bytes: number } }>(
      '/api/tunnel/download-to-vault',
      {
        method: 'POST',
        body: JSON.stringify({ url }),
      }
    ),
  closeTunnelSession: (sessionId: string) =>
    apiFetch<{ closed: boolean; session_id: string }>(`/api/tunnel/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    }),

  // TailRemote Desktop
  getRemoteStatus: () => apiFetch<RemoteStatusResponse>('/api/remote/status'),
  refreshRemotePeers: () =>
    apiFetch<{ peers: RemotePeer[]; count: number }>('/api/remote/peers/refresh', {
      method: 'POST',
    }),
  createRemoteSession: (payload: {
    host_id?: string;
    display_id?: string;
    fps?: number;
    mode?: 'maxxing' | 'data_saver';
    view_only?: boolean;
    show_cursor?: boolean;
  }) =>
    apiFetch<{ session: RemoteSessionInfo }>('/api/remote/sessions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateRemoteStream: (
    sessionId: string,
    payload: {
      fps?: number;
      mode?: 'maxxing' | 'data_saver';
      view_only?: boolean;
      show_cursor?: boolean;
    }
  ) =>
    apiFetch<{ session: RemoteSessionInfo }>(`/api/remote/sessions/${encodeURIComponent(sessionId)}/stream`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  switchRemoteDisplay: (sessionId: string, displayId: string) =>
    apiFetch<{ session: RemoteSessionInfo }>(`/api/remote/sessions/${encodeURIComponent(sessionId)}/display`, {
      method: 'POST',
      body: JSON.stringify({ display_id: displayId }),
    }),
  closeRemoteSession: (sessionId: string) =>
    apiFetch<{ closed: boolean; session_id: string }>(`/api/remote/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    }),
  getRemoteClipboard: (hostId = 'local') =>
    apiFetch<{ text: string }>(`/api/remote/clipboard?host_id=${encodeURIComponent(hostId)}`),
  setRemoteClipboard: (text: string, hostId = 'local') =>
    apiFetch<{ ok: boolean; chars: number }>('/api/remote/clipboard', {
      method: 'POST',
      body: JSON.stringify({ text, host_id: hostId }),
    }),
  uploadRemoteFile: async (
    file: File,
    destination: 'downloads' | 'desktop' | 'vault',
    hostId = 'local'
  ) => {
    const form = new FormData();
    form.append('file', file);
    form.append('destination', destination);
    form.append('host_id', hostId);
    return apiFetch<{ file: { name: string; destination: string; path: string; size_bytes: number } }>(
      '/api/remote/files/upload',
      { method: 'POST', body: form }
    );
  },
  wakeRemotePeer: (target: string) =>
    apiFetch<{ ok: boolean; mac: string; relayed: boolean; via: string }>('/api/remote/wake', {
      method: 'POST',
      body: JSON.stringify({ target }),
    }),
};

export interface RemoteDisplay {
  id: string;
  name: string;
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
  pixel_width: number;
  pixel_height: number;
  refresh_rate: number;
  dpi: number;
  primary: boolean;
  is_virtual: boolean;
}

export interface RemoteHostInfo {
  id: string;
  name: string;
  is_local: boolean;
  online: boolean;
  os: string;
  tailscale_ip: string;
  displays: RemoteDisplay[];
  connected_at: string;
}

export interface RemotePeer {
  id: string;
  name: string;
  dns: string;
  os: string;
  ips: string[];
  online: boolean;
  network_path: string;
  native_online: boolean;
  native_url: string | null;
  latency_ms: number | null;
  viewing: boolean;
  mac: string | null;
  last_seen: string;
  agent_online?: boolean;
  agent_id?: string | null;
}

export interface RemoteSessionInfo {
  session_id: string;
  owner_node: string;
  host_id: string;
  host_name: string;
  display_id: string;
  display_name: string;
  fps: number;
  mode: 'maxxing' | 'data_saver';
  view_only: boolean;
  show_cursor: boolean;
  connected: boolean;
  frames_encoded: number;
  bytes_sent: number;
  capture_fps: number;
  avg_encode_ms: number;
  width: number;
  height: number;
  created_at: string;
}

export interface RemoteStatusResponse {
  enabled: boolean;
  input_injection_enabled: boolean;
  same_device: boolean;
  default_fps: number;
  max_sessions: number;
  native_peer_port: number;
  engine: string;
  displays: RemoteDisplay[];
  hosts: RemoteHostInfo[];
  sessions: RemoteSessionInfo[];
  peers: RemotePeer[];
  connect_url: string;
  qr_svg: string;
  agent_script_url?: string;
  agent_install_url?: string;
}
