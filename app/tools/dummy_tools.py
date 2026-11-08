"""Dummy tools the ticket agent may call.

Each tool:
  * describes itself in the catalog — that's the "context" the LLM reasons over,
  * returns realistic output so demos are reproducible,
  * can later be swapped for a real API without touching the agent.

Arg validation is deterministic and lives in `validate_call` — the LLM proposes,
Python disposes.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Any, Callable

from ..config import SERVICES


# ---------------------------------------------------------------------------
# ToolSpec — the metadata one dummy tool carries with it
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str        # for the LLM's catalog
    action_title: str       # headline shown on the approval card
    params: dict[str, Any]  # JSON-Schema `properties`
    required: list[str]
    kind: str               # "read" | "action" — how the UI labels the card
    risk: str               # "low" | "medium" — display + policy hint
    run: Callable[..., str]  # executes the (dummy) action


# ---------------------------------------------------------------------------
# Baseline service data and known problem signatures
# ---------------------------------------------------------------------------
_BASE: dict[str, dict] = {
    "payments-api":   {"rps": 840,  "p95_ms": 42,  "error_rate_pct": 0.1, "cpu_pct": 41, "mem_pct": 55},
    "auth-service":   {"rps": 310,  "p95_ms": 115, "error_rate_pct": 0.2, "cpu_pct": 44, "mem_pct": 57},
    "user-db":        {"rps": 1200, "p95_ms": 65,  "error_rate_pct": 0.3, "cpu_pct": 63, "mem_pct": 78},
    "storage-node-1": {"rps": 95,   "p95_ms": 12,  "error_rate_pct": 0.0, "cpu_pct": 18, "mem_pct": 30},
    "edge-gateway":   {"rps": 205,  "p95_ms": 60,  "error_rate_pct": 0.1, "cpu_pct": 35, "mem_pct": 38},
    "forecast-api":   {"rps": 480,  "p95_ms": 210, "error_rate_pct": 0.2, "cpu_pct": 40, "mem_pct": 52},
    "reporting-svc":  {"rps": 60,   "p95_ms": 380, "error_rate_pct": 0.1, "cpu_pct": 22, "mem_pct": 44},
    "search-service": {"rps": 260,  "p95_ms": 140, "error_rate_pct": 0.1, "cpu_pct": 47, "mem_pct": 61},
    "mail-relay":     {"rps": 45,   "p95_ms": 320, "error_rate_pct": 0.4, "cpu_pct": 12, "mem_pct": 21},
}

_PROBLEM_LINES: dict[str, list[str]] = {
    "payments-api": [
        "upstream timeouts to auth-service: 3 of 6 replicas above 2s",
        "circuit breaker opened for the idempotency-store call",
        "p99 latency spike on checkout flow between 14:20 and 14:35",
    ],
    "auth-service": [
        "upstream timeouts to user-db: connection pool 118/120 in use",
        "p95 latency above SLA: 940ms > 500ms limit (RB-04)",
        "token cache misses elevated: 18% of requests bypass the cache",
    ],
    "user-db": [
        "22 slow queries (2.1s+) against orders-table — pool exhaustion symptoms",
        "checkpoint overdue: WAL archive lag at 84s",
        "replica lag 12s during the reporting window",
    ],
    "storage-node-1": [
        "disk usage 65% -> 89% within 24h; automatic cleanup job failed 3 times",
        "write latency creeping on volume-2: 12ms -> 38ms",
        "inode pressure on /var/lib/storage: 92% of inodes in use",
    ],
    "edge-gateway": [
        "OOMKilled: pod 'edge-gateway-7f9c' terminated (memory limit 2048Mi)",
        "health probe failing: connection refused on :8080",
        "crash loop detected: 6 restarts in the last 40 minutes",
    ],
    "forecast-api": [
        "upstream data feed stalled: last successful sync 52 minutes ago",
        "worker 'fc-compute-2' wedged on a long-running batch job",
        "stale model artifacts served as predictions (cache TTL ignored)",
    ],
    "reporting-svc": [
        "scheduled reports backlog: 214 jobs pending for 38 minutes",
        "export worker OOM on large CSV render (limit 512Mi)",
        "nightly aggregation job overran its window twice this week",
    ],
    "search-service": [
        "indexer lagging behind the primary store by 140k documents",
        "refresh thread pool saturation: 47 queued waits above 5s",
        "3 timeouts against shard-4 reported by the query coordinator",
    ],
    "mail-relay": [
        "delivery backlog: 4.2k messages sitting in the deferred queue",
        "TLS handshake failures to smarthost-2 rising (0.4% -> 6%)",
        "bounce spike from one campaign — upstream rate limiting engaged",
    ],
}


# ---------------------------------------------------------------------------
# Runtime world: a per-process snapshot of service conditions. Initialized
# once, updated when an action executes on a service, reset on restart.
# ---------------------------------------------------------------------------
_WORLD: dict[str, dict] = {}


def _service_state(name: str, *, fine: bool, dice: int = 0) -> dict:
    base = _BASE[name]
    status = "HEALTHY" if fine else ("DEGRADED" if dice == 1 else "CRITICAL")
    factor = (1, 2.4, 6)[dice if not fine else 0]
    p95 = min(2400, int(round(base["p95_ms"] * factor)))
    err = round(min(base["error_rate_pct"] * (1, 10, 60)[dice if not fine else 0], 100), 1)
    if not fine and dice == 2 and err < 38:
        err = 38.0
    lines = []
    if not fine:
        pool = _PROBLEM_LINES[name]
        lines = random.sample(pool, min(len(pool), dice))
    return {
        "status": status,
        "rps": max(0, int(round(base["rps"] * (1, 0.8, 0.5)[dice if not fine else 0]))),
        "p95_ms": p95,
        "error_rate_pct": err,
        "cpu_pct": min(99, int(round(base["cpu_pct"] + (0, 16, 40)[dice if not fine else 0]))),
        "mem_pct": min(99, int(round(base["mem_pct"] + (0, 7, 31)[dice if not fine else 0]))),
        "lines": lines,
    }


def _world() -> dict[str, dict]:
    """Current conditions for every service; built once per process."""
    global _WORLD
    if not _WORLD:
        for name in SERVICES:
            fine = random.choice((1, 2)) == 1
            _WORLD[name] = _service_state(name, fine=fine, dice=0 if fine else random.choice((1, 2)))
    return _WORLD


def _mark_recovered(service: str) -> None:
    """After a corrective action ran, the service reads as healthy again."""
    state = _world().get(service)
    if state is not None:
        state.update(_service_state(service, fine=True))


def _resolve_targets(targets: str) -> list[str]:
    text = str(targets).strip()
    if text.lower() == "all":
        return list(SERVICES)
    names = [part.strip().lower() for part in re.split(r"[,\s]+", text) if part.strip()]
    return [name for name in names if name in SERVICES]


# ---------------------------------------------------------------------------
# The two action tool implementations
# ---------------------------------------------------------------------------
def restart_service(service: str) -> str:
    _mark_recovered(service)
    payload = {
        "service": service,
        "action": "restart",
        "result": "accepted",
        "detail": f"rolling restart of '{service}' initiated; expect ~90s to full recovery",
        "initiated_at": "2026-11-07T10:02:00Z",
    }
    return json.dumps(payload)


def clear_disk_space(node: str, threshold_gb: float) -> str:
    _mark_recovered(node)
    payload = {
        "node": node,
        "threshold_gb": threshold_gb,
        "freed_gb": 18.4,
        "disk_used_pct_after": 63,
        "result": "cleanup complete",
    }
    return json.dumps(payload)


def diagnose(targets: str) -> str:
    """Compact diagnostic read for one, several, or all registered services."""
    world = _world()
    results = []
    for service in _resolve_targets(targets):
        state = world[service]
        results.append(
            {
                "service": service,
                "status": state["status"],
                "p95_ms": state["p95_ms"],
                "rps": state["rps"],
                "error_rate_pct": state["error_rate_pct"],
                "cpu_pct": state["cpu_pct"],
                "mem_pct": state["mem_pct"],
                "recent_errors": list(state["lines"]),
            }
        )
    return json.dumps({"results": results})


# ---------------------------------------------------------------------------
# Catalog — what the LLM is allowed to do (and how the human sees the plan)
# ---------------------------------------------------------------------------
def _describe_call(name: str, args: dict[str, Any], action_title: str) -> str:
    pretty = ", ".join(f"{key}={value!r}" for key, value in sorted(args.items()))
    return f"{action_title}" + (f" -> {pretty}" if pretty else "")


TOOL_SPECS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            name="diagnose",
            description=(
                "Run diagnostics on one or several registered services, or on the "
                "whole fleet with 'all'. Returns per service: status, p95 latency, "
                "traffic, error rate, load, and recent log highlights. Read-only; "
                "always the first step of any procedure (RB-01)."
            ),
            action_title="Run diagnostics",
            params={
                "targets": {
                    "type": "string",
                    "description": (
                        "One service name, several names separated by commas, "
                        "or 'all' for every registered service."
                    ),
                }
            },
            required=["targets"],
            kind="read",
            risk="low",
            run=diagnose,
        ),
        ToolSpec(
            name="restart_service",
            description=(
                "Restart a production service. Risky action used by RB-02 when a "
                "service is down or critically unhealthy; always needs approval."
            ),
            action_title="Restart service",
            params={"service": {"type": "string", "description": "Service to restart."}},
            required=["service"],
            kind="action",
            risk="medium",
            run=restart_service,
        ),
        ToolSpec(
            name="clear_disk_space",
            description=(
                "Free disk space on a storage node down to a free-space threshold "
                "(default 10 GB). RB-03 procedure; always needs approval."
            ),
            action_title="Clear disk space",
            params={
                "node": {"type": "string", "description": "Storage node name."},
                "threshold_gb": {"type": "number", "description": "Free space to retain."},
            },
            required=["node", "threshold_gb"],
            kind="action",
            risk="medium",
            run=clear_disk_space,
        ),
    )
}


# ---------------------------------------------------------------------------
# Deterministic helpers used by the agent graph
# ---------------------------------------------------------------------------
def validate_call(name: str, args: dict[str, Any]) -> str | None:
    """Deterministic arg validation. Returns an error message, or None if valid."""
    spec = TOOL_SPECS.get(name)
    if spec is None:
        known = ", ".join(TOOL_SPECS)
        return f"tool '{name}' is not registered. Available tools: {known}."

    missing = [param for param in spec.required if param not in args]
    if missing:
        return f"'{name}' is missing required argument(s): {', '.join(missing)}."

    unexpected = [key for key in args if key not in spec.params]
    if unexpected:
        return f"'{name}' received unexpected argument(s): {', '.join(unexpected)}."

    registry = ", ".join(SERVICES)

    if name == "diagnose":
        raw = args.get("targets")
        text = raw.strip() if isinstance(raw, str) else ""
        if not text:
            return (
                "'diagnose' needs a target: a service name, several names "
                "separated by commas, or 'all'."
            )
        if text.lower() != "all":
            unknown = [
                part
                for part in (p.strip().lower() for p in re.split(r"[,\s]+", text))
                if part and part not in SERVICES
            ]
            if unknown:
                return (
                    f"'{raw}' is not in the IntelligenzIT service registry "
                    f"(registered: {registry})."
                )
        return None

    for key in ("service", "node"):
        value = args.get(key)
        if isinstance(value, str) and value not in SERVICES:
            return (
                f"'{value}' is not in the IntelligenzIT service registry "
                f"(registered: {registry})."
            )

    threshold = args.get("threshold_gb")
    if name == "clear_disk_space" and threshold is not None and not isinstance(threshold, (int, float)):
        return "'threshold_gb' must be a number."

    return None


def execute_call(name: str, args: dict[str, Any]) -> str:
    """Run the (dummy) tool. Assumes `validate_call` already passed."""
    return TOOL_SPECS[name].run(**args)


def describe_call(name: str, args: dict[str, Any]) -> str:
    """Human-readable one-liner shown on the approval card."""
    spec = TOOL_SPECS[name]
    return _describe_call(spec.name, args, spec.action_title)


def tool_catalog_text() -> str:
    """Compact catalog rendered into the system prompt."""
    lines = []
    for spec in TOOL_SPECS.values():
        params = ", ".join(f"{param}: {schema.get('type', 'any')}" for param, schema in spec.params.items())
        lines.append(f"- {spec.name}({params}) — {spec.description} [{spec.kind}: risk {spec.risk}]")
    return "\n".join(lines)


def to_openai_tool(spec: ToolSpec) -> dict:
    """OpenAI-format tool schema for `bind_tools`."""
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": {
                "type": "object",
                "properties": spec.params,
                "required": spec.required,
            },
        },
    }
