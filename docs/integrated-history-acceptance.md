# Integrated Historical-Integrity Acceptance Plan

Status: **acceptance specification; integration tests not yet implemented**

This document defines the cross-workstream acceptance gate for combining the existing record-ownership, persistence, and canonical-serialization changes. It does not replace those implementations or change any serialized format.

## Scope

The acceptance run must exercise the existing deterministic discrete-event scheduler, Lamport and vector clocks, declared causal provenance, isolated timeline forks, event-log validation, recorded-input replay, and state digest verification without changing their semantics.

The test must use deterministic handlers. Any random seed, clock value, network response, filesystem input, or other external dependency must be captured as an explicit input or controlled by the test.

## Required lifecycle

1. Construct a simulation with a JSON-native initial state and explicit driver inputs.
2. Execute the same registered deterministic handlers and capture the resulting event log.
3. Record the canonical event-log bytes and the final state digest.
4. Obtain public views of nested event payloads, initial state, snapshot state, queue/history entries, and continuation checkpoint/input/history/pending-event values.
5. Mutate each returned nested dictionary/list view. Re-read the record and assert that its canonical bytes and digest are unchanged.
6. Persist the original validated event log using the existing local single-writer persistence API.
7. Load the persisted record in a fresh process (or a fresh interpreter invocation) and validate it before replay.
8. Replay only the recorded driver inputs with the same deterministic handler definitions. Do not inject observed handler-generated events as new driver inputs.
9. Compare the replayed event history, final canonical state bytes, and final state digest with the original run.
10. Repeat the relevant checks for a timeline continuation, including its parent-checkpoint digest, branch-local inputs, and pending queue.

## Acceptance assertions

- Caller mutation of a returned public view does not alter the captured record.
- Serialization before and after those mutation attempts is byte-identical.
- Persisted and freshly loaded records pass the existing strict validators.
- Replay produces the same observed history and final state digest.
- Parent timeline state remains isolated from child-fork execution.
- A deliberately modified persisted checkpoint or digest is rejected by the existing integrity checks.
- A competing cooperative writer is rejected according to the documented single-writer contract.
- No test assumes that the digest authenticates a file or proves who created it.

## Compatibility matrix

The combined change must retain existing golden fixtures and parsers for:

- Event-log schemas v1, v2, and v3.
- Snapshot schemas v1 and v2.
- Timeline-continuation schemas v1 and v2.
- Canonical JSON v1 and its published byte-exact vectors.

Do not rewrite fixtures to make a regression pass. Any future incompatible wire-format or digest change requires a separately versioned contract and migration tests.

## Verification commands

Run from a clean checkout of the combined development head:

```bash
ruff check .
mypy src
pytest --cov=chronos --cov-report=term-missing --cov-fail-under=70
python scripts/verify_distributions.py
python benchmarks/run_benchmarks.py --events 100 --warmups 0 --repeats 3 --output /tmp/chronos-benchmark.json
python benchmarks/reproduce_matrix.py
```

Then require the configured Ubuntu, macOS, and Windows matrix on Python 3.11, 3.12, and 3.13. Record the exact commit SHA and workflow run URL. A green result on separate PR heads is not evidence that the combined commit passes.

## Operational and scientific boundaries

The persistence contract remains cooperative local single-writer file persistence. It is not a distributed event store, multi-writer database, consensus protocol, hostile-process security boundary, or universal power-loss guarantee.

Defensive copies protect documented public read boundaries; they are not a Python security sandbox. State digests are reproducibility checksums, not signatures or authenticity proofs. Replay executes registered Python handlers and cannot roll back external side effects.

Physical time travel, relativistic time manipulation, quantum-temporal effects, and closed timelike curves remain **unimplemented research directions** pending precise mathematical models and independent validation.

The Apache-2.0 license and all existing scheduler, clock, causality, and timeline semantics must remain unchanged.
