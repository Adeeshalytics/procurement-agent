"""Sign-in: users, password hashing and server-side sessions (decision 79).

- Passwords are hashed with Argon2 (pwdlib's recommended hasher). They are never logged.
- A session is a random token in an httpOnly, SameSite=Strict cookie. Only its SHA-256 is
  stored, so a database read does not reveal a usable token. Signing out deletes the row.
- Users are created by the database owner from the command line; the API role can only
  read them, so there is no sign-up through the web.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request
from pwdlib import PasswordHash
from sqlalchemy import Engine, delete, insert, select, update

from procurement.db import models as m

COOKIE = "pa_session"
MIN_PASSWORD = 12
VISITOR = "visitor"  # the built-in read-only account (migration 0004)

password_hash = PasswordHash.recommended()
# Verified against when the username is unknown, so both cases take about the same time
_DUMMY_HASH = password_hash.hash("dummy-password-for-timing")


@dataclass(frozen=True)
class CurrentUser:
    username: str
    display_name: str
    role: str = "reviewer"
    session_hash: str = ""

    @property
    def is_visitor(self) -> bool:
        return self.role != "reviewer"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- users (owner role, CLI)


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"the password must have at least {MIN_PASSWORD} characters")


def add_user(engine: Engine, username: str, display_name: str, password: str) -> None:
    check_password_rules(password)
    with engine.begin() as conn:
        conn.execute(
            insert(m.User).values(
                username=username, display_name=display_name, password_hash=password_hash.hash(password)
            )
        )


def set_password(engine: Engine, username: str, password: str) -> bool:
    check_password_rules(password)
    with engine.begin() as conn:
        done = conn.execute(
            update(m.User)
            .where(m.User.username == username)
            .values(password_hash=password_hash.hash(password))
        ).rowcount
        conn.execute(delete(m.Session).where(m.Session.username == username))
    return bool(done)


def set_active(engine: Engine, username: str, active: bool) -> bool:
    with engine.begin() as conn:
        done = conn.execute(
            update(m.User).where(m.User.username == username).values(is_active=active)
        ).rowcount
        if not active:
            conn.execute(delete(m.Session).where(m.Session.username == username))
    return bool(done)


def list_users(engine: Engine) -> list:
    with engine.connect() as conn:
        return conn.execute(
            select(m.User.username, m.User.display_name, m.User.is_active, m.User.created_at).order_by(
                m.User.username
            )
        ).all()


# ---------------------------------------------------------------- sign-in (API role)


class LoginLimiter:
    """Refuses further attempts for a username after too many failures in a window."""

    def __init__(self, max_failures: int, window_seconds: float, clock=time.monotonic):
        self.max_failures = max_failures
        self.window = window_seconds
        self.clock = clock
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        q = self._failures[key]
        cutoff = self.clock() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.max_failures

    def failed(self, key: str) -> None:
        self._recent(key).append(self.clock())

    def succeeded(self, key: str) -> None:
        self._failures.pop(key, None)


def authenticate(engine: Engine, username: str, password: str) -> CurrentUser | None:
    with engine.connect() as conn:
        row = conn.execute(
            select(
                m.User.username, m.User.display_name, m.User.password_hash, m.User.is_active, m.User.role
            ).where(m.User.username == username)
        ).one_or_none()
    if row is None or row.role != "reviewer":  # the visitor account has no password
        password_hash.verify(password, _DUMMY_HASH)
        return None
    if not password_hash.verify(password, row.password_hash) or not row.is_active:
        return None
    return CurrentUser(row.username, row.display_name)


def open_session(engine: Engine, username: str, hours: int) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(hours=hours)
    with engine.begin() as conn:
        # Expired sessions are cleared as new ones open
        conn.execute(delete(m.Session).where(m.Session.expires_at < datetime.now(UTC)))
        conn.execute(
            insert(m.Session).values(token_hash=token_hash(token), username=username, expires_at=expires)
        )
    return token, expires


def close_session(engine: Engine, token: str | None) -> None:
    if token:
        with engine.begin() as conn:
            conn.execute(delete(m.Session).where(m.Session.token_hash == token_hash(token)))


def session_user(engine: Engine, token: str | None) -> CurrentUser | None:
    if not token:
        return None
    with engine.connect() as conn:
        row = conn.execute(
            select(m.User.username, m.User.display_name, m.User.role)
            .join(m.Session, m.Session.username == m.User.username)
            .where(
                m.Session.token_hash == token_hash(token),
                m.Session.expires_at > datetime.now(UTC),
                m.User.is_active.is_(True),
            )
        ).one_or_none()
    return CurrentUser(row.username, row.display_name, row.role, token_hash(token)) if row else None


def current_user(request: Request, pa_session: Annotated[str | None, Cookie()] = None) -> CurrentUser:
    user = session_user(request.app.state.engine, pa_session)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return user


def reviewer(user: Annotated[CurrentUser, Depends(current_user)]) -> CurrentUser:
    if user.is_visitor:
        raise HTTPException(
            status_code=403, detail="Visitors can look but not decide or edit. Sign in as a reviewer."
        )
    return user


User = Annotated[CurrentUser, Depends(current_user)]
Reviewer = Annotated[CurrentUser, Depends(reviewer)]
