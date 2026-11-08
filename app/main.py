"""FastAPI app: chat endpoint, approval endpoint, and the chat UI.

Flow per user turn:
  POST /chat    -> runs the graph until it finishes or pauses for approval
                   -> {"type": "message"} or {"type": "approval_required", "plan": ...}
  POST /approve -> resumes the graph with "approved"/"rejected"
                   -> next message, or the NEXT approval if the runbook chains
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel

from .agent.graph import create_agent_app
from .agent.plan import build_plan
from .config import STATIC_DIR
from .knowledge.store import RunbookStore


@asynccontextmanager
async def lifespan(app: FastAPI):
    RunbookStore().ensure_ingested()   # one-time Qdrant bootstrapping (idempotent)
    app.state.graph = create_agent_app()
    yield


app = FastAPI(title="IntelligenzIT Ticket Agent", lifespan=lifespan)


class ChatRequest(BaseModel):
    thread_id: str | None = None   # omit -> a new conversation is started
    message: str


class ApproveRequest(BaseModel):
    thread_id: str
    decision: Literal["approved", "rejected"]


@app.post("/chat")
def chat(request: ChatRequest):
    graph = app.state.graph
    config = _config(request.thread_id)
    graph.invoke(
        {
            "messages": [HumanMessage(request.message)],
            "is_new_user_turn": True,
            "turn_rejected": False,
            "reason_steps": 0,
        },
        config,
    )
    return _render(graph, config)


@app.post("/approve")
def approve(request: ApproveRequest):
    graph = app.state.graph
    config = _config(request.thread_id)

    snapshot = graph.get_state(config)
    if not snapshot.next:
        raise HTTPException(
            status_code=409,
            detail="Nothing is waiting for approval on this thread.",
        )

    graph.invoke(Command(resume=request.decision), config)
    return _render(graph, config)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Response shaping
# ---------------------------------------------------------------------------
def _config(thread_id: str | None) -> dict:
    return {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}}


def _render(graph, config: dict) -> dict:
    """Turn the (possibly paused) graph state into an API response."""
    snapshot = graph.get_state(config)
    thread_id = config["configurable"]["thread_id"]

    if snapshot.next:
        # The graph is paused inside `approval` → the LLM's pending tool call
        # is the last message. Ship its reasoning text plus the approval plan.
        pending = snapshot.values["messages"][-1]
        plan = build_plan(pending.tool_calls[0])
        reasoning = _text_of(pending.content).strip() or plan["summary"]
        return {
            "type": "approval_required",
            "thread_id": thread_id,
            "reasoning": reasoning,
            "plan": plan,
        }

    final = next(
        (m for m in reversed(snapshot.values["messages"]) if isinstance(m, AIMessage)),
        None,
    )
    return {
        "type": "message",
        "thread_id": thread_id,
        "content": _text_of(final.content) if final else "",
    }


def _text_of(content: Any) -> str:
    """Flatten a message's content (string or structured parts) to plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content)


# Serve the UI statically (single page, no build step)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
