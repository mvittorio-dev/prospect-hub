"""Database models. SQLite by default; set DATABASE_URL for PostgreSQL in production.

Every change to a prospect's technical inputs creates a new immutable ``ProspectVersion``
and an ``AuditLog`` entry, so the team can always see who changed what, when and why.
"""
from __future__ import annotations

import datetime as dt
import os
import warnings

from sqlalchemy import (JSON, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
                        create_engine, func, inspect, select, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

ROLES = ("viewer", "editor", "admin")
STATUSES = ("lead", "prospect", "drill-ready", "drilled-discovery", "drilled-dry", "dropped")


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="viewer")


class Prospect(Base):
    __tablename__ = "prospects"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    basin: Mapped[str] = mapped_column(String(120), default="")
    block: Mapped[str] = mapped_column(String(120), default="")
    play: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(32), default="lead")
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    owner: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    versions: Mapped[list["ProspectVersion"]] = relationship(
        back_populates="prospect", order_by="ProspectVersion.version", cascade="all, delete-orphan")
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="prospect", order_by="Comment.created_at", cascade="all, delete-orphan")

    @property
    def latest(self):
        return self.versions[-1] if self.versions else None


class ProspectVersion(Base):
    __tablename__ = "prospect_versions"
    # Two saves of the same prospect can never produce the same version number: the
    # database rejects the second one, and the app reports a conflict instead.
    __table_args__ = (UniqueConstraint("prospect_id", "version", name="uq_prospect_version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prospect_id: Mapped[int] = mapped_column(ForeignKey("prospects.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str] = mapped_column(Text, default="")
    inputs: Mapped[dict] = mapped_column(JSON)
    results: Mapped[dict] = mapped_column(JSON)
    prospect: Mapped[Prospect] = relationship(back_populates="versions")


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prospect_id: Mapped[int] = mapped_column(ForeignKey("prospects.id"), index=True)
    author: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    text: Mapped[str] = mapped_column(Text)
    prospect: Mapped[Prospect] = relationship(back_populates="comments")


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    username: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(40))
    prospect_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")


def duplicate_versions(engine) -> list[tuple[int, int, int]]:
    """(prospect_id, version, count) for version numbers stored more than once."""
    q = (select(ProspectVersion.prospect_id, ProspectVersion.version, func.count())
         .group_by(ProspectVersion.prospect_id, ProspectVersion.version).having(func.count() > 1))
    with engine.connect() as c:
        return [tuple(r) for r in c.execute(q)]


def _ensure_version_index(engine) -> None:
    """Give databases created before the unique constraint the same guarantee.

    ``create_all`` does not alter existing tables, so a unique index is added instead. If
    the database already holds duplicate version numbers (from the old race), the index
    cannot be created: the duplicates are reported and left untouched for an admin to
    review, and the app still rejects stale saves through its version check.
    """
    if any(ix.get("name") in ("ux_prospect_version", "uq_prospect_version")
           or (ix.get("unique") and ix.get("column_names") == ["prospect_id", "version"])
           for ix in inspect(engine).get_indexes("prospect_versions")) or any(
           uc.get("column_names") == ["prospect_id", "version"]
           for uc in inspect(engine).get_unique_constraints("prospect_versions")):
        return
    dups = duplicate_versions(engine)
    if dups:
        warnings.warn("prospect_versions holds duplicate version numbers (prospect_id, version, count): "
                      f"{dups}. Review them; the unique index was not added.", stacklevel=2)
        return
    with engine.begin() as c:
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_prospect_version "
                       "ON prospect_versions (prospect_id, version)"))


def make_session_factory(url: str | None = None):
    url = url or os.environ.get("DATABASE_URL", "sqlite:///prospecthub.db")
    kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
    if url == "sqlite://":
        from sqlalchemy.pool import StaticPool
        kw["poolclass"] = StaticPool
    engine = create_engine(url, **kw)
    Base.metadata.create_all(engine)
    _ensure_version_index(engine)
    return sessionmaker(engine, expire_on_commit=False)
