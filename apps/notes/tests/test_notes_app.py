"""Notes inside Oustal: pages and CSP, translations, the English interface, and what the app gives the core through
the SDK — Today card, recents, palette search and commands (French and English), AI actions, the assistant text —
plus "Turn into tasks" through the Tasks app's public action (core API 1.3, ``ctx.call_action``)."""
from __future__ import annotations

import json
import re

from notes_kit import APP, APP_DIR, ROOT, nt  # noqa: F401  (fixture)


def test_pages_render(nt):
    nid = nt.create(title="Une note", body="<p>texte</p>")
    lid = nt.create(kind="list", title="Une liste", items=["a"])
    tag = nt.post(f"/n/{nid}/labels", {"make": "Maison"})["made"]["id"]
    for path in ("/", "/archive", "/trash", f"/label/{tag}", "/?q=note", "/?kind=list", f"/n/{nid}", f"/n/{lid}",
                 f"/n/{nid}?panel=1", f"/n/{lid}?panel=1", f"/n/{lid}/items", f"/n/{nid}/card", "/?new=list"):
        r = nt.client.get(APP + path)
        assert r.status_code == 200, path
    page = nt.client.get(APP + "/").text
    assert "Créer une note…" in page and "Rechercher dans vos notes" in page and "Étiquettes" in page
    assert 'href="/apps/notes/archive"' in page and 'href="/apps/notes/trash"' in page
    assert "Les notes archivées apparaissent ici" in nt.client.get(APP + "/archive").text


def test_no_inline_script_or_style(nt):
    nid = nt.create(title="csp", body="<p>x</p>")
    lid = nt.create(kind="list", title="l", items=["a"])
    for path in ("/", "/archive", "/trash", f"/n/{nid}", f"/n/{nid}?panel=1", f"/n/{lid}?panel=1", f"/n/{lid}/items"):
        html = nt.client.get(APP + path).text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"\son[a-z]+=", html), path
    csp = nt.client.get(APP + "/").headers["content-security-policy"]
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert nt.client.get(APP + f"/static/{_manifest_version()}/notes.js").status_code == 200
    assert nt.client.get(APP + f"/static/{_manifest_version()}/notes.css").status_code == 200
    js = (APP_DIR / "static" / "notes.js").read_text()
    assert 'setAttribute("style"' not in js and "eval(" not in js


def test_translations_complete_and_used():
    fr = json.loads((APP_DIR / "locales" / "fr.json").read_text())
    en = json.loads((APP_DIR / "locales" / "en.json").read_text())
    assert set(fr) == set(en)
    for key in fr:
        for v in (fr[key], en[key]):
            if isinstance(v, dict):
                assert set(v) == {"one", "other"}, key
    text = "\n".join(p.read_text() for p in list((APP_DIR / "templates").glob("*.html")) + list((APP_DIR / "notes").glob("*.py")))
    used = set(re.findall(r"""['"](notes\.[a-z_.0-9]+[a-z0-9])['"]""", text))
    missing = sorted(k for k in used if k not in fr and not k.endswith((".json", ".zip")))
    assert missing == []
    for c in ("default", "coral", "peach", "sand", "mint", "sage", "fog", "storm", "dusk", "blossom", "clay", "chalk"):
        assert f"notes.colors.{c}" in fr
    for i in range(10):
        assert f"notes.tagcolor.{i}" in fr


def test_english_interface(nt):
    from oustal import accounts
    with nt.core.db.tx() as conn:
        accounts.update(conn, nt.user["id"], lang="en")
    page = nt.client.get(APP + "/").text
    assert "Take a note…" in page and "Search your notes" in page and "Notes you add appear here" in page
    nt.create(kind="list", title="Shopping", items=["milk", "bread"], pinned=True)
    assert "2 left" in str(nt.client.get("/api/today").json())


