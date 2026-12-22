"""Login (email + password, or company code + username + PIN), logout, language switch."""
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from ..i18n import LANGS
from ..security import sign, unsign
from ..services import auth, users
from ..services.auth import Account
from ..web import (LANG_COOKIE, SESSION_COOKIE, Ctx, client_ip, form_dict, optional_ctx, redirect, render,
                   set_session_cookie)

router = APIRouter()


def _safe_next(nxt: str | None) -> str:
    """Only local paths: never redirect to another site."""
    # Browsers read "\\" as "/", so "/\\evil.com" would leave the site; control characters are never in our paths.
    if (not nxt or not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt
            or any(ord(c) < 32 or ord(c) == 127 for c in nxt) or urlparse(nxt).netloc):
        return "/"
    return nxt


def _home(actor) -> str:
    if actor is None:
        return "/login"
    if actor.is_admin and not actor.company_id:
        return "/platform"
    return "/dashboard"


@router.get("/")
def root(ctx: Ctx = Depends(optional_ctx)):
    return RedirectResponse(_home(ctx.actor), status_code=303)


@router.get("/login")
def login_page(request: Request, next: str = "/", tab: str = "email", ctx: Ctx = Depends(optional_ctx)):
    if ctx.actor is not None:
        return RedirectResponse(_safe_next(next) if next != "/" else _home(ctx.actor), status_code=303)
    return render(ctx, "login.html", next=_safe_next(next), tab="pin" if tab == "pin" else "email", error=None, values={})


def _finish(ctx: Ctx, account: Account, nxt: str):
    token = auth.start_session(ctx.db, account, client_ip(ctx.request), ctx.request.headers.get("user-agent"))
    ctx.db.commit()
    dest = _safe_next(nxt)
    if dest == "/":
        dest = "/platform" if account.kind == "admin" else "/dashboard"
    resp = redirect(ctx, dest)
    set_session_cookie(resp, token)
    return resp


def _fail(ctx: Ctx, result, tab: str, nxt: str, values: dict):
    ctx.db.commit()  # keep the failure count
    msg = ctx.t(result.error, minutes=result.minutes) if result.error == "login.locked" else ctx.t(result.error)
    return render(ctx, "login.html", status_code=400 if result.error == "login.bad" else 429, next=nxt, tab=tab,
                  error=msg, values=values)


def _usable(accounts: list[Account]) -> list[Account]:
    return [a for a in accounts if a.kind == "admin" or a.company_status != "suspended"]


@router.post("/login/email")
async def login_email(request: Request, ctx: Ctx = Depends(optional_ctx)):
    f = await form_dict(request)
    nxt, email = _safe_next(f.get("next")), (f.get("email") or "").strip()
    res = auth.check_email(ctx.db, email, f.get("password") or "")
    if not res.ok:
        return _fail(ctx, res, "email", nxt, {"email": email})
    choices = _usable(res.choices or [])
    if not choices:
        ctx.db.commit()
        return render(ctx, "login.html", status_code=403, next=nxt, tab="email", error=ctx.t("login.suspended"), values={"email": email})
    if len(choices) == 1:
        return _finish(ctx, choices[0], nxt)
    ctx.db.commit()
    token = sign([[a.kind, str(a.id)] for a in choices], "choose")
    return render(ctx, "login_choose.html", choices=choices, token=token, next=nxt)


@router.post("/login/choose")
async def login_choose(request: Request, ctx: Ctx = Depends(optional_ctx)):
    f = await form_dict(request)
    allowed = unsign(f.get("token") or "", "choose", 300) or []
    pick = f.get("pick") or ""
    for kind, ident in allowed:  # type: ignore[misc]
        if f"{kind}:{ident}" == pick:
            import uuid

            acc = Account(kind, uuid.UUID(ident), None, None, None, None, "", "", None, True, None)
            return _finish(ctx, acc, f.get("next") or "/")
    return redirect(ctx, "/login", ctx.t("login.expired"), "error")


@router.post("/login/pin")
async def login_pin(request: Request, ctx: Ctx = Depends(optional_ctx)):
    f = await form_dict(request)
    nxt = _safe_next(f.get("next"))
    code, username = (f.get("company_code") or "").strip().lower(), (f.get("username") or "").strip().lower()
    res = auth.check_pin(ctx.db, code, username, f.get("pin") or "")
    values = {"company_code": code, "username": username}
    if not res.ok:
        return _fail(ctx, res, "pin", nxt, values)
    choices = _usable(res.choices or [])
    if not choices:
        ctx.db.commit()
        return render(ctx, "login.html", status_code=403, next=nxt, tab="pin", error=ctx.t("login.suspended"), values=values)
    return _finish(ctx, choices[0], nxt)


@router.post("/logout")
def logout(ctx: Ctx = Depends(optional_ctx)):
    auth.end_session(ctx.db, ctx.request.cookies.get(SESSION_COOKIE))
    ctx.db.commit()
    resp = redirect(ctx, "/login")
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@router.get("/lang/{code}")
def switch_lang(code: str, ctx: Ctx = Depends(optional_ctx)):
    code = code if code in LANGS else "id"
    if ctx.actor is not None:
        users.set_lang(ctx.db, ctx.actor, code)
        ctx.db.commit()
    ref = ctx.request.headers.get("referer") or "/"
    back = urlparse(ref)
    dest = _safe_next((back.path or "/") + (f"?{back.query}" if back.query else "")) if back.netloc in ("", ctx.request.url.netloc) else "/"
    resp = RedirectResponse(dest, status_code=303)
    resp.set_cookie(LANG_COOKIE, code, max_age=365 * 86400, path="/", samesite="lax")
    return resp
