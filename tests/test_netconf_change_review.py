"""The tests added by the code review of step 5c (DESIGN.md 91.23), for the planted faults that the two independent
files did not catch, and a true race of threads on one address. The device, the clocks and the words are those of
test_netconf_change_independent.py. Everything contacts 127.0.0.1 and ::1 only.
"""
from __future__ import annotations

import ast
import datetime as dt
import re
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("paramiko")

from bogolang import change  # noqa: E402
from bogolang.change import ChangeError  # noqa: E402
from bogolang.units import Duration  # noqa: E402

from conftest import in_main, make_build, where  # noqa: E402
from test_netconf_4c_independent import N, env, host  # noqa: E402, F401  (the fixtures)
from test_netconf_change_independent import (  # noqa: E402, F401  (the fixtures too)
    A, A2, B, CAP, CLOSED, CM33, ENDINGS, GONE_PATH, J1, KEY, MIN, NO, NOT_BACK, NOT_MADE, RE0, UNDO,
    W_NO, WARN, Do, Lab, Loud, block, clocks, cm12, cm22, count, end_in, ended, false, is_, lab, later,
    line, told, true)

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

KI = KeyboardInterrupt
SPARE = "set interfaces ge-0/0/6 description spare"


def ends(lab: Lab, what: Any) -> None:
    """`what` runs in the place of the end of the session; it is given the real one."""
    real = N.NetconfSession._end

    def end(self: Any, lost: str = "cut") -> Any:
        return what(lambda: real(self, lost), self)

    lab.env.mp.setattr(N.NetconfSession, "_end", end)


def until_of(end: Any) -> str:
    m = re.search(r"until (\d\d:\d\d:\d\d UTC\+01:00)", end.res.why)
    assert m, end.res.why
    return m[1]


def full(lab: Lab) -> str:
    """UNTIL of an entry whose time starts now."""
    return lab.clocks.until(1)


# === the memory: its time starts again before the line is ended, and after it (5-71) ======================

def test_the_time_starts_again_before_the_line_is_ended(lab: Lab) -> None:
    left: list[float] = []

    def end(real: Any, nc: Any) -> None:
        left.append(change._waits(nc._ip))
        real()

    lab.open()
    lab.dev.plan = {"roll": [Do(how="cut", s=20)]}
    ends(lab, end)
    assert lab.run(false(lab), nc=lab.nc).res.state == NOT_BACK
    # the session ends the line itself first, 20 s after the commit was answered; then the change does
    assert left[:2] == [160, 180]


@pytest.mark.parametrize("plan, nth", [({"roll": Do(how="cut")}, 2), ({"undo": Do(NO), "unlock": Do(NO)}, 1)],
                         ids=["a lost line", "a lock not given back"])
def test_the_time_starts_again_after_the_line_is_ended(lab: Lab, plan: dict[str, Do], nth: int) -> None:
    calls: list[int] = []

    def end(real: Any, nc: Any) -> None:
        real()
        calls.append(1)
        if len(calls) == nth:  # of a lost line the first is of the session itself, the second of the change
            lab.clocks.move(4)  # the end of a line takes its time

    lab.open()
    lab.dev.plan = {k: [v] for k, v in plan.items()}
    ends(lab, end)
    end_ = lab.run(false(lab), nc=lab.nc)
    assert change._waits(lab.nc._ip) == 180 and until_of(end_) == full(lab)


@pytest.mark.parametrize("lost", ["discard", "unlock"])
def test_the_time_starts_again_when_the_release_is_lost(lab: Lab, lost: str) -> None:
    lab.dev.plan = {"confirm": [Do(NO)], lost: [Do(how="cut", s=20)]}
    end = lab.run(true(lab))
    assert change._waits(lab.nc._ip) == 180 and until_of(end) == full(lab)


def test_the_sentence_shows_the_time_that_is_left(lab: Lab) -> None:
    """5-50: the unlock was answered, then the close took 4 s. The next change is refused until the same time."""
    lab.dev.plan = {"confirm": [Do(NO)], "close": [Do("<ok/>", did=True, then=lambda: lab.clocks.move(4))]}
    end = lab.run(true(lab))
    assert change._waits(lab.nc._ip) == 176
    assert until_of(end) == lab.clocks.shown(lab.clocks.wall + dt.timedelta(seconds=176))
    again = lab.run(nc=lab.open())
    assert until_of(end) in str(again.error)


# === a stop, or an error output that breaks, just behind a commit =========================================

