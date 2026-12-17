# Live run: synthetic-drift-medium-seed1-normal

Scorer `hand_weighted`, capacity `normal` (review rate 0.30), world fingerprint `c56c7f8a316f34bf`, 71749 test-period transactions streamed.

**86 of 265 test rings caught live (32%)**, median 71.3 h from a ring's first transaction to the review that confirmed it. Per-event latency p95 **0.211 ms** (target: under 1000 ms).

## Latency per event (graph update + rescoring + queue)

| p50 | p95 | p99 | max | events |
|---|---|---|---|---|
| 0.067 ms | 0.211 ms | 0.271 ms | 4.698 ms | 71749 |

## Time to alert and to detection

Hours from a ring's first test-period transaction to the first moment a component covering it is an open alert, and to the end-of-day review that confirms it.

| | rings | median | p90 | max |
|---|---|---|---|---|
| alert | 163 | 58.8 h | 107.4 h | 135.1 h |
| detection | 86 | 71.3 h | 112.0 h | 138.0 h |

## Rings caught by type

| type | rings | caught |
|---|---|---|
| ato | 13 | 0 |
| device | 40 | 12 |
| hybrid | 40 | 38 |
| instrument | 40 | 15 |
| ip | 40 | 2 |
| mule_fanin | 13 | 0 |
| mule_fanout | 13 | 1 |
| refund | 40 | 1 |
| rotation | 13 | 10 |
| slow | 13 | 7 |

## Analyst queue

- Budget: 54 reviews a day (1069 training components x 0.30 spread over the test days); 324 reviews over 6 days, 100% of the budget used.
- Decisions: 247 confirmed, 77 cleared.
- Graph: 75 merges of multi-account components, 0 splits, 120 values turned hub after training.

## Drift

- Input drift: 2 of 6 days past a training-calibrated PSI line (18 training days); days 24, 25.
- Worst: temporal_burst PSI 0.53 on day 24 (1.79x its line).
- Outcome: mean confirm rate among reviews 0.7623.

| day | components | flagged signals | reviews | confirm rate |
|---|---|---|---|---|
| 24 | 879 | temporal_burst | 54 | 0.537 |
| 25 | 1126 | temporal_burst | 54 | 0.8519 |
| 26 | 1091 | - | 54 | 0.8519 |
| 27 | 1181 | - | 54 | 0.8333 |
| 28 | 1252 | - | 54 | 0.8333 |
| 29 | 1358 | - | 54 | 0.6667 |

Latency is wall-clock on the machine that recorded the run; every other number repeats exactly from the same world and settings.
