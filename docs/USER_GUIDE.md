# DRONEFORGE user guide — mission to released vehicle

This walks the full loop on a real example (the geomag survey vehicle):
write a mission, compile a design, gate it, build from the package, bench
what the report tells you to bench, feed the results back, and watch the
vehicle earn `released`. Every number below reproduces on the seed DB.

```
mission.yaml ─▶ compile ─▶ gate ─▶ artifacts ─▶ build ─▶ bench/fly ─▶ ingest ─▶ regate
     ▲                                                                        │
     └───────────────── deltas / drift come back as named actions ◀───────────┘
```

`df status <project>` at any point tells you exactly where you are and what
the next command is.

## 0. Install

```bash
uv sync                 # engine + CLI
uv sync --extra sitl    # + pymavlink: gate G8 virtual flight, .bin log ingest
uv run df doctor        # what's available (SITL binary, wireviz, cad extra)
```

## 1. Mission in

```bash
uv run df new projects/my-bird
$EDITOR projects/my-bird/mission.yaml
```

The mission spec is the only hand-authored input. The geomag example
(`projects/geomag-survey/mission.yaml`): 2 kg towed magnetometer at 4 m
standoff, 20 min at 4500 m AMSL, `magnetic_clean: true` with a 0.5 nT
budget, hover throttle capped at 50 %. Units are explicit strings
(`mass: 2.0 kg`, `wind: 10 m/s`); temperature ranges are bare °C
(`temp: [-15, 35]`).

## 2. Compile

```bash
uv run df compile projects/geomag-survey --keep-selections
```

Mission → 40 typed requirements → enumerate the catalog (113 combos here) →
chain-solve each through battery→ESC→motor→prop physics → Pareto. This guide
follows the build pinned in the project: `tube-hexa-heavy / 6 rotors /
MN705S-KV125 / MF2811 28″ / 12S 22 Ah` — 13.65 kg MTOW, 23.1 min survey
endurance, $5.8k. It won when the catalog was smaller; without
`--keep-selections` today's catalog picks U10II-KV100 with 32″ props
(14.98 kg, 25.1 min, $6.7k). `design.json` holds the full solved design (four
operating points, 35-row mass ledger, harness summary); `design.lock` pins its
identity and how the candidate was chosen, and `df verify` replays that choice.

No feasible candidate? You get the blocking constraints by count — relax
the mission or grow the DB. Re-compiling after bench work warns if the new
pick would orphan measured hardware; `--keep-selections` pins the build
you already own.

## 3. Gate

```bash
uv run df gate projects/geomag-survey
```

G1 mass/CG · G2 power/endurance · G3 thermal · G4 frequency placement ·
G5 electrical · G6 harness/magnetics · G7 DFM · G8 SITL virtual flight.
Each gate prints margins, its provenance floor (P0 = everything is still
datasheet claims), and — on FAIL — named deltas that go back to the
mission or the search. A failing design cannot emit artifacts. G8 SKIPs
loudly unless an `arducopter` binary is on PATH; with one, the design
flies takeoff–hold–RTL at the mission's altitude (the density case it was
sized for).

Note the geomag G6 result: PASS, but with a **mandatory open item** — the
motors' magnetic signature is a P0 class prior, so card F3 must run on the
built vehicle before survey release. The gate system knows what it cannot
know.

## 4. Build package

```bash
uv run df artifacts projects/geomag-survey
open projects/geomag-survey/out/report/design_report.html
open projects/geomag-survey/out/assembly/guide.html
```

17 files: BOM (csv+html), cut list & frame-part sheets, preview STL,
harness package (WireViz yaml, cut/crimp list, connector map, magnetic
loop ledger), IKEA-style assembly guide with acceptance checks, ArduPilot
params (including the G4-derived rpm-tracked notch filter), six test cards,
and the design report. `--verify` regenerates everything and byte-compares;
`MANIFEST.json` records hashes. Build the vehicle from `assembly/guide.html`;
flash `autopilot/arducopter.param`.

## 5. The test campaign

