import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type BackupArchiveItem,
  type WatchdogVitals,
} from '../api/client';
import { RefreshIcon, ShieldIcon, TerminalIcon } from '../components/icons/VaultIcons';

interface WatchdogViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

interface TermLine {
  id: number;
  kind: 'cmd' | 'out' | 'sys';
  text: string;
}

export const WatchdogView: React.FC<WatchdogViewProps> = ({ isAdmin, onDataMutated }) => {
  const [vitals, setVitals] = useState<WatchdogVitals | null>(null);
  const [backups, setBackups] = useState<BackupArchiveItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [backupPassphrase, setBackupPassphrase] = useState('');

  // WebSocket Terminal state
  const wsRef = useRef<WebSocket | null>(null);
  const lineIdRef = useRef(1);
  const [wsConnected, setWsConnected] = useState(false);
  const [termCwd, setTermCwd] = useState('');
  const [termInput, setTermInput] = useState('');
  const [termLines, setTermLines] = useState<TermLine[]>([]);

  const appendLine = (kind: TermLine['kind'], text: string) => {
    const id = lineIdRef.current++;
    setTermLines((prev) => [...prev.slice(-120), { id, kind, text }]);
  };

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const v = await api.getWatchdogVitals();
      setVitals(v);
      if (isAdmin) {
        const b = await api.listBackups();
        setBackups(b.backups);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load Watchdog vitals.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
    return () => {
      wsRef.current?.close();
    };
  }, [loadAll]);

  const handlePowerMode = async (mode: 'AC_MAINS' | 'BATTERY_UPS' | 'AUTO', battPct?: number) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.setWatchdogPowerMode({ power_source: mode, battery_percent: battPct ?? null });
      setNotice(
        mode === 'BATTERY_UPS'
          ? 'Power-Cut Survival Governor activated: BATCH_HEAVY DocForge queues paused.'
          : 'AC Mains restored: paused DocForge queues resumed.'
      );
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update power governor.');
    } finally {
      setBusy(false);
    }
  };

  const handleTriggerBackup = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.triggerBackup(backupPassphrase.trim() || undefined);
      setBackupPassphrase('');
      setNotice(
        `Cold backup created: ${String(res.backup.filename)} (${String(res.backup.cipher)}).`
      );
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Backup failed.');
    } finally {
      setBusy(false);
    }
  };

  const connectTerminal = () => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/api/watchdog/terminal`);
    ws.onopen = () => setWsConnected(true);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as { type?: string; cwd?: string; output?: string };
        if (msg.cwd) setTermCwd(msg.cwd);
        if (msg.output) appendLine(msg.type === 'banner' ? 'sys' : 'out', msg.output);
      } catch {
        appendLine('out', String(ev.data));
      }
    };
    ws.onclose = () => {
      setWsConnected(false);
      appendLine('sys', 'WebSocket terminal disconnected.');
    };
    ws.onerror = () => {
      setWsConnected(false);
      appendLine('sys', 'WebSocket connection error (ADMIN Tailnet identity required).');
    };
    wsRef.current = ws;
  };

  const disconnectTerminal = () => {
    wsRef.current?.close();
    wsRef.current = null;
    setWsConnected(false);
  };

  const sendTermCommand = (e: React.FormEvent) => {
    e.preventDefault();
    const cmd = termInput.trim();
    if (!cmd || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    appendLine('cmd', `> ${cmd}`);
    wsRef.current.send(JSON.stringify({ command: cmd }));
    setTermInput('');
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Watchdog Blackbox (MOD-05)</h1>
          <p className="page-subtitle">
            Hardware vitals, SMART disk status, UPS power-cut throttling, SPINE-05 encrypted cold backups, and ADMIN WebSocket shell.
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
          <strong>Watchdog error:</strong> {error}
        </div>
      )}

      {loading && !vitals ? (
        <div className="state-box">Reading host telemetry...</div>
      ) : vitals ? (
        <>
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">CPU Load</div>
              <div className="kpi-value">{vitals.cpu_percent}%</div>
              <div className="panel-meta">
                {vitals.cpu_temp_celsius !== null ? `${vitals.cpu_temp_celsius} C` : `${vitals.cpu_per_core.length} cores`}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Memory / Swap</div>
              <div className="kpi-value">{vitals.ram_used_percent}%</div>
              <div className="panel-meta">
                of {vitals.ram_total_gb} GB (Swap {vitals.swap_used_percent}%)
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Vault Disk &amp; SMART</div>
              <div className="kpi-value">{vitals.disk_vault_free_gb} GB</div>
              <div className="panel-meta">{vitals.disk_smart_summary}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Power &amp; Reachability</div>
              <div className="kpi-value" style={{ fontSize: '1.1rem' }}>
                {vitals.power_source}
              </div>
              <div className="panel-meta mono">
                GW: {vitals.lan_gateway_ping_ms ?? 'N/A'} ms | WAN: {vitals.isp_wan_ping_ms ?? 'N/A'} ms
              </div>
            </div>
          </div>

          {isAdmin && (
            <section className="panel">
              <div className="panel-head">
                <h2 className="panel-title">Power-Cut Survival Governor &amp; SPINE-05 Cold Backup</h2>
                <span className={`tag-box ${vitals.power_saver_lockdown ? 'tag-accent' : ''}`}>
                  {vitals.power_saver_lockdown ? 'POWER_SAVER_LOCKDOWN' : 'NORMAL_AC'}
                </span>
              </div>

              <div className="btn-row" style={{ marginBottom: 14 }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => void handlePowerMode('BATTERY_UPS', 45)}
                >
                  <ShieldIcon size={13} /> Simulate Battery UPS (45%)
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => void handlePowerMode('AC_MAINS')}
                >
                  Restore AC Mains
                </button>
              </div>

              <form className="inline-form" onSubmit={(e) => void handleTriggerBackup(e)} style={{ marginBottom: 14 }}>
                <input
                  type="password"
                  className="input"
                  aria-label="Optional backup encryption passphrase"
                  placeholder="Optional Argon2id+AES-256-GCM backup passphrase (blank = plain zip)"
                  value={backupPassphrase}
                  onChange={(e) => setBackupPassphrase(e.target.value)}
                />
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? 'Working...' : 'Trigger Cold Backup'}
                </button>
              </form>

              {backups.length > 0 ? (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Archive Filename</th>
                        <th>Cipher</th>
                        <th>Size</th>
                        <th>Created</th>
                      </tr>
                    </thead>
                    <tbody>
                      {backups.map((b) => (
                        <tr key={b.filename}>
                          <td className="mono">{b.filename}</td>
                          <td>
                            <span className={`tag-box ${b.encrypted ? 'tag-accent' : ''}`}>
                              {b.encrypted ? 'AES-256-GCM' : 'ZIP'}
                            </span>
                          </td>
                          <td className="mono">{(b.size_bytes / 1024).toFixed(1)} KB</td>
                          <td className="mono">{b.modified_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="state-box">No cold backups generated yet. Run Trigger Cold Backup above.</div>
              )}
            </section>
          )}

          {isAdmin && vitals.web_terminal_enabled && (
            <section className="panel">
              <div className="panel-head">
                <h2 className="panel-title">
                  <TerminalIcon size={15} /> Admin WebSocket Host Shell
                </h2>
                <div className="btn-row">
                  {!wsConnected ? (
                    <button type="button" className="btn btn-primary btn-sm" onClick={connectTerminal}>
                      Connect Shell
                    </button>
                  ) : (
                    <button type="button" className="btn btn-sm" onClick={disconnectTerminal}>
                      Disconnect
                    </button>
                  )}
                  <button type="button" className="btn btn-sm" onClick={() => setTermLines([])}>
                    Clear
                  </button>
                </div>
              </div>

              {termCwd && (
                <div className="panel-meta mono" style={{ marginBottom: 8 }}>
                  CWD: {termCwd}
                </div>
              )}

              <div
                role="log"
                aria-label="WebSocket terminal output"
                className="mono"
                style={{
                  minHeight: 150,
                  maxHeight: 280,
                  overflowY: 'auto',
                  padding: 12,
                  background: '#121315',
                  color: '#EFECE6',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 4,
                  fontSize: '0.82rem',
                  whiteSpace: 'pre-wrap',
                  marginBottom: 10,
                }}
              >
                {termLines.length === 0
                  ? 'Click "Connect Shell" to open an authenticated ADMIN WebSocket terminal session.'
                  : termLines.map((l) => (
                      <div key={l.id} style={{ color: l.kind === 'cmd' ? '#E0724A' : l.kind === 'sys' ? '#A3A7AE' : '#EFECE6', marginBottom: 4 }}>
                        {l.text}
                      </div>
                    ))}
              </div>

              <form className="inline-form" onSubmit={sendTermCommand}>
                <input
                  className="input mono"
                  aria-label="Host shell command"
                  placeholder={wsConnected ? 'Enter command (e.g. hostname, echo hello)...' : 'Connect shell first...'}
                  value={termInput}
                  onChange={(e) => setTermInput(e.target.value)}
                  disabled={!wsConnected}
                />
                <button type="submit" className="btn btn-primary" disabled={!wsConnected || !termInput.trim()}>
                  Execute
                </button>
              </form>
            </section>
          )}

          {isAdmin && vitals.top_processes && vitals.top_processes.length > 0 && (
            <section className="panel">
              <div className="panel-head">
                <h2 className="panel-title">Top Host Processes</h2>
                <span className="panel-meta">Sorted by RAM %</span>
              </div>
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>PID</th>
                      <th>Process</th>
                      <th>CPU %</th>
                      <th>RAM %</th>
                    </tr>
                  </thead>
                  <tbody>
                    {vitals.top_processes.map((p) => (
                      <tr key={p.pid}>
                        <td className="mono">{p.pid}</td>
                        <td><strong>{p.name}</strong></td>
                        <td className="mono">{p.cpu_percent}%</td>
                        <td className="mono">{p.memory_percent}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      ) : null}
    </>
  );
};
