"""What the pages show, computed for one person: note cards, the editor of one note, the rail with labels and the
filter chips (same rules as the reference app)."""
from __future__ import annotations

from datetime import datetime

from . import model

RAIL_LABELS = 50
FILTER_LABELS = 12
SNIPPET_LINES = 10


def when(ctx, ts) -> str:
    """"14:32" today, "3 nov." this year, "3 nov. 2025" before."""
    if not ts:
        return ""
    tz = ctx.now().tzinfo
    d = datetime.fromtimestamp(ts, tz)
    today = ctx.now().date()
    if d.date() == today:
        return d.strftime("%H:%M")
    label = f"{d.day} {ctx.t('date.months_short')[d.month - 1]}"
    return label if d.year == today.year else f"{label} {d.year}"


def people_map(ctx) -> dict:
    return {p.id: p for p in ctx.people(include_self=True)}


def tags_map(ctx) -> dict:
    return {t.id: t for t in ctx.tags()}


def edited_label(ctx, n, people) -> str:
    who = people.get(n["edited_by"])
    stamp = when(ctx, n["updated_at"])
    if who and n["edited_by"] != ctx.user.id:
        return ctx.t("notes.edited_by", when=stamp, name=who.name)
    return ctx.t("notes.edited", when=stamp)


def _split_items(rows):
    """(unticked in display order with their depth, ticked)."""
    ordered = model.ordered_items(None, None, rows)
    top_checked = {r["id"] for r in ordered if not r["parent_id"] and r["checked"]}
    open_, ticked = [], []
    for r in ordered:
        r = dict(r)
        r["depth"] = 1 if r["parent_id"] else 0
        if r["checked"] or (r["parent_id"] in top_checked):
            if r["parent_id"] and r["parent_id"] not in top_checked:
                r["depth"] = 0
            ticked.append(r)
        else:
            open_.append(r)
    return open_, ticked


def reminder_view(ctx, r) -> dict | None:
    """A reminder as the chip shows it: "Tomorrow, 08:00", "Mon 12 Dec", overdue or not, its repeat."""
    if not r:
        return None
    now = ctx.now()
    at = model.next_moment(r, now.tzinfo, now)
    today = now.date()
    d = at.date()
    if d == today:
        day = ctx.t("notes.reminder.today")
    elif d == today + model.timedelta(days=1):
        day = ctx.t("notes.reminder.tomorrow")
    elif 0 < (d - today).days < 7:
        day = ctx.t(f"notes.wd.{d.weekday()}")
    else:
        day = f"{d.day} {ctx.t(f'notes.mon.{d.month}')}" + (f" {d.year}" if d.year != today.year else "")
    label = day + (f", {r['time']}" if r["time"] else "")
    return {"due": r["due"], "time": r["time"] or "", "repeat": r["repeat"] or "", "label": label,
            "overdue": at < now, "at": at.isoformat(), "repeat_label": ctx.t(f"notes.reminder.repeat.{r['repeat']}") if r["repeat"] else ""}


