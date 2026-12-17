"""One protocol for every detector on every dataset (roadmap M1).

  1. optional model choice on design rows        detector.select()
  2. fit on train rows                            detector.fit(train)
  3. score validation rows with labels stripped   detector.score()
  4. pick the threshold on validation by analyst capacity
  5. FREEZE that choice (to disk when record_dir is given)
  6. refit on train+validation, legacy capacity only (see capacity.py)
  7. read the test split ONCE at the frozen threshold

Detectors get a `DetectorView` (no candidates, no test rings), design rows to
fit on, and label-blanked copies to score. Nothing after step 5 can change the
choice. A detector that crashes is recorded as status "error" and the grid
carries on.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..costmodel import DatasetDifficultyFailure, ModelAdmissionFailure, expected_loss
from ..evaluate import Candidate, confusion, prf
from .capacity import Capacity, select_threshold_by_capacity
from .detectors import Detector
from .stats import average_precision

SCHEMA = "riskmesh-bench/result@1"
COST_RATIO_SCALES = (0.5, 1.0, 2.0)  # sensitivity of expected cost to the FN:FP ratio


class ChoiceNotFrozen(AssertionError):
    """The test split was asked for before the validation choice was frozen."""


class ScoreRangeError(ValueError):
    """A detector returned a score outside [0, 1] or skipped a row."""


def unlabelled(rows: list[Candidate]) -> list[Candidate]:
    return [replace(c, is_positive=False, ring_id="", cluster_id="", has_family=False)
            for c in rows]


def _apply_scores(ds, detector: Detector, rows: list[Candidate]) -> list[Candidate]:
    scores = detector.score(ds.view(), unlabelled(rows))
    missing = [c.component_id for c in rows if c.component_id not in scores]
    if missing:
        raise ScoreRangeError(f"{detector.name} gave no score for {len(missing)} row(s)")
    bad = [v for c in rows for v in [scores[c.component_id]] if not (0.0 <= v <= 1.0)]
    if bad:
        raise ScoreRangeError(f"{detector.name} returned scores outside [0, 1], e.g. {bad[0]}")
    return [replace(c, score=round(float(scores[c.component_id]), 6)) for c in rows]


def select_on_validation(ds, detector: Detector, validation: list[Candidate],
                         capacity: Capacity) -> dict[str, Any]:
    scored = _apply_scores(ds, detector, validation)
    return select_threshold_by_capacity(scored, ds.costs, capacity)


def read_test(ds, detector: Detector, frozen: dict[str, Any] | None) -> dict[str, Any]:
    """The single permitted read of the test split, at a frozen threshold."""
    if not frozen or not frozen.get("frozen") or "threshold" not in frozen:
        raise ChoiceNotFrozen(
            "the test split is readable only after the validation choice is frozen")
    t = float(frozen["threshold"])
    test = _apply_scores(ds, detector, ds.rows("test"))
    flags = [(c.score >= t, c.is_positive) for c in test]
    conf = confusion(flags)
    flagged = [c for c in test if c.score >= t]

    recovered: dict[str, bool] = {}
    for ring_id, members in ds.test_rings.items():
        recovered[ring_id] = any(
            len(c.accounts & members) >= ds.coverage_fraction * len(members) for c in flagged)
    n_rings = len(ds.test_rings)
    n_rec = sum(recovered.values())

    per_type: dict[str, dict[str, int]] = {}
    for ring_id, ok in recovered.items():
        row = per_type.setdefault(ds.ring_types.get(ring_id, ""), {"rings": 0, "recovered": 0})
        row["rings"] += 1
        row["recovered"] += int(ok)

    costs = ds.costs
    cost_sens = {}
    for k in COST_RATIO_SCALES:
        scaled = {**costs, "false_negative": costs["false_negative"] * k}
        cost_sens[f"x{k:g}"] = expected_loss(test, t, scaled)["expected_loss"]
    loss = expected_loss(test, t, costs)
    days = ds.split_days.get("test") or 0
    return {
        **conf, **prf(conf),
        "threshold": t,
        "n_components": len(test),
        "rings_in_test": n_rings,
        "rings_recovered": n_rec,
        "ring_recovery_rate": round(n_rec / n_rings, 4) if n_rings else None,
        "pr_auc": average_precision([c.score for c in test], [c.is_positive for c in test]),
        "review_rate": loss["review_rate"],
        "reviews_per_day": round(len(flagged) / days, 2) if days else None,
        "expected_cost": loss["expected_loss"],
        "expected_cost_ratio_sensitivity": cost_sens,
        "per_ring_type": {k: {**v, "recovery_rate": round(v["recovered"] / v["rings"], 4)}
                          for k, v in sorted(per_type.items())},
    }


def _base(ds, detector: Detector, capacity: Capacity) -> dict[str, Any]:
    return {"schema": SCHEMA, "dataset": ds.name, "seed": ds.seed,
            "config_fingerprint": ds.meta.get("config_fingerprint"),
            "detector": detector.name, "family": detector.family,
            "complexity": detector.complexity, "capacity": capacity.name,
            "capacity_rule": capacity.describe(),
            "python_version": sys.version.split()[0]}


def run(ds, detector: Detector, capacity: Capacity,
        record_dir: Path | None = None) -> dict[str, Any]:
    rec = _base(ds, detector, capacity)
    if not detector.available():
        return {**rec, "status": "unavailable", "admitted": False, "test": None,
                "refused_reason": "optional dependency not installed"}
    unsupported = detector.supports(ds.view())
    if unsupported:
        return {**rec, "status": "unavailable", "admitted": False, "test": None,
                "refused_reason": unsupported}
    design = ds.design()
    train = [c for c in design if c.split == "train"]
    val = [c for c in design if c.split == "validation"]
    view = ds.view()
    try:
        rec["selection"] = detector.select(view, design, capacity=capacity)
        detector.fit(view, train)
        choice = select_on_validation(ds, detector, val, capacity)
    except (ModelAdmissionFailure, ScoreRangeError) as exc:
        return {**rec, "status": "refused", "admitted": False, "test": None,
                "refused_by": type(exc).__name__, "refused_reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 -- one broken detector must not stop the grid
        return _error(rec, "design", exc)

    days = ds.split_days.get("validation") or 0
    frozen = {**rec, "frozen": True, "threshold": choice["threshold"],
              "validation": {**choice,
                             "reviews_per_day": round((choice["tp"] + choice["fp"]) / days, 2)
                             if days else None},
              "detector_detail": detector.describe()}
    if record_dir is not None:
        path = Path(record_dir) / ds.name / f"seed_{ds.seed}" / \
            f"{detector.name.replace(':', '_')}__{capacity.name}.frozen.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(frozen, indent=2, default=str) + "\n", encoding="utf-8")
        rec["frozen_choice_path"] = str(path)

    try:
        if detector.refit_on_design and capacity.refit:
            detector.fit(view, design)
        test = read_test(ds, detector, frozen)
    except Exception as exc:  # noqa: BLE001
        return {**_error(rec, "test", exc), "validation": frozen["validation"]}
    return {**rec, "status": "ok", "admitted": True,
            "validation": frozen["validation"], "test": test,
            "detector_detail": frozen["detector_detail"],
            "frozen_choice_path": rec.get("frozen_choice_path")}


def _error(rec: dict[str, Any], stage: str, exc: Exception) -> dict[str, Any]:
    return {**rec, "status": "error", "admitted": False, "test": None,
            "error_stage": stage, "error": f"{type(exc).__name__}: {exc}"}


def skipped(name: str, seed: int, detector: Detector, capacity: Capacity,
            exc: Exception) -> dict[str, Any]:
    status = ("dataset_difficulty_failed" if isinstance(exc, DatasetDifficultyFailure)
              else "dataset_failed")
    return {"schema": SCHEMA, "dataset": name, "seed": seed, "detector": detector.name,
            "family": detector.family, "complexity": detector.complexity,
            "capacity": capacity.name, "status": status,
            "admitted": False, "test": None, "refused_reason": f"{type(exc).__name__}: {exc}"}
