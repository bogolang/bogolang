"""Independent tests of step 3b of 0.4.0, syslog over TCP (DESIGN.md 91.20, P3-B1 to P3-B11, S3b-1 to S3b-13).

Where they came from: the cases of the first part were written by the independent reviewer of step 3b from the
contract (review-3b, tests_review/test_review_3b.py, 2026-12-16). They were moved here in the fix round of
2026-12-17 with only their paths adapted, and the cases the rulings of that round changed made to say the
ruling: an empty line between line-end messages is skipped (R10), the connection limit is 500 on every system
(R1). The second part was added in the fix round so that every planted fault of the review that is not
equivalent to the right code is caught (R3 to R5, R11, R12), with the tests of R2, R6, R7 and R8.

Sockets on 127.0.0.1 only. No sender but the test itself.
"""
from __future__ import annotations

import datetime
import errno
import selectors
import socket
import struct
import threading
import time
import types
from typing import Any

import pytest

from bogolang import listen, logs
from bogolang.net import IP
from test_listen import updown
from test_listen_tcp import _connect, _ended, _Fake, _framed, _until, octets, tcp_port


# a thread of a listener that dies with an error fails the test; it is never only a warning (91.20, Linux 3)
pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    listen._reset()
    yield
    listen._reset()


def opened(port: int, matching: str | None = None) -> list[Any]:
    got: list[Any] = []
    listen._open("syslog", port, IP("127.0.0.1"), matching, got.append, None, "tcp")
    return got


# === the reviewer's cases ================================================================================

# --- _frame at its edges ----------------------------------------------------------------------------

@pytest.mark.parametrize("data,want", [
    (b"1", (None, 0)), (b"12345", (None, 0)), (b"123456", (None, -1)), (b"100000 ", (None, -1)),
    (b"1<14>x", (None, -1)), (b"65535 ", (None, 0)), (b"65536 ", (None, -1)), (b"00001 x", (None, -1)),
    (b"3 a\nb", (b"a\nb", 5)), (b"<14>a\x00b\n", (b"<14>a\x00b", 8)),
    (b"<" + b"a" * 65534, (None, 0)), (b"<" + b"a" * 65535, (None, -1)), (b"<" + b"a" * 65534 + b"\n", (b"<" + b"a" * 65534, 65536)),
    # R10: an empty line is given as b"" and skipped (the reviewer's two cases said the 0.4.0 text before the ruling)
    (b"\n<14>x\n", (b"", 1)), (b"\r\n", (b"", 2)),
    # added in the fix round
    (b"\r", (None, 0)), (b"\rx", (None, -1)),  # a lone carriage return waits for its line feed; anything else ends
    (b"1<", (None, -1)), (b"12a", (None, -1)),  # a digit then no digit ends at once, short as it is (P4)
    (b"x", (None, -1)), (b"\x00", (None, -1)),  # an unknown first byte ends at once, it never waits (P8)
    (b"<" + b"a" * 65535 + b"\n", (None, -1)),  # the line feed one byte past the limit is not looked for (P5)
])
def test_frame_edges(data: bytes, want: tuple[bytes | None, int]) -> None:
    assert listen._frame(bytearray(data)) == want


def test_an_octet_frame_that_holds_a_line_feed_is_one_message() -> None:
    m = b"<14>Nov 17 08:00:00 r9 one\ntwo"
    out, c, _ = _framed([octets(m) + octets(updown(1))])
    assert out == [m, updown(1)] and (c.received, c.unreadable) == (2, 0)


@pytest.mark.parametrize("empty", [b"\n", b"\r\n", b"\n\n\r\n"])
def test_an_empty_line_between_line_end_messages_is_skipped(empty: bytes) -> None:
    """The reviewer's case documented that an empty line ended the connection (P3-B6 as first written). By R10
    it is skipped: it is no message, it does not end the connection, it counts nothing."""
    out, c, conn = _framed([updown(1) + b"\n" + empty + updown(2) + b"\n", empty])
    assert out == [updown(1), updown(2)]
    assert (c.received, c.unreadable) == (2, 0)


