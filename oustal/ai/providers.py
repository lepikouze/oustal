"""Model providers (Settings → Models → Connections): where the models come from.

A provider is a row of ``ai_providers``: a kind (OpenRouter, OpenAI, Anthropic, Google Gemini, Ollama, DeepSeek,
Mistral or any OpenAI-compatible server), a display name, a base URL (the kind's default when empty), an API key
sealed with the core's key, whether it is enabled, its model catalogue (read from the provider) and the models
selected for the chat (all of them while ``selected`` is NULL).

Three protocol families do the talking (``oustal.ai.protocols``): OpenAI Chat Completions (OpenAI, OpenRouter,
DeepSeek, Mistral, Ollama's ``/v1``, llama.cpp, vLLM, LM Studio…), Anthropic Messages and Google Gemini.

**Local or cloud.** A *local* provider (Ollama, or an OpenAI-compatible server marked "on the home network") is a
machine of the house: its requests wait in the single inference queue of its base URL (one at a time, decision 5).
Cloud providers skip the queue, with a small limit of simultaneous requests each.

**Model references.** What a conversation, an AI task or a person's default stores: ``p<provider id>:<model id>``
(the model id may contain ``:`` or ``/``), ``c<id>`` for a custom model (Settings → Models → Custom models), or
``hermes``. A bare model id (written before providers existed) is still understood: the first enabled provider
offering it.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

import httpx

from ..db import all_, get_setting, one, set_setting
from ..llm import LLMError

# kind -> metadata. ``family`` picks the protocol; ``default_url`` is used when the base URL is left empty.
KINDS = {
    "openrouter": {"label": "OpenRouter", "family": "openai", "default_url": "https://openrouter.ai/api/v1",
                   "key_url": "https://openrouter.ai/keys", "key_hint": "sk-or-…", "local": False, "hint": "kinds.openrouter"},
    "openai": {"label": "OpenAI", "family": "openai", "default_url": "https://api.openai.com/v1",
               "key_url": "https://platform.openai.com/api-keys", "key_hint": "sk-…", "local": False},
    "anthropic": {"label": "Anthropic", "family": "anthropic", "default_url": "https://api.anthropic.com/v1",
                  "key_url": "https://console.anthropic.com/settings/keys", "key_hint": "sk-ant-…", "local": False},
    "gemini": {"label": "Google Gemini", "family": "gemini", "default_url": "https://generativelanguage.googleapis.com/v1beta",
               "key_url": "https://aistudio.google.com/apikey", "key_hint": "AIza…", "local": False},
    "ollama": {"label": "Ollama", "family": "openai", "default_url": "http://localhost:11434/v1",
               "key_url": "https://ollama.com", "key_hint": "", "local": True, "keyless": True, "hint": "kinds.ollama"},
    "deepseek": {"label": "DeepSeek", "family": "openai", "default_url": "https://api.deepseek.com/v1",
                 "key_url": "https://platform.deepseek.com/api_keys", "key_hint": "sk-…", "local": False},
    "mistral": {"label": "Mistral", "family": "openai", "default_url": "https://api.mistral.ai/v1",
                "key_url": "https://console.mistral.ai/api-keys", "key_hint": "", "local": False},
    "openai_compatible": {"label": "OpenAI-compatible", "family": "openai", "default_url": "", "key_url": "",
                          "key_hint": "", "local": True, "hint": "kinds.compatible", "needs_url": True},
}
CLOUD_CONCURRENCY = 3          # simultaneous requests to one cloud provider


class ProviderError(Exception):
    """Carries an i18n key."""


@dataclass
class Target:
    """What a model reference resolves to, ready for a request."""
    ref: str
    kind: str                         # "provider" or "hermes"
    model: str = ""                   # the model id sent to the provider
    label: str = ""                   # what the page shows
    provider: dict = field(default_factory=dict)
    system: str = ""                  # a custom model's instructions
    local: bool = False
    vision: bool = False              # reads pictures (see :func:`vision_of`)

    @property
    def family(self):
        return KINDS.get(self.provider.get("kind"), {}).get("family", "openai") if self.provider else "openai"


def _row(core, r):
    if r is None:
        return None
    r = dict(r)
    r["catalogue"] = json.loads(r.get("catalogue") or "[]")
    r["selected"] = json.loads(r["selected"]) if r.get("selected") is not None else None
    r["has_key"] = bool(r.get("api_key"))
    sealed = r.pop("api_key", "")
    r["_sealed"] = sealed
    r["local"] = bool(r["local"])
    r["enabled"] = bool(r["enabled"])
    meta = KINDS.get(r["kind"], KINDS["openai_compatible"])
    r["kind_label"] = meta["label"]
    r["family"] = meta["family"]
    r["url"] = r["base_url"] or meta["default_url"]
    ids = [m["id"] for m in r["catalogue"]]
    r["chat_models"] = [m for m in r["catalogue"] if r["selected"] is None or m["id"] in r["selected"]]
    r["n_catalogue"] = len(ids)
    r["n_selected"] = len(r["chat_models"])
    return r


def api_key(core, provider) -> str:
    return core.sealer.unseal(provider.get("_sealed", "")) if provider.get("_sealed") else ""


def masked(core, provider) -> str:
    """``sk-or-…a1b2``: enough to recognise a key, never enough to use it."""
    key = api_key(core, provider)
    if not key:
        return ""
    if len(key) <= 8:
        return "••••"
    head = key[:6] if key.startswith(("sk-", "AIza")) else key[:3]
    return f"{head}…{key[-4:]}"


def all_providers(core, conn=None):
    if conn is None:
        with core.db.tx() as c:
            return all_providers(core, c)
    return [_row(core, r) for r in conn.execute("SELECT * FROM ai_providers ORDER BY position, id").fetchall()]


def get(core, conn, pid):
    return _row(core, conn.execute("SELECT * FROM ai_providers WHERE id = ?", (pid,)).fetchone())


def normalise_url(url):
    url = (url or "").strip().rstrip("/")
    if url and not re.match(r"^https?://[^\s/]+", url):
        raise ProviderError("llm.err.url")
    return url


def create(core, conn, kind, name="", base_url="", key="", local=None, catalogue=None, selected=None, sealed_key=None):
    if kind not in KINDS:
        raise ProviderError("providers.err.kind")
    meta = KINDS[kind]
    base_url = normalise_url(base_url)
    if meta.get("needs_url") and not base_url:
        raise ProviderError("providers.err.url_needed")
    if not meta.get("keyless") and not meta.get("needs_url") and not (key or sealed_key):
        raise ProviderError("providers.err.key_needed")
    name = (name or "").strip()[:60] or (meta["label"] if kind != "openai_compatible" else "Serveur local")
    local = meta["local"] if local is None else bool(local)
    now = time.time()
    position = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM ai_providers").fetchone()[0]
    sealed = sealed_key if sealed_key is not None else (core.sealer.seal(key.strip()) if key and key.strip() else "")
    cur = conn.execute(
        "INSERT INTO ai_providers(name, kind, base_url, api_key, enabled, local, catalogue, selected, position, created_at, updated_at) "
        "VALUES (?,?,?,?,1,?,?,?,?,?,?)",
        (name, kind, base_url, sealed, int(local), json.dumps(catalogue or []),
         json.dumps(selected) if selected is not None else None, position, now, now))
    return cur.lastrowid


def update(core, conn, pid, **values):
    allowed = {"name", "base_url", "enabled", "local", "catalogue", "selected", "checked_at", "last_error"}
    sets, args = [], []
    for k, v in values.items():
        if k == "api_key":
            sets.append("api_key = ?")
            args.append(core.sealer.seal(v) if v else "")
            continue
        if k not in allowed:
            continue
        if k in ("catalogue",):
            v = json.dumps(v)
        elif k == "selected":
            v = json.dumps(v) if v is not None else None
        elif k in ("enabled", "local"):
            v = int(bool(v))
        sets.append(f"{k} = ?")
        args.append(v)
    if not sets:
        return
    sets.append("updated_at = ?")
    args += [time.time(), pid]
    conn.execute(f"UPDATE ai_providers SET {', '.join(sets)} WHERE id = ?", args)


def delete(core, conn, pid):
    conn.execute("DELETE FROM ai_providers WHERE id = ?", (pid,))


# --- Reading a provider's models ------------------------------------------------------------------------------------

def _headers(core, provider):
    key = api_key(core, provider)
    fam = provider["family"]
    if fam == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if fam == "gemini":
        return {"x-goog-api-key": key}
    return {"Authorization": f"Bearer {key}"} if key else {}


def _get(core, url, headers, params=None):
    try:
        with httpx.Client(**core.http_kwargs(timeout=12)) as client:
            r = client.get(url, headers=headers, params=params)
    except httpx.HTTPError:
        raise LLMError("llm.err.unreachable")
    if r.status_code in (401, 403):
        raise LLMError("llm.err.auth")
    if r.status_code != 200:
        raise LLMError("llm.err.status")
    try:
        return r.json()
    except ValueError:
        raise LLMError("llm.err.json")


def fetch_models(core, provider) -> list[dict]:
    """The provider's catalogue: ``[{"id", "name", "context"}]`` sorted by name."""
    url, headers, fam = provider["url"], _headers(core, provider), provider["family"]
    if not url:
        raise LLMError("llm.err.url")
    out = []
    try:
        if fam == "anthropic":
            after = None
            for _ in range(20):
                params = {"limit": 1000}
                if after:
                    params["after_id"] = after
                data = _get(core, url + "/models", headers, params)
                for m in data.get("data") or []:
                    if m.get("id"):
                        out.append({"id": str(m["id"]), "name": str(m.get("display_name") or m["id"]), "context": 0,
                                    "vision": True})
                if not data.get("has_more") or not data.get("last_id"):
                    break
                after = data["last_id"]
        elif fam == "gemini":
            token = None
            for _ in range(20):
                params = {"pageSize": 1000}
                if token:
                    params["pageToken"] = token
                data = _get(core, url + "/models", headers, params)
                for m in data.get("models") or []:
                    methods = m.get("supportedGenerationMethods") or []
                    name = str(m.get("name") or "")
                    if "generateContent" not in methods or not name:
                        continue
                    mid = name.split("/", 1)[1] if name.startswith("models/") else name
                    out.append({"id": mid, "name": str(m.get("displayName") or mid), "context": int(m.get("inputTokenLimit") or 0),
                                "vision": True})
                token = data.get("nextPageToken")
                if not token:
                    break
        else:
            data = _get(core, url + "/models", headers)
            items = data.get("data") if isinstance(data, dict) else data
            for m in items or []:
                if isinstance(m, dict) and m.get("id"):
                    out.append({"id": str(m["id"]), "name": str(m.get("name") or m["id"]),
                                "context": int(m.get("context_length") or m.get("max_context_length") or 0),
                                "vision": _declared_vision(m)})
    except (KeyError, TypeError, AttributeError, ValueError):
        raise LLMError("llm.err.json")
    seen, uniq = set(), []
    for m in out:
        if m["id"] not in seen:
            seen.add(m["id"])
            uniq.append(m)
    return sorted(uniq, key=lambda m: m["name"].lower())


