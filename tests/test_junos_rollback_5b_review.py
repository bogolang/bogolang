"""Tests added by the code review of step 5b (DESIGN.md 91.22): what no other test caught when a fault was planted,
and the table of the changes that wait under a true race.

The false device, the clocks and the words are those of `test_junos_rollback_5b_independent.py`. No socket, no device,
no real wait."""
from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from typing import Any

import pytest

from bogolang import change, device
from bogolang.device import Device, Session
from bogolang.net import IP

from test_junos_rollback_5b_independent import (  # noqa: F401  (the fixtures too)
    CMP, D, KEY, OUT, Clocks, Dev, Do, Run, clocks, dev, forget, live, reads, run, sm1a, told, waited, went_back)
from test_junos_rollback_5b_memory_independent import (
    ENDINGS, SETTLED, again, block, edge, end_in, fail_sm1a, is_made, is_refused, sm8)


# --- the address ---------------------------------------------------------------------------------

def test_the_first_look_on_an_open_session_takes_its_own_address(dev: Dev, run: Run) -> None:
    """5b-25: the session was opened on .1; the program then gives its `Device` another address."""
    moved = edge("192.0.2.1")
    session = dev.ssh(moved)
    fail_sm1a(dev, run)
    moved.ip = IP("192.0.2.9")
    is_refused(again(dev, run, session), dev)


def test_the_second_look_takes_the_address_of_the_session(dev: Dev, run: Run) -> None:
    """The same at the second place: the address changes, and a change on .1 fails, during the backup read."""
    moved = edge("192.0.2.1")

    def meanwhile() -> None:
        moved.ip = IP("192.0.2.9")
        w = change._Wait(1)
        change._remember(IP("192.0.2.1"), w)

    dev.plan = {"backup": [Do(after=meanwhile)]}
    end = run(reads(dev, answer=True), target=moved)
    assert "an earlier change of this program on this device (192.0.2.1)" in str(end.error)
    assert dev.sent == ["configure", CMP, *OUT, "configure exclusive", *OUT]


@pytest.mark.parametrize(("second", "refused"), [("fe80::1%1", True), ("fe80::1%2", False)])
def test_two_zones_are_two_devices(dev: Dev, run: Run, second: str, refused: bool) -> None:
    fail_sm1a(dev, run, edge("fe80::1%1"))
    end = again(dev, run, edge(second))
    if refused:
        is_refused(end, dev, address=(second,))
    else:
        is_made(end, dev)


def test_the_longest_of_two_waits_counts(dev: Dev) -> None:
    """Section 17: two devices behind one address can both wait. The new change waits for the later one."""
    short, long, ip = change._Wait(1), change._Wait(10), IP("192.0.2.1")
    for one, other in ((short, long), (long, short)):
        forget()
        change._remember(ip, one)
        change._remember(ip, other)
        assert change._waits(ip) == 720
        dev.clocks.move(300)
        assert change._waits(ip) == 420


def test_an_entry_that_is_over_leaves_the_table(dev: Dev) -> None:
    """Section 17: it is dropped when the next one is put in at that address."""
    ip, over, new = IP("192.0.2.1"), change._Wait(1), change._Wait(1)
    change._remember(ip, over)
    dev.clocks.move(180)
    change._remember(ip, new)
    assert change._WAITING[change._place(ip)] == [new]


def test_the_noise_of_the_clock_makes_no_second_more(dev: Dev) -> None:
    """Section 17: 180 seconds are 3 minutes whatever the fraction of the clock."""
    for n in range(200):
        dev.clocks.steady = 70 + n / 7  # the noise shows at some of these: (77.857... + 180) - 77.857... is over 180
        assert change._left(change._Wait(1).left()) == "3 minutes"


