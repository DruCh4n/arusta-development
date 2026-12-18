"""Branches: owners manage all; managers see their own branches only."""
import uuid
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..models import Branch
from . import audit, billing
from .common import flush_unique

FIELDS = ("name", "code", "address", "lat", "lng", "radius_m", "active")


def visible(db: Session, actor: Actor, active_only: bool = False) -> list[Branch]:
    q = select(Branch).order_by(Branch.name)
    if not actor.all_branches:
        q = q.where(Branch.id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    if active_only:
        q = q.where(Branch.active)
    return list(db.scalars(q))


def get(db: Session, actor: Actor, branch_id: uuid.UUID) -> Branch:
    b = db.get(Branch, branch_id)
    if b is None or not actor.can_branch(b.id):
        raise NotFound()
    return b


def _num(v: str | None, lo: float, hi: float, key: str, errors: dict) -> Decimal | None:
    v = (v or "").strip().replace(",", ".")
    if not v:
        return None
    try:
        d = Decimal(v)
    except InvalidOperation:
        errors[key] = "err.number"
        return None
    if not (lo <= d <= hi):
        errors[key] = "err.range"
    return d.quantize(Decimal("0.000001"))


def _clean(data: dict) -> dict:
    errors: dict[str, str] = {}
    name = (data.get("name") or "").strip()
    code = (data.get("code") or "").strip().upper()
    if not 2 <= len(name) <= 80:
        errors["name"] = "err.name_len"
    if not (2 <= len(code) <= 8 and code.isalnum() and code.isascii()):
        errors["code"] = "err.branch_code"
    lat = _num(data.get("lat"), -90, 90, "lat", errors)
    lng = _num(data.get("lng"), -180, 180, "lng", errors)
    if (lat is None) != (lng is None):
        errors["lng" if lat is not None else "lat"] = "err.latlng_both"
    try:
        radius = int(data.get("radius_m") or 100)
        if not 10 <= radius <= 5000:
            errors["radius_m"] = "err.range"
    except ValueError:
        radius, errors["radius_m"] = 100, "err.number"
    if errors:
        raise Invalid(errors)
    return {"name": name, "code": code, "address": (data.get("address") or "").strip()[:300],
            "lat": lat, "lng": lng, "radius_m": radius, "active": bool(data.get("active", True))}


def create(db: Session, actor: Actor, data: dict) -> Branch:
    actor.require("owner")
    cleaned = _clean(data)
    if cleaned["active"]:
        billing.check_limit(db, actor, "branches")
    b = Branch(company_id=actor.company_id, **cleaned)
    flush_unique(db, b, {"code": "err.branch_code_taken"})
    audit.record(db, actor, "create", "branch", b.id, after=audit.snapshot(b, FIELDS))
    return b


def update(db: Session, actor: Actor, branch_id: uuid.UUID, data: dict) -> Branch:
    actor.require("owner")
    b = get(db, actor, branch_id)
    before = audit.snapshot(b, FIELDS)
    cleaned = _clean(data)
    if cleaned["active"] and not b.active:
        billing.check_limit(db, actor, "branches")
    for k, v in cleaned.items():
        setattr(b, k, v)
    flush_unique(db, None, {"code": "err.branch_code_taken"})
    after = audit.snapshot(b, FIELDS)
    if after != before:
        audit.record(db, actor, "update", "branch", b.id, before=before, after=after)
    return b
