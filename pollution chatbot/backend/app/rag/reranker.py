"""
Cross-encoder reranker.

The embedding model encodes the question and each chunk separately; the
cross-encoder reads the question and one chunk together in a single pass, so
it can tell a chunk that answers the question from one that only shares its
words. It is too slow to run on every chunk, so it only sees the merged
shortlist from hybrid search (RERANK_CANDIDATES, default 20).

Default model: BAAI/bge-reranker-v2-m3, the multilingual BGE reranker, chosen
because OCR output includes Hindi. It runs locally: no per-query fee and no
chunk text sent to another service. RERANK_MODEL swaps it, e.g. for the
smaller English-only cross-encoder/ms-marco-MiniLM-L-6-v2.
"""

import logging
import threading

from app.rag import config

log = logging.getLogger("rag.reranker")


class CrossEncoderReranker:
    def __init__(self, model_name=config.RERANK_MODEL):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        self.name = model_name
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_name).to(self.device)
        if self.device == "cuda":
            self.model = self.model.half()
        self.model.eval()

    def score(self, query, passages):
        """Relevance of each passage to the query, 0 to 1 (sigmoid of the logit)."""
        torch = self.torch
        scores = []
        with torch.inference_mode():
            for start in range(0, len(passages), config.RERANK_BATCH_SIZE):
                batch = passages[start:start + config.RERANK_BATCH_SIZE]
                enc = self.tokenizer(
                    [query] * len(batch), batch, padding=True, truncation="only_second",
                    max_length=config.RERANK_MAX_LENGTH, return_tensors="pt",
                ).to(self.device)
                logits = self.model(**enc).logits.float()
                if logits.shape[-1] == 1:
                    probs = torch.sigmoid(logits.view(-1))
                else:  # two-label classifiers: probability of "relevant"
                    probs = torch.softmax(logits, dim=-1)[:, -1]
                scores.extend(probs.cpu().tolist())
        return scores


_reranker = None
_failed = False
_lock = threading.Lock()


def get_reranker():
    """The loaded reranker, or None if disabled or it cannot load (search then keeps RRF order)."""
    global _reranker, _failed
    if not config.RERANK_ENABLED or _failed:
        return None
    with _lock:
        if _reranker is None and not _failed:
            try:
                log.info("Loading reranker %s ...", config.RERANK_MODEL)
                _reranker = CrossEncoderReranker()
                log.info("Reranker ready on %s", _reranker.device)
            except Exception as exc:
                _failed = True
                log.warning("Reranker unavailable (%s); falling back to RRF order", exc)
        return _reranker


def set_reranker(reranker):
    global _reranker, _failed
    _reranker, _failed = reranker, False