def test_today_card(nt):
    with nt.ctx() as ctx:
        assert nt.core.host.loaded["notes"].spec.today(ctx) is None              # nothing pinned: no card
    nt.create(body="<p>Code wifi</p><p>MAISON-1234</p>", pinned=True)
    lid = nt.create(kind="list", title="Courses", items=["lait", "pain"], pinned=True)
    nt.create(title="Pas épinglée")
    with nt.ctx() as ctx:
        card = nt.core.host.loaded["notes"].spec.today(ctx)
    assert card.key == "notes" and card.title == "Notes" and card.link_label == "Ouvrir"
    lines = {line.text: line for line in card.lines}
    assert set(lines) == {"Code wifi", "Courses"}
    assert lines["Courses"].detail == "2 restants" and lines["Code wifi"].detail == "MAISON-1234"
    assert lines["Courses"].link == f"/n/{lid}"
    for x in range(3):
        nt.create(title=f"p{x}", pinned=True)
    with nt.ctx() as ctx:
        card = nt.core.host.loaded["notes"].spec.today(ctx)
    assert len(card.lines) == 3 and card.more == 2 and card.link_label == "Toutes les épinglées"
    assert "p2" in str(nt.client.get("/api/today").json())
    assert any(s.key == "notes" for s in nt.core.host.loaded["notes"].spec.today_sections)


def test_recents(nt):
    nid = nt.create(title="Lue récemment")
    nt.client.get(f"{APP}/n/{nid}?panel=1")
    rec = nt.client.get("/api/today").json()["recents"]
    assert rec[0]["title"] == "Lue récemment" and rec[0]["link"] == f"{APP}/n/{nid}"
    nt.post(f"/n/{nid}/trash")
    assert all(r["title"] != "Lue récemment" for r in nt.client.get("/api/today").json()["recents"])


def do_row(pal):
    return next(s for s in pal["sections"] if s["id"] == "do")["rows"][0]


def test_palette_search_and_commands(nt):
    nt.create(title="Recette crêpes", body="<p>farine, œufs, lait</p>")
    found = nt.client.get("/api/palette", params={"q": "crepes"}).json()
    rows = [r for s in found["sections"] for r in s["rows"]]
    assert any(r.get("title") == "Recette crêpes" and r["link"].startswith(f"{APP}/n/") for r in rows)
    h = nt.headers()
    # "note …" and "nouvelle note …" (French), "new note …" (English) create a note.
    for text, expect in (("note acheter des timbres", "acheter des timbres"),
                         ("nouvelle note appeler le garage", "appeler le garage"),
                         ("new note book the train", "book the train")):
        do = do_row(nt.client.get("/api/palette", params={"q": text}).json())
        assert do["command"] == "notes:new_note" and do["sure"], text
        r = nt.client.post("/api/palette/run", json={"command": "notes:new_note", "text": do["text"]}, headers=h)
        assert r.status_code == 200 and r.json()["link"].startswith(f"{APP}/n/"), r.text
        with nt.ctx() as ctx:
            assert any(n["body_text"] == expect for n in nt.model.notes(ctx, "home")), text
    # "liste lait, œufs, pain": a checklist, each comma an item.
    do = do_row(nt.client.get("/api/palette", params={"q": "liste lait, œufs, pain"}).json())
    assert do["command"] == "notes:new_list" and "3" in do["title"]
    r = nt.client.post("/api/palette/run", json={"command": "notes:new_list", "text": do["text"]}, headers=h).json()
    assert r["message"] == "Liste ajoutée (3 éléments)"
    with nt.ctx() as ctx:
        lst = next(n for n in nt.model.notes(ctx, "home") if n["kind"] == "list")
        assert [i["text"] for i in nt.model.ordered_items(ctx, lst["id"])] == ["lait", "œufs", "pain"]
    create = nt.client.get("/api/palette", params={"q": ""}).json()
    titles = [r["title"] for s in create["sections"] for r in s["rows"]]
    assert "Nouvelle note" in titles and "Nouvelle liste" in titles


