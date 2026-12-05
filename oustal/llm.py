"""Small helpers of the model connections: URL check, the model list of an OpenAI-compatible server (Hermes per
account). The providers themselves live in ``oustal.ai.providers``."""
from __future__ import annotations

import re

import httpx


class LLMError(Exception):
    """Carries an i18n key."""


def normalise_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not re.match(r"^https?://", url):
        raise LLMError("llm.err.url")
    return url


def list_models(core, base_url: str, api_key: str = "") -> list[str]:
    """Model ids from ``GET <base>/models``."""
    base_url = normalise_url(base_url)
    if not base_url:
        raise LLMError("llm.err.url")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(**core.http_kwargs(timeout=8)) as client:
            r = client.get(base_url + "/models", headers=headers)
    except httpx.HTTPError:
        raise LLMError("llm.err.unreachable")
    if r.status_code in (401, 403):
        raise LLMError("llm.err.auth")
    if r.status_code != 200:
        raise LLMError("llm.err.status")
    try:
        data = r.json()
        ids = [str(m["id"]) for m in data.get("data", []) if m.get("id")]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LLMError("llm.err.json")
    return sorted(set(ids))


def check_hermes(core, url: str, token: str) -> int:
    """Reach a Hermes agent (OpenAI-compatible API): number of models it lists."""
    return len(list_models(core, url, token))
