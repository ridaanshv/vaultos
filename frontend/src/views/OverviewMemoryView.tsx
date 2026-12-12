import React, { useEffect, useRef, useState } from 'react';
import {
  api,
  type HindsightQueueResponse,
  type ObsidianNoteDetail,
  type ObsidianNoteSummary,
  type SearchResponse,
  type SpineStatus,
} from '../api/client';
import type { NavRoute } from '../components/layout/AppShell';
import { CloseIcon, PlusIcon, RefreshIcon } from '../components/icons/VaultIcons';
import { useDialogLightDismiss } from '../hooks/useDialogLightDismiss';

interface OverviewMemoryViewProps {
  status: SpineStatus | null;
  effectiveRole?: 'ADMIN' | 'MEMBER';
  selectedNotePath: string | null;
  onSelectNotePath: (path: string | null) => void;
  onNavigate?: (next: NavRoute) => void;
  refreshTick: number;
  onRefreshGlobal: () => void;
}

export const OverviewMemoryView: React.FC<OverviewMemoryViewProps> = ({
  status,
  effectiveRole = 'ADMIN',
  selectedNotePath,
  onSelectNotePath,
  onNavigate,
  refreshTick,
  onRefreshGlobal,
}) => {
  const [folder, setFolder] = useState<string>('ALL');
  const [folders, setFolders] = useState<string[]>([]);
  const [notes, setNotes] = useState<ObsidianNoteSummary[]>([]);
  const [notesLoading, setNotesLoading] = useState(true);
  const [notesError, setNotesError] = useState<string | null>(null);

  const [noteDetail, setNoteDetail] = useState<ObsidianNoteDetail | null>(null);
  const [noteDetailLoading, setNoteDetailLoading] = useState(false);

  const [queueData, setQueueData] = useState<HindsightQueueResponse | null>(null);
  const [queueLoading, setQueueLoading] = useState(true);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  // Hindsight Recall Box
  const [recallQuery, setRecallQuery] = useState('');
  const [recallResult, setRecallResult] = useState<SearchResponse | null>(null);
  const [recallLoading, setRecallLoading] = useState(false);

  // Write Note native <dialog>
  const composerRef = useRef<HTMLDialogElement>(null);
  const [composerOpen, setComposerOpen] = useState(false);
  const [newFolder, setNewFolder] = useState('06_Projects_DevBridge');
  const [newTitle, setNewTitle] = useState('');
  const [newBody, setNewBody] = useState('');
  const [newTags, setNewTags] = useState('');
  const [savingNote, setSavingNote] = useState(false);

  const closeComposer = () => {
    setComposerOpen(false);
    if (composerRef.current?.open) composerRef.current.close();
  };

  useDialogLightDismiss(composerRef, closeComposer);

  useEffect(() => {
    const dialog = composerRef.current;
    if (!dialog) return;
    if (composerOpen && !dialog.open) {
      dialog.showModal();
    } else if (!composerOpen && dialog.open) {
      dialog.close();
    }
  }, [composerOpen]);

  const isAdmin = effectiveRole === 'ADMIN';
  const isMember = effectiveRole === 'MEMBER';

  const loadNotesAndQueue = async () => {
    if (!status) return;
    if (!isAdmin) {
      setNotes([]);
      setQueueData(null);
      setNotesLoading(false);
      setQueueLoading(false);
      return;
    }
    setNotesLoading(true);
    setNotesError(null);
    setQueueLoading(true);
    try {
      const [notesRes, queueRes] = await Promise.all([
        api.getRecentNotes(folder),
        api.getHindsightQueue(),
      ]);
      setNotes(notesRes.notes);
      setFolders(notesRes.folders);
      setQueueData(queueRes);
    } catch (err) {
      setNotesError(err instanceof Error ? err.message : 'Unable to load memory router state.');
    } finally {
      setNotesLoading(false);
      setQueueLoading(false);
    }
  };

  useEffect(() => {
    void loadNotesAndQueue();
  }, [folder, refreshTick, effectiveRole, status?.identity.role]);

  useEffect(() => {
    if (!selectedNotePath) {
      setNoteDetail(null);
      return;
    }
    let cancelled = false;
    setNoteDetailLoading(true);
    api
      .readNote(selectedNotePath)
      .then((detail) => {
        if (!cancelled) setNoteDetail(detail);
      })
      .catch((err) => {
        if (!cancelled) {
          setActionError(err instanceof Error ? err.message : 'Unable to read note.');
        }
      })
      .finally(() => {
        if (!cancelled) setNoteDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedNotePath]);

  const handleReindex = async () => {
    setBusyAction('reindex');
    setActionError(null);
    setActionNotice(null);
    try {
      const res = await api.reindexObsidian();
      setActionNotice(res.message);
      onRefreshGlobal();
      await loadNotesAndQueue();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Reindex failed.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleFlushQueue = async () => {
    setBusyAction('sync');
    setActionError(null);
    setActionNotice(null);
    try {
      const res = await api.syncHindsightQueue();
      setActionNotice(res.message);
      onRefreshGlobal();
      await loadNotesAndQueue();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Hindsight queue sync failed.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleRecallSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const q = recallQuery.trim();
    if (!q) return;
    setRecallLoading(true);
    setActionError(null);
    try {
      const res = await api.searchOmnibar(q, 'hindsight');
      setRecallResult(res);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Recall query failed.');
    } finally {
      setRecallLoading(false);
    }
  };

  const handleCreateNote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || !newBody.trim()) return;
    setSavingNote(true);
    setActionError(null);
    try {
      const parsedTags = newTags
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await api.createNote({
        folder: newFolder,
        title: newTitle.trim(),
        body: newBody.trim(),
        tags: parsedTags,
      });
      setActionNotice(`Saved ${res.note.relative_path} and indexed in SQLite FTS5.`);
      setNewTitle('');
      setNewBody('');
      closeComposer();
      onSelectNotePath(res.note.relative_path);
      onRefreshGlobal();
      await loadNotesAndQueue();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to save note.');
    } finally {
      setSavingNote(false);
    }
  };

  const handleMemberSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    const q = recallQuery.trim();
    if (!q) return;
    setRecallLoading(true);
    setActionError(null);
    try {
      const res = await api.searchOmnibar(q, 'fast');
      setRecallResult(res);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Shared search failed.');
    } finally {
      setRecallLoading(false);
    }
  };

  if (isMember) {
    return (
      <>
        <div className="page-header">
          <div>
            <h1 className="page-title">Shared Household Hub</h1>
            <p className="page-subtitle">
              Access shared files, drop clips across your household Tailnet, and check active DNS protection.
            </p>
          </div>
          <span className="tag-box tag-accent">
            {status ? `${status.identity.hostname} | MEMBER` : 'MEMBER'}
          </span>
        </div>

        {actionError && (
          <div className="state-box state-error" role="alert">
            <strong>Search error:</strong> {actionError}
          </div>
        )}

        <section className="panel" aria-labelledby="member-quick-actions">
          <div className="panel-head">
            <h2 id="member-quick-actions" className="panel-title">
              Shared Workspace
            </h2>
            <span className="panel-meta">Tailnet Household Access</span>
          </div>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
              gap: 14,
            }}
          >
            <div className="metric-cell" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="metric-label">Shared Storage</div>
              <div className="metric-value" style={{ fontSize: '1.15rem' }}>Shared Files</div>
              <div className="metric-note">Browse, upload, and download files in the household Shared folder.</div>
              <div style={{ marginTop: 'auto' }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => onNavigate?.('vault')}
                >
                  Open Shared Files
                </button>
              </div>
            </div>

            <div className="metric-cell" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="metric-label">Live Dropzone</div>
              <div className="metric-value" style={{ fontSize: '1.15rem' }}>ClipDrop</div>
              <div className="metric-note">Send text, links, images, and files across household devices with QR handoff.</div>
              <div style={{ marginTop: 'auto' }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => onNavigate?.('clipdrop')}
                >
                  Open ClipDrop
                </button>
              </div>
            </div>

            <div className="metric-cell" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="metric-label">DNS Protection</div>
              <div className="metric-value" style={{ fontSize: '1.15rem' }}>Network Shield</div>
              <div className="metric-note">View active tracker blocking and household DNS shield status.</div>
              <div style={{ marginTop: 'auto' }}>
                <button
                  type="button"
                  className="btn"
                  onClick={() => onNavigate?.('netlens')}
                >
                  View Network Shield
                </button>
              </div>
            </div>
          </div>
        </section>

        <section className="panel" aria-labelledby="member-search-title">
          <div className="panel-head">
            <h2 id="member-search-title" className="panel-title">
              Shared Search
            </h2>
            <span className="panel-meta">Shared clips and files only</span>
          </div>
          <form className="inline-form" onSubmit={(e) => void handleMemberSearch(e)} style={{ marginBottom: 12 }}>
            <input
              type="search"
              className="input"
              value={recallQuery}
              onChange={(e) => setRecallQuery(e.target.value)}
              aria-label="Search shared clips and files"
              placeholder="Search shared clips and files..."
            />
            <button type="submit" className="btn btn-primary" disabled={recallLoading || !recallQuery.trim()}>
              {recallLoading ? 'Searching...' : 'Search'}
            </button>
          </form>

          {recallResult && (
            <div className="state-box" aria-live="polite">
              <strong>
                {recallResult.results.length} shared result(s) ({recallResult.elapsed_ms} ms)
              </strong>
              {recallResult.results.length > 0 ? (
                <ul style={{ margin: '8px 0 0', paddingLeft: 18 }}>
                  {recallResult.results.slice(0, 8).map((hit) => (
                    <li key={hit.item_id}>
                      <strong>{hit.title}</strong>{' '}
                      <span className="panel-meta">({hit.source_module})</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p style={{ margin: '6px 0 0' }}>No matching shared items found.</p>
              )}
            </div>
          )}
        </section>
      </>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Obsidian Vault &amp; 3-Tier Memory Router</h1>
          <p className="page-subtitle">
            Local-first routing across SQLite WAL+FTS5, YAML-frontmatter Markdown notes, and the Hindsight offline sync queue.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn"
            disabled={busyAction !== null || !isAdmin}
            title={isAdmin ? 'Scan ObsidianVault and refresh FTS5 index' : 'ADMIN role required'}
            onClick={() => void handleReindex()}
          >
            <RefreshIcon size={15} />
            {busyAction === 'reindex' ? 'Reindexing...' : 'Reindex FTS5'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!isAdmin}
            title={isAdmin ? 'Write a new Obsidian Markdown note' : 'ADMIN role required'}
            onClick={() => setComposerOpen(true)}
          >
            <PlusIcon size={15} />
            Write Note
          </button>
        </div>
      </div>

      {isMember && (
        <div className="notice-bar" role="status">
          <strong>Private Memory Restricted:</strong> You are signed in as a Tailnet <code>MEMBER</code>. Private Obsidian notes and the Hindsight sync queue are restricted to <code>ADMIN</code> devices.
        </div>
      )}

      {actionNotice && (
        <div className="notice-bar" role="status" aria-live="polite">
          {actionNotice}
        </div>
      )}

      {actionError && (
        <div className="state-box state-error" role="alert">
          <strong>Action error:</strong> {actionError}
        </div>
      )}

      {/* Live Host & SQLite Telemetry Strip */}
      <section className="metrics-strip" aria-label="Live server telemetry">
        <div className="metric-cell">
          <div className="metric-label">SQLite Engine</div>
          <div className="metric-value">{status ? status.sqlite.journal_mode : '...'}</div>
          <div className="metric-note">
            {status ? `${status.sqlite.table_count} tables, ${status.sqlite.fts5_indexed_docs} FTS5 docs` : 'Loading schema stats'}
          </div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">
            {status?.host.telemetry_source === 'client_agent'
              ? `Device Compute (${status.host.device_hostname || 'This Device'})`
              : 'Host Compute'}
          </div>
          <div className="metric-value">
            {status ? `${status.host.cpu_percent}% CPU` : '...'}
          </div>
          <div className="metric-note">
            {status
              ? `${status.host.ram_used_percent}% of ${status.host.ram_total_gb} GB RAM${
                  status.host.telemetry_source === 'server_fallback' && status.host.server_hostname
                    ? ` (Server: ${status.host.server_hostname})`
                    : ''
                }`
              : 'Reading host vitals'}
          </div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">
            {status?.host.telemetry_source === 'client_agent' ? 'Device Disk Free' : 'Vault Disk Free'}
          </div>
          <div className="metric-value">
            {status ? `${status.host.disk_free_gb} GB` : '...'}
          </div>
          <div className="metric-note">
            {status ? `of ${status.host.disk_total_gb} GB (${status.host.os})` : 'Checking disk'}
          </div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Hindsight Tier 3</div>
          <div className="metric-value">
            {status ? (status.hindsight.reachable ? 'ONLINE' : 'QUEUED') : '...'}
          </div>
          <div className="metric-note">
            {status ? `${status.hindsight.pending_queue} pending item(s) in SQLite` : 'Checking Hindsight'}
          </div>
        </div>
      </section>

      <div className="split-grid">
        {/* Tier 2: Obsidian Vault Explorer */}
        <section className="panel" aria-labelledby="obsidian-panel-title">
          <div className="panel-head">
            <h2 id="obsidian-panel-title" className="panel-title">
              Tier 2: Obsidian Markdown Vault
            </h2>
            <span className="panel-meta">{notes.length} note(s)</span>
          </div>

          <div className="filter-row" role="group" aria-label="Filter notes by folder">
            <button
              type="button"
              className="filter-btn"
              aria-pressed={folder === 'ALL'}
              onClick={() => setFolder('ALL')}
            >
              All Folders
            </button>
            {folders.map((f) => (
              <button
                key={f}
                type="button"
                className="filter-btn"
                aria-pressed={folder === f}
                onClick={() => setFolder(f)}
              >
                {f}
              </button>
            ))}
          </div>

          {notesLoading ? (
            <div className="state-box" aria-live="polite">
              Loading Markdown notes from ObsidianVault...
            </div>
          ) : notesError ? (
            <div className="state-box state-error" role="alert">
              <strong>Failed to load notes:</strong> {notesError}
            </div>
          ) : notes.length === 0 ? (
            <div className="state-box">
              <strong>No notes in {folder === 'ALL' ? 'ObsidianVault' : folder} yet.</strong> Click Write Note above to create a YAML-frontmatter Markdown document.
            </div>
          ) : (
            <div className="note-list">
              {notes.map((n) => (
                <button
                  key={n.relative_path}
                  type="button"
                  className="note-row-btn"
                  aria-selected={selectedNotePath === n.relative_path}
                  onClick={() => onSelectNotePath(n.relative_path)}
                >
                  <div>
                    <div className="note-row-title">{n.title}</div>
                    <div className="note-row-meta">
                      {n.relative_path} | {n.source_module} | {n.size_bytes} B
                    </div>
                    {n.preview && <div className="note-row-preview">{n.preview}</div>}
                  </div>
                  <span className={`tag-box ${n.hindsight_synced ? 'tag-ok' : ''}`}>
                    {n.hindsight_synced ? 'Synced' : n.folder}
                  </span>
                </button>
              ))}
            </div>
          )}

          {selectedNotePath && (
            <div className="note-reader" aria-live="polite">
              <div className="panel-head" style={{ marginBottom: 8 }}>
                <h3 className="panel-title">
                  {noteDetailLoading ? 'Loading note...' : noteDetail?.title ?? selectedNotePath}
                </h3>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => onSelectNotePath(null)}
                >
                  Close Reader
                </button>
              </div>
              {noteDetail && !noteDetailLoading && (
                <>
                  <div className="panel-meta">
                    Path: {noteDetail.relative_path} | Device:{' '}
                    {String(noteDetail.frontmatter.tailscale_device ?? 'local')}
                  </div>
                  <pre className="note-reader-body">{noteDetail.body}</pre>
                </>
              )}
            </div>
          )}
        </section>

        {/* Tier 3: Hindsight Recall & Sync Queue */}
        <section className="panel" aria-labelledby="hindsight-panel-title">
          <div className="panel-head">
            <h2 id="hindsight-panel-title" className="panel-title">
              Tier 3: Hindsight Recall &amp; Queue
            </h2>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busyAction !== null || !isAdmin}
              onClick={() => void handleFlushQueue()}
            >
              {busyAction === 'sync' ? 'Syncing...' : 'Flush Queue'}
            </button>
          </div>

          <form className="inline-form" onSubmit={(e) => void handleRecallSubmit(e)} style={{ marginBottom: 14 }}>
            <input
              type="search"
              className="input"
              value={recallQuery}
              onChange={(e) => setRecallQuery(e.target.value)}
              aria-label="Query Hindsight memory or FTS5 fallback"
              placeholder="Ask ?recall across notes and events..."
            />
            <button type="submit" className="btn btn-primary" disabled={recallLoading || !recallQuery.trim()}>
              {recallLoading ? 'Searching...' : 'Recall'}
            </button>
          </form>

          {recallResult && (
            <div className="state-box" style={{ marginBottom: 14 }} aria-live="polite">
              <strong>
                {recallResult.fallback ? 'SQLite FTS5 Fallback' : 'Hindsight Live Recall'} ({recallResult.elapsed_ms} ms)
              </strong>
              {recallResult.reflection && <p style={{ margin: '6px 0 0' }}>{recallResult.reflection}</p>}
              {recallResult.results.length > 0 && (
                <ul style={{ margin: '8px 0 0', paddingLeft: 18 }}>
                  {recallResult.results.slice(0, 5).map((hit) => (
                    <li key={hit.item_id}>
                      <button
                        type="button"
                        className="footer-link-btn"
                        style={{ minHeight: 28, padding: 0 }}
                        onClick={() => onSelectNotePath(hit.item_id)}
                      >
                        {hit.title}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="panel-meta" style={{ marginBottom: 8 }}>
            Offline Sync Queue ({queueData ? `${queueData.pending_count} pending` : 'loading'})
          </div>

          {queueLoading ? (
            <div className="state-box">Loading Hindsight sync queue...</div>
          ) : !queueData || queueData.items.length === 0 ? (
            <div className="state-box">
              <strong>Sync queue is empty.</strong> New Obsidian notes and system anomalies queue here automatically whenever Hindsight is offline.
            </div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Summary</th>
                    <th>Queued At</th>
                  </tr>
                </thead>
                <tbody>
                  {queueData.items.slice(0, 8).map((item) => (
                    <tr key={item.queue_id}>
                      <td>
                        <span className={`tag-box ${item.status === 'SYNCED' ? 'tag-ok' : 'tag-warn'}`}>
                          {item.status}
                        </span>
                      </td>
                      <td>{item.content_text.slice(0, 80)}</td>
                      <td className="mono">{item.created_at}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {/* Native <dialog> Write Obsidian Note Modal */}
      <dialog
        ref={composerRef}
        className="vault-dialog"
        aria-labelledby="composer-title"
        onClose={() => {
          if (composerRef.current) composerRef.current.returnValue = '';
          setComposerOpen(false);
        }}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <h1 id="composer-title" className="dialog-title">
            Write Obsidian Note
          </h1>
          <button type="button" className="btn btn-sm" onClick={closeComposer} aria-label="Close note composer">
            <CloseIcon size={14} />
            Close
          </button>
        </div>
        <div className="dialog-body">
          <form className="form-stack" onSubmit={(e) => void handleCreateNote(e)}>
            <div>
              <label htmlFor="note-folder" className="field-label">
                Target Vault Folder
              </label>
              <select
                id="note-folder"
                className="select"
                value={newFolder}
                onChange={(e) => setNewFolder(e.target.value)}
              >
                {(folders.length > 0 ? folders : ['06_Projects_DevBridge', '00_Daily', '01_Clips']).map((f) => (
                  <option key={f} value={f}>
                    {f}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="note-title" className="field-label">
                Note Title
              </label>
              <input
                id="note-title"
                type="text"
                className="input"
                required
                autoFocus
                placeholder="Enter a descriptive note title"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="note-body" className="field-label">
                Markdown Content
              </label>
              <textarea
                id="note-body"
                className="textarea"
                required
                placeholder="Write Markdown content. YAML frontmatter is generated automatically."
                value={newBody}
                onChange={(e) => setNewBody(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="note-tags" className="field-label">
                Tags (comma separated)
              </label>
              <input
                id="note-tags"
                type="text"
                className="input"
                placeholder="vaultos/note, projects"
                value={newTags}
                onChange={(e) => setNewTags(e.target.value)}
              />
            </div>
            <div className="header-actions" style={{ justifyContent: 'flex-end' }}>
              <button type="button" className="btn" onClick={closeComposer}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={savingNote}>
                {savingNote ? 'Saving...' : 'Save & Index Note'}
              </button>
            </div>
          </form>
        </div>
      </dialog>
    </>
  );
};
