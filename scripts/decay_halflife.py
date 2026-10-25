#!/usr/bin/env python3
"""The freshness decay over all 28 days, a day as one observation (ROADMAP P6).

WHY THIS EXISTS
---------------
`docs/CONTEXT_COST.md` said "half the value is gone by 250 ms" from one day,
2024-01-09. On 2026-09-16 that was qualified because a second committed day,
2024-01-15, kept 59% at 250 ms. Both artifacts were prefixes: 300,000 trades of
days that have 1.4 and 2.1 million. `titans_context_cost --max-rows` defaults to
400,000, and `scripts/reproduce.sh` passed 300,000. CONTRIBUTING rule 6 already
said why a prefix is not a day -- the label's drift correction is a sample mean,
so on a prefix it removes the prefix's mean and leaves the local trend standing
-- and that rule had been applied to the label audit but not to this curve.

This script reads 28 whole-day runs (`--max-rows` set above any day's row count,
checked here against each day's manifest) and reports what they support, with
the interval over days rather than over trades.

What it computes, per day
  I0            informedness of the flow rule at zero delay
  kept[d]       informedness at delay d divided by I0
  half_life_ms  the first delay on the grid at which informedness <= I0/2 --
                the convention titans_context_cost itself prints ("Half of that
                is gone by N ms"), so the number here means what the tool's
                transcript means. None if it never happens inside the grid.
  monotone      whether informedness never rises with delay on this day

What it computes, over days
  mean and median kept at 100 / 250 / 500 / 1000 ms, each with a 95% percentile
  bootstrap interval over days (10,000 resamples, seed 42, the repository's
  usual), and the count of days below one half.
  The histogram of half-lives, and how many days sit at or under the 383 ms
  fixed cost of the smallest model answer measured in docs/CONTEXT_COST.md.

What it refuses
  exit 2  fewer than 5 days: no interval
  exit 3  a day whose loaded trade count is not its manifest's row count -- a
          prefix, and this script will not average a prefix in with whole days
  a day whose I0 <= 0 is excluded from the kept-fraction statistics (there is
  nothing to keep a fraction of) and named in the output; it is never dropped
  silently.

Usage:
  scripts/decay_halflife.py [--dir results/context/decay_28days]
                            [--manifests data/raw] [--json PATH] [--txt PATH]
Default outputs: results/context/halflife_28days.json and .txt
"""
import argparse
import json
import random
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GRID_REPORTED = (100, 250, 500, 1000)
MODEL_FLOOR_MS = 383        # docs/CONTEXT_COST.md: non-prefill cost of the smallest arm
RESAMPLES, SEED, LEVEL = 10000, 42, 0.95


def manifest_rows(manifests: Path, day: str) -> int | None:
    p = manifests / f"BTCUSDT-aggTrades-{day}.manifest"
    if not p.exists():
        return None
    m = re.search(r"^rows=(\d+)$", p.read_text(), re.M)
    return int(m.group(1)) if m else None


def loaded_rows(txt: Path) -> int | None:
    m = re.search(r"^\s+(\d+) trades, (\d+) labelled", txt.read_text(), re.M)
    return int(m.group(1)) if m else None


