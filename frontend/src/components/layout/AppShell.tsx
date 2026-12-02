import React, { useEffect, useRef, useState } from 'react';
import type { Identity } from '../../api/client';
import { useDialogLightDismiss } from '../../hooks/useDialogLightDismiss';
import type { ResolvedTheme } from '../../hooks/useTheme';
import {
  ActivityIcon,
  ClipboardIcon,
  CloseIcon,
  FileDocIcon,
  FilterIcon,
  FolderIcon,
  GitBranchIcon,
  GlobeIcon,
  KeyVaultIcon,
  LayersIcon,
  LinkShareIcon,
  MenuIcon,
  MoonIcon,
  RadarIcon,
  SearchIcon,
  ShieldIcon,
  SunIcon,
  TerminalIcon,
  VaultMark,
} from '../icons/VaultIcons';

export type NavRoute =
  | 'overview'
  | 'vault'
  | 'clipdrop'
  | 'docforge'
  | 'vaultgate'
  | 'watchdog'
  | 'lan'
  | 'deaddrop'
  | 'devbridge'
  | 'netlens'
  | 'tunnel'
  | 'guard'
  | 'events'
  | 'roadmap'
  | 'privacy'
  | 'terms';

interface AppShellProps {
  route: NavRoute;
  onNavigate: (next: NavRoute) => void;
  identity: Identity | null;
  funnelStatus: 'OFF' | 'ACTIVE';
  activeShares: number;
  focusActive?: boolean;
  theme: ResolvedTheme;
  onToggleTheme: () => void;
  onOpenOmnibar: () => void;
  children: React.ReactNode;
}

const PHASE2_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'vault', title: 'Home Vault', sub: 'MOD-01 Files & Magic Folders', icon: <FolderIcon size={16} /> },
  { id: 'clipdrop', title: 'ClipDrop', sub: 'MOD-02 Drops, 30d Clipboard & QR', icon: <ClipboardIcon size={16} /> },
  { id: 'docforge', title: 'DocForge', sub: 'MOD-03 OCR, PDF, LinkRot & Receipts', icon: <FileDocIcon size={16} /> },
  { id: 'vaultgate', title: 'VaultGate', sub: 'MOD-11 Funnel Airlock & DropBox', icon: <LinkShareIcon size={16} /> },
];

const PHASE3_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'watchdog', title: 'Watchdog Blackbox', sub: 'MOD-05 Vitals, Backup & Shell', icon: <TerminalIcon size={16} /> },
  { id: 'lan', title: 'LAN Device Radar', sub: 'MOD-06 Presence & Wake-on-LAN', icon: <RadarIcon size={16} /> },
  { id: 'deaddrop', title: 'Dead-Drop Vault', sub: 'MOD-07 Argon2id + AES-256-GCM', icon: <KeyVaultIcon size={16} /> },
  { id: 'devbridge', title: 'DevBridge & PingHub', sub: 'MOD-09 Git Sync & MOD-10 OTP', icon: <GitBranchIcon size={16} /> },
];

const PHASE4_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'netlens', title: 'NetLens DNS Shield', sub: 'MOD-04 Sinkhole & Focus Mode', icon: <FilterIcon size={16} /> },
  { id: 'tunnel', title: 'VaultTunnel Browser', sub: 'MOD-08 Isolated Tab & Clipper', icon: <GlobeIcon size={16} /> },
];

const SPINE_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'overview', title: 'Overview & Memory', sub: 'Obsidian + FTS5 + Hindsight', icon: <FolderIcon size={16} /> },
  { id: 'guard', title: 'Tailscale WhoIs Guard', sub: 'Identity, Roles & Funnel Jail', icon: <ShieldIcon size={16} /> },
  { id: 'events', title: 'Event Bus & Audit Log', sub: 'SPINE-03 Events & Pipelines', icon: <ActivityIcon size={16} /> },
];