def _declared_vision(m) -> bool | None:
    """Whether an OpenAI-style catalogue entry says the model reads pictures: OpenRouter's
    ``architecture.input_modalities``, a ``capabilities`` list (Ollama, LM Studio…), ``modalities``; None when it says
    nothing (most local servers)."""
    arch = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
    for value in (arch.get("input_modalities"), m.get("input_modalities"), m.get("capabilities"), m.get("modalities")):
        if isinstance(value, dict):
            value = value.get("input") or [k for k, v in value.items() if v]
        if isinstance(value, (list, tuple)):
            return any(str(x).lower() in ("image", "images", "vision") for x in value)
    mod = arch.get("modality") or m.get("modality")
    if isinstance(mod, str) and "->" in mod:
        return "image" in mod.split("->")[0]
    return None


# --- Pictures (chat attachments) ------------------------------------------------------------------------------------

def vision_overrides(conn) -> dict:
    """What the administrator ticked in "Choose models": ``{"p<id>:<model>": bool}``."""
    return get_setting(conn, "ai_vision", {}) or {}


def set_vision(conn, pid, values: dict):
    """Keep the administrator's choice for the models of a provider (``{model id: bool}``)."""
    current = {k: v for k, v in vision_overrides(conn).items() if not k.startswith(f"p{pid}:")}
    for model, on in values.items():
        current[ref_for(pid, model)] = bool(on)
    set_setting(conn, "ai_vision", current)


