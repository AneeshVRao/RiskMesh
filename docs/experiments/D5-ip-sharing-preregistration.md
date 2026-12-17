# D5: does `ip_sharing` earn a weight? (pre-registration)

Written and committed on 2026-12-17, before any of the runs below. The commit
that adds this file comes before the commit that adds the results; `git log`
on this path is the proof of order.

## Background

`ip_sharing` has carried weight 0.00 since Tier 0 (RISK-001), when no ring
type shared an IP. Task 3 added the `ip` and `hybrid` ring types, but none of
the five frozen weight candidates (A to E) re-enabled the signal. On the
shipped seed, `ip`-type rings were the scorer's weakest type (1 of 4 caught at
the old threshold). `deferred_decisions.md` D5 asks for this to be tested,
not patched.

## Question

Does giving `ip_sharing` a non-zero weight in the hand-weighted scorer lower
expected loss, judged on validation data only?

## Candidates (fixed now, no others will be added)

Let `w` be the current shipped weights (`E_drop_temporal`, `ip_sharing` = 0).
For a share `x`, every weight is scaled by `(1 - x)` and `ip_sharing` gets
`x`, so the vector still sums to 1.

| detector | `x` |
|---|---|
| `hand_weighted` (control) | 0.00 |
| `hand_weighted:ip10` | 0.10 (the pre-RISK-001 value) |
| `hand_weighted:ip20` | 0.20 |

Secondary, for information only (does the signal carry anything a learned
model can use?): `xgboost` against `xgboost:no_ip_sharing`, the same detector
with the `ip_sharing` column removed.

## Protocol

- Datasets: `synthetic` (v1, small) and `synthetic-v2` (small), seeds 1 to 30.
- RiskMesh-Bench frozen-choice protocol as shipped in M1: thresholds chosen on
  validation at the analyst-capacity setting `normal`, test read once.
- Seeds the difficulty gate refuses are skipped for every detector alike.

## Primary outcome and decision rule

Primary outcome: validation expected loss relative to the control
(`hand_weighted`), per dataset and seed, averaged over both datasets and all
scored seeds (the roadmap section 6 rule).

A candidate is adopted only if both hold:

1. Its mean relative validation loss is below 0.98 (at least 2% better).
2. The paired 95% t-interval of (candidate minus control) validation expected
   loss, over the same pooled seeds, lies wholly below 0.

If both candidates pass, the one with the lower mean relative loss is
adopted. If neither passes, `ip_sharing` stays at 0, D5 is closed as "tested,
not adopted", and the result is reported as a negative finding.

Test-period numbers (overall ring recovery, `ip`-type and `hybrid`-type ring
recovery, F1) are secondary outcomes. They are reported whatever the decision,
and they cannot change it.

## What adoption would change

Adoption would change only the hand-weighted detector's weights in a new
frozen record. It would not change `Config.weights` in the same commit;
re-freezing the Tier 0 pipeline is a separate, reviewed step.