def test_an_empty_line_split_across_two_reads() -> None:
    out, c, _ = _framed([updown(1) + b"\r\n\r", b"\n" + updown(2) + b"\n"])
    assert out == [updown(1) + b"\r", updown(2)] and (c.received, c.unreadable) == (2, 0)


def test_many_messages_in_one_read() -> None:
    data = b"".join(octets(updown(i % 50 + 1)) for i in range(3000))
    t = time.monotonic()
    out, c, _ = _framed([data])
    assert len(out) == 3000 and c.unreadable == 0
    assert time.monotonic() - t < 5


def test_a_long_line_fed_one_byte_per_read_is_not_quadratic() -> None:
    """65 000 one-byte reads of a line with no line feed yet: each read scans the whole buffer again."""
    line = b"<14>" + b"a" * 64_996
    t = time.monotonic()
    out, c, _ = _framed([line[i:i + 1] for i in range(len(line))] + [b"\n"])
    took = time.monotonic() - t
    assert out == [line], took
    print("one byte per read, 65 000 reads:", round(took, 2), "s")


# --- the 30 s rule ------------------------------------------------------------------------------------

def test_a_message_that_trickles_one_byte_at_a_time_is_still_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    """P3-B5: 30 s on a message that has started and not ended. A peer that sends one byte per (limit - a bit)
    must not hold the buffer for ever."""
    monkeypatch.setattr(listen, "_UNFINISHED", 0.6)
    port = tcp_port()
    opened(port)
    with _connect("127.0.0.1", port) as s:
        s.sendall(b"60000 <14>")
        start = time.monotonic()
        ended = False
        while time.monotonic() - start < 3:
            try:
                s.sendall(b"a")
            except OSError:
                ended = True
                break
            time.sleep(0.2)
            s.settimeout(0.01)
            try:
                if s.recv(1) == b"":
                    ended = True
                    break
            except TimeoutError:
                pass
            except OSError:
                ended = True
                break
    (c,) = listen._close()
    assert ended and c.unreadable == 1


# --- the connection limit (R1: 500 on every system) ----------------------------------------------------

def test_the_connection_limit_is_500_on_every_system() -> None:
    assert listen._MAX_CONNECTIONS == 500
    assert not hasattr(listen, "_WINDOWS_SELECT")


def test_the_limit_in_use_is_the_constant(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the constant patched, the listener holds exactly that many: no per-system number under it. The
    reviewer's case used 600; the Linux suite of 2026-12-17 showed 600 client sockets pass the open-file limit of a
    normal machine (1 024), so the constant is patched to 40, a number every system holds."""
    monkeypatch.setattr(listen, "_MAX_CONNECTIONS", 40)
    port = tcp_port()
    opened(port)
    socks = []
    try:
        for _ in range(41):
            socks.append(socket.create_connection(("127.0.0.1", port), timeout=5))
        _until(lambda: listen._LISTENERS[-1].count.too_many >= 1, 10)
        time.sleep(0.5)
        c = listen._LISTENERS[-1].count
        alive = listen._LISTENERS[-1].thread.is_alive()
    finally:
        for s in socks:
            s.close()
    (c,) = listen._close()
    assert alive and c.too_many == 1, (c.too_many, alive)


# --- accept fails (the open-file limit) ---------------------------------------------------------------

def test_accept_that_fails_does_not_spin(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Imitates EMFILE: accept raises, the pending connection stays, the listening socket stays readable.
    R2: the thread waits 0.1 s after each refusal, and says so in one line, the first time only."""
    calls = [0]

    def failing(self: socket.socket) -> Any:
        calls[0] += 1
        raise OSError(errno.EMFILE, "Too many open files")
    port = tcp_port()
    opened(port)
    monkeypatch.setattr(socket.socket, "accept", failing)
    with _connect("127.0.0.1", port):
        time.sleep(1.0)
    alive = listen._LISTENERS[-1].thread.is_alive()
    monkeypatch.undo()
    (c,) = listen._close()
    print("accept calls in 1 s:", calls[0])
    assert alive
    assert 2 <= calls[0] < 50, f"the thread called accept {calls[0]} times in 1 s: it spins"
    err = [line for line in capsys.readouterr().err.splitlines() if "cannot take" in line]
    assert err == [f"bogo: on syslog tcp port {port}: the listener cannot take new connections: the system "
                   "refused: Too many open files."]
    assert (c.received, c.unreadable, c.too_many, c.not_from) == (0, 0, 0, 0)  # no count (R2)


@pytest.mark.parametrize("error", [BlockingIOError, InterruptedError, ConnectionAbortedError])
def test_an_accept_that_lost_its_connection_is_quiet(monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str], error: type) -> None:
    lis = listen._Listener("syslog", 5514, IP("127.0.0.1"), None, print, True)
    calls = [0]

    class Sock:
        def accept(self) -> Any:
            calls[0] += 1
            raise error()

        def fileno(self) -> int:
            return 5
    lis.sock = Sock()  # type: ignore[assignment]
    t = time.monotonic()
    for _ in range(20):
        lis.accept(selectors.DefaultSelector())
    assert time.monotonic() - t < 0.5 and calls[0] == 20  # no wait
    assert capsys.readouterr().err == ""


