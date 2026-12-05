"""Tasks 1.3.0: a shared list read only or read and write (enforced everywhere: pages, actions, AI actions, palette
commands, Today, undo), existing shares kept writing, and tags moved to the core's tags."""
from __future__ import annotations

import importlib
import json
import sqlite3

from tasks_kit import tk  # noqa: F401  (fixture)

APP = "/apps/tasks"


def model_of(tk):
    return importlib.import_module(tk.core.host.loaded["tasks"].module_name + ".model")


def setup_read_only(tk):
    claire, cc = tk.add_user("claire")
    h = tk.headers()
    lst = tk.client.post(APP + "/lists/new", data={"name": "Courses communes", "share[]": [str(claire["id"])],
                                                   f"role_{claire['id']}": "read"}, headers=h).json()
    tid = tk.add("pommes demain 10h", list_id=str(lst["id"]))
    with tk.ctx() as ctx:
        step = model_of(tk).add_step(ctx, tid, "bio")["id"]
    return claire, cc, lst["id"], tid, step


def test_list_dialog_offers_the_two_roles(tk):
    claire, cc = tk.add_user("claire")
    lst = tk.client.post(APP + "/lists/new", data={"name": "L", "share[]": [str(claire["id"])]}, headers=tk.headers()).json()
    page = tk.client.get(f"{APP}/lists/{lst['id']}").text
    assert f'name="role_{claire["id"]}"' in page and "Lecture et écriture" in page and ">Lecture<" in page
    with tk.ctx() as ctx:
        assert model_of(tk).member_roles(ctx, lst["id"]) == {claire["id"]: "write"}        # default: read and write
    tk.client.post(f"{APP}/lists/{lst['id']}", data={"name": "L", "form": "list", "share[]": [str(claire["id"])],
                                                     f"role_{claire['id']}": "read"}, headers=tk.headers())
    with tk.ctx() as ctx:
        assert model_of(tk).member_roles(ctx, lst["id"]) == {claire["id"]: "read"}
    page = tk.client.get(f"{APP}/lists/{lst['id']}").text
    assert f'<option value="read" selected>' in page


def test_read_only_member_sees_but_cannot_change_anything(tk):
    claire, cc, lid, tid, step = setup_read_only(tk)
    ch = tk.headers(cc)
    # Pages: visible, with no edit control
    page = cc.get(f"{APP}/lists/{lid}").text
    assert "pommes" in page and 'data-quick="main"' not in page and f'action="{APP}/t/{tid}/toggle"' not in page
    assert "data-readonly" in page and 'draggable="true" data-id' not in page
    panel = cc.get(f"{APP}/t/{tid}?panel=1").text
    assert "data-readonly" in panel and "data-editor-form" not in panel and "data-editor-delete" not in panel
    assert "data-step-add" not in panel and f"/t/{tid}/toggle" not in panel
    for path in ("/", "/upcoming", "/lists/high"):
        body = cc.get(APP + path).text
        assert f'action="{APP}/t/{tid}/toggle"' not in body, path
    # Every write is refused on the server
    for action, data in (("", {"title": "volé"}), ("", {"notes": "x"}), ("/toggle", {}), ("/move", {"day": "today"}),
                         ("/delete", {}), ("/steps", {"title": "x"}), (f"/steps/{step}", {"done": "1"}),
                         (f"/steps/{step}/delete", {}), ("/steps/order", {"order": str(step)})):
        r = cc.post(f"{APP}/t/{tid}{action}", data=data, headers=ch)
        assert r.status_code == 403, (action, r.status_code)
    for action, data in (("/order", {"order": str(tid)}), ("/clear", {})):
        assert cc.post(f"{APP}/lists/{lid}{action}", data=data, headers=ch).status_code == 403, action
    assert cc.post(APP + "/add", data={"text": "intrus", "list_id": str(lid)}, headers=ch).status_code == 403
    own = tk.add("à moi", client=cc)
    assert cc.post(f"{APP}/t/{own}", data={"list_id": str(lid)}, headers=ch).status_code == 403
    # AI actions and MCP-like tool calls
    for name, args in (("tasks__complete_tasks", {"ids": [tid]}), ("tasks__update_task", {"id": tid, "title": "x"}),
                       ("tasks__delete_tasks", {"ids": [tid]}), ("tasks__postpone_tasks", {"ids": [tid], "days": 1}),
                       ("tasks__add_tasks", {"tasks": [{"title": "intrus", "list": "Courses communes"}]})):
        r = cc.post(f"/api/ai/tools/{name}", json=args, headers=ch)
        assert r.status_code >= 400 or name == "tasks__add_tasks", (name, r.text)
    found = cc.post("/api/ai/tools/tasks__find_tasks", json={"query": "pommes"}, headers=ch).json()
    assert "pommes" in json.dumps(found)                               # reading is allowed
    with tk.ctx() as ctx:
        titles = {t["title"]: t for t in model_of(tk).tasks(ctx, "1")}
        assert "intrus" not in titles or titles["intrus"]["list_id"] != lid  # "add" with that list name went elsewhere
        assert titles["pommes"]["done"] is False and titles["pommes"]["title"] == "pommes"
    # Palette command naming the list: never into the read-only list
    cc.post("/api/palette/run", json={"text": "tâche intrusion demain #Courses"}, headers=ch)
    with tk.ctx() as ctx:
        assert all(t["list_id"] != lid or t["title"] in ("pommes",) for t in model_of(tk).tasks(ctx, "1"))
    # Today's card: no tick box for that task
    card = cc.get("/api/today/cards").json()
    lines = [ln for c in card.get("cards", []) for ln in c.get("lines", []) if ln.get("text") == "pommes"]
    assert all(not ln.get("check") for ln in lines)


