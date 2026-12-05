"""The contract between the Oustal core and an app.

An app is a Python package shipped in a versioned archive with an ``oustal-app.toml`` manifest. Its entry point
(``entrypoint = "<package>:APP"``) is an :class:`AppSpec`. An app imports this module and nothing else from Oustal,
and never imports another app: that is what lets each app be updated on its own.

What an app can provide (every field is optional):

- ``router``: a FastAPI ``APIRouter`` with its pages and forms, mounted by the core under ``/apps/<id>``;
- ``tabs``, ``primary_action``, ``menu``: what the core draws in the app top bar;
- ``today``, ``today_sections``: cards for the Today page (and their names in Customise);
- ``day``: what the app adds to the head of Today and to the morning summary (summary line, progress, agenda,
  "At a glance" tiles);
- ``attention``: items for the "Needs you" banner of Today;
- ``commands``: "Create" entries and plain-language commands (French and English) of the Ctrl K palette;
- ``recent``: re-checks an item the app reported with ``ctx.record_open`` before "Pick up where you left off" shows it;
- ``ai_actions``: typed actions the assistant (and the UI) can call;
- ``search``: results for the global search;
- ``reminders``: reminders the core delivers through its notifications;
- ``badge``: a number shown next to the app in the sidebar when it is pinned;
- ``to_text``: a short readable text of the user's data, for the assistant;
- ``jobs``: periodic background work (synchronisation…), run by the core scheduler (core API 1.4);
- ``public_router``: a few routes served without sign-in under ``/apps/<id>/public/`` (a calendar feed…);
- ``ai_context``: what the item on screen is, for "Ask AI" (core API 1.5);
- ``ai_prompts``: the suggested prompts of the "Ask AI" panel for the page shown (core API 1.10).

Everything the core gives an app goes through :class:`AppContext`: the current user, the app's own SQLite database,
translations, rendering inside the shell, notifications and a small key/value state.
See ``docs/apps.md`` for a walk-through.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Optional

from starlette.requests import Request

# 1.1.0 (lot 1): today_sections, day, attention, commands, recent, ctx.record_open; TodayCard.key, CardLine.check.
# 1.2.0 (lot 2): ctx.people() (the other accounts, for sharing), Person; oustal_sdk.when reads repeats, parts of the day,
#                "next week", "le 15", "en mars"…; the page script API window.oustal (toast with an action, sendJSON).
# 1.3.0 (lot 3): tags common to every app and personal to each account (decision 13): Tag, TAG_COLORS, ctx.tags(),
#                ctx.tag_create/tag_update/tag_delete; another app's public actions: ctx.actions(), ctx.call_action().
# 1.4.0 (lot 4): periodic jobs run by the core scheduler (Job, AppSpec.jobs); secrets sealed with the core's key
#                (ctx.seal/unseal); ctx.public_url(); routes served without sign-in (AppSpec.public_router, under
#                /apps/<id>/public/); the manifest's ``libraries`` (import names the core image must provide).
# 1.5.0 (lot 5): the assistant: ctx.ai() / ctx.ai_available() (a short completion from the local model, through the
#                core's single inference queue), AIError; AIAction.destructive (the chat asks before running it) and
#                AIAction.undo ("Undo these changes"); AppSpec.ai_context (what the item on screen is, for Ask AI);
#                the page script API window.oustal.askAI(text).
# 1.6.0 (lot 5.1): AppSpec.account (entries of the account page's "Connected accounts": AccountEntry); an app's
#                share roles stay its own (Tasks and Notes: "read" / "write").
# 1.7.0 (0.5.2): ctx.run_job(name) starts one of the app's jobs now, in the background (a calendar change is sent to
#                its server at once instead of waiting for the next sync).
# 1.8.0 (0.5.3): ctx.for_user(user_id) in a context without a user (a job): the context of one account (its language,
#                time zone, model and usage for ctx.ai); ctx.ai(..., background=True) waits behind everything else in
#                the inference queue; Day.headlines (news titles the morning summary lists on a line of their own).
# 1.9.0 (0.5.4): the core image provides Pillow (``libraries = ["PIL"]``: re-encode pictures); a palette trigger may hold
#                "…" for the text in the middle ("ajoute … aux courses", "add … to shopping list").
# 1.10.0 (0.5.6): AppSpec.ai_prompts(ctx, path) -> [Prompt]: the app's own suggestions in the Ask AI panel, for the page
#                (and the item) shown; oustal_sdk.prompts(ctx, key) reads them from the app's locales.
# 1.11.0 (0.5.7): the page area is a size container named ``main``: an app lays its page out with
#                ``@container main (...)`` from the room it really has (the sidebar and the Ask AI panel share the
#                window), and keeps a fixed layer (a sheet, a drawer) to the page with ``var(--page-left)`` /
#                ``var(--page-right)``. No Python change.
# 1.12.0 (0.5.9): ctx.files_dir() (a folder of the app's own for files kept on disk: invoices, manuals, plans) and
#                ctx.ai(..., images=[...]) (pictures given to a model that reads them); the request body limit of an
#                app rises from 20 to 32 MB, so a 25 MB file fits in a form.
API_VERSION = "1.12.0"

# The ten colours a tag can take (Rust, Amber, Olive, Green, Teal, Blue, Violet, Purple, Rose, Stone). A tag without a
# colour of its own gets one picked steadily from its name. Pages draw them with the core classes ``o-tagc-<tone>``.
TAG_COLORS = ["#c2410c", "#b45309", "#4d7c0f", "#047857", "#0e7490", "#1d4ed8", "#6d28d9", "#a21caf", "#be123c", "#57534e"]

__all__ = [
    "API_VERSION", "AppSpec", "AppContext", "User", "Tab", "PrimaryAction", "MenuItem", "TodayCard", "CardLine",
    "AIAction", "SearchResult", "Reminder", "context", "TodaySection", "Day", "AgendaItem", "GlanceTile", "Attention",
    "Command", "CommandResult", "RecentItem", "Person", "Tag", "TAG_COLORS", "Job", "AIError", "AccountEntry",
    "Prompt", "prompts",
]


class AIError(Exception):
    """``ctx.ai()`` could not answer: no model server set up, the model is busy for too long, or it failed. ``str(exc)``
    is a short reason for logs; show the person a message of the app's own."""


