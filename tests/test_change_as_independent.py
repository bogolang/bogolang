"""Piece 2c-2 of 0.3.0, step B-ii (DESIGN.md 90.44 part B): the word `as NAME`. Independent tests.

Written from the contract (90.44 B2, B3, B7 row A1, B11, B12, B14 B-ii, B17) before the code of
B-ii, by a worker that did not read it. Nothing here connects anywhere: the fakes of the B-i file
(`test_change_result_independent`, its `Kit`, `Bench`, the Junos `JLab` and its 103 endings) are
imported, not edited. A program runs in this process: it is parsed and written by Bogolang's own
front, then run with the fakes in place (`device._Live` is replaced, so no session can open). The
few programs run through `bogo` in a process of their own run on saved answers (BOGO_REPLAY).

Where the contract gives one outcome, the test asserts it. Where it does not, the test takes the
most literal reading and says so in a comment marked AMBIGUOUS, with the line of DESIGN.md.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import test_change_result_independent as res  # the fakes and the endings of B-i, not edited
import test_junos_change_independent as jx  # the Junos fakes, not edited
from conftest import PROJECT, in_main, make_build, show, where

from bogolang import device, fmt
from bogolang.change import ChangeError
from bogolang.parser import parse
from bogolang.units import Duration
from bogolang.writer import write

# =============================================================================================
# The words of the contract (B2.3)
# =============================================================================================

M1 = "as needs one plain name"
M2 = "as comes last in change on"
M3 = "show is the name a verify line reads the device with"
M4 = "a name that starts with __bogo_ belongs to Bogolang"
M5 = "the name after as is also used in this header"
H12 = "Write it as: change on sw revert_after 5min as c:"
H345 = "Give the result another name, for example: change on sw as c:"
HINT = {M1: H12, M2: H12, M3: H345, M4: H345, M5: H345}
FIVE = (M1, M2, M3, M4, M5)

A1_STOP = "The change was not made: the program was stopped (KeyboardInterrupt) before it could start."
A1_STOP_ON = "The change on R1 was not made: the program was stopped (KeyboardInterrupt) before it could start."

OFF = 4  # in_main: line k of the body is line k + 4 of the program
DEV_LINE = 'd = Device(name="R1", ip=192.0.2.1, platform="iosxe")'
BODY = """\
    apply:
        interface GigabitEthernet1/0/48
         description new
    rollback:
        no vlan 30
    verify:
        1 < 2
"""


def block(header: str, body: str = BODY) -> str:
    """A change block: the header, then its sections, 4 columns in."""
    return header + "\n" + body


def body_line(src: str, text: str) -> int:
    """The line of the program that holds `text` first."""
    for n, line in enumerate(src.splitlines(), 1):
        if text in line:
            return n
    raise AssertionError(f"{text!r} is not in the program")


# =============================================================================================
# Reading a program: the refusals of the front (B2.2, B2.3)
# =============================================================================================

def errors_of(src: str) -> list[Any]:
    return [e for e in parse(src).errors if e.level == "error"]


def header_src(header: str) -> str:
    return in_main(DEV_LINE + "\n" + block(header))


def refusal(header: str) -> Any:
    """The one error of a header; it must be at the header's line (B2.3 "one error at the header")."""
    src = header_src(header)
    errs = errors_of(src)
    assert len(errs) == 1, f"{header}: one error was expected, got {[(e.line, e.message) for e in errs]}"
    e = errs[0]
    assert e.line == OFF + 2, (header, e.line)
    return e


def assert_refused(header: str, message: str) -> None:
    e = refusal(header)
    assert e.message == message, (header, e.message)
    assert e.hint == HINT[message], (header, e.hint)


def assert_allowed(header: str) -> None:
    src = header_src(header)
    errs = errors_of(src)
    assert errs == [], f"{header}: {[(e.line, e.message) for e in errs]}"


# B2.3 case 1: after `as`, nothing, or a token that is not a plain name, or a plain name followed by
# a token that is not a word
@pytest.mark.parametrize("header", [
    "change on sw as:",
    "change on sw as None:",
    "change on sw as (a):",
    "change on sw as a.b:",
    "change on sw as a(b):",
    "change on sw as a 5:",
    'change on sw as "c":',
    "change on sw as for:",
    "change on sw as a[0]:",
    "change on sw as a, b:",
    "change on sw as a + b:",
    "change on sw revert_after 5min as:",
])
def test_b2_refusal_1_as_needs_one_plain_name(header: str) -> None:
    assert_refused(header, M1)


# B2.3 case 2: a plain name followed by one or more words before the colon
@pytest.mark.parametrize("header", [
    "change on sw as c revert_after 5min:",
    "change on sw as a b:",
    "change on sw as a if:",
    "change on sw revert_after 5min as c d:",
])
def test_b2_refusal_2_as_comes_last(header: str) -> None:
    assert_refused(header, M2)


@pytest.mark.parametrize("header", ["change on sw as show:", "change on sw revert_after 5min as show:"])
def test_b2_refusal_3_the_name_show(header: str) -> None:
    assert_refused(header, M3)


@pytest.mark.parametrize("header", ["change on sw as __bogo_x:", "change on sw as __bogo_c__:",
                                    "change on sw revert_after 5min as __bogo_result:"])
def test_b2_refusal_4_a_name_of_bogolang(header: str) -> None:
    assert_refused(header, M4)


# B2.3 case 5: the test table of the contract, line for line (DESIGN.md 17291 to 17304)
CASE5_TABLE = [
    ("change on c as c:", True),
    ("change on devs[c] as c:", True),
    ("change on pick(devs, (c,)) as c:", True),
    ("change on sw revert_after c as c:", True),
    ('change on lookup(f"{c}") as c:', True),
    ("change on x.c as c:", False),
    ("change on f(c=1) as c:", False),
    ("change on f(c == 1) as c:", True),
    ('change on lookup("c") as c:', False),
    ("change on cc as c:", False),
    ("change on pick(lambda c: c) as c:", True),
    ("change on first([c for c in xs]) as c:", True),
]


@pytest.mark.parametrize("header,refused", CASE5_TABLE, ids=[h for h, _ in CASE5_TABLE])
def test_b2_refusal_5_the_test_table(header: str, refused: bool) -> None:
    if refused:
        assert_refused(header, M5)
    else:
        assert_allowed(header)


