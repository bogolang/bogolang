"""Independent tests of step 5c, the second file (DESIGN.md 91.23): the memory of a failed change that may still wait
on the device's timer, shared by the change over NETCONF and the change over SSH; the check of a program; and a real
Ctrl+C sent to a child program.

Written from the contract before the code existed, by the tester of test_netconf_change_independent.py, with the device,
the clocks and the words of that file. The SSH side stands on the false transport of
test_junos_rollback_5b_independent.py: no session over SSH is opened. Everything contacts 127.0.0.1 and ::1 only.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("paramiko")

from bogolang import device  # noqa: E402
from bogolang.change import ChangeError  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.units import Duration  # noqa: E402

from conftest import in_main, make_build, show, where  # noqa: E402
from test_junos_rollback_5b_independent import Dev  # noqa: E402
from test_junos_rollback_5b_independent import Do as Sdo  # noqa: E402
from test_netconf_4c_independent import V6, Env, N, env, host, saved, until  # noqa: E402, F401
from test_netconf_4c_slow_independent import FAKE_KEYRING, LINE, _child_env, _command, _press, _run  # noqa: E402
from test_netconf_change_independent import (  # noqa: E402, F401  (the fixtures too)
    A, A2, B, CLOSED, CM33, CM48_BOTH, CM48_LEFT, CM48_LOCK, CM49, CONFIRM, DOUBT, ENDINGS, F46, FORGET, GO,
    J1, KEY, NO, NOT_BACK, NOT_MADE, OLD, OUT, PORT, REMEMBER, REVOKED_TEXT, ROLL, SEVEN, STAYS, STOPPED,
    SYNTAX, UNDO, W_NO, Clocks, Do, End, Junos, Lab, another_change_fails, block, change, clocks,
    cm14, cm23, cm26, cm31, cm46, cm50, end_in, false, is_, lab, later, no, reads, told, true,
    until_, without)

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

KI = KeyboardInterrupt
SAVED = b'<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0"><data><configuration/></data></rpc-reply>'


# === the next change ======================================================================================

def refused(lab: Lab, left: str = "3 minutes", n: int = 1, until_text: str = "", nc: Any = None, address: str = "",
            name: str = "R1", **kw: Any) -> str:
    """CM46: no backup read, no lock, nothing but the hello."""
    before = len(lab.dev.lines)
    lab.dev.plan = {}
    nc = nc or lab.open(name=name)
    end = lab.run(nc=nc, **{"apply": [A2], **kw})
    want = cm46(address or lab.host, left, n, name=name)
    is_(end, str(end.error), want.replace(until_(n), until_text) if until_text else want)
    assert isinstance(end.error, ChangeError)
    r = end.res
    assert (r.state, r.timer, r.applied, r.backup, r.why) == (NOT_MADE, "none", [], None, str(end.error))
    assert len(lab.dev.lines) == before and nc._door is N._SHUT
    return str(end.error)


def made(lab: Lab, nc: Any = None, **kw: Any) -> End:
    lab.dev.plan = {}
    end = lab.run(nc=nc or lab.open(), **{"apply": [A2], **kw})
    assert end.error is None, end.error
    assert end.res.state == "done" and end.res.applied == [A2]
    return end


def until_of(text: str) -> str:
    m = re.search(r"(?:after|until) ((?:\d{4}-\d\d-\d\d )?\d\d:\d\d:\d\d UTC[+-]\d\d:\d\d)", text)
    assert m, text
    return m[1]


def k8t(lab: Lab) -> End:
    end = lab.run(later(31)(lab))
    is_(end, str(end.error), cm23())
    return end


LOOP = [n for n in STAYS if n != "K16"]


@pytest.mark.parametrize("name", LOOP)
def test_cx111_cx149_cx183_after_each_ending_that_stays(lab: Lab, name: str) -> None:
    end, e = end_in(lab, name)
    told(end, e)
    first = str(end.error) if isinstance(end.error, ChangeError) else end.err
    second = refused(lab)
    assert until_of(first) == until_of(second) == until_of(end.res.why)  # CX156
    lab.clocks.move(78)
    lab.dev.tick()
    assert lab.dev.running == OLD and lab.dev.left is None
    refused(lab, "2 minutes", until_text=until_of(second))
    lab.clocks.move(102)
    made(lab)


@pytest.mark.parametrize("name", [n for n in ENDINGS if n not in STAYS])
def test_cx111_cx151_cx194_after_each_other_ending(lab: Lab, name: str) -> None:
    told(*end_in(lab, name))
    lab.dev.held = lab.dev.foreign = False
    made(lab)


# === the time =============================================================================================

@pytest.mark.parametrize("now", ["", "2026-01-01T00:00:00Z"])
def test_cx150_the_last_second(lab: Lab, now: str) -> None:
    if now:
        lab.env.mp.setenv("BOGO_NOW", now)
    end = k8t(lab)
    lab.clocks.move(179)
    refused(lab, "1 second", until_text=until_of(str(end.error)))
    lab.clocks.move(1)
    made(lab)


def test_cx150_the_wall_clock_alone(lab: Lab) -> None:
    k8t(lab)
    lab.clocks.move(0, 3600)
    refused(lab)


def test_cx150_the_steady_clock_alone(lab: Lab) -> None:
    k8t(lab)
    lab.clocks.move(180, 0)
    made(lab)


def test_cx155_while_the_first_change_stands_in_verify(lab: Lab) -> None:
    lab.dev.plan = {"confirmed": [Do(s=40)]}
    lab.open()
    first = lab.nc
    seen: list[str] = []

    def test(show: Any) -> bool:
        seen.append(refused(lab))
        lab.clocks.move(10)
        seen.append(refused(lab, until_text=until_of(seen[0])))
        return False

    end = lab.run(test, nc=first)
    is_(end, str(end.error), cm23())
    third = refused(lab)
    assert until_of(third) == until_of(str(end.error)) != until_of(seen[0])


def test_cx155_the_answer_never_comes(lab: Lab) -> None:
    lab.small(commit=0.6)
    lab.dev.plan = {"confirmed": [Do(how="never", s=40)]}
    end = lab.run(nc=lab.open(Duration(500, "ms")))
    assert end.res.state == DOUBT
    first = until_of(str(end.error))
    assert first == lab.clocks.until(1)
    for left in ("3 minutes", "2 minutes", "1 minute"):
        refused(lab, left, until_text=first)
        lab.clocks.move(60)
    made(lab)


def test_cx156_the_next_day(lab: Lab) -> None:
    lab.clocks.wall = dt.datetime(2026, 12, 24, 22, 57, 0, tzinfo=dt.timezone.utc)
    end = k8t(lab)
    assert until_of(str(end.error)) == "2026-12-25 00:00:31 UTC+01:00" == until_of(refused(lab))


# === which device =========================================================================================

def test_cx152_the_same_address(lab: Lab) -> None:
    k8t(lab)
    refused(lab, name="R9")
    other = Junos(lab.env, lab.clocks)
    refused(lab, nc=lab.open(server=other.listen(lab.host)))  # another port
    assert other.everything == []


@pytest.mark.skipif(not V6, reason="this machine has no ::1")
def test_cx152_cx186_the_other_family(lab: Lab) -> None:
    k8t(lab)
    lab.clocks.move(78)
    other = lab.dev.listen("::1" if lab.host == "127.0.0.1" else "127.0.0.1")
    made(lab, lab.open(server=other))
    refused(lab, "2 minutes", until_text=lab.clocks.shown(lab.clocks.wall + dt.timedelta(seconds=102)))


def at(lab: Lab, tmp_path: Path, address: str, name: str = "R1", via: Device | None = None) -> Any:
    """A replay of a device at an address that is never contacted."""
    folder = tmp_path / "saved"
    saved(folder, SAVED, name, J1)
    lab.env.mp.setenv("BOGO_REPLAY", str(folder))
    return N.netconf(lab.env.device(address, name), via=via) if via else N.netconf(lab.env.device(address, name))


def failed_replay(lab: Lab, nc: Any) -> None:
    end = lab.run(later(31)(lab), nc=nc)
    is_(end, str(end.error), cm23())


@pytest.mark.parametrize("first, second", [("192.0.2.1", "::ffff:192.0.2.1"), ("::ffff:192.0.2.1", "192.0.2.1"),
                                           ("2001:db8::1", "2001:DB8:0::1")])
def test_cx152_cx153_cx172_one_address_in_two_forms(lab: Lab, tmp_path: Path, first: str, second: str) -> None:
    failed_replay(lab, at(lab, tmp_path, first))
    nc = at(lab, tmp_path, second)
    refused(lab, nc=nc, address=str(IP(second)))


def test_cx172_another_address(lab: Lab, tmp_path: Path) -> None:
    failed_replay(lab, at(lab, tmp_path, "2001:db8::1"))
    made(lab, at(lab, tmp_path, "192.0.2.1"))


def test_cx152_through_a_jump_host(lab: Lab, tmp_path: Path) -> None:
    failed_replay(lab, at(lab, tmp_path, "192.0.2.1"))
    refused(lab, nc=at(lab, tmp_path, "192.0.2.1", via=lab.env.device("192.0.2.9", "J1", "ios")), address="192.0.2.1")


def test_cx153_a_good_replay_leaves_nothing(lab: Lab, tmp_path: Path) -> None:
    for _ in range(2):
        made(lab, at(lab, tmp_path, "192.0.2.1"))


def test_cx153_a_dry_run(lab: Lab) -> None:
    k8t(lab)
    with lab.env.mp.context() as m:
        m.setenv("BOGO_DRY", "1")
        nc = lab.open()
        assert lab.run(nc=nc).res.state == "dry"
    refused(lab)
    change._forget_all()
    with lab.env.mp.context() as m:
        m.setenv("BOGO_DRY", "1")
        assert lab.run(nc=lab.open()).res.state == "dry"
    made(lab)


def test_cx173_the_address_of_the_session(lab: Lab, tmp_path: Path) -> None:
    folder = tmp_path / "saved"
    saved(folder, SAVED, "R1", J1)
    lab.env.mp.setenv("BOGO_REPLAY", str(folder))
    d = lab.env.device("192.0.2.1")
    nc = N.netconf(d)
    d.ip = IP("192.0.2.9")
    failed_replay(lab, nc)
    refused(lab, nc=N.netconf(lab.env.device("192.0.2.1")), address="192.0.2.1")
    made(lab, N.netconf(lab.env.device("192.0.2.9")))


@pytest.mark.parametrize("bad", ["first", "second"])
def test_cx171_two_devices_behind_one_address(lab: Lab, bad: str) -> None:
    """The outer change has passed both looks when the inner one, on the other device, runs from its start to its end."""
    other = Junos(lab.env, lab.clocks)
    inner_nc, outer_nc = lab.open(server=other.listen(lab.host)), lab.open()
    ends: list[tuple[Any, BaseException | None]] = []
    checks = {False: true(lab), True: later(31)(lab)}

    def inner() -> None:
        ends.append(block(inner_nc, [checks[bad == "first"]], [A], [B], Duration(1, "min")))

    lab.dev.plan = {"load": [Do(then=inner)]}
    outer = lab.run(checks[bad == "second"], nc=outer_nc)
    assert (ends[0][0].state, outer.res.state) == ((NOT_BACK, "done") if bad == "first" else ("done", NOT_BACK))
    refused(lab)


def test_cx169_a_loop_of_good_changes(lab: Lab) -> None:
    made(lab)
    assert lab.run(apply=[A]).error is None
    assert lab.dev.running == [*OLD, A2[4:], A[4:]] and not any(change._WAITING.values())


@pytest.mark.parametrize("k, part", [({"apply": ["edit x"]}, "must not be sent"), ({"rollback": ["rollback 0"]}, "rollback 0"),
                                     ({"apply": []}, "has no apply lines")])
def test_cx181_a_bad_line_is_told_first(lab: Lab, k: dict[str, list[str]], part: str) -> None:
    k8t(lab)
    end = lab.run(**k)  # type: ignore[arg-type]
    assert part in str(end.error) and "earlier change" not in str(end.error)


def test_cx181_the_memory_before_the_capabilities(lab: Lab) -> None:
    k8t(lab)
    lab.use(without("validate"))
    refused(lab)


def test_cx182_a_refused_change_changes_nothing(lab: Lab) -> None:
    said = until_of(str(k8t(lab).error))
    for left in ("3 minutes", "3 minutes", "2 minutes"):
        refused(lab, left, until_text=said)
        lab.clocks.move(50)
    lab.clocks.move(30)
    made(lab)


# === two threads, and the second look =====================================================================

def test_cx154_another_change_during_verify(lab: Lab) -> None:
    first = lab.open()

    def test(show: Any) -> bool:
        refused(lab)
        dev, end = over_ssh(lab)
        is_(end, str(end.error), cm46(lab.host, name="edge1"))
        assert (dev.opened, dev.sent) == (0, [])
        return True

    assert lab.run(test, nc=first).res.state == "done"


def test_cx174_the_second_look(lab: Lab) -> None:
    end, e = end_in(lab, "K16")
    told(end, e)
    assert end.res.backup is not None and end.res.backup.exists()
    assert [(x.section, x.state, x.why) for x in end.res.lines if not x.own] == [("apply", "not sent", CM49)]
    lab.clocks.move(180)
    made(lab, lab.nc)


def test_cx174_the_look_decides(lab: Lab) -> None:
    lab.open()
    fails = another_change_fails(lab)

    def go() -> None:
        fails()
        lab.clocks.move(175)

    lab.dev.plan = {"backup": [Do(then=go)], "discard": [Do(s=10)]}
    end = lab.run(nc=lab.nc)
    shown = lab.clocks.shown(lab.clocks.wall - dt.timedelta(seconds=5))
    is_(end, str(end.error), cm46(lab.host, "5 seconds", last=CM48_BOTH).replace(until_(), shown))


@pytest.mark.parametrize("plan, last, reason, stop", [
    ({"discard": Do(NO)}, CM48_LOCK, "", False), ({"discard": Do(how="cut")}, CM48_LEFT, "{ANY}", False),
    ({"unlock": Do(NO)}, CM48_LEFT, W_NO, False), ({"unlock": Do(how="cut")}, CM48_LEFT, "{ANY}", False),
    ({"discard": Do(how="stop")}, CM48_LEFT + CM33, STOPPED, True), ({"unlock": Do(how="stop")}, CM48_LEFT + CM33, STOPPED, True),
    ({"discard": Do(no(REVOKED_TEXT))}, CM48_LEFT + cm50("nothing"), "", False)], ids=range(7))
def test_cx175_cx193_the_release_of_the_second_look(lab: Lab, plan: dict[str, Do], last: str, reason: str, stop: bool) -> None:
    lab.open()
    lab.dev.plan = {"backup": [Do(then=another_change_fails(lab))], **{k: [v] for k, v in plan.items()}}
    end = lab.run(nc=lab.nc)
    is_(end, end.res.why, cm46(lab.host, last=last))
    assert isinstance(end.error, KI if stop else ChangeError)
    assert end.err.count("did not release") == (1 if reason else 0)
    if reason:
        is_(end, next(x for x in end.err.splitlines() if "did not release" in x), cm31(reason))
        lab.env.fails(RuntimeError, lab.nc.get_config)
    else:
        assert "<version>" in lab.nc.get_config().text
    refused(lab)


def test_cx189_a_stop_after_the_second_look(lab: Lab) -> None:
    real = N.NetconfSession._rpc
    lab.open()
    mine = lab.nc

    def spy(self: Any, name: str, *a: Any, **k: Any) -> Any:
        if name == "discard-changes" and self is mine:
            raise KI
        return real(self, name, *a, **k)

    lab.env.mp.setattr(N.NetconfSession, "_rpc", spy)
    lab.dev.plan = {"backup": [Do(then=another_change_fails(lab))]}
    end = lab.run(nc=mine)
    assert isinstance(end.error, KI) and end.res.stopped == KEY
    assert lab.dev.got() == GO[:2]
    assert end.err.count("The change on R1") == end.err.count("did not release") == 1
    is_(end, end.res.why, cm46(lab.host, last=CM48_LEFT + CM33))
    assert end.err.index("The change on R1") < end.err.index("did not release")


# === with the change over SSH =============================================================================

def over_ssh(lab: Lab, check: Any = None, plan: dict[str, list[Sdo]] | None = None, after: Duration = Duration(1, "min"),
             ) -> tuple[Dev, End]:
    """A change on the Device itself, on the false transport of step 5b, at the address of the server."""
    dev = Dev(lab.clocks)  # type: ignore[arg-type]
    dev.plan = plan or {}
    d = Device(name="edge1", ip=IP(lab.host), platform="junos")
    with lab.env.mp.context() as m:
        m.setattr(device, "ssh", dev.ssh)
        end = lab.run([check or true(lab)], nc=d, after=after)
    return dev, end


@pytest.mark.parametrize("name", ["K4 cut", "K5", "K7 cut", "K8t", "K10 read", "K11 cut", "K15"])
def test_cx170_netconf_then_ssh(lab: Lab, name: str) -> None:
    told(*end_in(lab, name))
    dev, end = over_ssh(lab)
    is_(end, str(end.error), cm46(lab.host, name="edge1"))
    assert (dev.opened, dev.sent, dev.reads) == (0, [], [])


@pytest.mark.parametrize("name", ["SM1a", "SM8", "SM11"])
def test_cx170_ssh_then_netconf(lab: Lab, name: str) -> None:
    lost = ConnectionError("lost")
    plan = {"SM1a": {}, "SM8": {"CC": [Sdo(ans=lost)]}, "SM11": {"commit": [Sdo(ans="error: no")]}}[name]
    _, end = over_ssh(lab, later(31)(lab) if name == "SM1a" else None, plan)
    assert end.res.state == {"SM1a": NOT_BACK, "SM8": DOUBT, "SM11": "not confirmed"}[name], end.error
    refused(lab)


# === where the time starts again (5-71) ===================================================================

TEN = Duration(10, "min")


def test_cx188_a_long_verify(lab: Lab) -> None:
    lab.dev.plan = {"unlock": [Do(s=20)]}
    end = lab.run(later(1200)(lab), after=TEN)
    is_(end, str(end.error), cm23(n=10, closed=cm50("nothing") + CLOSED))
    assert until_of(str(end.error)) == lab.clocks.until(10)
    refused(lab, "12 minutes", 10)


def test_cx188_the_same_over_ssh(lab: Lab) -> None:
    _, end = over_ssh(lab, later(1200)(lab), after=TEN)
    assert until_of(str(end.error)) == lab.clocks.until(10)
    refused(lab, "12 minutes", 10)


def test_cx188_another_thread_gets_the_lock_after_the_release(lab: Lab) -> None:
    gate, first, other = threading.Event(), lab.open(), lab.open()
    ends: list[tuple[Any, BaseException | None]] = []

    def wait() -> None:
        gate.wait(20)

    lab.dev.plan = {"backup": [Do(), Do(then=wait)],
                    "close": [Do("<ok/>", did=True, then=gate.set)]}
    t = threading.Thread(target=lambda: ends.append(block(other, [], [A2], [B], TEN)), daemon=True)

    def test(show: Any) -> bool:
        lab.clocks.move(1200)
        t.start()
        assert until(lambda: lab.dev.everything.count("backup") == 2)
        return False

    end = lab.run(test, nc=first, after=TEN)
    t.join(20)
    assert end.res.state == NOT_BACK
    res, error = ends[0]
    assert res.state == NOT_MADE and str(error).endswith(CM48_BOTH), error
    assert lab.dev.got(1) == ["backup", "lock", *OUT]


def test_cx188_the_line_is_cut_after_nine_minutes(lab: Lab) -> None:
    lab.dev.plan = {"read": [Do(how="cut")]}

    def test(show: Any) -> bool:
        lab.clocks.move(540)
        return reads(lab)(show)

    end = lab.run(test, after=TEN)
    is_(end, str(end.error), cm26(why="the verify line `T` could not be read ({ANY})", n=10))
    refused(lab, "12 minutes", 10)


@pytest.mark.parametrize("answer, plan", [(True, {}), (False, {}), (True, {"confirm": [Do(s=61)]})], ids=["K1", "K8", "K7t"])
def test_cx188_a_known_end_starts_nothing(lab: Lab, answer: bool, plan: dict[str, list[Do]]) -> None:
    lab.dev.plan = plan
    end = lab.run(later(540, answer)(lab), after=TEN)
    assert end.res.state in ("done", "rolled back", DOUBT)
    made(lab)


@pytest.mark.parametrize("where_", ["discard", "unlock"])
@pytest.mark.parametrize("name", SEVEN)
def test_cx188_a_slow_release_in_the_seven(lab: Lab, name: str, where_: str) -> None:
    e = ENDINGS[name](lab.host)
    lab.open()
    lab.dev.plan = {**e.plan(lab), where_: [Do(s=20)]}
    end = lab.run(e.check(lab), rollback=[e.rollback], nc=lab.nc)
    is_(end, str(end.error), e.message)  # UNTIL counts from the end of the release
    assert until_of(refused(lab)) == until_of(str(end.error))


@pytest.mark.parametrize("do", [Do(s=20), Do(how="stop"), Do(how="cut")], ids=["slow", "stop", "lost"])
def test_cx188_a_refused_commit_puts_nothing_back(lab: Lab, do: Do) -> None:
    lab.dev.plan = {"confirmed": [Do(F46)], "unlock": [do]}
    assert lab.run().res.state == NOT_MADE
    made(lab)


@pytest.mark.parametrize("how", ["stands", "waits"])
@pytest.mark.parametrize("name", SEVEN)
def test_cx185_a_timer_that_the_lock_holds_back(lab: Lab, name: str, how: str) -> None:
    setattr(lab.dev, how, True)
    if name in ("K5", "K8t"):
        end = lab.run(later(600, name == "K5")(lab))
        is_(end, str(end.error), ENDINGS[name](lab.host).message)
    else:
        end, _ = end_in(lab, name)
    refused(lab)
    lab.clocks.move(78)
    lab.dev.tick()
    assert lab.dev.running == OLD
    lab.clocks.move(102)
    made(lab)


def test_cx185_a_session_that_the_device_keeps(lab: Lab) -> None:
    """The first gap of 5-76 (a), pinned."""
    lab.dev.stands = lab.dev.keeps = True
    end, _ = end_in(lab, "K10p line")
    assert "Check the device." in str(end.error)
    lab.clocks.move(180)
    end = lab.run(apply=[A2])
    assert "another session holds the configuration" in str(end.error)
    lab.dev.keeps, lab.dev.holder, lab.dev.draft = False, None, list(lab.dev.running)
    made(lab)
    assert A[4:] in lab.dev.running and lab.dev.left is None


# === the words of a rollback in a refused commit, and what is not clear ===================================

@pytest.mark.parametrize("body", [no("commit confirmed will be automatically rolled back in 10 minutes unless confirmed"),
                                  no("rollback pending"), SYNTAX + "<ok/>"], ids=["rolled back", "pending", "and ok"])
def test_cx176_cx177_the_entry_stays(lab: Lab, body: str) -> None:
    lab.dev.plan = {"confirmed": [Do(body)]}
    assert lab.run().res.state == DOUBT
    refused(lab)


# === a stop at the memory (5-72, 5-73) ====================================================================

def hook(lab: Lab, name: str, when: str, nth: int = 1) -> None:
    """A stop just before or just after the nth call of a function of the memory."""
    real, seen = getattr(change, name), [0]

    def spy(*a: Any, **k: Any) -> Any:
        seen[0] += 1
        if when == "before" and seen[0] == nth:
            raise KI
        got = real(*a, **k)
        if when == "after" and seen[0] == nth:
            raise KI
        return got

    lab.env.mp.setattr(change, name, spy)


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("ending, answer", [("K7s", True), ("K12c", False)])
def test_cx178_cx190_a_stop_at_the_way_out(lab: Lab, ending: str, answer: bool, when: str) -> None:
    nc = lab.open()
    hook(lab, FORGET, when)
    end = lab.run(true(lab) if answer else false(lab), nc=nc)
    told(end, ENDINGS[ending](lab.host))
    lab.dev.running = list(OLD)
    if when == "before":
        refused(lab)
    else:
        made(lab)


@pytest.mark.parametrize("when", ["before", "after"])
def test_cx178_a_stop_at_the_way_out_of_a_refused_commit(lab: Lab, when: str) -> None:
    lab.dev.plan = {"confirmed": [Do(F46)]}
    nc = lab.open()
    hook(lab, FORGET, when)
    end = lab.run(nc=nc)
    assert isinstance(end.error, KI) and end.res.state == NOT_MADE, end.res.why
    assert end.res.why.endswith("Nothing was applied: the draft was emptied.")
    if when == "before":
        assert "earlier change" in str(lab.run(apply=[A2]).error)
    else:
        made(lab)


@pytest.mark.parametrize("when", ["before", "after"])
def test_cx179_a_stop_at_the_way_in(lab: Lab, when: str) -> None:
    nc = lab.open()
    hook(lab, REMEMBER, when)
    told_ = lab.run(nc=nc)
    is_(told_, told_.res.why, ENDINGS["K4 stop"](lab.host).message)
    assert isinstance(told_.error, KI) and "confirmed 60" not in lab.dev.got()
    refused(lab)


@pytest.mark.parametrize("stop", [False, True])
def test_cx180_the_commit_was_surely_not_sent(lab: Lab, stop: bool) -> None:
    lab.dev.plan = {"validate": [Do(how="after", then=lambda: setattr(lab.clocks, "on_read", lab.client_sees_the_end))]}
    nc = lab.open()
    if stop:
        hook(lab, FORGET, "after")
    end = lab.run(nc=nc)
    assert "it frees them when it ends the session" in end.res.why and end.res.state == NOT_MADE, end.res.why
    if stop:
        assert isinstance(end.error, KI)
    else:
        is_(end, str(end.error), cm14("the device closed the session before the commit was sent"))
    assert lab.dev.got() == GO[:5]
    made(lab)


@pytest.mark.parametrize("how", ["some bytes", "no byte", "no thread", "no field"])
def test_cx187_nobody_knows_whether_it_was_sent(lab: Lab, how: str) -> None:
    paramiko = pytest.importorskip("paramiko")

    nc = lab.open()
    if how in ("some bytes", "no byte"):
        real = paramiko.Channel.sendall

        def sendall(self: Any, data: bytes) -> Any:
            if b"confirm-timeout" in data:
                if how == "some bytes":
                    real(self, data[:-9])
                raise OSError("broken")
            return real(self, data)

        lab.env.mp.setattr(paramiko.Channel, "sendall", sendall)
    elif how == "no thread":
        start, main = threading.Thread.start, threading.current_thread()

        def arm() -> None:
            def broken(self: Any) -> None:
                if threading.current_thread() is main:
                    lab.env.mp.setattr(threading.Thread, "start", start)
                    raise RuntimeError("can't start new thread")
                start(self)
            lab.env.mp.setattr(threading.Thread, "start", broken)

        lab.dev.plan = {"validate": [Do(then=lambda: setattr(lab.clocks, "on_read", arm))]}
    else:
        rpc = N.NetconfSession._rpc

        def odd(self: Any, name: str, *a: Any, **k: Any) -> Any:
            if name == "commit confirmed":
                raise RuntimeError("odd")
            return rpc(self, name, *a, **k)

        lab.env.mp.setattr(N.NetconfSession, "_rpc", odd)
    end = lab.run(nc=nc)
    assert (end.res.state, end.res.timer) == (DOUBT, "unsure"), end.res.why
    assert "while the commit was sent" in str(end.error)
    lab.env.mp.setattr(N.NetconfSession, "_rpc", N.NetconfSession._rpc)
    refused(lab)


@pytest.mark.parametrize("when", ["before", "after"])
def test_cx168_a_stop_at_the_opening_of_the_door(lab: Lab, when: str) -> None:
    cls, real, armed = N.NetconfSession, N.NetconfSession.__setattr__, [True]
    nc = lab.open()

    def put(self: Any, name: str, value: Any) -> None:
        now = name == "_door" and value is not N._SHUT and armed[0]
        if now and when == "before":
            armed[0] = False
            raise KI
        real(self, name, value)
        if now:
            armed[0] = False
            raise KI

    lab.env.mp.setattr(cls, "__setattr__", put)
    end = lab.run(nc=nc)
    assert isinstance(end.error, KI) and end.res.state == NOT_MADE and not armed[0]
    assert nc._door is N._SHUT and lab.dev.got() == ["backup"]


# === the check of a program ===============================================================================

HEAD = 'd: Device = Device(name="R1", ip=192.0.2.1, platform="junos")\n'
PARTS = """\
        apply:
            {apply}
        rollback:
            {rollback}
        verify:
            {verify}
