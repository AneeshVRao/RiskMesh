# RiskMesh at its peak: vision and ranked roadmap

**Owner:** Aneesh (GitHub `AneeshVRao`)
**Written:** 17 December 2026
**Horizon:** now to the end of spring 2027 (about May 2027)
**Starting point:** branch `fix/audit-remediation` (15 commits on top of `main`, not merged)
**Status of this document:** agreed vision and plan. No code was changed to write it. Build tasks work from this file at this path; update it here rather than copying it.

---

## 1. Intent: why this exists

RiskMesh is Aneesh's portfolio flagship for 2027 internship applications. It should convince three kinds of reader at once:

1. **AI / MLOps engineers:** "this person evaluates models properly and runs them like production systems."
2. **Graph ML / research people:** "this is a real benchmark with a real question, and the answer is trustworthy."
3. **Fintech risk / backend teams (Razorpay-style):** "this person understands how fraud rings behave and can build a system that catches them as they form."

These are not three projects. They are three layers of one story:

> **RiskMesh-Bench** asks a sharp question (when does looking at the graph of shared devices, cards and IPs actually beat looking at single transactions?), answers it honestly on synthetic *and* public data, **tracks and promotes models** the way a real ML team would, and then **runs the winner live** on a stream of transactions with an analyst in the loop.

### The one-line pitch at peak

"An open benchmark and live system for detecting coordinated fraud rings, tested on three datasets, where every number comes with seeds, confidence intervals and the cases where the graph does *not* help."

### Why "benchmark first"

Today the project's strongest feature is honesty: no test leakage, frozen protocols, deliberately tricky lookalikes (families, offices, hostels), and unflattering results printed instead of hidden. Its weakest feature is scale and realism: one synthetic world, 20 test rings, and headlines that swing by seed. A live demo or an MLOps layer built on top of 20 test rings is hollow, and interviewers probe exactly there. Making the evidence strong first means every later layer inherits credibility. (Aneesh chose this ordering on 17 Dec 2026.)

---

## 2. Where RiskMesh stands today (fix branch, 17 Dec 2026)

| Fact | Value |
|---|---|
| World size | ~1,300 background accounts + 60 rings (5 types × 12) + 60 families, 30 days, split 18/6/6 days, 336 components, 20 test rings |
| Shipped detector | hand-weighted 8-signal graph ring scorer, threshold 0.23 by validation expected loss with FPR cap 0.20 |
| Shipped seed result | 16/20 rings, component F1 0.880, FPR 0.056 |
| 30-seed picture | mean component F1 0.775 (sd 0.073), mean ring recovery 0.66 (min 0.50) |
| XGBoost (same 8 signals) | F1 0.958, 17/20 rings on the shipped seed; beat the scorer on 31/31 seeds in the verified audit |
| GraphSAGE | F1 0.680, 15/20 rings |
| Simple per-transaction rule | close to the scorer; the scorer wins 23 of 29 seeds at matched rules |
| Where the graph clearly helps | device-sharing rings: recall 0.80 vs 0.36 for the rule |
| Known gaps | `ip_sharing` weight is 0 (D5); degree caps still use all periods (RM-M1 half done); CI never run; no LICENSE; Playwright checks not run |
| Stack | Python (stdlib-only Tier 0), FastAPI, React/Vite console, XGBoost, PyTorch GraphSAGE |

What this means: the honest finding so far is "on this synthetic world, a tree model on graph-derived signals wins, and graph structure matters mainly for device rings." That is a good finding. The peak version tests whether it holds anywhere else.

---

## 3. Goals, non-goals, anti-goals

### Goals

- **G1. A real research question with a defensible answer.** "When does group-level graph detection beat transaction-level detection, and by how much?" answered across three datasets with seeds and intervals.
- **G2. A reusable benchmark.** Anyone can `pip install` it, point their detector at a common interface, and get a comparable, leakage-safe score.
- **G3. Production-shaped ML.** Experiments tracked, models promoted through an explicit gate, model and data cards, benchmark regressions caught in CI.
- **G4. A live system.** Transactions stream in, rings are detected as they form, alerts reach an analyst console within a stated latency, analyst decisions feed back.
- **G5. Presentation that works in two minutes.** A hosted demo, a short video, and a technical write-up that a recruiter can skim and an engineer can check.

### Non-goals

