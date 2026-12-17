# M4 findings: graph models on RiskMesh-Bench

Roadmap milestone M4 (Elliptic2 adapter, an edge-aware graph model, a subgraph model, ablations).
All numbers are 30 seeds per world, test-period ring recovery unless stated, read from
`experiments/bench/COMBINED.md` (built by `python -m riskmesh.bench.combined`). Paired differences
compare two detectors on the same seeds; an interval that crosses 0 is not a difference.

Worlds: `synthetic` (the v1 world, small), `synthetic-medium` (v1 at 10x), `synthetic-v2-medium`
(ten ring types plus festival decoys) and `synthetic-drift-medium` (v2 where test-period rings hide
their tells). Capacities: tight = review at most 20% of validation components, normal = 30%,
generous = 50%.

## Negative results first

1. **No real-data result yet.** Elliptic2 and IBM AML have adapters and fixture tests, but both
   wait on files that need a manual download. The cross-dataset table therefore has four synthetic
   columns and no real one. The Elliptic2 fixture run (CI) is a file-format check: every detector
   scores near 100% there, which says nothing about Elliptic2.
2. **Under drift at tight capacity every learned model collapses, and the graph model with it.**
   On `synthetic-drift-medium` at tight capacity: edge_sgc 19.7%, XGBoost 14.3%, logistic
   regression 14.8%, against 28.8% for the hand-weighted scorer and 52.7% for the WL subgraph model.
   The cause is the threshold, not the ranking: edge_sgc still has the best PR-AUC on that world
   (0.945), but its threshold, chosen on pre-drift validation days, flags only 5.2% of test
   components against a 20% budget. Drifted rings score lower, so a fixed score cutoff leaves
   review capacity unused. A rank cutoff ("review the top 20% each day") would not have this
   problem; that is a protocol change and is logged for M6 rather than slipped in here.
3. **The WL subgraph model loses to XGBoost everywhere except under drift.** At normal capacity it
   is 8.3 to 10.5 points behind XGBoost on the three undrifted worlds (0-30-0 on both medium
   worlds). Structure alone (WL without node features) is weak on the small world (28.3%) and
   only a few points behind full WL at medium scale.
4. **At generous capacity the graph model adds almost nothing.** edge_sgc minus XGBoost is +0.2
   (interval crosses 0) on the small world, -1.3 (crosses 0) under drift, and +0.6 on the two
   medium worlds. With half the components reviewed, the easy rings are caught by everyone.
5. **On the small world the gain is mostly richer features, not message passing.** edge_sgc beats
   XGBoost by 4.8 points [1.6, 8.0], but the pooled-only ablation (same per-account and edge
   features, no propagation) already gets 3.4 of them; propagation adds 1.4 [-0.7, 3.5], which is
   not a difference at 29 seeds. (At medium scale this changes; see below.)
6. **The first version saturated.** Logistic scores of 0.99+ for most positives made the tight
   threshold land inside one tied block, and edge_sgc fell to 51.8% at medium tight capacity
   against XGBoost's 64.3%. Scores are now squashed by the arctangent of the decision value over
   its training spread, which keeps the order and spreads the top; the rerun gives 64.6% against
   64.3%. The fixed defaults (2 hops, typed edges, L2 strength 1.0) were chosen before the first
   run and never tuned, but they were not formally pre-registered.
7. **Typed edges are not uniformly better.** Keeping device, IP and instrument edges apart helps
   at normal capacity on every world (+0.8 to +4.9 points) but hurts under drift at tight and
   generous capacity (-2.5 and -6.5), where the untyped and pooled ablations are better.

## What did work

- **At normal capacity the edge-aware graph model (edge_sgc) beats XGBoost on all four worlds**,
  and the validation-loss rule ships it on all four:

  | world | edge_sgc | XGBoost | paired difference | wins-losses-ties |
  |---|---|---|---|---|
  | synthetic | 71.4 | 66.6 | +4.8 [+1.6, +8.0] | 18-3-8 |
  | synthetic-medium | 75.0 | 74.4 | +0.7 [+0.3, +1.0] | 17-4-9 |
  | synthetic-v2-medium | 80.7 | 78.0 | +2.7 [+2.2, +3.2] | 28-0-2 |
  | synthetic-drift-medium | 65.0 | 58.3 | +6.8 [+5.3, +8.3] | 29-1-0 |

