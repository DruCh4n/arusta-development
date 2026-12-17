"""Platform admin: the list of companies and creating one. (Support mode and billing come in phase 8.)"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from ..actor import Invalid
from ..security import token_hash
from ..services import companies
from ..web import SESSION_COOKIE, Ctx, admin_ctx, form_dict, redirect, render

router = APIRouter(prefix="/platform")
BIZ = ("general", "coffee", "restaurant", "optical")


def _list(ctx: Ctx):
    return ctx.db.execute(text("select * from platform_list_companies(:h)"),
                          {"h": token_hash(ctx.request.cookies.get(SESSION_COOKIE, ""))}).mappings().all()


@router.get("")
def index(ctx: Ctx = Depends(admin_ctx)):
    return render(ctx, "platform/index.html", companies=_list(ctx))


@router.get("/companies/new")
def new(ctx: Ctx = Depends(admin_ctx)):
    return render(ctx, "platform/new.html", values={"business_type": "general"}, errors={}, biz=BIZ)


@router.post("/companies/new")
async def create(request: Request, ctx: Ctx = Depends(admin_ctx)):
    f = await form_dict(request)
    try:
        companies.create_company(ctx.db, ctx.actor, name=f.get("name", ""), code=f.get("code", ""),
                                 owner_name=f.get("owner_name", ""), owner_email=f.get("owner_email", ""),
                                 owner_password=f.get("owner_password", ""), branch_name=f.get("branch_name", ""),
                                 branch_code=f.get("branch_code", ""),
                                 business_type=f.get("business_type") if f.get("business_type") in BIZ else "general")
    except Invalid as e:
        f.pop("owner_password", None)
        return render(ctx, "platform/new.html", status_code=422, values=f, errors=e.errors, biz=BIZ)
    ctx.db.commit()
    return redirect(ctx, "/platform", ctx.t("common.saved"))
