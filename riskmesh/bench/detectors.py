"""Detectors behind one interface (roadmap M1).

A detector is fitted on labelled DESIGN rows (train, or train+validation for
the final refit) and scores rows whose labels have been stripped by the
protocol. Scores must lie in [0, 1]; higher means more suspicious.

`complexity` orders detectors for the shipped-model tie-break (simpler wins).
"""

from __future__ import annotations

import importlib.util
import random
from typing import Any

from ..config import SIGNALS
from ..costmodel import DESIGN_SPLITS, ModelAdmissionFailure
from ..errors import DesignSplitViolation
from ..evaluate import Candidate, best_f1_with_direction


def check_design(rows: list[Candidate]) -> None:
    """Raise if any row is outside train+validation."""
    bad = [c.component_id for c in rows if c.split not in DESIGN_SPLITS]
    if bad:
        raise DesignSplitViolation(
            f"detector fit received {len(bad)} non-design row(s), e.g. {bad[0]} -- "
            "this would be fitting on held-out data")


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


class Detector:
    name = "detector"
    family = "baseline"          # baseline | feature | graph
    complexity = 0               # tie-break: lower ships first
    refit_on_design = False      # refit on train+validation before the test read

    @classmethod
    def available(cls) -> bool:
        return True

    def select(self, ds, design: list[Candidate]) -> dict[str, Any] | None:
        """Optional model choice on design rows (fit on train, judge on validation)."""
        return None

    def fit(self, ds, rows: list[Candidate]) -> None:
        check_design(rows)

    def score(self, ds, rows: list[Candidate]) -> dict[str, float]:
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "family": self.family, "complexity": self.complexity}


class RandomScores(Detector):
    name = "random"
    complexity = 0

    def score(self, ds, rows):
        return {c.component_id: random.Random(f"{ds.seed}:{c.component_id}").random()
                for c in rows}


class SingleSignal(Detector):
    """One signal, direction chosen on train rows by best F1."""

    complexity = 1

    def __init__(self, signal: str) -> None:
        if signal not in SIGNALS:
            raise ValueError(f"unknown signal {signal!r}")
        self.signal = signal
        self.name = f"single:{signal}"
        self.direction = ">="

    def fit(self, ds, rows):
        check_design(rows)
        vals = [c.signals[self.signal] for c in rows]
        _, self.direction, _ = best_f1_with_direction(vals, [c.is_positive for c in rows])

    def score(self, ds, rows):
        flip = self.direction == "<="
        return {c.component_id: (1.0 - c.signals[self.signal]) if flip
                else c.signals[self.signal] for c in rows}


class TransactionLevel(Detector):
    """Share of a group's transactions a naive per-transaction rule flags."""

    name = "transaction_level"
    complexity = 1

    def score(self, ds, rows):
        values = ds.extras["transaction_level"]
        return {c.component_id: float(values[c.component_id]) for c in rows}


class HandWeighted(Detector):
    """The original explainable scorer: fixed weights over the 8 signals."""

    name = "hand_weighted"
    family = "feature"
    complexity = 2

    def __init__(self, weights: dict[str, float] | None = None) -> None:
        self.weights = weights

    def score(self, ds, rows):
        w = self.weights or ds.extras["weights"]
        out = {}
        for c in rows:
            s = sum(w.get(k, 0.0) * c.signals[k] for k in SIGNALS)
            out[c.component_id] = min(1.0, max(0.0, round(s, 6)))
        return out

    def describe(self):
        return {**super().describe(), "weights": self.weights or "dataset default"}


def _features(rows: list[Candidate]) -> list[list[float]]:
    return [[c.signals[k] for k in SIGNALS] for c in rows]


class LogisticRegression(Detector):
    """Pre-registered: L2, alpha=1.0 (C=1.0), balanced class weights, 8 signals."""

    name = "logistic_regression"
    family = "feature"
    complexity = 3
    refit_on_design = True

    @classmethod
    def available(cls) -> bool:
        return _has("sklearn")

    def __init__(self, seed: int = 0) -> None:
        self.seed = seed
        self.model = None

    def fit(self, ds, rows):
        check_design(rows)
        from sklearn.linear_model import LogisticRegression as LR
        # alpha = 1/C; scikit-learn 1.10 deprecates C in favour of alpha.
        self.model = LR(alpha=1.0, class_weight="balanced", max_iter=2000,
                        random_state=ds.seed)
        self.model.fit(_features(rows), [int(c.is_positive) for c in rows])

    def score(self, ds, rows):
        p = self.model.predict_proba(_features(rows))[:, 1]
        return {c.component_id: float(v) for c, v in zip(rows, p)}


