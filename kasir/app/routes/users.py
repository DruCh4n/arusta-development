"""Users pages."""
import uuid

from fastapi import APIRouter, Depends, Request

from ..actor import MANAGEABLE, Forbidden, Invalid
from ..services import branches, users
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter(prefix="/users")


def _form(ctx: Ctx, user, values: dict, errors: dict, status_code: int = 200):
    return render(ctx, "users/form.html", status_code=status_code, user=user, values=values, errors=errors,
                  roles=sorted(MANAGEABLE.get(ctx.actor.effective_role, set()), key=["owner", "manager", "cashier", "staff"].index),
                  branches=branches.visible(ctx.db, ctx.actor, active_only=False))


@router.get("")
def index(ctx: Ctx = Depends(user_ctx)):
    rows = users.visible(ctx.db, ctx.actor)
    names = {b.id: b.name for b in branches.visible(ctx.db, ctx.actor)}
    return render(ctx, "users/index.html", users=rows, branch_names=names,
                  can_edit=lambda u: users.can_edit(ctx.actor, u))


@router.get("/new")
def new(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner", "manager")
    return _form(ctx, None, {"role": "cashier", "active": True, "lang": "id", "branch_ids": []}, {})


def _values(f: dict) -> dict:
    f["active"] = "active" in f
    f["branch_ids"] = f.get("branch_ids") or []
    return f


@router.post("/new")
async def create(request: Request, ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner", "manager")
    f = _values(await form_dict(request))
    try:
        users.create(ctx.db, ctx.actor, f)
    except Invalid as e:
        return _form(ctx, None, f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, "/users", ctx.t("common.saved"))


@router.get("/{user_id}")
def edit(user_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    u = users.get(ctx.db, ctx.actor, user_id)
    if not users.can_edit(ctx.actor, u):
        raise Forbidden()
    values = {"name": u.name, "role": u.role, "email": u.email or "", "username": u.username or "",
              "active": u.active, "lang": u.lang, "branch_ids": [str(b) for b in u.branch_ids]}
    return _form(ctx, u, values, {})


@router.post("/{user_id}")
async def update(user_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = _values(await form_dict(request))
    try:
        users.update(ctx.db, ctx.actor, user_id, f)
    except Invalid as e:
        return _form(ctx, users.get(ctx.db, ctx.actor, user_id), f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, "/users", ctx.t("common.saved"))
