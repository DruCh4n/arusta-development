"""WhatsApp reminders for optical customers.

Two kinds, worked out from data the shop already has (nothing is sent automatically, so no paid WhatsApp service):
- eye_check: about 12 months after the customer's latest prescription.
- contact_lens: a product with "remind to buy again after N days" bought on a glasses order is due
  N days × quantity after that purchase (e.g. monthly lenses, 3 pairs → 90 days).
A staff member taps one button: it is logged and WhatsApp opens with a ready-made message. A reminder handled once
(sent or skipped) never comes back; a new exam or a new purchase starts a new one.
"""
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..clock import WIB
from ..models import Company, Customer, CustomerReminder, OpticalOrder, Prescription, Product, Sale, SaleLine, User
from . import audit, optical

KINDS = ("eye_check", "contact_lens")
EYE_CHECK_DAYS = 365
AHEAD_DAYS = 7          # show reminders up to a week before they are due
HISTORY_DAYS = 2 * 365  # contact-lens purchases older than this are not looked at
LIST_LIMIT = 300


@dataclass
class Due:
    kind: str
    customer: Customer
    basis_on: date            # the exam / purchase date
    due_on: date
    product: Product | None = None
    quantity: Decimal | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.customer.id}:{self.product.id if self.product else ''}:{self.basis_on.isoformat()}"


def _day(dt) -> date:
    return dt.astimezone(WIB).date()


def _handled(db: Session, kind: str) -> set[tuple]:
    return {(c, p, b) for c, p, b in db.execute(select(CustomerReminder.customer_id, CustomerReminder.product_id,
                                                       CustomerReminder.basis_on).where(CustomerReminder.kind == kind))}


def eye_checks(db: Session, on: date) -> list[Due]:
    """Customers whose latest prescription is about a year old. Two queries."""
    latest = (select(Prescription.customer_id, func.max(Prescription.created_at).label("at"))
              .group_by(Prescription.customer_id).subquery())
    cutoff = on + timedelta(days=AHEAD_DAYS) - timedelta(days=EYE_CHECK_DAYS)
    handled = _handled(db, "eye_check")
    out = []
    for c, at in db.execute(select(Customer, latest.c.at).join(latest, latest.c.customer_id == Customer.id)
                            .where(~Customer.reminders_off).order_by(latest.c.at)):
        basis = _day(at)
        if basis <= cutoff and (c.id, None, basis) not in handled:
            out.append(Due("eye_check", c, basis, basis + timedelta(days=EYE_CHECK_DAYS)))
    return out


def contact_lenses(db: Session, on: date) -> list[Due]:
    """The latest purchase per customer and rebuy product (on a glasses order that was not cancelled). Three queries."""
    since = on - timedelta(days=HISTORY_DAYS)
    rows = db.execute(
        select(OpticalOrder.customer_id, SaleLine.product_id, SaleLine.quantity, Sale.created_at)
        .join(Sale, Sale.id == OpticalOrder.sale_id).join(SaleLine, SaleLine.sale_id == Sale.id)
        .join(Product, Product.id == SaleLine.product_id)
        .where(Product.repurchase_days.is_not(None), Sale.status != "void", OpticalOrder.status != "cancelled",
               Sale.created_at >= since)).all()
    latest: dict[tuple, tuple[date, Decimal]] = {}
    for cid, pid, qty, at in rows:
        d = _day(at)
        cur = latest.get((cid, pid))
        if cur is None or d > cur[0]:
            latest[(cid, pid)] = (d, qty)
        elif d == cur[0]:
            latest[(cid, pid)] = (d, cur[1] + qty)
    if not latest:
        return []
    customers = {c.id: c for c in db.scalars(select(Customer).where(Customer.id.in_({c for c, _ in latest}),
                                                                       ~Customer.reminders_off))}
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_({p for _, p in latest})))}
    handled = _handled(db, "contact_lens")
    out = []
    for (cid, pid), (basis, qty) in latest.items():
        c, p = customers.get(cid), products.get(pid)
        if c is None or p is None or not p.repurchase_days or (cid, pid, basis) in handled:
            continue
        due = basis + timedelta(days=int(p.repurchase_days * max(qty, Decimal(1))))
        if due <= on + timedelta(days=AHEAD_DAYS):
            out.append(Due("contact_lens", c, basis, due, p, qty))
    return sorted(out, key=lambda d: d.due_on)


