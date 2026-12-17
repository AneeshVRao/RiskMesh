"""Seed-level summaries and ranking metrics. Standard library only."""

from __future__ import annotations

import math
import statistics

# Two-sided 95% Student-t critical values, df 1..30. Beyond 30 the normal
# value is close enough for a benchmark table (1.96 vs 2.04 at df 30).
_T95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
        2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
        2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


def t95(df: int) -> float:
    if df < 1:
        return float("nan")
    if df <= len(_T95):
        return _T95[df - 1]
    # Cornish-Fisher expansion of the t quantile around z; within 0.001 of the
    # exact value from df 30 up (df 40 -> 2.021, df 100 -> 1.984).
    z = 1.959964
    return z + (z ** 3 + z) / (4 * df) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2)


def summary(values: list[float]) -> dict[str, float | int | None]:
    """Mean, sample sd and a 95% t-interval for the mean over seeds."""
    vals = [float(v) for v in values if v is not None]
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "ci95_low": None,
                "ci95_high": None, "min": None, "max": None}
    mean = statistics.fmean(vals)
    sd = statistics.stdev(vals) if n > 1 else 0.0
    half = t95(n - 1) * sd / math.sqrt(n) if n > 1 else 0.0
    return {"n": n, "mean": round(mean, 6), "sd": round(sd, 6),
            "ci95_low": round(mean - half, 6), "ci95_high": round(mean + half, 6),
            "min": round(min(vals), 6), "max": round(max(vals), 6)}


def average_precision(scores: list[float], actual: list[bool]) -> float:
    """PR-AUC as step-wise average precision (the scikit-learn definition).

    Tied scores form one block: every row in the block is flagged at once,
    so a tie can't be ordered in a detector's favour.
    """
    n_pos = sum(1 for a in actual if a)
    if n_pos == 0:
        return 0.0
    pairs = sorted(zip(scores, actual), key=lambda p: -p[0])
    ap, tp, fp, i = 0.0, 0, 0, 0
    prev_recall = 0.0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        block = pairs[i:j]
        tp += sum(1 for _, a in block if a)
        fp += sum(1 for _, a in block if not a)
        recall = tp / n_pos
        precision = tp / (tp + fp)
        ap += (recall - prev_recall) * precision
        prev_recall = recall
        i = j
    return round(ap, 6)


def wins(ours: list[float], theirs: list[float]) -> dict[str, int]:
    out = {"wins": 0, "losses": 0, "ties": 0}
    for a, b in zip(ours, theirs):
        if a is None or b is None:  # e.g. a seed with no rings in test
            continue
        out["wins" if a > b else "losses" if b > a else "ties"] += 1
    return out
