"""Cash shifts: open with opening cash, close with counted cash; expected vs counted per payment method."""
import uuid
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..actor import Actor, Forbidden, Invalid, NotFound
from ..models import AuditLog, CashMove, Company, Payment, Sale, SaleReturn, Shift, User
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
    cash_in: int = 0                                         # cash put into the drawer without a sale
    cash_out: int = 0                                        # cash taken out (expenses, to the safe)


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
    for kind, amount in db.execute(select(CashMove.kind, func.sum(CashMove.amount)).where(CashMove.shift_id == s.id)
                                   .group_by(CashMove.kind)):
        setattr(out, "cash_" + kind, int(amount))
    out.expected_cash = s.opening_cash + out.expected["cash"] + out.cash_in - out.cash_out
    return out


@dataclass
class CashRow:
    move: CashMove
    by: str


def cash_moves(db: Session, shift_id: uuid.UUID) -> list[CashRow]:
    return [CashRow(m, n) for m, n in db.execute(select(CashMove, User.name).join(User, User.id == CashMove.created_by)
                                                  .where(CashMove.shift_id == shift_id).order_by(CashMove.created_at))]


def can_move_cash(actor: Actor, s: Shift) -> bool:
    return (s.closed_at is None and not actor.is_admin
            and (s.user_id == actor.id or actor.has("owner", "manager")))


def add_cash_move(db: Session, actor: Actor, shift_id: uuid.UUID, data: dict) -> CashMove:
    """Cash in / out of an open shift's drawer. The shift's cashier, or an owner/manager of that branch.
    A cash out above the company's limit needs an owner or manager; never more than the drawer holds."""
    actor.require(*SELLERS)
    actor.require_employee()
    s = db.scalar(select(Shift).where(Shift.id == shift_id).with_for_update())
    if s is None or not actor.can_branch(s.branch_id) or (actor.has("cashier") and s.user_id != actor.id):
        raise NotFound()
    if s.closed_at is not None:
        raise Invalid({"amount": "err.shift_closed"})
    if not can_move_cash(actor, s):
        raise Forbidden()
    errors: dict[str, str] = {}
    kind = data.get("kind")
    if kind not in ("in", "out"):
        errors["kind"] = "err.cash_kind"
    amount = parse_rupiah(data.get("amount"), "amount", errors)
    if "amount" not in errors and not amount:
        errors["amount"] = "err.cash_amount"
    reason = " ".join(str(data.get("reason") or "").split())
    if not 3 <= len(reason) <= 300:
        errors["reason"] = "err.reason"
    if not errors and kind == "out":
        limit = db.get(Company, s.company_id).cash_out_limit
        if amount > limit and not actor.has("owner", "manager"):
            errors["amount"] = "err.cash_out_limit"
        elif amount > summary(db, s).expected_cash:
            errors["amount"] = "err.cash_out_drawer"
    if errors:
        raise Invalid(errors)
    m = CashMove(company_id=s.company_id, shift_id=s.id, kind=kind, amount=amount, reason=reason, created_by=actor.id)
    db.add(m)
    db.flush()
    audit.record(db, actor, "cash_" + kind, "shift", s.id, after={"amount": amount, "reason": reason})
    return m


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


# ── Cash drawer opened by hand (no sale) ──────────────────────────────────
MAX_DRAWER_LOG = 20


@dataclass
class DrawerRow:
    at: datetime
    by: str
    offline: bool


def log_drawer(db: Session, actor: Actor, shift_id: uuid.UUID, times: list) -> int:
    """Record "drawer opened without a sale" on the cashier's own shift (or by an owner/manager of that branch).
    `times` are when it opened on the tablet (ISO); opens made offline arrive later in one batch."""
    s = get(db, actor, shift_id)
    if s.user_id != actor.id and not actor.has("owner", "manager"):
        raise Forbidden()
    if not isinstance(times, list) or not times:
        times = [None]
    now = datetime.now(timezone.utc)
    n = 0
    for v in times[:MAX_DRAWER_LOG]:
        try:
            at = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            if not (now - timedelta(days=2) <= at <= now + timedelta(minutes=5)):
                raise ValueError
        except ValueError:
            at = now
        audit.record(db, actor, "drawer_open", "shift", s.id,
                     after={"opened_at": at.isoformat(), "late": (now - at) > timedelta(minutes=2)})
        n += 1
    return n


def drawer_opens(db: Session, shift_id: uuid.UUID) -> list[DrawerRow]:
    rows = db.execute(select(AuditLog.after, AuditLog.at, AuditLog.actor_name)
                      .where(AuditLog.action == "drawer_open", AuditLog.entity == "shift", AuditLog.entity_id == str(shift_id))
                      .order_by(AuditLog.id)).all()
    out = []
    for after, logged, who in rows:
        try:
            at = datetime.fromisoformat((after or {})["opened_at"])
        except (KeyError, ValueError, TypeError):
            at = logged
        out.append(DrawerRow(at, who, bool((after or {}).get("late"))))
    return out
