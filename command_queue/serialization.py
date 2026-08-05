"""JSON-friendly serialisation for API responses.

Keeping serialisation separate from the domain models means the queue logic
never has to care about wire format, and the shape of the API payloads lives in
one reviewable place.
"""

from __future__ import annotations

from typing import Dict, Optional

from .models import Alert, ConflictEvent, RouteOverrideCommand


def command_to_dict(command: RouteOverrideCommand, eta_seconds: Optional[float] = None) -> Dict[str, object]:
    return {
        "id": command.id,
        "robot_id": command.robot_id,
        "destination": command.destination,
        "status": command.status.value,
        "operator": {
            "id": command.operator.id,
            "name": command.operator.name,
            "role": command.operator.role.value,
        },
        "priority": command.priority,
        "idempotency_key": command.idempotency_key,
        "conflict_with": command.conflict_with,
        "note": command.note,
        "timestamps": {
            "created_at": command.created_at,
            "queued_at": command.queued_at,
            "processing_at": command.processing_at,
            "resolved_at": command.resolved_at,
        },
        "estimated_wait_seconds": eta_seconds,
    }


def conflict_to_dict(event: ConflictEvent) -> Dict[str, object]:
    return {
        "id": event.id,
        "robot_id": event.robot_id,
        "incoming_command_id": event.incoming_command_id,
        "existing_command_id": event.existing_command_id,
        "winner_command_id": event.winner_command_id,
        "loser_command_id": event.loser_command_id,
        "incoming_operator_id": event.incoming_operator_id,
        "existing_operator_id": event.existing_operator_id,
        "created_at": event.created_at,
        "detail": event.detail,
    }


def alert_to_dict(alert: Alert) -> Dict[str, object]:
    return {
        "operator_id": alert.operator_id,
        "command_id": alert.command_id,
        "kind": alert.kind,
        "message": alert.message,
        "created_at": alert.created_at,
    }
