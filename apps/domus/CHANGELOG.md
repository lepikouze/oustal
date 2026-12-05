# Domus — changelog

## 1.2.0
- Levels: new `names.py` (pure). `level_key` gives one key per floor ("RDC" = "Rez-de-chaussée" = "Ground floor" = "GF" =
  "0" = "Niveau 0"; "R+1" = "1er étage" = "Étage" = "First floor" = "1"; "R+2"…; "Sous-sol" = "SS" = "Cave" = "Basement" =
  "-1"; "Combles" = "Grenier" = "Attic"; else the folded name). `model.level_by_name` (used by `add_rooms` and the
  assistant) matches on it; `add_level` returns the existing level with no undo token when the name stands for one
  (the route answers `domus.level.exists` and leads there); renaming a level onto another floor's name is refused (400).
- Merge: `model.merge_level(lid, into)` (undo kind `level_merged`) moves the rooms, so their shapes, items, spots and
  markers, then deletes the level; its plan picture goes along when the target has none. `POST /p/<pid>/levels/<lid>`
  with `merge_into` (and `edit=1` to come back to the editor). The plan page has a level menu (⋯ next to the levels:
  rename, merge, delete with confirmation). A room changes level from its form (existing select) or from the editor:
  `POST /p/<pid>/r/<rid>` with only `level_id` answers `domus.room.moved_level` with Undo.
- Prefill: `vision.check_rooms(raw, existing, levels, current)`: names through `names.tidy_room` (all-caps names only:
  a small dictionary restores accents, expands plan abbreviations PL/DEGT/SDB/SDE, keeps WC; "A/B" → "A / b"); the same
  name read twice is kept once (with the area if either had one); levels: one floor or none reported → every room on the
  level shown (`level_id`), two floors or more → each to the equivalent existing level, else a new level (one spelling per
  floor), blank → the level shown. Rooms already there (same level, name or synonym, `names.room_key`: bains ~ salle de
  bains, douche ~ salle d'eau, séjour ~ salon ~ living, dégagement(s) ~ couloir ~ DEGT, placard(s) ~ PL, cuisine ~
  kitchen, WC ~ toilettes, chambre N ~ bedroom N…) are left out; synonyms on the same level are kept once (area first,
  then the longest name), the others carry `dup_of` and are shown unticked with "doublon probable de …". The tick list
  sends `level_id`.
- Editor: side list "Pièces de cet étage" (server-rendered rows, `<template>` for new ones): pick (select and zoom),
  rename in place (JSON `POST /r/<rid>`), "Placer" (the "Ajouter" dimensions, shared `placeRoom`/`freeSpot`), "Retirer du
  plan", delete (confirmation, then Undo). Right-click menu built in `plan.js` (`popover="manual"`, `role="menu"`, arrow
  keys, Home/End, submenu with ArrowRight/ArrowLeft, Escape, Tab, click outside): on a room (rename, add a corner on the
  nearest edge at the click point, remove the corner under the click, take off the plan, change level ▸, delete), on a
  marker (open the record, automatic placement). ContextMenu key / Shift+F10 open it on the chosen room or marker.
  Desktop widths only (768 px and up); the browser's menu stays on the empty plan. `window.domusAsk` exposes the
  confirmation of `domus.js`. No migration.

## 1.1.0
- Plan markers: `POST /p/<pid>/i/<iid>/pos` (JSON or form, CSRF) puts an item's marker at `{x, y, level}` cm; the room
  under the point (the last drawn when shapes overlap, `model.place_item`) becomes the item's room (spot cleared, undo
  kind `item_moved`), else only `items.pos_x/pos_y` change (`pin_moved`); outside every room → 400; `{auto: 1}` clears
  the position (`pin_auto`) and answers the automatic one. No migration: `pos_x`/`pos_y` existed since 0001.
  `logic.pins` ignores a saved position no longer inside its room. The editor (`plan.js`) draws the markers
  (`editor.pins`), drags them (10 cm snap, 50 with Shift), moves a chosen one with the arrow keys (saved 700 ms after
  the last key), snaps back outside the rooms, moves saved markers with their room (sent as `pins` with the shapes) and
  has a "Placement automatique" button; the item's ⋯ menu has the same when a position is saved.
- Invoices: `INVOICE_SYSTEM` asks `warranty_end`; `check_invoice` keeps it when a real date after the purchase, within
  15 years, and written in the PDF text; a length that disagrees with a written end (> 31 days) is dropped.
  `vision.warranty_in_text` (regexes over the folded text: "garantie … jusqu'au <date>", "fin de garantie : <date>",
  "warranty valid until <date>", "garantie 2 ans", "24 months warranty") fills the warranty when the model gave none.
  `ai_read` counts `warranty_end`; the form's input has `data-f="warranty_end"`.
