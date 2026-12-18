"""Every knob in the RiskMesh Tier 0 benchmark, in one frozen dataclass.

Nothing else in the package reads a module-level constant. Everything takes a
`Config`, which is what makes a parameter sweep possible later without a
refactor, and what makes `fingerprint()` a complete description of a run.

Reproducibility note: CPython guarantees only that `Random.random()` reproduces
the same sequence across versions for a given seed. Higher-level helpers
(`shuffle`, `sample`, `gauss`, ...) may change between versions. The generator
uses them anyway because they are far clearer, so determinism here is scoped to
*one interpreter version* — which is why the integrity report records
`sys.version` alongside the seed. Two runs on the same Python are byte-identical;
that is the claim the tests make and the only one we make.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field

# The eight deterministic signals, in report order.
#
# `temporal_burst` carries ZERO weight as of Task 6's re-freeze (see
# `_default_weights()` below and `deferred_decisions.md` D1, now closed): it
# separates rings from each of the four hard-negative cluster types
# individually but not well enough against all four combined for a single
# weight to earn its keep -- `E_drop_temporal` beat the prior incumbent
# outright on validation expected loss and was folded back in. The signals
# that DO discriminate ring from family on the current benchmark (train+
# validation, ring vs family-only, normalised means from `out/components.csv`)
# are account_newness (+0.6625), failure_refund_rate (+0.2654),
# instrument_pool_concentration (+0.1150). `device_sharing`, despite carrying
# the largest weight (0.3929), is ring-vs-family NEGATIVE (-0.1686) on the
# current five-ring-type data -- it is only positive against ALL negatives
# (+0.0468), because most ring types besides `device`/`hybrid` never touch a
# shared device at all while every family does. See docs/reference/buildathon-v1.md "The scorer" for
# the full reading; this is exactly the ring-vs-family-vs-ring-vs-all-negatives
# trap RISK-002/RISK-003 already named, now observed on the top weight.
SIGNALS: tuple[str, ...] = (
    "device_sharing",
    "temporal_burst",
    "instrument_sharing",
    "instrument_pool_concentration",
    "failure_refund_rate",
    "ip_sharing",
    "account_newness",
    "merchant_concentration",
)


def _default_weights() -> dict[str, float]:
    """Tier 0 weights -- Task 6 re-freeze: E_drop_temporal, not A_baseline.

    `ip_sharing` carries 0.00. This was set under Tier 0, when the generator
    placed no ring information in the IP dimension at all: max-accounts-on-
    one-non-common-IP was exactly 1.00 for every ring component AND every
    background component, while family clusters averaged 4.94. At its old
    +0.10 it subtracted 0.0378 from a total positive-vs-negative score
    separation of 0.2009 -- degrading the scorer by ~19%. Task 3 added the
    shared-IP ring type this comment was written anticipating, but Task 6's
    weight search (below) still finds no reason to weight it above zero. See
    bugs.md RISK-001.

    `instrument_sharing` and `merchant_concentration` carry 0.00, as of Phase
    11 (`D_drop_flagged`, RISK-004/RISK-002) -- unchanged by Task 6, which
    reproduces the identical A_baseline/D_drop_flagged tie (pbmn 0.7708,
    hard-neg 69, expected loss 57,601.30 on validation) that Phase 11 already
    resolved this way.

    `temporal_burst` ALSO carries 0.00, as of Task 6. `weight_search_protocol.md`'s
    re-run against the Tasks 3-5 benchmark (five ring types, four hard-negative
    cluster types, fingerprint `28e054e8fa8436e9`) found `E_drop_temporal` --
    which zeros exactly this signal -- beating the then-incumbent `A_baseline`
    outright on validation expected loss (43,331.85 vs 57,601.30, a candidate
    that clears the gate with pbmn 0.6458 against the 0.45 bound and 52 hard
    negatives against the 4 minimum) and holding the same winner across the
    full FN_ABSORBED_FRACTION x FP_FRICTION_RATE sensitivity grid. Four
    structurally different hard-negative cluster types now exist (family,
    office, hostel, retail) where Tier 0 had one; `temporal_burst` separates
    rings from each individually (0.9057 hostel/office/retail, 0.7059 family)
    but only 0.5783 against all four combined, a genuine mixture effect this
    signal cannot resolve with a single weight. Per the protocol's own
    "the one subtlety" clause, `A_baseline` IS whatever this function returns,
    so the winner is folded back in here rather than left as a frozen record
    the pipeline does not actually use. Re-running the full search against
    THIS weight vector as the new `A_baseline` reproduces it as the winner
    -- fixed point reached in one extra iteration, the same shape Phase 11
    needed -- see `weight_search_protocol.md` Section 8.

    RM-H2 (audit remediation): the four remaining signals now carry EQUAL
    weight (0.25 each). The old combined gate refused any candidate whose
    classes separated "too well", which is what kept `B_equal` out. With the
    dataset-difficulty check split from model admission (costmodel.py),
    `B_equal` wins on validation expected loss (53,845.80 vs 68,115.25 for the
    old 0.22/0.12/0.12/0.10 vector) in every cell of the FN_ABSORBED_FRACTION
    x FP_FRICTION_RATE grid. Per the same "the one subtlety" clause above it
    is folded in here; re-running the search with this vector as A_baseline
    reproduces it as the winner (A_baseline and B_equal tie, and the tiebreak
    keeps the incumbent).
    """
    active = {
        "device_sharing": 0.25,
        "instrument_pool_concentration": 0.25,
        "failure_refund_rate": 0.25,
        "account_newness": 0.25,
    }
    total = sum(active.values())
    weights = {name: value / total for name, value in active.items()}
    weights["temporal_burst"] = 0.0
    weights["ip_sharing"] = 0.0
    weights["instrument_sharing"] = 0.0
    weights["merchant_concentration"] = 0.0
    return weights


@dataclass(frozen=True)
class Config:
    """Generator, graph, scorer and benchmark parameters for one run."""

    # --- reproducibility -------------------------------------------------
    seed: int = 20260824

    # --- population ------------------------------------------------------
    # Task 3 (controller ruling): raised ~2.5x alongside the four new ring
    # types, so the design-split positive count has finer pbmn granularity to
    # tune with -- see task-3-report.md for the measured before/after.
    n_accounts: int = 1300  # background population; ring/family accounts are extra
    n_merchants: int = 40
    n_nat_ips: int = 20
    target_txns: int = 19300
    # NAT reuse is emergent from p_nat_ip rather than a fixed per-IP account
    # count. What has to hold is that every NAT IP lands far above max_ip_degree
    # so hygiene actually caps it -- that is the property the tests check.
    nat_common_infra_margin: float = 3.0

    # Background accounts transact in a contiguous spell, not uniformly across
    # the whole window. Without this every background component's median
    # timestamp lands mid-window (i.e. in train) and the test split ends up with
    # no unlabelled negatives at all -- see B1 in bugs.md.
    bg_active_days_min: int = 4
    bg_active_days_max: int = 20

    # Unlabelled background sharing. Without this, "two accounts share a device"
    # separates the classes perfectly and the whole benchmark is worthless.
    # Scaled with n_accounts so the noise-to-population ratio holds.
    n_noise_shared_devices: int = 175
    n_noise_shared_instruments: int = 50

    # --- normal behaviour mix (must each sum to 1.0 where they partition) --
    p_home_device: float = 0.90
    p_home_ip: float = 0.70
    p_nat_ip: float = 0.25
    p_sticky_merchant: float = 0.80
    base_refund_rate: float = 0.02
    base_failure_rate: float = 0.04

    # --- time window -----------------------------------------------------
    days: int = 30
    train_days: int = 18
    val_days: int = 6
    test_days: int = 6

    # --- ring injector: five mechanisms (Tier 0 device + Tier 1's four) ---
    # Each mechanism gets its own count so the type MIX can be tuned
    # independently of the total. 12 each x 5 types = 60 total, up from Tier
    # 0's 24 (all device) -- scaled with the population raise so train+val has
    # enough design positives for pbmn to move in fine steps. See `n_rings`
    # below for the total, and task-3-report.md for why 12 each.
    n_rings_device: int = 12
    n_rings_ip: int = 12
    n_rings_instrument: int = 12
    n_rings_refund: int = 12
    n_rings_hybrid: int = 12
    ring_size_min: int = 4
    ring_size_max: int = 9
    # How many of a ring's members share one instrument, as a fraction of ring
    # size. 0.0 keeps the original behaviour -- a flat 2-3 sharers however large
    # the ring is -- which is RISK-004: a 9-member household's shared card
    # reaches all 9, a 9-member ring's reaches 3, so the household scores higher
    # on instrument_sharing than the ring does. Experiment E4 sets 0.5.
    # Deliberately bounded well below 1.0: a real mule ring would concentrate
    # harder than any household, but a ring that always shares one card across
    # every member is separable by a single rule.
    ring_instrument_share: float = 0.0
    # --- hybrid pool-funded rings (Phase 10) ------------------------------
    # A fraction of the existing shared-device rings additionally fund every
    # member through a small pool of instruments (replacing personal cards
    # entirely) instead of the flat 2-3-sharer partial overlap, AND draw signup
    # age from a much wider range. This is RISK-004's rejected experiment E6,
    # reused as a real second ring mechanism instead of an inert toggle: E6 was
    # rejected only for over-separating a benchmark whose only positive class
    # was the device ring; applied to a fraction of rings alongside the rest
    # left untouched (currently a majority hybrid, minority untouched -- see
    # the value below), it should not have that failure mode. See bugs.md
    # RISK-004 "closed... A future funding-network ring type should restart
    # from experiment_e6.json".
    #
    # The wide signup range is what breaks the account-age confound recorded
    # in docs/reference/buildathon-v1.md finding #1: a hybrid ring's members are a mix of fresh
    # mules and older compromised/synthetic accounts, so "account age <= 30
    # days" stops being a perfect ring classifier.
    # 0.4 (the initial candidate) failed the Tier-1 difficulty gate on
    # train+validation. Tuned up against the panel per the project's "tune
    # config, don't add realism" discipline -- 0.7 clears both Tier-1 gates
    # with margin, without approaching 1.0, where the panel starts to FAIL
    # outright (E6's over-separation failure mode). The exact margin moves
    # with every regeneration; read it from `weight_search_protocol.md`'s
    # gate declaration or the current `out/integrity_report.json`'s
    # non-triviality panel rather than trusting a number quoted here.
    p_ring_instrument_funded: float = 0.7  # fraction of rings that are hybrid
    ring_hybrid_signup_min_days: int = 5
    ring_hybrid_signup_max_days: int = 400
    ring_shared_device_share: float = 0.68  # not 1.0 -- members keep own traffic
    ring_burst_minutes: int = 30
    ring_failure_rate: float = 0.15
    # Overlap knobs. These exist so the benchmark can be tuned back inside its
    # non-triviality bounds by changing a number, never by adding new realism --
    # see the Tier 0 time cap in implementation_plan.md.
    ring_burst_participation: float = 0.75  # not every member joins the burst
    p_ring_no_burst: float = 0.30           # some rings never burst at all
    ring_refund_rate_min: float = 0.01      # per-ring refund rate is a range,
    ring_refund_rate_max: float = 0.25      # not one give-away constant

    # --- shared-IP ring (Task 3) -------------------------------------------
    # Mirrors ring_shared_device_share: not 1.0, so a shared-IP ring's members
    # keep some of their own traffic too.
    ring_shared_ip_share: float = 0.65

    # --- shared-instrument ring / hybrid multi-attribute ring (Task 3) ------
    # Pool size for the instrument-only and hybrid ring types. Kept separate
    # from ring_instrument_pool_size (the device type's own pool-funding
    # knob, Phase 10) so tuning one never moves the other.
    ring_type_instrument_pool_size: int = 4
    # Fraction of a non-device ring type's members drawn from the wider
    # (older, compromised-looking) signup range instead of the thin-history
    # default -- same purpose as the device type's is_hybrid_funded age mix:
    # stop account_newness from perfectly separating "is a ring" now that four
    # more mechanisms exist.
    ring_type_old_signup_fraction: float = 0.3

    # --- refund-abuse ring (Task 3) ------------------------------------------
    # Behaviourally defined: no device/IP/instrument convergence at all --
    # elevated refund rate and merchant concentration are the whole signal.
    refund_ring_rate_min: float = 0.35
    refund_ring_rate_max: float = 0.60
    refund_ring_failure_rate: float = 0.25
    refund_ring_merchant_pool_size: int = 2

    # --- family hard negative --------------------------------------------
    # Same structural attributes as a ring (shared device + shared IP, sometimes
    # a shared instrument); different behaviour. That is what makes it hard.
    n_families: int = 60  # scaled with n_accounts/n_rings, Task 3
    family_size_min: int = 2
    family_size_max: int = 8  # large households share a device as widely as a
                              # ring does -- this is what stops the device-only
                              # baseline from separating the classes by itself
    p_family_shared_instrument: float = 0.5
    # A household really does sometimes transact together in one evening, and a
    # returns-heavy household really does refund a lot. Both overlap the ring
    # signals on purpose -- that is what makes these hard negatives.
    family_coburst_rate: float = 0.60
    family_coburst_participation: float = 0.9
    family_coburst_window_multiplier: int = 1
    # Whether a household's co-burst lands on ONE merchant (as a ring's does) or
    # each member goes to their own. True was the original behaviour and is why
    # temporal_burst could not tell a household from a ring (RISK-003). False is
    # experiment E2, ADOPTED: families share time because they share a household;
    # rings additionally converge on the same merchant. Do not flip this back
    # without re-reading the E1/E2/E3 records in bugs.md -- E1 (no household
    # co-burst at all) and E3 (overlapping household merchant pools) were both
    # measured and rejected, E1 for erasing the hard negative and E3 for
    # collapsing the non-triviality margin to 0.2500.
    family_coburst_shared_merchant: bool = False
    # How much of a household's merchant preferences are shared between its
    # members. 0.0 means each member shops entirely independently (E2); 1.0 would
    # make them shop identically, which is ring-like. A real household overlaps
    # partially -- same grocery and delivery app, different everything else.
    # Stays 0.0: E3 set it to 0.5 and was rejected. Kept as a knob because the
    # rejection is a measured result, not a dead end -- see bugs.md RISK-003.
    family_merchant_overlap: float = 0.0
    family_merchant_pool_size: int = 4
    family_refund_rate_max: float = 0.30
    # Not every household is a long-standing customer -- a family that just
    # joined looks young, exactly like a mule ring does. Keeping the range wide
    # is what stops account_newness separating the classes on its own.
    family_signup_min_days: int = 15
    family_signup_max_days: int = 540

    # --- hard-negative clusters: office / hostel / retail-chain (Task 4) ----
    # Three more legitimate lookalike types, alongside (not replacing) the
    # family mechanism above. Each shares >=1 structural attribute type with a
    # ring mechanism -- office shares device+ip, hostel shares ip (the hard
    # negative for the shared-IP ring specifically), retail shares a weak
    # instrument overlap (the same structural-edge fix the refund-abuse ring
    # needed: a component with zero shared attribute is not a candidate, it is
    # singletons). None of the three carry ring-like abuse behaviour (elevated
    # refund/failure rate) -- that is what keeps them legitimate lookalikes
    # rather than more rings.
    n_clusters_office: int = 15
    n_clusters_hostel: int = 15
    n_clusters_retail: int = 15
    # Shared across all three -- same discipline as ring_size_min/max being
    # one width for all five ring types (G3): if office/hostel/retail each had
    # their own size range, changing the count MIX among them would perturb
    # the shared rng's word consumption. "Many accounts" per the brief --
    # bigger than a family (2-8) but kept under max_ip_degree/max_device_degree
    # (12) so office's and hostel's shared IP is never capped away as common
    # infrastructure.
    cluster_size_min: int = 6
    cluster_size_max: int = 10

    # office / shared corporate network: shared IP + a small device pool, long
    # tenure, diverse merchants (left untouched -- _new_account's own
    # preference list is already diverse).
    office_shared_ip_share: float = 0.85  # not 1.0 -- some traffic off-network
    office_device_pool_size: int = 4
    office_signup_min_days: int = 200
    office_signup_max_days: int = 900

    # hostel / shared Wi-Fi: shared IP, INDIVIDUALLY-OWNED devices (no device
    # convergence at all), young-ish accounts -- the deliberate collision with
    # account_newness, and the hard negative for the shared-IP ring
    # specifically.
    hostel_shared_ip_share: float = 0.75
    hostel_signup_min_days: int = 1
    hostel_signup_max_days: int = 45

    # retail-chain / customer convergence: genuinely unrelated customers, so
    # no device/IP convergence -- a weak 2-account instrument overlap gives
    # graph.py an edge to form a component from at all (same fix the
    # refund-abuse ring needed). Ordinary tenure (background-like, not young)
    # -- retail's collision is temporal_burst/merchant_concentration, not
    # account_newness. A small shared merchant pool plus a coordinated burst
    # is the hard negative for the refund-abuse ring specifically.
    retail_signup_min_days: int = 15
    retail_signup_max_days: int = 540
    retail_merchant_pool_size: int = 2
    # Review fix (task-4-report.md Important #1): EVERY member draws an
    # instrument from this small shared pool (same length-preserving
    # `instr_rng.choice(pool)` pattern the instrument/hybrid ring types use),
    # not just 2 sampled sharers -- a fixed 2-sharer overlap left most of a
    # 6-10 member cluster as unconnected singletons, invisible to graph.py.
    # Kept small ("many-to-few") so individual sharing stays weak.
    retail_instrument_pool_size: int = 3
    # Drawn for every new-type cluster regardless of type (G3) -- only retail
    # acts on it, same discipline as p_ring_instrument_funded being drawn for
    # every ring even though only the device type uses it.
    p_retail_burst: float = 0.75
    retail_burst_participation: float = 0.8

    # --- graph hygiene ---------------------------------------------------
    # Caps sit well above realistic ring size (<= ring_size_max) so a real ring
    # is never capped away. Every capped node is listed in the integrity report.
    # max_ip_degree raised 8 -> 12 in Task 3: the shared-IP and hybrid ring
    # types converge up to ring_size_max (9) accounts on one IP, and 8 would
    # have capped (dropped as common infrastructure) every such ring at size 9
    # -- exactly the ring the mechanism exists to create. NAT IPs still clear
    # the common-infra floor (max_ip_degree * nat_common_infra_margin) with a
    # huge margin at this population size -- see task-3-report.md.
    max_ip_degree: int = 12
    max_device_degree: int = 12
    # RM-L2: the account-newness signal scores a component's median account
    # age against this horizon (1 - age / horizon, clipped). It was a literal
    # in score.py, outside the fingerprint; same value, now traceable.
    account_newness_horizon_days: int = 180
    # RISK-004 option 1, experiment E5. False keeps the original definition of
    # instrument_sharing -- max accounts on one instrument, normalised by the
    # global cap below -- which rewards raw group size and is why a household
    # outscores a ring. True measures what SHARE of a component's accounts sit
    # on its most-shared instrument, which is concentration rather than
    # headcount. Default False until an experiment is adopted.
    instrument_sharing_component_relative: bool = False
    # RISK-004 option 2, experiment E6, adopted in Phase 10 as a real
    # (majority-but-not-all) ring mechanism. A mule network is funded through
    # a small pool of cards
    # used by many accounts; a household shares one card on top of everyone's
    # own. 0 disables the mechanism entirely. When > 0, every member of a ring
    # selected as hybrid (`p_ring_instrument_funded`) is funded through one card
    # drawn from a pool of this size, replacing their personal instrument --
    # non-hybrid rings are unaffected and keep the flat 2-3-sharer partial
    # overlap below. Scored by the always-on `instrument_pool_concentration`
    # signal in score.py, independent of `instrument_sharing_accounts_per_card`.
    # E6 itself was rejected as a benchmark-wide default (see bugs.md RISK-004)
    # for over-separating a benchmark whose only positive class was the device
    # ring; restricted to a majority-but-not-all fraction of rings (see
    # `p_ring_instrument_funded` above) it is the intended restart point. Pool
    # size 4 was chosen alongside that fraction, tuned against the
    # non-triviality panel.
    ring_instrument_pool_size: int = 4
    # The matching feature: accounts per distinct instrument in the component,
    # normalised by the same global cap every other signal uses -- measures how
    # few cards fund how many accounts, rather than how big the biggest sharing
    # set is. Deliberately NOT normalised by component size -- see bugs.md L1.
    instrument_sharing_accounts_per_card: bool = False
    max_instrument_degree: int = 9  # above family_size_max, so a genuine family
                                    # card is never mistaken for common infra
    min_edge_txns: int = 2

    # --- scorer ----------------------------------------------------------
    # ponytail: frozen=True blocks field *assignment* only -- cfg.weights["x"]=5
    # still mutates the dict, so fingerprint() describes the config as
    # constructed, not as later poked. Single-author benchmark, nobody pokes it.
    # Wrap in MappingProxyType if a sweep harness ever shares one Config.
    weights: dict[str, float] = field(default_factory=_default_weights)
    burst_window_minutes: int = 30

    # --- benchmark bounds (non-triviality) -------------------------------
    # Checked on train+val only; test statistics must never tune the generator.
    #
    # The overlap knobs above were selected by sweeping them against the
    # non-triviality panel and the VALIDATION threshold, never against test
    # metrics. Selection rule, stated so it can be argued with: among configs
    # whose panel verdict is PASS, prefer the widest margin on the honesty
    # checks, using validation F1 only to break ties. Maximising validation F1
    # instead picks a config that clears the bounds by a hair, which reads as a
    # better benchmark while being a more fragile one.
    min_positive_below_max_negative_fraction: float = 0.20
    max_shared_device_baseline_f1: float = 0.85
    single_signal_flag_f1: float = 0.95
    max_largest_component_share: float = 0.15
    # A weighted signal whose normalised mean is this much LOWER on positives
    # than on negatives is contributing in the wrong direction -- it is helping
    # the negatives. Reported as FLAG, not FAIL: see RISK-002.
    mis_signed_delta_tolerance: float = 0.02

    # --- evaluation ------------------------------------------------------
    # Tier 0 benchmark ground-truth rule: a component is positive iff this
    # fraction of its accounts belongs to a single injected ring. A labelling
    # convention for this benchmark, not a definition of a risk ring.
    positive_component_ring_fraction: float = 0.50

    # --- simulator v2 (roadmap M3) ------------------------------------------
    # Every knob below defaults to "off", and the v2 injector draws from its
    # own random streams after the v1 world is complete, so the default world
    # -- and its fingerprint (see `fingerprint()`) -- is unchanged. Turning the
    # new typologies on only ADDS accounts and transactions; the v1 population
    # stays byte-identical, which is what lets a v1-vs-v2 comparison be fair.
    # Drift is the exception (see `drift_strength`).
    #
    # Scale preset name, recorded for provenance only. `riskmesh.scenarios`
    # does the actual multiplication of the count knobs.
    scale: str = "small"
    # New ring typologies (riskmesh/typologies.py has the mechanics).
    n_rings_mule_fanout: int = 0   # one source card feeding many fresh accounts
    n_rings_mule_fanin: int = 0    # a chain of card links, one cash-out merchant
    n_rings_ato: int = 0           # old accounts taken over by one attacker kit
    n_rings_slow: int = 0          # device ring spread thin, no burst
    n_rings_rotation: int = 0      # members rotate through a pool of devices/IPs
    # Legitimate burst hard negative: unrelated shoppers on one venue's wifi
    # hitting one merchant in a sale window.
    n_clusters_festival: int = 0
    festival_size_min: int = 6
    festival_size_max: int = 12
    # Adversarial drift, 0..1: rings active in the TEST period weaken the
    # tells the design period taught (less sharing, fewer bursts, refund rate
    # pulled back toward normal). 0 = no drift. Drift changes the main random
    # stream, so a drifted world differs from the undrifted one in every
    # period (see typologies.apply_drift); compare them over many seeds.
    drift_strength: float = 0.0

    def __post_init__(self) -> None:
        if set(self.weights) != set(SIGNALS):
            missing = set(SIGNALS) - set(self.weights)
            extra = set(self.weights) - set(SIGNALS)
            raise ValueError(f"weights must cover SIGNALS exactly ({missing=}, {extra=})")
        total = sum(self.weights.values())
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"scorer weights must sum to 1.0, got {total!r}")
        if self.train_days + self.val_days + self.test_days != self.days:
            raise ValueError("train+val+test days must equal days")
        if self.ring_size_max > self.max_device_degree:
            raise ValueError("device cap would clip a legitimate ring")
        if self.ring_size_max > self.max_ip_degree:
            raise ValueError("ip cap would clip a legitimate shared-IP/hybrid ring")
        if self.cluster_size_max > self.max_ip_degree:
            raise ValueError("ip cap would clip a legitimate office/hostel cluster")
        if not 0.0 <= self.drift_strength <= 1.0:
            raise ValueError("drift_strength must be in [0, 1]")
        if self.festival_size_max > self.max_ip_degree:
            raise ValueError("ip cap would clip a festival venue's wifi cluster")

    # --- derived ---------------------------------------------------------
    @property
    def n_rings(self) -> int:
        """Total rings across all five mechanisms."""
        return (self.n_rings_device + self.n_rings_ip + self.n_rings_instrument
                + self.n_rings_refund + self.n_rings_hybrid)

    @property
    def split_boundaries(self) -> dict[str, tuple[int, int]]:
        """Day ranges per split, half-open, chronologically ordered."""
        train_end = self.train_days
        val_end = train_end + self.val_days
        return {
            "train": (0, train_end),
            "validation": (train_end, val_end),
            "test": (val_end, self.days),
        }

    def period_of_day(self, day: int) -> str:
        for name, (start, end) in self.split_boundaries.items():
            if start <= day < end:
                return name
        raise ValueError(f"day {day} outside the {self.days}-day window")

    @property
    def v2_enabled(self) -> bool:
        """True when any simulator v2 typology or drift is switched on."""
        return bool(self.n_rings_v2 or self.n_clusters_festival or self.drift_strength)

    @property
    def n_rings_v2(self) -> int:
        return (self.n_rings_mule_fanout + self.n_rings_mule_fanin + self.n_rings_ato
                + self.n_rings_slow + self.n_rings_rotation)

    def fingerprint(self) -> str:
        """Stable sha256 over every field, so numbers trace back to a config.

        Simulator v2 fields are left out while v2 is off and they hold their
        defaults, so a v1 config keeps the fingerprint it had before v2
        existed (frozen artefacts record it). With v2 on, every v2 field is
        included. The fingerprint covers the config, not the generator code:
        a generator fix can change a world under the same fingerprint (the
        M3 burst clamp did, for seed 14), which is why such fixes are logged
        in docs/roadmap/PROGRESS.md.
        """
        fields = asdict(self)
        if not self.v2_enabled:
            for name, default in V2_DEFAULTS.items():
                if fields.get(name) == default:
                    fields.pop(name)
        blob = json.dumps(fields, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


V2_DEFAULTS: dict[str, object] = {
    "scale": "small", "n_rings_mule_fanout": 0, "n_rings_mule_fanin": 0,
    "n_rings_ato": 0, "n_rings_slow": 0, "n_rings_rotation": 0,
    "n_clusters_festival": 0, "festival_size_min": 6, "festival_size_max": 12,
    "drift_strength": 0.0,
}


if __name__ == "__main__":
    cfg = Config()
    assert abs(sum(cfg.weights.values()) - 1.0) < 1e-9
    assert cfg.fingerprint() == cfg.fingerprint()
    assert cfg.period_of_day(0) == "train"
    assert cfg.period_of_day(20) == "validation"
    assert cfg.period_of_day(29) == "test"
    print(f"config ok  seed={cfg.seed}  fingerprint={cfg.fingerprint()}")
