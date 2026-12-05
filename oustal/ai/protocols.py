"""The three protocol families of the providers, behind one generator: :func:`stream`.

Conversations are kept in the OpenAI Chat Completions shape inside Oustal (``system`` / ``user`` / ``assistant`` with
``tool_calls`` / ``tool`` messages, tools as ``{"type": "function", "function": {...}}``); each family converts them:

- **OpenAI-compatible** (OpenAI, OpenRouter, DeepSeek, Mistral, Ollama ``/v1``, llama.cpp…): ``POST <base>/chat/completions``
  with ``stream: true`` (``oustal.ai.client.stream_chat``);
- **Anthropic Messages**: ``POST <base>/messages`` with ``x-api-key`` and ``anthropic-version: 2023-06-01``, the system
  prompt apart, ``tool_use`` / ``tool_result`` content blocks, Server-Sent Events ``message_start``,
  ``content_block_start`` / ``_delta`` / ``_stop``, ``message_delta``, ``message_stop``, ``ping``, ``error``;
- **Google Gemini**: ``POST <base>/models/<model>:streamGenerateContent?alt=sse`` with ``x-goog-api-key``, ``contents``
  of ``user`` / ``model`` turns made of ``text``, ``functionCall`` and ``functionResponse`` parts, the system prompt in
  ``systemInstruction``, tools in ``functionDeclarations``; a call's ``thoughtSignature`` is sent back with it.

Every family yields the same events as ``stream_chat``: ``("delta", text)``, ``("reasoning", text)``,
``("tool_calls", [{"id", "name", "arguments", "signature"?}])``, ``("usage", {...})``, ``("finish", reason)``.
"""
from __future__ import annotations

import json
import time

import httpx

from ..llm import LLMError
from .client import DEFAULT_TIMEOUTS, CancelToken, Stopped, stream_chat

ANTHROPIC_VERSION = "2023-06-01"


def stream(core, target, api_key, messages, tools=None, *, cancel=None, on_wait=None, timeouts=None, max_tokens=4096,
           temperature=None, small=False):
    """Stream one completion from ``target`` (a :class:`~oustal.ai.providers.Target` of kind "provider")."""
    p = target.provider
    fam = target.family
    if fam == "anthropic":
        yield from _anthropic(core, p["url"], api_key, target.model, messages, tools, cancel=cancel, on_wait=on_wait,
                              timeouts=timeouts, max_tokens=max_tokens, temperature=temperature)
        return
    if fam == "gemini":
        yield from _gemini(core, p["url"], api_key, target.model, messages, tools, cancel=cancel, on_wait=on_wait,
                           timeouts=timeouts, max_tokens=max_tokens, temperature=temperature, small=small)
        return
    extra = {}
    if small and p.get("local"):
        # llama.cpp reads chat_template_kwargs (no "thinking" for short answers); only sent to the house's servers,
        # cloud APIs refuse unknown fields.
        extra["chat_template_kwargs"] = {"enable_thinking": False}
    yield from stream_chat(core, p["url"], api_key, target.model, openai_messages(messages), tools, cancel=cancel,
                           on_wait=on_wait, timeouts=timeouts, max_tokens=max_tokens, temperature=temperature,
                           extra_body=extra, token_param="max_completion_tokens" if p["kind"] == "openai" else "max_tokens",
                           stream_usage=p["kind"] != "mistral")


def openai_messages(messages):
    """Drop what only Oustal keeps (a Gemini call's signature) before sending to an OpenAI-compatible server."""
    out = []
    for m in messages:
        if m.get("tool_calls"):
            m = {**m, "tool_calls": [{k: v for k, v in c.items() if k != "signature"} for c in m["tool_calls"]]}
        out.append(m)
    return out


# --- Shared HTTP part: busy retries, cancel, timeouts ----------------------------------------------------------------

