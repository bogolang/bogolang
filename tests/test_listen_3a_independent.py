"""Independent tests of step 3a (DESIGN.md 91.20, rulings 3a-1 to 3a-8), written by the reviewer from the rulings and
the contract, not from the code, and moved here by the fix round of 3a (R13). Only the paths were adapted. Sockets on
127.0.0.1 and ::1 only; a test that needs ::1 skips, with the reason, on a machine that has none."""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any

import pytest

TREE = str(Path(__file__).resolve().parents[1])  # the tree under test: the one that holds this file
sys.path.insert(0, os.path.join(TREE, "tests"))

import bogolang  # noqa: E402
from bogolang import device, listen  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP, Net  # noqa: E402
from test_listen import free_port, updown, v6_free_port  # noqa: E402

assert os.path.normcase(bogolang.__file__).startswith(os.path.normcase(TREE)), bogolang.__file__


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    listen._reset()
    yield
    listen._reset()


def wait(got: list[Any], n: int) -> None:
    end = time.monotonic() + 10
    while len(got) < n and time.monotonic() < end:
        time.sleep(0.02)


def replay_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> None:
    (tmp_path / "listen").mkdir()
    (tmp_path / "listen" / "syslog.txt").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))


EV = {"raw": "<189>Jan 15 08:06:05 r1 %SYS-5-CONFIG_I: Configured", "source": "192.0.2.1",
      "received": "2027-01-15T08:06:05+00:00", "device": ""}


# --- 3a-1: the bind rule --------------------------------------------------------------------------------------

class Spy(socket.socket):
    calls: list[tuple[int, int, int]] = []

    def setsockopt(self, level: int, opt: int, value: Any, *rest: Any) -> None:  # type: ignore[override]
        Spy.calls.append((level, opt, value))
        super().setsockopt(level, opt, value, *rest)


@pytest.mark.parametrize("address, v6only", [(None, 0), ("::1", 1)])
def test_r_v6only_is_set_by_bogolang_not_left_to_the_system(monkeypatch: pytest.MonkeyPatch, address: str | None,
                                                            v6only: int) -> None:
    # 3a-1: "IPV6_V6ONLY set to 0 by Bogolang"; "address IPv6 = AF_INET6 with IPV6_V6ONLY 1". On Windows the default
    # is 1, so a getsockopt after the bind cannot tell a forgotten setsockopt from a set one.
    v6_free_port()
    Spy.calls = []
    monkeypatch.setattr(listen.socket, "socket", Spy)
    s, _ = listen._bind("syslog", 0, None if address is None else IP(address))
    s.close()
    assert (socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, v6only) in Spy.calls


def test_r_address_ipv4_socket_is_as_in_0_3_0(monkeypatch: pytest.MonkeyPatch) -> None:
    Spy.calls = []
    monkeypatch.setattr(listen.socket, "socket", Spy)
    s, fam = listen._bind("syslog", 0, IP("127.0.0.1"))
    s.close()
    assert fam == "IPv4 only" and Spy.calls == []  # no option at all on an IPv4 socket, as 0.3.0


