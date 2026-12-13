/**
 * Document assistant (RAG), Express side.
 *
 * Upload: save the file, hash it (SHA-256), skip it if the same industry
 * already uploaded those bytes, record it in MongoDB with status
 * "processing", hand it to the Python service, and return HTTP 202 at once.
 * The Python service extracts, chunks, embeds and indexes in the background
 * and sets the record to "ready" or "failed".
 *
 * Access: an industry sees its own documents, a regional officer sees their
 * region, a super admin sees everything. The same rule is sent to the Python
 * service as the search scope for every question.
 */
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const mongoose = require('mongoose');

const UploadedDocument = require('../models/UploadedDocument');
const Industry = require('../models/Industry');
const rag = require('../services/ragClient');
const { sniffFileType, FILE_TYPES } = require('../utils/fileType');

const UPLOAD_ROOT = path.resolve(process.env.UPLOAD_DIR || path.join(__dirname, '..', 'uploads'));
const DOC_DIR = path.join(UPLOAD_ROOT, 'documents');
const TMP_DIR = path.join(UPLOAD_ROOT, 'tmp');

const httpError = (statusCode, message) => Object.assign(new Error(message), { statusCode });

const scopeFilter = (user) => {
  if (user.role === 'super_admin') return {};
  if (user.role === 'regional_officer') return user.region_id ? { region_id: user.region_id } : null;
  if (user.role === 'industry') return user.industry_id ? { industry_id: user.industry_id } : null;
  return null;
};

const findVisible = (user, id, withPath = false) => {
  const filter = scopeFilter(user);
  if (!filter || !mongoose.isValidObjectId(id)) return Promise.resolve(null);
  const query = UploadedDocument.findOne({ _id: id, ...filter });
  return withPath ? query.select('+stored_path') : query;
};

const removeFile = (filePath) => filePath && fs.promises.unlink(filePath).catch(() => {});

const targetIndustry = async (req) => {
  const id = req.user.role === 'industry' ? req.user.industry_id : req.body.industry_id;
  if (!id || !mongoose.isValidObjectId(id)) throw httpError(400, 'industry_id is required');
  const industry = await Industry.findById(id).select('name region_id').lean();
  if (!industry) throw httpError(404, 'Industry not found');
  if (req.user.role === 'regional_officer' && industry.region_id?.toString() !== req.user.region_id?.toString()) {
    throw httpError(403, 'You can only upload documents for industries in your region');
  }
  return industry;
};

const inspectUpload = async (file) => {
  if (!file) throw httpError(400, 'Attach a file in the "file" field');
  const buffer = await fs.promises.readFile(file.path);
  const fileType = sniffFileType(buffer);
  if (!fileType) throw httpError(415, 'Unsupported file type: upload a PDF, DOCX, JPG, PNG, TIFF or HEIC file');
  return { fileType, sha256: crypto.createHash('sha256').update(buffer).digest('hex'), size: buffer.length };
};

const storeFile = async (tmpPath, industryId, sha256, fileType) => {
  const dir = path.join(DOC_DIR, industryId.toString());
  await fs.promises.mkdir(dir, { recursive: true });
  const dest = path.join(dir, `${sha256}${FILE_TYPES[fileType].ext}`);
  await fs.promises.rename(tmpPath, dest);
  return dest;
};

/** Hand the file to the Python service. If it cannot be reached, the record shows why and can be retried. */
const startProcessing = async (doc, storedPath) => {
  try {
    await rag.ingest({
      doc_id: doc._id.toString(),
      file_path: storedPath,
      industry_id: doc.industry_id.toString(),
      region_id: doc.region_id ? doc.region_id.toString() : null,
      filename: doc.original_name,
    });
  } catch (err) {
    doc.status = 'failed';
    doc.stage = 'failed';
    doc.error = err.message;
    await doc.save();
  }
  return doc;
};

const markQueued = (doc) => Object.assign(doc, {
  status: 'processing', stage: 'queued', error: null, chunk_count: 0, warnings: [], ocr_pages: [], vlm_pages: [],
});

