"""
Step 3: split extracted text into chunks.

About 500 tokens per chunk with 50 tokens of overlap. Splitting is recursive:
headings start a new chunk, then paragraphs, then sentences, then words for a
sentence that is too long on its own. Each table stays whole as its own chunk
(a very large table is split by rows with the header repeated). Every chunk
keeps doc_id, industry_id, region_id, page and its section title.
"""

import re
from dataclasses import dataclass

from app.rag import config

SENTENCE_END = re.compile(r"(?<=[.!?।])\s+(?=[\"'(\[]?[A-Z0-9ऀ-ॿ])")


def count_tokens(text):
    """Cheap token estimate: about 4 characters per token for English."""
    return max(1, round(len(text) / config.CHARS_PER_TOKEN)) if text else 0


@dataclass
class Unit:
    text: str
    page: int
    sep: str  # what joins this unit to the one before it in a chunk
    method: str

    @property
    def tokens(self):
        return count_tokens(self.text)


def _split_words(text, max_tokens):
    words, pieces, current = text.split(), [], []
    for word in words:
        if current and count_tokens(" ".join(current + [word])) > max_tokens:
            pieces.append(" ".join(current))
            current = []
        current.append(word)
    if current:
        pieces.append(" ".join(current))
    return pieces


def _units_from_block(block, max_tokens):
    """Paragraph -> sentence -> word windows, each no larger than max_tokens."""
    units = []
    for paragraph in re.split(r"\n\s*\n", block.text):
        paragraph = re.sub(r"[ \t]*\n[ \t]*", " ", paragraph).strip()
        if not paragraph:
            continue
        first = True
        for sentence in SENTENCE_END.split(paragraph):
            sentence = sentence.strip()
            if not sentence:
                continue
            for piece in (_split_words(sentence, max_tokens) if count_tokens(sentence) > max_tokens else [sentence]):
                units.append(Unit(piece, block.page, "\n\n" if first else " ", block.method))
                first = False
    return units


def _table_pieces(markdown, max_tokens):
    """Keep a table whole; only a very large one is split by rows, header repeated."""
    if count_tokens(markdown) <= max_tokens * 2:
        return [markdown]
    lines = markdown.splitlines()
    header, rows = lines[:2], lines[2:]
    pieces, current = [], []
    for row in rows:
        if current and count_tokens("\n".join(header + current + [row])) > max_tokens:
            pieces.append("\n".join(header + current))
            current = []
        current.append(row)
    if current:
        pieces.append("\n".join(header + current))
    return pieces


class _Packer:
    def __init__(self, meta):
        self.meta = meta
        self.chunks = []
        self.units = []
        self.section = ""
        self.chunk_section = ""
        self._overlap_only = False  # True while units hold only the previous chunk's tail

    @property
    def tokens(self):
        return sum(u.tokens for u in self.units)

    def _emit(self, text, page, page_end, kind, method):
        section = self.chunk_section or self.section
        body = text.strip()
        if section and not body.startswith(section):
            body = f"[Section: {section}]\n{body}"
        index = len(self.chunks)
        self.chunks.append({
            "id": f"{self.meta['doc_id']}:{index}",
            "text": body,
            "metadata": {
                **self.meta,
                "page": int(page),
                "page_end": int(page_end),
                "section": section[:200],
                "chunk_index": index,
                "kind": kind,
                "method": method,
            },
        })

    def flush(self, keep_overlap=True):
        if not self.units:
            return
        text = self.units[0].text + "".join(u.sep + u.text for u in self.units[1:])
        methods = {u.method for u in self.units}
        self._emit(text, self.units[0].page, self.units[-1].page, "text",
                   methods.pop() if len(methods) == 1 else "mixed")
        if keep_overlap and config.CHUNK_OVERLAP_TOKENS > 0:
            tail, total = [], 0
            for unit in reversed(self.units):
                if total + unit.tokens > config.CHUNK_OVERLAP_TOKENS:
                    break
                tail.insert(0, unit)
                total += unit.tokens
            if not tail:  # last sentence alone is longer than the overlap: keep its last words
                last = self.units[-1]
                words = last.text.split()
                n = max(1, int(config.CHUNK_OVERLAP_TOKENS * config.CHARS_PER_TOKEN / 6))
                tail = [Unit(" ".join(words[-n:]), last.page, " ", last.method)]
            self.units = tail
            self._overlap_only = True
        else:
            self.units = []
            self._overlap_only = False
        self.chunk_section = self.section

    def add(self, unit):
        if self.units and self.tokens + unit.tokens > config.CHUNK_TOKENS:
            self.flush()
        if not self.units:
            self.chunk_section = self.section
        self.units.append(unit)
        self._overlap_only = False

    def heading(self, block):
        # A heading closes a reasonably full chunk; tiny sections merge with the next one.
        if self.units and not self._overlap_only and self.tokens >= config.CHUNK_TOKENS * 0.25:
            self.flush(keep_overlap=False)
        elif self._overlap_only:
            self.units = []
            self._overlap_only = False
        self.section = re.sub(r"\s+", " ", block.text).strip()
        if not self.units:
            self.chunk_section = self.section
        self.units.append(Unit(self.section, block.page, "\n\n", block.method))

    def table(self, block):
        if self.units and not self._overlap_only:
            self.flush(keep_overlap=False)
        self.units = []
        self._overlap_only = False
        self.chunk_section = self.section
        for piece in _table_pieces(block.text, config.CHUNK_TOKENS):
            self._emit(piece, block.page, block.page, "table", block.method)

    def finish(self):
        if self.units and not self._overlap_only:
            self.flush(keep_overlap=False)
        return self.chunks


def chunk_blocks(blocks, *, doc_id, industry_id, region_id, filename):
    meta = {
        "doc_id": str(doc_id),
        "industry_id": str(industry_id or ""),
        "region_id": str(region_id or ""),
        "filename": filename or "",
    }
    packer = _Packer(meta)
    for block in blocks:
        if not block.text.strip():
            continue
        if block.kind == "heading":
            packer.heading(block)
        elif block.kind == "table":
            packer.table(block)
        else:
            for unit in _units_from_block(block, config.CHUNK_TOKENS):
                packer.add(unit)
    return packer.finish()
