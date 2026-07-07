"""`df status` — one screen that answers "where is this vehicle?" (§4.9).

collect_status() builds a plain JSON-able dict (the --json contract);
render_status() draws it with rich. Pipeline freshness runs on the hash
chain (mission hash -> lock, design hash -> gates -> manifest, DB snapshot
-> lock), the campaign section folds the testlog into the vehicle state
machine, and `next` is always the one command that moves the project
forward.
"""

from __future__ import annotations

import json
from pathlib import Path

from rich.table import Table

from droneforge.core.hashing import content_hash
from droneforge.core.testlog import TestLog, vehicle_state


def _load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text())


def collect_status(project: Path, db) -> dict:
    from pydantic import ValidationError

    from droneforge.artifacts.cards import card_command
    from droneforge.core.design import Design, DesignLock
    from droneforge.core.mission import MissionSpec
    from droneforge.verify import GateReport
    from droneforge.verify.recompute import audit_provenance

    st: dict = {"project": str(project), "pipeline": [], "next": None}

    def stage(name: str, state: str, detail: str = "") -> None:
        st["pipeline"].append({"stage": name, "state": state, "detail": detail})

    def first_next(cmd: str) -> None:
        if st["next"] is None:
            st["next"] = cmd

    # -- mission ---------------------------------------------------------
    mission = None
    mpath = project / "mission.yaml"
    if not mpath.exists():
        stage("mission", "missing", "no mission.yaml")
        first_next(f"df new {project}  (or write mission.yaml)")
    else:
        try:
            mission = MissionSpec.from_yaml(mpath)
            stage("mission", "ok", mission.mission)
        except (ValidationError, Exception) as e:  # yaml errors vary by type
            stage("mission", "invalid", str(e).splitlines()[0][:80])
            first_next("fix mission.yaml")

    # -- design + lock ----------------------------------------------------
    design = None
    lock = None
    dpath, lpath = project / "design.json", project / "design.lock"
    if dpath.exists():
        try:
            design = Design.model_validate_json(dpath.read_text())
        except ValidationError:
            stage("design", "invalid", "schema mismatch — re-run df compile")
            first_next(f"df compile {project}")
    if lpath.exists():
        lock = DesignLock.model_validate_json(lpath.read_text())
    if design is not None:
        d_hash = design.design_hash()
        st["design_hash"] = d_hash
        edited = (
            mission is not None and lock is not None
            and content_hash(mission.model_dump(mode="json")) != lock.mission_hash
        )
        if edited:
            stage("design", "stale", "mission.yaml edited since compile")
            first_next(f"df compile {project}")
        else:
            stage("design", "ok", f"{design.template} · {d_hash[:23]}…")
    elif dpath.exists() is False:
        stage("design", "missing", "not compiled")
        if mission is not None:
            first_next(f"df compile {project}")

    # -- DB drift ----------------------------------------------------------
    if lock is not None:
        drifted = lock.db_snapshot != db.snapshot_hash()
        st["db_drift"] = drifted
        if drifted:
            stage("db", "drifted", "bench upgrades since compile")
            # not first_next: regate ranks below fixing stale gates
        else:
            stage("db", "ok", "matches the lock snapshot")

    # -- gates --------------------------------------------------------------
    gates = None
    gpath = project / "gates.json"
    if design is not None:
        if gpath.exists():
            gates = GateReport.model_validate_json(gpath.read_text())
            fresh = gates.design_hash == design.design_hash()
            counts = {
                s: sum(1 for g in gates.results if g.status == s)
                for s in ("PASS", "FAIL", "SKIP")
            }
            st["gates"] = {**{k.lower(): v for k, v in counts.items()},
                           "fresh": fresh}
            if not fresh:
                stage("gates", "stale", "design changed — re-run df gate")
                first_next(f"df gate {project}")
                gates = None
            elif counts["FAIL"]:
                stage("gates", "fail", f"{counts['FAIL']} gate(s) FAIL")
                first_next(f"df gate {project}  (see deltas, then df compile)")
            else:
                floors = {g.provenance_floor for g in gates.results}
                stage("gates", "ok",
                      f"{counts['PASS']} PASS, {counts['SKIP']} SKIP · "
                      f"floors {', '.join(sorted(floors))}")
        else:
            stage("gates", "missing", "not gated")
            first_next(f"df gate {project}")
        # margins computed against an older DB (bench upgrades since) -> regate
        if (gates is not None and gates.db_snapshot
                and gates.db_snapshot != db.snapshot_hash()):
            first_next(f"df regate {project}")

    # -- artifacts -----------------------------------------------------------
    manifest = _load_json(project / "out" / "MANIFEST.json")
    if design is not None:
        if manifest is None:
            stage("artifacts", "missing", "no build package")
            if gates is not None and gates.ok:
                first_next(f"df artifacts {project}")
        elif manifest.get("design_hash") != design.design_hash():
            stage("artifacts", "stale", "package predates this design")
            first_next(f"df artifacts {project}")
        else:
            n = len(manifest.get("files", manifest.get("sha256", {})))
            stage("artifacts", "ok", f"{n} files in out/")

    # -- provenance burn-down -------------------------------------------------
    if design is not None:
        audit = audit_provenance(design, db)
        p0 = [e for e in audit if e["provenance"] == "P0"]
        st["provenance"] = {
            "p0": len(p0), "total": len(audit),
            "hotspots": [f"{e['component']}.{e['param']}" for e in p0],
        }

    # -- test campaign ----------------------------------------------------------
    cards_doc = _load_json(project / "out" / "test_cards" / "cards.json")
    if design is not None and cards_doc is not None:
        log = TestLog.load(project)
        latest = log.latest(design.design_hash())
        card_rows = []
        gates_ok = gates is not None and gates.ok
        for c in cards_doc.get("cards", []):
            e = latest.get(c["id"])
            verdict = e.verdict if e else "pending"
            card_rows.append({
                "id": c["id"], "title": c["title"], "rig": c["rig"],
                "verdict": verdict,
            })
            if verdict != "pass":
                first_next(card_command(c, design, db, str(project)))
        st["cards"] = card_rows
        st["vehicle_state"] = vehicle_state(
            [c["id"] for c in cards_doc.get("cards", [])], latest, gates_ok,
        )

    if st["next"] is None:
        st["next"] = ("released — every card is in band; fly the mission "
                      "and keep logs coming (df ingest flight)")
    return st


