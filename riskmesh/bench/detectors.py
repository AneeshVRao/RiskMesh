"""Detectors behind one interface (roadmap M1).

A detector is fitted on labelled DESIGN rows (train, or train+validation for
the final refit) and scores rows whose labels have been stripped by the
protocol. Scores must lie in [0, 1]; higher means more suspicious.

`complexity` orders detectors for the shipped-model tie-break (simpler wins).
"""

from __future__ import annotations

import importlib.util
import random
import zlib
from dataclasses import replace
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


def signal_names(ds) -> tuple[str, ...]:
    """The dataset's signal order. Synthetic keeps config.SIGNALS so frozen
    XGBoost records (column order matters) stay reproducible."""
    return tuple(ds.meta.get("signals") or SIGNALS)


class Detector:
    name = "detector"
    family = "baseline"          # baseline | feature | graph
    complexity = 0               # tie-break: lower ships first
    refit_on_design = False      # refit on train+validation (legacy capacity only)

    @classmethod
    def available(cls) -> bool:
        return True

    def supports(self, ds) -> str | None:
        """None if this detector can run on the dataset, else the reason."""
        return None

    def select(self, ds, design: list[Candidate], capacity=None) -> dict[str, Any] | None:
        """Optional model choice on design rows.

        Under the legacy capacity it reruns the published protocol (fit on
        train, judge on validation). Under a capacity setting it must judge on
        an inner split of TRAIN (`inner_design`), so validation stays unspent
        for the threshold and the shipped-model pick.
        """
        return None

    def fit(self, ds, rows: list[Candidate]) -> None:
        check_design(rows)

    def score(self, ds, rows: list[Candidate]) -> dict[str, float]:
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "family": self.family, "complexity": self.complexity}


INNER_SHARE = 3  # one train component in three judges configs under a capacity setting


def _legacy(capacity) -> bool:
    return capacity is None or getattr(capacity, "refit", False)


def inner_design(seed: int, design: list[Candidate]) -> list[Candidate]:
    """Train rows only, a deterministic third relabelled "validation".

    Model choice under a capacity setting runs on this, so the real
    validation split is used once (threshold) and its loss is not optimistic
    for detectors that tune against it. Train components are already
    time-separated from validation and test; within train the split is by a
    hash of the component id, stable across runs.
    """
    out = []
    for c in design:
        if c.split != "train":
            continue
        inner = zlib.crc32(f"{seed}:{c.component_id}".encode()) % INNER_SHARE == 0
        out.append(replace(c, split="validation") if inner else c)
    return out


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
        self.signal = signal
        self.name = f"single:{signal}"
        self.direction = ">="

    def supports(self, ds):
        if self.signal not in signal_names(ds):
            return f"dataset has no signal {self.signal!r}"
        return None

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

    def supports(self, ds):
        return None if "transaction_level" in ds.extras else "dataset has no transaction-level scores"

    def score(self, ds, rows):
        values = ds.extras["transaction_level"]
        return {c.component_id: float(values[c.component_id]) for c in rows}


class HandWeighted(Detector):
    """The original explainable scorer: fixed weights over the 8 signals."""

    name = "hand_weighted"
    family = "feature"
    complexity = 2

    def __init__(self, weights: dict[str, float] | None = None,
                 ip_share: float = 0.0) -> None:
        self.weights = weights
        # D5 (docs/experiments/D5-ip-sharing-preregistration.md): scale every
        # weight by (1 - ip_share) and give `ip_sharing` the rest.
        self.ip_share = ip_share
        if ip_share:
            self.name = f"hand_weighted:ip{round(ip_share * 100)}"

    def supports(self, ds):
        return None if self.weights or "weights" in ds.extras else "dataset has no default weights"

    def effective_weights(self, ds) -> dict[str, float]:
        w = dict(self.weights or ds.extras["weights"])
        if self.ip_share:
            w = {k: v * (1 - self.ip_share) for k, v in w.items()}
            w["ip_sharing"] = w.get("ip_sharing", 0.0) + self.ip_share
        return w

    def score(self, ds, rows):
        w = self.effective_weights(ds)
        names = signal_names(ds)
        out = {}
        for c in rows:
            s = sum(w.get(k, 0.0) * c.signals[k] for k in names)
            out[c.component_id] = min(1.0, max(0.0, round(s, 6)))
        return out

    def describe(self):
        return {**super().describe(), "weights": self.weights or "dataset default",
                "ip_share": self.ip_share}


class Ablated(Detector):
    """Another detector with some signals removed from every view it sees.

    The inner detector reads its feature list through `signal_names(view)`,
    so swapping the view's `meta["signals"]` removes the columns everywhere:
    selection, fit and scoring alike.
    """

    def __init__(self, inner: Detector, drop: tuple[str, ...]) -> None:
        self.inner = inner
        self.drop = tuple(drop)
        self.name = f"{inner.name}:no_{'+'.join(self.drop)}"
        self.family = inner.family
        self.complexity = inner.complexity
        self.refit_on_design = getattr(inner, "refit_on_design", False)

    def available(self) -> bool:
        return self.inner.available()

    def _view(self, ds):
        from dataclasses import replace
        v = ds.view()
        keep = [k for k in signal_names(v) if k not in self.drop]
        return replace(v, meta={**v.meta, "signals": keep})

    def supports(self, ds):
        return self.inner.supports(self._view(ds))

    def select(self, ds, design, capacity=None):
        return self.inner.select(self._view(ds), design, capacity=capacity)

    def fit(self, ds, rows):
        self.inner.fit(self._view(ds), rows)

    def score(self, ds, rows):
        return self.inner.score(self._view(ds), rows)

    def describe(self):
        return {**self.inner.describe(), "name": self.name, "dropped_signals": list(self.drop)}


