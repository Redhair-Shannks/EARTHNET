<div align="center">

# 🌿 PrithviNet

**AI-powered environmental monitoring and compliance for India's pollution control boards**

One platform where state boards, regional officers, industries and citizens share the same live picture
of air, water and noise pollution, plus a document assistant that answers questions from permits and
reports with page citations.

![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933?logo=nodedotjs&logoColor=white)
![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![Python 3.10–3.12](https://img.shields.io/badge/Python-3.10%E2%80%933.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-47A248?logo=mongodb&logoColor=white)
![Gemini](https://img.shields.io/badge/Google-Gemini-4285F4?logo=google&logoColor=white)

[**▶ Watch the demo**](docs/media/prithvinet-demo.mp4) ·
[**Run it free on your laptop**](demo/README.md) ·
[**Document assistant internals**](pollution%20chatbot/README.md)

</div>

![PrithviNet demo: regional officer, industry, citizen and state admin views](docs/media/prithvinet-demo.gif)

<p align="center"><sub>An 80-second tour, sped up: regional officer → industry → citizen → state admin.
<a href="docs/media/prithvinet-demo.mp4">Full-quality MP4</a>.</sub></p>

---

## Contents

- [What it does](#what-it-does)
- [Highlights](#highlights)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Demo accounts](#demo-accounts)
- [Document assistant (RAG)](#document-assistant-rag)
- [Project structure](#project-structure)
- [Configuration](#configuration)
- [API reference](#api-reference)
- [AI modules, scheduled jobs and roles](#ai-modules-scheduled-jobs-and-roles)
- [Testing](#testing)
- [Deploying](#deploying)
- [Re-recording the demo video](#re-recording-the-demo-video)

---

## What it does

| Who | What they get |
|-----|---------------|
| **State administrator** | Every region at a glance: industries, alerts, compliance, citizen complaints, user and region management, policy simulation. |
| **Regional officer** | A live map of stations and industries in their district, compliance scores and AI insights per industry, approval of new industries, notices, complaints and an assistant that answers from the database and uploaded documents. |
| **Industry** | Its own dashboard: submit monitoring reports, see warnings, a 14-day compliance trend and AI violation risk, upload permits and reports, and ask questions about them. |
| **Citizen** | Air quality near them, a 72-hour forecast, the industries around them and a way to report pollution. |

## Highlights

- **Document assistant with citations.** Upload PDFs, Word files, scans or phone photos. Ask in plain
  language and get answers that cite the file, page and passage (`[S1]`), or a plain "Not found in your
  documents" instead of a guess. Each industry only ever searches its own files.
- **Reads hard documents.** Tesseract OCR in English and Hindi, table extraction, phone-photo
  straightening, and a vision model for pages OCR cannot read.
- **Routes questions.** Number questions ("average PM2.5 last month") go to MongoDB; questions about
  permits and reports go to the documents; some go to both.
- **Compliance engine.** Daily reports are checked against limits, violations and alerts are raised
  automatically, and compliance scores are recalculated every night.
- **AI modules with fallbacks.** Pollution attribution, violation risk, 72-hour forecasts, inspection
  priorities and a "what-if" emissions simulator. Each has a heuristic fallback, so the app works without
  the ML service.
- **Free to demo.** Two scripts run everything on one Windows laptop and print a public `https://` link,
  with no paid hosting ([demo/README.md](demo/README.md)).

## Architecture

```mermaid
flowchart LR
    U["Browser<br/>React 18 + Tailwind"] -->|"HTTPS, JWT"| E["Express API · port 5000<br/>also serves the React build"]
    E --> M[("MongoDB<br/>users, industries, reports,<br/>alerts, upload records")]
    E -->|"X-Internal-Token"| P["FastAPI service · 127.0.0.1:8000<br/>chatbot + document RAG"]
    P --> M
    P --> C[("Chroma + BM25<br/>document index")]
    P --> G["Google Gemini<br/>embeddings, answers, routing, vision"]
    E --> X["Open-Meteo · OpenAQ<br/>air-quality data"]
    T["Free tunnel<br/>Cloudflare / localhost.run"] -.->|"public https link (demo)"| E
```

- **Express** (`backend/`) owns users, roles and data, checks every request's JWT and role, stores
  uploads, and serves the built React app, so a deployment needs only one public port.
- **The Python service** (`pollution chatbot/backend/`) listens only on the local machine. It accepts calls
  from Express that carry the shared `RAG_SERVICE_TOKEN`, and works out what the caller may see from the
  user's role (an industry sees its own documents, an officer their region, an admin everything).
- **Uploads** are written by Express and read by the Python service from the same folder, so both run on
  the same machine or share a disk.

## Quick start

### Option A: one command on Windows (recommended for a demo)

```powershell
powershell -ExecutionPolicy Bypass -File demo\setup.ps1 -Seed     # once: installs, builds, loads demo data
powershell -ExecutionPolicy Bypass -File demo\start.ps1 -Public   # each time: app + public https link
```

Before that, put a free Gemini key and a MongoDB address (Atlas free tier or local) in `backend\.env`.
[demo/README.md](demo/README.md) walks through every step, including a five-minute demo script. `-Seed`
replaces whatever is in that database with demo data.

### Option B: run each part yourself (any OS)

**Prerequisites:** Node.js 18+, Python 3.10–3.12, MongoDB (local or Atlas), and optionally
[Tesseract](https://github.com/tesseract-ocr/tesseract) with the Hindi pack for scans.

```bash
# 1. Express API
cd backend
cp .env.example .env          # set MONGODB_URI, JWT_SECRET, GEMINI_API_KEY, RAG_SERVICE_TOKEN
npm install
npm run seed                  # demo data: 3 regions, 5 industries, 30 days of reports (wipes the database)
npm run dev                   # http://localhost:5000

# 2. Chatbot + document service (new terminal)
cd "pollution chatbot/backend"
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env          # same RAG_SERVICE_TOKEN as backend/.env; MONGO_URI; GEMINI_API_KEY
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. React app (new terminal)
cd frontend
npm install
npm start                     # http://localhost:3000, calls the API through the dev proxy
```

For a single-port setup, run `npm run build` in `frontend/`: Express then serves the app at
`http://localhost:5000`.

## Demo accounts

Created by `npm run seed` / `setup.ps1 -Seed`. **These passwords are public, so don't use the seed on a
real deployment.**

| Role | Email | Password |
|------|-------|----------|
| State administrator | admin@prithvinet.gov.in | Admin@1234 |
| Regional officer (Chhattisgarh) | officer.chhattisgarh@prithvinet.gov.in | Officer@1234 |
| Regional officer (Mumbai) | officer.mumbai@prithvinet.gov.in | Officer@1234 |
| Industry (Raipur Steel Corp) | manager@steelcorp.com | Industry@1234 |
| Industry (Bilaspur Chemical Works) | admin@chemworks.com | Industry@1234 |
| Citizen | amit.kumar@gmail.com | Citizen@1234 |

The login page also has one-click "Quick demo access" buttons. A sample permit to upload is in
[demo/sample-documents](demo/sample-documents).

## Document assistant (RAG)

```mermaid
flowchart LR
    A["Upload<br/>PDF · DOCX · JPG · PNG · TIFF · HEIC"] --> B["Extract<br/>PyMuPDF · pdfplumber tables<br/>Tesseract OCR eng+hin · vision model"]
    B --> C["Chunk<br/>~500 tokens, page-aware"]
    C --> D["Embed<br/>gemini-embedding-001 (768-d)"]
    D --> I[("Chroma + BM25")]
    Q["Question"] --> R{"Router"}
    R -->|numbers| DB[("MongoDB")]
    R -->|documents| H["Hybrid search<br/>vectors + keywords, RRF"]
    I --> H
    H --> K["Cross-encoder rerank<br/>keep top 5"]
    K --> GATE{"Relevant enough?"}
    GATE -->|no| NF["Not found in your documents"]
    GATE -->|yes| ANS["Gemini answer<br/>with [S1]–[S5] citations"]
```

1. **Upload.** Express checks the file type by its content, removes duplicates by SHA-256, stores it, and
   returns at once (202). The Documents page shows *Processing*, then *Ready* or the reason it failed.
2. **Extract.** Text PDFs are read directly, with tables kept as tables. Scanned pages and photos go through
   OCR (photos are first rotated and flattened). Pages OCR cannot read go to Gemini's vision model.
3. **Index.** Page-aware chunks of about 500 tokens are embedded with `gemini-embedding-001` and stored in
   Chroma, with a BM25 keyword index beside it. A new version of a file replaces the old chunks.
4. **Answer.** Questions are searched both ways and the results merged (reciprocal rank fusion). A
   multilingual cross-encoder reranks them: `bge-reranker-v2-m3` on a GPU, a small mMiniLM model on a CPU.
   If nothing is relevant enough the assistant says so; otherwise Gemini (`gemini-3.6-flash`) answers from
   the top five chunks and cites them.

Setup, every setting, the tests and the retrieval evaluation tools are in
[pollution chatbot/README.md](pollution%20chatbot/README.md).

## Project structure

```
EARTHNET/
├── backend/                     Express API (Node.js)
│   ├── config/                  MongoDB connection, role → permission map
│   ├── controllers/             Route handlers (auth, reports, documents, assistant, ...)
│   ├── middleware/              JWT auth, role guards, uploads, errors
│   ├── models/                  Mongoose schemas: User, Industry, MonitoringReport, UploadedDocument, ...
│   ├── routes/                  /api/v1/* routers
│   ├── services/                Compliance checks, AI modules, Gemini insights, cron jobs, RAG client
│   ├── utils/seed.js            Demo data
│   └── server.js                Entry point; also serves frontend/build
├── frontend/                    React 18 + Tailwind + Leaflet + Recharts
│   └── src/
│       ├── pages/               admin/, officer/, industry/, citizen/, auth/, DocumentsPage, ChatbotPage
│       ├── components/          Layout, maps, charts, simulation, alerts
│       ├── context/             Auth
│       └── services/api.js      All API calls
├── pollution chatbot/backend/   FastAPI service (Python)
│   ├── app/api/                 /chat (database chatbot), /assistant/ask, /rag/* (ingest, search, health)
│   ├── app/rag/                 extract, chunker, store, retriever, reranker, router, generator
│   ├── app/services/            Database question → MongoDB query → answer
│   ├── scripts/                 Retrieval evaluation and reranker calibration
│   └── tests/                   pytest suite
├── demo/                        Free laptop demo: setup.ps1, start.ps1, record_demo.py, sample PDF
└── docs/media/                  Demo video and GIF
```

## Configuration

**`backend/.env`** (template: [backend/.env.example](backend/.env.example))

| Variable | Needed | Purpose |
|----------|--------|---------|
| `MONGODB_URI` | yes | MongoDB connection string, including the database name |
| `JWT_SECRET` | yes | Signs login tokens; use a long random value |
| `GEMINI_API_KEY` | for AI features | Report insights; also passed to the Python service by `demo\start.ps1` |
| `RAG_SERVICE_URL`, `AI_SERVICE_URL` | yes | Where the Python service listens (default `http://127.0.0.1:8000`) |
| `RAG_SERVICE_TOKEN` | yes | Shared secret; must match the Python service's |
| `PORT`, `BIND_HOST` | no | Port (5000) and interface; `127.0.0.1` keeps it off the local network |
| `NODE_ENV` | no | `production` hides stack traces in error replies |
| `UPLOAD_DIR`, `MAX_UPLOAD_MB` | no | Upload folder (default `backend/uploads`) and size limit (25 MB) |
| `JWT_EXPIRES_IN`, `ASSISTANT_RATE_PER_MIN`, `GEMINI_MODEL` | no | Token lifetime, assistant rate limit, insights model |
| `OPENAQ_API_KEY`, `OPENMETEO_BASE_URL` | no | External air-quality sources; both fall back to mock data |

**`pollution chatbot/backend/.env`**: `MONGO_URI`, `GEMINI_API_KEY`, `RAG_SERVICE_TOKEN`, plus optional OCR,
model and retrieval settings, all listed in [its README](pollution%20chatbot/README.md).

**Frontend** (build-time, optional): `REACT_APP_API_URL` (default `/api/v1`), `REACT_APP_MAP_TILE_URL` and
`REACT_APP_MAP_ATTRIBUTION` (map tiles; the default is OpenStreetMap, darkened to fit the theme),
`REACT_APP_MAPBOX_TOKEN` (water simulation), and `REACT_APP_GOOGLE_AQI_KEY` (live AQI layer).

## API reference

All endpoints are under `/api/v1`. "Officer+" means regional officer or state admin.

| Method | Endpoint | Access | Notes |
|--------|----------|--------|-------|
| POST | `/auth/signup`, `/auth/login` | Public | Industries register as *pending* until an officer approves them |
| GET | `/pollution/map`, `/pollution/summary` | Public | Map layers and headline numbers |
| GET | `/industries` | Public | |
| PATCH | `/industries/:id/approve` | Officer+ | |
| POST / GET | `/reports` | Industry+ / Officer+ | Daily air, water and noise readings |
| POST | `/complaints` | Public | |
| GET | `/ai/forecast/air` | Public | 72-hour forecast |
| GET | `/ai/compliance-risk` | Signed in | Violation probability for the next 24 h |
| GET | `/ai/attribution`, `/ai/inspection-optimization` | Officer+ | |
| POST | `/ai/simulation/run` | Officer+ | Emission-reduction "what-if" |
| POST | `/documents` | Industry+ | Multipart upload; returns 202 while processing |
| GET | `/documents`, `/documents/:id`, `/documents/:id/file` | Industry+ | Own industry, own region, or all |
| PUT | `/documents/:id` | Industry+ | Upload a new version; old chunks are replaced |
| POST | `/documents/:id/reprocess` | Industry+ | Retry a failed upload |
| DELETE | `/documents/:id` | Industry+ | |
| POST | `/assistant/ask` | Industry+ | Routed to the database, the documents, or both |
| GET | `/assistant/health` | Officer+ | Index, reranker and OCR status |

## AI modules, scheduled jobs and roles

| AI module | Endpoint | What it does |
|-----------|----------|--------------|
| Pollution attribution | `GET /ai/attribution` | Finds the likely source when readings spike |
| Compliance risk | `GET /ai/compliance-risk` | Predicts the chance of a violation in the next 24 h |
| Digital-twin simulation | `POST /ai/simulation/run` | Models an emission cut and its effect on AQI |
| 72-hour forecast | `GET /ai/forecast/air` | Multi-step air-quality prediction |
| Inspection optimizer | `GET /ai/inspection-optimization` | Ranks industries by inspection priority |

| Scheduled job | When | What it does |
|---------------|------|--------------|
| Missing-report check | 10 PM daily | Alerts for industries that did not report |
| Station sync | Every 2 hours | Refreshes station readings from OpenAQ |
| Compliance scores | Midnight daily | Recalculates each industry's score from its last 30 days |

| Role | Scope | Can |
|------|-------|-----|
| `super_admin` | Whole state | Manage regions, officers and limits; run simulations; see everything |
| `regional_officer` | Their region | Review reports, approve industries, issue notices, inspect |
| `industry` | Own facility | Submit reports, see compliance risk, upload and query its documents |
| `citizen` | Public | View maps and forecasts, file complaints |

## Testing

```bash
cd "pollution chatbot/backend"
python -m pytest tests -q                                   # 41 tests, including real-Tesseract OCR tests
python scripts/eval_retrieval.py --sweep                    # hit rate, MRR and gate thresholds on your documents
python scripts/calibrate_reranker.py                        # reranker not-found threshold on a built-in corpus
```

The OCR tests skip themselves when Tesseract, its Hindi pack or OpenCV is missing.

## Deploying

- **Free demo:** [demo/README.md](demo/README.md). It runs on your laptop and is shared through a free
  Cloudflare quick tunnel, or localhost.run when a network blocks Cloudflare's. The link changes on each
  start and lasts while the window is open.
- **Always on:** any VM with about 4 GB RAM (the reranker and OCR are the heavy parts) runs the same three
  pieces. Keep the Python service private, run Express with `NODE_ENV=production`, and keep
  `backend/uploads` and `pollution chatbot/backend/data` on persistent disk.
- **Before going public:** don't load the seed data (its passwords are in this README), set a strong
  `JWT_SECRET` and `RAG_SERVICE_TOKEN`, and note that Gemini's free tier may use your prompts to improve
  Google's products.

## Re-recording the demo video

The video and GIF above come from [demo/record_demo.py](demo/record_demo.py), which drives the running app
with captions. They were recorded without a Gemini key, so they skip the document Q&A. With a key in
`backend/.env`, the same script also uploads the sample permit and asks about it:

```bash
pip install playwright imageio-ffmpeg && python -m playwright install ffmpeg
python demo/record_demo.py              # writes docs/media/prithvinet-demo.mp4 and .gif
```
