"""Grouping and ranking, by code only (never by the model), deterministic for the same input.

Grouping: an article joins a story when it has the same address (or links to the same article, for an aggregator's entry), or
when its title is close to the story's titles (at least 3 words in common and a Jaccard index of 0.45) and it comes
from another feed (a feed does not cover the same story twice: formulaic titles such as security bulletins stay apart),
within 48 hours.

Score of a story for one person, between 0 and 1 (``min(1, raw / 2)``)::

    raw = source weight × topic weight × (0.5 + 0.5 × freshness)      freshness = exp(−age / 18 h)
        + 0.15 per keyword of the person's topics found (3 at most)
        + 0.15 per extra source of theirs covering the story (3 at most)
        + 0.2 × the person's past reactions to that source (−1…1) + 0.1 × to that topic (−1…1)

A story holding an excluded word is left out. "À la une" takes the 20 best, at most 6 per topic (unless too few topics
fill it) and at least 2 per topic when there are some; ties are broken by the most recent, then the story's id."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import text as text_mod

GROUP_SECONDS = 48 * 3600
TOP_N = 20
PER_TOPIC = 6
MIN_TOPIC = 2


def similar(a: set, b: set) -> bool:
    common = len(a & b)
    return common >= 3 and common / max(1, len(a | b)) >= 0.45


@dataclass
class Candidate:
    """A story an article may join: its id, the words of its titles, its addresses, its latest time."""
    id: int
    tokens: set
    links: set
    latest: float
    feeds: set = field(default_factory=set)


def find_story(norm: str, alt: str, tokens: set, published: float, candidates: list[Candidate], feed=None) -> Candidate | None:
    links = {x for x in (norm, alt) if x}
    for c in candidates:
        if abs(published - c.latest) > GROUP_SECONDS:
            continue
        if links & c.links or (similar(tokens, c.tokens) and (feed is None or feed not in c.feeds)):
            return c
    return None


def cluster(items: list[dict]) -> list[list]:
    """Pure grouping of articles (``id``, ``norm``, ``alt_norm``, ``title``, ``published``): the same partition
    whatever the input order (sorted by time, then address, before grouping)."""
    groups: list[Candidate] = []
    members: dict[int, list] = {}
    for it in sorted(items, key=lambda x: (x["published"], x["norm"], x["id"])):
        tk = text_mod.tokens(it["title"])
        found = find_story(it["norm"], it.get("alt_norm", ""), tk, it["published"], groups, it.get("feed_id"))
        if found is None:
            found = Candidate(len(groups), set(), set(), it["published"])
            groups.append(found)
            members[found.id] = []
        found.tokens |= tk
        if it.get("feed_id") is not None:
            found.feeds.add(it["feed_id"])
        found.links |= {x for x in (it["norm"], it.get("alt_norm", "")) if x}
        found.latest = max(found.latest, it["published"])
        members[found.id].append(it["id"])
    return [sorted(members[g.id]) for g in groups]


# --- Score ---------------------------------------------------------------------------------------------------------------

@dataclass
class Person:
    topics: dict = field(default_factory=dict)          # topic id -> {"name", "weight", "keywords": [folded]}
    sources: dict = field(default_factory=dict)         # feed id -> {"id", "name", "weight", "topic_id"}
    excluded: list = field(default_factory=list)        # folded words
    source_taste: dict = field(default_factory=dict)    # source id -> net reactions
    topic_taste: dict = field(default_factory=dict)     # topic id -> net reactions


def _has(word: str, hay: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", hay))


@dataclass
class Scored:
    story_id: int
    score: float
    topic_id: int | None
    words: list
    latest: float
    sources: int


def score(story_id: int, items: list[dict], person: Person, now: float) -> Scored | None:
    """``items``: the story's articles (``feed_id``, ``title``, ``extract``, ``published``). Only the person's own
    sources count; None when none of theirs carries it, or when an excluded word appears."""
    mine = [i for i in items if i["feed_id"] in person.sources]
    if not mine:
        return None
    hay = text_mod.fold(" ".join(i["title"] + " " + (i.get("extract") or "")[:600] for i in mine))
    if any(_has(x, hay) for x in person.excluded if x):
        return None

    def weight(i):
        src = person.sources[i["feed_id"]]
        topic = person.topics.get(src["topic_id"]) or {}
        return src["weight"] * topic.get("weight", 1.0)
    best = max(mine, key=lambda i: (weight(i), -i["published"], i["feed_id"]))
    src = person.sources[best["feed_id"]]
    topic_id = src["topic_id"] if src["topic_id"] in person.topics else None
    latest = max(i["published"] for i in mine)
    age_h = max(0.0, (now - latest) / 3600)
    base = weight(best) * (0.5 + 0.5 * math.exp(-age_h / 18))
    words = sorted({w for t in person.topics.values() for w in t["keywords"] if w and _has(w, hay)})
    n_sources = len({person.sources[i["feed_id"]]["id"] for i in mine})
    s_taste = max(-1.0, min(1.0, person.source_taste.get(src["id"], 0) / 3))
    t_taste = max(-1.0, min(1.0, person.topic_taste.get(topic_id, 0) / 5)) if topic_id else 0.0
    raw = base + 0.15 * min(3, len(words)) + 0.15 * min(3, n_sources - 1) + 0.2 * s_taste + 0.1 * t_taste
    return Scored(story_id, round(max(0.0, min(1.0, raw / 2)), 4), topic_id, words[:6], latest, n_sources)


def order_key(s: Scored):
    return (-s.score, -s.latest, s.story_id)


def select(scored: list[Scored], n: int = TOP_N, per_topic: int = PER_TOPIC, minimum: int = MIN_TOPIC) -> list[Scored]:
    """The n best, at most ``per_topic`` per topic, at least ``minimum`` per topic when it has some."""
    ranked = sorted(scored, key=order_key)
    picked, count = [], {}
    for s in ranked:
        if count.get(s.topic_id, 0) < minimum and len(picked) < n:
            picked.append(s)
            count[s.topic_id] = count.get(s.topic_id, 0) + 1
    for s in ranked:
        if len(picked) >= n:
            break
        if s not in picked and count.get(s.topic_id, 0) < per_topic:
            picked.append(s)
            count[s.topic_id] = count.get(s.topic_id, 0) + 1
    for s in ranked:                       # few topics: the cap gives way rather than leaving the selection short
        if len(picked) >= n:
            break
        if s not in picked:
            picked.append(s)
    return sorted(picked, key=order_key)[:n]


# --- Proposals from reactions (never applied without a click) -----------------------------------------------------------

def proposals(source_votes: dict, topic_votes: dict, sources: dict, topics: dict) -> list[tuple]:
    """``*_votes``: id -> (ups, downs) over the last 30 days. Returns (kind, id, new weight): a source with 3 thumbs down
    and none up is proposed lower (×0.6), one with 3 up and none down higher (×1.25, 2 at most); topics need 5."""
    out = []
    for sid, (up, down) in sorted(source_votes.items()):
        w = sources.get(sid)
        if w is None:
            continue
        if down >= 3 and up == 0 and w > 0.3:
            out.append(("source_down", sid, round(max(0.2, w * 0.6), 2)))
        elif up >= 3 and down == 0 and w < 2.0:
            out.append(("source_up", sid, round(min(2.0, w * 1.25), 2)))
    for tid, (up, down) in sorted(topic_votes.items()):
        w = topics.get(tid)
        if w is None:
            continue
        if down >= 5 and up <= 1 and w > 0.3:
            out.append(("topic_down", tid, round(max(0.2, w * 0.7), 2)))
        elif up >= 5 and down <= 1 and w < 2.0:
            out.append(("topic_up", tid, round(min(2.0, w * 1.2), 2)))
    return out
