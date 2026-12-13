"""
Ingestion: run once per uploaded document, in the background.

Express has already saved the file, deduplicated it by SHA-256 and created the
MongoDB record with status "processing". This job reads the text (step 2),
chunks it (step 3), embeds the chunks (step 4) and replaces the document's
chunks in Chroma and BM25 (step 5), then marks the record "ready" or "failed".
"""

import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.rag import config
from app.rag.chunker import chunk_blocks
from app.rag.extract import ExtractionError, extract
from app.rag.providers import get_embedder
from app.rag.store import get_store

log = logging.getLogger("rag.ingest")

_slots = threading.Semaphore(config.INGEST_CONCURRENCY)


_EXTENDED = "\\\\?\\"  # the \\?\ prefix of Windows extended-length paths


def _without_extended_prefix(text):
    if text.startswith(_EXTENDED + "UNC\\"):
        return "\\\\" + text[len(_EXTENDED) + 4:]
    return text[len(_EXTENDED):] if text.startswith(_EXTENDED) else text


def resolve_upload_path(file_path):
    """Only files under the shared upload folder may be read.

    On Windows, resolving a path longer than 260 characters returns it as \\\\?\\C:\\...,
    which would never match UPLOAD_ROOT. So both are compared without that prefix,
    and the long form is handed back only so the file can be opened."""
    path = Path(_without_extended_prefix(os.path.realpath(file_path)))
    root = Path(_without_extended_prefix(str(config.UPLOAD_ROOT)))
    if path != root and root not in path.parents:
        raise ValueError(f"File is outside RAG_UPLOAD_ROOT ({config.UPLOAD_ROOT})")
    if os.name == "nt" and len(str(path)) >= 248 and not str(path).startswith("\\\\"):
        return Path(_EXTENDED + str(path))
    return path


def mongo_status(doc_id, fields):
    """Write status fields onto the upload record Express created."""
    try:
        from bson import ObjectId

        from app.db.mongo import documents_col

        key = ObjectId(doc_id) if ObjectId.is_valid(str(doc_id)) else doc_id
        documents_col.update_one({"_id": key}, {"$set": {**fields, "updated_at": datetime.now(timezone.utc)}})
    except Exception as exc:
        log.error("Could not update status for %s: %s", doc_id, exc)


def ingest_document(doc_id, file_path, industry_id, region_id, filename, on_status=None):
    doc_id = str(doc_id)
    on_status = on_status or mongo_status
    with _slots:
        try:
            on_status(doc_id, {"status": "processing", "stage": "extracting", "error": None})
            extraction = extract(file_path)

            on_status(doc_id, {"stage": "chunking"})
            chunks = chunk_blocks(extraction.blocks, doc_id=doc_id, industry_id=industry_id,
                                  region_id=region_id, filename=filename)
            if not chunks:
                raise ExtractionError("No text to index after extraction")

            on_status(doc_id, {"stage": "embedding"})
            embedder = get_embedder()
            vectors = embedder.embed_documents([c["text"] for c in chunks])

            on_status(doc_id, {"stage": "indexing"})
            count = get_store().replace_document(doc_id, chunks, vectors)

            summary = {
                "status": "ready",
                "stage": "done",
                "chunk_count": count,
                "page_count": extraction.page_count,
                "detected_type": extraction.file_type,
                "ocr_pages": extraction.ocr_pages,
                "vlm_pages": extraction.vlm_pages,
                "ocr_confidence": {str(k): v for k, v in extraction.ocr_confidence.items()},
                "warnings": extraction.warnings[:50],
                "embed_model": embedder.name,
                "processed_at": datetime.now(timezone.utc),
                "error": None,
            }
            on_status(doc_id, summary)
            log.info("Indexed %s (%s): %d chunks, %d pages", doc_id, filename, count, extraction.page_count)
            return summary
        except Exception as exc:
            log.exception("Ingestion failed for %s", doc_id)
            message = str(exc) if isinstance(exc, (ExtractionError, ValueError)) else f"Processing failed: {exc}"
            # Never leave half-indexed text searchable.
            try:
                get_store().delete_document(doc_id)
            except Exception:
                pass
            on_status(doc_id, {"status": "failed", "stage": "failed", "error": message[:500]})
            return {"status": "failed", "error": message}