def _open(core, client, url, headers, body, cancel, on_wait, tm, busy_codes=(429, 503, 529)):
    started = time.monotonic()
    busy_until = started + tm["busy"]
    delay = 1.0
    while True:
        if cancel.is_set():
            raise Stopped()
        try:
            request = client.build_request("POST", url, json=body, headers=headers)
            response = client.send(request, stream=True)
        except httpx.TimeoutException:
            raise LLMError("llm.err.timeout")
        except httpx.HTTPError:
            if cancel.is_set():
                raise Stopped()
            raise LLMError("llm.err.unreachable")
        if response.status_code in busy_codes:
            response.close()
            if time.monotonic() + delay > busy_until:
                raise LLMError("llm.err.busy")
            if on_wait:
                on_wait("busy")
            if cancel.wait(delay):
                raise Stopped()
            delay = min(delay * 2, 10.0)
            continue
        if response.status_code in (401, 403):
            response.close()
            raise LLMError("llm.err.auth")
        if response.status_code != 200:
            response.close()
            raise LLMError("llm.err.status")
        return response


def _sse(response, cancel, deadline):
    """(event name, parsed JSON) for each SSE message."""
    event_name = ""
    data_lines: list[str] = []
    try:
        for line in response.iter_lines():
            if cancel.is_set():
                raise Stopped()
            if time.monotonic() > deadline:
                raise LLMError("llm.err.timeout")
            if line == "":
                if data_lines:
                    raw = "\n".join(data_lines)
                    data_lines = []
                    if raw.strip() == "[DONE]":
                        return
                    try:
                        yield event_name, json.loads(raw)
                    except ValueError:
                        pass
                event_name = ""
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            try:
                yield event_name, json.loads("\n".join(data_lines))
            except ValueError:
                pass
    except httpx.TimeoutException:
        raise LLMError("llm.err.timeout")
    except (httpx.HTTPError, httpx.StreamError):
        if cancel.is_set():
            raise Stopped()
        raise LLMError("llm.err.unreachable")


def _timeouts(core, timeouts):
    tm = {**DEFAULT_TIMEOUTS, **(timeouts or {})}
    return tm, core.http_kwargs(timeout=httpx.Timeout(connect=tm["connect"], read=tm["idle"], write=30.0, pool=tm["connect"]))


def _args(raw):
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _tool_result(content):
    """A tool result as an object (Gemini wants a JSON object as the function response)."""
    try:
        value = json.loads(content or "null")
    except ValueError:
        value = content
    return value if isinstance(value, dict) else {"result": value}


# --- Anthropic Messages --------------------------------------------------------------------------------------------

def _parts(content):
    """(text, [(media type, base64 data)]) of a message content: a plain string, or OpenAI-style parts (``text`` and
    ``image_url`` data URLs, core API 1.12)."""
    if not isinstance(content, list):
        return content or "", []
    texts, images = [], []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            texts.append(part.get("text") or "")
        elif part.get("type") == "image_url":
            url = (part.get("image_url") or {}).get("url") or ""
            head, _, data = url.partition(",")
            if head.startswith("data:") and ";base64" in head and data:
                images.append((head[5:].split(";")[0], data))
    return "\n".join(t for t in texts if t), images


