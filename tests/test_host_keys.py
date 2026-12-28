"""Strict host keys, step 3a (DESIGN.md 90.45): the reader of known_hosts, the refusals and their
sentences, the jump host. Every session goes to a small SSH server on 127.0.0.1, made in this file with
paramiko's server side. The home and the login store are false: no test reads the machine's own
known_hosts or a stored login, and a guard refuses any connection that is not to 127.0.0.1."""
from __future__ import annotations

import base64
import io
import json
import logging
import re
import socket
import sys
import threading
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

paramiko = pytest.importorskip("paramiko")
netmiko = pytest.importorskip("netmiko")

from bogolang import device, hostkeys  # noqa: E402
from bogolang.device import Device, HostKeyError, ssh  # noqa: E402
from bogolang.net import IP  # noqa: E402


def _ed25519() -> Any:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    pem = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                                     serialization.NoEncryption())
    return paramiko.Ed25519Key(file_obj=io.StringIO(pem.decode()))


RSA = paramiko.RSAKey.generate(2048)
RSA2 = paramiko.RSAKey.generate(2048)
EC = paramiko.ECDSAKey.generate()
ED = _ed25519()
ED2 = _ed25519()
DEV = "192.0.2.11"  # the device behind the jump host: never contacted, a range kept for documents


def line(names: str, key: Any, kind: str = "") -> str:
    return f"{names} {kind or key.get_name()} {key.get_base64()}"


# --- the guards and the false login store ------------------------------------------------------

@pytest.fixture(autouse=True)
def guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for k in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY"):
        monkeypatch.delenv(k, raising=False)
    connect = socket.socket.connect

    def only_here(self: socket.socket, addr: Any) -> None:
        if addr[0] != "127.0.0.1":
            raise AssertionError(f"a test tried to connect to {addr[0]}. Tests contact this machine only.")
        return connect(self, addr)

    monkeypatch.setattr(socket.socket, "connect", only_here)
    monkeypatch.setattr(device, "_RECORD", [])
    reads = {"n": 0}
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))

    def get_password(service: str, name: str) -> str:
        reads["n"] += 1
        return json.dumps({"user": "tester", "password": "made-up-in-test", "enable": ""})

    setattr(kr, "get_password", get_password)
    setattr(kr, "errors", errors)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(device, "_ASKED", {})
    return reads


def known_hosts(*lines: str, raw: bytes | None = None) -> Path:
    f = Path.home() / ".ssh" / "known_hosts"
    f.write_bytes(raw if raw is not None else "".join(x + "\n" for x in lines).encode())
    return f


# --- the test servers --------------------------------------------------------------------------

class _JumpEnd:
    """The jump host's end of a forwarded channel, used as the socket of the device server behind it.
    When the client closes the device session, the device server's thread wakes on the end of the
    channel and closes it: that writes a close message on the jump host's connection. When the client
    has already closed that connection too, the write fails, and paramiko raises EOFError in the
    server's own thread. A real jump host drops that message, since nobody is left to read it."""

    def __init__(self, chan: Any) -> None:
        self._chan = chan

    def __getattr__(self, name: str) -> Any:
        return getattr(self._chan, name)

    def close(self) -> None:
        try:
            self._chan.close()
        except EOFError:
            pass  # the client has left the jump host


class Server:
    """An SSH server on 127.0.0.1. It counts the TCP connections and the authentication requests.
    accept=False: every login is refused. behind: the server a direct-tcpip channel is linked to."""

    def __init__(self, *keys: Any, accept: bool = False, no_ssh_rsa: bool = False, kex: tuple[str, ...] = (),
                 behind: Server | None = None, listen: bool = True) -> None:
        self.keys, self.accept, self.no_ssh_rsa, self.kex, self.behind = keys, accept, no_ssh_rsa, kex, behind
        self.connections = 0
        self.auths = 0
        self.targets: list[tuple[str, int]] = []
        self.transports: list[Any] = []
        self.port = 0
        if listen:
            self.sock = socket.socket()
            self.sock.bind(("127.0.0.1", 0))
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

    def serve(self, conn: Any) -> None:
        t = paramiko.Transport(conn, disabled_algorithms={"keys": ["ssh-rsa"]} if self.no_ssh_rsa else None)
        self.transports.append(t)
        for k in self.keys:
            t.add_server_key(k)
        if self.kex:
            t.get_security_options().kex = self.kex
        try:
            t.start_server(server=_Face(self))
        except Exception:
            return
        while self.behind is not None and t.is_active():
            chan = t.accept(1)
            if chan is not None:
                threading.Thread(target=self.behind.serve, args=(_JumpEnd(chan),), daemon=True).start()

    def close(self) -> None:
        if hasattr(self, "sock"):
            self.sock.close()
        for t in self.transports:
            t.close()


