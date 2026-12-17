"""Multi-seed check (audit RM-H3): the headline must not rest on one seed.

Three checks, stdlib only:
  01  run_seed() at the shipped seed reproduces the shipped held-out F1 and
      ring recovery exactly -- the multi-seed loop runs the same protocol.
  02  summarise() reports mean, standard deviation, min/max and the head-to-
      head win count for the shipped scorer against the transaction rule.
  03  a seed whose data fails the dataset-difficulty check is reported as
      such, not silently dropped or scored.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.config import Config
from riskmesh.multiseed import run_seed, summarise

PASSED: list[str] = []


def check(msg: str) -> None:
    PASSED.append(msg)
    print(f"  ok   {msg}")


def test_01_shipped_seed_reproduces_headline() -> None:
    import json

    cfg = Config()
    row = run_seed(cfg.seed)
    ev = json.loads((Path(__file__).resolve().parent.parent / "out" / "eval_report.json")
                    .read_text(encoding="utf-8"))
    assert row["seed"] == cfg.seed
    assert row["ring_score"]["f1"] == ev["primary"]["f1"], (row, ev["primary"])
    assert row["ring_score"]["rings_recovered"] == ev["primary"]["rings_recovered"]
    assert row["ring_score"]["threshold"] == ev["threshold"]
    check(f"01 seed {cfg.seed} reproduces shipped F1 {row['ring_score']['f1']} "
          f"and rings {row['ring_score']['rings_recovered']}")


def test_02_summary_shape() -> None:
    rows = [
        {"seed": 1, "dataset_difficulty": "PASS",
         "ring_score": {"f1": 0.8, "rings_recovered": 8, "rings_in_test": 10},
         "transaction_level": {"f1": 0.7}},
        {"seed": 2, "dataset_difficulty": "PASS",
         "ring_score": {"f1": 0.6, "rings_recovered": 6, "rings_in_test": 10},
         "transaction_level": {"f1": 0.7}},
        {"seed": 3, "dataset_difficulty": "FAIL: too easy",
         "ring_score": None, "transaction_level": None},
    ]
    s = summarise(rows)
    assert s["n_seeds"] == 3 and s["n_scored"] == 2
    assert s["difficulty_failures"] == [3]
    assert abs(s["ring_score_f1"]["mean"] - 0.7) < 1e-9
    assert abs(s["ring_score_f1"]["std"] - 0.141421356) < 1e-6
    assert s["ring_score_f1"]["min"] == 0.6 and s["ring_score_f1"]["max"] == 0.8
    assert abs(s["ring_recovery_rate"]["mean"] - 0.7) < 1e-9
    assert s["head_to_head"] == {"ring_score_wins": 1, "transaction_level_wins": 1, "ties": 0}
    check("02 summarise() reports mean/std/min/max, recovery rate and win counts")


def test_03_difficulty_failure_is_reported() -> None:
    rows = [{"seed": 9, "dataset_difficulty": "FAIL: x",
             "ring_score": None, "transaction_level": None}]
    s = summarise(rows)
    assert s["n_scored"] == 0 and s["difficulty_failures"] == [9]
    assert s["ring_score_f1"] is None
    check("03 a seed that fails the dataset check is listed, not scored")


def main() -> int:
    print("\nRiskMesh multi-seed checks\n")
    test_01_shipped_seed_reproduces_headline()
    test_02_summary_shape()
    test_03_difficulty_failure_is_reported()
    print(f"\n{len(PASSED)}/{len(PASSED)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
