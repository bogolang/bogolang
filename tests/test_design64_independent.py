"""DESIGN.md 64: the corrections from what the pages found, tested from the contract, not from the code.

64.1 a lambda as key=; 64.2 the access-list test passes over what cannot match (Junos terms, IOS
port names); 64.3 silence that looked like an answer (listener replay, routes vrf); 64.4 messages;
64.5 BogoTimeout and BogoWindowError are built-in and shown by their short name; 64.6 display.

Nothing here contacts another machine. Every `bogo run` carries --replay with an empty folder, and
the pings are answered from saved files.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import PROJECT, code, in_main, make_build, show, where

from bogolang.acl import AclError, acl
from bogolang.confobj import load_config
from bogolang.device import Config, Device, Row
from bogolang.diag import BogoError
from bogolang.net import IP
from bogolang.output import table
from bogolang.reach import Moment, ping, ping_all
from bogolang.reader import read_source
from bogolang.routes import routes
from bogolang.snapshot import Snapshot
from bogolang.units import Duration, Rate, Size


# --- helpers -------------------------------------------------------------------------------------


def bogo(folder: Path, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """The bogo command, run in folder, with no BOGO_ setting of the test process."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update({"PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"})
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def run_main(tmp_path: Path, text: str, replay: Path | None = None,
             env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Write main.bogo and run it with --replay (an empty folder unless one is given)."""
    (tmp_path / "main.bogo").write_text(text, encoding="utf-8")
    if replay is None:
        replay = tmp_path / "nothing-saved"
        replay.mkdir(exist_ok=True)
    return bogo(tmp_path, "run", "--replay", str(replay), "main.bogo", env_extra=env_extra)


def both(p: subprocess.CompletedProcess[str]) -> str:
    return f"rc={p.returncode}\n--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}"


def messages_at(b, line: int) -> str:  # type: ignore[no-untyped-def]
    return "\n".join(f"{d.message}\n{d.hint}" for d in b.diags if d.line == line and d.level == "error")


# =================================================================================================
# 64.1 A lambda as key=
# =================================================================================================


def test_clean_key_lambdas_pass_the_check_and_give_the_right_answers(tmp_path: Path) -> None:
    text = in_main("""\
        names: list[str] = ["bb", "a", "Ccc", "dd"]
        longest: str = max(names, key=lambda n: len(n))
        first: str = min(names, key=lambda n: n.lower())
        by_len: list[str] = sorted(names, key=lambda n: (len(n), n))
        label: str = "écart → " + max(names, key=lambda n: n.count("c"))
        pair: tuple[str, str] = (max(names, key=lambda n: len(n)), min(names, key=lambda n: len(n)))
        spread: str = max(
            names,
            key=lambda n: (
                len(n),
                n.upper(),
            ),
        )
        times: list[Duration] = [3ms, 1ms, 2ms]
        slow: Duration = max(times, key=lambda t: t.to("ms"))
        names.sort(key=lambda n: n.lower(), reverse=True)
        print("longest", longest)
        print("first", first)
        print("by_len", by_len)
        print("label", label)
        print("pair", pair)
        print("spread", spread)
        print("slow", slow.to("ms"))
        print("sorted", names)
        """)
    p = run_main(tmp_path, text)
    assert p.returncode == 0, both(p)
    assert p.stdout.splitlines() == [
        "longest Ccc",
        "first a",
        "by_len ['a', 'bb', 'dd', 'Ccc']",
        "label écart → Ccc",
        "pair ('Ccc', 'a')",
        "spread Ccc",
        "slow 3.0",
        "sorted ['dd', 'Ccc', 'bb', 'a']",
    ], both(p)


def test_two_lambdas_on_one_line_only_one_clean_is_refused(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["bb", "a"]
        prefix: str = "b"
        pair: tuple[str, str] = (max(names, key=lambda n: len(n)), min(names, key=lambda n: n.startswith(prefix)))
        print(pair)
        """)})
    assert not b.ok, show(b)
    assert where(b) == {("main.bogo", 7)}, show(b)
    text = messages_at(b, 7)
    assert "lambda" in text and "method" in text, show(b)


