"""The result of a change as a value, step B-i (DESIGN.md 90.44 B4 to B10): `Change`, `ChangeLine`
and `ChangeError.change`, on false devices only. The endings a stop reaches raise no ChangeError: their
result is read on the change object, `_result`. Example names and documentation addresses only.
"""
from __future__ import annotations

import copy
import pickle
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import in_main, make_build, show
from test_change import APPLY, ROLLBACK, UP, Live, _build_run, _lines, _save, live  # noqa: F401
from test_junos_change_independent import EDGE, Lab, lab  # noqa: F401

from bogolang import change as change_mod
from bogolang import device, output
from bogolang.change import Change, ChangeError, ChangeLine, __bogo_change__
from bogolang.device import Device
from bogolang.net import IP
from bogolang.secret import Secret
from bogolang.units import Duration

REAL_SSH, REAL_LIVE = device.ssh, device._Live  # before any fixture replaces them
R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
REFUSAL = "% Invalid input detected at '^' marker."
CHANGE_COLUMNS = ["device", "name", "state", "done", "dry", "rolled_back", "revert_after", "timer", "stopped",
                  "apply_total", "rollback_total", "rollback_went", "rollback_refused", "rollback_not_sent",
                  "backup", "started", "lasted", "why", "refused"]
LINE_COLUMNS = ["section", "text", "state", "kind", "answer", "said", "why", "own", "prompt", "start", "lasted"]


def _do(target: Device, checks: list[tuple[Callable[..., bool], str]] | None = None, revert: Duration | None = None,
        apply: list[str] = APPLY, rollback: list[str] = ROLLBACK, box: list[Any] | None = None) -> Any:
    """What the rewritten block does; gives the change object, whatever ends the block."""
    box = [] if box is None else box
    with __bogo_change__(target, revert) as c:
        box.append(c)
        c.section("apply")
        for line in apply:
            c.line(line)
        c.section("rollback")
        for line in rollback:
            c.line(line)
        if checks is not None:
            c.section("verify")
            for test, text in checks:
                c.check(test, text)
    return box[0]


def _rows(r: Change) -> list[tuple[str, str, str, bool]]:
    return [(x.section, x.text, x.state, x.own) for x in r.lines]


def _sum(r: Change) -> int:
    rows = [x for x in r.lines if x.section == "rollback" and not x.own]
    return r.rollback_went + r.rollback_refused + r.rollback_not_sent + sum(x.state == "failed" for x in rows)


# --- the value in its endings (B5, B6, B7) ---------------------------------------------------------

def test_done_with_no_timer(live: Live) -> None:
    r = _do(R1, [UP])._result
    assert (r.state, r.done, r.dry, r.rolled_back, r.timer, r.stopped, r.why) == ("done", True, False, False, "none",
                                                                                   "", "")
    assert r.device is R1 and r.name == "R1" and r.revert_after is None
    assert _rows(r) == [("read", "show running-config", "taken", True),
                        ("apply", "interface GigabitEthernet1", "taken", False),
                        ("apply", " description new", "taken", False),
                        ("read", "show ip interface brief", "taken", False),
                        ("verify", UP[1], "true", False)]
    assert (r.apply_total, r.rollback_total, r.rollback_went, r.rollback_not_sent) == (2, 2, 0, 0)
    assert r.applied == ["interface GigabitEthernet1", "description new"] and r.refused == "" and r.warnings == []
    assert r.backup is not None and r.backup.is_file()
    assert r.started == r.lines[0].start and r.lines[1].prompt == "R1(config-if)#"
    # every row but the verify test is a row of the record, in the same order (B6)
    rec = device.record()
    assert [(e.start, e.ok) for e in rec] == [(x.start.to_python(), x.state == "taken") for x in r.lines[:-1]]
    assert str(r) == repr(r) == "Change on R1: done, 2 of 2 apply lines went in, 0 warnings"


def test_done_with_a_timer_is_confirmed(live: Live) -> None:
    r = _do(R1, [UP], revert=Duration(5, "min"))._result
    assert (r.state, r.timer, r.revert_after) == ("done", "confirmed", Duration(5, "min"))
    assert [(x.section, x.text, x.own) for x in r.lines if x.own] == [
        ("read", "show running-config", True), ("timer", "configure terminal revert timer 5", True),
        ("confirm", "configure confirm", True)]
    # the entry is judged by its prompt, so its row holds it (ruling 4 during the build of B-i)
    assert [x.prompt for x in r.lines if x.section == "timer"] == ["R1(config)#"]


