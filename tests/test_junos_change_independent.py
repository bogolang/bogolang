"""The change block on Junos (DESIGN.md 30.6, 35.5), written from the contract, not the code.

Nothing here connects anywhere: bogolang.device.ssh is replaced by a fake transport whose
answers the tests control. Example names and documentation addresses only.
"""
from __future__ import annotations

import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from bogolang import change as change_mod
from bogolang import device
from bogolang.change import ChangeError, __bogo_change__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

# the shared endings of DESIGN.md 91.22 section 16, with UNTIL in the place of the clock time
TIMER3 = ("The device's own timer of 10 minute(s) takes the change back by itself. The change may still be active until "
          "then: commit nothing on this device until UNTIL. Check the device.")
TIMER4 = ("If it did not, its own timer of 10 minute(s) takes the change back by itself: commit nothing on this device "
          "until UNTIL. Check the device.")
TIMER4_NOW = TIMER4.replace("Check the device.", "Check the device now.")


def until(text: str) -> str:
    """The text with each clock time after "until" written UNTIL. tests/test_junos_rollback_5b.py checks the times."""
    return re.sub(r"until (?:\d{4}-\d\d-\d\d )?\d\d:\d\d:\d\d UTC[+-]\d\d:\d\d", "until UNTIL", text)


CFG = "set version 26.2\nset system host-name edge1\nset system ntp server 192.0.2.10\n"
DIFF = "[edit system ntp]\n+    server 192.0.2.123;"
NTP_OUT = "server 192.0.2.10;\nserver 192.0.2.123;"
STAMP = "2026-11-18T08:00:00Z"  # BOGO_NOW below is 09:00 WAT
PROMPT_NOISE = "\n[edit]\n{master:0}\nbogo@edge1# "
TIMER_NOISE = "# commit confirmed will be rolled back in 10 minutes\n"
NOISE_BITS = ("[edit", "{master:0}", "bogo@edge1", "commit confirmed will be rolled back")

Answer = str | BaseException


# --- the fake device ---------------------------------------------------------------------------

class Lab:
    """Every call of every transport goes into one log. Answers: a queue per exact command first,
    then a prefix table, then the answers of a healthy device."""

    def __init__(self) -> None:
        self.log: list[tuple[str, ...]] = []
        self.opened = 0
        self.queue: dict[str, list[Answer]] = {}
        self.prefix: dict[str, Answer] = {}
        self.shows: dict[str, str] = {}
        self.noise = False
        self.compares = 0
        self.armed = False  # a commit confirmed is waiting

    def default(self, cmd: str) -> str:
        if cmd == "configure":
            return "Entering configuration mode"
        if cmd == "show | compare":
            self.compares += 1
            return "" if self.compares == 1 else DIFF
        if cmd == "exit configuration-mode":
            return "Exiting configuration mode"
        if cmd == "configure exclusive":
            return "warning: uncommitted changes will be discarded on exit\nEntering configuration mode"
        if cmd == "commit check":
            return "configuration check succeeds"
        if cmd.startswith("commit confirmed"):
            n = cmd.split()[2]
            return f"commit confirmed will be automatically rolled back in {n} minutes unless confirmed\ncommit complete"
        if cmd == "commit":
            return "commit complete"
        if cmd.startswith("run show "):
            return self.shows.get(cmd[len("run show "):], NTP_OUT)
        if cmd.startswith("rollback "):
            return "load complete"
        return ""

    def answer(self, cmd: str) -> str:
        a: Answer
        if self.queue.get(cmd):
            a = self.queue[cmd].pop(0)
        else:
            keys = [k for k in self.prefix if cmd.startswith(k)]
            a = self.prefix[max(keys, key=len)] if keys else self.default(cmd)
        if isinstance(a, BaseException):
            raise a
        if cmd.startswith("commit confirmed"):
            self.armed = True
        if self.noise:
            a = (TIMER_NOISE if self.armed else "") + a + PROMPT_NOISE
        return a

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        self.opened += 1
        return Session(d, FakeTransport(self))


class FakeTransport:
    def __init__(self, lab: Lab) -> None:
        self.lab = lab
        self.batch: list[str] = []
        self.enter = ""

    last_prompt = ""  # never a prompt (DESIGN.md 90.31)
    before: tuple[str, ...] = ()  # no text before an echo (DESIGN.md 90.32)
    wrote = ""  # the last line written (DESIGN.md 90.33 point c)
    handed = False  # the last line was handed over (DESIGN.md 90.40)

    def send(self, command: str, change: bool = False) -> str:
        self.lab.log.append(("send", command))
        if command == "show configuration":
            return CFG
        return self.lab.shows.get(command, "")

    def step(self, command: str) -> str:
        self.lab.log.append(("step", command))
        return self.lab.answer(command)

    def catch_up(self) -> None:
        """The answer a cut-short read still owed has come (DESIGN.md 91.22)."""

    def config_line(self, line: str) -> str:
        """A Cisco change sends one line at a time (DESIGN.md 90.21). The log keeps one entry for
        each stay in configuration mode, as before: ("config", lines, enter)."""
        self.wrote, self.handed = line, True  # DESIGN.md 90.40
        if line.startswith("configure terminal"):
            self.batch, self.enter = [], "" if line == "configure terminal" else line
        elif line == "end":
            self.lab.log.append(("config", "\n".join(self.batch), self.enter))
        else:
            self.batch.append(line)
        # the prompt of configuration mode after an entry: without it the entry is refused (DESIGN.md 90.26)
        return "R1(config)#" if line.startswith("configure terminal") else ""

    def close(self) -> None:
        self.lab.log.append(("close",))


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    def no_login(d: Device) -> None:
        raise AssertionError("a login was asked for")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_login)
    fake = Lab()
    monkeypatch.setattr(device, "ssh", fake.ssh)
    return fake


