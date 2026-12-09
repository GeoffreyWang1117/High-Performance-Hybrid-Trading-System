# Changelog

There are no releases or version tags; `main` is the only supported line. Entries
are grouped by the phase of work they belong to, newest first, and each names the
commit it came from so the full account is one `git show` away.

Where a change produced a measurement, the number is given with the file it came
from. Where a change found that something did not work, that is recorded too.

---

## 2026-12-09 — A hardware phase opens; nothing measured

Two network cards were bought for this project, an Innova-2 Flex (25GbE) and a
BlueField-2 (25GbE, AECOT). `docs/ROADMAP.md` had declined kernel bypass because
"there is no wire to bypass"; a cable between two cards is one. The software
half of the repository is unchanged and stays closed.

### Added
- **`docs/HARDWARE.md`.** Inventory with every statement marked as the owner's
  word, the vendor's documentation, or unknown — none is a reading from a
  device, because no device has been powered on. Records two things that shape
  the plan: the vendor's page says the Innova-2's FPGA has no direct access to
  the network ports, so it is a look-aside accelerator and not a bump in the
  wire; and the AECOT suffix is the Secure Boot variant. Phases H0–H7 with a
  done-condition each, and the prediction for H3 written before any run.
- **`scripts/bootstrap_host.sh`.** Preflight for a host the repository has not
  run on: platform (x86-64, invariant TSC, `tsc` clocksource), toolchain, build,
  tests, benchmark self-calibration, data row counts against manifests, and
  whether the committed regression baseline belongs to this CPU. Exits with the
  failure count. Checked on the one host available (0 failures) and on three
  planted failures — a faked `aarch64`, a truncated CSV, a baseline from another
  CPU — each of which it reported. It has not run on a second real machine.

- **The wire, as far as it goes without a card** (`include/titans/wire/`,
  `titans_wire_exchange`, `titans_wire_echo`). Tick and order datagrams with
  sequence numbers; a socket that returns each datagram's stamp with its source
  and fails when asked for hardware stamps it cannot get; pairing that counts
  loss, duplicates and reordering separately and attributes loss to a direction;
  and a gate that prints no latency from software stamps, none from hardware
  stamps without a tap floor, and no cell under three times the floor.
  `scripts/wire_loopback_check.sh` runs both tools over `lo` and asserts a clean
  run plus five planted faults at their exact counts; it asserts no time, and
  its first check is that no latency was printed. Fourteen unit cases; six
  refusals were confirmed by planting the defect. The hardware path
  (`SIOCSHWTSTAMP`, raw hardware stamps) has only ever been refused on `lo`.
- **A generator lateness budget.** The first loopback runs showed the replayer
  falling behind its own schedule at 2000×, so schedule lateness is reported on
  every run and a declared budget voids a run that exceeds it. No figure is
  recorded: the host was heavily loaded.

### Fixed
- **Latency files did not say how they were built or timed** (ROADMAP Q3, the
  last open part). `results/latency/ticktotrade_2024-01-15.json` records
  `build_flags: "unrecorded"`, `tsc_ghz: 0`, `noise_floor_ns: 0` and
  `pinned_cpu: -1` for a run pinned to core 2 — four holes, where the roadmap
  listed two. The flags were a compile definition on `titans_benchmark` only and
  are now on every target; `titans_ticktotrade` fills the clock fields; and
  `MachineFingerprint::missing()` lets a tool refuse to write a fingerprint with
  holes. The committed artifact keeps its holes, because repairing its header
  means replacing its numbers.

### Changed
- `README.md` status block and `docs/ROADMAP.md`: the software is complete, a
  hardware phase is open, no hardware result exists.
- 21 test modules, 16 tools in the Docker image.

---

## 2026-10-25 — Complete as an engineering exemplar; two "days" were prefixes

The repository was declared finished as an engineering exemplar: the six roadmap
measurements are answered, Tier 0 of "After P5" is closed, and the open questions
P7–P11 stay listed and unscheduled. The same pass found that the project's own
correction of 2026-09-16 had been drawn from a truncated artifact.

### Fixed
- **Both committed freshness-decay curves were 300,000-trade prefixes read as
  days.** `titans_context_cost --max-rows` defaults to 400,000; the model run
  passed 300,000 and `reproduce.sh` copied it. The 2026-09-16 qualification
  ("the other committed day keeps 59% at 250 ms") came from one of them. Over 28
  whole days the rule keeps 30.5% [26.8%, 34.3%] of its value at 250 ms and is
  below half on 28 of 28; the half-life is 250 ms on 16 days, 100 ms on 10 and
  50 ms on 2, never longer. The headline stands and the qualification is
  withdrawn. `scripts/decay_halflife.py` refuses a run whose loaded trade count
  is not its manifest's row count. (`ea7af7e`)
