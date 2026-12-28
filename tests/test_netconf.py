"""NETCONF, read-only: the session (DESIGN.md 91.21, step 4c). Every session goes to a small server made
in this file with paramiko's server side, on 127.0.0.1 and ::1 only. Its keys and its passwords are made up
at run time. The home and the store of logins are false. NX numbers are the cases of section 17."""
from __future__ import annotations

import _thread
import ast
import inspect
import json
import re
import secrets
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import traceback
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT, code, make_build, where

paramiko = pytest.importorskip("paramiko")

from bogolang import device, hostkeys, netconf as nc  # noqa: E402
from bogolang.device import Device, HostKeyError, ssh  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.netconf import NetconfSession, XmlReply, netconf  # noqa: E402
from bogolang.units import Duration  # noqa: E402

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
PW, JPW = "pw-" + secrets.token_hex(8), "jump-" + secrets.token_hex(8)
RSA, RSA2, EC, EC2 = (paramiko.RSAKey.generate(2048), paramiko.RSAKey.generate(2048), paramiko.ECDSAKey.generate(),
                      paramiko.ECDSAKey.generate())
B10, B11 = "urn:ietf:params:netconf:base:1.0", "urn:ietf:params:netconf:base:1.1"
NS = "urn:ietf:params:xml:ns:netconf:base:1.0"
H1 = [B10, B11, "urn:ietf:params:xml:ns:yang:ietf-interfaces?module=ietf-interfaces&revision=2018-02-20",
      "urn:ietf:params:xml:ns:yang:ietf-ip?module=ietf-ip&revision=2018-02-22"]
D1 = ('<interfaces xmlns="urn:ietf:params:xml:ns:yang:ietf-interfaces"><interface><name>ge-0/0/0</name><description>'
      "to core</description></interface></interfaces>")
DEV = "192.0.2.11"  # a device behind the jump host: never contacted, a range kept for documents
GET, CFG = "get of the whole state and configuration", "get-config of the whole configuration"
ON = "on Junos: set system services netconf ssh"


def _has_v6() -> bool:
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


BOTH = ["127.0.0.1", pytest.param("::1", marks=pytest.mark.skipif(not _has_v6(), reason="no ::1 on this machine"))]
both = pytest.mark.parametrize("host", BOTH)
framings = pytest.mark.parametrize("caps", [[B10], [B10, B11]], ids=["marks", "chunks"])


# --- the guards --------------------------------------------------------------------------------

LOGINS: dict[str, str] = {}


@pytest.fixture(autouse=True)
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A throwaway home, a false store of logins (the names read are given back), loopback only."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for k in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY", "BOGO_STRICT_HOST_KEYS"):
        monkeypatch.delenv(k, raising=False)
    connect = socket.socket.connect

    def only_here(self: socket.socket, addr: Any) -> None:
        if addr[0] not in ("127.0.0.1", "::1"):
            raise AssertionError(f"a test tried to connect to {addr[0]}. Tests contact this machine only.")
        return connect(self, addr)

    monkeypatch.setattr(socket.socket, "connect", only_here)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    LOGINS.clear()
    LOGINS.update(default=PW, jump=JPW)
    reads: list[str] = []
    kr, errors = types.ModuleType("keyring"), types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))

    def get_password(service: str, name: str) -> str:
        reads.append(name)
        return json.dumps({"user": "tester", "password": LOGINS[name], "enable": ""})

    setattr(kr, "get_password", get_password)
    setattr(kr, "errors", errors)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    return reads


def known_hosts(*lines: str) -> None:
    (Path.home() / ".ssh" / "known_hosts").write_text("".join(x + "\n" for x in lines), encoding="ascii")


def line(name: str, key: Any) -> str:
    return f"{name} {key.get_name()} {key.get_base64()}"


# --- the test server ---------------------------------------------------------------------------

def hello(caps: list[str]) -> str:
    return (f'<hello xmlns="{NS}"><capabilities>' + "".join(f"<capability>{c.replace('&', '&amp;')}</capability>"
                                                            for c in caps)
            + "</capabilities><session-id>7</session-id></hello>")


def answer(inner: str, mid: str = "") -> str:
    return f'<rpc-reply xmlns="{NS}"' + (f' message-id="{mid}"' if mid else "") + f">{inner}</rpc-reply>"


def chunk(text: str | bytes, size: int = 0) -> bytes:
    b = text.encode() if isinstance(text, str) else text
    size = size or max(1, len(b))
    return b"".join(b"\n#%d\n%s" % (len(b[i:i + size]), b[i:i + size]) for i in range(0, len(b), size)) + b"\n##\n"


class JumpEnd:
    """As _JumpEnd of tests/test_host_keys.py: the client may leave the jump host first."""

    def __init__(self, chan: Any) -> None:
        self._chan = chan

    def __getattr__(self, name: str) -> Any:
        return getattr(self._chan, name)

    def close(self) -> None:
        try:
            self._chan.close()
        except EOFError:
            pass


class Server:
    """One NETCONF server. It writes down every connection, login, channel target and request.
    hold: the step it never answers (nobanner, kex, login, channel, subsystem, hello). reply: gives the bytes
    to send for a request (its text and its id), None for nothing. after: what it does with the channel after its
    answer to close-session, in place of closing the line at once."""

    def __init__(self, host: str, *keys: Any, caps: list[str] = H1, hold: str = "", say: bytes | None = None,
                 reply: Callable[[str, str], bytes | None] | None = None, password: str = PW, shut: str = "",
                 behind: Server | None = None, code: int = 0, listen: bool = True, interactive: str = "",
                 after: Callable[[Any, Any], None] | None = None) -> None:
        self.keys, self.hold, self.shut, self.code, self.behind = keys or (EC,), hold, shut, code, behind
        self.hello = hello(caps).encode() + b"]]>]]>" if say is None else say
        self.reply, self.password, self.interactive, self.after = reply, password, interactive, after
        self.chunks = B11 in caps
        self.connections, self.logins = 0, []  # type: tuple[int, list[str]]
        self.targets: list[tuple[str, int]] = []
        self.got: list[str] = []  # every message, the hello of the client first
        self.transports: list[Any] = []
        self.sockets: list[Any] = []
        self.reached, self.free, self.left = threading.Event(), threading.Event(), threading.Event()
        self.host, self.port = host, 0
        if listen:
            self.sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
            self.sock.bind((host, 0))
            self.sock.listen(8)
            self.port = self.sock.getsockname()[1]
            threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def _held(self, step: str) -> None:
        if self.hold == step:
            self.reached.set()
            self.free.wait(60)

    def serve(self, conn: Any) -> None:
        self.sockets.append(conn)
        if self.shut == "connect":
            conn.close()
            return
        if self.hold in ("nobanner", "kex"):
            if self.hold == "kex":
                conn.sendall(b"SSH-2.0-test\r\n")
            self.reached.set()
            try:
                while conn.recv(4096):
                    pass
            except OSError:
                pass
            self.left.set()
            conn.close()
            return
        t = paramiko.Transport(conn)
        self.transports.append(t)
        for k in self.keys:
            t.add_server_key(k)
        try:
            t.start_server(server=_Face(self, t))
        except Exception:
            return
        while t.is_active():
            chan = t.accept(0.05)
            if chan is not None and self.behind is not None:
                threading.Thread(target=self.behind.serve, args=(JumpEnd(chan),), daemon=True).start()
        self.left.set()

    def talk(self, ch: Any, t: Any) -> None:
        """The NETCONF side of one session."""
        try:
            if self.shut == "subsystem":
                t.close()
                return
            buf = b""

            def message(chunks: bool) -> str:
                nonlocal buf
                while not (m := re.match(rb"\n#(\d+)\n", buf) if chunks else None) and (chunks or b"]]>]]>" not in buf):
                    d = ch.recv(65536)
                    if not d:
                        raise EOFError
                    buf += d
                if m:
                    end = m.end() + int(m[1])
                    while len(buf) < end + 4:
                        buf += ch.recv(65536) or b"\0"
                    text, buf = buf[m.end():end], buf[end + 4:]
                else:
                    text, _, buf = buf.partition(b"]]>]]>")
                return text.decode()

            self.got.append(message(False))
            self._held("hello")
            ch.sendall(self.hello)
            while True:
                text = message(self.chunks)
                self.got.append(text)
                found = re.search(r'message-id="([^"]*)"', text)
                mid = found[1] if found else ""
                if self.reply is not None:
                    out = self.reply(text, mid)
                elif "close-session" in text:
                    out = self.frame(answer("<ok/>", mid))
                else:
                    out = self.frame(answer(f"<data>{D1}</data>", mid))
                self.reached.set()
                for i in range(0, len(out or b""), 1 << 20):  # sendall copies what is left at each packet
                    ch.sendall(out[i:i + (1 << 20)])
                if self.after is not None and "close-session" in text:
                    self.after(ch, t)
                    return
                if self.shut == "answer" or "close-session" in text and out is not None:
                    t.close()
                    return
        except (EOFError, OSError, paramiko.SSHException):
            pass

    def frame(self, text: str | bytes) -> bytes:
        return chunk(text) if self.chunks else (text.encode() if isinstance(text, str) else text) + b"]]>]]>"

    def ops(self) -> list[str]:
        """The operation of each request received."""
        return [re.findall(r"<nc:([\w-]+)", x)[1] for x in self.got[1:]]

    def seen_end(self, seconds: float = 2.0) -> bool:
        self.free.set()
        return self.left.wait(seconds)

    def stop(self) -> None:
        self.free.set()
        if hasattr(self, "sock"):
            try:  # on Linux a close alone does not wake the accept(), which holds a descriptor and a thread
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # Windows: a listening socket has no such end, and the close wakes the accept()
            self.sock.close()
        for t in self.transports:
            t.close()
        for s in self.sockets:
            s.close()


class _Face(paramiko.ServerInterface):  # type: ignore[misc]
    def __init__(self, s: Server, t: Any) -> None:
        self.s, self.t = s, t

    def get_allowed_auths(self, username: str) -> str:
        return "keyboard-interactive" if self.s.interactive else "password"

    def check_auth_publickey(self, username: str, key: Any) -> int:
        self.s.logins.append("publickey")
        return int(paramiko.AUTH_FAILED)

    def check_auth_password(self, username: str, password: str) -> int:
        self.s.logins.append("password")
        self.s._held("login")
        if self.s.shut == "login":
            self.t.close()
        if self.s.interactive:
            return int(paramiko.AUTH_FAILED)
        if self.s.shut == "more":
            return int(paramiko.AUTH_PARTIALLY_SUCCESSFUL)
        return int(paramiko.AUTH_SUCCESSFUL if password == self.s.password else paramiko.AUTH_FAILED)

    def check_auth_interactive(self, username: str, submethods: str) -> Any:
        return paramiko.InteractiveQuery("", "", ("Password: ", False))

    def check_auth_interactive_response(self, responses: Any) -> int:
        return int(paramiko.AUTH_SUCCESSFUL if list(responses) == [self.s.password] else paramiko.AUTH_FAILED)

    def check_channel_request(self, kind: str, chanid: int) -> int:
        self.s._held("channel")
        return self.s.code or int(paramiko.OPEN_SUCCEEDED)

    def check_channel_direct_tcpip_request(self, chanid: int, origin: Any, destination: Any) -> int:
        self.s.targets.append(destination)
        self.s._held("way")
        return self.s.code or int(paramiko.OPEN_SUCCEEDED)

    def check_channel_subsystem_request(self, channel: Any, name: str) -> bool:
        self.s._held("subsystem")
        if self.s.shut == "refused":
            return False
        if self.s.shut == "before":
            self.t.close()
            return False
        threading.Thread(target=self.s.talk, args=(channel, self.t), daemon=True).start()
        return name == "netconf"


