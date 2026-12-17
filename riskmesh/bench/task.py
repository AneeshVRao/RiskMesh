"""The common task and the dataset container (roadmap M1).

Task: given transactions and a candidate group of accounts (a connected
component of shared infrastructure), decide whether the group is coordinated
abuse. Every dataset -- the synthetic world today, IBM AML and Elliptic2
through adapters -- is turned into a `BenchDataset`:

  candidates   one `evaluate.Candidate` per group, with a time-respecting
               split, label-free signals, and the label kept apart
  test_rings   ring id -> member accounts, for ring recovery
  costs        the dataset's pre-registered cost model (design rows only)
  extras       label-free per-group features some detectors need
               (e.g. the per-transaction rule's score, the graph)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..comparisons import transaction_level_scores
from ..config import Config
from ..costmodel import (DESIGN_SPLITS, _dataset, dataset_difficulty_check, derive_costs,
                         reference_design)
from ..evaluate import Candidate, build_candidates
from ..score import score_all
from .subgraphs import synthetic_subgraphs

SCHEMA = "riskmesh-bench/dataset@1"


@dataclass
class BenchDataset:
    name: str
    seed: int
    candidates: list[Candidate]
    test_rings: dict[str, set[str]]
    ring_types: dict[str, str]
    costs: dict[str, Any]
    coverage_fraction: float = 0.5
    split_days: dict[str, int] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def view(self) -> "DetectorView":
        """What a detector may see: no candidates, no labels, no test rings."""
        return DetectorView(self.name, self.seed, self.costs, self.split_days,
                            self.extras, self.meta)

    def rows(self, *splits: str) -> list[Candidate]:
        return [c for c in self.candidates if c.split in splits]

    def design(self) -> list[Candidate]:
        return self.rows(*DESIGN_SPLITS)

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"schema": SCHEMA, "name": self.name, "seed": self.seed}
        for s in ("train", "validation", "test"):
            rows = self.rows(s)
            out[s] = {"components": len(rows),
                      "positive": sum(1 for c in rows if c.is_positive)}
        out["test_rings"] = len(self.test_rings)
        out.update({k: v for k, v in self.meta.items() if k != "config"})
        return out


@dataclass(frozen=True)
class DetectorView:
    """The label-free slice of a BenchDataset handed to detectors.

    Rows reach a detector only through the protocol (design rows to fit(),
    label-stripped rows to score()); this view carries the rest a detector may
    legitimately use: costs, unlabelled extras (graph, weights, transaction-level
    scores) and the generator config.
    """
    name: str
    seed: int
    costs: dict[str, Any]
    split_days: dict[str, int]
    extras: dict[str, Any]
    meta: dict[str, Any]

    def view(self) -> "DetectorView":
        return self


def synthetic_dataset(cfg: Config | None = None, check_difficulty: bool = True,
                      name: str = "synthetic") -> BenchDataset:
    """The RiskMesh synthetic world as a BenchDataset.

    Raises `costmodel.DatasetDifficultyFailure` when the seed's world is too
    easy to evaluate on (checked with the fixed reference scorer on design
    rows only). Callers count such seeds as skipped.
    """
    cfg = cfg or Config()
    if check_difficulty:
        dataset_difficulty_check(cfg, reference_design(cfg))
    txns, labels, graph, splits = _dataset(cfg)
    scores = score_all(cfg, txns, graph)
    cands = build_candidates(cfg, graph, scores, splits, labels)

    design = [c for c in cands if c.split in DESIGN_SPLITS]
    design_ids = {c.component_id for c in design}
    txn_level, _ = transaction_level_scores(txns, graph, design_ids)

    test_rings: dict[str, set[str]] = {}
    ring_types: dict[str, str] = {}
    for lb in labels:
        if lb.ring_id:
            ring_types[lb.ring_id] = lb.ring_type
            if lb.active_period == "test":
                test_rings.setdefault(lb.ring_id, set()).add(lb.account_id)

    return BenchDataset(
        name=name,
        seed=cfg.seed,
        candidates=cands,
        test_rings=test_rings,
        ring_types=ring_types,
        costs=derive_costs(design),
        coverage_fraction=cfg.positive_component_ring_fraction,
        split_days={"train": cfg.train_days, "validation": cfg.val_days,
                    "test": cfg.test_days},
        extras={"transaction_level": txn_level, "graph": graph,
                "weights": dict(cfg.weights),
                "subgraphs": synthetic_subgraphs(cfg, graph)},
        meta={"config_fingerprint": cfg.fingerprint(), "config": cfg,
              "generator": "riskmesh.generate", "scale": cfg.scale,
              "v2": cfg.v2_enabled, "drift_strength": cfg.drift_strength},
    )
