import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type DeadDropSecretMeta,
  type DeadDropStatus,
} from '../api/client';
import { KeyVaultIcon, LockIcon, RefreshIcon, TrashIcon } from '../components/icons/VaultIcons';

interface DeadDropViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

export const DeadDropView: React.FC<DeadDropViewProps> = ({ isAdmin, onDataMutated }) => {
  const [status, setStatus] = useState<DeadDropStatus | null>(null);
  const [secrets, setSecrets] = useState<DeadDropSecretMeta[]>([]);
  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [passphrase, setPassphrase] = useState('');
  const [scope, setScope] = useState('vaultos');
  const [keyName, setKeyName] = useState('');
  const [secretType, setSecretType] = useState<DeadDropSecretMeta['secret_type']>('KEY_VALUE');
  const [secretValue, setSecretValue] = useState('');
  const [dotenvPreview, setDotenvPreview] = useState<string | null>(null);
  const [unlockDeadlineMs, setUnlockDeadlineMs] = useState<number | null>(null);
  const sessionEpochRef = useRef(0);
  const unlockDeadlineMsRef = useRef<number | null>(null);

  const expireLocalUnlock = useCallback(() => {
    sessionEpochRef.current += 1;
    unlockDeadlineMsRef.current = null;
    setUnlockDeadlineMs(null);
    setRevealed({});
    setDotenvPreview(null);
    setStatus((prev) => (prev ? { ...prev, unlocked: false, expires_in_seconds: 0 } : prev));
  }, []);

  const loadAll = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    const loadEpoch = sessionEpochRef.current;
    setLoading(true);
    setError(null);
    try {
      const [st, sec] = await Promise.all([api.getDeadDropStatus(), api.listDeadDropSecrets()]);
      if (sessionEpochRef.current !== loadEpoch) {
        return;
      }
      setStatus(st);
      setSecrets(sec.secrets);
      if (st.unlocked && st.expires_in_seconds > 0) {
        const deadline = Date.now() + st.expires_in_seconds * 1000;
        unlockDeadlineMsRef.current = deadline;
        setUnlockDeadlineMs(deadline);
      } else {
        sessionEpochRef.current += 1;
        unlockDeadlineMsRef.current = null;
        setUnlockDeadlineMs(null);
        setRevealed({});
        setDotenvPreview(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load Dead-Drop vault.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (unlockDeadlineMs === null) return;
    const remainingMs = unlockDeadlineMs - Date.now();
    if (remainingMs <= 0) {
      expireLocalUnlock();
      return;
    }
    const timeoutId = window.setTimeout(() => {
      expireLocalUnlock();
    }, remainingMs);
    const intervalId = window.setInterval(() => {
      const leftMs = unlockDeadlineMs - Date.now();
      if (leftMs <= 0) {
        expireLocalUnlock();
        return;
      }
      const leftSec = Math.max(0, Math.ceil(leftMs / 1000));
      setStatus((prev) => (prev && prev.unlocked ? { ...prev, expires_in_seconds: leftSec } : prev));
    }, 1000);
    return () => {
      window.clearTimeout(timeoutId);
      window.clearInterval(intervalId);
    };
  }, [unlockDeadlineMs, expireLocalUnlock]);

  const handleUnlock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!passphrase) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.unlockDeadDrop(passphrase);
      setPassphrase('');
      setNotice('Dead-Drop vault unlocked in volatile RAM (15-minute auto-lock active).');
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unlock failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleLock = async () => {
    setBusy(true);
    setError(null);
    expireLocalUnlock();
    try {
      await api.lockDeadDrop();
      setNotice('Dead-Drop vault locked and RAM key wiped.');
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Lock failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveSecret = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scope.trim() || !keyName.trim() || !secretValue) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.upsertDeadDropSecret({
        project_scope: scope.trim(),
        secret_key_name: keyName.trim(),
        secret_type: secretType,
        value: secretValue,
      });
      setKeyName('');
      setSecretValue('');
      setNotice('Secret encrypted with per-record HKDF + AES-256-GCM and stored in SQLite.');
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to store secret.');
    } finally {
      setBusy(false);
    }
  };

  const handleReveal = async (secretId: string) => {
    if (!status?.unlocked || (unlockDeadlineMsRef.current !== null && Date.now() >= unlockDeadlineMsRef.current)) {
      expireLocalUnlock();
      return;
    }
    const reqEpoch = sessionEpochRef.current;
    setError(null);
    try {
      const res = await api.revealDeadDropSecret(secretId);
      if (
        sessionEpochRef.current !== reqEpoch ||
        (unlockDeadlineMsRef.current !== null && Date.now() >= unlockDeadlineMsRef.current)
      ) {
        return;
      }
      if (status.session_ttl_seconds > 0) {
        const nextDeadline = Date.now() + status.session_ttl_seconds * 1000;
        unlockDeadlineMsRef.current = nextDeadline;
        setUnlockDeadlineMs(nextDeadline);
      }
      setRevealed((prev) => ({ ...prev, [secretId]: res.value }));
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to decrypt secret.';
      if (msg.toLowerCase().includes('locked')) {
        expireLocalUnlock();
      }
      setError(msg);
    }
  };

  const handleExportDotenv = async (targetScope: string) => {
    if (!status?.unlocked || (unlockDeadlineMsRef.current !== null && Date.now() >= unlockDeadlineMsRef.current)) {
      expireLocalUnlock();
      return;
    }
    const reqEpoch = sessionEpochRef.current;
    setError(null);
    try {
      const res = await api.exportDeadDropDotenv(targetScope);
      if (
        sessionEpochRef.current !== reqEpoch ||
        (unlockDeadlineMsRef.current !== null && Date.now() >= unlockDeadlineMsRef.current)
      ) {
        return;
      }
      if (status.session_ttl_seconds > 0) {
        const nextDeadline = Date.now() + status.session_ttl_seconds * 1000;
        unlockDeadlineMsRef.current = nextDeadline;
        setUnlockDeadlineMs(nextDeadline);
      }
      setDotenvPreview(res.dotenv || '# No KEY_VALUE or DOTENV_BUNDLE secrets in this scope');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to export .env bundle.';
      if (msg.toLowerCase().includes('locked')) {
        expireLocalUnlock();
      }
      setError(msg);
    }
  };

  const handleDelete = async (secretId: string) => {
    setError(null);
    try {
      await api.deleteDeadDropSecret(secretId);
      setNotice('Encrypted secret deleted.');
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed.');
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel">
        <h1 className="page-title">Dead-Drop Secret Vault (MOD-07)</h1>
        <div className="state-box state-error" style={{ marginTop: 12 }}>
          ADMIN Tailnet identity is required to access Dead-Drop. This module is strictly isolated from MEMBER devices, Obsidian, Hindsight, and VaultGate Funnel.
        </div>
      </section>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Dead-Drop Secret Vault (MOD-07)</h1>
          <p className="page-subtitle">
            Argon2id + AES-256-GCM zero-knowledge vault for API keys, .env bundles, and SSH keys. Isolated from Obsidian, FTS5, Hindsight, and Funnel.
          </p>
        </div>
        <div className="btn-row">
          {status?.unlocked && (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleLock()}>
              <LockIcon size={14} /> Lock Vault Now
            </button>
          )}
          <button type="button" className="btn" onClick={() => void loadAll()}>
            <RefreshIcon size={15} /> Refresh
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
          <strong>Dead-Drop error:</strong> {error}
        </div>
      )}

      {loading && !status ? (
        <div className="state-box">Checking Dead-Drop vault state...</div>
      ) : status && !status.unlocked ? (
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">
              <KeyVaultIcon size={15} /> {status.initialized ? 'Unlock Dead-Drop Vault' : 'Initialize Dead-Drop Vault'}
            </h2>
            <span className="tag-box">LOCKED</span>
          </div>
          <p className="panel-meta" style={{ marginBottom: 12 }}>
            {status.initialized
              ? 'Enter your Master Passphrase to derive the 256-bit Argon2id KEK in volatile RAM (auto-locks after 15 minutes).'
              : 'Set your initial Master Passphrase (minimum 8 characters). It is never stored on disk.'}
          </p>
          <form className="inline-form" onSubmit={(e) => void handleUnlock(e)}>
            <input
              type="password"
              className="input"
              aria-label="Dead-Drop Master Passphrase"
              placeholder="Master Passphrase (min 8 chars)..."
              minLength={8}
              value={passphrase}
              onChange={(e) => setPassphrase(e.target.value)}
              required
            />
            <button type="submit" className="btn btn-primary" disabled={busy || passphrase.length < 8}>
              {busy ? 'Deriving Key...' : status.initialized ? 'Unlock Vault' : 'Initialize & Unlock'}
            </button>
          </form>
        </section>
      ) : status ? (
        <>
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Vault State</div>
              <div className="kpi-value">UNLOCKED</div>
              <div className="panel-meta mono">Auto-lock in {status.expires_in_seconds}s</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Encrypted Secrets</div>
              <div className="kpi-value">{status.secret_count}</div>
              <div className="panel-meta">{status.scopes.length} project scope(s)</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">CLI Pull Command</div>
              <div className="panel-meta mono" style={{ marginTop: 6 }}>
                python backend/cli/vlt.py secret pull --project {scope || 'vaultos'}
              </div>
            </div>
          </div>

          <section className="panel">
            <div className="panel-head">
              <h2 className="panel-title">Store Encrypted Secret</h2>
              <span className="tag-box tag-accent">AES-256-GCM + AAD</span>
            </div>
            <form className="form-stack" onSubmit={(e) => void handleSaveSecret(e)}>
              <div className="inline-form">
                <input
                  className="input mono"
                  aria-label="Project scope"
                  placeholder="Project scope (e.g. hometwin3d)"
                  value={scope}
                  onChange={(e) => setScope(e.target.value)}
                  required
                />
                <input
                  className="input mono"
                  aria-label="Secret key name"
                  placeholder="Key name (e.g. GEMINI_API_KEY)"
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                  required
                />
                <select
                  className="select"
                  style={{ maxWidth: 180 }}
                  aria-label="Secret type"
                  value={secretType}
                  onChange={(e) => setSecretType(e.target.value as DeadDropSecretMeta['secret_type'])}
                >
                  <option value="KEY_VALUE">KEY_VALUE</option>
                  <option value="DOTENV_BUNDLE">DOTENV_BUNDLE</option>
                  <option value="SSH_KEY">SSH_KEY</option>
                  <option value="RECOVERY_NOTE">RECOVERY_NOTE</option>
                </select>
              </div>
              <textarea
                className="textarea mono"
                rows={2}
                aria-label="Secret plaintext value"
                placeholder="Secret value (encrypted before touching SQLite)..."
                value={secretValue}
                onChange={(e) => setSecretValue(e.target.value)}
                required
              />
              <div className="btn-row">
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  Encrypt &amp; Store
                </button>
                {scope.trim() && (
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void handleExportDotenv(scope.trim())}
                  >
                    Export .env ({scope.trim()})
                  </button>
                )}
              </div>
            </form>

            {dotenvPreview !== null && (
              <pre
                className="mono"
                style={{
                  marginTop: 12,
                  padding: 12,
                  background: 'var(--bg-raised)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 4,
                  whiteSpace: 'pre-wrap',
                }}
              >
                {dotenvPreview}
              </pre>
            )}
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2 className="panel-title">Stored Secrets</h2>
              <span className="panel-meta">{secrets.length} record(s)</span>
            </div>
            {secrets.length === 0 ? (
              <div className="state-box">No secrets stored yet. Add an encrypted entry above.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Scope / Key</th>
                      <th>Type</th>
                      <th>Decrypted Value</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {secrets.map((s) => (
                      <tr key={s.secret_id}>
                        <td className="mono">
                          <strong>{s.project_scope}</strong> / {s.secret_key_name}
                        </td>
                        <td><span className="tag-box">{s.secret_type}</span></td>
                        <td className="mono" style={{ maxWidth: 280, wordBreak: 'break-all' }}>
                          {revealed[s.secret_id] ? revealed[s.secret_id] : '••••••••••••'}
                        </td>
                        <td>
                          <div className="btn-row">
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => void handleReveal(s.secret_id)}
                            >
                              Reveal
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm"
                              aria-label={`Delete secret ${s.secret_key_name}`}
                              onClick={() => void handleDelete(s.secret_id)}
                            >
                              <TrashIcon size={13} /> Delete
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      ) : null}
    </>
  );
};
