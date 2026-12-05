# Changelog

## 0.6.2 — 2026-12-05

Bug fixes of 0.6.1, reported in use.

- **Dictation sent as WAV**: the page decodes the recording and sends 16 kHz mono 16-bit WAV (`toWav` in
  `assistant.js`; the recording as it is when the browser cannot decode it), so whisper.cpp's server works without
  ffmpeg and two minutes stay under 4 MB. `docs/integrations.md`: whisper.cpp behind llama-swap.
- **Calendar 1.5.2**: events of an unticked label no longer appear in Today's "Needs you" (an appointment within
  half an hour, a stay starting); found by a test that only failed in the half hour before 23:00.
- **Settings → Assistant lost what was typed**: a service's switch submitted its own little form, which reloaded the
  page, so an address typed (not saved) in another card was gone. The switches no longer reload: `integrations.js`
  (new, `admin/assistant.html`) saves the switch with `fetch` (`POST /admin/assistant/<name>` answers JSON when sent
  with `X-Requested-With: fetch`; without the header: the redirect, as before) and draws only that card again from
  the server; what was typed in a card switched off then on again comes back. `.o-contents` (a wrapper with
  `display: contents`).
- **Whisper model chooser**: `POST /admin/assistant/whisper/models` (administrator, CSRF header; JSON `{url, api_key?,
  model?}`; the saved key when none is typed) reads the server's `GET /v1/models` (`integrations.whisper_models`,
  10 s, the address as typed, `/v1` accepted) and answers `{models, selected, filtered}` or `{error}`. Entries with a
  task hint (speaches: `"task": "automatic-speech-recognition"`) are filtered to speech recognition; without hints
  (llama-swap lists its language models too) all are listed, the "whisper" ones first, the current model or the first
  "whisper" one selected. The page fills a select once the address is typed (and on load, so after a Test), with
  "Other (type the name)…" and the free field when the list cannot be read.
- **Dictation warm-up**: pressing the microphone (chat and Ask AI) fires `POST /api/transcribe/warmup` (CSRF header,
  Whisper on, else 404) without waiting for it; the server sends a 0.5 s silent 16 kHz WAV to
  `/v1/audio/transcriptions` in a background thread (`integrations.warm_up`, at most once per 60 s per server and
  model, 90 s timeout, errors ignored), so that the model loads while the person speaks. 202 when started, 200 when
  skipped. The page sends it at most once a minute too.
- **Sidebar button dead after expanding Ask AI**: at 1160–1399 px, `early.js` draws the rail from the first paint
  (`askai-fold` on `<html>`) when the panel was open on the previous page; `assistant.js` handed it to the shell only
  when it opened the panel again. Expanding the panel ("Open as a chat") leads to the chat page, which has no Ask AI
  button: the panel stays closed there and `askai-fold` stayed, forcing the rail whatever the sidebar button did,
  until a resize ran the panel's media-query listener. `assistant.js` now removes `askai-fold` (and `askai-open`)
  whenever it does not reopen the panel, and on pages without the panel.
