"""Scenario runner: re-compile a design under named off-nominal conditions.

Each scenario tweaks the mission or environment to answer "what happens if"
questions — hot-high, cold battery, degraded prop, max payload, one vendor out.
Results are compared side-by-side with the nominal design.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from droneforge.compiler import compile_requirements
from droneforge.core.design import Design
from droneforge.core.mission import MissionSpec
from droneforge.search.engine import Candidate, run_search


@dataclass
class ScenarioResult:
    name: str
    description: str
    feasible: int
    total: int
    winner: Candidate | None
    fail_reasons: list[str] = field(default_factory=list)


BUILTIN_SCENARIOS: dict[str, tuple[str, callable]] = {}


def _register(name: str, description: str):
    def decorator(fn):
        BUILTIN_SCENARIOS[name] = (description, fn)
        return fn
    return decorator


@_register("nominal", "Baseline conditions as specified in mission.yaml")
def _nominal(mission: MissionSpec) -> MissionSpec:
    return mission


@_register("hot_high", "Max temperature + max altitude (worst density)")
def _hot_high(mission: MissionSpec) -> MissionSpec:
    d = mission.model_dump(mode="json")
    d["environment"]["temp_min"] = d["environment"]["temp_max"]
    return MissionSpec.model_validate(d)


@_register("cold_battery", "Min temperature (battery IR doubles, capacity drops ~15%)")
def _cold_battery(mission: MissionSpec) -> MissionSpec:
    d = mission.model_dump(mode="json")
    d["environment"]["temp_max"] = d["environment"]["temp_min"]
    return MissionSpec.model_validate(d)


@_register("max_payload", "Payload mass +50%")
def _max_payload(mission: MissionSpec) -> MissionSpec:
    d = mission.model_dump(mode="json")
    d["payload"]["mass"]["magnitude"] *= 1.5
    return MissionSpec.model_validate(d)


@_register("high_wind", "Wind speed +50%")
def _high_wind(mission: MissionSpec) -> MissionSpec:
    d = mission.model_dump(mode="json")
    d["environment"]["wind"]["magnitude"] *= 1.5
    return MissionSpec.model_validate(d)


@_register("degraded_prop", "Survey power factor +20% (worn/damaged props)")
def _degraded_prop(mission: MissionSpec) -> MissionSpec:
    d = mission.model_dump(mode="json")
    base = d.get("margins", {}).get("survey_power_factor") or 1.15
    d.setdefault("margins", {})["survey_power_factor"] = base * 1.20
    return MissionSpec.model_validate(d)


@_register("reduced_endurance", "Endurance -25% (lighter build possible?)")
def _reduced_endurance(mission: MissionSpec) -> MissionSpec:
    d = mission.model_dump(mode="json")
    d["endurance"]["magnitude"] *= 0.75
    return MissionSpec.model_validate(d)


def run_scenarios(
    db,
    mission: MissionSpec,
    pick: str | None = None,
    scenario_names: list[str] | None = None,
    policy: str = "max_endurance",
) -> list[ScenarioResult]:
    names = scenario_names or list(BUILTIN_SCENARIOS.keys())
    results = []

    for name in names:
        if name not in BUILTIN_SCENARIOS:
            results.append(ScenarioResult(
                name=name, description="unknown scenario",
                feasible=0, total=0, winner=None,
                fail_reasons=[f"scenario '{name}' not defined"],
            ))
            continue

        description, mutator = BUILTIN_SCENARIOS[name]
        try:
            variant = mutator(mission)
        except Exception as e:
            results.append(ScenarioResult(
                name=name, description=description,
                feasible=0, total=0, winner=None,
                fail_reasons=[f"mutation error: {e}"],
            ))
            continue

        reqs = compile_requirements(variant)
        try:
            res = run_search(db, variant, reqs, pick=pick, policy=policy)
        except KeyError:
            res = run_search(db, variant, reqs, policy=policy)

        feasible = [c for c in res.candidates if c.feasible]
        winner = res.detail.candidate if res.detail else None
        top_fails = []
        if not winner:
            from collections import Counter
            blockers = Counter(r for c in res.candidates for r in c.fail_reasons)
            top_fails = [reason for reason, _ in blockers.most_common(5)]

        results.append(ScenarioResult(
            name=name, description=description,
            feasible=len(feasible), total=len(res.candidates),
            winner=winner, fail_reasons=top_fails,
        ))

    return results


@dataclass
class SupplyChainResult:
    role: str
    excluded_id: str
    feasible: bool
    alternative_id: str | None = None
    endurance_delta_min: float = 0.0
    mass_delta_kg: float = 0.0
    cost_delta_usd: float = 0.0
    fail_reasons: list[str] = field(default_factory=list)


def run_supply_chain_check(
    db,
    design: Design,
    policy: str = "max_endurance",
) -> list[SupplyChainResult]:
    """For each selected component, exclude it and re-search to find alternatives."""
    mission = design.mission
    reqs = compile_requirements(mission)
    nominal = design.sizing

    results: list[SupplyChainResult] = []
    seen: set[str] = set()

    for sel in design.selections:
        if sel.component_id in seen:
            continue
        seen.add(sel.component_id)

        res = run_search(
            db, mission, reqs,
            policy=policy,
            exclude_ids={sel.component_id},
        )
        feasible = [c for c in res.candidates if c.feasible]
        winner = res.detail.candidate if res.detail else None

        if winner:
            end_nom = nominal.endurance.q.to("min").magnitude
            end_alt = winner.endurance_min
            mass_nom = nominal.mtow.q.to("kg").magnitude
            mass_alt = winner.mtow_kg
            cost_nom = nominal.cost_usd
            cost_alt = winner.cost_usd
            role_to_field = {
                "motor": "motor_id", "esc": "esc_id",
                "prop": "prop_id", "battery": "battery_id",
            }
            field = role_to_field.get(sel.role)
            alt_id = getattr(winner, field, None) if field else None

            results.append(SupplyChainResult(
                role=sel.role,
                excluded_id=sel.component_id,
                feasible=True,
                alternative_id=alt_id,
                endurance_delta_min=round(end_alt - end_nom, 1),
                mass_delta_kg=round(mass_alt - mass_nom, 2),
                cost_delta_usd=round(cost_alt - cost_nom, 0),
            ))
        else:
            from collections import Counter
            blockers = Counter(r for c in res.candidates for r in c.fail_reasons)
            top_fails = [reason for reason, _ in blockers.most_common(3)]
            results.append(SupplyChainResult(
                role=sel.role,
                excluded_id=sel.component_id,
                feasible=False,
                fail_reasons=top_fails,
            ))

    return results
