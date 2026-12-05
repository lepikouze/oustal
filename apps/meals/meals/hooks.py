"""What Meals gives the core: the Today card (today's meals), the morning summary ("Ce soir : …"), recents, search,
palette commands ("recette …", "ajoute … aux courses", "menu …"), the actions of the assistant and Hermes (find a
recipe, add to the menu, add to the shopping list, this week's menu), the public action the Calendar reads
(``meals__meals_between``), Ask AI's context. Everything is shared by the household; the core only calls these hooks
for people who have Meals on their Apps page."""
from __future__ import annotations

import re
from datetime import date, timedelta

from oustal_sdk import CardLine, CommandResult, Day, RecentItem, SearchResult, TodayCard
from oustal_sdk.when import parse as parse_when

from . import ingredients as ing_mod
from . import model, views

AI_BRIEF = ("Meals is the household's shared recipe box, week menu and shopping list (no nutrition tracking, no web "
            "access). Use meals__find_recipes to find recipes (words in the title, ingredients or tags), meals__recipes_with "
            "for the household's recipes that use foods at hand, meals__get_recipe to read one, meals__save_recipe to keep a "
            "recipe you wrote when the person wants it, meals__add_to_plan to put a recipe or a free text (\"restes\", "
            "\"resto\") on a day's lunch or dinner, meals__fill_week to fill only the empty meals of a week with the "
            "household's recipes (varied, quick ones on weekday evenings, never in the past), meals__week_menu for the menu "
            "of a week (with its empty meals), meals__add_to_shopping_list to add items (free text like \"2 l de lait\") or "
            "a recipe's ingredients, meals__add_week_to_shopping_list for everything the week's menu needs (never counted "
            "twice), meals__shopping_list for the list by aisle, meals__clear_ticked_items to remove what was bought. "
            "Every change can be undone.")


def _tag_names(ctx) -> dict:
    try:
        return {t.id: t.name for t in ctx.tags()}
    except Exception:
        return {}


# --- Today, the day, recents, search --------------------------------------------------------------------------------------

def _today_meals(ctx):
    conn = model.db(ctx)
    today = ctx.now().date()
    return conn, today, model.plan_between(conn, today, today + timedelta(days=1))


def today_card(ctx):
    conn, today, meals = _today_meals(ctx)
    lines = [CardLine(text=m["name"], detail=views.slot_label(ctx, m["slot"]),
                      link=f"/r/{m['recipe_id']}?s={m['servings']}" if m["live"] else f"/plan?w={model.monday(today).isoformat()}")
             for m in meals]
    return TodayCard(key="meals", title=ctx.t("meals.card.title"), icon="utensils", link="/plan", link_label=ctx.t("meals.card.open"),
                     lines=lines, empty=ctx.t("meals.card.empty"))


def day(ctx):
    conn, today, meals = _today_meals(ctx)
    if not meals:
        return None
    dinner = next((m for m in meals if m["slot"] == "dinner"), None)
    if dinner:
        bit = ctx.t("meals.day.tonight", title=dinner["name"])
    else:
        m = meals[-1]
        bit = ctx.t("meals.day.slot", slot=views.slot_label(ctx, m["slot"]), title=m["name"])
    return Day(summary=[bit], highlights=[f"{views.slot_label(ctx, m['slot'])} : {m['name']}" if ctx.lang == "fr"
                                          else f"{views.slot_label(ctx, m['slot'])}: {m['name']}" for m in meals])


def recent(ctx, kind, entity_id):
    if kind != "recipe":
        return None
    conn = model.db(ctx)
    try:
        r = model.get(conn, entity_id)
    except model.NotFound:
        return None
    return RecentItem(title=r["title"], link=f"/r/{r['id']}", detail=views.minutes(r["total_min"], views.lang(ctx)), icon="chef-hat")


