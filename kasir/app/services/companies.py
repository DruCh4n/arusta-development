"""Companies: creation (platform admin, CLI, later sign-up) and company settings."""
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..actor import Actor, Forbidden, Invalid
from ..db import set_company
from ..models import Branch, Company, User, UserBranch
from ..security import hash_secret
from . import audit
from .users import EMAIL_RE


def code_available(db: Session, code: str) -> bool:
    return bool(db.scalar(text("select signup_check(:c)"), {"c": code.strip().lower()}))


def create_company(db: Session, actor: Actor | None, *, name: str, code: str, owner_name: str, owner_email: str,
                   owner_password: str, branch_name: str, branch_code: str, business_type: str = "general") -> uuid.UUID:
    """Company + first branch + owner. Runs inside the new company's RLS context."""
    if actor is not None and not actor.is_admin:
        raise Forbidden()
    errors: dict[str, str] = {}
    name, code = name.strip(), code.strip().lower()
    owner_email = owner_email.strip().lower()
    if not 2 <= len(name) <= 80:
        errors["name"] = "err.name_len"
    if not code_available(db, code):
        errors["code"] = "err.company_code"
    if not 2 <= len(owner_name.strip()) <= 80:
        errors["owner_name"] = "err.name_len"
    if not EMAIL_RE.match(owner_email):
        errors["owner_email"] = "err.email"
    if len(owner_password) < 8:
        errors["owner_password"] = "err.password_len"
    bcode = branch_code.strip().upper()
    if not (2 <= len(bcode) <= 8 and bcode.isalnum() and bcode.isascii()):
        errors["branch_code"] = "err.branch_code"
    if not 2 <= len(branch_name.strip()) <= 80:
        errors["branch_name"] = "err.name_len"
    if errors:
        raise Invalid(errors)
    cid = uuid.uuid4()
    previous = db.info.get("company_id")
    set_company(db, cid)
    company = Company(id=cid, name=name, code=code, business_type=business_type,
                      feature_optical=business_type == "optical")
    db.add(company)
    db.flush()
    branch = Branch(company_id=cid, name=branch_name.strip(), code=bcode)
    owner = User(company_id=cid, role="owner", name=owner_name.strip(), email=owner_email,
                 password_hash=hash_secret(owner_password), branch_links=[])
    db.add_all([branch, owner])
    db.flush()
    audit.record(db, actor, "create", "company", cid, company_id=cid,
                 after={"name": name, "code": code, "branch": bcode, "owner": owner_email, "business_type": business_type})
    set_company(db, previous)
    return cid


SETTINGS_FIELDS = ("tax_mode", "tax_rate", "tax_name", "grace_minutes", "cash_out_limit", "discount_limit_cashier", "discount_limit_manager", "feature_optical", "receipt_header", "receipt_footer")


def update_settings(db: Session, actor: Actor, data: dict) -> Company:
    """Owner only: tax, attendance grace, feature switches, receipt texts."""
    from decimal import Decimal, InvalidOperation

    from ..tax import MODES

    actor.require("owner")
    c = db.get(Company, actor.company_id)
    errors: dict[str, str] = {}
    mode = data.get("tax_mode") or "none"
    if mode not in MODES:
        errors["tax_mode"] = "err.tax_mode"
    try:
        rate = Decimal(str(data.get("tax_rate") or "0").replace(",", "."))
        if not (0 <= rate <= 100) or rate != rate.quantize(Decimal("0.01")):
            errors["tax_rate"] = "err.tax_rate"
    except InvalidOperation:
        rate, errors["tax_rate"] = Decimal("0"), "err.number"
    name = (data.get("tax_name") or "").strip()
    if mode != "none" and rate <= 0:
        errors["tax_rate"] = "err.tax_rate_needed"
    if mode != "none" and not name:
        errors["tax_name"] = "err.required"
    if len(name) > 30:
        errors["tax_name"] = "err.too_long"
    try:
        grace = int(data.get("grace_minutes") or 0)
        if not 0 <= grace <= 120:
            errors["grace_minutes"] = "err.range"
    except ValueError:
        grace, errors["grace_minutes"] = 0, "err.number"
    from .catalog import parse_rupiah

    limit = parse_rupiah(data.get("cash_out_limit") if data.get("cash_out_limit") not in (None, "") else c.cash_out_limit,
                         "cash_out_limit", errors)
    from .discounts import clean_limits

    dl = {k: data.get(k) if data.get(k) not in (None, "") else getattr(c, k)
          for k in ("discount_limit_cashier", "discount_limit_manager")}
    lim_cashier, lim_manager = clean_limits(dl, errors)
    header, footer = (data.get("receipt_header") or "").strip(), (data.get("receipt_footer") or "").strip()
    if len(header) > 300:
        errors["receipt_header"] = "err.too_long"
    if len(footer) > 300:
        errors["receipt_footer"] = "err.too_long"
    if errors:
        raise Invalid(errors)
    before = audit.snapshot(c, SETTINGS_FIELDS)
    c.tax_mode, c.tax_rate, c.tax_name = mode, rate if mode != "none" else Decimal("0"), name if mode != "none" else ""
    c.grace_minutes, c.feature_optical = grace, bool(data.get("feature_optical"))
    c.cash_out_limit = limit
    c.discount_limit_cashier, c.discount_limit_manager = lim_cashier, lim_manager
    c.receipt_header, c.receipt_footer = header, footer
    db.flush()
    after = audit.snapshot(c, SETTINGS_FIELDS)
    if after != before:
        audit.record(db, actor, "update", "settings", c.id, before=before, after=after)
    return c


def set_qris(db: Session, actor: Actor, data_url: str | None, remove: bool = False) -> None:
    """The store's static QRIS picture, shown to the customer when paying by QRIS. Owner only."""
    from ..models import CompanyImage
    from .catalog import _image

    actor.require("owner")
    c = db.get(Company, actor.company_id)
    img = db.get(CompanyImage, (c.id, "qris"))
    errors: dict[str, str] = {}
    parsed = _image(data_url, errors)
    if errors:
        raise Invalid({"qris": errors["image"]})
    if parsed:
        kind, raw = parsed
        c.qris_version += 1
        if img is None:
            db.add(CompanyImage(company_id=c.id, kind="qris", content_type=kind, data=raw, version=c.qris_version))
        else:
            img.content_type, img.data, img.version = kind, raw, c.qris_version
        audit.record(db, actor, "update", "settings", c.id, after={"qris_version": c.qris_version})
    elif remove and img is not None:
        db.delete(img)
        c.qris_version = 0
        audit.record(db, actor, "update", "settings", c.id, after={"qris_version": 0})
    db.flush()
