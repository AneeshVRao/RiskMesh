"""Simulator v2: scale presets, new typologies, drift (roadmap M3).
Plain asserts:  python tests/test_simulator_v2.py

  01  the v1 world is unchanged: same transactions and labels, same
      fingerprint, whether built from Config() or scenario("synthetic").
  02  switching v2 on only ADDS transactions: every v1 transaction is still
      there, unchanged.
  03  every new ring typology and the festival cluster reach every split.
  04  each typology has its mechanism: a fan-out star on one card, a fan-in
      chain where no card is held by more than two members, takeovers of old
      accounts, a rotation where no pool device sees the whole ring.
  05  drift weakens test-period rings: fewer of their transactions run over
      ring-shared devices or IPs than without drift.
  06  scale presets multiply every count; scenario names parse; bad names fail.
  07  the bench loads scenario datasets by name and reports recovery per
      ring type, including the new types.
  08  D5 detectors: ip-share weights sum to 1; the ablation removes the
      column from selection, fit and scoring; XGBoost contributions run.
  09  no labelled account transacts outside its period, even when a burst
      starts in the last minutes of the period's last day (medium seed 1 and
      small seed 14 both hit this before the fix), in v1, v2 and drift worlds.
  10  every new typology is recoverable in principle: for most rings of each
      type, one graph component holds at least the coverage fraction of its
      members (a typology that never forms a component measures nothing).
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.config import Config  # noqa: E402
from riskmesh.generate import generate  # noqa: E402
from riskmesh.scenarios import SCALES, names, parse, scaled, scenario  # noqa: E402
from riskmesh.typologies import V2_CLUSTER_TYPES, V2_RING_TYPES  # noqa: E402

PASSED: list[str] = []
_CACHE: dict[str, tuple] = {}


def check(name: str) -> None:
    PASSED.append(name)
    print(f"  ok  {name}")


def world(name: str) -> tuple:
    if name not in _CACHE:
        _CACHE[name] = generate(scenario(name))
    return _CACHE[name]


def _body(t) -> tuple:
    return t[1:]  # everything but the renumbered txn_id


def _ring_txns(name: str) -> dict[str, list]:
    txns, labels = world(name)
    member = {lb.account_id: lb for lb in labels if lb.ring_id}
    out: dict[str, list] = defaultdict(list)
    for t in txns:
        if t.account_id in member:
            out[member[t.account_id].ring_id].append(t)
    return out


def _ring_meta(name: str) -> dict[str, tuple[str, str, int]]:
    _, labels = world(name)
    meta: dict[str, list] = defaultdict(list)
    for lb in labels:
        if lb.ring_id:
            meta[lb.ring_id].append(lb)
    return {r: (lbs[0].ring_type, lbs[0].active_period, len(lbs)) for r, lbs in meta.items()}


def _max_holders(txns: list, attr: str) -> int:
    holders: dict[str, set] = defaultdict(set)
    for t in txns:
        holders[getattr(t, attr)].add(t.account_id)
    return max(len(v) for v in holders.values())


def test_01_v1_unchanged() -> None:
    a = generate(Config())
    b = world("synthetic")
    assert a == b, "scenario('synthetic') differs from Config()"
    assert Config().fingerprint() == "db6aae8bc88d56fd", Config().fingerprint()
    assert scenario("synthetic").fingerprint() == "db6aae8bc88d56fd"
    assert scenario("synthetic-v2").fingerprint() != "db6aae8bc88d56fd"
    check("01 v1 world and fingerprint unchanged")


def test_02_v2_only_adds() -> None:
    v1, _ = world("synthetic")
    v2, _ = world("synthetic-v2")
    have = defaultdict(int)
    for t in v2:
        have[_body(t)] += 1
    for t in v1:
        assert have[_body(t)] > 0, f"v1 transaction lost or changed: {t}"
        have[_body(t)] -= 1
    assert len(v2) > len(v1)
    check(f"02 v2 adds {len(v2) - len(v1)} transactions, all {len(v1)} v1 ones kept")


def test_03_types_reach_every_split() -> None:
    _, labels = world("synthetic-v2")
    seen = {(lb.ring_type, lb.active_period) for lb in labels if lb.ring_id}
    seen |= {(lb.cluster_type, lb.active_period) for lb in labels if lb.cluster_id}
    for t in V2_RING_TYPES + V2_CLUSTER_TYPES:
        for p in ("train", "validation", "test"):
            assert (t, p) in seen, f"{t} missing from {p}"
    check("03 every new typology reaches train, validation and test")


def test_04_mechanisms() -> None:
    rings = _ring_txns("synthetic-v2")
    meta = _ring_meta("synthetic-v2")
    by_type: dict[str, list[str]] = defaultdict(list)
    for r, (rtype, _, _) in meta.items():
        by_type[rtype].append(r)
    for r in by_type["mule_fanout"]:
        assert _max_holders(rings[r], "instrument_id") == meta[r][2], f"{r}: no source card star"
    for r in by_type["mule_fanin"]:
        assert _max_holders(rings[r], "instrument_id") == 2, f"{r}: chain link held by >2"
    for r in by_type["ato"]:
        assert min(t.account_age_days for t in rings[r]) >= 200, f"{r}: takeover of a young account"
    for r in by_type["rotation"]:
        size = meta[r][2]
        for attr in ("device_id", "ip_id"):
            assert 2 <= _max_holders(rings[r], attr) < size, f"{r}: rotation {attr} pool degenerate"
    check("04 fan-out star, fan-in chain, old-account takeover, device rotation")


def _shared_share(name: str) -> float:
    """Share of test-period ring transactions over a device or IP that two or
    more members of the same ring used."""
    rings = _ring_txns(name)
    meta = _ring_meta(name)
    hit = total = 0
    for r, txns in rings.items():
        if meta[r][1] != "test":
            continue
        shared = set()
        for attr in ("device_id", "ip_id"):
            holders: dict[str, set] = defaultdict(set)
            for t in txns:
                holders[getattr(t, attr)].add(t.account_id)
            shared |= {v for v, h in holders.items() if len(h) >= 2}
        hit += sum(1 for t in txns if t.device_id in shared or t.ip_id in shared)
        total += len(txns)
    return hit / total


def test_05_drift() -> None:
    plain, drifted = _shared_share("synthetic-v2"), _shared_share("synthetic-drift")
    assert drifted < plain - 0.05, (plain, drifted)
    check(f"05 drift cuts test-ring shared-infrastructure traffic {plain:.2f} -> {drifted:.2f}")


def test_06_scale_and_names() -> None:
    base = Config()
    med = scaled(base, "medium")
    assert SCALES["medium"] == 10
    assert med.n_accounts == 10 * base.n_accounts and med.n_rings == 10 * base.n_rings
    assert med.target_txns == 10 * base.target_txns and med.days == base.days
    assert med.max_device_degree == base.max_device_degree
    v2m = scenario("synthetic-v2-medium")
    assert v2m.n_rings_ato == 40 and v2m.scale == "medium"
    assert scenario("synthetic-drift").drift_strength == 1.0
    assert parse("synthetic-drift-large") == ("synthetic-drift", "large")
    assert "synthetic-v2-medium" in names()
    for bad in ("synthetic-huge", "elsewhere"):
        try:
            scenario(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad} accepted")
    try:
        Config(drift_strength=1.5)
    except ValueError:
        pass
    else:
        raise AssertionError("drift_strength 1.5 accepted")
    check("06 scale presets multiply counts; names parse; bad names refused")


def test_07_bench_types() -> None:
    from riskmesh.bench import leaderboard, protocol
    from riskmesh.bench.__main__ import load_dataset
    from riskmesh.bench.capacity import CAPACITIES
    from riskmesh.bench.detectors import registry
    ds = load_dataset("synthetic-v2", 2)
    assert ds.name == "synthetic-v2" and ds.meta["v2"] is True
    rec = protocol.run(ds, registry()["hand_weighted"](), CAPACITIES["normal"], None)
    assert rec["status"] == "ok", rec
    types = set(rec["test"]["per_ring_type"])
    assert set(V2_RING_TYPES) <= types, types
    md = leaderboard.to_markdown(leaderboard.aggregate([rec]))
    assert "Ring recovery by ring type" in md and "| mule_fanin |" in md
    check("07 bench loads scenarios and reports every ring type")


def test_08_d5_detectors() -> None:
    from riskmesh.bench import protocol
    from riskmesh.bench.__main__ import load_dataset
    from riskmesh.bench.capacity import CAPACITIES
    from riskmesh.bench.detectors import Ablated, HandWeighted, XGBoost, registry, signal_names
    ds = load_dataset("synthetic", 3)
    w = HandWeighted(ip_share=0.10).effective_weights(ds.view())
    assert abs(sum(w.values()) - 1.0) < 1e-9 and abs(w["ip_sharing"] - 0.10) < 1e-12
    assert registry()["hand_weighted:ip20"]().name == "hand_weighted:ip20"

    seen: list[list[str]] = []

    class Spy(HandWeighted):
        def score(self, view, rows):
            seen.append(list(signal_names(view)))
            return super().score(view, rows)

    ab = Ablated(Spy(), ("ip_sharing",))
    rec = protocol.run(ds, ab, CAPACITIES["normal"], None)
    assert rec["status"] == "ok" and rec["detector"] == "hand_weighted:no_ip_sharing", rec
    assert seen and all("ip_sharing" not in s for s in seen)

    if XGBoost.available():
        x = XGBoost(hyperparameters={"n_estimators": 20, "max_depth": 2})
        design = ds.design()
        x.fit(ds.view(), design)
        contrib = x.contributions(ds.view(), design[:3])
        assert len(contrib) == 3 and all("bias" in v for v in contrib.values())
    check("08 D5 weights sum to 1; ablation hides the column; contributions run")


def test_09_bursts_stay_in_period() -> None:
    from dataclasses import replace
    cfgs = [replace(Config(), seed=14), scenario("synthetic-medium", 1)]
    cfgs += [scenario(n, s) for n in ("synthetic-v2", "synthetic-drift") for s in (1, 2, 14)]
    for cfg in cfgs:
        txns, labels = generate(cfg)
        period = {lb.account_id: lb.active_period for lb in labels if lb.active_period}
        bounds = cfg.split_boundaries
        for t in txns:
            p = period.get(t.account_id)
            if p:
                lo, hi = bounds[p]
                assert lo <= t.ts_minute // 1440 < hi, (cfg.seed, cfg.scale, t, p)
    check("09 no labelled account transacts outside its period")


def test_10_typologies_recoverable() -> None:
    from riskmesh.graph import build_graph
    cfg = scenario("synthetic-v2")
    txns, labels = world("synthetic-v2")
    graph = build_graph(cfg, txns)
    groups: dict[tuple[str, str], set] = defaultdict(set)
    for lb in labels:
        if lb.ring_type in V2_RING_TYPES:
            groups[(lb.ring_type, lb.ring_id)].add(lb.account_id)
        elif lb.cluster_type in V2_CLUSTER_TYPES:
            groups[(lb.cluster_type, lb.cluster_id)].add(lb.account_id)
    covered: dict[str, list[bool]] = defaultdict(list)
    for (kind, _), members in groups.items():
        best = max((len(c.accounts & members) for c in graph.components), default=0)
        covered[kind].append(best >= cfg.positive_component_ring_fraction * len(members))
    for kind, flags in sorted(covered.items()):
        assert sum(flags) >= len(flags) / 2, f"{kind}: only {sum(flags)}/{len(flags)} form a component"
    check("10 every new typology mostly forms a component: " + ", ".join(
        f"{k} {sum(v)}/{len(v)}" for k, v in sorted(covered.items())))


def main() -> int:
    for fn in (test_01_v1_unchanged, test_02_v2_only_adds, test_03_types_reach_every_split,
               test_04_mechanisms, test_05_drift, test_06_scale_and_names,
               test_07_bench_types, test_08_d5_detectors, test_09_bursts_stay_in_period,
               test_10_typologies_recoverable):
        fn()
    print(f"{len(PASSED)}/10 simulator v2 checks passed")
    return 0 if len(PASSED) == 10 else 1


if __name__ == "__main__":
    raise SystemExit(main())
