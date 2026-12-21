"""Selling: the server prices every sale itself, numbers it, takes the payment and writes the stock ledger.

The sale id is made by the tablet, so sending the same sale twice is harmless (it is stored once).
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import tax as taxmod
from ..actor import Actor, Forbidden, Invalid, NotFound
from ..clock import WIB
from ..models import (Branch, BranchProduct, Company, Payment, Product, Sale, SaleLine, SaleReturn, Shift, StockMovement,
                      User)
from . import audit, catalog, discounts, shifts, stock

METHODS = shifts.METHODS
MAX_LINES = 100
MAX_QTY = Decimal("100000")


def _int(v, default=0) -> int:
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        raise ValueError
    if isinstance(v, int):
        return v
    s = str(v).replace(".", "").strip()
    if not s.isdigit():
        raise ValueError
    return int(s)


@dataclass
class PosItem:
    id: str
    name: str
    category_id: str
    price: int
    unit: str
    emoji: str
    image: str
    sku: str
    low: bool
    model: str = ""        # variants: the model's id, name and this variant's colour/size (the till groups them)
    model_name: str = ""
    variant: str = ""


def pos_items(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[PosItem]:
    """What the cashier can tap, at this branch's price, with a low-stock flag. Constant query count."""
    low = stock.low_stock(db, branch_id)
    return [PosItem(str(m.id), m.name, str(m.category_id or ""), m.price, m.unit, m.emoji or "",
                    f"/products/{m.image_id}/image?v={m.image_version}" if m.image_version else "", m.sku or "", m.id in low,
                    str(m.model_id) if m.model_id else "", m.model_name, m.variant)
            for m in catalog.menu(db, actor, branch_id)]


