import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from app.agent.graph import _approval_node
from app.main import ApproveRequest, ChatRequest, approve, chat


def _action_call(name, args):
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": name,
                "args": args,
                "id": "action-call",
                "type": "tool_call",
            }
        ],
    )


class FailurePathTests(unittest.TestCase):
    def test_rejection_does_not_execute_action(self):
        state = {"messages": [_action_call("restart_service", {"service": "user-db"})]}

        with (
            patch("app.agent.graph.interrupt", return_value="rejected"),
            patch("app.agent.graph.execute_call") as execute_call,
        ):
            result = _approval_node(state)

        execute_call.assert_not_called()
        self.assertIn("USER_REJECTED", result["messages"][0].content)

    def test_approval_without_pending_request_returns_conflict(self):
        graph = SimpleNamespace(get_state=lambda _config: SimpleNamespace(next=[]))

        with patch("app.main.app.state.graph", graph, create=True):
            with self.assertRaises(HTTPException) as raised:
                approve(ApproveRequest(thread_id="thread-1", decision="approved"))

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("Nothing is waiting", raised.exception.detail)

    def test_invalid_approval_input_is_rejected(self):
        with self.assertRaises(ValidationError):
            ApproveRequest(thread_id="thread-1", decision="maybe")

    def test_policy_permission_failure_blocks_action_before_approval(self):
        diagnosis = ToolMessage(
            content=json.dumps(
                {
                    "results": [
                        {"service": "storage-node-1", "status": "CRITICAL"}
                    ]
                }
            ),
            tool_call_id="diagnose-call",
            name="diagnose",
        )
        state = {
            "messages": [
                diagnosis,
                _action_call(
                    "clear_disk_space",
                    {"node": "storage-node-1", "threshold_gb": 10},
                ),
            ]
        }

        with (
            patch("app.agent.graph.interrupt") as interrupt,
            patch("app.agent.graph.execute_call") as execute_call,
        ):
            result = _approval_node(state)

        interrupt.assert_not_called()
        execute_call.assert_not_called()
        self.assertIn("POLICY_BLOCKED", result["messages"][0].content)

    def test_duplicate_approval_request_returns_conflict(self):
        pending = SimpleNamespace(
            next=["approval"],
            values={"messages": [_action_call("restart_service", {"service": "user-db"})]},
        )
        completed = SimpleNamespace(
            next=[],
            values={"messages": [AIMessage(content="Action rejected.")]},
        )

        class Graph:
            def __init__(self):
                self.snapshot = pending

            def get_state(self, _config):
                return self.snapshot

            def invoke(self, _command, _config):
                self.snapshot = completed

        with patch("app.main.app.state.graph", Graph(), create=True):
            response = approve(
                ApproveRequest(thread_id="thread-1", decision="rejected")
            )
            with self.assertRaises(HTTPException) as raised:
                approve(
                    ApproveRequest(thread_id="thread-1", decision="rejected")
                )

        self.assertEqual(response["type"], "message")
        self.assertEqual(raised.exception.status_code, 409)

    def test_chat_timeout_is_not_silently_reported_as_success(self):
        graph = SimpleNamespace(invoke=unittest.mock.Mock(side_effect=TimeoutError))

        with patch("app.main.app.state.graph", graph, create=True):
            with self.assertRaises(TimeoutError):
                chat(ChatRequest(message="check user-db"))

    def test_approved_tool_failure_is_propagated(self):
        state = {
            "messages": [
                _action_call("restart_service", {"service": "user-db"})
            ]
        }

        with (
            patch("app.agent.graph.interrupt", return_value="approved"),
            patch(
                "app.agent.graph.execute_call",
                side_effect=RuntimeError("tool unavailable"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "tool unavailable"):
                _approval_node(state)


if __name__ == "__main__":
    unittest.main()