@pytest.mark.parametrize("header", [
    "change on pick([[{c: 1}]]) as c:",  # at depth in brackets
    "change on sw revert_after pick(c) as c:",  # after revert_after, in brackets
    "change on sw revert_after (5min if c else 6min) as c:",
    "change on sw2 if c else sw as c:",
])
def test_b2_refusal_5_more_places(header: str) -> None:
    assert_refused(header, M5)


@pytest.mark.parametrize("header", [
    "change on pick(key=c2) as c:",  # another name as a keyword's value
    "change on pick(c=sw) as c:",  # a keyword argument named c
    "change on pick(sw, c=sw) as c:",  # a keyword argument after a comma
    "change on sw.c.c as c:",  # attributes only
    "change on sw revert_after 5min as c:",
])
def test_b2_refusal_5_does_not_hold(header: str) -> None:
    assert_allowed(header)


# B2.3: the tests run in the order 1, 2, 3, 4, 5; the first that holds gives the one error
@pytest.mark.parametrize("header,message", [
    ("change on sw as show.x:", M1),  # 1 before 3
    ("change on sw as __bogo_x.y:", M1),  # 1 before 4
    ("change on c as c.d:", M1),  # 1 before 5
    ("change on sw as show revert_after 5min:", M2),  # 2 before 3
    ("change on sw as __bogo_x y:", M2),  # 2 before 4
    ("change on c as c d:", M2),  # 2 before 5
    ("change on show as show:", M3),  # 3 before 5
    ("change on __bogo_q as __bogo_q:", M4),  # 4 before 5
])
def test_b2_the_order_of_the_refusals(header: str, message: str) -> None:
    assert_refused(header, message)


@pytest.mark.parametrize("header", ["change on sw as c:", "change on sw revert_after 5min as c:",
                                    "change on sw revert_after 5min as result_1:"])
def test_b2_as_name_last_is_read(header: str) -> None:
    assert_allowed(header)


# B2.4: the written Python form, word for word, on one line
@pytest.mark.parametrize("header,written", [
    ("change on d as c:", "with __bogo_result__() as c, __bogo_change__(d, result=c) as __bogo_c__:"),
    ("change on d revert_after 5min as c:",
     'with __bogo_result__() as c, __bogo_change__(d, Duration(5, "min"), result=c) as __bogo_c__:'),
])
def test_b2_4_the_written_form(header: str, written: str) -> None:
    src = in_main(DEV_LINE + "\n" + block(header))
    assert errors_of(src) == []
    out = write(parse(src)).text.splitlines()
    assert out[OFF + 1].strip() == written
    assert len(out) == len(src.splitlines())


# B11: the forms with no `as` stay byte for byte (`_FORMS` at HEAD f7fb362)
@pytest.mark.parametrize("header,written", [
    ("change on d:", "with __bogo_change__(d) as __bogo_c__:"),
    ("change on d revert_after 5min:", 'with __bogo_change__(d, Duration(5, "min")) as __bogo_c__:'),
])
def test_b11_the_forms_with_no_as_are_as_before(header: str, written: str) -> None:
    src = in_main(DEV_LINE + "\n" + block(header))
    assert errors_of(src) == []
    assert write(parse(src)).text.splitlines()[OFF + 1].strip() == written


# =============================================================================================
# The full check: the refusals as the engineer sees them, a header over several lines
# =============================================================================================

def diag_list(b: Any) -> list[tuple[int, int, int, str, str]]:
    return [(d.line, d.col, d.end_line or d.line, d.message, d.hint) for d in b.diags if d.level == "error"]


@pytest.mark.parametrize("header,message", [
    ("change on d as d.x:", M1), ("change on d as c revert_after 5min:", M2), ("change on d as show:", M3),
    ("change on d as __bogo_x:", M4), ("change on c as c:", M5),
])
def test_b2_the_check_gives_the_refusal_at_the_header(tmp_path: Path, header: str, message: str) -> None:
    src = in_main(DEV_LINE + "\nc = d\n" + block(header))
    b = make_build(tmp_path, {"main.bogo": src})
    assert not b.ok
    got = diag_list(b)
    assert [(x[0], x[3], x[4]) for x in got] == [(OFF + 3, message, HINT[message])], show(b)


SPREAD = {
    # AMBIGUOUS (B14.5, DESIGN.md 17762 to 17764): "the place of each error checked against the source
    # line and column". For an error of the device expression the place is the bad name itself. For the
    # error after `as` the contract says only "one error at the header" (17268): the test asks that the
    # error's lines cover the line that holds `as`, and that it is the refusal of case 1.
    "brackets-device": ("change on (d\n           if nosuch else d) as c:", "nosuch", None),
    "backslash-device": ("change on d \\\n        if nosuch else d as c:", "nosuch", None),
    "brackets-after-as": ("change on (d\n           ) as 5:", "as 5", M1),
    "backslash-after-as": ("change on d \\\n        as 5:", "as 5", M1),
}


@pytest.mark.parametrize("key", list(SPREAD))
def test_b14_5_a_header_over_several_lines_places_its_error(tmp_path: Path, key: str) -> None:
    header, mark, message = SPREAD[key]
    src = in_main(DEV_LINE + "\n" + block(header))
    b = make_build(tmp_path, {"main.bogo": src})
    assert not b.ok
    line = body_line(src, mark)
    got = diag_list(b)
    assert len(got) == 1, show(b)
    first, col, last, msg, hint = got[0]
    if message is None:
        assert (first, col) == (line, src.splitlines()[line - 1].index(mark) + 1), show(b)
    else:
        assert msg == message and hint == HINT[message], show(b)
        assert first <= line <= last, show(b)


# B2.4: the three refusals of a change inside retry, alert when and on still find it with `as`
INSIDE = {
    "retry": ("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        retry 2:
            change on d{AS}:
                apply:
                    vlan 30
                rollback:
                    no vlan 30
                verify:
                    1 < 2
        """, ""),
    "alert": ("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        every 1s:
            alert when 1 < 2 for 1s as a:
                change on d{AS}:
                    apply:
                        vlan 30
                    rollback:
                        no vlan 30
                    verify:
                        1 < 2
            break
        """, ""),
}
ON_TOP = """\
class Hold:
    devices: list[Device] = [Device(name="R1", ip=192.0.2.1, platform="iosxe")]

    on syslog port 5514 from devices as e:
        change on Hold.devices[0]{AS}:
            apply:
                vlan 30
            rollback:
                no vlan 30
            verify:
                1 < 2
"""