@pytest.fixture
def serve() -> Iterator[Callable[..., Server]]:
    made: list[Server] = []

    def make(host: str = "127.0.0.1", *keys: Any, **kw: Any) -> Server:
        made.append(Server(host, *keys, **kw))
        return made[-1]

    yield make
    for s in made:
        s.stop()


def to(s: Server, platform: str = "junos") -> Device:
    return Device(name="R1", ip=IP(s.host), platform=platform)


def opened(s: Server, **kw: Any) -> NetconfSession:
    return netconf(to(s), port=s.port, **kw)


def says(s: Server, inner: Callable[[str], str] | str, **kw: Any) -> None:
    """Every read is answered with this inside of the rpc-reply. A close is answered with <ok/>."""
    def reply(text: str, mid: str) -> bytes:
        body = "<ok/>" if "close-session" in text else inner if isinstance(inner, str) else inner(text)
        return s.frame(answer(body, mid))
    s.reply = reply


def client_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name == "bogo-netconf"
            or isinstance(t, paramiko.Transport) and not t.server_mode]


def ended(seconds: float = 1.0) -> bool:
    end = time.monotonic() + seconds
    while client_threads() and time.monotonic() < end:
        time.sleep(0.02)
    return not client_threads()


def rows() -> list[tuple[str, bool, str]]:
    return [(e.command, e.ok, e.error) for e in device.record()]


def plain(text: str) -> str:
    """A sentence with its measured time taken out."""
    return re.sub(r"after \d+\.\d seconds", "after T seconds", text)


def fails(kind: type[BaseException], call: Callable[[], object]) -> str:
    with pytest.raises(kind) as e:
        call()
    assert type(e.value) is kind and e.value.__suppress_context__ and e.value.__cause__ is None
    assert PW not in "".join(traceback.format_exception(e.value))
    return plain(str(e.value))


def refused_opening(kind: type[BaseException], call: Callable[[], object]) -> str:
    """NX32: the sentence, one failed row with it, and nothing of the session is left."""
    text = fails(kind, call)
    assert [(c, ok, plain(e)) for c, ok, e in rows()] == [("netconf", False, text)]
    assert ended()
    return text


def w(s: Server, more: str = "") -> str:
    return f"R1 ({s.host}, port {s.port}{more})"


# --- the surface -------------------------------------------------------------------------------

def test_NX4_NX5_NX64_the_surface(serve: Any) -> None:
    from bogolang import prelude

    assert nc.__all__ == ["NetconfSession", "XmlReply", "netconf"] and set(nc.__all__) <= set(prelude.__all__)
    p = inspect.signature(netconf).parameters
    assert list(p) == ["d", "via", "port", "timeout"]
    assert (p["via"].default, p["port"].default, p["timeout"].default) == (None, 830, Duration(60, "s"))
    five = {"device", "capabilities", "get_config", "get", "close"}
    assert {n for n in vars(NetconfSession) if not n.startswith("_")} == five - {"device"}
    with opened(serve()) as s:
        assert {n for n in dir(s) if not n.startswith("_")} == five
        assert repr(s) == f"NetconfSession(device='R1', port={s._port})"
        r = s.get_config()
        assert repr(r) == f"XmlReply({CFG}, R1, {len(r.text)} characters)"
        with pytest.raises(TypeError):
            s.get_config(source="candidate")  # type: ignore[call-arg]
    assert nc.READ == {"get", "get-config", "close-session"} and type(nc.READ) is frozenset
    assert not issubclass(NetconfSession, device.Session)


def test_NX6_the_check_takes_a_change(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                r1: Device = Device(name="R1", ip=192.0.2.1, platform="iosxe")
                with netconf(r1, timeout=2min) as nc:
                    print(nc.get_config().text, nc.get().text)
                    change on nc:
                        apply:
                            interface Loopback7
                        rollback:
                            no interface Loopback7
                        verify:
                            True
        """)})
    assert b.ok and where(b) == set(), b.diags  # since step 5c (DESIGN.md 91.23)


def test_NX8_a_function_named_netconf_keeps_its_meaning(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027
        class Main:
            @staticmethod
            def netconf(n: int) -> int:
                return n + 1
            @staticmethod
            def main(args: list[str]) -> None:
                XmlReply: int = Main.netconf(1)
                print(XmlReply)
        """)})
    assert b.ok, b.diags