def broken(lab: Lab, what: BaseException, nth: int) -> None:
    """The error output breaks at the nth warning."""
    class Nth(Loud):
        seen = 0

        def write(self, text: str) -> int:
            if GONE_PATH in text:
                self.seen += 1
                if self.seen == nth:
                    raise self.what
            return int(self.real.write(text))

    lab.env.mp.setattr(sys, "stderr", Nth("", what))


@pytest.mark.parametrize("what", [OSError("no room"), KI()], ids=["error", "stop"])
def test_the_output_breaks_behind_the_commit_of_the_rollback(lab: Lab, what: BaseException) -> None:
    lab.dev.plan = {"undo": [Do(f"{RE0}{WARN}<ok/>", did=True)]}
    lab.open()
    broken(lab, what, 1)
    end = lab.run(false(lab), nc=lab.nc)
    stop = isinstance(what, KI)
    assert isinstance(end.error, KI if stop else ChangeError), repr(end.error)
    assert (end.res.state, end.res.timer, end.res.stopped) == ("rolled back", "confirmed", KEY if stop else "")
    assert lab.dev.got() == [*UNDO, "unlock"] and change._waits(lab.nc._ip) == 0
    is_(end, end.res.why, cm22() + (CM33 if stop else ""))
    assert count(end, cm22()) == int(stop)


def test_a_stop_behind_the_confirming_commit_is_kept(lab: Lab) -> None:
    lab.dev.plan = {"confirm": [Do(f"{RE0}{WARN}<ok/>", did=True)]}
    lab.open()
    broken(lab, KI(), 1)
    end = lab.run(true(lab), nc=lab.nc)
    assert isinstance(end.error, KI)
    assert (end.res.state, end.res.timer, end.res.stopped) == ("done", "confirmed", KEY)


def test_a_second_stop_while_the_line_is_ended(lab: Lab) -> None:
    """CF94. The unlock was answered; one stop comes at the close and a second one while the line is dropped."""
    lab.dev.plan = {"confirm": [Do(NO)]}
    lab.open()
    lab.env.mp.setattr(N.NetconfSession, "close", lambda self: (_ for _ in ()).throw(KI()))
    armed = [True]

    def end(real: Any, nc: Any) -> None:
        if armed.pop() if armed else False:
            raise KI
        real()

    ends(lab, end)
    assert isinstance(lab.run(true(lab), nc=lab.nc).error, KI)
    assert lab.nc._over and lab.nc._door is N._SHUT


def test_a_stop_where_no_ending_could_be_made_frees_the_device(lab: Lab) -> None:
    """The lock is never left on a session that stays open."""
    lab.dev.plan = {"load": [Do(NO)]}
    lab.env.mp.setattr(change._NetconfChange, "_broken", lambda self, e: (_ for _ in ()).throw(KI()))
    assert isinstance(lab.run().error, KI)
    assert lab.nc._over and lab.nc._door is N._SHUT


# === a stop while an ending is made =======================================================================

def once(lab: Lab, name: str) -> None:
    """A Ctrl+C at the first call of a method of the change."""
    real, armed = getattr(change._NetconfChange, name), [True]

    def f(self: Any, *a: Any, **k: Any) -> Any:
        if armed.pop() if armed else False:
            raise KI
        return real(self, *a, **k)

    lab.env.mp.setattr(change._NetconfChange, name, f)


CUT = "the program was stopped (KeyboardInterrupt) while Bogolang ended the change"
# CM51 to CM55 of 91.23, whole, up to UNTIL
BACK = f"The change on R1 failed. The rollback lines were sent. T{CUT[1:]}."
HOLDS = (f"The change on R1 is not confirmed: {CUT}. The device may hold the change. If it does, its own timer of 1 minute(s) "
         "takes the change back by itself. The change may still be active until then: commit nothing on this device until ")
MAY = (f"The change on R1 may be confirmed: {CUT}. The device may have made the commit. If it did not, its own timer of 1 "
       "minute(s) takes the change back by itself: commit nothing on this device until ")
TAKEN = (f"The change on R1 may be confirmed: the device took the confirming commit, but {CUT}. The device's own timer of 1 "
         "minute(s) may have ended first. Check the device.")
NONE = (f"The change on R1 was not made: {CUT}. Nothing was applied. If the device still holds the draft and the lock, it "
        "frees them when it ends the session.")


