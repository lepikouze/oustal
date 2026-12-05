"""AI Task (decision 16): things the AI does for a person on a schedule, and the library of saved prompts and commands.

**Tasks.** A task has a prompt, a model (a local model or Mon Hermes), the apps whose data it may read (read-only
tools, run as its owner), a schedule (every N minutes, hourly, daily, weekly, monthly, in its own time zone) and a
notification mode. The core's background loop calls :meth:`AITasks.tick` every minute: a due task is claimed by moving
its ``next_run_at`` forward in the same UPDATE that checks the old value (two passes can never both claim it), and its
run is inserted with ``slot`` = the claimed time under a unique index, so a slot runs **once**. After downtime a task
runs once, not once per missed slot. Runs go through the single inference queue (background priority). A run that was
running when the process stopped is marked failed ("interrupted") and never replayed; a run still pending is started.
Each run's report is kept (30 per task); results reach the inbox and Telegram through ``notify()`` (decision 2).

**Library.** Prompts (text inserted with "/" in a chat) and commands (run an AI task, or call one of the apps' tools
with fixed arguments). Phrases typed as a whole chat message run their command (exact match once case, accents,
punctuation and polite words are ignored; two matches run nothing). Every run is logged in History.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .. import accounts, i18n, notify
from ..db import all_, one
from . import providers, markdown, store, tools as tools_mod
from .client import CancelToken
from .queue import BACKGROUND

log = logging.getLogger("oustal.aitasks")
MAX_TASKS = 25
RETENTION = 30
CLAIM_LIMIT = 25
FREQUENCIES = ("minutes", "hourly", "daily", "weekly", "monthly")
INTERVALS = (5, 10, 15, 30, 45, 60, 120, 240, 360, 720)
NOTIFY_MODES = ("failures", "changes", "every", "never")
TIMEZONES = ("Europe/Paris", "Europe/London", "Europe/Brussels", "Europe/Madrid", "Europe/Zurich", "America/Montreal",
             "America/New_York", "UTC")
MAX_ITEMS = 300
WARNING_PATTERNS = re.compile(
    r"(no results were found|unable to retrieve|i don't have access|i do not have access|couldn't find any|could not find any|"
    r"aucun résultat|impossible de récupérer|je n'ai pas accès|je ne peux pas accéder|pas trouvé de)", re.I)
POLITE = {"fr": ["s'il te plait", "s'il vous plait", "stp", "svp", "merci", "oustal", "hey", "dis", "peux-tu", "peux tu", "pourrais-tu"],
          "en": ["please", "thanks", "thank you", "hey", "oustal", "can you", "could you"]}


class TaskError(ValueError):
    """Carries an i18n key."""


def _now():
    return time.time()


# --- Schedules -----------------------------------------------------------------------------------------------------------

def _tz(name):
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("Europe/Paris")


def compute_next(task, after: float) -> float:
    """The first slot strictly after ``after`` (UTC timestamp), computed in the task's time zone."""
    tz = _tz(task["timezone"])
    now = datetime.fromtimestamp(after, tz)
    freq = task["frequency"]
    minute = int(task.get("minute") or 0)
    hour = task.get("hour")
    hour = 7 if hour is None else int(hour)
    if freq == "minutes":
        n = max(5, min(720, int(task.get("interval_minutes") or 30)))
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        since = int((now - midnight).total_seconds() // 60)
        step = (since // n + 1) * n
        cand = midnight + timedelta(minutes=step)
        if cand.date() != midnight.date():
            cand = (midnight + timedelta(days=1)).replace(hour=0, minute=0)
        return _local(cand, tz)
    if freq == "hourly":
        cand = now.replace(minute=minute, second=0, microsecond=0)
        if cand <= now:
            cand += timedelta(hours=1)
        return cand.timestamp()
    if freq == "daily":
        for d in range(0, 3):
            cand = _at(now.date() + timedelta(days=d), hour, minute, tz)
            if cand > after:
                return cand
    if freq == "weekly":
        days = set(json.loads(task["weekdays"]) if isinstance(task.get("weekdays"), str) else task.get("weekdays") or [0]) or {0}
        for d in range(0, 15):
            day = now.date() + timedelta(days=d)
            if day.weekday() in days:
                cand = _at(day, hour, minute, tz)
                if cand > after:
                    return cand
    if freq == "monthly":
        dom = max(1, min(28, int(task.get("day_of_month") or 1)))
        y, m = now.year, now.month
        for _ in range(3):
            cand = _at(datetime(y, m, dom).date(), hour, minute, tz)
            if cand > after:
                return cand
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return after + 86400


def _at(day, hour, minute, tz) -> float:
    """The local time ``hour:minute`` on ``day`` (a time that does not exist on a DST day moves forward)."""
    naive = datetime(day.year, day.month, day.day, hour, minute)
    aware = naive.replace(tzinfo=tz)
    back = aware.astimezone(timezone.utc).astimezone(tz)
    if back.hour != hour or back.minute != minute:            # in the spring gap
        aware = (naive + timedelta(hours=1)).replace(tzinfo=tz)
    return aware.timestamp()


def _local(dt, tz):
    return dt.replace(tzinfo=None).replace(tzinfo=tz).timestamp()


def describe(task, t) -> str:
    tzname = task["timezone"]
    h = 7 if task.get("hour") is None else int(task["hour"])
    clock = f"{h:02d}:{int(task.get('minute') or 0):02d}"
    f = task["frequency"]
    if f == "minutes":
        n = int(task.get("interval_minutes") or 30)
        text = t("aitask.sched.minutes", n=n) if n < 60 else t("aitask.sched.hours", n=n // 60)
    elif f == "hourly":
        text = t("aitask.sched.hourly", m=f"{int(task.get('minute') or 0):02d}")
    elif f == "weekly":
        days = json.loads(task["weekdays"]) if isinstance(task.get("weekdays"), str) else task.get("weekdays") or [0]
        names = t("aitask.days.short")
        text = t("aitask.sched.weekly", days="/".join(names[d] for d in sorted(days) if 0 <= d < 7), time=clock)
    elif f == "monthly":
        text = t("aitask.sched.monthly", day=int(task.get("day_of_month") or 1), time=clock)
    else:
        text = t("aitask.sched.daily", time=clock)
    return f"{text} ({tzname})"


# --- Validation ----------------------------------------------------------------------------------------------------------

def clean_task(core, user, data, models):
    title = re.sub(r"\s+", " ", str(data.get("title") or "")).strip()[:120]
    prompt = str(data.get("prompt") or "").strip()[:20000]
    model = str(data.get("model") or "")
    if not title:
        raise TaskError("aitask.err.title")
    if not prompt:
        raise TaskError("aitask.err.prompt")
    if model not in models:
        raise TaskError("aitask.err.model")
    freq = str(data.get("frequency") or "daily")
    if freq not in FREQUENCIES:
        raise TaskError("aitask.err.schedule")
    try:
        hour, minute = 7, 0
        if data.get("time"):
            hh, mm = str(data["time"]).split(":")[:2]
            hour, minute = int(hh), int(mm)
        if freq == "hourly":
            minute = int(data.get("minute") or 0)
        interval = int(data.get("interval_minutes") or 30)
        dom = int(data.get("day_of_month") or 1)
        days = data.get("weekdays") or [0]
        if isinstance(days, str):
            days = [days]
        days = sorted({int(d) for d in days if str(d).strip() != ""})
    except (ValueError, TypeError):
        raise TaskError("aitask.err.schedule")
    if not (0 <= hour <= 23 and 0 <= minute <= 59) or interval not in INTERVALS or not 1 <= dom <= 28 or \
            not days or any(d < 0 or d > 6 for d in days):
        raise TaskError("aitask.err.schedule")
    tzname = str(data.get("timezone") or (user.get("settings") or {}).get("timezone") or "Europe/Paris")
    try:
        ZoneInfo(tzname)
    except Exception:
        raise TaskError("aitask.err.schedule")
    apps = data.get("apps") or []
    if isinstance(apps, str):
        apps = [apps]
    mine = set(core.host.user_app_ids(user))
    apps = sorted({a for a in apps if a in mine})
    notify_mode = str(data.get("notify_mode") or "failures")
    concurrency = str(data.get("concurrency") or "allow")
    if notify_mode not in NOTIFY_MODES or concurrency not in ("allow", "skip"):
        raise TaskError("aitask.err.schedule")
    return {"title": title, "prompt": prompt, "model": model, "apps": json.dumps(apps), "frequency": freq, "hour": hour,
            "minute": minute, "weekdays": json.dumps(days), "day_of_month": dom, "interval_minutes": interval,
            "timezone": tzname, "enabled": 1 if _truthy(data.get("enabled", True)) else 0, "notify_mode": notify_mode,
            "concurrency": concurrency}


def _truthy(v):
    return v is True or str(v).lower() in ("1", "true", "on", "yes")


def normalise(text, lang="fr") -> str:
    s = unicodedata.normalize("NFKD", (text or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^\w\s{}']", " ", s).replace("'", " ")
    s = re.sub(r"\s+", " ", s).strip()
    changed = True
    while changed and s:
        changed = False
        for code in ("fr", "en"):
            for word in POLITE[code]:
                w = normalise_plain(word)
                if s.startswith(w + " ") or s == w:
                    s = s[len(w):].strip()
                    changed = True
                if s.endswith(" " + w):
                    s = s[:-len(w)].strip()
                    changed = True
    return s


def normalise_plain(text):
    s = unicodedata.normalize("NFKD", (text or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^\w\s]", " ", s).replace("'", " ")
    return re.sub(r"\s+", " ", s).strip()


def phrase_pattern(phrase):
    """A phrase with ``{variables}`` as a regular expression on normalised text (a variable takes 1–4 words)."""
    norm = normalise(phrase)
    parts = re.split(r"(\{\w+\})", norm)
    rx = ""
    names = []
    for p in parts:
        m = re.fullmatch(r"\{(\w+)\}", p)
        if m:
            names.append(m.group(1))
            rx += rf"(?P<{m.group(1)}>\w+(?: \w+){{0,3}})"
        else:
            rx += re.escape(p)
    return re.compile("^" + rx + "$"), names


class AITasks:
    def __init__(self, core):
        self.core = core
        self.inflight: set[int] = set()
        self.lock = threading.Lock()
        self.wait = False                          # tests: run in the calling thread
        self._recovered = False

    # --- Models and apps a task may use ----------------------------------------------------------------------------------
    def models(self, user, t):
        """Models an AI task may use, and the one preselected (Settings → Models → Defaults, else the person's)."""
        choices, default = self.core.ai.choices(user)
        with self.core.db.tx() as conn:
            house = providers.canonical(self.core, conn, providers.defaults(conn)["tasks"])
        if house in [c["value"] for c in choices]:
            default = house
        return [{**c, "label": t("chat.model.hermes") if c["kind"] == "hermes" else c["label"]} for c in choices], default

    def apps(self, user, t):
        out = []
        for app_id in self.core.host.user_app_ids(user):
            loaded = self.core.host.loaded.get(app_id)
            if loaded is None:
                continue
            n = len([a for a in loaded.spec.ai_actions if not a.writes])
            if n:
                info = loaded.info(t.lang)
                out.append({"id": app_id, "name": info["name"], "icon": info["icon"], "tools": n})
        return out

    # --- Tasks -----------------------------------------------------------------------------------------------------------
    def list(self, user_id):
        with self.core.db.tx() as conn:
            return all_(conn, "SELECT * FROM ai_tasks WHERE user_id = ? ORDER BY lower(title), id", user_id)

    def get(self, user_id, task_id):
        with self.core.db.tx() as conn:
            row = one(conn, "SELECT * FROM ai_tasks WHERE id = ? AND user_id = ?", task_id, user_id)
        if not row:
            raise KeyError(task_id)
        return row

    def _canonical_model(self, data):
        """A bare model id (older forms and clients) becomes the reference of the provider offering it."""
        data = dict(data)
        if data.get("model"):
            with self.core.db.tx() as conn:
                data["model"] = providers.canonical(self.core, conn, str(data["model"]))
        return data

    def create(self, user, data, t):
        models = [m["value"] for m in self.models(user, t)[0]]
        data = self._canonical_model(data)
        values = clean_task(self.core, user, data, models)
        now = _now()
        with self.core.db.tx() as conn:
            n = one(conn, "SELECT COUNT(*) AS n FROM ai_tasks WHERE user_id = ?", user["id"])["n"]
            if n >= MAX_TASKS:
                raise TaskError("aitask.err.limit")
            values["next_run_at"] = compute_next(values, now)
            cols = ", ".join(values)
            cur = conn.execute(f"INSERT INTO ai_tasks(user_id, {cols}, created_at, updated_at) VALUES (?, {', '.join('?' * len(values))}, ?, ?)",
                               (user["id"], *values.values(), now, now))
            return cur.lastrowid

    def update(self, user, task_id, data, t):
        self.get(user["id"], task_id)
        models = [m["value"] for m in self.models(user, t)[0]]
        data = self._canonical_model(data)
        values = clean_task(self.core, user, data, models)
        values["next_run_at"] = compute_next(values, _now())
        values["updated_at"] = _now()
        with self.core.db.tx() as conn:
            conn.execute(f"UPDATE ai_tasks SET {', '.join(k + ' = ?' for k in values)} WHERE id = ? AND user_id = ?",
                         (*values.values(), task_id, user["id"]))

    def duplicate(self, user, task_id, t):
        task = self.get(user["id"], task_id)
        with self.core.db.tx() as conn:
            n = one(conn, "SELECT COUNT(*) AS n FROM ai_tasks WHERE user_id = ?", user["id"])["n"]
            if n >= MAX_TASKS:
                raise TaskError("aitask.err.limit")
        keep = {k: task[k] for k in ("prompt", "model", "apps", "frequency", "hour", "minute", "weekdays", "day_of_month",
                                     "interval_minutes", "timezone", "notify_mode", "concurrency", "retention_runs")}
        keep["title"] = (task["title"] + " " + t("aitask.copy_suffix"))[:120]
        keep["enabled"] = 0
        keep["next_run_at"] = compute_next(task, _now())
        now = _now()
        with self.core.db.tx() as conn:
            cur = conn.execute(f"INSERT INTO ai_tasks(user_id, {', '.join(keep)}, created_at, updated_at) VALUES (?, {', '.join('?' * len(keep))}, ?, ?)",
                               (user["id"], *keep.values(), now, now))
            return cur.lastrowid

    def delete(self, user_id, task_id):
        self.get(user_id, task_id)
        with self.core.db.tx() as conn:
            conn.execute("DELETE FROM ai_tasks WHERE id = ? AND user_id = ?", (task_id, user_id))

    def set_enabled(self, user_id, task_id, on):
        task = self.get(user_id, task_id)
        with self.core.db.tx() as conn:
            conn.execute("UPDATE ai_tasks SET enabled = ?, next_run_at = ?, updated_at = ? WHERE id = ?",
                         (1 if on else 0, compute_next(task, _now()), _now(), task_id))

    def runs(self, task_id, limit=50):
        with self.core.db.tx() as conn:
            rows = all_(conn, "SELECT * FROM ai_task_runs WHERE task_id = ? ORDER BY id DESC LIMIT ?", task_id, limit)
        for r in rows:
            r["tools"] = json.loads(r["tools"] or "[]")
        return rows

    def run(self, user_id, run_id):
        with self.core.db.tx() as conn:
            row = one(conn, "SELECT r.* FROM ai_task_runs r JOIN ai_tasks t ON t.id = r.task_id WHERE r.id = ? AND t.user_id = ?",
                      run_id, user_id)
        if not row:
            raise KeyError(run_id)
        row["tools"] = json.loads(row["tools"] or "[]")
        return row

    def delete_run(self, user_id, run_id):
        self.run(user_id, run_id)
        with self.core.db.tx() as conn:
            conn.execute("DELETE FROM ai_task_runs WHERE id = ?", (run_id,))

    def run_now(self, user_id, task_id, trigger="manual"):
        """A manual run ("Run now" is honoured even in skip mode). Returns the run id."""
        self.get(user_id, task_id)
        with self.core.db.tx() as conn:
            cur = conn.execute("INSERT INTO ai_task_runs(task_id, status, trigger, created_at) VALUES (?, 'pending', ?, ?)",
                               (task_id, trigger, _now()))
            rid = cur.lastrowid
        self._submit(rid)
        return rid

    # --- Scheduler ---------------------------------------------------------------------------------------------------------
    def recover(self):
        """At start: a run that was going when the process stopped is failed, never replayed (no doubled effects)."""
        t = i18n.Translator(self.core.config.default_lang)
        with self.core.db.tx() as conn:
            conn.execute("UPDATE ai_task_runs SET status = 'failed', error = ?, finished_at = ? WHERE status = 'running'",
                         (t("aitask.err.interrupted"), _now()))
        self._recovered = True

    def tick(self, now=None):
        """Claim due tasks (each slot once), then start pending runs. Called every minute."""
        if not self._recovered:
            self.recover()
        now = now or _now()
        with self.core.db.tx() as conn:
            due = all_(conn, "SELECT t.* FROM ai_tasks t JOIN users u ON u.id = t.user_id WHERE t.enabled = 1 AND u.active = 1 "
                             "AND t.next_run_at IS NOT NULL AND t.next_run_at <= ? ORDER BY t.next_run_at LIMIT ?", now, CLAIM_LIMIT)
        created = []
        for task in due:
            with self.core.db.tx() as conn:
                nxt = compute_next(task, now)
                claimed = conn.execute("UPDATE ai_tasks SET next_run_at = ? WHERE id = ? AND next_run_at = ?",
                                       (nxt, task["id"], task["next_run_at"])).rowcount
                if not claimed:
                    continue
                if task["concurrency"] == "skip" and one(conn, "SELECT 1 FROM ai_task_runs WHERE task_id = ? AND status IN ('pending', 'running')", task["id"]):
                    continue
                try:
                    cur = conn.execute("INSERT INTO ai_task_runs(task_id, status, trigger, slot, created_at) VALUES (?, 'pending', 'schedule', ?, ?)",
                                       (task["id"], task["next_run_at"], now))
                    created.append(cur.lastrowid)
                except Exception:          # the slot already has its run
                    continue
        with self.core.db.tx() as conn:
            pending = [r["id"] for r in all_(conn, "SELECT id FROM ai_task_runs WHERE status = 'pending' ORDER BY id")]
        for rid in pending:
            self._submit(rid)
        return created

    def _submit(self, rid):
        with self.lock:
            if rid in self.inflight:
                return
            self.inflight.add(rid)
        if self.wait or self.core.sync_notifications:
            self.execute(rid)
        else:
            threading.Thread(target=self.execute, args=(rid,), daemon=True, name=f"oustal-aitask-{rid}").start()

    # --- One run -------------------------------------------------------------------------------------------------------------
    def execute(self, rid):
        try:
            with self.core.db.tx() as conn:
                claimed = conn.execute("UPDATE ai_task_runs SET status = 'running', started_at = ? WHERE id = ? AND status = 'pending'",
                                       (_now(), rid)).rowcount
                run = one(conn, "SELECT * FROM ai_task_runs WHERE id = ?", rid)
                task = one(conn, "SELECT * FROM ai_tasks WHERE id = ?", run["task_id"]) if run else None
                user = accounts.get(conn, task["user_id"]) if task else None
            if not claimed or not task or not user:
                return
            t = i18n.Translator(i18n.pick(user, "", self.core.config.default_lang))
            status, output, error, records, usage, model = self._run_task(task, user, t)
            title = derive_title(output) if status in ("success", "warning") else ""
            with self.core.db.tx() as conn:
                conn.execute("UPDATE ai_task_runs SET status = ?, output = ?, error = ?, title = ?, tools = ?, prompt_tokens = ?, "
                             "completion_tokens = ?, model = ?, finished_at = ? WHERE id = ?",
                             (status, output, error, title, json.dumps(records, default=str), usage.get("prompt_tokens", 0),
                              usage.get("completion_tokens", 0), model, _now(), rid))
                prev = one(conn, "SELECT status, output FROM ai_task_runs WHERE task_id = ? AND id < ? AND status IN ('success', 'warning', 'failed') "
                                 "ORDER BY id DESC LIMIT 1", task["id"], rid)
                last_ok = one(conn, "SELECT output FROM ai_task_runs WHERE task_id = ? AND id < ? AND status = 'success' ORDER BY id DESC LIMIT 1",
                              task["id"], rid)
                failures = task["failures"] + 1 if status == "failed" else 0
                conn.execute("UPDATE ai_tasks SET last_run_at = ?, last_status = ?, failures = ? WHERE id = ?",
                             (_now(), status, failures, task["id"]))
                keep = max(1, int(task["retention_runs"] or RETENTION))
                conn.execute("DELETE FROM ai_task_runs WHERE task_id = ? AND id NOT IN (SELECT id FROM ai_task_runs WHERE task_id = ? "
                             "ORDER BY id DESC LIMIT ?)", (task["id"], task["id"], keep))
            self._notify(task, user, t, rid, status, output, prev, last_ok, failures)
        except Exception:
            log.exception("AI task run %s failed", rid)
            with self.core.db.tx() as conn:
                conn.execute("UPDATE ai_task_runs SET status = 'failed', error = 'internal error', finished_at = ? WHERE id = ? AND status = 'running'",
                             (_now(), rid))
        finally:
            with self.lock:
                self.inflight.discard(rid)

    def _run_task(self, task, user, t):
        """(status, output, error, tool records, usage, model)."""
        from .service import AIUnavailable
        try:
            target = self.core.ai.resolve(user, task["model"])
            with self.core.db.tx() as conn:
                wanted = providers.canonical(self.core, conn, task["model"])
            if target.ref != wanted:
                raise AIUnavailable("aitask.err.model_gone")
        except AIUnavailable as exc:
            return "failed", "", t(exc.args[0]), [], {}, task["model"]
        engine, model = ("hermes" if target.kind == "hermes" else "model"), target.label
        apps = json.loads(task["apps"] or "[]")
        tool_list = tools_mod.tools_for(self.core, user, apps=set(apps), read_only=True) if engine != "hermes" and apps else []
        system = self.system_prompt(user, task, t, tool_list, engine, target)
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": task["prompt"]}]
        result = self.core.ai.run_agent(user, target, msgs, tool_list, CancelToken(), lambda kind, data: None,
                                        confirm=None, priority=BACKGROUND, label=f"aitask:{task['id']}", t=t)
        output = re.sub(r"</?(tool_call|function_call|tool_response)[^>]*>", "", result["content"]).strip()
        if result["status"] != "done":
            return "failed", output, t(result["error"] or "chat.err.failed"), result["tools"], result["usage"], model
        if not output:
            return "failed", "", t("aitask.err.empty"), result["tools"], result["usage"], model
        status = "warning" if is_empty_handed(output) else "success"
        return status, output, "", result["tools"], result["usage"], model

    def system_prompt(self, user, task, t, tool_list, engine, target=None):
        lang = "French" if t.lang == "fr" else "English"
        extra = ("You run an automation: no person is watching. Do exactly what the instruction asks, with no preamble and no "
                 "closing remarks. Write a Markdown report readable in under a minute: a '# ' title, a one or two sentence "
                 "summary, '## ' sections, a table only for structured data. Write in " + lang + ". ")
        extra += ("Read-only tools give you the person's data: call them to get it, never invent." if tool_list else
                  "You have no tools: work from the instruction only.")
        return self.core.ai.system_prompt(user, t, tool_list=tool_list, engine=engine, extra=extra, target=target)

    def _notify(self, task, user, t, rid, status, output, prev, last_ok, failures):
        mode = task["notify_mode"]
        link = f"/ai-task/{task['id']}?run={rid}"
        name = task["title"]
        if status == "failed" and failures == 3:
            notify.notify(self.core, user["id"], t("aitask.notif.repeated"), t("aitask.notif.repeated.body", title=name), link)
            return
        if mode == "never":
            return
        send = mode == "every"
        if mode == "failures":
            send = status in ("failed", "warning") or prev is None or (status == "success" and prev and prev["status"] == "failed")
        elif mode == "changes":
            send = status in ("failed", "warning") or (status == "success" and (last_ok is None or last_ok["output"] != output))
        if not send:
            return
        if status == "success":
            notify.notify(self.core, user["id"], t("aitask.notif.ready", title=name), markdown.plain(output, 400), link)
        elif status == "warning":
            notify.notify(self.core, user["id"], t("aitask.notif.check"), t("aitask.notif.check.body", title=name), link)
        else:
            notify.notify(self.core, user["id"], t("aitask.notif.failed"), t("aitask.notif.failed.body", title=name), link)

    def follow_up(self, user, run_id, t):
        """"Follow up in chat": a chat whose first exchange is the task's prompt and the report."""
        run = self.run(user["id"], run_id)
        task = self.get(user["id"], run["task_id"])
        if run["status"] not in ("success", "warning"):
            raise TaskError("aitask.err.no_report")
        with self.core.db.tx() as conn:
            cid = store.create(conn, user["id"], "chat", model=task["model"], title=run["title"] or task["title"])
            store.add_message(conn, cid, "user", task["prompt"])
            store.add_message(conn, cid, "assistant", run["output"], model=run["model"])
        return cid

    # --- Library ---------------------------------------------------------------------------------------------------------
    def items(self, user_id, kinds=None, include_shared=True):
        with self.core.db.tx() as conn:
            rows = all_(conn, "SELECT l.*, u.username, COALESCE(NULLIF(u.display_name, ''), u.username) AS owner_name "
                              "FROM ai_library l JOIN users u ON u.id = l.user_id WHERE l.user_id = ? OR (l.shared = 1 AND ?) "
                              "ORDER BY lower(l.name), l.id", user_id, 1 if include_shared else 0)
        for r in rows:
            r["phrases"] = json.loads(r["phrases"] or "[]")
            r["args"] = json.loads(r["args"] or "{}")
            r["mine"] = r["user_id"] == user_id
        if kinds:
            rows = [r for r in rows if r["kind"] in kinds]
        return rows

    def item(self, user_id, item_id, own=False):
        row = next((r for r in self.items(user_id) if r["id"] == item_id), None)
        if row is None or (own and not row["mine"]):
            raise KeyError(item_id)
        return row

    def duplicates(self, user_id):
        """Phrases used by more than one enabled item this person can say."""
        seen, dup = {}, set()
        for r in self.items(user_id):
            if not r["enabled"]:
                continue
            for p in r["phrases"]:
                n = normalise(p)
                if n in seen and seen[n] != r["id"]:
                    dup.add(n)
                seen.setdefault(n, r["id"])
        return dup

    def clean_item(self, user, data, kind):
        name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:120]
        if not name:
            raise TaskError("library.err.name")
        if kind not in ("prompt", "automation", "tool"):
            raise TaskError("library.err.kind")
        phrases = data.get("phrases") or []
        if isinstance(phrases, str):
            phrases = [p for p in phrases.split("\n")]
        phrases = [re.sub(r"\s+", " ", str(p)).strip()[:120] for p in phrases if str(p).strip()][:12]
        for p in phrases:
            if len(re.findall(r"\{\w+\}", p)) > 3:
                raise TaskError("library.err.vars")
        out = {"name": name, "kind": kind, "phrases": json.dumps(phrases), "body": "", "target": "", "args": "{}",
               "reply": str(data.get("reply") or "").strip()[:280], "enabled": 1 if _truthy(data.get("enabled", True)) else 0,
               "confirm": 1 if _truthy(data.get("confirm")) else 0, "shared": 1 if _truthy(data.get("shared")) else 0}
        if kind == "prompt":
            out["body"] = str(data.get("body") or "").strip()[:20000]
            out["confirm"] = 0
            if not out["body"]:
                raise TaskError("library.err.body")
        elif kind == "automation":
            try:
                self.get(user["id"], int(data.get("target") or 0))
            except (KeyError, ValueError):
                raise TaskError("library.err.automation")
            out["target"] = str(int(data["target"]))
        else:
            target = str(data.get("target") or "")
            tool = next((tl for tl in tools_mod.tools_for(self.core, user) if tl["name"] == target), None)
            if tool is None:
                raise TaskError("library.err.tool")
            args = data.get("args") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    raise TaskError("library.err.args")
            if not isinstance(args, dict):
                raise TaskError("library.err.args")
            out["target"], out["args"] = target, json.dumps(args)
            if tools_mod.is_destructive(tool):
                out["confirm"] = 1
        return out

    def save_item(self, user, data, item_id=None):
        if item_id is not None:
            current = self.item(user["id"], item_id, own=True)
            kind = current["kind"]
        else:
            kind = str(data.get("kind") or "prompt")
        values = self.clean_item(user, data, kind)
        now = _now()
        with self.core.db.tx() as conn:
            if item_id is None:
                n = one(conn, "SELECT COUNT(*) AS n FROM ai_library WHERE user_id = ?", user["id"])["n"]
                if n >= MAX_ITEMS:
                    raise TaskError("library.err.limit")
                cur = conn.execute(f"INSERT INTO ai_library(user_id, {', '.join(values)}, created_at, updated_at) VALUES (?, {', '.join('?' * len(values))}, ?, ?)",
                                   (user["id"], *values.values(), now, now))
                return cur.lastrowid
            conn.execute(f"UPDATE ai_library SET {', '.join(k + ' = ?' for k in values)}, updated_at = ? WHERE id = ? AND user_id = ?",
                         (*values.values(), now, item_id, user["id"]))
            return item_id

    def delete_item(self, user_id, item_id):
        self.item(user_id, item_id, own=True)
        with self.core.db.tx() as conn:
            conn.execute("DELETE FROM ai_library WHERE id = ? AND user_id = ?", (item_id, user_id))

    def history(self, user_id, limit=100):
        with self.core.db.tx() as conn:
            return all_(conn, "SELECT * FROM ai_library_runs WHERE user_id = ? ORDER BY id DESC LIMIT ?", user_id, limit)

    def _log(self, user_id, item, source, ok, utterance, detail):
        with self.core.db.tx() as conn:
            conn.execute("INSERT INTO ai_library_runs(user_id, item_id, name, source, ok, utterance, detail, created_at) VALUES (?,?,?,?,?,?,?,?)",
                         (user_id, item["id"] if item else None, (item or {}).get("name", "")[:120], source, 1 if ok else 0,
                          (utterance or "")[:500], (detail or "")[:500], _now()))

    def match_phrase(self, user, text, t=None):
        """The one enabled command whose phrase is the whole message (with its variables), else None."""
        norm = normalise(text)
        if not norm or len(norm) > 200:
            return None
        exact, loose = [], []
        for item in self.items(user["id"], kinds=("automation", "tool")):
            if not item["enabled"]:
                continue
            for p in item["phrases"]:
                rx, names = phrase_pattern(p)
                m = rx.match(norm)
                if not m:
                    continue
                if not names:
                    exact.append((item, {}))
                else:
                    slots = m.groupdict()
                    if any(re.search(r"\b(et|ou|puis|and|or|then)\b", v) for v in slots.values()):
                        continue
                    loose.append((item, slots))
                break
        found = exact or loose
        ids = {i["id"] for i, _ in found}
        if len(ids) != 1:
            return None
        item, slots = found[0]
        return {"item": item, "slots": slots}

    def run_item(self, user, item, t, source="library", utterance="", slots=None, confirmed=False):
        """Run a command for ``user`` (its runner, not its author: rights are checked for the runner).
        Returns ``{"message", "link", "ok"}``; raises TaskError("library.err.confirm") when it must be confirmed."""
        slots = slots or {}
        if not item["enabled"]:
            raise TaskError("library.err.off")
        if item["kind"] == "prompt":
            return {"message": "", "body": item["body"], "ok": True, "link": ""}
        if item["confirm"] and not confirmed:
            raise TaskError("library.err.confirm")
        reply = item["reply"]
        for k, v in slots.items():
            reply = reply.replace("{" + k + "}", v)
        if item["kind"] == "automation":
            try:
                rid = self.run_now(user["id"], int(item["target"]), trigger="command")
            except (KeyError, ValueError):
                self._log(user["id"], item, source, False, utterance, t("library.err.automation"))
                raise TaskError("library.err.automation")
            msg = reply or t("library.started", name=item["name"])
            self._log(user["id"], item, source, True, utterance, msg)
            return {"message": msg, "link": f"/ai-task/{item['target']}?run={rid}", "ok": True}
        tool = next((tl for tl in tools_mod.tools_for(self.core, user) if tl["name"] == item["target"]), None)
        if tool is None:
            self._log(user["id"], item, source, False, utterance, t("library.err.tool"))
            raise TaskError("library.err.tool")
        if tools_mod.is_destructive(tool) and not item["confirm"]:
            raise TaskError("library.err.confirm")
        args = dict(item["args"])
        props = (tool["parameters"] or {}).get("properties", {})
        for k, v in slots.items():
            if k in props:
                args[k] = v
        got = tools_mod.run(self.core, user, tool, args)
        ok = got["status"] == "done"
        if ok:
            msg = reply or (json.dumps(got["result"], ensure_ascii=False, default=str)[:280] if got["result"] is not None else t("library.ran", name=item["name"]))
        else:
            msg = got["error"] or t("library.ran", name=item["name"])
        self._log(user["id"], item, source, ok, utterance, msg)
        if not ok:
            raise TaskError(msg)
        return {"message": msg, "link": "", "ok": True, "label": tools_mod.label(self.core, user, tool["name"], t),
                "record": {"id": f"cmd{item['id']}", "name": tool["name"], "label": tools_mod.label(self.core, user, tool["name"], t),
                           "args": args, "status": "done", "summary": got["summary"], "error": "", "writes": tool["writes"],
                           "undoable": bool(tool.get("undoable")), "result": got["result"]}}

    def run_from_chat(self, user, match, text, conv_id, t):
        """A typed phrase ran a command: the answer is the command's reply, shown as a tool activity card."""
        item = match["item"]
        try:
            res = self.run_item(user, item, t, source="chat", utterance=text, slots=match["slots"], confirmed=False)
            records = [res["record"]] if res.get("record") else [{"id": f"cmd{item['id']}", "name": item["name"], "label": item["name"],
                                                                   "args": {}, "status": "done", "summary": "", "error": "",
                                                                   "writes": False, "undoable": False}]
            content = res["message"]
            status = "done"
        except TaskError as exc:
            key = exc.args[0]
            content = t("library.confirm_in_menu", name=item["name"]) if key == "library.err.confirm" else t(key)
            records = [{"id": f"cmd{item['id']}", "name": item["name"], "label": item["name"], "args": {}, "status": "error",
                        "summary": "", "error": content, "writes": False, "undoable": False}]
            status = "done"
        with self.core.db.tx() as conn:
            store.add_message(conn, conv_id, "assistant", content, model="", tools=records, status=status)
        return {"message": content}


def derive_title(output: str) -> str:
    for line in (output or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("#").strip()[:140]
    first = next((ln.strip() for ln in (output or "").splitlines() if ln.strip()), "")
    return markdown.plain(first, 100)


def is_empty_handed(output: str) -> bool:
    text = (output or "").strip()
    if WARNING_PATTERNS.search(text):
        return True
    return len(text) < 120 and bool(re.match(r"^(let me|i'll|i will|je vais|laissez-moi)\b", text, re.I))