# --- an error inside one connection -------------------------------------------------------------------

def test_an_error_in_the_save_ends_one_connection_and_the_listener_lives(monkeypatch: pytest.MonkeyPatch) -> None:
    port = tcp_port()
    got = opened(port)
    real = listen._save
    boom = [True]

    def save(*a: Any) -> None:
        if boom[0]:
            boom[0] = False
            raise OSError("disk full")
        real(*a)
    monkeypatch.setattr(listen, "_save", save)
    with _connect("127.0.0.1", port) as s:
        s.sendall(octets(updown(1)) + octets(updown(2)))
        ended = _ended(s)
    with _connect("127.0.0.1", port) as s:
        s.sendall(octets(updown(3)))
        _until(lambda: len(got) >= 1)
    (c,) = listen._close()
    print("after a failed save:", c, [e.raw for e in got])
    assert ended and [e.raw.encode() for e in got] == [updown(3)]


# --- close ----------------------------------------------------------------------------------------------

def test_close_with_a_message_half_read_counts_it_and_ends_the_thread() -> None:
    """P3-B7/S3b-6: a connection cut in the middle of a message counts 1 unreadable. Closing the listener cuts it."""
    port = tcp_port()
    got = opened(port)
    lis = listen._LISTENERS[-1]
    with _connect("127.0.0.1", port) as s, _connect("127.0.0.1", port) as q:
        s.sendall(octets(updown(1)) + b"40 <14>Nov 17")
        q.sendall(octets(updown(2)))
        _until(lambda: len(got) >= 2)
        (c,) = listen._close()
        assert _ended(s) and _ended(q)
    assert not lis.thread.is_alive()
    assert c.unreadable == 1, c


def test_a_reset_in_the_middle_of_a_message_counts_one() -> None:
    port = tcp_port()
    opened(port)
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(b"40 <14>Nov 17")
    time.sleep(0.3)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    s.close()
    _until(lambda: listen._LISTENERS[-1].count.unreadable >= 1, 5)
    (c,) = listen._close()
    assert c.unreadable == 1


def test_matching_works_over_tcp() -> None:
    port = tcp_port()
    got = opened(port, matching="r9 two")
    with _connect("127.0.0.1", port) as s:
        s.sendall(octets(b"<14>Nov 17 08:00:00 r9 one") + octets(b"<14>Nov 17 08:00:00 r9 two"))
        _until(lambda: len(got) >= 1)
        time.sleep(0.3)
    (c,) = listen._close()
    assert [e.message for e in got] == ["two"] and c.not_matching == 1 and c.received == 2


def test_a_missing_tcp_replay_file_names_it(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "listen").mkdir()
    (tmp_path / "listen" / "syslog.txt").write_text("", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="syslog-tcp.txt"):
        listen._open("syslog", 6514, IP("127.0.0.1"), None, print, None, "tcp")


