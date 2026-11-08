"""The ticket-agent graph.

    START -> guard -> retrieve -> reason --(tool call?)--> approval -> reason ...
                                      |--> END            END on completion
                                      (loop back to reason after every tool result)

Character of each node:
  * guard     — deterministic input check, no LLM (unknown service -> reject)
  * retrieve  — fetch the org runbook(s) for this ticket from Qdrant
  * reason    — the LLM: reads runbooks, plans the next step, cites it
  * approval  — deterministic arg validation + human-in-the-loop `interrupt()`
                (approved -> dummy tool runs; rejected -> reported back to the LLM)

Every tool waits for the human: approval is org policy, enforced here in the
graph — never left to the model's judgment.
"""

from __future__ import annotations

import json
import uuid

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from ..config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    SERVICES,
    require_embedding_key,
    require_llm_key,
)
from ..knowledge.store import RunbookStore
from ..tools.dummy_tools import (
    TOOL_SPECS,
    execute_call,
    to_openai_tool,
    tool_catalog_text,
    validate_call,
)
from .guard import guard_node
from .plan import build_plan
from .prompts import SYSTEM_PROMPT
from .state import AgentState

# Deterministic safety rail: a turn may take at most this many LLM steps
MAX_REASON_STEPS = 6

GIVE_UP_TEXT = (
    "I had to stop here: this turn reached the step limit "
    f"({MAX_REASON_STEPS} actions) without finishing the runbook. "
    "The issues seen so far are reported above — please review and continue "
    "with a new instruction."
)


def create_agent_app():
    """Build and compile the agent graph. Call once, reuse across requests."""
    require_llm_key()
    require_embedding_key()
    llm = ChatOpenAI(
        model=LLM_MODEL,
        base_url=LLM_BASE_URL,
        api_key=LLM_API_KEY,
        temperature=0,
    )

    store = RunbookStore()
    store.ensure_ingested()

    builder = StateGraph(AgentState)
    builder.add_node("guard", guard_node)
    builder.add_node("retrieve", _make_retrieve_node(store))
    builder.add_node("reason", _make_reason_node(llm))
    builder.add_node("approval", _approval_node)

    builder.add_edge(START, "guard")
    builder.add_edge("guard", "retrieve")
    # guard decided to reject -> end the turn without calling the LLM
    builder.add_conditional_edges(
        "retrieve",
        lambda state: END if state["turn_rejected"] else "reason",
        {END: END, "reason": "reason"},
    )
    # LLM answered without a tool call -> final report, turn complete
    builder.add_conditional_edges(
        "reason",
        _route_after_reason,
        {"approval": "approval", END: END},
    )
    # after approval/rejection the LLM continues the procedure
    builder.add_edge("approval", "reason")

    return builder.compile(checkpointer=MemorySaver())


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------
def _make_retrieve_node(store: RunbookStore):
    def retrieve_node(state: AgentState) -> dict:
        if state["turn_rejected"]:
            return {"runbook_context": ""}  # nothing will read it
        question = _last_human_text(state)
        return {"runbook_context": store.query(question)}

    return retrieve_node


POST_ACTION_NUDGE = (
    "The last message is the ToolMessage of an action the human already "
    "approved and executed. Do NOT re-propose it. Continue the runbook: either "
    "make the next required tool call now (with a one-line reason per rule 2). "
    "After an approved restart, RB-02 requires diagnosing that service again "
    "before writing the final report."
)


def _make_reason_node(llm: ChatOpenAI):
    bound = llm.bind_tools([to_openai_tool(spec) for spec in TOOL_SPECS.values()])
    catalog = tool_catalog_text()
    services_text = ", ".join(SERVICES)

    def reason_node(state: AgentState) -> dict:
        if state["reason_steps"] >= MAX_REASON_STEPS:
            # deterministic stop: never loop forever, never exceed the step budget
            return {"messages": [AIMessage(GIVE_UP_TEXT)]}

        follow_up = _diagnosis_followup(state["messages"])
        if follow_up is not None:
            return {
                "messages": [follow_up],
                "reason_steps": state["reason_steps"] + 1,
            }

        system = SYSTEM_PROMPT.format(
            services=services_text,
            catalog=catalog,
            runbooks=state["runbook_context"] or "(no runbook retrieved)",
        )
        messages = [SystemMessage(system)] + list(state["messages"])
        if state["messages"] and isinstance(state["messages"][-1], ToolMessage):
            # Right after an executed (approved) tool: keep the runbook moving.
            messages.append(SystemMessage(POST_ACTION_NUDGE))
        response = bound.invoke(messages)
        return {"messages": [response], "reason_steps": state["reason_steps"] + 1}

    return reason_node


