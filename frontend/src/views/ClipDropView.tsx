import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api, type ClipBridgeStatus, type ClipItem, type ClipQrResponse } from '../api/client';
import {
  ClipboardIcon,
  CloseIcon,
  DownloadIcon,
  LinkShareIcon,
  MicIcon,
  QrIcon,
  RefreshIcon,
  TrashIcon,
  UploadIcon,
} from '../components/icons/VaultIcons';
import {
  VaultGateShareDialog,
  type ShareDialogTarget,
} from '../components/vaultgate/VaultGateShareDialog';
import { useDialogLightDismiss } from '../hooks/useDialogLightDismiss';

interface ClipDropViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
  onOpenInTunnel?: (url: string) => void;
}

const FILTERS = [
  { id: 'all', label: 'All Drops' },
  { id: 'otp', label: 'OTP' },
  { id: 'text', label: 'Text / Code' },
  { id: 'url', label: 'URLs' },
  { id: 'image', label: 'Images / Files' },
  { id: 'audio', label: 'Voice / Audio' },
  { id: 'clipboard', label: 'Clipboard 30d' },
];

function formatCountdown(expiresAt: string | null): string | null {
  if (!expiresAt) return null;
  const ms = new Date(expiresAt).getTime() - Date.now();
  if (Number.isNaN(ms)) return null;
  if (ms <= 0) return 'Expiring...';
  const secs = Math.floor(ms / 1000);
  if (secs < 60) return `${secs}s left`;
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m left`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h left`;
  return `${Math.floor(hrs / 24)}d left`;
}

