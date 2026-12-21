"""Purchase orders to suppliers (owners and managers; managers for their own branches).

draft → sent → partial → received, or closed (the rest won't come) / cancelled (nothing received).
Only a draft can be edited. Stock goes up only when goods arrive: a 'receive' stock document that points to the order
(stockdocs.create with purchase_order_id); the order's status follows from what has been received so far.
"""
import urllib.parse
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..clock import today_wib
from ..models import (Branch, Product, PurchaseOrder, PurchaseOrderLine, StockBalance, StockDocument,
                      StockDocumentLine)
from . import audit, optical
from .catalog import parse_rupiah
from .optical import clean_phone
from .stockdocs import MANAGERS, MAX_LINES, MAX_QTY, tracked_products

OPEN = ("sent", "partial")
STATUSES = ("draft", "sent", "partial", "received", "closed", "cancelled")


def _list(v) -> list:
    return [] if v is None else (v if isinstance(v, list) else [v])


def get(db: Session, actor: Actor, po_id) -> PurchaseOrder:
    actor.require(*MANAGERS)
    try:
        po = db.get(PurchaseOrder, uuid.UUID(str(po_id)))
    except ValueError:
        po = None
    if po is None or not actor.can_branch(po.branch_id):
        raise NotFound()
    return po


def _clean(db: Session, actor: Actor, data: dict) -> tuple[dict, list[PurchaseOrderLine]]:
    errors: dict[str, str] = {}
    try:
        branch = db.get(Branch, uuid.UUID(str(data.get("branch_id") or "")))
    except ValueError:
        branch = None
    if branch is None or not branch.active or not actor.can_branch(branch.id):
        errors["branch_id"] = "err.branches"
    supplier = " ".join(str(data.get("supplier") or "").split())
    if not 2 <= len(supplier) <= 80:
        errors["supplier"] = "err.supplier"
    phone = str(data.get("supplier_phone") or "").strip()
    if phone:
        phone = clean_phone(phone)
        if not 8 <= len(phone.lstrip("+")) <= 15:
            errors["supplier_phone"] = "err.phone"
    expected = None
    if str(data.get("expected_on") or "").strip():
        try:
            expected = date.fromisoformat(str(data["expected_on"]).strip())
        except ValueError:
            errors["expected_on"] = "err.date"
    note = str(data.get("note") or "").strip()
    if len(note) > 300:
        errors["note"] = "err.too_long"

    tracked = {p.id: p for p in tracked_products(db)}
    pids, qtys, costs = _list(data.get("product_ids")), _list(data.get("quantities")), _list(data.get("unit_costs"))
    lines: list[PurchaseOrderLine] = []
    seen = set()
    for i, raw in enumerate(pids):
        raw_q = qtys[i] if i < len(qtys) else ""
        if not str(raw or "").strip() and not str(raw_q or "").strip():
            continue
        try:
            pid = uuid.UUID(str(raw))
        except ValueError:
            pid = None
        if pid not in tracked or not tracked[pid].active:
            errors["lines"] = "err.stock_product"
            continue
        if pid in seen:
            errors["lines"] = "err.recipe_duplicate"
            continue
        try:
            q = Decimal(str(raw_q).strip().replace(",", "."))
            if not (0 < q <= MAX_QTY) or q.as_tuple().exponent < -3:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            errors["lines"] = "err.qty"
            continue
        cost = None
        if i < len(costs) and str(costs[i] or "").strip():
            cost = parse_rupiah(costs[i], "lines", errors, required=False)
        seen.add(pid)
        lines.append(PurchaseOrderLine(company_id=actor.company_id, line_no=len(lines) + 1, product_id=pid,
                                       quantity=q, unit_cost=cost))
    if not lines and "lines" not in errors:
        errors["lines"] = "err.doc_empty"
    if len(lines) > MAX_LINES:
        errors["lines"] = "err.cart_too_big"
    if errors:
        raise Invalid(errors)
    return {"branch": branch, "supplier": supplier, "supplier_phone": phone, "expected_on": expected, "note": note}, lines


def _summary(po: PurchaseOrder, names: dict) -> dict:
    return {"number": po.number, "supplier": po.supplier, "status": po.status,
            "expected_on": po.expected_on.isoformat() if po.expected_on else None,
            "lines": [{"product": names.get(ln.product_id, ""), "qty": str(ln.quantity), "unit_cost": ln.unit_cost}
                      for ln in po.lines]}


