"""A small world in the Elliptic2 file format, for tests and CI (roadmap M4).

It is a format check, not a result about Elliptic2. Suspicious subgraphs are
built as fan-in chains and peel chains with shifted node and edge features;
licit ones are random trees and stars. A few things the real files contain
on purpose: members with no background feature row, edges whose endpoints
sit in different subgraphs, and a cluster that belongs to two subgraphs.
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

N_NODE_FEATURES = 6
N_EDGE_FEATURES = 4


def write_fixture(folder: Path, n_subgraphs: int = 600, positive_rate: float = 0.12,
                  seed: int = 7) -> Path:
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    ccs, nodes, edges, bnodes, bedges = [], [], [], {}, {}
    next_id = 1000

    def node(shift: float) -> str:
        nonlocal next_id
        next_id += 1
        cl = str(next_id)
        if rng.random() > 0.03:   # ~3% of members have no feature row
            bnodes[cl] = [max(0, round(rng.gauss(2 + shift * (k % 3 == 0), 1))) for k in
                          range(N_NODE_FEATURES)]
        return cl

    for k in range(n_subgraphs):
        cc = str(50000 + k)
        pos = rng.random() < positive_rate
        size = rng.randint(3, 9)
        shift = 1.5 if pos else 0.0
        members = [node(shift) for _ in range(size)]
        pairs = []
        if pos and rng.random() < 0.5:
            hub = members[0]                       # fan-in
            pairs = [(m, hub) for m in members[1:]]
        elif pos:
            pairs = list(zip(members, members[1:]))  # peel chain
        elif rng.random() < 0.5:
            pairs = [(members[0], m) for m in members[1:]]   # licit star (fan-out)
        else:
            pairs = [(members[rng.randrange(i)], members[i]) for i in range(1, size)]
        ccs.append((cc, "suspicious" if pos else "licit"))
        nodes.extend((m, cc) for m in members)
        for a, b in pairs:
            edges.append((a, b, f"tx{len(edges)}"))
            bedges[(a, b)] = [max(0, round(rng.gauss(3 + shift * (j == 0), 1)))
                              for j in range(N_EDGE_FEATURES)]

    # Things the real background_edges file may hold: a txId column (must not
    # become a feature), a pair written in the other orientation, a pair with
    # two rows (two transactions), and a self loop in edges.csv.
    some = list(bedges)[:3]
    a, b = some[0]
    bedges[(b, a)] = bedges.pop((a, b))
    dup = some[1]
    extra_rows = [[dup[0], dup[1], "txdup"] + [9] * N_EDGE_FEATURES]
    edges.append((dup[0], dup[1], "txdup"))
    edges.append((some[2][0], some[2][0], "self"))

    # A cluster shared by two subgraphs, and edges that cross subgraphs.
    nodes.append((nodes[0][0], ccs[1][0]))
    for i in range(5):
        a, b = nodes[10 * i][0], nodes[10 * i + 40][0]
        edges.append((a, b, f"cross{i}"))

    def write(name, header, rows):
        with open(folder / name, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)

    write("connected_components.csv", ["ccId", "ccLabel"], ccs)
    write("nodes.csv", ["clId", "ccId"], nodes)
    write("edges.csv", ["clId1", "clId2", "txId"], edges)
    write("background_nodes.csv", ["clId"] + [f"feat#{i + 1}" for i in range(N_NODE_FEATURES)],
          [[cl] + f for cl, f in bnodes.items()])
    write("background_edges.csv", ["clId1", "clId2", "txId"] + [f"feat#{i + 1}" for i in
                                                                range(N_EDGE_FEATURES)],
          [[a, b, f"tx{k}"] + f for k, ((a, b), f) in enumerate(bedges.items())] + extra_rows)
    return folder
