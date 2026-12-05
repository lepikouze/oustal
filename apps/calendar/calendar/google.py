"""Google Calendar: OAuth 2 (authorisation code, offline access) and the Calendar API v3 over ``httpx``.

The administrator enters the OAuth client id and secret of a Google Cloud project once (Calendar settings); each person
then clicks "Connect Google". Tokens are sealed by the core before they are stored. Sync is incremental: the first
listing of a calendar ends with a ``nextSyncToken``; later listings ask only for what changed since (``syncToken``), and
an answer 410 Gone means the token expired: list everything again.
"""
from __future__ import annotations

import time
from datetime import date, datetime
from urllib.parse import quote, urlencode

import httpx

from . import recur

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar"
TIMEOUT = 25
TRANSPORT = None          # tests plug a transport here


class GoogleError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class AuthError(GoogleError):
    pass


class Gone(GoogleError):
    pass


class Conflict(GoogleError):
    pass


def _client():
    kw = {"timeout": TIMEOUT}
    if TRANSPORT is not None:
        kw["transport"] = TRANSPORT
    return httpx.Client(**kw)


def auth_url(client_id: str, redirect_uri: str, state: str) -> str:
    return AUTH_URL + "?" + urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
                                       "scope": SCOPE, "access_type": "offline", "prompt": "consent",
                                       "include_granted_scopes": "true", "state": state})


def _token_call(data: dict) -> dict:
    with _client() as c:
        try:
            r = c.post(TOKEN_URL, data=data)
        except httpx.HTTPError as exc:
            raise GoogleError(f"cannot reach Google: {type(exc).__name__}") from exc
    if r.status_code in (400, 401):
        raise AuthError("Google refused the authorisation: " + (r.json().get("error", "") if r.headers.get("content-type", "").startswith("application/json") else str(r.status_code)), r.status_code)
    if r.status_code != 200:
        raise GoogleError(f"token endpoint answered {r.status_code}", r.status_code)
    body = r.json()
    return {"access_token": body["access_token"], "refresh_token": body.get("refresh_token", ""),
            "expires_at": time.time() + int(body.get("expires_in", 3600)) - 60}


def exchange_code(client_id, client_secret, code, redirect_uri) -> dict:
    return _token_call({"code": code, "client_id": client_id, "client_secret": client_secret,
                        "redirect_uri": redirect_uri, "grant_type": "authorization_code"})


def refresh(client_id, client_secret, refresh_token) -> dict:
    got = _token_call({"refresh_token": refresh_token, "client_id": client_id, "client_secret": client_secret,
                       "grant_type": "refresh_token"})
    got["refresh_token"] = got["refresh_token"] or refresh_token
    return got


class Api:
    """Calls with the access token, refreshed when it expires (``on_tokens`` saves the new one)."""

    def __init__(self, tokens: dict, client_id: str, client_secret: str, on_tokens=None):
        self.tokens = dict(tokens)
        self.client_id, self.client_secret = client_id, client_secret
        self.on_tokens = on_tokens
        self.http = _client()

    def close(self):
        self.http.close()

    def _refresh(self):
        if not self.tokens.get("refresh_token"):
            raise AuthError("no refresh token: connect Google again")
        self.tokens = refresh(self.client_id, self.client_secret, self.tokens["refresh_token"])
        if self.on_tokens:
            self.on_tokens(self.tokens)

    def call(self, method, path, params=None, json=None, headers=None, ok=(200, 204)):
        if self.tokens.get("expires_at", 0) <= time.time():
            self._refresh()
        for attempt in (1, 2):
            h = {"Authorization": f"Bearer {self.tokens['access_token']}", **(headers or {})}
            try:
                r = self.http.request(method, API + path, params=params, json=json, headers=h)
            except httpx.HTTPError as exc:
                raise GoogleError(f"cannot reach Google: {type(exc).__name__}") from exc
            if r.status_code == 401 and attempt == 1:
                self._refresh()
                continue
            break
        if r.status_code == 401:
            raise AuthError("Google refused the access token", 401)
        if r.status_code == 410:
            raise Gone("sync token expired", 410)
        if r.status_code == 412:
            raise Conflict("changed on Google since the last sync", 412)
        if r.status_code == 404 and method in ("GET", "PUT", "PATCH", "DELETE"):
            raise Gone("not found on Google", 404)
        if r.status_code not in ok:
            raise GoogleError(f"Google answered {r.status_code}", r.status_code)
        return r.json() if r.content else {}

    def calendars(self) -> list[dict]:
        out, token = [], None
        while True:
            body = self.call("GET", "/users/me/calendarList", params={"pageToken": token} if token else None)
            for c in body.get("items", []):
                out.append({"url": c["id"], "name": c.get("summaryOverride") or c.get("summary", ""), "color": c.get("backgroundColor", ""),
                            "read_only": c.get("accessRole") not in ("owner", "writer"), "primary": bool(c.get("primary"))})
            token = body.get("nextPageToken")
            if not token:
                return out

    def events(self, cal_id, sync_token=""):
        """``(items, next sync token)``: everything (deleted included) since ``sync_token``, or all of it."""
        items, page = [], None
        while True:
            params = {"maxResults": 250, "showDeleted": "true"}
            if sync_token:
                params["syncToken"] = sync_token
            if page:
                params["pageToken"] = page
            body = self.call("GET", f"/calendars/{quote(cal_id, safe='')}/events", params=params)
            items.extend(body.get("items", []))
            page = body.get("nextPageToken")
            if not page:
                return items, body.get("nextSyncToken", "")

    def get(self, cal_id, event_id):
        return self.call("GET", f"/calendars/{quote(cal_id, safe='')}/events/{quote(event_id, safe='')}")

    def insert(self, cal_id, body):
        return self.call("POST", f"/calendars/{quote(cal_id, safe='')}/events", json=body)

    def update(self, cal_id, event_id, body, etag=""):
        return self.call("PUT", f"/calendars/{quote(cal_id, safe='')}/events/{quote(event_id, safe='')}", json=body,
                         headers={"If-Match": etag} if etag else None)

    def delete(self, cal_id, event_id, etag=""):
        try:
            self.call("DELETE", f"/calendars/{quote(cal_id, safe='')}/events/{quote(event_id, safe='')}",
                      headers={"If-Match": etag} if etag else None, ok=(200, 204))
        except Gone:
            pass


