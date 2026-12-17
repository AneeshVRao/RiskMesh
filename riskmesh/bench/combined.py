"""One leaderboard across datasets (roadmap M4).

    python -m riskmesh.bench.combined [--capacity all|tight|normal|generous] [--out experiments/bench/COMBINED.md]

Reads every experiments/bench/<dataset>/leaderboard.json and writes one table
per metric: a row per detector, a column per dataset, each cell the mean,
standard deviation and 95% interval over that dataset's scored seeds. Real
datasets whose files are not on disk are listed as waiting on data, never
filled with fixture numbers: fixtures check the file format, not detectors.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .stats import summary

ROOT = Path(__file__).resolve().parent.parent.parent
BENCH = ROOT / "experiments" / "bench"
REAL = {"ibm-aml-hi-small": "IBM AML HI-Small", "ibm-aml-li-small": "IBM AML LI-Small",
        "elliptic2": "Elliptic2"}
METRICS = (("ring_recovery_rate", "Ring recovery", 100.0), ("pr_auc", "PR-AUC", 1.0))
CAPACITIES = ("tight", "normal", "generous")
# Paired comparisons fixed before the M4 rerun: graph models against the
# strongest tabular model, and each ablation against its full model.
PAIRS = (("edge_sgc", "xgboost"), ("edge_sgc:pooled_only", "xgboost"),
         ("edge_sgc", "edge_sgc:pooled_only"), ("edge_sgc", "edge_sgc:untyped"),
         ("subgraph_wl", "xgboost"), ("subgraph_wl", "subgraph_wl:structure_only"))


def paired(records: list[dict], a: str, b: str, capacity: str,
           key: str = "ring_recovery_rate") -> dict:
    """Seed-paired difference a - b on one test metric.

    Only seeds where both detectors scored (status ok) count, so a refusal
    never turns into a win. Returns summary() of the differences plus
    wins, losses and ties of a against b.
    """
    by: dict[str, dict[int, float]] = {a: {}, b: {}}
    for r in records:
        if r.get("capacity") == capacity and r.get("detector") in by and \
                r.get("status") == "ok" and (r.get("test") or {}).get(key) is not None:
            by[r["detector"]][r["seed"]] = float(r["test"][key])
    seeds = sorted(set(by[a]) & set(by[b]))
    diffs = [by[a][s] - by[b][s] for s in seeds]
    out = summary(diffs)
    out["wins"] = sum(d > 1e-12 for d in diffs)
    out["losses"] = sum(d < -1e-12 for d in diffs)
    out["ties"] = len(diffs) - out["wins"] - out["losses"]
    return out


def _cell(m: dict | None, scale: float) -> str:
    if not m or m.get("mean") is None:
        return "-"
    f = (lambda v: f"{v * scale:.1f}") if scale != 1.0 else (lambda v: f"{v:.3f}")
    sd = f(m["sd"]) if m.get("sd") is not None else "-"
    return f"{f(m['mean'])} ± {sd} [{f(m['ci95_low'])}, {f(m['ci95_high'])}]"


def load(bench: Path = BENCH) -> dict[str, dict]:
    out = {}
    for p in sorted(bench.glob("*/leaderboard.json")):
        if "fixture" in p.parent.name:
            continue
        out[p.parent.name] = json.loads(p.read_text())
    return out


def load_records(bench: Path = BENCH) -> dict[str, list[dict]]:
    out = {}
    for p in sorted(bench.glob("*/results.json")):
        if "fixture" in p.parent.name:
            continue
        out[p.parent.name] = json.loads(p.read_text()).get("records", [])
    return out


def render_paired(records: dict[str, list[dict]], capacity: str) -> list[str]:
    names = list(records)
    lines = [f"## Paired differences in ring recovery, capacity `{capacity}`", "",
             "Each cell: mean difference in points [95% interval], then wins-losses-ties "
             "over seeds where both detectors scored. An interval that crosses 0 is "
             "not a difference.", "",
             "| comparison | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for a, b in PAIRS:
        cells = []
        for n in names:
            d = paired(records[n], a, b, capacity)
            cells.append("-" if not d["n"] else
                         f"{d['mean'] * 100:+.1f} [{d['ci95_low'] * 100:+.1f}, "
                         f"{d['ci95_high'] * 100:+.1f}] {d['wins']}-{d['losses']}-{d['ties']}")
        lines.append(f"| {a} − {b} | " + " | ".join(cells) + " |")
    return lines + [""]


def render(boards: dict[str, dict], capacity: str = "normal") -> str:
    names = list(boards)
    detectors: list[str] = []
    for b in boards.values():
        for r in b["rows"]:
            if r["capacity"] == capacity and r["detector"] not in detectors:
                detectors.append(r["detector"])
    seeds = sorted({tuple(b.get("seeds") or ()) for b in boards.values()})
    seed_txt = "; ".join(f"seeds {s[0]}-{s[-1]}" for s in seeds if s) or "seeds as recorded"
    lines = [f"# RiskMesh-Bench across datasets, capacity `{capacity}`", "",
             "Each cell: mean ± sd [95% interval] over the dataset's scored seeds "
             f"({seed_txt}). `-` means the detector was not run or not available there.", ""]
    for key, title, scale in METRICS:
        lines += [f"## {title}" + (" (%)" if scale == 100.0 else ""), "",
                  "| detector | " + " | ".join(names) + " |",
                  "|---|" + "---|" * len(names)]
        for d in detectors:
            cells = []
            for n in names:
                row = next((r for r in boards[n]["rows"]
                            if r["capacity"] == capacity and r["detector"] == d), None)
                cells.append(_cell(row["metrics"].get(key) if row and row.get("metrics")
                                   else None, scale))
            lines.append(f"| {d} | " + " | ".join(cells) + " |")
        lines.append("")
    shipped = {n: (b.get("shipped") or {}).get(capacity, {}).get("detector") for n, b in
               boards.items()}
    lines += ["## Shipped by the validation-loss rule", "",
              "| dataset | shipped |", "|---|---|"]
    lines += [f"| {n} | {s or '-'} |" for n, s in shipped.items()]
    waiting = [label for key, label in REAL.items() if key not in boards]
    if waiting:
        lines += ["", "## Waiting on data", "",
                  "These real datasets have adapters and fixture tests but no results yet, "
                  "because their files need a manual download: " + ", ".join(waiting) + "."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="riskmesh.bench.combined")
    ap.add_argument("--capacity", default="all", choices=("all",) + CAPACITIES)
    ap.add_argument("--out", default=str(BENCH / "COMBINED.md"))
    a = ap.parse_args(argv)
    boards, records = load(), load_records()
    caps = CAPACITIES if a.capacity == "all" else (a.capacity,)
    parts = []
    for cap in caps:
        parts.append(render(boards, cap) + "\n" + "\n".join(render_paired(records, cap)))
    text = "\n".join(parts)
    Path(a.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
