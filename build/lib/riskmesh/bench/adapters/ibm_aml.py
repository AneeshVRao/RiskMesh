"""IBM Transactions for Anti-Money Laundering as a RiskMesh-Bench dataset (roadmap M2).

Source: Altman et al., "Realistic Synthetic Financial Transactions for
Anti-Money Laundering Models", NeurIPS 2023 Datasets and Benchmarks. Files are
on Kaggle (ealtman2019/ibm-transactions-for-anti-money-laundering-aml), which
needs an account, so nothing here downloads them. Put them in data/ibm_aml/:

    HI-Small_Trans.csv     HI-Small_Patterns.txt   (patterns file optional)
    LI-Small_Trans.csv     LI-Small_Patterns.txt

Columns, by position (the header repeats "Account"):
    Timestamp, From Bank, Account, To Bank, Account, Amount Received,
    Receiving Currency, Amount Paid, Payment Currency, Payment Format,
    Is Laundering

How it becomes candidates (every fitted choice uses the training window only):

1. Time split. Days are cut so roughly 60/20/20 % of transactions fall in
   train / validation / test. A component never spans two windows: each
   window gets its own graph.
2. Hubs. An account with more than `hub_cap` distinct counterparties in the
   TRAINING window is common infrastructure (a payroll bank, a large
   merchant) and links nothing in any window -- the same rule as the
   synthetic graph's degree cap.
3. Components. Union-find over the remaining transfers inside each window.
   Components of 2 to `max_component` accounts are candidates; bigger ones
   are counted in `meta["dropped_large"]` (with the laundering they hide), not
   silently lost, and rings inside them stay in the recovery denominator.
4. Signals. Eight label-free features per component, scaled to [0, 1] by the
   empirical distribution of TRAIN candidates.
5. Labels. A component is positive if any of its transfers is laundering.
   Rings are the patterns file's laundering attempts (typed: FAN-OUT, CYCLE,
   ...); without that file, connected groups of laundering transfers. A ring
   belongs to the window it starts in, so the test denominator holds the rings
   that begin in the test window.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
import statistics
from array import array
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from ...costmodel import DESIGN_SPLITS, derive_costs
from ...evaluate import Candidate
from ..task import BenchDataset
from . import MissingData

DATASETS = {
    "ibm-aml-hi-small": "HI-Small",
    "ibm-aml-li-small": "LI-Small",
    "ibm-aml-hi-medium": "HI-Medium",
    "ibm-aml-li-medium": "LI-Medium",
}
SOURCE = ("IBM Transactions for Anti Money Laundering (Altman et al., NeurIPS 2023 "
          "Datasets and Benchmarks); Kaggle ealtman2019/"
          "ibm-transactions-for-anti-money-laundering-aml")
SPLITS = ("train", "validation", "test")

SIGNALS = ("n_accounts", "txns_per_account", "max_degree_share", "has_cycle",
           "cross_currency_share", "cross_bank_share", "burst", "amount_uniformity")

# Approximate USD per unit, late 2022. Used only to put exposure (and so the
# derived costs) on one scale; no signal depends on it.
USD_PER_UNIT = {
    "US Dollar": 1.0, "Euro": 1.05, "UK Pound": 1.2, "Yuan": 0.14, "Yen": 0.0072,
    "Rupee": 0.012, "Canadian Dollar": 0.74, "Australian Dollar": 0.67,
    "Swiss Franc": 1.07, "Ruble": 0.016, "Mexican Peso": 0.051,
    "Brazil Real": 0.19, "Saudi Riyal": 0.27, "Shekel": 0.29, "Bitcoin": 17000.0,
}


@dataclass(frozen=True)
class Params:
    split_fractions: tuple[float, float, float] = (0.6, 0.2, 0.2)
    hub_cap: int = 20
    max_component: int = 200
    coverage_fraction: float = 0.5
    max_rows: int | None = None


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

_BANK_CACHE: dict[str, str] = {}


def _bank(value: str) -> str:
    out = _BANK_CACHE.get(value)
    if out is None:
        v = value.strip()
        out = _BANK_CACHE[value] = str(int(v)) if v.isdigit() else v
    return out


_DAY_CACHE: dict[str, int] = {}


def _minutes(ts: str) -> int:
    """'2022/09/01 00:20' -> minutes since 0001-01-01 (fast path, no strptime)."""
    d = ts[:10]
    day = _DAY_CACHE.get(d)
    if day is None:
        day = _DAY_CACHE[d] = date(int(d[0:4]), int(d[5:7]), int(d[8:10])).toordinal()
    hh, mm = ts[11:13], ts[14:16]
    return day * 1440 + (int(hh) * 60 + int(mm) if hh else 0)


class Txns:
    """Column store: a few million rows fit without one Python object per row."""

    def __init__(self) -> None:
        self.ts = array("q")
        self.src = array("l")
        self.dst = array("l")
        self.usd = array("d")
        self.fmt = array("b")
        self.cross_cur = array("b")
        self.cross_bank = array("b")
        self.label = array("b")
        self.accounts: list[str] = []
        self.index: dict[str, int] = {}
        self.formats: list[str] = []

    def account(self, key: str) -> int:
        i = self.index.get(key)
        if i is None:
            i = self.index[key] = len(self.accounts)
            self.accounts.append(key)
        return i

    def __len__(self) -> int:
        return len(self.ts)


def read_transactions(path: Path, max_rows: int | None = None) -> Txns:
    t = Txns()
    fmt_index: dict[str, int] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if not header or len(header) < 11:
            raise ValueError(f"{path.name}: expected 11 columns, got header {header}")
        for n, row in enumerate(reader):
            if max_rows is not None and n >= max_rows:
                break
            if len(row) < 11:
                continue
            src = t.account(f"{_bank(row[1])}:{row[2].strip()}")
            dst = t.account(f"{_bank(row[3])}:{row[4].strip()}")
            f = fmt_index.get(row[9])
            if f is None:
                f = fmt_index[row[9]] = len(t.formats)
                t.formats.append(row[9])
            t.ts.append(_minutes(row[0]))
            t.src.append(src)
            t.dst.append(dst)
            t.usd.append(float(row[7]) * USD_PER_UNIT.get(row[8], 1.0))
            t.fmt.append(f)
            t.cross_cur.append(int(row[6] != row[8]))
            t.cross_bank.append(int(_bank(row[1]) != _bank(row[3])))
            t.label.append(int(row[10].strip() == "1"))
    if not len(t):
        raise ValueError(f"{path.name}: no transactions")
    return t


def read_patterns(path: Path) -> list[dict[str, Any]]:
    """Laundering attempts: type, accounts, first timestamp (minutes)."""
    attempts: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("BEGIN LAUNDERING ATTEMPT"):
                kind = line.split("-", 1)[1] if "-" in line else "unknown"
                cur = {"type": kind.split(":")[0].strip().lower() or "unknown",
                       "accounts": set(), "first": None}
            elif line.startswith("END LAUNDERING ATTEMPT"):
                if cur and cur["accounts"]:
                    attempts.append(cur)
                cur = None
            elif cur is not None and line:
                row = next(csv.reader([line]))
                if len(row) < 11:
                    continue
                cur["accounts"].add(f"{_bank(row[1])}:{row[2].strip()}")
                cur["accounts"].add(f"{_bank(row[3])}:{row[4].strip()}")
                m = _minutes(row[0])
                cur["first"] = m if cur["first"] is None else min(cur["first"], m)
    return attempts


# --------------------------------------------------------------------------
# building
# --------------------------------------------------------------------------

def _split_days(t: Txns, fractions: tuple[float, float, float]) -> tuple[int, list[int]]:
    """Day cut points so each window holds about its share of transactions."""
    days = Counter(m // 1440 for m in t.ts)
    first, last = min(days), max(days)
    if last - first + 1 < 3:
        raise ValueError("need at least three days of transactions to split")
    total, run, cuts = len(t), 0, []
    targets = [fractions[0] * total, (fractions[0] + fractions[1]) * total]
    for d in range(first, last + 1):
        run += days.get(d, 0)
        while len(cuts) < 2 and run >= targets[len(cuts)]:
            cuts.append(d + 1)
    cuts = (cuts + [last + 1, last + 1])[:2]
    cuts[0] = min(max(cuts[0], first + 1), last - 1)
    cuts[1] = min(max(cuts[1], cuts[0] + 1), last)
    return first, [first, cuts[0], cuts[1], last + 1]


class _UF:
    def __init__(self) -> None:
        self.p: dict[int, int] = {}

    def find(self, x: int) -> int:
        p = self.p
        p.setdefault(x, x)
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def _has_cycle(edges: set[tuple[int, int]]) -> bool:
    out: dict[int, list[int]] = defaultdict(list)
    for a, b in edges:
        out[a].append(b)
    state: dict[int, int] = {}
    for start in list(out):
        if state.get(start):
            continue
        stack = [(start, iter(out[start]))]
        state[start] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
            elif state.get(nxt) == 1:
                return True
            elif not state.get(nxt):
                state[nxt] = 1
                stack.append((nxt, iter(out.get(nxt, ()))))
    return False


def _raw_signals(t: Txns, idx: list[int], n_accounts: int, window_minutes: int) -> dict[str, float]:
    edges = {(t.src[i], t.dst[i]) for i in idx if t.src[i] != t.dst[i]}
    partners: dict[int, set[int]] = defaultdict(set)
    for a, b in edges:
        partners[a].add(b)
        partners[b].add(a)
    amounts = [t.usd[i] for i in idx]
    mean = sum(amounts) / len(amounts)
    # Plain float variance: statistics.pstdev is exact (Fractions) and ~10x slower.
    var = max(0.0, sum(a * a for a in amounts) / len(amounts) - mean * mean)
    cv = var ** 0.5 / mean if mean > 0 else 0.0
    span = max(t.ts[i] for i in idx) - min(t.ts[i] for i in idx)
    n = len(idx)
    return {
        "n_accounts": float(n_accounts),
        "txns_per_account": n / n_accounts,
        "max_degree_share": max(len(p) for p in partners.values()) / max(1, n_accounts - 1),
        "has_cycle": float(_has_cycle(edges)),
        "cross_currency_share": sum(t.cross_cur[i] for i in idx) / n,
        "cross_bank_share": sum(t.cross_bank[i] for i in idx) / n,
        "burst": max(0.0, 1.0 - span / max(1, window_minutes)),
        "amount_uniformity": 1.0 / (1.0 + cv),
    }


def _derived_rings(t: Txns, split_of: list[str]) -> list[dict[str, Any]]:
    """Without a patterns file: connected groups of laundering transfers per window."""
    rings = []
    for s in SPLITS:
        uf = _UF()
        first: dict[int, int] = {}
        for i in range(len(t)):
            if t.label[i] and split_of[i] == s:
                uf.union(t.src[i], t.dst[i])
                for a in (t.src[i], t.dst[i]):
                    first[a] = min(first.get(a, t.ts[i]), t.ts[i])
        groups: dict[int, set[int]] = defaultdict(set)
        for a in first:
            groups[uf.find(a)].add(a)
        for members in groups.values():
            rings.append({"type": "unlabelled", "accounts": {t.accounts[a] for a in members},
                          "first": min(first[a] for a in members)})
    return rings


def _txn_level(t: Txns, idx_train: list[int], comps: dict[str, list[int]]) -> dict[str, float]:
    """Naive per-transaction rule fitted on TRAIN transactions: flag a transfer
    whose (payment format, cross-currency) cell launders at >= 2x the train
    base rate; a component's score is the share of its transfers flagged."""
    cell_n: Counter = Counter()
    cell_bad: Counter = Counter()
    for i in idx_train:
        key = (t.fmt[i], t.cross_cur[i])
        cell_n[key] += 1
        cell_bad[key] += t.label[i]
    base = sum(cell_bad.values()) / max(1, sum(cell_n.values()))
    risky = {k for k in cell_n if (cell_bad[k] + base) / (cell_n[k] + 1) >= 2 * base}
    return {cid: round(sum((t.fmt[i], t.cross_cur[i]) in risky for i in idx) / len(idx), 6)
            for cid, idx in comps.items()}


