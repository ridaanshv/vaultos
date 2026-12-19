import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type RemoteDisplay,
  type RemoteHostInfo,
  type RemotePeer,
  type RemoteSessionInfo,
  type RemoteStatusResponse,
} from '../api/client';
import {
  ClipboardIcon,
  CloseIcon,
  MonitorIcon,
  QrIcon,
  RefreshIcon,
  UploadIcon,
} from '../components/icons/VaultIcons';
import { useDialogLightDismiss } from '../hooks/useDialogLightDismiss';
import {
  createRemoteInputBridge,
  modifierMaskFromEvent,
  type RemoteInputBridge,
} from '../lib/tailremoteInput';

interface TailRemoteViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

type ConnState = 'idle' | 'connecting' | 'connected' | 'error';

function parseFrameHeader(buf: ArrayBuffer): {
  width: number;
  height: number;
  seq: number;
  encodeMs: number;
  jpeg: Blob;
} | null {
  if (buf.byteLength < 16) return null;
  const view = new DataView(buf);
  if (view.getUint8(0) !== 0x54 || view.getUint8(1) !== 0x52) return null; // "TR"
  const width = view.getUint16(2, true);
  const height = view.getUint16(4, true);
  const seq = view.getUint32(6, true);
  const encodeMs = view.getUint32(10, true);
  const jpeg = new Blob([buf.slice(14)], { type: 'image/jpeg' });
  return { width, height, seq, encodeMs, jpeg };
}