@pytest.mark.parametrize("name, at, state, timer, said", [
    ("K4 cut", "_drop", "in doubt", "unsure", HOLDS), ("K4 cut", "_hands_off", "in doubt", "unsure", HOLDS),
    ("K4 stop", "_drop", "in doubt", "unsure", HOLDS), ("K5", "_release", "in doubt", "unsure", HOLDS),
    ("K6", "_release", "in doubt", "unsure", HOLDS), ("K8t", "_release", "in doubt", "unsure", HOLDS),
    ("K9c", "_release", "in doubt", "unsure", HOLDS), ("K11 cut", "_drop", "in doubt", "unsure", HOLDS),
    ("K7 cut", "_drop", "in doubt", "unsure", MAY), ("K7 cut", "_hands_off", "in doubt", "unsure", MAY),
    ("K7s", "_drop", "in doubt", "unsure", MAY), ("K6n", "_release", "in doubt", "unsure", HOLDS),
    ("K7t", "_release", "in doubt", "unsure", TAKEN),
    ("K8", "_release", "rolled back", "confirmed", BACK),
    ("K2 line", "_release", NOT_MADE, "none", NONE),
    ("K2 commit", "_release", NOT_MADE, "none", NONE),
    ("K14", "_release", NOT_MADE, "none", NONE),
    ("K5", "_done", "not confirmed", "runs", "was not confirmed"), ("K8", "_done", "rolled back", "confirmed", "failed")])
def test_a_stop_while_the_ending_is_made(lab: Lab, name: str, at: str, state: str, timer: str, said: str) -> None:
    """The sentence never says less than what the device may hold, and it is written once."""
    once(lab, at)
    end, e = end_in(lab, name)
    assert isinstance(end.error, KI)
    assert (end.res.state, end.res.timer, end.res.stopped) == (state, timer, KEY), end.res.why
    assert said in end.res.why and "before anything was sent" not in end.res.why
    assert end.res._maybe is (name == "K11 cut")
    assert end.err.count("The change on R1") == 1 and end.res.why in end.err
    assert (change._waits(lab.nc._ip) > 0) is e.stays
    assert lab.nc._door is N._SHUT
    if e.stays and "until" in end.res.why:
        again = lab.run(nc=lab.open())
        assert until_of(end) in str(again.error)


def test_a_stop_in_the_release_of_the_second_look(lab: Lab) -> None:
    """K16: the earlier change may still wait on the device, and the sentence must keep saying so."""
    real, armed = change._NetconfChange._release, [True]

    def release(self: Any, *a: Any, **k: Any) -> Any:
        if self._looked and armed:
            armed.pop()
            raise KI
        return real(self, *a, **k)

    lab.env.mp.setattr(change._NetconfChange, "_release", release)
    end, _ = end_in(lab, "K16")
    assert isinstance(end.error, KI) and (end.res.state, end.res.timer, end.res.stopped) == (NOT_MADE, "none", KEY)
    assert "A commit now could keep it. Try again in 3 minutes, after " in end.res.why
    assert end.err.count(end.res.why) == 1 and lab.dev.left is not None and lab.nc._door is N._SHUT


def test_a_stop_as_the_end_of_the_timer_is_noted(lab: Lab) -> None:
    """A stop just before the refusal of the rollback part is raised: the ending is made, and the stop goes on."""
    def stop(*_: object) -> None:
        raise KI

    class Late(change._No):
        loaded = property(lambda self: False, stop)

    lab.env.mp.setattr(change, "_No", Late)
    end, _ = end_in(lab, "K8t")
    assert isinstance(end.error, KI) and (end.res.state, end.res.timer, end.res.stopped) == ("not rolled back", "runs", KEY)
    assert "NO ROLLBACK LINE WAS SENT" in end.res.why and end.err.count("The change on R1") == 1


# === the rows =============================================================================================

@pytest.mark.parametrize("do, state, why", [
    (Do(how="cut"), "failed", "not sent: the session failed"), (Do(NO), "refused", "not sent: the line before was refused"),
    (Do(how="stop"), "failed", "not sent: the program was stopped")], ids=["cut", "refused", "stop"])
def test_the_rollback_lines_that_were_never_reached(lab: Lab, do: Do, state: str, why: str) -> None:
    lab.dev.plan = {"roll": [do]}
    end = lab.run(false(lab), rollback=[B, SPARE])
    rows = [(x.text, x.state, x.why) for x in end.res.lines if x.section == "rollback" and not x.own]
    assert [x[:2] for x in rows] == [(B, state), (SPARE, "not sent")] and rows[1][2] == why
    assert end.res.rollback_not_sent == 1