@dataclass(frozen=True)
class User:
    """The signed-in person, as an app sees it."""
    id: int
    username: str
    name: str
    lang: str = "fr"
    role: str = "member"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


@dataclass(frozen=True)
class Person:
    """Another account of this Oustal, as an app may show it when sharing (decision 12)."""
    id: int
    username: str
    name: str
    initials: str = ""


@dataclass(frozen=True)
class Tag:
    """A tag of the current account (decision 13: tags are common to every app and personal to each account).

    The core keeps the tags (name, colour); an app keeps which of its items carry which tag ids, so a rename or a new
    colour shows everywhere at once. ``tone`` (0–9) is the index of the colour in :data:`TAG_COLORS`: draw a tag with
    the core class ``o-tagc-<tone>`` (it sets ``--tag``), never with an inline style."""
    id: int
    name: str
    color: str = ""
    tone: int = 0


@dataclass
class Tab:
    """A tab under the app top bar. ``label`` is a translation key of the app (or plain text)."""
    key: str
    label: str
    icon: str = ""
    path: str = "/"


@dataclass
class PrimaryAction:
    """The filled button of the app top bar (hidden on narrow screens)."""
    label: str
    icon: str = "plus"
    path: str = "/"


@dataclass
class MenuItem:
    """An entry of the ⋯ menu of the app top bar."""
    label: str
    icon: str = ""
    path: str = "/"


@dataclass
class CardLine:
    """A row of a Today card. ``check`` is an app path the core POSTs to (with the CSRF header) when the round box
    in front of the row is ticked; the route may answer ``{"message": "..."}``, shown as a toast. ``level="danger"``
    draws the detail in red (overdue)."""
    text: str
    detail: str = ""
    link: str = ""
    check: str = ""
    done: bool = False
    level: str = ""


