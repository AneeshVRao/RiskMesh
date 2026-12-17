"""MLOps layer checks (roadmap M5): run tracker, registry, cards, benchmark gate.

Run directly (`python tests/test_mlops.py`) or under pytest. Checks 01-05 are
stdlib only; 06 needs numpy and scikit-learn (it runs the real gate).
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PASSED: list[str] = []
SKIPPED: list[str] = []


def _ok(name: str) -> None:
    PASSED.append(name)
    print(f"[ok] {name}")


def _rec(seed, det, cap, loss, status="ok", rr=0.5, ap=0.8, complexity=1):
    return {"dataset": "toy", "seed": seed, "detector": det, "capacity": cap,
            "status": status, "admitted": status == "ok", "complexity": complexity,
            "config_fingerprint": f"fp{seed}",
            "validation": {"expected_loss": loss},
            "test": None if status != "ok" else {
                "ring_recovery_rate": rr, "pr_auc": ap, "n_components": 50,
                "rings_in_test": 4, "tp": 3, "fn": 1, "fp": 2, "tn": 44,
                "per_ring_type": {"device": {"rings": 2, "recovered": 1},
                                  "ip": {"rings": 2, "recovered": 2}}}}


def _toy_bench(root: Path) -> Path:
    """A bench folder with one dataset where the lowest-loss detector was refused once."""
    from riskmesh.bench import leaderboard
    records = []
    for s in (1, 2):
        records += [_rec(s, "hand_weighted", "normal", 100.0, rr=0.5, complexity=2),
                    _rec(s, "good", "normal", 80.0, rr=0.6, complexity=4),
                    _rec(s, "worse", "normal", 120.0, rr=0.4, complexity=1)]
    records.append(_rec(1, "cheat", "normal", 1.0, rr=1.0, complexity=1))
    records.append(_rec(2, "cheat", "normal", 1.0, status="refused", complexity=1))
    d = root / "toy"
    d.mkdir(parents=True)
    meta = {"dataset": "toy", "seeds": [1, 2], "capacities": ["normal"],
            "base_config_fingerprint": "toyfp"}
    (d / "results.json").write_text(json.dumps({**meta, "records": records}))
    shipped = {"normal": leaderboard.shipped_model(records, "normal")}
    (d / "leaderboard.json").write_text(json.dumps({**meta, "shipped": shipped}))
    return root


def test_01_tracker_round_trip() -> None:
    from riskmesh.tracking import list_runs, log_run
    with tempfile.TemporaryDirectory() as t:
        art = Path(t) / "a.txt"
        art.write_text("hello")
        path = log_run("bench", {"dataset": "toy", "seeds": [1, 2]}, {"f1": 0.5}, [art],
                       root=Path(t) / "runs")
        run = json.loads(path.read_text())
        assert run["kind"] == "bench" and run["params"]["dataset"] == "toy"
        assert run["artefacts"][0]["sha256"].startswith("2cf24dba"), run["artefacts"]
        assert "python" in run["environment"] and "git_commit" in run
        runs = list_runs(Path(t) / "runs")
        assert [r["id"] for r in runs] == [run["id"]]
    _ok("01 tracker writes a run record with artefact hashes and lists it")


def test_02_registry_promotion_is_the_gate() -> None:
    from riskmesh.registry import build
    with tempfile.TemporaryDirectory() as t:
        reg = build(_toy_bench(Path(t)))
        entry = reg["datasets"]["toy"]["normal"]
        stages = {c["detector"]: c["stage"] for c in entry["candidates"]}
        assert entry["shipped"] == "good", entry
        assert stages == {"good": "shipped", "hand_weighted": "candidate",
                          "worse": "candidate", "cheat": "refused"}, stages
        cheat = next(c for c in entry["candidates"] if c["detector"] == "cheat")
        assert cheat["scored_seeds"] == 1 and cheat["seeds"] == 2, cheat
        assert "every" in cheat["reason"], cheat
        good = next(c for c in entry["candidates"] if c["detector"] == "good")
        assert abs(good["mean_relative_validation_loss"] - 0.8) < 1e-9, good
        assert "lowest" in good["reason"], good
    _ok("02 registry: refused-once detector is never promoted; shipped matches the ship rule")


def test_03_registry_check_detects_stale() -> None:
    from riskmesh import registry
    with tempfile.TemporaryDirectory() as t:
        bench = _toy_bench(Path(t) / "bench")
        out = Path(t) / "registry"
        assert registry.main(["--bench", str(bench), "--out", str(out)]) == 0
        assert registry.main(["--bench", str(bench), "--out", str(out), "--check"]) == 0
        cards = Path(t) / "cards"
        args = ["--bench", str(bench), "--out", str(out), "--cards", str(cards)]
        assert registry.main(args) == 0 and registry.main(args + ["--check"]) == 0
        orphan = cards / "models" / "retired.md"
        orphan.write_text("old card")
        assert registry.main(args + ["--check"]) == 1, "an orphaned card must count as stale"
        orphan.unlink()
        r = json.loads((bench / "toy" / "results.json").read_text())
        for rec in r["records"]:
            if rec["detector"] == "good" and rec["seed"] == 1:
                rec["validation"]["expected_loss"] = 90.0
        (bench / "toy" / "results.json").write_text(json.dumps(r))
        assert registry.main(args + ["--check"]) == 1, "changed results must count as stale"
        p = bench / "toy" / "leaderboard.json"
        lb = json.loads(p.read_text())
        lb["shipped"]["normal"]["detector"] = "worse"
        p.write_text(json.dumps(lb))
        try:
            registry.build(bench)
        except ValueError as exc:
            assert "worse" in str(exc), exc
        else:
            raise AssertionError("a hand-edited ship verdict must be refused")
    _ok("03 registry --check catches stale files and orphan cards; a forged verdict is refused")


def test_04_cards() -> None:
    from riskmesh.registry import build, write_cards
    with tempfile.TemporaryDirectory() as t:
        reg = build(_toy_bench(Path(t) / "bench"))
        paths = write_cards(reg, Path(t) / "cards")
        names = sorted(p.relative_to(Path(t) / "cards").as_posix() for p in paths)
        assert names == ["data/toy.md", "models/good.md"], names
        data = (Path(t) / "cards" / "data" / "toy.md").read_text()
        assert "toyfp" in data and "seeds 1-2" in data and "device" in data, data
        model = (Path(t) / "cards" / "models" / "good.md").read_text()
        assert "toy" in model and "normal" in model and "shipped" in model, model
    _ok("04 data and model cards come from the frozen records")


def test_05_gate_compare() -> None:
    from riskmesh.bench.gate import compare
    from riskmesh.bench.gate import TOLERANCE
    base = {"detector": "edge_sgc", "dataset": "synthetic", "capacity": "normal",
            "ok_seeds": [1, 2, 3], "ring_recovery_mean": 0.70, "pr_auc_mean": 0.98,
            "tolerance": dict(TOLERANCE)}
    same = {**base}
    assert compare(same, base) == []
    slightly = {**base, "ring_recovery_mean": 0.695, "pr_auc_mean": 0.975}
    assert compare(slightly, base) == []
    worse = {**base, "ring_recovery_mean": 0.68}
    assert any("ring recovery" in f for f in compare(worse, base))
    blunt = {**base, "pr_auc_mean": 0.96}
    assert any("PR-AUC" in f for f in compare(blunt, base))
    refused = {**base, "ok_seeds": [1, 2]}
    assert any("seed" in f for f in compare(refused, base))
    renamed = {**base, "detector": "xgboost"}
    assert any("baseline" in f for f in compare(renamed, base))
    loose = {**base, "tolerance": {"ring_recovery_points": 50.0, "pr_auc": 1.0}}
    assert any("tolerance" in f for f in compare(worse, loose)), "baseline may not set tolerance"
    env = {"python": "3.13.0", "packages": {"numpy": "2.4.5"}}
    exact_base = {**base, "environment": env}
    tiny = {**slightly, "environment": env}
    assert compare(tiny, exact_base), "same libraries: any drop is a regression"
    assert compare({**base, "environment": env}, exact_base) == []
    other = {**slightly, "environment": {"python": "3.12.0", "packages": {"numpy": "2.4.5"}}}
    assert compare(other, exact_base) == [], "other library builds get the tolerance"
    _ok("05 gate compare: exact on the same libraries, fixed tolerance otherwise; "
        "refused seeds, a changed detector and an edited tolerance fail")


def test_06_gate_catches_a_worse_model() -> None:
    import importlib.util
    if not all(importlib.util.find_spec(m) for m in ("numpy", "scipy", "sklearn")):
        SKIPPED.append("06")
        print("[skip] 06 needs numpy, scipy and scikit-learn (the Tier 0 job has none)")
        return
    from riskmesh.bench.detectors import EdgeSGC
    from riskmesh.bench.gate import compare, evaluate
    seeds = [1, 2, 3, 4, 5, 6]
    with tempfile.TemporaryDirectory() as t:
        good = evaluate("edge_sgc", seeds, frozen_dir=Path(t))
        assert compare(evaluate("edge_sgc", seeds, frozen_dir=Path(t)), good) == []

        def worse():  # a deliberate regression: no edge types, no propagation
            d = EdgeSGC(typed=False, hops=0)
            d.name = "edge_sgc"
            return d
        bad = evaluate("edge_sgc", seeds, frozen_dir=Path(t), factory=worse)
        fails = compare(bad, good)
        assert fails, (bad, good)
        print("     worse model:", "; ".join(fails))
    _ok("06 gate passes the shipped model and fails a deliberately worse one")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"{len(PASSED)}/{len(tests)} passed" + (f", {len(SKIPPED)} skipped" if SKIPPED else ""))
    return 0 if len(PASSED) + len(SKIPPED) == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
