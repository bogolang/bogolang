"""Reading a device over NETCONF (DESIGN.md 91.21). A client of Bogolang's own on paramiko.

A script can only read: get, get-config and close-session. `_rpc` is the one place that sends a request. A
running `change` block (change.py) brings a table of its own requests, and takes it away again: `_door`
(DESIGN.md 91.23). No name of them stands in this file.
paramiko is imported at the first live session, and never in a replay.
"""
from __future__ import annotations

import difflib
import hashlib
import os
import re
import socket
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import TYPE_CHECKING, Any, NamedTuple, NoReturn, TypeVar, overload
from xml.sax.saxutils import escape, quoteattr

from . import clock, device
from .device import Device, Row
from .junosxml import _local, kids
from .junosxml import text as _child
from .secret import Secret
from .units import Duration

if TYPE_CHECKING:
    from . import hostkeys

__all__ = ["NetconfSession", "XmlReply", "netconf"]

PLATFORMS = ("junos", "iosxe")
READ = frozenset({"get", "get-config", "close-session"})
_SHUT: Mapping[str, Callable[[str], str]] = MappingProxyType({})  # the door of a session with no change on it

# the limits, in seconds (DESIGN.md 91.21 section 12). The texts of the errors take their numbers from here
_CONNECT_WAIT = 15.0
_BANNER_WAIT = 15.0
_KEX_WAIT = 30.0  # the banner and the key exchange together
_LOGIN_WAIT = 30.0
_CHANNEL_WAIT = 15.0
_SUBSYSTEM_WAIT = 15.0
_HELLO_WAIT = 30.0
_OPENING_WAIT = 60.0  # all of the opening after the TCP connection
_RPC_WAIT = Duration(60, "s")
_MOST_WAIT = Duration(24, "h")
_CLOSE_WAIT = 5.0
_STEP = 0.1
_MAX_REPLY = 64 << 20  # the bytes of one message
_MAX_DEPTH = 256
_PIECE = 65536  # the signs given to the parser at a time: a stop is taken between two pieces

_BASE = "urn:ietf:params:xml:ns:netconf:base:1.0"
_BASE_10 = "urn:ietf:params:netconf:base:1.0"
_BASE_11 = "urn:ietf:params:netconf:base:1.1"
_END = b"]]>]]>"
_HELLO = (f'<?xml version="1.0" encoding="UTF-8"?><hello xmlns="{_BASE}"><capabilities><capability>{_BASE_10}'
          f"</capability><capability>{_BASE_11}</capability></capabilities></hello>")
_RUNNING = "<nc:source><nc:running/></nc:source>"
_WHAT = {"get": "get of the whole state and configuration", "get-config": "get-config of the whole configuration"}
_ROW = {"get": "netconf get", "get-config": "netconf get-config running"}
_TURN_ON = {"junos": "on Junos: set system services netconf ssh", "iosxe": "on IOS-XE: netconf-yang"}
_FIVE = ("error-type", "error-tag", "error-severity", "error-path", "error-message")
_SPACE = " \t\r\n"

# the YANG library of a device (4-39)
_LIBRARY = "ietf-yang-library:"  # no script can write this path: its name is empty
_LIBRARY_NS = "urn:ietf:params:xml:ns:yang:ietf-yang-library"
_LIBRARY_OFFER = "urn:ietf:params:netconf:capability:yang-library:"
_LIBRARY_FILTER = (f'<yang-library xmlns="{_LIBRARY_NS}"><module-set><module><name/><namespace/></module></module-set>'
                   f'</yang-library><modules-state xmlns="{_LIBRARY_NS}"><module><name/><namespace/></module>'
                   "</modules-state>")

# the steps of an opening, as NM11 names them
_KEX, _LOGIN = "the SSH key exchange", "the login"
_CHANNEL, _SUBSYSTEM = "the request for a session", "the request for NETCONF"

_T = TypeVar("_T")
_E = TypeVar("_E", bound=BaseException)


class _Late(Exception):
    """A time limit of Bogolang passed."""


class _Big(Exception):
    """A message is larger than _MAX_REPLY."""


class _Bad(Exception):
    """A message that cannot be used. Its text is the reason."""


class _Refused(Exception):
    """The device refused the request for NETCONF, and its SSH session is alive."""


class _Gone(Exception):
    """The line was dropped while a message was parsed."""


def _fact(e: _E, what: str, words: str = "") -> _E:
    """Note on an error of a request what happened, for the sentences of a change: not sent (no byte was
    written: set at two places only), late, large, memory, bad, closed or refused. words: the reason."""
    vars(e)["_fact"] = (what, words)
    return e


def _fact_of(e: BaseException) -> tuple[str, str]:
    """("", "") for an error with no note: the request may have been written."""
    found: tuple[str, str] = vars(e).get("_fact", ("", ""))
    return found


# --- the frames (4-56, 4-57, 4-60) -------------------------------------------------------------

class _Frames:
    """Cuts what comes on the channel into messages. A size is counted while the bytes come."""

    def __init__(self, recv: Callable[[int], bytes]) -> None:
        self._recv = recv
        self._buf = b""  # what came and is not used yet, from _at on
        self._at = 0
        self._first = True

    def _more(self) -> None:
        self._buf, self._at = self._recv(65536), 0
        if not self._buf:
            raise EOFError

    def rest(self) -> None:
        """Read what still comes and keep none of it. EOFError when the device has ended its data."""
        while True:
            self._more()

    def _byte(self) -> int:
        if self._at >= len(self._buf):
            self._more()
        self._at += 1
        return self._buf[self._at - 1]

    def marked(self) -> bytearray:
        """One message of base 1.0, up to its end mark. What follows the mark is kept for the next one."""
        out = bytearray(self._buf[self._at:])
        self._buf, self._at = b"", 0
        seen = 0
        while (i := out.find(_END, seen)) < 0:
            if len(out) > _MAX_REPLY:
                start = next((k for k in range(5, 0, -1) if out.endswith(_END[:k])), 0)  # perhaps a mark begun
                if len(out) - start > _MAX_REPLY:
                    raise _Big
            seen = max(0, len(out) - 5)
            self._more()
            out += self._buf
            self._buf = b""
        if i > _MAX_REPLY:
            raise _Big
        self._buf = bytes(out[i + len(_END):])
        del out[i:]
        return out

    def _header(self, begun: bool, first: bool) -> int:
        """The length of the next chunk, 0 at the end of the message. begun: its line feed and # were read.
        first: no chunk came before it, so it cannot be the end. The first byte that cannot stand there is an
        error at once."""
        if not begun and (self._byte() != 10 or self._byte() != 35):
            raise _Bad("its frames are damaged")
        c = self._byte()
        if c == 35:
            if first or self._byte() != 10:
                raise _Bad("its frames are damaged")
            return 0
        n = 0
        while c != 10 or n == 0:
            if not 48 <= c <= 57 or (n == 0 and c == 48) or n * 10 + c - 48 > 4294967295:
                raise _Bad("its frames are damaged")
            n = n * 10 + c - 48
            c = self._byte()
        return n

    def chunked(self) -> bytearray:
        """One message of base 1.1. White space is passed over once, before the first header after the hello."""
        begun, self._first = self._first, False
        if begun:
            last, c = 0, self._byte()
            while c in b" \t\r\n":
                last, c = c, self._byte()
            if c != 35 or last != 10:
                raise _Bad("its frames are damaged")
        out = bytearray()
        while n := self._header(begun, not out):
            begun = False
            if len(out) + n > _MAX_REPLY:
                raise _Big
            while n:
                if self._at >= len(self._buf):
                    self._more()
                part = self._buf[self._at:self._at + n]
                out += part
                self._at += len(part)
                n -= len(part)
        return out