def test_a_stop_while_leaving_after_the_second_look(dev: Dev, run: Run) -> None:
    """The refusal is said once on the error output, and the stop goes on (90.44 A2.9, as every ending)."""
    dev.plan = {"backup": [Do(after=lambda: change._remember(IP("192.0.2.1"), change._Wait(1)))],
                "configure exclusive": [Do(after=lambda: dev.plan.update({OUT[0]: [Do(ans=KeyboardInterrupt())]}))]}
    end = run(reads(dev, answer=True))
    assert type(end.error) is KeyboardInterrupt
    assert end.err.count("an earlier change of this program on this device (192.0.2.1)") == 1
    assert end.err.rstrip().endswith("The program was stopped (KeyboardInterrupt) while Bogolang left configuration mode.")
    assert (end.res.state, end.res.timer, end.res.applied, end.res.stopped) == ("not made", "none", [], KEY)
    assert "CC" not in dev.sent


@pytest.mark.parametrize("pieces", [["\nadmin@ed", "ge1# "], ["\nadmin@edge1", "#", " "]])
def test_a_prompt_that_comes_in_pieces(live: Any, pieces: list[str]) -> None:
    """Section 4: the whole of the text is looked at, not its last piece."""
    took, error, _ = waited(live, *((n / 2, x) for n, x in enumerate(pieces)))
    assert error is None
    assert took < 3


# --- the answer to `commit confirmed` and the compare ----------------------------------------------

def test_a_refusal_by_another_mark_waits_for_nothing(dev: Dev, run: Run) -> None:
    """5b-26 (3): any refusal mark of platforms.MARKS, not `error:` alone."""
    dev.plan = {"CC": [Do(ans="syntax error, expecting <data>.")]}
    first = run(reads(dev))
    assert first.res.state == "not made", first.res.why
    is_made(again(dev, run), dev)


def test_a_warning_is_no_refusal(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(ans="warning: statement ignored")]}
    first = run(reads(dev))
    told(first, sm8("the answer was not clear", "warning: statement ignored"), "in doubt", "unsure")
    is_refused(again(dev, run), dev)


def test_a_commit_that_is_complete_and_holds_an_error_waits(dev: Dev, run: Run) -> None:
    """Section 17: such a commit counts as made, so its entry must stay when the change then fails."""
    dev.plan = {"CC": [Do(ans="commit complete\nerror: a message of another part")]}
    told(run(reads(dev, 31)), sm1a(), "not rolled back", "runs")
    is_refused(again(dev, run), dev)


@pytest.mark.parametrize("sign", ["+", "-", "!"])
def test_a_difference_with_spaces_in_front(dev: Dev, run: Run, sign: str) -> None:
    """5bA-2: spaces in front are left out."""
    dev.plan = {"CMP": [Do(ans=f"[edit]\n   {sign}  server 192.0.2.123;")]}
    went_back(run(reads(dev), rollback=[D]), lines=(D,))


def test_the_lines_after_a_refused_rollback_line_have_their_rows(dev: Dev, run: Run) -> None:
    """5b-31: SM12 changed its words only. The lines not reached keep their rows."""
    dev.plan = {D: [Do(ans="syntax error.")]}
    end = run(reads(dev), rollback=[D, "rollback 1"])
    assert [(x.text, x.state, x.why) for x in end.res.lines if x.section == "rollback"][1:] == [
        ("rollback 1", "not sent", "not sent: the line before was refused")]
    assert (end.res.rollback_went, end.res.rollback_refused, end.res.rollback_not_sent) == (0, 1, 1)


# --- the order of the marks, which no input reaches --------------------------------------------------

