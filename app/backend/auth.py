"""Login with an organization and a role. Passwords are hashed with scrypt; sessions are random tokens in a cookie."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import HTTPException, Request

from store import Store

PUBLIC_VIEW = os.environ.get("PUBLIC_VIEW") == "1"      # online demo: the forecast needs no account, administration still does
GUEST = {"account_id": "guest", "username": "", "org": "Public access", "role": "guest", "synthetic": 0}
COOKIE = "crime_session"
SESSION_SECONDS = 12 * 3600
MAX_FAILURES, WINDOW_SECONDS = 5, 15 * 60
SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return f"scrypt${salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"


def check_password(password: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT).hex(), digest)


_DUMMY = hash_password(secrets.token_hex(8))   # same work for unknown usernames
_failures: dict[str, list[float]] = {}
_lock = threading.Lock()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add_user(store: Store, username: str, password: str, org: str, role: str, synthetic: bool = False) -> str:
    account_id = "acc_" + secrets.token_hex(4)
    store.run("INSERT INTO users VALUES (?, ?, ?, ?, ?, ?)",
              (account_id, username, hash_password(password), org, role, int(synthetic)))
    return account_id


def login(store: Store, username: str, password: str) -> tuple[str, dict]:
    """Returns (token, user). 5 wrong passwords lock the username for 15 minutes."""
    t = time.time()
    with _lock:
        recent = [x for x in _failures.get(username, []) if t - x < WINDOW_SECONDS]
        if len(_failures) > 10_000:
            _failures.clear()
        _failures[username] = recent
        if len(recent) >= MAX_FAILURES:
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    user = store.one("SELECT * FROM users WHERE username = ?", (username,))
    ok = check_password(password, user["password"] if user else _DUMMY)
    if not user or not ok:
        with _lock:
            _failures.setdefault(username, []).append(t)
        raise HTTPException(401, "Wrong username or password.")
    with _lock:
        _failures.pop(username, None)
    token, session = secrets.token_urlsafe(32), "s_" + secrets.token_hex(6)
    store.run("DELETE FROM sessions WHERE expires < ?", (t,))
    store.run("INSERT INTO sessions VALUES (?, ?, ?, ?)", (_token_hash(token), user["account_id"], session, t + SESSION_SECONDS))
    return token, {**public(user), "session": session}


def public(user: dict) -> dict:
    return {k: user[k] for k in ("account_id", "username", "org", "role", "synthetic")}


def user_of(store: Store, token: str | None) -> dict | None:
    if not token:
        return None
    row = store.one("SELECT u.*, s.session FROM sessions s JOIN users u USING (account_id) WHERE s.token_hash = ? AND s.expires > ?",
                    (_token_hash(token), time.time()))
    return {**public(row), "session": row["session"]} if row else None


def logout(store: Store, token: str | None) -> None:
    if token:
        store.run("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def current_user(request: Request) -> dict:
    """FastAPI dependency: any signed-in account (the middleware has already read the cookie)."""
    if request.state.user is None:
        if PUBLIC_VIEW:
            return GUEST
        raise HTTPException(401, "Please sign in.")
    return request.state.user


def admin_user(request: Request) -> dict:
    user = request.state.user
    if user is None:
        raise HTTPException(401, "Please sign in.")
    if user["role"] != "admin":
        raise HTTPException(403, "Only an administrator can do this.")
    return user
