"""Expected-loss weight selection, with the non-triviality panel as a hard gate.

The protocol is described in `weight_search_protocol.md`. In `96ae30f`
("Freeze the weight-search protocol before running any candidate"),
`select_weights()` was a stub that raised
`NotImplementedError("Not run. The protocol is frozen in
weight_search_protocol.md and awaiting confirmation before any candidate is
scored.")` -- the search was structurally prevented from running before the
freeze was confirmed, and that stub is the evidence it worked. The panel gate
was already present in that commit; the two difficulty gates below --
`MIN_HARD_NEGATIVES_IN_RANGE` and `MIN_POSITIVES_BELOW_MAX_NEGATIVE` -- were
not. Both difficulty gates and `select_weights()`'s real body arrived together
in `9cafa71` ("Tighten the weight gate, run the search"), the same commit that
ran the search over the five declared candidates, so no ordering between the
gates and the implementation is provable from history in either direction. The
gates tightened the bar rather than relaxed it, and every candidate was
evaluated under them; there is no evidence they were fitted to results. But an
earlier version of this docstring claimed the gates preceded the
implementation, and that specific claim is not supported by the history --
this paragraph replaces it.

The gate is the point of this module. bugs.md L2 records that held-out F1 rose
from 0.8000 to 0.8889 twice, by two unrelated mechanisms, and that the
non-triviality panel went PASS -> FAIL both times. A metric computed on this
benchmark improves when the model gets better AND when the benchmark gets
easier, and it does not distinguish them. An optimiser will find the second kind
of solution preferentially, because it is cheaper.

Audit RM-H2 (Dec 2026) split the gate in two. The difficulty bounds now
describe the DATASET and are checked once, with the fixed reference scorer
(`dataset_difficulty_check()`, raising `PanelGateFailure` or
`DifficultyGateFailure`). Model candidates -- weight vectors here, XGBoost in
`ml.py`, GraphSAGE in `gnn.py` -- are admitted on validation expected loss
alone, behind a guard against degenerate output (`admit_and_select()`, raising
`ModelAdmissionFailure`). The earlier design applied the dataset bounds to each
candidate's own scores, which refused candidates for separating the classes
well; measured over 31 seeds, the XGBoost model it refused beat the shipped
scorer on every seed. A model's scores cannot make the data easier, so asking
the data question of the model was the wrong question.

Two further guarantees, both structural rather than remembered:

* `select_weights()` takes design candidates and raises if it received anything
  else, the same discipline `select_threshold()` enforces; the threshold sweep
  inside it uses validation rows only.
* `evaluate_frozen_policy()` refuses to touch the test split until the winning
  policy has been written to disk.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from .config import SIGNALS, Config
from .evaluate import Candidate, build_candidates, score_at
from .generate import generate
from .graph import build_graph
from .integrity import non_triviality_panel
from .score import score_all
from .split import assign_splits

DESIGN_SPLIT = "validation"
DESIGN_SPLITS = ("train", "validation")


class DatasetDifficultyFailure(AssertionError):
    """Raised when the DATASET is too easy to be worth evaluating on.

    Checked once per benchmark build, on the fixed reference scorer
    (`Config.weights`), never on a model candidate's own scores. A model's
    scores cannot change the dataset, so they cannot make it easier; asking
    "has this candidate separated the classes too well?" of a model refuses
    exactly the property a better model should have (audit RM-H2).
    """


class PanelGateFailure(DatasetDifficultyFailure):
    """The reference scorer's non-triviality panel did not PASS."""


class DifficultyGateFailure(PanelGateFailure):
    """The panel passed but one of the two absolute difficulty bounds failed.

    The panel's own bounds are the Tier 0 minimums for a dataset to be worth
    evaluating on at all (`positives_below_max_negative >= 0.20`,
    `hard_negative_in_positive_range >= 1`). The two bounds below are
    stricter. Both now describe the data, measured with the reference scorer.
    """