def test_NX7_NX173_NX174_the_text_of_the_module() -> None:
    r = subprocess.run([sys.executable, "-c", "import sys, bogolang.netconf; print('paramiko' in sys.modules)"],
                       capture_output=True, text=True, cwd=PROJECT)
    assert r.stdout.strip() == "False", r.stderr
    for f in [*(PROJECT / "bogolang").glob("*.py"), PROJECT / "pyproject.toml", PROJECT / "tools" / "versions.txt"]:
        text = f.read_text(encoding="utf-8")
        assert "ncclient" not in text and not re.search(r"^\s*(import|from) lxml", text, re.MULTILINE), f
    text = Path(nc.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\b(edit-config|copy-config|delete-config|commit|lock|kill-session|load-configuration)\b", text)
    calls: list[tuple[str, str, bool]] = []  # the method, what it is called on, inside a function given to _wait

    def walk(node: ast.AST, waited: bool, names: set[str]) -> None:
        if isinstance(node, ast.FunctionDef):
            names = {a.id for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                     and c.func.attr == "_wait" for a in c.args if isinstance(a, ast.Name)} | names
            waited = waited or node.name in names
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.append((node.func.attr, ast.unparse(node.func.value), waited))
            if node.func.attr == "_wait":
                waited = True
        for child in ast.iter_child_nodes(node):
            walk(child, waited, names)

    walk(ast.parse(text), False, set())
    blocking = {"create_connection", "_tunnel", "start_client", "auth_password", "open_session", "invoke_subsystem",
                "sendall", "send", "recv"}
    assert {m for m, _, _ in calls} & blocking == blocking - {"send", "recv"}
    assert [c for c in calls if c[0] in blocking and not c[2]] == []
    assert len([c for c in calls if c[0] == "sendall"]) == 2
    assert sorted(on for m, on, _ in calls if m == "close") == ["self", "sock"]


# --- the arguments -----------------------------------------------------------------------------

def test_NX11_to_NX15_the_arguments(store: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def d(platform: str = "junos", ip: str = "192.0.2.1") -> Device:
        return Device(name="R1", ip=IP(ip), platform=platform)

    monkeypatch.setenv("BOGO_STRICT_HOST_KEYS", "1")  # NM4 comes before any key is looked up
    for replay in ("", "nowhere"):
        if replay:
            monkeypatch.setenv("BOGO_REPLAY", replay)
        for p in ("ios", "nxos", "asa", "aireos", "netmiko:arista_eos"):
            assert fails_plain(lambda: netconf(d(p), port=0)) == (
                f"NETCONF in Bogolang is for the platforms junos and iosxe. R1 has platform '{p}'. NX-OS and ASA are "
                "not in this version, and an IOS-XE device needs platform iosxe.")
        for port in (0, 65536, -1, True, "830"):
            assert fails_plain(lambda: netconf(d(), port=port, timeout=0)) == (  # type: ignore[arg-type]
                f"netconf: port is a number from 1 to 65535, not {port!r}.")
        zone = d(ip="fe80::1%eth0")
        for t, shown in ((Duration(0, "s"), "0s"), (Duration(-5, "s"), "-5s"), (60, "60"),
                         (Duration(25, "h"), str(Duration(25, "h")))):
            assert fails_plain(lambda: netconf(zone, timeout=t)) == (  # type: ignore[arg-type]
                f"netconf: timeout is a time longer than zero and at most 24h, such as 60s, not {shown}.")
        for port in (1, 65535):
            assert fails_plain(lambda: netconf(zone, port=port, timeout=Duration(24, "h"))) == (
                "netconf: the address fe80::1%eth0 of R1 holds a zone. NETCONF to a link-local address is not "
                "supported in this version. Give its global address.")
    assert rows() == [] and store == []


def fails_plain(call: Callable[[], object]) -> str:
    with pytest.raises(ValueError) as e:
        call()
    return str(e.value)


# --- the opening -------------------------------------------------------------------------------

@both
@pytest.mark.parametrize("caps", [H1, [B10, H1[2]], [NS], [f"\n {B11}\n ", B10, "a\n  b", "", B10]])
def test_NX16_NX17_NX18_NX54_NX151_to_NX153_both_framings(host: str, caps: list[str], serve: Any) -> None:
    s = serve(host, caps=caps)
    s.chunks = any(B11 in c for c in caps)
    with opened(s) as n:
        want = [B11, B10, "a b"] if "" in caps else caps
        assert n.capabilities == want
        n.capabilities.clear()
        assert D1 in n.get_config().text and D1 in n.get().text
    assert n.capabilities == want
    assert s.got[0] == (
        f'<?xml version="1.0" encoding="UTF-8"?><hello xmlns="{NS}"><capabilities><capability>{B10}</capability>'
        f"<capability>{B11}</capability></capabilities></hello>")
    head = f'<nc:rpc xmlns:nc="{NS}" message-id='
    assert s.got[1:] == [
        head + '"1"><nc:get-config><nc:source><nc:running/></nc:source></nc:get-config></nc:rpc>',
        head + '"2"><nc:get/></nc:rpc>', head + '"3"><nc:close-session/></nc:rpc>']
    assert s.seen_end() and ended() and s.logins == ["password"] and s.connections == 1
    assert rows() == [("netconf", True, ""), ("netconf get-config running", True, ""), ("netconf get", True, "")]


@pytest.mark.parametrize("platform, on", [("junos", ON), ("iosxe", "on IOS-XE: netconf-yang")])
@both
def test_NX20_a_closed_port(host: str, platform: str, on: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as x:
        x.bind((host, 0))
        port = x.getsockname()[1]
    asked: list[Any] = []
    real = socket.create_connection
    monkeypatch.setattr(socket, "create_connection", lambda *a: asked.append(a) or real(*a))
    text = refused_opening(ConnectionError, lambda: netconf(Device(name="R1", ip=IP(host), platform=platform), port=port))
    assert text == (f"R1 ({host}, port {port}) refused the connection, after T seconds. NETCONF may be off ({on}), or on "
                    "another port: give it with port=.")
    assert asked == [((host, port), 15)]


def test_NX21_NX22_no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def gives(e: Exception) -> None:
        def create(address: Any, timeout: float) -> Any:
            assert (address, timeout) == (("192.0.2.1", 830), 15)
            raise e
        monkeypatch.setattr(socket, "create_connection", create)

    d = Device(name="R1", ip=IP("192.0.2.1"), platform="junos")
    late = ("R1 (192.0.2.1, port 830) did not answer: no connection after T seconds. The device may be down, a firewall "
            "may stop this port, or NETCONF may be on another port: give it with port=.")
    gives(TimeoutError("timed out"))
    assert refused_opening(TimeoutError, lambda: netconf(d)) == late
    device._RECORD.clear()
    gives(OSError(113, "No route to host"))
    assert refused_opening(ConnectionError, lambda: netconf(d)) == (
        "No connection to R1 (192.0.2.1, port 830), after T seconds (No route to host).")


def test_NX168_a_late_connection_is_closed(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    real, made = socket.create_connection, []

    def slow(address: Any, timeout: float) -> Any:
        time.sleep(0.6)
        made.append(real(address, timeout))
        return made[0]

    monkeypatch.setattr(socket, "create_connection", slow)
    monkeypatch.setattr(nc, "_CONNECT_WAIT", 0.2)
    with pytest.raises(TimeoutError, match="no connection after 0.2 seconds"):
        opened(s)
    time.sleep(0.8)
    assert made[0].fileno() == -1 and ended()


HELD = {
    "nobanner": (ConnectionError, "opened no SSH session, after T seconds (Error reading SSH protocol banner)."),
    "kex": (TimeoutError, "did not answer the SSH key exchange, after T seconds. Nothing was read."),
    "login": (TimeoutError, "did not answer the login, after T seconds. Nothing was read."),
    "channel": (TimeoutError, "did not answer the request for a session, after T seconds. Nothing was read."),
    "subsystem": (TimeoutError, "did not answer the request for NETCONF, after T seconds. Nothing was read."),
    "hello": (TimeoutError, "took the login but sent no whole NETCONF hello, after T seconds. Nothing was read."),
}


@both
@pytest.mark.parametrize("step", HELD)
def test_NX23_NX26_NX27_a_step_never_answered(host: str, step: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    limit = {"nobanner": "_BANNER_WAIT", "kex": "_KEX_WAIT"}.get(step, f"_{step.upper()}_WAIT")
    monkeypatch.setattr(nc, limit, 0.6)
    s = serve(host, hold=step)
    kind, text = HELD[step]
    t0 = time.monotonic()
    assert refused_opening(kind, lambda: opened(s)).startswith(f"{w(s)} {text[:-2]}")
    assert time.monotonic() - t0 < 5 and s.seen_end()


@both
def test_NX23_NX30_NX175_the_line_closes(host: str, serve: Any) -> None:
    ends = f"took the login and closed the session before its NETCONF hello, after T seconds. NETCONF may be off ({ON})."
    for shut, want in (("connect", "opened no SSH session, after T seconds ("),
                       ("login", "opened no SSH session, after T seconds (it closed the connection during the login)."),
                       ("before", ends), ("subsystem", ends)):
        device._RECORD.clear()
        s = serve(host, shut=shut)
        assert refused_opening(ConnectionError, lambda: opened(s)).startswith(f"{w(s)} {want}"), shut


@both
def test_NX24_NX25_NX176_NX177_refusals(host: str, serve: Any) -> None:
    s = serve(host, password="another word")
    no = "refused the login, after T seconds. Check the login stored for it."
    assert refused_opening(PermissionError, lambda: opened(s)) == f"{w(s)} {no}"
    assert s.logins == ["password"]
    device._RECORD.clear()
    s = serve(host, shut="more")
    assert refused_opening(PermissionError, lambda: opened(s)) == f"{w(s)} {no}"
    device._RECORD.clear()
    s = serve(host, shut="refused")
    assert refused_opening(RuntimeError, lambda: opened(s)) == (
        f"{w(s)} took the login but has no NETCONF there. NETCONF may be off ({ON}), or on another port: give it with "
        "port=.")
    device._RECORD.clear()
    s = serve(host, code=4)
    assert refused_opening(ConnectionError, lambda: opened(s)) == (
        f"{w(s)} took the login but opened no session for NETCONF, after T seconds (Resource shortage). It may have no "
        "free session.")
    s = serve(host, interactive="yes")
    with opened(s) as n:
        assert n.get().text


BAD_HELLOS = {
    "it is not XML that can be read": b"<hello>",
    "it is not a hello": b"<rpc-reply/>",
    "it holds a DOCTYPE, which NETCONF never uses": b"<!DOCTYPE hello []><hello/>",
    "it is not UTF-8 text": b"<hello>\xff</hello>",
    "it is larger than 0.000976562 MiB": b"<hello>" + b" " * 1100,
}


@pytest.mark.parametrize("why", BAD_HELLOS)
def test_NX28_NX29_a_hello_that_cannot_be_used(why: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    if "larger" in why:
        monkeypatch.setattr(nc, "_MAX_REPLY", 1024)
    s = serve(say=BAD_HELLOS[why] + (b"" if "larger" in why else b"]]>]]>"))
    assert refused_opening(RuntimeError, lambda: opened(s)) == (
        f"{w(s)} sent a NETCONF hello that cannot be used: {why}. Nothing was read.")
    device._RECORD.clear()
    s = serve(caps=["urn:example:x"])
    assert refused_opening(RuntimeError, lambda: opened(s)) == (
        f"{w(s)} sent a NETCONF hello that names neither base:1.0 nor base:1.1, so no request was sent.")
    assert len(s.got) == 1


def test_NX27_half_a_hello(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nc, "_HELLO_WAIT", 0.5)
    s = serve(say=hello(H1).encode() + b"]]>]]")
    assert "took the login but sent no whole NETCONF hello" in refused_opening(TimeoutError, lambda: opened(s))


def test_NX154_a_hello_with_prefixes_and_a_declaration(serve: Any) -> None:
    s = serve(caps=[B10], say=(f'\n<?xml version="1.0" encoding="UTF-8"?>\n<n:hello xmlns:n="{NS}"><n:capabilities>'
                               f"<n:capability>{B10}</n:capability></n:capabilities></n:hello>\n]]>]]>").encode())
    with opened(s) as n:
        assert n.capabilities == [B10] and D1 in n.get().text


def test_NX181_the_limit_of_the_whole_opening(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nc, "_OPENING_WAIT", 0.5)
    s = serve(hold="login")
    assert "did not answer the login" in refused_opening(TimeoutError, lambda: opened(s))


def test_NX198_wire_errors_of_the_opening_and_of_a_request(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real = paramiko.Channel.sendall
    for e in (EOFError(), OSError("Socket is closed"), paramiko.SSHException("x")):
        for at, want in ((b"<hello ", "closed the session before its NETCONF hello"),
                         (b"<nc:get/>", f"R1 closed the NETCONF session before it finished its answer to {GET}.")):
            def sendall(self: Any, data: bytes) -> Any:
                if at in data and not self.transport.server_mode:
                    raise e
                return real(self, data)
            monkeypatch.setattr(paramiko.Channel, "sendall", sendall)
            assert want in fails(ConnectionError, lambda: opened(serve()).get())
            assert ended()


# --- host keys ---------------------------------------------------------------------------------

@pytest.fixture
def strict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_STRICT_HOST_KEYS", "1")


def key_refused(call: Callable[[], object], case: str) -> str:
    with pytest.raises(HostKeyError) as e:
        call()
    assert e.value.case == case and [r[0] for r in rows()] == ["netconf"]
    device._RECORD.clear()
    assert ended()
    return str(e.value)


@both
def test_NX36_NX41_NX44_known_keys(host: str, serve: Any, strict: None, tmp_path: Path,
                                   monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **k: pytest.fail("a temporary folder"))
    s = serve(host, RSA)
    name = f"[{host}]:{s.port}"
    for lines in ([line(name, RSA)], [line(paramiko.HostKeys.hash_host(name), RSA)], [line(name, EC), line(name, RSA)]):
        known_hosts(*lines)
        opened(s).close()


@both
def test_NX37_to_NX43_NX178_refused_keys(host: str, serve: Any, strict: None, store: list[str]) -> None:
    s = serve(host, RSA)
    name = f"[{host}]:{s.port}"
    text = key_refused(lambda: opened(s), "unknown")
    assert "There is no file" in text and text.endswith(f"answer yes: ssh -p {s.port} {host}")
    known_hosts(line(host, RSA))  # the line of port 22
    key_refused(lambda: opened(s), "unknown")
    known_hosts(line(name, RSA), line(name, RSA2))
    key_refused(lambda: opened(s), "two keys")
    assert s.connections == 0 and store == []
    known_hosts(line(host, RSA), line(name, RSA2))
    text = key_refused(lambda: opened(s), "changed")
    assert RSA.fingerprint in text and RSA2.fingerprint in text and "line 2" in text and f"port {s.port}" in text
    known_hosts(line(host, RSA), line(name, EC))
    key_refused(lambda: opened(s), "other type")
    known_hosts("@revoked " + line(name, RSA), line(name, RSA2))
    key_refused(lambda: opened(s), "revoked")
    assert s.connections == 3 and s.logins == []


def test_NX33_nothing_else_of_the_home_is_used(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = Path.home() / ".ssh"
    (folder / "config").write_text("Host *\n  Port 1\n  User nobody\n", encoding="ascii")
    RSA2.write_private_key_file(str(folder / "id_rsa"))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(folder / "agent"))
    monkeypatch.setattr(paramiko, "Agent", lambda *a: pytest.fail("the agent was asked"))
    s = serve()
    opened(s).close()
    assert s.logins == ["password"] and s.connections == 1


def test_NX35_not_strict_reads_nothing_of_the_home(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hostkeys, "read_file", lambda: pytest.fail("the file of known keys was read"))
    opened(serve()).close()


def test_NX45_NX51_the_port_in_the_file_and_in_the_advice(strict: None) -> None:
    d = Device(name="R1", ip=IP("192.0.2.1"), platform="junos")
    known_hosts(line("192.0.2.1", RSA), line("198.51.100.5", EC), line("2001:db8::5", EC))
    assert [n for _, n in device._from_file(d, None, 22, "netconf")[1].keys] == [1]
    for jump, shown in (("198.51.100.5", "198.51.100.5"), ("2001:db8::5", "[2001:db8::5]")):
        via = Device(name="J1", ip=IP(jump))
        text = key_refused(lambda: netconf(d, via=via), "unknown")
        assert "R1 (192.0.2.1, port 830, through J1)" in text
        assert text.endswith(f"answer yes: ssh -J {shown} -p 830 192.0.2.1")
    assert "the jump host J2 (192.0.2.5, port 22)" in key_refused(
        lambda: netconf(d, via=Device(name="J2", ip=IP("192.0.2.5"))), "unknown")


def test_NX46_the_advice_of_ssh_is_as_before() -> None:
    ip, j = IP("192.0.2.1"), ("J1", IP("2001:db8::5"))
    assert hostkeys.Where("R1", ip, 22, j).to_know() == "ssh -J [2001:db8::5] 192.0.2.1"
    assert hostkeys.Where("R1", ip, 2222, j).to_know() == "ssh -J [2001:db8::5]:2222 -p 2222 192.0.2.1"
    assert device._where(Device(name="R1", ip=ip), None, False).to_know() == "ssh 192.0.2.1"


# --- the jump host -----------------------------------------------------------------------------

@pytest.fixture
def jumped(serve: Any, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[Server, Server, Callable[[], Any]]]:
    def make(host: str, target: str = DEV, dev: dict[str, Any] | None = None,
             **kw: Any) -> tuple[Server, Server, Callable[[], Any]]:
        behind = serve(host, listen=False, **(dev or {}))
        j = serve(host, password=JPW, behind=behind, **kw)
        monkeypatch.setattr(device, "_SSH_PORT", j.port)
        via = Device(name="J1", ip=IP(host), extra={"login": "jump"})
        return j, behind, lambda: netconf(Device(name="R1", ip=IP(target), platform="junos"), via=via)
    return make


@both
@pytest.mark.parametrize("target", [DEV, "2001:db8::11"])
def test_NX47_NX53_NX179_through_a_jump_host(host: str, target: str, jumped: Any, store: list[str],
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    j, dev, call = jumped(host, target)
    real = socket.create_connection
    monkeypatch.setattr(socket, "create_connection", lambda *a: store.append("connect") or real(*a))
    with call() as n:
        assert D1 in n.get().text
    assert j.targets == [(target, 830)] and store == ["default", "jump", "connect"]
    assert j.seen_end() and ended()


@both
def test_NX48_NX49_NX50_NX181_the_jump_host_fails(host: str, jumped: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cannot = (f"J1 could not reach R1 ({DEV}, port 830). NETCONF may be off ({ON}), a firewall may stop this port, or "
              "NETCONF may be on another port: give it with port=.")
    j, dev, call = jumped(host, code=2)
    assert refused_opening(ConnectionError, call) == cannot
    device._RECORD.clear()
    j, dev, call = jumped(host, code=1)
    today = ("J1 refused to open a path to R1. A jump host must be an SSH server that allows forwarding. A Linux server "
             "does. A Cisco device does not.")
    assert refused_opening(RuntimeError, call) == today
    device._RECORD.clear()
    j, dev, call = jumped(host)
    j.password = "another word"
    assert refused_opening(PermissionError, call) == (
        f"J1 ({host}, port {j.port}) refused the login, after T seconds. Check the login stored for it.")
    device._RECORD.clear()
    j, dev, call = jumped(host, dev={"password": "another word"})
    assert refused_opening(PermissionError, call) == (
        f"R1 ({DEV}, port 830, through J1) refused the login, after T seconds. Check the login stored for it.")
    assert j.seen_end()
    device._RECORD.clear()
    j, dev, call = jumped(host, hold="login")
    monkeypatch.setattr(nc, "_OPENING_WAIT", 0.5)
    assert refused_opening(TimeoutError, call) == (
        f"J1 did not open the way to R1 ({DEV}, port 830), after T seconds. Nothing was read.")
    assert j.seen_end()


def test_NX49_a_channel_never_answered(jumped: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real = paramiko.Transport.open_channel
    monkeypatch.setattr(paramiko.Transport, "open_channel",
                        lambda self, *a, timeout: real(self, *a, timeout=0.5))  # 15 s in _tunnel
    j, dev, call = jumped("127.0.0.1", hold="way")
    assert refused_opening(ConnectionError, call).startswith(f"J1 could not reach R1 ({DEV}, port 830).")
    device._RECORD.clear()
    pytest.importorskip("netmiko")
    j, dev, call = jumped("127.0.0.1", code=2)
    via = Device(name="J1", ip=IP("127.0.0.1"), extra={"login": "jump"})
    with pytest.raises(RuntimeError, match="^J1 refused to open a path to R1"):  # ssh: the sentence of today
        ssh(Device(name="R1", ip=IP(DEV)), via=via)
    assert j.targets == [(DEV, device._SSH_PORT)]


def test_NX51_an_unknown_jump_host_stops_first(jumped: Any, strict: None, store: list[str]) -> None:
    j, dev, call = jumped("127.0.0.1")
    known_hosts(line(f"[{DEV}]:830", EC))
    assert "the jump host J1" in key_refused(call, "unknown")
    assert j.connections == 0 and store == []
    known_hosts(line(f"[{DEV}]:830", EC), line(f"[127.0.0.1]:{j.port}", EC))
    call().close()
    known_hosts(line(f"[{DEV}]:830", EC2), line(f"[127.0.0.1]:{j.port}", EC))
    device._RECORD.clear()
    assert f"R1 ({DEV}, port 830, through J1)" in key_refused(call, "changed")
    assert dev.logins == ["password"]


# --- the wall ----------------------------------------------------------------------------------

@pytest.mark.parametrize("op", ["edit-config", "lock", "commit", "kill-session", "get-schema", "command", "GET"])
def test_NX60_NX61_only_three_operations(op: str, serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = f"netconf is read-only: {op} is not get, get-config or close-session. Nothing was sent."
    s = serve()
    with opened(s) as n:
        with pytest.raises(PermissionError) as e:
            n._rpc(op)
        assert str(e.value) == text and len(s.got) == 1
    saved(tmp_path, {f"{op}.xml": answer("<data/>"), op: answer("<data/>")})
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(PermissionError) as e:
        replayed()._rpc(op)
    assert str(e.value) == text


# --- the failures of a request -----------------------------------------------------------------

def err(tag: str = "invalid-value", kind: str = "application", severity: str = "error", path: str = "/a/b",
        message: str = "No such thing.") -> str:
    parts = {"error-type": kind, "error-tag": tag, "error-severity": severity, "error-path": path,
             "error-message": message}
    return "<rpc-error>" + "".join(f"<{k}>{v}</{k}>" for k, v in parts.items() if v) + "</rpc-error>"


@both
def test_NX65_NX66_NX67_an_error_of_the_device(host: str, serve: Any) -> None:
    s = serve(host)
    with opened(s) as n:
        for inner, want in (
                (err(), "invalid-value (application), No such thing, at /a/b."),
                (err(message=""), "invalid-value (application), at /a/b."),
                (err(kind=""), "invalid-value, No such thing, at /a/b."),
                (err(path=""), "invalid-value (application), No such thing."),
                (err(tag=""), "unknown error (application), No such thing, at /a/b."),
                (err() * 2, "invalid-value (application), No such thing, at /a/b. It gave 1 more error."),
                (err() * 4, "invalid-value (application), No such thing, at /a/b. It gave 3 more errors."),
                (f"<data>{D1}</data>" + err(severity=""), "invalid-value (application), No such thing, at /a/b."),
                (err(severity="warning", tag="w") + err(), "invalid-value (application), No such thing, at /a/b.")):
            says(s, inner)
            assert fails(RuntimeError, n.get) == f"R1 refused {GET}: {want}"
            assert rows()[-1] == ("netconf get", False, f"R1 refused {GET}: {want}")
        says(s, f"<data>{err()}</data>")  # NX69
        assert "invalid-value" in n.get().text


def test_NX68_warnings(serve: Any, capsys: pytest.CaptureFixture[str]) -> None:
    s = serve()
    n = opened(s)
    says(s, err(severity="\n warning \n", message="Careful") + err(severity="warning", message="") + "<data/>"
         + err(severity="warning", message="", tag=""))
    assert "<data/>" in n.get().text
    head = f"warning: R1 answered {GET} with a warning: "
    assert capsys.readouterr().err == f"{head}Careful\n{head}invalid-value\n{head}unknown error\n"
    for rest in ("<ok/>", ""):
        n = opened(s)
        says(s, err(severity="warning", message="Careful") + rest)
        assert "it holds neither data nor an error" in fails(RuntimeError, n.get)
        assert capsys.readouterr().err == f"{head}Careful\n"
    n = opened(s)
    says(s, err(severity="warning", message="Careful.") + "<data/>")  # a last stop is taken off, as in NM16
    n.get()
    assert capsys.readouterr().err == f"{head}Careful\n"


def closed_after(s: Server, n: NetconfSession) -> None:
    """NM22 for the next call, and the server sees the end of the connection."""
    assert fails_nothing_new(n.get) == "The NETCONF session to R1 is closed. Open a new one with netconf(d)."
    n.close()
    assert s.seen_end() and ended()


def fails_nothing_new(call: Callable[[], object]) -> str:
    before = len(device.record())
    with pytest.raises(RuntimeError) as e:
        call()
    assert len(device.record()) == before
    return str(e.value)


@both
def test_NX70_NX71_no_answer_in_time(host: str, serve: Any) -> None:
    s = serve(host, reply=lambda text, mid: None)
    n = opened(s, timeout=Duration(0.5, "s"))
    assert fails(TimeoutError, n.get_config) == (
        f"R1 did not finish its answer to {CFG} in 500ms. The session is closed. Ask for a smaller part, or give more "
        "time with timeout=.")
    assert rows()[-1][:2] == ("netconf get-config running", False)
    closed_after(s, n)
    assert s.ops() == ["get-config"]


@both
@pytest.mark.parametrize("caps", [H1, [B10]])
def test_NX72_NX73_NX161_the_size(host: str, caps: list[str], serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve(host, caps=caps)
    n = opened(s)
    monkeypatch.setattr(nc, "_MAX_REPLY", 1000)
    size = [600]
    s.reply = lambda text, mid: s.frame(answer("<data/>", mid) + " " * (size[0] - len(answer("<data/>", mid))))
    for _ in range(3):
        n.get()
    size[0] = 1000
    n.get()
    s.reply = lambda text, mid: (b"\n#1001\n" if s.chunks else b" " * 1001)  # nothing more comes
    assert fails(RuntimeError, n.get) == (
        f"R1: the answer to {GET} is larger than {nc._most()}, the most Bogolang reads. The session is closed. Ask for "
        "a smaller part.")
    closed_after(s, n)


def test_the_size_as_the_sentence_shows_it() -> None:
    assert nc._most() == "64 MiB"


REASONS = {
    "it is not XML that can be read": [answer("<data>")[:-12], answer("<data>&nope;</data>")],
    "it holds a DOCTYPE, which NETCONF never uses": [
        "<!DOCTYPE rpc-reply>" + answer("<data/>"),
        '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">]><rpc-reply><data>&b;</data></rpc-reply>',
        '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/hostname">]><rpc-reply><data>&a;</data></rpc-reply>',
        "<!DOCTYPE foo><foo/>"],
    "it is nested deeper than 256 levels": [answer("<data>" + "<a>" * 255 + "</a>" * 255 + "</data>")],
    "it holds neither data nor an error": [answer("<ok/>"), answer("")],
    "it holds data twice": [answer("<data/><data/>")],
    "it is not an rpc-reply": ["<foo/>"],
}


@pytest.mark.parametrize("why", REASONS)
def test_NX74_to_NX79_NX196_an_answer_that_cannot_be_used(why: str, serve: Any, tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    for text in REASONS[why]:
        s = serve()
        n = opened(s)
        live = text.replace("<rpc-reply", '<rpc-reply message-id="1"')
        s.reply = lambda t, mid: s.frame(live)
        t0 = time.monotonic()
        assert fails(RuntimeError, n.get) == f"R1: the answer to {GET} cannot be used: {why}. The session is closed."
        assert time.monotonic() - t0 < 2
        closed_after(s, n)
        f = saved(tmp_path, {"get_all_da39a3ee.xml": text})
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
        assert fails(RuntimeError, replayed().get) == (
            f"The saved answer {f / 'get_all_da39a3ee.xml'} cannot be used: {why}. Save it again with --save-replay.")
        monkeypatch.delenv("BOGO_REPLAY")


@pytest.mark.parametrize("text", [
    answer("<data>" + "<a>" * 254 + "</a>" * 254 + "</data>"), "<rpc-reply><data/></rpc-reply>",
    '<x:rpc-reply xmlns:x="urn:example:x"><x:data/></x:rpc-reply>',
    *(f'\r\n <?xml version="1.0" encoding="{e}"?>\n<!-- x --><rpc-reply><data>\u00e9</data></rpc-reply>\n'
      for e in ("us-ascii", "UTF-16", "no-such-one"))])
def test_NX78_NX79_NX85_answers_that_are_read(text: str, serve: Any, tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    s.reply = lambda t, mid: s.frame(re.sub(r"(rpc-reply)([ >])", rf'\1 message-id="{mid}"\2', text, count=1))
    with opened(s) as n:
        assert n.get().text == text.strip()
    saved(tmp_path, {"get_all_da39a3ee.xml": text})
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    assert replayed().get().text == text.strip()


def test_NX74_the_words_of_a_cut_answer_are_nowhere(serve: Any, capsys: pytest.CaptureFixture[str]) -> None:
    cut = chunk(answer("<data>SENTINEL"))[:-4]
    for reply, shut, kind, want in (
            (cut, "answer", ConnectionError, f"R1 closed the NETCONF session before it finished its answer to {GET}."),
            (chunk("<data>SENTINEL"), "", RuntimeError, "it is not XML that can be read")):
        s = serve(reply=lambda t, mid: reply, shut=shut)
        n = opened(s)
        with pytest.raises(kind) as e:
            n.get()
        assert want in str(e.value)
        shown = "".join(traceback.format_exception(e.value)) + str(rows()) + "".join(capsys.readouterr())
        assert "SENTINEL" not in shown
        closed_after(s, n)


@pytest.mark.parametrize("ident, more, want", [
    ('message-id="7"', "<data/>", ""), ('message-id="01"', "<data/>", ""), ("", "<data/>", ""),
    ('message-id="7"', err(), ""), ("", err(message=""), "; it says invalid-value"),
    ("", err(), "; it says invalid-value, No such thing")])
def test_NX80_NX164_NX196_another_message_id(ident: str, more: str, want: str, serve: Any) -> None:
    s = serve(reply=lambda t, mid: chunk(f"<rpc-reply {ident}>{more}</rpc-reply>"))
    n = opened(s)
    assert fails(RuntimeError, n.get) == (f"R1: the answer to {GET} cannot be used: it is not the answer to this "
                                          f"request{want}. The session is closed.")
    closed_after(s, n)


DAMAGED = [b"\n#0\n", b"\n#01\n", b"\n#-1\n", b"\n#+5\n", b"\n#abc\n", b"\n#5 \n", b"\n#\n", b"\n#4294967296\n",
           b"\n#11111111111", b"\r\n#5\r\n", b"#5\n", b"\n#5\nabcdef\n##\n", b"\n#2\nab\n##x", b"\n##\n", b"x"]


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("raw", DAMAGED)
def test_NX81_NX159_damaged_frames(raw: bytes, first: bool, serve: Any) -> None:
    s = serve()
    n = opened(s)
    if not first:
        n.get()
    s.reply = lambda t, mid: raw
    t0 = time.monotonic()
    assert fails(RuntimeError, n.get) == (
        f"R1: the answer to {GET} cannot be used: its frames are damaged. The session is closed.")
    assert time.monotonic() - t0 < 1
    closed_after(s, n)


@both
def test_NX159_white_space_before_the_first_chunk_only(host: str, serve: Any) -> None:
    s = serve(host, reply=lambda t, mid: b" \r\n\t\n \n" + chunk(answer("<data/>", mid)))
    n = opened(s)
    n.get()
    assert "its frames are damaged" in fails(RuntimeError, n.get)


def test_NX83_not_utf8(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve(reply=lambda t, mid: chunk(b"<rpc-reply>\xff</rpc-reply>"))
    n = opened(s)
    assert "cannot be used: it is not UTF-8 text." in fails(RuntimeError, n.get)
    closed_after(s, n)
    f = saved(tmp_path, {}) / "get_all_da39a3ee.xml"
    f.write_bytes(b"\xff")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    assert "cannot be used: it is not UTF-8 text." in fails(RuntimeError, replayed().get)


def test_NX180_the_device_closed_an_idle_session(serve: Any) -> None:
    s = serve()
    n = opened(s)
    s.transports[0].close()
    time.sleep(0.5)
    text = f"R1 closed the NETCONF session. {GET} was not sent. Open a new one with netconf(d)."
    assert fails(ConnectionError, n.get) == text and rows()[-1] == ("netconf get", False, text)
    assert len(s.got) == 1
    closed_after(s, n)


def test_NX195_not_enough_memory(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def none(*a: Any) -> Any:
        raise MemoryError

    s = serve()
    for name in ("_parse", "_Frames.chunked"):
        n = opened(s)
        with monkeypatch.context() as m:
            m.setattr(f"bogolang.netconf.{name}", none)
            assert fails(RuntimeError, n.get) == (
                f"R1: this computer has not enough memory for the answer to {GET}. The session is closed. Ask for a "
                "smaller part.")
        assert fails_nothing_new(n.get).startswith("The NETCONF session to R1 is closed.")
    saved(tmp_path, {"get_all_da39a3ee.xml": answer("<data/>")})
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    n = replayed()
    monkeypatch.setattr(nc, "_parse", none)
    assert fails(RuntimeError, n.get) == (
        f"R1: this computer has not enough memory for the answer to {GET}. Ask for a smaller part.")


@both
@pytest.mark.parametrize("name", ["_parse", "_Frames.marked"])
def test_NM49_not_enough_memory_for_the_hello(host: str, name: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def none(*a: Any) -> Any:
        raise MemoryError

    s = serve(host)
    monkeypatch.setattr(f"bogolang.netconf.{name}", none)
    assert refused_opening(RuntimeError, lambda: opened(s)) == (
        f"{w(s)}: this computer has not enough memory for its NETCONF hello. Nothing was read.")
    assert s.seen_end()


# --- the frames alone, with no socket ----------------------------------------------------------

def fed(*parts: bytes) -> nc._Frames:
    left = list(parts)
    return nc._Frames(lambda n: left.pop(0) if left else b"")


def test_NX82_NX155_to_NX158_cuts_at_every_place() -> None:
    text = "é ]]>]]> \n##\n \n#5\n x".encode()
    whole = chunk(text, 3)
    for i in range(1, len(whole)):
        assert fed(whole[:i], whole[i:]).chunked() == text
    for size in range(1, len(text) + 1):
        assert fed(chunk(text, size)).chunked() == text
    assert fed(*(bytes([b]) for b in whole)).chunked() == text
    data = b"a ]]>]] b ]]> c"
    for i in range(1, len(data) + 6):
        two = data + b"]]>]]>next]]>]]>"
        f = fed(two[:i], two[i:])
        assert (f.marked(), f.marked()) == (data, b"next")


def test_NX161_the_size_to_the_byte(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nc, "_MAX_REPLY", 10)
    assert len(fed(b"x" * 10, b"]]>]]>").marked()) == 10
    assert len(fed(b"x" * 10 + b"]]>", b"]]>").marked()) == 10
    assert len(fed(chunk(b"x" * 10, 4)).chunked()) == 10
    for f in (fed(b"x" * 11), fed(b"x" * 11 + b"]]>]]>"), fed(b"x" * 10 + b"]]>x")):
        with pytest.raises(nc._Big):
            f.marked()
    with pytest.raises(nc._Big):
        fed(b"\n#6\nxxxxxx\n#5\n").chunked()  # at the second header


def test_NX163_two_million_chunks() -> None:
    whole = b"\n#1\nx" * (2 << 20) + b"\n##\n"
    t0 = time.monotonic()
    assert len(fed(*(whole[i:i + 65536] for i in range(0, len(whole), 65536))).chunked()) == 2 << 20
    assert time.monotonic() - t0 < 30


def big(size: int, kind: str = "interfaces") -> bytes:
    one = {"interfaces": b"<interface><name>ge-0/0/0</name><description>to core</description><mtu>1500</mtu></interface>",
           "escaped": b"&lt;", "set": b"set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n"}[kind]
    head, tail = b'<rpc-reply message-id="1"><data>', b"</data></rpc-reply>"
    n = (size - len(head) - len(tail)) // len(one)
    return head + one * n + tail


@both
def test_NX162_a_large_answer(host: str, serve: Any) -> None:
    best = []
    for size in (32 << 20, 64 << 20):
        text = big(size)
        took = []
        for _ in range(3):
            n = opened(serve(host, reply=lambda t, mid: chunk(text)))
            t0 = time.monotonic()
            assert len(n.get().text) == len(text) - len(' message-id="1"')
            took.append(time.monotonic() - t0)
            n._end()
        best.append(min(took))
    print(f"32 MiB {best[0]:.2f} s, 64 MiB {best[1]:.2f} s")
    assert best[1] < 30 and best[0] < 0.75 * best[1]


# --- .text -------------------------------------------------------------------------------------

@pytest.mark.parametrize("before, after", [
    ('<rpc-reply message-id="1" a="2"/>', '<rpc-reply a="2"/>'), ("<r a='2' message-id='1'/>", "<r a='2'/>"),
    ('<r a="2"\r\n  message-id = "1"\n>x</r>', '<r a="2"\n>x</r>'),
    ('<!-- <a message-id="9"> --><?x message-id="8"?><r message-id="1"/>', '<!-- <a message-id="9"> --><?x message-id="8"?><r/>'),
    ('<?xml version="1.0"?>\n<r a="x>y" message-id="1"/>', '<?xml version="1.0"?>\n<r a="x>y"/>'),
    ('<r x:message-id="5" message-id="1"/>', '<r x:message-id="5"/>'),
    ('<r><b message-id="4">message-id="3"</b></r>', '<r><b message-id="4">message-id="3"</b></r>'),
    ('\ufeff<r message-id=""/>', "\ufeff<r/>")])
def test_NX139_the_message_id_is_taken_out(before: str, after: str) -> None:
    assert nc._without_id(before) == after


# --- close and stop ----------------------------------------------------------------------------

@both
def test_NX86_to_NX89_close(host: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve(host)
    n = opened(s)
    n.close()
    n.close()
    assert s.ops() == ["close-session"] and s.seen_end() and ended()
    device._RECORD.clear()
    monkeypatch.setattr(nc, "_CLOSE_WAIT", 0.5)
    s = serve(host, reply=lambda t, mid: None)
    opened(s).close()
    assert rows() == [("netconf", True, ""), ("netconf close-session", False,
                                              "no answer to close-session in 0.5 seconds; the connection was closed")]
    device._RECORD.clear()
    s = serve(host, reply=lambda t, mid: None, shut="answer")
    opened(s).close()
    s = serve(host, reply=lambda t, mid: chunk(answer(err(), mid)))
    opened(s).close()
    s = serve(host)
    with pytest.raises(KeyError, match="mine"):
        with opened(s):
            raise KeyError("mine")
    assert [r[1] for r in rows()] == [True] * 3 and s.ops() == ["close-session"] and s.seen_end() and ended()


@both
@framings
def test_a_close_reads_until_the_device_ends_the_channel(host: str, caps: list[str], serve: Any) -> None:
    """Step 4e: a switch whose last bytes met a closed line kept the connection. More than one window of SSH
    is sent, so the server can send it all only when the client reads it."""
    seen: list[object] = []

    def after(ch: Any, t: Any) -> None:
        time.sleep(0.2)
        seen.append(t.is_active())
        for _ in range(3):
            ch.sendall(b" " * (1 << 20))
        seen.append(t.is_active())
        ch.close()

    s = serve(host, caps=caps, after=after)
    opened(s).close()
    assert seen == [True, True] and s.seen_end() and ended()
    assert rows() == [("netconf", True, "")] and s.ops() == ["close-session"]


@both
@framings
def test_a_close_when_the_device_never_ends_the_channel(host: str, caps: list[str], serve: Any,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """The answer and the end share the one time of close(). No error and no row more."""
    monkeypatch.setattr(nc, "_CLOSE_WAIT", 1.0)
    s = serve(host, caps=caps, after=lambda ch, t: s.free.wait(20) and None)

    def late(text: str, mid: str) -> bytes:
        time.sleep(0.7)
        return bytes(s.frame(answer("<ok/>", mid)))

    s.reply = late
    n = opened(s)
    t0 = time.monotonic()
    n.close()
    assert 0.95 < time.monotonic() - t0 < 1.6
    assert s.left.wait(2) and ended() and rows() == [("netconf", True, "")] and s.ops() == ["close-session"]


@both
@framings
def test_a_stop_while_a_close_waits_for_the_end(host: str, caps: list[str], serve: Any) -> None:
    answered = threading.Event()

    def after(ch: Any, t: Any) -> None:
        time.sleep(0.2)  # the client has read the answer
        answered.set()
        s.free.wait(20)

    s = serve(host, caps=caps, after=after)
    assert stopped(opened(s).close, lambda: answered.wait(20)) < 1
    assert s.left.wait(2) and ended() and rows() == [("netconf", True, "")] and s.ops() == ["close-session"]


@both
def test_a_close_waits_until_the_device_closes_the_channel(host: str, serve: Any) -> None:
    """Step 4f: the end of the data is not the last thing a device sends. Its exit status and the close of the channel
    must still find the line open, and the line must then end with no reset."""
    seen: list[object] = []

    def after(ch: Any, t: Any) -> None:
        ch.shutdown_write()
        time.sleep(0.3)
        seen.append(t.is_active())
        ch.send_exit_status(0)
        seen.append(t.is_active())
        ch.close()
        seen.append("closed")

    s = serve(host, after=after)
    n = opened(s)
    t0 = time.monotonic()
    n.close()
    assert 0.3 <= time.monotonic() - t0 < 1.3
    assert s.left.wait(2) and seen == [True, True, "closed"] and type(s.transports[0].get_exception()) is EOFError
    assert ended() and rows() == [("netconf", True, "")] and s.ops() == ["close-session"]


@both
def test_a_close_when_the_device_ends_its_data_and_never_closes_the_channel(host: str, serve: Any,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """The answer, the end of the data and the close share the one time of close(). No error and no row more."""
    monkeypatch.setattr(nc, "_CLOSE_WAIT", 1.0)

    def after(ch: Any, t: Any) -> None:
        time.sleep(0.5)
        ch.shutdown_write()
        s.free.wait(20)

    s = serve(host, after=after)
    n = opened(s)
    t0 = time.monotonic()
    n.close()
    assert 0.95 < time.monotonic() - t0 < 1.4
    assert s.left.wait(2) and ended() and rows() == [("netconf", True, "")] and s.ops() == ["close-session"]


def test_a_close_when_the_device_closes_the_channel_at_once(serve: Any) -> None:
    s = serve(after=lambda ch, t: ch.close())
    n = opened(s)
    t0 = time.monotonic()
    n.close()
    assert time.monotonic() - t0 < 0.3 and s.left.wait(2) and ended()
    assert type(s.transports[0].get_exception()) is EOFError


@both
def test_a_stop_while_a_close_waits_for_the_close_of_the_channel(host: str, serve: Any) -> None:
    data_ended = threading.Event()

    def after(ch: Any, t: Any) -> None:
        ch.shutdown_write()
        time.sleep(0.2)  # the client has seen the end of the data
        data_ended.set()
        s.free.wait(20)

    s = serve(host, after=after)
    assert stopped(opened(s).close, lambda: data_ended.wait(20)) < 1
    assert s.left.wait(2) and ended() and rows() == [("netconf", True, "")] and s.ops() == ["close-session"]


def test_a_refused_close_waits_for_nothing(serve: Any) -> None:
    s = serve(after=lambda ch, t: s.free.wait(20) and None)
    s.reply = lambda text, mid: s.frame(answer(err(), mid))
    n = opened(s)
    t0 = time.monotonic()
    n.close()
    assert time.monotonic() - t0 < 1 and s.left.wait(2) and rows() == [("netconf", True, "")]


def test_NX170_a_stop_in_the_lines_of_the_program(serve: Any) -> None:
    s = serve(reply=lambda t, mid: None)
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        with opened(s):
            t0 = time.monotonic()
            raise KeyboardInterrupt
    assert time.monotonic() - t0 < 0.5 and s.seen_end() and s.ops() == [] and ended()


def stopped(call: Callable[[], object], after: Callable[[], object]) -> float:
    """Run call and stop it as Ctrl+C does, once `after` came back. The seconds from the stop to its end.
    The stop never leaves this function: when the call comes back first, the test fails. SIGINT has its
    default here, since a suite started in the background of a shell ignores it."""
    at: list[float] = []
    over: list[float] = []
    back = False
    lock = threading.Lock()

    def press() -> None:
        after()
        with lock:
            if not over:
                at.append(time.monotonic())
                _thread.interrupt_main()

    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        try:
            threading.Thread(target=press, daemon=True).start()
            call()
            back = True
        finally:
            with lock:  # from here on no stop is sent. One that was sent is taken here
                over.append(time.monotonic())
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGINT, old)
    if back or not at:
        pytest.fail("the call came back before the stop" if back else "a stop came that this test did not send")
    return over[0] - at[0]


@both
@pytest.mark.parametrize("step", ["nobanner", "kex", "login", "channel", "subsystem", "hello"])
def test_NX90_a_stop_during_the_opening(host: str, step: str, serve: Any) -> None:
    s = serve(host, hold=step)
    assert stopped(lambda: opened(s), lambda: s.reached.wait(20)) < 1
    assert s.seen_end() and ended() and rows() == [] and "close-session" not in "".join(s.got)


@both
def test_NX90_NX91_a_stop_during_a_request_and_a_close(host: str, serve: Any) -> None:
    s = serve(host, reply=lambda t, mid: None)
    n = opened(s)
    assert stopped(n.get, lambda: s.reached.wait(20)) < 1
    assert rows() == [("netconf", True, "")]
    closed_after(s, n)
    assert s.ops() == ["get"]
    s = serve(host, reply=lambda t, mid: None)
    assert stopped(opened(s).close, lambda: s.reached.wait(20)) < 1
    assert s.seen_end() and ended() and s.ops() == ["close-session"]


@pytest.mark.parametrize("step", ["login", "way", "request"])
def test_NX171_a_stop_through_a_jump_host(step: str, jumped: Any) -> None:
    j, dev, call = jumped("127.0.0.1", dev={"reply": lambda t, mid: None}, hold=step)
    at = dev if step == "request" else j
    assert stopped(lambda: call().get(), lambda: at.reached.wait(20)) < 1
    assert j.seen_end() and ended()


def test_NX197_a_stop_between_the_read_and_the_parse(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    n = opened(s)
    real, calls = nc._Link._wait, []

    def wait(self: Any, call: Any, limit: Any = None) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(self, call, limit)

    monkeypatch.setattr(nc._Link, "_wait", wait)
    with pytest.raises(KeyboardInterrupt):
        n.get()
    closed_after(s, n)


def stop(*a: Any, **kw: Any) -> Any:
    raise KeyboardInterrupt


@pytest.mark.parametrize("place, inner", [("NetconfSession._row", "<data/>"), ("NetconfSession._row", err()),
                                          ("XmlReply.__init__", "<data/>")], ids=["row", "row-refused", "reply"])
def test_a_stop_after_the_answer_was_read(place: str, inner: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    says(s, inner)
    n = opened(s)
    with monkeypatch.context() as m:
        m.setattr(f"bogolang.netconf.{place}", stop)
        with pytest.raises(KeyboardInterrupt):
            n.get()
    closed_after(s, n)


@pytest.mark.parametrize("place", ["__init__", "_row"])
def test_a_stop_just_after_the_opening(place: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    monkeypatch.setattr(NetconfSession, place, stop)
    with pytest.raises(KeyboardInterrupt):
        opened(s)
    assert s.seen_end() and ended()


@pytest.mark.parametrize("kind", ["interfaces", "escaped", "set"])
def test_NX169_NX172_a_stop_during_the_parse_of_a_large_answer(kind: str, serve: Any,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    text = big(64 << 20, kind)
    n = opened(serve(reply=lambda t, mid: chunk(text)))
    begun = threading.Event()
    real = nc._parse

    def slow(raw: Any, gone: Callable[[], bool]) -> Any:
        """The parse takes a second at least, on any machine: a moment is added at each of its 1024 pieces."""
        def look() -> bool:
            begun.set()
            time.sleep(0.001)
            return gone()
        return real(raw, look)

    monkeypatch.setattr(nc, "_parse", slow)
    assert stopped(n.get, lambda: begun.wait(60) and time.sleep(0.05)) < 2
    assert ended(1.0)


def test_NX169_a_time_out_and_a_size_error_in_a_large_answer(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    text = big(64 << 20)
    s = serve(reply=lambda t, mid: chunk(text, 4096))
    n = opened(s, timeout=Duration(0.4, "s"))
    t0 = time.monotonic()
    fails(TimeoutError, n.get)
    assert time.monotonic() - t0 < 2.4 and ended(1.0)
    n = opened(s)
    monkeypatch.setattr(nc, "_MAX_REPLY", 8 << 20)
    assert "larger than 8 MiB" in fails(RuntimeError, n.get) and ended(1.0)


# A run as `bogo run` makes it, but for the login, which is given here: no stored login is read. The run is
# started in a console (Windows) or a session (Linux) of its own, and gets the stop a key press gives.
CHILD = """
import os, sys
sys.path.insert(0, os.environ["BOGO_HERE"])
from bogolang import _exec, device
from bogolang.secret import Secret
device._ASKED["default"] = ("tester", Secret(os.environ.pop("MADE_UP")), None)
_exec.main(sys.argv[1:])
"""
HELPER = """
import json, os, signal, subprocess, sys, time
win = sys.platform == "win32"
if win:
    import ctypes
    k = ctypes.windll.kernel32
    k.SetConsoleCtrlHandler(None, False)
else:
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # a suite in the background ignores it, and a child takes that over
with open("out.txt", "w") as out, open("err.txt", "w") as err:
    p = subprocess.Popen(json.loads(sys.argv[1]), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                         start_new_session=not win)
end = time.monotonic() + 90
while not os.path.exists("go") and time.monotonic() < end and p.poll() is None:
    time.sleep(0.02)
t0 = time.monotonic()
if win:
    k.SetConsoleCtrlHandler(None, True)
    k.GenerateConsoleCtrlEvent(0, 0)
elif p.poll() is None:
    os.killpg(p.pid, signal.SIGINT)
try:
    code = p.wait(40)
except subprocess.TimeoutExpired:
    p.kill()
    code = -99
print(json.dumps([code, time.monotonic() - t0, open("err.txt", encoding="utf-8").read()]))
"""


def key_press(tmp_path: Path, host: str, port: int, reached: Callable[[], object]) -> tuple[int, float, str]:
    import os

    b = make_build(tmp_path, {"main.bogo": code(f"""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                with netconf(Device(name="R1", ip=ip"{host}", platform="junos"), port={port}) as nc:
                    if args == ["get"]:
                        print(len(nc.get().text))
        """)})
    assert b.ok, b.diags
    (tmp_path / "child.py").write_text(CHILD, encoding="utf-8")
    (tmp_path / "helper.py").write_text(HELPER, encoding="utf-8")
    env = {**os.environ, "BOGO_HERE": str(PROJECT), "PYTHONPATH": str(PROJECT), "MADE_UP": PW}
    more = [] if (tmp_path / "close").exists() else ["get"]
    cmd = [sys.executable, "child.py", str(tmp_path / "src"), str(tmp_path / "gen"), str(tmp_path / "src/main.bogo"), *more]

    def go() -> None:
        reached()
        time.sleep(0.3)
        (tmp_path / "go").touch()

    threading.Thread(target=go, daemon=True).start()
    r = subprocess.run([sys.executable, "helper.py", json.dumps(cmd)], cwd=tmp_path, env=env, capture_output=True,
                       text=True, timeout=200, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.stdout, r.stderr
    got, seconds, text = json.loads(r.stdout)
    return got, seconds, text


@both
@pytest.mark.parametrize("case", ["nobanner", "login", "subsystem", "hello", "request", "slow", "close", "chunk"])
def test_NX90_a_key_press_in_a_run(host: str, case: str, serve: Any, tmp_path: Path) -> None:
    s = serve(host, hold=case, reply=lambda t, mid: None)
    if case == "slow":  # small pieces without end
        def drip(t: str, mid: str) -> bytes:
            s.reached.set()
            chan = [c for t in s.transports for c in t._channels.values()][0]
            while not s.free.is_set():
                chan.sendall(b"\n#1\nx")
                time.sleep(0.005)
            return b""
        s.reply = drip
    elif case == "chunk":
        text = chunk(big(64 << 20))
        s.reply = lambda t, mid: s.reached.set() or text
    elif case == "close":
        (tmp_path / "close").touch()
    got, seconds, err_text = key_press(tmp_path, host, s.port, lambda: s.reached.wait(80))
    assert (got, err_text) == (130, "bogo: stopped by Ctrl+C.\n")
    assert seconds < 2 and s.seen_end()
    assert s.ops() == ([] if case in HELD else ["close-session"] if case == "close" else ["get"])


@both
def test_NX90_a_key_press_during_the_connect(host: str, tmp_path: Path) -> None:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    s = socket.socket(family)
    held: list[socket.socket] = []
    if sys.platform == "win32":  # the system answers a connection only when it is accepted, which never comes
        s.setsockopt(socket.SOL_SOCKET, 0x3002, 1)
    s.bind((host, 0))
    s.listen(8 if sys.platform == "win32" else 0)
    try:
        if sys.platform != "win32":  # a full queue: further connections wait
            for _ in range(4):
                held.append(socket.socket(family))
                held[-1].setblocking(False)
                held[-1].connect_ex(s.getsockname()[:2])
            time.sleep(0.2)
        got, seconds, err_text = key_press(tmp_path, host, s.getsockname()[1], lambda: time.sleep(6))
    finally:
        for x in [s, *held]:
            x.close()
    assert (got, err_text) == (130, "bogo: stopped by Ctrl+C.\n") and seconds < 2


def test_NX92_a_program_that_leaves_its_session_open(serve: Any, tmp_path: Path) -> None:
    s = serve(reply=lambda t, mid: None)
    script = tmp_path / "open.py"
    script.write_text(textwrap.dedent(f"""
        import os, time
        from bogolang import device, netconf
        from bogolang.net import IP
        from bogolang.secret import Secret
        device._ASKED["default"] = ("tester", Secret(os.environ["MADE_UP"]), None)
        n = netconf.netconf(device.Device(name="R1", ip=IP("127.0.0.1"), platform="junos"), port={s.port})
        print(time.time(), flush=True)
        """), encoding="utf-8")
    import os
    r = subprocess.run([sys.executable, str(script)], env={**os.environ, "PYTHONPATH": str(PROJECT), "MADE_UP": PW},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stderr == "" and time.time() - float(r.stdout) < 2 and s.seen_end()


JUMP_ENDS = {
    "closed": "n = opened()\nn.get()\nn.close()",
    "left open": "n = opened()\nn.get()",
    "with": "with opened() as n:\n    n.get()",
    "exit in with": "with opened() as n:\n    n.get()\n    stamp()\n    sys.exit(0)"}


def jump_child(tmp_path: Path, host: str, port: int, lines: str) -> tuple[int, str, float]:
    """A program of its own that reads through the jump host: its code, what it showed as errors, and the seconds from
    its last line to its end. paramiko's exit hook runs in a process that ends, so not in the process of the tests. The
    hook looks at the threads of paramiko that still live: here each one sees the end of its line 5 seconds late."""
    import os
    script = tmp_path / "jump.py"
    script.write_text(textwrap.dedent(f"""
        import os, sys, time
        import paramiko
        from bogolang import device, netconf
        from bogolang.net import IP
        from bogolang.secret import Secret
        device._SSH_PORT = {port}
        device._ASKED["default"] = ("tester", Secret(os.environ["MADE_UP"]), None)
        device._ASKED["jump"] = ("tester", Secret(os.environ["MADE_UP_JUMP"]), None)

        read = paramiko.packet.Packetizer.read_message

        def late(self):
            try:
                return read(self)
            except (EOFError, OSError):
                time.sleep(5)
                raise

        paramiko.packet.Packetizer.read_message = late

        def opened():
            via = device.Device(name="J1", ip=IP("{host}"), extra={{"login": "jump"}})
            return netconf.netconf(device.Device(name="R1", ip=IP("{DEV}"), platform="junos"), via=via)

        def stamp():
            print(time.time(), flush=True)

        """) + lines + "\nstamp()\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONPATH": str(PROJECT), "MADE_UP": PW, "MADE_UP_JUMP": JPW})
    return r.returncode, r.stderr, time.time() - float(r.stdout or "0")


@both
@pytest.mark.parametrize("end", JUMP_ENDS)
def test_NX92_a_program_through_a_jump_host_ends_quietly(host: str, end: str, jumped: Any, tmp_path: Path) -> None:
    # The device closes the channel first, as devices do: the end of the line is seen 5 seconds late here.
    j, dev, _ = jumped(host, dev={"after": lambda ch, t: ch.close()})
    got, err_text, seconds = jump_child(tmp_path, host, j.port, JUMP_ENDS[end])
    assert (got, err_text) == (0, "") and seconds < 2
    assert dev.ops() == (["get"] if end == "left open" else ["get", "close-session"]) and j.seen_end()


def test_NX93_sessions_in_parallel(serve: Any) -> None:
    from concurrent.futures import ThreadPoolExecutor

    servers = [serve() for _ in range(4)]
    for i, s in enumerate(servers):
        says(s, f"<data><n>{i}</n></data>")

    def read(i: int) -> str:
        with netconf(Device(name=f"R{i}", ip=IP("127.0.0.1"), platform="junos"), port=servers[i].port) as n:
            return n.get().text

    with ThreadPoolExecutor(4) as pool:
        assert [f"<n>{i}</n>" in t for i, t in enumerate(pool.map(read, range(4)))] == [True] * 4
    assert sorted((e.device, e.command) for e in device.record()) == sorted(
        (f"R{i}", c) for i in range(4) for c in ("netconf", "netconf get"))


# --- secrets -----------------------------------------------------------------------------------

def files(folder: Path) -> str:
    return "\n".join(f"{f}\n{f.read_text(encoding='utf-8')}" for f in folder.rglob("*") if f.is_file())


@pytest.mark.parametrize("password, jump", [("a&b<c>\"d'", "zz"), ("abcdef", "abc"), ("abc", "abcdef")])
def test_NX94_NX144_NX182_NX192_a_repeated_password(password: str, jump: str, serve: Any, jumped: Any, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    from xml.sax.saxutils import escape

    LOGINS.update(default=password, jump=jump)
    save = tmp_path / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    j, dev, call = jumped("127.0.0.1", dev={"password": password})
    j.password = jump
    inner = err(tag=escape(password), path=escape(jump), message=f"no {escape(password)} {escape(jump)}.")
    says(dev, inner)
    with call() as n:
        text = str(pytest.raises(RuntimeError, n.get).value)
    assert text == f"R1 refused {GET}: *** (application), no *** ***, at ***."
    assert rows()[-1][2] == text
    for word in (password, jump, escape(password)):
        assert word not in files(save)
    monkeypatch.setenv("BOGO_REPLAY", str(save))
    assert str(pytest.raises(RuntimeError, netconf(Device(name="R1", ip=IP(DEV), platform="junos")).get).value) == text


def test_NX95_NX96_NX183_the_words_are_hidden_cleaned_and_cut() -> None:
    long = "x" * 196 + "secretword" + "y" * 50
    assert nc._said(long, ["secretword"]) == "x" * 196 + "***y..."
    assert nc._said("a\x1b[31m\r\n  b\x00\u0085c\t", []) == "a[31m b c"
    assert nc._said("two\nwords", ["two words"]) == "***"
    from bogolang.secret import Secret
    assert nc._Link([Secret(""), Secret("ab"), Secret("abc")]).secrets == ["abc", "ab"]


def test_NX184_NX193_NX194_an_answer_that_is_not_saved(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path / "saved"))
    folder = tmp_path / "saved" / "R1" / "netconf"
    kept = f"warning: the answer of R1 to {GET} was not saved: it repeats a password that could not be hidden.\n"
    warned = err(severity="warning", message="a&amp;b")
    for password, inner, fine in (
            ("error", err(message="an error"), False),
            ("a&b", err()[:-12] + "<error-info>a&#38;b</error-info></rpc-error>", False),
            ("a&b", err()[:-12] + '<error-info x="a&#38;b"/></rpc-error>', False),
            ("a&b", warned + "<data>a&amp;b</data>", True)):
        LOGINS["default"] = password
        device._ASKED.clear()
        s = serve(password=password)
        says(s, inner)
        with opened(s) as n:
            if fine:
                assert "<data>a&amp;b</data>" in n.get().text and warned in n.get().text
            else:
                pytest.raises(RuntimeError, n.get)
        assert kept in capsys.readouterr().err
        assert [f.name for f in folder.iterdir()] == ["hello.txt"]
    says(s, "<data>a&amp;b</data>")
    with opened(s) as n:
        n.get()
    assert "<data>a&amp;b</data>" in (folder / "get_all_da39a3ee.xml").read_text(encoding="utf-8")


def test_NX98_a_failed_opening_prints_nothing_of_the_package(serve: Any, tmp_path: Path) -> None:
    import os
    s = serve(password="another word")
    script = tmp_path / "failed.py"
    script.write_text(textwrap.dedent(f"""
        import os, time
        from bogolang import device, netconf
        from bogolang.net import IP
        from bogolang.secret import Secret
        device._ASKED["default"] = ("tester", Secret(os.environ["MADE_UP"]), None)
        for port in ({s.port}, 1):
            try:
                netconf.netconf(device.Device(name="R1", ip=IP("127.0.0.1"), platform="junos"), port=port)
            except (PermissionError, ConnectionError):
                pass
        time.sleep(1)
        """), encoding="utf-8")
    r = subprocess.run([sys.executable, str(script)], env={**os.environ, "PYTHONPATH": str(PROJECT), "MADE_UP": PW},
                       capture_output=True, text=True, timeout=60)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


# --- replay and save ---------------------------------------------------------------------------

def saved(root: Path, texts: dict[str, str], hello_text: str = B10 + "\n") -> Path:
    folder = root / "R1" / "netconf"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in {"hello.txt": hello_text, **texts}.items():
        (folder / name).write_bytes(text.encode("utf-8"))
    return folder


def replayed() -> NetconfSession:
    return netconf(Device(name="R1", ip=IP("192.0.2.1"), platform="junos"))


def test_NX143_NX145_NX147_NX149_save_then_replay(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  store: list[str]) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    s = serve()
    texts = {"get": f"<data>\r\n{D1}\n</data>", "get-config": err()}
    says(s, lambda t: texts["get-config" if "get-config" in t else "get"])

    def run() -> tuple[object, ...]:
        with netconf(to(s), port=s.port) as n:
            text = n.get().text
            error = str(pytest.raises(RuntimeError, n.get_config).value)
        found = (n.capabilities, text, error, rows())
        device._RECORD.clear()
        return found

    live = run()
    folder = tmp_path / "R1" / "netconf"
    assert sorted(f.name for f in folder.iterdir()) == ["get_all_da39a3ee.xml", "get_config_all_da39a3ee.xml", "hello.txt"]
    assert (folder / "hello.txt").read_bytes() == ("\n".join(H1) + "\n").encode()
    assert (folder / "get_all_da39a3ee.xml").read_bytes() == answer(texts["get"]).encode()
    store.clear()
    device._ASKED.clear()
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.setenv("BOGO_STRICT_HOST_KEYS", "1")
    with monkeypatch.context() as m:
        m.setitem(sys.modules, "paramiko", None)
        m.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("a socket"))
        m.setattr(threading.Thread, "start", lambda self: pytest.fail("a thread"))
        assert run() == live
    assert store == []


def test_NX146_what_a_replay_lacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    folder = tmp_path / "R1" / "netconf"
    text = f"Replay mode has no saved NETCONF hello of R1. The file needed is {folder / 'hello.txt'}."
    assert fails(RuntimeError, replayed) == text and rows() == [("netconf", False, text)]
    for bad in ("", "\r\n\n", "urn:example:x\n"):
        saved(tmp_path, {}, bad)
        assert fails(RuntimeError, replayed) == (
            f"The saved answer {folder / 'hello.txt'} cannot be used: it is not a saved hello. Save it again with "
            "--save-replay.")
    saved(tmp_path, {}, f"{B10}\r\n\r\nurn:example:x\r\n")
    device._RECORD.clear()
    with replayed() as n:
        assert n.capabilities == [B10, "urn:example:x"]
        for _ in range(2):
            assert fails(RuntimeError, n.get_config) == (
                f"Replay mode has no saved answer for {CFG} on R1. The file needed is "
                f"{folder / 'get_config_all_da39a3ee.xml'}.")
    assert [r[:2] for r in rows()] == [("netconf", True)] + [("netconf get-config running", False)] * 2
    assert fails_nothing_new(n.get).startswith("The NETCONF session to R1 is closed.")


def test_NX150_bogo_test_contacts_nothing(tmp_path: Path) -> None:
    file = tmp_path / "test_nc.bogo"
    file.write_text(code("""\
        edition 2027
        class TestNc:
            def test_read(self) -> None:
                with netconf(Device(name="R1", ip=192.0.2.1, platform="junos")) as nc:
                    print(nc.get().text)
        """), encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "bogolang", "test", file.name], cwd=tmp_path, capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 1 and "Replay mode has no saved NETCONF hello of R1." in r.stdout + r.stderr, r


def test_NX144_a_cut_answer_is_not_saved(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    s = serve()
    says(s, "<ok/>")
    pytest.raises(RuntimeError, opened(s).get)
    assert [f.name for f in (tmp_path / "R1" / "netconf").iterdir()] == ["hello.txt"]


def test_an_answer_that_cannot_be_written(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The error of the system as it is, as ssh gives it. The session ends, with a failed row."""
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    s = serve()
    n = opened(s)
    (tmp_path / "R1" / "netconf" / "get_all_da39a3ee.xml").mkdir()  # a folder stands where the file goes
    with pytest.raises(OSError) as e:
        n.get()
    assert rows()[-1] == ("netconf get", False, str(e.value))
    closed_after(s, n)


# --- the review of the code (DESIGN.md 91.21 section 25, 2026-12-23) ----------------------------

def raising(e: BaseException) -> Callable[..., Any]:
    def no(*a: Any, **kw: Any) -> Any:
        raise e
    return no


def broken(severity: str, said: str) -> str:
    return err(severity=severity, message=f"bad {said} here") + ("<data/>" if severity == "warning" else "")


def test_R1_a_hello_that_cannot_be_written_has_its_row(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    (tmp_path / "file").write_text("x")
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path / "file"))
    with pytest.raises(OSError) as e:
        opened(s)
    assert rows() == [("netconf", False, str(e.value))] and s.seen_end() and ended()


def test_R2_not_enough_memory_for_a_saved_hello(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved(tmp_path, {})
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.setattr(nc, "_bytes", raising(MemoryError()))
    text = fails(RuntimeError, replayed)
    assert text == "R1 (192.0.2.1, port 830): this computer has not enough memory for its NETCONF hello. Nothing was read."
    assert rows() == [("netconf", False, text)]


@pytest.mark.parametrize("password, said", [("my secret", "my\nsecret"), ("secret", "sec\x7fret"), ("secret", "se\ncret"),
                                            ("a&b", "a&#38;\u00a0b"), ("my secret", "mysecret")])
@pytest.mark.parametrize("severity", ["error", "warning"])
def test_R3_a_password_that_the_device_breaks_is_not_saved(severity: str, password: str, said: str, serve: Any,
                                                           tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    LOGINS["default"] = password
    s = serve(password=password)
    says(s, broken(severity, said))
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    with opened(s) as n:
        if severity == "warning":
            n.get()
        else:
            assert password not in str(pytest.raises(RuntimeError, n.get).value)
    assert [f.name for f in (tmp_path / "R1" / "netconf").iterdir()] == ["hello.txt"]
    assert (f"warning: the answer of R1 to {GET} was not saved: it repeats a password that could not be hidden.\n"
            in capsys.readouterr().err)


@pytest.mark.parametrize("text", ["<a>x<b/>y\nz</a>", '<a x="x y&#9;z"/>', "<a><!--x\ny z--></a>", "<a>x<!-- -->y z</a>"])
def test_R3_the_places_where_a_broken_password_is_looked_for(text: str) -> None:
    assert nc._hidden(text, ["xyz"], lambda: False) is None
    assert nc._hidden(text, ["xyw"], lambda: False) == text


def test_R3_a_password_of_spaces_only_stops_no_other_answer() -> None:
    assert nc._holds(["a word"], [" "]) and not nc._holds(["word"], [" "])


def test_R4_not_enough_memory_while_a_saved_error_is_hidden(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    """The refusal of the device is kept (NM16), nothing is saved (NM50), and the session stays open."""
    s = serve()
    says(s, err())
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    with opened(s) as n:
        with monkeypatch.context() as m:
            m.setattr(nc, "_hidden", raising(MemoryError()))
            text = fails(RuntimeError, n.get)
        assert text == f"R1 refused {GET}: invalid-value (application), No such thing, at /a/b."
        assert rows()[-1] == ("netconf get", False, text)
        assert [f.name for f in (tmp_path / "R1" / "netconf").iterdir()] == ["hello.txt"]
        assert capsys.readouterr().err == (
            f"warning: the answer of R1 to {GET} was not saved: this computer had not enough memory.\n")
        assert fails(RuntimeError, n.get) == text
    assert (tmp_path / "R1" / "netconf" / "get_all_da39a3ee.xml").exists()


class Watched:
    """The socket of a line, with what is asked of it written down."""

    def __init__(self, sock: Any, fault: BaseException | None = None) -> None:
        self.sock, self.fault, self.seen = sock, fault, []  # type: Any, BaseException | None, list[str]

    def shutdown(self, how: int) -> None:
        self.seen.append("shutdown")
        if self.fault is not None:
            raise self.fault
        self.sock.shutdown(how)

    def close(self) -> None:
        self.seen.append("close")
        self.sock.close()


@pytest.mark.parametrize("fault", [None, OSError("gone"), KeyboardInterrupt()], ids=["none", "error", "stop"])
def test_R5_the_line_is_shut_and_then_always_closed(fault: BaseException | None, serve: Any) -> None:
    n = opened(serve())
    assert n._link is not None
    n._link._socket = sock = Watched(n._link._socket, fault)  # type: ignore[assignment]
    if isinstance(fault, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            n._end()
    else:
        n._end()
    assert sock.seen == ["shutdown", "close"] and sock.sock.fileno() == -1


def test_R5_a_stop_at_the_start_of_a_close(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = serve()
    n = opened(s)
    with monkeypatch.context() as m:
        m.setattr(nc.clock, "now_utc", stop)
        with pytest.raises(KeyboardInterrupt), n:
            pass
    assert s.ops() == []
    closed_after(s, n)


def test_R6_a_parser_that_is_out_of_memory(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The parser of the standard library says it as a ParseError with code 1. Put in by hand."""
    import xml.etree.ElementTree as ET

    class Full(ET.XMLParser):
        def feed(self, data: Any, /) -> None:
            e = ET.ParseError("out of memory: line 1, column 0")
            e.code = 1
            raise e

    s = serve()
    n = opened(s)
    monkeypatch.setattr(nc.ET, "XMLParser", Full)
    assert fails(RuntimeError, n.get) == (
        f"R1: this computer has not enough memory for the answer to {GET}. The session is closed. Ask for a smaller part.")
    closed_after(s, n)


def test_R7_an_end_with_no_chunk_is_told_at_once(serve: Any) -> None:
    s = serve(reply=lambda t, mid: b"\n##")  # and the line stays open
    n = opened(s, timeout=Duration(5, "s"))
    assert "cannot be used: its frames are damaged." in fails(RuntimeError, n.get)
    closed_after(s, n)


@pytest.mark.parametrize("raw", [b"\n#5\nhello\n#0\n", b"\n#0\n"])
def test_NX81_a_header_of_0_is_never_the_end(raw: bytes) -> None:
    with pytest.raises(nc._Bad):
        fed(raw + b"\n##\n").chunked()


def test_NX30_channel_closed_is_said_a_moment_before_the_line_ends(serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """paramiko says "Channel closed." and the line ends just after: NM42, never NM13."""
    s = serve()

    def closing(self: Any, name: str) -> None:
        threading.Timer(0.05, s.transports[0].close).start()
        raise paramiko.SSHException("Channel closed.")

    monkeypatch.setattr(paramiko.Channel, "invoke_subsystem", closing)
    assert "closed the session before its NETCONF hello" in refused_opening(ConnectionError, lambda: opened(s))


@pytest.mark.parametrize("value", ["0", "", "true"])
def test_only_1_makes_a_session_strict(value: str, serve: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """There is no file of known keys: a strict session would be refused."""
    monkeypatch.setenv("BOGO_STRICT_HOST_KEYS", value)
    opened(serve()).close()


def test_NX180_a_channel_closed_with_no_end_of_file(serve: Any) -> None:
    """The device closes the channel only, and keeps the line: NM45, and nothing is written."""
    s = serve()
    n = opened(s)
    t = s.transports[0]
    m = paramiko.Message()
    m.add_byte(paramiko.common.cMSG_CHANNEL_CLOSE)
    m.add_int(next(iter(t._channels.values())).remote_chanid)
    t._send_user_message(m)
    assert n._link is not None
    c, end = n._link._channel, time.monotonic() + 5
    while not c.closed and time.monotonic() < end:
        time.sleep(0.02)
    assert c.closed and not c.eof_received
    got = len(s.got)
    assert "was not sent" in fails(ConnectionError, n.get) and len(s.got) == got


def test_NX194_a_password_in_the_text_after_an_element() -> None:
    assert nc._hidden("<a><b/>x&#38;y</a>", ["x&y"], lambda: False) is None


def test_the_limits_of_bogolang_speak_first(serve: Any) -> None:
    n = opened(serve())
    assert n._link is not None
    t = n._link._transport
    assert t.handshake_timeout > nc._KEX_WAIT and t.auth_timeout > nc._LOGIN_WAIT


@pytest.mark.parametrize("key, case", [(EC2, "changed"), (RSA, "other type")], ids=["changed", "other type"])
def test_NX51_the_key_of_the_jump_host_is_refused(key: Any, case: str, jumped: Any, strict: None) -> None:
    """A strict project checks the jump host too: no login is sent to it, and the device is never asked for."""
    j, dev, call = jumped("127.0.0.1")
    known_hosts(line(f"[{DEV}]:830", EC), line(f"[127.0.0.1]:{j.port}", key))
    assert "J1" in key_refused(call, case)
    assert j.logins == [] and j.targets == [] and dev.logins == []