@dataclass
class TodayCard:
    """A card on the Today page. Links are relative to the app (``/`` is the app home) unless they start with ``http``."""
    title: str
    icon: str = ""
    link: str = "/"
    link_label: str = ""
    lines: list[CardLine] = field(default_factory=list)
    count: Optional[int] = None
    level: str = ""              # "", "info", "warn" or "danger"
    empty: str = ""              # text shown when there are no lines
    key: str = ""                # the TodaySection this card fills ("" = the app's first one)
    more: int = 0                # "and N more" under the lines


@dataclass
class TodaySection:
    """A card an app can put on Today, listed in Customise even when it is empty. ``label`` is a translation key of
    the app. ``order`` places it in the default grid order (lower first; Schedule 10, Tasks 70, Notes 80…, see
    docs/apps.md). An app with a ``today`` hook and no section gets one named after the app."""
    key: str
    label: str
    order: int = 500


@dataclass
class AgendaItem:
    """Something at a set time today (``at`` timezone-aware), or all day (``at=None``). Feeds "Next at …" on Today
    and "First up" in the morning summary. ``due`` marks something due now ("Due now: …")."""
    title: str
    at: Optional[datetime] = None
    end: Optional[datetime] = None
    link: str = "/"
    done: bool = False
    due: bool = False


@dataclass
class GlanceTile:
    """A figure of the "At a glance" row: ``label``, big ``value``, small ``sub``; ``pct`` draws a bar (0–100)."""
    label: str
    value: str
    sub: str = ""
    link: str = "/"
    pct: Optional[float] = None
    over: bool = False


@dataclass
class Day:
    """What an app adds to the day, read by the head of Today and by the morning summary (no AI involved).

    - ``summary``: short phrases joined with " · " ("2 tasks due") — Today's summary line and the summary title;
    - ``done`` / ``total``: the app's share of the progress ring;
    - ``agenda``: today's timed (or all-day) things;
    - ``highlights``: names worth listing in the morning summary when nothing is timed (task titles…);
    - ``tiles``: "At a glance" figures;
    - ``headlines`` (core API 1.8): news titles; the morning summary lists the first three on a line of their own
      (after the day's first item), never mixed with the highlights.
    """
    summary: list[str] = field(default_factory=list)
    done: int = 0
    total: int = 0
    agenda: list[AgendaItem] = field(default_factory=list)
    highlights: list[str] = field(default_factory=list)
    tiles: list[GlanceTile] = field(default_factory=list)
    headlines: list[str] = field(default_factory=list)


@dataclass
class Attention:
    """An item of the "Needs you" banner. ``level``: "danger", "warn" or "info". ``card`` names the TodaySection it is
    about: Today scrolls to that card when it is on the page, else opens ``link``. Within a level, lower ``priority``
    comes first (10 due now, 20 overdue, 30 due today, 50 anything else)."""
    title: str
    detail: str = ""
    level: str = "info"
    link: str = "/"
    icon: str = ""
    card: str = ""
    priority: int = 50
    key: str = ""


@dataclass
class CommandResult:
    """What a command did: a short message for the toast and the page that shows the result (app path)."""
    message: str
    link: str = ""


@dataclass
class Command:
    """A "Create" entry of the Ctrl K palette, and the plain-language command that does the same thing.

    - ``triggers``: words that start the command, per language (``{"fr": ["tâche"], "en": ["task", "add task"]}``).
      "tâche acheter du pain demain" runs the command with the text "acheter du pain demain"; a command said with
      one of its triggers is preselected (Enter does it). Both languages are always understood; case and accents
      do not matter. Core API 1.9: "…" stands for the text in the middle of a trigger ("ajoute … aux courses": "ajoute
      du lait aux courses" runs it with "du lait").
    - ``guess(ctx, text) -> bool``: free text that looks like this command (offered as a suggestion, never
      preselected), e.g. text holding a date.
    - ``preview(ctx, text)``: the row shown before doing it, a title or ``(title, detail)``
      (``('Add task "buy bread"', "Due tomorrow")``).
    - ``run(ctx, text) -> CommandResult``: does it. Without ``run``, the palette opens ``link`` (app path).
    - ``words``: extra keywords per language that bring up the Create entry while typing ("todo", "rappel"…).
    - ``needs_text``: from the Create list, True puts the first trigger in the box; False runs (or opens) at once.
    ``label`` and ``hint`` are translation keys of the app.
    """
    name: str
    label: str
    hint: str = ""
    icon: str = ""
    triggers: dict = field(default_factory=dict)
    words: dict = field(default_factory=dict)
    guess: Optional[Callable[["AppContext", str], bool]] = None
    preview: Optional[Callable[["AppContext", str], Any]] = None
    run: Optional[Callable[["AppContext", str], CommandResult]] = None
    link: str = ""
    needs_text: bool = True


