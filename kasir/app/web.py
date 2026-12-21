"""Shared web plumbing: templates, the per-request context, CSRF, flash messages, redirects."""
import json
import secrets
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from markupsafe import Markup
from sqlalchemy.orm import Session

from .actor import Actor, Forbidden
from .clock import to_wib
from .config import settings
from .db import SessionLocal
from .i18n import DEFAULT, LANGS, t
from .services import auth

ROOT = Path(__file__).parent
SESSION_COOKIE = "kasir_session"
CSRF_COOKIE = "csrftoken"
LANG_COOKIE = "lang"
FLASH_COOKIE = "flash"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

templates = Jinja2Templates(directory=str(ROOT / "templates"))
env = templates.env


# ── Filters / globals ─────────────────────────────────────────────────────
def rupiah(v) -> str:
    """Rp 12.500 (integers, dot as thousands separator)."""
    n = int(v or 0)
    s = f"{abs(n):,}".replace(",", ".")
    return f"-Rp {s}" if n < 0 else f"Rp {s}"


MONTHS = {"id": "Jan Feb Mar Apr Mei Jun Jul Agu Sep Okt Nov Des".split(),
          "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()}


@pass_context
def wib(context, dt, fmt: str = "%d %b %Y %H:%M") -> str:
    """A timestamp in WIB, with month names in the page language."""
    d = to_wib(dt)
    if d is None:
        return ""
    lang = context.get("lang") or DEFAULT
    return d.strftime(fmt.replace("%b", MONTHS.get(lang, MONTHS[DEFAULT])[d.month - 1]))


@lru_cache(maxsize=512)
def _icon_svg(name: str) -> str:
    p = ROOT / "static" / "icons" / f"{name}.svg"
    return p.read_text() if p.exists() else ""


def icon(name: str, cls: str = "h-5 w-5") -> Markup:
    """Inline Heroicons outline SVG (aria-hidden: buttons carry their own labels)."""
    svg = _icon_svg(name)
    return Markup(svg.replace("<svg ", f'<svg class="{cls}" aria-hidden="true" focusable="false" ', 1))


@lru_cache(maxsize=256)
def _asset_version(path: str) -> str:
    import hashlib

    p = ROOT / "static" / path
    return hashlib.sha256(p.read_bytes()).hexdigest()[:10] if p.exists() else "0"


def asset(path: str) -> str:
    """Static URL with ?v=<content hash>, so a new release is never stuck in a cache."""
    return f"/static/{path}?v={_asset_version(path)}"


def dots(v) -> str:
    """12500 -> '12.500' for the Rupiah inputs; anything that is not a whole number is shown as typed."""
    if v is None or v == "":
        return ""
    raw = str(v).replace(".", "")
    return f"{int(raw):,}".replace(",", ".") if raw.isdigit() else str(v)


env.filters["rupiah"] = rupiah
env.filters["dots"] = dots


def qty(v) -> str:
    """Decimal quantity without trailing zeros and never in E-notation: 300.000 -> '300', 18.500 -> '18.5'."""
    from decimal import Decimal

    if v is None:
        return ""
    d = Decimal(v).normalize()
    return format(d, "f")


env.filters["qty"] = qty
env.filters["wib"] = wib


def pct(v) -> str:
    """10 → '10%', 12.50 → '12,5%' (Indonesian decimal comma)."""
    from decimal import Decimal

    try:
        d = Decimal(str(v or 0).replace(",", ".")).normalize()
    except ArithmeticError:
        return str(v)
    txt = format(d.quantize(Decimal(1)) if d == d.to_integral() else d, "f")
    return txt.replace(".", ",") + "%"


env.filters["pct"] = pct
env.globals["icon"] = icon
env.globals["asset"] = asset
env.policies["json.dumps_kwargs"] = {"sort_keys": True, "ensure_ascii": False}


# ── Context ───────────────────────────────────────────────────────────────
@dataclass
class Ctx:
    request: Request
    db: Session
    actor: Actor | None
    lang: str
    csrf_token: str
    company: Any = None
    flash: dict | None = None
    cookies: dict = field(default_factory=dict)

    def t(self, key: str, **kw) -> str:
        return t(key, self.lang, **kw)


class LoginRequired(Exception):
    pass


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()  # anything not committed explicitly is rolled back


def _ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    actor = auth.resolve(db, request.cookies.get(SESSION_COOKIE), client_ip(request))
    lang = request.cookies.get(LANG_COOKIE) or (actor.lang if actor else None) or DEFAULT
    if lang not in LANGS:
        lang = DEFAULT
    ctx = Ctx(request=request, db=db, actor=actor, lang=lang, csrf_token=request.state.csrf_token)
    if actor and actor.company_id:
        from .models import Company

        ctx.company = db.get(Company, actor.company_id)
    raw = request.cookies.get(FLASH_COOKIE)
    if raw:
        from .security import unsign

        ctx.flash = unsign(raw, "flash", 300)  # type: ignore[assignment]
    return ctx


def optional_ctx(ctx: Ctx = Depends(_ctx)) -> Ctx:
    return ctx


def user_ctx(ctx: Ctx = Depends(_ctx)) -> Ctx:
    """A signed-in user (or a platform admin in support mode) inside a company."""
    if ctx.actor is None:
        raise LoginRequired()
    if ctx.actor.company_id is None:
        raise Forbidden()  # a platform admin outside support mode
    if ctx.actor.company_status == "suspended" and not ctx.actor.is_admin:
        raise LoginRequired()
    return ctx


def admin_ctx(ctx: Ctx = Depends(_ctx)) -> Ctx:
    if ctx.actor is None:
        raise LoginRequired()
    if not ctx.actor.is_admin:
        raise Forbidden()
    return ctx


# ── CSRF (double-submit cookie) ───────────────────────────────────────────
class CsrfError(Exception):
    pass


async def csrf_protect(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    cookie = request.cookies.get(CSRF_COOKIE)
    sent = request.headers.get("X-CSRF-Token")
    if not sent:
        ctype = request.headers.get("content-type", "")
        if ctype.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            sent = (await request.form()).get("csrf_token")  # Starlette caches the parsed form
    if not cookie or not sent or not secrets.compare_digest(str(cookie), str(sent)):
        raise CsrfError()


def ensure_csrf_cookie(request: Request) -> str:
    tok = request.cookies.get(CSRF_COOKIE)
    if not tok or len(tok) < 20:
        tok = secrets.token_urlsafe(24)
        request.state.new_csrf = tok
    return tok


# ── Responses ─────────────────────────────────────────────────────────────
def render(ctx: Ctx, name: str, status_code: int = 200, **data) -> HTMLResponse:
    data.update(ctx=ctx, request=ctx.request, actor=ctx.actor, company=ctx.company, lang=ctx.lang,
                csrf_token=ctx.csrf_token, flash=ctx.flash, t=ctx.t)
    if ctx.company is not None and "sub" not in data:
        from .services.billing import subscription

        data["sub"] = subscription(ctx.company)
    resp = templates.TemplateResponse(ctx.request, name, data, status_code=status_code)
    if ctx.flash:
        resp.delete_cookie(FLASH_COOKIE, path="/")
    return resp


def redirect(ctx: Ctx | None, url: str, message: str | None = None, kind: str = "success") -> Response:
    is_htmx = ctx is not None and ctx.request.headers.get("HX-Request") == "true"
    resp: Response = Response(status_code=204, headers={"HX-Redirect": url}) if is_htmx else RedirectResponse(url, status_code=303)
    if message:
        from .security import sign

        resp.set_cookie(FLASH_COOKIE, sign({"kind": kind, "text": message}, "flash"), max_age=300, path="/",
                        httponly=True, samesite="lax", secure=settings.production)
    return resp


def set_session_cookie(resp: Response, token: str) -> None:
    resp.set_cookie(SESSION_COOKIE, token, max_age=settings.session_days * 86400, path="/", httponly=True,
                    samesite="lax", secure=settings.production)


async def form_dict(request: Request) -> dict:
    f = await request.form()
    d: dict = {k: v for k, v in f.items() if not isinstance(v, list)}
    for k in set(f.keys()):
        vals = f.getlist(k)
        if len(vals) > 1 or k.endswith("_ids"):
            d[k] = vals
    return d


def to_json(v) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)