class ModelAdmissionFailure(AssertionError):
    """Raised when a model candidate's validation output is degenerate.

    Two cases, both about the model and neither about the data: (1) fewer than
    `MIN_UNIQUE_PREDICTIONS` distinct validation scores (no discrimination at
    all), and (2) no threshold catches at least one validation ring while
    keeping validation FPR within `MAX_VALIDATION_FPR` (the only way it finds
    rings is by flagging nearly everything).
    """


class PolicyNotFrozen(AssertionError):
    """Raised when the held-out split is read before a policy is on disk."""


class DesignSplitViolation(AssertionError):
    """Raised when a design-only selection function receives a test row.

    Subclasses AssertionError so it is still caught by callers (and tests) that
    check for the bare assert this replaced; the guard now also fires under
    `python -O`, which strips `assert` statements.
    """


# --------------------------------------------------------------------------
# feasibility constraints
# --------------------------------------------------------------------------

# Two absolute bounds, on top of the panel verdict. Absolute rather than a
# relative margin from the incumbent on purpose: a margin from A would move
# whenever A moved, so a future weight change could ratchet the benchmark's
# difficulty down one accepted step at a time with every individual step looking
# reasonable. These numbers do not move with the incumbent.
#
# DECLARED BEFORE ANY CANDIDATE WAS SELECTED, and for a specific measured reason
# rather than as a tidy default -- see bugs.md L2. Held-out F1 rose from 0.8000
# to 0.8889 twice, by two unrelated mechanisms, and the non-triviality panel went
# PASS -> FAIL both times. A higher score on this benchmark can mean a better
# scorer or an easier benchmark, and the metric cannot tell them apart. So the
# difficulty is constrained separately, before expected loss is allowed to
# matter, instead of being reported next to it afterwards.
MIN_HARD_NEGATIVES_IN_RANGE = 4
MIN_POSITIVES_BELOW_MAX_NEGATIVE = 0.45

# Model admission guard (audit RM-H2). A candidate is admitted on validation
# expected loss alone, provided its output is not degenerate. Declared before
# any candidate was scored under the new rule.
#
# MAX_VALIDATION_FPR: at the chosen threshold no more than 20% of validation
# negatives may be flagged. The shipped Tier 0 scorer sits near 8%; a
# flag-everything solution (GraphSAGE G3 at threshold 0.0) sits at 100%.
# MIN_UNIQUE_PREDICTIONS: a model that returns one constant score has not
# learned anything, whatever its loss happens to be.
MAX_VALIDATION_FPR = 0.20
MIN_UNIQUE_PREDICTIONS = 2
THRESHOLD_GRID = tuple(i / 100.0 for i in range(101))

# The fixed yardstick the dataset-difficulty check is measured with. These
# are the Tier 0 hand-set weights the benchmark was calibrated against
# (0.22 / 0.12 / 0.12 / 0.10, renormalised). They are deliberately NOT
# `Config.weights`: if difficulty were measured with the shipped scorer, then
# improving the shipped scorer would make the dataset look "too easy" and
# trip the check -- the same inversion RM-H2 removed, one step removed.
_REFERENCE_ACTIVE = {
    "device_sharing": 0.22,
    "instrument_pool_concentration": 0.12,
    "failure_refund_rate": 0.12,
    "account_newness": 0.10,
}
DIFFICULTY_REFERENCE_WEIGHTS = {
    **{s: 0.0 for s in ("temporal_burst", "ip_sharing", "instrument_sharing",
                        "merchant_concentration")},
    **{k: v / sum(_REFERENCE_ACTIVE.values()) for k, v in _REFERENCE_ACTIVE.items()},
}


# --------------------------------------------------------------------------
# cost inputs -- derived, never round numbers (PRD "Cost Inputs")
# --------------------------------------------------------------------------

