"""What's new: an installed app's full user-facing history (its ⋯ menu → "Nouveautés"), which clears the app's "New"
dot for the person who opens it, and "À propos" (Oustal's version, the SDK's, and the core's own news)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

import oustal_sdk

from .. import config, web, whatsnew
from ..appsys import news as news_mod
from ..auth import core_of, signed_in

router = APIRouter()


@router.get("/news/{app_id}")
def app_news(request: Request, app_id: str, user=Depends(signed_in)):
    core = core_of(request)
    loaded = core.host.loaded.get(app_id)
    if loaded is None:
        raise HTTPException(404)
    with core.db.tx() as conn:
        on_page = conn.execute("SELECT 1 FROM user_apps WHERE user_id = ? AND app_id = ?", (user["id"], app_id)).fetchone()
        if not on_page and not user["is_admin"]:
            raise HTTPException(404)
        whatsnew.mark_seen(core, conn, user["id"], app_id)
    t = core.host.translator(app_id, user)
    releases = news_mod.localised(core.store.installed_news(app_id), t.lang)
    return web.render(core, request, "pages/news.html", user, t=t, app=loaded.info(t.lang), app_spec=loaded.spec,
                      app_base=f"/apps/{app_id}", active="app:" + app_id, releases=releases,
                      page_title=t("news.title"))


@router.get("/about")
def about(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    t = web.translator_for(core, request, user)
    with core.db.tx() as conn:
        whatsnew.mark_core_seen(conn, user["id"])
    return web.render(core, request, "pages/about.html", user, t=t, oustal_version=config.VERSION,
                      api_version=oustal_sdk.API_VERSION, build=core.config.build,
                      releases=news_mod.localised(whatsnew.core_news(), t.lang))
