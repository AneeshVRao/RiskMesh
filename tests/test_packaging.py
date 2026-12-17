"""Packaging checks (audit RM-M6, RM-N1). Stdlib only.

  01  requirements.txt installs from PyPI alone: no '+cpu' style local
      version that only resolves from PyTorch's own index.
  02  scikit-learn is declared (xgboost's XGBClassifier needs it).
  03  pyproject.toml exists, declares the same pins as requirements.txt in
      its optional extras, and a python floor.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: the project supports it, tomllib is 3.11+
    tomllib = None

ROOT = Path(__file__).resolve().parent.parent
PASSED: list[str] = []


def check(msg: str) -> None:
    PASSED.append(msg)
    print(f"  ok   {msg}")


def _pins() -> dict[str, str]:
    pins = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, _, version = line.partition("==")
            pins[name.strip().lower()] = version.strip()
    return pins


def test_01_no_local_version_pins() -> None:
    bad = {k: v for k, v in _pins().items() if "+" in v}
    assert not bad, f"pins that PyPI cannot resolve: {bad}"
    check("01 requirements.txt has no local-version pins")


def test_02_scikit_learn_declared() -> None:
    assert "scikit-learn" in _pins(), "scikit-learn missing from requirements.txt"
    check(f"02 scikit-learn declared ({_pins()['scikit-learn']})")


def _project_310(text: str) -> dict:
    """The two pyproject fields test 03 reads, without tomllib (Python 3.10)."""
    floor = re.search(r'^requires-python\s*=\s*"([^"]+)"', text, re.M).group(1)
    block = text.split("[project.optional-dependencies]", 1)[1].split("\n[", 1)[0]
    extras = {m.group(1): re.findall(r'"([^"]+)"', m.group(2))
              for m in re.finditer(r"^([A-Za-z0-9_-]+)\s*=\s*\[(.*?)\]", block, re.M | re.S)}
    return {"requires-python": floor, "optional-dependencies": extras}


def test_03_pyproject_matches_requirements() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project = tomllib.loads(text)["project"] if tomllib else _project_310(text)
    assert project["requires-python"].startswith(">=3.")
    declared = {}
    for extra in project["optional-dependencies"].values():
        for req in extra:
            m = re.match(r"^([A-Za-z0-9_.-]+)==(.+)$", req)
            if m:
                declared[m.group(1).lower()] = m.group(2)
    missing = {k: v for k, v in _pins().items() if declared.get(k) != v}
    assert not missing, f"pyproject extras disagree with requirements.txt: {missing}"
    check(f"03 pyproject.toml extras pin the same {len(declared)} packages")


def main() -> int:
    print("\nRiskMesh packaging checks\n")
    test_01_no_local_version_pins()
    test_02_scikit_learn_declared()
    test_03_pyproject_matches_requirements()
    print(f"\n{len(PASSED)}/{len(PASSED)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