- Beating published state of the art on Elliptic2 or IBM AML. Matching it honestly is enough; the contribution is the evaluation, not a leaderboard win.
- Real customer or payment data. Only synthetic and openly published datasets.
- Auto-blocking anyone. RiskMesh stays defence-only and analyst-in-the-loop, as the PRD says.
- A distributed, cloud-scale deployment. One machine (laptop or free cloud notebook) must be able to run everything.

### Anti-goals (would make it a failure even if it "works")

- **Chasing a big F1 by weakening the protocol** (random splits, tuning on test, leaking labels). The rigour is the brand.
- **A flashy dashboard on weak evidence.** No live demo before the benchmark results exist.
- **Hiding unflattering results.** If the graph loses on public data, that is the headline finding, printed first.
- **Scope that never ships.** Every milestone below must end in something showable and tagged.

---

## 4. Constraints

- **Who builds:** Claude Code sessions write the code; Aneesh reviews, decides and owns it (his choice, 17 Dec 2026). His 8 to 12 hours a week go to reviewing pull requests, making the decisions each milestone names, and the explain-back checkpoints below, not to typing code. Each milestone is sized to survive a missed week.
- **Explain-back checkpoints:** a milestone is not done until Aneesh can explain, without notes, what changed, why, and how he'd answer the obvious interview question about it. Each milestone below lists that question. Anything he can't explain gets a short walkthrough before the tag.
- **Compute:** a laptop plus free cloud notebooks (Kaggle or Colab GPU). The large IBM AML sets (about 180M transactions) and the full Elliptic2 background graph (49M nodes) do not fit; use the small and medium IBM sets and Elliptic2's labelled subgraphs with limited neighbourhoods.
- **Reproducibility promise stays:** a clean clone, one install command, one run command, same numbers. The stdlib-only Tier 0 promise is kept for the core pipeline; heavier dependencies stay confined to optional extras, as today.
- **Other commitments:** GSoC 2027 contributions and other portfolio upgrades compete for the same hours. If a month is lost, follow the skip-ahead order in section 8 rather than squeezing every milestone.
- **Commit rules:** all commits authored as `AneeshVRao`, no "Co-Authored-By: Claude" trailer, nothing on `main` without his say-so.
- **Licences:** each external dataset's licence must allow the use; the IBM AML data on Kaggle is released under a Community Data License Agreement; the Elliptic2 data licence must be checked before redistributing anything derived from it (link to it, don't re-host it).

---

## 5. Approaches considered

| Approach | What it is | Trade-off | Verdict |
|---|---|---|---|
| **A. Benchmark first** | Scale the simulator, add two public datasets, settle which models win, then MLOps, then live streaming, then presentation | Slower to a flashy demo; every later claim is backed by evidence | **Chosen** (Aneesh, 17 Dec) |
| B. Live system first | Streaming ring alerts and console first, on today's data | Fastest demo, but sits on 20 test rings and an unsettled model question | Rejected: weakest under interview questioning |
| C. MLOps first | Tracking, registry, drift and CI gates first | Fits the target role, but polishes the pipeline before the science is strong | Folded into A as layer 2 |

---

## 6. The two model decisions (decided by default, 17 Dec 2026)

Aneesh asked for the work to go ahead without waiting on routine questions, so these two calls are taken as the default. He can overturn either at any time; if he does, change M0 and M1 to match.

1. **Which model ships?** Let the benchmark decide, by a written rule fixed *before* the new results, using **validation data only**: the shipped model is the admitted candidate with the lowest mean validation expected loss at the chosen analyst capacity, averaged across seeds (and across datasets once there are several), ties broken by simplicity. Test splits are read once per frozen release to report results and are never used to choose. This is the existing admission gate, extended across seeds and datasets. On today's evidence that is XGBoost on the graph signals, so ship XGBoost as the default detector now and keep the hand-weighted scorer as the explainable baseline. The console's explanations stay signal-based (both use the same 8 signals; add per-alert SHAP-style contributions for XGBoost).
2. **The 0.20 false-positive cap.** Replace the fixed cap with an **analyst capacity** setting: "this team can review N components per day" (or a maximum review rate). The threshold is then chosen by lowest validation expected loss within that capacity. Report results at three capacities (tight, normal, generous) so the trade-off is visible instead of hidden in a constant. Default to the value that reproduces today's 0.20 behaviour so nothing silently changes.

---

## 7. What the peak looks like, layer by layer

### Layer 1: RiskMesh-Bench (the evidence)

