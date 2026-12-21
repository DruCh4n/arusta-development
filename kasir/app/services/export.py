"""Excel (.xlsx) downloads for owners and managers.

Every sheet has a bold, frozen header row; money is a plain number (so SUM works) shown with thousand separators,
dates are real Excel dates shown as dd-mm-yyyy (WIB). Text is always stored as text, so a product called "=1+1"
can never turn into a formula. A sheet stops at MAX_ROWS rows and says so in its last row.
"""
import io
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select
from sqlalchemy.orm import Session, noload

from ..actor import Actor
from ..clock import WIB
from ..models import Branch, Payment, Sale, User
from . import reports

MAX_ROWS = 50_000
MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMATS = {"money": "#,##0", "int": "#,##0", "qty": "#,##0.###", "date": "dd-mm-yyyy", "datetime": "dd-mm-yyyy hh:mm",
           "hours": "0.00", "pct": "0.00"}
WIDTHS = {"money": 14, "int": 10, "qty": 12, "date": 12, "datetime": 17, "hours": 10, "pct": 8}


@dataclass
class Sheet:
    title: str
    columns: list[tuple[str, str]]          # (header, kind) — kind: text, money, int, qty, date, datetime, hours, pct
    rows: list = field(default_factory=list)


def _value(v, kind: str):
    if v is None or v == "":
        return None
    if kind in ("money", "int"):
        return int(v)
    if kind in ("qty", "hours", "pct"):
        return float(v) if isinstance(v, Decimal) else v
    if kind == "datetime" and isinstance(v, datetime):
        return (v.astimezone(WIB) if v.tzinfo else v).replace(tzinfo=None, microsecond=0)
    if kind == "date" and isinstance(v, datetime):
        return v.astimezone(WIB).date() if v.tzinfo else v.date()
    return v


def workbook(sheets: list[Sheet], cut_note: str) -> bytes:
    wb = Workbook(write_only=True)
    bold = Font(bold=True)
    for sh in sheets:
        ws = wb.create_sheet(sh.title[:31])
        ws.freeze_panes = "A2"
        for i, (head, kind) in enumerate(sh.columns, 1):
            longest = max([len(head)] + [len(str(r[i - 1])) for r in sh.rows[:200] if kind == "text" and r[i - 1]])
            ws.column_dimensions[get_column_letter(i)].width = min(48, max(WIDTHS.get(kind, 10), longest + 2))
        header = []
        for head, _ in sh.columns:
            c = WriteOnlyCell(ws, value=head)
            c.font, c.data_type = bold, "s"
            header.append(c)
        ws.append(header)
        for row in sh.rows[:MAX_ROWS]:
            cells = []
            for v, (_, kind) in zip(row, sh.columns):
                c = WriteOnlyCell(ws, value=_value(v, kind))
                if kind == "text" and c.value is not None:
                    c.value, c.data_type = str(c.value), "s"   # never a formula
                elif kind in FORMATS:
                    c.number_format = FORMATS[kind]
                cells.append(c)
            ws.append(cells)
        if len(sh.rows) > MAX_ROWS:
            c = WriteOnlyCell(ws, value=cut_note)
            c.data_type = "s"
            ws.append([c])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── Sheets ────────────────────────────────────────────────────────────────
def sales_sheet(db: Session, actor: Actor, t, start: datetime, end: datetime, branch_id: uuid.UUID | None,
                title: str, with_voids: bool = False) -> Sheet:
    """Every sale in [start, end), oldest first, with how it was paid. Voids only when asked (the sales list shows
    them; the reports never count them)."""
    methods = (select(Payment.sale_id, func.string_agg(func.distinct(Payment.method), ",").label("m"))
               .group_by(Payment.sale_id).subquery())
    q = (select(Sale, Branch.code, User.name, methods.c.m)
         .options(noload(Sale.lines), noload(Sale.payments))
         .join(Branch, Branch.id == Sale.branch_id).join(User, User.id == Sale.cashier_id)
         .outerjoin(methods, methods.c.sale_id == Sale.id)
         .where(Sale.sold_at >= start, Sale.sold_at < end).order_by(Sale.sold_at).limit(MAX_ROWS + 1))
    actor.require(*reports.VIEWERS)
    if branch_id is not None:
        actor.require_branch(branch_id)
        q = q.where(Sale.branch_id == branch_id)
    elif not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    if not with_voids:
        q = q.where(Sale.status == "completed")
    rows = [(s.sold_at, s.receipt_no, code, who, t("xl." + s.status) if s.status == "void" else t("xl.completed"), s.subtotal, s.order_discount, s.tax, s.total,
             ", ".join(t("pay." + x) for x in sorted((m or "").split(",")) if x), s.note or "", s.void_reason or "")
            for s, code, who, m in db.execute(q)]
    return Sheet(title, [(t("xl.time"), "datetime"), (t("xl.receipt"), "text"), (t("xl.branch"), "text"),
                         (t("xl.cashier"), "text"), (t("xl.status"), "text"), (t("xl.subtotal"), "money"),
                         (t("xl.order_discount"), "money"), (t("xl.tax"), "money"), (t("xl.total"), "money"),
                         (t("xl.payment"), "text"), (t("xl.note"), "text"), (t("xl.void_reason"), "text")], rows)


def report_sheets(db: Session, actor: Actor, t, p: reports.Period, branch_id: uuid.UUID | None, many_branches: bool) -> list[Sheet]:
    money, count = (t("xl.sales"), "money"), (t("xl.transactions"), "int")
    out = [Sheet(t("xl.sheet_daily"), [(t("xl.date"), "date"), money, count], reports.daily(db, actor, p, branch_id))]
    if many_branches:
        out.append(Sheet(t("xl.sheet_branch"), [(t("xl.branch"), "text"), money, count],
                         [(b.name, s, n) for b, s, n in reports.by_branch(db, actor, p, branch_id)]))
    out += [Sheet(t("xl.sheet_method"), [(t("xl.payment"), "text"), money, count],
                  [(t("pay." + m), s, n) for m, s, n in reports.by_method(db, actor, p, branch_id)]),
            Sheet(t("xl.sheet_hour"), [(t("xl.hour"), "text"), money, count],
                  [(f"{h:02d}:00", s, n) for h, s, n in reports.by_hour(db, actor, p, branch_id)[0]]),
            Sheet(t("xl.sheet_products"), [(t("xl.product"), "text"), (t("xl.unit"), "text"), (t("xl.qty"), "qty"), money],
                  reports.top_products(db, actor, p, branch_id, limit=MAX_ROWS)),
            sales_sheet(db, actor, t, p.start, p.end, branch_id, t("xl.sheet_sales"))]
    return out


def file_name(*parts) -> str:
    """kasir-penjualan-20261201-20261221-SDR.xlsx (ASCII only, safe in a header)."""
    clean = []
    for x in parts:
        if isinstance(x, date):
            x = f"{x:%Y%m%d}"
        s = "".join(ch for ch in str(x) if ch.isascii() and (ch.isalnum() or ch in "-_"))
        if s:
            clean.append(s)
    return "-".join(["kasir", *clean]) + ".xlsx"