EDGE = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
APPLY = ["set system ntp server 192.0.2.123"]
ROLLBACK = ["rollback 1"]
Check = tuple[Callable[[Callable[[str], Any]], bool], str]
NTP_OK: Check = (lambda show: "192.0.2.123" in show("configuration system ntp"),
                 '"192.0.2.123" in show("configuration system ntp")')
FALSE: Check = (lambda show: "198.51.100.7" in show("configuration system ntp"), "false line")


def _change(target: Device | Session, checks: list[Check] | None = None, revert: Duration | None = None,
            apply: list[str] = APPLY, rollback: list[str] = ROLLBACK) -> None:
    """What the rewritten block does."""
    with __bogo_change__(target, revert) as c:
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


def _steps(lab: Lab) -> list[str]:
    return [c[1] for c in lab.log if c[0] == "step"]


def _commit(n: int = 10) -> str:
    return f'commit confirmed {n} comment "bogolang {STAMP}"'


ENTER = ["configure", "show | compare", "exit configuration-mode", "configure exclusive"]


def _success(apply: list[str] = APPLY, n: int = 10, verify: list[str] | None = None) -> list[str]:
    v = ["run show configuration system ntp"] if verify is None else verify
    return ENTER + apply + ["show | compare", "commit check", _commit(n)] + v + ["commit", "exit configuration-mode"]


LEAVE_EMPTY = ["rollback 0", "exit configuration-mode"]


# =============================================================================================
# The path that succeeds
# =============================================================================================

def test_success_exact_order(lab: Lab) -> None:
    _change(EDGE, [NTP_OK])
    assert lab.log[0] == ("send", "show configuration")
    assert [c[0] for c in lab.log[1:-1]] == ["step"] * (len(lab.log) - 2)
    assert _steps(lab) == _success()
    assert lab.log[-1] == ("close",)
    assert not any(c[0] == "config" for c in lab.log)


def test_success_two_apply_lines_in_order_as_written(lab: Lab) -> None:
    apply = ["set system ntp server 192.0.2.123", 'set interfaces ge-0/0/1 description "uplink to edge2"']
    _change(EDGE, [NTP_OK], apply=apply)
    assert _steps(lab) == _success(apply)


def test_success_without_verify_section(lab: Lab) -> None:
    _change(EDGE, None)
    assert _steps(lab) == ENTER + APPLY + ["show | compare", "commit check", _commit(), "commit",
                                           "exit configuration-mode"]


@pytest.mark.parametrize("dur, n", [(None, 10), (Duration(5, "min"), 5), (Duration(90, "s"), 2),
                                    (Duration(61, "s"), 2), (Duration(1, "min"), 1), (Duration(1, "h"), 60)])
def test_commit_confirmed_minutes(lab: Lab, dur: Duration | None, n: int) -> None:
    _change(EDGE, [NTP_OK], revert=dur)
    assert _commit(n) in _steps(lab)
    assert _steps(lab) == _success(n=n)