def model_vision(conn, pid, entry, overrides=None) -> bool:
    """A provider model reads pictures: the administrator's choice, else what the provider says (False when unknown)."""
    overrides = vision_overrides(conn) if overrides is None else overrides
    ref = ref_for(pid, entry["id"])
    if ref in overrides:
        return bool(overrides[ref])
    return bool(entry.get("vision"))


def refresh(core, pid) -> dict:
    """Read the catalogue again and remember it (or the error). Returns the provider."""
    with core.db.tx() as conn:
        p = get(core, conn, pid)
    if p is None:
        raise ProviderError("providers.err.missing")
    try:
        models = fetch_models(core, p)
    except LLMError as exc:
        with core.db.tx() as conn:
            update(core, conn, pid, checked_at=time.time(), last_error=exc.args[0])
        raise
    with core.db.tx() as conn:
        selected = p["selected"]
        if selected is not None:
            ids = {m["id"] for m in models}
            selected = [m for m in selected if m in ids]
        update(core, conn, pid, catalogue=models, selected=selected, checked_at=time.time(), last_error="")
        return get(core, conn, pid)


# --- Custom models ----------------------------------------------------------------------------------------------------

def custom_models(conn, enabled_only=False):
    sql = "SELECT * FROM ai_custom_models" + (" WHERE enabled = 1" if enabled_only else "") + " ORDER BY name COLLATE NOCASE"
    return all_(conn, sql)


