"""The cashier screen, shifts, sales list, void and receipts."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from ..actor import Invalid
from ..clock import today_wib
from ..models import Company, CompanyImage
from ..services import branches, catalog, discounts, pos, returns, shifts
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


# ── Cashier screen ────────────────────────────────────────────────────────
@router.get("/pos")
def pos_page(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*shifts.SELLERS)
    shift = shifts.current(ctx.db, ctx.actor)
    if shift is None:
        mine = branches.visible(ctx.db, ctx.actor, active_only=True)
        return render(ctx, "pos/open.html", branches=mine, values={}, errors={}, blocked=ctx.actor.is_admin)
    branch = next(b for b in branches.visible(ctx.db, ctx.actor) if b.id == shift.branch_id)
    items = pos.pos_items(ctx.db, ctx.actor, branch.id)
    used = {i.category_id for i in items}
    cats = [c for c in catalog.categories(ctx.db, ctx.actor, active_only=True) if str(c.id) in used]
    c = ctx.company
    data = {
        "items": [i.__dict__ for i in items],
        "categories": [{"id": str(x.id), "name": x.name} for x in cats],
        "tax": {"mode": c.tax_mode, "rate": str(c.tax_rate), "name": c.tax_name,
                "label": pos.taxmod.label(c.tax_name, c.tax_rate)},
        "qris": f"/qris?v={c.qris_version}" if c.qris_version else "",
        "shift": str(shift.id),
        # Above this discount (in percent) the sale needs an owner/manager PIN; null = no limit (owners).
        "discount_limit": (lambda v: None if v is None else str(v))(discounts.limit_for(c, ctx.actor.role)),
        # For sales made offline: the temporary number and a receipt printed on the tablet.
        "branch": {"code": branch.code, "name": branch.name, "address": branch.address or ""},
        "receipt": {"store": c.name, "header": c.receipt_header, "footer": c.receipt_footer, "cashier": ctx.actor.name},
    }
    return render(ctx, "pos/index.html", shift=shift, branch=branch, pos_data=data)


@router.post("/pos/shift")
async def shift_open(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        shifts.open_shift(ctx.db, ctx.actor, f)
    except Invalid as e:
        return render(ctx, "pos/open.html", status_code=422, branches=branches.visible(ctx.db, ctx.actor, active_only=True),
                      values=f, errors=e.errors, blocked=False)
    ctx.db.commit()
    return redirect(ctx, "/pos", ctx.t("shift.opened"))


def _errors_json(ctx: Ctx, errors: dict) -> JSONResponse:
    return JSONResponse({"ok": False, "errors": {k: ctx.t(v) if v.startswith("err.") else v for k, v in errors.items()}},
                        status_code=422)


@router.post("/pos/sales")
async def sale_create(request: Request, ctx: Ctx = Depends(user_ctx)):
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        return _errors_json(ctx, {"lines": "err.cart_empty"})
    try:
        sale, created = pos.create_sale(ctx.db, ctx.actor, payload)
    except Invalid as e:
        ctx.db.rollback()
        return _errors_json(ctx, e.errors)
    ctx.db.commit()
    return JSONResponse({"ok": True, "created": created, "id": str(sale.id), "receipt_no": sale.receipt_no,
                         "subtotal": sale.subtotal, "order_discount": sale.order_discount, "tax": sale.tax,
                         "total": sale.total, "change": sale.change_given, "receipt_url": f"/sales/{sale.id}/receipt"},
                        status_code=201 if created else 200)


@router.get("/qris")
def qris_image(ctx: Ctx = Depends(user_ctx)):
    img = ctx.db.get(CompanyImage, (ctx.actor.company_id, "qris"))
    if img is None:
        return Response(status_code=404)
    return Response(img.data, media_type=img.content_type,
                    headers={"Cache-Control": "private, max-age=31536000, immutable"})


# ── Shifts ────────────────────────────────────────────────────────────────
@router.get("/shifts")
def shift_list(ctx: Ctx = Depends(user_ctx)):
    rows = shifts.visible(ctx.db, ctx.actor)
    names = {b.id: b.name for b in branches.visible(ctx.db, ctx.actor)}
    return render(ctx, "pos/shifts.html", rows=rows, branch_names=names)


def _shift_page(ctx: Ctx, s, errors=None, values=None, status_code=200):
    sm = shifts.summary(ctx.db, s)
    sales = pos.sales_list(ctx.db, ctx.actor, today_wib(), shift_id=s.id)
    branch = next((b for b in branches.visible(ctx.db, ctx.actor) if b.id == s.branch_id), None)
    can_close = s.closed_at is None and (s.user_id == ctx.actor.id or ctx.actor.has("owner", "manager")) and not ctx.actor.is_admin
    return render(ctx, "pos/shift.html", status_code=status_code, shift=s, summary=sm, sales=sales, branch=branch,
                  can_close=can_close, errors=errors or {}, values=values or {}, methods=shifts.METHODS,
                  cash_rows=shifts.cash_moves(ctx.db, s.id), can_cash=shifts.can_move_cash(ctx.actor, s),
                  cash_limit=ctx.db.get(Company, s.company_id).cash_out_limit, drawer_rows=shifts.drawer_opens(ctx.db, s.id))


@router.post("/pos/drawer")
async def drawer_log(request: Request, ctx: Ctx = Depends(user_ctx)):
    """The cashier opened the cash drawer without a sale ("Buka laci"): keep it in the activity log."""
    try:
        payload = await request.json()
        shift_id = uuid.UUID(str(payload["shift_id"]))
        times = payload.get("times") or []
    except (ValueError, KeyError, TypeError, AttributeError):
        return JSONResponse({"ok": False}, status_code=422)
    n = shifts.log_drawer(ctx.db, ctx.actor, shift_id, times)
    ctx.db.commit()
    return JSONResponse({"ok": True, "logged": n})


@router.post("/shifts/{shift_id}/cash")
async def shift_cash(shift_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        shifts.add_cash_move(ctx.db, ctx.actor, shift_id, f)
    except Invalid as e:
        ctx.db.rollback()
        return _shift_page(ctx, shifts.get(ctx.db, ctx.actor, shift_id), {"cash_" + k: v for k, v in e.errors.items()},
                           {"cash_" + k: v for k, v in f.items()}, 422)
    ctx.db.commit()
    return redirect(ctx, f"/shifts/{shift_id}#cash", ctx.t("cash.saved_" + ("in" if f.get("kind") == "in" else "out")))


@router.get("/shifts/{shift_id}")
def shift_detail(shift_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return _shift_page(ctx, shifts.get(ctx.db, ctx.actor, shift_id))


@router.post("/shifts/{shift_id}/close")
async def shift_close(shift_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        shifts.close_shift(ctx.db, ctx.actor, shift_id, f)
    except Invalid as e:
        return _shift_page(ctx, shifts.get(ctx.db, ctx.actor, shift_id), e.errors, f, 422)
    ctx.db.commit()
    return redirect(ctx, f"/shifts/{shift_id}", ctx.t("shift.closed_ok"))


# ── Sales ─────────────────────────────────────────────────────────────────
@router.get("/sales")
def sales_page(day: str = "", branch: str = "", flagged: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner", "manager")
    try:
        d = date.fromisoformat(day) if day else today_wib()
    except ValueError:
        d = today_wib()
    mine = branches.visible(ctx.db, ctx.actor)
    bid = next((b.id for b in mine if str(b.id) == branch), None)
    flags = pos.flagged(ctx.db, ctx.actor, branch_id=bid)
    show_flagged = flagged == "1"
    rows = flags if show_flagged else pos.sales_list(ctx.db, ctx.actor, d, branch_id=bid)
    done = [s for s, _, _ in rows if s.status == "completed"]
    return render(ctx, "pos/sales.html", rows=rows, day=d, branches=mine, branch=branch if bid else "",
                  total=sum(s.total for s in done), count=len(done), flag_count=len(flags), show_flagged=show_flagged,
                  flag_days=pos.FLAG_DAYS)


def _sale_page(ctx: Ctx, sale_id, errors: dict, status_code: int = 200):
    r = pos.receipt(ctx.db, ctx.actor, sale_id)
    return render(ctx, "pos/sale.html", status_code=status_code, r=r, sale=r.sale,
                  effect=pos.stock_effect(ctx.db, r.sale), errors=errors,
                  returns=returns.sale_returns(ctx.db, r.sale.id), return_block=returns.blocker(ctx.db, r.sale),
                  refunded=returns.refunded(ctx.db, r.sale.id))


@router.get("/sales/{sale_id}")
def sale_detail(sale_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return _sale_page(ctx, sale_id, {})


def _return_page(ctx: Ctx, sale_id, values: dict, errors: dict, status_code: int = 200):
    ctx.actor.require(*returns.MANAGE)
    r = pos.receipt(ctx.db, ctx.actor, sale_id)
    return render(ctx, "pos/return.html", status_code=status_code, r=r, sale=r.sale, left=returns.lines_left(ctx.db, r.sale),
                  block=returns.blocker(ctx.db, r.sale), refunded=returns.refunded(ctx.db, r.sale.id),
                  shift=shifts.current(ctx.db, ctx.actor), methods=pos.METHODS, values=values, errors=errors,
                  new_id=values.get("id") or str(uuid.uuid4()), days=returns.RETURN_DAYS)


@router.get("/sales/{sale_id}/return")
def sale_return_form(sale_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return _return_page(ctx, sale_id, {"restock": True}, {})


@router.post("/sales/{sale_id}/return")
async def sale_return(sale_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    f["restock"] = "restock" in f
    data = {"id": f.get("id"), "reason": f.get("reason"), "method": f.get("method"), "reference": f.get("reference"),
            "restock": f["restock"], "quantities": {k[4:]: v for k, v in f.items() if k.startswith("qty_")}}
    try:
        returns.create_return(ctx.db, ctx.actor, sale_id, data)
    except Invalid as e:
        ctx.db.rollback()
        return _return_page(ctx, sale_id, f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/sales/{sale_id}#returns", ctx.t("ret.saved"))


@router.post("/sales/{sale_id}/void")
async def sale_void(sale_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        pos.void_sale(ctx.db, ctx.actor, sale_id, f.get("reason", ""))
    except Invalid as e:
        ctx.db.rollback()
        return _sale_page(ctx, sale_id, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/sales/{sale_id}", ctx.t("sale.voided_ok"))


@router.get("/sales/{sale_id}/receipt")
def sale_receipt(sale_id: uuid.UUID, w: int = 58, ctx: Ctx = Depends(user_ctx)):
    r = pos.receipt(ctx.db, ctx.actor, sale_id)
    return render(ctx, "pos/receipt.html", r=r, sale=r.sale, width=80 if w == 80 else 58, data=pos.receipt_json(r))


@router.get("/sales/{sale_id}/receipt.json")
def sale_receipt_json(sale_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return JSONResponse(pos.receipt_json(pos.receipt(ctx.db, ctx.actor, sale_id)))
