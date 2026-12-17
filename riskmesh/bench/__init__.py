"""RiskMesh-Bench: one task, one protocol, many datasets and detectors.

Roadmap M1. The core (task, capacity, protocol, stats, leaderboard) imports
nothing outside the standard library, like Tier 0. Detectors that need
numpy / xgboost / scikit-learn / torch import them lazily and report
`available() == False` when they are missing.
"""