class XGBoost(Detector):
    """Gradient-boosted trees over the same 8 signals (riskmesh.ml).

    `select()` re-runs the frozen four-candidate protocol from
    xgboost_protocol.md: each config fit on train, judged on validation
    expected loss, lowest loss wins (ties to the earlier, simpler config).
    """

    name = "xgboost"
    family = "feature"
    complexity = 4
    refit_on_design = True

    @classmethod
    def available(cls) -> bool:
        return _has("xgboost") and _has("sklearn") and _has("numpy")

    def __init__(self, hyperparameters: dict[str, Any] | None = None) -> None:
        self.hyperparameters = hyperparameters
        self.model = None
        self.selection: dict[str, Any] | None = None

    def select(self, ds, design):
        check_design(design)
        if self.hyperparameters is not None:
            return {"winner": "fixed", "hyperparameters": self.hyperparameters}
        from ..ml import CANDIDATES
        from .capacity import CAPACITIES
        from .protocol import select_on_validation
        train = [c for c in design if c.split == "train"]
        val = [c for c in design if c.split == "validation"]
        rows = []
        for name, hp in CANDIDATES.items():
            self.hyperparameters = hp
            self.fit(ds, train)
            try:
                choice = select_on_validation(ds, self, val, CAPACITIES["legacy_fpr_0.20"])
                rows.append((choice["expected_loss"], name))
            except ModelAdmissionFailure:
                continue
        if not rows:
            raise ModelAdmissionFailure("no XGBoost configuration admitted")
        order = list(CANDIDATES)
        loss, winner = min(rows, key=lambda r: (r[0], order.index(r[1])))
        self.hyperparameters = dict(CANDIDATES[winner])
        self.selection = {"winner": winner, "winner_validation_expected_loss": loss,
                          "candidates": [{"policy": n, "expected_loss": l} for l, n in rows],
                          "selection_capacity": "legacy_fpr_0.20 (xgboost_protocol.md)"}
        return self.selection

    def fit(self, ds, rows):
        check_design(rows)
        import xgboost
        self.model = xgboost.XGBClassifier(objective="binary:logistic", eval_metric="logloss",
                                           random_state=ds.seed, **self.hyperparameters)
        self.model.fit(_features(rows), [int(c.is_positive) for c in rows])

    def score(self, ds, rows):
        p = self.model.predict_proba(_features(rows))[:, 1]
        return {c.component_id: float(v) for c, v in zip(rows, p)}

    def contributions(self, rows: list[Candidate]) -> dict[str, dict[str, float]]:
        """Per-alert SHAP-style contributions (xgboost pred_contribs), log-odds."""
        import xgboost
        booster = self.model.get_booster()
        dm = xgboost.DMatrix(_features(rows), feature_names=list(SIGNALS))
        contribs = booster.predict(dm, pred_contribs=True)
        out = {}
        for c, row in zip(rows, contribs):
            out[c.component_id] = {k: round(float(v), 6) for k, v in zip(SIGNALS, row[:-1])}
            out[c.component_id]["bias"] = round(float(row[-1]), 6)
        return out

    def describe(self):
        return {**super().describe(), "hyperparameters": self.hyperparameters,
                "selection": self.selection}


class GraphSAGE(Detector):
    """The Tier 3 GraphSAGE model (riskmesh.gnn) on per-component graphs."""

    name = "graphsage"
    family = "graph"
    complexity = 5
    refit_on_design = True

    @classmethod
    def available(cls) -> bool:
        return _has("torch")

    def __init__(self) -> None:
        self.hyperparameters: dict[str, Any] | None = None
        self.model = None
        self.selection = None

    def _graphs(self, ds):
        from ..gnn import build_component_graphs
        if "component_graphs" not in ds.extras:
            ds.extras["component_graphs"] = build_component_graphs(
                ds.meta["config"], ds.extras["graph"])
        return ds.extras["component_graphs"]

    def select(self, ds, design):
        check_design(design)
        from ..gnn import select_gnn_model
        rec = select_gnn_model(ds.meta["config"], design, ds.extras["graph"], ds.costs)
        if rec["winner"] is None:
            raise ModelAdmissionFailure("no GraphSAGE configuration admitted")
        self.hyperparameters = rec["winner_hyperparameters"]
        self.selection = {"winner": rec["winner"],
                          "winner_validation_expected_loss": rec["winner_expected_loss"]}
        return self.selection

    def fit(self, ds, rows):
        check_design(rows)
        from ..gnn import fit_model
        self.model = fit_model(ds.meta["config"], self.hyperparameters, rows, self._graphs(ds))

    def score(self, ds, rows):
        from ..gnn import _score_with
        scored = _score_with(self.model, rows, self._graphs(ds))
        return {c.component_id: float(c.score) for c in scored}


def registry() -> dict[str, Any]:
    """Name -> factory for every built-in detector."""
    out: dict[str, Any] = {
        "random": RandomScores,
        "transaction_level": TransactionLevel,
        "single:device_sharing": lambda: SingleSignal("device_sharing"),
        "hand_weighted": HandWeighted,
        "logistic_regression": LogisticRegression,
        "xgboost": XGBoost,
        "graphsage": GraphSAGE,
    }
    return out


DEFAULT_DETECTORS = ("random", "transaction_level", "single:device_sharing",
                     "hand_weighted", "logistic_regression", "xgboost")
