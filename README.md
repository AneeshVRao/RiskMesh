# RiskMesh

A benchmark and a live demo for finding coordinated fraud rings: groups of accounts tied together
by shared phones, cards, IP addresses and bursts of payments. RiskMesh builds a graph over accounts
and what they share, treats each connected group as a candidate ring, and measures every detector
by one question: **with a fixed amount of analyst time, how many rings does it put in front of an
analyst?** It is defence-only. Nothing is blocked automatically; the output is a review queue.

Started as a Razorpay AI Buildathon (Track 02) entry. The full write-up is
[docs/REPORT.md](docs/REPORT.md).

## Results

Ring recovery at normal analyst capacity (review 30% of candidates), mean over seeds 1-30 with 95%
intervals ([experiments/bench/COMBINED.md](experiments/bench/COMBINED.md)):

| Detector | synthetic | synthetic-medium | synthetic-v2-medium | synthetic-drift-medium |
|---|---|---|---|---|
| random review | 21.7 [19.6, 23.8] | 20.9 [19.8, 22.1] | 22.5 [21.5, 23.6] | 21.9 [20.9, 22.9] |
| transaction-level (no graph) | 61.0 [58.2, 63.8] | 63.6 [62.6, 64.6] | 63.5 [62.7, 64.3] | 57.1 [56.0, 58.1] |
| hand-weighted signals | 64.1 [61.3, 67.0] | 67.5 [66.5, 68.4] | 66.5 [65.4, 67.6] | 48.4 [46.0, 50.8] |
| XGBoost | 66.6 [63.3, 69.8] | 74.4 [73.6, 75.1] | 78.0 [77.2, 78.8] | 58.3 [57.0, 59.5] |
| **edge_sgc graph model (shipped)** | **71.4 [68.7, 74.0]** | **75.0 [74.3, 75.7]** | **80.7 [80.1, 81.3]** | **65.0 [63.6, 66.5]** |

Live replay on `synthetic-v2-medium` (seed 1): the shipped graph model catches 147 of 265 rings as
the transactions arrive, with a median time to detection of 71.4 hours and 2.15 ms per transaction
(p95). The hand-weighted scorer catches 132 at 0.22 ms.

**Read with care.** Every result is on simulated data; the IBM AML and Elliptic2 adapters are
built and tested on fixtures but wait on files that need a manual download. Under drift at tight
capacity every learned model collapses. Each milestone's findings list the negative results first:
[M4](docs/findings/M4-findings.md), [M6](docs/findings/M6-findings.md).

## How the measurement stays honest

- **Time splits.** 18 training days, 6 validation, 6 test. Rings never straddle a split.
- **Nothing from test reaches a detector.** Degree caps and signal scaling come from the training
  window; detectors get a label-free view; self-tuning happens inside the training data.
- **The threshold is frozen before test is read**, and is set by analyst capacity (tight 20%,
  normal 30%, generous 50% of validation candidates), not by a score cutoff picked after the fact.
- **A detector refused on any seed is never shipped.** The ship rule is lowest validation
  expected loss, ties to the simpler model, recorded in [registry/REGISTRY.md](registry/REGISTRY.md).
- **CI fails a worse model.** The gate reruns the shipped model on 30 seeds against a committed
  baseline.

## Run it

The original pipeline needs Python 3.10+ and nothing else:

```bash
python -m riskmesh                      # generate, graph, score, split, evaluate; writes out/
```

The benchmark, graph models, live demo and API need the pinned packages:

```bash
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu

python -m riskmesh.bench --seeds 30                         # one world's leaderboard
python -m riskmesh.bench --dataset synthetic-v2-medium      # other worlds: synthetic-medium,
                                                            #   synthetic-drift-medium, ...
python -m riskmesh.bench.combined                           # one table across worlds
python -m riskmesh.registry --check                         # registry matches the results
python -m riskmesh.bench.gate                               # the CI regression gate
python -m riskmesh.live --model shipped                     # a live replay run
```

