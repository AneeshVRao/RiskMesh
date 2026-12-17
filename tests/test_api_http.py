"""HTTP-level API checks (RM-M4, RM-L3, RM-L4, RM-N5, RM-I1).

test_api.py proves the payloads carry the frozen numbers without a server.
This file proves what only the web layer can get wrong: which origins may
call it, who may write, what input is refused, and what the audit trail
keeps. Needs fastapi + httpx (the `api` and `dev` extras).

Run:  python tests/test_api_http.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from riskmesh.api.main import create_app  # noqa: E402
from riskmesh.api.settings import DEFAULT_ORIGINS, Settings  # noqa: E402

PASS = 0
FOREIGN = "https://evil.example"


def check(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  ok   {msg}")


def _client(log: Path, **kw) -> TestClient:
    base = {"allowed_origins": DEFAULT_ORIGINS, "review_token": None,
            "show_labels": False, "audit_log": log}
    base.update(kw)
    return TestClient(create_app(Settings(**base)))


def _top_id(c: TestClient) -> str:
    return c.get("/rings").json()["rings"][0]["component_id"]


def test_01_cors_refuses_foreign_origin(log: Path) -> None:
    with _client(log) as c:
        bad = c.options("/rings/x/review", headers={
            "Origin": FOREIGN, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type"})
        assert bad.status_code == 400, bad.status_code
        assert "access-control-allow-origin" not in bad.headers, bad.headers
        good = c.options("/rings/x/review", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type"})
        assert good.status_code == 200, good.status_code
        assert good.headers["access-control-allow-origin"] == "http://localhost:5173"
    check("01 CORS preflight from a foreign origin refused (400); console origin allowed")


def test_02_settings_from_env() -> None:
    s = Settings.from_env({})
    assert s.allowed_origins == DEFAULT_ORIGINS and "*" not in s.allowed_origins
    assert s.review_token is None and s.show_labels is False
    s = Settings.from_env({"RISKMESH_ALLOWED_ORIGINS": "https://a.test, https://b.test",
                           "RISKMESH_REVIEW_TOKEN": "t0k", "RISKMESH_SHOW_LABELS": "1"})
    assert s.allowed_origins == ("https://a.test", "https://b.test"), s.allowed_origins
    assert s.review_token == "t0k" and s.show_labels is True
    assert Settings.from_env({}).live_dir.name == "live"
    assert Settings.from_env({"RISKMESH_LIVE_DIR": "/tmp/runs"}).live_dir == Path("/tmp/runs")
    try:
        Settings.from_env({"RISKMESH_ALLOWED_ORIGINS": "*"})
    except ValueError:
        pass
    else:
        raise AssertionError("a wildcard origin must be refused, not served")
    check("02 settings: localhost defaults, env overrides, wildcard origin refused")


def test_03_review_token(log: Path) -> None:
    with _client(log, review_token="s3cret") as c:
        cid = _top_id(c)
        body = {"action": "review", "analyst": "demo"}
        r = c.post(f"/rings/{cid}/review", json=body)
        assert r.status_code == 401, r.status_code
        r = c.post(f"/rings/{cid}/review", json=body, headers={"X-RiskMesh-Token": "nope"})
        assert r.status_code == 401, r.status_code
        r = c.post(f"/rings/{cid}/review", json=body, headers={"X-RiskMesh-Token": "s3cret"})
        assert r.status_code == 201, (r.status_code, r.text)
    check("03 with a review token set: missing/wrong token -> 401, right token -> 201")


def test_04_query_validation(log: Path) -> None:
    with _client(log) as c:
        assert c.get("/rings?split=bogus").status_code == 422
        assert c.get("/rings?action=nonsense").status_code == 422
        assert c.get("/rings?split=validation&action=escalate").status_code == 200
        cid = _top_id(c)
        r = c.post(f"/rings/{cid}/review", json={"action": "delete-everything"})
        assert r.status_code == 422, r.status_code
    check("04 bad split / action / review action -> 422, not an empty 200")


def test_05_length_caps(log: Path) -> None:
    with _client(log) as c:
        cid = _top_id(c)
        r = c.post(f"/rings/{cid}/review", json={"action": "watch", "note": "x" * 2001})
        assert r.status_code == 422, r.status_code
        r = c.post(f"/rings/{cid}/review", json={"action": "watch", "analyst": "a" * 65})
        assert r.status_code == 422, r.status_code
        r = c.post(f"/rings/{cid}/review", json={"action": "watch", "analyst": "<script>"})
        assert r.status_code == 422, r.status_code
        r = c.post(f"/rings/{cid}/review",
                   json={"action": "watch", "analyst": "a.n-alyst_1", "note": "x" * 2000})
        assert r.status_code == 201, (r.status_code, r.text)
    check("05 note > 2000 chars, analyst > 64 chars or odd characters -> 422")


def test_06_audit_tail_bounded(log: Path) -> None:
    with _client(log) as c:
        cid = _top_id(c)
        for _ in range(30):
            c.post(f"/rings/{cid}/review", json={"action": "allow"})
        ev = c.get(f"/rings/{cid}/evidence").json()
        assert len(ev["audit"]) == 20, len(ev["audit"])
        assert len(json.dumps(ev)) < 400_000, len(json.dumps(ev))
    check("06 evidence returns at most 20 audit records, response stays bounded")


def test_07_audit_snapshot_has_no_labels(log: Path) -> None:
    with _client(log, show_labels=True) as c:
        cid = _top_id(c)
        rec = c.post(f"/rings/{cid}/review", json={"action": "escalate"}).json()
    summary = rec["evidence_snapshot"]["summary"]
    assert "ring_id" not in summary and "is_positive" not in summary, summary
    stored = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert "ring_id" not in stored["evidence_snapshot"]["summary"]
    check("07 audit snapshot keeps no ring_id / is_positive, even in label mode")


def test_08_labels_hidden_by_default(log: Path) -> None:
    with _client(log) as c:
        rows = c.get("/rings").json()["rings"]
        assert all(r["label"] is None and r["is_positive"] is None for r in rows)
        cid = rows[0]["component_id"]
        ev = c.get(f"/rings/{cid}/evidence").json()
        assert ev["summary"]["ring_id"] is None and ev["summary"]["is_positive"] is None
        assert ev["comparison"] is None or ev["comparison"]["subject"]["label"] is None
    with _client(log, show_labels=True) as c:
        rows = c.get("/rings").json()["rings"]
        assert any(r["is_positive"] for r in rows)
        assert any(r["label"] for r in rows)
    check("08 per-row labels hidden unless RISKMESH_SHOW_LABELS=1 (benchmark mode)")


def test_09_hidden_mode_has_no_label_oracle(log: Path) -> None:
    """Review finding: has_family and the opposite-label peer gave labels away."""
    with _client(log, show_labels=True) as c:
        cid = _top_id(c)
        c.post(f"/rings/{cid}/review", json={"action": "watch"})
    # an old-style record written before the fix, still in the log
    old = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    old["evidence_snapshot"]["summary"].update(
        {"ring_id": "ring_x", "is_positive": True, "has_family": False})
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(old) + "\n")
    with _client(log) as c:
        rows = c.get("/rings?split=test").json()["rings"]
        assert all(r["has_family"] is None for r in rows), "has_family served"
        for r in rows:
            ev = c.get(f"/rings/{r['component_id']}/evidence").json()
            assert ev["summary"]["has_family"] is None
            assert ev["comparison"] is None, "label-chosen peer served"
            for rec in ev["audit"]:
                summ = rec["evidence_snapshot"]["summary"]
                for k in ("ring_id", "is_positive", "has_family"):
                    assert k not in summ, (k, summ)
    stored = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert "has_family" not in stored["evidence_snapshot"]["summary"]
    with _client(log, show_labels=True) as c:
        ev = c.get(f"/rings/{cid}/evidence").json()
        assert ev["comparison"] is not None and ev["summary"]["has_family"] is not None
    check("09 hidden mode: no has_family, no label-picked peer, old audit labels stripped")


def test_10_non_ascii_token_is_401(log: Path) -> None:
    with _client(log, review_token="s3cret") as c:
        cid = _top_id(c)
        r = c.post(f"/rings/{cid}/review", json={"action": "review"},
                   headers={"X-RiskMesh-Token": "s\u00e9cret".encode("latin-1")})
        assert r.status_code == 401, r.status_code
    check("10 a token with non-ASCII characters -> 401, not a server error")


def test_11_simple_cross_origin_post_refused(log: Path) -> None:
    """A browser sends these without a preflight, so CORS alone cannot stop them."""
    with _client(log) as c:
        cid = _top_id(c)
        before = log.read_text(encoding="utf-8") if log.exists() else ""
        body = json.dumps({"action": "escalate"})
        for ctype in (None, "text/plain", "application/x-www-form-urlencoded"):
            headers = {"Origin": FOREIGN}
            if ctype:
                headers["Content-Type"] = ctype
            r = c.post(f"/rings/{cid}/review", content=body, headers=headers)
            assert r.status_code == 422, (ctype, r.status_code)
        after = log.read_text(encoding="utf-8") if log.exists() else ""
        assert before == after, "a refused request wrote to the audit log"
    check("11 cross-origin POST without JSON content type -> 422, nothing written")


def test_12_live_runs(log: Path) -> None:
    from riskmesh.live.__main__ import record
    with tempfile.TemporaryDirectory() as td:
        live = Path(td)
        folder, _ = record("synthetic", 1, "normal", live, track=False)
        c = _client(log, live_dir=live)
        runs = c.get("/live/runs").json()["runs"]
        assert [r["name"] for r in runs] == [folder.name]
        body = c.get(f"/live/runs/{folder.name}").json()
        assert body["rings"] is None and body["events"]
        assert c.get("/live/runs/nope").status_code == 404
        assert c.get("/live/runs/..%2F..%2Fetc").status_code == 404
        shown = _client(log, live_dir=live, show_labels=True)
        assert shown.get(f"/live/runs/{folder.name}").json()["rings"]
    check("12 /live/runs lists recorded runs; ring overlay only with labels shown; unknown names 404")


def main() -> None:
    print("RiskMesh API HTTP checks\n")
    with tempfile.TemporaryDirectory() as td:
        log = Path(td) / "audit_log.jsonl"
        test_01_cors_refuses_foreign_origin(log)
        test_02_settings_from_env()
        test_03_review_token(log)
        test_04_query_validation(log)
        test_05_length_caps(log)
        test_06_audit_tail_bounded(log)
        test_07_audit_snapshot_has_no_labels(log)
        test_08_labels_hidden_by_default(log)
        test_09_hidden_mode_has_no_label_oracle(log)
        test_10_non_ascii_token_is_401(log)
        test_11_simple_cross_origin_post_refused(log)
        test_12_live_runs(log)
    print(f"\n{PASS}/{PASS} checks passed")


if __name__ == "__main__":
    main()
