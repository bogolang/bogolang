"""DESIGN.md 62: seven changes, tested from the contract, not from the code.

1 dry_run(); 2 the access-list test judges the addresses first; 3 `bogo test FILE` reads `saved`
when there is no `replay`; 4 the hint for a lambda; 5 the template error no longer names fill();
6 a listener on one address; 7 display of ping loss, alert lasted and the syslog time.

Nothing here contacts another machine: pings are answered from saved files, listeners take
packets the program sends to 127.0.0.1, and a ping that is not answered from a file goes to
127.0.0.1 only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from conftest import PROJECT, code, in_main, make_build, show, where
from test_listen import _both, _build_and_run, _counts, _hex, _out, _run, free_port, prog, updown

from bogolang import device, flow
from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP
from bogolang.reach import Moment, ping
from bogolang.report import report
from bogolang.template import template
from bogolang.units import Duration


# --- helpers -------------------------------------------------------------------------------------


def bogo(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """The bogo command, run in folder, with no BOGO_ setting of the test process."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update({"PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"})
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def empty(tmp_path: Path) -> Path:
    """An empty folder for --replay: a session that a run would open fails instead of connecting."""
    p = tmp_path / "nothing-saved"
    p.mkdir(exist_ok=True)
    return p


def saved_ping(folder: Path, host: str, times: list[float | None]) -> None:
    """A saved ping answer, in the form of DESIGN.md 42 and 58.5."""
    p = folder / "reach" / f"ping_{host}.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"sent": len(times), "times_ms": times, "reason": ""}), encoding="utf-8")


# --- 1. dry_run() --------------------------------------------------------------------------------

DRY_PROG = code("""\
    edition 2027
    class Probe:
        @staticmethod
        def main(args: list[str]) -> None:
            print("dry", dry_run())

    class TestProbe:
        def test_dry_run_is_true_under_bogo_test(self) -> None:
            assert dry_run()
    """)


def test_dry_run_true_with_dry_false_without_and_true_under_bogo_test(tmp_path: Path) -> None:
    (tmp_path / "probe.bogo").write_text(DRY_PROG, encoding="utf-8")
    nothing = str(empty(tmp_path))
    r = bogo(tmp_path, "run", "--replay", nothing, "--dry", "probe.bogo")
    assert r.returncode == 0 and r.stdout.splitlines() == ["dry True"], r.stdout + r.stderr
    r = bogo(tmp_path, "run", "--replay", nothing, "probe.bogo")
    assert r.returncode == 0 and r.stdout.splitlines() == ["dry False"], r.stdout + r.stderr
    r = bogo(tmp_path, "test", "probe.bogo")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "test_dry_run_is_true_under_bogo_test" in r.stdout + r.stderr, r.stdout + r.stderr


