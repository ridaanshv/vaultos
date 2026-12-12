import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type MagicFolderStatus,
  type VaultBridgeStatus,
  type VaultEntry,
  type VaultListResponse,
  type VaultPin,
  type VaultSearchHit,
  type VaultTrashItem,
} from '../api/client';
import {
  CloseIcon,
  DownloadIcon,
  FolderIcon,
  LinkShareIcon,
  PlusIcon,
  RefreshIcon,
  TrashIcon,
  UploadIcon,
} from '../components/icons/VaultIcons';
import {
  VaultGateShareDialog,
  type ShareDialogTarget,
} from '../components/vaultgate/VaultGateShareDialog';
import { useDialogLightDismiss } from '../hooks/useDialogLightDismiss';

interface HomeVaultViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

type PreviewKind = 'image' | 'video' | 'audio' | 'pdf' | 'text' | 'other';

const IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.avif', '.ico']);
const VIDEO_EXTS = new Set(['.mp4', '.webm', '.mov', '.m4v', '.ogg']);
const AUDIO_EXTS = new Set(['.mp3', '.wav', '.m4a', '.aac', '.flac', '.oga']);
const TEXT_EXTS = new Set([
  '.txt', '.md', '.json', '.yaml', '.yml', '.csv', '.log',
  '.py', '.js', '.ts', '.tsx', '.jsx', '.css', '.html', '.xml',
  '.ini', '.ps1', '.sh', '.bat', '.sql', '.env', '.toml',
]);
const MAX_TEXT_PREVIEW_BYTES = 512 * 1024;

function getEntryExt(entry: VaultEntry): string {
  const dot = entry.name.lastIndexOf('.');
  return dot >= 0 ? entry.name.slice(dot).toLowerCase() : '';
}

function classifyPreview(entry: VaultEntry): PreviewKind {
  const ext = getEntryExt(entry);
  const mime = (entry.mime_type || '').toLowerCase();
  if (IMAGE_EXTS.has(ext) || mime.startsWith('image/')) return 'image';
  if (VIDEO_EXTS.has(ext) || mime.startsWith('video/')) return 'video';
  if (AUDIO_EXTS.has(ext) || mime.startsWith('audio/')) return 'audio';
  if (ext === '.pdf' || mime === 'application/pdf') return 'pdf';
  if (TEXT_EXTS.has(ext) || mime.startsWith('text/')) return 'text';
  return 'other';
}

function getPreviewUrl(relPath: string): string {
  return `/api/vault/download?path=${encodeURIComponent(relPath)}`;
}

function getDownloadUrl(relPath: string): string {
  return `/api/vault/download?path=${encodeURIComponent(relPath)}&download=1`;
}

