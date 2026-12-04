"""Ownership and canonical ordering guarantees for payload-schema metadata."""

from typing import Any

import pytest

from chronos.engine import SimulationEngine
from chronos.event_log import (
    EventInput,
    EventLog,
    EventLogError,
    PayloadSchema,
    event_log_from_json,
    event_log_to_json,
)


def _capture(
    schemas: dict[str, PayloadSchema],
    *,
    amount: Any = 5,
) -> EventLog:
    engine = SimulationEngine("payload-schema-contract")

    def record(event, simulation):
        simulation.state["amount"] = event.payload["amount"]

    engine.register("record", record)
    inputs = (EventInput(1, "record", {"amount": amount}),)
    for item in inputs:
        engine.schedule(item.time, item.event_type, item.payload)
    engine.run()
    return EventLog.capture(engine, inputs, payload_schemas=schemas)


def _registry(*, reverse: bool = False) -> dict[str, PayloadSchema]:
    entries = [
        (
            "record",
            PayloadSchema(
                required={"amount": "integer"},
                optional={"note": "string"},
            ),
        ),
        (
            "z-unused",
            PayloadSchema(required={"zeta": "string", "alpha": "integer"}),
        ),
        (
            "a-unused",
            PayloadSchema(optional={"zeta": "boolean", "alpha": "number"}),
        ),
    ]
    if reverse:
        entries.reverse()
    return dict(entries)


def test_payload_schema_snapshots_and_exposes_read_only_property_maps():
    required = {"amount": "integer"}
    optional = {"note": "string"}
    schema = PayloadSchema(required=required, optional=optional)

    required["amount"] = "string"
    required["later"] = "boolean"
    optional.clear()

    assert dict(schema.required) == {"amount": "integer"}
    assert dict(schema.optional) == {"note": "string"}
    with pytest.raises(TypeError):
        schema.required["amount"] = "string"
    with pytest.raises(TypeError):
        schema.optional["later"] = "boolean"


def test_event_log_snapshots_registry_and_serializes_schema_order_deterministically():
    registry = _registry()
    log = _capture(registry)
    encoded = event_log_to_json(log)

    registry.clear()
    registry["replacement"] = PayloadSchema(required={"value": "null"})

    assert "record" in log.payload_schemas
    assert "replacement" not in log.payload_schemas
    assert event_log_to_json(log) == encoded
    with pytest.raises(TypeError):
        log.payload_schemas["replacement"] = PayloadSchema()

    reversed_log = _capture(_registry(reverse=True))
    assert event_log_to_json(reversed_log) == encoded

    parsed = event_log_from_json(encoded)
    assert event_log_to_json(parsed) == encoded
    assert parsed.payload_schemas == log.payload_schemas


def test_number_payload_schema_accepts_floats_but_rejects_booleans():
    schemas = {"record": PayloadSchema(required={"amount": "number"})}
    valid = _capture(schemas, amount=5.5)
    encoded = event_log_to_json(valid)
    assert event_log_to_json(event_log_from_json(encoded)) == encoded

    invalid_input = EventInput(1, "record", {"amount": True})
    invalid = EventLog(
        valid.timeline_id,
        (invalid_input,),
        valid.events,
        valid.final_state_digest,
        payload_schemas=schemas,
    )
    with pytest.raises(EventLogError, match="must be number"):
        event_log_to_json(invalid)


def test_payload_schema_parser_rejects_duplicate_nested_property_keys():
    log = _capture({"record": PayloadSchema(required={"amount": "integer"})})
    encoded = event_log_to_json(log)
    duplicate = encoded.replace(
        '"required":{"amount":"integer"}',
        '"required":{"amount":"integer","amount":"string"}',
        1,
    )

    assert duplicate != encoded
    with pytest.raises(EventLogError, match="duplicate JSON object key: amount"):
        event_log_from_json(duplicate)


def test_event_log_parser_rejects_duplicate_keys_inside_payload_values():
    log = _capture(
        {"record": PayloadSchema(required={"amount": "object"})},
        amount={"nested": "value"},
    )
    encoded = event_log_to_json(log)
    duplicate = encoded.replace(
        '"amount":{"nested":"value"}',
        '"amount":{"nested":"value","nested":"tampered"}',
        1,
    )

    assert duplicate != encoded
    with pytest.raises(EventLogError, match="duplicate JSON object key: nested"):
        event_log_from_json(duplicate)


def test_event_log_parser_normalizes_excessive_json_nesting():
    log = _capture({"record": PayloadSchema(required={"amount": "integer"})})
    encoded = event_log_to_json(log)
    nested = "[" * 20_000 + "0" + "]" * 20_000
    source = encoded.replace(
        '"initial_state":{}',
        f'"initial_state":{{"nested":{nested}}}',
        1,
    )

    assert source != encoded
    assert '"schema_version":3' in source
    assert '"initial_state":{"nested":' in source
    with pytest.raises(
        EventLogError,
        match="event-log JSON exceeds the supported nesting depth",
    ):
        event_log_from_json(source)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda schema: schema.update({"unexpected": True}),
            "payload_schemas.*exactly",
        ),
        (
            lambda schema: schema.update({"allow_additional_properties": 1}),
            "allow_additional_properties must be a boolean",
        ),
        (
            lambda schema: schema["required"].update({"amount": "decimal"}),
            "unsupported payload type",
        ),
        (
            lambda schema: schema["optional"].update({"amount": "number"}),
            "payload properties cannot be both required and optional",
        ),
    ],
)
def test_payload_schema_parser_rejects_malformed_registry_entries(mutate, message):
    import json

    log = _capture({"record": PayloadSchema(required={"amount": "integer"})})
    document = json.loads(event_log_to_json(log))
    mutate(document["payload_schemas"]["record"])

    with pytest.raises(EventLogError, match=message):
        event_log_from_json(json.dumps(document))