def test_the_order_at_the_sending(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """5b-26: the mark `_sending`, then the entry, then the line. 5b-5: `_committed`, then the mark is cleared."""
    seen: list[str] = []
    remember, step = change._remember, dev.step

    class Watched(change._JunosChange):
        def __setattr__(self, name: str, value: object) -> None:
            if name in ("_sending", "_committed"):
                seen.append(name if value else f"no {name}")
            super().__setattr__(name, value)

    def entry(ip: IP, w: change._Wait) -> None:
        seen.append("entry")
        remember(ip, w)

    def sent(command: str) -> str:
        if command.startswith("commit confirmed"):
            seen.append("line")
        return step(command)

    monkeypatch.setattr(change, "_JunosChange", Watched)
    monkeypatch.setattr(change, "_remember", entry)
    monkeypatch.setattr(dev, "step", sent)
    run(reads(dev, answer=True))
    at = seen.index("_sending")
    assert seen[at:] == ["_sending", "entry", "line", "entry", "_committed", "no _sending"]


def test_a_stop_between_the_two_marks_of_the_commit(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """5b-5: `_committed` is set, `_sending` is not cleared yet. The error says that the commit may be made."""
    class Stopped(change._JunosChange):
        def __setattr__(self, name: str, value: object) -> None:
            if name == "_sending" and not value and self.__dict__.get("_sending") and not hits:
                hits.append(1)
                raise KeyboardInterrupt
            super().__setattr__(name, value)

    hits: list[int] = []
    with monkeypatch.context() as m:
        m.setattr(change, "_JunosChange", Stopped)
        end = run(reads(dev))
    assert hits and "The device may have made the commit" in end.err and "Nothing was applied" not in end.err
    is_refused(again(dev, run), dev)


# --- the table under a true race ---------------------------------------------------------------------

def in_threads(n: int, work: Callable[[int], None]) -> None:
    """n threads that start together. Whatever one of them raises comes out here."""
    errors: list[BaseException] = []
    gate = threading.Barrier(n)

    def go(k: int) -> None:
        try:
            gate.wait(20)
            work(k)
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=go, args=(k,), daemon=True) for k in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not [t for t in threads if t.is_alive()], "a thread hangs"
    assert errors == []


@pytest.fixture
def often() -> Any:
    """Python changes from one thread to another as often as it can."""
    was = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(was)


def test_the_table_loses_no_entry_in_a_race(often: None) -> None:
    """Threads fill, read, expire and take out entries at one address and at others, with the real clock. What a
    thread put in and did not take out is there, at once and at the end; what is over never makes a change wait."""
    change._forget_all()
    shared, own = IP("192.0.2.1"), [IP(f"2001:db8::{k + 1:x}") for k in range(8)]
    kept: list[list[tuple[IP, change._Wait]]] = [[] for _ in range(8)]

    def work(k: int) -> None:
        for n in range(1500):
            ip = (shared, IP("::ffff:192.0.2.1"), own[k])[n % 3]
            w = change._Wait(1)
            if n % 5 == 0:
                w.lasts = 0  # over at once: dropped by whoever puts in the next one
            change._remember(ip, w)
            if w.lasts:
                assert change._waits(ip) > 0, "an entry was lost"
                with change._WAITING_LOCK:
                    assert w in change._WAITING[change._place(ip)], "an entry was lost"
            if n % 100 == 1:
                kept[k].append((ip, w))
            else:
                change._forget(ip, w)

    in_threads(8, work)
    for k, mine in enumerate(kept):
        assert len(mine) == 15
        for ip, w in mine:
            assert w in change._WAITING[change._place(ip)], "an entry was lost"
    here = [w for at in change._WAITING.values() for w in at]
    assert len(here) == sum(map(len, kept))
    change._forget_all()


def test_one_commit_at_a_time_in_a_race(dev: Dev, clocks: Clocks, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str], often: None) -> None:
    """Four changes on one device and four on another start together, and each passes the first look before any session
    is opened. The device gives its lock to one at a time. Each change that goes in fails and waits: so one
    `commit confirmed` goes out on each device, whichever thread is first."""
    for _ in range(25):
        change._forget_all()
        all_passed = threading.Barrier(8)
        locks = {"192.0.2.1": threading.Lock(), "2001:db8::1": threading.Lock()}
        commits: list[str] = []
        ends: list[tuple[Any, BaseException | None]] = []

        class Locked(Dev):
            """One session on a device that others use too. The clocks stand still."""

            def __init__(self, ip: str) -> None:
                super().__init__(clocks)
                self.ip, self.mine = ip, False
                self.plan = {"CMP": [Do(ans="")]}  # the rollback shows no difference: the change waits (SMA1)

            def step(self, command: str) -> str:
                if command == "configure exclusive":
                    assert locks[self.ip].acquire(timeout=20)
                    self.mine = True
                if command.startswith("commit confirmed"):
                    commits.append(self.ip)
                try:
                    return super().step(command)
                finally:
                    if command == OUT[0] and self.mine:
                        self.mine = False
                        locks[self.ip].release()

        def ssh(d: Device, via: Device | None = None, strict: bool = False) -> Session:
            all_passed.wait(20)
            return Session(d, Locked(str(d.ip)))  # type: ignore[arg-type]

        monkeypatch.setattr(device, "ssh", ssh)
        targets = [edge("2001:db8::1" if k % 2 else "192.0.2.1", f"edge{k}") for k in range(8)]
        in_threads(8, lambda k: ends.append(block(targets[k], lambda show: False)))
        assert sorted(commits) == ["192.0.2.1", "2001:db8::1"]
        why = [str(e) for _, e in ends]
        assert sum("could have kept the change" in x for x in why) == 2, why
        assert sum(x.endswith("No configuration line was sent.") for x in why) == 6, why


