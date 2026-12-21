"""Cash shifts: open with opening cash, close with counted cash; expected vs counted per payment method."""
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..actor import Actor, Forbidden, Invalid, NotFound
from ..models import Payment, Sale, SaleReturn, Shift, User
from . import audit
from .catalog import parse_rupiah

METHODS = ("cash", "qris", "transfer", "card")
SELLERS = ("owner", "manager", "cashier")


def current(db: Session, actor: Actor) -> Shift | None:
    """The actor's open shift (in any branch), if any."""
    if actor.is_admin:
        return None
    return db.scalar(select(Shift).where(Shift.user_id == actor.id, Shift.closed_at.is_(None)).order_by(Shift.opened_at.desc()))


def open_shift(db: Session, actor: Actor, data: dict) -> Shift:
    actor.require(*SELLERS)
    actor.require_employee()
    from .billing import require_can_sell

    require_can_sell(db, actor)
    errors: dict[str, str] = {}
    try:
        branch_id = uuid.UUID(str(data.get("branch_id") or ""))
    except ValueError:
        branch_id = None
    if branch_id is None or not actor.can_branch(branch_id):
        errors["branch_id"] = "err.branches"
    cash = parse_rupiah(data.get("opening_cash"), "opening_cash", errors)
    if errors:
        raise Invalid(errors)
    if current(db, actor) is not None:
        raise Invalid({"branch_id": "err.shift_open"})
    s = Shift(company_id=actor.company_id, branch_id=branch_id, user_id=actor.id, opening_cash=cash)
    db.add(s)
    db.flush()
    audit.record(db, actor, "open", "shift", s.id, after={"branch_id": str(branch_id), "opening_cash": cash})
    return s


def get(db: Session, actor: Actor, shift_id: uuid.UUID) -> Shift:
    s = db.get(Shift, shift_id)
    if s is None or not actor.can_branch(s.branch_id):
        raise NotFound()
    if actor.has("cashier") and s.user_id != actor.id:
        raise NotFound()
    if actor.has("staff"):
        raise Forbidden()
    return s


@dataclass
class Summary:
    expected: dict[str, int] = field(default_factory=dict)   # per method, completed sales only
    expected_cash: int = 0                                   # opening cash + cash taken
    sales: int = 0
    voids: int = 0
    total: int = 0
    refunds: int = 0


def summary(db: Session, s: Shift) -> Summary:
    """Payments are counted in the shift they were taken in. Payments of voided sales are not expected
    in the drawer (the money went back to the customer). Two queries."""
    out = Summary(expected={m: 0 for m in METHODS})
    rows = db.execute(select(Payment.method, func.sum(Payment.amount)).join(Sale, Sale.id == Payment.sale_id)
                      .where(Payment.shift_id == s.id, Sale.status == "completed").group_by(Payment.method))
    for method, amount in rows:
        out.expected[method] = int(amount)
    # refunds paid in this shift leave the drawer / the account
    for method, amount in db.execute(select(SaleReturn.method, func.sum(SaleReturn.amount))
                                     .where(SaleReturn.shift_id == s.id).group_by(SaleReturn.method)):
        out.expected[method] -= int(amount)
        out.refunds += int(amount)
    counts = dict(db.execute(select(Sale.status, func.count()).where(Sale.shift_id == s.id).group_by(Sale.status)).all())
    out.sales, out.voids = counts.get("completed", 0), counts.get("void", 0)
    out.total = sum(out.expected.values())
    out.expected_cash = s.opening_cash + out.expected["cash"]
    return out


def close_shift(db: Session, actor: Actor, shift_id: uuid.UUID, data: dict) -> Shift:
    actor.require_employee()
    s = get(db, actor, shift_id)
    if s.user_id != actor.id and not actor.has("owner", "manager"):
        raise Forbidden()
    if s.closed_at is not None:
        raise Invalid({"counted_cash": "err.shift_closed"})
    errors: dict[str, str] = {}
    counted = parse_rupiah(data.get("counted_cash"), "counted_cash", errors)
    note = (data.get("close_note") or "").strip()
    if len(note) > 300:
        errors["close_note"] = "err.too_long"
    if errors:
        raise Invalid(errors)
    sm = summary(db, s)
    s.counted_cash, s.expected_cash, s.close_note = counted, sm.expected_cash, note
    s.closed_at, s.closed_by = func.now(), actor.id
    db.flush()
    audit.record(db, actor, "close", "shift", s.id,
                 after={"expected_cash": sm.expected_cash, "counted_cash": counted, "difference": counted - sm.expected_cash,
                        "by_method": sm.expected, "note": note})
    return s


def visible(db: Session, actor: Actor, limit: int = 50) -> list[tuple[Shift, str]]:
    """Recent shifts with the cashier's name: cashiers see their own, managers their branches. One query."""
    actor.require(*SELLERS)
    q = select(Shift, User.name).join(User, User.id == Shift.user_id).order_by(Shift.opened_at.desc()).limit(limit)
    if actor.has("cashier"):
        q = q.where(Shift.user_id == actor.id)
    elif not actor.all_branches:
        q = q.where(Shift.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    return list(db.execute(q).tuples())
