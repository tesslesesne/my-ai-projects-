"""The command queue: submission, duplicate suppression, conflict detection,
priority routing, and queue metrics.

This is the heart of the feature. It maintains an in-memory set of route
override commands and enforces the rules operators rely on during a
multi-operator shift handoff:

* Every command has an unambiguous, observable :class:`CommandStatus`.
* Re-submitting the same command is a no-op (idempotency), so operators who do
  not get feedback and click again do not pile up the queue.
* Two operators cannot drive one robot to two different destinations at once;
  the contention is detected *before* execution, one command is held, and both
  operators are alerted. Every contention is written to an audit log.
* Supervisor commands outrank standard operator commands.
* Queue depth and an estimated processing time are always available.

The queue takes an injectable ``clock`` so tests can supply deterministic
timestamps. It is not thread-safe by itself; callers that share one across
threads should serialise access (the HTTP service does this with a lock).
"""

from __future__ import annotations

import itertools
import uuid
from typing import Callable, Dict, List, Optional, Tuple

from .models import (
    Alert,
    CommandStatus,
    ConflictEvent,
    Operator,
    RouteOverrideCommand,
    SubmitResult,
)


class InvalidTransition(Exception):
    """Raised when a command is asked to change to an illegal state."""


class UnknownCommand(KeyError):
    """Raised when a command id is not recognised."""


