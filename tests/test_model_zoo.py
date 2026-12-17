"""Graph model zoo and the Elliptic2 adapter (roadmap M4).
Plain asserts:  python tests/test_model_zoo.py

  01  every synthetic candidate has a subgraph: one node per account, edges
      typed by the shared device / IP / instrument that links them.
  02  embeddings have a fixed length and stay finite for a one-node subgraph.
  03  Weisfeiler-Lehman histograms are equal for isomorphic subgraphs and
      differ when an edge type changes; the structure-only ablation ignores
      node features.
  04  edge_sgc, its untyped ablation, subgraph_wl and its structure-only
      ablation all run through the protocol on synthetic seed 1 and report
      ring recovery; on a dataset without subgraphs they are unavailable.
  05  Elliptic2 labels parse ("licit"/"suspicious", "0"/"1", "illicit");
      anything else is refused.
  06  the Elliptic2 fixture builds: split shares follow the official
      70/10/20 counter split, edges leaving their subgraph are dropped and
      counted, nodes without features are zero-filled and counted, every
      positive test subgraph is a test ring.
  07  every default detector and the zoo run on the Elliptic2 fixture.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

PASSED: list[str] = []
ZOO = ("edge_sgc", "edge_sgc:untyped", "edge_sgc:pooled_only", "subgraph_wl",
       "subgraph_wl:structure_only")


def _ok(name: str) -> None:
    PASSED.append(name)
    print(f"[ok] {name}")


def _synthetic(seed: int = 1):
    from riskmesh.bench.__main__ import load_dataset
    return load_dataset("synthetic", seed)


def test_01_synthetic_subgraphs() -> None:
    ds = _synthetic()
    sgs = ds.extras["subgraphs"]
    for c in ds.candidates:
        sg = sgs[c.component_id]
        assert sg.x.shape[0] == len(c.accounts), c.component_id
        assert sg.src.shape == sg.dst.shape == sg.etype.shape
        assert sg.n_types == 3 and set(sg.etype.tolist()) <= {0, 1, 2}
        assert sg.efeat.shape[0] == sg.src.shape[0]
    assert any(sg.src.size for sg in sgs.values())
    _ok("01 synthetic subgraphs")


def _tiny(n: int, edges: list[tuple[int, int, int]], x=None):
    from riskmesh.bench.subgraphs import Subgraph
    x = np.ones((n, 3)) if x is None else x
    e = np.array(edges, dtype=np.int64).reshape(-1, 3)
    return Subgraph(x=x, src=e[:, 0], dst=e[:, 1], etype=e[:, 2],
                    efeat=np.ones((len(edges), 2)), n_types=2)


def test_02_embedding_shapes() -> None:
    from riskmesh.bench.subgraphs import sgc_features, wl_histogram
    one = _tiny(1, [])
    tri = _tiny(3, [(0, 1, 0), (1, 2, 1)])
    for kw in ({}, {"typed": False, "edge_features": False}):
        a, b = sgc_features(one, **kw), sgc_features(tri, **kw)
        assert a.shape == b.shape and np.isfinite(a).all() and np.isfinite(b).all()
    assert sgc_features(tri).size > sgc_features(tri, typed=False, edge_features=False).size
    flat = sgc_features(tri, hops=0, typed=False, edge_features=False)
    assert flat.size == 2 * tri.x.shape[1] + 2   # mean+max of node features, two sizes
    assert wl_histogram(one).shape == wl_histogram(tri).shape == (256,)
    _ok("02 fixed-length finite embeddings")


def test_03_wl() -> None:
    from riskmesh.bench.subgraphs import wl_histogram
    a = _tiny(3, [(0, 1, 0), (1, 2, 1)])
    b = _tiny(3, [(2, 1, 0), (1, 0, 1)])           # same graph, relabelled
    c = _tiny(3, [(0, 1, 1), (1, 2, 1)])           # one edge type changed
    assert np.allclose(wl_histogram(a), wl_histogram(b))
    assert not np.allclose(wl_histogram(a), wl_histogram(c))
    x2 = np.array([[0.0, 0, 0], [5, 5, 5], [9, 9, 9]])
    d = _tiny(3, [(0, 1, 0), (1, 2, 1)], x=x2)
    assert not np.allclose(wl_histogram(a), wl_histogram(d))
    assert np.allclose(wl_histogram(a, node_labels=False), wl_histogram(d, node_labels=False))
    _ok("03 WL invariance and sensitivity")


def test_04_zoo_runs() -> None:
    from riskmesh.bench import protocol
    from riskmesh.bench.capacity import CAPACITIES
    from riskmesh.bench.detectors import registry
    from riskmesh.bench.task import BenchDataset
    ds = _synthetic()
    reg = registry()
    for name in ZOO:
        rec = protocol.run(ds, reg[name](), CAPACITIES["normal"])
        assert rec["status"] == "ok", (name, rec.get("refused_reason"))
        assert rec["test"]["rings_in_test"] > 0
    bare = BenchDataset(name="bare", seed=1, candidates=ds.candidates, test_rings={},
                        ring_types={}, costs=ds.costs, meta={"signals": ["a"]})
    for name in ZOO:
        rec = protocol.run(bare, reg[name](), CAPACITIES["normal"])
        assert rec["status"] == "unavailable", name
    _ok("04 zoo runs; unavailable without subgraphs")


def test_05_labels() -> None:
    from riskmesh.bench.adapters.elliptic2 import parse_label
    assert parse_label("suspicious") and parse_label("Illicit") and parse_label("1")
    assert not parse_label("licit") and not parse_label("0")
    try:
        parse_label("unknown")
    except ValueError:
        pass
    else:
        raise AssertionError("bad label accepted")
    _ok("05 label parsing")


def _fixture():
    from riskmesh.bench.adapters import load
    return load("elliptic2-fixture", 1)


def test_06_fixture() -> None:
    ds = _fixture()
    n = len(ds.candidates)
    shares = {s: len(ds.rows(s)) / n for s in ("train", "validation", "test")}
    assert abs(shares["train"] - 0.7) < 0.02 and abs(shares["validation"] - 0.1) < 0.02
    assert ds.meta["dropped_edges"] > 0 and ds.meta["nodes_without_features"] > 0
    pos_test = {c.ring_id for c in ds.rows("test") if c.is_positive}
    assert set(ds.test_rings) == pos_test and pos_test
    for c in ds.candidates:
        assert ds.extras["subgraphs"][c.component_id].x.shape[0] == len(c.accounts)
    _ok("06 Elliptic2 fixture")


def test_07_fixture_detectors() -> None:
    from riskmesh.bench import protocol
    from riskmesh.bench.capacity import CAPACITIES
    from riskmesh.bench.detectors import DEFAULT_DETECTORS, registry
    ds = _fixture()
    reg = registry()
    statuses = {}
    for name in DEFAULT_DETECTORS + ZOO:
        rec = protocol.run(ds, reg[name](), CAPACITIES["normal"])
        statuses[name] = rec["status"]
        assert rec["status"] in ("ok", "unavailable", "refused"), (name, rec)
    for name in ("random", "logistic_regression", "xgboost") + ZOO:
        assert statuses[name] == "ok", (name, statuses[name])
    _ok("07 detectors on the Elliptic2 fixture")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"{len(PASSED)}/{len(tests)} passed")
    return 0 if len(PASSED) == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
