"""Reminders page (optical): eye checks after a year and contact-lens rebuys, sent by hand on WhatsApp."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from ..actor import Invalid
from ..services import reminders
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


@router.get("/reminders")
def reminder_list(kind: str = "eye_check", ctx: Ctx = Depends(user_ctx)):
    lists = reminders.due(ctx.db, ctx.actor)
    if kind not in (*reminders.KINDS, "history"):
        kind = "eye_check"
    history = reminders.recent(ctx.db, ctx.actor) if kind == "history" else []
    return render(ctx, "optical/reminders.html", lists=lists, kind=kind, history=history, today=reminders.optical.today(),
                  message=reminders.message)


@router.post("/reminders/send")
async def reminder_send(request: Request, ctx: Ctx = Depends(user_ctx)):
    """Opened in a new tab: log it, then go straight to WhatsApp with the message filled in."""
    f = await form_dict(request)
    try:
        _, url = reminders.handle(ctx.db, ctx.actor, str(f.get("key") or ""), "sent")
    except Invalid:
        ctx.db.rollback()
        return redirect(ctx, "/reminders", ctx.t("err.reminder_gone"), "error")
    ctx.db.commit()
    return RedirectResponse(url, status_code=303)


@router.post("/reminders/skip")
async def reminder_skip(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    kind = str(f.get("kind") or "eye_check")
    try:
        reminders.handle(ctx.db, ctx.actor, str(f.get("key") or ""), "skipped")
    except Invalid:
        ctx.db.rollback()
        return redirect(ctx, f"/reminders?kind={kind}", ctx.t("err.reminder_gone"), "error")
    ctx.db.commit()
    return redirect(ctx, f"/reminders?kind={kind}", ctx.t("rem.skipped"))


@router.post("/reminders/opt-out")
async def reminder_opt_out(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    kind = str(f.get("kind") or "eye_check")
    c = reminders.set_opt_out(ctx.db, ctx.actor, f.get("customer_id"), True)
    ctx.db.commit()
    return redirect(ctx, f"/reminders?kind={kind}", ctx.t("rem.opted_out", name=c.name))
