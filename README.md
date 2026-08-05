# my-ai-projects-
Notion Technical Enablement

## Multi-operator command queue: visibility & conflict safeguards

This project implements the feature described in the PRD *"Multi-operator
command queue needs visibility and conflict safeguards."* During busy shift
handoffs, several operators issue route-override commands to the same robot
fleet at once. Today they get no feedback on whether a command is queued,
processing, confirmed, or failed, so they resubmit (piling up the queue) and
sometimes send one robot in two opposite directions at once.

The `command_queue` package is a self-contained, dependency-free core that
makes command state observable and makes dangerous contention impossible to
miss.

### What it does (mapped to the PRD)

| PRD requirement | Where it lives |
| --- | --- |
| **Must** — show `queued` / `processing` / `confirmed` / `failed` state | `CommandStatus` + lifecycle methods in `queue.py` |
| **Must** — prevent duplicate submissions | idempotency keys + dedup window (`submit`, `_find_duplicate`) |
| **Must** — detect conflicting commands *before* execution and alert the affected operator | `_resolve_on_submit` / `_active_rivals` |
| **Must** — log conflicts with operator identity + timestamps | `ConflictEvent` audit log (`conflicts()`) |
| **Should** — real-time queue depth and estimated processing time | `queue_depth()`, `estimated_wait_seconds()`, `metrics()` |
| **Should** — supervisor priority routing | `OperatorRole` priority + `pending()` ordering |
| **Could** — expose queue depth / ETA / conflict status via API | `command_queue/api.py` |

### Key design decisions

- **Duplicate suppression runs before conflict detection.** A blind
  resubmission should be a no-op, not a new contender for the robot.
- **In-flight commands are never preempted.** Reversing a robot mid-route is
  the exact safety-adjacent behaviour we are guarding against, so even a
  supervisor override is *held* rather than allowed to flip a `processing`
  command. A queued command, by contrast, can be superseded by a strictly
  higher priority.
- **Conflicts are held, not silently dropped.** The losing command moves to a
  `conflict` state and its operator is alerted; a human resolves it by
  re-queueing or cancelling, and re-queueing is refused while a rival still
  holds the robot.

### Try it

```bash
python demo.py          # narrated multi-operator handoff scenario
python -m unittest      # run the test suite
python -m command_queue.api   # start the JSON API on 127.0.0.1:8080
```

### API endpoints

| Method & path | Purpose |
| --- | --- |
| `GET /health` | Liveness check |
| `GET /metrics?robot_id=` | Queue depth, in-flight count, estimated drain time, status counts |
| `GET /queue?robot_id=` | Depth + ordered pending commands with ETAs |
| `GET /conflicts` | Conflict audit events and currently held commands |
| `GET /commands` / `GET /commands/{id}` | Command list / single command with ETA |
| `GET /alerts?operator_id=` | Operator-facing alerts |
| `POST /commands` | Submit a route override |
| `POST /commands/{id}/confirm` \| `/fail` \| `/resolve` | Lifecycle transitions |