def test_dry_run_is_typed_bool(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        d: bool = dry_run()
        s: str = dry_run()
        print(d, s)
        """)})
    assert where(b) == {("main.bogo", 6)}, show(b)


# --- 2. the access-list test judges the addresses first ------------------------------------------


def ext(*entries: str) -> Config:
    body = "".join(f" {e}\n" for e in entries)
    return Config(Device(name="t", ip=IP("0.0.0.0")),
                  f"hostname R1\n!\nip access-list extended T\n{body}!\nend\n", "")


def ask(c: Config, src: str, dst: str, port: int = 22, protocol: str = "tcp"):  # type: ignore[no-untyped-def]
    return acl(c, "T").permits(IP(src), IP(dst), port=port, protocol=protocol)


SRC = "192.0.2.5"
DST = "198.51.100.10"


@pytest.mark.parametrize("entry", [
    "permit tcp host 192.0.2.99 any established",                 # source cannot match
    "permit tcp any host 198.51.100.99 established",              # destination cannot match
    "permit tcp host 192.0.2.5 host 198.51.100.99 established",   # source matches, destination not
    "permit tcp host 192.0.2.99 host 198.51.100.10 established",  # destination matches, source not
    "permit tcp 203.0.113.0 0.0.0.255 any established",           # wildcard source, not matching
    "permit tcp any 203.0.113.0 0.0.0.255 eq 22 established",     # with a port, address not matching
    "permit tcp host 192.0.2.99 eq 1024 any established",         # a source port on a source that cannot match
    "deny tcp host 192.0.2.99 any established",                   # deny is passed over the same way
    "permit tcp host 192.0.2.99 any eq 22 time-range WORK",       # another unknown end word
    "permit ip host 192.0.2.99 any fragments",
    "permit tcp any host 198.51.100.99 dscp ef",
    "permit tcp 192.0.2.128 0.0.0.127 any ack",                   # 192.0.2.5 is outside .128/25
])
def test_line_whose_addresses_cannot_match_is_passed_over(entry: str) -> None:
    c = ext(entry, "deny ip any any")
    v = ask(c, SRC, DST)
    assert not v.permitted and v.number == 2
    c = ext(entry, "permit tcp any any eq 22")
    v = ask(c, SRC, DST)
    assert v.permitted and v.number == 2


@pytest.mark.parametrize("entry", [
    "permit tcp any any established",
    "permit tcp host 192.0.2.5 any established",
    "permit tcp any host 198.51.100.10 established",
    "permit tcp 192.0.2.0 0.0.0.255 198.51.100.0 0.0.0.255 established",
    "permit tcp any any eq 22 established",
    "deny tcp host 192.0.2.5 host 198.51.100.10 time-range WORK",
    "permit ip any any fragments",
])
def test_line_whose_addresses_match_with_an_unknown_word_is_still_refused(entry: str) -> None:
    c = ext(entry, "permit ip any any")
    with pytest.raises(AclError) as e:
        ask(c, SRC, DST)
    assert entry in str(e.value)


@pytest.mark.parametrize("entry", [
    "permit tcp 192.0.2.999 0.0.0.255 any established",   # an address that cannot be read is not judged
    "permit tcp any object-group SRV eq 22",               # an address the test does not know
    "permit object-group SVC any any",
])
def test_address_that_cannot_be_judged_still_refuses(entry: str) -> None:
    c = ext(entry, "permit ip any any")
    with pytest.raises(AclError):
        ask(c, SRC, DST)


def test_unknown_destination_word_still_refuses_even_when_the_source_cannot_match() -> None:
    # 62 speaks of the word that ENDS a line. An address the test cannot read (object-group) stays
    # a refusal, even after a source that cannot match: the safe reading, kept as it is built.
    c = ext("permit tcp host 192.0.2.99 object-group SRV eq 22", "deny ip any any")
    with pytest.raises(AclError, match="object-group"):
        ask(c, SRC, DST)


def test_ports_are_judged_as_before() -> None:
    # Addresses match, the port does not: the line is passed over (as before 62), not refused.
    c = ext("permit tcp any any eq 80", "deny ip any any")
    assert ask(c, SRC, DST).number == 2
    # Addresses match, port matches, unknown end word: refused.
    c = ext("permit tcp any any eq 22 established", "deny ip any any")
    with pytest.raises(AclError):
        ask(c, SRC, DST)
    # A known line before the unknown one decides first.
    c = ext("deny tcp host 192.0.2.5 any", "permit tcp any any established")
    v = ask(c, SRC, DST)
    assert not v.permitted and v.number == 1


def test_the_flow_order_through_several_passed_lines() -> None:
    c = ext("permit tcp host 192.0.2.99 any established",
            "permit tcp any host 198.51.100.99 established",
            "permit tcp host 192.0.2.5 host 198.51.100.10 eq 22",
            "permit tcp any any established")
    v = ask(c, SRC, DST)
    assert v.permitted and v.number == 3
    with pytest.raises(AclError):  # port 23: lines 1 to 3 do not match, line 4 is reached
        ask(c, SRC, DST, port=23)


# --- 3. bogo test FILE outside a project ---------------------------------------------------------


def _ping_test_prog(want_ms: int) -> str:
    # 127.0.0.1 on purpose: if no saved answer is read, the only real ping goes to this machine,
    # and its time (about 0 ms) fails the test.
    return code(f"""\
        edition 2027
        class Probe:
            @staticmethod
            def main(args: list[str]) -> None:
                print("main")

        class TestProbe:
            def test_ping_from_saved_answers(self) -> None:
                r: PingResult = ping(127.0.0.1, count=3)
                assert r.avg == {want_ms}ms
        """)


@pytest.mark.parametrize("folders, want, ok", [
    (("saved",), 11, True),             # only saved: it is read
    (("saved", "replay"), 22, True),    # both: replay wins
    (("saved", "replay"), 11, False),   # (the same, from the other side)
    (("replay",), 22, True),            # only replay: as before
    (("saved",), 22, False),            # the assertion is really run
])
def test_bogo_test_reads_saved_when_there_is_no_replay(tmp_path: Path, folders: tuple[str, ...],
                                                     want: int, ok: bool) -> None:
    times = {"saved": [11.0, 11.0, 11.0], "replay": [22.0, 22.0, 22.0]}
    for f in folders:
        saved_ping(tmp_path / f, "127.0.0.1", times[f])  # type: ignore[arg-type]
    (tmp_path / "probe.bogo").write_text(_ping_test_prog(want), encoding="utf-8")
    r = bogo(tmp_path, "test", "probe.bogo")
    assert (r.returncode == 0) is ok, r.stdout + r.stderr


def test_bogo_test_with_neither_folder_still_runs_a_test_with_no_contact(tmp_path: Path) -> None:
    (tmp_path / "probe.bogo").write_text(DRY_PROG, encoding="utf-8")
    r = bogo(tmp_path, "test", "probe.bogo")
    assert r.returncode == 0, r.stdout + r.stderr


# --- 4. the hint for a lambda --------------------------------------------------------------------


def test_lambda_hint_names_the_lambda_and_says_what_to_write(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["a", "bbb", "cc"]
        extra: int = 1
        longest: str = max(names, key=lambda n: len(n) + extra)
        print(longest)
        """)})
    # since DESIGN.md 64.1 a lambda that names only its own parameter passes: this one names `extra`
    assert not b.ok
    assert where(b) == {("main.bogo", 7)}, show(b)
    text = show(b)
    assert "lambda" in text, text
    assert "method" in text, text
    assert "code that has no types" not in text, text


