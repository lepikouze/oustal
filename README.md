# Oustal

A private web app for a household: a light core (accounts, shell, settings, notifications, an AI assistant, the Today
page) and **independent apps** that are installed, updated and rolled back one at a time from a built-in store, without
rebuilding or redeploying the image. One container, one SQLite file per app, no build step.

Stack: Python 3.12, FastAPI, Jinja2 pages rendered on the server, SQLite, a few hundred lines of vanilla JavaScript
(native `<dialog>`, `popover`, `<details>`). DM Sans and Lucide icons. Light and dark themes, French interface with an
English switch.

## Apps

| App | What it does |
|---|---|
| **Tasks** | tasks and reminders, lists, tags, recurring tasks |
| **Notes** | notes with checklists, labels, pictures, reminders and sharing |
| **Calendar** | day, week, month and schedule views; two-way CalDAV, iCloud and Google sync; ICS subscriptions |
| **Daily** | the household's news reader: RSS / Atom feeds and GitHub releases, ranked per person, headlines twice a day |
| **Meals** | recipe box (typed in or imported from a web page), week menu, shopping list by aisle |
| **Trips** | bookings in local time, day-by-day plan, packing, shared expenses and travel papers |
| **Domus** | the home inventory: a plan by level, appliances with warranties, invoices and manuals, upkeep, clothes left in another home, catch-all storage boxes, "Where is…?" search |

The assistant ("Ask AI" on every page) works with any OpenAI-compatible server (llama.cpp, vLLM, LM Studio, Ollama) or a
cloud provider (OpenAI, Anthropic, Google Gemini, OpenRouter, Mistral, DeepSeek). Local models are first-class: every AI
result that matters (dates, amounts, rooms read from a plan…) is checked by code before it is kept. An MCP server lets
an external agent work on each person's data (`docs/hermes.md`).

Writing an app: `docs/apps.md`. Design system: `docs/design.md`. History: `CHANGELOG.md`.

## Acknowledgements

Oustal was inspired by [Promptly](https://github.com/tristenlammi/Promptly). Promptly was too demanding in resources
for a small home server (a dozen services, several gigabytes of RAM), so we kept its idea and its design and wrote
everything again from scratch, to keep things simple: a single app in a single container.

## Run it locally

```sh
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
OUSTAL_DATA=./data .venv/bin/uvicorn --factory oustal.main:factory --port 8080
```

Open http://localhost:8080: the first visit creates the administrator account. To try the store without Forgejo,
publish the demo app into a folder and point the store at it:

```sh
.venv/bin/python tools/oustal_apps.py publish tests/fixtures/hello-1.0.0 --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/hello --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/tasks --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/notes --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/calendar --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/daily --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/meals --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/trips --registry-dir ./registry
.venv/bin/python tools/oustal_apps.py publish apps/domus --registry-dir ./registry
OUSTAL_DATA=./data OUSTAL_STORE_DIR=./registry .venv/bin/uvicorn --factory oustal.main:factory --port 8080
```

## Tests

```sh
.venv/bin/python -m pytest -q                      # core and apps (apps/*/tests; the CalDAV tests start Radicale)
OUSTAL_REAL_LLM=http://10.0.0.5:8080/v1 .venv/bin/python -m pytest -q -k real_model   # opt-in: one tiny chat on a real server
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
                   apps/notes Notes, apps/calendar Calendar, apps/daily Daily, apps/meals Meals, apps/trips Trips,
                   apps/domus Domus)
tests/             core tests (tests/fixtures/hello-1.0.0 is the previous release of hello)
e2e/               the browser journey (Playwright)
tools/             oustal_apps.py: check, package, publish an app; list changed apps
docs/              apps.md (writing and shipping an app, its news.toml), design.md (design system), hermes.md (Hermes and the MCP server)
                   (the image build also packages the first-party apps into /opt/oustal/bundled)
```

## Configuration

Nothing is required. Environment variables (everything else is set in Settings by an administrator):

| Variable | Use |
|---|---|
| `OUSTAL_DATA` | data folder (default `./data`, `/data` in the image) |
| `PUBLIC_URL` | public address; when set, Settings → Sign-in shows it read-only ("set by the PUBLIC_URL variable"), otherwise it is edited there |
| `SESSION_SECRET`, `OUSTAL_SECRET_KEY` | session signing and encryption of stored secrets; generated in `data/secrets/` when empty |
| `OUSTAL_LANG` | default language (`fr`) |
| `OUSTAL_STORE_DIR` | a local app registry folder, used when no store is set in Settings |
| `OUSTAL_STORE_URL`, `OUSTAL_STORE_OWNER`, `OUSTAL_STORE_TOKEN` | the store's Forgejo registry (URL, package owner, optional read token): when URL and owner are set, the store uses them and Settings → Apps shows them read-only |
| `OUSTAL_BUNDLED_DIR` | archives of the first-party apps shipped with the core (`/opt/oustal/bundled` in the image, see below) |
| `OUSTAL_BOOTSTRAP_ADMIN` | `username:password` creates the first admin without the setup page (automated installs) |
| `OUSTAL_REMINDERS_LOOP` | `0` disables the background loop (app reminders, morning summaries, app jobs such as calendar sync, AI tasks, the clean-up of temporary chats, every minute) |
| `OUSTAL_LOOP_SECONDS` | period of that loop (default 60; the browser tests use a few seconds) |

A setting an environment variable forces is shown read-only in Settings with the variable's name, never silently
ignored.

The data volume holds everything:

```
/data/core.sqlite             accounts, settings, notifications, installed apps, recent opens, morning summaries sent, tags,
                              the news each person has opened (the "Nouveau" dot),
                              conversations, AI tasks and their runs, the prompt library, MCP tokens (hashed), token usage,
                              model providers (API keys sealed with the core's key) and custom models
/data/apps/<id>/<version>/    app code (the active version and the previous one, for rollback)
/data/app-data/<id>.sqlite    each app's own database
/data/backups/apps/           copies taken before every migration and every rollback
/data/secrets/                generated keys (keep them with the backups)
```

## Docker

`docker compose up -d` builds the core image, runs it as a non-root user with a read-only root file system, a `/data`
volume and a health check on `/health`.

### First-party apps shipped in the image

The image build packages `apps/tasks`, `notes`, `calendar`, `daily`, `meals`, `trips` and `domus` (not the `hello` demo) from the source tree
into `/opt/oustal/bundled` (the same archives as the registry: `tools/oustal_apps.py publish --registry-dir`) and sets
`OUSTAL_BUNDLED_DIR` to it. Then:

- **Fresh install** (no app ever installed): the bundled apps are installed at start and put on the administrator's Apps
  page (the bootstrap administrator, or the one created on the setup page). This happens once: an app uninstalled later
  is not brought back, and its data stays (installing it again picks it up).
- **Existing install**: nothing is installed or changed; the store lists the bundled versions with the registry's.
- **Updates**: the store offers the newest version among the registry and the image. A bundled version newer than the
  installed one is offered as an update ("Shipped in the image"), **never applied on its own**; a newer registry
  version is offered as usual. Each person still adds or removes the apps on their own page.
- Settings → Apps lists the bundled versions; with `OUSTAL_STORE_URL` / `_OWNER` (and `_TOKEN` for a private registry)
  the registry needs no setup in the interface.

### Model providers

Settings → Models has four tabs: **Connections** (providers: OpenRouter, OpenAI, Anthropic,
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

## License

MIT — see `LICENSE`. Third-party components: `THIRD_PARTY_NOTICES.md`.
