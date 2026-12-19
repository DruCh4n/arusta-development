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

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..clock import WIB
from ..models import Branch, Company, Customer, OpticalOrder, Prescription, Product, RecipeItem, Sale, User
from . import audit, pos, shifts

ROLES = shifts.SELLERS  # owner, manager, cashier
STATUSES = ("ordered", "in_progress", "ready", "picked_up", "cancelled")
OPEN = ("ordered", "in_progress", "ready")
FLOW = ("ordered", "in_progress", "ready", "picked_up")
PHONE_RE = re.compile(r"^\+?[0-9]{8,15}$")
BOARD_LIMIT = 300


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
    return {"name": name, "phone": phone, "birth_date": birth, "notes": notes}, errors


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


def is_overdue(o: OpticalOrder, on: date | None = None) -> bool:
    return o.status in ("ordered", "in_progress") and o.promised_date is not None and o.promised_date < (on or today())


def _scope(actor: Actor, branch_id: uuid.UUID | None) -> list:
    scope = []
    if branch_id:
        scope.append(OpticalOrder.branch_id == branch_id)
    if not actor.all_branches:
        scope.append(OpticalOrder.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return scope


def _counts(db: Session, scope: list) -> dict[str, int]:
    """Orders per status, plus 'late' and 'open'. One query."""
    late = (OpticalOrder.status.in_(("ordered", "in_progress")) & (OpticalOrder.promised_date < today()))
    counts = Counter({s: 0 for s in STATUSES})
    counts["late"] = 0
    for st, n, n_late in db.execute(select(OpticalOrder.status, func.count(), func.count().filter(late))
                                    .where(*scope).group_by(OpticalOrder.status)):
        counts[st] += n
        counts["late"] += n_late
    counts["open"] = sum(counts[s] for s in OPEN)
    return dict(counts)


def board(db: Session, actor: Actor, status: str = "open", branch_id: uuid.UUID | None = None,
          q: str = "") -> tuple[list[BoardRow], dict[str, int]]:
    """Orders for the board plus counts per status (for the chips). Two queries, whatever the size.
    status: one of STATUSES, 'open' (not picked up / cancelled), 'late' or 'all'."""
    require(db, actor)
    scope = _scope(actor, branch_id)
    counts = _counts(db, scope)
    stmt = (select(OpticalOrder, Sale.receipt_no, Customer.name, Customer.phone, Branch.code, Sale.total, Sale.balance)
            .join(Sale, Sale.id == OpticalOrder.sale_id).join(Customer, Customer.id == OpticalOrder.customer_id)
            .join(Branch, Branch.id == OpticalOrder.branch_id).where(*scope))
    if status == "open":
        stmt = stmt.where(OpticalOrder.status.in_(OPEN))
    elif status == "late":
        stmt = stmt.where(OpticalOrder.status.in_(("ordered", "in_progress")), OpticalOrder.promised_date < today())
    elif status in STATUSES:
        stmt = stmt.where(OpticalOrder.status == status)
    q = (q or "").strip()[:60]
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(Customer.name.ilike(like), Sale.receipt_no.ilike(like), Customer.phone.like(like)))
    stmt = stmt.order_by(OpticalOrder.promised_date.asc().nulls_last(), OpticalOrder.created_at.desc()).limit(BOARD_LIMIT)
    t = today()
    rows = [BoardRow(o, rno, cname, phone, bcode, total, bal, is_overdue(o, t))
            for o, rno, cname, phone, bcode, total, bal in db.execute(stmt).tuples()]
    return rows, counts


def customer_orders(db: Session, actor: Actor, customer_id: uuid.UUID) -> list[BoardRow]:
    require(db, actor)
    stmt = (select(OpticalOrder, Sale.receipt_no, Branch.code, Sale.total, Sale.balance)
            .join(Sale, Sale.id == OpticalOrder.sale_id).join(Branch, Branch.id == OpticalOrder.branch_id)
            .where(OpticalOrder.customer_id == customer_id).order_by(OpticalOrder.created_at.desc()))
    if not actor.all_branches:
        stmt = stmt.where(OpticalOrder.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    t = today()
    return [BoardRow(o, rno, "", "", bcode, total, bal, is_overdue(o, t))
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
    return OrderView(o, sale, customer, rx, branch, company, creator.name if creator else "", lines, is_overdue(o), url)
