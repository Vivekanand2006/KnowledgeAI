"""
accounts.py — optional user accounts (ENABLE_ACCOUNTS=true).

Uses only the Python standard library:
  * passwords    scrypt with a random salt per user (never stored in plain text)
  * sessions     signed, expiring tokens (HMAC-SHA256) sent as "Authorization: Bearer <token>"
  * storage      a small SQLite file next to the vector database
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from errors import AppError, BadRequestError

TOKEN_TTL_SECONDS = int(float(os.getenv("TOKEN_TTL_HOURS", "168")) * 3600)   # 7 days
MIN_PASSWORD = 8
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)


class ConflictError(AppError):
    status_code = 409


class UnauthorizedError(AppError):
    status_code = 401


class ForbiddenError(AppError):
    status_code = 403


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), **_SCRYPT)
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password("not-a-real-password")   # lets unknown emails take as long as wrong passwords


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(user_id: str, secret: bytes, ttl: int = TOKEN_TTL_SECONDS, now: float | None = None) -> str:
    payload = _b64(json.dumps({"sub": user_id, "exp": int((now or time.time()) + ttl)}).encode())
    signature = _b64(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def verify_token(token: str, secret: bytes, now: float | None = None) -> str | None:
    """Return the user id if the token is genuine and unexpired, otherwise None."""
    try:
        payload, signature = token.split(".")
        expected = _b64(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        data = json.loads(_unb64(payload))
        if data["exp"] < (now or time.time()):
            return None
        return str(data["sub"])
    except (ValueError, KeyError, TypeError, UnicodeError):
        return None


def load_secret(root: str) -> bytes:
    """AUTH_SECRET if set; otherwise a random secret created once and kept in the data folder."""
    env = os.getenv("AUTH_SECRET", "").strip()
    if env:
        return env.encode("utf-8")
    path = Path(root) / "auth_secret"
    try:
        return path.read_bytes()
    except OSError:
        path.parent.mkdir(parents=True, exist_ok=True)
        secret = secrets.token_bytes(32)
        path.write_bytes(secret)
        try:
            os.chmod(path, 0o600)
        except OSError:   # not supported on every filesystem (e.g. Windows)
            pass
        return secret


class AccountStore:
    def __init__(self, root: str):
        Path(root).mkdir(parents=True, exist_ok=True)
        self._db_path = str(Path(root) / "users.db")
        self._lock = threading.Lock()
        self.secret = load_secret(root)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created REAL NOT NULL)""")

    def _connect(self):
        return sqlite3.connect(self._db_path, timeout=10)

    @staticmethod
    def normalize_email(email: str) -> str:
        email = (email or "").strip().lower()
        if len(email) > 254 or not _EMAIL.match(email):
            raise BadRequestError("Please enter a valid email address.")
        return email

    def register(self, email: str, password: str) -> dict:
        email = self.normalize_email(email)
        if not isinstance(password, str) or not (MIN_PASSWORD <= len(password) <= 128):
            raise BadRequestError(f"Password must be between {MIN_PASSWORD} and 128 characters.")
        user = {"id": secrets.token_hex(12), "email": email}
        password_hash = hash_password(password)
        with self._lock, self._connect() as db:
            try:
                db.execute("INSERT INTO users (id, email, password_hash, created) VALUES (?, ?, ?, ?)",
                           (user["id"], email, password_hash, time.time()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("An account with this email already exists.") from exc
        return user

    def login(self, email: str, password: str) -> dict:
        try:
            email = self.normalize_email(email)
        except BadRequestError:
            email = ""
        with self._connect() as db:
            row = db.execute("SELECT id, email, password_hash FROM users WHERE email = ?", (email,)).fetchone()
        ok = verify_password(password or "", row[2] if row else _DUMMY_HASH)
        if not row or not ok:
            raise UnauthorizedError("Incorrect email or password.")   # same message either way
        return {"id": row[0], "email": row[1]}

    def get(self, user_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT id, email FROM users WHERE id = ?", (user_id,)).fetchone()
        return {"id": row[0], "email": row[1]} if row else None

    def delete(self, user_id: str) -> None:
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))

    def token_for(self, user: dict) -> str:
        return issue_token(user["id"], self.secret)

    def user_from_token(self, token: str) -> dict | None:
        user_id = verify_token(token, self.secret)
        return self.get(user_id) if user_id else None
