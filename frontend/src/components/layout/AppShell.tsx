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
  MonitorIcon,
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
  | 'remote'
  | 'guard'
  | 'events'
  | 'roadmap'
  | 'privacy'
  | 'terms';

interface AppShellProps {
  route: NavRoute;
  onNavigate: (next: NavRoute) => void;
  identity: Identity | null;
  effectiveRole: 'ADMIN' | 'MEMBER';
  canSwitchRole?: boolean;
  memberPreview?: boolean;
  onToggleRolePreview?: () => void;
  funnelStatus: 'OFF' | 'ACTIVE';
  activeShares: number;
  focusActive?: boolean;
  theme: ResolvedTheme;
  onToggleTheme: () => void;
  onOpenOmnibar: () => void;
  children: React.ReactNode;
}

const FILES_AND_DROPS_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'vault', title: 'Home Vault', sub: 'Live shared drives & Magic Folders', icon: <FolderIcon size={16} /> },
  { id: 'clipdrop', title: 'ClipDrop', sub: 'Live drops, clipboard & QR', icon: <ClipboardIcon size={16} /> },
  { id: 'docforge', title: 'DocForge', sub: 'OCR, PDF tools & receipts', icon: <FileDocIcon size={16} /> },
  { id: 'vaultgate', title: 'VaultGate', sub: 'Expiring public links & DropBox', icon: <LinkShareIcon size={16} /> },
];

const INFRA_AND_VAULT_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'watchdog', title: 'Watchdog Blackbox', sub: 'Vitals, cold backups & shell', icon: <TerminalIcon size={16} /> },
  { id: 'lan', title: 'LAN Device Radar', sub: 'Household presence & Wake-on-LAN', icon: <RadarIcon size={16} /> },
  { id: 'deaddrop', title: 'Dead-Drop Vault', sub: 'Encrypted secrets & .env bundles', icon: <KeyVaultIcon size={16} /> },
  { id: 'devbridge', title: 'DevBridge & PingHub', sub: 'Git mirrors & live OTP relay', icon: <GitBranchIcon size={16} /> },
];

const NETWORK_AND_BROWSER_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'netlens', title: 'NetLens DNS Shield', sub: 'Tracker sinkhole & Focus Shield', icon: <FilterIcon size={16} /> },
  { id: 'tunnel', title: 'VaultTunnel Browser', sub: 'Airlocked remote tab & clipper', icon: <GlobeIcon size={16} /> },
  { id: 'remote', title: 'TailRemote', sub: 'Live desktop stream & peer wake', icon: <MonitorIcon size={16} /> },
];

const CONTROL_PLANE_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'overview', title: 'Overview & Memory', sub: 'Obsidian, FTS5 & Hindsight', icon: <FolderIcon size={16} /> },
  { id: 'guard', title: 'Tailscale Access Guard', sub: 'Devices, roles & Funnel jail', icon: <ShieldIcon size={16} /> },
  { id: 'events', title: 'Event Bus & Audit Log', sub: 'System events & pipelines', icon: <ActivityIcon size={16} /> },
];

const MEMBER_COMMON_NAV: Array<{ id: NavRoute; title: string; sub: string; icon: React.ReactNode }> = [
  { id: 'overview', title: 'Shared Hub', sub: 'Household workspace & search', icon: <FolderIcon size={16} /> },
  { id: 'vault', title: 'Shared Files', sub: 'Browse & upload to Shared', icon: <FolderIcon size={16} /> },
  { id: 'clipdrop', title: 'ClipDrop', sub: 'Shared text, links & images', icon: <ClipboardIcon size={16} /> },
  { id: 'docforge', title: 'DocForge', sub: 'OCR, PDF tools & receipts', icon: <FileDocIcon size={16} /> },
  { id: 'netlens', title: 'Network Shield', sub: 'Ad blocking & Focus status', icon: <FilterIcon size={16} /> },
  { id: 'remote', title: 'TailRemote', sub: 'Live desktop stream & control', icon: <MonitorIcon size={16} /> },
];

export const AppShell: React.FC<AppShellProps> = ({
  route,
  onNavigate,
  identity,
  effectiveRole,
  canSwitchRole = false,
  memberPreview = false,
  onToggleRolePreview,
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

  const renderNavList = (items: typeof FILES_AND_DROPS_NAV) => (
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

  const renderNavSections = () => {
    if (effectiveRole === 'MEMBER') {
      return (
        <div>
          <h2 className="nav-section-label">Shared Workspace</h2>
          {renderNavList(MEMBER_COMMON_NAV)}
        </div>
      );
    }

    return (
      <>
        <div>
          <h2 className="nav-section-label">Files &amp; Drops</h2>
          {renderNavList(FILES_AND_DROPS_NAV)}
        </div>

        <div>
          <h2 className="nav-section-label">Infrastructure &amp; Vault</h2>
          {renderNavList(INFRA_AND_VAULT_NAV)}
        </div>

        <div>
          <h2 className="nav-section-label">Network &amp; Browser</h2>
          {renderNavList(NETWORK_AND_BROWSER_NAV)}
        </div>

        <div>
          <h2 className="nav-section-label">Memory &amp; Control Plane</h2>
          {renderNavList(CONTROL_PLANE_NAV)}
        </div>

        <div>
          <h2 className="nav-section-label">System</h2>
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
                  <span className="nav-item-title">System Services</span>
                  <span className="nav-item-sub">11 active services &amp; storage</span>
                </span>
              </button>
            </li>
          </ul>
        </div>
      </>
    );
  };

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
          {canSwitchRole && onToggleRolePreview && (
            <button
              type="button"
              className={`btn btn-sm ${memberPreview ? 'btn-primary' : ''}`}
              onClick={onToggleRolePreview}
              aria-label={`Switch to ${memberPreview ? 'Admin' : 'Member'} view`}
            >
              View: <strong>{memberPreview ? 'Member' : 'Admin'}</strong>
            </button>
          )}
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
          {effectiveRole === 'ADMIN' && (
            <button
              type="button"
              className={`btn btn-sm status-chip ${activeShares > 0 ? 'btn-primary' : ''}`}
              onClick={() => handleSelectNav('vaultgate')}
              aria-label="Open VaultGate Funnel status"
            >
              Funnel: <strong>{activeShares > 0 ? `${activeShares} Active` : funnelStatus}</strong>
            </button>
          )}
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
              {identity.hostname} ({identity.tailscale_ip}) | {effectiveRole}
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
          <span>VaultOS v1.0 | Private Tailscale Personal Server</span>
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