- **PDF attachments read badly** (`oustal/pdftext.py`, `oustal/ai/files.py`):
  - two-byte fonts (Type0) written as literal strings — the way fpdf-style generators write a whole invoice — were
    misjudged: the "structured vs flat" safety net compared lengths, and the flat 1.0 read counts two bytes per letter,
    so its WinAnsi garbage won whenever the body was more than twice the text in simple fonts; the model got symbols
    and the legal notices only. The comparison now counts letters and digits;
  - stream filters: ASCII85, ASCIIHex, LZW, RunLength and chains of them (ReportLab writes `[/ASCII85Decode
    /FlateDecode]`: nothing was read), PNG and TIFF predictors (`/DecodeParms` made a stream unreadable);
  - layout: the reader follows the graphics state (`q`/`Q`/`cm`, text and line matrices, `Tc`/`Tw`/`Tz`/`TL`, the
    forms' `/Matrix`) and the fonts' widths (`/Widths`, `/W`, Helvetica's for the standard fonts), places each piece
    of text, then rebuilds each page's lines top to bottom and left to right: a table keeps its rows (cells joined by a
    tab) even when drawn column by column, words cut for kerning with `x 0 Td` (browsers' "print to PDF") are whole
    again ("FACTURE", not "F ACTURE"), text in several directions is grouped by direction;
  - an escaped character in a literal string (`\'`) stood for nothing: it stands for itself.
  - with docling-serve on, a PDF is read by both: docling's Markdown is kept unless it has clearly less text (below
    60 % of the letters, image placeholders aside) than the core's reader, which is used then, and when docling fails
    (its error is said only when the PDF has no text of its own, a scan). The note on a cut document says that only
    its beginning is given.
  - Domus keeps its own copy of the 0.6.1 reader (apps stay independent of the core's code).
- Tests: `tests/test_062.py` (invoices built byte by byte as a browser, fpdf and ReportLab write them; filters;
  kerning; docling checked against the reader; the warm-up; the model list), `tests/fake_services.py` learns
  `models_style` (speaches, llama-swap, none, empty), `docling_text`, `docling_fail` and counts warm-ups; browser
  journey `e2e/test_lot14_062_journey.py` (the typed address kept, the chooser, the warm-up not delaying the
  recording, the sidebar at 1280 × 1000 and 1440 × 900, an invoice in the chat). `e2e/test_lot13_061_journey.py`
  switches without a reload.

## 0.6.1 — 2026-12-05

- **Settings → Assistant** (new tab, `oustal/integrations.py`, `admin/assistant.html`): three optional services, each
  with its switch (off: its fields hidden here and nothing of it in the chat), an address, a **Test** button and,
  for docling and Whisper, an optional API key sealed like the other secrets (`settings.SECRETS`): **SearXNG** (JSON
  API; a 403 is reported as "add json to search.formats"), **docling-serve** (`POST /v1/convert/file`, `X-Api-Key`;
  Test: `/health`), **Whisper** with the OpenAI API (`POST /v1/audio/transcriptions`; Test: `/v1/models`, says when the
  model is not listed). Addresses are trusted administrator settings (local network allowed). Docs:
  `docs/integrations.md` (compose snippets for SearXNG, docling-serve, speaches).
- **Chat composer "+" menu** (chat page, normal and temporary chats): attach files, dictate, web search.
  - **Attached files** (`oustal/ai/files.py`, schema 8: table `chat_files`): file chooser, drag and drop on the chat,
    pasted pictures; chips removable before sending, shown on the sent message (pictures as thumbnails, documents as
    downloadable chips). `POST /api/chat/files` (CSRF header, Content-Length required, 20 MB per file), `DELETE` (a file
    not sent yet), `GET` (the owner's only; documents as attachments); `/api/chat/send` takes `files` (5 at most,
    checked again server-side). Stored under `<data>/chat-files/<user id>/<random>`; the shown name is cleaned and
    never used as a path. Deleted with their chat (rows by foreign keys, files right away, a sweep every minute for
    leftovers, files never sent after a day); a temporary chat's files go when it is left or expires; an edited
    question keeps its files. Pictures: JPEG and PNG recognised by their bytes and checked with Pillow, sent as
    images when the model reads pictures (made smaller above 2048 px or 4 MB; the 4 newest of the history), else
    named in a note; a message with a picture for a model that does not read pictures is refused with a clear
    message (also checked in the page). Documents: PDF by docling-serve when it is on, else by `oustal/pdftext.py`
    (the core's copy of Domus's reader, with its flat-text fallback; Domus keeps its own); plain text files as they
    are (HTML without tags); Word, PowerPoint, Excel… by docling-serve only (politely refused without it). Text cut
    at 30,000 characters with a note to the model and on the chip.
  - **Vision capability** (`providers.py`): read from the catalogue where the provider says it (OpenRouter
    `architecture.input_modalities`, a `capabilities` / `modalities` list; Anthropic and Gemini models), else unknown
    (= no pictures); the administrator ticks **Images** per model in "Choose models" (setting `ai_vision`, kept only
    where it differs from the provider). `Target.vision`, `choices(...)["vision"]`.
  - **Web search** (`oustal/ai/websearch.py`, `conversations.web_mode`, `messages.sources`): Off / Auto / Always per
    conversation (`POST /api/chat/<id>/web`; a new chat sends its choice with its first message), "Auto" by default
    when SearXNG is on; status line under the composer. Auto: read-only `web_search` and `read_web_page` tools (no
    confirmation; core tools carry their `run` function in `tools.run`). Always: one search with the person's message
    before the answer, shown as a tool row, its results in the system prompt. Results numbered for the whole answer;
    the answer keeps the sources it cites (else all found, 12 at most, http(s) links only) and shows them as numbered
    links under it. `read_web_page` uses `oustal/webfetch.py`, the Meals guard ported into the core (no local, private,
    link-local, reserved address, checked again at each redirect; 3 MB, 20 s).
- **Dictation**: a microphone in the chat composer and in the Ask AI panel when Whisper is on. MediaRecorder
  (webm/opus), two minutes at most, pulsing button and "Listening… 0:12" status, Escape cancels; `POST /api/transcribe`
  (CSRF header, 10 MB) forwards to Whisper with the model and the person's interface language; the text is appended
  to the message box, never sent. Permission refused, no microphone, unsupported browser: a message each.
  `Permissions-Policy: microphone=(self)` (was `()`).
- Tests: `tests/test_061.py` with fake services (`tests/fake_services.py`), the fake model server learns web search,
  files and pictures; browser journey `e2e/test_lot13_061_journey.py` (fake microphone).

## 0.6.0 — 2026-12-05

- **Keys**: one master key, `OUSTAL_SECRET_KEY`, required and given in the environment (`.env` or the compose file);
  Oustal refuses to start without it and prints `openssl rand -hex 32`. Nothing is written to `/data/secrets` any more:
  stored secrets are sealed with the key (unchanged format), sessions are signed with an HKDF-derived key
  (`SESSION_SECRET` removed: everyone signs in again once). A fingerprint of the key (not the key) is kept in the
  database and a different key refuses the start; a database without fingerprint must open its sealed values with the
  key. Migration: at the first start, `/data/secrets` is deleted when its `key` equals `OUSTAL_SECRET_KEY` (or holds no
  `key`), else the start is refused and nothing is touched. `OUSTAL_KEY_RESET=1` accepts a new key once, clearing the
  core's sealed values. `oustal/startup.py`.
- **Language**: `OUSTAL_LANG` removed. Instance default language in Settings → General (new tab, the first one) and on
  the setup page (prefilled from the browser); the first sign-in (and the setup page) stores the browser's language on
  an account without one, so background work (morning summary, notifications, AI tasks, the assistant) uses it.
  Migration: `OUSTAL_LANG`, when set, seeds the setting once (then a deprecation line in the log); an existing install
  without it keeps French.
- **Store with several registries** (`oustal/appsys/registries.py`, schema 7: table `registries`, `apps.source`): the
  official registry (GitHub releases of `lepikouze/oustal`, `apps.json` on the latest release; public: plain HTTPS,
  private: optional token through the API) is always present and read-only; added registries in Settings → Apps:
  Forgejo/Gitea (one address, owner from the path), GitHub repository, local folder (also a folder holding a release's
  `apps.json`), optional sealed token, Test / Remove, a trust warning to confirm. Provenance: each app keeps its source,
  updates come from it (plus the image; image and official registry are one first-party source), the same id elsewhere
  is "same id, other source" and needs an uninstall first. An unreachable registry is shown as unavailable, the others
  work. `OUSTAL_STORE_URL` (+ `_TOKEN`, legacy `_OWNER`) and `OUSTAL_STORE_DIR` become read-only registry rows while set;
  the registry set in Settings before 0.6.0 becomes a row; installed apps get their source (seeded from the image and
  still at a bundled version → `bundled`, else the registry of that time). Removed from `compose.yaml`.
- `tools/oustal_apps.py github-registry`: builds a GitHub registry release (archives, `.sha256`, cumulative `apps.json`);
  `publish --forgejo` takes the address with the owner (`--owner` still accepted).
- Setup page: default language; texts no longer name a specific identity provider. `compose.yaml` minimal (image, port,
  `OUSTAL_SECRET_KEY` from `.env`, optional `PUBLIC_URL`, volume); README, `docs/apps.md` (registries, publishing to a
  GitHub registry) and `docs/github/README.md` (compose with `ghcr.io/lepikouze/oustal`) updated.
- **Daily 1.1.2**: neutral starter pack ("Self-hosting" with general feeds instead of one person's tools).
  **Meals 1.3.1**: an ingredient line's language is detected per line and the interface's language is respected
  ("300 g arborio rice" stays English).
- Tests: a master key and an empty official registry per run (`conftest.py` at the root, `oustal_sdk.testing`).
- README: the GitHub README is now the repository's `README.md`; the former one is `README-dev.md` (configuration,
  tests, layout).

## 0.5.11 — 2026-12-05

- **Domus 1.2.0**: level names matched by equivalence (RDC = Rez-de-chaussée = Ground floor…), the editor's prefill
  puts rooms on the level shown, "Fusionner avec…" and room level change with undo, the side panel "Pièces de cet
  étage" in the editor, a right-click / keyboard context menu on rooms and markers, ALL-CAPS room names tidied, probable
  duplicates unticked in the prefill list.

## 0.5.10 — 2026-12-05

- **Domus 1.1.0**: item markers can be moved on the plan in the desktop editor (mouse or arrow keys; dropped in another
  room, the item moves there with undo; "Placement automatique" resets), the warranty end date is asked of the model and
  also read from the PDF text by code ("garantie … jusqu'au <date>", "garantie 2 ans"…), a file read by the AI shows as
  "déjà jointe" and the same file is never attached twice (SHA-256 check on the server), the PDF reader decodes
  WinAnsi / MacRoman / Standard encodings, /Differences, /ToUnicode maps and ligatures, and follows Form XObjects
  (never less text than the 1.0 reader).
- Tests: passwords of test accounts are generated at random per run (`oustal_sdk.testing.password_for`), no fixed
  literal left; examples in the docs and the store owner placeholder say `lepikouze`; a private address in a test is now
  an example one.
- The "Oustal v3" name left from the rewrite is gone from the code and docs.
- `docs/github/README.md` and `docs/screenshots/` (made by `e2e/shots_github.py`): the README shown on GitHub.

## 0.5.9 — 2026-12-05

- **Domus 1.0.0** (`apps/domus`, core API 1.12): places shared with other accounts, a plan by level with rooms as
  polygons (desktop editor on a 50 cm grid, imported plan under the drawing and scaled from a known length; view only
  on a phone), local AI prefill of the room list from a plan picture (names, level and written area only, checked by
  code), spots, catch-all boxes filled from a list or a photo of their content, clothes left in another home grouped
  by type, items with papers (up to 25 MB, served after an access check) and invoice reading checked against the
  PDF's text, upkeep templates and records, warranty warning 30 days ahead, "Où est… ?" search with the full path,
  Today card, reminders, palette, 17 assistant actions with undo, a task in Tasks, upkeep in Calendar, CSV export.
- **Core API 1.12**: `ctx.files_dir()`, `ctx.ai(images=[...])` (OpenAI-compatible, Anthropic and Gemini providers);
  request body limit raised from 20 to 32 MB.
- **Notes 1.7.0**: `create_note` takes labels. **Trips 1.0.1**: the trip's note gets the trip's name as a label.
- Domus is bundled in the image with the other first-party apps.
- Tests: Trips hook tests count days in Paris time like the app (they failed between midnight and 1 a.m.); the 0.5.7
  browser journey no longer pins the version shown in "À propos".

## 0.5.8 — 2026-12-04

- **Trips 1.0.0** (`apps/trips`, core API 1.11): trips shared with other accounts (read or read and write), bookings
  in local time with a time zone at each end (bundled airport table), "Coller une confirmation" read by the local AI
  and checked by code, day-by-day plan with ideas placed through "Placer le…", trip checks computed in code, packing
  from 9 templates, money in cents with manual rates, equal or exact splits and settle-up, travel papers (last 4
  characters only), real Calendar events kept up to date, "Envoyer en tâches", a trip note in Notes, Today card,
  "Needs you", morning summary, reminders in the trip's local time, palette, search, undo and Ask AI prompts.
- Trips is bundled in the image with the other first-party apps.

## 0.5.7 — 2026-12-04

- **Room for the page with the sidebar and Ask AI both open.** On a 1260 px screen with the sidebar open and the
  panel open, Daily's "À la une" list was one word per line. The panel now keeps the page at least 720 px wide:
  from 1400 px it sits beside the page; from 1160 to 1399 px the open sidebar folds to its rail while the panel is
  open and unfolds when it closes, only when the fold was automatic (a fold or unfold by the person wins, kept for the
  tab while the panel stays open); below 1160 px the panel is a drawer over the page with a scrim (Escape anywhere,
  the scrim or ✕ close it; a link in an answer leaves it closed on the next page). `early.js` draws the rail from the
  first paint on the next pages (`askai-fold` on `<html>`, matched by every rail rule with `:is(.is-collapsed,
  .askai-fold)`; `data-rail` on `<html>` when the person folded it).
- **Core API 1.11.0** (CSS only): `.o-main` is a size container named `main`; `--page-left` / `--page-right` on
  `.o-shell` for an app's fixed layers. Today's cards (2 columns from 600 px of page, 3 from 960 px) and the store
  grid follow the page's width. Daily 1.1.1, Meals 1.3.0, Notes 1.6.0 and Calendar 1.5.1 switch their layouts with
  `@container main` (thresholds in `docs/apps.md`) and need core API 1.11; Daily's list keeps 340 px and its reader
  shrinks to 48 % of the page. Checked at 1024, 1260, 1280, 1440 px and on a phone for Today, Daily, Meals, Tasks,
  Notes and the Calendar.
- **The panel over a dialog.** A modal dialog opened while the panel is open (a note, a task) used to make the panel
  inert. The panel now moves into the topmost modal dialog when it opens (`showModal` is followed; the core's
  confirmation and the Ctrl K search are left out) and goes back beside the page when it closes; opened from the
  dialog, it closes with it, as before.
- **"Nouveau" on "À propos" after a core update**, per person: the running version and the time it changed are kept
  in the settings (`core_version`; a database with accounts and no record counts as updated, a fresh install does
  not); the dot shows on the account button and the "À propos" entry until the person opens it (`news_seen` row
  `_core`), never for an account made after the update.
- **Meals 1.3.0**: "Envoyer vers Notes" keeps one note for the household (it was one per person, private in Notes; the
  shopping list itself was already the household's), shared to read and write with every Meals member, and merges
  the per-person notes of 1.1 / 1.2 into it (items still to buy kept). **Notes 1.6.0**: public action `share_note`.
- Tests: `tests/test_057.py`, `apps/meals/tests/test_meals_130.py`, `apps/notes/tests/test_notes_160.py`, browser
  journey `e2e/test_lot11_057_journey.py`.

## 0.5.6 — 2026-12-01

- **Ask AI prompts come from the app and follow the page (core API 1.10.0, additive).** `AppSpec.ai_prompts(ctx, path)
  -> [Prompt]`: an app gives the panel's suggestions for the page and the item shown; `Prompt(label, text="",
  fill=False)` (label shown, text sent, or put in the message box with `fill`); `oustal_sdk.prompts(ctx, key)` reads
  them from the app's locales (a list of strings or `{label, send}` / `{label, fill}`). The core keeps 6 at most
  (`host.ai_prompts`, `oustal/ai/prompts.py`). The core pages have their own (`ask.prompts.today`, `.aitask`, `.apps`,
  `.store`, `.admin`, `.notifications`), an entry may need an app (`"needs": "tasks"`) and is dropped without it;
  `ask.suggest.default` is the fallback (an app without prompts, another page). The per-app core keys
  `ask.suggest.tasks|notes|calendar` are gone: the apps own their prompts.
- **The panel follows the page.** The place and its prompts are computed with the page (`web.ask_place`); the open state
  is kept for the tab (`sessionStorage`, any place), so the panel opens again on the next page, on that page's thread
  (per app, or per core page as before), prompts and context. A page that changes its address without a reload
  (`pushState` / `replaceState` / `popstate`: a note, a story, a task opened) gets its prompts from
  `GET /api/ask/prompts?scope=&path=`. Once the thread has messages, the prompts stay as a row of chips above the
  message box.
- **Core pages tell the assistant what they show**: the AI tasks (name, schedule, state, last run, prompt), the apps on
  the person's page with their latest news, the settings tab, the notifications.
- **Apps**: Tasks 1.5.0 ("Planifier ma journée" moves into the panel; `agenda(done_since)`), Notes 1.5.0, Calendar 1.5.0,
  Daily 1.1.0 (prompts and richer context), Meals 1.2.0 ("Que faire avec ce que j'ai ?" and "Proposer le menu" move
  into the panel, new actions with Undo, ingredients from sites without "(s)" marks and in lower case). See each app's
  `CHANGELOG.md`.
- **Store**: the folded "Nouveautés récentes" of an app not installed shows a chevron that turns when it opens.
- Tests compare the SDK version as a version (1.10 > 1.9), not as text.

## 0.5.5 — 2026-12-01

- **What's new, for the people who use Oustal.** Each app keeps its user-facing news in `news.toml` (per version: a
  date and short items in plain French and English; the technical `CHANGELOG.md` stays for developers). The archive
  carries the file and the `oustal-app.json` published next to it carries the parsed entries (`"news"`, 40 releases at
  most), so the store reads them with the manifest it already fetches: no extra request, the same for a Forgejo
  registry, a local folder and the archives in the image (a 0.5.4 core ignores the new key).
  `tools/oustal_apps.py check` refuses an app without `news.toml` or without an entry for its manifest version, so a
  version bump without news fails in the apps workflow and in the tests (`tests/test_055_news.py` checks every app).
  The whole history was rewritten in plain words for Tasks, Notes, Calendar, Daily, Meals and Hello.
- **Store**: an update shows "Ce qui change de la X à la Y" (every release in between, from the newest package) on its
  card, open, above "Mettre à jour"; an app not installed shows its three latest releases ("Nouveautés récentes").
- **"Nouveautés" in every app's ⋯ menu** (`/news/<id>`, inside the app's frame): the installed version's full history
  (its `news.toml`, else the news published with that same version: apps installed before 0.5.5). After an update, a
  "Nouveau" dot shows on the app's sidebar icon, its ⋯ button and the menu entry until the person opens the news;
  tracked per person (core schema 6, `news_seen`); a fresh install or an account made after the update shows none.
- **"À propos"** in the account menu (`/about`): Oustal's version, the core API version (`core_api`), the build, and the
  core's own news from 0.5.1 to 0.5.5 (`oustal/news.toml`; a test checks it has an entry for `config.VERSION`).
- **Fix: the bell with the sidebar folded** opened an empty popover (only the unread dots): the rail hid every
  `.o-user-text`, which the inbox items use too. Only the account button's text is hidden now (browser test on the
  folded and unfolded sidebar, desktop and phone).
- **Meals 1.1.0**: countable quantities rounded up when scaling or merging ("1 ⅓ gousse" → "2 gousses", whole eggs,
  halves only for foods that can be cut), litres and grams with sensible precision ("1,83 l" → "1,8 l", "183 g" →
  "185 g", big values in the bigger unit), French and English agreement of the food ("1 œuf" / "3 œufs"); adding the
  week to the shopping list twice no longer doubles it (each item remembers what it took from which meal; changed
  servings and removed meals are followed, hand-typed quantities untouched); recipes dragged onto a day with a finger
  or a pen (pointer events, the "+" stays); "Envoyer vers Notes" updates one note instead of making a new one, without
  the aisle prefix. See `apps/meals/CHANGELOG.md`.
- **Notes 1.4.0**: public action `set_items` (replace a checklist's items, ticks kept on unchanged lines), used by Meals.
- No SDK change: core API stays 1.9.0.

## 0.5.4 — 2026-11-30

- **Meals 1.0.0, the household's recipe box, week menu and shopping list** (`apps/meals`, shipped in the image with
  Tasks, Notes, Calendar and Daily; on an existing install it is offered in the store), in the spirit of Mealie and
  without nutrition tracking. Everything is shared by the household (each person's favourites and tags stay theirs);
  an account that has not added Meals to its page sees none of it. Recipes typed in (ingredients read from French or
  English text into quantity, unit, food and note, the original kept) or imported from a web page (read once with an
  honest User-Agent, 5 MB / 4 redirects / 20 s at most, never an address of the local network unless an administrator
  allows it, checked at each redirect; the page's schema.org Recipe; its photo re-encoded without metadata; no AI).
  Servings rescale with nice fractions; cooking mode with the screen kept on; search, tags, favourites; Markdown
  download, PDF and print through a print page, duplicate, share (the phone's share sheet or "Copy the text", no
  public link), delete with Undo. The week's menu (configurable slots, a recipe or a free text, drag and drop) on
  Today, in the morning summary ("Ce soir : …") and in the Calendar. The shopping list merges identical foods with safe
  conversions, sorts them by aisle (an editable French table), ticks, "Vider les cochés", "Envoyer vers Notes". The
  local model suggests a recipe from what is at hand and fills the week from the household's recipes; actions for the
  assistant and Hermes (find, add to the menu, add to the list, this week's menu). See `apps/meals/CHANGELOG.md`.
- **Calendar 1.4.0**: a "Repas" switch in "Also show" shows the meals planned in Meals in every view, read through
  Meals' public action `meals__meals_between` (no event is created, nothing reaches Google or CalDAV).
- **SDK, core API 1.9.0** (additive): the image provides **Pillow** 12.0.0 (MIT-CMU, `THIRD_PARTY_NOTICES.md`); a
  palette trigger may hold "…" for the text in the middle ("ajoute … aux courses", "add … to shopping list").
- The core script no longer throws when a form itself carries `data-autosubmit` (the Calendar's switches, which its own
  script submits): only a field inside a form is submitted by the core.
- Tests: the palette's Date filter test (and "Plan my day") compared the person's Paris date with the machine's UTC
  date and failed every evening between 23:00 and 00:00 UTC; they now use the person's time zone, and a test pins the
  filter at 23:30 UTC. The fake model server answers Meals' recipe and menu prompts in their format.

## 0.5.3 — 2026-11-30

- **Daily 1.0.0, the household's news reader** (`apps/daily`, shipped in the image with Tasks, Notes and Calendar; on
  an existing install it is offered in the store). Feeds collected once for the household every 30 minutes (RSS / Atom
  feeds — news sites, blogs, Hacker News, Lemmy communities — and GitHub releases, with polite pacing and an honest
  User-Agent; a Reddit address is refused with a message: Reddit stopped serving RSS on 13/11/2026), articles grouped
  into stories and ranked by code for each person, "À la une" (20 stories) at each person's morning and evening times
  with summaries and a digest by the local model made only from the text read, a dense list with a reader panel, Today
  card, morning summary headlines, palette, AI actions, core tags, an optional "urgent" notification, 60-day retention
  for what is not kept. See `apps/daily/CHANGELOG.md`.
- **SDK, core API 1.8.0** (additive): `ctx.for_user(user_id)` in a job's context (the account's language, time zone,
  tags, state and model); `ctx.ai(..., background=True)` takes the queue's lowest priority (after interactive requests
  and AI tasks); `Day.headlines`, listed by the morning summary on a line of their own ("À la une : …").
- Test kit: the fake model server answers Daily's summary and digest prompts in their format.

## 0.5.2 — 2026-11-29

Corrections from real use (no data change needed: each app migrates on its own).

- **Calendar 1.3.0: synced changes feel automatic.** An event created, edited, moved or deleted in a Google, iCloud or
  CalDAV calendar is sent at once, in the background (the request never waits); if that fails, the next regular sync
  sends it. Changes made elsewhere come in every 5 minutes (Google, sync token) or 10 minutes (CalDAV and iCloud,
  sync-token / ctag); ICS subscriptions stay hourly. Nothing is sent twice: one account syncs in one thread at a time,
  a change made while it is being sent stays marked for the next run. "Last synced" is the last sync that worked
  (a failed try no longer passes for one). The sync icon next to a synced calendar or a subscription in the side panel
  is now a real button (its owner only): it syncs now, the icon spins, then a toast says how it went. The conflict
  policy is unchanged (the most recent change wins, an edit beats a delete).
- **Calendar 1.3.0: unticking a label hides the dated tasks carrying it too**, in every view (day, week, month,
  schedule), not only the events; Today's "Coming up" card hides those events like "Schedule" did.
- **Labels and tags in searches and for the assistant** (Tasks 1.4.0, Notes 1.3.0, Calendar 1.3.0): `find_tasks`,
  `find_notes` and `list_events` take `tag` (a tag name, any case or accents) and give each item its tags; the apps'
  own searches and the palette match tag names too ("#courses" works), with or without accents. `tasks_between` gives
  each task the person's own tag ids, which the Calendar uses.
- **SDK, core API 1.7.0** (additive): `ctx.run_job(name)` starts one of the app's jobs now in the core's worker pool,
  coalesced (a call during a run gives one more run, never two at once).
- **"Ask AI" button hidden while its panel is open** (and its icon-only version on a phone); it comes back when the
  panel closes (its ✕ or Escape), with the focus on it; the focus goes into the panel when it opens. When the panel is
  restored open on the next page of the same place, the button is hidden from the first paint: the page names its
  place on `<html>` and a small non-deferred script (`/static/early.js`, no inline script under the CSP) sets the class
  before drawing.
- The queue box of the models page reads "Local server: one request at a time in the queue".

## 0.5.1 — 2026-11-28

A rewrite of Oustal: the core with its app system (lot 0), Today and the palette (1), the Tasks & reminders (2),
Notes (3) and Calendar (4) apps, chat, Ask AI, AI tasks and Hermes (5), and a first round of corrections (5.1).
Replaces 0.4.x: a fresh database.

### Lot 5.1 (corrections from the first real use)

- **Settings forced by the environment are shown**: with `PUBLIC_URL` set, Settings → Sign-in shows the address
  read-only with "Set by the PUBLIC_URL variable" (it was empty); the same for the store's registry. Saving them is
  refused (409).
- **Model providers, like the reference app's model settings**: Settings → Models has the tabs Connections, Defaults,
  Custom models, Local models. Provider cards (name, type badge, local / cloud, base URL, masked key, "N models in
  catalog · M selected for chat", Enabled switch, Test connection, Select models, Refresh models, Edit, Delete with
  confirmation) and "Add provider" with type tiles: OpenRouter, OpenAI, Anthropic, Google Gemini, Ollama (local, no key),
  DeepSeek, Mistral, OpenAI-compatible (vLLM, llama.cpp, LM Studio…), a link to where each key is made; keys sealed
  with the core's key. Three protocol families with streaming and tool calling: OpenAI Chat Completions, Anthropic
  Messages (`x-api-key`, `anthropic-version`, SSE events, `tool_use` / `tool_result`) and Gemini
  (`streamGenerateContent`, `functionCall` / `functionResponse`, thought signatures sent back). Defaults: the
  household's chat model, the model for titles and small jobs, the model preselected for AI tasks (each person keeps
  their own default and a model per conversation). Custom models: a name, a base model and instructions. Local models:
  an Ollama server's models (list, download by name with progress, delete); other local servers are explained. The
  inference queue now applies per local provider (one queue per address); cloud providers skip it (3 requests at a
  time each). The chat's model selector groups the models by provider, then custom models, then Hermes. The single
  server setting of lot 5 became a "Compatible OpenAI" provider ("Serveur local"), its selection, default and the
  model of conversations, AI tasks and accounts kept (core schema 5).
- **First-party apps in the image**: the image packages Tasks, Notes and Calendar from `apps/` at build time; a fresh
  install installs them and puts them on the administrator's page; newer bundled versions are offered as updates, never
  applied silently; `OUSTAL_STORE_URL` / `_OWNER` / `_TOKEN` set the registry without the interface (read-only in
  Settings).
- **Sharing roles**: Tasks lists and Notes are shared read-only or read-and-write (the default; existing shares keep
  writing), enforced everywhere; the Calendar's levels read the same.
- **Notes 1.2.0**: reminders ("Remind me", repeats, a Reminders view) through the core's reminders; pictures (upload,
  paste, drop; types checked by their bytes, size limits, metadata dropped, access checked, in the download).
- **Tasks 1.3.0**: tags are the core's tags, the old text tags migrated per person.
- **Calendar 1.2.0**: accounts sync every 30 minutes (ICS hourly); connected accounts on the account page.
- **SDK, core API 1.6.0** (additive): `AppSpec.account` and `AccountEntry` (the account page's "Connected accounts").
- Every switch toggles from its label text (the account's and Today's morning summary switches did not).
- Invitations / RSVP in the Calendar: not built (README, "Set aside").
- Tests: fake Anthropic and Gemini servers next to the OpenAI-compatible one (`tests/fake_llm.py`, `protocol=`).

### Lot 5 (chat, Ask AI, AI tasks, Hermes)

- **Chat page** ("Nouvelle discussion", decision 5), in the core: answers streamed (Server-Sent Events) and rendered from
  Markdown **on the server** with a small escaping renderer (tables, code, lists, links limited to http/https/mailto);
  Stop, Regenerate (with another model), Edit and resend, Copy; the model selector in the header (local models, then
  "Mon Hermes"), each person's default model; titles written by the model after the first answer (the first words
  until then; a renamed chat keeps its name); temporary chat deleted when left (decision 17, 24 h safety net, "Keep
  this chat"); a turn runs in the server and a reload follows it again.
- **Tools**: the local model calls the apps' AI actions as the person (only the apps on their page); calls are shown as
  activity rows (never the raw data); deleting or changing many things at once waits for "Yes, do it" / "No"; "Undo
  these changes" when every change has an undo (decision 4). Text from the data is marked as information, not
  instructions.
- **Ask AI** on every page and app header: a panel at the right (full screen on phones) that knows the page, the app
  (`ai_brief`, `to_text`) and the item on screen (`ai_context`), keeps one thread per place, uses the same tools, and
  continues in a chat ("Continue in a chat"). It stays open from page to page and opens inside an open note.
- **One inference queue** for the local server (decision 5): chat, Ask AI, AI tasks and app features (`ctx.ai`) wait
  their turn, interactive work first; the page shows the position ("1 request ahead of yours"), "Waiting for the model"
  while the server answers 429/503 (model loading), timeouts (waiting, between chunks, in total), Stop at any time.
- **Hermes** (decisions 6 and 20): "Mon Hermes" in the chat and in AI tasks (its OpenAI-compatible API, the address and
  key set per person by the administrator; its tool progress shown); **Oustal's MCP server** (`/mcp`, streamable HTTP,
  stateless) with personal tokens (created and revoked in the account, hashed, last use shown) whose tools are the AI
  actions of the person's apps with their rights. Setup in `docs/hermes.md`.
- **AI Task** (decision 16) like the reference app: tabs AI tasks / Commands / Prompts / History; tasks with a prompt,
  a model, the apps they may read (read-only tools), a schedule (every N minutes, hourly, daily, weekly, monthly, in a
  time zone, daylight saving respected), notification modes and "skip if still running"; three starters; Run now,
  Pause, Duplicate, Delete; the runs page with live progress, the report, Copy, .md and "Follow up in chat"; each slot
  runs once (claimed in the database, unique per slot), once after downtime, never replayed after a restart; reports in
  the inbox and on Telegram (failures, first success, recovery, "3 failures in a row"); 30 runs kept. The library of
  prompts (inserted with "/" in the composer) and commands (run an AI task, or call an app's tool with fixed arguments
  and `{variables}`), typed phrases matched exactly (two matches run nothing), "Ask before running", shared with the
  household, every run in History.
- **Sidebar recents** (today, 7 days, 30 days) with rename and delete; **palette**: chats in the search, the Date
  filter (today, yesterday, 7 days, 30 days, this month, a range), "demande … / ask …" and Create entries "Nouvelle
  discussion", "Demander à l'IA…". Usage per person and model in Settings → Usage (decision 22); queue state in
  Settings → Models.
- **SDK, core API 1.5.0** (additive): `ctx.ai()`, `ctx.ai_available()`, `AIError`; `AIAction.destructive`, `AIAction.undo`;
  `AppSpec.ai_context`; `window.oustal.askAI()`. Core schema 4.
- **Tasks 1.2.0**: "Plan my day" (Ask AI), delete marked destructive, undo of every assistant change, the task on screen.
  **Notes 1.1.0**: "Suggest a title" (decision 19), Ask AI in the note's menu, undo of created notes and ticks; fix: a
  note's address opened directly could show an empty dialog. **Calendar 1.1.0**: fix of the 07:00 label clipped under
  the all-day row (week and day views), delete marked destructive, undo of created events, the event on screen.
- The morning summary stays written without AI (the reference app has no AI phrasing). No conversation sharing (the
  reference app removed it). "Send to…" needs a messaging app Oustal does not have.
- Tests: a fake OpenAI-compatible server (`tests/fake_llm.py`, also used by the browser journey), the official MCP client
  (`mcp`, test dependency only), an opt-in smoke test against a real server (`OUSTAL_REAL_LLM`).

### Lot 4 (Calendar)

- **Calendar** (`apps/calendar`, its own version 1.0.0, database and migrations), like the reference app: Day, Week,
  Month and Schedule views, calendars per person with colours, labels from the core's tags, events all day or timed
  with place, notes and reminders, repeats (RRULE) edited "this / following / all", quick add in French and English,
  drag to move and resize, holidays by country, a second time zone, a private subscribe link for phones.
- **Sharing** (decision 12): a calendar is shared with other accounts as free/busy, details or changes; "New shared
  calendar" for the family (every member gets its reminders). Access checked on the server for every page, action,
  search, Today card, recent item, palette command, AI action and the subscribe link.
- **Sync** per person: CalDAV (sync tokens, else ctag + ETags), iCloud (app-specific password), Google Calendar
  (OAuth client set by the administrator, incremental syncToken, 410 → full resync), two ways, every 15 minutes and on
  "Sync now"; read-only ICS subscriptions. Conflicts: the most recent change wins, a change beats a delete, writes carry
  the ETag (see `apps/calendar/CHANGELOG.md`). Credentials sealed by the core.
- Today (Schedule and Coming up cards, "Next at …", summary, morning summary, "Needs you"), reminders once per
  occurrence (inbox + Telegram), recents, palette search and commands "rdv …", "événement …", "event …", AI actions
  ready for lot 5 (list, free slots, create, move, update, delete).
- **Tasks 1.1.0**: public action `tasks_between`, used by the Calendar to show dated tasks.
- **SDK, core API 1.4.0** (additive): periodic jobs run by the core scheduler (`Job`, `AppSpec.jobs`, in the worker
  pool, never overlapping); `ctx.seal()` / `ctx.unseal()` (a key per app); `ctx.public_url()`; routes without sign-in
  (`AppSpec.public_router`, `/apps/<id>/public/`); the manifest's `libraries`, checked before an app is imported.
- Core image: icalendar, python-dateutil, holidays (see `THIRD_PARTY_NOTICES.md`); tests: Radicale (a real CalDAV
  server started by the sync tests).

### Lot 3 (Notes)

- **Notes** (`apps/notes`, its own version 1.0.0, database and migrations), like the reference app: notes and
  checklists on coloured cards (12 colours, light and dark), masonry grid or single column (saved per person),
  "Pinned" / "Others", manual order by drag and drop, selection bar; composer "Take a note…" (a draft kept in the page,
  an empty one vanishes); note dialog at `/n/<id>` with autosave and "Saving… / Edited 14:32"; light rich text
  (headings, bold, italic, underline, links) **cleaned on the server** (no stored script); lists with one level of
  sub-items, keyboard (Enter, Backspace, Tab, arrows), drag by the grip, ticked items folded away, untick all, delete
  ticked, sort A–Z, show / hide checkboxes; archive, Trash for 30 days, restore, delete forever; keyword search with
  filters (decision 10); "Make a copy"; "Download my notes" (JSON); phone layout with buttons, no gestures
  (decision 25). Online only (decision 11); no Google Keep import.
- **Sharing** (decision 12): a note is shared with other accounts chosen in its Share dialog; members see and edit it,
  get an inbox message when added and can leave; only the owner shares, deletes or restores; pin, archive, order and
  labels stay personal. Access is checked on the server for every page, action, search, Today card, recent item,
  palette command and AI action (a note someone cannot see answers 404). No collaboration server: edits of the text
  carry the revision they started from; when someone saved in between, the editor says who and offers "See their
  version" / "Keep mine" (items are one row each, so ticking and adding never conflict); a card shows "Léa made
  changes" until opened.
- Today card (up to three pinned notes), recents, palette search and commands "note …", "nouvelle note …",
  "liste a, b, c", "new note …", "new list …", AI actions ready for the assistant (create, find, read, add to, tick),
  "Turn into tasks" (decision 19) through the Tasks app's public action when it is installed.
- **SDK, core API 1.3.0** (additive): tags common to every app and personal to each account (decision 13): `Tag`,
  `TAG_COLORS`, `ctx.tags()`, `ctx.tag_create/tag_update/tag_delete`, core classes `o-tagc-<tone>` / `o-tagdot`;
  another app's public actions: `ctx.actions()`, `ctx.call_action()`. Core schema 3 (table `tags`).

### Lot 2 (Tasks & reminders)

- **Tasks & reminders** (`apps/tasks`, its own version 1.0.0, database and migrations), like the reference app:
  Today / Upcoming / Lists / Settings tabs, task dialog (notes, day and time, reminders, repeats, priority, list, tags,
  steps), quick add in French and English with a live preview (decision 1), Undo after ticking, moving and deleting,
  drag and drop (lists, tasks in a list, steps, a task onto another day of Upcoming), keyboard shortcuts, phone layout
  with an "Add" button and a "New task" sheet (decision 25: no gestures).
- **Sharing** (decision 12): a list is shared with other accounts chosen in the list dialog; access is checked on the
  server for every page, action, search, Today card, recent item, palette command, AI action and reminder.
- **Reminders** through the core (`notify()`: inbox + Telegram, decision 2), once per occurrence, robust to restarts
  and downtime (6 h catch-up); a time already past when a task is scheduled never rings; repeats remind each
  occurrence; a shared list reminds every member.
- Today: Tasks card with tick boxes, summary line, progress, agenda, "At a glance" tile, "Needs you" for overdue
  tasks, morning summary; recents; sidebar badge; palette search and commands "tâche …", "rappelle-moi …", "task …",
  "remind me …"; AI actions ready for the assistant (lot 5; "Ask AI" and "Send to…" stay for lot 5).
- **SDK, core API 1.2.0** (additive): `ctx.people()` / `Person`, `oustal_sdk.when` reads parts of the day, next
  week / month, "le 15", "en mars" and (with `repeats=True`) repeats; the page script API `window.oustal` (toast with
  an action, `sendJSON`).
- Fix: the palette could lose what was typed when opened again right after a command (its close event came late).
- CI: `apps.yml` also publishes from the work branch and authenticates with `REGISTRY_USER` / `REGISTRY_TOKEN`
  (an `OUSTAL_PACKAGES_TOKEN` secret overrides them; `FORGEJO_TOKEN` is the automatic job token, without package write).

### Lot 1 (Today, palette, Customise)

- **Today** like the reference app: greeting by time of day with the first name, date, summary line, "Next at …" /
  "Due now", progress ring, "Needs you" (core rule for reminders due in the last hour + app contributions, by level
  and priority, 8 at most, 3 on phones with "N more"), "At a glance" tiles, "Pick up where you left off", the card
  grid (masonry 1/2/3 columns) fed by apps, "Bring more into Today" (apps a person has not added yet), end messages,
  the Morning summary card. Tick boxes on card lines act without leaving Today. Refreshed every 60 s and when the tab
  comes back; an app that fails loses its card, never the page. `GET /api/today` gives the same data as JSON.
- **Customise** menu: show/hide every section and card, ↑/↓ order for grid cards, "Reset to default"; stored per
  person (`today_hidden`, `today_order`), validated on the server (`PUT /api/today/layout`, form fallback without
  JavaScript); new cards are appended to a saved order.
- **Morning summary** (decision 3): on/off and time in the account (and on the Today card), one message a day through
  `notify()` (inbox + Telegram) built without AI from what apps contribute, nothing on an empty day. The scheduler
  runs in the core process every minute (with the reminders), catches up for 3 hours after downtime and never sends
  twice (one row per person and day in `morning_sent`). "Send me one now" in the account; `POST /api/morning/deliver`
  runs one pass (admins).
- **"Add anything" palette** (Ctrl K, sidebar search box, Today button, `?search=1`): keyword search across the apps'
  search providers, "Go to" places, "Create" entries coming from installed apps, plain-language commands in French
  and English (an explicit command is preselected, a guessed one only suggested), keyboard navigation, toast with
  "Open" after a command.
- **SDK, core API 1.1.0** (additive, 1.0 apps keep working): `today_sections`, `TodayCard.key/more`,
  `CardLine.check/done/level`, `day` (`Day`, `AgendaItem`, `GlanceTile`), `attention` (`Attention`), `commands`
  (`Command`, `CommandResult`), `recent` (`RecentItem`) with `ctx.record_open()`, and `oustal_sdk.when` (dates and
  times in French and English).
- Hello 1.2.0 exercises every new hook (planned greetings, tick boxes, reminders, "mot …" / "greeting …" command).
- Fixes: switches were squashed by the generic checkbox size; toasts lose their coloured side stripe.

### Lot 0 (core)

Fresh start of Oustal.

- Design system in plain CSS (tokens, light/dark/system themes, components) and the shell: collapsible sidebar,
  split "New chat" button with temporary chat, search (Ctrl K), Today / AI tasks / Apps, pinned apps with badges,
  recent chats area, reminder card, account menu with theme switch, notification bell; app top bar and tabs;
  responsive layout with a drawer on phones.
- Accounts: first-run setup, local accounts, OIDC sign-in (Authentik) that ties accounts by verified e-mail and never
  creates them, roles admin/member, sessions with "sign out everywhere", CSRF on every form, strict CSP (no inline
  script or style), sign-in throttling.
- Account page: profile, display name, initials colour, language, theme, time zone, default model, connected accounts
  (Hermes status; Google, iCloud, CalDAV, Immich placeholders), Telegram, password, sign out everywhere, recent activity.
- Settings: users, LLM server (OpenAI-compatible, model list, offered models, default model), Hermes per account,
  public address and OIDC, SMTP with test e-mail, Telegram bot and recipients, app registry, usage placeholder.
- Notifications: inbox with unread count, Telegram delivery, `notify()` for the core and `ctx.notify()` for apps.
- App system: `oustal-app.toml` manifest, versioned hot loading under `/apps/<id>`, one SQLite database per app with
  numbered migrations (`PRAGMA user_version`) and a backup before each, SDK (`oustal_sdk`) with routes, templates,
  translations, Today cards, AI actions, search, reminders, badges and core services; store with a Forgejo generic
  package registry or a local folder: install, update, rollback, remove keeping data, SHA-256 check, smoke test;
  Apps page with edit mode, pins and ordering; packaging tool and CI publishing only changed apps.
- Demo app `hello` 1.0.0 and 1.1.0.