# --- Defaults (Settings → Models → Defaults) --------------------------------------------------------------------------

DEFAULT_ROLES = ("chat", "small", "tasks")


def defaults(conn) -> dict:
    d = get_setting(conn, "ai_defaults", {}) or {}
    return {r: d.get(r, "") for r in DEFAULT_ROLES}


def set_defaults(conn, values):
    d = defaults(conn)
    d.update({k: v for k, v in values.items() if k in DEFAULT_ROLES})
    set_setting(conn, "ai_defaults", d)


# --- Model choices and resolution ---------------------------------------------------------------------------------------

def ref_for(pid, model_id):
    return f"p{pid}:{model_id}"


def parse_ref(ref):
    """("provider", pid, model) | ("custom", cid, "") | ("hermes", 0, "") | ("bare", 0, ref) | (None, 0, "")."""
    ref = (ref or "").strip()
    if not ref:
        return None, 0, ""
    if ref == "hermes":
        return "hermes", 0, ""
    m = re.match(r"^p(\d+):(.+)$", ref, re.S)
    if m:
        return "provider", int(m.group(1)), m.group(2)
    m = re.match(r"^c(\d+)$", ref)
    if m:
        return "custom", int(m.group(1)), ""
    return "bare", 0, ref


def choices(core, conn, user=None, with_hermes=True) -> list[dict]:
    """What a person can pick, grouped: ``[{"value", "label", "kind", "group", "group_label", "local"}]``.

    ``kind`` is "local" or "cloud" (a provider's model), "custom" or "hermes"; ``group`` keeps the provider's models
    together (``p<id>``), then "custom", then "hermes"."""
    out = []
    provs = [p for p in all_providers(core, conn) if p["enabled"]]
    overrides = vision_overrides(conn)
    for p in provs:
        for m in p["chat_models"]:
            out.append({"value": ref_for(p["id"], m["id"]), "label": m["name"] or m["id"], "model": m["id"],
                        "kind": "local" if p["local"] else "cloud", "group": f"p{p['id']}", "group_label": p["name"],
                        "local": p["local"], "vision": model_vision(conn, p["id"], m, overrides)})
    vision = {c["value"]: c["vision"] for c in out}
    valid = {c["value"] for c in out}
    for cm in custom_models(conn, enabled_only=True):
        base = _canonical(core, conn, cm["base"], provs)
        if base in valid:
            out.append({"value": f"c{cm['id']}", "label": cm["name"], "model": cm["name"], "kind": "custom", "group": "custom",
                        "group_label": "", "local": False, "description": cm.get("description") or "",
                        "vision": vision.get(base, False)})
    if with_hermes and user is not None:
        from .. import accounts
        hermes = accounts.get_integration(conn, core.sealer, user["id"], "hermes")
        if hermes.get("url"):
            out.append({"value": "hermes", "label": "Hermes", "model": "hermes", "kind": "hermes", "group": "hermes",
                        "group_label": "", "local": False, "vision": False})
    return out


def _canonical(core, conn, ref, provs=None):
    """A reference written as ``p<id>:<model>``: bare model ids (older data) are looked up in the providers."""
    kind, pid, model = parse_ref(ref)
    if kind != "bare":
        return ref
    for p in provs if provs is not None else [p for p in all_providers(core, conn) if p["enabled"]]:
        if any(m["id"] == model for m in p["chat_models"]):
            return ref_for(p["id"], model)
    return ref


def canonical(core, conn, ref):
    return _canonical(core, conn, ref)


