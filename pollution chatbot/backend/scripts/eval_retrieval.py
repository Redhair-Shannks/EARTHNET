"""
Retrieval evaluation over a golden set: hit rate@k and MRR, plus how often the
"not found" gate fires correctly. Change one thing (chunk size, reranker on or
off, thresholds), rerun, keep what improves the scores.

Golden set: one JSON object per line, for example

  {"question": "What is the PM10 limit for the kiln stack?",
   "scope": {"industry_id": "65f0..."},
   "expected": {"doc_id": "6601...", "page": 3, "contains": "50 mg/Nm3"}}
  {"question": "Who won the football world cup?", "scope": {"industry_id": "65f0..."}, "expect_not_found": true}

"expected" fields are all optional; a retrieved chunk counts as correct when
it matches every field given. "scope" defaults to everything (admin).

Run from pollution chatbot/backend, against the same index the service uses:
  python -m scripts.eval_retrieval golden.jsonl
  python -m scripts.eval_retrieval golden.jsonl --no-rerank
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag import config  # noqa: E402


def is_correct(chunk, expected):
    meta = chunk["metadata"]
    if expected.get("doc_id") and meta.get("doc_id") != str(expected["doc_id"]):
        return False
    if expected.get("page") is not None:
        page = int(expected["page"])
        if not (meta.get("page", -1) <= page <= meta.get("page_end", meta.get("page", -1))):
            return False
    if expected.get("contains") and expected["contains"].lower() not in chunk["text"].lower():
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("golden", type=Path)
    parser.add_argument("--k", type=int, default=config.TOP_K)
    parser.add_argument("--no-rerank", action="store_true", help="keep RRF order (compare with the reranker)")
    parser.add_argument("--json", type=Path, help="write per-question results here")
    args = parser.parse_args()

    if args.no_rerank:
        config.RERANK_ENABLED = False
    from app.rag.retriever import search

    rows = [json.loads(line) for line in args.golden.read_text(encoding="utf-8").splitlines() if line.strip()]
    answerable = hits = 0
    rr_total = 0.0
    refusals_expected = refusals_correct = false_refusals = 0
    per_question = []

    for row in rows:
        scope = row.get("scope") or {}
        result = search(row["question"], scope, top_k=args.k)
        record = {"question": row["question"], "found": result.found, "best_distance": result.best_distance,
                  "top_rerank_score": result.top_rerank_score,
                  "chunks": [{"id": c["id"], "page": c["metadata"].get("page"), "distance": round(c["distance"], 4),
                              "rerank": c.get("rerank_score")} for c in result.chunks]}
        if row.get("expect_not_found"):
            refusals_expected += 1
            refusals_correct += int(not result.found)
            record["correct"] = not result.found
        else:
            answerable += 1
            rank = next((i for i, c in enumerate(result.chunks, start=1) if is_correct(c, row.get("expected", {}))), None)
            hits += int(rank is not None)
            rr_total += 1.0 / rank if rank else 0.0
            false_refusals += int(not result.found)
            record.update(rank=rank, correct=rank is not None and result.found)
        per_question.append(record)
        mark = "ok " if record["correct"] else "MISS"
        print(f"{mark} rank={record.get('rank')!s:>4} dist={result.best_distance if result.best_distance is None else round(result.best_distance, 3)!s:>6}  {row['question'][:80]}")

    print("\n== Summary ==")
    print(f"reranker: {'off' if args.no_rerank else config.RERANK_MODEL}   k={args.k}   max_distance={config.MAX_DISTANCE}")
    if answerable:
        print(f"hit rate@{args.k}: {hits / answerable:.3f}  ({hits}/{answerable})")
        print(f"MRR@{args.k}:      {rr_total / answerable:.3f}")
        print(f"answerable questions wrongly refused: {false_refusals}/{answerable}")
    if refusals_expected:
        print(f"correct 'not found': {refusals_correct}/{refusals_expected}")
    if args.json:
        args.json.write_text(json.dumps(per_question, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
