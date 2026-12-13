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
  python -m scripts.eval_retrieval golden.jsonl --sweep

--sweep tunes the "not found" gate. It searches each question once with the
gate open, then tries every pair of RAG_MAX_DISTANCE and RERANK_MIN_SCORE on a
grid. The gate is the first of two checks: what it lets through still reaches
the answer model, which is told to reply "Not found" when the sources lack the
answer. A question the gate wrongly refuses is lost for good, so the sweep
keeps headroom for answerable questions a little weaker than any in the set
(score threshold at most half the lowest answerable top score, distance
threshold at least 0.05 above the largest answerable distance), and within
that picks the pair that refuses the fewest answerable questions, then makes
the most right calls, then sits in the middle of that range. Questions whose
answer was not retrieved at all are left out (that is a search problem, not a
gate problem).

Expect near misses (same topic, missing fact) to pass the gate: rerankers and
embeddings measure whether a chunk is about the question, not whether it holds
the answer. The gate's job is to stop unrelated questions cheaply. Include
both kinds in the golden set, or the sweep has nothing to refuse.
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


DISTANCE_GRID = [round(0.20 + 0.025 * i, 3) for i in range(29)]  # 0.20 .. 0.90
SCORE_GRID = [0.0, 0.001, 0.003, 0.01, 0.02, 0.03, 0.05, 0.1, 0.2, 0.3, 0.5]


