"""Syslog over TCP: on syslog tcp port N ... (DESIGN.md 91.20, step 3b, P3-B1 to P3-B11).

Written from the contract. Every connection goes to 127.0.0.1 or ::1 on a high port picked free by the
test, and the sender is the test itself. A test that needs ::1 skips, with its reason, on a machine that
has none (P3-G1). The real streams of tests/real_packets are sent chunk by chunk as they were saved, so
the listener, not the test, joins the message that is split across two chunks.
"""
from __future__ import annotations

import json
import socket
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from test_listen import _both, _build_and_run, _out, free_port, prog, updown
from test_real_packets import files, frames, lines, syslog

# a thread of a listener that dies with an error fails the test; it is never only a warning (91.20, Linux 3)
pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

TCP_FILES = files("syslog-tcp")
MESSAGES = {"syslog-tcp-ipv4-rfc3164.hex.txt": 30, "syslog-tcp-ipv6-rfc3164.hex.txt": 31,
            "syslog-tcp-ipv4-rfc5424.hex.txt": 31, "syslog-tcp-ipv6-rfc5424.hex.txt": 30}


# --- helpers -------------------------------------------------------------------------------------------

def tcp_port(to: str = "127.0.0.1") -> int:
    """A free TCP port on `to`, or a skip that says why when `to` is ::1 and the machine has no IPv6 loopback."""
    family = socket.AF_INET6 if ":" in to else socket.AF_INET
    try:
        s = socket.socket(family, socket.SOCK_STREAM)
        s.bind((to, 0))
    except OSError as e:
        pytest.skip(f"this machine has no IPv6 loopback ::1 ({e}), so a listener cannot be tried over IPv6 here")
    p = int(s.getsockname()[1])
    s.close()
    return p


def _tcp(monkeypatch: pytest.MonkeyPatch, sources: Any, port: int, address: Any = None) -> list[Any]:
    """Open one TCP syslog listener in this process; its events are kept in a list in place of a block."""
    from bogolang import listen
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    listen._reset()
    got: list[Any] = []
    listen._open("syslog", port, sources, None, got.append, address, "tcp")
    return got


def _count() -> Any:
    from bogolang import listen
    return listen._LISTENERS[-1].count