def test_a_refused_apply_line_gives_its_result_through_e_change(live: Live) -> None:
    live.answer = lambda line, n: REFUSAL if (line, n) == (" description new", 1) else ""
    with pytest.raises(ChangeError) as e:
        _do(R1, [UP])
    r = e.value.change
    assert isinstance(r, Change) and (r.state, r.rolled_back, r.timer) == ("rolled back", True, "none")
    assert r.why == str(e.value) and r.refused == "description new" and r.applied == ["interface GigabitEthernet1"]
    assert (r.rollback_went, r.rollback_refused, r.rollback_not_sent) == (2, 0, 0) and _sum(r) == r.rollback_total
    bad = [x for x in r.lines if x.state == "refused"][0]
    assert (bad.kind, bad.answer, bad.why) == ("refusal", REFUSAL, "")
    assert str(r) == "Change on R1: rolled back, 1 of 2 apply lines went in, 0 warnings; rollback 2 of 2 went in"


def test_a_dry_run_has_every_line_not_sent_and_no_record(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    r = _do(R1, [UP], revert=Duration(5, "min"))._result
    assert (r.state, r.dry, r.timer, r.why) == ("dry", True, "none", "")
    assert _rows(r) == [("timer", "configure terminal revert timer 5", "not sent", True)] + \
        [("apply", x, "not sent", False) for x in APPLY] + [("confirm", "configure confirm", "not sent", True)] + \
        [("rollback", x, "not sent", False) for x in ROLLBACK]
    assert {x.why for x in r.lines} == {"not sent: dry run"} and r.rollback_not_sent == 2 and device.record() == []
    assert str(r) == "Change on R1: dry, nothing sent (2 apply lines, 2 rollback lines)"


def test_a_stop_during_the_apply_lines_is_held_by_the_change(live: Live, capsys: pytest.CaptureFixture[str]) -> None:
    live.fail = lambda call: KeyboardInterrupt() if call == ("line", " description new", 1) else None
    box: list[Any] = []
    with pytest.raises(KeyboardInterrupt):
        _do(R1, [UP], box=box)
    r = box[0]._result
    assert (r.state, r.rolled_back, r.stopped) == ("rolled back", True, "KeyboardInterrupt")
    assert r.why == capsys.readouterr().err.strip()
    cut = [x for x in r.lines if x.section == "apply" and x.text == " description new"][0]
    assert (cut.state, cut.why) == ("failed", "KeyboardInterrupt")


def test_a_session_that_cannot_open_gives_its_open_row(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(**kw: object) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr(device, "ssh", REAL_SSH)
    monkeypatch.setattr(device, "_Live", REAL_LIVE)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("user", Secret(""), None))
    monkeypatch.setitem(sys.modules, "netmiko", types.SimpleNamespace(ConnectHandler=refuse))
    device._RECORD.append(device.RecordEntry("R9", "ssh", device.clock.now_utc(), 0.0, False, "another one"))
    box: list[Any] = []
    with pytest.raises(ConnectionError) as e:
        _do(R1, [UP], box=box)
    r = box[0]._result
    assert (r.state, r.timer, r.why) == ("not made", "none", str(e.value))
    (row,) = r.lines
    mine = device.record()[-1]
    assert (row.section, row.text, row.state, row.own, row.why) == ("open", "ssh", "failed", True, mine.error)
    assert row.start.to_python() == mine.start and mine.device == "R1"


def test_a_failed_backup_read_and_a_program_error(live: Live) -> None:
    live.fail = lambda call: RuntimeError("lost") if call == ("send", "show running-config") else None
    box: list[Any] = []
    with pytest.raises(RuntimeError):
        _do(R1, [UP], box=box)
    r = box[0]._result
    assert (r.state, r.why) == ("not made", "lost") and _rows(r) == [("read", "show running-config", "not sent", True)]
    # a row `not sent` that has a record row lasts what the record measured (ruling 1)
    assert r.lines[0].lasted.value == device.record()[0].seconds > 0
    assert str(r) == "Change on R1: not made, nothing was applied"


# --- ChangeError.change (B4) -----------------------------------------------------------------------

def test_change_error_with_no_result_says_so() -> None:
    with pytest.raises(AttributeError, match=r"^This ChangeError was not raised by a change block, so it holds no "
                                             r"result\.$"):
        _ = ChangeError("words", "R1", False).change


def test_a_subclass_that_sets_change_works() -> None:
    class Mine(ChangeError):
        def __init__(self) -> None:
            super().__init__("mine", "R1", False)
            self.change = Change()

    assert Mine().change.state == "new" and str(Mine()) == "mine"


def test_a_subclass_keeps_whatever_it_sets_as_before(tmp_path: Path) -> None:
    # the review of B-i, ruling 2: what a program's own subclass sets is what it reads, as at HEAD
    class Mine(ChangeError):
        def __init__(self, value: object) -> None:
            super().__init__("mine", "R1", False)
            self.change = value  # type: ignore[assignment]  # a program's own value, of any kind

    assert Mine(None).change is None and Mine("vlan 30").change == "vlan 30"
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        e = MyError("vlan 30")
        print(e.change)
        """, top="""\
        class MyError(ChangeError):
            def __init__(self, text: str) -> None:
                super().__init__(text, "R1", False)
                self.change = text
        """)})
    assert b.ok, show(b)


# --- the review of B-i -----------------------------------------------------------------------------

@pytest.mark.parametrize("checks", [None, [UP]], ids=["no-verify", "verify"])
def test_e5_a_backup_file_that_cannot_be_written(live: Live, tmp_path: Path, checks: Any) -> None:
    (tmp_path / "backups").write_text("a file where the folder should be")
    box: list[Any] = []
    with pytest.raises(OSError) as e:
        _do(R1, checks, box=box)
    r = box[0]._result
    assert (r.state, r.timer, r.rolled_back, r.backup) == ("not made", "none", False, None)
    assert r.why == (str(e.value) or type(e.value).__name__)
    assert _rows(r) == [("read", "show running-config", "taken", True)]


def test_stopped_names_the_first_stop(live: Live, capsys: pytest.CaptureFixture[str]) -> None:
    def fail(call: tuple[Any, ...]) -> BaseException | None:
        if call == ("line", " description new", 1):
            return KeyboardInterrupt()
        return SystemExit(3) if call == ("line", " description old", 2) else None

    live.fail = fail
    box: list[Any] = []
    with pytest.raises(SystemExit):
        _do(R1, [UP], box=box)
    r = box[0]._result
    assert (r.state, r.stopped) == ("not rolled back", "KeyboardInterrupt")
    assert "THE ROLLBACK WAS STOPPED (SystemExit)" in r.why == capsys.readouterr().err.strip()


def test_copy_gives_the_object_and_pickling_is_refused(live: Live) -> None:
    r = _do(R1, [UP])._result
    line = r.lines[0]
    assert copy.copy(r) is r and copy.deepcopy(r) is r and copy.copy(line) is line and copy.deepcopy(line) is line
    with pytest.raises(TypeError, match="^A Change cannot be pickled"):
        pickle.dumps(r)
    with pytest.raises(TypeError, match="^A ChangeLine cannot be pickled"):
        pickle.dumps(line)


def test_the_work_grows_with_the_lines_not_faster(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    # the whole recount runs a fixed number of times, and each row is made into a ChangeLine once
    counts = {"sync": 0, "line": 0}
    whole, made = change_mod._Change._sync, change_mod._Sent.line

    def sync(self: Any) -> None:
        counts["sync"] += 1
        whole(self)

    def line(self: Any) -> ChangeLine:
        counts["line"] += 1
        return made(self)

    monkeypatch.setattr(change_mod._Change, "_sync", sync)
    monkeypatch.setattr(change_mod._Sent, "line", line)
    many = [f"interface GigabitEthernet1/0/{n}" for n in range(300)]
    r = _do(R1, [UP], apply=many, rollback=many)._result
    assert r.state == "done" and len(r.lines) == 303
    assert counts["sync"] <= 3 and counts["line"] == len(r.lines), counts


def test_the_programs_own_change_error_passes_with_no_result(live: Live) -> None:
    own = ChangeError("mine", "R1", False)
    box: list[Any] = []
    with pytest.raises(ChangeError) as e:
        with __bogo_change__(R1) as c:
            box.append(c)
            c.section("apply")
            raise own
    assert e.value is own and not hasattr(own, "change")
    r = box[0]._result
    assert (r.state, r.why) == ("not made", "The change on R1 was not made: the block ended with an error before "
                                            "anything was sent (ChangeError: mine).")
    assert live.log == []


# --- read-only, fresh lists, shown (B9, B10) -------------------------------------------------------

def test_read_only_and_fresh_lists(live: Live) -> None:
    r = _do(R1, [UP])._result
    for name in CHANGE_COLUMNS + ["lines", "applied", "warnings"]:
        with pytest.raises(AttributeError, match="^a Change is read-only$"):
            setattr(r, name, None)
        with pytest.raises(AttributeError, match="^a Change is read-only$"):
            delattr(r, name)
    with pytest.raises(AttributeError, match="^a ChangeLine is read-only$"):
        r.lines[0].state = "x"
    a, b = r.lines, r.lines
    assert a is not b and a == b
    a.clear()
    r.applied.append("x")
    assert len(r.lines) == 5 and r.applied == ["interface GigabitEthernet1", "description new"]


def test_table_shows_the_scalar_fields_and_the_columns_of_the_lines(live: Live) -> None:
    r = _do(R1, [UP])._result
    cols, rows = output._grid([r, Change()], None)
    assert cols == CHANGE_COLUMNS and len(rows) == 2
    assert output._grid(r.lines, None)[0] == LINE_COLUMNS and isinstance(r.lines[0], ChangeLine)
    assert str(Change()) == "Change: new, nothing sent yet"


# --- Junos (B7) ------------------------------------------------------------------------------------

def test_junos_done_and_a_refused_line(lab: Lab) -> None:
    r = _do(EDGE, apply=["set system ntp server 192.0.2.123"], rollback=["rollback 1"])._result
    assert (r.state, r.timer, r.revert_after) == ("done", "confirmed", Duration(10, "min"))
    assert [x.section for x in r.lines] == ["read", "enter", "enter", "enter", "enter", "apply", "compare", "check",
                                            "commit", "confirm", "leave"]
    assert r.applied == ["set system ntp server 192.0.2.123"]
    # the warning of Bogolang's own `configure exclusive` keeps its kind but is no warning of the change (ruling 8)
    assert r.warnings == [] and str(r).endswith("0 warnings")
    assert [x.kind for x in r.lines if x.text == "configure exclusive"] == ["warning"]
    lab.compares = 0
    lab.prefix["set system ntp server 192.0.2.126"] = "warning: statement has no effect"
    r = _do(EDGE, apply=["set system ntp server 192.0.2.126"], rollback=["rollback 1"])._result
    assert [x.text for x in r.warnings] == ["set system ntp server 192.0.2.126"] and str(r).endswith("1 warning")
    lab.compares = 0  # the fake shows no draft of somebody else at the first compare only
    lab.prefix["set system ntp server 192.0.2.124"] = "error: syntax error"
    with pytest.raises(ChangeError) as e:
        _do(EDGE, apply=["set system ntp server 192.0.2.124", "set system ntp server 192.0.2.125"],
            rollback=["rollback 1"])
    r = e.value.change
    assert (r.state, r.timer, r.applied, r.refused) == ("not made", "none", [], "set system ntp server 192.0.2.124")
    assert [(x.text, x.state) for x in r.lines if x.section == "apply"] == [
        ("set system ntp server 192.0.2.124", "refused"), ("set system ntp server 192.0.2.125", "not sent")]


# --- a program reads e.change; two changes in a parallel loop keep their own rows (B4, P1) -------

def test_a_program_reads_e_change_in_a_parallel_loop(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    for name in ("R1", "R2"):
        _save(folder, name, "show running-config", "hostname x\n")
        _save(folder, name, "show interfaces description", "Gi1 up up\n")
    p = _build_run(tmp_path, in_main("""\
        devs: list[Device] = [Device(name="R1", ip=192.0.2.1, platform="iosxe"),
                              Device(name="R2", ip=192.0.2.2, platform="iosxe")]
        for d in devs parallel 2:
            try:
                change on d:
                    apply:
                        interface Gi1
                    rollback:
                        default interface Gi1
                    verify:
                        "down" in show("interfaces description")
            except ChangeError as e:
                c: Change = e.change
                print(c.name, c.state, len(c.lines), [x.section for x in c.lines])
        """), {"BOGO_REPLAY": str(folder)})
    assert p.returncode == 0, p.stdout + p.stderr
    want = "rolled back 5 ['read', 'apply', 'read', 'verify', 'rollback']"
    assert sorted(_lines(p.stdout)) == [f"R1 {want}", f"R2 {want}"], p.stdout
