"""Discounts above the cashier's limit: who approved them (owners and managers)."""
from fastapi import APIRouter, Depends

from ..actor import Invalid
from ..services import commission, discounts
from ..web import Ctx, render, user_ctx

router = APIRouter()


@router.get("/discounts")
def discounts_page(start: str = "", end: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*discounts.APPROVERS)
    errors = {}
    try:
        s, e = commission.period(start or None, end or None)
    except Invalid as exc:
        errors = exc.errors
        s, e = commission.period(None, None)
    rows = discounts.report(ctx.db, ctx.actor, s, e)
    c = ctx.company
    return render(ctx, "discounts.html", rows=rows, start=s, end=e, errors=errors,
                  limits={"cashier": c.discount_limit_cashier, "manager": c.discount_limit_manager})
