"""Reading the Meraki Dashboard API (DESIGN.md 26.3). Built on web.request: replay, saving, run record.

Only reading exists: every request is a GET. The API key is the stored token of a name
(`bogo login --api meraki`) and is never shown in an error, a repr or the run record.
"""
from __future__ import annotations

import os
import re
import time
import urllib.parse

from . import web
from .device import Row
from .units import Duration
from .web import Reply

__all__ = ["MerakiSession", "meraki"]

BASE = "https://api.meraki.com/api/v1"
_HOST = urllib.parse.urlsplit(BASE).netloc
_TIMEOUT = Duration(30, "s")  # a page of 1000 devices can take longer than the 10 s of http_get
_MAX_PAGES = 200
_MAX_RETRIES = 5
_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="?next"?', re.IGNORECASE)
_APPLIANCE = ("networkId", "serial", "model", "lastReportedAt")
_UPLINK = ("interface", "status", "ip", "gateway", "publicIp", "primaryDns", "secondaryDns", "ipAssignedBy")


class MerakiSession:
    """A read-only view of one Meraki organisation."""

    def __init__(self, org: str, token: str) -> None:
        self._org = org.strip()
        self._token = token
        self._key = "" if os.environ.get("BOGO_REPLAY") else web.stored_token(token)
        self._found: tuple[str, str] | None = None

    def __repr__(self) -> str:
        org = f"{self._found[1]} ({self._found[0]})" if self._found else self._org or "not looked up yet"
        return f"MerakiSession(org={org!r}, token name={self._token!r})"

    # --- one request, with the wait on "too many requests" ---

    def _ask(self, url: str, params: dict[str, str] | None) -> Reply:
        headers = {"Accept": "application/json", "User-Agent": "bogolang"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        for attempt in range(_MAX_RETRIES + 1):
            reply = web.request(url, params, headers, True, _TIMEOUT, who="meraki", secrets=(self._key,), fail=False)
            if reply.status != 429 or attempt == _MAX_RETRIES:
                break
            try:
                wait = float(reply.headers.get("retry-after", "1"))
            except ValueError:
                wait = 1.0
            time.sleep(min(60.0, max(0.0, wait)))
        if reply.status >= 400:
            tries = f" after {_MAX_RETRIES + 1} tries" if reply.status == 429 else ""
            raise RuntimeError(f"{reply.url} answered with status {reply.status}{tries}. " + web._why(reply.status))
        return reply

    def _list(self, path: str) -> list[Row]:
        return [Row({k: web._cell(v) for k, v in x.items()}) for page in self._pages(path) for x in page]

    # --- the organisation, found once ---

    def _org_found(self) -> tuple[str, str]:
        if self._found is None:
            orgs = self.organizations()
            names = ", ".join(f"{o['name']} ({o['id']})" for o in orgs) or "none"
            if not self._org:
                if len(orgs) != 1:
                    raise ValueError(f"The Meraki key sees {len(orgs)} organisations: {names}. Give one with org=.")
                match = orgs
            else:
                match = [o for o in orgs if o["id"] == self._org or o["name"].lower() == self._org.lower()]
                if len(match) != 1:
                    why = "is not" if not match else "matches more than one organisation"
                    raise ValueError(f"The Meraki organisation '{self._org}' {why} among those the key sees: {names}.")
            self._found = (match[0]["id"], match[0]["name"])
        return self._found

    @property
    def org_id(self) -> str:
        """The organisation's number. Looked up on first use; ValueError when org matches none or several."""
        return self._org_found()[0]

    @property
    def org_name(self) -> str:
        """The organisation's name, looked up as for .org_id."""
        return self._org_found()[1]

    # --- the reads ---

    def organizations(self) -> list[Row]:
        """Every organisation the API key sees, one row each, all pages read."""
        return self._list("/organizations")

    def networks(self) -> list[Row]:
        """The networks of the organisation, one row each, all pages read."""
        return self._list(f"/organizations/{self.org_id}/networks")

    def devices(self) -> list[Row]:
        """The devices of the organisation, one row each, all pages read."""
        return self._list(f"/organizations/{self.org_id}/devices")

    def uplinks(self) -> list[Row]:
        """One row per uplink of each appliance, with the appliance's values beside it."""
        rows: list[Row] = []
        for page in self._pages(f"/organizations/{self.org_id}/appliance/uplink/statuses"):
            for box in page:
                own = {k: web._cell(box.get(k)) for k in _APPLIANCE}
                ups = box.get("uplinks")
                for up in ups if isinstance(ups, list) else []:
                    if isinstance(up, dict):
                            rows.append(Row({**own, **{k: web._cell(up.get(k)) for k in _UPLINK}}))
        return rows

    def _pages(self, path: str) -> list[list[dict[str, object]]]:
        # the JSON of each page, so uplinks keep their nested list
        url: str | None = BASE + path
        params: dict[str, str] | None = {"perPage": "1000"}
        pages: list[list[dict[str, object]]] = []
        for _ in range(_MAX_PAGES):
            assert url is not None
            reply = self._ask(url, params)
            data = reply.data()
            if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
                raise ValueError(f"The answer of {reply.url} is not a list of objects.")
            pages.append(data)
            url, params = _next_page(reply.headers.get("link", "")), None
            if url is None:
                return pages
        raise RuntimeError(f"{BASE + path} still had more pages after {_MAX_PAGES}. Something is wrong; stopped.")

    def get(self, path: str, **params: str) -> Reply:
        """Any other read of the Dashboard API: one request, no paging. path starts with /"""
        if not path.startswith("/") or "://" in path:
            raise ValueError(f"'{path}' is not a Dashboard API path. Give the part after {BASE}, starting with /")
        return self._ask(BASE + path, dict(params) or None)


def _next_page(link: str) -> str | None:
    m = _NEXT.search(link)
    if not m:
        return None
    nxt = m.group(1).strip()
    parts = urllib.parse.urlsplit(nxt)
    if parts.scheme != "https" or parts.netloc.lower() != _HOST:
        raise RuntimeError(f"Meraki gave a next page on another host ({parts.netloc or nxt}). "
                           f"Not followed: the key is only sent to {_HOST}.")
    return nxt


def meraki(org: str = "", token: str = "meraki") -> MerakiSession:
    """A read-only Meraki Dashboard session. org is the name or the number of the organisation;
    it may be left out when the key sees only one. token is the NAME of the stored API key."""
    return MerakiSession(org, token)