# --- MSGID (P3-B9, R9) --------------------------------------------------------------------------------

WHEN = datetime.datetime(2026, 12, 16, tzinfo=datetime.timezone.utc)


def code_of(text: str) -> tuple[str, str]:
    e = logs.packet_event(text.encode(), IP("192.0.2.14"), WHEN)
    return e.code, e.mnemonic


def test_msgid_forms() -> None:
    assert code_of("<14>1 - h app - 12345 - x") == ("12345", "12345")
    assert code_of("<14>1 - h app - " + "A" * 32 + " - x") == ("A" * 32, "A" * 32)
    assert code_of("<14>1 - h app - !~ - x") == ("!~", "!~")  # the first and the last printable ASCII


def test_a_msgid_longer_than_rfc_5424_allows_is_kept_and_one_not_ascii_is_not() -> None:
    """RFC 5424 6.2.7: MSGID = NILVALUE / 1*32PRINTUSASCII. The lab switch sends one of 33 characters, so the length
    is not checked (R9 as ruled on 2026-12-17). A character outside printable ASCII is no message id."""
    assert code_of("<14>1 - h app - " + "A" * 33 + " - x") == ("A" * 33, "A" * 33)
    assert code_of("<14>1 - h app - UI_CONFIGURATION_REVISION_UPDATED - x")[0] == "UI_CONFIGURATION_REVISION_UPDATED"
    assert code_of("<14>1 - h app - \u00e9t\u00e9 - x") == ("", "")
    assert code_of("<14>1 - h app - ab\x7f - x") == ("", "")
    assert code_of("<14>1 - h app - - - x") == ("", "")


def test_cisco_code_in_5424_form_wins_over_msgid() -> None:
    assert code_of("<187>1 2026-12-16T07:14:20Z r9 - - ID47 - %LINK-3-UPDOWN: x") == ("LINK-3-UPDOWN", "UPDOWN")


# --- the word tcp in an old script --------------------------------------------------------------------

def _mistakes(body: str) -> list[str]:
    from bogolang.parser import parse
    f = parse(f"edition 2027\n\n\nclass A:\n{body}", "a.bogo")
    return [m.message for m in f.errors]


@pytest.mark.parametrize("line", [
    "    on syslog from tcp as e:\n        pass\n",
    "    on syslog port tcp from d as e:\n        pass\n",
    "    on syslog from d as tcp:\n        pass\n",
    "    on syslog from d matching tcp as e:\n        pass\n",
    "    on syslog address tcp from d as e:\n        pass\n",
    "    on trap from tcp as t:\n        pass\n",
    "    on netflow port tcp from d as f:\n        pass\n",
    "    tcp: int = 5\n",
    "    def tcp(self) -> None:\n        pass\n",
])
def test_tcp_as_an_old_name_is_still_accepted(line: str) -> None:
    assert _mistakes(line) == []


def test_tcp_as_old_name_written_as_before() -> None:
    """A header where tcp is a name of the script is written with no "tcp" argument."""
    from bogolang.parser import parse
    from bogolang.writer import write
    text = write(parse("edition 2027\n\n\nclass A:\n    on syslog port tcp from tcp as tcp:\n        pass\n", "a.bogo")).text
    line = text.splitlines()[4]
    assert line.endswith('"__bogo_on_5__", tcp, tcp, None, None)) -> None:  # type: ignore[misc]'), line


# === added in the fix round (2026-12-17) =================================================================

# --- the clock of a message that has started (P3-B5): P9, P10, P11 ----------------------------------------

def _clocked(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, list[float]]:
    """A TCP listener, one connection and a clock the test moves by hand."""
    now = [100.0]
    monkeypatch.setattr(listen, "time", types.SimpleNamespace(monotonic=lambda: now[0], sleep=time.sleep))
    lis = listen._Listener("syslog", 5514, IP("127.0.0.1"), None, print, True)
    lis.read = lambda data, source, address: None  # type: ignore[method-assign]
    return lis, listen._Conn(IP("127.0.0.1")), now