def test_compare_printed_to_stderr(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    _change(EDGE, [NTP_OK])
    err = capsys.readouterr().err
    assert "Junos edge1 will change:" in err
    assert "+    server 192.0.2.123;" in err
    assert err.index("Junos edge1 will change:") < err.index("+    server 192.0.2.123;")


@pytest.mark.parametrize("asked, sent", [
    ("configuration system ntp", "run show configuration system ntp"),
    ("show configuration system ntp", "run show configuration system ntp"),
    ("version | no-more", "run show version | no-more"),
    ("interfaces terse | match ge-0", "run show interfaces terse | match ge-0"),
    ("log messages | last 20", "run show log messages | last 20"),
    ("configuration | display set", "run show configuration | display set"),
    ("route | count", "run show route | count"),
])
def test_verify_show_sent_as_run_show(lab: Lab, asked: str, sent: str) -> None:
    lab.shows[asked.removeprefix("show ")] = "anything 192.0.2.123"
    _change(EDGE, [(lambda show: show(asked) is not None, "x")])
    assert sent in _steps(lab)
    assert "commit" in _steps(lab)


def test_verify_sees_text_without_noise(lab: Lab) -> None:
    lab.noise = True
    seen: list[str] = []

    def look(show: Callable[[str], Any]) -> bool:
        seen.append(str(show("configuration system ntp")))
        return True

    _change(EDGE, [(look, "look")])
    assert len(seen) == 1
    assert [s.strip() for s in seen[0].splitlines() if s.strip()] == NTP_OUT.splitlines()
    for bit in NOISE_BITS:
        assert bit not in seen[0], (bit, seen[0])


def test_noise_everywhere_does_not_change_the_outcome(lab: Lab) -> None:
    lab.noise = True
    _change(EDGE, [NTP_OK])
    assert _steps(lab) == _success()


def test_noise_on_first_compare_is_no_foreign_draft(lab: Lab) -> None:
    lab.queue["show | compare"] = ["\n[edit]\n{master:0}\nbogo@edge1# "]
    lab.compares = 1  # the next default compare is the diff
    _change(EDGE, [NTP_OK])
    assert _steps(lab) == _success()


def test_noise_on_false_verify_still_rolls_back(lab: Lab) -> None:
    lab.noise = True
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [FALSE])
    assert e.value.rolled_back is True


def test_backup_written_beside_the_program(lab: Lab, tmp_path: Path) -> None:
    _change(EDGE, [NTP_OK])
    files = list((tmp_path / "backups").glob("*"))
    assert len(files) == 1, files
    assert files[0].name.startswith("edge1_") and "20261118" in files[0].name
    assert files[0].read_text(encoding="utf-8") == CFG


def test_backup_not_written_in_replay(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "replay"))
    _change(EDGE, [NTP_OK])
    assert not (tmp_path / "backups").exists()
    assert lab.log[0] == ("send", "show configuration")


def test_success_run_record(lab: Lab) -> None:
    _change(EDGE, [NTP_OK])
    cmds = [e.command for e in device._RECORD]
    assert cmds[0] == "show configuration"
    assert cmds[1:-1] == [
        "[enter] configure",
        "[enter] show | compare",
        "[enter] exit configuration-mode",
        "[enter] configure exclusive",
        "[apply] set system ntp server 192.0.2.123",
        "[compare] show | compare",
        "[check] commit check",
        f"[commit] {_commit()}",
        "[verify] run show configuration system ntp",
        "[confirm] commit",
    ]
    assert cmds[-1].startswith("[") and cmds[-1].endswith("] exit configuration-mode")
    assert all(e.ok for e in device._RECORD)
    assert all(e.device == "edge1" for e in device._RECORD)


# =============================================================================================
# Lines that may not be sent
# =============================================================================================

@pytest.mark.parametrize("word", ["set", "delete", "activate", "deactivate", "rename", "insert", "copy", "annotate"])
def test_apply_words_accepted(lab: Lab, word: str) -> None:
    line = f"{word} system ntp server 192.0.2.123"
    _change(EDGE, [NTP_OK], apply=[line])
    assert line in _steps(lab)
    assert "commit" in _steps(lab)


def test_quoted_pipe_is_fine(lab: Lab) -> None:
    line = 'set system login message "a|b"'
    _change(EDGE, [NTP_OK], apply=[line])
    assert _steps(lab) == _success([line])


def test_rollback_section_may_hold_set_lines(lab: Lab) -> None:
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [FALSE], rollback=["delete system ntp server 192.0.2.123", "rollback 2"])
    assert e.value.rolled_back is True
    s = _steps(lab)
    assert s[-5:] == ["delete system ntp server 192.0.2.123", "rollback 2", "show | compare", "commit",
                      "exit configuration-mode"]


BAD_APPLY = [
    "run request system reboot", "request system reboot", "edit system", "up", "top", "commit", "exit",
    "rollback 1", "configure", "show configuration", "load override /var/tmp/a.conf",
    "set system host-name x | save /var/tmp/a", "status quo ante",
]


@pytest.mark.parametrize("line", BAD_APPLY)
def test_bad_apply_line_refused_before_anything_is_sent(lab: Lab, line: str) -> None:
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK], apply=["set system ntp server 192.0.2.123", line])
    assert e.value.rolled_back is False
    assert line in str(e.value)
    assert "nothing was sent" in str(e.value).lower()
    assert not [c for c in lab.log if c[0] in ("send", "step", "config")]


@pytest.mark.parametrize("line", ["rollback", "rollback x", "rollback 1 2", "run request system reboot",
                                  "edit system", "commit", "exit", "delete system ntp | save /var/tmp/a"])
def test_bad_rollback_line_refused_before_anything_is_sent(lab: Lab, line: str) -> None:
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK], rollback=[line])
    assert e.value.rolled_back is False
    assert line in str(e.value)
    assert "nothing was sent" in str(e.value).lower()
    assert not [c for c in lab.log if c[0] in ("send", "step", "config")]


def test_bad_line_refused_in_dry_run_too(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK], apply=["run request system reboot"])
    assert e.value.rolled_back is False
    assert not lab.log


