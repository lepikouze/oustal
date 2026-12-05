# Create an Oustal app

This guide gets you from nothing to your own app installed in Oustal. It is short on purpose. The full reference is
[apps.md](apps.md); the design system is [design.md](design.md).

Most people will write their app with an AI coding assistant. That works well: read this page to know what you are
asking for, then give the assistant [AGENTS-app.md](AGENTS-app.md) (see the last section).

## What an app is

An app is a small Python package with a manifest, its own SQLite database and its own pages. Oustal downloads it from a
registry, checks it and loads it while running, under `/apps/<id>`. Each app is installed, updated and rolled back on its
own, without touching the others.

An app can show pages inside the Oustal frame, keep data in its own database, add a card to Today, answer the
search box and the Ctrl K palette, send reminders, run background jobs, give the assistant actions (with undo), call
other apps' actions, keep files and encrypted secrets, and ask the AI model for short answers.

An app cannot:

- import Oustal's own code (`oustal.*`) or another app: it only imports `oustal_sdk`;
- read another app's database or the core's: it goes through `ctx` and other apps' public actions;
- install Python packages: it uses the libraries the Oustal image already has (FastAPI, Jinja2, httpx, Pillow…);
- use inline `<script>` or `style="…"`: the page's security policy blocks them.

An app runs inside Oustal with access to its data. Only install apps whose author you trust.

## The 5-minute path

You need a clone of Oustal (the tools and the test harness use the core) and Python 3.12.

```sh
cd ~ && git clone https://github.com/lepikouze/oustal && cd oustal
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

**1. Copy the demo app and rename it.** Here the new app is called `jots`. The id is 2 to 31 lowercase letters, digits
or `_`, starting with a letter. It is also the name of the Python package.

```sh
mkdir -p ~/my-apps && cp -r apps/hello ~/my-apps/jots && cd ~/my-apps/jots
mv hello jots && mv tests/test_hello.py tests/test_jots.py
grep -rl hello . | xargs sed -i 's/hello/jots/g'                  # id, entry point, text keys, URLs in tests
sed -i 's/1\.2\.0/0.1.0/' oustal-app.toml jots/logic.py tests/test_jots.py
```

Then edit `oustal-app.toml` (name, tagline, description, icon, colour), and replace `news.toml` and `CHANGELOG.md`:

```toml
# news.toml
[[release]]
version = "0.1.0"
date = "2026-12-05"
fr = ["Première version."]
en = ["First version."]
```

**2. Check it and run its tests** (from the Oustal clone):

```sh
cd ~/oustal
.venv/bin/python tools/oustal_apps.py check ~/my-apps/jots         # jots 0.1.0: ok (schema 3)
.venv/bin/python -m pytest -q ~/my-apps/jots/tests                 # 7 passed
```

**3. Publish it into a folder.** A folder is a registry.

```sh
.venv/bin/python tools/oustal_apps.py publish ~/my-apps/jots --registry-dir ./registry
```

**4. Start Oustal** with that folder as a registry:

```sh
export OUSTAL_SECRET_KEY=$(openssl rand -hex 32)                   # keep it: ./data needs the same key next time
OUSTAL_DATA=./data OUSTAL_STORE_DIR=./registry .venv/bin/uvicorn --factory oustal.main:factory --port 8080
```

Open http://localhost:8080 and create the administrator account. (Instead of `OUSTAL_STORE_DIR`, you can add the folder
in **Settings → Apps → Registries** as a *Local folder*.)

**5. Install it.** Open **Get apps**: "Petits mots" / "Jots" is listed. Click **Install**. The app is now in your
sidebar, at `/apps/jots/`.

To ship a change: bump the version, add its entry to `news.toml`, publish again, then click **Update** in Get apps.

## Anatomy of an app folder

```
jots/
├─ oustal-app.toml     manifest: id, version, core_api range, names, icon, colour, entry point
├─ news.toml           what changed, for the people who use the app (one entry per version, French and English)
├─ CHANGELOG.md        what changed, for developers
├─ jots/__init__.py    the package, named like the id; it defines APP = AppSpec(...)
├─ jots/…              your other modules (routes.py, logic.py…; relative imports work)
├─ migrations/         0001_init.sql, 0002_mood.py… numbered without gaps, never edited once published
├─ templates/          Jinja pages, each extends "app_shell.html"
├─ locales/            fr.json and en.json: every text the person sees, with the same keys
├─ static/             optional CSS, JS, images, served at /apps/<id>/static/<version>/…
└─ tests/              pytest with oustal_sdk.testing (not packaged)
```

In the manifest, `core_api` is the range of SDK versions the app works with. The current one is
`oustal_sdk.API_VERSION` (1.12.0). If you use something added in 1.8, write `core_api = ">=1.8,<2"`. `color` paints the
icon square only, never buttons; `icon` is a [Lucide](https://lucide.dev/icons) name.

## The building blocks

Everything is declared in `APP = AppSpec(...)` and every field is optional. Every function gets `ctx`, an
`AppContext`: the person (`ctx.user`, `None` in a job), the app's database (`ctx.db`), texts (`ctx.t`), time
(`ctx.now()`, in the person's time zone).

**Pages.** A FastAPI router, mounted under `/apps/<id>`. Sign-in and CSRF are checked before your code runs.

```python
import time