**1a. Simulator v2.**
- Scale knobs: small (today), medium (10× accounts and rings), large (100×), so results are not hostage to 20 test rings.
- More ring behaviours drawn from real fraud typologies: mule chains and fan-in/fan-out cash-out, account-takeover clusters, slow rings that start before the split boundary, rings that rotate devices to evade, and an adversarial "drift" scenario where ring behaviour changes between train and test.
- Keep and extend the hard lookalikes (families, offices, hostels, retail chains); add "legitimate bursts" such as festival sales.
- Fix the leftover protocol gaps: degree caps from train-only data (RM-M1), revisit `ip_sharing` (D5) as a pre-registered experiment.

**1b. Two public datasets behind one interface.**
- **IBM synthetic AML transactions** (Altman et al., NeurIPS 2023 Datasets and Benchmarks; on Kaggle). Variants from Small (about 5M transactions) to Large (about 180M), with laundering patterns such as fan-out, fan-in, cycle, bipartite, stack, scatter-gather and gather-scatter. Use HI-Small and LI-Small first, Medium if compute allows. Group-level ground truth: build "rings" from the laundering attempts the dataset documents (verify that the pattern listing on Kaggle gives attempt membership; if not, derive groups from connected laundering transactions and say so).
- **Elliptic2** (Bellei et al., 2024; MIT-IBM / Elliptic). About 122K labelled Bitcoin subgraphs (2,763 suspicious, about 2%) inside a 49M-node background graph. Its task is subgraph classification, which is RiskMesh's task in another domain. The paper's own split is random 80/10/10, and its headline F1 numbers sit next to near-random PR-AUC for two of three models; RiskMesh's contribution here is to re-evaluate with its stricter protocol (time-respecting split where timestamps allow, minority-class metrics, PR-AUC, seeds).
- A **common task definition**: "given a stream of transactions and a candidate group, decide whether the group is coordinated abuse", with adapters that turn each dataset into candidate groups, signals and labels.

**1c. The evaluation protocol as a product.**
- Ring-level, time-respecting splits; thresholds chosen on validation only; labels never reach detectors (the existing integrity checks, generalised).
- Metrics led by **ring recovery at a given analyst capacity**, then PR-AUC, minority-class F1, expected cost, and time-to-detection (how many days into its life a ring is caught).
- **Costs per dataset are pre-registered** before any result on that dataset is frozen: a written ratio of missed-ring cost to false-positive cost, with its reasoning. Expected cost is also reported at a lower and a higher ratio as a sensitivity check, so no conclusion hangs on one invented number. Capacity-based metrics do not depend on the ratio, which is why they lead.
- Every number reported as mean, standard deviation and 95% interval over seeds; head-to-head win counts.
- A **detector interface** so new models plug in with one class, and a **leaderboard table** generated from frozen result files.

**1d. Model zoo.**
- Baselines: random, single-signal rules, per-transaction rule.
- Feature models: hand-weighted scorer, logistic regression, XGBoost.
- Graph models: GraphSAGE (existing), an edge-aware GNN such as GIN with edge updates or PNA (the strongest family in the IBM AML paper), and a subgraph model in the style of GLASS (the best on Elliptic2).
- Ablations by signal group and by ring type, repeated per dataset.

**1e. The headline research output.** A findings section answering, per dataset and ring type: does graph structure help, how much, at what analyst capacity, and at what cost in complexity and latency. Negative results stated first.

### Layer 2: MLOps (how models are run)

- **Experiment tracking** with MLflow (or a similar tool): every benchmark run logs config, data fingerprint, seed, metrics and artefacts.
- **Model registry with the admission gate as the promotion policy.** A model moves from "candidate" to "shipped" only if it passes the existing admission rules plus the shipped-model rule in section 6. This turns RiskMesh's best existing idea into a standard MLOps pattern.
- **Data and model cards** generated from the frozen records.
- **CI benchmark gate:** a pull request that lowers ring recovery beyond a set tolerance on the small configuration fails CI. CI also runs the stdlib-only Tier 0 job, a Python version matrix and the frontend build.
- **Drift monitoring** on the live stream (layer 3): signal distributions and alert rates compared with training, with a "retrain suggested" flag rather than automatic retraining.

### Layer 3: Live RiskMesh (the system)