@dataclass
class RecentItem:
    """The current state of an item reported with ``ctx.record_open``, as "Pick up where you left off" shows it."""
    title: str
    link: str = "/"
    detail: str = ""
    icon: str = ""


@dataclass
class AIAction:
    """An action the assistant can call (named ``<app>__<name>`` for the model).

    ``parameters`` is a JSON schema of an object (``{"type": "object", "properties": {...}, "required": [...]}``).
    ``run(ctx, **args)`` returns a JSON-serialisable result. Set ``writes`` when the action changes data.

    Core API 1.5: ``destructive=True`` makes the chat ask the person before running it (deleting…; the core also asks
    for any action whose name starts with ``delete``/``remove`` and for bulk changes: a list of more than 5 items, or
    ``overdue``/``all`` set to true). ``undo(ctx, args, result)`` takes back what one call did: when every change of an
    answer has one, the chat offers "Undo these changes" (decision 4).
    """
    name: str
    description: str
    run: Callable[..., Any]
    parameters: dict = field(default_factory=lambda: {"type": "object", "properties": {}})
    writes: bool = False
    destructive: bool = False
    undo: Optional[Callable[..., Any]] = None


@dataclass
class SearchResult:
    title: str
    link: str = "/"
    detail: str = ""
    icon: str = ""


@dataclass
class Reminder:
    """A reminder due at ``at`` (timezone-aware). ``key`` must be stable for one occurrence: it is delivered once."""
    key: str
    title: str
    at: datetime
    body: str = ""
    link: str = "/"


@dataclass
class AccountEntry:
    """A service the person connected in an app (core API 1.6), listed on their account page under "Connected accounts":
    ``title`` ("Google · claire@gmail.com"), ``kind`` (a short word: "Google", "iCloud", "CalDAV", "ICS"), ``status``
    ("ok", "error" or "warn") with ``detail`` (the error, or what is synced), ``last_sync`` (a timestamp or None),
    ``link`` (an app path where it is managed) and a Lucide ``icon``."""
    title: str
    kind: str = ""
    status: str = "ok"
    detail: str = ""
    last_sync: Optional[float] = None
    link: str = "/"
    icon: str = "link"


@dataclass
class Job:
    """Periodic background work (core API 1.4): ``run(ctx)`` every ``every`` minutes (1 at least), called by the core
    scheduler in a worker thread with a context **without a user** (``ctx.user`` is None: the job goes through its own
    rows and sends notifications with ``ctx.notify(..., user_id=…)``). A run never overlaps the previous one of the
    same job; an exception is logged and the next run happens as planned. The first run comes about a minute after
    the process starts. Keep what has to survive a restart in the app's database (last sync time…).
    Since core API 1.7, ``ctx.run_job(name)`` starts a job at once (in the background), outside its schedule."""
    name: str
    run: Callable[["AppContext"], Any]
    every: int = 15


@dataclass(frozen=True)
class Prompt:
    """A suggestion of the Ask AI panel (core API 1.10). ``label`` is what the button shows; ``text`` what is sent to
    the assistant (the label when empty), so a short label can carry a precise request ("Planifier ma journée" sends
    "Planifie ma journée : mets les tâches…"). ``fill=True`` puts ``text`` in the message box instead of sending it,
    for a request the person completes ("Trouve une recette avec "). Write both in the person's language."""
    label: str
    text: str = ""
    fill: bool = False

    @property
    def message(self) -> str:
        return self.text or self.label


