"""Installable app + offline POS: the service worker (/sw.js) and the web app manifest."""
import hashlib
import json
from functools import lru_cache

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response

from ..web import ROOT, Ctx, asset, optional_ctx

router = APIRouter()

# Files the cashier screen needs to start without internet. Product photos are added by the POS page itself.
CORE = ["css/app.css", "js/app.js", "js/outbox.js", "js/pos.js", "js/escpos.js",
        "vendor/htmx.min.js", "vendor/alpine.min.js", "img/icon.svg"]


@lru_cache(maxsize=1)
def static_version() -> str:
    """One hash over every static file: any release that changes a file gets a new cache name."""
    h = hashlib.sha256()
    for p in sorted((ROOT / "static").rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(ROOT)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


@router.get("/sw.js", include_in_schema=False)
def service_worker(ctx: Ctx = Depends(optional_ctx)):
    src = (ROOT / "static" / "js" / "sw.js").read_text(encoding="utf-8")
    text = {"title": ctx.t("offline.title"), "body": ctx.t("offline.body"), "open_pos": ctx.t("offline.open_pos")}
    body = (src.replace("'__VERSION__'", json.dumps(static_version()))
               .replace("__CORE__", json.dumps([asset(p) for p in CORE]))
               .replace("__TEXT__", json.dumps(text, ensure_ascii=False)))
    # Never cached by the browser's HTTP cache: a new release must reach the tablet on its next visit.
    return Response(body, media_type="text/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/manifest.webmanifest", include_in_schema=False)
def manifest(ctx: Ctx = Depends(optional_ctx)):
    return JSONResponse({
        "name": ctx.t("app.name"), "short_name": ctx.t("app.name"), "lang": ctx.lang,
        "start_url": "/pos", "scope": "/", "display": "standalone", "orientation": "any",
        "background_color": "#f8fafc", "theme_color": "#6236f5",
        "icons": [
            {"src": asset("img/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": asset("img/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": asset("img/icon-512-maskable.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            {"src": asset("img/icon.svg"), "sizes": "any", "type": "image/svg+xml"},
        ],
    }, media_type="application/manifest+json")
