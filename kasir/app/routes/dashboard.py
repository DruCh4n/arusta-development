"""Dashboard and audit log."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ..models import Branch, User
from ..services import attendance, audit, branches, stockdocs
from ..web import Ctx, render, user_ctx

router = APIRouter()


@router.get("/dashboard")
def dashboard(ctx: Ctx = Depends(user_ctx)):
    visible = branches.visible(ctx.db, ctx.actor, active_only=True)
    n_users = None
    if ctx.actor.has("owner", "manager"):
        n_users = ctx.db.scalar(select(func.count()).select_from(User).where(User.active))
    low = stockdocs.low_everywhere(ctx.db, ctx.actor) if ctx.actor.has("owner", "manager") else []
    att = attendance.today_counts(ctx.db, ctx.actor)
    return render(ctx, "dashboard.html", n_branches=len(visible), n_users=n_users, low=low, att=att,
                  has_location=all(b.lat is not None for b in visible) if visible else False)


@router.get("/audit")
def audit_page(entity: str = "", page: int = 1, ctx: Ctx = Depends(user_ctx)):
    page = max(1, page)
    rows, total, entities = audit.browse(ctx.db, ctx.actor, entity or None, page)
    pages = max(1, -(-total // 50))
    return render(ctx, "audit.html", rows=rows, total=total, entities=entities, entity=entity, page=page, pages=pages)