def test_bad_line_refused_without_verify_section(lab: Lab) -> None:
    with pytest.raises(ChangeError):
        _change(EDGE, None, apply=["edit system"])
    assert not [c for c in lab.log if c[0] in ("send", "step")]


# =============================================================================================
# A draft somebody else left, a configuration that will not open
# =============================================================================================

def test_foreign_draft_stops_the_change(lab: Lab) -> None:
    lab.queue["show | compare"] = ["[edit interfaces]\n+   ge-0/0/5 {\n+       disable;\n+   }"]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK])
    msg = str(e.value).lower()
    assert e.value.rolled_back is False
    assert "commit" in msg and "nothing was sent" in msg
    assert _steps(lab) == ["configure", "show | compare", "exit configuration-mode"]
    assert lab.log[-1] == ("close",)


def test_foreign_draft_with_noise_still_stops(lab: Lab) -> None:
    lab.noise = True
    lab.queue["show | compare"] = ["[edit system]\n+   location building-2;"]
    with pytest.raises(ChangeError):
        _change(EDGE, [NTP_OK])
    assert _steps(lab) == ["configure", "show | compare", "exit configuration-mode"]


@pytest.mark.parametrize("cmd", ["configure", "configure exclusive"])
def test_configuration_will_not_open(lab: Lab, cmd: str) -> None:
    err = "error: configuration database locked by:\n  admin terminal pts/1 (pid 4242) on since 2026-11-18"
    lab.queue[cmd] = [err]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK])
    msg = str(e.value)
    assert e.value.rolled_back is False
    assert "error: configuration database locked by:" in msg
    assert "nothing was sent" in msg.lower()
    s = _steps(lab)
    assert APPLY[0] not in s
    assert not [x for x in s if x.startswith("commit")]
    assert lab.log[-1] == ("close",)


# =============================================================================================
# Refused before the commit: nothing applied, the draft emptied
# =============================================================================================

@pytest.mark.parametrize("refusal", [
    "                        ^\nsyntax error.",
    "                        ^\nunknown command.",
    "                        ^\nmissing argument.",
    "error: invalid value for server",
])
def test_refused_apply_line(lab: Lab, refusal: str) -> None:
    apply = ["set system ntp server 192.0.2.123", "set system ntp server 192.0.2.124", "set system ntp boot-server 192.0.2.125"]
    lab.queue[apply[1]] = [refusal]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK], apply=apply)
    msg = str(e.value)
    assert e.value.rolled_back is False
    assert apply[1] in msg and "nothing was applied" in msg.lower()
    assert _steps(lab) == ENTER + apply[:2] + LEAVE_EMPTY
    assert lab.log[-1] == ("close",)


def test_refused_apply_record(lab: Lab) -> None:
    lab.queue[APPLY[0]] = ["\nsyntax error."]
    with pytest.raises(ChangeError):
        _change(EDGE, [NTP_OK])
    assert [e.command for e in device._RECORD] == [
        "show configuration",
        "[enter] configure", "[enter] show | compare", "[enter] exit configuration-mode",
        "[enter] configure exclusive",
        f"[apply] {APPLY[0]}",
        "[leave] rollback 0", "[leave] exit configuration-mode",
    ]


@pytest.mark.parametrize("cmd, bad", [
    ("commit check", "error: configuration check-out failed"),
    ("commit check", "[edit system ntp]\n  'server 192.0.2.123'\n    warning: something odd"),
    ("commit confirmed", "error: commit failed: (statements constraint check failed)"),
    ("commit confirmed", "commit confirmed will be automatically rolled back in 10 minutes unless confirmed"),
])
def test_commit_check_or_confirmed_fails(lab: Lab, cmd: str, bad: str) -> None:
    lab.prefix[cmd] = bad
    verified: list[int] = []

    def mark(show: Callable[[str], Any]) -> bool:
        verified.append(1)
        return True

    with pytest.raises(ChangeError) as e:
        _change(EDGE, [(mark, "x")])
    assert e.value.rolled_back is False
    assert verified == []
    s = _steps(lab)
    assert s[-2:] == LEAVE_EMPTY
    assert "rollback 1" not in s and "commit" not in s
    assert not [x for x in s if x.startswith("run show")]


def test_refused_apply_without_verify_section(lab: Lab) -> None:
    lab.queue[APPLY[0]] = ["\nsyntax error."]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, None)
    assert e.value.rolled_back is False
    assert _steps(lab) == ENTER + APPLY + LEAVE_EMPTY


# =============================================================================================
# After the commit: verify false or unreadable
# =============================================================================================

def test_false_verify_rolls_back_and_stops_later_lines(lab: Lab) -> None:
    later: list[str] = []

    def second(show: Callable[[str], Any]) -> bool:
        later.append("ran")
        return True

    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK, FALSE, (second, "second")])
    assert e.value.rolled_back is True and e.value.device == "edge1"
    assert later == []
    assert _steps(lab) == (ENTER + APPLY + ["show | compare", "commit check", _commit(),
                                            "run show configuration system ntp", "run show configuration system ntp",
                                            "rollback 1", "show | compare", "commit", "exit configuration-mode"])
    assert lab.log[-1] == ("close",)