def _uuid_or_none(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        return None


OFFLINE_MAX_AGE = timedelta(days=14)


def _sold_at(v) -> datetime:
    """The tablet's clock for an offline sale: not in the future (5 min slack) and at most 14 days old."""
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise Invalid({"sold_at": "err.sold_at"}) from None
    if dt.tzinfo is None:
        raise Invalid({"sold_at": "err.sold_at"})
    now = datetime.now(WIB)
    if dt > now + timedelta(minutes=5) or dt < now - OFFLINE_MAX_AGE:
        raise Invalid({"sold_at": "err.sold_at"})
    return dt


def _money(v, key: str, errors: dict) -> int:
    try:
        n = _int(v)
    except ValueError:
        errors[key] = "err.number"
        return 0
    if not 0 <= n <= 1_000_000_000:
        errors[key] = "err.range"
    return n


def _payment_fields(pay: dict, amount: int, errors: dict) -> tuple[str | None, str, int | None]:
    """Method, reference and cash tendered for a payment of `amount`. Nothing is needed for a zero payment."""
    method = pay.get("method")
    reference = str(pay.get("reference") or "").strip()
    if amount == 0:
        return None, "", None
    if method not in METHODS:
        raise Invalid({"payment": "err.pay_method"})
    tendered = None
    if method == "cash":
        tendered = _money(pay.get("tendered") if pay.get("tendered") not in (None, "") else amount, "tendered", errors)
        if tendered < amount:
            errors["tendered"] = "err.not_enough_cash"
    elif method in ("transfer", "card") and not reference:
        errors["reference"] = "err.reference_needed"
    if len(reference) > 60:
        errors["reference"] = "err.too_long"
    return method, reference, tendered


MAX_PARTS = 4


def _split(parts, total: int, errors: dict) -> list[tuple[str, int, str, int | None]]:
    """Split payment: [{method, amount, tendered, reference}] that together pay exactly `total`.
    At most MAX_PARTS parts and one cash part; only the cash part may be tendered above its amount (the change)."""
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS or not all(isinstance(p, dict) for p in parts):
        raise Invalid({"payment": "err.split"})
    out = []
    for i, p in enumerate(parts):
        amt = _money(p.get("amount"), "payment", errors)
        if amt <= 0:
            errors["payment"] = "err.split_amount"
            continue
        method, reference, tendered = _payment_fields(p, amt, errors)
        out.append((method, amt, reference, tendered))
    if errors:
        raise Invalid(errors)
    if sum(1 for m, *_ in out if m == "cash") > 1:
        raise Invalid({"payment": "err.split_cash"})
    if sum(a for _, a, _, _ in out) != total:
        raise Invalid({"payment": "err.split_sum"})
    return out


def create_sale(db: Session, actor: Actor, payload: dict, deposit: bool = False) -> tuple[Sale, bool]:
    """Returns (sale, created). payload:
    {id, lines: [{product_id, quantity, discount}], order_discount, note,
     payment: {method, tendered, reference}} or, to split it, payments: [{method, amount, tendered, reference}, ...]
    adding up to the total (see _split). Online, prices sent by the tablet are ignored.

    Offline sales (synced later from the tablet's outbox) add: offline: true, shift_id, sold_at (tablet time),
    offline_ref (temporary receipt number), lines[].unit_price, totals {tax, total} and tax {mode, rate, name}.
    The customer already paid, so the price actually charged is kept; if it differs from today's price
    the sale is flagged price_mismatch for the reports.

    deposit=True (optical orders only, never from the tablet): payment.amount is a down payment from 0 to the
    total; the rest is kept as sales.balance and paid later with pay_balance()."""
    actor.require(*shifts.SELLERS)
    actor.require_employee()
    try:
        sale_id = uuid.UUID(str(payload.get("id")))
    except ValueError:
        raise Invalid({"id": "err.sale_id"}) from None

    existing = db.get(Sale, sale_id)
    if existing is not None:
        if existing.cashier_id != actor.id:
            raise Invalid({"id": "err.sale_id"})
        return existing, False

    offline = payload.get("offline") is True and not deposit
    if not offline:  # an expired subscription stops new sales; sales already made offline are still accepted
        from .billing import require_can_sell

        require_can_sell(db, actor)
    if offline:
        shift = db.get(Shift, _uuid_or_none(payload.get("shift_id")))
        if shift is None or shift.user_id != actor.id:
            raise Invalid({"shift": "err.offline_shift"})
        sold_at = _sold_at(payload.get("sold_at"))
        offline_ref = str(payload.get("offline_ref") or "")[:40] or None
    else:
        shift = shifts.current(db, actor)
        if shift is None:
            raise Invalid({"shift": "err.no_shift"})
        sold_at, offline_ref = None, None
    mismatch = False
    branch_id = shift.branch_id
    actor.require_branch(branch_id)

    errors: dict[str, str] = {}
    raw_lines = payload.get("lines") or []
    if not isinstance(raw_lines, list) or not raw_lines:
        raise Invalid({"lines": "err.cart_empty"})
    if len(raw_lines) > MAX_LINES:
        raise Invalid({"lines": "err.cart_too_big"})

    # Re-price everything here. Two queries for all products and branch overrides.
    ids = []
    for i, ln in enumerate(raw_lines):
        try:
            ids.append(uuid.UUID(str(ln.get("product_id"))))
        except (ValueError, AttributeError):
            raise Invalid({"lines": "err.product"}) from None
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(ids)))}
    # A model with variants is never sold itself: the cashier picks a colour/size.
    models = set(db.scalars(select(Product.variant_of).where(Product.variant_of.in_(ids)).distinct()))
    overrides = {bp.product_id: bp for bp in db.scalars(select(BranchProduct).where(
        BranchProduct.branch_id == branch_id, BranchProduct.product_id.in_(ids)))}

    lines: list[SaleLine] = []
    for i, (pid, ln) in enumerate(zip(ids, raw_lines)):
        p = products.get(pid)
        bp = overrides.get(pid)
        on_sale = p is not None and p.active and not (bp is not None and not bp.available)
        if p is None or (not on_sale and not offline):
            errors[f"line_{i}"] = "err.not_for_sale"
            continue
        if pid in models:
            errors[f"line_{i}"] = "err.pick_variant"
            continue
        price = bp.price_override if bp is not None and bp.price_override is not None else p.price
        if offline:
            charged = _money(ln.get("unit_price"), f"line_{i}", errors)
            if charged != price or not on_sale:
                mismatch = True
            price = charged
        try:
            qty = Decimal(str(ln.get("quantity", "1")).replace(",", "."))
            if not (Decimal(0) < qty <= MAX_QTY) or qty.as_tuple().exponent < -3:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            errors[f"line_{i}"] = "err.qty"
            continue
        gross = int((price * qty).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        disc = _money(ln.get("discount"), f"line_{i}", errors)
        if disc > gross:
            errors[f"line_{i}"] = "err.discount_too_big"
            continue
        lines.append(SaleLine(company_id=actor.company_id, sale_id=sale_id, line_no=i + 1, product_id=pid, name=p.name,
                              unit=p.unit, quantity=qty, unit_price=price, discount=disc, total=gross - disc,
                              commission=catalog.commission_for(p, qty, gross - disc)))
    subtotal = sum(ln.total for ln in lines)
    order_discount = _money(payload.get("order_discount"), "order_discount", errors)
    if order_discount > subtotal:
        errors["order_discount"] = "err.discount_too_big"
    note = str(payload.get("note") or "").strip()
    if len(note) > 300:
        errors["note"] = "err.too_long"
    if errors:
        raise Invalid(errors)

    company = db.get(Company, actor.company_id)
    line_disc = sum(ln.discount for ln in lines)
    approved_by, over_limit = discounts.check(db, actor, company, branch_id, subtotal + line_disc,
                                              line_disc + order_discount, payload.get("approval"), offline)
    tax_mode, tax_rate, tax_name = company.tax_mode, company.tax_rate, company.tax_name
    if offline:
        # Use the tax the tablet showed the customer; flag it if it is not today's tax.
        tx = payload.get("tax") or {}
        try:
            c_mode, c_rate = tx.get("mode"), Decimal(str(tx.get("rate")))
        except (InvalidOperation, ValueError):
            c_mode, c_rate = None, None
        if c_mode in taxmod.MODES and c_rate is not None and Decimal(0) <= c_rate <= 100:
            if (c_mode, c_rate) != (tax_mode, tax_rate):
                mismatch = True
            tax_mode, tax_rate, tax_name = c_mode, c_rate, str(tx.get("name") or "")[:30]
    t = taxmod.compute(subtotal - order_discount, tax_mode, tax_rate)
    if offline:
        totals = payload.get("totals") or {}
        try:
            c_total = _int(totals.get("total"), t.total)
        except ValueError:
            raise Invalid({"totals": "err.totals"}) from None
        if c_total != t.total:
            raise Invalid({"totals": "err.totals"})  # the tablet and the server disagree on the sum: never guess

    pay = payload.get("payment") or {}
    amount = t.total
    if deposit:
        amount = _money(pay.get("amount"), "amount", errors)
        if amount > t.total:
            errors["amount"] = "err.dp_too_big"
        if errors:
            raise Invalid(errors)
    if not deposit and payload.get("payments") is not None and t.total > 0:
        parts = _split(payload.get("payments"), t.total, errors)
    else:
        method, reference, tendered = _payment_fields(pay, amount, errors)
        if errors:
            raise Invalid(errors)
        parts = [(method, amount, reference, tendered)] if amount > 0 else []
    change = sum((td - a) for _, a, _, td in parts if td is not None)

    receipt_no = db.scalar(text("select next_receipt_number(:b, coalesce(:at, now()))"), {"b": branch_id, "at": sold_at})
    sale = Sale(id=sale_id, company_id=actor.company_id, branch_id=branch_id, shift_id=shift.id, cashier_id=actor.id,
                receipt_no=receipt_no, subtotal=subtotal, order_discount=order_discount, tax=t.tax, total=t.total,
                paid=amount, change_given=change, balance=t.total - amount, tax_mode=tax_mode, tax_rate=tax_rate,
                tax_name=tax_name, note=note, offline=offline, offline_ref=offline_ref, price_mismatch=mismatch,
                discount_approved_by=approved_by, discount_over_limit=over_limit)
    if sold_at is not None:
        sale.sold_at = sold_at
    try:
        with db.begin_nested():
            db.add(sale)
            db.flush()
    except IntegrityError:
        raise Invalid({"id": "err.sale_id"}) from None  # same id in another company (or a race): never merge
    db.add_all(lines)
    for method, part, reference, tendered in parts:  # clock_timestamp keeps the parts in the order they were taken
        db.add(Payment(company_id=actor.company_id, sale_id=sale_id, shift_id=shift.id, method=method, amount=part,
                       tendered=tendered, reference=reference, created_by=actor.id, created_at=func.clock_timestamp()))
    db.flush()
    used = stock.usage(db, [(ln.product_id, ln.quantity) for ln in lines])
    stock.post(db, actor, actor.company_id, branch_id, {k: -v for k, v in used.items()}, "sale", "sale", sale_id)
    if approved_by is not None:
        audit.record(db, actor, "discount_approved", "sale", sale_id,
                     after={"receipt_no": receipt_no, "approved_by": str(approved_by),
                            "discount": line_disc + order_discount})
    db.refresh(sale)
    return sale, True


def pay_balance(db: Session, actor: Actor, sale_id: uuid.UUID, pay: dict) -> Payment:
    """Take (part of) what is still owed on a deposit sale, in the actor's open shift (any branch they work in).
    pay: {method, amount, tendered, reference}. Returns the payment; the change is amount tendered - amount."""
    actor.require(*shifts.SELLERS)
    actor.require_employee()
    s = db.scalar(select(Sale).where(Sale.id == sale_id).with_for_update())
    if s is None or not actor.can_branch(s.branch_id):
        raise NotFound()
    if s.status != "completed" or s.balance <= 0:
        raise Invalid({"amount": "err.nothing_owed"})
    shift = shifts.current(db, actor)
    if shift is None:
        raise Invalid({"shift": "err.no_shift"})
    errors: dict[str, str] = {}
    amount = _money(pay.get("amount") if pay.get("amount") not in (None, "") else s.balance, "amount", errors)
    if not errors and not 0 < amount <= s.balance:
        errors["amount"] = "err.pay_amount"
    if errors:
        raise Invalid(errors)
    method, reference, tendered = _payment_fields(pay, amount, errors)
    if errors:
        raise Invalid(errors)
    p = Payment(company_id=s.company_id, sale_id=s.id, shift_id=shift.id, method=method, amount=amount,
                tendered=tendered, reference=reference, created_by=actor.id,
                created_at=func.clock_timestamp())  # keeps several payments in one transaction in order
    db.add(p)
    s.paid, s.balance = s.paid + amount, s.balance - amount
    db.flush()
    db.expire(s, ["payments"])
    audit.record(db, actor, "pay_balance", "sale", s.id, after={"amount": amount, "method": method,
                                                               "balance": s.balance, "receipt_no": s.receipt_no})
    return p


def get_sale(db: Session, actor: Actor, sale_id: uuid.UUID) -> Sale:
    actor.require(*shifts.SELLERS)
    s = db.get(Sale, sale_id)
    if s is None or not actor.can_branch(s.branch_id):
        raise NotFound()
    return s


def void_sale(db: Session, actor: Actor, sale_id: uuid.UUID, reason: str) -> Sale:
    """Manager/owner only, with a reason. Writes reverse stock movements and an audit entry."""
    actor.require("owner", "manager")
    actor.require_employee()
    s = get_sale(db, actor, sale_id)
    reason = (reason or "").strip()
    if not 3 <= len(reason) <= 300:
        raise Invalid({"reason": "err.void_reason"})
    if s.status == "void":
        raise Invalid({"reason": "err.already_void"})
    if db.scalar(select(func.count()).select_from(SaleReturn).where(SaleReturn.sale_id == s.id)):
        raise Invalid({"reason": "err.void_has_returns"})  # part of it was already refunded: return the rest instead
    moves = list(db.scalars(select(StockMovement).where(StockMovement.ref_type == "sale", StockMovement.ref_id == s.id)))
    stock.post(db, actor, s.company_id, s.branch_id, {m.product_id: -m.quantity for m in moves}, "void", "sale", s.id,
               note=reason)
    s.status, s.void_reason, s.voided_by, s.voided_at = "void", reason, actor.id, func.now()
    db.flush()
    audit.record(db, actor, "void", "sale", s.id, before={"status": "completed", "total": s.total, "receipt_no": s.receipt_no},
                 after={"status": "void", "reason": reason})
    db.refresh(s)
    return s


@dataclass
class Receipt:
    sale: Sale
    company: Company
    branch: Branch
    cashier: str


def receipt(db: Session, actor: Actor, sale_id: uuid.UUID) -> Receipt:
    s = get_sale(db, actor, sale_id)  # cashiers: any receipt from their own branches (to reprint)
    return Receipt(s, db.get(Company, s.company_id), db.get(Branch, s.branch_id), db.get(User, s.cashier_id).name)


def receipt_json(r: Receipt) -> dict:
    """Plain data for the ESC/POS printer script."""
    s = r.sale
    return {
        "store": r.company.name, "branch": r.branch.name, "address": r.branch.address or "",
        "header": r.company.receipt_header, "footer": r.company.receipt_footer,
        "receipt_no": s.receipt_no, "time": s.sold_at.astimezone(WIB).strftime("%d-%m-%Y %H:%M"), "cashier": r.cashier,
        "status": s.status,
        "lines": [{"name": ln.name, "qty": f"{ln.quantity.normalize():f}", "unit": ln.unit, "price": ln.unit_price,
                   "discount": ln.discount, "total": ln.total} for ln in s.lines],
        "subtotal": s.subtotal, "order_discount": s.order_discount,
        "tax": s.tax, "tax_label": taxmod.label(s.tax_name, s.tax_rate) if s.tax_mode != "none" else "",
        "tax_mode": s.tax_mode, "total": s.total,
        "payments": [{"method": p.method, "amount": p.amount, "tendered": p.tendered, "reference": p.reference}
                     for p in s.payments],
        "change": s.change_given, "balance": s.balance,
    }


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=WIB)
    return start, start + timedelta(days=1)