- **`titans_engine` ignored SIGTERM.** `ShadowEngine::start()` in Live mode ran
  the event loop itself, so the flag the handler set was never read; `timeout`
  needed SIGKILL and leaked processes. `run_live()` now watches the process flag;
  exit 124 where it was 137. (`6f0ff6c`)
- `gtest_discover_tests` made 234 ctest entries of one suite; the Docker runtime
  image copied seven of fourteen tools. One `add_test`; all fourteen copied, and
  CI diffs the `COPY` list against the build targets. (`6f0ff6c`)
- **Five document/artifact disagreements found by the new checker.** Three
  cells of the tick-to-trade end-to-end table quoted the tool's transcript where
  its JSON rounds one unit lower (420.4/441.7/9152.1 vs 420.3/441.5/9152.0,
  same run — recorded as an open defect of `titans_ticktotrade`); the
  "within-run spread claimed" column in `docs/REGRESSION.md` mixed two runs.
  (`923ccf4`)
- `scripts/reproduce.sh` no longer rewrites `results/context/decay_*.json` or
  the walk-forward artifact; both stages re-derive and compare. (`ea7af7e`)

### Added
- `scripts/check_claims.py`: a manifest of 90 headline numbers across the README
  and six docs, each compared to its artifact at the precision printed, with the
  unbacked numbers listed rather than skipped and a `--self-test` that plants an
  edit and requires detection. Runs in a new CI job, `claims-match-artifacts`.
  (`923ccf4`)
- `results/context/decay_28days/` (28 whole-day runs with transcripts) and
  `results/context/halflife_28days.{json,txt}`. (`ea7af7e`)
- The measured page merged from `demo-site`: `scripts/build_site.py`,
  `site/`, `.github/workflows/pages.yml`, following `main`. The page's decay
  section shows the 28-day result; two static SVGs in both themes are drawn from
  the same data and embedded in the README, and `--check` covers all five
  outputs. (`c20611e`, `ea8f649`)
- A status block at the top of the README; `IMPROVEMENT_PLAN.md` from a
  2026-10-13 portfolio scan, kept with a line-by-line check of its claims
  against the code (three of four do not hold). (`ea8f649`)

### Changed
- `docs/CONTEXT_COST.md` Part A is the 28-day result; the two prefix tables are
  kept under their own heading with the account of why they were wrong.
- `docs/ROADMAP.md`: Tier 0 and P6 marked done with what was found; P7–P11
  unscheduled. `CONTRIBUTING.md` rules 6 and 7 extended.
- Repository description and topics on GitHub no longer claim GPU-accelerated
  signals or LLM analytics.

## 2026-09-16: CI was red for eleven commits, and two figure scripts still fabricated

### Fixed
- **CI's `build-and-test` job had never passed since the honesty rebuild.** The
  step asserting that `titans_llm_experiment` refuses to run without a backend
  grepped for a phrase that the program wraps across two lines, so it never
  matched once, while the binary refused correctly the whole time. Because the
  job stops at its first failure, the next gate, figure generation refusing to
  fabricate, never ran in CI either. Both greps now collapse whitespace, and
  both were checked against output that does not refuse. (`76cddb6`)
- **The local honesty gates in `scripts/reproduce.sh` accepted any non-zero
  exit.** On a host without `seaborn`, "generate_figures.py refuses to fabricate
  data" passed on a `ModuleNotFoundError`. Each gate now requires the refusal's
  own words, and prints `skip` rather than `ok` when the script cannot run.
  (`76cddb6`)
- **`python/research/gpu_analysis.py`, run with no arguments, invented both of
  its inputs**: GPU telemetry from `np.random`, and method accuracies typed in to
  rank the context strategies the way this project's hypothesis predicts. It
  rendered paper figures and a LaTeX table and exited 0. It now refuses, naming
  each missing input, and is a gated refusal in CI. (`1fa904d`)
- **`generate_figures.py::fig5_ablation_study` drew its bars from a dictionary**,
  and its numbers contradicted the measured ablation (`no_temporal` is INERT, not
  the largest drop). It now refuses. No figure from either script was ever
  committed. (`1fa904d`)