Real data, once downloaded: `--dataset ibm-aml-hi-small` (files from Kaggle
`ealtman2019/ibm-transactions-for-anti-money-laundering-aml` into `data/ibm_aml/`) and
`--dataset elliptic2` (files into `data/elliptic2/`).

## The console

```bash
python -m uvicorn riskmesh.api.main:app --port 8000
cd frontend && npm ci && npm run build && npm run preview
```

Five screens: **Control Center** (what needs attention), **Investigator** (why a group scored what
it did), **Threshold & Cost** (why this operating point), **Benchmark** (should you believe any of
it) and **Live** (plays back a recorded live run day by day, with the queue, latency and a drift
panel). `mockups/` is a dependency-free fallback client.

| Variable | Default | Effect |
|---|---|---|
| `RISKMESH_ALLOWED_ORIGINS` | localhost:5173 and :8080 | Origins allowed by CORS. `*` is refused. |
| `RISKMESH_REVIEW_TOKEN` | unset | When set, `POST /rings/{id}/review` needs header `X-RiskMesh-Token`. |
| `RISKMESH_SHOW_LABELS` | unset | `1` serves ground truth (ring labels, live review decisions). Hidden by default. |
| `RISKMESH_AUDIT_LOG` | `out/audit_log.jsonl` | Where reviews are appended. |
| `RISKMESH_LIVE_DIR` | `experiments/live` | Where the Live page reads recorded runs from. |

```
GET  /rings  /rings/{id}  /rings/{id}/evidence     the review queue and one candidate
POST /rings/{id}/review                             the one write path (append-only audit log)
GET  /metrics  /threshold-analysis  /benchmark      held-out metrics and the integrity panel
POST /explain                                       grounded narration (deterministic, no LLM)
GET  /live/runs  /live/runs/{name}                  recorded live runs
```

## Tests

```bash
python -m pytest -q
```

Each file in `tests/` also runs on its own (`python tests/test_live.py`). CI runs the standard
library core and its tests on Python 3.10 to 3.13 with nothing installed, the full suite on 3.12
and 3.13 (PyTorch included, for `test_gnn.py`), the benchmark gate, the registry check and the
console build.

## Repository map

```
riskmesh/                 the original pipeline (generate, graph, score, split, evaluate, freeze)
riskmesh/typologies.py    ring types added in simulator v2; scenarios.py: scale and drift presets
riskmesh/bench/           RiskMesh-Bench: task, detectors, protocol, capacity, leaderboards, gate
riskmesh/bench/adapters/  IBM AML and Elliptic2 readers, plus fixture writers for CI
riskmesh/live/            live replay: incremental graph, engine, drift panel
riskmesh/registry.py      model registry; tracking.py: run tracker
riskmesh/api/             FastAPI over the frozen artifacts and recorded runs
frontend/                 React console (Vite, React 19, TypeScript, Tailwind v4)
experiments/              committed benchmark results and live runs
registry/                 REGISTRY.md, rebuilt from the results
docs/                     REPORT.md, findings, data and model cards, roadmap, experiments
tests/                    one file per area, one pytest item each
```

## Documentation

- [docs/REPORT.md](docs/REPORT.md): the write-up.
- [docs/roadmap/BACKLOG.md](docs/roadmap/BACKLOG.md) and
  [docs/roadmap/PROGRESS.md](docs/roadmap/PROGRESS.md): what is done, what is left, and how each
  step was checked.
- [docs/cards/](docs/cards/): data and model cards.
- [docs/reference/buildathon-v1.md](docs/reference/buildathon-v1.md): the original buildathon README,
  with the full detail on the hand-weighted scorer, the frozen protocols, the Tier 2 and 3 models,
  and the figures before the audit fixes. The protocol files at the repository root
  (`weight_search_protocol.md`, `abstention_protocol.md`, `xgboost_protocol.md`,
  `graphsage_protocol.md`) were committed before their runs.

## License

See [LICENSE](LICENSE).