def inside_src(kind: str, as_part: str) -> str:
    if kind == "on":
        return in_main('print("x")\n', top=ON_TOP.replace("{AS}", as_part))
    return in_main(INSIDE[kind][0].replace("{AS}", as_part))


@pytest.mark.parametrize("kind", ["retry", "alert", "on"])
def test_b2_4_a_change_with_as_inside_kind_is_still_refused(tmp_path: Path, kind: str) -> None:
    plain = make_build(tmp_path / "plain", {"main.bogo": inside_src(kind, "")})
    named = make_build(tmp_path / "named", {"main.bogo": inside_src(kind, " as c")})
    assert not plain.ok and not named.ok
    want = sorted((x[0], x[3]) for x in diag_list(plain))
    assert want, show(plain)
    assert sorted((x[0], x[3]) for x in diag_list(named)) == want, show(named)


# =============================================================================================
# NAME's type under the strict check (B2.5)
# =============================================================================================

TYPES_TOP = """\
class Tool:
    @staticmethod
    def go(d: Device) -> str:
        change on d as r:
            apply:
                vlan 30
            rollback:
                no vlan 30
            verify:
                1 < 2
        return r.state
"""
TYPES_BODY = """\
d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
devs: list[Device] = [d]
change on d revert_after 5min as c:
    apply:
        vlan 30
    rollback:
        no vlan 30
    verify:
        c.state == "applied"
        not c.warnings
s: str = c.state
p: str = c.lines[0].prompt
n: str = c.name
x: Change = c
y: ChangeLine = c.lines[0]
ok: bool = c.done or c.rolled_back
if c.device is not None:
    m: str = c.device.name
for one in c.lines:
    t: str = one.text
change on d as c:
    apply:
        vlan 31
    rollback:
        no vlan 31
    verify:
        1 < 2
for e2 in devs:
    change on e2 as k:
        apply:
            vlan 32
        rollback:
            no vlan 32
        verify:
            1 < 2
    print(k.state)
for e3 in devs parallel 2:
    change on e3 as q:
        apply:
            vlan 33
        rollback:
            no vlan 33
        verify:
            1 < 2
    print(q.state)
print(Tool.go(d))
"""


def test_b2_5_name_is_a_change_under_the_strict_check(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(TYPES_BODY, top=TYPES_TOP)})
    assert b.ok, show(b)


TYPE_FAULTS = {
    # not Any: a Change is no int
    "not-any": ("w: int = c", "w: int = c"),
    # B5: device is `Device | None`, so its name needs a test for None
    "device-may-be-none": ("v: str = c.device.name", "v: str = c.device.name"),
    # a name never bound
    "never-bound": ("print(zz.state)", "print(zz.state)"),
    # a field that does not exist
    "no-such-field": ("print(c.no_such_field)", "print(c.no_such_field)"),
}


@pytest.mark.parametrize("key", list(TYPE_FAULTS))
def test_b2_5_the_strict_check_refuses(tmp_path: Path, key: str) -> None:
    line, mark = TYPE_FAULTS[key]
    src = in_main(DEV_LINE + "\n" + block("change on d as c:") + line + "\n")
    b = make_build(tmp_path, {"main.bogo": src})
    assert not b.ok
    assert ("main.bogo", body_line(src, mark)) in where(b), show(b)


def test_b2_5_a_name_bound_to_another_type_is_refused(tmp_path: Path) -> None:
    # B2.5: "A NAME already bound to another type is refused by mypy as any assignment is".
    # AMBIGUOUS (DESIGN.md 17346): the line is not given; the test asks for an error at the header.
    src = in_main(DEV_LINE + "\nc: int = 1\n" + block("change on d as c:"))
    b = make_build(tmp_path, {"main.bogo": src})
    assert not b.ok
    assert ("main.bogo", body_line(src, "change on d as c:")) in where(b), show(b)


# =============================================================================================
# Running a program in this process, on the fakes
# =============================================================================================

def base_ns() -> dict[str, Any]:
    ns: dict[str, Any] = {}
    exec("from bogolang.prelude import *\nfrom bogolang.flow import *\n", ns)
    return ns


@dataclass
class Ran:
    error: BaseException | None
    keep: list[Any]
    out: str
    err: str
    bench: Any
    written: str


def run(src: str, tmp: Path, setup: Callable[[Any, pytest.MonkeyPatch], None] | None = None,
        names: dict[str, Any] | None = None, cls: str = "Main") -> Ran:
    """Parse, write and run `src` with the fakes of B-i in place. The program may use KEEP (a list)
    and any name of `names`. Nothing can connect: `device._Live` refuses (res.fresh)."""
    errs = errors_of(src)
    assert errs == [], f"the front refuses the program: {[(e.line, e.message) for e in errs]}"
    text = write(parse(src)).text
    tmp.mkdir(parents=True, exist_ok=True)
    keep: list[Any] = []
    with pytest.MonkeyPatch.context() as mp:
        b = res.fresh(mp, tmp)
        mp.chdir(tmp)
        if setup is not None:
            setup(b, mp)
        ns = base_ns()
        ns["KEEP"] = keep
        ns.update(names or {})
        so, se = io.StringIO(), io.StringIO()
        error: BaseException | None = None
        with redirect_stdout(so), redirect_stderr(se):
            exec(compile(text, str(tmp / "main.bogo"), "exec"), ns)
            try:
                ns[cls].main([])
            except BaseException as e:  # a stop too
                error = e
    return Ran(error, keep, so.getvalue(), se.getvalue(), b, text)


def lines_of(section: list[str], indent: str) -> str:
    return "".join(f"{indent}{x}\n" for x in section)


def program(kw: dict[str, Any], name: str | None, inside: bool) -> str:
    """The program of an ending of B-i: the same device, lines, checks and timer, with or without
    `as NAME`. NAME is kept in a `finally`, where it is read after any ending."""
    rev = " revert_after REVERT" if kw.get("revert") is not None else ""
    named = f" as {name}" if name else ""
    checks = kw.get("checks")
    verify = [f"CHECKS[{i}][0](show)" for i in range(len(checks))] if checks else ["True"]
    apply = (["{INSIDE()}"] if inside else []) + list(kw["apply"])
    body = (f"try:\n    change on DEV{rev}{named}:\n"
            f"        apply:\n{lines_of(apply, ' ' * 12)}"
            f"        rollback:\n{lines_of(list(kw['rollback']), ' ' * 12)}"
            f"        verify:\n{lines_of(verify, ' ' * 12)}"
            f"finally:\n    KEEP.append({name if name else 'None'})\n")
    return in_main(body)


