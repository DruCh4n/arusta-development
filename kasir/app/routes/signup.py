"""Public self sign-up: a new company with a 14-day trial, then the owner is logged straight in."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ..actor import Invalid
from ..services import auth, companies
from ..web import Ctx, form_dict, optional_ctx, render
from .account import _finish
from .platform import BIZ

router = APIRouter()


@router.get("/signup")
def signup_page(ctx: Ctx = Depends(optional_ctx)):
    if ctx.actor is not None:
        return RedirectResponse("/", status_code=303)
    return render(ctx, "signup.html", values={"business_type": "coffee"}, errors={}, biz=BIZ)


@router.get("/signup/check")
def signup_check(code: str = "", ctx: Ctx = Depends(optional_ctx)):
    return JSONResponse({"ok": companies.code_available(ctx.db, code)}, headers={"Cache-Control": "no-store"})


@router.post("/signup")
async def signup(request: Request, ctx: Ctx = Depends(optional_ctx)):
    f = await form_dict(request)
    biz = f.get("business_type") if f.get("business_type") in BIZ else "general"
    if f.get("website"):  # honeypot filled in: a bot. Pretend nothing happened.
        return RedirectResponse("/login", status_code=303)
    email, password = (f.get("owner_email") or "").strip().lower(), f.get("owner_password") or ""
    try:
        cid = companies.create_company(ctx.db, None, name=f.get("name", ""), code=f.get("code", ""),
                                       owner_name=f.get("owner_name", ""), owner_email=email, owner_password=password,
                                       branch_name=f.get("branch_name", ""), branch_code=f.get("branch_code", ""),
                                       business_type=biz)
    except Invalid as e:
        f.pop("owner_password", None)
        return render(ctx, "signup.html", status_code=422, values=f, errors=e.errors, biz=BIZ)
    ctx.db.commit()
    res = auth.check_email(ctx.db, email, password)
    account = next(a for a in (res.choices or []) if a.company_id == cid)
    return _finish(ctx, account, "/dashboard?welcome=1")