def _approval_node(state: AgentState) -> dict:
    """Validate args deterministically, then pause for the human's decision."""
    last = state["messages"][-1]
    call = last.tool_calls[0]

    # If the model emitted several calls at once, tell it we handle one at a time
    extras = [
        _tool_message(
            call_id=extra["id"],
            content="NOT EXECUTED: propose one action per message.",
            name=extra["name"],
        )
        for extra in last.tool_calls[1:]
    ]

    error = validate_call(call["name"], call["args"])
    if error is None and call["name"] == "clear_disk_space":
        results = _latest_diagnosis_results(state["messages"])
        if any(
            result.get("service") == "storage-node-1"
            and result.get("status") == "CRITICAL"
            for result in results
        ):
            error = (
                "POLICY_BLOCKED: RB-03 forbids cleanup while storage-node-1 is "
                "CRITICAL. Stop and escalate to the on-call engineer."
            )

    if error is not None:
        # deterministic rejection of bad args — no approval, no execution, no LLM
        message = (
            error
            if error.startswith("POLICY_BLOCKED:")
            else f"ARGUMENT_ERROR: {error}"
        )
        return {
            "messages": extras
            + [_tool_message(call["id"], message, call["name"])]
        }

    plan = build_plan(call)
    decision = interrupt(plan)  # <- graph pauses; FastAPI resumes us with a value

    if decision == "approved":
        result = execute_call(plan["tool"], plan["args"])
        return {
            "messages": extras
            + [_tool_message(call["id"], result, call["name"])]
        }

    rejected = (
        f"USER_REJECTED: the human declined this action ('{plan['summary']}'). "
        "Nothing was executed. Explain the rejection to the user, suggest next "
        "steps per the runbook, and do not re-propose without a new instruction."
    )
    return {
        "messages": extras + [_tool_message(call["id"], rejected, call["name"])]
    }


# ---------------------------------------------------------------------------
# Routing helpers
# ---------------------------------------------------------------------------
def _route_after_reason(state: AgentState) -> str:
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "approval"
    return END


def _last_human_text(state: AgentState) -> str:
    for message in reversed(state["messages"]):
        if isinstance(message, HumanMessage):
            return message.content
    return ""


def _tool_message(
    call_id: str, content: str, name: str | None = None
) -> ToolMessage:
    return ToolMessage(content=content, tool_call_id=call_id, name=name)


def _diagnosis_followup(messages: list[AnyMessage]) -> AIMessage | None:
    """Create the approval-gated next step after a critical diagnosis."""
    if not messages or not isinstance(messages[-1], ToolMessage):
        return None
    if messages[-1].name != "diagnose":
        return None

    results = _latest_diagnosis_results(messages)
    critical = [
        result
        for result in results
        if result.get("status") == "CRITICAL"
        and isinstance(result.get("service"), str)
    ]
    if not critical:
        return None

    restart_candidates = [
        result for result in critical if result["service"] != "storage-node-1"
    ]
    if not restart_candidates:
        return AIMessage(
            "storage-node-1 is CRITICAL. RB-03 says to stop before cleanup on an "
            "unhealthy node, so I won't run a cleanup action. Please escalate "
            "this to the on-call engineer."
        )

    service = restart_candidates[0]["service"]
    evidence = restart_candidates[0].get("recent_errors", [])
    finding = f"{service} is CRITICAL"
    if isinstance(evidence, list) and evidence and isinstance(evidence[0], str):
        finding += f" (recent evidence: {evidence[0]})"
    other_restarts = [
        result["service"]
        for result in restart_candidates[1:]
    ]
    plan = [
        f"- {finding}. Restart it under RB-02, step 2, then verify its health."
    ]
    if other_restarts:
        plan.append(
            "- After that, review the other critical services one at a time: "
            + ", ".join(other_restarts)
            + "."
        )
    if any(result["service"] == "storage-node-1" for result in critical):
        plan.append(
            "- storage-node-1 is CRITICAL; RB-03 says not to clean it up while "
            "unhealthy. Please escalate it to the on-call engineer."
        )
    content = (
        f"I found {len(critical)} critical services. Here's the plan:\n"
        + "\n".join(plan)
        + f"\n\nCan I restart {service}? Waiting for your approval."
    )
    return AIMessage(
        content=content,
        tool_calls=[
            {
                "name": "restart_service",
                "args": {"service": service},
                "id": uuid.uuid4().hex,
                "type": "tool_call",
            }
        ],
    )


def _latest_diagnosis_results(messages: list[AnyMessage]) -> list[dict]:
    for message in reversed(messages):
        if isinstance(message, ToolMessage) and message.name == "diagnose":
            if not isinstance(message.content, str):
                raise TypeError("diagnose tool result must be a JSON string")
            payload = json.loads(message.content)
            results = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(results, list) or not all(
                isinstance(result, dict) for result in results
            ):
                raise ValueError("diagnose tool result must contain a results list")
            return results
    return []
