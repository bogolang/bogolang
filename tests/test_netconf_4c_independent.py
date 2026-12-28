"""Independent tests of step 4c of part 4 of 0.4.0: NETCONF, read-only (DESIGN.md 91.21).

Written from the contract only, before the code was seen. Each test carries the number of its case (NX) or
says what it adds. The points where the contract can be read two ways are marked READING.

The device is a NETCONF server of this file, on paramiko's server side, from RFC 6241 and RFC 6242. It listens
on 127.0.0.1 and ::1 only, writes down every connection, login and request, and can misbehave in the ways the
cases need. Passwords and keys are made up at run time. The home is a throwaway folder and the store of logins
a fake. The tests that take long (a real Ctrl+C, 64 MiB, child programs) are in
test_netconf_4c_slow_independent.py, which uses the server of this file.
"""
from __future__ import annotations

import _thread
import ast
import builtins
import errno
import gc
import hashlib
import inspect
import io
import json
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import tracemalloc
import types
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

paramiko = pytest.importorskip("paramiko")

from conftest import PROJECT  # noqa: E402

from bogolang import device, hostkeys, prelude  # noqa: E402
from bogolang.device import Device, HostKeyError, ssh  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.units import Duration  # noqa: E402


class _Missing:
    """In the place of the module while it does not exist: every test that touches it fails, by name."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        pytest.fail("bogolang/netconf.py does not exist")


N: Any
try:
    from bogolang import netconf as N
except ImportError:
    N = _Missing()

# a thread that dies with an error fails the test; it is never only a warning
pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

BASE = "urn:ietf:params:xml:ns:netconf:base:1.0"
B10 = "urn:ietf:params:netconf:base:1.0"
B11 = "urn:ietf:params:netconf:base:1.1"
OLD10 = "urn:ietf:params:xml:ns:netconf:base:1.0"
H1 = [B10, B11,
      "urn:ietf:params:xml:ns:yang:ietf-interfaces?module=ietf-interfaces&revision=2018-02-20",
      "urn:ietf:params:xml:ns:yang:ietf-ip?module=ietf-ip&revision=2018-02-22"]
H0 = [c for c in H1 if c != B11]
MARK = b"]]>]]>"
OUR_HELLO = (b'<?xml version="1.0" encoding="UTF-8"?><hello xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">'
             b"<capabilities><capability>urn:ietf:params:netconf:base:1.0</capability><capability>"
             b"urn:ietf:params:netconf:base:1.1</capability></capabilities></hello>")
CFG = "get-config of the whole configuration"
ALL = "get of the whole state and configuration"
ON = {"junos": "on Junos: set system services netconf ssh", "iosxe": "on IOS-XE: netconf-yang"}
CFG_FILE = "get_config_all_da39a3ee.xml"
GET_FILE = "get_all_da39a3ee.xml"
MIB = 1024 * 1024
_PARSER = ET.XMLParser  # the server keeps the real one when a test replaces it


def _ed25519() -> Any:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    pem = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                                     serialization.NoEncryption())
    return paramiko.Ed25519Key(file_obj=io.StringIO(pem.decode()))


RSA = paramiko.RSAKey.generate(2048)
EC = paramiko.ECDSAKey.generate()
EC2 = paramiko.ECDSAKey.generate()
ED = _ed25519()


def _has_v6() -> bool:
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


V6 = _has_v6()


def need_v6(address: str) -> None:
    if ":" in address and not V6:
        pytest.skip("this machine has no ::1")


@pytest.fixture(params=["127.0.0.1", "::1"], ids=["v4", "v6"])
def host(request: pytest.FixtureRequest) -> str:
    need_v6(request.param)
    return str(request.param)


def until(check: Callable[[], object], within: float = 5.0) -> bool:
    end = time.monotonic() + within
    while not check():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


# === the server ==========================================================================================

def hello_of(caps: list[str], session: bool = True) -> bytes:
    rows = "".join(f"<capability>{c.replace('&', '&amp;')}</capability>" for c in caps)
    sid = "<session-id>4</session-id>" if session else ""
    return f'<hello xmlns="{BASE}"><capabilities>{rows}</capabilities>{sid}</hello>'.encode()


def reply(body: str) -> bytes:
    """A whole answer. %ID% becomes the id of the request."""
    return f'<rpc-reply xmlns="{BASE}" message-id="%ID%">{body}</rpc-reply>'.encode()


def err(message: str | None = None, tag: str | None = None, kind: str | None = None, path: str | None = None,
        severity: str | None = "error", more: str = "") -> str:
    parts = [("error-type", kind), ("error-tag", tag), ("error-severity", severity), ("error-path", path),
             ("error-message", message)]
    return "<rpc-error>" + "".join(f"<{n}>{v}</{n}>" for n, v in parts if v is not None) + more + "</rpc-error>"


def chunk(data: bytes) -> bytes:
    return b"\n#%d\n%s" % (len(data), data)


END = b"\n##\n"


class _JumpEnd:
    """The jump host's end of a forwarded channel, the socket of the server behind it. It closes quietly
    when the client has already left the jump host (the cure of tests/test_host_keys.py)."""

    def __init__(self, chan: Any) -> None:
        self._chan = chan

    def __getattr__(self, name: str) -> Any:
        return getattr(self._chan, name)

    def close(self) -> None:
        try:
            self._chan.close()
        except EOFError:
            pass


SERVER_SIDE: list[threading.Thread] = []  # threads of the servers: never counted as Bogolang's


def _thread_of(work: Callable[..., None], *args: Any) -> None:
    def quiet() -> None:
        try:
            work(*args)
        except Exception:
            pass  # the client has left: the server has nothing to say

    t = threading.Thread(target=quiet, daemon=True)
    SERVER_SIDE.append(t)
    t.start()


class Conn:
    """One connection to the server."""

    def __init__(self, server: Server, sock: Any) -> None:
        self.s, self.sock = server, sock
        self.transport: Any = None
        self.chan: Any = None
        self.over = threading.Event()  # a plain TCP connection saw its end
        self.raw_in = b""  # all the client sent in the NETCONF session
        self.buf = b""
        self.hello = b""
        self.requests: list[bytes] = []
        self.chunks: list[int] = []  # for each request, in how many chunks it came

    # -- what the client sent
    def _fill(self) -> None:
        data = self.chan.recv(65536)
        if not data:
            raise EOFError
        self.raw_in += data
        self.buf += data

    def _marked(self) -> bytes:
        while MARK not in self.buf:
            self._fill()
        got, self.buf = self.buf.split(MARK, 1)
        return got

    def _chunked(self) -> bytes:
        got, n = b"", 0
        while True:
            while (m := re.match(rb"\n#([1-9][0-9]{0,9})\n|\n##\n", self.buf)) is None:
                if len(self.buf) > 14:
                    raise ValueError("the client sent a bad frame")
                self._fill()
            self.buf = self.buf[m.end():]
            if m[1] is None:
                self.chunks.append(n)
                return got
            n += 1
            while len(self.buf) < int(m[1]):
                self._fill()
            got, self.buf = got + self.buf[:int(m[1])], self.buf[int(m[1]):]

    # -- what the server says
    def raw(self, data: bytes) -> None:
        for i in range(0, len(data), 65536):  # paramiko copies what is left at each write
            self.chan.sendall(data[i:i + 65536])

    def send(self, message: bytes) -> None:
        self.raw(chunk(message) + END if self.s.v11 else message + MARK)

    def hang(self) -> None:
        """Close the line. The client's own end can still be seen."""
        try:
            self.sock.shutdown(1)
        except (OSError, EOFError):
            pass

    def gone(self) -> bool:
        return self.over.is_set() if self.transport is None else not self.transport.is_active()

    # -- the conversation
    def talk(self) -> None:
        if self.s.reads_first:
            self.hello = self._marked()
        time.sleep(self.s.slow.get("hello", 0))
        if callable(self.s.hello):
            self.s.hello(self)
        elif self.s.hello is not None:
            self.raw(self.s.hello + MARK + self.s.after_hello)
        self.s.hello_sent.set()
        if not self.s.reads:
            self.s.gate.wait(60)
            return
        if not self.s.reads_first:
            self.hello = self._marked()
        while True:
            message = self._chunked() if self.s.v11 else self._marked()
            self.requests.append(message)
            root = ET.fromstring(message, parser=_PARSER())
            mid = root.get("message-id") or ""
            if root[0].tag == f"{{{BASE}}}close-session":
                if self.s.on_close == "silent":
                    continue
                if self.s.on_close == "hang":
                    self.hang()
                    return
                if callable(self.s.on_close):
                    self.s.on_close(self, mid)
                    continue
                self.send(reply("<ok/>").replace(b"%ID%", mid.encode()))
                self.hang()
                return
            answer = self.s.answers.pop(0) if self.s.answers else "<data/>"
            if callable(answer):
                answer(self, mid)
            else:
                whole = reply(answer) if isinstance(answer, str) else answer
                self.send(whole.replace(b"%ID%", mid.encode()))
            self.s.answered.set()


class Server:
    """A NETCONF server, or a jump host when `behind` or `forward` is given.

    tcp: ssh, mute (no banner), close, banner (a banner and nothing more)
    auth: check, silent, hang, more (one more step asked for), keyboard (keyboard-interactive only)
    session, subsystem: ok, silent, hang, refuse
    hello: the bytes sent, None for none, or a function; answers: one item for each request
    forward: ok, silent or the code of the refusal of a path to the device"""

    def __init__(self, host: str = "127.0.0.1", *, password: str = "", keys: tuple[Any, ...] = (EC,), tcp: str = "ssh",
                 auth: str = "check", session: str = "ok", subsystem: str = "ok", caps: list[str] = H1,
                 hello: Any = "", after_hello: bytes = b"", answers: list[Any] | None = None, on_close: Any = "ok",
                 reads: bool = True, reads_first: bool = False, slow: dict[str, float] | None = None,
                 window: int = 0, behind: Server | None = None, forward: str | int = "ok",
                 listen: bool = True) -> None:
        self.host, self.password, self.keys, self.tcp, self.auth = host, password, keys, tcp, auth
        self.session, self.subsystem, self.after_hello, self.on_close = session, subsystem, after_hello, on_close
        self.hello = hello_of(caps) if hello == "" else hello
        self.v11 = any(c.strip() == B11 for c in caps)
        self.answers: list[Any] = list(answers or [])
        self.reads, self.reads_first, self.slow, self.window = reads, reads_first, slow or {}, window
        self.behind, self.forward = behind, forward
        self.gate = threading.Event()  # set: whoever keeps silent goes on
        self.hello_sent = threading.Event()
        self.answered = threading.Event()
        self.waiting = threading.Event()  # a silent step was reached
        self.conns: list[Conn] = []
        self.logins: list[tuple[str, bool]] = []  # the method, and whether it was taken
        self.targets: list[tuple[str, int]] = []
        self.port = 830
        if listen:
            self.sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
            self.sock.bind((host, 0))
            self.sock.listen(16)
            self.port = self.sock.getsockname()[1]
            _thread_of(self._loop)

    def _loop(self) -> None:
        while True:
            conn, _ = self.sock.accept()
            _thread_of(self.serve, conn)

    def serve(self, sock: Any) -> None:
        c = Conn(self, sock)
        self.conns.append(c)
        if self.tcp != "ssh":
            if self.tcp == "close":
                sock.close()
                c.over.set()
                return
            if self.tcp == "banner":
                sock.sendall(b"SSH-2.0-Test\r\n")
            try:
                while sock.recv(4096):
                    pass
            except OSError:
                pass
            c.over.set()
            sock.close()
            return
        t = paramiko.Transport(sock)
        SERVER_SIDE.append(t)
        c.transport = t
        if self.window:
            t.default_window_size = self.window
        for k in self.keys:
            t.add_server_key(k)
        t.start_server(server=_Face(self, c))
        while t.is_active():
            chan = t.accept(0.2)
            if chan is not None and self.behind is not None and c.chan is None:
                _thread_of(self.behind.serve, _JumpEnd(chan))

    def step(self, name: str, how: str, c: Conn) -> bool:
        time.sleep(self.slow.get(name, 0))
        if how == "silent":
            self.waiting.set()
            self.gate.wait(60)
        if how == "hang":
            c.hang()
        return how in ("ok", "check")

    @property
    def requests(self) -> list[bytes]:
        return [r for c in self.conns for r in c.requests]

    @property
    def ops(self) -> list[str]:
        return [ET.fromstring(r, parser=_PARSER())[0].tag.split("}")[1] for r in self.requests]

    def gone(self, within: float = 2.0) -> bool:
        """Every client connection has ended, seen from this side."""
        self.gate.set()
        return until(lambda: self.conns and all(c.gone() for c in self.conns), within)

    def close(self) -> None:
        self.gate.set()
        if hasattr(self, "sock"):
            try:  # on Linux a close alone does not wake the accept(), which holds a descriptor and a thread
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # Windows: a listening socket has no such end, and the close wakes the accept()
            self.sock.close()
        for c in self.conns:
            if c.transport is not None:
                c.transport.close()
            else:
                try:
                    c.sock.close()
                except OSError:
                    pass


class _Face(paramiko.ServerInterface):  # type: ignore[misc]
    def __init__(self, server: Server, conn: Conn) -> None:
        self.s, self.c = server, conn

    def get_allowed_auths(self, username: str) -> str:
        if self.s.auth == "keyboard":
            return "keyboard-interactive"
        return "publickey" if self.s.auth == "more" and self.s.logins else "password"

    def check_auth_none(self, username: str) -> int:
        self.s.logins.append(("none", False))
        return int(paramiko.AUTH_FAILED)

    def check_auth_publickey(self, username: str, key: Any) -> int:
        self.s.logins.append(("publickey", False))
        return int(paramiko.AUTH_FAILED)

    def check_auth_password(self, username: str, password: str) -> int:
        good = password == self.s.password
        if self.s.auth == "keyboard":
            return int(paramiko.AUTH_FAILED)
        self.s.logins.append(("password", good))
        if not self.s.step("login", self.s.auth, self.c):
            if self.s.auth == "more" and good:
                return int(paramiko.AUTH_PARTIALLY_SUCCESSFUL)
            return int(paramiko.AUTH_FAILED)
        return int(paramiko.AUTH_SUCCESSFUL if good else paramiko.AUTH_FAILED)

    def check_auth_interactive(self, username: str, submethods: str) -> Any:
        if self.s.auth != "keyboard":
            return paramiko.AUTH_FAILED
        return paramiko.server.InteractiveQuery("", "", ("Password: ", False))

    def check_auth_interactive_response(self, responses: list[str]) -> int:
        good = responses == [self.s.password]
        self.s.logins.append(("keyboard", good))
        return int(paramiko.AUTH_SUCCESSFUL if good else paramiko.AUTH_FAILED)

    def check_channel_request(self, kind: str, chanid: int) -> int:
        if kind != "session":
            return int(paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED)
        return int(paramiko.OPEN_SUCCEEDED if self.s.step("session", self.s.session, self.c)
                   else paramiko.OPEN_FAILED_RESOURCE_SHORTAGE)

    def check_channel_subsystem_request(self, channel: Any, name: str) -> bool:
        if name != "netconf" or not self.s.step("subsystem", self.s.subsystem, self.c):
            return False
        self.c.chan = channel
        _thread_of(self.c.talk)
        return True

    def check_channel_direct_tcpip_request(self, chanid: int, origin: Any, destination: Any) -> int:
        self.s.targets.append((destination[0], destination[1]))
        time.sleep(self.s.slow.get("forward", 0))
        if self.s.forward == "silent":
            self.s.waiting.set()
            self.s.gate.wait(60)
        return self.s.forward if isinstance(self.s.forward, int) else int(paramiko.OPEN_SUCCEEDED)


