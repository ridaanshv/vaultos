import React, { useEffect, useState } from 'react';
import { api, type PingHubOtpItem } from '../../api/client';
import { BellIcon, CloseIcon } from '../icons/VaultIcons';

interface PingHubToastProps {
  enabled: boolean;
}

export const PingHubToast: React.FC<PingHubToastProps> = ({ enabled }) => {
  const [activeOtp, setActiveOtp] = useState<PingHubOtpItem | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!enabled || typeof EventSource === 'undefined') return;
    const es = new EventSource('/api/pinghub/stream');
    const onOtp = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as PingHubOtpItem;
        setActiveOtp(parsed);
        setCopied(false);
      } catch {
        // ignore malformed frames
      }
    };
    es.addEventListener('otp_received', onOtp as EventListener);
    return () => {
      es.removeEventListener('otp_received', onOtp as EventListener);
      es.close();
    };
  }, [enabled]);

  useEffect(() => {
    if (!activeOtp) return;
    const timer = setInterval(() => {
      setActiveOtp((prev) => {
        if (!prev) return null;
        const nextTtl = prev.expires_in_seconds - 1;
        return nextTtl <= 0 ? null : { ...prev, expires_in_seconds: nextTtl };
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [activeOtp?.ping_id]);

  if (!activeOtp) return null;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(activeOtp.otp_code);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  const handleDismiss = async () => {
    const id = activeOtp.ping_id;
    setActiveOtp(null);
    try {
      await api.dismissPingHubOtp(id);
    } catch {
      // already expired
    }
  };

  return (
    <aside
      aria-live="polite"
      aria-label="PingHub ephemeral OTP alert"
      style={{
        position: 'fixed',
        right: 16,
        bottom: 16,
        zIndex: 50,
        width: 'min(340px, calc(100vw - 32px))',
        background: 'var(--bg-surface)',
        border: '1px solid var(--accent)',
        borderRadius: 4,
        padding: 14,
        boxShadow: '0 10px 28px rgba(0, 0, 0, 0.18)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: '0.88rem' }}>
          <BellIcon size={15} />
          <span>PingHub OTP ({activeOtp.sender})</span>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void handleDismiss()}
          aria-label="Dismiss OTP toast"
        >
          <CloseIcon size={13} />
        </button>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 10, gap: 10 }}>
        <span className="mono" style={{ fontSize: '1.45rem', fontWeight: 700, letterSpacing: '0.08em' }}>
          {activeOtp.otp_code}
        </span>
        <button type="button" className="btn btn-primary btn-sm" onClick={() => void handleCopy()}>
          {copied ? 'Copied' : 'Copy OTP'}
        </button>
      </div>

      <div className="panel-meta mono" style={{ marginTop: 8 }}>
        RAM-only | auto-expires in {activeOtp.expires_in_seconds}s
      </div>
    </aside>
  );
};