"""


def program(target: str, verify: str = "tcping(192.0.2.1, 22)", rollback: str = "rollback 1", apply: str = A,
            head: str = "") -> str:
    body = f"with {target} as nc:\n    change on nc:\n" if target.startswith(("netconf", "ssh")) else \
        f"if True:\n    change on {target}:\n"
    return in_main(HEAD + head + body + PARTS.format(apply=apply, rollback=rollback, verify=verify))


def test_cx1_a_change_on_a_netconf_session_passes(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": program("netconf(d)", 'nc.get_config("configuration/system").text != ""')})
    assert b.ok, b.diags


def test_cx4_show_in_verify(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": program("netconf(d)", '"26" in show("version")')})
    assert not b.ok and where(b) == {("main.bogo", 13)}, b.diags  # the line of the show()
    assert [(x.message, str(x.hint).rstrip(".")) for x in b.diags] == [
        ("show() does not work in a change over NETCONF", 'Read with nc.get_config(path), or with ssh(d).show("...")')]


@pytest.mark.parametrize("line, wrong", [("rollback 0", True), ("rollback 00", True), ("rollback 1", False)])
def test_cx35_rollback_0_in_the_check(tmp_path: Path, line: str, wrong: bool) -> None:
    b = make_build(tmp_path, {"main.bogo": program("netconf(d)", rollback=line)})
    assert b.ok is not wrong, b.diags
    if wrong:
        assert where(b) == {("main.bogo", 11)}, b.diags
        text = " ".join(x.message + " " + str(getattr(x, "hint", "")) for x in b.diags)
        assert "cannot undo a change over NETCONF: it is the configuration with the change in it" in text
        assert "Write `rollback 1`" in text


def test_cx35_over_ssh_the_run_alone_refuses(tmp_path: Path) -> None:
    assert make_build(tmp_path, {"main.bogo": program("ssh(d)", rollback="rollback 0")}).ok


def test_cx6_no_rollback(tmp_path: Path) -> None:
    text = re.sub(r"\n +rollback:\n +rollback 1", "", program("netconf(d)"))
    assert "rollback" not in text
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok and "NetconfSession" not in " ".join(x.message for x in b.diags), b.diags


def test_cx7_a_secret(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": program("netconf(d)", apply="set system host-name {word}",
                                                   head='word: Secret = secret("x")\n')})
    assert not b.ok and "NetconfSession" not in " ".join(x.message for x in b.diags), b.diags


CX3 = {"device": ("d", ""), "session": ("ssh(d)", ""), "one of two": ("t", "t: Device | Session = d if len(args) else ssh(d)\n"),
       "maybe": ("t", "t: Device | None = d if len(args) else None\nassert t is not None\n")}


@pytest.mark.parametrize("name", CX3)
def test_cx3_the_other_targets_pass_as_before(tmp_path: Path, name: str) -> None:
    target, head = CX3[name]
    b = make_build(tmp_path, {"main.bogo": program(target, '"26" in show("version")', head=head)})
    assert b.ok and b.diags == [], show(b)


def test_cx3_an_untyped_target_is_refused_as_before(tmp_path: Path) -> None:
    """READING 11: "the same rows to the letter" holds for the words of this refusal too, seen at 39571fb."""
    b = make_build(tmp_path, {"main.bogo": program("t", '"26" in show("version")',
                                                   head="import json\nt: Untyped = json.loads('1')\n")})
    assert [(d.line, d.message) for d in b.diags] == [
        (9, "the device of change on wants a Device | Session, got an Untyped")], show(b)


# === child programs =======================================================================================

PROGRAMS = {
    "Change": """\
        d: Device = Device(name="R1", ip=IP(args[0]), platform="junos")
        with netconf(d, port=int(args[1]), timeout=60s) as nc:
            change on nc revert_after 1min:
                apply:
                    set interfaces ge-0/0/5 description spare
                rollback:
                    rollback 1
                verify:
                    Hold.on(nc, args[2])
            print("done", flush=True)
        """,
    "Four": """\
        devices: list[Device] = [Device(name="R" + p, ip=IP(args[0]), platform="junos", site=p) for p in args[1:]]
        for d in devices parallel 1:
            with netconf(d, port=int(d.site)) as nc:
                change on nc:
                    apply:
                        set interfaces ge-0/0/5 description spare
                    rollback:
                        rollback 1
        """,
    "Example": """\
        sw: Device = Device(name="edge-sw2", ip=ip"2001:db8::21", platform="junos")
        port: str = "configuration/interfaces/interface[name=ge-0/0/5]"
        with netconf(sw, timeout=2min) as nc:
            change on nc revert_after 5min as c:
                apply:
                    set interfaces ge-0/0/5 description spare
                rollback:
                    rollback 1
                verify:
                    nc.get_config(port).value("description") == "spare"
            print(c.state, flush=True)
        """,
}
HOLD = """\
class Hold:
    @staticmethod
    def on(nc: NetconfSession, how: str) -> bool:
        if how == "wait":
            print("waits", flush=True)
            wait until how == "" timeout 30s
        if how == "read":
            nc.get_config("configuration/system")
        return how == "true"