# === the surroundings of a test ==========================================================================

class Dial:
    def __init__(self, address: Any, wait: Any) -> None:
        self.address, self.wait, self.thread, self.sock = address, wait, threading.current_thread(), None


class Env:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.mp, self.capsys = monkeypatch, capsys
        self.user = "usr" + secrets.token_hex(5)
        self.passwords = {p: "Pw" + secrets.token_hex(6) for p in ("default", "dev", "jump")}
        self.events: list[str] = []  # reads of the store ("login PROFILE"), and connections ("dial")
        self.reads: list[threading.Thread] = []
        self.dials: list[Dial] = []
        self.dial: Callable[..., Any] | None = None  # in the place of the real connect
        self.servers: list[Server] = []
        self.seen: list[str] = []  # every text an error showed
        self.shows_secrets = False  # True where a password is a plain word on purpose
        self.before = set(threading.enumerate())
        self.broken: list[str] = []  # threads that ended with an error: a program would show their traceback
        monkeypatch.setattr(threading, "excepthook", self._thread_broke)

    def _thread_broke(self, a: Any) -> None:
        self.broken.append(f"{a.thread}\n" + "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))

    # -- servers, devices, sessions
    def server(self, host: str = "127.0.0.1", login: str = "default", **kw: Any) -> Server:
        s = Server(host, password=kw.pop("password", self.passwords[login]), **kw)
        self.servers.append(s)
        return s

    def device(self, address: str = "127.0.0.1", name: str = "R1", platform: str = "junos",
               login: str = "default") -> Device:
        return Device(name=name, ip=IP(address), platform=platform, extra={"login": login})

    def open(self, s: Server, platform: str = "junos", timeout: Duration | None = None, **kw: Any) -> Any:
        return N.netconf(self.device(s.host, platform=platform), port=s.port, timeout=timeout or Duration(20, "s"), **kw)

    def jumped(self, host: str = "127.0.0.1", address: str = "192.0.2.11", jump: dict[str, Any] | None = None,
               **kw: Any) -> tuple[Server, Server, Callable[..., Any]]:
        """A jump host J1 on this machine and the device R2 behind it, whose address is never contacted."""
        dev = self.server(host, "dev", listen=False, **kw)
        j = self.server(host, "jump", behind=dev, **(jump or {}))
        self.mp.setattr(device, "_SSH_PORT", j.port)
        r2, j1 = self.device(address, "R2", login="dev"), self.device(host, "J1", "ios", "jump")

        def call(**more: Any) -> Any:
            return N.netconf(r2, via=j1, **{"timeout": Duration(20, "s"), **more})
        return j, dev, call

    # -- what came of it
    @property
    def rows(self) -> list[tuple[str, str, bool, str]]:
        return [(r.device, r.command, r.ok, r.error) for r in device.record()]

    def fails(self, kind: type[Exception], call: Callable[[], object]) -> str:
        """The error of the call: its type, and nothing of another error behind it (4-64)."""
        with pytest.raises(kind) as e:
            call()
        shown = "".join(traceback.format_exception(e.value))
        self.seen += [str(e.value), shown]
        assert e.value.__cause__ is None, shown
        assert e.value.__suppress_context__ or e.value.__context__ is None, shown
        return str(e.value)

    def over(self) -> None:
        """Every socket is closed and no thread of Bogolang is left, within 1 s."""
        assert until(lambda: all(d.sock is None or d.sock.fileno() == -1 for d in self.dials), 1.0), "a socket is open"
        assert until(lambda: not self.threads(), 1.0), self.threads()
        assert self.broken == [], self.broken[0]

    def threads(self) -> list[threading.Thread]:
        """READING: the clock of a key exchange that paramiko leaves behind (a threading.Timer) is not counted
        when it cannot hold the end of the program. It does not read, write or hold the session."""
        return [t for t in threading.enumerate() if t not in self.before and t not in SERVER_SIDE
                and not (isinstance(t, threading.Timer) and t.daemon)]

    def not_opened(self, kind: type[Exception], call: Callable[[], object], name: str = "R1") -> str:
        """NX32, for every opening that fails: one failed row with the sentence, the socket closed, no thread."""
        text = self.fails(kind, call)
        assert self.rows == [(name, "netconf", False, text)]
        self.over()
        return text

    def closed(self, nc: Any, name: str = "R1") -> None:
        """NM22, with no row of its own."""
        n = len(self.rows)
        for call in (nc.get_config, nc.get):
            assert self.fails(RuntimeError, call) == (f"The NETCONF session to {name} is closed. "
                                                      "Open a new one with netconf(d).")
        assert len(self.rows) == n

    def finish(self) -> None:
        """NX97, over all the cases: no password and no user name in a row or an error."""
        if self.shows_secrets:
            return
        texts = self.seen + [r.command + " " + r.error for r in device.record()]
        for word in [self.user, *self.passwords.values()]:
            for text in texts:
                assert not word or word not in text


@pytest.fixture(autouse=True)
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Env]:
    e = Env(monkeypatch, capsys)
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for k in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY", "BOGO_STRICT_HOST_KEYS", "SSH_AUTH_SOCK"):
        monkeypatch.delenv(k, raising=False)
    connect, create = socket.socket.connect, socket.create_connection

    def only_here(self: socket.socket, addr: Any) -> None:
        if addr[0] not in ("127.0.0.1", "::1"):
            raise AssertionError(f"a test tried to connect to {addr[0]}. Tests contact this machine only.")
        return connect(self, addr)

    def dial(address: Any, timeout: Any = None, *a: Any, **kw: Any) -> Any:
        d = Dial(address, timeout)
        e.dials.append(d)
        e.events.append("dial")
        d.sock = e.dial(address) if e.dial is not None else create(address, timeout, *a, **kw)
        return d.sock

    monkeypatch.setattr(socket.socket, "connect", only_here)
    monkeypatch.setattr(socket, "create_connection", dial)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    kr, errors = types.ModuleType("keyring"), types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))

    def get_password(service: str, name: str) -> str:
        e.events.append(f"login {name}")
        e.reads.append(threading.current_thread())
        return json.dumps({"user": e.user, "password": e.passwords[name], "enable": ""})

    setattr(kr, "get_password", get_password)
    setattr(kr, "errors", errors)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    yield e
    for s in e.servers:
        s.close()
    # on Linux a thread that has ended keeps its stack of 8 MB while its object is held
    SERVER_SIDE[:] = [t for t in SERVER_SIDE if t.is_alive()]
    e.finish()
    e.before.clear()  # a thread in it holds the harness of the test before, and that one the test before it
    gc.collect()  # the rest hold each other in circles: they stay until a collection
    assert e.broken == [], e.broken[0]


def said(text: str, want: str) -> None:
    """The exact sentence, where {T} is a time with one decimal."""
    assert re.fullmatch(re.escape(want).replace(r"\{T\}", r"\d+\.\d"), text), f"\n{text}\n{want}"


def need() -> None:
    """For a case that would pass without the module."""
    N.netconf


def key_line(names: str, key: Any) -> str:
    return f"{names} {key.get_name()} {key.get_base64()}"


def known_hosts(*lines: str) -> Path:
    f = Path.home() / ".ssh" / "known_hosts"
    f.write_bytes("".join(x + "\n" for x in lines).encode())
    return f


def strict(env: Env) -> None:
    env.mp.setenv("BOGO_STRICT_HOST_KEYS", "1")


def saved(folder: Path, answer: bytes | None = None, name: str = "R1", caps: list[str] = H1,
          file: str = CFG_FILE) -> Path:
    """A folder of saved answers, written by hand."""
    d = folder / name / "netconf"
    d.mkdir(parents=True, exist_ok=True)
    (d / "hello.txt").write_bytes("".join(c + "\n" for c in caps).encode())
    if answer is not None:
        (d / file).write_bytes(answer)
    return d / file


def stopped(call: Callable[[], object], ready: Callable[[], object], pause: float = 0.2) -> float:
    """Press Ctrl+C in this process when ready() holds and a moment has passed. The call must end as a stop.
    Gives the seconds from the press to the end. interrupt_main does what the signal does, on both systems."""
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    pressed: list[float] = []
    giving_up = threading.Event()

    def press() -> None:
        if until(lambda: giving_up.is_set() or ready(), 90) and not giving_up.is_set():
            time.sleep(pause)
            if not giving_up.is_set():
                pressed.append(time.monotonic())
                _thread.interrupt_main()

    t = threading.Thread(target=press, daemon=True)
    SERVER_SIDE.append(t)
    try:
        t.start()
        try:
            call()
        except KeyboardInterrupt:
            assert pressed, "a stop came that this test did not send"
            return time.monotonic() - pressed[0]
        finally:
            giving_up.set()
            try:
                t.join()
                if not pressed or sys.exc_info()[0] is not KeyboardInterrupt:
                    time.sleep(0.3)  # a stop that came too late is taken here
            except KeyboardInterrupt:
                pass
        pytest.fail("the call came back as if there were no stop")
    finally:
        signal.signal(signal.SIGINT, old)


# === the surface (NX4 to NX9) =============================================================================

def test_nx4_the_names_and_the_signature() -> None:
    """The step 4c part. READING: get and get_config take no argument in 4c, and only `path` later."""
    need()
    assert N.__all__ == ["NetconfSession", "XmlReply", "netconf"]
    for name in N.__all__:
        assert getattr(prelude, name) is getattr(N, name) and name in prelude.__all__
    got = inspect.signature(N.netconf).parameters
    assert list(got) == ["d", "via", "port", "timeout"]
    assert (got["via"].default, got["port"].default, got["timeout"].default) == (None, 830, Duration(60, "s"))
    assert got["d"].default is inspect.Parameter.empty
    for f in (N.NetconfSession.get, N.NetconfSession.get_config):
        assert list(inspect.signature(f).parameters) in (["self"], ["self", "path"])


def test_the_constants() -> None:
    """The table of section 12, each value."""
    assert [N._CONNECT_WAIT, N._BANNER_WAIT, N._KEX_WAIT, N._LOGIN_WAIT, N._CHANNEL_WAIT, N._SUBSYSTEM_WAIT,
            N._HELLO_WAIT, N._OPENING_WAIT, N._CLOSE_WAIT, N._STEP] == [15, 15, 30, 30, 15, 15, 30, 60, 5, 0.1]
    assert N._RPC_WAIT == Duration(60, "s")
    assert (N._MAX_REPLY, N._MAX_DEPTH, N.PLATFORMS) == (67108864, 256, ("junos", "iosxe"))


def test_nx5_the_public_names(env: Env) -> None:
    five = {"device", "capabilities", "get_config", "get", "close"}
    cls = N.NetconfSession
    assert {n for n in [*dir(cls), *cls.__annotations__] if not n.startswith("_")} <= five
    nc = env.open(env.server())
    assert {n for n in dir(nc) if not n.startswith("_")} == five
    assert nc.device.name == "R1"


def test_nx6_not_a_session() -> None:
    assert not issubclass(N.NetconfSession, device.Session)


def test_nx7_what_is_imported() -> None:
    need()
    p = subprocess.run([sys.executable, "-c", "import sys, bogolang.prelude, bogolang.netconf; "
                        "print('paramiko' in sys.modules, 'ncclient' in sys.modules, 'lxml' in sys.modules)"],
                       cwd=PROJECT, capture_output=True, text=True, timeout=120)
    assert p.stdout.split() == ["False"] * 3, p.stderr
    files = [*(PROJECT / "bogolang").rglob("*.py"), PROJECT / "pyproject.toml", PROJECT / "tools" / "versions.txt"]
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "ncclient" not in text.lower(), f
        assert f.suffix != ".py" or not re.search(r"^\s*(import|from)\s+lxml\b", text, re.M), f


def test_nx9_repr(env: Env) -> None:
    s = env.server(answers=["<data><a>SENTINEL</a></data>"])
    nc = env.open(s)
    assert repr(nc) == f"NetconfSession(device='R1', port={s.port})"
    r = nc.get_config()
    # READING: for an empty path WHAT is "get-config of the whole configuration"
    assert repr(r) == f"XmlReply({CFG}, R1, {len(r.text)} characters)"
    assert "SENTINEL" not in repr(r)
    env.seen += [repr(nc), repr(r)]


# === the arguments (NX11 to NX15) =========================================================================

NM1 = ("NETCONF in Bogolang is for the platforms junos and iosxe. R1 has platform '{}'. NX-OS and ASA are not in this "
       "version, and an IOS-XE device needs platform iosxe.")
NM2 = "netconf: port is a number from 1 to 65535, not {}."
NM3 = "netconf: timeout is a time longer than zero and at most 24h, such as 60s, not {}."
NM4 = ("netconf: the address fe80::1%eth0 of R1 holds a zone. NETCONF to a link-local address is not supported in this "
       "version. Give its global address.")


def nothing(env: Env) -> None:
    assert (env.rows, env.events) == ([], [])


@pytest.fixture(params=["live", "replay"])
def mode(request: pytest.FixtureRequest, env: Env, tmp_path: Path) -> str:
    if request.param == "replay":
        saved(tmp_path)
        env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    return str(request.param)


@pytest.mark.parametrize("platform", ["ios", "nxos", "asa", "aireos", "netmiko:arista_eos"])
def test_nx11_platform(env: Env, mode: str, platform: str) -> None:
    d = env.device(platform=platform)
    assert env.fails(ValueError, lambda: N.netconf(d)) == NM1.format(platform)
    nothing(env)


@pytest.mark.parametrize("port", [0, 65536, -1, True, "830"])
def test_nx12_port(env: Env, mode: str, port: Any) -> None:
    assert env.fails(ValueError, lambda: N.netconf(env.device(), port=port)) == NM2.format(repr(port))
    nothing(env)


@pytest.mark.parametrize("wait", [Duration(0, "s"), Duration(-5, "s"), 60, Duration(25, "h"), None, "60s"])
def test_nx13_timeout(env: Env, mode: str, wait: Any) -> None:
    shown = str(wait) if isinstance(wait, Duration) else repr(wait)
    assert env.fails(ValueError, lambda: N.netconf(env.device(), timeout=wait)) == NM3.format(shown)
    nothing(env)


@pytest.mark.parametrize("more", [{"port": 1}, {"port": 65535}, {"timeout": Duration(24, "h")},
                                  {"timeout": Duration(1, "ms")}])
@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_nx11_to_13_what_passes(env: Env, tmp_path: Path, platform: str, more: dict[str, Any]) -> None:
    saved(tmp_path)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    assert N.netconf(env.device(platform=platform), **more).capabilities == H1


def test_nx14_zone(env: Env, mode: str) -> None:
    assert env.fails(ValueError, lambda: N.netconf(env.device("fe80::1%eth0"))) == NM4
    nothing(env)


def test_nx15_the_order(env: Env, mode: str) -> None:
    strict(env)  # NM4 comes before any key is looked up: there is no file of known keys here
    zone, bad = "fe80::1%eth0", Duration(0, "s")
    calls = [(NM1.format("ios"), "ios", 0, bad), (NM2.format("0"), "junos", 0, bad),
             (NM3.format(str(bad)), "junos", 830, bad), (NM4, "junos", 830, Duration(60, "s"))]
    for want, platform, port, wait in calls:
        assert env.fails(ValueError, lambda: N.netconf(env.device(zone, platform=platform), port=port,
                                                       timeout=wait)) == want
    nothing(env)


def test_nx15_a_via_with_a_zone_is_as_for_ssh(env: Env) -> None:
    def no_answer(address: Any) -> Any:
        raise TimeoutError("timed out")

    env.dial = no_answer
    jump = env.device("fe80::1%eth0", "J1", "ios", "jump")
    text = env.not_opened(TimeoutError, lambda: N.netconf(env.device("192.0.2.1"), via=jump))
    said(text, "J1 (fe80::1%eth0, port 22) did not answer: no session after {T} seconds.")
    assert [d.address for d in env.dials] == [("fe80::1%eth0", 22)]


