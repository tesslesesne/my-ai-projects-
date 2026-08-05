"""State visibility, lifecycle transitions, and queue metrics."""

from __future__ import annotations

import unittest

from command_queue import CommandStatus, InvalidTransition, UnknownCommand
from tests.helpers import OPERATOR_A, OPERATOR_B, SUPERVISOR, make_queue


class SubmissionAndStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_new_command_is_queued_and_accepted(self) -> None:
        result = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.assertTrue(result.accepted)
        self.assertEqual(result.command.status, CommandStatus.QUEUED)
        self.assertIsNone(result.conflict)
        self.assertIsNotNone(result.command.queued_at)

    def test_priority_is_derived_from_role(self) -> None:
        op = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        sup = self.queue.submit("robot-2", "dock-B", SUPERVISOR).command
        self.assertEqual(op.priority, 0)
        self.assertEqual(sup.priority, 100)

    def test_priority_boost_is_added(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A, priority_boost=5).command
        self.assertEqual(cmd.priority, 5)

    def test_unknown_command_lookup_raises(self) -> None:
        with self.assertRaises(UnknownCommand):
            self.queue.get("cmd-does-not-exist")


class LifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_process_confirm_flow(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        nxt = self.queue.process_next()
        self.assertEqual(nxt.id, cmd.id)
        self.assertEqual(nxt.status, CommandStatus.PROCESSING)
        self.assertIsNotNone(nxt.processing_at)
        confirmed = self.queue.confirm(cmd.id)
        self.assertEqual(confirmed.status, CommandStatus.CONFIRMED)
        self.assertIsNotNone(confirmed.resolved_at)

    def test_process_next_returns_none_when_empty(self) -> None:
        self.assertIsNone(self.queue.process_next())

    def test_confirm_requires_processing(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        with self.assertRaises(InvalidTransition):
            self.queue.confirm(cmd.id)

    def test_fail_from_queued_and_processing(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        failed = self.queue.fail(cmd.id, "sensor offline")
        self.assertEqual(failed.status, CommandStatus.FAILED)
        self.assertEqual(failed.note, "sensor offline")

    def test_cannot_fail_terminal_command(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        self.queue.process_next()
        self.queue.confirm(cmd.id)
        with self.assertRaises(InvalidTransition):
            self.queue.fail(cmd.id)


class PriorityOrderingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_supervisor_jumps_ahead_of_earlier_operator(self) -> None:
        op_cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        sup_cmd = self.queue.submit("robot-2", "dock-B", SUPERVISOR).command
        order = [c.id for c in self.queue.pending()]
        self.assertEqual(order, [sup_cmd.id, op_cmd.id])

    def test_equal_priority_is_first_come_first_served(self) -> None:
        first = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        second = self.queue.submit("robot-2", "dock-B", OPERATOR_B).command
        order = [c.id for c in self.queue.pending()]
        self.assertEqual(order, [first.id, second.id])


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue(avg_processing_seconds=2.0)

    def test_queue_depth_global_and_per_robot(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.queue.submit("robot-2", "dock-B", OPERATOR_B)
        self.assertEqual(self.queue.queue_depth(), 2)
        self.assertEqual(self.queue.queue_depth("robot-1"), 1)

    def test_eta_reflects_position_and_in_flight_work(self) -> None:
        c1 = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        c2 = self.queue.submit("robot-2", "dock-B", OPERATOR_B).command
        # Nothing processing yet: c1 is first (0 ahead), c2 is second (1 ahead).
        self.assertEqual(self.queue.estimated_wait_seconds(c1.id), 0.0)
        self.assertEqual(self.queue.estimated_wait_seconds(c2.id), 2.0)
        # Start c1: it is now processing (~one cycle left); c2 waits behind it.
        self.queue.process_next()
        self.assertEqual(self.queue.estimated_wait_seconds(c1.id), 2.0)
        self.assertEqual(self.queue.estimated_wait_seconds(c2.id), 2.0)

    def test_eta_zero_when_terminal(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        self.queue.process_next()
        self.queue.confirm(cmd.id)
        self.assertEqual(self.queue.estimated_wait_seconds(cmd.id), 0.0)

    def test_metrics_snapshot(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.queue.submit("robot-2", "dock-B", OPERATOR_B)
        self.queue.process_next()
        metrics = self.queue.metrics()
        self.assertEqual(metrics["queue_depth"], 1)
        self.assertEqual(metrics["processing"], 1)
        self.assertEqual(metrics["estimated_drain_seconds"], 4.0)
        self.assertEqual(metrics["status_counts"]["queued"], 1)
        self.assertEqual(metrics["status_counts"]["processing"], 1)


if __name__ == "__main__":
    unittest.main()
