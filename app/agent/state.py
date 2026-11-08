"""Shared chat-state definition for the ticket-agent graph."""

from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    """Everything the agent tracks while handling a conversation thread."""

    # Full chat history for this thread (appended via the add_messages reducer)
    messages: Annotated[list[AnyMessage], add_messages]

    # Runbook text retrieved from Qdrant for the current user turn
    runbook_context: str

    # True on the turn where the user just sent a new message
    is_new_user_turn: bool

    # Deterministic guard decided to reject — skip the LLM entirely
    turn_rejected: bool

    # Safety counter: how many LLM reasoning steps this turn has taken
    reason_steps: int