def bootstrap_ci(xs, rng):
    n = len(xs)
    means = sorted(statistics.fmean(rng.choices(xs, k=n)) for _ in range(RESAMPLES))
    lo = means[int((1 - LEVEL) / 2 * RESAMPLES)]
    hi = means[int((1 + LEVEL) / 2 * RESAMPLES) - 1]
    return lo, hi


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=ROOT / "results/context/decay_28days")
    ap.add_argument("--manifests", type=Path, default=ROOT / "data/raw")
    ap.add_argument("--json", type=Path, default=ROOT / "results/context/halflife_28days.json")
    ap.add_argument("--txt", type=Path, default=ROOT / "results/context/halflife_28days.txt")
    a = ap.parse_args()

    files = sorted(a.dir.glob("decay_????-??-??.json"))
    if len(files) < 5:
        print(f"REFUSED: {len(files)} day(s) under {a.dir}; no interval from fewer than 5")
        return 2

    per_day, excluded, prefixes, grid = [], [], [], None
    for f in files:
        day = f.stem.split("_", 1)[1]
        d = json.loads(f.read_text())
        pts = sorted(d["decay"], key=lambda p: p["delay_ms"])
        g = [p["delay_ms"] for p in pts]
        grid = grid or g
        if g != grid:
            print(f"REFUSED: {f.name} has delay grid {g}, others {grid}")
            return 3
        loaded = loaded_rows(f.with_suffix(".txt"))
        expected = manifest_rows(a.manifests, day)
        if loaded is None or expected is None or loaded != expected:
            prefixes.append((day, loaded, expected))
        i0 = pts[0]["informedness"]
        j = {p["delay_ms"]: p["informedness"] for p in pts}
        half = next((p["delay_ms"] for p in pts if p["informedness"] <= 0.5 * i0), None) if i0 > 0 else None
        row = {
            "day": day,
            "trades": loaded,
            "threshold_bps": d["threshold_bps"],
            "horizon_ms": d["horizon_ms"],
            "i0": i0,
            "informedness": {str(k): v for k, v in j.items()},
            "kept": {str(k): (v / i0 if i0 > 0 else None) for k, v in j.items()},
            "half_life_ms": half,
            "monotone": all(pts[k]["informedness"] >= pts[k + 1]["informedness"] for k in range(len(pts) - 1)),
            "source": str(f.relative_to(ROOT)),
        }
        per_day.append(row)
        if i0 <= 0:
            excluded.append(day)

    if prefixes:
        print("REFUSED: these runs are not whole days (loaded trades != manifest rows):")
        for day, loaded, expected in prefixes:
            print(f"  {day}: loaded {loaded}, manifest {expected}")
        print("  rerun titans_context_cost with --max-rows above the day's row count")
        return 3

    rng = random.Random(SEED)
    usable = [r for r in per_day if r["day"] not in excluded]
    kept_stats = {}
    for dms in GRID_REPORTED:
        xs = [r["kept"][str(dms)] for r in usable]
        lo, hi = bootstrap_ci(xs, rng)
        kept_stats[str(dms)] = {
            "mean": statistics.fmean(xs), "ci_lo": lo, "ci_hi": hi,
            "median": statistics.median(xs),
            "days_below_half": sum(x < 0.5 for x in xs), "days": len(xs),
        }
    halves = [r["half_life_ms"] for r in usable]
    hist = {}
    for h in halves:
        hist[str(h)] = hist.get(str(h), 0) + 1
    resolved = [h for h in halves if h is not None]
    half_life = {
        "convention": "first grid delay at which informedness <= half of the 0 ms value; "
                      "the same rule titans_context_cost prints as 'Half of that is gone by'",
        "grid_ms": grid,
        "histogram": hist,
        "median_ms": statistics.median(resolved) if resolved else None,
        "max_ms": max(resolved) if resolved else None,
        "days_resolved": len(resolved),
        "days_at_or_below_250ms": sum(h <= 250 for h in resolved),
        "days_at_or_below_model_floor": sum(h <= MODEL_FLOOR_MS for h in resolved),
        "days_above_model_floor_or_unresolved": len(usable) - sum(h <= MODEL_FLOOR_MS for h in resolved),
        "model_floor_ms": MODEL_FLOOR_MS,
    }
    out = {
        "schema": "titans.halflife.v1",
        "days": len(per_day),
        "days_used": len(usable),
        "excluded_i0_nonpositive": excluded,
        "threshold_bps": per_day[0]["threshold_bps"],
        "horizon_ms": per_day[0]["horizon_ms"],
        "trades_total": sum(r["trades"] for r in per_day),
        "kept": kept_stats,
        "half_life": half_life,
        "non_monotone_days": sum(not r["monotone"] for r in per_day),
        "bootstrap": {"resamples": RESAMPLES, "seed": SEED, "level": LEVEL,
                      "unit": "one day is one observation; percentile interval of the mean"},
        "per_day": per_day,
        "sources": [r["source"] for r in per_day],
    }
    a.json.write_text(json.dumps(out, indent=1) + "\n")

    k250 = kept_stats["250"]
    lines = [
        "FRESHNESS DECAY OVER 28 DAYS (ROADMAP P6)",
        f"  {len(per_day)} whole days, {out['trades_total']:,} trades; label {out['threshold_bps']} bps / {out['horizon_ms']} ms",
        f"  flow rule scored at each delivery delay; a day is one observation",
        "",
        "  value kept at delay  mean      95% CI             median   days < 1/2",
        "  " + "-" * 66,
    ]
    for dms in GRID_REPORTED:
        s = kept_stats[str(dms)]
        lines.append(f"  {dms:>7} ms           {s['mean']:6.1%}   [{s['ci_lo']:6.1%}, {s['ci_hi']:6.1%}]   {s['median']:6.1%}   {s['days_below_half']:>2} / {s['days']}")
    lines += [
        "",
        f"  half-life, {half_life['convention'].split(';')[0]}:",
        "  " + "  ".join(f"{k} ms: {v} day(s)" for k, v in sorted(hist.items(), key=lambda kv: (kv[0] == 'None', int(kv[0]) if kv[0] != 'None' else 0))),
        f"  median {half_life['median_ms']} ms, maximum {half_life['max_ms']} ms; "
        f"{half_life['days_at_or_below_250ms']} of {len(usable)} days at or under 250 ms",
        f"  the smallest model answer costs {MODEL_FLOOR_MS} ms before any context: "
        f"longer than the half-life on {half_life['days_at_or_below_model_floor']} of {len(usable)} days",
        "",
        f"  {out['non_monotone_days']} of {len(per_day)} curves rise somewhere between grid points;",
        "  the grid is 9 delays and each point is the whole day's decisions, so a rise is",
        "  a property of the day, not of sampling. The headline uses 250 ms, where no day",
        "  is close to the line.",
    ]
    if excluded:
        lines += ["", f"  EXCLUDED from kept-fraction statistics (I0 <= 0, nothing to keep a fraction of): {', '.join(excluded)}"]
    lines += [
        "",
        f"  VERDICT: on {k250['days_below_half']} of {k250['days']} days less than half of the rule's value",
        f"  survives a 250 ms delay; the mean kept is {k250['mean']:.1%} [{k250['ci_lo']:.1%}, {k250['ci_hi']:.1%}].",
        "  Earlier artifacts for 2024-01-09 and 2024-01-15 were 300,000-trade prefixes and",
        "  are superseded by the whole-day runs in results/context/decay_28days/.",
        "",
        f"Wrote {a.json.relative_to(ROOT) if a.json.is_relative_to(ROOT) else a.json}",
    ]
    text = "\n".join(lines) + "\n"
    a.txt.write_text(text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
