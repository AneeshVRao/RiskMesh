# RiskMesh: a benchmark for coordinated fraud rings, and a live demo on top of it

This is the project write-up (roadmap milestone M7). It says what RiskMesh measures, how the
measurement is kept honest, what the results are, and where they are weak. Every number is read
from a file committed in this repository; the file is named next to it.

## 1. The problem

A fraud ring is not one bad transaction. It is a group of accounts tied together by what they
share: a phone, a card, an IP address, a burst of payments at one merchant on one afternoon.
Transaction-level models see each payment alone and miss the group. Graph methods see the group,
but the honest lookalikes have the same shape: a household shares a device, a home IP and often a
card; an office shares an IP and a pool of laptops; a festival crowd shares one venue IP and one
shop for two days.

RiskMesh builds a graph over accounts and the devices, IPs and payment instruments they use, takes
connected components as candidate rings, and asks one question of every detector: **with a fixed
amount of analyst time, how many rings does it put in front of an analyst?** Nothing is ever
blocked automatically; the output is a ranked review queue.

## 2. The benchmark (RiskMesh-Bench)

`python -m riskmesh.bench --seeds 30` runs every detector through one protocol on seeds 1-30.

**Splits.** Each world covers 30 days: 18 training days, 6 validation days, 6 test days. Rings
never straddle a split, and a ring burst that starts late on a period's last day is clamped to that
period (a leak found and fixed in M3).

**Nothing is fitted on test, and nothing on test reaches a detector.**
- Degree caps (which devices or IPs are too common to mean anything) are decided on the training
  window only.
- Detectors get a label-free view of the data. Labels exist only in the evaluator.
- A detector that tunes itself does so on an inner split of the training components, so its
  validation loss is not flattered when the ship rule compares it with untuned detectors.
- The review threshold is chosen on validation and written to disk before test is read. No refit
  after the threshold is frozen.

**Analyst capacity, not a score cutoff, sets the operating point.** `tight` means the team can
review 20% of validation components, `normal` 30% (the default), `generous` 50%. The threshold is
whatever puts that share of validation components in the queue.

**Primary metric: ring recovery.** A ring counts as recovered when reviewed components cover at
least half of its accounts. PR-AUC is reported beside it.

**Admission gate.** Before a seed is scored, a dataset check refuses worlds that are trivially
separable (seed 9 of the small world is refused, so it reports 29 seeds). A detector refused by
its own checks on even one seed is never shipped.

**Ship rule.** Lowest mean validation expected loss; ties go to the simpler model. The registry
(`registry/REGISTRY.md`, built by `python -m riskmesh.registry`) records which detector is shipped
for each world and capacity, why it won, and why the others were refused.

## 3. Datasets

| World | What it is | Status |
|---|---|---|
| `synthetic` | The original simulator: five ring types and four legitimate cluster types (household, office, hostel, retail convergence) | 30 seeds |
| `synthetic-medium` | The same world at 10 times the size | 30 seeds |
| `synthetic-v2-medium` | Ten ring types (adds mule fan-out and fan-in, account takeover, slow rings, device and IP rotation) and festival-crowd decoys | 30 seeds |
| `synthetic-drift-medium` | v2 where test-period rings hide their tells: less sharing, fewer bursts, normal refund and failure rates | 30 seeds |
| IBM AML (HI/LI-Small) | Altman et al., NeurIPS 2023 | adapter and fixture tests done; the files need a Kaggle account, so no result yet |
| Elliptic2 | Labelled Bitcoin subgraphs, official 70/10/20 split | adapter and fixture tests done; files need a manual download, so no result yet |

Data cards: `docs/cards/data/`.

## 4. Detectors

- **Baselines:** random review, one-signal rules (`single:device_sharing`), a transaction-level
  model that ignores the graph, and the hand-weighted scorer (eight explainable signals with fixed
  weights; the original buildathon scorer).
- **Learned on component features:** logistic regression, XGBoost.
- **Graph models (M4):** `edge_sgc` (simplified graph convolution over typed device, IP and
  instrument edges, pooled per component into a logistic model) and `subgraph_wl`
  (Weisfeiler-Lehman label histograms into XGBoost), each with ablations.

## 5. Results

Ring recovery at `normal` capacity, mean over seeds 1-30 with 95% intervals
(`experiments/bench/COMBINED.md`):

| Detector | synthetic | synthetic-medium | synthetic-v2-medium | synthetic-drift-medium |
|---|---|---|---|---|
| random | 21.7 [19.6, 23.8] | 20.9 [19.8, 22.1] | 22.5 [21.5, 23.6] | 21.9 [20.9, 22.9] |
| transaction_level | 61.0 [58.2, 63.8] | 63.6 [62.6, 64.6] | 63.5 [62.7, 64.3] | 57.1 [56.0, 58.1] |
| hand_weighted | 64.1 [61.3, 67.0] | 67.5 [66.5, 68.4] | 66.5 [65.4, 67.6] | 48.4 [46.0, 50.8] |
| xgboost | 66.6 [63.3, 69.8] | 74.4 [73.6, 75.1] | 78.0 [77.2, 78.8] | 58.3 [57.0, 59.5] |
| subgraph_wl | 58.3 [54.7, 61.9] | 64.0 [62.8, 65.1] | 67.5 [66.4, 68.5] | 67.5 [66.3, 68.6] |
| **edge_sgc (shipped)** | **71.4 [68.7, 74.0]** | **75.0 [74.3, 75.7]** | **80.7 [80.1, 81.3]** | **65.0 [63.6, 66.5]** |

