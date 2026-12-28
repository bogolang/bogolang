"""Part 3 of 0.3.0, step 3a (DESIGN.md 90.45): strict host keys, the option `strict` of `ssh`.
Independent tests.

Written from the contract (90.45 sections 3, 4, 5, 8, 9 and 10.1 to 10.7) by a worker that did not
read the code. Step 3b (the project rule, section 6) is not tested here.

Every connection goes to 127.0.0.1: small SSH servers made here with paramiko's public server side,
on ports the system gives. A guard refuses (and records) any other connection, so the reader rules of
section 4 for other addresses are seen by what the opening does after the file is read:
- `two keys` (refused from the file alone): both lines were read and named the host;
- `unknown` (refused from the file alone): no line named the host;
- "contacted" (the guard saw a connection attempt to the device): exactly one key was known.
HOME and USERPROFILE point to a temporary folder; the login store is a fake `keyring` module.
Keys are made at run time and never written into the repository.

Where the contract can be read two ways, the test takes one reading and says so in a comment
marked READING.
"""
from __future__ import annotations

import base64
import io
import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import types
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import paramiko
import pytest
from conftest import PROJECT, in_main, make_build, run_prog, show

from bogolang import device
from bogolang.device import Device, ssh
from bogolang.net import IP
from bogolang.secret import Secret

# =============================================================================================
# Private names the contract allows (90.45 10.7), and only these
# =============================================================================================

SEAM = "_SSH_PORT"  # 90.45 9.4 and 10.7: the one port seam, `device._SSH_PORT`
ASKED = "_ASKED"  # 90.45 10.2 and 10.7: the logins asked in this run, reset by each test
# The fake `keyring` in `sys.modules` (90.45 10.2 and 10.7) is `fake_store` below.

CASES = {"unknown", "changed", "other type", "revoked", "two keys", "no key"}
A = "192.0.2.11"  # the device of the reader tests and the device behind the jump (90.45 10.4)

# =============================================================================================
# Keys, made at run time
# =============================================================================================


@cache
def _key(name: str) -> paramiko.PKey:
    """Server keys by a short label. Same label, same key, in one run."""
    kind = name.rstrip("0123456789")
    if kind == "ed":
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519

        pem = ed25519.Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption())
        return paramiko.Ed25519Key(file_obj=io.StringIO(pem.decode()))
    if kind == "ec":
        return paramiko.ECDSAKey.generate()
    if kind == "ecb":
        return paramiko.ECDSAKey.generate(bits=384)
    if kind == "rsa":
        return paramiko.RSAKey.generate(2048)
    raise AssertionError(name)


def pub(name: str) -> str:
    """`TYPE BASE64` of a key, as a line of known_hosts writes it."""
    k = _key(name)
    return f"{k.get_name()} {k.get_base64()}"


def fp(name: str) -> str:
    return str(_key(name).fingerprint)


def typ(name: str) -> str:
    return str(_key(name).get_name())


def hashed(text: str) -> str:
    return str(paramiko.HostKeys.hash_host(text))


# =============================================================================================
# Guards (90.45 10.1, 10.2)
# =============================================================================================


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """HOME and USERPROFILE in a temporary folder: no test can read the machine's own known_hosts."""
    h = tmp_path / "home"
    (h / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_STRICT_HOST_KEYS", raising=False)  # step 3b: no rule in these tests
    assert Path.home() == h
    return h


ATTEMPTS: list[tuple[Any, ...]] = []
OUR_PORTS: set[int] = set()  # the ports of the test servers of this file: the only ones a test may reach


@pytest.fixture(autouse=True)
def only_127(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[Any, ...]]]:
    """Any socket connection that is not to a test server of this file on 127.0.0.1 is refused, and
    recorded (so a forgotten port seam can never reach a real service of this machine, such as port 22)."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    ATTEMPTS.clear()

    def allowed(address: Any) -> bool:
        return isinstance(address, tuple) and address[0] == "127.0.0.1" and address[1] in OUR_PORTS

    def connect(self: socket.socket, address: Any) -> None:
        if not allowed(address):
            ATTEMPTS.append(tuple(address) if isinstance(address, tuple) else (address,))
            raise ConnectionRefusedError(111, "refused by the test guard: tests contact 127.0.0.1 only")
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not allowed(address):
            ATTEMPTS.append(tuple(address) if isinstance(address, tuple) else (address,))
            return 111
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    yield ATTEMPTS
    ATTEMPTS.clear()


class Store:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}
        self.reads: list[tuple[str, str]] = []


@pytest.fixture(autouse=True)
def fake_store(monkeypatch: pytest.MonkeyPatch) -> Store:
    """The fake `keyring` (as tests/test_device.py does), with a login for profile `default`, and a
    count of the reads. Never the store of the machine."""
    st = Store()
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")

    class KeyringError(Exception):
        pass

    def get_password(service: str, name: str) -> str | None:
        st.reads.append((service, name))
        return st.data.get((service, name))

    def set_password(service: str, name: str, value: str) -> None:
        st.data[(service, name)] = value

    def delete_password(service: str, name: str) -> None:
        del st.data[(service, name)]

    setattr(errors, "KeyringError", KeyringError)
    for k, v in {"get_password": get_password, "set_password": set_password,
                 "delete_password": delete_password, "errors": errors}.items():
        setattr(kr, k, v)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(device, ASKED, {})
    monkeypatch.setattr(sys, "stdin", io.StringIO())  # no keyboard: a login is never asked
    device.store_login("default", "tester", Secret("pw-example"), None)
    st.reads.clear()
    monkeypatch.setattr(device, ASKED, {})
    return st


def set_port(monkeypatch: pytest.MonkeyPatch, port: int) -> None:
    monkeypatch.setattr(device, SEAM, port, raising=False)


# =============================================================================================
# A small SSH server on 127.0.0.1 (90.45 10.3, 10.4)
# =============================================================================================


class _Iface(paramiko.ServerInterface):
    def __init__(self, srv: SSHServer) -> None:
        self.srv = srv

    def get_allowed_auths(self, username: str) -> str:
        return "password,publickey,keyboard-interactive"

    def _auth(self) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_SUCCESSFUL if self.srv.accept_login else paramiko.AUTH_FAILED

    def check_auth_none(self, username: str) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_FAILED

    def check_auth_password(self, username: str, password: str) -> int:
        return self._auth()  # the password is never kept

    def check_auth_publickey(self, username: str, key: paramiko.PKey) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_FAILED

    def check_auth_interactive(self, username: str, submethods: str) -> int:
        self.srv.auths += 1
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid: int, origin: Any, destination: Any) -> int:
        if self.srv.behind is None:
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        self.srv.targets.append((str(destination[0]), int(destination[1])))
        return paramiko.OPEN_SUCCEEDED


class _JumpEnd:
    """The jump host's end of a forwarded channel, used as the socket of the device server behind it.
    When the client closes the device session, the device server's thread wakes on the end of the
    channel and closes it: that writes a close message on the jump host's connection. When the client
    has already closed that connection too, the write fails, and paramiko raises EOFError in the
    server's own thread. A real jump host drops that message, since nobody is left to read it."""

    def __init__(self, chan: paramiko.Channel) -> None:
        self._chan = chan

    def __getattr__(self, name: str) -> Any:
        return getattr(self._chan, name)

    def close(self) -> None:
        try:
            self._chan.close()
        except EOFError:
            pass  # the client has left the jump host


