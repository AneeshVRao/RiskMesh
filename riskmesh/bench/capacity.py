"""Analyst capacity replaces the fixed 0.20 false-positive cap (roadmap M1).

A team can review only so many components. `Capacity.max_review_rate` is the
share of candidate components the team can look at (flagged / all). The
operating threshold is the lowest VALIDATION expected loss among thresholds
that flag at least one validation ring and stay within that capacity.

Levels (pre-registered 17 Dec 2026, before any new result was read):

  tight     20% of candidate components reviewed
  normal    30%  -- the default; on the shipped seed it reproduces the old
                    FPR-cap threshold 0.23 exactly (tests/test_bench.py 01)
  generous  50%

`legacy_fpr_0.20` keeps the old rule (validation FPR <= 0.20, no review cap)
so earlier frozen records stay reproducible. It is also the only setting that
refits a detector on train+validation after the threshold is frozen, as the
published XGBoost and GraphSAGE protocols did. Under a capacity setting the
model that chose the threshold is the model that reads test, so the frozen
review rate carries over instead of drifting with a refit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..costmodel import (MIN_UNIQUE_PREDICTIONS, THRESHOLD_GRID, ModelAdmissionFailure,
                         expected_loss)
from ..errors import DesignSplitViolation


@dataclass(frozen=True)
class Capacity:
    name: str
    max_review_rate: float | None = None
    max_fpr: float | None = None
    refit: bool = False  # refit on train+validation after freezing (legacy only)

    def describe(self) -> str:
        parts = []
        if self.max_review_rate is not None:
            parts.append(f"review rate <= {self.max_review_rate:.2f}")
        if self.max_fpr is not None:
            parts.append(f"validation FPR <= {self.max_fpr:.2f}")
        return " and ".join(parts) or "no limit"


CAPACITIES: dict[str, Capacity] = {
    "tight": Capacity("tight", max_review_rate=0.20),
    "normal": Capacity("normal", max_review_rate=0.30),
    "generous": Capacity("generous", max_review_rate=0.50),
    "legacy_fpr_0.20": Capacity("legacy_fpr_0.20", max_fpr=0.20, refit=True),
}
DEFAULT_CAPACITY = "normal"
REPORTED_CAPACITIES = ("tight", "normal", "generous")


def select_threshold_by_capacity(validation: list, costs: dict[str, Any],
                                 capacity: Capacity) -> dict[str, Any]:
    """Lowest validation expected loss within the capacity. Validation rows only.

    Raises `ModelAdmissionFailure` when the scores are constant or when no
    threshold flags a ring within the capacity -- a team that cannot review
    anything gets no operating point, not threshold 1.0.
    """
    if not validation:
        raise ModelAdmissionFailure("no validation rows to choose a threshold on")
    if not all(c.split == "validation" for c in validation):
        raise DesignSplitViolation(
            "select_threshold_by_capacity received non-validation rows -- "
            "the operating point must be chosen on validation only")
    n_unique = len({round(c.score, 6) for c in validation})
    if n_unique < MIN_UNIQUE_PREDICTIONS:
        raise ModelAdmissionFailure(
            f"{n_unique} distinct validation score(s) < {MIN_UNIQUE_PREDICTIONS}: "
            "the detector does not discriminate at all")
    best: dict[str, Any] | None = None
    for t in THRESHOLD_GRID:
        loss = expected_loss(validation, t, costs)
        negatives = loss["fp"] + loss["tn"]
        fpr = loss["fp"] / negatives if negatives else 0.0
        if loss["tp"] == 0:
            continue
        if capacity.max_review_rate is not None and loss["review_rate"] > capacity.max_review_rate:
            continue
        if capacity.max_fpr is not None and fpr > capacity.max_fpr:
            continue
        if best is None or loss["expected_loss"] < best["expected_loss"]:
            best = {**loss, "threshold": t, "false_positive_rate": round(fpr, 4),
                    "n_unique_validation_scores": n_unique,
                    "capacity": capacity.name, "capacity_rule": capacity.describe()}
    if best is None:
        raise ModelAdmissionFailure(
            f"no threshold flags a validation ring within capacity "
            f"'{capacity.name}' ({capacity.describe()})")
    return best
