"""PRD rows 63 and 70 -- baseline sanity checks and leave-one-group-out ablation.

Both tables answer the same reviewer's question from opposite sides. The
baselines ask *would something much simpler have worked?*; the ablation asks
*which parts of this are load-bearing?* A benchmark that reports neither is
asserting its own value rather than showing it.

The protocol is the one the rest of Tier 0 already uses and is not relaxed here:
every configuration selects its own cutoff on **validation only**, freezes it,
and reads test exactly once. Twelve configurations, twelve independent freezes.
Reusing one configuration's threshold on another would silently leak the
comparison, which is why `_freeze_cutoff()` and `select_threshold()` both take
validation rows as their entire input and assert it.

Written after `implementation_plan.md` recorded what would be reported whichever
way the numbers land -- including the two readings that would be uncomfortable.
Nothing here re-selects a weight, threshold or band from a held-out read.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

from .config import SIGNALS, Config
from .costmodel import _renormalised, derive_costs, rescore
from .errors import DesignSplitViolation, InvariantViolation
from .evaluate import (
    Candidate,
    TestSplitViolation,
    best_f1_with_direction,
    confusion,
    prf,
    ring_recovery,
    score_at,
    select_threshold,
)
from .generate import Label, Txn
from .graph import Graph

DESIGN_SPLITS = ("train", "validation")

# Where the Tier 2/3 protocol freezes live. PRD baselines 6 and 7 ("XGBoost
# scorer, if Tier 2 is completed" / "GNN scorer, if Tier 3 is completed") are
# sourced verbatim from these -- never refit, never re-scored. They were
# produced by their own freeze stages (`riskmesh/freeze.py xgboost|graphsage`),
# not by this module.
EXPERIMENTS_DIR = Path(__file__).resolve().parent.parent / "experiments"

# Naive per-transaction rule for the transaction-level baseline. Raw fields on
# the transaction itself; no shared-attribute counts, nothing from the graph.
TXN_LEVEL_AMOUNT_PERCENTILE = 0.95
TXN_LEVEL_YOUNG_ACCOUNT_DAYS = 30

# The PRD names five feature groups. Mapped onto the eight signals as a
# PARTITION -- every signal belongs to exactly one group, so "full minus each
# group in turn" covers the whole scorer with no signal ablated twice or never.
# The split is structural (what accounts share) against behavioural (how
# accounts act); merchant_concentration sits on the behavioural side because it
# describes where the money went, not what two accounts have in common. That is
# a grouping choice and is called one.
ABLATION_GROUPS: dict[str, tuple[str, ...]] = {
    "device": ("device_sharing",),
    "ip": ("ip_sharing",),
    "instrument": ("instrument_sharing", "instrument_pool_concentration"),
    "temporal": ("temporal_burst",),
    "behavioral_refund": ("failure_refund_rate", "account_newness",
                          "merchant_concentration"),
}


def _assert_partition() -> None:
    covered: list[str] = []
    for group in ABLATION_GROUPS.values():
        covered.extend(group)
    if sorted(covered) != sorted(SIGNALS):
        raise ValueError(
            f"ABLATION_GROUPS is not a partition of SIGNALS: covered={sorted(covered)}, "
            f"signals={sorted(SIGNALS)}. A signal in no group is never ablated and a "
            f"signal in two is ablated twice; either way the table lies about coverage."
        )


_assert_partition()


# --------------------------------------------------------------------------
# shared protocol
# --------------------------------------------------------------------------


def _hard_negative_view(cands: list[Candidate]) -> list[Candidate]:
    """Positives, plus only the negatives that carry a family cluster.

    Separating rings from unrelated background accounts is the easy half of the
    problem. Reporting it alongside the full-negative view keeps the gap between
    the two visible rather than implied.
    """
    return [c for c in cands if c.is_positive or c.has_family]


def _freeze_cutoff(validation: list[Candidate],
                   values: dict[str, float]) -> dict[str, float | str | int]:
    """Best cutoff AND direction on VALIDATION only.

    Takes validation rows as its whole input and asserts it, in the same shape
    as `select_threshold()` -- there is no parameter through which test data
    could reach it.

    Both directions, not just `>=`. RISK-001 is exactly the bug where a
    one-directional sweep reported an inverted signal as useless: `ip_sharing`
    is inverted in this benchmark, because a ring keeps separate IPs while a
    household shares the router. Sweeping one direction would report the
    shared-IP baseline as far weaker than it honestly is, which flatters the
    system it is meant to challenge.
    """
    if not all(c.split == "validation" for c in validation):
        raise DesignSplitViolation(
            "_freeze_cutoff received non-validation candidates -- "
            "this would be cutoff fitting on held-out data")
    f1, direction, cut = best_f1_with_direction(
        [values[c.component_id] for c in validation],
        [c.is_positive for c in validation],
    )
    return {"cutoff": round(cut, 6), "direction": direction,
            "validation_f1": f1, "validation_components": len(validation)}


def _read_once(test: list[Candidate], values: dict[str, float],
               cutoff: float, direction: str) -> dict[str, float | int | str]:
    """Apply a frozen cutoff to the held-out split. Selects nothing.

    Carries its own `cutoff`/`direction` in the returned dict -- a metric with
    no operating point attached is not interpretable on its own, and that gap
    is exactly what let an F1 measured at one operating point get paired with
    an expected loss measured at another (coordinator correction, Task 7).

    Named `cutoff`, not `threshold`, to match every row this feeds (the five
    value-swept baselines and `ring_score`) -- all five already report their
    operating point under a row-level `cutoff` field, a naming choice that
    predates this fix. The Tier 3 (GraphSAGE) row uses `threshold` instead,
    at both row level and inside its own `held_out`, because it is built
    entirely from graphsage_protocol.md's own vocabulary
    (`winner_threshold`), not from this function. Two names for what is, in
    both cases, "the value a score is compared against to decide flag/no-flag"
    -- kept as two names rather than unified, so this table's five long-
    standing rows are not renamed as a side effect of this fix, and each row
    is at least internally consistent between its row-level field and its
    nested one.
    """
    if not all(c.split == "test" for c in test):
        raise TestSplitViolation("_read_once got non-test candidates")
    flags = [
        (values[c.component_id] >= cutoff if direction == ">="
         else values[c.component_id] <= cutoff, c.is_positive)
        for c in test
    ]
    counts = confusion(flags)
    return {**counts, **prf(counts), "cutoff": cutoff, "direction": direction}


# --------------------------------------------------------------------------
# row 63 -- baselines
# --------------------------------------------------------------------------


def random_scores(cfg: Config, cands: list[Candidate]) -> dict[str, float]:
    """A score per component from a generator keyed on the component id.

    Keyed rather than drawn from one stream on purpose: a stream would make the
    result depend on iteration order, and this file has to reproduce
    byte-for-byte like every other artifact.
    """
    return {c.component_id: random.Random(f"{cfg.seed}:{c.component_id}").random()
            for c in cands}


def transaction_level_scores(
    txns: list[Txn], graph: Graph, design_ids: set[str],
    young_days: int = TXN_LEVEL_YOUNG_ACCOUNT_DAYS,
) -> tuple[dict[str, float], float]:
    """Fraction of a component's transactions that a naive per-transaction rule flags.

    The control that matters most, because it is the one a reviewer asks first:
    *would a transaction-level model have found these anyway?* A transaction is
    flagged when it is a refund or a failure, or its amount is at or above the
    95th percentile, or the account is young. Every input is a field on the
    transaction itself -- no shared-attribute counts, nothing from the graph
    beyond which transactions are being averaged over.

    The amount percentile is computed on **train+validation transactions only**.
    Taking it over the whole stream would leak the held-out split's amount
    distribution into the baseline, which is the same mistake as fitting a
    threshold on test, one layer down.
    """
    design_accounts: set[str] = set()
    for comp in graph.components:
        if comp.component_id in design_ids:
            design_accounts |= comp.accounts

    amounts = sorted(t.amount for t in txns if t.account_id in design_accounts)
    if not amounts:
        raise ValueError("no design transactions -- the amount cutoff is undefined")
    cutoff = amounts[min(len(amounts) - 1,
                         int(TXN_LEVEL_AMOUNT_PERCENTILE * (len(amounts) - 1)))]

    scores: dict[str, float] = {}
    for comp in graph.components:
        flagged = sum(
            1 for t in comp.txns
            if t.is_refund or t.status == "failed" or t.amount >= cutoff
            or t.account_age_days <= young_days
        )
        scores[comp.component_id] = round(flagged / max(1, len(comp.txns)), 6)
    return scores, round(cutoff, 2)


AGE_CUT_SENSITIVITY = (10, 20, 30, 45, 60, 90, 180)


def age_cut_sensitivity(txns: list[Txn], graph: Graph, design_ids: set[str],
                        validation: list[Candidate]) -> dict[str, float]:
    """Validation F1 of the transaction-level rule at several account-age cuts.

    30 days was fixed in `implementation_plan.md` before any of this ran, but a
    constant sitting neatly between two classes invites the question anyway.
    Answered on VALIDATION rows only, so it costs no held-out read and cannot
    become a back door to tuning the baseline on test.
    """
    out: dict[str, float] = {}
    for days in AGE_CUT_SENSITIVITY:
        values, _ = transaction_level_scores(txns, graph, design_ids, young_days=days)
        out[str(days)] = float(_freeze_cutoff(validation, values)["validation_f1"])
    return out


def _read_frozen(name: str) -> dict:
    """Read a frozen protocol record from experiments/ verbatim.

    Not a rescore, not a refit: these files were produced by their own freeze
    stage and are read here exactly as they sit on disk.
    """
    return json.loads((EXPERIMENTS_DIR / name).read_text(encoding="utf-8"))


def _tier2_xgboost_row() -> dict:
    """PRD baseline 6: 'XGBoost scorer, if Tier 2 is completed'.

    Sourced verbatim from `xgboost_policy.json`. Before the RM-H2 fix the old
    combined gate refused every XGBoost candidate for separating the classes
    TOO well, so this row rendered as an explicit refusal. The dataset check
    and the model-admission rule are now separate (see costmodel.py), so a
    winner can exist; when it does, its own frozen held-out block is reported
    here exactly like the Tier 3 row. When none is admitted the row still
    renders as an explicit refusal (G5) -- never dropped, never given a
    fabricated metric.
    """
    xg = _read_frozen("xgboost_policy.json")
    base = {
        "baseline": "xgboost_scorer",
        "tier": 2,
        "protocol": "xgboost_protocol.md",
        "source": "experiments/xgboost_policy.json",
        "uses_graph": "no (tabular signals only)",
        "description": "XGBoost over the same eight signals, held to the same "
                       "model-admission rule as the weight search.",
        "candidates_tried": len(xg["candidates"]),
        "infeasible": xg["infeasible"],
        "refusal_reasons": {
            c["policy"]: {"refused_by": c["refused_by"], "reason": c["reason"]}
            for c in xg["candidates"] if not c.get("feasible")
        },
        "held_out_hard_negatives_only": None,
    }
    if xg["winner"] is None:
        return {
            **base,
            "feasible": False,
            "status": "refused -- no feasible candidate, no held-out read taken",
            "held_out": None,
        }
    ho = xg["held_out"]
    return {
        **base,
        "feasible": True,
        "status": "admitted -- frozen winner read once on the test split",
        "winner": xg["winner"],
        "threshold": xg["winner_threshold"],
        "held_out": {
            "threshold": xg["winner_threshold"],
            "precision": ho["precision"], "recall": ho["recall"], "f1": ho["f1"],
            "false_positive_rate": ho["false_positive_rate"],
            "tp": ho["tp"], "fp": ho["fp"], "tn": ho["tn"], "fn": ho["fn"],
            "expected_loss": ho["expected_loss"],
            "review_rate": ho["review_rate"],
            "rings_recovered": ho["rings_recovered"],
            "rings_in_test": ho["rings_in_test"],
        },
    }


def _tier3_graphsage_row() -> dict:
    """PRD baseline 7: 'GNN scorer, if Tier 3 is completed'.

    graphsage_protocol.md's winner (G2_two_layer) is fed here verbatim from
    its own frozen `held_out` block. Tier 1's own held-out F1 and expected
    loss are attached alongside it under `tier1_reference`, unedited, so a
    reader can compare the two columns directly -- this function does not
    judge which is better.

    `tier1_reference` is `weight_policy.json`'s OWN held_out block (the
    weight search's single permitted read, at ITS cost-selected threshold
    0.10) -- not `baselines.json`'s `ring_score` row, which measures the
    shipped scorer's best F1 at a DIFFERENT, independently validation-swept
    cutoff (0.22). Coordinator correction, Task 7: an earlier version of this
    function paired ring_score's F1 (0.75, cutoff 0.22) with
    weight_policy.json's expected loss (92,263.55, threshold 0.10) -- two
    different operating points presented as one model's numbers. Every value
    below carries the threshold it was measured at, specifically so that
    mistake cannot happen silently again.
    """
    gs = _read_frozen("graphsage_policy.json")
    if gs["winner"] is None:
        raise InvariantViolation(
            "graphsage_policy.json now has no winner -- this row assumes a "
            "feasible Tier 3 candidate exists and must be updated if that changes")
    ho = gs["held_out"]
    wp_ho = _read_frozen("weight_policy.json")["held_out"]
    return {
        "baseline": "gnn_scorer",
        "tier": 3,
        "protocol": "graphsage_protocol.md",
        "source": "experiments/graphsage_policy.json",
        "uses_graph": "fully (GraphSAGE message passing over the component graph)",
        "description": "Hand-rolled GraphSAGE over structural node features "
                       "(node type + degree) -- deliberately not the linear "
                       "scorer's 8 signals.",
        "feasible": True,
        "winner": gs["winner"],
        "winner_hyperparameters": gs["winner_hyperparameters"],
        "threshold": gs["winner_threshold"],
        "held_out": {
            "threshold": gs["winner_threshold"],
            "precision": ho["precision"], "recall": ho["recall"], "f1": ho["f1"],
            "false_positive_rate": ho["false_positive_rate"],
            "tp": ho["tp"], "fp": ho["fp"], "tn": ho["tn"], "fn": ho["fn"],
            "expected_loss": ho["expected_loss"],
            "review_rate": ho["review_rate"],
            "rings_recovered": ho["rings_recovered"],
            "rings_in_test": ho["rings_in_test"],
        },
        # Not computed here: the freeze protocol never split the GraphSAGE
        # held-out read into a hard-negatives-only view the way the five
        # PRD-row-63 baselines above do, and recomputing it would mean
        # re-scoring GraphSAGE's held-out predictions -- exactly the refit
        # this row exists to avoid.
        "held_out_hard_negatives_only": None,
        "tier1_reference": {
            "source": "experiments/weight_policy.json held_out (cost-selected "
                      "operating point, NOT baselines.json's ring_score row)",
            "threshold": wp_ho["threshold"],
            "f1": wp_ho["f1"],
            "expected_loss": wp_ho["expected_loss"],
            "note": "Tier 1's own held-out reading, at its own cost-selected "
                    "threshold, unedited, for direct comparison against the "
                    "row above -- not an assessment of which tier wins.",
        },
    }


def _per_ring_type_recall(
    test: list[Candidate], labels: list[Label],
    scored_baselines: dict[str, tuple[dict[str, float], float, str]],
) -> list[dict]:
    """Recall per injected ring type, for the baselines named in `scored_baselines`.

    Answers the question the bare aggregate F1/recall on the Benchmark tab
    cannot: `ring_score` and `transaction_level` are close on aggregate recall
    but not uniformly so -- `ring_score` sweeps every device-sharing ring
    `transaction_level` misses, because device sharing has no per-transaction
    signature. `deferred_decisions.md` D5 first measured this by hand; this is
    the same computation (test split, each baseline's own frozen cutoff/
    direction, grouped by the majority ring's `ring_type`), made reusable so
    the API and the README stop needing to agree on a hand-copied table.

    `scored_baselines` maps a baseline name to (component_id -> value, cutoff,
    direction) -- exactly the three things `_read_once()` already takes.
    """
    ring_type_by_ring_id = {lb.ring_id: lb.ring_type for lb in labels if lb.ring_id}
    positives = [c for c in test if c.is_positive]
    ring_types = sorted({ring_type_by_ring_id.get(c.ring_id, "") for c in positives})

    rows = []
    for rt in ring_types:
        members = [c for c in positives if ring_type_by_ring_id.get(c.ring_id) == rt]
        row: dict = {"ring_type": rt, "n": len(members)}
        for name, (values, cutoff, direction) in scored_baselines.items():
            caught = sum(
                1 for c in members
                if (values[c.component_id] >= cutoff if direction == ">="
                    else values[c.component_id] <= cutoff)
            )
            row[f"{name}_recall"] = round(caught / len(members), 4) if members else None
            row[f"{name}_caught"] = caught
        rows.append(row)
    return rows


def baseline_report(cfg: Config, txns: list[Txn], graph: Graph,
                    cands: list[Candidate], labels: list[Label]) -> dict:
    """The seven PRD row-63 baselines, each frozen then read once (Tier 2 is
    an explicit refusal row only if no XGBoost candidate is admitted -- G5)."""
    validation = [c for c in cands if c.split == "validation"]
    test = [c for c in cands if c.split == "test"]
    design_ids = {c.component_id for c in cands if c.split in DESIGN_SPLITS}
    txn_level, amount_cutoff = transaction_level_scores(txns, graph, design_ids)

    # Four challengers sweep their own cutoff over observed values. The shipped
    # scorer does NOT -- see below.
    specs: list[tuple[str, str, str, dict[str, float]]] = [
        ("random", "none",
         "A score per component from a seeded generator. The floor any real "
         "detector has to clear.",
         random_scores(cfg, cands)),
        ("shared_device_only", "one rule",
         "Accounts on the most-shared device. The single rule most likely to "
         "make the graph score redundant.",
         {c.component_id: c.raw_signals["device_sharing"] for c in cands}),
        ("shared_ip_only", "one rule",
         "Accounts on the most-shared non-common IP. Inverted in this "
         "benchmark: households share a router, rings do not.",
         {c.component_id: c.raw_signals["ip_sharing"] for c in cands}),
        ("transaction_level", "none",
         f"Fraction of the component's transactions flagged by refund, failure, "
         f"amount >= {amount_cutoff:.2f} (95th pct on design rows), or account "
         f"age <= {TXN_LEVEL_YOUNG_ACCOUNT_DAYS}d.",
         txn_level),
    ]

    rows = []
    cutoffs_by_name: dict[str, tuple[dict[str, float], float, str]] = {}
    for name, graph_use, blurb, values in specs:
        frozen = _freeze_cutoff(validation, values)
        cut, direction = float(frozen["cutoff"]), str(frozen["direction"])
        cutoffs_by_name[name] = (values, cut, direction)
        rows.append({
            "baseline": name,
            "uses_graph": graph_use,
            "description": blurb,
            **frozen,
            "held_out": _read_once(test, values, cut, direction),
            "held_out_hard_negatives_only": _read_once(
                _hard_negative_view(test), values, cut, direction),
        })

    # The shipped scorer is reported at ITS OWN frozen threshold -- select_
    # threshold()'s 0.01 grid, the value in out/threshold.json -- and is not
    # re-swept over observed values like the four challengers above.
    #
    # Two reasons, and the second is the important one. The table's headline row
    # has to be the number the system actually ships, or the Benchmark tab shows
    # two different held-out F1s for one detector. And a sweep over observed
    # values is strictly finer than a 0.01 grid, so granting it to the
    # challengers while holding the incumbent to its shipped freeze errs against
    # the incumbent -- the safe direction for a check whose whole job is to catch
    # this system flattering itself. On this data it costs the shipped row
    # 0.8421 -> 0.8000, and the conclusion does not depend on it either way.
    shipped_threshold, shipped_meta = select_threshold(
        cfg, validation, derive_costs([c for c in cands if c.split in ("train", "validation")]))
    scores = {c.component_id: c.score for c in cands}
    rows.append({
        "baseline": "ring_score",
        "uses_graph": "fully",
        "description": "The shipped weighted score over all eight signals, at "
                       "the threshold frozen in out/threshold.json.",
        "cutoff": shipped_threshold,
        "direction": ">=",
        "validation_f1": shipped_meta["validation_f1_at_threshold"],
        "validation_components": len(validation),
        "cutoff_protocol": "select_threshold() 0.01 grid, lowest validation "
                           "expected loss, as shipped -- not the finer F1 "
                           "value sweep the four challengers get",
        "held_out": _read_once(test, scores, shipped_threshold, ">="),
        "held_out_hard_negatives_only": _read_once(
            _hard_negative_view(test), scores, shipped_threshold, ">="),
    })

    # PRD baselines 6 and 7 -- "if Tier 2/3 is completed", and both tiers are.
    # Sourced verbatim from their own frozen records, never refit or
    # re-scored here. Tier 3's row carries its own Tier 1 comparison
    # (weight_policy.json's held_out, at ITS cost-selected threshold) rather
    # than borrowing this file's ring_score row above -- see
    # _tier3_graphsage_row()'s docstring for why those two must not be mixed.
    rows.append(_tier2_xgboost_row())
    rows.append(_tier3_graphsage_row())

    # Aggregate recall hides that ring_score and transaction_level do not win
    # or lose uniformly across ring types (deferred_decisions.md D5) -- e.g.
    # device-sharing rings, which transaction_level has no signature for at
    # all. Computed only for the two rows a reader is actually shown side by
    # side on the Benchmark tab; each baseline keeps its own frozen
    # cutoff/direction from above, nothing is re-swept.
    per_ring_type_recall = _per_ring_type_recall(test, labels, {
        "ring_score": (scores, shipped_threshold, ">="),
        "transaction_level": cutoffs_by_name["transaction_level"],
    })

    return {
        "measurement": "prd-row-63-baseline-sanity-checks",
        "protocol": (
            "Each baseline sweeps its own cutoff and direction on validation "
            "rows only, freezes both, then reads the held-out split once. "
            "Directions are swept because RISK-001 showed a one-directional "
            "sweep reports an inverted signal as useless."
        ),
        "per_ring_type_recall": per_ring_type_recall,
        "transaction_level_amount_cutoff": amount_cutoff,
        "transaction_level_amount_cutoff_fitted_on": "train+validation",
        "transaction_level_age_cut_days": TXN_LEVEL_YOUNG_ACCOUNT_DAYS,
        "transaction_level_age_cut_sensitivity_validation_f1": age_cut_sensitivity(
            txns, graph, design_ids, validation),
        "baselines": rows,
        "seed": cfg.seed,
        "config_fingerprint": cfg.fingerprint(),
        "python_version": sys.version.split()[0],
    }


# --------------------------------------------------------------------------
# row 70 -- leave-one-group-out ablation
# --------------------------------------------------------------------------


def _one_configuration(cfg: Config, name: str, removed: tuple[str, ...],
                       labels: list[Label]) -> dict:
    """Rescore with a group zeroed, freeze on validation, read test once.

    Weights are RENORMALISED after zeroing, for the reason recorded with the
    temporal ablation: holding the survivors fixed and letting the total fall
    below 1.0 multiplies every score by a constant, which measured against a
    fixed threshold is a change of units rather than an ablation.

    `select_threshold()` itself is used -- the audited function, not a private
    copy -- so "same protocol as the shipped model" is literally true. The
    ablated scorers are weighted sums on the same [0, 1] scale and in the same
    orientation, so nothing about them needs the baselines' value sweep.
    """
    weights = _renormalised({
        s: cfg.weights[s] for s in SIGNALS
        if cfg.weights[s] > 0 and s not in removed
    })
    cands = rescore(cfg, weights)
    validation = [c for c in cands if c.split == "validation"]
    test = [c for c in cands if c.split == "test"]

    costs = derive_costs([c for c in cands if c.split in ("train", "validation")])
    threshold, meta = select_threshold(cfg, validation, costs)
    held = score_at(test, threshold)
    hard = score_at(_hard_negative_view(test), threshold)

    return {
        "group": name,
        "signals_removed": list(removed),
        "weight_removed": round(sum(cfg.weights[s] for s in removed), 4),
        "weights": {s: round(w, 4) for s, w in weights.items()},
        "threshold": threshold,
        "threshold_selected_on": "validation",
        "validation_f1": meta["validation_f1_at_threshold"],
        "held_out": {**held, **ring_recovery(cfg, test, labels, threshold)},
        "held_out_hard_negatives_only": hard,
    }


def ablation_report(cfg: Config, labels: list[Label]) -> dict:
    """Full model against each feature group removed, one at a time.

    The full row goes through the same `rescore` path as the ablated ones rather
    than reusing the pipeline's candidates, so a difference between rows can only
    come from the weights.
    """
    rows = [_one_configuration(cfg, "full", (), labels)]
    for group, removed in ABLATION_GROUPS.items():
        rows.append(_one_configuration(cfg, group, removed, labels))

    full = rows[0]["held_out"]
    for row in rows[1:]:
        row["delta_f1"] = round(row["held_out"]["f1"] - full["f1"], 4)
        row["delta_hard_negative_f1"] = round(
            row["held_out_hard_negatives_only"]["f1"]
            - rows[0]["held_out_hard_negatives_only"]["f1"], 4)
        row["identical_to_full"] = (
            row["weights"] == rows[0]["weights"]
            and row["held_out"] == full
        )

    return {
        "measurement": "prd-row-70-leave-one-group-out-ablation",
        "protocol": (
            "Each configuration zeroes one feature group, renormalises the "
            "survivors, selects its own threshold on validation rows only via "
            "select_threshold(), then reads the held-out split once. Six "
            "configurations, six independent freezes."
        ),
        "grouping": {g: list(s) for g, s in ABLATION_GROUPS.items()},
        "grouping_note": (
            "A partition of the eight signals: structural (what accounts share) "
            "against behavioural (how accounts act). Asserted at import."
        ),
        "configurations": rows,
        "seed": cfg.seed,
        "config_fingerprint": cfg.fingerprint(),
        "python_version": sys.version.split()[0],
    }
