"""Stock: on hand per branch, movement history, documents (receive, transfer, waste, count)."""
import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from ..actor import Invalid, NotFound
from ..models import Branch, Product, User
from ..services import branches, purchasing, stock, stockdocs
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


def _branch(ctx: Ctx, branch: str, active_only: bool = True):
    ctx.actor.require(*stockdocs.MANAGERS)
    mine = branches.visible(ctx.db, ctx.actor, active_only=active_only)
    chosen = next((b for b in mine if str(b.id) == branch), mine[0] if mine else None)
    return mine, chosen


@router.get("/stock")
def on_hand(branch: str = "", q: str = "", low: int = 0, ctx: Ctx = Depends(user_ctx)):
    mine, chosen = _branch(ctx, branch)
    rows = stockdocs.on_hand(ctx.db, ctx.actor, chosen.id, q) if chosen else []
    n_low = sum(1 for r in rows if r.low)
    if low:
        rows = [r for r in rows if r.low]
    return render(ctx, "stock/index.html", branches=mine, branch=chosen, rows=rows, q=q, low=low, n_low=n_low)


@router.get("/stock/movements")
def movement_list(branch: str = "", product: str = "", ctx: Ctx = Depends(user_ctx)):
    mine, chosen = _branch(ctx, branch, active_only=False)
    try:
        pid = uuid.UUID(product) if product else None
    except ValueError:
        pid = None
    rows = stockdocs.movements(ctx.db, ctx.actor, chosen.id, pid) if chosen else []
    prod = ctx.db.get(Product, pid) if pid else None
    return render(ctx, "stock/movements.html", branches=mine, branch=chosen, rows=rows, product=prod,
                  products=stockdocs.tracked_products(ctx.db))


@router.get("/stock/docs")
def doc_list(kind: str = "", ctx: Ctx = Depends(user_ctx)):
    rows = stockdocs.browse(ctx.db, ctx.actor, kind or None)
    # transfer targets may be outside a manager's own branches, so name every branch of the company
    branch_map = {b.id: b for b in ctx.db.scalars(select(Branch))}
    return render(ctx, "stock/docs.html", rows=rows, kind=kind, kinds=stockdocs.KINDS, branch_map=branch_map)


def _form(ctx: Ctx, kind: str, branch: str, values: dict, errors: dict, status_code: int = 200):
    mine, chosen = _branch(ctx, branch or str(values.get("branch_id") or ""))
    targets = [b for b in ctx.db.scalars(select(Branch).where(Branch.active).order_by(Branch.name)) if not chosen or b.id != chosen.id]
    products = stockdocs.tracked_products(ctx.db)
    bal = stock.balances(ctx.db, chosen.id) if chosen else {}
    data = {"products": [{"id": str(p.id), "name": p.name, "unit": p.unit, "stock": str(bal.get(p.id, 0))} for p in products if p.active],
            "rows": [{"product_id": p, "quantity": q, "unit_cost": c} for p, q, c in zip(
                values.get("product_ids") or [], values.get("quantities") or [], (values.get("unit_costs") or []) + [""] * 300)]}
    counted = dict(zip(values.get("product_ids") or [], values.get("counted") or [])) if kind == "count" else {}
    order = purchasing.get(ctx.db, ctx.actor, values["purchase_order_id"]) if values.get("purchase_order_id") else None
    return render(ctx, "stock/form.html", status_code=status_code, kind=kind, order=order, branches=mine, branch=chosen, targets=targets,
                  values=values, errors=errors, form_data=data, products=[p for p in products if p.active], balances=bal,
                  counted=counted)


@router.get("/stock/docs/new")
def doc_new(kind: str = "receive", branch: str = "", po: str = "", ctx: Ctx = Depends(user_ctx)):
    if kind not in stockdocs.KINDS:
        raise NotFound()
    values: dict = {}
    if kind == "receive" and po:
        order = purchasing.get(ctx.db, ctx.actor, po)
        left = [x for x in purchasing.view(ctx.db, order) if x.left > 0]
        values = {"purchase_order_id": str(order.id), "branch_id": str(order.branch_id), "supplier": order.supplier,
                  "product_ids": [str(x.line.product_id) for x in left],
                  "quantities": [format(x.left.normalize(), "f") for x in left],
                  "unit_costs": [str(x.line.unit_cost) if x.line.unit_cost is not None else "" for x in left]}
        branch = str(order.branch_id)
    return _form(ctx, kind, branch, values, {})


@router.post("/stock/docs/new")
async def doc_create(request: Request, kind: str = "receive", ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    for k in ("product_ids", "quantities", "unit_costs", "counted"):
        v = f.get(k)
        f[k] = [] if v is None else (v if isinstance(v, list) else [v])
    try:
        doc = stockdocs.create(ctx.db, ctx.actor, kind, f)
    except Invalid as e:
        ctx.db.rollback()
        return _form(ctx, kind, "", f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/stock/docs/{doc.id}", ctx.t("stockdoc.posted", number=doc.number))


@router.get("/stock/docs/{doc_id}")
def doc_detail(doc_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    d = stockdocs.get(ctx.db, ctx.actor, doc_id)
    names = {p.id: p for p in ctx.db.scalars(select(Product).where(Product.id.in_([ln.product_id for ln in d.lines])))}
    return render(ctx, "stock/doc.html", doc=d, products=names, branch=ctx.db.get(Branch, d.branch_id),
                  to_branch=ctx.db.get(Branch, d.to_branch_id) if d.to_branch_id else None,
                  who=ctx.db.get(User, d.created_by).name)
