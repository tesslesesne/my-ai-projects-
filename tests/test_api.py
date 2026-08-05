"""The HTTP API surface exposed to an external WMS."""

from __future__ import annotations

import unittest

from command_queue import CommandQueueAPI
from tests.helpers import make_queue


def submit_body(robot_id, destination, operator_id, name, role="operator", **extra):
    body = {
        "robot_id": robot_id,
        "destination": destination,
        "operator_id": operator_id,
        "operator_name": name,
        "operator_role": role,
    }
    body.update(extra)
    return body


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.api = CommandQueueAPI(make_queue())

    def test_health(self) -> None:
        status, payload = self.api.handle("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")

    def test_submit_returns_201_and_command(self) -> None:
        status, payload = self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        self.assertEqual(status, 201)
        self.assertTrue(payload["accepted"])
        self.assertEqual(payload["command"]["status"], "queued")

    def test_submit_missing_fields_is_400(self) -> None:
        status, payload = self.api.handle("POST", "/commands", body={"robot_id": "r1"})
        self.assertEqual(status, 400)
        self.assertIn("operator_id", payload["fields"])

    def test_duplicate_submit_returns_200_not_accepted(self) -> None:
        self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        status, payload = self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        self.assertEqual(status, 200)
        self.assertFalse(payload["accepted"])
        self.assertIsNotNone(payload["duplicate_of"])

    def test_conflict_is_reported_via_api(self) -> None:
        self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        self.api.handle("POST", "/commands", body=submit_body("r1", "dock-Z", "op-b", "Bob"))
        status, payload = self.api.handle("GET", "/conflicts")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["events"]), 1)
        self.assertEqual(len(payload["held_commands"]), 1)

    def test_metrics_endpoint(self) -> None:
        self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        self.api.handle("POST", "/commands", body=submit_body("r2", "dock-B", "op-b", "Bob"))
        status, payload = self.api.handle("GET", "/metrics")
        self.assertEqual(status, 200)
        self.assertEqual(payload["queue_depth"], 2)

    def test_queue_endpoint_filters_by_robot(self) -> None:
        self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        self.api.handle("POST", "/commands", body=submit_body("r2", "dock-B", "op-b", "Bob"))
        status, payload = self.api.handle("GET", "/queue", query={"robot_id": ["r1"]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["queue_depth"], 1)
        self.assertEqual(len(payload["pending"]), 1)

    def test_get_command_includes_eta(self) -> None:
        _, submitted = self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        command_id = submitted["command"]["id"]
        status, payload = self.api.handle("GET", f"/commands/{command_id}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["estimated_wait_seconds"], 0.0)

    def test_supervisor_priority_via_api(self) -> None:
        self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        status, payload = self.api.handle(
            "POST", "/commands", body=submit_body("r1", "dock-Z", "sup-c", "Carol", role="supervisor")
        )
        self.assertEqual(status, 201)
        self.assertTrue(payload["accepted"])
        self.assertIsNotNone(payload["conflict"])

    def test_confirm_transition_via_api(self) -> None:
        _, submitted = self.api.handle("POST", "/commands", body=submit_body("r1", "dock-A", "op-a", "Alice"))
        command_id = submitted["command"]["id"]
        self.api.queue.process_next()
        status, payload = self.api.handle("POST", f"/commands/{command_id}/confirm")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "confirmed")

    def test_unknown_command_is_404(self) -> None:
        status, _ = self.api.handle("GET", "/commands/nope")
        self.assertEqual(status, 404)

    def test_unknown_route_is_404(self) -> None:
        status, _ = self.api.handle("GET", "/does-not-exist")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
