"""Datasheet -> DB ingestion with a human approval gate (§5 sequence diagram).

Flow: LLM extracts a candidate JSON against the pydantic schema -> schema/unit
validation (with retry material in the error text) -> the candidate is QUEUED,
never inserted -> a human approves via `df db approve` -> insert at P0.
Bench data later upgrades individual parameters to P2 (L8).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from droneforge.core.components import parse_component

_KIND_SCHEMAS = ("motor", "esc", "battery", "prop", "fc", "radio", "sensor", "tube")


def extraction_prompt(kind: str) -> tuple[str, str]:
    """(system, user-template) pair for extracting one component of `kind`."""
    if kind not in _KIND_SCHEMAS:
        raise KeyError(f"unknown component kind '{kind}'")
    from droneforge.core import components as c

    model = {
        "motor": c.Motor, "esc": c.ESC, "battery": c.Battery,
        "prop": c.Propeller, "fc": c.FlightController, "radio": c.Radio,
        "sensor": c.SensorComponent, "tube": c.TubeStock,
    }[kind]
    schema = json.dumps(model.model_json_schema(), indent=2)
    system = (
        "You extract component parameters from vendor datasheets into JSON. "
        "Every physical quantity MUST be written as a string with units "
        "('132 g', '1950 rpm/V') or as an object with magnitude/unit/"
        "provenance/source. Use provenance 'P0' and cite the datasheet page in "
        "'source'. If a value is absent, omit the field and note it in "
        "'notes'. Never guess numbers. Output only JSON.\n\nSchema:\n" + schema
    )
    user = "Datasheet text follows. Extract exactly one component record.\n\n{datasheet}"
    return system, user


def validate_candidate(data: dict) -> tuple[object | None, str | None]:
    """Schema+unit validation; returns (component, None) or (None, error-text)."""
    try:
        return parse_component(data), None
    except ValidationError as e:
        return None, str(e)


def _queue_path(db) -> Path:
    return Path(db.path).with_suffix(".review-queue.jsonl")


def queue_candidate(db, data: dict, extracted_by: str = "llm") -> str:
    comp, err = validate_candidate(data)
    if err is not None:
        raise ValueError(f"candidate failed schema validation:\n{err}")
    entry = {
        "queued_utc": datetime.now(timezone.utc).isoformat(),
        "extracted_by": extracted_by,
        "candidate": json.loads(comp.model_dump_json()),
    }
    with open(_queue_path(db), "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return comp.id


def review_queue(db) -> list[dict]:
    p = _queue_path(db)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def approve_candidate(db, component_id: str, approver: str) -> None:
    """Human sign-off: move one candidate from the queue into the DB at P0."""
    entries = review_queue(db)
    match = [e for e in entries if e["candidate"]["id"] == component_id]
    if not match:
        raise KeyError(f"'{component_id}' is not in the review queue")
    comp, err = validate_candidate(match[-1]["candidate"])
    if err:
        raise ValueError(err)
    comp = comp.model_copy(update={
        "notes": (comp.notes + f" [approved by {approver}]").strip()
    })
    db.upsert(comp)
    rest = [e for e in entries if e["candidate"]["id"] != component_id]
    p = _queue_path(db)
    p.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in rest))
