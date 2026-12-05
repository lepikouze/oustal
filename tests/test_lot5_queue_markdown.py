"""Lot 5: the single inference queue (order, one at a time, positions, timeouts, cancel) and the safe Markdown renderer
(no way for a model's text to become HTML of its own)."""
from __future__ import annotations

import threading
import time

import pytest

from ai_kit import ai, events, last, llm_server, post_json  # noqa: F401
from oustal.ai import markdown
from oustal.ai.queue import BACKGROUND, INTERACTIVE, Cancelled, InferenceQueue, QueueTimeout


# --- Queue -------------------------------------------------------------------------------------------------------------

def test_queue_serves_one_at_a_time_in_order():
    q = InferenceQueue(1)
    order, running, peak = [], [0], [0]
    lock = threading.Lock()
    first = q.ticket("first")
    first.wait(1)                                       # holds the slot while the others line up

    def worker(name, prio):
        t = q.ticket(name, prio)
        t.wait(5)
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
            order.append(name)
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        t.release()
    threads = []
    for name, prio in (("a", INTERACTIVE), ("b", BACKGROUND), ("c", INTERACTIVE), ("d", INTERACTIVE)):
        th = threading.Thread(target=worker, args=(name, prio))
        th.start()
        threads.append(th)
        time.sleep(0.05)                               # arrival order a, b, c, d
    assert q.status()["waiting"] == ["a", "c", "d", "b"]  # interactive work first, then arrival order
    first.release()
    for th in threads:
        th.join(5)
    assert order == ["a", "c", "d", "b"] and peak[0] == 1
    assert q.status()["served"] == 5 and q.status()["running"] == []


def test_queue_positions_timeout_and_cancel():
    q = InferenceQueue(1)
    a = q.ticket("a")
    a.wait(1)
    b, c = q.ticket("b"), q.ticket("c")
    assert (a.position(), b.position(), c.position()) == (0, 1, 2)
    seen = []
    with pytest.raises(QueueTimeout):
        c.wait(0.3, on_position=seen.append)
    assert seen == [2] and c.position() == -1           # gave up and left the queue
    stopper = threading.Timer(0.2, b.cancel)
    stopper.start()
    with pytest.raises(Cancelled):
        b.wait(5)
    d = q.ticket("d")
    positions = []
    threading.Timer(0.2, a.release).start()
    d.wait(5, on_position=positions.append)
    assert positions == [1, 0] and d.position() == 0
    d.release()


def test_chats_share_the_queue_and_see_their_position(ai):
    ai.fake.script.append({"chunks": ["lent "] * 6, "delay": 0.15})
    r1 = post_json(ai.client, "/api/chat/send", {"text": "Premier"})
    time.sleep(0.2)
    r2 = post_json(ai.member, "/api/chat/send", {"text": "Second"})
    got = {}
    t1 = threading.Thread(target=lambda: got.__setitem__("a", events(ai.client, r1.json()["turn_id"])))
    t1.start()
    got["b"] = events(ai.member, r2.json()["turn_id"])
    t1.join(10)
    positions = [d["position"] for k, d in got["b"] if k == "queue"]
    assert max(positions) >= 1 and positions[-1] == 0  # Claire waited behind Louis, then ran
    assert ai.fake.max_active == 1                      # never two requests at once on the model server
    assert last(got["a"], "done")["status"] == "done" and last(got["b"], "done")["status"] == "done"


def test_queue_wait_timeout_gives_a_clear_error(ai):
    blocker = ai.core.ai.queue.ticket("blocker")
    blocker.wait(1)
    ai.core.ai.queue_timeout = 0.5
    try:
        r = post_json(ai.client, "/api/chat/send", {"text": "Bonjour"})
        evs = events(ai.client, r.json()["turn_id"])
    finally:
        blocker.release()
    assert last(evs, "done")["status"] == "error" and "occupé" in last(evs, "fail")["message"]