def prompts(ctx: "AppContext", key: str, **kw) -> list:
    """The prompts kept under ``key`` in the app's locales (core API 1.10): a list whose entries are either a string
    (shown and sent as is) or ``{"label": …, "send": …}`` (shown / sent) or ``{"label": …, "fill": …}`` (shown / put in
    the message box). ``{name}`` placeholders are filled from ``kw``. A missing key gives []."""
    value = ctx.t(key)
    if not isinstance(value, list):
        return []

    def fmt(text):
        try:
            return str(text).format(**kw) if kw else str(text)
        except (KeyError, IndexError, ValueError):
            return str(text)

    out = []
    for entry in value:
        if isinstance(entry, str) and entry.strip():
            out.append(Prompt(fmt(entry)))
        elif isinstance(entry, dict) and str(entry.get("label") or "").strip():
            if entry.get("fill"):
                out.append(Prompt(fmt(entry["label"]), fmt(entry["fill"]), fill=True))
            else:
                out.append(Prompt(fmt(entry["label"]), fmt(entry.get("send") or "")))
    return out


@dataclass
class AppSpec:
    router: Any = None
    tabs: list[Tab] = field(default_factory=list)
    primary_action: Optional[PrimaryAction] = None
    menu: list[MenuItem] = field(default_factory=list)
    today: Optional[Callable[["AppContext"], Any]] = None          # TodayCard, a list of them, or None
    today_sections: list[TodaySection] = field(default_factory=list)
    day: Optional[Callable[["AppContext"], Optional[Day]]] = None
    attention: Optional[Callable[["AppContext"], list[Attention]]] = None
    commands: list[Command] = field(default_factory=list)
    recent: Optional[Callable[["AppContext", str, str], Optional[RecentItem]]] = None
    ai_actions: list[AIAction] = field(default_factory=list)
    ai_brief: str = ""
    search: Optional[Callable[["AppContext", str], list[SearchResult]]] = None
    reminders: Optional[Callable[["AppContext", datetime, datetime], list[Reminder]]] = None
    badge: Optional[Callable[["AppContext"], Optional[int]]] = None
    to_text: Optional[Callable[["AppContext"], str]] = None
    jobs: list[Job] = field(default_factory=list)
    # Routes served WITHOUT sign-in or CSRF check under /apps/<id>/public/… (core API 1.4): only for links that must
    # work outside a browser session (a calendar subscription read by a phone…). Check a secret token in the path.
    public_router: Any = None
    # Core API 1.5: what the person is looking at, for "Ask AI" opened from a page of the app: ``ai_context(ctx, path)``
    # gets the app path shown (``/n/42``, ``/?task=7``) and returns a short text about that item (or "").
    ai_context: Optional[Callable[["AppContext", str], str]] = None
    # Core API 1.6: the person's connected services in this app, for the account page: ``account(ctx) -> [AccountEntry]``.
    account: Optional[Callable[["AppContext"], list[AccountEntry]]] = None
    # Core API 1.10: the suggestions of the Ask AI panel on a page of the app: ``ai_prompts(ctx, path) -> [Prompt]`` gets
    # the app path shown (``/plan``, ``/r/12``, ``/?task=7``) and returns up to 6 prompts for that page or item (the
    # panel shows the first 6). None, or an empty list, gives the core's generic ones.
    ai_prompts: Optional[Callable[["AppContext", str], list]] = None