# --- the XML (4-9, 4-62) -----------------------------------------------------------------------

class _Tree(ET.TreeBuilder):
    """Builds the elements, counts the levels and refuses a DOCTYPE, so that no entity is ever declared."""

    def __init__(self) -> None:
        super().__init__()
        self._level = 0

    def start(self, tag: str, attrs: dict[str, str], /) -> ET.Element:
        self._level += 1
        if self._level > _MAX_DEPTH:
            raise _Bad(f"it is nested deeper than {_MAX_DEPTH} levels")
        return super().start(tag, attrs)

    def end(self, tag: str, /) -> ET.Element:
        self._level -= 1
        return super().end(tag)

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise _Bad("it holds a DOCTYPE, which NETCONF never uses")


def _parse(raw: bytes | bytearray, gone: Callable[[], bool] = lambda: False) -> tuple[str, ET.Element]:
    """The text of a message, without the white space at its ends, and its root element. The one XML
    reader, for a hello and an answer, live and in a replay."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Bad("it is not UTF-8 text") from None
    text = text.strip(_SPACE)

    def pieces() -> Iterator[str]:
        for i in range(0, len(text), _PIECE):
            if gone():
                raise _Gone
            yield text[i:i + _PIECE]

    try:
        return text, ET.fromstringlist(pieces(), ET.XMLParser(target=_Tree()))  # type: ignore[arg-type]
    except ET.ParseError as e:
        if e.code == 1:  # the parser's own word for no memory
            raise MemoryError from None
        raise _Bad("it is not XML that can be read") from None


_BEFORE_ROOT = re.compile(r"\ufeff|[ \t\r\n]+|<\?.*?\?>|<!--.*?-->", re.DOTALL)
_ROOT = re.compile(r"<[^ \t\r\n/>]+")
_ATTRIBUTE = re.compile(r"""[ \t\r\n]+([^ \t\r\n=/>]+)[ \t\r\n]*=[ \t\r\n]*(?:"[^"]*"|'[^']*')""")


def _without_id(text: str) -> str:
    """The text of an answer without the message-id of its root element (4-34). It was parsed before."""
    at = 0
    while m := _BEFORE_ROOT.match(text, at):
        at = m.end()
    m = _ROOT.match(text, at)
    while m:
        at = m.end()
        m = _ATTRIBUTE.match(text, at)
        if m and m[1] == "message-id":
            return text[:m.start()] + text[m.end():]
    return text


# --- the words of the device (4-51, 4-59, 4-61) ------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f]")  # the others are white space


def _plain(secrets: list[Secret]) -> list[str]:
    """The passwords to hide, the longer first. An empty one is not hidden."""
    return sorted((p for s in secrets if (p := s.reveal())), key=len, reverse=True)


def _hide(text: str, secrets: list[str]) -> str:
    """secrets: never empty ones, the longer first (_plain)."""
    for s in secrets:
        text = text.replace(s, "***")
    return text


# all that _said takes out or makes one space: what a device can put inside a password and break it with
_BREAKS = dict.fromkeys([*range(33), *range(127, 161), 0x1680, *range(0x2000, 0x200b), 0x2028, 0x2029, 0x202f, 0x205f,
                         0x3000])


def _holds(texts: Iterable[str], secrets: list[str]) -> bool:
    """A password stands in one of the texts, as it is or broken by white space or control characters."""
    bare = [q for s in secrets if (q := s.translate(_BREAKS))]
    return any(any(s in t for s in secrets) or any(q in u for u in [t.translate(_BREAKS)] for q in bare) for t in texts)


def _said(text: str, secrets: list[str], stop: bool = True) -> str:
    """Words from outside, ready for a sentence: the passwords hidden, one clean line, at most 200 signs.
    stop=False: a full stop at their end is taken off."""
    text = _hide(text, secrets)
    text = _hide(" ".join(_CONTROL.sub("", text).split()), secrets)  # again: a line break can stand inside one
    return device._cut(text if stop else text.removesuffix("."), 200)


def _words(e: BaseException, secrets: list[str]) -> str:
    """The words of paramiko or of the system for an error, "" when it has none."""
    return _said(str(getattr(e, "strerror", None) or e), secrets, stop=False)


def _fields(e: ET.Element) -> dict[str, str]:
    return {n: _child(e, n) for n in _FIVE}


def _errors(root: ET.Element) -> list[dict[str, str]]:
    return [_fields(e) for e in kids(root, "rpc-error")]


def _refusal(errors: list[dict[str, str]], secrets: list[str]) -> str:
    """The sentence of NM16 after `WHAT: `. errors: those that are no warning."""
    e = {k: _said(v, secrets, stop=k != "error-message") for k, v in errors[0].items()}
    out = e["error-tag"] or "unknown error"
    if e["error-type"]:
        out += f" ({e['error-type']})"
    if e["error-message"]:
        out += f", {e['error-message']}"
    if e["error-path"]:
        out += f", at {e['error-path']}"
    more = len(errors) - 1
    return f"{out}." + (f" It gave {more} more error{'s' if more > 1 else ''}." if more else "")


_ESCAPED = {"&": "(?:&amp;|&)", "<": "(?:&lt;|<)", ">": "(?:&gt;|>)", '"': '(?:&quot;|")', "'": "(?:&apos;|')"}


def _hidden(text: str, secrets: list[str], gone: Callable[[], bool]) -> str | None:
    """The text of an answer with the passwords hidden, plain and escaped, or None when that cannot be done
    (4-61): the text can no more be read, or a password still stands in it, in what the reader gives of its
    texts, taken together, or in an attribute."""
    for s in secrets:
        text = re.sub("".join(_ESCAPED.get(c) or re.escape(c) for c in s), "***", text)
    try:
        root = _parse(text.encode("utf-8"), gone)[1]
    except _Bad:
        return None
    read = (v for e in root.iter() for v in e.attrib.values())
    return None if _holds([text, "".join(root.itertext())], secrets) or _holds(read, secrets) else text


# --- the line: one socket, one way to wait, one way to drop it (4-53) --------------------------