- **Event stream:** a replay service that plays any benchmark dataset as a time-ordered stream at adjustable speed. Start in-process; add a Kafka-compatible broker (for example Redpanda in Docker Compose) as an optional mode once the in-process version works.
- **Incremental graph:** shared-infrastructure links maintained as transactions arrive (union-find over time windows), so candidate rings update without rebuilding the graph.
- **Online scoring and alerts:** the shipped model scores changed components; alerts carry evidence and a stated detection latency (target: under one second per event at demo scale, measured and reported).
- **Analyst loop:** the existing console becomes a live queue; analyst decisions are logged and can be fed back as delayed labels, with the delay modelled honestly in evaluation.
- **Time-to-detection** becomes a headline live metric: how early in a ring's life it is caught.

### Layer 4: Presentation (how it's seen)

- **Technical write-up** in Markdown (paper-style: question, protocol, datasets, results, limits), also posted as a blog article.
- **Hosted demo** that replays a stream and shows rings lighting up, with a benchmark tab. Free hosting (for example Hugging Face Spaces or Render) using a small dataset slice.
- **Three-minute video** walking through one ring being caught and why.
- **`pip install riskmesh-bench`** release with versioned results, a LICENSE, and a CONTRIBUTING note for adding detectors.
- **README rebuilt around the two-minute test:** pitch, one diagram, one results table, demo link, video link.

### What each audience sees in two minutes

| Reader | What they see |
|---|---|
| AI / MLOps | Registry with a promotion gate, tracked runs, CI that fails on benchmark regressions, drift panel |
| Graph ML research | One table across three datasets with intervals, a clear "when the graph helps" finding, a protocol others can reuse |
| Fintech risk / backend | Live stream, rings caught N days into their life, analyst queue, latency numbers, capacity-based threshold |

---

## 8. Ranked roadmap

Ranked by value for the effort and by dependency. Each milestone ends with a tag and something showable. Dates assume Claude Code builds and Aneesh spends about 10 hours a week reviewing and deciding.

### M0. Close out the remediation (late Dec 2026, about 1 week)

- Apply the two decisions in section 6: XGBoost becomes the default detector (hand-weighted scorer kept as the explainable baseline); the fixed 0.20 cap is kept until M1 replaces it with the capacity setting.
- Open a pull request from `fix/audit-remediation`, let CI run for the first time, fix what it finds, merge, tag `v1.0`.
- Add a LICENSE.
- **Acceptance (must be verified, not assumed):** `main` green in CI, `v1.0` tagged, README "Current figures" matches.
- **Explain-back:** "Your first audit scored this 5/10. What was wrong with the admission gate, and how do you know the fix doesn't leak test data?"

### M1. Benchmark foundation and detector interface (Jan 2027, 3 to 4 weeks)

- Define the common task, the detector interface and the result-file format.
- Refactor the existing scorer, XGBoost and GraphSAGE behind the interface.
- Capacity-based thresholding replaces the fixed FPR cap.
- Train-only degree caps (finish RM-M1); re-freeze records.
- **Acceptance (must be verified, not assumed):** the existing results reproduce through the new interface; one command prints the leaderboard for the synthetic dataset with seeds and intervals.
- **Explain-back:** "Why choose the threshold by analyst capacity instead of F1, and why does that need validation data only?"

### M2. First public dataset: IBM AML (Feb 2027, 3 to 4 weeks)

- Adapter for HI-Small and LI-Small: candidate groups, the same signal families where they exist, group labels.
- Run all detectors with the same protocol.
- **Acceptance (must be verified, not assumed):** IBM AML HI-Small and LI-Small run through the same interface with the same integrity checks passing (no test data reaches any selection); results frozen for at least 5 seeds; leaderboard covers both datasets; README has a dated "does the graph help here?" paragraph backed by those numbers.
- **Explain-back:** "How did you turn transaction-level laundering labels into ring-level labels, and what could that get wrong?"

### M3. Simulator v2 (Feb to Mar 2027, 3 weeks)

- Scale knobs, new ring typologies, adversarial drift scenario, legitimate bursts.
- Pre-registered `ip_sharing` experiment (D5).
- **Acceptance (must be verified, not assumed):** 30-seed results at medium scale; the 95% interval width of mean ring recovery is at most half of today's small-scale width; each new ring type has its own recall row; the D5 `ip_sharing` experiment is pre-registered before it is run.
- **Explain-back:** "Your simulator is your own design. Why should anyone trust results on it, and what do the public datasets add?"

### M4. Second public dataset and model zoo (Mar 2027, 3 to 4 weeks)

