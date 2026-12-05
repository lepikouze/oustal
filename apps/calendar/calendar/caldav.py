"""A small CalDAV client (RFC 4791, RFC 6578 sync-collection, RFC 6764 discovery) over ``httpx``.

Enough for two-way sync with any CalDAV server (Radicale, Nextcloud, Baïkal, Fastmail…) and iCloud (basic
authentication with an app-specific password at https://caldav.icloud.com): discover the calendars of an account, read
changes since the last sync token (or by comparing ETags when the server has no sync-collection), fetch resources in
batches (calendar-multiget), write with ``If-Match`` / ``If-None-Match`` so a concurrent change is never overwritten
blindly, delete.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit

import httpx

NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "cs": "http://calendarserver.org/ns/", "a": "http://apple.com/ns/ical/"}
TIMEOUT = 25
USER_AGENT = "Oustal-Calendar/1.0"
# Tests plug an httpx transport here (never used in production).
TRANSPORT = None


class DavError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class AuthError(DavError):
    pass


class GoneError(DavError):
    """The collection does not exist any more (deleted on the server)."""


class TokenInvalid(DavError):
    """The sync token is no longer valid: read the whole collection again."""


class PreconditionFailed(DavError):
    """The resource changed on the server since we read it (ETag mismatch)."""


def _q(tag):
    p, _, name = tag.partition(":")
    return f"{{{NS[p]}}}{name}"


def _xml(body: str) -> bytes:
    return ('<?xml version="1.0" encoding="utf-8"?>' + body).encode()


PROPFIND_PRINCIPAL = _xml('<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
                          '<d:current-user-principal/><c:calendar-home-set/><d:resourcetype/></d:prop></d:propfind>')
PROPFIND_CALENDARS = _xml('<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:cs="http://calendarserver.org/ns/" '
                          'xmlns:a="http://apple.com/ns/ical/"><d:prop><d:resourcetype/><d:displayname/><a:calendar-color/>'
                          '<cs:getctag/><d:sync-token/><c:supported-calendar-component-set/><d:current-user-privilege-set/>'
                          '</d:prop></d:propfind>')


class Client:
    def __init__(self, url: str, username: str, password: str, transport=None):
        self.url = url.strip()
        if self.url.startswith("webcal://"):
            self.url = "https://" + self.url[len("webcal://"):]
        parts = urlsplit(self.url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise DavError("the address must start with https:// (or http://)")
        kw = {"timeout": TIMEOUT, "follow_redirects": True, "headers": {"User-Agent": USER_AGENT}}
        if transport or TRANSPORT:
            kw["transport"] = transport or TRANSPORT
        self.http = httpx.Client(auth=httpx.BasicAuth(username, password), **kw)

    def close(self):
        self.http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --- Plumbing --------------------------------------------------------------------------------------------------------
    def request(self, method, url, body=None, headers=None, ok=(200, 201, 204, 207)):
        h = {"Content-Type": "application/xml; charset=utf-8"} if body is not None and method in ("PROPFIND", "REPORT", "MKCALENDAR") else {}
        h.update(headers or {})
        try:
            r = self.http.request(method, url, content=body, headers=h)
        except httpx.HTTPError as exc:
            raise DavError(f"cannot reach the server: {type(exc).__name__}") from exc
        if r.status_code == 401:
            raise AuthError("the server refused the user name or password", r.status_code)
        if r.status_code == 412:
            raise PreconditionFailed("changed on the server", 412)
        if r.status_code in (404, 410) and method in ("PROPFIND", "REPORT"):
            raise GoneError("not found on the server", r.status_code)
        if r.status_code not in ok:
            raise DavError(f"{method} answered {r.status_code}", r.status_code)
        return r

    def _multistatus(self, r):
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError as exc:
            raise DavError(f"the server sent unreadable XML: {exc}") from exc
        base = str(r.url)
        out = []
        for resp in root.findall("d:response", NS):
            href = resp.findtext("d:href", default="", namespaces=NS).strip()
            status = resp.findtext("d:status", default="", namespaces=NS)
            props = {}
            for ps in resp.findall("d:propstat", NS):
                st = ps.findtext("d:status", default="", namespaces=NS)
                if " 200" not in st:
                    continue
                prop = ps.find("d:prop", NS)
                if prop is not None:
                    for child in prop:
                        props[child.tag] = child
            out.append({"href": urljoin(base, href), "status": status, "props": props})
        return out

    def propfind(self, url, body, depth="0"):
        return self._multistatus(self.request("PROPFIND", url, body, {"Depth": depth}))

    # --- Discovery ------------------------------------------------------------------------------------------------------
    def discover(self) -> list[dict]:
        """The calendars (VEVENT collections) of the account, found from the address given."""
        start = self.url
        if urlsplit(start).path in ("", "/"):
            try:
                found = self.propfind(urljoin(start, "/.well-known/caldav"), PROPFIND_PRINCIPAL)
                if found:
                    start = found[0]["href"]
            except GoneError:
                pass
            except DavError as exc:
                if isinstance(exc, AuthError):
                    raise
        props = self.propfind(start, PROPFIND_PRINCIPAL)
        if not props:
            raise DavError("the server gave no answer to discovery")
        first = props[0]["props"]
        rtype = first.get(_q("d:resourcetype"))
        if rtype is not None and rtype.find("c:calendar", NS) is not None:
            return [c for c in self._calendars(start, "0")]
        home = self._href(first.get(_q("c:calendar-home-set")), start)
        if home is None:
            principal = self._href(first.get(_q("d:current-user-principal")), start)
            if principal is None:
                raise DavError("no CalDAV account found at this address")
            p2 = self.propfind(principal, PROPFIND_PRINCIPAL)
            home = self._href(p2[0]["props"].get(_q("c:calendar-home-set")), principal) if p2 else None
        if home is None:
            raise DavError("no calendar home found for this account")
        return self._calendars(home, "1")

    @staticmethod
    def _href(el, base):
        if el is None:
            return None
        h = el.findtext("d:href", default="", namespaces=NS).strip()
        return urljoin(base, h) if h else None

    def _calendars(self, url, depth) -> list[dict]:
        out = []
        for item in self.propfind(url, PROPFIND_CALENDARS, depth):
            p = item["props"]
            rtype = p.get(_q("d:resourcetype"))
            if rtype is None or rtype.find("c:calendar", NS) is None:
                continue
            comps = p.get(_q("c:supported-calendar-component-set"))
            names = {c.get("name", "").upper() for c in comps.findall("c:comp", NS)} if comps is not None else {"VEVENT"}
            if "VEVENT" not in names:
                continue
            privs = p.get(_q("d:current-user-privilege-set"))
            writable = True
            if privs is not None:
                tags = {el.tag for el in privs.iter()}
                writable = any(t in tags for t in (_q("d:write"), _q("d:write-content"), _q("d:all"), _q("d:bind")))
            color = (p.get(_q("a:calendar-color")).text or "").strip()[:7] if p.get(_q("a:calendar-color")) is not None else ""
            out.append({"url": item["href"], "name": (p.get(_q("d:displayname")).text or "").strip() if p.get(_q("d:displayname")) is not None else "",
                        "color": color, "ctag": _text(p.get(_q("cs:getctag"))), "sync_token": _text(p.get(_q("d:sync-token"))),
                        "read_only": not writable})
        return out

    def calendar_state(self, url) -> dict:
        """ctag and sync token of a collection (GoneError when it was deleted)."""
        found = self.propfind(url, PROPFIND_CALENDARS, "0")
        if not found:
            raise GoneError("not found on the server", 404)
        p = found[0]["props"]
        return {"ctag": _text(p.get(_q("cs:getctag"))), "sync_token": _text(p.get(_q("d:sync-token")))}

    # --- Reading changes ------------------------------------------------------------------------------------------------
    def sync_collection(self, url, token):
        """RFC 6578: ``(changed [(href, etag)], deleted [href], new token)`` since ``token`` ("" = everything)."""
        body = _xml('<d:sync-collection xmlns:d="DAV:"><d:sync-token>' + _esc(token or "") + '</d:sync-token>'
                    '<d:sync-level>1</d:sync-level><d:prop><d:getetag/></d:prop></d:sync-collection>')
        try:
            r = self.request("REPORT", url, body, {"Depth": "1"})
        except DavError as exc:
            if exc.status in (403, 409) or (exc.status == 400 and token):
                raise TokenInvalid("the sync token is no longer valid", exc.status) from exc
            raise
        changed, deleted = [], []
        for item in self._multistatus(r):
            if item["href"].rstrip("/") == url.rstrip("/"):
                continue
            if " 404" in item["status"] or " 410" in item["status"]:
                deleted.append(item["href"])
                continue
            etag = _text(item["props"].get(_q("d:getetag")))
            if etag or item["props"]:
                changed.append((item["href"], etag))
        try:
            root = ET.fromstring(r.content)
            new_token = (root.findtext("d:sync-token", default="", namespaces=NS) or "").strip()
        except ET.ParseError:
            new_token = ""
        return changed, deleted, new_token

    def etags(self, url) -> dict:
        """Every event resource of a collection with its ETag (when the server has no sync-collection)."""
        body = _xml('<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/></d:prop>'
                    '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"/></c:comp-filter></c:filter>'
                    '</c:calendar-query>')
        r = self.request("REPORT", url, body, {"Depth": "1"})
        return {i["href"]: _text(i["props"].get(_q("d:getetag"))) for i in self._multistatus(r)
                if i["href"].rstrip("/") != url.rstrip("/") and " 200" in (i["status"] or " 200")}

    def multiget(self, url, hrefs) -> dict:
        """``{href: (etag, ics text)}`` for many resources at once."""
        out = {}
        hrefs = list(hrefs)
        for i in range(0, len(hrefs), 50):
            chunk = hrefs[i:i + 50]
            refs = "".join(f"<d:href>{_esc(urlsplit(h).path)}</d:href>" for h in chunk)
            body = _xml('<c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/>'
                        f'<c:calendar-data/></d:prop>{refs}</c:calendar-multiget>')
            r = self.request("REPORT", url, body, {"Depth": "1"})
            for item in self._multistatus(r):
                data = item["props"].get(_q("c:calendar-data"))
                if data is not None and data.text:
                    out[item["href"]] = (_text(item["props"].get(_q("d:getetag"))), data.text)
        return out

    def get(self, href):
        r = self.request("GET", href, ok=(200,))
        return r.headers.get("etag", ""), r.text

    # --- Writing ----------------------------------------------------------------------------------------------------------
    def put(self, href, data: bytes, etag: str = "", create: bool = False) -> str:
        """Write a resource: ``create`` adds ``If-None-Match: *``, else ``If-Match`` with the ETag we last saw.
        Returns the new ETag ("" when the server does not say: read it again before the next write)."""
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        if create:
            headers["If-None-Match"] = "*"
        elif etag:
            headers["If-Match"] = etag
        r = self.request("PUT", href, data, headers, ok=(200, 201, 204))
        return r.headers.get("etag", "")

    def delete(self, href, etag: str = ""):
        headers = {"If-Match": etag} if etag else {}
        try:
            self.request("DELETE", href, None, headers, ok=(200, 204, 404, 410))
        except PreconditionFailed:
            raise

    def mkcalendar(self, url, name, color=""):
        """Make a calendar collection (used by tests and to add a calendar on the server)."""
        extra = f"<a:calendar-color>{_esc(color)}</a:calendar-color>" if color else ""
        body = _xml('<c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/">'
                    f'<d:set><d:prop><d:displayname>{_esc(name)}</d:displayname>{extra}'
                    '<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                    '</d:prop></d:set></c:mkcalendar>')
        self.request("MKCALENDAR", url, body, ok=(200, 201))


def _text(el) -> str:
    return (el.text or "").strip() if el is not None else ""


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
