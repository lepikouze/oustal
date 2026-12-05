# Notes — changelog

## 1.7.0
- `create_note` takes `tags` (label names, optional): each becomes the calling person's own core tag of that name
  (`ctx.tag_create`: any case, a leading "#" dropped; cut to 40 characters here; made when missing; a name the core
  refuses is skipped) and is put on the new note (`hooks.label_ids_for`). Backward compatible: without `tags` nothing
  changes. The assistant's Undo trashes the note but keeps a tag it made (tags are shared by every app). Trips 1.0.1
  uses it to label a trip's note with the trip's name.

## 1.6.0
- Needs core API 1.11 (Oustal 0.5.7): the rail narrows below 800 px of page (`@container main`), not below a 1023 px
  window.
- New public action `share_note` (id, people: account ids or user names, role `read` / `write`, default `write`):
  shares a note the person owns (`model.add_members`; owner only; members already there get the role given; each new
  member is told in their inbox). Meals 1.3.0 uses it for the household's shopping note.

## 1.5.0
- Needs core API 1.10 (Oustal 0.5.6). `ai_prompts` (`notes/prompts.py`): the Ask AI panel's suggestions per page from
  the app's locales (`notes.ask.home`, `.note` for a text note, `.list` for a checklist, `.label`, `.archive` for the
  archive and the trash); "Fais-en des tâches" (`notes.ask.to_tasks`) only when `tasks__add_tasks` is among the
  person's actions. "Suggérer un titre" stays in the note's ⋯ menu (it acts on that one note).
- Ask AI's context on a label page (`/label/<id>`): the label's name and its notes.

## 1.4.0
- New public action `set_items` (id, items, optional title): replaces a checklist's items in the given order, at the
  top level; an item whose words stay the same (case and accents aside) keeps its id and its tick, the others are added
  or removed; the title changes when given. Marked destructive (the chat asks first), refused to a read-only member
  and for a note in the trash. Meals 1.1.0 uses it to keep one shopping-list note up to date.
- User-facing news in `news.toml`.

## 1.3.0
- `find_notes` takes `tag` (a label name; case, accents, a leading "#" or a plural "s" do not matter) and gives each
  note its labels. The keyword search already matched label names; "#label" now works too.

## 1.2.0
- Sharing: each person a note is shared with reads only ("Lecture") or reads and writes ("Lecture et écriture", the
  default; existing shares keep writing), chosen next to the person and changeable later. A read-only member sees no
  edit control (title, text, list, colour, pictures) and every change is refused on the server (pages, actions, AI
  actions and MCP, bulk changes); pinning, archiving, labels and reminders stay theirs.
- "Remind me" (the bell in the note's tools): later today, tomorrow, next week, or a day and time with a repeat (every
  day, week, month, year). The reminder is the person's own, delivered by the core once per occurrence (inbox and
  Telegram), caught up after a restart; a chip on the note and the card, and a "Reminders" view in the rail.
- Pictures: add with the picker, paste or drop; JPEG, PNG, GIF or WebP recognised by their bytes (never by the name or the
  browser's type), 10 MB and 60 megapixels at most, 20 per note, location and other metadata dropped (JPEG EXIF / XMP,
  PNG text, WebP EXIF / XMP); kept in the app's database, served only to who can see the note, deleted with the note
  (after the Trash's 30 days). "Download my notes" is now a .zip with notes.json and the pictures.

## 1.1.0
- Needs core API 1.5 (lot 5 of Oustal v3: the assistant).
- "Suggest a title" in the note's ⋯ menu (decision 19): the local model proposes 2–6 words through the core's queue
  (`ctx.ai`); nothing changes until "Use this", then Undo in the toast.
- AI actions: a note created by the assistant (and ticks it changed) can be taken back with "Undo these changes".
- Ask AI knows the note open on screen (`/n/<id>`), and is in the note's ⋯ menu (the note is a modal dialog).
- Fix: opening a note's address directly (`/n/<id>`, a reload) could show an empty dialog.

## 1.0.0
- First version, needs core API 1.3 (lot 3 of Oustal v3) (published by the apps workflow from the v3 branch).
- Notes and checklists on coloured cards (12 colours, light and dark), masonry grid or single list (saved per person),
  "Pinned" / "Others" sections, manual order by drag and drop, selection bar (pin, colour, archive, delete, restore).
- Composer "Take a note…" kept in the page until it closes (an empty draft vanishes), note dialog at `/n/<id>` with
  autosave (title 500 ms, text 600 ms, on leaving) and "Saving… / Edited 14:32", a "changed elsewhere" notice when
  someone else saved first (see their version / keep mine).
- Light rich text (headings 1 and 2, bold, italic, underline, links, clear formatting), cleaned on the server.
- Lists: Enter / Backspace / Tab / arrows, one level of sub-items, drag by the grip, ticked items folded away, untick
  all, delete ticked, sort A–Z, show / hide checkboxes without losing anything.
- Labels are the core's tags (common to every app, personal to each account): find or make, edit (rename, colour,
  delete), a page per label, filter chips.
- Archive (archiving unpins, pinning brings back), Trash for 30 days with restore, delete forever and empty.
- Sharing with other accounts: they see and edit, get an inbox message when added, can leave; only the owner shares,
  deletes or restores; pin, archive, order and labels stay personal.
- Keyword search (titles, text, items, label names) with filters (lists, shared, label, colour).
- Today card (up to three pinned notes), recents, palette search and commands "note …", "nouvelle note …",
  "liste a, b, c", "new note …", "new list …", AI actions for the assistant (create, find, read, add to, tick),
  "Turn into tasks" through the Tasks app when it is installed, "Make a copy", "Download my notes" (JSON).
