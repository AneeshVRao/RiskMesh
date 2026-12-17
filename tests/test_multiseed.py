"""Multi-seed check (audit RM-H3): the headline must not rest on one seed.

Three checks, stdlib only:
  01  run_seed() at the shipped seed reproduces the shipped held-out F1 and
      ring recovery exactly -- the multi-seed loop runs the same protocol.
  02  summarise() reports mean, standard deviation, min/max and the head-to-
      head win count for the shipped scorer against the transaction rule.
  03  a seed whose data fails the dataset-difficulty check is reported as
      such, not silently dropped or scored.
  04  each seed also reports the scorer under the F1 rule, the shared-device
      rule and recall per ring type, so the head-to-head compares rivals
      chosen by the same rule (review finding).
  05  a seed where no threshold passes the admission guard is reported, not
      allowed to abort the whole report.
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


def _row(seed, loss_f1, f1_rule_f1, txn_f1, dev_f1, rec, per_type):
    return {"seed": seed, "dataset_difficulty": "PASS",
            "ring_score": {"f1": loss_f1, "rings_recovered": rec, "rings_in_test": 10},
            "ring_score_f1_rule": {"f1": f1_rule_f1, "rings_recovered": rec - 1,
                                   "rings_in_test": 10},
            "transaction_level": {"f1": txn_f1},
            "shared_device_only": {"f1": dev_f1},
            "per_ring_type": per_type}


def test_02_summary_shape() -> None:
    t1 = [{"ring_type": "device", "n": 2, "ring_score_caught": 2,
           "transaction_level_caught": 0},
          {"ring_type": "refund", "n": 1, "ring_score_caught": 0,
           "transaction_level_caught": 1}]
    t2 = [{"ring_type": "device", "n": 2, "ring_score_caught": 1,
           "transaction_level_caught": 1}]
    rows = [
        _row(1, 0.8, 0.9, 0.7, 0.5, 8, t1),
        _row(2, 0.6, 0.6, 0.7, 0.8, 6, t2),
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
    assert abs(s["ring_score_f1_rule_f1"]["mean"] - 0.75) < 1e-9
    # head to head on F1 uses the scorer's F1-rule threshold, the same rule
    # the rivals' cutoffs are chosen by
    assert s["head_to_head"]["rule"] == "both sides at their validation-F1 cutoff"
    assert s["head_to_head"]["vs_transaction_level"] == {
        "ring_score_wins": 1, "rival_wins": 1, "ties": 0}
    assert s["head_to_head"]["vs_shared_device_only"] == {
        "ring_score_wins": 1, "rival_wins": 1, "ties": 0}
    pooled = {r["ring_type"]: r for r in s["per_ring_type_pooled"]}
    assert pooled["device"]["n"] == 4 and pooled["device"]["ring_score_recall"] == 0.75
    assert pooled["device"]["transaction_level_recall"] == 0.25
    assert pooled["refund"]["ring_score_recall"] == 0.0
    check("02 summarise(): spread, same-rule head-to-heads, pooled per-ring-type recall")


def test_03_difficulty_failure_is_reported() -> None:
    rows = [{"seed": 9, "dataset_difficulty": "FAIL: x",
             "ring_score": None, "transaction_level": None}]
    s = summarise(rows)
    assert s["n_scored"] == 0 and s["difficulty_failures"] == [9]
    assert s["ring_score_f1"] is None
    check("03 a seed that fails the dataset check is listed, not scored")


def test_04_seed_row_has_same_rule_rivals() -> None:
    from riskmesh.evaluate import build_candidates, select_threshold_by_f1
    from riskmesh.generate import generate
    from riskmesh.graph import build_graph
    from riskmesh.score import score_all
    from riskmesh.split import assign_splits

    cfg = Config()
    row = run_seed(cfg.seed)
    for key in ("ring_score_f1_rule", "shared_device_only", "per_ring_type"):
        assert row.get(key), (key, sorted(row))
    txns, labels = generate(cfg)
    graph = build_graph(cfg, txns)
    cands = build_candidates(cfg, graph, score_all(cfg, txns, graph),
                             assign_splits(cfg, graph, labels), labels)
    t_f1, _ = select_threshold_by_f1(cfg, [c for c in cands if c.split == "validation"])
    assert row["ring_score_f1_rule"]["threshold"] == t_f1, row["ring_score_f1_rule"]
    types = {r["ring_type"] for r in row["per_ring_type"]}
    assert "device" in types, types
    first = row["per_ring_type"][0]
    for name in ("ring_score", "ring_score_f1_rule", "transaction_level",
                 "shared_device_only"):
        assert f"{name}_caught" in first, (name, first)
    check(f"04 seed row adds F1-rule scorer (t={t_f1}), shared-device rule and "
          f"{len(types)} ring types")


def test_05_admission_failure_is_reported() -> None:
    import riskmesh.multiseed as ms
    from riskmesh.costmodel import ModelAdmissionFailure

    real = ms.select_threshold

    def refuse(*a, **k):
        raise ModelAdmissionFailure("no threshold passes the guard")

    ms.select_threshold = refuse
    try:
        row = ms.run_seed(Config().seed)
    finally:
        ms.select_threshold = real
    assert row["ring_score"] is None, row
    assert row["admission"].startswith("FAIL"), row
    s = ms.summarise([row])
    assert s["admission_failures"] == [row["seed"]] and s["n_scored"] == 0
    check("05 a seed with no admissible threshold is listed, not a crash")


def main() -> int:
    print("\nRiskMesh multi-seed checks\n")
    test_01_shipped_seed_reproduces_headline()
    test_02_summary_shape()
    test_03_difficulty_failure_is_reported()
    test_04_seed_row_has_same_rule_rivals()
    test_05_admission_failure_is_reported()
    print(f"\n{len(PASSED)}/{len(PASSED)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