def test_truly_untyped_value_keeps_the_old_hint(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        print(json.dumps({"x": json.loads("1")}))
        """, top="import json")})
    assert not b.ok
    text = show(b)
    assert "code that has no types" in text, text
    assert "lambda" not in text, text


# --- 5. the template error -----------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "<style>\nbody { color: red; }\n</style>\n<p>{n}</p>\n",   # CSS, as in 61.4
    "<p>{n}</p>\n<p>a } b</p>\n",
    "<p>{n</p>\n",
    "<p>{a b}</p>\n",
])
def test_template_error_does_not_name_fill_and_is_the_same_for_report(tmp_path: Path, text: str) -> None:
    path = tmp_path / "t.html"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as e1:
        template(str(path))
    with pytest.raises(ValueError) as e2:
        report(str(path), str(tmp_path / "r.html"), n=1)
    m1, m2 = str(e1.value), str(e2.value)
    assert "fill()" not in m1 and "fill()" not in m2, (m1, m2)
    assert "report()" not in m1, m1  # one text serves both: it names neither command
    assert m1 == m2, (m1, m2)


# --- 6. a listener on one address ----------------------------------------------------------------


def test_check_accepts_address_after_port_or_after_kind(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027
        class Main:
            address: str = "a plain name"
            d = Device(name="r1", ip=192.0.2.1, platform="iosxe")
            devs: list[Device] = [d]
            on syslog port 40001 address 192.0.2.1 from devs as e:
                print(e.message, Main.address)
            on trap address 192.0.2.1 from 192.0.2.1:
                print("default port")
            on netflow port 40003 address 127.0.0.1 from 192.0.2.0/24 as f:
                print(f.packets)
            on syslog port 40004 address 127.0.0.1 from 127.0.0.1 matching "UPDOWN" as e2:
                print(e2.device)
            @staticmethod
            def main(args: list[str]) -> None:
                address: int = 3
                print(address)
        """)})
    assert b.ok, show(b)