# Analyst effort assumption, documented rather than derived: a coordinated-abuse
# case touching a handful of accounts takes an analyst about 20 minutes at a
# fully-loaded cost of INR 1500/hour. This is the one input the dataset cannot
# supply and it is flagged as an assumption everywhere it is used.
ANALYST_MINUTES_PER_COMPONENT = 20
ANALYST_COST_PER_HOUR = 1500.0

# Fraction of a wrongly-escalated legitimate component's exposure that the
# business actually loses -- friction, goodwill, abandoned volume -- rather than
# the whole of it. A blocked legitimate customer does not cost their lifetime
# volume; they cost the margin on the disrupted portion plus the risk of churn.
FP_FRICTION_RATE = 0.02

# Fraction of a missed ring's exposure the platform absorbs. 1.00 says an
# undetected ring's transactions settle and the chargebacks land on the
# platform. Deliberately the pessimistic end; the sensitivity table must show
# what happens at lower values.
FN_ABSORBED_FRACTION = 1.00


def derive_costs(design: list[Candidate],
                 fn_absorbed_fraction: float = FN_ABSORBED_FRACTION,
                 fp_friction_rate: float = FP_FRICTION_RATE) -> dict[str, Any]:
    """Cost inputs traceable to the dataset's own exposure figures.

    Computed on design-split candidates only. Medians, not means: component
    exposure is long-tailed and a mean would let one large ring set the price of
    every decision.

    `fn_absorbed_fraction` / `fp_friction_rate` default to this module's own
    declared constants -- the protocol's actual, frozen cost model. They are
    parameters (not a change to that model) so a sensitivity sweep can call
    this same function once per grid cell instead of re-deriving the
    arithmetic elsewhere; see `riskmesh/freeze.py::_weight_sensitivity()`,
    which is the only caller that overrides them.
    """
    pos = [c.exposure for c in design if c.is_positive]
    neg = [c.exposure for c in design if not c.is_positive]
    if not pos or not neg:
        raise ValueError("cost derivation needs both classes in the design split")

    review = ANALYST_COST_PER_HOUR * ANALYST_MINUTES_PER_COMPONENT / 60.0
    median_ring = statistics.median(pos)
    median_neg = statistics.median(neg)
    fn = median_ring * fn_absorbed_fraction
    fp = median_neg * fp_friction_rate
    return {
        "manual_review": round(review, 2),
        "false_negative": round(fn, 2),
        "false_positive": round(fp, 2),
        "derivation": {
            "manual_review": (
                f"{ANALYST_MINUTES_PER_COMPONENT} analyst-minutes per component at "
                f"INR {ANALYST_COST_PER_HOUR:.0f}/hour fully loaded. ASSUMPTION -- "
                "the dataset carries no analyst-effort figure."
            ),
            "false_negative": (
                f"median ring-component exposure INR {median_ring:,.2f} on "
                f"train+validation, times FN_ABSORBED_FRACTION "
                f"{fn_absorbed_fraction:.2f}"
            ),
            "false_positive": (
                f"FP_FRICTION_RATE {fp_friction_rate:.2f} of median "
                f"negative-component exposure INR {median_neg:,.2f} -- no "
                "separate review cost: the generic (tp+fp)*C_review term "
                "already prices one review per flagged component (see "
                "deferred_decisions.md D3, resolved Phase 10)"
            ),
            "ratio_fn_to_fp": round(fn / fp, 1),
        },
        "inputs_from_data": {
            "median_ring_exposure": round(median_ring, 2),
            "median_negative_exposure": round(median_neg, 2),
            "n_positive": len(pos),
            "n_negative": len(neg),
        },
    }