@pytest.mark.parametrize("op, text", [("discard", "netconf discard-changes"), ("unlock", "netconf unlock candidate")])
def test_the_row_of_a_release_that_was_stopped(lab: Lab, op: str, text: str) -> None:
    lab.dev.plan = {"load": [Do(NO)], op: [Do(how="stop")]}
    end = lab.run()
    assert [(x.text, x.state, x.why) for x in end.res.lines][-1] == (text, "failed", KEY)


@pytest.mark.parametrize("name", ["K11 cut", "K12c"])
def test_the_result_in_doubt_in_one_line(lab: Lab, name: str) -> None:
    end, e = end_in(lab, name)
    told(end, e)
    assert "the rollback may have gone in (1 of 1 lines in its draft)" in repr(end.res)


# === the release ==========================================================================================

def test_a_release_with_no_answer_in_time_closed_the_session(lab: Lab) -> None:
    """The computer ended the line, not the device: CLOSED is said (G2b leaves it out for the device's own end)."""
    lab.small(release=0.5)
    lab.dev.plan = {"confirm": [Do(NO)], "discard": [Do(how="never")]}
    end = lab.run(true(lab))
    assert str(end.error).endswith(CLOSED)


def test_a_session_that_ends_between_the_two_requests_of_the_release(lab: Lab) -> None:
    """The unlock was never sent: an ended session frees its lock, so nothing is said to be left."""
    lab.dev.plan = {"load": [Do(NO)], "discard": [Do(how="after")]}
    real = N.NetconfSession._rpc

    def rpc(self: Any, name: str, *a: Any, **k: Any) -> Any:
        if name == "unlock":
            lab.client_sees_the_end()
        return real(self, name, *a, **k)

    lab.env.mp.setattr(N.NetconfSession, "_rpc", rpc)
    end = lab.run()
    assert end.res.state == NOT_MADE and lab.dev.got()[-1] == "discard"
    assert "did not release" not in end.err


def test_the_limit_of_the_commit_of_the_rollback(lab: Lab) -> None:
    """CX80 for the third commit: a session with a short timeout still waits for it."""
    lab.small(commit=5.0)
    lab.dev.plan = {"undo": [Do(wait=1)]}
    told(lab.run(false(lab), nc=lab.open(Duration(400, "ms"))), ENDINGS["K8"](lab.host))


# === the answer, and what a device offers =================================================================

def test_the_count_of_errors_is_the_last_word(lab: Lab) -> None:
    lab.dev.plan = {"load": [Do(f"<load-configuration-results><load-error-count>1</load-error-count>{NO}"
                                "</load-configuration-results>")]}
    end = lab.run()
    is_(end, str(end.error), cm12(f"the device refused {line()} ({W_NO})"))


def test_a_password_in_the_count_of_errors() -> None:
    root = ET.fromstring("<rpc-reply><load-error-count>s3cr3t-made-up</load-error-count></rpc-reply>")
    a = change._judge("load", root, ["s3cr3t-made-up"])
    assert not a.good and "s3cr3t" not in a.words


@pytest.mark.parametrize("without, named", [
    (("confirmed-commit", "validate"), "confirmed-commit"), (("candidate", "validate"), "candidate")])
def test_the_first_thing_that_is_missing_is_named(lab: Lab, without: tuple[str, ...], named: str) -> None:
    lab.use([c for c in J1 if not any(f":{w}:" in c for w in without)])
    assert f"does not offer {named}, which" in str(lab.run().error)


@pytest.mark.parametrize("form", ["candidate:1.0-draft", "candidate:1.05"])
def test_a_capability_that_only_begins_as_the_one_needed(lab: Lab, form: str) -> None:
    lab.use([CAP + form if ":candidate:" in c else c for c in J1])
    assert "does not offer candidate, which" in str(lab.run().error) and lab.dev.everything == []


def test_cx184_a_device_whose_check_confirms(lab: Lab) -> None:
    """On such a device a check after the confirmed commit would make the change stay. Each ending leaves the timer."""
    lab.dev.check_confirms = True
    end = lab.run(later(31)(lab))
    assert end.res.state == NOT_BACK and lab.dev.left is not None
    lab.clocks.move(60)
    lab.dev.tick()
    assert A[4:] not in lab.dev.running


# === two changes at the same moment, in two true threads ==================================================

