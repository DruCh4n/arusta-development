"""Reports page (period + branch filter, charts with table views) and CSV downloads."""
import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ..actor import Invalid
from ..services import branches, reports
from ..web import MONTHS, Ctx, render, user_ctx

router = APIRouter()
SECTIONS = ("daily", "branch", "method", "hour", "products")


def day_label(ctx: Ctx, d) -> str:
    return f"{d.day} {MONTHS.get(ctx.lang, MONTHS['id'])[d.month - 1]}"


def trend_spec(ctx: Ctx, daily: list, kind: str = "bars") -> dict:
    return {"type": kind, "lang": ctx.lang, "labels": [day_label(ctx, d) for d, _, _ in daily],
            "values": [s for _, s, _ in daily], "counts": [n for _, _, n in daily], "count_label": ctx.t("rep.tx_short")}


def _specs(ctx: Ctx, daily, by_branch, by_method, hours, grid) -> dict:
    days = [ctx.t(f"day.{i}") for i in range(7)]
    return {
        "chart-daily": trend_spec(ctx, daily, "line" if len(daily) > 31 else "bars"),
        "chart-branch": {"type": "bars", "horizontal": True, "lang": ctx.lang, "labels": [b.name for b, _, _ in by_branch],
                         "values": [s for _, s, _ in by_branch], "counts": [n for _, _, n in by_branch],
                         "count_label": ctx.t("rep.tx_short")},
        "chart-method": {"type": "bars", "horizontal": True, "lang": ctx.lang, "labels": [ctx.t("pay." + m) for m, _, _ in by_method],
                         "values": [s for _, s, _ in by_method], "counts": [n for _, _, n in by_method],
                         "count_label": ctx.t("rep.tx_short")},
        "chart-hour": {"type": "bars", "lang": ctx.lang, "labels": [f"{h:02d}" for h, _, _ in hours],
                       "values": [s for _, s, _ in hours], "counts": [n for _, _, n in hours], "count_label": ctx.t("rep.tx_short")},
        "chart-heat": {"type": "heatmap", "lang": ctx.lang, "x": [f"{h:02d}" for h in range(24)], "y": days,
                       "data": [[h, d, grid[d][h]] for d in range(7) for h in range(24)]},
    }


def _filters(ctx: Ctx, preset: str, start: str, end: str, branch: str):
    ctx.actor.require(*reports.VIEWERS)
    mine = branches.visible(ctx.db, ctx.actor)
    chosen = next((b for b in mine if str(b.id) == branch), None)
    # A manager with one branch always sees that branch; "all" means all of the actor's branches.
    error = None
    try:
        p = reports.period(preset or "7d", start, end)
    except Invalid as e:
        error = ctx.t(next(iter(e.errors.values())))
        p = reports.period("7d")
    return mine, chosen, p, error


@router.get("/reports")
def reports_page(preset: str = "7d", start: str = "", end: str = "", branch: str = "", ctx: Ctx = Depends(user_ctx)):
    mine, chosen, p, error = _filters(ctx, preset, start, end, branch)
    bid = chosen.id if chosen else None
    k = reports.kpis(ctx.db, ctx.actor, p, bid)
    daily = reports.daily(ctx.db, ctx.actor, p, bid)
    hours, grid = reports.by_hour(ctx.db, ctx.actor, p, bid)
    per_branch = reports.by_branch(ctx.db, ctx.actor, p, bid) if not chosen and len(mine) > 1 else []
    per_method = reports.by_method(ctx.db, ctx.actor, p, bid)
    query = {"preset": p.preset, "branch": str(chosen.id) if chosen else ""}
    if p.preset == "custom":
        query |= {"start": p.first.isoformat(), "end": p.last.isoformat()}
    return render(ctx, "reports.html", branches=mine, branch=chosen, p=p, error=error, k=k, changes=k.changes(),
                  daily=daily, by_branch=per_branch, by_method=per_method, hours=hours, grid=grid,
                  top=reports.top_products(ctx.db, ctx.actor, p, bid), presets=reports.PRESETS,
                  specs=_specs(ctx, daily, per_branch, per_method, hours, grid), query=urlencode(query),
                  day_label=lambda d: day_label(ctx, d))


@router.get("/reports.csv")
def reports_csv(section: str = "daily", preset: str = "7d", start: str = "", end: str = "", branch: str = "",
                ctx: Ctx = Depends(user_ctx)):
    mine, chosen, p, _ = _filters(ctx, preset, start, end, branch)
    bid: uuid.UUID | None = chosen.id if chosen else None
    if section not in SECTIONS:
        section = "daily"
    rows = {
        "daily": lambda: reports.daily(ctx.db, ctx.actor, p, bid),
        "branch": lambda: reports.by_branch(ctx.db, ctx.actor, p, bid),
        "method": lambda: reports.by_method(ctx.db, ctx.actor, p, bid),
        "hour": lambda: reports.by_hour(ctx.db, ctx.actor, p, bid)[0],
        "products": lambda: reports.top_products(ctx.db, ctx.actor, p, bid, limit=1000),
    }[section]()
    body = "\ufeff" + reports.csv_text(section, rows, ctx.t)  # BOM so Excel reads UTF-8
    name = f"laporan-{section}-{p.first:%Y%m%d}-{p.last:%Y%m%d}{'-' + chosen.code if chosen else ''}.csv"
    return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'})