def _features(ds, rows: list[Candidate]) -> list[list[float]]:
    names = signal_names(ds)
    return [[c.signals[k] for k in names] for c in rows]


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
        self.model.fit(_features(ds, rows), [int(c.is_positive) for c in rows])

    def score(self, ds, rows):
        p = self.model.predict_proba(_features(ds, rows))[:, 1]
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

    def select(self, ds, design, capacity=None):
        check_design(design)
        if self.hyperparameters is not None:
            return {"winner": "fixed", "hyperparameters": self.hyperparameters}
        from ..ml import CANDIDATES
        from .capacity import CAPACITIES
        from .protocol import select_on_validation
        legacy = _legacy(capacity)
        rows_in = design if legacy else inner_design(ds.seed, design)
        judge = CAPACITIES["legacy_fpr_0.20"] if legacy else capacity
        train = [c for c in rows_in if c.split == "train"]
        val = [c for c in rows_in if c.split == "validation"]
        order = list(CANDIDATES)
        rows = []
        for name, hp in CANDIDATES.items():
            self.hyperparameters = hp
            self.fit(ds, train)
            try:
                choice = select_on_validation(ds, self, val, judge)
                rows.append((choice["expected_loss"], name))
            except ModelAdmissionFailure:
                continue
        if not rows and legacy:
            raise ModelAdmissionFailure("no XGBoost configuration admitted")
        if rows:
            loss, winner = min(rows, key=lambda r: (r[0], order.index(r[1])))
        else:  # inner split too small to admit any config: take the simplest
            loss, winner = None, order[0]
        self.hyperparameters = dict(CANDIDATES[winner])
        self.selection = {
            "winner": winner, "winner_selection_expected_loss": loss,
            "candidates": [{"policy": n, "expected_loss": l} for l, n in rows],
            "selection_rows": ("train fit, validation judged (published protocol)" if legacy
                               else f"inner split of train (1 in {INNER_SHARE} components)"),
            "selection_capacity": judge.name}
        return self.selection

    def fit(self, ds, rows):
        check_design(rows)
        import xgboost
        self.model = xgboost.XGBClassifier(objective="binary:logistic", eval_metric="logloss",
                                           random_state=ds.seed, **self.hyperparameters)
        self.model.fit(_features(ds, rows), [int(c.is_positive) for c in rows])

    def score(self, ds, rows):
        p = self.model.predict_proba(_features(ds, rows))[:, 1]
        return {c.component_id: float(v) for c, v in zip(rows, p)}

    def contributions(self, ds, rows: list[Candidate]) -> dict[str, dict[str, float]]:
        """Per-alert SHAP-style contributions (xgboost pred_contribs), log-odds."""
        import xgboost
        booster = self.model.get_booster()
        dm = xgboost.DMatrix(_features(ds, rows), feature_names=list(signal_names(ds)))
        contribs = booster.predict(dm, pred_contribs=True)
        out = {}
        for c, row in zip(rows, contribs):
            out[c.component_id] = {k: round(float(v), 6)
                                   for k, v in zip(signal_names(ds), row[:-1])}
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

    def supports(self, ds):
        if "graph" not in ds.extras or "config" not in ds.meta:
            return "GraphSAGE needs the synthetic relationship graph"
        return None

    def _graphs(self, ds):
        from ..gnn import build_component_graphs
        if "component_graphs" not in ds.extras:
            ds.extras["component_graphs"] = build_component_graphs(
                ds.meta["config"], ds.extras["graph"])
        return ds.extras["component_graphs"]

    def select(self, ds, design, capacity=None):
        check_design(design)
        from ..gnn import select_gnn_model
        legacy = _legacy(capacity)
        rows_in = design if legacy else inner_design(ds.seed, design)
        rec = select_gnn_model(ds.meta["config"], rows_in, ds.extras["graph"], ds.costs)
        if rec["winner"] is None:
            raise ModelAdmissionFailure("no GraphSAGE configuration admitted")
        self.hyperparameters = rec["winner_hyperparameters"]
        self.selection = {"winner": rec["winner"],
                          "winner_selection_expected_loss": rec["winner_expected_loss"],
                          "selection_rows": ("published protocol" if legacy
                                             else f"inner split of train (1 in {INNER_SHARE})")}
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
        # D5 pre-registered candidates and the learned-model ablation.
        "hand_weighted:ip10": lambda: HandWeighted(ip_share=0.10),
        "hand_weighted:ip20": lambda: HandWeighted(ip_share=0.20),
        "xgboost:no_ip_sharing": lambda: Ablated(XGBoost(), ("ip_sharing",)),
    }
    return out


DEFAULT_DETECTORS = ("random", "transaction_level", "single:device_sharing",
                     "hand_weighted", "logistic_regression", "xgboost")
