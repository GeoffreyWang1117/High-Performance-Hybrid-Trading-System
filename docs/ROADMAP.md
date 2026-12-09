# Roadmap

Ordered by priority, not by appeal. Each item says what industry practice it
comes from, what measurement in this repository demands it, and what has to be
true before it can be called done.

The ordering rule is that a measurement this repository already produced
outranks a technique that merely sounds current. Two items near the bottom are
the ones that would look best on a slide, and they are near the bottom because
the numbers say they would not help yet.

---

## P0 — Freshness SLO: make advisory age a contract term

**Status: DONE. Full account in [FRESHNESS.md](FRESHNESS.md).**

The hypothesis in this item was half right and the useful half was not the half
stated. Advisory age *was* the thing to measure, and gating on it bought
nothing: the gate was built, swept at five settings, and the outcome did not
move at any of them. The instrument that came out of building it — comparing
the delivered decision against the ideal one trade by trade — showed the lane
acting at nearly the right rate on only 40.1% of the right trades. A threshold
crossing is a moment, and the median advisory was three trades old.

The fix was to change what the lane ships. `Advisory::parameter` carries the
calibrated threshold and the fast lane evaluates the rule itself; agreement went
40.1% -> 89.8%, informedness from an unresolved median of -0.0102 to a resolved
+0.2426, and run-to-run spread from 0.0255 to 0.0028. Each payload declares its
own horizon, so the same delivery path breaches the contract shipping a decision
and meets it shipping a parameter. Both are asserted in `scripts/reproduce.sh`.

The original text follows, unedited, because the gate it proposed is the part
that did not work.

---


### What the measurement says

`titans_lanes` acts on advice whose age, in market time, is p50 82 ms, p99
1507 ms, max 4418 ms — against a **1000 ms** prediction horizon. One read in a
hundred acts on advice older than the entire horizon it predicts over. The same
policy scores **+0.19** informedness when the lane machinery is removed and
**≈0** through it. Raising the TTL from 250 ms to 60 s cut rejection 34.4% →
10.9% and moved the outcome not at all.

So `valid_until` bounds the wrong quantity. It expresses a latency budget; what
governs whether the advice is worth anything is its age relative to the
**horizon of the signal it carries**.

### What industry does

This is a solved problem outside trading, under the name *feature freshness*.

