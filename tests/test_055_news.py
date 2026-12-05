"""0.5.5: user-facing news ("Nouveautés"). The news.toml format and its check, the news published next to an archive,
what the store shows before an update, an app's full history behind its ⋯ menu with the per-person "New" dot, "À
propos", and the bell of the folded sidebar."""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tarfile
import time
from html import unescape

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN, HELLO, ROOT, admin_user, login, make_member
from oustal import config, whatsnew
from oustal.appsys import manifest as manifest_mod
from oustal.appsys import news as news_mod
from oustal.appsys.store import build_archive
from oustal_sdk.testing import password_for

TOOL = ROOT / "tools" / "oustal_apps.py"


def tool():
    spec = importlib.util.spec_from_file_location("oustal_apps_tool_news", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


# --- The format and its check ------------------------------------------------------------------------------------------

def test_news_format_is_validated():
    ok = news_mod.parse({"release": [
        {"version": "1.0.0", "date": "2026-11-28", "fr": ["Première version."], "en": ["First version."]},
        {"version": "1.1.0", "date": "2026-12-01", "fr": ["Plus  simple."], "en": ["Simpler."]}]})
    assert [r["version"] for r in ok] == ["1.1.0", "1.0.0"] and ok[0]["fr"] == ["Plus simple."]          # newest first
    bad = [
        {},
        {"release": [{"version": "1.0", "date": "2026-11-28", "fr": ["a"], "en": ["b"]}]},
        {"release": [{"version": "1.0.0", "date": "28/11/2026", "fr": ["a"], "en": ["b"]}]},
        {"release": [{"version": "1.0.0", "date": "2026-11-28", "fr": [], "en": ["b"]}]},
        {"release": [{"version": "1.0.0", "date": "2026-11-28", "fr": ["a"]}]},
        {"release": [{"version": "1.0.0", "date": "2026-11-28", "fr": ["a"], "en": ["b"]}] * 2},
        {"release": [{"version": "1.0.0", "date": "2026-11-28", "fr": ["x" * 500], "en": ["b"]}]},
    ]
    for data in bad:
        with pytest.raises(news_mod.NewsError):
            news_mod.parse(data)
    assert news_mod.clean([{"version": "nope"}]) == []                    # a registry's broken news: none, no error
    assert [r["version"] for r in news_mod.between(ok, "1.0.0", "1.1.0")] == ["1.1.0"]
    assert news_mod.localised(ok, "en")[0] == {"version": "1.1.0", "date": "2026-12-01", "when": "1 December 2026",
                                               "items": ["Simpler."]}
    assert news_mod.localised(ok, "fr")[0]["when"] == "1er décembre 2026"


def test_check_needs_news_for_the_manifest_version(tmp_path):
    folder = tmp_path / "hello"
    shutil.copytree(HELLO, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    assert run("check", folder).returncode == 0
    (folder / "oustal-app.toml").write_text((folder / "oustal-app.toml").read_text().replace('version = "1.2.0"', 'version = "1.3.0"'))
    r = run("check", folder)
    assert r.returncode != 0 and "news.toml has no entry for version 1.3.0" in r.stderr     # a bump without news fails
    (folder / "news.toml").write_text((folder / "news.toml").read_text().replace('version = "1.2.0"', 'version = "1.3.0"'))
    assert run("check", folder).returncode == 0
    (folder / "news.toml").unlink()
    r = run("check", folder)
    assert r.returncode != 0 and "news.toml is missing" in r.stderr
    (folder / "news.toml").write_text("[[release]]\nversion = 1\n")
    assert run("check", folder).returncode != 0


@pytest.mark.parametrize("app_id", sorted(p.name for p in (ROOT / "apps").iterdir() if (p / "oustal-app.toml").is_file()))
def test_every_first_party_app_has_news_for_its_version(app_id):
    folder = ROOT / "apps" / app_id
    m = manifest_mod.load(folder)
    releases = tool().check_news(folder, m.id, m.version)
    assert releases[0]["version"] == m.version
    for r in releases:                                                    # plain words for people, no code names
        for item in r["fr"] + r["en"]:
            assert not re.search(r"`|__|\w+\(\)|ctx\.|core_api", item), (app_id, item)


def test_core_news_cover_this_version():
    import oustal_sdk
    assert config.VERSION == "0.6.2" and oustal_sdk.API_VERSION == "1.12.0"      # 1.12.0: Domus (files, pictures for the AI)
    releases = whatsnew.core_news()
    assert releases[0]["version"] == config.VERSION
    assert [r["version"] for r in releases] == ["0.6.2", "0.6.1", "0.6.0", "0.5.11", "0.5.10", "0.5.9", "0.5.8", "0.5.7", "0.5.6", "0.5.5", "0.5.4", "0.5.3", "0.5.2", "0.5.1"]


# --- Published with the archive, read by the store ---------------------------------------------------------------------

def test_the_archive_and_its_manifest_carry_the_news(tmp_path):
    archive, _, meta = build_archive(HELLO, tmp_path)
    with tarfile.open(archive) as tar:
        assert "news.toml" in tar.getnames()
    published = json.loads((tmp_path / "oustal-app.json").read_text())
    assert published == meta and [r["version"] for r in published["news"]] == ["1.2.0", "1.1.0", "1.0.0"]
    assert published["news"][0]["fr"][0].startswith("Un mot peut être prévu")
    # A 0.5.4 core reads the same file: the extra key is ignored by the manifest check.
    m = manifest_mod.parse({k: published[k] for k in published if k not in ("sha256", "data_schema")})
    assert m.version == "1.2.0"


def test_store_shows_what_an_update_brings(client, core):
    core.store.install("hello", "1.0.0", actor=admin_user(core))          # the fixture 1.0.0 has no news.toml
    entry = next(e for e in client.get("/api/store").json()["apps"] if e["id"] == "hello")
    assert entry["can_update"] and [r["version"] for r in entry["news"]] == ["1.2.0", "1.1.0"]
    page = unescape(client.get("/apps/store").text)
    card = page[page.index('id="app-hello"'):]
    card = card[:card.index("</article>")]
    assert "Ce qui change de la 1.0.0 à la 1.2.0" in card and "<details class=\"o-store-news\" data-store-news open>" in card
    assert "Chaque mot a une humeur." in card and "Première version de l'app de démonstration." not in card
    assert card.index("Ce qui change") < card.index('data-action="update"')       # read before "Mettre à jour"


def test_store_shows_recent_news_of_an_app_not_installed(client, core):
    entry = next(e for e in client.get("/api/store").json()["apps"] if e["id"] == "hello")
    assert not entry["installed"] and [r["version"] for r in entry["news"]] == ["1.2.0", "1.1.0", "1.0.0"]
    page = unescape(client.get("/apps/store").text)
    assert "Nouveautés récentes" in page


def test_store_news_from_a_forgejo_registry_need_no_extra_request(make_app, tmp_path):
    """The news come with oustal-app.json, which the catalogue reads anyway: no archive is downloaded to show them."""
    import httpx
    out = tmp_path / "pub"
    build_archive(HELLO, out)
    meta = (out / "oustal-app.json").read_bytes()
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path.endswith("/api/v1/packages/lepikouze"):
            return httpx.Response(200, json=[{"name": "oustal-hello", "version": "1.2.0"}] if request.url.params.get("page") == "1" else [])
        if request.url.path.endswith("/oustal-app.json"):
            return httpx.Response(200, content=meta)
        return httpx.Response(404)
    app = make_app(store_dir="", store_url="https://git.example.org/lepikouze")
    core = app.state.core
    real = httpx.Client
    core.http_transport = httpx.MockTransport(handler)
    entries, errors = core.store.entries("en", refresh=True)
    assert errors == {}, errors
    hello = next(e for e in entries if e["id"] == "hello")
    assert hello["news"][0]["items"] == ["A greeting can be planned for a day and a time, with a reminder, and ticked off from Today."]
    assert not any(p.endswith(".tar.gz") for p in seen)
    assert real is httpx.Client


def test_installed_app_without_news_file_takes_the_published_news(core, tmp_path):
    folder = tmp_path / "hello"
    shutil.copytree(HELLO, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (folder / "news.toml").unlink()                                      # packaged before the app had news
    core.store.install_from_folder(folder, actor=admin_user(core))
    assert [r["version"] for r in core.store.installed_news("hello")] == ["1.2.0", "1.1.0", "1.0.0"]   # from the registry


# --- An app's news, the "New" dot, "À propos" ---------------------------------------------------------------------------

def dot_in_sidebar(html, app_id):
    m = re.search(rf'data-pin="{app_id}">(.*?)</a>', html, re.S)
    return bool(m and "data-news-dot" in m.group(1))


def test_news_page_and_the_new_dot_per_person(app, client, core):
    admin = admin_user(core)
    core.store.install("hello", "1.0.0", actor=admin)
    claire = make_member(core)
    with core.db.tx() as conn:
        conn.execute("INSERT INTO user_apps(user_id, app_id, position) VALUES (?, 'hello', 0)", (claire["id"],))
    tok = re.search(r'<meta name="csrf" content="([^"]+)"', client.get("/account").text).group(1)
    client.post("/my-apps/hello/pin", data={"_csrf": tok, "pinned": "1"})
    page = client.get("/apps/hello/").text
    assert 'href="/news/hello"' in page and "data-news-dot" not in page          # installed, never updated: no dot
    time.sleep(0.01)
    core.store.install("hello", "1.2.0", actor=admin)
    page = client.get("/apps/hello/").text
    assert dot_in_sidebar(page, "hello")                                     # the pinned icon in the sidebar
    menu = page[page.index('id="o-app-menu"'):]
    assert re.search(r'href="/news/hello" data-news-link>[^\n]*data-news-dot', menu[:menu.index("</header>")])
    assert dot_in_sidebar(client.get("/today").text, "hello")
    # Opening the news shows the whole history of the installed version and clears the dot, for Louis only.
    news = unescape(client.get("/news/hello").text)
    assert 'data-news-page="hello"' in news and "Nouveautés de Bonjour" in news
    assert [v for v in re.findall(r'data-news-version="([\d.]+)"', news)] == ["1.2.0", "1.1.0", "1.0.0"]
    assert "Version installée : 1.2.0" in news
    assert not dot_in_sidebar(client.get("/today").text, "hello")
    assert "data-news-dot" not in client.get("/apps/hello/").text
    other = TestClient(app)
    assert login(other, "claire", password_for("member")).status_code == 303
    assert "data-news-dot" in other.get("/apps/hello/").text                  # Claire has not opened it yet
    assert other.get("/news/hello").status_code == 200
    assert "data-news-dot" not in other.get("/apps/hello/").text
    # A newer release later brings the dot back.
    with core.db.tx() as conn:
        conn.execute("UPDATE news_seen SET version = '1.1.0' WHERE app_id = 'hello'")
    assert "data-news-dot" in client.get("/apps/hello/").text
    # Someone without the app on their page cannot read its news; an unknown app is 404.
    make_member(core, "paul", password_for("member-2"), "paul@example.org")
    paul = TestClient(app)
    assert login(paul, "paul", password_for("member-2")).status_code == 303
    assert paul.get("/news/hello").status_code == 404 and client.get("/news/nope").status_code == 404


def test_new_account_after_an_update_sees_no_dot(app, client, core):
    admin = admin_user(core)
    core.store.install("hello", "1.0.0", actor=admin)
    core.store.install("hello", "1.2.0", actor=admin)
    time.sleep(0.01)
    claire = make_member(core)
    with core.db.tx() as conn:
        conn.execute("INSERT INTO user_apps(user_id, app_id, position) VALUES (?, 'hello', 0)", (claire["id"],))
    other = TestClient(app)
    assert login(other, "claire", password_for("member")).status_code == 303
    assert "data-news-dot" not in other.get("/apps/hello/").text


def test_about_page(client):
    page = unescape(client.get("/today").text)
    assert 'href="/about"' in page and "À propos" in page                   # in the account menu
    about = unescape(client.get("/about").text)
    assert re.search(r"data-about-version>0\.6\.2<", about) and re.search(r"data-about-api>1\.12\.0<", about)
    assert [v for v in re.findall(r'data-news-version="([\d.]+)"', about)] == ["0.6.2", "0.6.1", "0.6.0", "0.5.11", "0.5.10", "0.5.9", "0.5.8", "0.5.7", "0.5.6", "0.5.5", "0.5.4", "0.5.3", "0.5.2", "0.5.1"]
    assert "« Nouveautés » dans le menu ⋯ de chaque app" in about


def test_about_in_english(app):
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    tok = re.search(r'<meta name="csrf" content="([^"]+)"', c.get("/account").text).group(1)
    c.post("/account/preferences", data={"_csrf": tok, "lang": "en", "theme": "system"})
    about = unescape(c.get("/about").text)
    assert 'lang="en"' in about and "What's new in Oustal" in about and "“What's new” in each app's ⋯ menu" in about


def test_the_folded_sidebar_keeps_the_inbox_text():
    """The rail hides the account button's name; the inbox items use the same text class and must stay visible."""
    css = (ROOT / "oustal" / "static" / "oustal.css").read_text()
    rules = [r for r in re.findall(r"([^{}]+)\{([^}]*)\}", css) if "display: none" in r[1] or "display:none" in r[1]]
    for selectors, _ in rules:
        for sel in selectors.split(","):
            sel = " ".join(sel.split())
            assert sel != ".is-collapsed .o-user-text", "the rail would hide the text of the notifications"
