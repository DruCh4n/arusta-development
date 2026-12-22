"""Staff commission: what each cashier earned, from the amount kept on every sale line when it was sold.

A sale counts on the day it was sold; a deposit sale (a glasses order) counts only once it is paid in full, on the day
of its last payment. Voided sales never count. Owners and managers only; a manager sees only their branches.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid
from ..clock import WIB, today_wib
from ..models import Branch, OpticalOrder, Payment, Sale, SaleLine, SaleReturn, User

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
    is_return: bool = False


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


def _lo(d: date) -> datetime:
    return datetime.combine(d, time(0), WIB)


def _earned(actor: Actor, start: date, end: date, branch_id: uuid.UUID | None):
    """(sale, earned_at, commission) for every sale that counts in the period. A subquery."""
    lo = datetime.combine(start, time(0), WIB)
    hi = datetime.combine(end + timedelta(days=1), time(0), WIB)
    # Totals per sale are worked out only for the sales that can count (correlated, so a year of history is
    # not summed up first). A normal sale counts by its sale time, so the sale-time index narrows it; an
    # optical order counts when its last payment came in, and there are few of those.
    last_pay = (select(func.max(Payment.created_at)).where(Payment.company_id == Sale.company_id, Payment.sale_id == Sale.id)
                .correlate(Sale).scalar_subquery())
    per_sale = (select(func.coalesce(func.sum(SaleLine.commission), 0)).where(SaleLine.sale_id == Sale.id)
                .correlate(Sale).scalar_subquery())
    earned_at = case((OpticalOrder.id.is_not(None), last_pay), else_=Sale.sold_at)
    q = (select(Sale.id.label("sale_id"), Sale.cashier_id, Sale.receipt_no, Sale.branch_id, Sale.total,
                earned_at.label("earned_at"), per_sale.label("commission"),
                OpticalOrder.id.label("order_id"))
         .outerjoin(OpticalOrder, OpticalOrder.sale_id == Sale.id)
         .where(Sale.status == "completed", Sale.balance == 0,
                or_(and_(Sale.sold_at >= lo, Sale.sold_at < hi), OpticalOrder.id.is_not(None)),
                earned_at >= lo, earned_at < hi))
    if branch_id:
        q = q.where(Sale.branch_id == branch_id)
    if not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return q.subquery()


def report(db: Session, actor: Actor, start: date, end: date, branch_id: uuid.UUID | None = None) -> list[StaffRow]:
    """Per cashier: sales that count, their total and the commission. Highest commission first. One query."""
    actor.require(*MANAGE)
    e = _earned(actor, start, end, branch_id)
    # Totals per cashier first, names after: joining users first made Postgres re-read the sales once per user.
    per = (select(e.c.cashier_id, func.count().label("n"), func.coalesce(func.sum(e.c.total), 0).label("rev"),
                  func.coalesce(func.sum(e.c.commission), 0).label("com")).group_by(e.c.cashier_id).subquery())
    rows = db.execute(select(User.id, User.name, per.c.n, per.c.rev, per.c.com)
                      .join(User, User.id == per.c.cashier_id)).all()
    out = {uid: StaffRow(uid, name, n, int(rev), int(c)) for uid, name, n, rev, c in rows}
    # Returns made in the period take their commission (and the refund) back from the cashier who sold it.
    rq = (select(Sale.cashier_id, User.name, func.sum(SaleReturn.amount), func.sum(SaleReturn.commission))
          .join(Sale, Sale.id == SaleReturn.sale_id).join(User, User.id == Sale.cashier_id)
          .where(SaleReturn.created_at >= _lo(start), SaleReturn.created_at < _lo(end + timedelta(days=1)))
          .group_by(Sale.cashier_id, User.name))
    if branch_id:
        rq = rq.where(SaleReturn.branch_id == branch_id)
    if not actor.all_branches:
        rq = rq.where(SaleReturn.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    for uid, name, amount, com in db.execute(rq):
        row = out.setdefault(uid, StaffRow(uid, name, 0, 0, 0))
        row.revenue -= int(amount)
        row.commission -= int(com)
    out = list(out.values())
    return sorted(out, key=lambda r: (-r.commission, -r.revenue, r.name.lower()))


def detail(db: Session, actor: Actor, user_id: uuid.UUID, start: date, end: date,
           branch_id: uuid.UUID | None = None, limit: int = 500) -> list[SaleRow]:
    """The sales behind one cashier's commission (only those that earned something), newest first.
    Returns made in the period show as rows with a negative total and commission."""
    actor.require(*MANAGE)
    e = _earned(actor, start, end, branch_id)
    rows = [SaleRow(*r) for r in db.execute(
        select(e.c.sale_id, e.c.receipt_no, Branch.code, e.c.earned_at, e.c.total, e.c.commission, e.c.order_id)
        .join(Branch, Branch.id == e.c.branch_id)
        .where(e.c.cashier_id == user_id, e.c.commission > 0)
        .order_by(e.c.earned_at.desc()).limit(limit)).all()]
    rq = (select(Sale.id, Sale.receipt_no, Branch.code, SaleReturn.created_at, SaleReturn.amount, SaleReturn.commission)
          .join(Sale, Sale.id == SaleReturn.sale_id).join(Branch, Branch.id == SaleReturn.branch_id)
          .where(Sale.cashier_id == user_id, SaleReturn.created_at >= _lo(start),
                 SaleReturn.created_at < _lo(end + timedelta(days=1))))
    if branch_id:
        rq = rq.where(SaleReturn.branch_id == branch_id)
    if not actor.all_branches:
        rq = rq.where(SaleReturn.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    rows += [SaleRow(sid, rno, code, at, -amount, -com, None, True) for sid, rno, code, at, amount, com in db.execute(rq)]
    return sorted(rows, key=lambda r: r.earned_at, reverse=True)[:limit]
