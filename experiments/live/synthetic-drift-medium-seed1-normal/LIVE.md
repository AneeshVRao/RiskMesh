# Live run: synthetic-drift-medium-seed1-normal

Scorer `hand_weighted`, capacity `normal` (review rate 0.30), world fingerprint `c56c7f8a316f34bf`, 71749 test-period transactions streamed.

**88 of 265 test rings caught live (33%)**, median 70.0 h from a ring's first transaction to the review that confirmed it. Per-event latency p95 **0.209 ms** (target: under 1000 ms).

## Latency per event (graph update + rescoring + queue)

| p50 | p95 | p99 | max | events |
|---|---|---|---|---|
| 0.068 ms | 0.209 ms | 0.265 ms | 204.622 ms | 71749 |

## Time to alert and to detection

Hours from a ring's first test-period transaction to the first moment a component covering it is an open alert, and to the end-of-day review that confirms it.

| | rings | median | p90 | max |
|---|---|---|---|---|
| alert | 163 | 58.8 h | 107.4 h | 135.1 h |
| detection | 88 | 70.0 h | 112.5 h | 138.0 h |

## Rings caught by type

| type | rings | caught |
|---|---|---|
| ato | 13 | 0 |
| device | 40 | 12 |
| hybrid | 40 | 38 |
| instrument | 40 | 18 |
| ip | 40 | 2 |
| mule_fanin | 13 | 0 |
| mule_fanout | 13 | 0 |
| refund | 40 | 1 |
| rotation | 13 | 10 |
| slow | 13 | 7 |

## Analyst queue

- Budget: 54 reviews a day (1069 training components x 0.30 spread over the test days); 324 reviews over 6 days, 100% of the budget used.
- Decisions: 242 confirmed, 82 cleared.
- Graph: 75 merges of multi-account components, 0 splits, 120 values turned hub after training.

## Drift

- Input drift: 1 of 6 days past a training-calibrated PSI line (18 training days); days 24.
- Worst: temporal_burst PSI 0.5418 on day 24 (1.83x its line).
- Outcome: mean confirm rate among reviews 0.7469.

| day | components | flagged signals | reviews | confirm rate |
|---|---|---|---|---|
| 24 | 724 | temporal_burst | 54 | 0.5741 |
| 25 | 960 | - | 54 | 0.8333 |
| 26 | 1046 | - | 54 | 0.8519 |
| 27 | 1148 | - | 54 | 0.8148 |
| 28 | 1228 | - | 54 | 0.7963 |
| 29 | 1344 | - | 54 | 0.6111 |

Latency is wall-clock on the machine that recorded the run; every other number repeats exactly from the same world and settings.
