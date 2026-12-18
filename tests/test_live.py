"""Live RiskMesh checks (roadmap M6): incremental graph, online scoring,
analyst queue, drift monitor, recorded run.

Run directly (`python tests/test_live.py`) or under pytest. Standard library
only, so the Tier 0 CI job runs every check.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.config import Config  # noqa: E402
from riskmesh.generate import Txn, generate  # noqa: E402
from riskmesh.graph import build_graph  # noqa: E402

PASSED: list[str] = []
SKIPPED: list[str] = []
_WORLDS: dict = {}


def _ok(name: str) -> None:
    PASSED.append(name)
    print(f"[ok] {name}")


def _world(cfg: Config):
    key = cfg.fingerprint()
    if key not in _WORLDS:
        _WORLDS[key] = generate(cfg)
    return _WORLDS[key]


def _txn(i: int, minute: int, account: str, device: str = "", ip: str = "",
         instrument: str = "") -> Txn:
    return Txn(f"t{i}", minute, account, device or f"d_{account}", ip or f"ip_{account}",
               instrument or f"pi_{account}", "m1", 10.0, "captured", 0, 30)


def _shape(components):
    return [(c.component_id, sorted(c.accounts), sorted(t.txn_id for t in c.txns))
            for c in components]


def test_01_matches_batch_graph() -> None:
    from riskmesh.live.incgraph import IncrementalGraph, train_caps
    from riskmesh.scenarios import scenario
    for cfg in (Config(), scenario("synthetic-v2", seed=3)):
        txns, _ = _world(cfg)
        g = IncrementalGraph(cfg, train_caps(cfg, txns), live_caps=False)
        for t in sorted(txns, key=lambda t: (t.ts_minute, t.txn_id)):
            g.add(t)
        batch = build_graph(cfg, txns)
        assert _shape(g.components()) == _shape(batch.components), cfg.fingerprint()
        assert g.hubs == {a: set() for a in batch.capped}
    _ok("01 incremental graph equals the batch graph when no new hubs are cut")


def test_02_merge_keeps_smaller_id() -> None:
    from riskmesh.live.incgraph import IncrementalGraph
    cfg = replace(Config(), min_edge_txns=1)
    g = IncrementalGraph(cfg, {"device_id": set(), "ip_id": set(), "instrument_id": set()})
    g.add(_txn(1, 0, "a1", device="dA"))
    g.add(_txn(2, 1, "a2", device="dA"))
    g.add(_txn(3, 2, "b1", device="dB"))
    ch = g.add(_txn(4, 3, "b2", device="dB"))
    assert ch.component_id == "c_b1", ch
    ch = g.add(_txn(5, 4, "b2", device="dA"))  # b2 now also uses a's device
    assert ch.component_id == "c_a1", ch
    assert ch.merged == ["c_b1"], ch
    assert sorted(g.component("c_a1").accounts) == ["a1", "a2", "b1", "b2"]
    assert len(g.component("c_a1").txns) == 5
    _ok("02 two groups merge into the smaller id and the merge is reported")


def test_03_live_hub_splits() -> None:
    from riskmesh.live.incgraph import IncrementalGraph
    cfg = replace(Config(), min_edge_txns=1)
    cap = cfg.max_ip_degree
    g = IncrementalGraph(cfg, {"device_id": set(), "ip_id": set(), "instrument_id": set()})
    g.add(_txn(1, 0, "a1", device="dA"))
    g.add(_txn(2, 1, "a2", device="dA"))   # a1-a2 through a device
    g.add(_txn(3, 2, "a1", ip="hot"))
    xs = [f"x{i:02d}" for i in range(cap)]  # with a1, cap + 1 accounts on "hot"
    for i, x in enumerate(xs[:-1]):
        ch = g.add(_txn(10 + i, 3 + i, x, ip="hot"))
    assert g.size(ch.component_id) == cap + 1, g.size(ch.component_id)
    ch = g.add(_txn(99, 99, xs[-1], ip="hot"))
    assert ch.new_hubs == ["ip_id:hot"], ch
    assert g.hubs["ip_id"] == {"hot"}
    assert _shape(g.components()) == [("c_a1", ["a1", "a2"], ["t1", "t2", "t3"])], \
        _shape(g.components())
    assert ch.split == ["c_a1"], ch
    _ok("03 a value that turns into a hub after training is cut and its component split")


def _run(cfg: Config, **kw):
    from riskmesh.live.engine import LiveRun
    txns, labels = _world(cfg)
    run = LiveRun(cfg, txns, labels, **kw)
    return run, run.run()


def test_04_run_catches_rings_within_budget() -> None:
    run, s = _run(Config())
    assert s["rings"]["caught"] >= 1, s["rings"]
    tta, ttd = s["time_to_alert_hours"]["per_ring"], s["time_to_detection_hours"]["per_ring"]
    for r, hours in ttd.items():
        assert r in tta and 0 <= tta[r] <= hours, (r, tta.get(r), hours)
    per_day: dict = {}
    for day, _ in run.reviews:
        per_day[day] = per_day.get(day, 0) + 1
    assert max(per_day.values()) <= s["budget"]["k_per_day"], per_day
    assert s["latency_ms"]["p95"] is not None and s["latency_ms"]["events"] > 0
    print(f"     shipped seed: caught {s['rings']['caught']}/{s['rings']['in_test']} rings, "
          f"k {s['budget']['k_per_day']}/day, latency p95 {s['latency_ms']['p95']} ms")
    _ok("04 a run catches rings, alerts before it confirms, and stays within the daily budget")


def test_05_labels_never_steer_the_queue() -> None:
    import inspect
    import random
    from riskmesh.generate import Label
    from riskmesh.live.engine import HandWeightedScorer
    assert list(inspect.signature(HandWeightedScorer.score).parameters) == ["self", "comp"]
    cfg = Config()
    txns, labels = _world(cfg)
    run_a, _ = _run(cfg)
    accounts = [lb.account_id for lb in labels]
    shuffled = accounts[:]
    random.Random(0).shuffle(shuffled)
    fake = [Label(acc, *lb[1:]) for acc, lb in zip(shuffled, labels)]
    from riskmesh.live.engine import LiveRun
    run_b = LiveRun(cfg, txns, fake)
    run_b.run()
    assert run_a.reviews == run_b.reviews
    assert [e["decision"] for e in run_a.events if e["type"] == "review"] != \
        [e["decision"] for e in run_b.events if e["type"] == "review"]
    _ok("05 the scorer takes no labels and shuffled labels change decisions, not the queue")


class _Constant:
    name = "constant"

    def score(self, comp):
        return 1.0, {}


def test_06_cleared_component_reopens_when_it_grows() -> None:
    from riskmesh.live.engine import LiveRun
    cfg = replace(Config(), min_edge_txns=1)
    day0 = cfg.split_boundaries["test"][0] * 1440
    T = day0 // 1440
    txns = [_txn(1, 10, "p1", device="dP"), _txn(2, 20, "p2", device="dP"),
            _txn(3, day0 + 5, "a1", device="dA"), _txn(4, day0 + 6, "a2", device="dA"),
            _txn(5, day0 + 1440 + 5, "a3", device="dA")]
    run = LiveRun(cfg, txns, [], scorer=_Constant())
    s = run.run()
    assert (T, "c_a1") in run.reviews and (T + 1, "c_a1") in run.reviews, run.reviews
    assert s["budget"]["k_per_day"] == 1
    assert s["rings"]["in_test"] == 0 and s["rings"]["caught_rate"] is None
    _ok("06 a reviewed component reopens when it gains an account; no rings reports None")


def test_07_drift_monitor() -> None:
    from riskmesh.live.drift import PSI_ALERT, DriftMonitor, psi
    from riskmesh.scenarios import scenario
    ref = [i / 100 for i in range(100)]
    assert psi(ref, ref) == 0.0
    assert psi(ref, [0.95] * 100) > 0.25
    days = [{"x": [((i * 7 + d) % 100) / 100 for i in range(60)]} for d in range(5)]
    mon = DriftMonitor(days)
    assert 0 < mon.lines["x"] < PSI_ALERT, mon.lines
    mon.observe(30, [{"x": 0.97}] * 40, reviews=4, confirmed=1)
    row = mon.daily()[0]
    assert row["alert"] and row["over"] == ["x"] and row["confirm_rate"] == 0.25, row
    assert DriftMonitor(days[:2]).lines["x"] == PSI_ALERT  # too few days: fixed line
    for seed in (1, 2, 3):
        _, plain = _run(scenario("synthetic", seed=seed))
        flagged = plain["drift"]["days_flagged"]
        assert len(flagged) <= 2, (seed, flagged)
        fixed = sum(1 for d in plain["drift"]["daily"]
                    if any(v > PSI_ALERT for v in d["psi"].values()))
        print(f"     plain world seed {seed}: calibrated lines flag {len(flagged)} of 6 days, "
              f"a fixed 0.25 line {fixed}")
    _ok("07 PSI basics; training-calibrated lines keep the plain world mostly quiet")


def test_08_cli_records_a_run() -> None:
    import json
    import tempfile
    from riskmesh.live.__main__ import record
    with tempfile.TemporaryDirectory() as t:
        out = Path(t)
        folder, s1 = record("synthetic", 1, "normal", out / "a", track=False)
        for f in ("summary.json", "events.jsonl", "rings.json", "LIVE.md"):
            assert (folder / f).is_file(), f
        page = (folder / "LIVE.md").read_text(encoding="utf-8")
        assert "p95" in page and f"{s1['rings']['caught']} of {s1['rings']['in_test']}" in page
        _, s2 = record("synthetic", 1, "normal", out / "b", track=False)
        strip = lambda s: {k: v for k, v in s.items() if k != "latency_ms"}  # noqa: E731
        assert strip(s1) == strip(s2)
        assert (out / "a" / folder.name / "events.jsonl").read_text() == \
            (out / "b" / folder.name / "events.jsonl").read_text()
        rings = json.loads((folder / "rings.json").read_text(encoding="utf-8"))
        assert sum(1 for r in rings.values() if r["caught_t"] is not None) == s1["rings"]["caught"]
        events = (folder / "events.jsonl").read_text(encoding="utf-8")
        assert "ring_id" not in events and "is_positive" not in events
    _ok("08 the CLI writes summary, events, ring overlay and page; reruns repeat exactly")


def test_09_console_payloads() -> None:
    import json
    import tempfile
    from riskmesh.api import live_payloads as lp
    from riskmesh.live.__main__ import record
    with tempfile.TemporaryDirectory() as t:
        out = Path(t)
        folder, summ = record("synthetic", 1, "normal", out, track=False)
        (out / "not-a-run").mkdir()                      # no summary.json: not listed
        (out / "stray.txt").write_text("x")
        listing = lp.live_runs(out)
        assert [r["name"] for r in listing["runs"]] == [folder.name], listing
        row = listing["runs"][0]
        assert row["rings_caught"] == summ["rings"]["caught"]
        assert row["latency_p95_ms"] == summ["latency_ms"]["p95"]

        hidden = lp.live_run(out, folder.name, show_labels=False)
        assert hidden["rings"] is None and hidden["labels_shown"] is False
        assert "per_ring" not in json.dumps(hidden["summary"])
        assert len(hidden["events"]) == len(
            (folder / "events.jsonl").read_text(encoding="utf-8").splitlines())
        assert hidden["days"] == sorted({e["day"] for e in hidden["events"]})
        reviews = [e for e in hidden["events"] if e["type"] == "review"]
        assert reviews and not any("decision" in e for e in reviews), "decision is ground truth"
        assert all("decision" in e for e in lp.live_run(out, folder.name, True)["events"]
                   if e["type"] == "review")
        q = hidden["summary"]["queue"]["daily"]
        assert [d["day"] for d in q] == list(range(24, 30)), q
        assert sum(d["reviewed"] for d in q) == hidden["summary"]["budget"]["reviews"]
        assert all(d["reviewed"] <= d["open_before_review"] for d in q), q
        for e in hidden["events"]:   # end-of-day reviews belong to the day they close
            assert e["day"] == ((e["t"] - 1) // 1440 if e["type"] == "review" else e["t"] // 1440)
        assert max(hidden["days"]) <= 29, hidden["days"]
        shown = lp.live_run(out, folder.name, show_labels=True)
        assert shown["rings"] and shown["labels_shown"] is True
        assert shown["summary"]["time_to_detection_hours"]["per_ring"]

        for bad in ("..", "../x", "not-a-run", "nope", "a/b", "", folder.name + "/"):
            assert lp.live_run(out, bad, show_labels=True) is None, bad
        assert lp.live_runs(out / "missing") == {"runs": []}
    _ok("09 console payloads: runs listed, labels only on request, names checked against the listing")


def test_10_shipped_model_scores_live() -> None:
    try:
        import numpy  # noqa: F401
        import sklearn  # noqa: F401
    except ImportError:
        SKIPPED.append("10")
        print("[skip] 10 shipped-model scorer needs numpy and scikit-learn (full CI job)")
        return
    import inspect
    from riskmesh.graph import Component
    from riskmesh.live.engine import LiveRun, ShippedScorer
    assert list(inspect.signature(ShippedScorer.score).parameters) == ["self", "comp"]
    cfg = Config()
    txns, labels = _world(cfg)
    run = LiveRun(cfg, txns, labels, detector="edge_sgc")
    s = run.run()
    assert s["scorer"] == "shipped:edge_sgc", s["scorer"]
    assert s["budget"]["reviews"] <= s["budget"]["k_per_day"] * cfg.test_days
    assert s["rings"]["caught"] >= 1, s["rings"]
    assert s["drift"]["daily"], "the drift panel still reads the hand-weighted signals"
    # Scores follow a component's contents, never its id (no cache by id).
    big = max(run.graph.components(), key=lambda c: len(c.accounts))
    twin = Component("someone_else", set(big.accounts), list(big.txns))
    assert run.scorer.score(big)[0] == run.scorer.score(twin)[0]
    smaller = Component(big.component_id, set(list(sorted(big.accounts))[:2]),
                        [t for t in big.txns if t.account_id in sorted(big.accounts)[:2]])
    assert run.scorer.score(smaller)[0] != run.scorer.score(big)[0]
    hand = _run(cfg)[1]
    print(f"     shipped edge_sgc caught {s['rings']['caught']}/{s['rings']['in_test']} rings "
          f"(hand-weighted {hand['rings']['caught']}), p95 {s['latency_ms']['p95']} ms")
    _ok("10 the shipped graph model scores live components by content, within the same budget")


def _tiny(cfg: Config):
    """A training-period component so the run has a reference and k = 1."""
    return [_txn(1, 10, "p1", device="dP"), _txn(2, 20, "p2", device="dP")]


def test_11_renamed_component_keeps_its_alert() -> None:
    from riskmesh.live.engine import LiveRun
    cfg = replace(Config(), min_edge_txns=1)
    day0 = cfg.split_boundaries["test"][0] * 1440
    txns = _tiny(cfg) + [_txn(3, day0 + 5, "b2", device="dB"),
                         _txn(4, day0 + 6, "b3", device="dB"),   # c_b2 alerts here
                         _txn(5, day0 + 9, "a0", device="dB")]   # a lone smaller id joins
    run = LiveRun(cfg, txns, [], scorer=_Constant())
    run.run()
    alerts = [e for e in run.events if e["type"] == "alert"]
    assert [(e["t"], e["component"]) for e in alerts] == [(day0 + 6, "c_b2")], alerts
    assert "c_b2" not in run.state, sorted(run.state)
    assert run.state["c_a0"].alerted_at == day0 + 6
    assert run.reviews == [(day0 // 1440, "c_a0")], run.reviews
    assert any(e["type"] == "rename" and e["component"] == "c_a0" and e["absorbed"] == "c_b2"
               for e in run.events), run.events
    _ok("11 a component renamed by a one-account join keeps its alert, once, under its new id")


def test_12_two_rings_merge_mid_stream() -> None:
    from riskmesh.generate import Label
    from riskmesh.live.engine import LiveRun
    cfg = replace(Config(), min_edge_txns=1)
    day0 = cfg.split_boundaries["test"][0] * 1440
    txns = _tiny(cfg) + [_txn(3, day0 + 5, "a1", device="dA"), _txn(4, day0 + 6, "a2", device="dA"),
                         _txn(5, day0 + 7, "b1", device="dB"), _txn(6, day0 + 8, "b2", device="dB"),
                         _txn(7, day0 + 9, "b2", device="dA")]   # the two rings join
    labels = [Label(a, r, "", "test", "device") for a, r in
              (("a1", "r1"), ("a2", "r1"), ("b1", "r2"), ("b2", "r2"))]
    run = LiveRun(cfg, txns, labels, scorer=_Constant())
    s = run.run()
    assert sorted(run.state) == ["c_a1"], sorted(run.state)
    assert run.state["c_a1"].alerted_at == day0 + 6
    assert run.reviews == [(day0 // 1440, "c_a1")], run.reviews
    assert s["rings"]["caught"] == 2 and s["queue"]["merges"] == 1, s["rings"]
    _ok("12 two alerted rings that merge become one queue entry with the earlier alert time")


def test_13_split_keeps_review_history() -> None:
    from riskmesh.live.engine import LiveRun
    cfg = replace(Config(), min_edge_txns=1)
    day0 = cfg.split_boundaries["test"][0] * 1440
    T = day0 // 1440
    txns = _tiny(cfg) + [_txn(3, day0 + 1, "a1", device="dA"), _txn(4, day0 + 2, "a2", device="dA"),
                         _txn(5, day0 + 3, "b1", device="dB"), _txn(6, day0 + 4, "b2", device="dB"),
                         _txn(7, day0 + 5, "a1", ip="hot"), _txn(8, day0 + 6, "b1", ip="hot")]
    # Day T+1: enough new accounts on "hot" to turn it into a hub.
    xs = [f"x{i:02d}" for i in range(cfg.max_ip_degree - 1)]
    txns += [_txn(10 + i, day0 + 1440 + i, x, ip="hot") for i, x in enumerate(xs)]
    run = LiveRun(cfg, txns, [], scorer=_Constant())
    s = run.run()
    assert run.reviews[0] == (T, "c_a1"), run.reviews
    assert s["queue"]["splits"] == 1 and s["queue"]["live_hubs"] == 1, s["queue"]
    pieces = {cid: st for cid, st in run.state.items()}
    assert sorted(pieces) == ["c_a1", "c_b1"], sorted(pieces)
    assert all(st.alerted_at == day0 + 2 and not st.open for st in pieces.values()), pieces
    assert (T + 1, "c_a1") not in run.reviews and (T + 1, "c_b1") not in run.reviews, run.reviews
    _ok("13 a hub cut splits a reviewed component; the pieces keep its history and stay closed")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"{len(PASSED)}/{len(tests)} passed" + (f", {len(SKIPPED)} skipped" if SKIPPED else ""))
    return 0 if len(PASSED) + len(SKIPPED) == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
