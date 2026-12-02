import React, { useCallback, useEffect, useState } from 'react';
import {
  api,
  type DocForgeJob,
  type ExpenseListResponse,
} from '../api/client';
import { FileDocIcon, RefreshIcon } from '../components/icons/VaultIcons';

interface DocForgeViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

type StudioTab = 'ocr' | 'pdf' | 'linkrot' | 'receipts';

export const DocForgeView: React.FC<DocForgeViewProps> = ({ isAdmin, onDataMutated }) => {
  const [tab, setTab] = useState<StudioTab>('ocr');
  const [jobs, setJobs] = useState<DocForgeJob[]>([]);
  const [expenses, setExpenses] = useState<ExpenseListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  // OCR / Image Studio inputs
  const [imgPath, setImgPath] = useState('');
  const [imgOp, setImgOp] = useState<'OCR_EXTRACT' | 'IMAGE_REMBG' | 'EXIF_STRIP' | 'IMAGE_CONVERT'>('OCR_EXTRACT');
  const [targetFormat, setTargetFormat] = useState<'WEBP' | 'PNG' | 'JPEG'>('WEBP');

  // PDF Studio inputs
  const [pdfOp, setPdfOp] = useState<'PDF_MERGE' | 'PDF_SPLIT' | 'PDF_COMPRESS'>('PDF_MERGE');
  const [pdfPaths, setPdfPaths] = useState('');
  const [pdfPages, setPdfPages] = useState('1-2');

  // LinkRot input
  const [archiveUrl, setArchiveUrl] = useState('');

  // SnapReceipt manual form
  const [merchant, setMerchant] = useState('');
  const [amountInr, setAmountInr] = useState('');
  const [category, setCategory] = useState('Food');

  const loadAll = useCallback(async () => {
    if (!isAdmin) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [jobsRes, expRes] = await Promise.all([api.listDocForgeJobs(40), api.listExpenses()]);
      setJobs(jobsRes.jobs);
      setExpenses(expRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load DocForge state.');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const runJob = async (jobType: string, inputPayload: Record<string, unknown>) => {
    setRunning(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.createDocForgeJob({
        job_type: jobType,
        input_payload: inputPayload,
        run_immediately: true,
      });
      setNotice(`Job ${res.job.job_id} (${res.job.job_type}) finished with status: ${res.job.status}.`);
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'DocForge job failed.');
    } finally {
      setRunning(false);
    }
  };

  const handleImageSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!imgPath.trim()) return;
    const payload: Record<string, unknown> = { relative_vault_path: imgPath.trim() };
    if (imgOp === 'IMAGE_CONVERT') payload.target_format = targetFormat;
    await runJob(imgOp, payload);
  };

  const handlePdfSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const lines = pdfPaths
      .split(/\r?\n|,/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (lines.length === 0) return;
    if (pdfOp === 'PDF_MERGE') {
      await runJob('PDF_MERGE', { relative_vault_paths: lines });
    } else if (pdfOp === 'PDF_SPLIT') {
      await runJob('PDF_SPLIT', { relative_vault_path: lines[0], page_range: pdfPages.trim() || '1' });
    } else {
      await runJob('PDF_COMPRESS', { relative_vault_path: lines[0] });
    }
  };

  const handleLinkRotSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!archiveUrl.trim()) return;
    await runJob('LINKROT_ARCHIVE', { url: archiveUrl.trim() });
    setArchiveUrl('');
  };

  const handleExpenseSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = Number(amountInr);
    if (!merchant.trim() || Number.isNaN(parsed) || parsed < 0) return;
    setRunning(true);
    setError(null);
    setNotice(null);
    try {
      await api.createManualExpense({
        merchant: merchant.trim(),
        amount_inr: parsed,
        category,
      });
      setMerchant('');
      setAmountInr('');
      setNotice('Expense logged to SQLite ledger and Obsidian 03_Receipts_Ledger/.');
      await loadAll();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to log expense.');
    } finally {
      setRunning(false);
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel">
        <h1 className="page-title">DocForge Workstation (MOD-03)</h1>
        <div className="state-box state-error" style={{ marginTop: 12 }}>
          ADMIN role is required to operate DocForge workers and view the private expense ledger.
        </div>
      </section>
    );
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">DocForge Workstation (MOD-03)</h1>
          <p className="page-subtitle">
            Local async processing queue for Windows WinRT OCR, PDF merge/split/compress, EXIF scrubbing, SSRF-guarded LinkRot archiving, and SnapReceipt expense ledger.
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void loadAll()}>
          <RefreshIcon size={15} /> Refresh Queue
        </button>
      </div>

      {notice && (
        <div className="notice-bar" role="status">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>DocForge error:</strong> {error}
        </div>
      )}

      <section className="panel">
        <div className="panel-head">
          <div className="seg-tabs" role="tablist" aria-label="DocForge studio tools">
            <button type="button" role="tab" aria-selected={tab === 'ocr'} className="seg-tab" onClick={() => setTab('ocr')}>
              OCR &amp; Image Studio
            </button>
            <button type="button" role="tab" aria-selected={tab === 'pdf'} className="seg-tab" onClick={() => setTab('pdf')}>
              PDF Tools
            </button>
            <button type="button" role="tab" aria-selected={tab === 'linkrot'} className="seg-tab" onClick={() => setTab('linkrot')}>
              LinkRot Web Archive
            </button>
            <button type="button" role="tab" aria-selected={tab === 'receipts'} className="seg-tab" onClick={() => setTab('receipts')}>
              SnapReceipt Ledger
            </button>
          </div>
        </div>

        {tab === 'ocr' && (
          <form className="form-stack" onSubmit={(e) => void handleImageSubmit(e)}>
            <div className="inline-form">
              <select
                className="select"
                style={{ maxWidth: 220 }}
                value={imgOp}
                onChange={(e) => setImgOp(e.target.value as typeof imgOp)}
                aria-label="Image operation"
              >
                <option value="OCR_EXTRACT">WinRT / PDF OCR Extract</option>
                <option value="EXIF_STRIP">Strip EXIF Metadata</option>
                <option value="IMAGE_REMBG">Remove Background</option>
                <option value="IMAGE_CONVERT">Convert Image Format</option>
              </select>
              {imgOp === 'IMAGE_CONVERT' && (
                <select
                  className="select"
                  style={{ maxWidth: 120 }}
                  value={targetFormat}
                  onChange={(e) => setTargetFormat(e.target.value as typeof targetFormat)}
                  aria-label="Target format"
                >
                  <option value="WEBP">WEBP</option>
                  <option value="PNG">PNG</option>
                  <option value="JPEG">JPEG</option>
                </select>
              )}
              <input
                className="input mono"
                aria-label="Home Vault image or PDF path"
                placeholder="Home Vault relative path (e.g. Shared/receipt.png)"
                value={imgPath}
                onChange={(e) => setImgPath(e.target.value)}
                required
              />
            </div>
            <div>
              <button type="submit" className="btn btn-primary" disabled={running || !imgPath.trim()}>
                <FileDocIcon size={14} /> {running ? 'Running...' : 'Run DocForge Job'}
              </button>
            </div>
          </form>
        )}

        {tab === 'pdf' && (
          <form className="form-stack" onSubmit={(e) => void handlePdfSubmit(e)}>
            <div className="inline-form">
              <select
                className="select"
                style={{ maxWidth: 200 }}
                value={pdfOp}
                onChange={(e) => setPdfOp(e.target.value as typeof pdfOp)}
                aria-label="PDF operation"
              >
                <option value="PDF_MERGE">Merge PDFs</option>
                <option value="PDF_SPLIT">Split PDF Pages</option>
                <option value="PDF_COMPRESS">Compress PDF</option>
              </select>
              {pdfOp === 'PDF_SPLIT' && (
                <input
                  className="input mono"
                  aria-label="PDF page range"
                  style={{ maxWidth: 160 }}
                  placeholder="Pages (e.g. 1-2)"
                  value={pdfPages}
                  onChange={(e) => setPdfPages(e.target.value)}
                />
              )}
            </div>
            <textarea
              className="textarea mono"
              aria-label="Home Vault PDF paths"
              rows={2}
              placeholder={
                pdfOp === 'PDF_MERGE'
                  ? 'One Home Vault PDF path per line (e.g. Shared/part1.pdf)'
                  : 'Home Vault PDF path (e.g. Shared/manual.pdf)'
              }
              value={pdfPaths}
              onChange={(e) => setPdfPaths(e.target.value)}
              required
            />
            <div>
              <button type="submit" className="btn btn-primary" disabled={running || !pdfPaths.trim()}>
                <FileDocIcon size={14} /> {running ? 'Processing PDF...' : 'Run PDF Job'}
              </button>
            </div>
          </form>
        )}

        {tab === 'linkrot' && (
          <form className="form-stack" onSubmit={(e) => void handleLinkRotSubmit(e)}>
            <p className="panel-meta">
              Fetches public HTTP(S) pages with SSRF protection (loopback, RFC1918, and 100.64.0.0/10 Tailscale IPs are blocked) and writes clean Markdown to <code className="mono">04_Web_Archive/</code>.
            </p>
            <div className="inline-form">
              <input
                type="url"
                className="input mono"
                aria-label="Public URL to archive"
                placeholder="https://example.com/article"
                value={archiveUrl}
                onChange={(e) => setArchiveUrl(e.target.value)}
                required
              />
              <button type="submit" className="btn btn-primary" disabled={running || !archiveUrl.trim()}>
                {running ? 'Archiving...' : 'Archive URL'}
              </button>
            </div>
          </form>
        )}

        {tab === 'receipts' && (
          <div className="form-stack">
            <div className="kpi-grid">
              <div className="kpi-card">
                <div className="kpi-label">Total Logged (INR)</div>
                <div className="kpi-value">Rs. {(expenses?.total_inr ?? 0).toFixed(2)}</div>
                <div className="panel-meta">{expenses?.count ?? 0} receipt(s)</div>
              </div>
              {Object.entries(expenses?.by_category ?? {}).map(([cat, total]) => (
                <div key={cat} className="kpi-card">
                  <div className="kpi-label">{cat}</div>
                  <div className="kpi-value">Rs. {total.toFixed(2)}</div>
                </div>
              ))}
            </div>

            <form className="inline-form" onSubmit={(e) => void handleExpenseSubmit(e)}>
              <input
                className="input"
                aria-label="Merchant name"
                placeholder="Merchant (e.g. Swiggy, BESCOM)"
                value={merchant}
                onChange={(e) => setMerchant(e.target.value)}
                required
              />
              <input
                className="input mono"
                aria-label="Expense amount in INR"
                type="number"
                step="0.01"
                min="0"
                style={{ maxWidth: 140 }}
                placeholder="Amount INR"
                value={amountInr}
                onChange={(e) => setAmountInr(e.target.value)}
                required
              />
              <select
                className="select"
                style={{ maxWidth: 160 }}
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                aria-label="Expense category"
              >
                <option value="Food">Food</option>
                <option value="Groceries">Groceries</option>
                <option value="Utilities">Utilities</option>
                <option value="Transport">Transport</option>
                <option value="Shopping">Shopping</option>
                <option value="General">General</option>
              </select>
              <button type="submit" className="btn btn-primary" disabled={running}>
                Log Expense
              </button>
            </form>

            {expenses && expenses.expenses.length > 0 ? (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Merchant</th>
                      <th>Category</th>
                      <th>Amount (INR)</th>
                      <th>Obsidian Note</th>
                    </tr>
                  </thead>
                  <tbody>
                    {expenses.expenses.map((row) => (
                      <tr key={row.expense_id}>
                        <td className="mono">{row.transaction_date}</td>
                        <td><strong>{row.merchant}</strong></td>
                        <td><span className="tag-box">{row.category}</span></td>
                        <td className="mono">Rs. {Number(row.amount_inr).toFixed(2)}</td>
                        <td className="mono">{row.obsidian_note_path || 'N/A'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="state-box">No receipts logged yet. Use the form above or run Log Receipt on a ClipDrop image.</div>
            )}
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">DocForge Job Queue</h2>
          <span className="panel-meta">{jobs.length} recent job(s)</span>
        </div>

        {loading ? (
          <div className="state-box">Loading DocForge queue...</div>
        ) : jobs.length === 0 ? (
          <div className="state-box">No DocForge jobs have been queued yet.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Job ID</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th>Output / Error</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((job) => (
                  <tr key={job.job_id}>
                    <td className="mono">{job.job_id}</td>
                    <td className="mono">{job.job_type}</td>
                    <td>
                      <span className={`tag-box ${job.status === 'COMPLETED' ? 'tag-accent' : ''}`}>
                        {job.status}
                      </span>
                    </td>
                    <td className="mono">{job.created_at}</td>
                    <td className="mono" style={{ maxWidth: 320, wordBreak: 'break-word' }}>
                      {job.error_message
                        ? job.error_message
                        : job.output_payload
                          ? JSON.stringify(job.output_payload).slice(0, 140)
                          : 'Pending...'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
};
