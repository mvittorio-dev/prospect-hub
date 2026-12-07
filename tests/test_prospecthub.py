import base64

import numpy as np
import pytest
from fastapi.testclient import TestClient

from prospecthub.app import bootstrap_admin, create_app
from prospecthub.cli import main
from prospecthub.demo import load_demo
from prospecthub.evaluation import ProspectInputs, evaluate, portfolio, sample_fraction, sample_lognormal
from prospecthub.security import hash_password, make_token, read_token, verify_password

INPUTS = {"fluid": "oil", "grv_mcm": [100, 600], "ntg": [0.5, 0.8], "porosity": [0.15, 0.25],
          "sw": [0.25, 0.45], "fvf": 1.3, "recovery": [0.3, 0.4],
          "risk": {"source": 0.9, "reservoir": 0.7, "trap": 0.6, "seal": 0.8, "timing_migration": 0.85},
          "npv_success_musd": 500, "dry_hole_cost_musd": 60}


# ---------------------------------------------------------------- evaluation
def test_lognormal_matches_p90_p10():
    x = sample_lognormal(100, 600, 200_000, np.random.default_rng(0))
    assert np.percentile(x, 10) == pytest.approx(100, rel=0.02)
    assert np.percentile(x, 90) == pytest.approx(600, rel=0.02)


def test_fraction_stays_in_unit_interval():
    x = sample_fraction(0.02, 0.6, 50_000, np.random.default_rng(1))
    assert x.min() >= 0 and x.max() <= 1


def test_deterministic_case_matches_hand_calculation():
    inp = ProspectInputs.from_dict({**INPUTS, "grv_mcm": [500, 500], "ntg": [0.6, 0.6],
                                    "porosity": [0.2, 0.2], "sw": [0.3, 0.3], "recovery": [0.35, 0.35]})
    r = evaluate(inp, n=100)
    stoiip_mmbbl = 500e6 * 0.6 * 0.2 * 0.7 / 1.3 * 6.289814 / 1e6
    assert r["in_place"]["P50"] == pytest.approx(stoiip_mmbbl, rel=1e-9)
    assert r["recoverable"]["mean"] == pytest.approx(stoiip_mmbbl * 0.35, rel=1e-9)
    assert r["pg"] == pytest.approx(0.9 * 0.7 * 0.6 * 0.8 * 0.85)
    assert r["emv_musd"] == pytest.approx(r["pg"] * 500 - (1 - r["pg"]) * 60)


def test_ordering_and_validation():
    r = evaluate(ProspectInputs.from_dict(INPUTS))
    rec = r["recoverable"]
    assert rec["P90"] < rec["P50"] < rec["P10"] and r["risked_mean_recoverable"] < rec["mean"]
    with pytest.raises(ValueError):
        evaluate(ProspectInputs.from_dict({**INPUTS, "porosity": [0.3, 0.1]}))
    with pytest.raises(ValueError):
        evaluate(ProspectInputs.from_dict({**INPUTS, "risk": {"trap": 1.4}}))


def test_portfolio():
    r = evaluate(ProspectInputs.from_dict(INPUTS))
    one = portfolio([r])
    assert one["p_no_discovery"] == pytest.approx(1 - r["pg"], abs=0.02)
    three = portfolio([r, r, r])
    assert three["p_no_discovery"] == pytest.approx((1 - r["pg"]) ** 3, abs=0.02)


# ---------------------------------------------------------------- security
def test_passwords_and_tokens():
    h = hash_password("correct horse")
    assert verify_password("correct horse", h) and not verify_password("wrong", h)
    with pytest.raises(ValueError):
        hash_password("short")
    assert read_token(make_token("alice")) == "alice"
    assert read_token(make_token("alice", hours=-1)) is None
    assert read_token("garbage") is None


