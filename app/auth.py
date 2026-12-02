"""Company accounts: registration, login and a signed session cookie. Standard library only.

Accounts live in data/accounts.json (password hashes: PBKDF2-SHA256 with a per-account salt).
The cookie is "login|expiry|hmac" signed with a key generated on first start (data/secret.key).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from typing import Optional

from fastapi import HTTPException, Request

from .config import DATA_DIR

ACCOUNTS_PATH = DATA_DIR / "accounts.json"
SECRET_PATH = DATA_DIR / "secret.key"
COOKIE = "qaztwin_session"
SESSION_TTL = 7 * 24 * 3600

# Demo account for the jury; it owns the enterprises of the organisers' data pack.
DEMO_LOGIN = "demo"
DEMO_PASSWORD = "demo2026"
DEMO_COMPANY = "Демо-аккаунт (дата-пак Astana Hub)"

LOGIN_RE = re.compile(r"[a-z0-9@._\-]{3,60}")
_lock = threading.Lock()


class AuthError(ValueError):
    """Message is safe to show to the user."""


def _secret() -> bytes:
    if not SECRET_PATH.exists():
        SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
        SECRET_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
    return SECRET_PATH.read_text(encoding="utf-8").strip().encode()


def _load() -> dict:
    if not ACCOUNTS_PATH.exists():
        return {}
    try:
        return json.loads(ACCOUNTS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _save(data: dict) -> None:
    ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = ACCOUNTS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ACCOUNTS_PATH)


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


def normalize_login(login: str) -> str:
    return (login or "").strip().lower()


def public(acc: dict) -> dict:
    return {"login": acc["login"], "company": acc["company"], "demo": acc["login"] == DEMO_LOGIN}


def register(login: str, password: str, company: str) -> dict:
    login = normalize_login(login)
    company = (company or "").strip()
    if not LOGIN_RE.fullmatch(login):
        raise AuthError("Логин: 3–60 символов — латинские буквы, цифры, @ . _ -")
    if len(password or "") < 6:
        raise AuthError("Пароль: минимум 6 символов.")
    if len(company) < 2:
        raise AuthError("Укажите название компании.")
    with _lock:
        data = _load()
        if login in data:
            raise AuthError("Такой логин уже зарегистрирован. Войдите или выберите другой.")
        salt = secrets.token_hex(16)
        data[login] = {"login": login, "company": company, "salt": salt, "hash": _hash(password, salt),
                       "created_at": int(time.time())}
        _save(data)
        return public(data[login])


def authenticate(login: str, password: str) -> Optional[dict]:
    acc = _load().get(normalize_login(login))
    if acc is None:
        _hash(password or "", "00" * 16)  # same work either way: no timing hint about which logins exist
        return None
    if hmac.compare_digest(acc["hash"], _hash(password or "", acc["salt"])):
        return public(acc)
    return None


def ensure_demo() -> None:
    if DEMO_LOGIN not in _load():
        register(DEMO_LOGIN, DEMO_PASSWORD, DEMO_COMPANY)


def make_token(login: str) -> str:
    payload = f"{login}|{int(time.time()) + SESSION_TTL}"
    sig = hmac.new(_secret(), payload.encode(), "sha256").hexdigest()
    return f"{payload}|{sig}"


def read_token(token: str) -> Optional[str]:
    try:
        payload, sig = token.rsplit("|", 1)
        login, exp = payload.split("|")
    except ValueError:
        return None
    good = hmac.new(_secret(), payload.encode(), "sha256").hexdigest()
    if not hmac.compare_digest(sig, good) or int(exp) < time.time():
        return None
    return login


def account_for(request: Request) -> Optional[dict]:
    login = read_token(request.cookies.get(COOKIE, ""))
    if not login:
        return None
    acc = _load().get(login)
    return public(acc) if acc else None


def current_account(request: Request) -> dict:
    """FastAPI dependency: the logged-in company account, or HTTP 401."""
    acc = account_for(request)
    if acc is None:
        raise HTTPException(401, "Войдите в аккаунт компании.")
    return acc