# Each line names something from outside the lambda: the refusal and its hint stay (64.1, last point).
OUTSIDE = [
    "a: str = max(names, key=lambda n: n.startswith(prefix))",       # a typed variable of the method
    "b: str = max(names, key=lambda n: weights[n])",                  # an Untyped object
    "c: str = max(names, key=lambda n: filter[n])",                   # an Untyped object named as a built-in
    "d: str = max(names, key=lambda n, w=weights: w[n])",             # an Untyped object as a default
]


@pytest.mark.parametrize("stmt", OUTSIDE)
def test_lambda_naming_something_from_outside_keeps_the_refusal(tmp_path: Path, stmt: str) -> None:
    # one case per build: an error on one line must not hide or explain another
    body = ["names: list[str] = [\"bb\", \"a\"]",
            "prefix: str = \"b\"",
            "weights: Untyped = json.loads('{\"a\": 1, \"bb\": 2}')",
            "filter: Untyped = json.loads('{\"a\": 1, \"bb\": 2}')",
            stmt,
            "print(prefix)"]
    text = in_main("\n".join(body) + "\n", top="import json")
    line = 10  # edition, import, class, staticmethod, def, then body line 5
    assert text.splitlines()[line - 1].strip() == stmt
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok, f"{stmt}\n{show(b)}"
    assert ("main.bogo", line) in where(b), show(b)


