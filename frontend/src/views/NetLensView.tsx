import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type NetLensRule,
  type NetLensStats,
} from '../api/client';
import { FilterIcon, RefreshIcon, ShieldIcon, TrashIcon } from '../components/icons/VaultIcons';

interface NetLensViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

export const NetLensView: React.FC<NetLensViewProps> = ({ isAdmin, onDataMutated }) => {
  const [stats, setStats] = useState<NetLensStats | null>(null);
  const [rules, setRules] = useState<NetLensRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [testDomain, setTestDomain] = useState('doubleclick.net');
  const [testResult, setTestResult] = useState<string | null>(null);

  const [ruleDomain, setRuleDomain] = useState('');
  const [ruleType, setRuleType] = useState<NetLensRule['rule_type']>('BLOCK_ALWAYS');
  const [ruleIp, setRuleIp] = useState('');
  const loadGenRef = useRef(0);

  useEffect(() => {
    return () => {
      loadGenRef.current += 1;
    };
  }, []);

  const loadAll = useCallback(async () => {
    const gen = ++loadGenRef.current;
    setLoading(true);
    setError(null);
    try {
      const st = await api.getNetLensStats();
      const r = isAdmin ? await api.listNetLensRules() : null;
      if (gen !== loadGenRef.current) return;
      setStats(st);
      if (r) {
        setRules(r.rules);
      }
    } catch (err) {
      if (gen !== loadGenRef.current) return;
      setError(err instanceof Error ? err.message : 'Unable to load NetLens telemetry.');
    } finally {
      if (gen === loadGenRef.current) {
        setLoading(false);
      }
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const focusActive = stats?.focus_mode.active ?? false;
  const focusRemaining = stats?.focus_mode.remaining_seconds ?? 0;

  useEffect(() => {
    if (!focusActive) return undefined;
    const delayMs = Math.max(1_000, Math.min(30_000, (focusRemaining + 1) * 1_000));
    const timerId = window.setTimeout(() => {
      void loadAll();
      onDataMutated();
    }, delayMs);
    return () => window.clearTimeout(timerId);
  }, [focusActive, focusRemaining, loadAll, onDataMutated]);

  const handleFocus = async (enabled: boolean, minutes = 60) => {
    loadGenRef.current += 1;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.setNetLensFocus(enabled, minutes);
      setNotice(
        enabled
          ? `Focus-Mode Network Shield activated for ${minutes} minutes.`
          : 'Focus-Mode Network Shield disabled.'
      );
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to toggle Focus Mode.');
    } finally {
      setBusy(false);
    }
  };

  const handleResolveTest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!testDomain.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.testNetLensResolve(testDomain.trim(), 'A');
      setTestResult(
        `${res.domain} -> ${res.action} (IP: ${res.resolved_ip ?? 'upstream'}, Rule: ${res.matched_rule}${
          res.upstream_latency_ms !== null ? `, Latency: ${res.upstream_latency_ms} ms` : ''
        })`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Domain policy test failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleAddRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ruleDomain.trim()) return;
    loadGenRef.current += 1;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.createNetLensRule({
        domain_pattern: ruleDomain.trim(),
        rule_type: ruleType,
        target_ip: ruleType === 'REWRITE_IP' ? ruleIp.trim() : null,
      });
      setRuleDomain('');
      setRuleIp('');
      setNotice('Custom NetLens DNS rule saved and activated.');
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save rule.');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteRule = async (ruleId: string) => {
    loadGenRef.current += 1;
    setError(null);
    try {
      await api.deleteNetLensRule(ruleId);
      setNotice('Custom rule deleted.');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete rule.');
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">NetLens DNS Sinkhole (MOD-04)</h1>
          <p className="page-subtitle">
            Tailnet-wide tracker sinkhole, DNS-over-HTTPS resolver, per-device query analytics, and 1-tap Focus-Mode Network Shield.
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
          <strong>NetLens error:</strong> {error}
        </div>
      )}

      {loading && !stats ? (
        <div className="state-box">Loading NetLens DNS analytics...</div>
      ) : stats ? (
        <>
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">DNS Queries</div>
              <div className="kpi-value">{stats.total_queries}</div>
              <div className="panel-meta">{stats.blocklists.tracker_domains} tracker rules loaded</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Blocked / Sinkholed</div>
              <div className="kpi-value">{stats.block_percent}%</div>
              <div className="panel-meta">{stats.blocked_queries} blocked queries</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Focus Shield</div>
              <div className="kpi-value" style={{ fontSize: '1.1rem' }}>
                {stats.focus_mode.active ? `ACTIVE (${Math.ceil(stats.focus_mode.remaining_seconds / 60)}m)` : 'OFF'}
              </div>
              <div className="panel-meta">{stats.blocklists.focus_domains} distraction domains</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">DNS vs ISP Latency</div>
              <div className="kpi-value" style={{ fontSize: '1.05rem' }}>
                {stats.avg_upstream_latency_ms !== null ? `${stats.avg_upstream_latency_ms} ms` : 'Local'}
              </div>
              <div className="panel-meta mono">
                WAN Ping: {stats.isp_wan_ping_ms !== null ? `${stats.isp_wan_ping_ms} ms` : 'N/A'}
              </div>
            </div>
          </div>

          {isAdmin && (
            <section className="panel">
              <div className="panel-head">
                <h2 className="panel-title">
                  <ShieldIcon size={15} /> Focus-Mode Network Shield &amp; Policy Test Bench
                </h2>
                <span className={`tag-box ${stats.focus_mode.active ? 'tag-accent' : ''}`}>
                  {stats.focus_mode.active ? 'FOCUS_SHIELD_ON' : 'NORMAL_FILTER'}
                </span>
              </div>

              <div className="btn-row" style={{ marginBottom: 14 }}>
                <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleFocus(true, 25)}>
                  25m Pomodoro
                </button>
                <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void handleFocus(true, 60)}>
                  60m Deep Work
                </button>
                <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void handleFocus(true, 90)}>
                  90m Study Shield
                </button>
                <button type="button" className="btn btn-sm" disabled={busy || !stats.focus_mode.active} onClick={() => void handleFocus(false)}>
                  Disable Shield
                </button>
              </div>

              <form className="inline-form" onSubmit={(e) => void handleResolveTest(e)}>
                <input
                  className="input mono"
                  aria-label="Domain to test against NetLens policy"
                  placeholder="Test domain (e.g. doubleclick.net, instagram.com, vault.tail)..."
                  value={testDomain}
                  onChange={(e) => setTestDomain(e.target.value)}
                  required
                />
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  <FilterIcon size={14} /> Test Policy
                </button>
              </form>

              {testResult && (
                <div className="notice-bar mono" role="status" style={{ marginTop: 10, marginBottom: 0 }}>
                  {testResult}
                </div>
              )}
              <div className="panel-meta mono" style={{ marginTop: 10 }}>
                UDP Listener: {stats.udp_listener.status}
              </div>
            </section>
          )}

          {isAdmin && (
            <section className="panel">
              <div className="panel-head">
                <h2 className="panel-title">Custom DNS Rules</h2>
                <span className="panel-meta">{rules.length} custom rule(s)</span>
              </div>

              <form className="inline-form" onSubmit={(e) => void handleAddRule(e)} style={{ marginBottom: 14 }}>
                <input
                  className="input mono"
                  aria-label="Custom rule domain pattern"
                  placeholder="Domain (e.g. ads.example.com or nas.tail)"
                  value={ruleDomain}
                  onChange={(e) => setRuleDomain(e.target.value)}
                  required
                />
                <select
                  className="select"
                  style={{ maxWidth: 190 }}
                  aria-label="Custom DNS rule type"
                  value={ruleType}
                  onChange={(e) => setRuleType(e.target.value as NetLensRule['rule_type'])}
                >
                  <option value="BLOCK_ALWAYS">BLOCK_ALWAYS</option>
                  <option value="BLOCK_FOCUS_MODE">BLOCK_FOCUS_MODE</option>
                  <option value="ALLOW">ALLOW</option>
                  <option value="REWRITE_IP">REWRITE_IP</option>
                </select>
                {ruleType === 'REWRITE_IP' && (
                  <input
                    className="input mono"
                    style={{ maxWidth: 160 }}
                    aria-label="Rewrite target IPv4 address"
                    placeholder="192.168.1.50"
                    value={ruleIp}
                    onChange={(e) => setRuleIp(e.target.value)}
                    required
                  />
                )}
                <button type="submit" className="btn btn-primary" disabled={busy || !ruleDomain.trim()}>
                  Add Rule
                </button>
              </form>

              {rules.length > 0 ? (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Domain Pattern</th>
                        <th>Rule Type</th>
                        <th>Target IP</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rules.map((r) => (
                        <tr key={r.rule_id}>
                          <td className="mono"><strong>{r.domain_pattern}</strong></td>
                          <td><span className="tag-box">{r.rule_type}</span></td>
                          <td className="mono">{r.target_ip || '-'}</td>
                          <td>
                            <button
                              type="button"
                              className="btn btn-sm"
                              aria-label={`Delete rule ${r.domain_pattern}`}
                              onClick={() => void handleDeleteRule(r.rule_id)}
                            >
                              <TrashIcon size={13} /> Delete
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="state-box">No custom rules yet. Built-in tracker and Focus-Mode blocklists are active.</div>
              )}
            </section>
          )}

          {stats.privacy_redacted ? (
            <section className="panel">
              <div className="state-box">
                Per-device DNS query logs are restricted to ADMIN devices to protect Tailnet privacy. Network ad/tracker blocking and Focus Shield remain active.
              </div>
            </section>
          ) : (
            <section className="panel">
              <div className="panel-head">
                <h2 className="panel-title">Recent DNS Query Stream</h2>
                <span className="panel-meta">{stats.recent_queries.length} latest query(s)</span>
              </div>
              {stats.recent_queries.length === 0 ? (
                <div className="state-box">No DNS queries recorded yet. Run Test Policy above to inspect sinkhole decisions.</div>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Domain</th>
                        <th>Type</th>
                        <th>Action</th>
                        <th>Client</th>
                        <th>Latency</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stats.recent_queries.map((q) => (
                        <tr key={q.id}>
                          <td className="mono"><strong>{q.domain}</strong></td>
                          <td className="mono">{q.query_type}</td>
                          <td>
                            <span className={`tag-box ${q.action.startsWith('BLOCKED') ? 'tag-accent' : ''}`}>
                              {q.action}
                            </span>
                          </td>
                          <td className="mono">{q.client_hostname || q.client_tailscale_ip}</td>
                          <td className="mono">
                            {q.upstream_latency_ms !== null ? `${q.upstream_latency_ms} ms` : '0 ms'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
        </>
      ) : null}
    </>
  );
};
