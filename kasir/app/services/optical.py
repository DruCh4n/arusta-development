"""Optical store module: customers, prescriptions (append-only) and glasses orders.

A glasses order is an ordinary sale taken with a down payment (sales.balance = still owed), plus a workshop
status: ordered → in progress → ready → picked up, or cancelled (which voids the sale and returns the stock).
Everything here is only there when the company has the optical module switched on.
"""
import re
import urllib.parse
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..clock import WIB
from ..models import (Branch, Company, Customer, Lab, OpticalOrder, OpticalRemake, OpticalRemakeLine, Prescription, Product,
                      RecipeItem, Sale, StockDocument, StockDocumentLine, StockMovement, User)
from . import audit, catalog, pos, shifts, stock
from .common import flush_unique

ROLES = shifts.SELLERS  # owner, manager, cashier
STATUSES = ("ordered", "in_progress", "ready", "picked_up", "cancelled")
OPEN = ("ordered", "in_progress", "ready")
FLOW = ("ordered", "in_progress", "ready", "picked_up")
PHONE_RE = re.compile(r"^\+?[0-9]{8,15}$")
BOARD_LIMIT = 300
MANAGE = ("owner", "manager")  # labs, lab cost and profit


def enabled(db: Session, actor: Actor) -> bool:
    if actor.company_id is None:
        return False
    c = db.get(Company, actor.company_id)
    return bool(c and c.feature_optical)


def require(db: Session, actor: Actor) -> None:
    """The module must be on (else the pages do not exist) and the person must sell."""
    if not enabled(db, actor):
        raise NotFound()
    actor.require(*ROLES)


def today() -> date:
    return datetime.now(WIB).date()


# ── Customers ─────────────────────────────────────────────────────────────
def clean_phone(v) -> str:
    return re.sub(r"[\s\-().]", "", str(v or ""))


def _customer_fields(data: dict) -> tuple[dict, dict]:
    errors: dict[str, str] = {}
    name = " ".join(str(data.get("name") or "").split())
    if not 2 <= len(name) <= 120:
        errors["name"] = "err.customer_name"
    phone = clean_phone(data.get("phone"))
    if not PHONE_RE.match(phone):
        errors["phone"] = "err.phone"
    birth = None
    raw = str(data.get("birth_date") or "").strip()
    if raw:
        try:
            birth = date.fromisoformat(raw)
            if not date(1900, 1, 1) <= birth <= today():
                raise ValueError
        except ValueError:
            errors["birth_date"] = "err.date"
    notes = str(data.get("notes") or "").strip()
    if len(notes) > 500:
        errors["notes"] = "err.too_long"
    return {"name": name, "phone": phone, "birth_date": birth, "notes": notes,
            "reminders_off": bool(data.get("reminders_off"))}, errors


def _save_customer(db: Session, c: Customer) -> None:
    try:
        with db.begin_nested():
            db.add(c)
            db.flush()
    except IntegrityError:
        raise Invalid({"phone": "err.phone_taken"}) from None


def create_customer(db: Session, actor: Actor, data: dict) -> Customer:
    require(db, actor)
    actor.require_employee()
    vals, errors = _customer_fields(data)
    if errors:
        raise Invalid(errors)
    c = Customer(company_id=actor.company_id, created_by=actor.id, **vals)
    _save_customer(db, c)
    audit.record(db, actor, "create", "customer", c.id, after={"name": c.name, "phone": c.phone})
    return c


def update_customer(db: Session, actor: Actor, customer_id: uuid.UUID, data: dict) -> Customer:
    require(db, actor)
    c = get_customer(db, actor, customer_id)
    vals, errors = _customer_fields(data)
    if errors:
        raise Invalid(errors)
    before = {"name": c.name, "phone": c.phone}
    for k, v in vals.items():
        setattr(c, k, v)
    c.updated_at = func.now()
    _save_customer(db, c)
    audit.record(db, actor, "update", "customer", c.id, before=before, after={"name": c.name, "phone": c.phone})
    return c


def get_customer(db: Session, actor: Actor, customer_id) -> Customer:
    require(db, actor)
    try:
        c = db.get(Customer, uuid.UUID(str(customer_id)))
    except ValueError:
        c = None
    if c is None:
        raise NotFound()
    return c


def search_customers(db: Session, actor: Actor, q: str = "", limit: int = 100) -> list[Customer]:
    """By name or phone (digits are matched anywhere in the number). One query."""
    require(db, actor)
    stmt = select(Customer).order_by(Customer.name).limit(limit)
    q = (q or "").strip()[:60]
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        digits = re.sub(r"\D", "", q)
        conds = [Customer.name.ilike(like)]
        if len(digits) >= 3:
            conds.append(Customer.phone.like(f"%{digits}%"))
        stmt = stmt.where(or_(*conds))
    return list(db.scalars(stmt))


