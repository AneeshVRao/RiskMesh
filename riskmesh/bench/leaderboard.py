"""Aggregate result records into a leaderboard (roadmap M1).

Every number is a mean over seeds with sd and a 95% t-interval. Seeds whose
dataset failed the difficulty check are counted as skipped and never
averaged in. The shipped-model rule reads validation numbers only.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any

from .stats import summary, wins

TEST_METRICS = ("ring_recovery_rate", "f1", "pr_auc", "false_positive_rate",
                "review_rate", "expected_cost")


def _key(r: dict[str, Any]) -> tuple[str, str, str]:
    return r["dataset"], r["capacity"], r["detector"]


def aggregate(records: list[dict[str, Any]], reference: str = "hand_weighted") -> dict[str, Any]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        groups[_key(r)].append(r)
    ref_by = {(r["dataset"], r["capacity"], r["seed"]): r for r in records
              if r["detector"] == reference and r.get("status") == "ok"}

    rows = []
    for (dataset, capacity, detector), recs in sorted(groups.items()):
        ok = [r for r in recs if r.get("status") == "ok"]
        row: dict[str, Any] = {
            "dataset": dataset, "capacity": capacity, "detector": detector,
            "family": recs[0].get("family"), "complexity": recs[0].get("complexity"),
            "n_seeds": len(recs), "n_scored": len(ok),
            "n_skipped_dataset": sum(1 for r in recs if r.get("status") in
                                     ("dataset_difficulty_failed", "dataset_failed")),
            "n_error": sum(1 for r in recs if r.get("status") == "error"),
            "n_refused": sum(1 for r in recs if r.get("status") == "refused"),
            "n_unavailable": sum(1 for r in recs if r.get("status") == "unavailable"),
            "metrics": {m: summary([r["test"].get(m) for r in ok]) for m in TEST_METRICS},
            "validation_expected_loss": summary([r["validation"]["expected_loss"] for r in ok]),
            "per_ring_type": _pooled_types(ok),
        }
        if detector != reference:
            pairs = [(r, ref_by[(dataset, capacity, r["seed"])]) for r in ok
                     if (dataset, capacity, r["seed"]) in ref_by]
            row[f"vs_{reference}"] = {
                m: wins([a["test"][m] for a, _ in pairs], [b["test"][m] for _, b in pairs])
                for m in ("ring_recovery_rate", "f1", "pr_auc")}
        rows.append(row)
    return {"reference": reference, "rows": rows}


def _pooled_types(ok: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Test ring recovery per ring type, pooled over scored seeds."""
    pooled: dict[str, dict[str, int]] = defaultdict(lambda: {"rings": 0, "recovered": 0})
    for r in ok:
        for t, v in (r["test"].get("per_ring_type") or {}).items():
            pooled[t]["rings"] += v["rings"]
            pooled[t]["recovered"] += v["recovered"]
    return {t: {**v, "recovery_rate": round(v["recovered"] / v["rings"], 4)}
            for t, v in sorted(pooled.items()) if v["rings"]}


def shipped_model(records: list[dict[str, Any]], capacity: str,
                  reference: str = "hand_weighted") -> dict[str, Any]:
    """Roadmap section 6 rule, validation numbers only.

    Relative loss = detector's validation expected loss / the reference
    detector's on the same dataset and seed, so datasets with different cost
    scales average fairly. A detector must be admitted on every
    (dataset, seed) the reference was. Lowest mean wins; ties go to the
    lower `complexity`.
    """
    recs = [r for r in records if r["capacity"] == capacity]
    ref = {(r["dataset"], r["seed"]): r["validation"]["expected_loss"] for r in recs
           if r["detector"] == reference and r.get("status") == "ok"}
    if not ref:
        raise ValueError(f"no admitted {reference} records at capacity {capacity}")
    by_det: dict[str, dict[tuple[str, int], dict[str, Any]]] = defaultdict(dict)
    for r in recs:
        if r.get("status") == "ok":
            by_det[r["detector"]][(r["dataset"], r["seed"])] = r
    table = []
    for det, rs in by_det.items():
        if not set(ref) <= set(rs):
            table.append({"detector": det, "eligible": False,
                          "reason": "not admitted on every dataset/seed"})
            continue
        # A seed where the reference's validation loss is 0 cannot form a
        # ratio; it is left out rather than scored as a tie.
        rel = [rs[k]["validation"]["expected_loss"] / ref[k] for k in ref if ref[k]]
        if not rel:
            table.append({"detector": det, "eligible": False,
                          "reason": "reference validation loss is 0 on every seed"})
            continue
        table.append({"detector": det, "eligible": True,
                      "complexity": next(iter(rs.values())).get("complexity", 0),
                      "mean_relative_validation_loss": round(statistics.fmean(rel), 9),
                      "n": len(rel)})
    eligible = [t for t in table if t["eligible"]]
    pick = min(eligible, key=lambda t: (t["mean_relative_validation_loss"], t["complexity"]))
    return {"detector": pick["detector"], "capacity": capacity, "reference": reference,
            "rule": "lowest mean validation expected loss relative to the reference, "
                    "across datasets and seeds; ties to lower complexity; test never read",
            "mean_relative_validation_loss": pick["mean_relative_validation_loss"],
            "table": sorted(table, key=lambda t: t.get("mean_relative_validation_loss", 9e9))}


