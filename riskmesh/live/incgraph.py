"""The shared-infrastructure graph, kept up to date one transaction at a time.

`graph.build_graph` links accounts through shared devices, IPs and payment
instruments in one pass over a finished window. Live, transactions arrive one
by one, so the same three rules are applied as each arrives:

* **Minimum use.** An account links through a value once it has used it
  `min_edge_txns` times; at that moment it is joined to the value's other
  linked accounts.
* **Train-window caps.** Values the training window ruled common
  infrastructure never link (RM-M1: fitted on train only, as in the batch graph).
* **Union-find that only merges.** Joining two components is one root update
  (union by the smaller root name, so ids match the batch graph's `c_<root>`).
  When a link joins two components that each held two or more accounts, the
  absorbed id is reported in `Change.merged`: that is how two rings, or a ring
  and a background group, become one candidate.

Union-find cannot undo a merge. The one rule that needs to is a value that
becomes common infrastructure *after* training (more than its degree cap of
distinct accounts in the stream): the batch graph leaves those linked, and the
graph module's docstring names catching them as this module's job. When that
happens the value is marked a hub and the one component it sits in is rebuilt
from its remaining links, so the work is local to that component, not the
whole graph. `live_caps=False` turns this off; ingesting a whole world in
time order then reproduces `build_graph` exactly (tests/test_live.py 01).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..config import Config
from ..generate import Txn
from ..graph import LINKING_ATTRS, Component


@dataclass
class Change:
    """What one transaction did to the graph."""

    component_id: str                                  # the account's component now
    merged: list[str] = field(default_factory=list)    # multi-account ids absorbed into it
                                                       # by another multi-account component
    renamed: list[str] = field(default_factory=list)   # multi-account ids that took a new id
                                                       # because a lone smaller account joined
    split: list[str] = field(default_factory=list)     # components left after a hub cut
    new_hubs: list[str] = field(default_factory=list)  # "attr:value" turned hub
    touched: list[str] = field(default_factory=list)   # every component id whose content changed
    split_from: list[str] = field(default_factory=list)  # ids that were cut into `split`


def train_caps(cfg: Config, txns: list[Txn]) -> dict[str, set[str]]:
    """Values ruled common infrastructure on the training window (batch rule 2)."""
    start, end = cfg.split_boundaries["train"]
    holders: dict[str, dict[str, set[str]]] = {a: defaultdict(set) for a in LINKING_ATTRS}
    for t in txns:
        if start <= t.ts_minute // 1440 < end:
            for attr in LINKING_ATTRS:
                holders[attr][getattr(t, attr)].add(t.account_id)
    return {attr: {v for v, accts in holders[attr].items()
                   if len(accts) > getattr(cfg, cap)}
            for attr, cap in LINKING_ATTRS.items()}


class IncrementalGraph:
    def __init__(self, cfg: Config, caps: dict[str, set[str]], live_caps: bool = True) -> None:
        self.cfg = cfg
        self.caps = {attr: set(caps.get(attr, ())) for attr in LINKING_ATTRS}
        self.live_caps = live_caps
        self.hubs: dict[str, set[str]] = {attr: set() for attr in LINKING_ATTRS}
        self._parent: dict[str, str] = {}
        self._members: dict[str, set[str]] = {}
        self._txns: dict[str, list[Txn]] = {}
        self._acct_txns: dict[str, list[Txn]] = defaultdict(list)
        self._acct_links: dict[str, set[tuple[str, str]]] = defaultdict(set)
        self._holders: dict[tuple[str, str], set[str]] = defaultdict(set)
        self._usage: dict[tuple[str, str, str], int] = defaultdict(int)
        self._linked: dict[tuple[str, str], list[str]] = defaultdict(list)

    # -- union-find -----------------------------------------------------
    def _find(self, x: str) -> str:
        p = self._parent
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def _union(self, a: str, b: str) -> str | None:
        """Join two components; returns the absorbed root, or None."""
        ra, rb = self._find(a), self._find(b)
        if ra == rb:
            return None
        lo, hi = (ra, rb) if ra < rb else (rb, ra)
        self._parent[hi] = lo
        small, big = self._members.pop(hi), self._members[lo]
        big |= small
        self._txns[lo].extend(self._txns.pop(hi))
        return hi

    # -- public ---------------------------------------------------------
    def add(self, t: Txn) -> Change:
        a = t.account_id
        if a not in self._parent:
            self._parent[a] = a
            self._members[a] = {a}
            self._txns[a] = []
        self._acct_txns[a].append(t)
        self._txns[self._find(a)].append(t)
        change = Change("")
        touched: set[str] = set()

        for attr, cap_name in LINKING_ATTRS.items():
            value = getattr(t, attr)
            if value in self.caps[attr] or value in self.hubs[attr]:
                continue
            key = (attr, value)
            holders = self._holders[key]
            holders.add(a)
            if self.live_caps and len(holders) > getattr(self.cfg, cap_name):
                change.new_hubs.append(f"{attr}:{value}")
                if self._linked.get(key):
                    change.split_from.append(f"c_{self._find(self._linked[key][0])}")
                pieces = self._cut(key)
                change.split.extend(pieces)
                touched.update(pieces)
                continue
            n = self._usage[(attr, value, a)] = self._usage[(attr, value, a)] + 1
            if n != self.cfg.min_edge_txns:
                continue
            linked = self._linked[key]
            self._acct_links[a].add(key)
            if linked:
                ra, rb = self._find(a), self._find(linked[0])
                sizes = (len(self._members[ra]), len(self._members[rb]))
                hi = self._union(a, linked[0])
                if hi is not None:
                    # The absorbed root's id disappears. If it named a group of two or more,
                    # whoever tracks that id must move it to the survivor (review finding 1).
                    if (hi == ra and sizes[0] >= 2) or (hi == rb and sizes[1] >= 2):
                        (change.merged if min(sizes) >= 2 else change.renamed).append(f"c_{hi}")
            linked.append(a)

        root = self._find(a)
        change.component_id = f"c_{root}"
        touched.add(change.component_id)
        # A merged id no longer exists; report the survivor only.
        change.touched = sorted(c for c in touched if c[2:] in self._members)
        change.split = sorted(c for c in set(change.split) if c[2:] in self._members
                              and len(self._members[c[2:]]) >= 2)
        return change

    def _cut(self, key: tuple[str, str]) -> list[str]:
        """Mark a value as a hub and rebuild the component it linked."""
        attr, value = key
        self.hubs[attr].add(value)
        linked = self._linked.pop(key, [])
        for x in linked:
            self._acct_links[x].discard(key)
        if not linked:
            return []
        root = self._find(linked[0])
        members = self._members.pop(root)
        self._txns.pop(root)
        for x in members:
            self._parent[x] = x
            self._members[x] = {x}
            self._txns[x] = list(self._acct_txns[x])
        seen: set[tuple[str, str]] = set()
        for x in members:
            for k in self._acct_links[x]:
                if k in seen:
                    continue
                seen.add(k)
                anchor, *rest = self._linked[k]
                for y in rest:
                    self._union(anchor, y)
        return sorted({f"c_{self._find(x)}" for x in members})

    def component(self, component_id: str) -> Component:
        root = self._find(component_id[2:])
        return Component(f"c_{root}", self._members[root], self._txns[root])

    def size(self, component_id: str) -> int:
        return len(self._members[self._find(component_id[2:])])

    def components(self) -> list[Component]:
        return [Component(f"c_{r}", set(m), list(self._txns[r]))
                for r, m in sorted(self._members.items()) if len(m) >= 2]
