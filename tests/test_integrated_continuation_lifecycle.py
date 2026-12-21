"""Integrated ownership, persistence, and fresh-process replay for timeline continuations."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from chronos import (
    EventInput,
    Timeline,
    SimulationEngine,
    capture_timeline_continuation,
    read_timeline_continuation,
    replay_timeline_continuation,
    state_digest,
    timeline_continuation_to_json,
    write_timeline_continuation,
)


def _add(event, simulation):
    simulation.state["total"] = (
        simulation.state.get("total", 0) + event.payload["amount"]
    )


def _build_continuation():
    parent_engine = SimulationEngine("continuation-integration-root")
    parent_engine.state = {"total": 10, "tags": ["parent"]}
    parent_engine.register("add", _add)
    parent_engine.schedule(1, "add", {"amount": 2})
    parent_engine.run(max_events=1)

    parent = Timeline.capture("integration-checkpoint", parent_engine)
    branch = parent.fork("integration-branch", handlers={"add": _add})
    inputs = (EventInput(2, "add", {"amount": 5}),)
    for item in inputs:
        branch.schedule(item.time, item.event_type, item.payload)
    branch.run()
    return parent, branch, capture_timeline_continuation(parent, branch, inputs)


def test_continuation_is_immutable_persistable_and_replayable_in_fresh_process(
    tmp_path: Path,
) -> None:
    parent, branch, record = _build_continuation()
    canonical_before = timeline_continuation_to_json(record)
    digest_before = state_digest(branch.state)

    # Exercise detached public reads at every nested continuation boundary.
    record.checkpoint.state["tags"].append("caller-mutation")
    record.branch_inputs[0].payload["amount"] = 999
    record.events[-1].payload["amount"] = 888
    assert timeline_continuation_to_json(record) == canonical_before
    assert state_digest(branch.state) == digest_before

    target = tmp_path / "continuations" / "branch.json"
    write_timeline_continuation(target, record)
    loaded = read_timeline_continuation(target)
    assert timeline_continuation_to_json(loaded) == canonical_before

    project_root = Path(__file__).resolve().parents[1]
    source_root = project_root / "src"
    inherited_path = os.environ.get("PYTHONPATH", "")
    python_path = str(source_root)
    if inherited_path:
        python_path += os.pathsep + inherited_path
    environment = {**os.environ, "PYTHONPATH": python_path}
    script = """
import json
import sys
from chronos import (
    read_timeline_continuation,
    replay_timeline_continuation,
    state_digest,
    timeline_continuation_to_json,
)

def add(event, simulation):
    simulation.state["total"] = (
        simulation.state.get("total", 0) + event.payload["amount"]
    )

record = read_timeline_continuation(sys.argv[1])
engine = replay_timeline_continuation(record, {"add": add})
print(json.dumps({
    "canonical": timeline_continuation_to_json(record),
    "timeline_id": engine.timeline_id,
    "state": engine.state,
    "digest": state_digest(engine.state),
    "history_length": len(engine.history),
}, sort_keys=True, separators=(",", ":")))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(target)],
        cwd=project_root,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    child = json.loads(completed.stdout)
    assert child == {
        "canonical": canonical_before,
        "timeline_id": branch.timeline_id,
        "state": branch.state,
        "digest": digest_before,
        "history_length": len(branch.history),
    }

    replayed = replay_timeline_continuation(loaded, {"add": _add})
    assert replayed.snapshot() == branch.snapshot()
    assert replayed.history == branch.history
    assert replayed.timeline_id == branch.timeline_id
    assert state_digest(replayed.state) == digest_before
    assert parent.snapshot.history == branch.snapshot().history[: len(parent.snapshot.history)]
