"""Approval-plan payloads: what the human sees (and approves) in the UI."""

from __future__ import annotations

from typing import Any

from ..tools.dummy_tools import TOOL_SPECS, describe_call


def build_plan(call: dict[str, Any]) -> dict:
    """Turn an AIMessage tool_call into the approval-card payload."""
    spec = TOOL_SPECS[call["name"]]
    args = call.get("args", {})
    return {
        "id": call["id"],
        "tool": spec.name,
        "kind": spec.kind,
        "title": spec.action_title,
        "args": args,
        "summary": describe_call(spec.name, args),
        "risk": spec.risk,
    }
