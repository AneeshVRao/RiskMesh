"""Elliptic2 as a RiskMesh-Bench dataset (roadmap M4).

Source: Bellei et al., "The Shape of Money Laundering: Subgraph
Representation Learning on the Blockchain with the Elliptic2 Dataset"
(arXiv:2404.19109, KDD MLF workshop 2024). About 122K labelled subgraphs of
Bitcoin clusters (2.3% suspicious) inside a 49M-node background graph. The
files are distributed by Elliptic from elliptic.co/elliptic2; nothing here
downloads them. Put them in data/elliptic2/:

    connected_components.csv   ccId, ccLabel ("licit" / "suspicious")
    nodes.csv                  clId, ccId        -- subgraph membership
    edges.csv                  clId1, clId2, txId -- subgraph edges
    background_nodes.csv       clId, feat#1 ... (node features, binned)
    background_edges.csv       clId1, clId2, feat#1 ... (edge features, binned)

Columns are read by name where the official preprocessing reads them by name
(ccLabel, clId1, clId2) and by position otherwise, as that code does. The two
background files are large (tens of GB); they are streamed and only rows for
subgraph nodes and edges are kept ("limited neighbourhoods": a candidate is
its labelled subgraph, nothing beyond it).

How it becomes candidates:

1. Split. The official preprocessing (MITIBMxGraph/Elliptic2,
   preprocess_glass.py) walks connected_components.csv in file order with a
   counter starting at 1: counter % 10 in 1..7 is train, 8 validation, 9 and
   0 test -- 70/10/20. We use the same split so results compare with the
   paper's code. It is NOT time-ordered (the timestamp is a binned,
   unnamed edge feature), so this dataset tests shape recognition, not
   detection of future rings. `seed` only seeds detector randomness.
2. Subgraphs. Members from nodes.csv; an edge from edges.csv belongs to
   every subgraph that holds both endpoints. Edges with no such subgraph
   are dropped and counted in meta["dropped_edges"] (self loops in
   meta["self_loops"]); edges are unordered pairs, so repeated transactions
   between one pair are one edge with averaged features. Members without a
   background feature row are zero-filled, flagged in an extra node column
   and counted in meta["nodes_without_features"]. Only feature columns
   become features ("feat..." names, never id-like columns).
   Run time: the background files are streamed in pure Python; on the full
   files expect a long first build (hours) and a few GB of memory.
3. Signals. Five structural features plus the mean of every node feature and
   every edge feature, each scaled to [0, 1] by the TRAIN candidates'
   empirical distribution.
4. Labels and rings. A subgraph is positive when its label is suspicious;
   each positive test subgraph is one test ring of type "suspicious".
5. Costs. Elliptic2 has no amounts (volumes are binned), so the cost model is
   declared in review units, not derived: a review costs 1, a false alarm 0.1
   on top, a missed suspicious subgraph 20.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
from collections import defaultdict
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import numpy as np

from ...evaluate import Candidate
from ..subgraphs import Subgraph
from ..task import BenchDataset
from . import MissingData

FILES = ("connected_components.csv", "nodes.csv", "edges.csv",
         "background_nodes.csv", "background_edges.csv")
SOURCE = ("Bellei et al., Elliptic2, arXiv:2404.19109 (2024); split as in "
          "MITIBMxGraph/Elliptic2 preprocess_glass.py")
STRUCTURAL = ("n_nodes", "n_edges", "density", "max_degree_share", "mean_degree")
COSTS = {"manual_review": 1.0, "false_negative": 20.0, "false_positive": 0.1,
         "derivation": {"units": "analyst reviews",
                        "note": "declared, not derived: Elliptic2 publishes no amounts"}}

_POSITIVE = {"suspicious", "illicit", "1", "true"}
_NEGATIVE = {"licit", "0", "false"}


def parse_label(value: str) -> bool:
    v = value.strip().lower()
    if v in _POSITIVE:
        return True
    if v in _NEGATIVE:
        return False
    raise ValueError(f"unknown Elliptic2 label {value!r}; expected licit or suspicious")


def official_split(counter: int) -> str:
    r = counter % 10
    return "train" if 1 <= r <= 7 else "validation" if r == 8 else "test"


def _float(v: str) -> float:
    try:
        f = float(v)
    except ValueError:
        return 0.0
    return f if np.isfinite(f) else 0.0


def build(name: str, folder: Path) -> BenchDataset:
    # 1. Subgraphs, labels, split.
    labels: dict[str, bool] = {}
    split: dict[str, str] = {}
    with open(folder / "connected_components.csv", newline="") as fh:
        rd = csv.DictReader(fh)
        first = rd.fieldnames[0]
        for counter, row in enumerate(rd, start=1):
            cc = row[first]
            labels[cc] = parse_label(row["ccLabel"])
            split[cc] = official_split(counter)

    members: dict[str, list[str]] = defaultdict(list)
    node_ccs: dict[str, list[str]] = defaultdict(list)
    with open(folder / "nodes.csv", newline="") as fh:
        rd = csv.reader(fh)
        next(rd)
        for row in rd:
            cl, cc = row[0], row[1]
            if cc in labels:
                members[cc].append(cl)
                node_ccs[cl].append(cc)

    # Edges are matched as unordered pairs: direction is not used, a pair seen
    # in either orientation in background_edges.csv gets its features, and
    # several transactions between one pair become one edge whose features
    # are their mean (n_txns keeps the count).
    sub_edges: dict[str, set[tuple[str, str]]] = defaultdict(set)
    pair_txns: dict[tuple[str, str], int] = defaultdict(int)
    dropped = self_loops = 0
    with open(folder / "edges.csv", newline="") as fh:
        rd = csv.DictReader(fh)
        for row in rd:
            a, b = row["clId1"], row["clId2"]
            if a == b:
                self_loops += 1
                continue
            shared = set(node_ccs.get(a, ())) & set(node_ccs.get(b, ()))
            if not shared:
                dropped += 1
                continue
            pair = (a, b) if a < b else (b, a)
            for cc in shared:
                sub_edges[cc].add(pair)
            pair_txns[pair] += 1

    # 2. Background features, streamed, kept only for subgraph nodes/edges,
    # stored as float32 rows. Only feature columns are read: "feat..." columns
    # when the file has them, otherwise every column whose name does not look
    # like an identifier, so an id column can never become a model input.
    def feature_columns(header: list[str], keys: tuple[str, ...]) -> list[int]:
        feat = [k for k, h in enumerate(header) if h.lower().startswith("feat")]
        if feat:
            return feat
        return [k for k, h in enumerate(header) if h not in keys and "id" not in h.lower()]

    node_feat: dict[str, np.ndarray] = {}
    with open(folder / "background_nodes.csv", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        n_idx = feature_columns(header, (header[0],))
        node_cols = [header[k] for k in n_idx]
        for row in rd:
            if row[0] in node_ccs:
                node_feat[row[0]] = np.array([_float(row[k]) for k in n_idx], dtype=np.float32)
    edge_sum: dict[tuple[str, str], np.ndarray] = {}
    edge_cnt: dict[tuple[str, str], int] = defaultdict(int)
    with open(folder / "background_edges.csv", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        i1, i2 = header.index("clId1"), header.index("clId2")
        e_idx = feature_columns(header, ("clId1", "clId2"))
        edge_cols = [header[k] for k in e_idx]
        for row in rd:
            a, b = row[i1], row[i2]
            pair = (a, b) if a < b else (b, a)
            if pair in pair_txns:
                v = np.array([_float(row[k]) for k in e_idx], dtype=np.float64)
                edge_sum[pair] = edge_sum[pair] + v if pair in edge_sum else v
                edge_cnt[pair] += 1
    edge_feat = {p: (v / edge_cnt[p]).astype(np.float32) for p, v in edge_sum.items()}

    missing_nodes = sum(1 for cl in node_ccs if cl not in node_feat)
    missing_edges = sum(1 for e in pair_txns if e not in edge_feat)
    zero_n = np.zeros(len(node_cols), dtype=np.float32)
    zero_e = np.zeros(len(edge_cols), dtype=np.float32)
    # A node in subgraphs of two different splits is structural overlap the
    # official split allows; counted, not removed.
    split_sets = [{split[cc] for cc in ccs} for ccs in node_ccs.values()]
    shared_across_splits = sum(1 for ss in split_sets if len(ss) > 1)

    # 3. Subgraph objects and raw signals.
    subgraphs: dict[str, Subgraph] = {}
    raw: dict[str, dict[str, float]] = {}
    for cc in labels:
        nodes = sorted(set(members.get(cc, ())))
        if not nodes:
            continue
        index = {cl: i for i, cl in enumerate(nodes)}
        # Last column: 1 when the node has no feature row, so a zero-filled
        # row is not mistaken for a node whose features are all bin 0.
        x = np.array([np.append(node_feat.get(cl, zero_n), 0.0 if cl in node_feat else 1.0)
                      for cl in nodes], dtype=float).reshape(len(nodes), len(node_cols) + 1)
        es = sorted(sub_edges.get(cc, ()))
        src = np.array([index[a] for a, _ in es], dtype=np.int64)
        dst = np.array([index[b] for _, b in es], dtype=np.int64)
        ef = np.array([edge_feat.get(e, zero_e) for e in es], dtype=float).reshape(
            len(es), len(edge_cols))
        subgraphs[cc] = Subgraph(x=x, src=src, dst=dst, etype=np.zeros(len(es), dtype=np.int64),
                                 efeat=ef, n_types=1)
        n, m = len(nodes), len(es)
        deg = np.zeros(n)
        np.add.at(deg, src, 1)
        np.add.at(deg, dst, 1)
        sig = {"n_nodes": float(n), "n_edges": float(m),
               "density": (2.0 * m / (n * (n - 1))) if n > 1 else 0.0,
               "max_degree_share": float(deg.max() / max(1, 2 * m)) if m else 0.0,
               "mean_degree": float(deg.mean())}
        xm = x.mean(axis=0)
        em = ef.mean(axis=0) if m else np.zeros(len(edge_cols))
        sig.update({f"node_mean_{c}": float(v) for c, v in zip(node_cols + ["missing"], xm)})
        sig.update({f"edge_mean_{c}": float(v) for c, v in zip(edge_cols, em)})
        raw[cc] = sig

    signals = tuple(STRUCTURAL) + tuple(f"node_mean_{c}" for c in node_cols + ["missing"]) + tuple(
        f"edge_mean_{c}" for c in edge_cols)
    train_ids = [cc for cc in raw if split[cc] == "train"]
    if not train_ids:
        raise ValueError("no training subgraphs")
    ref = {k: sorted(raw[cc][k] for cc in train_ids) for k in signals}

    def scaled(k: str, v: float) -> float:
        return round(bisect.bisect_right(ref[k], v) / len(ref[k]), 6)

    cands: list[Candidate] = []
    test_rings: dict[str, set[str]] = {}
    for cc, sig_raw in raw.items():
        pos = labels[cc]
        sig = {k: scaled(k, sig_raw[k]) for k in signals}
        accounts = set(members[cc])
        cands.append(Candidate(
            component_id=cc, split=split[cc], score=round(sum(sig.values()) / len(signals), 6),
            signals=sig, raw_signals=sig_raw, accounts=accounts, is_positive=pos,
            ring_id=f"cc_{cc}" if pos else "", has_family=False, cluster_id="",
            n_txns=sum(pair_txns[e] for e in sub_edges.get(cc, ())), exposure=1.0))
        if pos and split[cc] == "test":
            test_rings[f"cc_{cc}"] = accounts

    fp = hashlib.sha256(json.dumps(
        {"name": name, "subgraphs": len(cands),
         "bytes": [(folder / f).stat().st_size for f in FILES]}).encode()).hexdigest()[:16]
    return BenchDataset(
        name=name, seed=0, candidates=cands, test_rings=test_rings,
        ring_types={r: "suspicious" for r in test_rings}, costs=COSTS,
        coverage_fraction=0.5, split_days={},
        extras={"subgraphs": subgraphs,
                "weights": {k: 1.0 / len(signals) for k in signals}},
        meta={"config_fingerprint": fp, "signals": signals, "source": SOURCE,
              "generator": "riskmesh.bench.adapters.elliptic2",
              "split": "official 70/10/20 counter split, not time-ordered",
              "subgraphs": len(cands), "positive": sum(c.is_positive for c in cands),
              "dropped_edges": dropped, "self_loops": self_loops,
              "nodes_without_features": missing_nodes,
              "nodes_in_two_splits": shared_across_splits,
              "edges_without_features": missing_edges,
              "node_features": len(node_cols), "edge_features": len(edge_cols),
              "weights_note": "uniform over the signals -- not tuned"},
    )


@lru_cache(maxsize=1)
def _cached(name: str, folder: str) -> BenchDataset:
    return build(name, Path(folder))


def load(name: str, seed: int, folder: Path) -> BenchDataset:
    missing = [f for f in FILES if not (folder / f).exists()]
    if missing:
        raise MissingData(
            f"{folder} is missing {', '.join(missing)}. Download the Elliptic2 files "
            "(linked from elliptic.co/elliptic2 and github.com/MITIBMxGraph/Elliptic2) "
            "into that folder, or point "
            "RISKMESH_DATA_DIR at a folder with elliptic2/ in it.")
    return replace(_cached(name, str(folder)), seed=seed)
