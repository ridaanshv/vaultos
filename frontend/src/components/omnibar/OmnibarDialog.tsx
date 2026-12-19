import React, { useEffect, useRef, useState } from 'react';
import { api, type CommandResponse, type FtsHit } from '../../api/client';
import { useDialogLightDismiss } from '../../hooks/useDialogLightDismiss';
import { CloseIcon, SearchIcon } from '../icons/VaultIcons';

type PaletteMode = 'fast' | 'hindsight' | 'command';

interface OmnibarDialogProps {
  open: boolean;
  isAdmin?: boolean;
  onClose: () => void;
  onSelectNote: (relativePath: string) => void;
  onDataMutated: () => void;
}

const SLASH_PRESETS = [
  { cmd: '/status', desc: 'Show live SQLite WAL, Funnel, and Hindsight status', category: 'System', memberAllowed: true },
  { cmd: '/whoami', desc: 'Inspect resolved Tailscale WhoIs identity and role', category: 'System', memberAllowed: true },
  { cmd: '/clip Quick snippet from Omnibar', desc: 'Drop text or URL into ClipDrop and FTS5 index', category: 'Files', memberAllowed: true },
  { cmd: '/note 06_Projects_DevBridge Quick Note | Captured from Omnibar', desc: 'Create a YAML-frontmatter Obsidian note and index it', category: 'Memory', memberAllowed: false },
  { cmd: '/sync', desc: 'Flush pending Hindsight memory queue', category: 'Memory', memberAllowed: false },
  { cmd: '/share last-clip 15m', desc: 'Create an ephemeral VaultGate Funnel link for the latest clip', category: 'Files', memberAllowed: false },
  { cmd: '/funnel off', desc: 'Emergency Kill-Switch: revoke all active VaultGate shares', category: 'Security', memberAllowed: false },
  { cmd: '/ocr Shared/receipt.png', desc: 'Queue local WinRT/PDF OCR extraction in DocForge', category: 'Files', memberAllowed: false },
  { cmd: '/wake main', desc: 'Send Wake-on-LAN Magic Packet to Main PC', category: 'Network', memberAllowed: false },
  { cmd: '/sleep main', desc: 'Trigger remote suspend on Main PC', category: 'Network', memberAllowed: false },
  { cmd: '/secret', desc: 'Check Dead-Drop Argon2id vault status and matching keys', category: 'Security', memberAllowed: false },
  { cmd: '/focus 60', desc: 'Enable NetLens Focus-Mode DNS shield for 60 minutes', category: 'Network', memberAllowed: false },
  { cmd: '/dns doubleclick.net', desc: 'Test NetLens DNS policy and DoH resolver', category: 'Network', memberAllowed: false },
  { cmd: '/tunnel https://example.com', desc: 'Open a public URL inside an isolated VaultTunnel tab', category: 'Network', memberAllowed: false },
  { cmd: '/remote', desc: 'Check TailRemote displays, active desktop sessions, and viewer URL', category: 'Network', memberAllowed: false },
];