def test_real_mistakes_inside_or_around_a_clean_lambda_are_still_reported(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["bb", "a"]
        bad: str = max(names, key=lambda n: n.lowr())
        count: int = max(names, key=lambda n: len(n))
        vals: list[Duration | None] = [2ms, None]
        top: Duration | None = max(vals, key=lambda v: v)
        print(bad, count, top)
        """)})
    assert not b.ok
    errors = where(b)
    assert ("main.bogo", 6) in errors, show(b)   # an attribute that does not exist
    assert ("main.bogo", 7) in errors, show(b)   # a result put into a variable of another type
    assert ("main.bogo", 9) in errors, show(b)   # a key that has no order
    assert "lowr" in messages_at(b, 6), show(b)
    order = messages_at(b, 9)
    assert "the key gives Duration | None, which cannot be put in order" in order, show(b)


# =================================================================================================
# 64.2 The access-list test: what cannot match is passed over
# =================================================================================================

SRC = "192.0.2.5"
DST = "198.51.100.10"


def ext(*entries: str) -> Config:
    body = "".join(f" {e}\n" for e in entries)
    return Config(Device(name="t", ip=IP("0.0.0.0")),
                  f"hostname R1\n!\nip access-list extended T\n{body}!\nend\n", "")


def ask_ios(c: Config, src: str = SRC, dst: str = DST, **kw: object):  # type: ignore[no-untyped-def]
    kw.setdefault("protocol", "tcp")
    kw.setdefault("port", 22)
    return acl(c, "T").permits(IP(src), IP(dst), **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize("entry", [
    "permit tcp host 192.0.2.99 any eq foo",                 # source cannot match
    "permit tcp any host 198.51.100.99 eq foo",              # destination cannot match
    "permit tcp any eq foo host 198.51.100.99",              # unknown source port, destination cannot match
    "permit tcp host 192.0.2.99 eq foo any eq 22",
    "permit tcp 203.0.113.0 0.0.0.255 any range foo bar",
    "permit tcp any 203.0.113.0 0.0.0.255 gt foo",
    "deny tcp host 192.0.2.99 any neq foo",
    "permit tcp 192.0.0.1 0.0.255.0 any eq foo",             # wildcard not in one block: 192.0.X.1, .5 is not
])
def test_ios_unknown_port_name_on_a_line_that_cannot_match_is_passed_over(entry: str) -> None:
    v = ask_ios(ext(entry, "deny ip any any"))
    assert (v.permitted, v.number) == (False, 2)
    v = ask_ios(ext(entry, "permit tcp any any eq 22"))
    assert (v.permitted, v.number) == (True, 2)


@pytest.mark.parametrize("entry, src", [
    ("permit tcp any any eq foo", SRC),
    ("permit tcp host 192.0.2.5 eq foo any", SRC),
    ("deny tcp any host 198.51.100.10 gt foo", SRC),
    ("permit tcp any any range foo 100", SRC),
    ("permit tcp 192.0.0.1 0.0.255.0 any eq foo", "192.0.2.1"),   # 192.0.2.1 is 192.0.X.1: it can match
])
def test_ios_unknown_port_name_on_a_line_that_can_match_is_refused(entry: str, src: str) -> None:
    with pytest.raises(AclError, match="foo"):
        ask_ios(ext(entry, "permit ip any any"), src=src)


def test_ios_unknown_port_name_with_protocol_not_said_is_refused_when_addresses_match() -> None:
    with pytest.raises(AclError):
        ask_ios(ext("permit tcp any any eq foo", "permit ip any any"), protocol="ip", port=0)


# --- Junos ---------------------------------------------------------------------------------------

_N = [0]


def junos(tmp_path: Path, body: str, extra: str = "") -> object:
    _N[0] += 1
    p = tmp_path / f"f{_N[0]}.conf"
    p.write_text("firewall {\n    family inet {\n        filter F {\n" + body
                 + "\n        }\n    }\n}\n" + extra, encoding="utf-8")
    return acl(load_config(str(p), platform="junos"), "F")


def jask(f: object, src: str = SRC, dst: str = DST, **kw: object):  # type: ignore[no-untyped-def]
    return f.permits(IP(src), IP(dst), **kw)  # type: ignore[attr-defined]


LAST_ACCEPT = "term LAST { then accept; }"


def test_junos_icmp_term_with_unknown_word_does_not_stop_a_tcp_question(tmp_path: Path) -> None:
    f = junos(tmp_path, """
        term PING { from { protocol icmp; icmp-type echo-request; } then accept; }
        term LAST { then discard; }""")
    v = jask(f, protocol="tcp", port=22)
    assert (v.permitted, v.line, v.number) == (False, "LAST", 2)
    with pytest.raises(AclError):  # the ICMP question reaches the term it cannot read
        jask(f, protocol="icmp")


@pytest.mark.parametrize("term", [
    # the addresses cannot match: an unknown condition and an unknown action do not matter
    "term A { from { source-address 203.0.113.0/24; tcp-flags syn; } then { routing-instance X; } }",
    "term A { from { destination-address 203.0.113.9/32; dscp ef; } then accept; }",
    "term A { from { address 203.0.113.0/24; fragment-flags more-fragments; } then { policer P; } }",
    "term A { from { source-prefix-list OTHER; tcp-established; } then accept; }",
    # the protocol asked is not one the term names
    "term A { from { protocol udp; dscp ef; } then { routing-instance X; } }",
    "term A { from { protocol [ udp icmp ]; source-port foo; } then accept; }",
    "term A { from { protocol 17; tcp-flags syn; } then accept; }",
    "term A { from { protocol gre; } then { forwarding-class X; } }",
    # an address that is excepted: Junos takes the longest prefix, and it says except
    "term A { from { destination-address { 198.51.100.0/24; 198.51.100.10/32 except; } dscp ef; } then accept; }",
    "term A { from { destination-address { 0.0.0.0/0 except; } dscp ef; } then accept; }",
    # a port name the test does not know, on addresses that cannot match
    "term A { from { source-address 203.0.113.0/24; protocol tcp; destination-port foo; } then accept; }",
])
def test_junos_term_that_cannot_match_is_passed_over(tmp_path: Path, term: str) -> None:
    f = junos(tmp_path, term + "\n" + LAST_ACCEPT,
              extra="policy-options { prefix-list OTHER { 203.0.113.0/24; } }\n")
    v = jask(f, protocol="tcp", port=22)
    assert (v.permitted, v.line, v.number) == (True, "LAST", 2)


@pytest.mark.parametrize("term", [
    # the addresses can match: the unknown word must stop the test
    "term A { from { source-address 192.0.2.0/24; tcp-flags syn; } then accept; }",
    "term A { from { address 192.0.2.5/32; dscp ef; } then accept; }",                    # source side
    "term A { from { address 198.51.100.10/32; dscp ef; } then accept; }",                # destination side
    "term A { from { dscp ef; } then accept; }",                                          # no address: all match
    "term A { from { protocol tcp; } then { routing-instance X; } }",                     # unknown action
    "term A { from { protocol [ udp tcp ]; dscp ef; } then accept; }",
    "term A { from { protocol 6; tcp-established; } then accept; }",
    "term A { from { protocol-except udp; } then accept; }",                              # tcp is not excepted
    "term A { from { protocol foo; protocol udp; } then accept; }",                       # foo may be anything
    "term A { from { protocol tcp; destination-port foo; } then accept; }",
    "term A { from { destination-address { 198.51.100.0/24 except; 198.51.100.8/29; } dscp ef; } then accept; }",
    "term A { from { source-prefix-list MINE; dscp ef; } then accept; }",
])
def test_junos_term_that_can_match_must_be_understood_whole(tmp_path: Path, term: str) -> None:
    f = junos(tmp_path, term + "\n" + LAST_ACCEPT,
              extra="policy-options { prefix-list MINE { 192.0.2.0/24; } }\n")
    with pytest.raises(AclError):
        jask(f, protocol="tcp", port=22)


def test_junos_term_with_something_neither_condition_nor_action_is_refused_first(tmp_path: Path) -> None:
    # the addresses cannot match, and still: what the test cannot place stops it
    f = junos(tmp_path, """
        term A { from { source-address 203.0.113.0/24; } filter-specific; then accept; }
        """ + LAST_ACCEPT)
    with pytest.raises(AclError):
        jask(f, protocol="tcp", port=22)


@pytest.mark.parametrize("term", [
    "term A { from { protocol tcp; } then accept; }",
    "term A { from { destination-address 198.51.100.0/24; protocol udp; } then discard; }",
    "term A { from { protocol gre; } then discard; }",
])
def test_junos_protocol_not_said_and_a_term_for_one_protocol_is_an_error(tmp_path: Path, term: str) -> None:
    f = junos(tmp_path, term + "\n" + LAST_ACCEPT)
    with pytest.raises(AclError):
        jask(f)  # protocol="ip": the test does not guess


def test_junos_protocol_not_said_and_addresses_that_cannot_match_pass(tmp_path: Path) -> None:
    f = junos(tmp_path, "term A { from { source-address 203.0.113.0/24; protocol tcp; } then discard; }\n"
              + LAST_ACCEPT)
    v = jask(f)
    assert (v.permitted, v.line) == (True, "LAST")


def test_junos_term_whose_addresses_cannot_be_read_is_refused_whatever_its_protocol(tmp_path: Path) -> None:
    # 64.2 as made exact after this test was first written the other way: the addresses of a term
    # are judged first, so they must always be readable. A prefix list missing from the
    # configuration stops the test, even on a term for another protocol.
    f = junos(tmp_path, "term A { from { source-prefix-list NOWHERE; protocol udp; } then accept; }\n"
              + LAST_ACCEPT)
    with pytest.raises(AclError, match="NOWHERE"):
        jask(f, protocol="tcp", port=22)


# =================================================================================================
# 64.3 Silence that looked like an answer
# =================================================================================================

LISTENER = code("""\
    edition 2027
    class Main:
        on syslog port 40177 from 127.0.0.1 as e:
            print("got", e.message)
        @staticmethod
        def main(args: list[str]) -> None:
            print("counts", listen(2s))
    """)


def test_listener_under_replay_with_no_saved_file_is_an_error_that_names_it(tmp_path: Path) -> None:
    folder = tmp_path / "replay-folder"
    folder.mkdir()
    p = run_main(tmp_path, LISTENER, replay=folder)
    assert p.returncode != 0, both(p)
    assert "counts" not in p.stdout, both(p)
    err = p.stderr
    assert "syslog.txt" in err, both(p)
    assert str(folder.name) in err, both(p)
    assert "folder" in err.lower(), both(p)


def test_listener_under_replay_with_a_saved_file_is_no_error(tmp_path: Path) -> None:
    folder = tmp_path / "replay-folder"
    (folder / "listen").mkdir(parents=True)
    (folder / "listen" / "syslog.txt").write_text("", encoding="utf-8")
    p = run_main(tmp_path, LISTENER, replay=folder)
    assert p.returncode == 0, both(p)
    assert "counts" in p.stdout, both(p)


def snap(rows: list[dict[str, str]]) -> Snapshot:
    return Snapshot("R1", "iosxe", Moment(datetime(2026, 11, 17, tzinfo=timezone.utc)), [Row(r) for r in rows],
                    [], [], Config(Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe"), "", ""))


def _r(vrf: str, net: str) -> dict[str, str]:
    return {"vrf": vrf, "protocol": "S", "network": net, "prefix_length": "24", "distance": "1",
            "metric": "0", "nexthop_ip": "192.0.2.254"}


def test_routes_vrf_absent_from_a_snapshot_with_main_table_only_is_an_error() -> None:
    s = snap([_r("", "198.51.100.0"), _r("", "203.0.113.0")])
    with pytest.raises(ValueError) as e:
        routes(s, vrf="X")
    assert "main table only" in str(e.value), str(e.value)
    assert len(routes(s)) == 2


def test_routes_vrf_absent_lists_the_vrfs_held() -> None:
    s = snap([_r("BLUE", "198.51.100.0"), _r("RED", "203.0.113.0"), _r("", "192.0.2.0")])
    with pytest.raises(ValueError) as e:
        routes(s, vrf="GREEN")
    msg = str(e.value)
    assert "BLUE" in msg and "RED" in msg and "GREEN" in msg, msg
    assert [str(r.net) for r in routes(s, vrf="BLUE")] == ["198.51.100.0/24"]


def test_routes_of_an_empty_snapshot_without_vrf_is_no_error() -> None:
    assert len(routes(snap([]))) == 0


# =================================================================================================
# 64.4 Messages
# =================================================================================================


def test_compare_with_a_value_that_may_be_none(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        sev: int | None = None if len(args) > 5 else 2
        if sev <= 3:
            print("low")
        if 3 > sev:
            print("high")
        """)})
    assert where(b) == {("main.bogo", 6), ("main.bogo", 8)}, show(b)
    for line in (6, 8):
        text = messages_at(b, line)
        assert "cannot compare a value that may be None" in text, show(b)
        assert ">=" not in text.split("\n")[0], show(b)   # the message never names a sign not written
        assert "is not None" in text, show(b)               # the test to write


