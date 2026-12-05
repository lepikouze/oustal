"""Pages and API of Hello, mounted by the core under /apps/hello. The core checks sign-in and CSRF first."""
from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse

from oustal_sdk import AppContext, context

from . import logic

router = APIRouter()


@router.get("/")
def home(ctx: AppContext = Depends(context)):
    return ctx.render("index.html", greetings=logic.latest(ctx), moods=logic.MOODS, version=logic.VERSION,
                      save_state=ctx.t("app.saved"))


@router.post("/add")
def add(text: str = Form(""), ctx: AppContext = Depends(context)):
    try:
        logic.add(ctx, text)
    except ValueError:
        pass
    return RedirectResponse(ctx.url("/"), status_code=303)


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
