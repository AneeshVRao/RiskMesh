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


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"{len(PASSED)}/{len(tests)} passed" + (f", {len(SKIPPED)} skipped" if SKIPPED else ""))
    return 0 if len(PASSED) + len(SKIPPED) == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
