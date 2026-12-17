"""Real-data adapters for RiskMesh-Bench (roadmap M2, M4).

Each adapter turns a public dataset into a `BenchDataset` with the same split
discipline as the synthetic world: time-ordered train / validation / test
windows, every fitted choice (hub caps, signal scaling, costs) made on design
data only, and the test window read once by the protocol.

Data is never downloaded here. The files live in `data/<adapter>/` (or the
directory named by RISKMESH_DATA_DIR) and `MissingData` says what to fetch.
"""

from __future__ import annotations

import os
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
# In a source checkout, data/ and out/ sit at the repo root; once installed as
# a package, they are relative to the working directory.
ROOT = _REPO if (_REPO / "pyproject.toml").exists() else Path.cwd()


class MissingData(FileNotFoundError):
    """The dataset's files are not on disk. The message says where to get them."""


def data_dir(adapter: str, override: str | Path | None = None) -> Path:
    if override is not None:
        return Path(override)
    base = os.environ.get("RISKMESH_DATA_DIR")
    return (Path(base) if base else ROOT / "data") / adapter


def names() -> list[str]:
    from .ibm_aml import DATASETS as IBM
    return sorted(IBM) + [FIXTURE, ELLIPTIC2, ELLIPTIC2_FIXTURE]


FIXTURE = "ibm-aml-fixture"
ELLIPTIC2 = "elliptic2"
ELLIPTIC2_FIXTURE = "elliptic2-fixture"


def load(name: str, seed: int, data_path: str | Path | None = None):
    """Build (or reuse) the named dataset; `seed` only seeds detector randomness.

    `data_path` is the adapter's own folder (e.g. the one holding
    HI-Small_Trans.csv); default data/<adapter>/ or $RISKMESH_DATA_DIR/<adapter>/.
    """
    from . import ibm_aml
    if name == FIXTURE:
        from .ibm_fixture import write_fixture
        folder = ROOT / "out" / "fixtures" / "ibm_aml"
        if not (folder / "FIXTURE_Trans.csv").exists():
            write_fixture(folder)
        return ibm_aml.load_files(name, seed, folder, "FIXTURE")
    if name in (ELLIPTIC2, ELLIPTIC2_FIXTURE):
        from . import elliptic2
        if name == ELLIPTIC2_FIXTURE:
            from .elliptic2_fixture import write_fixture
            folder = ROOT / "out" / "fixtures" / "elliptic2"
            if not (folder / "connected_components.csv").exists():
                write_fixture(folder)
            return elliptic2.load(name, seed, folder)
        return elliptic2.load(name, seed, data_dir("elliptic2", data_path))
    if name in ibm_aml.DATASETS:
        return ibm_aml.load(name, seed, data_dir("ibm_aml", data_path))
    raise ValueError(f"unknown dataset {name!r}; known: synthetic, {', '.join(names())}")