export const AppShell: React.FC<AppShellProps> = ({
  route,
  onNavigate,
  identity,
  funnelStatus,
  activeShares,
  focusActive = false,
  theme,
  onToggleTheme,
  onOpenOmnibar,
  children,
}) => {
  const drawerRef = useRef<HTMLDialogElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const closeDrawer = () => {
    setDrawerOpen(false);
    if (drawerRef.current?.open) {
      drawerRef.current.close();
    }
  };

  useDialogLightDismiss(drawerRef, closeDrawer);

  useEffect(() => {
    const drawer = drawerRef.current;
    if (!drawer) return;
    if (drawerOpen && !drawer.open) {
      drawer.showModal();
    } else if (!drawerOpen && drawer.open) {
      drawer.close();
    }
  }, [drawerOpen]);

  const handleSelectNav = (next: NavRoute) => {
    onNavigate(next);
    closeDrawer();
  };

  const renderNavList = (items: typeof PHASE2_NAV) => (
    <ul className="nav-list">
      {items.map((item) => (
        <li key={item.id}>
          <button
            type="button"
            className="nav-item-btn"
            aria-current={route === item.id ? 'page' : undefined}
            onClick={() => handleSelectNav(item.id)}
          >
            <span style={{ marginTop: 2 }}>{item.icon}</span>
            <span>
              <span className="nav-item-title">{item.title}</span>
              <span className="nav-item-sub">{item.sub}</span>
            </span>
          </button>
        </li>
      ))}
    </ul>
  );

  const renderNavSections = () => (
    <>
      <div>
        <h2 className="nav-section-label">Productivity Core (Phase 2)</h2>
        {renderNavList(PHASE2_NAV)}
      </div>

      <div>
        <h2 className="nav-section-label">Resilience &amp; Security (Phase 3)</h2>
        {renderNavList(PHASE3_NAV)}
      </div>

      <div>
        <h2 className="nav-section-label">Network &amp; Browser (Phase 4)</h2>
        {renderNavList(PHASE4_NAV)}
      </div>

      <div>
        <h2 className="nav-section-label">System Spine (Phase 1)</h2>
        {renderNavList(SPINE_NAV)}
      </div>

      <div>
        <h2 className="nav-section-label">Roadmap Modules</h2>
        <ul className="nav-list">
          <li>
            <button
              type="button"
              className="nav-item-btn"
              aria-current={route === 'roadmap' ? 'page' : undefined}
              onClick={() => handleSelectNav('roadmap')}
            >
              <span style={{ marginTop: 2 }}>
                <LayersIcon size={16} />
              </span>
              <span>
                <span className="nav-item-title">Phases 2 to 4</span>
                <span className="nav-item-sub">MOD-01 through MOD-11</span>
              </span>
            </button>
          </li>
        </ul>
      </div>
    </>
  );

  return (
    <div className="app-shell">
      <a href="#main-workspace" className="skip-link">
        Skip to main content
      </a>

      <header className="topbar">
        <div className="brand-group">
          <button
            type="button"
            className="btn btn-sm menu-trigger"
            aria-label="Open navigation menu"
            aria-expanded={drawerOpen}
            aria-controls="mobile-nav-drawer"
            onClick={() => setDrawerOpen(true)}
          >
            <MenuIcon size={16} />
            <span>Menu</span>
          </button>

          <button
            type="button"
            className="brand-btn"
            onClick={() => handleSelectNav('overview')}
            aria-label="VaultOS home"
          >
            <VaultMark size={26} />
            <span className="brand-wordmark">VaultOS</span>
          </button>

          <span className="identity-tag" title="Resolved via SPINE-01 Tailscale WhoIs">
            {identity ? (
              <>
                {identity.hostname} / <strong>{identity.role}</strong>
              </>
            ) : (
              'Resolving identity...'
            )}
          </span>
        </div>

        <button
          type="button"
          className="omnibar-trigger"
          onClick={onOpenOmnibar}
          aria-label="Open Command Palette (Ctrl+K)"
        >
          <span className="omnibar-trigger-left">
            <SearchIcon size={15} />
            <span>Search FTS5, ?recall, or /commands</span>
          </span>
          <span className="kbd">Ctrl+K</span>
        </button>

        <div className="topbar-right">
          {focusActive && (
            <button
              type="button"
              className="btn btn-sm btn-primary status-chip"
              onClick={() => handleSelectNav('netlens')}
              aria-label="NetLens Focus Shield active"
            >
              Focus: <strong>ON</strong>
            </button>
          )}
          <button
            type="button"
            className={`btn btn-sm status-chip ${activeShares > 0 ? 'btn-primary' : ''}`}
            onClick={() => handleSelectNav('vaultgate')}
            aria-label="Open VaultGate Funnel status"
          >
            Funnel: <strong>{activeShares > 0 ? `${activeShares} Active` : funnelStatus}</strong>
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={onToggleTheme}
            aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
          >
            {theme === 'dark' ? <SunIcon size={15} /> : <MoonIcon size={15} />}
            <span>{theme === 'dark' ? 'Light' : 'Dark'}</span>
          </button>
        </div>
      </header>

      <dialog
        id="mobile-nav-drawer"
        ref={drawerRef}
        className="mobile-drawer"
        aria-label="Navigation menu"
        onClose={() => setDrawerOpen(false)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <span className="brand-wordmark">VaultOS</span>
          <button type="button" className="btn btn-sm" onClick={closeDrawer} autoFocus aria-label="Close navigation menu">
            <CloseIcon size={14} />
            Close
          </button>
        </div>
        <div className="drawer-content">
          {identity && (
            <div className="state-box mono">
              {identity.hostname} ({identity.tailscale_ip}) | {identity.role}
            </div>
          )}
          <nav aria-label="Mobile navigation">{renderNavSections()}</nav>
        </div>
      </dialog>

      <div className="workspace-body">
        <aside className="nav-rail" aria-label="Primary navigation">
          {renderNavSections()}
        </aside>

        <main id="main-workspace" className="main-content" tabIndex={-1}>
          {children}
        </main>
      </div>

      <footer className="app-footer">
        <div className="footer-inner">
          <span>VaultOS (TailCore) Phase 3 | Local Tailnet Modular Monolith</span>
          <div className="footer-links">
            <button
              type="button"
              className="footer-link-btn"
              onClick={() => handleSelectNav('privacy')}
            >
              Privacy Policy
            </button>
            <button
              type="button"
              className="footer-link-btn"
              onClick={() => handleSelectNav('terms')}
            >
              Terms &amp; Security Boundaries
            </button>
          </div>
        </div>
      </footer>
    </div>
  );
};