def expected_loss(cands: list[Candidate], threshold: float,
                  costs: dict[str, Any]) -> dict[str, float]:
    """Expected loss at one threshold. Flagged components are reviewed."""
    c = score_at(cands, threshold)
    tp, fp, fn = int(c["tp"]), int(c["fp"]), int(c["fn"])
    review = (tp + fp) * costs["manual_review"]
    loss = fn * costs["false_negative"] + fp * costs["false_positive"] + review
    return {
        "expected_loss": round(loss, 2),
        "loss_per_component": round(loss / max(1, len(cands)), 2),
        "review_cost": round(review, 2),
        "review_rate": round((tp + fp) / max(1, len(cands)), 4),
        "tp": tp, "fp": fp, "fn": fn, "tn": int(c["tn"]),
    }


# --------------------------------------------------------------------------
# the gate
# --------------------------------------------------------------------------

def panel_verdict(cfg: Config, design: list[Candidate]) -> dict[str, Any]:
    panel = non_triviality_panel(cfg, design)
    return {
        "verdict": panel["verdict"],
        "positives_below_max_negative":
            panel["positives_below_max_negative"]["fraction"],
        "hard_negatives_inside_positive_range":
            panel["hard_negatives_inside_positive_range"],
        "shared_device_only_baseline_f1": panel["shared_device_only_baseline_f1"],
        "failing_checks": [
            name for name, row in panel["checks"].items()
            if row["status"] == "FAIL"
        ],
    }


def reference_design(cfg: Config) -> list[Candidate]:
    """Train+validation candidates scored by DIFFICULTY_REFERENCE_WEIGHTS.

    The input `dataset_difficulty_check()` expects. Independent of
    `cfg.weights` by construction.
    """
    return _design_only(rescore(cfg, dict(DIFFICULTY_REFERENCE_WEIGHTS)))


def dataset_difficulty_check(cfg: Config,
                             reference_design: list[Candidate]) -> dict[str, Any]:
    """Is the benchmark hard enough? Asked of the DATA, once.

    `reference_design` must be train+validation candidates scored by the fixed
    reference scorer -- use `reference_design(cfg)`, which applies
    DIFFICULTY_REFERENCE_WEIGHTS -- not by any candidate being selected and
    not by the shipped weights. Raises `PanelGateFailure` or
    `DifficultyGateFailure` (both `DatasetDifficultyFailure`) when the
    benchmark is too easy; the fix for that is a harder generator, never a
    weaker model. See bugs.md L2 for why the bounds exist.
    """
    if not all(c.split in DESIGN_SPLITS for c in reference_design):
        raise DesignSplitViolation("dataset_difficulty_check received test rows")
    v = panel_verdict(cfg, reference_design)
    if v["verdict"] != "PASS":
        raise PanelGateFailure(
            f"non-triviality panel returned {v['verdict']} on the reference "
            f"scorer (failing: {v['failing_checks']}). The dataset is too easy "
            "to evaluate on. bugs.md L2."
        )
    if v["hard_negatives_inside_positive_range"] < MIN_HARD_NEGATIVES_IN_RANGE:
        raise DifficultyGateFailure(
            f"hard negatives inside the positive range "
            f"{v['hard_negatives_inside_positive_range']} < "
            f"{MIN_HARD_NEGATIVES_IN_RANGE} on the reference scorer. The "
            "dataset's hard negatives no longer overlap the rings."
        )
    if v["positives_below_max_negative"] < MIN_POSITIVES_BELOW_MAX_NEGATIVE:
        raise DifficultyGateFailure(
            f"positives below the top negative "
            f"{v['positives_below_max_negative']:.4f} < "
            f"{MIN_POSITIVES_BELOW_MAX_NEGATIVE} on the reference scorer. The "
            "dataset's classes are too far apart to be a hard benchmark."
        )
    return {
        "verdict": "PASS",
        "measured_with": "fixed reference scorer (DIFFICULTY_REFERENCE_WEIGHTS), train+validation",
        "positives_below_max_negative": v["positives_below_max_negative"],
        "hard_negatives_inside_positive_range":
            v["hard_negatives_inside_positive_range"],
        "bounds": {
            "panel_verdict": "PASS",
            "hard_negatives_inside_positive_range":
                f">= {MIN_HARD_NEGATIVES_IN_RANGE}",
            "positives_below_max_negative":
                f">= {MIN_POSITIVES_BELOW_MAX_NEGATIVE}",
        },
    }


