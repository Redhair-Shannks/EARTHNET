"""
Test fixtures: the whole pipeline runs offline. A hashing bag-of-words
embedder and a scripted generator stand in for Gemini; Chroma runs in a temp
folder; the reranker is a word-overlap fake unless a test loads a real one.
"""

import hashlib
import re
import sys
from pathlib import Path

import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.rag import config, providers, reranker as reranker_mod, store as store_mod  # noqa: E402
from app.rag.store import ChunkStore, tokenize  # noqa: E402


class FakeEmbedder:
    name = "fake:hash:512"

    def _vec(self, text):
        v = np.zeros(512, dtype=np.float32)
        for token in tokenize(text):
            v[int(hashlib.md5(token.encode()).hexdigest(), 16) % 512] += 1.0
        return v

    def embed_documents(self, texts):
        return providers.normalise([self._vec(t) for t in texts])

    def embed_query(self, text):
        return providers.normalise([self._vec(text)])[0]


class FakeGenerator:
    """Router calls get a fixed route; answer calls quote the first sentence of [S1]."""

    def __init__(self):
        self.route = "documents"
        self.answer_override = None
        self.prompts = []

    def generate(self, prompt, *, model=None, temperature=None, system=None, json_mode=False, fast=False):
        self.prompts.append({"prompt": prompt, "system": system, "json": json_mode})
        if json_mode:
            return '{"route": "%s", "reason": "test"}' % self.route
        if self.answer_override is not None:
            return self.answer_override
        match = re.search(r'<source id="S1"[^>]*>\n(.*?)\n</source>', prompt, re.S)
        if not match:
            return config.NOT_FOUND_MESSAGE
        body = re.sub(r"^\[Section: [^\]]*\]\n", "", match.group(1)).strip()
        return body.split(". ")[0].rstrip(".") + ". [S1]"

    def read_image(self, image_bytes, mime_type, prompt, *, model=None):
        return "VLM transcription of the page."


class OverlapReranker:
    device = "cpu"

    def score(self, query, passages):
        q = set(tokenize(query))
        return [len(q & set(tokenize(p))) / (len(q) or 1) for p in passages]


@pytest.fixture
def fake_models(monkeypatch):
    embedder, generator = FakeEmbedder(), FakeGenerator()
    providers.set_embedder(embedder)
    providers.set_generator(generator)
    reranker_mod.set_reranker(OverlapReranker())
    monkeypatch.setattr(config, "RERANK_ENABLED", True)
    # Bag-of-words vectors sit further apart than real embeddings; unrelated text is still ~1.0.
    monkeypatch.setattr(config, "MAX_DISTANCE", 0.8)
    # No MongoDB in tests: record status updates instead of writing them.
    monkeypatch.setattr("app.rag.ingest.mongo_status", lambda doc_id, fields: None)
    yield embedder, generator
    providers.set_embedder(None)
    providers.set_generator(None)
    reranker_mod.set_reranker(None)


@pytest.fixture
def chunk_store(tmp_path, fake_models):
    store = ChunkStore(path=tmp_path / "chroma", collection_name="test_chunks", embedder_name=FakeEmbedder.name)
    store_mod.set_store(store)
    yield store
    store_mod.set_store(None)


@pytest.fixture
def upload_root(tmp_path, monkeypatch):
    root = (tmp_path / "uploads").resolve()
    root.mkdir()
    monkeypatch.setattr(config, "UPLOAD_ROOT", root)
    return root


def make_pdf(path, pages):
    """pages: list of lists of (kind, content). kind: 'h' heading, 'p' paragraph, 't' table rows."""
    import pymupdf

    doc = pymupdf.open()
    for items in pages:
        page = doc.new_page()
        y = 72
        for kind, content in items:
            if kind == "h":
                page.insert_text((72, y), content, fontsize=18)
                y += 34
            elif kind == "p":
                rect = pymupdf.Rect(72, y, 523, y + 220)
                page.insert_textbox(rect, content, fontsize=11)
                y += 230
            elif kind == "t":
                col_w, row_h = 160, 22
                for r, row in enumerate(content):
                    for c, cell in enumerate(row):
                        cell_rect = pymupdf.Rect(72 + c * col_w, y + r * row_h, 72 + (c + 1) * col_w, y + (r + 1) * row_h)
                        page.draw_rect(cell_rect, color=(0, 0, 0), width=0.8)
                        page.insert_text((cell_rect.x0 + 4, cell_rect.y1 - 7), cell, fontsize=10)
                y += row_h * len(content) + 30
    doc.save(str(path))
    doc.close()
    return path