def run_case(case: Any, tmp: Path, name: str | None = "c") -> tuple[Ran, dict[str, Any]]:
    held: dict[str, Any] = {}

    def setup(b: Any, mp: pytest.MonkeyPatch) -> None:
        default = res.J_DEFAULT if case.junos else {"d": res.rdev(), **res.IOS_DEFAULT}
        kw = {**default, **case.setup(b, mp)}
        kw.pop("why", None)
        held.update(kw)
        inside = kw.get("inside")
        held["names"] = {"DEV": kw["d"], "REVERT": kw.get("revert"), "CHECKS": kw.get("checks") or [],
                         "INSIDE": (lambda: inside(b) or "") if inside else None}
    # the program text needs the lines first: learn them from the setup of a throw-away bench
    with pytest.MonkeyPatch.context() as mp:
        probe = res.fresh(mp, tmp / "probe")
        default = res.J_DEFAULT if case.junos else {"d": res.rdev(), **res.IOS_DEFAULT}
        if case.id.endswith("s") and case.junos and case.id[:-1] in res.J_ENDINGS:
            kw0 = {**default, **res.J_ENDINGS[case.id[:-1]][0](probe, mp)}  # a leave-stop ending: its base
        else:
            kw0 = {**default, **case.setup(probe, mp)}
    src = program(kw0, name, inside=kw0.get("inside") is not None)
    names: dict[str, Any] = {}

    def full(b: Any, mp: pytest.MonkeyPatch) -> None:
        setup(b, mp)
        names.update(held.pop("names"))
    # `run` puts `names` into the program after the setup ran, so the filled dict is the one it reads
    return run(src, tmp / "run", full, names), held


# =============================================================================================
# The endings of B-i, read through NAME (B14 B-ii point 2; B3.3, B3.4)
# =============================================================================================

STOP_IDS = [c.id for c in res.CASES if c.ends == "stop"]
# A3 has no apply or no rollback lines, which the check refuses before a run; A4 needs an apply line
# Junos must not be sent; R21 with the exit of Bogolang needs its own lines: they stay in B-i
OTHER_IDS = ["A2-error", "A2-own-ChangeError", "E1", "E2-failed", "E4", "B1a", "B1b", "B2-timer", "C1", "C1-warning",
             "C2", "C3a", "C4", "C8", "R1", "R2", "R13", "R15", "R20", "R21", "X1", "X2", "X2-rollback", "J1", "J2",
             "J5", "J6", "J7b", "X1-junos"]
THROUGH = STOP_IDS + OTHER_IDS

SAME_FIELDS = ["name", "state", "done", "dry", "rolled_back", "revert_after", "timer", "stopped", "apply_total",
               "rollback_total", "rollback_went", "rollback_refused", "rollback_not_sent", "refused"]


def norm_why(why: str, kw: dict[str, Any]) -> str:
    """The verify text of the program is its source (`CHECKS[i][0](show)`); B-i wrote another."""
    for i, (_, text) in enumerate(kw.get("checks") or []):
        why = why.replace(f"CHECKS[{i}][0](show)", text)
    return why


