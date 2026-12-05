"""AI summaries through ``ctx.ai`` (core queue, background priority), from the text actually read and nothing else.

- One summary per story, shared by the household, written in the household's language from the articles read (full
  text, or the feed's extract when the article could not be read: the reader then says so). Rewritten when more
  sources join the story.
- The digest of a window: 5 to 8 bullets in the person's language, each pointing to its stories by number; a bullet
  without a valid reference is dropped (nothing without its source). When the model is unavailable the digest lists
  the titles and says so; summaries simply stay empty (the reader shows the extracts)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from oustal_sdk import AIError

from . import clock, model
from . import text as text_mod

AI_TIMEOUT = 600
RETRY_AFTER = 15 * 60

SYSTEM = {
    "fr": ("Tu résumes l'actualité pour une maison. Tu t'appuies UNIQUEMENT sur les textes fournis : aucun fait, chiffre, "
           "nom ou date qui n'y figure pas. Si les textes sont trop courts pour comprendre, dis-le. Style factuel, phrases "
           "courtes, pas de formule creuse, pas d'emoji. Réponds en français."),
    "en": ("You summarise the news for a household. Use ONLY the texts given: no fact, figure, name or date that is not in "
           "them. If the texts are too short to understand, say so. Factual style, short sentences, no filler, no emoji. "
           "Answer in English."),
}
ASK = {
    "fr": ("Écris exactement, sans rien d'autre :\nSUMMARY: 2 à 4 phrases. S'il y a plusieurs sources, dis ce qui les "
           "distingue en citant leur numéro entre crochets, par exemple [2]."
           "\nPOINTS:\n- 2 à 4 points clés, un par ligne"),
    "en": ("Write exactly, nothing else:\nSUMMARY: 2 to 4 sentences. With several sources, say what sets them apart citing "
           "their number in brackets, e.g. [2].\nPOINTS:\n"
           "- 2 to 4 key points, one per line"),
}
DIGEST_ASK = {
    "fr": ("Voici les sujets retenus pour {who}, numérotés. Écris de 5 à 8 puces qui résument l'essentiel, une par ligne, "
           "chacune commençant par « - » et finissant par le ou les numéros des sujets entre crochets, par exemple [3] ou "
           "[1][4]. Uniquement ce que disent les textes. Rien d'autre que les puces."),
    "en": ("Here are the stories retained for {who}, numbered. Write 5 to 8 bullets with the gist, one per line, each "
           "starting with \"- \" and ending with the number(s) of its stories in brackets, e.g. [3] or [1][4]. Only what the "
           "texts say. Nothing but the bullets."),
}


def _lang(lang):
    return "en" if str(lang or "").startswith("en") else "fr"


def ai_state(conn) -> dict:
    return model.get_state(conn, "ai", {}) or {}


def set_ai_state(conn, ok: bool, reason=""):
    model.set_state(conn, "ai", {"ok": ok, "at": clock.ts(), "reason": str(reason)[:120]})


def ai_down(ctx, conn) -> bool:
    """True when summaries cannot be made now (no model, or the last attempt failed): the pages say so."""
    if not ctx.ai_available():
        return True
    st = ai_state(conn)
    return st.get("ok") is False


def context_text(story_items, lang) -> str:
    parts = []
    for n, it in enumerate(story_items, 1):
        read_full = it["read_state"] == "full"
        note = ("article lu en entier" if read_full else "seulement l'extrait du flux") if lang == "fr" else \
            ("article read in full" if read_full else "only the feed's extract")
        body = (it["body_text"] or it["extract"] or "")[:3500]
        when = datetime.fromtimestamp(it["published"], timezone.utc).strftime("%d/%m %H:%M UTC")
        p = f"[{n}] {it['source']}{' — ' + when if when else ''} — {note}\n{it['title']}\n{body}"
        parts.append(p)
    return "\n\n".join(parts)


def parse(out: str) -> tuple[str, list[str]]:
    out = (out or "").strip()
    m = re.search(r"SUMMARY\s*:\s*(.+?)(?=\n\s*POINTS\s*:|\Z)", out, re.S | re.I)
    summary = m.group(1).strip() if m else re.split(r"\n\s*POINTS\s*:", out, flags=re.I)[0].strip()
    points = []
    pm = re.search(r"POINTS\s*:\s*(.+)\Z", out, re.S | re.I)
    if pm:
        for line in pm.group(1).splitlines():
            line = re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", line).strip()
            if line:
                points.append(text_mod.clip(line, 240))
    return text_mod.clip(summary, 1400), points[:5]


def _items_for(conn, story_id):
    rows = conn.execute("SELECT i.*, f.title AS ftitle, f.url, f.kind FROM items i JOIN feeds f ON f.id = i.feed_id "
                        "WHERE i.story_id = ? ORDER BY i.published, i.id", (story_id,)).fetchall()
    out = []
    for r in rows[:6]:
        d = dict(r)
        d["source"] = (r["ftitle"] or "").strip() or text_mod.norm_url(r["url"]).split("/")[2]
        out.append(d)
    return out


def summarize(ctx, conn, story_ids) -> int:
    """Write the missing summaries of these stories. Stops at the first failure of the model (marked down)."""
    if not story_ids:
        return 0
    if not ctx.ai_available():
        set_ai_state(conn, False, "no model")
        return 0
    st = ai_state(conn)
    if st.get("ok") is False and clock.ts() - (st.get("at") or 0) < RETRY_AFTER:
        return 0
    lang = _lang(ctx.lang)
    done = 0
    for sid in story_ids:
        items = _items_for(conn, sid)
        row = conn.execute("SELECT summary, summary_n FROM stories WHERE id = ?", (sid,)).fetchone()
        if not items or row is None or (row["summary"] and row["summary_n"] >= len(items)):
            continue
        prompt = ASK[lang] + "\n\n" + context_text(items, lang)
        try:
            out = ctx.ai(prompt, system=SYSTEM[lang], max_tokens=600, timeout=AI_TIMEOUT, background=True)
        except AIError as exc:
            set_ai_state(conn, False, exc)
            return done
        summary, points = parse(out)
        if not summary:
            continue
        with conn:
            conn.execute("UPDATE stories SET summary = ?, points = ?, summary_n = ?, summary_full = ?, summary_at = ?, summary_lang = ? WHERE id = ?",
                         (summary, json.dumps(points, ensure_ascii=False), len(items),
                          int(all(i["read_state"] == "full" for i in items)), clock.ts(), lang, sid))
        done += 1
    set_ai_state(conn, True)
    return done


# --- Digest ------------------------------------------------------------------------------------------------------------------------

def digest_bullets(uctx, conn, stories: list[dict]) -> tuple[list[dict], bool]:
    """([{"text", "stories"}], made by the model). ``stories``: the window's rows (``rows`` of model), best first."""
    top = stories[:12]
    if not top:
        return [], False
    lang = _lang(uctx.lang)
    fallback = [{"text": s["title"], "stories": [s["id"]]} for s in top[:6]]
    if not uctx.ai_available():
        set_ai_state(conn, False, "no model")
        return fallback, False
    lines = []
    for n, s in enumerate(top, 1):
        body = s["summary"] or s["extract"] or ""
        lines.append(f"[{n}] {s['title']} ({s['source']})\n{text_mod.clip(body, 600)}")
    prompt = DIGEST_ASK[lang].format(who=uctx.user.name if uctx.user else "") + "\n\n" + "\n\n".join(lines)
    try:
        out = uctx.ai(prompt, system=SYSTEM[lang], max_tokens=700, timeout=AI_TIMEOUT, background=True)
    except AIError as exc:
        set_ai_state(conn, False, exc)
        return fallback, False
    bullets = []
    for line in (out or "").splitlines():
        m = re.match(r"^\s*(?:[-•*]|\d+[.)])\s*(.+)$", line)
        if not m:
            continue
        body = m.group(1).strip()
        refs = [int(x) for x in re.findall(r"\[(\d{1,2})\]", body)]
        ids = []
        for r in refs:
            if 1 <= r <= len(top) and top[r - 1]["id"] not in ids:
                ids.append(top[r - 1]["id"])
        text = re.sub(r"\s*\[\d{1,2}\]", "", body).strip(" .;") + "."
        if ids and len(text) > 3:
            bullets.append({"text": text_mod.clip(text, 280), "stories": ids})
    if len(bullets) < 3:
        return fallback, False
    used = {i for b in bullets for i in b["stories"]}
    for st in top:                                   # 5 bullets at least: the best stories not mentioned, by their title
        if len(bullets) >= 5:
            break
        if st["id"] not in used:
            bullets.append({"text": st["title"], "stories": [st["id"]]})
    set_ai_state(conn, True)
    return bullets[:8], True
