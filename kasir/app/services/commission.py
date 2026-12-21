"""Staff commission: what each cashier earned, from the amount kept on every sale line when it was sold.

A sale counts on the day it was sold; a deposit sale (a glasses order) counts only once it is paid in full, on the day
of its last payment. Voided sales never count. Owners and managers only; a manager sees only their branches.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid
from ..clock import WIB, today_wib
from ..models import Branch, OpticalOrder, Payment, Sale, SaleLine, User

MANAGE = ("owner", "manager")
MAX_DAYS = 366


@dataclass
class StaffRow:
    user_id: uuid.UUID
    name: str
    sales: int
    revenue: int
    commission: int


@dataclass
class SaleRow:
    sale_id: uuid.UUID
    receipt_no: str
    branch: str
    earned_at: datetime
    total: int
    commission: int
    order_id: uuid.UUID | None


def period(start: str | None, end: str | None) -> tuple[date, date]:
    """Default: this month so far."""
    today = today_wib()
    try:
        s = date.fromisoformat(start) if start else today.replace(day=1)
        e = date.fromisoformat(end) if end else today
    except ValueError:
        raise Invalid({"start": "err.date"}) from None
    if e < s or (e - s).days >= MAX_DAYS:
        raise Invalid({"start": "err.period"})
    return s, e


def _earned(actor: Actor, start: date, end: date, branch_id: uuid.UUID | None):
    """(sale, earned_at, commission) for every sale that counts in the period. A subquery."""
    last_pay = select(Payment.sale_id, func.max(Payment.created_at).label("at")).group_by(Payment.sale_id).subquery()
    per_sale = select(SaleLine.sale_id, func.sum(SaleLine.commission).label("c")).group_by(SaleLine.sale_id).subquery()
    earned_at = case((OpticalOrder.id.is_not(None), last_pay.c.at), else_=Sale.sold_at)
    lo = datetime.combine(start, time(0), WIB)
    hi = datetime.combine(end + timedelta(days=1), time(0), WIB)
    q = (select(Sale.id.label("sale_id"), Sale.cashier_id, Sale.receipt_no, Sale.branch_id, Sale.total,
                earned_at.label("earned_at"), func.coalesce(per_sale.c.c, 0).label("commission"),
                OpticalOrder.id.label("order_id"))
         .outerjoin(OpticalOrder, OpticalOrder.sale_id == Sale.id)
         .outerjoin(last_pay, last_pay.c.sale_id == Sale.id)
         .outerjoin(per_sale, per_sale.c.sale_id == Sale.id)
         .where(Sale.status == "completed", Sale.balance == 0, earned_at >= lo, earned_at < hi))
    if branch_id:
        q = q.where(Sale.branch_id == branch_id)
    if not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return q.subquery()


def report(db: Session, actor: Actor, start: date, end: date, branch_id: uuid.UUID | None = None) -> list[StaffRow]:
    """Per cashier: sales that count, their total and the commission. Highest commission first. One query."""
    actor.require(*MANAGE)
    e = _earned(actor, start, end, branch_id)
    rows = db.execute(select(User.id, User.name, func.count(), func.coalesce(func.sum(e.c.total), 0),
                             func.coalesce(func.sum(e.c.commission), 0))
                      .join(User, User.id == e.c.cashier_id).group_by(User.id, User.name)).all()
    out = [StaffRow(uid, name, n, int(rev), int(c)) for uid, name, n, rev, c in rows]
    return sorted(out, key=lambda r: (-r.commission, -r.revenue, r.name.lower()))


def detail(db: Session, actor: Actor, user_id: uuid.UUID, start: date, end: date,
           branch_id: uuid.UUID | None = None, limit: int = 500) -> list[SaleRow]:
    """The sales behind one cashier's commission (only those that earned something), newest first."""
    actor.require(*MANAGE)
    e = _earned(actor, start, end, branch_id)
    return [SaleRow(*r) for r in db.execute(
        select(e.c.sale_id, e.c.receipt_no, Branch.code, e.c.earned_at, e.c.total, e.c.commission, e.c.order_id)
        .join(Branch, Branch.id == e.c.branch_id)
        .where(e.c.cashier_id == user_id, e.c.commission > 0)
        .order_by(e.c.earned_at.desc()).limit(limit)).all()]