class _Way:
    """The path through the jump host, as the socket of the SSH session to the device. paramiko closes that
    socket in a thread of its own: on a path it would then write to the jump host, whose connection Bogolang
    may have shut, and show an error on the screen. Here it writes nothing: the path ends with _drop."""

    def __init__(self, channel: Any) -> None:
        self.send, self.recv, self.settimeout = channel.send, channel.recv, channel.settimeout
        self._closed = False  # paramiko reads it when the program ends, as a socket and a Channel have it

    def close(self) -> None:
        self._closed = True


class _Link:
    """An open NETCONF session on the wire. It holds the socket that Bogolang made, to the device or to the
    jump host: when that one is shut, everything on it ends."""

    def __init__(self, secrets: list[Secret]) -> None:
        self._socket: socket.socket | None = None
        self._dropped = False
        self._guard = threading.Lock()
        self._secrets = secrets
        self._jump: object = None  # paramiko's client of the jump host, kept as long as the line
        self._transport: Any = None
        self._channel: Any = None
        self._frames = _Frames(lambda n: b"")
        self.chunks = False
        self.capabilities: list[str] = []

    @property
    def secrets(self) -> list[str]:
        return _plain(self._secrets)

    def hold(self, sock: socket.socket) -> None:
        """Keep the socket of the connection. One that comes after the line was given up is closed."""
        with self._guard:
            self._socket = sock
            late = self._dropped
        if late:
            self._drop()

    def gone(self) -> bool:
        return self._dropped

    def _drop(self) -> None:
        """Shut and close the socket. A side thread that reads or writes then ends by itself, one that
        parses ends at its next piece. Nothing is sent and nobody waits for them."""
        with self._guard:
            self._dropped = True
            sock = self._socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            finally:  # also when a stop comes just there
                sock.close()

    def _wait(self, call: Callable[[], _T], limit: float | None = None) -> _T:
        """The one way to wait: the call runs in a side thread, so this thread can always take a stop.
        When the limit passes (_Late) or a stop comes, the line is dropped."""
        box: list[tuple[_T | None, BaseException | None]] = []

        def work() -> None:
            try:
                box.append((call(), None))
            except BaseException as e:
                box.append((None, e))

        side = threading.Thread(target=work, name="bogo-netconf", daemon=True)
        end = None if limit is None else time.monotonic() + limit
        try:
            side.start()
            while side.is_alive():
                side.join(_STEP if end is None else max(0.0, min(_STEP, end - time.monotonic())))
                if end is not None and time.monotonic() >= end and side.is_alive():
                    raise _Late
        except BaseException:
            self._drop()
            raise
        value, error = box.pop()
        if error is not None:
            try:
                raise error
            finally:
                error = None  # no circle from the error to this frame: a large answer is freed at once
        return value  # type: ignore[return-value]

    def message(self) -> bytearray:
        return self._frames.chunked() if self.chunks else self._frames.marked()

    def idle_closed(self) -> bool:
        """The device closed the session while nothing was asked (4-63)."""
        return bool(self._channel.closed or self._channel.eof_received or not self._transport.is_active())


# --- the opening (4-30, 4-54, 4-55) ------------------------------------------------------------

def _base(capabilities: list[str]) -> bool | None:
    """True: chunks (base 1.1). False: the end mark (base 1.0). None: the hello names neither."""
    if _BASE_11 in capabilities:
        return True
    return False if _BASE_10 in capabilities or _BASE in capabilities else None


def _capabilities(root: ET.Element) -> list[str]:
    if _local(root.tag) != "hello":
        raise _Bad("it is not a hello")
    found = (re.sub(rf"[{_SPACE}]+", " ", c.text or "").strip(" ")
             for inner in kids(root, "capabilities") for c in kids(inner, "capability"))
    return list(dict.fromkeys(c for c in found if c))


def _open(d: Device, via: Device | None, port: int) -> _Link:
    """The session of a live opening. It does not know what is asked on it afterwards."""
    strict = os.environ.get("BOGO_STRICT_HOST_KEYS") == "1"
    jump_keys, keys = device._from_file(d, via, port, "netconf") if strict else (None, None)
    user, password, _ = device._login(d)
    link = _Link([password] + ([device._login(via)[1]] if via is not None else []))
    try:
        import paramiko  # type: ignore[import-untyped]
    except ImportError:
        raise device._missing("paramiko") from None
    device._quiet()
    start, t0 = clock.now_utc(), time.monotonic()
    step = "connect"
    try:
        near = (str(d.ip), port) if via is None else (str(via.ip), device._SSH_PORT)
        link._wait(lambda: link.hold(socket.create_connection(near, _CONNECT_WAIT)), _CONNECT_WAIT)
        end = time.monotonic() + _OPENING_WAIT

        def left(limit: float) -> float:
            return min(limit, end - time.monotonic())

        path: object = link._socket
        if via is not None:
            step, host = "jump", via
            link._jump, channel = link._wait(lambda: device._tunnel(host, d, jump_keys, port, link._socket),
                                             left(_OPENING_WAIT))
            path = _Way(channel)
        step = _KEX
        t = link._transport = paramiko.Transport(path, disabled_algorithms=keys.disabled() if keys else None)
        t.banner_timeout = _BANNER_WAIT
        t.handshake_timeout, t.auth_timeout = _KEX_WAIT + 5, _LOGIN_WAIT + 5  # Bogolang's limit speaks first
        link._wait(lambda: t.start_client(), left(_KEX_WAIT))
        if keys is not None:  # before any login is sent
            offered = t.get_remote_server_key()
            if not any(k.asbytes() == offered.asbytes() for k, _ in keys.keys):
                raise paramiko.BadHostKeyException(str(d.ip), offered, keys.keys[0][0])
        step = _LOGIN
        if link._wait(lambda: t.auth_password(user, password.reveal()), left(_LOGIN_WAIT)):
            raise paramiko.AuthenticationException("one more step is asked for")
        step = _CHANNEL
        c = link._channel = link._wait(lambda: t.open_session(timeout=_CHANNEL_WAIT + 5), left(_CHANNEL_WAIT))
        step = _SUBSYSTEM

        def subsystem() -> None:
            try:
                c.invoke_subsystem("netconf")
            except paramiko.SSHException:
                t.join(0.2)  # paramiko says the same of a line that ends, a moment before it is known to be dead
                if t.is_active():
                    raise _Refused from None
                raise

        link._wait(subsystem, left(_SUBSYSTEM_WAIT))
        step = "hello"
        link._frames = _Frames(c.recv)

        def hello() -> bytearray:
            c.sendall(_HELLO.encode("ascii") + _END)
            return link.message()

        raw = link._wait(hello, left(_HELLO_WAIT))
        link.capabilities = _capabilities(link._wait(lambda: _parse(raw, link.gone))[1])
        base = _base(link.capabilities)
        if base is None:
            raise RuntimeError(f"{device._where(d, via, False, port).text()} sent a NETCONF hello that names neither "
                               "base:1.0 nor base:1.1, so no request was sent.") from None
        link.chunks = base
        return link
    except BaseException as e:
        link._drop()
        if not isinstance(e, Exception):
            raise
        told = _not_open(e, step, d, via, port, time.monotonic() - t0, link, jump_keys, keys)
    device._failed(d, "netconf", start, time.monotonic() - t0, str(told) or type(told).__name__)
    raise told from None


