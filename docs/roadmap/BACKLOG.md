# RiskMesh roadmap backlog

Source of truth for what is left. Vision and acceptance criteria: [VISION.md](VISION.md). Progress log: [PROGRESS.md](PROGRESS.md).

Status: `done`, `in progress`, `blocked` (needs Aneesh), `todo`.

## M0 Close the remediation
| Item | Status | Evidence / note |
|---|---|---|
| Ship-model decision recorded (XGBoost default, hand-weighted scorer as explainable baseline) | done | VISION.md section 6, bench shipped-model rule picks XGBoost at all three capacities |
| MIT licence | done | `LICENSE`, commit c006949 |
| Merge fix/audit-remediation into main | done | merge commit 6a1b0d6, CI green on c006949 |
| Tag v1.0 | blocked | Tag pushes are refused by the build sandbox's proxy (HTTP 403). Aneesh: `git tag -a v1.0 6a1b0d6 -m "RiskMesh v1.0" && git push origin v1.0` |

## M1 Benchmark foundation
| Item | Status | Evidence / note |
|---|---|---|
| Common task (`BenchDataset`) | done | `riskmesh/bench/task.py` |
| Detector interface + 7 detectors | done | `riskmesh/bench/detectors.py` |
| Result-file format `riskmesh-bench/result@1` with frozen choices | done | `riskmesh/bench/protocol.py` |
| Capacity-based threshold (tight 20%, normal 30%, generous 50% review rate) replacing the fixed 0.20 FPR cap | done | `riskmesh/bench/capacity.py`; `normal` reproduces threshold 0.23 |
| Existing results reproduce through the interface | done | `tests/test_bench.py` check 06 (16/20, F1 0.880; XGBoost X2_moderate 17/20, F1 0.958) |
| One command prints the leaderboard with seeds and intervals | done | `python -m riskmesh.bench --seeds 30` |
| Train-only degree caps (RM-M1) and re-freeze | done | `graph.py` counts hub holders over the training window; `tests/test_graph_caps.py` 4/4; capped sets identical on 31 seeds, re-frozen weight, abstention and XGBoost records byte-identical. GraphSAGE re-freeze runs in CI only (no torch locally); its input graph is unchanged |

## M2 IBM AML adapter
| Item | Status | Evidence / note |
|---|---|---|
| Adapter for the IBM AML CSV format (HI-Small, LI-Small, HI/LI-Medium) with fixture tests | done | `riskmesh/bench/adapters/ibm_aml.py`, `tests/test_ibm_aml.py` 8/8, fixture run in CI |
| Detectors generic over any dataset's signals; synthetic-only detectors report "unavailable" | done | `detectors.signal_names`, `Detector.supports` |
| First leaderboard on real HI-Small and LI-Small | blocked | waits on the data download below |
| Real data download | blocked | Kaggle needs an account; Hugging Face mirror is refused by the sandbox proxy. Aneesh: download HI-Small_Trans.csv and LI-Small_Trans.csv into `data/ibm_aml/` |

## M3 Simulator v2
| Item | Status | Evidence |
|---|---|---|
| Scale knobs small / medium / large | done | `riskmesh/scenarios.py`; `--dataset synthetic-medium` / `-large` |
| Typologies: mule chains (fan-in, fan-out), account-takeover clusters, slow rings, device-rotation rings, adversarial drift, legitimate bursts | done | `riskmesh/typologies.py`; `tests/test_simulator_v2.py` 10/10 (v1 world byte-identical, every type in every split, no split leak, each type forms a component) |
| Pre-registered ip_sharing experiment (D5) | done, not adopted | pre-registration pushed before the run (b931708); 0.10 and 0.20 weights 57% and 111% worse on validation loss |
| 30-seed medium scale run with CI width at most half of today's | done | XGBoost interval width 1.55 points at medium vs 6.6 at small (every detector at most half) |
| Per-ring-type recall rows | done | `experiments/bench/synthetic-v2-medium/LEADERBOARD.md`, `synthetic-drift-medium/` |
| Slow rings that straddle a split boundary | not done, on purpose | would put one ring's labelled accounts in two periods and break split confinement |
| Config fingerprint does not cover generator code | known limit | a generator fix (the seed-14 burst clamp) changed a world under the same fingerprint; adding a version would break frozen artefacts |