def search(ctx, query):
    conn = model.db(ctx)
    out = []
    for r in model.recipes(conn, ctx.user.id, query=query, tag_names=_tag_names(ctx), limit=8):
        detail = " · ".join(x for x in [views.minutes(r["total_min"], views.lang(ctx)), ctx.t("meals.servings_n", n=r["servings"])] if x)
        out.append(SearchResult(title=r["title"], link=f"/r/{r['id']}", detail=detail, icon="chef-hat"))
    return out


def ai_context(ctx, path):
    m = re.match(r"^/r/(\d+)", path or "")
    conn = model.db(ctx)
    if m:
        try:
            r = model.get(conn, int(m.group(1)))
        except model.NotFound:
            return ""
        from . import export
        return f"Recipe {r['id']} on screen:\n" + export.plain(r, None, views.lang(ctx))[:3000]
    if (path or "").startswith("/shopping"):
        lines = []
        for g in model.grouped(conn, views.lang(ctx)):
            lines.append(ctx.t(f"meals.aisle.{g['aisle']}") + ":")
            lines += [f"- [{i['id']}] {i['text']}{' (ticked)' if i['checked'] else ''}" for i in g["items"]]
        return "Shopping list on screen, by aisle:\n" + ("\n".join(lines[:120]) or "(empty)")
    if (path or "").startswith("/plan"):
        w = re.search(r"[?&]w=(\d{4}-\d{2}-\d{2})", path or "")
        return week_text(ctx, conn, model.monday(model.parse_day(w.group(1)) if w else ctx.now().date()))
    return ""


def week_text(ctx, conn, start):
    meals = model.plan_between(conn, start, start + timedelta(days=7))
    lines = [f"- {m['day']} {m['slot']}: {m['name']}" for m in meals]
    return f"Menu of the week from {start.isoformat()}:\n" + ("\n".join(lines) or "(nothing planned)")


def to_text(ctx):
    conn = model.db(ctx)
    rows = model.recipes(conn, ctx.user.id, limit=30)
    recipes = "\n".join(f"- [{r['id']}] {r['title']}" for r in rows) or "(none)"
    left = sum(1 for i in model.shopping(conn) if not i["checked"])
    return f"Meals recipes:\n{recipes}\n{week_text(ctx, conn, model.monday(ctx.now().date()))}\nShopping list: {left} items left."


def badge(ctx):
    return None


# --- Palette commands ----------------------------------------------------------------------------------------------------

def _best_recipe(ctx, conn, text):
    rows = model.recipes(conn, ctx.user.id, query=text, tag_names=_tag_names(ctx), limit=5)
    if not rows:
        return None
    exact = [r for r in rows if ing_mod.fold(r["title"]) == ing_mod.fold(text)]
    return (exact or rows)[0]


def recipe_preview(ctx, text):
    q = (text or "").strip()
    if not q:
        return ctx.t("meals.cmd.recipe_open"), ""
    best = _best_recipe(ctx, model.db(ctx), q)
    if best:
        return ctx.t("meals.cmd.recipe_found", title=best["title"]), views.minutes(best["total_min"], views.lang(ctx))
    return ctx.t("meals.cmd.recipe_search", q=q[:60]), ""


def recipe_run(ctx, text):
    from urllib.parse import quote
    q = (text or "").strip()
    if not q:
        return CommandResult(message="", link="/")
    best = _best_recipe(ctx, model.db(ctx), q)
    if best:
        return CommandResult(message="", link=f"/r/{best['id']}")
    return CommandResult(message="", link=f"/?q={quote(q)}")


def split_items(text) -> list[str]:
    """"lait, 6 œufs et 200 g de beurre" → three items (commas, "et", "and", new lines)."""
    text = re.sub(r"\s+(?:aux|à la liste de|à la liste des|sur la liste de)\s+courses\s*$|\s+to (?:the )?shopping(?: list)?\s*$", "",
                  (text or "").strip(), flags=re.I)
    parts = re.split(r"\s*[,;\n]\s*|\s+(?:et|and|\+)\s+", text)
    return [p.strip(" .") for p in parts if p.strip(" .")][:40]


