# DRONEFORGE

**A drone design compiler: mission in, buildable project out.**

Implements `docs/DRONEFORGE_Architecture_Spec.md` (Rev A): translate a mission
into typed requirements, select COTS components against them, synthesize
airframe layout and electrical harness, verify with deterministic physics
(gates G1–G8), and emit the complete build package — BOM, print/cut package,
harness sheets, IKEA-style assembly guide, ArduPilot config, test cards with
pre-filled predictions, and a design report. Bench results flow back in and
upgrade component provenance (P0 → P2), closing the build-test-fix-test loop.

```
mission.yaml ─▶ L2 requirements ─▶ L3 search/sizing ─▶ L4 geometry ─▶ L6 gates ─▶ L7 artifacts
                     ▲                    │ L5 electrical      │           │ fail: named deltas
                     └────────────────────┴───────  L8 ingest ◀┴─ build / bench / fly
```

## Quickstart

```bash
uv sync                              # Python 3.12 env, all core deps
uv run pytest                        # 39 tests incl. golden anchors (~2 s)

uv run df compile projects/geomag-survey     # requirements → Pareto → design.json + lock
uv run df gate    projects/geomag-survey     # G1–G8; FAIL blocks artifacts
uv run df artifacts projects/geomag-survey   # 17-file build package → out/
uv run df artifacts projects/geomag-survey --verify   # byte-identical regen check

open projects/geomag-survey/out/report/design_report.html
open projects/geomag-survey/out/assembly/guide.html
```

Start your own vehicle: `uv run df new projects/my-bird`, edit `mission.yaml`,
compile. If nothing is feasible, compile prints the blocking constraints by
count; gate failures print actionable deltas (that is the L6→L3 loop).

## Demo projects

| Project | Demonstrates | Result with the seed DB |
|---|---|---|
| `projects/geomag-survey` | Towed magnetometer at 4500 m, `magnetic_clean`, 50 % throttle cap (the GEOMAG/GeoMag pattern from `docs/`) | 12S hexa, 28″ props, 22 Ah — 13.65 kg, ~23 min, all gates pass, G6 carries the mandatory rig-test open item |
| `projects/powerline-inspection` | The spec §4.3 example (targets tuned to what the catalog honestly closes; set endurance 45 min to watch G2 fail with deltas) | 12S hexa, ~8.6 kg, ~39 min |
| `projects/fpv-scout` | `printed-quad-mini` FDM template, arm-resonance frequency hook | 5″ quad, 6S, all gates pass |

## What the framework guarantees

- **Units or it doesn't compile.** Every physical quantity is a pint Quantity;
  kernel signatures declare units (`Q["kg"]`) and the `@unit_checked` wrapper
  converts and rejects bare floats. Schemas use `PQ["g"]` (ProvQ = value +
  unit + provenance + source).
- **AI proposes, physics disposes.** The `ai/` sidecar can extract datasheets
  into a review queue (`df db review` / `df db approve`) and draft prose; it
  cannot insert into the DB or touch an artifact. Artifact generators read
  only the design object.
- **Provenance on every number.** P0 datasheet → P1 vendor bench → P2 our
  bench → P3 fleet. Gates report the weakest provenance they consumed; the
  design report lists every P0 hotspot as "bench this first".