class AppContext:
    """What the core gives an app for one call. Built by the core; apps only use it.

    Attributes: ``app_id``, ``app_version``, ``user`` (:class:`User` or None for background work), ``lang``,
    ``request`` (None outside an HTTP request).
    """

    app_id: str
    app_version: str
    user: Optional[User]
    lang: str
    request: Any

    @property
    def db(self) -> sqlite3.Connection:
        """Connection to this app's own database (``/data/app-data/<id>.sqlite``). Rows are dicts-like (``sqlite3.Row``).
        Autocommit is off: use ``with ctx.db:`` to commit a group of writes."""
        raise NotImplementedError

    def now(self) -> datetime:
        """Current time, timezone-aware, in the user's timezone."""
        raise NotImplementedError

    def t(self, key: str, **kw) -> str:
        """Translate a key of the app (``locales/<lang>.json``), falling back to the core texts, then to the key."""
        raise NotImplementedError

    def url(self, path: str = "/") -> str:
        """Absolute path of a page of this app: ``ctx.url("/edit")`` gives ``/apps/<id>/edit``."""
        raise NotImplementedError

    def render(self, template: str, status_code: int = 200, **variables):
        """Render ``templates/<template>`` of the app inside the Oustal shell (needs a request)."""
        raise NotImplementedError

    def notify(self, title: str, body: str = "", link: str = "", user_id: Optional[int] = None) -> None:
        """Send a notification (inbox + Telegram when set up) to the current user, or to ``user_id``."""
        raise NotImplementedError

    def get_state(self, key: str, default: Any = None, shared: bool = False) -> Any:
        """Small JSON value kept by the core for this app: per user, or for everyone with ``shared=True``."""
        raise NotImplementedError

    def set_state(self, key: str, value: Any, shared: bool = False) -> None:
        raise NotImplementedError

    def record_open(self, kind: str, entity_id: str, title: str, link: str = "/", detail: str = "") -> None:
        """Tell the core the user just opened an item (a note, a list…), for "Pick up where you left off" on Today.
        Before showing it again the core calls the app's ``recent(ctx, kind, entity_id)`` hook (when there is one):
        it returns the current :class:`RecentItem`, or None when the item is gone or no longer readable by the user."""
        raise NotImplementedError

    def people(self, include_self: bool = False) -> list:
        """The active accounts of this Oustal (:class:`Person`, by name), without the current user unless
        ``include_self``. What sharing offers (decision 12); an app keeps user ids and checks access itself."""
        raise NotImplementedError

    # --- Tags (core API 1.3) -------------------------------------------------------------------------------------------
    def tags(self) -> list:
        """The current account's tags (:class:`Tag`), sorted by name (case-insensitive)."""
        raise NotImplementedError

    def tag_create(self, name: str, color: str = "") -> "Tag":
        """The tag called ``name`` (1–40 characters, a leading ``#`` dropped), created when the account has none by
        that name (case-insensitive). ``color`` is one of :data:`TAG_COLORS` (else none). Raises ValueError."""
        raise NotImplementedError

    def tag_update(self, tag_id: int, name: Optional[str] = None, color: Optional[str] = None) -> "Tag":
        """Rename or recolour one of the account's tags (everywhere it is used). Raises KeyError when it is not one of
        the account's tags, ValueError when the name is empty, too long or already taken."""
        raise NotImplementedError

    def tag_delete(self, tag_id: int) -> None:
        """Delete one of the account's tags. Apps drop their own references to ids that no longer exist."""
        raise NotImplementedError

    # --- Other apps' actions (core API 1.3) -----------------------------------------------------------------------------
    def actions(self) -> list:
        """Names (``<app>__<action>``) of the actions this person can call: the ``ai_actions`` of the apps on their
        Apps page. Lets an app offer something only when the app that does it is there (e.g. "Turn into tasks")."""
        raise NotImplementedError

    def call_action(self, name: str, **args) -> Any:
        """Run another app's public action as the current person, with the same checks as the assistant: the app
        must be on their page (else KeyError) and the arguments must match the action's schema (else ValueError).
        This is the only way an app reaches another one; it never imports it."""
        raise NotImplementedError

    # --- Core API 1.4 ---------------------------------------------------------------------------------------------------
    def seal(self, value: str) -> str:
        """Encrypt a secret (a password, an OAuth token…) with the core's key before the app stores it in its own
        database. Each app has its own derived key: another app cannot unseal it. Empty text gives empty text."""
        raise NotImplementedError

    def unseal(self, value: str) -> str:
        """The secret sealed by :meth:`seal`, or "" when it cannot be read (the core's key changed: ask again)."""
        raise NotImplementedError

    def public_url(self, path: str = "/") -> str:
        """Absolute address of a page of this app (``https://home.example.org/apps/<id>/path``), from the public URL
        set in Settings (or the request's address): for OAuth redirect addresses and links read outside Oustal."""
        raise NotImplementedError

    # --- Core API 1.5 ---------------------------------------------------------------------------------------------------
    def ai_available(self) -> bool:
        """True when a local model server is set up (``ctx.ai`` can answer)."""
        raise NotImplementedError

    def ai(self, prompt: str, system: str = "", max_tokens: int = 400, timeout: float = 90, background: bool = False,
           images: Optional[list] = None) -> str:
        """A short answer of the local model (the person's default local model, else the server's), waiting its turn in
        the core's single inference queue. Raises :class:`AIError` when it cannot answer within ``timeout`` seconds.
        For small helpers ("Suggest a title"); the tokens count in the person's usage.
        Core API 1.8: ``background=True`` for work nobody is waiting for (summaries made by a job): the request is
        served after every interactive one and after AI tasks.
        Core API 1.12: ``images`` — pictures (JPEG or PNG bytes, 4 at most, 8 MB each at most) sent with the prompt to
        a model that reads images (Gemma 4, Qwen-VL, Claude, Gemini…). Reduce them first (about 1600 px is plenty). A
        model that does not read images fails or answers without them: check what comes back. ValueError for anything
        else than JPEG / PNG bytes."""
        raise NotImplementedError

    # --- Core API 1.12 --------------------------------------------------------------------------------------------------
    def files_dir(self):
        """The app's own folder for files kept on disk (``/data/app-data/<id>/files/``, a ``pathlib.Path``), created when
        first asked. Backed up with the rest of ``/data``; kept when the app is uninstalled, like its database. A rollback
        puts the database back but not this folder: write each file once under a new random name, never overwrite one,
        keep its name in the database, and remove files no row refers to only after a delay (an undo, a rollback may
        bring a row back). Check access yourself before serving a file."""
        raise NotImplementedError

    # --- Core API 1.7 ---------------------------------------------------------------------------------------------------
    def run_job(self, name: str) -> bool:
        """Start the app's job ``name`` now, in the core's worker pool, without waiting for its schedule, and return at
        once (the request is never held up). Runs never overlap: when the job is already running, it runs once more
        right after, so a change made during a run is not missed, and several calls meanwhile still give one more run.
        The job gets the usual context without a user and does not know why it runs: it looks at its own rows (what
        is left to send…). Returns False when the app has no job of that name. The regular schedule is unchanged."""
        raise NotImplementedError

    # --- Core API 1.8 ---------------------------------------------------------------------------------------------------
    def for_user(self, user_id: int) -> Optional["AppContext"]:
        """In a context without a user (a job), the context of the active account ``user_id``: its language
        (``ctx.t``, ``ctx.lang``), its time zone (``ctx.now()``), its tags, its per-user state, and its model and usage
        for ``ctx.ai``. None when there is no such active account. Raises ValueError in a context that already has a
        user (a request never acts as someone else). The context is closed with the one that made it; it can also be
        used in a ``with`` block."""
        raise NotImplementedError

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        close = getattr(self, "close", None)
        if close:
            close()

    def check_csrf(self, token: Optional[str]) -> bool:
        """The core already checks the CSRF token of every non-GET request before it reaches the app; this lets an
        app check a token it received some other way."""
        raise NotImplementedError

    def csrf_token(self) -> str:
        """Token to put in the ``_csrf`` field of the app's forms (also available as ``csrf`` in templates)."""
        raise NotImplementedError


def context(request: Request) -> AppContext:
    """FastAPI dependency giving the :class:`AppContext` of the current request::

        @router.get("/")
        def home(ctx: AppContext = Depends(context)):
            return ctx.render("index.html")
    """
    factory = request.scope.get("oustal.context")
    if factory is None:
        raise RuntimeError("this route is not served through the Oustal core")
    ctx = factory(request)
    try:
        yield ctx
    finally:
        close = getattr(ctx, "close", None)
        if close:
            close()