@pytest.mark.parametrize("header", [
    "on syslog port 40001 address from 127.0.0.1 as e:",            # no value
    "on syslog port 40001 address as e:",                            # no value, no from
    "on syslog address port 40001 from 127.0.0.1 as e:",            # no value before port
    "on syslog address 127.0.0.1 port 40001 from 127.0.0.1 as e:",  # before the port
    "on syslog port 40001 from 127.0.0.1 address 127.0.0.1 as e:",  # after from
    "on syslog port 40001 address 192.0.2.0/24 from 127.0.0.1 as e:",  # a network is not an address
])
def test_check_refuses_a_broken_address(tmp_path: Path, header: str) -> None:
    b = make_build(tmp_path, {"main.bogo": code(f"""\
        edition 2027
        class Main:
            {header}
                print("bad")
        """)})
    assert not b.ok, header
    assert ("main.bogo", 3) in where(b), show(b)


def _local_zone_suffix() -> str:
    return str(Moment(datetime.now().astimezone())).split()[-1]


def test_listener_on_one_address_gets_its_packet_and_the_time_is_local(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT address 127.0.0.1 from 127.0.0.1 as e:
            print("got", e.message[-4:])
            print("when", e.received)
            stop_listening()
        """, """\
        Tool.send_udp(PORT, PKT)
        Tool.show_counts(listen(20s))
        """, PORT=port, PKT=_hex(updown(1))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got down"], _both(p)
    (c,) = _counts(p)
    assert (c["port"], c["received"], c["handled"]) == (port, 1, 1), c
    (when,) = _out(p, "when")
    assert when.split()[-1] == _local_zone_suffix(), when


# On Windows a socket on 127.0.0.1 does not stop a bind on 0.0.0.0 of the same port; on Linux a
# socket on 127.0.0.1 does not stop a bind on 127.0.0.2. Both are stopped by a socket on every
# address. Nothing is sent by the probe.
PROBE_AT = "0.0.0.0" if sys.platform == "win32" else "127.0.0.2"


@pytest.mark.parametrize("address, free", [(" address 127.0.0.1", True), ("", False)])
def test_listener_opens_only_on_its_address(tmp_path: Path, address: str, free: bool) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT ADDR from 127.0.0.1 as e:
            print("got", e.message[-4:])
            stop_listening()
        """, """\
        probe: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.bind(("PROBE", PORT))
            print("probe free")
        except OSError:
            print("probe busy")
        probe.close()
        Tool.send_udp(PORT, PKT)
        Tool.show_counts(listen(20s))
        """, PORT=port, ADDR=address, PROBE=PROBE_AT, PKT=_hex(updown(1))))
    assert p.returncode == 0, _both(p)
    assert _out(p, "probe") == ["probe free" if free else "probe busy"], _both(p)
    assert _out(p) == ["got down"], _both(p)


