"""`df` — the DRONEFORGE CLI (§7): new · compile · gate · artifacts · ingest · db."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from droneforge import GENERATOR, __version__

app = typer.Typer(no_args_is_help=True, rich_markup_mode=None)
db_app = typer.Typer(no_args_is_help=True)
ingest_app = typer.Typer(no_args_is_help=True)
test_app = typer.Typer(no_args_is_help=True)
ai_app = typer.Typer(no_args_is_help=True)
app.add_typer(db_app, name="db", help="Component database")
app.add_typer(ai_app, name="ai", help="AI sidecar audit & prompts")
app.add_typer(ingest_app, name="ingest", help="Test-loop ingestion (L8)")
waiver_app = typer.Typer(no_args_is_help=True)
app.add_typer(test_app, name="test", help="Test campaign: record results, view the ledger")
app.add_typer(waiver_app, name="waiver", help="Gate waivers: formal risk acceptance")
console = Console()


def _version(value: bool):
    if value:
        console.print(f"droneforge {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        None, "--version", callback=_version, is_eager=True,
        help="print the version and exit",
    ),
):
    """DRONEFORGE — a drone design compiler: mission in, buildable project out."""


def _fail(msg: str):
    # soft_wrap: a long path must not break the message across lines
    console.print(f"[red]{msg}[/red]", soft_wrap=True)
    raise typer.Exit(2)


def _load_mission(project: Path):
    import yaml as _yaml
    from pydantic import ValidationError

    from droneforge.core.mission import MissionSpec

    mpath = project / "mission.yaml"
    if not mpath.exists():
        _fail(f"no mission.yaml in {project} — `df new {project}` writes a skeleton")
    try:
        return MissionSpec.from_yaml(mpath)
    except _yaml.YAMLError as e:
        _fail(f"{mpath} is not valid YAML: {e}")
    except ValidationError as e:
        _fail(f"{mpath} failed validation:\n{e}")


def _db_path(override: str | None = None) -> Path:
    return Path(override or os.environ.get("DF_DB", "droneforge.db"))


def _open_db(override: str | None = None):
    from droneforge.db import ComponentDB

    return ComponentDB.open_or_seed(_db_path(override))


def _load_design(project: Path):
    from droneforge.core.design import Design

    dpath = project / "design.json"
    if not dpath.exists():
        console.print(f"[red]no design.json in {project} — run `df compile` first[/red]")
        raise typer.Exit(2)
    return Design.model_validate_json(dpath.read_text())


def _load_lock(project: Path):
    from droneforge.core.design import DesignLock

    lpath = project / "design.lock"
    if not lpath.exists():
        console.print(f"[red]no design.lock in {project}[/red]")
        raise typer.Exit(2)
    return DesignLock.model_validate_json(lpath.read_text())


MISSION_TEMPLATE = """# DRONEFORGE mission spec — everything else is derived (L2).
mission: my_mission
payload:
  mass: 500 g
  power: 10 W
  carriage: mounted        # mounted | towed
endurance: 20 min
environment:
  wind: 8 m/s
  temp: [-10, 40]          # degC
  altitude_max: 1500 m
speeds:
  survey: 5 m/s
transport: none            # none | single_case_23kg | two_cases_23kg
constraints:
  magnetic_clean: false
preferences:
  n_rotors: [4, 6]
"""


@app.command()
def new(directory: Path):
    """Create a project directory with a mission.yaml skeleton."""
    try:
        directory.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        _fail(f"{directory} already exists — pick a new directory "
              "(or edit its mission.yaml directly)")
    (directory / "mission.yaml").write_text(MISSION_TEMPLATE)
    console.print(f"[green]created[/green] {directory}/mission.yaml — edit it, then `df compile {directory}`")


def _previous_design(project: Path):
    from pydantic import ValidationError

    from droneforge.core.design import Design

    dpath = project / "design.json"
    if not dpath.exists():
        return None
    try:
        return Design.model_validate_json(dpath.read_text())
    except ValidationError:
        return None  # older schema: nothing to pin or compare against


def _candidate_key(design) -> str:
    """Reconstruct the search candidate key for an existing design."""
    battery = design.selection("battery")
    return (
        f"{design.template}/{design.sizing.n_rotors}r/"
        f"{design.selection('motor').component_id}/"
        f"{design.selection('prop').component_id}/"
        f"{battery.qty}x{battery.component_id}"
    )


@app.command()
def compile(  # noqa: A001
    project: Path,
    pick: str = typer.Option(None, help="candidate key to select instead of the policy"),
    policy: str = typer.Option(
        "max_endurance", "--policy",
        help="selection policy: max_endurance, lowest_mass, lowest_cost, highest_margin, highest_efficiency",
    ),
    keep_selections: bool = typer.Option(
        False, "--keep-selections",
        help="pin the previous design's hardware through the search",
    ),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db", help="component DB path (default ./droneforge.db)"),
):
    """mission.yaml -> requirements -> search -> sized design (+ lock)."""
    from collections import Counter

    from droneforge.compiler import compile_requirements
    from droneforge.core.design import DesignLock
    from droneforge.core.hashing import content_hash
    from droneforge.electrical import synthesize_harness
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    quiet = as_json
    cdb = _open_db(db)
    prev = _previous_design(project)
    if keep_selections:
        if prev is None:
            _fail("--keep-selections needs an existing design.json")
        if pick is not None:
            _fail("--keep-selections and --pick are exclusive")
        pick = _candidate_key(prev)
        if not quiet:
            console.print(f"pinned candidate: [bold]{pick}[/bold]")
    mission = _load_mission(project)
    reqs = compile_requirements(mission)
    (project / "requirements.json").write_text(reqs.model_dump_json(indent=2) + "\n")
    if not quiet:
        console.print(f"requirements: [bold]{len(reqs.requirements)}[/bold] compiled")

    try:
        if quiet:
            res = run_search(cdb, mission, reqs, pick=pick, policy=policy)
        else:
            with console.status("[bold]enumerating and sizing candidates…[/bold]"):
                res = run_search(cdb, mission, reqs, pick=pick, policy=policy)
    except KeyError as e:
        _fail(f"{e.args[0]} — `df compile {project}` (no --pick) lists the keys")
    feasible = [c for c in res.candidates if c.feasible]
    (project / "candidates.json").write_text(
        json.dumps([asdict(c) for c in res.candidates], indent=2, sort_keys=True) + "\n"
    )

    if not quiet:
        t = Table(title=f"Pareto set — {len(res.candidates)} combos, {len(feasible)} feasible")
        for col in ("", "candidate", "MTOW", "endur", "hover thr", "P hover", "f1", "cost"):
            t.add_column(col)
        for c in res.pareto[:10]:
            star = "→" if res.detail and c.key() == res.detail.candidate.key() else ""
            t.add_row(
                star, c.key(), f"{c.mtow_kg:.2f} kg", f"{c.endurance_min:.1f} min",
                f"{c.hover_throttle:.0%}", f"{c.hover_power_w:.0f} W",
                f"{c.boom_f1_hz:.0f} Hz", f"${c.cost_usd:,.0f}",
            )
        console.print(t)

    if res.detail is None:
        blockers = Counter(r for c in res.candidates for r in c.fail_reasons)
        if as_json:
            print(json.dumps({
                "feasible": 0, "combos": len(res.candidates),
                "blockers": dict(blockers.most_common(8)),
            }, indent=2, sort_keys=True))
        else:
            console.print("[red]no feasible candidate[/red] — top blockers:")
            for reason, n in blockers.most_common(8):
                console.print(f"  [yellow]{n:3d}x[/yellow] {reason}")
        raise typer.Exit(3)

    design = build_design(project.name, mission, reqs, res.detail, cdb, cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})

    if prev is not None:
        new_ids = {s.component_id for s in design.selections}
        orphaned = [
            (s.component_id, len(cdb.measurements(s.component_id)))
            for s in prev.selections
            if s.component_id not in new_ids and cdb.measurements(s.component_id)
        ]
        if orphaned and not quiet:
            console.print(
                "[yellow]re-selection drops bench-measured hardware:[/yellow]"
            )
            for cid, n in orphaned:
                console.print(f"  [yellow]{cid} ({n} measurement(s))[/yellow]")
            console.print(
                "  [yellow]pass --keep-selections to pin the measured build[/yellow]"
            )
    (project / "design.json").write_text(design.model_dump_json(indent=2) + "\n")

    lock = DesignLock(
        design_hash=design.design_hash(),
        generator=GENERATOR,
        mission_hash=content_hash(mission.model_dump(mode="json")),
        db_snapshot=cdb.snapshot_hash(),
        template=design.template,
        template_version=design.template_version,
        created_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        policy=policy,
        pick=pick,
    )
    (project / "design.lock").write_text(lock.model_dump_json(indent=2) + "\n")
    if as_json:
        print(json.dumps({
            "design_hash": lock.design_hash,
            "candidate": res.detail.candidate.key(),
            "combos": len(res.candidates), "feasible": len(feasible),
            "mtow_kg": round(res.detail.candidate.mtow_kg, 3),
            "endurance_min": round(res.detail.candidate.endurance_min, 1),
            "cost_usd": round(res.detail.candidate.cost_usd, 0),
        }, indent=2, sort_keys=True))
    else:
        console.print(
            f"[green]compiled[/green] {res.detail.candidate.key()}\n"
            f"  design {lock.design_hash[:31]}…  ->  design.json + design.lock"
        )


def _warn_db_drift(project: Path, cdb) -> bool:
    """True when the live DB no longer matches the lock's snapshot."""
    lpath = project / "design.lock"
    if not lpath.exists():
        return False
    lock = _load_lock(project)
    if lock.db_snapshot == cdb.snapshot_hash():
        return False
    console.print(
        "[yellow]DB has moved since compile (bench upgrades?) — gates and "
        "artifacts use the live values; `df status` shows the drift[/yellow]"
    )
    return True


def _print_gate_table(design, report, previous=None) -> None:
    old = {g.id: g for g in previous.results} if previous else {}
    t = Table(title=f"Gates — {design.project} ({report.design_hash[:23]}…)")
    t.add_column("gate")
    t.add_column("status")
    t.add_column("floor")
    t.add_column("margins / deltas", overflow="fold")
    for g in report.results:
        color = {"PASS": "green", "FAIL": "red", "SKIP": "yellow"}[g.status]
        status = f"[{color}]{g.status}[/{color}]"
        floor = g.provenance_floor
        was = old.get(g.id)
        if was and was.status != g.status:
            status = f"{was.status} -> {status}"
        if was and was.provenance_floor != g.provenance_floor:
            floor = f"{was.provenance_floor} -> [green]{floor}[/green]"
        text = "\n".join(g.margins)
        if g.deltas:
            text += "\n" + "\n".join(f"Δ {d}" for d in g.deltas)
        t.add_row(f"{g.id} {g.name}", status, floor, text)
    console.print(t)


def _run_gates_streaming(design, cdb, quiet: bool, waivers=None):
    from droneforge.verify import run_gates

    if quiet:
        return run_gates(design, cdb, waivers=waivers)
    colors = {"PASS": "green", "FAIL": "red", "SKIP": "yellow"}
    with console.status("[bold]running gates (G8 boots SITL when installed)…[/bold]"):
        def stream(g):
            sev = " [dim](waived)[/dim]" if g.severity == "waived" else ""
            console.print(
                f"  {g.id} {g.name}: [{colors[g.status]}]{g.status}[/{colors[g.status]}]{sev}"
            )
        return run_gates(design, cdb, on_result=stream, waivers=waivers)


