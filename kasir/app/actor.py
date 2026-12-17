"""The current actor: who is doing something, in which company, with which branches.

Every service takes an Actor and checks role + branch itself (route handlers stay thin).
"""
import uuid
from dataclasses import dataclass, field

ROLES = ("owner", "manager", "cashier", "staff")
# Who may create / edit which roles.
MANAGEABLE = {"owner": {"owner", "manager", "cashier", "staff"}, "manager": {"cashier", "staff"}}


class Forbidden(Exception):
    """The actor may not do this (shown as 403)."""


class NotFound(Exception):
    """Nothing to show (also used when a record is outside the actor's branches)."""


class Invalid(Exception):
    """Bad input. errors maps field name -> i18n key (or a plain message)."""

    def __init__(self, errors: dict[str, str]):
        super().__init__(", ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


@dataclass
class Actor:
    kind: str                       # 'user' or 'admin'
    id: uuid.UUID
    name: str
    role: str                       # owner / manager / cashier / staff / platform_admin
    company_id: uuid.UUID | None
    branch_ids: set[uuid.UUID] = field(default_factory=set)
    lang: str = "id"
    session_id: uuid.UUID | None = None
    company_status: str | None = None
    ip: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.kind == "admin"

    @property
    def support_mode(self) -> bool:
        """A platform admin looking at a company as its owner."""
        return self.is_admin and self.company_id is not None

    @property
    def effective_role(self) -> str:
        return "owner" if self.support_mode else self.role

    def has(self, *roles: str) -> bool:
        return self.effective_role in roles

    def require(self, *roles: str) -> None:
        if not self.has(*roles):
            raise Forbidden()

    def require_employee(self) -> None:
        """Actions only a real employee may do (POS, shifts, stock, attendance, paying invoices)."""
        if self.is_admin:
            raise Forbidden("support_mode_blocked")

    @property
    def all_branches(self) -> bool:
        return self.effective_role == "owner"

    def can_branch(self, branch_id: uuid.UUID | None) -> bool:
        return self.all_branches or (branch_id is not None and branch_id in self.branch_ids)

    def require_branch(self, branch_id: uuid.UUID | None) -> None:
        if not self.can_branch(branch_id):
            raise NotFound()
