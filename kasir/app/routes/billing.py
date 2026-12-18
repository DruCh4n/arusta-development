"""Owner billing: plan, usage, invoices (make one, see the bank details, "I have paid", cancel)."""
import uuid

from fastapi import APIRouter, Depends, Request

from ..actor import Invalid
from ..services import billing
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter(prefix="/billing")


def _page(ctx: Ctx, errors=None, values=None, status_code=200):
    ctx.actor.require("owner")
    plans = billing.plans(ctx.db)
    sub = billing.subscription(ctx.company)
    return render(ctx, "billing/index.html", status_code=status_code, plans=plans, usage=billing.usage(ctx.db, ctx.actor),
                  invoices=billing.invoices(ctx.db, ctx.actor), current=next((p for p in plans if p.code == sub.plan_code), None),
                  months=billing.MONTHS, factor=billing.FACTOR, errors=errors or {},
                  values=values or {"plan_code": sub.plan_code if sub.state != "trial" else "pro", "months": "1"})


@router.get("")
def index(ctx: Ctx = Depends(user_ctx)):
    return _page(ctx)


@router.post("/invoices")
async def create(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        inv = billing.create_invoice(ctx.db, ctx.actor, f)
    except Invalid as e:
        return _page(ctx, e.errors, f, 422)
    ctx.db.commit()
    return redirect(ctx, f"/billing/invoices/{inv.id}", ctx.t("bill.invoice_made"))


@router.get("/invoices/{invoice_id}")
def show(invoice_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    inv = billing.get_invoice(ctx.db, ctx.actor, invoice_id)
    plan = next(p for p in billing.plans(ctx.db) if p.code == inv.plan_code)
    return render(ctx, "billing/invoice.html", inv=inv, plan=plan, bank=billing.bank(ctx.db), errors={})


@router.post("/invoices/{invoice_id}/claim")
async def claim(invoice_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        billing.claim(ctx.db, ctx.actor, invoice_id, f.get("reference", ""))
    except Invalid as e:
        inv = billing.get_invoice(ctx.db, ctx.actor, invoice_id)
        plan = next(p for p in billing.plans(ctx.db) if p.code == inv.plan_code)
        return render(ctx, "billing/invoice.html", status_code=422, inv=inv, plan=plan, bank=billing.bank(ctx.db), errors=e.errors)
    ctx.db.commit()
    return redirect(ctx, f"/billing/invoices/{invoice_id}", ctx.t("bill.claimed_ok"))


@router.post("/invoices/{invoice_id}/cancel")
def cancel(invoice_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    try:
        billing.cancel(ctx.db, ctx.actor, invoice_id)
    except Invalid:
        return redirect(ctx, f"/billing/invoices/{invoice_id}", ctx.t("err.invoice_state"), "error")
    ctx.db.commit()
    return redirect(ctx, "/billing", ctx.t("bill.cancelled_ok"))
