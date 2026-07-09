"""AI extraction evaluation: ground-truth comparison for extraction accuracy.

Provides a framework for measuring how well the AI extractor recovers
component parameters from datasheets. Each EvalCase carries ground-truth
field values; run_eval() compares extracted output against truth and
reports exact-match rate, within-tolerance rate, and hallucination count.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class EvalCase:
    """One ground-truth component for evaluation."""
    component_id: str
    kind: str
    ground_truth: dict[str, object]
    source: str = ""
    tolerance_pct: float = 5.0


@dataclass
class FieldResult:
    """Result of comparing one field against ground truth."""
    field: str
    expected: object
    extracted: object = None
    status: str = "missing"   # "exact", "within_tolerance", "wrong", "missing", "extra"
    delta_pct: float | None = None


@dataclass
class EvalResult:
    """Evaluation result for one component."""
    component_id: str
    kind: str
    fields: list[FieldResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len([f for f in self.fields if f.status != "extra"])

    @property
    def exact(self) -> int:
        return len([f for f in self.fields if f.status == "exact"])

    @property
    def within_tolerance(self) -> int:
        return len([f for f in self.fields if f.status in ("exact", "within_tolerance")])

    @property
    def missing(self) -> int:
        return len([f for f in self.fields if f.status == "missing"])

    @property
    def wrong(self) -> int:
        return len([f for f in self.fields if f.status == "wrong"])

    @property
    def extra(self) -> int:
        return len([f for f in self.fields if f.status == "extra"])

    @property
    def accuracy(self) -> float:
        return self.within_tolerance / self.total if self.total > 0 else 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["total"] = self.total
        d["exact"] = self.exact
        d["within_tolerance"] = self.within_tolerance
        d["missing"] = self.missing
        d["wrong"] = self.wrong
        d["extra"] = self.extra
        d["accuracy"] = round(self.accuracy, 4)
        return d


def _parse_magnitude(value: object) -> float | None:
    """Extract numeric magnitude from a value (string with units, dict, or number)."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        m = value.get("magnitude")
        if m is not None:
            return float(m)
    if isinstance(value, str):
        parts = value.strip().split()
        if parts:
            try:
                return float(parts[0])
            except ValueError:
                pass
    return None


def _compare_field(
    name: str, expected: object, extracted: object, tolerance_pct: float,
) -> FieldResult:
    """Compare one field value against ground truth."""
    if extracted is None:
        return FieldResult(name, expected, status="missing")

    exp_num = _parse_magnitude(expected)
    ext_num = _parse_magnitude(extracted)

    if exp_num is not None and ext_num is not None and exp_num != 0:
        delta = abs(ext_num - exp_num) / abs(exp_num) * 100
        if delta < 0.01:
            return FieldResult(name, expected, extracted, "exact", 0.0)
        if delta <= tolerance_pct:
            return FieldResult(name, expected, extracted, "within_tolerance", round(delta, 2))
        return FieldResult(name, expected, extracted, "wrong", round(delta, 2))

    if str(expected).strip().lower() == str(extracted).strip().lower():
        return FieldResult(name, expected, extracted, "exact")

    return FieldResult(name, expected, extracted, "wrong")


def evaluate_case(case: EvalCase, extracted: dict) -> EvalResult:
    """Compare extracted component data against one ground-truth case."""
    result = EvalResult(component_id=case.component_id, kind=case.kind)

    for fname, expected in case.ground_truth.items():
        ext_val = extracted.get(fname)
        result.fields.append(_compare_field(fname, expected, ext_val, case.tolerance_pct))

    truth_keys = set(case.ground_truth.keys())
    skip = {"id", "kind", "mpn", "manufacturer", "notes", "status"}
    for fname in extracted:
        if fname not in truth_keys and fname not in skip:
            result.fields.append(FieldResult(
                fname, None, extracted[fname], "extra",
            ))

    return result


def run_eval(cases: list[EvalCase], extracted_components: dict[str, dict]) -> list[EvalResult]:
    """Run evaluation across all cases.

    *extracted_components* maps component_id -> dict of extracted fields.
    """
    results = []
    for case in cases:
        ext = extracted_components.get(case.component_id, {})
        results.append(evaluate_case(case, ext))
    return results


def eval_summary(results: list[EvalResult]) -> dict:
    """Aggregate accuracy metrics across all eval results."""
    total_fields = sum(r.total for r in results)
    total_exact = sum(r.exact for r in results)
    total_tol = sum(r.within_tolerance for r in results)
    total_missing = sum(r.missing for r in results)
    total_wrong = sum(r.wrong for r in results)
    total_extra = sum(r.extra for r in results)
    return {
        "n_cases": len(results),
        "total_fields": total_fields,
        "exact_matches": total_exact,
        "within_tolerance": total_tol,
        "missing": total_missing,
        "wrong": total_wrong,
        "extra": total_extra,
        "exact_rate": round(total_exact / total_fields, 4) if total_fields else 0.0,
        "tolerance_rate": round(total_tol / total_fields, 4) if total_fields else 0.0,
        "per_case": [r.to_dict() for r in results],
    }


def load_eval_set(path: str | Path) -> list[EvalCase]:
    """Load eval cases from a JSON file."""
    data = json.loads(Path(path).read_text())
    cases = []
    for entry in data:
        cases.append(EvalCase(
            component_id=entry["component_id"],
            kind=entry["kind"],
            ground_truth=entry["ground_truth"],
            source=entry.get("source", ""),
            tolerance_pct=entry.get("tolerance_pct", 5.0),
        ))
    return cases


BUILTIN_EVAL_SET: list[EvalCase] = [
    EvalCase(
        component_id="motor.eval.u5",
        kind="motor",
        ground_truth={
            "mass": "132 g",
            "kv": "400 rpm/V",
            "r_phase": "0.045 ohm",
            "i0": "1.2 A",
            "max_current": "40 A",
            "max_power": "960 W",
            "s_min": 6,
            "s_max": 12,
        },
        source="synthetic eval case",
    ),
    EvalCase(
        component_id="battery.eval.6s5000",
        kind="battery",
        ground_truth={
            "mass": "720 g",
            "chemistry": "LiPo",
            "s": 6,
            "p": 1,
            "capacity": "5000 mAh",
            "c_rate_cont": 50.0,
            "r_int": "0.006 ohm",
        },
        source="synthetic eval case",
    ),
    EvalCase(
        component_id="prop.eval.18x6.1",
        kind="prop",
        ground_truth={
            "mass": "42 g",
            "diameter": "18 in",
            "pitch": "6.1 in",
            "blades": 2,
            "c_t": 0.115,
            "c_p": 0.048,
        },
        source="synthetic eval case",
    ),
]