### Changed
- `docs/API_REFERENCE.md`: added sections for `lanes/freshness.hpp`,
  `lanes/flow_policy.hpp`, `bench/histogram.hpp`, `bench/stage_trace.hpp`, all of
  `eval/`, and `opt/qubo.hpp`; brought `Advisory` and the dataset API up to date;
  fixed a duplicated section number and a table of contents that stopped at 10.
  Every identifier in the new sections was checked against the headers.
- `docs/TROUBLESHOOTING.md`, `docs/DEBUGGING_GUIDE.md`: both documented
  `core/debug.hpp`'s logger and memory tracker as the way to debug, and no binary
  includes that header. Both now say so and point to what actually works.
- `docs/RESEARCH_FRAMEWORK.md`: its output-artifacts section described a directory
  tree no run had produced. Replaced with what each tool actually writes, and a
  measured note that `generate_figures.py` currently fails with `KeyError` on the
  repository's own `results/`.
- `docs/ARCHITECTURE.md`: component map said 15 test modules; there are 20.
- `docs/CONTEXT_COST.md`, `README.md`: "half the value is gone by 250 ms" came from
  2024-01-09 alone. The same curve for 2024-01-15 was already committed and keeps
  59% at 250 ms. Both days are now shown, and the claim that the model's fixed
  latency alone exceeds the half-life is scoped to the day it holds on.
- `python/data/fetch_binance.py`: claimed Binance keeps daily archives "only for
  roughly the last few months". The 2024 files were still served on 2026-09-16,
  with checksums matching the committed manifests.

### Added
- `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`, `CITATION.cff`, a pull request
  template, and issue templates for bugs and for **result discrepancies**, which
  are the defect this repository has shipped most often.

---

## 2026-09-09 — An audit against itself

### Added
- `PROJECT_ENGINEERING_GUIDE.md`: a full engineering handoff built by reading the
  code, scripts, tests, CI and artifacts, with an evidence tag on every
  non-obvious claim. (`990fdd3`)
- `scripts/check_readme_table.py`, run in `reproduce.sh` and CI: asserts the
  README's latency table still matches the artifact it names. (`4b80b42`)

### Fixed
- **The README's latency table cited a file that no longer contained it.**
  `scripts/reproduce.sh` wrote its benchmark run to a date-derived path under
  `results/`, and on the day the script was introduced (`f5e59b4`) that path was
  the committed file the table came from. Recovered from `24dc066` as
  `results/benchmark_GW-X570-Taichi_20260830_readme.json`; the stage now writes to
  `/tmp`. (`4b80b42`)
- **`docs/SUBSET.md` claimed a fix its tool did not contain.** The warm-start
  verdict compared energies near −1023.7 against an absolute `1e-9`, and printed
  "Warm starting found WORSE optima" with an invented mechanism, over a difference
  in the seventh significant figure. Now a paired bootstrap interval over 2000
  windows: `NOT RESOLVED`, warm lower on 988 of 2000. Regenerating the 28-day
  artifact changed only those lines and the timings. (`4b80b42`)

---

## 2026-09-06 to 2026-09-08 — ROADMAP P0 through P5

Six items, each ordered by what a measurement in this repository demanded. Four
of the six found their own prescription wrong; each document keeps the original
text above the measurement.

- **P5, subset selection** (`7aea82f`). Selection beats taking the most recent
  trades by +0.0576 [+0.0323, +0.0827] informedness over 28 days, better on 21,
  surviving deflation for 11 methods. The QUBO's redundancy term is not why: λ = 0,
  a sort by size, is the best method, and raising λ costs 28% of the effect. The
  first draft said the opposite, written from one day. `docs/SUBSET.md`,
  `results/subset/`.
- **P4, context length** (`2adf1d4`). On 2024-01-09, half a decision's value is
  gone at 250 ms of delay. llama3.1:8b on an RTX 3090 was not measurably better
  with 128× more context, and was measurably worse once scored at delivery:
  −0.2970 at 512 trades. *Qualified 2026-09-16:* the half-life is one day's
  number; on 2024-01-15 it is nearer 500 ms, where the 383 ms model floor would
  not exceed it.
  `docs/CONTEXT_COST.md`, `results/context/`.
- **P3, fold boundary and trial counting** (`6c832e2`). An embargo of up to 6 h
  moves out-of-sample informedness by +0.0006. Trial counts are now derived from
  what the tool ran, and best results are deflated. `docs/SELECTION.md`.
