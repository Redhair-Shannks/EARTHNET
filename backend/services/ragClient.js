/**
 * Client for the Python document service (the "pollution chatbot" FastAPI app).
 * Every call carries the shared RAG_SERVICE_TOKEN, because that service trusts
 * the access scope Express sends. The scope is always built here, on the
 * server, from the logged-in user — never taken from the browser.
 */
const axios = require('axios');

const RAG_URL = process.env.RAG_SERVICE_URL || 'http://localhost:8000';

const http = axios.create({ baseURL: RAG_URL, timeout: 120000 });

class RagServiceError extends Error {
  constructor(message, statusCode = 502) {
    super(message);
    this.statusCode = statusCode;
  }
}

const call = async (method, url, data, timeout) => {
  const token = process.env.RAG_SERVICE_TOKEN;
  if (!token) {
    throw new RagServiceError('Document assistant is not configured: set RAG_SERVICE_TOKEN in backend/.env', 503);
  }
  try {
    const res = await http.request({ method, url, data, timeout, headers: { 'X-Internal-Token': token } });
    return res.data;
  } catch (err) {
    if (err.response) {
      const detail = err.response.data?.detail;
      const message = typeof detail === 'string' ? detail : `Document service error (${err.response.status})`;
      throw new RagServiceError(message, err.response.status >= 500 ? 502 : err.response.status);
    }
    throw new RagServiceError(`Document service is not reachable at ${RAG_URL}. Start the chatbot backend (port 8000).`, 503);
  }
};

/** Access scope for search, from the authenticated user. Returns null for roles with no document access. */
const scopeForUser = (user) => {
  if (user.role === 'super_admin') return { role: 'super_admin' };
  if (user.role === 'regional_officer' && user.region_id) {
    return { role: 'regional_officer', region_id: user.region_id.toString() };
  }
  if (user.role === 'industry' && user.industry_id) {
    return { role: 'industry', industry_id: user.industry_id.toString() };
  }
  return null;
};

module.exports = {
  RagServiceError,
  scopeForUser,
  ingest: (payload) => call('post', '/rag/ingest', payload, 15000),
  deleteChunks: (docId) => call('delete', `/rag/documents/${encodeURIComponent(docId)}`, undefined, 15000),
  ask: (payload) => call('post', '/assistant/ask', payload),
  health: () => call('get', '/rag/health', undefined, 10000),
};