def create(db: Session, actor: Actor, data: dict) -> PurchaseOrder:
    actor.require(*MANAGERS)
    actor.require_employee()
    head, lines = _clean(db, actor, data)
    number = db.scalar(text("select next_po_number(:b, now())"), {"b": head["branch"].id})
    po = PurchaseOrder(company_id=actor.company_id, number=number, branch_id=head["branch"].id, supplier=head["supplier"],
                       supplier_phone=head["supplier_phone"], expected_on=head["expected_on"], note=head["note"],
                       created_by=actor.id)
    db.add(po)
    db.flush()
    for ln in lines:
        ln.order_id = po.id
    db.add_all(lines)
    db.flush()
    db.refresh(po)
    audit.record(db, actor, "create", "purchase_order", po.id, after=_summary(po, _names(db, po)))
    return po


def update(db: Session, actor: Actor, po_id, data: dict) -> PurchaseOrder:
    """Drafts only: replaces the header and every line. The branch stays."""
    po = get(db, actor, po_id)
    actor.require_employee()
    if po.status != "draft":
        raise Invalid({"lines": "err.po_not_draft"})
    head, lines = _clean(db, actor, {**data, "branch_id": str(po.branch_id)})
    before = _summary(po, _names(db, po))
    po.supplier, po.supplier_phone, po.expected_on, po.note = (head["supplier"], head["supplier_phone"],
                                                               head["expected_on"], head["note"])
    db.query(PurchaseOrderLine).filter(PurchaseOrderLine.order_id == po.id).delete(synchronize_session=False)
    db.flush()
    for ln in lines:
        ln.order_id = po.id
    db.add_all(lines)
    db.flush()
    db.refresh(po)
    audit.record(db, actor, "update", "purchase_order", po.id, before=before, after=_summary(po, _names(db, po)))
    return po


def set_status(db: Session, actor: Actor, po_id, action: str) -> PurchaseOrder:
    """send (draft → sent), cancel (draft/sent with nothing received), close (partial: the rest won't come)."""
    po = db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == get(db, actor, po_id).id).with_for_update())
    actor.require_employee()
    got = received(db, po.id)
    allowed = {"send": ("draft",), "cancel": ("draft", "sent"), "close": ("sent", "partial")}
    if action not in allowed or po.status not in allowed[action] or (action == "cancel" and got):
        raise Invalid({"status": "err.po_status"})
    before = po.status
    po.status = {"send": "sent", "cancel": "cancelled", "close": "closed"}[action]
    if action == "send":
        po.sent_at = func.now()
    else:
        po.closed_at = func.now()
    db.flush()
    audit.record(db, actor, action, "purchase_order", po.id, before={"status": before}, after={"status": po.status})
    db.refresh(po)
    return po


def received(db: Session, po_id: uuid.UUID) -> dict[uuid.UUID, Decimal]:
    """Product → quantity received so far against this order. One query."""
    return {pid: Decimal(q) for pid, q in db.execute(
        select(StockDocumentLine.product_id, func.sum(StockDocumentLine.quantity))
        .join(StockDocument, StockDocument.id == StockDocumentLine.document_id)
        .where(StockDocument.purchase_order_id == po_id).group_by(StockDocumentLine.product_id))}


def after_receive(db: Session, actor: Actor, po: PurchaseOrder) -> None:
    """Called by stockdocs.create after goods arrive against an order: partial or received."""
    got = received(db, po.id)
    done = all(got.get(ln.product_id, 0) >= ln.quantity for ln in po.lines)
    before, po.status = po.status, ("received" if done else "partial")
    if done:
        po.closed_at = func.now()
    db.flush()
    if before != po.status:
        audit.record(db, actor, "receive", "purchase_order", po.id, before={"status": before}, after={"status": po.status})


def check_receivable(db: Session, actor: Actor, po_id, branch_id: uuid.UUID, product_ids) -> PurchaseOrder:
    po = db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == get(db, actor, po_id).id).with_for_update())
    if po.status not in OPEN:
        raise Invalid({"lines": "err.po_not_open"})
    if po.branch_id != branch_id:
        raise Invalid({"branch_id": "err.po_branch"})
    ordered = {ln.product_id for ln in po.lines}
    if any(pid not in ordered for pid in product_ids):
        raise Invalid({"lines": "err.po_product"})
    return po


@dataclass
class Line:
    line: PurchaseOrderLine
    product: Product
    received: Decimal

    @property
    def left(self) -> Decimal:
        return max(self.line.quantity - self.received, Decimal(0))

    @property
    def amount(self) -> int:
        return int((self.line.quantity * (self.line.unit_cost or 0)).quantize(Decimal(1)))


def _names(db: Session, po: PurchaseOrder) -> dict:
    return dict(db.execute(select(Product.id, Product.name).where(Product.id.in_([ln.product_id for ln in po.lines]))).all())


