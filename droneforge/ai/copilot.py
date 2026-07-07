"""Log-triage copilot seam (§5): hypotheses only, each citing log evidence.

v1 ships the interface and the tool registry contract; RAG over past projects
lands with M5. The copilot gets read access to kernels and parsers — it can
run any physics check and cite it — and can sign nothing.
"""

from __future__ import annotations

from collections.abc import Callable


# Tools the copilot may call: name -> (callable, docstring). All read-only.
def default_toolbox() -> dict[str, Callable]:
    from droneforge.kernels import atmosphere, battery, powertrain, rotor

    return {
        "isa_density": atmosphere.isa_density,
        "ideal_hover_power": rotor.ideal_power,
        "kt_from_kv": powertrain.kt_from_kv,
        "pack_ocv": battery.pack_ocv,
    }


TRIAGE_SYSTEM = """You are a flight-log triage assistant. You receive parsed
log excerpts and the design object. Produce HYPOTHESES with the exact log
evidence (message, timestamp, value) for each, ranked by likelihood. You may
call the provided physics tools to sanity-check numbers. You never conclude
'fixed' — an engineer disposes."""
