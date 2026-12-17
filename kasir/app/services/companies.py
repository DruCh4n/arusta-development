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
