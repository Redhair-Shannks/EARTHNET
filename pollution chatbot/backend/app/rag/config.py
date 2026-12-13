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
def _find_tesseract():
    """tesseract on PATH, else the Windows installer's usual folders (it does not add itself to PATH)."""
    import shutil

    if shutil.which("tesseract"):
        return ""
    for folder in (os.getenv("ProgramFiles"), os.getenv("ProgramFiles(x86)"),
                   os.path.join(os.getenv("LOCALAPPDATA", ""), "Programs")):
        candidate = os.path.join(folder or "", "Tesseract-OCR", "tesseract.exe")
        if folder and os.path.isfile(candidate):
            return candidate
    return ""


TESSERACT_CMD = _env("TESSERACT_CMD", "") or _find_tesseract()  # e.g. C:\Program Files\Tesseract-OCR\tesseract.exe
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
# Shortlist the reranker reads. 0 (default): 20 on a GPU, 10 on a CPU, where each chunk
# costs about 0.3 s even with the small model.
RERANK_CANDIDATES = _int("RERANK_CANDIDATES", 0)
TOP_K = _int("TOP_K", 5)
RERANK_ENABLED = _bool("RERANK_ENABLED", True)
# Both defaults are multilingual, so they read the Hindi that OCR produces. bge-reranker-v2-m3
# (568M parameters) is the more accurate, but on a laptop CPU it needs about a minute for 20
# chunks of 500 tokens; without a GPU the default is the small mMiniLM cross-encoder instead.
# Set RERANK_MODEL to choose either way.
RERANK_MODEL_GPU = "BAAI/bge-reranker-v2-m3"
RERANK_MODEL_CPU = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
RERANK_MODEL = _env("RERANK_MODEL", "")  # empty: picked by device when the reranker loads
RERANK_MAX_LENGTH = _int("RERANK_MAX_LENGTH", 512)
RERANK_BATCH_SIZE = _int("RERANK_BATCH_SIZE", 8)
# Load the reranker when the service starts instead of on the first question.
RERANK_PRELOAD = _bool("RERANK_PRELOAD", False)
# "Not found" gates. Cosine distance = 1 - cosine similarity (0 is identical).
MAX_DISTANCE = _float("RAG_MAX_DISTANCE", 0.55)
# Reranker relevance (sigmoid of the logit, 0-1) the best chunk must reach. Each model scores on
# its own scale, so unset means the calibrated value for the loaded model (reranker.py).
RERANK_MIN_SCORE = float(_env("RERANK_MIN_SCORE", "")) if _env("RERANK_MIN_SCORE", "") else None

# ── Step 7: answer ───────────────────────────────────────────────
GEN_PROVIDER = _env("GEN_PROVIDER", "gemini")
# The design named Gemini 2.5 Flash, which Google retired on 1 Dec 2026 (requests now go to
# gemini-3.5-flash-lite). Defaults are current stable models; all three are overridable.
ANSWER_MODEL = _env("ANSWER_MODEL", "gemini-3.6-flash")
ROUTER_MODEL = _env("ROUTER_MODEL", "gemini-3.5-flash-lite")  # fast: thinks minimally by default
VISION_MODEL = _env("VISION_MODEL", "gemini-3.6-flash")
# Only Gemini 1.x/2.x use it; Gemini 3+ ignores sampling settings (see providers.py).
ANSWER_TEMPERATURE = _float("ANSWER_TEMPERATURE", 0.2)

NOT_FOUND_MESSAGE = "Not found in your documents."