# === the opening (NX16 to NX33) ===========================================================================

def test_nx16_base_1_1(env: Env, host: str) -> None:
    s = env.server(host, answers=["<data><a>one</a></data>"])
    with env.open(s) as nc:
        assert nc.capabilities == H1
        assert "<a>one</a>" in nc.get_config().text
    assert s.conns[0].chunks == [1, 1]  # each request in one chunk, close-session too
    assert env.rows == [("R1", "netconf", True, ""), ("R1", "netconf get-config running", True, "")]
    env.over()


def test_nx17_base_1_0(env: Env, host: str) -> None:
    s = env.server(host, caps=H0, answers=["<data><a>one</a></data>"])
    with env.open(s) as nc:
        assert "<a>one</a>" in nc.get_config().text
    c = s.conns[0]
    assert c.raw_in == OUR_HELLO + MARK + b"".join(r + MARK for r in c.requests)
    assert s.ops == ["get-config", "close-session"] and not any(b"\n#" in r for r in c.requests)


def test_only_base_1_1_in_the_hello(env: Env) -> None:
    s = env.server(caps=[B11])
    with env.open(s) as nc:
        nc.get()
    assert s.conns[0].chunks == [1, 1]


def test_nx18_capabilities(env: Env) -> None:
    nc = env.open(env.server())
    nc.capabilities.clear()
    nc.capabilities.append("x")
    assert nc.capabilities == H1
    nc.close()
    assert nc.capabilities == H1


def test_nx19_the_connection_to_the_address(env: Env, host: str) -> None:
    s = env.server(host)
    env.open(s).close()
    assert [d.address for d in env.dials] == [(host, s.port)]


@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_nx20_a_closed_port(env: Env, host: str, platform: str) -> None:
    if platform == "junos":  # a real refusal; Windows takes 2 s for it
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as x:
            x.bind((host, 0))
            port = x.getsockname()[1]
    else:
        port = 830

        def refuse(address: Any) -> Any:
            raise ConnectionRefusedError(errno.ECONNREFUSED, "refused")
        env.dial = refuse
    text = env.not_opened(ConnectionError, lambda: N.netconf(env.device(host, platform=platform), port=port))
    said(text, f"R1 ({host}, port {port}) refused the connection, after {{T}} seconds. NETCONF may be off "
               f"({ON[platform]}), or on another port: give it with port=.")
    assert [d.address for d in env.dials] == [(host, port)]


def test_nx21_no_answer_to_the_connection(env: Env) -> None:
    def no_answer(address: Any) -> Any:
        raise TimeoutError("timed out")

    env.dial = no_answer
    text = env.not_opened(TimeoutError, lambda: N.netconf(env.device("192.0.2.1")))
    said(text, "R1 (192.0.2.1, port 830) did not answer: no connection after {T} seconds. The device may be down, a "
               "firewall may stop this port, or NETCONF may be on another port: give it with port=.")
    assert [(d.address, d.wait) for d in env.dials] == [(("192.0.2.1", 830), 15)]


@pytest.mark.parametrize("fault", [OSError("no way there"), OSError(errno.ENETUNREACH, "no way there")])
def test_nx22_another_error_of_the_connection(env: Env, fault: OSError) -> None:
    """READING: the words of the system are the words alone, with no number, as hostkeys.read_file gives them."""
    def broken(address: Any) -> Any:
        raise fault

    env.dial = broken
    text = env.not_opened(ConnectionError, lambda: N.netconf(env.device("192.0.2.1")))
    said(text, "No connection to R1 (192.0.2.1, port 830), after {T} seconds (no way there).")


def test_nx23_no_banner(env: Env, host: str) -> None:
    env.mp.setattr(N, "_BANNER_WAIT", 0.6)
    s = env.server(host, tcp="mute")
    text = env.not_opened(ConnectionError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) opened no SSH session, after {{T}} seconds (Error reading SSH protocol "
               "banner).")
    assert s.gone()


def test_nx23_closed_at_once(env: Env, host: str) -> None:
    need()
    s = env.server(host, tcp="close")
    t0 = time.monotonic()
    text = env.not_opened(ConnectionError, lambda: env.open(s))
    assert time.monotonic() - t0 < 3
    assert re.fullmatch(rf"R1 \({host}, port {s.port}\) opened no SSH session, after \d+\.\d seconds \(\S.*\)\.", text)


def test_nx23_a_banner_and_nothing_more(env: Env, host: str) -> None:
    env.mp.setattr(N, "_KEX_WAIT", 0.6)
    s = env.server(host, tcp="banner")
    text = env.not_opened(TimeoutError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) did not answer the SSH key exchange, after {{T}} seconds. Nothing was read.")
    assert s.gone()


def test_nx24_a_wrong_password(env: Env, host: str) -> None:
    s = env.server(host, password=secrets.token_hex(8))
    text = env.not_opened(PermissionError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) refused the login, after {{T}} seconds. Check the login stored for it.")
    assert s.logins == [("password", False)] and s.gone()


@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_nx25_the_subsystem_is_refused(env: Env, host: str, platform: str) -> None:
    s = env.server(host, subsystem="refuse")
    text = env.not_opened(RuntimeError, lambda: env.open(s, platform))
    said(text, f"R1 ({host}, port {s.port}) took the login but has no NETCONF there. NETCONF may be off ({ON[platform]}), "
               "or on another port: give it with port=.")
    assert s.gone()


@pytest.mark.parametrize("step, limit, words", [("auth", "_LOGIN_WAIT", "the login"),
                                                ("session", "_CHANNEL_WAIT", "the request for a session"),
                                                ("subsystem", "_SUBSYSTEM_WAIT", "the request for NETCONF")])
def test_nx26_a_step_that_is_never_answered(env: Env, host: str, step: str, limit: str, words: str) -> None:
    env.mp.setattr(N, limit, 0.6)
    s = env.server(host, **{step: "silent"})
    t0 = time.monotonic()
    text = env.not_opened(TimeoutError, lambda: env.open(s))
    assert time.monotonic() - t0 < 4
    said(text, f"R1 ({host}, port {s.port}) did not answer {words}, after {{T}} seconds. Nothing was read.")
    assert s.gone()


def _drip(c: Conn) -> None:
    for b in hello_of(H1):
        c.raw(bytes([b]))
        time.sleep(0.05)


@pytest.mark.parametrize("hello", [None, lambda c: c.raw(hello_of(H1)[:60]), _drip], ids=["none", "half", "drip"])
def test_nx27_no_whole_hello(env: Env, host: str, hello: Any) -> None:
    """The drip shows that the limit is for the whole hello, not for each read of it."""
    env.mp.setattr(N, "_HELLO_WAIT", 0.8)
    s = env.server(host, hello=hello)
    t0 = time.monotonic()
    text = env.not_opened(TimeoutError, lambda: env.open(s, timeout=Duration(60, "s")))
    assert time.monotonic() - t0 < 4
    said(text, f"R1 ({host}, port {s.port}) took the login but sent no whole NETCONF hello, after {{T}} seconds. "
               "Nothing was read.")
    assert s.gone() and s.requests == []


def test_timeout_is_not_the_time_of_the_opening(env: Env) -> None:
    """Section 7: timeout does not change the times of the opening (NF15)."""
    env.open(env.server(slow={"hello": 0.8}), timeout=Duration(300, "ms"))


@pytest.mark.parametrize("caps", [H1[2:], [], [B10 + "0", B11 + "1", "x" + B10]])
def test_nx28_neither_base(env: Env, host: str, caps: list[str]) -> None:
    s = env.server(host, caps=caps)
    text = env.not_opened(RuntimeError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) sent a NETCONF hello that names neither base:1.0 nor base:1.1, so no "
               "request was sent.")
    assert s.gone() and s.requests == []
    assert s.conns[0].raw_in in (b"", OUR_HELLO + MARK)


GOOD_HELLO = hello_of(H1)
BAD_HELLOS = [
    (b"<hello><capabilities></hello>", "it is not XML that can be read"),
    (b"", "it is not XML that can be read"),
    (b"<rpc-reply/>", "it is not a hello"),
    (b"<!DOCTYPE hello>" + GOOD_HELLO, "it holds a DOCTYPE, which NETCONF never uses"),
    (GOOD_HELLO.replace(b"<session-id>4", b"<session-id>\xff"), "it is not UTF-8 text"),
    (GOOD_HELLO.replace(b"4</session-id>", b"4</session-id>" + b"<a>" * 256 + b"</a>" * 256),
     "it is nested deeper than 256 levels"),
    (b"<hello>" + b"x" * MIB, "it is larger than 1 MiB"),
]


@pytest.mark.parametrize("hello, reason", BAD_HELLOS, ids=["broken", "empty", "root", "doctype", "utf8", "deep", "size"])
def test_nx29_a_hello_that_cannot_be_used(env: Env, host: str, hello: bytes, reason: str) -> None:
    env.mp.setattr(N, "_MAX_REPLY", MIB)
    big = len(hello) > MIB  # one that is too large never sends its end mark
    s = env.server(host, hello=(lambda c: c.raw(hello)) if big else hello)
    t0 = time.monotonic()
    text = env.not_opened(RuntimeError, lambda: env.open(s))
    assert time.monotonic() - t0 < 5
    said(text, f"R1 ({host}, port {s.port}) sent a NETCONF hello that cannot be used: {reason}. Nothing was read.")
    assert s.gone() and s.requests == []


@pytest.mark.parametrize("how", [{"session": "hang"}, {"subsystem": "hang"}, {"hello": lambda c: c.hang()}],
                         ids=["before the session", "before the subsystem", "after it"])
@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_nx30_closed_after_the_login(env: Env, host: str, platform: str, how: dict[str, Any]) -> None:
    s = env.server(host, **how)
    text = env.not_opened(ConnectionError, lambda: env.open(s, platform))
    said(text, f"R1 ({host}, port {s.port}) took the login and closed the session before its NETCONF hello, after "
               f"{{T}} seconds. NETCONF may be off ({ON[platform]}).")


def test_nx33_nothing_of_the_users_ssh(env: Env, host: str) -> None:
    folder = Path.home() / ".ssh"
    (folder / "config").write_text("Host *\n  Port 1\n  User other\n  ProxyCommand false\n", encoding="utf-8")
    RSA.write_private_key_file(str(folder / "id_rsa"))
    env.mp.setenv("SSH_AUTH_SOCK", str(folder / "agent"))
    s = env.server(host)
    env.open(s).close()
    assert s.logins == [("password", True)]


# === host keys (NX35 to NX45, NX178) ======================================================================

def named(host: str, port: int) -> str:
    return f"[{host}]:{port}"


def refused_key(env: Env, call: Callable[[], object], case: str, name: str = "R1", row: str = "R1") -> str:
    with pytest.raises(HostKeyError) as e:
        call()
    assert (e.value.case, e.value.device) == (case, name)
    assert env.rows == [(row, "netconf", False, str(e.value))]
    assert e.value.__cause__ is None and (e.value.__suppress_context__ or e.value.__context__ is None)
    env.over()
    return str(e.value)


def test_nx35_not_strict_takes_any_key_and_reads_no_file(env: Env, host: str) -> None:
    s = env.server(host)
    known_hosts(key_line(named(host, s.port), EC2))  # a changed key, which nobody looks at
    touched: list[str] = []

    def spy(real: Any) -> Any:
        def opened(file: Any, *a: Any, **kw: Any) -> Any:
            if ".ssh" in str(file):
                touched.append(str(file))
            return real(file, *a, **kw)
        return opened

    env.mp.setattr(builtins, "open", spy(builtins.open))
    env.mp.setattr(io, "open", spy(io.open))
    env.open(s).close()
    assert touched == []


@pytest.mark.parametrize("hashed", [False, True])
def test_nx36_the_right_key(env: Env, host: str, hashed: bool) -> None:
    strict(env)
    s = env.server(host)
    name = named(host, s.port)
    known_hosts(key_line(paramiko.HostKeys.hash_host(name) if hashed else name, EC))
    env.open(s).close()
    assert s.logins == [("password", True)]


def test_nx37_the_line_of_port_22_does_not_count(env: Env, host: str) -> None:
    strict(env)
    s = env.server(host)
    f = known_hosts(key_line(host, EC))
    text = refused_key(env, lambda: env.open(s), "unknown")
    assert f"Known keys are read from {f} only." in text
    assert (s.conns, env.events) == ([], [])


def test_nx38_no_file(env: Env, host: str) -> None:
    strict(env)
    s = env.server(host)
    f = Path.home() / ".ssh" / "known_hosts"
    text = refused_key(env, lambda: env.open(s), "unknown")
    assert text == (f"The host key of R1 ({host}, port {s.port}) is not known, and this session checks host keys. "
                    f"Nothing was sent to it. There is no file {f}, so no key is known. To make its key known, connect "
                    "once with OpenSSH from this computer, check the fingerprint it shows with the owner of the device, "
                    f"and answer yes: ssh -p {s.port} {host}")
    assert (s.conns, env.events) == ([], [])


@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_nx39_another_key_of_the_same_type(env: Env, host: str, platform: str) -> None:
    strict(env)
    s = env.server(host, keys=(EC2,))
    f = known_hosts("# a comment", key_line(named(host, s.port), EC))
    text = refused_key(env, lambda: env.open(s, platform), "changed")
    assert text == (f"The host key of R1 ({host}, port {s.port}) has changed: it offered the {EC.get_name()} key "
                    f"{EC2.fingerprint}, and {f}, line 2, holds {EC.fingerprint} for it. No login was sent to it. The "
                    "device or its key may have been replaced, or another machine answers in its place. Check with the "
                    "owner of the device. If the new key is right, remove the old one with ssh-keygen -R "
                    f"\"[{host}]:{s.port}\", then make the new one known: ssh -p {s.port} {host}")
    assert s.logins == [] and s.gone()


def test_nx40_only_another_type_is_known(env: Env, host: str) -> None:
    strict(env)
    s = env.server(host)
    known_hosts(key_line(named(host, s.port), RSA))
    text = refused_key(env, lambda: env.open(s), "other type")
    assert text.startswith(f"R1 ({host}, port {s.port}) offers no host key of the types known for it in ")
    assert s.logins == []


def test_nx41_the_second_known_key(env: Env, host: str) -> None:
    strict(env)
    s = env.server(host, keys=(EC,))
    name = named(host, s.port)
    known_hosts(key_line(name, ED), key_line(name, EC))
    env.open(s).close()
    assert s.logins == [("password", True)]


def test_nx42_a_revoked_key(env: Env, host: str) -> None:
    strict(env)
    s = env.server(host, keys=(EC2,))
    f = known_hosts(key_line(named(host, s.port), EC), "@revoked " + key_line("*", EC2))
    assert refused_key(env, lambda: env.open(s), "revoked") == (
        f"The host key of R1 ({host}, port {s.port}) is revoked in {f}, line 2: it offered the {EC2.get_name()} key "
        f"{EC2.fingerprint}. No login was sent to it. Check with the owner of the device.")
    assert s.logins == []


def test_nx43_two_keys_of_one_type(env: Env, host: str) -> None:
    strict(env)
    s = env.server(host)
    name = named(host, s.port)
    known_hosts(key_line(name, EC), key_line(name, EC2))
    text = refused_key(env, lambda: env.open(s), "two keys")
    assert f"for R1 ({host}, port {s.port}) (lines 1 and 2)" in text
    assert (s.conns, env.events) == ([], [])