def test_listener_on_an_address_not_of_this_computer_is_a_clear_error(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT address 192.0.2.1 from 127.0.0.1 as e:
            print("got", e.message)
        """, """\
        Tool.show_counts(listen(1s))
        """, PORT=port), timeout=60)
    assert p.returncode != 0, _both(p)
    assert "got" not in p.stdout, _both(p)
    # the last line says what is wrong, in words (a run error is shown with its place, as every one is)
    last = p.stderr.strip().splitlines()[-1]
    assert "192.0.2.1" in last and "not an address of this computer" in last, _both(p)


def test_listener_on_an_ipv6_address_is_refused(tmp_path: Path) -> None:
    port = free_port()
    text = prog("""\
        on syslog port PORT address ::1 from 127.0.0.1 as e:
            print("got", e.message)
        """, """\
        Tool.show_counts(listen(1s))
        """, PORT=port)
    b = make_build(tmp_path, {"main.bogo": text})
    if not b.ok:
        return  # refused by the check: the best place
    p = _run(tmp_path, timeout=60)
    assert p.returncode != 0, _both(p)
    assert "Traceback" not in p.stderr, _both(p)


# --- 7. display ----------------------------------------------------------------------------------


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("times, shown", [
    ([None, 1.0, 1.0], "33.3"),
    ([None, None, 1.0], "66.7"),
    ([None] + [1.0] * 6, "14.3"),
    ([1.0, 1.0, 1.0], "0"),
    ([None, None, None], "100"),
    ([None, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0], "12.5"),
])
def test_ping_loss_has_one_decimal(replay: Path, times: list[float | None], shown: str) -> None:
    saved_ping(replay, "192.0.2.10", times)
    r = ping(IP("192.0.2.10"), count=len(times))
    assert str(r.loss) == f"{shown}pct", str(r.loss)
    assert f" {shown}% loss" in str(r), str(r)


def test_ping_small_loss_is_never_shown_as_zero(replay: Path) -> None:
    saved_ping(replay, "192.0.2.10", [None] + [1.0] * 2999)
    r = ping(IP("192.0.2.10"), count=3000)
    assert r.received == 2999
    assert r.loss.value > 0, repr(r.loss)
    assert str(r.loss) not in ("0pct", "0.0pct"), str(r.loss)
    assert " 0% loss" not in str(r) and " 0.0% loss" not in str(r), str(r)


@pytest.fixture
def clean_alerts(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    flow._forget_alerts()
    device._RECORD.clear()
    yield monkeypatch
    flow._forget_alerts()
    device._RECORD.clear()


T0 = datetime.fromisoformat("2026-11-16T03:00:00+01:00")


@pytest.mark.parametrize("seconds, want", [(2.106, 2.1), (2.001, 2.0), (2.05001, 2.1), (59.96, 60.0),
                                           (0.04, 0.0), (180.0, 180.0)])
def test_alert_lasted_is_rounded_to_a_tenth(clean_alerts: pytest.MonkeyPatch, seconds: float, want: float) -> None:
    mp = clean_alerts
    mp.setenv("BOGO_NOW", T0.isoformat())
    up = flow.__bogo_alert__("main", 10, True, Duration(0, "s"), None)
    assert up is not None and up.raised
    mp.setenv("BOGO_NOW", (T0 + timedelta(seconds=seconds)).isoformat())
    down = flow.__bogo_alert__("main", 10, False, Duration(0, "s"), None)
    assert down is not None and down.cleared
    assert round(down.lasted.to("s"), 6) == want, repr(down.lasted)
    s = str(down.lasted)
    digits = s.rstrip("abcdefghijklmnopqrstuvwxyz")
    assert "." not in digits or len(digits.split(".")[1]) <= 1, s


def test_alert_lasted_while_raised_is_rounded_too(clean_alerts: pytest.MonkeyPatch) -> None:
    mp = clean_alerts
    mp.setenv("BOGO_NOW", T0.isoformat())
    assert flow.__bogo_alert__("main", 11, True, Duration(2, "s"), None) is None
    mp.setenv("BOGO_NOW", (T0 + timedelta(seconds=2.001)).isoformat())
    up = flow.__bogo_alert__("main", 11, True, Duration(2, "s"), None)
    assert up is not None and up.raised
    assert up.lasted.to("s") == 2.0 and "2.001" not in str(up.lasted), repr(up.lasted)
