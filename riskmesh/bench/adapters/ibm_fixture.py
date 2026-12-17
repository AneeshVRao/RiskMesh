"""A small world written in the IBM AML file format (roadmap M2).

It exists so the adapter is exercised end to end without the real files:
tests, CI and `python -m riskmesh.bench --dataset ibm-aml-fixture` all use it.
It is NOT a stand-in for the real data and no result on it says anything
about IBM AML. Shape:

- families of 2-6 accounts that pay each other (ordinary components),
- payroll families: one account fanning out to 5-8 others (a legitimate
  fan-out, so fan-out alone is not a laundering tell),
- a few merchant accounts paid by everyone (hubs the train-window cap removes),
- laundering attempts: FAN-OUT, FAN-IN, CYCLE and SCATTER-GATHER over fresh
  mule accounts, some touching a family account, written to both the
  transactions file (Is Laundering = 1) and the patterns file.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

HEADER = ["Timestamp", "From Bank", "Account", "To Bank", "Account", "Amount Received",
          "Receiving Currency", "Amount Paid", "Payment Currency", "Payment Format",
          "Is Laundering"]
FORMATS = ["ACH", "Cheque", "Credit Card", "Wire", "Cash", "Reinvestment", "Bitcoin"]
CURRENCIES = ["US Dollar", "Euro", "UK Pound", "Yuan"]
START = datetime(2022, 9, 1)


def _acct(rng: random.Random) -> tuple[str, str]:
    return f"{rng.randint(1, 30):03d}", f"{rng.getrandbits(36):09X}"


def _row(ts: datetime, a, b, amount: float, cur: str, fmt: str, label: int,
         cur_out: str | None = None) -> list[str]:
    return [ts.strftime("%Y/%m/%d %H:%M"), a[0], a[1], b[0], b[1], f"{amount:.2f}",
            cur_out or cur, f"{amount:.2f}", cur, fmt, str(label)]


def write_fixture(directory: Path, prefix: str = "FIXTURE", days: int = 15,
                  n_families: int = 260, n_attempts: int = 60, seed: int = 7) -> Path:
    rng = random.Random(seed)
    directory.mkdir(parents=True, exist_ok=True)
    rows: list[list[str]] = []
    patterns: list[tuple[str, list[list[str]]]] = []

    def when(day: float) -> datetime:
        return START + timedelta(days=day, minutes=rng.randint(0, 1439))

    merchants = [_acct(rng) for _ in range(6)]
    families = []
    for f in range(n_families):
        size = rng.randint(2, 6)
        fam = [_acct(rng) for _ in range(size)]
        families.append(fam)
        cur = rng.choice(CURRENCIES[:2])
        payroll = f % 9 == 0
        for _ in range(rng.randint(6, 20)):
            day = rng.uniform(0, days - 0.01)
            if payroll:
                for b in fam[1:]:
                    rows.append(_row(when(int(day)), fam[0], b, rng.uniform(800, 900), cur, "ACH", 0))
                continue
            a, b = rng.sample(fam, 2)
            rows.append(_row(when(day), a, b, rng.lognormvariate(5, 1.2), cur,
                             rng.choice(FORMATS[:4]), 0))
        for _ in range(rng.randint(3, 8)):  # everyone shops at the merchants
            rows.append(_row(when(rng.uniform(0, days - 0.01)), rng.choice(fam),
                             rng.choice(merchants), rng.lognormvariate(4, 1), cur,
                             "Credit Card", 0))

    kinds = ["FAN-OUT", "FAN-IN", "CYCLE", "SCATTER-GATHER"]
    for n in range(n_attempts):
        kind = kinds[n % len(kinds)]
        day = rng.uniform(0, days - 1)
        mules = [_acct(rng) for _ in range(rng.randint(3, 7))]
        if rng.random() < 0.4:
            mules[0] = rng.choice(families)[0]
        cur = rng.choice(CURRENCIES)
        out_cur = rng.choice(CURRENCIES)
        fmt = rng.choice(["ACH", "Wire", "Bitcoin", "Cash"])
        amount = rng.uniform(5000, 20000)
        edges = []
        if kind == "FAN-OUT":
            edges = [(mules[0], m) for m in mules[1:]]
        elif kind == "FAN-IN":
            edges = [(m, mules[0]) for m in mules[1:]]
        elif kind == "CYCLE":
            edges = [(mules[i], mules[(i + 1) % len(mules)]) for i in range(len(mules))]
        else:
            mid = mules[1:-1] or [mules[0]]
            edges = [(mules[0], m) for m in mid] + [(m, mules[-1]) for m in mid]
        attempt = []
        for k, (a, b) in enumerate(edges):
            ts = START + timedelta(days=day, hours=k * rng.uniform(0.5, 6))
            r = _row(ts, a, b, amount * rng.uniform(0.9, 1.0), cur, fmt, 1, out_cur)
            rows.append(r)
            attempt.append(r)
        patterns.append((kind, attempt))

    rows.sort(key=lambda r: r[0])
    trans = directory / f"{prefix}_Trans.csv"
    with open(trans, "w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(HEADER) + "\n")
        for r in rows:
            fh.write(",".join(r) + "\n")
    with open(directory / f"{prefix}_Patterns.txt", "w", encoding="utf-8") as fh:
        for kind, attempt in patterns:
            detail = ":  Max 6 hops" if kind == "CYCLE" else ""
            fh.write(f"BEGIN LAUNDERING ATTEMPT - {kind}{detail}\n")
            for r in attempt:
                fh.write(",".join(r) + "\n")
            fh.write(f"END LAUNDERING ATTEMPT - {kind}\n\n")
    return trans
