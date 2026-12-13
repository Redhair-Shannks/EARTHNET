# Pollution Chatbot (Industrial Compliance Copilot + Document Assistant)

This FastAPI service answers questions in PrithviNet two ways:

- **Database path** (the original chatbot): Gemini writes MongoDB queries from the schema and live
  region/industry names, the service runs them, and Gemini reasons over the rows.
- **Document path** (RAG): answers from files that industries upload (PDF, DOCX, scans, phone photos),
  with `[S1]`–`[S5]` citations to the file and page, or "Not found in your documents".

A router (one Gemini call) sends each question to the database, the documents, or both, and every
question ends in one Gemini answer step.

The chatbot is in the **Officer** and **Super Admin** sidebars (**Chatbot**). Industries get
**Documents** and **Ask Documents**. Everyone with access uploads under **Documents**.

```
Ingestion (once per document)
  Upload (Express: save, SHA-256 dedup, Mongo record "processing", HTTP 202)
    -> Extract text (PyMuPDF; Tesseract eng+hin for scans; pdfplumber tables; VLM for hard pages/photos)
    -> Chunk (~500 tokens, 50 overlap, headings/paragraphs/sentences; tables whole)
    -> Embed (gemini-embedding-001, 768 dims, RETRIEVAL_DOCUMENT, normalised)
    -> Index (Chroma HNSW cosine + BM25 over the same chunks) -> Mongo record "ready"

Every question
  Express builds the access scope from the user's token -> Router (database | documents | both)
    database:  question -> MongoDB queries -> rows
    documents: Chroma + BM25 (scoped) -> RRF -> bge-reranker-v2-m3 -> best 5 -> distance gate
  -> Answer: Gemini 2.5 Flash, temperature 0.2, cites [S1]-[S5] (and [DB] for rows)
  -> Citation check: unknown [Sx] removed, numbers not in the cited chunks flagged
```

## Where each step lives

| Step | Code |
|------|------|
| 1. Upload, SHA-256 dedup, status, 202 | `backend/controllers/documentsController.js`, `backend/models/UploadedDocument.js` |
| 2. Read the text | `app/rag/extract.py` |
| 3. Chunk | `app/rag/chunker.py` |
| 4. Embed (swappable provider) | `app/rag/providers.py` |
| 5. Store: Chroma + BM25 | `app/rag/store.py` |
| 6. Hybrid search, RRF, rerank, not-found gate | `app/rag/retriever.py`, `app/rag/reranker.py` |
| 7. Answer and citation check | `app/rag/generator.py` |
| Router and both paths | `app/rag/router.py`, `app/rag/assistant.py` |
| Background ingestion and Mongo status | `app/rag/ingest.py` |
| HTTP endpoints (internal token) | `app/api/rag.py` |
| Settings | `app/rag/config.py` |

## How to run

The frontend talks to Express (port 5000); Express talks to this service on **http://localhost:8000**.
Run both.

### 1. System tools

- **Tesseract OCR** with English and Hindi (`eng`, `hin`) for scans and photos.
  Windows: install from the UB Mannheim build and tick *Hindi* under additional languages, or copy
  `hin.traineddata` into `tessdata`. Set `TESSERACT_CMD` if `tesseract` is not on PATH.
  Without Tesseract, digital PDFs still work; scans go to the vision model if it is enabled.
- **LibreOffice** (optional) to convert DOCX to PDF so DOCX citations have page numbers. Without it,
  DOCX text is read with python-docx and cited as page 1.

### 2. Python setup (first time)

```bash
cd "pollution chatbot/backend"
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Mac/Linux
pip install -r requirements.txt
```

`torch` is only needed for the reranker. On a machine without a GPU, the CPU wheel is smaller:
`pip install torch --index-url https://download.pytorch.org/whl/cpu`. The first question downloads
`BAAI/bge-reranker-v2-m3` (about 2.2 GB) from Hugging Face; set `RERANK_PRELOAD=1` to load it at startup
instead. If the reranker cannot load, search keeps the RRF order and logs a warning.

### 3. Environment

Copy `.env.example` to `.env` in `pollution chatbot/backend/` and set:

- **MONGO_URI** – the same MongoDB as PrithviNet.
- **GEMINI_API_KEY** – Google Gemini API key.
- **RAG_SERVICE_TOKEN** – a long random secret. Put the **same value** in `backend/.env`.
  The document endpoints refuse every call without it, because they trust the access scope Express sends.

In `backend/.env` (Express) add `RAG_SERVICE_TOKEN` (same value) and, if the service is not on
localhost:8000, `RAG_SERVICE_URL`. Uploads are saved in `backend/uploads`; if you change `UPLOAD_DIR`,
set `RAG_UPLOAD_ROOT` here to the same absolute folder (ingestion only reads files under it).

### 4. Run

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Use a single worker: Chroma runs embedded in this process and the BM25 index is in memory. The index is
stored in `data/chroma/` and BM25 is rebuilt from it at startup. Check it with
`GET /rag/health` (through Express: `GET /api/v1/assistant/health`, officer or admin).

