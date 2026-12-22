"""Excel (.xlsx) downloads for owners and managers.

Every sheet has a bold, frozen header row; money is a plain number (so SUM works) shown with thousand separators,
dates are real Excel dates shown as dd-mm-yyyy (WIB). Text is always stored as text, so a product called "=1+1"
can never turn into a formula. A sheet stops at MAX_ROWS rows and says so in its last row.
"""
import io
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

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


_EPOCH = datetime(1899, 12, 30)
_BAD_XML = dict.fromkeys(c for c in range(32) if c not in (9, 10, 13))  # control characters XML cannot hold
_STYLE = {kind: i + 2 for i, kind in enumerate(FORMATS)}               # 0 normal, 1 bold header, then one per format


def _esc(v) -> str:
    return (str(v).translate(_BAD_XML).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _col(i: int) -> str:
    out = ""
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _cell(ref: str, v, kind: str) -> str:
    v = _value(v, kind)
    if v is None:
        return ""
    if kind == "text" or isinstance(v, str):
        # inline text, never a formula
        return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{_esc(v)}</t></is></c>'
    if isinstance(v, datetime):
        v = (v - _EPOCH).total_seconds() / 86400
    elif isinstance(v, date):
        v = (v - _EPOCH.date()).days
    elif isinstance(v, bool):
        v = int(v)
    style = _STYLE.get(kind, 0)
    attr = f' s="{style}"' if style else ""
    num = repr(v) if isinstance(v, float) else str(v)
    return f'<c r="{ref}"{attr}><v>{num}</v></c>'


def _sheet_xml(sh: Sheet, cut_note: str) -> str:
    cols = []
    for i, (head, kind) in enumerate(sh.columns, 1):
        longest = max([len(head)] + [len(str(r[i - 1])) for r in sh.rows[:200] if kind == "text" and r[i - 1]])
        cols.append(f'<col min="{i}" max="{i}" width="{min(48, max(WIDTHS.get(kind, 10), longest + 2))}" customWidth="1"/>')
    letters = [_col(i) for i in range(1, len(sh.columns) + 1)]
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
           '</sheetView></sheetViews>', f'<cols>{"".join(cols)}</cols><sheetData>',
           '<row r="1">' + "".join(f'<c r="{c}1" s="1" t="inlineStr"><is><t xml:space="preserve">{_esc(h)}</t></is></c>'
                                   for c, (h, _) in zip(letters, sh.columns)) + "</row>"]
    n = 1
    for row in sh.rows[:MAX_ROWS]:
        n += 1
        out.append(f'<row r="{n}">' + "".join(_cell(f"{c}{n}", v, kind) for c, v, (_, kind) in zip(letters, row, sh.columns))
                   + "</row>")
    if len(sh.rows) > MAX_ROWS:
        n += 1
        out.append(f'<row r="{n}">{_cell(f"A{n}", cut_note, "text")}</row>')
    out.append("</sheetData></worksheet>")
    return "".join(out)


def workbook(sheets: list[Sheet], cut_note: str) -> bytes:
    """Writes the .xlsx directly (a zip of a few XML files): ten times faster than building cells one by one,
    which matters for a year of stock movements on a server with a time limit."""
    titles, seen = [], set()
    for sh in sheets:
        t = (sh.title.translate({ord(c): " " for c in "[]:*?/\\"}).strip() or "Sheet")[:31]
        base, k = t, 2
        while t.lower() in seen:
            t = f"{base[:28]} {k}"
            k += 1
        seen.add(t.lower())
        titles.append(t)
    fmts = "".join(f'<numFmt numFmtId="{164 + i}" formatCode="{_esc(f)}"/>' for i, f in enumerate(FORMATS.values()))
    xfs = ('<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
           + "".join(f'<xf numFmtId="{164 + i}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
                     for i in range(len(FORMATS))))
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    ns = "http://schemas.openxmlformats.org"
    files = {
        "[Content_Types].xml": head + f'<Types xmlns="{ns}/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                  'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                  for i in range(1, len(sheets) + 1)) + "</Types>",
        "_rels/.rels": head + f'<Relationships xmlns="{ns}/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{ns}/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>",
        "xl/workbook.xml": head + f'<workbook xmlns="{ns}/spreadsheetml/2006/main" xmlns:r="{ns}/officeDocument/2006/relationships">'
        "<sheets>" + "".join(f'<sheet name="{_esc(t)}" sheetId="{i}" r:id="rId{i}"/>' for i, t in enumerate(titles, 1))
        + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": head + f'<Relationships xmlns="{ns}/package/2006/relationships">'
        + "".join(f'<Relationship Id="rId{i}" Type="{ns}/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                  for i in range(1, len(sheets) + 1))
        + f'<Relationship Id="rId{len(sheets) + 1}" Type="{ns}/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>",
        "xl/styles.xml": head + f'<styleSheet xmlns="{ns}/spreadsheetml/2006/main">'
        f'<numFmts count="{len(FORMATS)}">{fmts}</numFmts>'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        f'<cellXfs count="{len(FORMATS) + 2}">{xfs}</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>',
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, body in files.items():
            z.writestr(name, body)
        for i, sh in enumerate(sheets, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(sh, cut_note))
    return buf.getvalue()


# ── Sheets ────────────────────────────────────────────────────────────────
def sales_sheet(db: Session, actor: Actor, t, start: datetime, end: datetime, branch_id: uuid.UUID | None,
                title: str, with_voids: bool = False) -> Sheet:
    """Every sale in [start, end), oldest first, with how it was paid. Voids only when asked (the sales list shows
    them; the reports never count them)."""
    # Plain columns (not whole Sale objects) and payment methods looked up only for the sales in the period:
    # a year of sales then takes a second or two, not ten.
    methods = (select(func.string_agg(func.distinct(Payment.method), ","))
               .where(Payment.company_id == Sale.company_id, Payment.sale_id == Sale.id).correlate(Sale).scalar_subquery())
    q = (select(Sale.sold_at, Sale.receipt_no, Branch.code, User.name, Sale.status, Sale.subtotal, Sale.order_discount,
                Sale.tax, Sale.total, methods, Sale.note, Sale.void_reason)
         .join(Branch, Branch.id == Sale.branch_id).join(User, User.id == Sale.cashier_id)
         .where(Sale.sold_at >= start, Sale.sold_at < end).order_by(Sale.sold_at).limit(MAX_ROWS + 1))
    actor.require(*reports.VIEWERS)
    if branch_id is not None:
        actor.require_branch(branch_id)
        q = q.where(Sale.branch_id == branch_id)
    elif not actor.all_branches:
        q = q.where(Sale.branch_id.in_(actor.branch_ids or {uuid.UUID(int=0)}))
    if not with_voids:
        q = q.where(Sale.status == "completed")
    done, pay = t("xl.completed"), {}
    rows = []
    for at, receipt, code, who, status, sub, disc, tax, total, m, note, void_reason in db.execute(q):
        if m not in pay:
            pay[m] = ", ".join(t("pay." + x) for x in sorted((m or "").split(",")) if x)
        rows.append((at, receipt, code, who, t("xl." + status) if status == "void" else done, sub, disc, tax, total,
                     pay[m], note or "", void_reason or ""))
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