def _ci(s: dict[str, Any], pct: bool = False) -> str:
    if not s or s.get("mean") is None:
        return "n/a"
    f = (lambda v: f"{100 * v:.1f}") if pct else (lambda v: f"{v:.3f}")
    # Every metric shown is a rate in [0, 1]; a t-interval on few seeds can
    # spill past the bounds, so the display clips it (the JSON keeps it raw).
    lo, hi = max(0.0, s["ci95_low"]), min(1.0, s["ci95_high"])
    return f"{f(s['mean'])} [{f(lo)}, {f(hi)}]"


def to_markdown(agg: dict[str, Any], shipped: dict[str, dict[str, Any]] | None = None) -> str:
    ref = agg["reference"]
    out = ["Each cell: mean over seeds [95% t-interval]. Ring recovery and review "
           "rate in %. Intervals are clipped to the metric's 0-1 range. Wins = seeds where the detector beat "
           f"`{ref}` on ring recovery (wins-losses-ties).", ""]
    by: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in agg["rows"]:
        by[(r["dataset"], r["capacity"])].append(r)
    for (dataset, capacity), rows in sorted(by.items()):
        out.append(f"### {dataset}, capacity `{capacity}`")
        if shipped and capacity in shipped:
            out.append(f"Shipped by the validation-loss rule: **{shipped[capacity]['detector']}**")
        out += ["", "| detector | seeds | ring recovery % | F1 | PR-AUC | FPR | review % | "
                    f"vs {ref} (ring rec.) |",
                "|---|---|---|---|---|---|---|---|"]
        rows = sorted(rows, key=lambda r: -(r["metrics"]["ring_recovery_rate"]["mean"] or -1))
        for r in rows:
            m = r["metrics"]
            w = r.get(f"vs_{ref}", {}).get("ring_recovery_rate")
            ws = f"{w['wins']}-{w['losses']}-{w['ties']}" if w else "reference"
            seeds = f"{r['n_scored']}/{r['n_seeds']}"
            if r["n_refused"] or r["n_unavailable"] or r.get("n_error"):
                seeds += f" ({r['n_refused']} refused, {r['n_unavailable']} unavailable"
                seeds += f", {r['n_error']} errors)" if r.get("n_error") else ")"
            out.append(f"| {r['detector']} | {seeds} | {_ci(m['ring_recovery_rate'], True)} | "
                       f"{_ci(m['f1'])} | {_ci(m['pr_auc'])} | {_ci(m['false_positive_rate'])} | "
                       f"{_ci(m['review_rate'], True)} | {ws} |")
        out.append("")
    out += _type_table(agg, shipped)
    return "\n".join(out)


def _type_table(agg: dict[str, Any], shipped: dict[str, dict[str, Any]] | None,
                capacity: str = "normal") -> list[str]:
    """Ring recovery by ring type at one capacity, pooled over seeds."""
    rows = [r for r in agg["rows"] if r["capacity"] == capacity and r.get("per_ring_type")]
    if not rows:
        return []
    types = sorted({t for r in rows for t in r["per_ring_type"]})
    dets = [r["detector"] for r in rows]
    out = [f"### Ring recovery by ring type, capacity `{capacity}`", "",
           "Recovered / test rings, pooled over scored seeds.", "",
           "| ring type | " + " | ".join(dets) + " |",
           "|---|" + "---|" * len(dets)]
    for t in types:
        cells = []
        for r in rows:
            v = r["per_ring_type"].get(t)
            cells.append(f"{v['recovered']}/{v['rings']} ({100 * v['recovery_rate']:.0f}%)"
                         if v else "-")
        out.append(f"| {t} | " + " | ".join(cells) + " |")
    out.append("")
    return out
