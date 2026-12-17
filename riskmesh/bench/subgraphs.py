"""Per-candidate subgraphs and two graph representations (roadmap M4).

Every dataset that can describe the inside of a candidate puts one
`Subgraph` per candidate in `extras["subgraphs"]`:

  x       node features, one row per member (account / Bitcoin cluster)
  src,dst edge endpoints, indices into x (undirected for message passing)
  etype   edge type, 0 .. n_types-1 (synthetic: shared device / IP /
          instrument; Elliptic2: one type)
  efeat   edge features, one row per edge

Nothing here sees a label. Two representations read it, both numpy only so
they run without torch:

* `sgc_features` -- a simplified graph convolution (Wu et al., ICML 2019):
  node features are averaged over neighbours for `hops` steps, separately
  per edge type when `typed`, with each node's mean incident edge features
  appended when `edge_features`; the result is pooled (mean and max) into
  one vector per subgraph. With a linear head this is a linear GNN whose
  propagation is fixed rather than learned.
* `wl_histogram` -- Weisfeiler-Lehman subtree features (Shervashidze et al.,
  JMLR 2011): each node's label is repeatedly replaced by a hash of its own
  label and its neighbours' (edge type, label) pairs; the counts of labels
  seen at every iteration, hashed into `dim` buckets, describe the
  subgraph's shape. With `node_labels=False` the starting label ignores node
  features, so only structure and edge types remain.
"""

from __future__ import annotations

import math
import zlib
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

SYNTHETIC_EDGE_TYPES = ("device_id", "ip_id", "instrument_id")
SYNTHETIC_NODE_FEATURES = ("log_txns", "refund_rate", "failure_rate", "log_mean_amount",
                           "merchant_spread", "log_min_age_days", "devices", "ips")


@dataclass(frozen=True)
class Subgraph:
    x: np.ndarray
    src: np.ndarray
    dst: np.ndarray
    etype: np.ndarray
    efeat: np.ndarray
    n_types: int

    @property
    def n(self) -> int:
        return int(self.x.shape[0])


def synthetic_subgraphs(cfg, graph) -> dict[str, Subgraph]:
    """One subgraph per synthetic component: accounts linked by each shared
    device / IP / instrument value. Values ruled common infrastructure (the
    train-window cap set) link nothing, as in the graph itself. Unlike the
    candidate graph, the minimum-transactions rule (`min_edge_txns`) is not
    applied: a value two accounts touched once still draws an edge here, with
    its transaction count as an edge feature, so the model can weigh it.
    Edge features: log transactions on the shared value and the share of
    the degree cap it uses."""
    from ..graph import LINKING_ATTRS
    out: dict[str, Subgraph] = {}
    capped = {attr: set(vals) for attr, vals in graph.capped.items()}
    for comp in graph.components:
        accounts = sorted(comp.accounts)
        index = {a: i for i, a in enumerate(accounts)}
        per_acct: dict[str, list] = defaultdict(list)
        for t in comp.txns:
            per_acct[t.account_id].append(t)
        x = np.zeros((len(accounts), len(SYNTHETIC_NODE_FEATURES)))
        for a, i in index.items():
            ts = per_acct.get(a, [])
            if not ts:
                continue
            k = len(ts)
            x[i] = (math.log1p(k),
                    sum(t.is_refund for t in ts) / k,
                    sum(t.status == "failed" for t in ts) / k,
                    math.log1p(sum(t.amount for t in ts) / k),
                    len({t.merchant_id for t in ts}) / k,
                    math.log1p(min(t.account_age_days for t in ts)),
                    len({t.device_id for t in ts}),
                    len({t.ip_id for t in ts}))
        src, dst, et, ef = [], [], [], []
        for r, attr in enumerate(SYNTHETIC_EDGE_TYPES):
            cap = getattr(cfg, LINKING_ATTRS[attr])
            holders: dict[str, set[str]] = defaultdict(set)
            n_txn: dict[str, int] = defaultdict(int)
            for t in comp.txns:
                v = getattr(t, attr)
                if v in capped.get(attr, ()):
                    continue
                holders[v].add(t.account_id)
                n_txn[v] += 1
            for v in sorted(holders):
                members = sorted(holders[v])
                if len(members) < 2:
                    continue
                feat = (math.log1p(n_txn[v]), (len(members) - 1) / max(1, cap - 1))
                for p in range(len(members)):
                    for q in range(p + 1, len(members)):
                        src.append(index[members[p]])
                        dst.append(index[members[q]])
                        et.append(r)
                        ef.append(feat)
        out[comp.component_id] = Subgraph(
            x=x, src=np.array(src, dtype=np.int64), dst=np.array(dst, dtype=np.int64),
            etype=np.array(et, dtype=np.int64),
            efeat=np.array(ef, dtype=float).reshape(len(ef), 2),
            n_types=len(SYNTHETIC_EDGE_TYPES))
    return out


