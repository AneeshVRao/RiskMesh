# Live run: synthetic-v2-medium-seed1-normal-shipped

Scorer `shipped:edge_sgc`, capacity `normal` (review rate 0.30), world fingerprint `0723363f9e2f17cd`, 73075 test-period transactions streamed.

**147 of 265 test rings caught live (55%)**, median 71.4 h from a ring's first transaction to the review that confirmed it. Per-event latency p95 **2.15 ms** (target: under 1000 ms).

## Latency per event (graph update + rescoring + queue)

| p50 | p95 | p99 | max | events |
|---|---|---|---|---|
| 1.561 ms | 2.15 ms | 2.704 ms | 286.308 ms | 73075 |

## Time to alert and to detection

Hours from a ring's first test-period transaction to the first moment a component covering it is an open alert, and to the end-of-day review that confirms it.

| | rings | median | p90 | max |
|---|---|---|---|---|
| alert | 216 | 35.3 h | 82.3 h | 131.9 h |
| detection | 147 | 71.4 h | 135.5 h | 143.9 h |

## Rings caught by type

| type | rings | caught |
|---|---|---|
| ato | 13 | 13 |
| device | 40 | 17 |
| hybrid | 40 | 38 |
| instrument | 40 | 11 |
| ip | 40 | 32 |
| mule_fanin | 13 | 6 |
| mule_fanout | 13 | 0 |
| refund | 40 | 11 |
| rotation | 13 | 13 |
| slow | 13 | 6 |

## Analyst queue

- Budget: 54 reviews a day (1075 training components x 0.30 spread over the test days); 324 reviews over 6 days, 100% of the budget used.
- Decisions: 311 confirmed, 13 cleared.
- Graph: 49 merges of multi-account components, 0 splits, 116 values turned hub after training.

## Drift

- Input drift: 0 of 6 days past a training-calibrated PSI line (18 training days).
- Worst: temporal_burst PSI 0.3338 on day 24 (0.73x its line).
- Outcome: mean confirm rate among reviews 0.9599.

| day | components | flagged signals | reviews | confirm rate |
|---|---|---|---|---|
| 24 | 760 | - | 54 | 0.7963 |
| 25 | 977 | - | 54 | 0.963 |
| 26 | 1056 | - | 54 | 1.0 |
| 27 | 1146 | - | 54 | 1.0 |
| 28 | 1229 | - | 54 | 1.0 |
| 29 | 1338 | - | 54 | 1.0 |

Latency is wall-clock on the machine that recorded the run; every other number repeats exactly from the same world and settings.