def admit_and_select(validation: list[Candidate],
                     costs: dict[str, Any]) -> dict[str, Any]:
    """Admit one model candidate and pick its threshold, on validation only.

    Returns the lowest-expected-loss row over `THRESHOLD_GRID` among
    thresholds that flag at least one validation ring and keep validation
    FPR <= `MAX_VALIDATION_FPR`. Raises `ModelAdmissionFailure` when the
    output is constant or when no threshold satisfies the guard. Nothing here
    asks whether the candidate separates the classes "too well": separating
    them is the job.
    """
    if not validation or not all(c.split == "validation" for c in validation):
        raise DesignSplitViolation(
            "admit_and_select received non-validation candidates -- "
            "admission and threshold choice must use validation rows only"
        )
    n_unique = len({round(c.score, 6) for c in validation})
    if n_unique < MIN_UNIQUE_PREDICTIONS:
        raise ModelAdmissionFailure(
            f"{n_unique} distinct validation score(s) < {MIN_UNIQUE_PREDICTIONS}: "
            "the candidate does not discriminate at all"
        )
    best: dict[str, Any] | None = None
    for t in THRESHOLD_GRID:
        loss = expected_loss(validation, t, costs)
        negatives = loss["fp"] + loss["tn"]
        fpr = loss["fp"] / negatives if negatives else 0.0
        if loss["tp"] == 0 or fpr > MAX_VALIDATION_FPR:
            continue
        if best is None or loss["expected_loss"] < best["expected_loss"]:
            best = {**loss, "threshold": t,
                    "false_positive_rate": round(fpr, 4),
                    "n_unique_validation_predictions": n_unique}
    if best is None:
        raise ModelAdmissionFailure(
            f"no threshold flags a validation ring while keeping validation "
            f"FPR <= {MAX_VALIDATION_FPR}: the candidate only finds rings by "
            "flagging nearly everything"
        )
    return best


ADMISSION_RULE = {
    "dataset_difficulty": (
        "checked once on the fixed reference scorer (DIFFICULTY_REFERENCE_WEIGHTS, "
        "not the candidate's weights): panel PASS, "
        f"hard negatives in positive range >= {MIN_HARD_NEGATIVES_IN_RANGE}, "
        f"positives below max negative >= {MIN_POSITIVES_BELOW_MAX_NEGATIVE}"
    ),
    "model_admission": (
        "validation expected loss, over thresholds that flag >= 1 validation "
        f"ring with validation FPR <= {MAX_VALIDATION_FPR}; refused if fewer "
        f"than {MIN_UNIQUE_PREDICTIONS} distinct validation scores"
    ),
    "why": (
        "Audit RM-H2: the previous rule applied the dataset-difficulty bounds "
        "to each candidate's own scores, so a candidate that separated the "
        "classes better was refused. A model's scores cannot make the "
        "dataset easier, so difficulty is now a property of the data and "
        "admission is a property of the model."
    ),
}


def _admission_row(validation: list[Candidate], costs: dict[str, Any],
                   row: dict[str, Any]) -> dict[str, Any]:
    """Shared by the weight, XGBoost and GraphSAGE selections."""
    try:
        best = admit_and_select(validation, costs)
    except ModelAdmissionFailure as exc:
        row["feasible"] = False
        row["refused_by"] = type(exc).__name__
        row["reason"] = str(exc)
    else:
        row["feasible"] = True
        row.update(best)
    return row


# --------------------------------------------------------------------------
# candidates -- a fixed list, declared in advance, with no search space
# --------------------------------------------------------------------------

def _renormalised(active: dict[str, float]) -> dict[str, float]:
    total = sum(active.values())
    if total <= 0:
        raise ValueError("weight policy has no positive weight")
    out = {name: 0.0 for name in SIGNALS}
    out.update({k: v / total for k, v in active.items()})
    return out


