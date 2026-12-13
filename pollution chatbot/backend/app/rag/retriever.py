"""
Step 6: search.

1. Dense: embed the question (RETRIEVAL_QUERY) and ask Chroma for the nearest
   chunks inside the user's scope.
2. Sparse: BM25 over the same chunks and the same scope. It catches exact
   codes (SO2, PM2.5, consent order numbers) that dense search can miss.
3. Merge the two ranked lists with Reciprocal Rank Fusion: each list gives a
   chunk 1 / (60 + rank) points. Ranks, not scores, because BM25 scores and
   cosine distances are on different scales.
4. The cross-encoder rereads the shortlist with the question and keeps 5.
5. If even the best chunk is too far from the question, report not found
   instead of letting the model guess.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np

from app.rag import config
from app.rag.providers import get_embedder
from app.rag.reranker import get_reranker, min_score
from app.rag.store import get_store

_pool = ThreadPoolExecutor(max_workers=4)


def rrf_merge(ranked_lists, k=config.RRF_K):
    """Reciprocal Rank Fusion of several ranked id lists -> [(id, score)], best first."""
    scores = {}
    for ranked in ranked_lists:
        for rank, cid in enumerate(ranked, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def rerank_candidates(reranker):
    """How many fused candidates the reranker reads (RERANK_CANDIDATES, else by device)."""
    if config.RERANK_CANDIDATES > 0:
        return config.RERANK_CANDIDATES
    return 10 if getattr(reranker, "device", "cuda") == "cpu" else 20


@dataclass
class SearchResult:
    chunks: list = field(default_factory=list)
    found: bool = False
    best_distance: float = None
    top_rerank_score: float = None
    reranked: bool = False
    dense_hits: int = 0
    keyword_hits: int = 0
    timings_ms: dict = field(default_factory=dict)


def search(question, scope, top_k=None):
    top_k = top_k or config.TOP_K
    store = get_store()
    t0 = time.perf_counter()

    # Embedding (an API call) and BM25 (local) run in parallel.
    q_future = _pool.submit(get_embedder().embed_query, question)
    kw_future = _pool.submit(store.keyword_search, question, scope, config.BM25_CANDIDATES)
    q_vec = np.asarray(q_future.result(), dtype=np.float32)
    keyword = kw_future.result()
    dense = store.dense_search(q_vec, scope, config.DENSE_CANDIDATES)
    t1 = time.perf_counter()

    result = SearchResult(dense_hits=len(dense), keyword_hits=len(keyword))
    dense_rank = {cid: i for i, (cid, _) in enumerate(dense, start=1)}
    kw_rank = {cid: i for i, (cid, _) in enumerate(keyword, start=1)}
    fused = rrf_merge([[cid for cid, _ in dense], [cid for cid, _ in keyword]])
    rrf = dict(fused)
    reranker = get_reranker() if fused else None
    shortlist = store.get_chunks([cid for cid, _ in fused[:rerank_candidates(reranker)]])

    for chunk in shortlist:
        # Vectors are normalised, so cosine similarity is the dot product.
        chunk["distance"] = float(1.0 - np.dot(q_vec, chunk.pop("embedding")))
        chunk["dense_rank"] = dense_rank.get(chunk["id"])
        chunk["bm25_rank"] = kw_rank.get(chunk["id"])
        chunk["rrf_score"] = rrf[chunk["id"]]
        chunk["rerank_score"] = None
    t2 = time.perf_counter()

    if reranker is not None and shortlist:
        scores = reranker.score(question, [c["text"] for c in shortlist])
        for chunk, score in zip(shortlist, scores):
            chunk["rerank_score"] = float(score)
        shortlist.sort(key=lambda c: c["rerank_score"], reverse=True)
        result.reranked = True
    t3 = time.perf_counter()

    result.chunks = shortlist[:top_k]
    if result.chunks:
        result.best_distance = min(c["distance"] for c in result.chunks)
        close_enough = result.best_distance <= config.MAX_DISTANCE
        if result.reranked:
            result.top_rerank_score = result.chunks[0]["rerank_score"]
            result.found = close_enough and result.top_rerank_score >= min_score(reranker)
        else:
            result.found = close_enough
    result.timings_ms = {
        "retrieve": round((t1 - t0) * 1000),
        "fuse": round((t2 - t1) * 1000),
        "rerank": round((t3 - t2) * 1000),
    }
    return result
