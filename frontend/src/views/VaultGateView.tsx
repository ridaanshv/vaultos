import React, { useCallback, useEffect, useState } from 'react';
import { api, type VaultGateShare } from '../api/client';
import {
  LinkShareIcon,
  LockIcon,
  PlusIcon,
  RefreshIcon,
  ShieldIcon,
  TrashIcon,
} from '../components/icons/VaultIcons';
import {
  VaultGateShareDialog,
  type ShareDialogTarget,
} from '../components/vaultgate/VaultGateShareDialog';

interface VaultGateViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

export const VaultGateView: React.FC<VaultGateViewProps> = ({ isAdmin, onDataMutated }) => {
  const [shares, setShares] = useState<VaultGateShare[]>([]);
  const [activeCount, setActiveCount] = useState(0);
  const [cliStatus, setCliStatus] = useState('OFF');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [shareTarget, setShareTarget] = useState<ShareDialogTarget | null>(null);

  const loadShares = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await api.listVaultGateShares();
      setShares(res.shares);
      setActiveCount(res.active_count);
      setCliStatus(res.funnel_cli_status);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load VaultGate shares.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadShares();
  }, [loadShares]);

  const handleRevoke = async (shareId: string) => {
    setError(null);
    setNotice(null);
    try {
      await api.revokeVaultGateShare(shareId);
      setNotice(`Share ${shareId} revoked.`);
      await loadShares();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Revoke failed.');
    }
  };

  const handleKillswitch = async () => {
    setError(null);
    setNotice(null);
    try {
      const res = await api.triggerFunnelKillswitch();
      setNotice(`Emergency Kill-Switch executed. Revoked ${res.revoked_count} active share(s) and closed Funnel.`);
      await loadShares();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Kill-switch failed.');
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel">
        <h1 className="page-title">VaultGate Funnel Airlock (MOD-11)</h1>
        <div className="state-box state-error" style={{ marginTop: 12 }}>
          ADMIN role is required to manage Tailscale Funnel shares and emergency teardown.
        </div>
      </section>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">VaultGate Funnel Airlock (MOD-11)</h1>
          <p className="page-subtitle">
            Ephemeral 22-character Base62 links jailed strictly to <code className="mono">/public/s/&lt;token&gt;</code> with mandatory TTL, burn limits, scrypt PIN lockout, EXIF scrubbing, and Reverse DropBox uploads.
          </p>
        </div>
        <div className="btn-row">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() =>
              setShareTarget({
                mode: 'UPLOAD_DROPBOX',
                label: 'Guest File DropBox',
              })
            }
          >
            <PlusIcon size={14} /> Create Reverse DropBox
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => void handleKillswitch()}
          >
            <ShieldIcon size={14} /> Emergency Funnel Kill-Switch
          </button>
          <button type="button" className="btn" onClick={() => void loadShares()}>
            <RefreshIcon size={14} /> Refresh
          </button>
        </div>
      </div>

      {notice && (
        <div className="notice-bar" role="status">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>VaultGate error:</strong> {error}
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Active Funnel Shares</div>
          <div className="kpi-value">{activeCount}</div>
          <div className="panel-meta">Auto-teardown when count hits 0</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Total Shares Issued</div>
          <div className="kpi-value">{shares.length}</div>
          <div className="panel-meta">Audit retained in SQLite</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Tailscale Funnel CLI</div>
          <div className="kpi-value" style={{ fontSize: '1.1rem' }}>
            {cliStatus}
          </div>
          <div className="panel-meta mono">/public/s/* jailed</div>
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Active &amp; Historical Shares</h2>
          <span className="panel-meta">{shares.length} record(s)</span>
        </div>

        {loading ? (
          <div className="state-box">Loading VaultGate shares...</div>
        ) : shares.length === 0 ? (
          <div className="state-box">
            <strong>No VaultGate shares created yet.</strong> Share a file from Home Vault, a clip from ClipDrop, or click Create Reverse DropBox above.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Title / Mode</th>
                  <th>Status &amp; Security</th>
                  <th>Usage</th>
                  <th>Expires</th>
                  <th>Link &amp; Actions</th>
                </tr>
              </thead>
              <tbody>
                {shares.map((s) => (
                  <tr key={s.share_id}>
                    <td>
                      <strong>{s.display_title}</strong>
                      <div className="panel-meta mono">{s.share_mode} | {s.token}</div>
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <span className={`tag-box ${s.is_active ? 'tag-accent' : ''}`}>
                          {s.is_active ? 'ACTIVE' : 'EXPIRED / REVOKED'}
                        </span>
                        {s.has_pin && (
                          <span className="tag-box">
                            <LockIcon size={11} /> PIN
                          </span>
                        )}
                        {s.strip_exif && <span className="tag-box">EXIF SCRUB</span>}
                      </div>
                    </td>
                    <td className="mono">
                      {s.download_count} / {s.max_downloads ?? 'INF'}
                    </td>
                    <td className="mono">{s.expires_at}</td>
                    <td>
                      <div className="btn-row">
                        <a
                          className="btn btn-sm"
                          href={s.local_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          <LinkShareIcon size={13} /> Open Card
                        </a>
                        {s.is_active && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleRevoke(s.share_id)}
                          >
                            <TrashIcon size={13} /> Revoke
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <VaultGateShareDialog
        open={Boolean(shareTarget)}
        target={shareTarget}
        onClose={() => setShareTarget(null)}
        onCreated={() => {
          void loadShares();
          onDataMutated();
        }}
      />
    </>
  );
};