def test_stop_while_queued(ai):
    blocker = ai.core.ai.queue.ticket("blocker")
    blocker.wait(1)
    try:
        r = post_json(ai.client, "/api/chat/send", {"text": "Bonjour"})
        turn = r.json()["turn_id"]

        def on_event(kind, data):
            if kind == "queue" and data.get("position", 0) >= 1:
                post_json(ai.client, f"/api/chat/turns/{turn}/cancel")
        evs = events(ai.client, turn, on_event)
    finally:
        blocker.release()
    assert last(evs, "done")["status"] == "stopped"
    assert ai.core.ai.queue.status()["waiting"] == []


# --- Markdown ----------------------------------------------------------------------------------------------------------

XSS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "[clic](javascript:alert(1))",
    "[clic](JaVaScRiPt:alert(1))",
    "[clic](data:text/html;base64,PHNjcmlwdD4=)",
    "[x](https://ok.example/\" onmouseover=\"alert(1))",
    "**<b onclick=alert(1)>gras</b>**",
    "`<script>`",
    "```\n</code></pre><script>alert(1)</script>\n```",
    "```js\" onload=\"alert(1)\nx\n```",
    "| a | b |\n|---|---|\n| <svg onload=alert(1)> | ok |",
    "<a href=\"javascript:alert(1)\">x</a>",
    "> <iframe src=javascript:alert(1)>",
    "- [ ] <style>body{}</style>",
    "https://example.org/\"><script>alert(1)</script>",
    "&lt;script&gt; &#x3C;script&#x3E;",
    "\x00<script>\x01",
]


@pytest.mark.parametrize("text", XSS)
def test_markdown_never_produces_markup_of_its_own(text):
    html = markdown.render(text)
    low = html.lower()
    assert "<script" not in low and "<img" not in low and "<svg" not in low and "<iframe" not in low and "<style" not in low
    assert "href=\"javascript" not in low and "href=\"data:" not in low
    for attr in ("onerror=", "onload=", "onclick=", "onmouseover="):
        # an event attribute may only appear as escaped text, never inside a tag
        for tag in html.split("<")[1:]:
            head = tag.split(">")[0]
            assert attr not in head, (text, html)


def test_markdown_features():
    html = markdown.render("# Titre\n\nUn **gras**, un *italique*, ~~barré~~ et `code`.\n\n- a\n- b\n  - sous\n\n1. un\n2. deux\n\n"
                           "> cité\n\n| A | B |\n|:--|--:|\n| 1 | 2 |\n\n```python\nx = 1 < 2\n```\n\n[lien](https://ex.org) "
                           "et https://ex.org/page.\n\n- [x] fait\n- [ ] à faire\n\n---")
    for piece in ("<h1>Titre</h1>", "<strong>gras</strong>", "<em>italique</em>", "<del>barré</del>", "<code>code</code>",
                  "<ul><li>a</li><li>b<ul><li>sous</li></ul></li></ul>", "<ol><li>un</li><li>deux</li></ol>",
                  "<blockquote><p>cité</p></blockquote>", '<th class="md-left">A</th>', '<td class="md-right">2</td>',
                  '<code class="language-python">x = 1 &lt; 2</code>',
                  '<a href="https://ex.org" target="_blank" rel="noopener noreferrer nofollow">lien</a>',
                  '<a href="https://ex.org/page" target="_blank" rel="noopener noreferrer nofollow">https://ex.org/page</a>.',
                  'md-box is-done', "<hr>"):
        assert piece in html, piece
    assert markdown.plain("# Titre **gras** [x](https://a.b)") == "Titre gras x"


def test_streamed_snapshots_are_rendered_on_the_server(ai):
    ai.fake.script.append({"chunks": ["<script>alert(1)</script> ", "**fin**"]})
    r = post_json(ai.client, "/api/chat/send", {"text": "x"})
    evs = events(ai.client, r.json()["turn_id"])
    for k, d in evs:
        if k in ("text", "done"):
            assert "<script>" not in d["html"]
    assert "&lt;script&gt;" in last(evs, "done")["html"] and "<strong>fin</strong>" in last(evs, "done")["html"]
