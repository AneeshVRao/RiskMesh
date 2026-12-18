"""HTTP routing. Thin by design -- every body comes from `payloads`.

The 8 endpoints named in the PRD: six are pure reads of frozen artifacts, one
derives a response from them, and exactly one writes. Two more read recorded
live runs from disk (roadmap M6).
"""

from __future__ import annotations

import hmac
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from . import audit, live_payloads, payloads
from .settings import Settings

router = APIRouter()

# RM-L3: typed so a typo is a 422, not an empty 200 that reads as "no rings".
Split = Literal["train", "validation", "test"]
Action = Literal["allow", "watch", "review", "escalate"]
if set(Action.__args__) != set(audit.ACTIONS):
    raise RuntimeError("routes.Action and audit.ACTIONS disagree")

# Ground truth never goes into the audit trail (RM-N5): a review study using
# the log would otherwise record the answer next to the analyst's decision.
_LABEL_FIELDS = payloads.LABEL_FIELDS


def _arts(request: Request):
    return request.app.state.artifacts


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _found(value, component_id: str):
    if value is None:
        raise HTTPException(404, f"unknown component {component_id!r}")
    return value


@router.get("/rings")
def get_rings(request: Request, split: Split = payloads.DEFAULT_SPLIT,
              action: Action | None = None):
    return payloads.rings(_arts(request), split=split, action=action,
                          show_labels=_settings(request).show_labels)


@router.get("/rings/{component_id}")
def get_ring(request: Request, component_id: str):
    return _found(payloads.ring(_arts(request), component_id,
                                _settings(request).show_labels), component_id)


@router.get("/rings/{component_id}/evidence")
def get_evidence(request: Request, component_id: str):
    st = _settings(request)
    return _found(payloads.evidence(_arts(request), component_id, st.show_labels,
                                    st.audit_log), component_id)


class ReviewIn(BaseModel):
    action: Action = Field(..., description="allow | watch | review | escalate")
    # RM-L4: bounded so one request cannot grow every later evidence response.
    analyst: str = Field("demo", min_length=1, max_length=64,
                         pattern=r"^[A-Za-z0-9 ._@-]+$")
    note: str | None = Field(None, max_length=2000)


@router.post("/rings/{component_id}/review", status_code=201)
def post_review(request: Request, component_id: str, body: ReviewIn,
                x_riskmesh_token: str | None = Header(default=None)):
    """Appends to the audit trail. Blocks nothing, changes no frozen artifact.

    The UI says "written to audit trail - no auto-block" under the action bar;
    this endpoint is what makes that literally true rather than aspirational.
    """
    st = _settings(request)
    if st.review_token is not None and not (
            x_riskmesh_token
            and hmac.compare_digest(x_riskmesh_token.encode("utf-8"),
                                st.review_token.encode("utf-8"))):
        raise HTTPException(401, "review token missing or wrong")
    arts = _arts(request)
    ev = _found(payloads.evidence(arts, component_id, True, st.audit_log), component_id)
    summary = {k: v for k, v in ev["summary"].items() if k not in _LABEL_FIELDS}
    try:
        rec = audit.record(
            component_id, body.action,
            score=ev["score"], band=arts.band,
            system_action=ev["action"], fingerprint=arts.fingerprint,
            snapshot={"signals": ev["decomposition"]["signals"],
                      "summary": summary},
            analyst=body.analyst, note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return audit.append(rec, st.audit_log)


@router.get("/metrics")
def get_metrics(request: Request):
    return payloads.metrics(_arts(request))


@router.get("/threshold-analysis")
def get_threshold_analysis(request: Request):
    return payloads.threshold_analysis(_arts(request))


@router.get("/live/runs")
def get_live_runs(request: Request):
    return live_payloads.live_runs(_settings(request).live_dir)


@router.get("/live/runs/{name}")
def get_live_run(request: Request, name: str):
    st = _settings(request)
    run = live_payloads.live_run(st.live_dir, name, show_labels=st.show_labels)
    if run is None:
        raise HTTPException(404, f"unknown live run {name!r}")
    return run


@router.get("/benchmark")
def get_benchmark(request: Request):
    return payloads.benchmark(_arts(request))


class ExplainIn(BaseModel):
    component_id: str
    audience: str = "analyst"


@router.post("/explain")
def post_explain(request: Request, body: ExplainIn):
    """Grounded narration. Currently the deterministic fallback only.

    The request carries no numbers by design: the caller names a component and
    the server reads the frozen evidence itself, so a client cannot induce a
    narration the detector never supported.

    No model is wired. Per the PRD's Tier 1 fallback rule this is the first
    thing to cut, and the deterministic composition below -- the scorer's own
    `detail` strings, in contribution order -- is already what the mockups show.
    """
    arts = _arts(request)
    ev = _found(payloads.evidence(arts, body.component_id), body.component_id)
    weighted = [s for s in ev["decomposition"]["signals"] if s["weighted"]]
    text = ". ".join(s["detail"] for s in weighted[:3]) + "."
    return {
        "component_id": body.component_id,
        "text": text,
        "grounded_in": [s["name"] for s in weighted[:3]],
        "config_fingerprint": arts.fingerprint,
        "fallback_used": True,
        "note": "deterministic composition of frozen detail strings; no model called",
    }
