"""Record a live run: `python -m riskmesh.live --world synthetic-v2-medium --seed 1`.

Writes, under `<out>/<world>-seed<seed>-<capacity>/` (with `-shipped` appended
when `--model shipped` ranks the queue with the registry's shipped graph
detector instead of the hand-weighted scorer):

  summary.json   latency, rings caught, time to alert and detection, budget, drift
  events.jsonl   alerts, reviews, merges, splits and hubs in stream order (no labels
                 except the simulated analyst's decision)
  rings.json     evaluation overlay from ground truth: each test ring's type, first
                 transaction, first alert, the review that caught it
  LIVE.md        the same numbers as a page

Standard library only, except `--model shipped` (numpy and scikit-learn).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from ..generate import generate
from ..scenarios import scenario
from .engine import LiveRun

ROOT = Path(__file__).resolve().parents[2]


def _h(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.1f} h"


def render(name: str, s: dict[str, Any]) -> str:
    lat, rings, b, q, d = s["latency_ms"], s["rings"], s["budget"], s["queue"], s["drift"]
    tta, ttd = s["time_to_alert_hours"], s["time_to_detection_hours"]
    rate = "n/a" if rings["caught_rate"] is None else f"{rings['caught_rate']:.0%}"
    lines = [
        f"# Live run: {name}",
        "",
        f"Scorer `{s['scorer']}`, capacity `{s['capacity']['name']}` "
        f"(review rate {s['capacity']['max_review_rate']:.2f}), world fingerprint "
        f"`{s['world']['fingerprint']}`, {s['events_streamed']} test-period transactions streamed.",
        "",
        f"**{rings['caught']} of {rings['in_test']} test rings caught live ({rate})**, "
        f"median {_h(ttd['median'])} from a ring's first transaction to the review that "
        f"confirmed it. Per-event latency p95 **{lat['p95']} ms** (target: under 1000 ms).",
        "",
        "## Latency per event (graph update + rescoring + queue)",
        "",
        "| p50 | p95 | p99 | max | events |",
        "|---|---|---|---|---|",
        f"| {lat['p50']} ms | {lat['p95']} ms | {lat['p99']} ms | {lat['max']} ms | {lat['events']} |",
        "",
        "## Time to alert and to detection",
        "",
        "Hours from a ring's first test-period transaction to the first moment a component "
        "covering it is an open alert, and to the end-of-day review that confirms it.",
        "",
        "| | rings | median | p90 | max |",
        "|---|---|---|---|---|",
        f"| alert | {tta['n']} | {_h(tta['median'])} | {_h(tta['p90'])} | {_h(tta['max'])} |",
        f"| detection | {ttd['n']} | {_h(ttd['median'])} | {_h(ttd['p90'])} | {_h(ttd['max'])} |",
        "",
        "## Rings caught by type",
        "",
        "| type | rings | caught |",
        "|---|---|---|",
        *[f"| {k or 'untyped'} | {v['rings']} | {v['caught']} |" for k, v in rings["by_type"].items()],
        "",
        "## Analyst queue",
        "",
        f"- Budget: {b['k_per_day']} reviews a day ({b['train_components']} training components "
        f"x {s['capacity']['max_review_rate']:.2f} spread over the test days); "
        f"{b['reviews']} reviews over {b['days']} days, {b['used_rate']:.0%} of the budget used."
        if b["used_rate"] is not None else "- Budget: no test days streamed.",
        f"- Decisions: {q['confirmed']} confirmed, {q['cleared']} cleared.",
        f"- Graph: {q['merges']} merges of multi-account components, {q['splits']} splits, "
        f"{q['live_hubs']} values turned hub after training.",
        "",
        "## Drift",
        "",
        f"- Input drift: {len(d['days_flagged'])} of {len(d['daily'])} days past a "
        f"training-calibrated PSI line ({d['reference_days']} training days)"
        + (f"; days {', '.join(map(str, d['days_flagged']))}." if d["days_flagged"] else "."),
        f"- Worst: {d['worst']['signal']} PSI {d['worst']['psi']} on day {d['worst']['day']} "
        f"({d['worst']['times_line']}x its line)." if d["worst"] else "- Worst: none.",
        f"- Outcome: mean confirm rate among reviews {d['confirm_rate_mean']}."
        if d["confirm_rate_mean"] is not None else "- Outcome: no reviews.",
        "",
        "| day | components | flagged signals | reviews | confirm rate |",
        "|---|---|---|---|---|",
        *[f"| {r['day']} | {r['n']} | {', '.join(r['over']) or '-'} | {r['reviews']} | "
          f"{'-' if r['confirm_rate'] is None else r['confirm_rate']} |" for r in d["daily"]],
        "",
        "Latency is wall-clock on the machine that recorded the run; every other number "
        "repeats exactly from the same world and settings.",
        "",
    ]
    return "\n".join(lines)


def shipped_detector(world: str, capacity: str) -> str:
    """The detector the model registry ships for this world and capacity;
    edge_sgc when the registry has no entry for the world."""
    from ..registry import build
    entry = build().get("datasets", {}).get(world, {}).get(capacity) or {}
    return entry.get("shipped") or "edge_sgc"


def record(world: str, seed: int, capacity: str, out: Path, track: bool = True,
           label_delay_days: int = 1, model: str = "hand_weighted") -> tuple[Path, dict[str, Any]]:
    cfg = scenario(world, seed=seed)
    txns, labels = generate(cfg)
    started = time.time()
    detector = shipped_detector(world, capacity) if model == "shipped" else None
    run = LiveRun(cfg, txns, labels, capacity=capacity, label_delay_days=label_delay_days,
                  detector=detector)
    summary = run.run()
    name = f"{world}-seed{seed}-{capacity}" + ("-shipped" if model == "shipped" else "")
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)
    summary = {"name": name, "world_name": world, **summary}
    (folder / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    with (folder / "events.jsonl").open("w", encoding="utf-8") as fh:
        for e in run.events:
            fh.write(json.dumps(e, separators=(",", ":")) + "\n")
    (folder / "rings.json").write_text(json.dumps(run.ring_overlay(), indent=1) + "\n",
                                       encoding="utf-8")
    (folder / "LIVE.md").write_text(render(name, summary), encoding="utf-8")
    if track:
        from ..tracking import safe_log_run
        safe_log_run("live", {"world": world, "seed": seed, "capacity": capacity,
                              "scorer": summary["scorer"]},
                     {"rings_caught": summary["rings"]["caught"],
                      "rings_in_test": summary["rings"]["in_test"],
                      "latency_p95_ms": summary["latency_ms"]["p95"],
                      "ttd_median_h": summary["time_to_detection_hours"]["median"]},
                     [folder / "summary.json", folder / "events.jsonl"], started=started)
    return folder, summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--world", default="synthetic-v2-medium")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--capacity", default="normal", choices=["tight", "normal", "generous"])
    ap.add_argument("--out", type=Path, default=ROOT / "experiments" / "live")
    ap.add_argument("--label-delay-days", type=int, default=1)
    ap.add_argument("--model", default="hand_weighted", choices=["hand_weighted", "shipped"],
                    help="shipped: the registry's shipped graph detector (needs numpy, scikit-learn)")
    ap.add_argument("--no-track", action="store_true")
    a = ap.parse_args(argv)
    folder, s = record(a.world, a.seed, a.capacity, a.out, not a.no_track, a.label_delay_days,
                       a.model)
    r, lat, ttd = s["rings"], s["latency_ms"], s["time_to_detection_hours"]
    print(f"{s['name']}: caught {r['caught']}/{r['in_test']} rings, "
          f"time to detection median {ttd['median']} h, latency p95 {lat['p95']} ms "
          f"over {lat['events']} events")
    print(f"written: {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
