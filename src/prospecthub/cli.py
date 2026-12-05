"""Command line: ``prospecthub init | add-user | demo-data | serve | export``.

Configuration comes from environment variables:
``DATABASE_URL`` (default ``sqlite:///prospecthub.db``) and ``PROSPECTHUB_SECRET``
(signing key for sessions; set it in production so logins survive restarts).
"""
from __future__ import annotations

import argparse
import getpass
import pathlib
import sys

from sqlalchemy import select

from .db import ROLES, Prospect, User, make_session_factory
from .security import hash_password


def _password(arg):
    return arg or getpass.getpass("Password (min 8 characters): ")


def main(argv=None):
    p = argparse.ArgumentParser(prog="prospecthub", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", help="database URL (overrides DATABASE_URL)")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init", help="create the database and the first admin user")
    i.add_argument("--admin", required=True)
    i.add_argument("--password")
    u = sub.add_parser("add-user", help="add a user")
    u.add_argument("username")
    u.add_argument("--role", choices=ROLES, default="viewer")
    u.add_argument("--password")
    d = sub.add_parser("demo-data", help="load five fictitious prospects (for trying the app)")
    d.add_argument("--owner", default="demo")
    s = sub.add_parser("serve", help="run the web app (OGC API at /ogc)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    e = sub.add_parser("export", help="write the prospects layer for ArcGIS Pro / QGIS / GeoLibre")
    e.add_argument("folder")
    e.add_argument("--format", default="geojson", choices=["geojson", "gpkg", "parquet", "fgb"])
    a = p.parse_args(argv)

    Session = make_session_factory(a.db)
    if a.cmd in ("init", "add-user"):
        name = a.admin if a.cmd == "init" else a.username
        role = "admin" if a.cmd == "init" else a.role
        with Session() as ss:
            if ss.scalar(select(User).where(User.username == name)):
                print(f"user '{name}' already exists")
                return 1
            ss.add(User(username=name, role=role, password_hash=hash_password(_password(a.password))))
            ss.commit()
        print(f"created {role} '{name}'")
    elif a.cmd == "demo-data":
        from .demo import load_demo
        print(f"loaded {load_demo(Session, a.owner)} demo prospects")
    elif a.cmd == "serve":  # pragma: no cover
        import uvicorn
        from .app import create_app
        uvicorn.run(create_app(a.db), host=a.host, port=a.port)
    elif a.cmd == "export":
        from .gis_layers import build_layer
        from .gisio import export
        print(export(build_layer("prospects", a.db), pathlib.Path(a.folder) / f"prospects.{a.format}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
