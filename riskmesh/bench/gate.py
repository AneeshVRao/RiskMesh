"""CI benchmark gate (roadmap M5): fail when a change worsens the shipped model.

    python -m riskmesh.bench.gate            # check against the committed baseline
    python -m riskmesh.bench.gate --update   # rewrite the baseline (an intended change)

Reruns the detector the registry ships for the small synthetic world at
`normal` capacity on seeds 1-30, through the same protocol as the leaderboard,
and compares with experiments/bench/gate_baseline.json. It fails (exit 1) if

- mean test ring recovery falls below the baseline (by any amount on the same
  library versions, by more than 1.0 point otherwise),
- mean test PR-AUC falls below it (any amount, or more than 0.01),
- the detector is no longer scored on every seed the baseline scored, or
- the shipped detector is not the one the baseline was made for.

The runs are deterministic, so on the same library versions the numbers repeat
exactly; the tolerances only absorb small numeric differences across library
builds. With the same Python and library versions as the baseline the gate
demands an exact repeat. The tolerances live in this file, not the baseline,
and were fixed before the gate was first tried against a worse model.
A change that is meant to move the numbers passes only with `--update` in the
same commit, which puts the new baseline in front of the reviewer.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent
BASELINE = ROOT / "experiments" / "bench" / "gate_baseline.json"
REGISTRY = ROOT / "registry" / "registry.json"
TOLERANCE = {"ring_recovery_points": 1.0, "pr_auc": 0.01}
DATASET, CAPACITY, SEEDS = "synthetic", "normal", list(range(1, 31))


def shipped_detector(registry: Path = REGISTRY) -> str:
    reg = json.loads(Path(registry).read_text(encoding="utf-8"))
    return reg["datasets"][DATASET][CAPACITY]["shipped"]


def evaluate(detector: str, seeds: list[int], frozen_dir: Path | None = None,
             factory: Callable | None = None, dataset: str = DATASET,
             capacity: str = CAPACITY) -> dict[str, Any]:
    """Run one detector through the benchmark protocol and summarise test numbers."""
    from .__main__ import run_grid
    factories = {detector: factory} if factory else None
    with tempfile.TemporaryDirectory() as tmp:
        records = run_grid(dataset, seeds, [detector], [capacity],
                           Path(frozen_dir) if frozen_dir else Path(tmp),
                           log=lambda *_: None, factories=factories)
    ok = [r for r in records if r.get("status") == "ok"]
    from ..tracking import environment
    env = environment()
    return {"environment": {"python": env["python"], "packages": env["packages"]},
            "detector": detector, "dataset": dataset, "capacity": capacity,
            "seeds": [seeds[0], seeds[-1]], "ok_seeds": sorted(r["seed"] for r in ok),
            "ring_recovery_mean": round(statistics.fmean(
                r["test"]["ring_recovery_rate"] for r in ok), 6) if ok else 0.0,
            "pr_auc_mean": round(statistics.fmean(
                r["test"]["pr_auc"] for r in ok), 6) if ok else 0.0}


def _same_libraries(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ea, eb = a.get("environment"), b.get("environment")
    return bool(ea and eb) and ea.get("python") == eb.get("python") \
        and ea.get("packages") == eb.get("packages")


def compare(result: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """Every way the result is worse than the baseline; empty means pass.

    The tolerance lives in this file, never in the baseline, so a change cannot
    loosen the gate by editing the JSON. With the same Python and library
    versions as the baseline the run repeats exactly, so any drop fails; the
    tolerance applies only across library builds.
    """
    fails = []
    if baseline.get("tolerance") not in (None, TOLERANCE):
        fails.append(f"the baseline file sets its own tolerance {baseline['tolerance']}; "
                     f"the gate's tolerance is fixed in gate.py ({TOLERANCE})")
    exact = _same_libraries(result, baseline)
    tol = {"ring_recovery_points": 0.0, "pr_auc": 0.0} if exact else TOLERANCE
    if result["detector"] != baseline["detector"]:
        fails.append(f"the shipped detector is {result['detector']} but the baseline is for "
                     f"{baseline['detector']}; run with --update if that change is intended")
    missing = sorted(set(baseline["ok_seeds"]) - set(result["ok_seeds"]))
    if missing:
        fails.append(f"not scored on seed(s) {missing} that the baseline scored")
    drop = (baseline["ring_recovery_mean"] - result["ring_recovery_mean"]) * 100
    if drop > tol["ring_recovery_points"] + 1e-9:
        fails.append(f"ring recovery {result['ring_recovery_mean'] * 100:.1f}% is {drop:.1f} "
                     f"points below the baseline {baseline['ring_recovery_mean'] * 100:.1f}% "
                     f"(tolerance {tol['ring_recovery_points']}"
                     + (", same libraries so exact" if exact else "") + ")")
    ap_drop = baseline["pr_auc_mean"] - result["pr_auc_mean"]
    if ap_drop > tol["pr_auc"] + 1e-9:
        fails.append(f"PR-AUC {result['pr_auc_mean']:.3f} is {ap_drop:.3f} below the baseline "
                     f"{baseline['pr_auc_mean']:.3f} (tolerance {tol['pr_auc']}"
                     + (", same libraries so exact" if exact else "") + ")")
    return fails


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="riskmesh.bench.gate", description=__doc__.splitlines()[0])
    ap.add_argument("--update", action="store_true", help="rewrite the baseline")
    ap.add_argument("--detector", default=None, help="default: the registry's shipped model")
    ap.add_argument("--baseline", default=str(BASELINE))
    a = ap.parse_args(argv)
    det = a.detector or shipped_detector()
    t0 = time.time()
    result = evaluate(det, SEEDS)
    took = time.time() - t0
    print(f"gate: {det} on {DATASET} seeds {SEEDS[0]}-{SEEDS[-1]}, capacity {CAPACITY}: "
          f"ring recovery {result['ring_recovery_mean'] * 100:.2f}%, "
          f"PR-AUC {result['pr_auc_mean']:.4f}, scored {len(result['ok_seeds'])} seeds "
          f"({took:.0f}s)")
    path = Path(a.baseline)
    if a.update:
        path.write_text(json.dumps({**result, "tolerance": TOLERANCE}, indent=1) + "\n",
                        encoding="utf-8")
        print(f"baseline written: {path}")
        return 0
    baseline = json.loads(path.read_text(encoding="utf-8"))
    fails = compare(result, baseline)
    from ..tracking import safe_log_run as log_run
    log_run("gate", {"detector": det, "seeds": result["seeds"], "baseline": str(path)},
            {"ring_recovery_mean": result["ring_recovery_mean"],
             "pr_auc_mean": result["pr_auc_mean"], "passed": not fails}, [path],
            started=t0)
    if fails:
        print("GATE FAILED:\n  " + "\n  ".join(fails), file=sys.stderr)
        return 1
    print("gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