def test_cx174_two_threads(lab: Lab) -> None:
    """Both changes have looked at the memory before either locks. The first fails and waits on its timer; the second
    gets the lock after it and must see that at its second look, and send no line."""
    first, second = lab.open(), lab.open()
    failed, both = threading.Event(), threading.Barrier(2, timeout=20)
    got: dict[str, Any] = {}

    def hold(order: str) -> Any:
        def go() -> None:
            both.wait()
            if order == "second":
                assert failed.wait(20)
        return go

    # the device answers each backup in its own thread: the first look of both changes is over by then
    lab.dev.plan = {"backup": [Do(then=hold("first")), Do(then=hold("second"))], "confirm": [Do(NO)]}
    seen = threading.Event()
    real = lab.dev.parse

    def parse(c: Any, request: bytes) -> Any:
        r = real(c, request)
        if r[0] == "backup":
            seen.set()
        return r

    lab.env.mp.setattr(lab.dev, "parse", parse)

    def one() -> None:
        got["first"] = block(first, [true(lab)], [A], [B], MIN)
        failed.set()

    def two() -> None:
        assert seen.wait(20)
        got["second"] = block(second, [true(lab)], [A2], [B], MIN)

    threads = [threading.Thread(target=f) for f in (one, two)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(40)
    assert not any(t.is_alive() for t in threads) and set(got) == {"first", "second"}
    assert got["first"][0].state == "not confirmed"
    res, error = got["second"]
    assert isinstance(error, ChangeError) and res.state == NOT_MADE
    assert "an earlier change of this program on this device" in str(error)
    assert f"load {A2}" not in lab.dev.everything and lab.dev.everything.count("commit") == 1
    assert lab.dev.left is not None  # the timer of the first still runs
    assert first._door is N._SHUT and second._door is N._SHUT


def test_the_change_sends_by_one_call_only() -> None:
    """CF8. The tests of the client hold netconf.py to one place that sends; the change must not touch the line."""
    names = [x.attr for x in ast.walk(ast.parse(Path(change.__file__).read_text(encoding="utf-8")))
             if isinstance(x, ast.Attribute)]
    assert names.count("_rpc") == 1 and not {"_channel", "sendall"} & set(names)


# === the check ============================================================================================

PROGRAM = """\
d: Device = Device(name="R1", ip=192.0.2.1, platform="junos")
with netconf(d) as other:
    change on other:
        apply:
            {a}
        rollback:
            rollback 1
        verify:
            {v}
"""


def test_the_check_names_the_session_of_the_program(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(PROGRAM.format(a=A, v='"26" in show("version")'))})
    assert [str(x.hint) for x in b.diags] == ['Read with other.get_config(path), or with ssh(d).show("...").']


def test_a_verify_line_that_is_not_a_test(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(PROGRAM.format(a=A, v='other.get_config("configuration").text'))})
    assert [x.message for x in b.diags] == ["a test of verify must be true or false, but this one is a str"]


@pytest.mark.parametrize("line, verify", [
    ("set interfaces ge-0/0/5 description {show}", 'other.get_config("configuration/system").text != ""'),
    (A, 'all(show != "" for show in ["a"])')], ids=["apply", "comprehension"])
def test_a_variable_named_show_is_no_read(tmp_path: Path, line: str, verify: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main('show: str = "spare"\n' + PROGRAM.format(a=line, v=verify))})
    assert b.ok, b.diags


@pytest.mark.parametrize("verify", [
    'all(show != "" for show in ["a"]) and "x" in show("version")',
    'all(show != "" for show in str(show("version")).split())'], ids=["beside", "what it goes through"])
def test_a_read_beside_a_comprehension_that_takes_the_name(tmp_path: Path, verify: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(PROGRAM.format(a=A, v=verify))})
    assert [x.message for x in b.diags] == ["show() does not work in a change over NETCONF"]


def test_the_check_method_of_another_object(tmp_path: Path) -> None:
    """Only Bogolang's own check(...) holds a verify line: `show` stays a plain variable in the call of another one."""
    tool = "\n\nclass Tool:\n    def check(self, text: str) -> str:\n        return text\n"
    text = 'show: str = "spare"\ntool: Tool = Tool()\n' + PROGRAM.format(
        a="set interfaces ge-0/0/5 description {tool.check(show)}", v='other.get_config("configuration/system").text != ""')
    b = make_build(tmp_path, {"main.bogo": in_main(text) + tool})
    assert b.ok, b.diags


def test_the_check_is_silent_where_the_target_may_be_another(tmp_path: Path) -> None:
    text = in_main(PROGRAM.format(a=A, v='"26" in show("version")').replace("change on other:", "change on t:").replace(
        "    change on t", "    t: Session | NetconfSession = other if d.name else ssh(d)\n    change on t"))
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok or "show() does not work" not in " ".join(x.message for x in b.diags), b.diags