def shopping_preview(ctx, text):
    items = split_items(text)
    if not items:
        return ctx.t("meals.cmd.shop_open"), ""
    return ctx.t("meals.cmd.shop_add", items=" · ".join(items)[:150]), ctx.t("meals.cmd.shop_hint")


def shopping_run(ctx, text):
    items = split_items(text)
    if not items:
        return CommandResult(message="", link="/shopping")
    conn = model.db(ctx)
    model.add_to_list(conn, ctx.user.id, [(ing_mod.parse(i, lang=views.lang(ctx)), "") for i in items], manual=True)
    return CommandResult(message=ctx.t("meals.cmd.shop_done", n=len(items)), link="/shopping")


_SLOT_WORDS = [(r"\b(?:petit[- ]d[ée]jeuner|matin|breakfast|morning)\b", "breakfast"),
               (r"\b(?:midi|d[ée]jeuner|lunch|noon)\b", "lunch"),
               (r"\b(?:go[uû]ter|snack)\b", "snack"),
               (r"\b(?:soir|d[îi]ner|dinner|tonight|evening|ce soir)\b", "dinner")]


def parse_menu(ctx, text):
    """(day, slot, the rest) of "mardi soir dal" / "demain midi restes" / "friday dinner pizza"."""
    today = ctx.now().date()
    rest = text or ""
    slot = None
    for rx, s in _SLOT_WORDS:
        m = re.search(rx, rest, re.I)
        if m:
            slot = s
            rest = (rest[:m.start()] + " " + rest[m.end():]).strip()
            break
    w = parse_when(rest, today)
    d = w.day or today
    if slot is None and w.time:
        h = int(w.time[:2])
        slot = "breakfast" if h < 11 else "lunch" if h < 15 else "snack" if h < 18 else "dinner"
    rest = re.sub(r"^(?:le|la|du|de|pour|for|on|at)\s+|\s+(?:le|la|for|on)$", "", (w.rest or "").strip(), flags=re.I).strip(" :,")
    return d, slot or "dinner", rest


def menu_preview(ctx, text):
    if not (text or "").strip():
        return ctx.t("meals.cmd.menu_open"), ""
    conn = model.db(ctx)
    d, slot, rest = parse_menu(ctx, text)
    if not rest:
        return ctx.t("meals.cmd.menu_open"), views.day_label(d, views.lang(ctx))
    best = _best_recipe(ctx, conn, rest)
    name = best["title"] if best else rest
    return ctx.t("meals.cmd.menu_set", title=name, day=views.day_label(d, views.lang(ctx)), slot=views.slot_label(ctx, slot)), \
        ctx.t("meals.cmd.menu_recipe") if best else ctx.t("meals.cmd.menu_free")


def menu_run(ctx, text):
    conn = model.db(ctx)
    if not (text or "").strip():
        return CommandResult(message="", link="/plan")
    d, slot, rest = parse_menu(ctx, text)
    if not rest:
        return CommandResult(message="", link=f"/plan?w={model.monday(d).isoformat()}")
    best = _best_recipe(ctx, conn, rest)
    model.set_meal(conn, ctx.user.id, d.isoformat(), slot, recipe_id=best["id"] if best else None, title="" if best else rest)
    name = best["title"] if best else rest
    return CommandResult(message=ctx.t("meals.plan.set_done", title=name, day=views.day_label(d, views.lang(ctx)), slot=views.slot_label(ctx, slot)),
                         link=f"/plan?w={model.monday(d).isoformat()}")


# --- AI actions (chat, AI tasks, Hermes) and the Calendar's public action --------------------------------------------------------

def _recipe_json(ctx, r, full=False):
    out = {"id": r["id"], "title": r["title"], "servings": r["servings"], "total_minutes": r["total_min"],
           "link": f"/apps/meals/r/{r['id']}"}
    if full:
        out.update(description=r["description"], prep_minutes=r["prep_min"], cook_minutes=r["cook_min"],
                   ingredients=[ing_mod.line_text(i) for i in r["ingredients"]], steps=[s["text"] for s in r["steps"]],
                   source=r["source_url"], tags=[n for i, n in _tag_names(ctx).items() if i in model.tag_ids(model.db(ctx), ctx.user.id, r["id"])])
    return out