export const TailRemoteView: React.FC<TailRemoteViewProps> = ({ isAdmin, onDataMutated }) => {
  const [status, setStatus] = useState<RemoteStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [selectedHostId, setSelectedHostId] = useState<string>('local');
  const [selectedDisplayId, setSelectedDisplayId] = useState<string>('');
  const [streamMode, setStreamMode] = useState<'maxxing' | 'data_saver'>('maxxing');
  const [fps, setFps] = useState<number>(30);
  const [showCursor, setShowCursor] = useState<boolean>(true);
  const [viewOnly, setViewOnly] = useState<boolean>(true);
  const [fitMode, setFitMode] = useState<'fit' | 'actual'>('fit');
  const [isFullscreen, setIsFullscreen] = useState<boolean>(false);
  const [fsHudVisible, setFsHudVisible] = useState<boolean>(true);

  const [connState, setConnState] = useState<ConnState>('idle');
  const [activeSession, setActiveSession] = useState<RemoteSessionInfo | null>(null);
  const [liveFrames, setLiveFrames] = useState(0);
  const [liveFps, setLiveFps] = useState(0);
  const [liveEncodeMs, setLiveEncodeMs] = useState(0);
  const [liveKbps, setLiveKbps] = useState(0);
  const [liveResolution, setLiveResolution] = useState<string>('');

  const [unicodeText, setUnicodeText] = useState('');
  const [dropDest, setDropDest] = useState<'downloads' | 'desktop' | 'vault'>('downloads');
  const [dragHover, setDragHover] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [refreshingPeers, setRefreshingPeers] = useState(false);

  const [qrOpen, setQrOpen] = useState(false);
  const [setupOpen, setSetupOpen] = useState(false);
  const qrDialogRef = useRef<HTMLDialogElement>(null);
  const setupDialogRef = useRef<HTMLDialogElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const nativeFsActiveRef = useRef<boolean>(false);

  const wsRef = useRef<WebSocket | null>(null);
  const bridgeRef = useRef<RemoteInputBridge | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const viewOnlyRef = useRef<boolean>(viewOnly);
  const sameDeviceInitRef = useRef<boolean>(false);
  const decodingRef = useRef<boolean>(false);
  const frameStatsRef = useRef({ count: 0, bytes: 0, winStart: performance.now() });
  const touchStateRef = useRef<{
    fingers: number;
    startX: number;
    startY: number;
    lastY: number;
    moved: boolean;
    startedAt: number;
  }>({ fingers: 0, startX: 0, startY: 0, lastY: 0, moved: false, startedAt: 0 });

  useEffect(() => {
    viewOnlyRef.current = viewOnly;
  }, [viewOnly]);

  useDialogLightDismiss(qrDialogRef, () => setQrOpen(false));
  useDialogLightDismiss(setupDialogRef, () => setSetupOpen(false));

  useEffect(() => {
    const dialog = qrDialogRef.current;
    if (!dialog) return;
    if (qrOpen && !dialog.open) dialog.showModal();
    else if (!qrOpen && dialog.open) dialog.close();
  }, [qrOpen]);

  useEffect(() => {
    const dialog = setupDialogRef.current;
    if (!dialog) return;
    if (setupOpen && !dialog.open) dialog.showModal();
    else if (!setupOpen && dialog.open) dialog.close();
  }, [setupOpen]);

  const hosts: RemoteHostInfo[] = status?.hosts ?? [];
  const selectedHost = hosts.find((h) => h.id === selectedHostId) ?? hosts[0] ?? null;
  const availableDisplays: RemoteDisplay[] = selectedHost?.displays ?? status?.displays ?? [];

  const loadStatus = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await api.getRemoteStatus();
      setStatus(data);
      const nextHosts = data.hosts ?? [];
      setSelectedHostId((prevHost) => {
        const hostObj = nextHosts.find((h) => h.id === prevHost) ?? nextHosts[0];
        const nextHostId = hostObj?.id ?? 'local';
        const dispList = hostObj?.displays ?? data.displays ?? [];
        setSelectedDisplayId((prevDisp) => {
          if (prevDisp && dispList.some((d) => d.id === prevDisp)) return prevDisp;
          return dispList[0]?.id ?? '';
        });
        return nextHostId;
      });
      if (data.same_device && !sameDeviceInitRef.current) {
        sameDeviceInitRef.current = true;
        setViewOnly(true);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load TailRemote status.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const disconnect = useCallback(
    async (silent = false) => {
      bridgeRef.current?.releaseAll();
      bridgeRef.current = null;
      const ws = wsRef.current;
      wsRef.current = null;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
        try {
          ws.close();
        } catch {
          // ignore close race
        }
      }
      const sid = sessionIdRef.current;
      sessionIdRef.current = null;
      setActiveSession(null);
      setConnState('idle');
      if (sid) {
        try {
          await api.closeRemoteSession(sid);
        } catch {
          // session may already be closed
        }
        onDataMutated();
      }
      if (!silent) {
        setNotice('TailRemote session disconnected and all held inputs released.');
      }
    },
    [onDataMutated]
  );

  useEffect(() => {
    const onWindowBlur = () => {
      bridgeRef.current?.releaseAll();
    };
    const onPageHide = () => {
      bridgeRef.current?.releaseAll();
      const sid = sessionIdRef.current;
      if (sid) {
        sessionIdRef.current = null;
        void fetch(`/api/remote/sessions/${encodeURIComponent(sid)}`, {
          method: 'DELETE',
          keepalive: true,
        }).catch(() => {});
      }
    };
    window.addEventListener('blur', onWindowBlur);
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('blur', onWindowBlur);
      window.removeEventListener('pagehide', onPageHide);
      document.body.style.overflow = '';
      void disconnect(true);
    };
  }, [disconnect]);

  useEffect(() => {
    const onFsChange = () => {
      if (!document.fullscreenElement && nativeFsActiveRef.current) {
        nativeFsActiveRef.current = false;
        setIsFullscreen(false);
        document.body.style.overflow = '';
      }
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isFullscreen && connState !== 'connected') {
        setIsFullscreen(false);
        document.body.style.overflow = '';
        if (document.fullscreenElement) {
          void document.exitFullscreen().catch(() => {});
        }
      }
    };
    document.addEventListener('fullscreenchange', onFsChange);
    window.addEventListener('keydown', onEsc);
    return () => {
      document.removeEventListener('fullscreenchange', onFsChange);
      window.removeEventListener('keydown', onEsc);
    };
  }, [isFullscreen, connState]);

  const connect = async (
    overrideHostId?: string,
    overrideDisplayId?: string,
    overrideViewOnly?: boolean
  ) => {
    if (!isAdmin) return;
    const targetHostId = overrideHostId ?? selectedHostId;
    const targetDisplayId = overrideDisplayId ?? selectedDisplayId;
    const targetViewOnly = overrideViewOnly ?? viewOnly;
    setError(null);
    setNotice(null);
    await disconnect(true);
    setConnState('connecting');
    setLiveFrames(0);
    setLiveFps(0);
    setLiveKbps(0);
    frameStatsRef.current = { count: 0, bytes: 0, winStart: performance.now() };

    try {
      const created = await api.createRemoteSession({
        host_id: targetHostId,
        display_id: targetDisplayId || undefined,
        fps,
        mode: streamMode,
        view_only: targetViewOnly,
        show_cursor: showCursor,
      });
      const sess = created.session;
      sessionIdRef.current = sess.session_id;
      setActiveSession(sess);

      const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${wsProto}//${window.location.host}/api/remote/ws/${encodeURIComponent(sess.session_id)}`;
      const ws = new WebSocket(wsUrl);
      ws.binaryType = 'arraybuffer';
      wsRef.current = ws;

      bridgeRef.current = createRemoteInputBridge(
        (bytes) => {
          if (ws.readyState === WebSocket.OPEN && !viewOnlyRef.current) {
            ws.send(bytes);
          }
        },
        (payload) => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify(payload));
          }
        }
      );

      ws.onopen = () => {
        setConnState('connected');
        const label = sess.host_name ? `${sess.host_name} / ${sess.display_name}` : sess.display_name;
        setNotice(
          viewOnlyRef.current
            ? `Connected to ${label} in View-Only mode.`
            : `Connected to ${label} with interactive control.`
        );
        onDataMutated();
      };

      ws.onmessage = async (event) => {
        if (typeof event.data === 'string') {
          try {
            const msg = JSON.parse(event.data) as {
              type?: string;
              session?: RemoteSessionInfo;
              display?: RemoteDisplay;
            };
            if (msg.type === 'stats' && msg.session) {
              setActiveSession(msg.session);
            } else if (msg.type === 'display-changed' && msg.display) {
              setNotice(`Switched live display to ${msg.display.name}.`);
            }
          } catch {
            // ignore non-JSON text
          }
          return;
        }

        if (!(event.data instanceof ArrayBuffer)) return;
        const parsed = parseFrameHeader(event.data);
        if (!parsed) {
          if (ws.readyState === WebSocket.OPEN) ws.send('video-ready');
          return;
        }

        if (decodingRef.current) {
          if (ws.readyState === WebSocket.OPEN) ws.send('video-ready');
          return;
        }
        decodingRef.current = true;
        try {
          const bitmap = await createImageBitmap(parsed.jpeg);
          if (wsRef.current !== ws) {
            bitmap.close();
            return;
          }
          const canvas = canvasRef.current;
          if (canvas) {
            if (canvas.width !== parsed.width || canvas.height !== parsed.height) {
              canvas.width = parsed.width;
              canvas.height = parsed.height;
            }
            const ctx = canvas.getContext('2d');
            if (ctx) {
              ctx.drawImage(bitmap, 0, 0, parsed.width, parsed.height);
            }
          }
          bitmap.close();

          setLiveFrames((prev) => prev + 1);
          setLiveEncodeMs(parsed.encodeMs);
          setLiveResolution(`${parsed.width}x${parsed.height}`);

          const st = frameStatsRef.current;
          st.count += 1;
          st.bytes += event.data.byteLength;
          const now = performance.now();
          const dt = (now - st.winStart) / 1000;
          if (dt >= 1.0) {
            setLiveFps(Math.round((st.count / dt) * 10) / 10);
            setLiveKbps(Math.round(st.bytes / 1024 / dt));
            st.count = 0;
            st.bytes = 0;
            st.winStart = now;
          }
        } catch {
          // ignore transient decode drop
        } finally {
          decodingRef.current = false;
          if (ws.readyState === WebSocket.OPEN) {
            ws.send('video-ready');
          }
        }
      };

      ws.onerror = () => {
        setConnState('error');
        setError('Remote desktop WebSocket connection failed.');
      };

      ws.onclose = () => {
        if (wsRef.current === ws) {
          wsRef.current = null;
          bridgeRef.current = null;
          sessionIdRef.current = null;
          setActiveSession(null);
          setConnState((prev) => (prev === 'error' ? 'error' : 'idle'));
        }
      };
    } catch (err) {
      setConnState('error');
      setError(err instanceof Error ? err.message : 'Unable to start TailRemote session.');
    }
  };

  const applyLiveStreamUpdate = async (patch: {
    fps?: number;
    mode?: 'maxxing' | 'data_saver';
    view_only?: boolean;
    show_cursor?: boolean;
  }) => {
    const sid = sessionIdRef.current;
    if (!sid) return;
    try {
      const res = await api.updateRemoteStream(sid, patch);
      setActiveSession(res.session);
      if (patch.view_only !== undefined && wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'set-view-only', view_only: patch.view_only }));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update live stream settings.');
    }
  };

  const handleHostChange = async (nextHostId: string, autoConnect = false) => {
    await disconnect(true);
    setSelectedHostId(nextHostId);
    const nextHost = hosts.find((h) => h.id === nextHostId);
    const nextDispId = nextHost?.displays[0]?.id ?? '';
    setSelectedDisplayId(nextDispId);
    const nextVo = nextHostId === 'local' && Boolean(status?.same_device);
    setViewOnly(nextVo);
    viewOnlyRef.current = nextVo;
    if (autoConnect && nextDispId) {
      await connect(nextHostId, nextDispId, nextVo);
    }
  };

  const handleDisplayChange = async (nextId: string) => {
    setSelectedDisplayId(nextId);
    const sid = sessionIdRef.current;
    if (!sid) return;
    try {
      const res = await api.switchRemoteDisplay(sid, nextId);
      setActiveSession(res.session);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to switch display.');
    }
  };

  const normalizedCoords = (clientX: number, clientY: number): { x: number; y: number } | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const x = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const y = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    return { x, y };
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly || e.pointerType === 'touch') return;
    const pos = normalizedCoords(e.clientX, e.clientY);
    if (!pos) return;
    bridgeRef.current?.sendMove(pos.x, pos.y, modifierMaskFromEvent(e));
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly || e.pointerType === 'touch') return;
    e.preventDefault();
    stageRef.current?.focus({ preventScroll: true });
    const pos = normalizedCoords(e.clientX, e.clientY);
    if (!pos) return;
    bridgeRef.current?.sendButton(true, e.button, pos.x, pos.y, modifierMaskFromEvent(e));
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly || e.pointerType === 'touch') return;
    e.preventDefault();
    const pos = normalizedCoords(e.clientX, e.clientY);
    if (!pos) return;
    bridgeRef.current?.sendButton(false, e.button, pos.x, pos.y, modifierMaskFromEvent(e));
  };

  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly) return;
    e.preventDefault();
    const pos = normalizedCoords(e.clientX, e.clientY);
    if (!pos) return;
    bridgeRef.current?.sendWheel(pos.x, pos.y, e.deltaX, e.deltaY, modifierMaskFromEvent(e));
  };

  const handleTouchStart = (e: React.TouchEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly) return;
    const t0 = e.touches[0];
    if (!t0) return;
    touchStateRef.current = {
      fingers: e.touches.length,
      startX: t0.clientX,
      startY: t0.clientY,
      lastY: t0.clientY,
      moved: false,
      startedAt: performance.now(),
    };
  };

  const handleTouchMove = (e: React.TouchEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly) return;
    const t0 = e.touches[0];
    if (!t0) return;
    const st = touchStateRef.current;
    if (Math.hypot(t0.clientX - st.startX, t0.clientY - st.startY) > 6) {
      st.moved = true;
    }
    const pos = normalizedCoords(t0.clientX, t0.clientY);
    if (!pos) return;
    if (e.touches.length >= 2) {
      const dy = (st.lastY - t0.clientY) * 4;
      st.lastY = t0.clientY;
      bridgeRef.current?.sendWheel(pos.x, pos.y, 0, dy, 0);
    } else {
      bridgeRef.current?.sendMove(pos.x, pos.y, 0);
    }
  };

  const handleTouchEnd = (e: React.TouchEvent<HTMLCanvasElement>) => {
    if (connState !== 'connected' || viewOnly) return;
    const st = touchStateRef.current;
    if (!st.moved && performance.now() - st.startedAt < 350) {
      const changed = e.changedTouches[0];
      if (!changed) return;
      const pos = normalizedCoords(changed.clientX, changed.clientY);
      if (!pos) return;
      const btn = st.fingers >= 2 ? 2 : 0;
      bridgeRef.current?.sendButton(true, btn, pos.x, pos.y, 0);
      bridgeRef.current?.sendButton(false, btn, pos.x, pos.y, 0);
    }
  };

  const handleStageKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (connState !== 'connected' || viewOnly) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') return;
    e.preventDefault();
    bridgeRef.current?.sendKey(true, e.code, modifierMaskFromEvent(e), e.repeat);
  };

  const handleStageKeyUp = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (connState !== 'connected' || viewOnly) return;
    e.preventDefault();
    bridgeRef.current?.sendKey(false, e.code, modifierMaskFromEvent(e), false);
  };

  const handlePullClipboard = async () => {
    setError(null);
    try {
      const res = await api.getRemoteClipboard(selectedHostId);
      if (navigator.clipboard?.writeText && res.text) {
        await navigator.clipboard.writeText(res.text);
      }
      setNotice(
        res.text
          ? `Pulled ${res.text.length} chars from ${selectedHost?.name ?? 'host'} clipboard.`
          : `${selectedHost?.name ?? 'Host'} clipboard is empty.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to pull host clipboard.');
    }
  };

  const handlePushClipboard = async () => {
    setError(null);
    try {
      let text = unicodeText;
      if (!text && navigator.clipboard?.readText) {
        text = await navigator.clipboard.readText();
      }
      if (!text) {
        setNotice('Clipboard text is empty. Enter text in the box or copy text first.');
        return;
      }
      const res = await api.setRemoteClipboard(text, selectedHostId);
      setNotice(`Pushed ${res.chars} chars to ${selectedHost?.name ?? 'host'} clipboard.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to push to host clipboard.');
    }
  };

  const handleSendUnicodeText = (e: React.FormEvent) => {
    e.preventDefault();
    if (!unicodeText.trim() || connState !== 'connected' || viewOnly) return;
    bridgeRef.current?.sendUnicodeText(unicodeText);
    setNotice(`Typed ${unicodeText.length} Unicode characters on ${selectedHost?.name ?? 'host'}.`);
    setUnicodeText('');
  };

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploading(true);
    setError(null);
    try {
      const names: string[] = [];
      for (const f of Array.from(files)) {
        const res = await api.uploadRemoteFile(f, dropDest, selectedHostId);
        names.push(res.file.name);
      }
      setNotice(`Transferred ${names.join(', ')} to ${selectedHost?.name ?? 'host'} (${dropDest}).`);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'File transfer failed.');
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleRefreshPeers = async () => {
    setRefreshingPeers(true);
    setError(null);
    try {
      const res = await api.refreshRemotePeers();
      setStatus((prev) => (prev ? { ...prev, peers: res.peers } : prev));
      setNotice(`Probed Tailnet desktop peers (${res.count} found).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Peer discovery failed.');
    } finally {
      setRefreshingPeers(false);
    }
  };

  const handleWakePeer = async (peer: RemotePeer) => {
    setError(null);
    try {
      const target = peer.mac || peer.name;
      const res = await api.wakeRemotePeer(target);
      setNotice(`Sent Wake-on-LAN packet to ${peer.name} (${res.mac}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Unable to wake ${peer.name}.`);
    }
  };

  const enterFullscreen = () => {
    setIsFullscreen(true);
    setFsHudVisible(true);
    document.body.style.overflow = 'hidden';
    const el = stageRef.current;
    if (el && typeof el.requestFullscreen === 'function') {
      Promise.resolve(el.requestFullscreen())
        .then(() => {
          nativeFsActiveRef.current = true;
        })
        .catch(() => {
          nativeFsActiveRef.current = false;
        });
    }
  };

  const exitFullscreen = () => {
    setIsFullscreen(false);
    document.body.style.overflow = '';
    nativeFsActiveRef.current = false;
    if (document.fullscreenElement && typeof document.exitFullscreen === 'function') {
      void document.exitFullscreen().catch(() => {});
    }
  };

  const handleFullscreen = () => {
    if (isFullscreen || document.fullscreenElement) {
      exitFullscreen();
    } else {
      enterFullscreen();
    }
  };

  const installUrl = status?.agent_install_url || `${window.location.origin}/api/remote/agent-install.ps1`;
  const scriptUrl = status?.agent_script_url || `${window.location.origin}/api/remote/agent-script`;
  const installCommand = `irm "${installUrl}" | iex`;

  if (!isAdmin) {
    return (
      <>
        <div className="page-header">
          <div>
            <h1 className="page-title">TailRemote</h1>
            <p className="page-subtitle">Direct desktop streaming and input injection require ADMIN access.</p>
          </div>
        </div>
        <div className="state-box state-error" role="alert">
          <strong>ADMIN role required.</strong> TailRemote grants full keyboard and pointer control over the host machine and is restricted to owner devices.
        </div>
      </>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">TailRemote</h1>
          <p className="page-subtitle">
            Low-latency peer-to-peer remote desktop with binary input injection, display switching, clipboard sync, and Tailnet peer discovery.
          </p>
        </div>
        <div className="header-actions">
          <button type="button" className="btn" onClick={() => setSetupOpen(true)} disabled={!status}>
            <MonitorIcon size={15} /> Add Another PC
          </button>
          <button type="button" className="btn" onClick={() => setQrOpen(true)} disabled={!status}>
            <QrIcon size={15} /> QR Handoff
          </button>
          <button type="button" className="btn" onClick={() => void loadStatus()}>
            <RefreshIcon size={15} /> Refresh
          </button>
        </div>
      </div>

      {status?.same_device && selectedHostId === 'local' && (
        <div className="notice-bar" role="status">
          <strong>Same-device session detected:</strong> TailRemote defaults to <code>View-Only</code> on the host PC to prevent recursive clicks. Open{' '}
          <span className="mono">{status.connect_url}</span> from your phone, tablet, or second PC for full control, or switch to Interactive below.
        </div>
      )}

      {notice && (
        <div className="notice-bar" role="status" aria-live="polite">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>TailRemote error:</strong> {error}
        </div>
      )}

      <section className="panel" aria-labelledby="remote-session-title">
        <div className="panel-head">
          <h2 id="remote-session-title" className="panel-title">
            Live Desktop Session
          </h2>
          <div className="btn-row">
            <span className={`tag-box ${connState === 'connected' ? 'tag-ok' : connState === 'error' ? 'tag-warn' : ''}`}>
              {connState.toUpperCase()}
            </span>
            {connState === 'connected' ? (
              <button type="button" className="btn" onClick={() => void disconnect()}>
                Disconnect
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                disabled={loading || connState === 'connecting' || !selectedDisplayId}
                onClick={() => void connect()}
              >
                <MonitorIcon size={15} />
                {connState === 'connecting' ? 'Connecting...' : 'Connect'}
              </button>
            )}
          </div>
        </div>

        <div className="remote-toolbar">
          <select
            className="select"
            aria-label="Target host device"
            value={selectedHostId}
            onChange={(e) => void handleHostChange(e.target.value, false)}
            style={{ maxWidth: 230 }}
          >
            {hosts.map((h) => (
              <option key={h.id} value={h.id}>
                {h.name} {h.is_local ? '(This Server)' : '(Remote Agent)'}
              </option>
            ))}
          </select>

          <select
            className="select"
            aria-label="Target host display"
            value={selectedDisplayId}
            onChange={(e) => void handleDisplayChange(e.target.value)}
            style={{ maxWidth: 240 }}
          >
            {availableDisplays.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.pixel_width}x{d.pixel_height} @{d.refresh_rate}Hz)
              </option>
            ))}
          </select>

          <div className="seg-tabs" role="tablist" aria-label="Stream quality mode">
            <button
              type="button"
              role="tab"
              aria-selected={streamMode === 'maxxing'}
              className="seg-tab"
              onClick={() => {
                setStreamMode('maxxing');
                void applyLiveStreamUpdate({ mode: 'maxxing' });
              }}
            >
              Maxxing
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={streamMode === 'data_saver'}
              className="seg-tab"
              onClick={() => {
                setStreamMode('data_saver');
                void applyLiveStreamUpdate({ mode: 'data_saver' });
              }}
            >
              Data Saver
            </button>
          </div>

          <select
            className="select"
            aria-label="Target frame rate"
            value={fps}
            onChange={(e) => {
              const nextFps = Number(e.target.value);
              setFps(nextFps);
              void applyLiveStreamUpdate({ fps: nextFps });
            }}
            style={{ maxWidth: 110 }}
          >
            <option value={15}>15 FPS</option>
            <option value={30}>30 FPS</option>
            <option value={60}>60 FPS</option>
          </select>

          <button
            type="button"
            className={`btn btn-sm ${!viewOnly ? 'btn-primary' : ''}`}
            onClick={() => {
              const nextVo = !viewOnly;
              setViewOnly(nextVo);
              void applyLiveStreamUpdate({ view_only: nextVo });
            }}
          >
            Control: {viewOnly ? 'View-Only' : 'Interactive'}
          </button>

          <label className="remote-cursor-toggle">
            <input
              type="checkbox"
              checked={showCursor}
              onChange={(e) => {
                setShowCursor(e.target.checked);
                void applyLiveStreamUpdate({ show_cursor: e.target.checked });
              }}
            />
            Cursor
          </label>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setFitMode((m) => (m === 'fit' ? 'actual' : 'fit'))}
          >
            Zoom: {fitMode === 'fit' ? 'Fit' : '100%'}
          </button>

          <button type="button" className="btn btn-sm" onClick={handleFullscreen}>
            {isFullscreen ? 'Exit Fullscreen' : 'Fullscreen'}
          </button>
        </div>

        <div
          ref={stageRef}
          tabIndex={0}
          className={`remote-stage ${dragHover ? 'remote-stage-drop' : ''} ${isFullscreen ? 'remote-stage-fullscreen' : ''}`}
          aria-label="Remote desktop screen stage"
          onKeyDown={handleStageKeyDown}
          onKeyUp={handleStageKeyUp}
          onBlur={() => bridgeRef.current?.releaseAll()}
          onDragOver={(e) => {
            e.preventDefault();
            setDragHover(true);
          }}
          onDragLeave={() => setDragHover(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragHover(false);
            void handleUploadFiles(e.dataTransfer.files);
          }}
        >
          {isFullscreen && (
            <div className="remote-fs-hud" role="toolbar" aria-label="Fullscreen remote controls">
              {fsHudVisible ? (
                <>
                  <button
                    type="button"
                    className={`btn btn-sm ${!viewOnly ? 'btn-primary' : ''}`}
                    onClick={() => {
                      const nextVo = !viewOnly;
                      setViewOnly(nextVo);
                      void applyLiveStreamUpdate({ view_only: nextVo });
                    }}
                  >
                    Control: {viewOnly ? 'View-Only' : 'Interactive'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setFitMode((m) => (m === 'fit' ? 'actual' : 'fit'))}
                  >
                    Zoom: {fitMode === 'fit' ? 'Fit' : '100%'}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => setFsHudVisible(false)}>
                    Hide HUD
                  </button>
                  {connState === 'connected' && (
                    <button type="button" className="btn btn-sm" onClick={() => void disconnect()}>
                      Disconnect
                    </button>
                  )}
                  <button type="button" className="btn btn-sm btn-primary" onClick={exitFullscreen}>
                    Exit Fullscreen
                  </button>
                </>
              ) : (
                <button type="button" className="btn btn-sm btn-primary" onClick={() => setFsHudVisible(true)}>
                  Controls
                </button>
              )}
            </div>
          )}
          <canvas
            ref={canvasRef}
            className={`remote-canvas ${fitMode === 'actual' ? 'remote-canvas-actual' : ''}`}
            style={{ display: connState === 'connected' ? 'block' : 'none' }}
            onPointerMove={handlePointerMove}
            onPointerDown={handlePointerDown}
            onPointerUp={handlePointerUp}
            onWheel={handleWheel}
            onContextMenu={(e) => e.preventDefault()}
            onTouchStart={handleTouchStart}
            onTouchMove={handleTouchMove}
            onTouchEnd={handleTouchEnd}
          />
          {connState !== 'connected' && (
            <div className="remote-stage-empty">
              <MonitorIcon size={28} />
              <strong>
                {connState === 'connecting'
                  ? `Opening live desktop stream to ${selectedHost?.name ?? 'host'}...`
                  : `Ready to stream ${selectedHost?.name ?? 'this Windows desktop'}`}
              </strong>
              <span className="panel-meta">
                Click Connect above to start streaming, or drop files anywhere here to upload directly to the host.
              </span>
            </div>
          )}
        </div>

        <div className="remote-telemetry-bar">
          <span>
            Resolution: <strong className="mono">{liveResolution || (activeSession ? `${activeSession.width}x${activeSession.height}` : 'Idle')}</strong>
          </span>
          <span>
            Live FPS: <strong className="mono">{liveFps}</strong>
          </span>
          <span>
            Encode: <strong className="mono">{liveEncodeMs} ms</strong>
          </span>
          <span>
            Throughput: <strong className="mono">{liveKbps} KB/s</strong>
          </span>
          <span>
            Frames: <strong className="mono">{liveFrames}</strong>
          </span>
        </div>

        <div className="remote-actions-row">
          <div className="btn-row">
            <button type="button" className="btn btn-sm" onClick={() => void handlePullClipboard()}>
              <ClipboardIcon size={13} /> Pull Clipboard
            </button>
            <button type="button" className="btn btn-sm" onClick={() => void handlePushClipboard()}>
              Push Clipboard
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={connState !== 'connected' || viewOnly}
              onClick={() => bridgeRef.current?.sendTapKey('Escape')}
            >
              Esc
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={connState !== 'connected' || viewOnly}
              onClick={() => bridgeRef.current?.sendTapKey('MetaLeft')}
            >
              Win
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={connState !== 'connected' || viewOnly}
              onClick={() => bridgeRef.current?.sendCombo(['AltLeft', 'Tab'])}
            >
              Alt+Tab
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={connState !== 'connected'}
              onClick={() => bridgeRef.current?.releaseAll()}
            >
              Release Keys
            </button>
          </div>

          <div className="btn-row">
            <select
              className="select"
              aria-label="File transfer destination"
              value={dropDest}
              onChange={(e) => setDropDest(e.target.value as 'downloads' | 'desktop' | 'vault')}
              style={{ maxWidth: 150 }}
            >
              <option value="downloads">To: Downloads</option>
              <option value="desktop">To: Desktop</option>
              <option value="vault">To: Home Vault</option>
            </select>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              aria-label="Upload files to remote host"
              style={{ display: 'none' }}
              onChange={(e) => void handleUploadFiles(e.target.files)}
            />
            <button
              type="button"
              className="btn btn-sm"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
            >
              <UploadIcon size={13} /> {uploading ? 'Uploading...' : 'Send File'}
            </button>
          </div>
        </div>

        <form className="inline-form" onSubmit={handleSendUnicodeText} style={{ marginTop: 10 }}>
          <input
            type="text"
            className="input"
            aria-label="Unicode text to type on host"
            placeholder="Type Unicode text to inject directly onto the host desktop..."
            value={unicodeText}
            onChange={(e) => setUnicodeText(e.target.value)}
            maxLength={2000}
          />
          <button
            type="submit"
            className="btn btn-sm"
            disabled={connState !== 'connected' || viewOnly || !unicodeText.trim()}
          >
            Type Text
          </button>
        </form>
      </section>

      <section className="panel" aria-labelledby="remote-peers-title">
        <div className="panel-head">
          <h2 id="remote-peers-title" className="panel-title">
            Tailnet Desktop Peers &amp; Native Hosts
          </h2>
          <button
            type="button"
            className="btn btn-sm"
            disabled={refreshingPeers}
            onClick={() => void handleRefreshPeers()}
          >
            <RefreshIcon size={13} /> {refreshingPeers ? 'Probing...' : 'Probe Peers'}
          </button>
        </div>

        {loading ? (
          <div className="state-box">Loading Tailnet peers and displays...</div>
        ) : !status || status.peers.length === 0 ? (
          <div className="state-box">
            <strong>No other Tailnet desktop peers detected.</strong> Online Windows, macOS, and Linux peers on your Tailnet (including native TailRemote hosts on port 7443) appear here automatically.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Host</th>
                  <th>OS</th>
                  <th>Tailnet Path</th>
                  <th>Remote Host</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {status.peers.map((peer) => (
                  <tr key={peer.id}>
                    <td>
                      <strong>{peer.name}</strong>
                      {peer.dns && <div className="panel-meta mono">{peer.dns}</div>}
                    </td>
                    <td className="mono">{peer.os}</td>
                    <td>
                      <span className={`tag-box ${peer.online ? 'tag-ok' : ''}`}>
                        {peer.network_path}
                      </span>
                    </td>
                    <td>
                      {peer.agent_online ? (
                        <span className="tag-box tag-ok">Agent: ONLINE</span>
                      ) : peer.native_online ? (
                        <span className="tag-box tag-accent">
                          Native :7443 {peer.latency_ms ? `(${peer.latency_ms} ms)` : ''}
                        </span>
                      ) : (
                        <span className="panel-meta">Agent not installed</span>
                      )}
                    </td>
                    <td>
                      <div className="btn-row">
                        {peer.agent_online && peer.agent_id && (
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() => void handleHostChange(peer.agent_id!, true)}
                          >
                            Connect
                          </button>
                        )}
                        {!peer.agent_online && peer.online && peer.os === 'windows' && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setSetupOpen(true)}
                          >
                            Setup Agent
                          </button>
                        )}
                        {peer.native_online && peer.native_url && (
                          <a
                            className="btn btn-sm btn-primary"
                            href={peer.native_url}
                            target="_blank"
                            rel="noreferrer"
                          >
                            Open Native Viewer
                          </a>
                        )}
                        {!peer.online && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleWakePeer(peer)}
                          >
                            Wake (WoL)
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <dialog
        ref={setupDialogRef}
        className="vault-dialog"
        aria-labelledby="remote-setup-title"
        onClose={() => setSetupOpen(false)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <h2 id="remote-setup-title" className="dialog-title">
            <MonitorIcon size={16} /> Connect Another Windows PC
          </h2>
          <button type="button" className="btn btn-sm" onClick={() => setSetupOpen(false)}>
            <CloseIcon size={14} /> Close
          </button>
        </div>
        <div className="dialog-body">
          <p className="panel-meta" style={{ margin: 0 }}>
            Run this one-line PowerShell command once on any Windows PC on your Tailnet (for example, <strong>rids-minipc</strong>). No Python, Node.js, or firewall changes required — it installs a silent background agent that auto-connects to VaultOS on sign-in.
          </p>
          <div className="inline-form">
            <input
              className="input mono"
              readOnly
              value={installCommand}
              aria-label="PowerShell install command"
            />
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                if (navigator.clipboard?.writeText) {
                  void navigator.clipboard.writeText(installCommand);
                  setNotice('Copied PowerShell installer command to clipboard.');
                }
              }}
            >
              Copy Command
            </button>
          </div>
          <div className="btn-row">
            <a className="btn btn-sm" href={scriptUrl} target="_blank" rel="noreferrer">
              View Agent Script (.ps1)
            </a>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setSetupOpen(false);
                void loadStatus();
              }}
            >
              <RefreshIcon size={13} /> Refresh Connected Hosts
            </button>
          </div>
        </div>
      </dialog>

      <dialog
        ref={qrDialogRef}
        className="vault-dialog"
        aria-labelledby="remote-qr-title"
        onClose={() => setQrOpen(false)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <h2 id="remote-qr-title" className="dialog-title">
            <QrIcon size={16} /> TailRemote QR Handoff
          </h2>
          <button type="button" className="btn btn-sm" onClick={() => setQrOpen(false)}>
            <CloseIcon size={14} /> Close
          </button>
        </div>
        <div className="dialog-body">
          <p className="panel-meta" style={{ margin: 0 }}>
            Scan from your phone, iPad, or secondary computer on the same Tailnet to control this desktop in any browser.
          </p>
          {status?.qr_svg && (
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
                src={`data:image/svg+xml;utf8,${encodeURIComponent(status.qr_svg)}`}
                alt="TailRemote viewer QR code"
                width={180}
                height={180}
              />
            </div>
          )}
          <div className="inline-form">
            <input
              className="input mono"
              readOnly
              value={status?.connect_url ?? ''}
              aria-label="TailRemote connect URL"
            />
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                if (status?.connect_url && navigator.clipboard?.writeText) {
                  void navigator.clipboard.writeText(status.connect_url);
                  setNotice('Copied TailRemote URL to clipboard.');
                }
              }}
            >
              Copy URL
            </button>
          </div>
        </div>
      </dialog>
    </>
  );
};