def _mean_adjacency(n: int, src: np.ndarray, dst: np.ndarray):
    """Row-normalised undirected adjacency (no self loops); isolated rows stay 0.
    Sparse, so a large real subgraph does not need an n x n dense matrix."""
    from scipy.sparse import coo_matrix, diags
    rows = np.concatenate([src, dst])
    cols = np.concatenate([dst, src])
    a = coo_matrix((np.ones(rows.size), (rows, cols)), shape=(n, n)).tocsr()
    deg = np.asarray(a.sum(axis=1)).ravel()
    inv = np.divide(1.0, deg, out=np.zeros_like(deg), where=deg > 0)
    return diags(inv) @ a


def _incident_mean(sg: Subgraph) -> np.ndarray:
    g = sg.efeat.shape[1] if sg.efeat.ndim == 2 else 0
    out = np.zeros((sg.n, g))
    if sg.src.size and g:
        cnt = np.zeros(sg.n)
        np.add.at(out, sg.src, sg.efeat)
        np.add.at(out, sg.dst, sg.efeat)
        np.add.at(cnt, sg.src, 1.0)
        np.add.at(cnt, sg.dst, 1.0)
        out = np.divide(out, cnt[:, None], out=np.zeros_like(out), where=cnt[:, None] > 0)
    return out


def sgc_features(sg: Subgraph, hops: int = 2, typed: bool = True,
                 edge_features: bool = True) -> np.ndarray:
    x0 = np.hstack([sg.x, _incident_mean(sg)]) if edge_features else sg.x
    blocks = [x0]
    if typed:
        groups = [sg.etype == r for r in range(sg.n_types)]
    else:
        groups = [np.ones(sg.src.shape, dtype=bool)]
    for mask in groups:
        a = _mean_adjacency(sg.n, sg.src[mask], sg.dst[mask])
        h = x0
        for _ in range(hops):
            h = np.asarray(a @ h)
            blocks.append(h)
    nodes = np.hstack(blocks)
    pooled = [nodes.mean(axis=0), nodes.max(axis=0)]
    size = [math.log1p(sg.n), math.log1p(sg.src.size)]
    if typed:
        size += [math.log1p(int((sg.etype == r).sum())) for r in range(sg.n_types)]
    return np.concatenate(pooled + [np.array(size)])


def _h(*parts) -> int:
    return zlib.crc32(repr(parts).encode())


def wl_histogram(sg: Subgraph, iterations: int = 2, node_labels: bool = True,
                 dim: int = 256) -> np.ndarray:
    if node_labels:
        coarse = np.rint(np.sign(sg.x) * np.log1p(np.abs(sg.x))).astype(int)
        labels = [_h(tuple(row.tolist())) for row in coarse]
    else:
        labels = [0] * sg.n
    nbrs: list[list[tuple[int, int]]] = [[] for _ in range(sg.n)]
    for s, d, r in zip(sg.src.tolist(), sg.dst.tolist(), sg.etype.tolist()):
        nbrs[s].append((r, d))
        nbrs[d].append((r, s))
    hist = np.zeros(dim)
    for it in range(iterations + 1):
        for lab in labels:
            hist[_h(it, lab) % dim] += 1.0
        if it < iterations:
            labels = [_h(labels[i], tuple(sorted((r, labels[j]) for r, j in nbrs[i])))
                      for i in range(sg.n)]
    return np.log1p(hist)
