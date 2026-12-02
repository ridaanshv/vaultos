import React from 'react';

export const PrivacyView: React.FC = () => (
  <>
    <div className="page-header">
      <div>
        <h1 className="page-title">Privacy Policy (Self-Hosted Tailnet Deployment)</h1>
        <p className="page-subtitle">
          How VaultOS stores, isolates, and protects data on your private Windows 11 home server.
        </p>
      </div>
    </div>

    <section className="panel form-stack">
      <h2 className="panel-title">1. Local-First Data Ownership</h2>
      <p style={{ margin: 0 }}>
        All structured state (<code>vaultos.db</code>) and Obsidian Markdown notes (<code>ObsidianVault/</code>) remain strictly on your local server storage directory configured in <code>config/vaultos.yaml</code>. VaultOS includes zero third-party analytics, ad trackers, or external telemetry beacons.
      </p>

      <h2 className="panel-title">2. Cryptographic Secret &amp; OTP Isolation</h2>
      <p style={{ margin: 0 }}>
        The 3-Tier Memory Router enforces a hard server-side block preventing Dead-Drop encrypted secrets and PingHub 60-second ephemeral OTP payloads from ever being written to Obsidian Markdown files, indexed in FTS5, sent to Hindsight, or exposed via Tailscale Funnel.
      </p>

      <h2 className="panel-title">3. Tailscale Identity &amp; Scoped External Sharing</h2>
      <p style={{ margin: 0 }}>
        Internal endpoints accept requests only from authorized Tailnet peers or localhost. Any external request carrying the <code>Tailscale-Funnel-Request</code> header is restricted to <code>/public/s/*</code> and receives <code>403 Forbidden</code> on all private API and dashboard routes.
      </p>
    </section>
  </>
);

export const TermsView: React.FC = () => (
  <>
    <div className="page-header">
      <div>
        <h1 className="page-title">Terms &amp; Security Boundaries</h1>
        <p className="page-subtitle">
          Operational rules for running VaultOS on a personal Windows 11 server across a Tailscale Tailnet.
        </p>
      </div>
    </div>

    <section className="panel form-stack">
      <h2 className="panel-title">1. Operator Responsibility</h2>
      <p style={{ margin: 0 }}>
        VaultOS is self-hosted software operated solely by the server owner. Configure explicit <code>admin_logins</code> and <code>admin_nodes</code> in <code>config/vaultos.yaml</code> before granting shared Tailnet access to family or guest devices.
      </p>

      <h2 className="panel-title">2. Zero-Standing-Exposure Funnel Policy</h2>
      <p style={{ margin: 0 }}>
        External sharing through VaultGate (Phase 2) mounts Tailscale Funnel exclusively on <code>/public/s</code> with mandatory expiration timestamps and automatic listener teardown once active shares reach zero.
      </p>

      <h2 className="panel-title">3. Backup &amp; Recovery</h2>
      <p style={{ margin: 0 }}>
        SQLite runs in WAL mode for crash resilience. Maintain regular encrypted off-box backups of <code>vault_data/vaultos.db</code> and <code>vault_data/storage/ObsidianVault/</code>.
      </p>
    </section>
  </>
);
