#!/usr/bin/env python3
"""Every headline number in README.md and docs/*.md, checked against the artifact
it quotes (ROADMAP Q1).

WHY THIS EXISTS
---------------
Between 2026-09-09 and 2026-10-25 this repository found five defects with one
shape: a document disagreeing with the file it described. A README table citing
an artifact that a script had overwritten. A doc claiming a fix the tool did not
contain. A CI grep that could never match. Two figure functions drawing
constants. Two "days" of a decay curve that were 300,000-trade prefixes. Exactly
one table was machine-checked at the time (scripts/check_readme_table.py).

This script holds a manifest: for each headline number, the document and the
regular expression that finds it, and the artifact field it must equal. A number
is compared at the precision the document printed it -- half a unit in its last
decimal place -- so "+0.1676" against 0.167598 passes and against 0.1686 fails.

It also knows what it does NOT check. Numbers quoted from a transcript that no
committed JSON records (a bootstrap interval printed once, a z-score) are listed
under "not checkable" rather than silently skipped, so the list of unbacked
numbers is visible and shrinks when an artifact gains the field.

`--self-test` perturbs one number in each document in memory and asserts the
checker fails on it. A check that cannot fail is not a check; this repository
has shipped three of those.

Exit 0: every check passes. 1: at least one disagreement, each named with its
document line. 2: the manifest itself is broken (a document pattern no longer
matches, which means the table's format moved and the check is blind).
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_site  # noqa: E402  (the page's parsers are the canonical readers)

# --------------------------------------------------------------------------- text
MINUS = {"−": "-", "–": "-", " ": " "}


def doc_text(rel: str) -> str:
    t = (ROOT / rel).read_text()
    for a, b in MINUS.items():
        t = t.replace(a, b)
    return t.replace("**", "")      # bold is typography, not data


def num(s: str) -> float:
    return float(s.replace("%", "").replace(",", "").replace(" ", ""))


def tol(s: str) -> float:
    """Half a unit in the last printed decimal place, plus float slack."""
    s = s.strip().replace("%", "")
    if "e" in s.lower():
        mant = s.lower().split("e")[0]
        dec = len(mant.split(".")[1]) if "." in mant else 0
        exp = int(s.lower().split("e")[1])
        return 0.5 * 10 ** (exp - dec) + 1e-12
    dec = len(s.split(".")[1]) if "." in s else 0
    return 0.5 * 10 ** (-dec) + 1e-9


# --------------------------------------------------------------------------- artifacts
def J(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text())


def T(rel: str) -> str:
    return (ROOT / rel).read_text()


def load_artifacts() -> dict:
    A = build_site.collect()
    A["ticktotrade_json"] = J("results/latency/ticktotrade_2024-01-15.json")
    A["ticktotrade_txt"] = T("results/latency/ticktotrade_2024-01-15.txt")
    A["sweep"] = J("results/walkforward/btcusdt_embargo_sweep.json")
    A["wf_json"] = J("results/walkforward/BTCUSDT_2024-01-08_2024-02-04.json")
    A["drift300"] = J("results/walkforward/btcusdt_rollingdrift_300s.json")
    A["context_json"] = J("results/context/context_cost_llama31_8b.json")
    A["halflife"] = J("results/context/halflife_28days.json")
    A["subset_txt"] = T("results/subset/subset_28days.txt")
    A["gate40_txt"] = T("results/regression/gate_local_40.txt")
    A["bench0830"] = {r["name"]: r for r in J("results/benchmark_GW-X570-Taichi_20260830.json")["results"]}
    A["bench0906"] = {r["name"]: r for r in J("results/benchmark_GW-X570-Taichi_20260906.json")["results"]}
    return A


# --------------------------------------------------------------------------- manifest
@dataclass
class Check:
    doc: str
    name: str
    pattern: str                 # regex over the normalised document text
    expect: callable             # artifacts -> list of expected values, one per group
    kinds: list = field(default_factory=list)   # per group: "num" (default) or "str"
    flags: int = re.M


def sweep_by_ms(A, ms):
    return next(e for e in A["sweep"]["embargo_sweep"] if e["embargo_ms"] == ms)


def stage(A, name):
    return next(s for s in A["latency"]["stages"] if s["stage"] == name)


def subset_row(A, label):
    return next(r for r in A["subset"]["rows"] if r["label"] == label)


def reg_row(A, pct):
    return next(r for r in A["regression"]["rows"] if r["injected_pct"] == pct)


def two_mode(A, name):
    m = re.search(r"^\s+" + re.escape(name) + r"\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)%\s+([\d.]+) sd\s+\((\d+)% in the slow mode\)",
                  A["gate40_txt"], re.M)
    if not m:
        raise KeyError(f"two-mode table has no row {name!r}")
    return [float(m.group(i)) for i in range(1, 6)]


def wf_in_sample_mean(A):
    return statistics.fmean(f["informedness_in_sample"] for f in A["wf_json"]["folds"])


def e2e(A, series, stat):
    return A["ticktotrade_json"]["end_to_end"][series][stat]


def stage_cells(A, name, *cols):
    s = stage(A, name)
    return [s[c] for c in cols]


def ctx_arm(A, trades):
    return next(a for a in A["context_json"]["arms"] if a["context_trades"] == trades)


def halflife_kept(A, ms):
    k = A["halflife"]["kept"][str(ms)]
    return [100 * k["mean"], 100 * k["ci_lo"], 100 * k["ci_hi"], k["days_below_half"], k["days"]]


def subset_best(A):
    t = A["subset_txt"]
    g = lambda rx: float(re.search(rx, t, re.S).group(1))
    return g


LANE_ROW = r"\| `{kind}` \| ([\d.]+)% \| median ([+-][\d.]+) \| ([\d.]+) \|"
STAGE_ROW_README = {
    "ingest": r"\| ingest \| (under floor) \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+)% \|",
    "book": r"\| `L2OrderBook` update \+ top of book \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+)% \|",
    "signal": r"\| advisory read \+ policy \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+)% \|",
    "risk": r"\| `RiskManager::check_order` \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+)% \|",
    "order": r"\| order out to the wire \| (under floor) \| (under floor) \| (under floor) \| ([\d.]+)% \|",
}


def ns(v):
    """Artifact stage cells are strings like '170.0 ns' or 'under floor'."""
    return v


def manifest() -> list[Check]:
    C: list[Check] = []
    for doc in ("README.md", "docs/FRESHNESS.md"):
        for kind in ("decision", "parameter"):
            C.append(Check(doc, f"lanes table, {kind}", LANE_ROW.format(kind=kind),
                           lambda A, k=kind: [A["lanes"][k]["agreement_pct"], A["lanes"][k]["median"], A["lanes"][k]["sd"]]))
    C.append(Check("README.md", "lanes delivered-vs-ideal block",
                   r"ideal sizes down (\d+), lane sizes down (\d+)\n\s+both size down\s+(\d+)\s+\(([\d.]+)% of ideal",
                   lambda A: [A["lanes"]["decision"]["ideal_actions"], A["lanes"]["decision"]["lane_actions"],
                              A["lanes"]["decision"]["both"], A["lanes"]["decision"]["agreement_pct"]]))
    for doc in ("README.md",):
        C.append(Check(doc, "walk-forward out-of-sample",
                       r"out-of-sample\s+([+-][\d.]+)\s+95% CI \[([+-][\d.]+), ([+-][\d.]+)\]",
                       lambda A: [A["walkforward"]["oos"]["mean"], A["walkforward"]["oos"]["ci_lo"], A["walkforward"]["oos"]["ci_hi"]]))
        C.append(Check(doc, "walk-forward in-sample counterfactual", r"in-sample \(counterfactual\) ([+-][\d.]+)",
                       lambda A: [wf_in_sample_mean(A)]))
        C.append(Check(doc, "walk-forward in-sample minus OOS",
                       r"in-sample minus OOS\s+([+-][\d.]+)\s+95% CI \[([+-][\d.]+), ([+-][\d.]+)\]",
                       lambda A: [A["walkforward"]["gap"]["mean"], A["walkforward"]["gap"]["ci_lo"], A["walkforward"]["gap"]["ci_hi"]]))
    # The documents write λ=0; the transcript writes l=0.00.
    readme_subset = {"random-16": "random-16", "greedy λ=0": "greedy l=0.00", "greedy λ=2": "greedy l=2.00",
                     "qubo/SA λ=0": "qubo/sa l=0.00", "qubo/SA λ=2": "qubo/sa l=2.00"}
    doc_subset = dict(readme_subset, **{"greedy λ=0.1": "greedy l=0.10", "greedy λ=0.5": "greedy l=0.50",
                                        "qubo/SA λ=0.1": "qubo/sa l=0.10"})
    for doc, rows in (("README.md", readme_subset), ("docs/SUBSET.md", doc_subset)):
        for label, art in rows.items():
            C.append(Check(doc, f"subset table, {label}",
                           r"\| " + re.escape(label) + r" \| ([+-][\d.]+) \| \[([+-][\d.]+), ([+-][\d.]+)\] \| (\d+) / (\d+) \|",
                           lambda A, a=art: [subset_row(A, a)["diff"], subset_row(A, a)["lo"], subset_row(A, a)["hi"],
                                             subset_row(A, a)["days_better"], subset_row(A, a)["days"]]))
    C.append(Check("README.md", "subset deflation sentence", r"bar\s+\+([\d.]+), observed \+([\d.]+), z \+([\d.]+)",
                   lambda A: [subset_best(A)(r"bar for best of that many\s+\+([\d.]+)"), subset_row(A, "greedy l=0.00")["diff"],
                              subset_best(A)(r"=>\s+z \+([\d.]+)")]))
    C.append(Check("docs/SUBSET.md", "subset best block",
                   r"\| methods compared \| (\d+) \|\n\| mean difference \| \+([\d.]+) \|\n\| sign test over days \| p = ([\d.]+) \|\n\| bar for the best of eleven under the null \| \+([\d.]+) \|",
                   lambda A: [subset_best(A)(r"methods compared\s+(\d+)"), subset_row(A, "greedy l=0.00")["diff"],
                              subset_best(A)(r"sign test over days\s+([\d.]+)"), subset_best(A)(r"bar for best of that many\s+\+([\d.]+)")]))
    C.append(Check("README.md", "two committed runs, spreads sentence",
                   r"differ by (\d+)% on `operator new/delete` while\s+each claims an internal spread under 2% \(([\d.]+)% and ([\d.]+)%\)",
                   lambda A: [100 * (A["bench0906"]["operator new/delete (baseline)"]["cost_ns"] / A["bench0830"]["operator new/delete (baseline)"]["cost_ns"] - 1),
                              A["bench0830"]["operator new/delete (baseline)"]["rep_spread_pct"], A["bench0906"]["operator new/delete (baseline)"]["rep_spread_pct"]]))
    for doc, pcts in (("README.md", (2, 5, 6, 20)), ("docs/REGRESSION.md", (2, 3, 4, 5, 6, 10, 20))):
        for pct in pcts:
            if doc == "README.md":
                pat = rf"\| {pct}% \| ([\d.]+) \| ([\d.]+) sd \| (clean|REGRESSION) \|"
                C.append(Check(doc, f"regression gate, {pct}% injected", pat,
                               lambda A, p=pct: [reg_row(A, p)["p"], reg_row(A, p)["effect_sd"], "REGRESSION" if reg_row(A, p)["exit"] == 6 else "clean"],
                               kinds=["num", "num", "str"]))
            else:
                pat = rf"\| {pct}% \| \+([\d.]+)% \| ([\d.]+) \| ([\d.]+) sd \| (clean|REGRESSION) \|"
                C.append(Check(doc, f"regression sensitivity, {pct}% injected", pat,
                               lambda A, p=pct: [reg_row(A, p)["shift_pct"], reg_row(A, p)["p"], reg_row(A, p)["effect_sd"],
                                                 "REGRESSION" if reg_row(A, p)["exit"] == 6 else "clean"],
                               kinds=["num", "num", "num", "str"]))
    readme_embargo = {"none \\*\\(headline\\)\\*": 0, "1 s": 1000, "1 min": 60000, "1 h": 3600000, "6 h": 21600000}
    for label, ms in readme_embargo.items():
        C.append(Check("README.md", f"embargo table, {ms} ms", rf"\| {label} \| ([+-][\d.]+) \|",
                       lambda A, m=ms: [sweep_by_ms(A, m)["informedness_oos"]]))
    sel_embargo = {"0 ms \\*\\(headline\\)\\*": 0, "1,000 ms": 1000, "60,000 ms": 60000, "3,600,000 ms": 3600000, "21,600,000 ms": 21600000}
    for label, ms in sel_embargo.items():
        C.append(Check("docs/SELECTION.md", f"embargo table, {ms} ms",
                       rf"\| {label} \| (\d+) \| ([+-][\d.]+) \| \[([+-][\d.]+), ([+-][\d.]+)\] \|",
                       lambda A, m=ms: [sweep_by_ms(A, m)["folds"], sweep_by_ms(A, m)["informedness_oos"], sweep_by_ms(A, m)["ci_lo"], sweep_by_ms(A, m)["ci_hi"]]))
    C.append(Check("docs/SELECTION.md", "deflation table",
                   r"\| configurations evaluated \| (\d+) \|\n\| bar the best point must clear \| \+([\d.]+) \|\n\| observed \| \+([\d.]+) \|\n\| deflated z \| \+([\d.]+) \(p = ([\d.]+e-\d+)\) \|",
                   lambda A: [A["sweep"]["deflation"]["trials"], A["sweep"]["deflation"]["expected_max_null"], sweep_by_ms(A, 0)["informedness_oos"],
                              A["sweep"]["deflation"]["deflated_z"], A["sweep"]["deflation"]["deflated_p"]]))
    C.append(Check("docs/SELECTION.md", "deflation table, p-values",
                   r"\| raw 95% interval \| \[\+([\d.]+), \+([\d.]+)\] \|\n\| family-wise sign-flip p \| ([\d.]+) \(raw ([\d.e-]+)\) \|",
                   lambda A: [sweep_by_ms(A, 0)["ci_lo"], sweep_by_ms(A, 0)["ci_hi"], A["sweep"]["deflation"]["family_wise_p"], A["wf_json"]["sign_flip_test"]["p_value"]]))
    # tick to trade
    for name, pat in STAGE_ROW_README.items():
        cols = {"ingest": ("mean", "p99", "p999", "share_pct"), "order": ("mean", "p99", "p999", "share_pct")}.get(name, ("mean", "p99", "p999", "share_pct"))
        C.append(Check("README.md", f"tick-to-trade stage, {name}", pat,
                       lambda A, n=name: [stage(A, n)["mean"].replace(" ns", ""), stage(A, n)["p99"].replace(" ns", ""),
                                          stage(A, n)["p999"].replace(" ns", ""), stage(A, n)["share_pct"]],
                       kinds=["str" if name in ("ingest", "order") else "num", "str" if name == "order" else "num", "str" if name == "order" else "num", "num"]))
    C.append(Check("README.md", "tick-to-trade end to end", r"\| end to end \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+) ns \|",
                   lambda A: [e2e(A, "service", "mean_ns"), e2e(A, "service", "p99_ns"), e2e(A, "service", "p999_ns")]))
    C.append(Check("README.md", "response p99 and ratio", r"p99 of ([\d.]+) µs — (\d+)×",
                   lambda A: [e2e(A, "response", "p99_ns") / 1000, e2e(A, "response", "p99_ns") / e2e(A, "service", "p99_ns")]))
    for name in ("ingest", "book", "signal", "risk", "order"):
        C.append(Check("docs/LATENCY.md", f"per-stage table, {name}",
                       rf"\| {name} \| (under floor|[\d.]+ ns) \| (under floor|[\d.]+ ns) \| (under floor|[\d.]+ ns) \| (under floor|[\d.]+ ns) \| ([\d.]+)% \|",
                       lambda A, n=name: [stage(A, n)["mean"], stage(A, n)["p50"], stage(A, n)["p99"], stage(A, n)["p999"], stage(A, n)["share_pct"]],
                       kinds=["str", "str", "str", "str", "num"]))
    for series in ("service", "corrected", "response", "queueing"):
        C.append(Check("docs/LATENCY.md", f"end-to-end table, {series}",
                       rf"\| {series} \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+) ns \| ([\d.]+) ns \|",
                       lambda A, s=series: [e2e(A, s, "mean_ns"), e2e(A, s, "p50_ns"), e2e(A, s, "p99_ns"), e2e(A, s, "p999_ns")]))
    C.append(Check("docs/LATENCY.md", "probe cost", r"\| probe \| ([\d.]+) over 6 boundaries, ([\d.]+) each \|",
                   lambda A: [A["latency"]["probe_ns_per_tick"], A["latency"]["probe_ns_per_tick"] / 6]))
    # regression: the two committed runs, and the two-mode table
    two_runs = {"`operator new/delete`": "operator new/delete (baseline)", "`EventBus::publish` \\(auto\\)": "EventBus::publish (auto-timestamp)",
                "`ObjectPool::deallocate`": "ObjectPool::deallocate"}
    for label, name in two_runs.items():
        C.append(Check("docs/REGRESSION.md", f"two committed runs, {name}",
                       rf"\| {label} \| ([\d.]+) ns \| ([\d.]+) ns \| ([+-]\d+)% \| ([\d.]+)% / ([\d.]+)% \|",
                       lambda A, n=name: [A["bench0830"][n]["cost_ns"], A["bench0906"][n]["cost_ns"],
                                          100 * (A["bench0906"][n]["cost_ns"] / A["bench0830"][n]["cost_ns"] - 1),
                                          A["bench0830"][n]["rep_spread_pct"], A["bench0906"][n]["rep_spread_pct"]]))
    modes = {"`SPSCQueue::try_push`": "SPSCQueue::try_push", "`SPSCQueue::try_pop`": "SPSCQueue::try_pop",
             "`ObjectPool::deallocate`": "ObjectPool::deallocate", "`operator new/delete`": "operator new/delete (baseline)",
             "`EventBus::publish` \\(preset\\)": "EventBus::publish (timestamp preset)", "`EventBus::publish` \\(auto\\)": "EventBus::publish (auto-timestamp)"}
    for label, name in modes.items():
        C.append(Check("docs/REGRESSION.md", f"two-mode table, {name}",
                       rf"\| {label} \| ([\d.]+) \| ([\d.]+) \| ([\d.]+)% \| ([\d.]+) sd \| (\d+)% \|",
                       lambda A, n=name: two_mode(A, n)))
    # context cost, part B (point values; the intervals are in no committed field, see NOT_CHECKABLE)
    C.append(Check("docs/CONTEXT_COST.md", "context arm, 8 trades",
                   r"\| 8 trades \| (\d+) \| (\d+) ms \| (\d+) ms \| ([+-][\d.]+) \[[^\]]*\] \| ([+-][\d.]+) \[[^\]]*\] \|",
                   lambda A: [ctx_arm(A, 8)["prompt_tokens"], ctx_arm(A, 8)["prefill_ms"], ctx_arm(A, 8)["total_ms"],
                              ctx_arm(A, 8)["informedness_at_context"], ctx_arm(A, 8)["informedness_delivered"]]))
    for n in (32, 128, 512, 1024):
        C.append(Check("docs/CONTEXT_COST.md", f"context arm, {n} trades",
                       rf"\| {n} \| (\d+) \| (\d+) ms \| (\d+) ms \| ([+-][\d.]+) \[[^\]]*\] \| ([+-][\d.]+) \[[^\]]*\] \|",
                       lambda A, k=n: [ctx_arm(A, k)["prompt_tokens"], ctx_arm(A, k)["prefill_ms"], ctx_arm(A, k)["total_ms"],
                                       ctx_arm(A, k)["informedness_at_context"], ctx_arm(A, k)["informedness_delivered"]]))
    # the 28-day decay (P6), in both documents
    for doc in ("README.md", "docs/CONTEXT_COST.md"):
        for ms in (100, 250, 500, 1000):
            C.append(Check(doc, f"28-day decay, kept at {ms} ms",
                           rf"\| {ms} ms \| ([\d.]+)% \| \[([\d.]+)%, ([\d.]+)%\] \| (\d+) / (\d+) \|",
                           lambda A, m=ms: halflife_kept(A, m)))
        C.append(Check(doc, "28-day half-life histogram",
                       r"(\d+) of (\d+)\s+days at 250 ms, (\d+) at 100 ms and (\d+) at 50 ms",
                       lambda A: [A["halflife"]["half_life"]["histogram"].get("250", 0), A["halflife"]["days_used"],
                                  A["halflife"]["half_life"]["histogram"].get("100", 0), A["halflife"]["half_life"]["histogram"].get("50", 0)]))
    # the drift sweep: one window is committed
    C.append(Check("README.md", "drift sweep, 5 min rolling", r"\| 5 min rolling \| (\d+) \| ([+-][\d.]+) \|",
                   lambda A: [sum(1 for d in A["drift300"]["days"] if abs(d["aggressor_auc"] - 0.5) > 0.10), A["drift300"]["out_of_sample"]["mean"]]))
    C.append(Check("README.md", "drift sweep, session mean", r"\| session mean \(default\) \| (\d+) \| ([+-][\d.]+) \|",
                   lambda A: [A["walkforward"]["n_leaky"], A["walkforward"]["oos"]["mean"]]))
    return C


NOT_CHECKABLE = [
    "docs/CONTEXT_COST.md: the per-arm 95% intervals and the paired-difference table "
    "(no committed field; results/context/context_cost_llama31_8b.json records point values only)",
    "docs/SELECTION.md: the deflated interval [+0.1292, +0.2052] (printed by the tool, not written to JSON)",
    "README.md: drift sweep rows for 1 min, 30 min and 2 h (only the 300 s run is committed)",
    "README.md: test-suite excerpts (lane isolation p99s, advisory slot counts) -- re-derived by running the tests, not by an artifact",
    "docs/LATENCY.md: the 242.3 / 382.0 ns/tick probe comparison (transcript only)",
]


# --------------------------------------------------------------------------- run
def run(texts: dict[str, str], A: dict, checks: list[Check]):
    passed, failed, broken = [], [], []
    for c in checks:
        m = re.search(c.pattern, texts[c.doc], c.flags)
        if not m:
            broken.append(f"{c.doc}: pattern for '{c.name}' matched nothing -- the table's format moved")
            continue
        line = texts[c.doc].count("\n", 0, m.start()) + 1
        try:
            exp = c.expect(A)
        except Exception as e:  # noqa: BLE001
            broken.append(f"{c.doc}:{line} '{c.name}': artifact read failed: {type(e).__name__}: {e}")
            continue
        kinds = c.kinds or ["num"] * len(exp)
        problems = []
        for g, want, kind in zip(m.groups(), exp, kinds):
            if kind == "str":
                if str(g).strip() != str(want).strip():
                    problems.append(f"doc '{g}' vs artifact '{want}'")
            else:
                got = num(g)
                if abs(got - float(want)) > tol(g):
                    problems.append(f"doc {g} vs artifact {float(want):.6g}")
        (failed if problems else passed).append((c, line, problems))
    return passed, failed, broken


def main() -> int:
    self_test = "--self-test" in sys.argv
    A = load_artifacts()
    checks = manifest()
    docs = sorted({c.doc for c in checks})
    texts = {d: doc_text(d) for d in docs}

    if self_test:
        # Perturb the first matched number of each document by one unit in its
        # last place and require the checker to notice. Checks the checker.
        bad = []
        for d in docs:
            c = next(ch for ch in checks if ch.doc == d)
            m = re.search(c.pattern, texts[d], c.flags)
            if not m:
                bad.append(f"{d}: self-test cannot find '{c.name}'"); continue
            gi = next((i for i, g in enumerate(m.groups(), 1) if re.fullmatch(r"[+-]?[\d.]+%?", g or "")), None)
            if gi is None:
                bad.append(f"{d}: '{c.name}' has no numeric group to perturb"); continue
            g = m.group(gi); dec = len(g.replace("%", "").split(".")[1]) if "." in g else 0
            bumped = f"{num(g) + 10 ** (-dec):+.{dec}f}" if g.startswith(("+", "-")) else f"{num(g) + 10 ** (-dec):.{dec}f}"
            bumped += "%" if g.endswith("%") else ""
            t2 = texts[d][:m.start(gi)] + bumped + texts[d][m.end(gi):]
            _, failed, broken = run({**texts, d: t2}, A, [c])
            if not failed:
                bad.append(f"{d}: changing '{g}' to '{bumped}' in '{c.name}' was NOT detected ({broken or 'passed'})")
        if bad:
            print("SELF-TEST FAILED: a check that cannot fail is not a check")
            for b in bad:
                print("  " + b)
            return 1
        print(f"self-test: a planted one-unit edit is caught in each of {len(docs)} documents")
        return 0

    passed, failed, broken = run(texts, A, checks)
    for c, line, _ in passed:
        print(f"  ok    {c.doc}:{line}  {c.name}")
    for c, line, problems in failed:
        print(f"  FAIL  {c.doc}:{line}  {c.name}")
        for p in problems:
            print(f"          {p}")
    for b in broken:
        print(f"  BROKEN {b}")
    print()
    print(f"{len(passed)} checks agree, {len(failed)} disagree, {len(broken)} patterns broken, "
          f"across {len(docs)} documents")
    print("not checkable from a committed artifact (listed, not skipped):")
    for n in NOT_CHECKABLE:
        print(f"  - {n}")
    if broken:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
