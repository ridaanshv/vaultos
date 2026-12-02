import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type MagicFolderStatus,
  type VaultEntry,
  type VaultListResponse,
} from '../api/client';
import {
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

interface HomeVaultViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export const HomeVaultView: React.FC<HomeVaultViewProps> = ({ isAdmin, onDataMutated }) => {
  const [currentPath, setCurrentPath] = useState('');
  const [listing, setListing] = useState<VaultListResponse | null>(null);
  const [magicStatus, setMagicStatus] = useState<MagicFolderStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [newFolderName, setNewFolderName] = useState('');
  const [uploading, setUploading] = useState(false);
  const [shareTarget, setShareTarget] = useState<ShareDialogTarget | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const loadVault = useCallback(
    async (targetPath: string) => {
      setLoading(true);
      setError(null);
      try {
        const data = await api.listVault(targetPath);
        setListing(data);
        setCurrentPath(data.path);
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
    [isAdmin]
  );

  useEffect(() => {
    void loadVault(currentPath);
  }, [loadVault, currentPath]);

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

  const handleUploadChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.uploadVaultFile(file, currentPath);
      const isDup = Boolean(res.file?.is_duplicate);
      setNotice(
        isDup
          ? `Uploaded ${file.name} (SHA-256 duplicate detected in vault index).`
          : `Uploaded ${file.name} and indexed SHA-256 checksum.`
      );
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed.');
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleDelete = async (entry: VaultEntry) => {
    setError(null);
    setNotice(null);
    try {
      await api.deleteVaultFile(entry.relative_path);
      setNotice(`Deleted ${entry.relative_path}.`);
      await loadVault(currentPath);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed.');
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">Home Vault (MOD-01)</h1>
          <p className="page-subtitle">
            Local file repository with SHA-256 deduplication, HTTP Range streaming, role scoping, and Virtual Magic Folders.
          </p>
        </div>
        <div className="btn-row">
          <input
            ref={fileInputRef}
            type="file"
            aria-label="Upload file to Home Vault"
            style={{ display: 'none' }}
            onChange={(e) => void handleUploadChange(e)}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <UploadIcon size={15} />
            {uploading ? 'Uploading...' : 'Upload File'}
          </button>
          <button type="button" className="btn" onClick={() => void loadVault(currentPath)}>
            <RefreshIcon size={15} />
            Refresh
          </button>
        </div>
      </div>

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

      <section className="panel">
        <div className="panel-head">
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }}>
            <span className="panel-title">Directory</span>
            {(listing?.breadcrumbs ?? [{ label: 'HomeVault', path: '' }]).map((crumb, idx) => (
              <React.Fragment key={crumb.path || 'root'}>
                {idx > 0 && <span className="panel-meta">/</span>}
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => setCurrentPath(crumb.path)}
                >
                  {crumb.label}
                </button>
              </React.Fragment>
            ))}
          </div>
          <span className="panel-meta">{listing ? `${listing.count} item(s)` : 'Loading...'}</span>
        </div>

        <form className="inline-form" onSubmit={(e) => void handleMkdir(e)} style={{ marginBottom: 14 }}>
          <input
            className="input"
            placeholder="New folder name in current directory..."
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            aria-label="New folder name"
          />
          <button type="submit" className="btn" disabled={!newFolderName.trim()}>
            <PlusIcon size={14} /> New Folder
          </button>
        </form>

        {loading ? (
          <div className="state-box">Loading directory contents...</div>
        ) : !listing || listing.entries.length === 0 ? (
          <div className="state-box">
            <strong>This folder is empty.</strong> Upload a file or create a subfolder above.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Size</th>
                  <th>SHA-256</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {listing.entries.map((entry) => (
                  <tr key={entry.relative_path}>
                    <td>
                      {entry.is_dir ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => setCurrentPath(entry.relative_path)}
                        >
                          <FolderIcon size={14} />
                          <span>{entry.name}/</span>
                        </button>
                      ) : (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <strong>{entry.name}</strong>
                          {entry.is_duplicate && <span className="tag-box tag-accent">Duplicate SHA-256</span>}
                        </div>
                      )}
                    </td>
                    <td className="mono">{entry.is_dir ? 'DIR' : formatBytes(entry.size_bytes)}</td>
                    <td className="mono">
                      {entry.sha256_hash ? `${entry.sha256_hash.slice(0, 12)}...` : 'N/A'}
                    </td>
                    <td>
                      <div className="btn-row">
                        {!entry.is_dir && (
                          <a
                            className="btn btn-sm"
                            href={`/api/vault/download?path=${encodeURIComponent(entry.relative_path)}`}
                            target="_blank"
                            rel="noreferrer"
                          >
                            <DownloadIcon size={13} /> Download
                          </a>
                        )}
                        {isAdmin && (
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
                        {isAdmin && !entry.is_dir && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleDelete(entry)}
                            aria-label={`Delete ${entry.name}`}
                          >
                            <TrashIcon size={13} /> Delete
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

      {isAdmin && magicStatus && (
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

      <VaultGateShareDialog
        open={Boolean(shareTarget)}
        target={shareTarget}
        onClose={() => setShareTarget(null)}
        onCreated={onDataMutated}
      />
    </>
  );
};
