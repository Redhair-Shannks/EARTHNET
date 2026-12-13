"""
Document RAG endpoints. Only Express calls these: every request must carry the
shared X-Internal-Token, because the access scope in the body is trusted.
Express builds that scope from the logged-in user's token, never from the
browser.
"""

import hmac
import logging
from typing import List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.rag import config

log = logging.getLogger("rag.api")


def require_internal(x_internal_token: Optional[str] = Header(default=None)):
    if not config.INTERNAL_TOKEN:
        raise HTTPException(503, "RAG_SERVICE_TOKEN is not set on the chatbot service")
    if not hmac.compare_digest(x_internal_token or "", config.INTERNAL_TOKEN):
        raise HTTPException(401, "Invalid internal token")


router = APIRouter(dependencies=[Depends(require_internal)])


class Scope(BaseModel):
    role: Literal["super_admin", "regional_officer", "industry"]
    industry_id: Optional[str] = None
    region_id: Optional[str] = None
    doc_ids: Optional[List[str]] = None

    def as_filter(self):
        """Fail closed: a scoped role without its id sees nothing rather than everything."""
        if self.role == "industry":
            if not self.industry_id:
                raise HTTPException(403, "Industry account has no industry_id")
            return {"role": self.role, "industry_id": self.industry_id, "doc_ids": self.doc_ids}
        if self.role == "regional_officer":
            if not self.region_id:
                raise HTTPException(403, "Regional officer has no region_id")
            return {"role": self.role, "region_id": self.region_id, "doc_ids": self.doc_ids}
        return {"role": self.role, "doc_ids": self.doc_ids}


class IngestRequest(BaseModel):
    doc_id: str
    file_path: str
    industry_id: str
    region_id: Optional[str] = None
    filename: str = ""


class SearchRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    scope: Scope
    top_k: Optional[int] = Field(default=None, ge=1, le=20)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    scope: Scope
    allow_database: bool = False
    route: Optional[Literal["database", "documents", "both"]] = None


@router.post("/rag/ingest", status_code=202)
def ingest(req: IngestRequest, background: BackgroundTasks):
    from app.rag.ingest import ingest_document, resolve_upload_path

    try:
        path = resolve_upload_path(req.file_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not path.is_file():
        raise HTTPException(400, "File not found on the shared upload folder")
    background.add_task(ingest_document, req.doc_id, str(path), req.industry_id, req.region_id, req.filename)
    return {"doc_id": req.doc_id, "status": "processing"}


@router.delete("/rag/documents/{doc_id}")
def delete_document(doc_id: str):
    from app.rag.store import get_store

    get_store().delete_document(doc_id)
    return {"doc_id": doc_id, "deleted": True}


@router.post("/rag/search")
def search_chunks(req: SearchRequest):
    """Retrieval only, no generation: for debugging and the evaluation script."""
    from app.rag.retriever import search

    try:
        result = search(req.question, req.scope.as_filter(), top_k=req.top_k)
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("Search failed")
        raise HTTPException(502, f"Search failed: {exc}")
    return {
        "found": result.found,
        "best_distance": result.best_distance,
        "top_rerank_score": result.top_rerank_score,
        "reranked": result.reranked,
        "timings_ms": result.timings_ms,
        "chunks": [
            {k: v for k, v in c.items() if k != "embedding"} for c in result.chunks
        ],
    }


@router.post("/assistant/ask")
def assistant_ask(req: AskRequest):
    from app.rag.assistant import ask

    scope = req.scope.as_filter()
    try:
        return ask(req.question, scope, allow_database=req.allow_database, force_route=req.route)
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("Assistant failed")
        raise HTTPException(502, f"The assistant could not answer: {exc}")


@router.get("/rag/health")
def health():
    from app.rag import extract, reranker
    from app.rag.retriever import rerank_candidates
    from app.rag.store import get_store

    info = {"embed_model": None, "chunks": None, "store_error": None}
    try:
        store = get_store()
        info.update(embed_model=store.embedder_name, chunks=store.count(), bm25_chunks=len(store.keyword))
    except Exception as exc:
        info["store_error"] = str(exc)
    loaded = reranker._reranker
    info.update(
        reranker_enabled=config.RERANK_ENABLED,
        reranker_model=getattr(loaded, "name", None) or config.RERANK_MODEL or "(chosen by device on first use)",
        reranker_loaded=loaded is not None,
        reranker_device=getattr(loaded, "device", None),
        reranker_min_score=reranker.min_score(loaded) if loaded is not None else config.RERANK_MIN_SCORE,
        rerank_candidates=rerank_candidates(loaded) if loaded is not None else config.RERANK_CANDIDATES or None,
        max_distance=config.MAX_DISTANCE,
        tesseract=extract.tesseract_available(),
        answer_model=config.ANSWER_MODEL,
        chunk_tokens=config.CHUNK_TOKENS,
        top_k=config.TOP_K,
    )
    return info
