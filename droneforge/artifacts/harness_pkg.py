"""Harness package: WireViz YAML, cut/crimp list, connector map, loop ledger (§4.6)."""

from __future__ import annotations

from pathlib import Path

import yaml

from droneforge.artifacts.common import write_csv, write_text
from droneforge.core.design import Design
from droneforge.electrical import synthesize_harness


def build_harness(design: Design, db, out_dir: Path) -> list[Path]:
    harness, _ = synthesize_harness(design, db)
    hd = out_dir / "harness"

    # --- WireViz YAML (invoked externally: `wireviz wireviz.yaml`) ------------
    connectors: dict = {}
    cables: dict = {}
    connections: list = []
    for n in harness.nets:
        for node in (n.from_node, n.to_node):
            key = node.replace("/", "-")
            connectors.setdefault(key, {"type": n.connector, "pincount": max(n.conductors, 2)})
        cable_key = f"W-{n.name}"
        cables[cable_key] = {
            "gauge": f"{n.awg} AWG",
            "length": round(n.length_m, 3),
            "wirecount": n.conductors,
            "shield": False,
            "notes": (f"twisted, {n.notes}" if n.twisted else n.notes) or None,
        }
        connections.append([
            {n.from_node.replace("/", "-"): list(range(1, n.conductors + 1))},
            {cable_key: list(range(1, n.conductors + 1))},
            {n.to_node.replace("/", "-"): list(range(1, n.conductors + 1))},
        ])
    wv = {"connectors": connectors, "cables": cables, "connections": connections}
    wv_path = hd / "wireviz.yaml"
    write_text(wv_path, yaml.safe_dump(wv, sort_keys=True, default_flow_style=False))

    # --- cut & crimp list -------------------------------------------------------
    cc_path = hd / "cutcrimp.csv"
    write_csv(
        cc_path,
        ["net", "awg", "conductors", "cut_length_mm", "connector", "twist"],
        [[r["net"], r["awg"], r["conductors"], r["cut_length_mm"], r["connector"],
          r["twist"]] for r in harness.cut_list()],
    )

    # --- connector map ------------------------------------------------------------
    cm_path = hd / "connectors.csv"
    write_csv(
        cm_path,
        ["net", "from", "to", "connector", "sustained_a", "peak_a", "dv_v",
         "inspect_at_matings"],
        [[n.name, n.from_node, n.to_node, n.connector,
          f"{n.current_sustained_a:.1f}", f"{n.current_peak_a:.1f}",
          f"{n.dv_v:.3f}", 100] for n in harness.nets],
    )

    # --- loop-area ledger ("where R11 is won or lost") -----------------------------
    ll_path = hd / "loop_ledger.csv"
    rows = [[n.name, f"{n.current_sustained_a:.2f}", n.separation_mm,
             round(n.length_m * 1000, 0), "yes" if n.twisted else "NO",
             f"{n.loop_moment_am2 * 1000:.3f}"] for n in harness.nets]
    rows.append(["TOTAL", "", "", "", "", f"{harness.loop_total_am2 * 1000:.3f}"])
    if harness.b_at_sensor_nt is not None:
        rows.append(["|B| at sensor (worst-case axial)", "", "", "", "",
                     f"{harness.b_at_sensor_nt:.4f} nT"])
    write_csv(
        ll_path,
        ["net", "current_a", "separation_mm", "length_mm", "twisted",
         "residual_moment_mAm2"],
        rows,
    )

    # --- continuity checklist ---------------------------------------------------
    cont_path = hd / "continuity_checklist.csv"
    checklist = harness.continuity_checklist()
    write_csv(
        cont_path,
        ["seq", "test", "net", "from", "to", "connector", "awg",
         "conductors", "expect", "tool"],
        [[c["seq"], c["test"], c["net"], c["from"], c["to"], c["connector"],
          c["awg"], c["conductors"], c["expect"], c["tool"]] for c in checklist],
    )

    # --- power-up sequence ------------------------------------------------------
    pu_path = hd / "powerup_sequence.csv"
    powerup = harness.powerup_sequence()
    write_csv(
        pu_path,
        ["seq", "action", "verify", "measure", "expect"],
        [[s["seq"], s["action"], s["verify"], s["measure"], s["expect"]]
         for s in powerup],
    )

    # --- connector derating summary ---------------------------------------------
    dr_path = hd / "derating.csv"
    write_csv(
        dr_path,
        ["net", "connector", "peak_a", "rating_a", "utilisation", "status"],
        [[d.net_name, d.connector, f"{d.peak_a:.1f}", f"{d.rating_a:.0f}",
          f"{d.utilisation:.0%}", "OK" if d.ok else "OVER-DERATED"]
         for d in harness.derating],
    )

    # --- fuse recommendations ---------------------------------------------------
    fuse_path = hd / "fuse_recommendations.csv"
    write_csv(
        fuse_path,
        ["net", "fuse_rating_a", "blow_class", "notes"],
        [[name, f.rating_a, f.blow_class, f.notes]
         for name, f in harness.fuse_recs],
    )

    return [wv_path, cc_path, cm_path, ll_path, cont_path, pu_path, dr_path,
            fuse_path]
