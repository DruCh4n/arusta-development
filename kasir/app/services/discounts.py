"""Discount limits per role. A cashier (or manager) above their limit needs an owner/manager to type their PIN on
the same screen; that person is kept on the sale. Offline sales cannot check a PIN, so they are flagged instead.

The discount of a sale = (item discounts + order discount) / price before discounts, in percent."""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session, aliased

from ..actor import Actor, Invalid
from ..clock import WIB, now_wib
from ..models import Branch, Company, Sale, User, UserBranch
from ..security import verify_secret

APPROVERS = ("owner", "manager")


def _lo(d: date) -> datetime:
    return datetime.combine(d, time(0), WIB)


def limit_for(company: Company, role: str) -> Decimal | None:
    """Highest discount in percent this role may give alone; None = no limit (owners)."""
    return {"cashier": company.discount_limit_cashier, "manager": company.discount_limit_manager}.get(role)


def percent(gross: int, discount: int) -> Decimal:
    return (Decimal(discount) * 100 / Decimal(gross)).quantize(Decimal("0.01")) if gross else Decimal(0)


def _approver(db: Session, actor: Actor, company: Company, branch_id: uuid.UUID, pct: Decimal, ap: dict) -> User:
    username = str(ap.get("username") or "").strip().lower()
    pin = str(ap.get("pin") or "").strip()
    u = db.scalar(select(User).where(User.username == username, User.role.in_(APPROVERS))) if username else None
    if u is None or not u.active or not u.pin_hash:
        verify_secret(None, pin or "x")  # same timing as a real check
        raise Invalid({"approval": "err.approval_bad"})
    if u.locked_until and u.locked_until > now_wib():
        raise Invalid({"approval": "err.approval_locked"})
    if not verify_secret(u.pin_hash, pin):
        db.execute(text("select auth_register_failure('user', :i)"), {"i": u.id})
        db.commit()  # keep the failed try even though the sale is not saved
        raise Invalid({"approval": "err.approval_bad"})
    if u.id == actor.id:
        raise Invalid({"approval": "err.approval_self"})
    lim = limit_for(company, u.role)
    if lim is not None and pct > lim:
        raise Invalid({"approval": "err.approval_too_low"})
    if u.role == "manager" and not db.scalar(select(UserBranch.user_id).where(UserBranch.user_id == u.id,
                                                                            UserBranch.branch_id == branch_id)):
        raise Invalid({"approval": "err.approval_branch"})
    return u


def check(db: Session, actor: Actor, company: Company, branch_id: uuid.UUID, gross: int, discount: int,
          approval, offline: bool) -> tuple[uuid.UUID | None, bool]:
    """(approved_by, over_limit_unchecked). Raises Invalid({'approval': ...}) when a PIN is needed or wrong."""
    lim = limit_for(company, actor.role)
    pct = percent(gross, discount)
    if lim is None or pct <= lim:
        return None, False
    if offline:
        return None, True
    if not isinstance(approval, dict) or not approval.get("username"):
        raise Invalid({"approval": "err.approval_needed"})
    return _approver(db, actor, company, branch_id, pct, approval).id, False


def clean_limits(data: dict, errors: dict) -> tuple[Decimal | None, Decimal | None]:
    out = []
    for key in ("discount_limit_cashier", "discount_limit_manager"):
        raw = str(data.get(key) if data.get(key) is not None else "").strip().replace(",", ".").rstrip("%").strip()
        try:
            v = Decimal(raw)
            if not (0 <= v <= 100) or v != v.quantize(Decimal("0.01")):
                raise ValueError
            out.append(v)
        except (ValueError, ArithmeticError):
            errors[key] = "err.percent"
            out.append(None)
    return out[0], out[1]


@dataclass
class Row:
    sale: Sale
    branch: str
    cashier: str
    approver: str | None
    discount: int
    pct: Decimal


def report(db: Session, actor: Actor, start: date, end: date) -> list[Row]:
    """Sales above the cashier's limit: approved with a PIN, or made offline (not checked). Owners and managers."""
    actor.require(*APPROVERS)
    cashier, approver = aliased(User), aliased(User)
    q = (select(Sale, Branch.name, cashier.name, approver.name)
         .join(Branch, Branch.id == Sale.branch_id).join(cashier, cashier.id == Sale.cashier_id)
         .outerjoin(approver, approver.id == Sale.discount_approved_by)
         .where(Sale.sold_at >= _lo(start), Sale.sold_at < _lo(end + timedelta(days=1)),
                or_(Sale.discount_approved_by.is_not(None), Sale.discount_over_limit))
         .order_by(Sale.sold_at.desc()))
    if not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    out = []
    for s, b, c, a in db.execute(q):
        line_disc = sum(ln.discount for ln in s.lines)
        gross = s.subtotal + line_disc
        disc = line_disc + s.order_discount
        out.append(Row(s, b, c, a, disc, percent(gross, disc)))
    return out