# --- the wait starts again when the failed change leaves (section 19) ---------------------------------

SAID_BEFORE = ("SM9", "SM14", "SM16")  # after a stop, these are written before the leave: a stated limit


@pytest.mark.parametrize("answered", [True, False], ids=["slow", "no answer"])
@pytest.mark.parametrize("name", ENDINGS)
def test_every_ending_waits_from_the_end_of_its_leave(dev: Dev, run: Run, name: str, answered: bool) -> None:
    """5b-33 for each ending where the entry stays, not for SM1a alone: UNTIL and the wait count from the last line."""
    e = ENDINGS[name]()
    slow = [Do(40)] if answered else [Do(120, ans=TimeoutError("no answer"))]
    e.plan |= {"rollback 0": list(slow), "OUT": list(slow)}
    first, n = end_in(e, dev, run)
    if name not in SAID_BEFORE:
        told(first, e.message, e.state, e.timer, e.stop)
    dev.clocks.move(n * 60 + 119)
    is_refused(again(dev, run), dev, n, in_="1 second")
    dev.clocks.move(1)
    is_made(again(dev, run), dev)


@pytest.mark.parametrize(("line", "plan", "answer"), [
    ("rollback 0", {"V": [Do(200)]}, False), ("OUT", {"commit": [Do(200, ans="error: no")]}, True)], ids=["SM1a", "SM11"])
def test_another_thread_is_refused_from_the_first_line_of_the_leave(
        dev: Dev, run: Run, line: str, plan: dict[str, list[Do]], answer: bool) -> None:
    """5b-33: the entry ran out while the change held the device. It is in again before the lock can go."""
    seen: list[Any] = []

    def look() -> None:
        opened = dev.opened
        in_threads(1, lambda k: seen.append(block(edge("192.0.2.1"), lambda show: True)[1]))
        seen.append(dev.opened - opened)

    dev.plan = plan | {line: [Do(after=look)]}
    run(reads(dev, answer=answer))
    assert "Try again in 3 minutes" in str(seen[0]) and str(seen[0]).endswith("Nothing was sent.") and seen[1] == 0


@pytest.mark.parametrize("stop", [False, True], ids=["slow", "stop"])
@pytest.mark.parametrize("name", ["done", "UNDONE", "SM6", "commit confirmed refused", "stop before the sending"])
def test_the_leave_puts_nothing_back(dev: Dev, run: Run, name: str, stop: bool) -> None:
    """5b-34: a change that took its entry out, or never had one, leaves nothing behind however it leaves."""
    state, plan, check, rollback = SETTLED[name]
    dev.plan = {k: [v()] for k, v in plan.items()} | {"OUT": [Do(5, ans=KeyboardInterrupt() if stop else None)]}
    first = run(check(dev), rollback=[rollback])
    assert first.res.state == state, first.res.why
    assert not any(change._WAITING.values())
    is_made(again(dev, run), dev)


