from __future__ import annotations

import asyncio
from typing import Any

from fastapi import FastAPI

from fbbp_mcp_server.service import search_knowledge


app = FastAPI(title="FBBP Formal Query Gateway")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/fbbp/formal-search")
async def formal_search(payload: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(
        search_knowledge,
        query=str(payload.get("query") or ""),
        top_k=int(payload.get("topK") or 5),
        record_type=payload.get("recordType"),
        filters=payload.get("filters") or [],
        include_answer=bool(payload.get("includeAnswer", False)),
        include_evidence=bool(payload.get("includeEvidence", True)),
        answer_mode=payload.get("answerMode"),
    )
