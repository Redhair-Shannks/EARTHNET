"""
Step 5: store chunks.

Chroma keeps each chunk's vector, text and metadata in an HNSW index with
cosine distance. A BM25 keyword index covers exactly the same chunks: it is
rebuilt from Chroma when the service starts and updated on every add/delete,
so the two searches always look at the same text.

Access control lives here too: every search takes a scope, and both indexes
only ever see chunks inside it (an industry sees its own documents, a regional
officer sees their region, an admin sees everything).
"""

import json
import logging
import re
import threading
import unicodedata
from collections import OrderedDict

import numpy as np

from app.rag import config
from app.rag.providers import get_embedder

log = logging.getLogger("rag.store")

TOKEN_RE = re.compile(r"[a-z0-9ऀ-ॿ]+(?:\.[0-9]+)?")
STOPWORDS = frozenset(
    "a an and are as at be by for from has have how in is it its of on or that the this to was were "
    "what when where which who why will with does did do our your their my me we you they i".split()
)


# OCR on scans often reads the letter O in pollutant names as a zero (S02, N0x).
# Mapping them back at index and query time lets a search for SO2 still find them.
OCR_ALIASES = {"s02": "so2", "n02": "no2", "c02": "co2", "n0x": "nox", "s0x": "sox", "pm1o": "pm10"}