def policy_a_baseline(cfg: Config, design: list[Candidate]) -> dict[str, float]:
    """Control. The current hand-set Tier 0 weights, unchanged."""
    return dict(cfg.weights)


def policy_b_equal(cfg: Config, design: list[Candidate]) -> dict[str, float]:
    """Equal weight on every signal not already zeroed by a filed RISK item.

    Tests whether the hand-tuned ratios bought anything at all.
    """
    return _renormalised({s: 1.0 for s in SIGNALS if cfg.weights[s] > 0})


def policy_c_separation(cfg: Config, design: list[Candidate]) -> dict[str, float]:
    """Weight proportional to each signal's ring-minus-hard-negative-cluster
    separation (Task 4: `has_family` covers office/hostel/retail alongside
    family now, not family alone -- "family" here is a holdover name for
    what the comparison group actually is; the computation is unchanged).

    Uses the diagnostic that drove every RISK fix in this build. Signals with a
    non-positive delta get zero.
    """
    pos = [c for c in design if c.is_positive]
    fam = [c for c in design if not c.is_positive and c.has_family]
    active: dict[str, float] = {}
    for s in SIGNALS:
        d = (statistics.fmean([c.signals[s] for c in pos])
             - statistics.fmean([c.signals[s] for c in fam]))
        if d > 0:
            active[s] = d
    return _renormalised(active)


def policy_d_drop_flagged(cfg: Config, design: list[Candidate]) -> dict[str, float]:
    """Zero both signals with a filed defect: instrument_sharing and
    merchant_concentration (RISK-004, RISK-002).

    Expected to be REFUSED by the gate. Zeroing `instrument_sharing` alone
    already took positives-below-max-negative to 0.1250 against a 0.20 bound.
    Included deliberately: a protocol whose gate never fires has not been shown
    to work.
    """
    return _renormalised({
        s: cfg.weights[s] for s in SIGNALS
        if cfg.weights[s] > 0 and s not in ("instrument_sharing",
                                            "merchant_concentration")
    })


def policy_e_drop_temporal(cfg: Config, design: list[Candidate]) -> dict[str, float]:
    """Zero `temporal_burst`, the signal the ablation found redundant (D1)."""
    return _renormalised({
        s: cfg.weights[s] for s in SIGNALS
        if cfg.weights[s] > 0 and s != "temporal_burst"
    })


CANDIDATES: dict[str, Callable[[Config, list[Candidate]], dict[str, float]]] = {
    "A_baseline": policy_a_baseline,
    "B_equal": policy_b_equal,
    "C_separation_proportional": policy_c_separation,
    "D_drop_flagged": policy_d_drop_flagged,
    "E_drop_temporal": policy_e_drop_temporal,
}


# --------------------------------------------------------------------------
# protocol
# --------------------------------------------------------------------------

# RM-L8: the generator, graph and split never read cfg.weights, so the dataset
# is built once per config (everything but the weights) and reused for every
# weight vector. A handful of configs is plenty: the weight search uses one,
# the multi-seed report one per seed in turn.
_DATASET_CACHE: dict[str, tuple] = {}
_DATASET_CACHE_SIZE = 4


def _dataset(cfg: Config) -> tuple:
    key = replace(cfg, weights=dict(DIFFICULTY_REFERENCE_WEIGHTS)).fingerprint()
    hit = _DATASET_CACHE.get(key)
    if hit is None:
        txns, labels = generate(cfg)
        graph = build_graph(cfg, txns)
        splits = assign_splits(cfg, graph, labels)
        hit = (txns, labels, graph, splits)
        if len(_DATASET_CACHE) >= _DATASET_CACHE_SIZE:
            _DATASET_CACHE.pop(next(iter(_DATASET_CACHE)))
        _DATASET_CACHE[key] = hit
    return hit


