"""ORM models. The schema itself lives in the Alembic migrations (raw SQL, with RLS)."""
import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import BigInteger, ForeignKeyConstraint, Identity, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str]
    code: Mapped[str] = mapped_column(CITEXT)
    status: Mapped[str] = mapped_column(default="active")
    business_type: Mapped[str] = mapped_column(default="general")
    tax_mode: Mapped[str] = mapped_column(default="none")
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    tax_name: Mapped[str] = mapped_column(default="")
    grace_minutes: Mapped[int] = mapped_column(default=10)
    cash_out_limit: Mapped[int] = mapped_column(BigInteger, default=500000)
    discount_limit_cashier: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(10))
    discount_limit_manager: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(50))
    feature_optical: Mapped[bool] = mapped_column(default=False)
    receipt_header: Mapped[str] = mapped_column(Text, default="")
    receipt_footer: Mapped[str] = mapped_column(Text, default="")
    billing_exempt: Mapped[bool] = mapped_column(default=False)
    qris_version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    # Billing: set by the database / platform-admin functions only (a trigger keeps them fixed for the app login).
    plan_code: Mapped[str] = mapped_column(server_default="pro")
    trial_ends_at: Mapped[datetime] = mapped_column(server_default=text("now() + interval '14 days'"))
    paid_until: Mapped[datetime | None] = mapped_column()
    suspended_at: Mapped[datetime | None] = mapped_column()


class Branch(Base):
    __tablename__ = "branches"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    code: Mapped[str] = mapped_column(String(8))
    address: Mapped[str] = mapped_column(Text, default="")
    lat: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    lng: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    radius_m: Mapped[int] = mapped_column(default=100)
    active: Mapped[bool] = mapped_column(default=True)
    qr_secret: Mapped[bytes] = mapped_column(server_default=text("uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid())"),
                                             deferred=True)  # rotating attendance QR key; never shown
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    role: Mapped[str]
    name: Mapped[str]
    email: Mapped[str | None] = mapped_column(CITEXT)
    password_hash: Mapped[str | None]
    username: Mapped[str | None] = mapped_column(CITEXT)
    pin_hash: Mapped[str | None]
    active: Mapped[bool] = mapped_column(default=True)
    lang: Mapped[str] = mapped_column(default="id")
    failed_count: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    branch_links: Mapped[list["UserBranch"]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def branch_ids(self) -> set[uuid.UUID]:
        return {b.branch_id for b in self.branch_links}


class UserBranch(Base):
    __tablename__ = "user_branches"
    __table_args__ = (
        ForeignKeyConstraint(["company_id", "user_id"], ["users.company_id", "users.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="CASCADE"),
    )
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = mapped_column(server_default="now()")
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_admin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_name: Mapped[str]
    action: Mapped[str]
    entity: Mapped[str]
    entity_id: Mapped[str | None]
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    ip: Mapped[str | None]


# ── Catalog (migration 0002) ──────────────────────────────────────────────
class Category(Base):
    __tablename__ = "categories"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    sort_order: Mapped[int] = mapped_column(default=0)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (ForeignKeyConstraint(["company_id", "category_id"], ["categories.company_id", "categories.id"]),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    sku: Mapped[str | None] = mapped_column(CITEXT)
    price: Mapped[int] = mapped_column(BigInteger, default=0)
    unit: Mapped[str] = mapped_column(default="pcs")
    tracks_stock: Mapped[bool] = mapped_column(default=False)
    min_stock: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal("0"))
    emoji: Mapped[str | None]
    image_version: Mapped[int] = mapped_column(default=0)
    active: Mapped[bool] = mapped_column(default=True)
    variant_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))   # the model this colour/size belongs to
    variant_color: Mapped[str | None]
    variant_size: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")
    # company_id on each recipe line is set by the service (both FKs share it).
    recipe: Mapped[list["RecipeItem"]] = relationship(cascade="all, delete-orphan", lazy="selectin",
                                                     primaryjoin="Product.id == foreign(RecipeItem.product_id)",
                                                     order_by="RecipeItem.component_id")

    repurchase_days: Mapped[int | None]   # optical: remind to buy again after this many days per unit
    commission_type: Mapped[str | None]   # 'percent' of the line total, or a 'fixed' rupiah amount per unit
    commission_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

class ProductImage(Base):
    __tablename__ = "product_images"
    __table_args__ = (ForeignKeyConstraint(["company_id", "product_id"], ["products.company_id", "products.id"], ondelete="CASCADE"),)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    content_type: Mapped[str]
    data: Mapped[bytes]
    version: Mapped[int]


class RecipeItem(Base):
    __tablename__ = "recipe_items"
    __table_args__ = (
        ForeignKeyConstraint(["company_id", "product_id"], ["products.company_id", "products.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["company_id", "component_id"], ["products.company_id", "products.id"]),
    )
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    component_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))


class BranchProduct(Base):
    __tablename__ = "branch_products"
    __table_args__ = (
        ForeignKeyConstraint(["company_id", "branch_id"], ["branches.company_id", "branches.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["company_id", "product_id"], ["products.company_id", "products.id"], ondelete="CASCADE"),
    )
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    available: Mapped[bool] = mapped_column(default=True)
    price_override: Mapped[int | None] = mapped_column(BigInteger)


# ── Phase 3: POS ──────────────────────────────────────────────────────────
class CompanyImage(Base):
    __tablename__ = "company_images"
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)
    content_type: Mapped[str]
    data: Mapped[bytes]
    version: Mapped[int]


class Shift(Base):
    __tablename__ = "shifts"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    opened_at: Mapped[datetime] = mapped_column(server_default="now()")
    opening_cash: Mapped[int] = mapped_column(BigInteger)
    closed_at: Mapped[datetime | None]
    closed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    counted_cash: Mapped[int | None] = mapped_column(BigInteger)
    expected_cash: Mapped[int | None] = mapped_column(BigInteger)
    close_note: Mapped[str] = mapped_column(Text, default="")


class Sale(Base):
    __tablename__ = "sales"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shift_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    cashier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    receipt_no: Mapped[str]
    status: Mapped[str] = mapped_column(default="completed")
    sold_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    subtotal: Mapped[int] = mapped_column(BigInteger)
    order_discount: Mapped[int] = mapped_column(BigInteger, default=0)
    tax: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger)
    paid: Mapped[int] = mapped_column(BigInteger, default=0)
    change_given: Mapped[int] = mapped_column(BigInteger, default=0)
    balance: Mapped[int] = mapped_column(BigInteger, default=0)
    tax_mode: Mapped[str]
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    tax_name: Mapped[str] = mapped_column(default="")
    note: Mapped[str] = mapped_column(Text, default="")
    offline: Mapped[bool] = mapped_column(default=False)
    price_mismatch: Mapped[bool] = mapped_column(default=False)
    discount_approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    discount_over_limit: Mapped[bool] = mapped_column(default=False)
    offline_ref: Mapped[str | None]
    void_reason: Mapped[str | None]
    voided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    voided_at: Mapped[datetime | None]
    lines: Mapped[list["SaleLine"]] = relationship(lazy="selectin", order_by="SaleLine.line_no",
                                                   primaryjoin="Sale.id == foreign(SaleLine.sale_id)", viewonly=True)
    payments: Mapped[list["Payment"]] = relationship(lazy="selectin", order_by="Payment.created_at",
                                                     primaryjoin="Sale.id == foreign(Payment.sale_id)", viewonly=True)


class SaleLine(Base):
    __tablename__ = "sale_lines"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sale_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    line_no: Mapped[int]
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    unit: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[int] = mapped_column(BigInteger)
    discount: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger)
    commission: Mapped[int] = mapped_column(BigInteger, default=0)   # what the cashier earned on this line


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sale_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shift_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    method: Mapped[str]
    amount: Mapped[int] = mapped_column(BigInteger)
    tendered: Mapped[int | None] = mapped_column(BigInteger)
    reference: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    kind: Mapped[str]
    ref_type: Mapped[str]
    ref_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    note: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class StockBalance(Base):
    __tablename__ = "stock_balances"
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    updated_at: Mapped[datetime]