def test_false_verify_record(lab: Lab) -> None:
    with pytest.raises(ChangeError):
        _change(EDGE, [FALSE])
    cmds = [e.command for e in device._RECORD]
    assert cmds[-5:] == ["[verify] run show configuration system ntp", "[rollback] rollback 1",
                         "[compare] show | compare", "[rollback] commit", "[leave] exit configuration-mode"]


def test_raising_verify_rolls_back(lab: Lab) -> None:
    def boom(show: Callable[[str], Any]) -> bool:
        raise KeyError("no such row")

    with pytest.raises(ChangeError) as e:
        _change(EDGE, [(boom, "boom"), NTP_OK])
    assert e.value.rolled_back is True
    s = _steps(lab)
    assert s[-4:] == ["rollback 1", "show | compare", "commit", "exit configuration-mode"]
    assert "run show configuration system ntp" not in s


@pytest.mark.parametrize("asked", ["version | save /var/tmp/x", "version | display xml | save x",
                                   "configuration\nrequest system reboot"])
def test_verify_refused_by_read_only_rule_rolls_back(lab: Lab, asked: str) -> None:
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [(lambda show: show(asked) is not None, "x")])
    assert e.value.rolled_back is True
    s = _steps(lab)
    assert not [x for x in s if "save" in x or "reboot" in x]
    assert s[-4:] == ["rollback 1", "show | compare", "commit", "exit configuration-mode"]


@pytest.mark.parametrize("where, bad", [
    ("rollback 1", "\nsyntax error."),
    ("rollback 1", "error: rollback failed"),
    ("rollback 1", ConnectionError("session closed by the device")),
    ("commit", "error: commit failed: (missing statements)"),
    ("commit", ConnectionError("session closed by the device")),
])
def test_rollback_fails(lab: Lab, where: str, bad: Answer) -> None:
    lab.queue[where] = [bad]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [FALSE])
    msg = str(e.value)
    assert e.value.rolled_back is False
    if where == "rollback 1" and isinstance(bad, str):  # a refused line: DESIGN.md 90.42 point 10
        assert ("THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line `rollback 1`): Bogolang emptied "
                "the draft and committed nothing.") in msg
    elif where == "commit" and isinstance(bad, BaseException):  # DESIGN.md 90.44 A1.4: it may have been made
        assert until(msg) == ("The change on edge1 failed: the verify line `false line` is false. THE ROLLBACK MAY NOT "
                              "HAVE GONE IN (the session failed while its `commit` was sent (session closed by the "
                              f"device)). The device may have made that commit. {TIMER4_NOW}")
    else:  # the two other endings keep their words (90.42 point 10, R5)
        assert "THE ROLLBACK COULD NOT BE SENT" in msg
    assert "10 minute" in msg
    assert _steps(lab)[-1] == "exit configuration-mode"
    assert lab.log[-1] == ("close",)


def test_rollback_fails_names_the_minutes_of_revert_after(lab: Lab) -> None:
    lab.queue["rollback 1"] = ["\nsyntax error."]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [FALSE], revert=Duration(3, "min"))
    assert until(str(e.value)).endswith("THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line "
                                        "`rollback 1`): Bogolang emptied the draft and committed nothing. "  # 90.42
                                        + TIMER3.replace("10 minute", "3 minute"))


def test_refused_rollback_line_stops_the_rest(lab: Lab) -> None:
    lab.queue["delete system ntp server 192.0.2.123"] = ["\nsyntax error."]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [FALSE], rollback=["delete system ntp server 192.0.2.123", "rollback 1"])
    assert e.value.rolled_back is False
    # DESIGN.md 90.42 point 10: the same steps, and the new sentence with the D of 10 minutes
    assert until(str(e.value)).endswith("THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line `delete "
                                        "system ntp server 192.0.2.123`): Bogolang emptied the draft and committed "
                                        f"nothing. {TIMER3}")
    s = _steps(lab)
    assert "rollback 1" not in s and "commit" not in s


# =============================================================================================
# The confirming commit and the 30 second guard
# =============================================================================================

def test_confirming_commit_fails(lab: Lab) -> None:
    lab.queue["commit"] = ["error: commit failed: (missing mandatory statements)"]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK])
    msg = str(e.value)
    assert e.value.rolled_back is False
    assert "could not be confirmed" in msg.lower()
    assert "10 minute" in msg
    assert _steps(lab)[-1] == "exit configuration-mode"
    assert "rollback 1" not in _steps(lab)


def _fake_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [5000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])  # the module bogolang.change reads
    assert change_mod.time is time  # type: ignore[attr-defined]
    return now


