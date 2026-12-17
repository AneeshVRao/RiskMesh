"""Simulator v2 (roadmap M3): five new ring typologies, a legitimate-burst hard
negative, and an adversarial drift scenario.

Isolation rule. Everything here draws from its OWN `random.Random` streams,
seeded from `cfg.seed` and a prime that no v1 injector uses, and runs after the
v1 population and its traffic are complete. So switching v2 on only ADDS
accounts and transactions: the v1 world stays byte-identical. The one
exception is drift, which by design changes how the v1 rings active in the
test period behave; it too uses its own stream, and is off by default.

The five ring typologies, each "usually, not always", like v1:

- **mule_fanout**: one source card (a stolen or controller card) funds many
  fresh accounts -- a star on one instrument -- which cash out at a small
  merchant pool.
- **mule_fanin**: a chain of card links (member i shares a card with member
  i+1 only), so no single card or device touches the whole ring, and every
  member cashes out at one destination merchant in a tight window.
- **ato**: established accounts (old signups, ordinary history) taken over
  mid-period by one attacker kit: a new shared device and IP, a jump in
  failed payments, a switch to resaleable merchants. `account_newness` does
  not help here.
- **slow**: a device ring that spreads its activity thin -- a low shared-device
  share, no burst, ordinary refund and failure rates. Like every ring here it
  stays inside one period; a ring that straddles a split boundary would break
  the period confinement the split's leakage guarantee rests on.
- **rotation**: members rotate through a pool of three devices and three
  IPs, using two of each, so no device or IP is seen with the whole ring.

The hard negative:

- **festival**: unrelated shoppers on one venue's wifi buy from the same
  merchant inside a two-hour sale window. A shared IP plus a burst at one
  merchant, with nothing wrong.
"""

from __future__ import annotations

import random

from .config import Config

V2_RING_TYPES: tuple[str, ...] = ("mule_fanout", "mule_fanin", "ato", "slow", "rotation")
V2_CLUSTER_TYPES: tuple[str, ...] = ("festival",)

# Dedicated-stream primes, distinct from every prime in generate.py.
_V2_PLAN_PRIME = 2_147_483_647
_V2_EMIT_PRIME = 433_494_437
_DRIFT_PRIME = 39_916_801

RESALE_CATEGORIES = ("gaming", "ecommerce")


def ring_plan(cfg: Config) -> list[str]:
    """Which typology each v2 ring index gets, in fixed blocks (no RNG)."""
    counts = {
        "mule_fanout": cfg.n_rings_mule_fanout,
        "mule_fanin": cfg.n_rings_mule_fanin,
        "ato": cfg.n_rings_ato,
        "slow": cfg.n_rings_slow,
        "rotation": cfg.n_rings_rotation,
    }
    plan: list[str] = []
    for t in V2_RING_TYPES:
        plan.extend([t] * counts[t])
    return plan


def apply_drift(cfg: Config, rings: list) -> None:
    """Weaken the tells of rings active in the test period, in place.

    Strength d in [0, 1]: shared-device and shared-IP shares are multiplied by
    (1 - d/2), a bursting ring stops bursting with probability d, and the
    ring's refund and failure rates move a fraction d of the way back to the
    background rates. Only test-period rings are changed. Note that this is
    a different world, not the same world with a shifted test period: the
    changed rings draw a different number of words from the main random
    stream, so every account emitted after them (including design-period
    rings and clusters) differs too. Compare synthetic-drift with
    synthetic-v2 as two populations over many seeds, not seed by seed.
    """
    d = cfg.drift_strength
    if d <= 0:
        return
    by_ring: dict[str, list] = {}
    for a in rings:
        if a.active_period == "test":
            by_ring.setdefault(a.ring_id, []).append(a)
    for k, ring_id in enumerate(sorted(by_ring)):
        rng = random.Random(cfg.seed * _DRIFT_PRIME + k)
        stop_burst = rng.random() < d
        for a in by_ring[ring_id]:
            _drift_account(cfg, a)
            if stop_burst:
                a.extra["burst"] = 0.0


def _drift_account(cfg: Config, a) -> None:
    """Drift one test-period ring member's current behaviour (see apply_drift).

    Shares are drifted each time they are (re)set; rates only once per account.
    """
    d = cfg.drift_strength
    for key in ("shared_device_share", "shared_ip_share"):
        if key in a.extra:
            a.extra[key] = a.extra[key] * (1 - d / 2)
    if a.extra.get("drift_rates_done"):
        return
    a.extra["drift_rates_done"] = 1.0
    a.refund_rate += d * (cfg.base_refund_rate - a.refund_rate)
    a.failure_rate += d * (cfg.base_failure_rate - a.failure_rate)