# ── Prescriptions ────────────────────────────────────────────────────────
def _power(v, key: str, lo: Decimal, hi: Decimal, errors: dict) -> Decimal | None:
    """'-1.25', '-1,25', '+0.50' → Decimal. Empty = none. Must be in 0.25 steps."""
    s = str(v or "").strip().replace(",", ".").replace(" ", "")
    if s in ("", "+", "-"):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        errors[key] = "err.rx_step"
        return None
    if not d.is_finite() or not lo <= d <= hi or (d * 4) % 1 != 0:
        errors[key] = "err.rx_step"
        return None
    return d.quantize(Decimal("0.01"))


def _axis(v, key: str, errors: dict) -> int | None:
    s = str(v or "").strip()
    if not s:
        return None
    if not s.isdigit() or not 0 <= int(s) <= 180:
        errors[key] = "err.rx_axis"
        return None
    return int(s)


def _rx_fields(data: dict) -> tuple[dict, dict]:
    errors: dict[str, str] = {}
    out: dict = {}
    for eye in ("od", "os"):
        out[f"{eye}_sph"] = _power(data.get(f"{eye}_sph"), f"{eye}_sph", Decimal(-30), Decimal(30), errors)
        out[f"{eye}_cyl"] = _power(data.get(f"{eye}_cyl"), f"{eye}_cyl", Decimal(-10), Decimal(10), errors)
        out[f"{eye}_axis"] = _axis(data.get(f"{eye}_axis"), f"{eye}_axis", errors)
        out[f"{eye}_add"] = _power(data.get(f"{eye}_add"), f"{eye}_add", Decimal(0), Decimal(4), errors)
        if out[f"{eye}_cyl"] and out[f"{eye}_axis"] is None and f"{eye}_axis" not in errors:
            errors[f"{eye}_axis"] = "err.rx_axis_needed"
    pd_raw = str(data.get("pd") or "").strip().replace(",", ".")
    out["pd"] = None
    if pd_raw:
        try:
            pd = Decimal(pd_raw)
            if not pd.is_finite() or not Decimal(40) <= pd <= Decimal(85) or (pd * 2) % 1 != 0:
                raise InvalidOperation
            out["pd"] = pd.quantize(Decimal("0.1"))
        except InvalidOperation:
            errors["pd"] = "err.rx_pd"
    if not errors and all(out[k] is None for k in ("od_sph", "od_cyl", "os_sph", "os_cyl", "od_add", "os_add")):
        errors["od_sph"] = "err.rx_empty"
    source = data.get("source")
    if source not in ("exam", "external"):
        errors["source"] = "err.required"
    out["source"] = source
    out["examiner"] = " ".join(str(data.get("examiner") or "").split())[:80]
    if source == "exam" and len(out["examiner"]) < 2:
        errors["examiner"] = "err.examiner"
    out["notes"] = str(data.get("notes") or "").strip()
    if len(out["notes"]) > 500:
        errors["notes"] = "err.too_long"
    return out, errors


def create_prescription(db: Session, actor: Actor, customer_id, data: dict) -> Prescription:
    require(db, actor)
    actor.require_employee()
    c = get_customer(db, actor, customer_id)
    vals, errors = _rx_fields(data)
    if errors:
        raise Invalid(errors)
    rx = Prescription(company_id=actor.company_id, customer_id=c.id, created_by=actor.id, **vals)
    db.add(rx)
    db.flush()
    audit.record(db, actor, "create", "prescription", rx.id, after={"customer": c.name, "source": rx.source})
    return rx


def prescriptions(db: Session, actor: Actor, customer_id: uuid.UUID) -> list[tuple[Prescription, str]]:
    """Newest first, with the name of whoever wrote it down. One query."""
    require(db, actor)
    return list(db.execute(select(Prescription, User.name).join(User, User.id == Prescription.created_by)
                           .where(Prescription.customer_id == customer_id)
                           .order_by(Prescription.created_at.desc())).tuples())


def fmt_power(d: Decimal | None) -> str:
    """+1.25 / -0.50 / 0.00; empty when not given."""
    if d is None:
        return ""
    return f"{d:+.2f}" if d != 0 else "0.00"


# ── Orders ───────────────────────────────────────────────────────────────
def _date_or_none(v, key: str, errors: dict) -> date | None:
    raw = str(v or "").strip()
    if not raw:
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        errors[key] = "err.date"
        return None
    if not today() <= d <= today() + timedelta(days=365):
        errors[key] = "err.promised_date"
    return d


