# RiskMesh roadmap progress log

Newest first. Each entry says what changed and how it was checked.

## 2026-12-17
- M2: IBM AML adapter. Reads the Kaggle CSV format (repeated "Account" header, bank codes, 15 currencies to USD), cuts 60/20/20 time windows, decides hubs and signal scaling on the training window, builds components per window, types rings from the patterns file. A fixture writer produces files in the same format so tests and CI run the adapter end to end (`tests/test_ibm_aml.py` 8/8; found and fixed a component-id collision between the train and test windows). 544k rows build in 6.6 s. Real-data runs wait on Aneesh downloading HI-Small/LI-Small from Kaggle.
- M1 review fixes (independent code review found 3 important issues and 5 crash paths):
  - Refit after freezing pushed test review rates past the capacity limit (XGBoost over the tight limit on 17/29 seeds). Refit now happens under the legacy capacity only.
  - XGBoost (and GraphSAGE) tuned on the same validation rows the ship rule reads. Under a capacity setting they now tune on an inner third of the training components.
  - Detectors now get a label-free `DetectorView`; crashes, NaN scores, empty validation and one-class datasets are recorded instead of stopping the grid; t quantile beyond df 30; zero reference loss left out of the ratio.
  - Effect: XGBoost at normal capacity 66.6% ring recovery [63.3, 69.8] vs 64.1% hand-weighted (was 69.1%, an inflated figure); wins 14-6-9 (was 20-1-8). XGBoost still ships at all three capacities. `tests/test_bench.py` 15/15.
- M1 (RM-M1): degree caps now decided on the training window only. Capped sets match the all-period rule on the shipped seed and seeds 1-30, so `python -m riskmesh` still gives 16/20 rings, F1 0.880, and re-frozen policy files are byte-identical. 12 test files pass locally (test_gnn needs torch, runs in CI).
- M1: built `riskmesh.bench` (task, detectors, protocol, capacity, leaderboard, CLI). `tests/test_bench.py` 10/10 checks pass locally (GraphSAGE check skipped without torch).
- M1: 30-seed synthetic leaderboard (29 seeds scored, 1 refused by the dataset-difficulty check). At normal capacity XGBoost recovers 69.1% of rings [66.8, 71.5] vs 64.1% for the hand-weighted scorer, F1 0.900 vs 0.819, and beats it on 20 seeds, loses 1, ties 8. The validation-loss rule ships XGBoost at tight, normal and generous capacity.
- M0: merged fix/audit-remediation (via release/v1.0, adds MIT licence) into main as 6a1b0d6. CI green on the merged head. Tag v1.0 created locally; pushing tags is refused by the sandbox proxy, so the tag is left for Aneesh.
