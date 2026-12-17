"""Multi-seed check (audit RM-H3): does the headline survive other seeds?

The shipped numbers come from one seed. This module re-runs the same
protocol -- generate, graph, score, split, pick the threshold on validation,
read the test split once -- for a range of seeds, next to the strongest
simple rival (`transaction_level`, cutoff frozen on validation the same way
the baseline table does it), and reports the spread.

It selects nothing and writes no frozen record the pipeline depends on. It
is a robustness report:

    python -m riskmesh.multiseed              # seeds 1..30
    python -m riskmesh.multiseed --seeds 10   # seeds 1..10

Output: experiments/multiseed.json.

Each seed's data must also pass the dataset-difficulty check (measured with
the fixed reference scorer). A seed that fails it is listed in
`difficulty_failures` and not scored, so an easy draw cannot inflate the
average.
"""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import replace
from pathlib import Path
from typing import Any

from .comparisons import _freeze_cutoff, _read_once, transaction_level_scores
from .config import Config
from .costmodel import (
    DESIGN_SPLITS,
    DatasetDifficultyFailure,
    dataset_difficulty_check,
    derive_costs,
    reference_design,
)
from .evaluate import build_candidates, evaluate, select_threshold
from .generate import generate
from .graph import build_graph
from .score import score_all
from .split import assign_splits

OUT_PATH = Path(__file__).resolve().parent.parent / "experiments" / "multiseed.json"


def run_seed(seed: int, base: Config | None = None) -> dict[str, Any]:
    """One seed, the shipped protocol, plus the transaction-level rival."""
    cfg = replace(base or Config(), seed=seed)
    try:
        dataset_difficulty_check(cfg, reference_design(cfg))
        difficulty = "PASS"
    except DatasetDifficultyFailure as exc:
        return {"seed": seed, "dataset_difficulty": f"FAIL: {exc}",
                "ring_score": None, "transaction_level": None}

    txns, labels = generate(cfg)
    graph = build_graph(cfg, txns)
    scores = score_all(cfg, txns, graph)
    splits = assign_splits(cfg, graph, labels)
    cands = build_candidates(cfg, graph, scores, splits, labels)
    validation = [c for c in cands if c.split == "validation"]
    test = [c for c in cands if c.split == "test"]

    costs = derive_costs([c for c in cands if c.split in DESIGN_SPLITS])
    threshold, _ = select_threshold(cfg, validation, costs)
    ev = evaluate(cfg, test, labels, threshold)["primary"]

    design_ids = {c.component_id for c in cands if c.split in DESIGN_SPLITS}
    txn_values, _ = transaction_level_scores(txns, graph, design_ids)
    frozen = _freeze_cutoff(validation, txn_values)
    txn_read = _read_once(test, txn_values, float(frozen["cutoff"]), str(frozen["direction"]))

    return {
        "seed": seed,
        "dataset_difficulty": difficulty,
        "ring_score": {
            "threshold": threshold,
            "f1": ev["f1"], "precision": ev["precision"], "recall": ev["recall"],
            "false_positive_rate": ev["false_positive_rate"],
            "rings_recovered": ev["rings_recovered"],
            "rings_in_test": ev["rings_in_test"],
        },
        "transaction_level": {
            "cutoff": txn_read["cutoff"], "direction": txn_read["direction"],
            "f1": txn_read["f1"], "precision": txn_read["precision"],
            "recall": txn_read["recall"],
        },
    }


def _spread(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "mean": round(statistics.fmean(values), 6),
        "std": round(statistics.stdev(values), 6) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [r for r in rows if r["ring_score"] is not None]
    ring_f1 = [r["ring_score"]["f1"] for r in scored]
    txn_f1 = [r["transaction_level"]["f1"] for r in scored]
    recovery = [r["ring_score"]["rings_recovered"] / r["ring_score"]["rings_in_test"]
                for r in scored if r["ring_score"]["rings_in_test"]]
    wins = {"ring_score_wins": 0, "transaction_level_wins": 0, "ties": 0}
    for a, b in zip(ring_f1, txn_f1):
        key = "ring_score_wins" if a > b else "transaction_level_wins" if b > a else "ties"
        wins[key] += 1
    return {
        "n_seeds": len(rows),
        "n_scored": len(scored),
        "difficulty_failures": [r["seed"] for r in rows if r["ring_score"] is None],
        "ring_score_f1": _spread(ring_f1),
        "transaction_level_f1": _spread(txn_f1),
        "ring_recovery_rate": _spread(recovery),
        "head_to_head": wins,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, default=30)
    ap.add_argument("--start", type=int, default=1)
    args = ap.parse_args(argv)

    base = Config()
    rows = []
    for seed in range(args.start, args.start + args.seeds):
        rows.append(run_seed(seed, base))
        r = rows[-1]
        if r["ring_score"] is None:
            print(f"seed {seed:>4}  dataset check failed -- not scored")
        else:
            print(f"seed {seed:>4}  ring_score F1 {r['ring_score']['f1']:.4f} "
                  f"rings {r['ring_score']['rings_recovered']}/{r['ring_score']['rings_in_test']}"
                  f"   transaction_level F1 {r['transaction_level']['f1']:.4f}")
    summary = summarise(rows)
    record = {
        "what": "robustness report across seeds; selects nothing",
        "base_config_fingerprint": base.fingerprint(),
        "seeds": [args.start, args.start + args.seeds - 1],
        "summary": summary,
        "rows": rows,
    }
    OUT_PATH.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