- Papers kept once: `_store_papers(..., skipped=[])` compares SHA-256 of the upload (after HEIC conversion,
  `files.prepare`) with the papers of the same item (or room, or place) of the same size (`files.digest_of`, nothing
  stored) and with the other files of the form; used by `item_add` and `papers_add` (all duplicates → 400
  `domus.paper.all_twice`). The add dialog shows the read file as a chip (✕ removes its `papers[]`) and the "Joindre"
  field refuses a file of the same name and size.
- PDF text: new `pdftext.py` (a small object parser, object streams, page tree with inherited resources, per-font
  decoding: `/ToUnicode` (1 and 2 bytes, hex strings), else `/Encoding` WinAnsi / MacRoman / Standard with
  `/Differences` through glyph names; TJ gaps ≤ −250 as spaces; ligatures spelled out), following Form XObjects drawn
  with `Do` (their own `/Resources`, else the parent's; 5 deep at most; no cycles). Safety net: when this gives less than
  60 % of the 1.0 flat read (`pdftext.flat_text`, kept), every text stream is read with the fonts found in the file, or
  as in 1.0 when that is shorter, so a PDF never gives less text than before. `files.pdf_text` calls it and returns ""
  on any failure.

## 1.0.0
- First version. Needs core API 1.12 (raised for Domus, see below). Layout from the page's width (`@container main`:
  1099, 899 and 719 px), `@media` only for phones (767 px and below); classes prefixed `dm-`, room colours `dm-rc0`…`dm-rc7`.
  App bar per page through `page_spec`; the place switch, the role and the search live in a place bar under it.
- Core API 1.12 (in this branch, with `tests/test_059_sdk.py`): `ctx.files_dir()` (the app's own folder for files,
  created on demand, kept by backups like the database), `ctx.ai(..., images=[bytes])` (pictures sent to the local
  model, JPEG or PNG, base64 in the OpenAI-compatible request), request body limit raised to 32 MB (papers up to 25 MB).
  `tests/fake_llm.py` counts the pictures it receives.
- Model (`model.py`, migration `0001_init.sql`): places owned by their creator and shared read/write with every other
  account by default (`place_members`, the owner changes roles or stops sharing); levels with an optional background
  picture (scale and offset in centimetres); rooms with a polygon in centimetres (or none: a listed room), area computed
  from the shape or typed; storage spots in rooms (one level, no nesting); items (equipment, things, clothes with type,
  colour and style, loose things with a quantity), state, purchase, price in cents, warranty end; papers as files in
  `files_dir()` (`pending=1`: an invoice read by the AI waiting for its item, removed after 24 h by the job `files`;
  `pending=2`: hidden copies such as an item's photo or the reduced plan background); upkeep every N months or once a
  year on a day, with interventions; tags. Every change is one snapshot (`undo`), undone with `/undo/<token>` or the
  assistant's Undo (24 h).
- Plan (`static/plan.js`, SVG): viewer on every screen, editor on a computer: room from its dimensions, drag a shape or a
  corner, add a corner from the midpoint dot, snap to 10 cm (50 cm with Shift), arrow keys, Tab and Delete, wheel zoom
  and pan, autosave after 700 ms. An imported plan (picture or the first page of a PDF) is kept as a "plan" paper; a
  reduced JPEG goes under the drawing and is scaled by measuring a known length (two clicks).
- Local AI (`vision.py`), always checked by code: an invoice, a receipt or a rating plate → the fields of an item (a date,
  an amount or a serial number is kept only when written in the PDF's text; dates not in the future); a plan's picture
  → the rooms' names, level and written area, never the shapes (decision of 04/12); the photo of an open box → loose
  things. HEIC is refused with a message unless `pillow_heif` is installed; a small built-in reader gets the text of
  simple PDFs (no `pypdf` in the image).
- Files are served with `nosniff` and their own CSP (sandboxed for pictures; not for PDFs, which Chrome's viewer cannot
  show sandboxed), `?dl=1` to download, `?thumb=1` for a reduced picture.
- With the other apps, only through public actions (`links.py`): upkeep in a calendar chosen per place (one all-day
  event on each next date, job `calendar` acting as the calendar's owner); "Créer une tâche" makes one task in Tasks.
- Hooks: Today card (key `domus`, order 150, only with an upkeep or a warranty end within 30 days, three lines), the
  day's summary and agenda, "Needs you" (late upkeep, upkeep today, warranties ending), badge, reminders for everyone the
  place is shared with (on the day and N days before; warranties 30 days before), recents, search with the path
  ("Cave › Étagère du fond › Carton 3"), palette commands (`équipement …`, `où est …`, `nouveau lieu …`), 17 actions
  for the assistant and Hermes (writes with Undo; `delete_items` asks first), Ask AI's context and per-page prompts,
  CSV export per place and for all places (UTF-8 with BOM, `;`).