- **Determinism.** `design.lock` pins mission hash, DB snapshot, template
  version, generator version. `df artifacts --verify` regenerates the package
  and byte-compares (no timestamps except the lock's own).
- **Golden anchors.** The kernel suite reproduces the GeoMag sizing
  calculator (4500 m: ρ 0.7768, 875.7 W ideal, 1585 W electrical, 22.90 min)
  to <0.1 % and the GEOMAG-H6 power budget (~1230 W hover, ~28 A, ~28 min)
  to <2 % — see `tests/test_kernels_golden.py`.

## Gates (Appendix A of the spec)

| Gate | Checks | Kernel |
|---|---|---|
| G1 | Ledger closes ±2 %, CG ≤5 mm, inertia sanity | massprops |
| G2 | Hover throttle (thrust fraction) ≤ cap, thrust ratio, motor-out, endurance | rotor+powertrain+battery+endurance |
| G3 | Hot-day steady temps (ESC/motor); adiabatic mission rise (battery) | thermal |
| G4 | Boom/arm f1 clears 1P dwell and blade-pass ±15 %; emits notch plan | frequency+structure |
| G5 | ESC ×1.3 rating, harness ΔV ≤2 %, sag floor, C-rate | electrical rules + battery ECM |
| G6 | Loop-area ledger ×1.5 vs budget; twist policy; motor dipoles hard-checked at P1+, open-item at P0 | magnetics |
| G7 | Template DFM rules, part availability | template rulesets |
| G8 | ArduPilot SITL flies the generated params (takeoff–hold–RTL); SKIP with instructions if SITL absent | verify/sitl.py |

Project conventions inherited from the docs: **"hover throttle" is thrust
fraction vs max thrust** (H6: 2.25/6.5 kg ≈ 35 %), and the rev-based prop
coefficient identity is `FM = C_T^1.5 / (√(π/2)·C_P)` (the √2 form in the
powertrain doc belongs to disc-based coefficients — see `kernels/rotor.py`).

## Layer map (spec §7)

```
droneforge/
├── core/        L0 schemas: units, ProvQ, components, mission, requirements, design, hash
├── db/          L0 SQLite store + seed catalog (40 parts from the GEOMAG volumes)
├── kernels/     L1 atmosphere rotor powertrain battery structure frequency
│                   thermal magnetics massprops endurance — pure, unit-checked
├── compiler/    L2 mission.yaml → typed requirement set with derivations
├── search/      L3 filter → enumerate → chain-solve → Pareto; avionics kits
├── geometry/    L4 template API, preview mesh/STL writer
├── templates/   L4 printed-quad-mini, tube-hexa-heavy (slots, DFM, assembly graph, physics hooks)
├── electrical/  L5 netlist, AWG/connector rules (Table 8.1), WireViz YAML, loop ledger
├── verify/      L6 gates G1–G8 + SITL harness
├── artifacts/   L7 BOM · prints · harness · guide · params · test cards · report
├── ingest/      L8 thrust-stand CSV → correlation vs cards → P2 upgrades
├── ai/          sidecar: extractor→review queue, interviewer, copilot seams
└── cli/         df new/compile/gate/artifacts/ingest/db/doctor
```

## Extending

- **Parts:** append to `droneforge/db/seed/*.json` (delete `droneforge.db` to
  reseed), or push a candidate through the review path:
  `ai.queue_candidate(db, data)` → `df db review` → `df db approve <id> --by you`.
- **Bench data:** `df ingest thrust run.csv --component <motor-id> --prop <designation>
  --project <dir>` correlates against the project's B1 card, stores the
  measurement, and upgrades the thrust table to P2. Out-of-band deltas tell
  you to re-compile.
- **Templates:** subclass `geometry.api.AirframeTemplate` (parameter schema,
  slots, DFM rules, assembly graph, physics hooks), register in
  `templates/__init__.py`. The two shipped templates are the reference.

## Honest scope (v0.1 vs the roadmap)

- Geometry is **layout-fidelity**: exact cut lists, placements, preview STL,
  frame-part sheets. Print-grade per-part STL/3MF/STEP + DXF is milestone M2
  (build123d behind the same template API; `uv sync --extra cad`).
- G8 needs an `arducopter` SITL binary on PATH plus `uv sync --extra sitl`;
  otherwise it reports SKIP loudly. Wind/failsafe injection scripting is M3.
- OpenMDAO continuous tuning is not wired yet — v1 tunes boom/tube/arm by
  deterministic rules through the template hooks (enumeration covers the
  discrete space, per spec §4.4).
- The AI sidecar ships interfaces + the review-queue mechanism; wire any LLM
  via `ai.client.LLMClient` (no vendor SDK in the engine).
- Templates cover ≤2 kg (printed mini) and 5–25 kg (tube hexa); the 2–5 kg
  mid class needs a third template (that's the M5 third-party-template gate).
- Seed-DB electrical parameters marked "estimate" in their source are P0
  class priors — the report's provenance audit and the test cards exist
  precisely to burn those down.

External tools (invoked, never linked): WireViz renders
`out/harness/wireviz.yaml` (`pipx install wireviz`); ArduPilot SITL for G8.
Run `uv run df doctor` to see what's available.