# ── Phase 4: stock documents ──────────────────────────────────────────────
class StockDocument(Base):
    __tablename__ = "stock_documents"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str]
    number: Mapped[str]
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    to_branch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier: Mapped[str] = mapped_column(default="")
    reason: Mapped[str] = mapped_column(default="")
    note: Mapped[str] = mapped_column(Text, default="")
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    lines: Mapped[list["StockDocumentLine"]] = relationship(
        lazy="selectin", order_by="StockDocumentLine.line_no", viewonly=True,
        primaryjoin="StockDocument.id == foreign(StockDocumentLine.document_id)")


class StockDocumentLine(Base):
    __tablename__ = "stock_document_lines"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    line_no: Mapped[int]
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[int | None] = mapped_column(BigInteger)
    system_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    counted_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))

    @property
    def difference(self) -> Decimal | None:
        return None if self.counted_qty is None else self.counted_qty - self.system_qty


class Schedule(Base):
    __tablename__ = "schedules"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    day: Mapped[date]
    start_time: Mapped[time]
    end_time: Mapped[time]
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class AttendancePhoto(Base):
    __tablename__ = "attendance_photos"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    content_type: Mapped[str]
    data: Mapped[bytes] = mapped_column(deferred=True)
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class AttendanceLog(Base):
    __tablename__ = "attendance_logs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str]
    method: Mapped[str]
    at: Mapped[datetime] = mapped_column(server_default="now()")
    lat: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    lng: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    accuracy_m: Mapped[int | None]
    distance_m: Mapped[int | None]
    photo_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class Plan(Base):
    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    price_month: Mapped[int] = mapped_column(BigInteger)
    max_branches: Mapped[int]
    max_users: Mapped[int]
    sort: Mapped[int] = mapped_column(default=0)