def test_nx44_no_temporary_file(env: Env, host: str, tmp_path: Path) -> None:
    strict(env)
    s = env.server(host)
    known_hosts(key_line(named(host, s.port), EC))
    N.netconf

    def none(*a: Any, **kw: Any) -> Any:
        raise AssertionError("a temporary file was asked for")

    for name in ("mkdtemp", "mkstemp", "NamedTemporaryFile", "TemporaryFile", "TemporaryDirectory"):
        env.mp.setattr(tempfile, name, none)
    env.open(s).close()


@pytest.mark.parametrize("line, good", [("{}", True), ("[{}]:22", False)])
def test_nx45_port_22_and_the_plain_line(env: Env, host: str, line: str, good: bool) -> None:
    """Port 22 is the port of the call; the fake connect leads to the test server."""
    strict(env)
    s = env.server(host)
    real = socket.socket

    def there(address: Any) -> Any:
        assert address == (host, 22)
        x = real(socket.AF_INET6 if ":" in host else socket.AF_INET)
        x.connect((host, s.port))
        return x

    env.dial = there
    known_hosts(key_line(line.format(host), EC))
    if good:
        N.netconf(env.device(host), port=22).close()
        assert s.logins == [("password", True)]
    else:
        assert refused_key(env, lambda: N.netconf(env.device(host), port=22), "unknown").endswith(f" ssh {host}")


@pytest.mark.parametrize("bracket, case", [(RSA, "other type"), (EC, "changed")])
def test_nx178_the_plain_line_never_helps(env: Env, host: str, bracket: Any, case: str) -> None:
    strict(env)
    s = env.server(host, keys=(EC2,))
    known_hosts(key_line(named(host, s.port), bracket), key_line(host, EC2))
    refused_key(env, lambda: env.open(s), case)
    assert s.logins == []


# === the jump host (NX47 to NX53) =========================================================================

@pytest.mark.parametrize("jump, address", [("127.0.0.1", "192.0.2.11"), ("::1", "2001:db8::11"),
                                           ("127.0.0.1", "2001:db8::11"), ("::1", "192.0.2.11")])
def test_nx47_through_the_jump_host(env: Env, jump: str, address: str) -> None:
    need_v6(jump)
    j, dev, call = env.jumped(jump, address, answers=["<data><a>far</a></data>"])
    with call() as nc:
        assert "<a>far</a>" in nc.get_config().text
    assert j.targets == [(address, 830)]
    assert [d.address for d in env.dials] == [(jump, j.port)]
    assert [r[:3] for r in env.rows] == [("R2", "netconf", True), ("R2", "netconf get-config running", True)]
    assert (j.logins, dev.logins) == ([("password", True)], [("password", True)])
    assert j.gone()  # NX53, after close
    env.over()


@pytest.mark.parametrize("ends", ["close", "error", "stop"])
def test_nx53_no_thread_ends_with_a_traceback(env: Env, ends: str) -> None:
    """4-6, "no thread traceback". The session to the device runs over a channel of the session to the jump host.
    When the socket under both is shut, the thread of the first one closes that channel, and paramiko raises
    EOFError in it when the second one has already ended. Tried several times: it is a matter of moments."""
    for _ in range(6):
        j, _, call = env.jumped(answers=["<ok/>"])
        nc = call()
        if ends == "close":
            nc.close()
        elif ends == "error":
            env.fails(RuntimeError, nc.get)
        else:
            with pytest.raises(KeyboardInterrupt):
                with nc:
                    raise KeyboardInterrupt
        assert j.gone()
        env.over()


def test_nx47_another_port(env: Env) -> None:
    j, _, call = env.jumped()
    call(port=2022).close()
    assert j.targets == [("192.0.2.11", 2022)]


def test_nx48_w_names_the_jump_host(env: Env, host: str) -> None:
    j, dev, call = env.jumped(host, password=secrets.token_hex(8))
    text = env.not_opened(PermissionError, call, "R2")
    said(text, "R2 (192.0.2.11, port 830, through J1) refused the login, after {T} seconds. Check the login stored for "
               "it.")
    assert dev.logins == [("password", False)] and j.gone()  # NX53, after an error


def shorter_forward(env: Env) -> None:
    """The 15 s of the channel inside _tunnel are a number in its text: the package's call is shortened."""
    real = paramiko.Transport.open_channel

    def short(self: Any, kind: str, *a: Any, **kw: Any) -> Any:
        if kind == "direct-tcpip":
            kw["timeout"] = 0.6
        return real(self, kind, *a, **kw)

    env.mp.setattr(paramiko.Transport, "open_channel", short)


@pytest.mark.parametrize("forward", [2, "silent"])
@pytest.mark.parametrize("platform", ["junos", "iosxe"])
def test_nx49_the_jump_host_cannot_reach_the_device(env: Env, host: str, platform: str, forward: Any) -> None:
    shorter_forward(env)
    j, _, _ = env.jumped(host, jump={"forward": forward})
    r2, j1 = env.device("192.0.2.11", "R2", platform, "dev"), env.device(host, "J1", "ios", "jump")
    text = env.not_opened(ConnectionError, lambda: N.netconf(r2, via=j1), "R2")
    assert text == (f"J1 could not reach R2 (192.0.2.11, port 830). NETCONF may be off ({ON[platform]}), a firewall may "
                    "stop this port, or NETCONF may be on another port: give it with port=.")
    assert j.gone()


NO_PATH = ("J1 refused to open a path to R2. A jump host must be an SSH server that allows forwarding. A Linux server "
           "does. A Cisco device does not.")


def test_nx49_code_1_keeps_the_sentence_of_today(env: Env, host: str) -> None:
    j, _, call = env.jumped(host, jump={"forward": 1})
    assert env.not_opened(RuntimeError, call, "R2") == NO_PATH
    assert j.gone()


@pytest.mark.parametrize("forward", [1, 2, "silent"])
def test_nx49_through_ssh_nothing_changes(env: Env, forward: Any) -> None:
    need()
    shorter_forward(env)
    j, _, _ = env.jumped(jump={"forward": forward})
    r2, j1 = env.device("192.0.2.11", "R2", "ios", "dev"), env.device(name="J1", platform="ios", login="jump")
    if forward == "silent":
        text = env.fails(ConnectionError, lambda: ssh(r2, via=j1))
        said(text, f"No session to J1 (127.0.0.1, port {j.port}), after {{T}} seconds (Timeout opening channel.).")
    else:
        assert env.fails(RuntimeError, lambda: ssh(r2, via=j1)) == NO_PATH
    assert env.rows == [("R2", "ssh", False, env.seen[0])]


def test_nx50_the_jump_host_refuses_the_login(env: Env, host: str) -> None:
    j, dev, call = env.jumped(host, jump={"password": "another"})
    text = env.not_opened(PermissionError, call, "R2")
    said(text, f"J1 ({host}, port {j.port}) refused the login, after {{T}} seconds. Check the login stored for it.")
    assert dev.conns == [] and j.gone()


def test_nx50_no_connection_to_the_jump_host(env: Env) -> None:
    def refuse(address: Any) -> Any:
        raise ConnectionRefusedError("refused here")

    env.dial = refuse
    jump = env.device("198.51.100.5", "J1", "ios", "jump")
    text = env.not_opened(ConnectionError, lambda: N.netconf(env.device("192.0.2.1"), via=jump))
    said(text, "No session to J1 (198.51.100.5, port 22), after {T} seconds (refused here).")


def test_nx51_an_unknown_jump_host(env: Env, host: str) -> None:
    strict(env)
    j, _, call = env.jumped(host)
    known_hosts(key_line(named("192.0.2.11", 830), EC))
    text = refused_key(env, call, "unknown", "J1", "R2")
    assert text.startswith(f"The host key of the jump host J1 ({host}, port {j.port}) is not known")
    assert (j.conns, env.events) == ([], [])


def test_nx51_both_known(env: Env, host: str) -> None:
    strict(env)
    j, dev, call = env.jumped(host, keys=(ED,))
    known_hosts(key_line(named(host, j.port), EC), key_line(named("192.0.2.11", 830), ED))
    call().close()
    assert dev.logins == [("password", True)]


def test_nx51_a_changed_key_behind_the_jump_host(env: Env) -> None:
    strict(env)
    j, dev, call = env.jumped(keys=(EC2,))
    known_hosts(key_line(named("127.0.0.1", j.port), EC), key_line(named("192.0.2.11", 830), EC))
    text = refused_key(env, call, "changed", "R2", "R2")
    assert "The host key of R2 (192.0.2.11, port 830, through J1) has changed" in text
    assert dev.logins == [] and j.gone()


@pytest.mark.parametrize("jump, jump_port, port, want", [
    ("198.51.100.5", 22, 830, "ssh -J 198.51.100.5 -p 830 192.0.2.1"),
    ("2001:db8::5", 22, 830, "ssh -J [2001:db8::5] -p 830 192.0.2.1"),
    ("198.51.100.5", 22, 22, "ssh -J 198.51.100.5 192.0.2.1"),
    ("198.51.100.5", 2222, 830, "ssh -J 198.51.100.5:2222 -p 830 192.0.2.1"),
    ("2001:db8::5", 2222, 830, "ssh -J [2001:db8::5]:2222 -p 830 192.0.2.1"),
])
def test_nx51_the_advice(env: Env, jump: str, jump_port: int, port: int, want: str) -> None:
    strict(env)
    env.mp.setattr(device, "_SSH_PORT", jump_port)
    known_hosts(key_line(jump if jump_port == 22 else named(jump, jump_port), EC))
    text = refused_key(env, lambda: N.netconf(env.device("192.0.2.1"), via=env.device(jump, "J1", "ios", "jump"),
                                              port=port), "unknown")
    assert text.endswith(f"answer yes: {want}")
    assert env.events == []


def test_nx51_where_without_the_new_argument_is_as_today() -> None:
    need()
    jump = ("J1", IP("198.51.100.5"))
    w = hostkeys.Where("R1", IP("192.0.2.1"), 830, jump)
    assert w.to_know() == "ssh -J 198.51.100.5:830 -p 830 192.0.2.1"
    assert hostkeys.Where("R1", IP("192.0.2.1"), 22, jump).to_know() == "ssh -J 198.51.100.5 192.0.2.1"


def test_nx52_ssh_still_asks_for_its_own_port(env: Env) -> None:
    j, _, call = env.jumped()
    call().close()
    r2, j1 = env.device("192.0.2.11", "R2", "ios", "dev"), env.device(name="J1", platform="ios", login="jump")
    env.servers[0].password = secrets.token_hex(8)
    said(env.fails(PermissionError, lambda: ssh(r2, via=j1)),
         f"R2 (192.0.2.11, port {j.port}) refused the login, after {{T}} seconds. Check the login stored for it.")
    assert j.targets == [("192.0.2.11", 830), ("192.0.2.11", j.port)]


def test_nx53_after_a_stop(env: Env, host: str) -> None:
    j, dev, call = env.jumped(host, answers=[lambda c, mid: None])
    nc = call()
    assert stopped(nc.get_config, lambda: dev.requests) < 2
    assert j.gone()
    env.over()


# === requests on the wire (NX54 to NX57), the wall (NX60 to NX64) =========================================

RPC = '<nc:rpc xmlns:nc="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="%d">%s</nc:rpc>'
GET_CONFIG = "<nc:get-config><nc:source><nc:running/></nc:source></nc:get-config>"


def test_nx54_nx56_nx166_the_requests(env: Env, host: str) -> None:
    """READING: get() with nothing to filter is <nc:get/>, and the close <nc:close-session/>."""
    s = env.server(host)
    with env.open(s) as nc:
        nc.get_config()
        nc.get()
    want = [(RPC % (i, body)).encode() for i, body in
            enumerate([GET_CONFIG, "<nc:get/>", "<nc:close-session/>"], 1)]
    assert s.requests == want  # NX164: the ids are 1, 2, 3
    assert s.conns[0].raw_in == OUR_HELLO + MARK + b"".join(chunk(r) + END for r in want)
    assert s.ops == ["get-config", "get", "close-session"]


def test_nx57_each_its_own_answer(env: Env, host: str) -> None:
    s = env.server(host, answers=["<data><a>first</a></data>", "<data><a>second</a></data>"])
    nc = env.open(s)
    one, two = nc.get_config(), nc.get()
    assert "first" in one.text and "second" in two.text and "second" not in one.text


def call_rpc(nc: Any, op: str) -> Any:
    """READING: _rpc is a method of the session, or a function of the module that takes the session. What it
    needs beside the operation is filled with empty texts: the check comes before anything looks at it."""
    f, args = (nc._rpc, [op]) if hasattr(nc, "_rpc") else (N._rpc, [nc, op])
    empty = [p for p in inspect.signature(f).parameters.values() if p.default is p.empty]
    more = ["" for p in empty if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)][len(args):]
    return f(*args, *more, **{p.name: "" for p in empty if p.kind is p.KEYWORD_ONLY})


OPS = ["edit-config", "lock", "commit", "kill-session", "get-schema", "command", "GET"]


