"""Sharing a list with other accounts (decision 12) and access checked on the server everywhere: pages, actions,
search (in the app and the palette), Today, "Needs you", recents, palette commands, AI actions, reminders, undo."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta

from tasks_kit import tk  # noqa: F401  (fixture)

APP = "/apps/tasks"


def model_of(tk):
    return importlib.import_module(tk.core.host.loaded["tasks"].module_name + ".model")


def setup_three(tk):
    claire, cc = tk.add_user("claire")
    marc, mc = tk.add_user("marc")
    h = tk.headers()
    lst = tk.client.post(APP + "/lists/new", data={"name": "Courses communes", "share[]": [str(claire["id"])]}, headers=h).json()
    shared = tk.add("pommes demain 10h", list_id=str(lst["id"]))
    with tk.ctx() as ctx:
        box = model_of(tk).inbox(ctx)["id"]
    private = tk.add("secret cadeau aujourd'hui", list_id=str(box))
    return claire, cc, marc, mc, lst["id"], shared, private, box


def test_share_offers_the_other_accounts(tk):
    tk.add_user("claire")
    tk.add_user("marc")
    page = tk.client.get(APP + "/lists").text
    assert "@claire" in page and "@marc" in page and "@tester" not in page.split('id="tk-list-new"')[1]


def test_member_sees_and_edits_the_shared_list(tk):
    claire, cc, marc, mc, lid, shared, private, box = setup_three(tk)
    ch = tk.headers(cc)
    page = cc.get(APP + "/lists").text
    assert "Courses communes" in page and "Partagée par tester" in page
    assert "pommes" in cc.get(f"{APP}/lists/{lid}").text and "pommes" in cc.get(APP + "/upcoming").text
    assert cc.get(f"{APP}/t/{shared}?panel=1").status_code == 200
    mine = tk.add("poires", client=cc, list_id=str(lid))
    assert cc.post(f"{APP}/t/{shared}", data={"notes": "bio"}, headers=ch).status_code == 200
    assert cc.post(f"{APP}/t/{shared}/toggle", headers=ch).json()["done"]
    with tk.ctx() as ctx:
        assert {t["title"] for t in model_of(tk).tasks(ctx, "t.list_id = :l", {"l": lid})} == {"pommes", "poires"}
        assert model_of(tk).get_task(ctx, shared)["notes"] == "bio"
    # The owner sees who added it.
    assert "par Claire" in tk.client.get(f"{APP}/t/{mine}?panel=1").text
    # Only the owner renames, shares or deletes; a member can leave.
    assert cc.post(f"{APP}/lists/{lid}", data={"name": "à moi"}, headers=ch).status_code == 403
    assert cc.post(f"{APP}/lists/{lid}/delete", headers=ch).status_code == 403
    assert cc.post(f"{APP}/lists/{lid}/leave", headers=ch).status_code == 200
    assert cc.get(f"{APP}/lists/{lid}").status_code == 404
    assert tk.client.post(f"{APP}/lists/{lid}/leave", headers=tk.headers()).status_code == 403


def test_unshared_account_is_denied_everywhere(tk):
    claire, cc, marc, mc, lid, shared, private, box = setup_three(tk)
    mh = tk.headers(mc)
    for tid in (shared, private):
        assert mc.get(f"{APP}/t/{tid}").status_code == 404
        assert mc.get(f"{APP}/t/{tid}?panel=1").status_code == 404
        for action, data in (("", {"title": "volé"}), ("/toggle", {}), ("/move", {"day": "today"}), ("/delete", {}),
                             ("/steps", {"title": "x"}), ("/steps/order", {"order": "1"})):
            assert mc.post(f"{APP}/t/{tid}{action}", data=data, headers=mh).status_code == 404, action
    for path in (f"/lists/{lid}", f"/lists/{box}"):
        assert mc.get(APP + path).status_code == 404
    for action in ("", "/delete", "/leave", "/order", "/clear"):
        assert mc.post(f"{APP}/lists/{lid}{action}", data={"name": "x"}, headers=mh).status_code in (403, 404), action
    # Adding into someone else's list is refused (the list id is checked).
    assert mc.post(APP + "/add", data={"text": "intrus", "list_id": str(lid)}, headers=mh).status_code == 404
    # Moving one's own task into another person's list is refused too.
    own = tk.add("à moi", client=mc)
    assert mc.post(f"{APP}/t/{own}", data={"list_id": str(lid)}, headers=mh).status_code == 404
    # Pages, search and the palette never show the others' tasks.
    for path in ("/", "/upcoming", "/lists", "/lists/high", "/lists/done", "/lists?q=pommes", "/lists?q=secret", "/export.json"):
        body = mc.get(APP + path).text
        for title in ("pommes", "secret cadeau"):
            assert f'class="tk-title">{title}<' not in body and f'"title": "{title}"' not in body, path
        assert "Courses communes" not in body, path
    for q in ("pommes", "secret"):
        found = mc.get("/api/palette", params={"q": q}).json()
        assert all(r.get("title") not in ("pommes", "secret cadeau") for s in found["sections"] for r in s["rows"])
    today = mc.get("/api/today").json()
    assert "secret" not in str(today) and "pommes" not in str(today)
    # Claire sees the shared list but not the owner's Inbox.
    cbody = cc.get(APP + "/lists?q=secret").text
    assert 'class="tk-title">secret cadeau<' not in cbody and cc.get(f"{APP}/t/{private}").status_code == 404
    found = cc.get("/api/palette", params={"q": "pommes"}).json()
    assert any(r.get("title") == "pommes" for s in found["sections"] for r in s["rows"])


def test_recents_are_rechecked(tk):
    claire, cc, marc, mc, lid, shared, private, box = setup_three(tk)
    cc.get(f"{APP}/t/{shared}?panel=1")
    cc.get(f"{APP}/lists/{lid}")
    rec = cc.get("/api/today").json()["recents"]
    assert {r["title"] for r in rec} >= {"pommes"}
    # Unshared: the recent items disappear at the next display.
    tk.client.post(f"{APP}/lists/{lid}", data={"name": "Courses communes", "form": "list"}, headers=tk.headers())
    rec = cc.get("/api/today").json()["recents"]
    assert all(r["title"] not in ("pommes", "Courses communes") for r in rec)


def test_ai_actions_and_undo_respect_access(tk):
    claire, cc, marc, mc, lid, shared, private, box = setup_three(tk)
    mh = tk.headers(mc)
    for name, args in (("tasks__complete_tasks", {"ids": [private]}), ("tasks__update_task", {"id": shared, "title": "x"}),
                       ("tasks__delete_tasks", {"ids": [shared]})):
        r = mc.post(f"/api/ai/tools/{name}", json=args, headers=mh)
        assert r.status_code >= 400, (name, r.text)
    found = mc.post("/api/ai/tools/tasks__find_tasks", json={"query": "pommes"}, headers=mh).json()
    assert "pommes" not in str(found)
    # An undo token belongs to its author.
    r = tk.client.post(f"{APP}/t/{private}/toggle", headers=tk.headers()).json()
    assert mc.post(f"{APP}/undo/{r['undo']}", headers=mh).status_code == 404


def test_reminders_go_to_members_only(tk):
    claire, cc, marc, mc, lid, shared, private, box = setup_three(tk)
    with tk.ctx() as ctx:
        t = model_of(tk).get_task(ctx, shared)
        at = datetime.fromisoformat(f"{t['due']}T10:00").replace(tzinfo=ctx.now().tzinfo)
    sent = tk.core.host.deliver_due_reminders(now=at + timedelta(seconds=30))
    assert sent == 2                                     # the owner and Claire, not Marc
    from oustal import notify
    for user, expected in ((tk.user, 1), (claire, 1), (marc, 0)):
        items, _ = notify.inbox(tk.core, user["id"], limit=50)
        assert len([i for i in items if i["title"] == "pommes"]) == expected
