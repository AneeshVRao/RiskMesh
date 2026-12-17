"""Named simulator scenarios and scale presets (roadmap M3).

Scale multiplies every population count -- accounts, merchants, NAT IPs, the
sharing noise, every ring and cluster count, and the transaction target -- so
densities stay the same and only the number of rings and clusters grows. The
window (30 days, 18/6/6) and every per-value cap stay fixed.

- small: today's world, 1x (about 19k transactions, 60 rings).
- medium: 10x (about 190k transactions, 600 rings).
- large: 100x (about 1.9M transactions). Slow in pure Python; meant for
  one-off runs, not 30-seed sweeps.

Scenarios name a scale plus the v2 switches:

- synthetic: the v1 world at small scale (the shipped benchmark).
- synthetic-v2: v1 plus the five v2 ring typologies and festival bursts.
- synthetic-drift: synthetic-v2 with full adversarial drift at test.

Each takes an optional "-medium" or "-large" suffix.
"""

from __future__ import annotations

from dataclasses import replace

from .config import Config

SCALES: dict[str, int] = {"small": 1, "medium": 10, "large": 100}

_SCALED_COUNTS = (
    "n_accounts", "n_merchants", "n_nat_ips", "target_txns",
    "n_noise_shared_devices", "n_noise_shared_instruments",
    "n_rings_device", "n_rings_ip", "n_rings_instrument", "n_rings_refund",
    "n_rings_hybrid", "n_families", "n_clusters_office", "n_clusters_hostel",
    "n_clusters_retail",
    "n_rings_mule_fanout", "n_rings_mule_fanin", "n_rings_ato", "n_rings_slow",
    "n_rings_rotation", "n_clusters_festival",
)

# Per-typology counts at small scale when v2 is on: four of each new ring
# type (20 rings, a third of the v1 count) and six festival clusters.
V2_COUNTS: dict[str, int] = {
    "n_rings_mule_fanout": 4, "n_rings_mule_fanin": 4, "n_rings_ato": 4,
    "n_rings_slow": 4, "n_rings_rotation": 4, "n_clusters_festival": 6,
}

BASES = ("synthetic", "synthetic-v2", "synthetic-drift")


def scaled(cfg: Config, scale: str) -> Config:
    """`cfg` with every population count multiplied by the scale factor."""
    if scale not in SCALES:
        raise ValueError(f"unknown scale {scale!r}; choose from {sorted(SCALES)}")
    k = SCALES[scale]
    if k == 1:
        return replace(cfg, scale=scale)
    return replace(cfg, scale=scale, **{f: getattr(cfg, f) * k for f in _SCALED_COUNTS})


def names() -> list[str]:
    return [b if s == "small" else f"{b}-{s}" for b in BASES for s in SCALES]


def parse(name: str) -> tuple[str, str]:
    """Split a scenario name into (base, scale)."""
    for s in SCALES:
        if s != "small" and name.endswith(f"-{s}"):
            base, scale = name[: -len(s) - 1], s
            break
    else:
        base, scale = name, "small"
    if base not in BASES:
        raise ValueError(f"unknown scenario {name!r}; choose from {names()}")
    return base, scale


def scenario(name: str, seed: int | None = None) -> Config:
    """The Config for a named scenario, optionally at a given seed."""
    base, scale = parse(name)
    cfg = Config() if seed is None else replace(Config(), seed=seed)
    if base in ("synthetic-v2", "synthetic-drift"):
        cfg = replace(cfg, **V2_COUNTS)
    if base == "synthetic-drift":
        cfg = replace(cfg, drift_strength=1.0)
    return scaled(cfg, scale)
