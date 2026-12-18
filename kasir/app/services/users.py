"""Users of a company. Owners manage everyone; managers manage cashiers and staff of their branches."""
import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..actor import MANAGEABLE, ROLES, Actor, Forbidden, Invalid, NotFound
from ..models import Branch, User, UserBranch
from ..security import hash_secret
from . import audit, billing
from .common import flush_unique

FIELDS = ("name", "role", "email", "username", "active", "lang")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,30}$")
PIN_RE = re.compile(r"^[0-9]{6}$")


def _snap(u: User) -> dict:
    d = audit.snapshot(u, FIELDS)
    d["branches"] = sorted(str(b) for b in u.branch_ids)
    d["has_password"], d["has_pin"] = bool(u.password_hash), bool(u.pin_hash)
    return d


def visible(db: Session, actor: Actor) -> list[User]:
    actor.require("owner", "manager")
    users = list(db.scalars(select(User).order_by(User.active.desc(), User.name)))
    if actor.all_branches:
        return users
    # A manager sees the people of their branches (and themself).
    return [u for u in users if u.id == actor.id or (u.branch_ids & actor.branch_ids)]


def get(db: Session, actor: Actor, user_id: uuid.UUID) -> User:
    u = db.get(User, user_id)
    if u is None or u not in visible(db, actor):
        raise NotFound()
    return u


def can_edit(actor: Actor, u: User | None, role: str | None = None) -> bool:
    allowed = MANAGEABLE.get(actor.effective_role, set())
    if u is not None and u.role not in allowed:
        return False
    if u is not None and not actor.all_branches and not (u.branch_ids <= actor.branch_ids):
        return False
    return role is None or role in allowed


def _clean(db: Session, actor: Actor, data: dict, existing: User | None) -> dict:
    errors: dict[str, str] = {}
    name = (data.get("name") or "").strip()
    role = data.get("role") or ""
    email = (data.get("email") or "").strip().lower() or None
    username = (data.get("username") or "").strip().lower() or None
    password = data.get("password") or ""
    pin = (data.get("pin") or "").strip()
    branch_ids = {uuid.UUID(b) for b in data.get("branch_ids", []) if b}
    if not 2 <= len(name) <= 80:
        errors["name"] = "err.name_len"
    if role not in ROLES or role not in MANAGEABLE.get(actor.effective_role, set()):
        errors["role"] = "err.role"
    if email and not EMAIL_RE.match(email):
        errors["email"] = "err.email"
    if username and not USERNAME_RE.match(username):
        errors["username"] = "err.username"
    if password and len(password) < 8:
        errors["password"] = "err.password_len"
    if pin and not PIN_RE.match(pin):
        errors["pin"] = "err.pin"
    has_pw = bool(password) or bool(existing and existing.password_hash and email)
    has_pin = bool(pin) or bool(existing and existing.pin_hash and username)
    if email and not has_pw:
        errors.setdefault("password", "err.password_needed")
    if username and not has_pin:
        errors.setdefault("pin", "err.pin_needed")
    if not (email or username):
        errors["email"] = "err.login_needed"
    if role in ("owner", "manager") and not email:
        errors.setdefault("email", "err.email_needed_role")
    # Branches must exist in this company (RLS) and be within the actor's reach.
    known = {b for b in db.scalars(select(Branch.id).where(Branch.id.in_(branch_ids or {uuid.UUID(int=0)})))}
    if branch_ids - known or any(not actor.can_branch(b) for b in branch_ids):
        errors["branch_ids"] = "err.branches"
    if role in ("manager", "cashier", "staff") and not branch_ids:
        errors.setdefault("branch_ids", "err.branch_needed")
    if errors:
        raise Invalid(errors)
    return {"name": name, "role": role, "email": email, "username": username, "password": password, "pin": pin,
            "branch_ids": branch_ids if role != "owner" else set(), "active": bool(data.get("active", True)),
            "lang": data.get("lang") if data.get("lang") in ("id", "en") else "id"}


def _apply(u: User, c: dict) -> None:
    u.name, u.role, u.email, u.username, u.active, u.lang = c["name"], c["role"], c["email"], c["username"], c["active"], c["lang"]
    if c["password"]:
        u.password_hash = hash_secret(c["password"])
    if not c["email"]:
        u.password_hash = None
    if c["pin"]:
        u.pin_hash = hash_secret(c["pin"])
    if not c["username"]:
        u.pin_hash = None
    current = u.branch_ids
    for link in list(u.branch_links):
        if link.branch_id not in c["branch_ids"]:
            u.branch_links.remove(link)
    for b in c["branch_ids"] - current:
        u.branch_links.append(UserBranch(company_id=u.company_id, branch_id=b))


DUP = {"email": "err.email_taken", "username": "err.username_taken"}


def create(db: Session, actor: Actor, data: dict) -> User:
    actor.require("owner", "manager")
    c = _clean(db, actor, data, None)
    if c["active"]:
        billing.check_limit(db, actor, "users")
    u = User(company_id=actor.company_id, branch_links=[])
    _apply(u, c)
    flush_unique(db, u, DUP)
    audit.record(db, actor, "create", "user", u.id, after=_snap(u))
    return u


def update(db: Session, actor: Actor, user_id: uuid.UUID, data: dict) -> User:
    actor.require("owner", "manager")
    u = get(db, actor, user_id)
    if not can_edit(actor, u):
        raise Forbidden()
    before = _snap(u)
    c = _clean(db, actor, data, u)
    if u.id == actor.id and (not c["active"] or c["role"] != u.role):
        raise Invalid({"role": "err.self_lockout"})
    if u.role == "owner" and (c["role"] != "owner" or not c["active"]):
        others = db.scalars(select(User.id).where(User.role == "owner", User.active, User.id != u.id)).first()
        if not others:
            raise Invalid({"role": "err.last_owner"})
    if c["active"] and not u.active:
        billing.check_limit(db, actor, "users")
    _apply(u, c)
    flush_unique(db, None, DUP)
    after = _snap(u)
    if after != before or c["password"] or c["pin"]:
        audit.record(db, actor, "update", "user", u.id, before=before,
                     after={**after, **({"password_changed": True} if c["password"] else {}), **({"pin_changed": True} if c["pin"] else {})})
    return u


def set_lang(db: Session, actor: Actor, lang: str) -> None:
    if actor.is_admin or lang not in ("id", "en"):
        return
    u = db.get(User, actor.id)
    if u is not None and u.lang != lang:
        u.lang = lang
