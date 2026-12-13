import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { PageHeader, PageContent } from '../components/common/Layout';
import { Empty, PageLoader, AlertBanner } from '../components/common/UI';
import { documentsAPI, industriesAPI } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { timeAgo } from '../utils/helpers';
import { FILE_ACCEPT, formatBytes, openDocument } from '../utils/documents';

const STATUS_STYLE = {
  ready: { label: 'Ready', className: 'badge-compliant' },
  processing: { label: 'Processing', className: 'badge-warning' },
  failed: { label: 'Failed', className: 'badge-violation' },
};

const STAGE_LABEL = {
  queued: 'queued', extracting: 'reading text', chunking: 'splitting', embedding: 'embedding', indexing: 'indexing',
};

const errorMessage = (e, fallback) => e?.response?.data?.message || e?.message || fallback;

export default function DocumentsPage() {
  const { user } = useAuth();
  const isIndustry = user?.role === 'industry';
  const chatPath = { super_admin: '/admin/chatbot', regional_officer: '/officer/chatbot', industry: '/industry/chatbot' }[user?.role];

  const [docs, setDocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [industries, setIndustries] = useState([]);
  const [industryId, setIndustryId] = useState('');
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [banner, setBanner] = useState(null);
  const [expanded, setExpanded] = useState(null);
  const fileInput = useRef(null);
  const versionInput = useRef(null);
  const versionTarget = useRef(null);

  const fetchDocs = useCallback(() => {
    return documentsAPI
      .getAll({ limit: 100 })
      .then(({ data }) => setDocs(data.data || []))
      .catch((e) => setBanner({ type: 'error', message: errorMessage(e, 'Could not load documents') }))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { fetchDocs(); }, [fetchDocs]);

  useEffect(() => {
    if (isIndustry) return;
    industriesAPI.getAll({ limit: 500 }).then(({ data }) => setIndustries(data.data || [])).catch(() => setIndustries([]));
  }, [isIndustry]);

  // Poll while anything is still processing in the background.
  const anyProcessing = docs.some((d) => d.status === 'processing');
  useEffect(() => {
    if (!anyProcessing) return undefined;
    const t = setInterval(fetchDocs, 3000);
    return () => clearInterval(t);
  }, [anyProcessing, fetchDocs]);

  const upload = async (e) => {
    e.preventDefault();
    if (!file) return;
    if (!isIndustry && !industryId) {
      setBanner({ type: 'info', message: 'Choose the industry this document belongs to.' });
      return;
    }
    const form = new FormData();
    form.append('file', file);
    if (!isIndustry) form.append('industry_id', industryId);
    setUploading(true);
    setProgress(0);
    setBanner(null);
    try {
      const { data } = await documentsAPI.upload(form, (ev) => ev.total && setProgress(Math.round((ev.loaded / ev.total) * 100)));
      if (data.duplicate && !data.retried) {
        setBanner({ type: 'info', message: `Already uploaded as "${data.data.original_name}", so it was skipped.` });
      } else if (data.data?.status === 'failed') {
        setBanner({ type: 'error', message: data.data.error || 'Upload saved, but processing could not start.' });
      } else {
        setBanner({ type: 'success', message: 'Uploaded. It will be searchable once processing finishes.' });
      }
      setFile(null);
      if (fileInput.current) fileInput.current.value = '';
      fetchDocs();
    } catch (err) {
      setBanner({ type: 'error', message: errorMessage(err, 'Upload failed') });
    } finally {
      setUploading(false);
    }
  };

  const act = async (fn, okMessage) => {
    setBanner(null);
    try {
      const res = await fn();
      if (okMessage) setBanner({ type: 'success', message: typeof okMessage === 'function' ? okMessage(res) : okMessage });
      fetchDocs();
    } catch (err) {
      setBanner({ type: 'error', message: errorMessage(err, 'Action failed') });
    }
  };

  const remove = (doc) => {
    if (!window.confirm(`Delete "${doc.original_name}"? Its text will no longer be searchable.`)) return;
    act(() => documentsAPI.delete(doc._id), 'Document deleted.');
  };

  const pickVersion = (doc) => {
    versionTarget.current = doc;
    versionInput.current?.click();
  };

  const uploadVersion = (e) => {
    const newFile = e.target.files?.[0];
    const doc = versionTarget.current;
    e.target.value = '';
    if (!newFile || !doc) return;
    const form = new FormData();
    form.append('file', newFile);
    act(() => documentsAPI.replace(doc._id, form),
      ({ data }) => (data.unchanged ? 'That file is identical to the current version.' : 'New version uploaded; its old text is being replaced.'));
  };

  const open = (doc) => openDocument(doc._id).catch((e) => setBanner({ type: 'error', message: errorMessage(e, 'Could not open file') }));

  return (
    <>
      <PageHeader
        title="Documents"
        subtitle="Upload reports, consent orders, scans and photos. Once processed, the assistant can answer questions from them with page citations."
        actions={chatPath && <Link to={chatPath} className="btn-primary" style={{ textDecoration: 'none' }}>Ask the assistant</Link>}
      />
      <PageContent>
        <form onSubmit={upload} className="card p-5 mb-6 flex flex-wrap items-end gap-4">
          {!isIndustry && (
            <label className="flex flex-col gap-1 text-xs" style={{ color: 'var(--text-secondary)', minWidth: 220 }}>
              Industry
              <select className="input" value={industryId} onChange={(e) => setIndustryId(e.target.value)}>
                <option value="">Select industry…</option>
                {industries.map((ind) => <option key={ind._id} value={ind._id}>{ind.name}</option>)}
              </select>
            </label>
          )}
          <label className="flex flex-col gap-1 text-xs flex-1" style={{ color: 'var(--text-secondary)', minWidth: 240 }}>
            File (PDF, DOCX, JPG, PNG, TIFF or HEIC, up to 25 MB)
            <input ref={fileInput} type="file" accept={FILE_ACCEPT} className="input" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          </label>
          <button type="submit" className="btn-primary" disabled={!file || uploading}>
            {uploading ? `Uploading… ${progress}%` : 'Upload'}
          </button>
        </form>

        {banner && <div className="mb-4"><AlertBanner type={banner.type} message={banner.message} /></div>}
        <input ref={versionInput} type="file" accept={FILE_ACCEPT} style={{ display: 'none' }} onChange={uploadVersion} />

        {loading ? <PageLoader /> : docs.length === 0 ? (
          <Empty message="No documents uploaded yet" icon="📄" />
        ) : (
          <div className="card overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Document</th>
                  {!isIndustry && <th>Industry</th>}
                  <th>Status</th>
                  <th>Pages</th>
                  <th>Chunks</th>
                  <th>Uploaded</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {docs.map((doc) => {
                  const style = STATUS_STYLE[doc.status] || STATUS_STYLE.processing;
                  const notes = [
                    doc.ocr_pages?.length ? `OCR on page${doc.ocr_pages.length > 1 ? 's' : ''} ${doc.ocr_pages.join(', ')}` : null,
                    doc.vlm_pages?.length ? `read by vision model: ${doc.vlm_pages.join(', ')}` : null,
                  ].filter(Boolean);
                  return (
                    <React.Fragment key={doc._id}>
                      <tr>
                        <td>
                          <button type="button" onClick={() => open(doc)} className="text-left hover:underline"
                            style={{ color: 'var(--text-primary)', fontWeight: 500 }}>
                            {doc.original_name}
                          </button>
                          <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                            {doc.file_type?.toUpperCase()} · {formatBytes(doc.size_bytes)}{doc.version > 1 ? ` · v${doc.version}` : ''}
                            {notes.length ? ` · ${notes.join(' · ')}` : ''}
                          </div>
                        </td>
                        {!isIndustry && <td>{doc.industry_id?.name || '—'}</td>}
                        <td>
                          <span className={`px-2 py-0.5 rounded-full text-xs ${style.className}`}>
                            {style.label}{doc.status === 'processing' && doc.stage ? ` · ${STAGE_LABEL[doc.stage] || doc.stage}` : ''}
                          </span>
                          {doc.status === 'failed' && doc.error && (
                            <div className="text-xs mt-1" style={{ color: '#f97316', maxWidth: 280 }}>{doc.error}</div>
                          )}
                          {doc.warnings?.length > 0 && (
                            <button type="button" className="block text-xs mt-1 hover:underline" style={{ color: '#f79009' }}
                              onClick={() => setExpanded(expanded === doc._id ? null : doc._id)}>
                              {doc.warnings.length} warning{doc.warnings.length > 1 ? 's' : ''}
                            </button>
                          )}
                        </td>
                        <td>{doc.page_count ?? '—'}</td>
                        <td>{doc.status === 'ready' ? doc.chunk_count : '—'}</td>
                        <td className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                          {timeAgo(doc.created_at)}
                          {doc.uploaded_by?.name ? <div>by {doc.uploaded_by.name}</div> : null}
                        </td>
                        <td>
                          <div className="flex gap-2 justify-end text-xs">
                            {doc.status !== 'processing' && (
                              <button type="button" className="btn-ghost" onClick={() => pickVersion(doc)}>New version</button>
                            )}
                            {doc.status === 'failed' && (
                              <button type="button" className="btn-ghost" onClick={() => act(() => documentsAPI.reprocess(doc._id), 'Processing restarted.')}>
                                Retry
                              </button>
                            )}
                            <button type="button" className="btn-ghost" style={{ color: '#f04438' }} onClick={() => remove(doc)}>Delete</button>
                          </div>
                        </td>
                      </tr>
                      {expanded === doc._id && (
                        <tr>
                          <td colSpan={isIndustry ? 6 : 7}>
                            <ul className="list-disc pl-5 text-xs" style={{ color: 'var(--text-secondary)' }}>
                              {doc.warnings.map((w) => <li key={w}>{w}</li>)}
                            </ul>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </PageContent>
    </>
  );
}
