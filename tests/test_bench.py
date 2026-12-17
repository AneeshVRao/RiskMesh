"""riskmesh.bench checks (roadmap M1). Plain asserts:  python tests/test_bench.py

  01  capacity: "normal" and the legacy FPR-0.20 cap both reproduce the
      shipped threshold 0.23; tight reviews no more than 20%; an impossible
      capacity raises ModelAdmissionFailure instead of picking 1.0.
  02  the hand-weighted detector reproduces Candidate.score.
  03  detectors never see a label at score time.
  04  fit() is handed design rows only; a test row raises.
  05  a constant-score detector is refused, and its record holds no test read.
  06  the existing results reproduce through the interface: hand-weighted
      16/20 rings, F1 0.880; XGBoost 17/20, F1 0.9583.
  07  the test split cannot be read before the choice is frozen.
  08  summaries use a t-interval; seeds that fail the difficulty check are
      counted as skipped, never averaged in.
  09  average precision matches the textbook step-wise definition.
  10  shipped-model rule: lowest mean relative validation loss, ties to the
      simpler detector, never a test number.
  11  refit on train+validation happens under the legacy capacity only; under
      a capacity setting the model that chose the threshold reads test.
  12  detectors get a label-free view: no candidates, no test rings.
  13  a crashing detector, a NaN score on test, or no validation rows gives a
      recorded status instead of stopping the grid; wins skip missing values.
  14  under a capacity setting XGBoost picks its config on an inner split of
      train and never fits or judges on real validation rows while choosing.
  15  t quantile beyond the table (df 40 -> 2.021); a zero reference loss is
      left out of the shipped-model ratio.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.bench import capacity as cap_mod
from riskmesh.bench import detectors as det
from riskmesh.bench import leaderboard, protocol, stats
from riskmesh.bench.task import synthetic_dataset
from riskmesh.config import Config
from riskmesh.costmodel import ModelAdmissionFailure
from riskmesh.errors import DesignSplitViolation

PASSED: list[str] = []


def check(name: str) -> None:
    PASSED.append(name)
    print(f"  ok   {name}")


def _scored(ds, detector, split):
    rows = [c for c in ds.candidates if c.split == split]
    s = detector.score(ds, protocol.unlabelled(rows))
    return [replace(c, score=s[c.component_id]) for c in rows]


def test_01_capacity(ds) -> None:
    hw = det.HandWeighted()
    val = _scored(ds, hw, "validation")
    legacy = cap_mod.select_threshold_by_capacity(val, ds.costs, cap_mod.CAPACITIES["legacy_fpr_0.20"])
    normal = cap_mod.select_threshold_by_capacity(val, ds.costs, cap_mod.CAPACITIES["normal"])
    tight = cap_mod.select_threshold_by_capacity(val, ds.costs, cap_mod.CAPACITIES["tight"])
    generous = cap_mod.select_threshold_by_capacity(val, ds.costs, cap_mod.CAPACITIES["generous"])
    assert legacy["threshold"] == 0.23, legacy
    assert normal["threshold"] == 0.23, normal
    assert tight["review_rate"] <= 0.20, tight
    assert generous["threshold"] <= normal["threshold"], generous
    assert generous["expected_loss"] <= normal["expected_loss"] <= tight["expected_loss"]
    try:
        cap_mod.select_threshold_by_capacity(
            val, ds.costs, cap_mod.Capacity("none", max_review_rate=0.0))
    except ModelAdmissionFailure:
        pass
    else:
        raise AssertionError("a zero-capacity team was given a threshold")
    try:
        cap_mod.select_threshold_by_capacity(
            [c for c in ds.candidates if c.split == "test"], ds.costs, cap_mod.CAPACITIES["normal"])
    except DesignSplitViolation:
        pass
    else:
        raise AssertionError("capacity selection accepted test rows")
    check("01 capacity: normal and legacy both give 0.23; tight <= 20% reviewed; "
          "zero capacity and test rows refused")


def test_02_hand_weighted(ds) -> None:
    hw = det.HandWeighted()
    s = hw.score(ds, protocol.unlabelled(ds.candidates))
    worst = max(abs(s[c.component_id] - c.score) for c in ds.candidates)
    assert worst < 1e-5, worst
    check(f"02 hand-weighted detector reproduces Candidate.score (max diff {worst:.1e})")


class _Spy(det.Detector):
    name = "spy"
    family = "baseline"
    complexity = 0

    def __init__(self) -> None:
        self.fit_splits: set[str] = set()
        self.seen_labels: set[tuple] = set()

    def fit(self, ds, rows) -> None:
        det.check_design(rows)
        self.fit_splits |= {c.split for c in rows}

    def score(self, ds, rows):
        for c in rows:
            self.seen_labels.add((c.is_positive, c.ring_id, c.cluster_id, c.has_family))
        return {c.component_id: c.signals["device_sharing"] for c in rows}


def test_03_04_labels_and_design(ds) -> None:
    spy = _Spy()
    rec = protocol.run(ds, spy, cap_mod.CAPACITIES["normal"])
    assert spy.seen_labels == {(False, "", "", False)}, spy.seen_labels
    check("03 detectors see no label at score time")
    assert spy.fit_splits <= {"train", "validation"}, spy.fit_splits
    assert rec["admitted"] in (True, False)
    try:
        det.check_design([c for c in ds.candidates if c.split == "test"][:1])
    except DesignSplitViolation:
        pass
    else:
        raise AssertionError("check_design accepted a test row")
    check("04 fit() gets design rows only; a test row raises")


class _Constant(det.Detector):
    name = "constant"
    family = "baseline"
    complexity = 0

    def score(self, ds, rows):
        return {c.component_id: 0.5 for c in rows}


def test_05_constant_refused(ds) -> None:
    rec = protocol.run(ds, _Constant(), cap_mod.CAPACITIES["normal"])
    assert rec["admitted"] is False, rec
    assert rec["test"] is None, rec
    assert "distinct" in rec["refused_reason"], rec
    check("05 a constant detector is refused and its test split is never read")


def test_06_reproduce(ds) -> None:
    rec = protocol.run(ds, det.HandWeighted(), cap_mod.CAPACITIES["normal"])
    t = rec["test"]
    assert rec["validation"]["threshold"] == 0.23
    assert (t["rings_recovered"], t["rings_in_test"]) == (16, 20), t
    assert t["f1"] == 0.88, t
    msg = "hand-weighted 16/20, F1 0.880"
    if det.XGBoost.available():
        rec = protocol.run(ds, det.XGBoost(), cap_mod.CAPACITIES["legacy_fpr_0.20"])
        t = rec["test"]
        assert rec["selection"]["winner"] == "X2_moderate", rec["selection"]
        assert rec["validation"]["threshold"] == 0.24, rec["validation"]
        assert (t["rings_recovered"], t["f1"]) == (17, 0.9583), t
        msg += "; XGBoost 17/20, F1 0.9583"
    if det.GraphSAGE.available():
        frozen = json.loads((Path(__file__).resolve().parent.parent / "experiments"
                             / "graphsage_policy.json").read_text(encoding="utf-8"))
        rec = protocol.run(ds, det.GraphSAGE(), cap_mod.CAPACITIES["legacy_fpr_0.20"])
        t, h = rec["test"], frozen["held_out"]
        assert rec["selection"]["winner"] == frozen["winner"], rec["selection"]
        assert rec["validation"]["threshold"] == h["threshold"], rec["validation"]
        assert (t["rings_recovered"], t["f1"]) == (h["rings_recovered"], h["f1"]), (t, h)
        msg += f"; GraphSAGE {t['rings_recovered']}/20, F1 {t['f1']}"
    else:
        msg += "; GraphSAGE skipped (torch not installed)"
    check(f"06 existing results reproduce through the interface: {msg}")


def test_07_freeze_before_read(ds) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="riskmesh_bench_"))
    try:
        try:
            protocol.read_test(ds, det.HandWeighted(), None)
        except protocol.ChoiceNotFrozen:
            pass
        else:
            raise AssertionError("test read without a frozen choice")
        rec = protocol.run(ds, det.HandWeighted(), cap_mod.CAPACITIES["normal"], record_dir=tmp)
        frozen = json.loads(Path(rec["frozen_choice_path"]).read_text(encoding="utf-8"))
        assert frozen["threshold"] == rec["validation"]["threshold"]
        assert "test" not in frozen
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    check("07 test split unreadable before the validation choice is frozen to disk")


def test_08_summary() -> None:
    s = stats.summary([0.5, 0.6, 0.7, 0.8])
    assert s["n"] == 4 and abs(s["mean"] - 0.65) < 1e-9
    # t(0.975, df=3) = 3.182; sd = 0.1291; half-width = 0.2054
    assert abs(s["ci95_high"] - 0.8554) < 1e-3, s
    recs = [
        {"dataset": "d", "seed": 1, "detector": "a", "capacity": "normal", "status": "ok",
         "admitted": True, "validation": {"expected_loss": 10.0},
         "test": {"ring_recovery_rate": 0.5, "f1": 0.5, "pr_auc": 0.5,
                  "false_positive_rate": 0.1, "review_rate": 0.2, "expected_cost": 1.0}},
        {"dataset": "d", "seed": 2, "detector": "a", "capacity": "normal",
         "status": "dataset_difficulty_failed", "admitted": False, "test": None},
    ]
    agg = leaderboard.aggregate(recs)
    row = agg["rows"][0]
    assert row["n_scored"] == 1 and row["n_skipped_dataset"] == 1, row
    assert row["metrics"]["ring_recovery_rate"]["mean"] == 0.5
    check("08 t-interval summaries; difficulty-failed seeds counted, not averaged")


def test_09_average_precision() -> None:
    # ranked: + - + -  -> AP = (1/1 + 2/3) / 2 = 0.8333
    ap = stats.average_precision([0.9, 0.8, 0.7, 0.1], [True, False, True, False])
    assert abs(ap - 0.833333) < 1e-5, ap
    assert stats.average_precision([0.5, 0.5], [True, False]) == 0.5
    check("09 average precision is the step-wise definition")


def test_10_shipped_rule() -> None:
    def r(det_name, seed, loss, complexity):
        return {"dataset": "d", "seed": seed, "detector": det_name, "capacity": "normal",
                "status": "ok", "admitted": True, "complexity": complexity,
                "validation": {"expected_loss": loss}, "test": {"ring_recovery_rate": 0.0}}
    recs = [r("hand_weighted", 1, 100, 1), r("hand_weighted", 2, 100, 1),
            r("xgboost", 1, 50, 3), r("xgboost", 2, 70, 3),
            r("logistic", 1, 60, 2), r("logistic", 2, 60, 2)]
    pick = leaderboard.shipped_model(recs, "normal", reference="hand_weighted")
    assert pick["detector"] == "logistic", pick  # 0.60 vs 0.60 -> simpler wins
    recs[4]["test"]["ring_recovery_rate"] = 1.0  # test numbers must not matter
    assert leaderboard.shipped_model(recs, "normal", reference="hand_weighted")["detector"] == "logistic"
    check("10 shipped-model rule: validation loss only, ties to the simpler model")


class _Refit(det.HandWeighted):
    name = "refit_spy"
    refit_on_design = True

    def __init__(self) -> None:
        super().__init__()
        self.fits: list[set[str]] = []
        self.views: list[type] = []

    def select(self, ds, design, capacity=None):
        self.views.append(type(ds))
        return None

    def fit(self, ds, rows):
        self.views.append(type(ds))
        self.fits.append({c.split for c in rows})

    def score(self, ds, rows):
        self.views.append(type(ds))
        return super().score(ds, rows)


def test_11_12_refit_and_view(ds) -> None:
    spy = _Refit()
    protocol.run(ds, spy, cap_mod.CAPACITIES["normal"])
    assert spy.fits == [{"train"}], spy.fits
    spy = _Refit()
    protocol.run(ds, spy, cap_mod.CAPACITIES["legacy_fpr_0.20"])
    assert spy.fits == [{"train"}, {"train", "validation"}], spy.fits
    check("11 refit on train+validation under the legacy capacity only")
    assert spy.views and all(v.__name__ == "DetectorView" for v in spy.views), spy.views
    view = ds.view()
    assert not hasattr(view, "candidates") and not hasattr(view, "test_rings")
    check("12 detectors get a label-free view of the dataset")


class _Crash(det.HandWeighted):
    name = "crash"

    def fit(self, ds, rows):
        raise RuntimeError("boom")


class _NanOnTest(det.HandWeighted):
    name = "nan_on_test"

    def score(self, ds, rows):
        out = super().score(ds, rows)
        if any(c.component_id in self.test_ids for c in rows):
            out = {k: float("nan") for k in out}
        return out


def test_13_robustness(ds) -> None:
    normal = cap_mod.CAPACITIES["normal"]
    rec = protocol.run(ds, _Crash(), normal)
    assert rec["status"] == "error" and "boom" in rec["error"], rec
    nan = _NanOnTest()
    nan.test_ids = {c.component_id for c in ds.rows("test")}
    rec = protocol.run(ds, nan, normal)
    assert rec["status"] == "error" and rec["error_stage"] == "test", rec
    assert rec["test"] is None
    try:
        cap_mod.select_threshold_by_capacity([], ds.costs, normal)
    except ModelAdmissionFailure:
        pass
    else:
        raise AssertionError("empty validation should be refused")
    assert stats.wins([0.5, None, 0.7], [0.4, 0.3, None]) == {"wins": 1, "losses": 0, "ties": 0}
    check("13 crashes, NaN scores and empty validation are recorded, not fatal")


def test_14_xgboost_inner_split(ds) -> None:
    if not det.XGBoost.available():
        check("14 skipped (xgboost not installed)")
        return
    seen: list[set[str]] = []
    xgb = det.XGBoost()
    real_fit = xgb.fit

    def fit(view, rows):
        seen.append({c.split for c in rows})
        return real_fit(view, rows)

    xgb.fit = fit
    val_ids = {c.component_id for c in ds.rows("validation")}
    sel = xgb.select(ds.view(), ds.design(), capacity=cap_mod.CAPACITIES["normal"])
    assert "inner split" in sel["selection_rows"], sel
    assert all(s == {"train"} for s in seen), seen
    inner = det.inner_design(ds.seed, ds.design())
    assert not ({c.component_id for c in inner} & val_ids)
    assert 0.2 < sum(c.split == "validation" for c in inner) / len(inner) < 0.45
    check(f"14 XGBoost picks {sel['winner']} on an inner split of train under a capacity")


def test_15_t_and_zero_reference() -> None:
    assert abs(stats.t95(40) - 2.021) < 0.002, stats.t95(40)
    assert abs(stats.t95(100) - 1.984) < 0.002, stats.t95(100)

    def r(det_name, seed, loss):
        return {"dataset": "d", "capacity": "normal", "seed": seed, "detector": det_name,
                "status": "ok", "complexity": 1, "validation": {"expected_loss": loss}}
    recs = [r("hand_weighted", 1, 0), r("hand_weighted", 2, 100),
            r("worse", 1, 50), r("worse", 2, 150)]
    pick = leaderboard.shipped_model(recs, "normal")
    row = next(t for t in pick["table"] if t["detector"] == "worse")
    assert row["mean_relative_validation_loss"] == 1.5 and row["n"] == 1, row
    check("15 t quantile past the table; zero reference loss left out of the ratio")


def main() -> int:
    cfg = Config()
    ds = synthetic_dataset(cfg)
    print(f"\nriskmesh.bench checks  (seed {cfg.seed}, config {cfg.fingerprint()})\n")
    test_01_capacity(ds)
    test_02_hand_weighted(ds)
    test_03_04_labels_and_design(ds)
    test_05_constant_refused(ds)
    test_06_reproduce(ds)
    test_07_freeze_before_read(ds)
    test_08_summary()
    test_09_average_precision()
    test_10_shipped_rule()
    test_11_12_refit_and_view(ds)
    test_13_robustness(ds)
    test_14_xgboost_inner_split(ds)
    test_15_t_and_zero_reference()
    print(f"\n{len(PASSED)}/15 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
