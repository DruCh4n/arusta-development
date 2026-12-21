"""Purchase orders to suppliers: list, new/edit (drafts), detail with send/receive/close/cancel, print."""
import uuid

from fastapi import APIRouter, Depends, Request

from ..actor import Invalid
from ..models import Branch, User
from ..services import branches, purchasing, stock, stockdocs
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


def _lists(f: dict) -> dict:
    for k in ("product_ids", "quantities", "unit_costs"):
        v = f.get(k)
        f[k] = [] if v is None else (v if isinstance(v, list) else [v])
    return f


@router.get("/purchase-orders")
def po_list(show: str = "open", ctx: Ctx = Depends(user_ctx)):
    rows = purchasing.browse(ctx.db, ctx.actor, "all" if show == "all" else "open")
    return render(ctx, "purchasing/list.html", rows=rows, show=show, counts=purchasing.counts(ctx.db, ctx.actor))


def _form(ctx: Ctx, values: dict, errors: dict, po=None, branch: str = "", status_code: int = 200):
    ctx.actor.require(*stockdocs.MANAGERS)
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    bid = str(po.branch_id) if po else (branch or str(values.get("branch_id") or ""))
    chosen = next((b for b in mine if str(b.id) == bid), mine[0] if mine else None)
    products = [p for p in stockdocs.tracked_products(ctx.db) if p.active]
    bal = stock.balances(ctx.db, chosen.id) if chosen else {}
    last = purchasing.last_costs(ctx.db, [p.id for p in products])
    data = {"products": [{"id": str(p.id), "name": p.name, "unit": p.unit, "stock": str(bal.get(p.id, 0)),
                          "min": str(p.min_stock), "cost": last.get(p.id)} for p in products],
            "rows": [{"product_id": p, "quantity": q, "unit_cost": c} for p, q, c in zip(
                values.get("product_ids") or [], values.get("quantities") or [],
                (values.get("unit_costs") or []) + [""] * 300)]}
    return render(ctx, "purchasing/form.html", status_code=status_code, po=po, branches=mine, branch=chosen,
                  values=values, errors=errors, form_data=data, products=products)


@router.get("/purchase-orders/new")
def po_new(branch: str = "", suggest: int = 1, ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*stockdocs.MANAGERS)
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    chosen = next((b for b in mine if str(b.id) == branch), mine[0] if mine else None)
    values: dict = {"branch_id": str(chosen.id) if chosen else ""}
    if chosen and suggest:
        rows = purchasing.suggestions(ctx.db, ctx.actor, chosen.id)
        values |= {"product_ids": [r["product_id"] for r in rows], "quantities": [r["quantity"] for r in rows],
                   "unit_costs": [r["unit_cost"] for r in rows], "suggested": len(rows)}
    return _form(ctx, values, {}, branch=branch)


@router.post("/purchase-orders/new")
async def po_create(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = _lists(await form_dict(request))
    try:
        po = purchasing.create(ctx.db, ctx.actor, f)
    except Invalid as e:
        ctx.db.rollback()
        return _form(ctx, f, e.errors, status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/purchase-orders/{po.id}", ctx.t("po.saved", number=po.number))


@router.get("/purchase-orders/{po_id}")
def po_detail(po_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return _detail(ctx, purchasing.get(ctx.db, ctx.actor, po_id), {})


def _detail(ctx: Ctx, po, errors: dict, status_code: int = 200):
    lines = purchasing.view(ctx.db, po)
    branch = ctx.db.get(Branch, po.branch_id)
    return render(ctx, "purchasing/detail.html", status_code=status_code, po=po, lines=lines, branch=branch,
                  who=ctx.db.get(User, po.created_by).name, receipts=purchasing.receipts(ctx.db, po.id),
                  late=purchasing.is_late(po), wa=purchasing.wa_url(ctx.company.name, branch, po, lines),
                  total=sum(x.amount for x in lines), errors=errors)


@router.get("/purchase-orders/{po_id}/edit")
def po_edit(po_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    po = purchasing.get(ctx.db, ctx.actor, po_id)
    if po.status != "draft":
        return redirect(ctx, f"/purchase-orders/{po.id}", ctx.t("err.po_not_draft"), "error")
    values = {"supplier": po.supplier, "supplier_phone": po.supplier_phone, "note": po.note,
              "expected_on": po.expected_on.isoformat() if po.expected_on else "",
              "product_ids": [str(ln.product_id) for ln in po.lines], "quantities": [format(ln.quantity.normalize(), "f") for ln in po.lines],
              "unit_costs": [str(ln.unit_cost) if ln.unit_cost is not None else "" for ln in po.lines]}
    return _form(ctx, values, {}, po=po)


@router.post("/purchase-orders/{po_id}/edit")
async def po_update(po_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = _lists(await form_dict(request))
    try:
        po = purchasing.update(ctx.db, ctx.actor, po_id, f)
    except Invalid as e:
        ctx.db.rollback()
        return _form(ctx, f, e.errors, po=purchasing.get(ctx.db, ctx.actor, po_id), status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/purchase-orders/{po.id}", ctx.t("po.updated"))


@router.post("/purchase-orders/{po_id}/status")
async def po_status(po_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    action = str(f.get("action") or "")
    try:
        po = purchasing.set_status(ctx.db, ctx.actor, po_id, action)
    except Invalid as e:
        ctx.db.rollback()
        return _detail(ctx, purchasing.get(ctx.db, ctx.actor, po_id), e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/purchase-orders/{po.id}", ctx.t("po.done_" + action))


@router.get("/purchase-orders/{po_id}/print")
def po_print(po_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    po = purchasing.get(ctx.db, ctx.actor, po_id)
    lines = purchasing.view(ctx.db, po)
    return render(ctx, "purchasing/print.html", po=po, lines=lines, branch=ctx.db.get(Branch, po.branch_id),
                  total=sum(x.amount for x in lines), who=ctx.db.get(User, po.created_by).name)