def build(name: str, trans_path: Path, patterns_path: Path | None,
          params: Params = Params()) -> BenchDataset:
    t = read_transactions(trans_path, params.max_rows)
    first_day, bounds = _split_days(t, params.split_fractions)
    split_of = []
    for m in t.ts:
        d = m // 1440
        split_of.append("train" if d < bounds[1] else "validation" if d < bounds[2] else "test")
    window = {s: (bounds[k + 1] - bounds[k]) * 1440 for k, s in enumerate(SPLITS)}

    # Hubs: distinct counterparties during TRAINING only.
    partners: dict[int, set[int]] = defaultdict(set)
    for i in range(len(t)):
        if split_of[i] == "train" and t.src[i] != t.dst[i]:
            partners[t.src[i]].add(t.dst[i])
            partners[t.dst[i]].add(t.src[i])
    hubs = {a for a, p in partners.items() if len(p) > params.hub_cap}
    del partners

    comps: dict[str, list[int]] = {}
    comp_accounts: dict[str, set[int]] = {}
    comp_split: dict[str, str] = {}
    dropped = {s: {"components": 0, "laundering_txns": 0} for s in SPLITS}
    for s in SPLITS:
        uf = _UF()
        idx_s = [i for i in range(len(t)) if split_of[i] == s]
        for i in idx_s:
            a, b = t.src[i], t.dst[i]
            if a != b and a not in hubs and b not in hubs:
                uf.union(a, b)
        groups: dict[int, list[int]] = defaultdict(list)
        for i in idx_s:
            a, b = t.src[i], t.dst[i]
            if a in hubs or b in hubs or a == b:
                continue  # transfers touching a hub, and self-transfers, belong to no candidate
            groups[uf.find(a)].append(i)
        ordered = sorted(groups.items(), key=lambda kv: kv[1][0])
        k = 0
        for _, idx in ordered:
            accts = {t.src[i] for i in idx} | {t.dst[i] for i in idx}
            if len(accts) > params.max_component:
                dropped[s]["components"] += 1
                dropped[s]["laundering_txns"] += sum(t.label[i] for i in idx)
                continue
            cid = f"{s[:2]}{k:06d}"  # tr / va / te: one prefix per window
            k += 1
            comps[cid], comp_accounts[cid], comp_split[cid] = idx, accts, s

    # Rings.
    if patterns_path is not None and patterns_path.exists():
        rings = read_patterns(patterns_path)
        ring_source = patterns_path.name
    else:
        rings = _derived_rings(t, split_of)
        ring_source = "derived from laundering transfers (no patterns file)"
    ring_split, ring_members, ring_types = {}, {}, {}
    for n, r in enumerate(rings):
        rid = f"ring_{n:05d}"
        d = r["first"] // 1440
        ring_split[rid] = "train" if d < bounds[1] else "validation" if d < bounds[2] else "test"
        ring_members[rid] = r["accounts"]
        ring_types[rid] = r["type"]
    rings_by_account: dict[str, list[str]] = defaultdict(list)
    for rid, members in ring_members.items():
        for a in members:
            rings_by_account[a].append(rid)

    # Signals, scaled by the TRAIN candidates' empirical distribution.
    raw = {cid: _raw_signals(t, idx, len(comp_accounts[cid]), window[comp_split[cid]])
           for cid, idx in comps.items()}
    train_ids = [cid for cid in comps if comp_split[cid] == "train"]
    if not train_ids:
        raise ValueError("no training candidates -- adjust hub_cap or max_component")
    ref = {k: sorted(raw[cid][k] for cid in train_ids) for k in SIGNALS}

    def scaled(k: str, v: float) -> float:
        return round(bisect.bisect_right(ref[k], v) / len(ref[k]), 6)

    cands: list[Candidate] = []
    for cid, idx in comps.items():
        s = comp_split[cid]
        names = {t.accounts[a] for a in comp_accounts[cid]}
        positive = any(t.label[i] for i in idx)
        ring_id = ""
        if positive:
            # Prefer a ring that starts in this window; a ring that started
            # earlier and carries on here still names the component.
            overlap = Counter(r for a in names for r in rings_by_account.get(a, ()))
            same = Counter({r: n for r, n in overlap.items() if ring_split[r] == s})
            overlap = same or overlap
            ring_id = overlap.most_common(1)[0][0] if overlap else ""
        sig = {k: scaled(k, raw[cid][k]) for k in SIGNALS}
        cands.append(Candidate(
            component_id=cid, split=s, score=round(sum(sig.values()) / len(SIGNALS), 6),
            signals=sig, raw_signals=raw[cid], accounts=names, is_positive=positive,
            ring_id=ring_id, has_family=False, cluster_id="", n_txns=len(idx),
            exposure=round(sum(t.usd[i] for i in idx), 2)))

    design = [c for c in cands if c.split in DESIGN_SPLITS]
    costs = derive_costs(design)
    costs["derivation"] = {k: v.replace("INR", "USD") if isinstance(v, str) else v
                           for k, v in costs["derivation"].items()}
    costs["derivation"]["currency"] = "amounts converted to USD with a fixed late-2022 table"

    idx_train = [i for i in range(len(t)) if split_of[i] == "train"]
    params_d = asdict(params)
    fp = hashlib.sha256(json.dumps(
        {"name": name, "params": params_d, "rows": len(t), "file": trans_path.name,
         "bytes": trans_path.stat().st_size}, sort_keys=True).encode()).hexdigest()[:16]
    return BenchDataset(
        name=name, seed=0, candidates=cands,
        test_rings={r: m for r, m in ring_members.items() if ring_split[r] == "test"},
        ring_types=ring_types, costs=costs, coverage_fraction=params.coverage_fraction,
        split_days={s: bounds[k + 1] - bounds[k] for k, s in enumerate(SPLITS)},
        extras={"transaction_level": _txn_level(t, idx_train, comps),
                "weights": {k: 1.0 / len(SIGNALS) for k in SIGNALS}},
        meta={"config_fingerprint": fp, "signals": SIGNALS, "source": SOURCE,
              "generator": "riskmesh.bench.adapters.ibm_aml", "params": params_d,
              "transactions": len(t), "accounts": len(t.accounts), "hubs": len(hubs),
              "laundering_txns": int(sum(t.label)), "rings": ring_source,
              "first_day": date.fromordinal(first_day).isoformat(),
              "dropped_large": dropped,
              "weights_note": "uniform 1/8 over the signals -- not tuned"},
    )


@lru_cache(maxsize=4)
def _cached(name: str, trans: str, patterns: str, params: Params) -> BenchDataset:
    p = Path(patterns)
    return build(name, Path(trans), p if p.exists() else None, params)


def load_files(name: str, seed: int, directory: Path, prefix: str,
               params: Params = Params()) -> BenchDataset:
    """Load `<prefix>_Trans.csv` (+ optional `<prefix>_Patterns.txt`) from a folder."""
    trans = directory / f"{prefix}_Trans.csv"
    ds = _cached(name, str(trans), str(directory / f"{prefix}_Patterns.txt"), params)
    return replace(ds, seed=seed)


def load(name: str, seed: int, directory: Path, params: Params = Params()) -> BenchDataset:
    prefix = DATASETS[name]
    trans = directory / f"{prefix}_Trans.csv"
    if not trans.exists():
        raise MissingData(
            f"{trans} not found. Download {prefix}_Trans.csv (and optionally "
            f"{prefix}_Patterns.txt) from Kaggle, dataset "
            "ealtman2019/ibm-transactions-for-anti-money-laundering-aml, into "
            f"{directory}/ (or point RISKMESH_DATA_DIR at a folder with ibm_aml/ in it).")
    return load_files(name, seed, directory, prefix, params)