def _not_open(e: Exception, step: str, d: Device, via: Device | None, port: int, seconds: float, link: _Link,
              jump_keys: hostkeys.Known | None, keys: hostkeys.Known | None) -> Exception:
    """Bogolang's own error for a session that did not open (section 15). An error it does not know is
    given back as it is. The words of the package count only where the contract names them."""
    import paramiko

    w = device._where(d, via, False, port).text()
    after = f"after {seconds:.1f} seconds"
    off = f"NETCONF may be off ({_TURN_ON[d.platform]})"
    other = "or on another port: give it with port=."
    wire = isinstance(e, (EOFError, OSError, paramiko.SSHException))
    if via is not None and step in ("connect", "jump"):
        if isinstance(e, device._NoWay):  # NM8
            return ConnectionError(f"{via.name} could not reach {d.name} ({d.ip}, port {port}). {off}, a firewall may "
                                   "stop this port, or NETCONF may be on another port: give it with port=.")
        if isinstance(e, _Late):
            if step == "jump":  # NM48
                return TimeoutError(f"{via.name} did not open the way to {d.name} ({d.ip}, port {port}), {after}. "
                                    "Nothing was read.")
            e = TimeoutError()
        mine = device._key_refused(e, via, via, True, jump_keys) if jump_keys is not None else None
        return mine or device._not_opened(e, via, "login", seconds) or e  # NM9, NM41
    if step == "connect":
        if isinstance(e, ConnectionRefusedError):  # NM5
            return ConnectionError(f"{w} refused the connection, {after}. {off}, {other}")
        if isinstance(e, (_Late, TimeoutError)):  # NM6
            return TimeoutError(f"{w} did not answer: no connection {after}. The device may be down, a firewall may "
                                "stop this port, or NETCONF may be on another port: give it with port=.")
        if not wire:
            return e
        return ConnectionError(f"No connection to {w}, {after} ({_words(e, link.secrets) or type(e).__name__}).")  # NM7
    if isinstance(e, _Late):
        if step == "hello":  # NM14
            return TimeoutError(f"{w} took the login but sent no whole NETCONF hello, {after}. Nothing was read.")
        return TimeoutError(f"{w} did not answer {step}, {after}. Nothing was read.")  # NM11
    if isinstance(e, MemoryError) and step == "hello":  # NM49
        return _no_room(w)
    if isinstance(e, (_Bad, _Big)):  # NM44
        why = f"it is larger than {_most()}" if isinstance(e, _Big) else str(e)
        return RuntimeError(f"{w} sent a NETCONF hello that cannot be used: {why}. Nothing was read.")
    if isinstance(e, _Refused):  # NM13
        return RuntimeError(f"{w} took the login but has no NETCONF there. {off}, {other}")
    if not wire:
        return e
    if step == _KEX:
        refused = device._key_refused(e, d, via, False, keys, port) if keys is not None else None
        return refused or ConnectionError(f"{w} opened no SSH session, {after} ("
                                          f"{_words(e, link.secrets) or 'it closed the connection'}).")  # NM41, NM10
    if step == _LOGIN:
        # paramiko 3.5.1 has the same class for a refused login and for a line that closed during it
        if isinstance(e, paramiko.AuthenticationException) and "transport shut down" not in str(e):  # NM12
            return PermissionError(f"{w} refused the login, {after}. Check the login stored for it.")
        return ConnectionError(f"{w} opened no SSH session, {after} (it closed the connection during the login).")
    if step == _CHANNEL and isinstance(e, paramiko.ChannelException):  # NM47
        return ConnectionError(f"{w} took the login but opened no session for NETCONF, {after} ("
                               f"{_said(str(e.text), link.secrets, stop=False)}). It may have no free session.")
    return ConnectionError(f"{w} took the login and closed the session before its NETCONF hello, {after}. {off}.")  # NM42


def _no_room(w: str) -> RuntimeError:  # NM49
    return RuntimeError(f"{w}: this computer has not enough memory for its NETCONF hello. Nothing was read.")


def _most() -> str:
    return f"{_MAX_REPLY / (1 << 20):g} MiB"


# --- the path (4-35, 4-39, 4-40) ---------------------------------------------------------------

_HEAD = re.compile(r"(?=[/\[]|\Z)")  # the end of a name
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_UNFIT = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")  # control characters, and what XML cannot hold


class _Step(NamedTuple):
    module: str  # "" when the step names none
    name: str
    keys: dict[str, str]


def _shown(text: str) -> str:
    return _UNFIT.sub(lambda m: repr(m[0])[1:-1], text)


def _steps(path: object) -> tuple[str, list[_Step]]:
    """A path without its one leading /, and its steps. The first fault from the left is the error."""
    if not isinstance(path, str):
        raise TypeError(f"A NETCONF path is a text, not {type(path).__name__}.") from None
    text, steps, at = path.removeprefix("/"), list[_Step](), 0

    def bad(why: str) -> ValueError:
        return ValueError(f"'{_shown(path)}' is not a NETCONF path: {_shown(why)}. Write it as in the data model, for "
                          "example ietf-interfaces:interfaces/interface[name=ge-0/0/0].")

    def spaces(i: int) -> int:
        while text.startswith(" ", i):
            i += 1
        return i

    while path:
        begin, at = at, _HEAD.search(text, at).end()  # type: ignore[union-attr]  # it matches always
        head = text[begin:at]
        if not head:
            raise bad("a step is empty") from None
        module, colon, name = head.partition(":")
        for part in (module, name) if colon else (head,):
            if not _NAME.fullmatch(part):
                raise bad(f"'{part or head}' is not a name") from None
        keys: dict[str, str] = {}
        while text.startswith("[", at):
            inside = at + 1
            eq, close = text.find("=", inside), text.find("]", inside)
            if close < 0 and (eq < 0 or not text[inside:eq].strip(" ")):
                raise bad("a bracket is not closed") from None
            if eq < 0 or 0 <= close < eq or not (key := text[inside:eq].strip(" ")):
                raise bad(f"[{text[inside:close]}] is not [name=value]") from None
            if not _NAME.fullmatch(key):
                raise bad(f"'{key}' is not a name") from None
            if key in keys:
                raise bad(f"{key} is given twice") from None
            at = spaces(eq + 1)
            quote = text[at:at + 1] if text.startswith(('"', "'"), at) else ""
            at += len(quote)
            end = text.find(quote or "]", at)
            value = text[at:end if end >= 0 else None]
            value = value if quote else value.rstrip(" ")
            if _UNFIT.search(value):
                raise bad(f"the value of {key} holds a line break or a control character") from None
            if end < 0:
                raise bad(f"a {'quote' if quote else 'bracket'} is not closed") from None
            if not value:
                raise bad(f"the value of {key} is empty") from None
            at = spaces(end + 1) if quote else end
            if not text.startswith("]", at):
                if (close := text.find("]", at)) < 0:
                    raise bad("a bracket is not closed") from None
                raise bad(f"[{text[inside:close]}] is not [name=value]") from None
            keys[key] = value
            at += 1
        steps.append(_Step(module if colon else "", name if colon else head, keys))
        if at == len(text):
            break
        if text[at] != "/":  # only after a bracket
            end = _HEAD.search(text, at).end()  # type: ignore[union-attr]
            raise bad(f"'{text[begin:end]}' is not a name") from None
        at += 1
    return text, steps


