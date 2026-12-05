"""Meals 1.3.0: one shopping note in Notes for the household. "Envoyer vers Notes" updates the same note whoever sends,
the note is shared to read and write with every Meals member (Notes 1.6.0 ``share_note``), and the per-person notes of
Meals 1.1 / 1.2 are merged into it without losing an item still to buy."""
from __future__ import annotations

from meals_kit import APP, Meals  # noqa: F401

STATE = "shopping_note"


def setup(tmp_path):
    m = Meals(tmp_path, apps=("notes",))
    claire, cc = m.add_user("claire")
    with m.core.db.tx() as conn:
        conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'notes', 1)", (claire["id"],))
    return m, claire, cc


def note(m, user, nid):
    return m.core.host.run_ai_action(m.row(user), "notes__read_note", {"id": str(nid)})


def texts(n):
    return [(i["text"], i["ticked"]) for i in n["items"]]


def test_one_note_for_the_household(tmp_path):
    m, claire, cc = setup(tmp_path)
    try:
        m.post("/shopping/add", {"text": "2 poireaux, pain"})
        d = m.post("/shopping/to-notes").json()
        assert d["ok"] and d["message"] == "Liste envoyée vers Notes (2 articles)."
        nid = d["link"].rsplit("/", 1)[1]
        # Shared at once with Claire (the job runs right after the send), to read and write; she is told in her inbox.
        n = note(m, claire, nid)
        assert n["can_edit"] and not n["mine"] and [t for t, _ in texts(n)] == ["2 poireaux", "pain"]
        # Claire ticks in the shop, adds to the list in Meals and sends: the same note is updated, her tick kept.
        m.core.host.run_ai_action(m.row(claire), "notes__tick_items", {"id": nid, "items": ["pain"]})
        m.post("/shopping/add", {"text": "1 citron"}, client=cc)
        d2 = m.post("/shopping/to-notes", client=cc).json()
        assert d2["ok"] and d2["link"] == d["link"] and d2["message"].startswith("Note de courses mise à jour")
        assert ("pain", True) in texts(note(m, m.user, nid)) and ("1 citron", False) in texts(note(m, m.user, nid))
        found = m.core.host.run_ai_action(m.row(claire), "notes__find_notes", {"query": "Courses"})
        assert len([x for x in found["notes"] if x["title"].startswith("Courses du ")]) == 1
        # The note goes to Louis's trash: whoever sends next makes the new household note, shared with the other.
        with m.core.host.context("notes", m.row()) as nctx:
            import importlib
            importlib.import_module(m.core.host.loaded["notes"].module_name + ".model").trash(nctx, nid)
        d3 = m.post("/shopping/to-notes", client=cc).json()
        new = d3["link"].rsplit("/", 1)[1]
        assert d3["ok"] and new != nid
        assert note(m, m.user, new)["can_edit"] and note(m, claire, new)["mine"]
        assert m.post("/shopping/to-notes").json()["link"] == d3["link"]
    finally:
        m.core.close()


def test_per_person_notes_are_merged(tmp_path):
    """Before 1.3.0 each person kept their own note (per-person state). The job adopts the fullest one as the
    household's, appends what only the others had (unticked, typed in the note by hand), shares it and forgets the
    per-person ids; the old notes stay in their owner's Notes."""
    m, claire, cc = setup(tmp_path)
    try:
        run = m.core.host.run_ai_action
        mine = run(m.row(), "notes__create_note", {"title": "Courses (Louis)", "items": ["2 poireaux", "pain", "café", "beurre"]})["id"]
        hers = run(m.row(claire), "notes__create_note", {"title": "Courses (Claire)", "items": ["pain", "lessive", "PAIN ", "piles"]})["id"]
        run(m.row(claire), "notes__tick_items", {"id": hers, "items": ["piles"]})
        with m.ctx() as c:
            c.set_state(STATE, str(mine))
        with m.ctx(claire) as c:
            c.set_state(STATE, str(hers))
        assert m.core.host.kick_job("meals", "household_note")
        with m.ctx() as c:
            shared = c.get_state(STATE, shared=True)
            assert c.get_state(STATE) is None
        with m.ctx(claire) as c:
            assert c.get_state(STATE) is None
        assert shared["id"] == str(mine) and shared["owner"] == m.user["id"] and shared["shared_with_all"]
        n = note(m, claire, mine)
        assert [t for t, _ in texts(n)] == ["2 poireaux", "pain", "café", "beurre", "lessive"]        # piles was ticked: bought
        assert n["can_edit"]
        assert note(m, claire, hers)["mine"]                                              # her old note is still hers
        # Then Claire sends: it lands in the household note.
        m.post("/shopping/add", {"text": "farine"}, client=cc)
        d = m.post("/shopping/to-notes", client=cc).json()
        assert d["link"].endswith("/" + str(mine))
        assert m.core.host.kick_job("meals", "household_note")                         # safe to repeat
        assert [t for t, _ in texts(note(m, m.user, mine))] == ["farine"]
    finally:
        m.core.close()


def test_a_legacy_note_is_adopted_at_send(tmp_path):
    """Sending before the job ran: the sender's own per-person note becomes the household's (not a third note)."""
    m, claire, cc = setup(tmp_path)
    try:
        hers = m.core.host.run_ai_action(m.row(claire), "notes__create_note", {"title": "Courses", "items": ["lessive"]})["id"]
        with m.ctx(claire) as c:
            c.set_state(STATE, str(hers))
        m.post("/shopping/add", {"text": "pain"}, client=cc)
        d = m.post("/shopping/to-notes", client=cc).json()
        assert d["link"].endswith("/" + str(hers)) and d["message"].startswith("Note de courses mise à jour")
        assert note(m, m.user, hers)["can_edit"]                                            # shared with Louis
        assert m.post("/shopping/to-notes").json()["link"] == d["link"]
    finally:
        m.core.close()


def test_members_only(tmp_path):
    """Shared only with the accounts that have Meals on their page."""
    m, claire, cc = setup(tmp_path)
    try:
        paul, _ = m.add_user("paul", add_app=False)
        m.post("/shopping/add", {"text": "pain"})
        nid = m.post("/shopping/to-notes").json()["link"].rsplit("/", 1)[1]
        with m.core.host.context("notes", m.row()) as nctx:
            import importlib
            members = importlib.import_module(m.core.host.loaded["notes"].module_name + ".model").members(nctx, nid)
        assert members == [claire["id"]]
    finally:
        m.core.close()
