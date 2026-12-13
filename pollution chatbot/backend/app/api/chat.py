from fastapi import APIRouter
from app.models.request_models import ChatRequest

from app.services.database_path import fetch_database_context
from app.services.llm_service import generate_reasoning

router = APIRouter()


@router.post("/chat")
def chat(request: ChatRequest):
    # 1-3. Generate MongoDB queries, run them and serialize the rows for the LLM
    db = fetch_database_context(request.question)

    # 4. Generate the final answer using the reasoning LLM
    answer = generate_reasoning(request.question, db["data_context"], db["industry_mapping"])

    # 5. Build response
    # We include metadata about what was done for transparency if needed
    response = {
        "answer": answer,
        "queries_executed": db["queries"],
        "reasoning_tasks": db["reasoning_tasks"],
        "retrieved_data_summary": db["summary"],
    }

    return response
