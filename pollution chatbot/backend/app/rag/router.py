"""
Router: one Gemini call decides whether a question goes to the database path,
the document path, or both.

Numbers, averages, totals, rankings and latest readings need exact maths over
rows, so they go to the database. What a report, consent order or letter says
goes to the documents. If the call fails, a keyword heuristic decides.
"""

import json
import logging
import re

from app.rag import config
from app.rag.providers import get_generator

log = logging.getLogger("rag.router")

ROUTES = ("database", "documents", "both")

ROUTER_PROMPT = """You route questions for PrithviNet, an environmental monitoring platform, to the right data source.

"database": live MongoDB records. Industries, monitoring reports with sensor readings (pm25, pm10, so2, no2, co, ph, bod, cod, tss), forecasts, regions and their emission limits, alerts, complaints and warnings. Choose it for numbers computed from records: current or latest readings, averages, totals, maxima, rankings, trends, counts, compliance status and comparisons between industries.

"documents": the text of files that industries uploaded (PDF, Word, scans, photos): consent orders, inspection and audit reports, environmental clearances, monitoring report PDFs, SOPs, letters and notices. Choose it for what a document says: conditions, clauses, approvals, deadlines, procedures, findings, explanations, or anything the user says is in a file, report or document.

"both": the question needs both, for example comparing a measured value from the records with a limit or condition written in a document.

Reply with JSON only: {{"route": "database" | "documents" | "both", "reason": "<one short sentence>"}}

Question: {question}"""

DB_HINTS = re.compile(
    r"\b(average|avg|mean|total|sum|count|how many|highest|lowest|max(imum)?|min(imum)?|rank|top \d+|trend|"
    r"latest|current|today|yesterday|last (week|month|year)|forecast|compare|compliance (score|status)|"
    r"reading|readings|level|levels)\b",
    re.I,
)
DOC_HINTS = re.compile(
    r"\b(document|documents|file|files|pdf|report says|uploaded|consent order|clearance|clause|condition|"
    r"according to|letter|notice|sop|procedure|policy|audit|inspection report|annexure|approval)\b",
    re.I,
)


def heuristic_route(question):
    db, doc = bool(DB_HINTS.search(question)), bool(DOC_HINTS.search(question))
    if db and doc:
        return "both"
    if db:
        return "database"
    if doc:
        return "documents"
    return "both"


def route_question(question):
    """Returns {"route": ..., "reason": ..., "method": "llm" | "heuristic"}."""
    try:
        raw = get_generator().generate(
            ROUTER_PROMPT.format(question=question),
            model=config.ROUTER_MODEL, temperature=0.0, json_mode=True, fast=True,
        )
        match = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(match.group() if match else raw)
        route = str(data.get("route", "")).strip().lower()
        if route in ROUTES:
            return {"route": route, "reason": str(data.get("reason", ""))[:300], "method": "llm"}
        log.warning("Router returned an unknown route: %r", raw)
    except Exception as exc:
        log.warning("Router call failed (%s); using heuristic", exc)
    return {"route": heuristic_route(question), "reason": "keyword heuristic", "method": "heuristic"}