export const ClipDropView: React.FC<ClipDropViewProps> = ({ isAdmin, onDataMutated, onOpenInTunnel }) => {
  const [filterType, setFilterType] = useState('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [pinnedOnly, setPinnedOnly] = useState(false);

  const [clips, setClips] = useState<ClipItem[]>([]);
  const [bridge, setBridge] = useState<ClipBridgeStatus | null>(null);
  const [sseLive, setSseLive] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [clipType, setClipType] = useState<'AUTO' | 'TEXT' | 'CODE' | 'URL' | 'OTP'>('AUTO');
  const [title, setTitle] = useState('');
  const [textContent, setTextContent] = useState('');
  const [ttlChoice, setTtlChoice] = useState<string>('auto');
  const [dropPinned, setDropPinned] = useState(false);
  const [autoPipeline, setAutoPipeline] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [dragOver, setDragOver] = useState(false);

  const [editingClipId, setEditingClipId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editTtlChoice, setEditTtlChoice] = useState<string>('keep');

  const [lightboxClip, setLightboxClip] = useState<ClipItem | null>(null);
  const lightboxRef = useRef<HTMLDialogElement>(null);

  const [recording, setRecording] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [qrOpen, setQrOpen] = useState(false);
  const [qrClipId, setQrClipId] = useState<string | null>(null);
  const [qrMode, setQrMode] = useState<'tailnet' | 'funnel'>('tailnet');
  const [qrData, setQrData] = useState<ClipQrResponse | null>(null);
  const [qrLoading, setQrLoading] = useState(false);
  const qrDialogRef = useRef<HTMLDialogElement>(null);

  const [shareTarget, setShareTarget] = useState<ShareDialogTarget | null>(null);

  useDialogLightDismiss(qrDialogRef, () => setQrOpen(false));
  useDialogLightDismiss(lightboxRef, () => setLightboxClip(null));

  useEffect(() => {
    const dialog = qrDialogRef.current;
    if (!dialog) return;
    if (qrOpen && !dialog.open) dialog.showModal();
    else if (!qrOpen && dialog.open) dialog.close();
  }, [qrOpen]);

  useEffect(() => {
    const dialog = lightboxRef.current;
    if (!dialog) return;
    if (lightboxClip && !dialog.open) dialog.showModal();
    else if (!lightboxClip && dialog.open) dialog.close();
  }, [lightboxClip]);

  useEffect(() => {
    if (!isAdmin && (filterType === 'clipboard' || filterType === 'otp')) {
      setFilterType('all');
    }
  }, [isAdmin, filterType]);

  const parseTtlOption = (choice: string): number | null => {
    if (choice === 'auto') return null;
    if (choice === 'never') return 0;
    const n = Number(choice);
    return Number.isFinite(n) ? n : null;
  };

  const loadFeed = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getClipFeed(filterType, 80, searchQuery, pinnedOnly);
      setClips(res.clips);
      setBridge(res.bridge ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load ClipDrop feed.');
    } finally {
      setLoading(false);
    }
  }, [filterType, searchQuery, pinnedOnly]);

  useEffect(() => {
    void loadFeed();
  }, [loadFeed]);

  // Live SSE real-time feed updates
  useEffect(() => {
    if (typeof EventSource === 'undefined') return;
    const es = new EventSource('/api/clipdrop/stream');
    es.onopen = () => setSseLive(true);
    es.onerror = () => setSseLive(false);
    const refreshHandler = () => {
      void loadFeed();
    };
    es.addEventListener('connected', () => setSseLive(true));
    es.addEventListener('clip:created', refreshHandler);
    es.addEventListener('clip:updated', refreshHandler);
    es.addEventListener('clip:deleted', refreshHandler);
    es.addEventListener('clip:cleared', refreshHandler);
    return () => {
      es.close();
      setSseLive(false);
    };
  }, [loadFeed]);

  // Global Ctrl+V quick paste (when focus is not inside an input/textarea)
  useEffect(() => {
    const onPaste = async (ev: ClipboardEvent) => {
      const target = ev.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
        return;
      }
      const items = ev.clipboardData?.items;
      if (!items) return;
      for (let i = 0; i < items.length; i += 1) {
        const it = items[i];
        if (it.kind === 'file') {
          const f = it.getAsFile();
          if (f) {
            ev.preventDefault();
            setSubmitting(true);
            try {
              await api.dropFileClip(f, {
                ttl_seconds: parseTtlOption(ttlChoice),
                pinned: dropPinned,
              });
              setNotice(`Pasted image/file: ${f.name || 'clipboard'}.`);
              await loadFeed();
              onDataMutated();
            } catch (err) {
              setError(err instanceof Error ? err.message : 'Failed to paste file.');
            } finally {
              setSubmitting(false);
            }
            return;
          }
        }
      }
      const pastedText = ev.clipboardData?.getData('text/plain')?.trim();
      if (pastedText) {
        ev.preventDefault();
        setSubmitting(true);
        try {
          await api.dropTextClip({
            clip_type: 'AUTO',
            text_content: pastedText,
            ttl_seconds: parseTtlOption(ttlChoice),
            pinned: dropPinned,
          });
          setNotice('Pasted clipboard text directly to ClipDrop.');
          await loadFeed();
          onDataMutated();
        } catch (err) {
          setError(err instanceof Error ? err.message : 'Failed to paste text.');
        } finally {
          setSubmitting(false);
        }
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [ttlChoice, dropPinned, loadFeed, onDataMutated]);

  const handleDropText = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!textContent.trim()) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      await api.dropTextClip({
        clip_type: clipType,
        title: title.trim() || undefined,
        text_content: textContent.trim(),
        auto_pipeline: autoPipeline,
        ttl_seconds: parseTtlOption(ttlChoice),
        pinned: dropPinned,
      });
      setTitle('');
      setTextContent('');
      setNotice('Clip dropped.');
      await loadFeed();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to drop clip.');
    } finally {
      setSubmitting(false);
    }
  };

  const uploadDroppedFile = async (file: File) => {
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      await api.dropFileClip(file, {
        auto_pipeline: autoPipeline,
        ttl_seconds: parseTtlOption(ttlChoice),
        pinned: dropPinned,
      });
      setNotice(`Dropped file clip: ${file.name}.`);
      await loadFeed();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to drop file clip.');
    } finally {
      setSubmitting(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) await uploadDroppedFile(file);
  };

  const toggleVoiceMemo = async () => {
    setError(null);
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setRecording(false);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('Browser MediaRecorder is unavailable in this environment. Upload an audio file instead.');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      audioChunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) audioChunksRef.current.push(ev.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(audioChunksRef.current, { type: 'audio/webm' });
        const file = new File([blob], `voice-memo-${Date.now()}.webm`, { type: 'audio/webm' });
        try {
          await api.dropFileClip(file, { clip_type: 'AUDIO', title: 'Voice Memo' });
          setNotice('Voice memo saved to ClipDrop.');
          await loadFeed();
          onDataMutated();
        } catch (err) {
          setError(err instanceof Error ? err.message : 'Failed to upload voice memo.');
        }
      };
      mediaRecorderRef.current = mr;
      mr.start();
      setRecording(true);
    } catch {
      setError('Microphone permission denied or no microphone available.');
    }
  };

  const openQr = async (clipId: string, mode: 'tailnet' | 'funnel') => {
    setQrClipId(clipId);
    setQrMode(mode);
    setQrOpen(true);
    setQrLoading(true);
    setQrData(null);
    try {
      const res = await api.getClipQr(clipId, mode);
      setQrData(res);
      if (mode === 'funnel') onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate QR code.');
      setQrOpen(false);
    } finally {
      setQrLoading(false);
    }
  };

  const triggerDocForge = async (jobType: string, payload: Record<string, unknown>, label: string) => {
    setError(null);
    setNotice(null);
    try {
      const res = await api.createDocForgeJob({
        job_type: jobType,
        input_payload: payload,
        run_immediately: true,
      });
      setNotice(`${label} completed (Job ${res.job.job_id}: ${res.job.status}).`);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : `${label} failed.`);
    }
  };

  const handleCopyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setNotice(`Copied ${label} to clipboard.`);
    } catch {
      setError('Clipboard write permission denied by browser.');
    }
  };

  const handleSaveEdit = async (clipId: string) => {
    setError(null);
    try {
      const payload: { title?: string; ttl_seconds?: number; clear_expiry?: boolean } = {
        title: editTitle.trim(),
      };
      if (editTtlChoice === 'never') {
        payload.clear_expiry = true;
      } else if (editTtlChoice !== 'keep') {
        const secs = Number(editTtlChoice);
        if (Number.isFinite(secs) && secs > 0) payload.ttl_seconds = secs;
      }
      await api.updateClip(clipId, payload);
      setEditingClipId(null);
      setNotice('Clip updated.');
      await loadFeed();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update clip.');
    }
  };

  const handleClear = async (all: boolean) => {
    const label = all ? 'ALL clips (including pinned)' : 'all unpinned clips';
    if (!window.confirm(`Delete ${label}?`)) return;
    setError(null);
    try {
      const res = await api.clearClips(all);
      setNotice(`Cleared ${res.removed_count} clip(s).`);
      await loadFeed();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to clear clips.');
    }
  };

  const handlePin = async (clipId: string) => {
    try {
      await api.pinClip(clipId);
      await loadFeed();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to toggle pin.');
    }
  };

  const handleDelete = async (clipId: string) => {
    try {
      await api.deleteClip(clipId);
      setNotice('Clip deleted.');
      await loadFeed();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete clip.');
    }
  };

  const visibleFilters = isAdmin
    ? FILTERS
    : FILTERS.filter((f) => f.id !== 'clipboard' && f.id !== 'otp');

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">ClipDrop</h1>
          <p className="page-subtitle">
            {isAdmin
              ? 'Live SSE dropzone with smart OTP/URL detection, TTL expiry, Ctrl+V paste, voice memos, 30-day clipboard history, and QR handoff.'
              : 'Drop text, links, images, or files across your household Tailnet and hand them off by QR.'}
          </p>
        </div>
        <div className="btn-row">
          <span className={`tag-box ${sseLive ? 'tag-ok' : ''}`}>
            {sseLive ? 'LIVE SSE' : 'RECONNECTING'}
          </span>
          {bridge?.server_online && bridge.server_url && (
            <a
              className="btn"
              href={bridge.server_url}
              target="_blank"
              rel="noreferrer"
            >
              Open Standalone ClipDrop
            </a>
          )}
          <button type="button" className="btn" onClick={() => void loadFeed()}>
            <RefreshIcon size={15} /> Refresh
          </button>
        </div>
      </div>

      {bridge && bridge.mode !== 'internal_sqlite' && (
        <div className="notice-bar" role="status" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>
            <strong>Live ClipDrop Connected:</strong>{' '}
            <code className="mono">{bridge.live_dir}</code>
          </span>
          <span className={`tag-box ${bridge.server_online ? 'tag-ok' : 'tag-accent'}`}>
            {bridge.server_online ? 'LIVE SERVER (:3220)' : 'DIRECT DISK SYNC'}
          </span>
        </div>
      )}

      {notice && (
        <div className="notice-bar" role="status">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>ClipDrop error:</strong> {error}
        </div>
      )}

      <section
        className="panel"
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          const f = e.dataTransfer.files?.[0];
          if (f) void uploadDroppedFile(f);
        }}
        style={dragOver ? { outline: '2px dashed var(--accent)' } : undefined}
      >
        <div className="panel-head">
          <h2 className="panel-title">New Drop (or press Ctrl+V / drag file)</h2>
          <div className="btn-row">
            <input
              ref={fileInputRef}
              type="file"
              aria-label="Upload file or image to ClipDrop"
              style={{ display: 'none' }}
              onChange={(e) => void handleFileUpload(e)}
            />
            <button
              type="button"
              className="btn btn-sm"
              disabled={submitting}
              onClick={() => fileInputRef.current?.click()}
            >
              <UploadIcon size={14} /> Drop Image / File
            </button>
            <button
              type="button"
              className={`btn btn-sm ${recording ? 'btn-primary' : ''}`}
              onClick={() => void toggleVoiceMemo()}
            >
              <MicIcon size={14} /> {recording ? 'Stop Recording' : 'Voice Memo'}
            </button>
          </div>
        </div>

        <form className="form-stack" onSubmit={(e) => void handleDropText(e)}>
          <div className="inline-form" style={{ flexWrap: 'wrap' }}>
            <select
              className="select"
              style={{ maxWidth: 190 }}
              value={clipType}
              onChange={(e) => setClipType(e.target.value as 'AUTO' | 'TEXT' | 'CODE' | 'URL' | 'OTP')}
              aria-label="Clip type"
            >
              <option value="AUTO">Auto (OTP / URL / Text)</option>
              <option value="TEXT">Text</option>
              <option value="CODE">Code</option>
              <option value="URL">URL</option>
              <option value="OTP">OTP Code</option>
            </select>
            <select
              className="select"
              style={{ maxWidth: 170 }}
              value={ttlChoice}
              onChange={(e) => setTtlChoice(e.target.value)}
              aria-label="Expiry TTL"
            >
              <option value="auto">TTL: Auto (15m OTP)</option>
              <option value="never">TTL: Never</option>
              <option value="300">TTL: 5 minutes</option>
              <option value="900">TTL: 15 minutes</option>
              <option value="3600">TTL: 1 hour</option>
              <option value="86400">TTL: 24 hours</option>
              <option value="604800">TTL: 7 days</option>
            </select>
            <input
              className="input"
              placeholder="Optional label..."
              aria-label="Optional clip title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={160}
            />
          </div>

          <textarea
            className="textarea"
            rows={3}
            aria-label="Clip content"
            placeholder="Paste text, OTP message, code snippet, or https:// URL to broadcast across your Tailnet..."
            value={textContent}
            onChange={(e) => setTextContent(e.target.value)}
            required
          />

          <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 14, alignItems: 'center' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.86rem' }}>
                <input
                  type="checkbox"
                  checked={dropPinned}
                  onChange={(e) => setDropPinned(e.target.checked)}
                />
                Pin immediately
              </label>
              {isAdmin && (
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.86rem' }}>
                  <input
                    type="checkbox"
                    checked={autoPipeline}
                    onChange={(e) => setAutoPipeline(e.target.checked)}
                  />
                  Auto-run EventBus pipeline (OCR / LinkRot)
                </label>
              )}
            </div>
            <button type="submit" className="btn btn-primary" disabled={submitting || !textContent.trim()}>
              <ClipboardIcon size={14} />
              {submitting ? 'Saving...' : 'Drop to Tailnet'}
            </button>
          </div>
        </form>
      </section>

      <section className="panel">
        <div className="panel-head" style={{ flexWrap: 'wrap', gap: 10 }}>
          <div className="seg-tabs" role="tablist" aria-label="ClipDrop feed filters">
            {visibleFilters.map((f) => (
              <button
                key={f.id}
                type="button"
                role="tab"
                aria-selected={filterType === f.id}
                className="seg-tab"
                onClick={() => setFilterType(f.id)}
              >
                {f.label}
              </button>
            ))}
          </div>

          <div className="btn-row">
            <input
              type="search"
              className="input"
              style={{ maxWidth: 200 }}
              placeholder="Search clips..."
              aria-label="Search clips"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            <label style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: '0.84rem' }}>
              <input
                type="checkbox"
                checked={pinnedOnly}
                onChange={(e) => setPinnedOnly(e.target.checked)}
              />
              Pinned
            </label>
            {isAdmin && clips.length > 0 && (
              <>
                <button type="button" className="btn btn-sm" onClick={() => void handleClear(false)}>
                  Clear Unpinned
                </button>
                <button type="button" className="btn btn-sm" onClick={() => void handleClear(true)}>
                  Clear All
                </button>
              </>
            )}
            <span className="panel-meta">{clips.length} clip(s)</span>
          </div>
        </div>

        {loading ? (
          <div className="state-box">Loading ClipDrop feed...</div>
        ) : clips.length === 0 ? (
          <div className="state-box">
            <strong>No clips in this filter.</strong> Drop text, a URL, an OTP, or a file above to sync across your devices.
          </div>
        ) : (
          <div className="form-stack">
            {clips.map((clip) => {
              const countdown = clip.is_pinned ? null : formatCountdown(clip.expires_at);
              const isImg = clip.clip_type === 'IMAGE' && Boolean(clip.has_file || clip.file_path);
              const isEditing = editingClipId === clip.clip_id;
              return (
                <article
                  key={clip.clip_id}
                  style={{
                    border: '1px solid var(--border-subtle)',
                    borderRadius: 4,
                    padding: 14,
                    background: 'var(--bg-surface)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8, flexWrap: 'wrap' }}>
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        <span className="tag-box tag-accent">{clip.otp_code ? 'OTP' : clip.clip_type}</span>
                        {Boolean(clip.is_pinned) && <span className="tag-box">PINNED</span>}
                        {Boolean(clip.is_clipboard_auto) && <span className="tag-box">CLIPBOARD 30D</span>}
                        {countdown && <span className="tag-box">{countdown}</span>}
                        <strong>{clip.title || clip.clip_id}</strong>
                      </div>
                      <div className="panel-meta mono" style={{ marginTop: 4 }}>
                        {clip.source_node || 'ClipDrop'} | {clip.created_at}
                      </div>
                    </div>

                    <div className="btn-row">
                      {clip.otp_code && (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          onClick={() => void handleCopyText(clip.otp_code || '', `OTP ${clip.otp_code}`)}
                        >
                          Copy OTP ({clip.otp_code})
                        </button>
                      )}
                      {clip.text_content && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleCopyText(clip.text_content || '', 'clip text')}
                        >
                          Copy
                        </button>
                      )}
                      {clip.detected_url && (
                        <a
                          className="btn btn-sm"
                          href={clip.detected_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Open URL
                        </a>
                      )}
                      {(clip.has_file || clip.file_path) && (
                        <a
                          className="btn btn-sm"
                          href={`/api/clipdrop/${encodeURIComponent(clip.clip_id)}/raw`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          <DownloadIcon size={13} /> Open
                        </a>
                      )}
                      {isAdmin && isImg && clip.file_path && (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() =>
                              void triggerDocForge('OCR_EXTRACT', { source_path: clip.file_path, clip_id: clip.clip_id }, 'OCR')
                            }
                          >
                            OCR
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() =>
                              void triggerDocForge('IMAGE_REMBG', { source_path: clip.file_path }, 'Remove BG')
                            }
                          >
                            Remove BG
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() =>
                              void triggerDocForge('SNAPRECEIPT_PARSE', { source_path: clip.file_path }, 'Log Receipt')
                            }
                          >
                            Log Receipt
                          </button>
                        </>
                      )}
                      {isAdmin && clip.clip_type === 'URL' && clip.text_content && (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() =>
                              void triggerDocForge('LINKROT_ARCHIVE', { url: clip.text_content, clip_id: clip.clip_id }, 'Archive URL')
                            }
                          >
                            Archive URL
                          </button>
                          {onOpenInTunnel && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => onOpenInTunnel(clip.text_content || '')}
                            >
                              Open in VaultTunnel
                            </button>
                          )}
                        </>
                      )}
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void openQr(clip.clip_id, 'tailnet')}
                      >
                        <QrIcon size={13} /> QR
                      </button>
                      {isAdmin && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() =>
                            setShareTarget({
                              mode: 'CLIP_VIEW',
                              clipId: clip.clip_id,
                              label: clip.title || clip.clip_id,
                            })
                          }
                        >
                          <LinkShareIcon size={13} /> Funnel Share
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          if (isEditing) {
                            setEditingClipId(null);
                          } else {
                            setEditingClipId(clip.clip_id);
                            setEditTitle(clip.title || '');
                            setEditTtlChoice('keep');
                          }
                        }}
                      >
                        Edit
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => void handlePin(clip.clip_id)}>
                        {Boolean(clip.is_pinned) ? 'Unpin' : 'Pin'}
                      </button>
                      {isAdmin && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleDelete(clip.clip_id)}
                          aria-label="Delete clip"
                        >
                          <TrashIcon size={13} />
                        </button>
                      )}
                    </div>
                  </div>

                  {isEditing && (
                    <div className="inline-form" style={{ marginTop: 10, flexWrap: 'wrap' }}>
                      <input
                        className="input"
                        value={editTitle}
                        onChange={(e) => setEditTitle(e.target.value)}
                        placeholder="Label..."
                      />
                      <select
                        className="select"
                        style={{ maxWidth: 160 }}
                        value={editTtlChoice}
                        onChange={(e) => setEditTtlChoice(e.target.value)}
                      >
                        <option value="keep">Keep current TTL</option>
                        <option value="never">Never expire</option>
                        <option value="300">5 minutes</option>
                        <option value="900">15 minutes</option>
                        <option value="3600">1 hour</option>
                        <option value="86400">24 hours</option>
                      </select>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={() => void handleSaveEdit(clip.clip_id)}
                      >
                        Save
                      </button>
                    </div>
                  )}

                  {isImg && (
                    <div style={{ marginTop: 10 }}>
                      <img
                        src={`/api/clipdrop/${encodeURIComponent(clip.clip_id)}/raw`}
                        alt={clip.title || 'ClipDrop image'}
                        loading="lazy"
                        onClick={() => setLightboxClip(clip)}
                        style={{
                          maxWidth: 280,
                          maxHeight: 180,
                          objectFit: 'contain',
                          borderRadius: 4,
                          border: '1px solid var(--border-subtle)',
                          cursor: 'pointer',
                        }}
                      />
                    </div>
                  )}

                  {clip.text_content && (
                    <pre
                      style={{
                        marginTop: 10,
                        marginBottom: 0,
                        padding: 10,
                        background: 'var(--bg-raised)',
                        border: '1px solid var(--border-subtle)',
                        borderRadius: 4,
                        whiteSpace: 'pre-wrap',
                        wordBreak: 'break-word',
                        fontFamily: clip.clip_type === 'CODE' || clip.clip_type === 'URL' ? 'var(--font-mono)' : 'var(--font-sans)',
                        fontSize: '0.86rem',
                      }}
                    >
                      {clip.text_content}
                    </pre>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>

      <dialog
        ref={lightboxRef}
        className="vault-dialog vault-preview-dialog"
        aria-labelledby="clip-lightbox-title"
        onClose={() => setLightboxClip(null)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        {lightboxClip && (
          <>
            <div className="dialog-head">
              <h2 id="clip-lightbox-title" className="dialog-title">{lightboxClip.title || 'Image Preview'}</h2>
              <button type="button" className="btn btn-sm" onClick={() => setLightboxClip(null)}>
                <CloseIcon size={14} /> Close
              </button>
            </div>
            <div className="dialog-body" style={{ display: 'flex', justifyContent: 'center' }}>
              <img
                src={`/api/clipdrop/${encodeURIComponent(lightboxClip.clip_id)}/raw`}
                alt={lightboxClip.title || 'Image'}
                style={{ maxWidth: '100%', maxHeight: '72dvh', objectFit: 'contain' }}
              />
            </div>
          </>
        )}
      </dialog>

      <dialog
        ref={qrDialogRef}
        className="vault-dialog"
        aria-labelledby="clip-qr-title"
        onClose={() => setQrOpen(false)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <h2 id="clip-qr-title" className="dialog-title">
            <QrIcon size={16} /> Dual-Mode QR Handoff
          </h2>
          <button type="button" className="btn btn-sm" onClick={() => setQrOpen(false)}>
            <CloseIcon size={14} /> Close
          </button>
        </div>
        <div className="dialog-body">
          <div className="seg-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={qrMode === 'tailnet'}
              className="seg-tab"
              onClick={() => qrClipId && void openQr(qrClipId, 'tailnet')}
            >
              Tailnet Only
            </button>
            {isAdmin && (
              <button
                type="button"
                role="tab"
                aria-selected={qrMode === 'funnel'}
                className="seg-tab"
                onClick={() => qrClipId && void openQr(qrClipId, 'funnel')}
              >
                15m Guest Funnel
              </button>
            )}
          </div>

          {qrLoading ? (
            <div className="state-box">Generating SVG QR...</div>
          ) : qrData ? (
            <div className="form-stack">
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'center',
                  padding: 14,
                  background: '#FFFFFF',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 4,
                }}
              >
                <img
                  src={`data:image/svg+xml;utf8,${encodeURIComponent(qrData.qr_svg)}`}
                  alt="ClipDrop handoff QR code"
                  width={180}
                  height={180}
                />
              </div>
              <input className="input mono" readOnly value={qrData.url} aria-label="QR target URL" />
            </div>
          ) : null}
        </div>
      </dialog>

      <VaultGateShareDialog
        open={Boolean(shareTarget)}
        target={shareTarget}
        onClose={() => setShareTarget(null)}
        onCreated={onDataMutated}
      />
    </>
  );
};
