"""Streaming client for OpenAI-compatible chat servers (llama.cpp, Ollama, OpenAI, OpenRouter, DeepSeek, Mistral, and
Hermes per person).

:func:`stream_chat` yields events while the answer arrives:

- ``("delta", text)``: a piece of the answer;
- ``("reasoning", text)``: a piece of the model's thinking (``reasoning_content``), not shown as the answer;
- ``("progress", data)``: a named event of the server (Hermes sends ``hermes.tool.progress`` while it uses a tool);
- ``("tool_calls", [{"id", "name", "arguments"}])``: the tools the model asks for, once the stream ends;
- ``("usage", {"prompt_tokens", "completion_tokens"})``;
- ``("finish", reason)``.

A busy server (HTTP 429 / 503, a model being loaded) is retried with a growing delay until ``busy_timeout``, calling
``on_wait`` so that the page can say "waiting for the model". ``cancel`` (a :class:`CancelToken`) stops the request at
once, even in the middle of a read.
"""
from __future__ import annotations

import json
import threading
import time

import httpx

from ..llm import LLMError


class CancelToken:
    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks = []

    def is_set(self) -> bool:
        return self._event.is_set()

    def set(self):
        with self._lock:
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass

    def on_cancel(self, cb):
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(cb)
                return
        cb()

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)


class Stopped(Exception):
    """The request was cancelled."""


DEFAULT_TIMEOUTS = {"connect": 10.0, "idle": 300.0, "total": 900.0, "busy": 300.0}


def _headers(api_key, extra=None):
    h = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    h.update(extra or {})
    return h


def stream_chat(core, base_url: str, api_key: str, model: str, messages: list, tools: list | None = None, *,
                cancel: CancelToken | None = None, on_wait=None, timeouts: dict | None = None, max_tokens: int = 4096,
                extra_headers: dict | None = None, temperature: float | None = None, extra_body: dict | None = None,
                token_param: str = "max_tokens", stream_usage: bool = True):
    tm = {**DEFAULT_TIMEOUTS, **(timeouts or {})}
    cancel = cancel or CancelToken()
    body = {"model": model, "messages": messages, "stream": True, token_param: max_tokens}
    if stream_usage:
        body["stream_options"] = {"include_usage": True}
    if temperature is not None:
        body["temperature"] = temperature
    if tools:
        body["tools"] = tools
    body.update(extra_body or {})
    url = base_url.rstrip("/") + "/chat/completions"
    timeout = httpx.Timeout(connect=tm["connect"], read=tm["idle"], write=30.0, pool=tm["connect"])
    kw = core.http_kwargs(timeout=timeout)
    started = time.monotonic()
    busy_until = started + tm["busy"]
    delay = 1.0
    with httpx.Client(**kw) as client:
        while True:
            if cancel.is_set():
                raise Stopped()
            try:
                request = client.build_request("POST", url, json=body, headers=_headers(api_key, extra_headers))
                response = client.send(request, stream=True)
            except httpx.TimeoutException:
                raise LLMError("llm.err.timeout")
            except httpx.HTTPError:
                if cancel.is_set():
                    raise Stopped()
                raise LLMError("llm.err.unreachable")
            if response.status_code in (429, 503):
                response.close()
                if time.monotonic() + delay > busy_until:
                    raise LLMError("llm.err.busy")
                if on_wait:
                    on_wait("busy")
                if cancel.wait(delay):
                    raise Stopped()
                delay = min(delay * 2, 10.0)
                continue
            break
        try:
            if response.status_code in (401, 403):
                raise LLMError("llm.err.auth")
            if response.status_code != 200:
                raise LLMError("llm.err.status")
            cancel.on_cancel(response.close)
            yield from _read(response, cancel, started + tm["total"])
        finally:
            response.close()


def _read(response, cancel, deadline):
    calls: dict[int, dict] = {}
    event_name = ""
    finish = None
    usage = None
    try:
        for line in response.iter_lines():
            if cancel.is_set():
                raise Stopped()
            if time.monotonic() > deadline:
                raise LLMError("llm.err.timeout")
            if not line:
                event_name = ""
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if event_name and event_name != "message":
                yield ("progress", {"event": event_name, "data": chunk})
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                raise LLMError("llm.err.status")
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content") or delta.get("reasoning"):
                    yield ("reasoning", delta.get("reasoning_content") or delta["reasoning"])
                if delta.get("content"):
                    yield ("delta", delta["content"])
                for tc in delta.get("tool_calls") or []:
                    i = tc.get("index", len(calls))
                    slot = calls.setdefault(i, {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
    except httpx.TimeoutException:
        raise LLMError("llm.err.timeout")
    except (httpx.HTTPError, httpx.StreamError):
        if cancel.is_set():
            raise Stopped()
        raise LLMError("llm.err.unreachable")
    if calls:
        out = []
        for i in sorted(calls):
            c = calls[i]
            out.append({"id": c["id"] or f"call_{i}", "name": c["name"], "arguments": c["arguments"] or "{}"})
        yield ("tool_calls", out)
    if usage:
        yield ("usage", {"prompt_tokens": int(usage.get("prompt_tokens") or 0),
                         "completion_tokens": int(usage.get("completion_tokens") or 0)})
    yield ("finish", finish or "stop")


def complete(core, base_url, api_key, model, messages, **kw) -> tuple[str, dict]:
    """The whole answer at once: (text, usage)."""
    text, usage = [], {"prompt_tokens": 0, "completion_tokens": 0}
    for kind, value in stream_chat(core, base_url, api_key, model, messages, **kw):
        if kind == "delta":
            text.append(value)
        elif kind == "usage":
            usage = value
    return "".join(text), usage
