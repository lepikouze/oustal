# Tasks & reminders — changelog

## 1.5.0
- Needs core API 1.10 (Oustal 0.5.6). `ai_prompts` (`tasks/prompts.py`): the Ask AI panel's suggestions per page from
  the app's locales (`tasks.ask.today`, `.upcoming`, `.lists`, `.list`, `.high`, `.done`, `.task` for `?task=<id>` or
  `/t/<id>`).
- "Planifier ma journée" left the Today page (the button and its page-script handler; it showed above 2 tasks): it
  is the first prompt of Today in the panel and sends the same request. `tasks.plan_day*` keys removed.
- `agenda` takes `done_since` (YYYY-MM-DD): the tasks ticked off since that day (the completion log, repeats included),
  for "Qu'ai-je fait cette semaine ?".
- Ask AI's context on a list (`/lists/<id>`): its name and open tasks with their ids.

## 1.4.0
- `find_tasks` takes `tag` (a tag name; case, accents, a leading "#" or a plural "s" do not matter) and gives each
  task its tags; an unknown tag says so and lists the person's tags.
- The keyword search (the app's and the palette's) matches tag names without minding accents, as well as titles and
  notes; "#tag" works; the palette shows a task's tags.
- `tasks_between` gives each task the person's own tag ids and names (the Calendar hides a task whose label is
  unticked).

## 1.3.0
- Sharing: each person a list is shared with reads only ("Lecture") or reads and writes ("Lecture et écriture", the
  default; existing shares keep writing). A read-only member sees the list and its tasks with no edit control (no quick
  add, tick box, drag, editor fields, delete); every change is refused on the server (pages, actions, AI actions and MCP,
  palette commands — "#list" never picks a read-only list —, Today's tick boxes, undo).
- Tags are the core's tags (decision 13), personal to each account like Notes' labels: the editor picks among the
  person's tags (colours shared with every app) or creates one; quick add "#tag", the assistant's `tags` and the search
  use them. The text tags of 1.2 are turned into core tags the first time each person opens the app (members of a
  shared list get them as their own); the old column is no longer read.

## 1.2.0
- Needs core API 1.5 (lot 5 of Oustal v3: the assistant).
- "Plan my day" on Today when more than two tasks are due or overdue: opens Ask AI with the request.
- AI actions: `delete_tasks` is marked destructive (the chat asks first); every changing action can be taken back
  ("Undo these changes": added tasks are removed, the others go back with the app's own undo).
- Ask AI knows the task open on screen (`?task=<id>`).

## 1.1.0
- New public action `tasks_between` (tasks due between two days, with their list and colour): the assistant can read a
  week at once and the Calendar app shows dated tasks through it (core API `ctx.call_action`), without importing Tasks.

## 1.0.0
- First version, needs core API 1.2 (lot 2 of Oustal v3) (published by the apps workflow from the v3 branch).
- Tabs Today (progress ring, overdue with "Move all to today", done today), Upcoming (today + 14 days, then by month,
  then no date; "+" on each day; drag a task onto another day), Lists (search, High priority, Completed log, lists in
  your order with drag and drop, manual order inside a list, clear completed) and Settings.
- Quick add in French and English with a live preview: day, time, parts of the day, repeats, `#list`, `@tag`,
  `!`/`!!`/`!!!`; defaults from where you type (Today, a list, a day of Upcoming). "New task" sheet on every tab.
- Task dialog: notes, day and time, reminders (at the time or before), repeat (every N days / weeks on chosen days /
  months on a day / years, from completion, end date), priority, list, tags, steps; saved as you go; Undo after
  ticking, moving or deleting.
- Lists with an icon and a colour, shared with other accounts of Oustal (they see, add, tick and get the reminders;
  only the owner renames, shares or deletes; members can leave).
- Reminders delivered by the core (inbox + Telegram), once per occurrence; repeats move to their next occurrence.
- Today card with tick boxes, summary line, progress, agenda, "At a glance" tile, "Needs you" for overdue tasks,
  morning summary contribution, recents, sidebar badge (due today and overdue), palette search, palette commands
  "tâche …" / "task …" and "rappelle-moi …" / "remind me …", AI actions for the assistant (lot 5).
