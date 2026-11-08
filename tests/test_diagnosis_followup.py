import json
import unittest

from langchain_core.messages import AIMessage, ToolMessage

from app.agent.graph import _approval_node, _diagnosis_followup


class DiagnosisFollowupTests(unittest.TestCase):
    def test_critical_fleet_proposes_restart_and_blocks_critical_storage_cleanup(self):
        results = [
            {
                "service": "payments-api",
                "status": "CRITICAL",
                "recent_errors": ["circuit breaker opened"],
            },
            {"service": "user-db", "status": "CRITICAL", "recent_errors": []},
            {
                "service": "storage-node-1",
                "status": "CRITICAL",
                "recent_errors": ["cleanup failed"],
            },
        ]
        diagnosis = ToolMessage(
            content=json.dumps({"results": results}),
            tool_call_id="diagnose-call",
            name="diagnose",
        )

        proposal = _diagnosis_followup([diagnosis])

        self.assertIsInstance(proposal, AIMessage)
        self.assertEqual(proposal.tool_calls[0]["name"], "restart_service")
        self.assertEqual(
            proposal.tool_calls[0]["args"], {"service": "payments-api"}
        )
        self.assertIn("Here's the plan:", proposal.content)
        self.assertIn("Can I restart payments-api?", proposal.content)
        self.assertIn("Waiting for your approval.", proposal.content)
        self.assertIn("storage-node-1", proposal.content)
        self.assertNotIn('"results"', proposal.content)
        self.assertNotIn("..", proposal.content)

        cleanup = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "clear_disk_space",
                    "args": {"node": "storage-node-1", "threshold_gb": 10},
                    "id": "cleanup-call",
                    "type": "tool_call",
                }
            ],
        )
        result = _approval_node({"messages": [diagnosis, cleanup]})
        self.assertIn("POLICY_BLOCKED", result["messages"][0].content)

    def test_critical_storage_only_stops_without_action(self):
        diagnosis = ToolMessage(
            content=json.dumps(
                {
                    "results": [
                        {
                            "service": "storage-node-1",
                            "status": "CRITICAL",
                            "recent_errors": ["cleanup failed"],
                        }
                    ]
                }
            ),
            tool_call_id="diagnose-call",
            name="diagnose",
        )

        response = _diagnosis_followup([diagnosis])

        self.assertIsInstance(response, AIMessage)
        self.assertFalse(response.tool_calls)
        self.assertIn("on-call engineer", response.content)

    def test_healthy_diagnosis_keeps_normal_report_path(self):
        diagnosis = ToolMessage(
            content=json.dumps(
                {
                    "results": [
                        {
                            "service": "payments-api",
                            "status": "HEALTHY",
                            "recent_errors": [],
                        }
                    ]
                }
            ),
            tool_call_id="diagnose-call",
            name="diagnose",
        )

        self.assertIsNone(_diagnosis_followup([diagnosis]))


if __name__ == "__main__":
    unittest.main()
