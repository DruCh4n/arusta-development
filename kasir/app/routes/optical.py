"""Optical store pages: customers + prescriptions, the orders board, an order, and the A5 lab job sheet."""
import uuid

from fastapi import APIRouter, Depends, Request

from ..actor import Invalid, NotFound
from ..models import Branch
from ..services import branches, optical, pos, shifts
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


def _list(v) -> list:
    return [] if v is None else (v if isinstance(v, list) else [v])


# ── Customers ─────────────────────────────────────────────────────────────
@router.get("/customers")
def customer_list(q: str = "", ctx: Ctx = Depends(user_ctx)):
    rows = optical.search_customers(ctx.db, ctx.actor, q)
    return render(ctx, "optical/customers.html", rows=rows, q=q)


@router.get("/customers/new")
def customer_new(ctx: Ctx = Depends(user_ctx)):
    optical.require(ctx.db, ctx.actor)
    return render(ctx, "optical/customer_form.html", c=None, values={}, errors={})


@router.post("/customers/new")
async def customer_create(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        c = optical.create_customer(ctx.db, ctx.actor, f)
    except Invalid as e:
        ctx.db.rollback()
        return render(ctx, "optical/customer_form.html", status_code=422, c=None, values=f, errors=e.errors)
    ctx.db.commit()
    nxt = "/rx/new" if f.get("then") == "rx" else ""
    return redirect(ctx, f"/customers/{c.id}{nxt}", ctx.t("opt.customer_saved"))


@router.get("/customers/{customer_id}")
def customer_detail(customer_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    c = optical.get_customer(ctx.db, ctx.actor, customer_id)
    return render(ctx, "optical/customer.html", c=c, rxs=optical.prescriptions(ctx.db, ctx.actor, c.id),
                  orders=optical.customer_orders(ctx.db, ctx.actor, c.id), fmt=optical.fmt_power)


@router.get("/customers/{customer_id}/edit")
def customer_edit(customer_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    c = optical.get_customer(ctx.db, ctx.actor, customer_id)
    values = {"name": c.name, "phone": c.phone, "birth_date": c.birth_date.isoformat() if c.birth_date else "", "notes": c.notes,
              "reminders_off": c.reminders_off}
    return render(ctx, "optical/customer_form.html", c=c, values=values, errors={})


@router.post("/customers/{customer_id}/edit")
async def customer_update(customer_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        c = optical.update_customer(ctx.db, ctx.actor, customer_id, f)
    except Invalid as e:
        ctx.db.rollback()
        c = optical.get_customer(ctx.db, ctx.actor, customer_id)
        return render(ctx, "optical/customer_form.html", status_code=422, c=c, values=f, errors=e.errors)
    ctx.db.commit()
    return redirect(ctx, f"/customers/{c.id}", ctx.t("opt.customer_saved"))


@router.get("/customers/{customer_id}/rx/new")
def rx_new(customer_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    c = optical.get_customer(ctx.db, ctx.actor, customer_id)
    return render(ctx, "optical/rx_form.html", c=c, values={"source": "exam"}, errors={})


@router.post("/customers/{customer_id}/rx/new")
async def rx_create(customer_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        optical.create_prescription(ctx.db, ctx.actor, customer_id, f)
    except Invalid as e:
        ctx.db.rollback()
        c = optical.get_customer(ctx.db, ctx.actor, customer_id)
        return render(ctx, "optical/rx_form.html", status_code=422, c=c, values=f, errors=e.errors)
    ctx.db.commit()
    return redirect(ctx, f"/customers/{customer_id}", ctx.t("opt.rx_saved"))


# ── Orders ────────────────────────────────────────────────────────────────
@router.get("/orders")
def order_board(status: str = "open", branch: str = "", q: str = "", ctx: Ctx = Depends(user_ctx)):
    optical.require(ctx.db, ctx.actor)
    mine = branches.visible(ctx.db, ctx.actor)
    chosen = next((b for b in mine if str(b.id) == branch), None)
    if status not in (*optical.STATUSES, "open", "late", "at_lab", "lab_late", "remake", "all"):
        status = "open"
    rows, counts = optical.board(ctx.db, ctx.actor, status, chosen.id if chosen else None, q)
    return render(ctx, "optical/orders.html", rows=rows, counts=counts, status=status, branches=mine, branch=chosen, q=q,
                  limit=optical.BOARD_LIMIT)


def _order_form(ctx: Ctx, values: dict, errors: dict, status_code: int = 200):
    optical.require(ctx.db, ctx.actor)
    shift = shifts.current(ctx.db, ctx.actor)
    customer, rxs, customers = None, [], []
    cid = values.get("customer_id") or ""
    if cid:
        try:
            customer = optical.get_customer(ctx.db, ctx.actor, cid)
            rxs = optical.prescriptions(ctx.db, ctx.actor, customer.id)
        except NotFound:
            customer = None
    if customer is None:
        customers = optical.search_customers(ctx.db, ctx.actor, values.get("q") or "", limit=30)
    data = None
    if shift is not None and customer is not None:
        items = pos.pos_items(ctx.db, ctx.actor, shift.branch_id)
        c = ctx.company
        data = {"items": [{"id": i.id, "name": i.name, "price": i.price, "unit": i.unit} for i in items],
                "tax": {"mode": c.tax_mode, "rate": str(c.tax_rate)},
                "rows": [{"product_id": p, "quantity": q} for p, q in zip(_list(values.get("product_ids")),
                                                                         _list(values.get("quantities")))]}
    branch = ctx.db.get(Branch, shift.branch_id) if shift else None
    return render(ctx, "optical/order_form.html", status_code=status_code, shift=shift, branch=branch, customer=customer,
                  rxs=rxs, customers=customers, values=values, errors=errors, form_data=data, fmt=optical.fmt_power,
                  methods=pos.METHODS, new_id=values.get("id") or str(uuid.uuid4()), today=optical.today())


@router.get("/orders/new")
def order_new(customer: str = "", q: str = "", ctx: Ctx = Depends(user_ctx)):
    return _order_form(ctx, {"customer_id": customer, "q": q}, {})


@router.post("/orders/new")
async def order_create(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    lines = [{"product_id": p, "quantity": q} for p, q in zip(_list(f.get("product_ids")), _list(f.get("quantities"))) if p]
    data = {"id": f.get("id"), "customer_id": f.get("customer_id"), "prescription_id": f.get("prescription_id") or None,
            "lines": lines, "promised_date": f.get("promised_date"), "notes": f.get("notes"),
            "payment": {"method": f.get("method"), "amount": f.get("amount"), "tendered": f.get("tendered"),
                        "reference": f.get("reference")}}
    try:
        o = optical.create_order(ctx.db, ctx.actor, data)
    except Invalid as e:
        ctx.db.rollback()
        return _order_form(ctx, f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/orders/{o.id}", ctx.t("opt.order_saved"))


def _order_page(ctx: Ctx, order_id, errors: dict | None = None, values: dict | None = None, status_code: int = 200):
    v = optical.view(ctx.db, ctx.actor, order_id)
    can_remake = (ctx.actor.has(*optical.MANAGE) and not ctx.actor.is_admin and v.order.status in optical.REMAKE_FROM)
    items = optical.remake_items(ctx.db, ctx.actor, v.order, v.sale) if can_remake else []
    return render(ctx, "optical/order.html", status_code=status_code, v=v, errors=errors or {}, values=values or {},
                  shift=shifts.current(ctx.db, ctx.actor), methods=pos.METHODS, fmt=optical.fmt_power,
                  flow=optical.FLOW, labs=optical.labs(ctx.db, ctx.actor), today=optical.today(),
                  can_remake=can_remake, remake_items=items, remake_id=(values or {}).get("remake_new_id") or str(uuid.uuid4()))


@router.get("/orders/{order_id}")
def order_detail(order_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return _order_page(ctx, order_id)


@router.post("/orders/{order_id}/status")
async def order_status(order_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        o = optical.set_status(ctx.db, ctx.actor, order_id, str(f.get("status") or ""))
    except Invalid as e:
        ctx.db.rollback()
        return _order_page(ctx, order_id, e.errors, status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/orders/{order_id}", ctx.t("opt.status_saved", status=ctx.t("ost." + o.status)))


@router.post("/orders/{order_id}/lab")
async def order_lab(order_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        optical.update_lab_job(ctx.db, ctx.actor, order_id, f)
    except Invalid as e:
        ctx.db.rollback()
        return _order_page(ctx, order_id, e.errors, values=f, status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/orders/{order_id}#lab", ctx.t("opt.lab_saved"))


# ── Remakes / warranty ────────────────────────────────────────────────────
@router.post("/orders/{order_id}/remakes")
async def remake_create(order_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    lines = [{"product_id": p, "quantity": q} for p, q in zip(_list(f.get("product_ids")), _list(f.get("quantities")))]
    data = {"id": f.get("remake_new_id"), "kind": f.get("kind"), "reason": f.get("remake_reason"), "lines": lines}
    try:
        r = optical.create_remake(ctx.db, ctx.actor, order_id, data)
    except Invalid as e:
        ctx.db.rollback()
        errors = {("remake_reason" if k == "reason" else k): val for k, val in e.errors.items()}
        return _order_page(ctx, order_id, errors, values=f, status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/remakes/{r.id}", ctx.t("remake.saved"))


def _remake_page(ctx: Ctx, remake_id, errors: dict | None = None, values: dict | None = None, status_code: int = 200):
    v = optical.remake_view(ctx.db, ctx.actor, remake_id)
    return render(ctx, "optical/remake.html", status_code=status_code, v=v, r=v.row.remake, errors=errors or {},
                  values=values or {}, labs=optical.labs(ctx.db, ctx.actor), today=optical.today(),
                  flow=optical.REMAKE_FLOW, fmt=optical.fmt_power)


@router.get("/remakes/{remake_id}")
def remake_detail(remake_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    return _remake_page(ctx, remake_id)


@router.post("/remakes/{remake_id}/status")
async def remake_status(remake_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        r = optical.set_remake_status(ctx.db, ctx.actor, remake_id, str(f.get("status") or ""))
    except Invalid as e:
        ctx.db.rollback()
        return _remake_page(ctx, remake_id, e.errors, status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/remakes/{remake_id}", ctx.t("opt.status_saved", status=ctx.t("rst." + r.status)))


@router.post("/remakes/{remake_id}/lab")
async def remake_lab(remake_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        optical.update_remake_lab(ctx.db, ctx.actor, remake_id, f)
    except Invalid as e:
        ctx.db.rollback()
        return _remake_page(ctx, remake_id, e.errors, values=f, status_code=422)
    ctx.db.commit()
    return redirect(ctx, f"/remakes/{remake_id}#lab", ctx.t("opt.lab_saved"))


# ── Labs ──────────────────────────────────────────────────────────────────
def _labs_page(ctx: Ctx, errors: dict | None = None, values: dict | None = None, edit_id=None, status_code: int = 200):
    ctx.actor.require(*optical.MANAGE)
    return render(ctx, "optical/labs.html", status_code=status_code, stats=optical.lab_stats(ctx.db, ctx.actor),
                  errors=errors or {}, values=values or {}, edit_id=edit_id)


@router.get("/labs")
def lab_list(ctx: Ctx = Depends(user_ctx)):
    optical.require(ctx.db, ctx.actor)
    return _labs_page(ctx)


@router.post("/labs")
async def lab_save(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    f["active"] = "active" in f or not f.get("id")
    try:
        lab_id = uuid.UUID(f["id"]) if f.get("id") else None
    except ValueError:
        lab_id = None
    try:
        optical.save_lab(ctx.db, ctx.actor, lab_id, f)
    except Invalid as e:
        ctx.db.rollback()
        return _labs_page(ctx, e.errors, f, lab_id, 422)
    ctx.db.commit()
    return redirect(ctx, "/labs", ctx.t("common.saved"))


@router.post("/orders/{order_id}/pay")
async def order_pay(order_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        p = optical.pay(ctx.db, ctx.actor, order_id, f)
    except Invalid as e:
        ctx.db.rollback()
        return _order_page(ctx, order_id, e.errors, f, 422)
    ctx.db.commit()
    change = (p.tendered - p.amount) if p.tendered else 0
    msg = ctx.t("opt.paid_msg", amount=f"Rp {p.amount:,}".replace(",", "."))
    if change:
        msg += " " + ctx.t("opt.change", amount=f"Rp {change:,}".replace(",", "."))
    return redirect(ctx, f"/orders/{order_id}", msg)


@router.post("/orders/{order_id}/cancel")
async def order_cancel(order_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        optical.cancel_order(ctx.db, ctx.actor, order_id, str(f.get("reason") or ""))
    except Invalid as e:
        ctx.db.rollback()
        return _order_page(ctx, order_id, e.errors, f, 422)
    ctx.db.commit()
    return redirect(ctx, f"/orders/{order_id}", ctx.t("opt.cancelled"))


@router.get("/orders/{order_id}/sheet")
def order_sheet(order_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    v = optical.view(ctx.db, ctx.actor, order_id)
    return render(ctx, "optical/sheet.html", v=v, fmt=optical.fmt_power)
