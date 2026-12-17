# D5: does `ip_sharing` earn a weight? (results)

Pre-registration: [D5-ip-sharing-preregistration.md](D5-ip-sharing-preregistration.md),
committed (b931708) before these runs. Run on 2026-12-17. The synthetic-v2 half was re-run after the code review
fixed three typologies (rotation, fan-in, festival); the numbers below are from
that re-run, and the decision was the same before and after.

## Decision: not adopted. `ip_sharing` stays at weight 0. D5 is closed.

Neither candidate meets the pre-registered rule. Both make validation
expected loss worse, by a wide and clear margin:

| candidate | pooled seeds | mean relative validation loss | paired difference in validation loss (95% interval) | passes? |
|---|---|---|---|---|
| `hand_weighted:ip10` | 59 | 1.57 | +100,698 [+81,614, +119,782] | no |
| `hand_weighted:ip20` | 59 | 2.11 | +200,405 [+174,308, +226,502] | no |

Rule: adopt only if the mean relative loss is below 0.98 and the interval lies
wholly below 0. Pooled seeds are `synthetic` seeds 1 to 30 (seed 9 refused by
the difficulty gate for every detector) and `synthetic-v2` seeds 1 to 30, at
capacity `normal`.

## Secondary outcomes (reported, did not affect the decision)

Test-period numbers, mean over seeds, candidate versus control:

| dataset | detector | ring recovery | F1 | `ip` rings caught | `hybrid` rings caught |
|---|---|---|---|---|---|
| synthetic | control (`hand_weighted`) | 64.1% | 0.819 | 101/116 | 109/116 |
| synthetic | `ip10` | 60.7% | 0.748 | 101/116 | 108/116 |
| synthetic | `ip20` | 57.8% | 0.671 | 103/116 | 108/116 |
| synthetic-v2 | control | 64.4% | 0.804 | 104/120 | 113/120 |
| synthetic-v2 | `ip10` | 59.1% | 0.724 | 105/120 | 112/120 |
| synthetic-v2 | `ip20` | 54.9% | 0.658 | 107/120 | 112/120 |

## What we learned

1. **The original D5 worry was a small-sample artefact.** On the one shipped
   seed, at the old threshold, `ip` rings were caught 1 time in 4. Over 29
   seeds at the capacity-based threshold, the control already catches 87% of
   `ip` rings (101/116). The weak types are `refund` (24%) and `instrument`
   (41%), not `ip`.
2. **A linear `ip_sharing` weight mostly adds false positives.** Offices
   and hostels share an IP by construction, so the weight lifts them along
   with rings: F1 drops by 0.07 to 0.16, and at most 3 more `ip` rings are
   caught out of 116 or 120.
3. **Whether a learned model needs the signal is unclear.** Removing
   `ip_sharing` from XGBoost raises its validation loss by 12% on average
   (mean relative loss 1.12), but the paired interval crosses zero
   (+15,486 [-1,367, +32,340]), and on test the ablated model recovers about
   as many rings. This was a secondary, information-only comparison; it does
   not support keeping or dropping the column from XGBoost.

## Files

- `experiments/d5/synthetic/` and `experiments/d5/synthetic-v2/`: results and
  leaderboards from `python -m riskmesh.bench --dataset <name> --seeds 30
  --detectors hand_weighted,hand_weighted:ip10,hand_weighted:ip20,xgboost,xgboost:no_ip_sharing
  --capacities normal --out experiments/d5`.
- `experiments/d5/d5_decision_inputs.json`: the numbers above, computed from
  those results.
