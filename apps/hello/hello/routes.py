"""Pages and API of Hello, mounted by the core under /apps/hello. The core checks sign-in and CSRF first."""
from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse

from oustal_sdk import AppContext, context

from . import logic

router = APIRouter()


@router.get("/")
def home(ctx: AppContext = Depends(context)):
    return ctx.render("index.html", greetings=logic.latest(ctx), moods=logic.MOODS, version=logic.VERSION,
                      save_state=ctx.t("app.saved"))


@router.post("/add")
def add(text: str = Form(""), mood: str = Form("smile"), due_on: str = Form(""), due_time: str = Form(""),
        ctx: AppContext = Depends(context)):
    try:
        logic.add(ctx, text, mood, due_on, due_time)
    except ValueError:
        pass
    return RedirectResponse(ctx.url("/"), status_code=303)


@router.get("/g/{gid}")
def greeting(gid: int, ctx: AppContext = Depends(context)):
    g = logic.get(ctx, gid)
    if g is None:
        raise HTTPException(404)
    ctx.record_open("greeting", str(gid), g["text"], f"/g/{gid}", ctx.t("hello.recent.detail"))
    return ctx.render("greeting.html", g=g, moods=logic.MOODS, page_title=g["text"])


@router.post("/api/done/{gid}")
def done(gid: int, ctx: AppContext = Depends(context)):
    g = logic.get(ctx, gid)
    if g is None:
        raise HTTPException(404)
    logic.mark_done(ctx, gid)
    return {"message": ctx.t("hello.done", text=g["text"])}


@router.get("/about")
def about(ctx: AppContext = Depends(context)):
    return ctx.render("about.html", version=logic.VERSION, page_title=ctx.t("hello.tab.about"))


@router.get("/api/count")
def api_count(ctx: AppContext = Depends(context)):
    return {"count": logic.count(ctx), "version": logic.VERSION}


@router.post("/api/notify")
def api_notify(ctx: AppContext = Depends(context)):
    """Demo of the core notification service (inbox + Telegram)."""
    ctx.notify(ctx.t("hello.notify.title"), ctx.t("hello.notify.body", n=logic.count(ctx)), "/")
    return {"ok": True}
