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
figure names the files it came from. The same data also draws the static SVGs the
README embeds (site/img/). `--check` rebuilds in memory and fails when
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
    """The 28-day freshness decay (ROADMAP P6), and the model arms it is read against."""
    rel = "results/context/halflife_28days.json"
    h = _json(rel)
    if h.get("schema") != "titans.halflife.v1" or h["days_used"] < 5:
        raise ArtifactError(f"{rel}: not a titans.halflife.v1 summary over at least 5 days")
    per_day = [{
        "day": d["day"], "trades": d["trades"], "i0": d["i0"],
        "kept_pct": {k: (100.0 * v if v is not None else None) for k, v in d["kept"].items()},
        "half_life_ms": d["half_life_ms"], "monotone": d["monotone"],
    } for d in h["per_day"]]
    kept = {k: {"mean_pct": 100.0 * v["mean"], "ci_lo_pct": 100.0 * v["ci_lo"], "ci_hi_pct": 100.0 * v["ci_hi"],
                "median_pct": 100.0 * v["median"], "days_below_half": v["days_below_half"], "days": v["days"]}
            for k, v in h["kept"].items()}
    jan15 = next((d for d in per_day if d["day"] == "2024-01-15"), None)
    if jan15 is None:
        raise ArtifactError(f"{rel}: 2024-01-15 missing; the page names that day")
    hist = h["half_life"]["histogram"]
    rel_ctx = "results/context/context_cost_llama31_8b.json"
    ctx = _json(rel_ctx)
    arms = [{"context_trades": a["context_trades"], "total_ms": a["total_ms"], "prefill_ms": a["prefill_ms"]}
            for a in ctx["arms"]]
    return {
        "days": h["days"], "days_used": h["days_used"], "trades_total": h["trades_total"],
        "threshold_bps": h["threshold_bps"], "horizon_ms": h["horizon_ms"],
        "kept": kept, "kept250": kept["250"],
        "hist": {"50": hist.get("50", 0), "100": hist.get("100", 0), "250": hist.get("250", 0)},
        "half_life_median_ms": h["half_life"]["median_ms"], "half_life_max_ms": h["half_life"]["max_ms"],
        "days_at_or_below_floor": h["half_life"]["days_at_or_below_model_floor"],
        "model_floor_ms": h["half_life"]["model_floor_ms"],
        "non_monotone_days": h["non_monotone_days"],
        "jan15_kept250_pct": jan15["kept_pct"]["250"],
        "per_day": per_day,
        "model": ctx["model"], "arms": arms,
        "by_context": {str(a["context_trades"]): a for a in arms},
        "sources": [rel, "results/context/decay_28days/", rel_ctx],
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
# Static SVGs for the README. GitHub renders an <img> without scripts or the
# page's stylesheet, so these are drawn here, in both themes, from the same data
# the page uses, and --check covers them: a results file that changes without a
# rebuild fails CI whether it is the page or a README image that went stale.
# ---------------------------------------------------------------------------

IMG_DIR = ROOT / "site" / "img"
PALETTE = {
    "light": dict(surface="#fcfcfb", ink="#0b0b0b", ink2="#52514e", muted="#898781", grid="#e1e0d9", axis="#c3c2b7", s1="#2a78d6", s2="#eb6834"),
    "dark": dict(surface="#1a1a19", ink="#ffffff", ink2="#c3c2b7", muted="#898781", grid="#2c2c2a", axis="#383835", s1="#3987e5", s2="#d95926"),
}
FONT = 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _sgn(v: float, d: int) -> str:
    return (("+" if v >= 0 else "−") + f"{abs(v):.{d}f}")


def _lin(d0, d1, r0, r1):
    return lambda v: r0 + (v - d0) / (d1 - d0) * (r1 - r0)


def _text(x, y, s, cls="", anchor="start", extra=""):
    c = f' class="{cls}"' if cls else ""
    return f'<text x="{x:.1f}" y="{y:.1f}"{c} text-anchor="{anchor}"{extra}>{_esc(s)}</text>'


def _doc(w, h, title, body, p) -> str:
    style = (f"<style>text{{font-family:{FONT};font-size:12px;fill:{p['muted']};font-variant-numeric:tabular-nums}}"
             f".strong{{fill:{p['ink']};font-weight:600}}.mid{{fill:{p['ink2']}}}"
             f".grid{{stroke:{p['grid']};stroke-width:1}}.axis{{stroke:{p['axis']};stroke-width:1}}"
             f".half{{stroke:{p['ink2']};stroke-width:1;stroke-dasharray:4 4}}"
             f".halo{{paint-order:stroke;stroke:{p['surface']};stroke-width:4px;stroke-linejoin:round}}</style>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="t">'
            f'<title id="t">{_esc(title)}</title><rect width="100%" height="100%" fill="{p["surface"]}" rx="6"/>{style}{body}</svg>\n')


def svg_decay(D: dict, theme: str) -> str:
    p = PALETTE[theme]
    days, K = D["per_day"], D["kept250"]
    W, H, m = 760, 300, dict(l=52, r=20, t=36, b=44)
    x = _lin(-0.5, len(days) - 0.5, m["l"], W - m["r"]); y = _lin(0, 100, H - m["b"], m["t"])
    b = [_text(m["l"], 20, f"Share of the flow rule's value delivered 250 ms late, per day ({D['days_used']} days)", "strong")]
    for t in (0, 25, 50, 75, 100):
        b.append(f'<line class="grid" x1="{m["l"]}" x2="{W - m["r"]}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>')
        b.append(_text(m["l"] - 8, y(t) + 4, f"{t}%", "", "end"))
    b.append(f'<line class="half" x1="{m["l"]}" x2="{W - m["r"]}" y1="{y(50):.1f}" y2="{y(50):.1f}"/>')
    b.append(_text(W - m["r"], y(50) - 6, "half", "mid", "end"))
    b.append(f'<rect x="{m["l"]}" y="{y(K["ci_hi_pct"]):.1f}" width="{W - m["l"] - m["r"]}" height="{y(K["ci_lo_pct"]) - y(K["ci_hi_pct"]):.1f}" fill="{p["s1"]}" fill-opacity="0.12"/>')
    b.append(f'<line x1="{m["l"]}" x2="{W - m["r"]}" y1="{y(K["mean_pct"]):.1f}" y2="{y(K["mean_pct"]):.1f}" stroke="{p["ink2"]}" stroke-width="2"/>')
    # Right-anchored, above the band: the left end sat on the Jan 11-13 markers.
    b.append(_text(W - m["r"], y(K["ci_hi_pct"]) - 7, f"mean {K['mean_pct']:.1f}%  [{K['ci_lo_pct']:.1f}%, {K['ci_hi_pct']:.1f}%] over days", "mid halo", "end"))
    b.append(f'<line class="axis" x1="{m["l"]}" x2="{W - m["r"]}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    for i, d in enumerate(days):
        if i % 7 == 0 or i == len(days) - 1:
            mo, da = int(d["day"][5:7]), int(d["day"][8:10])
            b.append(_text(x(i), H - m["b"] + 18, f"{MONTHS[mo - 1]} {da}", "", "middle"))
    for i, d in enumerate(days):
        cx, cy = x(i), y(d["kept_pct"]["250"])
        b.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6.5" fill="{p["surface"]}"/>')
        b.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="{p["s1"]}"><title>{d["day"]}: {d["kept_pct"]["250"]:.1f}% kept at 250 ms, half-life {d["half_life_ms"]} ms</title></circle>')
    b.append(_text(W - m["r"], H - 8, f"below half on {K['days_below_half']} of {K['days']} days · results/context/halflife_28days.json", "", "end"))
    return _doc(W, H, f"Share of the flow rule's informedness still delivered 250 ms late, one marker per day; below half on {K['days_below_half']} of {K['days']} days", "".join(b), p)


def svg_lanes(L: dict, theme: str) -> str:
    p = PALETTE[theme]
    rows = [("decision", "ships the decision", p["s1"]), ("parameter", "ships the threshold", p["s2"])]
    W, band, m = 760, 56, dict(l=150, r=20, t=40, b=40)
    H = m["t"] + band * len(rows) + m["b"]
    x = _lin(-0.05, 0.30, m["l"], W - m["r"])
    b = [_text(m["l"] - 130, 20, "Informedness of five replays, by what the slow lane ships", "strong")]
    for t in (-0.05, 0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30):
        b.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{m["t"]}" y2="{H - m["b"]}"/>')
        b.append(_text(x(t), H - m["b"] + 18, "0" if t == 0 else _sgn(t, 2), "", "middle"))
    b.append(f'<line class="axis" x1="{x(0):.1f}" x2="{x(0):.1f}" y1="{m["t"]}" y2="{H - m["b"]}"/>')
    for i, (key, name, col) in enumerate(rows):
        d = L[key]; cy = m["t"] + band * i + band / 2
        b.append(_text(m["l"] - 12, cy + 4, name, "mid", "end"))
        mx = x(d["median"])
        b.append(f'<line x1="{mx:.1f}" x2="{mx:.1f}" y1="{cy - 16:.1f}" y2="{cy + 16:.1f}" stroke="{p["ink2"]}" stroke-width="2" stroke-linecap="round"/>')
        label = f"median {_sgn(d['median'], 4)} · {d['agreement_pct']:.1f}% of ideal actions on the right trade"
        anchor = "end" if d["median"] > 0.15 else "start"
        b.append(_text(mx + (-8 if anchor == "end" else 8), cy - 21, label, "halo", anchor))
        for j, v in enumerate(d["runs"]):
            cx, jy = x(v), cy + (j - 2) * 3
            b.append(f'<circle cx="{cx:.1f}" cy="{jy:.1f}" r="6.5" fill="{p["surface"]}"/>')
            b.append(f'<circle cx="{cx:.1f}" cy="{jy:.1f}" r="4.5" fill="{col}"><title>{name}, run {j + 1}: {_sgn(v, 4)}</title></circle>')
    b.append(_text(W - m["r"], H - 6, "results/lanes/advisory_{decision,parameter}_2024-01-15.txt", "", "end"))
    return _doc(W, H, "Informedness of five independent replays for each payload the slow lane ships; shipping the threshold is higher and far tighter", "".join(b), p)


def images(data: dict) -> dict:
    """Published path (relative to the repository) -> SVG text."""
    out = {}
    for theme in ("light", "dark"):
        out[f"site/img/decay_28days_{theme}.svg"] = svg_decay(data["decay"], theme)
        out[f"site/img/lanes_{theme}.svg"] = svg_lanes(data["lanes"], theme)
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

    imgs = images(data)
    if args.check:
        stale = []
        current = OUTPUT.read_text() if OUTPUT.exists() else ""
        if current != page:
            stale.append("site/index.html")
        for rel, body in imgs.items():
            f = ROOT / rel
            if not f.exists() or f.read_text() != body:
                stale.append(rel)
        if stale:
            print("stale: " + ", ".join(stale) + " -- a results file or the template changed and the "
                  "outputs were not rebuilt. Run: python3 scripts/build_site.py", file=sys.stderr)
            return 1
        print(f"site/index.html and {len(imgs)} README images match the committed results")
        return 0

    OUTPUT.write_text(page)
    print(f"wrote {OUTPUT.relative_to(ROOT)} ({len(page):,} bytes) from results/ at {data['results_commit']}")
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    for rel, body in imgs.items():
        (ROOT / rel).write_text(body)
        print(f"wrote {rel} ({len(body):,} bytes)")
    if args.fragment:
        args.fragment.write_text(render(data, fragment=True))
        print(f"wrote {args.fragment}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
