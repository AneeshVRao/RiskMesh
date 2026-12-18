# M6 findings: RiskMesh live

Roadmap milestone M6: replay the transaction stream, keep the shared-infrastructure graph up to
date as each transaction arrives, score only what changed, and work a daily analyst queue.
Recorded runs are in `experiments/live/` (`python -m riskmesh.live`), one folder per run with
`summary.json`, `events.jsonl`, `rings.json` and `LIVE.md`. The console's Live page plays them
back day by day.

Acceptance (VISION, M6): "a recorded run where rings appear and are caught live, with latency
and time-to-detection numbers." Met: on `synthetic-v2-medium` seed 1, 132 of 265 test-period rings
are caught live by the hand-weighted scorer and 147 by the shipped graph model, at 0.22 ms and
2.15 ms per transaction (p95) against the 1 s target, with time to detection reported per ring.

## How a run works

1. **Warm start.** Training and validation transactions go into the graph with no alerts. At the
   end of training the run fixes, from the training window only: the degree caps, the alert line
   (the training score quantile at 1 minus the review rate), the daily review budget and the drift
   reference. The shipped graph model is fitted at the same moment, on the live graph's own
   training components.
2. **Stream.** Each test-period transaction updates the graph and rescores only the components it
   changed. A component is an open alert while its score is at or above the line and it holds an
   account no review has seen.
3. **Review.** At the end of each day the analyst takes the k highest-scoring open alerts. The
   simulated analyst applies the benchmark's positive rule; each decision is logged as a label that
   becomes available a day later. A ring counts as caught when a confirmed review covers at least
   half of its members (the batch coverage rule).

## Negative results first

1. **The first recorded numbers were wrong.** The independent review found that when a lone
   account with a smaller id joined a component, the component took a new id and the queue kept
   its alert under the old one. 567 such renames happened in the v2-medium test period; 50 of
   324 reviews went to stale ids and 20 were same-day duplicates. Fixed (`Change.renamed`, state
   moved to the new id, and `_review` now refuses a stale id). Corrected v2-medium figures: 132
   rings caught, not 125; median time to detection 83.3 h, not 71.8 h. Every number in this file
   is from the corrected runs.
2. **The daily budget was redefined after seeing a result.** The plan set
   `k = ceil(rate x training components / train_days)`. On the shipped seed that gave k = 2 per
   day, 12 reviews over the test period and 6 of 20 rings, against about 34 reviews that the batch
   protocol makes (30% of the test components). The training period is 18 days but holds about as
   many components as the 6-day test period, so dividing by training days starves the queue. The
   rule now divides by test days (k = 5 per day, 30 reviews, 14 of 20 rings). This is the better
   definition, but it was chosen after the first run, so treat the live ring counts as
   post hoc in that one respect.
3. **Input drift does not see the adversarial drift.** In `synthetic-drift-medium`, test-period
   rings copy background behaviour. The drift panel's per-signal PSI flags 1 of 6 days there and
   0 of 6 on the undrifted v2 world, so the inputs barely move. What moves is the outcome: the
   analyst's confirm rate averages 75% under drift against 91% without it (57% on the first drift
   day). The pre-registered expectation "the drift world flags more days" holds only by one day
   and is not a useful alarm; the confirm rate is.
4. **A fixed PSI line of 0.25 is useless here.** In the first M6 run it flagged every test day in
   the plain world as well as the drift world: with about a hundred components a day, ordinary
   day-to-day noise and the mix of active rings already pass it. Lines are now calibrated per
   signal as the largest PSI any one training day shows against the other training days. Eight
   signals are tested every day with no correction for that, so a flagged day on its own is weak
   evidence; the drift-world flag on day 24 came from one signal (temporal burst).
5. **Detection is limited by the queue, not by scoring.** Rings get their first alert after a
   median 31.6 h (v2-medium) but are caught after 83.3 h: the queue holds 161 to 296 open alerts
   at review time against 54 reviews a day.
6. **Some ring types are almost never caught live by the hand-weighted scorer.** On v2-medium:
   account takeover 0 of 13, mule fan-in 0 of 13, mule fan-out 1 of 13, refund 11 of 40. The graph
   model catches all 13 account-takeover rings and 6 of 13 fan-in rings, but still no fan-out.
7. **No recorded run cut a component in two.** Live hubs appear (116 on v2-medium, 120 under
   drift), but none of their cuts split a component in these runs, so the split path is exercised
   only by the unit test (`tests/test_live.py` test 13).
8. **No broker mode.** The plan's optional Kafka-compatible broker needs Docker, which the build
   sandbox does not have. `LiveRun` takes any time-ordered list of transactions, so a consumer
   can feed it without changes.

## Results

`synthetic-v2-medium`, seed 1, normal capacity (30% review rate, k = 54 per day, 324 reviews):

| Scorer | Rings caught | Time to first alert (median) | Time to detection (median) | Confirmed / cleared | Latency p95 |
|---|---|---|---|---|---|
| hand_weighted | 132 / 265 | 31.6 h | 83.3 h | 295 / 29 | 0.22 ms |
| shipped:edge_sgc | 147 / 265 | 35.3 h | 71.4 h | 311 / 13 | 2.15 ms |

The worst single transaction took 236 ms (hand-weighted) and 286 ms (graph model): a hub cut or
a large merge.

`synthetic-drift-medium`, seed 1, hand-weighted: 88 of 265 rings, confirm rate 75%, 1 day flagged
for input drift (temporal burst on day 24). IP-sharing rings fall from 24 of 40 to 2 of 40 and
refund rings from 11 to 1.

Shipped seed (`synthetic`, seed 1): hand-weighted 14 of 20 rings, graph model 15 of 20,
k = 5 per day.

Earlier versions of this branch reported the graph model as worse live (116 vs 125). That came
from the rename bug and from fitting the model on the batch benchmark's subgraphs, which were
built over the whole window, test period included. The model is now fitted on the training
window as the stream sees it.

## What is hidden from the console

The event log carries no ring labels. The simulated analyst is never wrong, so a review's decision
is exactly that component's ground truth; it is dropped from the Live page's data unless the API
runs with `RISKMESH_SHOW_LABELS=1`, together with the ring overlay and per-ring timings. Daily
aggregates (confirm rate, confirmed and cleared counts) stay, as the benchmark's aggregate metrics
do.

## Explain-back

**How do you update connected components as transactions arrive, and what happens when two rings
merge?**

Each account is a node in a union-find structure. When a transaction is the account's
`min_edge_txns`-th use of a device, IP or instrument value, the account is joined to the other
accounts already linked through that value. A join finds both roots (with path compression) and
attaches the root with the larger name to the smaller, so a component's id is always its smallest
account and a join costs almost nothing. Only components a transaction touched are rescored.

When two rings merge, the smaller id survives. Everything the queue knew about the absorbed id
moves to the survivor: which accounts were already reviewed, the earliest alert time, and whether
an alert was open, so the merged component is one queue entry and does not alert twice. The same
happens when a lone account with a smaller id joins (a rename). If a later review confirms the
merged component, every ring it covers by at least half its members is caught.

Union-find cannot split, and hubs make splits necessary: a value that passes its degree cap after
training was never in the training caps. When that happens the value is marked a hub and only the
one component it sat in is rebuilt from its members' remaining links. The pieces keep the reviewed
accounts and alert time of the component they came from, so they do not reopen unless they gain an
account nobody has reviewed.