- [Tacnode](https://tacnode.io/post/real-time-ml-inference-feature-freshness):
  "Real-time ML is bottlenecked by feature freshness, not model latency — the
  model serves in 8 milliseconds while the features it scored are 40 seconds
  old." Feature pipelines run at propagation timescales 100–1000× the inference
  latency. That ratio is this repository's problem exactly.
- Netflix, via the same body of practice: recommendation quality is model
  quality × feature freshness, the serving budget is 50 ms at p99, and
  **everything is designed backwards from it**.
- [Chalk](https://chalk.ai/blog/why-feature-stores-have-freshness-ceiling): not
  every feature gets the same staleness budget; the feature set is split by
  freshness requirement and each one takes the cheapest path that meets it.
- Feature registries record a **freshness SLO per feature**, next to its owner
  and lineage. It is a declared, monitored property, not an implementation
  detail.

### The change

1. `Advisory` declares the horizon it is valid for, not just a wall-clock
   expiry. The fast lane rejects on `age > horizon_fraction * horizon`, with the
   fraction a configured contract term.
2. Slow-lane **publish cadence** becomes a budget with its own violation count,
   the way `LatencyBudget` already works for the fast path. A slow lane that
   cannot publish inside its cadence budget is failing its contract even if
   every advisory it does publish is inside its TTL.
3. `titans_lanes` reports the age distribution against the horizon as a
   first-class verdict, not a diagnostic.

### Done when

- The age p99 is a declared SLO and the tool fails the run when it is breached.
- Re-running the 27-fold comparison through the lane closes a stated fraction of
  the +0.19 → ≈0 gap, and the residual is attributed rather than shrugged at.
- A test asserts that a slow lane which publishes too slowly is reported as
  contract-breaking even when nothing expires.

---

## P1 — End-to-end tick-to-trade histogram, with per-stage attribution

**Status: DONE. Full account in [LATENCY.md](LATENCY.md).**

`titans_ticktotrade` runs the real path -- ingest, book, signal, risk, order --
over the real tape with the strategy logic inside the measured region, and
prints per-stage and end-to-end percentiles to p99.9. Two of the five stages
come back below the clock's resolution and are refused rather than printed,
which is the rule the benchmark table already followed and the reason the table
is worth reading.

The item asked for the coordinated-omission correction on the end-to-end number.
It is there, and building it produced a result the item did not anticipate: on
this workload **the correction recovers almost none of the tail it exists to
recover.** Measuring from each tick's own due time gives a p99 two orders of
magnitude above the handler-only figure -- 78.9 us against 1.10 us -- and the
correction closes under 2% of that gap while synthesising 8,741 samples. The
reason is structural. Tene's correction infers omission from a service time longer than
the expected interval, and here no single call is slow -- the queue builds from
arrivals bunching. The correction cannot see that, and it reports success
either way.

So the deliverable is the correction plus the evidence for when to distrust it.
A saturation sweep drives the tape from 125x to 64000x and shows the two metrics
moving in opposite directions: the handler-only p99 FALLS from 1844 ns to 621 ns
while the real tail climbs to 2.17 ms. A host-jitter control runs the same
schedule with no pipeline attached, so a tail that does not clear the machine's
own lateness is reported as measuring nothing.

Three things this left open, none of which block P2:

- The book stage is the largest at 40.4% and the table locates it without
  explaining it. `L2OrderBook::update_level` calls `now_ns()` unconditionally
  and the stage calls it twice; that is cheap to settle and has not been.
- `service` and `response` disagree by 72x, and nothing prevents a future reader
  from quoting the smaller one as tick-to-trade.
- The sweep brackets the saturation point rather than finding the knee, because
  the low end costs wall time proportional to 1/speed.

The original text follows, unedited.

---

### What the measurement says

Every latency number in this repository is a **per-operation** cost:
`try_push` 1.21 ns, `update_level` 24.03 ns. There is no number anywhere for
*how long it takes a trade to become an order*. The one composite figure is the
lane stage's 254 ns mean against a 500 ns budget, which is a mean and one stage.

### What industry does

- [Databento](https://databento.com/microstructure/tick-to-trade) defines
  tick-to-trade as last-bit-in to last-bit-out and measures it with **passive or
  regenerative network taps**, so the measurement never touches the critical
  path. Their named pitfall is the one this repo would walk into: "tick-to-trade
  latency is usually measured without any strategy or model logic. Hence, it can
  be misleading since some low latency trading strategies compute a very large
  number of features."
- [From NIC to P99](https://deepengineering.net/p/from-nic-to-p99-engineering-low-latency):
  "measuring p50 and p99 histograms at every stage of the pipeline is the only
  reliable way to know where your latency is coming from", with a p95
  wire-to-wire target under 50 µs, and a warning that TSC skew introduces false
  measurements.
- [Coordinated omission](https://www.scylladb.com/2021/04/22/on-coordinated-omission/)
  (Gil Tene): a closed-loop benchmark reports p99 10 ms for a service that froze
  for 500 ms; open-loop scheduling or HdrHistogram's correction reports 460 ms.

### Where this repo already stands

The replay pacing in `titans_lanes` is **already open-loop** — it schedules
against absolute due times and records lag when it falls behind, rather than
starting the next clock after the previous finish. That is the right shape and
it is why the lag distribution is trustworthy. What is missing:

- The benchmark harness is amortized-batch, which is correct for per-op cost and
  structurally **cannot** see a stall. There is no end-to-end number to omit
  from, which is a worse problem than omitting from one.
- The lag percentiles are computed from a sorted vector, not a histogram with a
  correction, so a stall's downstream cost is visible but not attributed.

### The change

Per-stage HdrHistogram-equivalent (ingest → book → signal → risk → order), fixed
bucket layout so runs are comparable, p50/p90/p99/p99.9 reported per stage and
end to end, with an explicit expected-interval correction on the end-to-end
number. Keep the existing rule that a percentile below the measured noise floor
is refused rather than printed.

### Done when

- One command prints a per-stage and end-to-end latency table with p99.9.
- A test injects a deliberate stall and asserts the corrected end-to-end p99
  moves while the uncorrected one does not. That is the property, and it is
  invisible without the test.

---

## P2 — Continuous benchmarking with change-point detection

**Status: DONE. Full account in [REGRESSION.md](REGRESSION.md).**

`titans_regression` runs E-Divisive change-point detection over a series of
benchmark runs and fails only when the most recent level shift is both
significant under permutation and larger than the dispersion the series itself
shows. Sensitivity floor on this host is 6%; the item's own example, a 20%
regression in `update_level`, is caught at 9.8 sd. All three outcomes are
asserted in CI and in `scripts/reproduce.sh`: quiet on a no-op series, fires on
a planted regression, refuses a series too short to judge.

The item said to gate on "the run's own measured noise". That is the number the
harness already reports, and it is the wrong one. Repetitions inside a process
share a cache state, a page mapping and a thermal state, so they agree with each
other and say nothing about the next process: two committed runs of the same
binary seven days apart differ by 45% on `operator new/delete` while each claims
internal consistency of 1.4%. The dispersion has to come from the series, and
the tool prints both so the gap is a reported quantity.

Building the baseline then found something else. **Six of the nine benchmarked
metrics are bimodal across processes** -- `try_push` takes one of two values
46% apart, fixed at process start -- with mode separations of 8.5 to 19.9
robust standard deviations. The level test survives this and correctly finds
nothing; the effect-size bar does not, so those metrics are reported and
excluded from the verdict rather than judged on a statistic that describes
neither mode.

And one bug worth recording, because it made the gate silently useless. The
first modality check sorted before clustering, so it could not tell two modes
from a step -- a regression is also two clusters -- and it marked a planted +20%
step "bimodal, cannot gate" and passed the build. The fix is to test the cluster
labels in their original order with Wald-Wolfowitz runs: modes interleave, a
step does not.

Three things this left open, all in REGRESSION.md: the bimodality is measured
but not explained, no cross-commit series is accumulated anywhere yet, and
bimodal metrics could be gated mode-conditionally once the modes can be
identified from something other than the timing.

The original text follows, unedited.

---

### What the measurement says

CI runs `titans_benchmark` and checks that it self-calibrates. It does not
compare against yesterday. A 20% regression in `update_level` would pass CI
silently.

### What industry does

- [Bencher](https://bencher.dev/docs/explanation/continuous-benchmarking/):
  continuous benchmarking is to performance what CI is to correctness — catch
  the regression before it ships.
- [FOSDEM 2026, Continuous Performance Engineering](https://fosdem.org/2026/schedule/event/YNB7KR-continuous-perf-engineering/):
  automate the harness in CI, tune the infra for repeatability, and use **change
  point detection** to alert with minimal false positives.
- The load-bearing caveat: **GitHub Action runners see >30% variance between
  runs.** A naive threshold alert on a shared runner is a false-positive
  generator.

That caveat is why this item is P2 and not P1, and it is also why this
repository is unusually well placed to do it right: the harness already measures
its own noise floor and already refuses to report what it cannot resolve. The
regression gate should be built on the same rule — alert only when the change
exceeds the run's own measured noise, not a fixed percentage.

### Done when

- Benchmark JSON is retained per commit and a change-point test runs against the
  series.
- The gate fires on an injected regression and stays quiet across a no-op commit
  run ten times on CI hardware. Both directions are asserted; a gate that never
  fires and a gate that always fires are equally useless and look identical on a
  green build.

---

## P3 — Close the statistical gaps the walk-forward left open

**Status: DONE. Full account in [SELECTION.md](SELECTION.md).**

Both holes are closed, and one of them was as immaterial as the item guessed --
which is now a measurement rather than a guess.

**Embargo.** `--embargo-ms` holds training samples within a given distance of a
day's end back from the threshold applied to the next day, releasing them once
that day is done. The cut is on time rather than on a count of trades, because
trade density varies by two orders of magnitude within a session and a
count-based embargo would be a different embargo every day. Swept from 0 to six
hours across the 28 days, out-of-sample informedness moves from +0.1676 to
+0.1682 -- about one fiftieth of the interval's half-width -- even though a
six-hour embargo discards a quarter of every training day. A 0.95 quantile over
millions of samples does not turn on its last few thousand.

**Multiple testing.** The trial count is now DERIVED rather than declared:
passing three embargo values sets trials to 3 without anyone remembering to.
The result file records it, along with the whole sweep and a deflation block.
When a sweep runs the tool prints the headline as the first value and names the
best one separately, with the gap and the bar it would have to clear, so
reporting the best point as the result requires deleting output that says it is
the best point. When one configuration runs, the tool says the number is
uncorrected rather than saying nothing, which reads the same as having checked.

What selection costs is simulated rather than argued: twenty configurations
scored on 27 folds of pure noise, best kept, called significant at 5% **65.2% of
the time uncorrected and 0.8% after deflation**. That is a test, so it fails if
the correction stops working.

One bug worth recording. The deflated statistic reaches z = 10.10 and
`1 - Phi(10.10)` is exactly zero in double precision, so the first version
printed `p 0` -- claiming infinite evidence, the same failure the sign-flip test
already avoids by printing a floor. The tail is now computed with `erfc`.

The original text follows, unedited.

---

### What the measurement says

The 28-day walk-forward is sound on its own terms and has two known holes.

**No embargo.** Training ends on day *t−1* and testing starts on day *t*. The
label looks 1000 ms into the future, so the last trades of the training day and
the first of the test day are adjacent in time. At day granularity the overlap
is seconds against days and almost certainly immaterial — but "almost certainly
immaterial" is a claim, and it is not currently measured.

**No multiple-testing correction.** A drift-window sweep at 5 settings and a TTL
sweep at 4 have already been run. Nothing was selected on those sweeps, and all
points were reported, which is why this is a gap rather than a defect. The moment
anything *is* selected, the reported interval is optimistic.

### What industry does

Purged and embargoed cross-validation, Combinatorial Purged CV, and the
**Deflated Sharpe Ratio** — a correction to the reported statistic for the number
of trials that produced it. The consensus in that literature is that walk-forward
is the right *realism* protocol and comparatively weak at false-discovery
prevention, which is exactly the trade this repo has taken.

### The change

An embargo parameter with the sensitivity actually run and reported; a trials
counter carried in the result JSON; and a deflated interval printed beside the
raw one whenever the trial count exceeds one.

### Done when

- The result file records how many configurations were evaluated to produce it.
- Sweeping a parameter and reporting the best point without a correction is
  impossible without the tool saying so.

---

## P4 — Context length as a freshness cost

**Status: DONE. Full account in [CONTEXT_COST.md](CONTEXT_COST.md).**

`titans_context_cost` measures both halves and the answer is one-sided.

**What a delay costs on its own.** The flow heuristic needs no context, so
scoring it at a range of delivery delays isolates the price of arriving late.
Over 300,000 real trades, informedness runs +0.0759 at zero delay to +0.0009 at
four seconds, and **half of it is gone by 250 ms** against a 1000 ms horizon.
That is P0's finding with a number on it.

**What context costs.** llama3.1:8b on an RTX 3090, 400 decision points, the
same points in every arm. Prompt size fits 201 tokens of overhead plus 5.00
tokens per trade; marginal prefill is 0.385 ms per token, about 1.9 ms per trade
of context. Total latency runs 413 ms at 8 trades to 2887 ms at 1024.

**The result, from a paired test.** Every arm answers the same points, so the
arms are compared by resampling them jointly rather than by eyeballing two
independent intervals. At context, no difference is resolved -- every interval
contains zero across 128x more context, in every one of four runs. Delivered,
going from 8 to 512 trades costs **-0.2970 [-0.5044, -0.0964]**, and that arm is
resolved negative in all four runs.

So: more context did not make the model better, it did make the answer later,
and the delay did all the damage. The curve has no interior optimum on this
hardware -- the optimum is at the left edge, and even there the model's fixed
383 ms of non-prefill cost already exceeds the 250 ms half-life before context
buys anything. *(Qualified 2026-09-16: the 250 ms half-life is 2024-01-09's. On
2024-01-15 it is nearer 500 ms, and the floor would not exceed it. See "After
P5", P6.)*

The model is deterministic at temperature 0, so the at-context column reproduces
exactly between runs sharing a seed; the only thing that varies is the measured
latency, which moves where the answer lands. All four runs are tabulated in the
doc rather than the one that reads best, and the larger sample was run because
the intervals were marginal, not because of what they said.

Two guards, and both were wrong first. The truncation check compared raw token
counts and called a healthy sweep truncated, because a 201-token system prompt
is most of the smallest arm; it now fits the overhead and tests against the
line. The degeneracy check measured the share of `one_sided` answers alone and
called four of five arms degenerate; degeneracy has to be judged on the model's
whole answer, because the decision rule also reads the side of the trade being
judged -- and on the wrong measure a model answering the same thing every time
would have scored a non-zero informedness built entirely on the aggressor-side
leak.

The original text follows, unedited.

---

### What the measurement says

Nothing yet — this is the cheapest genuinely new measurement available here.

### Why it is interesting

The research framework studies context strategies; P0 establishes that advice
ages against a horizon. Those two connect: **prefill cost scales with context
length, so a richer context directly buys staleness.** "More context is better"
and "fresher advice is better" are in direct tension, and the tension is
measurable on the hardware already here.

Modern serving stacks make the mechanism explicit —
[vLLM](https://vllm.ai/blog/2025-09-05-anatomy-of-vllm) separates prefill from
decode, and chunked prefill and prefix caching exist precisely because prefill
cost is the thing that moves with context length. Disaggregated prefill/decode
is a production feature specifically to stabilise decode latency.

### The change

Sweep context length in `titans_llm_experiment`, record time-to-first-token and
total latency per arm, and plot accuracy against advisory age rather than against
context size. If the curve has an interior optimum, that is a real result and it
is one this repository is unusually well set up to measure, because it is the
only place with both the context strategies and a lane that reports age.

### Done when

- An accuracy-versus-age curve exists on real model latencies.
- The degenerate-classifier gate still governs it: a model that answers the same
  thing regardless of context produces a flat line and must be reported as
  degenerate, not as "context does not matter".

---

## P5 — QUBO subset selection on the slow lane

**Status: DONE. Full account in [SUBSET.md](SUBSET.md).**

The scepticism was wrong, and the thing that works is not the thing the item is
about.

`titans_subset` runs the formulation unchanged -- relevance, an RBF redundancy
term, a cardinality penalty, with greedy, simulated annealing and exhaustive
search as three points on one frontier -- and scores the selection against
forward toxic-flow labels the objective never sees, across all 28 days, with a
day as one observation.

**Selection beats recency.** Every selection method's interval excludes zero.
The best is greedy at lambda = 0: **+0.0576 [+0.0323, +0.0827], better on 21 of
28 days**, sign test p = 0.00045, and it survives deflation for having been
picked out of eleven methods (bar +0.0209, z +2.85). Random selection is flat at
-0.0009, which is the control that makes the rest readable: keeping a subset is
not what helps, keeping the LARGE trades is.

**The QUBO is not the part that works.** lambda = 0 switches the redundancy term
off entirely, leaving a sort by relevance. Raising lambda makes things
monotonically worse, +0.0576 down to +0.0414 at lambda = 2 -- the redundancy
term, which is the source formulation's headline, costs 28% of the effect.
Greedy at lambda = 0 takes 2.0 us; the annealer takes 119 us to reach the same
answer.

Warm-starting across rolling windows -- the open question a reviewer asked --
does nothing measurable: the energies differ in the seventh significant figure
and the SIGN of the difference is not stable between runs.

**And this item nearly shipped the opposite conclusion.** It was first written
from one day, 2024-01-09, which is one of only two days in eight where recency
wins; the doc said selection does not work. An assertion in
`scripts/reproduce.sh` running the same tool on a different day is what caught
it. This repository has a walk-forward protocol precisely because a single day
is an anecdote, and P5 did not use it until forced to.

The original text follows, unedited.

---

Deliberately below P0. The design is worked out (see the ICML-workshop
formulation this was drawn from: monitoring as combinatorial subset selection,
λ-controlled risk–diversity, greedy/MMR/*k*-DPP as points on one Pareto
frontier), and warm-starting it across rolling windows answers an open question
a confidence-5 reviewer asked directly.

It is P5 because **a smarter slow lane is worth nothing until the advice
arrives in time.** The current lane loses a +0.19 signal in delivery. Making the
signal better while it still cannot be delivered would produce a more
sophisticated version of the same zero — and would look, in a results table, like
the QUBO had failed.

Two things must be true first: P0 lands, and the lane closes a measurable
fraction of the delivery gap. Then the QUBO's own selling point becomes testable
here, because this repo scores against **external** forward toxic-flow labels
rather than against the diversity term the QUBO itself optimises — which is the
tautology its own reviewers flagged.

---

## After P5 — what to do next, and in what order

**Status, 2026-12-09: a hardware phase is open — see [HARDWARE.md](HARDWARE.md).
It has measured nothing yet. P7–P11 below are unchanged and still not scheduled;
the hardware work is ordered separately as H0–H7 because it answers different
questions on different machines.**

**Status, 2026-10-25: Tier 0 is done (Q0 on 2026-09-17, Q1–Q3 on 2026-10-25) and
P6 is done. P7–P11 are not scheduled. The repository is complete as an
engineering exemplar — see the status block at the top of `README.md` — and
these items stay listed so that the open questions are visible, not because
anyone is working on them.** Written 2026-09-16, after the machine was rebuilt
from a cold restart and the repository was re-audited; status lines added as
each item closed.

P0–P5 are done, and the same ordering rule applies to what comes next: a
measurement this repository already produced outranks a technique that sounds
current. The difference now is that the re-audit found the measuring apparatus
itself had failed quietly in four places. Nothing new is worth building on a
safety net that has been shown not to hold, so the first tier is about that net
and nothing else.

### Tier 0 — the net under everything else

These come first because each is a place where the repository asserted something
that was not being checked.

**Q0. Confirm CI is actually green, and keep it that way.** `build-and-test`
failed on every commit from 2026-08-30 until `76cddb6`: its refusal gate grepped a
line-wrapped message line by line. The fix was verified by running the extracted
steps locally under `bash -e`, not yet on GitHub. *Done when* `main` is green on
GitHub and the job's steps all show `success`. Also: `actions/checkout@v4` and
`upload-artifact@v4` run on the deprecated Node 20 runtime and warn on every run.
*Done 2026-09-17:* run 35269558503, seven jobs green, every refusal gate executed
rather than skipped — the first green run since `fc3c653` (2026-08-16).

**Q1. Check the prose against the artifacts, everywhere.** The four defects found
between 2026-09-09 and 2026-09-16 have one shape: a document or an assertion
disagreeing with the thing it described. A README table citing an overwritten
file; a doc claiming a fix the code lacked; a CI grep that could never match; two
figure functions drawing constants. Exactly one table is machine-checked today
(`scripts/check_readme_table.py`). *Done when* every headline table in `README.md`
and in `docs/{FRESHNESS,LATENCY,REGRESSION,SELECTION,CONTEXT_COST,SUBSET}.md` is
checked against the `results/` file it quotes, in CI, and a planted edit to either
side fails the build.
*Done 2026-10-25:* `scripts/check_claims.py` holds a manifest of every headline
number in those seven documents, compares each at the precision the document
printed, lists the numbers it cannot check against any committed field, and runs
in the `claims-match-artifacts` CI job together with `--self-test`, which plants
a one-unit edit in each document and requires the checker to notice. Its first
run found five disagreements: three cells of the tick-to-trade end-to-end table
quoted the tool's transcript where its JSON rounds differently (see Q3), and the
"within-run spread claimed" column in `docs/REGRESSION.md` mixed figures from two
different runs.

**Q2. Stop `reproduce.sh` rewriting tracked artifacts.** Two stages still do:
`results/context/decay_2024-01-15.json` and
`results/walkforward/BTCUSDT_2024-01-08_2024-02-04.json`. Four others were moved
to `/tmp` for exactly this reason, one of them after it destroyed the file the
README cited. *Done when* `git status --short results/` is empty after
`reproduce.sh --with-data --with-walkforward`.
*Done 2026-10-25:* both stages write to `/tmp` and compare what they re-derived
against the committed artifact; the decay stage also runs the whole day rather
than `--max-rows 300000` (see P6).

**Q3. Build and runtime hazards with known causes.** `gtest_discover_tests` turns
the suite's stdout into 234 ctest entries when GoogleTest is installed; the Docker
runtime image ships none of the P1–P5 tools; `results/latency/*.json` records
`build_flags: "unrecorded"` and `tsc_ghz: 0`; `titans_engine` catches SIGTERM and
does not exit. Each is small. *Done when* each has a test or a CI step that would
catch its return.
*Status 2026-10-25:* `gtest_discover_tests` replaced by one `add_test` — fixed.
Docker image now copies all fourteen tools and a CI step diffs the `COPY` list
against the build targets — fixed. `titans_engine` and SIGTERM — fixed: the cause
was `ShadowEngine::start()` in Live mode running the event loop itself, so the
flag the handler set was never read; `run_live` now also watches that flag, and
`timeout 4 ./build/titans_engine` exits 124 instead of needing `-k`. Still open:
`results/latency/*.json` records `build_flags: "unrecorded"` and `tsc_ghz: 0`.
*Closed 2026-12-09, and it was four fields, not two:* the same file records
`noise_floor_ns: 0` beside a clock that had measured 20 ns, and `pinned_cpu: -1`
for a run pinned to core 2. The build flags were defined for `titans_benchmark`
alone, so every other tool compiled the fallback; they are now defined for every
target. `titans_ticktotrade` fills the three clock fields from the clock it
calibrated, and `MachineFingerprint::missing()` names any field still at its
default so the tool refuses to write a file with one. A test asserts the holes
are reported and `reproduce.sh` checks the file the tool writes. The committed
artifact `results/latency/ticktotrade_2024-01-15.json` still carries the four
holes: it is the published run, and re-running it to repair its header would
replace its numbers.
New, found by Q1: `titans_ticktotrade` prints three end-to-end means one unit
higher in its transcript than in its JSON (420.4/441.7/9152.1 vs
420.3/441.5/9152.0); the docs now quote the JSON and `docs/LATENCY.md` says so.

### Tier 1 — open measurement questions

Ranked by how much they would change what this repository can claim.

**P6. Measure the decay's half-life over 28 days, not one.** P4's headline, "half
the value is gone by 250 ms", is 2024-01-09. The same curve, same settings, is
committed for 2024-01-15 and keeps 59% of the value at 250 ms; its half-life is
nearer 500 ms. P4's sharpest line, that the 383 ms model floor alone exceeds the
half-life, is true on the first day and false on the second. P5 nearly shipped a
conclusion drawn from one day, and this is the same shape. Needs no model:
`titans_context_cost --skip-model` per day, a day as one observation.
*Done when* the half-life is reported with an interval over 28 days, and README
and `docs/CONTEXT_COST.md` say what that interval supports.
*Done 2026-10-25:* over 28 whole days the rule keeps 30.5% [26.8%, 34.3%] of its
value at 250 ms and is below half on 28 of 28; the half-life is 250 ms on 16
days, 100 ms on 10 and 50 ms on 2, never longer. The headline stands. What was
wrong was the qualification: both earlier artifacts were 300,000-trade prefixes
(`--max-rows` defaults to 400,000), and on the whole day 2024-01-15 keeps 38%,
not 59%. `scripts/decay_halflife.py` now refuses a run whose loaded count is not
its manifest's row count. Artifacts: `results/context/decay_28days/`,
`results/context/halflife_28days.{json,txt}`.

**P7. Separate "context is expensive" from "this serving stack recomputes it."**
P4 found that more context bought nothing and cost freshness, on Ollama, which
recomputes the prompt every call. Consecutive decision points share almost all
of their context, so prefix caching should collapse the prefill term and leave
the 383 ms floor. Runs on the existing RTX 3090 with vLLM. *Done when* the P4
sweep is repeated with prefix caching on and off, and the delivered-informedness
difference at 512 trades is reported with its interval. If the cost disappears,
P4's conclusion is about Ollama and must say so.

**P8. Explain the six bimodal benchmark metrics.** Until the cause is known, the
regression gate's effect-size bar cannot apply to six of nine metrics, so they are
ungated. The candidates are alignment, page colouring and core placement; telling
them apart needs `perf` counters and a controlled allocator, not another
statistic. *Done when* the mode a process lands in can be predicted from
something other than its timing, and the gate conditions on it.

**P9. A consumer that is not a sum.** P5 found that selection helps and the
redundancy term does not, but the downstream rule was a sum, and subsetting a sum
can only help by dropping noise. Choosing which K trades enter a prompt at a fixed
token budget is the same problem with a consumer where redundancy might matter.
It is the one place λ > 0 has a reason to earn its keep. Depends on P7, because it
spends model calls.

**P10. Why three of 28 days fail the label audit.** The intraday-trend hypothesis
was implemented and rejected at five window widths. The 3 days are kept in the
headline, with a sensitivity bound beside it. *Done when* a mechanism is found
that predicts which days leak, or the label is changed and every walk-forward
number is re-derived.

**P11. A cross-commit benchmark series.** CI uploads one run per commit as an
artifact and nothing accumulates them, so "is this commit slower" still cannot be
answered from CI. This is a storage decision, not a statistics one.

### Decisions that are not engineering

- **The LLM contamination framework** is about a third of the code, has no
  positive result, and is blocked on a model this hardware cannot host. The
  "explicitly not doing" list already rules out tuning the prompt again. Either
  commit to a larger model, or mark `include/titans/context/` (apart from
  `binance_dataset.hpp`) as dormant in the README so readers do not spend a week
  there.
- **`generate_figures.py` produces no figures from the current repository.** It
  exits with `KeyError` on `results/`, and its sixth figure had no measured input.
  Decide whether contamination figures are wanted at all before fixing the loader.
- **A public demo page** was proposed on 2026-09-16: a static GitHub Pages site
  generated from the committed `results/` files, so its numbers cannot drift from
  the artifacts. Not enabled; enabling Pages is a repository setting.

---

## Explicitly not doing

- **Kernel bypass (DPDK, ef_vi, Solarflare).** Worth 20–45 µs on a real NIC path.
  This system has no live feed and replays from disk, so there is no wire to
  bypass. It would add a large dependency and improve a number that does not
  exist here. Revisit only if TLS and a live feed land.
  *2026-12-09:* the premise has changed. Two network cards and a cable are a
  wire, though not a live feed and not TLS. This entry stays until
  [HARDWARE.md](HARDWARE.md) H4 replaces the quoted 20–45 µs with a measured
  figure from that wire, and is then rewritten as a result.
- **NUMA pinning across sockets.** The host is single-socket. Pinning is already
  done and the fingerprint already records what was not controlled.
- **Quantum backends.** The source paper reports them as a compatibility check
  rather than an advantage claim, at $9.83 of QPU time. In an engineering
  project it reads as decoration.
- **A fourth prompt revision for the degenerate LLM.** Three changed the
  reasoning text on 45 of 60 trials and not one classification. A fourth, tuned
  until the number comes out right, is the failure mode this repository exists
  to prevent.