class _Face(paramiko.ServerInterface):  # type: ignore[misc]
    def __init__(self, server: Server) -> None:
        self.s = server

    def get_allowed_auths(self, username: str) -> str:
        return "password"

    def check_auth_none(self, username: str) -> int:
        self.s.auths += 1
        return int(paramiko.AUTH_FAILED)

    def check_auth_password(self, username: str, password: str) -> int:
        self.s.auths += 1  # the password is never kept nor shown
        return int(paramiko.AUTH_SUCCESSFUL if self.s.accept else paramiko.AUTH_FAILED)

    def check_auth_publickey(self, username: str, key: Any) -> int:
        self.s.auths += 1
        return int(paramiko.AUTH_FAILED)

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return int(paramiko.OPEN_SUCCEEDED if self.s.accept and kind == "direct-tcpip"
                   else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED)

    def check_channel_direct_tcpip_request(self, chanid: int, origin: Any, destination: Any) -> int:
        self.s.targets.append((destination[0], destination[1]))
        return int(paramiko.OPEN_SUCCEEDED)


@pytest.fixture
def servers() -> Iterator[list[Server]]:
    made: list[Server] = []
    yield made
    for s in made:
        s.close()


@pytest.fixture
def direct(servers: list[Server], monkeypatch: pytest.MonkeyPatch) -> Any:
    def make(*keys: Any, **kw: Any) -> Server:
        s = Server(*keys, **kw)
        servers.append(s)
        monkeypatch.setattr(device, "_SSH_PORT", s.port)
        return s
    return make


@pytest.fixture
def jumped(servers: list[Server], monkeypatch: pytest.MonkeyPatch) -> Any:
    """A jump server that accepts the login, and a device server behind it, reached as 192.0.2.11."""
    def make(jump_keys: tuple[Any, ...], dev_keys: tuple[Any, ...], **kw: Any) -> tuple[Server, Server]:
        dev = Server(*dev_keys, listen=False, **kw)
        j = Server(*jump_keys, accept=True, behind=dev)
        servers.extend([j, dev])
        monkeypatch.setattr(device, "_SSH_PORT", j.port)
        return j, dev
    return make


D = Device(name="R1", ip=IP("127.0.0.1"))
J = Device(name="J1", ip=IP("127.0.0.1"))
B = Device(name="R2", ip=IP(DEV))


def jn() -> str:
    return f"[127.0.0.1]:{device._SSH_PORT}"


def dn() -> str:
    return f"[{DEV}]:{device._SSH_PORT}"


def refused(guard: dict[str, int], call: Any) -> HostKeyError:
    with pytest.raises(HostKeyError) as e:
        call()
    (row,) = device.record()
    assert (row.command, row.ok, row.error) == ("ssh", False, str(e.value))
    assert isinstance(e.value, ConnectionError)
    return e.value


def login_tried(call: Any) -> None:
    """The key check let the session through: the test server then refuses the login, as today."""
    with pytest.raises(PermissionError, match="refused the login"):
        call()


def fp(k: Any) -> str:
    return str(k.fingerprint)


# --- the option ---------------------------------------------------------------------------------

@pytest.mark.parametrize("bad, name", [(1, "int"), ("no", "str"), (None, "NoneType")])
def test_strict_takes_a_bool_only(bad: object, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TypeError, match=rf"^ssh: strict takes True or False, not {name}\.$"):
        ssh(D, strict=bad)  # type: ignore[arg-type]
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(TypeError, match="strict takes True or False"):
        ssh(D, strict=bad)  # type: ignore[arg-type]


def test_replay_reads_no_file_and_refuses_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with ssh(D, strict=True), ssh(B, via=J, strict=True):
        pass


def test_known_key_is_let_through(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA)
    known_hosts(line(jn(), RSA))
    login_tried(lambda: ssh(D, strict=True))
    assert s.connections == 1 and s.auths >= 1


