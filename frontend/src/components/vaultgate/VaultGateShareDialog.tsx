import React, { useEffect, useRef, useState } from 'react';
import { api, type VaultGateShare } from '../../api/client';
import { useDialogLightDismiss } from '../../hooks/useDialogLightDismiss';
import { CloseIcon, LinkShareIcon, LockIcon } from '../icons/VaultIcons';

export interface ShareDialogTarget {
  mode: 'FILE_DOWNLOAD' | 'CLIP_VIEW' | 'UPLOAD_DROPBOX';
  relativeVaultPath?: string;
  clipId?: string;
  label: string;
}

interface VaultGateShareDialogProps {
  open: boolean;
  target: ShareDialogTarget | null;
  onClose: () => void;
  onCreated: () => void;
}

const TTL_OPTIONS = [
  { label: '15 min', minutes: 15 },
  { label: '1 hour', minutes: 60 },
  { label: '24 hours', minutes: 1440 },
  { label: '7 days (max)', minutes: 10080 },
];

export const VaultGateShareDialog: React.FC<VaultGateShareDialogProps> = ({
  open,
  target,
  onClose,
  onCreated,
}) => {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [ttlMinutes, setTtlMinutes] = useState(60);
  const [maxDownloads, setMaxDownloads] = useState<string>('1');
  const [pin, setPin] = useState('');
  const [stripExif, setStripExif] = useState(true);
  const [displayTitle, setDisplayTitle] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdShare, setCreatedShare] = useState<VaultGateShare | null>(null);
  const [copied, setCopied] = useState(false);

  useDialogLightDismiss(dialogRef, onClose);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && target) {
      setDisplayTitle(target.label);
      setTtlMinutes(60);
      setMaxDownloads(target.mode === 'UPLOAD_DROPBOX' ? '5' : '1');
      setPin('');
      setStripExif(true);
      setError(null);
      setCreatedShare(null);
      setCopied(false);
      if (!dialog.open) dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open, target]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!target) return;
    setSubmitting(true);
    setError(null);
    try {
      const parsedMax = maxDownloads === 'unlimited' ? null : Number(maxDownloads);
      const res = await api.createVaultGateShare({
        share_mode: target.mode,
        relative_vault_path: target.relativeVaultPath,
        clip_id: target.clipId,
        display_title: displayTitle.trim() || target.label,
        ttl_minutes: ttlMinutes,
        max_downloads: parsedMax,
        pin: pin.trim() ? pin.trim() : null,
        strip_exif: stripExif,
      });
      setCreatedShare(res.share);
      onCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to create VaultGate share.');
    } finally {
      setSubmitting(false);
    }
  };

  const copyLink = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const absoluteLocalUrl = createdShare
    ? `${window.location.origin}${createdShare.local_url}`
    : '';

  return (
    <dialog
      ref={dialogRef}
      className="vault-dialog"
      aria-labelledby="vg-share-title"
      onClose={onClose}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="dialog-head">
        <h2 id="vg-share-title" className="dialog-title">
          <LinkShareIcon size={16} /> VaultGate Ephemeral Share (MOD-11)
        </h2>
        <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close share dialog">
          <CloseIcon size={14} /> Close
        </button>
      </div>

      <div className="dialog-body">
        {!createdShare ? (
          <form className="form-stack" onSubmit={handleSubmit}>
            <div className="state-box">
              <strong>Mode:</strong> <span className="mono">{target?.mode}</span>
              {target?.relativeVaultPath && (
                <div className="mono" style={{ marginTop: 4 }}>
                  Target: {target.relativeVaultPath}
                </div>
              )}
            </div>

            <div className="field">
              <label className="field-label" htmlFor="vg-display-title">
                Public Card Title
              </label>
              <input
                id="vg-display-title"
                className="input"
                value={displayTitle}
                onChange={(e) => setDisplayTitle(e.target.value)}
                required
                maxLength={160}
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="vg-ttl">
                Mandatory Expiry TTL (max 7 days)
              </label>
              <select
                id="vg-ttl"
                className="select"
                value={ttlMinutes}
                onChange={(e) => setTtlMinutes(Number(e.target.value))}
              >
                {TTL_OPTIONS.map((opt) => (
                  <option key={opt.minutes} value={opt.minutes}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="vg-max-dl">
                {target?.mode === 'UPLOAD_DROPBOX' ? 'Max Guest Uploads' : 'Download Burn Limit'}
              </label>
              <select
                id="vg-max-dl"
                className="select"
                value={maxDownloads}
                onChange={(e) => setMaxDownloads(e.target.value)}
              >
                <option value="1">1 (Burn after first access)</option>
                <option value="3">3 accesses</option>
                <option value="10">10 accesses</option>
                <option value="unlimited">Unlimited until TTL expiry</option>
              </select>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="vg-pin">
                Optional 4 to 6 Digit PIN (3-attempt permanent lockout)
              </label>
              <input
                id="vg-pin"
                className="input mono"
                inputMode="numeric"
                pattern="[0-9]{4,6}"
                maxLength={6}
                placeholder="Leave blank for link-only access"
                value={pin}
                onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 6))}
              />
            </div>

            {target?.mode === 'FILE_DOWNLOAD' && (
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.88rem' }}>
                <input
                  type="checkbox"
                  checked={stripExif}
                  onChange={(e) => setStripExif(e.target.checked)}
                />
                Scrub EXIF/GPS metadata automatically on image shares
              </label>
            )}

            {error && (
              <div className="state-box state-error" role="alert">
                {error}
              </div>
            )}

            <div className="btn-row">
              <button type="submit" className="btn btn-primary" disabled={submitting}>
                <LockIcon size={14} />
                {submitting ? 'Creating Share...' : 'Create Ephemeral Funnel Link'}
              </button>
              <button type="button" className="btn" onClick={onClose}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <div className="form-stack">
            <div className="notice-bar">
              <strong>Share Active.</strong> Token <code className="mono">{createdShare.token}</code> expires at{' '}
              <span className="mono">{createdShare.expires_at}</span>.
            </div>

            <div className="field">
              <span className="field-label">Local Airlock URL</span>
              <div className="inline-form">
                <input className="input mono" readOnly value={absoluteLocalUrl} aria-label="Local airlock URL" />
                <button type="button" className="btn btn-primary" onClick={() => void copyLink(absoluteLocalUrl)}>
                  {copied ? 'Copied' : 'Copy'}
                </button>
                <a className="btn" href={createdShare.local_url} target="_blank" rel="noreferrer">
                  Open Card
                </a>
              </div>
            </div>

            <div className="field">
              <span className="field-label">Tailscale Funnel Public URL</span>
              <input className="input mono" readOnly value={createdShare.public_url} aria-label="Tailscale Funnel public URL" />
            </div>

            {createdShare.qr_svg && (
              <div style={{ display: 'flex', justifyContent: 'center', padding: 12, background: '#FFFFFF', border: '1px solid var(--border-subtle)', borderRadius: 4 }}>
                <img
                  src={`data:image/svg+xml;utf8,${encodeURIComponent(createdShare.qr_svg)}`}
                  alt={`QR code for ${createdShare.display_title}`}
                  width={180}
                  height={180}
                />
              </div>
            )}

            <div className="btn-row">
              <button type="button" className="btn btn-primary" onClick={onClose}>
                Done
              </button>
            </div>
          </div>
        )}
      </div>
    </dialog>
  );
};
