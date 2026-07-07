"""Rebuild a SizingContext from a stored Design (gates re-derive, never trust)."""

from __future__ import annotations

from droneforge.core.design import Design
from droneforge.core.pq import ProvQ
from droneforge.geometry.api import SizingContext

# the chain-consumed parameters the report audits and the test loop burns down
AUDIT_PARAMS = (
    "kv", "r_phase", "i0", "capacity", "r_int", "e_axial", "ext_field_dipole",
)


def audit_provenance(design: Design, db) -> list[dict]:
    """Every chain-consumed ProvQ across the selections, with its provenance."""
    out = []
    for sel in design.selections:
        comp = db.get(sel.component_id)
        for fname in AUDIT_PARAMS:
            v = getattr(comp, fname, None)
            if isinstance(v, ProvQ):
                out.append({
                    "component": comp.id, "param": fname, "value": str(v),
                    "provenance": v.provenance.value, "source": v.source or "",
                })
    return out


def rebuild_context(design: Design, db) -> SizingContext:
    from droneforge.verify.gates import _t_max_n

    motor = db.get(design.selection("motor").component_id)
    esc = db.get(design.selection("esc").component_id)
    prop = db.get(design.selection("prop").component_id)
    battery = db.get(design.selection("battery").component_id)
    return SizingContext(
        mtow_kg=design.sizing.mtow.q.to("kg").magnitude,
        n_rotors=design.sizing.n_rotors,
        motor=motor, esc=esc, prop=prop, battery=battery,
        battery_series=design.selection("battery").qty,
        hover_1p_hz=design.sizing.hover_hot_high.rotor_speed.q.to("rpm").magnitude / 60.0,
        t_max_per_rotor_n=_t_max_n(design, db),
        towed_payload=design.mission.payload.carriage == "towed",
        payload_mass_kg=design.mission.payload.mass.q.to("kg").magnitude,
    )