"""


@pytest.fixture(scope="module")
def programs(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    done: dict[str, Path] = {}

    def give(name: str) -> Path:
        if name not in done:
            base = tmp_path_factory.mktemp(name)
            b = make_build(base, {f"{name}.bogo": in_main(PROGRAMS[name], HOLD if name == "Change" else "", name)},
                           f"{name}.bogo")
            assert b.ok, b.diags
            (base / "fake" / "keyring").mkdir(parents=True)
            (base / "fake" / "keyring" / "__init__.py").write_text(FAKE_KEYRING, encoding="utf-8")
            (base / "fake" / "keyring" / "errors.py").write_text("class KeyringError(Exception): ...\n", encoding="utf-8")
            done[name] = base
        return done[name]
    return give


STOPS: dict[str, tuple[str, str, list[str], str]] = {  # the silent request, the verify line, what arrived, the sentence
    "CX82 backup": ("backup", "true", GO[:1], "was not made: the program was stopped (KeyboardInterrupt) during the backup read"),
    "CX82 lock": ("lock", "true", GO[:2], "If the device made the lock, it keeps it"),
    "CX83 line": ("load", "true", GO[:3], "If the device still holds the draft and the lock"),
    "CX84 check": ("validate", "true", GO[:5], "If the device still holds the draft and the lock"),
    "CX85 commit": ("confirmed", "true", GO, "is not confirmed: the program was stopped while the commit was sent"),
    "CX86 wait": ("", "wait", [*UNDO, "unlock"], f"failed: {STOPPED}. The rollback lines were sent."),
    "CX87 read": ("read", "read", [*GO, "read"], f"failed: {STOPPED}. THE ROLLBACK COULD NOT BE SENT"),
    "CX88 confirm": ("confirm", "true", CONFIRM, "the program was stopped at the confirming commit"),
    "CX89 rollback": ("roll", "false", ROLL[:-1], f"THE ROLLBACK WAS STOPPED ({KEY}) before its commit"),
    "CX90 its commit": ("undo", "false", UNDO, "THE ROLLBACK MAY NOT HAVE GONE IN: the program was stopped"),
}


@pytest.mark.parametrize("name", STOPS)
def test_cx82_to_cx90_a_real_ctrl_c(lab: Lab, programs: Callable[[str], Path], tmp_path: Path, name: str) -> None:
    where_, verify, got, words_ = STOPS[name]
    base = programs("Change")
    if where_:
        lab.dev.plan = {where_: [Do(how="never")]}
    s = lab.server
    ready = (lambda: lab.dev.everything == got) if where_ else (lambda: "confirmed 60" in lab.dev.everything)
    end = _press(_command(base, "Change", lab.host, s.port, verify), tmp_path, _child_env(base, lab.env), ready,
                 0.3 if where_ else 1.5)
    err = end["err"]
    assert end["code"] == 130, end
    assert "Traceback" not in err and err.count("The change on R1") == 1 and words_ in err, err
    assert err.splitlines().count(LINE) == 1 and "done" not in end["out"]
    assert lab.dev.got() == got
    assert s.gone()


def test_a_child_program_makes_a_good_change(lab: Lab, programs: Callable[[str], Path]) -> None:
    p = _run(programs("Change"), lab.env, "Change", lab.host, lab.server.port, "true")
    assert (p.returncode, p.stdout.strip()) == (0, "done"), p.stderr
    assert lab.dev.got() == [*CONFIRM, "unlock", "close"]


def test_cx165_a_stop_in_a_parallel_loop(lab: Lab, programs: Callable[[str], Path], tmp_path: Path) -> None:
    """The stated limit of 5-69: every turn still runs, and the devices still to come are changed."""
    base = programs("Four")
    four = [Junos(lab.env, Clocks()) for _ in range(4)]
    ports = [d.listen(lab.host).port for d in four]
    four[0].plan = {"validate": [Do(wait=2)]}
    end = _press(_command(base, "Four", lab.host, *ports), tmp_path, _child_env(base, lab.env),
                 lambda: "validate" in four[0].everything, 0.3)
    assert end["code"] == 130, end
    for d in four:
        assert A[4:] in d.running


def test_cx115_the_example_under_replay(lab: Lab, programs: Callable[[str], Path], tmp_path: Path) -> None:
    folder = tmp_path / "saved"
    lab.dev.running.append(A[4:])
    with lab.env.mp.context() as m:
        m.setenv("BOGO_SAVE_REPLAY", str(folder))
        nc = lab.open(name="edge-sw2")
        nc.get_config()
        nc.get_config(PORT)
    p = _run(programs("Example"), lab.env, "Example", BOGO_REPLAY=str(folder))
    assert (p.returncode, p.stdout.strip()) == (0, "done"), p.stderr
