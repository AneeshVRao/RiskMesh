"""RM-L8: rescore() builds the dataset once per config, not once per weight vector.

The generator, graph and splits never read cfg.weights, so regenerating them
for every candidate was identical work. The cached path must give exactly the
candidates the uncached path gives.

Run:  python tests/test_rescore_cache.py
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from riskmesh import costmodel  # noqa: E402
from riskmesh.config import Config  # noqa: E402
from riskmesh.evaluate import build_candidates  # noqa: E402
from riskmesh.generate import generate  # noqa: E402
from riskmesh.graph import build_graph  # noqa: E402
from riskmesh.score import score_all  # noqa: E402
from riskmesh.split import assign_splits  # noqa: E402

PASS = 0


def check(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  ok   {msg}")


def _uncached(cfg: Config, weights: dict) -> list:
    cfg2 = replace(cfg, weights=weights)
    txns, labels = generate(cfg2)
    graph = build_graph(cfg2, txns)
    return build_candidates(cfg2, graph, score_all(cfg2, txns, graph),
                            assign_splits(cfg2, graph, labels), labels)


def _key(cands: list) -> list:
    return [(c.component_id, c.split, round(c.score, 9), c.is_positive) for c in cands]


def main() -> None:
    print("RiskMesh rescore cache checks\n")
    cfg = Config()
    calls = {"n": 0}
    real = costmodel.generate

    def counting(c):
        calls["n"] += 1
        return real(c)

    costmodel.generate = counting
    costmodel._DATASET_CACHE.clear()
    try:
        w1 = dict(costmodel.DIFFICULTY_REFERENCE_WEIGHTS)
        w2 = dict(cfg.weights)
        a = costmodel.rescore(cfg, w1)
        b = costmodel.rescore(cfg, w2)
        costmodel.rescore(replace(cfg, weights=w1), w2)
    finally:
        costmodel.generate = real
    assert calls["n"] == 1, calls
    check("01 three rescore() calls on one config generate the dataset once")

    assert _key(a) == _key(_uncached(cfg, w1))
    assert _key(b) == _key(_uncached(cfg, w2))
    check("02 cached candidates equal the regenerate-every-time candidates")

    costmodel._DATASET_CACHE.clear()
    other = replace(cfg, seed=cfg.seed + 1)
    assert _key(costmodel.rescore(other, w2)) == _key(_uncached(other, w2))
    check("03 a different seed gets its own dataset, not the cached one")
    print(f"\n{PASS}/{PASS} checks passed")


if __name__ == "__main__":
    main()
