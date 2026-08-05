"""Duplicate suppression -- the direct fix for "operators resubmit"."""

from __future__ import annotations

import unittest

from command_queue import CommandStatus
from tests.helpers import OPERATOR_A, OPERATOR_B, make_queue


class DuplicateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = make_queue()

    def test_resubmitting_active_command_is_deduplicated(self) -> None:
        first = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        second = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.assertTrue(first.accepted)
        self.assertFalse(second.accepted)
        self.assertEqual(second.duplicate_of, first.command.id)
        self.assertEqual(second.command.id, first.command.id)
        self.assertEqual(self.queue.queue_depth("robot-1"), 1)

    def test_duplicate_emits_alert(self) -> None:
        self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        second = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.assertEqual(len(second.alerts), 1)
        self.assertEqual(second.alerts[0].kind, "duplicate")

    def test_explicit_idempotency_key_is_honoured(self) -> None:
        first = self.queue.submit("robot-1", "dock-A", OPERATOR_A, idempotency_key="k-1")
        second = self.queue.submit("robot-1", "dock-B", OPERATOR_A, idempotency_key="k-1")
        self.assertFalse(second.accepted)
        self.assertEqual(second.duplicate_of, first.command.id)

    def test_different_operators_same_destination_is_not_a_duplicate(self) -> None:
        first = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        second = self.queue.submit("robot-1", "dock-A", OPERATOR_B)
        self.assertTrue(second.accepted)
        self.assertIsNone(second.conflict)
        self.assertEqual(self.queue.queue_depth("robot-1"), 2)

    def test_recently_confirmed_command_is_still_deduplicated(self) -> None:
        first = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.queue.process_next()
        self.queue.confirm(first.command.id)
        again = self.queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.assertFalse(again.accepted)
        self.assertEqual(again.command.status, CommandStatus.CONFIRMED)

    def test_confirmed_command_outside_window_is_reaccepted(self) -> None:
        queue = make_queue(dedup_window_seconds=0.5)
        first = queue.submit("robot-1", "dock-A", OPERATOR_A)
        queue.process_next()
        queue.confirm(first.command.id)
        again = queue.submit("robot-1", "dock-A", OPERATOR_A)
        self.assertTrue(again.accepted)
        self.assertNotEqual(again.command.id, first.command.id)


if __name__ == "__main__":
    unittest.main()