// POST /documents  (multipart: file, industry_id for officers/admins)
const upload = async (req, res, next) => {
  const tmpPath = req.file?.path;
  try {
    const industry = await targetIndustry(req);
    const { fileType, sha256, size } = await inspectUpload(req.file);

    const existing = await UploadedDocument.findOne({ industry_id: industry._id, sha256 }).select('+stored_path');
    if (existing) {
      await removeFile(tmpPath);
      if (existing.status === 'failed') {
        // Same bytes failed before (for example the service was down): try again.
        markQueued(existing);
        await existing.save();
        await startProcessing(existing, existing.stored_path);
        return res.status(202).json({ success: true, duplicate: true, retried: true, data: existing });
      }
      return res.status(200).json({
        success: true, duplicate: true, message: 'This file was already uploaded for this industry.', data: existing,
      });
    }

    const storedPath = await storeFile(tmpPath, industry._id, sha256, fileType);
    let doc;
    try {
      doc = await UploadedDocument.create({
        industry_id: industry._id,
        region_id: industry.region_id || null,
        uploaded_by: req.user._id,
        original_name: path.basename(req.file.originalname || `document${FILE_TYPES[fileType].ext}`).slice(0, 255),
        stored_path: storedPath,
        file_type: fileType,
        size_bytes: size,
        sha256,
      });
    } catch (err) {
      if (err.code === 11000) {  // a parallel upload of the same file won the race
        const winner = await UploadedDocument.findOne({ industry_id: industry._id, sha256 });
        return res.status(200).json({ success: true, duplicate: true, data: winner });
      }
      await removeFile(storedPath);
      throw err;
    }

    await startProcessing(doc, storedPath);
    res.status(202).json({ success: true, data: doc });
  } catch (err) {
    await removeFile(tmpPath);
    next(err);
  }
};

// PUT /documents/:id  (multipart: file) — upload a changed version; old chunks are replaced
const replaceVersion = async (req, res, next) => {
  const tmpPath = req.file?.path;
  try {
    const doc = await findVisible(req.user, req.params.id, true);
    if (!doc) throw httpError(404, 'Document not found');
    const { fileType, sha256, size } = await inspectUpload(req.file);
    if (sha256 === doc.sha256) {
      await removeFile(tmpPath);
      return res.json({ success: true, unchanged: true, data: doc });
    }
    const clash = await UploadedDocument.findOne({ industry_id: doc.industry_id, sha256, _id: { $ne: doc._id } });
    if (clash) throw httpError(409, `This file is already uploaded as "${clash.original_name}"`);

    const oldPath = doc.stored_path;
    const storedPath = await storeFile(tmpPath, doc.industry_id, sha256, fileType);
    Object.assign(markQueued(doc), {
      stored_path: storedPath, file_type: fileType, size_bytes: size, sha256, version: (doc.version || 1) + 1,
      original_name: path.basename(req.file.originalname || doc.original_name).slice(0, 255), uploaded_by: req.user._id,
    });
    await doc.save();
    if (oldPath !== storedPath) await removeFile(oldPath);
    await startProcessing(doc, storedPath);
    res.status(202).json({ success: true, data: doc });
  } catch (err) {
    await removeFile(tmpPath);
    next(err);
  }
};

// POST /documents/:id/reprocess
const reprocess = async (req, res, next) => {
  try {
    const doc = await findVisible(req.user, req.params.id, true);
    if (!doc) throw httpError(404, 'Document not found');
    markQueued(doc);
    await doc.save();
    await startProcessing(doc, doc.stored_path);
    res.status(202).json({ success: true, data: doc });
  } catch (err) {
    next(err);
  }
};