# ---------------------------------------------------------------- web app
@pytest.fixture()
def client():
    app = create_app("sqlite://")
    bootstrap_admin(app.state.Session, "admin", "admin-pass-123")
    c = TestClient(app)
    tok = c.post("/api/token", data={"username": "admin", "password": "admin-pass-123"}).json()["access_token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    return c


def _basic(u, p):
    return {"Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}


def test_create_version_audit(client):
    r = client.post("/api/prospects", json={"name": "Alpha", "basin": "B", "lon": 3.0, "lat": 60.0,
                                            "inputs": INPUTS})
    assert r.status_code == 201
    pid = r.json()["id"]
    assert r.json()["version"] == 1 and 0 < r.json()["pg"] < 1
    upd = client.put(f"/api/prospects/{pid}", json={"inputs": {**INPUTS, "risk": {"trap": 0.3}},
                                                    "note": "new seismic", "status": "prospect"})
    assert upd.json()["version"] == 2 and upd.json()["pg"] == pytest.approx(0.3)
    versions = client.get(f"/api/prospects/{pid}/versions").json()
    assert [v["version"] for v in versions] == [1, 2] and versions[1]["note"] == "new seismic"
    log = client.get("/api/audit").json()
    assert {"create", "update"} <= {a["action"] for a in log}
    assert any("status: lead -> prospect" in a["detail"] for a in log)


def test_validation_errors(client):
    assert client.post("/api/prospects", json={"name": "", "inputs": INPUTS}).status_code == 422
    bad = {**INPUTS, "ntg": [0.9, 0.2]}
    assert client.post("/api/prospects", json={"name": "X", "inputs": bad}).status_code == 422


def test_roles(client):
    client.post("/api/users", json={"username": "val", "password": "viewer-pass-1", "role": "viewer"})
    client.post("/api/prospects", json={"name": "Alpha", "inputs": INPUTS})
    v = TestClient(client.app)
    assert v.get("/api/prospects").status_code == 401
    h = _basic("val", "viewer-pass-1")
    assert v.get("/api/prospects", headers=h).status_code == 200
    assert v.post("/api/prospects", json={"name": "B", "inputs": INPUTS}, headers=h).status_code == 403
    assert v.get("/api/audit", headers=h).status_code == 403
    assert v.get("/api/prospects", headers=_basic("val", "wrong-pass")).status_code == 401


def test_ogc_service_requires_login(client):
    client.post("/api/prospects", json={"name": "Alpha", "lon": 3.0, "lat": 60.0, "inputs": INPUTS})
    client.post("/api/prospects", json={"name": "NoLocation", "inputs": INPUTS})
    anon = TestClient(client.app)
    assert anon.get("/ogc/collections").status_code == 401
    items = anon.get("/ogc/collections/prospects/items", headers=_basic("admin", "admin-pass-123")).json()
    assert items["numberMatched"] == 1                      # prospects without location are not mapped
    assert items["features"][0]["properties"]["name"] == "Alpha"


def test_web_pages_and_exports(client):
    load_demo(client.app.state.Session)
    assert "Aurora" in client.get("/").text
    pid = client.get("/api/prospects").json()[0]["id"]
    page = client.get(f"/prospects/{pid}").text
    assert "Version history" in page and "Audit trail" in page
    client.post(f"/prospects/{pid}/comments", data={"text": "Check the seal risk"})
    assert "Check the seal risk" in client.get(f"/prospects/{pid}").text
    assert client.get("/export/prospects.csv").text.startswith("id,name")
    assert len(client.get("/export/prospects.geojson").json()["features"]) == 5
    port = client.get("/api/portfolio").json()
    assert set(port) == {"MMbbl", "Bcf"}


def test_html_form_creates_version(client):
    form = {"name": "Formy", "status": "lead", "fluid": "oil", "fvf": "1.3", "note": "via form", "lon": "", "lat": ""}
    for k, (lo, hi) in {"grv_mcm": (100, 600), "ntg": (0.5, 0.8), "porosity": (0.15, 0.25),
                        "sw": (0.25, 0.45), "recovery": (0.3, 0.4)}.items():
        form[f"{k}_low"], form[f"{k}_high"] = str(lo), str(hi)
    for k in ("source", "reservoir", "trap", "seal", "timing_migration"):
        form[f"risk_{k}"] = "0.8"
    r = client.post("/prospects/new", data=form, follow_redirects=False)
    assert r.status_code == 303
    assert "Formy" in client.get(r.headers["location"]).text


def test_cli(tmp_path):
    db = f"sqlite:///{tmp_path/'p.db'}"
    assert main(["--db", db, "init", "--admin", "boss", "--password", "boss-pass-123"]) == 0
    assert main(["--db", db, "demo-data"]) == 0
    assert main(["--db", db, "export", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "prospects.geojson").exists()


# ---------------------------------------------------------------- integrity and input checks
def test_stale_save_is_rejected(client):
    pid = client.post("/api/prospects", json={"name": "Alpha", "inputs": INPUTS}).json()["id"]
    # Two people open v1 and both save: the first wins, the second gets a conflict.
    a = client.put(f"/api/prospects/{pid}", json={"inputs": INPUTS, "expected_version": 1, "note": "A"})
    b = client.put(f"/api/prospects/{pid}", json={"inputs": INPUTS, "expected_version": 1, "note": "B"})
    assert a.status_code == 200 and a.json()["version"] == 2
    assert b.status_code == 409
    versions = client.get(f"/api/prospects/{pid}/versions").json()
    assert [v["version"] for v in versions] == [1, 2] and versions[-1]["note"] == "A"
    # The edit form carries the version it was opened at.
    assert 'name="base_version" value="2"' in client.get(f"/prospects/{pid}/edit").text


def test_stale_web_form_is_rejected(client):
    pid = client.post("/api/prospects", json={"name": "Alpha", "inputs": INPUTS}).json()["id"]
    form = {"name": "Alpha", "status": "lead", "fluid": "oil", "fvf": "1.3", "base_version": "1",
            **{f"{k}_{s}": str(v) for k in ("grv_mcm", "ntg", "porosity", "sw", "recovery")
               for s, v in zip(("low", "high"), INPUTS[k])},
            **{f"risk_{k}": str(v) for k, v in INPUTS["risk"].items()}}
    assert client.post(f"/prospects/{pid}/edit", data=form, follow_redirects=False).status_code == 303
    assert client.post(f"/prospects/{pid}/edit", data=form, follow_redirects=False).status_code == 409


def test_database_rejects_duplicate_versions(client):
    from sqlalchemy.exc import IntegrityError
    from prospecthub.db import ProspectVersion
    pid = client.post("/api/prospects", json={"name": "Alpha", "inputs": INPUTS}).json()["id"]
    with client.app.state.Session() as s:
        s.add(ProspectVersion(prospect_id=pid, version=1, author="x", inputs={}, results={}))
        with pytest.raises(IntegrityError):
            s.commit()


def test_simultaneous_saves_keep_versions_unique(tmp_path):
    import threading
    app = create_app(f"sqlite:///{tmp_path / 'race.db'}")
    bootstrap_admin(app.state.Session, "admin", "admin-pass-123")
    c = TestClient(app)
    c.headers.update(_basic("admin", "admin-pass-123"))
    pid = c.post("/api/prospects", json={"name": "Alpha", "inputs": INPUTS}).json()["id"]
    codes, start = [], threading.Barrier(4)

    def save(i):
        start.wait()
        codes.append(c.put(f"/api/prospects/{pid}", json={"inputs": INPUTS, "note": str(i)}).status_code)

    threads = [threading.Thread(target=save, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    nums = [v["version"] for v in c.get(f"/api/prospects/{pid}/versions").json()]
    assert len(nums) == len(set(nums)) == 1 + codes.count(200)
    assert set(codes) <= {200, 409}, codes


def test_legacy_database_gets_unique_index(tmp_path):
    import sqlite3
    from prospecthub.db import make_session_factory
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)          # the table as created before the constraint existed
    con.execute("CREATE TABLE prospect_versions (id INTEGER PRIMARY KEY, prospect_id INTEGER, "
                "version INTEGER, author VARCHAR(80), created_at DATETIME, note TEXT, inputs JSON, results JSON)")
    con.commit(); con.close()
    make_session_factory(f"sqlite:///{path}")
    con = sqlite3.connect(path)
    names = [r[1] for r in con.execute("PRAGMA index_list('prospect_versions')")]
    con.close()
    assert "ux_prospect_version" in names


def test_legacy_duplicates_are_reported_not_changed(tmp_path):
    import sqlite3
    from prospecthub.db import make_session_factory
    path = tmp_path / "dup.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE prospect_versions (id INTEGER PRIMARY KEY, prospect_id INTEGER, "
                "version INTEGER, author VARCHAR(80), created_at DATETIME, note TEXT, inputs JSON, results JSON)")
    con.executemany("INSERT INTO prospect_versions (prospect_id, version, author, note, inputs, results) "
                    "VALUES (1, ?, 'x', '', '{}', '{}')", [(1,), (2,), (2,)])
    con.commit(); con.close()
    with pytest.warns(UserWarning, match="duplicate version numbers"):
        make_session_factory(f"sqlite:///{path}")
    con = sqlite3.connect(path)
    assert con.execute("SELECT COUNT(*) FROM prospect_versions").fetchone()[0] == 3
    con.close()


@pytest.mark.parametrize("body", [
    {"name": "X", "lat": 95.0},
    {"name": "X", "lon": "east"},
    {"name": "X", "status": "maybe"},
    {"name": "   "},
    {"name": "X", "inputs": {**INPUTS, "grv_mcm": ["a", "b"]}},
    {"name": "X", "inputs": {**INPUTS, "grv_mcm": [100]}},
    {"name": "X", "inputs": {**INPUTS, "porosity": [float("nan"), 0.2]}},
    {"name": "X", "inputs": {**INPUTS, "risk": {"Seal": 0.5}}},
    {"name": "X", "inputs": {**INPUTS, "risk": {"trap": "high"}}},
    {"name": "X", "inputs": {**INPUTS, "fvf": "x"}},
    {"name": "X", "inputs": {**INPUTS, "dry_hole_cost_musd": -5}},
])
def test_bad_input_gives_422_not_500(client, body):
    import json
    body.setdefault("inputs", INPUTS)
    r = client.post("/api/prospects", content=json.dumps(body), headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_bad_web_form_gives_422(client):
    r = client.post("/prospects/new", data={"name": "X", "lat": "north"}, follow_redirects=False)
    assert r.status_code == 422
    r = client.post("/prospects/new", data={"name": "X", "status": "lead", "fluid": "oil"}, follow_redirects=False)
    assert r.status_code == 422       # missing numeric fields


def test_partial_risk_is_filled_and_stored_explicitly():
    inp = ProspectInputs.from_dict({**INPUTS, "risk": {"trap": 0.5}})
    assert inp.risk == {"source": 1.0, "reservoir": 1.0, "trap": 0.5, "seal": 1.0, "timing_migration": 1.0}
    assert evaluate(inp)["pg"] == pytest.approx(0.5)