def default_for(core, conn, user, values=None) -> str:
    """The person's default, else the household's chat default, else the first model offered."""
    values = values if values is not None else [c["value"] for c in choices(core, conn, user)]
    mine = canonical(core, conn, ((user or {}).get("settings") or {}).get("default_model") or "")
    if mine in values:
        return mine
    house = canonical(core, conn, defaults(conn)["chat"])
    if house in values:
        return house
    return values[0] if values else ""


def resolve(core, conn, ref, user=None) -> Target | None:
    """The target of a reference, or None when it is not offered (provider off, model unselected, gone)."""
    ref = canonical(core, conn, ref)
    kind, ident, model = parse_ref(ref)
    if kind == "hermes":
        return Target(ref=ref, kind="hermes", model="hermes-agent", label="Hermes")
    if kind == "custom":
        cm = one(conn, "SELECT * FROM ai_custom_models WHERE id = ? AND enabled = 1", ident)
        if not cm:
            return None
        base = resolve(core, conn, cm["base"], user)
        if base is None or base.kind != "provider":
            return None
        base.ref, base.label, base.system = ref, cm["name"], cm.get("system_prompt") or ""
        return base
    if kind != "provider":
        return None
    p = get(core, conn, ident)
    if p is None or not p["enabled"]:
        return None
    m = next((m for m in p["chat_models"] if m["id"] == model), None)
    if m is None:
        return None
    return Target(ref=ref, kind="provider", model=model, label=m["name"] or model, provider=p, local=p["local"],
                  vision=model_vision(conn, p["id"], m))


def label_of(core, conn, ref) -> str:
    """A readable name for a stored reference (messages, runs), even when it is no longer offered."""
    kind, ident, model = parse_ref(ref)
    if kind == "hermes":
        return "Hermes"
    if kind == "custom":
        cm = one(conn, "SELECT name FROM ai_custom_models WHERE id = ?", ident)
        return cm["name"] if cm else ref
    if kind == "provider":
        p = get(core, conn, ident)
        if p:
            m = next((m for m in p["catalogue"] if m["id"] == model), None)
            return (m or {}).get("name") or model
        return model
    return ref


# --- Migration of the single local server setting (lot 5 → 5.1) ------------------------------------------------------

def migrate_legacy(core):
    """The "llm" setting of lot 5 (one OpenAI-compatible server) becomes a "Compatible OpenAI" provider, once.

    Its key is copied sealed as it is; the models selected stay selected; the server default becomes the household's
    chat default; the bare model ids kept by accounts, conversations and AI tasks are rewritten as references."""
    with core.db.tx() as conn:
        if get_setting(conn, "llm_migrated") is not None:
            return None
        stored = get_setting(conn, "llm", {}) or {}
        base = (stored.get("base_url") or "").strip().rstrip("/")
        if not base or one(conn, "SELECT 1 AS x FROM ai_providers"):
            set_setting(conn, "llm_migrated", {"at": time.time(), "provider": None})
            return None
        catalogue = [{"id": str(m), "name": str(m), "context": 0} for m in stored.get("catalogue") or []]
        enabled = stored.get("enabled")
        pid = create(core, conn, "openai_compatible", "Serveur local", base, local=True, catalogue=catalogue,
                     selected=list(enabled) if enabled is not None else None, sealed_key=stored.get("api_key") or "")
        conn.execute("UPDATE ai_providers SET checked_at = ?, last_error = ? WHERE id = ?",
                     (stored.get("checked_at") or 0, stored.get("last_error") or "", pid))
        ids = {m["id"] for m in catalogue}
        default = stored.get("default_model") or ""
        if default in ids:
            set_defaults(conn, {"chat": ref_for(pid, default)})

        def rewrite(value):
            return ref_for(pid, value) if value in ids else value
        for r in all_(conn, "SELECT id, settings FROM users"):
            prefs = json.loads(r["settings"] or "{}")
            if prefs.get("default_model") in ids:
                prefs["default_model"] = rewrite(prefs["default_model"])
                conn.execute("UPDATE users SET settings = ? WHERE id = ?", (json.dumps(prefs), r["id"]))
        for table in ("conversations", "ai_tasks"):
            for r in all_(conn, f"SELECT id, model FROM {table} WHERE model != ''"):
                if r["model"] in ids:
                    conn.execute(f"UPDATE {table} SET model = ? WHERE id = ?", (rewrite(r["model"]), r["id"]))
        set_setting(conn, "llm_migrated", {"at": time.time(), "provider": pid})
        return pid
