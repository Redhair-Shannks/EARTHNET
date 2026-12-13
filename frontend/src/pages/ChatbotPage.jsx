import React, { useState, useRef, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { PageHeader, PageContent } from '../components/common/Layout';
import ReactMarkdown from 'react-markdown';
import { assistantAPI, documentsAPI } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { openDocument, pageLabel } from '../utils/documents';

const ROUTE_LABELS = {
  database: { label: 'Database', color: '#0ea5e9' },
  documents: { label: 'Documents', color: '#14b369' },
  both: { label: 'Database + Documents', color: '#a855f7' },
};

const QUICK_ACTIONS = {
  industry: [
    'What does our consent order say about stack monitoring?',
    'Which conditions in our latest inspection report are still open?',
    'What is the PM10 limit stated in our documents?',
  ],
  default: [
    'What is the current SO₂ level for AMUL?',
    'Which industry has highest NO₂ today?',
    'What do the uploaded inspection reports say about effluent treatment?',
  ],
};

const introFor = (role) => ({
  role: 'system',
  text: role === 'industry'
    ? 'Hello! Ask me about your uploaded documents: consent orders, inspection reports, scans and photos. I answer only from your files and cite the page.'
    : 'Hello! I can check live sensor data, forecasts and compliance from the database, and answer from uploaded documents with page citations. I pick the right source for each question.',
});

// Turn [S1] into a link the markdown renderer shows as a citation chip.
const linkCitations = (text) => (text || '').replace(/\[(S\d+)\]/g, '[$1](#cite-$1)');

const errorText = (e) => {
  const status = e?.response?.status;
  const msg = e?.response?.data?.message;
  if (msg) return msg;
  if (status === 429) return 'Too many questions, please wait a minute.';
  if (!e?.response) return 'Could not reach the server. Check that the backend is running.';
  return 'The assistant could not answer.';
};

function Sources({ msg, highlight, onOpen }) {
  const [openText, setOpenText] = useState(null);
  if (!msg.sources?.length) return null;
  const cited = new Set(msg.cited || []);
  return (
    <div className="mt-3 pt-2 border-t flex flex-col gap-1.5" style={{ borderColor: 'var(--border)' }}>
      <div className="text-xs" style={{ color: 'var(--text-muted)' }}>Sources</div>
      {msg.sources.map((s) => (
        <div key={s.id} id={`${msg.key}-${s.id}`} className="rounded-lg px-2.5 py-1.5 text-xs"
          style={{
            border: `1px solid ${highlight === s.id ? '#14b369' : 'var(--border)'}`,
            background: highlight === s.id ? 'rgba(20,179,105,0.08)' : 'transparent',
            opacity: cited.size && !cited.has(s.id) ? 0.6 : 1,
          }}>
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-semibold" style={{ color: '#14b369' }}>[{s.id}]</span>
            <button type="button" className="hover:underline text-left" style={{ color: 'var(--text-primary)' }}
              onClick={() => onOpen(s)}>
              {s.filename} · {pageLabel(s.page, s.page_end)}
            </button>
            {s.section && <span style={{ color: 'var(--text-muted)' }}>· {s.section}</span>}
            {s.method && s.method !== 'text_layer' && (
              <span className="px-1.5 rounded" style={{ background: 'rgba(247,144,9,0.15)', color: '#f79009' }}>
                {s.method === 'vlm' ? 'read by vision model' : s.method === 'ocr' ? 'OCR' : s.method}
              </span>
            )}
            <button type="button" className="ml-auto hover:underline" style={{ color: 'var(--text-muted)' }}
              onClick={() => setOpenText(openText === s.id ? null : s.id)}>
              {openText === s.id ? 'hide text' : 'show text'}
            </button>
          </div>
          {openText === s.id && (
            <pre className="mt-1.5 whitespace-pre-wrap" style={{ color: 'var(--text-secondary)', fontFamily: 'inherit' }}>{s.text}</pre>
          )}
        </div>
      ))}
    </div>
  );
}

export default function ChatbotPage() {
  const { user } = useAuth();
  const role = user?.role;
  const documentsPath = { super_admin: '/admin/documents', regional_officer: '/officer/documents', industry: '/industry/documents' }[role];

  const [messages, setMessages] = useState(() => [introFor(role)]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [docs, setDocs] = useState([]);
  const [docFilter, setDocFilter] = useState('');
  const [highlight, setHighlight] = useState({});
  const chatEndRef = useRef(null);

  useEffect(() => chatEndRef.current?.scrollIntoView({ behavior: 'smooth' }), [messages]);

  useEffect(() => {
    documentsAPI.getAll({ status: 'ready', limit: 100 }).then(({ data }) => setDocs(data.data || [])).catch(() => setDocs([]));
  }, []);

  const openSource = (s) => openDocument(s.doc_id, s.page).catch(() => setError('Could not open the source file.'));

  const showCitation = (msgKey, sid) => {
    setHighlight((h) => ({ ...h, [msgKey]: sid }));
    document.getElementById(`${msgKey}-${sid}`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };

  const sendMessage = async (question) => {
    const q = (typeof question === 'string' ? question : input).trim();
    if (!q || loading) return;
    setInput('');
    setError('');
    setMessages((prev) => [...prev, { role: 'user', text: q }]);
    setLoading(true);
    try {
      const body = { question: q };
      if (docFilter) body.doc_ids = [docFilter];
      const { data } = await assistantAPI.ask(body);
      const r = data.data || {};
      setMessages((prev) => [...prev, {
        role: 'system',
        key: `m${Date.now()}`,
        text: r.answer || 'No response.',
        route: r.route,
        sources: r.sources || [],
        cited: r.cited || [],
        checks: r.checks,
        notes: r.notes || [],
        notFound: r.not_found,
        database: r.database,
      }]);
    } catch (e) {
      const msg = errorText(e);
      setError(msg);
      setMessages((prev) => [...prev, { role: 'system', text: msg, isError: true }]);
    } finally {
      setLoading(false);
    }
  };

  const quick = QUICK_ACTIONS[role] || QUICK_ACTIONS.default;

  return (
    <>
      <PageHeader
        title={role === 'industry' ? 'Document Assistant' : 'Pollution Chatbot'}
        subtitle="Questions are routed to the live database, your uploaded documents, or both. Document answers cite their sources."
        actions={documentsPath && <Link to={documentsPath} className="btn-ghost" style={{ textDecoration: 'none' }}>Manage documents</Link>}
      />
      <PageContent>
        <div
          className="rounded-xl overflow-hidden border flex flex-col"
          style={{ background: 'var(--bg-secondary)', borderColor: 'var(--border)', maxWidth: 900, margin: '0 auto', minHeight: 520 }}
        >
          <div className="flex-1 overflow-y-auto p-6 flex flex-col gap-4" style={{ minHeight: 360, maxHeight: '60vh' }}>
            {messages.map((msg, i) => (
              <div
                key={msg.key || i}
                className={`message ${msg.role}`}
                style={{
                  alignSelf: msg.role === 'user' ? 'flex-end' : 'flex-start',
                  maxWidth: '85%',
                  padding: '12px 16px',
                  borderRadius: 12,
                  border: `1px solid ${msg.isError ? 'rgba(240,68,56,0.4)' : 'var(--border)'}`,
                  background: msg.role === 'user' ? 'rgba(20,179,105,0.2)' : 'var(--bg-primary)',
                  borderBottomRightRadius: msg.role === 'user' ? 4 : 12,
                  borderBottomLeftRadius: msg.role === 'user' ? 12 : 4,
                }}
              >
                {msg.route && ROUTE_LABELS[msg.route] && (
                  <span className="inline-block text-[10px] uppercase tracking-wide px-2 py-0.5 rounded-full mb-2"
                    style={{ color: ROUTE_LABELS[msg.route].color, border: `1px solid ${ROUTE_LABELS[msg.route].color}55` }}>
                    {ROUTE_LABELS[msg.route].label}
                  </span>
                )}
                <div className="message-content text-sm prose prose-invert max-w-none" style={{ color: 'var(--text-primary)', lineHeight: 1.6 }}>
                  <ReactMarkdown
                    components={{
                      p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
                      ul: ({ children }) => <ul className="list-disc pl-5 my-2">{children}</ul>,
                      ol: ({ children }) => <ol className="list-decimal pl-5 my-2">{children}</ol>,
                      strong: ({ children }) => <strong style={{ color: '#14b369' }}>{children}</strong>,
                      a: ({ href, children }) => {
                        const sid = href?.startsWith('#cite-') ? href.slice(6) : null;
                        if (sid) {
                          return (
                            <button type="button" onClick={() => showCitation(msg.key, sid)}
                              className="mx-0.5 px-1 rounded text-xs align-baseline"
                              style={{ color: '#14b369', background: 'rgba(20,179,105,0.12)' }}>
                              {sid}
                            </button>
                          );
                        }
                        return <a href={href} target="_blank" rel="noreferrer" className="underline">{children}</a>;
                      },
                      table: ({ children }) => (
                        <div className="overflow-x-auto my-3 rounded-lg border" style={{ borderColor: 'var(--border)' }}>
                          <table className="w-full text-sm">{children}</table>
                        </div>
                      ),
                      th: ({ children }) => (
                        <th className="px-3 py-2 text-left border-b font-semibold" style={{ borderColor: 'var(--border)', color: '#14b369' }}>{children}</th>
                      ),
                      td: ({ children }) => (
                        <td className="px-3 py-2 border-b" style={{ borderColor: 'var(--border)' }}>{children}</td>
                      ),
                      tr: ({ children }) => <tr style={{ background: 'rgba(255,255,255,0.02)' }}>{children}</tr>,
                    }}
                  >
                    {msg.role === 'user' ? msg.text : linkCitations(msg.text)}
                  </ReactMarkdown>
                </div>

                {msg.notes?.map((note) => (
                  <p key={note} className="text-xs mt-2" style={{ color: 'var(--text-muted)' }}>{note}</p>
                ))}
                {msg.checks?.numbers_not_in_cited_sources?.length > 0 && (
                  <p className="text-xs mt-2" style={{ color: '#f79009' }}>
                    Check against the source: {msg.checks.numbers_not_in_cited_sources.join(', ')} not found in the cited text.
                  </p>
                )}
                {msg.notFound && documentsPath && (
                  <p className="text-xs mt-2" style={{ color: 'var(--text-muted)' }}>
                    Nothing close enough in the documents you can access. <Link to={documentsPath} className="underline">Upload a document</Link>
                  </p>
                )}
                <Sources msg={msg} highlight={highlight[msg.key]} onOpen={openSource} />
                {msg.database?.summary && Object.keys(msg.database.summary).length > 0 && (
                  <div className="text-xs mt-2 pt-2 border-t" style={{ borderColor: 'var(--border)', color: 'var(--text-muted)' }}>
                    Data source: {Object.keys(msg.database.summary).join(', ')}
                  </div>
                )}
              </div>
            ))}
            {loading && (
              <div className="flex gap-1 items-center px-4 py-2 rounded-xl self-start"
                style={{ background: 'var(--bg-primary)', border: '1px solid var(--border)' }}>
                <span className="w-2 h-2 rounded-full bg-green-500 animate-bounce" style={{ animationDelay: '0ms' }} />
                <span className="w-2 h-2 rounded-full bg-green-500 animate-bounce" style={{ animationDelay: '150ms' }} />
                <span className="w-2 h-2 rounded-full bg-green-500 animate-bounce" style={{ animationDelay: '300ms' }} />
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          <div className="p-4 border-t flex flex-wrap gap-2" style={{ borderColor: 'var(--border)' }}>
            {quick.map((label) => (
              <button key={label} type="button" onClick={() => sendMessage(label)} disabled={loading}
                className="px-3 py-1.5 rounded-full text-xs border transition-colors"
                style={{ borderColor: 'var(--border)', background: 'rgba(255,255,255,0.03)', color: 'var(--text-secondary)' }}>
                {label}
              </button>
            ))}
          </div>

          <div className="p-4 border-t" style={{ borderColor: 'var(--border)' }}>
            {docs.length > 0 && (
              <label className="flex items-center gap-2 text-xs mb-2" style={{ color: 'var(--text-muted)' }}>
                Search in
                <select className="input" style={{ maxWidth: 360, padding: '4px 8px' }} value={docFilter} onChange={(e) => setDocFilter(e.target.value)}>
                  <option value="">All documents I can access</option>
                  {docs.map((d) => <option key={d._id} value={d._id}>{d.original_name}</option>)}
                </select>
              </label>
            )}
            <div className="flex items-center gap-2 rounded-xl border px-3 py-2" style={{ borderColor: 'var(--border)', background: 'var(--bg-primary)' }}>
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && !e.shiftKey && sendMessage()}
                placeholder={role === 'industry' ? 'Ask about your uploaded documents...' : 'Ask about readings, compliance or uploaded documents...'}
                maxLength={2000}
                className="flex-1 bg-transparent outline-none text-sm"
                style={{ color: 'var(--text-primary)' }}
              />
              <button type="button" onClick={() => sendMessage()} disabled={loading}
                className="px-4 py-2 rounded-lg font-medium text-sm text-white disabled:opacity-50" style={{ background: '#14b369' }}>
                Send
              </button>
            </div>
            {error && <p className="text-xs mt-2" style={{ color: '#f97316' }}>{error}</p>}
          </div>
        </div>
      </PageContent>
    </>
  );
}
