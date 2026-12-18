"""Payloads for the console's Live page (roadmap M6). Standard library only.

A recorded run is a folder written by `python -m riskmesh.live`:
summary.json, events.jsonl (alerts, reviews, merges, splits, hubs) and
rings.json (which component caught which ring). The event log carries no
labels but one: the simulated analyst is the benchmark's positive rule, so a
review's `decision` is exactly that component's ground truth. It is dropped
from review events unless the API runs with RISKMESH_SHOW_LABELS=1, the same
switch that guards per-row labels everywhere else. The ring overlay and the
per-ring timings in the summary are ground truth too and are hidden with it.
Daily aggregates (confirm rate, confirmed and cleared counts) stay, as the
benchmark's aggregate metrics do.

A run name is looked up in the directory listing, never joined onto a path
first, so a name like "../x" can only ever miss.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

MINUTES_PER_DAY = 1440


def _day(event: dict) -> int:
    """The day an event belongs to. The analyst queue is worked at the end of
    each day, so a review stamped at midnight closes the day before it."""
    t = event["t"]
    return (t - 1) // MINUTES_PER_DAY if event["type"] == "review" else t // MINUTES_PER_DAY


def _run_dirs(root: Path) -> dict[str, Path]:
    if not root.is_dir():
        return {}
    return {p.name: p for p in sorted(root.iterdir())
            if p.is_dir() and (p / "summary.json").is_file()}


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def live_runs(root: Path) -> dict:
    runs = []
    for name, folder in _run_dirs(root).items():
        s = _load(folder / "summary.json")
        runs.append({
            "name": name,
            "world": s.get("world_name"),
            "scorer": s.get("scorer"),
            "capacity": s["capacity"]["name"],
            "rings_in_test": s["rings"]["in_test"],
            "rings_caught": s["rings"]["caught"],
            "latency_p95_ms": s["latency_ms"]["p95"],
            "ttd_median_hours": s["time_to_detection_hours"]["median"],
            "drift_days_flagged": len(s["drift"]["days_flagged"]),
        })
    return {"runs": runs}


def live_run(root: Path, name: str, show_labels: bool) -> dict | None:
    folder = _run_dirs(root).get(name)
    if folder is None:
        return None
    summary = _load(folder / "summary.json")
    if not show_labels:
        summary = copy.deepcopy(summary)
        for key in ("time_to_alert_hours", "time_to_detection_hours"):
            summary.get(key, {}).pop("per_ring", None)
    events = [json.loads(line) for line in
              (folder / "events.jsonl").read_text(encoding="utf-8").splitlines() if line]
    for e in events:
        e["day"] = _day(e)
        if not show_labels:
            e.pop("decision", None)
    rings = _load(folder / "rings.json") if show_labels and (folder / "rings.json").is_file() else None
    return {
        "name": name,
        "labels_shown": show_labels,
        "summary": summary,
        "days": sorted({e["day"] for e in events}),
        "events": events,
        "rings": rings,
    }
