# Changelog

`GENERATOR = droneforge/<version>` participates in every design hash: a
version bump re-identifies designs, so demo projects are re-compiled in the
same commit that bumps it.

## Unreleased

- **`df verify` replays how the design was chosen.** `design.lock` now records
  the selection policy and any pinned candidate. Before, verify always used the
  default policy, so a design made with `--policy`, `--pick` or
  `--keep-selections` could not pass.
- **`df verify-lock` reports gates and margins that were added or removed**
  since the lock; it used to compare only the ones both sides had.
- Error messages stay on one line however long the path in them.
- Demo projects re-compiled for the current mission schema and catalog. The
  hardware is unchanged; `geomag-survey` is pinned to its 28″ build.

## 0.2.0 — 2026-07-07 · "Close the loop"

The test half of build–test–fix–test is now real: bench and flight results
move gate margins and provenance floors, and a project can earn `released`.

### Test loop
- **Thrust ingest actually upgrades the physics.** `df ingest thrust` fits
  kv/r_phase/i0 from the sweep (bus-side current reconstructed through the
  ESC power balance; OLS on the PMSM model) and calls `upgrade_param → P2`
  on the values gates and search consume — guarded by fit quality (R² ≥
  0.98) and ±30 % datasheet bands. Correlation covers every B1 point on
  rpm/power at matched thrust (with air-density equivalence) plus absolute
  thrust/current at full throttle; B3 correlates when the sweep passes
  hover rpm. (In 0.1.0 the P2 write landed in `thrust_points`, which
  nothing read.)
- **New `df ingest battery`** — cycler pulse CSV → DC-IR from pulse edges,
  sag at 1C/5C vs the ±30 mV/cell band, `r_int → P2`.
- **New `df ingest flight`** — ArduPilot `.bin` dataflash (pymavlink, via
  the `sitl` extra) or GCS CSV → automatic stable-hover detection → mean
  power/current density-corrected against card F1, gross hover endurance
  extrapolated to design density.
- **New `df test record / df test log`** — manual return path for F2
  (hammer test) and F3 (magnetic signature; one-sided budget check that
  closes G6's mandatory open item).
- **Project test ledger** (`testlog.json`) + vehicle state machine
  `designed → gated → bench_tested → flight_tested → released` (spec §4.9);
  fly-before-bench does not advance.
- **New `df regate`** — re-run gates on the live DB without re-running
  search; prints margin and provenance-floor movement (a B1 bench moves G2
  P0→P2; B2 moves G3/G5).
- **New `df status`** — pipeline freshness on the hash chain, DB drift,
  provenance burn-down, per-card verdicts, vehicle state, and the exact
  next command. `--json` for scripting.
- Drift guards: `gate`/`artifacts` warn when the DB moved past the lock;
  `compile` warns before dropping bench-measured hardware and takes
  `--keep-selections`; `gates.json` records the DB snapshot it ran against.

### Artifacts
- Test cards embed the exact ingest/record command per card; F2/F3 carry
  gate-derived numeric predictions (were "see gate margins" strings).
- B3 predicts per-string ESC-input power (the 0.1.0 value smuggled the
  avionics share); F1 predicts gross hover endurance — what
  hover-to-BATT_LOW measures — instead of survey endurance.
- The design report gains a "Measured results" section (latest testlog
  entry per card for the current design); regeneration stays
  byte-identical with the ledger as an input.

### CLI
- Friendly errors + exit 2 (no tracebacks) for missing/malformed
  mission.yaml, `df new` onto an existing directory, unknown `--pick`,
  unknown component ids, missing data files.
- Per-gate streaming during `gate`/`regate`; spinner during compile
  enumeration; `--version`; shell completion; `--json` on `compile`/`gate`.

### Engine
- G8 SITL homes at the mission's `altitude_max` (flies the density case it
  was sized for; was hardcoded 500 m) and arbitrates SITL instance ports.
- Component-DB parse cache (invalidated on writes); search pre-skips
  strings that cannot lift their share. Winner keys and design hashes are
  unchanged on the seed catalog.

### Project
- git history starts at the 0.1.0 baseline; LICENSE (Apache-2.0);
  GitHub Actions CI (ruff + pytest + byte-identical regen of all demos);
  ruff config; `docs/USER_GUIDE.md`; `docs/TEMPLATE_SDK.md`;
  version-sync test. Test suite: 39 → 75.

## 0.1.0 — 2026-07-07

Initial build from `docs/DRONEFORGE_Architecture_Spec.md` Rev A: unit-safe
schemas with provenance, seed catalog (40 parts), physics kernels anchored
to the GeoMag sizing calculator (<0.1 %) and the GEOMAG-H6 power budget
(<2 %), requirements compiler, enumerate→chain-solve→Pareto search, two
airframe templates (≤2 kg printed quad, 5–25 kg tube hexa), electrical
synthesis with the magnetic loop ledger, gates G1–G8 (SITL optional),
deterministic 17-file build packages with byte-identical regeneration,
thrust-stand ingest, AI-sidecar seams with a human review queue. Three
demo projects; 39 tests.