function formatBytes(bytes: number | null | undefined): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes)) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export const HomeVaultView: React.FC<HomeVaultViewProps> = ({ isAdmin, onDataMutated }) => {
  const [tab, setTab] = useState<'browse' | 'trash'>('browse');
  const [viewMode, setViewMode] = useState<'list' | 'grid'>('list');
  const [sortBy, setSortBy] = useState<'name' | 'size' | 'date'>('name');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc');

  const [currentPath, setCurrentPath] = useState('');
  const [listing, setListing] = useState<VaultListResponse | null>(null);
  const [bridge, setBridge] = useState<VaultBridgeStatus | null>(null);
  const [magicStatus, setMagicStatus] = useState<MagicFolderStatus | null>(null);
  const [pins, setPins] = useState<VaultPin[]>([]);
  const [trashItems, setTrashItems] = useState<VaultTrashItem[]>([]);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [newFolderName, setNewFolderName] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [globalQuery, setGlobalQuery] = useState('');
  const [globalResults, setGlobalResults] = useState<VaultSearchHit[] | null>(null);
  const [searchingGlobal, setSearchingGlobal] = useState(false);

  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [shareTarget, setShareTarget] = useState<ShareDialogTarget | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Rename / Move modal states
  const [renameTarget, setRenameTarget] = useState<VaultEntry | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const renameDialogRef = useRef<HTMLDialogElement>(null);

  const [movePaths, setMovePaths] = useState<string[] | null>(null);
  const [moveDestDir, setMoveDestDir] = useState('');
  const moveDialogRef = useRef<HTMLDialogElement>(null);

  // File preview & text editor dialog state
  const [previewEntry, setPreviewEntry] = useState<VaultEntry | null>(null);
  const [textPreview, setTextPreview] = useState<string | null>(null);
  const [textDraft, setTextDraft] = useState<string>('');
  const [textMtimeMs, setTextMtimeMs] = useState<number | null>(null);
  const [editingText, setEditingText] = useState(false);
  const [savingText, setSavingText] = useState(false);
  const [textLoading, setTextLoading] = useState(false);
  const [textError, setTextError] = useState<string | null>(null);
  const previewDialogRef = useRef<HTMLDialogElement>(null);

  const closePreview = useCallback(() => {
    setPreviewEntry(null);
    setEditingText(false);
    if (previewDialogRef.current?.open) {
      previewDialogRef.current.close();
    }
  }, []);

  useDialogLightDismiss(previewDialogRef, closePreview);
  useDialogLightDismiss(renameDialogRef, () => setRenameTarget(null));
  useDialogLightDismiss(moveDialogRef, () => setMovePaths(null));

  useEffect(() => {
    const dialog = previewDialogRef.current;
    if (!dialog) return;
    if (previewEntry && !dialog.open) dialog.showModal();
    else if (!previewEntry && dialog.open) dialog.close();
  }, [previewEntry]);

  useEffect(() => {
    const d = renameDialogRef.current;
    if (!d) return;
    if (renameTarget && !d.open) d.showModal();
    else if (!renameTarget && d.open) d.close();
  }, [renameTarget]);

  useEffect(() => {
    const d = moveDialogRef.current;
    if (!d) return;
    if (movePaths && !d.open) d.showModal();
    else if (!movePaths && d.open) d.close();
  }, [movePaths]);

  useEffect(() => {
    if (!previewEntry || classifyPreview(previewEntry) !== 'text') {
      setTextPreview(null);
      setTextError(null);
      setTextLoading(false);
      setEditingText(false);
      return;
    }
    let cancelled = false;
    setTextLoading(true);
    setTextError(null);
    setTextPreview(null);
    setEditingText(false);

    api
      .readVaultText(previewEntry.relative_path)
      .then((res) => {
        if (cancelled) return;
        setTextMtimeMs(res.mtime_ms);
        const raw = res.content;
        if (raw.length > MAX_TEXT_PREVIEW_BYTES) {
          setTextPreview(
            raw.slice(0, MAX_TEXT_PREVIEW_BYTES) +
              '\n\n... [Preview truncated at 512 KB. Download file for full contents.]'
          );
          setTextDraft(raw);
        } else {
          setTextPreview(raw);
          setTextDraft(raw);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setTextError(err instanceof Error ? err.message : 'Unable to load text preview.');
        }
      })
      .finally(() => {
        if (!cancelled) setTextLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [previewEntry]);

  const loadVault = useCallback(
    async (targetPath: string) => {
      setLoading(true);
      setError(null);
      try {
        const [data, br, pinsRes] = await Promise.all([
          api.listVault(targetPath, sortBy, sortDir),
          api.getVaultBridgeStatus().catch(() => null),
          api.listVaultPins().catch(() => ({ pins: [] })),
        ]);
        setListing(data);
        setBridge(br);
        setPins(pinsRes.pins ?? []);
        setCurrentPath(data.path);
        setSelectedPaths([]);
        if (isAdmin) {
          try {
            const magic = await api.getMagicStatus();
            setMagicStatus(magic);
          } catch {
            setMagicStatus(null);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to load Home Vault directory.');
      } finally {
        setLoading(false);
      }
    },
    [isAdmin, sortBy, sortDir]
  );

  const loadTrash = useCallback(async () => {
    if (!isAdmin) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.listVaultTrash();
      setTrashItems(res.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load trash.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    if (tab === 'browse') {
      void loadVault(currentPath);
    } else {
      void loadTrash();
    }
  }, [tab, loadVault, loadTrash, currentPath]);

  const handleMkdir = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = newFolderName.trim().replace(/^\/+|\/+$/g, '');
    if (!clean) return;
    setError(null);
    setNotice(null);
    const fullRel = currentPath ? `${currentPath}/${clean}` : clean;
    try {
      await api.mkdirVault(fullRel);
      setNewFolderName('');
      setNotice(`Created folder: ${fullRel}`);
      await loadVault(currentPath);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create folder.');
    }
  };

  const uploadFiles = async (files: FileList | File[]) => {
    const arr = Array.from(files);
    if (arr.length === 0) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      let dupCount = 0;
      for (let i = 0; i < arr.length; i += 1) {
        const f = arr[i];
        setUploadProgress(`Uploading ${i + 1}/${arr.length}: ${f.name} (0%)`);
        const res = await api.uploadVaultFile(f, currentPath, (pct) => {
          setUploadProgress(`Uploading ${i + 1}/${arr.length}: ${f.name} (${pct}%)`);
        });
        if (res.file?.is_duplicate) dupCount += 1;
      }
      setNotice(
        arr.length === 1
          ? `Uploaded ${arr[0].name}${dupCount ? ' (SHA-256 duplicate detected)' : ' and indexed SHA-256 checksum'}.`
          : `Uploaded ${arr.length} files.`
      );
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed.');
    } finally {
      setUploading(false);
      setUploadProgress(null);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleUploadChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files) await uploadFiles(e.target.files);
  };

  const handleDelete = async (entry: VaultEntry) => {
    setError(null);
    setNotice(null);
    try {
      await api.deleteVaultFile(entry.relative_path);
      setNotice(`Moved ${entry.name} to .trash.`);
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed.');
    }
  };

  const handleRenameSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!renameTarget || !renameValue.trim()) return;
    setError(null);
    setNotice(null);
    try {
      const res = await api.renameVaultEntry(renameTarget.relative_path, renameValue.trim());
      setNotice(`Renamed to ${res.name}.`);
      setRenameTarget(null);
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rename failed.');
    }
  };

  const handleMoveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!movePaths || movePaths.length === 0 || !moveDestDir.trim()) return;
    setError(null);
    setNotice(null);
    try {
      const res = await api.moveVaultEntries(movePaths, moveDestDir.trim());
      setNotice(`Moved ${res.count} item(s) to ${moveDestDir.trim()}.`);
      setMovePaths(null);
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Move failed.');
    }
  };

  const handleBulkZip = async () => {
    if (selectedPaths.length === 0) return;
    setError(null);
    try {
      await api.downloadVaultZip(selectedPaths);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'ZIP download failed.');
    }
  };

  const handleBulkDelete = async () => {
    if (selectedPaths.length === 0) return;
    setError(null);
    setNotice(null);
    try {
      const res = await api.deleteVaultBatch(selectedPaths);
      setNotice(`Moved ${res.deleted.length} item(s) to .trash.`);
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Bulk delete failed.');
    }
  };

  const handleSaveText = async () => {
    if (!previewEntry) return;
    setSavingText(true);
    setTextError(null);
    try {
      const res = await api.saveVaultText(previewEntry.relative_path, textDraft, textMtimeMs);
      setTextMtimeMs(res.mtime_ms);
      setTextPreview(textDraft);
      setEditingText(false);
      setNotice(`Saved ${previewEntry.name}.`);
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setTextError(err instanceof Error ? err.message : 'Failed to save file.');
    } finally {
      setSavingText(false);
    }
  };

  const handleGlobalSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    const q = globalQuery.trim();
    if (!q) {
      setGlobalResults(null);
      return;
    }
    setSearchingGlobal(true);
    setError(null);
    try {
      const res = await api.searchVaultFiles(q);
      setGlobalResults(res.results ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Search failed.');
    } finally {
      setSearchingGlobal(false);
    }
  };

  const togglePinCurrent = async () => {
    if (!currentPath) return;
    const isPinned = pins.some((p) => p.relative_path === currentPath);
    try {
      const res = isPinned ? await api.removeVaultPin(currentPath) : await api.addVaultPin(currentPath);
      setPins(res.pins ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update pin.');
    }
  };

  const toggleSelect = (relPath: string) => {
    setSelectedPaths((prev) =>
      prev.includes(relPath) ? prev.filter((p) => p !== relPath) : [...prev, relPath]
    );
  };

  const atVirtualRoot = Boolean(bridge?.live_mode && isAdmin && !currentPath);
  const isLocalhostHost =
    typeof window !== 'undefined' &&
    (window.location.hostname === '127.0.0.1' || window.location.hostname === 'localhost');
  const currentPinned = Boolean(currentPath && pins.some((p) => p.relative_path === currentPath));

  const normalizedFilter = searchQuery.trim().toLowerCase();
  const visibleEntries = (listing?.entries ?? []).filter((e) =>
    normalizedFilter ? e.name.toLowerCase().includes(normalizedFilter) : true
  );
  const fileEntries = visibleEntries.filter((e) => !e.is_dir);
  const previewIndex = previewEntry
    ? fileEntries.findIndex((f) => f.relative_path === previewEntry.relative_path)
    : -1;
  const previewKind = previewEntry ? classifyPreview(previewEntry) : null;

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">{isAdmin ? 'Home Vault' : 'Shared Files'}</h1>
          <p className="page-subtitle">
            {isAdmin
              ? 'In-place file management with ZIP downloads, text editing, rename/move, .trash recovery, recursive search, and Magic Folders.'
              : 'Browse, download, ZIP, search, and upload files in the household Shared folder.'}
          </p>
        </div>
        <div className="btn-row">
          {isAdmin && bridge?.admin_port && isLocalhostHost && (
            <a
              className="btn"
              href={`http://127.0.0.1:${bridge.admin_port}/`}
              target="_blank"
              rel="noreferrer"
            >
              Manage Shares (Localhost Only)
            </a>
          )}
          {isAdmin && (
            <a className="btn" href="/api/vault/explorer-connector/download">
              <DownloadIcon size={14} /> Explorer Connector
            </a>
          )}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            aria-label="Upload files to Home Vault"
            style={{ display: 'none' }}
            onChange={(e) => void handleUploadChange(e)}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={uploading || atVirtualRoot || tab !== 'browse'}
            title={atVirtualRoot ? 'Open a mounted drive below to upload files' : 'Upload files into this folder'}
            onClick={() => fileInputRef.current?.click()}
          >
            <UploadIcon size={15} />
            {uploading ? 'Uploading...' : 'Upload Files'}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => (tab === 'browse' ? void loadVault(currentPath) : void loadTrash())}
          >
            <RefreshIcon size={15} />
            Refresh
          </button>
        </div>
      </div>

      {isAdmin && (
        <div className="seg-tabs" role="tablist" aria-label="Home Vault mode" style={{ marginBottom: 12 }}>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'browse'}
            className="seg-tab"
            onClick={() => setTab('browse')}
          >
            Browse Files
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'trash'}
            className="seg-tab"
            onClick={() => setTab('trash')}
          >
            Trash (.trash)
          </button>
        </div>
      )}

      {bridge?.live_mode && bridge.mounts.length > 0 && tab === 'browse' && (
        <div className="notice-bar" role="status" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <strong>Mounts:</strong>
          {bridge.mounts.map((m) => (
            <button
              key={m.name}
              type="button"
              className={`btn btn-sm ${currentPath === m.name || currentPath.startsWith(`${m.name}/`) ? 'btn-primary' : ''}`}
              onClick={() => {
                setGlobalResults(null);
                setCurrentPath(m.name);
              }}
              disabled={!m.online}
              title={m.path || m.name}
            >
              {m.name} ({m.online ? formatBytes(m.free_bytes) + ' free' : 'OFFLINE'})
            </button>
          ))}
        </div>
      )}

      {pins.length > 0 && tab === 'browse' && (
        <div className="notice-bar" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <strong>Pinned Folders:</strong>
          {pins.map((pin) => (
            <button
              key={pin.relative_path}
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setGlobalResults(null);
                setCurrentPath(pin.relative_path);
              }}
            >
              {pin.label}
            </button>
          ))}
        </div>
      )}

      {uploadProgress && (
        <div className="notice-bar" role="status">
          {uploadProgress}
        </div>
      )}

      {notice && (
        <div className="notice-bar" role="status">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>Vault error:</strong> {error}
        </div>
      )}

      {tab === 'trash' && isAdmin ? (
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Trash (.trash)</h2>
            <div className="btn-row">
              <span className="panel-meta">{trashItems.length} item(s)</span>
              {trashItems.length > 0 && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={async () => {
                    await api.emptyVaultTrash();
                    setNotice('Emptied .trash across all roots.');
                    await loadTrash();
                  }}
                >
                  <TrashIcon size={13} /> Empty Trash
                </button>
              )}
            </div>
          </div>

          {loading ? (
            <div className="state-box">Loading trash...</div>
          ) : trashItems.length === 0 ? (
            <div className="state-box">Trash is empty.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Original Path</th>
                    <th>Size</th>
                    <th>Deleted</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {trashItems.map((item) => (
                    <tr key={`${item.root}:${item.id}`}>
                      <td>
                        <strong>{item.name}</strong> {item.is_dir && <span className="tag-box">DIR</span>}
                      </td>
                      <td className="mono">{item.relative_path}</td>
                      <td className="mono">{formatBytes(item.size_bytes)}</td>
                      <td className="mono">{item.deleted_at}</td>
                      <td>
                        <div className="btn-row">
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={async () => {
                              const r = await api.restoreVaultTrash(item.root, item.id);
                              setNotice(`Restored to ${r.restored_path}`);
                              await loadTrash();
                              onDataMutated();
                            }}
                          >
                            Restore
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={async () => {
                              await api.deleteVaultTrashItem(item.root, item.id);
                              setNotice(`Permanently deleted ${item.name}.`);
                              await loadTrash();
                            }}
                          >
                            Delete Forever
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ) : (
        <section
          className="panel"
          onDragOver={(e) => {
            if (!atVirtualRoot) {
              e.preventDefault();
              setDragOver(true);
            }
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            if (!atVirtualRoot && e.dataTransfer.files.length > 0) {
              void uploadFiles(e.dataTransfer.files);
            }
          }}
          style={dragOver ? { outline: '2px dashed var(--accent)' } : undefined}
        >
          <div className="panel-head" style={{ flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }}>
              <span className="panel-title">Directory</span>
              {(listing?.breadcrumbs ?? [{ label: 'HomeVault', path: '' }]).map((crumb, idx) => (
                <React.Fragment key={crumb.path || 'root'}>
                  {idx > 0 && <span className="panel-meta">/</span>}
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setGlobalResults(null);
                      setCurrentPath(crumb.path);
                    }}
                  >
                    {crumb.label}
                  </button>
                </React.Fragment>
              ))}
              {isAdmin && currentPath && (
                <button type="button" className="btn btn-sm" onClick={() => void togglePinCurrent()}>
                  {currentPinned ? 'Unpin Folder' : 'Pin Folder'}
                </button>
              )}
            </div>

            <div className="btn-row">
              <select
                className="select"
                aria-label="Sort entries"
                value={`${sortBy}:${sortDir}`}
                onChange={(e) => {
                  const [s, d] = e.target.value.split(':') as ['name' | 'size' | 'date', 'asc' | 'desc'];
                  setSortBy(s);
                  setSortDir(d);
                }}
              >
                <option value="name:asc">Name (A-Z)</option>
                <option value="name:desc">Name (Z-A)</option>
                <option value="size:desc">Size (Largest)</option>
                <option value="size:asc">Size (Smallest)</option>
                <option value="date:desc">Date (Newest)</option>
                <option value="date:asc">Date (Oldest)</option>
              </select>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setViewMode((v) => (v === 'list' ? 'grid' : 'list'))}
              >
                {viewMode === 'list' ? 'Grid View' : 'List View'}
              </button>
              <span className="panel-meta">{listing ? `${listing.count} item(s)` : 'Loading...'}</span>
            </div>
          </div>

          <div className="inline-form" style={{ marginBottom: 12, flexWrap: 'wrap' }}>
            <form className="inline-form" onSubmit={(e) => void handleMkdir(e)} style={{ flex: 1, minWidth: 210 }}>
              <input
                className="input"
                placeholder="New folder name..."
                value={newFolderName}
                onChange={(e) => setNewFolderName(e.target.value)}
                aria-label="New folder name"
              />
              <button type="submit" className="btn" disabled={!newFolderName.trim() || atVirtualRoot}>
                <PlusIcon size={14} /> New Folder
              </button>
            </form>

            <input
              type="search"
              className="input"
              style={{ maxWidth: 210 }}
              placeholder="Filter current folder..."
              aria-label="Filter current folder"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />

            <form className="inline-form" onSubmit={(e) => void handleGlobalSearch(e)} style={{ minWidth: 220 }}>
              <input
                type="search"
                className="input"
                placeholder="Search all folders..."
                aria-label="Search all folders"
                value={globalQuery}
                onChange={(e) => {
                  setGlobalQuery(e.target.value);
                  if (!e.target.value.trim()) setGlobalResults(null);
                }}
              />
              <button type="submit" className="btn btn-sm" disabled={searchingGlobal}>
                {searchingGlobal ? '...' : 'Search'}
              </button>
            </form>
          </div>

          {selectedPaths.length > 0 && (
            <div className="notice-bar" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <strong>{selectedPaths.length} selected</strong>
              <div className="btn-row">
                <button type="button" className="btn btn-sm btn-primary" onClick={() => void handleBulkZip()}>
                  <DownloadIcon size={13} /> Download ZIP
                </button>
                {isAdmin && (
                  <>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => {
                        setMovePaths(selectedPaths);
                        setMoveDestDir(currentPath);
                      }}
                    >
                      Move
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => void handleBulkDelete()}>
                      <TrashIcon size={13} /> Delete Selected
                    </button>
                  </>
                )}
                <button type="button" className="btn btn-sm" onClick={() => setSelectedPaths([])}>
                  Clear
                </button>
              </div>
            </div>
          )}

          {globalResults !== null ? (
            <div>
              <div className="panel-head">
                <span className="panel-title">Global Search Results ({globalResults.length})</span>
                <button type="button" className="btn btn-sm" onClick={() => setGlobalResults(null)}>
                  Back to Folder
                </button>
              </div>
              {globalResults.length === 0 ? (
                <div className="state-box">No files or folders matched "{globalQuery}".</div>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Name</th>
                        <th>Path</th>
                        <th>Size</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {globalResults.map((hit) => (
                        <tr key={hit.relative_path}>
                          <td>
                            {hit.is_dir ? (
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => {
                                  setGlobalResults(null);
                                  setCurrentPath(hit.relative_path);
                                }}
                              >
                                <FolderIcon size={14} /> {hit.name}/
                              </button>
                            ) : (
                              <strong>{hit.name}</strong>
                            )}
                          </td>
                          <td className="mono">{hit.relative_path}</td>
                          <td className="mono">{hit.is_dir ? 'DIR' : formatBytes(hit.size_bytes)}</td>
                          <td>
                            <div className="btn-row">
                              {!hit.is_dir && (
                                <a className="btn btn-sm" href={getDownloadUrl(hit.relative_path)} download={hit.name}>
                                  <DownloadIcon size={13} /> Download
                                </a>
                              )}
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => {
                                  const parent = hit.relative_path.includes('/')
                                    ? hit.relative_path.slice(0, hit.relative_path.lastIndexOf('/'))
                                    : '';
                                  setGlobalResults(null);
                                  setCurrentPath(parent);
                                }}
                              >
                                Open Folder
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ) : loading ? (
            <div className="state-box">Loading directory contents...</div>
          ) : !listing || visibleEntries.length === 0 ? (
            <div className="state-box">
              <strong>{normalizedFilter ? 'No matching items in this folder.' : 'This folder is empty.'}</strong>{' '}
              {normalizedFilter
                ? 'Clear the filter above to see all items.'
                : 'Drag and drop files here, click Upload Files, or create a subfolder above.'}
            </div>
          ) : viewMode === 'grid' ? (
            <div className="kpi-grid">
              {visibleEntries.map((entry) => {
                const kind = entry.is_dir ? null : classifyPreview(entry);
                const checked = selectedPaths.includes(entry.relative_path);
                return (
                  <div key={entry.relative_path} className="kpi-card" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                      {!entry.is_mount && (
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleSelect(entry.relative_path)}
                          aria-label={`Select ${entry.name}`}
                        />
                      )}
                      <span className="mono" style={{ fontSize: '0.78rem' }}>
                        {entry.is_dir ? 'DIR' : formatBytes(entry.size_bytes)}
                      </span>
                    </div>
                    {entry.is_dir ? (
                      <button
                        type="button"
                        className="btn"
                        style={{ justifyContent: 'flex-start' }}
                        onClick={() => {
                          setSearchQuery('');
                          setCurrentPath(entry.relative_path);
                        }}
                      >
                        <FolderIcon size={16} /> {entry.name}/
                      </button>
                    ) : (
                      <>
                        {kind === 'image' && (
                          <img
                            src={getPreviewUrl(entry.relative_path)}
                            alt={entry.name}
                            loading="lazy"
                            style={{ width: '100%', height: 110, objectFit: 'cover', borderRadius: 4, cursor: 'pointer' }}
                            onClick={() => setPreviewEntry(entry)}
                          />
                        )}
                        <button
                          type="button"
                          className="vault-file-btn"
                          style={{ textAlign: 'left', wordBreak: 'break-word' }}
                          onClick={() => setPreviewEntry(entry)}
                        >
                          <strong>{entry.name}</strong>
                        </button>
                      </>
                    )}
                    <div className="btn-row">
                      <a className="btn btn-sm" href={getDownloadUrl(entry.relative_path)} download={entry.is_dir ? `${entry.name}.zip` : entry.name}>
                        <DownloadIcon size={12} /> {entry.is_dir ? 'ZIP' : 'Get'}
                      </a>
                      {isAdmin && !entry.is_mount && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            setRenameTarget(entry);
                            setRenameValue(entry.name);
                          }}
                        >
                          Rename
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th style={{ width: 28 }} />
                    <th>Name</th>
                    <th>Size</th>
                    <th className="vault-col-hide-mobile">SHA-256</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleEntries.map((entry) => {
                    const kind = entry.is_dir ? null : classifyPreview(entry);
                    const checked = selectedPaths.includes(entry.relative_path);
                    return (
                      <tr key={entry.relative_path}>
                        <td>
                          {!entry.is_mount && (
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleSelect(entry.relative_path)}
                              aria-label={`Select ${entry.name}`}
                            />
                          )}
                        </td>
                        <td>
                          {entry.is_dir ? (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => {
                                setSearchQuery('');
                                setCurrentPath(entry.relative_path);
                              }}
                            >
                              <FolderIcon size={14} />
                              <span>{entry.name}/</span>
                            </button>
                          ) : (
                            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                              {kind === 'image' && (
                                <img
                                  src={getPreviewUrl(entry.relative_path)}
                                  alt=""
                                  loading="lazy"
                                  decoding="async"
                                  width={36}
                                  height={36}
                                  style={{
                                    width: 36,
                                    height: 36,
                                    objectFit: 'cover',
                                    borderRadius: 4,
                                    border: '1px solid var(--border-subtle)',
                                    flexShrink: 0,
                                    cursor: 'pointer',
                                  }}
                                  onClick={() => setPreviewEntry(entry)}
                                />
                              )}
                              <button
                                type="button"
                                className="vault-file-btn"
                                onClick={() => setPreviewEntry(entry)}
                                title={`Preview ${entry.name}`}
                              >
                                <strong>{entry.name}</strong>
                              </button>
                              {entry.is_duplicate && <span className="tag-box tag-accent">Duplicate SHA-256</span>}
                            </div>
                          )}
                        </td>
                        <td className="mono">
                          {entry.is_mount
                            ? entry.mount_online
                              ? `${formatBytes(entry.free_bytes)} free`
                              : 'OFFLINE'
                            : entry.is_dir
                              ? 'DIR'
                              : formatBytes(entry.size_bytes)}
                        </td>
                        <td className="mono vault-col-hide-mobile">
                          {entry.sha256_hash ? `${entry.sha256_hash.slice(0, 12)}...` : 'N/A'}
                        </td>
                        <td>
                          <div className="btn-row">
                            {!entry.is_dir && (
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => setPreviewEntry(entry)}
                              >
                                Preview
                              </button>
                            )}
                            <a
                              className="btn btn-sm"
                              href={getDownloadUrl(entry.relative_path)}
                              download={entry.is_dir ? `${entry.name}.zip` : entry.name}
                            >
                              <DownloadIcon size={13} /> {entry.is_dir ? 'ZIP' : 'Download'}
                            </a>
                            {isAdmin && !entry.is_mount && (
                              <>
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => {
                                    setRenameTarget(entry);
                                    setRenameValue(entry.name);
                                  }}
                                >
                                  Rename
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => {
                                    setMovePaths([entry.relative_path]);
                                    setMoveDestDir(currentPath);
                                  }}
                                >
                                  Move
                                </button>
                                {!entry.is_dir && (
                                  <button
                                    type="button"
                                    className="btn btn-sm"
                                    onClick={() =>
                                      setShareTarget({
                                        mode: 'FILE_DOWNLOAD',
                                        relativeVaultPath: entry.relative_path,
                                        label: entry.name,
                                      })
                                    }
                                  >
                                    <LinkShareIcon size={13} /> Share
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => void handleDelete(entry)}
                                  aria-label={`Delete ${entry.name}`}
                                >
                                  <TrashIcon size={13} /> Delete
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {isAdmin && magicStatus && tab === 'browse' && (
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Virtual Magic Folders Watcher</h2>
            <span className="tag-box tag-accent">
              {magicStatus.running ? 'ACTIVE' : 'STOPPED'} | {magicStatus.processed_count} processed
            </span>
          </div>
          <p className="panel-meta" style={{ marginBottom: 12 }}>
            Drop files into <code className="mono">{magicStatus.magic_root}</code> subfolders over SMB or Home Vault. Converted outputs land in <code className="mono">ready/</code> and originals archive to <code className="mono">processed/</code>.
          </p>
          <div className="kpi-grid">
            {Object.entries(magicStatus.folders).map(([name, info]) => (
              <div key={name} className="kpi-card">
                <div className="kpi-label mono">magic/{name}/</div>
                <div className="kpi-value">{info.file_count}</div>
                <div className="panel-meta">files queued</div>
              </div>
            ))}
          </div>
        </section>
      )}

      <dialog
        ref={renameDialogRef}
        className="vault-dialog"
        aria-labelledby="vault-rename-title"
        onClose={() => setRenameTarget(null)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <h2 id="vault-rename-title" className="dialog-title">Rename Entry</h2>
          <button type="button" className="btn btn-sm" onClick={() => setRenameTarget(null)}>
            <CloseIcon size={14} /> Close
          </button>
        </div>
        <form className="dialog-body form-stack" onSubmit={(e) => void handleRenameSubmit(e)}>
          <input
            className="input"
            value={renameValue}
            onChange={(e) => setRenameValue(e.target.value)}
            aria-label="New name"
            required
          />
          <button type="submit" className="btn btn-primary">Save Name</button>
        </form>
      </dialog>

      <dialog
        ref={moveDialogRef}
        className="vault-dialog"
        aria-labelledby="vault-move-title"
        onClose={() => setMovePaths(null)}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="dialog-head">
          <h2 id="vault-move-title" className="dialog-title">Move {movePaths?.length ?? 0} Item(s)</h2>
          <button type="button" className="btn btn-sm" onClick={() => setMovePaths(null)}>
            <CloseIcon size={14} /> Close
          </button>
        </div>
        <form className="dialog-body form-stack" onSubmit={(e) => void handleMoveSubmit(e)}>
          <label className="panel-meta" htmlFor="move-dest-input">Destination folder relative path (e.g. Shared or RIDAANSH/Docs)</label>
          <input
            id="move-dest-input"
            className="input mono"
            value={moveDestDir}
            onChange={(e) => setMoveDestDir(e.target.value)}
            required
          />
          <button type="submit" className="btn btn-primary">Move Here</button>
        </form>
      </dialog>

      <dialog
        ref={previewDialogRef}
        className="vault-dialog vault-preview-dialog"
        aria-labelledby="vault-preview-title"
        onClose={closePreview}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        {previewEntry && (
          <>
            <div className="dialog-head" style={{ flexWrap: 'wrap' }}>
              <div style={{ minWidth: 0, flex: 1 }}>
                <h2 id="vault-preview-title" className="dialog-title" style={{ wordBreak: 'break-word' }}>
                  {previewEntry.name}
                </h2>
                <div className="panel-meta mono">
                  {formatBytes(previewEntry.size_bytes)}
                  {previewEntry.mime_type ? ` | ${previewEntry.mime_type}` : ''}
                  {previewEntry.modified_at ? ` | ${previewEntry.modified_at}` : ''}
                </div>
              </div>
              <div className="btn-row">
                {fileEntries.length > 1 && previewIndex !== -1 && (
                  <>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={previewIndex <= 0}
                      onClick={() => setPreviewEntry(fileEntries[previewIndex - 1])}
                    >
                      Prev
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={previewIndex >= fileEntries.length - 1}
                      onClick={() => setPreviewEntry(fileEntries[previewIndex + 1])}
                    >
                      Next
                    </button>
                  </>
                )}
                {isAdmin && previewKind === 'text' && !textLoading && !editingText && (
                  <button type="button" className="btn btn-sm" onClick={() => setEditingText(true)}>
                    Edit
                  </button>
                )}
                <a
                  className="btn btn-primary btn-sm"
                  href={getDownloadUrl(previewEntry.relative_path)}
                  download={previewEntry.name}
                >
                  <DownloadIcon size={13} /> Download
                </a>
                <a
                  className="btn btn-sm"
                  href={getPreviewUrl(previewEntry.relative_path)}
                  target="_blank"
                  rel="noreferrer"
                >
                  Open Raw
                </a>
                <button type="button" className="btn btn-sm" onClick={closePreview} aria-label="Close preview">
                  <CloseIcon size={14} /> Close
                </button>
              </div>
            </div>

            <div className="dialog-body">
              {previewKind === 'image' ? (
                <div style={{ display: 'flex', justifyContent: 'center', background: 'var(--bg-canvas)', padding: 8, borderRadius: 4 }}>
                  <img
                    src={getPreviewUrl(previewEntry.relative_path)}
                    alt={previewEntry.name}
                    style={{ maxWidth: '100%', maxHeight: '65dvh', objectFit: 'contain' }}
                  />
                </div>
              ) : previewKind === 'video' ? (
                <video
                  key={previewEntry.relative_path}
                  controls
                  playsInline
                  src={getPreviewUrl(previewEntry.relative_path)}
                  style={{ width: '100%', maxHeight: '65dvh', background: '#000', borderRadius: 4 }}
                />
              ) : previewKind === 'audio' ? (
                <div className="state-box">
                  <audio
                    key={previewEntry.relative_path}
                    controls
                    src={getPreviewUrl(previewEntry.relative_path)}
                    style={{ width: '100%' }}
                  />
                </div>
              ) : previewKind === 'pdf' ? (
                <div className="form-stack">
                  <iframe
                    key={previewEntry.relative_path}
                    src={getPreviewUrl(previewEntry.relative_path)}
                    title={`PDF preview: ${previewEntry.name}`}
                    style={{
                      width: '100%',
                      height: '65dvh',
                      border: '1px solid var(--border-subtle)',
                      borderRadius: 4,
                      background: '#FFFFFF',
                    }}
                  />
                  <div className="panel-meta">
                    On mobile browsers (e.g. iOS Safari), tap <strong>Open Raw</strong> or <strong>Download</strong> above to view multi-page PDFs natively.
                  </div>
                </div>
              ) : previewKind === 'text' ? (
                textLoading ? (
                  <div className="state-box">Loading text preview...</div>
                ) : editingText ? (
                  <div className="form-stack">
                    {textError && <div className="state-box state-error">{textError}</div>}
                    <textarea
                      className="textarea mono"
                      rows={18}
                      value={textDraft}
                      onChange={(e) => setTextDraft(e.target.value)}
                      style={{ width: '100%' }}
                    />
                    <div className="btn-row">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={savingText}
                        onClick={() => void handleSaveText()}
                      >
                        {savingText ? 'Saving...' : 'Save Changes'}
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => setEditingText(false)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : textError ? (
                  <div className="state-box state-error">{textError}</div>
                ) : (
                  <pre className="note-reader-body" style={{ maxHeight: '65dvh' }}>
                    {textPreview ?? ''}
                  </pre>
                )
              ) : (
                <div className="state-box" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div>
                    <strong>In-browser preview is not available for this file type.</strong>
                  </div>
                  <div className="mono">
                    File: {previewEntry.name} ({formatBytes(previewEntry.size_bytes)})
                  </div>
                  <div>
                    <a
                      className="btn btn-primary"
                      href={getDownloadUrl(previewEntry.relative_path)}
                      download={previewEntry.name}
                    >
                      <DownloadIcon size={14} /> Download {previewEntry.name}
                    </a>
                  </div>
                </div>
              )}
            </div>
          </>
        )}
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
