"""Stock documents: receive, transfer, waste and count. Posting a document writes ledger movements.

Documents can't be edited or deleted (the app login can only insert). A mistake is corrected with a new document.
Owners and managers only; managers for their own branches (a transfer needs the source branch).
"""
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..models import Branch, Product, StockBalance, StockDocument, StockDocumentLine, StockMovement, User
from . import audit, stock
from .catalog import parse_rupiah

KINDS = ("receive", "transfer", "waste", "count")
MANAGERS = ("owner", "manager")
MAX_LINES = 300
MAX_QTY = Decimal("10000000")


def _uuid(v) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        return None


def _list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _qty(v, allow_zero: bool = False) -> Decimal | None:
    s = str(v or "").strip().replace(",", ".")
    if not s:
        return None
    try:
        q = Decimal(s)
    except InvalidOperation:
        raise ValueError from None
    if q.as_tuple().exponent < -3 or q > MAX_QTY or q < 0 or (q == 0 and not allow_zero):
        raise ValueError
    return q


def tracked_products(db: Session) -> list[Product]:
    return list(db.scalars(select(Product).where(Product.tracks_stock).order_by(Product.name)))


def create(db: Session, actor: Actor, kind: str, data: dict) -> StockDocument:
    actor.require(*MANAGERS)
    actor.require_employee()
    if kind not in KINDS:
        raise NotFound()
    errors: dict[str, str] = {}
    branch_id = _uuid(data.get("branch_id"))
    branch = db.get(Branch, branch_id) if branch_id else None
    if branch is None or not actor.can_branch(branch.id):
        errors["branch_id"] = "err.branches"
    to_branch = None
    if kind == "transfer":
        to_id = _uuid(data.get("to_branch_id"))
        to_branch = db.get(Branch, to_id) if to_id else None
        if to_branch is None or not to_branch.active:
            errors["to_branch_id"] = "err.branches"
        elif branch is not None and to_branch.id == branch.id:
            errors["to_branch_id"] = "err.same_branch"
    supplier = (data.get("supplier") or "").strip()
    if len(supplier) > 80:
        errors["supplier"] = "err.too_long"
    reason = (data.get("reason") or "").strip()
    if kind == "waste" and not 3 <= len(reason) <= 200:
        errors["reason"] = "err.waste_reason"
    note = (data.get("note") or "").strip()
    if len(note) > 300:
        errors["note"] = "err.too_long"

    tracked = {p.id: p for p in tracked_products(db)}
    pids = _list(data.get("product_ids"))
    qtys = _list(data.get("counted") if kind == "count" else data.get("quantities"))
    costs = _list(data.get("unit_costs"))
    lines: list[StockDocumentLine] = []
    seen: set[uuid.UUID] = set()
    current = stock.balances(db, branch.id) if branch is not None and kind == "count" else {}
    for i, raw_pid in enumerate(pids):
        raw_q = qtys[i] if i < len(qtys) else ""
        if not str(raw_pid or "").strip() and not str(raw_q or "").strip():
            continue  # empty row
        pid = _uuid(raw_pid)
        if pid not in tracked:
            errors["lines"] = "err.stock_product"
            continue
        if pid in seen:
            errors["lines"] = "err.recipe_duplicate"
            continue
        try:
            q = _qty(raw_q, allow_zero=(kind == "count"))
        except ValueError:
            errors["lines"] = "err.qty"
            continue
        if q is None:
            if kind == "count":
                continue  # not counted: left as it is
            errors["lines"] = "err.qty"
            continue
        seen.add(pid)
        ln = StockDocumentLine(company_id=actor.company_id, line_no=len(lines) + 1, product_id=pid)
        if kind == "count":
            ln.counted_qty, ln.system_qty = q, current.get(pid, Decimal("0"))
        else:
            ln.quantity = q
            if kind == "receive" and i < len(costs) and str(costs[i] or "").strip():
                ln.unit_cost = parse_rupiah(costs[i], "lines", errors, required=False)
        lines.append(ln)
    if not lines and "lines" not in errors:
        errors["lines"] = "err.doc_empty"
    if len(lines) > MAX_LINES:
        errors["lines"] = "err.cart_too_big"
    if errors:
        raise Invalid(errors)
    po = None
    if kind == "receive" and str(data.get("purchase_order_id") or "").strip():
        from . import purchasing  # goods arriving against a purchase order

        po = purchasing.check_receivable(db, actor, data["purchase_order_id"], branch.id, [ln.product_id for ln in lines])
        supplier = supplier or po.supplier

    number = db.scalar(text("select next_doc_number(:k, :b, now())"), {"k": kind, "b": branch.id})
    doc = StockDocument(company_id=actor.company_id, kind=kind, number=number, branch_id=branch.id,
                        to_branch_id=to_branch.id if to_branch else None, supplier=supplier if kind == "receive" else "",
                        reason=reason if kind == "waste" else "", note=note, created_by=actor.id,
                        purchase_order_id=po.id if po else None)
    db.add(doc)
    db.flush()
    for ln in lines:
        ln.document_id = doc.id
    db.add_all(lines)
    db.flush()

    if po is not None:
        purchasing.after_receive(db, actor, po)
    if kind == "receive":
        stock.post(db, actor, doc.company_id, branch.id, {ln.product_id: ln.quantity for ln in lines}, "receive", "stock_document", doc.id)
    elif kind == "waste":
        stock.post(db, actor, doc.company_id, branch.id, {ln.product_id: -ln.quantity for ln in lines}, "waste", "stock_document", doc.id, reason)
    elif kind == "transfer":
        stock.post(db, actor, doc.company_id, branch.id, {ln.product_id: -ln.quantity for ln in lines}, "transfer_out", "stock_document", doc.id)
        stock.post(db, actor, doc.company_id, to_branch.id, {ln.product_id: ln.quantity for ln in lines}, "transfer_in", "stock_document", doc.id)
    else:
        stock.post(db, actor, doc.company_id, branch.id, {ln.product_id: ln.difference for ln in lines}, "adjust", "stock_document", doc.id, "opname")

    audit.record(db, actor, "create", "stock_document", doc.id, after={
        "number": number, "kind": kind, "branch": branch.code, "to_branch": to_branch.code if to_branch else None,
        "supplier": doc.supplier, "reason": doc.reason, "note": note, "purchase_order": po.number if po else None,
        "lines": [{"product": tracked[ln.product_id].name,
                   **({"system": str(ln.system_qty), "counted": str(ln.counted_qty)} if kind == "count"
                      else {"qty": str(ln.quantity)})} for ln in lines]})
    db.refresh(doc)
    return doc