The report's **provenance audit** lists every number the chain consumed
that is still a datasheet claim — for geomag: motor kv/r_phase/i0 and
dipole, battery capacity/r_int, tube modulus. The **test cards**
(`out/test_cards/cards.html`) carry pre-filled predictions, tolerance
bands, and the exact command that returns each card's results.

### B1 — thrust stand (the big one)

Run the motor+prop+flight-ESC string on a stand at the nominal bus
voltage, sweep to the four predicted thrust points, export CSV
(RCbenchmark/Tyto column names work; record baro+temp for the density
correction):

```bash
uv run df ingest thrust run001.csv \
    --component motor.tmotor.mn705s-kv125 --prop MF2811 \
    --project projects/geomag-survey --operator you
```

What happens:
- the whole sweep is correlated against B1 — rpm and electrical power at
  every matched thrust point, absolute thrust/current at full throttle;
- the sweep **fits kv, r_phase, i0** through the same PMSM model the gates
  use (bus-side current is reconstructed through the ESC power balance) and
  — if the fit is sane (R² ≥ 0.98, within ±30 % of the datasheet) —
  **upgrades those parameters to P2** in the DB. Out-of-family fits are
  refused with a reason instead of poisoning the catalog;
- B3 (hover-point power) correlates automatically when the sweep passes
  near hover rpm;
- everything lands in `testlog.json` and the DB measurements table.

### B2 — battery pulse DC-IR

Charge, rest, 10 s pulses at ~1C and ~5C; log `time_s, voltage_v,
current_a`:

```bash
uv run df ingest battery pulse001.csv --project projects/geomag-survey
```

R0 from every pulse edge, sag vs the ±30 mV/cell band, `r_int` → P2.

### Re-gate — watch the floors move

```bash
uv run df regate projects/geomag-survey    # gates on the live DB, no re-search
uv run df artifacts projects/geomag-survey # refresh the package
```

`regate` prints margin movement and the provenance floor per gate:
after B1, G2's floor goes **P0 → P2** — the endurance and throttle margins
now stand on your bench, not on vendor claims. `df status` shows the P0
hotspot count burning down.

### F1 — hover flight

Fly a hover to BATT_LOW (or any long stable hover), then:

```bash
uv run df ingest flight log0042.bin --project projects/geomag-survey
# or a GCS CSV export: time_s, voltage_v, current_a, altitude_m[, groundspeed_m_s]
```

The longest stable hover window is detected automatically; mean power and
bus current are density-corrected and correlated (±8 %), and gross hover
endurance is extrapolated to the design density.

### F2 / F3 — hammer test and magnetic signature

```bash
uv run df test record projects/geomag-survey F2 --value boom_f1_hz=26.9
uv run df test record projects/geomag-survey F3 --value b_at_standoff_nt=0.42
```

F3 is the one-sided budget check that closes G6's mandatory open item —
an in-budget signature is what clears a magnetic-clean vehicle for survey.

## 6. Released

```bash
uv run df status projects/geomag-survey
```

The state machine is strict: `designed → gated → bench_tested (B1+B2) →
flight_tested (F1) → released (every card in band)`. Flying before
benching does not advance it — that ordering is the point. The design
report now carries a "Measured results" section per card; `df test log`
shows the full ledger with stale entries marked when the design changes.

## When something is out of band

The card footer is the contract: *outside band = fix the model or the
build, never the log.* The ingest already pushed the measured P2 numbers
into the DB, so:

1. `df regate` — do the measured values break a margin? The deltas name
   what to change.
2. If margins broke: fix the build (wiring, props, tram) or re-run
   `df compile` (the search now uses your bench data; expect a warning if
   it wants to swap measured hardware).
3. Re-run the card. History stays in `testlog.json`.

## Scripting

Stable exit codes: 2 bad input/missing prerequisite · 3 infeasible ·
4 gate FAIL · 5 regeneration diff. `--json` on `compile`, `gate`, and
`status` prints machine-readable output. The DB path comes from `--db` or
`DF_DB` (default `./droneforge.db`).
