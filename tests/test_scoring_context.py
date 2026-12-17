"""RM-M1 and RM-L2: what the scorer's population baselines are built from.

RM-M1: the base anomaly rate every component is compared against came from
the whole transaction stream, test period included. It must come from the
train period only, like every other fitted quantity.

RM-L2: the 180-day account-age horizon lived as a literal in score.py, out
of reach of the config fingerprint. It must be a Config field the scorer reads.

Run:  python tests/test_scoring_context.py
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.config import Config  # noqa: E402
from riskmesh.generate import generate  # noqa: E402
from riskmesh.graph import build_graph  # noqa: E402
from riskmesh.score import ScoringContext, score_all  # noqa: E402

PASS = 0


def check(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  ok   {msg}")


def main() -> None:
    print("RiskMesh scoring-context checks\n")
    cfg = Config()
    txns, _ = generate(cfg)
    graph = build_graph(cfg, txns)
    ctx = ScoringContext.from_graph(cfg, txns, graph)

    train = [t for t in txns if cfg.period_of_day(t.ts_minute // 1440) == "train"]
    bad = sum(1 for t in train if t.is_refund or t.status == "failed")
    assert abs(ctx.base_anomaly_rate - bad / len(train)) < 1e-12, (
        ctx.base_anomaly_rate, bad / len(train))
    check(f"01 base anomaly rate from {len(train)} train-period transactions only "
          f"({ctx.base_anomaly_rate:.4f})")

    assert cfg.account_newness_horizon_days == 180
    short = replace(cfg, account_newness_horizon_days=90)
    a = score_all(cfg, txns, graph)
    b = score_all(short, txns, graph)
    med = a[0].signals["account_newness"].raw
    assert abs(a[0].signals["account_newness"].normalized
               - max(0.0, min(1.0, 1 - med / 180))) < 1e-9
    assert abs(b[0].signals["account_newness"].normalized
               - max(0.0, min(1.0, 1 - med / 90))) < 1e-9
    assert cfg.fingerprint() != short.fingerprint()
    check("02 account-newness horizon is Config.account_newness_horizon_days "
          "and is part of the fingerprint")
    print(f"\n{PASS}/{PASS} checks passed")


if __name__ == "__main__":
    main()
