import React, { useEffect, useState } from 'react';
import { api, type PipelineDefinition, type SystemEventItem } from '../api/client';

interface EventBusViewProps {
  isAdmin: boolean;
  onEventMutated: () => void;
}

export const EventBusView: React.FC<EventBusViewProps> = ({ isAdmin, onEventMutated }) => {
  const [events, setEvents] = useState<SystemEventItem[]>([]);
  const [pipelines, setPipelines] = useState<PipelineDefinition[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [emitting, setEmitting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const loadData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [evRes, pipeRes] = await Promise.all([api.getEvents(40), api.getPipelines()]);
      setEvents(evRes.events);
      setPipelines(pipeRes.pipelines);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load EventBus state.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadData();
  }, []);

  const handleEmit = async (severity: 'INFO' | 'WARN') => {
    setEmitting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.emitDiagnosticEvent({
        severity,
        event_type: severity === 'WARN' ? 'DIAGNOSTIC_WARNING' : 'DIAGNOSTIC_PING',
        message:
          severity === 'WARN'
            ? 'Operator WARN check routed to SQLite and 00_Daily Obsidian digest.'
            : 'Operator INFO check persisted to SQLite system_events.',
      });
      setNotice(
        res.daily_digest_updated
          ? `Emitted ${res.event.event_type} (${res.event.event_id}) and appended to today's Obsidian daily digest.`
          : `Emitted ${res.event.event_type} (${res.event.event_id}) to SQLite system_events.`
      );
      onEventMutated();
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to emit event.');
    } finally {
      setEmitting(false);
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">SPINE-03: Event Bus &amp; Audit Log</h1>
          <p className="page-subtitle">
            Typed asynchronous pub/sub bus recording structured events in SQLite and escalating warnings into 00_Daily Markdown digests.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn"
            disabled={emitting || !isAdmin}
            onClick={() => void handleEmit('INFO')}
          >
            Emit INFO Event
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={emitting || !isAdmin}
            onClick={() => void handleEmit('WARN')}
          >
            Emit WARN (Updates Daily Note)
          </button>
        </div>
      </div>

      {notice && (
        <div className="notice-bar" role="status" aria-live="polite">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>EventBus error:</strong> {error}
        </div>
      )}

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Persisted System Events (SQLite system_events)</h2>
          <span className="panel-meta">{events.length} event(s)</span>
        </div>
        {loading ? (
          <div className="state-box">Loading persisted system events...</div>
        ) : events.length === 0 ? (
          <div className="state-box">
            <strong>No events recorded yet.</strong> Use Emit INFO Event above to verify persistence.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Severity</th>
                  <th>Event Type</th>
                  <th>Source</th>
                  <th>Message</th>
                  <th>Timestamp (IST)</th>
                </tr>
              </thead>
              <tbody>
                {events.map((ev) => (
                  <tr key={ev.event_id}>
                    <td>
                      <span className={`tag-box ${ev.severity === 'INFO' ? 'tag-ok' : 'tag-warn'}`}>
                        {ev.severity}
                      </span>
                    </td>
                    <td className="mono">{ev.event_type}</td>
                    <td className="mono">{ev.source_module}</td>
                    <td>{String(ev.payload.message ?? JSON.stringify(ev.payload))}</td>
                    <td className="mono">{ev.timestamp}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Registered Cross-Module Automation Pipelines</h2>
          <span className="panel-meta">{pipelines.length} rule(s)</span>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Pipeline</th>
                <th>Trigger</th>
                <th>Phase</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {pipelines.map((p) => (
                <tr key={p.id}>
                  <td>
                    <strong>{p.name}</strong>
                    <div className="note-row-preview">{p.actions.join(' -> ')}</div>
                  </td>
                  <td className="mono">{p.trigger}</td>
                  <td className="mono">{p.phase}</td>
                  <td>
                    <span className={`tag-box ${p.status === 'ACTIVE' ? 'tag-accent' : ''}`}>
                      {p.status === 'ACTIVE' ? 'ACTIVE' : 'UPCOMING'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
};
