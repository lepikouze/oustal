# Oustal apps

> New here? Start with [create-an-app.md](create-an-app.md); this page is the full reference. Writing your app
> with an AI assistant? Give it [AGENTS-app.md](AGENTS-app.md).

An Oustal app is a small Python package shipped as a versioned archive. The core downloads it from a package registry,
checks it, gives it its own SQLite database and loads it **in the running process** under `/apps/<id>`. Updating an
app restarts nothing and touches no other app; a one-click rollback brings back the previous code and data.

`apps/hello` is a complete example (manifest, three migrations, pages, Today card with tick boxes, "Needs you",
morning summary, reminders, recent opens, a palette command in French and English, AI actions, search, badge, tests).
`apps/tasks` (Tasks & reminders) is the first real app: sharing with other accounts, a page script, quick add with
repeats, reminders, and every Today hook. `apps/notes` (Notes) adds a light rich-text editor cleaned on the server,
autosave with a conflict check, labels from the core's tags and a call to another app's action ("Turn into tasks").
`apps/calendar` (Calendar) uses core API 1.4 (1.5 since its 1.1.0, 1.6 since 1.2.0, 1.7 since 1.3.0): a periodic job (two-way CalDAV /
Google sync, started at once after a change with `ctx.run_job`), sealed credentials, a public route (the subscribe link), libraries named in its manifest (icalendar,
dateutil, holidays), Tasks' public action `tasks__tasks_between` to show dated tasks, and the account page's
connected accounts. `apps/daily` (Daily, core API 1.8) is the news reader: three jobs (collection every 30 minutes,
summary windows every 5, retention), data shared by the household next to per-person data, `ctx.for_user` in its jobs,
`ctx.ai(background=True)`, `Day.headlines`, core tags on stories and an HTTP client with an honest User-Agent and
polite pacing (`apps/daily/daily/fetch.py`). `apps/meals` (Meals, core API 1.9) is the household's recipe box: data shared by
the household with each person's favourites and tags, an ingredient parser (`meals/ingredients.py`), a safe one-page
fetch that never reads the local network unless allowed (`meals/fetch.py`, checked at each redirect), photos
re-encoded with Pillow (`meals/images.py`), a public action the Calendar reads (`meals__meals_between`), Notes' public
action for "Envoyer vers Notes" (since Meals 1.1.0, Notes' `set_items` keeps one note up to date; since Meals 1.3.0 one
note for the household, shared through Notes' `share_note` by a job acting as its owner with `ctx.for_user`), undo records for
every change, palette triggers with "…", and since 1.1.0 a record of what each shopping item took from which planned
meal (`shopping_links`) so that adding the week again never counts it twice. Notes 1.2.0 keeps pictures in its own database (checked by their first bytes, metadata dropped,
served with access checks) and delivers "Remind me" through the `reminders` hook. `apps/domus` (Domus, core API 1.12) is the house
inventory: places shared between accounts, rooms drawn as polygons on an SVG plan (`static/plan.js`), papers kept as
files in `ctx.files_dir()` and served with access checks, pictures read by the local model (`ctx.ai(images=…)`) with
code checking every date and amount, upkeep in a chosen calendar through a job acting as its owner, and "Where is…?"
answered with a path.

## Folder of an app

```
apps/hello/
├─ oustal-app.toml        manifest (below)
├─ hello/                 the Python package, named like the app id
│  ├─ __init__.py         exposes APP = AppSpec(...)
│  └─ …                   any modules (relative imports work)
├─ templates/             Jinja templates, extending "app_shell.html"
├─ migrations/            0001_init.sql, 0002_mood.py, …
├─ locales/fr.json en.json
├─ static/                optional, served at /apps/<id>/static/<version>/…
├─ tests/                 pytest, with oustal_sdk.testing (not packaged)
├─ news.toml              what changed, for the people who use the app (required, see "User-facing news")
└─ CHANGELOG.md           what changed, for developers
```

**Rules.** An app imports `oustal_sdk` (and libraries the core image provides) and nothing else from Oustal. It never
imports another app. That is what makes apps updatable one by one.

**Libraries.** An archive holds only the app's own code: no vendored packages, no `pip install` at install time. The
core image provides FastAPI, Starlette, Jinja2, httpx, cryptography, joserfc, itsdangerous, packaging, and since core
API 1.4 icalendar, python-dateutil (`dateutil`) and holidays, since 1.9 Pillow (`PIL`) (`requirements.txt`). An app lists the import names it
needs beyond FastAPI / Jinja2 / httpx in its manifest (`libraries = ["icalendar", "dateutil"]`): the core checks they
can be imported **before** importing the app, and refuses the install (or marks the app "error" at start) with
"needs X, which this core image does not provide". An app that needs a new library therefore ships together with a core
release that adds it to `requirements.txt` (and to `THIRD_PARTY_NOTICES.md`, licence compatible with the project), and
raises its `core_api` minimum to that release's API version.

## Manifest

```toml
id = "hello"                       # 2–31 lowercase letters/digits/_, starting with a letter, not a reserved
                                   # name (store, api, static, admin…); also the package name
version = "1.2.0"                  # semver x.y.z; a published version is immutable
core_api = ">=1.1,<2"              # SDK versions this app works with (oustal_sdk.API_VERSION, now 1.12.0)
name = { fr = "Bonjour", en = "Hello" }
tagline = { fr = "App de démonstration", en = "Demo app" }
description = { fr = "…", en = "…" }
icon = "hand"                      # any Lucide icon name
color = "#4F8A8B"                  # colour of the app icon only (never of buttons)
entrypoint = "hello:APP"
provides = ["today", "assistant", "search", "badge"]   # informative
libraries = ["icalendar"]          # core API 1.4: import names the core image must provide (checked before import)
```

## The SDK (`oustal_sdk`)

`APP = AppSpec(...)` declares what the app provides; every field is optional:

| Field | What the core does with it |
|---|---|
| `router` | FastAPI `APIRouter`, mounted under `/apps/<id>` (sign-in and CSRF are checked before your code runs) |
| `tabs`, `primary_action`, `menu` | drawn in the app top bar by `app_shell.html` |
| `today(ctx) -> TodayCard \| [TodayCard]` | cards on Today (and `GET /api/today/cards`); see below |
| `today_sections=[TodaySection(...)]` | the cards the app can show, named in Customise even when empty |
| `day(ctx) -> Day` | the head of Today and the morning summary: summary bits, progress, agenda, glance tiles |
| `attention(ctx) -> [Attention]` | pills of the "Needs you" banner |
| `commands=[Command(...)]` | "Create" entries and plain-language commands of the Ctrl K palette |
| `recent(ctx, kind, id) -> RecentItem \| None` | re-checks an item reported with `ctx.record_open()` |
| `ai_actions=[AIAction(...)]` | tools `<id>__<name>` for the assistant (`GET /api/ai/tools`, `POST /api/ai/tools/<name>`); arguments are checked against the JSON schema |
| `search(ctx, query) -> [SearchResult]` | results in the Ctrl K search |
| `reminders(ctx, start, end) -> [Reminder]` | delivered once each (inbox + Telegram) by the core; the next one shows in the sidebar |
| `badge(ctx) -> int` | count next to the app in the sidebar when pinned |
| `to_text(ctx)`, `ai_brief` | what the assistant reads: the brief goes in its instructions, the text in Ask AI's context |
| `ai_context(ctx, path)` | the item on screen for Ask AI (core API 1.5, below) |
| `ai_prompts(ctx, path) -> [Prompt]` | the suggestions of the Ask AI panel for the page shown (core API 1.10, below) |
| `jobs=[Job(name, run, every)]` | periodic background work run by the core scheduler (core API 1.4, below) |
| `public_router` | FastAPI `APIRouter` served **without sign-in or CSRF** under `/apps/<id>/public/` (core API 1.4) |
| `account(ctx) -> [AccountEntry]` | the person's connected services, on their account page under "Connected accounts" (core API 1.6) |

Every call gets an `AppContext`:

- `ctx.user` (`id`, `username`, `name`, `lang`, `role`), `ctx.lang`, `ctx.now()` (user's time zone);
- `ctx.db` — connection to **this app's** database only (`with ctx.db:` commits); keep an `owner_id` column for per-user rows;
- `ctx.t(key, **kw)` — app texts, falling back to core texts;
- `ctx.render(template, **vars)` — the app template inside the shell (`csrf`, `t`, `icon()`, `app`, `app_base` are available);
- `ctx.url(path)`, `ctx.notify(title, body, link)`, `ctx.get_state/set_state(key, value, shared=False)`;
- `ctx.record_open(kind, id, title, link, detail="")` — the user opened an item: it shows in "Pick up where you left
  off" on Today (newest first, 50 kept per person, an open repeated within 30 s counts once);
- `ctx.people(include_self=False)` — the other active accounts (`Person(id, username, name, initials)`), what sharing
  offers (decision 12). Keep user ids in your tables and check access yourself in every route and hook (pages, API,
  search, Today, recents, commands, reminders): the core only knows who is signed in.

In routes, get it with `ctx: AppContext = Depends(context)`. Forms must post a `_csrf` field (`{{ csrf }}` in
templates) or send the `X-CSRF-Token` header.

## Today, the palette and the morning summary (core API 1.1)

Every hook is optional and called in isolation: an app that raises loses its card or its pills, never the page.
Links are app paths (`/g/3` becomes `/apps/<id>/g/3`).

**Cards.** `today(ctx)` returns a `TodayCard` (or a list). Declare the cards in `today_sections` so that Customise can
list them: `TodaySection(key, label, order)`; the card says which one it fills with `TodayCard(key=...)` (the first
section by default). Without `today_sections` the app has one card named after it. `order` places the card in the
default grid order, following the reference app: Schedule 10, Medication 60, Tasks 70, Notes 80, Habits 100,
Coming up 140, Budget 160, People 210, Photos 280 (Suggested apps, a core card, is last). A `CardLine` may carry
`check="/api/done/3"`: Today draws a round tick box that POSTs there (CSRF header included) and refreshes; answer
`{"message": "Done: …"}` to show a toast. `level="danger"` paints the detail red (overdue), `done=True` strikes it.

**The day.** `day(ctx)` returns a `Day`: `summary` (short phrases joined with " · ", e.g. "2 tasks due"), `done` /
`total` (the progress ring adds every app's), `agenda` (`AgendaItem(title, at, end, link, done, due)`, `at=None` for
all day: "Next at 14:30: …", "Due now: …"), `highlights` (titles listed in the morning summary when nothing is
timed) and `tiles` (`GlanceTile(label, value, sub, link, pct, over)` for "At a glance"). The morning summary
(decision 3) is built from the same `Day`: title = summary bits, body = first timed item, else first all-day item,
else the highlights. A day where no app has a summary bit sends nothing.

**Needs you.** `attention(ctx)` returns `Attention(title, detail, level, link, icon, card, priority, key)`. Levels
`danger` > `warn` > `info`, then `priority` (10 due now, 20 overdue, 30 due today, 50 anything else); 8 pills at most.
`card` names the section the pill is about: Today scrolls to it when it is on the page. The core adds its own rule:
reminders (`reminders` hook) due in the last hour.

**Recent opens.** Call `ctx.record_open("note", "42", title, "/n/42")` when the user opens something. Before each
display the core calls `recent(ctx, kind, id)`: return the current `RecentItem(title, link, detail, icon)`, or None
when the item is gone or the user may no longer read it (the entry is then deleted). Without a `recent` hook the
snapshot is shown as recorded. Entries of an app the person removed from their page are hidden.

**Commands.** A `Command` is both a "Create" entry of the palette and a plain-language command:

```python
Command(name="new_task", label="tasks.cmd.new", hint="tasks.cmd.hint", icon="list-checks",
        triggers={"fr": ["tâche", "nouvelle tâche", "ajoute une tâche"], "en": ["task", "new task", "add task"]},
        words={"fr": "todo rappel", "en": "todo reminder"},
        guess=lambda ctx, text: parse(text, ctx.now().date()).found,     # free text with a date: suggested only
        preview=lambda ctx, text: ("Add task \"…\"", "Due tomorrow"),     # title, detail
        run=lambda ctx, text: CommandResult("Added: …", "/t/12"))
```

"tâche acheter du pain demain" and "task buy bread tomorrow" both run it with the text after the trigger (the
longest trigger wins; case and accents do not matter; both languages are always understood). A command said with a
trigger is **preselected** (Enter does it); a `guess` is only **suggested**. From the Create list, `needs_text=True`
puts the first trigger in the box, `needs_text=False` runs it (or opens `link` when there is no `run`). An entry only
exists while the app is installed and on the person's page. `oustal_sdk.when.parse(text, today)` reads dates and
times in French and English ("demain 15h", "lundi", "tomorrow at 3pm", "le 12 mars", "dans 3 jours") and returns
the remaining words.

## Core API 1.2 (lot 2)

Additive, 1.0 and 1.1 apps keep working.

- `ctx.people()` and `Person` (above).
- `oustal_sdk.when.parse(text, today, week_start=0, repeats=False)` reads more: parts of the day ("demain matin",
  "ce soir 8h", "tomorrow morning", "this evening at 8", "tonight"), "semaine prochaine" / "next week" (first day of the
  week given by `week_start`), "mois prochain" / "next month", "ce week-end", "dans 3 mois", "le 15" / "on the 15th",
  "en mars" / "in March", "at 5" (1–7 mean the afternoon). With `repeats=True` it also returns `When.repeat`, a
  `Repeat(freq, interval, weekdays, month_day, from_completion)`: "tous les mardis", "toutes les 2 semaines", "un lundi
  sur deux", "en semaine", "le 1er de chaque mois", "tous les 12 mars", "every Mon and Thu", "every other week",
  "every month on the 1st", "daily", "fortnightly", "… après l'avoir fait" / "… after done". The recurrence maths stay
  in the app (see `apps/tasks/tasks/recur.py`).
- The page script API: an app's own script (served from `static/`, loaded with a `<script src>` in its template: no
  inline script) can use `window.oustal.toast(message, {error, link, linkLabel, action: {label, run}})` (a toast with
  an Undo button, for instance), `window.oustal.sendJSON(method, url, data)` and `window.oustal.csrf`.

**Periodic work.** Reminders need no job of their own: the core calls every app's `reminders(ctx, start, end)` hook
for each person every minute (window of the last 6 hours, so a restart or a short downtime catches up) and sends each
`Reminder.key` once (`reminders_sent`). Make the key stable for one occurrence (`task 12, due 2026-12-01 09:00,
10 min before`): a changed time or the next occurrence of a repeat is a new key; a done task simply stops returning it.

## Core API 1.3 (lot 3)

Additive, 1.0–1.2 apps keep working.

- **Tags common to every app, personal to each account** (decision 13). The core keeps each person's tags (name, one
  of the ten colours of `oustal_sdk.TAG_COLORS`); an app keeps which of its items carry which tag ids in its own
  database, so a rename or a new colour shows in every app at once. `ctx.tags()` lists the person's tags
  (`Tag(id, name, color, tone)`, sorted by name), `ctx.tag_create(name, color="")` returns the tag of that name
  (case-insensitive, created when missing, a leading `#` dropped, 40 characters at most), `ctx.tag_update(id, name=…,
  color=…)` renames or recolours (KeyError for someone else's tag, ValueError for a taken name), `ctx.tag_delete(id)`
  deletes (apps ignore ids that no longer exist). Draw a tag with the core class `o-tagc-<tone>`, which sets `--tag`
  (`.o-tagdot` is a dot of that colour): no inline style.
- **Another app's public actions.** An app never imports another one; it may call what the other app offers the
  assistant: `ctx.actions()` lists the `<app>__<action>` names this person can call (apps on their page),
  `ctx.call_action("tasks__add_tasks", tasks=[…])` runs one as the current person, with the same checks as the
  assistant (KeyError when the app is not on their page, ValueError when the arguments do not match the schema).
  Notes uses it for "Turn into tasks" and only shows the entry when `"tasks__add_tasks" in ctx.actions()`.

## Core API 1.4 (lot 4)

Additive, 1.0–1.3 apps keep working.

- **Periodic jobs.** `AppSpec(jobs=[Job("sync", run, every=15)])`: the core's scheduler (the background loop of the web
  process, every minute) starts `run(ctx)` every `every` minutes in its worker pool, so a long job never delays reminders
  or the morning summary. The context has **no user** (`ctx.user is None`): the job walks its own rows and notifies with
  `ctx.notify(title, body, link, user_id=…)`. A job is never started while its previous run is still going; an exception
  is logged and kept as the job's last error (`core.host.job_state`), the next run happens as planned. The first run
  comes about a minute after start; keep what must survive a restart (last sync time…) in the app's database. Reminders
  stay on the `reminders` hook (delivered once each), jobs are for work such as synchronisation. Since 1.7,
  `ctx.run_job(name)` also starts a job at once (see below).
