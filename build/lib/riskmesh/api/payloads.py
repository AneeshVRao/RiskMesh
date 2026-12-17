"""Builds every response body. Stdlib only -- no FastAPI import here.

This is the wire contract. Keeping it framework-free means the shapes the four
UI pages depend on can be tested directly, without starting a server, and the
route layer stays thin enough to be obviously correct.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import audit, bands
from .artifacts import SIGNAL_ORDER, Artifacts

DEFAULT_SPLIT = "test"

# Which filed defect zeroed each signal's weight, for the Investigator's
# per-signal bug-attribution note. ip_sharing was RISK-001's own finding;
# instrument_sharing and merchant_concentration were zeroed later, by the
# Phase 11 weight-search re-freeze folding in RISK-004's and RISK-002's
# direction (weight_search_protocol.md, "D_drop_flagged" folded into
# `Config()._default_weights()`) -- not RISK-001, which never touched them.
# A signal reading weight 0 that is not in this map is a new, unmapped case:
# check bugs.md for which RISK item zeroed it and add it here rather than
# defaulting to a bug number that would misattribute it.
ZERO_WEIGHT_RISK_NOTES = {
    "ip_sharing": "RISK-001",
    "instrument_sharing": "RISK-004",
    "merchant_concentration": "RISK-002",
}


def _envelope(arts: Artifacts) -> dict:
    return {"config_fingerprint": arts.fingerprint, "band": arts.band}


def _action(arts: Artifacts, comp: dict) -> str:
    b = arts.band
    return bands.action_for(comp["score"], b["t_lo"], b["t_hi"])


def _ranked(arts: Artifacts, split: str) -> list[dict]:
    return sorted(arts.in_split(split), key=lambda c: -c["score"])


# --- GET /rings -----------------------------------------------------------
def rings(arts: Artifacts, split: str = DEFAULT_SPLIT,
          action: str | None = None, show_labels: bool = True) -> dict:
    ranked = _ranked(arts, split)
    items = []
    for i, c in enumerate(ranked, start=1):
        act = _action(arts, c)
        if action and act != action:
            continue
        items.append({
            "component_id": c["component_id"],
            "rank": i,
            "score": c["score"],
            "action": act,
            "size": c["size"],
            "n_txns": c["n_txns"],
            "exposure": c["exposure"],
            "label": (c["ring_id"] or (c["cluster_type"] or None)) if show_labels else None,
            "is_positive": c["is_positive"] if show_labels else None,
            # has_family comes from the cluster ground truth, so it is a label.
            "has_family": c["has_family"] if show_labels else None,
        })
    return {**_envelope(arts), "split": split, "count": len(items),
            "total_in_split": len(ranked), "rings": items}


# --- GET /rings/{id} ------------------------------------------------------
def ring(arts: Artifacts, component_id: str, show_labels: bool = True) -> dict | None:
    c = arts.by_id.get(component_id)
    if c is None:
        return None
    ranked = _ranked(arts, c["split"])
    position = next(i for i, r in enumerate(ranked, start=1)
                    if r["component_id"] == component_id)
    return {
        **_envelope(arts),
        "component_id": component_id,
        "split": c["split"],
        "score": c["score"],
        "action": _action(arts, c),
        "rank": {"position": position, "of": len(ranked)},
        "summary": {
            "size": c["size"], "n_txns": c["n_txns"], "exposure": c["exposure"],
            "ring_id": c["ring_id"] if show_labels else None,
            "is_positive": c["is_positive"] if show_labels else None,
            "has_family": c["has_family"] if show_labels else None,
        },
    }


# --- comparison helpers ---------------------------------------------------
_INT = re.compile(r"-?\d+")


def _facts(comp: dict, show_labels: bool = True) -> dict:
    """Comparison-panel fields, read out of the frozen signal details.

    The detail strings are the scorer's own words; parsing them here beats
    recomputing anything, and keeps this a pure reshape.
    """
    sig = comp["signals"]
    burst_raw = int(sig["temporal_burst"]["raw"])
    m = _INT.findall(sig["temporal_burst"]["detail"])
    burst_of = int(m[1]) if len(m) > 1 else comp["size"]
    return {
        "component_id": comp["component_id"],
        "label": (comp["ring_id"] or (comp["cluster_type"] or None)) if show_labels else None,
        "score": comp["score"],
        "accounts": comp["size"],
        "median_account_age_days": int(sig["account_newness"]["raw"]),
        "burst": f"{burst_raw}/{burst_of}",
        "burst_fraction": round(burst_raw / max(1, burst_of), 4),
        # NOT "distinct IPs" -- ip_sharing_raw is the largest number of accounts
        # sharing any ONE ip. 1 means every account had its own; 6 means all six
        # sat behind one router. That contrast is the ring/household tell.
        "max_accounts_per_ip": int(sig["ip_sharing"]["raw"]),
        "shared_instruments": int(sig["instrument_sharing"]["raw"]),
        "refund_rate": sig["failure_refund_rate"]["raw"],
        "exposure": comp["exposure"],
    }


# --- GET /rings/{id}/evidence --------------------------------------------
LABEL_FIELDS = ("ring_id", "is_positive", "has_family")


def _audit_view(records: list[dict], show_labels: bool) -> list[dict]:
    """Audit records as served. Records written before the RM-N5 fix may still
    hold labels in their snapshot; label-hidden mode strips them on the way out
    (the log itself is append-only and is not rewritten)."""
    if show_labels:
        return records
    out = []
    for rec in records:
        snap = rec.get("evidence_snapshot") or {}
        summ = snap.get("summary")
        if isinstance(summ, dict) and any(k in summ for k in LABEL_FIELDS):
            rec = {**rec, "evidence_snapshot": {
                **snap, "summary": {k: v for k, v in summ.items()
                                    if k not in LABEL_FIELDS}}}
        out.append(rec)
    return out

def evidence(arts: Artifacts, component_id: str, show_labels: bool = True,
             audit_path: Path | None = None) -> dict | None:
    c = arts.by_id.get(component_id)
    if c is None:
        return None
    weights = arts.weights

    signals = []
    for name in SIGNAL_ORDER:
        s = c["signals"][name]
        w = weights.get(name, 0.0)
        entry = {
            "name": name,
            "raw": s["raw"],
            "normalized": s["normalized"],
            "weight": w,
            "contribution": bands.contribution(w, s["normalized"]),
            "detail": s["detail"],
            "weighted": w > 0,
        }
        if w == 0:
            # Never filtered out. A zero-weighted signal is a finding, not an
            # absence -- mapped to whichever RISK item actually zeroed it,
            # not a single hardcoded label (see ZERO_WEIGHT_RISK_NOTES above).
            entry["note"] = ZERO_WEIGHT_RISK_NOTES.get(name, "unmapped-zero-weight")
        signals.append(entry)
    signals.sort(key=lambda s: (-s["contribution"], s["name"]))

    subject = _facts(c, show_labels)
    # The peer is chosen by opposite ground-truth label (bands.select_peer), so
    # showing it at all tells the analyst the subject's label. Label-hidden mode
    # therefore serves no comparison.
    peer_row = bands.select_peer(c, arts.in_split(c["split"])) if show_labels else None
    comparison = None
    if peer_row is not None:
        peer = _facts(peer_row, show_labels)
        peer["action"] = _action(arts, peer_row)
        subject["action"] = _action(arts, c)
        comparison = {
            "subject": subject,
            "peer": peer,
            "peer_rule": bands.PEER_RULE,
            "separating_fields": bands.separating_fields(subject, peer),
        }

    base = ring(arts, component_id, show_labels) or {}
    return {
        **base,
        "decomposition": {
            "score": c["score"],
            "headroom": round(1.0 - c["score"], 6),
            "signals": signals,
        },
        "graph": arts.graph(component_id) or {"accounts": [], "nodes": [], "edges": []},
        "comparison": comparison,
        "audit": _audit_view(audit.tail(component_id, path=audit_path or audit.LOG),
                             show_labels),
    }


# --- GET /metrics ---------------------------------------------------------
def metrics(arts: Artifacts) -> dict:
    ev = arts.json["eval_report.json"]["primary"]
    ho = arts.json["abstention_policy.json"]["held_out"]
    by = ho["by_action_and_label"]
    return {
        **_envelope(arts),
        "triage": {
            "allow": ho["actions"]["allow"],
            "review": ho["actions"]["review"],
            "escalate": ho["actions"]["escalate"],
            "review_rate": ho["review_rate"],
            "n_components": ho["n_components"],
        },
        "narration": {
            "escalate": (
                f"all {ho['actions']['escalate']} are true rings"
                if by["escalate_negative"] == 0 else
                f"{by['escalate_positive']} of {ho['actions']['escalate']} are "
                f"true rings, {by['escalate_negative']} false positive"
                f"{'s' if by['escalate_negative'] != 1 else ''}"
            ),
            "review": f"{by['review_negative_family']} households, "
                      f"{by['review_positive']} rings",
            "allow": f"{by['allow_positive_missed']} rings missed",
        },
        "cost": {
            "expected_loss": ho["expected_loss"],
            "binary_baseline": ho["binary_baseline_same_rows"]["expected_loss"],
            "delta": ho["loss_delta_vs_binary"],
        },
        "quality": {
            "precision": ev["precision"], "recall": ev["recall"],
            "f1": ev["f1"], "false_positive_rate": ev["false_positive_rate"],
            "rings_recovered": ev["rings_recovered"],
            "rings_in_test": ev["rings_in_test"],
            "escalated_false_positives": by["escalate_negative"],
        },
    }


SWEEP_GRID = tuple(i / 100.0 for i in range(101))


def _sweep_row(rows: list[dict], t: float, costs: dict) -> dict:
    """Confusion counts and the six PRD-named columns at one threshold `t`,
    over already-frozen component scores -- no rescoring, just bucketing the
    scores already on disk (components.csv) at a different cutoff."""
    tp = sum(1 for c in rows if c["score"] >= t and c["is_positive"])
    fp = sum(1 for c in rows if c["score"] >= t and not c["is_positive"])
    tn = sum(1 for c in rows if c["score"] < t and not c["is_positive"])
    fn = sum(1 for c in rows if c["score"] < t and c["is_positive"])
    n = len(rows)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    reviews = tp + fp
    review_cost = reviews * costs["manual_review"]
    loss = fn * costs["false_negative"] + fp * costs["false_positive"] + review_cost
    return {
        "threshold": round(t, 2),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "false_positive_count": fp,
        "false_positive_rate": round(fp / (fp + tn), 4) if (fp + tn) else 0.0,
        "false_negative_count": fn,
        "false_negative_rate": round(fn / (fn + tp), 4) if (fn + tp) else 0.0,
        "manual_reviews": reviews,
        "manual_review_rate": round(reviews / n, 4) if n else 0.0,
        "expected_loss": round(loss, 2),
    }


def _threshold_sweep(arts: Artifacts) -> dict:
    """PRD False-Positive Cost Model -> Threshold Analysis: 'multiple operating
    thresholds', each with precision, recall, FP count/rate, FN count/rate,
    manual reviews, and expected loss.

    Distinct from `ladder` below: the ladder compares POLICIES (flag nothing /
    flag everything / binary / three-way); this sweeps one threshold grid so a
    reader can see how the six named columns move as the cutoff moves. Both
    answer different questions and both are kept.

    Computed on VALIDATION only (G2) -- the test split is never read here, or
    anywhere else in this sweep. `selected` marks the threshold the pipeline
    actually froze (out/threshold.json), so the operating point the system
    ships is visible inside the sweep, not just alongside it.
    """
    validation = arts.in_split("validation")
    selected = arts.json["threshold.json"]["threshold"]
    costs = arts.costs
    grid = [
        {**_sweep_row(validation, t, costs),
         "selected": round(t, 2) == round(selected, 2)}
        for t in SWEEP_GRID
    ]
    return {
        "computed_on": "validation",
        "n_components": len(validation),
        "selected_threshold": selected,
        "grid": grid,
    }


# --- GET /threshold-analysis ---------------------------------------------
def threshold_analysis(arts: Artifacts) -> dict:
    ab = arts.json["abstention_policy.json"]
    ho, res, costs = ab["held_out"], ab["result"], ab["costs"]
    ev = arts.json["eval_report.json"]["primary"]
    n = ho["n_components"]
    positives = ev["tp"] + ev["fn"]
    negatives = ev["tn"] + ev["fp"]

    # Bounds, not policy: the two ends of the ladder the UI draws.
    flag_nothing = round(positives * costs["false_negative"], 2)
    flag_everything = round(negatives * costs["false_positive"]
                            + n * costs["manual_review"], 2)
    return {
        **_envelope(arts),
        "costs": costs,
        "ladder": [
            {"policy": "flag_nothing", "expected_loss": flag_nothing,
             "detail": f"{positives} rings absorbed"},
            {"policy": "flag_everything", "expected_loss": flag_everything,
             "detail": "100% review rate"},
            {"policy": "binary", "expected_loss":
                ho["binary_baseline_same_rows"]["expected_loss"],
             "detail": f"threshold {arts.json['threshold.json']['threshold']}"},
            {"policy": "three_way", "expected_loss": ho["expected_loss"],
             "detail": f"band {res['t_lo']} / {res['t_hi']}"},
        ],
        "sweep": _threshold_sweep(arts),
        "comparison": {
            "binary": ho["binary_baseline_same_rows"],
            "three_way": {"expected_loss": ho["expected_loss"],
                          "actions": ho["actions"],
                          "review_rate": ho["review_rate"],
                          **ho["escalate_tier_metrics"]},
        },
        "search": {
            "bands_considered": res["bands_considered"],
            "bands_refused_by_coverage": res["bands_refused_by_coverage"],
            "max_review_rate_gate": res["max_review_rate_gate"],
            "panel_verdict": res["panel_verdict"],
            "selected_on": res["selected_on"],
            "validation_expected_loss": ho["validation_expected_loss_for_reference"],
        },
        "sensitivity": ho["d3_sensitivity"],
        "sample_variance_note": ho["sample_variance_note"],
    }


# --- GET /benchmark -------------------------------------------------------
def benchmark(arts: Artifacts) -> dict:
    ev = arts.json["eval_report.json"]
    integ = arts.json["integrity_report.json"]
    nt = integ["non_triviality"]
    wp = arts.json["weight_policy.json"]
    return {
        **_envelope(arts),
        "primary": ev["primary"],
        "secondary": ev["secondary"],
        "ground_truth_rule": ev["ground_truth_rule"],
        "split": {
            "boundaries": ev["split_boundaries"],
            "per_split": integ["split"]["per_split"],
            "transactions_per_split": integ["temporal_coverage"]["transactions_per_split"],
            "strategy": integ["split"]["strategy"],
        },
        "panel": {
            "verdict": nt["verdict"],
            "checks": nt["checks"],
            "computed_on": nt["computed_on"],
            "positives_below_max_negative": nt["positives_below_max_negative"],
            "hard_negatives_inside_positive_range":
                nt["hard_negatives_inside_positive_range"],
        },
        "single_signal_max_f1": nt["single_signal_max_f1"],
        # PRD rows 63 and 70. Served verbatim: these two records exist to be
        # read as written, and a payload builder that reshaped them would be a
        # place for the uncomfortable rows to quietly go missing.
        "baselines": arts.json["baselines.json"],
        # Recall by injected ring type for the two rows shown side by side on
        # the Benchmark tab (ring_score, transaction_level) -- the aggregate
        # F1/recall above hides that transaction_level's edge is precision,
        # not recall, and that it has no signature at all for device-sharing
        # rings (deferred_decisions.md D5). Sourced from the same frozen
        # baselines.json, not recomputed.
        "per_ring_type_recall": arts.json["baselines.json"]["per_ring_type_recall"],
        "ablations": arts.json["ablations.json"],
        # PRD "Metric Uncertainty" (Should-have). Reporting only -- see
        # evaluate.bootstrap_ci()'s docstring: resampling the already-read
        # test split at its already-frozen threshold selects nothing.
        "bootstrap_ci": arts.json["bootstrap_ci.json"],
        "weight_search": {
            # RM-H2: the dataset-difficulty check and the model-admission rule
            # are two separate things now; serve both, plus the frozen winner
            # so the UI never has to assume which policy won.
            "admission_rule": wp["admission_rule"],
            "dataset_difficulty": wp["dataset_difficulty"],
            "winner": wp["winner"],
            "winner_threshold": wp["winner_threshold"],
            "candidates": [
                {"policy": c["policy"],
                 "panel_verdict": c["panel_verdict"],
                 "positives_below_max_negative": c["positives_below_max_negative"],
                 "hard_negatives_inside_positive_range":
                     c["hard_negatives_inside_positive_range"],
                 "feasible": c["feasible"],
                 "expected_loss": c.get("expected_loss"),
                 "refused_by": c.get("refused_by"),
                 "reason": c.get("reason")}
                for c in wp["candidates"]
            ],
        },
        "reproducibility": integ["reproducibility"],
    }
