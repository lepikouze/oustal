"""Settings → Models (administrator), like the reference app's model settings, in four tabs:

- **Connections**: the providers (cards with Test / Choose models / Refresh models / Enabled / Delete) and the
  "Add a provider" dialog;
- **Defaults**: the household's chat model, the model for titles and other small jobs, the model preselected for AI
  tasks (each person still picks their own default and a model per conversation);
- **Custom models**: a name, a base model and instructions, offered in the model selectors;
- **Local models**: the models of an Ollama provider (installed, download by name, delete).
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import web
from ..ai import ollama, providers
from ..auth import Redirect, admin, core_of
from ..db import all_, one
from ..llm import LLMError

router = APIRouter()
SUBS = ("connections", "defaults", "custom", "local")


def _back(sub="connections", anchor=""):
    return f"/admin?tab=models&sub={sub}" + (f"#{anchor}" if anchor else "")


def page_data(core, conn, request, sub):
    if sub not in SUBS:
        raise HTTPException(404)
    provs = providers.all_providers(core, conn)
    overrides = providers.vision_overrides(conn)
    for p in provs:
        p["masked"] = providers.masked(core, p)
        p["vision"] = {m["id"]: providers.model_vision(conn, p["id"], m, overrides) for m in p["catalogue"]}
    out = {"sub": sub, "subs": SUBS, "providers": provs, "kinds": providers.KINDS}
    if sub == "connections":
        out["queues"] = {p["id"]: core.ai.queue_for(p["url"]).status() for p in provs if p["local"]}
    elif sub == "defaults":
        out["defaults"] = {k: providers.canonical(core, conn, v) for k, v in providers.defaults(conn).items()}
        out["models"] = providers.choices(core, conn, None, with_hermes=False)
        out["direct"] = [m for m in out["models"] if m["kind"] != "custom"]
    elif sub == "custom":
        out["customs"] = providers.custom_models(conn)
        out["bases"] = [m for m in providers.choices(core, conn, None, with_hermes=False) if m["kind"] != "custom"]
        for cm in out["customs"]:
            cm["base"] = providers.canonical(core, conn, cm["base"])
            cm["base_label"] = providers.label_of(core, conn, cm["base"])
            cm["ready"] = cm["base"] in {b["value"] for b in out["bases"]}
    elif sub == "local":
        out["ollamas"] = []
        for p in provs:
            if p["kind"] != "ollama":
                continue
            entry = {"provider": p, "models": [], "error": "", "pulls": core.ai.pulls.get(p["id"])}
            try:
                entry["models"] = ollama.installed(core, p)
            except LLMError as exc:
                entry["error"] = exc.args[0]
            out["ollamas"].append(entry)
        out["other_local"] = [p for p in provs if p["local"] and p["kind"] != "ollama"]
    return out


# --- Connections ------------------------------------------------------------------------------------------------------

@router.post("/admin/providers")
async def provider_create(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    kind = str(data.get("kind", ""))
    try:
        with core.db.tx() as conn:
            pid = providers.create(core, conn, kind, str(data.get("name", "")), str(data.get("base_url", "")),
                                   str(data.get("api_key", "")).strip(),
                                   local=(data.get("local") == "1") if kind == "openai_compatible" else None)
    except providers.ProviderError as exc:
        web.flash(request, exc.args[0], "err")
        raise Redirect(_back())
    try:                                                 # the connection is tested at once (and the models read)
        p = providers.refresh(core, pid)
        web.flash(request, "providers.flash.added", n=p["n_catalogue"])
    except LLMError as exc:
        web.flash(request, "providers.flash.added_err", "err", why=web.translator_for(core, request, user)(exc.args[0]))
    raise Redirect(_back(anchor=f"provider-{pid}"))


@router.post("/admin/providers/{pid}")
async def provider_action(request: Request, pid: int, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action", ""))
    t = web.translator_for(core, request, user)
    with core.db.tx() as conn:
        p = providers.get(core, conn, pid)
        if p is None:
            raise HTTPException(404)
        if action == "toggle":
            providers.update(core, conn, pid, enabled=data.get("enabled") == "1")
            web.flash(request, "flash.saved")
        elif action == "models":
            ids = {m["id"] for m in p["catalogue"]}
            picked = [m for m in data.getlist("models") if m in ids]
            providers.update(core, conn, pid, selected=None if set(picked) == ids else picked)
            ticked = set(data.getlist("vision"))
            # only what differs from what the provider says is kept as the administrator's choice
            providers.set_vision(conn, pid, {m["id"]: m["id"] in ticked for m in p["catalogue"]
                                             if (m["id"] in ticked) != bool(m.get("vision"))})
            web.flash(request, "providers.flash.selected", n=len(picked))
        elif action == "edit":
            try:
                values = {"name": str(data.get("name", "")).strip()[:60] or p["name"],
                          "base_url": providers.normalise_url(str(data.get("base_url", "")))}
            except providers.ProviderError as exc:
                web.flash(request, exc.args[0], "err")
                raise Redirect(_back(anchor=f"provider-{pid}"))
            if str(data.get("api_key", "")).strip():
                values["api_key"] = str(data["api_key"]).strip()
            if p["kind"] == "openai_compatible":
                values["local"] = data.get("local") == "1"
            providers.update(core, conn, pid, **values)
            web.flash(request, "flash.saved")
        elif action == "delete":
            providers.delete(core, conn, pid)
            web.flash(request, "providers.flash.deleted", name=p["name"])
    if action == "delete":
        raise Redirect(_back())
    if action == "test":
        try:
            models = providers.fetch_models(core, p)
            with core.db.tx() as conn:
                providers.update(core, conn, pid, checked_at=time.time(), last_error="")
            web.flash(request, "providers.flash.connected", n=len(models))
        except LLMError as exc:
            with core.db.tx() as conn:
                providers.update(core, conn, pid, checked_at=time.time(), last_error=exc.args[0])
            web.flash(request, exc.args[0], "err")
    elif action == "refresh":
        try:
            p = providers.refresh(core, pid)
            web.flash(request, "providers.flash.refreshed", n=p["n_catalogue"])
        except LLMError as exc:
            web.flash(request, exc.args[0], "err")
    elif action not in ("toggle", "models", "edit"):
        raise HTTPException(400)
    raise Redirect(_back(anchor=f"provider-{pid}"))


# --- Defaults ----------------------------------------------------------------------------------------------------------

@router.post("/admin/models/defaults")
async def defaults_save(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    with core.db.tx() as conn:
        offered = {m["value"]: m for m in providers.choices(core, conn, None, with_hermes=False)}
        values = {}
        for role in providers.DEFAULT_ROLES:
            if role not in data:                       # one card per role, each with its own Save
                continue
            v = str(data.get(role, ""))
            if v and v not in offered:
                raise HTTPException(422)
            if role == "small" and v and offered[v]["kind"] == "custom":
                raise HTTPException(422)
            values[role] = v
        providers.set_defaults(conn, values)
    web.flash(request, "flash.saved")
    raise Redirect(_back("defaults"))


# --- Custom models -------------------------------------------------------------------------------------------------------

def _custom_values(core, conn, data):
    name = str(data.get("name", "")).strip()[:60]
    base = str(data.get("base", ""))
    if not name:
        raise providers.ProviderError("custom.err.name")
    bases = {m["value"] for m in providers.choices(core, conn, None, with_hermes=False) if m["kind"] != "custom"}
    if base not in bases:
        raise providers.ProviderError("custom.err.base")
    return {"name": name, "description": str(data.get("description", "")).strip()[:200], "base": base,
            "system_prompt": str(data.get("system_prompt", "")).strip()[:8000]}


@router.post("/admin/custom-models")
async def custom_create(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    try:
        with core.db.tx() as conn:
            v = _custom_values(core, conn, data)
            if one(conn, "SELECT 1 AS x FROM ai_custom_models WHERE name = ? COLLATE NOCASE", v["name"]):
                raise providers.ProviderError("custom.err.taken")
            now = time.time()
            conn.execute("INSERT INTO ai_custom_models(name, description, base, system_prompt, enabled, created_at, updated_at) "
                         "VALUES (?,?,?,?,1,?,?)", (v["name"], v["description"], v["base"], v["system_prompt"], now, now))
    except providers.ProviderError as exc:
        web.flash(request, exc.args[0], "err")
        raise Redirect(_back("custom"))
    web.flash(request, "custom.flash.created", name=v["name"])
    raise Redirect(_back("custom"))


@router.post("/admin/custom-models/{cid}")
async def custom_action(request: Request, cid: int, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action", "save"))
    # Redirects are raised once the transaction is closed (an exception inside it would roll it back).
    with core.db.tx() as conn:
        cm = one(conn, "SELECT * FROM ai_custom_models WHERE id = ?", cid)
        if not cm:
            raise HTTPException(404)
        if action == "delete":
            conn.execute("DELETE FROM ai_custom_models WHERE id = ?", (cid,))
            web.flash(request, "custom.flash.deleted", name=cm["name"])
        elif action == "toggle":
            conn.execute("UPDATE ai_custom_models SET enabled = ?, updated_at = ? WHERE id = ?",
                         (int(data.get("enabled") == "1"), time.time(), cid))
            web.flash(request, "flash.saved")
        else:
            try:
                v = _custom_values(core, conn, data)
                if any(r["id"] != cid for r in all_(conn, "SELECT id FROM ai_custom_models WHERE name = ? COLLATE NOCASE", v["name"])):
                    raise providers.ProviderError("custom.err.taken")
                conn.execute("UPDATE ai_custom_models SET name = ?, description = ?, base = ?, system_prompt = ?, updated_at = ? "
                             "WHERE id = ?", (v["name"], v["description"], v["base"], v["system_prompt"], time.time(), cid))
                web.flash(request, "flash.saved")
            except providers.ProviderError as exc:
                web.flash(request, exc.args[0], "err")
    raise Redirect(_back("custom"))


# --- Local models (Ollama) -----------------------------------------------------------------------------------------------

@router.post("/admin/local-models/{pid}")
async def local_action(request: Request, pid: int, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    with core.db.tx() as conn:
        p = providers.get(core, conn, pid)
    if p is None or p["kind"] != "ollama":
        raise HTTPException(404)
    action = str(data.get("action", ""))
    name = str(data.get("name", "")).strip()
    try:
        if action == "pull":
            core.ai.pulls.start(core, p, name)
            web.flash(request, "ollama.flash.pulling", name=name)
        elif action == "delete":
            ollama.delete(core, p, name)
            web.flash(request, "ollama.flash.deleted", name=name)
            try:
                providers.refresh(core, pid)
            except LLMError:
                pass
        elif action == "sync":
            providers.refresh(core, pid)
            web.flash(request, "flash.saved")
        else:
            raise HTTPException(400)
    except LLMError as exc:
        web.flash(request, exc.args[0], "err")
    raise Redirect(_back("local"))