def ai_find(ctx, query="", tag="", favourites=False, limit=10):
    conn = model.db(ctx)
    names = _tag_names(ctx)
    tag_id = None
    if tag:
        want = ing_mod.fold(tag).lstrip("#").strip()
        tag_id = next((i for i, n in names.items() if ing_mod.fold(n) == want or ing_mod.fold(n).rstrip("s") == want.rstrip("s")), None)
        if tag_id is None:
            return {"recipes": [], "note": f"no tag named {tag!r}", "tags": sorted(names.values())}
    rows = model.recipes(conn, ctx.user.id, query=query or "", tag=tag_id, favourites=bool(favourites), tag_names=names,
                         limit=max(1, min(30, int(limit or 10))))
    return {"recipes": [{**_recipe_json(ctx, r), "tags": [names[t] for t in r["tag_ids"] if t in names]} for r in rows]}


def ai_get(ctx, id):
    conn = model.db(ctx)
    try:
        return _recipe_json(ctx, model.get(conn, id), full=True)
    except model.NotFound:
        return {"error": f"no recipe {id}"}


def ai_add_to_plan(ctx, date="", slot="dinner", recipe_id=None, title="", servings=None):
    conn = model.db(ctx)
    d = model.parse_day(date) or ctx.now().date()
    if slot not in model.SLOTS:
        return {"error": f"slot must be one of {model.SLOTS}"}
    try:
        _, token = model.set_meal(conn, ctx.user.id, d.isoformat(), slot, recipe_id=recipe_id, title=title or "", servings=servings)
    except model.NotFound:
        return {"error": f"no recipe {recipe_id}"}
    except ValueError as exc:
        return {"error": f"not planned: {exc}"}
    m = next((x for x in model.plan_between(conn, d, d + timedelta(days=1)) if x["slot"] == slot), None)
    return {"planned": {"date": d.isoformat(), "slot": slot, "title": m["name"] if m else title, "servings": m["servings"] if m else None},
            "undo": token}


def ai_add_to_shopping(ctx, items=None, recipe_id=None, servings=None):
    conn = model.db(ctx)
    batch = [(ing_mod.parse(str(i), lang=views.lang(ctx)), "") for i in (items or []) if str(i).strip()]
    if recipe_id:
        try:
            batch += model.recipe_items(conn, recipe_id, servings)
        except model.NotFound:
            return {"error": f"no recipe {recipe_id}"}
    if not batch:
        return {"error": "nothing to add"}
    touched, token = model.add_to_list(conn, ctx.user.id, batch, manual=not recipe_id)
    rows = {r["id"]: r for r in model.shopping(conn)}
    return {"list": [ing_mod.line_text(model.item_ingredient(rows[i])) for i in dict.fromkeys(touched) if i in rows], "undo": token}


def ai_week_menu(ctx, start=""):
    conn = model.db(ctx)
    d = model.parse_day(start) or ctx.now().date()
    a = model.monday(d)
    meals = model.plan_between(conn, a, a + timedelta(days=7))
    taken = {(m["day"], m["slot"]) for m in meals}
    today = ctx.now().date()
    empty = [{"date": (a + timedelta(days=i)).isoformat(), "slot": s} for i in range(7) for s in model.slots(conn)
             if a + timedelta(days=i) >= today and ((a + timedelta(days=i)).isoformat(), s) not in taken]
    return {"week_of": a.isoformat(), "meals": [{"date": m["day"], "slot": m["slot"], "title": m["name"], "servings": m["servings"],
                                                  "recipe_id": m["recipe_id"] if m["live"] else None} for m in meals],
            "empty": empty}


def ai_recipes_with(ctx, have=""):
    """The household's recipes that use the most of the foods at hand (read by code, no model)."""
    from . import ai as ai_mod
    found = ai_mod.matching_recipes(model.db(ctx), str(have or "")[:600], limit=8)
    return {"recipes": found, "note": "uses = foods at hand it needs, missing = its other ingredients"}


