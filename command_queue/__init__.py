"""Multi-operator route-override command queue.

Public API surface for the package. Import the pieces you need:

    from command_queue import CommandQueue, Operator, OperatorRole

See ``README.md`` for how these map onto the PRD goals.
"""

from .api import CommandQueueAPI, serve
from .models import (
    Alert,
    CommandStatus,
    ConflictEvent,
    Operator,
    OperatorRole,
    RouteOverrideCommand,
    SubmitResult,
)
from .queue import CommandQueue, InvalidTransition, UnknownCommand

__all__ = [
    "Alert",
    "CommandQueue",
    "CommandQueueAPI",
    "CommandStatus",
    "ConflictEvent",
    "InvalidTransition",
    "Operator",
    "OperatorRole",
    "RouteOverrideCommand",
    "SubmitResult",
    "UnknownCommand",
    "serve",
]
