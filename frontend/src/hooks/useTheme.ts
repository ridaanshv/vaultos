import { useCallback, useEffect, useState } from 'react';

export type ResolvedTheme = 'light' | 'dark';

function getSystemScheme(): ResolvedTheme {
  if (typeof window === 'undefined' || !window.matchMedia) return 'light';
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

function readStoredScheme(): ResolvedTheme | null {
  try {
    const val = localStorage.getItem('color-scheme');
    if (val === 'light' || val === 'dark') return val;
  } catch {
    // Ignore storage access errors in restricted modes
  }
  return null;
}

function applyMetaScheme(stored: ResolvedTheme | null): void {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute('content', stored ?? 'light dark');
  }
}

export function useTheme() {
  const [stored, setStored] = useState<ResolvedTheme | null>(() => readStoredScheme());
  const [system, setSystem] = useState<ResolvedTheme>(() => getSystemScheme());

  const resolved: ResolvedTheme = stored ?? system;

  useEffect(() => {
    applyMetaScheme(stored);
  }, [stored]);

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const onMediaChange = (e: MediaQueryListEvent) => {
      setSystem(e.matches ? 'dark' : 'light');
    };
    media.addEventListener('change', onMediaChange);

    const onStorage = (e: StorageEvent) => {
      if (e.key === 'color-scheme') {
        const next = readStoredScheme();
        setStored(next);
        applyMetaScheme(next);
      }
    };
    window.addEventListener('storage', onStorage);

    return () => {
      media.removeEventListener('change', onMediaChange);
      window.removeEventListener('storage', onStorage);
    };
  }, []);

  const toggleTheme = useCallback(() => {
    const currentResolved: ResolvedTheme = stored ?? getSystemScheme();
    const target: ResolvedTheme = currentResolved === 'dark' ? 'light' : 'dark';
    const currentSystem = getSystemScheme();

    try {
      if (target === currentSystem) {
        localStorage.removeItem('color-scheme');
        setStored(null);
        applyMetaScheme(null);
      } else {
        localStorage.setItem('color-scheme', target);
        setStored(target);
        applyMetaScheme(target);
      }
    } catch {
      setStored(target);
      applyMetaScheme(target);
    }
  }, [stored]);

  return {
    resolved,
    isOverride: stored !== null,
    toggleTheme,
  };
}