def get(db: Session, actor: Actor, doc_id: uuid.UUID) -> StockDocument:
    actor.require(*MANAGERS)
    d = db.get(StockDocument, doc_id)
    if d is None or not (actor.can_branch(d.branch_id) or actor.can_branch(d.to_branch_id)):
        raise NotFound()
    return d


def browse(db: Session, actor: Actor, kind: str | None = None, limit: int = 100) -> list[tuple[StockDocument, str]]:
    """Recent documents in the actor's branches (either side of a transfer), with the creator's name. One query + lines."""
    actor.require(*MANAGERS)
    q = (select(StockDocument, User.name).join(User, User.id == StockDocument.created_by)
         .order_by(StockDocument.created_at.desc()).limit(limit))
    if kind in KINDS:
        q = q.where(StockDocument.kind == kind)
    if not actor.all_branches:
        mine = actor.branch_ids or {uuid.UUID(int=0)}
        q = q.where(StockDocument.branch_id.in_(mine) | StockDocument.to_branch_id.in_(mine))
    return list(db.execute(q).tuples())


# ── On hand and movements ─────────────────────────────────────────────────
@dataclass
class OnHand:
    product: Product
    quantity: Decimal
    low: bool


def on_hand(db: Session, actor: Actor, branch_id: uuid.UUID, q: str = "") -> list[OnHand]:
    """Every stock-tracked product with its balance in a branch. One query."""
    actor.require(*MANAGERS)
    actor.require_branch(branch_id)
    stmt = (select(Product, func.coalesce(StockBalance.quantity, 0))
            .outerjoin(StockBalance, (StockBalance.product_id == Product.id) & (StockBalance.branch_id == branch_id))
            .where(Product.tracks_stock).order_by(Product.name))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Product.name.ilike(like) | Product.sku.ilike(like))
    return [OnHand(p, Decimal(qty), p.active and Decimal(qty) <= p.min_stock) for p, qty in db.execute(stmt)]


