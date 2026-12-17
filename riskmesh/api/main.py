"""FastAPI app assembly.  Run:  uvicorn riskmesh.api.main:app --reload

Artifacts load once at startup and the fingerprint check runs there, so a
mixed-vintage set fails the process rather than a request. That is deliberate:
an API quietly serving eval_report from one run and components.csv from another
would be wrong in a way no endpoint could detect.

Settings (allowed origins, review token, label mode, audit log path) come from
the environment; see `settings.py`. `create_app()` takes them explicitly so the
HTTP tests can build an app per case.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .artifacts import Artifacts
from .routes import router
from .settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Loading here means a mixed-vintage artifact set fails the process at
        # startup rather than surfacing as a wrong number in a response.
        app.state.artifacts = Artifacts()
        yield

    app = FastAPI(
        title="RiskMesh",
        description="API over the frozen Tier 0/Tier 1 benchmark artifacts. "
                    "Scores are never recomputed live; the only write is the "
                    "append-only review log.",
        version="1.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings

    # RM-M4: only the console's own origins. A page on any other site gets
    # no CORS headers, so the browser blocks its reads and its preflighted
    # JSON POST. A "simple" cross-origin POST (no preflight: text/plain, a form,
    # or no Content-Type) is refused by FastAPI's strict JSON content-type check
    # with 422 before the route runs; tests/test_api_http.py test_11 pins that.
    # Set RISKMESH_REVIEW_TOKEN when the server is reachable from anything but
    # this machine: there is no Host check, so loopback-only is assumed.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-RiskMesh-Token"],
    )

    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        arts = app.state.artifacts
        return {"status": "ok",
                "config_fingerprint": arts.fingerprint,
                "components": len(arts.components),
                "band": arts.band,
                "labels_shown": settings.show_labels,
                "review_token_required": settings.review_token is not None}

    return app


app = create_app()
