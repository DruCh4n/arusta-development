"""Returns and refunds: part or all of a completed sale, given back with a reason (owners and managers).

- Up to RETURN_DAYS after the sale; never more than was sold; glasses orders use cancel / remake instead.
- The refund for an item is its share of what the customer actually paid (order discount and tax included);
  the last return of a sale refunds exactly what is left, so rounding never drifts.
- Returned goods go back on the shelf unless "back to stock" is unticked (damaged goods).
- A cash refund comes out of the refunding person's open shift at the sale's branch, so the drawer count still
  matches. Reports and commission go down on the day of the return; earlier days do not change.
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid
from ..clock import now_wib
from ..models import OpticalOrder, Sale, SaleLine, SaleReturn, SaleReturnLine, User
from . import audit, pos, shifts, stock

MANAGE = ("owner", "manager")
RETURN_DAYS = 30


def _round(d: Decimal) -> int:
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass
class LineLeft:
    line: SaleLine
    returned: Decimal
    left: Decimal


def returned_by_line(db: Session, sale_id: uuid.UUID) -> dict[uuid.UUID, tuple[Decimal, int, int]]:
    """sale line → (quantity, amount, commission) already returned. One query."""
    return {lid: (Decimal(q), int(a), int(c)) for lid, q, a, c in db.execute(
        select(SaleReturnLine.sale_line_id, func.sum(SaleReturnLine.quantity), func.sum(SaleReturnLine.amount),
               func.sum(SaleReturnLine.commission))
        .join(SaleReturn, SaleReturn.id == SaleReturnLine.return_id)
        .where(SaleReturn.sale_id == sale_id).group_by(SaleReturnLine.sale_line_id))}


def lines_left(db: Session, s: Sale) -> list[LineLeft]:
    done = returned_by_line(db, s.id)
    return [LineLeft(ln, done.get(ln.id, (Decimal(0), 0, 0))[0], ln.quantity - done.get(ln.id, (Decimal(0), 0, 0))[0])
            for ln in s.lines]


def refunded(db: Session, sale_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SaleReturn.amount), 0)).where(SaleReturn.sale_id == sale_id)))


def blocker(db: Session, s: Sale) -> str | None:
    """Why this sale cannot be returned now (an i18n key), or None."""
    if s.status != "completed":
        return "err.return_void"
    if db.scalar(select(func.count()).select_from(OpticalOrder).where(OpticalOrder.sale_id == s.id)):
        return "err.return_optical"
    if s.balance > 0:
        return "err.return_unpaid"
    if now_wib() - s.sold_at > timedelta(days=RETURN_DAYS):
        return "err.return_too_old"
    if all(x.left <= 0 for x in lines_left(db, s)):
        return "err.return_all_done"
    return None


def _qty(raw) -> Decimal:
    v = Decimal(str(raw or "0").strip().replace(",", ".") or "0")
    if not v.is_finite() or v < 0 or v != v.quantize(Decimal("0.001")):
        raise InvalidOperation
    return v


def create_return(db: Session, actor: Actor, sale_id, data: dict) -> SaleReturn:
    """data: {id (optional, from the form), reason, method, reference, restock (bool), quantities {sale_line_id: qty}}."""
    actor.require(*MANAGE)
    actor.require_employee()
    s = pos.get_sale(db, actor, uuid.UUID(str(sale_id)))
    if data.get("id"):
        try:
            existing = db.get(SaleReturn, uuid.UUID(str(data["id"])))
        except ValueError:
            existing = None
        if existing is not None and existing.sale_id == s.id:
            return existing
    why = blocker(db, s)
    if why:
        raise Invalid({"lines": why})
    errors: dict[str, str] = {}
    reason = " ".join(str(data.get("reason") or "").split())
    if not 3 <= len(reason) <= 300:
        errors["reason"] = "err.reason"
    method = str(data.get("method") or "")
    if method not in pos.METHODS:
        errors["method"] = "err.pay_method"
    reference = str(data.get("reference") or "").strip()
    if len(reference) > 60:
        errors["reference"] = "err.too_long"
    left = {str(x.line.id): x for x in lines_left(db, s)}
    want: list[tuple[LineLeft, Decimal]] = []
    for lid, raw in (data.get("quantities") or {}).items():
        x = left.get(str(lid))
        try:
            q = _qty(raw)
        except InvalidOperation:
            errors["lines"] = "err.qty"
            continue
        if x is None:
            errors["lines"] = "err.product"
        elif q > x.left:
            errors["lines"] = "err.return_too_many"
        elif q > 0:
            want.append((x, q))
    if not want and "lines" not in errors:
        errors["lines"] = "err.return_nothing"
    shift = shifts.current(db, actor)
    if shift is not None and shift.branch_id != s.branch_id:
        shift = None
    if method == "cash" and shift is None:
        errors["method"] = "err.return_shift"
    if errors:
        raise Invalid(errors)

    done = returned_by_line(db, s.id)
    out_lines, amount, commission = [], 0, 0
    for x, q in want:
        ln = x.line
        whole = q == x.left  # the rest of this line: take exactly what is left, so rounding never drifts
        part = Decimal(ln.total) * q / ln.quantity
        share = _round(Decimal(s.total) * part / Decimal(s.subtotal)) if s.subtotal else 0
        com = (ln.commission - done.get(ln.id, (0, 0, 0))[2]) if whole else _round(Decimal(ln.commission) * q / ln.quantity)
        out_lines.append([ln, q, share, max(com, 0)])
    all_back = all(x.left == next((q for y, q in want if y.line.id == x.line.id), Decimal(0)) for x in left.values())
    already = refunded(db, s.id)
    if all_back:  # the last return of this sale refunds exactly what is left
        diff = (s.total - already) - sum(r[2] for r in out_lines)
        out_lines[-1][2] += diff
    amount = sum(r[2] for r in out_lines)
    amount = max(0, min(amount, s.total - already))
    commission = sum(r[3] for r in out_lines)

    r = SaleReturn(company_id=s.company_id, sale_id=s.id, branch_id=s.branch_id, shift_id=shift.id if shift else None,
                   reason=reason, method=method, reference=reference, amount=amount, commission=commission,
                   restock=bool(data.get("restock")), created_by=actor.id)
    if data.get("id"):
        try:
            r.id = uuid.UUID(str(data["id"]))
        except ValueError:
            pass
    db.add(r)
    db.flush()
    for ln, q, share, com in out_lines:
        db.add(SaleReturnLine(company_id=s.company_id, return_id=r.id, sale_line_id=ln.id, product_id=ln.product_id,
                              name=ln.name, quantity=q, amount=max(share, 0), commission=com))
    if r.restock:
        back = stock.usage(db, [(ln.product_id, q) for ln, q, _, _ in out_lines])
        stock.post(db, actor, s.company_id, s.branch_id, back, "return", "return", r.id, reason)
    db.flush()
    audit.record(db, actor, "return", "sale", s.id,
                 after={"receipt_no": s.receipt_no, "amount": amount, "method": method, "restock": r.restock,
                        "reason": reason, "items": [f"{ln.name} ×{q.normalize()}" for ln, q, _, _ in out_lines]})
    db.refresh(r)
    return r


@dataclass
class ReturnRow:
    ret: SaleReturn
    lines: list[SaleReturnLine]
    by: str


def sale_returns(db: Session, sale_id: uuid.UUID) -> list[ReturnRow]:
    rows = list(db.execute(select(SaleReturn, User.name).join(User, User.id == SaleReturn.created_by)
                           .where(SaleReturn.sale_id == sale_id).order_by(SaleReturn.created_at)).tuples())
    lines: dict[uuid.UUID, list[SaleReturnLine]] = defaultdict(list)
    if rows:
        for ln in db.scalars(select(SaleReturnLine).where(SaleReturnLine.return_id.in_([r.id for r, _ in rows]))):
            lines[ln.return_id].append(ln)
    return [ReturnRow(r, lines.get(r.id, []), by) for r, by in rows]


def in_period(t0: datetime, t1: datetime):
    """Condition for returns made in [t0, t1)."""
    return (SaleReturn.created_at >= t0) & (SaleReturn.created_at < t1)
