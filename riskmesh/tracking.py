"""File-based experiment tracking (roadmap M5). Standard library only.

    python -m riskmesh.tracking [--root out/runs] [--last N]

Every benchmark run writes one folder under out/runs/ (git-ignored) holding
run.json: what ran (params), on which code (git commit, dirty flag), in which
environment (Python and the versions of the numeric packages that are
installed), what it measured (metrics) and what it wrote (artefacts, each with
a SHA-256, so a later reader can tell whether a file was changed since).

MLflow would do the same with a server and a dependency; the roadmap allows
"MLflow or a similar tool", and RiskMesh promises a stdlib-only core, so this
is the similar tool. A run.json is plain JSON and can be imported into MLflow
later if a team wants its UI.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import json
import platform
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
# RISKMESH_RUNS_DIR moves the run folder, e.g. when the package is installed
# somewhere read-only.
RUNS = Path(os.environ.get("RISKMESH_RUNS_DIR") or ROOT / "out" / "runs")
PACKAGES = ("numpy", "scikit-learn", "xgboost", "scipy", "torch")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _git() -> dict[str, Any]:
    def run(*args: str) -> str | None:
        try:
            out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                 timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() if out.returncode == 0 else None
    commit = run("rev-parse", "HEAD")
    status = run("status", "--porcelain", "--untracked-files=no")
    return {"git_commit": commit, "git_dirty": bool(status) if status is not None else None}


def environment() -> dict[str, Any]:
    versions = {}
    for p in PACKAGES:
        try:
            versions[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pass
    return {"python": sys.version.split()[0], "platform": platform.platform(),
            "packages": versions}


def log_run(kind: str, params: dict[str, Any], metrics: dict[str, Any],
            artefacts: list[Path], root: Path = RUNS,
            started: float | None = None) -> Path:
    """Write one run record and return the path of its run.json."""
    now = datetime.now(timezone.utc)
    run_id = f"{now:%Y%m%dT%H%M%SZ}-{kind}-{uuid.uuid4().hex[:6]}"
    folder = Path(root) / run_id
    folder.mkdir(parents=True, exist_ok=False)
    record = {
        "schema": "riskmesh/run@1",
        "id": run_id,
        "kind": kind,
        "started_utc": (datetime.fromtimestamp(started, timezone.utc).isoformat()
                        if started else None),
        "finished_utc": now.isoformat(),
        "duration_s": round(time.time() - started, 3) if started else None,
        **_git(),
        "environment": environment(),
        "params": params,
        "metrics": metrics,
        "artefacts": [{"path": str(p), "sha256": _sha256(Path(p)),
                       "bytes": Path(p).stat().st_size}
                      for p in artefacts if Path(p).is_file()],
    }
    path = folder / "run.json"
    path.write_text(json.dumps(record, indent=1, default=str) + "\n", encoding="utf-8")
    return path


def safe_log_run(*args: Any, **kwargs: Any) -> Path | None:
    """log_run that warns instead of failing, so tracking never loses a finished run."""
    try:
        return log_run(*args, **kwargs)
    except OSError as exc:
        print(f"run record not written ({exc}); set RISKMESH_RUNS_DIR to a writable folder",
              file=sys.stderr)
        return None


def list_runs(root: Path = RUNS) -> list[dict[str, Any]]:
    """Every run under root, oldest first."""
    runs = []
    for p in sorted(Path(root).glob("*/run.json")):
        try:
            runs.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return runs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="riskmesh.tracking", description="List tracked runs.")
    ap.add_argument("--root", default=str(RUNS))
    ap.add_argument("--last", type=int, default=20)
    a = ap.parse_args(argv)
    runs = list_runs(Path(a.root))[-a.last:]
    if not runs:
        print(f"no runs under {a.root}")
        return 0
    for r in runs:
        m = r.get("metrics") or {}
        brief = ", ".join(f"{k}={v}" for k, v in list(m.items())[:4])
        dirty = " (uncommitted changes)" if r.get("git_dirty") else ""
        print(f"{r['id']}  commit {str(r.get('git_commit'))[:8]}{dirty}  {brief}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