def create_order(db: Session, actor: Actor, data: dict) -> OpticalOrder:
    """data: {id (made by the browser so a double click is harmless), customer_id, prescription_id, lines,
    payment {method, amount (the down payment), tendered, reference}, promised_date, notes}.
    The sale is taken in the cashier's open shift, at that shift's branch."""
    require(db, actor)
    actor.require_employee()
    try:
        sale_id = uuid.UUID(str(data.get("id")))
    except ValueError:
        raise Invalid({"id": "err.sale_id"}) from None
    existing = db.scalar(select(OpticalOrder).where(OpticalOrder.sale_id == sale_id))
    if existing is not None:
        return existing
    errors: dict[str, str] = {}
    try:
        customer = get_customer(db, actor, data.get("customer_id"))
    except NotFound:
        raise Invalid({"customer_id": "err.customer"}) from None
    rx_id = None
    if data.get("prescription_id"):
        try:
            rx = db.get(Prescription, uuid.UUID(str(data.get("prescription_id"))))
        except ValueError:
            rx = None
        if rx is None or rx.customer_id != customer.id:
            errors["prescription_id"] = "err.prescription"
        else:
            rx_id = rx.id
    promised = _date_or_none(data.get("promised_date"), "promised_date", errors)
    notes = str(data.get("notes") or "").strip()
    if len(notes) > 500:
        errors["notes"] = "err.too_long"
    if errors:
        raise Invalid(errors)
    sale, _ = pos.create_sale(db, actor, {"id": str(sale_id), "lines": data.get("lines"),
                                          "order_discount": data.get("order_discount"), "note": "",
                                          "payment": data.get("payment") or {}}, deposit=True)
    o = OpticalOrder(company_id=actor.company_id, branch_id=sale.branch_id, customer_id=customer.id,
                     prescription_id=rx_id, sale_id=sale.id, promised_date=promised, notes=notes, created_by=actor.id)
    db.add(o)
    db.flush()
    audit.record(db, actor, "create", "optical_order", o.id,
                 after={"receipt_no": sale.receipt_no, "customer": customer.name, "total": sale.total,
                        "down_payment": sale.paid, "balance": sale.balance})
    return o


def get_order(db: Session, actor: Actor, order_id) -> OpticalOrder:
    require(db, actor)
    try:
        o = db.get(OpticalOrder, uuid.UUID(str(order_id)))
    except ValueError:
        o = None
    if o is None or not actor.can_branch(o.branch_id):
        raise NotFound()
    return o


def set_status(db: Session, actor: Actor, order_id, status: str) -> OpticalOrder:
    """Move an order forward (steps may be skipped). Picking up needs the balance paid in full."""
    o = get_order(db, actor, order_id)
    actor.require_employee()
    if status not in FLOW or status == "ordered":
        raise Invalid({"status": "err.status"})
    if o.status not in OPEN or FLOW.index(status) <= FLOW.index(o.status):
        raise Invalid({"status": "err.status"})
    sale = db.get(Sale, o.sale_id)
    if status == "picked_up" and sale.balance > 0:
        raise Invalid({"status": "err.balance_open"})
    before = o.status
    o.status = status
    if status == "ready":
        o.ready_at = func.now()
    if status == "picked_up":
        o.picked_up_at = func.now()
        if o.ready_at is None:
            o.ready_at = func.now()
    db.flush()
    audit.record(db, actor, "status", "optical_order", o.id, before={"status": before}, after={"status": status})
    db.refresh(o)
    return o


def cancel_order(db: Session, actor: Actor, order_id, reason: str) -> OpticalOrder:
    """Manager/owner with a reason: the sale is voided (the stock goes back) and the order closed."""
    actor.require("owner", "manager")
    o = get_order(db, actor, order_id)
    if o.status not in OPEN:
        raise Invalid({"reason": "err.status"})
    reason = (reason or "").strip()
    pos.void_sale(db, actor, o.sale_id, reason)  # checks the reason and writes the reverse stock movements
    o.status, o.cancelled_at, o.cancel_reason = "cancelled", func.now(), reason
    db.flush()
    audit.record(db, actor, "cancel", "optical_order", o.id, after={"reason": reason})
    db.refresh(o)
    return o


def pay(db: Session, actor: Actor, order_id, payment: dict):
    o = get_order(db, actor, order_id)
    if o.status not in OPEN:
        raise Invalid({"amount": "err.status"})
    return pos.pay_balance(db, actor, o.sale_id, payment)


@dataclass
class BoardRow:
    order: OpticalOrder
    receipt_no: str
    customer: str
    phone: str
    branch: str
    total: int
    balance: int
    overdue: bool
    lab_late: bool = False
    remake: bool = False        # has a remake / warranty job that is not done yet


def is_overdue(o: OpticalOrder, on: date | None = None) -> bool:
    return o.status in ("ordered", "in_progress") and o.promised_date is not None and o.promised_date < (on or today())


def is_lab_late(o: OpticalOrder, on: date | None = None) -> bool:
    """Sent to the lab, not back yet, and the lab's promised date has passed."""
    return (o.status in OPEN and o.lab_sent_on is not None and o.lab_received_on is None and o.lab_due_on is not None
            and o.lab_due_on < (on or today()))