def rescore(cfg: Config, weights: dict[str, float]) -> list[Candidate]:
    """Rebuild candidates under a weight vector, reusing the dataset.

    Only scoring and candidate building see the new weights; the dataset comes
    from `_dataset()`, built once per config.
    """
    cfg2 = replace(cfg, weights=weights)
    txns, labels, graph, splits = _dataset(cfg2)
    scores = score_all(cfg2, txns, graph)
    return build_candidates(cfg2, graph, scores, splits, labels)


def _design_only(cands: list[Candidate]) -> list[Candidate]:
    """Train+validation rows. Raises if a test row would slip through."""
    view = [c for c in cands if c.split in DESIGN_SPLITS]
    if any(c.split == "test" for c in view):  # pragma: no cover - belt and braces
        raise AssertionError("design view contains test rows")
    return view


def select_weights(cfg: Config, design: list[Candidate],
                   costs: dict[str, Any]) -> dict[str, Any]:
    """Score every candidate: dataset check once, then validation-loss admission.

    Takes design candidates as its whole input and asserts it received nothing
    else, in the same shape as `select_threshold()`. Gates are evaluated on
    train+validation; the threshold sweep uses validation rows only. No path
    through this function reaches the test split.

    Feasibility is checked before expected loss, not alongside it: an infeasible
    candidate never receives a number to be compared against.
    """
    if not all(c.split in DESIGN_SPLITS for c in design):
        raise DesignSplitViolation(
            "select_weights received non-design candidates -- "
            "this would be weight fitting on held-out data"
        )

    difficulty = dataset_difficulty_check(cfg, reference_design(cfg))

    results: list[dict[str, Any]] = []
    for name, policy in CANDIDATES.items():
        weights = policy(cfg, design)
        rescored = _design_only(rescore(cfg, weights))
        validation = [c for c in rescored if c.split == DESIGN_SPLIT]
        v = panel_verdict(cfg, rescored)
        row: dict[str, Any] = {
            "policy": name,
            "weights": {k: round(x, 4) for k, x in weights.items()},
            # Diagnostics only: how this weight vector's own scores look to
            # the panel. They no longer decide admission (RM-H2).
            "panel_verdict": v["verdict"],
            "panel_failing_checks": v["failing_checks"],
            "positives_below_max_negative": v["positives_below_max_negative"],
            "hard_negatives_inside_positive_range":
                v["hard_negatives_inside_positive_range"],
        }
        results.append(_admission_row(validation, costs, row))

    feasible = [r for r in results if r["feasible"]]
    winner = min(
        feasible,
        key=lambda r: (r["expected_loss"], r["policy"] != "A_baseline",
                       r["policy"]),
    ) if feasible else None

    return {
        "protocol": "weight_search_protocol.md",
        "admission_rule": ADMISSION_RULE,
        "dataset_difficulty": difficulty,
        "costs": costs,
        "selected_on": "validation (admission and threshold); dataset check on train+validation with the reference scorer",
        "candidates": results,
        "feasible": [r["policy"] for r in feasible],
        "infeasible": [r["policy"] for r in results if not r["feasible"]],
        "winner": winner["policy"] if winner else None,
        "winner_threshold": winner["threshold"] if winner else None,
        "winner_expected_loss": winner["expected_loss"] if winner else None,
        "seed": cfg.seed,
        "config_fingerprint": cfg.fingerprint(),
    }


def evaluate_frozen_policy(candidates: list[Candidate],
                           policy_path: Path) -> list[Candidate]:
    """Test rows -- available only once the winning policy is on disk."""
    if not policy_path.exists():
        raise PolicyNotFrozen(
            f"{policy_path.name} has not been frozen. The selected weight vector, "
            "its validation expected loss and its panel verdict must be recorded "
            "before the test split is read, or the comparison is not held out."
        )
    return [c for c in candidates if c.split == "test"]


def freeze_policy(path: Path, meta: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
