"""Degree caps are fitted on the training window only (audit RM-M1, roadmap M1).
Plain asserts:  python tests/test_graph_caps.py

  01  a value that becomes a hub only after the training window is NOT capped:
      the cap decision never reads validation or test transactions.
  02  a value that is a hub inside the training window is capped for every
      period, including validation and test.
  03  the minimum-edge-weight rule still counts usage over every period (it is
      a per-account rule, not a fitted parameter).
  04  on the shipped seed the train-only rule caps exactly the NAT IPs, the
      same set the all-period count gave, so the frozen figures stand.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.config import Config  # noqa: E402
from riskmesh.generate import Txn, generate, nat_ip_ids  # noqa: E402
from riskmesh.graph import build_graph  # noqa: E402

PASSED: list[str] = []
DAY = 1440


def check(name: str) -> None:
    PASSED.append(name)
    print(f"  ok  {name}")


def _txn(i: int, day: int, account: str, ip: str, device: str | None = None) -> Txn:
    return Txn(txn_id=f"t{i}", ts_minute=day * DAY + i % 600, account_id=account,
               device_id=device or f"d_{account}", ip_id=ip,
               instrument_id=f"i_{account}", merchant_id="m0", amount=10.0,
               status="captured", is_refund=0, account_age_days=100)


def _uses(start: int, day: int, accounts: list[str], ip: str, times: int = 2) -> list[Txn]:
    out, i = [], start
    for a in accounts:
        for _ in range(times):
            out.append(_txn(i, day, a, ip))
            i += 1
    return out


def test_01_02_03() -> None:
    cfg = Config()
    cap = cfg.max_ip_degree
    late = [f"late{k}" for k in range(cap + 3)]      # hub only in the test window
    early = [f"early{k}" for k in range(cap + 3)]    # hub inside training
    test_day = cfg.train_days + cfg.val_days + 1
    txns = (_uses(0, 2, early, "ip_early")
            + _uses(1000, test_day, late, "ip_late")
            # an early-hub account keeps using the early hub in the test window
            + _uses(2000, test_day, early[:2], "ip_early"))

    g = build_graph(cfg, txns)
    assert "ip_late" not in g.capped["ip_id"], "cap decision read the test window"
    sizes = {frozenset(c.accounts) for c in g.components}
    assert frozenset(late) in sizes, "post-training hub did not link as an ordinary value"
    check("01 a hub that appears only after training is not capped")

    assert "ip_early" in g.capped["ip_id"]
    assert not any(c.accounts & set(early) for c in g.components), \
        "a training-window hub still linked accounts in a later period"
    check("02 a training-window hub is capped in every period")

    # One account touches a small IP once in training and once in test: two
    # uses in total meet min_edge_txns=2, so the per-account rule counts both.
    assert cfg.min_edge_txns == 2
    small = [_txn(5000, 1, "x1", "ip_small"), _txn(5001, test_day, "x1", "ip_small"),
             _txn(5002, 1, "x2", "ip_small"), _txn(5003, 1, "x2", "ip_small")]
    g2 = build_graph(cfg, small)
    assert any(c.accounts == {"x1", "x2"} for c in g2.components), \
        "edge weight should count usage over every period"
    check("03 minimum edge weight still counts every period")


def test_04_shipped_seed() -> None:
    cfg = Config()
    txns, _ = generate(cfg)
    g = build_graph(cfg, txns)
    nat = set(nat_ip_ids(cfg))
    assert set(g.capped["ip_id"]) == {ip for ip in g.edge_counts["ip_id"] if ip in nat}, \
        "train-only caps should still catch exactly the NAT IPs"
    assert not g.capped["device_id"] and not g.capped["instrument_id"]
    assert g.cap_window == (0, cfg.train_days)
    check("04 shipped seed: train-only caps = the NAT IPs, figures unchanged")


def main() -> int:
    print("\ntrain-only degree caps (RM-M1)\n")
    test_01_02_03()
    test_04_shipped_seed()
    print(f"\n{len(PASSED)}/4 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
