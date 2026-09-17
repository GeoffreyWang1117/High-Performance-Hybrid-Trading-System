#!/usr/bin/env python3
"""Build the demo page from the committed results, and nothing else.

WHY A BUILD STEP
----------------
The README's latency table once cited a results file that had been overwritten,
and a document once claimed a fix its tool did not contain. Both were prose that
drifted from the artifacts it described, and nothing compared the two. A page of
charts written by hand would be the same defect with more surface area.

So this page has no numbers in it. `site/template.html` holds layout, copy and
chart code; every value is read here from a file under `results/`, and each
figure names the files it came from. `--check` rebuilds in memory and fails when
`site/index.html` no longer matches, which is how CI notices that a result
changed and the page did not.

Where a number exists only in a tool's text transcript, it is parsed from that
transcript rather than recomputed from a rounded JSON field: the tick-to-trade
share column, for instance, is printed from unrounded means, and recomputing it
from the JSON's 0.1 ns means changes one share from 40.4% to 40.5%.

Usage:
  python3 scripts/build_site.py                      # write site/index.html
  python3 scripts/build_site.py --check              # exit 1 if it is stale
  python3 scripts/build_site.py --fragment PATH      # body-only variant for previews
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
TEMPLATE = ROOT / "site" / "template.html"
OUTPUT = ROOT / "site" / "index.html"


class ArtifactError(RuntimeError):
    """A results file is missing or no longer has the shape this page reads."""


def _read(rel: str) -> str:
    path = ROOT / rel
    if not path.exists():
        raise ArtifactError(f"missing artifact: {rel}")
    return path.read_text()


def _json(rel: str) -> dict:
    return json.loads(_read(rel))


def _one(pattern: str, text: str, rel: str, flags: int = 0) -> re.Match:
    m = re.search(pattern, text, flags)
    if not m:
        raise ArtifactError(f"{rel}: expected to find /{pattern}/")
    return m


# ---------------------------------------------------------------------------
# Parsers, one per result. Each returns plain data plus the files it read.
# ---------------------------------------------------------------------------

def lanes() -> dict:
    out = {"sources": []}
    for kind in ("decision", "parameter"):
        rel = f"results/lanes/advisory_{kind}_2024-01-15.txt"
        t = _read(rel)
        runs = [float(x) for x in re.findall(r"run \d/5 \.\.\. informedness ([+-]\d+\.\d+)", t)]
        if len(runs) != 5:
            raise ArtifactError(f"{rel}: expected 5 runs, found {len(runs)}")
        ideal = _one(r"ideal sizes down (\d+), lane sizes down (\d+)", t, rel)
        both = _one(r"both size down\s+(\d+)\s+\((\d+\.\d)% of ideal's actions", t, rel)
        spread = _one(r"median ([+-]\d+\.\d+), range \[([+-]\d+\.\d+), ([+-]\d+\.\d+)\], sd (\d+\.\d+)", t, rel)
        slo = _one(r"SLO: offered-age p99 <= [\d.]+ x declared = (\d+) ms \.\.\. (MET|BREACHED)", t, rel)
        out[kind] = {
            "runs": runs,
            "ideal_actions": int(ideal.group(1)),
            "lane_actions": int(ideal.group(2)),
            "both": int(both.group(1)),
            "agreement_pct": float(both.group(2)),
            "median": float(spread.group(1)),
            "sd": float(spread.group(4)),
            "horizon_ms": int(slo.group(1)),
            "slo": slo.group(2),
        }
        out["sources"].append(rel)
    return out


def decay() -> dict:
    days = []
    for rel, day in (("results/context/context_cost_llama31_8b.json", None),
                     ("results/context/decay_2024-01-15.json", "2024-01-15")):
        d = _json(rel)
        if day is None:
            # This run's day is recorded in its transcript, not in its JSON.
            t = _read("results/context/context_cost_llama31_8b.txt")
            day = _one(r"aggTrades-(\d{4}-\d{2}-\d{2})\.csv", t, "results/context/context_cost_llama31_8b.txt").group(1)
        pts = d["decay"]
        zero = next(p for p in pts if p["delay_ms"] == 0)["informedness"]
        points = [{"delay_ms": p["delay_ms"],
                   "informedness": p["informedness"],
                   "kept_pct": 100.0 * p["informedness"] / zero} for p in pts]
        days.append({
            "day": day,
            "threshold_bps": d["threshold_bps"],
            "horizon_ms": d["horizon_ms"],
            "points": points,
            "by_delay": {str(q["delay_ms"]): q for q in points},
        })
    arms = [{"context_trades": a["context_trades"], "total_ms": a["total_ms"],
             "prefill_ms": a["prefill_ms"]}
            for a in _json("results/context/context_cost_llama31_8b.json")["arms"]]
    return {
        "days": days,
        "model": _json("results/context/context_cost_llama31_8b.json")["model"],
        "arms": arms,
        "by_context": {str(a["context_trades"]): a for a in arms},
        "sources": ["results/context/context_cost_llama31_8b.json",
                    "results/context/context_cost_llama31_8b.txt",
                    "results/context/decay_2024-01-15.json"],
    }


def latency() -> dict:
    rel_txt = "results/latency/ticktotrade_2024-01-15.txt"
    rel_json = "results/latency/ticktotrade_2024-01-15.json"
    t = _read(rel_txt)
    j = _json(rel_json)

    block = _one(r"PER-STAGE \((\d+) ticks\)(.*?)\n  -{20,}\n  sum", t, rel_txt, re.S)
    stages = []
    for line in block.group(2).splitlines():
        m = re.match(r"\s{2}(ingest|book|signal|risk|order)\s+(.*?)\s+(\d+\.\d)%\s*$", line)
        if not m:
            continue
        cells = re.findall(r"under floor|\d+\.\d+ ns", m.group(2))
        if len(cells) != 5:
            raise ArtifactError(f"{rel_txt}: stage {m.group(1)} has {len(cells)} cells")
        stages.append({"stage": m.group(1), "mean": cells[0], "p50": cells[1], "p90": cells[2],
                       "p99": cells[3], "p999": cells[4], "share_pct": float(m.group(3))})
    if [s["stage"] for s in stages] != ["ingest", "book", "signal", "risk", "order"]:
        raise ArtifactError(f"{rel_txt}: stage rows changed")

    sweep = []
    sb = _one(r"SATURATION SWEEP.*?\n  -{20,}\n(.*?)\n\n", t, rel_txt, re.S).group(1)
    for line in sb.splitlines():
        m = re.match(r"\s+(\d+)x\s+(\d+) ns\s+(\d+) ns\s+(\d+) ns\s+(\d+) ns\s+(\d+\.\d)%\s+(\d+)", line)
        if m:
            sweep.append({"speed": int(m.group(1)), "interval_ns": int(m.group(2)),
                          "service_p99_ns": int(m.group(3)), "corrected_p99_ns": int(m.group(4)),
                          "response_p99_ns": int(m.group(5)), "late_pct": float(m.group(6)),
                          "synthesised": int(m.group(7))})
    if len(sweep) < 4:
        raise ArtifactError(f"{rel_txt}: saturation sweep not found")

    e2e = j["end_to_end"]
    sweep_first, sweep_last = sweep[0], sweep[-1]
    floor = _one(r"resolvable above (\d+\.\d+) ns", t, rel_txt).group(1)
    return {
        "ticks": j["ticks"],
        "speed": j["speed"],
        "resolvable_above_ns": float(floor),
        "probe_ns_per_tick": j["probe_cost_ns_per_tick"],
        "service_mean_ns": e2e["service"]["mean_ns"],
        "service_p99_ns": e2e["service"]["p99_ns"],
        "response_p99_ns": e2e["response"]["p99_ns"],
        "ratio": e2e["response"]["p99_ns"] / e2e["service"]["p99_ns"],
        "stages": stages,
        "sweep": sweep,
        "sweep_first": sweep_first,
        "sweep_last": sweep_last,
        "sources": [rel_txt, rel_json],
    }


def walkforward() -> dict:
    rel = "results/walkforward/BTCUSDT_2024-01-08_2024-02-04.json"
    w = _json(rel)
    leaky = {d["date"] for d in w["days"] if abs(d["aggressor_auc"] - 0.5) > 0.10}
    return {
        "folds": [{"date": f["test_date"], "oos": f["informedness_oos"],
                   "in_sample": f["informedness_in_sample"], "leaky": f["test_date"] in leaky}
                  for f in w["folds"]],
        "oos": w["out_of_sample"],
        "gap": w["in_sample_minus_out_of_sample"],
        "leaky_days": sorted(leaky),
        "n_leaky": len(leaky),
        "days": len(w["days"]),
        "n_folds": len(w["folds"]),
        "sources": [rel],
    }


def subset() -> dict:
    rel = "results/subset/subset_28days.txt"
    t = _read(rel)
    block = _one(r"method\s+mean diff\s+95% CI over days\s+days better\n\s+-+\n(.*?)\n\n", t, rel, re.S)
    rows = []
    for line in block.group(1).splitlines():
        m = re.match(r"\s+(random-16|greedy l=([\d.]+)|qubo/sa l=([\d.]+))\s+([+-]\d+\.\d+)\s+"
                     r"\[([+-]\d+\.\d+), ([+-]\d+\.\d+)\]\s*(\*?)\s+(\d+) / (\d+)", line)
        if not m:
            continue
        name = m.group(1)
        rows.append({
            "method": "random" if name.startswith("random") else ("greedy" if name.startswith("greedy") else "annealing"),
            "label": name,
            "lambda": float(m.group(2) or m.group(3)) if not name.startswith("random") else None,
            "diff": float(m.group(4)), "lo": float(m.group(5)), "hi": float(m.group(6)),
            "excludes_zero": m.group(7) == "*",
            "days_better": int(m.group(8)), "days": int(m.group(9)),
        })
    best = _one(r"BEST METHOD.*?method\s+(\S.*?)\n.*?methods compared\s+(\d+).*?sign test over days\s+([\d.]+)"
                r".*?bar for best of that many\s+([+-][\d.]+).*?survives the correction\s+(\w+)", t, rel, re.S)
    if len(rows) != 11:
        raise ArtifactError(f"{rel}: expected 11 methods, found {len(rows)}")
    by_label = {r["label"]: r for r in rows}
    best_row = by_label[best.group(1).strip()]
    greedy = sorted((r for r in rows if r["method"] == "greedy"), key=lambda r: r["lambda"])
    return {
        "rows": rows,
        "best_row": best_row,
        "random_row": by_label["random-16"],
        "greedy_max_lambda": greedy[-1],
        "redundancy_cost_pct": 100.0 * (best_row["diff"] - greedy[-1]["diff"]) / best_row["diff"],
        "best": {"label": best.group(1).strip(), "methods": int(best.group(2)),
                 "sign_p": float(best.group(3)), "bar": float(best.group(4)),
                 "survives": best.group(5) == "yes"},
        "sources": [rel, "results/subset/subset_28days.json"],
    }


def regression() -> dict:
    rel = "results/regression/sensitivity.txt"
    t = _read(rel)
    runs = _one(r"(\d+)-run baseline, (\d+) runs injected", t, rel)
    rows = []
    for m in re.finditer(r"^\s+(\d+)%\s+(\d)\s+(?:([+-]\d+\.\d)%|-)\s+(?:(\d\.\d+)|-)\s+(?:(\d+\.\d) sd|- sd)$", t, re.M):
        rows.append({"injected_pct": int(m.group(1)), "exit": int(m.group(2)),
                     "shift_pct": float(m.group(3)) if m.group(3) else None,
                     "p": float(m.group(4)) if m.group(4) else None,
                     "effect_sd": float(m.group(5)) if m.group(5) else None})
    if len(rows) < 6:
        raise ArtifactError(f"{rel}: sensitivity table not found")
    first_fire = min(r["injected_pct"] for r in rows if r["exit"] == 6)
    first_sig = min(r["injected_pct"] for r in rows if r["p"] is not None and r["p"] < 0.05)
    by_pct = {str(r["injected_pct"]): r for r in rows}
    return {"baseline_runs": int(runs.group(1)), "injected_runs": int(runs.group(2)),
            "rows": rows, "first_fire_pct": first_fire, "first_significant_pct": first_sig,
            "at_first_fire": by_pct[str(first_fire)], "at_first_significant": by_pct[str(first_sig)],
            "sources": [rel]}


def refusals() -> list:
    out = []

    rel = "results/latency/ticktotrade_2024-01-15.txt"
    t = _read(rel)
    lines = [l for l in t.splitlines() if re.match(r"\s{2}(ingest|order)\s+under floor", l)]
    header = _one(r"^(\s+stage\s+mean.*)$", t, rel, re.M).group(1)
    note = _one(r'("under floor" is a refusal.*?\n.*?\n)', t, rel, re.S).group(1)
    out.append({"source": rel, "tool": "titans_ticktotrade",
                "lines": [header] + lines + [""] + note.rstrip("\n").splitlines(),
                "why": "Two stages cost less than three times the clock read that times them. "
                       "The tool prints their share of the total and refuses their latency."})

    rel = "results/subset/subset_28days.txt"
    t = _read(rel)
    m = _one(r"(  Paired over \d+ windows.*?\n\n  NOT RESOLVED\..*?at this size\.)", t, rel, re.S)
    out.append({"source": rel, "tool": "titans_subset",
                "lines": m.group(1).splitlines(),
                "why": "Warm-starting the annealer differs from a cold start in the seventh significant "
                       "figure. An earlier version announced a direction for it; this one does not."})

    rel = "results/lanes/advisory_decision_2024-01-15.txt"
    t = _read(rel)
    m = _one(r"(  The producer declared a horizon of \d+ ms.*?\n  SLO: offered-age.*?BREACHED)", t, rel, re.S)
    out.append({"source": rel, "tool": "titans_lanes --advisory decision",
                "lines": m.group(1).splitlines() + ["", "  exit 5"],
                "why": "Advice arrives older than the horizon it predicts over, so the run fails its "
                       "own freshness contract. scripts/reproduce.sh requires this exit code."})

    rel = "results/walkforward/run_2024-01-08_2024-02-04.txt"
    t = _read(rel)
    m = _one(r"(  aggressor side: worst deviation.*?\n.*?\n  \[LEAK\].*?\n.*?existence\.)", t, rel, re.S)
    out.append({"source": rel, "tool": "titans_walkforward",
                "lines": m.group(1).splitlines(),
                "why": "Three days' labels fail the leakage audit. They stay in the headline, named, "
                       "with a sensitivity bound beside it instead of in place of it."})
    return out


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def results_commit() -> str:
    """Last commit that touched results/, so the page is stable across unrelated commits."""
    try:
        return subprocess.check_output(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%h %ad", "--date=short", "--", "results"],
            text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def collect() -> dict:
    lat = latency()
    dec = decay()
    model_ms = dec["by_context"]["8"]["total_ms"]
    return {
        "results_commit": results_commit(),
        # One trade through the fast path, against one model answer on the slow
        # lane, both measured on this host. Different tools, one ratio.
        "scale": {"fast_ns": lat["service_mean_ns"], "slow_ms": model_ms,
                  "ratio": model_ms * 1e6 / lat["service_mean_ns"],
                  # Two four-figure measurements support a three-figure ratio.
                  "ratio_3sf": float(f"{model_ms * 1e6 / lat['service_mean_ns']:.3g}")},
        "lanes": lanes(),
        "decay": dec,
        "latency": lat,
        "walkforward": walkforward(),
        "subset": subset(),
        "regression": regression(),
        "refusals": refusals(),
    }


def _lookup(data: dict, dotted: str):
    cur = data
    for part in dotted.split("."):
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


def render(data: dict, fragment: bool) -> str:
    tpl = TEMPLATE.read_text()

    def sub(m: re.Match) -> str:
        value = _lookup(data, m.group(1))
        spec = m.group(2)
        text = format(value, spec) if spec else str(value)
        return text.replace("-", "−") if spec and spec[:1] in "+" else text

    body = re.sub(r"\{\{\s*([\w.]+)\s*(?:\|\s*([^}\s]+)\s*)?\}\}", sub, tpl)
    leftover = re.findall(r"\{\{.*?\}\}", body)
    if leftover:
        raise ArtifactError(f"unresolved placeholders in template: {leftover[:3]}")
    payload = json.dumps(data, separators=(",", ":"))
    body = body.replace("/*__TITANS_DATA__*/null", payload)

    head_m = re.search(r"<!--HEAD-->(.*?)<!--/HEAD-->", body, re.S)
    if not head_m:
        raise ArtifactError("template has no <!--HEAD--> block")
    head, rest = head_m.group(1), body[:head_m.start()] + body[head_m.end():]
    if fragment:
        return head.strip() + "\n" + rest.strip() + "\n"
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">\n"
            + head.strip() + "\n</head>\n<body>\n" + rest.strip() + "\n</body>\n</html>\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="exit 1 if site/index.html is stale")
    ap.add_argument("--fragment", type=Path, help="also write a body-only variant here")
    args = ap.parse_args()

    try:
        data = collect()
        page = render(data, fragment=False)
    except ArtifactError as e:
        print(f"ERROR: {e}\n\nThe page is built only from committed results. When a results file "
              f"changes shape, update the parser that reads it; do not type the numbers in.",
              file=sys.stderr)
        return 2

    if args.check:
        current = OUTPUT.read_text() if OUTPUT.exists() else ""
        if current != page:
            print("site/index.html is stale: a results file or the template changed and the page "
                  "was not rebuilt. Run: python3 scripts/build_site.py", file=sys.stderr)
            return 1
        print("site/index.html matches the committed results")
        return 0

    OUTPUT.write_text(page)
    print(f"wrote {OUTPUT.relative_to(ROOT)} ({len(page):,} bytes) from results/ at {data['results_commit']}")
    if args.fragment:
        args.fragment.write_text(render(data, fragment=True))
        print(f"wrote {args.fragment}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