def sales_list(db: Session, actor: Actor, day: date, branch_id: uuid.UUID | None = None,
               shift_id: uuid.UUID | None = None) -> list[tuple[Sale, str, str]]:
    """Sales of one WIB day (or one shift) with branch code and cashier name. One query (+1 selectin each for lines/payments)."""
    actor.require(*shifts.SELLERS)
    q = (select(Sale, Branch.code, User.name).join(Branch, Branch.id == Sale.branch_id).join(User, User.id == Sale.cashier_id)
         .order_by(Sale.sold_at.desc()))
    if shift_id:
        q = q.where(Sale.shift_id == shift_id)
    else:
        start, end = day_bounds(day)
        q = q.where(Sale.sold_at >= start, Sale.sold_at < end)
    if branch_id:
        q = q.where(Sale.branch_id == branch_id)
    if actor.has("cashier") and not shift_id:
        raise Forbidden()
    if not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return list(db.execute(q).tuples())


FLAG_DAYS = 30


def flagged(db: Session, actor: Actor, branch_id: uuid.UUID | None = None,
            days: int = FLAG_DAYS) -> list[tuple[Sale, str, str]]:
    """Offline sales whose price differed from the server's price when they arrived (last 30 days)."""
    actor.require("owner", "manager")
    since = datetime.now(WIB) - timedelta(days=days)
    q = (select(Sale, Branch.code, User.name).join(Branch, Branch.id == Sale.branch_id).join(User, User.id == Sale.cashier_id)
         .where(Sale.price_mismatch.is_(True), Sale.sold_at >= since).order_by(Sale.sold_at.desc()).limit(500))
    if branch_id:
        q = q.where(Sale.branch_id == branch_id)
    if not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return list(db.execute(q).tuples())


def stock_effect(db: Session, sale: Sale) -> list[tuple[StockMovement, str, str]]:
    return list(db.execute(select(StockMovement, Product.name, Product.unit).join(Product, Product.id == StockMovement.product_id)
                           .where(((StockMovement.ref_type == "sale") & (StockMovement.ref_id == sale.id))
                                  | ((StockMovement.ref_type == "return")
                                     & StockMovement.ref_id.in_(select(SaleReturn.id).where(SaleReturn.sale_id == sale.id))))
                           .order_by(StockMovement.id)).tuples())
