# Trips — changelog

## 1.0.1
- "Créer une note" labels the note with the trip's name: `notes__create_note(..., tags=[title])` (Notes 1.7.0), the
  core tag of whoever clicks (made when missing, reused in any case). With an older Notes the unknown argument is
  refused (ValueError) and the note is made without a label, as before. The note is made once; renaming the trip
  later changes neither the note nor its label (the label is the person's own, they may have renamed it), and a note
  made by 1.0.0 is not labelled afterwards.

## 1.0.0
- First version. Needs core API 1.11 (Oustal 0.5.7) and no core change. Layout from the page's width
  (`@container main`): 900 px (summary tiles in 2 columns, short buttons in the trip's header), 760 px (the days
  as a strip above the day; the day column keeps 440 px); `@media` only for phones (767 px and below). App bar per page through `page_spec`
  (`dataclasses.replace` of the spec, read by `_base.html` with `{% set app_spec = page_spec or app_spec %}`): on a
  trip's pages the tabs lead to that trip and the main button adds what the tab is about.
- Model (`model.py`): trips owned by their creator, shared read/write with traveller accounts (`trip_members`, the
  owner can change roles); destinations with zone and dates; travellers (accounts or names); bookings with local
  times and an IANA zone per end (`start_local`/`start_tz`, `end_local`/`end_tz`), filled from the bundled airport table
  (`airports.py`, 254 airports) or the trip's place that day; the programme (`items` with a day, ideas without one,
  "Placer le…" instead of drag and drop); packing; expenses in minor units (split equal or exact, manual rates per
  currency kept on each expense), settlements; documents keeping only the last 4 characters of a number. Every change
  is one `Change` snapshot of the tables it touches, undone with `/undo/<token>` or the assistant's Undo (24 h).
- Logic (`logic.py`, no AI): day rows, next moments, phase and status, the trip check (overlaps, arrival before
  departure, missing zones, non-existent local times at a clock change, nights without a stay, double stays, airport
  changes and tight connections, activities during a journey, busy days, document validity, missing rates), budget,
  settle-up with the fewest transfers (zero-sum groups, then greedy).
- With the other apps, only through public actions: `links.py` keeps a trip's events in a chosen calendar (one
  all-day event, optionally one per flight or train) with the job `calendar` acting as the calendar's owner
  (`ctx.for_user`), started after each change; "Envoyer en tâches" keeps one task list per trip and person
  (`task_links`, no copies, ticks off what is no longer needed); "Créer une note" uses `notes__create_note` (the trip's
  dates and places, then room for notes).
- Hooks: Today card (key `trips`, order 140: the trip under way or starting within 60 days), the day's summary and
  agenda, "Needs you" (online check-in open, serious remarks of the check, starting tomorrow), reminders for everyone
  with access in their own time zone (check-in 24 h, flight 3 h, other departures 1 h before, check-out, the day before
  at 18:00, documents), recents, search, palette commands (`voyage Lisbonne du 10 au 14 décembre`, `dépense 45 € dîner`),
  27 actions for the assistant and Hermes (writes with Undo; `delete_trip`, `delete_booking`, `delete_item` ask first),
  Ask AI's context and per-page prompts (`trips.ask.*`).
- "Coller une confirmation" (`confirm.py`): the local model reads the pasted text into bookings; the code keeps a flight
  number, a reference or an airport code only when it appears in the text and maps names to the trip's travellers.
- No web access anywhere: maps are OpenStreetMap search links, rates are typed by hand.
