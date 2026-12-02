import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api, type ClipItem, type ClipQrResponse } from '../api/client';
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
  { id: 'text', label: 'Text / Code' },
  { id: 'url', label: 'URLs' },
  { id: 'image', label: 'Images / Files' },
  { id: 'audio', label: 'Voice / Audio' },
  { id: 'clipboard', label: 'Clipboard 30d' },
];

export const ClipDropView: React.FC<ClipDropViewProps> = ({ isAdmin, onDataMutated, onOpenInTunnel }) => {
  const [filterType, setFilterType] = useState('all');
  const [clips, setClips] = useState<ClipItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [clipType, setClipType] = useState<'TEXT' | 'CODE' | 'URL'>('TEXT');
  const [title, setTitle] = useState('');
  const [textContent, setTextContent] = useState('');
  const [autoPipeline, setAutoPipeline] = useState(false);
  const [submitting, setSubmitting] = useState(false);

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

  useEffect(() => {
    const dialog = qrDialogRef.current;
    if (!dialog) return;
    if (qrOpen && !dialog.open) dialog.showModal();
    else if (!qrOpen && dialog.open) dialog.close();
  }, [qrOpen]);

  const loadFeed = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getClipFeed(filterType, 60);
      setClips(res.clips);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load ClipDrop feed.');
    } finally {
      setLoading(false);
    }
  }, [filterType]);

  useEffect(() => {
    void loadFeed();
  }, [loadFeed]);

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
      });
      setTitle('');
      setTextContent('');
      setNotice('Clip dropped and indexed in SQLite FTS5.');
      await loadFeed();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to drop clip.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      await api.dropFileClip(file, { auto_pipeline: autoPipeline });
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

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">ClipDrop (MOD-02)</h1>
          <p className="page-subtitle">
            Cross-device dropzone for text, code, URLs, images, files, voice memos, 30-day Clipboard Time Machine, and dual-mode QR handoff.
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void loadFeed()}>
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
          <strong>ClipDrop error:</strong> {error}
        </div>
      )}

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">New Drop</h2>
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
          <div className="inline-form">
            <select
              className="select"
              style={{ maxWidth: 160 }}
              value={clipType}
              onChange={(e) => setClipType(e.target.value as 'TEXT' | 'CODE' | 'URL')}
              aria-label="Clip type"
            >
              <option value="TEXT">Text</option>
              <option value="CODE">Code</option>
              <option value="URL">URL</option>
            </select>
            <input
              className="input"
              placeholder="Optional title..."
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
            placeholder="Paste text, code snippet, or https:// URL to broadcast across your Tailnet..."
            value={textContent}
            onChange={(e) => setTextContent(e.target.value)}
            required
          />

          <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.86rem' }}>
              <input
                type="checkbox"
                checked={autoPipeline}
                onChange={(e) => setAutoPipeline(e.target.checked)}
              />
              Auto-run EventBus pipeline (OCR on images / LinkRot on URLs)
            </label>
            <button type="submit" className="btn btn-primary" disabled={submitting || !textContent.trim()}>
              <ClipboardIcon size={14} />
              {submitting ? 'Saving...' : 'Drop to Tailnet'}
            </button>
          </div>
        </form>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div className="seg-tabs" role="tablist" aria-label="ClipDrop feed filters">
            {FILTERS.map((f) => (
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
          <span className="panel-meta">{clips.length} clip(s)</span>
        </div>

        {loading ? (
          <div className="state-box">Loading ClipDrop feed...</div>
        ) : clips.length === 0 ? (
          <div className="state-box">
            <strong>No clips in this filter.</strong> Drop text, a URL, or a file above to sync across your devices.
          </div>
        ) : (
          <div className="form-stack">
            {clips.map((clip) => (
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
                      <span className="tag-box tag-accent">{clip.clip_type}</span>
                      {clip.is_pinned === 1 && <span className="tag-box">PINNED</span>}
                      {clip.is_clipboard_auto === 1 && <span className="tag-box">CLIPBOARD 30D</span>}
                      <strong>{clip.title || clip.clip_id}</strong>
                    </div>
                    <div className="panel-meta mono" style={{ marginTop: 4 }}>
                      {clip.source_node} | {clip.created_at}
                    </div>
                  </div>

                  <div className="btn-row">
                    {clip.file_path && (
                      <a
                        className="btn btn-sm"
                        href={`/api/clipdrop/${encodeURIComponent(clip.clip_id)}/raw`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <DownloadIcon size={13} /> Open
                      </a>
                    )}
                    {isAdmin && clip.clip_type === 'IMAGE' && clip.file_path && (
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
                    <button type="button" className="btn btn-sm" onClick={() => void handlePin(clip.clip_id)}>
                      {clip.is_pinned === 1 ? 'Unpin' : 'Pin'}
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
            ))}
          </div>
        )}
      </section>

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