def _slow(now: list[float], seconds: float) -> Check:
    def look(show: Callable[[str], Any]) -> bool:
        now[0] += seconds
        return "192.0.2.123" in show("configuration system ntp")
    return (look, "slow")


def test_guard_29_seconds_left_over_is_fine(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    now = _fake_clock(monkeypatch)
    _change(EDGE, [_slow(now, 29)], revert=Duration(1, "min"))
    assert _steps(lab) == _success(n=1)


def test_guard_31_seconds_is_too_late(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    now = _fake_clock(monkeypatch)
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [_slow(now, 31)], revert=Duration(1, "min"))
    msg = str(e.value).lower()
    assert e.value.rolled_back is False
    assert "was not confirmed: by the clock of this computer, the device's own timer of 1 minute(s) is over or near its end" in msg
    s = _steps(lab)
    after = s[s.index(_commit(1)) + 1:]
    assert "commit" not in after
    assert s[-1] == "exit configuration-mode"
    assert lab.log[-1] == ("close",)


def test_guard_counts_all_verify_lines(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    now = _fake_clock(monkeypatch)
    with pytest.raises(ChangeError):
        _change(EDGE, [_slow(now, 20), _slow(now, 20)], revert=Duration(1, "min"))
    s = _steps(lab)
    assert "commit" not in s[s.index(_commit(1)) + 1:]


def test_guard_with_default_ten_minutes(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    now = _fake_clock(monkeypatch)
    _change(EDGE, [_slow(now, 560)])
    assert _steps(lab) == _success()
    lab.log.clear()
    lab.compares = 0
    with pytest.raises(ChangeError):
        _change(EDGE, [_slow(now, 580)])


# =============================================================================================
# Ctrl+C
# =============================================================================================

def test_ctrl_c_in_verify_rolls_back_and_goes_on(lab: Lab) -> None:
    def stop(show: Callable[[str], Any]) -> bool:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [(stop, "stop")])
    s = _steps(lab)
    assert s[-4:] == ["rollback 1", "show | compare", "commit", "exit configuration-mode"]
    assert lab.log[-1] == ("close",)


def test_ctrl_c_while_apply_line_goes_out(lab: Lab) -> None:
    apply = ["set system ntp server 192.0.2.123", "set system ntp server 192.0.2.124"]
    lab.queue[apply[0]] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [NTP_OK], apply=apply)
    s = _steps(lab)
    assert s == ENTER + apply[:1] + LEAVE_EMPTY
    assert lab.log[-1] == ("close",)


def test_ctrl_c_while_apply_line_goes_out_without_verify(lab: Lab) -> None:
    lab.queue[APPLY[0]] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, None)
    assert _steps(lab) == ENTER + APPLY + LEAVE_EMPTY


# =============================================================================================
# Sessions, dry run, other platforms
# =============================================================================================

def test_session_target_is_not_closed(lab: Lab) -> None:
    s = device.ssh(EDGE)
    _change(s, [NTP_OK])
    lab.compares = 0
    with pytest.raises(ChangeError):
        _change(s, [FALSE])
    lab.queue[APPLY[0]] = ["\nsyntax error."]
    with pytest.raises(ChangeError):
        _change(s, [NTP_OK])
    assert ("close",) not in lab.log and lab.opened == 1


def _foreign(lab: Lab) -> None:
    lab.queue["show | compare"] = ["[edit]\n+  system { location x; }"]


def _refused(lab: Lab) -> None:
    lab.queue[APPLY[0]] = ["\nsyntax error."]


def _no_rollback(lab: Lab) -> None:
    lab.queue["rollback 1"] = [ConnectionError("lost")]


@pytest.mark.parametrize("setup, checks", [
    (lambda lab: None, [NTP_OK]),
    (lambda lab: None, [FALSE]),
    (_foreign, [NTP_OK]),
    (_refused, [NTP_OK]),
    (_no_rollback, [FALSE]),
])
def test_device_target_always_closes_its_session(lab: Lab, setup: Callable[[Lab], None], checks: list[Check]) -> None:
    setup(lab)
    try:
        _change(EDGE, checks)
    except ChangeError:
        pass
    assert lab.opened == 1 and lab.log.count(("close",)) == 1 and lab.log[-1] == ("close",)