@pytest.fixture(scope="module")
def through(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return {"base": tmp_path_factory.mktemp("through"), "got": {}}


def got_case(through: dict[str, Any], cid: str) -> tuple[Ran, dict[str, Any], Any]:
    if cid not in through["got"]:
        case = res.BY_ID[cid]
        ran, kw = run_case(case, through["base"] / cid)
        b_i = res.play(case, through["base"] / f"{cid}-b-i")
        through["got"][cid] = (ran, kw, b_i)
    return through["got"][cid]


def the_name(ran: Ran) -> Any:
    assert ran.keep, "the finally never ran"
    c = ran.keep[-1]
    assert c is not None
    return c


@pytest.mark.parametrize("cid", THROUGH)
def test_b14_the_ending_read_through_name_is_the_ending_of_b_i(through: dict[str, Any], cid: str) -> None:
    ran, kw, b_i = got_case(through, cid)
    c = the_name(ran)
    want = b_i.result
    for f in SAME_FIELDS:
        assert getattr(c, f) == getattr(want, f), (cid, f, getattr(c, f), getattr(want, f))
    assert norm_why(c.why, kw) == want.why, cid
    assert (c.backup is None) == (want.backup is None), cid
    mine = [(x.section, x.state, x.own) for x in c.lines]
    if kw.get("checks") is None:  # B-i ran no verify part; the program has the line `True` (see `program`)
        mine = [x for x in mine if x[0] != "verify"]
    assert mine == [(x.section, x.state, x.own) for x in want.lines], cid


@pytest.mark.parametrize("cid", THROUGH)
def test_b14_the_state_of_each_ending_through_name(through: dict[str, Any], cid: str) -> None:
    ran, _, _ = got_case(through, cid)
    case = res.BY_ID[cid]
    c = the_name(ran)
    assert (c.state, c.rolled_back, c.timer) == (case.state, case.rolled_back, case.timer), cid


@pytest.mark.parametrize("cid", STOP_IDS)
def test_b3_4_a_stop_leaves_no_changeerror_and_name_is_complete_in_finally(through: dict[str, Any], cid: str) -> None:
    ran, _, _ = got_case(through, cid)
    assert isinstance(ran.error, KeyboardInterrupt), (cid, ran.error)
    c = the_name(ran)
    assert c.stopped == "KeyboardInterrupt", cid
    assert c.state != "new" and c.state != "applied", cid


@pytest.mark.parametrize("cid", [c for c in THROUGH if res.BY_ID[c].ends == "change"])
def test_b3_3_e_change_is_name(through: dict[str, Any], cid: str) -> None:
    ran, _, _ = got_case(through, cid)
    assert isinstance(ran.error, ChangeError), (cid, ran.error)
    assert ran.error.change is the_name(ran), cid


@pytest.mark.parametrize("cid", THROUGH)
def test_b2_4_the_error_that_leaves_is_as_with_no_as(through: dict[str, Any], cid: str) -> None:
    ran, kw, b_i = got_case(through, cid)
    plain, _ = run_case(res.BY_ID[cid], through["base"] / f"{cid}-plain", name=None)
    assert type(ran.error) is type(plain.error), cid
    if plain.error is not None:
        assert str(ran.error) == str(plain.error), cid
    assert ran.err == plain.err, cid
    assert ran.out == plain.out, cid
    assert type(ran.error) is type(b_i.error), cid


# =============================================================================================
# B3: NAME through the life of a change
# =============================================================================================

LIFE = """\
d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
change on d as c:
    apply:
        interface GigabitEthernet1/0/48
         description {PEEK_A(c)}
    rollback:
        no vlan {PEEK_R(c)}
    verify:
        SEE(c)
KEEP.append(("after", c.state, c))
"""


def life_names(seen: list[Any]) -> dict[str, Any]:
    def peek_a(c: Any) -> str:
        seen.append(("apply", c.state, c))
        return "new"

    def peek_r(c: Any) -> str:
        seen.append(("rollback", c.state, c))
        return "30"

    def see(c: Any) -> bool:
        seen.append(("verify", c.state, c, [(x.section, x.state) for x in c.lines]))
        return True
    return {"PEEK_A": peek_a, "PEEK_R": peek_r, "SEE": see}


def test_b3_name_is_new_while_the_lines_are_read_applied_in_verify_done_after(tmp_path: Path) -> None:
    seen: list[Any] = []
    ran = run(in_main(LIFE), tmp_path, names=life_names(seen))
    assert ran.error is None, ran.error
    assert [x[:2] for x in seen] == [("apply", "new"), ("rollback", "new"), ("verify", "applied")]
    after = ran.keep[0]
    assert after[:2] == ("after", "done")
    assert all(x[2] is after[2] for x in seen)  # one object from the start
    rows = seen[2][3]
    assert ("apply", "taken") in rows
    assert all(sec != "rollback" for sec, _ in rows)
    assert ran.bench.kit.sent[:3] == ["configure terminal", "interface GigabitEthernet1/0/48", " description new"]


def test_b3_2_name_in_verify_holds_the_rows_made_so_far(tmp_path: Path) -> None:
    seen: list[Any] = []
    ran = run(in_main(LIFE), tmp_path, names=life_names(seen))
    after = ran.keep[0][2]
    assert len(seen[2][3]) < len(after.lines)  # the verify row came after it


WARN_PROG = """\
d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
try:
    change on d as c:
        apply:
            interface GigabitEthernet1/0/48
             description new
        rollback:
            no vlan 30
        verify:
            not c.warnings
except ChangeError as e:
    KEEP.append(("except", e.change is c, e.rolled_back))
KEEP.append(("after", c.state, len(c.warnings)))
"""


def test_b14_3_not_warnings_as_a_verify_line_takes_the_change_back(tmp_path: Path) -> None:
    ran = run(in_main(WARN_PROG), tmp_path, setup=res.say("description new", res.WARN))
    assert ran.error is None, ran.error
    assert ran.keep == [("except", True, True), ("after", "rolled back", 1)]


def test_b14_3_with_no_warning_the_same_change_is_done(tmp_path: Path) -> None:
    ran = run(in_main(WARN_PROG), tmp_path)
    assert ran.error is None, ran.error
    assert ran.keep == [("after", "done", 0)]


def test_b3_3_in_except_changeerror_e_change_is_name(tmp_path: Path) -> None:
    src = in_main("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        try:
            change on d revert_after 5min as c:
                apply:
                    vlan 30
                rollback:
                    no vlan 30
                verify:
                    1 > 2
        except ChangeError as e:
            KEEP.append((e.change is c, c.state, c.rolled_back, c.timer, e.rolled_back))
        KEEP.append(c.state)
        """)
    ran = run(src, tmp_path)
    assert ran.error is None, ran.error
    assert ran.keep == [(True, "rolled back", True, "confirmed", True), "rolled back"]


def test_b3_4_a_stop_read_in_except_keyboardinterrupt(tmp_path: Path) -> None:
    src = in_main("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        try:
            change on d revert_after 5min as c:
                apply:
                    vlan 30
                rollback:
                    no vlan 30
                verify:
                    1 < 2
        except KeyboardInterrupt:
            KEEP.append((c.state, c.timer, c.stopped))
        """)
    ran = run(src, tmp_path, setup=res.boom("configure confirm", 1, KeyboardInterrupt))
    assert ran.error is None, ran.error
    assert ran.keep == [("in doubt", "unsure", "KeyboardInterrupt")]  # C6


def test_b3_5_a_program_error_before_anything_was_sent(tmp_path: Path) -> None:
    bad = ValueError("bad value")

    def inside() -> str:
        raise bad
    src = in_main("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        try:
            change on d as c:
                apply:
                    vlan {INSIDE()}
                rollback:
                    no vlan 30
                verify:
                    1 < 2
        except ValueError as e:
            KEEP.append((e is BAD, c.state, c.why, c.stopped, c.name))
        KEEP.append(c.state)
        """)
    ran = run(src, tmp_path, names={"INSIDE": inside, "BAD": bad})
    assert ran.error is None, ran.error
    assert ran.keep == [(True, "not made", res.A2_ERR.format("ValueError: bad value"), "", "R1"), "not made"]
    assert ran.bench.kit.sent == []


def test_b3_name_before_the_block_is_not_bound(tmp_path: Path) -> None:
    # B2.5: NAME's scope runs "from the header on". Read before the header, Python finds the local
    # not yet bound. AMBIGUOUS (DESIGN.md 17344 to 17346): whether the check refuses it is not said;
    # this test runs the written program only.
    src = in_main("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        print(c.state)
        change on d as c:
            apply:
                vlan 30
            rollback:
                no vlan 30
            verify:
                1 < 2
        """)
    ran = run(src, tmp_path)
    assert isinstance(ran.error, UnboundLocalError), ran.error
    assert ran.bench.kit.sent == []


def test_b2_5_two_changes_with_the_same_name_one_after_the_other(tmp_path: Path) -> None:
    src = in_main("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        change on d as c:
            apply:
                vlan 30
            rollback:
                no vlan 30
            verify:
                1 < 2
        KEEP.append(c)
        try:
            change on d as c:
                apply:
                    vlan 31
                rollback:
                    no vlan 31
                verify:
                    1 > 2
        except ChangeError:
            pass
        KEEP.append(c)
        """)
    ran = run(src, tmp_path)
    assert ran.error is None, ran.error
    first, second = ran.keep
    assert first is not second
    assert (first.state, second.state) == ("done", "rolled back")
    assert [x.text for x in first.lines if x.section == "apply" and not x.own] == ["vlan 30"]


def test_b2_5_a_change_with_as_inside_a_function(tmp_path: Path) -> None:
    top = """\
        class Tool:
            @staticmethod
            def go(d: Device) -> str:
                change on d as r:
                    apply:
                        vlan 30
                    rollback:
                        no vlan 30
                    verify:
                        1 < 2
                KEEP.append(r)
                return r.state
        """
    src = in_main('KEEP.append(Tool.go(Device(name="R1", ip=192.0.2.1, platform="iosxe")))\n', top=top)
    ran = run(src, tmp_path)
    assert ran.error is None, ran.error
    assert ran.keep[0].state == "done" and ran.keep[1] == "done"


def test_b2_5_in_a_parallel_loop_each_turn_has_its_own_name(tmp_path: Path) -> None:
    src = in_main("""\
        devs: list[Device] = [Device(name="R1", ip=192.0.2.1, platform="iosxe"),
                              Device(name="R2", ip=192.0.2.2, platform="iosxe")]
        for d in devs parallel 2:
            change on d as c:
                apply:
                    vlan 30
                rollback:
                    no vlan 30
                verify:
                    1 < 2
            KEEP.append(c)
        """)

    def keep_stdout(b: Any, mp: pytest.MonkeyPatch) -> None:
        mp.setattr(sys, "stdout", sys.stdout)  # the loop wraps it; put it back after
    ran = run(src, tmp_path, setup=keep_stdout)
    assert ran.error is None, ran.error
    assert sorted(c.name for c in ran.keep) == ["R1", "R2"]
    assert ran.keep[0] is not ran.keep[1]
    assert all(c.state == "done" for c in ran.keep)
    for c in ran.keep:
        assert c.device is not None and c.device.name == c.name


def test_b14_5_dry_with_as(tmp_path: Path) -> None:
    src = in_main(DEV_LINE + "\n" + block("change on d revert_after 5min as c:") + "KEEP.append(c)\n")
    ran = run(src, tmp_path, setup=res.dry)
    assert ran.error is None, ran.error
    c = ran.keep[0]
    assert (c.state, c.dry, c.timer) == ("dry", True, "none")
    assert all(x.state == "not sent" for x in c.lines)
    assert ran.bench.kit.sent == []


def test_x2_replay_with_as(tmp_path: Path) -> None:
    src = in_main(DEV_LINE + "\n" + block("change on d as c:") + "KEEP.append(c)\n")
    ran = run(src, tmp_path, setup=res.replay)
    assert ran.error is None, ran.error
    assert ran.keep[0].state == "done" and ran.keep[0].backup is None


@pytest.mark.parametrize("header", ["change on (d\n           ) as c:", "change on d \\\n        as c:",
                                    "change on (d\n           ) revert_after 5min as c:"])
def test_b2_a_header_over_several_lines_with_as_runs(tmp_path: Path, header: str) -> None:
    src = in_main(DEV_LINE + "\n" + block(header) + "KEEP.append(c)\n")
    ran = run(src, tmp_path)
    assert ran.error is None, ran.error
    assert ran.keep[0].state == "done" and ran.keep[0].name == "R1"


# =============================================================================================
# Row A1 and its neighbours: the change could not start (B2.4, B7 A1, E1, E2)
# =============================================================================================

A1_PROG = """\
try:
    change on PICK(){REV} as c:
        apply:
            vlan 30
        rollback:
            no vlan 30
        verify:
            1 < 2
except BaseException as e:
    KEEP.append(e)
finally:
    KEEP.append(c)
"""
A1_PLAIN = """\
try:
    change on PICK(){REV}:
        apply:
            vlan 30
        rollback:
            no vlan 30
        verify:
            1 < 2
except BaseException as e:
    KEEP.append(e)
"""


def a1(tmp: Path, pick: Callable[[], Any], rev: str = "", names: dict[str, Any] | None = None,
       setup: Callable[[Any, pytest.MonkeyPatch], None] | None = None) -> tuple[BaseException, Any, BaseException]:
    """Run the program with and without `as`; give (the error with as, NAME, the error with no as)."""
    given = {"PICK": pick, **(names or {})}
    ran = run(in_main(A1_PROG.replace("{REV}", rev)), tmp / "as", setup=setup, names=given)
    plain = run(in_main(A1_PLAIN.replace("{REV}", rev)), tmp / "plain", setup=setup, names=given)
    assert ran.error is None and plain.error is None  # caught in the program
    assert len(ran.keep) == 2 and len(plain.keep) == 1, (ran.keep, plain.keep)
    assert ran.err == plain.err
    return ran.keep[0], ran.keep[1], plain.keep[0]


def no_rows(c: Any) -> None:
    assert c.lines == [] and c.apply_total == 0 and c.rollback_total == 0
    assert (c.rolled_back, c.timer, c.done, c.dry) == (False, "none", False, False)


def test_a1_the_device_expression_raises(tmp_path: Path) -> None:
    bad = ValueError("no such device")

    def pick() -> Any:
        raise bad
    err, c, plain = a1(tmp_path, pick)
    assert err is bad and plain is bad  # the same object, with and without as
    assert (c.state, c.device, c.name, c.why, c.stopped) == ("not made", None, "", "no such device", "")
    no_rows(c)


def test_a1_the_device_expression_raises_with_no_words(tmp_path: Path) -> None:
    bad = LookupError()

    def pick() -> Any:
        raise bad
    err, c, plain = a1(tmp_path, pick)
    assert err is bad and plain is bad
    assert (c.state, c.device, c.name, c.why) == ("not made", None, "", "LookupError")


def test_a1_a_stop_in_the_device_expression(tmp_path: Path) -> None:
    stop = KeyboardInterrupt()

    def pick() -> Any:
        raise stop
    err, c, plain = a1(tmp_path, pick)
    assert err is stop and plain is stop
    assert (c.state, c.device, c.name, c.stopped) == ("not made", None, "", "KeyboardInterrupt")
    assert c.why == A1_STOP
    no_rows(c)


def test_a1_bogo_change_refuses_the_device_is_set(tmp_path: Path) -> None:
    # B7 A1: `revert_after` under 1 minute; `__bogo_change__` sets the device before its checks
    d = res.rdev()
    err, c, plain = a1(tmp_path, lambda: d, rev=" revert_after REVERT", names={"REVERT": Duration(30, "s")})
    assert type(err) is type(plain) and str(err) == str(plain)
    assert c.state == "not made" and c.device is not None and c.device.name == "R1" and c.name == "R1"
    assert c.why == (str(err) or type(err).__name__)
    no_rows(c)


def test_e1_the_session_cannot_open(tmp_path: Path) -> None:
    d = res.rdev()
    err, c, plain = a1(tmp_path, lambda: d, setup=res.open_fails(lambda: ConnectionError("refused")))
    assert type(err) is type(plain) is ConnectionError and str(err) == str(plain) == "refused"
    assert (c.state, c.name, c.why, c.timer) == ("not made", "R1", "refused", "none")
    # the false `ssh` of the bench raises before the real opening makes its row: only `open` rows, if any
    assert c.device is not None and all(x.section == "open" for x in c.lines)


def test_e2_the_backup_read_fails(tmp_path: Path) -> None:
    d = res.rdev()
    err, c, plain = a1(tmp_path, lambda: d, setup=res.read_fails("show running-config", res.LOST))
    assert type(err) is type(plain) and str(err) == str(plain)
    assert (c.state, c.name, c.timer) == ("not made", "R1", "none")
    assert c.why == (str(err) or type(err).__name__)
    assert [x.section for x in c.lines] == ["read"]


LOOP = """\
for n in ["R1", "R2", "R3"]:
    try:
        change on PICK(n){REV} as c:
            apply:
                vlan 30
            rollback:
                no vlan 30
            verify:
                1 < 2
    except BaseException as e:
        KEEP.append(e)
    finally:
        KEEP.append(c)
"""


def loop_keep(ran: Ran) -> list[Any]:
    return [x for x in ran.keep if not isinstance(x, BaseException)]


def test_b2_4_in_a_loop_the_turn_whose_device_expression_raises_has_its_own_name(tmp_path: Path) -> None:
    def pick(n: str) -> Any:
        if n == "R2":
            raise ValueError("R2 is not known")
        return res.rdev(n)
    ran = run(in_main(LOOP.replace("{REV}", "")), tmp_path, names={"PICK": pick})
    assert ran.error is None, ran.error
    one, two, three = loop_keep(ran)
    assert two is not one and two is not three
    assert (one.state, one.name) == ("done", "R1")
    assert (two.state, two.device, two.name, two.why) == ("not made", None, "", "R2 is not known")
    assert (three.state, three.name) == ("done", "R3")


def test_b2_4_in_a_loop_the_turn_whose_session_cannot_open_has_its_own_name(tmp_path: Path) -> None:
    def setup(b: Any, mp: pytest.MonkeyPatch) -> None:
        good = device.ssh

        def ssh(d: Any, *a: Any, **k: Any) -> Any:
            if d.name == "R2":
                raise ConnectionError("R2 does not answer")
            return good(d, *a, **k)
        mp.setattr(device, "ssh", ssh)
    ran = run(in_main(LOOP.replace("{REV}", "")), tmp_path, setup=setup, names={"PICK": res.rdev})
    assert ran.error is None, ran.error
    one, two, three = loop_keep(ran)
    assert two is not one
    assert (one.state, two.state, three.state) == ("done", "not made", "done")
    assert (two.name, two.why) == ("R2", "R2 does not answer")


def test_b2_4_in_a_loop_the_turn_bogo_change_refuses_has_its_own_name(tmp_path: Path) -> None:
    times = {"R1": Duration(5, "min"), "R2": Duration(30, "s"), "R3": Duration(5, "min")}
    ran = run(in_main(LOOP.replace("{REV}", " revert_after WHEN[n]")), tmp_path,
              names={"PICK": res.rdev, "WHEN": times})
    assert ran.error is None, ran.error
    one, two, three = loop_keep(ran)
    assert two is not one
    assert (one.state, two.state, three.state) == ("done", "not made", "done")
    assert two.name == "R2" and two.device is not None


# =============================================================================================
# The rule of the `__exit__` of `__bogo_result__()` (B2.4), called as Python calls it
# =============================================================================================

def result_cm() -> Any:
    ns = base_ns()
    assert "__bogo_result__" in ns, "__bogo_result__ is not among the names a program gets"
    return ns["__bogo_result__"]()


def test_b2_4_a_new_result_is_new_with_no_device() -> None:
    with result_cm() as r:
        assert (r.state, r.device, r.name, r.why, r.stopped) == ("new", None, "", "", "")
    assert r.state == "new"  # no error: untouched


def test_b2_4_exit_with_no_change_attached_and_an_error_makes_not_made() -> None:
    bad = ValueError("before the change")
    with pytest.raises(ValueError) as got:
        with result_cm() as r:
            raise bad
    assert got.value is bad  # never swallowed, the same object
    assert (r.state, r.why, r.stopped) == ("not made", "before the change", "")


def test_b2_4_exit_with_a_stop_and_no_change_attached() -> None:
    stop = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt) as got:
        with result_cm() as r:
            raise stop
    assert got.value is stop
    assert (r.state, r.stopped, r.why) == ("not made", "KeyboardInterrupt", A1_STOP)


def test_b2_4_exit_returns_none_for_every_error() -> None:
    for e in (ValueError("x"), KeyboardInterrupt(), ChangeError("w", "R1", False), SystemExit(3)):
        cm = result_cm()
        cm.__enter__()
        assert cm.__exit__(type(e), e, None) is None


# the rule through programs: for each kind of error leaving the block, the error is the same object
# as with no `as`, and nothing is swallowed
KINDS = """\
try:
    change on d{AS}:
        apply:
            vlan {INSIDE()}
        rollback:
            no vlan 30
        verify:
            TEST()
except BaseException as e:
    KEEP.append(e)
"""


def kinds_run(tmp: Path, inside: Callable[[], str], test: Callable[[], bool],
              setup: Callable[[Any, pytest.MonkeyPatch], None] | None = None) -> tuple[Ran, Ran]:
    names = {"d": res.rdev(), "INSIDE": inside, "TEST": test}
    named = run(in_main(KINDS.replace("{AS}", " as c") + "KEEP.append(c)\n"), tmp / "as", setup=setup, names=names)
    plain = run(in_main(KINDS.replace("{AS}", "")), tmp / "plain", setup=setup, names=names)
    assert named.error is None and plain.error is None
    return named, plain


def test_b2_4_exit_a_changeerror_of_the_block_leaves_name_as_the_change_left_it(tmp_path: Path) -> None:
    named, plain = kinds_run(tmp_path, lambda: "30", lambda: False)
    e, c = named.keep
    assert isinstance(e, ChangeError) and e.change is c
    assert type(plain.keep[0]) is ChangeError and str(plain.keep[0]) == str(e)
    assert (c.state, c.rolled_back) == ("rolled back", True)


def test_b2_4_exit_a_stop_leaves_name_as_the_change_left_it(tmp_path: Path) -> None:
    named, plain = kinds_run(tmp_path, lambda: "30", lambda: True,
                             setup=res.boom("vlan 30", 1, KeyboardInterrupt))
    e, c = named.keep
    assert isinstance(e, KeyboardInterrupt) and isinstance(plain.keep[0], KeyboardInterrupt)
    assert e is named.bench.kit.raise_at[("vlan 30", 1)]
    assert (plain.keep[0] is plain.bench.kit.raise_at[("vlan 30", 1)])
    assert c.stopped == "KeyboardInterrupt" and c.state == "rolled back"  # the rollback follows a first stop
    assert named.err == plain.err


def test_b2_4_exit_a_program_error_before_anything_was_sent(tmp_path: Path) -> None:
    bad = RuntimeError("the program failed")

    def inside() -> str:
        raise bad
    named, plain = kinds_run(tmp_path, inside, lambda: True)
    e, c = named.keep
    assert e is bad and plain.keep[0] is bad
    assert (c.state, c.why, c.device is not None) == (
        "not made", res.A2_ERR.format("RuntimeError: the program failed"), True)


def test_b2_4_exit_a_program_error_in_verify(tmp_path: Path) -> None:
    bad = RuntimeError("the test failed")

    def test() -> bool:
        raise bad
    named, plain = kinds_run(tmp_path, lambda: "30", test)
    e, c = named.keep
    assert type(e) is type(plain.keep[0]) and str(e) == str(plain.keep[0])
    assert c.state in ("rolled back", "not rolled back")  # the change made its ending, not the __exit__
    assert c.why != "" and c.state != "not made"


def test_b2_4_exit_no_error_leaves_name_untouched(tmp_path: Path) -> None:
    named, plain = kinds_run(tmp_path, lambda: "30", lambda: True)
    assert len(named.keep) == 1 and plain.keep == []
    c = named.keep[0]
    assert (c.state, c.why, c.stopped) == ("done", "", "")


# =============================================================================================
# B11: a change with no `as` is checked, formatted and run as before
# =============================================================================================

PLAIN_PROGRAMS = {
    "plain": DEV_LINE + "\n" + block("change on d:"),
    "revert": DEV_LINE + "\n" + block("change on d revert_after 5min:"),
}


@pytest.mark.parametrize("key", list(PLAIN_PROGRAMS))
def test_b11_a_change_with_no_as_checks_and_formats_as_before(tmp_path: Path, key: str) -> None:
    src = in_main(PLAIN_PROGRAMS[key])
    b = make_build(tmp_path, {"main.bogo": src})
    assert b.ok, show(b)
    assert fmt.tidy(tmp_path / "main.bogo", src) == src
    text = write(parse(src)).text
    assert "__bogo_result__" not in text and "result=" not in text


def test_b11_a_change_with_no_as_runs_as_before(tmp_path: Path) -> None:
    ran = run(in_main(PLAIN_PROGRAMS["revert"]), tmp_path)
    assert ran.error is None and ran.err == ""
    assert ran.bench.kit.sent == [res.ENTRY5, "interface GigabitEthernet1/0/48", " description new", "end",
                                  "configure confirm"]


# =============================================================================================
# B12: bogo fmt keeps the header as written
# =============================================================================================

FMT_SRC = in_main(DEV_LINE + "\n" + block("change on d revert_after 5min as c:") + "print(c.state)\n")


def test_b12_fmt_keeps_the_header_with_as_and_is_stable(tmp_path: Path) -> None:
    once = fmt.tidy(tmp_path / "main.bogo", FMT_SRC)
    assert once == FMT_SRC
    assert fmt.tidy(tmp_path / "main.bogo", once) == once
    assert "        change on d revert_after 5min as c:\n" in once


def test_b12_fmt_keeps_a_messy_header_with_as(tmp_path: Path) -> None:
    messy = in_main(DEV_LINE + "\nx=1\n" + block("change on d revert_after 5min   as   c:"))
    once = fmt.tidy(tmp_path / "main.bogo", messy)
    assert fmt.tidy(tmp_path / "main.bogo", once) == once
    assert "change on d revert_after 5min   as   c:" in once  # B12: the header is copied as written
    assert "x = 1" in once


def test_b12_the_formatted_program_checks_and_runs_the_same(tmp_path: Path) -> None:
    once = fmt.tidy(tmp_path / "main.bogo", FMT_SRC)
    b = make_build(tmp_path / "check", {"main.bogo": once})
    assert b.ok, show(b)
    a = run(FMT_SRC, tmp_path / "a")
    z = run(once, tmp_path / "z")
    assert a.error is None and z.error is None
    assert a.out == z.out == "done\n"


# =============================================================================================
# A program with `as`, built and run by `bogo` itself, on saved answers (never a live session)
# =============================================================================================

def test_b2_a_program_with_as_runs_through_bogo_on_replay(tmp_path: Path) -> None:
    src = in_main("""\
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        try:
            change on d revert_after 5min as c:
                apply:
                    vlan 30
                rollback:
                    no vlan 30
                verify:
                    c.state == "applied"
                    1 > 2
        except ChangeError as e:
            print(f"same: {e.change is c}")
        print(f"state: {c.state}")
        print(f"name: {c.name}")
        """)
    b = make_build(tmp_path, {"main.bogo": src})
    assert b.ok, show(b)
    folder = tmp_path / "replay" / "R1"
    folder.mkdir(parents=True)
    (folder / f"{device._slug('show running-config')}.txt").write_text("hostname R1\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOGO_REPLAY"] = str(tmp_path / "replay")  # the hard rule: never a live session
    p = subprocess.run([sys.executable, "-m", "bogolang._exec", str(tmp_path / "src"), str(tmp_path / "gen"),
                        str(tmp_path / "src" / "main.bogo")], cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == ["same: True", "state: rolled back", "name: R1"]