def low_everywhere(db: Session, actor: Actor, limit: int = 20) -> list[tuple[Product, Branch, Decimal]]:
    """Low stock across the actor's active branches, for the dashboard. One query."""
    bal = (select(StockBalance.branch_id, StockBalance.product_id, StockBalance.quantity)).subquery()
    stmt = (select(Product, Branch, func.coalesce(bal.c.quantity, 0))
            .select_from(Product).join(Branch, Branch.active.is_(True))
            .outerjoin(bal, (bal.c.product_id == Product.id) & (bal.c.branch_id == Branch.id))
            .where(Product.tracks_stock, Product.active, func.coalesce(bal.c.quantity, 0) <= Product.min_stock)
            .order_by(Branch.name, Product.name).limit(limit))
    if not actor.all_branches:
        stmt = stmt.where(Branch.id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return [(p, b, Decimal(q)) for p, b, q in db.execute(stmt)]


class Move(NamedTuple):
    created_at: datetime
    kind: str
    quantity: Decimal
    note: str | None
    ref_type: str | None
    ref_id: uuid.UUID | None


@dataclass
class MoveRow:
    move: Move
    product: str
    unit: str
    who: str | None
    ref_label: str
    ref_url: str


def movements(db: Session, actor: Actor, branch_id: uuid.UUID, product_id: uuid.UUID | None = None,
              limit: int = 200) -> list[MoveRow]:
    """Ledger history for a branch (optionally one product), newest first. Three queries."""
    actor.require(*MANAGERS)
    actor.require_branch(branch_id)
    # Only the fields the page and the Excel file show (a light row, not a full object: 50,000 rows for Excel).
    stmt = (select(StockMovement.created_at, StockMovement.kind, StockMovement.quantity, StockMovement.note,
                   StockMovement.ref_type, StockMovement.ref_id, Product.name, Product.unit, User.name)
            .join(Product, Product.id == StockMovement.product_id)
            .outerjoin(User, User.id == StockMovement.created_by)
            .where(StockMovement.branch_id == branch_id).order_by(StockMovement.id.desc()).limit(limit))
    if product_id:
        stmt = stmt.where(StockMovement.product_id == product_id)
    rows = [(Move(*r[:6]), *r[6:]) for r in db.execute(stmt)]
    from ..models import Sale  # local: avoid a cycle at import time

    sale_ids = {m.ref_id for m, *_ in rows if m.ref_type == "sale"}
    doc_ids = {m.ref_id for m, *_ in rows if m.ref_type == "stock_document"}
    sales = dict(db.execute(select(Sale.id, Sale.receipt_no).where(Sale.id.in_(sale_ids))).all()) if sale_ids else {}
    docs = dict(db.execute(select(StockDocument.id, StockDocument.number).where(StockDocument.id.in_(doc_ids))).all()) if doc_ids else {}
    out = []
    for m, pname, unit, who in rows:
        if m.ref_type == "sale":
            label, url = sales.get(m.ref_id, ""), f"/sales/{m.ref_id}"
        elif m.ref_type == "stock_document":
            label, url = docs.get(m.ref_id, ""), f"/stock/docs/{m.ref_id}"
        else:
            label, url = "", ""
        out.append(MoveRow(m, pname, unit, who, label, url))
    return out
