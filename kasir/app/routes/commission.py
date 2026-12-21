"""Staff commission page (owners and managers)."""
import uuid

from fastapi import APIRouter, Depends

from ..actor import Invalid
from ..models import User
from ..services import branches, commission
from ..web import Ctx, render, user_ctx

router = APIRouter()


@router.get("/commission")
def commission_page(start: str = "", end: str = "", branch: str = "", user: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*commission.MANAGE)
    mine = branches.visible(ctx.db, ctx.actor)
    chosen = next((b for b in mine if str(b.id) == branch), None)
    errors = {}
    try:
        s, e = commission.period(start or None, end or None)
    except Invalid as exc:
        errors = exc.errors
        s, e = commission.period(None, None)
    rows = commission.report(ctx.db, ctx.actor, s, e, chosen.id if chosen else None)
    person, sales = None, []
    try:
        uid = uuid.UUID(user) if user else None
    except ValueError:
        uid = None
    if uid and any(r.user_id == uid for r in rows):
        person = ctx.db.get(User, uid)
        sales = commission.detail(ctx.db, ctx.actor, uid, s, e, chosen.id if chosen else None)
    return render(ctx, "commission.html", rows=rows, start=s, end=e, branches=mine, branch=chosen, person=person,
                  sales=sales, errors=errors, total=sum(r.commission for r in rows))