def test_ai_actions(nt):
    h = nt.headers()
    tools = {t["name"] for t in nt.client.get("/api/ai/tools").json()["tools"]}
    assert {"notes__create_note", "notes__find_notes", "notes__read_note", "notes__add_to_note", "notes__tick_items"} <= tools
    lid = nt.client.post("/api/ai/tools/notes__create_note", headers=h, json={"title": "Courses", "items": ["lait", "pain"]}).json()["result"]["id"]
    tid = nt.client.post("/api/ai/tools/notes__create_note", headers=h, json={"title": "Idée", "text": "Un potager"}).json()["result"]["id"]
    found = nt.client.post("/api/ai/tools/notes__find_notes", headers=h, json={"query": "potager"}).json()["result"]["notes"]
    assert [n["id"] for n in found] == [tid]
    nt.client.post("/api/ai/tools/notes__add_to_note", headers=h, json={"id": lid, "items": ["œufs"]})
    nt.client.post("/api/ai/tools/notes__add_to_note", headers=h, json={"id": tid, "text": "et des fraises"})
    nt.client.post("/api/ai/tools/notes__tick_items", headers=h, json={"id": lid, "items": ["lait"]})
    read = nt.client.post("/api/ai/tools/notes__read_note", headers=h, json={"id": lid}).json()["result"]
    assert [(i["text"], i["ticked"]) for i in read["items"]] == [("lait", True), ("pain", False), ("œufs", False)]
    assert nt.client.post("/api/ai/tools/notes__read_note", headers=h, json={"id": tid}).json()["result"]["text"] == "Un potager\net des fraises"
    assert nt.client.post("/api/ai/tools/notes__read_note", headers=h, json={"id": "00000000-0000-0000-0000-000000000000"}).status_code == 422
    assert nt.client.post("/api/ai/tools/notes__create_note", headers=h, json={"color": "fluo"}).status_code == 422
    with nt.ctx() as ctx:
        text = nt.core.host.loaded["notes"].spec.to_text(ctx)
    assert "Courses" in text and "pain; œufs" in text


def test_turn_into_tasks_through_the_tasks_app(nt):
    lid = nt.create(kind="list", title="Courses", items=["lait", "pain", {"text": "beurre", "checked": True}])
    # Without the Tasks app: no menu entry, no form.
    assert "data-ed-tasks" not in nt.client.get(f"{APP}/n/{lid}?panel=1").text
    assert nt.client.get(f"{APP}/n/{lid}/to-tasks").status_code == 404
    nt.core.store.install_from_folder(ROOT / "apps" / "tasks", actor=nt.user)
    assert "data-ed-tasks" in nt.client.get(f"{APP}/n/{lid}?panel=1").text
    form = nt.client.get(f"{APP}/n/{lid}/to-tasks").text
    assert 'value="lait"' in form and 'value="pain"' in form and "beurre" not in form and 'value="Courses"' in form
    r = nt.post(f"/n/{lid}/to-tasks", {"lines": ["lait", "pain"], "list": "Courses"})
    assert r["count"] == 2 and r["message"] == "2 tâches ajoutées dans Tâches & rappels"
    found = nt.client.post("/api/ai/tools/tasks__find_tasks", headers=nt.headers(), json={"query": "pain"}).json()["result"]["tasks"]
    assert found and found[0]["list"] == "Courses"
    # Undo removes them (through the Tasks app's own action again).
    nt.post("/tasks-undo", {"ids": r["ids"]})
    assert nt.client.post("/api/ai/tools/tasks__find_tasks", headers=nt.headers(), json={"query": "pain"}).json()["result"]["tasks"] == []
    nt.post(f"/n/{lid}/to-tasks", {"lines": []}, status=400)
    # A person without Tasks on their page does not get it.
    other, oc = nt.add_user("claire")
    nt.post(f"/n/{lid}/share", {"share": [other["id"]]})
    assert oc.get(f"{APP}/n/{lid}/to-tasks").status_code == 404


def _manifest_version():
    import re
    from pathlib import Path
    toml = Path(__file__).resolve().parent.parent / "oustal-app.toml"
    return re.search(r'^version = "([^"]+)"', toml.read_text(), re.M).group(1)