def test_the_clock_starts_with_a_message_and_not_again_while_it_trickles(monkeypatch: pytest.MonkeyPatch) -> None:
    lis, k, now = _clocked(monkeypatch)
    sel = selectors.DefaultSelector()
    lis.take(sel, _Fake([b"40 <14>Nov"]), k)  # type: ignore[arg-type]
    assert k.since == 100.0
    now[0] = 120.0
    lis.take(sel, _Fake([b" 17 08:00"]), k)  # type: ignore[arg-type]
    assert k.since == 100.0  # more of the same message: the clock goes on (P10)


def test_the_clock_starts_again_when_a_message_ends_and_the_next_has_begun(monkeypatch: pytest.MonkeyPatch) -> None:
    lis, k, now = _clocked(monkeypatch)
    sel = selectors.DefaultSelector()
    lis.take(sel, _Fake([octets(updown(1))[:10]]), k)  # type: ignore[arg-type]
    assert k.since == 100.0
    now[0] = 125.0
    lis.take(sel, _Fake([octets(updown(1))[10:] + b"40 <14>"]), k)  # type: ignore[arg-type]
    assert k.since == 125.0  # the first message ended; the second started now (P9)


def test_the_clock_stops_when_nothing_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    lis, k, now = _clocked(monkeypatch)
    sel = selectors.DefaultSelector()
    lis.take(sel, _Fake([octets(updown(1))[:10]]), k)  # type: ignore[arg-type]
    now[0] = 110.0
    lis.take(sel, _Fake([octets(updown(1))[10:]]), k)  # type: ignore[arg-type]
    assert k.since is None  # a quiet connection between messages has no clock (P11)


def test_expire_cuts_only_a_message_older_than_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    lis, k, now = _clocked(monkeypatch)
    sel = selectors.DefaultSelector()
    a, b = socket.socketpair()
    try:
        sel.register(a, selectors.EVENT_READ, k)
        k.data += b"40 <14>"
        k.since = 100.0
        now[0] = 100.0 + listen._UNFINISHED
        lis.expire(sel)
        assert a.fileno() != -1 and lis.count.unreadable == 0  # at the limit: kept
        now[0] += 0.01
        lis.expire(sel)
        assert a.fileno() == -1 and lis.count.unreadable == 1
    finally:
        a.close()
        b.close()
        sel.close()


# --- closing the listener closes its connections (P20), proved by the code and not by luck --------------