def inject_v2(cfg: Config, merchants: list, pop_weights: list[float], by_id: dict,
              nat_ips: list[str], start_idx: int, txns: list) -> list:
    """Build the v2 rings and festival clusters and append their traffic to `txns`.

    Returns the new accounts (ring members first, then festival shoppers), in
    the order their labels should be written.
    """
    from .generate import _add_burst, _emit, _new_account, _period_days

    periods = list(cfg.split_boundaries)
    emit_rng = random.Random(cfg.seed * _V2_EMIT_PRIME)
    resale = [m.merchant_id for m in merchants if m.category in RESALE_CATEGORIES] \
        or [m.merchant_id for m in merchants]
    accounts: list = []
    idx = start_idx

    def new(rng: random.Random, signup_day: int, kind: str):
        nonlocal idx
        acct = _new_account(cfg, rng, idx, merchants, pop_weights,
                            signup_day=signup_day, kind=kind)
        idx += 1
        return acct

    drift = cfg.drift_strength > 0

    def emit(acct, lo: int, hi: int, n: int) -> None:
        if drift and acct.ring_id and acct.active_period == "test":
            _drift_account(cfg, acct)
        _emit(cfg, emit_rng, acct, lo, hi, n, merchants, pop_weights, by_id, nat_ips, txns)

    def burst(members, window: int, participation: float, shared: bool = True) -> None:
        if (drift and members[0].ring_id and members[0].active_period == "test"
                and emit_rng.random() < cfg.drift_strength):
            return
        _add_burst(cfg, emit_rng, members, window, participation, by_id, nat_ips, txns,
                   shared_merchant=shared)

    rings: list = []
    seen: dict[str, int] = {}
    for k, rtype in enumerate(ring_plan(cfg)):
        rng = random.Random(cfg.seed * _V2_PLAN_PRIME + k)
        # Round-robin WITHIN each typology, so every type reaches every split.
        nth = seen[rtype] = seen.get(rtype, -1) + 1
        period = periods[nth % len(periods)]
        day_lo, day_hi = _period_days(cfg, period)
        size = rng.randint(cfg.ring_size_min, cfg.ring_size_max)
        rid = f"ringv2_{k:03d}"

        if rtype == "ato":
            signups = [day_lo - rng.randint(200, 900) for _ in range(size)]
        elif rtype == "slow":
            signups = [day_lo - (rng.randint(30, 400) if rng.random() < 0.5
                                 else rng.randint(1, 20)) for _ in range(size)]
        else:
            signups = [day_lo - rng.randint(1, 20) for _ in range(size)]
        members = [new(rng, s, "ring") for s in signups]
        for a in members:
            a.active_period, a.ring_id, a.ring_type = period, rid, rtype
            a.extra["burst"] = 0.0

        if rtype == "mule_fanout":
            src = f"pi_{rid}_src"
            pool = rng.sample(resale, min(2, len(resale)))
            for a in members:
                a.instruments = [a.instruments[0], src]
                a.merchants = [rng.choice(pool) for _ in a.merchants]
                a.failure_rate = 0.12
            for a in members:
                emit(a, day_lo, day_hi, rng.randint(6, 12))

        elif rtype == "mule_fanin":
            for i in range(len(members) - 1):
                link = f"pi_{rid}_l{i}"
                members[i].instruments.append(link)
                members[i + 1].instruments.append(link)
            dest = rng.choice(resale)
            for a in members:
                a.merchants = [dest] + a.merchants[1:]
                emit(a, day_lo, day_hi, rng.randint(8, 12))
            for a in members:  # the cash-out: everyone to the one merchant
                a.merchants = [dest] * len(a.merchants)
            burst(members, 60, 0.9)

        elif rtype == "ato":
            takeover = day_lo + max(1, (day_hi - day_lo) // 2)
            for a in members:  # ordinary history before the takeover
                emit(a, day_lo, takeover, rng.randint(3, 6))
            for a in members:
                a.shared_device = f"d_{rid}_atk"
                a.extra["shared_device_share"] = 0.85
                a.shared_ip = f"ip_{rid}_atk"
                a.extra["shared_ip_share"] = 0.8
                a.failure_rate = 0.30
                a.merchants = [rng.choice(resale) for _ in a.merchants]
                emit(a, takeover, day_hi, rng.randint(4, 8))

        elif rtype == "slow":
            for a in members:
                a.shared_device = f"d_{rid}"
                a.extra["shared_device_share"] = 0.35
                emit(a, day_lo, day_hi, rng.randint(8, 14))

        elif rtype == "rotation":
            # Three devices and three IPs; each member uses two of each in
            # turn, so no single device or IP is seen with the whole ring.
            devices = [f"d_{rid}_r{j}" for j in range(3)]
            ips = [f"ip_{rid}_r{j}" for j in range(3)]
            for i, a in enumerate(members):
                a.refund_rate = rng.uniform(cfg.ring_refund_rate_min, cfg.ring_refund_rate_max)
                a.failure_rate = cfg.ring_failure_rate
                n = rng.randint(6, 12)
                for chunk in range(2):  # each member uses two pool devices in turn
                    a.shared_device = devices[(i + chunk) % len(devices)]
                    a.extra["shared_device_share"] = 0.7
                    a.shared_ip = ips[(i + 1 + chunk) % len(ips)]
                    a.extra["shared_ip_share"] = 0.6
                    emit(a, day_lo, day_hi, max(1, n // 2))
            if rng.random() < 0.5:
                burst(members, cfg.ring_burst_minutes, cfg.ring_burst_participation)

        rings.extend(members)
    accounts.extend(rings)

    for k in range(cfg.n_clusters_festival):
        rng = random.Random(cfg.seed * _V2_PLAN_PRIME + 100_000 + k)
        period = periods[k % len(periods)]
        day_lo, day_hi = _period_days(cfg, period)
        size = rng.randint(cfg.festival_size_min, cfg.festival_size_max)
        cid = f"festival{k:02d}"
        venue_ip = f"ip_{cid}_venue"
        shop = rng.choice(resale)
        members = [new(rng, day_lo - rng.randint(5, 900), "family") for _ in range(size)]
        for a in members:
            a.active_period, a.cluster_id, a.cluster_type = period, cid, "festival"
            emit(a, day_lo, day_hi, rng.randint(4, 9))
        fest_day = rng.randrange(day_lo, max(day_lo + 1, day_hi - 1))
        for a in members:  # the festival weekend: venue wifi, one merchant
            a.shared_ip = venue_ip
            a.extra["shared_ip_share"] = 0.95
            a.merchants = [shop] * len(a.merchants)
            emit(a, fest_day, min(day_hi, fest_day + 2), rng.randint(2, 4))
        burst(members, 120, 0.9)  # and the sale hour itself
        accounts.extend(members)

    return accounts
