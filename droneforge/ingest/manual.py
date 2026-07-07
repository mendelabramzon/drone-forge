"""Manual card entry (§4.9): the return path for rigs without a parser.

`df test record` takes key=value measurements, validates the keys against the
card's predictions, correlates every numeric prediction with the card's
tolerance band, and appends a testlog entry. F3's magnetic budget is a
one-sided check (measured |B| must be UNDER budget_nt), encoded as a
zero-band row where any positive delta fails.
"""

from __future__ import annotations

from droneforge.core.testlog import (
    CorrelationRecord,
    TestLogEntry,
    append_entry,
    now_utc,
)
from droneforge.ingest.thrust_stand import CorrelationRow, _card

_BAND_HINTS = (
    ("rpm", ("rpm_pct",)),
    ("current", ("current_pct",)),
    ("thrust", ("thrust_power_pct",)),
    ("power", ("power_pct", "thrust_power_pct")),
    ("hz", ("frequency_pct",)),
    ("freq", ("frequency_pct",)),
    ("endurance", ("energy_pct",)),
    ("energy", ("energy_pct",)),
)


def _band_for(key: str, tolerances: dict) -> float | None:
    k = key.lower()
    for hint, tol_keys in _BAND_HINTS:
        if hint in k:
            for t in tol_keys:
                if isinstance(tolerances.get(t), (int, float)):
                    return float(tolerances[t])
    pcts = [v for t, v in tolerances.items()
            if t.endswith("_pct") and isinstance(v, (int, float))]
    return float(pcts[0]) if pcts else None


def record_card_result(
    project, card_id: str, values: dict[str, float],
    cards: dict, design_hash: str, *, operator: str | None = None,
) -> tuple[TestLogEntry, list[CorrelationRow], list[str]]:
    card = _card(cards, card_id)
    if card is None:
        have = ", ".join(c["id"] for c in (cards or {}).get("cards", []))
        raise ValueError(f"no card '{card_id}' in this package (have: {have})")
    preds = card.get("predictions") or []
    if len(preds) > 1:
        raise ValueError(
            f"card {card_id} is a sweep — record it with its ingest command, "
            "not manually"
        )
    pred = preds[0] if preds else {}
    tolerances = card.get("tolerances", {})

    rows: list[CorrelationRow] = []
    notes: list[str] = []
    for key, meas in values.items():
        if key == "b_at_standoff_nt" and isinstance(
            pred.get("budget_nt"), (int, float)
        ):
            budget = float(pred["budget_nt"])
            delta = (meas - budget) / budget * 100.0
            rows.append(CorrelationRow(
                "|B| at standoff vs budget (nT)", budget, round(meas, 3),
                round(delta, 1), 0.0, meas <= budget,
            ))
            continue
        p_val = pred.get(key)
        if not isinstance(p_val, (int, float)):
            valid = [k for k, v in pred.items() if isinstance(v, (int, float))]
            raise ValueError(
                f"card {card_id} has no numeric prediction '{key}' "
                f"(numeric keys: {', '.join(valid) or 'none'})"
            )
        band = _band_for(key, tolerances)
        if band is None:
            notes.append(f"{key}: recorded, no tolerance band on the card")
            continue
        delta = (meas - float(p_val)) / float(p_val) * 100.0
        rows.append(CorrelationRow(
            key, float(p_val), round(meas, 3), round(delta, 1),
            band, abs(delta) <= band,
        ))

    if not rows:
        raise ValueError(
            f"nothing to correlate on card {card_id} — provide at least one "
            "key with a numeric prediction and tolerance"
        )

    entry = TestLogEntry(
        card_id=card_id, design_hash=design_hash,
        rig=card.get("rig", "manual"),
        measured={k: float(v) for k, v in values.items()},
        correlation=[CorrelationRecord(**r.__dict__) for r in rows],
        verdict="pass" if all(r.ok for r in rows) else "out_of_band",
        source="manual", operator=operator, recorded_utc=now_utc(),
    )
    append_entry(project, entry)
    return entry, rows, notes