from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse
from oustal_sdk import AppContext, AppSpec, Tab, context

router = APIRouter()

@router.get("/")
def home(ctx: AppContext = Depends(context)):
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ?", (ctx.user.id,)).fetchall()
    return ctx.render("index.html", greetings=rows)

@router.post("/add")
def add(text: str = Form(""), ctx: AppContext = Depends(context)):
    with ctx.db:                                            # commits
        ctx.db.execute("INSERT INTO greetings(owner_id, text, created_at) VALUES (?, ?, ?)",
                       (ctx.user.id, text.strip()[:200], time.time()))
    return RedirectResponse(ctx.url("/"), status_code=303)

APP = AppSpec(router=router, tabs=[Tab("home", "hello.tab.home", "hand", "/")])
```

```html
{% extends "app_shell.html" %}
{% block app_content %}
<div class="o-page o-page--narrow">
  <form method="post" action="{{ app_base }}/add">
    <input type="hidden" name="_csrf" value="{{ csrf }}">
    <label class="o-field"><span class="o-label">{{ t('hello.field.text') }}</span><input class="o-input" name="text" required></label>
    <button class="o-btn o-btn--primary o-btn--sm" type="submit">{{ t('hello.add') }}</button>
  </form>
</div>
{% endblock %}
```

**Database and migrations.** Each app has its own SQLite file. `migrations/0001_init.sql` creates the tables; later
changes are new files (`0002_….sql`, or `0002_….py` with `migrate(conn)`). Keep an `owner_id` column and filter on
`ctx.user.id` in every query: the core only knows who is signed in, your app decides who sees what.

**Today card.** `today=lambda ctx: TodayCard(title=…, lines=[CardLine(text, link="/g/3", check="/api/done/3")])`
and `today_sections=[TodaySection("hello", "hello.section", order=70)]`. `check` draws a tick box that POSTs to your
route. `day(ctx) -> Day` adds to the summary line, the progress ring and the morning summary.

**Search.** `search=lambda ctx, q: [SearchResult(title=…, link="/g/3", icon="hand")]`.

**Palette commands**, in both languages ("greeting call grandma tomorrow 3pm"):

```python
Command(name="new_greeting", label="hello.cmd.new", icon="hand",
        triggers={"fr": ["mot", "nouveau mot"], "en": ["greeting", "new greeting"]},
        run=lambda ctx, text: CommandResult(ctx.t("hello.cmd.done", text=text), "/"))
```

`oustal_sdk.when.parse(text, ctx.now().date())` reads dates like "demain 15h" or "next Monday".

**Reminders.** `reminders(ctx, start, end)` returns `Reminder(key, title, at)` for what falls in the window (`at`
carries a time zone: build it from `ctx.now()`). The core calls it every minute and sends each `key` once, so make the
key stable for one occurrence.

**Jobs.** `jobs=[Job("sync", run, every=15)]` runs `run(ctx)` every 15 minutes. There is no user in a job: walk your
own rows, use `ctx.for_user(user_id)` to act for one person, `ctx.notify(title, body, link, user_id=…)` to tell them.
`ctx.run_job("sync")` starts it now.

**Assistant actions, with undo.** The assistant (chat, Ask AI, AI tasks) calls them as the person.

```python
def add_greeting(ctx, text):
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO greetings(owner_id, text, created_at) VALUES (?, ?, ?)",
                             (ctx.user.id, text[:200], time.time()))
    return {"id": cur.lastrowid}                            # keep what undo needs

def undo_add(ctx, args, result):
    with ctx.db:
        ctx.db.execute("DELETE FROM greetings WHERE id = ? AND owner_id = ?", (result["id"], ctx.user.id))