_STATE_COLOR = {
    "ok": "green", "missing": "red", "invalid": "red", "stale": "yellow",
    "fail": "red", "drifted": "yellow",
}
_VERDICT_COLOR = {"pass": "green", "out_of_band": "red", "pending": "yellow"}


def render_status(st: dict, console) -> None:
    t = Table(title=f"status — {st['project']}")
    for col in ("stage", "state", "detail"):
        t.add_column(col)
    for row in st["pipeline"]:
        color = _STATE_COLOR.get(row["state"], "white")
        t.add_row(row["stage"], f"[{color}]{row['state']}[/{color}]",
                  row["detail"])
    console.print(t)

    if "provenance" in st:
        p = st["provenance"]
        if p["p0"]:
            console.print(
                f"provenance: [yellow]{p['p0']} of {p['total']}[/yellow] chain "
                f"params still P0 — bench them (cards B1/B2):"
            )
            for h in p["hotspots"][:8]:
                console.print(f"  [yellow]{h}[/yellow]")
            if len(p["hotspots"]) > 8:
                console.print(f"  … {len(p['hotspots']) - 8} more")
        else:
            console.print(
                f"provenance: [green]all {p['total']} chain params benched "
                f"(P2+)[/green]"
            )

    if "cards" in st:
        t = Table(title="test campaign")
        for col in ("card", "rig", "verdict"):
            t.add_column(col)
        for c in st["cards"]:
            color = _VERDICT_COLOR.get(c["verdict"], "white")
            t.add_row(f"{c['id']} {c['title']}", c["rig"],
                      f"[{color}]{c['verdict']}[/{color}]")
        console.print(t)

    if "vehicle_state" in st:
        state = st["vehicle_state"]
        color = "green" if state == "released" else "cyan"
        console.print(f"vehicle state: [{color} bold]{state}[/{color} bold]")
    console.print(f"next: [bold]{st['next']}[/bold]")