class SSHServer:
    """Holds host keys, counts TCP connections and authentication requests. Refuses every login
    unless `accept_login` (the jump). With `behind`, it accepts `direct-tcpip` and runs that server
    over the channel, inside this process: the target is data only, never contacted."""

    def __init__(self, keys: list[str], *, accept_login: bool = False, disabled: dict[str, list[str]] | None = None,
                 behind: SSHServer | None = None, listen: bool = True) -> None:
        self.keys = [_key(k) for k in keys]
        self.accept_login = accept_login
        self.disabled = disabled
        self.behind = behind
        self.connections = 0
        self.auths = 0
        self.targets: list[tuple[str, int]] = []
        self._stop = threading.Event()
        self._transports: list[paramiko.Transport] = []
        self._threads: list[threading.Thread] = []
        self.port = 0
        self._lsock: socket.socket | None = None
        if listen:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            s.listen(16)
            s.settimeout(0.1)
            self._lsock = s
            self.port = s.getsockname()[1]
            OUR_PORTS.add(self.port)
            self._spawn(self._loop)

    def _spawn(self, fn: Any, *args: Any) -> None:
        t = threading.Thread(target=fn, args=args, daemon=True)
        self._threads.append(t)
        t.start()

    def _loop(self) -> None:
        assert self._lsock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._lsock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.connections += 1
            self._spawn(self.serve, conn)

    def serve(self, sock: Any) -> None:
        try:
            t = paramiko.Transport(sock, disabled_algorithms=self.disabled)
            for k in self.keys:
                t.add_server_key(k)
            self._transports.append(t)
            t.start_server(server=_Iface(self))
        except Exception:
            return
        while not self._stop.is_set() and t.is_active():
            try:
                chan = t.accept(0.2)
            except Exception:
                return
            if chan is not None and self.behind is not None:
                self._spawn(self.behind.serve, _JumpEnd(chan))

    def stop(self) -> None:
        self._stop.set()
        if self._lsock is not None:
            self._lsock.close()
            OUR_PORTS.discard(self.port)
        if self.behind is not None:
            self.behind.stop()
        for t in list(self._transports):
            try:
                t.close()
            except Exception:
                pass
        for th in self._threads:
            th.join(timeout=5)


@pytest.fixture
def servers() -> Iterator[list[SSHServer]]:
    made: list[SSHServer] = []
    yield made
    for s in made:
        s.stop()


NO_SSH_RSA = {"keys": ["ssh-rsa"]}  # a server that refuses the ssh-rsa signature, as OpenSSH 8.8 does


def server(servers: list[SSHServer], keys: list[str], **kw: Any) -> SSHServer:
    s = SSHServer(keys, **kw)
    servers.append(s)
    return s


def jump_pair(servers: list[SSHServer], jump_keys: list[str], dev_keys: list[str],
              jump_disabled: dict[str, list[str]] | None = None,
              dev_disabled: dict[str, list[str]] | None = None) -> tuple[SSHServer, SSHServer]:
    dev = SSHServer(dev_keys, listen=False, disabled=dev_disabled)
    jmp = SSHServer(jump_keys, accept_login=True, behind=dev, disabled=jump_disabled)
    servers.append(jmp)
    return jmp, dev


# =============================================================================================
# The file and the sentences (90.45 4.1, 5.7)
# =============================================================================================


def kh() -> Path:
    return Path.home() / ".ssh" / "known_hosts"


def F() -> str:
    return str(kh())


def write_kh(*lines: str | bytes, raw: bytes | None = None) -> None:
    if raw is None:
        raw = b"".join((x if isinstance(x, bytes) else x.encode()) + b"\n" for x in lines)
    kh().write_bytes(raw)


def at(port: int, addr: str = "127.0.0.1") -> str:
    """The name of a host in known_hosts (4.4): plain at 22, [ADDRESS]:PORT otherwise."""
    return addr if port == 22 else f"[{addr}]:{port}"


def where(name: str, addr: str, port: int, via: str | None = None, jump: bool = False) -> str:
    if jump:
        return f"the jump host {name} ({addr}, port {port})"
    if via:
        return f"{name} ({addr}, port {port}, through {via})"
    return f"{name} ({addr}, port {port})"


def cap(s: str) -> str:
    return s[0].upper() + s[1:]


def to_know(addr: str, port: int, via_addr: str | None = None) -> str:
    if via_addr is None:
        return f"ssh {addr}" if port == 22 else f"ssh -p {port} {addr}"
    j = f"[{via_addr}]" if ":" in via_addr else via_addr
    return f"ssh -J {j} {addr}" if port == 22 else f"ssh -J {j}:{port} -p {port} {addr}"


def remove(addr: str, port: int) -> str:
    return f"ssh-keygen -R {addr}" if port == 22 else f'ssh-keygen -R "[{addr}]:{port}"'


def s_unknown(w: str, tk: str, middle: str | None = None) -> str:
    mid = middle if middle is not None else f"Known keys are read from {F()} only."
    return (f"The host key of {w} is not known, and this session checks host keys. Nothing was sent to it. "
            f"{mid} To make its key known, connect once with OpenSSH from this computer, check the "
            f"fingerprint it shows with the owner of the device, and answer yes: {tk}")


def s_changed(w: str, t: str, f1: str, n: int, f2: str, rm: str, tk: str) -> str:
    return (f"The host key of {w} has changed: it offered the {t} key {f1}, and {F()}, line {n}, holds {f2} "
            f"for it. No login was sent to it. The device or its key may have been replaced, or another "
            f"machine answers in its place. Check with the owner of the device. If the new key is right, "
            f"remove the old one with {rm}, then make the new one known: {tk}")


def s_other_nokey(w: str, known: str, n: int, rm: str, tk: str) -> str:
    return (f"{cap(w)} offers no host key of the types known for it in {F()} ({known}, line {n}). No login "
            f"was sent to it. Check with the owner of the device. If its key was replaced by one of another "
            f"type, remove the old ones with {rm}, then make the new one known: {tk}")


def s_other_key(w: str, t: str, f1: str, known: str, n: int, rm: str, tk: str) -> str:
    return (f"The host key of {w} is of a type not known for it: it offered the {t} key {f1}, and {F()} "
            f"holds only {known} keys for it (line {n}). No login was sent to it. Check with the owner of "
            f"the device. If its key was replaced by one of another type, remove the old ones with {rm}, "
            f"then make the new one known: {tk}")


def s_revoked(w: str, n: int, t: str, f1: str) -> str:
    return (f"The host key of {w} is revoked in {F()}, line {n}: it offered the {t} key {f1}. No login was "
            f"sent to it. Check with the owner of the device.")


def s_two(w: str, t: str, n: int, m: int, rm: str, tk: str) -> str:
    return (f"{F()} holds two different {t} keys for {w} (lines {n} and {m}), and Bogolang cannot tell "
            f"which is right. Nothing was sent to it. Remove the wrong line with an editor, or both with "
            f"{rm} and make the right key known again: {tk}")


def s_nokey(name: str, addr: str, platform: str) -> str:
    return (f"{name} ({addr}) uses the platform {platform}, which runs over Telnet or a serial line and has "
            f"no host key, and this session checks host keys. Nothing was sent to it. Use an SSH platform "
            f"for it.")


# =============================================================================================
# Helpers to open and classify
# =============================================================================================


def HKE() -> type[Exception]:
    cls = getattr(device, "HostKeyError", None)
    assert isinstance(cls, type), "bogolang.device.HostKeyError does not exist"
    return cls


def refused(d: Device, via: Device | None = None, **kw: Any) -> Any:
    """Open strict; it must raise a HostKeyError, which is returned."""
    try:
        s = ssh(d, via=via, strict=True, **kw)  # type: ignore[call-arg]
    except Exception as e:
        assert isinstance(e, HKE()), f"expected a HostKeyError, got {type(e).__name__}: {e}"
        return e
    s.close()
    raise AssertionError("the strict session opened")