def anthropic_payload(messages, tools=None):
    """(system, messages, tools) in the Messages API shape. Consecutive turns of one role are merged."""
    system = "\n\n".join(m.get("content") or "" for m in messages if m.get("role") == "system").strip()
    out: list[dict] = []

    def push(role, blocks):
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages:
        role = m.get("role")
        if role == "user":
            text, images = _parts(m.get("content"))
            blocks = [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}} for mt, data in images]
            push("user", blocks + ([{"type": "text", "text": text}] if text else []))
        elif role == "assistant":
            blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            for c in m.get("tool_calls") or []:
                fn = c.get("function") or {}
                blocks.append({"type": "tool_use", "id": c.get("id"), "name": fn.get("name"), "input": _args(fn.get("arguments"))})
            push("assistant", blocks)
        elif role == "tool":
            push("user", [{"type": "tool_result", "tool_use_id": m.get("tool_call_id"), "content": m.get("content") or ""}])
    specs = [{"name": t["function"]["name"], "description": t["function"].get("description") or "",
              "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}}
             for t in tools or []]
    return system, out, specs


def _anthropic(core, base_url, api_key, model, messages, tools, *, cancel=None, on_wait=None, timeouts=None,
               max_tokens=4096, temperature=None):
    cancel = cancel or CancelToken()
    tm, kw = _timeouts(core, timeouts)
    system, msgs, specs = anthropic_payload(messages, tools)
    body = {"model": model, "messages": msgs, "max_tokens": max_tokens, "stream": True}
    if system:
        body["system"] = system
    if specs:
        body["tools"] = specs
    if temperature is not None:
        body["temperature"] = temperature
    headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json",
               "accept": "text/event-stream"}
    started = time.monotonic()
    with httpx.Client(**kw) as client:
        response = _open(core, client, base_url.rstrip("/") + "/messages", headers, body, cancel, on_wait, tm)
        try:
            cancel.on_cancel(response.close)
            blocks: dict[int, dict] = {}
            usage = {"prompt_tokens": 0, "completion_tokens": 0}
            stop = None
            for name, data in _sse(response, cancel, started + tm["total"]):
                kind = data.get("type") or name
                if kind == "message_start":
                    u = (data.get("message") or {}).get("usage") or {}
                    usage["prompt_tokens"] = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) \
                        + int(u.get("cache_creation_input_tokens") or 0)
                    usage["completion_tokens"] = int(u.get("output_tokens") or 0)
                elif kind == "content_block_start":
                    cb = data.get("content_block") or {}
                    slot = {"type": cb.get("type"), "id": cb.get("id", ""), "name": cb.get("name", ""), "json": ""}
                    blocks[int(data.get("index", len(blocks)))] = slot
                    if cb.get("type") == "text" and cb.get("text"):
                        yield ("delta", cb["text"])
                elif kind == "content_block_delta":
                    d = data.get("delta") or {}
                    slot = blocks.setdefault(int(data.get("index", 0)), {"type": "text", "id": "", "name": "", "json": ""})
                    if d.get("type") == "text_delta" and d.get("text"):
                        yield ("delta", d["text"])
                    elif d.get("type") == "thinking_delta" and d.get("thinking"):
                        yield ("reasoning", d["thinking"])
                    elif d.get("type") == "input_json_delta":
                        slot["json"] += d.get("partial_json") or ""
                elif kind == "message_delta":
                    stop = (data.get("delta") or {}).get("stop_reason") or stop
                    u = data.get("usage") or {}
                    if u.get("output_tokens") is not None:
                        usage["completion_tokens"] = int(u["output_tokens"])
                    if u.get("input_tokens"):
                        usage["prompt_tokens"] = max(usage["prompt_tokens"], int(u["input_tokens"]))
                elif kind == "message_stop":
                    break
                elif kind == "error":
                    err = (data.get("error") or {}).get("type", "")
                    raise LLMError("llm.err.busy" if err == "overloaded_error" else "llm.err.status")
        finally:
            response.close()
    calls = [{"id": b["id"] or f"toolu_{i}", "name": b["name"], "arguments": b["json"] or "{}"}
             for i, b in sorted(blocks.items()) if b["type"] == "tool_use"]
    if calls:
        yield ("tool_calls", calls)
    yield ("usage", usage)
    yield ("finish", {"tool_use": "tool_calls", "max_tokens": "length", "end_turn": "stop"}.get(stop or "", stop or "stop"))


# --- Google Gemini ---------------------------------------------------------------------------------------------------

_SCHEMA_KEYS = {"type", "description", "properties", "required", "items", "enum", "format", "nullable", "minimum",
                "maximum", "minItems", "maxItems", "anyOf", "title"}


