const mongoose = require('mongoose');

/**
 * An uploaded file for the document assistant (RAG).
 * Express creates the record with status "processing"; the Python chatbot
 * service extracts, chunks, embeds and indexes it, then sets "ready" or
 * "failed" plus the processing details below. The _id is the doc_id stored
 * on every chunk in Chroma, which links a chunk back to this record.
 */
const uploadedDocumentSchema = new mongoose.Schema({
  industry_id: { type: mongoose.Schema.Types.ObjectId, ref: 'Industry', required: true },
  region_id: { type: mongoose.Schema.Types.ObjectId, ref: 'Region', default: null },
  uploaded_by: { type: mongoose.Schema.Types.ObjectId, ref: 'User', required: true },

  original_name: { type: String, required: true, trim: true, maxlength: 255 },
  stored_path: { type: String, required: true, select: false },
  file_type: { type: String, enum: ['pdf', 'docx', 'jpeg', 'png', 'tiff', 'heic'], required: true },
  size_bytes: { type: Number, required: true },
  sha256: { type: String, required: true },
  version: { type: Number, default: 1 },

  status: { type: String, enum: ['processing', 'ready', 'failed'], default: 'processing' },
  stage: { type: String, default: 'queued' },
  error: { type: String, default: null },

  // Written by the Python service when processing finishes
  chunk_count: { type: Number, default: 0 },
  page_count: { type: Number, default: null },
  detected_type: { type: String, default: null },
  ocr_pages: { type: [Number], default: [] },
  vlm_pages: { type: [Number], default: [] },
  ocr_confidence: { type: mongoose.Schema.Types.Mixed, default: {} },
  warnings: { type: [String], default: [] },
  embed_model: { type: String, default: null },
  processed_at: { type: Date, default: null },
}, {
  timestamps: { createdAt: 'created_at', updatedAt: 'updated_at' },
  collection: 'uploaded_documents',
  // Never send the server's file path to the browser.
  toJSON: { transform: (doc, ret) => { delete ret.stored_path; return ret; } },
});

// SHA-256 dedup: the same industry cannot upload the same bytes twice.
uploadedDocumentSchema.index({ industry_id: 1, sha256: 1 }, { unique: true });
uploadedDocumentSchema.index({ region_id: 1, created_at: -1 });
uploadedDocumentSchema.index({ industry_id: 1, created_at: -1 });

module.exports = mongoose.model('UploadedDocument', uploadedDocumentSchema);
