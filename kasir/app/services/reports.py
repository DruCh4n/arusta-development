"""Sales reports and dashboard numbers. Every figure counts completed sales only (voids are excluded)
and is grouped by WIB day/hour. Each function is one grouped SQL query, so the pages stay fast.

A period is [start, end) in time. The comparison period has the same length and ends where this one starts,
and "today so far" is compared with "yesterday up to the same time", so a morning is never compared with a full day.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Select, and_, func, literal_column, select
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid
from ..clock import WIB, now_wib
from ..models import Branch, Payment, Sale, SaleLine, SaleReturn, SaleReturnLine

VIEWERS = ("owner", "manager")
PRESETS = ("today", "7d", "30d", "month", "custom")
MAX_DAYS = 366
LOCAL = literal_column("'Asia/Jakarta'")


@dataclass
class Period:
    preset: str
    first: date          # first WIB day shown
    last: date           # last WIB day shown (inclusive)
    start: datetime      # [start, end) in time; end is never in the future
    end: datetime
    prev_start: datetime
    prev_end: datetime

    @property
    def days(self) -> list[date]:
        return [self.first + timedelta(days=i) for i in range((self.last - self.first).days + 1)]


def period(preset: str = "7d", start: str = "", end: str = "", now: datetime | None = None) -> Period:
    now = now or now_wib()
    today = now.date()
    if preset not in PRESETS:
        preset = "7d"
    if preset == "today":
        first = last = today
    elif preset == "7d":
        first, last = today - timedelta(days=6), today
    elif preset == "30d":
        first, last = today - timedelta(days=29), today
    elif preset == "month":
        first, last = today.replace(day=1), today
    else:
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            raise Invalid({"period": "err.rep_dates"}) from None
        if first > last:
            first, last = last, first
        if last > today:
            last = today
        if first > today or (last - first).days >= MAX_DAYS:
            raise Invalid({"period": "err.rep_range"})
    t0 = datetime.combine(first, time.min, tzinfo=WIB)
    t1 = min(datetime.combine(last + timedelta(days=1), time.min, tzinfo=WIB), now)
    length = t1 - t0
    if preset in ("today", "7d", "30d", "month") or last == today:
        # partial current day: compare with the same stretch of time, shifted back by whole days
        shift = timedelta(days=(last - first).days + 1)
        p0, p1 = t0 - shift, t1 - shift
    else:
        p0, p1 = t0 - length, t0
    return Period(preset, first, last, t0, t1, p0, p1)


def _scope(q: Select, actor: Actor, branch_id: uuid.UUID | None) -> Select:
    actor.require(*VIEWERS)
    if branch_id is not None:
        actor.require_branch(branch_id)
        q = q.where(Sale.branch_id == branch_id)
    elif not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return q.where(Sale.status == "completed")


@dataclass
class Kpis:
    sales: int = 0               # net of refunds made in the period
    transactions: int = 0
    items: Decimal = Decimal(0)  # net of items returned in the period
    flagged: int = 0
    refunds: int = 0

    @property
    def basket(self) -> int:
        return round(self.sales / self.transactions) if self.transactions else 0


def _kpis(db: Session, actor: Actor, t0: datetime, t1: datetime, branch_id) -> Kpis:
    q = select(func.coalesce(func.sum(Sale.total), 0), func.count(Sale.id),
               func.count(Sale.id).filter(Sale.price_mismatch.is_(True))).where(Sale.sold_at >= t0, Sale.sold_at < t1)
    s, n, f = db.execute(_scope(q, actor, branch_id)).one()
    qi = (select(func.coalesce(func.sum(SaleLine.quantity), 0))
          .join(Sale, and_(Sale.id == SaleLine.sale_id, Sale.company_id == SaleLine.company_id))
          .where(Sale.sold_at >= t0, Sale.sold_at < t1))
    i = db.scalar(_scope(qi, actor, branch_id))
    per_return = (select(SaleReturnLine.return_id, func.sum(SaleReturnLine.quantity).label("q"))
                  .group_by(SaleReturnLine.return_id).subquery())
    rq = (select(func.coalesce(func.sum(SaleReturn.amount), 0), func.coalesce(func.sum(per_return.c.q), 0))
          .join(Sale, Sale.id == SaleReturn.sale_id).join(per_return, per_return.c.return_id == SaleReturn.id)
          .where(SaleReturn.created_at >= t0, SaleReturn.created_at < t1))
    r, ret_items = db.execute(_scope(rq, actor, branch_id)).one()
    r = int(r)
    return Kpis(int(s) - r, int(n), Decimal(i) - Decimal(ret_items), int(f), r)


def _returns_by(db: Session, actor: Actor, t0: datetime, t1: datetime, branch_id, key) -> dict:
    """Refunds made in [t0, t1) summed by key (a column or expression on sale_returns / sales)."""
    q = (select(key, func.sum(SaleReturn.amount)).join(Sale, Sale.id == SaleReturn.sale_id)
         .where(SaleReturn.created_at >= t0, SaleReturn.created_at < t1).group_by(key))
    return {k: int(v) for k, v in db.execute(_scope(q, actor, branch_id))}


@dataclass
class KpiPair:
    now: Kpis
    before: Kpis

    @staticmethod
    def change(a, b) -> float | None:
        """Percent change, or None when there is nothing to compare with."""
        return None if not b else round((float(a) - float(b)) / float(b) * 100, 1)

    def changes(self) -> dict[str, float | None]:
        return {"sales": self.change(self.now.sales, self.before.sales),
                "transactions": self.change(self.now.transactions, self.before.transactions),
                "basket": self.change(self.now.basket, self.before.basket),
                "items": self.change(self.now.items, self.before.items)}


def kpis(db: Session, actor: Actor, p: Period, branch_id: uuid.UUID | None = None) -> KpiPair:
    return KpiPair(_kpis(db, actor, p.start, p.end, branch_id), _kpis(db, actor, p.prev_start, p.prev_end, branch_id))


def _day(col=Sale.sold_at):
    return func.date(func.timezone(LOCAL, col))


def daily(db: Session, actor: Actor, p: Period, branch_id=None) -> list[tuple[date, int, int]]:
    """(day, sales, transactions) for every day of the period, zeros included."""
    d = _day()
    q = select(d, func.sum(Sale.total), func.count(Sale.id)).where(Sale.sold_at >= p.start, Sale.sold_at < p.end).group_by(d)
    got = {r[0]: (int(r[1]), int(r[2])) for r in db.execute(_scope(q, actor, branch_id))}
    back = _returns_by(db, actor, p.start, p.end, branch_id, _day(SaleReturn.created_at))
    return [(day, got.get(day, (0, 0))[0] - back.get(day, 0), got.get(day, (0, 0))[1]) for day in p.days]


def by_branch(db: Session, actor: Actor, p: Period, branch_id=None) -> list[tuple[Branch, int, int]]:
    q = (select(Branch, func.sum(Sale.total), func.count(Sale.id)).join(Branch, Branch.id == Sale.branch_id)
         .where(Sale.sold_at >= p.start, Sale.sold_at < p.end).group_by(Branch.id).order_by(func.sum(Sale.total).desc()))
    back = _returns_by(db, actor, p.start, p.end, branch_id, SaleReturn.branch_id)
    rows = [(b, int(s) - back.get(b.id, 0), int(n)) for b, s, n in db.execute(_scope(q, actor, branch_id))]
    return sorted(rows, key=lambda r: -r[1])


def by_method(db: Session, actor: Actor, p: Period, branch_id=None) -> list[tuple[str, int, int]]:
    q = (select(Payment.method, func.sum(Payment.amount), func.count(func.distinct(Sale.id)))
         .join(Sale, and_(Sale.id == Payment.sale_id, Sale.company_id == Payment.company_id))
         .where(Sale.sold_at >= p.start, Sale.sold_at < p.end).group_by(Payment.method)
         .order_by(func.sum(Payment.amount).desc()))
    back = _returns_by(db, actor, p.start, p.end, branch_id, SaleReturn.method)
    rows = [(m, int(s) - back.get(m, 0), int(n)) for m, s, n in db.execute(_scope(q, actor, branch_id))]
    return sorted(rows, key=lambda r: -r[1])


def by_hour(db: Session, actor: Actor, p: Period, branch_id=None) -> tuple[list[tuple[int, int, int]], list[list[int]]]:
    """Totals per hour of day (0–23), and a weekday × hour grid of sales (Monday = row 0)."""
    local = func.timezone(LOCAL, Sale.sold_at)
    h, dow = func.extract("hour", local), func.extract("isodow", local)
    q = (select(dow, h, func.sum(Sale.total), func.count(Sale.id)).where(Sale.sold_at >= p.start, Sale.sold_at < p.end)
         .group_by(dow, h))
    hours = [[i, 0, 0] for i in range(24)]
    grid = [[0] * 24 for _ in range(7)]
    for d, hr, s, n in db.execute(_scope(q, actor, branch_id)):
        hours[int(hr)][1] += int(s)
        hours[int(hr)][2] += int(n)
        grid[int(d) - 1][int(hr)] += int(s)
    return [tuple(x) for x in hours], grid


def top_products(db: Session, actor: Actor, p: Period, branch_id=None, limit: int = 10):
    """(name, unit, quantity, sales) for the best sellers by sales amount."""
    q = (select(SaleLine.product_id, func.max(SaleLine.name), func.max(SaleLine.unit), func.sum(SaleLine.quantity),
                func.sum(SaleLine.total))
         .join(Sale, and_(Sale.id == SaleLine.sale_id, Sale.company_id == SaleLine.company_id))
         .where(Sale.sold_at >= p.start, Sale.sold_at < p.end).group_by(SaleLine.product_id)
         .order_by(func.sum(SaleLine.total).desc()).limit(limit))
    rows = list(db.execute(_scope(q.limit(None).limit(limit * 3), actor, branch_id)))
    rq = (select(SaleReturnLine.product_id, func.sum(SaleReturnLine.quantity), func.sum(SaleReturnLine.amount))
          .join(SaleReturn, SaleReturn.id == SaleReturnLine.return_id).join(Sale, Sale.id == SaleReturn.sale_id)
          .where(SaleReturn.created_at >= p.start, SaleReturn.created_at < p.end).group_by(SaleReturnLine.product_id))
    back = {pid: (Decimal(q_), int(a)) for pid, q_, a in db.execute(_scope(rq, actor, branch_id))}
    out = [(name, unit, Decimal(qty) - back.get(pid, (0, 0))[0], int(total) - back.get(pid, (0, 0))[1])
           for pid, name, unit, qty, total in rows]
    return sorted(out, key=lambda r: -r[3])[:limit]


def dashboard(db: Session, actor: Actor) -> dict | None:
    """Owner/manager dashboard: today so far vs yesterday at the same time, and the last 30 days."""
    if not actor.has(*VIEWERS):
        return None
    today = period("today")
    month = period("30d")
    return {"kpis": kpis(db, actor, today), "trend": daily(db, actor, month)}


def csv_text(section: str, rows: list, t) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    if section == "daily":
        w.writerow([t("rep.day"), t("rep.sales"), t("rep.transactions")])
        w.writerows([(d.isoformat(), s, n) for d, s, n in rows])
    elif section == "branch":
        w.writerow([t("menu.branch"), t("rep.sales"), t("rep.transactions")])
        w.writerows([(b.name, s, n) for b, s, n in rows])
    elif section == "method":
        w.writerow([t("sale.payment"), t("rep.sales"), t("rep.transactions")])
        w.writerows([(t("pay." + m), s, n) for m, s, n in rows])
    elif section == "hour":
        w.writerow([t("rep.hour"), t("rep.sales"), t("rep.transactions")])
        w.writerows([(f"{h:02d}:00", s, n) for h, s, n in rows])
    elif section == "products":
        w.writerow([t("product.name"), t("product.unit"), t("rep.qty"), t("rep.sales")])
        w.writerows([(name, unit, f"{q.normalize():f}", s) for name, unit, q, s in rows])
    return buf.getvalue()
