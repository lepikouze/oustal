# Calendar — changelog

## 1.5.2
- `hooks.attention` applies `_shown` (hidden labels, free/busy calendars) like the cards: an event of an unticked
  label no longer appears in "Needs you". The test only failed in the half hour before 23:00.

## 1.5.1
- Needs core API 1.11 (Oustal 0.5.7). Layouts switch on the page's width (`@container main`): short toolbar buttons
  below 980 px of page, the calendars column behind its button below 860 px (a drawer starting at `--page-left`, so it
  never covers the sidebar's rail).

## 1.5.0
- Needs core API 1.10 (Oustal 0.5.6). `ai_prompts` (`calendar/prompts.py`): the Ask AI panel's suggestions from the
  app's locales: `cal.ask.week` (day, week and schedule views, search, new event), `.month`, `.event` (with
  `.event_task`, "Prépare une tâche pour la veille", when Tasks is there), `.settings`.
- Ask AI's context on the calendar page: the view and the days shown (from `view` and `d`, else the person's view).

## 1.4.0
- "Repas" in "Also show" (when Meals is on the person's page): the meals planned in Meals show in every view (day,
  week, month, schedule) as all-day entries "Soir · Gratin" linking to the recipe or the menu. They are read through
  Meals' public action `meals__meals_between`, like the dated tasks: no event is created, nothing is synced to Google
  or CalDAV. The switch is per person and on by default.

## 1.3.0
- Needs core API 1.7 (Oustal 0.5.2), second migration (`accounts.last_attempt`).
- A change made here in a synced calendar (created, edited, moved, deleted — from a page, the assistant or the palette)
  is sent to Google or the CalDAV / iCloud server at once, by the `sync` job started in the background
  (`ctx.run_job`); a failure leaves the change marked and the next regular sync sends it (a server that is down is not
  called every minute). Changes made elsewhere are read every 5 minutes (Google) or 10 minutes (CalDAV, iCloud), ICS
  subscriptions every hour (`GOOGLE_EVERY_MINUTES`, `CALDAV_EVERY_MINUTES`, `ICS_EVERY_MINUTES`); the job runs every
  minute and only syncs what is due. One account is synced by one thread at a time ("Sync now" during a background
  sync waits, then has nothing left to send); a change made while it is being sent is sent by the next run.
- "Last synced" is the last sync that worked; a failing account also says when it last worked. The settings explain
  the new rhythm.
- The sync icon next to a synced calendar or a subscription in the side panel is a button for its owner: it syncs that
  account (or reads that subscription) now; with JavaScript the icon spins, the view reloads and a toast says
  "Synced" or the error. Its tooltip gives the last sync. Others see the badge only.
- Unticking a label hides the dated tasks with that label too (the Tasks app gives their tag ids), in every view;
  Today's "Coming up" hides events whose label is unticked, like "Schedule".
- `list_events` takes `tag` (a label name, any case or accents) and gives each event its label; the search page and
  the palette match label names too, and accents no longer matter in the words.
- Fix: late in the day, the week and day grids opened scrolled to their end, cutting the first hour label in half;
  they now stop on the last full hour they can reach.

## 1.2.0
- Needs core API 1.6.
- Accounts (Google, iCloud, CalDAV) sync every 30 minutes (ICS subscriptions every hour), and on "Sync now".
- The account page lists the person's connected calendar accounts and subscriptions with their status and last sync,
  linking to the calendar settings (core API 1.6 `account` hook).
- Sharing reads like Tasks and Notes: "Free/busy only", "Read", "Read and write"; a new shared calendar offers the role
  next to each person.

## 1.1.0
- Needs core API 1.5 (the assistant).
- Fix: in the week and day views the first hour label (07:00 when the grid opens) was clipped under the all-day row;
  the grid now opens on a full hour.
- AI actions: `delete_event` is marked destructive (the chat asks first); an event created by the assistant can be
  taken back with "Undo these changes"; Ask AI knows the event open on screen (`/e/<id>`).

## 1.0.0
- First version, needs core API 1.4 and the libraries icalendar, dateutil and holidays of the core
  image.
- Like the reference app: Day, Week, Month and Schedule views, side panel (mini month, My calendars with colours and
  tick boxes, New shared calendar, Share my calendar, Labels, Also show: Tasks, Holidays by country, Second time zone,
  Subscribe in your phone's calendar), toolbar (New event, Today, ‹ ›, Quick add, search, view switch).
- Events: all day or timed, place, notes, label (the core's tags, decision 13), reminders (at time, 5, 10, 30 min,
  1 hour, 1 day, 1 week); times stored in UTC with the event's time zone (Europe/Paris by default, the account's zone),
  shown in the person's zone with the other zone noted.
- Repeats (iCalendar RRULE): daily, weekly on a day, monthly on a day or on the Nth weekday, yearly, every weekday,
  custom (interval, days, end date or count); edit or delete "this event / this and following / all events"; clock
  changes keep the wall-clock time.
- Quick add in French and English (decision 1): "dentiste jeudi 10h", "dîner chez Paul samedi 20h-23h",
  "lunch with Sam fri 1pm for 90 min", "yoga tous les mardis 18h30", "vacances du 21 au 28 décembre", "@ place".
- Drag to move and resize in Day and Week, drag to another day in Month and in the all-day row, click or drag on the
  grid to create; "which events?" for a repeating one. Works without JavaScript (pages and forms).
- Sharing with other accounts (decision 12): free/busy only, see all details, make changes; shared calendars
  ("Family") where every member gets the reminders; a person's own calendar shared does not send its reminders.
  Access checked on the server everywhere.
- Sync, per person (Settings of the app): CalDAV (discovery, choose calendars, sync-collection tokens, else ctag +
  ETags), iCloud (CalDAV with an app-specific password), Google Calendar (OAuth set up once by the administrator,
  incremental sync with syncToken, 410 → full resync, token refresh); every 15 minutes through the core scheduler and
  on "Sync now", with the last sync and errors shown; read-only ICS subscriptions (every hour); passwords and tokens
  sealed by the core.
- **Conflict policy**: changes are read from the server first, then local changes sent. Changed on one side only: that
  side wins. Changed on both: the most recent change wins (time of the change here vs the server's LAST-MODIFIED /
  Google `updated`; a server without that time wins). Deleted on one side and changed on the other: the change wins
  (the event comes back). Writes carry the ETag last seen (If-Match / If-None-Match: *): on 412 the event is read again
  and the same rule decides. A calendar deleted on the server stays here as a local calendar (with a message); a
  refused password stops the account until fixed, nothing is deleted.
- Today: Schedule card (today, all day first, "until …", place) and Coming up (7 days), summary line, "Next at …",
  morning summary, "Needs you" for an event starting within 30 minutes and a stay of several days starting tomorrow;
  reminders through the core (inbox + Telegram), once per occurrence; recents; palette search and commands "rdv …",
  "événement …", "event …", "meeting …"; actions for the assistant (list events, find free slots, create, move,
  update, delete, calendars).
- Dated tasks shown through the Tasks app's public action `tasks__tasks_between` (Tasks 1.1.0), ticked through
  `tasks__complete_tasks`.
