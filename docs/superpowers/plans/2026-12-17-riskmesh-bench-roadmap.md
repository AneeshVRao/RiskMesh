# RiskMesh-Bench roadmap implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn RiskMesh into a reusable, leakage-safe ring-detection benchmark (M1), extend it to public AML data (M2, M4) and a larger simulator (M3), then add an MLOps layer (M5), a live streaming layer (M6) and release material (M7).

**Architecture:** A new `riskmesh/bench/` package sits on top of the existing Tier 0 pipeline. Every dataset becomes a `BenchDataset` (candidates + test-ring membership + per-dataset cost model); every model becomes a `Detector` (`fit(design)`, `score(candidates)`); one protocol function runs a detector on a dataset, picks the threshold on validation by analyst capacity, freezes that choice, then reads test once. A leaderboard aggregates per-seed result files with mean, sd and 95% interval.

**Tech Stack:** Python 3.10+ stdlib for Tier 0 and the bench core; numpy/xgboost/scikit-learn for the `ml` extra; torch for `gnn`; FastAPI for the API.

**Spec:** `/mnt/project-files/riskmesh-vision/RiskMesh-vision-and-roadmap.md` (copied as `docs/roadmap/VISION.md`).

## Global Constraints

- Tier 0 (`python -m riskmesh`, bench core) imports nothing outside the standard library; heavy imports stay inside optional detectors.
- Test splits are read once, after the threshold and model choice are written down; nothing selects on test.
- Shipped-model rule: lowest mean validation expected loss at the chosen analyst capacity across seeds; ties to the simpler model.
- Capacity default must reproduce today's shipped threshold (0.23 on seed 20260824).
- Every number reported over seeds as mean, sd and 95% interval, plus head-to-head win counts.
- All commits authored and committed as `AneeshVRao`; no Claude attribution; nothing on `main`.

## Review Focus

- A detector that returns a constant score must be refused, not ranked (pinned in M1 protocol tests).
- A capacity so tight that no ring can be flagged must raise, not silently pick threshold 1.0 (M1).
- A seed whose dataset fails the difficulty check must be skipped and counted, not averaged in as zero (M1 leaderboard).
- Detector `fit()` handed a test row must raise (M1 protocol guard test).
- Adapters for external data must refuse a file with missing columns with a named error (M2/M4).

---

### Task M1.1: capacity thresholding (`riskmesh/bench/capacity.py`)

- Produces: `Capacity(name: str, max_review_rate: float | None, max_fpr: float | None)`; `CAPACITIES = {"tight", "normal", "generous", "legacy_fpr_0.20"}`; `select_threshold_by_capacity(validation, costs, capacity) -> dict` (row from `costmodel.admit_and_select` semantics plus `review_rate`).
- Test: `tests/test_bench.py::capacity_*` — legacy capacity reproduces threshold 0.23 on the shipped seed; tighter capacity never yields a higher review rate; impossible capacity raises `ModelAdmissionFailure`.

### Task M1.2: datasets and detectors (`riskmesh/bench/task.py`, `riskmesh/bench/detectors.py`)

- Produces: `BenchDataset(name, seed, candidates, test_rings, costs, ring_types, meta)`, `synthetic_dataset(cfg) -> BenchDataset`; `Detector` protocol with `name`, `family`, `complexity`, `fit(design)`, `score(cands) -> dict[str, float]`; detectors `random`, `single_signal:<name>`, `transaction_level`, `hand_weighted`, `logistic_regression`, `xgboost`, `graphsage`.
- Test: fit refuses test rows; hand-weighted scores equal `Candidate.score`.

### Task M1.3: protocol and result files (`riskmesh/bench/protocol.py`)

- Produces: `run(dataset, detector, capacity) -> dict` result record (schema `riskmesh-bench/result@1`) holding the frozen validation choice and the single test read: ring recovery, component P/R/F1/FPR, PR-AUC, expected cost at three cost ratios, review rate, per-ring-type recall.
- Test: hand-weighted on shipped seed through `run()` gives 16/20 rings at legacy capacity; XGBoost gives 17/20.

### Task M1.4: leaderboard (`riskmesh/bench/leaderboard.py`, `python -m riskmesh.bench`)

- Produces: `aggregate(results) -> dict` with mean/sd/95% CI and win counts vs the shipped model; markdown table; `shipped_model(...)` applying the section-6 rule on validation loss only.
- Test: CI uses t-interval; failed-difficulty seeds counted separately.

### Task M1.5: train-only degree caps (RM-M1) and re-freeze

- Modify `riskmesh/graph.py` so common-infrastructure caps count holders on train-period transactions only; re-run `python -m riskmesh.freeze`; update README figures.

### Later milestones

Planned in `docs/roadmap/BACKLOG.md` one milestone at a time as each starts (M2 IBM AML adapter, M3 simulator v2, M4 Elliptic2 + model zoo, M5 MLOps, M6 live, M7 release).