def test_a_stop_between_the_mark_and_the_entry(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """5b-35: `_sending` is set, the entry is not in yet, and the line was not sent."""
    class Stopped(change._JunosChange):
        def __setattr__(self, name: str, value: object) -> None:
            super().__setattr__(name, value)
            if name == "_sending" and value:
                raise KeyboardInterrupt

    dev.plan = {"rollback 0": [Do(40)]}
    with monkeypatch.context() as m:
        m.setattr(change, "_JunosChange", Stopped)
        first = run(reads(dev))
    # no line was sent, so the false device notes no leave: it ended just now
    dev.clocks.answered = dev.clocks.steady
    told(first, sm8("the program was stopped", KEY), "in doubt", "unsure", KEY)
    assert "CC" not in dev.sent
    is_refused(again(dev, run), dev, in_="3 minutes")


def test_the_restart_takes_the_address_of_the_session(dev: Dev, run: Run) -> None:
    """5b-25 at the leave: the program gives its `Device` another address during a long verify."""
    moved = edge("192.0.2.1")

    def away(show: Any) -> bool:
        dev.clocks.move(200)
        moved.ip = IP("192.0.2.9")
        return False

    told(run(away, target=moved), sm1a(), "not rolled back", "runs")
    is_refused(again(dev, run), dev)
    is_made(again(dev, run, moved), dev)


def test_the_restart_keeps_the_other_entries(dev: Dev, run: Run) -> None:
    """Section 17: another device behind the same address may wait longer. Its entry is not dropped at the leave."""
    longer = change._Wait(10)
    dev.plan = {"V": [Do(after=lambda: change._remember(IP("192.0.2.1"), longer))]}
    run(reads(dev, 31))
    assert longer in change._WAITING[change._place(IP("192.0.2.1"))]
    assert change._waits(IP("192.0.2.1")) == 720


@pytest.mark.parametrize("name", ["SM1a", "SM11"])
def test_a_stop_in_a_slow_leave_shows_the_later_time(dev: Dev, run: Run, name: str) -> None:
    """SX88: the sentence is written after the stop, so its UNTIL counts from the stop, not from before the leave."""
    e = ENDINGS[name]()
    e.plan["OUT"] = [Do(40, ans=KeyboardInterrupt())]
    first, _ = end_in(e, dev, run)
    told(first, f"{e.message} The program was stopped ({KEY}) while Bogolang left configuration mode.", e.state, e.timer, KEY)
    dev.clocks.move(179)
    is_refused(again(dev, run), dev, in_="1 second")


# --- the two cures of the second review (section 19) -------------------------------------------------

@pytest.mark.parametrize("name", SAID_BEFORE)
def test_why_has_the_later_time_when_the_sentence_was_written_before(dev: Dev, run: Run, name: str) -> None:
    """The sentence on the error output is out already. `why` of the result is read later, and says the right time."""
    e = ENDINGS[name]()
    e.plan |= {"rollback 0": [Do(120, ans=TimeoutError("no answer"))], "OUT": [Do(120, ans=TimeoutError("no answer"))]}
    first, _ = end_in(e, dev, run)
    assert first.res.why == first.words(e.message)


def test_a_stop_after_the_entry_was_taken_out(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """5b-26 (3), 5b-34: the refusal was read and the entry is out. A stop right then does not put it back."""
    forget_it = change._forget

    def stopped(ip: IP, w: change._Wait) -> None:
        forget_it(ip, w)
        raise KeyboardInterrupt

    dev.plan = {"CC": [Do(ans="error: commit failed")]}
    with monkeypatch.context() as m:
        m.setattr(change, "_forget", stopped)
        first = run(reads(dev))
    assert (first.res.state, first.res.stopped) == ("not made", KEY) and "Nothing was applied" in first.res.why
    is_made(again(dev, run), dev)