def _scope(actor: Actor, branch_id: uuid.UUID | None) -> list:
    scope = []
    if branch_id:
        scope.append(OpticalOrder.branch_id == branch_id)
    if not actor.all_branches:
        scope.append(OpticalOrder.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return scope


def _lab_late_sql():
    return (OpticalOrder.status.in_(OPEN) & OpticalOrder.lab_sent_on.is_not(None) & OpticalOrder.lab_received_on.is_(None)
            & (OpticalOrder.lab_due_on < today()))


def _at_lab_sql():
    return OpticalOrder.status.in_(OPEN) & OpticalOrder.lab_sent_on.is_not(None) & OpticalOrder.lab_received_on.is_(None)


def _remake_open_sql():
    return exists().where(OpticalRemake.order_id == OpticalOrder.id, OpticalRemake.status != "done")


def _counts(db: Session, scope: list) -> dict[str, int]:
    """Orders per status, plus 'late', 'open', 'at_lab', 'lab_late' and 'remake'. One query."""
    late = (OpticalOrder.status.in_(("ordered", "in_progress")) & (OpticalOrder.promised_date < today()))
    counts = Counter({s: 0 for s in STATUSES})
    counts["late"] = counts["at_lab"] = counts["lab_late"] = counts["remake"] = 0
    for st, n, n_late, n_lab, n_lab_late, n_remake in db.execute(
            select(OpticalOrder.status, func.count(), func.count().filter(late), func.count().filter(_at_lab_sql()),
                   func.count().filter(_lab_late_sql()), func.count().filter(_remake_open_sql()))
            .where(*scope).group_by(OpticalOrder.status)):
        counts[st] += n
        counts["late"] += n_late
        counts["at_lab"] += n_lab
        counts["lab_late"] += n_lab_late
        counts["remake"] += n_remake
    counts["open"] = sum(counts[s] for s in OPEN)
    return dict(counts)


def board(db: Session, actor: Actor, status: str = "open", branch_id: uuid.UUID | None = None,
          q: str = "") -> tuple[list[BoardRow], dict[str, int]]:
    """Orders for the board plus counts per status (for the chips). Two queries, whatever the size.
    status: one of STATUSES, 'open' (not picked up / cancelled), 'late', 'at_lab', 'lab_late', 'remake' or 'all'."""
    require(db, actor)
    scope = _scope(actor, branch_id)
    counts = _counts(db, scope)
    stmt = (select(OpticalOrder, Sale.receipt_no, Customer.name, Customer.phone, Branch.code, Sale.total, Sale.balance,
                   _remake_open_sql())
            .join(Sale, Sale.id == OpticalOrder.sale_id).join(Customer, Customer.id == OpticalOrder.customer_id)
            .join(Branch, Branch.id == OpticalOrder.branch_id).where(*scope))
    if status == "open":
        stmt = stmt.where(OpticalOrder.status.in_(OPEN))
    elif status == "late":
        stmt = stmt.where(OpticalOrder.status.in_(("ordered", "in_progress")), OpticalOrder.promised_date < today())
    elif status == "at_lab":
        stmt = stmt.where(_at_lab_sql())
    elif status == "lab_late":
        stmt = stmt.where(_lab_late_sql())
    elif status == "remake":
        stmt = stmt.where(_remake_open_sql())
    elif status in STATUSES:
        stmt = stmt.where(OpticalOrder.status == status)
    q = (q or "").strip()[:60]
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(Customer.name.ilike(like), Sale.receipt_no.ilike(like), Customer.phone.like(like)))
    stmt = stmt.order_by(OpticalOrder.promised_date.asc().nulls_last(), OpticalOrder.created_at.desc()).limit(BOARD_LIMIT)
    t = today()
    rows = [BoardRow(o, rno, cname, phone, bcode, total, bal, is_overdue(o, t), is_lab_late(o, t), rmk)
            for o, rno, cname, phone, bcode, total, bal, rmk in db.execute(stmt).tuples()]
    return rows, counts


