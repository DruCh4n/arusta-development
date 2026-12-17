"""Audit log: who, when, what, before/after. Append-only (the app login can only insert)."""
import json
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..actor import Actor
from ..models import AuditLog

SECRET_FIELDS = {"password_hash", "pin_hash", "password", "pin", "token", "token_hash", "secret_hash"}


def _clean(v):
    if isinstance(v, dict):
        return {k: ("***" if k in SECRET_FIELDS else _clean(x)) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_clean(x) for x in (sorted(v, key=str) if isinstance(v, set) else v)]
    if isinstance(v, (uuid.UUID, date, datetime)):
        return str(v)
    if isinstance(v, Decimal):
        return str(v)
    return v


def snapshot(obj, fields: tuple[str, ...]) -> dict:
    return {f: _clean(getattr(obj, f)) for f in fields}


def record(db: Session, actor: Actor | None, action: str, entity: str, entity_id=None,
           before: dict | None = None, after: dict | None = None, company_id: uuid.UUID | None = None) -> None:
    cid = company_id or (actor.company_id if actor else None)
    if cid is None:
        raise ValueError("audit needs a company")
    db.add(AuditLog(
        company_id=cid,
        actor_user_id=actor.id if actor and not actor.is_admin else None,
        actor_admin_id=actor.id if actor and actor.is_admin else None,
        actor_name=(actor.name + (" (support)" if actor.is_admin else "")) if actor else "system",
        action=action, entity=entity, entity_id=str(entity_id) if entity_id else None,
        before=json.loads(json.dumps(_clean(before))) if before is not None else None,
        after=json.loads(json.dumps(_clean(after))) if after is not None else None,
        ip=actor.ip if actor else None,
    ))
    db.flush()  # written now, under the current company's RLS context


def browse(db: Session, actor: Actor, entity: str | None = None, page: int = 1, per_page: int = 50):
    actor.require("owner")
    q = select(AuditLog)
    if entity:
        q = q.where(AuditLog.entity == entity)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(AuditLog.at.desc(), AuditLog.id.desc()).offset((page - 1) * per_page).limit(per_page)).all()
    entities = db.scalars(select(AuditLog.entity).distinct().order_by(AuditLog.entity)).all()
    return rows, total, entities