def test_dry_run(lab: Lab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    _change(EDGE, [FALSE], apply=APPLY + ["delete system ntp server 192.0.2.10"])
    out = capsys.readouterr().out
    assert "DRY RUN: change on edge1. Nothing is sent." in out
    assert "set system ntp server 192.0.2.123" in out and "delete system ntp server 192.0.2.10" in out
    assert "rollback 1" in out
    assert not [c for c in lab.log if c[0] in ("send", "step", "config")]
    assert device._RECORD == []


# =============================================================================================
# Piece 2c-1 (DESIGN.md 90.44 part A)
# =============================================================================================

FALSE_WHY = "The change on edge1 failed: the verify line `false line` is false."
TIMER10 = f" {TIMER3}"


def test_2c1_a1_3_the_session_failed_at_the_confirming_commit(lab: Lab) -> None:
    lab.queue["commit"] = [ConnectionError("session closed by the device")]
    with pytest.raises(ChangeError) as e:
        _change(EDGE, [NTP_OK])
    assert until(str(e.value)) == ("The change on edge1 may be confirmed: the session failed while the confirming "
                                   "`commit` was sent (session closed by the device). The device may have made the "
                                   f"commit. {TIMER4}")
    assert e.value.rolled_back is False
    assert _steps(lab)[-1] == "exit configuration-mode" and "rollback 1" not in _steps(lab)


def test_2c1_a2_6_a_stop_at_the_confirming_commit(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.queue["commit"] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [NTP_OK])
    assert ("The change on edge1 was sent, but the program was stopped at the confirming `commit` (KeyboardInterrupt). "
            f"The device may have made the commit. {TIMER4}") in until(capsys.readouterr().err)
    assert _steps(lab)[-3:] == ["commit", *LEAVE_EMPTY]  # the `finally` of today
    assert ("[confirm] commit", False, "KeyboardInterrupt") in [(r.command, r.ok, r.error) for r in device._RECORD]


def test_2c1_a2_7_a_stop_at_a_rollback_line(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.queue["rollback 1"] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [FALSE])
    assert (f"{FALSE_WHY} THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit: Bogolang empties the draft "
            f"and commits nothing.{TIMER10}") in until(capsys.readouterr().err)
    assert _steps(lab)[-3:] == ["rollback 1", *LEAVE_EMPTY]
    assert ("[rollback] rollback 1", False, "KeyboardInterrupt") in [(r.command, r.ok, r.error) for r in device._RECORD]


def test_2c1_a2_8_a_stop_at_the_rollbacks_commit(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.queue["commit"] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [FALSE])
    assert (f"{FALSE_WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the program was stopped while its `commit` was sent, "
            f"KeyboardInterrupt). The device may have made that commit. {TIMER4_NOW}") in until(capsys.readouterr().err)
    assert _steps(lab)[-3:] == ["commit", *LEAVE_EMPTY]


def _j2(lab: Lab) -> str:
    lab.queue[APPLY[0]] = ["\nsyntax error."]
    return f"The change on edge1 was not made: the device refused the line `{APPLY[0]}`. Nothing was applied: the draft was emptied."


def _j3(lab: Lab) -> str:
    lab.prefix["commit confirmed"] = ConnectionError("lost")
    return ("The change on edge1 is not confirmed: the session failed while the commit was sent (lost). The device may "
            "have made the commit. If it did, its own timer of 10 minute(s) takes the change back by itself. The change "
            "may still be active until then: commit nothing on this device until UNTIL. Check the device.")


def _j5(lab: Lab) -> str:
    return f"{FALSE_WHY} The rollback lines were sent."


def _j6(lab: Lab) -> str:
    lab.queue["rollback 1"] = ["\nsyntax error."]
    return (f"{FALSE_WHY} THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line `rollback 1`): Bogolang "
            f"emptied the draft and committed nothing.{TIMER10}")


def _j7a(lab: Lab) -> str:
    lab.queue["rollback 1"] = [ConnectionError("lost")]
    return f"{FALSE_WHY} THE ROLLBACK COULD NOT BE SENT (lost).{TIMER10}"


def _j7b(lab: Lab) -> str:
    lab.queue["commit"] = [ConnectionError("lost")]
    return (f"{FALSE_WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the session failed while its `commit` was sent (lost)). The "
            f"device may have made that commit. {TIMER4_NOW}")


LEFT = " The program was stopped (KeyboardInterrupt) while Bogolang left configuration mode."


@pytest.mark.parametrize("at", ["rollback 0", "exit configuration-mode"])
@pytest.mark.parametrize("ending, checks", [(_j2, [NTP_OK]), (_j3, [NTP_OK]), (_j5, [FALSE]), (_j6, [FALSE]),
                                            (_j7a, [FALSE]), (_j7b, [FALSE])], ids=["J2", "J3", "J5", "J6", "J7a", "J7b"])
def test_2c1_a2_9_a_stop_in_a_leave_step_says_the_ending(lab: Lab, capsys: pytest.CaptureFixture[str], at: str,
                                                        ending: Callable[[Lab], str], checks: list[Check]) -> None:
    if ending is _j5 and at == "rollback 0":
        pytest.skip("J5 leaves without emptying the draft")
    sentence = ending(lab)
    if ending is _j2 and at == "rollback 0":  # stopped: not known to be emptied (DESIGN.md 91.22, 22, F3)
        sentence = sentence.replace(": the draft was emptied.", ". If the device still holds the draft and the lock, it frees "
                                    "them when it ends the session.")
    stop = KeyboardInterrupt()
    lab.queue[at] = ["Exiting configuration mode", stop] if at == "exit configuration-mode" else [stop]
    with pytest.raises(KeyboardInterrupt) as e:
        _change(EDGE, checks)
    assert e.value is stop
    err = until(capsys.readouterr().err)
    assert f"{sentence}{LEFT}" in err
    assert err.count("The change on edge1") == 1 and err.count(LEFT.strip()) == 1


@pytest.mark.parametrize("at", ["rollback 0", "exit configuration-mode"])
def test_2c1_a2_9_a_stop_while_leaving_after_the_verify_took_too_long(lab: Lab, monkeypatch: pytest.MonkeyPatch,
                                                                      capsys: pytest.CaptureFixture[str], at: str) -> None:
    now = _fake_clock(monkeypatch)
    stop = KeyboardInterrupt()
    lab.queue[at] = ["Exiting configuration mode", stop] if at == "exit configuration-mode" else [stop]
    with pytest.raises(KeyboardInterrupt) as e:
        _change(EDGE, [_slow(now, 31)], revert=Duration(1, "min"))
    assert e.value is stop
    err = until(capsys.readouterr().err)
    assert ("The change on edge1 was not confirmed: by the clock of this computer, the device's own timer of 1 "
            "minute(s) is over or near its end. The device takes the change back by itself. The change may still be "
            f"active until then: commit nothing on this device until UNTIL. Check the device.{LEFT}") in err
    assert err.count(LEFT.strip()) == 1


def test_2c1_a2_9_after_j1_a_stop_while_leaving_prints_nothing(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    stop = KeyboardInterrupt()
    lab.queue["exit configuration-mode"] = ["Exiting configuration mode", stop]
    with pytest.raises(KeyboardInterrupt) as e:
        _change(EDGE, [NTP_OK])
    assert e.value is stop
    assert "The change on" not in capsys.readouterr().err


def test_2c1_a3_a_junos_step_cut_by_a_stop_has_its_row(lab: Lab) -> None:
    lab.queue[APPLY[0]] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [NTP_OK])
    assert (f"[apply] {APPLY[0]}", False, "KeyboardInterrupt") in [(r.command, r.ok, r.error) for r in device._RECORD]


def test_2c1_a4_a_junos_stop_leaves_the_row_before_good(lab: Lab) -> None:
    apply = ["set system ntp server 192.0.2.123", "set system ntp server 192.0.2.124"]
    lab.queue[apply[1]] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [NTP_OK], apply=apply)
    got = {r.command: (r.ok, r.error) for r in device._RECORD}
    assert got[f"[apply] {apply[0]}"] == (True, "")
    assert got[f"[apply] {apply[1]}"] == (False, "KeyboardInterrupt")


