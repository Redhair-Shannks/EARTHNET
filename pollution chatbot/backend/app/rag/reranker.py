"""
Cross-encoder reranker.

The embedding model encodes the question and each chunk separately; the
cross-encoder reads the question and one chunk together in a single pass, so
it can tell a chunk that answers the question from one that only shares its
words. It is too slow to run on every chunk, so it only sees the merged
shortlist from hybrid search (RERANK_CANDIDATES: 20 on a GPU, 10 on a CPU).

Default model: multilingual, because OCR output includes Hindi. On a GPU,
BAAI/bge-reranker-v2-m3. On a CPU that model needs about a minute per
question (20 chunks x 512 tokens through 568M parameters), so the default
there is cross-encoder/mmarco-mMiniLMv2-L12-H384-v1, small enough to answer
in about a second. Both run locally: no per-query fee and no chunk text sent
to another service. RERANK_MODEL picks one explicitly.
"""

import logging
import threading

from app.rag import config

log = logging.getLogger("rag.reranker")

# The lowest top score that still counts as "found", per model, from
# scripts/calibrate_reranker.py: 18 answerable, 12 near-miss and 4 off-topic
# compliance questions, sweep rule from eval_retrieval.py (stay under half the lowest
# answerable score, then stop as many others as possible). Scores are not comparable
# across models. RERANK_MIN_SCORE overrides it; re-tune on your own documents.
CALIBRATED_MIN_SCORE = {
    # answerable 0.72-1.0; off-topic ~0; near misses 0.0001-0.83 -> 29/34 right, none refused
    "BAAI/bge-reranker-v2-m3": 0.3,
    # answerable 0.025-1.0; off-topic <= 0.05; near misses 0.004-0.97 -> 23/34 right, none refused
    "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1": 0.01,
}
FALLBACK_MIN_SCORE = 0.02


def default_model():
    if config.RERANK_MODEL:
        return config.RERANK_MODEL
    import torch

    return config.RERANK_MODEL_GPU if torch.cuda.is_available() else config.RERANK_MODEL_CPU


def min_score(reranker):
    """Top rerank score below which search reports "not found"."""
    if config.RERANK_MIN_SCORE is not None:
        return config.RERANK_MIN_SCORE
    return CALIBRATED_MIN_SCORE.get(getattr(reranker, "name", None), FALLBACK_MIN_SCORE)


class CrossEncoderReranker:
    def __init__(self, model_name=None):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        model_name = model_name or default_model()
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
                log.info("Loading reranker %s ...", default_model())
                _reranker = CrossEncoderReranker()
                log.info("Reranker %s ready on %s (not-found below %.3f)",
                         _reranker.name, _reranker.device, min_score(_reranker))
            except Exception as exc:
                _failed = True
                log.warning("Reranker unavailable (%s); falling back to RRF order", exc)
        return _reranker


def set_reranker(reranker):
    global _reranker, _failed
    _reranker, _failed = reranker, False
