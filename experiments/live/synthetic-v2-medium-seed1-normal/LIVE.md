# Live run: synthetic-v2-medium-seed1-normal

Scorer `hand_weighted`, capacity `normal` (review rate 0.30), world fingerprint `0723363f9e2f17cd`, 73075 test-period transactions streamed.

**125 of 265 test rings caught live (47%)**, median 71.8 h from a ring's first transaction to the review that confirmed it. Per-event latency p95 **0.213 ms** (target: under 1000 ms).

## Latency per event (graph update + rescoring + queue)

| p50 | p95 | p99 | max | events |
|---|---|---|---|---|
| 0.072 ms | 0.213 ms | 0.271 ms | 195.81 ms | 73075 |

## Time to alert and to detection

Hours from a ring's first test-period transaction to the first moment a component covering it is an open alert, and to the end-of-day review that confirms it.

| | rings | median | p90 | max |
|---|---|---|---|---|
| alert | 196 | 31.6 h | 77.9 h | 131.9 h |
| detection | 125 | 71.8 h | 134.0 h | 143.9 h |

## Rings caught by type

| type | rings | caught |
|---|---|---|
| ato | 13 | 0 |
| device | 40 | 20 |
| hybrid | 40 | 39 |
| instrument | 40 | 14 |
| ip | 40 | 21 |
| mule_fanin | 13 | 0 |
| mule_fanout | 13 | 0 |
| refund | 40 | 11 |
| rotation | 13 | 12 |
| slow | 13 | 8 |

## Analyst queue

- Budget: 54 reviews a day (1075 training components x 0.30 spread over the test days); 324 reviews over 6 days, 100% of the budget used.
- Decisions: 314 confirmed, 10 cleared.
- Graph: 49 merges of multi-account components, 0 splits, 116 values turned hub after training.

## Drift

- Input drift: 0 of 6 days past a training-calibrated PSI line (18 training days).
- Worst: temporal_burst PSI 0.3403 on day 24 (0.74x its line).
- Outcome: mean confirm rate among reviews 0.9691.

| day | components | flagged signals | reviews | confirm rate |
|---|---|---|---|---|
| 24 | 935 | - | 54 | 0.9444 |
| 25 | 1156 | - | 54 | 1.0 |
| 26 | 1115 | - | 54 | 1.0 |
| 27 | 1183 | - | 54 | 1.0 |
| 28 | 1249 | - | 54 | 0.9815 |
| 29 | 1349 | - | 54 | 0.8889 |

Latency is wall-clock on the machine that recorded the run; every other number repeats exactly from the same world and settings.