def card(ctx, n, rows, member_ids, label_ids, people, tags, reminder=None, imgs=()) -> dict:
    """A note as a card of the grid."""
    open_, ticked = _split_items(rows or [])
    first_item = (rows or [{}])[0].get("text", "") if rows else ""
    lines = [line for line in (n["body_text"] or "").split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    snippet = lines[:SNIPPET_LINES]
    shared_ids = ([n["owner_id"]] + list(member_ids)) if member_ids else []
    others = [people[u] for u in shared_ids if u in people and u != ctx.user.id]
    changed = ""
    if member_ids and n["change_seq"] > n["seen_seq"] and n["edited_by"] and n["edited_by"] != ctx.user.id:
        who = people.get(n["edited_by"])
        changed = ctx.t("notes.card.changed_by", name=who.name) if who else ctx.t("notes.card.changed")
    return {
        "id": n["id"], "kind": n["kind"], "title": n["title"].strip(), "color": n["color"],
        "display_title": model.display_title({**n, "first_item": first_item}, ctx.t("notes.untitled")),
        "snippet": snippet, "cut": len(lines) > SNIPPET_LINES,
        "preview": open_[:model.PREVIEW_ITEMS], "more": max(0, len(open_) - model.PREVIEW_ITEMS), "ticked": len(ticked),
        "empty": not n["title"].strip() and not n["body_text"].strip() and not rows,
        "pinned": n["pinned"], "archived": n["archived"], "trashed": n["trashed"], "is_owner": n["is_owner"],
        "labels": [tags[t] for t in label_ids if t in tags],
        "shared": bool(member_ids), "people": others[:5],
        "owner_name": people[n["owner_id"]].name if n["owner_id"] in people else "",
        "changed": changed,
        "reminder": reminder_view(ctx, reminder), "can_edit": n["can_edit"],
        "images": [{"id": i["id"], "url": ctx.url(f"/n/{n['id']}/images/{i['id']}"), "w": i["width"], "h": i["height"]} for i in imgs][:4],
        "n_images": len(imgs),
    }


def cards(ctx, found) -> list[dict]:
    ids = [n["id"] for n in found]
    rows = model.items_by_note(ctx, ids)
    mem = model.members_by_note(ctx, ids)
    labs = model.labels_by_note(ctx, ids)
    rems = model.reminders_by_note(ctx, ids)
    imgs = model.images_by_note(ctx, ids)
    people = people_map(ctx)
    tags = tags_map(ctx)
    return [card(ctx, n, rows.get(n["id"], []), mem.get(n["id"], []), labs.get(n["id"], []), people, tags, rems.get(n["id"]),
                 imgs.get(n["id"], [])) for n in found]


def rail(ctx) -> dict:
    counts = model.label_counts(ctx)
    labels = [{"tag": t, "count": counts.get(t.id, 0)} for t in ctx.tags()]
    return {"labels": [x for x in labels if x["count"]][:RAIL_LABELS], "all_labels": labels,
            "reminders": len(model.my_reminders(ctx))}


def filters(ctx) -> dict:
    kinds = model.has_kind(ctx)
    counts = model.label_counts(ctx)
    used = [t for t in ctx.tags() if counts.get(t.id)]
    return {"lists": kinds["lists"], "shared": kinds["shared"], "labels": used[:FILTER_LABELS], "colors": model.colors_used(ctx)}


def editor(ctx, note_id) -> dict:
    """Everything the note editor shows (dialog on a wide screen, full page on a phone)."""
    n = model.get_note(ctx, note_id)
    people = people_map(ctx)
    rows = model.items(ctx, n["id"]) if n["kind"] == "list" else []
    open_, ticked = _split_items(rows)
    member_ids = model.members(ctx, n["id"])
    tags = tags_map(ctx)
    mine = model.my_label_ids(ctx, n["id"])
    owner = people.get(n["owner_id"])
    shared_names = [people[u].name for u in member_ids if u in people]
    if not member_ids:
        shared_line = ""
    elif n["is_owner"]:
        shared_line = ctx.t("notes.shared_with", name=shared_names[0]) if len(shared_names) == 1 else ctx.t("notes.shared_with_n", n=len(shared_names))
    else:
        shared_line = ctx.t("notes.owner_note", name=owner.name if owner else "")
    return {
        "note": n, "open": open_, "ticked": ticked, "labels": [tags[t] for t in mine if t in tags], "label_ids": mine,
        "all_tags": list(tags.values()),
        "owner": owner, "members": [people[u] for u in member_ids if u in people], "member_ids": member_ids,
        "addable": [p for p in ctx.people() if p.id not in member_ids and p.id != n["owner_id"]],
        "shared_line": shared_line, "edited": edited_label(ctx, n, people),
        "can_to_tasks": "tasks__add_tasks" in ctx.actions(),
        "can_suggest": ctx.ai_available() and not n["trashed"] and n["can_edit"],
        "colors": model.COLORS,
        "roles": model.member_roles(ctx, n["id"]),
        "reminder": reminder_view(ctx, model.get_reminder(ctx, n["id"])),
        "images": [{"id": i["id"], "url": ctx.url(f"/n/{n['id']}/images/{i['id']}"), "w": i["width"], "h": i["height"]}
                   for i in model.images(ctx, n["id"])],
        "max_images": model.MAX_IMAGES,
        "today": ctx.now().date().isoformat(), "late_ok": ctx.now().hour < 17,
    }


def draft(ctx, kind="text") -> dict:
    """The editor of a note not created yet (the composer): nothing goes to the server before it is closed."""
    tags = tags_map(ctx)
    return {
        "note": {"id": "", "kind": kind, "title": "", "body_html": "", "color": "default", "pinned": False, "archived": False,
                 "trashed": False, "is_owner": True, "revision": 0, "ticked_open": 0, "can_edit": True, "role": "owner"},
        "open": [], "ticked": [], "labels": [], "label_ids": [], "all_tags": list(tags.values()), "owner": None, "members": [],
        "member_ids": [], "addable": ctx.people(), "shared_line": "", "edited": "", "can_to_tasks": False, "can_suggest": False, "colors": model.COLORS,
        "roles": {}, "reminder": None, "images": [], "max_images": model.MAX_IMAGES,
    }
