import React, { useCallback, useEffect, useState } from 'react';
import { api, type SpineStatus } from './api/client';
import { AppShell, type NavRoute } from './components/layout/AppShell';
import { OmnibarDialog } from './components/omnibar/OmnibarDialog';
import { PingHubToast } from './components/pinghub/PingHubToast';
import { useTheme } from './hooks/useTheme';
import { ClipDropView } from './views/ClipDropView';
import { DeadDropView } from './views/DeadDropView';
import { DevBridgeView } from './views/DevBridgeView';
import { DocForgeView } from './views/DocForgeView';
import { EventBusView } from './views/EventBusView';
import { HomeVaultView } from './views/HomeVaultView';
import { LanRadarView } from './views/LanRadarView';
import { PrivacyView, TermsView } from './views/LegalViews';
import { NetLensView } from './views/NetLensView';
import { OverviewMemoryView } from './views/OverviewMemoryView';
import { RoadmapView } from './views/RoadmapView';
import { TailscaleGuardView } from './views/TailscaleGuardView';
import { VaultGateView } from './views/VaultGateView';
import { VaultTunnelView } from './views/VaultTunnelView';
import { WatchdogView } from './views/WatchdogView';

function routeFromPathname(pathname: string): NavRoute {
  switch (pathname) {
    case '/vault':
      return 'vault';
    case '/clipdrop':
      return 'clipdrop';
    case '/docforge':
      return 'docforge';
    case '/vaultgate':
      return 'vaultgate';
    case '/watchdog':
      return 'watchdog';
    case '/lan':
      return 'lan';
    case '/deaddrop':
      return 'deaddrop';
    case '/devbridge':
      return 'devbridge';
    case '/netlens':
      return 'netlens';
    case '/tunnel':
      return 'tunnel';
    case '/guard':
      return 'guard';
    case '/events':
      return 'events';
    case '/roadmap':
      return 'roadmap';
    case '/privacy':
      return 'privacy';
    case '/terms':
      return 'terms';
    default:
      return 'overview';
  }
}

function pathnameFromRoute(route: NavRoute): string {
  return route === 'overview' ? '/' : `/${route}`;
}

export const App: React.FC = () => {
  const { resolved: theme, toggleTheme } = useTheme();
  const [route, setRoute] = useState<NavRoute>(() => routeFromPathname(window.location.pathname));
  const [status, setStatus] = useState<SpineStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [omnibarOpen, setOmnibarOpen] = useState(false);
  const [selectedNotePath, setSelectedNotePath] = useState<string | null>(null);
  const [pendingTunnelUrl, setPendingTunnelUrl] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const loadStatus = useCallback(async () => {
    try {
      const next = await api.getStatus();
      setStatus(next);
      setStatusError(null);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : 'Unable to reach VaultOS Spine API.');
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus, refreshTick]);

  useEffect(() => {
    const onPopState = () => setRoute(routeFromPathname(window.location.pathname));
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOmnibarOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const navigate = useCallback((next: NavRoute) => {
    setRoute(next);
    const targetPath = pathnameFromRoute(next);
    if (window.location.pathname !== targetPath) {
      window.history.pushState({}, '', targetPath);
    }
  }, []);

  const handleSelectNoteFromOmnibar = useCallback(
    (relativePath: string) => {
      setSelectedNotePath(relativePath);
      navigate('overview');
    },
    [navigate]
  );

  const triggerGlobalRefresh = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const handleOpenInTunnel = useCallback(
    (url: string) => {
      setPendingTunnelUrl(url);
      navigate('tunnel');
    },
    [navigate]
  );

  const isAdmin = status?.identity.role === 'ADMIN';

  return (
    <AppShell
      route={route}
      onNavigate={navigate}
      identity={status?.identity ?? null}
      funnelStatus={status?.funnel.status ?? 'OFF'}
      activeShares={status?.funnel.active_shares ?? 0}
      focusActive={status?.netlens?.focus_active ?? false}
      theme={theme}
      onToggleTheme={toggleTheme}
      onOpenOmnibar={() => setOmnibarOpen(true)}
    >
      {statusError && (
        <div className="state-box state-error" role="alert">
          <strong>Spine connection error:</strong> {statusError}
        </div>
      )}

      {route === 'overview' && (
        <OverviewMemoryView
          status={status}
          selectedNotePath={selectedNotePath}
          onSelectNotePath={setSelectedNotePath}
          refreshTick={refreshTick}
          onRefreshGlobal={triggerGlobalRefresh}
        />
      )}

      {route === 'vault' && (
        <HomeVaultView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'clipdrop' && (
        <ClipDropView
          isAdmin={isAdmin}
          onDataMutated={triggerGlobalRefresh}
          onOpenInTunnel={handleOpenInTunnel}
        />
      )}

      {route === 'docforge' && (
        <DocForgeView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'vaultgate' && (
        <VaultGateView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'watchdog' && (
        <WatchdogView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'lan' && (
        <LanRadarView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'deaddrop' && (
        <DeadDropView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'devbridge' && (
        <DevBridgeView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'netlens' && (
        <NetLensView isAdmin={isAdmin} onDataMutated={triggerGlobalRefresh} />
      )}

      {route === 'tunnel' && (
        <VaultTunnelView
          isAdmin={isAdmin}
          initialUrl={pendingTunnelUrl}
          onConsumeInitialUrl={() => setPendingTunnelUrl(null)}
          onDataMutated={triggerGlobalRefresh}
        />
      )}

      {route === 'guard' && <TailscaleGuardView identity={status?.identity ?? null} />}

      {route === 'events' && (
        <EventBusView
          isAdmin={isAdmin}
          onEventMutated={triggerGlobalRefresh}
        />
      )}

      {route === 'roadmap' && <RoadmapView status={status} />}

      {route === 'privacy' && <PrivacyView />}

      {route === 'terms' && <TermsView />}

      <OmnibarDialog
        open={omnibarOpen}
        onClose={() => setOmnibarOpen(false)}
        onSelectNote={handleSelectNoteFromOmnibar}
        onDataMutated={triggerGlobalRefresh}
      />

      <PingHubToast enabled={isAdmin} />
    </AppShell>
  );
};

export default App;
