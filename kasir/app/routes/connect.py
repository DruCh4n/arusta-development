"""/connect: a QR code to open this app on a phone.

With `docker compose --profile phone up` (or scripts/phone.sh) a cloudflared quick tunnel gives the laptop a
temporary public https link. cloudflared reports that link on its metrics port (/quicktunnel); this page reads it
and shows it as a QR code. Without a tunnel it shows how to start one (phones need https for the camera, GPS and
offline mode), and when the app already runs on a real https address it simply shows that address.
"""
import json
import re
import urllib.request

from fastapi import APIRouter, Depends

from ..config import settings
from ..web import Ctx, optional_ctx, render

router = APIRouter()
HOST_RE = re.compile(r"^[a-z0-9-]+\.trycloudflare\.com$")


def tunnel_url() -> str | None:
    """The quick-tunnel link, or None when the tunnel is not running. Never waits more than 1.5 s."""
    if not settings.tunnel_metrics_url:
        return None
    try:
        with urllib.request.urlopen(settings.tunnel_metrics_url.rstrip("/") + "/quicktunnel", timeout=1.5) as r:
            host = str(json.loads(r.read(2048).decode()).get("hostname") or "").strip().lower()
    except (OSError, ValueError):
        return None
    return f"https://{host}" if HOST_RE.match(host) else None


@router.get("/connect")
def connect(ctx: Ctx = Depends(optional_ctx)):
    here = str(ctx.request.base_url).rstrip("/")
    local = ctx.request.url.hostname in ("localhost", "127.0.0.1", "0.0.0.0") or (ctx.request.url.hostname or "").startswith(("192.168.", "10."))
    url = tunnel_url()
    source = "tunnel" if url else None
    if url is None and here.startswith("https://") and not local:
        url, source = here, "here"
    return render(ctx, "connect.html", url=url, source=source, here=here)