def test_the_copy_of_the_keys_is_removed(direct: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    direct(RSA2)
    known_hosts(line(jn(), RSA))
    with pytest.raises(HostKeyError):
        ssh(D, strict=True)
    direct(RSA)
    known_hosts(line(jn(), RSA))
    login_tried(lambda: ssh(D, strict=True))
    assert not list(tmp_path.glob("bogo-keys-*"))
    assert (Path.home() / ".ssh" / "known_hosts").read_text() == line(jn(), RSA) + "\n"  # never written


def test_not_strict_accepts_an_unknown_key_as_today(direct: Any) -> None:
    s = direct(RSA)
    login_tried(lambda: ssh(D))
    login_tried(lambda: ssh(D, strict=False))
    assert s.connections == 2


def test_unknown_sends_nothing(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA)
    f = known_hosts(line("[127.0.0.1]:1", RSA))
    e = refused(guard, lambda: ssh(D, strict=True))
    assert (s.connections, s.auths, guard["n"]) == (0, 0, 0)
    assert (e.device, e.address, e.case) == ("R1", IP("127.0.0.1"), "unknown")
    p = device._SSH_PORT
    assert str(e) == (f"The host key of R1 (127.0.0.1, port {p}) is not known, and this session checks host keys. "
                      f"Nothing was sent to it. Known keys are read from {f} only. To make its key known, connect "
                      "once with OpenSSH from this computer, check the fingerprint it shows with the owner of the "
                      f"device, and answer yes: ssh -p {p} 127.0.0.1")


def test_file_missing(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA)
    e = refused(guard, lambda: ssh(D, strict=True))
    f = Path.home() / ".ssh" / "known_hosts"
    assert e.case == "unknown" and s.connections == 0
    assert f"Nothing was sent to it. There is no file {f}, so no key is known. To make" in str(e)


def test_file_unreadable(direct: Any, guard: dict[str, int]) -> None:
    direct(RSA)
    f = Path.home() / ".ssh" / "known_hosts"
    f.mkdir()
    e = refused(guard, lambda: ssh(D, strict=True))
    assert re.search(rf"Nothing was sent to it\. {re.escape(str(f))} could not be read \([^)]+\), so no key is known\.",
                     str(e))
    assert str(f) + ")" not in str(e)  # the reason is the system's words without the path


def test_changed(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA2)
    f = known_hosts("# a comment", line(jn(), RSA))
    e = refused(guard, lambda: ssh(D, strict=True))
    p = device._SSH_PORT
    assert e.case == "changed" and s.connections == 1 and s.auths == 0
    assert str(e) == (f"The host key of R1 (127.0.0.1, port {p}) has changed: it offered the ssh-rsa key {fp(RSA2)}, "
                      f"and {f}, line 2, holds {fp(RSA)} for it. No login was sent to it. The device or its key may "
                      "have been replaced, or another machine answers in its place. Check with the owner of the "
                      f"device. If the new key is right, remove the old one with ssh-keygen -R \"[127.0.0.1]:{p}\", "
                      f"then make the new one known: ssh -p {p} 127.0.0.1")


def test_other_type_the_host_shows_no_key(direct: Any, guard: dict[str, int]) -> None:
    s = direct(ED)
    f = known_hosts(line(jn(), RSA), line(jn(), EC))
    e = refused(guard, lambda: ssh(D, strict=True))
    p = device._SSH_PORT
    assert e.case == "other type" and s.auths == 0
    assert str(e) == (f"R1 (127.0.0.1, port {p}) offers no host key of the types known for it in {f} (ssh-rsa and "
                      f"{EC.get_name()}, line 1). No login was sent to it. Check with the owner of the device. If its "
                      f"key was replaced by one of another type, remove the old ones with ssh-keygen -R "
                      f"\"[127.0.0.1]:{p}\", then make the new one known: ssh -p {p} 127.0.0.1")


def test_other_type_with_its_fingerprint_when_a_driver_drops_the_limit(direct: Any, guard: dict[str, int],
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    real = netmiko.ConnectHandler

    def dropping(**kw: Any) -> Any:  # as a driver that replaces the limit with its own
        kw.pop("disabled_algorithms", None)
        return real(**kw)

    monkeypatch.setattr(netmiko, "ConnectHandler", dropping)
    direct(ED)
    f = known_hosts(line(jn(), RSA))
    e = refused(guard, lambda: ssh(D, strict=True))
    p = device._SSH_PORT
    assert str(e) == (f"The host key of R1 (127.0.0.1, port {p}) is of a type not known for it: it offered the "
                      f"ssh-ed25519 key {fp(ED)}, and {f} holds only ssh-rsa keys for it (line 1). No login was sent "
                      "to it. Check with the owner of the device. If its key was replaced by one of another type, "
                      f"remove the old ones with ssh-keygen -R \"[127.0.0.1]:{p}\", then make the new one known: "
                      f"ssh -p {p} 127.0.0.1")


def test_rsa_known_and_the_server_refuses_ssh_rsa(direct: Any) -> None:
    """Decision 6: only the RSA algorithms are offered, so the right key is taken with rsa-sha2."""
    s = direct(ED, RSA, no_ssh_rsa=True)
    known_hosts(line(jn(), RSA))
    login_tried(lambda: ssh(D, strict=True))
    assert s.auths >= 1


def test_revoked(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA2)
    f = known_hosts(line(jn(), RSA), "@revoked 198.51.100.7 " + line("", RSA2).lstrip())
    e = refused(guard, lambda: ssh(D, strict=True))
    assert e.case == "revoked" and s.auths == 0
    assert str(e) == (f"The host key of R1 (127.0.0.1, port {device._SSH_PORT}) is revoked in {f}, line 2: it offered "
                      f"the ssh-rsa key {fp(RSA2)}. No login was sent to it. Check with the owner of the device.")


def test_revoked_beside_a_good_line(direct: Any) -> None:
    direct(RSA)
    known_hosts("@revoked * " + line("", EC).lstrip(), line(jn(), RSA))
    login_tried(lambda: ssh(D, strict=True))


def test_only_key_revoked_is_unknown(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA)
    known_hosts(line(jn(), RSA), "@revoked x " + line("", RSA).lstrip())
    assert refused(guard, lambda: ssh(D, strict=True)).case == "unknown" and s.connections == 0


def test_two_keys(direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA)
    f = known_hosts(line(jn(), ED), line(jn(), RSA), line(jn(), ED), line(jn(), RSA2))
    e = refused(guard, lambda: ssh(D, strict=True))
    p = device._SSH_PORT
    assert (e.case, s.connections, guard["n"]) == ("two keys", 0, 0)
    assert str(e) == (f"{f} holds two different ssh-rsa keys for R1 (127.0.0.1, port {p}) (lines 2 and 4), and "
                      "Bogolang cannot tell which is right. Nothing was sent to it. Remove the wrong line with an "
                      f"editor, or both with ssh-keygen -R \"[127.0.0.1]:{p}\" and make the right key known again: "
                      f"ssh -p {p} 127.0.0.1")


def test_hashed_name(direct: Any) -> None:
    direct(RSA)
    known_hosts(line(paramiko.HostKeys.hash_host(jn()), RSA))
    login_tried(lambda: ssh(D, strict=True))


def test_skipped_lines_do_not_stop_the_file(direct: Any) -> None:
    direct(RSA)
    known_hosts("@cert-authority * " + line("", EC).lstrip(), line("127.0.0.*", RSA2), line(jn(), RSA))
    login_tried(lambda: ssh(D, strict=True))


def test_text_rules_through_a_session(direct: Any) -> None:
    direct(RSA)
    good = line(jn(), RSA).replace(" ", "\t ", 1)
    raw = (b"\xef\xbb\xbf" + b"not utf-8 \xff\xfe\r\n" + line(jn(), RSA2).encode()[:-3] + b"!!!\r\n"
           + b"   " + good.encode() + b"  \r\n")
    known_hosts(raw=raw)
    login_tried(lambda: ssh(D, strict=True))


@pytest.mark.parametrize("platform", ["netmiko:cisco_ios_telnet", "netmiko:cisco_ios_serial"])
def test_no_key(platform: str, direct: Any, guard: dict[str, int]) -> None:
    s = direct(RSA)
    known_hosts(line("127.0.0.1", RSA), line(jn(), RSA))
    e = refused(guard, lambda: ssh(Device(name="T1", ip=IP("127.0.0.1"), platform=platform), strict=True))
    assert (e.case, s.connections, guard["n"]) == ("no key", 0, 0)
    assert str(e) == (f"T1 (127.0.0.1) uses the platform {platform}, which runs over Telnet or a serial line and has "
                      "no host key, and this session checks host keys. Nothing was sent to it. Use an SSH platform "
                      "for it.")


def test_no_common_kex_is_todays_error(direct: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    direct(RSA, kex=("diffie-hellman-group-exchange-sha1",))
    known_hosts(line(jn(), RSA))
    real = netmiko.ConnectHandler

    def old_kex_off(**kw: Any) -> Any:  # the client does not take the server's one method
        kw["disabled_algorithms"] = {**kw["disabled_algorithms"], "kex": ["diffie-hellman-group-exchange-sha1"]}
        return real(**kw)

    monkeypatch.setattr(netmiko, "ConnectHandler", old_kex_off)
    with pytest.raises(ConnectionError) as e:
        ssh(D, strict=True)
    assert not isinstance(e.value, HostKeyError)
    assert str(e.value).startswith(f"No session to R1 (127.0.0.1, port {device._SSH_PORT})")


def test_the_screen_holds_no_line_of_the_package(direct: Any, guard: dict[str, int],
                                                capsys: pytest.CaptureFixture[str]) -> None:
    direct(ED)
    known_hosts(line(jn(), RSA))
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers.clear()  # pytest's own handlers would hide the last-resort handler
    try:
        refused(guard, lambda: ssh(D, strict=True))
    finally:
        root.handlers[:] = saved
    out = capsys.readouterr()
    assert "Exception" not in out.err and "Traceback" not in out.err and "Incompatible" not in out.err


# --- the arguments handed to netmiko ----------------------------------------------------------

class _Fake:
    last: dict[str, object] = {}

    def __init__(self, **kw: object) -> None:
        _Fake.last = kw

    def disconnect(self) -> None:
        pass


@pytest.mark.parametrize("port", [22, 2222])
def test_not_strict_gets_the_arguments_of_0_2_0(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netmiko, "ConnectHandler", _Fake)
    monkeypatch.setattr(device, "_SSH_PORT", port)
    ssh(Device(name="T1", ip=IP("192.0.2.5"), platform="netmiko:cisco_ios_telnet")).close()
    assert "port" not in _Fake.last and "disabled_algorithms" not in _Fake.last
    ssh(Device(name="R5", ip=IP("192.0.2.5"))).close()
    want = {"username", "password", "secret", "allow_auto_change", "device_type", "host", "sock"}
    assert set(_Fake.last) == (want if port == 22 else want | {"port"})


# --- through a jump host ------------------------------------------------------------------------

def test_jump_both_known(jumped: Any) -> None:
    j, dev = jumped((RSA,), (EC,))
    known_hosts(line(jn(), RSA), line(dn(), EC))
    login_tried(lambda: ssh(B, via=J, strict=True))
    assert j.targets == [(DEV, device._SSH_PORT)] and dev.auths >= 1


def test_jump_device_unknown_opens_nothing(jumped: Any, guard: dict[str, int]) -> None:
    j, _ = jumped((RSA,), (EC,))
    f = known_hosts(line(jn(), RSA))
    e = refused(guard, lambda: ssh(B, via=J, strict=True))
    p = device._SSH_PORT
    assert (j.connections, j.targets, guard["n"]) == (0, [], 0)
    assert (e.device, e.address, e.case) == ("R2", IP(DEV), "unknown")
    assert str(e).startswith(f"The host key of R2 ({DEV}, port {p}, through J1) is not known")
    assert str(e).endswith(f"answer yes: ssh -J 127.0.0.1:{p} -p {p} {DEV}")
    assert f"read from {f} only" in str(e)


def test_jump_host_unknown(jumped: Any, guard: dict[str, int]) -> None:
    j, _ = jumped((RSA,), (EC,))
    known_hosts(line(dn(), EC))
    e = refused(guard, lambda: ssh(B, via=J, strict=True))
    assert (e.device, e.case, j.connections) == ("J1", "unknown", 0)
    assert str(e).startswith(f"The host key of the jump host J1 (127.0.0.1, port {device._SSH_PORT}) is not known")
    assert device.record()[0].device == "R2"  # the row is the device's


def test_jump_host_changed(jumped: Any, guard: dict[str, int]) -> None:
    j, _ = jumped((RSA2,), (EC,))
    known_hosts(line(jn(), RSA), line(dn(), EC))
    e = refused(guard, lambda: ssh(B, via=J, strict=True))
    assert (e.device, e.case, j.auths, j.targets) == ("J1", "changed", 0, [])
    assert str(e).startswith("The host key of the jump host J1 ")


def test_jump_host_other_type_starts_with_the_jump_host(jumped: Any, guard: dict[str, int]) -> None:
    j, _ = jumped((ED,), (EC,))
    known_hosts(line(jn(), RSA), line(dn(), EC))
    e = refused(guard, lambda: ssh(B, via=J, strict=True))
    assert (e.case, j.auths) == ("other type", 0)
    assert str(e).startswith(f"The jump host J1 (127.0.0.1, port {device._SSH_PORT}) offers no host key")


@pytest.mark.parametrize("case", ["changed", "other type", "revoked", "two keys"])
def test_device_behind_the_jump(case: str, jumped: Any, guard: dict[str, int]) -> None:
    offered = {"changed": EC, "other type": ED, "revoked": RSA2, "two keys": EC}[case]
    j, dev = jumped((RSA,), (offered,))
    rows = [line(jn(), RSA)]
    rows += {"changed": [line(dn(), paramiko.ECDSAKey.generate())], "other type": [line(dn(), EC)],
             "revoked": [line(dn(), RSA), "@revoked * " + line("", RSA2).lstrip()],
             "two keys": [line(dn(), ED), line(dn(), ED2)]}[case]
    known_hosts(*rows)
    e = refused(guard, lambda: ssh(B, via=J, strict=True))
    assert (e.device, e.case, dev.auths) == ("R2", case, 0)
    assert f"R2 ({DEV}, port {device._SSH_PORT}, through J1)" in str(e)
    assert j.targets == ([] if case == "two keys" else [(DEV, device._SSH_PORT)])


@pytest.mark.parametrize("case", ["revoked", "two keys"])
def test_jump_host_from_the_file(case: str, jumped: Any, guard: dict[str, int]) -> None:
    j, _ = jumped((RSA2,), (EC,))
    rows = [line(jn(), RSA), line(dn(), EC)]
    rows += ["@revoked * " + line("", RSA2).lstrip()] if case == "revoked" else [line(jn(), RSA2)]
    known_hosts(*rows)
    e = refused(guard, lambda: ssh(B, via=J, strict=True))
    assert (e.device, e.case, j.auths) == ("J1", case, 0)


# --- the reader alone: no socket ------------------------------------------------------------------

def read(text: str | bytes, ip: str = "192.0.2.11", port: int = 22) -> hostkeys.Known:
    data = text if isinstance(text, bytes) else text.encode()
    return hostkeys.known(data, IP(ip), port)


def names(k: hostkeys.Known) -> list[tuple[str, int]]:
    return [(key.get_base64(), n) for key, n in k.keys]


@pytest.mark.parametrize("name, ip, port, found", [
    ("192.0.2.11", "192.0.2.11", 22, True),
    ("2001:DB8::1", "2001:db8::1", 22, True),
    ("2001:db8:0::1", "2001:db8::1", 22, True),
    ("[2001:db8::1]:2222", "2001:db8::1", 2222, True),
    ("[2001:db8::1]:2222", "2001:db8::1", 22, False),
    ("[192.0.2.11]:22", "192.0.2.11", 22, False),
    ("192.0.2.11", "192.0.2.11", 2222, False),
    ("[192.0.2.11]:2223", "192.0.2.11", 2222, False),
    ("::ffff:192.0.2.11", "192.0.2.11", 22, False),
    ("fe80::1%eth0", "fe80::1", 22, False),
    ("core-sw1.example.net", "192.0.2.11", 22, False),
    ("198.51.100.1,192.0.2.11", "192.0.2.11", 22, True),
])
def test_reader_names(name: str, ip: str, port: int, found: bool) -> None:
    assert bool(read(line(name, RSA), ip, port).keys) is found


@pytest.mark.parametrize("ip, port", [("192.0.2.11", 22), ("2001:db8::1", 22), ("2001:db8::1", 2222)])
def test_reader_hashed(ip: str, port: int) -> None:
    text = ip if port == 22 else f"[{ip}]:{port}"
    assert read(line(paramiko.HostKeys.hash_host(text), RSA), ip, port).keys
    assert not read(line(paramiko.HostKeys.hash_host(text), RSA), ip, port + 1).keys
    assert not read(line("|1|bad|salt", RSA), ip, port).keys


@pytest.mark.parametrize("name, ip, port", [
    ("fe80::1%eth0", "fe80::1%eth0", 22),
    ("[fe80::1%eth0]:2222", "fe80::1%eth0", 2222),
    ("fe80::1%eth0", "fe80::1", 22),
])
def test_reader_a_zone_never_matches(name: str, ip: str, port: int) -> None:
    """90.45 point 4.4: an address with a zone never matches, even the same text on both sides."""
    k = read(line(name, ED), ip, port)
    assert (k.keys, k.revoked, k.two) == ([], [], None)


def test_zoned_device_is_unknown_from_the_file(guard: dict[str, int]) -> None:
    f = known_hosts(line("fe80::1%eth0", ED))
    e = refused(guard, lambda: ssh(Device(name="R3", ip=IP("fe80::1%eth0")), strict=True))
    assert (e.case, guard["n"]) == ("unknown", 0)
    assert f"read from {f} only" in str(e)


def test_reader_hashed_ipv6_in_another_form_is_not_found() -> None:
    assert not read(line(paramiko.HostKeys.hash_host("2001:DB8:0::1"), RSA), "2001:db8::1").keys


@pytest.mark.parametrize("names_", ["192.0.2.*", "192.0.2.1?", "192.0.2.11,!192.0.2.11", "!x,192.0.2.11"])
def test_reader_patterns_skip_the_line(names_: str) -> None:
    assert not read(line(names_, RSA)).keys


def test_reader_text_rules() -> None:
    good = line("192.0.2.11", RSA)
    assert names(read(b"\xef\xbb\xbf" + good.encode() + b"\r\n")) == [(RSA.get_base64(), 1)]
    assert read(" \t" + good.replace(" ", " \t ") + "\t \n").keys
    assert not read("# " + good).keys
    assert not read(b"\xff" + good.encode()).keys
    assert not read(good + "=").keys  # bad base64
    assert not read(good[:-4] + "a!bc").keys
    assert not read(line("192.0.2.11", RSA, "ssh-ed25519")).keys  # type that does not match its key data
    assert not read(line("192.0.2.11", RSA, "rsa-sha2-512")).keys
    assert not read(f"192.0.2.11 sk-ssh-ed25519 {base64.b64encode(b'xx').decode()}").keys  # a type not known
    assert not read("192.0.2.11 ssh-rsa").keys  # too few fields
    assert not read("@cert-authority 192.0.2.11 " + line("", RSA).lstrip()).keys
    assert not read("@revokedX 192.0.2.11 " + line("", RSA).lstrip()).keys
    k = read("\n\n" + good + " a comment with words\n")
    assert names(k) == [(RSA.get_base64(), 3)]


def test_reader_counts() -> None:
    text = "\n".join([line("192.0.2.11", RSA), line("192.0.2.11", RSA), line("192.0.2.11", EC),
                      "@revoked 192.0.2.*,!x " + line("", EC).lstrip(), line("192.0.2.11", ED)])
    k = read(text)
    assert names(k) == [(RSA.get_base64(), 1), (ED.get_base64(), 5)]  # once each; the revoked one is out
    assert [n for _, n in k.revoked] == [4] and k.two is None
    assert k.types() == ["ssh-rsa", "ssh-ed25519"]


def test_reader_two_keys_first_clash_in_the_file() -> None:
    text = "\n".join([line("192.0.2.11", RSA), line("192.0.2.11", ED), line("192.0.2.11", ED2),
                      line("192.0.2.11", RSA2), line("192.0.2.11", paramiko.RSAKey.generate(1024))])
    assert read(text).two == ("ssh-ed25519", 2, 3)
    assert read("\n".join([line("192.0.2.11", RSA), line("192.0.2.11", RSA2),
                           "@revoked * " + line("", RSA2).lstrip()])).two is None


def test_reader_algorithms_offered() -> None:
    k = read("\n".join([line("192.0.2.11", RSA), line("192.0.2.11", EC)]))
    off = set(k.disabled()["keys"])
    assert not off & {"rsa-sha2-512", "rsa-sha2-256", "ssh-rsa", EC.get_name()}
    assert {"ssh-ed25519", "ssh-dss"} <= off


def test_reader_imports_no_package_at_start() -> None:
    import subprocess
    code = "import sys, bogolang.hostkeys, bogolang.device; print('paramiko' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_host_key_error_is_a_builtin_name() -> None:
    from bogolang import prelude
    assert "HostKeyError" in prelude.__all__ and prelude.HostKeyError is HostKeyError
    assert issubclass(HostKeyError, ConnectionError)
