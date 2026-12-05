# Design system

Everything is in `oustal/static/oustal.css` (tokens + `o-*` classes) and the Jinja macros of
`oustal/templates/partials/ui.html`. No build step, no inline style (the CSP forbids it), no inline script.

## Principles

- Warm palette: cream / warm brown backgrounds, translucent taupe borders, one accent **terracotta `#D97757`** for
  every action (buttons, active tabs, switches, counters). An app's own colour is used **only** for its icon square.
- Desktop density: 32–40 px rows, 13–14 px text; touch targets grow to 40–44 px on coarse pointers.
- Light, dark and **system** (default) themes. The server puts `dark` or `theme-system` on `<html>` from the account
  setting; `theme-system` follows `prefers-color-scheme` in CSS only.
- Short motion (120 / 180 / 260 ms), disabled with `prefers-reduced-motion`.
- DM Sans 400/500/600/700 (local woff2, latin + latin-ext); Lucide icons inlined by `icon(name, size)`.

## Tokens

`--bg --surface --surface-1 --surface-2 --border --text --text-muted --accent --accent-text --accent-hover --hover
--hover-strong --danger* --warning* --success* --shadow-sm/md/lg/xl/2xl --r-sm(4) --r-md(6) --r-lg(8)
--r-app-icon(10) --r-xl(12) --r-card(12) --r-2xl(16) --r-input(24) --topbar-h(56) --sidebar-w(288) --rail-w(56)`;
on `.o-shell` (0.5.7) `--page-left` / `--page-right`, what the sidebar and a panel beside the page take on each side.

`.o-main` is a size container named `main` (0.5.7): pages switch layouts with `@container main (…)` on the room they
have, `@media` stays for phones (≤ 767 px), pointers and print. The Ask AI panel keeps the page at least 720 px wide.

## Components

| Class | Use |
|---|---|
| `o-shell`, `o-sidebar`, `is-collapsed`, `nav-open` | layout, rail mode, phone drawer |
| `o-topbar` + macro `topbar(title, sub)` | page top bar (56 px) with the phone menu button |
| `o-appbar` (in `app_shell.html`) | app top bar: back, icon, name, save state, primary action, Ask AI, ⋯ |
| `o-tabs`, `o-tab`, `o-tabs--header`, `o-segmented` | tabs under a bar, settings tabs, segmented control |
| `o-card`, `o-cards` | shell cards and the Today masonry (1 / 2 / 3 columns) |
| `o-panel` (`-head`, `-body`, `-foot`) | settings cards |
| `o-btn` (`--primary --ghost --danger --sm --lg --rect --kit --block`), `o-iconbtn` | buttons (shell: pill) |
| `o-input`, `o-select`, `o-textarea`, `o-field`, `o-label`, `o-help`, `o-switch`, `o-check`, `o-choice` | forms (shell fields are pills; inside apps, 12 px corners) |
| `o-list`, `o-row`, `o-table` | lists and tables |
| `o-chip`, `o-tag`, `o-badge-role`, `o-count`, `o-callout`, `o-codebox` | small things |
| `o-menu` + native `popover` | menus (positioned next to their button by `oustal.js`; `data-placement`, `data-anchor`) |
| `o-dialog` + native `<dialog>` | dialogs (`data-dialog="id"` opens, `data-close` closes); `o-palette` is the Ctrl K search |
| `o-empty`, `o-toast`, `o-banner` | empty states, flash messages (also built by `oustal.js` after an action), the temporary chat banner |
| `o-today-head`, `o-ring`, `o-quickadd` | Today head: progress ring (SVG attributes, no inline style), "Add anything" button |
| `o-attn-strip`, `o-attn--danger/warn` | "Needs you" pills (`.is-extra` hidden on phones until "N more") |
| `o-glance`, `o-tile`, `o-bar` | "At a glance" tiles (grid on wide screens, snap scrolling on phones); bars are SVG |
| `o-recent`, `o-recent-item` | "Pick up where you left off" strip |
| `o-tick`, `o-card-lines`, `o-today-slot` | round tick box of card lines, card rows, a grid slot (`#today-card-<key>`) |
| `o-morning`, `o-custom` | Morning summary card; Customise popover |
| `o-pal-group`, `o-pal-row`, `o-pal-badge` | palette sections and rows (`.is-active`, `.is-sure`) |
| `o-apps-grid`, `o-app-tile`, `o-store-card` | Apps page and store |