def _middle(values):
    values = sorted(values)
    return values[(len(values) - 1) // 2]


def _rank(stats):
    """Fewest wrong refusals, then most right calls, then fewest wrong answers."""
    right, false_answers, false_refusals = stats
    return (-false_refusals, right, -false_answers)


SCORE_HEADROOM = 0.5      # score threshold at most half the lowest answerable top score
DISTANCE_HEADROOM = 0.05  # distance threshold at least this far above the largest answerable distance


def _with_headroom(records, reranked):
    """Grid pairs that leave room for answerable questions a little weaker than any tested."""
    answer = [r for r in records if r[0]]
    floor = max((r[1] for r in answer if r[1] is not None), default=0.0) + DISTANCE_HEADROOM
    cap = SCORE_HEADROOM * min(((r[2] or 0.0) for r in answer), default=1.0) if reranked else 0.0
    pairs = [(d, s) for d in DISTANCE_GRID if d >= floor for s in (SCORE_GRID if reranked else [0.0]) if s <= cap]
    return pairs or [(d, s) for d in DISTANCE_GRID for s in (SCORE_GRID if reranked else [0.0])]


def sweep(records, reranked):
    """records: (should_answer, best_distance, top_rerank_score), should_answer True, False or
    None (answer not retrieved: left out). Returns (distance, score, (right, wrong answers,
    wrong refusals), table of every grid pair). The recommendation is chosen among pairs with
    headroom (see _with_headroom); the table covers the whole grid."""
    records = [r for r in records if r[0] is not None]
    scores = SCORE_GRID if reranked else [0.0]
    table = {}
    for d in DISTANCE_GRID:
        for s in scores:
            right = false_answers = false_refusals = 0
            for should_answer, dist, top in records:
                found = dist is not None and dist <= d and (not reranked or (top or 0.0) >= s)
                if should_answer:
                    right += found
                    false_refusals += not found
                else:
                    right += not found
                    false_answers += found
            table[(d, s)] = (right, false_answers, false_refusals)
    allowed = _with_headroom(records, reranked)
    best = max((table[key] for key in allowed), key=_rank)
    winners = [key for key in allowed if table[key] == best]
    d = _middle({key[0] for key in winners})
    s = _middle({key[1] for key in winners if key[0] == d})
    return d, s, best, table


def print_sweep(records, reranked):
    skipped = sum(1 for r in records if r[0] is None)
    d, s, (right, false_answers, false_refusals), table = sweep(records, reranked)
    records = [r for r in records if r[0] is not None]
    total = len(records)
    print("\n== Threshold sweep ==")
    print("max_distance  best min_score  right calls  wrong answers  wrong refusals")
    for dist in DISTANCE_GRID[::2]:
        sc, (r, fa, fr) = max(((sc, v) for (dd, sc), v in table.items() if dd == dist), key=lambda item: _rank(item[1]))
        print(f"    {dist:<9}  {sc:<14}  {r:>3}/{total:<7}  {fa:>13}  {fr:>14}")
    print(f"\nRecommended: RAG_MAX_DISTANCE={d}" + (f"  RERANK_MIN_SCORE={s}" if reranked else ""))
    print(f"  -> {right}/{total} right calls, {false_refusals} answerable questions refused, "
          f"{false_answers} unanswerable ones passed on to the answer model")
    allowed = _with_headroom(records, reranked)
    print(f"  (chosen with headroom: max_distance >= {min(k[0] for k in allowed)}"
          + (f", min_score <= {max(k[1] for k in allowed)}" if reranked else "")
          + "; rows above may score higher by sitting right at the edge of your answerable questions)")
    if skipped:
        print(f"  ({skipped} answerable questions left out: search did not retrieve their answer)")
    answerable = [r for r in records if r[0]]
    other = [r for r in records if not r[0]]
    for label, group in (("answerable", answerable), ("not in documents", other)):
        if group:
            dists = sorted(round(r[1], 3) for r in group if r[1] is not None)
            print(f"  {label}: best distance {dists[0]}..{dists[-1]}", end="")
            if reranked:
                tops = sorted(round(r[2] or 0.0, 4) for r in group)
                print(f", top rerank score {tops[0]}..{tops[-1]}", end="")
            print()
    if not other:
        print("  (no expect_not_found questions: add some, or the sweep only learns to answer everything)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("golden", type=Path)
    parser.add_argument("--k", type=int, default=config.TOP_K)
    parser.add_argument("--no-rerank", action="store_true", help="keep RRF order (compare with the reranker)")
    parser.add_argument("--sweep", action="store_true", help="find the RAG_MAX_DISTANCE / RERANK_MIN_SCORE pair")
    parser.add_argument("--json", type=Path, help="write per-question results here")
    args = parser.parse_args()
    # Hindi questions would crash a Windows console (cp1252); print what it cannot show as "?".
    sys.stdout.reconfigure(errors="replace")

    if args.no_rerank:
        config.RERANK_ENABLED = False
    if args.sweep:  # search with the gate open; the sweep applies thresholds afterwards
        config.MAX_DISTANCE, config.RERANK_MIN_SCORE = 2.0, 0.0
    from app.rag.retriever import search

    rows = [json.loads(line) for line in args.golden.read_text(encoding="utf-8").splitlines() if line.strip()]
    answerable = hits = 0
    rr_total = 0.0
    refusals_expected = refusals_correct = false_refusals = 0
    per_question, sweep_records = [], []
    reranked = False

    for row in rows:
        scope = row.get("scope") or {}
        result = search(row["question"], scope, top_k=args.k)
        reranked = reranked or result.reranked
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
        should_answer = False if row.get("expect_not_found") else (True if record.get("rank") else None)
        sweep_records.append((should_answer, result.best_distance, result.top_rerank_score))
        per_question.append(record)
        dist = None if result.best_distance is None else round(result.best_distance, 3)
        top = None if result.top_rerank_score is None else round(result.top_rerank_score, 4)
        if args.sweep:
            kind = "refuse" if row.get("expect_not_found") else f"rank={record.get('rank')!s:>4}"
            print(f"{kind:<9} dist={dist!s:>6} top={top!s:>7}  {row['question'][:80]}")
        else:
            mark = "ok " if record["correct"] else "MISS"
            print(f"{mark} rank={record.get('rank')!s:>4} dist={dist!s:>6}  {row['question'][:80]}")

    print("\n== Summary ==")
    from app.rag import reranker as reranker_mod

    loaded = reranker_mod._reranker
    print(f"reranker: {loaded.name if reranked and loaded else 'off'}   k={args.k}   "
          + ("gate: open for the sweep" if args.sweep
             else f"max_distance={config.MAX_DISTANCE}  min_score={reranker_mod.min_score(loaded)}"))
    if answerable:
        print(f"hit rate@{args.k}: {hits / answerable:.3f}  ({hits}/{answerable})")
        print(f"MRR@{args.k}:      {rr_total / answerable:.3f}")
        if not args.sweep:
            print(f"answerable questions wrongly refused: {false_refusals}/{answerable}")
    if refusals_expected and not args.sweep:
        print(f"correct 'not found': {refusals_correct}/{refusals_expected}")
    if args.sweep:
        print_sweep(sweep_records, reranked)
    if args.json:
        args.json.write_text(json.dumps(per_question, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