Seed-paired, edge_sgc beats XGBoost by 4.8 points on the small world, 0.7 on synthetic-medium,
2.7 on v2-medium and 6.8 under drift (`docs/findings/M4-findings.md`). The ship rule picks edge_sgc
on all four worlds at normal capacity. Its largest gain is on account-takeover rings on
v2-medium: 100% against 68% for XGBoost and 16% for the hand-weighted scorer, which does worse
than random review (25%) there because a taken-over account has a long, clean history.

### What the results do not show

1. **No real-data result.** Both real datasets wait on manual downloads. Every number above is
   from a simulator this project wrote, and a simulator rewards the signals its author thought of.
2. **Under drift at tight capacity every learned model collapses.** edge_sgc 19.7%, XGBoost
   14.3%, against 28.8% for the hand-weighted scorer and 52.7% for the WL model. The ranking is
   still good (edge_sgc PR-AUC 0.945); the threshold, fixed before the drift, fills only about a
   quarter of the review budget. The live demo's daily top-k queue is the fix for that, and
   Section 6 shows it working.
3. **At generous capacity the graph model adds almost nothing**, and on the small world most of
   its gain over XGBoost comes from richer features, not from message passing.
4. **The WL model loses to XGBoost on every undrifted world.**
5. **A pre-registered change failed.** Giving the IP-sharing signal weight (decision D5) made
   validation loss 57% to 111% worse, so it was not adopted
   (`docs/experiments/D5-ip-sharing-results.md`).
6. **The original buildathon scorer was not what it claimed.** The audit that started this
   roadmap found a model-admission gate that kept out a better model (XGBoost beat the shipped
   scorer on all 31 seeds it checked) and ring names written into entity ids; both were
   fixed before any of the numbers above were produced. History:
   `docs/reference/buildathon-v1.md`.

## 6. The live demo (M6)

`python -m riskmesh.live` replays a world's transactions in time order. The graph is updated as each
transaction arrives with a merge-only union-find; a device or IP that becomes a hub after training
is cut and only its component rebuilt. Only changed components are rescored. At the end of each
day the analyst reviews the day's top-k open alerts, with k set from the training window; each
decision becomes a label a day later. A drift panel compares each test day's signals with the
training days and tracks the analyst's confirm rate.

On `synthetic-v2-medium`, seed 1, normal capacity (`experiments/live/`):

| Live scorer | Rings caught | Median time to detection | Latency per transaction (p95) |
|---|---|---|---|
| hand-weighted | 132 of 265 | 83.3 h | 0.22 ms |
| shipped edge_sgc | 147 of 265 | 71.4 h | 2.15 ms |

The roadmap's target was under 1 s per event. The weak points, in full in
`docs/findings/M6-findings.md`: detection is limited by the queue (first alerts come after a median
31.6 h, detection after 83.3 h); input drift barely registers on the adversarial drift world
(1 day flagged) while the confirm rate falls from 91% to 75%; the daily budget rule was redefined
after the first run; an independent review found a bug that lost alert history when a component
changed its id, and the numbers above are from after the fix.

## 7. Running it like a production model (M5)

- Every benchmark run writes `out/runs/<id>/run.json`: git commit, library versions, settings,
  metrics and a hash of every file it wrote.
- The registry is rebuilt from the committed results, and `--check` fails CI if it is stale or a
  ship verdict was edited by hand.
- `python -m riskmesh.bench.gate` reruns the shipped model on 30 seeds and fails CI if ring
  recovery drops by more than a point or PR-AUC by more than 0.01. A deliberately weakened model
  failed it on GitHub (run 50179205680).
- CI runs the zero-dependency core and its tests on Python 3.10 to 3.13 with nothing installed,
  the full suite on 3.12 and 3.13, and the console build.

## 8. Reproduce

```bash
python -m riskmesh                                   # original pipeline, standard library only
pip install -r requirements.txt
python -m riskmesh.bench --seeds 30                  # the leaderboard for one world
python -m riskmesh.bench.combined                    # one table across worlds
python -m riskmesh.registry --check                  # registry matches the results
python -m riskmesh.bench.gate                        # the CI regression gate
python -m riskmesh.live --model shipped              # a recorded live run
python -m pytest -q
```

## 9. What is left

- Real-data columns: download IBM AML HI-Small and LI-Small into `data/ibm_aml/` and Elliptic2 into
  `data/elliptic2/`, then run `--dataset ibm-aml-hi-small` and `--dataset elliptic2`.
- A broker-fed live mode (needs Docker); the engine already takes any time-ordered stream.
- Publishing: a PyPI release, a blog post and a hosted demo are prepared only after the owner says
  yes.
