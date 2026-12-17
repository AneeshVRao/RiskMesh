"""IBM AML adapter checks (roadmap M2), on files written in the IBM format.
Plain asserts:  python tests/test_ibm_aml.py

  01  parsing: the repeated "Account" header, bank codes with leading zeros,
      USD conversion and the cross-currency flag.
  02  time split: windows are ordered, every component lives in one window,
      and component ids are unique across windows.
  03  hubs are decided on the training window only.
  04  signals lie in [0, 1] and their scaling is fitted on train candidates.
  05  rings and types come from the patterns file; without it, rings are
      the connected groups of laundering transfers.
  06  the protocol runs on the dataset; detectors that need the synthetic
      world report "unavailable" with a reason instead of crashing.
  07  missing files raise MissingData naming the Kaggle dataset and folder.
  08  components above max_component are counted with the laundering they
      hide, and their rings stay in the recovery denominator.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.bench import capacity as cap_mod  # noqa: E402
from riskmesh.bench import detectors as det  # noqa: E402
from riskmesh.bench import protocol  # noqa: E402
from riskmesh.bench.adapters import MissingData, ibm_aml  # noqa: E402
from riskmesh.bench.adapters.ibm_fixture import HEADER, write_fixture  # noqa: E402

PASSED: list[str] = []


def check(name: str) -> None:
    PASSED.append(name)
    print(f"  ok   {name}")


def _write(folder: Path, rows: list[str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "T_Trans.csv"
    p.write_text(",".join(HEADER) + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return p


def test_01_parsing(tmp: Path) -> None:
    p = _write(tmp / "parse", [
        "2022/09/01 00:20,010,8000EBD30,010,8000EBD30,3697.34,US Dollar,3697.34,US Dollar,Reinvestment,0",
        "2022/09/01 00:20,3208,8000F4580,001,8000F5340,0.01,US Dollar,100.00,Euro,Cheque,1",
    ])
    t = ibm_aml.read_transactions(p)
    assert t.accounts == ["10:8000EBD30", "3208:8000F4580", "1:8000F5340"], t.accounts
    assert t.src[0] == t.dst[0], "self-transfer should map both ends to one account"
    assert abs(t.usd[1] - 100.0 * ibm_aml.USD_PER_UNIT["Euro"]) < 1e-9
    assert list(t.cross_cur) == [0, 1] and list(t.cross_bank) == [0, 1]
    assert list(t.label) == [0, 1]
    assert t.ts[1] - t.ts[0] == 0
    check("01 parsing: repeated header, bank codes, USD, cross-currency")


def test_02_to_06(fixture: Path) -> None:
    ds = ibm_aml.load_files("ibm-aml-fixture", 1, fixture, "FIXTURE")
    ids = [c.component_id for c in ds.candidates]
    assert len(ids) == len(set(ids)), "component ids collide across windows"
    t = ibm_aml.read_transactions(fixture / "FIXTURE_Trans.csv")
    first, bounds = ibm_aml._split_days(t, (0.6, 0.2, 0.2))
    assert bounds == sorted(bounds) and len(set(bounds)) == 4, bounds
    prefix = {"train": "tr", "validation": "va", "test": "te"}
    assert all(c.component_id.startswith(prefix[c.split]) for c in ds.candidates)
    assert all(ds.rows(s) for s in ("train", "validation", "test"))
    check("02 time split: ordered windows, one window per component, unique ids")

    # 03: account H has 25 partners, all in the test window -> not a hub.
    rows = []
    for k in range(25):
        rows.append(f"2022/09/09 10:{k:02d},001,HUB,002,P{k:03d},10.00,Euro,10.00,Euro,ACH,0")
    for d in range(1, 9):
        rows.append(f"2022/09/0{d} 09:00,001,A{d},001,B{d},10.00,Euro,10.00,Euro,ACH,0")
        rows.append(f"2022/09/0{d} 10:00,001,B{d},001,C{d},10.00,Euro,10.00,Euro,ACH,{d % 2}")
    rows.sort()
    p = _write(fixture.parent / "late_hub", rows)
    late = ibm_aml.build("late", p, None)
    assert late.meta["hubs"] == 0, late.meta["hubs"]
    assert any(len(c.accounts) == 26 for c in late.rows("test")), "late hub should link in test"
    check("03 hubs are decided on the training window only")

    for c in ds.candidates:
        assert all(0.0 <= v <= 1.0 for v in c.signals.values()), c.signals
    train = ds.rows("train")
    for k in ibm_aml.SIGNALS:
        assert max(c.signals[k] for c in train) == 1.0, k
    check("04 signals in [0, 1], scaling fitted on train candidates")

    types = {ds.ring_types[r] for r in ds.test_rings}
    assert types and types <= {"fan-out", "fan-in", "cycle", "scatter-gather"}, types
    assert "cycle" in set(ds.ring_types.values())  # "CYCLE:  Max 6 hops" -> "cycle"
    assert all(c.ring_id for c in ds.candidates if c.is_positive and c.split == "test")
    bare = ibm_aml.build("bare", fixture / "FIXTURE_Trans.csv", None)
    assert set(bare.ring_types.values()) == {"unlabelled"} and bare.test_rings
    check("05 rings and types from the patterns file, derived rings without it")

    normal = cap_mod.CAPACITIES["normal"]
    results = {name: protocol.run(ds, factory(), normal)
               for name, factory in det.registry().items()}
    assert results["hand_weighted"]["status"] == "ok", results["hand_weighted"]
    assert results["transaction_level"]["status"] == "ok"
    assert results["single:device_sharing"]["status"] == "unavailable"
    assert "device_sharing" in results["single:device_sharing"]["refused_reason"]
    if det.GraphSAGE.available():
        assert results["graphsage"]["status"] == "unavailable"
    for name, r in results.items():
        assert r["status"] in ("ok", "refused", "unavailable"), (name, r)
    xgb = results["xgboost"]
    if det.XGBoost.available():
        assert xgb["status"] == "ok", xgb
    check("06 protocol runs; synthetic-only detectors report unavailable with a reason")


def test_07_missing(tmp: Path) -> None:
    try:
        ibm_aml.load("ibm-aml-hi-small", 1, tmp / "nowhere")
    except MissingData as exc:
        msg = str(exc)
        assert "HI-Small_Trans.csv" in msg and "ealtman2019" in msg and "nowhere" in msg, msg
    else:
        raise AssertionError("missing files should raise MissingData")
    check("07 missing files name the Kaggle dataset and the folder")


def test_08_dropped(fixture: Path) -> None:
    params = replace(ibm_aml.Params(), max_component=3)
    ds = ibm_aml.build("small", fixture / "FIXTURE_Trans.csv",
                       fixture / "FIXTURE_Patterns.txt", params)
    dropped = ds.meta["dropped_large"]
    assert sum(d["components"] for d in dropped.values()) > 0, dropped
    assert sum(d["laundering_txns"] for d in dropped.values()) > 0, dropped
    assert all(len(c.accounts) <= 3 for c in ds.candidates)
    full = ibm_aml.build("full", fixture / "FIXTURE_Trans.csv", fixture / "FIXTURE_Patterns.txt")
    assert set(ds.test_rings) == set(full.test_rings), "dropping components must not drop rings"
    check("08 oversized components counted with their laundering; rings kept")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="riskmesh_ibm_"))
    try:
        fixture = tmp / "fixture"
        write_fixture(fixture)
        print("\nIBM AML adapter checks\n")
        test_01_parsing(tmp)
        test_02_to_06(fixture)
        test_07_missing(tmp)
        test_08_dropped(fixture)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(PASSED)}/8 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
