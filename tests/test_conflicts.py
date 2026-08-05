"""Conflict detection, supervisor priority, and safe resolution."""

from __future__ import annotations

import unittest

from command_queue import CommandStatus, InvalidTransition
from tests.helpers import OPERATOR_A, OPERATOR_B, SUPERVISOR, make_queue


class ConflictDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_opposite_directions_same_robot_are_detected(self) -> None:
        first = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        second = self.queue.submit("robot-1", "dock-Z", OPERATOR_B)
        self.assertFalse(second.accepted)
        self.assertEqual(second.command.status, CommandStatus.CONFLICT)
        self.assertEqual(first.command.status, CommandStatus.QUEUED)
        self.assertIsNotNone(second.conflict)

    def test_conflict_event_records_both_operators_and_timestamp(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        result = self.queue.submit("robot-1", "dock-Z", OPERATOR_B)
        event = result.conflict
        self.assertEqual(event.robot_id, "robot-1")
        self.assertEqual(event.incoming_operator_id, OPERATOR_B.id)
        self.assertEqual(event.existing_operator_id, OPERATOR_A.id)
        self.assertIsInstance(event.created_at, float)
        self.assertEqual(len(self.queue.conflicts()), 1)

    def test_loser_operator_is_alerted(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        result = self.queue.submit("robot-1", "dock-Z", OPERATOR_B)
        self.assertEqual(result.alerts[0].kind, "conflict")
        self.assertEqual(result.alerts[0].operator_id, OPERATOR_B.id)

    def test_same_destination_is_not_a_conflict(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        second = self.queue.submit("robot-1", "dock-A", OPERATOR_B)
        self.assertTrue(second.accepted)
        self.assertEqual(second.command.status, CommandStatus.QUEUED)
        self.assertEqual(self.queue.conflicts(), [])

    def test_different_robots_do_not_conflict(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        second = self.queue.submit("robot-2", "dock-Z", OPERATOR_B)
        self.assertTrue(second.accepted)


class SupervisorPriorityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_supervisor_supersedes_queued_operator_command(self) -> None:
        op = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        sup = self.queue.submit("robot-1", "dock-Z", SUPERVISOR)
        self.assertTrue(sup.accepted)
        self.assertEqual(sup.command.status, CommandStatus.QUEUED)
        self.assertEqual(self.queue.get(op.command.id).status, CommandStatus.CONFLICT)
        self.assertEqual(sup.alerts[0].kind, "superseded")
        self.assertEqual(sup.alerts[0].operator_id, OPERATOR_A.id)

    def test_operator_cannot_supersede_supervisor(self) -> None:
        self.queue.submit("robot-1", "dock-A", SUPERVISOR)
        op = self.queue.submit("robot-1", "dock-Z", OPERATOR_A)
        self.assertFalse(op.accepted)
        self.assertEqual(op.command.status, CommandStatus.CONFLICT)

    def test_in_flight_command_is_never_preempted(self) -> None:
        op = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.queue.process_next()  # op is now PROCESSING
        sup = self.queue.submit("robot-1", "dock-Z", SUPERVISOR)
        self.assertFalse(sup.accepted)
        self.assertEqual(sup.command.status, CommandStatus.CONFLICT)
        self.assertEqual(self.queue.get(op.command.id).status, CommandStatus.PROCESSING)


class ConflictResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_cannot_requeue_while_rival_is_active(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        held = self.queue.submit("robot-1", "dock-Z", OPERATOR_B).command
        with self.assertRaises(InvalidTransition):
            self.queue.resolve_conflict(held.id, requeue=True)

    def test_requeue_after_rival_clears(self) -> None:
        winner = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        held = self.queue.submit("robot-1", "dock-Z", OPERATOR_B).command
        self.queue.fail(winner.id, "aborted")
        resolved = self.queue.resolve_conflict(held.id, requeue=True)
        self.assertEqual(resolved.status, CommandStatus.QUEUED)
        self.assertIsNone(resolved.conflict_with)

    def test_cancel_held_command(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        held = self.queue.submit("robot-1", "dock-Z", OPERATOR_B).command
        resolved = self.queue.resolve_conflict(held.id, requeue=False)
        self.assertEqual(resolved.status, CommandStatus.FAILED)

    def test_resolve_requires_conflict_state(self) -> None:
        cmd = self.queue.submit("robot-1", "dock-A", OPERATOR_A).command
        with self.assertRaises(InvalidTransition):
            self.queue.resolve_conflict(cmd.id, requeue=True)

    def test_held_command_has_no_eta(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        held = self.queue.submit("robot-1", "dock-Z", OPERATOR_B).command
        self.assertIsNone(self.queue.estimated_wait_seconds(held.id))


if __name__ == "__main__":
    unittest.main()