def customer_orders(db: Session, actor: Actor, customer_id: uuid.UUID) -> list[BoardRow]:
    require(db, actor)
    stmt = (select(OpticalOrder, Sale.receipt_no, Branch.code, Sale.total, Sale.balance)
            .join(Sale, Sale.id == OpticalOrder.sale_id).join(Branch, Branch.id == OpticalOrder.branch_id)
            .where(OpticalOrder.customer_id == customer_id).order_by(OpticalOrder.created_at.desc()))
    if not actor.all_branches:
        stmt = stmt.where(OpticalOrder.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    t = today()
    return [BoardRow(o, rno, "", "", bcode, total, bal, is_overdue(o, t), is_lab_late(o, t))
            for o, rno, bcode, total, bal in db.execute(stmt).tuples()]


def status_counts(db: Session, actor: Actor) -> dict[str, int] | None:
    """For the dashboard: open orders by status and how many are late. None when the module is off."""
    if not enabled(db, actor) or not actor.has(*ROLES):
        return None
    return _counts(db, _scope(actor, None))


# ── WhatsApp ─────────────────────────────────────────────────────────────
def wa_number(phone: str) -> str:
    """08123… / +628123… / 628123… → 628123… (wa.me wants the country code without +)."""
    p = clean_phone(phone).lstrip("+")
    if p.startswith("0"):
        p = "62" + p[1:]
    return p


def wa_link(company: str, branch: str, customer: str, phone: str, receipt_no: str, balance: int) -> str:
    rest = f" Sisa pembayaran: Rp {balance:,}.".replace(",", ".") if balance > 0 else ""
    msg = (f"Halo {customer}, kacamata Anda (pesanan {receipt_no}) sudah siap diambil di {company} {branch}.{rest} "
           f"Terima kasih!")
    return f"https://wa.me/{wa_number(phone)}?text={urllib.parse.quote(msg)}"


# ── Detail + lab job sheet ───────────────────────────────────────────────
@dataclass
class JobLine:
    name: str
    quantity: Decimal
    unit: str
    parts: list[tuple[str, Decimal, str]]  # a package's frame + lenses


@dataclass
class OrderView:
    order: OpticalOrder
    sale: Sale
    customer: Customer
    rx: Prescription | None
    branch: Branch
    company: Company
    created_by: str
    lines: list[JobLine]
    overdue: bool
    wa_url: str
    lab: Lab | None = None
    lab_late: bool = False
    profit: "Profit | None" = None   # owners and managers only
    remakes: list = None             # RemakeRow, oldest first


def view(db: Session, actor: Actor, order_id) -> OrderView:
    """Everything the order page and the job sheet show. A fixed number of queries."""
    o = get_order(db, actor, order_id)
    sale = db.get(Sale, o.sale_id)
    customer = db.get(Customer, o.customer_id)
    rx = db.get(Prescription, o.prescription_id) if o.prescription_id else None
    branch = db.get(Branch, o.branch_id)
    company = db.get(Company, o.company_id)
    creator = db.get(User, o.created_by)
    pids = [ln.product_id for ln in sale.lines]
    parts: dict[uuid.UUID, list[tuple[str, Decimal, str]]] = defaultdict(list)
    if pids:
        for r, name, unit in db.execute(select(RecipeItem, Product.name, Product.unit)
                                        .join(Product, Product.id == RecipeItem.component_id)
                                        .where(RecipeItem.product_id.in_(pids)).order_by(Product.name)).tuples():
            parts[r.product_id].append((name, r.quantity, unit))
    lines = [JobLine(ln.name, ln.quantity, ln.unit, parts.get(ln.product_id, [])) for ln in sale.lines]
    url = wa_link(company.name, branch.name, customer.name, customer.phone, sale.receipt_no, sale.balance)
    lab = db.get(Lab, o.lab_id) if o.lab_id else None
    money = profit(db, o, sale) if actor.has(*MANAGE) else None
    return OrderView(o, sale, customer, rx, branch, company, creator.name if creator else "", lines, is_overdue(o), url,
                     lab, is_lab_late(o), money, order_remakes(db, o.id))


# ── Labs ─────────────────────────────────────────────────────────────────
def labs(db: Session, actor: Actor, active_only: bool = False) -> list[Lab]:
    require(db, actor)
    stmt = select(Lab).order_by(func.lower(Lab.name))
    if active_only:
        stmt = stmt.where(Lab.active)
    return list(db.scalars(stmt))


def save_lab(db: Session, actor: Actor, lab_id: uuid.UUID | None, data: dict) -> Lab:
    require(db, actor)
    actor.require(*MANAGE)
    errors: dict[str, str] = {}
    name = " ".join(str(data.get("name") or "").split())
    if not 2 <= len(name) <= 80:
        errors["name"] = "err.name_len"
    phone = clean_phone(data.get("phone"))
    if phone and not PHONE_RE.match(phone):
        errors["phone"] = "err.phone"
    notes = str(data.get("notes") or "").strip()
    if len(notes) > 300:
        errors["notes"] = "err.too_long"
    if errors:
        raise Invalid(errors)
    if lab_id:
        lab = db.get(Lab, lab_id)
        if lab is None:
            raise NotFound()
        before = audit.snapshot(lab, ("name", "phone", "notes", "active"))
    else:
        lab, before = Lab(company_id=actor.company_id), None
    lab.name, lab.phone, lab.notes, lab.active = name, phone, notes, bool(data.get("active", True))
    flush_unique(db, lab, {"name": "err.lab_taken"})
    after = audit.snapshot(lab, ("name", "phone", "notes", "active"))
    if after != before:
        audit.record(db, actor, "update" if before else "create", "lab", lab.id, before=before, after=after)
    return lab


def _day(v, key: str, errors: dict, future_ok: bool = False) -> date | None:
    raw = str(v or "").strip()
    if not raw:
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        errors[key] = "err.date"
        return None
    if d < today() - timedelta(days=365) or d > today() + timedelta(days=365 if future_ok else 0):
        errors[key] = "err.lab_date"
    return d


LAB_FIELDS = ("lab_id", "lab_sent_on", "lab_due_on", "lab_received_on", "lab_cost", "lab_note")


def _lab_values(db: Session, actor: Actor, job, data: dict) -> dict:
    """Check a lab form for an order or a remake (job). Cashiers cannot see or change the cost."""
    errors: dict[str, str] = {}
    lab_id = None
    if data.get("lab_id"):
        try:
            lab = db.get(Lab, uuid.UUID(str(data["lab_id"])))
        except ValueError:
            lab = None
        if lab is None or (not lab.active and lab.id != job.lab_id):
            errors["lab_id"] = "err.lab"
        else:
            lab_id = lab.id
    sent = _day(data.get("lab_sent_on"), "lab_sent_on", errors)
    due = _day(data.get("lab_due_on"), "lab_due_on", errors, future_ok=True)
    back = _day(data.get("lab_received_on"), "lab_received_on", errors)
    if sent and not lab_id:
        errors["lab_id"] = "err.lab_needed"
    if back and not sent:
        errors["lab_received_on"] = "err.lab_not_sent"
    if sent and due and due < sent:
        errors["lab_due_on"] = "err.lab_due_before"
    if sent and back and back < sent:
        errors["lab_received_on"] = "err.lab_back_before"
    note = str(data.get("lab_note") or "").strip()
    if len(note) > 300:
        errors["lab_note"] = "err.too_long"
    cost = job.lab_cost
    if actor.has(*MANAGE) and "lab_cost" in data:
        raw = re.sub(r"[^\d]", "", str(data.get("lab_cost") or ""))
        cost = int(raw) if raw else None
        if cost is not None and cost > 1_000_000_000:
            errors["lab_cost"] = "err.range"
    if errors:
        raise Invalid(errors)
    return {"lab_id": lab_id, "lab_sent_on": sent, "lab_due_on": due, "lab_received_on": back, "lab_cost": cost,
            "lab_note": note}


def update_lab_job(db: Session, actor: Actor, order_id, data: dict) -> OpticalOrder:
    """Which lab, when it went, when the lab promised it, when it came back, and (owner/manager) what the lab charged.
    Sending an order that is still 'ordered' moves it to 'in progress'."""
    o = get_order(db, actor, order_id)
    actor.require_employee()
    vals = _lab_values(db, actor, o, data)
    before = audit.snapshot(o, LAB_FIELDS)
    for k, val in vals.items():
        setattr(o, k, val)
    moved = vals["lab_sent_on"] is not None and o.status == "ordered"
    if moved:
        o.status = "in_progress"
    db.flush()
    after = audit.snapshot(o, LAB_FIELDS)
    if after != before or moved:
        audit.record(db, actor, "lab", "optical_order", o.id, before=before, after=after | ({"status": o.status} if moved else {}))
    db.refresh(o)
    return o


@dataclass
class LabStats:
    lab: Lab
    at_lab: int
    late: int
    jobs_30d: int
    cost_30d: int


def lab_stats(db: Session, actor: Actor) -> list[LabStats]:
    """Per lab: orders there now, late ones, and jobs + cost sent in the last 30 days. Two queries."""
    rows = labs(db, actor)
    scope = _scope(actor, None)
    since = today() - timedelta(days=30)
    recent = OpticalOrder.lab_sent_on >= since
    stats = {lid: (a, l, j, c) for lid, a, l, j, c in db.execute(
        select(OpticalOrder.lab_id, func.count().filter(_at_lab_sql()), func.count().filter(_lab_late_sql()),
               func.count().filter(recent), func.coalesce(func.sum(OpticalOrder.lab_cost).filter(recent), 0))
        .where(OpticalOrder.lab_id.is_not(None), *scope).group_by(OpticalOrder.lab_id))}
    return [LabStats(lab, *stats.get(lab.id, (0, 0, 0, 0))) for lab in rows]


# ── Remakes / warranty ───────────────────────────────────────────────────
REMAKE_KINDS = ("remake", "warranty")
REMAKE_FLOW = ("open", "ready", "done")
REMAKE_FROM = ("ready", "picked_up")   # an order must be finished before it can be remade
REMAKE_MAX_LINES = 10


def get_remake(db: Session, actor: Actor, remake_id) -> OpticalRemake:
    require(db, actor)
    try:
        r = db.get(OpticalRemake, uuid.UUID(str(remake_id)))
    except ValueError:
        r = None
    if r is None or not actor.can_branch(r.branch_id):
        raise NotFound()
    return r


def is_remake_lab_late(r: OpticalRemake, on: date | None = None) -> bool:
    return (r.status != "done" and r.lab_sent_on is not None and r.lab_received_on is None and r.lab_due_on is not None
            and r.lab_due_on < (on or today()))


def _remake_lines(db: Session, raw) -> tuple[list[tuple[Product, Decimal]], dict]:
    """[{product_id, quantity}] → [(product, qty)]. Empty rows are skipped; the same item twice is added up."""
    errors: dict[str, str] = {}
    want: dict[uuid.UUID, Decimal] = {}
    for row in raw or []:
        pid_raw, q_raw = str(row.get("product_id") or "").strip(), str(row.get("quantity") or "").strip()
        if not pid_raw:
            continue
        try:
            pid = uuid.UUID(pid_raw)
            q = Decimal(q_raw.replace(",", ".") or "1")
            if not q.is_finite() or q <= 0 or q > 99 or q != q.quantize(Decimal("0.001")):
                raise InvalidOperation
        except (ValueError, InvalidOperation):
            errors["lines"] = "err.qty"
            continue
        want[pid] = want.get(pid, Decimal(0)) + q
    if len(want) > REMAKE_MAX_LINES:
        errors["lines"] = "err.remake_many"
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(want))))} if want else {}
    out = []
    for pid, q in want.items():
        p = products.get(pid)
        if p is None or not p.active:
            errors["lines"] = "err.product"
        elif catalog.is_model(db, pid):
            errors["lines"] = "err.pick_variant"
        elif q > 99:
            errors["lines"] = "err.qty"
        else:
            out.append((p, q))
    return out, errors


