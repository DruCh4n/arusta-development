"""Subscription state, plan limits, and invoices (no payment gateway).

A company is: exempt (never billed) · trial (14 days from sign-up) · active (paid) · grace (paid period ended,
14 more days of normal use with a red warning) · expired (no online sales, no new shifts; the owner can still
log in, see everything and pay). A trial that ends goes straight to expired: grace is for paying customers.

Billing columns and invoice status can only be moved forward by the platform-admin database functions;
the owner can make an invoice, say "I have paid" (claim) or cancel an unpaid one.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..actor import Actor, Forbidden, Invalid, NotFound
from ..clock import now_wib
from ..models import Branch, Company, Invoice, Plan, PlatformSettings, User
from . import audit

GRACE = timedelta(days=14)
WARN = timedelta(days=7)          # warn this long before the trial / paid period ends
MONTHS = (1, 3, 12)
FACTOR = {1: 1, 3: 3, 12: 10}     # 12 months cost 10 (must match app.invoice_factor in the database)
TRIAL_PLAN = "pro"


@dataclass
class Sub:
    state: str                     # exempt / trial / active / grace / expired
    ends_at: datetime | None       # end of trial or of the paid period
    blocked_at: datetime | None    # when selling stops (None = never)
    plan_code: str

    @property
    def days_left(self) -> int | None:
        """Whole days until selling stops (rounded up)."""
        if self.blocked_at is None:
            return None
        secs = (self.blocked_at - now_wib()).total_seconds()
        return max(0, -(-int(secs) // 86400))

    @property
    def can_sell(self) -> bool:
        return self.state != "expired"

    @property
    def banner(self) -> str | None:
        """Which warning to show at the top: None, 'soon' (violet), 'grace' or 'expired' (red)."""
        if self.state in ("grace", "expired"):
            return self.state
        if self.state in ("trial", "active") and self.ends_at and self.ends_at - now_wib() <= WARN:
            return "soon"
        return None


def subscription(c: Company, now: datetime | None = None) -> Sub:
    now = now or now_wib()
    if c.billing_exempt:
        return Sub("exempt", None, None, c.plan_code)
    if c.paid_until is not None:
        if now < c.paid_until:
            return Sub("active", c.paid_until, c.paid_until + GRACE, c.plan_code)
        if now < c.paid_until + GRACE:
            return Sub("grace", c.paid_until, c.paid_until + GRACE, c.plan_code)
        return Sub("expired", c.paid_until, c.paid_until + GRACE, c.plan_code)
    if now < c.trial_ends_at:
        return Sub("trial", c.trial_ends_at, c.trial_ends_at, TRIAL_PLAN)
    return Sub("expired", c.trial_ends_at, c.trial_ends_at, c.plan_code)


def _company(db: Session, actor: Actor) -> Company:
    return db.get(Company, actor.company_id)


def require_can_sell(db: Session, actor: Actor) -> None:
    """Expired companies cannot sell online or open shifts (offline sales already made are still accepted)."""
    if not subscription(_company(db, actor)).can_sell:
        raise Invalid({"billing": "err.billing_expired"})


def plans(db: Session) -> list[Plan]:
    return list(db.scalars(select(Plan).order_by(Plan.sort)))


def bank(db: Session) -> PlatformSettings:
    return db.get(PlatformSettings, True)


@dataclass
class Usage:
    branches: int
    users: int
    max_branches: int | None
    max_users: int | None


def usage(db: Session, actor: Actor) -> Usage:
    c = _company(db, actor)
    sub = subscription(c)
    b = db.scalar(select(func.count()).select_from(Branch).where(Branch.active)) or 0
    u = db.scalar(select(func.count()).select_from(User).where(User.active)) or 0
    if sub.state == "exempt":
        return Usage(b, u, None, None)
    plan = db.get(Plan, sub.plan_code)
    return Usage(b, u, plan.max_branches, plan.max_users)


def check_limit(db: Session, actor: Actor, kind: str) -> None:
    """Called before a branch or user is added or switched back on."""
    u = usage(db, actor)
    if kind == "branches" and u.max_branches is not None and u.branches >= u.max_branches:
        raise Invalid({"limit": "err.limit_branches"})
    if kind == "users" and u.max_users is not None and u.users >= u.max_users:
        raise Invalid({"limit": "err.limit_users"})


def price(plan: Plan, months: int) -> int:
    return plan.price_month * FACTOR[months]


# ── Invoices (owner) ──────────────────────────────────────────────────────
def invoices(db: Session, actor: Actor) -> list[Invoice]:
    actor.require("owner")
    return list(db.scalars(select(Invoice).order_by(Invoice.created_at.desc())))


def get_invoice(db: Session, actor: Actor, invoice_id: uuid.UUID) -> Invoice:
    actor.require("owner")
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise NotFound()
    return inv


def create_invoice(db: Session, actor: Actor, data: dict) -> Invoice:
    actor.require("owner")
    errors: dict[str, str] = {}
    plan = db.get(Plan, str(data.get("plan_code") or ""))
    if plan is None:
        errors["plan_code"] = "err.plan"
    try:
        months = int(data.get("months") or 0)
    except ValueError:
        months = 0
    if months not in MONTHS:
        errors["months"] = "err.months"
    if errors:
        raise Invalid(errors)
    if db.scalar(select(func.count()).select_from(Invoice).where(Invoice.status.in_(("open", "claimed")))) >= 3:
        raise Invalid({"plan_code": "err.too_many_open"})
    inv = Invoice(company_id=actor.company_id, plan_code=plan.code, months=months,
                  created_by=None if actor.is_admin else actor.id)
    db.add(inv)
    db.flush()
    db.refresh(inv)  # the database sets the number and the amount
    audit.record(db, actor, "create", "invoice", inv.id,
                 after={"number": inv.number, "plan": inv.plan_code, "months": months, "amount": inv.amount})
    return inv


def claim(db: Session, actor: Actor, invoice_id: uuid.UUID, reference: str) -> Invoice:
    """The owner says the transfer is done. Paying is an employee-only action (blocked in support mode)."""
    actor.require("owner")
    actor.require_employee()
    inv = get_invoice(db, actor, invoice_id)
    if inv.status != "open":
        raise Invalid({"status": "err.invoice_state"})
    reference = (reference or "").strip()
    if len(reference) > 80:
        raise Invalid({"reference": "err.too_long"})
    inv.status, inv.claimed_at, inv.claimed_by, inv.claim_reference = "claimed", now_wib(), actor.id, reference
    db.flush()
    audit.record(db, actor, "claim", "invoice", inv.id, after={"number": inv.number, "reference": reference})
    return inv


def cancel(db: Session, actor: Actor, invoice_id: uuid.UUID) -> Invoice:
    actor.require("owner")
    inv = get_invoice(db, actor, invoice_id)
    if inv.status not in ("open", "claimed"):
        raise Invalid({"status": "err.invoice_state"})
    before = inv.status
    inv.status, inv.cancelled_at = "cancelled", now_wib()
    db.flush()
    audit.record(db, actor, "cancel", "invoice", inv.id, before={"status": before}, after={"status": "cancelled"})
    return inv


# ── Platform admin (through the SECURITY DEFINER functions) ──────────────
def _admin(actor: Actor) -> None:
    if not actor.is_admin:
        raise Forbidden()


def admin_companies(db: Session, actor: Actor, token_hash: str) -> list[dict]:
    _admin(actor)
    rows = db.execute(text("select * from platform_list_companies(:h)"), {"h": token_hash}).mappings().all()
    out = []
    for r in rows:
        c = Company(billing_exempt=r["billing_exempt"], paid_until=r["paid_until"], trial_ends_at=r["trial_ends_at"],
                    plan_code=r["plan_code"])
        out.append({**r, "sub": subscription(c)})
    return out


def admin_invoices(db: Session, actor: Actor, token_hash: str, company_id: uuid.UUID | None = None) -> list[dict]:
    _admin(actor)
    return list(db.execute(text("select * from platform_list_invoices(:h, :c)"),
                           {"h": token_hash, "c": company_id}).mappings())


def _audit_in(db: Session, actor: Actor, company_id: uuid.UUID, action: str, entity: str, entity_id, **kw) -> None:
    """Write the audit row inside the company's own log (the owner can see what the platform did)."""
    from ..db import set_company

    previous = db.info.get("company_id")
    set_company(db, company_id)
    audit.record(db, actor, action, entity, entity_id, company_id=company_id, **kw)
    db.flush()
    set_company(db, previous)


