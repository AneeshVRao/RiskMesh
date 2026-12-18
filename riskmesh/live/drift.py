"""Drift panel: inputs against the training days, and outcomes as they land.

**Input drift.** Population stability index (PSI) per signal on ten
equal-width bins over [0, 1] (every signal is normalised to that range by
`score.py`). The reference is the components each training day touched,
scored as they stood at the end of that day (RM-M1: training window only).

The common fixed line (PSI > 0.25) flagged every test day in the plain world
as well as the drift world (first M6 run): with about a hundred components a
day, day-to-day noise and the mix of rings active on a given day already pass
it. So each signal's line is calibrated on the training days themselves: the
largest PSI any single training day shows against the other training days
(leave one day out). A test day is flagged when a signal goes past its own
line. Days, and training days, with fewer than `MIN_SAMPLE` scored
components get no PSI.

**Outcome drift.** The analyst's decisions arrive as delayed labels; the panel
reports each day's confirm rate among reviews. The drift world's change is
adversarial (test-period rings mimic background, `typologies.apply_drift`),
which is built to leave inputs looking normal; the confirm rate is where it
shows (see docs/findings/M6-findings.md).
"""

from __future__ import annotations

import math
from typing import Any

PSI_ALERT = 0.25          # fallback line when too few training days to calibrate
MIN_SAMPLE = 30
MIN_REFERENCE_DAYS = 3
_EPS = 1e-4


def _hist(xs: list[float], bins: int) -> list[float]:
    counts = [0] * bins
    for x in xs:
        i = min(bins - 1, max(0, int(x * bins)))
        counts[i] += 1
    n = max(1, len(xs))
    return [max(c / n, _EPS) for c in counts]


def psi(reference: list[float], current: list[float], bins: int = 10) -> float:
    """Population stability index of `current` against `reference`."""
    r, c = _hist(reference, bins), _hist(current, bins)
    return sum((ci - ri) * math.log(ci / ri) for ri, ci in zip(r, c))


class DriftMonitor:
    def __init__(self, reference_days: list[dict[str, list[float]]]) -> None:
        days = [d for d in reference_days
                if d and min(len(v) for v in d.values()) >= MIN_SAMPLE]
        names = sorted({k for d in reference_days for k in d})
        self.reference = {k: [x for d in reference_days for x in d.get(k, [])] for k in names}
        self.lines: dict[str, float] = {}
        for k in names:
            if len(days) < MIN_REFERENCE_DAYS:
                self.lines[k] = PSI_ALERT
                continue
            loo = []
            for i, d in enumerate(days):
                rest = [x for j, o in enumerate(days) if j != i for x in o.get(k, [])]
                loo.append(psi(rest, d.get(k, [])))
            self.lines[k] = round(max(loo), 4)
        self.reference_days = len(days)
        self._days: list[dict[str, Any]] = []

    def observe(self, day: int, signals: list[dict[str, float]],
                reviews: int = 0, confirmed: int = 0) -> None:
        row: dict[str, Any] = {"day": day, "n": len(signals), "psi": {}, "over": [],
                               "alert": False, "reviews": reviews,
                               "confirm_rate": round(confirmed / reviews, 4) if reviews else None}
        if len(signals) >= MIN_SAMPLE:
            for name, ref in sorted(self.reference.items()):
                cur = [s[name] for s in signals if name in s]
                row["psi"][name] = round(psi(ref, cur), 4)
            row["over"] = [k for k, v in row["psi"].items() if v > self.lines.get(k, PSI_ALERT)]
            row["alert"] = bool(row["over"])
        self._days.append(row)

    def daily(self) -> list[dict[str, Any]]:
        return list(self._days)

    def summary(self) -> dict[str, Any]:
        flagged = [d["day"] for d in self._days if d["alert"]]
        worst = max(((v / max(self.lines.get(k, PSI_ALERT), _EPS), v, k, d["day"])
                     for d in self._days for k, v in d["psi"].items()), default=None)
        rates = [d["confirm_rate"] for d in self._days if d["confirm_rate"] is not None]
        return {"lines": self.lines, "reference_days": self.reference_days,
                "min_sample": MIN_SAMPLE, "days_flagged": flagged,
                "worst": None if worst is None else
                {"psi": worst[1], "signal": worst[2], "day": worst[3],
                 "times_line": round(worst[0], 2)},
                "confirm_rate_mean": round(sum(rates) / len(rates), 4) if rates else None,
                "daily": self.daily()}
