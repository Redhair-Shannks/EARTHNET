"""
Model providers behind two small interfaces: an Embedder and a Generator.

Everything else in the pipeline calls only these, so swapping Gemini for a
self-hosted model (bge-m3 embeddings, an open LLM) touches this file and the
config, nothing else. If the embedding model changes, every document must be
re-embedded: the vector store refuses to mix models (see store.py).
"""

import os
import re
import threading
import time

import numpy as np

from app.rag import config


def normalise(vectors):
    """L2-normalise rows so cosine similarity equals the dot product."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[None, :]
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


def _with_retries(fn, attempts=4, base_delay=2.0):
    """Retry rate-limit and transient server errors with exponential backoff."""
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:  # the SDK raises several error types
            text = str(exc).lower()
            transient = any(s in text for s in ("429", "resource_exhausted", "503", "500", "unavailable", "deadline"))
            if not transient or attempt == attempts - 1:
                raise
            time.sleep(base_delay * (2 ** attempt))


# ── Gemini ───────────────────────────────────────────────────────

_gemini_client = None
_gemini_lock = threading.Lock()


def _gemini():
    global _gemini_client
    with _gemini_lock:
        if _gemini_client is None:
            from google import genai

            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is not set")
            _gemini_client = genai.Client(api_key=api_key)
        return _gemini_client


class GeminiEmbedder:
    """gemini-embedding-001 at 768 dimensions with retrieval task types."""

    def __init__(self, model=config.EMBED_MODEL, dim=config.EMBED_DIM):
        self.model = model
        self.dim = dim
        self.name = f"gemini:{model}:{dim}"

    def _embed(self, texts, task_type):
        from google.genai import types

        client = _gemini()
        out = []
        for start in range(0, len(texts), config.EMBED_BATCH_SIZE):
            batch = texts[start:start + config.EMBED_BATCH_SIZE]
            result = _with_retries(lambda: client.models.embed_content(
                model=self.model,
                contents=batch,
                config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dim),
            ))
            out.extend(e.values for e in result.embeddings)
        return normalise(out)

    def embed_documents(self, texts):
        return self._embed(list(texts), "RETRIEVAL_DOCUMENT")

    def embed_query(self, text):
        return self._embed([text], "RETRIEVAL_QUERY")[0]


class LocalEmbedder:
    """Self-hosted option, e.g. EMBED_MODEL=BAAI/bge-m3 (also handles Hindi)."""

    def __init__(self, model=config.EMBED_MODEL):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model)
        self.name = f"local:{model}"

    def embed_documents(self, texts):
        return normalise(self.model.encode(list(texts), batch_size=16, normalize_embeddings=True))

    def embed_query(self, text):
        return self.embed_documents([text])[0]


def takes_sampling_settings(model):
    """Gemini 1.x/2.x honour temperature and thinking_budget. From Gemini 3 on, Google
    ignores temperature/top_p/top_k (and plans to reject them) and sets thinking per
    model, so those settings are only sent to the older models."""
    return bool(re.match(r"^(models/)?gemini-[12]\.", model or ""))


class GeminiGenerator:
    def generate(self, prompt, *, model=None, temperature=None, system=None, json_mode=False, fast=False):
        from google.genai import types

        model = model or config.ANSWER_MODEL
        cfg = {}
        if takes_sampling_settings(model):
            cfg["temperature"] = config.ANSWER_TEMPERATURE if temperature is None else temperature
            if fast and "2.5-flash" in model:
                # Routing needs no reasoning trace; skipping it cuts latency and cost.
                cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        if system:
            cfg["system_instruction"] = system
        if json_mode:
            cfg["response_mime_type"] = "application/json"
        response = _with_retries(lambda: _gemini().models.generate_content(
            model=model, contents=prompt, config=types.GenerateContentConfig(**cfg),
        ))
        return response.text or ""

    def read_image(self, image_bytes, mime_type, prompt, *, model=None):
        from google.genai import types

        model = model or config.VISION_MODEL
        cfg = {"temperature": 0.0} if takes_sampling_settings(model) else {}
        response = _with_retries(lambda: _gemini().models.generate_content(
            model=model,
            contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime_type), prompt],
            config=types.GenerateContentConfig(**cfg),
        ))
        return response.text or ""


# ── Registry (tests swap these with fakes) ───────────────────────

_embedder = None
_generator = None


def get_embedder():
    global _embedder
    if _embedder is None:
        if config.EMBED_PROVIDER == "gemini":
            _embedder = GeminiEmbedder()
        elif config.EMBED_PROVIDER == "local":
            _embedder = LocalEmbedder()
        else:
            raise ValueError(f"Unknown EMBED_PROVIDER: {config.EMBED_PROVIDER}")
    return _embedder


def get_generator():
    global _generator
    if _generator is None:
        if config.GEN_PROVIDER != "gemini":
            raise ValueError(f"Unknown GEN_PROVIDER: {config.GEN_PROVIDER}")
        _generator = GeminiGenerator()
    return _generator


def set_embedder(embedder):
    global _embedder
    _embedder = embedder


def set_generator(generator):
    global _generator
    _generator = generator
