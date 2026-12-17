"""Logging in and out. Lookups before the company is known go through SECURITY DEFINER functions."""
import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..actor import Actor
from ..clock import now_wib
from ..config import settings
from ..db import set_company
from ..models import UserBranch
from ..security import new_token, token_hash, verify_secret


@dataclass
class Account:
    kind: str
    id: uuid.UUID
    company_id: uuid.UUID | None
    company_name: str | None
    company_code: str | None
    company_status: str | None
    role: str
    name: str
    secret_hash: str | None
    active: bool
    locked_until: object


@dataclass
class LoginResult:
    ok: bool
    error: str | None = None          # i18n key
    minutes: int = 0                  # lock minutes left
    choices: list[Account] | None = None


def _accounts(db: Session, sql: str, params: dict) -> list[Account]:
    return [Account(*r) for r in db.execute(text(sql), params).all()]


def _check(db: Session, accounts: list[Account], secret: str) -> LoginResult:
    if not accounts:
        verify_secret(None, secret)  # same timing as a real check
        return LoginResult(False, "login.bad")
    now = now_wib()
    good, locked = [], []
    for a in accounts:
        if a.locked_until and a.locked_until > now:
            locked.append(a)
            continue
        if verify_secret(a.secret_hash, secret):
            good.append(a)
        else:
            db.execute(text("select auth_register_failure(:k, :i)"), {"k": a.kind, "i": a.id})
    good = [a for a in good if a.active]
    if good:
        return LoginResult(True, choices=good)
    if locked:
        left = max(int((a.locked_until - now).total_seconds() // 60) + 1 for a in locked)
        return LoginResult(False, "login.locked", minutes=left)
    return LoginResult(False, "login.bad")


def check_email(db: Session, email: str, password: str) -> LoginResult:
    return _check(db, _accounts(db, "select * from auth_find_user_by_email(:e)", {"e": email.strip().lower()}), password)


def check_pin(db: Session, company_code: str, username: str, pin: str) -> LoginResult:
    rows = _accounts(db, "select * from auth_find_user_by_username(:c, :u)",
                     {"c": company_code.strip().lower(), "u": username.strip().lower()})
    return _check(db, rows, pin.strip())


def start_session(db: Session, a: Account, ip: str | None, user_agent: str | None) -> str:
    token = new_token()
    db.execute(text("select auth_create_session(:k, :i, :h, :d, :ip, :ua)"),
               {"k": a.kind, "i": a.id, "h": token_hash(token), "d": settings.session_days, "ip": ip, "ua": user_agent or ""})
    return token


def resolve(db: Session, token: str | None, ip: str | None = None) -> Actor | None:
    if not token:
        return None
    r = db.execute(text("select * from auth_resolve_session(:h)"), {"h": token_hash(token)}).mappings().first()
    if r is None:
        return None
    actor = Actor(kind=r["kind"], id=r["actor_id"], name=r["name"], role=r["role"], company_id=r["company_id"],
                  lang=r["lang"] or "id", session_id=r["session_id"], company_status=r["company_status"], ip=ip)
    if actor.company_id:
        set_company(db, actor.company_id)
        if actor.kind == "user":
            actor.branch_ids = set(db.scalars(select(UserBranch.branch_id).where(UserBranch.user_id == actor.id)))
    return actor


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(text("select auth_revoke_session(:h)"), {"h": token_hash(token)})