- Elliptic2 adapter on labelled subgraphs with limited neighbourhoods.
- Add an edge-aware GNN and a subgraph model; ablations per dataset.
- **Acceptance (must be verified, not assumed):** one leaderboard table across synthetic, IBM AML and Elliptic2 with mean, sd and 95% interval per detector; at least one edge-aware GNN and one subgraph model included; per-ring-type ablations; the written findings section (section 7, 1e) states negative results first. **This is the research peak.**
- **Explain-back:** "When does a GNN beat XGBoost on graph-derived features here, and why?"

### M5. MLOps layer (Apr 2027, 2 to 3 weeks)

- Tracking, registry with the admission gate as promotion, data and model cards, CI benchmark gate, Python matrix, Tier 0 stdlib job.
- **Acceptance (must be verified, not assumed):** a pull request that deliberately worsens the model fails CI; the registry shows the shipped model and why it won.
- **Explain-back:** "Walk me through how a new model gets from an experiment to production in your system."

### M6. Live RiskMesh (Apr to May 2027, 3 to 4 weeks)

- Replay stream, incremental graph, online scoring, live console queue, drift panel, time-to-detection and latency metrics.
- Optional broker mode.
- **Acceptance (must be verified, not assumed):** a recorded run where rings appear and are caught live, with latency and time-to-detection numbers.
- **Explain-back:** "How do you update connected components as transactions arrive, and what happens when two rings merge?"

### M7. Presentation and release (May 2027, 2 weeks)

- Write-up, blog post, hosted demo, three-minute video, PyPI release `riskmesh-bench`, README rebuilt.
- **Acceptance (must be verified, not assumed):** the two-minute test passes with three people who haven't seen the project.
- **Explain-back:** give the whole project as a five-minute talk, including what Claude Code built and what you decided.

### If time runs short

All eight milestones fit by May with Claude Code building. If exams, GSoC or other projects take more time than expected, cut in this order.


Do M0, M1, M2 and M7 (a small write-up and demo). That alone gives "a leakage-safe ring-detection benchmark validated on a public AML dataset", which is already stronger than most student fraud projects. M3 and M4 add research depth; M5 and M6 add the systems story.

---

## 9. Risks and honest limits

| Risk | Effect | Mitigation |
|---|---|---|
| The graph loses on public data | Weakens the "graph" story | That is a finding; frame the project around "when does it help", which survives either answer |
| IBM AML does not expose attempt membership | No clean ring labels | Derive groups from connected laundering transactions and state the rule; transaction-level metrics as a fallback |
| Elliptic2 is too large for free compute | Milestone slips | Use labelled subgraphs and 1 to 2 hop neighbourhoods only; drop to IBM AML Medium if needed |
| Semester and exams | Lost weeks | Milestones are independent after M1; skip-ahead order in section 8 |
| Scope creep | Nothing ships | Each milestone has a written exit and a tag; no new milestone starts before the previous exit |
| Stdlib promise vs scale | Slow pipeline at 100× | Keep Tier 0 stdlib at small scale; allow an optional numpy fast path for large configs |

---

## 10. How we'll know it worked

- Results on three datasets with seeds and intervals, and a findings section that a researcher would accept.
- CI that blocks a regression, and a registry that explains the shipped model.
- A live demo with measured latency and time-to-detection.
- A recruiter can explain the project after two minutes on the README; an engineer can reproduce the headline table from a clean clone.
- Concrete outward signals: a blog post, a PyPI release, and the write-up linked from the resume and portfolio.

---

## 11. Left to the builder

- Exact adapter design per dataset, and how each dataset's fields map to the eight signal families (some signals will not exist in Bitcoin or IBM AML data; document which).
- Choice of experiment-tracking tool and broker, within "free, local-first, Docker Compose at most".
- Exact capacity levels reported (tight, normal, generous).
- File layout for the benchmark package and the result-file schema.
- Whether the hand-weighted scorer is re-tuned per dataset or kept fixed (pre-register either way).

---

## Sources

- Fix branch report: `riskmesh-fixes/RiskMesh-fixes-report.md`; audits: `riskmesh-audit/RiskMesh-audit.md`, `riskmesh-audit/RiskMesh-audit-verified.md`.
- Altman et al., "Realistic Synthetic Financial Transactions for Anti-Money Laundering Models", NeurIPS 2023 Datasets and Benchmarks: https://arxiv.org/abs/2306.16424
- Bellei et al., "The Shape of Money Laundering: Subgraph Representation Learning on the Blockchain with the Elliptic2 Dataset", 2024: https://arxiv.org/abs/2404.19109 (code: https://github.com/MITIBMxGraph/Elliptic2)
