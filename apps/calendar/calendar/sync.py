"""Two-way sync with CalDAV (iCloud included) and Google Calendar, and read-only ICS subscriptions.

When it runs
------------
- A change made here (an event created, edited, moved or deleted in a synced calendar) is sent at once: the model asks
  the core to start the ``sync`` job in the background (core API 1.7 ``ctx.run_job``), which syncs every account with
  changes made since its last attempt. If that fails, the changes stay marked and the next regular sync sends them.
- Changes made on the server are read every ``GOOGLE_EVERY_MINUTES`` (Google, cheap with its sync token) or
  ``CALDAV_EVERY_MINUTES`` (CalDAV and iCloud, cheap with sync-token / ctag); ICS subscriptions every
  ``ICS_EVERY_MINUTES``. The job itself runs every minute and only syncs what is due.
- "Sync now" syncs an account at once. One account is never synced twice at the same time (a lock per account), so
  an event is never sent twice.
Each account and each calendar is synced on its own: one that fails records its error and the others go on.

Conflict policy (also in the app's CHANGELOG and tested in ``tests/test_calendar_caldav.py``)
-----------------------------------------------------------------------------------------------
1. Changes are read from the server first (sync token, else ctag + ETags), then local changes are sent.
2. Changed on one side only: that side's version is kept.
3. Changed on both sides: **the most recent change wins**, by comparing when it was made here with the server's
   LAST-MODIFIED (Google: ``updated``). A server that gives no modification time wins.
4. Deleted on one side, changed on the other: **the change wins** (the event comes back where it was deleted), so an
   edit is never lost silently.
5. Writes carry the ETag last seen (``If-Match``, ``If-None-Match: *`` for a new event): if the server changed in
   between (412), the event is read again and rule 3 decides.
6. A calendar deleted on the server stops syncing: its events stay here, as a local calendar, with a message.
7. A refused user name, password or token stops the account (status "sign-in failed") until it is fixed; nothing
   is deleted. The owner gets one inbox message when an account starts failing.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from datetime import datetime
from urllib.parse import quote, urlsplit

import httpx

from . import caldav, google, ical, model, recur

log = logging.getLogger("oustal.apps.calendar")
JOB_EVERY_MINUTES = 1           # the ``sync`` job: it only syncs what is due
GOOGLE_EVERY_MINUTES = 5        # changes made on Google are read this often (sync token: one cheap request)
CALDAV_EVERY_MINUTES = 10       # CalDAV and iCloud (sync-token or ctag: one cheap request when nothing changed)
ICS_EVERY_MINUTES = 60          # read-only ICS subscriptions
AUTH_RETRY_HOURS = 6            # a refused password or token is not retried more often than this
ICLOUD_URL = "https://caldav.icloud.com/"


# --- Accounts --------------------------------------------------------------------------------------------------------

def _account(row) -> dict:
    d = dict(row)
    d["discovered"] = model._j(d.get("discovered"), [])
    return d


def accounts(ctx) -> list[dict]:
    rows = ctx.db.execute("SELECT * FROM accounts WHERE owner_id = ? ORDER BY id", (ctx.user.id,)).fetchall()
    out = []
    for r in rows:
        a = _account(r)
        a["calendars"] = [dict(c) for c in ctx.db.execute("SELECT * FROM calendars WHERE account_id = ? ORDER BY position, id", (a["id"],))]
        synced = {c["remote_url"] for c in a["calendars"]}
        for d in a["discovered"]:
            d["synced"] = d["url"] in synced
            d["color_class"] = f"cc-{model.color_index(d.get('color') or '')}"
        out.append(a)
    return out


def get_account(ctx, aid) -> dict:
    try:
        aid = int(aid)
    except (TypeError, ValueError):
        raise model.NotFound()
    row = ctx.db.execute("SELECT * FROM accounts WHERE id = ?", (aid,)).fetchone()
    if row is None or (ctx.user is not None and row["owner_id"] != ctx.user.id):
        raise model.NotFound()
    return _account(row)


def subscriptions(ctx) -> list[dict]:
    out = [dict(r) for r in ctx.db.execute("SELECT * FROM calendars WHERE owner_id = ? AND kind = 'ics' ORDER BY id", (ctx.user.id,))]
    for c in out:
        c["color_class"] = f"cc-{model.color_index(c['color'])}"
    return out


def pull_every_minutes(kind: str) -> int:
    return GOOGLE_EVERY_MINUTES if kind == "google" else CALDAV_EVERY_MINUTES


def _secret(ctx, account) -> str:
    return ctx.unseal(account["secret"])


def add_caldav(ctx, kind: str, url: str, username: str, password: str) -> dict:
    """Check the account by discovering its calendars, then keep it (password sealed). Raises caldav.DavError."""
    if kind == "icloud":
        url = ICLOUD_URL
    url = (url or "").strip()
    if not username or not password:
        raise ValueError("user name and password are needed")
    with caldav.Client(url, username, password) as client:
        found = client.discover()
    name = urlsplit(url).hostname or "CalDAV"
    if kind == "icloud":
        name = "iCloud"
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO accounts(owner_id, kind, name, url, username, secret, status, discovered, created_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?)",
                             (ctx.user.id, kind, f"{name} · {username}", url, username, ctx.seal(password), "ok",
                              json.dumps(found), model.now_ts()))
    return get_account(ctx, cur.lastrowid)


def rediscover(ctx, account) -> list[dict]:
    if account["kind"] == "google":
        api = _google_api(ctx, account)
        try:
            found = api.calendars()
        finally:
            api.close()
    else:
        with caldav.Client(account["url"], account["username"], _secret(ctx, account)) as client:
            found = client.discover()
    with ctx.db:
        ctx.db.execute("UPDATE accounts SET discovered = ? WHERE id = ?", (json.dumps(found), account["id"]))
    return found


def choose_calendars(ctx, aid, urls) -> list[dict]:
    """Which of the account's calendars are synced: a ticked one gets a local calendar, an unticked one loses it (its
    events here; nothing changes on the server)."""
    account = get_account(ctx, aid)
    wanted = set(urls)
    known = {d["url"]: d for d in account["discovered"]}
    current = {r["remote_url"]: r["id"] for r in ctx.db.execute("SELECT id, remote_url FROM calendars WHERE account_id = ?", (account["id"],))}
    for url in wanted - set(current):
        if url not in known:
            continue
        d = known[url]
        kind = "google" if account["kind"] == "google" else "caldav"
        model.create_calendar(ctx, d.get("name") or "Calendar", d.get("color") or None, kind=kind, account_id=account["id"],
                              remote_url=url, read_only=bool(d.get("read_only")))
    with ctx.db:
        for url in set(current) - wanted:
            ctx.db.execute("DELETE FROM calendars WHERE id = ?", (current[url],))
    return accounts(ctx)


def remove_account(ctx, aid):
    account = get_account(ctx, aid)
    with ctx.db:
        ctx.db.execute("DELETE FROM calendars WHERE account_id = ?", (account["id"],))
        ctx.db.execute("DELETE FROM accounts WHERE id = ?", (account["id"],))


def update_password(ctx, aid, password):
    account = get_account(ctx, aid)
    with ctx.db:
        ctx.db.execute("UPDATE accounts SET secret = ?, status = 'ok', last_error = '' WHERE id = ?", (ctx.seal(password), account["id"]))


def add_subscription(ctx, name, url, color=None) -> dict:
    url = (url or "").strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).netloc:
        raise ValueError("the address must start with https://, http:// or webcal://")
    cal = model.create_calendar(ctx, name or urlsplit(url).hostname, color, kind="ics", remote_url=url, read_only=True)
    try:
        sync_ics(ctx, model.get_calendar(ctx, cal["id"]))
    except Exception as exc:              # kept: the error shows on the calendar, the next run tries again
        _cal_error(ctx, cal["id"], str(exc))
    return model.get_calendar(ctx, cal["id"])


# --- Storing what came from a server ----------------------------------------------------------------------------------

def _local_rows(ctx, cal_id) -> dict:
    """Masters of a synced calendar by remote address (tombstones included)."""
    return {r["remote_href"]: dict(r) for r in ctx.db.execute(
        "SELECT * FROM events WHERE calendar_id = ? AND parent_id IS NULL AND remote_href != ''", (cal_id,))}


def _row_by_uid(ctx, cal_id, uid, rid=""):
    r = ctx.db.execute("SELECT * FROM events WHERE calendar_id = ? AND uid = ? AND recurrence_id = ?", (cal_id, uid, rid)).fetchone()
    return dict(r) if r else None


def remote_wins(local: dict | None, remote_updated: str) -> bool:
    """Rules 2–4 of the conflict policy for one series."""
    if local is None or not local["dirty"]:
        return True
    if local["deleted"]:
        return True                                     # deleted here, changed there: the change wins
    if not remote_updated:
        return True
    try:
        remote_ts = recur.parse_utc(remote_updated[:19] + "Z" if not remote_updated.endswith("Z") else remote_updated).timestamp()
    except ValueError:
        return True
    return remote_ts >= local["updated_at"]


def _columns(f: dict) -> dict:
    cols = model.clean_fields({k: f[k] for k in ("title", "notes", "location", "all_day", "start", "end", "tz", "rrule",
                                                 "reminders", "exdates") if k in f})
    return cols


def store_series(ctx, cal_id, uid, master_f, overrides_f, href, etag, kind="caldav"):
    """Write a series as the server has it (master + overrides; cancelled overrides become deleted occurrences)."""
    now = model.now_ts()
    if master_f is None:
        if not overrides_f:
            return None
        master_f, overrides_f = {**overrides_f[0], "rrule": "", "exdates": []}, []
    ex = set(master_f.get("exdates") or [])
    live = []
    for o in overrides_f:
        if o.get("cancelled"):
            ex.add(o["recurrence_id"])
        else:
            live.append(o)
    master_f = {**master_f, "exdates": sorted(ex)}
    cols = _columns(master_f)
    cols.update({"title": master_f.get("title", ""), "remote_updated": master_f.get("remote_updated", ""),
                 "etag": etag or "", "remote_href": href, "dirty": 0, "deleted": 0, "updated_at": now})
    existing = _row_by_uid(ctx, cal_id, uid) or (ctx.db.execute(
        "SELECT * FROM events WHERE calendar_id = ? AND remote_href = ? AND parent_id IS NULL", (cal_id, href)).fetchone() if href else None)
    if existing:
        mid = existing["id"]
        cols["uid"] = uid
        ctx.db.execute(f"UPDATE events SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", (*cols.values(), mid))
    else:
        cols.update({"calendar_id": cal_id, "uid": uid, "created_at": now})
        mid = ctx.db.execute(f"INSERT INTO events({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", tuple(cols.values())).lastrowid
    keep = set()
    for o in live:
        ocols = model.clean_fields({k: o[k] for k in ("title", "notes", "location", "all_day", "start", "end", "tz", "reminders") if k in o},
                                   {"parent_id": mid})
        ocols.update({"title": o.get("title", ""), "remote_updated": o.get("remote_updated", ""), "dirty": 0, "deleted": 0,
                      "updated_at": now, "rrule": "", "exdates": "[]"})
        if kind == "google":
            ocols["remote_href"] = o.get("remote_id", "")
            ocols["etag"] = o.get("etag", "")
        row = ctx.db.execute("SELECT id FROM events WHERE parent_id = ? AND recurrence_id = ?", (mid, o["recurrence_id"])).fetchone()
        if row:
            ctx.db.execute(f"UPDATE events SET {', '.join(k + ' = ?' for k in ocols)} WHERE id = ?", (*ocols.values(), row["id"]))
            keep.add(row["id"])
        else:
            ocols.update({"calendar_id": cal_id, "uid": uid, "parent_id": mid, "recurrence_id": o["recurrence_id"], "created_at": now})
            keep.add(ctx.db.execute(f"INSERT INTO events({', '.join(ocols)}) VALUES ({', '.join('?' for _ in ocols)})", tuple(ocols.values())).lastrowid)
    if kind != "google":
        for row in ctx.db.execute("SELECT id FROM events WHERE parent_id = ?", (mid,)).fetchall():
            if row["id"] not in keep:
                ctx.db.execute("DELETE FROM events WHERE id = ?", (row["id"],))
    return mid


def _forget_remote(ctx, mid):
    """The server lost a series we changed here: send it again as new (rule 4)."""
    ctx.db.execute("UPDATE events SET remote_href = '', etag = '', dirty = 1 WHERE id = ? OR parent_id = ?", (mid, mid))


def _event_dicts(ctx, mid):
    master = model._event(ctx.db.execute("SELECT * FROM events WHERE id = ?", (mid,)).fetchone())
    overrides = [model._event(r) for r in ctx.db.execute("SELECT * FROM events WHERE parent_id = ? AND deleted = 0 ORDER BY recurrence_id", (mid,))]
    return master, overrides


def _cal_error(ctx, cal_id, message):
    with ctx.db:
        ctx.db.execute("UPDATE calendars SET last_error = ?, last_sync = ? WHERE id = ?", (message[:300], model.now_ts(), cal_id))


def _detach(ctx, cal):
    """Rule 6: the calendar was deleted on the server."""
    with ctx.db:
        ctx.db.execute("DELETE FROM events WHERE calendar_id = ? AND deleted = 1", (cal["id"],))
        ctx.db.execute("UPDATE events SET remote_href = '', etag = '', dirty = 0 WHERE calendar_id = ?", (cal["id"],))
        ctx.db.execute("UPDATE calendars SET kind = 'local', account_id = NULL, remote_url = '', sync_token = '', ctag = '', "
                       "read_only = 0, last_error = 'gone', last_sync = ? WHERE id = ?", (model.now_ts(), cal["id"]))
    try:
        ctx.notify(ctx.t("cal.sync.gone_title"), ctx.t("cal.sync.gone_body", name=cal["name"]), "/settings", user_id=cal["owner_id"])
    except Exception:
        log.warning("calendar: could not notify about a deleted calendar")


# --- CalDAV ----------------------------------------------------------------------------------------------------------------

def _resource_href(cal_url: str, uid: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in uid)[:120]
    return cal_url.rstrip("/") + "/" + quote(safe) + ".ics"


def sync_caldav_calendar(ctx, client, cal) -> dict:
    stats = {"pulled": 0, "deleted": 0, "pushed": 0, "conflicts": 0}
    url = cal["remote_url"]
    try:
        state = client.calendar_state(url)
    except caldav.GoneError:
        _detach(ctx, cal)
        stats["gone"] = True
        return stats
    local = _local_rows(ctx, cal["id"])
    local_etag = {h: r["etag"] for h, r in local.items()}
    token = cal["sync_token"]
    full = False
    new_token, new_ctag = token, cal["ctag"]
    if state["sync_token"]:
        try:
            changed, deleted, new_token = client.sync_collection(url, token)
            full = not token
        except caldav.TokenInvalid:
            changed, deleted, new_token = client.sync_collection(url, "")
            full = True
    elif state["ctag"] and state["ctag"] == cal["ctag"]:
        changed, deleted = [], []
    else:
        remote = client.etags(url)
        changed = list(remote.items())
        deleted = [h for h in local if h not in remote]
        new_ctag = state["ctag"]
    if full:
        listed = {h for h, _e in changed}
        deleted = list(set(deleted) | {h for h in local if h not in listed})
    to_fetch = [h for h, e in changed if not e or local_etag.get(h) != e]
    fetched = client.multiget(url, to_fetch) if to_fetch else {}
    with ctx.db:
        for href, (etag, text) in fetched.items():
            try:
                entries = ical.parse(text)
            except ValueError as exc:
                log.warning("calendar: unreadable resource %s: %s", href, exc)
                continue
            for entry in entries:
                mine = local.get(href) or _row_by_uid(ctx, cal["id"], entry["uid"])
                upd = (entry["master"] or {}).get("remote_updated", "")
                if remote_wins(mine, upd):
                    if mine and mine["dirty"]:
                        stats["conflicts"] += 1
                    store_series(ctx, cal["id"], entry["uid"], entry["master"], entry["overrides"], href, etag)
                    stats["pulled"] += 1
                else:
                    stats["conflicts"] += 1
                    ctx.db.execute("UPDATE events SET etag = ?, remote_href = ? WHERE id = ?", (etag, href, mine["id"]))
        for href in deleted:
            mine = local.get(href)
            if mine is None:
                continue
            if mine["dirty"] and not mine["deleted"]:
                _forget_remote(ctx, mine["id"])
                stats["conflicts"] += 1
            else:
                ctx.db.execute("DELETE FROM events WHERE id = ?", (mine["id"],))
                stats["deleted"] += 1
    if not cal["read_only"]:
        stats["pushed"] = _push_caldav(ctx, client, cal, stats)
    with ctx.db:
        ctx.db.execute("UPDATE calendars SET sync_token = ?, ctag = ?, last_sync = ?, last_error = '' WHERE id = ?",
                       (new_token or "", new_ctag or "", model.now_ts(), cal["id"]))
    return stats


def _push_caldav(ctx, client, cal, stats) -> int:
    pushed = 0
    rows = ctx.db.execute("SELECT id FROM events WHERE calendar_id = ? AND parent_id IS NULL AND dirty = 1", (cal["id"],)).fetchall()
    for row in rows:
        mid = row["id"]
        r = ctx.db.execute("SELECT * FROM events WHERE id = ?", (mid,)).fetchone()
        if r is None:
            continue
        r = dict(r)
        try:
            if r["deleted"]:
                if r["remote_href"]:
                    try:
                        client.delete(r["remote_href"], r["etag"])
                    except caldav.PreconditionFailed:
                        etag, text = client.get(r["remote_href"])        # changed there: the change wins (rule 4)
                        entry = ical.parse(text)[0]
                        with ctx.db:
                            store_series(ctx, cal["id"], entry["uid"], entry["master"], entry["overrides"], r["remote_href"], etag)
                        stats["conflicts"] += 1
                        continue
                with ctx.db:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (mid,))
                pushed += 1
                continue
            master, overrides = _event_dicts(ctx, mid)
            data = ical.to_ics(master, overrides)
            href = r["remote_href"] or _resource_href(cal["remote_url"], r["uid"])
            try:
                etag = client.put(href, data, r["etag"], create=not r["remote_href"])
            except caldav.PreconditionFailed:
                etag_now, text = client.get(href)
                entry = ical.parse(text)[0]
                stats["conflicts"] += 1
                if remote_wins(r, (entry["master"] or {}).get("remote_updated", "")):
                    with ctx.db:
                        store_series(ctx, cal["id"], entry["uid"], entry["master"], entry["overrides"], href, etag_now)
                    continue
                etag = client.put(href, data, etag_now)
            if not etag:
                etag, _text = client.get(href)
            with ctx.db:
                ctx.db.execute("UPDATE events SET remote_href = ?, etag = ? WHERE id = ?", (href, etag, mid))
                # Changed again while it was being sent: it stays marked, the next run sends the newer version.
                if ctx.db.execute("UPDATE events SET dirty = 0 WHERE id = ? AND updated_at = ?", (mid, r["updated_at"])).rowcount:
                    ctx.db.execute("UPDATE events SET dirty = 0 WHERE parent_id = ? AND deleted = 0", (mid,))
                    ctx.db.execute("DELETE FROM events WHERE parent_id = ? AND deleted = 1", (mid,))
            pushed += 1
        except caldav.AuthError:
            raise
        except caldav.DavError as exc:
            log.warning("calendar: could not send %s: %s", r["uid"], exc)
            stats["push_error"] = str(exc)                 # kept marked: the next regular sync sends it
    return pushed


# --- Google ----------------------------------------------------------------------------------------------------------------

def google_config(ctx) -> dict:
    stored = ctx.get_state("google", {}, shared=True) or {}
    return {"client_id": stored.get("client_id", ""), "client_secret": ctx.unseal(stored.get("client_secret", "")),
            "has_secret": bool(stored.get("client_secret"))}


def save_google_config(ctx, client_id, client_secret):
    if not (ctx.user and ctx.user.is_admin):
        raise model.Forbidden()
    stored = ctx.get_state("google", {}, shared=True) or {}
    stored["client_id"] = (client_id or "").strip()[:300]
    if client_secret:
        stored["client_secret"] = ctx.seal(client_secret.strip())
    ctx.set_state("google", stored, shared=True)


def redirect_uri(ctx) -> str:
    return ctx.public_url("/google/callback")


def google_start(ctx) -> str:
    conf = google_config(ctx)
    if not conf["client_id"] or not conf["client_secret"]:
        raise ValueError("Google is not set up")
    state = secrets.token_urlsafe(24)
    ctx.set_state("google_oauth", {"state": state, "at": time.time()})
    return google.auth_url(conf["client_id"], redirect_uri(ctx), state)


def google_finish(ctx, code, state) -> dict:
    pending = ctx.get_state("google_oauth", {}) or {}
    ctx.set_state("google_oauth", {})
    if not state or not secrets.compare_digest(str(state), str(pending.get("state", ""))) or time.time() - pending.get("at", 0) > 900:
        raise ValueError("the Google answer does not match a request from this account")
    conf = google_config(ctx)
    tokens = google.exchange_code(conf["client_id"], conf["client_secret"], code, redirect_uri(ctx))
    api = google.Api(tokens, conf["client_id"], conf["client_secret"])
    try:
        found = api.calendars()
    finally:
        api.close()
    primary = next((c for c in found if c.get("primary")), None)
    name = "Google · " + (primary["url"] if primary else "")
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO accounts(owner_id, kind, name, url, username, secret, status, discovered, created_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?)",
                             (ctx.user.id, "google", name, "", primary["url"] if primary else "", ctx.seal(json.dumps(tokens)),
                              "ok", json.dumps(found), model.now_ts()))
    aid = cur.lastrowid
    if primary:
        choose_calendars(ctx, aid, [primary["url"]])
    return get_account(ctx, aid)


def _google_api(ctx, account):
    conf = google_config(ctx)
    try:
        tokens = json.loads(_secret(ctx, account) or "{}")
    except ValueError:
        tokens = {}
    if not tokens.get("access_token"):
        raise google.AuthError("connect Google again")

    def save(new):
        with ctx.db:
            ctx.db.execute("UPDATE accounts SET secret = ? WHERE id = ?", (ctx.seal(json.dumps(new)), account["id"]))
    return google.Api(tokens, conf["client_id"], conf["client_secret"], on_tokens=save)


def sync_google_calendar(ctx, api, cal) -> dict:
    stats = {"pulled": 0, "deleted": 0, "pushed": 0, "conflicts": 0}
    gid = cal["remote_url"]
    full = not cal["sync_token"]
    try:
        items, token = api.events(gid, cal["sync_token"])
    except google.Gone as exc:
        if exc.status == 404:
            _detach(ctx, cal)
            stats["gone"] = True
            return stats
        items, token = api.events(gid, "")                 # 410: the sync token expired, list everything again
        full = True
    tzn = recur.DEFAULT_TZ
    seen = set()
    masters = [i for i in items if not i.get("recurringEventId")]
    instances = [i for i in items if i.get("recurringEventId")]
    with ctx.db:
        for item in masters:
            seen.add(item["id"])
            mine = ctx.db.execute("SELECT * FROM events WHERE calendar_id = ? AND parent_id IS NULL AND remote_href = ?", (cal["id"], item["id"])).fetchone()
            mine = dict(mine) if mine else None
            if mine and mine["etag"] and mine["etag"] == item.get("etag"):
                continue                                   # unchanged on Google since our last sync (ours, or nobody's)
            if item.get("status") == "cancelled":
                if mine is None:
                    continue
                if mine["dirty"] and not mine["deleted"]:
                    _forget_remote(ctx, mine["id"])
                    stats["conflicts"] += 1
                else:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (mine["id"],))
                    stats["deleted"] += 1
                continue
            f = google.from_google(item, tzn)
            if remote_wins(mine, f["remote_updated"]):
                if mine and mine["dirty"]:
                    stats["conflicts"] += 1
                uid = mine["uid"] if mine else (item.get("iCalUID") or item["id"])
                store_series(ctx, cal["id"], uid, f, [], item["id"], item.get("etag", ""), kind="google")
                stats["pulled"] += 1
            else:
                stats["conflicts"] += 1
                ctx.db.execute("UPDATE events SET etag = ? WHERE id = ?", (item.get("etag", ""), mine["id"]))
        for item in instances:
            seen.add(item["id"])
            master = ctx.db.execute("SELECT * FROM events WHERE calendar_id = ? AND parent_id IS NULL AND remote_href = ?",
                                    (cal["id"], item["recurringEventId"])).fetchone()
            if master is None:
                continue
            f = google.from_google(item, master["tz"])
            if not f["recurrence_id"]:
                continue
            ov = ctx.db.execute("SELECT * FROM events WHERE parent_id = ? AND recurrence_id = ?", (master["id"], f["recurrence_id"])).fetchone()
            if ov is not None and ov["etag"] and ov["etag"] == item.get("etag"):
                continue
            if ov is not None and ov["dirty"] and not remote_wins(dict(ov), f["remote_updated"]):
                stats["conflicts"] += 1
                continue
            if f["cancelled"]:
                ex = sorted(set(model._j(master["exdates"], [])) | {f["recurrence_id"]})
                ctx.db.execute("UPDATE events SET exdates = ? WHERE id = ?", (json.dumps(ex), master["id"]))
                if ov is not None:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (ov["id"],))
                continue
            now = model.now_ts()
            ocols = model.clean_fields({k: f[k] for k in ("title", "notes", "location", "all_day", "start", "end", "tz", "reminders")},
                                       {"parent_id": master["id"]})
            ocols.update({"title": f["title"], "remote_href": item["id"], "etag": item.get("etag", ""), "dirty": 0, "deleted": 0,
                          "remote_updated": f["remote_updated"], "updated_at": now, "rrule": "", "exdates": "[]"})
            if ov is not None:
                ctx.db.execute(f"UPDATE events SET {', '.join(k + ' = ?' for k in ocols)} WHERE id = ?", (*ocols.values(), ov["id"]))
            else:
                ocols.update({"calendar_id": cal["id"], "uid": master["uid"], "parent_id": master["id"],
                              "recurrence_id": f["recurrence_id"], "created_at": now})
                ctx.db.execute(f"INSERT INTO events({', '.join(ocols)}) VALUES ({', '.join('?' for _ in ocols)})", tuple(ocols.values()))
            stats["pulled"] += 1
        if full:
            for r in ctx.db.execute("SELECT id, remote_href, dirty FROM events WHERE calendar_id = ? AND parent_id IS NULL AND remote_href != ''",
                                    (cal["id"],)).fetchall():
                if r["remote_href"] not in seen and not r["dirty"]:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (r["id"],))
                    stats["deleted"] += 1
    if not cal["read_only"]:
        stats["pushed"] = _push_google(ctx, api, cal, stats)
    with ctx.db:
        ctx.db.execute("UPDATE calendars SET sync_token = ?, last_sync = ?, last_error = '' WHERE id = ?",
                       (token or "", model.now_ts(), cal["id"]))
    return stats


def _push_google(ctx, api, cal, stats) -> int:
    gid = cal["remote_url"]
    pushed = 0
    for row in ctx.db.execute("SELECT * FROM events WHERE calendar_id = ? AND parent_id IS NULL AND dirty = 1", (cal["id"],)).fetchall():
        r = dict(row)
        try:
            if r["deleted"]:
                if r["remote_href"]:
                    api.delete(gid, r["remote_href"])
                with ctx.db:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (r["id"],))
                pushed += 1
                continue
            master, _ov = _event_dicts(ctx, r["id"])
            body = google.to_google(master)
            if r["remote_href"]:
                try:
                    got = api.update(gid, r["remote_href"], body, r["etag"])
                except google.Conflict:
                    item = api.get(gid, r["remote_href"])
                    f = google.from_google(item, master["tz"])
                    stats["conflicts"] += 1
                    if remote_wins(r, f["remote_updated"]):
                        with ctx.db:
                            store_series(ctx, cal["id"], r["uid"], f, [], item["id"], item.get("etag", ""), kind="google")
                        continue
                    got = api.update(gid, r["remote_href"], body, item.get("etag", ""))
                except google.Gone:
                    got = api.insert(gid, body)
            else:
                got = api.insert(gid, body)
            with ctx.db:
                ctx.db.execute("UPDATE events SET remote_href = ?, etag = ?, remote_updated = ? WHERE id = ?",
                               (got["id"], got.get("etag", ""), (got.get("updated") or "")[:19] + "Z" if got.get("updated") else "", r["id"]))
                ctx.db.execute("UPDATE events SET dirty = 0 WHERE id = ? AND updated_at = ?", (r["id"], r["updated_at"]))
            pushed += 1
        except google.AuthError:
            raise
        except google.GoogleError as exc:
            log.warning("calendar: could not send %s to Google: %s", r["uid"], exc)
            stats["push_error"] = str(exc)                 # kept marked: the next regular sync sends it
    # Occurrences changed or deleted on their own (their series is on Google by now).
    for row in ctx.db.execute("SELECT o.*, m.remote_href AS master_href FROM events o JOIN events m ON m.id = o.parent_id "
                              "WHERE o.calendar_id = ? AND o.dirty = 1 AND m.remote_href != ''", (cal["id"],)).fetchall():
        o = dict(row)
        try:
            iid = o["remote_href"] or google.instance_id(o["master_href"], o["recurrence_id"])
            if o["deleted"]:
                api.delete(gid, iid)
                with ctx.db:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (o["id"],))
                continue
            master, _ov = _event_dicts(ctx, o["parent_id"])
            ev = model._event(ctx.db.execute("SELECT * FROM events WHERE id = ?", (o["id"],)).fetchone())
            got = api.update(gid, iid, google.to_google(ev, master, o["master_href"]))
            with ctx.db:
                ctx.db.execute("UPDATE events SET remote_href = ?, etag = ? WHERE id = ?", (got.get("id", iid), got.get("etag", ""), o["id"]))
                ctx.db.execute("UPDATE events SET dirty = 0 WHERE id = ? AND updated_at = ?", (o["id"], o["updated_at"]))
            pushed += 1
        except google.AuthError:
            raise
        except google.GoogleError as exc:
            log.warning("calendar: could not send an occurrence to Google: %s", exc)
            stats["push_error"] = str(exc)
    return pushed


# --- ICS subscriptions -------------------------------------------------------------------------------------------------

ICS_TRANSPORT = None        # tests


def sync_ics(ctx, cal) -> dict:
    """Read a published calendar (holidays, a club, a school…): it replaces what was there. Read-only here."""
    kw = {"timeout": 25, "follow_redirects": True, "headers": {"User-Agent": caldav.USER_AGENT}}
    if ICS_TRANSPORT is not None:
        kw["transport"] = ICS_TRANSPORT
    headers = {"If-None-Match": cal["ctag"]} if cal["ctag"] else {}
    try:
        with httpx.Client(**kw) as c:
            r = c.get(cal["remote_url"], headers=headers)
    except httpx.HTTPError as exc:
        raise caldav.DavError(f"cannot reach the address: {type(exc).__name__}") from exc
    if r.status_code == 304:
        with ctx.db:
            ctx.db.execute("UPDATE calendars SET last_sync = ?, last_error = '' WHERE id = ?", (model.now_ts(), cal["id"]))
        return {"pulled": 0}
    if r.status_code != 200:
        raise caldav.DavError(f"the address answered {r.status_code}", r.status_code)
    if len(r.content) > 10 * 1024 * 1024:
        raise caldav.DavError("the calendar is too big (10 MB at most)")
    entries = ical.parse(r.content)
    uids = set()
    with ctx.db:
        for entry in entries:
            uids.add(entry["uid"])
            store_series(ctx, cal["id"], entry["uid"], entry["master"], entry["overrides"], "", "")
        for row in ctx.db.execute("SELECT id, uid FROM events WHERE calendar_id = ? AND parent_id IS NULL", (cal["id"],)).fetchall():
            if row["uid"] not in uids:
                ctx.db.execute("DELETE FROM events WHERE id = ?", (row["id"],))
        ctx.db.execute("UPDATE calendars SET ctag = ?, last_sync = ?, last_error = '' WHERE id = ?",
                       (r.headers.get("etag", ""), model.now_ts(), cal["id"]))
    return {"pulled": len(entries)}


# --- Running -------------------------------------------------------------------------------------------------------------

def _set_status(ctx, account, status, error="", started=None):
    """The account's state after a try: ``last_attempt`` is when it started, ``last_sync`` when a sync last worked."""
    now = model.now_ts()
    with ctx.db:
        ctx.db.execute("UPDATE accounts SET status = ?, last_error = ?, last_attempt = ? WHERE id = ?",
                       (status, error[:300], started or now, account["id"]))
        if status == "ok":
            ctx.db.execute("UPDATE accounts SET last_sync = ? WHERE id = ?", (now, account["id"]))
    if status in ("auth", "error") and account["status"] not in ("auth", "error"):
        try:
            ctx.notify(ctx.t("cal.sync.failed_title"), ctx.t("cal.sync.failed_body", name=account["name"]), "/settings",
                       user_id=account["owner_id"])
        except Exception:
            log.warning("calendar: could not notify about a failing account")


