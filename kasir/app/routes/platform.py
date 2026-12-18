"""Platform admin: companies (stats, plan, exempt, suspend), support mode, invoices to confirm, plans, bank details.

Everything that changes billing goes through SECURITY DEFINER functions that check the admin's session token.
"""
import uuid

from fastapi import APIRouter, Depends, Request

from ..actor import Invalid, NotFound
from ..security import token_hash
from ..services import billing, companies
from ..web import SESSION_COOKIE, Ctx, admin_ctx, form_dict, redirect, render

router = APIRouter()
BIZ = ("general", "coffee", "restaurant", "optical")


def _h(ctx: Ctx) -> str:
    return token_hash(ctx.request.cookies.get(SESSION_COOKIE, ""))


def _outside(ctx: Ctx) -> Ctx:
    """Platform pages are used outside support mode (leave it first)."""
    if ctx.actor.company_id is not None:
        raise NotFound()
    return ctx


def platform_ctx(ctx: Ctx = Depends(admin_ctx)) -> Ctx:
    return _outside(ctx)


@router.get("/platform")
def index(status: str = "", ctx: Ctx = Depends(platform_ctx)):
    rows = billing.admin_companies(ctx.db, ctx.actor, _h(ctx))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["sub"].state] = counts.get(r["sub"].state, 0) + 1
    claims = sum(r["claims"] for r in rows)
    if status:
        rows = [r for r in rows if r["sub"].state == status]
    return render(ctx, "platform/index.html", companies=rows, counts=counts, status=status, claims=claims)


@router.get("/platform/companies/new")
def new(ctx: Ctx = Depends(platform_ctx)):
    return render(ctx, "platform/new.html", values={"business_type": "general"}, errors={}, biz=BIZ)


@router.post("/platform/companies/new")
async def create(request: Request, ctx: Ctx = Depends(platform_ctx)):
    f = await form_dict(request)
    try:
        cid = companies.create_company(ctx.db, ctx.actor, name=f.get("name", ""), code=f.get("code", ""),
                                       owner_name=f.get("owner_name", ""), owner_email=f.get("owner_email", ""),
                                       owner_password=f.get("owner_password", ""), branch_name=f.get("branch_name", ""),
                                       branch_code=f.get("branch_code", ""),
                                       business_type=f.get("business_type") if f.get("business_type") in BIZ else "general")
    except Invalid as e:
        f.pop("owner_password", None)
        return render(ctx, "platform/new.html", status_code=422, values=f, errors=e.errors, biz=BIZ)
    ctx.db.commit()
    return redirect(ctx, f"/platform/companies/{cid}", ctx.t("common.saved"))


def _company(ctx: Ctx, company_id: uuid.UUID) -> dict:
    row = next((c for c in billing.admin_companies(ctx.db, ctx.actor, _h(ctx)) if c["id"] == company_id), None)
    if row is None:
        raise NotFound()
    return row


@router.get("/platform/companies/{company_id}")
def company(company_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    return render(ctx, "platform/company.html", c=_company(ctx, company_id), plans=billing.plans(ctx.db),
                  invoices=billing.admin_invoices(ctx.db, ctx.actor, _h(ctx), company_id))


@router.post("/platform/companies/{company_id}")
async def company_update(company_id: uuid.UUID, request: Request, ctx: Ctx = Depends(platform_ctx)):
    f = await form_dict(request)
    try:
        billing.admin_update_company(ctx.db, ctx.actor, _h(ctx), company_id, f)
    except Invalid:
        return redirect(ctx, f"/platform/companies/{company_id}", ctx.t("err.form"), "error")
    ctx.db.commit()
    return redirect(ctx, f"/platform/companies/{company_id}", ctx.t("common.saved"))


@router.post("/platform/companies/{company_id}/support")
def support_enter(company_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    billing.enter_support(ctx.db, ctx.actor, _h(ctx), company_id)
    ctx.db.commit()
    return redirect(ctx, "/dashboard")


@router.post("/support/exit")
def support_exit(ctx: Ctx = Depends(admin_ctx)):
    cid = ctx.actor.company_id
    billing.exit_support(ctx.db, ctx.actor, _h(ctx))
    ctx.db.commit()
    return redirect(ctx, f"/platform/companies/{cid}" if cid else "/platform")


@router.get("/platform/invoices")
def invoices(ctx: Ctx = Depends(platform_ctx)):
    return render(ctx, "platform/invoices.html", invoices=billing.admin_invoices(ctx.db, ctx.actor, _h(ctx)))


@router.post("/platform/invoices/{invoice_id}/{action}")
async def invoice_action(invoice_id: uuid.UUID, action: str, request: Request, ctx: Ctx = Depends(platform_ctx)):
    f = await form_dict(request)
    back = f.get("back") if str(f.get("back") or "").startswith("/platform") else "/platform/invoices"
    try:
        if action == "confirm":
            billing.confirm(ctx.db, ctx.actor, _h(ctx), invoice_id)
        elif action == "reject":
            billing.reject(ctx.db, ctx.actor, _h(ctx), invoice_id)
        else:
            raise NotFound()
    except Invalid:
        return redirect(ctx, back, ctx.t("err.invoice_state"), "error")
    ctx.db.commit()
    return redirect(ctx, back, ctx.t("plat.confirmed_ok" if action == "confirm" else "plat.rejected_ok"))


@router.get("/platform/plans")
def plans(ctx: Ctx = Depends(platform_ctx)):
    return render(ctx, "platform/plans.html", plans=billing.plans(ctx.db), errors={}, failed=None)


@router.post("/platform/plans/{code}")
async def plan_update(code: str, request: Request, ctx: Ctx = Depends(platform_ctx)):
    f = await form_dict(request)
    try:
        billing.admin_update_plan(ctx.db, ctx.actor, _h(ctx), code, f)
    except Invalid as e:
        return render(ctx, "platform/plans.html", status_code=422, plans=billing.plans(ctx.db), errors=e.errors,
                      failed=code, values=f)
    ctx.db.commit()
    return redirect(ctx, "/platform/plans", ctx.t("common.saved"))


@router.get("/platform/bank")
def bank(ctx: Ctx = Depends(platform_ctx)):
    b = billing.bank(ctx.db)
    return render(ctx, "platform/bank.html", values={k: getattr(b, k) for k in ("bank_name", "account_no", "account_holder", "note")},
                  errors={}, updated_at=b.updated_at)


@router.post("/platform/bank")
async def bank_update(request: Request, ctx: Ctx = Depends(platform_ctx)):
    f = await form_dict(request)
    try:
        billing.admin_set_bank(ctx.db, ctx.actor, _h(ctx), f)
    except Invalid as e:
        return render(ctx, "platform/bank.html", status_code=422, values=f, errors=e.errors, updated_at=None)
    ctx.db.commit()
    return redirect(ctx, "/platform/bank", ctx.t("common.saved"))
