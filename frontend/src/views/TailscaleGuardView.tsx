import React, { useEffect, useState } from 'react';
import { api, type Identity, type TailnetDevice } from '../api/client';

interface TailscaleGuardViewProps {
  identity: Identity | null;
}

export const TailscaleGuardView: React.FC<TailscaleGuardViewProps> = ({ identity }) => {
  const [devices, setDevices] = useState<TailnetDevice[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [testRunning, setTestRunning] = useState(false);
  const [testResult, setTestResult] = useState<{ status: number; body: Record<string, unknown> } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getDevices()
      .then((res) => {
        if (!cancelled) setDevices(res.devices);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Unable to load Tailnet devices.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleRunFunnelTest = async () => {
    setTestRunning(true);
    setTestResult(null);
    try {
      const res = await api.runFunnelJailSelfTest();
      setTestResult(res);
    } finally {
      setTestRunning(false);
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">SPINE-01: Tailscale WhoIs &amp; Funnel Guard</h1>
          <p className="page-subtitle">
            Zero-login Tailnet node authentication paired with a strict path jail blocking Tailscale Funnel traffic outside /public/s/*.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={testRunning}
            onClick={() => void handleRunFunnelTest()}
          >
            {testRunning ? 'Testing...' : 'Run Funnel Jail Self-Test'}
          </button>
        </div>
      </div>

      {testResult && (
        <div className="panel" aria-live="polite">
          <div className="panel-head">
            <h2 className="panel-title">Live Funnel Jail Verification Result</h2>
            <span className={`tag-box ${testResult.status === 403 ? 'tag-ok' : 'tag-warn'}`}>
              HTTP {testResult.status}
            </span>
          </div>
          <p style={{ margin: '0 0 10px', fontSize: 13 }}>
            Sent <code>GET /api/spine/whoami</code> with header <code>Tailscale-Funnel-Request: ?1</code>.
            Expected <code>403 Forbidden</code> before hitting any API router.
          </p>
          <pre className="note-reader-body">{JSON.stringify(testResult.body, null, 2)}</pre>
        </div>
      )}

      <div className="split-grid">
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Current Session Identity</h2>
            <span className="tag-box tag-accent">{identity?.role ?? 'RESOLVING'}</span>
          </div>
          {identity ? (
            <div className="table-wrap">
              <table className="data-table">
                <tbody>
                  <tr>
                    <th>Hostname</th>
                    <td className="mono">{identity.hostname}</td>
                  </tr>
                  <tr>
                    <th>Tailscale IP</th>
                    <td className="mono">{identity.tailscale_ip}</td>
                  </tr>
                  <tr>
                    <th>Node ID</th>
                    <td className="mono">{identity.node_id}</td>
                  </tr>
                  <tr>
                    <th>User Login</th>
                    <td className="mono">{identity.user_login}</td>
                  </tr>
                  <tr>
                    <th>Resolution Source</th>
                    <td className="mono">{identity.source}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          ) : (
            <div className="state-box">Loading resolved Tailscale WhoIs identity...</div>
          )}
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Role Capability Matrix</h2>
            <span className="panel-meta">Enforced at Middleware</span>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Role</th>
                  <th>Allowed Surface</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="mono">ADMIN</td>
                  <td>Full Spine, Obsidian write/reindex, Hindsight sync, EventBus diagnostics, and Phases 2 to 4 admin modules.</td>
                </tr>
                <tr>
                  <td className="mono">MEMBER</td>
                  <td>Read access to shared memory and Omnibar search; blocked from admin reindex, queue flush, and Dead-Drop.</td>
                </tr>
                <tr>
                  <td className="mono">PUBLIC_FUNNEL</td>
                  <td>Strictly jailed to /public/s/&lt;token&gt;. Every other path returns 403 Forbidden immediately.</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Observed Tailnet Devices (SQLite tailnet_devices)</h2>
          <span className="panel-meta">{devices.length} device(s)</span>
        </div>
        {loading ? (
          <div className="state-box">Loading observed Tailnet devices...</div>
        ) : error ? (
          <div className="state-box state-error" role="alert">
            <strong>Failed to load devices:</strong> {error}
          </div>
        ) : devices.length === 0 ? (
          <div className="state-box">
            <strong>No devices logged yet.</strong> Authorized requests automatically register their node identity here.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Hostname</th>
                  <th>Tailscale IP</th>
                  <th>Role</th>
                  <th>Login</th>
                  <th>Last Seen</th>
                </tr>
              </thead>
              <tbody>
                {devices.map((d) => (
                  <tr key={d.node_id}>
                    <td>{d.hostname}</td>
                    <td className="mono">{d.tailscale_ip}</td>
                    <td>
                      <span className={`tag-box ${d.role === 'ADMIN' ? 'tag-accent' : ''}`}>{d.role}</span>
                    </td>
                    <td className="mono">{d.user_login}</td>
                    <td className="mono">{d.last_seen_at}</td>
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
