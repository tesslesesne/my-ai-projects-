"""Shared test fixtures: a deterministic clock and stock operators."""

from __future__ import annotations

import itertools

from command_queue import CommandQueue, Operator, OperatorRole


class FakeClock:
    """A monotonic clock the tests advance explicitly."""

    def __init__(self, start: float = 1000.0) -> None:
        self._counter = itertools.count(0)
        self._start = start
        self.step = 1.0

    def __call__(self) -> float:
        return self._start + next(self._counter) * self.step


def make_queue(**kwargs) -> CommandQueue:
    kwargs.setdefault("clock", FakeClock())
    kwargs.setdefault("avg_processing_seconds", 2.0)
    return CommandQueue(**kwargs)


OPERATOR_A = Operator(id="op-a", name="Alice", role=OperatorRole.OPERATOR)
OPERATOR_B = Operator(id="op-b", name="Bob", role=OperatorRole.OPERATOR)
SUPERVISOR = Operator(id="sup-c", name="Carol", role=OperatorRole.SUPERVISOR)
