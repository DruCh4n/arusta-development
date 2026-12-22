"""FastAPI application: middleware, error pages, routers."""
import logging
import time

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .actor import Forbidden, NotFound
from .config import settings
from .db import SessionLocal, start_stats
from .i18n import DEFAULT, LANGS, t
from .web import (CSRF_COOKIE, LANG_COOKIE, ROOT, CsrfError, LoginRequired, csrf_protect, ensure_csrf_cookie,
                  templates)

log = logging.getLogger("kasir")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="Kasir", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(csrf_protect)])
app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")


CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; media-src 'self' blob:; worker-src 'self'; "
       "manifest-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


@app.middleware("http")
async def request_guard(request: Request, call_next):
    request.state.csrf_token = ensure_csrf_cookie(request)
    stats = start_stats()
    t0 = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - t0) * 1000
    response.headers["X-Query-Count"] = str(stats.count)
    response.headers["Server-Timing"] = f"db;desc=\"{stats.count} queries\";dur={stats.seconds * 1000:.1f}, app;dur={ms:.1f}"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # Scripts, styles, fonts and data only from Kasir itself. 'unsafe-inline'/'unsafe-eval' are needed by Alpine.js
    # and the small page scripts; the rest still blocks loading code from, or sending data to, any other site.
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("Permissions-Policy", "camera=(self), geolocation=(self), microphone=(), payment=(), usb=(self), serial=(self)")
    if settings.production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if getattr(request.state, "new_csrf", None):
        response.set_cookie(CSRF_COOKIE, request.state.new_csrf, max_age=60 * 60 * 24 * 30, path="/",
                            samesite="lax", secure=settings.production)
    if not request.url.path.startswith("/static"):
        log.info("%s %s %s %.0fms %dq", request.method, request.url.path, response.status_code, ms, stats.count)
    return response


def _lang(request: Request) -> str:
    v = request.cookies.get(LANG_COOKIE) or DEFAULT
    return v if v in LANGS else DEFAULT


def _error(request: Request, code: int, kind: str) -> HTMLResponse:
    lang = _lang(request)
    return templates.TemplateResponse(request, "error.html", {
        "request": request, "code": code, "lang": lang, "t": lambda k, **kw: t(k, lang, **kw),
        "title": t(f"error.{kind}_title", lang), "text": t(f"error.{kind}_text", lang),
    }, status_code=code)


@app.exception_handler(LoginRequired)
async def _login_required(request: Request, exc: LoginRequired):
    nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    url = f"/login?next={nxt}" if request.method == "GET" else "/login"
    if request.headers.get("HX-Request") == "true":
        return HTMLResponse("", status_code=204, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


@app.exception_handler(Forbidden)
async def _forbidden(request: Request, exc: Forbidden):
    return _error(request, 403, "403")


@app.exception_handler(NotFound)
async def _not_found(request: Request, exc: NotFound):
    return _error(request, 404, "404")


@app.exception_handler(CsrfError)
async def _csrf(request: Request, exc: CsrfError):
    lang = _lang(request)
    if request.headers.get("HX-Request") == "true":
        return HTMLResponse(t("err.csrf", lang), status_code=403)
    return HTMLResponse(f"<p style='font-family:sans-serif;padding:2rem'>{t('err.csrf', lang)}</p>", status_code=403)


@app.exception_handler(StarletteHTTPException)
async def _http(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return _error(request, 404, "404")
    return HTMLResponse(str(exc.detail), status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _validation(request: Request, exc: RequestValidationError):
    return _error(request, 404, "404") if request.method == "GET" else HTMLResponse("Bad request", status_code=400)


@app.exception_handler(Exception)
async def _crash(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return _error(request, 500, "500")


@app.get("/healthz", include_in_schema=False)
def healthz():
    with SessionLocal() as db:
        db.execute(text("select 1"))
    return JSONResponse({"ok": True})


from .routes import (account, attendance, billing, branches, catalog, commission, connect, dashboard, discounts, export, optical, platform, pos, purchasing, pwa,  # noqa: E402
                     reminders, reports, signup, stock, users)

for r in (export.router, account.router, dashboard.router, branches.router, users.router, catalog.router, pos.router, stock.router, platform.router, pwa.router, attendance.router, reports.router,
          billing.router, signup.router, optical.router, reminders.router, commission.router, connect.router, discounts.router, purchasing.router):
    app.include_router(r)