def _lines(value):
    if isinstance(value, list):
        return "\n".join(str(x).strip() for x in value if str(x).strip())
    return str(value or "").strip()


def ai_save_recipe(ctx, title="", ingredients=None, steps=None, servings=4, prep_min=None, cook_min=None):
    """Keep a recipe the model wrote (marked "Proposée par l'IA", with a note to check it): Undo deletes it."""
    conn = model.db(ctx)
    ings, stp = _lines(ingredients), _lines(steps)
    if not str(title or "").strip() or not ings:
        return {"error": "a title and ingredients are needed"}
    rid = model.create(conn, ctx.user.id, {"title": title, "servings": servings, "prep_min": prep_min, "cook_min": cook_min,
                                           "ingredients": ings, "steps": stp, "origin": "ai", "notes": ctx.t("meals.ai.note_origin")})
    return {"saved": {"id": rid, "title": model.get(conn, rid)["title"], "link": f"/r/{rid}"},
            "undo": model.created_undo(conn, ctx.user.id, rid, "recipe_ai")}


def ai_fill_week(ctx, entries=None):
    """Several meals at once, only in empty slots from today on: ``[{date, slot, recipe_id}]``. One Undo for all."""
    conn = model.db(ctx)
    today = ctx.now().date()
    wanted, skipped = [], []
    for e in entries or []:
        e = e if isinstance(e, dict) else {}
        d = model.parse_day(e.get("date"))
        slot = e.get("slot") or "dinner"
        if d is None or d < today or slot not in model.SLOTS:
            skipped.append({**e, "why": "past day or bad date/slot"})
            continue
        wanted.append((d.isoformat(), slot, model._int(e.get("recipe_id"))))
    n, token = model.fill_plan(conn, ctx.user.id, wanted)
    return {"planned": n, "skipped": skipped, "note": "slots already planned and unknown recipes are left alone", "undo": token}


def ai_add_week_to_shopping(ctx, start=""):
    conn = model.db(ctx)
    a = model.monday(model.parse_day(start) or ctx.now().date())
    summary, token = model.add_plan_to_list(conn, ctx.user.id, a)
    return {"week_of": a.isoformat(), **{k: summary.get(k) for k in ("added", "updated", "skipped", "removed")}, "undo": token}


def ai_shopping_list(ctx):
    conn = model.db(ctx)
    return {"aisles": [{"aisle": ctx.t(f"meals.aisle.{g['aisle']}"),
                        "items": [{"id": r["id"], "text": r["text"], "ticked": bool(r["checked"])} for r in g["items"]]}
                       for g in model.grouped(conn, views.lang(ctx))]}


def ai_clear_ticked(ctx):
    n, token = model.clear_checked(model.db(ctx), ctx.user.id)
    return {"removed": n, "undo": token}


def ai_undo(ctx, args, result):
    if isinstance(result, dict) and result.get("undo"):
        model.apply_undo(model.db(ctx), ctx.user.id, result["undo"])


def meals_between(ctx, start, end):
    """Public action for the Calendar: the meals planned from ``start`` to ``end`` (excluded), read only."""
    conn = model.db(ctx)
    a, b = model.parse_day(start), model.parse_day(end)
    if a is None or b is None or b <= a:
        return {"meals": []}
    b = min(b, a + timedelta(days=400))
    return {"meals": [{"date": m["day"], "slot": m["slot"], "slot_label": views.slot_label(ctx, m["slot"]),
                       "time": model.SLOT_TIMES.get(m["slot"], ""), "title": m["name"],
                       "recipe_id": m["recipe_id"] if m["live"] else None,
                       "link": f"/r/{m['recipe_id']}?s={m['servings']}" if m["live"] else f"/plan?w={model.monday(date.fromisoformat(m['day'])).isoformat()}"}
                      for m in model.plan_between(conn, a, b)]}


def purge_job(ctx):
    return model.purge(model.db(ctx))