def view(db: Session, po: PurchaseOrder) -> list[Line]:
    got = received(db, po.id)
    prods = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_([ln.product_id for ln in po.lines])))}
    return [Line(ln, prods[ln.product_id], got.get(ln.product_id, Decimal(0))) for ln in po.lines]


def receipts(db: Session, po_id: uuid.UUID) -> list[StockDocument]:
    return list(db.scalars(select(StockDocument).where(StockDocument.purchase_order_id == po_id)
                           .order_by(StockDocument.created_at)))


def is_late(po: PurchaseOrder, today: date | None = None) -> bool:
    return po.status in OPEN and po.expected_on is not None and po.expected_on < (today or today_wib())


@dataclass
class Row:
    po: PurchaseOrder
    branch: str
    total: int
    late: bool


def browse(db: Session, actor: Actor, show: str = "open", limit: int = 200) -> list[Row]:
    actor.require(*MANAGERS)
    q = select(PurchaseOrder, Branch.name).join(Branch, Branch.id == PurchaseOrder.branch_id)
    if show == "open":
        q = q.where(PurchaseOrder.status.in_(("draft",) + OPEN))
    if not actor.all_branches:
        q = q.where(PurchaseOrder.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    rows = list(db.execute(q.order_by(PurchaseOrder.created_at.desc()).limit(limit)))
    today = today_wib()
    return [Row(po, b, sum(int((ln.quantity * (ln.unit_cost or 0)).quantize(Decimal(1))) for ln in po.lines),
                is_late(po, today)) for po, b in rows]


def counts(db: Session, actor: Actor) -> dict[str, int]:
    """Open and late orders, for the list header and the dashboard."""
    rows = browse(db, actor, "open")
    return {"open": sum(1 for r in rows if r.po.status in OPEN), "late": sum(1 for r in rows if r.late),
            "draft": sum(1 for r in rows if r.po.status == "draft")}


def suggestions(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[dict]:
    """Products at or below their minimum in a branch: order up to twice the minimum, whole units,
    at the last buying price. For the new-order form."""
    actor.require(*MANAGERS)
    actor.require_branch(branch_id)
    rows = db.execute(select(Product, func.coalesce(StockBalance.quantity, 0))
                      .outerjoin(StockBalance, (StockBalance.product_id == Product.id) & (StockBalance.branch_id == branch_id))
                      .where(Product.tracks_stock, Product.active, Product.min_stock > 0,
                             func.coalesce(StockBalance.quantity, 0) <= Product.min_stock)
                      .order_by(Product.name).limit(MAX_LINES))
    rows = list(rows)
    last = last_costs(db, [p.id for p, _ in rows])
    out = []
    for p, on_hand in rows:
        want = (p.min_stock * 2 - Decimal(on_hand)).quantize(Decimal(1), rounding=ROUND_CEILING)
        if want > 0:
            out.append({"product_id": str(p.id), "quantity": str(want), "unit_cost": str(last.get(p.id) or "")})
    return out


def last_costs(db: Session, product_ids) -> dict[uuid.UUID, int]:
    """Latest buying price per product from goods received. One query."""
    if not product_ids:
        return {}
    q = (select(StockDocumentLine.product_id, StockDocumentLine.unit_cost)
         .join(StockDocument, StockDocument.id == StockDocumentLine.document_id)
         .where(StockDocument.kind == "receive", StockDocumentLine.unit_cost.is_not(None),
                StockDocumentLine.product_id.in_(product_ids))
         .order_by(StockDocumentLine.product_id, StockDocument.created_at.desc())
         .distinct(StockDocumentLine.product_id))
    return {pid: int(c) for pid, c in db.execute(q)}


def message(company: str, branch: Branch, po: PurchaseOrder, lines: list[Line]) -> str:
    """The order as a WhatsApp text, in Indonesian."""
    out = [f"*Purchase Order {po.number}*", f"Dari: {company} – {branch.name}"]
    if branch.address:
        out.append(f"Kirim ke: {branch.address}")
    if po.expected_on:
        out.append(f"Tanggal kirim: {po.expected_on.strftime('%d-%m-%Y')}")
    out.append("")
    for i, x in enumerate(lines, 1):
        qty = format(x.line.quantity.normalize(), "f")
        out.append(f"{i}. {x.product.name} – {qty} {x.product.unit}")
    if po.note:
        out += ["", f"Catatan: {po.note}"]
    out += ["", "Mohon konfirmasi. Terima kasih."]
    return "\n".join(out)


def wa_url(company: str, branch: Branch, po: PurchaseOrder, lines: list[Line]) -> str | None:
    if not po.supplier_phone:
        return None
    return f"https://wa.me/{optical.wa_number(po.supplier_phone)}?text={urllib.parse.quote(message(company, branch, po, lines))}"
