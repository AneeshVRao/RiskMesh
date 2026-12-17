"""Model registry with the admission gate as the promotion rule (roadmap M5).

    python -m riskmesh.registry [--cards docs/cards] [--check]

Reads every experiments/bench/<dataset>/ folder (results.json and
leaderboard.json, both committed) and writes registry/registry.json and
registry/REGISTRY.md. For each dataset and analyst capacity every detector
gets one stage:

- shipped: admitted on every seed the reference detector was, and the lowest
  mean validation expected loss relative to the reference (ties go to the
  simpler model). This is the ship rule in riskmesh.bench.leaderboard; the
  registry reads its verdict instead of recomputing a looser one.
- candidate: admitted on every seed, but another detector had lower loss.
- refused: not admitted on every seed (the costmodel admission gate, a
  capacity refusal, an error), so it can never be promoted, however good its
  numbers look on the seeds where it did run.

Test-period numbers are shown for reference and never used for promotion.

`--check` rebuilds everything in memory and exits 1 if the committed files
differ, so CI catches a leaderboard that changed without its registry.
`--cards DIR` also writes a data card per dataset and a model card per
shipped detector, from the same frozen records. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "experiments" / "bench"
OUT = ROOT / "registry"
CARDS = ROOT / "docs" / "cards"
FINDINGS = "docs/findings/M4-findings.md"

POLICY = ("A detector is promoted (shipped) for a dataset and analyst capacity only if it was "
          "admitted on every seed the reference detector was scored on, and its mean "
          "validation expected loss relative to the reference is the lowest; ties go to the "
          "lower complexity. Test-period numbers are never read for promotion.")

DESCRIPTIONS = {
    "edge_sgc": "Simplified graph convolution: per-account features plus the mean of incident "
                "shared-edge features, propagated two hops over device, IP and instrument links "
                "(one adjacency per link type), mean and max pooled per component, into a "
                "class-balanced logistic regression. Scores are an arctangent squash of the "
                "decision value.",
    "xgboost": "Gradient-boosted trees on the component signals, tuned on an inner split of the "
               "training components.",
    "hand_weighted": "The original RiskMesh scorer: a weighted sum of component signals with "
                     "weights chosen by expected loss on validation.",
    "subgraph_wl": "Weisfeiler-Lehman relabelling hashed into a 256-bucket histogram, into "
                   "XGBoost.",
    "logistic_regression": "Logistic regression on the component signals.",
}

SOURCES = {
    "ibm-aml": "IBM Transactions for Anti-Money-Laundering (Altman et al., NeurIPS 2023), "
               "downloaded by hand from Kaggle.",
    "elliptic2": "Elliptic2 labelled Bitcoin subgraphs (Bellei et al., 2024), downloaded by "
                 "hand from elliptic.co.",
}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _mean(vals: list[float]) -> float | None:
    return round(statistics.fmean(vals), 6) if vals else None


def _datasets(bench: Path) -> list[Path]:
    return [p for p in sorted(Path(bench).iterdir())
            if p.is_dir() and "fixture" not in p.name
            and (p / "results.json").is_file() and (p / "leaderboard.json").is_file()]


def _candidates(records: list[dict], shipped: dict, capacity: str) -> list[dict]:
    recs = [r for r in records if r.get("capacity") == capacity]
    seeds = sorted({r["seed"] for r in recs})
    by_det: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_det[r["detector"]].append(r)
    table = {t["detector"]: t for t in shipped.get("table", [])}
    pick = shipped.get("detector")
    pick_loss = table.get(pick, {}).get("mean_relative_validation_loss")
    eligible = sorted((t for t in table.values() if t.get("eligible")),
                      key=lambda t: (t["mean_relative_validation_loss"], t.get("complexity", 0)))
    rank = {t["detector"]: i + 1 for i, t in enumerate(eligible)}
    out = []
    for det, rs in by_det.items():
        ok = [r for r in rs if r.get("status") == "ok"]
        statuses = dict(Counter(r.get("status") for r in rs))
        t = table.get(det)
        c: dict[str, Any] = {
            "detector": det, "complexity": (rs[0].get("complexity") or 0),
            "family": rs[0].get("family"), "seeds": len(seeds), "scored_seeds": len(ok),
            "statuses": statuses,
            "mean_relative_validation_loss": t.get("mean_relative_validation_loss") if t else None,
            "rank": rank.get(det),
            "test_not_used_for_promotion": {
                "ring_recovery_mean": _mean([r["test"]["ring_recovery_rate"] for r in ok]),
                "pr_auc_mean": _mean([r["test"]["pr_auc"] for r in ok
                                      if r["test"].get("pr_auc") is not None]),
            },
        }
        if det == pick:
            c["stage"] = "shipped"
            runner = next((e for e in eligible if e["detector"] != det), None)
            why = (f"lowest mean validation loss relative to {shipped.get('reference')}"
                   + (f" ({pick_loss:.3f})" if pick_loss is not None else ""))
            if runner and pick_loss is not None:
                rl = runner["mean_relative_validation_loss"]
                gap = "a tie broken by lower complexity" if rl == pick_loss else \
                    f"{(rl / pick_loss - 1) * 100:.0f}% higher" if pick_loss else "higher"
                why += f"; runner-up {runner['detector']} at {rl:.3f} ({gap})"
            c["reason"] = why
        elif t and t.get("eligible"):
            c["stage"] = "candidate"
            ratio = (t["mean_relative_validation_loss"] / pick_loss) if pick_loss else None
            c["reason"] = ("admitted on every seed; validation loss "
                           f"{t['mean_relative_validation_loss']:.3f}"
                           + (f", {ratio:.2f}x the shipped model's" if ratio else ""))
        else:
            c["stage"] = "refused"
            counts = ", ".join(f"{k} {v}" for k, v in sorted(statuses.items()))
            if t and "loss is 0" in (t.get("reason") or ""):
                c["reason"] = f"not eligible: {t['reason']} ({counts})"
            else:
                c["reason"] = (f"not admitted on every seed the reference was scored on "
                               f"(scored {len(ok)} of {len(seeds)}; {counts})")
        out.append(c)
    order = {"shipped": 0, "candidate": 1, "refused": 2}
    return sorted(out, key=lambda c: (order[c["stage"]], c["rank"] or 999, c["detector"]))


def _data_summary(name: str, meta: dict, records: list[dict], reference: str) -> dict:
    ref = [r for r in records if r["detector"] == reference and r.get("capacity") == "normal"] \
        or [r for r in records if r["detector"] == reference]
    ok = [r for r in ref if r.get("status") == "ok"]
    types: Counter = Counter()
    for r in ok:
        for k, v in (r["test"].get("per_ring_type") or {}).items():
            types[k] += v["rings"]
    comps = [r["test"]["n_components"] for r in ok]
    pos = [r["test"]["tp"] + r["test"]["fn"] for r in ok]
    return {
        "dataset": name, "base_config_fingerprint": meta.get("base_config_fingerprint"),
        "seeds": meta.get("seeds"), "seeds_scored": len(ok),
        "seeds_refused": sorted({r["seed"] for r in ref if r.get("status") != "ok"}),
        "test_components_mean": _mean(comps),
        "test_positive_rate_mean": _mean([p / n for p, n in zip(pos, comps) if n]),
        "test_rings_mean": _mean([r["test"]["rings_in_test"] for r in ok]),
        "test_rings_by_type_pooled": dict(sorted(types.items())),
    }


def build(bench: Path = BENCH) -> dict[str, Any]:
    reg: dict[str, Any] = {"schema": "riskmesh/registry@1", "policy": POLICY,
                           "sources": {}, "data": {}, "datasets": {}}
    for d in _datasets(Path(bench)):
        results = json.loads((d / "results.json").read_text(encoding="utf-8"))
        board = json.loads((d / "leaderboard.json").read_text(encoding="utf-8"))
        records = results.get("records", [])
        reg["sources"][d.name] = {"results.json": _sha(d / "results.json"),
                                  "leaderboard.json": _sha(d / "leaderboard.json")}
        shipped_all = board.get("shipped") or {}
        reference = next((s.get("reference") for s in shipped_all.values()), "hand_weighted")
        # Recompute the ship rule from the records instead of trusting the
        # verdict stored in leaderboard.json, so a hand-edited verdict cannot
        # pass --check. leaderboard is standard library only, like this module.
        from .bench.leaderboard import shipped_model
        caps = sorted({r.get("capacity") for r in records if r.get("capacity")})
        for cap in caps:
            try:
                fresh = shipped_model(records, cap, reference)
            except ValueError:
                fresh = None
            stored = shipped_all.get(cap)
            if fresh and (not stored or stored.get("detector") != fresh["detector"]):
                raise ValueError(f"{d.name} {cap}: leaderboard.json ships "
                                 f"{(stored or {}).get('detector')} but the ship rule on "
                                 f"results.json picks {fresh['detector']}")
            if fresh:
                shipped_all[cap] = fresh
        reg["data"][d.name] = _data_summary(d.name, board, records, reference)
        reg["datasets"][d.name] = {
            cap: {"shipped": s.get("detector"), "reference": s.get("reference"),
                  "rule": s.get("rule"), "candidates": _candidates(records, s, cap)}
            for cap, s in sorted(shipped_all.items())}
    return reg


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v * 100:.1f}"


def render(reg: dict[str, Any]) -> str:
    lines = ["# RiskMesh model registry", "",
             "Generated by `python -m riskmesh.registry` from the committed benchmark results. "
             "Do not edit by hand; CI fails if this file is stale.", "",
             f"**Promotion rule.** {reg['policy']}", "", "## Shipped models", "",
             "| dataset | capacity | shipped | why it won |", "|---|---|---|---|"]
    for ds, caps in reg["datasets"].items():
        for cap, e in caps.items():
            s = next((c for c in e["candidates"] if c["stage"] == "shipped"), None)
            lines.append(f"| {ds} | {cap} | {e['shipped'] or '-'} | "
                         f"{s['reason'] if s else 'no eligible detector'} |")
    for ds, caps in reg["datasets"].items():
        for cap, e in caps.items():
            lines += ["", f"## {ds}, capacity `{cap}`", "",
                      "| detector | stage | validation loss vs reference | scored seeds | "
                      "test ring recovery % (not used) | reason |",
                      "|---|---|---|---|---|---|"]
            for c in e["candidates"]:
                loss = c["mean_relative_validation_loss"]
                lines.append(
                    f"| {c['detector']} | {c['stage']} | "
                    f"{'-' if loss is None else f'{loss:.3f}'} | "
                    f"{c['scored_seeds']}/{c['seeds']} | "
                    f"{_pct(c['test_not_used_for_promotion']['ring_recovery_mean'])} | "
                    f"{c['reason']} |")
    return "\n".join(lines) + "\n"


def _source_note(name: str) -> str:
    for k, v in SOURCES.items():
        if name.startswith(k):
            return v
    return f"RiskMesh simulator, scenario `{name}` (labels come from the generator)."


def data_card(d: dict) -> str:
    s = d["seeds"] or ["?", "?"]
    types = ", ".join(f"{k} {v}" for k, v in d["test_rings_by_type_pooled"].items()) or "-"
    refused = ", ".join(map(str, d["seeds_refused"])) or "none"
    lines = [f"# Data card: {d['dataset']}", "",
             "Generated by `python -m riskmesh.registry --cards` from the frozen benchmark "
             "records.", "",
             f"- **Source:** {_source_note(d['dataset'])}",
             f"- **Base config fingerprint:** `{d['base_config_fingerprint']}`",
             f"- **Seeds:** seeds {s[0]}-{s[-1]}; scored {d['seeds_scored']}; refused by the "
             f"dataset-difficulty check: {refused}",
             "- **Split:** time-ordered train, validation and test windows; thresholds are "
             "frozen on validation before test is read.",
             f"- **Test window, per seed (mean):** {d['test_components_mean']} candidate "
             f"components, {_pct(d['test_positive_rate_mean'])}% of them positive, "
             f"{d['test_rings_mean']} rings.",
             f"- **Test rings by type, pooled over scored seeds:** {types}.", ""]
    if d["dataset"].startswith("synthetic"):
        lines += ["**Limits.** Simulated data. Ring types, rates and lookalikes are what the "
                  "simulator puts in; results here are evidence about methods, not about any "
                  "real payment system.", ""]
    return "\n".join(lines)


def model_card(det: str, reg: dict[str, Any]) -> str:
    rows, losses, family, complexity = [], [], None, None
    for ds, caps in reg["datasets"].items():
        for cap, e in caps.items():
            c = next((x for x in e["candidates"] if x["detector"] == det), None)
            ref = next((x for x in e["candidates"] if x["detector"] == e["reference"]), None)
            if not c:
                continue
            family, complexity = c.get("family"), c.get("complexity")
            tr = c["test_not_used_for_promotion"]["ring_recovery_mean"]
            rr = ref["test_not_used_for_promotion"]["ring_recovery_mean"] if ref else None
            loss = c["mean_relative_validation_loss"]
            rows.append(f"| {ds} | {cap} | {c['stage']} | "
                        f"{'-' if loss is None else f'{loss:.3f}'} | {_pct(tr)} | {_pct(rr)} |")
            if tr is not None and rr is not None and tr < rr:
                losses.append(f"{ds} at `{cap}` ({_pct(tr)}% against {_pct(rr)}%)")
    real = [n for n in reg["data"] if not n.startswith("synthetic")]
    lines = [f"# Model card: {det}", "",
             "Generated by `python -m riskmesh.registry --cards` from the frozen benchmark "
             "records.", "",
             f"- **What it is:** {DESCRIPTIONS.get(det, 'see riskmesh/bench/detectors.py')}",
             f"- **Family / complexity rank:** {family} / {complexity}",
             "- **Intended use:** rank candidate rings so analysts review the riskiest first, "
             "within a review capacity. Not for blocking accounts automatically.",
             "- **Training:** fitted per seed on the training window only; threshold chosen on "
             "validation and frozen before test.",
             f"- **Evaluated on:** {', '.join(reg['data'])}."
             + ("" if real else " No real dataset yet (IBM AML and Elliptic2 wait on a manual "
                                "download)."), "",
             "## Where it stands", "",
             "| dataset | capacity | stage | validation loss vs reference | test ring recovery % "
             "| reference test ring recovery % |", "|---|---|---|---|---|---|", *rows, "",
             "## Where it loses to the reference on test", "",
             ("- " + "\n- ".join(losses)) if losses else "Nowhere in these results.", "",
             f"Findings, negative results first: [{FINDINGS}](../../../{FINDINGS}).", ""]
    return "\n".join(lines)


def write_cards(reg: dict[str, Any], folder: Path = CARDS) -> list[Path]:
    folder = Path(folder)
    out = []
    for name, d in reg["data"].items():
        p = folder / "data" / f"{name}.md"
        out.append(p)
        _write(p, data_card(d))
    shipped = sorted({e["shipped"] for caps in reg["datasets"].values()
                      for e in caps.values() if e["shipped"]})
    for det in shipped:
        p = folder / "models" / f"{det.replace(':', '_')}.md"
        out.append(p)
        _write(p, model_card(det, reg))
    return out


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _expected(reg: dict[str, Any], out: Path, cards: Path | None) -> dict[Path, str]:
    files = {out / "registry.json": json.dumps(reg, indent=1, sort_keys=True) + "\n",
             out / "REGISTRY.md": render(reg)}
    if cards:
        for name, d in reg["data"].items():
            files[cards / "data" / f"{name}.md"] = data_card(d)
        for det in sorted({e["shipped"] for caps in reg["datasets"].values()
                           for e in caps.values() if e["shipped"]}):
            files[cards / "models" / f"{det.replace(':', '_')}.md"] = model_card(det, reg)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="riskmesh.registry", description=__doc__.splitlines()[0])
    ap.add_argument("--bench", default=str(BENCH))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--cards", default=None, help="also write data and model cards here")
    ap.add_argument("--check", action="store_true", help="exit 1 if committed files are stale")
    a = ap.parse_args(argv)
    reg = build(Path(a.bench))
    files = _expected(reg, Path(a.out), Path(a.cards) if a.cards else None)
    if a.check:
        stale = [str(p) for p, text in files.items()
                 if not p.is_file() or p.read_text(encoding="utf-8") != text]
        if a.cards:
            stale += [f"{p} (no longer generated; delete it)"
                      for p in sorted(Path(a.cards).glob("*/*.md")) if p not in files]
        if stale:
            print("registry is stale; run `python -m riskmesh.registry --cards docs/cards` "
                  "and commit:\n  " + "\n  ".join(stale))
            return 1
        print(f"registry up to date ({len(files)} files)")
        return 0
    for p, text in files.items():
        _write(p, text)
    if a.cards:
        for p in sorted(Path(a.cards).glob("*/*.md")):
            if p not in files:
                p.unlink()
                print(f"removed card that is no longer generated: {p}")
    for ds, caps in reg["datasets"].items():
        print(f"{ds}: " + ", ".join(f"{cap} -> {e['shipped']}" for cap, e in caps.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
