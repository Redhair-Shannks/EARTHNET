"""
One entry point for every question: route it, run the database path, the
document path or both, and finish with a single Gemini answer step.
"""

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.rag import config
from app.rag.generator import answer_combined, answer_from_documents
from app.rag.retriever import search
from app.rag.router import route_question

log = logging.getLogger("rag.assistant")
_pool = ThreadPoolExecutor(max_workers=4)
_log_lock = threading.Lock()

DB_NOT_ALLOWED_NOTE = (
    "Questions about live readings, averages and rankings use the monitoring database, which is "
    "available to officers and admins. I searched your uploaded documents instead."
)


def _database_context(question):
    from app.services.database_path import fetch_database_context

    return fetch_database_context(question)


def _search_summary(result):
    return {
        "found": result.found,
        "best_distance": None if result.best_distance is None else round(result.best_distance, 4),
        "top_rerank_score": None if result.top_rerank_score is None else round(result.top_rerank_score, 4),
        "reranked": result.reranked,
        "dense_hits": result.dense_hits,
        "keyword_hits": result.keyword_hits,
        "timings_ms": result.timings_ms,
    }


def _log_query(record):
    """One JSON line per question: route, chunk ids and scores, latency."""
    try:
        config.QUERY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _log_lock, open(config.QUERY_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str, ensure_ascii=False) + "\n")
    except Exception as exc:
        log.warning("Could not write query log: %s", exc)


def ask(question, scope, allow_database=False, force_route=None):
    started = time.perf_counter()
    question = question.strip()
    routing = {"route": force_route, "reason": "requested by caller", "method": "forced"} if force_route \
        else route_question(question)
    route = routing["route"]
    notes = []

    if not allow_database and route in ("database", "both"):
        if route == "database":
            notes.append(DB_NOT_ALLOWED_NOTE)
        route = "documents"

    response = {"route": route, "routing": routing, "notes": notes, "sources": [], "cited": [],
                "checks": None, "not_found": False, "retrieval": None, "database": None}

    if route == "database":
        from app.services.llm_service import generate_reasoning

        db = _database_context(question)
        response["answer"] = generate_reasoning(question, db["data_context"], db["industry_mapping"])
        response["database"] = {"queries": db["queries"], "summary": db["summary"]}

    elif route == "documents":
        result = search(question, scope)
        response["retrieval"] = _search_summary(result)
        if not result.found:
            response["answer"] = config.NOT_FOUND_MESSAGE
            response["not_found"] = True
        else:
            response.update(answer_from_documents(question, result.chunks))

    else:  # both: run the two retrievals in parallel, then one answer step
        db_future = _pool.submit(_database_context, question)
        result = search(question, scope)
        db = db_future.result()
        response["retrieval"] = _search_summary(result)
        response["database"] = {"queries": db["queries"], "summary": db["summary"]}
        chunks = result.chunks if result.found else []
        response.update(answer_combined(question, db["data_context"], db["industry_mapping"], chunks))

    response["latency_ms"] = round((time.perf_counter() - started) * 1000)
    _log_query({
        "ts": datetime.now(timezone.utc).isoformat(),
        "question": question,
        "role": scope.get("role"),
        "route": route,
        "routing_method": routing.get("method"),
        "not_found": response["not_found"],
        "chunks": [{"id": s["chunk_id"], "distance": s["distance"], "rerank": s["rerank_score"]}
                   for s in response["sources"]],
        "retrieval": response["retrieval"],
        "checks": response["checks"],
        "latency_ms": response["latency_ms"],
    })
    return response
