import os

from bson import ObjectId
from app.db.mongo import db

# The queries come from an LLM, so they are checked before they run: only the
# collections the chatbot needs, no stages or operators that write data or run
# server-side code, and a hard row and time limit.
ALLOWED_COLLECTIONS = {
    "industries", "monitoringreports", "forecasts", "regions",
    "alerts", "complaints", "industrywarnings",
}
BLOCKED_OPERATORS = {"$out", "$merge", "$where", "$function", "$accumulator"}
LOOKUP_STAGES = {"$lookup", "$graphLookup", "$unionWith"}
MAX_ROWS = int(os.getenv("DB_QUERY_MAX_ROWS", "200"))
MAX_TIME_MS = int(os.getenv("DB_QUERY_MAX_TIME_MS", "5000"))


class UnsafeQueryError(ValueError):
    pass


def _convert_oids(query):
    """Recursively convert {"$oid": "..."} to ObjectId in a query."""
    if isinstance(query, dict):
        if "$oid" in query:
            try:
                return ObjectId(query["$oid"])
            except Exception:
                return query["$oid"]
        return {k: _convert_oids(v) for k, v in query.items()}
    elif isinstance(query, list):
        return [_convert_oids(v) for v in query]
    return query


def validate_query(node):
    """Raise UnsafeQueryError if the query uses a blocked operator or reads another collection."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in BLOCKED_OPERATORS:
                raise UnsafeQueryError(f"Operator {key} is not allowed")
            if key in LOOKUP_STAGES:
                target = value if isinstance(value, str) else (value or {}).get("from") or (value or {}).get("coll")
                if target not in ALLOWED_COLLECTIONS:
                    raise UnsafeQueryError(f"{key} on collection {target!r} is not allowed")
            validate_query(value)
    elif isinstance(node, list):
        for item in node:
            validate_query(item)


def execute_query(query_spec):
    collection_name = query_spec.get("collection")
    query_type = query_spec.get("type", "find")
    query = _convert_oids(query_spec.get("query", {}))
    limit = query_spec.get("limit")
    sort = query_spec.get("sort")

    try:
        if collection_name not in ALLOWED_COLLECTIONS:
            raise UnsafeQueryError(f"Collection {collection_name!r} is not allowed")
        validate_query(query)
        validate_query(sort or {})
        col = db[collection_name]

        if query_type == "aggregate":
            if not isinstance(query, list):
                raise UnsafeQueryError("An aggregate query must be a pipeline list")
            # Cap the rows whatever the pipeline asks for.
            cursor = col.aggregate(query + [{"$limit": MAX_ROWS}], maxTimeMS=MAX_TIME_MS)
            results = list(cursor)
        else:  # find
            if not isinstance(query, dict):
                raise UnsafeQueryError("A find query must be a filter object")
            cursor = col.find(query).max_time_ms(MAX_TIME_MS)
            if sort:
                # Convert sort dict to list of tuples if needed
                sort_list = [(k, v) for k, v in sort.items()]
                cursor = cursor.sort(sort_list)
            try:
                limit = int(limit) if limit else MAX_ROWS
            except (TypeError, ValueError):
                limit = MAX_ROWS
            cursor = cursor.limit(max(1, min(limit, MAX_ROWS)))
            results = list(cursor)

        return results
    except Exception as e:
        print(f"Error executing query: {e}")
        return []


def execute_multiple_queries(queries_spec):
    all_results = {}
    for spec in queries_spec:
        results = execute_query(spec)
        coll = spec.get("collection")
        if coll not in all_results:
            all_results[coll] = []
        all_results[coll].extend(results)
    return all_results