def _append_gate_snapshot(project: Path, report, cdb):
    from datetime import datetime

    snapshot = {
        "utc": datetime.now(UTC).isoformat(),
        "design_hash": report.design_hash,
        "db_snapshot": report.db_snapshot or cdb.snapshot_hash(),
        "overall": "PASS" if report.ok else "FAIL",
        "gates": {
            g.id: {
                "status": g.status,
                "provenance_floor": g.provenance_floor,
                "severity": g.severity,
                "n_checks": len(g.checks),
                "n_margins": len(g.margins),
                "n_deltas": len(g.deltas),
            }
            for g in report.results
        },
    }
    path = project / "gate_history.jsonl"
    with open(path, "a") as f:
        f.write(json.dumps(snapshot, sort_keys=True) + "\n")


@app.command()
def gate(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Run verification gates G1-G12 against the compiled design."""
    from droneforge.core.waiver import WaiverLog

    cdb = _open_db(db)
    design = _load_design(project)
    waivers = WaiverLog.load(project)
    if not as_json:
        _warn_db_drift(project, cdb)
        if waivers.active():
            console.print(f"[dim]{len(waivers.active())} active waiver(s) loaded[/dim]")
    report = _run_gates_streaming(design, cdb, quiet=as_json, waivers=waivers)
    (project / "gates.json").write_text(report.model_dump_json(indent=2) + "\n")
    _append_gate_snapshot(project, report, cdb)

    if as_json:
        print(report.model_dump_json(indent=2))
    else:
        _print_gate_table(design, report)
    if not report.ok:
        if not as_json:
            console.print("[red]FAIL — deltas above go back to search (L3); artifacts are blocked[/red]")
        raise typer.Exit(4)
    if report.skipped and not as_json:
        console.print("[yellow]note: skipped gates above (SITL not installed?)[/yellow]")


@app.command()
def regate(project: Path, db: str = typer.Option(None, "--db")):
    """Re-run gates on the live DB (post-bench) without re-running search."""
    from droneforge.core.waiver import WaiverLog
    from droneforge.verify import GateReport

    cdb = _open_db(db)
    design = _load_design(project)
    waivers = WaiverLog.load(project)
    gpath = project / "gates.json"
    previous = (
        GateReport.model_validate_json(gpath.read_text())
        if gpath.exists() else None
    )
    _warn_db_drift(project, cdb)
    if waivers.active():
        console.print(f"[dim]{len(waivers.active())} active waiver(s) loaded[/dim]")
    report = _run_gates_streaming(design, cdb, quiet=False, waivers=waivers)
    gpath.write_text(report.model_dump_json(indent=2) + "\n")
    _append_gate_snapshot(project, report, cdb)

    _print_gate_table(design, report, previous=previous)
    if previous:
        floor_moves = [
            f"{g.id} {old.provenance_floor}->{g.provenance_floor}"
            for g in report.results
            for old in [next((o for o in previous.results if o.id == g.id), None)]
            if old and old.provenance_floor != g.provenance_floor
        ]
        if floor_moves:
            console.print(
                f"[green]provenance floor moved:[/green] {', '.join(floor_moves)}"
            )
        else:
            console.print("no provenance floor movement vs the previous run")
    if not report.ok:
        console.print(
            "[red]FAIL — the bench numbers broke a margin; deltas above go "
            "back to search (df compile)[/red]"
        )
        raise typer.Exit(4)
    console.print("re-gated OK — refresh the package with `df artifacts`")


@app.command()
def history(
    project: Path,
    limit: int = typer.Option(20, "--limit", "-n", help="number of entries to show"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Show gate history — how verification evolved over time."""
    path = project / "gate_history.jsonl"
    if not path.exists():
        console.print("[dim]no gate history yet — run `df gate` first[/dim]")
        raise typer.Exit(0)

    entries = []
    for line in path.read_text().strip().split("\n"):
        if line:
            entries.append(json.loads(line))

    entries = entries[-limit:]

    if as_json:
        print(json.dumps(entries, indent=2))
        return

    gate_ids = sorted({gid for e in entries for gid in e["gates"]})
    t = Table(title=f"Gate history — {project.name} ({len(entries)} runs)")
    t.add_column("Time")
    t.add_column("Overall")
    t.add_column("Design")
    for gid in gate_ids:
        t.add_column(gid, justify="center")

    for e in entries:
        overall_color = "green" if e["overall"] == "PASS" else "red"
        row = [
            e["utc"][:19].replace("T", " "),
            f"[{overall_color}]{e['overall']}[/{overall_color}]",
            e["design_hash"][:15] + "…",
        ]
        for gid in gate_ids:
            g = e["gates"].get(gid)
            if g:
                c = {"PASS": "green", "FAIL": "red", "SKIP": "yellow"}[g["status"]]
                row.append(f"[{c}]{g['status']}[/{c}]")
            else:
                row.append("—")
        t.add_row(*row)

    console.print(t)

    if len(entries) >= 2:
        first, last = entries[0], entries[-1]
        floor_changes = []
        for gid in gate_ids:
            g_first = first["gates"].get(gid, {})
            g_last = last["gates"].get(gid, {})
            pf = g_first.get("provenance_floor", "?")
            pl = g_last.get("provenance_floor", "?")
            if pf != pl:
                floor_changes.append(f"{gid}: {pf} -> {pl}")
        if floor_changes:
            console.print(f"\n[green]provenance evolution:[/green] {', '.join(floor_changes)}")


@app.command()
def verify(
    project: Path,
    db: str = typer.Option(None, "--db"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Independent recompute: reload mission + DB, recompile, compare design hash."""
    from droneforge.compiler import compile_requirements
    from droneforge.core.hashing import content_hash
    from droneforge.electrical import synthesize_harness
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    cdb = _open_db(db)
    lock = _load_lock(project)
    mission = _load_mission(project)

    mission_hash = content_hash(mission.model_dump(mode="json"))
    db_hash = cdb.snapshot_hash()
    mission_ok = mission_hash == lock.mission_hash
    db_ok = db_hash == lock.db_snapshot

    reqs = compile_requirements(mission)
    reason = "no feasible candidate"
    try:
        res = run_search(cdb, mission, reqs, pick=lock.pick, policy=lock.policy)
        detail = res.detail
    except KeyError:
        detail, reason = None, f"pinned candidate is gone from the search: {lock.pick}"
    if detail is None:
        if as_json:
            print(json.dumps({"status": "FAIL", "reason": reason}, indent=2))
        else:
            console.print(f"[red]FAIL: {reason} on recompute[/red]", soft_wrap=True)
        raise typer.Exit(5)

    design = build_design(project.name, mission, reqs, detail, cdb, db_hash)
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})
    recomputed_hash = design.design_hash()
    design_ok = recomputed_hash == lock.design_hash

    if as_json:
        print(json.dumps({
            "status": "PASS" if (mission_ok and db_ok and design_ok) else "FAIL",
            "policy": lock.policy,
            "pick": lock.pick,
            "mission_hash_match": mission_ok,
            "db_snapshot_match": db_ok,
            "design_hash_match": design_ok,
            "lock_design_hash": lock.design_hash,
            "recomputed_design_hash": recomputed_hash,
        }, indent=2))
    else:
        def check(label, ok):
            tag = "[green]PASS[/green]" if ok else "[red]FAIL[/red]"
            console.print(f"  {tag}  {label}")

        console.print("[bold]independent recompute verification[/bold]")
        how = f"pinned {lock.pick}" if lock.pick else f"policy {lock.policy}"
        console.print(f"  selection replayed: {how}", soft_wrap=True)
        check("mission.yaml hash", mission_ok)
        check("DB snapshot hash", db_ok)
        check("design hash (full recompile)", design_ok)
        if not design_ok:
            console.print(f"    lock:       {lock.design_hash}")
            console.print(f"    recomputed: {recomputed_hash}")

    if not (mission_ok and db_ok and design_ok):
        raise typer.Exit(5)
    if not as_json:
        console.print("[green]design is reproducible[/green]")


@app.command()
def artifacts(
    project: Path,
    verify: bool = typer.Option(False, "--verify", help="regenerate and byte-diff"),
    db: str = typer.Option(None, "--db"),
):
    """Emit the build package from a gated design (refuses on any FAIL)."""
    from droneforge.artifacts import build_package, verify_package
    from droneforge.core.waiver import WaiverLog
    from droneforge.verify import GateReport

    cdb = _open_db(db)
    design = _load_design(project)
    lock = _load_lock(project)
    _warn_db_drift(project, cdb)
    gpath = project / "gates.json"
    if not gpath.exists():
        console.print("[red]no gates.json — run `df gate` first[/red]")
        raise typer.Exit(2)
    gates = GateReport.model_validate_json(gpath.read_text())
    if gates.design_hash != design.design_hash():
        console.print("[red]gates.json is stale (design hash mismatch) — re-run `df gate`[/red]")
        raise typer.Exit(2)

    from droneforge.core.testlog import TestLog

    testlog = TestLog.load(project)
    waivers = WaiverLog.load(project)
    out = project / "out"
    if verify:
        mismatches = verify_package(design, cdb, gates, out, lock.created_utc,
                                    testlog=testlog, waivers=waivers)
        if mismatches:
            console.print("[red]regeneration diff:[/red]")
            for m in mismatches:
                console.print(f"  {m}")
            raise typer.Exit(5)
        console.print("[green]byte-identical regeneration verified[/green]")
        return
    files = build_package(design, cdb, gates, out, lock.created_utc,
                          testlog=testlog, waivers=waivers)
    console.print(f"[green]{len(files)} artifacts[/green] -> {out}/")
    for f in files:
        console.print(f"  {f.relative_to(project)}")


def _print_correlation(rows) -> None:
    for r in rows:
        mark = "[green]OK[/green]" if r.ok else "[red]OUT OF BAND[/red]"
        console.print(
            f"  {r.name}: predicted {r.predicted:.1f}, measured {r.measured:.1f} "
            f"({r.delta_pct:+.1f}% vs ±{r.band_pct:.0f}%) {mark}"
        )


@ingest_app.command("thrust")
def ingest_thrust(
    csv_file: Path,
    component: str = typer.Option(..., "--component", help="motor id in the DB"),
    prop: str = typer.Option(..., "--prop", help="prop designation, e.g. G26x8.5"),
    project: Path = typer.Option(None, help="bind to this project's design/cards"),
    operator: str = typer.Option(None, help="who ran the stand (testlog)"),
    cal_date: str = typer.Option(None, "--cal-date", help="equipment calibration date (ISO)"),
    cal_ref: str = typer.Option(None, "--cal-ref", help="calibration certificate reference"),
    environment: str = typer.Option(None, "--env", help="test environment notes"),
    db: str = typer.Option(None, "--db"),
):
    """Thrust-stand CSV -> full-sweep correlation -> kv/r_phase/i0 to P2."""
    from droneforge.ingest import ingest_thrust_csv

    cdb = _open_db(db)
    design_hash, cards, prop_id, esc_eff = None, None, None, 0.97
    if project is not None:
        design_hash = _load_lock(project).design_hash
        design = _load_design(project)
        prop_id = design.selection("prop").component_id
        esc_eff = cdb.get(design.selection("esc").component_id).efficiency
        cpath = project / "out" / "test_cards" / "cards.json"
        if cpath.exists():
            cards = json.loads(cpath.read_text())
    try:
        result = ingest_thrust_csv(
            cdb, component, csv_file, prop, design_hash, cards,
            prop_component_id=prop_id, esc_efficiency=esc_eff,
            project=project, operator=operator,
            calibration_date=cal_date, calibration_ref=cal_ref,
            environment=environment,
        )
    except FileNotFoundError:
        _fail(f"{csv_file}: no such file")
    except (KeyError, TypeError, ValueError) as e:
        _fail(str(e))
    console.print(
        f"[green]ingested[/green] {result.n_rows} rows; max thrust "
        f"{result.max_thrust_gf:.0f} gf (rho {result.rho:.3f} kg/m^3)"
    )
    if result.fit:
        f = result.fit
        r_txt = f"{f.r_phase_ohm:.4f} ohm" if f.r_phase_ohm else "—"
        console.print(
            f"  fit ({f.n_points} pts, R²={f.r2:.4f}): kv {f.kv_rpm_v:.1f} rpm/V, "
            f"i0 {f.i0_a:.2f} A, r_phase {r_txt}"
        )
    for reason in result.fit_refused:
        console.print(f"  [yellow]fit not applied:[/yellow] {reason}")
    for u in result.upgraded:
        console.print(f"  upgraded: {u}")
    _print_correlation(result.correlation)
    _print_correlation(result.correlation_b3)
    for n in result.notes:
        console.print(f"  [dim]{n}[/dim]")
    if project is not None and result.correlation:
        console.print(f"  testlog: recorded B1 -> {project}/testlog.json")
    if not result.all_within_band:
        console.print(
            "[yellow]outside tolerance band -> fix loop: re-check the build, "
            "then `df regate` (the DB now carries the P2 numbers)[/yellow]"
        )


@ingest_app.command("battery")
def ingest_battery(
    csv_file: Path,
    component: str = typer.Option(None, "--component",
                                  help="battery id (default: project selection)"),
    project: Path = typer.Option(None, help="bind to this project's design/cards"),
    operator: str = typer.Option(None, help="who ran the cycler (testlog)"),
    cal_date: str = typer.Option(None, "--cal-date", help="equipment calibration date (ISO)"),
    cal_ref: str = typer.Option(None, "--cal-ref", help="calibration certificate reference"),
    environment: str = typer.Option(None, "--env", help="test environment notes"),
    db: str = typer.Option(None, "--db"),
):
    """Cycler pulse CSV -> DC-IR + sag vs card B2 -> r_int to P2."""
    from droneforge.ingest import ingest_battery_csv

    cdb = _open_db(db)
    design_hash, cards, series = None, None, 1
    if project is not None:
        design_hash = _load_lock(project).design_hash
        sel = _load_design(project).selection("battery")
        component = component or sel.component_id
        series = sel.qty
        cpath = project / "out" / "test_cards" / "cards.json"
        if cpath.exists():
            cards = json.loads(cpath.read_text())
    if component is None:
        _fail("--component required when no --project is given")
    try:
        result = ingest_battery_csv(
            cdb, component, csv_file, design_hash, cards,
            series=series, project=project, operator=operator,
            calibration_date=cal_date, calibration_ref=cal_ref,
            environment=environment,
        )
    except FileNotFoundError:
        _fail(f"{csv_file}: no such file")
    except (KeyError, TypeError, ValueError) as e:
        _fail(str(e))
    console.print(
        f"[green]ingested[/green] {result.n_rows} rows; "
        f"R0 {result.r0_mohm_pack:.1f} mohm/pack"
        + "".join(f", sag@{k:.0f}C {v:.2f} V" for k, v in sorted(result.sag_v.items()))
    )
    for u in result.upgraded:
        console.print(f"  upgraded: {u}")
    _print_correlation(result.correlation)
    for n in result.notes:
        console.print(f"  [dim]{n}[/dim]")
    if project is not None and result.correlation:
        console.print(f"  testlog: recorded B2 -> {project}/testlog.json")
    if result.correlation and not result.all_within_band:
        console.print(
            "[yellow]outside tolerance band -> re-check the pack, "
            "then `df regate` (the DB now carries the P2 numbers)[/yellow]"
        )


@ingest_app.command("flight")
def ingest_flight(
    log_file: Path,
    project: Path = typer.Option(None, help="bind to this project's design/cards"),
    operator: str = typer.Option(None, help="who flew (testlog)"),
):
    """ArduPilot .bin (or GCS CSV) -> hover power/endurance vs card F1."""
    from droneforge.ingest import ingest_flight_log

    cards, usable_wh, rho_d, design_hash = None, None, None, None
    if project is not None:
        design_hash = _load_lock(project).design_hash
        design = _load_design(project)
        usable_wh = design.sizing.usable_energy.to("W*hr").magnitude
        rho_d = design.sizing.rho_design.to("kg/m^3").magnitude
        cpath = project / "out" / "test_cards" / "cards.json"
        if cpath.exists():
            cards = json.loads(cpath.read_text())
    try:
        result = ingest_flight_log(
            log_file, cards, usable_energy_wh=usable_wh, rho_design=rho_d,
            design_hash=design_hash, project=project, operator=operator,
        )
    except (ValueError, RuntimeError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2) from None
    console.print(
        f"[green]hover window[/green] {result.duration_s:.0f} s "
        f"(t={result.hover_t0:.0f}..{result.hover_t1:.0f} s"
        + (f", alt {result.mean_alt_m:.0f} m" if result.mean_alt_m is not None else "")
        + f"): {result.mean_power_w:.0f} W, {result.mean_current_a:.1f} A "
        f"at {result.mean_voltage_v:.1f} V"
    )
    if result.endurance_extrap_min:
        console.print(
            f"  endurance extrapolated to design density: "
            f"{result.endurance_extrap_min:.1f} min"
        )
    _print_correlation(result.correlation)
    for n in result.notes:
        console.print(f"  [dim]{n}[/dim]")
    if project is not None and result.correlation:
        console.print(f"  testlog: recorded F1 -> {project}/testlog.json")
    elif project is None:
        console.print("  [dim]analysis only — pass --project to correlate "
                      "against card F1 and record it[/dim]")
    if result.correlation and not result.all_within_band:
        console.print(
            "[yellow]outside tolerance band -> the model or the build is off; "
            "check B1/B2 first, then `df regate`[/yellow]"
        )


def _load_cards(project: Path) -> dict:
    cpath = project / "out" / "test_cards" / "cards.json"
    if not cpath.exists():
        console.print(f"[red]no test cards in {project}/out — run `df artifacts` first[/red]")
        raise typer.Exit(2)
    return json.loads(cpath.read_text())


@test_app.command("record")
def test_record(
    project: Path,
    card_id: str = typer.Argument(..., help="card to record, e.g. F2 or F3"),
    value: list[str] = typer.Option(..., "--value", "-v",
                                    help="key=number, repeatable"),
    operator: str = typer.Option(None, help="who ran the test"),
):
    """Record measured values against a test card (F2 hammer, F3 signature...)."""
    from droneforge.ingest.manual import record_card_result

    values = {}
    for item in value:
        key, _, raw = item.partition("=")
        try:
            values[key.strip()] = float(raw)
        except ValueError:
            console.print(f"[red]--value needs key=number, got '{item}'[/red]")
            raise typer.Exit(2) from None
    design_hash = _load_lock(project).design_hash
    cards = _load_cards(project)
    try:
        entry, rows, notes = record_card_result(
            project, card_id.upper(), values, cards, design_hash,
            operator=operator,
        )
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2) from None
    _print_correlation(rows)
    for n in notes:
        console.print(f"  [dim]{n}[/dim]")
    color = "green" if entry.verdict == "pass" else "red"
    console.print(
        f"[{color}]{entry.card_id} {entry.verdict}[/{color}] "
        f"-> {project}/testlog.json"
    )


@test_app.command("log")
def test_log(project: Path):
    """The project's test ledger: every recorded card result."""
    from droneforge.core.testlog import TestLog

    log = TestLog.load(project)
    if not log.entries:
        console.print("testlog is empty — bench and ingest, or `df test record`")
        return
    current = None
    lpath = project / "design.lock"
    if lpath.exists():
        current = _load_lock(project).design_hash
    t = Table(title=f"testlog — {project} ({len(log.entries)} entries)")
    for col in ("when", "card", "rig", "verdict", "operator", "source", "design"):
        t.add_column(col)
    for e in log.entries:
        color = "green" if e.verdict == "pass" else "red"
        stale = (
            "current" if current and e.design_hash == current
            else "[yellow]stale[/yellow]"
        )
        t.add_row(
            e.recorded_utc, e.card_id, e.rig,
            f"[{color}]{e.verdict}[/{color}]",
            e.operator or "-", e.source or "-", stale,
        )
    console.print(t)


@db_app.command("init")
def db_init(db: str = typer.Option(None, "--db")):
    """Create and seed the component DB."""
    cdb = _open_db(db)
    console.print(f"DB at {cdb.path}: {cdb.count()} components, snapshot {cdb.snapshot_hash()[:23]}…")


@db_app.command("list")
def db_list(kind: str = typer.Argument(None), db: str = typer.Option(None, "--db")):
    cdb = _open_db(db)
    t = Table(title=f"components ({cdb.snapshot_hash()[:23]}…)")
    for col in ("id", "kind", "mpn", "status", "mass", "cost"):
        t.add_column(col)
    for c in cdb.all(kind):
        t.add_row(c.id, c.kind, c.mpn, c.status, str(c.mass),
                  f"${c.cost_usd:,.0f}" if c.cost_usd else "-")
    console.print(t)


@db_app.command("show")
def db_show(component_id: str, db: str = typer.Option(None, "--db")):
    cdb = _open_db(db)
    comp = cdb.get(component_id)
    console.print_json(comp.model_dump_json())
    meas = cdb.measurements(component_id)
    if meas:
        console.print(f"[bold]{len(meas)} measurement(s):[/bold]")
        for m in meas:
            console.print(f"  {m['created_utc']} {m['rig']}: {m['summary']}")


@db_app.command("review")
def db_review(db: str = typer.Option(None, "--db")):
    """List LLM-extracted candidates awaiting human approval."""
    from droneforge.ai import review_queue

    cdb = _open_db(db)
    entries = review_queue(cdb)
    if not entries:
        console.print("review queue is empty")
        return
    for e in entries:
        c = e["candidate"]
        console.print(f"  {c['id']} ({c['kind']}, {c['mpn']}) queued {e['queued_utc']}")


@db_app.command("approve")
def db_approve(
    component_id: str,
    approver: str = typer.Option(..., "--by", help="who signs this off"),
    db: str = typer.Option(None, "--db"),
):
    """Human sign-off: insert a queued candidate into the DB at P0."""
    from droneforge.ai import approve_candidate

    cdb = _open_db(db)
    approve_candidate(cdb, component_id, approver)
    console.print(f"[green]approved[/green] {component_id} (P0, by {approver})")


@db_app.command("audit")
def db_audit(
    as_json: bool = typer.Option(False, "--json"),
    db: str = typer.Option(None, "--db"),
):
    """Database health: provenance breakdown, missing data, bench priorities."""
    from collections import Counter

    cdb = _open_db(db)
    all_comps = cdb.all(include_obsolete=True)

    kind_counts: dict[str, int] = Counter(c.kind for c in all_comps)
    status_counts: dict[str, int] = Counter(c.status for c in all_comps)

    prov_totals: dict[str, int] = Counter()
    comp_prov: list[dict] = []
    for comp in all_comps:
        p_counts: dict[str, int] = Counter()
        total = 0
        for _fname, val in comp.model_dump().items():
            if isinstance(val, dict) and "provenance" in val and "magnitude" in val:
                p_counts[val["provenance"]] += 1
                prov_totals[val["provenance"]] += 1
                total += 1
        if total:
            comp_prov.append({
                "id": comp.id, "kind": comp.kind,
                "total_params": total,
                "by_level": dict(p_counts),
                "p0_count": p_counts.get("P0", 0),
            })

    meas_counts: dict[str, int] = {}
    for comp in all_comps:
        m = cdb.measurements(comp.id)
        if m:
            meas_counts[comp.id] = len(m)

    motors = cdb.all("motor")
    props = cdb.all("prop")
    combo_gaps = []
    for motor in motors:
        tested_props = {pt.prop for pt in motor.thrust_points}
        for prop in props:
            if prop.designation not in tested_props:
                d = prop.diameter.to("in").magnitude
                if motor.prop_min.to("in").magnitude <= d <= motor.prop_max.to("in").magnitude:
                    combo_gaps.append({
                        "motor": motor.id, "prop": prop.id,
                        "prop_designation": prop.designation,
                    })

    bench_priority = sorted(comp_prov, key=lambda x: -x["p0_count"])

    COVERAGE_CLASSES = [
        "5-inch", "7-inch", "10-inch", "13-inch", "15-inch",
        "18-inch", "22-inch", "28-inch", "heavy-lift",
    ]
    COVERAGE_KINDS = ["motor", "esc", "battery", "prop", "fc"]

    class_coverage: dict[str, dict[str, list[str]]] = {
        vc: {k: [] for k in COVERAGE_KINDS} for vc in COVERAGE_CLASSES
    }
    for comp in all_comps:
        for vc in comp.vehicle_classes:
            for target_class in COVERAGE_CLASSES:
                if target_class in vc:
                    kind = comp.kind if comp.kind in COVERAGE_KINDS else None
                    if kind:
                        class_coverage[target_class][kind].append(comp.id)
    coverage_gaps = []
    for vc in COVERAGE_CLASSES:
        for kind in COVERAGE_KINDS:
            if not class_coverage[vc][kind]:
                coverage_gaps.append({"class": vc, "kind": kind})

    if as_json:
        print(json.dumps({
            "total_components": len(all_comps),
            "by_kind": dict(kind_counts),
            "by_status": dict(status_counts),
            "provenance_totals": dict(prov_totals),
            "components": comp_prov,
            "measurements": meas_counts,
            "motor_prop_gaps": combo_gaps,
            "bench_priority": [c["id"] for c in bench_priority[:10]],
            "class_coverage": {
                vc: {k: ids for k, ids in kinds.items()}
                for vc, kinds in class_coverage.items()
            },
            "coverage_gaps": coverage_gaps,
        }, indent=2, sort_keys=True))
        return

    console.print(f"[bold]component database[/bold]  ({len(all_comps)} components)")

    t = Table(title="by kind")
    t.add_column("Kind")
    t.add_column("Count", justify="right")
    for k, v in sorted(kind_counts.items()):
        t.add_row(k, str(v))
    console.print(t)

    t = Table(title="by status")
    t.add_column("Status")
    t.add_column("Count", justify="right")
    for s, v in sorted(status_counts.items()):
        t.add_row(s, str(v))
    console.print(t)

    console.print("\n[bold]provenance distribution[/bold]")
    total_params = sum(prov_totals.values())
    for level in ("P0", "P1", "P2", "P3"):
        n = prov_totals.get(level, 0)
        if n:
            pct = n / total_params * 100
            color = "red" if level == "P0" else ("yellow" if level == "P1" else "green")
            console.print(f"  [{color}]{level}: {n} params ({pct:.0f}%)[/{color}]")

    console.print("\n[bold]vehicle class coverage[/bold]")
    t = Table()
    t.add_column("Class")
    for k in COVERAGE_KINDS:
        t.add_column(k, justify="right")
    for vc in COVERAGE_CLASSES:
        row = []
        for k in COVERAGE_KINDS:
            n = len(class_coverage[vc][k])
            row.append(f"[green]{n}[/green]" if n else "[red]0[/red]")
        t.add_row(vc, *row)
    console.print(t)
    if coverage_gaps:
        console.print(f"  [yellow]{len(coverage_gaps)} gaps[/yellow] — "
                      "add vehicle_classes tags to components to fill")

    if bench_priority:
        console.print("\n[bold]bench test priority[/bold] (most P0 params first)")
        t = Table()
        for col in ("Component", "Kind", "P0", "Total", "Measurements"):
            t.add_column(col, justify="right" if col != "Component" else "left")
        for cp in bench_priority[:15]:
            n_meas = meas_counts.get(cp["id"], 0)
            t.add_row(
                cp["id"], cp["kind"],
                str(cp["p0_count"]), str(cp["total_params"]),
                str(n_meas) if n_meas else "[dim]none[/dim]",
            )
        console.print(t)

    if combo_gaps:
        console.print(f"\n[bold]motor/prop combos with no thrust data[/bold] ({len(combo_gaps)})")
        for g in combo_gaps[:10]:
            console.print(f"  {g['motor']} + {g['prop_designation']} ({g['prop']})")
        if len(combo_gaps) > 10:
            console.print(f"  [dim]… and {len(combo_gaps) - 10} more[/dim]")

    if not meas_counts:
        console.print("\n[dim]no bench measurements recorded yet[/dim]")
    else:
        console.print(f"\n[bold]{sum(meas_counts.values())} measurement(s)[/bold] "
                      f"across {len(meas_counts)} component(s)")


@db_app.command("upgrades")
def db_upgrades(
    component_id: str = typer.Argument(None),
    db: str = typer.Option(None, "--db"),
):
    """Show parameter upgrade audit trail (provenance changes over time)."""
    cdb = _open_db(db)
    entries = cdb.upgrade_log(component_id)
    if not entries:
        console.print("[dim]no parameter upgrades recorded yet[/dim]")
        return
    t = Table(title=f"upgrade log ({len(entries)} entries)")
    for col in ("Component", "Param", "Provenance", "Old", "New", "Unit", "Source", "When"):
        t.add_column(col)
    for u in entries:
        t.add_row(
            u["component_id"], u["param"],
            f"{u['old_provenance']} → {u['new_provenance']}",
            f"{u['old_magnitude']:g}", f"{u['new_magnitude']:g}",
            u["unit"], u["source"] or "—", u["upgraded_utc"][:19],
        )
    console.print(t)


@db_app.command("compat")
def db_compat(
    project: Path,
    as_json: bool = typer.Option(False, "--json"),
    db: str = typer.Option(None, "--db"),
):
    """Check component compatibility for a compiled design."""
    from droneforge.db.compatibility import check_design_compatibility

    cdb = _open_db(db)
    design = _load_design(project)
    issues = check_design_compatibility(design, cdb)
    if as_json:
        import json
        print(json.dumps(
            [{"severity": i.severity, "rule": i.rule, "detail": i.detail,
              "components": i.component_ids} for i in issues],
            indent=2,
        ))
        return

    if not issues:
        console.print("[green]All component selections are compatible.[/green]")
        return

    t = Table(title=f"Compatibility issues ({len(issues)})")
    t.add_column("Severity")
    t.add_column("Rule")
    t.add_column("Detail")
    t.add_column("Components")
    for i in issues:
        color = "red" if i.severity == "error" else "yellow"
        t.add_row(
            f"[{color}]{i.severity}[/{color}]",
            i.rule,
            i.detail,
            ", ".join(i.component_ids),
        )
    console.print(t)
    errors = sum(1 for i in issues if i.severity == "error")
    if errors:
        _fail(f"{errors} compatibility error(s)")


@app.command()
def status(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Where is this vehicle? Pipeline, gates, provenance, campaign, next step."""
    from droneforge.cli.status import collect_status, render_status

    cdb = _open_db(db)
    st = collect_status(project, cdb)
    if as_json:
        print(json.dumps(st, indent=2, sort_keys=True))
        return
    render_status(st, console)


@app.command()
def doctor():
    """Check optional tooling: SITL, WireViz, CAD extra."""
    from droneforge.verify.sitl import sitl_available

    console.print(f"droneforge {__version__}")
    ok, why = sitl_available()
    console.print(f"  SITL (gate G8): {'[green]ok[/green]' if ok else f'[yellow]skip[/yellow] — {why}'}")
    wv = shutil.which("wireviz")
    console.print(
        f"  wireviz CLI: {'[green]ok[/green] — render harness sheets with `wireviz out/harness/wireviz.yaml`' if wv else '[yellow]not found[/yellow] — pipx install wireviz (GPLv3 tool, invoked externally)'}"
    )
    try:
        import build123d  # noqa: F401
        console.print("  cad extra (M2): [green]ok[/green]")
    except ImportError:
        console.print("  cad extra (M2): [yellow]not installed[/yellow] — uv sync --extra cad")


@app.command()
def audit(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """P0 assumptions, weakest margins, missing tests, requirement coverage, and next action."""
    from droneforge.core.testlog import TestLog
    from droneforge.verify.gates import GateReport
    from droneforge.verify.recompute import audit_provenance

    cdb = _open_db(db)
    design = _load_design(project)

    p0_items = [e for e in audit_provenance(design, cdb) if e["provenance"] == "P0"]
    p1_items = [e for e in audit_provenance(design, cdb) if e["provenance"] == "P1"]

    gpath = project / "gates.json"
    gate_checks_ranked = []
    req_to_gates: dict[str, list[str]] = {}
    req_to_checks: dict[str, list[str]] = {}
    if gpath.exists():
        gates = GateReport.model_validate_json(gpath.read_text())
        for g in gates.results:
            for rid in g.requirement_ids:
                req_to_gates.setdefault(rid, []).append(g.id)
            for c in g.checks:
                for rid in c.requirement_ids:
                    req_to_checks.setdefault(rid, []).append(
                        f"{g.id}.{c.name}")
                if c.passed and c.margin:
                    gate_checks_ranked.append({
                        "gate": g.id, "check": c.name, "margin": c.margin,
                        "reqs": c.requirement_ids,
                    })

    all_req_ids = [r.id for r in design.requirements.requirements]
    covered = [rid for rid in all_req_ids if rid in req_to_gates]
    uncovered = [rid for rid in all_req_ids if rid not in req_to_gates]
    coverage_pct = len(covered) / len(all_req_ids) * 100 if all_req_ids else 0

    coverage_detail = []
    for r in design.requirements.requirements:
        method = "open"
        if r.id in req_to_checks:
            method = "analysis/gate"
        coverage_detail.append({
            "id": r.id, "name": r.name, "category": r.category.value,
            "method": method,
            "gates": req_to_gates.get(r.id, []),
            "checks": req_to_checks.get(r.id, []),
        })

    testlog = TestLog.load(project)
    expected = {"B1", "B2", "B3", "E1", "E2", "F1", "F2"}
    if design.mission.constraints.magnetic_clean:
        expected.add("F3")
    latest = testlog.latest(design.design_hash()) if testlog.entries else {}
    completed = set(latest.keys())
    missing = sorted(expected - completed)

    if as_json:
        print(json.dumps({
            "p0_count": len(p0_items),
            "p1_count": len(p1_items),
            "p0_items": p0_items,
            "weakest_margins": gate_checks_ranked[:10],
            "missing_cards": missing,
            "completed_cards": sorted(completed),
            "requirement_coverage": {
                "total": len(all_req_ids),
                "covered": len(covered),
                "uncovered": len(uncovered),
                "coverage_pct": round(coverage_pct, 1),
                "uncovered_ids": uncovered,
                "detail": coverage_detail,
            },
        }, indent=2, sort_keys=True))
        return

    if p0_items:
        t = Table(title=f"P0 hotspots — {len(p0_items)} datasheet claims")
        for col in ("component", "param", "value", "source"):
            t.add_column(col)
        for e in p0_items:
            t.add_row(e["component"], e["param"], e["value"], e["source"])
        console.print(t)
    else:
        console.print("[green]no P0 hotspots — all chain parameters are bench-measured[/green]")

    if p1_items:
        console.print(f"[yellow]{len(p1_items)} P1 params (vendor data, not own bench)[/yellow]")

    if gate_checks_ranked:
        console.print()
        t = Table(title="Weakest margins (closest to limit)")
        for col in ("gate", "check", "margin", "requirements"):
            t.add_column(col)
        for e in gate_checks_ranked[:10]:
            t.add_row(e["gate"], e["check"], e["margin"], ", ".join(e["reqs"]))
        console.print(t)

    console.print()
    if missing:
        console.print(f"[yellow]missing test cards:[/yellow] {', '.join(missing)}")
    else:
        console.print("[green]all test cards completed[/green]")

    console.print()
    color = "green" if coverage_pct == 100 else "yellow"
    console.print(
        f"[bold]requirement coverage:[/bold] [{color}]{len(covered)}/{len(all_req_ids)} "
        f"({coverage_pct:.0f}%)[/{color}]"
    )
    if uncovered:
        t = Table(title=f"Requirements not verified by any gate ({len(uncovered)})")
        for col in ("ID", "Name", "Category"):
            t.add_column(col)
        req_map = {r.id: r for r in design.requirements.requirements}
        for rid in uncovered:
            r = req_map[rid]
            t.add_row(rid, r.name, r.category.value)
        console.print(t)

    if missing:
        first = missing[0]
        console.print(f"\n[bold]next:[/bold] bench card {first}")
    elif p0_items:
        console.print(
            "\n[bold]next:[/bold] burn down P0 — run card B1 (df ingest thrust)"
        )
    else:
        console.print("\n[bold]next:[/bold] all audits clear")


@app.command()
def correlation(
    project: Path,
    as_json: bool = typer.Option(False, "--json"),
    db: str = typer.Option(None, "--db"),
):
    """Correlation report: predicted vs measured across all bench/flight data."""
    from droneforge.core.testlog import TestLog
    from droneforge.verify.recompute import audit_provenance

    cdb = _open_db(db)
    design = _load_design(project)
    testlog = TestLog.load(project)

    all_prov = audit_provenance(design, cdb)
    prov_counts = {}
    for e in all_prov:
        p = e["provenance"]
        prov_counts[p] = prov_counts.get(p, 0) + 1

    latest = testlog.latest(design.design_hash())
    all_corr = []
    for card_id in sorted(latest):
        entry = latest[card_id]
        for cr in entry.correlation:
            all_corr.append({
                "card": card_id, "axis": cr.name,
                "predicted": cr.predicted, "measured": cr.measured,
                "delta_pct": cr.delta_pct, "band_pct": cr.band_pct,
                "in_band": cr.ok,
            })

    out_of_band = [c for c in all_corr if not c["in_band"]]
    mean_abs_err = (
        sum(abs(c["delta_pct"]) for c in all_corr) / len(all_corr)
        if all_corr else 0
    )

    if as_json:
        print(json.dumps({
            "provenance_summary": prov_counts,
            "total_chain_params": len(all_prov),
            "correlation_axes": len(all_corr),
            "out_of_band": len(out_of_band),
            "mean_abs_error_pct": round(mean_abs_err, 2),
            "detail": all_corr,
        }, indent=2, sort_keys=True))
        return

    console.print("[bold]provenance burn-down[/bold]")
    for p in ("P0", "P1", "P2", "P3"):
        n = prov_counts.get(p, 0)
        if n:
            color = "red" if p == "P0" else ("yellow" if p == "P1" else "green")
            console.print(f"  [{color}]{p}: {n} params[/{color}]")

    if not all_corr:
        console.print("\n[dim]no bench/flight data yet — run test cards to populate[/dim]")
        return

    console.print(f"\n[bold]correlation ({len(all_corr)} axes)[/bold]")
    t = Table()
    for col in ("Card", "Axis", "Predicted", "Measured", "Δ%", "Band", ""):
        t.add_column(col)
    for c in all_corr:
        status = "[green]OK[/green]" if c["in_band"] else "[red]OUT[/red]"
        t.add_row(
            c["card"], c["axis"], f"{c['predicted']:g}", f"{c['measured']:g}",
            f"{c['delta_pct']:+.1f}%", f"±{c['band_pct']:g}%", status,
        )
    console.print(t)
    console.print(f"  mean |Δ|: {mean_abs_err:.1f}%")
    if out_of_band:
        console.print(f"  [red]{len(out_of_band)} axis(es) out of band[/red]")
    else:
        console.print("  [green]all axes in band[/green]")


@app.command()
def trend(
    project: Path,
    as_json: bool = typer.Option(False, "--json"),
    db: str = typer.Option(None, "--db"),
):
    """Accuracy trend: prediction error over time across test entries."""
    from droneforge.artifacts.correlation import (
        accuracy_trend,
        check_regression,
    )
    from droneforge.core.testlog import TestLog

    design = _load_design(project)
    testlog = TestLog.load(project)
    snapshots = accuracy_trend(testlog, design.design_hash())

    if as_json:
        print(json.dumps([{
            "recorded_utc": s.recorded_utc,
            "card_id": s.card_id,
            "rig": s.rig,
            "n_axes": s.n_axes,
            "mean_abs_error_pct": s.mean_abs_error_pct,
            "max_abs_error_pct": s.max_abs_error_pct,
            "all_in_band": s.all_in_band,
        } for s in snapshots], indent=2))
        return

    if not snapshots:
        console.print("[dim]no correlation data yet — ingest test data to populate[/dim]")
        return

    console.print(f"[bold]accuracy trend ({len(snapshots)} entries)[/bold]\n")
    t = Table()
    for col in ("Time", "Card", "Rig", "Axes", "MAE", "Max |Δ|", "In band"):
        t.add_column(col)
    for s in snapshots:
        band_str = "[green]yes[/green]" if s.all_in_band else "[red]no[/red]"
        t.add_row(
            s.recorded_utc[:19], s.card_id, s.rig, str(s.n_axes),
            f"{s.mean_abs_error_pct:.1f}%", f"{s.max_abs_error_pct:.1f}%",
            band_str,
        )
    console.print(t)

    if len(snapshots) >= 2:
        first = snapshots[0].mean_abs_error_pct
        last = snapshots[-1].mean_abs_error_pct
        delta = last - first
        if delta < 0:
            console.print(f"  [green]improving: MAE {first:.1f}% → {last:.1f}% "
                          f"({delta:+.1f}%)[/green]")
        elif delta > 0:
            console.print(f"  [yellow]worsening: MAE {first:.1f}% → {last:.1f}% "
                          f"({delta:+.1f}%)[/yellow]")
        else:
            console.print(f"  [dim]stable: MAE {last:.1f}%[/dim]")

    regression = check_regression(snapshots)
    if regression:
        console.print(f"\n  [red bold]{regression}[/red bold]")


@app.command()
def diff(
    project: Path,
    other: Path = typer.Argument(..., help="second project or design.json to compare"),
    db: str = typer.Option(None, "--db"),
):
    """Compare two designs: mission, requirements, selections, gates, sizing."""
    from droneforge.verify.gates import GateReport

    design_a = _load_design(project)
    if other.is_file() and other.name == "design.json":
        from droneforge.core.design import Design
        design_b = Design.model_validate_json(other.read_text())
    else:
        design_b = _load_design(other)

    console.print(f"[bold]diff:[/bold] {design_a.project} vs {design_b.project}")
    console.print(f"  hash A: {design_a.design_hash()[:31]}…")
    console.print(f"  hash B: {design_b.design_hash()[:31]}…")
    if design_a.design_hash() == design_b.design_hash():
        console.print("[green]designs are identical[/green]")
        return

    console.print()
    _diff_section("Mission", _mission_diff(design_a, design_b))
    _diff_section("Requirements", _reqs_diff(design_a, design_b))
    _diff_section("Selections", _selection_diff(design_a, design_b))
    _diff_section("Sizing", _sizing_diff(design_a, design_b))

    ga_path = project / "gates.json"
    gb_path = (other.parent if other.is_file() else other) / "gates.json"
    if ga_path.exists() and gb_path.exists():
        ga = GateReport.model_validate_json(ga_path.read_text())
        gb = GateReport.model_validate_json(gb_path.read_text())
        _diff_section("Gates", _gates_diff(ga, gb))


def _diff_section(title: str, lines: list[str]) -> None:
    if not lines:
        return
    console.print(f"[bold]{title}:[/bold]")
    for line in lines:
        console.print(f"  {line}")
    console.print()


def _mission_diff(a, b) -> list[str]:
    lines = []
    flat_a = _flatten_mission(a.mission.model_dump(mode="json"))
    flat_b = _flatten_mission(b.mission.model_dump(mode="json"))
    for key in sorted(set(flat_a) | set(flat_b)):
        va, vb = flat_a.get(key), flat_b.get(key)
        if va != vb:
            sa = _fmt_val(va)
            sb = _fmt_val(vb)
            lines.append(f"{key}: {sa} -> {sb}")
    return lines


def _flatten_mission(d, prefix="") -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}" if not prefix else f"{prefix}.{k}"
        if isinstance(v, dict) and "magnitude" in v:
            out[key] = f"{v['magnitude']} {v.get('unit', '')}"
        elif isinstance(v, dict):
            out.update(_flatten_mission(v, key))
        elif isinstance(v, list) and v and isinstance(v[0], dict) and "magnitude" in v[0]:
            out[key] = ", ".join(f"{x['magnitude']} {x.get('unit', '')}" for x in v)
        else:
            out[key] = v
    return out


def _fmt_val(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, list):
        return str(v)
    return str(v)


def _reqs_diff(a, b) -> list[str]:
    lines = []
    ra = {r.id: r for r in a.requirements.requirements}
    rb = {r.id: r for r in b.requirements.requirements}
    for rid in sorted(set(ra) | set(rb)):
        if rid not in ra:
            lines.append(f"[green]+ {rid} {rb[rid].name}[/green]")
        elif rid not in rb:
            lines.append(f"[red]- {rid} {ra[rid].name}[/red]")
        else:
            da, db_ = ra[rid].describe(), rb[rid].describe()
            if da != db_:
                lines.append(f"{rid}: {da} -> {db_}")
    return lines


def _selection_diff(a, b) -> list[str]:
    lines = []
    sa = {s.role: s for s in a.selections}
    sb = {s.role: s for s in b.selections}
    for role in sorted(set(sa) | set(sb)):
        if role not in sa:
            lines.append(f"[green]+ {role}: {sb[role].component_id}[/green]")
        elif role not in sb:
            lines.append(f"[red]- {role}: {sa[role].component_id}[/red]")
        elif sa[role].component_id != sb[role].component_id:
            lines.append(f"{role}: {sa[role].component_id} -> {sb[role].component_id}")
        elif sa[role].qty != sb[role].qty:
            lines.append(f"{role} qty: {sa[role].qty} -> {sb[role].qty}")
    return lines


def _sizing_diff(a, b) -> list[str]:
    lines = []
    fields = [
        ("MTOW", lambda d: f"{d.sizing.mtow.q.to('kg').magnitude:.2f} kg"),
        ("n_rotors", lambda d: str(d.sizing.n_rotors)),
        ("endurance", lambda d: f"{d.sizing.endurance.q.to('min').magnitude:.1f} min"),
        ("hover power", lambda d: f"{d.sizing.hover_hot_high.electrical_power.q.to('W').magnitude:.0f} W"),
        ("hover throttle", lambda d: f"{d.sizing.hover_hot_high.throttle:.0%}"),
        ("cost", lambda d: f"${d.sizing.cost_usd:,.0f}"),
        ("template", lambda d: f"{d.template} v{d.template_version}"),
    ]
    for name, fn in fields:
        va, vb = fn(a), fn(b)
        if va != vb:
            lines.append(f"{name}: {va} -> {vb}")
    return lines


def _gates_diff(a, b) -> list[str]:
    lines = []
    ga = {g.id: g for g in a.results}
    gb = {g.id: g for g in b.results}
    for gid in sorted(set(ga) | set(gb)):
        if gid not in ga or gid not in gb:
            continue
        g_a, g_b = ga[gid], gb[gid]
        if g_a.status != g_b.status:
            lines.append(f"{gid}: {g_a.status} -> {g_b.status}")
        if g_a.provenance_floor != g_b.provenance_floor:
            lines.append(f"{gid} floor: {g_a.provenance_floor} -> {g_b.provenance_floor}")
    return lines


@app.command()
def impact(
    project: Path,
    requirement: str = typer.Option("", "--requirement", "-r",
                                    help="requirement ID to analyze"),
    compare: Path = typer.Option(None, "--compare", "-c",
                                 help="other project to compare against"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Show what gates, sizing, and downstream requirements a change affects."""
    from dataclasses import asdict

    from droneforge.compiler.impact import analyze_impact, compare_requirements

    design = _load_design(project)

    if compare is not None:
        design_b = _load_design(compare)
        impacts = compare_requirements(design.requirements, design_b.requirements)
        if as_json:
            print(json.dumps([asdict(i) for i in impacts], indent=2))
            return
        if not impacts:
            console.print("[green]requirement sets are identical[/green]")
            return
        t = Table(title="Requirement Change Impact Analysis")
        for col in ("Requirement", "Change", "Severity", "Affected Gates",
                     "Downstream Reqs", "Sizing Impact"):
            t.add_column(col)
        for imp in impacts:
            sev_color = {"critical": "red", "significant": "yellow",
                         "informational": "dim"}.get(imp.severity, "white")
            t.add_row(
                imp.requirement_id,
                imp.change_description,
                f"[{sev_color}]{imp.severity}[/{sev_color}]",
                ", ".join(imp.affected_gates) or "---",
                ", ".join(imp.affected_requirements) or "---",
                ", ".join(imp.affected_sizing) or "---",
            )
        console.print(t)
        n_crit = sum(1 for i in impacts if i.severity == "critical")
        n_sig = sum(1 for i in impacts if i.severity == "significant")
        n_info = sum(1 for i in impacts if i.severity == "informational")
        parts = []
        if n_crit:
            parts.append(f"[red]{n_crit} critical[/red]")
        if n_sig:
            parts.append(f"[yellow]{n_sig} significant[/yellow]")
        if n_info:
            parts.append(f"[dim]{n_info} informational[/dim]")
        console.print(f"\n[bold]{len(impacts)}[/bold] changes: {', '.join(parts)}")

    elif requirement:
        try:
            imp = analyze_impact(requirement, design.requirements)
        except KeyError:
            _fail(f"requirement {requirement} not found in {project}")
        if as_json:
            print(json.dumps(asdict(imp), indent=2))
            return
        sev_color = {"critical": "red", "significant": "yellow",
                     "informational": "dim"}.get(imp.severity, "white")
        console.print(f"\n[bold]Impact: {imp.requirement_id}[/bold] ({imp.requirement_name})")
        console.print(f"  Severity: [{sev_color}]{imp.severity}[/{sev_color}]")
        console.print(f"  Affected gates: {', '.join(imp.affected_gates) or '(none)'}")
        console.print(f"  Downstream requirements: "
                      f"{', '.join(imp.affected_requirements) or '(none)'}")
        console.print(f"  Sizing impact: {', '.join(imp.affected_sizing) or '(none)'}")

    else:
        _fail("specify --requirement REQ-xxx or --compare <project>")


@waiver_app.command("create")
def waiver_create(
    project: Path,
    gate: str = typer.Argument(..., help="gate ID, e.g. G4"),
    rationale: str = typer.Option(..., "--rationale", "-r"),
    reviewer: str = typer.Option(..., "--reviewer"),
    check: str = typer.Option("", "--check", help="specific check name (omit to waive entire gate)"),
    requirement_ids: str = typer.Option("", "--reqs", help="comma-separated requirement IDs"),
    conditions: str = typer.Option("", "--conditions", help="conditions for acceptance"),
    expires: str = typer.Option("", "--expires", help="ISO expiry date, e.g. 2026-09-01T00:00:00+00:00"),
):
    """Create a waiver for a failing gate or check."""
    from droneforge.core.waiver import create_waiver

    design = _load_design(project)
    req_list = [r.strip() for r in requirement_ids.split(",") if r.strip()]
    w = create_waiver(
        project, gate, rationale, reviewer,
        check_name=check,
        requirement_ids=req_list,
        conditions=conditions,
        expires_utc=expires,
        design_hash=design.design_hash(),
    )
    console.print(f"[green]created {w.id}[/green] — {gate}"
                  + (f".{check}" if check else "")
                  + f" waived by {reviewer}")


@waiver_app.command("list")
def waiver_list(
    project: Path,
    as_json: bool = typer.Option(False, "--json"),
    all_: bool = typer.Option(False, "--all", help="include expired/withdrawn"),
):
    """List waivers for a project."""
    from droneforge.core.waiver import WaiverLog

    log = WaiverLog.load(project)
    items = log.waivers if all_ else log.active()
    if as_json:
        print(json.dumps([w.model_dump() for w in items], indent=2))
        return
    if not items:
        console.print("no active waivers")
        return
    t = Table(title=f"Waivers ({len(items)})")
    for col in ("ID", "Gate", "Check", "Reviewer", "Status", "Rationale"):
        t.add_column(col)
    for w in items:
        t.add_row(w.id, w.gate_id, w.check_name or "(gate)", w.reviewer,
                  w.status, w.rationale[:60])
    console.print(t)


@waiver_app.command("withdraw")
def waiver_withdraw(
    project: Path,
    waiver_id: str = typer.Argument(..., help="waiver ID, e.g. W001"),
):
    """Withdraw (deactivate) a waiver."""
    from droneforge.core.waiver import WaiverLog

    log = WaiverLog.load(project)
    found = next((w for w in log.waivers if w.id == waiver_id), None)
    if not found:
        _fail(f"waiver {waiver_id} not found")
    found.status = "withdrawn"
    log.save(project)
    console.print(f"[yellow]withdrawn {waiver_id}[/yellow]")


req_app = typer.Typer(no_args_is_help=True)
app.add_typer(req_app, name="requirements", help="Requirement traceability")


@req_app.command("report")
def requirements_report(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Requirements grouped by category with traceability and achieved values."""
    from droneforge.verify.gates import GateReport

    design = _load_design(project)
    reqs = design.requirements

    gpath = project / "gates.json"
    gates = None
    if gpath.exists():
        gates = GateReport.model_validate_json(gpath.read_text())

    from droneforge.artifacts.report import _achieved_map
    achieved = _achieved_map(design, gates) if gates else {}

    req_to_gates: dict[str, list[str]] = {}
    if gates:
        for g in gates.results:
            for rid in g.requirement_ids:
                req_to_gates.setdefault(rid, []).append(g.id)

    if as_json:
        out = []
        for r in reqs.requirements:
            out.append({
                "id": r.id, "name": r.name, "category": r.category.value,
                "status": r.status.value, "op": r.op,
                "target": r.describe(),
                "achieved": achieved.get(r.id, ""),
                "gates": req_to_gates.get(r.id, []),
                "source": r.source,
                "derived_from": r.derived_from,
                "rationale": r.rationale,
            })
        print(json.dumps(out, indent=2))
        return

    by_cat = reqs.by_category()
    for cat in sorted(by_cat, key=lambda c: c.value):
        cat_reqs = by_cat[cat]
        t = Table(title=f"{cat.value} ({len(cat_reqs)})")
        for col in ("ID", "Requirement", "Target", "Achieved", "Source", "Gates"):
            t.add_column(col)
        for r in cat_reqs:
            gate_list = ", ".join(req_to_gates.get(r.id, []))
            t.add_row(
                r.id, r.name, r.describe(),
                achieved.get(r.id, "—"),
                r.source or "—",
                gate_list or "—",
            )
        console.print(t)
        console.print()

    total = len(reqs.requirements)
    verified = len([r for r in reqs.requirements if r.id in req_to_gates])
    console.print(
        f"[bold]{total}[/bold] requirements, "
        f"[green]{verified}[/green] verified by gates, "
        f"[yellow]{total - verified}[/yellow] not yet gate-verified"
    )


@req_app.command("coverage")
def requirements_coverage(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Verification coverage matrix: how each requirement is verified (analysis, test, simulation, open)."""
    from droneforge.core.testlog import TestLog
    from droneforge.verify.gates import GateReport
    from droneforge.verify.recompute import build_coverage_matrix

    design = _load_design(project)
    gpath = project / "gates.json"
    gates = GateReport.model_validate_json(gpath.read_text()) if gpath.exists() else None
    testlog = TestLog.load(project)
    matrix = build_coverage_matrix(design, gates=gates, testlog=testlog)

    if as_json:
        print(json.dumps({
            "total": matrix.total,
            "by_method": matrix.by_method,
            "coverage_pct": round(matrix.coverage_pct, 1),
            "entries": [e.model_dump() for e in matrix.entries],
        }, indent=2))
        return

    METHOD_COLORS = {
        "analysis": "green",
        "test": "cyan",
        "analysis+test": "bold green",
        "simulation": "blue",
        "open": "yellow",
    }

    t = Table(title="Verification coverage matrix")
    for col in ("ID", "Requirement", "Category", "Method", "Gates", "Cards",
                "Card status", "Margin"):
        t.add_column(col)
    for e in matrix.entries:
        color = METHOD_COLORS.get(e.method, "white")
        card_color = {"pass": "green", "out_of_band": "red",
                      "pending": "yellow"}.get(e.card_status, "dim")
        t.add_row(
            e.req_id, e.name, e.category,
            f"[{color}]{e.method}[/{color}]",
            ", ".join(e.gates) or "—",
            ", ".join(e.cards) or "—",
            f"[{card_color}]{e.card_status or '—'}[/{card_color}]",
            e.margin or "—",
        )
    console.print(t)
    console.print()

    for method, count in sorted(matrix.by_method.items()):
        color = METHOD_COLORS.get(method, "white")
        console.print(f"  [{color}]{method}[/{color}]: {count}")
    console.print()

    cov_color = "green" if matrix.coverage_pct == 100 else "yellow"
    console.print(
        f"[bold]coverage:[/bold] [{cov_color}]{matrix.coverage_pct:.0f}%[/{cov_color}] "
        f"({matrix.total - matrix.by_method.get('open', 0)}/{matrix.total} "
        f"requirements verified)"
    )


@app.command(name="verify-lock")
def verify_lock_cmd(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Verify that design.lock reproduces the same gates — deterministic reproducibility check."""
    from droneforge.verify.recompute import verify_lock

    cdb = _open_db(db)
    design = _load_design(project)
    with console.status("[bold]re-running gates from design.lock…[/bold]"):
        result = verify_lock(design, cdb, project_path=project)

    if as_json:
        print(json.dumps(result.model_dump(), indent=2))
        return

    if result.hash_match:
        console.print("[green]design hash matches lock[/green]")
    else:
        console.print("[red]design hash does NOT match lock[/red]")

    if result.gate_diffs:
        console.print(f"\n[red]{len(result.gate_diffs)} gate difference(s):[/red]")
        for d in result.gate_diffs:
            console.print(f"  [yellow]• {d}[/yellow]")
    elif result.ok:
        console.print("[green]all gates reproduce exactly — design is deterministic[/green]")

    for note in result.notes:
        console.print(f"  [dim]{note}[/dim]")

    if not result.ok:
        raise typer.Exit(1)


@app.command()
def sensitivity(
    project: Path,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Sensitivity analysis: how do outputs change when inputs are perturbed?"""
    from droneforge.compiler import compile_requirements
    from droneforge.search import run_search
    from droneforge.search.sensitivity import run_sensitivity

    cdb = _open_db(db)
    mission = _load_mission(project)
    reqs = compile_requirements(mission)

    with console.status("[bold]running baseline search…[/bold]"):
        res = run_search(cdb, mission, reqs)
    if res.detail is None:
        _fail("no feasible baseline — run df compile first to debug")

    with console.status("[bold]sweeping sensitivity axes…[/bold]"):
        sr = run_sensitivity(res.detail, mission, reqs, cdb)

    if as_json:
        out = []
        for axis in sr.axes:
            out.append({
                "name": axis.name, "unit": axis.unit, "nominal": axis.nominal,
                "deltas": axis.deltas,
                "endurance_min": axis.endurance_min,
                "hover_throttle": axis.hover_throttle,
                "thrust_ratio": axis.thrust_ratio,
                "mtow_kg": axis.mtow_kg,
            })
        print(json.dumps(out, indent=2, sort_keys=True))
        return

    for axis in sr.axes:
        console.print(f"\n[bold]{axis.name}[/bold] ({axis.unit}, nominal={axis.nominal:.3g})")
        t = Table()
        t.add_column("value")
        t.add_column("endurance", justify="right")
        t.add_column("throttle", justify="right")
        t.add_column("thrust ratio", justify="right")
        t.add_column("MTOW", justify="right")
        for i, delta in enumerate(axis.deltas):
            is_nom = abs(delta - axis.nominal) < 1e-6
            if axis.name in ("payload_mass_kg", "air_density_kg_m3"):
                val_str = f"{delta:.3g}"
            else:
                val_str = f"{delta:.2g}"
            e = axis.endurance_min[i]
            thr = axis.hover_throttle[i]
            rat = axis.thrust_ratio[i]
            mtow = axis.mtow_kg[i]
            marker = " ◄" if is_nom else ""
            e_color = "green" if e > 0 else "red"
            thr_color = "green" if thr < 0.55 else ("yellow" if thr < 0.65 else "red")
            t.add_row(
                f"{val_str}{marker}",
                f"[{e_color}]{e:.1f} min[/{e_color}]",
                f"[{thr_color}]{thr:.0%}[/{thr_color}]",
                f"{rat:.2f}",
                f"{mtow:.2f} kg",
            )
        console.print(t)


@app.command()
def scenarios(
    project: Path,
    names: str = typer.Option("", "--names", help="comma-separated scenario names (default: all)"),
    policy: str = typer.Option("max_endurance", "--policy"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Run the design under off-nominal conditions: hot-high, cold battery, max payload, etc."""
    from droneforge.search.scenarios import run_scenarios

    cdb = _open_db(db)
    mission = _load_mission(project)
    name_list = [n.strip() for n in names.split(",") if n.strip()] or None
    pick = None
    design_path = project / "design.json"
    if design_path.exists():
        prev = _load_design(project)
        pick = _candidate_key(prev)

    with console.status("[bold]running scenarios…[/bold]"):
        results = run_scenarios(cdb, mission, pick=pick, scenario_names=name_list, policy=policy)

    if as_json:
        out = []
        for sr in results:
            entry = {
                "name": sr.name, "description": sr.description,
                "feasible": sr.feasible, "total": sr.total,
            }
            if sr.winner:
                entry["winner"] = {
                    "key": sr.winner.key(),
                    "mtow_kg": sr.winner.mtow_kg,
                    "endurance_min": sr.winner.endurance_min,
                    "hover_throttle": sr.winner.hover_throttle,
                    "cost_usd": sr.winner.cost_usd,
                }
            else:
                entry["fail_reasons"] = sr.fail_reasons
            out.append(entry)
        print(json.dumps(out, indent=2, sort_keys=True))
        return

    console.print(f"[bold]scenario comparison[/bold] (policy: {policy})\n")
    t = Table()
    t.add_column("Scenario")
    t.add_column("Status")
    t.add_column("MTOW", justify="right")
    t.add_column("Endurance", justify="right")
    t.add_column("Throttle", justify="right")
    t.add_column("Cost", justify="right")
    t.add_column("Feasible", justify="right")

    for sr in results:
        if sr.winner:
            w = sr.winner
            t.add_row(
                f"[bold]{sr.name}[/bold]",
                "[green]PASS[/green]",
                f"{w.mtow_kg:.2f} kg",
                f"{w.endurance_min:.1f} min",
                f"{w.hover_throttle:.0%}",
                f"${w.cost_usd:,.0f}",
                f"{sr.feasible}/{sr.total}",
            )
        else:
            t.add_row(
                f"[bold]{sr.name}[/bold]",
                "[red]FAIL[/red]",
                "—", "—", "—", "—",
                f"0/{sr.total}",
            )
    console.print(t)

    fails = [sr for sr in results if not sr.winner]
    if fails:
        console.print()
        for sr in fails:
            console.print(f"[red]{sr.name}[/red]: {sr.description}")
            for reason in sr.fail_reasons[:3]:
                console.print(f"  [yellow]• {reason}[/yellow]")


@app.command(name="supply-chain")
def supply_chain(
    project: Path,
    policy: str = typer.Option("max_endurance", "--policy"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Supply chain risk: what happens if each component becomes unavailable?"""
    from droneforge.search.scenarios import run_supply_chain_check

    cdb = _open_db(db)
    design = _load_design(project)

    with console.status("[bold]checking supply chain…[/bold]"):
        results = run_supply_chain_check(cdb, design, policy=policy)

    if as_json:
        out = []
        for r in results:
            entry = {
                "role": r.role, "excluded": r.excluded_id,
                "feasible": r.feasible,
            }
            if r.feasible:
                entry["alternative"] = r.alternative_id
                entry["endurance_delta_min"] = r.endurance_delta_min
                entry["mass_delta_kg"] = r.mass_delta_kg
                entry["cost_delta_usd"] = r.cost_delta_usd
            else:
                entry["fail_reasons"] = r.fail_reasons
            out.append(entry)
        print(json.dumps(out, indent=2, sort_keys=True))
        return

    console.print(f"[bold]supply chain risk[/bold] (policy: {policy})\n")
    t = Table()
    t.add_column("Role")
    t.add_column("Component")
    t.add_column("Status")
    t.add_column("Alternative")
    t.add_column("Endurance Δ", justify="right")
    t.add_column("Mass Δ", justify="right")
    t.add_column("Cost Δ", justify="right")

    for r in results:
        if r.feasible:
            alt = r.alternative_id or "(same)"
            end_d = f"{r.endurance_delta_min:+.1f} min" if r.endurance_delta_min else "—"
            mass_d = f"{r.mass_delta_kg:+.2f} kg" if r.mass_delta_kg else "—"
            cost_d = f"${r.cost_delta_usd:+.0f}" if r.cost_delta_usd else "—"
            t.add_row(
                r.role, r.excluded_id,
                "[green]OK[/green]",
                alt, end_d, mass_d, cost_d,
            )
        else:
            t.add_row(
                r.role, r.excluded_id,
                "[red]SINGLE SOURCE[/red]",
                "—", "—", "—", "—",
            )
    console.print(t)

    singles = [r for r in results if not r.feasible]
    if singles:
        console.print()
        for r in singles:
            console.print(f"[red]{r.role}[/red]: {r.excluded_id} has no alternative")
            for reason in r.fail_reasons:
                console.print(f"  [yellow]• {reason}[/yellow]")


@app.command()
def rejected(
    project: Path,
    limit: int = typer.Option(20, "--limit", "-n", help="number of candidates to show"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
    db: str = typer.Option(None, "--db"),
):
    """Why rejected: actionable deltas for infeasible candidates."""
    from collections import Counter

    from droneforge.compiler import compile_requirements
    from droneforge.search import run_search
    from droneforge.search.engine import fix_deltas

    cdb = _open_db(db)
    mission = _load_mission(project)
    reqs = compile_requirements(mission)

    with console.status("[bold]enumerating candidates…[/bold]"):
        res = run_search(cdb, mission, reqs)

    failed = [c for c in res.candidates if not c.feasible and c.fail_reasons]

    blocker_counts = Counter(r for c in failed for r in c.fail_reasons)
    near_misses = sorted(
        [c for c in failed if len(c.fail_reasons) == 1],
        key=lambda c: c.endurance_min, reverse=True,
    )

    if as_json:
        print(json.dumps({
            "total": len(res.candidates),
            "feasible": len(res.candidates) - len(failed),
            "failed": len(failed),
            "blocker_summary": [
                {"reason": r, "count": n} for r, n in blocker_counts.most_common(15)
            ],
            "near_misses": [
                {"key": c.key(), "reasons": c.fail_reasons,
                 "fixes": fix_deltas(c, reqs),
                 "endurance_min": c.endurance_min, "mtow_kg": c.mtow_kg}
                for c in near_misses[:limit]
            ],
        }, indent=2, sort_keys=True))
        return

    console.print(f"[bold]{len(res.candidates)}[/bold] combos evaluated, "
                  f"[green]{len(res.candidates) - len(failed)}[/green] feasible, "
                  f"[red]{len(failed)}[/red] rejected\n")

    console.print("[bold]blocker summary[/bold] (most common reasons)")
    t = Table()
    t.add_column("Reason")
    t.add_column("Count", justify="right")
    t.add_column("%", justify="right")
    for reason, count in blocker_counts.most_common(15):
        pct = count / len(failed) * 100 if failed else 0
        t.add_row(reason, str(count), f"{pct:.0f}%")
    console.print(t)

    if near_misses:
        console.print("\n[bold]near misses[/bold] (failed on exactly 1 constraint)")
        t = Table()
        t.add_column("Candidate")
        t.add_column("Blocker")
        t.add_column("Fix")
        t.add_column("Endurance", justify="right")
        t.add_column("MTOW", justify="right")
        for c in near_misses[:limit]:
            fixes = fix_deltas(c, reqs)
            t.add_row(
                c.key(), c.fail_reasons[0],
                fixes[0] if fixes else "—",
                f"{c.endurance_min:.1f} min" if c.endurance_min > 0 else "—",
                f"{c.mtow_kg:.2f} kg",
            )
        console.print(t)
    else:
        console.print("\n[dim]no near-misses (all failures have multiple blockers)[/dim]")


@app.command()
def charts(
    project: Path,
    policy: str = typer.Option("max_endurance", "--policy"),
    db: str = typer.Option(None, "--db"),
):
    """Generate trade study SVG charts (Pareto, sensitivity, scenarios)."""
    from droneforge.artifacts.charts import build_trade_charts
    from droneforge.compiler import compile_requirements
    from droneforge.search import run_search
    from droneforge.search.scenarios import run_scenarios
    from droneforge.search.sensitivity import run_sensitivity

    cdb = _open_db(db)
    mission = _load_mission(project)
    reqs = compile_requirements(mission)

    with console.status("[bold]running search…[/bold]"):
        res = run_search(cdb, mission, reqs, policy=policy)
    if res.detail is None:
        _fail("no feasible candidate — run df compile first to debug")

    design = _load_design(project)

    with console.status("[bold]running sensitivity analysis…[/bold]"):
        sr = run_sensitivity(res.detail, mission, reqs, cdb)

    with console.status("[bold]running scenarios…[/bold]"):
        scenarios = run_scenarios(cdb, mission, policy=policy)

    out = project / "out"
    files = build_trade_charts(res, sr, scenarios, design, out, db=cdb)
    console.print(f"[green]{len(files)} charts[/green] -> {out}/report/charts/")
    for f in files:
        console.print(f"  {f.relative_to(project)}")


@app.command()
def package(
    project: Path,
    verify_zip: Path = typer.Option(
        None, "--verify", help="verify an existing release ZIP instead of building one",
    ),
    output: Path = typer.Option(None, "--output", "-o", help="output ZIP path"),
):
    """Build a release ZIP (all artifacts + manifest) or verify an existing one."""
    if verify_zip is not None:
        from droneforge.artifacts.release import verify_release_zip

        issues = verify_release_zip(verify_zip)
        if issues:
            for i in issues:
                console.print(f"  [red]✗[/red] {i}")
            _fail(f"{len(issues)} integrity issue(s)")
        console.print(f"[green]release ZIP verified[/green] — all {verify_zip.stat().st_size // 1024} KB intact")
        return

    from droneforge.artifacts.release import build_release_zip

    try:
        with console.status("[bold]packaging release…[/bold]"):
            zip_path = build_release_zip(project, out_zip=output)
    except FileNotFoundError as e:
        _fail(str(e))
    size_kb = zip_path.stat().st_size / 1024
    console.print(
        f"[green]release package[/green] -> {zip_path} ({size_kb:.0f} KB)"
    )


@app.command()
def fleet(
    projects: list[Path] = typer.Argument(..., help="project directories to scan for testlog.json"),
    db: str = typer.Option(None, "--db", help="component DB path (default ./droneforge.db)"),
    min_vehicles: int = typer.Option(3, "--min-vehicles", help="minimum distinct vehicles for P3 upgrade"),
    max_cv: float = typer.Option(0.10, "--max-cv", help="maximum coefficient of variation for P3 upgrade"),
    dry_run: bool = typer.Option(False, "--dry-run", help="show what would upgrade without changing the DB"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Fleet-level P3 aggregation: correlate measurements across vehicles."""
    from droneforge.db.fleet import (
        collect_fleet_data,
        fleet_statistics,
        upgrade_to_p3,
    )

    cdb = _open_db(db)

    # Validate project directories
    for p in projects:
        if not p.is_dir():
            _fail(f"{p} is not a directory")

    records = collect_fleet_data(projects, cdb)
    if not records:
        if as_json:
            print(json.dumps({"records": 0, "stats": [], "upgrades": []}, indent=2))
        else:
            console.print("[dim]no fleet data found — ensure projects have testlog.json with correlation records[/dim]")
        return

    stats = fleet_statistics(records)
    results = upgrade_to_p3(cdb, stats, min_vehicles=min_vehicles,
                            max_cv=max_cv, dry_run=dry_run)

    if as_json:
        print(json.dumps({
            "records": len(records),
            "stats": [
                {
                    "component_id": s.component_id, "param": s.param,
                    "n_vehicles": s.n_vehicles, "n_measurements": s.n_measurements,
                    "mean": s.mean, "std": s.std, "unit": s.unit,
                    "confidence_pct": round(s.confidence_pct, 2),
                }
                for s in stats
            ],
            "upgrades": results,
        }, indent=2, sort_keys=True))
        return

    if dry_run:
        console.print("[yellow]DRY RUN — no DB changes[/yellow]\n")

    console.print(f"[bold]fleet data:[/bold] {len(records)} measurements from "
                  f"{len(set(r.vehicle_id for r in records))} vehicle(s)\n")

    t = Table(title=f"Fleet P3 aggregation ({len(stats)} parameter groups)")
    t.add_column("Component")
    t.add_column("Parameter")
    t.add_column("Vehicles", justify="right")
    t.add_column("Measurements", justify="right")
    t.add_column("Mean", justify="right")
    t.add_column("Std", justify="right")
    t.add_column("CV%", justify="right")
    t.add_column("Status")
    for r in results:
        cv_pct = r["cv"] * 100
        status = r["status"]
        reason = r["reason"]
        if status == "UPGRADE":
            status_str = "[green]UPGRADE[/green]"
        else:
            status_str = f"[yellow]SKIP[/yellow] {reason}"
        t.add_row(
            r["component_id"], r["param"],
            str(r["n_vehicles"]), str(r["n_measurements"]),
            f"{r['mean']:.4g}", f"{r['std']:.4g}",
            f"{cv_pct:.1f}%",
            status_str,
        )
    console.print(t)

    upgraded = [r for r in results if r["status"] == "UPGRADE"]
    skipped = [r for r in results if r["status"] == "SKIP"]
    if upgraded:
        action = "would upgrade" if dry_run else "upgraded"
        console.print(f"\n[green]{len(upgraded)} parameter(s) {action} to P3[/green]")
    if skipped:
        console.print(f"[yellow]{len(skipped)} parameter(s) skipped[/yellow]")


@ai_app.command("audit")
def ai_audit(
    log_path: str = typer.Option("ai_audit.jsonl", "--log", help="path to AI audit JSONL"),
    prompt: str = typer.Option(None, "--prompt", help="filter by prompt name"),
    summary: bool = typer.Option(False, "--summary", help="show aggregate stats"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Show AI operation audit log — recent LLM calls, timing, and errors."""
    from droneforge.ai.audit import AIAuditLog

    audit_log = AIAuditLog(Path(log_path))

    if summary:
        s = audit_log.summary()
        if as_json:
            print(json.dumps(s, indent=2, sort_keys=True))
            return
        if s["total"] == 0:
            console.print("[dim]no AI operations recorded yet[/dim]")
            return
        console.print(f"[bold]AI operations summary[/bold]  ({s['total']} total)")
        if s["avg_duration_ms"] is not None:
            console.print(f"  avg duration: {s['avg_duration_ms']} ms")
        t = Table(title="by prompt")
        t.add_column("Prompt")
        t.add_column("Count", justify="right")
        for name, count in sorted(s["by_prompt"].items()):
            t.add_row(name, str(count))
        console.print(t)
        t = Table(title="by status")
        t.add_column("Status")
        t.add_column("Count", justify="right")
        for status, count in sorted(s["by_status"].items()):
            color = "green" if status == "success" else "red"
            t.add_row(f"[{color}]{status}[/{color}]", str(count))
        console.print(t)
        return

    ops = audit_log.operations(prompt_name=prompt)
    if as_json:
        from dataclasses import asdict as _asdict
        print(json.dumps([_asdict(o) for o in ops], indent=2, sort_keys=True))
        return

    if not ops:
        console.print("[dim]no AI operations recorded yet[/dim]")
        return

    t = Table(title=f"AI operations ({len(ops)})")
    t.add_column("Time")
    t.add_column("Prompt")
    t.add_column("Ver", justify="right")
    t.add_column("Model")
    t.add_column("Status")
    t.add_column("Duration", justify="right")
    t.add_column("Tokens (in/out)", justify="right")
    for o in ops:
        color = "green" if o.status == "success" else "red"
        dur = f"{o.duration_ms} ms" if o.duration_ms is not None else "-"
        tokens = (
            f"{o.input_tokens}/{o.output_tokens}"
            if o.input_tokens is not None else "-"
        )
        t.add_row(
            o.timestamp_utc[:19],
            o.prompt_id,
            str(o.prompt_version),
            o.model_id or "-",
            f"[{color}]{o.status}[/{color}]",
            dur,
            tokens,
        )
    console.print(t)


@app.command(name="log-check")
def log_check(
    log_path: Path = typer.Argument(..., help="path to ArduPilot .bin log file"),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Analyze a flight log for vibration, GPS quality, motor balance, and failsafe events."""
    from droneforge.verify.log_checks import analyze_log

    report = analyze_log(log_path)
    if as_json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
        return

    t = Table(title=f"Log health checks — {report.source}")
    t.add_column("Check")
    t.add_column("Status")
    t.add_column("Measured")
    t.add_column("Threshold")
    t.add_column("Detail")
    for c in report.checks:
        color = "green" if c.passed else "red"
        status = f"[{color}]{'PASS' if c.passed else 'FAIL'}[/{color}]"
        t.add_row(
            c.name, status,
            str(c.measured) if c.measured is not None else "-",
            str(c.threshold) if c.threshold is not None else "-",
            c.detail,
        )
    console.print(t)

    failed = report.failed
    if failed:
        console.print(f"\n[red]{len(failed)} check(s) failed[/red]")
    else:
        console.print("\n[green]all checks passed[/green]")


@app.command(name="sitl-report")
def sitl_report_cmd(
    project: Path,
    db: str = typer.Option(None, "--db"),
):
    """Generate a standalone SITL scenario report from gate results."""
    from droneforge.artifacts.sitl_report import build_sitl_report
    from droneforge.verify.gates import GateReport

    design = _load_design(project)
    gpath = project / "gates.json"
    if not gpath.exists():
        _fail("run `df gate` first — no gates.json found")
    gate_report = GateReport.model_validate_json(gpath.read_text())

    out_dir = project / "artifacts"
    paths = build_sitl_report(design, gate_report, out_dir)
    if not paths:
        console.print("[yellow]no G8 SITL results in gate report[/yellow]")
        return
    for p in paths:
        console.print(f"  [green]{p}[/green]")


@ai_app.command("eval")
def ai_eval_cmd(
    eval_set: str = typer.Option(
        "", "--eval-set", help="path to eval set JSON (empty = builtin)",
    ),
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Run AI extraction accuracy evaluation against ground-truth data."""
    from droneforge.ai.eval import (
        BUILTIN_EVAL_SET,
        eval_summary,
        load_eval_set,
        run_eval,
    )

    if eval_set:
        cases = load_eval_set(eval_set)
    else:
        cases = BUILTIN_EVAL_SET

    # With no extracted data, report the baseline (all missing)
    extracted: dict[str, dict] = {}
    results = run_eval(cases, extracted)
    summary = eval_summary(results)

    if as_json:
        print(json.dumps(summary, indent=2, sort_keys=True))
        return

    console.print(f"[bold]AI extraction eval[/bold]  ({summary['n_cases']} cases)")
    console.print(f"  fields: {summary['total_fields']}")
    console.print(f"  exact match rate: {summary['exact_rate']:.1%}")
    console.print(f"  within-tolerance rate: {summary['tolerance_rate']:.1%}")
    console.print(f"  missing: {summary['missing']}")
    console.print(f"  wrong: {summary['wrong']}")

    t = Table(title="Per-case results")
    t.add_column("Component")
    t.add_column("Kind")
    t.add_column("Fields", justify="right")
    t.add_column("Exact", justify="right")
    t.add_column("Tolerance", justify="right")
    t.add_column("Missing", justify="right")
    t.add_column("Accuracy", justify="right")
    for r in summary["per_case"]:
        t.add_row(
            r["component_id"], r["kind"],
            str(r["total"]), str(r["exact"]),
            str(r["within_tolerance"]), str(r["missing"]),
            f"{r['accuracy']:.1%}",
        )
    console.print(t)


def main():
    app()


if __name__ == "__main__":
    main()