def create_remake(db: Session, actor: Actor, order_id, data: dict) -> OpticalRemake:
    """Owner/manager: a remake or warranty job on a ready / picked-up order, with a reason. No new sale: the customer
    pays nothing. Whatever it uses still comes off stock (at the order's branch), and that cost plus any lab cost
    counts against the original order's profit. data: {id (optional, from the form), kind, reason, lines}."""
    actor.require(*MANAGE)
    actor.require_employee()
    o = get_order(db, actor, order_id)
    rid = None
    if data.get("id"):
        try:
            rid = uuid.UUID(str(data["id"]))
        except ValueError:
            raise Invalid({"id": "err.sale_id"}) from None
        existing = db.get(OpticalRemake, rid)
        if existing is not None:
            return existing
    errors: dict[str, str] = {}
    if o.status not in REMAKE_FROM:
        errors["kind"] = "err.remake_status"
    kind = str(data.get("kind") or "")
    if kind not in REMAKE_KINDS:
        errors["kind"] = errors.get("kind", "err.remake_kind")
    reason = " ".join(str(data.get("reason") or "").split())
    if not 3 <= len(reason) <= 300:
        errors["reason"] = "err.reason"
    lines, line_errors = _remake_lines(db, data.get("lines"))
    errors |= line_errors
    if errors:
        raise Invalid(errors)
    r = OpticalRemake(company_id=o.company_id, order_id=o.id, branch_id=o.branch_id, kind=kind, reason=reason,
                      created_by=actor.id)
    if rid:
        r.id = rid
    db.add(r)
    db.flush()
    for p, q in lines:
        db.add(OpticalRemakeLine(company_id=o.company_id, remake_id=r.id, product_id=p.id, name=p.name, quantity=q))
    used = stock.usage(db, [(p.id, q) for p, q in lines])
    stock.post(db, actor, o.company_id, o.branch_id, {k: -v for k, v in used.items()}, "remake", "remake", r.id, reason)
    db.flush()
    audit.record(db, actor, "remake", "optical_order", o.id,
                 after={"remake_id": str(r.id), "kind": kind, "reason": reason,
                        "items": [f"{p.name} ×{q.normalize()}" for p, q in lines]})
    db.refresh(r)
    return r


