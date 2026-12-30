import React from 'react';
import type { SpineStatus } from '../api/client';

interface RoadmapViewProps {
  status: SpineStatus | null;
}

const SYSTEM_SERVICES = [
  { id: 'home-vault', name: 'Home Vault', status: 'ACTIVE', table: 'vault_files', scope: 'Multi-root in-place file explorer, chunked uploads, SHA-256 deduplication, HTTP Range streaming, and Magic Folders.' },
  { id: 'clipdrop', name: 'ClipDrop', status: 'ACTIVE', table: 'clips', scope: 'Live cross-device dropzone synced with standalone ClipDrop, 30-day clipboard history, QR handoff, and voice memos.' },
  { id: 'docforge', name: 'DocForge Workstation', status: 'ACTIVE', table: 'docforge_jobs', scope: 'Async PDF merge/split/compress, local WinRT OCR, background removal, SnapReceipt, and SSRF-guarded LinkRot.' },
  { id: 'vaultgate', name: 'VaultGate Funnel Airlock', status: 'ACTIVE', table: 'vaultgate_shares', scope: 'Dynamic /public/s/<token> Funnel mount, TTL and max-download burn limits, PIN lock, EXIF scrubbing, and Reverse DropBox.' },
  { id: 'watchdog', name: 'Watchdog Blackbox', status: 'ACTIVE', table: 'watchdog_metrics', scope: 'Thermal, UPS/battery power-cut throttling, SMART health, encrypted cold backups, and ADMIN WebSocket shell.' },
  { id: 'lan-radar', name: 'LAN Device Radar', status: 'ACTIVE', table: 'lan_devices', scope: 'Local subnet ARP scanner, presence timeline, unknown-MAC alerts, and Layer-2 Wake-on-LAN.' },
  { id: 'deaddrop', name: 'Dead-Drop Secret Vault', status: 'ACTIVE', table: 'deaddrop_secrets', scope: 'Argon2id + AES-256-GCM encrypted store isolated from Obsidian, FTS5, Hindsight, and Funnel + vlt CLI.' },
  { id: 'devbridge', name: 'DevBridge Workspace Sync', status: 'ACTIVE', table: 'system_events', scope: 'Two-PC bare Git mirror, Antigravity context sync, and Dead-Drop .env injection.' },
  { id: 'pinghub', name: 'PingHub OTP Relay', status: 'ACTIVE', table: 'RAM-only (60s TTL)', scope: 'Ephemeral in-memory Android OTP parser and desktop SSE toast broadcaster.' },
  { id: 'netlens', name: 'NetLens DNS Shield', status: 'ACTIVE', table: 'netlens_queries', scope: 'Tailnet DNS sinkhole, DoH resolver, per-device query analytics, and Focus-Mode shield.' },
  { id: 'vaulttunnel', name: 'VaultTunnel Browser', status: 'ACTIVE', table: 'Ephemeral RAM', scope: 'Sandboxed remote browser routed through NetLens with 1-click Obsidian clipper and safe Home Vault downloads.' },
  { id: 'vaultdesk', name: 'VaultDesk Remote Desktop', status: 'ACTIVE', table: 'Ephemeral RAM', scope: 'Private multi-PC remote desktop streaming with VaultDesk v1 binary input (0x10-0x15), display switching, clipboard sync, file drop, and Wake-on-LAN.' },
];

export const RoadmapView: React.FC<RoadmapViewProps> = ({ status }) => {
  const counts = status?.sqlite.table_counts ?? {};

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">System Services &amp; Storage</h1>
          <p className="page-subtitle">
            Live status and SQLite storage metrics across all 12 VaultOS services in v1.0.0.
          </p>
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Active Services &amp; Schema Storage</h2>
          <span className="panel-meta">12 of 12 Services Active (v1.0.0)</span>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Service</th>
                <th>Status</th>
                <th>Primary SQLite Table</th>
                <th>Current Rows</th>
                <th>Capabilities</th>
              </tr>
            </thead>
            <tbody>
              {SYSTEM_SERVICES.map((m) => (
                <tr key={m.id}>
                  <td>
                    <strong>{m.name}</strong>
                  </td>
                  <td>
                    <span className="tag-box tag-accent">{m.status}</span>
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