- **Sealed secrets.** `ctx.seal(text)` encrypts with the core's key (`OUSTAL_SECRET_KEY` / `data/secrets/key`), a key
  derived **per app**: another app cannot unseal it. `ctx.unseal(value)` gives the text back, or "" when the core's key
  changed (ask the person again). Store the sealed value in the app's database; never send it back to a page.
  Admin-level settings of an app go in `ctx.set_state(key, value, shared=True)` with their secrets sealed, edited on an
  app page that checks `ctx.user.is_admin` (the Calendar's Google client id / secret).
- **`ctx.public_url(path)`**: the absolute address of an app page, from the public URL set in Settings (or the request):
  OAuth redirect addresses, links read outside Oustal.
- **Routes without sign-in.** `AppSpec(public_router=APIRouter())` is served under `/apps/<id>/public/…` with no session
  and no CSRF check; its context has no user. Only for addresses used outside a browser session (a calendar subscription
  read by a phone): put a long random token in the path and check it.
- **`libraries`** in the manifest (above).

## Core API 1.5 (lot 5)

Additive, 1.0–1.4 apps keep working. The assistant arrives: the chat page, "Ask AI" in every header, AI tasks and
Hermes (through Oustal's MCP server) all use the apps' `ai_actions`, run **as the person** with the same schema check as
`ctx.call_action`. An app keeps checking access in its actions: the tool layer is only as safe as they are.

- **`ctx.ai(prompt, system="", max_tokens=400, timeout=90) -> str`**: a short answer of the local model (the person's
  default local model, else the server's), waiting its turn in the core's **single inference queue** (one request at
  a time on the model server, shared with the chat, Ask AI and AI tasks). Raises `oustal_sdk.AIError` when no model
  server is set up, the queue does not free up within `timeout`, or the server fails; show your own message then.
  `ctx.ai_available()` says whether a model server is set up (hide the entry otherwise). The model's "thinking" is
  turned off for these short answers. Notes uses it for "Suggest a title".
- **`AIAction.destructive=True`**: the chat asks the person ("Yes, do it" / "No") before running it. The core also
  asks for actions whose name starts with `delete`/`remove`/`clear`, and for bulk changes (a list argument of more than
  5 items, `overdue`/`all` set to true). A refusal is told to the model; nothing runs. MCP lists the hint
  `destructiveHint` so that Hermes's own approval rules can ask too.
- **`AIAction.undo(ctx, args, result)`**: takes back one call (decision 4). When every change an answer made has an
  `undo`, the answer offers "Undo these changes"; the core calls them newest first with the arguments and the result of
  each call (keep in the result what you need: created ids, your own undo tokens).
- **`AppSpec.ai_context(ctx, path) -> str`**: Ask AI opened on a page of your app sends the app path shown
  (`/n/42`, `/?task=7`, `/e/3`); return a short text about that item (or ""), checked with the person's rights like
  any route. The core adds your `ai_brief` and `to_text` (4000 characters).
- **Page script API**: `window.oustal.askAI(text)` opens the Ask AI panel and sends `text` (since core API 1.10, prefer a
  prompt of `ai_prompts`: Tasks' "Plan my day" became one).
  A `data-askai` attribute on any button opens the panel too (Notes puts one in the note's ⋯ menu, since an open note
  is a modal dialog: the panel then opens inside it).

## Core API 1.6 (lot 5.1)

Additive, 1.0–1.5 apps keep working.

- **`AppSpec.account(ctx) -> [AccountEntry]`**: the services the person connected in the app, listed on their account
  page under "Connected accounts" with the app's name. `AccountEntry(title, kind="", status="ok"|"error"|"warn",
  detail="", last_sync=None, link="/", icon="link")`: `link` is an app path (where the account is managed), `last_sync` a
  timestamp shown as "synced 5 min ago", `detail` the error or what is synced. Only apps on the person's page are asked;
  one that raises loses its entries, never the page. The Calendar lists its Google, iCloud and CalDAV accounts and ICS
  subscriptions this way.
- **Models**: `ctx.ai()` answers with the model the administrator chose for "titles and small jobs" (Settings → Models
  → Defaults), else the person's default, else the first model offered, whichever provider it comes from (a local one
  waits in the inference queue of its address, a cloud one does not). `ctx.ai_available()` says whether a model is
  offered at all.
- **Share roles** (a convention, not an API): Tasks and Notes keep, per member, `"read"` (no change of any kind, no edit
  control shown, enforced in every route, AI action, palette command and undo) or `"write"` (the default). Offer the
  choice next to the person, with the core texts `share.role.read` / `share.role.write` ("Lecture" / "Lecture et
  écriture"); the Calendar's levels read the same ("Free/busy only", "Read", "Read and write").
- The body of a request to an app is limited to 20 MB by the core (413 above); 32 MB since core API 1.12.


## Core API 1.7 (0.5.2)

Additive, 1.0–1.6 apps keep working.

- **`ctx.run_job(name) -> bool`** starts one of the app's jobs now, in the core's worker pool, and returns at once (a
  request is never held up; inline when the core runs its background work synchronously, as in tests). Runs never
  overlap: asked while the job is running, it runs once more right after, however many times it was asked meanwhile,
  so a change made during a run is not missed. The job gets its usual context without a user and does not know why
  it runs: it looks at its own rows. False when the app has no job of that name; the regular schedule is unchanged.
  The Calendar uses it to send a change made in a synced calendar straight away: its job syncs every account with
  changes made since its last attempt, and pulls Google every 5 minutes, CalDAV / iCloud every 10 (the job itself
  runs every minute and only syncs what is due).

## Core API 1.8 (0.5.3)

Additive, 1.0–1.7 apps keep working.

- **`ctx.for_user(user_id) -> AppContext | None`**: in a context without a user (a job), the context of one active
  account: its language (`ctx.t`, `ctx.lang`), its time zone (`ctx.now()`), its tags, its per-user state, and its model
  and token usage for `ctx.ai`. None when there is no such active account. A context that has a user (a request) gets
  ValueError: a request never acts as someone else. The context is closed with the one that made it (or use it in a
  `with` block). Daily uses it to make each person's digest at their own times, in their language, and to send their
  "urgent" notifications.
- **`ctx.ai(..., background=True)`**: for work nobody is waiting for (summaries made by a job). The request takes the
  lowest priority of the single inference queue: it is served after every interactive request (chat, Ask AI, an app
  feature someone waits for) and after AI tasks.
- **`Day.headlines`**: news titles. The morning summary lists the first three on a line of their own ("À la une : …"),
  after the day's first item, never mixed with the highlights (which stay for task titles and the like).

## Core API 1.9 (0.5.4)

Additive, 1.0–1.8 apps keep working.

- **Pillow** in the core image (`libraries = ["PIL"]`): open a picture within a pixel budget, turn it upright and
  re-encode it (Meals keeps recipe photos as fresh JPEGs without metadata: `apps/meals/meals/images.py`).
- **"…" in a palette trigger** stands for the text in the middle: `"ajoute … aux courses"` runs the command with
  "du lait" for "ajoute du lait aux courses", `"add … to shopping list"` likewise. The text must start with the words
  before "…" and end with the words after it; both parts count for "the longest trigger wins", and an empty middle
  does not match. Plain triggers are unchanged.

## Core API 1.10 (0.5.6)

Additive, 1.0–1.9 apps keep working (they get the core's generic prompts).

- **`AppSpec.ai_prompts(ctx, path) -> [Prompt]`**: the suggestions of the Ask AI panel on a page of the app. `path` is
  the app path shown, with its query (`/plan?w=2026-11-30`, `/r/12`, `/?task=7`), so the prompts can follow the page,
  the tab and the item on screen. The panel shows the first 6. Return [] (or leave the hook out) for the core's generic
  ones. Offer only what your actions and data can do: the prompt is a promise.
- **`Prompt(label, text="", fill=False)`**: `label` is shown; `text` is sent (the label when empty), so a short label
  can carry a precise request; `fill=True` puts `text` in the message box instead of sending it, for a request the
  person completes ("Trouve une recette avec "; a trailing space is kept).
- **`oustal_sdk.prompts(ctx, key, **kw) -> [Prompt]`** reads them from the app's own locales, where `key` holds a list
  of strings (shown and sent) or objects `{"label": …, "send": …}` / `{"label": …, "fill": …}`; `{name}` placeholders
  are filled from `kw`. Keep French and English lists of the same length and kinds.

```python
# apps/meals/meals/prompts.py
def ai_prompts(ctx, path):
    where = "plan" if path.startswith("/plan") else "shopping" if path.startswith("/shopping") else "recipes"
    return prompts(ctx, f"meals.ask.{where}")
```

```json
"meals.ask.plan": [
  {"label": "Propose le menu de la semaine", "send": "Propose le menu de la semaine affichée : remplis les repas encore vides…"},
  "Qu'est-ce qu'on mange ce soir ?",
  {"label": "Mets au menu…", "fill": "Mets au menu de "}
]
```

- **The panel follows the page.** Left open, it opens again on the next page of the tab, on that page's own place
  (the app's thread, or the core page's), prompts and context. A page script that changes the address without a reload
  (`history.pushState` / `replaceState`, as Notes does for an open note and Daily for a story) gets the new page's
  prompts: the panel asks `GET /api/ask/prompts?scope=app:<id>&path=<address>`. Your `ai_context` gets the same path
  when a question is sent.
- AI-only buttons belong in the panel: rather than a page button that asks the model something about the page ("Plan
  my day"), make it a prompt. Keep in the page what acts on one item from its own menu (Notes' "Suggest a title").
- The core pages (Aujourd'hui, Tâches IA, Apps, Obtenir des apps, Réglages, Notifications) have their own prompts in
  the core locales (`ask.prompts.<page>`; an entry with `"needs": "<app id>"` shows only to someone who has that app)
  and tell the assistant what they show (the AI tasks, the apps and their news, the settings tab, the notifications).

## Core API 1.11 (0.5.7): lay the page out from the room it has

Additive for the Python side (no SDK change); a CSS contract apps may rely on from this version.

The sidebar (288 px, or its 56 px rail) and the Ask AI panel (380 px, 420 px from 1440 px) share the window with the
page, so the window's width says little about the page's. The core now guarantees and exposes the page's room:

- **The panel keeps the page at least 720 px wide.** From 1400 px it sits beside the page; from 1160 to 1399 px the
  open sidebar folds to its rail while the panel is open (and unfolds when it closes, unless the person folded or
  unfolded it themselves); below 1160 px the panel is a drawer over the page with a scrim (Escape, the scrim and ✕
  close it), as on a phone. A dialog opened while the panel is open takes the panel along, usable, and gives it back.
- **The page area is a size container named `main`.** Switch a layout on the page's width with `@container main
  (max-width: …)` rather than `@media (max-width: …)` on the window. Keep `@media` for phones (767 px and below: the
  sidebar is a drawer there, so the page is the window), for pointer types and for print.
- **`var(--page-left)` / `var(--page-right)`** (on `.o-shell`) are what the sidebar and a panel beside the page take
  on each side: a fixed layer of the app (a sheet over the list, a drawer of filters) keeps to the page with them
  instead of covering the panel or the rail.
- **Give text columns a minimum width** (Daily's list keeps 340 px, its reader shrinks to 48 % of the page) and let
  the layout change before a column gets narrower than that: no column of text should ever wrap one word per line.

```css
/* apps/daily/static/daily.css */
@container main (max-width: 1039px) { .dl-nav { display: none; } .dl-narrow-only { display: inline-flex; } }
@container main (max-width: 779px) {
  .dl-reader { position: fixed; inset: 0; z-index: 60; display: none; }         /* a sheet over the list */
}
@media (min-width: 700px) {
  @container main (max-width: 779px) { .dl-reader { left: auto; right: var(--page-right, 0px); width: min(560px, 92vw); } }
}
```

The first-party apps' thresholds (page width): Daily 1040 (topics in a menu) and 780 (reader as a sheet); Meals 960
(recipes as a strip above the week), 1320 (the week four days then three: a day keeps 140 px), 760 (the week by rows), 680 (recipe in one column); Calendar 980 (short buttons)
and 860 (calendars column behind a button); Notes 800 (narrower rail); Today's cards 600 (2 columns) and 960 (3).
An app that uses them sets `core_api = ">=1.11,<2"`: on an older core the container does not exist and the narrow
layouts would never apply.

## Core API 1.12 (0.5.9): files on disk, pictures for the AI

Additive, 1.0–1.11 apps keep working. Domus (the house inventory: invoices, manuals, plans) is the first app to use it.

- **`ctx.files_dir() -> pathlib.Path`**: the app's own folder for files kept on disk, `/data/app-data/<id>/files/`,
  created when first asked (also in a job's context). It lives in the data volume, so it is backed up with the rest,
  and it stays when the app is uninstalled, like the database. A **rollback puts the database back but not this
  folder**: write each file once under a new random name (never overwrite one), keep that name in the database with the
  original name and type, and delete a file no row refers to only after a delay (an undo or a rollback may bring the row
  back; Domus waits 2 days, in a job). Serve files from a route that checks access, with `X-Content-Type-Options:
  nosniff` and a `Content-Security-Policy` that runs nothing (`default-src 'none'`, plus `sandbox` for pictures; not for
  PDFs, which Chrome's built-in viewer cannot show in a sandboxed page); never from `static/`.
- **`ctx.ai(prompt, ..., images=[jpeg_or_png_bytes])`**: pictures given to the model with the prompt (4 at most, 8 MB
  each, recognised by their first bytes; ValueError otherwise). The core sends them as OpenAI `image_url` data URLs
  (llama.cpp / llama-swap with a vision projector, e.g. Gemma 4), Anthropic `image` blocks or Gemini `inline_data`. Reduce
  them first (Pillow, about 1600 px on the long side: `apps/domus/domus/files.py`). A model that does not read images
  fails (AIError) or answers without them, so check what comes back, and let code check what matters (dates, amounts).
- **Request bodies up to 32 MB** (was 20 MB): a 25 MB file fits in a form with its fields.

## User-facing news (0.5.5)

Two histories, two readers. `CHANGELOG.md` is technical and for developers (action names, migrations, core API).
`news.toml` is for the two people who use Oustal: what they will notice, in plain French and English, without code
names. The core shows it in three places: the store, before an update ("Ce qui change de la 1.0.0 à la 1.1.0": every
release between the installed version and the newest one); "Nouveautés" in the app's ⋯ menu (the installed version's
whole history), with a "Nouveau" dot on the app's sidebar icon after an update until each person opens it; and, for an
app not installed, its three latest releases.

```toml
# apps/meals/news.toml — newest first (the order in the file does not matter, versions are sorted)
[[release]]
version = "1.1.0"
date = "2026-12-01"
fr = ["Quand vous changez les portions, ce qui se compte est arrondi au-dessus : « 2 gousses d'ail » plutôt que « 1 ⅓ gousse »."]
en = ["When you change the servings, things you count are rounded up: “2 garlic cloves” rather than “1 ⅓ clove”."]
```

- One `[[release]]` per published version: `version` (x.y.z, once), `date` (YYYY-MM-DD), `fr` and `en`, each a list
  of 1 to 12 short items (400 characters at most). Write what the person sees and can do ("Vous pouvez chercher vos
  tâches par étiquette, aussi en demandant à l'IA."), not how ("`find_tasks` takes `tag`"). A fix says what was wrong
  ("Correction : …"). Name other apps by the name people see (Meals, Notes, Calendrier).
- `tools/oustal_apps.py check` (run by the apps workflow before tests and publishing, and by the core tests for every
  app in `apps/`) **fails** when `news.toml` is missing, invalid, or has no entry for the manifest's version: bumping
  `version` without writing the news stops the release.
- Packaging copies the file into the archive and puts the parsed releases (40 at most) in the `oustal-app.json`
  published next to it, under `"news"`. The store already reads that file for its catalogue, so the news cost no extra
  request (Forgejo registry, local folder or the archives in the image alike; a GitHub registry has them in its
  `apps.json`); older cores ignore the key.
- An app installed from an archive made before it had a `news.toml` shows the news published with that same version
  (the archive in the image, else the registry), so a rewrite of the history reaches people without a new version.
- The core keeps its own news in `oustal/news.toml`, shown in "À propos" (account menu) with Oustal's version and the
  core API version; a test checks it has an entry for the running version.

## Database and migrations

Each app has `/data/app-data/<id>.sqlite`. Scripts in `migrations/` are numbered without gaps; the number is the
schema version reached (`PRAGMA user_version`). `.sql` files run statement by statement, `.py` files define
`migrate(conn)`; each script runs in a transaction. Before migrating an existing database the core copies it to
`/data/backups/apps/`; if a script fails, the copy is put back and the running version stays.

Never edit a published migration: add a new one.

## Packaging and publishing

```sh
python tools/oustal_apps.py check apps/hello                     # manifest, migrations, locales, news.toml for this version
python tools/oustal_apps.py package apps/hello -o dist/          # hello-1.2.0.tar.gz + .sha256 + oustal-app.json (with "news")
python tools/oustal_apps.py publish apps/hello --registry-dir /path/to/registry
REGISTRY_USER=… REGISTRY_TOKEN=… python tools/oustal_apps.py publish apps/hello --forgejo https://git.example.org/lepikouze
python tools/oustal_apps.py github-registry apps/tasks apps/notes --repo lepikouze/oustal --tag v0.6.0 \
    -o dist/github --previous apps.json                           # the assets of a GitHub registry release
```

Archives are reproducible (sorted entries, fixed times). On Forgejo they go to the generic package registry:
`/api/packages/<owner>/generic/oustal-<id>/<version>/<file>`. The CI workflow `.forgejo/workflows/apps.yml` runs on
pushes to `main`: it finds the apps whose folder changed
(`tools/oustal_apps.py changed --base <before>`), checks them (a version without news fails here), runs their tests
and publishes them; a version already in the registry is skipped, so bump the version (and write its news) to ship.
It authenticates with the user-level secrets `REGISTRY_USER` /
`REGISTRY_TOKEN` (the ones `ci.yml` uses to push the image, with package write); an `OUSTAL_PACKAGES_TOKEN` secret, when set,
is used instead (not `FORGEJO_TOKEN`: in Forgejo Actions that is the automatic job token, which cannot write packages).

### Publishing to a GitHub registry

A GitHub repository is a registry through its releases. The store reads one file, `apps.json`, attached to the
**latest release** (`https://github.com/<owner>/<repo>/releases/latest/download/apps.json`: plain HTTPS, no token and
no API call for a public repository). The index is cumulative: it lists every published version of every app, with the
URL of its archive (an asset of whichever release holds it), its SHA-256 and its manifest (with its news):

```json
{"format": 1, "repo": "lepikouze/oustal", "tag": "v0.6.0",
 "apps": {"tasks": {"versions": {"1.5.0": {
     "url": "https://github.com/lepikouze/oustal/releases/download/v0.6.0/tasks-1.5.0.tar.gz",
     "sha256": "…", "manifest": {"id": "tasks", "version": "1.5.0", "news": […], …}}}}}}
```

To publish, build the release's files, then attach every file of the folder to the new release by hand (or with your
own script); the tool calls no service:

```sh
curl -LO https://github.com/lepikouze/oustal/releases/latest/download/apps.json      # the index so far (skip the first time)
python tools/oustal_apps.py github-registry apps/tasks apps/notes apps/calendar apps/daily apps/meals apps/trips apps/domus \
    --repo lepikouze/oustal --tag v0.6.0 -o dist/github --previous apps.json
```

`dist/github` then holds the new archives (`<id>-<version>.tar.gz` and `.sha256`) and the new `apps.json`. A version
already in the previous index is kept as it is (its archive stays on its release); the same version with a different
archive is refused: bump the version. The archive URLs must point at the repository's own releases. A private
repository works with a read token (Settings → Apps), read through the GitHub API. A folder holding these files
(`apps.json` and the archives) is also a registry: add it as a local folder to test a release before publishing it.

## Store life cycle

**Registries.** The store reads the **official registry** (the GitHub releases of `lepikouze/oustal`), always present:
it cannot be removed, and when it cannot be reached it is shown as unavailable while everything else keeps working.
Settings → Apps → Registries adds others: a **Forgejo/Gitea** generic package registry (one address, the package owner
last: `https://git.example.org/lepikouze`), another **GitHub repository** (`owner/repo`), or a **local folder**, each
with an optional read token (sealed with the master key) and **Test** / **Remove** buttons. Adding one shows a warning,
to confirm with a checkbox: the apps of a registry run inside Oustal with access to their data, so add only a registry
whose author you trust. `OUSTAL_STORE_URL` (+ `OUSTAL_STORE_TOKEN`) and `OUSTAL_STORE_DIR` still add a registry for
automated installs; it is read-only while the variable is set.

**Provenance.** Each installed app remains tied to the registry it came from, shown on its card. Updates are looked for
there only (plus the archives shipped in the image; the image and the official registry count as one first-party
source). An app with the same id in another registry is shown as "same id, other source": it never replaces the
installed one, and installing it means uninstalling the other first (its data is kept and picked up). Removing a
registry leaves its apps installed, without updates.

In **Get apps**, an administrator can:

- **Install / Update**: download → SHA-256 check → safe extraction (no links, no absolute or `..` paths, size limits) →
  manifest and `core_api` check → smoke test (isolated import) → database backup → migrations → hot switch. The
  previous version stays on disk for rollback; older ones are pruned.
- **Roll back** (one step): previous code, and the database copy taken before the update. What was entered since the
  update is lost; a copy of the newer data is kept in the backups folder.
- **Uninstall**: the app leaves routing, menus, Today and the assistant; its code goes, **its database stays**.
  Installing it again picks the data up (and migrates it if needed). An older version cannot be installed over data
  written by a newer one.

Each person then chooses the installed apps on their Apps page (add / remove, order, pin to the sidebar); removing
an app from one's page never touches data.

**Apps shipped in the image.** The core image carries the archives of Tasks, Notes, Calendar, Daily and Meals (`OUSTAL_BUNDLED_DIR`):
a fresh install installs them at start, and the store adds them to the app's own source (a bundled version newer than the
installed one is offered as an update, never applied on its own). See README-dev.md.

If an app fails to import at start it is marked "error" and the rest of Oustal starts. Restarting the process (same
image) reloads every app from `/data` — the fallback if a hot switch ever misbehaves.

## Testing an app

```python
from oustal_sdk.testing import AppHarness

def test_home(tmp_path):
    h = AppHarness("apps/hello", tmp_path)        # a throw-away core with only this app, signed in
    assert h.client.get("/apps/hello/").status_code == 200
    with h.context() as ctx:                     # the AppContext of the test user
        assert h.core.host.loaded["hello"].spec.badge(ctx) is None
        assert ctx.db.execute("SELECT COUNT(*) FROM greetings").fetchone()[0] == 0
```

The harness installs the folder through the same checks as an archive, so a green test means the app would install.