# --- 3a-2: the fall back ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["no-socket", "no-v6only"])
def test_r_fallback_when_the_system_refuses_the_socket_or_the_option(monkeypatch: pytest.MonkeyPatch,
                                                                    capsys: pytest.CaptureFixture[str],
                                                                    how: str) -> None:
    real = socket.socket

    class Refuse(real):  # type: ignore[misc, valid-type]
        def __init__(self, family: int = -1, *a: Any, **k: Any) -> None:
            if how == "no-socket" and family == socket.AF_INET6:
                raise OSError(97, "Address family not supported by protocol")
            super().__init__(family, *a, **k)

        def setsockopt(self, level: int, opt: int, value: Any, *rest: Any) -> None:
            if how == "no-v6only" and opt == socket.IPV6_V6ONLY:
                raise OSError(92, "Protocol not available")
            super().setsockopt(level, opt, value, *rest)

    monkeypatch.setattr(listen.socket, "socket", Refuse)
    port = free_port()
    got: list[Any] = []
    listen._open("syslog", port, [IP("127.0.0.1"), IP("2001:db8::5")], None, got.append)
    try:
        with real(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(updown(1), ("127.0.0.1", port))
        wait(got, 1)
    finally:
        listen._close()
    err = capsys.readouterr().err
    assert [str(e.source) for e in got] == ["127.0.0.1"]
    assert f"on UDP port {port}, IPv4 only." in err
    assert "bogo: on syslog: IPv6 is not available on this computer, so nothing from 2001:db8::5 can arrive." in err


def test_r_fallback_line_not_said_when_address_is_given(monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(socket, "has_ipv6", False)
    listen._open("syslog", free_port(), [IP("127.0.0.1"), IP("2001:db8::5")], None, print, IP("127.0.0.1"))
    listen._close()
    assert "IPv6 is not available" not in capsys.readouterr().err


def test_r_fallback_line_does_not_name_a_mapped_entry_as_ipv6(monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    # S3a-2: a mapped entry is matched as its IPv4 address, so it CAN arrive on the IPv4 fall back
    monkeypatch.setattr(socket, "has_ipv6", False)
    listen._open("syslog", free_port(), [Device(name="m4", ip=IP("::ffff:127.0.0.1"))], None, print)
    listen._close()
    assert "IPv6 is not available" not in capsys.readouterr().err


# --- 3a-3, 3a-5, S3a-1: the sender ------------------------------------------------------------------------------

@pytest.mark.parametrize("given, want", [
    (("::ffff:192.0.2.1", 514, 0, 0), "192.0.2.1"), (("::FFFF:C000:201", 514, 0, 0), "192.0.2.1"),
    (("FE80::DB8:1%ETH0", 514, 0, 2), "fe80::db8:1"), (("fe80::db8:1%12", 514, 0, 12), "fe80::db8:1"),
    (("2001:DB8::A", 514, 0, 0), "2001:db8::a"), (("192.0.2.1", 514), "192.0.2.1"),
    (("::192.0.2.1", 514, 0, 0), "::c000:201"),  # IPv4-compatible is not IPv4-mapped
])
def test_r_sender(given: tuple[Any, ...], want: str) -> None:
    assert str(listen._sender(given)) == want


@pytest.mark.parametrize("bad", [("not an address", 1), ("", 1), ("::ffff:fe80::1", 1)])
def test_r_sender_refuses_with_value_error(bad: tuple[Any, ...]) -> None:
    with pytest.raises(ValueError):
        listen._sender(bad)


def test_r_replay_reads_a_zone_and_a_mapped_form_as_a_live_sender(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # S3a-1
    replay_dir(tmp_path, monkeypatch, [{"from": "::ffff:192.0.2.1", "event": EV},
                                       {"from": "fe80::db8:1%eth0", "event": dict(EV, source="fe80::db8:1")}])
    got: list[Any] = []
    listen._open("syslog", 45514, [IP("192.0.2.1"), IP("fe80::db8:1")], None, got.append)
    counts = listen.listen()
    assert (counts[0].received, counts[0].not_from, counts[0].handled) == (2, 0, 2)


def test_r_save_writes_plain_ipv4_and_no_zone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    got: list[Any] = []
    lis = listen._Listener("syslog", 5514, [IP("192.0.2.1"), IP("fe80::db8:1")], None, got.append)
    monkeypatch.setattr(lis, "event", lambda e, wait: got.append(e))
    lis.packet(updown(1), ("::ffff:192.0.2.1", 5514, 0, 0))
    lis.packet(updown(2), ("fe80::db8:1%eth0", 5514, 0, 2))
    rows = [json.loads(x) for x in (tmp_path / "listen" / "syslog.txt").read_text(encoding="utf-8").splitlines()]
    assert [r["from"] for r in rows] == ["192.0.2.1", "fe80::db8:1"]
    assert [r["event"]["source"] for r in rows] == ["192.0.2.1", "fe80::db8:1"]


def test_r_mapped_device_gets_its_name_and_its_community(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_traps import V2_BINDS, _msg, _v2_pdu, v2c
    got: list[Any] = []
    lis = listen._Listener("trap", 162, [Device(name="r4", ip=IP("192.0.2.1"))], None, got.append)
    monkeypatch.setattr(lis, "event", lambda e, wait: got.append(e))
    lis.communities = {"192.0.2.1": "example"}
    lis.packet(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS[:1])), ("::ffff:192.0.2.1", 162, 0, 0))
    lis.packet(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS[:1]), "wrong"), ("::ffff:192.0.2.1", 162, 0, 0))
    assert [(str(t.source), t.device) for t in got] == [("192.0.2.1", "r4")] and lis.count.not_from == 1


def test_r_inform_from_ipv4_on_the_socket_of_both_families_is_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_traps import V2_BINDS, _msg, _v2_pdu, v2c
    port = v6_free_port()
    got: list[Any] = []
    listen._open("trap", port, [IP("127.0.0.1")], None, got.append)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            s.settimeout(5.0)
            s.sendto(_msg(v2c, _v2_pdu(v2c.InformRequestPDU, V2_BINDS[:1])), ("127.0.0.1", port))
            reply, frm = s.recvfrom(65535)
        wait(got, 1)
    finally:
        listen._close()
    assert frm == ("127.0.0.1", port) and reply and [str(t.source) for t in got] == ["127.0.0.1"]


# --- 3a-4, 3a-7, the orchestrator's ruling on S3a-4 -----------------------------------------------------------

def test_r_device_zone_sentence() -> None:
    with pytest.raises(ValueError) as e:
        listen._Listener("syslog", 514, [Device(name="c6", ip=IP("fe80::1%12"))], None, print)
    assert str(e.value) == ("on syslog: the device c6 has the address fe80::1%12, which carries a zone (%12). A listener "
                            "does not tell one link from another: write the address without its zone, fe80::1.")


@pytest.mark.parametrize("address", ["2001:db8::1%eth0", "::1%1"])
def test_r_address_with_a_zone_is_refused_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    # orchestrator's ruling on S3a-4: refused, one sentence, before any port, under --replay too
    replay_dir(tmp_path, monkeypatch, [])
    with pytest.raises(ValueError):
        listen._open("syslog", 45514, [IP("2001:db8::5")], None, print, IP(address))


@pytest.mark.parametrize("address", ["fe80::1", "FE80::1", "febf::1", "fe80::1%eth0"])
def test_r_link_local_address_refused_under_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    replay_dir(tmp_path, monkeypatch, [])
    with pytest.raises(ValueError, match="is a link-local address"):
        listen._open("syslog", 45514, [IP("2001:db8::5")], None, print, address)


def test_r_ipv4_link_local_address_is_not_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replay_dir(tmp_path, monkeypatch, [])  # S3a-3: fe80::/10 only
    listen._open("syslog", 45514, [IP("192.0.2.1")], None, print, IP("169.254.1.1"))


# --- 3a-6, 3a-8 ----------------------------------------------------------------------------------------------

def test_r_empty_from_names_both_families() -> None:
    with pytest.raises(ValueError) as e:
        listen._Listener("syslog", 514, [], None, print)
    assert str(e.value).endswith('To listen to everybody, write: from [0.0.0.0/0, ip"::/0"]')


def test_r_ipv4_net_does_not_take_a_mapped_or_compatible_ipv6_sender() -> None:
    lis = listen._Listener("syslog", 514, [Net("0.0.0.0/0")], None, print)
    assert not lis.accepts(listen._sender(("::192.0.2.1", 1, 0, 0)))
    assert lis.accepts(listen._sender(("::ffff:192.0.2.1", 1, 0, 0)))


def test_r_start_line_keeps_its_0_3_0_words_and_record_row(capsys: pytest.CaptureFixture[str]) -> None:
    port = free_port()
    before = len(device._RECORD)
    listen._open("syslog", port, [IP("127.0.0.1")], None, print)
    listen._close()
    lines = capsys.readouterr().err.splitlines()
    assert lines == [f"bogo: listening for syslog on UDP port {port}, IPv4 and IPv6. If nothing arrives, check the "
                     "firewall of this computer."]
    assert device._RECORD[before].command == f"listen syslog port {port}"


# --- S3a-11: the exclusive option on Windows ------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="SO_EXCLUSIVEADDRUSE is a Windows option")
@pytest.mark.parametrize("address", [None, "127.0.0.1", "::1"])
def test_r_a_port_held_by_a_3a_listener_gives_a_true_sentence(address: str | None) -> None:
    # A second program asks for a port a 3a listener holds. The sentence must not speak of ports below 1024.
    first, _ = listen._bind("syslog", 0)
    port = first.getsockname()[1]
    try:
        with pytest.raises(RuntimeError) as e:
            s, _ = listen._bind("syslog", port, None if address is None else IP(address))
            s.close()
    finally:
        first.close()
    assert "below 1024" not in str(e.value), str(e.value)
