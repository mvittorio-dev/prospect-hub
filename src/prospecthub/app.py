"""FastAPI application: web pages, JSON API, exports and an OGC API - Features service.

Authentication accepts a session cookie (web pages), a Bearer token (``POST /api/token``)
or HTTP Basic credentials. Basic auth lets ArcGIS Pro and QGIS connect to ``/ogc`` with a
username and password, so the feature service obeys the same roles as the web app.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import pathlib
from typing import Optional

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from .db import ROLES, STATUSES, AuditLog, Comment, Prospect, ProspectVersion, User, make_session_factory, utcnow
from .evaluation import RISK_FACTORS, ProspectInputs, evaluate, portfolio
from .security import hash_password, make_token, read_token, verify_password

TEMPLATES = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / "templates"))
RANGE_FIELDS = ["grv_mcm", "ntg", "porosity", "sw", "recovery"]


def create_app(database_url: Optional[str] = None) -> FastAPI:
    Session = make_session_factory(database_url)
    app = FastAPI(title="Prospect Hub", description="Share, version and risk exploration prospects")
    app.state.Session = Session

    # ------------------------------------------------------------------ auth
    def user_from_request(request: Request) -> Optional[User]:
        name = None
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            name = read_token(auth[7:])
        elif auth.lower().startswith("basic "):
            try:
                u, p = base64.b64decode(auth[6:]).decode().split(":", 1)
            except Exception:
                u, p = "", ""
            with Session() as s:
                user = s.scalar(select(User).where(User.username == u))
                return user if user and verify_password(p, user.password_hash) else None
        elif request.cookies.get("ph_session"):
            name = read_token(request.cookies["ph_session"])
        if not name:
            return None
        with Session() as s:
            return s.scalar(select(User).where(User.username == name))

    def need(role: str):
        def dep(request: Request) -> User:
            user = user_from_request(request)
            if user is None:
                if "text/html" in request.headers.get("accept", ""):
                    raise HTTPException(303, headers={"Location": "/login"})
                raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Basic"})
            if ROLES.index(user.role) < ROLES.index(role):
                raise HTTPException(403, f"requires role '{role}'")
            return user
        return dep

    def audit(s, user, action, pid=None, detail=""):
        s.add(AuditLog(username=user.username, action=action, prospect_id=pid, detail=detail))

    # ------------------------------------------------------------------ core operations
    def check_base_version(p: Prospect, expected) -> None:
        """Optimistic locking: refuse a save made from an out-of-date copy of the prospect.

        ``expected`` is the version the user was editing (``expected_version`` in the API,
        the hidden ``base_version`` field in the edit form). Omitted means "don't check",
        which keeps older API clients working; the unique constraint still applies.
        """
        if expected in (None, ""):
            return
        try:
            expected = int(expected)
        except (TypeError, ValueError):
            raise HTTPException(422, "expected_version must be an integer")
        current = p.latest.version if p.latest else 0
        if expected != current:
            raise HTTPException(409, f"prospect was changed by someone else: you edited v{expected}, "
                                     f"the latest is v{current}. Reload, review the changes and save again.")

    def check_fields(name=None, status=None, lon=None, lat=None) -> None:
        if name is not None and not str(name).strip():
            raise HTTPException(422, "name is required")
        if status is not None and status not in STATUSES:
            raise HTTPException(422, f"status must be one of {STATUSES}")
        for label, v, lim in (("lon", lon, 180), ("lat", lat, 90)):
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise HTTPException(422, f"{label} must be a number")
            if not -lim <= v <= lim:
                raise HTTPException(422, f"{label} must be between -{lim} and {lim}")

    def commit_or_conflict(s) -> None:
        """Commit; if another save took the same version number first, report a conflict."""
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            raise HTTPException(409, "prospect was changed by someone else at the same time. "
                                     "Reload, review the changes and save again.")

    def save_version(s, p: Prospect, user: User, inputs: dict, note: str):
        try:
            inp = ProspectInputs.from_dict(inputs)
        except ValueError as e:
            raise HTTPException(422, str(e))
        errs = inp.validate()
        if errs:
            raise HTTPException(422, "; ".join(errs))
        results = evaluate(inp)
        # Read the latest number from the database, not the in-memory list, so the
        # constraint is what decides between two simultaneous saves.
        n = (s.scalar(select(func.max(ProspectVersion.version))
                      .where(ProspectVersion.prospect_id == p.id)) or 0) + 1
        p.versions.append(ProspectVersion(version=n, author=user.username, note=note,
                                          inputs=inputs, results=results))
        p.updated_at = utcnow()
        return n

    def summary(p: Prospect) -> dict:
        v = p.latest
        r = v.results if v else {}
        rec = r.get("recoverable", {})
        return {"id": p.id, "name": p.name, "basin": p.basin, "block": p.block, "play": p.play,
                "status": p.status, "lon": p.lon, "lat": p.lat, "owner": p.owner,
                "version": v.version if v else None, "updated_at": p.updated_at.isoformat(),
                "unit": r.get("unit"), "pg": r.get("pg"), "rec_p90": rec.get("P90"),
                "rec_p50": rec.get("P50"), "rec_p10": rec.get("P10"), "rec_mean": rec.get("mean"),
                "risked_mean": r.get("risked_mean_recoverable"), "emv_musd": r.get("emv_musd")}

    def all_prospects(s):
        return s.scalars(select(Prospect).order_by(Prospect.name)).all()

    def portfolio_stats(s):
        by_unit = {}
        for p in all_prospects(s):
            if p.latest and p.status not in ("drilled-dry", "dropped", "drilled-discovery"):
                by_unit.setdefault(p.latest.results["unit"], []).append(p.latest.results)
        return {u: portfolio(items) for u, items in by_unit.items()}

    def get_prospect(s, pid) -> Prospect:
        p = s.get(Prospect, pid)
        if p is None:
            raise HTTPException(404, "prospect not found")
        return p

    def prospect_fc():
        with Session() as s:
            feats = []
            for p in all_prospects(s):
                if p.lon is None or p.lat is None:
                    continue
                props = summary(p)
                feats.append({"type": "Feature", "id": p.id, "properties": props,
                              "geometry": {"type": "Point", "coordinates": [p.lon, p.lat]}})
            return {"type": "FeatureCollection", "features": feats}

    app.state.prospect_fc = prospect_fc

    # ------------------------------------------------------------------ JSON API
    @app.post("/api/token")
    def api_token(username: str = Form(...), password: str = Form(...)):
        with Session() as s:
            u = s.scalar(select(User).where(User.username == username))
            if not u or not verify_password(password, u.password_hash):
                raise HTTPException(401, "invalid credentials")
            return {"access_token": make_token(u.username), "token_type": "bearer", "role": u.role}

    @app.get("/api/prospects")
    def api_list(user: User = Depends(need("viewer"))):
        with Session() as s:
            return [summary(p) for p in all_prospects(s)]

    @app.post("/api/prospects", status_code=201)
    def api_create(body: dict, user: User = Depends(need("editor"))):
        with Session() as s:
            p = Prospect(**{k: body.get(k) for k in ("name", "basin", "block", "play", "lon", "lat")
                            if body.get(k) is not None}, status=body.get("status", "lead"),
                         owner=user.username)
            check_fields(name=p.name or "", status=p.status, lon=p.lon, lat=p.lat)
            s.add(p)
            s.flush()
            save_version(s, p, user, body.get("inputs", {}), body.get("note", "initial version"))
            audit(s, user, "create", p.id, p.name)
            commit_or_conflict(s)
            return summary(p)

    @app.get("/api/prospects/{pid}")
    def api_get(pid: int, user: User = Depends(need("viewer"))):
        with Session() as s:
            p = get_prospect(s, pid)
            return {**summary(p), "inputs": p.latest.inputs if p.latest else None,
                    "results": p.latest.results if p.latest else None}

    @app.put("/api/prospects/{pid}")
    def api_update(pid: int, body: dict, user: User = Depends(need("editor"))):
        with Session() as s:
            p = get_prospect(s, pid)
            check_base_version(p, body.get("expected_version"))
            check_fields(**{k: body[k] for k in ("name", "status", "lon", "lat") if k in body})
            changed = []
            for k in ("name", "basin", "block", "play", "status", "lon", "lat"):
                if k in body and getattr(p, k) != body[k]:
                    changed.append(f"{k}: {getattr(p, k)} -> {body[k]}")
                    setattr(p, k, body[k])
            if "inputs" in body:
                n = save_version(s, p, user, body["inputs"], body.get("note", ""))
                changed.append(f"new version v{n}")
            p.updated_at = utcnow()
            audit(s, user, "update", p.id, "; ".join(changed) or "no change")
            commit_or_conflict(s)
            return summary(p)

    @app.get("/api/prospects/{pid}/versions")
    def api_versions(pid: int, user: User = Depends(need("viewer"))):
        with Session() as s:
            p = get_prospect(s, pid)
            return [{"version": v.version, "author": v.author, "created_at": v.created_at.isoformat(),
                     "note": v.note, "inputs": v.inputs, "results": v.results} for v in p.versions]

    @app.get("/api/portfolio")
    def api_portfolio(user: User = Depends(need("viewer"))):
        with Session() as s:
            return portfolio_stats(s)

    @app.get("/api/audit")
    def api_audit(user: User = Depends(need("admin"))):
        with Session() as s:
            rows = s.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(500)).all()
            return [{"at": a.at.isoformat(), "user": a.username, "action": a.action,
                     "prospect_id": a.prospect_id, "detail": a.detail} for a in rows]

    @app.post("/api/users", status_code=201)
    def api_add_user(body: dict, user: User = Depends(need("admin"))):
        if body.get("role") not in ROLES:
            raise HTTPException(422, f"role must be one of {ROLES}")
        with Session() as s:
            if s.scalar(select(User).where(User.username == body.get("username"))):
                raise HTTPException(409, "username exists")
            try:
                s.add(User(username=body["username"], role=body["role"],
                           password_hash=hash_password(body.get("password", ""))))
            except ValueError as e:
                raise HTTPException(422, str(e))
            audit(s, user, "add_user", None, f"{body['username']} ({body['role']})")
            s.commit()
        return {"username": body["username"], "role": body["role"]}

    # ------------------------------------------------------------------ exports
    @app.get("/export/prospects.csv")
    def export_csv(user: User = Depends(need("viewer"))):
        with Session() as s:
            rows = [summary(p) for p in all_prospects(s)]
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=prospects.csv"})

    @app.get("/export/prospects.geojson")
    def export_geojson(user: User = Depends(need("viewer"))):
        return JSONResponse(prospect_fc(), media_type="application/geo+json")

    # ------------------------------------------------------------------ OGC API - Features
    from .ogcapi import create_app as create_ogc
    ogc = create_ogc({"prospects": {"title": "Exploration prospects",
                                    "description": "Latest evaluated version of each prospect",
                                    "loader": prospect_fc}},
                     "Prospect Hub", "Exploration prospects (OGC API - Features)")

    @ogc.middleware("http")
    async def ogc_auth(request: Request, call_next):
        if user_from_request(request) is None:
            return JSONResponse({"detail": "authentication required"}, status_code=401,
                                headers={"WWW-Authenticate": 'Basic realm="prospecthub"'})
        return await call_next(request)

    app.mount("/ogc", ogc)

    # ------------------------------------------------------------------ web pages
    def page(request, name, **ctx):
        return TEMPLATES.TemplateResponse(request, name, {"risk_factors": RISK_FACTORS,
                                                          "statuses": STATUSES, **ctx})

    def form_inputs(form) -> dict:
        def f(k):
            try:
                return float(form[k])
            except KeyError:
                raise HTTPException(422, f"{k} is required")
            except (TypeError, ValueError):
                raise HTTPException(422, f"{k} must be a number")
        d = {"fluid": form.get("fluid", "oil"), "fvf": f("fvf"),
             "risk": {k: f(f"risk_{k}") for k in RISK_FACTORS}}
        for k in RANGE_FIELDS:
            d[k] = [f(f"{k}_low"), f(f"{k}_high")]
        for k in ("npv_success_musd", "dry_hole_cost_musd"):
            if form.get(k) not in (None, ""):
                d[k] = f(k)
        return d

    def opt_float(v, label="value"):
        if v in (None, ""):
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            raise HTTPException(422, f"{label} must be a number")

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return page(request, "login.html", error=None)

    @app.post("/login")
    def login(request: Request, username: str = Form(...), password: str = Form(...)):
        with Session() as s:
            u = s.scalar(select(User).where(User.username == username))
        if not u or not verify_password(password, u.password_hash):
            return page(request, "login.html", error="Invalid username or password")
        r = RedirectResponse("/", 303)
        r.set_cookie("ph_session", make_token(u.username), httponly=True, samesite="lax")
        return r

    @app.get("/logout")
    def logout():
        r = RedirectResponse("/login", 303)
        r.delete_cookie("ph_session")
        return r

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, user: User = Depends(need("viewer"))):
        with Session() as s:
            rows = [summary(p) for p in all_prospects(s)]
            return page(request, "index.html", user=user, rows=rows, port=portfolio_stats(s))

    @app.get("/prospects/new", response_class=HTMLResponse)
    def new_page(request: Request, user: User = Depends(need("editor"))):
        return page(request, "form.html", user=user, p=None, inp=ProspectInputs().__dict__)

    @app.post("/prospects/new")
    async def new_submit(request: Request, user: User = Depends(need("editor"))):
        form = await request.form()
        lon, lat = opt_float(form.get("lon"), "lon"), opt_float(form.get("lat"), "lat")
        check_fields(name=form.get("name", ""), status=form.get("status", "lead"), lon=lon, lat=lat)
        with Session() as s:
            p = Prospect(name=form["name"].strip(), basin=form.get("basin", ""), block=form.get("block", ""),
                         play=form.get("play", ""), status=form.get("status", "lead"),
                         lon=lon, lat=lat, owner=user.username)
            s.add(p)
            s.flush()
            save_version(s, p, user, form_inputs(form), form.get("note", "initial version"))
            audit(s, user, "create", p.id, p.name)
            commit_or_conflict(s)
            return RedirectResponse(f"/prospects/{p.id}", 303)

    @app.get("/prospects/{pid}", response_class=HTMLResponse)
    def detail(pid: int, request: Request, user: User = Depends(need("viewer"))):
        with Session() as s:
            p = get_prospect(s, pid)
            log = s.scalars(select(AuditLog).where(AuditLog.prospect_id == pid)
                            .order_by(AuditLog.at.desc())).all()
            return page(request, "prospect.html", user=user, p=p, log=log, versions=list(reversed(p.versions)))

    @app.get("/prospects/{pid}/edit", response_class=HTMLResponse)
    def edit_page(pid: int, request: Request, user: User = Depends(need("editor"))):
        with Session() as s:
            p = get_prospect(s, pid)
            inp = ProspectInputs.from_dict(p.latest.inputs).__dict__
            return page(request, "form.html", user=user, p=p, inp=inp)

    @app.post("/prospects/{pid}/edit")
    async def edit_submit(pid: int, request: Request, user: User = Depends(need("editor"))):
        form = await request.form()
        lon, lat = opt_float(form.get("lon"), "lon"), opt_float(form.get("lat"), "lat")
        with Session() as s:
            p = get_prospect(s, pid)
            check_base_version(p, form.get("base_version"))
            check_fields(name=form.get("name", p.name), status=form.get("status", p.status), lon=lon, lat=lat)
            for k in ("name", "basin", "block", "play", "status"):
                setattr(p, k, form.get(k, getattr(p, k)))
            p.lon, p.lat = lon, lat
            n = save_version(s, p, user, form_inputs(form), form.get("note", ""))
            audit(s, user, "update", p.id, f"new version v{n}: {form.get('note', '')}")
            commit_or_conflict(s)
        return RedirectResponse(f"/prospects/{pid}", 303)

    @app.post("/prospects/{pid}/comments")
    def add_comment(pid: int, text: str = Form(...), user: User = Depends(need("viewer"))):
        with Session() as s:
            p = get_prospect(s, pid)
            p.comments.append(Comment(author=user.username, text=text))
            audit(s, user, "comment", pid, text[:120])
            s.commit()
        return RedirectResponse(f"/prospects/{pid}", 303)

    return app


def bootstrap_admin(Session, username: str, password: str):
    with Session() as s:
        if s.scalar(select(User).where(User.username == username)):
            return False
        s.add(User(username=username, role="admin", password_hash=hash_password(password)))
        s.commit()
        return True
