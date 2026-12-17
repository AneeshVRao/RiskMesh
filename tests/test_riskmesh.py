"""RiskMesh Tier 0 checks. Plain asserts, no framework:  python tests/test_riskmesh.py

Mirrors `testing.md`. Three groups:

  correctness      -- the pipeline does what it says (leakage, splits, hygiene)
  non-triviality   -- the benchmark is hard enough to mean anything
  pipeline         -- the threshold freeze is real and reproducible

Non-triviality runs on train+validation only, because those are the numbers a
generator would be tuned against and the PRD forbids tuning on test statistics.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh.config import SIGNALS, Config
from riskmesh.evaluate import (
    best_f1_with_direction,
    build_candidates,
    confusion,
    prf,
    select_threshold,
    shared_device_baseline_f1,
    single_signal_detail,
    single_signal_f1,
)
from riskmesh.generate import Label, accounts_per_attribute, generate
from riskmesh.graph import build_graph
from riskmesh.integrity import non_triviality_panel
from riskmesh.score import score_all
from riskmesh.split import assign_splits

PASSED: list[str] = []


def check(name: str) -> None:
    PASSED.append(name)
    print(f"  ok   {name}")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(cfg: Config):
    txns, labels = generate(cfg)
    graph = build_graph(cfg, txns)
    scores = score_all(cfg, txns, graph)
    splits = assign_splits(cfg, graph, labels)
    cands = build_candidates(cfg, graph, scores, splits, labels)
    return txns, labels, graph, scores, splits, cands


# --------------------------------------------------------------------------
# correctness
# --------------------------------------------------------------------------


def test_01_determinism(cfg: Config, run_a: dict, run_b: dict) -> None:
    a, b = run_a["dir"] / "transactions.csv", run_b["dir"] / "transactions.csv"
    assert sha(a) == sha(b), "same seed produced different transactions"
    check("01 determinism: two runs at one seed give byte-identical transactions.csv")


def test_01b_population_scale(cfg: Config, txns) -> None:
    """Transaction count tracks cfg.target_txns, not a literal (Task 3).

    Previously this bound only existed as a self-check in generate.py's own
    `__main__` block, which this suite never runs -- so the actual test suite
    had no check on population scale at all. Anchoring on cfg.target_txns
    (rather than a hardcoded count) keeps this meaningful whatever the
    population is later tuned to.
    """
    lo, hi = 0.9 * cfg.target_txns, 1.1 * cfg.target_txns
    assert lo <= len(txns) <= hi, (
        f"{len(txns)} transactions outside cfg.target_txns={cfg.target_txns} "
        f"+/-10% [{lo:.0f}, {hi:.0f}]"
    )
    check(f"01b population scale: {len(txns)} transactions within "
          f"cfg.target_txns={cfg.target_txns} +/-10%")


def test_02_no_label_leakage(cfg: Config, run_a: dict) -> None:
    header = (run_a["dir"] / "transactions.csv").read_text(encoding="utf-8").splitlines()[0]
    cols = set(header.split(","))
    banned = {"ring_id", "cluster_id", "active_period", "is_ring", "label", "is_positive"}
    assert not (cols & banned), f"transactions.csv leaks labels: {cols & banned}"
    assert not (set(SIGNALS) & set(Label._fields)), "signal names collide with label fields"
    # The scorer must not be able to receive labels: (cfg, component, context).
    from inspect import signature

    from riskmesh.score import score_component

    params = set(signature(score_component).parameters)
    assert params == {"cfg", "comp", "ctx"}, f"score_component signature drifted: {params}"
    check("02 no label leakage: transactions.csv is label-free, scorer takes none")


def test_03_split_isolation(cands) -> None:
    """Task 4 (audit finding #16): `Candidate` now carries a `cluster_id`
    alongside `ring_id`, so this check covers hard-negative clusters too, not
    just rings -- closing the gap where the PRD's "legitimate hard-negative
    clusters remain within a single split" was claimed but never verified at
    the candidate level (split.py's own `_assert_no_cluster_spans_splits`
    already enforced it structurally; this is the independent check)."""
    seen: dict[str, str] = {}
    for c in cands:
        keys = ([c.ring_id] if c.ring_id else []) + ([c.cluster_id] if c.cluster_id else [])
        for key in keys:
            assert seen.get(key, c.split) == c.split, f"{key} spans splits"
            seen[key] = c.split
    check("03 split isolation: no ring or hard-negative cluster appears in two splits")


def test_03b_five_ring_types_present_and_split_isolated(labels) -> None:
    """Task 3: all five ring mechanisms exist, each ring is one type, and
    that type never spans two splits (a ring-level fact -- the ring's
    `active_period` IS its split, and every member agrees, so reading either
    off any one member's label is exact, not a majority vote)."""
    from riskmesh.generate import RING_TYPES

    types_seen = {lb.ring_type for lb in labels if lb.ring_id}
    assert types_seen == set(RING_TYPES), (
        f"expected all five ring types {sorted(RING_TYPES)}, saw {sorted(types_seen)}"
    )

    ring_type: dict[str, str] = {}
    ring_split: dict[str, str] = {}
    for lb in labels:
        if not lb.ring_id:
            continue
        assert ring_type.setdefault(lb.ring_id, lb.ring_type) == lb.ring_type, (
            f"{lb.ring_id} has members labelled with two different ring types"
        )
        assert ring_split.setdefault(lb.ring_id, lb.active_period) == lb.active_period, (
            f"{lb.ring_id} spans two splits (active_period disagrees across members)"
        )
    check(f"03b all five ring types present {sorted(types_seen)}; "
          f"each of {len(ring_type)} rings is one type inside exactly one split")


def test_03c_every_ring_type_yields_a_positive_candidate(cands, labels) -> None:
    """Task 3 review fix: label presence (03b) is not enough on its own.

    A ring type with no structural edge at all reduces to singleton accounts
    -- graph.py forms no component from merchant-only sharing -- and never
    becomes a scoreable candidate. It would then sit in labels.csv and
    nowhere else: present in ground truth, absent from every metric the
    panel and the scorer actually compute. This is exactly what happened to
    the first cut of the refund-abuse type (no device/ip/instrument edge at
    all): 0 of its rings survived as positive candidates in the design
    split. Asserted per type, not in aggregate, so one invisible type cannot
    hide behind the other four's counts.
    """
    from riskmesh.generate import RING_TYPES

    type_by_ring = {lb.ring_id: lb.ring_type for lb in labels if lb.ring_id}
    design = [c for c in cands if c.split in ("train", "validation")]
    pos_types = Counter(type_by_ring[c.ring_id] for c in design if c.is_positive)
    missing = [t for t in RING_TYPES if pos_types.get(t, 0) < 1]
    assert not missing, (
        f"ring type(s) {missing} contribute zero positive candidates to the "
        f"design split (counts: {dict(sorted(pos_types.items()))}) -- "
        "structurally undetectable"
    )
    check("03c every ring type yields >=1 positive design candidate: "
          f"{dict(sorted(pos_types.items()))}")


def test_03d_four_cluster_types_present_and_split_isolated(labels) -> None:
    """Task 4, mirrors 03b: all four hard-negative cluster mechanisms exist,
    each cluster is one type, and that type never spans two splits (a
    cluster-level fact -- the cluster's `active_period` IS its split, and
    every member agrees, so reading either off any one member's label is
    exact, not a majority vote)."""
    from riskmesh.generate import CLUSTER_TYPES

    types_seen = {lb.cluster_type for lb in labels if lb.cluster_id}
    assert types_seen == set(CLUSTER_TYPES), (
        f"expected all four cluster types {sorted(CLUSTER_TYPES)}, saw {sorted(types_seen)}"
    )

    cluster_type: dict[str, str] = {}
    cluster_split: dict[str, str] = {}
    for lb in labels:
        if not lb.cluster_id:
            continue
        assert cluster_type.setdefault(lb.cluster_id, lb.cluster_type) == lb.cluster_type, (
            f"{lb.cluster_id} has members labelled with two different cluster types"
        )
        assert cluster_split.setdefault(lb.cluster_id, lb.active_period) == lb.active_period, (
            f"{lb.cluster_id} spans two splits (active_period disagrees across members)"
        )
    check(f"03d all four cluster types present {sorted(types_seen)}; "
          f"each of {len(cluster_type)} clusters is one type inside exactly one split")


def test_03e_every_cluster_type_yields_a_candidate_component(cands, labels) -> None:
    """Task 4, mirrors 03c: label presence (03d) is not enough on its own.

    A cluster type with no structural edge at all reduces to singleton
    accounts -- graph.py forms no component from merchant-only sharing -- and
    never becomes a scoreable candidate, exactly what the refund-abuse ring
    type hit in Task 3 before its structural-edge fix (weak instrument
    sharers). Asserted per type, not in aggregate, so one invisible type
    cannot hide behind the other three's counts. Unlike 03c, this does not
    require the candidate to be POSITIVE -- clusters are never "positive",
    only rings are -- it only requires that graph.py formed a component
    containing that cluster's accounts at all, in any split.
    """
    from riskmesh.generate import CLUSTER_TYPES

    type_by_cluster = {lb.cluster_id: lb.cluster_type for lb in labels if lb.cluster_id}
    seen_types = Counter(type_by_cluster[c.cluster_id] for c in cands if c.cluster_id)
    missing = [t for t in CLUSTER_TYPES if seen_types.get(t, 0) < 1]
    assert not missing, (
        f"cluster type(s) {missing} contribute zero candidate components "
        f"(counts: {dict(sorted(seen_types.items()))}) -- structurally undetectable"
    )
    check("03e every cluster type yields >=1 candidate component: "
          f"{dict(sorted(seen_types.items()))}")


def test_04_split_assignment_agrees(splits) -> None:
    labelled = [c for c in splits.by_component.values() if c.is_labelled]
    assert labelled, "no labelled components"
    bad = [c.component_id for c in labelled if c.active_period != c.median_period]
    assert not bad, f"active_period != median_timestamp_period for {bad}"
    check(f"04 split assignment: active_period == median period for all {len(labelled)}")


def test_02b_ids_carry_no_label_information(txns, labels) -> None:
    """RM-H1: entity IDs must not spell out the answer.

    Before the fix, ring devices were named d_ring07, ring IPs ip_ring03,
    ring instruments pi_ring05_*, households d_fam*/ip_fam*, NAT IPs
    ip_nat*, and ring accounts were numbered in one contiguous block per
    ring -- so any model that could read an ID string could find the rings
    without looking at behaviour. Every account/device/IP/instrument ID is
    now an opaque hash of (seed, internal name).
    """
    import re

    pattern = {
        "account_id": re.compile(r"^a_[0-9a-f]{10}$"),
        "device_id": re.compile(r"^d_[0-9a-f]{10}$"),
        "ip_id": re.compile(r"^ip_[0-9a-f]{10}$"),
        "instrument_id": re.compile(r"^pi_[0-9a-f]{10}$"),
    }
    for attr, rx in pattern.items():
        values = {getattr(t, attr) for t in txns}
        bad = sorted(v for v in values if not rx.match(v))[:5]
        assert not bad, f"{attr} not opaque: {bad}"
    assert all(pattern["account_id"].match(lb.account_id) for lb in labels)

    # No ring occupies a contiguous block of the sorted account list.
    order = {a: i for i, a in enumerate(sorted({t.account_id for t in txns}))}
    by_ring: dict[str, list[int]] = defaultdict(list)
    for lb in labels:
        if lb.ring_id and lb.account_id in order:
            by_ring[lb.ring_id].append(order[lb.account_id])
    contiguous = [r for r, pos in by_ring.items()
                  if len(pos) > 2 and max(pos) - min(pos) == len(pos) - 1]
    assert not contiguous, f"rings still numbered in a contiguous block: {contiguous}"
    check(f"02b IDs are opaque hashes; no ring's accounts form a contiguous "
          f"block ({len(by_ring)} rings checked)")


def test_05_hygiene(cfg: Config, txns, graph) -> None:
    n_accounts = len({t.account_id for t in txns})
    largest = max((c.size for c in graph.components), default=0)
    share = largest / n_accounts
    assert share < cfg.max_largest_component_share, f"giant component: {share:.1%}"

    per_ip = accounts_per_attribute(txns, "ip_id")
    from riskmesh.generate import nat_ip_ids

    nat = set(nat_ip_ids(cfg)) & set(per_ip)
    assert nat, "no NAT IPs found in the transaction stream"
    capped = set(graph.capped["ip_id"])
    assert nat <= capped, f"NAT IPs not capped: {sorted(nat - capped)}"
    check(f"05 hygiene: largest component {share:.1%} < {cfg.max_largest_component_share:.0%}, "
          f"all {len(nat)} NAT IPs capped")


def _shared_attr_types(accounts: set[str], txns) -> set[str]:
    """Attribute types this group of accounts genuinely shares."""
    out: set[str] = set()
    for attr in ("device_id", "ip_id", "instrument_id"):
        holders: dict[str, set[str]] = defaultdict(set)
        for t in txns:
            if t.account_id in accounts:
                holders[getattr(t, attr)].add(t.account_id)
        if any(len(v) >= 2 for v in holders.values()):
            out.add(attr)
    return out


def test_06_hard_negatives_are_hard(txns, labels) -> None:
    """Task 4 (audit finding #8): the check below asserts that each cluster
    shares AT LEAST ONE attribute type with SOME ring -- `shared & ring_attrs`
    is non-empty. `ring_attrs` itself is the UNION of attribute types shared
    across every ring type (typically device_id, ip_id, and instrument_id all
    at once, since the five ring mechanisms between them cover all three).
    The message below used to read as if every cluster shared the whole union
    with every ring, which the assertion never checked and is not true of any
    individual cluster type (office shares device+ip, hostel shares ip only,
    retail shares a weak instrument overlap only) -- fixed to describe what is
    actually asserted."""
    clusters: dict[str, set[str]] = defaultdict(set)
    rings: dict[str, set[str]] = defaultdict(set)
    for lb in labels:
        if lb.cluster_id:
            clusters[lb.cluster_id].add(lb.account_id)
        if lb.ring_id:
            rings[lb.ring_id].add(lb.account_id)

    ring_attrs: set[str] = set()
    for accts in rings.values():
        ring_attrs |= _shared_attr_types(accts, txns)

    for cid, accts in clusters.items():
        shared = _shared_attr_types(accts, txns)
        assert shared & ring_attrs, (
            f"cluster {cid} shares {shared or 'nothing'}, rings collectively share "
            f"{ring_attrs} -- an easy negative, not a hard one"
        )
    check(f"06 hard negatives: each of {len(clusters)} clusters shares >=1 of "
          f"rings' shared-attribute union {sorted(ring_attrs)} with some ring "
          "(not that every cluster shares all of it)")


def test_06b_inverse_direction_signals(cfg: Config, cands) -> None:
    """Regression: the max-F1 check must sweep BOTH threshold directions.

    A synthetic signal where only LOW values are suspicious. A `>=`-only sweep
    cannot separate it and reports a poor F1; the correct check finds perfect
    separation in the `<=` direction. This test fails if the evaluator is ever
    reverted to a one-directional sweep. See bugs.md RISK-001.
    """
    # low value == suspicious; perfectly separable at t=4 in the <= direction
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    actual = [True, True, True, True, False, False, False, False]

    f1, direction, threshold = best_f1_with_direction(values, actual)
    assert f1 == 1.0, f"inverse-direction separation missed: got F1 {f1}"
    assert direction == "<=", f"expected the <= direction to win, got {direction}"
    assert threshold == 4.0, f"expected threshold 4.0, got {threshold}"

    # Prove the test discriminates: a >=-only sweep must NOT find this. If this
    # assertion ever fails, the fixture stopped being inverse-direction and the
    # test above would pass even with a broken evaluator.
    up_only = max(
        prf(confusion([(v >= t, a) for v, a in zip(values, actual)]))["f1"]
        for t in sorted(set(values))
    )
    assert up_only < 0.95, (
        f">=-only sweep reaches F1 {up_only} on the inverse fixture -- the "
        "fixture no longer discriminates and this test proves nothing"
    )

    # And the real benchmark must actually contain inverted signals, otherwise
    # this whole class of bug is untested against live data.
    fit = [c for c in cands if c.split in ("train", "validation")]
    detail = single_signal_detail(fit)
    inverted = sorted(k for k, d in detail.items() if d["direction"] == "<=")
    assert inverted, "no inverted signals in the benchmark -- fixture-only coverage"
    check(f"06b inverse-direction: <= sweep finds F1 1.0 where >=-only gets "
          f"{up_only:.3f}; live inverted signals {inverted}")


# --------------------------------------------------------------------------
# non-triviality (train + validation only)
# --------------------------------------------------------------------------


def test_07_to_11_non_triviality(cfg: Config, cands) -> None:
    panel = non_triviality_panel(cfg, cands)
    checks = panel["checks"]

    assert checks["score_distributions_overlap"]["status"] == "PASS", (
        f"positive and negative scores do not overlap: {panel['score_overlap']}"
    )
    check("07 non-triviality: positive and negative score distributions overlap")

    frac = checks["positives_below_max_negative"]["value"]
    assert frac >= cfg.min_positive_below_max_negative_fraction, (
        f"only {frac:.0%} of positives fall below the top negative, "
        f"need {cfg.min_positive_below_max_negative_fraction:.0%}"
    )
    check(f"08 non-triviality: {frac:.0%} of positives below the top negative "
          f"(bound {cfg.min_positive_below_max_negative_fraction:.0%})")

    n_fam = checks["hard_negative_in_positive_range"]["value"]
    assert n_fam >= 1, "no hard-negative cluster reaches the positive score range"
    check(f"09 non-triviality: {n_fam} hard-negative clusters land inside the positive range")

    fit = [c for c in cands if c.split in ("train", "validation")]
    per_signal = single_signal_f1(fit)
    perfect = {k: v for k, v in per_signal.items() if v >= 1.0}
    assert not perfect, (
        f"single raw signal separates the classes perfectly: {perfect} -- "
        "the graph and the weighted scorer are decoration"
    )
    flagged = {k: v for k, v in per_signal.items() if v >= cfg.single_signal_flag_f1}
    check(f"10 non-triviality: no signal reaches F1 1.0 "
          f"(max {max(per_signal.values()):.3f}); flagged for review: {flagged or 'none'}")

    dev = shared_device_baseline_f1(fit)
    assert dev < cfg.max_shared_device_baseline_f1, (
        f"shared-device-only baseline reaches F1 {dev}, bound {cfg.max_shared_device_baseline_f1}"
    )
    check(f"11 non-triviality: shared-device-only baseline F1 {dev:.3f} "
          f"< {cfg.max_shared_device_baseline_f1}")


# --------------------------------------------------------------------------
# pipeline verification
# --------------------------------------------------------------------------


def test_12_to_17_pipeline(cfg: Config, run_a: dict, cands, labels) -> None:
    out = run_a["dir"]
    tj = out / "threshold.json"
    assert tj.exists(), "validation threshold was never persisted"
    import json

    frozen = json.loads(tj.read_text(encoding="utf-8"))
    assert frozen["selected_on"] == "validation"
    check(f"12 threshold persisted to threshold.json ({frozen['threshold']:.2f}, "
          f"on {frozen['validation_components']} validation components)")

    # D4 (PRD Must-have): the shipped threshold minimises expected
    # validation loss under the documented costs -- not F1 -- behind the same
    # admission guard every model is held to.
    assert frozen["selection_metric"] == "expected_loss", frozen["selection_metric"]
    assert frozen["validation_false_positive_rate"] <= 0.20, frozen
    wp = json.loads(Path("experiments/weight_policy.json").read_text(encoding="utf-8"))
    assert frozen["threshold"] == wp["winner_threshold"], (
        "the shipped scorer IS the weight-search winner, so its loss-selected "
        f"threshold must match: {frozen['threshold']} vs {wp['winner_threshold']}")
    check(f"12b threshold selected by validation expected loss "
          f"({frozen['validation_expected_loss']:,.2f}), FPR "
          f"{frozen['validation_false_positive_rate']} within the guard")

    # Review finding: the FPR cap, not the loss alone, sets the threshold on
    # most seeds. The record must say whether the cap bound, what the
    # unconstrained loss minimum was, and how the choice moves with the cap.
    assert frozen["selection_metric"] == "expected_loss", frozen
    assert frozen["fpr_cap"] == 0.20, frozen
    unc = frozen["unconstrained"]
    assert set(unc) >= {"threshold", "expected_loss", "false_positive_rate"}, unc
    assert unc["expected_loss"] <= frozen["validation_expected_loss"], unc
    assert frozen["fpr_cap_binding"] == (unc["threshold"] != frozen["threshold"]), frozen
    caps = [row["fpr_cap"] for row in frozen["fpr_cap_sensitivity"]]
    assert caps == [0.10, 0.20, 0.30], caps
    at_020 = next(r for r in frozen["fpr_cap_sensitivity"] if r["fpr_cap"] == 0.20)
    assert at_020["threshold"] == frozen["threshold"], at_020
    check(f"12c FPR cap recorded: binding={frozen['fpr_cap_binding']}, "
          f"unconstrained minimum at {unc['threshold']} "
          f"(validation FPR {unc['false_positive_rate']})")

    # Recompute the validation choice independently; it must match the file.
    from riskmesh.costmodel import derive_costs

    validation = [c for c in cands if c.split == "validation"]
    costs = derive_costs([c for c in cands if c.split in ("train", "validation")])
    recomputed, _ = select_threshold(cfg, validation, costs)
    assert abs(recomputed - frozen["threshold"]) < 1e-9, (
        f"frozen threshold {frozen['threshold']} != validation choice {recomputed}"
    )
    check("13 test evaluation uses the frozen validation threshold, not a fresh one")

    report = run_a["eval"]
    assert abs(report["threshold"] - frozen["threshold"]) < 1e-9
    assert report["threshold_selected_on"] == "validation"
    check("14 threshold in eval_report.json equals the validation threshold")

    # RM-M3: the benchmark's question is "how many rings were caught", so the
    # report leads with ring recovery, then account-level, then component F1.
    head = report["headline"]
    assert [m["metric"] for m in head["order"]] == [
        "ring_recovery_rate", "account_f1", "component_f1"], head
    assert head["order"][0]["value"] == report["primary"]["ring_recovery_rate"]
    assert head["order"][1]["value"] == report["secondary"]["f1"]
    assert head["order"][2]["value"] == report["primary"]["f1"]
    check("14b eval report leads with ring recovery, then account-level F1")

    test = [c for c in cands if c.split == "test"]
    p = report["primary"]
    assert p["tp"] + p["fp"] + p["tn"] + p["fn"] == len(test), (
        f"confusion {p['tp']}+{p['fp']}+{p['tn']}+{p['fn']} != {len(test)} test components"
    )
    check(f"15 confusion matrix accounts for every one of {len(test)} test components")

    pos = [c for c in test if c.is_positive]
    neg = [c for c in test if not c.is_positive]
    assert pos, "test split has no positive ring component"
    check(f"16 test split contains {len(pos)} positive ring components")

    assert neg, "test split has no negative component"
    for name in cfg.split_boundaries:
        unlabelled = [
            c for c in cands
            if c.split == name and not c.is_positive and not c.has_family
        ]
        assert unlabelled, f"{name} split has no unlabelled background component"
    check(f"17 test split has {len(neg)} negatives; every split has unlabelled ones")


def test_18_reproducible_outputs(run_a: dict, run_b: dict) -> None:
    files = ["transactions.csv", "labels.csv", "components.csv",
             "integrity_report.json", "eval_report.json", "threshold.json",
             "graph_edges.json", "weight_policy.json",
             "abstention_policy.json", "baselines.json", "ablations.json",
             "bootstrap_ci.json"]
    for name in files:
        a, b = run_a["dir"] / name, run_b["dir"] / name
        assert a.exists(), f"{name} was never written"
        assert sha(a) == sha(b), f"{name} differs between two runs at the same seed"
    check(f"18 all {len(files)} output files reproduce byte-for-byte at the same seed")


def test_19_dataset_check_is_separate_from_model_admission(cfg, cands) -> None:
    """RM-H2: difficulty belongs to the DATA, admission belongs to the MODEL.

    The dataset-difficulty check (panel PASS plus the two absolute difficulty
    bounds) runs once, on the fixed reference scorer, and refuses a benchmark
    that is too easy. Model admission is decided on validation expected loss
    alone, behind a guard that refuses degenerate output (a constant score)
    and flag-everything solutions (no threshold keeps validation FPR within
    MAX_VALIDATION_FPR while catching at least one ring). A candidate that
    separates the classes better is therefore admitted, not refused.
    """
    from dataclasses import replace

    from riskmesh.costmodel import (
        MAX_VALIDATION_FPR,
        DatasetDifficultyFailure,
        ModelAdmissionFailure,
        admit_and_select,
        dataset_difficulty_check,
        derive_costs,
        select_weights,
    )

    design = [c for c in cands if c.split in ("train", "validation")]
    validation = [c for c in design if c.split == "validation"]
    costs = derive_costs(design)
    assert costs["false_negative"] > costs["false_positive"]
    assert costs["false_negative"] > costs["manual_review"]

    # 1. the shipped dataset, scored by the FIXED reference scorer, is hard
    #    enough -- and that yardstick does not move when the shipped weights
    #    improve (otherwise a better model would make the data look "too
    #    easy", which is the same inversion RM-H2 removed).
    from riskmesh.costmodel import DIFFICULTY_REFERENCE_WEIGHTS, reference_design
    ref = reference_design(cfg)
    assert all(c.split in ("train", "validation") for c in ref)
    check_ = dataset_difficulty_check(cfg, ref)
    assert check_["verdict"] == "PASS", check_
    other = replace(cfg, weights={s: (0.25 if w > 0 else 0.0)
                                  for s, w in cfg.weights.items()})
    ref_other = reference_design(other)
    assert [c.score for c in ref_other] == [c.score for c in ref], \
        "dataset difficulty must be measured with DIFFICULTY_REFERENCE_WEIGHTS, not cfg.weights"
    assert abs(sum(DIFFICULTY_REFERENCE_WEIGHTS.values()) - 1.0) < 1e-9

    # 2. a too-easy dataset (reference scores separate perfectly) is refused
    oracle_design = [replace(c, score=1.0 if c.is_positive else 0.0) for c in design]
    try:
        dataset_difficulty_check(cfg, oracle_design)
    except DatasetDifficultyFailure:
        pass
    else:
        raise AssertionError("dataset check accepted a perfectly separable reference")

    # 3. a perfect model is ADMITTED (the old gate refused exactly this)
    oracle = [replace(c, score=1.0 if c.is_positive else 0.0) for c in validation]
    row = admit_and_select(oracle, costs)
    assert row["fn"] == 0 and row["fp"] == 0, row

    # 4. a constant model is refused
    constant = [replace(c, score=0.5) for c in validation]
    try:
        admit_and_select(constant, costs)
    except ModelAdmissionFailure:
        pass
    else:
        raise AssertionError("a constant score vector was admitted")

    # 5. a model that can only flag rings by flagging (almost) everything is refused
    inverted = [replace(c, score=0.2 if c.is_positive else 0.2 + 0.7 * (i % 7) / 6)
                for i, c in enumerate(validation)]
    try:
        admit_and_select(inverted, costs)
    except ModelAdmissionFailure:
        pass
    else:
        raise AssertionError(
            f"a flag-everything solution was admitted (FPR cap {MAX_VALIDATION_FPR})")

    # 6. the weight search records the dataset check once and admits the incumbent
    result = select_weights(cfg, design, costs)
    assert result["dataset_difficulty"]["verdict"] == "PASS"
    admitted = {r["policy"] for r in result["candidates"] if r["feasible"]}
    assert "A_baseline" in admitted, result["candidates"]
    for r in result["candidates"]:
        if r["feasible"]:
            assert r["false_positive_rate"] <= MAX_VALIDATION_FPR, r
    check(f"19 dataset check runs once on the reference scorer; admission is "
          f"validation loss + guard; admitted {sorted(admitted)}")


def test_20_abstention_binary_collapse(cfg, cands) -> None:
    """three_way_stats(t_lo=t_hi) must be bit-for-bit costmodel.expected_loss().

    abstention_protocol.md's entire cost formula is a strict generalisation of
    the binary one: at t_lo == t_hi the Review band is empty, Allow is the old
    negative-predicted set and Escalate is the old positive-predicted set. This
    is a permanent test, not a design-doc claim, because a future edit to
    either formula that breaks the equivalence would silently make the two
    cost models inconsistent with each other. The frozen number itself --
    67,017.60 at threshold 0.18 (re-derived in Task 3: first for the
    population raise and four new ring types, 4,000.00 -> 257,592.45; then
    again for the review fix that gave refund-abuse rings a structural edge
    so they survive as candidates, 257,592.45 -> 203,290.09; re-derived twice
    more in Task 4 -- once for the three new hard-negative cluster types and
    the further population raise, 203,290.09 -> 144,846.28, and again for
    the review fix that gave every retail member (not just 2 sampled
    sharers) a shared instrument so graph.py stops dropping most of each
    retail cluster as unconnected singletons, 144,846.28 -> 145,123.30 --
    see task-3-report.md and task-4-report.md; re-derived once more in Task 6
    when weight_search_protocol.md's fold-back rule changed
    Config()._default_weights() itself -- E_drop_temporal beat the old
    incumbent and was folded in, 145,123.30 -> 107,168.10 -- see
    weight_search_protocol.md SS8 and task-6-report.md; re-derived again in
    the audit remediation (RM-H2) when the separated admission rule let
    B_equal win and it was folded in, 107,168.10 -> 67,017.60) -- is asserted
    directly, not just the equality of the two formulas, so a regression in
    the pipeline upstream of the formulas is caught too. The number itself is
    not otherwise load-bearing; it is a regression anchor, and it is expected
    to move again whenever Config's population, ring mix, weights, or cost
    inputs change.
    """
    from riskmesh.abstention import three_way_stats
    from riskmesh.costmodel import derive_costs, expected_loss

    design = [c for c in cands if c.split in ("train", "validation")]
    validation = [c for c in design if c.split == "validation"]
    costs = derive_costs(design)

    binary = expected_loss(validation, 0.18, costs)
    three_way = three_way_stats(validation, 0.18, 0.18, costs)

    assert three_way["review"] == 0, "t_lo == t_hi must leave the Review band empty"
    assert three_way["expected_loss"] == binary["expected_loss"], (
        f"three-way formula at t_lo=t_hi=0.18 gives {three_way['expected_loss']}, "
        f"binary costmodel.expected_loss() gives {binary['expected_loss']} -- "
        "the collapse abstention_protocol.md relies on is broken"
    )
    assert three_way["expected_loss"] == 67017.6, (
        f"got {three_way['expected_loss']}, expected the frozen 67,017.60 -- "
        "either the formula or something upstream of it has changed"
    )
    check("20 abstention three_way_stats(t_lo=t_hi=0.18) reproduces the frozen "
          "binary expected loss 67,017.60 exactly")


def test_21_ablation_full_row_reproduces_the_shipped_eval(run_a: dict) -> None:
    """The ablation's `full` row must equal `eval_report.json` exactly.

    It is built by rescoring from scratch rather than reusing the pipeline's
    candidates, precisely so this can be asserted. If the two disagree, then a
    difference between ablation rows is not attributable to the removed group --
    it could be anything the rescore path does differently -- and the whole table
    stops meaning what it claims.
    """
    import json

    abl = json.loads((run_a["dir"] / "ablations.json").read_text(encoding="utf-8"))
    full = next(r for r in abl["configurations"] if r["group"] == "full")
    shipped = run_a["eval"]["primary"]
    for key in ("tp", "fp", "tn", "fn", "precision", "recall", "f1",
                "false_positive_rate"):
        assert full["held_out"][key] == shipped[key], (
            f"ablation 'full' row disagrees with eval_report on {key}: "
            f"{full['held_out'][key]} vs {shipped[key]} -- the rescore path does "
            f"not reproduce the shipped scorer, so no row in this table is "
            f"attributable to its removed group"
        )
    assert full["threshold"] == run_a["eval"]["threshold"]
    check("21 ablation 'full' row reproduces eval_report.json exactly "
          f"(F1 {full['held_out']['f1']:.4f} @ {full['threshold']})")


def test_22_ablation_groups_partition_the_signals(run_a: dict) -> None:
    """Every signal in exactly one group, and the predicted `ip` no-op held.

    implementation_plan.md predicted before the run that ablating `ip` would come
    out byte-identical to the full model, because RISK-001 already set that
    weight to 0.0 and renormalising a zero changes nothing. A difference would
    have been a renormalisation bug, not a finding -- so it is asserted rather
    than admired.
    """
    import json

    from riskmesh.comparisons import ABLATION_GROUPS

    covered: list[str] = []
    for group in ABLATION_GROUPS.values():
        covered.extend(group)
    assert sorted(covered) == sorted(SIGNALS), (
        f"ABLATION_GROUPS does not partition SIGNALS: {sorted(covered)}"
    )

    abl = json.loads((run_a["dir"] / "ablations.json").read_text(encoding="utf-8"))
    groups = {r["group"] for r in abl["configurations"]}
    assert groups == {"full", *ABLATION_GROUPS}, f"missing ablation rows: {groups}"

    ip = next(r for r in abl["configurations"] if r["group"] == "ip")
    assert ip["weight_removed"] == 0.0, (
        f"ip_sharing carries weight {ip['weight_removed']} -- RISK-001 zeroed it, "
        f"so either the risk was reopened without updating this test or the "
        f"weights on disk are not the ones RISK-001 left behind"
    )
    assert ip["identical_to_full"], (
        "ablating ip_sharing changed the result, but its weight is 0.0 -- "
        "renormalising a zero must be a no-op. This is a bug in _renormalised, "
        "not a finding about the IP signal."
    )
    check(f"22 ablation groups partition all {len(SIGNALS)} signals; the "
          "predicted ip no-op holds exactly")


SWEPT_BASELINES = ("random", "shared_device_only", "shared_ip_only",
                   "transaction_level", "ring_score")


def test_23_baselines_cover_the_five_the_prd_names(run_a: dict) -> None:
    """All five value-swept PRD row-63 baselines present, and none fitted on test.

    The cutoff-fitting guard is asserted by calling `_freeze_cutoff` with test
    rows and requiring it to raise. A protocol that is merely followed by
    convention is one refactor from being broken silently.
    """
    import json

    from riskmesh.comparisons import _freeze_cutoff

    base = json.loads((run_a["dir"] / "baselines.json").read_text(encoding="utf-8"))
    names = [b["baseline"] for b in base["baselines"]]
    assert names[:5] == list(SWEPT_BASELINES), f"expected {SWEPT_BASELINES}, got {names[:5]}"

    for b in base["baselines"]:
        if b["baseline"] not in SWEPT_BASELINES:
            continue
        assert b["validation_components"] > 0
        assert b["held_out"]["tp"] + b["held_out"]["fp"] + b["held_out"]["tn"] \
            + b["held_out"]["fn"] > 0, f"{b['baseline']} read no held-out rows"

    _, _, _, _, _, cands = build(Config())
    test_rows = [c for c in cands if c.split == "test"]
    try:
        _freeze_cutoff(test_rows, {c.component_id: c.score for c in test_rows})
    except AssertionError:
        pass
    else:  # pragma: no cover - the guard is the point of the test
        raise AssertionError(
            "_freeze_cutoff accepted test candidates -- a baseline could be "
            "fitted on held-out data without anything complaining"
        )
    check("23 all five value-swept PRD baselines present and read once; "
          "_freeze_cutoff refuses test rows")


def test_24_shipped_scorer_is_not_re_swept_in_the_baseline_table(run_a: dict) -> None:
    """The `ring_score` row is the shipped freeze, not a re-swept variant.

    The four challengers sweep their cutoff over observed values, which is
    strictly finer than select_threshold()'s 0.01 grid. Granting the incumbent
    the same finer sweep would put a number on the Benchmark tab that differs
    from the one in eval_report.json for the same detector -- and would flatter
    it, since the finer sweep scored 0.8421 against the shipped 0.8000.
    """
    import json

    base = json.loads((run_a["dir"] / "baselines.json").read_text(encoding="utf-8"))
    ring = next(b for b in base["baselines"] if b["baseline"] == "ring_score")
    assert ring["cutoff"] == run_a["eval"]["threshold"], (
        f"baseline table reports the shipped scorer at cutoff {ring['cutoff']} "
        f"but it ships at {run_a['eval']['threshold']}"
    )
    assert ring["held_out"]["f1"] == run_a["eval"]["primary"]["f1"], (
        f"baseline table reports held-out F1 {ring['held_out']['f1']} for the "
        f"shipped scorer; eval_report says {run_a['eval']['primary']['f1']}"
    )
    check("24 baseline table reports the shipped scorer at its own frozen "
          f"threshold ({ring['cutoff']}, F1 {ring['held_out']['f1']:.4f})")


def test_25_baseline_table_has_seven_rows_tier2_and_tier3_reported(run_a: dict) -> None:
    """PRD baselines 6 and 7: both rows present, each sourced verbatim from
    its own frozen record (never refit or re-scored here).

    RM-H2: before the admission fix every XGBoost candidate was refused for
    separating the classes too well, so Tier 2 rendered as a refusal row.
    With the dataset check split from model admission, Tier 2 now has a
    winner and must report that winner's own held-out read. If a future run
    admits none, the explicit refusal row (G5) is still required.

    `tier1_reference` must be weight_policy.json's OWN held_out block, read
    at its own cost-selected threshold. Since the weight-search winner is now
    folded into the shipped scorer, that threshold and the shipped cutoff
    coincide, and when they do the two F1s must agree exactly.
    """
    import json

    base = json.loads((run_a["dir"] / "baselines.json").read_text(encoding="utf-8"))
    names = [b["baseline"] for b in base["baselines"]]
    assert names == list(SWEPT_BASELINES) + ["xgboost_scorer", "gnn_scorer"], names

    xg = json.loads(Path("experiments/xgboost_policy.json").read_text(encoding="utf-8"))
    gs = json.loads(Path("experiments/graphsage_policy.json").read_text(encoding="utf-8"))
    wp = json.loads(Path("experiments/weight_policy.json").read_text(encoding="utf-8"))

    tier2 = next(b for b in base["baselines"] if b["baseline"] == "xgboost_scorer")
    assert tier2["candidates_tried"] == len(xg["candidates"]) == 4
    assert set(tier2["refusal_reasons"]) == set(xg["infeasible"])
    if xg["winner"] is None:
        assert tier2["feasible"] is False
        assert tier2["held_out"] is None, "no feasible candidate means no held-out read"
        assert "refused" in tier2["status"] and "no held-out read" in tier2["status"]
    else:
        assert tier2["feasible"] is True
        assert tier2["winner"] == xg["winner"]
        assert tier2["held_out"]["threshold"] == xg["winner_threshold"]
        assert tier2["held_out"]["f1"] == xg["held_out"]["f1"]
        assert tier2["held_out"]["expected_loss"] == xg["held_out"]["expected_loss"]

    tier3 = next(b for b in base["baselines"] if b["baseline"] == "gnn_scorer")
    assert tier3["feasible"] is True
    assert tier3["winner"] == gs["winner"] == "G2_two_layer"
    assert tier3["held_out"]["threshold"] == gs["winner_threshold"]
    assert tier3["held_out"]["f1"] == gs["held_out"]["f1"]
    assert tier3["held_out"]["expected_loss"] == gs["held_out"]["expected_loss"]

    ref = tier3["tier1_reference"]
    assert ref["threshold"] == wp["held_out"]["threshold"] == wp["winner_threshold"], ref
    assert ref["f1"] == wp["held_out"]["f1"], ref
    assert ref["expected_loss"] == wp["held_out"]["expected_loss"], ref
    ring = next(b for b in base["baselines"] if b["baseline"] == "ring_score")
    if ref["threshold"] == ring["cutoff"]:
        assert ref["f1"] == ring["held_out"]["f1"], (ref, ring["held_out"])

    t2 = (f"Tier 2 winner {tier2['winner']} F1 {tier2['held_out']['f1']}"
          if tier2["feasible"] else "Tier 2 refused explicitly")
    check(f"25 baseline table carries all seven PRD baselines; {t2}; "
          f"Tier 3 winner {tier3['winner']} held-out F1 {tier3['held_out']['f1']} "
          f"@ {tier3['held_out']['threshold']} vs Tier 1 F1 {ref['f1']} @ "
          f"{ref['threshold']} (same-operating-point pair, loss "
          f"{tier3['held_out']['expected_loss']:,.2f} vs {ref['expected_loss']:,.2f})")


def test_26_threshold_sweep_has_six_columns_on_validation_only(run_a: dict) -> None:
    """PRD False-Positive Cost Model -> Threshold Analysis (Task 7b): a real
    sweep across the threshold grid, all six named columns on every row,
    computed on validation only (G2), with the shipped operating point marked.
    """
    import json
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from riskmesh.api import payloads
    from riskmesh.api.artifacts import Artifacts

    a = Artifacts(run_a["dir"])
    sweep = payloads.threshold_analysis(a)["sweep"]
    assert sweep["computed_on"] == "validation"
    assert sweep["n_components"] == len(a.in_split("validation"))
    required_cols = {"threshold", "precision", "recall", "false_positive_count",
                      "false_positive_rate", "false_negative_count",
                      "false_negative_rate", "manual_reviews",
                      "manual_review_rate", "expected_loss", "selected"}
    assert len(sweep["grid"]) == 101, len(sweep["grid"])
    for row in sweep["grid"]:
        assert required_cols <= set(row), required_cols - set(row)

    selected_rows = [r for r in sweep["grid"] if r["selected"]]
    assert len(selected_rows) == 1, selected_rows
    threshold_json = json.loads((run_a["dir"] / "threshold.json").read_text(encoding="utf-8"))
    assert selected_rows[0]["threshold"] == threshold_json["threshold"]

    # Ladder unchanged -- still four rows, still the only field the UI reads.
    ladder_names = [r["policy"] for r in payloads.threshold_analysis(a)["ladder"]]
    assert ladder_names == ["flag_nothing", "flag_everything", "binary", "three_way"]

    check(f"26 threshold sweep: {len(sweep['grid'])} rows on validation only, "
          f"all six PRD columns present, operating point {selected_rows[0]['threshold']} "
          f"marked; 4-row ladder unchanged")


def test_27_bootstrap_ci_reproducible_and_reported_honestly(run_a: dict, run_b: dict) -> None:
    """PRD Metric Uncertainty (Task 7c): bootstrap CIs for precision, recall,
    F1, false-positive rate, reproducible under a seed derived from cfg.seed,
    reported as percentile intervals even when wide (n=112 test components).
    """
    import json

    ci_a = json.loads((run_a["dir"] / "bootstrap_ci.json").read_text(encoding="utf-8"))
    ci_b = json.loads((run_b["dir"] / "bootstrap_ci.json").read_text(encoding="utf-8"))
    assert ci_a == ci_b, "bootstrap CI is not reproducible at a fixed seed"

    required = {"precision", "recall", "f1", "false_positive_rate"}
    assert set(ci_a["metrics"]) == required, ci_a["metrics"]
    for name, m in ci_a["metrics"].items():
        assert m["ci_low"] <= m["point_estimate"] <= m["ci_high"], (name, m)
        assert m["width"] == round(m["ci_high"] - m["ci_low"], 4)
    # Deliberately a literal: this catches a regression in component FORMATION
    # (e.g. a graph.py bug) that a config-fingerprint match cannot detect --
    # same justification as test_api.py's len(a.components) == 336 check.
    assert ci_a["n_components"] == 112, ci_a["n_components"]
    # Honesty check, not a tightness requirement: the PRD explicitly allows a
    # wide interval to be the finding at this sample size -- this asserts the
    # interval is reported (non-degenerate point-mass), not that it is narrow.
    assert ci_a["metrics"]["f1"]["width"] > 0.0, (
        "a zero-width interval at n=112 would suggest resampling never varied "
        "the sample -- almost certainly a bug, not a genuinely tight estimate"
    )

    check(f"27 bootstrap CI byte-identical across two runs at the same seed "
          f"({ci_a['n_resamples']} resamples); F1 {ci_a['metrics']['f1']['point_estimate']} "
          f"CI [{ci_a['metrics']['f1']['ci_low']}, {ci_a['metrics']['f1']['ci_high']}] "
          f"width {ci_a['metrics']['f1']['width']} reported as-is")


# --------------------------------------------------------------------------


def main() -> int:
    from riskmesh.__main__ import main as run_pipeline

    cfg = Config()
    tmp = Path(tempfile.mkdtemp(prefix="riskmesh_test_"))
    try:
        runs = []
        for i in ("a", "b"):
            d = tmp / i
            import contextlib
            import io

            with contextlib.redirect_stdout(io.StringIO()):
                res = run_pipeline(cfg, out=d)
            runs.append({"dir": d, "eval": res["eval"], "integrity": res["integrity"]})
        run_a, run_b = runs

        txns, labels, graph, scores, splits, cands = build(cfg)

        print(f"\nRiskMesh Tier 0 checks  (seed {cfg.seed}, config {cfg.fingerprint()})\n")
        print("correctness")
        test_01_determinism(cfg, run_a, run_b)
        test_01b_population_scale(cfg, txns)
        test_02_no_label_leakage(cfg, run_a)
        test_02b_ids_carry_no_label_information(txns, labels)
        test_03_split_isolation(cands)
        test_03b_five_ring_types_present_and_split_isolated(labels)
        test_03c_every_ring_type_yields_a_positive_candidate(cands, labels)
        test_03d_four_cluster_types_present_and_split_isolated(labels)
        test_03e_every_cluster_type_yields_a_candidate_component(cands, labels)
        test_04_split_assignment_agrees(splits)
        test_05_hygiene(cfg, txns, graph)
        test_06_hard_negatives_are_hard(txns, labels)
        test_06b_inverse_direction_signals(cfg, cands)

        print("\nnon-triviality (train + validation only)")
        test_07_to_11_non_triviality(cfg, cands)

        print("\npipeline verification")
        test_12_to_17_pipeline(cfg, run_a, cands, labels)
        test_18_reproducible_outputs(run_a, run_b)

        print("\nweight-search protocol (frozen, run, A_baseline retained)")
        test_19_dataset_check_is_separate_from_model_admission(cfg, cands)

        print("\nabstention protocol (binary-collapse invariant at t_lo=t_hi=0.18 -- "
              "a fixed regression-anchor threshold, independent of whatever band "
              "abstention_protocol.md currently freezes, see its SS8)")
        test_20_abstention_binary_collapse(cfg, cands)

        print("\nbaselines and ablation (PRD rows 63 and 70, frozen then run)")
        test_21_ablation_full_row_reproduces_the_shipped_eval(run_a)
        test_22_ablation_groups_partition_the_signals(run_a)
        test_23_baselines_cover_the_five_the_prd_names(run_a)
        test_24_shipped_scorer_is_not_re_swept_in_the_baseline_table(run_a)

        print("\nTask 7: XGBoost/GraphSAGE baseline rows, threshold sweep, bootstrap CI")
        test_25_baseline_table_has_seven_rows_tier2_and_tier3_reported(run_a)
        test_26_threshold_sweep_has_six_columns_on_validation_only(run_a)
        test_27_bootstrap_ci_reproducible_and_reported_honestly(run_a, run_b)

        print(f"\n{len(PASSED)}/{len(PASSED)} checks passed")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