def due(db: Session, actor: Actor) -> dict[str, list[Due]]:
    optical.require(db, actor)
    on = optical.today()
    return {"eye_check": eye_checks(db, on)[:LIST_LIMIT], "contact_lens": contact_lenses(db, on)[:LIST_LIMIT]}


def counts(db: Session, actor: Actor) -> dict[str, int] | None:
    """For the dashboard and the menu: how many are waiting. None when the module is off."""
    if not optical.enabled(db, actor) or not actor.has(*optical.ROLES):
        return None
    on = optical.today()
    return {"eye_check": len(eye_checks(db, on)), "contact_lens": len(contact_lenses(db, on))}


def message(company: str, d: Due) -> str:
    if d.kind == "eye_check":
        return (f"Halo {d.customer.name}, ini dari {company}. Sudah sekitar 1 tahun sejak pemeriksaan mata terakhir Anda "
                f"({d.basis_on.strftime('%d-%m-%Y')}). Yuk periksa mata lagi supaya kacamata tetap pas dan nyaman. "
                f"Balas pesan ini untuk atur jadwal. Terima kasih!")
    return (f"Halo {d.customer.name}, ini dari {company}. {d.product.name} yang Anda beli pada "
            f"{d.basis_on.strftime('%d-%m-%Y')} sepertinya sudah hampir habis. Mau kami siapkan lagi? "
            f"Balas pesan ini ya. Terima kasih!")


def wa_url(company: str, d: Due) -> str:
    return f"https://wa.me/{optical.wa_number(d.customer.phone)}?text={urllib.parse.quote(message(company, d))}"


def _find(db: Session, actor: Actor, key: str) -> Due:
    """key = kind:customer:product:basis, as shown on the list. It must still be due."""
    try:
        kind, cid, pid, basis = key.split(":")
        cid, basis_on = uuid.UUID(cid), date.fromisoformat(basis)
        pid = uuid.UUID(pid) if pid else None
    except ValueError:
        raise NotFound() from None
    if kind not in KINDS:
        raise NotFound()
    on = optical.today()
    pool = eye_checks(db, on) if kind == "eye_check" else contact_lenses(db, on)
    for d in pool:
        if d.customer.id == cid and d.basis_on == basis_on and (d.product.id if d.product else None) == pid:
            return d
    raise Invalid({"reminder": "err.reminder_gone"})


def handle(db: Session, actor: Actor, key: str, action: str) -> tuple[Due, str | None]:
    """Log a reminder as sent (returns the WhatsApp link) or skipped."""
    optical.require(db, actor)
    actor.require_employee()
    if action not in ("sent", "skipped"):
        raise Invalid({"reminder": "err.status"})
    d = _find(db, actor, key)
    try:
        with db.begin_nested():
            db.add(CustomerReminder(company_id=actor.company_id, customer_id=d.customer.id, kind=d.kind,
                                    product_id=d.product.id if d.product else None, basis_on=d.basis_on, due_on=d.due_on,
                                    action=action, created_by=actor.id))
            db.flush()
    except IntegrityError:
        raise Invalid({"reminder": "err.reminder_gone"}) from None
    audit.record(db, actor, "reminder_" + action, "customer", d.customer.id,
                 after={"kind": d.kind, "product": d.product.name if d.product else None, "basis_on": d.basis_on.isoformat()})
    company = db.get(Company, actor.company_id)
    return d, (wa_url(company.name, d) if action == "sent" else None)


@dataclass
class Handled:
    reminder: CustomerReminder
    customer: str
    product: str | None
    by: str


def recent(db: Session, actor: Actor, days: int = 30) -> list[Handled]:
    optical.require(db, actor)
    return [Handled(r, c, p, u) for r, c, p, u in db.execute(
        select(CustomerReminder, Customer.name, Product.name, User.name)
        .join(Customer, Customer.id == CustomerReminder.customer_id)
        .outerjoin(Product, Product.id == CustomerReminder.product_id)
        .join(User, User.id == CustomerReminder.created_by)
        .where(CustomerReminder.created_at >= func.now() - timedelta(days=days))
        .order_by(CustomerReminder.created_at.desc()).limit(100)).tuples()]


def set_opt_out(db: Session, actor: Actor, customer_id, off: bool) -> Customer:
    c = optical.get_customer(db, actor, customer_id)
    actor.require_employee()
    if c.reminders_off != off:
        c.reminders_off = off
        db.flush()
        audit.record(db, actor, "update", "customer", c.id, before={"reminders_off": not off}, after={"reminders_off": off})
    return c