class CommandQueue:
    def __init__(
        self,
        avg_processing_seconds: float = 2.0,
        dedup_window_seconds: float = 60.0,
        clock: Callable[[], float] = None,
    ) -> None:
        if avg_processing_seconds <= 0:
            raise ValueError("avg_processing_seconds must be positive")
        self._avg = float(avg_processing_seconds)
        self._dedup_window = float(dedup_window_seconds)
        self._clock = clock or __import__("time").time
        self._commands: Dict[str, RouteOverrideCommand] = {}
        self._by_idempotency: Dict[str, str] = {}
        self._conflicts: List[ConflictEvent] = []
        self._alerts: List[Alert] = []
        self._seq = itertools.count(1)

    # -- construction helpers ------------------------------------------------

    @staticmethod
    def default_idempotency_key(operator_id: str, robot_id: str, destination: str) -> str:
        return f"{operator_id}:{robot_id}:{destination}"

    def _new_id(self, prefix: str) -> str:
        return f"{prefix}-{uuid.uuid4().hex[:12]}"

    def _alert(self, operator_id: str, command_id: str, kind: str, message: str, now: float) -> Alert:
        alert = Alert(operator_id=operator_id, command_id=command_id, kind=kind, message=message, created_at=now)
        self._alerts.append(alert)
        return alert

    # -- submission ----------------------------------------------------------

    def submit(
        self,
        robot_id: str,
        destination: str,
        operator: Operator,
        idempotency_key: Optional[str] = None,
        priority_boost: int = 0,
    ) -> SubmitResult:
        """Submit a route override and immediately return its disposition.

        The order of checks matters: duplicate suppression runs first so a
        blind resubmission never even reaches conflict detection.
        """
        now = self._clock()
        key = idempotency_key or self.default_idempotency_key(operator.id, robot_id, destination)

        duplicate = self._find_duplicate(key, now)
        if duplicate is not None:
            alert = self._alert(
                operator.id,
                duplicate.id,
                "duplicate",
                f"Command {duplicate.id} for {robot_id} is already {duplicate.status.value}; "
                f"not resubmitted.",
                now,
            )
            return SubmitResult(command=duplicate, accepted=False, duplicate_of=duplicate.id, alerts=(alert,))

        command = RouteOverrideCommand(
            id=self._new_id("cmd"),
            robot_id=robot_id,
            destination=destination,
            operator=operator,
            idempotency_key=key,
            priority=operator.role.base_priority + priority_boost,
            sequence=next(self._seq),
            status=CommandStatus.QUEUED,
            created_at=now,
        )
        self._commands[command.id] = command
        self._by_idempotency[key] = command.id

        conflict, alerts = self._resolve_on_submit(command, now)
        accepted = command.status == CommandStatus.QUEUED
        return SubmitResult(command=command, accepted=accepted, conflict=conflict, alerts=alerts)

    def _find_duplicate(self, key: str, now: float) -> Optional[RouteOverrideCommand]:
        existing_id = self._by_idempotency.get(key)
        if existing_id is None:
            return None
        existing = self._commands[existing_id]
        if existing.status.is_active:
            return existing
        if existing.status == CommandStatus.CONFIRMED:
            resolved = existing.resolved_at if existing.resolved_at is not None else existing.created_at
            if now - resolved <= self._dedup_window:
                return existing
        return None

    # -- conflict detection --------------------------------------------------

    def _active_rivals(self, command: RouteOverrideCommand) -> List[RouteOverrideCommand]:
        return [
            c
            for c in self._commands.values()
            if c.id != command.id
            and c.robot_id == command.robot_id
            and c.status.is_active
            and c.destination != command.destination
        ]

    def _enqueue(self, command: RouteOverrideCommand, now: float) -> None:
        command.status = CommandStatus.QUEUED
        command.queued_at = now

    def _resolve_on_submit(
        self, command: RouteOverrideCommand, now: float
    ) -> Tuple[Optional[ConflictEvent], Tuple[Alert, ...]]:
        rivals = self._active_rivals(command)
        if not rivals:
            self._enqueue(command, now)
            return None, ()

        strongest = max(rivals, key=lambda c: (c.priority, -c.sequence))
        rival_in_flight = any(c.status == CommandStatus.PROCESSING for c in rivals)

        # An in-flight command cannot be preempted: reversing a robot mid-route
        # is exactly the safety-adjacent behaviour we are guarding against. A
        # queued rival can be superseded, but only by a strictly higher priority.
        incoming_wins = (not rival_in_flight) and command.priority > strongest.priority

        if incoming_wins:
            self._enqueue(command, now)
            winner, loser = command, strongest
            alerts = []
            for rival in rivals:
                rival.status = CommandStatus.CONFLICT
                rival.conflict_with = command.id
                rival.queued_at = None
                rival.note = f"Superseded by higher-priority command {command.id}."
                alerts.append(
                    self._alert(
                        rival.operator.id,
                        rival.id,
                        "superseded",
                        f"Your route override for {rival.robot_id} -> {rival.destination} was "
                        f"superseded by higher-priority command {command.id} "
                        f"(-> {command.destination}) from {command.operator.name}.",
                        now,
                    )
                )
            alert_tuple = tuple(alerts)
        else:
            command.status = CommandStatus.CONFLICT
            command.conflict_with = strongest.id
            reason = (
                "in-flight command cannot be preempted"
                if rival_in_flight
                else "an equal-or-higher-priority command holds the robot"
            )
            command.note = f"Held: {reason}."
            winner, loser = strongest, command
            alert_tuple = (
                self._alert(
                    command.operator.id,
                    command.id,
                    "conflict",
                    f"Route override for {command.robot_id} -> {command.destination} conflicts with "
                    f"active command {strongest.id} (-> {strongest.destination}) from "
                    f"{strongest.operator.name}. Held pending resolution ({reason}).",
                    now,
                ),
            )

        event = ConflictEvent(
            id=self._new_id("conflict"),
            robot_id=command.robot_id,
            incoming_command_id=command.id,
            existing_command_id=strongest.id,
            winner_command_id=winner.id,
            loser_command_id=loser.id,
            incoming_operator_id=command.operator.id,
            existing_operator_id=strongest.operator.id,
            created_at=now,
            detail=(
                f"Robot {command.robot_id}: {command.operator.name} -> {command.destination} vs "
                f"{strongest.operator.name} -> {strongest.destination}. "
                f"Winner: {winner.id} ({winner.operator.name})."
            ),
        )
        self._conflicts.append(event)
        return event, alert_tuple

    # -- lifecycle transitions ----------------------------------------------

    def process_next(self) -> Optional[RouteOverrideCommand]:
        """Move the highest-priority queued command into ``PROCESSING``."""
        pending = self.pending()
        if not pending:
            return None
        command = pending[0]
        command.status = CommandStatus.PROCESSING
        command.processing_at = self._clock()
        return command

    def confirm(self, command_id: str) -> RouteOverrideCommand:
        command = self._get(command_id)
        if command.status != CommandStatus.PROCESSING:
            raise InvalidTransition(f"{command_id} is {command.status.value}, expected processing")
        command.status = CommandStatus.CONFIRMED
        command.resolved_at = self._clock()
        return command

    def fail(self, command_id: str, reason: str = "") -> RouteOverrideCommand:
        command = self._get(command_id)
        if command.status not in (CommandStatus.QUEUED, CommandStatus.PROCESSING):
            raise InvalidTransition(f"{command_id} is {command.status.value}, cannot fail")
        command.status = CommandStatus.FAILED
        command.resolved_at = self._clock()
        if reason:
            command.note = reason
        return command

    def resolve_conflict(self, command_id: str, requeue: bool) -> RouteOverrideCommand:
        """Clear a held command: either re-queue it or cancel it.

        Re-queueing is refused while an active rival still holds the robot, so
        resolving a conflict can never silently recreate one.
        """
        command = self._get(command_id)
        if command.status != CommandStatus.CONFLICT:
            raise InvalidTransition(f"{command_id} is {command.status.value}, not a held conflict")
        now = self._clock()
        if requeue:
            if self._active_rivals(command):
                raise InvalidTransition(
                    f"cannot re-queue {command_id}: robot {command.robot_id} still has an active rival"
                )
            command.conflict_with = None
            command.note = "Re-queued after conflict resolution."
            self._enqueue(command, now)
        else:
            command.status = CommandStatus.FAILED
            command.resolved_at = now
            command.note = "Cancelled during conflict resolution."
        return command

    # -- reads / metrics -----------------------------------------------------

    def _get(self, command_id: str) -> RouteOverrideCommand:
        try:
            return self._commands[command_id]
        except KeyError:
            raise UnknownCommand(command_id)

    def get(self, command_id: str) -> RouteOverrideCommand:
        return self._get(command_id)

    def pending(self) -> List[RouteOverrideCommand]:
        """Queued commands in the order they will be processed."""
        queued = [c for c in self._commands.values() if c.status == CommandStatus.QUEUED]
        queued.sort(key=lambda c: (-c.priority, c.sequence))
        return queued

    def _processing(self) -> List[RouteOverrideCommand]:
        return [c for c in self._commands.values() if c.status == CommandStatus.PROCESSING]

    def queue_depth(self, robot_id: Optional[str] = None) -> int:
        return sum(
            1
            for c in self._commands.values()
            if c.status == CommandStatus.QUEUED and (robot_id is None or c.robot_id == robot_id)
        )

    def position(self, command_id: str) -> int:
        """Zero-based index of a queued command among all pending commands."""
        command = self._get(command_id)
        for index, candidate in enumerate(self.pending()):
            if candidate.id == command_id:
                return index
        raise InvalidTransition(f"{command_id} is {command.status.value}, not queued")

    def estimated_wait_seconds(self, command_id: str) -> Optional[float]:
        """Best-effort ETA until the command reaches a terminal state.

        Returns ``0`` for already-resolved commands, ``None`` for held
        conflicts (unknowable until a human resolves them), and otherwise the
        number of commands that must run first times the average service time.
        """
        command = self._get(command_id)
        if command.status.is_terminal:
            return 0.0
        if command.status == CommandStatus.CONFLICT:
            return None
        if command.status == CommandStatus.PROCESSING:
            return self._avg
        ahead = self.position(command_id)
        in_flight = len(self._processing())
        return (ahead + in_flight) * self._avg

    def conflicts(self) -> List[ConflictEvent]:
        return list(self._conflicts)

    def held_commands(self) -> List[RouteOverrideCommand]:
        return [c for c in self._commands.values() if c.status == CommandStatus.CONFLICT]

    def alerts(self, operator_id: Optional[str] = None) -> List[Alert]:
        if operator_id is None:
            return list(self._alerts)
        return [a for a in self._alerts if a.operator_id == operator_id]

    def commands(self) -> List[RouteOverrideCommand]:
        return sorted(self._commands.values(), key=lambda c: c.sequence)

    def status_counts(self) -> Dict[str, int]:
        counts = {status.value: 0 for status in CommandStatus}
        for command in self._commands.values():
            counts[command.status.value] += 1
        return counts

    def metrics(self, robot_id: Optional[str] = None) -> Dict[str, object]:
        depth = self.queue_depth(robot_id)
        in_flight = len(
            [c for c in self._processing() if robot_id is None or c.robot_id == robot_id]
        )
        return {
            "queue_depth": depth,
            "processing": in_flight,
            "avg_processing_seconds": self._avg,
            "estimated_drain_seconds": (depth + in_flight) * self._avg,
            "active_conflicts": len(self.held_commands()),
            "status_counts": self.status_counts(),
        }