def login_attempted(d: Device, via: Device | None = None, strict: bool = True) -> Exception:
    """Open; the key check must let it through, so the test server refuses the login: today's
    PermissionError (90.45 10.3)."""
    with pytest.raises(Exception) as ei:
        ssh(d, via=via, strict=strict)  # type: ignore[call-arg]
    e = ei.value
    cls = getattr(device, "HostKeyError", None)
    assert not (isinstance(cls, type) and isinstance(e, cls)), f"refused by the key check: {e}"
    assert isinstance(e, PermissionError), f"expected the refused login, got {type(e).__name__}: {e}"
    return e


def outcome(d: Device) -> tuple[str, Exception | None]:
    """For the reader tests (no server): the case of a HostKeyError, 'contacted' when the guard saw a
    connection attempt (one key was known), or 'other'."""
    ATTEMPTS.clear()
    try:
        s = ssh(d, strict=True)  # type: ignore[call-arg]
    except Exception as e:
        cls = getattr(device, "HostKeyError", None)
        if isinstance(cls, type) and isinstance(e, cls):
            assert not ATTEMPTS, "a HostKeyError decided from the file, but a connection was attempted"
            return str(getattr(e, "case", "?")), e
        if ATTEMPTS:
            return "contacted", e
        return "other", e
    s.close()
    return "opened", None


def rows_since(n: int) -> list[Any]:
    return list(device.record())[n:]


def dev(name: str = "R1", ip: str = "127.0.0.1", **kw: Any) -> Device:
    return Device(name=name, ip=IP(ip), **kw)


# =============================================================================================
# 1. The option itself (3.1, 3.2, 3.4)
# =============================================================================================


def test_signature_strict_is_the_third_parameter_default_false() -> None:
    import inspect

    params = list(inspect.signature(ssh).parameters.values())
    assert [p.name for p in params[:3]] == ["d", "via", "strict"]
    assert params[1].default is None and params[2].default is False


@pytest.mark.parametrize("value, tname", [(1, "int"), (0, "int"), ("no", "str"), (None, "NoneType"), (1.0, "float")])
def test_strict_not_a_bool_is_a_type_error(value: Any, tname: str, fake_store: Store) -> None:
    with pytest.raises(TypeError) as ei:
        ssh(dev(ip=A), strict=value)  # type: ignore[call-arg]
    assert str(ei.value) == f"ssh: strict takes True or False, not {tname}."
    assert not ATTEMPTS and not fake_store.reads


def test_strict_not_a_bool_as_third_argument() -> None:
    with pytest.raises(TypeError) as ei:
        ssh(dev(ip=A), None, "yes")  # type: ignore[call-arg]
    assert str(ei.value) == "ssh: strict takes True or False, not str."


def _replay_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "show_version.txt").write_text("Cisco IOS XE Software, Version 17.06.05\n", encoding="utf-8")
    return folder


def test_strict_not_a_bool_refused_in_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(_replay_folder(tmp_path)))
    with pytest.raises(TypeError, match=r"^ssh: strict takes True or False, not int\.$"):
        ssh(dev(ip=A), strict=1)  # type: ignore[call-arg]


def test_replay_reads_nothing_and_refuses_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  fake_store: Store) -> None:
    """8, first row: under --replay nothing is contacted, the file is not read, no case is raised."""
    monkeypatch.setenv("BOGO_REPLAY", str(_replay_folder(tmp_path)))
    assert not kh().exists()  # no known key at all: a live strict session would be `unknown`
    with ssh(dev(ip=A), strict=True) as s:  # type: ignore[call-arg]
        assert "17.06.05" in s.show("version").text
    kh().mkdir()  # an unreadable file: still nothing
    with ssh(dev(ip=A), strict=True) as s:  # type: ignore[call-arg]
        assert "17.06.05" in s.show("version").text
    assert not ATTEMPTS and not fake_store.reads


def test_serial_has_no_strict_parameter() -> None:
    import inspect

    assert "strict" not in inspect.signature(device.serial).parameters


def test_host_key_error_is_a_connection_error_and_a_built_in() -> None:
    cls = HKE()
    assert issubclass(cls, ConnectionError)
    assert "HostKeyError" in getattr(device, "__all__", [])
    from bogolang import prelude

    # READING: 9.6 "in the prelude": the prelude module holds the name (as an attribute or in __all__).
    assert hasattr(prelude, "HostKeyError") or "HostKeyError" in getattr(prelude, "__all__", [])


# =============================================================================================
# 2. Not strict: as 0.2.0 (3.1, 9.4, 10.5 fake ConnectHandler)
# =============================================================================================

STRICT_ARGS = {"port", "disabled_algorithms", "ssh_strict", "system_host_keys", "alt_host_keys", "alt_key_file"}


class _Stop(Exception):
    pass


