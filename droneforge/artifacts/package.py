"""Artifact package orchestrator: one verified design -> one reproducible build
package; `--verify` regenerates and diffs byte-for-byte (§8)."""

from __future__ import annotations

import filecmp
import tempfile
from pathlib import Path

from droneforge.artifacts import bom, cards, correlation, guide, harness_pkg, params, prints, report
from droneforge.artifacts.common import write_json
from droneforge.core.design import Design
from droneforge.core.hashing import file_hash
from droneforge.verify.gates import GateReport


def build_package(design: Design, db, gates: GateReport, out_dir: Path,
                  created_utc: str, testlog=None, waivers=None) -> list[Path]:
    if gates.failed:
        ids = ", ".join(g.id for g in gates.failed)
        raise RuntimeError(
            f"gates failed ({ids}) — a design that fails a gate cannot emit "
            "artifacts (§4.7); run `df gate` for the deltas"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    files += bom.build_bom(design, db, out_dir)
    files += prints.build_prints(design, db, out_dir)
    files += harness_pkg.build_harness(design, db, out_dir)
    files += guide.build_guide(design, db, out_dir)
    files += params.build_params(design, db, out_dir)
    files += cards.build_cards(design, db, out_dir, gates=gates)
    files += report.build_report(design, db, gates, out_dir, created_utc,
                                 testlog=testlog, waivers=waivers)
    files += correlation.build_correlation_report(design, db, out_dir,
                                                  testlog=testlog)

    manifest = {
        "design_hash": design.design_hash(),
        "generator": design.generator,
        "db_snapshot": design.db_snapshot,
        "created_utc": created_utc,  # from design.lock — regeneration-stable
        "gates": {g.id: g.status for g in gates.results},
        "files": {
            str(f.relative_to(out_dir)): file_hash(f) for f in sorted(files)
        },
    }
    mpath = out_dir / "MANIFEST.json"
    write_json(mpath, manifest)
    return files + [mpath]


def verify_package(design: Design, db, gates: GateReport, out_dir: Path,
                   created_utc: str, testlog=None, waivers=None) -> list[str]:
    """Regenerate into a temp dir and byte-compare. Returns list of mismatches."""
    mismatches: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "out"
        build_package(design, db, gates, tmp, created_utc, testlog=testlog,
                      waivers=waivers)
        for f in sorted(tmp.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(tmp)
            existing = out_dir / rel
            if not existing.exists():
                mismatches.append(f"missing: {rel}")
            elif not filecmp.cmp(f, existing, shallow=False):
                mismatches.append(f"differs: {rel}")
        for f in sorted(out_dir.rglob("*")):
            if f.is_file() and not (tmp / f.relative_to(out_dir)).exists():
                mismatches.append(f"extra: {f.relative_to(out_dir)}")
    return mismatches
