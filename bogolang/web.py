"""Reading a web API (DESIGN.md 26.1 and 26.2). Meraki, RESTCONF and the API inventory sit on this.

Only reading exists here: every request is a GET. A token is never written in a program.
It is stored once with `bogo login --api NAME` and a program gives its name.

The one exception is webhook() at the end (DESIGN.md 29.4): it posts one text to one stored address.

With BOGO_REPLAY set nothing connects: each answer is read from
<folder>/web/<slug of the address>.json. BOGO_SAVE_REPLAY writes those files.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import clock, device
from .device import Row
from .units import Duration

__all__ = ["Reply", "http_get", "webhook"]

_TEN_SECONDS = Duration(10, "s")
_warned: set[str] = set()  # hosts already named in the "certificate not checked" note


# --- stored tokens -----------------------------------------------------------------------------

def _keyring() -> object:
    try:
        import keyring
    except ImportError:
        raise device._missing("keyring") from None
    return keyring


def _name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise ValueError(f"'{name}' is not a name for a stored token. Use letters, digits, dot, dash and underscore.")
    return f"api:{name}"


def store_token(name: str, value: str) -> None:
    """Keep a token or an API key in the operating system's protected store (for `bogo login --api`)."""
    if not value.strip():
        raise ValueError("Nothing stored: the token is empty.")
    _plain_token(value.strip())
    _keyring().set_password("bogolang", _name(name), value.strip())  # type: ignore[attr-defined]


def forget_token(name: str) -> None:
    k = _keyring()
    if k.get_password("bogolang", _name(name)) is None:  # type: ignore[attr-defined]
        raise ValueError(f"No token is stored under the name '{name}'.")
    k.delete_password("bogolang", _name(name))  # type: ignore[attr-defined]


def stored_token(name: str) -> str:
    """The stored token of that name. Not needed, and not read, in a replay."""
    value = _keyring().get_password("bogolang", _name(name))  # type: ignore[attr-defined]
    if not value:
        raise RuntimeError(f"No token is stored under the name '{name}'. Store it first with: bogo login --api {name}")
    _plain_token(str(value))
    return str(value)


def _plain_token(value: str) -> None:
    """A token is one run of visible signs. Anything else cannot go in a header, and an error
    about it would show the token in a form the masking does not know."""
    if not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ValueError("The token holds a space, a line break or a sign that is not plain text. "
                         "Store it again with bogo login --api.")


# --- the answer --------------------------------------------------------------------------------

class Reply:
    """What a server answered. .rows() and .value() read it as JSON."""
    __slots__ = ("status", "text", "url", "headers")

    def __init__(self, status: int, text: str, url: str, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.text = text
        self.url = url
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    def __repr__(self) -> str:
        return f"Reply({self.status}, {len(self.text)} characters, {self.url})"

    def data(self) -> object:
        """The answer read as JSON: a dict, a list or a plain value. ValueError when it is not JSON."""
        try:
            return json.loads(self.text)
        except ValueError:
            raise ValueError(f"The answer of {self.url} is not JSON. It starts with: {self.text[:60]!r}") from None

    def _at(self, path: str) -> object:
        here = self.data()
        for step in [p for p in path.split(".") if p]:
            if isinstance(here, dict):
                if step not in here:
                    raise ValueError(f"The answer of {self.url} has no '{step}' in '{path}'. "
                                     f"Names there: {', '.join(map(str, here)) or 'none'}.")
                here = here[step]
            elif isinstance(here, list):
                if not step.isdigit() or int(step) >= len(here):
                    raise ValueError(f"The answer of {self.url} has a list of {len(here)} at '{step}' in '{path}'. "
                                     "Give a position from 0.")
                here = here[int(step)]
            else:
                raise ValueError(f"The answer of {self.url} has a plain value before '{step}' in '{path}'.")
        return here

    def rows(self, key: str = "") -> list[Row]:
        """The answer as rows, when it is a JSON list of objects. key names the list when it sits
        inside an object, as in .rows("items")."""
        found = self._at(key)
        if not isinstance(found, list) or not all(isinstance(x, dict) for x in found):
            kind = "an object with the names " + ", ".join(map(str, found)) if isinstance(found, dict) \
                else "a list of plain values" if isinstance(found, list) else "one plain value"
            raise ValueError(f"The answer of {self.url} is not a list of objects{' at ' + key if key else ''}: "
                             f"it is {kind}. Use .rows(\"name\") for a list inside an object, or .value(...).")
        return [Row({str(k): _cell(v) for k, v in x.items()}) for x in found]

    def value(self, path: str) -> str:
        """One value of the JSON answer, as text. The path is written a.b.0.c"""
        return _cell(self._at(path))


def _cell(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    if isinstance(v, float) and v.is_integer():
        return str(int(v))  # 20.0 reads as 20, as in an inventory file
    return v if isinstance(v, str) else str(v)


# --- one request -------------------------------------------------------------------------------

class _SameHostOnly(urllib.request.HTTPRedirectHandler):
    """Python follows a redirect and carries the Authorization header along. A token must never
    be sent to another host, so a redirect is followed only to the same host and the same scheme."""

    def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object,
                         newurl: str) -> urllib.request.Request | None:
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (new.scheme, new.hostname, new.port) != (old.scheme, old.hostname, old.port):
            raise RuntimeError(f"the server redirects to {new.scheme}://{new.netloc}, which is another address. "
                               "It was not followed, so that a token is never sent elsewhere.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)  # type: ignore[arg-type]


def _fetch(url: str, headers: dict[str, str], verify: bool, seconds: float) -> tuple[int, str, dict[str, str]]:
    """The one function that talks to the network. Not covered by the tests: they replace it."""
    context = ssl.create_default_context()
    if not verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _SameHostOnly())
    try:
        with opener.open(request, timeout=seconds) as r:
            return int(r.status), r.read().decode("utf-8", "replace"), dict(r.headers.items())
    except urllib.error.HTTPError as e:  # the server answered, with a status of 400 or more
        return int(e.code), e.read().decode("utf-8", "replace"), dict(e.headers.items())


def download(url: str, to: Path, seconds: float = 60.0) -> None:
    """Fetch a public file into `to`. No token is ever sent here, so a redirect to another host is
    followed (a release file is served from a second address). Not covered by the tests: they replace it."""
    request = urllib.request.Request(url, headers={"User-Agent": "bogolang"}, method="GET")
    with urllib.request.urlopen(request, timeout=seconds, context=ssl.create_default_context()) as r, open(to, "wb") as f:
        while block := r.read(1 << 20):
            f.write(block)


def download_small(url: str, limit: int, seconds: float = 60.0) -> bytes:
    """Fetch a small public file into memory, as download does. ValueError when it is larger than
    `limit` bytes: then the rest is not read."""
    request = urllib.request.Request(url, headers={"User-Agent": "bogolang"}, method="GET")
    with urllib.request.urlopen(request, timeout=seconds, context=ssl.create_default_context()) as r:
        length = r.headers.get("Content-Length", "")
        if length.isdigit() and int(length) > limit:
            raise ValueError(f"the file holds {length} bytes, more than {limit}")
        data: bytes = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"the file holds more than {limit} bytes")
    return data


