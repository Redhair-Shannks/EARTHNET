import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.chat import router as chat_router
from app.api.rag import router as rag_router
from app.rag import config as rag_config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


def _warm_up():
    """Load the Chroma/BM25 index (and the reranker if asked) without blocking startup."""
    try:
        from app.rag.store import get_store

        get_store()
    except Exception as exc:
        log.error("Document index not loaded: %s", exc)
    if rag_config.RERANK_PRELOAD:
        from app.rag.reranker import get_reranker

        get_reranker()


@asynccontextmanager
async def lifespan(app):
    if not rag_config.INTERNAL_TOKEN:
        log.warning("RAG_SERVICE_TOKEN is not set: document upload and search are disabled")
    threading.Thread(target=_warm_up, daemon=True).start()
    yield


app = FastAPI(
    title="Industrial Compliance Copilot",
    version="1.1",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(chat_router)
app.include_router(rag_router)


@app.get("/")
def root():
    return {
        "message": "Industrial Compliance Copilot running"
    }