// GET /documents
const list = async (req, res, next) => {
  try {
    const filter = scopeFilter(req.user);
    if (!filter) return res.json({ success: true, data: [], pagination: { total: 0, page: 1, limit: 20, pages: 0 } });
    if (req.query.status) filter.status = String(req.query.status);
    if (req.query.industry_id && mongoose.isValidObjectId(req.query.industry_id) && req.user.role !== 'industry') {
      filter.industry_id = req.query.industry_id;
    }
    const page = Math.max(1, parseInt(req.query.page, 10) || 1);
    const limit = Math.min(100, Math.max(1, parseInt(req.query.limit, 10) || 50));
    const [docs, total] = await Promise.all([
      UploadedDocument.find(filter)
        .populate('industry_id', 'name')
        .populate('uploaded_by', 'name')
        .sort({ created_at: -1 })
        .skip((page - 1) * limit)
        .limit(limit),
      UploadedDocument.countDocuments(filter),
    ]);
    res.json({ success: true, data: docs, pagination: { total, page, limit, pages: Math.ceil(total / limit) || 1 } });
  } catch (err) {
    next(err);
  }
};

// GET /documents/:id
const getOne = async (req, res, next) => {
  try {
    const doc = await findVisible(req.user, req.params.id);
    if (!doc) throw httpError(404, 'Document not found');
    await doc.populate([{ path: 'industry_id', select: 'name' }, { path: 'uploaded_by', select: 'name' }]);
    res.json({ success: true, data: doc });
  } catch (err) {
    next(err);
  }
};

// GET /documents/:id/file — the original, so a citation can open the page it came from
const download = async (req, res, next) => {
  try {
    const doc = await findVisible(req.user, req.params.id, true);
    if (!doc) throw httpError(404, 'Document not found');
    const filePath = path.resolve(doc.stored_path);
    if (!filePath.startsWith(UPLOAD_ROOT + path.sep)) throw httpError(404, 'File not found');
    res.setHeader('Content-Type', FILE_TYPES[doc.file_type]?.mime || 'application/octet-stream');
    res.setHeader('Content-Disposition', `inline; filename*=UTF-8''${encodeURIComponent(doc.original_name)}`);
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.sendFile(filePath, (err) => err && !res.headersSent && next(httpError(404, 'File not found')));
  } catch (err) {
    next(err);
  }
};

// DELETE /documents/:id — chunks first, so nothing stays searchable after the record is gone
const remove = async (req, res, next) => {
  try {
    const doc = await findVisible(req.user, req.params.id, true);
    if (!doc) throw httpError(404, 'Document not found');
    await rag.deleteChunks(doc._id.toString());
    await removeFile(doc.stored_path);
    await doc.deleteOne();
    res.json({ success: true, message: 'Document deleted' });
  } catch (err) {
    next(err);
  }
};

// POST /assistant/ask — every question: router -> database and/or documents -> one answer
const ask = async (req, res, next) => {
  try {
    const question = typeof req.body.question === 'string' ? req.body.question.trim() : '';
    if (!question) throw httpError(400, 'question is required');
    if (question.length > 2000) throw httpError(400, 'question must be at most 2000 characters');

    const scope = rag.scopeForUser(req.user);
    if (!scope) throw httpError(403, 'Your account has no document access');

    // Optional: restrict the search to chosen documents, but only ones this user may see.
    if (Array.isArray(req.body.doc_ids) && req.body.doc_ids.length) {
      const ids = req.body.doc_ids.filter((id) => mongoose.isValidObjectId(id)).slice(0, 50);
      const visible = await UploadedDocument.find({ _id: { $in: ids }, ...scopeFilter(req.user) }).select('_id').lean();
      if (!visible.length) throw httpError(404, 'None of the selected documents were found');
      scope.doc_ids = visible.map((d) => d._id.toString());
    }

    // The database path runs unscoped generated queries, so it is for officers and admins only.
    const allowDatabase = ['super_admin', 'regional_officer'].includes(req.user.role);
    const route = ['database', 'documents', 'both'].includes(req.body.route) ? req.body.route : undefined;

    const data = await rag.ask({ question, scope, allow_database: allowDatabase, route });
    res.json({ success: true, data });
  } catch (err) {
    next(err);
  }
};

// GET /assistant/health
const health = async (req, res, next) => {
  try {
    res.json({ success: true, data: await rag.health() });
  } catch (err) {
    next(err);
  }
};

module.exports = {
  UPLOAD_ROOT, TMP_DIR, upload, replaceVersion, reprocess, list, getOne, download, remove, ask, health,
};
