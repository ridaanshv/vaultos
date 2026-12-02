import React from 'react';
import type { SpineStatus } from '../api/client';

interface RoadmapViewProps {
  status: SpineStatus | null;
}

const ROADMAP_MODULES = [
  { id: 'MOD-01', name: 'Home Vault v2', phase: 'LIVE (Phase 2)', live: true, table: 'vault_files', scope: 'Chunked resumable uploads, SHA-256 deduplication, HTTP Range streaming, and Magic Folders watcher.' },
  { id: 'MOD-02', name: 'ClipDrop v2', phase: 'LIVE (Phase 2)', live: true, table: 'clips', scope: 'Cross-device dropzone, 30-day Clipboard Time Machine, dual-mode QR handoff, and voice-memo inbox.' },
  { id: 'MOD-03', name: 'DocForge Workstation', phase: 'LIVE (Phase 2)', live: true, table: 'docforge_jobs', scope: 'Async PDF merge/split/compress, local WinRT OCR, background removal, SnapReceipt, and SSRF-guarded LinkRot.' },
  { id: 'MOD-11', name: 'VaultGate Funnel Airlock', phase: 'LIVE (Phase 2)', live: true, table: 'vaultgate_shares', scope: 'Dynamic /public/s/<token> Funnel mount, TTL + max-download burn limits, PIN lock, EXIF scrubbing, and Reverse DropBox.' },
  { id: 'MOD-05', name: 'Watchdog Blackbox', phase: 'LIVE (Phase 3)', live: true, table: 'watchdog_metrics', scope: 'Thermal, UPS/battery power-cut throttling, SMART health, SPINE-05 encrypted cold backups, and ADMIN WebSocket shell.' },
  { id: 'MOD-06', name: 'LAN Device Radar', phase: 'LIVE (Phase 3)', live: true, table: 'lan_devices', scope: 'Local subnet ARP scanner, presence timeline, unknown-MAC alerts, and Layer-2 Wake-on-LAN.' },
  { id: 'MOD-07', name: 'Dead-Drop Secret Vault', phase: 'LIVE (Phase 3)', live: true, table: 'deaddrop_secrets', scope: 'Argon2id + AES-256-GCM encrypted store isolated from Obsidian, FTS5, Hindsight, and Funnel + vlt CLI.' },
  { id: 'MOD-09', name: 'DevBridge Workspace Sync', phase: 'LIVE (Phase 3)', live: true, table: 'system_events', scope: 'Two-PC bare Git mirror, Antigravity context sync, and Dead-Drop .env injection.' },
  { id: 'MOD-10', name: 'PingHub OTP Relay', phase: 'LIVE (Phase 3)', live: true, table: 'RAM-only (60s TTL)', scope: 'Ephemeral in-memory Android OTP parser and desktop SSE toast broadcaster.' },
  { id: 'MOD-04', name: 'NetLens DNS Sinkhole', phase: 'LIVE (Phase 4)', live: true, table: 'netlens_queries', scope: 'Tailnet DNS sinkhole, DoH resolver, per-device query analytics, and Focus-Mode shield.' },
  { id: 'MOD-08', name: 'VaultTunnel Browser', phase: 'LIVE (Phase 4)', live: true, table: 'Ephemeral RAM / Docker', scope: 'Sandboxed remote browser routed through NetLens with 1-click Obsidian clipper and safe Home Vault downloads.' },
];

export const RoadmapView: React.FC<RoadmapViewProps> = ({ status }) => {
  const counts = status?.sqlite.table_counts ?? {};

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">VaultOS Module Registry (All 11 Modules Live)</h1>
          <p className="page-subtitle">
            All 11 VaultOS modules, all 5 System Spine services, and all 3 Shared Memory tiers are live in v1.0.0.
          </p>
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Provisioned Modules &amp; Schema Readiness</h2>
          <span className="panel-meta">11 of 11 Modules Live (v1.0.0)</span>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Module</th>
                <th>Status</th>
                <th>Primary SQLite Table</th>
                <th>Current Rows</th>
                <th>Scope</th>
              </tr>
            </thead>
            <tbody>
              {ROADMAP_MODULES.map((m) => (
                <tr key={m.id}>
                  <td>
                    <span className="mono">{m.id}</span> <strong>{m.name}</strong>
                  </td>
                  <td>
                    <span className={`tag-box ${m.live ? 'tag-accent' : ''}`}>{m.phase}</span>
                  </td>
                  <td className="mono">{m.table}</td>
                  <td className="mono">{m.table in counts ? counts[m.table] : 'N/A'}</td>
                  <td>{m.scope}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
};
