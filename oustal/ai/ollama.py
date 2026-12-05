"""Settings → Models → Local models: the models of an Ollama provider (list, download by name, delete).

Ollama's own API sits next to its OpenAI-compatible ``/v1``: ``GET /api/tags`` lists the installed models,
``POST /api/pull`` downloads one (a stream of JSON lines with ``status``, ``total`` and ``completed``),
``DELETE /api/delete`` removes one. Other local servers (llama.cpp, vLLM, LM Studio) have no such API: their models are
managed on the machine itself.

A download runs in the core's worker pool; its progress is kept in memory (``Pulls``) and shown by the page.
"""
from __future__ import annotations

import json
import re
import threading
import time

import httpx

from ..llm import LLMError

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]*(?::[A-Za-z0-9._\-]+)?$")


def native_url(provider) -> str:
    url = provider["url"].rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


def installed(core, provider) -> list[dict]:
    try:
        with httpx.Client(**core.http_kwargs(timeout=10)) as client:
            r = client.get(native_url(provider) + "/api/tags")
    except httpx.HTTPError:
        raise LLMError("llm.err.unreachable")
    if r.status_code != 200:
        raise LLMError("llm.err.status")
    try:
        items = r.json().get("models") or []
    except (ValueError, AttributeError):
        raise LLMError("llm.err.json")
    out = []
    for m in items:
        d = m.get("details") or {}
        out.append({"name": str(m.get("name") or m.get("model") or ""), "size": int(m.get("size") or 0),
                    "params": str(d.get("parameter_size") or ""), "quant": str(d.get("quantization_level") or ""),
                    "family": str(d.get("family") or "")})
    return sorted([m for m in out if m["name"]], key=lambda m: m["name"])


def delete(core, provider, name):
    if not NAME.match(name or ""):
        raise LLMError("ollama.err.name")
    try:
        with httpx.Client(**core.http_kwargs(timeout=30)) as client:
            r = client.request("DELETE", native_url(provider) + "/api/delete", json={"model": name})
    except httpx.HTTPError:
        raise LLMError("llm.err.unreachable")
    if r.status_code == 404:
        raise LLMError("ollama.err.missing")
    if r.status_code != 200:
        raise LLMError("llm.err.status")


class Pulls:
    """Downloads in progress or just finished: ``{(provider id, name): state}``."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state: dict[tuple[int, str], dict] = {}

    def get(self, pid) -> list[dict]:
        with self.lock:
            now = time.time()
            for key, st in list(self.state.items()):
                if st["done"] and now - st["ended"] > 600:
                    self.state.pop(key, None)
            return [dict(st) for (p, _), st in sorted(self.state.items()) if p == pid]

    def start(self, core, provider, name):
        if not NAME.match(name or ""):
            raise LLMError("ollama.err.name")
        key = (provider["id"], name)
        with self.lock:
            st = self.state.get(key)
            if st and not st["done"]:
                return st
            self.state[key] = st = {"name": name, "status": "starting", "total": 0, "completed": 0, "done": False,
                                    "error": "", "ended": 0}
        core.background(self._run, core, provider, name, st)
        return st

    def _run(self, core, provider, name, st):
        try:
            timeout = httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)
            with httpx.Client(**core.http_kwargs(timeout=timeout)) as client:
                with client.stream("POST", native_url(provider) + "/api/pull", json={"model": name, "stream": True}) as r:
                    if r.status_code != 200:
                        raise LLMError("llm.err.status")
                    for line in r.iter_lines():
                        if not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                        except ValueError:
                            continue
                        if data.get("error"):
                            raise LLMError("ollama.err.pull")
                        with self.lock:
                            st["status"] = str(data.get("status") or st["status"])[:80]
                            if data.get("total"):
                                st["total"] = int(data["total"])
                                st["completed"] = int(data.get("completed") or 0)
            with self.lock:
                st["status"] = "success"
        except LLMError as exc:
            with self.lock:
                st["error"] = exc.args[0]
        except httpx.HTTPError:
            with self.lock:
                st["error"] = "llm.err.unreachable"
        finally:
            with self.lock:
                st["done"] = True
                st["ended"] = time.time()
