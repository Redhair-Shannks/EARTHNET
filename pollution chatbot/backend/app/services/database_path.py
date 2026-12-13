"""
The database path: Gemini writes MongoDB queries from the schema and the live
region/industry names, the service runs them, and the rows become context for
the answer step. Shared by /chat and by the router in /assistant/ask.
"""

import json

from app.services.query_generator import generate_mongo_query
from app.utils.helpers import serialize_mongo
from app.utils.mongo_executor import execute_multiple_queries


def fetch_database_context(question):
    query_data = generate_mongo_query(question)
    queries = query_data.get("queries", [])
    raw_data = execute_multiple_queries(queries)
    return {
        "queries": queries,
        "reasoning_tasks": query_data.get("reasoning_tasks", []),
        "industry_mapping": query_data.get("industry_mapping", {}),
        "raw_data": raw_data,
        "data_context": json.dumps(serialize_mongo(raw_data), indent=2),
        "summary": {col: len(docs) for col, docs in raw_data.items()},
    }
