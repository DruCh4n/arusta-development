"""Passwords, PINs, session tokens and signed values."""
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .config import settings

_ph = PasswordHasher()
# Checked against when an account doesn't exist, so a wrong email takes as long as a wrong password.
_DUMMY = _ph.hash("not-a-real-password")


def hash_secret(secret: str) -> str:
    return _ph.hash(secret)


def verify_secret(stored: str | None, secret: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY, secret) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def same(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(str(a), str(b))


_signer = URLSafeTimedSerializer(settings.secret_key, salt="kasir")


def sign(value: object, purpose: str) -> str:
    return _signer.dumps({"p": purpose, "v": value})


def unsign(token: str, purpose: str, max_age: int) -> object | None:
    try:
        d = _signer.loads(token, max_age=max_age)
    except BadSignature:
        return None
    return d.get("v") if isinstance(d, dict) and d.get("p") == purpose else None
