"""The household's shopping note in Notes (Meals 1.3.0).

The shopping list itself has always been the household's (one table, no owner). What was per person until 1.2.0 is the
checklist note "Envoyer vers Notes" keeps up to date: each person had their own, private in Notes, so two people
shopping together saw two different lists. Since 1.3.0 there is one note for the household:

- its id and owner are kept in Meals' shared state (``NOTE_STATE``, ``shared=True``): ``{"id", "owner", "older"}``;
- "Envoyer vers Notes" updates it (``notes__set_items``) whoever sends; when the note is gone or not reachable yet, the
  sender makes a new one, which becomes the household's (the previous one goes to ``older``);
- the ``household_note`` job (hourly, and at once after a send that made or adopted a note) shares it, to read and
  write, with everyone who has Meals on their Apps page (``notes__share_note``, Notes 1.6.0), and merges into it the
  notes it replaces: the per-person notes of Meals 1.1 / 1.2 and the ``older`` ones. Items still unticked there and not
  on the household note are appended, so nothing typed in one of them is lost; the old notes stay where they are.

Only public actions of Notes are used (the app never imports Notes), as the person who owns each note.
"""
from __future__ import annotations

from .ingredients import fold

NOTE_STATE = "shopping_note"          # shared: the household's note; per person (before 1.3.0): that person's note
JOB = "household_note"
GATE = "meals__find_recipes"          # present in a person's actions when Meals is on their Apps page


def household(ctx) -> dict:
    value = ctx.get_state(NOTE_STATE, shared=True)
    return value if isinstance(value, dict) else {}


def _older(state) -> list[dict]:
    return [o for o in state.get("older") or [] if isinstance(o, dict) and o.get("id")]


def send(ctx, items: list[str], title: str):
    """Put ``items`` on the household's note as the current person. Returns ``(result, updated)``: the Notes answer
    (with the note's ``id``) and whether an existing note was updated; ``(None, False)`` when Notes refuses."""
    actions = ctx.actions()
    state = household(ctx)
    note_id = state.get("id")
    legacy = ctx.get_state(NOTE_STATE)                  # this person's own note, from Meals 1.1 / 1.2
    candidates = [(note_id, state.get("owner"))] if note_id else []
    if legacy and str(legacy) != str(note_id):
        candidates.append((str(legacy), ctx.user.id))
    got, used = None, None
    if "notes__set_items" in actions:
        for cid, owner in candidates:
            try:
                got = ctx.call_action("notes__set_items", id=str(cid), items=items[:200], title=title)
                used = (str(cid), owner)
                break
            except (KeyError, ValueError):
                continue                                    # deleted, in the trash, or not shared with them (yet)
    updated = got is not None
    if got is None:
        try:
            got = ctx.call_action("notes__create_note", title=title, items=items[:200])
        except (KeyError, ValueError):
            return None, False
        if not (isinstance(got, dict) and got.get("id")):
            return got, False
        used = (str(got["id"]), ctx.user.id)
    changed = used[0] != (str(note_id) if note_id else None)
    if changed:
        older = _older(state)
        if note_id:
            older.append({"id": str(note_id), "owner": state.get("owner")})
        ctx.set_state(NOTE_STATE, {"id": used[0], "owner": used[1], "older": older[-20:]}, shared=True)
    if legacy:
        if str(legacy) != used[0]:
            st = household(ctx)
            st["older"] = (_older(st) + [{"id": str(legacy), "owner": ctx.user.id}])[-20:]
            ctx.set_state(NOTE_STATE, st, shared=True)
        ctx.set_state(NOTE_STATE, None)
        changed = True
    if changed or not state.get("shared_with_all"):
        try:
            ctx.run_job(JOB)                                # share it and merge the older notes, in the background
        except Exception:
            pass
    return got, updated


def _texts(note) -> list[tuple[str, bool]]:
    return [(str(i.get("text") or ""), bool(i.get("ticked"))) for i in (note or {}).get("items") or []]


def household_job(ctx):
    """Share the household's note with every Meals member and merge the notes it replaces into it (see the module).
    Runs without a user; acts as each note's owner through ``ctx.for_user``. Safe to repeat."""
    members, contexts = [], {}
    for p in ctx.people(include_self=True):
        c = ctx.for_user(p.id)
        if c is None:
            continue
        contexts[p.id] = c
        try:
            if GATE in c.actions():
                members.append(p.id)
        except Exception:
            continue
    state = household(ctx)
    older = _older(state)
    legacy_holders = []
    for uid in members:
        legacy = contexts[uid].get_state(NOTE_STATE)
        if legacy:
            legacy_holders.append(uid)
            if all(str(o["id"]) != str(legacy) for o in older):
                older.append({"id": str(legacy), "owner": uid})

    def as_owner(owner):
        try:
            return contexts.get(int(owner))
        except (TypeError, ValueError):
            return None

    def read(note_id, owner):
        c = as_owner(owner)
        if c is None:
            return None
        try:
            note = c.call_action("notes__read_note", id=str(note_id))
        except (KeyError, ValueError):
            return None
        return note if isinstance(note, dict) and note.get("kind") == "list" and note.get("mine", True) else None

    current = None
    if state.get("id"):
        note = read(state["id"], state.get("owner"))
        if note is not None:
            current = (str(state["id"]), int(state["owner"]), note)
    if current is None:                                 # adopt the fullest of the older notes
        best = None
        for o in older:
            note = read(o["id"], o["owner"])
            if note is not None:
                left = sum(1 for _, ticked in _texts(note) if not ticked)
                if best is None or left > best[0]:
                    best = (left, (str(o["id"]), int(o["owner"]), note))
        current = best[1] if best else None
    if current is None:
        if older or state:
            ctx.set_state(NOTE_STATE, {"older": older[-20:]} if older else None, shared=True)
        return {"note": None}
    cur_id, owner, note = current
    owner_ctx = contexts[owner]
    have = {fold(t).strip() for t, _ in _texts(note)}
    extras, merged = [], []
    for o in older:
        if str(o["id"]) == cur_id:
            continue
        other = read(o["id"], o["owner"])
        if other is not None:
            for text, ticked in _texts(other):
                key = fold(text).strip()
                if text.strip() and not ticked and key not in have:
                    have.add(key)
                    extras.append(text.strip())
        merged.append(str(o["id"]))
    if extras:
        owner_ctx.call_action("notes__add_to_note", id=cur_id, items=extras[:200])
    shared_with_all = False
    others = [str(uid) for uid in members if uid != owner]
    if "notes__share_note" in owner_ctx.actions():
        try:
            owner_ctx.call_action("notes__share_note", id=cur_id, people=others, role="write")
            shared_with_all = True
        except (KeyError, ValueError):
            pass
    elif not others:
        shared_with_all = True
    for uid in legacy_holders:
        contexts[uid].set_state(NOTE_STATE, None)
    ctx.set_state(NOTE_STATE, {"id": cur_id, "owner": owner, "older": [], "shared_with_all": shared_with_all}, shared=True)
    return {"note": cur_id, "merged": merged, "added": len(extras), "shared_with": others if shared_with_all else []}
