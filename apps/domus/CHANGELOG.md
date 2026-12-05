# Domus — changelog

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