AIAction(name="add_greeting", description="Add a greeting for the user.", run=add_greeting, writes=True,
         undo=undo_add, parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
```

Arguments are checked against `parameters` (a JSON schema) before `run`. Set `destructive=True` for deletions: the chat
asks the person first.

**Calling another app.** Never import it. Call its public action, and only offer the feature when it is there:

```python
if "tasks__add_tasks" in ctx.actions():
    ctx.call_action("tasks__add_tasks", tasks=[{"title": "Buy bread"}])
```

**Files.** `ctx.files_dir()` is the app's own folder on disk. Write each file once under a new random name, keep the
name in the database, and serve it from a route that checks access. Never from `static/`.

**AI.** `ctx.ai(prompt, system=…, max_tokens=…)` returns a short answer from the household's model, which is often a
local one. It raises `AIError` when no model answers: show your own message. Hide the feature when
`ctx.ai_available()` is false. **Check AI output with code**: keep only what you can verify (a date that parses, an
amount found in the document, a title of the right length). The model proposes; your code decides.

**Texts in two languages.** Every text the person sees is a key in `locales/fr.json` and `locales/en.json`, with the
same keys in both. `ctx.t("hello.planned", date=…)` in Python, `{{ t('hello.add') }}` in templates. A text can have a
plural form: `{"one": "{n} greeting", "other": "{n} greetings"}` with `ctx.t(key, n=3)`.

**Secrets.** A password or token the person gives you: store `ctx.seal(text)`, read it back with `ctx.unseal(value)`.
Never send it back to a page.

## Versions and news

- `version` is `x.y.z`. A published version never changes: to ship anything, bump it. Fixes bump the last number, new
  features the middle one.
- Each version needs an entry in `news.toml`: `version`, `date` (YYYY-MM-DD), then `fr` and `en`, each a list of 1 to 12
  items of at most 400 characters. Write what the person notices ("You can search by tag"), not how ("`find` takes
  `tag`").
- A schema change is a new migration. Never edit a published one.

`tools/oustal_apps.py check` refuses the app when: the manifest is invalid (id, version, `core_api` range, entry point
not named like the id, icon, colour), the package's `__init__.py` is missing, migrations are badly named or have gaps,
`locales/fr.json` or `locales/en.json` is missing, `core_api` does not accept the current SDK, or `news.toml` is
missing, invalid or has no entry for the version. It does not check that both locale files have the same keys: do it
yourself (see [AGENTS-app.md](AGENTS-app.md)).

## Testing

`AppHarness` starts a throw-away Oustal with only your app, installed through the same checks as a real archive, and
signs a test user in. A green test means the app would install.

```python
from pathlib import Path
from oustal_sdk.testing import AppHarness

APP_DIR = Path(__file__).resolve().parent.parent

def test_add_then_find(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    assert h.client.get("/apps/jots/").status_code == 200
    h.client.post("/apps/jots/add", data={"_csrf": h.csrf(), "text": "Salut"})
    spec = h.core.host.loaded["jots"].spec
    with h.context() as ctx:                        # the AppContext of the test user
        assert [r.title for r in spec.search(ctx, "alu")] == ["Salut"]
        assert ctx.call_action("jots__list_greetings", limit=5)["greetings"][0]["text"] == "Salut"
```

Run it from the Oustal clone: `.venv/bin/python -m pytest -q ~/my-apps/jots/tests`. The test user's language is
French. If a test needs a second account's password, use `oustal_sdk.testing.password_for("name")`.

## Publishing

All commands run from the Oustal clone. Each one runs `check` first.

**To a folder** (testing, offline installs, a share on your server):

```sh
.venv/bin/python tools/oustal_apps.py publish ~/my-apps/jots --registry-dir /srv/oustal-registry
```

**To Forgejo or Gitea** (its generic package registry). The token needs package write access. The address ends with
the package owner:

```sh
REGISTRY_USER=lepikouze REGISTRY_TOKEN=… .venv/bin/python tools/oustal_apps.py publish ~/my-apps/jots \
    --forgejo https://git.example.org/lepikouze
```

A version already published there is skipped.

**To a GitHub repository**, through its releases. The tool builds the files; you attach them to a new release:

```sh
curl -LO https://github.com/lepikouze/oustal-jots/releases/latest/download/apps.json    # skip the first time
.venv/bin/python tools/oustal_apps.py github-registry ~/my-apps/jots --repo lepikouze/oustal-jots --tag v0.1.0 \
    -o dist/github --previous apps.json                                                 # no --previous the first time
```

Create the release `v0.1.0` in `lepikouze/oustal-jots` and attach every file of `dist/github` (`apps.json`, the archive
and its `.sha256`). The store reads `apps.json` from the latest release; it lists every version, so always start from
the previous one.

**Add the registry in Oustal.** An administrator opens **Settings → Apps → Registries** and adds a *Forgejo / Gitea
registry* (`https://git.example.org/lepikouze`), a *GitHub repository* (`lepikouze/oustal-jots`) or a *Local folder*
(its path on the server; inside the container with Docker), with a read token if it is private. Oustal shows a
warning: the apps of a registry run inside Oustal with access to their data, so confirm only for an author you trust.
The app then shows in **Get apps**.

## Build it with an AI assistant

Give your assistant [AGENTS-app.md](AGENTS-app.md): it holds the rules, the checklist and the common mistakes. Then
describe the app in plain words. A prompt to start from:

```text
Read docs/AGENTS-app.md, docs/create-an-app.md and the demo app in apps/hello of this Oustal clone.
Then create a new Oustal app in ~/my-apps/<id>, starting from a copy of apps/hello.

The app: <what it does, in 2–5 sentences>.
Who uses it: <each person alone / shared by the household>.
Pages: <list>.
On Today: <a card? what lines?>.  In the palette: <commands, French and English words>.
For the assistant: <actions it may call; which ones change data; which ones delete>.
Reminders / background jobs / files / AI: <only what you need>.

Rules: follow docs/AGENTS-app.md exactly. Start at version 0.1.0 with its news.toml entry.
Write tests with oustal_sdk.testing.AppHarness for every route and hook you add.
When done, run `tools/oustal_apps.py check` and the app's tests from the Oustal clone, fix what fails,
and show me the output. Do not publish.
```

Then follow the 5-minute path from step 3 to try it.
