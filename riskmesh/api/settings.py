"""Runtime settings for the API, read from the environment once at startup.

RM-M4 / RM-I1 (audit remediation). Three things used to be fixed in code:
every origin was allowed, the one write route was open, and per-row ground
truth was always served. Each is now a setting with a safe default.

  RISKMESH_ALLOWED_ORIGINS  comma-separated origins that may call the API.
                            Default: the Vite console and the mockup server
                            on localhost. "*" is refused, not served.
  RISKMESH_REVIEW_TOKEN     when set, POST /rings/{id}/review needs the header
                            X-RiskMesh-Token with this value (401 otherwise).
                            Unset keeps the local demo working; the origin
                            list above is then what stops other web pages.
  RISKMESH_SHOW_LABELS      "1" serves per-row ground truth (ring id,
                            is_positive) for the benchmark explainer. Default
                            hides it, so an analyst sees what a real analyst
                            would. Aggregate metrics are not affected.
  RISKMESH_AUDIT_LOG        path of the append-only review log.
  RISKMESH_LIVE_DIR         folder of recorded live runs for the Live page
                            (roadmap M6). Default: experiments/live.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .audit import LOG

LIVE_DIR = Path(__file__).resolve().parents[2] / "experiments" / "live"

DEFAULT_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
)


@dataclass(frozen=True)
class Settings:
    allowed_origins: tuple[str, ...] = DEFAULT_ORIGINS
    review_token: str | None = None
    show_labels: bool = False
    audit_log: Path = LOG
    live_dir: Path = LIVE_DIR

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        raw = env.get("RISKMESH_ALLOWED_ORIGINS", "").strip()
        origins = tuple(o.strip() for o in raw.split(",") if o.strip()) or DEFAULT_ORIGINS
        if "*" in origins:
            raise ValueError(
                "RISKMESH_ALLOWED_ORIGINS='*' would let any web page write to the "
                "audit trail; list the console's origins instead")
        return cls(
            allowed_origins=origins,
            review_token=env.get("RISKMESH_REVIEW_TOKEN") or None,
            show_labels=env.get("RISKMESH_SHOW_LABELS", "") == "1",
            audit_log=Path(env["RISKMESH_AUDIT_LOG"]) if env.get("RISKMESH_AUDIT_LOG") else LOG,
            live_dir=Path(env["RISKMESH_LIVE_DIR"]) if env.get("RISKMESH_LIVE_DIR") else LIVE_DIR,
        )
