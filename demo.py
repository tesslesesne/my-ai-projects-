"""A runnable walk-through of a multi-operator shift handoff.

Run with::

    python demo.py

It reproduces the failure modes described in the PRD -- blind resubmissions,
opposite-direction reroutes of one robot, and a supervisor cutting the line --
and prints how the queue now surfaces state, suppresses duplicates, detects
conflicts, and routes by priority.
"""

from __future__ import annotations

import itertools

from command_queue import CommandQueue, Operator, OperatorRole


def make_clock():
    """A deterministic clock so the demo output is stable."""
    counter = itertools.count(0)
    return lambda: float(next(counter))


def banner(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


def main() -> None:
    queue = CommandQueue(avg_processing_seconds=3.0, clock=make_clock())

    dana = Operator(id="op-dana", name="Dana", role=OperatorRole.OPERATOR)
    raj = Operator(id="op-raj", name="Raj", role=OperatorRole.OPERATOR)
    sofia = Operator(id="sup-sofia", name="Sofia", role=OperatorRole.SUPERVISOR)

    banner("1) An operator submits, gets no feedback, and clicks again")
    first = queue.submit("robot-17", "dock-A", dana)
    print(f"  submit #1 -> accepted={first.accepted} status={first.command.status.value} id={first.command.id}")
    dup = queue.submit("robot-17", "dock-A", dana)
    print(f"  submit #2 -> accepted={dup.accepted} duplicate_of={dup.duplicate_of}")
    print(f"  alert: {dup.alerts[0].message}")
    print(f"  queue depth for robot-17: {queue.queue_depth('robot-17')} (deduplicated)")

    banner("2) Two operators reroute the SAME robot in opposite directions")
    raj_cmd = queue.submit("robot-17", "dock-Z", raj)
    print(f"  Raj -> dock-Z: accepted={raj_cmd.accepted} status={raj_cmd.command.status.value}")
    event = raj_cmd.conflict
    print(f"  conflict detected: {event.detail}")
    print(f"  alert to Raj: {raj_cmd.alerts[0].message}")
    print(f"  held commands: {[c.id for c in queue.held_commands()]}")

    banner("3) A supervisor issues a priority override during the surge")
    sofia_cmd = queue.submit("robot-17", "charging-bay", sofia)
    print(f"  Sofia (supervisor) -> charging-bay: accepted={sofia_cmd.accepted}")
    if sofia_cmd.conflict:
        print(f"  supersede: {sofia_cmd.conflict.detail}")
        for alert in sofia_cmd.alerts:
            print(f"  alert: {alert.message}")
    print(f"  pending order: {[(c.operator.name, c.destination) for c in queue.pending()]}")

    banner("4) Queue metrics an external WMS can poll")
    metrics = queue.metrics()
    for key, value in metrics.items():
        print(f"  {key}: {value}")

    banner("5) Drain the queue and observe terminal states")
    while True:
        nxt = queue.process_next()
        if nxt is None:
            break
        queue.confirm(nxt.id)
        print(f"  processed {nxt.id} ({nxt.operator.name} -> {nxt.destination}) -> confirmed")

    banner("6) Conflict audit log")
    for conflict in queue.conflicts():
        print(f"  [{conflict.id}] {conflict.detail}")

    print("\nFinal status counts:", queue.status_counts())


if __name__ == "__main__":
    main()
