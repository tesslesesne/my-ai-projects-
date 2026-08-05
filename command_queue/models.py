"""Domain models for the multi-operator route-override command queue.

These types describe the *state* that operators need visibility into during a
shift handoff: what commands exist, which robot they target, who submitted
them, and where each one is in its lifecycle.

The models are deliberately plain dataclasses with no behaviour beyond simple
derived properties. All state transitions live in
:class:`command_queue.queue.CommandQueue` so there is a single place to reason
about correctness.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Optional, Tuple


class OperatorRole(enum.Enum):
    """The role an operator holds during a shift.

    Supervisors outrank standard operators. When two commands contend for the
    same robot, role is the primary input to priority routing.
    """

    OPERATOR = "operator"
    SUPERVISOR = "supervisor"

    @property
    def base_priority(self) -> int:
        return {OperatorRole.OPERATOR: 0, OperatorRole.SUPERVISOR: 100}[self]


class CommandStatus(enum.Enum):
    """Lifecycle states surfaced to operators.

    ``QUEUED`` and ``PROCESSING`` are *active*: the command still occupies the
    robot. ``CONFIRMED``, ``FAILED`` and ``DUPLICATE`` are *terminal*.
    ``CONFLICT`` is a held state: the command was neither executed nor rejected
    outright; it is waiting for a human to resolve a contention.
    """

    QUEUED = "queued"
    PROCESSING = "processing"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    CONFLICT = "conflict"
    DUPLICATE = "duplicate"

    @property
    def is_active(self) -> bool:
        return self in (CommandStatus.QUEUED, CommandStatus.PROCESSING)

    @property
    def is_terminal(self) -> bool:
        return self in (
            CommandStatus.CONFIRMED,
            CommandStatus.FAILED,
            CommandStatus.DUPLICATE,
        )


@dataclass(frozen=True)
class Operator:
    """A person issuing route overrides from the operator console."""

    id: str
    name: str
    role: OperatorRole = OperatorRole.OPERATOR


@dataclass
class RouteOverrideCommand:
    """A single request to send ``robot_id`` to ``destination``.

    ``priority`` is materialised at submission time from the operator role plus
    any explicit boost, so the queue never has to re-derive it. ``sequence`` is
    a monotonic tie-breaker that preserves first-come ordering within a
    priority band.
    """

    id: str
    robot_id: str
    destination: str
    operator: Operator
    idempotency_key: str
    priority: int
    sequence: int
    status: CommandStatus = CommandStatus.QUEUED
    created_at: float = 0.0
    queued_at: Optional[float] = None
    processing_at: Optional[float] = None
    resolved_at: Optional[float] = None
    conflict_with: Optional[str] = None
    note: str = ""


@dataclass(frozen=True)
class Alert:
    """A message pushed to an operator so they get feedback without polling."""

    operator_id: str
    command_id: str
    kind: str  # "duplicate" | "conflict" | "superseded"
    message: str
    created_at: float


@dataclass(frozen=True)
class ConflictEvent:
    """An audit record for a detected contention on a single robot.

    Every field the Jira acceptance criteria call for is captured here: the
    robot, both commands, both operator identities, a timestamp, and which
    command won.
    """

    id: str
    robot_id: str
    incoming_command_id: str
    existing_command_id: str
    winner_command_id: str
    loser_command_id: str
    incoming_operator_id: str
    existing_operator_id: str
    created_at: float
    detail: str


@dataclass(frozen=True)
class SubmitResult:
    """What the caller learns the instant they submit a command.

    ``accepted`` is ``True`` only when the command was newly queued. A duplicate
    resubmission returns ``accepted=False`` with ``duplicate_of`` set; a losing
    conflict returns ``accepted=False`` with the command held in
    :attr:`CommandStatus.CONFLICT`.
    """

    command: RouteOverrideCommand
    accepted: bool
    duplicate_of: Optional[str] = None
    conflict: Optional[ConflictEvent] = None
    alerts: Tuple[Alert, ...] = field(default_factory=tuple)
