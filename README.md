# Oustal

**A private home for your household's everyday life: tasks, notes, calendar, news, meals, trips and the house itself,
in one small self-hosted app.**

![Oustal's Today page: the day's schedule, tasks, meals, news, the next trip and the house's upkeep in one place](docs/screenshots/today.webp)

*Oustal* means "home" in Occitan. It is a light core (accounts, a sidebar, the Today page, an assistant, settings) and
independent apps you add from a built-in store, one at a time. Each app has its own database and can be updated or
rolled back on its own, without rebuilding anything.

## What's inside

| | |
|---|---|
| **Today** — your day at a glance: schedule, tasks, tonight's dinner, headlines, the next trip, what the house needs. | **Ask AI** — an assistant beside every page that knows what you are looking at and can act in your apps. |
| [![Today](docs/screenshots/today.webp)](docs/screenshots/today.webp) | [![Ask AI](docs/screenshots/ask-ai.webp)](docs/screenshots/ask-ai.webp) |
| **Tasks** — lists, due dates, repeats, reminders, steps and labels; type "tomorrow 3pm" and it understands. | **Notes** — quick notes and checklists, colours, labels, pictures, shared with the household. |
| [![Tasks](docs/screenshots/tasks.webp)](docs/screenshots/tasks.webp) | [![Notes](docs/screenshots/notes.webp)](docs/screenshots/notes.webp) |
| **Calendar** — day, week, month and schedule views, shared calendars, two-way sync with CalDAV, iCloud and Google. | **Daily** — your news reader: feeds collected once, ranked for each person, a morning summary and a reader panel. |
| [![Calendar](docs/screenshots/calendar.webp)](docs/screenshots/calendar.webp) | [![Daily](docs/screenshots/daily-dark.webp)](docs/screenshots/daily-dark.webp) |
| **Meals** — a recipe box (typed in or imported from a web page), the week's menu and a shopping list sorted by aisle. | **Meals** — recipes that rescale, a cooking mode, the menu on Today and in the Calendar. |
| [![Meals: the week's menu](docs/screenshots/meals-week.webp)](docs/screenshots/meals-week.webp) | [![Meals: a recipe](docs/screenshots/meals-recipe.webp)](docs/screenshots/meals-recipe.webp) |
| **Trips** — bookings in local time, a day-by-day plan, packing lists, shared expenses and a check that finds what does not fit. | **Domus** — your home drawn room by room, with its equipment, papers, warranties and upkeep. "Where is…?" finds anything. |
| [![Trips](docs/screenshots/trips.webp)](docs/screenshots/trips.webp) | [![Domus: the plan](docs/screenshots/domus-plan.webp)](docs/screenshots/domus-plan.webp) |
| **Domus** — an item with its invoice and manual, the warranty end and the next upkeep. | **The store** — add, update and roll back apps, from the official registry, your own registries or a folder. |
| [![Domus: an item](docs/screenshots/domus-item.webp)](docs/screenshots/domus-item.webp) | [![The app store](docs/screenshots/store.webp)](docs/screenshots/store.webp) |

On a phone, and in the dark:

![Today, a recipe and a trip on a phone](docs/screenshots/phones.webp)

![The trip plan in dark mode](docs/screenshots/trips-dark.webp)

## Why Oustal

- **Private.** Your household's data stays on your server. Nothing is sent anywhere unless you connect a service
  yourself.
- **One container, one SQLite.** No database server, no queue, no build step. Back up one folder and you are done.
- **Local AI first.** The assistant works with a model running at home on any OpenAI-compatible server (llama.cpp, vLLM,
  LM Studio, Ollama…) or with cloud providers (OpenAI, Anthropic, Google Gemini, Mistral, OpenRouter…). Every AI
  result that matters is checked by code: a summary only uses the text it was given, an invoice read by the model is
  checked against the document, a trip check or a news ranking is computed, not guessed.
- **Apps, not a monolith.** Each app is a small Python package with its own database, installed and updated at runtime.
  Write your own: start with [docs/create-an-app.md](docs/create-an-app.md).
- **French and English**, light and dark themes, made for phones as much as for desktops.

## Quick start

With Docker, in an empty folder, make the master key and a `compose.yaml`:

```sh
echo "OUSTAL_SECRET_KEY=$(openssl rand -hex 32)" > .env
```

```yaml
services:
  oustal:
    image: ghcr.io/lepikouze/oustal:latest
    restart: unless-stopped
    ports: ["8080:8080"]
    environment:
      OUSTAL_SECRET_KEY: ${OUSTAL_SECRET_KEY:?set it in .env}
      PUBLIC_URL: ${PUBLIC_URL:-}          # optional, e.g. https://oustal.example.org
    volumes: ["oustal-data:/data"]
volumes:
  oustal-data:
```

```sh
docker compose up -d
```

Open http://localhost:8080: the first visit creates the administrator account and chooses the default language, and
the first-party apps shipped in the image are installed. The store also reads the official app registry (this
repository's releases) and the registries you add in **Settings → Apps**. Add a model in **Settings → Models** to use
the assistant.

`OUSTAL_SECRET_KEY` is required: it encrypts the API keys, passwords and tokens Oustal keeps, and signs the sessions.
It is never written to the data volume, so **keep it with your backups**: without it, those secrets have to be entered
again (the rest of the data is not encrypted and stays). Oustal refuses to start without it, or with a different key
than the one it was set up with. You can also put the value straight in the compose file, or in your stack manager's
secret variables. Keep in mind that anyone who can run `docker inspect` on the host can read environment variables.

Everything else is set in Settings. The full list of variables is in the [developer README](README-dev.md#configuration).

### From source

```sh
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
export OUSTAL_SECRET_KEY=$(openssl rand -hex 32)     # keep it: the data folder needs the same key next time
OUSTAL_DATA=./data .venv/bin/uvicorn --factory oustal.main:factory --port 8080
.venv/bin/python -m pytest -q          # the tests
```

Or `docker compose up -d` in a clone of this repository, which builds the image (the key comes from `.env` as above).

## Learn more

- [docs/create-an-app.md](docs/create-an-app.md) — write your own app: the 5-minute path, with or without an AI assistant
- [docs/apps.md](docs/apps.md) — the full reference for writing, packaging and publishing an app
- [docs/integrations.md](docs/integrations.md) — optional web search, document reading and dictation for the chat
- [CHANGELOG.md](CHANGELOG.md) — what changed in each version

## Acknowledgements

Oustal was inspired by [Promptly](https://github.com/tristenlammi/Promptly). Promptly was too demanding in resources
for a small home server, so we kept its idea and its design and wrote everything again from scratch to keep things
simple: a single app in a single container.

## License

[MIT](LICENSE)