class _Network(Exception):
    """The function that talks to the network failed."""


def _slug(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    plain = re.sub(r"[^a-z0-9]+", "_", f"{parts.netloc}{parts.path}".lower()).strip("_")[:80]
    # the readable part is for the engineer; the mark after it keeps two different addresses in two files
    return f"{plain}_{hashlib.sha1(url.encode('utf-8')).hexdigest()[:8]}"


def request(url: str, params: dict[str, str] | None, headers: dict[str, str], verify: bool, timeout: Duration,
            who: str = "", secrets: tuple[str, ...] = (), fail: bool = True) -> Reply:
    """One GET, with replay, saving and the run record. Used by http_get, Meraki, RESTCONF, the API inventory.
    secrets: texts that must never appear in an error. fail: an answer of 400 or more is an error."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"'{url}' is not a web address. It must start with https:// or http://")
    url = urllib.parse.urldefrag(url).url
    if params:
        query = urllib.parse.urlencode(sorted(params.items()))
        url += ("&" if parts.query else "?") + query
    who = who or parts.hostname or ""
    start, t0 = clock.now_utc(), time.monotonic()

    def done(error: str) -> None:
        device._RECORD.append(device.RecordEntry(who, f"GET {url}", start, time.monotonic() - t0, not error, error))

    def hide(text: str) -> str:
        for s in secrets:
            text = text.replace(s, "***") if s else text
        return text

    try:
        replay = os.environ.get("BOGO_REPLAY")
        if replay:
            f = Path(replay) / "web" / f"{_slug(url)}.json"
            if not f.is_file():
                raise RuntimeError(f"Replay mode has no saved answer for {url}. The file needed is {f}.")
            try:
                saved = json.loads(f.read_text(encoding="utf-8"))
                status, text, got = int(saved["status"]), str(saved["text"]), dict(saved.get("headers", {}))
            except (ValueError, KeyError, TypeError):
                raise RuntimeError(f"The saved answer {f} is damaged. It must be JSON with \"status\" and "
                                   "\"text\".") from None
        else:
            if not verify and who not in _warned:
                _warned.add(who)
                print(f"bogo: the certificate of {who} is not checked (verify=False).", file=sys.stderr)
            try:
                status, text, got = _fetch(url, headers, verify, timeout.value)
            except Exception as e:
                raise _Network(str(e) or type(e).__name__) from None
            save = os.environ.get("BOGO_SAVE_REPLAY")
            if save:
                folder = Path(save) / "web"
                folder.mkdir(parents=True, exist_ok=True)
                keep = {k: hide(v) for k, v in got.items() if k.lower() in ("link", "retry-after", "content-type")}
                (folder / f"{_slug(url)}.json").write_text(  # a server may repeat the token in its answer
                    json.dumps({"status": status, "text": hide(text), "headers": keep}, ensure_ascii=False),
                    encoding="utf-8")
    except _Network as e:
        done(hide(str(e)))
        raise RuntimeError(f"{url} could not be read: {hide(str(e))}") from None
    except Exception as e:
        message = hide(str(e) or type(e).__name__)
        done(message)
        if message == str(e):
            raise
        raise RuntimeError(message) from None
    if status >= 400:
        done(f"status {status}")  # also when the caller deals with it itself (fail=False)
        if fail:
            raise RuntimeError(f"{url} answered with status {status}. " + _why(status))
    else:
        done("")
    return Reply(status, text, url, got)


def _why(status: int) -> str:
    return {401: "The token is missing or not accepted.", 403: "The token is not allowed to read this.",
            404: "Nothing is at this address.", 429: "Too many requests: wait and try again."}.get(status, "")


def http_get(url: str, token: str = "", params: dict[str, str] | None = None, verify: bool = True,
             timeout: Duration = _TEN_SECONDS) -> Reply:
    """Read a web address. token is the NAME of a token stored with `bogo login --api NAME`."""
    headers = {"Accept": "application/json", "User-Agent": "bogolang"}
    secret = ""
    if token and not os.environ.get("BOGO_REPLAY"):
        secret = stored_token(token)
        headers["Authorization"] = f"Bearer {secret}"
    return request(url, params, headers, verify, timeout, secrets=(secret,))


# --- webhook: the one thing that is sent ------------------------------------------------------

def _hook(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise ValueError(f"'{name}' is not a name for a stored webhook. Use letters, digits, dot, dash and underscore.")
    return f"webhook:{name}"


def _plain_address(url: str) -> None:
    """The address of a webhook is a secret: whoever has it can post. No message here may show it."""
    if not url:
        raise ValueError("Nothing stored: the address is empty.")
    if re.search(r"[\x00-\x20\x7f]", url):
        raise ValueError("The address of the webhook holds a space, a line break or a sign that is not plain text.")
    try:
        parts = urllib.parse.urlsplit(url)
        ok = parts.scheme == "https" and bool(parts.hostname)
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("The address of a webhook must start with https:// and name a host. "
                         "Over plain http the address, which is a secret, would travel in clear.")


def store_webhook(name: str, url: str) -> None:
    """Keep the address of a webhook in the operating system's protected store (for `bogo login --webhook`)."""
    key = _hook(name)
    _plain_address(url.strip())
    _keyring().set_password("bogolang", key, url.strip())  # type: ignore[attr-defined]


def forget_webhook(name: str) -> None:
    k = _keyring()
    if k.get_password("bogolang", _hook(name)) is None:  # type: ignore[attr-defined]
        raise ValueError(f"No webhook is stored under the name '{name}'.")
    k.delete_password("bogolang", _hook(name))  # type: ignore[attr-defined]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A webhook that redirects is not followed: the text would go to an address nobody stored."""

    def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object,
                         newurl: str) -> urllib.request.Request | None:
        return None  # urllib then reports the 3xx status itself