# --- Mapping ---------------------------------------------------------------------------------------------------------

def _when(value: dict, default_tz: str):
    """A Google start/end → (value, all_day, tz)."""
    if "date" in value:
        return date.fromisoformat(value["date"]), True, default_tz
    dt = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    tz = value.get("timeZone") or default_tz
    if not recur.valid_zone(tz):
        tz = default_tz
    return dt.astimezone(recur.UTC), False, tz


def _ex_stamp(token: str, params: str, all_day: bool, tz_name: str) -> str:
    token = token.strip()
    if "TZID=" in params and not token.endswith("Z") and "T" in token:
        tz = params.split("TZID=", 1)[1].split(";")[0]
        return recur.stamp_of(recur.parse_stamp(token, recur.zone(tz)), all_day)
    v = recur.parse_stamp(token, recur.zone(tz_name))
    return recur.stamp_of(v, all_day)


def from_google(item: dict, default_tz: str) -> dict:
    """A Google event → our fields (``recurrence_id`` set for an exception of a series)."""
    start, all_day, tz = _when(item["start"], default_tz)
    end, _ad, _tz = _when(item.get("end") or item["start"], default_tz)
    rrule, exdates = "", []
    for line in item.get("recurrence", []) or []:
        head, _, value = line.partition(":")
        name, _, params = head.partition(";")
        if name.upper() == "RRULE":
            rrule = recur.clean_rule(value, all_day, tz)
        elif name.upper() == "EXDATE":
            for tok in value.split(","):
                try:
                    exdates.append(_ex_stamp(tok, params, all_day, tz))
                except ValueError:
                    pass
    rem = item.get("reminders") or {}
    reminders = [10] if rem.get("useDefault", True) and not all_day else [int(o.get("minutes", 0)) for o in rem.get("overrides", []) or []]
    rid = ""
    if item.get("recurringEventId") and item.get("originalStartTime"):
        ost, oad, _ = _when(item["originalStartTime"], tz)
        rid = recur.stamp_of(ost, oad)
    return {"title": item.get("summary", ""), "notes": item.get("description", ""), "location": item.get("location", ""),
            "all_day": all_day, "start": start, "end": end, "tz": tz, "rrule": rrule, "exdates": exdates,
            "reminders": sorted(set(reminders)), "remote_updated": (item.get("updated") or "")[:19] + "Z" if item.get("updated") else "",
            "recurrence_id": rid, "cancelled": item.get("status") == "cancelled"}


def _gwhen(value, all_day, tz):
    if all_day:
        return {"date": (value if not isinstance(value, datetime) else value.date()).isoformat()}
    return {"dateTime": value.astimezone(recur.zone(tz)).isoformat(), "timeZone": tz}


def to_google(ev: dict, master: dict | None = None, master_remote_id: str = "") -> dict:
    body = {"summary": ev.get("title") or "", "description": ev.get("notes") or "", "location": ev.get("location") or "",
            "start": _gwhen(ev["start"], ev["all_day"], ev["tz"]), "end": _gwhen(ev["end"], ev["all_day"], ev["tz"]),
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": int(m)} for m in (ev.get("reminders") or [])[:5]]}}
    if master is None:
        rec = []
        if ev.get("rrule"):
            rec.append("RRULE:" + ev["rrule"])
            for st in sorted(ev.get("exdates") or []):
                v = recur.parse_stamp(st, recur.zone(ev["tz"]))
                if ev["all_day"]:
                    rec.append(f"EXDATE;VALUE=DATE:{st}")
                else:
                    rec.append(f"EXDATE;TZID={ev['tz']}:{v.astimezone(recur.zone(ev['tz'])).strftime('%Y%m%dT%H%M%S')}")
        body["recurrence"] = rec
    else:
        body["recurringEventId"] = master_remote_id
        orig = recur.parse_stamp(ev["recurrence_id"], recur.zone(master["tz"]))
        body["originalStartTime"] = _gwhen(orig, master["all_day"], master["tz"])
    return body


def instance_id(master_remote_id: str, stamp: str) -> str:
    """Google names an occurrence of a series ``<series id>_<start>`` (``20261201T080000Z``, or ``20261201`` all day)."""
    return f"{master_remote_id}_{stamp}"
