# Contributing to Titans

Titans is a research codebase whose product is measurement you can check. The
code matters, but what this repository is actually judged on is whether each
number it prints can be traced to how it was produced, and whether its tools say
so when they cannot support one. Most of the rules below exist because breaking
them once produced a wrong result that looked right.

If you read one other document first, read
[`PROJECT_ENGINEERING_GUIDE.md`](PROJECT_ENGINEERING_GUIDE.md) §25, "If you are
taking over this project". It says what to read, in what order, and what not to
start with.

---

## Setup

Linux on x86-64 with an invariant TSC. GCC 13+ or Clang 16+, CMake 3.20+,
Python 3.10+.

```bash
git clone https://github.com/GeoffreyWang1117/High-Performance-Hybrid-Trading-System.git
cd High-Performance-Hybrid-Trading-System
cmake -B build -DCMAKE_BUILD_TYPE=Release -DTITANS_ENABLE_CUDA=OFF
cmake --build build -j"$(nproc)"

./build/tests/titans_tests     # expect: Passed: 20, Failed: 0
./build/titans_benchmark       # must exit 0 before you trust any timing on this host
```

**Run `./build/tests/titans_tests` directly, not `ctest`.** If GoogleTest happens
to be installed, CMake's test discovery turns the suite's own stdout into 234
entries that each rerun everything, about eleven minutes for one run's worth of
tests.

For real market data, used by most experiments:

```bash
python3 python/data/fetch_binance.py --symbol BTCUSDT --date 2024-01-15 --out data/raw
python3 python/data/fetch_binance.py --symbol BTCUSDT --dates 2024-01-08:2024-02-04   # 2.8 GB
```

Every archive is SHA256-checked against the published checksum, and a mismatch
is fatal.

### Sanitizer builds

CI runs both. Run the one that matches what you touched.

```bash
# anything touching memory
cmake -B build-asan -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTITANS_ENABLE_CUDA=OFF \
      -DCMAKE_CXX_FLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer -g -O1"
cmake --build build-asan -j"$(nproc)" && ./build-asan/tests/titans_tests

# anything touching lanes/, spsc_queue, or threads
cmake -B build-tsan -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTITANS_ENABLE_CUDA=OFF \
      -DCMAKE_CXX_FLAGS="-fsanitize=thread -g -O1"
cmake --build build-tsan -j"$(nproc)"
TSAN_OPTIONS="suppressions=.github/tsan.supp" ./build-tsan/tests/titans_tests
```

`.github/tsan.supp` suppresses exactly two symbols, the lapped copy in
`AdvisorySlot`. Its justification is `test_advisory_slot_never_tears`, not TSan's
silence. If you weaken that test, the suppression stops being justified.

---

## The rules, and what each one cost

### 1. A tool refuses rather than reports

When a tool cannot support a number, it says so instead of printing one:
`under floor`, `NOT RESOLVED`, `INERT`, a refusal string, and an exit code that
means something. Exit codes here are semantic. `titans_lanes` exits 5 when the
freshness SLO is breached, and shipping a decision *must* breach it.
`titans_regression` exits 2 on a series too short to judge, not 0. The full
table is in the engineering guide, §15.1.

If you add a way for a tool to fail, give it its own exit code and document it
in the tool's `--help`.

### 2. A refusal is asserted by what it says, not by its exit code

Anything exits non-zero: a missing Python module, a crash, a typo. For weeks the
local gate named "generate_figures.py refuses to fabricate data" passed on a
`ModuleNotFoundError` without the refusal ever running. Meanwhile CI grepped a
line-wrapped message line by line, never matched once, and stayed red on eleven
consecutive commits while the binary refused correctly the whole time.

Assert the refusal's own words, with whitespace collapsed:

```bash
out=$(./build/tool ... 2>&1); code=$?
[ "$code" -ne 0 ] && printf '%s' "$out" | tr -s '[:space:]' ' ' | grep -qF "the refusal phrase"
```

Then check the gate against output that does *not* refuse, and make sure it
fails. A gate that cannot fail proves nothing.

### 3. No synthetic fallback, anywhere

No code path may produce a figure, table or result from numbers it generated or
had typed in. This has been found three times: a `np.random` fallback in
`generate_figures.py`, a figure function in the same file that drew its bars
from a dictionary, and a copy of the first fallback in `gpu_analysis.py` that
ranked the context strategies the way this project's hypothesis predicts. When
the input is missing, refuse, and say what is missing.

A plotting function that takes no data argument is a red flag in review.

### 4. One day of data is an anecdote

Outcome claims are made over all 28 days, with **a day as one observation**, so
intervals and sign tests run over days. The subset-selection result was first
written from 2024-01-09 alone and said the opposite of what 28 days show; that
day is one of two in eight where the losing method wins. An assertion in
`scripts/reproduce.sh` running the same tool on a different day is what caught
it.

### 5. Count what you tried

If you swept anything, the best result is selected, and selection has to be
paid for. Pass `--trials` and use `include/titans/eval/deflated.hpp`. Best-of-20
on pure noise is called significant 65.2% of the time uncorrected and 0.8% after
deflation. A single-configuration run must say that no correction was applied,
rather than say nothing.

### 6. Never truncate a dataset you audit

The label's drift correction is a sample mean, so on a prefix it removes the
prefix's mean and leaves the local trend standing. Aggressor-side AUC is 0.5012
over a full day and 0.6979 over its first 20,000 trades, which is leakage the
audit rejects. `--max-rows` is for smoke tests.

