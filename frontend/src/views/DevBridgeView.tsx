import React, { useCallback, useEffect, useState } from 'react';
import {
  api,
  type DevBridgeWorkspacesResponse,
  type PingHubOtpItem,
} from '../api/client';
import { BellIcon, GitBranchIcon, RefreshIcon } from '../components/icons/VaultIcons';

interface DevBridgeViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

type BridgeTab = 'repos' | 'context' | 'pinghub';

export const DevBridgeView: React.FC<DevBridgeViewProps> = ({ isAdmin, onDataMutated }) => {
  const [tab, setTab] = useState<BridgeTab>('repos');
  const [workspaces, setWorkspaces] = useState<DevBridgeWorkspacesResponse | null>(null);
  const [otps, setOtps] = useState<PingHubOtpItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [repoName, setRepoName] = useState('');
  const [ctxScope, setCtxScope] = useState('');
  const [ctxPath, setCtxPath] = useState('');
  const [ctxContent, setCtxContent] = useState('');
  const [dotenvText, setDotenvText] = useState<string | null>(null);

  const [testSender, setTestSender] = useState('');
  const [testText, setTestText] = useState('');

  const loadAll = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [ws, ph] = await Promise.all([api.listDevBridgeWorkspaces(), api.getPingHubActive()]);
      setWorkspaces(ws);
      setOtps(ph.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load DevBridge & PingHub.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleInitRepo = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!repoName.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.initDevBridgeRepo(repoName.trim());
      setRepoName('');
      setNotice(`Bare Git mirror ready: ${res.repo.remote_add_cmd}`);
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to initialize bare repository.');
    } finally {
      setBusy(false);
    }
  };

  const handleSyncContext = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ctxScope.trim() || !ctxPath.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.syncDevBridgeContext({
        project_scope: ctxScope.trim(),
        files: [{ relative_path: ctxPath.trim(), content: ctxContent }],
      });
      setNotice(`Synced ${res.synced_count} file(s) to ${res.project_scope} and logged ${res.obsidian_note_path}.`);
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Context sync failed.');
    } finally {
      setBusy(false);
    }
  };

  const handlePullDotenv = async (scope: string) => {
    setError(null);
    try {
      const res = await api.getDevBridgeDotenv(scope);
      setDotenvText(res.dotenv || `# No secrets bound to ${scope}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unlock Dead-Drop first to export bound .env.');
    }
  };

  const handleSendTestOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.ingestPingHubOtp({ sender: testSender.trim() || 'Android', text: testText });
      if (res.accepted && res.otp) {
        setNotice(`Extracted OTP ${res.otp.otp_code} into 60s RAM cache and broadcasted SSE toast.`);
      } else {
        setNotice('Notification parsed: no 4 to 8 digit OTP found.');
      }
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to ingest test OTP.');
    } finally {
      setBusy(false);
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel">
        <h1 className="page-title">DevBridge &amp; PingHub</h1>
        <div className="state-box state-error" style={{ marginTop: 12 }}>
          ADMIN role is required to manage DevBridge bare Git mirrors, Antigravity context sync, and PingHub OTP relay.
        </div>
      </section>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">DevBridge &amp; PingHub</h1>
          <p className="page-subtitle">
            Two-PC bare Git mirrors, Antigravity context synchronization, Dead-Drop .env binding, and 60-second RAM-only Android OTP relay.
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void loadAll()}>
          <RefreshIcon size={15} /> Refresh
        </button>
      </div>

      {notice && (
        <div className="notice-bar" role="status">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>DevBridge error:</strong> {error}
        </div>
      )}

      <section className="panel">
        <div className="panel-head">
          <div className="seg-tabs" role="tablist" aria-label="DevBridge and PingHub tabs">
            <button type="button" role="tab" aria-selected={tab === 'repos'} className="seg-tab" onClick={() => setTab('repos')}>
              Bare Git Mirrors &amp; .env
            </button>
            <button type="button" role="tab" aria-selected={tab === 'context'} className="seg-tab" onClick={() => setTab('context')}>
              Antigravity Context Sync
            </button>
            <button type="button" role="tab" aria-selected={tab === 'pinghub'} className="seg-tab" onClick={() => setTab('pinghub')}>
              PingHub 60s OTP Relay ({otps.length})
            </button>
          </div>
        </div>

        {loading && !workspaces ? (
          <div className="state-box">Loading DevBridge workspaces...</div>
        ) : tab === 'repos' ? (
          <div className="form-stack">
            <form className="inline-form" onSubmit={(e) => void handleInitRepo(e)}>
              <input
                className="input mono"
                aria-label="New bare Git repository name"
                placeholder="Repository slug (e.g. hometwin3d)"
                value={repoName}
                onChange={(e) => setRepoName(e.target.value)}
                required
              />
              <button type="submit" className="btn btn-primary" disabled={busy || !repoName.trim()}>
                <GitBranchIcon size={14} /> Init Bare Repo
              </button>
            </form>

            {workspaces && workspaces.repos.length > 0 ? (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Repository</th>
                      <th>Branches</th>
                      <th>Dead-Drop Keys</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {workspaces.repos.map((r) => (
                      <tr key={r.repo_name}>
                        <td>
                          <strong className="mono">{r.repo_name}.git</strong>
                          <div className="panel-meta mono">{r.remote_add_cmd}</div>
                        </td>
                        <td className="mono">
                          {r.branches.length > 0 ? r.branches.map((b) => `${b.branch} (${b.commit})`).join(', ') : 'Empty bare repo'}
                        </td>
                        <td className="mono">{r.bound_secret_count} key(s)</td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handlePullDotenv(r.repo_name)}
                          >
                            Pull .env
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="state-box">No bare Git mirrors created yet. Initialize a repository slug above.</div>
            )}

            {dotenvText !== null && (
              <pre
                className="mono"
                style={{
                  padding: 12,
                  background: 'var(--bg-raised)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 4,
                  whiteSpace: 'pre-wrap',
                }}
              >
                {dotenvText}
              </pre>
            )}
          </div>
        ) : tab === 'context' ? (
          <form className="form-stack" onSubmit={(e) => void handleSyncContext(e)}>
            <div className="inline-form">
              <input
                className="input mono"
                aria-label="Context project scope"
                placeholder="Project scope (e.g. vaultos)"
                value={ctxScope}
                onChange={(e) => setCtxScope(e.target.value)}
                required
              />
              <input
                className="input mono"
                aria-label="Relative markdown filename"
                placeholder="Relative path (e.g. RULES.md)"
                value={ctxPath}
                onChange={(e) => setCtxPath(e.target.value)}
                required
              />
            </div>
            <textarea
              className="textarea mono"
              rows={4}
              aria-label="Antigravity context markdown content"
              placeholder="Paste project rules, spec notes, or Antigravity prompt context to sync across PCs..."
              value={ctxContent}
              onChange={(e) => setCtxContent(e.target.value)}
              required
            />
            <div>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                Push Context Snapshot
              </button>
            </div>
          </form>
        ) : (
          <div className="form-stack">
            <p className="panel-meta">
              Point Tasker / MacroDroid on Android to <code className="mono">POST /api/pinghub/ingest</code> over Tailscale. OTPs live strictly in volatile RAM for 60 seconds and are never written to SQLite, Obsidian, or Hindsight.
            </p>
            <form className="form-stack" onSubmit={(e) => void handleSendTestOtp(e)}>
              <div className="inline-form">
                <input
                  className="input"
                  style={{ maxWidth: 200 }}
                  aria-label="Test OTP sender"
                  placeholder="Sender name"
                  value={testSender}
                  onChange={(e) => setTestSender(e.target.value)}
                />
                <input
                  className="input"
                  aria-label="Test Android notification text"
                  placeholder="Paste notification text containing an OTP..."
                  value={testText}
                  onChange={(e) => setTestText(e.target.value)}
                  required
                />
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  <BellIcon size={14} /> Send Test Android OTP
                </button>
              </div>
            </form>

            {otps.length > 0 ? (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>OTP Code</th>
                      <th>Sender</th>
                      <th>Expires In</th>
                      <th>Preview</th>
                    </tr>
                  </thead>
                  <tbody>
                    {otps.map((o) => (
                      <tr key={o.ping_id}>
                        <td className="mono"><strong>{o.otp_code}</strong></td>
                        <td>{o.sender}</td>
                        <td className="mono">{o.expires_in_seconds}s</td>
                        <td>{o.preview}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="state-box">No active OTPs in RAM (60-second TTL). Send a test webhook above to verify live SSE delivery.</div>
            )}
          </div>
        )}
      </section>
    </>
  );
};