def confirm(db: Session, actor: Actor, token_hash: str, invoice_id: uuid.UUID) -> None:
    _admin(actor)
    inv = next((i for i in admin_invoices(db, actor, token_hash) if i["id"] == invoice_id), None)
    if inv is None or inv["status"] not in ("open", "claimed"):
        raise Invalid({"status": "err.invoice_state"})
    until = db.scalar(text("select platform_confirm_invoice(:h, :i)"), {"h": token_hash, "i": invoice_id})
    _audit_in(db, actor, inv["company_id"], "confirm", "invoice", invoice_id,
              after={"number": inv["number"], "amount": inv["amount"], "paid_until": until})


def reject(db: Session, actor: Actor, token_hash: str, invoice_id: uuid.UUID) -> None:
    _admin(actor)
    inv = next((i for i in admin_invoices(db, actor, token_hash) if i["id"] == invoice_id), None)
    if inv is None or not db.scalar(text("select platform_reject_claim(:h, :i)"), {"h": token_hash, "i": invoice_id}):
        raise Invalid({"status": "err.invoice_state"})
    _audit_in(db, actor, inv["company_id"], "reject", "invoice", invoice_id, after={"number": inv["number"]})


def admin_update_company(db: Session, actor: Actor, token_hash: str, company_id: uuid.UUID, data: dict) -> None:
    _admin(actor)
    row = next((c for c in admin_companies(db, actor, token_hash) if c["id"] == company_id), None)
    if row is None:
        raise NotFound()
    plan = str(data.get("plan_code") or "")
    if db.get(Plan, plan) is None:
        raise Invalid({"plan_code": "err.plan"})
    exempt, suspended = bool(data.get("billing_exempt")), bool(data.get("suspended"))
    db.execute(text("select platform_update_company(:h, :c, :p, :e, :s)"),
               {"h": token_hash, "c": company_id, "p": plan, "e": exempt, "s": suspended})
    before = {"plan": row["plan_code"], "exempt": row["billing_exempt"], "status": row["status"]}
    after = {"plan": plan, "exempt": exempt, "status": "suspended" if suspended else "active"}
    if before != after:
        _audit_in(db, actor, company_id, "update", "billing", company_id, before=before, after=after)