Forms with `data-confirm="Question"` (and optional `data-confirm-detail`, `data-confirm-label`) ask through the
shared confirmation dialog before posting.

## Assistant (lot 5, `oustal/static/assistant.css`, `assistant.js`)

| Class | Use |
|---|---|
| `o-chat`, `o-chat-head`, `o-chat-scroll`, `o-chat-col`, `o-chat-empty`, `o-suggest` | chat page: header, message column (768 px), empty state with suggestions |
| `o-msg--user` (`o-msg-bubble`), `o-msg--ai` (`o-msg-head`, `o-msg-avatar`), `o-msg-actions`, `o-msg-act`, `o-msg-error` | messages: the person's bubble at the right, the answer bare with a sparkle avatar, Copy / Regenerate / Edit / Undo |
| `o-md` (`md-table`, `md-code`, `md-lang`, `md-box`) | Markdown rendered on the server |
| `o-tools`, `o-tool-list`, `o-tool--done/running/error/denied/confirm`, `o-confirm-box` | tool activity (collapsed when done) and the confirmation of a destructive call |
| `o-live-status`, `o-dots` | "Thinking · 12 s", queue position, "Waiting for the model" |
| `o-composer`, `o-composer-box`, `o-send`, `o-send--stop`, `o-slash` | message box (grows to 220 px), send / stop, the "/" menu |
| `o-model-btn`, `o-model-menu`, `o-model-row` | model selector (local models, then the agent) |
| `o-aipanel` (`-head`, `-body`, `-empty`, `.is-in-dialog`) | Ask AI panel: beside the page from 1160 px (the open sidebar folds to its rail up to 1399 px, `.is-autofolded`; `askai-fold` on `<html>` draws the rail from the first paint), a drawer over the page below with `o-askai-scrim`; inside any modal dialog open while it is (core 0.5.7) |
| `o-suggest`, `o-aipanel-chips`, `o-chip-prompt` | Ask AI prompts (core 0.5.6): cards in the empty panel; once the thread has messages, a row of chips above the message box (scrolls sideways, hidden while an answer runs) |
| `o-recent-chat`, `o-recent-more` | sidebar recents with their ⋯ menu |
| `o-segtabs`, `o-segtab--log`, `o-taskcard`, `o-runpill--<status>`, `o-sched`, `o-daypill`, `o-kindpill`, `o-boxcheck`, `o-itemcard`, `o-phrase`, `o-runrail`, `o-reader` | AI Task: tabs, task cards, run status pills, schedule box (fields shown by frequency with `:has()`, no script), library cards, the runs page |
| `o-pal-date` | the palette's Date filter |


## Lot 5.1

| Class | Use |
|---|---|
| `o-subtabs` | second row of tabs inside a settings tab (Settings → Models: Connections / Defaults / Custom models / Local models) |
| `o-prov-bar`, `o-prov-list`, `o-prov-card` (`-head`, `-title`, `-badge`, `-badge--local/cloud`, `-sub`, `-meta`, `-actions`, `-status--ok/err`), `o-prov-empty`, `o-steps` | provider and custom model cards, their empty states |
| `o-kind-grid`, `o-kind-tile` (`-name`, `-hint`) | the provider type tiles of "Add provider" (radio inputs, `:has(:checked)`) |
| `o-pick`, `o-pick-tools`, `o-pick-list`, `o-pick-row` | "Select models": search, select all / clear, the catalogue (`models.js`) |
| `o-switch--sm` | a small switch (cards) |
| `o-forced`, `.o-input[readonly]` | a setting forced by an environment variable: read-only field and its note |
| `o-connected-item--link` | a connected account on the account page (core API 1.6), with its status chip |

Every switch is inside its `<label>` (or named by `<label for>`): clicking its text toggles it (checked by a test).


## Daily (0.5.3, `apps/daily/static/daily.css`)