def test_2c1_a4_a_junos_stop_between_two_steps_leaves_the_good_row(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """DESIGN.md 90.44 A9 point 2: a stop that comes after a step has answered, before the next one
    starts, has no row of its own; the good row before it stays good."""
    calls: list[int] = []
    real = change_mod._JunosChange._refused

    def refused(self: Any) -> bool:
        calls.append(1)
        if len(calls) == 1:  # the check right after the first apply line: between two steps
            raise KeyboardInterrupt
        return real(self)

    monkeypatch.setattr(change_mod._JunosChange, "_refused", refused)
    with pytest.raises(KeyboardInterrupt):
        _change(EDGE, [NTP_OK])
    got = {r.command: (r.ok, r.error) for r in device._RECORD}
    assert got[f"[apply] {APPLY[0]}"] == (True, "")
    assert _steps(lab)[-2:] == LEAVE_EMPTY


def test_2c1_a4_a_junos_mend_goes_on_its_own_row(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    line = f"[apply] {APPLY[0]}"

    class Racing(list):  # type: ignore[type-arg]
        def append(self, entry: Any) -> None:
            super().append(entry)
            if entry.command == line:  # another device's row, as in a `parallel` loop
                super().append(device.RecordEntry("edge2", "show version", entry.start, 0.0, True, ""))

    monkeypatch.setattr(device, "_RECORD", Racing())
    lab.queue[APPLY[0]] = ["\nsyntax error."]
    with pytest.raises(ChangeError):
        _change(EDGE, [NTP_OK])
    got = {(r.device, r.command): (r.ok, r.error) for r in device._RECORD}
    assert got[("edge2", "show version")] == (True, "")
    assert got[("edge1", line)] == (False, f"the device refused the line `{APPLY[0]}` (syntax error.)")


def test_ios_change_never_calls_step(lab: Lab) -> None:
    r1 = Device(name="edge2", ip=IP("198.51.100.1"), platform="iosxe")
    lab.shows["show ip interface brief"] = "Gi1 198.51.100.1 YES up up"
    _change(r1, [(lambda show: "up" in show("ip interface brief"), "up")],
            apply=["interface GigabitEthernet1", " description new"], rollback=["default interface GigabitEthernet1"])
    assert not [c for c in lab.log if c[0] == "step"]
    assert ("config", "interface GigabitEthernet1\n description new", "") in lab.log
    assert lab.log[0] == ("send", "show running-config")