def tokenize(text):
    """Lowercase word tokens; NFKC turns SO₂ into so2, and PM2.5 stays one token."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    return [OCR_ALIASES.get(t, t) for t in TOKEN_RE.findall(text) if t not in STOPWORDS]


def build_where(scope):
    """Chroma metadata filter for an access scope (None means everything)."""
    clauses = []
    if scope.get("industry_id"):
        clauses.append({"industry_id": str(scope["industry_id"])})
    if scope.get("region_id"):
        clauses.append({"region_id": str(scope["region_id"])})
    doc_ids = [str(d) for d in scope.get("doc_ids") or []]
    if doc_ids:
        clauses.append({"doc_id": {"$in": doc_ids}} if len(doc_ids) > 1 else {"doc_id": doc_ids[0]})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def _in_scope(meta, scope):
    if scope.get("industry_id") and meta.get("industry_id") != str(scope["industry_id"]):
        return False
    if scope.get("region_id") and meta.get("region_id") != str(scope["region_id"]):
        return False
    doc_ids = scope.get("doc_ids")
    if doc_ids and meta.get("doc_id") not in {str(d) for d in doc_ids}:
        return False
    return True


class KeywordIndex:
    """BM25 (rank_bm25) over the stored chunks, built per access scope and cached."""

    def __init__(self, cache_size=32):
        self._docs = {}  # chunk id -> (tokens, metadata)
        self._version = 0
        self._cache = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def add(self, ids, texts, metadatas):
        with self._lock:
            for cid, text, meta in zip(ids, texts, metadatas):
                self._docs[cid] = (tokenize(text), meta)
            self._invalidate()

    def remove_doc(self, doc_id):
        with self._lock:
            for cid in [cid for cid, (_, meta) in self._docs.items() if meta.get("doc_id") == doc_id]:
                del self._docs[cid]
            self._invalidate()

    def _invalidate(self):
        self._version += 1
        self._cache.clear()

    def __len__(self):
        return len(self._docs)

    def search(self, query, scope, k):
        from rank_bm25 import BM25Okapi

        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        key = json.dumps(
            {"i": scope.get("industry_id"), "r": scope.get("region_id"), "d": sorted(scope.get("doc_ids") or [])},
            sort_keys=True,
        )
        with self._lock:
            cached = self._cache.get(key)
            if cached is None:
                ids = [cid for cid, (tokens, meta) in self._docs.items() if tokens and _in_scope(meta, scope)]
                bm25 = BM25Okapi([self._docs[cid][0] for cid in ids]) if ids else None
                cached = (ids, bm25)
                self._cache[key] = cached
                if len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
            else:
                self._cache.move_to_end(key)
        ids, bm25 = cached
        if bm25 is None:
            return []
        scores = bm25.get_scores(q_tokens)
        order = np.argsort(scores)[::-1][:k]
        return [(ids[i], float(scores[i])) for i in order if scores[i] > 0]


class ChunkStore:
    def __init__(self, path=None, collection_name=None, embedder_name=None):
        import chromadb
        from chromadb.config import Settings

        self._lock = threading.RLock()
        path = path or config.CHROMA_DIR
        path.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False))
        self.embedder_name = embedder_name or get_embedder().name
        name = collection_name or config.CHROMA_COLLECTION
        try:
            self.collection = self.client.get_collection(name, embedding_function=None)
        except Exception:
            self.collection = self.client.create_collection(
                name,
                embedding_function=None,
                metadata={"hnsw:space": "cosine", "embed_model": self.embedder_name},
            )
        stored_model = (self.collection.metadata or {}).get("embed_model")
        if stored_model and stored_model != self.embedder_name and self.collection.count() > 0:
            raise RuntimeError(
                f"Chroma collection '{name}' was built with {stored_model} but the service now uses "
                f"{self.embedder_name}. Vectors from different models cannot be mixed: set CHROMA_COLLECTION "
                f"to a new name and re-index every document (POST /rag/reindex)."
            )
        self.keyword = KeywordIndex()
        self._load_keyword_index()

    def _load_keyword_index(self, page=1000):
        offset = 0
        while True:
            batch = self.collection.get(include=["documents", "metadatas"], limit=page, offset=offset)
            if not batch["ids"]:
                break
            self.keyword.add(batch["ids"], batch["documents"], batch["metadatas"])
            offset += len(batch["ids"])
        log.info("BM25 index loaded with %d chunks", len(self.keyword))

    # ── writes ──
    def replace_document(self, doc_id, chunks, embeddings):
        """Delete a document's old chunks, then add the new ones (no stale or duplicate text)."""
        doc_id = str(doc_id)
        with self._lock:
            self.delete_document(doc_id)
            if not chunks:
                return 0
            ids = [c["id"] for c in chunks]
            texts = [c["text"] for c in chunks]
            metas = [c["metadata"] for c in chunks]
            vectors = np.asarray(embeddings, dtype=np.float32).tolist()
            for start in range(0, len(ids), 1000):
                end = start + 1000
                self.collection.add(ids=ids[start:end], embeddings=vectors[start:end],
                                    documents=texts[start:end], metadatas=metas[start:end])
            self.keyword.add(ids, texts, metas)
            return len(ids)

    def delete_document(self, doc_id):
        doc_id = str(doc_id)
        with self._lock:
            self.collection.delete(where={"doc_id": doc_id})
            self.keyword.remove_doc(doc_id)

    # ── reads ──
    def count(self, doc_id=None):
        if doc_id is None:
            return self.collection.count()
        return len(self.collection.get(where={"doc_id": str(doc_id)}, include=[])["ids"])

    def dense_search(self, query_vector, scope, k):
        if self.collection.count() == 0:
            return []
        result = self.collection.query(
            query_embeddings=[np.asarray(query_vector, dtype=np.float32).tolist()],
            n_results=k,
            where=build_where(scope),
            include=["distances"],
        )
        return list(zip(result["ids"][0], result["distances"][0]))

    def keyword_search(self, query, scope, k):
        return self.keyword.search(query, scope, k)

    def get_chunks(self, ids):
        """Text, metadata and vector for each id, returned in the order asked."""
        if not ids:
            return []
        got = self.collection.get(ids=list(ids), include=["documents", "metadatas", "embeddings"])
        by_id = {
            cid: {"id": cid, "text": doc, "metadata": meta, "embedding": np.asarray(emb, dtype=np.float32)}
            for cid, doc, meta, emb in zip(got["ids"], got["documents"], got["metadatas"], got["embeddings"])
        }
        return [by_id[cid] for cid in ids if cid in by_id]


_store = None
_store_lock = threading.Lock()


def get_store():
    global _store
    with _store_lock:
        if _store is None:
            _store = ChunkStore()
        return _store


def set_store(store):
    global _store
    _store = store