- **At medium scale the gain is propagation, not features.** The pooled-only ablation ties
  XGBoost on the two undrifted medium worlds (-0.6 and -0.0); propagating neighbour features
  adds +1.3 [+0.8, +1.7] and +2.7 [+2.2, +3.2]. Under drift at normal capacity propagation adds
  +9.0 points (30-0-0).
- **Account-takeover rings are where neighbours matter most.** On `synthetic-v2-medium` at normal
  capacity edge_sgc recovers 100% of account-takeover rings against 68% for XGBoost, 87% for the
  pooled-only ablation and 16% for the hand-weighted scorer. It also recovers 99% of slow rings
  against 89%. Under drift it keeps 98% of takeover rings (XGBoost 66%).
- **edge_sgc has the best PR-AUC on every world and capacity** (0.945 to 0.997).
- **The WL subgraph model is the one that survives drift.** It wins against XGBoost at every
  capacity on the drifted world (+38.4 tight, +9.2 normal, +6.4 generous; 30-0-0 at normal),
  and holds 94% of IP-sharing rings there while edge_sgc drops to 37% and XGBoost to 22%.
  It scores the shape of a component, which drift does not hide, rather than refund and failure
  rates, which drift does.
- **The checks against fooling ourselves hold.** With shuffled training labels, edge_sgc's test
  PR-AUC is only +0.023 above the base rate (`tests/test_model_zoo.py`, check 08). The
  hand-weighted, logistic and XGBoost numbers reproduce the earlier leaderboards exactly.

## Explain-back: when does a graph model beat XGBoost on graph-derived features here, and why?

It wins when ring members look ordinary on their own and the evidence sits in who they share a
device, IP or card with. A taken-over account has a long, clean history, so its own features (and
XGBoost's component-level summaries) look honest; after two rounds of averaging over shared-device
edges it carries the ring's signal. That is why the gap is largest on account-takeover and slow
rings and under drift, where per-account tells are hidden but the sharing pattern is not. It does
not win when the rings are easy enough that everyone catches them (generous capacity), and on a
small world the richer per-account inputs explain most of the gain, not the propagation. Under
drift at tight capacity it loses like every other learned model, because its frozen score cutoff
no longer matches the drifted score distribution; that is a thresholding problem, not a
ranking problem.

## What the models are

- `edge_sgc`: simplified graph convolution. Per-account features plus the mean of incident edge
  features, propagated two hops over a row-normalised adjacency per edge type (device, IP,
  instrument), then mean and max pooled per component, plus size and per-type edge counts, into a
  logistic regression. Ablations: `edge_sgc:untyped` (one adjacency), `edge_sgc:pooled_only`
  (no propagation).
- `subgraph_wl`: two rounds of Weisfeiler-Lehman relabelling, hashed into a 256-bucket histogram,
  into XGBoost. Ablation: `subgraph_wl:structure_only` (no node features in the starting labels).
- Both take a dataset-generic subgraph format, so the same code runs on Elliptic2's labelled
  subgraphs (`riskmesh/bench/adapters/elliptic2.py`) once the files are in `data/elliptic2/`.

## Reproduce

```
for d in synthetic synthetic-medium synthetic-v2-medium synthetic-drift-medium; do
  python -m riskmesh.bench --dataset $d --seeds 30 --out experiments/bench \
    --detectors random,transaction_level,single:device_sharing,hand_weighted,logistic_regression,xgboost,edge_sgc,edge_sgc:untyped,edge_sgc:pooled_only,subgraph_wl,subgraph_wl:structure_only
done
python -m riskmesh.bench.combined
```

Each medium world takes about 30 minutes on one core with `OMP_NUM_THREADS=1`.