@pytest.fixture
def fake_connect(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """netmiko's public ConnectHandler replaced: it records its arguments (and the content of
    alt_key_file while it exists), then fails like an unreachable host."""
    import netmiko
    import netmiko.ssh_dispatcher

    dispatcher = sys.modules["netmiko.ssh_dispatcher"]  # `netmiko.ssh_dispatcher` is also a function name

    calls: list[dict[str, Any]] = []

    def handler(*a: Any, **k: Any) -> Any:
        k = dict(k)
        f = k.get("alt_key_file")
        if f:
            k["__file_text__"] = Path(f).read_text(encoding="utf-8") if Path(f).is_file() else None
        calls.append(k)
        raise OSError("stopped by the test")

    monkeypatch.setattr(netmiko, "ConnectHandler", handler)
    monkeypatch.setattr(dispatcher, "ConnectHandler", handler)
    return calls


def _open_quietly(d: Device, **kw: Any) -> None:
    try:
        s = ssh(d, **kw)  # type: ignore[call-arg]
    except Exception:
        return
    s.close()


@pytest.mark.parametrize("seam", [22, 2323])
def test_telnet_not_strict_gets_no_port(seam: int, monkeypatch: pytest.MonkeyPatch,
                                        fake_connect: list[dict[str, Any]]) -> None:
    set_port(monkeypatch, seam)
    _open_quietly(dev(ip=A, platform="netmiko:cisco_ios_telnet"))
    (call,) = fake_connect
    assert not (STRICT_ARGS & set(call)), sorted(STRICT_ARGS & set(call))
    assert call["device_type"] == "cisco_ios_telnet" and call["host"] == A


def test_not_strict_gets_the_arguments_of_0_2_0(monkeypatch: pytest.MonkeyPatch,
                                                fake_connect: list[dict[str, Any]]) -> None:
    set_port(monkeypatch, 22)
    _open_quietly(dev(ip=A))
    _open_quietly(dev(ip=A), strict=False)
    assert len(fake_connect) == 2
    for call in fake_connect:
        assert not (STRICT_ARGS & set(call)), sorted(STRICT_ARGS & set(call))
        # 90.45 section 2: the arguments of 0.2.0
        assert {"username", "password", "allow_auto_change", "device_type", "host"} <= set(call)
        assert call["allow_auto_change"] is False and call["host"] == A


def test_not_strict_ssh_platform_gets_the_seam_port(monkeypatch: pytest.MonkeyPatch,
                                                    fake_connect: list[dict[str, Any]]) -> None:
    """9.4: netmiko gets port=_SSH_PORT when the seam is not 22 and the driver runs over SSH."""
    set_port(monkeypatch, 2323)
    _open_quietly(dev(ip=A))
    (call,) = fake_connect
    assert call.get("port") == 2323
    assert "disabled_algorithms" not in call or call["disabled_algorithms"] is None


def test_strict_hands_the_package_a_private_copy_of_the_host_keys(monkeypatch: pytest.MonkeyPatch,
                                                                  fake_connect: list[dict[str, Any]]) -> None:
    """9.2 (decisions 6 and 12). READING: 9.2 is written "for the builder", but what the package is
    handed is observable at its public ConnectHandler: ssh_strict, alt_host_keys, a file F that holds
    only the known keys of that host under the name the package looks up, outside ~/.ssh, removed when
    the opening ends; and disabled_algorithms that leaves only the known types."""
    set_port(monkeypatch, 2222)
    write_kh(f"[{A}]:2222 {pub('ed1')}", f"198.51.100.7 {pub('ec1')}", f"[{A}]:2222 {pub('ed1')} again")
    _open_quietly(dev(ip=A), strict=True)
    (call,) = fake_connect
    assert call.get("ssh_strict") is True and call.get("alt_host_keys") is True
    assert call.get("system_host_keys") in (None, False)
    f = Path(call["alt_key_file"])
    assert kh().parent not in f.parents
    text = call["__file_text__"]
    assert text is not None
    lines = [ln.split() for ln in text.splitlines() if ln.strip()]
    assert {(ln[0], ln[1], ln[2]) for ln in lines} == {(f"[{A}]:2222", "ssh-ed25519", _key("ed1").get_base64())}
    assert not f.exists() and not f.parent.exists()
    keys = call["disabled_algorithms"]["keys"]
    assert "ssh-ed25519" not in keys
    assert {"ecdsa-sha2-nistp256", "rsa-sha2-512", "rsa-sha2-256", "ssh-rsa"} <= set(keys)
    assert call.get("port") == 2222


def test_strict_rsa_known_offers_the_three_rsa_algorithms(monkeypatch: pytest.MonkeyPatch,
                                                          fake_connect: list[dict[str, Any]]) -> None:
    set_port(monkeypatch, 22)
    write_kh(f"{A} {pub('rsa1')}")
    _open_quietly(dev(ip=A), strict=True)
    (call,) = fake_connect
    keys = set(call["disabled_algorithms"]["keys"])
    assert not ({"rsa-sha2-512", "rsa-sha2-256", "ssh-rsa"} & keys)
    assert "ssh-ed25519" in keys
    assert "port" not in call  # seam at 22


# =============================================================================================
# 3. The cases against a real test server, direct (3.3, 5)
# =============================================================================================


def test_not_strict_unknown_key_is_accepted_as_today(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    """Passes before the code too: it is today's behaviour, which must stay."""
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    with pytest.raises(PermissionError):
        ssh(dev())
    assert srv.auths >= 1


def test_known_key_lets_the_login_through(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch,
                                          fake_store: Store) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('ed1')}")
    login_attempted(dev())
    assert srv.connections == 1 and srv.auths >= 1 and fake_store.reads


def test_known_key_among_several_of_the_server(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["rsa1", "ed1", "ec1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('ec1')}")
    login_attempted(dev())


def test_unknown_nothing_sent_no_login_read(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch,
                                            fake_store: Store) -> None:
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"198.51.100.7 {pub('ed1')}", f"[127.0.0.1]:{p + 1 if p < 65535 else p - 1} {pub('ed1')}")
    n = len(device.record())
    e = refused(dev())
    assert (e.case, e.device, e.address) == ("unknown", "R1", IP("127.0.0.1"))
    assert str(e) == s_unknown(where("R1", "127.0.0.1", p), to_know("127.0.0.1", p))
    assert srv.connections == 0 and srv.auths == 0
    assert fake_store.reads == [] and getattr(device, ASKED) == {}
    (row,) = rows_since(n)
    assert (row.device, row.command, row.ok, row.error) == ("R1", "ssh", False, str(e))


def test_unknown_file_missing(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    assert not kh().exists()
    e = refused(dev())
    assert e.case == "unknown"
    assert str(e) == s_unknown(where("R1", "127.0.0.1", srv.port), to_know("127.0.0.1", srv.port),
                               f"There is no file {F()}, so no key is known.")
    assert srv.connections == 0


def test_unknown_file_unreadable(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    kh().mkdir()  # a folder where the file should be: it cannot be read as a file
    try:
        open(kh(), "rb").close()
        pytest.skip("this system opens a folder as a file")
    except OSError as err:
        reason = err.strerror
    e = refused(dev())
    assert e.case == "unknown"
    assert str(e) == s_unknown(where("R1", "127.0.0.1", srv.port), to_know("127.0.0.1", srv.port),
                               f"{F()} could not be read ({reason}), so no key is known.")
    assert srv.connections == 0


@pytest.mark.parametrize("server_key, file_key", [("ed1", "ed2"), ("ec1", "ec2")])
def test_changed(server_key: str, file_key: str, servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch,
                 fake_store: Store) -> None:
    srv = server(servers, [server_key])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh("# a comment", f"198.51.100.7 {pub(server_key)}", f"{at(p)} {pub(file_key)}", f"{at(p)} {pub(file_key)}")
    n = len(device.record())
    e = refused(dev())
    assert (e.case, e.device, e.address) == ("changed", "R1", IP("127.0.0.1"))
    assert str(e) == s_changed(where("R1", "127.0.0.1", p), typ(server_key), fp(server_key), 3, fp(file_key),
                               remove("127.0.0.1", p), to_know("127.0.0.1", p))
    assert srv.connections == 1 and srv.auths == 0
    (row,) = rows_since(n)
    assert (row.command, row.ok, row.error) == ("ssh", False, str(e))


def test_other_type_host_offers_none_of_the_known_types(servers: list[SSHServer],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Decision 6: a server with Ed25519 only, the host known by RSA: IncompatiblePeer, no fingerprint."""
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh("", f"{at(p)} {pub('rsa1')}")
    e = refused(dev())
    assert e.case == "other type"
    assert str(e) == s_other_nokey(where("R1", "127.0.0.1", p), "ssh-rsa", 2, remove("127.0.0.1", p),
                                   to_know("127.0.0.1", p))
    assert fp("ed1") not in str(e)
    assert srv.auths == 0


def test_other_type_known_lists_every_type_in_file_order(servers: list[SSHServer],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ec1')}", f"{at(p)} {pub('rsa1')}", f"{at(p)} {pub('ec1')}", f"{at(p)} {pub('ecb1')}")
    e = refused(dev())
    assert e.case == "other type"
    assert str(e) == s_other_nokey(where("R1", "127.0.0.1", p),
                                   "ecdsa-sha2-nistp256, ssh-rsa and ecdsa-sha2-nistp384", 1,
                                   remove("127.0.0.1", p), to_know("127.0.0.1", p))


def test_other_type_two_known_types_joined_by_and(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('rsa1')}", f"{at(p)} {pub('ec1')}")
    e = refused(dev())
    assert str(e) == s_other_nokey(where("R1", "127.0.0.1", p), "ssh-rsa and ecdsa-sha2-nistp256", 1,
                                   remove("127.0.0.1", p), to_know("127.0.0.1", p))


def test_other_type_with_fingerprint_when_a_driver_drops_the_limit(servers: list[SSHServer],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """5.4 point 1: a key of a type not known reaches the check (a driver that replaces the limit,
    made here by a wrapper of netmiko's public ConnectHandler that drops disabled_algorithms)."""
    import netmiko
    import netmiko.ssh_dispatcher

    dispatcher = sys.modules["netmiko.ssh_dispatcher"]  # `netmiko.ssh_dispatcher` is also a function name

    real = dispatcher.ConnectHandler

    def dropping(*a: Any, **k: Any) -> Any:
        k.pop("disabled_algorithms", None)
        return real(*a, **k)

    monkeypatch.setattr(netmiko, "ConnectHandler", dropping)
    monkeypatch.setattr(dispatcher, "ConnectHandler", dropping)
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('rsa1')}")
    e = refused(dev())
    assert e.case == "other type"
    assert str(e) == s_other_key(where("R1", "127.0.0.1", p), "ssh-ed25519", fp("ed1"), "ssh-rsa", 1,
                                 remove("127.0.0.1", p), to_know("127.0.0.1", p))
    assert srv.auths == 0


def test_rsa_known_server_prefers_ed25519_and_refuses_ssh_rsa(servers: list[SSHServer],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Decision 6: only the known types are offered, so the right RSA key is taken (rsa-sha2-*)."""
    srv = server(servers, ["ed1", "rsa1"], disabled=NO_SSH_RSA)
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('rsa1')}")
    login_attempted(dev())
    assert srv.auths >= 1


def test_revoked(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed2')}", f"@revoked 203.0.113.99 {pub('ed3')}", f"@revoked * {pub('ed1')}",
             f"@revoked {at(p)} {pub('ed1')}")
    e = refused(dev())
    assert (e.case, e.device) == ("revoked", "R1")
    assert str(e) == s_revoked(where("R1", "127.0.0.1", p), 3, "ssh-ed25519", fp("ed1"))
    assert srv.auths == 0


def test_only_a_revoked_key_is_unknown_from_the_file(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('ed1')}", f"@revoked {at(srv.port)} {pub('ed1')}")
    e = refused(dev())
    assert e.case == "unknown" and srv.connections == 0


def test_revoked_line_beside_a_good_one(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"@revoked * {pub('ed2')}", f"{at(srv.port)} {pub('ed1')}", f"@revoked {at(srv.port)} {pub('rsa1')}")
    login_attempted(dev())


def test_two_keys_nothing_sent(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p)} {pub('ec1')}", f"{at(p)} {pub('ed2')}")
    e = refused(dev())
    assert e.case == "two keys"
    assert str(e) == s_two(where("R1", "127.0.0.1", p), "ssh-ed25519", 1, 3, remove("127.0.0.1", p),
                           to_know("127.0.0.1", p))
    assert srv.connections == 0 and fake_store.reads == []


def test_hashed_name_is_known(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"{hashed(at(srv.port))} {pub('ed1')}")
    login_attempted(dev())


def test_cert_authority_and_pattern_lines_skipped_file_still_read(servers: list[SSHServer],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    srv = server(servers, ["ed1"])
    p = srv.port
    set_port(monkeypatch, p)
    write_kh(f"@cert-authority * {pub('ed2')}", f"[127.0.0.*]:{p} {pub('ed2')}", f"{at(p)} {pub('ed1')}")
    login_attempted(dev())


def test_no_common_key_exchange_gives_todays_error(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    """5.4 point 3: not a HostKeyError, and no login sent."""
    srv = server(servers, ["ed1"], disabled={"kex": list(paramiko.Transport._preferred_kex)})
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('ed1')}")
    with pytest.raises(Exception) as ei:
        ssh(dev(), strict=True)  # type: ignore[call-arg]
    e = ei.value
    assert isinstance(e, (ConnectionError, TimeoutError, PermissionError)), repr(e)
    assert not isinstance(e, HKE())
    assert srv.auths == 0


@pytest.mark.parametrize("platform", ["netmiko:cisco_ios_telnet", "netmiko:cisco_ios_serial"])
def test_no_key_platform_refused_nothing_contacted(platform: str, servers: list[SSHServer],
                                                   monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('ed1')}")
    e = refused(dev(platform=platform))
    assert (e.case, e.device, e.address) == ("no key", "R1", IP("127.0.0.1"))
    # READING: PLATFORM in the sentence of 5.7 `no key` is the platform word as the Device holds it.
    assert str(e) == s_nokey("R1", "127.0.0.1", platform)
    assert srv.connections == 0 and not ATTEMPTS and fake_store.reads == []


def test_screen_shows_no_line_of_the_package(servers: list[SSHServer], tmp_path: Path, home: Path) -> None:
    """Decision 13: a refused `other type` (IncompatiblePeer) prints no line of paramiko. Run in a child
    process, since pytest's own logging handlers would hide Python's last-resort handler here."""
    srv = server(servers, ["ed1"])
    write_kh(f"{at(srv.port)} {pub('rsa1')}")
    guard = _guard_dir(tmp_path)
    script = textwrap.dedent("""\
        import sys
        from bogolang import device
        from bogolang.device import Device, ssh
        from bogolang.net import IP
        from bogolang.secret import Secret
        device._SSH_PORT = int(sys.argv[1])
        device.store_login("default", "tester", Secret("pw-example"), None)
        try:
            ssh(Device(name="R1", ip=IP("127.0.0.1")), strict=True)
        except Exception as e:
            print("ERR", type(e).__name__, getattr(e, "case", None))
        """)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(guard), str(PROJECT)]), PYTHONIOENCODING="utf-8",
               HOSTKEY_TEST_PORTS=str(srv.port))
    p = subprocess.run([sys.executable, "-c", script, str(srv.port)], env=env, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert p.stdout.strip() == "ERR HostKeyError other type", (p.stdout, p.stderr)
    assert "Exception (client)" not in p.stderr and "Traceback" not in p.stderr, p.stderr


# =============================================================================================
# 4. Through a jump host (3.3, 5.5, 5.7, 10.4): the device behind it is 192.0.2.11, never contacted
# =============================================================================================


def J() -> Device:
    return dev("J1", "127.0.0.1")


def D() -> Device:
    return dev("R1", A)


def test_jump_and_device_known_device_login_attempted(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p, A)} {pub('ec1')}")
    login_attempted(D(), via=J())
    assert jmp.connections == 1 and jmp.auths >= 1 and jmp.targets == [(A, p)] and dv.auths >= 1
    assert not ATTEMPTS


def test_jump_not_strict_as_today(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    """Passes before the code too: without strict, unknown keys are accepted for both hosts."""
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    set_port(monkeypatch, jmp.port)
    with pytest.raises(PermissionError):
        ssh(D(), via=J())
    assert jmp.targets == [(A, jmp.port)] and dv.auths >= 1


def test_jump_unknown(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch, fake_store: Store) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p, A)} {pub('ec1')}")
    n = len(device.record())
    e = refused(D(), via=J())
    assert (e.case, e.device, e.address) == ("unknown", "J1", IP("127.0.0.1"))
    assert str(e) == s_unknown(where("J1", "127.0.0.1", p, jump=True), to_know("127.0.0.1", p))
    assert jmp.connections == 0 and fake_store.reads == []
    (row,) = rows_since(n)
    assert (row.device, row.command, row.ok, row.error) == ("R1", "ssh", False, str(e))  # 5.5: the device's row


def test_both_unknown_names_the_jump_first(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, _ = jump_pair(servers, ["ed1"], ["ec1"])
    set_port(monkeypatch, jmp.port)
    write_kh(f"198.51.100.7 {pub('ed1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("unknown", "J1")


def test_device_unknown_jump_known_zero_connections(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch,
                                                    fake_store: Store) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device, e.address) == ("unknown", "R1", IP(A))
    assert str(e) == s_unknown(where("R1", A, p, via="J1"), to_know(A, p, "127.0.0.1"))
    assert jmp.connections == 0 and jmp.targets == [] and fake_store.reads == []


def test_jump_changed(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed2')}", f"{at(p, A)} {pub('ec1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("changed", "J1")
    assert str(e) == s_changed(where("J1", "127.0.0.1", p, jump=True), "ssh-ed25519", fp("ed1"), 1, fp("ed2"),
                               remove("127.0.0.1", p), to_know("127.0.0.1", p))
    assert jmp.connections == 1 and jmp.auths == 0 and jmp.targets == []


def test_device_changed_through_jump(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p, A)} {pub('ec2')}")
    e = refused(D(), via=J())
    assert (e.case, e.device, e.address) == ("changed", "R1", IP(A))
    assert str(e) == s_changed(where("R1", A, p, via="J1"), "ecdsa-sha2-nistp256", fp("ec1"), 2, fp("ec2"),
                               remove(A, p), to_know(A, p, "127.0.0.1"))
    assert jmp.targets == [(A, p)] and dv.auths == 0


def test_jump_other_type_sentence_starts_with_the_jump_host(servers: list[SSHServer],
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('rsa1')}", f"{at(p, A)} {pub('ec1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("other type", "J1")
    assert str(e).startswith("The jump host J1 (127.0.0.1, port")
    assert str(e) == s_other_nokey(where("J1", "127.0.0.1", p, jump=True), "ssh-rsa", 1, remove("127.0.0.1", p),
                                   to_know("127.0.0.1", p))
    assert jmp.auths == 0 and jmp.targets == []


def test_device_other_type_through_jump(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ed2"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p, A)} {pub('ec1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("other type", "R1")
    assert str(e) == s_other_nokey(where("R1", A, p, via="J1"), "ecdsa-sha2-nistp256", 2, remove(A, p),
                                   to_know(A, p, "127.0.0.1"))
    assert dv.auths == 0


def test_device_revoked_through_jump(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p, A)} {pub('ec2')}", f"@revoked 203.0.113.5 {pub('ec1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("revoked", "R1")
    assert str(e) == s_revoked(where("R1", A, p, via="J1"), 3, "ecdsa-sha2-nistp256", fp("ec1"))
    assert dv.auths == 0


def test_jump_revoked(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed2')}", f"{at(p, A)} {pub('ec1')}", f"@revoked * {pub('ed1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("revoked", "J1")
    assert str(e) == s_revoked(where("J1", "127.0.0.1", p, jump=True), 3, "ssh-ed25519", fp("ed1"))
    assert jmp.auths == 0 and jmp.targets == []


def test_device_two_keys_through_jump(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, _ = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p, A)} {pub('ec1')}", f"{at(p, A)} {pub('ec2')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("two keys", "R1")
    assert str(e) == s_two(where("R1", A, p, via="J1"), "ecdsa-sha2-nistp256", 2, 3, remove(A, p),
                           to_know(A, p, "127.0.0.1"))
    assert jmp.connections == 0


def test_jump_two_keys(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, _ = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p)} {pub('ed2')}", f"{at(p, A)} {pub('ec1')}")
    e = refused(D(), via=J())
    assert (e.case, e.device) == ("two keys", "J1")
    assert str(e) == s_two(where("J1", "127.0.0.1", p, jump=True), "ssh-ed25519", 1, 2, remove("127.0.0.1", p),
                           to_know("127.0.0.1", p))
    assert jmp.connections == 0


def test_jump_rsa_known_server_refuses_ssh_rsa(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1", "rsa1"], ["ec1"], jump_disabled=NO_SSH_RSA)
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('rsa1')}", f"{at(p, A)} {pub('ec1')}")
    login_attempted(D(), via=J())
    assert jmp.targets == [(A, p)]


def test_device_hashed_name_through_jump(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, dv = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{hashed(at(p))} {pub('ed1')}", f"{hashed(at(p, A))} {pub('ec1')}")
    login_attempted(D(), via=J())
    assert dv.auths >= 1


def test_device_no_key_through_jump(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    jmp, _ = jump_pair(servers, ["ed1"], ["ec1"])
    p = jmp.port
    set_port(monkeypatch, p)
    write_kh(f"{at(p)} {pub('ed1')}", f"{at(p, A)} {pub('ec1')}")
    e = refused(dev("R1", A, platform="netmiko:cisco_ios_telnet"), via=J())
    assert (e.case, e.device) == ("no key", "R1")
    assert str(e) == s_nokey("R1", A, "netmiko:cisco_ios_telnet")
    assert jmp.connections == 0


@pytest.mark.parametrize("port", [22, 2222])
def test_ipv6_jump_address_in_brackets(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """5.7 TO_KNOW: an IPv6 jump address stands in square brackets after -J. Decided from the file:
    the device is unknown, so nothing is contacted (no IPv6 connection, 10.1)."""
    set_port(monkeypatch, port)
    j6 = "2001:db8::5"
    write_kh(f"{at(port, j6)} {pub('ed1')}")
    e = refused(D(), via=dev("J6", j6))
    assert (e.case, e.device) == ("unknown", "R1")
    assert str(e) == s_unknown(where("R1", A, port, via="J6"), to_know(A, port, j6))
    assert not ATTEMPTS


def test_jump_platform_is_never_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """5.7 `no key`: only the device's platform counts; a jump with a Telnet platform word is not `no key`."""
    set_port(monkeypatch, 22)
    write_kh(f"198.51.100.20 {pub('ed1')}")
    e = refused(D(), via=dev("J2", "198.51.100.20", platform="netmiko:cisco_ios_telnet"))
    assert (e.case, e.device) == ("unknown", "R1")


# =============================================================================================
# 5. The reader of known_hosts (4.3 to 4.8), seen through the cases decided from the file
#    Port 22 (or a seam), documentation addresses: a 'contacted' outcome is a refused attempt at the guard.
# =============================================================================================


def L(name: str, key: str, extra: str = "") -> str:
    return f"{name} {pub(key)}{extra}"


@pytest.fixture
def p22(monkeypatch: pytest.MonkeyPatch) -> None:
    set_port(monkeypatch, 22)


def expect(d: Device, case: str, lines: tuple[int, int] | None = None) -> None:
    got, e = outcome(d)
    assert got == case, f"expected {case}, got {got}: {e!r}"
    if case == "contacted":
        assert ATTEMPTS and ATTEMPTS[0][0] == str(d.ip)
    if lines is not None:
        assert e is not None and f"(lines {lines[0]} and {lines[1]})" in str(e), str(e)


def test_reader_plain_line_known(p22: None) -> None:
    write_kh(L(A, "ed1"))
    expect(D(), "contacted")


def test_reader_same_key_twice_counts_once(p22: None) -> None:
    write_kh(L(A, "ed1"), L(f"198.51.100.1,{A}", "ed1", " a comment"))
    expect(D(), "contacted")


def test_reader_two_types_are_not_two_keys(p22: None) -> None:
    write_kh(L(A, "ed1"), L(A, "ec1"), L(A, "rsa1"))
    expect(D(), "contacted")


def test_reader_comma_names_and_comment(p22: None) -> None:
    write_kh(L(A, "ed1"), L(f"198.51.100.9,{A}", "ed2", " the second one with words"))
    expect(D(), "two keys", (1, 2))


def test_reader_no_line_for_the_host(p22: None) -> None:
    write_kh(L("198.51.100.9", "ed1"), L("192.0.2.111", "ed2"), L("192.0.2.1", "ed2"))
    expect(D(), "unknown")


@pytest.mark.parametrize("raw, lines", [
    # CRLF line ends: the \r is dropped
    ("{a}\r\n{b}\r\n", (1, 2)),
    # a UTF-8 byte order mark at the very start
    ("﻿{a}\n{b}\n", (1, 2)),
    # spaces and tabs at the start and end, tabs between the fields
    ("   {a}   \n\t{bt}\t \n", (1, 2)),
    # empty lines and comments are skipped but counted
    ("# known hosts\n\n{a}\n   # indented comment\n\t\n{b}\n", (3, 6)),
])
def test_reader_text_rules_lines_read(raw: str, lines: tuple[int, int], p22: None) -> None:
    a, b = L(A, "ed1"), L(A, "ed2")
    bt = f"{A}\tssh-ed25519 \t{_key('ed2').get_base64()}"
    write_kh(raw=raw.format(a=a, b=b, bt=bt).encode("utf-8"))
    expect(D(), "two keys", lines)


def test_reader_line_not_utf8_skipped_but_counted(p22: None) -> None:
    write_kh(L(A, "ed1"), L(A, "ed2").encode() + b" caf\xe9", L(A, "ed3"))
    expect(D(), "two keys", (1, 3))


def test_reader_line_not_utf8_alone_never_trusted(p22: None) -> None:
    write_kh(L(A, "ed2").encode() + b" \xff\xfe")
    expect(D(), "unknown")


SKIPPED = ["bad base64, a stray character", "a key cut short", "type written differs from the type in the key data",
           "type of another key family", "a type paramiko does not know", "fewer fields", "a pattern with *",
           "a pattern with ?", "a negated name", "a pattern beside the plain name", "@cert-authority",
           "an unknown marker", "a comment", "the form [ADDRESS]:22 is not read", "a host name never matches",
           "a mapped IPv4 address is not the address", "another port", "a hashed name of another port"]


def _skipped_lines() -> list[tuple[str, str]]:
    k2 = _key("ed2").get_base64()
    r2 = _key("rsa2").get_base64()
    return [
        ("bad base64, a stray character", f"{A} ssh-ed25519 {k2[:10]}.{k2[10:]}"),
        ("a key cut short", f"{A} ssh-ed25519 {k2[:12]}"),
        ("type written differs from the type in the key data", f"{A} rsa-sha2-512 {r2}"),
        ("type of another key family", f"{A} ssh-ed25519 {r2}"),
        ("a type paramiko does not know", f"{A} sk-ssh-ed25519@{'openssh'}.com {k2}"),
        ("fewer fields", f"{A} ssh-ed25519"),
        ("a pattern with *", f"192.0.2.1* {pub('ed2')}"),
        ("a pattern with ?", f"192.0.2.1? {pub('ed2')}"),
        ("a negated name", f"{A},!{A} {pub('ed2')}"),
        ("a pattern beside the plain name", f"{A},198.51.100.* {pub('ed2')}"),
        ("@cert-authority", f"@cert-authority {A} {pub('ed2')}"),
        ("an unknown marker", f"@foo {A} {pub('ed2')}"),
        ("a comment", f"#{A} {pub('ed2')}"),
        ("the form [ADDRESS]:22 is not read", f"[{A}]:22 {pub('ed2')}"),
        ("a host name never matches", f"core-sw1.example.net {pub('ed2')}"),
        ("a mapped IPv4 address is not the address", f"::ffff:{A} {pub('ed2')}"),
        ("another port", f"[{A}]:2222 {pub('ed2')}"),
        ("a hashed name of another port", f"{hashed(f'[{A}]:2222')} {pub('ed2')}"),
    ]


@pytest.mark.parametrize("label", SKIPPED)
def test_reader_line_skipped_beside_a_good_one(label: str, p22: None) -> None:
    """The skipped line would make a second key of the same type: it is not read, so one key is known
    and the device is contacted (the file is still read)."""
    line = dict(_skipped_lines())[label]
    ref = L(A, "rsa1") if "rsa-sha2-512" in line else L(A, "ed1")
    write_kh(ref, line)
    expect(D(), "contacted")


@pytest.mark.parametrize("label", ["bad base64, a stray character", "a type paramiko does not know",
                                   "a pattern with *", "a negated name", "@cert-authority", "a host name never matches",
                                   "the form [ADDRESS]:22 is not read", "a mapped IPv4 address is not the address"])
def test_reader_line_skipped_alone_is_unknown(label: str, p22: None) -> None:
    write_kh(dict(_skipped_lines())[label])
    expect(D(), "unknown")


def test_reader_type_mismatch_alone_is_unknown(p22: None) -> None:
    write_kh(f"{A} rsa-sha2-512 {_key('rsa1').get_base64()}")
    expect(D(), "unknown")


def test_reader_rsa_line_read(p22: None) -> None:
    write_kh(L(A, "rsa1"), L(A, "rsa2"))
    expect(D(), "two keys", (1, 2))


def test_reader_hashed_name_read(p22: None) -> None:
    write_kh(L(A, "ed1"), L(hashed(A), "ed2"))
    expect(D(), "two keys", (1, 2))


def test_reader_hashed_and_plain_mixed_names(p22: None) -> None:
    write_kh(L(A, "ed1"), L(f"{hashed('198.51.100.3')},{hashed(A)}", "ed2"))
    expect(D(), "two keys", (1, 2))


@pytest.mark.parametrize("first, second", [
    ("2001:DB8::1", "2001:db8:0::1"),
    ("2001:db8::1", "2001:0db8:0000:0000:0000:0000:0000:0001"),
])
def test_reader_ipv6_compared_as_addresses(first: str, second: str, p22: None) -> None:
    write_kh(L(first, "ed1"), L(second, "ed2"))
    expect(dev("R6", "2001:db8::1"), "two keys", (1, 2))


def test_reader_ipv6_at_another_port(monkeypatch: pytest.MonkeyPatch) -> None:
    set_port(monkeypatch, 2222)
    write_kh(L("[2001:DB8::1]:2222", "ed1"), L("[2001:db8::1]:2222", "ed2"), L("2001:db8::1", "ed3"))
    expect(dev("R6", "2001:db8::1"), "two keys", (1, 2))


def test_reader_ipv6_hashed_short_form(p22: None) -> None:
    write_kh(L("2001:db8::1", "ed1"), L(hashed("2001:db8::1"), "ed2"))
    expect(dev("R6", "2001:db8::1"), "two keys", (1, 2))


def test_reader_ipv6_hashed_other_form_not_found(p22: None) -> None:
    """Stated limit 4.4: a hashed IPv6 name written in another form is not found."""
    write_kh(L("2001:db8::1", "ed1"), L(hashed("2001:DB8:0::1"), "ed2"))
    expect(dev("R6", "2001:db8::1"), "contacted")


def test_reader_ipv6_zone_never_matches(p22: None) -> None:
    write_kh(L("fe80::1", "ed1"), L("fe80::1%eth0", "ed2"))
    expect(dev("R6", "fe80::1"), "contacted")


def test_reader_mapped_ipv4_is_not_the_ipv6_device(p22: None) -> None:
    write_kh(L("::ffff:192.0.2.11", "ed1"))
    expect(D(), "unknown")


def test_reader_port_seam_bracket_form(monkeypatch: pytest.MonkeyPatch) -> None:
    set_port(monkeypatch, 2222)
    write_kh(L(f"[{A}]:2222", "ed1"), L(A, "ed3"), L(f"[{A}]:2223", "ed4"), L(hashed(f"[{A}]:2222"), "ed2"))
    expect(D(), "two keys", (1, 4))


def test_reader_port_seam_plain_name_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    set_port(monkeypatch, 2222)
    write_kh(L(A, "ed1"), L(hashed(A), "ed2"))
    expect(D(), "unknown")


def test_reader_port_seam_one_key_contacts_that_port(monkeypatch: pytest.MonkeyPatch) -> None:
    set_port(monkeypatch, 2222)
    write_kh(L(f"[{A}]:2222", "ed1"))
    expect(D(), "contacted")
    assert ATTEMPTS[0][:2] == (A, 2222)


# --- @revoked (4.3, 4.5, 4.6, 4.7)


def test_revoked_removes_a_key_so_no_two_keys(p22: None) -> None:
    write_kh(L(A, "ed1"), L(A, "ed2"), f"@revoked {A} {pub('ed2')}")
    expect(D(), "contacted")


def test_revoked_for_every_host_whatever_its_names(p22: None) -> None:
    """Decision 2: a @revoked line revokes its key for every host."""
    write_kh(L(A, "ed1"), f"@revoked 198.51.100.77 {pub('ed1')}")
    expect(D(), "unknown")


def test_revoked_with_pattern_names_counts(p22: None) -> None:
    write_kh(L(A, "ed1"), f"@revoked *.example.net,!{A} {pub('ed1')}")
    expect(D(), "unknown")


def test_revoked_before_the_key_line_counts(p22: None) -> None:
    write_kh(f"\t@revoked\t*\t{pub('ed1')}", L(A, "ed1"))
    expect(D(), "unknown")


def test_revoked_x_marker_is_skipped(p22: None) -> None:
    """4.3: a first field that starts with @ and is not exactly @revoked is skipped: it revokes nothing."""
    write_kh(L(A, "ed1"), f"@revokedX * {pub('ed1')}", f"@Revoked * {pub('ed1')}")
    expect(D(), "contacted")


def test_unreadable_revoked_line_revokes_nothing(p22: None) -> None:
    k1 = _key("ed1").get_base64()
    write_kh(L(A, "ed1"), f"@revoked * ssh-ed25519 {k1[:7]}!{k1[7:]}", f"@revoked * ssh-ed25519")
    expect(D(), "contacted")


def test_revoked_fewer_fields_skipped(p22: None) -> None:
    write_kh(L(A, "ed1"), f"@revoked {pub('ed1')}")  # NAMES missing: TYPE is read as names, KEY as type...
    # READING: 4.3 "A line with fewer fields than that is skipped": `@revoked TYPE KEY` has 3 fields where
    # `@revoked NAMES TYPE KEY` needs 4, so it is skipped and revokes nothing.
    expect(D(), "contacted")


# --- two keys (4.8)


def test_two_keys_three_different_names_first_two_differing_lines(p22: None) -> None:
    write_kh(L(A, "ed1"), L(A, "ed1"), "# x", L(A, "ed2"), L(A, "ed3"))
    expect(D(), "two keys", (1, 4))


def test_two_keys_several_types_clash_first_second_key_wins(p22: None) -> None:
    write_kh(L(A, "rsa1"), L(A, "ed1"), L(A, "ed2"), L(A, "rsa2"))
    got, e = outcome(D())
    assert got == "two keys", repr(e)
    assert str(e) == s_two(where("R1", A, 22), "ssh-ed25519", 2, 3, remove(A, 22), to_know(A, 22))


def test_two_keys_after_revoked_removed(p22: None) -> None:
    write_kh(L(A, "ed1"), L(A, "ed2"), L(A, "ed3"), f"@revoked * {pub('ed1')}")
    expect(D(), "two keys", (2, 3))


def test_two_keys_sentence_at_port_22(p22: None) -> None:
    write_kh(L(A, "ec1"), L(A, "ec2"))
    got, e = outcome(D())
    assert got == "two keys"
    assert str(e) == s_two(where("R1", A, 22), "ecdsa-sha2-nistp256", 1, 2, f"ssh-keygen -R {A}", f"ssh {A}")


def test_unknown_sentence_at_port_22(p22: None) -> None:
    write_kh(L("198.51.100.4", "ed1"))
    got, e = outcome(D())
    assert got == "unknown"
    assert str(e) == s_unknown(f"R1 ({A}, port 22)", f"ssh {A}")
    assert (e.device, e.address) == ("R1", IP(A))


def test_bom_only_at_the_very_start(p22: None) -> None:
    """4.3: only a byte order mark at the very start of the file is dropped."""
    write_kh(L(A, "ed1"), "﻿" + L(A, "ed2"))
    expect(D(), "contacted")


# =============================================================================================
# 6. retry (5.5, 8): a HostKeyError is tried again as any failed opening, one row each time
# =============================================================================================


def _guard_dir(tmp_path: Path) -> Path:
    """A sitecustomize for child processes: the 127.0.0.1 guard and a fake keyring (never the real store)."""
    g = tmp_path / "guard"
    g.mkdir(exist_ok=True)
    (g / "sitecustomize.py").write_text(textwrap.dedent("""\
        import os, socket, sys, types
        _real = socket.socket.connect
        def _connect(self, address):
            ports = {int(x) for x in os.environ.get("HOSTKEY_TEST_PORTS", "").split(",") if x}
            if not (isinstance(address, tuple) and address[0] == "127.0.0.1" and address[1] in ports):
                raise ConnectionRefusedError(111, "refused by the test guard")
            return _real(self, address)
        socket.socket.connect = _connect
        _store = {}
        kr = types.ModuleType("keyring")
        errors = types.ModuleType("keyring.errors")
        class KeyringError(Exception):
            pass
        errors.KeyringError = KeyringError
        kr.errors = errors
        kr.get_password = lambda s, n: _store.get((s, n))
        def _set(s, n, v):
            _store[(s, n)] = v
        def _del(s, n):
            del _store[(s, n)]
        kr.set_password = _set
        kr.delete_password = _del
        sys.modules["keyring"] = kr
        sys.modules["keyring.errors"] = errors
        """), encoding="utf-8")
    return g


def test_retry_runs_a_host_key_error_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """5.5: inside retry a HostKeyError is run again, one failed row `ssh` each time, the last raised.
    The device is unknown (decided from the file), so nothing is contacted."""
    monkeypatch.setenv("PYTHONPATH", str(_guard_dir(tmp_path)))
    monkeypatch.setenv("HOSTKEY_TEST_PORTS", "")
    write_kh(L("198.51.100.4", "ed1"))
    prog = in_main("""\
        d: Device = Device(name="R1", ip=IP("192.0.2.11"))
        try:
            retry 3:
                with ssh(d, strict=True) as s:
                    print("opened")
        except HostKeyError as e:
            print("CASE", e.case, e.device)
        print("ROWS", len([r for r in record() if r.command == "ssh" and not r.ok]))
        """, top="from bogolang.device import record\n")
    b = make_build(tmp_path, {"main.bogo": prog})
    assert b.ok, show(b)
    p = run_prog(tmp_path)
    assert "CASE unknown R1" in p.stdout and "ROWS 3" in p.stdout, (p.stdout, p.stderr)
    assert "opened" not in p.stdout


def test_file_untouched_by_a_strict_opening(servers: list[SSHServer], monkeypatch: pytest.MonkeyPatch) -> None:
    """4.1: Bogolang never writes the file (also not after a refusal or a known key)."""
    srv = server(servers, ["ed1"])
    set_port(monkeypatch, srv.port)
    write_kh(f"{at(srv.port)} {pub('ed2')}")
    before = kh().read_bytes()
    refused(dev())
    assert kh().read_bytes() == before
    write_kh(f"{at(srv.port)} {pub('ed1')}")
    before = kh().read_bytes()
    login_attempted(dev())
    assert kh().read_bytes() == before
    assert sorted(x.name for x in kh().parent.iterdir()) == ["known_hosts"]
