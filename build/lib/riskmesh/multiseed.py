"""Multi-seed check (audit RM-H3): does the headline survive other seeds?

The shipped numbers come from one seed. This module re-runs the same
protocol -- generate, graph, score, split, pick the threshold on validation,
read the test split once -- for a range of seeds, and reports the spread.

Rivals and rules. The simple rivals (`transaction_level`, `shared_device_only`)
take their cutoff at the best validation F1, as in the baseline table. The
shipped scorer takes its threshold at the lowest validation expected loss
(D4). Comparing those on F1 would compare two selection rules, not two
detectors, so each seed also scores the scorer at ITS best-validation-F1
threshold (`ring_score_f1_rule`), and the F1 head-to-heads use that row.
Recall per injected ring type is reported too, because the scorer's case is
not uniform: it catches device rings that per-transaction rules cannot see.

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

from .comparisons import (
    _freeze_cutoff,
    _per_ring_type_recall,
    _read_once,
    transaction_level_scores,
)
from .config import Config
from .costmodel import (
    DESIGN_SPLITS,
    DatasetDifficultyFailure,
    ModelAdmissionFailure,
    dataset_difficulty_check,
    derive_costs,
    reference_design,
)
from .evaluate import (
    build_candidates,
    evaluate,
    select_threshold,
    select_threshold_by_f1,
)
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
    try:
        threshold, _ = select_threshold(cfg, validation, costs)
    except ModelAdmissionFailure as exc:
        return {"seed": seed, "dataset_difficulty": difficulty,
                "admission": f"FAIL: {exc}",
                "ring_score": None, "transaction_level": None}
    t_f1, _ = select_threshold_by_f1(cfg, validation)

    def scorer_row(t: float) -> dict[str, Any]:
        ev = evaluate(cfg, test, labels, t)["primary"]
        return {"threshold": t,
                "f1": ev["f1"], "precision": ev["precision"], "recall": ev["recall"],
                "false_positive_rate": ev["false_positive_rate"],
                "rings_recovered": ev["rings_recovered"],
                "rings_in_test": ev["rings_in_test"]}

    def rival_row(values: dict[str, float]) -> tuple[dict[str, Any], float, str]:
        frozen = _freeze_cutoff(validation, values)
        cut, direction = float(frozen["cutoff"]), str(frozen["direction"])
        read = _read_once(test, values, cut, direction)
        return ({"cutoff": cut, "direction": direction, "f1": read["f1"],
                 "precision": read["precision"], "recall": read["recall"],
                 "false_positive_rate": read["false_positive_rate"]}, cut, direction)

    design_ids = {c.component_id for c in cands if c.split in DESIGN_SPLITS}
    txn_values, _ = transaction_level_scores(txns, graph, design_ids)
    dev_values = {c.component_id: c.raw_signals["device_sharing"] for c in cands}
    txn, txn_cut, txn_dir = rival_row(txn_values)
    dev, dev_cut, dev_dir = rival_row(dev_values)
    score_values = {c.component_id: c.score for c in cands}
    per_type = _per_ring_type_recall(test, labels, {
        "ring_score": (score_values, threshold, ">="),
        "ring_score_f1_rule": (score_values, t_f1, ">="),
        "transaction_level": (txn_values, txn_cut, txn_dir),
        "shared_device_only": (dev_values, dev_cut, dev_dir),
    })

    return {
        "seed": seed,
        "dataset_difficulty": difficulty,
        "admission": "PASS",
        "ring_score": scorer_row(threshold),
        "ring_score_f1_rule": scorer_row(t_f1),
        "transaction_level": txn,
        "shared_device_only": dev,
        "per_ring_type": per_type,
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


RIVALS = ("transaction_level", "shared_device_only")
PER_TYPE_METHODS = ("ring_score", "ring_score_f1_rule") + RIVALS


def _wins(ours: list[float], theirs: list[float]) -> dict[str, int]:
    out = {"ring_score_wins": 0, "rival_wins": 0, "ties": 0}
    for a, b in zip(ours, theirs):
        out["ring_score_wins" if a > b else "rival_wins" if b > a else "ties"] += 1
    return out


def _recovery(rows: list[dict[str, Any]], key: str) -> list[float]:
    return [r[key]["rings_recovered"] / r[key]["rings_in_test"]
            for r in rows if r.get(key) and r[key]["rings_in_test"]]


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [r for r in rows if r["ring_score"] is not None]
    f1_rule = [r for r in scored if r.get("ring_score_f1_rule")]
    ring_f1 = [r["ring_score"]["f1"] for r in scored]

    head = {"rule": "both sides at their validation-F1 cutoff"}
    for rival in RIVALS:
        both = [r for r in f1_rule if r.get(rival)]
        head[f"vs_{rival}"] = _wins([r["ring_score_f1_rule"]["f1"] for r in both],
                                    [r[rival]["f1"] for r in both])

    pooled: dict[str, dict[str, int]] = {}
    for r in scored:
        for t in r.get("per_ring_type") or []:
            agg = pooled.setdefault(t["ring_type"], {"n": 0})
            agg["n"] += t["n"]
            for m in PER_TYPE_METHODS:
                if f"{m}_caught" in t:
                    agg[m] = agg.get(m, 0) + t[f"{m}_caught"]
    per_type = []
    for rt in sorted(pooled):
        agg = pooled[rt]
        row: dict[str, Any] = {"ring_type": rt, "n": agg["n"]}
        for m in PER_TYPE_METHODS:
            if m in agg:
                row[f"{m}_recall"] = round(agg[m] / agg["n"], 4) if agg["n"] else None
        per_type.append(row)

    return {
        "n_seeds": len(rows),
        "n_scored": len(scored),
        "difficulty_failures": [r["seed"] for r in rows
                                if r["ring_score"] is None
                                and not str(r.get("admission", "")).startswith("FAIL")],
        "admission_failures": [r["seed"] for r in rows
                               if str(r.get("admission", "")).startswith("FAIL")],
        "ring_score_f1": _spread(ring_f1),
        "ring_recovery_rate": _spread(_recovery(scored, "ring_score")),
        "ring_score_f1_rule_f1": _spread([r["ring_score_f1_rule"]["f1"] for r in f1_rule]),
        "ring_recovery_rate_f1_rule": _spread(_recovery(f1_rule, "ring_score_f1_rule")),
        **{f"{rival}_f1": _spread([r[rival]["f1"] for r in scored if r.get(rival)])
           for rival in RIVALS},
        "head_to_head": head,
        "per_ring_type_pooled": per_type,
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
            why = "admission" if str(r.get("admission", "")).startswith("FAIL") else "dataset"
            print(f"seed {seed:>4}  {why} check failed -- not scored")
        else:
            print(f"seed {seed:>4}  ring_score F1 {r['ring_score']['f1']:.4f} "
                  f"rings {r['ring_score']['rings_recovered']}/{r['ring_score']['rings_in_test']}"
                  f"  | F1 rule {r['ring_score_f1_rule']['f1']:.4f}"
                  f"  transaction_level {r['transaction_level']['f1']:.4f}"
                  f"  shared_device {r['shared_device_only']['f1']:.4f}")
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
