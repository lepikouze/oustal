"""A fake OpenAI-compatible model server for the tests and the browser journey (llama.cpp-like, or Hermes-like).

It streams Server-Sent Events like the real thing. What it answers is decided by the conversation it receives:

- a system prompt about chat titles → a short title;
- after a tool result → the next step of the scripted plan (or "C'est fait.");
- "tableau" / "table" → a Markdown table and a code block;
- "crée une tâche : X" / "create a task: X" → a tool call ``tasks__add_tasks``;
- "supprime la tâche X" / "delete the task X" → ``tasks__find_tasks`` then ``tasks__delete_tasks`` with the id found;
- "note : X" → ``notes__create_note``;
- "les événements / les tâches / les notes avec l'étiquette X" (or "events / tasks / notes tagged X") →
  ``calendar__list_events`` (the next 300 days), ``tasks__find_tasks`` or ``notes__find_notes`` with ``tag``, then a
  sentence naming what came back;
- web search (0.6.1): "cherche sur le web X" / "search the web for X" with a ``web_search`` tool → that call, then an
  answer citing [1]; web results in the system prompt ("always" mode) → an answer citing [1] and [2]; attached files
  (``<file name="…">``) and pictures → an answer naming them and counting the pictures;
- "lent" / "slow" → words sent slowly; "occupé" / "busy" → HTTP 503 twice first; "panne" / "crash" → HTTP 500;
- anything else → "Réponse de <model> : …" written in a few chunks.

``FakeLLM.script`` (a list of callables or dicts) overrides the next answers; ``requests`` keeps every request body
(turned into the OpenAI shape), ``raw`` the bodies and headers as received.

``FakeLLM(protocol="anthropic")`` speaks the Anthropic Messages API instead (``GET /v1/models``, ``POST /v1/messages``
with ``x-api-key`` and ``anthropic-version``, its Server-Sent Events and ``tool_use`` / ``tool_result`` blocks), and
``protocol="gemini"`` the Gemini API (``GET /v1beta/models``, ``POST /v1beta/models/<m>:streamGenerateContent?alt=sse``
with ``x-goog-api-key``, ``functionCall`` / ``functionResponse`` parts, a ``thoughtSignature`` on each call).
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["gemma-4-26b-a4b", "qwen3.8-27b", "qwen3.8-flash-next"]


class FakeLLM:
    def __init__(self, hermes=False, token="", models=None, protocol="openai"):
        self.hermes = hermes
        self.token = token
        self.protocol = protocol
        default = {"anthropic": ["claude-haiku-4-5", "claude-sonnet-4-5"], "gemini": ["gemini-2.5-flash", "gemini-2.5-pro"]}
        self.models = models or (["hermes-agent"] if hermes else default.get(protocol, list(MODELS)))
        self.requests: list[dict] = []
        self.raw: list[dict] = []
        self.script: list = []
        self.busy_left = 0
        self.busy_seen: dict = {}
        self.delay = 0.0
        self.lock = threading.Lock()
        self.server = None
        self.url = ""
        self.active = 0
        self.max_active = 0

    # --- lifecycle -----------------------------------------------------------------------------------------------
    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _auth_ok(self):
                if not fake.token:
                    return True
                if fake.protocol == "anthropic":
                    return self.headers.get("x-api-key") == fake.token and self.headers.get("anthropic-version") == "2023-06-01"
                if fake.protocol == "gemini":
                    return self.headers.get("x-goog-api-key") == fake.token
                return self.headers.get("Authorization") == f"Bearer {fake.token}"

            def _json(self, code, data):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self._auth_ok():
                    return self._json(401, {"error": "unauthorized"})
                path = self.path.split("?")[0].rstrip("/")
                if path.endswith("/models") and fake.protocol == "anthropic":
                    return self._json(200, {"data": [{"id": m, "type": "model", "display_name": m.replace("-", " ").title()}
                                                     for m in fake.models], "has_more": False, "last_id": fake.models[-1]})
                if path.endswith("/models") and fake.protocol == "gemini":
                    return self._json(200, {"models": [{"name": f"models/{m}", "displayName": m.replace("-", " ").title(),
                                                        "inputTokenLimit": 1048576,
                                                        "supportedGenerationMethods": ["generateContent", "countTokens"]}
                                                       for m in fake.models] + [
                        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]}]})
                if path.endswith("/models"):
                    return self._json(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in fake.models]})
                self._json(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) or b"{}"
                body = json.loads(raw)
                with fake.lock:
                    fake.raw.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)})   # as sent
                if not self._auth_ok():
                    return self._json(401, {"error": "unauthorized"})
                path = self.path.split("?")[0].rstrip("/")
                if fake.protocol == "anthropic":
                    if not path.endswith("/messages"):
                        return self._json(404, {"error": "not found"})
                    body = from_anthropic(body)
                elif fake.protocol == "gemini":
                    if not path.endswith(":streamGenerateContent") or "alt=sse" not in self.path:
                        return self._json(404, {"error": "not found"})
                    body = from_gemini(body, path.rsplit("/", 1)[-1].split(":")[0])
                elif not path.endswith("/chat/completions"):
                    return self._json(404, {"error": "not found"})
                msgs = body.get("messages") or []
                pictures = 0
                for m in msgs:                         # pictures (core API 1.12): OpenAI parts → text, counted
                    if isinstance(m.get("content"), list):
                        pictures += sum(1 for part in m["content"] if isinstance(part, dict) and part.get("type") == "image_url")
                        m["content"] = "\n".join(part.get("text", "") for part in m["content"]
                                                  if isinstance(part, dict) and part.get("type") == "text")
                body["pictures"] = pictures
                last_user = next((m.get("content") or "" for m in reversed(msgs) if m.get("role") == "user"), "").lower()
                with fake.lock:
                    fake.requests.append(body)
                    busy = False
                    if fake.busy_left > 0:
                        fake.busy_left -= 1
                        busy = True
                    elif ("occupé" in last_user or "busy" in last_user) and msgs and msgs[-1].get("role") == "user":
                        seen = fake.busy_seen.get(last_user, 0)
                        if seen < 2:
                            fake.busy_seen[last_user] = seen + 1
                            busy = True
                if busy:
                    return self._json(503, {"error": {"message": "Loading model"}})
                plan = fake.answer(body)
                if plan.get("status"):
                    return self._json(plan["status"], {"error": {"message": "boom"}})
                with fake.lock:
                    fake.active += 1
                    fake.max_active = max(fake.max_active, fake.active)
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    {"anthropic": self._stream_anthropic, "gemini": self._stream_gemini}.get(fake.protocol, self._stream)(body, plan)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with fake.lock:
                        fake.active -= 1
                self.close_connection = True

            def _send(self, data, event=None):
                text = (f"event: {event}\n" if event else "") + "data: " + (data if isinstance(data, str) else json.dumps(data)) + "\n\n"
                self.wfile.write(text.encode())
                self.wfile.flush()

            def _stream(self, body, plan):
                model = body.get("model", "")
                base = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "model": model}
                for ev in plan.get("progress") or []:
                    self._send(ev, event="hermes.tool.progress")
                    time.sleep(0.05)
                for i, piece in enumerate(plan.get("chunks") or []):
                    self._send({**base, "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]})
                    if plan.get("delay") or fake.delay:
                        time.sleep(plan.get("delay") or fake.delay)
                for i, call in enumerate(plan.get("tool_calls") or []):
                    args = json.dumps(call["arguments"])
                    self._send({**base, "choices": [{"index": 0, "delta": {"tool_calls": [
                        {"index": i, "id": f"call_{int(time.time() * 1000)}_{i}", "type": "function",
                         "function": {"name": call["name"], "arguments": args[: len(args) // 2]}}]}, "finish_reason": None}]})
                    self._send({**base, "choices": [{"index": 0, "delta": {"tool_calls": [
                        {"index": i, "function": {"arguments": args[len(args) // 2:]}}]}, "finish_reason": None}]})
                finish = "tool_calls" if plan.get("tool_calls") else "stop"
                self._send({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
                self._send({**base, "choices": [], "usage": {"prompt_tokens": 42, "completion_tokens": 7}})
                self._send("[DONE]")

            def _stream_anthropic(self, body, plan):
                self._send({"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                            "model": body.get("model"), "content": [], "usage": {"input_tokens": 42, "output_tokens": 1}}},
                           event="message_start")
                self._send({"type": "ping"}, event="ping")
                index = 0
                if plan.get("chunks"):
                    self._send({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                               event="content_block_start")
                    for piece in plan["chunks"]:
                        self._send({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}},
                                   event="content_block_delta")
                        if plan.get("delay") or fake.delay:
                            time.sleep(plan.get("delay") or fake.delay)
                    self._send({"type": "content_block_stop", "index": 0}, event="content_block_stop")
                    index = 1
                for i, call in enumerate(plan.get("tool_calls") or []):
                    args = json.dumps(call["arguments"])
                    self._send({"type": "content_block_start", "index": index, "content_block": {
                        "type": "tool_use", "id": f"toolu_{int(time.time() * 1000)}_{i}", "name": call["name"], "input": {}}},
                        event="content_block_start")
                    for part in (args[: len(args) // 2], args[len(args) // 2:]):
                        self._send({"type": "content_block_delta", "index": index, "delta": {"type": "input_json_delta",
                                                                                            "partial_json": part}},
                                   event="content_block_delta")
                    self._send({"type": "content_block_stop", "index": index}, event="content_block_stop")
                    index += 1
                stop = "tool_use" if plan.get("tool_calls") else "end_turn"
                self._send({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                            "usage": {"output_tokens": 7}}, event="message_delta")
                self._send({"type": "message_stop"}, event="message_stop")

            def _stream_gemini(self, body, plan):
                for piece in plan.get("chunks") or []:
                    self._send({"candidates": [{"content": {"role": "model", "parts": [{"text": piece}]}, "index": 0}]})
                    if plan.get("delay") or fake.delay:
                        time.sleep(plan.get("delay") or fake.delay)
                calls = plan.get("tool_calls") or []
                if calls:
                    self._send({"candidates": [{"content": {"role": "model", "parts": [
                        {"functionCall": {"name": c["name"], "args": c["arguments"]}, "thoughtSignature": f"sig-{i}"}
                        for i, c in enumerate(calls)]}, "index": 0}]})
                self._send({"candidates": [{"content": {"role": "model", "parts": [{"text": ""}]}, "finishReason": "STOP",
                                            "index": 0}],
                            "usageMetadata": {"promptTokenCount": 42, "candidatesTokenCount": 7, "totalTokenCount": 49}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        suffix = "/v1beta" if self.protocol == "gemini" else "/v1"
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}{suffix}"
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()

    # --- behaviour ---------------------------------------------------------------------------------------------------
    @staticmethod
    def news_answer(prompt):
        """Daily: a story summary (SUMMARY / POINTS) or a digest (bullets ending with story numbers), built from the
        titles in the prompt so that each answer is recognisable."""
        titles = re.findall(r"^\[(\d+)\][^\n]*\n([^\n]+)", prompt, re.M)
        if "puces" in prompt or "bullets" in prompt:
            heads = re.findall(r"^\[(\d+)\] ([^\n(]+)", prompt, re.M)
            lines = [f"- Point sur {t.strip()} [{n}]" for n, t in heads[:6]]
            while len(lines) < 5 and heads:
                lines.append(f"- Encore {heads[0][1].strip()} [{heads[0][0]}]")
            return {"chunks": ["\n".join(lines)]}
        first = titles[0][1].strip() if titles else "ce sujet"
        refs = "".join(f"[{n}]" for n, _ in titles[:3])
        return {"chunks": [f"SUMMARY: Résumé de « {first} » {refs}.\nPOINTS:\n- Premier point\n- Second point"]}

    @staticmethod
    def meals_answer(system, prompt):
        """Meals: a week's menu (MENU lines with the recipe numbers given, in turn) or a recipe in the line format,
        built from the ingredients named in the prompt so that each answer is recognisable."""
        if "MENU <date>" in system:
            ids = re.findall(r"^#(\d+) ", prompt, re.M)
            slots = re.findall(r"^MENU (\S+) (\S+)\s*$", prompt, re.M)
            return {"chunks": ["\n".join(f"MENU {d} {s}: {ids[i % len(ids)]}" for i, (d, s) in enumerate(slots)) if ids else "Rien."]}
        have = re.search(r"(?:Ingrédients disponibles|Ingredients at hand) : ?(.+)", prompt)
        first = (have.group(1).split(",")[0].strip() if have else "légumes") or "légumes"
        if "TITRE:" in system:
            return {"chunks": [f"TITRE: Poêlée de {first}\nPORTIONS: 2\nPREPARATION: 10\nCUISSON: 15\nINGREDIENTS:\n"
                               f"- 300 g de {first}\n- 2 œufs\n- 1 c. à soupe d'huile d'olive\nETAPES:\n1. Couper les {first}.\n"
                               "2. Les faire revenir dans l'huile 10 minutes.\n3. Ajouter les œufs battus et servir."]}
        return {"chunks": [f"TITLE: {first.title()} skillet\nSERVINGS: 2\nPREP: 10\nCOOK: 15\nINGREDIENTS:\n- 300 g {first}\n"
                           "- 2 eggs\nSTEPS:\n1. Chop.\n2. Cook."]}

    def answer(self, body):
        with self.lock:
            scripted = self.script.pop(0) if self.script else None
        if scripted is not None:
            return scripted(body) if callable(scripted) else scripted
        msgs = body.get("messages") or []
        model = body.get("model", "")
        system = next((m.get("content") or "" for m in msgs if m.get("role") == "system"), "")
        if "chat titles" in system:
            return {"chunks": ["Titre ", "de test"]}
        if "résumes l'actualité" in system or "summarise the news" in system:
            return self.news_answer(msgs[-1].get("content") or "" if msgs else "")
        if "assistant cuisine de Meals" in system or "cooking assistant of Meals" in system:
            return self.meals_answer(system, msgs[-1].get("content") or "" if msgs else "")
        last = msgs[-1] if msgs else {}
        first_user = next((m.get("content") or "" for m in reversed(msgs) if m.get("role") == "user"), "")
        low = first_user.lower()
        if self.hermes:
            progress = [{"tool": "oustal_tasks__find_tasks", "status": "running", "id": "h1"},
                        {"tool": "oustal_tasks__find_tasks", "status": "completed", "id": "h1"}] if "tâche" in low or "task" in low else []
            return {"progress": progress, "chunks": ["Hermes ici : ", "j'ai bien reçu ", "« " + first_user[:60] + " »."]}
        if last.get("role") == "tool":
            return self._after_tool(msgs, low)
        if "Web search results for" in system:
            return {"chunks": ["D'après le web, ", "voici la réponse [1] ", "et un complément [2]."]}
        names = [t.get("function", {}).get("name") for t in body.get("tools") or []]
        m = re.search(r"(?:cherche sur le web|search the web for)\s*:?\s*(.+)", first_user, re.I)
        if m and "web_search" in names:
            return {"tool_calls": [{"name": "web_search", "arguments": {"query": m.group(1).strip()}}]}
        files = re.findall(r'<file name="([^"]+)">', first_user)
        if files or body.get("pictures"):
            seen = ", ".join(files) or "aucun"
            first_line = re.search(r'<file name="[^"]+">\n([^\n]*)', first_user)
            return {"chunks": [f"Fichiers lus : {seen}. ", f"Images vues : {body.get('pictures', 0)}. ",
                               f"Début : {first_line.group(1)[:60] if first_line else ''}"]}
        if "panne" in low or "crash" in low:
            return {"status": 500}
        if "occupé" in low or "busy" in low:
            return {"chunks": ["Le modèle ", "était occupé, ", "me voici."]}
        if "lent" in low or "slow" in low:
            return {"chunks": [f"mot{i} " for i in range(30)], "delay": 0.2}
        if "tableau" in low or "table" in low:
            return {"chunks": ["Voici un **tableau** :\n\n", "| Jour | Repas |\n|---|---|\n", "| Lundi | Soupe |\n| Mardi | Gratin |\n\n",
                               "Et du code :\n\n```python\nprint(\"bonjour\")\n```\n"]}
        m = re.search(r"(?:crée une tâche|cree une tache|create a task)\s*:?\s*(.+)", first_user, re.I)
        if m:
            return {"chunks": [], "tool_calls": [{"name": "tasks__add_tasks", "arguments": {"tasks": [{"title": m.group(1).strip()}]}}]}
        m = re.search(r"(?:supprime la tâche|delete the task)\s*:?\s*(.+)", first_user, re.I)
        if m:
            return {"tool_calls": [{"name": "tasks__find_tasks", "arguments": {"query": m.group(1).strip()}}]}
        m = re.search(r"\b(événements|evenements|events|tâches|taches|tasks|notes)\b.*?\b(?:étiquette|etiquette|tagged|label|tag)\s+[«\"']?\s*([^\s»\"'?.!]+)",
                      first_user, re.I)
        if m:
            what, tag = m.group(1).lower(), m.group(2)
            if what.startswith(("év", "ev")):
                start = date.today() - timedelta(days=30)
                return {"tool_calls": [{"name": "calendar__list_events", "arguments": {
                    "start": start.isoformat(), "end": (start + timedelta(days=330)).isoformat(), "tag": tag}}]}
            if what == "notes":
                return {"tool_calls": [{"name": "notes__find_notes", "arguments": {"tag": tag}}]}
            return {"tool_calls": [{"name": "tasks__find_tasks", "arguments": {"tag": tag}}]}
        m = re.search(r"^note\s*:\s*(.+)", first_user, re.I)
        if m:
            return {"tool_calls": [{"name": "notes__create_note", "arguments": {"title": m.group(1).strip(), "text": "écrite par l'IA"}}]}
        return {"chunks": [f"Réponse de {model} : ", "voici ", "ma réponse ", "à « " + first_user[:80] + " »."]}

    def _after_tool(self, msgs, low):
        calls = [m for m in msgs if m.get("role") == "assistant" and m.get("tool_calls")]
        last_call = calls[-1]["tool_calls"][0]["function"]["name"] if calls else ""
        result = msgs[-1].get("content") or ""
        if last_call == "tasks__find_tasks" and ("supprime" in low or "delete" in low):
            try:
                found = json.loads(result).get("tasks") or []
            except ValueError:
                found = []
            if found:
                return {"tool_calls": [{"name": "tasks__delete_tasks", "arguments": {"ids": [found[0]["id"]]}}]}
            return {"chunks": ["Je ne trouve pas cette tâche."]}
        if last_call in ("calendar__list_events", "tasks__find_tasks", "notes__find_notes") and ("étiquette" in low or "tag" in low):
            try:
                data = json.loads(result)
            except ValueError:
                data = {}
            found = data.get("events") or data.get("tasks") or data.get("notes") or []
            if not found:
                return {"chunks": ["Je ne trouve rien avec cette étiquette."]}
            return {"chunks": ["J'ai trouvé : ", ", ".join(str(x.get("title")) for x in found) + "."]}
        if last_call == "web_search":
            return {"chunks": ["Selon le premier résultat [1], ", "c'est ensoleillé."]}
        if "said no" in result or "error" in result:
            return {"chunks": ["D'accord, je n'ai rien fait."]}
        if last_call == "tasks__delete_tasks":
            return {"chunks": ["La tâche est supprimée."]}
        if last_call == "tasks__add_tasks":
            return {"chunks": ["C'est fait : ", "la tâche est ajoutée."]}
        return {"chunks": ["C'est fait."]}


# --- The other protocols, turned into the OpenAI shape the answers are written for ------------------------------------

def from_anthropic(body):
    msgs = [{"role": "system", "content": body["system"]}] if body.get("system") else []
    for m in body.get("messages") or []:
        content = m.get("content")
        if isinstance(content, str):
            msgs.append({"role": m["role"], "content": content})
            continue
        texts = [b.get("text", "") for b in content if b.get("type") == "text"]
        uses = [b for b in content if b.get("type") == "tool_use"]
        results = [b for b in content if b.get("type") == "tool_result"]
        for r in results:
            msgs.append({"role": "tool", "tool_call_id": r.get("tool_use_id"), "content": r.get("content") or ""})
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": "".join(texts) or None}
            if uses:
                msg["tool_calls"] = [{"id": u["id"], "type": "function",
                                      "function": {"name": u["name"], "arguments": json.dumps(u.get("input") or {})}} for u in uses]
            msgs.append(msg)
        elif texts:
            msgs.append({"role": "user", "content": "".join(texts)})
    return {"model": body.get("model"), "messages": msgs, "tools": body.get("tools"), "max_tokens": body.get("max_tokens")}


def from_gemini(body, model):
    msgs = []
    sys_parts = (body.get("systemInstruction") or {}).get("parts") or []
    if sys_parts:
        msgs.append({"role": "system", "content": "".join(p.get("text", "") for p in sys_parts)})
    n = 0
    for c in body.get("contents") or []:
        parts = c.get("parts") or []
        texts = "".join(p.get("text", "") for p in parts if "text" in p)
        calls = [p for p in parts if p.get("functionCall")]
        answers = [p for p in parts if p.get("functionResponse")]
        for a in answers:
            msgs.append({"role": "tool", "tool_call_id": a["functionResponse"]["name"],
                         "content": json.dumps(a["functionResponse"].get("response"))})
        if c.get("role") == "model":
            msg = {"role": "assistant", "content": texts or None}
            if calls:
                msg["tool_calls"] = []
                for p in calls:
                    n += 1
                    msg["tool_calls"].append({"id": f"g{n}", "type": "function", "signature": p.get("thoughtSignature"),
                                              "function": {"name": p["functionCall"]["name"],
                                                           "arguments": json.dumps(p["functionCall"].get("args") or {})}})
            msgs.append(msg)
        elif texts:
            msgs.append({"role": "user", "content": texts})
    return {"model": model, "messages": msgs, "tools": body.get("tools")}