def set_remake_status(db: Session, actor: Actor, remake_id, status: str) -> OpticalRemake:
    r = get_remake(db, actor, remake_id)
    actor.require_employee()
    if status not in REMAKE_FLOW[1:] or r.status == "done" or REMAKE_FLOW.index(status) <= REMAKE_FLOW.index(r.status):
        raise Invalid({"status": "err.status"})
    before = r.status
    r.status = status
    if status == "ready" or r.ready_at is None:
        r.ready_at = func.now()
    if status == "done":
        r.done_at = func.now()
    db.flush()
    audit.record(db, actor, "status", "optical_remake", r.id, before={"status": before}, after={"status": status})
    db.refresh(r)
    return r


def update_remake_lab(db: Session, actor: Actor, remake_id, data: dict) -> OpticalRemake:
    r = get_remake(db, actor, remake_id)
    actor.require_employee()
    if r.status == "done":
        raise Invalid({"lab_id": "err.status"})
    vals = _lab_values(db, actor, r, data)
    before = audit.snapshot(r, LAB_FIELDS)
    for k, val in vals.items():
        setattr(r, k, val)
    db.flush()
    after = audit.snapshot(r, LAB_FIELDS)
    if after != before:
        audit.record(db, actor, "lab", "optical_remake", r.id, before=before, after=after)
    db.refresh(r)
    return r


@dataclass
class RemakeRow:
    remake: OpticalRemake
    lines: list[OpticalRemakeLine]
    lab: Lab | None
    lab_late: bool
    created_by: str


def order_remakes(db: Session, order_id: uuid.UUID) -> list[RemakeRow]:
    """Every remake of one order, oldest first, with what it used. Two queries."""
    rows = list(db.execute(select(OpticalRemake, Lab, User.name).outerjoin(Lab, Lab.id == OpticalRemake.lab_id)
                           .join(User, User.id == OpticalRemake.created_by)
                           .where(OpticalRemake.order_id == order_id).order_by(OpticalRemake.created_at)).tuples())
    lines: dict[uuid.UUID, list[OpticalRemakeLine]] = defaultdict(list)
    if rows:
        for ln in db.scalars(select(OpticalRemakeLine).where(OpticalRemakeLine.remake_id.in_([r.id for r, _, _ in rows]))
                             .order_by(OpticalRemakeLine.name)):
            lines[ln.remake_id].append(ln)
    t = today()
    return [RemakeRow(r, lines.get(r.id, []), lab, is_remake_lab_late(r, t), who) for r, lab, who in rows]


