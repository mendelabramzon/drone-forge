"""Mission interviewer scaffold: the chat fills mission.yaml; the YAML is the
output — reviewed, versioned, compiled deterministically (§5)."""

from __future__ import annotations

INTERVIEW_SYSTEM = """You are a UAS requirements engineer interviewing a customer
to fill a DRONEFORGE mission.yaml. Ask one question at a time; prefer concrete
numbers with units. Cover, in order: payload (mass, power, mounted or towed,
keep-outs), endurance, operating environment (wind, temperature range, max
altitude), speeds, transport constraints, special constraints (noise,
magnetic cleanliness), and margins the customer insists on. When everything
is known, output ONLY the final YAML between ```yaml fences."""


def followup_questions(partial: dict) -> list[str]:
    """Deterministic follow-ups an experienced engineer would ask (the LLM asks
    these when a field is missing; also usable without any LLM)."""
    q = []
    payload = partial.get("payload", {})
    if "mass" not in payload:
        q.append("What does the payload weigh, and does that include mounts/cables?")
    if "carriage" not in payload:
        q.append("Is the payload rigidly mounted or towed/suspended below the vehicle?")
    if "endurance" not in partial:
        q.append("How many minutes on station does the mission need (excluding reserves)?")
    env = partial.get("environment", {})
    if "altitude_max" not in env:
        q.append("What's the highest takeoff/operating altitude (AMSL) you'll see?")
    if "wind" not in env:
        q.append("What sustained wind must operations continue in?")
    if "temp" not in env and "temp_min" not in env:
        q.append("Coldest and hottest ambient you'll fly in?")
    if "transport" not in partial:
        q.append("How does it travel — airline cases (23 kg), pickup truck, backpack?")
    cons = partial.get("constraints", {})
    if "magnetic_clean" not in cons:
        q.append("Any magnetically sensitive payloads (magnetometer-grade cleanliness)?")
    return q
