"""Passwords (PBKDF2-SHA256) and signed session tokens (HMAC-SHA256), standard library only.

The built-in login suits a team server on a private network. For company-wide use, put the
app behind your identity provider (SSO / reverse proxy) and HTTPS.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

ITERATIONS = 310_000


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, it, salt, digest = stored.split("$")
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it))
    return hmac.compare_digest(dk.hex(), digest)


def _secret() -> bytes:
    key = os.environ.get("PROSPECTHUB_SECRET")
    if not key:
        # Per-process fallback: sessions end on restart. Set PROSPECTHUB_SECRET in production.
        key = _secret.fallback  # type: ignore[attr-defined]
    return key.encode()


_secret.fallback = secrets.token_hex(32)  # type: ignore[attr-defined]


def make_token(username: str, hours: float = 12) -> str:
    payload = f"{username}|{int(time.time() + hours * 3600)}"
    sig = hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode()


def read_token(token: str) -> str | None:
    try:
        username, exp, sig = base64.urlsafe_b64decode(token.encode()).decode().rsplit("|", 2)
    except Exception:
        return None
    good = hmac.new(_secret(), f"{username}|{exp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good) or int(exp) < time.time():
        return None
    return username