- **P2, regression gate** (`16c2878`). E-Divisive change points with a second,
  effect-size bar; a planted 6% slowdown fires and 5% does not. The harness's own
  repetition spread turned out to be the wrong noise model, and six of nine
  benchmark metrics are bimodal across processes. `docs/REGRESSION.md`,
  `results/regression/`.
- **P1, tick to trade** (`c91abd1`). Five real stages with a boundary-stamp
  instrument whose cost is measured and printed. Service p99 1100.9 ns; response
  p99 78.9 µs, 72× larger. Coordinated-omission correction recovers under 2% of
  that gap. `docs/LATENCY.md`, `results/latency/`.
- **P0, freshness** (`79aa674`). Gating on advisory age changed nothing at any
  setting. The cause was misalignment: the slow lane shipped decisions that were
  right three trades earlier. Shipping the calibrated threshold instead moved
  agreement with the ideal from 40.1% to 89.8% and informedness from an
  unresolved −0.0102 to +0.2426. `docs/FRESHNESS.md`, `results/lanes/`.
- `docs/ROADMAP.md`, ordered by measurement (`3593d74`).
- **Walk-forward over 28 days** (`ab95c55`). Out-of-sample informedness +0.1676
  [+0.1385, +0.1966] across 27 folds, with the in-sample counterfactual reported
  beside it. Three of 28 days fail the label audit, and it is not known why.
  `results/walkforward/`.
- `docs/RELATED_WORK.md`: what here is new and what is not (`e959306`).

---

## 2026-08-30 — The honesty rebuild

Seventeen commits in one day, each removing a way the project had produced numbers
it could not defend.

- **Measurement** (`24dc066`). Benchmarks bracketed sub-nanosecond operations
  with a ~40 ns clock read and reported an SPSC push as cheaper than the clock
  used to time it. Rebuilt on `rdtsc` with a measured noise floor, amortized mode
  that refuses percentiles, and a machine fingerprint listing what was not
  controlled.
- **The lane boundary** (`2921699`). The project claimed to combine low-latency
  execution with LLM analytics and had no boundary between them. Added
  `AdvisorySlot`, a drop-on-full `LaneBridge`, and declared latency budgets, with
  tests that hang the slow lane and measure the fast one.
- **Ablations** (`29ca29f`). The ablation runner built five switches and read
  none; seven "ablations" were one run relabelled. Now wired, and a configuration
  identical to the full system is labelled `INERT` with the reason.
- **Real data** (`d2f1859`, `1c4576b`). The Binance adapter labelled trades from
  fields the trade itself carried. Replaced with a forward adverse-selection
  label, checksum-verified downloads, a leakage audit, and a warning when
  truncation would break the drift correction.
- **Live-model degeneracy** (`9573612`). A model answering "anomaly" to every
  event produced six exact `0.5000`s that read as a clean null. Now detected, and
  the tool exits 3.
- **Configuration** (`4fc4cd6`). `config/engine.yaml` and `config/strategy.yaml`
  were read by nothing; the project has no YAML parser. Replaced by
  `config/engine.json`, and an unreadable `--config` is fatal.
- **End-to-end lane replay** (`a03caf9`), time-faithful, with a policy the tool
  declined to score.
- CI with sanitizers and honesty assertions (`13e23d7`), a Docker build that could
  not have succeeded (`15da180`), a dashboard that now says its data is fake
  (`f6da5e4`), and `scripts/reproduce.sh` (`f5e59b4`).
- The prompt revised three times, changing the model's reasoning on 45 of 60
  trials and not one classification; stopped there on purpose (`25be676`).

---

## 2026-08-16 — First repair

- Compile and runtime defects fixed; contamination actually applied to what the
  model reads (`b3919b8`).
- CI, config-driven experiments, missing baselines, t-tests (`fc3c653`). This is
  the last commit on which CI passed until the fix of 2026-09-16.

## 2026-07-18 — Context-contamination research framework

- Versioned entity state, contamination injection, evaluation metrics, experiment
  harness, LLM backends, distributed experiments, GPU monitoring, debugging
  utilities (`66d4228` through `83f3cb9`). The two figure scripts that fabricated
  data when inputs were missing date from here.

## 2025-12-16 — Initial engine

- Lock-free queues, object pools, event bus, L2/L3 order book, matching engine,
  risk manager, market-data logging and replay, strategy base, CUDA kernels
  (`7a5f4e5`).
