"""The ASGI application: ``uvicorn --factory oustal.main:factory``. Tests call :func:`create_app` with their own
configuration."""
from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import security, web
from .auth import Redirect, current_user
from .config import Config, StartupError
from .core import Core

HERE = Path(__file__).parent
log = logging.getLogger("oustal")


class SecurityHeaders:
    """Same headers on every response, including errors, static files and app pages."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                names = {k.lower() for k, _ in message["headers"]}
                message["headers"] = list(message["headers"]) + [
                    (k.lower().encode(), v.encode()) for k, v in security.HEADERS.items() if k.lower().encode() not in names]
            await send(message)
        await self.inner(scope, receive, wrapped)


class AppDispatch:
    """Routes ``/apps/<id>/…`` to the loaded app (after the session middleware, before the core routes)."""

    def __init__(self, inner, core_getter):
        self.inner, self.core_getter = inner, core_getter

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "").startswith("/apps/"):
            core = self.core_getter()
            if core is not None and await core.host.dispatch(scope, receive, send):
                return
        await self.inner(scope, receive, send)


async def _background_loop(core, every=60):
    """The core's scheduler, inside the web process (no external worker): every minute, deliver due app reminders
    and the morning summaries whose time has come, and start the apps' periodic jobs that are due (in the worker pool,
    so a long synchronisation never delays a reminder). Both are safe to repeat and survive restarts: what was sent is
    recorded in the database (``reminders_sent``, ``morning_sent``), and missed sends are caught up."""
    from . import morning
    while True:
        await asyncio.sleep(every)
        for name, job in (("reminder delivery", core.host.deliver_due_reminders), ("morning summary", lambda: morning.send_due(core)),
                          ("app jobs", core.host.run_jobs), ("assistant", core.ai.tick), ("AI tasks", core.aitasks.tick)):
            try:
                await asyncio.to_thread(job)
            except Exception:                      # never let the loop die
                log.exception("%s failed", name)


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()
    core = Core(config)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(_background_loop(core, config.loop_seconds)) if config.reminders_loop else None
        yield
        if task:
            task.cancel()
        core.close()

    app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
    app.state.core = core
    core.host.load_all()
    try:
        core.store.seed_bundled()               # a fresh install gets the first-party apps shipped in the image
    except Exception:
        log.exception("bundled apps not installed")

    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    app.add_middleware(AppDispatch, core_getter=lambda: app.state.core)
    app.add_middleware(SessionMiddleware, secret_key=config.session_secret(), session_cookie="oustal",
                       max_age=int(config.session_hours * 3600), same_site="lax", https_only=config.secure_cookies)
    app.add_middleware(SecurityHeaders)

    @app.exception_handler(Redirect)
    async def _redirect(request, exc):
        return RedirectResponse(exc.url, status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith("/api/"):
            from fastapi.responses import JSONResponse
            return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
        try:
            user = current_user(core, request)
        except Exception:
            user = None
        return web.render(core, request, "pages/error.html", user, status=exc.status_code, code=exc.status_code)

    from .routes import account, admin, aitask, apps, auth_routes, chat, mcp, models_admin, news, pages
    for module in (auth_routes, pages, chat, aitask, mcp, apps, account, admin, models_admin, news):
        app.include_router(module.router)
    return app


def factory() -> FastAPI:
    """Entry point for ``uvicorn --factory oustal.main:factory`` (configuration from the environment)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        return create_app(Config.from_env())
    except StartupError as exc:
        log.error("Oustal cannot start. %s", exc)
        print(f"\nOustal cannot start.\n{exc}\n", file=sys.stderr, flush=True)
        raise SystemExit(1)
