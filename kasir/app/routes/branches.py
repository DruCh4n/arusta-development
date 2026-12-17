"""Branches pages."""
import uuid

from fastapi import APIRouter, Depends, Request

from ..actor import Invalid
from ..services import branches
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter(prefix="/branches")


@router.get("")
def index(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner", "manager")
    return render(ctx, "branches/index.html", branches=branches.visible(ctx.db, ctx.actor))


@router.get("/new")
def new(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner")
    return render(ctx, "branches/form.html", branch=None, values={"radius_m": 100, "active": True}, errors={})


@router.post("/new")
async def create(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    f["active"] = "active" in f
    try:
        branches.create(ctx.db, ctx.actor, f)
    except Invalid as e:
        return render(ctx, "branches/form.html", status_code=422, branch=None, values=f, errors=e.errors)
    ctx.db.commit()
    return redirect(ctx, "/branches", ctx.t("common.saved"))


@router.get("/{branch_id}")
def edit(branch_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner")
    b = branches.get(ctx.db, ctx.actor, branch_id)
    values = {k: getattr(b, k) for k in branches.FIELDS}
    return render(ctx, "branches/form.html", branch=b, values=values, errors={})


@router.post("/{branch_id}")
async def update(branch_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    f["active"] = "active" in f
    try:
        branches.update(ctx.db, ctx.actor, branch_id, f)
    except Invalid as e:
        b = branches.get(ctx.db, ctx.actor, branch_id)
        return render(ctx, "branches/form.html", status_code=422, branch=b, values=f, errors=e.errors)
    ctx.db.commit()
    return redirect(ctx, "/branches", ctx.t("common.saved"))