The cap is also a default. `titans_context_cost --max-rows` is 400,000 unless
you pass it, and every decay curve committed before 2026-10-25 was a
300,000-trade prefix read as a day — including the one that, on 2026-09-16, was
used to *qualify* the half-life claim. Whole days say the claim was right and the
qualification was the prefix talking. `scripts/decay_halflife.py` refuses a run
whose loaded trade count is not its manifest's row count; do the same in anything
new that averages over days.

### 7. A number in prose names its artifact, and scripts do not write over artifacts

The README's latency table was taken from a committed benchmark file, and
`scripts/reproduce.sh` overwrote that file on the day the script was added,
because it wrote its own run to a date-derived path under `results/`. The table
then cited a file that did not contain it, and nothing noticed for ten days.

- When a document quotes a number, it names the file under `results/` the number
  came from.
- A script stage writes to `/tmp` unless producing that artifact is the point of
  the stage. Four stages of `reproduce.sh` do this, each with a comment saying
  why.
- `scripts/check_claims.py` checks every headline number in `README.md` and in
  `docs/` against the artifact it quotes, in CI, at the precision the document
  printed, and lists the numbers it cannot check against any committed field.
  `check_readme_table.py` covers the latency table. Both run against a planted
  edit (`--self-test`), because a check that cannot fail is not a check.

### 8. Null results ship, next to the prediction they falsified

Four of the six roadmap items found their own prescription wrong. Each keeps the
original text, unedited, above the measurement that overturned it. If your
change does not help, say that plainly in the document and commit it. A knob
that did nothing is worth writing down.

**If a change makes this repository read as more confident than its evidence,
that is a regression, however good the code is.**

---

## Data you should not regenerate casually

| Path | Why |
|---|---|
| `results/benchmark_history/local/` | Forty committed runs. Both `reproduce.sh` and CI assert the regression gate's pass/fail against them. It is data, not output. |
| `results/benchmark_GW-X570-Taichi_20260830_readme.json` | The README's latency table. Checked by CI. |
| `data/raw/*.manifest` | The only committed record of the input data: URL, SHA256, row count. |
| `data/raw/*.csv` | Gitignored, 2.8 GB. Regenerable from the manifests while the upstream archive still serves them. |

Two `reproduce.sh` stages still rewrite tracked files:
`results/context/decay_2024-01-15.json` with `--with-data`, and
`results/walkforward/BTCUSDT_2024-01-08_2024-02-04.json` with
`--with-walkforward`. Check `git status` before committing.

---

## Before you open a pull request

```bash
./build/tests/titans_tests                          # 20 modules, 0 failures
scripts/reproduce.sh                                # 6 stages, no network
scripts/reproduce.sh --with-data                    # 11 stages, if you touched anything evaluative
python3 scripts/check_readme_table.py README.md results/benchmark_GW-X570-Taichi_20260830_readme.json
git status --short results/                         # nothing you did not mean to change
```

`PROJECT_ENGINEERING_GUIDE.md` §26 lists, for each part of the system, what a
change there invalidates and what to rerun. Changing `FlowPolicy`, the label, or
`eval/bootstrap.hpp` invalidates effectively every outcome number in the
repository.

### What CI does and does not check

CI builds Release and Debug (Debug here means ASan and UBSan), runs the suite
under ThreadSanitizer and AddressSanitizer, checks that every header compiles on
its own, and runs the benchmark self-check. It asserts three refusals (the LLM
experiment with no backend, and both figure scripts with no measured input),
that benchmark results carry their `caveats` block, that the README latency
table matches its artifact, and three regression-gate behaviours. A separate job
checks every headline number in the README and `docs/` against its artifact,
that the 28-day decay summary re-derives from its per-day runs, and that the
Docker image copies every tool.
`scripts/reproduce.sh` additionally asserts that `titans_engine` refuses an
unreadable `--config`.

It does **not** tell you whether your commit is slower than its parent. A shared
runner's variance is larger than the regression worth catching, and a gate that
pretends otherwise gets rerun until it goes green. Compare performance on your
own quiet machine against `results/benchmark_history/local/`.

### Adding a tool

A new binary under `src/tools/` also needs: a target in `CMakeLists.txt`; a row
in the README's target table; an entry in the `Dockerfile` runtime `COPY` list
(CI fails when a build target is missing from it); a `reproduce.sh` stage if it produces a
claim; and documented exit codes.

---

## Commit messages

`<area>: <lowercase statement of what is now true>`, then a body that says what
was wrong, how you know, and how you verified the change. Areas in use include
`lanes`, `bench`, `eval`, `opt`, `llm`, `data`, `context`, `research`, `ci`,
`scripts`, `config`, `docs`, `fix`.

From the history:

```
lanes: ship the parameter, not the decision (ROADMAP P0)
eval: an embargo that changed nothing, and a trial counter that cannot be forgotten
ci: the honesty gate that never passed, and the one it hid
```

A negative result is a fine subject line. "An embargo that changed nothing" is
one.

---

## Code style

There is no formatter configuration. Match the file you are in.

Header comments in this repository explain **why**: what was tried first, what
measurement forced the current shape, what would break if it changed. See
`include/titans/lanes/advisory.hpp`. Keep that when you edit, and add it when
you make a decision the next reader would otherwise reverse.

---

## Reporting problems

Open an issue with the template that fits. If a number in a document disagrees
with a file under `results/`, or with what a tool prints, use the **result
discrepancy** template. That is the defect this repository has shipped most
often.

For anything security-related, see [`SECURITY.md`](SECURITY.md).