## M4 Elliptic2 and stronger graph models
| Item | Status | Evidence |
|---|---|---|
| Elliptic2 adapter (fixtures; data needs his download) | done (fixture), real run blocked | `riskmesh/bench/adapters/elliptic2.py`, official 70/10/20 split; files must be downloaded into `data/elliptic2/` |
| Edge-aware GNN, subgraph model, ablations | done | `edge_sgc` (+ untyped, pooled_only), `subgraph_wl` (+ structure_only); `tests/test_model_zoo.py` 9/9 incl. shuffled-label control |
| One table across datasets with mean, sd, 95% interval | done for synthetic | `experiments/bench/COMBINED.md`; IBM AML and Elliptic2 columns wait on data |
| Per-ring-type ablations | done | per-ring-type rows in each world's LEADERBOARD.md; summary in the findings |
| Findings write-up, negative results first | done | `docs/findings/M4-findings.md` |
| Rank-based (top-k per day) review cutoff | done in M6 | fixed score cutoffs leave 75% of the tight budget unused under drift |

## M5 MLOps
| Item | Status | Evidence |
|---|---|---|
| Experiment tracking | done | `riskmesh/tracking.py`; every bench and gate run writes `out/runs/<id>/run.json` (stdlib file tracker, not MLflow, to keep the zero-dependency core) |
| Model registry with admission gate as promotion | done | `registry/REGISTRY.md`; `tests/test_mlops.py` 02 (refused-once detector never promoted), 03 (`--check` catches a stale registry, orphan cards and a forged ship verdict) |
| Data and model cards | done | `docs/cards/data/`, `docs/cards/models/` |
| CI benchmark gate that fails a deliberately worse model | done | `riskmesh/bench/gate.py`, baseline `experiments/bench/gate_baseline.json`; test 06; GitHub run 50179205680 (deliberately weakened edge_sgc) failed at the gate; branch `demo/worse-model` |
| Python version matrix, Tier 0 stdlib-only job | done | CI `tier0` job on 3.10-3.13 with no installs; full job on 3.12 and 3.13 |
| scipy imported directly but not declared | fixed | pinned `scipy==1.18.1` in requirements.txt and the `ml` extra |
| Drift monitoring panel | done in M6 | see M6 |

## M6 Live demo
| Item | Status | Evidence |
|---|---|---|
| Replay stream, incremental union-find graph, online scoring | done | `riskmesh/live/` (`incgraph.py`, `engine.py`); `tests/test_live.py` 13/13 incl. rename, two rings merging mid-stream, hub cut after review |
| Catch hubs that appear after training as they happen | done | live hub cut rebuilds only the touched component (116 hubs on v2-medium); split path covered only by test 13 (0 splits in recorded runs) |
| Latency and time-to-detection metrics | done | v2-medium seed 1 normal: p95 0.22 ms (hand) / 2.15 ms (shipped graph model) per transaction vs 1 s target; median time to detection 83.3 h / 71.4 h |
| Analyst queue with delayed labels | done | top-k per day, k from the training window; 132/265 rings (hand), 147/265 (shipped) |
| Drift panel | done | per-signal PSI with calibrated lines plus daily confirm rate; input drift flags 1 day on the drift world, confirm rate falls 91% to 75% |
| Rank-based (top-k per day) review cutoff | done | the live queue reviews the day's top-k (moved from M4) |
| Live page in the console | done | `GET /live/runs`, `GET /live/runs/{name}`; `frontend/src/pages/Live.tsx` |
| Findings, negative results first | done | `docs/findings/M6-findings.md` |
| Optional broker mode | deferred | needs Docker, not available in the build sandbox; `LiveRun` takes any time-ordered transaction list |

## M7 Release
| Item | Status |
|---|---|
| Write-up | done: `docs/REPORT.md` |
| README rebuild | done: results first, run commands, console, map; the old README kept as `docs/reference/buildathon-v1.md` |
| Blog post draft and demo video script | drafted outside the repo for Aneesh to review; not published |
| PyPI release `riskmesh-bench`, public blog, hosted demo, video | blocked: publishing needs Aneesh's yes |

## Local environment limits (not product blockers)
- PyTorch cannot be installed in the build sandbox (download.pytorch.org refused by the proxy). GraphSAGE checks run in GitHub CI, which installs torch.