def admin_update_plan(db: Session, actor: Actor, token_hash: str, code: str, data: dict) -> None:
    _admin(actor)
    from .catalog import parse_rupiah

    errors: dict[str, str] = {}
    name = (data.get("name") or "").strip()
    if not 2 <= len(name) <= 30:
        errors["name"] = "err.name_len"
    price_month = parse_rupiah(data.get("price_month"), "price_month", errors)
    counts = {}
    for f, hi in (("max_branches", 1000), ("max_users", 10000)):
        try:
            counts[f] = int(data.get(f) or 0)
            if not 1 <= counts[f] <= hi:
                errors[f] = "err.range"
        except ValueError:
            errors[f] = "err.number"
    if errors:
        raise Invalid(errors)
    if not db.scalar(text("select platform_update_plan(:h, :c, :n, :p, :b, :u)"),
                     {"h": token_hash, "c": code, "n": name, "p": price_month, "b": counts["max_branches"],
                      "u": counts["max_users"]}):
        raise NotFound()


def admin_set_bank(db: Session, actor: Actor, token_hash: str, data: dict) -> None:
    _admin(actor)
    vals = {k: (data.get(k) or "").strip() for k in ("bank_name", "account_no", "account_holder", "note")}
    limits = {"bank_name": 60, "account_no": 40, "account_holder": 80, "note": 300}
    errors = {k: "err.too_long" for k, v in vals.items() if len(v) > limits[k]}
    if errors:
        raise Invalid(errors)
    db.execute(text("select platform_set_bank(:h, :b, :a, :o, :n)"),
               {"h": token_hash, "b": vals["bank_name"], "a": vals["account_no"], "o": vals["account_holder"],
                "n": vals["note"]})


# ── Support mode ──────────────────────────────────────────────────────────
def enter_support(db: Session, actor: Actor, token_hash: str, company_id: uuid.UUID) -> None:
    _admin(actor)
    if not db.scalar(text("select auth_set_acting_company(:h, :c)"), {"h": token_hash, "c": company_id}):
        raise NotFound()
    _audit_in(db, actor, company_id, "support_enter", "company", company_id)


def exit_support(db: Session, actor: Actor, token_hash: str) -> None:
    _admin(actor)
    if actor.company_id is not None:
        _audit_in(db, actor, actor.company_id, "support_exit", "company", actor.company_id)
    db.scalar(text("select auth_set_acting_company(:h, null)"), {"h": token_hash})