def test_nx60_the_wall(env: Env, host: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    for op in OPS:
        assert env.fails(PermissionError, lambda: call_rpc(nc, op)) == (
            f"netconf is read-only: {op} is not get, get-config or close-session. Nothing was sent.")
    nc.get()  # the session was not touched, and nothing was sent before this
    assert s.ops == ["get"]
    assert [r[1] for r in env.rows] == ["netconf", "netconf get"]
    nc.close()
    env.fails(PermissionError, lambda: call_rpc(nc, "commit"))  # the check is the first line


def test_nx61_the_wall_in_a_replay(env: Env, tmp_path: Path) -> None:
    for op in OPS:
        name = op.lower().replace("-", "_")
        saved(tmp_path, b"<rpc-reply><data/></rpc-reply>", file=f"{name}_all_da39a3ee.xml")
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    nc = N.netconf(env.device())
    for op in OPS:
        assert env.fails(PermissionError, lambda: call_rpc(nc, op)) == (
            f"netconf is read-only: {op} is not get, get-config or close-session. Nothing was sent.")
    assert len(env.rows) == 1


def test_nx63_no_argument_for_a_datastore(env: Env) -> None:
    s = env.server()
    nc = env.open(s)
    for name in ("source", "datastore", "target"):
        with pytest.raises(TypeError):
            nc.get_config(**{name: "candidate"})
    assert s.requests == []


def test_nx64_read() -> None:
    assert type(N.READ) is frozenset and N.READ == {"get", "get-config", "close-session"}


# === failures of a request (NX65 to NX85) =================================================================

def test_nx65_an_rpc_error(env: Env, host: str) -> None:
    s = env.server(host, answers=[err("You may not", "access-denied", "protocol", "/rpc/get-config")])
    nc = env.open(s)
    text = env.fails(RuntimeError, nc.get_config)
    assert text == f"R1 refused {CFG}: access-denied (protocol), You may not, at /rpc/get-config."
    assert env.rows[1:] == [("R1", "netconf get-config running", False, text)]
    assert "<data/>" in nc.get().text  # the session goes on


NM16S = [
    (err(None, "t", "k", "/p"), "t (k), at /p."),
    (err("m", "t", None, "/p"), "t, m, at /p."),
    (err("m", "t", "k"), "t (k), m."),
    (err("m", None, "k", "/p"), "unknown error (k), m, at /p."),
    (err(), "unknown error."),
    (err("It said no.", "t", "k"), "t (k), It said no."),
    (err("It said no.", "t", "k", "/p"), "t (k), It said no, at /p."),
    (err("m", "t") + err("n", "u"), "t, m. It gave 1 more error."),
    (err("m", "t") + err("n", "u") * 3, "t, m. It gave 3 more errors."),
    (err(" \n m \t", "\n t \n", " k ", "\n/p\n"), "t (k), m, at /p."),
    (err("w", "v", severity="warning") + err("m", "t") + err("w", "v", severity="warning"), "t, m."),
    ("<data><a/></data>" + err("m", "t"), "t, m."),  # NX67
    (err("m", "t", severity=None), "t, m."),  # NX67
    ("<data/>" + err("m", "t", severity="fatal"), "t, m."),
    (err("m", "t", severity="Warning") + "<data/>", "t, m."),  # READING: only the exact word is a warning
    ('<x:rpc-error xmlns:x="urn:example:x"><x:error-tag>t</x:error-tag></x:rpc-error>', "t."),  # by local name
]


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx66_nx67_the_sentences_of_an_error(env: Env, caps: list[str]) -> None:
    nc = env.open(env.server(caps=caps, answers=[a for a, _ in NM16S]))
    for _, want in NM16S:
        assert env.fails(RuntimeError, nc.get) == f"R1 refused {ALL}: {want}"


def warned(env: Env) -> list[str]:
    return env.capsys.readouterr().err.splitlines()


def test_nx68_a_warning(env: Env, host: str) -> None:
    w = err("Old syntax", "t", severity="\n warning \n")
    s = env.server(host, answers=[w + "<data><a/></data>", "<data/>" + w + err("Second", severity="warning"),
                                  err(None, "only-tag", severity="warning") + "<data/>",
                                  err(None, None, severity="warning") + "<data/>"])
    nc = env.open(s)
    warned(env)
    first = f"warning: R1 answered {CFG} with a warning: "
    assert "<a/>" in nc.get_config().text and warned(env) == [first + "Old syntax"]
    nc.get_config()
    assert warned(env) == [first + "Old syntax", first + "Second"]
    nc.get_config()
    assert warned(env) == [first + "only-tag"]
    nc.get_config()
    assert warned(env) == [first + "unknown error"]
    assert all(r[2] for r in env.rows)


def cannot(reason: str, what: str = CFG) -> str:
    return f"R1: the answer to {what} cannot be used: {reason}. The session is closed."


@pytest.mark.parametrize("beside", ["<ok/>", ""])
def test_nx68_a_warning_with_no_data(env: Env, host: str, beside: str) -> None:
    nc = env.open(env.server(host, answers=[err("Old syntax", severity="warning") + beside]))
    warned(env)
    assert env.fails(RuntimeError, nc.get_config) == cannot("it holds neither data nor an error")
    assert warned(env) == [f"warning: R1 answered {CFG} with a warning: Old syntax"]
    env.closed(nc)


def test_nx69_an_rpc_error_inside_data(env: Env) -> None:
    nc = env.open(env.server(answers=[f"<data><log>{err('m', 't')}</log></data>"]))
    assert "<error-tag>t</error-tag>" in nc.get_config().text


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx70_nx71_no_answer(env: Env, host: str, caps: list[str]) -> None:
    late = threading.Event()

    def later(c: Conn, mid: str) -> None:
        late.wait(20)
        c.send(reply("<data>late</data>").replace(b"%ID%", mid.encode()))

    s = env.server(host, caps=caps, answers=[later])
    wait = Duration(500, "ms")
    nc = env.open(s, timeout=wait)
    text = env.fails(TimeoutError, nc.get_config)
    assert text == (f"R1 did not finish its answer to {CFG} in {wait}. The session is closed. Ask for a smaller part, or "
                    "give more time with timeout=.")
    assert env.rows[-1] == ("R1", "netconf get-config running", False, text)
    late.set()
    env.closed(nc)
    assert s.gone() and s.ops == ["get-config"]  # nothing was sent after the time-out, no close-session either
    env.over()


def test_nx70_a_dripping_answer_has_the_same_limit(env: Env) -> None:
    """The time runs from the first byte sent to the last byte of the answer, not from read to read."""
    def drip(c: Conn, mid: str) -> None:
        for b in reply("<data/>"):
            c.raw(chunk(bytes([b])))
            time.sleep(0.05)

    nc = env.open(env.server(answers=[drip]), timeout=Duration(600, "ms"))
    t0 = time.monotonic()
    env.fails(TimeoutError, nc.get)
    assert time.monotonic() - t0 < 1.6


LARGE = f"R1: the answer to {CFG} is larger than 1 MiB, the most Bogolang reads. The session is closed. Ask for a smaller part."


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx72_a_large_answer(env: Env, host: str, caps: list[str]) -> None:
    """The end of the message is never sent: the error comes from the count alone, long before the time-out."""
    env.mp.setattr(N, "_MAX_REPLY", MIB)
    body = reply("<data>" + "x" * MIB)
    s = env.server(host, caps=caps, answers=[lambda c, mid: c.raw(chunk(body) if s.v11 else body)])
    nc = env.open(s)
    t0 = time.monotonic()
    assert env.fails(RuntimeError, nc.get_config) == LARGE
    assert time.monotonic() - t0 < 5
    assert env.rows[-1] == ("R1", "netconf get-config running", False, LARGE)
    env.closed(nc)
    assert s.gone()


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx73_the_count_starts_again(env: Env, host: str, caps: list[str]) -> None:
    env.mp.setattr(N, "_MAX_REPLY", MIB)
    body = "<data>" + "x" * (MIB * 6 // 10) + "</data>"
    nc = env.open(env.server(host, caps=caps, answers=[body] * 3))
    for _ in range(3):
        assert len(nc.get().text) > MIB * 6 // 10


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx74_closed_in_the_middle(env: Env, host: str, caps: list[str]) -> None:
    def half(c: Conn, mid: str) -> None:
        part = reply("<data><a>SENTINEL</a>").replace(b"%ID%", mid.encode())
        c.raw(b"\n#900\n" + part if c.s.v11 else part)
        c.hang()

    nc = env.open(env.server(host, caps=caps, answers=[half]))
    text = env.fails(ConnectionError, nc.get_config)
    assert text == f"R1 closed the NETCONF session before it finished its answer to {CFG}."
    env.closed(nc)
    out = env.capsys.readouterr()
    assert "SENTINEL" not in " ".join([out.out, out.err, *env.seen, *(r[3] for r in env.rows)])
    env.over()


def test_nx74_the_answer_is_never_quoted(env: Env, host: str) -> None:
    nc = env.open(env.server(host, answers=["<data><a>SENTINEL</b></data>"]))
    assert env.fails(RuntimeError, nc.get_config) == cannot("it is not XML that can be read")
    out = env.capsys.readouterr()
    assert "SENTINEL" not in " ".join([out.out, out.err, *env.seen, *(r[3] for r in env.rows)])


def deep(levels: int) -> bytes:
    """An answer of so many levels, the root being level 1 and data level 2."""
    n = levels - 2
    return reply("<data>" + "<a>" * n + "</a>" * n + "</data>")


UNUSABLE = [  # NX75, NX76, NX78, NX79, NX80, NX83, NX196
    (reply("<data><a></data>"), "it is not XML that can be read"),
    (reply("<data/>") + b"<data/>", "it is not XML that can be read"),
    (reply("<data>&none;</data>"), "it is not XML that can be read"),
    (b"<!DOCTYPE rpc-reply>" + reply("<data/>"), "it holds a DOCTYPE, which NETCONF never uses"),
    (b"<!DOCTYPE foo><foo/>", "it holds a DOCTYPE, which NETCONF never uses"),
    (deep(257), "it is nested deeper than 256 levels"),
    (reply("<ok/>"), "it holds neither data nor an error"),
    (reply(""), "it holds neither data nor an error"),
    (reply("<data/><data/>"), "it holds data twice"),
    (b'<rpc message-id="%ID%"><data/></rpc>', "it is not an rpc-reply"),
    (b"<foo/>", "it is not an rpc-reply"),
    (reply("<data>\xff</data>").replace("\xff".encode(), b"\xff"), "it is not UTF-8 text"),
    (reply("<data>\xe9</data>").replace("\xe9".encode(), b"\xed\xa0\x80"), "it is not UTF-8 text"),
]
IDS = ["broken", "two roots", "entity", "doctype", "doctype of another root", "deep", "ok", "nothing", "two data", "rpc",
       "foo", "utf8", "surrogate"]


@pytest.mark.parametrize("answer, reason", UNUSABLE, ids=IDS)
def test_nx75_to_nx83_an_answer_that_cannot_be_used(env: Env, host: str, answer: bytes, reason: str) -> None:
    s = env.server(host, answers=[answer])
    nc = env.open(s)
    t0 = time.monotonic()
    text = env.fails(RuntimeError, nc.get_config)
    assert time.monotonic() - t0 < 3 and text == cannot(reason)
    assert env.rows[-1] == ("R1", "netconf get-config running", False, text)
    env.closed(nc)
    assert s.gone() and s.ops == ["get-config"]


@pytest.mark.parametrize("answer, reason", UNUSABLE, ids=IDS)
def test_nx75_to_nx83_the_same_in_a_replay(env: Env, tmp_path: Path, answer: bytes, reason: str) -> None:
    f = saved(tmp_path, answer)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    nc = N.netconf(env.device())
    text = env.fails(RuntimeError, nc.get_config)
    assert text == f"The saved answer {f} cannot be used: {reason}. Save it again with --save-replay."
    assert env.rows[-1] == ("R1", "netconf get-config running", False, text)


GOOD = [  # NX78, NX79, NX85: the answer, and its text
    deep(256),
    b'<rpc-reply message-id="%ID%"><data><a/></data></rpc-reply>',
    b'<x:rpc-reply xmlns:x="urn:example:x" message-id="%ID%"><y:data xmlns:y="urn:example:y"/></x:rpc-reply>',
    b'<?xml version="1.0" encoding="us-ascii"?>' + reply("<data>\xe9</data>"),
    b'<?xml version="1.0" encoding="UTF-16"?>' + reply("<data>\xe9</data>"),
    b'<?xml version="1.0" encoding="made-up-9"?>' + reply("<data>\xe9</data>"),
    b' \r\n\t<?xml version="1.0"?>\n' + reply("<data>\xe9</data>") + b"\n \r\n",
]


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx78_nx79_nx85_what_is_read(env: Env, host: str, caps: list[str]) -> None:
    nc = env.open(env.server(host, caps=caps, answers=list(GOOD)))
    for a in GOOD:
        assert nc.get_config().text == a.replace(b' message-id="%ID%"', b"").decode().strip()


def test_nx78_nx79_nx85_the_same_in_a_replay(env: Env, tmp_path: Path) -> None:
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    for a in GOOD:
        saved(tmp_path, a)
        assert N.netconf(env.device()).get_config().text == a.replace(b' message-id="%ID%"', b"").decode().strip()


def test_nx77_entities(env: Env, host: str, tmp_path: Path) -> None:
    secret = "file-" + secrets.token_hex(8)
    (tmp_path / "local.txt").write_text(secret, encoding="utf-8")
    laughs = '<!DOCTYPE a [<!ENTITY a0 "ha">' + "".join(
        f'<!ENTITY a{i} "{f"&a{i - 1};" * 10}">' for i in range(1, 10)) + "]>"
    local = f'<!DOCTYPE a [<!ENTITY a9 SYSTEM "{(tmp_path / "local.txt").as_uri()}">]>'
    for head in (laughs, local):
        nc = env.open(env.server(host, answers=[head.encode() + reply("<data>&a9;</data>")]))
        tracemalloc.start()
        try:
            assert env.fails(RuntimeError, nc.get_config) == cannot("it holds a DOCTYPE, which NETCONF never uses")
            assert tracemalloc.get_traced_memory()[1] < 20 * MIB
        finally:
            tracemalloc.stop()
        env.closed(nc)
    out = env.capsys.readouterr()
    assert secret not in " ".join([out.out, out.err, *env.seen])


WRONG_IDS = [' message-id="99"', ' message-id="0"', ' message-id="01"', ' message-id=" 1"', "", ' message-id=""',
             ' xmlns:x="urn:example:x" x:message-id="1"']


@pytest.mark.parametrize("wrong", WRONG_IDS, ids=["99", "0", "01", "space", "none", "empty", "prefix"])
def test_nx80_a_wrong_message_id(env: Env, host: str, wrong: str) -> None:
    s = env.server(host, answers=[f"<rpc-reply{wrong}><data/></rpc-reply>".encode()])
    nc = env.open(s)
    t0 = time.monotonic()
    assert env.fails(RuntimeError, nc.get_config) == cannot("it is not the answer to this request")
    assert time.monotonic() - t0 < 3
    env.closed(nc)


def test_nx80_nx164_an_older_id(env: Env, host: str) -> None:
    nc = env.open(env.server(host, answers=["<data/>", b'<rpc-reply message-id="1"><data/></rpc-reply>']))
    nc.get()
    assert env.fails(RuntimeError, nc.get_config) == cannot("it is not the answer to this request")
    env.closed(nc)


BAD_FRAMES = [b"\n#0\n", b"\n#01\n", b"\n#-1\n", b"\n#+5\n", b"\n#abc\n", b"\n#5 \n", b"\n#\n", b"\n#4294967296\n",
              b"\n#12345678901\n", b"\r\n#5\r\n", b"#5\n", b"\n#5\nabcdef\n##\n", b"\n##x", b"\n##\n"]


@pytest.mark.parametrize("bad", BAD_FRAMES)
def test_nx81_a_broken_frame(env: Env, host: str, bad: bytes) -> None:
    """The line stays open and nothing more is sent. The first message after the hello has one tolerance
    (NX159), so each header is tried there and, in the next test, on a later message."""
    s = env.server(host, answers=[lambda c, mid: c.raw(bad)])
    nc = env.open(s, timeout=Duration(60, "s"))
    t0 = time.monotonic()
    assert env.fails(RuntimeError, nc.get_config) == cannot("its frames are damaged")
    assert time.monotonic() - t0 < 1
    env.closed(nc)
    assert s.gone()


@pytest.mark.parametrize("bad", [*BAD_FRAMES, b" \n#5\n", b"\n\n#5\n", b"x"])
def test_nx81_a_broken_frame_later(env: Env, bad: bytes) -> None:
    nc = env.open(env.server(answers=["<data/>", lambda c, mid: c.raw(bad)]), timeout=Duration(60, "s"))
    nc.get()
    t0 = time.monotonic()
    assert env.fails(RuntimeError, nc.get_config) == cannot("its frames are damaged")
    assert time.monotonic() - t0 < 1


def test_nx81_a_bad_header_after_a_good_chunk(env: Env) -> None:
    """Nothing is skipped to find the next header (NF78)."""
    def answer(c: Conn, mid: str) -> None:
        whole = reply("<data/>").replace(b"%ID%", mid.encode())
        c.raw(chunk(whole[:20]) + b"\nx" + chunk(whole[20:]) + END)

    nc = env.open(env.server(answers=[answer]))
    assert env.fails(RuntimeError, nc.get) == cannot("its frames are damaged", ALL)


def pieces(*cuts: int, size: int = 0) -> Callable[[Conn, str], None]:
    """The answer PIECES in chunks cut at these places, or in chunks of `size` bytes."""
    def answer(c: Conn, mid: str) -> None:
        whole = PIECES.replace(b"%ID%", mid.encode())
        at = [0, *cuts, len(whole)] if not size else [*range(0, len(whole), size), len(whole)]
        c.raw(b"".join(chunk(whole[a:b]) for a, b in zip(at, at[1:])) + END)
    return answer


PIECES = b'<rpc-reply message-id="%ID%"><data>\xc3\xa9\xf0\x9f\x98\x80</data></rpc-reply>'
WHOLE = "<rpc-reply><data>\xe9\U0001f600</data></rpc-reply>"


def test_nx82_nx158_chunks_at_every_place(env: Env, host: str) -> None:
    """In chunks of 1 byte, and in two chunks cut at every place, inside a sign of UTF-8 too."""
    n = len(PIECES) - len("%ID%") + 1
    nc = env.open(env.server(host, answers=[pieces(size=1), *(pieces(i) for i in range(1, n))]))
    for _ in range(n):
        assert nc.get().text == WHOLE


def test_nx155_the_end_mark_cut(env: Env, host: str) -> None:
    """At each of its 5 inner places, for the hello and for an answer (NX82 too)."""
    def cut(message: bytes, i: int) -> Callable[..., None]:
        def answer(c: Conn, mid: str = "") -> None:
            c.raw(message.replace(b"%ID%", mid.encode()) + MARK[:i])
            time.sleep(0.08)
            c.raw(MARK[i:])
        return answer

    for i in range(1, 6):
        s = env.server(host, caps=H0, hello=cut(hello_of(H0), i), answers=[cut(PIECES, k) for k in range(1, 6)])
        nc = env.open(s)
        assert nc.capabilities == H0
        for _ in range(5 if i == 1 else 1):
            assert nc.get().text == WHOLE


def test_what_follows_the_end_mark_is_the_next_message(env: Env) -> None:
    """4-56: a device that sends two answers in one piece. The second is not lost, and not taken for the first."""
    def two(c: Conn, mid: str) -> None:
        c.raw(reply("<data>1</data>").replace(b"%ID%", b"1") + MARK + reply("<data>2</data>").replace(b"%ID%", b"2") + MARK)

    nc = env.open(env.server(caps=H0, answers=[two, lambda c, mid: None]))
    assert "<data>1</data>" in nc.get().text and "<data>2</data>" in nc.get().text


ALMOST = '<data a="]]>]] x"><!-- ]]> and ]]>] --><b><![CDATA[c]]></b></data>'
FRAMES = '<data a="]]>]]>">\n##\n and \n#5\n and <!-- ]]>]]> --></data>'


def test_nx156_the_start_of_an_end_mark(env: Env, host: str) -> None:
    """READING: `]]>` cannot stand in the text of an element (XML 1.0, 2.4), so it stands in an attribute, a
    comment and at the end of a CDATA section."""
    nc = env.open(env.server(host, caps=H0, answers=[ALMOST]))
    assert ALMOST in nc.get().text


def test_nx157_marks_inside_a_chunk(env: Env, host: str) -> None:
    nc = env.open(env.server(host, answers=[FRAMES, "<data/>"]))
    assert FRAMES in nc.get().text
    nc.get()


@pytest.mark.parametrize("gap", [b"\n", b" \n", b"\n \r\n\n", b" " * 5000 + b"\n" * 5000])
@pytest.mark.parametrize("when", ["with the hello", "with the answer"])
def test_nx159_white_space_after_the_hello(env: Env, host: str, gap: bytes, when: str) -> None:
    def answer(c: Conn, mid: str) -> None:
        c.raw(gap + chunk(reply("<data/>").replace(b"%ID%", mid.encode())) + END)

    s = env.server(host, answers=["<data/>"], after_hello=gap) if when == "with the hello" else \
        env.server(host, answers=[answer])
    nc = env.open(s)
    assert "<data/>" in nc.get().text
    nc.get()


def test_nx159_white_space_before_a_later_answer(env: Env, host: str) -> None:
    def answer(c: Conn, mid: str) -> None:
        c.raw(b"\n" + chunk(reply("<data/>").replace(b"%ID%", mid.encode())) + END)

    nc = env.open(env.server(host, answers=["<data/>", answer]))
    nc.get()
    assert env.fails(RuntimeError, nc.get_config) == cannot("its frames are damaged")


def test_nx159_white_space_with_no_end(env: Env) -> None:
    """The time limit ends it: NM18, not a size and not a damaged frame."""
    env.mp.setattr(N, "_MAX_REPLY", 20000)

    def endless(c: Conn, mid: str) -> None:
        while True:
            c.raw(b" " * 1000)
            time.sleep(0.01)

    nc = env.open(env.server(answers=[endless]), timeout=Duration(800, "ms"))
    assert "did not finish its answer" in env.fails(TimeoutError, nc.get)


@pytest.mark.parametrize("sent", [b"\n#1048577\n", b"\n#4294967295\n", chunk(b"x" * 1048000) + b"\n#577\n"])
def test_nx160_a_length_over_the_limit(env: Env, host: str, sent: bytes) -> None:
    """Told at the header, while the server sends nothing of the content."""
    env.mp.setattr(N, "_MAX_REPLY", MIB)
    s = env.server(host, answers=[lambda c, mid: c.raw(sent)])
    nc = env.open(s)
    t0 = time.monotonic()
    assert env.fails(RuntimeError, nc.get_config) == LARGE
    assert time.monotonic() - t0 < 4
    env.closed(nc)


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
@pytest.mark.parametrize("extra", [0, 1])
def test_nx161_the_edge_of_the_limit(env: Env, host: str, caps: list[str], extra: int) -> None:
    env.mp.setattr(N, "_MAX_REPLY", MIB)
    empty = b'<rpc-reply message-id="1"><data></data></rpc-reply>'
    body = empty.replace(b"<data>", b"<data>" + b"x" * (MIB + extra - len(empty)))
    assert len(body) == MIB + extra
    nc = env.open(env.server(host, caps=caps, answers=[body]))
    if extra:
        assert env.fails(RuntimeError, nc.get_config) == LARGE
    else:
        assert len(nc.get_config().text) == MIB - len(' message-id="1"')


def test_nx161_a_server_that_never_stops(env: Env, host: str) -> None:
    env.mp.setattr(N, "_MAX_REPLY", 8 * MIB)
    block = b"x" * 32768

    def endless(c: Conn, mid: str) -> None:
        while True:
            c.raw(block)

    s = env.server(host, caps=H0, answers=[endless])
    nc = env.open(s)
    tracemalloc.start()
    try:
        assert "is larger than 8 MiB" in env.fails(RuntimeError, nc.get)
        assert tracemalloc.get_traced_memory()[1] < 16 * MIB
    finally:
        tracemalloc.stop()
    assert s.gone()


def test_nx167_a_server_that_stops_reading(env: Env, host: str) -> None:
    """The window of the server takes the hello of Bogolang and 50 bytes more, and is never opened again."""
    s = env.server(host, reads=False, window=len(OUR_HELLO + MARK) + 50)
    nc = env.open(s, timeout=Duration(600, "ms"))
    t0 = time.monotonic()
    assert "did not finish its answer" in env.fails(TimeoutError, nc.get_config)
    assert time.monotonic() - t0 < 3
    env.closed(nc)
    env.over()


# === close (NX86 to NX89), stops inside this process ======================================================

def test_nx86_close(env: Env, host: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    nc.close()
    assert s.gone()
    nc.close()
    assert s.ops == ["close-session"] and env.rows == [("R1", "netconf", True, "")]
    env.closed(nc)
    env.over()


@pytest.mark.parametrize("caps", [H1, H0], ids=["1.1", "1.0"])
def test_nx87_no_answer_to_the_close(env: Env, host: str, caps: list[str]) -> None:
    env.mp.setattr(N, "_CLOSE_WAIT", 1)
    s = env.server(host, caps=caps, on_close="silent")
    t0 = time.monotonic()
    env.open(s, timeout=Duration(60, "s")).close()
    assert 0.9 < time.monotonic() - t0 < 4
    assert env.rows[1:] == [("R1", "netconf close-session", False,
                             "no answer to close-session in 1 seconds; the connection was closed")]
    assert s.gone()
    env.over()


def _refuse_close(c: Conn, mid: str) -> None:
    c.send(reply(err("no", "t")).replace(b"%ID%", mid.encode()))


def _garble_close(c: Conn, mid: str) -> None:
    c.raw(b"\n#zz\n")


@pytest.mark.parametrize("how", ["hang", _refuse_close, _garble_close], ids=["hang", "error", "garbage"])
def test_nx88_whatever_the_close_brings(env: Env, host: str, how: Any) -> None:
    """A device that closes the line, or answers with an error, has done what was asked. READING: an answer
    that cannot be read gives no error either, since close raises nothing but a stop; its row is not judged."""
    s = env.server(host, on_close=how)
    env.open(s).close()
    if how is not _garble_close:
        assert env.rows == [("R1", "netconf", True, "")]
    assert s.gone()
    env.over()


def test_nx89_an_error_in_the_block(env: Env, host: str) -> None:
    s = env.server(host)
    mine = ZeroDivisionError("mine")
    with pytest.raises(ZeroDivisionError) as e:
        with env.open(s) as nc:
            raise mine
    assert e.value is mine
    assert s.gone() and s.ops == ["close-session"]
    env.closed(nc)


def test_nx91_after_a_stop(env: Env, host: str) -> None:
    s = env.server(host, answers=[lambda c, mid: None])
    nc = env.open(s, timeout=Duration(60, "s"))
    assert stopped(nc.get_config, lambda: s.requests) < 2
    env.closed(nc)
    nc.close()
    assert s.gone() and s.ops == ["get-config"]
    assert env.rows == [("R1", "netconf", True, "")]  # a read cut by a stop leaves no row
    env.over()


@pytest.mark.parametrize("how", [{"tcp": "mute"}, {"tcp": "banner"}, {"auth": "silent"}, {"session": "silent"},
                                 {"subsystem": "silent"}, {"hello": None}], ids=str)
def test_a_stop_in_each_step_of_the_opening(env: Env, host: str, how: dict[str, Any]) -> None:
    need()
    s = env.server(host, **how)
    if "tcp" in how:
        ready: Callable[[], object] = lambda: s.conns
    else:
        ready = s.hello_sent.is_set if "hello" in how else s.waiting.is_set
    assert stopped(lambda: env.open(s), ready) < 2
    assert s.gone() and env.rows == []
    env.over()


def test_a_stop_while_the_close_waits(env: Env, host: str) -> None:
    s = env.server(host, on_close="silent")
    nc = env.open(s)
    assert stopped(nc.close, lambda: s.requests) < 2
    assert s.gone() and s.ops == ["close-session"]
    env.over()


@pytest.mark.parametrize("ends", ["stop", "limit"])
def test_nx168_a_late_connection_is_closed(env: Env, host: str, ends: str) -> None:
    """The fake connect takes no notice of its time limit, as the real one of Windows at a stop."""
    env.mp.setattr(N, "_CONNECT_WAIT", 0.4 if ends == "limit" else 15)
    s = env.server(host)
    late: list[socket.socket] = []

    def slow(address: Any) -> Any:
        time.sleep(1.2)
        x = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
        x.connect(address)
        late.append(x)
        return x

    env.dial = slow
    t0 = time.monotonic()
    if ends == "limit":
        text = env.fails(TimeoutError, lambda: env.open(s))
        assert "did not answer: no connection after" in text
        assert time.monotonic() - t0 < 1.1
    else:
        assert stopped(lambda: env.open(s), lambda: env.dials) < 0.6
    assert until(lambda: late, 5) and until(lambda: late[0].fileno() == -1, 1)
    assert s.gone()


def test_nx170_a_stop_in_the_lines_of_the_script(env: Env, host: str) -> None:
    s = env.server(host, on_close="silent")
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        with env.open(s):
            t0 = time.monotonic()
            raise KeyboardInterrupt
    assert time.monotonic() - t0 < 1
    assert s.gone() and s.requests == []
    env.over()


@pytest.mark.parametrize("where", ["login", "channel", "request"])
def test_nx171_a_stop_through_a_jump_host(env: Env, host: str, where: str) -> None:
    j, dev, call = env.jumped(host, jump={"login": {"auth": "silent"}, "channel": {"forward": "silent"}}.get(where),
                              answers=[lambda c, mid: None])
    if where == "request":
        nc = call()
        assert stopped(nc.get, lambda: dev.requests) < 2
    else:
        assert stopped(call, j.waiting.is_set) < 2
    assert j.gone()
    env.over()


def interrupting(env: Env, at: int) -> list[int]:
    """The at-th wait from now comes back, and the stop lands in the lines just after it."""
    real, count = N._Link._wait, [0]

    def wait(*a: Any, **kw: Any) -> Any:
        got = real(*a, **kw)
        count[0] += 1
        if count[0] == at:
            raise KeyboardInterrupt
        return got

    env.mp.setattr(N._Link, "_wait", wait)
    return count


@pytest.mark.parametrize("at", [1, 2])
def test_nx197_a_stop_between_the_waits(env: Env, host: str, at: int) -> None:
    """After the read (1), and after the parse (2): the reply was not given back yet."""
    s = env.server(host)
    nc = env.open(s)
    interrupting(env, at)
    with pytest.raises(KeyboardInterrupt):
        nc.get_config()
    env.closed(nc)
    assert s.gone() and s.ops == ["get-config"]
    env.over()


def test_nx197_a_stop_between_the_steps_of_the_opening(env: Env) -> None:
    """Section 12: this is done in the opening too. The first wait is left out: there the socket itself is what
    the stop takes away."""
    count = interrupting(env, 0)
    nc = env.open(env.server())
    waits = count[0]
    assert waits >= 6  # the connect, the key exchange, the login, the channel, the subsystem, the hello
    nc.close()
    env.over()
    for at in range(2, waits + 1):
        s = env.server()
        interrupting(env, at)
        with pytest.raises(KeyboardInterrupt):
            env.open(s)
        assert s.gone()
        env.over()


# === secrets (NX94 to NX97, NX182 to NX184, NX192 to NX194) ===============================================

def test_nx94_the_password_repeated(env: Env, host: str) -> None:
    pw = env.passwords["default"]
    w = err(f"warned {pw}", severity="warning")
    s = env.server(host, answers=[err(f"no {pw} here", f"tag-{pw}", f"kind-{pw}", f"/a/{pw}"), w + "<data/>"])
    nc = env.open(s)
    text = env.fails(RuntimeError, nc.get_config)
    assert text == f"R1 refused {CFG}: tag-*** (kind-***), no *** here, at /a/***."
    nc.get_config()
    out = env.capsys.readouterr()
    assert pw not in out.out + out.err and "with a warning: warned ***" in out.err


def test_nx94_the_password_of_the_jump_host(env: Env, host: str) -> None:
    both = "{dev} and {jump}".format(**env.passwords)
    _, _, call = env.jumped(host, answers=[err(both, both, None, both)])
    assert env.fails(RuntimeError, call().get) == f"R2 refused {ALL}: *** and ***, *** and ***, at *** and ***."


def test_nx95_the_password_at_the_cut(env: Env) -> None:
    pw = env.passwords["default"] = secrets.token_urlsafe(20).replace("-", "k").replace("_", "k")[:9]
    s = env.server(answers=[err("." * 195 + pw + "," * 50, "t", None, "/p")])
    text = env.fails(RuntimeError, env.open(s).get)
    assert text == f"R1 refused {ALL}: t, {'.' * 195}***,,..., at /p."


def test_nx96_one_clean_line(env: Env, host: str) -> None:
    """READING: a line break and a tab are white space, so each run of them becomes one space, though both are
    control characters too. The escape sign U+001B cannot stand in XML 1.0: U+009B, its one sign form, can."""
    s = env.server(host, answers=[err("one\r\n\t two\x9b31m three\x7f  four", "t\n t"),
                                  err("z" * 201, "y" * 5000, None, "/p"), err("z" * 200, "t", None, "/p")])
    nc = env.open(s)
    assert env.fails(RuntimeError, nc.get) == f"R1 refused {ALL}: t t, one two31m three four."
    assert env.fails(RuntimeError, nc.get) == f"R1 refused {ALL}: {'y' * 200}..., {'z' * 200}..., at /p."
    assert env.fails(RuntimeError, nc.get) == f"R1 refused {ALL}: t, {'z' * 200}, at /p."


@pytest.fixture
def folder(env: Env, tmp_path: Path) -> Path:
    f = tmp_path / "answers"
    env.mp.setenv("BOGO_SAVE_REPLAY", str(f))
    return f


def files(folder: Path, name: str = "R1") -> list[str]:
    return sorted(p.name for p in (folder / name / "netconf").glob("*"))


def replaying(env: Env, folder: Path) -> Any:
    env.mp.delenv("BOGO_SAVE_REPLAY", raising=False)
    env.mp.setenv("BOGO_REPLAY", str(folder))
    return N.netconf(env.device())


def test_nx97_nx143_save_then_replay(env: Env, folder: Path, host: str) -> None:
    s = env.server(host, answers=["<data><a>\xe9</a></data>", "<data><b/></data>"])
    nc = env.open(s)
    one, two = nc.get_config(), nc.get()
    assert files(folder) == [GET_FILE, CFG_FILE, "hello.txt"]  # NX142, the two empty paths
    assert [p.name for p in folder.iterdir()] == ["R1"]
    place = folder / "R1" / "netconf"
    assert (place / "hello.txt").read_text(encoding="utf-8").splitlines() == H1
    assert (place / CFG_FILE).read_bytes() == one.text.encode() and b"message-id" not in one.text.encode()
    for f in place.iterdir():
        for word in (env.user, env.passwords["default"]):
            assert word not in f.name and word.encode() not in f.read_bytes()
    nr = replaying(env, folder)
    assert nr.capabilities == H1 and (nr.get_config().text, nr.get().text) == (one.text, two.text)


def test_the_names_of_the_files() -> None:
    assert CFG_FILE == f"get_config_all_{hashlib.sha1(b'').hexdigest()[:8]}.xml"
    need()


def test_a_second_answer_writes_over_the_first(env: Env, folder: Path) -> None:
    nc = env.open(env.server(answers=["<data>first, and longer</data>", "<data>2</data>"]))
    nc.get()
    text = nc.get().text
    assert (folder / "R1" / "netconf" / GET_FILE).read_bytes() == text.encode()


def test_nx144_a_saved_error(env: Env, folder: Path, host: str) -> None:
    s = env.server(host, answers=[err(f"no {env.passwords['default']}.", "t", "k", "/p") + err("m", "u")])
    live = env.fails(RuntimeError, env.open(s).get_config)
    assert live == f"R1 refused {CFG}: t (k), no ***, at /p. It gave 1 more error."
    assert env.fails(RuntimeError, replaying(env, folder).get_config) == live


@pytest.mark.parametrize("answer", [lambda c, mid: None, lambda c, mid: c.hang(), "<data><a></data>", "<ok/>",
                                    "<data>" + "x" * MIB + "</data>"], ids=["NM18", "NM21", "NM20", "no data", "NM19"])
def test_nx144_what_is_not_saved(env: Env, folder: Path, answer: Any) -> None:
    env.mp.setattr(N, "_MAX_REPLY", MIB)
    nc = env.open(env.server(answers=[answer]), timeout=Duration(2 if isinstance(answer, str) else 0.5, "s"))
    env.fails(Exception, nc.get_config)
    assert files(folder) == ["hello.txt"]


@pytest.mark.parametrize("how", [{"password": "another"}, {"caps": H1[2:]}, {"hello": b"<a/>"}], ids=str)
def test_nothing_is_saved_of_a_failed_opening(env: Env, folder: Path, how: dict[str, Any]) -> None:
    env.fails(Exception, lambda: env.open(env.server(**how)))
    assert not folder.exists() or list(folder.rglob("*.*")) == []


ESCAPED = ["a&amp;b&lt;c>d\"e'f", "a&amp;b&lt;c&gt;d&quot;e&apos;f", "a&amp;b&lt;c&gt;d\"e'f", "a&amp;b&lt;c>d&quot;e'f",
           "a&amp;b&lt;c>d\"e&apos;f"]


@pytest.mark.parametrize("form", ESCAPED)
def test_nx182_the_escaped_forms(env: Env, folder: Path, form: str) -> None:
    env.passwords["default"] = "a&b<c>d\"e'f"
    s = env.server(answers=[err(f"no {form} here", "t", None, f"/a/{form}", more=f"<error-info>{form}</error-info>")])
    text = env.fails(RuntimeError, env.open(s).get_config)
    assert text == f"R1 refused {CFG}: t, no *** here, at /a/***."
    kept = (folder / "R1" / "netconf" / CFG_FILE).read_text(encoding="utf-8")
    assert kept.count("***") == 3 and not [x for x in [*ESCAPED, env.passwords["default"], "a&amp;b"] if x in kept]
    assert env.fails(RuntimeError, replaying(env, folder).get_config) == text


def test_nx183_an_empty_password(env: Env, folder: Path) -> None:
    env.passwords["default"] = ""
    nc = env.open(env.server(answers=[err("as it is", "t", None, "/p")]))
    assert env.fails(RuntimeError, nc.get) == f"R1 refused {ALL}: t, as it is, at /p."
    assert "***" not in (folder / "R1" / "netconf" / GET_FILE).read_text(encoding="utf-8")


def not_saved(env: Env, folder: Path, what: str = CFG) -> None:
    assert files(folder) == ["hello.txt"]
    assert warned(env)[-1:] == [f"warning: the answer of R1 to {what} was not saved: it repeats a password that could "
                                "not be hidden."]


def test_nx184_the_password_is_the_word_error(env: Env, folder: Path) -> None:
    env.shows_secrets, env.passwords["default"] = True, "error"
    nc = env.open(env.server(answers=[err("bad error here", "t", None, "/p")]))
    assert env.fails(RuntimeError, nc.get_config) == f"R1 refused {CFG}: t, bad *** here, at /p."
    not_saved(env, folder)


@pytest.mark.parametrize("longer", ["dev", "jump"])
def test_nx192_one_password_the_start_of_the_other(env: Env, folder: Path, longer: str) -> None:
    short = "Pw" + secrets.token_hex(4)
    env.passwords.update({"dev": short, "jump": short, longer: short + "Qz7Qz7"})
    both = "{dev} and {jump}".format(**env.passwords)
    _, _, call = env.jumped(answers=[err(both, "t", None, "/p")])
    assert env.fails(RuntimeError, call().get) == f"R2 refused {ALL}: t, *** and ***, at /p."
    kept = (folder / "R2" / "netconf" / GET_FILE).read_text(encoding="utf-8")
    out = env.capsys.readouterr()
    for text in (kept, out.out, out.err, *(r[3] for r in env.rows)):
        assert short not in text and "Qz7" not in text


def test_nx193_a_warning_that_repeats_the_password(env: Env, folder: Path) -> None:
    pw = env.passwords["default"]
    data = f"<data><a>{pw}</a></data>"
    s = env.server(answers=[err(f"old {pw}", severity="warning") + data, data])
    nc = env.open(s)
    warned(env)
    assert nc.get_config().text.count(pw) == 2
    lines = warned(env)
    assert lines[0] == f"warning: R1 answered {CFG} with a warning: old ***" and len(lines) == 2
    assert lines[1] == (f"warning: the answer of R1 to {CFG} was not saved: it repeats a password that could not be "
                        "hidden.")
    assert files(folder) == ["hello.txt"]
    text = nc.get_config().text  # the word in the data only: saved whole
    assert warned(env) == [] and (folder / "R1" / "netconf" / CFG_FILE).read_bytes() == text.encode()
    assert pw in text


@pytest.mark.parametrize("more", ["<error-info>a&#38;b</error-info>", '<error-info x="a&#x26;b"/>',
                                  "<error-info><y>1 a&#38;b 2</y></error-info>"])
def test_nx194_a_numeric_form(env: Env, folder: Path, more: str) -> None:
    env.passwords["default"] = "a&b"
    nc = env.open(env.server(answers=[err("no", "t", more=more)]))
    assert env.fails(RuntimeError, nc.get_config) == f"R1 refused {CFG}: t, no."
    not_saved(env, folder)


# === replay and the run record (NX145 to NX149) ===========================================================

def test_nx145_a_replay_needs_nothing(env: Env, tmp_path: Path) -> None:
    saved(tmp_path, b"<rpc-reply><data/></rpc-reply>")
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    strict(env)  # and there is no file of known keys
    N.netconf

    def none(*a: Any, **kw: Any) -> Any:
        raise AssertionError("a replay does not do this")

    env.mp.setitem(sys.modules, "paramiko", None)
    env.mp.setattr(socket, "socket", none)
    env.mp.setattr(threading.Thread, "start", none)
    env.mp.setattr(hostkeys, "read_file", none)
    jump = env.device("198.51.100.5", "J1", "ios", "no such profile")
    with N.netconf(env.device("2001:db8::1"), via=jump) as nc:
        assert nc.get_config().text == "<rpc-reply><data/></rpc-reply>"
    assert env.events == []
    assert [r[1:3] for r in env.rows] == [("netconf", True), ("netconf get-config running", True)]  # no row of a close
    env.closed(nc)


def test_nx146_no_hello(env: Env, tmp_path: Path) -> None:
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    f = tmp_path / "R1" / "netconf" / "hello.txt"
    text = env.fails(RuntimeError, lambda: N.netconf(env.device()))
    assert text == f"Replay mode has no saved NETCONF hello of R1. The file needed is {f}."
    assert env.rows == [("R1", "netconf", False, text)]


def test_nx146_no_answer(env: Env, tmp_path: Path) -> None:
    f = saved(tmp_path)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    nc = N.netconf(env.device())
    text = env.fails(RuntimeError, nc.get_config)
    assert text == f"Replay mode has no saved answer for {CFG} on R1. The file needed is {f}."
    assert env.fails(RuntimeError, nc.get) == (f"Replay mode has no saved answer for {ALL} on R1. The file needed is "
                                               f"{f.with_name(GET_FILE)}.")
    assert env.rows[1] == ("R1", "netconf get-config running", False, text)
    saved(tmp_path, b"<rpc-reply><data/></rpc-reply>")
    # READING: section 14 names the failures of the wire that close a session. A missing file is not one of them,
    # so this is noted and not judged.


@pytest.mark.parametrize("hello", [b"", b"\n\r\n\n", b"urn:example:other\n"])
def test_nx146_not_a_saved_hello(env: Env, tmp_path: Path, hello: bytes) -> None:
    f = saved(tmp_path).with_name("hello.txt")
    f.write_bytes(hello)
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    text = env.fails(RuntimeError, lambda: N.netconf(env.device()))
    assert text == f"The saved answer {f} cannot be used: it is not a saved hello. Save it again with --save-replay."
    assert env.rows == [("R1", "netconf", False, text)]


def test_a_saved_hello_with_windows_line_ends(env: Env, tmp_path: Path) -> None:
    saved(tmp_path).with_name("hello.txt").write_bytes("\r\n\r\n".join(H1).encode())
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    assert N.netconf(env.device()).capabilities == H1


def test_nx147_line_ends_are_kept(env: Env, folder: Path) -> None:
    body = "<data>\r\n<a>1\r\n2\n3\r4</a>\r\n</data>"
    text = env.open(env.server(answers=[body])).get_config().text
    assert body in text
    assert (folder / "R1" / "netconf" / CFG_FILE).read_bytes() == text.encode()
    assert replaying(env, folder).get_config().text == text


def test_nx149_the_rows(env: Env, folder: Path, host: str) -> None:
    s = env.server(host, answers=["<data/>", "<data/>", err("m", "t")])
    with env.open(s) as nc:
        nc.get_config()
        nc.get()
        env.fails(RuntimeError, nc.get_config)
    live = env.rows
    assert live == [("R1", "netconf", True, ""), ("R1", "netconf get-config running", True, ""),
                    ("R1", "netconf get", True, ""), ("R1", "netconf get-config running", False, f"R1 refused {CFG}: t, m.")]
    env.mp.setattr(device, "_RECORD", [])
    # the last answer to get-config wrote over the first: the same three requests now give two failed rows
    with replaying(env, folder) as nc:
        env.fails(RuntimeError, nc.get_config)
        nc.get()
    assert env.rows == [live[0], live[3], live[2]]


# === the client (NX151 to NX154) and the text (NX139) =====================================================

def test_nx151_our_hello_comes_first(env: Env, host: str) -> None:
    s = env.server(host, reads_first=True)
    with env.open(s) as nc:
        nc.get()
    assert s.conns[0].hello == OUR_HELLO
    assert s.conns[0].raw_in.startswith(OUR_HELLO + MARK + b"\n#")


def test_nx152_white_space_in_the_capabilities(env: Env, host: str) -> None:
    caps = [B10, f"\n  {B11}\r\n", "urn:example:a?module=a\n   &revision=1", "  ", "", B10, f" {B10} ", "urn:example:b"]
    s = env.server(host, caps=caps)
    nc = env.open(s)
    # READING: an empty capability is one that is empty after its white space was taken off, and equal ones are
    # compared after that too
    assert nc.capabilities == [B10, B11, "urn:example:a?module=a &revision=1", "urn:example:b"]
    nc.get()
    assert s.conns[0].chunks == [1]


@pytest.mark.parametrize("caps", [[OLD10], [OLD10, *H1[2:]]])
def test_nx153_the_older_name(env: Env, host: str, caps: list[str]) -> None:
    s = env.server(host, caps=caps, answers=["<data><a>old</a></data>"])
    nc = env.open(s)
    assert nc.capabilities == caps and "<a>old</a>" in nc.get().text
    assert s.conns[0].raw_in.endswith(MARK)


def test_nx153_no_session_id(env: Env, host: str) -> None:
    env.open(env.server(host, hello=hello_of(H1, session=False))).get()


def test_nx154_a_hello_with_prefixes(env: Env, host: str) -> None:
    rows = "".join(f"<nc:capability>{c.replace('&', '&amp;')}</nc:capability>" for c in H1)
    hello = (f'\r\n<?xml version="1.0" encoding="UTF-8"?>\n<!-- hello --><nc:hello xmlns:nc="{BASE}"><nc:capabilities>'
             f"{rows}</nc:capabilities><nc:session-id>7</nc:session-id></nc:hello>\n")
    nc = env.open(env.server(host, hello=hello.encode()))
    assert nc.capabilities == H1
    nc.get()


D = "<data/>"
TEXTS = [  # NX139: the answer, and its text
    (f'<rpc-reply message-id="1" xmlns="u" a="b">{D}</rpc-reply>', f'<rpc-reply xmlns="u" a="b">{D}</rpc-reply>'),
    (f'<rpc-reply xmlns="u" a="b" message-id="1">{D}</rpc-reply>', f'<rpc-reply xmlns="u" a="b">{D}</rpc-reply>'),
    (f'<rpc-reply xmlns="u"  message-id="1"  a="b">{D}</rpc-reply>', f'<rpc-reply xmlns="u"  a="b">{D}</rpc-reply>'),
    (f"<rpc-reply message-id='1' xmlns='u'>{D}</rpc-reply>", f"<rpc-reply xmlns='u'>{D}</rpc-reply>"),
    (f'<rpc-reply xmlns="u"\r\n\t message-id="1"\n a="b" >{D}\n</rpc-reply >',
     f'<rpc-reply xmlns="u"\n a="b" >{D}\n</rpc-reply >'),
    (f'<rpc-reply message-id = "1" a="b">{D}</rpc-reply>', f'<rpc-reply a="b">{D}</rpc-reply>'),
    (f'<!-- <a message-id="9"> --><rpc-reply message-id="1">{D}</rpc-reply>',
     f'<!-- <a message-id="9"> --><rpc-reply>{D}</rpc-reply>'),
    (f'<?xml version="1.0"?>\n<?pi message-id="9" ?>\n<rpc-reply message-id="1">{D}</rpc-reply>',
     f'<?xml version="1.0"?>\n<?pi message-id="9" ?>\n<rpc-reply>{D}</rpc-reply>'),
    (f'<rpc-reply a="1>2" b=\'>\' message-id="1">{D}</rpc-reply>', f'<rpc-reply a="1>2" b=\'>\'>{D}</rpc-reply>'),
    (f'<rpc-reply xmlns:x="u" x:message-id="7" message-id="1">{D}</rpc-reply>',
     f'<rpc-reply xmlns:x="u" x:message-id="7">{D}</rpc-reply>'),
    (f'<rpc-reply a=\' message-id="9"\' message-id="1">{D}</rpc-reply>',
     f'<rpc-reply a=\' message-id="9"\'>{D}</rpc-reply>'),
    ('<rpc-reply message-id="1"><data m="9"><a message-id="9">message-id="1" </a></data></rpc-reply>',
     '<rpc-reply><data m="9"><a message-id="9">message-id="1" </a></data></rpc-reply>'),
    (f'<x:rpc-reply xmlns:x="u" message-id="1">{D}</x:rpc-reply>', f'<x:rpc-reply xmlns:x="u">{D}</x:rpc-reply>'),
]


@pytest.mark.parametrize("answer, want", TEXTS)
def test_nx139_the_text(env: Env, folder: Path, answer: str, want: str) -> None:
    text = env.open(env.server(answers=[f"\n {answer} \r\n".encode()])).get_config().text
    assert text == want
    assert (folder / "R1" / "netconf" / CFG_FILE).read_bytes() == want.encode()
    assert replaying(env, folder).get_config().text == want


# === the module's own text and its waits (NX173, NX174) ===================================================

def test_nx174_no_word_of_a_change() -> None:
    need()
    text = Path(N.__file__).read_text(encoding="utf-8")
    assert re.findall(r"\b(edit-config|copy-config|delete-config|commit|lock|kill-session|load-configuration)\b", text) == []


def test_nx173_the_calls_of_the_module() -> None:
    """Two places that write to the channel; .close( on nothing of paramiko, and on itself in __exit__ only.
    READING: a class that stands round the channel of the jump host, and only hands on the close that paramiko
    itself asks for, is allowed: without one, test_nx53_no_thread_ends_with_a_traceback cannot pass."""
    need()
    tree = ast.parse(Path(N.__file__).read_text(encoding="utf-8"))
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)]
    writes = [c for c in calls if isinstance(c.func, ast.Attribute) and c.func.attr in ("send", "sendall", "sendall_stderr")]
    assert len(writes) == 2, [ast.unparse(c) for c in writes]
    in_exit = {id(c) for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "__exit__"
               for c in ast.walk(f)}
    handed_on = {id(c) for k in ast.walk(tree) if isinstance(k, ast.ClassDef) and k.name != "NetconfSession"
                 for f in k.body if isinstance(f, ast.FunctionDef) and f.name == "close" for c in ast.walk(f)}
    for c in calls:
        assert isinstance(c.func, ast.Attribute)
        if c.func.attr == "close" and id(c) not in handed_on:
            on = ast.unparse(c.func.value)
            assert not re.search(r"trans|chan|jump|client|tunnel", on), on
            assert on != "self" or id(c) in in_exit


@pytest.mark.parametrize("way", ["direct", "jump"])
def test_nx173_every_blocking_call_is_in_a_side_thread(env: Env, way: str) -> None:
    """The same rule, seen in a run: nothing that can block runs in the thread of the caller (NF81), and nothing
    of paramiko is closed by netconf.py (NF80). The parse too (4-53)."""
    me, wrong, closed = threading.current_thread(), [], []

    def watch(owner: Any, name: str) -> None:
        real = getattr(owner, name)

        def call(self: Any, *a: Any, **kw: Any) -> Any:
            if threading.current_thread() is me:
                wrong.append(name)
            return real(self, *a, **kw)
        env.mp.setattr(owner, name, call)

    def closing(owner: Any) -> None:
        real = owner.close

        def close(self: Any) -> Any:
            asks = sys._getframe(1)
            if Path(asks.f_code.co_filename).name == "netconf.py" and asks.f_back is not None \
                    and "paramiko" not in Path(asks.f_back.f_code.co_filename).parts:
                closed.append(owner.__name__)
            return real(self)
        env.mp.setattr(owner, "close", close)

    env.open(env.server()).close()  # paramiko is loaded before it is watched
    for name in ("start_client", "auth_password", "open_session", "open_channel"):
        watch(paramiko.Transport, name)
    for name in ("invoke_subsystem", "send", "sendall", "recv"):
        watch(paramiko.Channel, name)
    real_tunnel = device._tunnel

    def tunnel(*a: Any, **kw: Any) -> Any:
        if threading.current_thread() is me:
            wrong.append("_tunnel")
        return real_tunnel(*a, **kw)

    env.mp.setattr(device, "_tunnel", tunnel)
    parsed: list[bool] = []

    class Parser(_PARSER):  # type: ignore[misc, valid-type]
        def feed(self, data: Any) -> None:
            parsed.append(threading.current_thread() is me)
            super().feed(data)

    env.mp.setattr(ET, "XMLParser", Parser)
    for owner in (paramiko.Transport, paramiko.Channel, paramiko.SSHClient):
        closing(owner)
    if way == "direct":
        nc = env.open(env.server())
    else:
        nc = env.jumped()[2]()
    nc.get()
    nc.close()
    assert wrong == [] and closed == []
    assert all(d.thread is not me for d in env.dials)
    assert parsed and not any(parsed)
    if way == "jump":
        assert all(t is me for t in env.reads)  # NF65


def test_the_text_is_given_in_pieces(env: Env) -> None:
    """4-62 point 3: pieces of 65 536 signs, as text (NF86)."""
    sizes: list[tuple[type, int]] = []

    class Parser(_PARSER):  # type: ignore[misc, valid-type]
        def feed(self, data: Any) -> None:
            sizes.append((type(data), len(data)))
            super().feed(data)

    nc = env.open(env.server(answers=["<data>" + "\xe9" * 200000 + "</data>"]))
    env.mp.setattr(ET, "XMLParser", Parser)
    n = len(nc.get().text) + len(' message-id="1"')
    assert [k for k in sizes if k != (str, 65536)] == [(str, n % 65536)] and sum(k[1] for k in sizes) == n


# === the opening, once more (NX175 to NX181) ==============================================================

def test_nx175_closed_when_the_password_comes(env: Env, host: str) -> None:
    s = env.server(host, auth="hang")
    text = env.not_opened(ConnectionError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) opened no SSH session, after {{T}} seconds (it closed the connection during "
               "the login).")


def test_nx176_one_more_step(env: Env, host: str) -> None:
    s = env.server(host, auth="more")
    text = env.not_opened(PermissionError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) refused the login, after {{T}} seconds. Check the login stored for it.")
    assert s.gone()


def test_nx176_keyboard_interactive_only(env: Env, host: str) -> None:
    s = env.server(host, auth="keyboard")
    env.open(s).close()
    assert s.logins == [("keyboard", True)]


def test_nx177_no_free_session(env: Env, host: str) -> None:
    s = env.server(host, session="refuse")
    text = env.not_opened(ConnectionError, lambda: env.open(s))
    said(text, f"R1 ({host}, port {s.port}) took the login but opened no session for NETCONF, after {{T}} seconds "
               "(Resource shortage). It may have no free session.")
    assert s.gone()


def test_nx179_the_order_of_the_reads(env: Env, host: str) -> None:
    strict(env)
    j, dev, call = env.jumped(host)
    known_hosts(key_line(named(host, j.port), EC), key_line(named("192.0.2.11", 830), EC))
    real = hostkeys.read_file

    def read() -> Any:
        env.events.append("known keys")
        return real()

    env.mp.setattr(hostkeys, "read_file", read)
    call().close()
    assert env.events == ["known keys", "login dev", "login jump", "dial"]
    assert all(t is threading.current_thread() for t in env.reads)


def test_no_login_is_stored(env: Env) -> None:
    """4-30, 4: the error of today, and no row and no connection."""
    kr = sys.modules["keyring"]
    env.mp.setattr(kr, "get_password", lambda service, name: None)
    env.mp.setattr(sys, "stdin", None)
    text = env.fails(RuntimeError, lambda: N.netconf(env.device()))
    assert text.startswith("No login is stored for profile 'default'") and env.rows == [] and env.dials == []


@pytest.mark.parametrize("how", ["line", "channel", "end of data"])
def test_nx180_closed_while_idle(env: Env, host: str, how: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    nc.get()
    c = s.conns[0]
    {"line": c.hang, "channel": c.chan.close, "end of data": c.chan.shutdown_write}[how]()
    time.sleep(0.5)
    before = c.raw_in
    text = env.fails(ConnectionError, nc.get_config)
    assert text == f"R1 closed the NETCONF session. {CFG} was not sent. Open a new one with netconf(d)."
    assert env.rows[2:] == [("R1", "netconf get-config running", False, text)]
    env.closed(nc)
    assert s.gone() and c.raw_in == before and s.ops == ["get"]
    env.over()


def test_nx181_the_limit_of_the_whole_opening(env: Env, host: str) -> None:
    env.mp.setattr(N, "_OPENING_WAIT", 1.3)
    s = env.server(host, slow={"login": 0.5, "session": 0.5, "subsystem": 0.5, "hello": 0.5})
    t0 = time.monotonic()
    text = env.not_opened(TimeoutError, lambda: env.open(s))
    assert time.monotonic() - t0 < 1.9
    head = re.escape(f"R1 ({host}, port {s.port}) ")
    assert re.fullmatch(head + r"(did not answer (the login|the request for a session|the request for NETCONF)|took the "
                        r"login but sent no whole NETCONF hello), after 1\.\d seconds\. Nothing was read\.", text)
    assert s.gone()


def test_nx181_the_limit_passes_inside_the_tunnel(env: Env, host: str) -> None:
    env.mp.setattr(N, "_OPENING_WAIT", 1)
    j, _, call = env.jumped(host, jump={"slow": {"login": 0.6, "forward": 1.0}})
    text = env.not_opened(TimeoutError, call, "R2")
    said(text, "J1 did not open the way to R2 (192.0.2.11, port 830), after {T} seconds. Nothing was read.")
    assert j.gone()


# === added after the second review (NX195 to NX199) =======================================================

FAULT: dict[str, Any] = {}  # the functions of a channel that fail now, and how


@pytest.fixture(autouse=True)
def faults_in_place(monkeypatch: pytest.MonkeyPatch) -> None:
    """In place before a session opens: a client may take the functions of its channel once, at the opening."""
    for name in ("recv", "send", "sendall"):
        real = getattr(paramiko.Channel, name)

        def call(self: Any, *a: Any, _real: Any = real, _name: str = name, **kw: Any) -> Any:
            if _name not in FAULT or self.transport.server_mode:
                return _real(self, *a, **kw)
            if isinstance(FAULT[_name], BaseException):
                raise FAULT[_name]
            return FAULT[_name]
        monkeypatch.setattr(paramiko.Channel, name, call)


def client_fault(env: Env, names: tuple[str, ...], fault: Any) -> None:
    """Bogolang's side of a channel raises this, or gives it, from now on. The servers of this file are not touched."""
    for name in names:
        env.mp.setitem(FAULT, name, fault)


def no_memory(env: Env) -> None:
    class Parser(_PARSER):  # type: ignore[misc, valid-type]
        def feed(self, data: Any) -> None:
            raise MemoryError

    env.mp.setattr(ET, "XMLParser", Parser)


@pytest.mark.parametrize("where", ["parse", "read"])
def test_nx195_no_memory(env: Env, host: str, where: str) -> None:
    s = env.server(host)
    nc = env.open(s)
    if where == "parse":
        no_memory(env)
    else:
        client_fault(env, ("recv",), MemoryError())
    text = env.fails(RuntimeError, nc.get_config)
    assert text == (f"R1: this computer has not enough memory for the answer to {CFG}. The session is closed. Ask for a "
                    "smaller part.")
    assert env.rows[1:] == [("R1", "netconf get-config running", False, text)]
    env.closed(nc)
    assert s.gone()


def test_nx195_no_memory_in_a_replay(env: Env, tmp_path: Path) -> None:
    saved(tmp_path, b"<rpc-reply><data/></rpc-reply>")
    env.mp.setenv("BOGO_REPLAY", str(tmp_path))
    nc = N.netconf(env.device())
    no_memory(env)
    assert env.fails(RuntimeError, nc.get_config) == (
        f"R1: this computer has not enough memory for the answer to {CFG}. Ask for a smaller part.")


NOT_IT = "it is not the answer to this request"
ORDER = [
    (b"<foo/>", "it is not an rpc-reply"),
    (f'<rpc-reply message-id="0">{err("m", "t")}</rpc-reply>'.encode(), NOT_IT),
    (f'<rpc-reply>{err("m", "t")}</rpc-reply>'.encode(), NOT_IT + "; it says t, m"),
    (f'<rpc-reply>{err("no PASSWORD", "t")}</rpc-reply>'.encode(), NOT_IT + "; it says t, no ***"),
    (b"<rpc-reply><data/><data/></rpc-reply>", NOT_IT),
    (b"<!DOCTYPE foo><foo>\n</foo>", "it holds a DOCTYPE, which NETCONF never uses"),
    (b"<!DOCTYPE foo><foo>\xff</foo>", "it is not UTF-8 text"),
    (f'<rpc-reply message-id="%ID%"><data/><data/>{err("m", "t")}</rpc-reply>'.encode(), ""),
]


@pytest.mark.parametrize("answer, reason", ORDER)
def test_nx196_the_order_of_the_reasons(env: Env, answer: bytes, reason: str) -> None:
    s = env.server(answers=[answer.replace(b"PASSWORD", env.passwords["default"].encode())])
    nc = env.open(s)
    want = cannot(reason) if reason else f"R1 refused {CFG}: t, m."
    assert env.fails(RuntimeError, nc.get_config) == want


FAULTS = [EOFError(), OSError("Socket is closed"), paramiko.SSHException("lost"), b""]


@pytest.mark.parametrize("fault", FAULTS, ids=["EOFError", "OSError", "SSHException", "empty"])
@pytest.mark.parametrize("names", [("recv",), ("send", "sendall")], ids=["read", "write"])
def test_nx198_a_line_that_breaks(env: Env, names: tuple[str, ...], fault: Any) -> None:
    if fault == b"" and "send" in names:
        pytest.skip("a write gives no empty read")
    s = env.server()
    nc = env.open(s)
    with env.mp.context() as mp:
        env.mp, old = mp, env.mp
        client_fault(env, names, fault)
        text = env.fails(ConnectionError, nc.get_config)
        env.mp = old
    assert text == f"R1 closed the NETCONF session before it finished its answer to {CFG}."
    assert env.rows[1:] == [("R1", "netconf get-config running", False, text)]
    env.closed(nc)
    assert s.gone()


@pytest.mark.parametrize("fault", FAULTS, ids=["EOFError", "OSError", "SSHException", "empty"])
@pytest.mark.parametrize("names", [("recv",), ("send", "sendall")], ids=["read", "write"])
def test_nx198_a_line_that_breaks_before_the_hello(env: Env, names: tuple[str, ...], fault: Any) -> None:
    if fault == b"" and "send" in names:
        pytest.skip("a write gives no empty read")
    s = env.server()
    N.netconf
    client_fault(env, names, fault)
    text = env.not_opened(ConnectionError, lambda: env.open(s))
    said(text, f"R1 (127.0.0.1, port {s.port}) took the login and closed the session before its NETCONF hello, after "
               f"{{T}} seconds. NETCONF may be off ({ON['junos']}).")
    assert s.gone()


def test_closed_is_told_before_the_line_is_looked_at(env: Env) -> None:
    """4-50, the part of NX199 that needs no path: NM22 comes before NM45."""
    s = env.server()
    nc = env.open(s)
    nc.close()
    s.close()
    env.closed(nc)
