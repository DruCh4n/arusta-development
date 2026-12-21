"""Excel downloads. Each one takes the same filters as the page it sits on (owners and managers only)."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ..actor import Invalid
from ..clock import today_wib
from ..services import attendance as att, branches, commission, export, stockdocs
from ..services.pos import day_bounds
from ..services.export import Sheet
from ..web import Ctx, user_ctx
from .attendance import _month
from .reports import _filters
from .stock import _branch

router = APIRouter()


def _send(ctx: Ctx, sheets: list[Sheet], name: str) -> Response:
    body = export.workbook(sheets, ctx.t("xl.cut").replace("{n}", f"{export.MAX_ROWS:,}".replace(",", ".")))
    return Response(body, media_type=export.MEDIA_TYPE, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                                 "Cache-Control": "no-store"})


def _pick(ctx: Ctx, branch: str):
    mine = branches.visible(ctx.db, ctx.actor)
    return mine, next((b for b in mine if str(b.id) == branch), None)


@router.get("/sales.xlsx")
def sales_xlsx(day: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner", "manager")
    try:
        d = date.fromisoformat(day) if day else today_wib()
    except ValueError:
        d = today_wib()
    _, chosen = _pick(ctx, branch)
    start, end = day_bounds(d)
    sheet = export.sales_sheet(ctx.db, ctx.actor, ctx.t, start, end, chosen.id if chosen else None, ctx.t("xl.sheet_sales"),
                               with_voids=True)
    return _send(ctx, [sheet], export.file_name("penjualan", d, chosen.code if chosen else ""))


@router.get("/reports.xlsx")
def reports_xlsx(preset: str = "7d", start: str = "", end: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    mine, chosen, p, _ = _filters(ctx, preset, start, end, branch)
    sheets = export.report_sheets(ctx.db, ctx.actor, ctx.t, p, chosen.id if chosen else None, not chosen and len(mine) > 1)
    return _send(ctx, sheets, export.file_name("laporan", p.first, p.last, chosen.code if chosen else ""))


@router.get("/stock.xlsx")
def stock_xlsx(branch: str = "", q: str = "", low: int = 0, ctx: Ctx = Depends(user_ctx)):
    _, chosen = _branch(ctx, branch)
    rows = stockdocs.on_hand(ctx.db, ctx.actor, chosen.id, q) if chosen else []
    t = ctx.t
    sheet = Sheet(t("xl.sheet_stock"), [(t("xl.product"), "text"), (t("xl.sku"), "text"), (t("xl.unit"), "text"),
                                        (t("xl.on_hand"), "qty"), (t("xl.minimum"), "qty"), (t("xl.low"), "text")],
                  [(r.product.name, r.product.sku or "", r.product.unit, r.quantity, r.product.min_stock or None,
                    t("xl.yes") if r.low else "") for r in rows if r.low or not low])
    return _send(ctx, [sheet], export.file_name("stok", chosen.code if chosen else "", today_wib()))


@router.get("/stock/movements.xlsx")
def movements_xlsx(branch: str = "", product: str = "", ctx: Ctx = Depends(user_ctx)):
    _, chosen = _branch(ctx, branch, active_only=False)
    try:
        pid = uuid.UUID(product) if product else None
    except ValueError:
        pid = None
    rows = stockdocs.movements(ctx.db, ctx.actor, chosen.id, pid, limit=export.MAX_ROWS + 1) if chosen else []
    t = ctx.t
    sheet = Sheet(t("xl.sheet_moves"), [(t("xl.time"), "datetime"), (t("xl.product"), "text"), (t("xl.kind"), "text"),
                                        (t("xl.change"), "qty"), (t("xl.unit"), "text"), (t("xl.ref"), "text"),
                                        (t("xl.note"), "text"), (t("xl.who"), "text")],
                  [(r.move.created_at, r.product, t("move." + r.move.kind), r.move.quantity, r.unit, r.ref_label,
                    r.move.note or "", r.who or "") for r in rows])
    return _send(ctx, [sheet], export.file_name("mutasi-stok", chosen.code if chosen else "", today_wib()))


@router.get("/attendance/recap.xlsx")
def recap_xlsx(month: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*att.MANAGERS)
    m = _month(month)
    _, chosen = _pick(ctx, branch)
    rows = att.recap(ctx.db, ctx.actor, m, chosen.id if chosen else None)
    t = ctx.t
    sheet = Sheet(t("xl.sheet_attendance"), [
        (t("att.csv_name"), "text"), (t("att.csv_username"), "text"), (t("att.csv_role"), "text"),
        (t("att.days_present"), "int"), (t("att.scheduled"), "int"), (t("att.late"), "int"), (t("att.late_minutes"), "int"),
        (t("att.absent"), "int"), (t("att.hours"), "hours"), (t("att.overtime_hours"), "hours")],
        [(r.user.name, r.user.username or r.user.email or "", t("role." + r.user.role), r.days_present, r.scheduled, r.late,
          r.late_minutes, r.absent, round(r.minutes / 60, 2), round(r.overtime_minutes / 60, 2)) for r in rows])
    return _send(ctx, [sheet], export.file_name("absensi", f"{m:%Y-%m}", chosen.code if chosen else ""))


@router.get("/commission.xlsx")
def commission_xlsx(start: str = "", end: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*commission.MANAGE)
    _, chosen = _pick(ctx, branch)
    try:
        s, e = commission.period(start or None, end or None)
    except Invalid:
        s, e = commission.period(None, None)
    bid = chosen.id if chosen else None
    rows = commission.report(ctx.db, ctx.actor, s, e, bid)
    t = ctx.t
    summary = Sheet(t("xl.sheet_commission"), [(t("xl.cashier"), "text"), (t("xl.sales_count"), "int"),
                                               (t("xl.sales"), "money"), (t("xl.commission"), "money")],
                    [(r.name, r.sales, r.revenue, r.commission) for r in rows])
    detail = Sheet(t("xl.sheet_commission_sales"), [(t("xl.cashier"), "text"), (t("xl.time"), "datetime"),
                                                    (t("xl.receipt"), "text"), (t("xl.branch"), "text"),
                                                    (t("xl.total"), "money"), (t("xl.commission"), "money"),
                                                    (t("xl.type"), "text")])
    for r in rows:
        for x in commission.detail(ctx.db, ctx.actor, r.user_id, s, e, bid, limit=export.MAX_ROWS):
            detail.rows.append((r.name, x.earned_at, x.receipt_no, x.branch, x.total, x.commission,
                                t("xl.return") if x.is_return else t("xl.sale")))
    return _send(ctx, [summary, detail], export.file_name("komisi", s, e, chosen.code if chosen else ""))
