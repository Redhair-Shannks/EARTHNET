"""
Settings for the document RAG pipeline.

Every knob the design names (chunk size, embedding model and dimensions,
candidate counts, the reranker variant, thresholds, the answer model and its
temperature) lives here and can be overridden with an environment variable,
so experiments change config, not code.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _env(name, default):
    value = os.getenv(name)
    return default if value is None or value == "" else value


def _int(name, default):
    return int(_env(name, default))


def _float(name, default):
    return float(_env(name, default))


def _bool(name, default):
    return str(_env(name, "1" if default else "0")).strip().lower() in ("1", "true", "yes", "on")


# ── Service security ─────────────────────────────────────────────
# Shared secret between Express and this service. The RAG endpoints trust the
# access scope that Express sends, so they must never be reachable without it.
INTERNAL_TOKEN = _env("RAG_SERVICE_TOKEN", "")

# ── Storage ──────────────────────────────────────────────────────
CHROMA_DIR = Path(_env("CHROMA_DIR", str(BACKEND_DIR / "data" / "chroma")))
CHROMA_COLLECTION = _env("CHROMA_COLLECTION", "prithvinet_chunks")
DOCUMENTS_COLLECTION = _env("DOCUMENTS_MONGO_COLLECTION", "uploaded_documents")
QUERY_LOG_PATH = Path(_env("RAG_QUERY_LOG", str(BACKEND_DIR / "logs" / "rag_queries.jsonl")))
# Express saves uploads here; ingestion refuses to read files anywhere else.
UPLOAD_ROOT = Path(_env("RAG_UPLOAD_ROOT", str(BACKEND_DIR.parents[1] / "backend" / "uploads"))).resolve()
INGEST_CONCURRENCY = _int("INGEST_CONCURRENCY", 2)

# ── Step 2: text extraction ──────────────────────────────────────
OCR_LANGUAGES = _env("OCR_LANGUAGES", "eng+hin")
OCR_DPI = _int("OCR_DPI", 300)
# A PDF page with fewer characters than this in its text layer is treated as a scan.
MIN_TEXT_CHARS_PER_PAGE = _int("MIN_TEXT_CHARS_PER_PAGE", 40)
# Mean Tesseract word confidence (0-100) below which a page goes to the VLM.
OCR_MIN_CONFIDENCE = _float("OCR_MIN_CONFIDENCE", 60.0)
VLM_FALLBACK_ENABLED = _bool("VLM_FALLBACK_ENABLED", True)
EXTRACT_TABLES = _bool("EXTRACT_TABLES", True)
TESSERACT_CMD = _env("TESSERACT_CMD", "")  # e.g. C:\Program Files\Tesseract-OCR\tesseract.exe
SOFFICE_CMD = _env("SOFFICE_CMD", "soffice")  # LibreOffice, for DOCX -> PDF

# ── Step 3: chunking ─────────────────────────────────────────────
CHUNK_TOKENS = _int("CHUNK_TOKENS", 500)
CHUNK_OVERLAP_TOKENS = _int("CHUNK_OVERLAP_TOKENS", 50)
# ~4 characters per token for English, so 500 tokens is about 2,000 characters.
CHARS_PER_TOKEN = _float("CHARS_PER_TOKEN", 4.0)

# ── Step 4: embeddings ───────────────────────────────────────────
EMBED_PROVIDER = _env("EMBED_PROVIDER", "gemini")
EMBED_MODEL = _env("EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = _int("EMBED_DIM", 768)
EMBED_BATCH_SIZE = _int("EMBED_BATCH_SIZE", 100)

# ── Step 6: search ───────────────────────────────────────────────
DENSE_CANDIDATES = _int("DENSE_CANDIDATES", 30)
BM25_CANDIDATES = _int("BM25_CANDIDATES", 30)
RRF_K = _int("RRF_K", 60)
RERANK_CANDIDATES = _int("RERANK_CANDIDATES", 20)
TOP_K = _int("TOP_K", 5)
RERANK_ENABLED = _bool("RERANK_ENABLED", True)
# Multilingual BGE cross-encoder: handles the Hindi that OCR produces.
RERANK_MODEL = _env("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
RERANK_MAX_LENGTH = _int("RERANK_MAX_LENGTH", 512)
RERANK_BATCH_SIZE = _int("RERANK_BATCH_SIZE", 8)
# Load the reranker when the service starts instead of on the first question.
RERANK_PRELOAD = _bool("RERANK_PRELOAD", False)
# "Not found" gates. Cosine distance = 1 - cosine similarity (0 is identical).
MAX_DISTANCE = _float("RAG_MAX_DISTANCE", 0.55)
# Reranker relevance (sigmoid of the logit, 0-1) the best chunk must reach.
RERANK_MIN_SCORE = _float("RERANK_MIN_SCORE", 0.02)

# ── Step 7: answer ───────────────────────────────────────────────
GEN_PROVIDER = _env("GEN_PROVIDER", "gemini")
ANSWER_MODEL = _env("ANSWER_MODEL", "gemini-2.5-flash")
ANSWER_TEMPERATURE = _float("ANSWER_TEMPERATURE", 0.2)
ROUTER_MODEL = _env("ROUTER_MODEL", "gemini-2.5-flash")
VISION_MODEL = _env("VISION_MODEL", "gemini-2.5-flash")

NOT_FOUND_MESSAGE = "Not found in your documents."