def _post(url: str, body: bytes, seconds: float) -> int:
    """The one function that sends. Not covered by the tests: they replace it. Gives the status."""
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "bogolang"})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=seconds) as r:
            return int(r.status)
    except urllib.error.HTTPError as e:
        return int(e.code)


def webhook(name: str, text: str) -> None:
    """Post one text to the webhook stored with `bogo login --webhook NAME`. It leaves the computer
    and cannot be taken back. With `bogo run --dry` or `--replay` it is shown and not sent."""
    key = _hook(name)
    if not text.strip():
        raise ValueError("webhook: the text is empty. Nothing was sent.")
    if os.environ.get("BOGO_DRY") == "1":
        print(f"DRY RUN: webhook {name} would post this text. Nothing is sent.")
        print(text)
        return
    if os.environ.get("BOGO_REPLAY"):  # a replay posts nothing, so no line of the run record (DESIGN.md 74.4)
        print(f"REPLAY: webhook {name}. Nothing is sent.")
        print(text)
        return
    start, t0 = clock.now_utc(), time.monotonic()

    def done(error: str) -> None:
        device._RECORD.append(device.RecordEntry(f"webhook:{name}", "POST webhook", start, time.monotonic() - t0,
                                                 not error, error))

    url = _keyring().get_password("bogolang", key)  # type: ignore[attr-defined]
    if not url:
        raise RuntimeError(f"No webhook is stored under the name '{name}'. Store it first with: "
                           f"bogo login --webhook {name}")
    _plain_address(str(url))
    try:
        status = _post(str(url), json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"), 10.0)
    except Exception as e:
        # only the kind of failure is shown: the words of a network error often hold the address
        cause = getattr(e, "reason", e)
        error = f"could not be reached ({type(cause if isinstance(cause, Exception) else e).__name__})"
        done(error)
        raise RuntimeError(f"The webhook '{name}' {error}. Nothing was posted.") from None
    if status >= 300:
        done(f"status {status}")
        raise RuntimeError(f"The webhook '{name}' answered with status {status}. The text was not accepted.")
    done("")