class PlatformSettings(Base):
    __tablename__ = "platform_settings"
    id: Mapped[bool] = mapped_column(primary_key=True, default=True)
    bank_name: Mapped[str] = mapped_column(default="")
    account_no: Mapped[str] = mapped_column(default="")
    account_holder: Mapped[str] = mapped_column(default="")
    note: Mapped[str] = mapped_column(default="")
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")


class Invoice(Base):
    """Number, amount and status rules are enforced by a trigger; only the platform admin confirms payment."""
    __tablename__ = "invoices"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    number: Mapped[str] = mapped_column(default="")
    plan_code: Mapped[str]
    months: Mapped[int]
    amount: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(default="open")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    claimed_at: Mapped[datetime | None] = mapped_column()
    claimed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    claim_reference: Mapped[str] = mapped_column(default="")
    paid_at: Mapped[datetime | None] = mapped_column()
    confirmed_by_admin: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    period_start: Mapped[datetime | None] = mapped_column()
    period_end: Mapped[datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime | None] = mapped_column()


# ── Phase 9: optical store ────────────────────────────────────────────────
class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    phone: Mapped[str]
    birth_date: Mapped[date | None]
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")
    reminders_off: Mapped[bool] = mapped_column(default=False)   # the customer asked not to get WhatsApp reminders


class Prescription(Base):
    """Append-only (a trigger refuses changes): a new exam is a new row."""
    __tablename__ = "prescriptions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    od_sph: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    od_cyl: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    od_axis: Mapped[int | None]
    od_add: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    os_sph: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    os_cyl: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    os_axis: Mapped[int | None]
    os_add: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    pd: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    source: Mapped[str]
    examiner: Mapped[str] = mapped_column(default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class OpticalOrder(Base):
    """A glasses order: a deposit sale (sales.balance = still owed) plus a workshop status."""
    __tablename__ = "optical_orders"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    prescription_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    sale_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(default="ordered")
    promised_date: Mapped[date | None]
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")
    ready_at: Mapped[datetime | None]
    picked_up_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str | None]
    lab_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lab_sent_on: Mapped[date | None]
    lab_due_on: Mapped[date | None]           # the date the lab promised it back
    lab_received_on: Mapped[date | None]
    lab_cost: Mapped[int | None] = mapped_column(BigInteger)
    lab_note: Mapped[str] = mapped_column(Text, default="")


class Lab(Base):
    """An outside lab that grinds and fits lenses."""
    __tablename__ = "labs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    phone: Mapped[str] = mapped_column(default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(server_default="now()")


class OpticalRemake(Base):
    """A remake or warranty job on a glasses order: no new sale, a reason, its own lab dates."""
    __tablename__ = "optical_remakes"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str]
    reason: Mapped[str]
    status: Mapped[str] = mapped_column(default="open")
    lab_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lab_sent_on: Mapped[date | None]
    lab_due_on: Mapped[date | None]
    lab_received_on: Mapped[date | None]
    lab_cost: Mapped[int | None] = mapped_column(BigInteger)
    lab_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(server_default="now()")
    ready_at: Mapped[datetime | None]
    done_at: Mapped[datetime | None]


class OpticalRemakeLine(Base):
    __tablename__ = "optical_remake_lines"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    remake_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))


class CustomerReminder(Base):
    """A reminder handled: sent on WhatsApp or skipped. Insert-only."""
    __tablename__ = "customer_reminders"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str]
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    basis_on: Mapped[date]
    due_on: Mapped[date]
    action: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class SaleReturn(Base):
    """Part or all of a completed sale given back, with the refund. Insert-only."""
    __tablename__ = "sale_returns"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sale_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shift_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str]
    method: Mapped[str]
    reference: Mapped[str] = mapped_column(default="")
    amount: Mapped[int] = mapped_column(BigInteger)
    commission: Mapped[int] = mapped_column(BigInteger, default=0)
    restock: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class SaleReturnLine(Base):
    __tablename__ = "sale_return_lines"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    return_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sale_line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    amount: Mapped[int] = mapped_column(BigInteger)
    commission: Mapped[int] = mapped_column(BigInteger, default=0)


class CashMove(Base):
    """Cash put into (in) or taken out of (out) the drawer during a shift, with a reason. Insert-only."""
    __tablename__ = "cash_moves"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    shift_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str]
    amount: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class PurchaseOrder(Base):
    """An order to a supplier for one branch. Stock goes up only through 'receive' documents that point to it."""
    __tablename__ = "purchase_orders"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    number: Mapped[str]
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    supplier: Mapped[str]
    supplier_phone: Mapped[str] = mapped_column(default="")
    expected_on: Mapped[date | None]
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(default="draft")
    sent_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default="now()")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        lazy="selectin", order_by="PurchaseOrderLine.line_no", viewonly=True,
        primaryjoin="PurchaseOrder.id == foreign(PurchaseOrderLine.order_id)")


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    line_no: Mapped[int]
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_cost: Mapped[int | None] = mapped_column(BigInteger)
