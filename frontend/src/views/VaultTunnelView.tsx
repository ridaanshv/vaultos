import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type VaultTunnelRuntime,
  type VaultTunnelSessionDetail,
  type VaultTunnelSessionSummary,
} from '../api/client';
import { DownloadIcon, GlobeIcon, RefreshIcon, TrashIcon } from '../components/icons/VaultIcons';

interface VaultTunnelViewProps {
  isAdmin: boolean;
  initialUrl?: string | null;
  onConsumeInitialUrl?: () => void;
  onDataMutated: () => void;
}

type ViewerTab = 'preview' | 'markdown' | 'links';

export const VaultTunnelView: React.FC<VaultTunnelViewProps> = ({
  isAdmin,
  initialUrl,
  onConsumeInitialUrl,
  onDataMutated,
}) => {
  const [sessions, setSessions] = useState<VaultTunnelSessionSummary[]>([]);
  const [runtime, setRuntime] = useState<VaultTunnelRuntime | null>(null);
  const [activeSession, setActiveSession] = useState<VaultTunnelSessionDetail | null>(null);
  const [viewerTab, setViewerTab] = useState<ViewerTab>('preview');

  const [urlInput, setUrlInput] = useState('https://example.com');
  const [downloadUrl, setDownloadUrl] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const selectGenRef = useRef(0);
  const listGenRef = useRef(0);
  const pendingSelectIdRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      selectGenRef.current += 1;
      listGenRef.current += 1;
    };
  }, []);

  const loadSessions = useCallback(async () => {
    const listGen = ++listGenRef.current;
    if (!isAdmin) {
      if (listGen === listGenRef.current) {
        setLoading(false);
      }
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await api.listTunnelSessions();
      if (listGen !== listGenRef.current) return;
      setSessions(res.sessions);
      setRuntime(res.runtime);
    } catch (err) {
      if (listGen !== listGenRef.current) return;
      setError(err instanceof Error ? err.message : 'Unable to load VaultTunnel sessions.');
    } finally {
      if (listGen === listGenRef.current) {
        setLoading(false);
      }
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  const launchTarget = useCallback(
    async (targetUrl: string) => {
      const clean = targetUrl.trim();
      if (!clean) return;
      pendingSelectIdRef.current = null;
      const gen = ++selectGenRef.current;
      setBusy(true);
      setError(null);
      setNotice(null);
      try {
        const res = await api.launchTunnelUrl(clean);
        if (gen === selectGenRef.current) {
          setActiveSession(res.session);
          setUrlInput(res.session.url);
          setNotice(`Isolated session ready for ${res.session.url} (zero-JS airlock + NetLens filtered).`);
        }
        await loadSessions();
        onDataMutated();
      } catch (err) {
        if (gen === selectGenRef.current) {
          setError(err instanceof Error ? err.message : 'VaultTunnel navigation failed.');
        }
      } finally {
        setBusy(false);
      }
    },
    [loadSessions, onDataMutated]
  );

  useEffect(() => {
    if (isAdmin && initialUrl) {
      setUrlInput(initialUrl);
      onConsumeInitialUrl?.();
      void launchTarget(initialUrl);
    }
  }, [isAdmin, initialUrl, onConsumeInitialUrl, launchTarget]);

  const handleSelectSession = async (sessionId: string) => {
    pendingSelectIdRef.current = sessionId;
    const gen = ++selectGenRef.current;
    setError(null);
    try {
      const res = await api.getTunnelSession(sessionId);
      if (gen !== selectGenRef.current) return;
      setActiveSession(res.session);
      setUrlInput(res.session.url);
    } catch (err) {
      if (gen !== selectGenRef.current) return;
      setError(err instanceof Error ? err.message : 'Unable to load session.');
    } finally {
      if (gen === selectGenRef.current) {
        pendingSelectIdRef.current = null;
      }
    }
  };

  const handleClipToObsidian = async () => {
    if (!activeSession) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.clipTunnelSession(activeSession.session_id);
      setNotice(`Clipped to Obsidian: ${res.obsidian_note_path} (indexed in FTS5 + Hindsight queue).`);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Clip to Obsidian failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadToVault = async (e: React.FormEvent) => {
    e.preventDefault();
    const target = (downloadUrl || activeSession?.url || '').trim();
    if (!target) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.downloadTunnelToVault(target);
      setDownloadUrl('');
      setNotice(`Saved ${res.file.filename} (${res.file.size_bytes} B) into Home Vault (${res.file.relative_path}).`);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Download to Home Vault failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleCloseSession = async (sessionId: string) => {
    listGenRef.current += 1;
    if (pendingSelectIdRef.current === sessionId || activeSession?.session_id === sessionId) {
      selectGenRef.current += 1;
    }
    setError(null);
    try {
      await api.closeTunnelSession(sessionId);
      setActiveSession((prev) => (prev?.session_id === sessionId ? null : prev));
      setNotice('VaultTunnel ephemeral RAM session wiped.');
      await loadSessions();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to close session.');
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel">
        <h1 className="page-title">VaultTunnel Browser (MOD-08)</h1>
        <div className="state-box state-error" style={{ marginTop: 12 }}>
          ADMIN role is required to launch sandboxed VaultTunnel browsing sessions.
        </div>
      </section>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">VaultTunnel Browser (MOD-08)</h1>
          <p className="page-subtitle">
            Ephemeral RAM remote browser routed through NetLens DNS filtering and SSRF protection, with 1-click Obsidian clipping.
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void loadSessions()}>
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
          <strong>VaultTunnel error:</strong> {error}
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Isolation Mode</div>
          <div className="kpi-value" style={{ fontSize: '1.05rem' }}>
            {runtime?.mode === 'docker_sidecar' ? 'Docker Sidecar' : 'Zero-JS Airlock'}
          </div>
          <div className="panel-meta">
            {runtime?.container_reachable ? 'SSRF + NetLens gated (Sidecar ready)' : 'SSRF + NetLens gated'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Active RAM Sessions</div>
          <div className="kpi-value">{sessions.length}</div>
          <div className="panel-meta">30-minute volatile TTL</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Current Page</div>
          <div className="kpi-value" style={{ fontSize: '0.95rem' }}>
            {activeSession ? activeSession.title.slice(0, 32) : 'None'}
          </div>
          <div className="panel-meta mono">
            {activeSession ? `${(activeSession.content_bytes / 1024).toFixed(1)} KB sanitized` : 'Launch a URL below'}
          </div>
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">
            <GlobeIcon size={15} /> Open URL in Isolated Sandbox
          </h2>
          <span className="tag-box tag-accent">SANDBOXED IFRAME + NETLENS</span>
        </div>

        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void launchTarget(urlInput);
          }}
          style={{ marginBottom: 12 }}
        >
          <input
            className="input mono"
            aria-label="Target public URL for VaultTunnel"
            placeholder="https://example.com"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            required
          />
          <button type="submit" className="btn btn-primary" disabled={busy || !urlInput.trim()}>
            {busy ? 'Loading...' : 'Launch Isolated Tab'}
          </button>
        </form>

        <form className="inline-form" onSubmit={(e) => void handleDownloadToVault(e)}>
          <input
            className="input mono"
            aria-label="Remote file URL to download to Home Vault"
            placeholder="Safe file URL to save into HomeVault/Downloads (executables blocked)..."
            value={downloadUrl}
            onChange={(e) => setDownloadUrl(e.target.value)}
          />
          <button type="submit" className="btn" disabled={busy || (!downloadUrl.trim() && !activeSession)}>
            <DownloadIcon size={14} /> Save to Home Vault
          </button>
        </form>
      </section>

      {activeSession && (
        <section className="panel">
          <div className="panel-head">
            <div>
              <h2 className="panel-title">{activeSession.title}</h2>
              <div className="panel-meta mono">{activeSession.url}</div>
            </div>
            <div className="btn-row">
              <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleClipToObsidian()}>
                Clip to Obsidian
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleCloseSession(activeSession.session_id)}
              >
                <TrashIcon size={13} /> Wipe Session
              </button>
            </div>
          </div>

          <div className="seg-tabs" role="tablist" aria-label="VaultTunnel viewer mode" style={{ marginBottom: 12 }}>
            <button
              type="button"
              role="tab"
              aria-selected={viewerTab === 'preview'}
              className="seg-tab"
              onClick={() => setViewerTab('preview')}
            >
              Airlocked Preview
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewerTab === 'markdown'}
              className="seg-tab"
              onClick={() => setViewerTab('markdown')}
            >
              Reader Markdown
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewerTab === 'links'}
              className="seg-tab"
              onClick={() => setViewerTab('links')}
            >
              Page Links ({activeSession.links.length})
            </button>
          </div>

          {viewerTab === 'preview' ? (
            <iframe
              sandbox=""
              referrerPolicy="no-referrer"
              title={`VaultTunnel isolated preview: ${activeSession.title}`}
              srcDoc={activeSession.sanitized_html}
              style={{
                width: '100%',
                minHeight: 380,
                border: '1px solid var(--border-subtle)',
                borderRadius: 4,
                background: '#FFFFFF',
              }}
            />
          ) : viewerTab === 'markdown' ? (
            <pre className="note-reader-body">{activeSession.markdown_preview}</pre>
          ) : activeSession.links.length === 0 ? (
            <div className="state-box">No outbound http(s) links extracted from this page.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Link Text</th>
                    <th>Destination</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {activeSession.links.map((lk) => (
                    <tr key={lk.url}>
                      <td>{lk.text}</td>
                      <td className="mono">{lk.url}</td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy}
                          onClick={() => void launchTarget(lk.url)}
                        >
                          Open
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Active Ephemeral Sessions</h2>
          <span className="panel-meta">{sessions.length} in RAM</span>
        </div>
        {loading ? (
          <div className="state-box">Checking active VaultTunnel sessions...</div>
        ) : sessions.length === 0 ? (
          <div className="state-box">No active VaultTunnel sessions in RAM. Launch any public URL above.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Title / URL</th>
                  <th>Expires In</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {sessions.map((s) => (
                  <tr key={s.session_id}>
                    <td>
                      <strong>{s.title}</strong>
                      <div className="panel-meta mono">{s.url}</div>
                    </td>
                    <td className="mono">{Math.ceil(s.expires_in_seconds / 60)}m</td>
                    <td>
                      <div className="btn-row">
                        <button type="button" className="btn btn-sm" onClick={() => void handleSelectSession(s.session_id)}>
                          Inspect
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          aria-label={`Close session ${s.title}`}
                          onClick={() => void handleCloseSession(s.session_id)}
                        >
                          <TrashIcon size={13} /> Wipe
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
  );
};
