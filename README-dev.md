# Oustal — developer README

A private home web app for a household: a light core (accounts, shell, settings, notifications, assistant, Today) and
**independent apps** (tasks, notes, calendar, photos…) that are installed, updated and rolled back one at a time from a
built-in store, without rebuilding or redeploying the image.

Stack: Python 3.12, FastAPI, Jinja2 pages rendered on the server, SQLite, a few hundred lines of vanilla JavaScript
(native `<dialog>`, `popover`, `<details>`), no build step. DM Sans (local files) and Lucide icons (inline SVG).
Light and dark themes (system by default), French interface with an English switch.

This branch holds **lot 0** (the core), **lot 1** (Today, the "Add anything" palette, Customise, morning summary),
**lot 2** (the Tasks & reminders app, `apps/tasks`), **lot 3** (the Notes app, `apps/notes`), **lot 4** (the Calendar
app, `apps/calendar`, with two-way CalDAV / iCloud / Google sync), **lot 5** (the assistant in the core: the chat
page, "Ask AI" on every page, AI tasks and the prompt library, one inference queue, and an MCP server through which
each person's Hermes works on their data — see `docs/hermes.md`) and **lot 5.1** (model providers — OpenAI-compatible,
Anthropic, Google Gemini, Ollama… — with custom and local models, the first-party apps shipped in the image, read-only
sharing, reminders and pictures in Notes, core tags in Tasks, connected accounts on the account page). 0.5.2 corrects
what real use found: a calendar change reaches its synced server at once (changes made elsewhere come in every 5
minutes from Google, 10 from CalDAV / iCloud), unticked labels hide dated tasks too, and tags work in every search and
for the assistant. 0.5.3 adds **Daily** (`apps/daily`), the household's news reader: feeds collected once for the
household (RSS / Atom, GitHub releases), stories grouped and ranked by code for each person, "À la une" twice a
day with summaries by the local model made only from the text read, a dense list with a reader panel; and core API 1.8
(`ctx.for_user` in jobs, background priority for `ctx.ai`, headlines in the morning summary). 0.5.4 adds **Meals** (`apps/meals`), the
household's recipe box, week menu and shopping list in the spirit of Mealie: recipes typed in (ingredients read from
French or English text) or imported from a web page (its schema.org Recipe, read once, no AI; the photo re-encoded),
servings that rescale, a cooking mode, the week shown on Today, in the morning summary and in the Calendar ("Repas",
Calendar 1.4.0), a shopping list merged and sorted by aisle that can go to Notes, help from the local model; and core
API 1.9 (Pillow in the image, "…" in palette triggers). 0.5.5 adds **user-facing news**: each app's `news.toml` (plain
French and English, checked at packaging) shown in the store before an update, behind "Nouveautés" in each app's ⋯
menu with a "Nouveau" dot after an update, and the core's own in "À propos"; it fixes the bell of the folded sidebar,
and ships Meals 1.1.0 (rounded counts and agreement, the week added twice without doubling the list, touch drag and
drop, one Notes note kept up to date through Notes 1.4.0). 0.5.6 makes **Ask AI follow the page**: each app gives the panel's prompts for
the page and the item shown (core API 1.10, `AppSpec.ai_prompts`, from its own locales; the core pages have theirs), the
panel left open moves with the person to the next page, its thread, prompts and context, and the pages' AI buttons
("Planifier ma journée", Meals' "Que faire avec ce que j'ai ?" and "Proposer le menu") became prompts (Tasks 1.5.0,
Notes 1.5.0, Calendar 1.5.0, Daily 1.1.0, Meals 1.2.0, which also reads recipe sites' "endive(s)" and capitals better).
0.5.7 gives **the page its room** with the sidebar and Ask AI both open (the panel folds the sidebar to its rail on
medium screens and becomes a drawer on narrow ones; pages lay out from their own width, core API 1.11 `@container
main`), keeps the panel usable over a dialog, shows a "Nouveau" dot on "À propos" after an update, and makes Meals'
"Envoyer vers Notes" one note for the household (Meals 1.3.0, Notes 1.6.0 `share_note`, Daily 1.1.1, Calendar 1.5.1).

## Run it locally

```sh
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
echo "OUSTAL_SECRET_KEY=$(openssl rand -hex 32)" > .env.dev     # the master key: keep it, the data needs it
set -a; . ./.env.dev; set +a
OUSTAL_DATA=./data .venv/bin/uvicorn --factory oustal.main:factory --port 8080
```

Open http://localhost:8080: the first visit creates the administrator account and chooses the instance's default
language. The store always reads the official registry (the GitHub releases of `lepikouze/oustal`); to try it with
local apps, publish them into a folder and add the folder in Settings → Apps → Registries (or give it with
`OUSTAL_STORE_DIR`, kept for automated installs):

```sh
.venv/bin/python tools/oustal_apps.py publish tests/fixtures/hello-1.0.0 --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/hello --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/tasks --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/notes --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/calendar --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/daily --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/meals --registry-dir ./registry
OUSTAL_DATA=./data OUSTAL_STORE_DIR=./registry .venv/bin/uvicorn --factory oustal.main:factory --port 8080
```

To write an app of your own, follow [docs/create-an-app.md](docs/create-an-app.md) (give
[docs/AGENTS-app.md](docs/AGENTS-app.md) to an AI coding assistant).

For development, `OUSTAL_OFFICIAL_REGISTRY` replaces the official registry (`github:owner/repo`, `forgejo:<address>`
or `local:<folder>`); the tests point it at an empty folder so that they never reach GitHub.

## Tests

```sh
.venv/bin/python -m pytest -q                      # core and apps (apps/*/tests; the CalDAV tests start Radicale)
                                                   # a master key is drawn per run (conftest.py), never written
OUSTAL_REAL_LLM=http://localhost:8081/v1 .venv/bin/python -m pytest -q -k real_model   # opt-in: one tiny chat on a real server
```

End to end, in Chromium (screenshots light/dark, desktop and mobile):

```sh
python3.12 -m venv ~/.venv/e2e && ~/.venv/e2e/bin/pip install -r requirements-dev.txt playwright pytest-playwright
~/.venv/e2e/bin/playwright install chromium
E2E_SHOTS=/tmp/shots ~/.venv/e2e/bin/python -m pytest e2e -q
```

## Layout

```
oustal/            the core (FastAPI app, templates, static, locales, app system in oustal/appsys, assistant in oustal/ai)
oustal_sdk/        the only module apps import: AppSpec, AppContext, migrations, test harness
apps/<id>/         first-party apps, each with its own version (apps/hello is the demo app, apps/tasks Tasks & reminders,
                   apps/notes Notes, apps/calendar Calendar, apps/daily Daily, apps/meals Meals)
tests/             core tests (tests/fixtures/hello-1.0.0 is the previous release of hello)
e2e/               the browser journey (Playwright)
tools/             oustal_apps.py: check, package, publish an app; list changed apps
.forgejo/workflows ci.yml (tests, image from main and version tags), apps.yml (publish changed apps from main)
docs/              create-an-app.md (start here to write an app), AGENTS-app.md (the brief for an AI coding assistant),
                   apps.md (writing and shipping an app, its news.toml: the reference), design.md (design system),
                   hermes.md (Hermes and the MCP server), integrations.md (SearXNG, docling-serve and Whisper for
                   the chat: Settings → Assistant)
                   (the image build also packages apps/tasks, notes, calendar, daily and meals into /opt/oustal/bundled)
```

## Configuration

One variable is required, `OUSTAL_SECRET_KEY`; everything else is set in Settings by an administrator (default
language, sign-in, e-mail, model providers, app registries…):

| Variable | Use |
|---|---|
| `OUSTAL_SECRET_KEY` | **required**: the master key (`openssl rand -hex 32`), from a `.env` file or the compose file. It encrypts stored secrets (API keys, tokens, passwords); sessions are signed with a key derived from it (HKDF). It is never written to disk; a fingerprint in the database refuses a wrong key at start. Without it, Oustal does not start and says how to make one |
| `OUSTAL_DATA` | data folder (default `./data`, `/data` in the image) |
| `PUBLIC_URL` | public address; when set, Settings → Sign-in shows it read-only ("set by the PUBLIC_URL variable"), otherwise it is edited there |
| `OUSTAL_STORE_URL`, `OUSTAL_STORE_TOKEN` | automated installs: a Forgejo/Gitea registry (`https://git.example.org/lepikouze`, the package owner last) and its optional read token, added to the registries and read-only while set (`OUSTAL_STORE_OWNER`, from before 0.6.0, is still read when the address has no owner) |
| `OUSTAL_STORE_DIR` | automated installs: a local registry folder, added to the registries the same way |
| `OUSTAL_KEY_RESET` | `1`, once, accepts a new `OUSTAL_SECRET_KEY` when the old one is lost: the stored secrets are cleared (to be entered again), the data stays |
| `OUSTAL_BUNDLED_DIR` | archives of the first-party apps shipped with the core (`/opt/oustal/bundled` in the image, see below) |
| `OUSTAL_BOOTSTRAP_ADMIN` | `username:password` creates the first admin without the setup page (automated installs) |
| `OUSTAL_REMINDERS_LOOP` | `0` disables the background loop (app reminders, morning summaries, app jobs such as calendar sync, AI tasks, the clean-up of temporary chats, every minute) |
| `OUSTAL_LOOP_SECONDS` | period of that loop (default 60; the browser tests use a few seconds) |

A setting an environment variable forces is shown read-only in Settings with the variable's name, never silently
ignored.

The chat can use three optional services, each switched on in Settings → Assistant: SearXNG (web search),
docling-serve (reading attached documents) and a Whisper server (dictation). How to run and attach them:
[docs/integrations.md](docs/integrations.md).

The data volume holds everything:

```
/data/core.sqlite             accounts, settings, notifications, installed apps, recent opens, morning summaries sent, tags,
                              the news each person has opened (the "Nouveau" dot),
                              conversations, AI tasks and their runs, the prompt library, MCP tokens (hashed), token usage,
                              model providers (API keys sealed with the core's key) and custom models
/data/apps/<id>/<version>/    app code (the active version and the previous one, for rollback)
/data/app-data/<id>.sqlite    each app's own database
/data/chat-files/<user id>/   files attached to chat messages (random names; deleted with their chat)
/data/backups/apps/           copies taken before every migration and every rollback
```

No key is kept in the volume: keep `OUSTAL_SECRET_KEY` with your backups (without it, the stored API keys, passwords
and tokens are lost, the rest of the data is not).

### Upgrading from 0.5.x

Oustal 0.5 generated its keys in `/data/secrets`. Before starting 0.6.0, put the content of `/data/secrets/key` in
`OUSTAL_SECRET_KEY` (a `.env` file or a secret variable of your stack). At the first start, Oustal checks that it is the
same key, deletes `/data/secrets` and logs it; everyone signs in again once (sessions are signed with a derived key). A
different key refuses the start and touches nothing. If `OUSTAL_SECRET_KEY` was already set and `/data/secrets/key`
does not exist, keep the same value. `SESSION_SECRET` is not read any more. `OUSTAL_LANG`, when set, becomes the
default language in Settings → General and is then ignored (remove it). A registry given by `OUSTAL_STORE_*` or set in
Settings becomes a row of Settings → Apps → Registries, and the apps installed from it keep it as their source.

## Docker

`docker compose up -d` builds the core image, runs it as a non-root user with a read-only root file system, a `/data`
volume and a health check on `/health`.

### First-party apps shipped in the image

The image build packages `apps/tasks`, `apps/notes`, `apps/calendar`, `apps/daily` and `apps/meals` (not the `hello` demo) from the source tree
into `/opt/oustal/bundled` (the same archives as the registry: `tools/oustal_apps.py publish --registry-dir`) and sets
`OUSTAL_BUNDLED_DIR` to it. Then:

- **Fresh install** (no app ever installed): the five apps are installed at start and put on the administrator's Apps
  page (the bootstrap administrator, or the one created on the setup page). This happens once: an app uninstalled later
  is not brought back, and its data stays (installing it again picks it up).
- **Existing install**: nothing is installed or changed; the store lists the bundled versions with the registries'.
- **Updates**: an app installed from the image or the official registry is updated from either (the newest wins); an
  app installed from an added registry is updated from that registry and from the image. A bundled version newer than
  the installed one is offered as an update ("Shipped in the image"), **never applied on its own**. Each person still
  adds or removes the apps on their own page.
- Settings → Apps lists the registries (the official one first, read-only) and the bundled versions.

### App registries

The store reads several registries (Settings → Apps → Registries, see `docs/apps.md`):

- **the official registry**, always there and impossible to remove: the GitHub releases of `lepikouze/oustal` (an
  `apps.json` index on the latest release); unreachable, it is shown as unavailable and the rest works. A read token can
  be set for a private repository;
- **added registries**: Forgejo/Gitea generic packages (one address, `https://git.example.org/lepikouze`), another
  GitHub repository, a folder; an optional read token is sealed with the master key. Adding one asks to confirm that its
  author is trusted (its apps run inside Oustal with access to their data).

Each installed app stays tied to its source: the store shows it, looks for updates there only, and an app with the same
id in another registry is shown as "same id, other source" (installing it means uninstalling the other first; the data
is kept).

### Model providers

Settings → Models has four tabs, like the reference app: **Connections** (providers: OpenRouter, OpenAI, Anthropic,
Google Gemini, Ollama, DeepSeek, Mistral and any OpenAI-compatible server — vLLM, llama.cpp, LM Studio; test, choose the
models offered in the chat, refresh the catalogue, enable, delete), **Defaults** (the household's chat model, the model
for titles and other small jobs, the model preselected for AI tasks), **Custom models** (a name, a base model and
instructions) and **Local models** (an Ollama server's models: list, download by name, delete). API keys are sealed
with the core's key. Requests to a provider "at home" (Ollama, an OpenAI-compatible server marked so) wait in the single
inference queue of its address; cloud providers skip it (three requests at a time each). The single server set in lot 5
became a "Compatible OpenAI" provider named "Serveur local" at the first start of 5.1.

### Set aside

Calendar invitations and RSVP (sending or answering iTIP invitations) are not built. Custom models have no knowledge
library (search is keyword based, decision 10), so there is no embedding model either.