_LOCKS: dict[int, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock(aid) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(int(aid), threading.Lock())


def sync_account(ctx, aid) -> dict:
    """Sync every chosen calendar of an account. Returns the totals and the error (if any); never raises. One account
    is synced by one thread at a time: "Sync now" during a background sync waits for it, then finds nothing left to
    send, so nothing is sent twice."""
    get_account(ctx, aid)                                  # NotFound for someone else's account, before waiting
    with _lock(aid):
        return _sync_account(ctx, get_account(ctx, aid))


def _sync_account(ctx, account) -> dict:
    started = model.now_ts()
    total = {"pulled": 0, "deleted": 0, "pushed": 0, "conflicts": 0, "error": ""}
    cals = [dict(r) for r in ctx.db.execute("SELECT * FROM calendars WHERE account_id = ?", (account["id"],))]
    try:
        if account["kind"] == "google":
            api = _google_api(ctx, account)
            try:
                for cal in cals:
                    try:
                        s = sync_google_calendar(ctx, api, cal)
                    except google.AuthError:
                        raise
                    except google.GoogleError as exc:
                        _cal_error(ctx, cal["id"], str(exc))
                        total["error"] = str(exc)
                        continue
                    for k in ("pulled", "deleted", "pushed", "conflicts"):
                        total[k] += s.get(k, 0)
                    if s.get("push_error"):
                        total["error"] = s["push_error"]
            finally:
                api.close()
        else:
            with caldav.Client(account["url"], account["username"], _secret(ctx, account)) as client:
                for cal in cals:
                    try:
                        s = sync_caldav_calendar(ctx, client, cal)
                    except caldav.AuthError:
                        raise
                    except caldav.DavError as exc:
                        _cal_error(ctx, cal["id"], str(exc))
                        total["error"] = str(exc)
                        continue
                    for k in ("pulled", "deleted", "pushed", "conflicts"):
                        total[k] += s.get(k, 0)
                    if s.get("push_error"):
                        total["error"] = s["push_error"]
    except (caldav.AuthError, google.AuthError) as exc:
        _set_status(ctx, account, "auth", str(exc), started)
        total["error"] = str(exc)
        total["auth"] = True
        return total
    except (caldav.DavError, google.GoogleError, ValueError) as exc:
        _set_status(ctx, account, "error", str(exc), started)
        total["error"] = str(exc)
        return total
    _set_status(ctx, account, "error" if total["error"] else "ok", total["error"], started)
    return total


def pending_push(ctx, account) -> bool:
    """Changes made here since the account was last tried (sent at once). Changes a try could not send are older than
    that try: they wait for the next regular sync, so a server that is down is not called every minute."""
    return ctx.db.execute(
        "SELECT 1 FROM events e JOIN calendars c ON c.id = e.calendar_id WHERE c.account_id = ? AND c.read_only = 0 "
        "AND e.dirty = 1 AND e.updated_at > ? LIMIT 1", (account["id"], account["last_attempt"] or 0)).fetchone() is not None


def account_due(ctx, row, now) -> bool:
    last = row["last_attempt"] or 0
    if row["status"] == "auth" and last and now - last < AUTH_RETRY_HOURS * 3600:
        return False                                       # a refused password is not retried every few minutes
    if not last or now - last >= pull_every_minutes(row["kind"]) * 60 - 30:
        return True
    return pending_push(ctx, row)


def run_due(ctx, force=False):
    """The ``sync`` job (every minute, and at once after a change made here): accounts with changes to send, Google
    accounts not tried for ``GOOGLE_EVERY_MINUTES``, CalDAV / iCloud ones for ``CALDAV_EVERY_MINUTES``, subscriptions
    not read for ``ICS_EVERY_MINUTES``."""
    now = model.now_ts()
    for row in ctx.db.execute("SELECT id, kind, last_attempt, status FROM accounts").fetchall():
        if force or account_due(ctx, row, now):
            try:
                sync_account(ctx, row["id"])
            except Exception:
                log.exception("calendar: account %s failed", row["id"])
    for row in ctx.db.execute("SELECT * FROM calendars WHERE kind = 'ics'").fetchall():
        if force or not row["last_sync"] or now - row["last_sync"] >= ICS_EVERY_MINUTES * 60 - 30:
            try:
                sync_ics(ctx, dict(row))
            except Exception as exc:
                _cal_error(ctx, row["id"], str(exc))