def _filter(steps: list[_Step], spaces: list[str]) -> str:
    """The subtree filter of a path. spaces: the namespace of each step, "" for the model of Junos itself."""
    out = ""
    for i in range(len(steps) - 1, -1, -1):
        name, new = steps[i].name, spaces[i] != (spaces[i - 1] if i else "")
        inner = "".join(f"<{k}>{escape(v)}</{k}>" for k, v in steps[i].keys.items()) + out
        head = name + (f" xmlns={quoteattr(spaces[i])}" if new else "")
        out = f"<{head}>{inner}</{name}>" if inner else f"<{head}/>"
    return out


class _Modules(NamedTuple):
    """The YANG modules that a device names, each with its namespaces."""
    hello: dict[str, list[str]]
    library: dict[str, list[str]] | None = None  # None: not read
    refused: str = ""  # why the device refused to give its library


def _by_name(pairs: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    out: dict[str, dict[str, None]] = {}
    for name, space in pairs:
        if name and space:
            out.setdefault(name, {})[space] = None
    return {name: list(spaces) for name, spaces in out.items()}


def _of_hello(capabilities: list[str]) -> _Modules:
    pairs = []
    for c in capabilities:
        space, _, more = c.rpartition("?")
        pairs += [(v, space) for k, _, v in (p.partition("=") for p in more.split("&")) if k == "module"][:1]
    return _Modules(_by_name(pairs))


def _space(module: str, known: _Modules, name: str, secrets: list[str]) -> str:
    """The namespace of a module. One that the device does not name is an error, never a guess."""
    found = known.hello.get(module) or (known.library or {}).get(module) or []
    if len(found) == 1:
        return found[0]
    said = _said(module, secrets)
    if found:
        raise ValueError(f"{name} gives the module '{said}' two namespaces, {_said(found[0], secrets)} and "
                         f"{_said(found[1], secrets)}, and Bogolang cannot tell which is right.") from None
    names = list(dict.fromkeys([*known.hello, *(known.library or {})]))
    near = ", ".join(_said(n, secrets) for n in difflib.get_close_matches(module, names))
    raise LookupError(f"{name} does not name the module '{said}' in its hello"
                      + (" or in its YANG library." if known.library is not None and not known.refused else ".")
                      + (f" Its YANG library could not be read: {known.refused}." if known.refused else "")
                      + (f" Near names: {near}." if near else " No name there is near it." if names else
                         " It names no YANG module there.")) from None


# --- the reply and the session -----------------------------------------------------------------

class XmlReply:
    """What a device answered over NETCONF. .text is the whole answer, as XML. .rows, .value and .values
    read a part of it, by a path that starts at what was asked for, for example "interface/name". Every
    value is a text. On Junos, a statement that is switched off is in .text only."""

    __slots__ = ("_text", "_what", "_device", "_data", "_steps", "_modules", "_secrets")

    def __init__(self, text: str, what: str, device: Device, data: ET.Element, steps: Sequence[_Step],
                 modules: _Modules, secrets: list[Secret]) -> None:
        self._text, self._what, self._device, self._data = text, what, device, data
        self._steps, self._modules, self._secrets = steps, modules, secrets  # the steps of the request

    @property
    def text(self) -> str:
        """The whole answer as the device sent it, without its message-id. A configuration can hold
        password hashes and keys."""
        return self._text

    def __repr__(self) -> str:
        return f"XmlReply({self._what}, {self._device.name}, {len(self._text)} characters)"

    def __copy__(self) -> XmlReply:
        return self  # read-only: a copy is the object itself

    def __reduce_ex__(self, protocol: object) -> NoReturn:  # copy.deepcopy comes here too
        raise TypeError("An XmlReply cannot be pickled or deep-copied. Pass its .text, or the rows read from it.")

    def rows(self, path: str = "") -> list[Row]:
        """One row for each element at the path, [] when there is none. The columns are the values directly
        under it."""
        shown, found, _ = self._at(path)
        where = f"{shown} in the answer of {self._device.name}"
        if any(not self._under(e) and _value(e) for e in found):
            raise ValueError(f"{where} is a plain value, with no names under it. Use .value(path) or "
                             ".values(path).") from None
        out = []
        for e in found:
            cells: dict[str, list[str]] = {}
            tags: dict[str, str] = {}
            for c in self._under(e):
                if self._under(c):
                    continue
                column = _local(c.tag).lower()
                if tags.setdefault(column, c.tag) != c.tag:
                    # hidden as the device wrote it, then in small letters. A * comes before every sign of a name, so
                    # the smaller of the two is the one with a password hidden, if one is
                    shows = min(self._clean(_local(t)).lower() for t in (tags[column], c.tag))
                    raise ValueError(f"Two different values in one row at {where} have the column "
                                     f"'{shows}'. Read each with .value(path), with its module in front "
                                     "of the name.") from None
                cells.setdefault(column, []).append(_value(c))
            out.append(Row(cells))
        if not any(r.columns for r in out) and (names := self._names(found)):
            raise ValueError(f"{where} holds no value directly: it holds {names}. Go on to one of these "
                             "names.") from None
        return out

    def value(self, path: str = "") -> str:
        """The one value at the path, as text. LookupError when nothing is there."""
        shown, found, above = self._at(path)
        if not found:
            names = self._names(above)
            raise LookupError(f"The answer of {self._device.name} to {self._what} holds nothing at {shown}."
                              + (f" Names there: {names}." if names else "")) from None
        texts = self._leaves(shown, found)
        if len(texts) > 1:
            raise ValueError(f"The answer of {self._device.name} to {self._what} holds {len(texts)} values at {shown}. "
                             "Name one entry with its key, as in interface[name=ge-0/0/0], or use .values(path).") from None
        return texts[0]

    def values(self, path: str = "") -> list[str]:
        """Every value at the path, as text, [] when there is none."""
        shown, found, _ = self._at(path)
        return self._leaves(shown, found)

    def _leaves(self, shown: str, found: list[ET.Element]) -> list[str]:
        if names := self._names(found):
            raise ValueError(f"{shown} in the answer of {self._device.name} is not one value: it holds {names}. Use "
                             ".rows(path), or go on to one of these names.") from None
        return [_value(e) for e in found]

    def _clean(self, word: str) -> str:
        return _said(word, _plain(self._secrets))

    def _names(self, places: list[ET.Element]) -> str:
        """The different names under these places, at most 10 of them. "" when there is none."""
        names = list(dict.fromkeys(_local(c.tag) for e in places for c in self._under(e)))
        more = len(names) - 10
        return ", ".join(self._clean(n) for n in names[:10]) + (f" and {more} more" if more > 0 else "")

    def _off(self, e: ET.Element) -> bool:
        """A statement that Junos has switched off (4-37)."""
        return self._device.platform == "junos" and any(v == "inactive" and _local(k) == "inactive"
                                                        for k, v in e.attrib.items())

    def _under(self, e: ET.Element) -> list[ET.Element]:
        return [c for c in e if not self._off(c)]

    def _with(self, places: list[ET.Element], key: str, value: str, space: str) -> list[ET.Element]:
        """The places that hold this key. space: the namespace of a step that names its module, else ""."""
        value, full, end = value.strip(_SPACE), f"{{{space}}}{key}" if space else key, "}" + key
        return [e for e in places if any([True for c in e if (c.tag == full or not space and c.tag.endswith(end))
                                          and _value(c) == value and not self._off(c)])]

    def _at(self, path: str) -> tuple[str, list[ET.Element], list[ET.Element]]:
        """The path as a sentence shows it, the elements there, and the places before its last step. The
        steps of the request come first, and one rule finds both (4-36, 4-65)."""
        text, more = _steps(path)
        steps, secrets = [*self._steps, *more], _plain(self._secrets)
        spaces = [_space(s.module, self._modules, self._device.name, secrets) if s.module else "" for s in steps]
        found: list[ET.Element] = [self._data]
        above: list[ET.Element] = []
        if not steps and not self._under(self._data) and not _value(self._data):
            found = []
        for s, space in zip(steps, spaces):
            above = found
            full = f"{{{space}}}{s.name}"
            named = [c for e in found for c in e if (c.tag == full if space else _local(c.tag) == s.name)]
            found = [c for c in named if not self._off(c)]
            for key, value in s.keys.items() if found else ():
                found = self._with(found, key, value, space)
                if not found:
                    off = [c for c in named if self._off(c)]
                    for k, v in s.keys.items():
                        off = self._with(off, k, v, space)
                    if off:
                        break
                    raise ValueError(f"The answer of {self._device.name} to {self._what} holds {s.name}, but none with "
                                     f"{key} '{value}' as the path writes it. The device may write this value in "
                                     "another form: read .text.") from None
        return f"'{text}'" if text else "the start", found, above


def _value(e: ET.Element) -> str:
    return (e.text or "").strip(_SPACE)


def _first(e: ET.Element, name: str) -> str:
    return next((_value(c) for c in kids(e, name)), "")


class NetconfSession:
    """A NETCONF session to one device, made by netconf(). Use it in a `with` block so it is closed at the
    end. A script can only read through it. A `change` block on Junos can use it to make a change.
    .device is the device it talks to. One session is for one thread."""

    def __init__(self, device: Device, port: int, timeout: Duration, link: _Link | None, capabilities: list[str],
                 folder: Path | None) -> None:
        self.device = device
        self._port, self._timeout = port, timeout
        self._link = link  # None: a replay
        self._capabilities = capabilities
        self._modules = _of_hello(capabilities)
        self._folder = folder  # where the answers are read in a replay, or saved; None: not saved
        self._over = False
        self._lost = ""  # how the line ended: cut by Bogolang, or found closed by the device; "" after close()
        self._ids = 0
        self._ip = device.ip  # a program can set device.ip later
        self._door = _SHUT  # filled by a running change only

    def __repr__(self) -> str:
        return f"NetconfSession(device={self.device.name!r}, port={self._port})"

    def __reduce_ex__(self, protocol: object) -> NoReturn:  # copy.copy and copy.deepcopy come here too
        raise TypeError("A NetconfSession cannot be copied or pickled. Open another one with netconf(d).")

    def __enter__(self) -> NetconfSession:
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        if kind is not None and issubclass(kind, KeyboardInterrupt):
            self._end()  # a stop sends nothing and waits for nothing (4-47)
        else:
            self.close()

    @property
    def capabilities(self) -> list[str]:
        """What the device says it can do, in its order. It can be read after close()."""
        return list(self._capabilities)

    def get_config(self, path: str = "") -> XmlReply:
        """The running configuration at a path of the data model, for example
        "ietf-interfaces:interfaces/interface[name=ge-0/0/0]", or on Junos "configuration/system".
        With no path, all of it."""
        return self._read("get-config", path)

    def get(self, path: str = "") -> XmlReply:
        """The configuration and the state at a path of the data model, for example
        "ietf-interfaces:interfaces-state". With no path, all of it: on a large device this can be very long."""
        return self._read("get", path)

    def close(self) -> None:
        """Close the session. A `with` block does it for you."""
        if self._over:
            return
        if self._link is None:
            self._over = True
            return
        try:
            start, t0 = clock.now_utc(), time.monotonic()
            self._rpc("close-session")
        except TimeoutError:
            self._row("netconf close-session", start, t0, f"no answer to close-session in {_CLOSE_WAIT:g} seconds; "
                                                          "the connection was closed")
        except Exception:
            pass  # a device that closed the line first did what was asked
        finally:
            self._end()

    def _end(self, lost: str = "") -> None:
        if not self._over:
            self._lost = lost
        self._over = True
        if self._link is not None:
            self._link._drop()

    def _row(self, command: str, start: Any, t0: float, error: str = "") -> None:
        device._RECORD.append(device.RecordEntry(self.device.name, command, start, time.monotonic() - t0,
                                                 not error, error))

    def _read(self, op: str, path: str) -> XmlReply:
        """Check the path, find its namespaces, then ask. What the script wrote is checked before anything is
        sent, and leaves no row (4-50)."""
        text, steps = _steps(path)
        junos = self.device.platform == "junos"
        if steps and not steps[0].module:
            if not junos or steps[0].name != "configuration":
                own = " The configuration of Junos itself is written configuration/system, with no module."
                raise ValueError(f"'{text}' names no module. Write the module in front of the first name, as in "
                                 f"ietf-interfaces:interfaces.{own if junos else ''}") from None
            if any(s.module for s in steps):
                raise ValueError(f"'{text}': under configuration, the model of Junos itself, no step takes a "
                                 "module.") from None
        spaces = [""] * len(steps)
        # on a session that is closed no module is looked up: _rpc says that it is closed, and sends nothing
        if not self._over and (self._link is None or not self._link.idle_closed()):
            for i, s in enumerate(steps):
                spaces[i] = self._namespace(s.module) if s.module else spaces[i - 1]
        return self._rpc(op, text, _filter(steps, spaces), steps)

    def _namespace(self, module: str) -> str:
        """The namespace of a module, from the hello, else from the YANG library when the device offers it.
        The library is read once in a session, also when the device refuses it (4-39)."""
        known, name = self._modules, self.device.name
        if module not in known.hello and known.library is None and (
                "ietf-yang-library" in known.hello or any(c.startswith(_LIBRARY_OFFER) for c in self._capabilities)):
            try:
                at = self._rpc("get", _LIBRARY, _LIBRARY_FILTER)._data
            except RuntimeError as e:
                said = str(e).removeprefix(f"{name} refused get of its YANG library: ")
                if said == str(e):  # no refusal of the device: the session is closed, or a saved file is missing
                    raise
                self._modules = known._replace(library={}, refused=said.removesuffix("."))
            else:
                one, two = (at.iterfind("/".join(f"{{{_LIBRARY_NS}}}{n}" for n in p))
                            for p in (("yang-library", "module-set", "module"), ("modules-state", "module")))
                self._modules = known._replace(library=_by_name(
                    (_first(m, "name"), _first(m, "namespace")) for m in (*one, *two)))
        return _space(module, self._modules, name, self._link.secrets if self._link is not None else [])

    def _closed(self) -> RuntimeError:
        return RuntimeError(f"The NETCONF session to {self.device.name} is closed. Open a new one with netconf(d).")

    @overload
    def _rpc(self, op: str, path: str = "", inner: str = "", steps: Sequence[_Step] = ()) -> XmlReply: ...
    @overload
    def _rpc(self, op: str, path: str = "", *, limit: float) -> ET.Element | None: ...
    def _rpc(self, op: str, path: str = "", inner: str = "", steps: Sequence[_Step] = (),
             limit: float | None = None) -> XmlReply | ET.Element | None:
        """The one place that sends a request. inner: the filter made from the path. Any failure but an
        rpc-error of the device, and any stop, ends the session: a late answer must never be taken for the
        next one (4-32). A name of the door takes its whole XML from the table, made from one text (path), and
        gives the root of the answer, which the change judges; None in a replay (DESIGN.md 91.23 section 8)."""
        make = None if op in READ else self._door.get(op)
        if op not in READ and make is None:
            raise PermissionError(f"netconf is read-only: {op} is not get, get-config or close-session. "
                                  "Nothing was sent.") from None
        name = self.device.name
        if self._over:
            raise _fact(self._closed(), "not sent", "the session is closed") from None
        if make is not None:
            if self._link is None:
                return None
            try:
                return self._asked(op, make(path), op, self._link, limit)[1]
            except BaseException as e:
                self._end(_ended(e))
                raise
        what, link = f"{op} of {path}" if path else _WHAT.get(op, op), self._link
        row = f"{_ROW.get(op, op)} {path}".rstrip(" ")
        if path == _LIBRARY:
            what, row = "get of its YANG library", "netconf get ietf-yang-library"
        secrets = link.secrets if link is not None else []
        start, t0 = clock.now_utc(), time.monotonic()
        refused = words = ""
        try:
            text, root = self._saved(op, path, what) if link is None else self._asked(op, inner, what, link)
            if op == "close-session":  # whatever came back is an answer
                return XmlReply(text, what, self.device, root, steps, self._modules, [])
            errors = _errors(root)
            bad = [e for e in errors if e["error-severity"] != "warning"]
            if bad:
                refused = f"{name} refused {what}: {_refusal(bad, secrets)}"
                words = _refusal(bad[:1], secrets).removesuffix(".")
            if link is not None and self._folder is not None:
                keep: str | None = text
                why = "it repeats a password that could not be hidden"  # NM46
                if bad:
                    try:
                        keep = link._wait(lambda: _hidden(text, secrets, link.gone))
                    except MemoryError:  # NM50. The refusal of the device is what counts
                        keep, why = None, "this computer had not enough memory"
                elif _holds((t for e in errors for t in e.values()), secrets):
                    keep = None
                if keep is None:
                    print(f"warning: the answer of {name} to {what} was not saved: {why}.", file=sys.stderr)
                else:
                    _write(self._folder / _file(op, path), keep)
            self._row(row, start, t0, refused)
            if not refused:
                return XmlReply(text, what, self.device, kids(root, "data")[0], steps, self._modules,
                                link._secrets if link is not None else [])
        except BaseException as e:
            stop = not isinstance(e, Exception)
            if link is not None or stop:
                self._end(_ended(e))
            if not stop and op in _ROW:
                self._row(row, start, t0, str(e) or type(e).__name__)
            raise
        raise _fact(RuntimeError(refused), "refused", words) from None

    def _asked(self, op: str, inner: str, what: str, link: _Link,
               limit: float | None = None) -> tuple[str, ET.Element]:
        """Send one request and read its answer, checked. Its errors are the sentences of the contract. For a
        name that is no read, inner is the whole request, and the errors in the answer are not judged here."""
        import paramiko

        name = self.device.name
        if link.idle_closed():  # before anything is written
            raise _fact(ConnectionError(f"{name} closed the NETCONF session. {what} was not sent. Open a new one with "
                                        "netconf(d)."), "not sent") from None
        self._ids += 1
        ident = str(self._ids)
        body = _RUNNING if op == "get-config" else ""
        if inner:
            body += f'<nc:filter type="subtree">{inner}</nc:filter>'
        asks = inner if op not in READ else f"<nc:{op}>{body}</nc:{op}>" if body else f"<nc:{op}/>"
        request = f'<nc:rpc xmlns:nc="{_BASE}" message-id="{ident}">{asks}</nc:rpc>'.encode("utf-8")
        frame = b"\n#%d\n%s\n##\n" % (len(request), request) if link.chunks else request + _END

        def exchange() -> bytearray:
            link._channel.sendall(frame)
            return link.message()

        def ended() -> None:
            try:
                link._frames.rest()
            except EOFError:
                pass
            while not link._channel.closed:  # paramiko sets it when the close comes, and when the line ends
                time.sleep(0.005)

        told: Exception
        end = time.monotonic() + _CLOSE_WAIT
        try:
            raw = link._wait(exchange, _CLOSE_WAIT if op == "close-session" else limit or self._timeout.value)
            if op == "close-session":
                if b"rpc-error" not in raw:
                    # The device still sends its last bytes. When they meet a closed line, some keep the connection
                    # for minutes, so its end of the data and then its close of the channel are waited for, in what is
                    # left of the same time.
                    try:
                        link._wait(ended, end - time.monotonic())
                    except Exception:
                        pass  # the line broke, or the time is over: the answer was there
                return "", ET.Element("rpc-reply")
            text, root = link._wait(lambda: _parse(raw, link.gone))
            self._check(root, what, ident, link.secrets, read=op in READ)
            return _without_id(text), root
        except _Late:
            told = _fact(TimeoutError(f"{name} did not finish its answer to {what} in {self._timeout}. The session is "
                                      "closed. Ask for a smaller part, or give more time with timeout=."), "late")
        except _Big:
            told = _fact(RuntimeError(f"{name}: the answer to {what} is larger than {_most()}, the most Bogolang reads. "
                                      "The session is closed. Ask for a smaller part."), "large")
        except _Bad as e:
            told = _fact(RuntimeError(f"{name}: the answer to {what} cannot be used: {e}. The session is closed."), "bad",
                         str(e))
        except MemoryError:
            told = _fact(RuntimeError(f"{name}: this computer has not enough memory for the answer to {what}. The "
                                      "session is closed. Ask for a smaller part."), "memory")
        except (EOFError, OSError, paramiko.SSHException):
            told = _fact(ConnectionError(f"{name} closed the NETCONF session before it finished its answer to {what}."),
                         "closed")
        raise told from None

    def _saved(self, op: str, path: str, what: str) -> tuple[str, ET.Element]:
        """The answer of a replay, read and checked as a live one."""
        assert self._folder is not None
        name = self.device.name
        f = self._folder / _file(op, path)
        if not f.is_file():
            raise RuntimeError(f"Replay mode has no saved answer for {what} on {name}. The file needed is {f}.") from None
        told: Exception
        try:
            text, root = _parse(_bytes(f))
            self._check(root, what, None, [])
            return _without_id(text), root
        except _Bad as e:
            told = _unusable(f, str(e))
        except MemoryError:
            told = RuntimeError(f"{name}: this computer has not enough memory for the answer to {what}. Ask for a "
                                "smaller part.")
        raise told from None

    def _check(self, root: ET.Element, what: str, ident: str | None, secrets: list[str], read: bool = True) -> None:
        """The root, the message id, the errors, then data, in this order (4-62). ident: None in a replay.
        read=False: the root and the message id only.
        An answer that holds an error passes: _rpc says it. Its warnings are shown here."""
        if _local(root.tag) != "rpc-reply":
            raise _Bad("it is not an rpc-reply")
        errors = _errors(root)
        if ident is not None and root.get("message-id") != ident:
            says = ""
            if errors and root.get("message-id") is None:
                tag = _said(errors[0]["error-tag"], secrets) or "unknown error"
                message = _said(errors[0]["error-message"], secrets, stop=False)
                says = f"; it says {tag}" + (f", {message}" if message else "")
            raise _Bad(f"it is not the answer to this request{says}")
        if not read or any(e["error-severity"] != "warning" for e in errors):
            return
        for e in errors:  # 4-41
            words = _said(e["error-message"], secrets, stop=False) or _said(e["error-tag"], secrets) or "unknown error"
            print(f"warning: {self.device.name} answered {what} with a warning: {words}", file=sys.stderr)
        data = len(kids(root, "data"))
        if data != 1:
            raise _Bad("it holds data twice" if data else "it holds neither data nor an error")


def _ended(e: BaseException) -> str:
    """How a request that failed ended the line, for NetconfSession._lost."""
    return "closed" if _fact_of(e)[0] == "not sent" else "cut"


# --- saved files (section 14) ------------------------------------------------------------------

def _file(op: str, path: str) -> str:
    """The readable part is for the engineer, the mark after it keeps two different paths in two files."""
    plain = re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_")[:80] or "all"
    return f"{op.replace('-', '_')}_{plain}_{hashlib.sha1(path.encode('utf-8')).hexdigest()[:8]}.xml"


def _write(f: Path, text: str) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("utf-8"))  # the line ends as received