### 5. Use it

1. Start Express (`backend`) and the frontend.
2. Log in as an industry, open **Documents**, upload a PDF. It shows *Processing* and turns *Ready*.
3. Open **Ask Documents** (industry) or **Chatbot** (officer/admin) and ask about it. Click a citation
   to see the source, or the file name to open the original at that page.

## Access rules

Express builds the search scope from the logged-in user, never from the browser:

| Role | Documents it can list, open and search | Database path |
|------|------------------------------------------|---------------|
| `industry` | its own industry's | no (questions go to its documents) |
| `regional_officer` | its region's | yes |
| `super_admin` | all | yes |
| `citizen` | none | no |

The scope is applied inside both searches (Chroma `where` filter and the BM25 candidate set), so other
industries' chunks are never candidates.

## Settings

All in `app/rag/config.py`, each overridable from `.env`:

| Variable | Default | Meaning |
|----------|---------|---------|
| `CHUNK_TOKENS` / `CHUNK_OVERLAP_TOKENS` | 500 / 50 | chunk size and overlap (about 4 characters per token) |
| `EMBED_MODEL` / `EMBED_DIM` | gemini-embedding-001 / 768 | changing either needs a new `CHROMA_COLLECTION` and a re-index |
| `DENSE_CANDIDATES` / `BM25_CANDIDATES` | 30 / 30 | candidates from each search |
| `RERANK_CANDIDATES` / `TOP_K` | 20 / 5 | shortlist the reranker reads / chunks sent to Gemini |
| `RERANK_MODEL` | BAAI/bge-reranker-v2-m3 | multilingual (Hindi + English) cross-encoder |
| `RAG_MAX_DISTANCE` | 0.55 | cosine distance the best chunk must be within, else "not found" |
| `RERANK_MIN_SCORE` | 0.02 | reranker relevance (0–1) the best chunk must reach |
| `OCR_LANGUAGES` / `OCR_DPI` | eng+hin / 300 | Tesseract languages and render resolution |
| `OCR_MIN_CONFIDENCE` | 60 | pages below this mean word confidence go to the vision model |
| `VLM_FALLBACK_ENABLED` | 1 | send hard pages and text-free photos to Gemini |
| `ANSWER_MODEL` / `ANSWER_TEMPERATURE` | gemini-2.5-flash / 0.2 | answer step |
| `ROUTER_MODEL` | gemini-2.5-flash | router (runs without thinking for speed) |

The two "not found" thresholds are starting points. Tune them on your own documents with the evaluation
script below.

## Tests

```bash
cd "pollution chatbot/backend"
python -m pytest tests
```

The tests run the whole pipeline offline: a hashing embedder and a scripted generator replace Gemini,
Chroma runs in a temp folder. They cover extraction (digital PDF, headings, tables, DOCX), chunk size and
overlap, the RRF worked example, scoped search, re-upload without duplicates, not-found, the citation
check, the router fallback, the internal token, and the database-query safety checks.

## Evaluation

Write a golden set (about 50 real questions over real reports), one JSON object per line:

```json
{"question": "What is the PM10 limit for the kiln stack?", "scope": {"industry_id": "..."}, "expected": {"doc_id": "...", "page": 3, "contains": "50 mg/Nm3"}}
{"question": "Who won the football world cup?", "scope": {"industry_id": "..."}, "expect_not_found": true}
```

```bash
python -m scripts.eval_retrieval golden.jsonl             # hit rate@5, MRR, not-found accuracy
python -m scripts.eval_retrieval golden.jsonl --no-rerank # the same without the reranker
```

Every question is also logged to `logs/rag_queries.jsonl` (route, chunk ids, distances, reranker
scores, citation-check results, latency).

## Five checks before a demo

1. **Answer is in the file.** Upload a digital PDF, ask something it answers; open the cited page and
   confirm it holds the answer.
2. **Answer is not in the file.** The reply should be "Not found in your documents."
3. **A number question** ("average SO2 last month") as an officer: the answer is tagged *Database*.
4. **Re-upload and access.** Upload the same file again: it is skipped as a duplicate. Ask from a second
   industry's account: it gets "not found" and cannot open the file.
5. **A scan and a phone photo.** The Documents list shows which pages used OCR or the vision model, and
   any low-confidence warnings; check the numbers in the answer against the original.

## Database path safety

Queries written by Gemini are checked before they run: only the chatbot's collections, no `$out`,
`$merge`, `$where`, `$function` or `$accumulator`, `$lookup`/`$unionWith` only into allowed collections,
at most `DB_QUERY_MAX_ROWS` (200) rows and `DB_QUERY_MAX_TIME_MS` (5000 ms). The database path is not yet
filtered by region for officers; it has the same reach as before.

The original `POST /chat` endpoint (database path only, no auth) is unchanged for the standalone
`pollution chatbot/frontend`. The PrithviNet app now uses `POST /api/v1/assistant/ask` on Express.