def test_closing_the_listener_closes_every_connection_it_held(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every socket the listener registers is kept here too, so none can be closed by the collector when the
    thread object is dropped: if they are closed after _close, the code closed them."""
    held: list[socket.socket] = []
    real = selectors.DefaultSelector

    class Keeping(real):  # type: ignore[misc, valid-type]
        def register(self, fileobj: Any, events: int, data: Any = None) -> Any:
            held.append(fileobj)
            return super().register(fileobj, events, data)
    monkeypatch.setattr(selectors, "DefaultSelector", Keeping)
    port = tcp_port()
    got = opened(port)
    lis = listen._LISTENERS[-1]
    with _connect("127.0.0.1", port) as s, _connect("127.0.0.1", port) as q:
        s.sendall(octets(updown(1)))
        q.sendall(octets(updown(2)))
        _until(lambda: len(got) >= 2)
        conns = [x for x in held if x is not lis.sock]
        assert len(conns) == 2 and all(x.fileno() != -1 for x in conns)
        listen._close()
        assert all(x.fileno() == -1 for x in conns)  # still referenced here: closed by the code
        assert _ended(s) and _ended(q)  # and the peers see the end


# --- a trap or a flow over TCP from Python is refused (P26) -------------------------------------------

@pytest.mark.parametrize("kind", ["trap", "netflow"])
def test_tcp_on_a_kind_other_than_syslog_from_python_is_refused(kind: str) -> None:
    with pytest.raises(ValueError, match="Only syslog is heard over TCP"):
        listen._open(kind, tcp_port(), IP("127.0.0.1"), None, print, None, "tcp")
    assert listen._LISTENERS == []


def test_an_unknown_transport_from_python_is_refused() -> None:
    with pytest.raises(ValueError, match="'sctp' is not known"):
        listen._open("syslog", tcp_port(), IP("127.0.0.1"), None, print, None, "sctp")


# --- a reset is an end (P27), on the fake connection, with no timing --------------------------------------

def test_a_reset_while_reading_is_an_end_and_a_half_message_counts_one() -> None:
    class Reset(_Fake):
        def recv(self, n: int) -> bytes:
            if self.reads:
                return self.reads.pop(0)
            raise ConnectionResetError(errno.ECONNRESET, "reset")
    lis = listen._Listener("syslog", 5514, IP("127.0.0.1"), None, print, True)
    lis.read = lambda data, source, address: None  # type: ignore[method-assign]
    conn, k = Reset([b"40 <14>Nov 17"]), listen._Conn(IP("127.0.0.1"))
    sel = selectors.DefaultSelector()
    lis.take(sel, conn, k)  # type: ignore[arg-type]
    lis.take(sel, conn, k)  # type: ignore[arg-type]
    assert conn.closed and lis.count.unreadable == 1


# --- the count of a TCP listener says TCP, and a sentence true for both causes (R6) ------------------------

def test_the_count_texts_of_udp_and_tcp() -> None:
    udp, tcp = listen.ListenCount("syslog", 514), listen.ListenCount("syslog", 6514)
    tcp._tcp = True
    assert repr(udp) == ("ListenCount(syslog port 514: 0 received, 0 handled, 0 not from the senders named, "
                         "0 not matching, 0 unreadable, 0 dropped because the blocks were too slow)")
    assert repr(tcp) == ("ListenCount(syslog TCP port 6514: 0 received, 0 handled, 0 not from the senders named, "
                         "0 not matching, 0 unreadable, 0 dropped because the blocks were too slow or more than "
                         "500 connections were open at once)")
    lis = listen._Listener("syslog", 6514, IP("127.0.0.1"), None, print, True)
    assert repr(lis.count) == repr(tcp)


def test_a_table_of_udp_and_tcp_counts_has_the_columns_of_0_3_0(capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang.output import table
    udp = listen._Listener("syslog", 514, IP("127.0.0.1"), None, print).count
    tcp = listen._Listener("syslog", 514, IP("127.0.0.1"), None, print, True).count
    table([udp, tcp])
    head = capsys.readouterr().out.splitlines()[0].split()
    assert head == ["kind", "port", "received", "handled", "not_from", "not_matching", "unreadable", "too_many"]


# --- a select that fails while the listener is open says so (R8) -----------------------------------------

def test_a_select_error_on_an_open_listener_says_one_line(monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    real = selectors.DefaultSelector

    class Failing(real):  # type: ignore[misc, valid-type]
        def select(self, timeout: float | None = None) -> Any:
            raise ValueError("too many file descriptors in select()")
    monkeypatch.setattr(selectors, "DefaultSelector", Failing)
    port = tcp_port()
    opened(port)
    lis = listen._LISTENERS[-1]
    assert lis.thread is not None
    lis.thread.join(5)
    assert not lis.thread.is_alive()
    listen._close()
    err = [line for line in capsys.readouterr().err.splitlines() if "stopped" in line]
    assert err == [f"bogo: on syslog tcp port {port}: the listener stopped, the system refused to wait for its "
                   "connections: too many file descriptors in select()."]


def test_a_normal_close_says_nothing_more_than_the_start_line(capsys: pytest.CaptureFixture[str]) -> None:
    port = tcp_port()
    got = opened(port)
    with _connect("127.0.0.1", port) as s:
        s.sendall(octets(updown(1)))
        _until(lambda: len(got) >= 1)
        listen._close()
    assert capsys.readouterr().err.splitlines() == [
        f"bogo: listening for syslog on TCP port {port}, IPv4 and IPv6. If nothing arrives, check the firewall of "
        "this computer."]


def test_the_thread_ends_when_the_socket_is_closed_under_it() -> None:
    port = tcp_port()
    opened(port)
    lis = listen._LISTENERS[-1]
    assert lis.sock is not None and lis.thread is not None
    lis.sock.close()  # closed, with no stop: the thread must see it and end
    lis.thread.join(5)
    assert not lis.thread.is_alive()


# --- a socket closed under the stream thread (found by the Linux suite, 91.20, Linux 3) -----------------------

def _hooked(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every exception that reaches threading.excepthook, kept here."""
    raised: list[Any] = []
    monkeypatch.setattr(threading, "excepthook", raised.append)
    return raised


def test_a_listener_closed_before_its_thread_starts_ends_quietly(monkeypatch: pytest.MonkeyPatch,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    """What test_the_start_line_says_tcp met on Linux by chance: the socket closed before the thread registered it."""
    raised = _hooked(monkeypatch)
    lis = listen._Listener("syslog", 5514, IP("127.0.0.1"), None, print, True)
    lis.sock, _ = listen._bind("syslog", tcp_port(), "127.0.0.1", True)
    lis.sock.close()
    t = threading.Thread(target=lis.stream)
    t.start()
    t.join(5)
    assert not t.is_alive() and raised == [] and capsys.readouterr().err == ""


def test_a_listener_closed_between_select_and_accept_ends_quietly(monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    raised = _hooked(monkeypatch)
    real = selectors.DefaultSelector

    class Closing(real):  # type: ignore[misc, valid-type]
        def select(self, timeout: float | None = None) -> Any:
            ready = super().select(timeout)
            if any(key.data is None for key, _ in ready):
                listen._LISTENERS[-1].sock.close()  # a connection waits: the listener is closed before the accept
            return ready
    monkeypatch.setattr(selectors, "DefaultSelector", Closing)
    port = tcp_port()
    opened(port)
    lis = listen._LISTENERS[-1]
    with _connect("127.0.0.1", port):
        lis.thread.join(5)
    assert not lis.thread.is_alive()
    listen._close()
    err = capsys.readouterr().err.splitlines()
    assert raised == [] and [line for line in err if "listening for" not in line] == []


def test_a_connection_closed_under_the_selector_is_dropped_and_the_listener_goes_on(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The connection is closed just before a select, so the select itself meets the closed socket (not a wake-up
    of a select already waiting, which reads it as an end)."""
    raised = _hooked(monkeypatch)
    held: list[socket.socket] = []
    close_one = threading.Event()
    real = selectors.DefaultSelector

    class Keeping(real):  # type: ignore[misc, valid-type]
        def register(self, fileobj: Any, events: int, data: Any = None) -> Any:
            held.append(fileobj)
            return super().register(fileobj, events, data)

        def select(self, timeout: float | None = None) -> Any:
            if close_one.is_set():
                close_one.clear()
                held[1].close()  # a connection closed under the selector
            return super().select(timeout)
    monkeypatch.setattr(selectors, "DefaultSelector", Keeping)
    port = tcp_port()
    got = opened(port)
    lis = listen._LISTENERS[-1]
    with _connect("127.0.0.1", port) as a, _connect("127.0.0.1", port) as b:
        a.sendall(octets(updown(1)))
        b.sendall(octets(updown(2)))
        _until(lambda: len(got) >= 2)
        close_one.set()
        _until(lambda: not close_one.is_set())
        time.sleep(0.8)
        survivor = b if held[2].getpeername()[1] == b.getsockname()[1] else a  # by port: the listener sees ::ffff:
        survivor.sendall(octets(updown(3)))
        _until(lambda: len(got) >= 3)
        alive = lis.thread.is_alive()
        listen._close()
    assert alive and len(got) == 3 and not lis.thread.is_alive()
    err = capsys.readouterr().err.splitlines()
    assert raised == [] and [line for line in err if "listening for" not in line] == []