def _bytes(f: Path) -> bytes:
    try:
        return f.read_bytes()
    except OSError as e:
        raise _Bad(e.strerror or type(e).__name__) from None


def _unusable(f: Path, why: str) -> RuntimeError:
    return RuntimeError(f"The saved answer {f} cannot be used: {why}. Save it again with --save-replay.")


def _saved_hello(d: Device, folder: Path) -> list[str]:
    f = folder / "hello.txt"
    if not f.is_file():
        raise RuntimeError(f"Replay mode has no saved NETCONF hello of {d.name}. The file needed is {f}.") from None
    try:
        lines = [x.removesuffix("\r") for x in _bytes(f).decode("utf-8").split("\n")]
    except UnicodeDecodeError:
        raise _unusable(f, "it is not UTF-8 text") from None
    except _Bad as e:
        raise _unusable(f, str(e)) from None
    found = [x for x in lines if x]
    if _base(found) is None:
        raise _unusable(f, "it is not a saved hello") from None
    return found


def netconf(d: Device, via: Device | None = None, port: int = 830, timeout: Duration = _RPC_WAIT) -> NetconfSession:
    """A NETCONF session over SSH to a Junos or IOS-XE device, with its stored login, through the jump
    host `via` when one is given. A script can only read through it. A `change` block on Junos can use it
    to make a change. timeout is the time for each request, at most 24h.
    In a project with strict_host_keys = true in bogo.toml, the host key must be known for the address
    and the port. With BOGO_REPLAY set, saved answers are read and nothing connects."""
    if d.platform not in PLATFORMS:
        raise ValueError(f"NETCONF in Bogolang is for the platforms junos and iosxe. {d.name} has platform "
                         f"'{d.platform}'. NX-OS and ASA are not in this version, and an IOS-XE device needs platform "
                         "iosxe.") from None
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"netconf: port is a number from 1 to 65535, not {port!r}.") from None
    if not isinstance(timeout, Duration) or not 0 < timeout.value <= _MOST_WAIT.value:
        raise ValueError(f"netconf: timeout is a time longer than zero and at most {_MOST_WAIT.to('h'):g}h, such as 60s, "
                         f"not {str(timeout) if isinstance(timeout, Duration) else repr(timeout)}.") from None
    if "%" in str(d.ip):
        raise ValueError(f"netconf: the address {d.ip} of {d.name} holds a zone. NETCONF to a link-local address is not "
                         "supported in this version. Give its global address.") from None
    start, t0 = clock.now_utc(), time.monotonic()
    link: _Link | None = None
    if replay := os.environ.get("BOGO_REPLAY"):
        folder: Path | None = Path(replay) / d.name / "netconf"
        assert folder is not None
        try:
            capabilities = _saved_hello(d, folder)
        except (RuntimeError, MemoryError) as e:
            told = e if isinstance(e, RuntimeError) else _no_room(device._where(d, via, False, port).text())
            device._failed(d, "netconf", start, time.monotonic() - t0, str(told))
            raise told from None
    else:
        link = _open(d, via, port)
    try:
        if link is not None:
            capabilities = link.capabilities
            save = os.environ.get("BOGO_SAVE_REPLAY")
            folder = Path(save) / d.name / "netconf" if save else None
            if folder is not None:
                _write(folder / "hello.txt", "".join(f"{c}\n" for c in capabilities))
        nc = NetconfSession(d, port, timeout, link, capabilities, folder)
        nc._row("netconf", start, t0)
        return nc
    except BaseException as e:
        if link is not None:
            link._drop()
        if isinstance(e, Exception):
            device._failed(d, "netconf", start, time.monotonic() - t0, str(e) or type(e).__name__)
        raise