def gemini_schema(schema):
    """The JSON schema of a tool, cut down to what Gemini's function declarations accept."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k not in _SCHEMA_KEYS:
                continue
            if k == "properties" and isinstance(v, dict):
                out[k] = {name: gemini_schema(sub) for name, sub in v.items()}
            elif k in ("items",):
                out[k] = gemini_schema(v)
            elif k == "anyOf" and isinstance(v, list):
                out[k] = [gemini_schema(x) for x in v]
            elif k == "type" and isinstance(v, list):
                kinds = [x for x in v if x != "null"]
                out[k] = kinds[0] if kinds else "string"
                if "null" in v:
                    out["nullable"] = True
            else:
                out[k] = v
        if out.get("type") == "object" and "properties" not in out:
            out["properties"] = {}
        if out.get("type") == "array" and "items" not in out:
            out["items"] = {"type": "string"}
        return out
    return schema


def gemini_payload(messages, tools=None):
    """(systemInstruction, contents, tools) in the Gemini shape."""
    system = "\n\n".join(m.get("content") or "" for m in messages if m.get("role") == "system").strip()
    names: dict[str, str] = {}
    contents: list[dict] = []

    def push(role, parts):
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})

    for m in messages:
        role = m.get("role")
        if role == "user":
            text, images = _parts(m.get("content"))
            push("user", [{"inline_data": {"mime_type": mt, "data": data}} for mt, data in images] + ([{"text": text}] if text else []))
        elif role == "assistant":
            parts = [{"text": m["content"]}] if m.get("content") else []
            for c in m.get("tool_calls") or []:
                fn = c.get("function") or {}
                names[c.get("id") or ""] = fn.get("name") or ""
                part = {"functionCall": {"name": fn.get("name"), "args": _args(fn.get("arguments"))}}
                if c.get("signature"):
                    part["thoughtSignature"] = c["signature"]
                parts.append(part)
            push("model", parts)
        elif role == "tool":
            name = names.get(m.get("tool_call_id") or "", "") or "tool"
            push("user", [{"functionResponse": {"name": name, "response": _tool_result(m.get("content"))}}])
    decls = [{"name": t["function"]["name"], "description": t["function"].get("description") or "",
              "parameters": gemini_schema(t["function"].get("parameters") or {"type": "object", "properties": {}})}
             for t in tools or []]
    return system, contents, decls


def _gemini(core, base_url, api_key, model, messages, tools, *, cancel=None, on_wait=None, timeouts=None,
            max_tokens=4096, temperature=None, small=False):
    cancel = cancel or CancelToken()
    tm, kw = _timeouts(core, timeouts)
    system, contents, decls = gemini_payload(messages, tools)
    config = {"maxOutputTokens": max_tokens}
    if temperature is not None:
        config["temperature"] = temperature
    if small:
        config["thinkingConfig"] = {"thinkingBudget": 0}
    body = {"contents": contents, "generationConfig": config}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if decls:
        body["tools"] = [{"functionDeclarations": decls}]
    url = f"{base_url.rstrip('/')}/models/{model}:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": api_key, "content-type": "application/json", "accept": "text/event-stream"}
    started = time.monotonic()
    calls, usage, finish = [], None, None
    with httpx.Client(**kw) as client:
        response = _open(core, client, url, headers, body, cancel, on_wait, tm, busy_codes=(429, 503))
        try:
            cancel.on_cancel(response.close)
            for _, data in _sse(response, cancel, started + tm["total"]):
                if not isinstance(data, dict):
                    continue
                if data.get("error"):
                    raise LLMError("llm.err.status")
                if data.get("usageMetadata"):
                    usage = data["usageMetadata"]
                for cand in data.get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        if part.get("functionCall"):
                            fc = part["functionCall"]
                            call = {"id": fc.get("id") or f"call_{len(calls)}", "name": fc.get("name") or "",
                                    "arguments": json.dumps(fc.get("args") or {})}
                            if part.get("thoughtSignature"):
                                call["signature"] = part["thoughtSignature"]
                            calls.append(call)
                        elif part.get("text"):
                            yield ("reasoning" if part.get("thought") else "delta", part["text"])
                    if cand.get("finishReason"):
                        finish = cand["finishReason"]
        finally:
            response.close()
    if calls:
        yield ("tool_calls", calls)
    if usage:
        yield ("usage", {"prompt_tokens": int(usage.get("promptTokenCount") or 0),
                         "completion_tokens": int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)})
    yield ("finish", "tool_calls" if calls else {"MAX_TOKENS": "length", "STOP": "stop"}.get(finish or "STOP", "stop"))
