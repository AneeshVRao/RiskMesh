"""Online scoring, the alert queue and the daily analyst review (roadmap M6).

One `LiveRun` replays a world:

1. **Warm start.** Training and validation transactions go into the
   incremental graph with no alerts, as history a real deployment would have.
   At the end of training the run fixes, from the training window only
   (RM-M1): the degree caps, the scoring context, the alert line (the training
   score quantile at `1 - max_review_rate`), the daily review budget
   `k = ceil(max_review_rate x training components / test days)` (the
   benchmark reviews that share of a period's components over the period; this
   spreads the same number over the test days) and the
   drift reference (the components each training day touched, scored as they
   stood at the end of that day -- the same sample the live monitor sees).
2. **Stream.** Each test-period transaction updates the graph; only the
   components it changed are rescored. A component is an *open alert* while its
   score is at or above the alert line and it holds an account no review has
   seen. Per-event latency (graph update + scoring + queue) is measured.
3. **Review.** At the end of each day the analyst takes the k highest-scoring
   open alerts. Ranking by score, not a fixed cutoff, means the whole budget
   is used even when scores drift (the M4 finding: under drift a fixed cutoff
   used 5% of a 20% budget). The simulated analyst decides with the benchmark's
   positive rule; the decision is logged as a label available
   `label_delay_days` later.

Labels are read only by the analyst and the scoreboard, never by the scorer or
the ranking: shuffling them changes decisions, not which components are
reviewed (tests/test_live.py 05).
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..bench.capacity import CAPACITIES
from ..config import Config
from ..generate import Label, Txn
from ..graph import Component
from ..score import ScoringContext, score_component
from .drift import DriftMonitor
from .incgraph import IncrementalGraph, train_caps

MINUTES_PER_DAY = 1440


class Scorer(Protocol):
    name: str

    def score(self, comp: Component) -> tuple[float, dict[str, float]]: ...


class HandWeightedScorer:
    """The Tier 0 scorer: `score.score_component` with a frozen context.

    Hubs found live are added to the context's common infrastructure as they
    appear (label-free), so signals stop counting them, as they do for the
    train-window caps.
    """

    name = "hand_weighted"

    def __init__(self, cfg: Config, ctx: ScoringContext) -> None:
        self.cfg, self.ctx = cfg, ctx

    def score(self, comp: Component) -> tuple[float, dict[str, float]]:
        s = score_component(self.cfg, comp, self.ctx)
        return s.score, {k: v.normalized for k, v in s.signals.items()}


class ShippedScorer:
    """The registry's shipped graph detector (an `edge_sgc` variant) as the
    live scorer.

    Fitted once, at the end of the training window, on the live graph's own
    components as they stand then: the same moment and the same data that fix
    the alert line and the review budget, so nothing from the validation or
    test period reaches the model (review finding 3: fitting on the batch
    benchmark's design rows used subgraphs built over the whole window). Each
    component's training label is the benchmark's positive rule, read from the
    labels passed to the run; labels reach the model only through those
    training rows, as in the batch protocol. Live components are turned into
    subgraphs with the benchmark's own builder and embedded afresh on every
    call, because a live component keeps its id while it grows. Values cut as
    common infrastructure (training caps, then live hubs) link nothing. The
    signal dict comes from the hand-weighted scorer, so the drift panel
    watches the same inputs whichever model ranks the queue.
    """

    def __init__(self, cfg: Config, graph: IncrementalGraph, hand: HandWeightedScorer,
                 detector: str = "edge_sgc") -> None:
        from ..bench.detectors import EdgeSGC, registry
        model = registry()[detector]()
        if not isinstance(model, EdgeSGC):
            raise ValueError(f"live scoring supports the edge_sgc family, not {detector!r}")
        self.cfg, self.graph, self.hand, self.model = cfg, graph, hand, model
        self.name = f"shipped:{detector}"
        self.fitted = False

    def _subgraph(self, comp: Component):
        from types import SimpleNamespace

        from ..bench.subgraphs import synthetic_subgraphs
        capped = {attr: self.graph.caps[attr] | self.graph.hubs[attr] for attr in self.graph.caps}
        stub = SimpleNamespace(capped=capped, components=[comp])
        return synthetic_subgraphs(self.cfg, stub)[comp.component_id]

    def fit(self, comps: list[Component], positive: list[bool], seed: int) -> None:
        from types import SimpleNamespace
        if len(set(positive)) < 2:
            raise ValueError("the training window needs positive and negative components "
                             "to fit the shipped model")
        view = SimpleNamespace(seed=seed, extras={"subgraphs": {c.component_id: self._subgraph(c)
                                                                for c in comps}})
        rows = [SimpleNamespace(component_id=c.component_id, split="train", is_positive=p)
                for c, p in zip(comps, positive)]
        self.model.fit(view, rows)
        self.fitted = True

    def score(self, comp: Component) -> tuple[float, dict[str, float]]:
        if not self.fitted:
            raise RuntimeError("ShippedScorer.score before fit")
        return self.model.score_subgraph(self._subgraph(comp)), self.hand.score(comp)[1]


@dataclass
class _State:
    score: float = 0.0
    alerted_at: int | None = None
    reviewed: set[str] = field(default_factory=set)
    decision: str = ""
    open: bool = False


def _quantile(xs: list[float], q: float) -> float:
    if not xs:
        return math.inf
    xs = sorted(xs)
    i = min(len(xs) - 1, max(0, math.ceil(q * len(xs)) - 1))
    return xs[i]


def _summ(xs: list[float]) -> dict[str, Any]:
    if not xs:
        return {"n": 0, "median": None, "p90": None, "max": None}
    return {"n": len(xs), "median": round(_quantile(xs, 0.5), 2),
            "p90": round(_quantile(xs, 0.9), 2), "max": round(max(xs), 2)}


class LiveRun:
    def __init__(self, cfg: Config, txns: list[Txn], labels: list[Label],
                 capacity: str = "normal", scorer: Scorer | None = None,
                 label_delay_days: int = 1, live_caps: bool = True,
                 detector: str | None = None) -> None:
        self.cfg = cfg
        self.capacity = CAPACITIES[capacity]
        if self.capacity.max_review_rate is None:
            raise ValueError(f"capacity {capacity!r} has no review rate")
        self.capacity_name = capacity
        self.txns = sorted(txns, key=lambda t: (t.ts_minute, t.txn_id))
        self.labels = labels
        self.label_delay_days = label_delay_days
        caps = train_caps(cfg, txns)
        self.graph = IncrementalGraph(cfg, caps, live_caps=live_caps)
        start, end = cfg.split_boundaries["train"]
        train = [t for t in txns if start <= t.ts_minute // MINUTES_PER_DAY < end]
        bad = sum(1 for t in train if t.is_refund or t.status == "failed")
        self.ctx = ScoringContext({v for vals in caps.values() for v in vals},
                                  bad / max(1, len(train)))
        self.hand = HandWeightedScorer(cfg, self.ctx)
        if scorer is None and detector is not None:
            scorer = ShippedScorer(cfg, self.graph, self.hand, detector)
        self.scorer = scorer or self.hand
        self.events: list[dict[str, Any]] = []
        self.state: dict[str, _State] = {}

        # Evaluation only: the analyst and the scoreboard read these.
        self._ring_of = {lb.account_id: lb.ring_id for lb in labels if lb.ring_id}
        self.test_rings: dict[str, set[str]] = defaultdict(set)
        self.ring_types: dict[str, str] = {}
        for lb in labels:
            if lb.ring_id and lb.active_period == "test":
                self.test_rings[lb.ring_id].add(lb.account_id)
                self.ring_types[lb.ring_id] = lb.ring_type

    # -- evaluation helpers (labels) ------------------------------------
    def _analyst(self, comp: Component) -> str:
        counts: dict[str, int] = defaultdict(int)
        for a in comp.accounts:
            r = self._ring_of.get(a)
            if r:
                counts[r] += 1
        if counts:
            _, n = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
            if n >= self.cfg.positive_component_ring_fraction * len(comp.accounts):
                return "confirmed"
        return "cleared"

    def _covered_rings(self, comp: Component) -> list[str]:
        hits: dict[str, int] = defaultdict(int)
        for a in comp.accounts:
            r = self._ring_of.get(a)
            if r in self.test_rings:
                hits[r] += 1
        need = self.cfg.positive_component_ring_fraction
        return sorted(r for r, n in hits.items() if n >= need * len(self.test_rings[r]))

    # -- the run --------------------------------------------------------
    def _fit_reference(self) -> None:
        comps = self.graph.components()
        if isinstance(self.scorer, ShippedScorer):
            self.scorer.fit(comps, [self._analyst(c) == "confirmed" for c in comps],
                            self.cfg.seed)
        scored = [self.scorer.score(c) for c in comps]
        rate = self.capacity.max_review_rate
        self.alert_line = _quantile([s for s, _ in scored], 1 - rate)
        # The benchmark reviews `rate` of a period's components over that
        # period; live spreads the same number of reviews over the test days.
        self.k = max(1, math.ceil(rate * len(comps) / self.cfg.test_days))
        self.train_components = len(comps)
        self.drift = DriftMonitor(self._drift_ref)

    def _reference_day(self, touched: set[str]) -> None:
        """Signals of the components one training day touched, as they stood
        at the end of that day: the same sample the drift monitor sees live."""
        day: dict[str, list[float]] = defaultdict(list)
        for cid in sorted(touched):
            comp = self.graph.component(cid)
            if len(comp.accounts) >= 2 and comp.component_id == cid:
                for name, v in self.hand.score(comp)[1].items():
                    day[name].append(v)
        if day:
            self._drift_ref.append(dict(day))

    def _update(self, cid: str, minute: int) -> None:
        comp = self.graph.component(cid)
        if len(comp.accounts) < 2:
            self.state.pop(cid, None)
            return
        st = self.state.setdefault(cid, _State())
        st.score, sig = self.scorer.score(comp)
        self._day_signals[cid] = sig
        unseen = len(comp.accounts - st.reviewed) > 0
        was_open = st.open
        st.open = st.score >= self.alert_line and unseen
        if st.open and not was_open:
            if st.alerted_at is None:
                st.alerted_at = minute
            self.events.append({"t": minute, "type": "alert", "component": cid,
                                "score": round(st.score, 4), "size": len(comp.accounts)})
        if st.open:
            for r in self._covered_rings(comp):
                self._first_alert.setdefault(r, minute)

    def _merge_state(self, survivor: str, absorbed: list[str], minute: int,
                     kind: str = "merge") -> None:
        """Move what the queue knows about absorbed ids onto the survivor:
        accounts already reviewed, the first alert time, and whether an alert
        is open (so a merge or rename does not raise a second alert)."""
        st = self.state.setdefault(survivor, _State())
        for a in absorbed:
            old = self.state.pop(a, None)
            self._day_signals.pop(a, None)
            self.events.append({"t": minute, "type": kind, "component": survivor,
                                "absorbed": a})
            if old is None:
                continue
            st.reviewed |= old.reviewed
            st.open = st.open or old.open
            if old.alerted_at is not None:
                st.alerted_at = min(x for x in (st.alerted_at, old.alerted_at) if x is not None)

    def _review(self, day: int) -> None:
        open_ = sorted(((st.score, cid) for cid, st in self.state.items() if st.open),
                       key=lambda x: (-x[0], x[1]))
        minute = (day + 1) * MINUTES_PER_DAY
        for score, cid in open_[: self.k]:
            comp = self.graph.component(cid)
            if comp.component_id != cid:
                raise RuntimeError(f"queue holds {cid}, which is now part of "
                                   f"{comp.component_id}: an id change was not reported")
            st = self.state[cid]
            decision = self._analyst(comp)
            st.reviewed = set(comp.accounts)
            st.decision, st.open = decision, False
            self.reviews.append((day, cid))
            self.events.append({"t": minute, "type": "review", "component": cid,
                                "score": round(score, 4), "size": len(comp.accounts),
                                "decision": decision,
                                "label_available_t": minute
                                + self.label_delay_days * MINUTES_PER_DAY})
            if decision == "confirmed":
                for r in self._covered_rings(comp):
                    if r not in self._caught:
                        self._caught[r] = minute
                        self._caught_by[r] = cid
        n_rev = min(self.k, len(open_))
        self._budget_days.append((day, n_rev, len(open_)))
        confirmed = sum(1 for e in self.events[len(self.events) - n_rev:]
                        if e.get("decision") == "confirmed") if n_rev else 0
        self.drift.observe(day, list(self._day_signals.values()), n_rev, confirmed)
        self._day_signals = {}

    def run(self) -> dict[str, Any]:
        """Replay the stream once. A LiveRun holds the graph and the queue it
        built, so a second call would replay onto them; make a new LiveRun."""
        if getattr(self, "_ran", False):
            raise RuntimeError("LiveRun.run() replays once; make a new LiveRun")
        self._ran = True
        cfg = self.cfg
        test_start = cfg.split_boundaries["test"][0] * MINUTES_PER_DAY
        train_end = cfg.split_boundaries["train"][1] * MINUTES_PER_DAY
        self.reviews: list[tuple[int, str]] = []
        self._first_alert: dict[str, int] = {}
        self._caught: dict[str, int] = {}
        self._caught_by: dict[str, str] = {}
        self._budget_days: list[tuple[int, int, int]] = []
        self._day_signals: dict[str, dict[str, float]] = {}
        ring_start: dict[str, int] = {}
        latencies: list[float] = []
        fitted = False
        day = None
        warm_day, warm_touched = None, set()
        self._drift_ref: list[dict[str, list[float]]] = []
        for t in self.txns:
            if not fitted and t.ts_minute >= train_end:
                self._reference_day(warm_touched)
                self._fit_reference()
                fitted = True
            if t.ts_minute < test_start:
                ch = self.graph.add(t)
                for hub in ch.new_hubs:   # hubs cut in validation stop counting too
                    self.ctx.common_infra.add(hub.split(":", 1)[1])
                if not fitted:  # drift reference: what a training day looks like
                    wd = t.ts_minute // MINUTES_PER_DAY
                    if wd != warm_day:
                        self._reference_day(warm_touched)
                        warm_day, warm_touched = wd, set()
                    warm_touched.update(ch.touched)
                continue
            d = t.ts_minute // MINUTES_PER_DAY
            if day is not None and d != day:
                for dd in range(day, d):
                    self._review(dd)
            day = d
            r = self._ring_of.get(t.account_id)
            if r in self.test_rings:
                ring_start.setdefault(r, t.ts_minute)
            t0 = time.perf_counter_ns()
            ch = self.graph.add(t)
            for hub in ch.new_hubs:
                attr, value = hub.split(":", 1)
                self.ctx.common_infra.add(value)
                self.events.append({"t": t.ts_minute, "type": "hub", "value": hub})
            for old in ch.split_from:
                st = self.state.pop(old, None)
                self.events.append({"t": t.ts_minute, "type": "split", "component": old,
                                    "into": ch.split})
                if st is not None:
                    for piece in ch.split:
                        p = self.state.setdefault(piece, _State())
                        p.reviewed = st.reviewed & self.graph.component(piece).accounts
                        p.alerted_at = st.alerted_at
            if ch.merged:
                self._merge_state(ch.component_id, ch.merged, t.ts_minute)
            if ch.renamed:
                self._merge_state(ch.component_id, ch.renamed, t.ts_minute, kind="rename")
            for cid in ch.touched:
                self._update(cid, t.ts_minute)
            latencies.append((time.perf_counter_ns() - t0) / 1e6)
        if not fitted:
            self._reference_day(warm_touched)
            self._fit_reference()
        if day is not None:
            last = cfg.split_boundaries["test"][1] - 1
            for dd in range(day, max(day, last) + 1):
                self._review(dd)
        self._ring_start = ring_start
        return self._summary(ring_start, latencies)

    def ring_overlay(self) -> dict[str, Any]:
        """Ground truth for playback and evaluation; never read by the run."""
        return {r: {"type": self.ring_types.get(r, ""), "members": len(m),
                    "first_txn_t": self._ring_start.get(r),
                    "first_alert_t": self._first_alert.get(r),
                    "caught_t": self._caught.get(r),
                    "caught_by": self._caught_by.get(r)}
                for r, m in sorted(self.test_rings.items())}

    def _summary(self, ring_start: dict[str, int], latencies: list[float]) -> dict[str, Any]:
        rings = sorted(self.test_rings)
        tta = {r: (self._first_alert[r] - ring_start[r]) / 60 for r in rings
               if r in self._first_alert and r in ring_start}
        ttd = {r: (self._caught[r] - ring_start[r]) / 60 for r in rings
               if r in self._caught and r in ring_start}
        by_type: dict[str, dict[str, int]] = {}
        for r in rings:
            row = by_type.setdefault(self.ring_types.get(r, ""), {"rings": 0, "caught": 0})
            row["rings"] += 1
            row["caught"] += int(r in self._caught)
        days = len(self._budget_days)
        used = sum(u for _, u, _ in self._budget_days)
        decisions = [e["decision"] for e in self.events if e["type"] == "review"]
        lat = sorted(latencies)
        return {
            "schema": "riskmesh/live@1",
            "world": {"fingerprint": self.cfg.fingerprint(), "seed": self.cfg.seed,
                      "scale": self.cfg.scale},
            "scorer": self.scorer.name,
            "capacity": {"name": self.capacity_name,
                         "max_review_rate": self.capacity.max_review_rate},
            "alert_line": round(self.alert_line, 6) if math.isfinite(self.alert_line) else None,
            "events_streamed": len(latencies),
            "latency_ms": {"p50": round(_quantile(lat, 0.5), 3) if lat else None,
                           "p95": round(_quantile(lat, 0.95), 3) if lat else None,
                           "p99": round(_quantile(lat, 0.99), 3) if lat else None,
                           "max": round(lat[-1], 3) if lat else None,
                           "events": len(lat)},
            "rings": {"in_test": len(rings), "caught": len(self._caught),
                      "caught_rate": round(len(self._caught) / len(rings), 4) if rings else None,
                      "alerted": len(self._first_alert),
                      "by_type": dict(sorted(by_type.items()))},
            "time_to_alert_hours": {**_summ(list(tta.values())),
                                    "per_ring": {r: round(v, 2) for r, v in sorted(tta.items())}},
            "time_to_detection_hours": {**_summ(list(ttd.values())),
                                        "per_ring": {r: round(v, 2) for r, v in sorted(ttd.items())}},
            "budget": {"k_per_day": self.k, "train_components": self.train_components,
                       "days": days, "reviews": used,
                       "used_rate": round(used / (self.k * days), 4) if days else None},
            "queue": {"confirmed": decisions.count("confirmed"),
                      "cleared": decisions.count("cleared"),
                      "merges": sum(1 for e in self.events if e["type"] == "merge"),
                      "splits": sum(1 for e in self.events if e["type"] == "split"),
                      "live_hubs": sum(1 for e in self.events if e["type"] == "hub"),
                      "renames": sum(1 for e in self.events if e["type"] == "rename"),
                      "daily": [{"day": d, "open_before_review": n_open, "reviewed": n_rev}
                                for d, n_rev, n_open in self._budget_days]},
            "drift": self.drift.summary(),
        }
