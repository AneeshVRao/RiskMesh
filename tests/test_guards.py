"""RM-L1: protocol guards must hold under `python -O`.

`python -O` strips `assert` statements. The guards that stop test rows from
reaching a threshold or cutoff choice, and the confusion-matrix and
signal-set checks, are part of the benchmark's validity, so they must raise
named errors that survive -O.

Run:  python tests/test_guards.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PASS = 0

PROBE = r"""
import sys
from dataclasses import replace
sys.path.insert(0, ".")
from riskmesh.config import Config
from riskmesh.errors import DesignSplitViolation
from riskmesh.evaluate import Candidate, select_threshold, select_threshold_by_f1
from riskmesh.comparisons import _freeze_cutoff

assert False, "-O is not active"  # stripped under -O; reaching the next line proves it

cfg = Config()
row = Candidate(component_id="c", split="test", score=0.5, signals={},
                raw_signals={}, accounts={"a"}, is_positive=True, ring_id="r",
                has_family=False, cluster_id="", n_txns=1, exposure=1.0)
results = []
for name, call in [
    ("select_threshold", lambda: select_threshold(cfg, [row], {})),
    ("select_threshold_by_f1", lambda: select_threshold_by_f1(cfg, [row])),
    ("_freeze_cutoff", lambda: _freeze_cutoff([row], {"c": 0.5})),
]:
    try:
        call()
        results.append(name + ":passed-through")
    except DesignSplitViolation:
        results.append(name + ":refused")
print(",".join(results))
"""


def check(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  ok   {msg}")


def main() -> None:
    print("RiskMesh guard checks under python -O\n")
    out = subprocess.run([sys.executable, "-O", "-c", PROBE], cwd=ROOT,
                         capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    got = out.stdout.strip().split(",")
    assert got == ["select_threshold:refused", "select_threshold_by_f1:refused",
                   "_freeze_cutoff:refused"], got
    check("01 under -O, a test row is still refused by all three validation-only choices")
    print(f"\n{PASS}/{PASS} checks passed")


if __name__ == "__main__":
    main()
