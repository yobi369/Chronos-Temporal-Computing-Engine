"""Cross-boundary regression for captured, persisted, and replayed event histories."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from chronos.engine import SimulationEngine
from chronos.event_log import (
    EventInput,
    EventLog,
    PayloadSchema,
    event_log_to_json,
    read_event_log,
    replay_event_log,
    state_digest,
    write_event_log,
)


def _apply(event, simulation):
    payload = event.payload
    # Mutating a value returned by a public Event read must not mutate the
    # scheduler-owned record that will later be captured in the event log.
    payload["nested"]["values"].append("handler-local")
    simulation.state["total"] += payload["amount"]
    simulation.state["tags"].append(payload["tag"])
    if payload["spawn"]:
        simulation.schedule(
            event.time + 1,
            "apply",
            {
                "amount": 3,
                "tag": "generated",
                "spawn": False,
                "nested": {"values": [3]},
            },
        )


def _handlers():
    return {"apply": _apply}


def _build_record() -> tuple[SimulationEngine, EventLog]:
    engine = SimulationEngine("history-integration")
    engine.state = {"total": 10, "tags": ["initial"]}
    engine.register("apply", _apply)
    inputs = (
        EventInput(
            2,
            "apply",
            {
                "amount": 4,
                "tag": "driver",
                "spawn": True,
                "nested": {"values": [1, 2]},
            },
        ),
    )
    for item in inputs:
        engine.schedule(
            item.time,
            item.event_type,
            item.payload,
            parent_event_id=item.parent_event_id,
        )
    engine.run()
    schemas = {
        "apply": PayloadSchema(
            required={"amount": "integer", "tag": "string", "spawn": "boolean"},
            optional={"nested": "object"},
        )
    }
    return engine, EventLog.capture(engine, inputs, payload_schemas=schemas)


def test_history_survives_public_mutation_persistence_and_fresh_process_replay(
    tmp_path: Path,
) -> None:
    engine, record = _build_record()
    canonical_before = event_log_to_json(record)
    digest_before = state_digest(engine.state)

    # Mutate nested values obtained from the public read boundary. These
    # mutations must not change the captured log or its canonical bytes.
    input_view = record.initial_events[0].payload
    event_view = record.events[0].payload
    initial_state_view = record.initial_state
    input_view["nested"]["values"].append(99)
    event_view["nested"]["values"].append(100)
    initial_state_view["tags"].append("caller-mutation")

    assert event_log_to_json(record) == canonical_before
    assert state_digest(engine.state) == digest_before

    target = tmp_path / "history" / "run.json"
    write_event_log(target, record)
    loaded = read_event_log(target)
    assert event_log_to_json(loaded) == canonical_before

    # Re-run the exact persisted inputs in a separate interpreter. The child
    # process has no access to the original engine or its in-memory state.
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
from chronos.event_log import (
    event_log_to_json, read_event_log, replay_event_log, state_digest,
)

def apply(event, simulation):
    payload = event.payload
    payload["nested"]["values"].append("child-local")
    simulation.state["total"] += payload["amount"]
    simulation.state["tags"].append(payload["tag"])
    if payload["spawn"]:
        simulation.schedule(
            event.time + 1,
            "apply",
            {
                "amount": 3,
                "tag": "generated",
                "spawn": False,
                "nested": {"values": [3]},
            },
        )

record = read_event_log(sys.argv[1])
replayed = replay_event_log(record, {"apply": apply})
print(json.dumps({
    "canonical_log": event_log_to_json(record),
    "state": replayed.state,
    "digest": state_digest(replayed.state),
}, sort_keys=True, separators=(",", ":")))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(target)],
        cwd=project_root,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    child_result = json.loads(completed.stdout)
    assert child_result == {
        "canonical_log": canonical_before,
        "state": engine.state,
        "digest": digest_before,
    }

    # The same persisted record must also replay in the parent process.
    replayed = replay_event_log(loaded, _handlers())
    assert replayed.history == engine.history
    assert replayed.state == engine.state
    assert state_digest(replayed.state) == digest_before