Daily follows the system with its own `dl-` classes: a dense list instead of cards (feedback on the Matinal: "too
little information, blocks and thumbnails too big").

| Class | Use |
|---|---|
| `dl-app`, `dl-nav`, `dl-list`, `dl-reader` (`.has-open`) | list / reader panes (Tout: topics and sources / list / reader); below 1100 px the reader is a sheet over the list |
| `dl-row` (`.is-unread`, `.is-current`), `dl-ico dl-c0…7`, `dl-row-title`, `dl-row-sub`, `dl-pill`, `dl-acts`, `dl-act` | a 46 px row: source initial, title (bold while unread), "N sources", time, source · one-line extract, thumbs and star (shown on hover, always on touch) |
| `dl-digest`, `dl-bullets`, `dl-ref` | the digest of the window: 5 to 8 bullets, each with links to its stories |
| `dl-rd` (`-bar`, `-title`, `-meta`, `-sec`, `-h`), `dl-why`, `dl-points`, `dl-angles`, `dl-readmode`, `dl-prose` | the reader: summary, key points, angles, reader mode (sanitised HTML) |
| `dl-src`, `dl-health--ok/warn/down/unknown`, `dl-topic`, `dl-proposal` | sources with their health, topics, proposals from the reactions |

No thumbnails, no left accent border, no inline style; source colours are classes.


## Meals (0.5.4, `apps/meals/static/meals.css`)

Meals follows the system with its own `ml-` classes: recipe cards with their photo, a recipe page in two columns, a
large-text cooking mode, the week as a grid, the shopping list by aisle, a print stylesheet.

| Class | Use |
|---|---|
| `ml-toolbar`, `ml-search`, `ml-filter` (`.is-on`), `ml-grid`, `ml-card` (`-photo`, `-body`, `-title`, `-meta`, `-tags`, `-fav`) | the recipe list: search pill, filter pills (favourites, tags), cards 16:10 photo or a soft placeholder |
| `ml-hero` (`--nophoto`), `ml-facts`, `ml-actions`, `ml-body`, `ml-ings`, `ml-stepper`, `ml-ing`, `ml-qty`, `ml-steps`, `ml-step-n` | the recipe page: photo and title, prep / cook / total / servings, actions; ingredients card with the servings stepper (sticky on wide screens), numbered steps |
| `ml-cook` (`.is-js`), `ml-cook-bar`, `ml-cook-step` (`.is-current`), `ml-cook-text`, `ml-cook-nav`, `ml-dot`, `ml-wake` | cooking mode: a full-screen layer, one step in 24–36 px text, previous / next, progress dots, the screen-on status |
| `ml-week`, `ml-day` (`.is-today`, `.is-past`), `ml-cell` (`.is-over`), `ml-meal` (`--free`), `ml-cell-add`, `ml-plan-side` | the week: 7 columns × slots (a row per day on phones), meals as small cards, dashed "+" slots, the draggable recipe list |
| `ml-shop-add`, `ml-aisle`, `ml-item` (`.is-checked`), `ml-tick` (`.is-on`), `ml-item-src` | the shopping list: the add pill, aisles as cards, round ticks, the recipes an item comes from |
| `ml-sheet`, `ml-printbar` | the print page (also "PDF": the browser's print window saves it); `@media print` hides the shell and the actions |
| `ml-banner` | "Undo" after a change made without JavaScript |

No inline style, no left accent border; tag colours come from the core's `o-tagc-N`.


## What's new (0.5.5)

| Class | Use |
|---|---|
| `o-news` (`--compact`), `o-news-rel`, `o-news-head`, `o-news-v`, `o-news-date`, `o-news-items` | user-facing news: a release per card (version, date, items); compact inside a store card (macro `news_list` of `partials/ui.html`) |
| `o-store-news` | the store card's "Ce qui change de la X à la Y" (open for an update) or "Nouveautés récentes" (`<details>`) |
| `o-newdot` (`--corner`), `o-newchip` | the "Nouveau" dot on a pinned app in the sidebar (top right of the icon in the rail) and on the app's ⋯ button; the chip of the menu entry |
| `o-about-facts` | "À propos": versions as a definition list |

| `o-user-av` | the account button's avatar, with the "Nouveau" dot of "À propos" after a core update (0.5.7) |

The folded sidebar hides only the account button's text (`.o-user-btn .o-user-text`): the inbox popover, which lives
in the same block, keeps its items' text.