@dataclass
class RemakeView:
    row: RemakeRow
    order: OpticalOrder
    sale: Sale
    customer: Customer
    rx: Prescription | None
    branch: Branch
    number: int          # 1 for the first remake of this order, 2 for the second …


def remake_view(db: Session, actor: Actor, remake_id) -> RemakeView:
    r = get_remake(db, actor, remake_id)
    o = db.get(OpticalOrder, r.order_id)
    rows = order_remakes(db, o.id)
    n, row = next((i + 1, x) for i, x in enumerate(rows) if x.remake.id == r.id)
    return RemakeView(row, o, db.get(Sale, o.sale_id), db.get(Customer, o.customer_id),
                      db.get(Prescription, o.prescription_id) if o.prescription_id else None, db.get(Branch, o.branch_id), n)


def remake_items(db: Session, actor: Actor, o: OpticalOrder, sale: Sale) -> list[tuple[str, str, bool]]:
    """What a remake can use: (id, name, from this order). The order's own items first, then everything else sold."""
    own = {ln.product_id for ln in sale.lines}
    items = pos.pos_items(db, actor, o.branch_id)
    first = [(str(i.id), i.name, True) for i in items if i.id in own]
    return first + [(str(i.id), i.name, False) for i in items if i.id not in own]


# ── Profit per order ─────────────────────────────────────────────────────
@dataclass
class Profit:
    revenue: int                 # what the customer pays, without tax (0 when cancelled)
    lab_cost: int | None         # None: sent to a lab but its cost is not entered yet
    goods_cost: int | None       # None: some item has no purchase price on any receive
    missing: list[str]           # items without a purchase price
    profit: int | None
    remake_cost: int | None = 0  # remakes / warranty jobs: what they used + their lab cost (None: something unknown)
    remakes: int = 0


def avg_costs(db: Session, product_ids) -> dict[uuid.UUID, Decimal]:
    """Average purchase price per item over every receive that has one. One query."""
    if not product_ids:
        return {}
    q = StockDocumentLine.quantity
    return {pid: Decimal(total) / Decimal(qty) for pid, total, qty in db.execute(
        select(StockDocumentLine.product_id, func.sum(q * StockDocumentLine.unit_cost), func.sum(q))
        .join(StockDocument, StockDocument.id == StockDocumentLine.document_id)
        .where(StockDocument.kind == "receive", StockDocumentLine.unit_cost.is_not(None), q > 0,
               StockDocumentLine.product_id.in_(list(product_ids)))
        .group_by(StockDocumentLine.product_id)) if qty}


def _net_out(db: Session, ref_type: str, ref_ids: list) -> dict[uuid.UUID, Decimal]:
    """What left the shelf for these documents, per item (returns netted out). One query."""
    if not ref_ids:
        return {}
    return {pid: -qty for pid, qty in db.execute(
        select(StockMovement.product_id, func.sum(StockMovement.quantity))
        .where(StockMovement.ref_type == ref_type, StockMovement.ref_id.in_(ref_ids))
        .group_by(StockMovement.product_id)) if qty < 0}


def profit(db: Session, o: OpticalOrder, sale: Sale) -> Profit:
    """Revenue − lab cost − what the frame and lenses that left the shelf cost (average purchase price)
    − what remakes / warranty jobs on this order used and their lab cost."""
    revenue = 0 if sale.status == "void" else sale.total - sale.tax
    used = _net_out(db, "sale", [sale.id])
    remakes = list(db.scalars(select(OpticalRemake).where(OpticalRemake.order_id == o.id)))
    redo = _net_out(db, "remake", [r.id for r in remakes])
    costs = avg_costs(db, set(used) | set(redo))
    missing_ids = [pid for pid in set(used) | set(redo) if pid not in costs]
    missing = sorted(db.scalars(select(Product.name).where(Product.id.in_(missing_ids)))) if missing_ids else []

    def value(items: dict[uuid.UUID, Decimal]) -> int | None:
        if any(p not in costs for p in items):
            return None
        return int(sum((q * costs[p] for p, q in items.items()), Decimal(0)).quantize(Decimal(1)))

    goods = value(used)
    lab = o.lab_cost if o.lab_cost is not None else (None if o.lab_id else 0)
    remake_goods = value(redo)
    remake_labs = [r.lab_cost if r.lab_cost is not None else (None if r.lab_id else 0) for r in remakes]
    remake_cost = None if remake_goods is None or None in remake_labs else remake_goods + sum(remake_labs)
    parts = (lab, goods, remake_cost)
    money = None if None in parts else revenue - sum(parts)
    return Profit(revenue, lab, goods, missing, money, remake_cost, len(remakes))
