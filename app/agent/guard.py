"""Deterministic input guard.

Runs BEFORE the LLM. Deliberately dumb and predictable:
  * it only checks service names mentioned in the ticket text against the
    org's service registry,
  * it never calls the LLM and never changes with prompt tweaks.

Anything it cannot decide deterministically is handed to the LLM, whose
system prompt strictly refuses out-of-scope requests.
"""

from __future__ import annotations

import re

from langchain_core.messages import AIMessage, HumanMessage

from ..config import SERVICES
from .state import AgentState

# Quoted service names like 'user-db' or "user-db" or `user-db`
_QUOTED_NAME = re.compile(r"[\"'`]([^\"'`\n]+)[\"'`]")
# Bare hyphenated names like payments-api (matches RB-02-style refs too)
_HYPHENATED_NAME = re.compile(r"\b[a-zA-Z][a-zA-Z0-9]*(?:-[a-zA-Z0-9]+)+\b")
# Runbook references (RB-01, RB-02, ...) are NOT service names
_RUNBOOK_REF = re.compile(r"^(?i:rb)-\d+$")


def guard_node(state: AgentState) -> dict:
    """Inspect a brand-new user message; reject unknown services deterministically."""
    if not state["is_new_user_turn"]:
        return {}  # mid-procedure re-entry (after tool execution) — nothing to guard

    text = _last_human_text(state)
    mentioned = _mentioned_service_names(text)

    for name in mentioned:
        if name not in SERVICES:
            reply = _unknown_service_reply(name)
            return {
                "messages": [AIMessage(reply)],
                "turn_rejected": True,
                "is_new_user_turn": False,
            }

    return {"is_new_user_turn": False}


def _last_human_text(state: AgentState) -> str:
    for message in reversed(state["messages"]):
        if isinstance(message, HumanMessage):
            return message.content
    return ""


def _mentioned_service_names(text: str) -> list[str]:
    """Every name that looks like a service, in order of appearance."""
    names: list[str] = []

    for match in _QUOTED_NAME.finditer(text):
        names.append(match.group(1).strip().lower())

    for match in _HYPHENATED_NAME.finditer(text):
        candidate = match.group(0).lower()
        if not _RUNBOOK_REF.match(candidate):
            names.append(candidate)

    # de-duplicate, preserve order
    seen: set[str] = set()
    unique = [n for n in names if n not in seen and not seen.add(n)]
    return unique


def _unknown_service_reply(name: str) -> str:
    registry = ", ".join(SERVICES)
    return (
        f"I'm rejecting this request: '{name}' is not in the IntelligenzIT "
        f"service registry, so I have no runbook for it.\n\n"
        f"Services I can help with: {registry}.\n"
        f"Please resend with the exact service name."
    )
