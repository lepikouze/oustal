"""The tool layer shared by the chat, Ask AI, AI tasks and the MCP server: the apps' AI actions, run **as the person**
(the core passes the signed-in account; every app checks access to its own items), with the same schema check as
``ctx.call_action``.

- :func:`specs` gives the OpenAI ``tools`` list of a person (``<app>__<action>`` names, only the apps on their page);
- :func:`needs_confirmation` says whether a call must be confirmed first (destructive or bulk, see below);
- :func:`run` executes one call and returns a record for the conversation (status, short summary, result).

The chat adds the core's own reading tools to these (web search, ``oustal.ai.websearch``): records of the same shape
with a ``run`` function, a ``label_key`` and a ``summary`` function.
"""
from __future__ import annotations

import json
import logging

log = logging.getLogger("oustal.ai")
BULK = 5                       # a list of more than this many items is a bulk change
RESULT_LIMIT = 8000            # characters of a result sent back to the model
DESTRUCTIVE_PREFIXES = ("delete", "remove", "clear", "purge", "empty")


def tools_for(core, user, apps=None, read_only=False):
    """The person's actions (``host.ai_tools``), optionally limited to some apps and to reading ones."""
    out = []
    for tool in core.host.ai_tools(user):
        if apps is not None and tool["app"] not in apps:
            continue
        if read_only and tool["writes"]:
            continue
        out.append(tool)
    return out


def specs(tools):
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"][:1000],
                                              "parameters": t["parameters"] or {"type": "object", "properties": {}}}}
            for t in tools]


def is_destructive(tool) -> bool:
    action = tool["name"].partition("__")[2]
    return bool(tool.get("destructive")) or action.startswith(DESTRUCTIVE_PREFIXES)


def needs_confirmation(tool, args) -> bool:
    """Deleting, or changing many things at once, is confirmed by the person before it runs."""
    if is_destructive(tool):
        return True
    if not tool.get("writes"):
        return False
    for key, value in (args or {}).items():
        if isinstance(value, list) and len(value) > BULK:
            return True
        if key in ("overdue", "all") and value is True:
            return True
    return False


def label(core, user, name, t):
    """"Tasks & reminders · add tasks"."""
    app_id, _, action = name.partition("__")
    loaded = core.host.loaded.get(app_id)
    app_name = loaded.info(t.lang)["name"] if loaded else app_id
    return f"{app_name} · {action.replace('_', ' ')}"


def parse_args(raw):
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        raise ValueError("the arguments are not valid JSON")
    if not isinstance(value, dict):
        raise ValueError("the arguments must be an object")
    return value


def summary(result) -> str:
    """A few words about a result ("3 items")."""
    if isinstance(result, dict):
        for key, value in result.items():
            if isinstance(value, list):
                return f"{key}: {len(value)}"
            if isinstance(value, (int, str)) and key in ("moved", "deleted", "count", "id", "title"):
                return f"{key}: {value}"
    if isinstance(result, list):
        return str(len(result))
    return ""


def run(core, user, tool, args) -> dict:
    """Run a call. Returns ``{"status": "done"|"error", "result", "error", "summary"}``, never raises."""
    try:
        # the core's own tools (web search) carry their function; the apps' actions go through the host
        result = tool["run"](args) if tool.get("run") else core.host.run_ai_action(user, tool["name"], args)
        json.dumps(result, default=str)
        return {"status": "done", "result": result, "error": "", "summary": (tool.get("summary") or summary)(result)}
    except KeyError:
        return {"status": "error", "result": None, "error": "unknown tool", "summary": ""}
    except ValueError as exc:
        return {"status": "error", "result": None, "error": str(exc)[:300] or "invalid", "summary": ""}
    except Exception as exc:                      # an app bug must not end the conversation
        log.exception("tool %s failed", tool["name"])
        return {"status": "error", "result": None, "error": f"{type(exc).__name__}"[:300], "summary": ""}


def result_for_model(record) -> str:
    if record["status"] == "denied":
        return json.dumps({"error": "The person said no: nothing was done. Do not retry unless they ask."})
    if record["status"] != "done":
        return json.dumps({"error": record.get("error") or "failed"})
    text = json.dumps(record["result"], ensure_ascii=False, default=str)
    return text if len(text) <= RESULT_LIMIT else text[:RESULT_LIMIT] + "…(truncated)"