@pytest.mark.parametrize("typed, want", [("5Kbps", "5kbps"), ("3MS", "3ms"), ("10MBPS", "10Mbps"), ("2GHZ", "2GHz")])
def test_unit_in_another_case_suggests_the_same_letters(tmp_path: Path, typed: str, want: str) -> None:
    p = tmp_path / "main.bogo"
    p.write_text(in_main(f"x = {typed}\nprint(x)\n"), encoding="utf-8")
    with pytest.raises(BogoError) as e:
        read_source(p)
    text = "\n".join(f"{d.message}\n{d.hint}" for d in e.value.diags)
    assert f"Did you mean {want}?" in text, text


def test_rate_times_rate_says_what_works(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        x = 20Mbps * 20Mbps
        print(x)
        """)})
    assert ("main.bogo", 5) in where(b), show(b)
    text = messages_at(b, 5)
    assert "cannot use * between Rate and Rate" in text, show(b)
    assert "Rate * Duration gives Size" in text, show(b)
    assert "Unsupported operand" not in text and "overload" not in text, show(b)


def test_a_file_named_types_bogo_is_told_to_be_renamed(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"types.bogo": in_main('print("hi")\n', name="Types")}, entry="types.bogo")
    assert not b.ok
    text = show(b)
    assert "a file cannot be named types.bogo" in text, text
    assert "the type checker failed" not in text, text


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("size, shown", [(Size(70000, "B"), "70000 B"), (Size(65501, "B"), "65501 B"),
                                         (Size(70, "kB"), "70000 B")])
def test_ping_size_too_big_is_shown_in_bytes(replay: Path, size: Size, shown: str) -> None:
    with pytest.raises(ValueError) as e:
        ping(IP("192.0.2.10"), size=size)
    assert f"got {shown}" in str(e.value), str(e.value)
    with pytest.raises(ValueError) as e:
        ping_all([IP("192.0.2.10")], size=size)
    assert f"got {shown}" in str(e.value), str(e.value)


# =================================================================================================
# 64.5 BogoTimeout and BogoWindowError
# =================================================================================================

NOON = {"BOGO_NOW": "2026-11-21T12:00:00+00:00"}


def test_a_program_can_catch_both_errors(tmp_path: Path) -> None:
    p = run_main(tmp_path, in_main("""\
        def never() -> bool:
            return False

        try:
            only between time"02:00" and time"03:00" UTC:
                print("inside")
        except BogoWindowError as e:
            print("caught window", "02:00" in str(e))
        try:
            wait until never() timeout 200ms every 50ms
        except BogoTimeout:
            print("caught timeout")
        print("end")
        """), env_extra=NOON)
    assert p.returncode == 0, both(p)
    assert p.stdout.splitlines() == ["caught window True", "caught timeout", "end"], both(p)


@pytest.mark.parametrize("body, name", [
    ('only between time"02:00" and time"03:00" UTC:\n    print("inside")\n', "BogoWindowError"),
    ("def never() -> bool:\n    return False\n\nwait until never() timeout 200ms every 50ms\n", "BogoTimeout"),
])
def test_an_error_that_stops_a_program_is_shown_by_its_short_name(tmp_path: Path, body: str, name: str) -> None:
    p = run_main(tmp_path, in_main(body), env_extra=NOON)
    assert p.returncode != 0, both(p)
    assert re.search(rf"(^|\s){name}: ", p.stderr, re.M), both(p)
    assert f"bogolang.flow.{name}" not in p.stderr and "bogolang." not in p.stderr, both(p)
    assert "inside" not in p.stdout, both(p)


# =================================================================================================
# 64.6 Display
# =================================================================================================


def _significant(text: str) -> int:
    mantissa = text.split("e")[0].lstrip("-").replace(".", "").lstrip("0")
    return len(mantissa.rstrip("0")) if "." in text.split("e")[0] else len(mantissa)


@pytest.mark.parametrize("value", [0.0021000000000000003, 1 / 3, 2 / 3 * 1e-9, 123456.78901234567, 0.1 + 0.2])
def test_unit_repr_shows_at_most_twelve_digits(value: float) -> None:
    for cls, unit in ((Duration, "s"), (Rate, "bps"), (Size, "B")):
        r = repr(cls(value, unit))
        m = re.fullmatch(rf'{cls.__name__}\(([-0-9.e+]+), "\w+"\)', r)
        assert m, r
        assert _significant(m.group(1)) <= 12, r
        assert abs(float(m.group(1)) - cls(value, unit).value) <= abs(cls(value, unit).value) * 1e-11, r


def test_duration_in_a_list_shows_short() -> None:
    d = Duration(0.0021000000000000003, "s")
    assert repr(d) == 'Duration(0.0021, "s")'
    assert str([d]) == '[Duration(0.0021, "s")]'


def test_ping_times_print_short(replay: Path) -> None:
    p = replay / "reach" / "ping_192.0.2.10.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"sent": 3, "times_ms": [2.1, 2.1, 0.3], "reason": ""}), encoding="utf-8")
    r = ping(IP("192.0.2.10"), count=3)
    shown = str(r.times)
    assert 'Duration(0.0021, "s")' in shown, shown
    assert "0000000" not in shown, shown


def test_table_keeps_the_heading_as_written(capsys: pytest.CaptureFixture[str]) -> None:
    table([Row({"lanIp": "192.0.2.1"}), Row({"lanIp": "192.0.2.2"})], ["lanIp"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].strip() == "lanIp", lines
    assert [x.strip() for x in lines[2:]] == ["192.0.2.1", "192.0.2.2"], lines
    table([Row({"lanip": "192.0.2.1"})], ["LANIP"])   # found whatever its case
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].strip() == "LANIP" and lines[2].strip() == "192.0.2.1", lines
    table([{"lanIp": "192.0.2.3"}], ["lanIp"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].strip() == "lanIp" and lines[2].strip() == "192.0.2.3", lines
