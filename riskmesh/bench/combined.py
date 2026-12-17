"""One leaderboard across datasets (roadmap M4).

    python -m riskmesh.bench.combined [--capacity normal] [--out experiments/bench/COMBINED.md]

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

ROOT = Path(__file__).resolve().parent.parent.parent
BENCH = ROOT / "experiments" / "bench"
REAL = {"ibm-aml-hi-small": "IBM AML HI-Small", "ibm-aml-li-small": "IBM AML LI-Small",
        "elliptic2": "Elliptic2"}
METRICS = (("ring_recovery_rate", "Ring recovery", 100.0), ("pr_auc", "PR-AUC", 1.0))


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


def render(boards: dict[str, dict], capacity: str = "normal") -> str:
    names = list(boards)
    detectors: list[str] = []
    for b in boards.values():
        for r in b["rows"]:
            if r["capacity"] == capacity and r["detector"] not in detectors:
                detectors.append(r["detector"])
    lines = [f"# RiskMesh-Bench across datasets, capacity `{capacity}`", "",
             "Each cell: mean ± sd [95% interval] over the dataset's scored seeds "
             "(seeds 1-30). `-` means the detector was not run or not available there.", ""]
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
    ap.add_argument("--capacity", default="normal")
    ap.add_argument("--out", default=str(BENCH / "COMBINED.md"))
    a = ap.parse_args(argv)
    text = render(load(), a.capacity)
    Path(a.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