def test_undo_by_a_member_turned_read_only_changes_nothing(tk):
    claire, cc = tk.add_user("claire")
    lst = tk.client.post(APP + "/lists/new", data={"name": "L", "share[]": [str(claire["id"])]}, headers=tk.headers()).json()
    tid = tk.add("tâche partagée", list_id=str(lst["id"]))
    r = cc.post(f"{APP}/t/{tid}/toggle", headers=tk.headers(cc)).json()            # Claire writes, gets an undo
    tk.client.post(f"{APP}/lists/{lst['id']}", data={"name": "L", "form": "list", "share[]": [str(claire["id"])],
                                                     f"role_{claire['id']}": "read"}, headers=tk.headers())
    cc.post(f"{APP}/undo/{r['undo']}", headers=tk.headers(cc))
    with tk.ctx() as ctx:
        assert model_of(tk).get_task(ctx, tid)["done"] is True                      # her undo was left alone


def test_existing_shares_keep_writing(tk, tmp_path):
    db = sqlite3.connect(tk.core.host.db_path("tasks"))
    cols = {r[1]: r for r in db.execute("PRAGMA table_info(list_members)")}
    assert cols["role"][4] == "'write'"                                           # migration default


def test_tags_are_core_tags_and_old_ones_are_migrated(tk):
    claire, cc = tk.add_user("claire")
    h = tk.headers()
    lst = tk.client.post(APP + "/lists/new", data={"name": "Maison", "share[]": [str(claire["id"])]}, headers=h).json()
    tid = tk.add("ranger le garage", list_id=str(lst["id"]))
    # The 1.2 text tags, as they were stored
    db = sqlite3.connect(tk.core.host.db_path("tasks"))
    db.execute("UPDATE tasks SET tags = ? WHERE id = ?", (json.dumps(["maison", "Week-end"]), tid))
    db.execute("DELETE FROM tag_migration")
    db.commit()
    with tk.ctx() as ctx:
        t = model_of(tk).get_task(ctx, tid)
        assert t["tags"] == ["maison", "Week-end"] and {tg.name for tg in ctx.tags()} >= {"maison", "Week-end"}
        assert all(item["tone"] in range(10) for item in t["tag_items"])
    with tk.ctx(claire) as ctx:                                                   # the member gets them as her own
        assert model_of(tk).get_task(ctx, tid)["tags"] == ["maison", "Week-end"]
        assert {tg.name for tg in ctx.tags()} >= {"maison", "Week-end"}
    with tk.ctx() as ctx:                                                         # once only
        model_of(tk).migrate_tags(ctx)
        assert db.execute("SELECT COUNT(*) FROM task_tags WHERE user_id = ?", (tk.user["id"],)).fetchone()[0] == 2
    # The editor picks among the person's tags (same as Notes' labels), and creates one
    panel = tk.client.get(f"{APP}/t/{tid}?panel=1").text
    assert 'name="tag_ids[]"' in panel and "o-tagc-" in panel and 'name="new_tags"' in panel
    with tk.ctx() as ctx:
        maison = next(tg.id for tg in ctx.tags() if tg.name == "maison")
    tk.client.post(f"{APP}/t/{tid}", data={"form": "editor", "title": "ranger le garage", "tag_ids_sent": "1",
                                           "tag_ids[]": [str(maison)], "new_tags": "urgent"}, headers=h)
    with tk.ctx() as ctx:
        t = model_of(tk).get_task(ctx, tid)
        assert t["tags"] == ["maison", "urgent"]
        assert "urgent" in {tg.name for tg in ctx.tags()}
    with tk.ctx(claire) as ctx:                                                   # personal: Claire's are untouched
        assert model_of(tk).get_task(ctx, tid)["tags"] == ["maison", "Week-end"]
    # Quick add "#tag", the AI action's names, the search
    tid2 = tk.add("acheter du pain #bricolage")
    with tk.ctx() as ctx:
        assert "bricolage" in model_of(tk).get_task(ctx, tid2)["tags"]
        assert [t["id"] for t in model_of(tk).search(ctx, "urgent")] == [tid]
    r = tk.client.post("/api/ai/tools/tasks__add_tasks", json={"tasks": [{"title": "appeler", "tags": ["perso"]}]}, headers=h).json()
    with tk.ctx() as ctx:
        assert model_of(tk).get_task(ctx, r["result"]["added"][0]["id"] if "result" in r else r["added"][0]["id"])["tags"] == ["perso"]
    # A deleted task's tags come back with its undo
    d = tk.client.post(f"{APP}/t/{tid}/delete", headers=h).json()
    tk.client.post(f"{APP}/undo/{d['undo']}", headers=h)
    with tk.ctx() as ctx:
        assert model_of(tk).get_task(ctx, tid)["tags"] == ["maison", "urgent"]
    page = tk.client.get(f"{APP}/lists/{lst['id']}").text
    assert 'class="tk-tag o-tagc-' in page and "#maison" not in page