export const OmnibarDialog: React.FC<OmnibarDialogProps> = ({
  open,
  isAdmin = true,
  onClose,
  onSelectNote,
  onDataMutated,
}) => {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const [mode, setMode] = useState<PaletteMode>('fast');
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hits, setHits] = useState<FtsHit[]>([]);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);
  const [reflection, setReflection] = useState<string | null>(null);
  const [fallback, setFallback] = useState<string | null>(null);
  const [cmdResult, setCmdResult] = useState<CommandResponse | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);

  useDialogLightDismiss(dialogRef, onClose);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
      setTimeout(() => inputRef.current?.focus(), 0);
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (query.startsWith('/')) {
      setMode('command');
      return;
    }
    if (query.startsWith('?')) {
      setMode('hindsight');
    }
  }, [query, open]);

  useEffect(() => {
    if (!open || mode === 'command') return;
    const trimmed = query.replace(/^\?/, '').trim();
    if (!trimmed) {
      setHits([]);
      setReflection(null);
      setFallback(null);
      setElapsedMs(null);
      setError(null);
      return;
    }

    let cancelled = false;
    const timer = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.searchOmnibar(trimmed, mode);
        if (!cancelled) {
          setHits(res.results);
          setElapsedMs(res.elapsed_ms);
          setReflection(res.reflection);
          setFallback(res.fallback);
          setActiveIndex(0);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Search failed.');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, 140);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query, mode, open]);

  const executeSlash = async (commandStr: string) => {
    const cmd = commandStr.trim();
    if (!cmd.startsWith('/')) return;
    setLoading(true);
    setError(null);
    setCmdResult(null);
    try {
      const res = await api.runCommand(cmd);
      setCmdResult(res);
      if (
        res.status === 'ok' &&
        (cmd.startsWith('/note') ||
          cmd.startsWith('/sync') ||
          cmd.startsWith('/clip') ||
          cmd.startsWith('/share') ||
          cmd.startsWith('/funnel') ||
          cmd.startsWith('/ocr') ||
          cmd.startsWith('/focus') ||
          cmd.startsWith('/tunnel'))
      ) {
        onDataMutated();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Command execution failed.');
    } finally {
      setLoading(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Tab') {
      e.preventDefault();
      setMode((prev) => (prev === 'fast' ? 'hindsight' : prev === 'hindsight' ? 'command' : 'fast'));
      return;
    }
    if (mode !== 'command' && hits.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActiveIndex((i) => (i + 1) % hits.length);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActiveIndex((i) => (i - 1 + hits.length) % hits.length);
      } else if (e.key === 'Enter') {
        e.preventDefault();
        const chosen = hits[activeIndex];
        if (chosen) {
          onSelectNote(chosen.item_id);
          onClose();
        }
      }
    } else if (mode === 'command' && e.key === 'Enter') {
      e.preventDefault();
      if (query.trim().startsWith('/')) {
        void executeSlash(query);
      }
    }
  };

  const visiblePresets = isAdmin
    ? SLASH_PRESETS
    : SLASH_PRESETS.filter((item) => item.memberAllowed);

  useEffect(() => {
    if (!isAdmin && mode === 'hindsight') {
      setMode('fast');
    }
  }, [isAdmin, mode]);

  return (
    <dialog
      ref={dialogRef}
      className="vault-dialog"
      aria-labelledby="omnibar-title"
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = '';
        onClose();
      }}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="dialog-head">
        <h2 id="omnibar-title" className="dialog-title">
          Command Palette
        </h2>
        <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close command palette">
          <CloseIcon size={14} />
          Close
        </button>
      </div>

      <div className="dialog-body">
        <div className="seg-tabs" role="tablist" aria-label="Omnibar mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'fast'}
            className="seg-tab"
            onClick={() => setMode('fast')}
          >
            Fast FTS5
          </button>
          {isAdmin && (
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'hindsight'}
              className="seg-tab"
              onClick={() => setMode('hindsight')}
            >
              ? Hindsight Recall
            </button>
          )}
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'command'}
            className="seg-tab"
            onClick={() => {
              setMode('command');
              if (!query.startsWith('/')) setQuery('/');
            }}
          >
            / Slash Commands
          </button>
        </div>

        <div className="inline-form">
          <input
            ref={inputRef}
            type="search"
            className="input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            autoFocus
            aria-label="Search or enter a slash command"
            placeholder={
              mode === 'command'
                ? isAdmin
                  ? 'Type /status, /whoami, /note <title> | <body>, or /clip <text>'
                  : 'Type /status, /whoami, or /clip <text>'
                : mode === 'hindsight'
                  ? 'Ask a natural language recall query (falls back to FTS5 if offline)'
                  : 'Search SQLite FTS5 across indexed records...'
            }
          />
          {mode === 'command' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={loading || !query.trim().startsWith('/')}
              onClick={() => void executeSlash(query)}
            >
              Run
            </button>
          )}
        </div>

        <div className="panel-meta">
          Press Tab to switch modes, Arrow keys to select, Enter to open or run, Esc to close.
        </div>

        {error && (
          <div className="state-box state-error" role="alert">
            <strong>Request failed:</strong> {error}
          </div>
        )}

        {loading && (
          <div className="state-box" aria-live="polite">
            Querying VaultOS...
          </div>
        )}

        {mode !== 'command' && !loading && (
          <>
            {fallback && (
              <div className="notice-bar">
                <strong>Offline Fallback Active:</strong> Hindsight container is stopped. Results below are served from SQLite FTS5.
              </div>
            )}
            {reflection && (
              <div className="state-box">
                <strong>Recall Summary:</strong> {reflection}
              </div>
            )}
            {hits.length > 0 ? (
              <div>
                <div className="panel-meta" style={{ marginBottom: 8 }}>
                  {hits.length} result(s){elapsedMs !== null ? ` in ${elapsedMs} ms` : ''}
                </div>
                <div className="note-list">
                  {hits.map((hit, idx) => (
                    <button
                      key={`${hit.item_id}-${idx}`}
                      type="button"
                      className="note-row-btn"
                      aria-selected={idx === activeIndex}
                      onClick={() => {
                        onSelectNote(hit.item_id);
                        onClose();
                      }}
                    >
                      <div>
                        <div className="note-row-title">{hit.title}</div>
                        <div className="note-row-meta">{hit.item_id}</div>
                        {hit.snippet && <div className="note-row-preview">{hit.snippet}</div>}
                      </div>
                      <span className="tag-box">{hit.source_module}</span>
                    </button>
                  ))}
                </div>
              </div>
            ) : query.replace(/^\?/, '').trim() ? (
              <div className="state-box">
                <strong>No matching records found.</strong> Try another keyword.
              </div>
            ) : (
              <div className="state-box">
                <SearchIcon size={14} /> Type keywords to search SQLite FTS5 immediately, or switch to <code>/</code> for live commands.
              </div>
            )}
          </>
        )}

        {mode === 'command' && (
          <div className="form-stack">
            {cmdResult && (
              <div className="state-box" aria-live="polite">
                <strong>{cmdResult.title}</strong>
                <div style={{ marginTop: 4 }}>{cmdResult.message}</div>
              </div>
            )}
            <div className="panel-meta">Available Slash Commands</div>
            <div className="note-list">
              {visiblePresets.map((item) => (
                <button
                  key={item.cmd}
                  type="button"
                  className="note-row-btn"
                  onClick={() => {
                    setQuery(item.cmd);
                    void executeSlash(item.cmd);
                  }}
                >
                  <div>
                    <div className="note-row-title mono">{item.cmd}</div>
                    <div className="note-row-preview">{item.desc}</div>
                  </div>
                  <span className="tag-box tag-accent">
                    {item.category}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </dialog>
  );
};
