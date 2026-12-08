"""Reading a device over RESTCONF (DESIGN.md 26.4). Built on web.request: replay, saving, run record.

Only reading exists: every request is a GET. The device login is the stored one (device._login),
read at the first request and never in a replay. The password and the Basic value it makes are
never shown in an error, a repr, the run record or a saved replay file.
"""
from __future__ import annotations

import base64
import os
import re

from . import device, web
from .device import Device
from .units import Duration
from .web import Reply

__all__ = ["RestSession", "restconf"]

PLATFORMS = ("iosxe", "nxos")
_TIMEOUT = Duration(30, "s")  # a large tree (the whole native config) can take more than 10 s
_BAD_PATH = re.compile(r"://|\.\.|\s|[?#]")
_TURN_ON = {"iosxe": "on IOS-XE: `restconf` and `ip http secure-server`", "nxos": "on NX-OS: `feature restconf`"}


class RestSession:
    """A read-only RESTCONF view of one device."""

    def __init__(self, d: Device, verify: bool) -> None:
        self.device = d
        self._verify = verify
        self._host = f"[{d.ip}]" if d.ip.version == 6 else str(d.ip)
        self._auth: tuple[str, str] | None = None  # password, Basic value: read at the first request

    def __repr__(self) -> str:
        return f"RestSession(device={self.device.name!r}, https://{self._host}/restconf, verify={self._verify})"

    def _login(self) -> tuple[str, str]:
        if self._auth is None:
            user, password, _ = device._login(self.device)  # the enable secret is not used
            if ":" in user:
                raise ValueError(f"The stored login user of {self.device.name} holds a ':', "
                                 "which HTTP Basic authentication cannot carry.")
            pw = password.reveal()
            self._auth = (pw, base64.b64encode(f"{user}:{pw}".encode("utf-8")).decode("ascii"))
        return self._auth

    def get(self, path: str) -> Reply:
        """One GET of https://<device>/restconf/data/<path>, path as in the data model,
        for example "ietf-interfaces:interfaces"."""
        path = path[1:] if path.startswith("/") else path
        if not path or _BAD_PATH.search(path):
            raise ValueError(f"'{path}' is not a RESTCONF path. Write it as in the data model, for example "
                             "ietf-interfaces:interfaces, with no space, line break, '..', '?', '#' or '://'.")
        url = f"https://{self._host}/restconf/data/{path}"
        headers = {"Accept": "application/yang-data+json", "User-Agent": "bogolang"}
        secrets: tuple[str, ...] = ()
        if not os.environ.get("BOGO_REPLAY"):
            secrets = self._login()
            headers["Authorization"] = f"Basic {secrets[1]}"
        name = self.device.name
        try:
            reply = web.request(url, None, headers, self._verify, _TIMEOUT, who=name, secrets=secrets, fail=False)
        except RuntimeError as e:
            text = str(e)
            if not text.startswith(f"{url} could not be read:"):
                raise
            if "CERTIFICATE_VERIFY_FAILED" in text:
                raise RuntimeError(f"{text} The certificate of {name} is not trusted by this computer. If the device "
                                   "signed it itself, use restconf(d, verify=False).") from None
            raise RuntimeError(f"{text} {name} does not answer on HTTPS port 443: RESTCONF may be off "
                               f"({_TURN_ON[self.device.platform]}).") from None
        if reply.status < 400:
            return reply
        why = {401: "the device refused the login. Check the stored login with bogo login.",
               404: f"the device has nothing at this path, or RESTCONF is not turned on "
                    f"({_TURN_ON[self.device.platform]})."}.get(reply.status, "")
        if not why:
            try:  # RESTCONF says what was wrong in its own error body
                why = reply.value("ietf-restconf:errors.error.0.error-message")
            except ValueError:
                why = ""
            for s in secrets:
                why = why.replace(s, "***")
        raise RuntimeError(f"{url} answered with status {reply.status}" + (f": {why}" if why else "."))


def restconf(d: Device, verify: bool = True) -> RestSession:
    """A read-only RESTCONF session to a device, with its stored login. Nothing is sent yet."""
    if d.platform not in PLATFORMS:
        raise ValueError(f"RESTCONF in Bogolang is for the platforms {' and '.join(PLATFORMS)}. "
                         f"{d.name} has platform '{d.platform}'.")
    return RestSession(d, verify)