def _until(test: Callable[[], bool], seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not test() and time.monotonic() < end:
        time.sleep(0.02)


@contextmanager
def _connect(to: str, port: int) -> Iterator[socket.socket]:
    s = socket.create_connection((to, port), timeout=5)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    try:
        yield s
    finally:
        s.close()


def _ended(s: socket.socket) -> bool:
    """Did the listener close this connection?"""
    s.settimeout(5)
    try:
        return s.recv(1) == b""
    except (ConnectionResetError, ConnectionAbortedError):
        return True
    except TimeoutError:
        return False


def octets(message: bytes) -> bytes:
    return str(len(message)).encode() + b" " + message


def _stream(name: str) -> bytes:
    return b"".join(r[4] for r in lines(name))


# --- the real streams of one switch -----------------------------------------------------------------

@pytest.mark.parametrize("name", TCP_FILES)
@pytest.mark.parametrize("to", ["127.0.0.1", "::1"])
def test_real_streams_sent_chunk_by_chunk_are_joined_by_the_listener(monkeypatch: pytest.MonkeyPatch,
                                                                   name: str, to: str) -> None:
    from bogolang import listen
    from bogolang.net import IP
    rows = lines(name)
    wanted = frames(_stream(name))
    assert len(wanted) == MESSAGES[name]
    port = tcp_port(to)
    got = _tcp(monkeypatch, [IP(to)], port)
    try:
        with _connect(to, port) as s:
            for r in rows:
                s.sendall(r[4])
                time.sleep(0.02)  # each chunk as it arrived, so the split message comes in two reads
            _until(lambda: len(got) >= len(wanted))
    finally:
        (c,) = listen._close()
    assert [e.raw for e in got] == [m.decode("utf-8") for m in wanted]
    assert {str(e.source) for e in got} == {to}
    assert (c.received, c.handled, c.not_from, c.unreadable, c.too_many) == (MESSAGES[name], MESSAGES[name], 0, 0, 0)
    for e, m in zip(got, wanted):  # P3-B9 over TCP: the message id fills .code and .mnemonic
        f = syslog(m)
        msgid = f["msgid"].decode() if f["form"] == "5424" and f["msgid"] != b"-" else ""
        assert (e.code, e.mnemonic) == (msgid, msgid)


def test_a_real_stream_one_byte_per_send_gives_the_same_events(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.net import IP
    name = "syslog-tcp-ipv4-rfc5424.hex.txt"
    stream, wanted = _stream(name), frames(_stream(name))
    port = tcp_port()
    got = _tcp(monkeypatch, IP("127.0.0.1"), port)
    try:
        with _connect("127.0.0.1", port) as s:
            for i in range(len(stream)):
                s.sendall(stream[i:i + 1])
            _until(lambda: len(got) >= len(wanted), 30)
    finally:
        (c,) = listen._close()
    assert [e.raw.encode() for e in got] == wanted
    assert (c.received, c.unreadable) == (len(wanted), 0)


class _Fake:
    """A connection that gives the reads it is told to give, then the end."""
    def __init__(self, reads: list[bytes]) -> None:
        self.reads = reads
        self.closed = False

    def recv(self, n: int) -> bytes:
        return self.reads.pop(0) if self.reads else b""

    def close(self) -> None:
        self.closed = True


def _framed(reads: list[bytes]) -> tuple[list[bytes], Any, _Fake]:
    """The messages a TCP listener cuts out of these reads of one connection, its count and the connection."""
    import selectors
    from bogolang import listen
    from bogolang.net import IP
    lis = listen._Listener("syslog", 5514, IP("127.0.0.1"), None, print, True)
    out: list[bytes] = []
    lis.read = lambda data, source, address: out.append(data)  # type: ignore[method-assign]
    conn, k, sel = _Fake(list(reads)), listen._Conn(IP("127.0.0.1")), selectors.DefaultSelector()
    for _ in range(len(reads) + 1):
        if conn.closed:
            break
        lis.take(sel, conn, k)  # type: ignore[arg-type]
    sel.close()
    return out, lis.count, conn


def test_a_real_stream_cut_at_every_byte_gives_the_same_messages() -> None:
    stream = _stream("syslog-tcp-ipv4-rfc5424.hex.txt")
    wanted = frames(stream)
    for i in range(1, len(stream)):
        out, c, _ = _framed([stream[:i], stream[i:]])
        assert out == wanted, i
        assert (c.received, c.unreadable) == (len(wanted), 0), i


# --- framing ----------------------------------------------------------------------------------------

def test_line_end_framing_and_both_framings_on_one_connection() -> None:
    a, b, c = updown(1), updown(2), updown(3)
    out, count, conn = _framed([a + b"\n" + b + b"\n"])
    assert out == [a, b] and count.unreadable == 0
    out, count, _ = _framed([octets(a) + b + b"\n" + octets(c), b"<14>Nov 17 08:00:00 r9 four\r\n"])
    assert out == [a, b, c, b"<14>Nov 17 08:00:00 r9 four\r"]  # the reader drops the \r (logs.packet_event)
    assert (count.received, count.unreadable) == (4, 0)


@pytest.mark.parametrize("bad", [b"hello\n", b" 12 <14>x", b"\x00\x00", b"-5 <14>xxxxx"])
def test_a_frame_of_no_known_form_ends_the_connection(bad: bytes) -> None:
    out, c, conn = _framed([octets(updown(1)) + bad + octets(updown(2))])
    assert out == [updown(1)] and conn.closed
    assert (c.received, c.unreadable) == (1, 1)


@pytest.mark.parametrize("bad", [b"123456 ", b"65536 ", b"0 ", b"012 <14>x", b"12a <14>x", b"999999"])
def test_a_length_too_long_too_wide_or_not_a_length_ends_the_connection(bad: bytes) -> None:
    out, c, conn = _framed([bad])
    assert out == [] and conn.closed and (c.received, c.unreadable) == (0, 1)


def test_the_longest_message_passes_and_one_byte_more_ends_the_connection() -> None:
    from bogolang import listen
    longest = b"<14>" + b"a" * (listen._MAX_MESSAGE - 4)
    out, c, conn = _framed([octets(longest), longest + b"\n"])
    assert out == [longest, longest] and (c.received, c.unreadable) == (2, 0)
    out, c, conn = _framed([octets(longest + b"a")])
    assert out == [] and conn.closed and c.unreadable == 1
    out, c, conn = _framed([longest + b"a"])  # a line with no line feed within the limit
    assert out == [] and conn.closed and c.unreadable == 1


def test_a_connection_that_ends_in_the_middle_of_a_message_counts_one_unreadable() -> None:
    out, c, conn = _framed([octets(updown(1)) + b"40 <14>Nov 17"])
    assert out == [updown(1)] and conn.closed and (c.received, c.unreadable) == (1, 1)
    out, c, conn = _framed([octets(updown(1))])  # an end between messages is a plain end
    assert out == [updown(1)] and conn.closed and c.unreadable == 0


# --- live connections ---------------------------------------------------------------------------------

def test_the_start_line_says_tcp(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import listen
    from bogolang.net import IP
    port = tcp_port()
    _tcp(monkeypatch, IP("127.0.0.1"), port)
    listen._close()
    assert f"bogo: listening for syslog on TCP port {port}, IPv4 and IPv6." in capsys.readouterr().err


def test_a_message_that_starts_and_never_ends_is_cut_and_a_quiet_connection_is_kept(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.net import IP
    monkeypatch.setattr(listen, "_UNFINISHED", 0.5)
    port = tcp_port()
    got = _tcp(monkeypatch, IP("127.0.0.1"), port)
    try:
        with _connect("127.0.0.1", port) as quiet, _connect("127.0.0.1", port) as stuck:
            quiet.sendall(octets(updown(1)))
            stuck.sendall(b"100 <14>Nov 17 08:00:00 r9 never ends")
            assert _ended(stuck)
            time.sleep(1.2)  # well past the limit, with nothing started
            quiet.sendall(octets(updown(2)))
            _until(lambda: len(got) >= 2)
    finally:
        (c,) = listen._close()
    assert [e.raw.encode() for e in got] == [updown(1), updown(2)]
    assert (c.received, c.unreadable) == (2, 1)


def test_one_connection_more_than_the_limit_is_closed_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.net import IP
    monkeypatch.setattr(listen, "_MAX_CONNECTIONS", 3)
    port = tcp_port()
    got = _tcp(monkeypatch, IP("127.0.0.1"), port)
    try:
        with _connect("127.0.0.1", port) as a, _connect("127.0.0.1", port) as b, _connect("127.0.0.1", port) as c:
            for s, n in ((a, 1), (b, 2), (c, 3)):
                s.sendall(octets(updown(n)))
            _until(lambda: len(got) >= 3)
            with _connect("127.0.0.1", port) as d:
                assert _ended(d)
            a.sendall(octets(updown(4)))
            _until(lambda: len(got) >= 4)
    finally:
        (count,) = listen._close()
    assert sorted(e.raw.encode() for e in got) == sorted(updown(n) for n in (1, 2, 3, 4))
    assert (count.received, count.too_many, count.not_from) == (4, 1, 0)


def test_the_connection_limit_is_a_named_constant() -> None:
    from bogolang import listen
    assert (listen._MAX_CONNECTIONS, listen._MAX_MESSAGE, listen._UNFINISHED) == (500, 65_535, 30.0)


def test_a_refused_peer_is_closed_at_once_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.net import IP
    port = tcp_port()
    got = _tcp(monkeypatch, IP("192.0.2.1"), port)
    try:
        with _connect("127.0.0.1", port) as s:
            s.sendall(octets(updown(1)))
            assert _ended(s)
    finally:
        (c,) = listen._close()
    assert got == [] and (c.received, c.not_from, c.unreadable) == (0, 1, 0)


def test_two_connections_from_one_sender_each_give_their_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.device import Device
    from bogolang.net import IP
    port = tcp_port()
    got = _tcp(monkeypatch, Device(name="r1", ip=IP("127.0.0.1")), port)
    try:
        with _connect("127.0.0.1", port) as a, _connect("127.0.0.1", port) as b:
            a.sendall(octets(updown(1))[:20])
            b.sendall(octets(updown(2)))
            _until(lambda: len(got) >= 1)
            a.sendall(octets(updown(1))[20:])
            _until(lambda: len(got) >= 2)
    finally:
        (c,) = listen._close()
    assert [e.raw.encode() for e in got] == [updown(2), updown(1)]
    assert {(str(e.source), e.device) for e in got} == {("127.0.0.1", "r1")}
    assert (c.received, c.unreadable) == (2, 0)


def test_closing_the_listener_closes_its_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.net import IP
    port = tcp_port()
    got = _tcp(monkeypatch, IP("127.0.0.1"), port)
    with _connect("127.0.0.1", port) as a, _connect("127.0.0.1", port) as b:
        a.sendall(octets(updown(1)))
        b.sendall(b"200 <14>Nov 17 08:00:00 r9 half")
        _until(lambda: len(got) >= 1)
        listen._close()
        assert _ended(a) and _ended(b)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=2).close()


def test_tcp_without_a_port_from_python_is_refused() -> None:
    from bogolang import listen
    from bogolang.net import IP
    with pytest.raises(ValueError, match="^on syslog tcp needs a port. Makers send syslog over TCP to different ports"):
        listen.__bogo_on_syslog__({}, "x", None, IP("127.0.0.1"), None, None, "tcp")


def test_a_udp_and_a_tcp_port_of_one_number_are_two_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import listen
    from bogolang.net import IP
    port = tcp_port()
    _tcp(monkeypatch, IP("127.0.0.1"), port)
    try:
        listen._open("syslog", port, IP("127.0.0.1"), None, print)  # UDP on the same number: allowed
        with pytest.raises(RuntimeError) as e:
            listen._open("syslog", port, IP("127.0.0.1"), None, print, None, "tcp")
        assert str(e.value) == (f"on syslog: TCP port {port} is already used by `on syslog tcp` in this program. "
                                "Give one of them another port.")
        with pytest.raises(RuntimeError) as e:
            listen._open("trap", port, IP("127.0.0.1"), None, print)
        assert str(e.value) == (f"on trap: port {port} is already used by `on syslog` in this program. "
                                "Give one of them another port.")
    finally:
        counts = listen._close()
    assert len(counts) == 2


def test_save_then_replay_of_a_tcp_listener_uses_its_own_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import device, listen
    from bogolang.net import IP
    port = tcp_port()
    got = _tcp(monkeypatch, IP("127.0.0.1"), port)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    try:
        with _connect("127.0.0.1", port) as s:
            s.sendall(octets(updown(1)) + octets(updown(2)))
            _until(lambda: len(got) >= 2)
    finally:
        listen._close()
    assert sorted(p.name for p in (tmp_path / "listen").iterdir()) == ["syslog-tcp.txt"]
    saved = [json.loads(x) for x in (tmp_path / "listen" / "syslog-tcp.txt").read_text(encoding="utf-8").splitlines()]
    assert [x["from"] for x in saved] == ["127.0.0.1", "127.0.0.1"]
    assert any(r.device == f"syslog-tcp:{port}" for r in device._RECORD)
    # the replay of the TCP listener reads that file, and a UDP listener does not
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    again: list[Any] = []
    listen._open("syslog", port, IP("127.0.0.1"), None, again.append, None, "tcp")
    with pytest.raises(FileNotFoundError, match=r"syslog\.txt is missing"):
        listen._open("syslog", port, IP("127.0.0.1"), None, again.append)
    _until(lambda: len(again) >= 2)
    listen._close()
    assert [e.raw for e in again] == [e.raw for e in got]


def test_a_program_with_a_udp_and_a_tcp_block_on_one_port_saves_and_replays_each_once(tmp_path: Path) -> None:
    port = free_port()
    # The blocks only print. Before the fix of DESIGN.md 91.20 ("a replayed block before its class") a block that
    # read Main.x here could fail under --replay; that fault is tested in tests/test_listen.py.
    text = prog("""\
        on syslog port PORT from 127.0.0.1 as e:
            print("got udp", e.message)
        on syslog tcp port PORT from 127.0.0.1 as t:
            print("got tcp", t.message)
        """, """\
        if os.environ.get("BOGO_REPLAY") is None:
            Tool.send_udp(PORT, b"<14>Nov 17 08:00:00 r9 over udp")
            c: socket.socket = socket.create_connection(("127.0.0.1", PORT))
            c.sendall(b"31 <14>Nov 17 08:00:00 r9 over tcp")
        Tool.show_counts(listen(3s))
        """, top="import os\n", PORT=port)
    live = tmp_path / "live"
    live.mkdir()
    p = _build_and_run(live, text, {"BOGO_SAVE_REPLAY": str(tmp_path / "saved")})
    assert p.returncode == 0, _both(p)
    assert sorted(_out(p)) == ["got tcp over tcp", "got udp over udp"], _both(p)
    assert f"on TCP port {port}" in p.stderr and f"on UDP port {port}" in p.stderr
    saved = tmp_path / "saved" / "listen"
    assert [len((saved / f).read_text(encoding="utf-8").splitlines()) for f in ("syslog.txt", "syslog-tcp.txt")] == [1, 1]
    again = tmp_path / "again"
    again.mkdir()
    r = _build_and_run(again, text, {"BOGO_REPLAY": str(tmp_path / "saved")})
    assert r.returncode == 0, _both(r)
    assert sorted(_out(r)) == ["got tcp over tcp", "got udp over udp"], _both(r)


# --- the form, written and refused --------------------------------------------------------------------

def _mistakes(line: str) -> list[tuple[str, str]]:
    from bogolang.parser import parse
    f = parse(f"edition 2027\n\n\nclass A:\n    {line}\n        pass\n", "a.bogo")
    return [(m.message, m.hint) for m in f.errors]


def test_the_form_and_its_refusals() -> None:
    assert _mistakes("on syslog tcp port 6514 address 192.0.2.1 from d matching \"UP\" as e:") == []
    assert _mistakes("on trap tcp port 5162 from d as t:") == [
        ("on trap takes no tcp", "Only syslog is heard over TCP: write on trap without tcp.")]
    assert _mistakes("on netflow tcp port 2055 from d as f:")[0][0] == "on netflow takes no tcp"
    port = ("on syslog tcp needs a port", "Makers send syslog over TCP to different ports, so there is no default. "
            "Write the port the devices send to: on syslog tcp port 6514 from devices as e:")
    assert _mistakes("on syslog tcp from d as e:") == [port]
    assert _mistakes("on syslog tcp address 192.0.2.1 from d as e:") == [port]
    assert _mistakes("tcp = 3") == []  # an ordinary name anywhere else


def test_the_written_form_keeps_the_old_one_and_adds_tcp_last() -> None:
    from bogolang.parser import parse
    from bogolang.writer import write
    src = ("edition 2027\n\n\nclass A:\n    on syslog port 514 from d as e:\n        pass\n"
           "    on syslog tcp \\\n        port 6514 from d as e:\n        pass\n")
    lines_ = write(parse(src, "a.bogo")).text.splitlines()
    assert lines_[4] == ('    def __bogo_on_5__(e: SyslogEvent, __bogo_r__: bool = __bogo_on_syslog__(locals(), '
                         '"__bogo_on_5__", 514, d, None, None)) -> None:  # type: ignore[misc]')
    assert lines_[6:8] == ['    def __bogo_on_7__(e: SyslogEvent, __bogo_r__: bool = __bogo_on_syslog__(locals(), '
                           '"__bogo_on_7__", \\', '6514, d, None, None, "tcp")) -> None:  # type: ignore[misc]']
    assert len(lines_) == len(src.splitlines())


# --- the message id of RFC 5424 (P3-B9) ----------------------------------------------------------------

def test_the_message_id_fills_code_and_mnemonic_unless_a_cisco_code_is_there() -> None:
    import datetime
    from bogolang import logs
    from bogolang.net import IP
    when = datetime.datetime(2026, 12, 16, tzinfo=datetime.timezone.utc)

    def read(text: str) -> tuple[str, str, str, str]:
        e = logs.packet_event(text.encode(), IP("192.0.2.14"), when)
        return e.code, e.mnemonic, e.facility, e.message
    assert read("<190>1 2026-12-16T07:14:20Z lab-sw mgd 3695 UI_COMMIT_PROGRESS [x@1 a=\"b\"] Commit") == (
        "UI_COMMIT_PROGRESS", "UI_COMMIT_PROGRESS", "mgd", "Commit")
    assert read("<190>1 2026-12-16T07:14:20Z lab-sw mgd 3695 - - Commit") == ("", "", "mgd", "Commit")
    assert read("<187>1 2026-12-16T07:14:20Z r9 - - ID47 - %LINK-3-UPDOWN: Interface Gi0/1, changed state to down") \
        == ("LINK-3-UPDOWN", "UPDOWN", "LINK", "Interface Gi0/1, changed state to down")


def test_a_tcp_port_held_by_another_program_is_said_with_the_tcp_form() -> None:
    from bogolang import listen
    port = tcp_port()
    h = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        h.bind(("0.0.0.0", port))
        h.listen()
        with pytest.raises(RuntimeError) as e:
            listen._bind("syslog", port, None, True)
    finally:
        h.close()
    said = str(e.value)
    assert said.startswith(f"on syslog: TCP port {port} cannot be opened: another program already holds it"), said
    assert f"on syslog tcp port {port + 5000} ..." in said, said
