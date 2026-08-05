"""A thin read/write HTTP API over a :class:`CommandQueue`.

The PRD asks us to *validate and define* an API that exposes queue depth,
estimated processing time, and conflict status for FleetOps' warehouse
management system. This module does exactly that.

The routing logic lives in :class:`CommandQueueAPI.handle`, a pure function of
``(method, path, query, body) -> (status_code, payload)``. Keeping it free of
sockets makes it trivial to unit test. :func:`serve` wraps it in a stdlib
``http.server`` for manual exploration and demos.
"""

from __future__ import annotations

import json
import threading
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .models import CommandStatus, Operator, OperatorRole
from .queue import CommandQueue, InvalidTransition, UnknownCommand
from .serialization import alert_to_dict, command_to_dict, conflict_to_dict

Response = Tuple[int, Dict[str, object]]


class CommandQueueAPI:
    """Maps HTTP requests to queue operations.

    A single lock serialises mutations so the API is safe to drive from
    ``http.server``'s threaded handler.
    """

    def __init__(self, queue: Optional[CommandQueue] = None) -> None:
        self.queue = queue or CommandQueue()
        self._lock = threading.Lock()

    # -- helpers -------------------------------------------------------------

    def _command_payload(self, command_id: str) -> Dict[str, object]:
        command = self.queue.get(command_id)
        eta = self.queue.estimated_wait_seconds(command_id)
        return command_to_dict(command, eta)

    # -- routing -------------------------------------------------------------

    def handle(
        self,
        method: str,
        path: str,
        query: Optional[Dict[str, List[str]]] = None,
        body: Optional[Dict[str, object]] = None,
    ) -> Response:
        query = query or {}
        parts = [segment for segment in path.strip("/").split("/") if segment]

        try:
            if method == "GET" and parts == ["health"]:
                return 200, {"status": "ok"}

            if method == "GET" and parts == ["metrics"]:
                robot_id = _first(query.get("robot_id"))
                return 200, self.queue.metrics(robot_id)

            if method == "GET" and parts == ["queue"]:
                robot_id = _first(query.get("robot_id"))
                pending = [c for c in self.queue.pending() if robot_id is None or c.robot_id == robot_id]
                return 200, {
                    "queue_depth": self.queue.queue_depth(robot_id),
                    "estimated_drain_seconds": self.queue.metrics(robot_id)["estimated_drain_seconds"],
                    "pending": [self._command_payload(c.id) for c in pending],
                }

            if method == "GET" and parts == ["conflicts"]:
                return 200, {
                    "events": [conflict_to_dict(e) for e in self.queue.conflicts()],
                    "held_commands": [self._command_payload(c.id) for c in self.queue.held_commands()],
                }

            if method == "GET" and parts == ["commands"]:
                return 200, {"commands": [self._command_payload(c.id) for c in self.queue.commands()]}

            if method == "GET" and len(parts) == 2 and parts[0] == "commands":
                return 200, self._command_payload(parts[1])

            if method == "GET" and parts == ["alerts"]:
                operator_id = _first(query.get("operator_id"))
                return 200, {"alerts": [alert_to_dict(a) for a in self.queue.alerts(operator_id)]}

            if method == "POST" and parts == ["commands"]:
                return self._submit(body or {})

            if method == "POST" and len(parts) == 3 and parts[0] == "commands":
                return self._transition(parts[1], parts[2], body or {})

            return 404, {"error": "not found", "path": path}
        except UnknownCommand as exc:
            return 404, {"error": "unknown command", "command_id": str(exc)}
        except (InvalidTransition, ValueError, KeyError) as exc:
            return 400, {"error": str(exc)}

    # -- write operations ----------------------------------------------------

    def _submit(self, body: Dict[str, object]) -> Response:
        required = ("robot_id", "destination", "operator_id", "operator_name")
        missing = [field for field in required if not body.get(field)]
        if missing:
            return 400, {"error": "missing required fields", "fields": missing}

        role = OperatorRole(str(body.get("operator_role", "operator")))
        operator = Operator(id=str(body["operator_id"]), name=str(body["operator_name"]), role=role)
        with self._lock:
            result = self.queue.submit(
                robot_id=str(body["robot_id"]),
                destination=str(body["destination"]),
                operator=operator,
                idempotency_key=body.get("idempotency_key"),
                priority_boost=int(body.get("priority_boost", 0)),
            )
        payload = {
            "accepted": result.accepted,
            "duplicate_of": result.duplicate_of,
            "command": self._command_payload(result.command.id),
            "conflict": conflict_to_dict(result.conflict) if result.conflict else None,
            "alerts": [alert_to_dict(a) for a in result.alerts],
        }
        return (201 if result.accepted else 200), payload

    def _transition(self, command_id: str, action: str, body: Dict[str, object]) -> Response:
        with self._lock:
            if action == "confirm":
                self.queue.confirm(command_id)
            elif action == "fail":
                self.queue.fail(command_id, str(body.get("reason", "")))
            elif action == "resolve":
                self.queue.resolve_conflict(command_id, bool(body.get("requeue", False)))
            else:
                return 400, {"error": f"unknown action '{action}'"}
        return 200, self._command_payload(command_id)


def _first(values: Optional[List[str]]) -> Optional[str]:
    if not values:
        return None
    return values[0]


def serve(api: Optional[CommandQueueAPI] = None, host: str = "127.0.0.1", port: int = 8080):
    """Start a blocking stdlib HTTP server backed by ``api``."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    api = api or CommandQueueAPI()

    class Handler(BaseHTTPRequestHandler):
        def _dispatch(self, method: str) -> None:
            parsed = urlparse(self.path)
            body = None
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length:
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    self._write(400, {"error": "invalid JSON body"})
                    return
            status, payload = api.handle(method, parsed.path, parse_qs(parsed.query), body)
            self._write(status, payload)

        def _write(self, status: int, payload: Dict[str, object]) -> None:
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def log_message(self, *args) -> None:  # silence default logging
            return

    server = ThreadingHTTPServer((host, port), Handler)
    return server


if __name__ == "__main__":  # pragma: no cover - manual entrypoint
    httpd = serve()
    host, port = httpd.server_address
    print(f"Command queue API listening on http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()
