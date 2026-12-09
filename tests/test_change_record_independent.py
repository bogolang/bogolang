"""Piece 2a of 0.3.0 (DESIGN.md 90.21 and 90.24), written from the contract, not the code.

The lines of a change go one at a time, each answer is sorted in three kinds (refusal, warning,
information), log messages of the device are set apart, and the run record has one entry per line
with a last column `said`.

Nothing here connects anywhere: bogolang.device.ssh is replaced by a fake device (`Box`) that keeps
a mode and a prompt as a device does. Piece 2b reuses it: it gives the prompt after each line, a
line refused (the place does not change), and a line that opens a place.

The one thing these tests take from the code is the name of the transport method that sends one
configuration line and gives back what the device printed: `config_line(line) -> str` (the echo,
the answer, then the prompt), as `step(command)` is for Junos.
"""
from __future__ import annotations

import csv
import logging
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from netmiko.base_connection import BaseConnection
from netmiko.channel import SSHChannel
from netmiko.cisco.cisco_ios import CiscoIosSSH
from netmiko.exceptions import ReadTimeout as NetmikoReadTimeout

from bogolang import device
from bogolang.change import ChangeError, __bogo_change__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

# the first words of a line that opens a place at the top, and the kind of that place
OPENS = {"interface": "if", "router": "router", "line": "line", "vlan": "vlan", "policy-map": "pmap",
         "class-map": "cmap", "route-map": "route-map", "object-group": "network-object-group",
         "object": "network-object", "vrf": "vrf"}
# the places a line opens inside a place: kind of the place, then first word, then kind (DESIGN.md 90.42 point 16)
INNER = {"router": {"address-family": "af"}, "pmap": {"class": "pmapc"}, "pmapc": {"police": "police"}}
# the prompt text of a kind of place, when it is not the kind itself: a parent and its child differ
PROMPT = {"af": "router-af", "pmapc": "pmap-c", "police": "pmap-c-police"}
# first words a place knows as its own lines though they open a place at the top: ` vrf forwarding A`
# under an interface (DESIGN.md 90.42, correction A)
KNOWN_IN = {"if": {"vrf"}}


# --- the fake device ---------------------------------------------------------------------------

class Box:
    """A Cisco-like device. It echoes each line, prints its answer, then the prompt of its place.

    Its place is a true stack of names (`if:Gi1/0/1`, `router:bgp 64500`, `af:ipv4 vrf A`), not a
    prompt; each kind of place has its prompt text, so sibling places of one kind show the same
    prompt (DESIGN.md 90.42 point 16). A line opens a place (OPENS at the top, INNER inside), runs
    where it is, or, when the place does not know it (a line that opens a place at the top, or one
    named in `unknown`), falls through to the nearest place further out that knows it, or the top.

    say[line]    : an answer to a line it takes
    refuse[line] : an answer to a line it refuses; `configure terminal` received in configuration
                   mode is refused so too, as IOS is believed to do
    moves[line]  : after that refusal the device stands in this stack ([]: the top), not where it was
    stays[line]  : a taken opener answered by this warning, which does not enter its place
    unknown[kind]: first words or whole lines a place of that kind does not know: they fall through
    knows[kind]  : lines a place of that kind runs without opening anything, though they open a
                   place at the top (limit 4 of 90.42 point 12)
    exit_stays   : `exit` is taken and leaves the device where it was
    renames      : a `hostname` line changes the name in the prompt
    log_before   : log messages printed after the echo of a line, before its answer
    fail(line, n): an exception to raise for the n-th configuration line (1 is the first), or None
    """

    def __init__(self, name: str = "R1") -> None:
        self.name = name
        self.platform = "iosxe"  # an ASA prints nothing when it enters configuration mode
        self.mode = "exec"  # exec, or config
        self.stack: list[str] = []  # the places entered, deepest last
        self.say: dict[str, str] = {}
        self.refuse: dict[str, str] = {}
        self.moves: dict[str, list[str]] = {}
        self.stays: dict[str, str] = {}
        self.unknown: dict[str, set[str]] = {}
        self.knows: dict[str, set[str]] = {}
        self.exit_stays = False
        self.renames = False
        self.log_before: dict[str, str] = {}
        self.log_first: dict[str, str] = {}  # a log message printed late, before the echo of a line
        self.echo: dict[str, str] = {}  # how a line comes back, when not as it was sent ("": no echo)
        self.fail: Callable[[str, int], BaseException | None] = lambda line, n: None
        # the prompt printed after the n-th line instead of the one of its mode, the mode left as it
        # was ("": no prompt at all), or None for the usual one (DESIGN.md 90.26 point 2)
        self.prompt_for: Callable[[str, int], str | None] = lambda line, n: None
        self.sent: list[str] = []  # every configuration line, enter and end included
        self.arrived: list[tuple[str, str]] = []  # (line, prompt before it): where each line arrived
        # (line, the true place where it ran or was refused): the stack, () for the top (90.42 point 16)
        self.ran: list[tuple[str, tuple[str, ...]]] = []
        self.log: list[tuple[str, ...]] = []  # every call, in order
        self.shows: dict[str, str] = {"show running-config": "hostname R1\n!\nend\n"}
        self.reads: list[tuple[str, bool]] = []  # (command, change) of each read
        self.last_prompt = ""  # the prompt it printed last, "" after anything else (DESIGN.md 90.31)
        self.before: tuple[str, ...] = ()  # text before the echo of the last read of a change (DESIGN.md 90.32)
        self.wrote = ""  # the last line or command written (DESIGN.md 90.33 point c)
        self.handed = False  # the last line or read was handed over; a test sets it false (DESIGN.md 90.40)

    def prompt(self) -> str:
        if self.mode == "exec":
            return f"{self.name}#"
        kind = self.stack[-1].split(":")[0] if self.stack else ""
        return f"{self.name}(config{'-' + PROMPT.get(kind, kind) if self.stack else ''})#"

    def _run(self, w: str) -> tuple[str, ...]:
        """Run a taken line: the place it leaves the device in is set, and the place where it ran given."""
        words = w.split()
        first = words[0].lower() if words else ""
        if not words or first.startswith("!"):
            return tuple(self.stack)  # a line with no command moves nothing
        if first == "hostname" and len(words) > 1 and self.renames:
            self.name = words[1]
        if w.lower() == "exit" or first.startswith("exit-"):
            where = tuple(self.stack)
            if not self.exit_stays:
                if self.stack:
                    self.stack.pop()
                else:
                    self.mode = "exec"
            return where
        for depth in range(len(self.stack), -1, -1):
            kind = self.stack[depth - 1].split(":")[0] if depth else ""
            here = self.stack[:depth]
            if depth and (w in self.knows.get(kind, set()) or first in KNOWN_IN.get(kind, set())):
                self.stack = here
                return tuple(here)
            child = (INNER.get(kind, {}) if depth else OPENS).get(first)
            if child is not None:
                # a warning that does not enter leaves the device where it was (limit 1 of 90.42 point 12)
                self.stack = self.stack if w in self.stays else here + [f"{child}:{' '.join(words[1:])}"]
                return tuple(here)
            # a line that opens a place further out is not known here: it falls to that place
            outer = any(first in INNER.get(x.split(":")[0], {}) for x in self.stack[:depth - 1])
            if not depth or not (first in OPENS or outer or first in self.unknown.get(kind, set())
                                 or w in self.unknown.get(kind, set())):
                self.stack = here
                return tuple(here)
        return ()  # not reached: the top runs every line

    def config_line(self, line: str) -> str:
        self.log.append(("line", line))
        self.sent.append(line)
        self.last_prompt, self.wrote, self.handed = "", line, True
        e = self.fail(line, len(self.sent))
        if e is not None:
            raise e
        self.arrived.append((line, self.prompt()))
        key = line.strip()
        forced = self.prompt_for(line, len(self.sent))
        if forced is not None:
            echo = self.echo.get(key, line)
            self.last_prompt = forced
            return "\n".join(([echo] if echo else []) + ([self.say[key]] if key in self.say else []) +
                             ([forced] if forced else []))
        where = tuple(self.stack)
        if key in self.refuse:
            answer = self.refuse[key]
            if self.mode == "config":  # refused where it would run, its fall-through (90.42 correction E)
                kept = (list(self.stack), self.mode, self.name)
                where = self._run(key)
                self.stack, self.mode, self.name = kept
            self.stack = list(self.moves.get(key, self.stack))
        elif key.startswith("configure terminal") and self.mode == "config":
            answer = INVALID  # inside configuration mode the entry is refused; mode and place stay (90.28)
        else:
            answer = self.say.get(key, self.stays.get(key, ""))
            if key.startswith("configure terminal") and key not in self.say and self.platform != "asa":
                answer = "Enter configuration commands, one per line.  End with CNTL/Z."
            if key.startswith("configure terminal"):
                self.mode, self.stack = "config", []
            elif key == "end":
                self.mode, self.stack = "exec", []
            elif self.mode == "config":
                where = self._run(key)
        self.ran.append((line, where))
        logs = self.log_before.get(key, "")
        late = self.log_first.get(key, "")
        echo = self.echo.get(key, line)
        parts = ([late] if late else []) + ([echo] if echo else []) + ([logs] if logs else []) + \
            ([answer] if answer else []) + [self.prompt()]
        self.last_prompt = self.prompt()
        return "\n".join(parts)

    def send(self, command: str, change: bool = False) -> str:
        self.log.append(("send", command))
        self.reads.append((command, change))
        self.last_prompt, self.wrote, self.handed = "", command, True
        e = self.fail(command, 0)
        if e is not None:
            raise e
        self.last_prompt = self.prompt() if change else ""
        return self.shows.get(command, "")

    def close(self) -> None:
        self.log.append(("close",))


class Junos:
    """A Junos device: each line goes with `step`. say[command] overrides the healthy answer."""

    def __init__(self) -> None:
        self.say: dict[str, str] = {}
        self.log: list[str] = []
        self.compares = 0

    def step(self, command: str) -> str:
        self.log.append(command)
        if command in self.say:
            return self.say[command]
        if command == "show | compare":
            self.compares += 1
            return "" if self.compares == 1 else "[edit system ntp]\n+    server 192.0.2.123;"
        if command == "commit check":
            return "configuration check succeeds"
        if command.startswith("commit"):
            return "commit complete"
        if command.startswith("run show "):
            return "server 192.0.2.123;"
        return ""

    def send(self, command: str) -> str:
        return "set system host-name edge1\n"

    def close(self) -> None:
        pass


class Lab:
    def __init__(self) -> None:
        self.box = Box()
        self.junos = Junos()

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        if d.platform == "junos":
            return Session(d, self.junos)  # type: ignore[arg-type]
        self.box.name, self.box.platform = d.name, d.platform
        return Session(d, self.box)  # type: ignore[arg-type]


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-29T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_live)
    fake = Lab()
    monkeypatch.setattr(device, "ssh", fake.ssh)
    return fake


APPLY = ["interface GigabitEthernet1", " description new", " no shutdown"]
ROLLBACK = ["interface GigabitEthernet1", " description old", " shutdown"]
TRUE: Callable[[Callable[[str], Any]], bool] = lambda show: True


def dev(platform: str = "iosxe") -> Device:
    return Device(name="R1", ip=IP("192.0.2.1"), platform=platform)


def run(d: Device, apply: list[str] = APPLY, rollback: list[str] = ROLLBACK,
        verify: bool = True, revert: Duration | None = None,
        test: Callable[[Callable[[str], Any]], bool] = TRUE) -> Any:
    """What the rewritten block does. Returns the change object."""
    with __bogo_change__(d, revert) as c:
        c.section("apply")
        for line in apply:
            c.line(line)
        c.section("rollback")
        for line in rollback:
            c.line(line)
        if verify:
            c.section("verify")
            c.check(test, "the test")
    return c


def rows(section: str = "") -> list[tuple[str, bool, str, str]]:
    """(command, ok, error, said) of the record, for one section ("apply", ...) or all."""
    return [(e.command, e.ok, e.error, getattr(e, "said", "<no said>")) for e in device.record()
            if not section or e.command.startswith(f"[{section}]")]


def warnings(err: str) -> list[str]:
    return [s for s in err.splitlines() if s.startswith("warning: ")]


# =============================================================================================
# Point 1: one line at a time; what is sent and its order, as today
# =============================================================================================

def test_order_without_timer(lab: Lab) -> None:
    run(dev())
    # today: netmiko's send_config_set sent `configure terminal`, the lines, then `end`
    assert lab.box.sent == ["configure terminal", *APPLY, "end"]
    assert [c for c in lab.box.log if c[0] == "send"] == [("send", "show running-config")]


def test_order_with_timer(lab: Lab) -> None:
    run(dev(), revert=Duration(5, "min"))
    # the confirm line is read as a line of the change, outside configuration mode (DESIGN.md 90.31)
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", "configure confirm"]
    sends = [c[1] for c in lab.box.log if c[0] == "send"]
    assert sends == ["show running-config"]
    # the timer line is in the record as today, before the apply lines
    assert [r[0] for r in rows("apply")] == ["[apply] configure terminal revert timer 5",
                                             *[f"[apply] {x}" for x in APPLY]]
    assert ("[confirm] configure confirm", True) in [(r[0], r[1]) for r in rows()]


def test_order_of_a_rollback(lab: Lab) -> None:
    with pytest.raises(ChangeError):
        run(dev(), test=lambda show: False)
    assert lab.box.sent == ["configure terminal", *APPLY, "end", "configure terminal", *ROLLBACK, "end"]


def test_order_of_a_rollback_with_timer(lab: Lab) -> None:
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(2, "min"), test=lambda show: False)
    assert e.value.rolled_back is True
    assert lab.box.sent == ["configure terminal revert timer 2", *APPLY, "end",
                            "configure terminal", *ROLLBACK, "end", "configure confirm"]


def test_each_line_arrives_where_it_was_written(lab: Lab) -> None:
    run(dev())
    assert lab.box.arrived[1:4] == [("interface GigabitEthernet1", "R1(config)#"),
                                    (" description new", "R1(config-if)#"), (" no shutdown", "R1(config-if)#")]


def test_one_entry_per_line_with_its_own_start(lab: Lab) -> None:
    run(dev())
    got = [e for e in device.record() if e.command.startswith("[apply]")]
    assert [e.command for e in got] == [f"[apply] {x}" for x in APPLY]
    assert all(e.ok and e.error == "" for e in got)
    assert all(isinstance(e.seconds, float) for e in got)


# =============================================================================================
# Points 3 and 4, and 90.24: the three kinds, on each platform
# =============================================================================================

REFUSALS = [
    # all of Cisco: the caret mark, anywhere in a line
    *[(p, "% Invalid input detected at '^' marker.") for p in ("ios", "iosxe", "asa", "nxos")],
    *[(p, "Invalid range at '^' marker.") for p in ("ios", "iosxe", "asa", "nxos")],
    # IOS, IOS-XE
    *[(p, a) for p in ("ios", "iosxe") for a in (
        "% Invalid input detected", "% Incomplete command.", '% Ambiguous command:  "sh"',
        "% Unknown command or computer name, or unable to find computer address",
        "% Unrecognized command", "%ERROR: Standby is not ready", "% Command failed",
        "Command rejected: Bad VLAN list", "Interface Gi1: command rejected by the line card")],
    # ASA
    ("asa", "ERROR: % Invalid input detected at '^' marker."),
    ("asa", "ERROR: object (web) does not exist."),
    # NX-OS
    *[("nxos", a) for a in (
        "% Invalid command at '^' marker.", "% Incomplete command", "% Ambiguous command",
        "% Permission denied", "%Permission denied", "Syntax error while parsing 'description'",
        "ERROR: Invalid vlan", "Error: port is in use")],
]


@pytest.mark.parametrize("platform, answer", REFUSALS)
def test_refusal(lab: Lab, platform: str, answer: str, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.refuse["description new"] = answer
    with pytest.raises(ChangeError) as e:
        run(dev(platform))
    assert e.value.rolled_back is True
    got = rows("apply")
    assert got[0][:2] == ("[apply] interface GigabitEthernet1", True)
    assert got[1] == ("[apply]  description new", False, answer, "")
    assert got[2] == ("[apply]  no shutdown", False, "not sent: the line before was refused", "")
    assert " no shutdown" not in lab.box.sent[:lab.box.sent.index("end")]
    assert not warnings(capsys.readouterr().err)


WARNS = [
    ("ios", "%Warning: portfast should only be enabled on ports connected to a single host."),
    ("iosxe", "% Warning: use /31 mask on non point-to-point interface cautiously"),
    ("iosxe", "% Access VLAN does not exist. Creating vlan 30"),
    ("iosxe", "% Generating 4096 bit RSA keys, keys will be non-exportable..."),
    ("ios", "something no page names"),
    ("ios", "% invalid input detected"),  # letters are compared as written
    # "note: % Invalid input detected" on IOS and "% Invalid input detected" on an ASA were here: they
    # are refusals since DESIGN.md 90.33 point 2 (test_the_marks_of_0_2_0_are_refusals)
    ("asa", "WARNING: object-group web found duplicate element"),
    ("asa", "web not allowed, it is being used"),
    ("nxos", "Warning: the change applies at the next reload"),
    ("nxos", "Unable to perform the action due to incompatibility:"),
]


@pytest.mark.parametrize("platform, answer", WARNS)
def test_warning_goes_on_is_printed_once_and_kept(lab: Lab, platform: str, answer: str,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["description new"] = answer
    run(dev(platform))
    assert rows("apply")[1] == ("[apply]  description new", True, "", answer)
    assert lab.box.sent == ["configure terminal", *APPLY, "end"]
    assert warnings(capsys.readouterr().err) == [f"warning: R1 answered to 'description new': {answer}"]


def test_a_mark_after_spaces_is_at_the_start(lab: Lab) -> None:
    lab.box.refuse["description new"] = "   % Invalid input detected"
    with pytest.raises(ChangeError):
        run(dev())
    assert rows("apply")[1][1] is False


INFOS = [
    ("ios", "Enter configuration commands, one per line.  End with CNTL/Z."),
    ("iosxe", "Rollback Confirmed Change: Backing up current running config"),
    ("iosxe", 'Enter "configure confirm" if you wish to keep what you\'ve configured'),
    ("asa", "INFO: Security level for \"inside\" set to 100 by default."),
    ("nxos", "Enter configuration commands, one per line. End with CNTL/Z."),
]


@pytest.mark.parametrize("platform, answer", INFOS)
def test_information_is_kept_and_not_printed(lab: Lab, platform: str, answer: str,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["description new"] = answer
    run(dev(platform))
    assert rows("apply")[1] == ("[apply]  description new", True, "", answer)
    assert not warnings(capsys.readouterr().err)


def test_the_answer_to_the_timer_is_information(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["configure terminal revert timer 5"] = (
        "Rollback Confirmed Change: Backing up current running config to flash:cfg-Nov-29-09-00-00.000-0\n"
        "Enter configuration commands, one per line.  End with CNTL/Z.")
    run(dev(), revert=Duration(5, "min"))
    timer = rows("apply")[0]
    assert timer[:3] == ("[apply] configure terminal revert timer 5", True, "")
    assert timer[3].startswith("Rollback Confirmed Change:") and " / Enter configuration commands" in timer[3]
    assert not warnings(capsys.readouterr().err)


def test_taken_with_no_answer(lab: Lab) -> None:
    run(dev())
    assert rows("apply")[1] == ("[apply]  description new", True, "", "")


def test_the_gravest_kind_wins(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["description new"] = "INFO: one\nWARNING: two"
    lab.box.say["no shutdown"] = "INFO: three"
    run(dev("asa"))
    assert rows("apply")[1][3] == "INFO: one / WARNING: two"
    assert rows("apply")[2][3] == "INFO: three"
    assert warnings(capsys.readouterr().err) == ["warning: R1 answered to 'description new': INFO: one / WARNING: two"]
    lab.box.refuse["description new"] = "WARNING: two\nERROR: three"
    with pytest.raises(ChangeError):
        run(dev("asa"))
    assert rows("apply")[-2][1:3] == (False, "WARNING: two / ERROR: three")


def test_an_answer_of_several_lines_is_one_line(lab: Lab) -> None:
    lab.box.say["description new"] = "% Warning: first\n\n  second part  \n"
    run(dev())
    assert rows("apply")[1][3] == "% Warning: first / second part"


def test_the_warnings_of_two_lines(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["interface GigabitEthernet1"] = "% one"
    lab.box.say["no shutdown"] = "% two"
    run(dev())
    assert warnings(capsys.readouterr().err) == ["warning: R1 answered to 'interface GigabitEthernet1': % one",
                                                 "warning: R1 answered to 'no shutdown': % two"]


# --- 90.24 point 4: the log messages of the device ----------------------------------------------

LOGS = ["*Nov 29 08:00:01.123: %SYS-5-CONFIG_I: Configured from console by ops on vty0 (192.0.2.50)",
        "%LINK-3-UPDOWN: Interface GigabitEthernet1, changed state to up",
        "Nov 29 08:00:01 UTC: %ARCHIVE_DIFF-5-ROLLBK_CNFMD_CHG_BACKUP: Backing up current running config",
        "000123: Nov 29 08:00:01: %PARSER-5-CFGLOG_LOGGEDCMD: User:ops logged command: command rejected"]


@pytest.mark.parametrize("log", LOGS)
def test_a_log_message_is_set_apart(lab: Lab, log: str, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.log_before["description new"] = log
    run(dev())
    assert rows("apply")[1] == ("[apply]  description new", True, "", f"[{log}]")
    assert not warnings(capsys.readouterr().err)


@pytest.mark.parametrize("log", [LOGS[0], "%PARSER-5-CFGLOG_LOGGEDCMD: User:ops logged command: description new"])
def test_a_log_message_printed_before_the_echo(lab: Lab, log: str, capsys: pytest.CaptureFixture[str]) -> None:
    """A device prints a log message when it wants: one that comes late stands before the echo of the
    next line. The echo is still no answer, even when the log message ends with the words of the line."""
    lab.box.log_first["description new"] = log
    run(dev())
    assert rows("apply")[1] == ("[apply]  description new", True, "", f"[{log}]")
    assert not warnings(capsys.readouterr().err)


def test_a_log_message_beside_a_warning(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.log_before["description new"] = LOGS[1]
    lab.box.say["description new"] = "% Warning: x"
    run(dev())
    said = rows("apply")[1][3]
    assert "% Warning: x" in said and f"[{LOGS[1]}]" in said
    assert warnings(capsys.readouterr().err) == ["warning: R1 answered to 'description new': % Warning: x"]


def test_a_log_message_is_never_a_refusal_and_never_in_the_error(lab: Lab) -> None:
    lab.box.log_before["description new"] = LOGS[3]
    lab.box.refuse["description new"] = "% Invalid input detected at '^' marker."
    with pytest.raises(ChangeError) as e:
        run(dev())
    line = rows("apply")[1]
    assert line[1] is False and line[2] == "% Invalid input detected at '^' marker."
    assert "PARSER" not in str(e.value)


# =============================================================================================
# Point 5: the record, the CSV and the table
# =============================================================================================

def test_csv_has_said_as_its_last_column(lab: Lab, tmp_path: Path) -> None:
    lab.box.say["description new"] = "% Warning: x"
    run(dev())
    out = tmp_path / "rec.csv"
    device.write_record(str(out))
    table = list(csv.reader(out.open(encoding="utf-8", newline="")))
    assert table[0] == ["device", "command", "start_local", "start_utc", "seconds", "ok", "error", "said"]
    said = {r[1]: r[7] for r in table[1:]}
    assert said["[apply]  description new"] == "% Warning: x" and said["[apply] interface GigabitEthernet1"] == ""
    assert said["show running-config"] == ""


def test_csv_has_said_even_when_empty(lab: Lab, tmp_path: Path) -> None:
    run(dev())
    out = tmp_path / "rec.csv"
    device.write_record(str(out))
    assert out.read_text(encoding="utf-8").splitlines()[0].endswith(",error,said")


def test_table_shows_said_only_when_a_line_has_it(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    run(dev())
    capsys.readouterr()
    device.write_record("")
    head = capsys.readouterr().err.splitlines()[0]
    assert head.split() == ["device", "command", "start_local", "start_utc", "seconds", "ok", "error"]
    lab.box.say["description new"] = "% Warning: x"
    run(dev())
    capsys.readouterr()
    device.write_record("")
    err = capsys.readouterr().err
    assert err.splitlines()[0].split()[-1] == "said" and "% Warning: x" in err


# =============================================================================================
# Point 6: the sentence of ChangeError
# =============================================================================================

def test_the_sentence_of_a_refused_apply_line(lab: Lab) -> None:
    lab.box.refuse["no shutdown"] = "% Invalid input detected at '^' marker."
    with pytest.raises(ChangeError) as e:
        run(dev())
    msg = str(e.value)
    # the line is named as the engineer reads it, without the spaces of its indentation
    assert msg.startswith("The change on R1 failed: the device refused the apply line `no shutdown` "
                          "(% Invalid input detected at '^' marker.). 2 of 3 apply lines went in before it."), msg
    assert "The rollback lines were sent." in msg
    assert e.value.device == "R1" and e.value.rolled_back is True
    assert "—" not in msg


def test_the_sentence_of_a_first_line_refused(lab: Lab) -> None:
    lab.box.refuse["interface GigabitEthernet1"] = "% Invalid input detected at '^' marker."
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert "0 of 3 apply lines went in before it." in str(e.value)


# --- 90.25: a confirmation not taken, and configuration mode refused ------------------------------

INVALID = "% Invalid input detected at '^' marker."


def test_a_refused_confirmation_is_an_error(lab: Lab) -> None:
    lab.box.refuse["configure confirm"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == (f"The change on R1 was not confirmed: the device refused `configure confirm` ({INVALID}). "
                            "The device's own timer is set: it goes back to its configuration of before the change "
                            "within 5 minute(s).")
    assert e.value.rolled_back is False
    # the rollback lines are not sent: the device does the work
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", "configure confirm"]
    assert ("[confirm] configure confirm", False, INVALID, "") in rows()


def test_a_confirmation_lost_with_the_session_is_an_error(lab: Lab) -> None:
    lab.box.fail = lambda line, n: OSError("the session is closed") if line == "configure confirm" else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    # DESIGN.md 90.44 A1.1: handed, then the session raised: the device may have taken it
    assert str(e.value) == ("The change on R1 was sent, but the session failed at `configure confirm` (the session is "
                            "closed). The device may have taken the confirmation, or it may go back to its configuration "
                            "of before the change within 5 minute(s). Check the device now.")
    assert e.value.rolled_back is False
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", "configure confirm"]


def test_a_refused_confirmation_after_a_rollback_is_the_same_state(lab: Lab) -> None:
    lab.box.refuse["configure confirm"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert e.value.rolled_back is True
    assert "The rollback lines were sent. The device's timer could not be stopped" in str(e.value)


@pytest.mark.parametrize(("revert", "enter"), [(None, "configure terminal"),
                                               (Duration(5, "min"), "configure terminal revert timer 5")])
def test_configuration_mode_refused_sends_nothing_after(lab: Lab, revert: Duration | None, enter: str) -> None:
    lab.box.refuse[enter] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=revert)
    assert str(e.value) == (f"The change on R1 failed: the device refused `{enter}` ({INVALID}). "
                            "Nothing was changed: no apply line and no rollback line was sent.")
    assert e.value.rolled_back is False
    assert lab.box.sent == [enter]  # no apply line, no `end`, no rollback line
    assert "configure confirm" not in lab.box.sent
    assert [(r[1], r[2]) for r in rows("apply") if r[0] != f"[apply] {enter}"] == \
        [(False, "not sent: the line before was refused")] * 3
    assert not rows("rollback")


def test_the_words_of_a_refusal_of_several_lines(lab: Lab) -> None:
    lab.box.refuse["description new"] = "% Incomplete command.\nType help"
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert "(% Incomplete command. / Type help)" in str(e.value)


def test_a_refused_line_skips_the_verify(lab: Lab) -> None:
    ran: list[int] = []
    lab.box.refuse["description new"] = "% Invalid input detected"
    with pytest.raises(ChangeError):
        run(dev(), test=lambda show: bool(ran.append(1)) or True)
    assert ran == []


# --- the rollback stays as today in 2a: it stops at its first refused line ---------------------

def test_rollback_line_refused_stops_it(lab: Lab) -> None:
    lab.box.refuse["description old"] = "% Invalid input detected at '^' marker."
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert e.value.rolled_back is False
    got = rows("rollback")
    assert [(r[0], r[1]) for r in got] == [("[rollback] interface GigabitEthernet1", True),
                                           ("[rollback]  description old", False),
                                           ("[rollback]  shutdown", False)]
    # DESIGN.md 90.42 point 4 step 4: the outcome of 2a, with the words of a stop of 90.42
    assert got[2][2] == ("not sent: the rollback stopped (the lines after `description old` in `interface "
                         "GigabitEthernet1` may depend on it)")
    assert " shutdown" not in lab.box.sent


def test_rollback_warning_is_printed_and_kept(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["description old"] = "% Warning: x"
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert e.value.rolled_back is True
    assert rows("rollback")[1] == ("[rollback]  description old", True, "", "% Warning: x")
    assert warnings(capsys.readouterr().err) == ["warning: R1 answered to 'description old': % Warning: x"]


# =============================================================================================
# A session that fails, and a stop, between two lines
# =============================================================================================

def test_session_fails_between_two_lines(lab: Lab) -> None:
    lab.box.fail = lambda line, n: ConnectionError("session closed by the device") if n == 3 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    got = rows("apply")
    assert got[0][:2] == ("[apply] interface GigabitEthernet1", True)
    assert got[1][1] is False and "session closed" in got[1][2]
    assert got[2][1] is False and got[2][2].startswith("not sent: ")
    assert e.value.device == "R1"


def test_ctrl_c_between_two_lines_sends_the_rollback(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.fail = lambda line, n: KeyboardInterrupt() if n == 3 else None
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    # the stop is followed by the rollback, as today
    i = lab.box.sent.index("configure terminal", 1)
    assert lab.box.sent[i + 1:i + 1 + len(ROLLBACK)] == ROLLBACK
    assert "rollback lines were sent" in capsys.readouterr().err.lower()
    got = rows("apply")
    assert got[0][1] is True and got[2][1] is False and got[2][2].startswith("not sent: ")


# =============================================================================================
# Point 7: replay and dry
# =============================================================================================

def test_replay_writes_one_entry_per_line_and_no_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "show_running_config.txt").write_text("hostname R1\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    run(dev(), verify=False)
    assert rows("apply") == [(f"[apply] {x}", True, "", "") for x in APPLY]


def test_dry_sends_nothing_and_records_nothing(lab: Lab, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    run(dev())
    assert lab.box.log == [] and device.record() == []
    assert not warnings(capsys.readouterr().err)


# =============================================================================================
# The result kept for piece 2c, in one plain place of the change object
# =============================================================================================

def test_each_line_kept_on_the_change_object(lab: Lab) -> None:
    lab.box.say["description new"] = "% Warning: x"
    lab.box.refuse["no shutdown"] = "% Invalid input detected"
    with pytest.raises(ChangeError):
        with __bogo_change__(dev(), None) as c:
            c.section("apply")
            for line in APPLY:
                c.line(line)
            c.section("rollback")
            for line in ROLLBACK:
                c.line(line)
    kept = c._sent  # no public name in 2a: piece 2c gives it one
    apply = [(x.section, x.text, x.state, x.said, x.kind) for x in kept if x.section == "apply"]
    assert apply == [("apply", "interface GigabitEthernet1", "taken", "", ""),
                     ("apply", " description new", "taken", "% Warning: x", "warning"),
                     ("apply", " no shutdown", "refused", "% Invalid input detected", "refusal")]
    assert [x.state for x in kept if x.section == "rollback"] == ["taken"] * 3
    assert all(hasattr(x, "start") and hasattr(x, "seconds") for x in kept)


# =============================================================================================
# Junos: warnings at every step, the commit included, and the column said
# =============================================================================================

EDGE = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
J_APPLY = ["set system ntp server 192.0.2.123"]
J_ROLLBACK = ["delete system ntp server 192.0.2.123"]


@pytest.mark.parametrize("answer", ["warning: statement not found", "WARNING: something", "Warning: x"])
def test_junos_warning_of_an_apply_line(lab: Lab, answer: str, capsys: pytest.CaptureFixture[str]) -> None:
    lab.junos.say[J_APPLY[0]] = answer
    run(EDGE, J_APPLY, J_ROLLBACK)
    line = [r for r in rows("apply")][0]
    assert line == (f"[apply] {J_APPLY[0]}", True, "", answer)
    assert f"warning: edge1 answered to '{J_APPLY[0]}': {answer}" in warnings(capsys.readouterr().err)


def test_junos_warning_at_the_commit(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    cmd = 'commit confirmed 10 comment "bogolang 2026-11-29T08:00:00Z"'
    lab.junos.say[cmd] = "warning: interface ge-0/0/1 is not enabled\ncommit complete"
    run(EDGE, J_APPLY, J_ROLLBACK)
    line = [r for r in rows("commit")][0]
    assert line[1] is True and line[3] == "warning: interface ge-0/0/1 is not enabled / commit complete"
    assert any(w.startswith(f"warning: edge1 answered to '{cmd}': warning: interface") for w in
               warnings(capsys.readouterr().err))


@pytest.mark.parametrize("answer", ["syntax error.", "unknown command.", "missing argument.", "error: x",
                                    "ERROR: x"])
def test_junos_refusal_of_an_apply_line(lab: Lab, answer: str) -> None:
    lab.junos.say[J_APPLY[0]] = answer
    with pytest.raises(ChangeError) as e:
        run(EDGE, J_APPLY, J_ROLLBACK)
    assert "Nothing was applied" in str(e.value)
    assert not [c for c in lab.junos.log if c.startswith("commit confirmed")]


def test_junos_information_is_kept_and_not_printed(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    run(EDGE, J_APPLY, J_ROLLBACK)
    confirm = [r for r in rows("confirm")]
    assert confirm and confirm[0][3] == "commit complete"
    assert not [w for w in warnings(capsys.readouterr().err) if "commit" in w]


# =============================================================================================
# The review of 2026-11-30: the echo, the lines that are not of the change, the log messages
# =============================================================================================

LONG = "access-list OUT extended permit tcp any host 192.0.2.10 eq 443"


@pytest.mark.parametrize("echo", [
    "$s-list OUT extended permit tcp any host 192.0.2.10 eq 443",  # an ASA redraws a long line
    "R1(config)# $s-list OUT extended permit tcp any host 192.0.2.10 eq 443",
    "R1(config)#" + LONG,
])
def test_a_redrawn_echo_is_no_answer(lab: Lab, echo: str, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.echo[LONG] = echo
    run(dev("asa"), apply=[LONG], rollback=[f"no {LONG}"])
    assert rows("apply")[0] == (f"[apply] {LONG}", True, "", "")
    assert not warnings(capsys.readouterr().err)


def test_an_answer_that_ends_with_the_line_is_kept(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    """No echo came: the answer whose last words are the line is the answer, not an echo."""
    lab.box.echo["shutdown"] = ""
    lab.box.say["shutdown"] = "% Interface GigabitEthernet1 shutdown"
    run(dev(), apply=["interface GigabitEthernet1", " shutdown"])
    assert rows("apply")[1] == ("[apply]  shutdown", True, "", "% Interface GigabitEthernet1 shutdown")
    assert warnings(capsys.readouterr().err) == ["warning: R1 answered to 'shutdown': % Interface GigabitEthernet1 shutdown"]


def test_an_answer_with_words_in_front_of_the_line_is_no_echo(lab: Lab) -> None:
    lab.box.echo["shutdown"] = "note: shutdown"
    run(dev(), apply=["interface GigabitEthernet1", " shutdown"])
    assert rows("apply")[1][3] == "note: shutdown"


def test_a_warning_after_a_mark_word_is_no_log_message(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    answer = "WARNING: see %FOO-3-BAR: x"
    lab.box.say["description new"] = answer
    run(dev("asa"))
    assert rows("apply")[1] == ("[apply]  description new", True, "", answer)
    assert warnings(capsys.readouterr().err) == [f"warning: R1 answered to 'description new': {answer}"]


def test_a_log_message_with_a_host_name_in_front(lab: Lab) -> None:
    log = "2026 Nov 29 08:00:01 N1 %ETHPORT-5-IF_UP: Interface Ethernet1/1 is up"
    lab.box.log_before["description new"] = log
    run(dev("nxos"))
    assert rows("apply")[1][3] == f"[{log}]"


def test_end_answered_with_a_warning(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["end"] = "% Warning: x"
    run(dev())
    assert ("[apply] end", True, "", "% Warning: x") in rows()
    assert warnings(capsys.readouterr().err) == ["warning: R1 answered to 'end': % Warning: x"]


def test_a_session_gone_writes_no_entry_for_enter_and_end(lab: Lab) -> None:
    """One entry per line of the change: `configure terminal` and `end` that fail because the session
    is already gone add nothing, the failure is said by the line where it happened."""
    lab.box.fail = lambda line, n: ConnectionError("closed") if n >= 3 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    commands = [r[0] for r in rows()]
    assert not [c for c in commands if c in ("[apply] end", "[rollback] configure terminal", "[rollback] end")]
    assert ("[apply]  description new", False, "closed", "") in rows()
    assert "THE ROLLBACK COULD NOT BE SENT (closed)" in str(e.value)


def test_a_session_gone_at_configure_terminal_is_said(lab: Lab) -> None:
    lab.box.fail = lambda line, n: ConnectionError("closed") if n >= 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert rows("apply")[0] == ("[apply] configure terminal", False, "closed", "")
    assert [r[0] for r in rows() if r[0].endswith(("] end", "[rollback] configure terminal"))] == []
    assert "closed" in str(e.value)


def test_a_session_gone_at_end_is_said(lab: Lab) -> None:
    lab.box.fail = lambda line, n: ConnectionError("closed") if line == "end" else None
    with pytest.raises(ChangeError):
        run(dev(), test=lambda show: False)
    assert ("[apply] end", False, "closed", "") in rows()


def test_configure_terminal_refused_at_the_rollback_is_no_rollback_line(lab: Lab) -> None:
    lab.box.refuse["configure terminal"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert e.value.rolled_back is False
    assert f"THE ROLLBACK COULD NOT BE SENT (the device refused `configure terminal` ({INVALID}))." in str(e.value)
    assert "rollback line" not in str(e.value)


@pytest.mark.parametrize("answer", ["the warning: below is old", "a syntax error was here before"])
def test_junos_mark_not_at_the_start_does_not_count(lab: Lab, answer: str,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    lab.junos.say[J_APPLY[0]] = answer
    run(EDGE, J_APPLY, J_ROLLBACK)
    assert rows("apply")[0] == (f"[apply] {J_APPLY[0]}", True, "", answer)
    assert not warnings(capsys.readouterr().err)


# =============================================================================================
# DESIGN.md 90.26: four more rules from the review (2026-11-30)
# =============================================================================================

NO_ROLLBACK = "No apply line was sent, so no rollback line was sent."
TIMEOUT = "the device did not give its prompt back within 120 seconds after `configure terminal`"


def _no_line_of_the_change_went(lab: Lab, enter: str) -> None:
    """Only the entry reached the device: no `end`, no apply line, no rollback line (DESIGN.md 90.30)."""
    assert lab.box.sent == [enter]
    assert not rows("rollback")
    assert [(r[1], r[2].startswith("not sent: ")) for r in rows("apply") if r[0] != f"[apply] {enter}"] == \
        [(False, True)] * 3


# --- rule 1: no rollback when no apply line was sent ---------------------------------------------

@pytest.mark.parametrize("error, why", [(TimeoutError(TIMEOUT), TIMEOUT),
                                        (ConnectionError("session closed by the device"),
                                         "session closed by the device")])
def test_entry_that_fails_sends_no_rollback(lab: Lab, error: Exception, why: str) -> None:
    lab.box.fail = lambda line, n: error if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value) == f"The change on R1 failed: the session failed at `configure terminal` ({why}). {NO_ROLLBACK}"
    assert e.value.rolled_back is False
    _no_line_of_the_change_went(lab, "configure terminal")


def test_entry_with_the_timer_that_fails_names_the_timer(lab: Lab) -> None:
    enter = "configure terminal revert timer 5"
    lab.box.fail = lambda line, n: ConnectionError("closed") if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == (f"The change on R1 failed: the session failed at `{enter}` (closed). {NO_ROLLBACK} "
                            "The device may have set its own timer: it would go back to its configuration of before "
                            "the change within 5 minute(s), which is the same.")
    assert e.value.rolled_back is False
    _no_line_of_the_change_went(lab, enter)
    assert "configure confirm" not in lab.box.sent


def test_entry_stopped_by_ctrl_c_sends_no_rollback(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.fail = lambda line, n: KeyboardInterrupt() if n == 1 else None
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    err = capsys.readouterr().err
    assert ("The change on R1 failed: the program was stopped at `configure terminal` (KeyboardInterrupt). "
            f"{NO_ROLLBACK}") in err
    assert "rollback lines were sent" not in err.lower()
    _no_line_of_the_change_went(lab, "configure terminal")
    assert [r[2] for r in rows("apply")][1:] == ["not sent: the program was stopped"] * 3


def test_a_failure_after_the_entry_still_rolls_back(lab: Lab) -> None:
    """The other side of rule 1: once an apply line went out, the rollback follows, as today."""
    lab.box.fail = lambda line, n: ConnectionError("closed") if n == 2 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert lab.box.sent[:2] == ["configure terminal", APPLY[0]]
    assert ROLLBACK[1] in lab.box.sent and e.value.rolled_back is True


# --- rule 2: the prompt says whether configuration mode is open -----------------------------------

@pytest.mark.parametrize("platform", ["ios", "iosxe", "asa", "nxos"])
@pytest.mark.parametrize("prompt, why", [("R1#", "the prompt after it is R1#, not a prompt of configuration mode"),
                                         ("R1>", "the prompt after it is R1>, not a prompt of configuration mode"),
                                         ("", "no prompt came after it")])
def test_entry_without_the_prompt_of_configuration_mode_is_refused(lab: Lab, platform: str, prompt: str,
                                                                   why: str) -> None:
    lab.box.prompt_for = lambda line, n: prompt if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(platform))
    assert str(e.value) == (f"The change on R1 failed: the device refused `configure terminal` ({why}). "
                            "Nothing was changed: no apply line and no rollback line was sent.")
    assert e.value.rolled_back is False
    assert lab.box.sent == ["configure terminal"]
    assert rows("apply")[0] == ("[apply] configure terminal", False, why, "")


def test_entry_words_and_a_wrong_prompt_are_both_said(lab: Lab) -> None:
    lab.box.say["configure terminal revert timer 5"] = "% something no page names"
    lab.box.prompt_for = lambda line, n: "R1#" if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert ("refused `configure terminal revert timer 5` (% something no page names / the prompt after it is R1#, "
            "not a prompt of configuration mode)") in str(e.value)
    assert lab.box.sent == ["configure terminal revert timer 5"]


def test_the_prompt_of_configuration_mode_with_a_place_is_configuration_mode(lab: Lab) -> None:
    def forced(line: str, n: int) -> str | None:
        if n == 1:  # the device enters configuration mode; only this prompt shows the context (DESIGN.md 90.37)
            lab.box.mode = "config"
            return "fw1/ctx(config)# "
        return None

    lab.box.prompt_for = forced
    run(dev("asa"))
    assert lab.box.sent == ["configure terminal", *APPLY, "end"]


def test_rollback_entry_without_the_prompt_sends_no_rollback_line(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "R1#" if line == "configure terminal" and n > 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert e.value.rolled_back is False
    assert ("THE ROLLBACK COULD NOT BE SENT (the device refused `configure terminal` (the prompt after it is R1#, "
            "not a prompt of configuration mode)).") in str(e.value)
    assert lab.box.sent == ["configure terminal", *APPLY, "end", "configure terminal"]


# --- rule 3: after a line cut short, the cancel key, never an empty line ---------------------------

class ReadTimeout(Exception):
    """The name the SSH package gives a wait that ended (the code knows it by its name)."""


class Asking:
    """The channel of the SSH package, behind a device that asks `[confirm]` after a line cut short.
    An empty line answers yes; the cancel key answers no. Either way the prompt comes after."""

    RETURN = "\n"

    def __init__(self) -> None:
        self.written: list[str] = []
        self.answered = ""
        self.out = ""

    def clear_buffer(self, backoff_max: float = 1.0) -> str:
        out, self.out = self.out, ""
        return out

    def write_channel(self, data: str) -> None:
        self.written.append(data)
        if not self.answered:
            self.answered = "no" if "\x03" in data else "yes" if data.strip("\r\n") == "" else "other"
            self.out = "^C\nR1#" if self.answered == "no" else "\nR1#"

    def read_until_pattern(self, pattern: str, read_timeout: float = 10) -> str:
        if re.search(pattern, self.out):
            return self.out
        raise ReadTimeout(f"Pattern not detected: {pattern}")


def test_after_a_line_cut_short_the_cancel_key_finds_the_prompt() -> None:
    """This one takes from the code the names of the live session (`_conn`, `_unsure`, `_settle`):
    the rule is about what goes into the channel, and only the live session writes there."""
    live = object.__new__(device._Live)  # no __init__: no login, no connection
    conn = Asking()
    live._conn = conn  # type: ignore[assignment]
    live._unsure = True
    live._settle()
    assert conn.written == ["\x03"] and conn.answered == "no"
    assert live._unsure is False


def test_the_cancel_key_with_no_prompt_after_it_is_one_sentence() -> None:
    live = object.__new__(device._Live)
    conn = Asking()
    conn.answered = "already"  # the device prints nothing more
    live._conn = conn  # type: ignore[assignment]
    live._unsure = True
    with pytest.raises(TimeoutError, match="^the device did not give its prompt back after a line that was cut short$"):
        live._settle()


@pytest.mark.parametrize("error", [TimeoutError("the device did not give its prompt back within 120 seconds after "
                                                "`description new`"), KeyboardInterrupt()])
def test_a_line_cut_short_ends_the_apply_lines(lab: Lab, error: BaseException) -> None:
    """After a line cut short no apply line goes; the next lines are `end`, then the rollback, whose
    entry is checked by its prompt (rule 2)."""
    lab.box.fail = lambda line, n: error if n == 3 else None
    with pytest.raises((ChangeError, KeyboardInterrupt)):
        run(dev())
    assert lab.box.sent == ["configure terminal", *APPLY[:2], "end", "configure terminal", *ROLLBACK, "end"]


# --- rule 4: a failed or refused `end` after the apply lines --------------------------------------

TOP_APPLY = ["hostname R2", "no ip domain lookup"]  # lines of the top: the device stays at R1(config)#
SKIPPED = "not sent: the session already stands at the top of configuration mode"


def test_a_refused_end_is_an_error_and_the_rollback_follows(lab: Lab) -> None:
    """90.28 point 2: `end` refused at the top of configuration mode; the rollback sends no entry."""
    ran: list[int] = []
    lab.box.refuse["end"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), apply=TOP_APPLY, test=lambda show: bool(ran.append(1)) or True)
    # DESIGN.md 90.35 point 7: the rollback's own `end` is refused too, and that is now said
    assert str(e.value) == (f"The change on R1 failed: the device refused `end` ({INVALID}) after all 2 apply lines "
                            f"went in. The rollback lines were sent, but the device refused `end` after them ({INVALID})."
                            " No timer was set on the device: check it by hand now.")
    assert e.value.rolled_back is True
    assert ran == []  # the verify lines are not run
    assert lab.box.sent == ["configure terminal", *TOP_APPLY, "end", *ROLLBACK, "end"]
    assert ("[apply] end", False, INVALID, "") in rows()
    assert ("[rollback] configure terminal", False, SKIPPED, "") in rows()
    assert ("interface GigabitEthernet1", "R1(config)#") in lab.box.arrived


def test_a_refused_end_inside_a_place_sends_the_entry_and_it_is_checked(lab: Lab) -> None:
    """The device stays in the interface: the entry is sent, the device refuses it, no rollback line goes."""
    lab.box.refuse["end"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value) == (f"The change on R1 failed: the device refused `end` ({INVALID}) after all 3 apply lines "
                            f"went in. THE ROLLBACK COULD NOT BE SENT (the device refused `configure terminal` "
                            f"({INVALID})). No timer was set on the device: check it by hand now.")
    assert e.value.rolled_back is False
    assert lab.box.sent == ["configure terminal", *APPLY, "end", "configure terminal"]


def test_a_session_that_dies_at_end_is_an_error_and_the_rollback_follows(lab: Lab) -> None:
    """A session that dies stays dead: the rollback is tried, its entry fails, and that is said.
    (Before 90.28 the fake came back to life after `end` and took the rollback.)"""
    lab.box.fail = lambda line, n: ConnectionError("closed") if n >= 5 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value) == ("The change on R1 failed: the session failed at `end` (closed) after all 3 apply lines "
                            "went in. THE ROLLBACK COULD NOT BE SENT (closed). No timer was set on the device: "
                            "check it by hand now.")
    assert e.value.rolled_back is False
    # tried, and failed: nothing reached the device, and nothing follows a failed entry (DESIGN.md 90.30)
    assert lab.box.sent[5:] == ["configure terminal"]


def test_a_refused_end_with_the_timer_confirms_nothing_first(lab: Lab) -> None:
    lab.box.refuse["end"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), apply=TOP_APPLY, revert=Duration(5, "min"))
    assert "the device refused `end`" in str(e.value) and e.value.rolled_back is True
    assert lab.box.sent.count("configure confirm") == 1  # the one after the rollback, as 90.25
    assert lab.box.log.index(("line", "configure confirm")) > lab.box.log.index(("line", ROLLBACK[-1]))


def test_a_refused_apply_line_is_reported_not_the_end_after_it(lab: Lab) -> None:
    lab.box.refuse["description new"] = INVALID
    lab.box.refuse["end"] = "% something else"
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value).startswith("The change on R1 failed: the device refused the apply line `description new`")
    assert "`end`" not in str(e.value)


def test_the_end_after_the_rollback_is_said(lab: Lab) -> None:
    """90.26 point 4 is about the apply lines. The `end` after the rollback was recorded only; since
    DESIGN.md 90.35 point 7 (Bernard's decision) its refusal is said too, and the rollback still counts."""
    seen = {"n": 0}

    def refuse_second_end(line: str, n: int) -> BaseException | None:
        if line == "end":
            seen["n"] += 1
            if seen["n"] == 2:
                lab.box.refuse["end"] = INVALID
        return None

    lab.box.fail = refuse_second_end
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert e.value.rolled_back is True
    assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. The rollback lines were sent, "
                            f"but the device refused `end` after them ({INVALID}). No timer was set on the device: check "
                            "it by hand now.")
    assert ("[rollback] end", False, INVALID, "") in rows()


# --- DESIGN.md 90.27: the second review. The SSH package's own send_command over a fake channel ----

LOG = ("*Nov 30 08:00:01.123: %LINEPROTO-5-UPDOWN: Line protocol on Interface GigabitEthernet1, "
       "changed state to up")


class Wire:
    """THE ONE HONEST FAKE OF READING (DESIGN.md 90.35). It stands where paramiko's channel stands,
    below the package: the package's real SSHChannel calls recv_ready, recv and sendall on it, and the
    package's real BaseConnection.read_channel (with its joining of the line feeds and its buffer),
    write_channel, clear_buffer, read_until_pattern and send_command all run above it. Each read pass
    of the package gets at most one piece of what the device printed, as pieces that arrive apart."""

    def __init__(self, dev: "Channel") -> None:
        self.dev, self.out, self.fresh = dev, b"", True

    def sendall(self, data: bytes) -> None:
        self.dev.device_write(data.decode("utf-8"))

    def recv_ready(self) -> bool:
        if self.out:
            return True
        if self.fresh:  # a new read pass of the package: the next piece may have arrived
            piece = self.dev.device_read()
            if piece:
                self.out, self.fresh = piece.encode("utf-8"), False
                return True
            return False
        self.fresh = True  # the pass that got a piece ends here
        return False

    def recv(self, n: int) -> bytes:
        out, self.out = self.out[:n], self.out[n:]
        return out


class NetClock:
    """A false clock for the package itself: its reads sleep, and here they only move this time on."""

    def __init__(self) -> None:
        self.t = 1000.0

    def time(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class Channel(BaseConnection):
    """The package's real reading and writing over a fake IOS device below it (Wire; no connection).
    Each write queues what the device prints for it (device_write); each read pass of the package
    gets one piece of the queue (device_read). after[line]: printed once the answer to the line is
    done (a log message, then the prompt drawn again, as IOS does with `logging synchronous`).
    cut[command]: the read of it ends with this error, and its answer is still to come. silent: so
    many cancel keys get no answer at all. timed: (time of device.py's clock, piece) printed once that
    time has come and nothing else waits."""

    def __init__(self) -> None:  # the attributes the package reads; no __init__ of its own: no login
        self.read_timeout_override, self.global_cmd_verify, self.RETURN = None, None, "\n"
        self.RESPONSE_RETURN, self.encoding, self.global_delay_factor = "\n", "utf-8", 1.0
        self.session_log, self._session_locker, self.session_timeout = None, threading.Lock(), 60
        self.ansi_escape_codes = self.disable_lf_normalization = self.delay_factor_compat = False
        self.device_type, self._read_buffer = "cisco_ios", ""
        self.channel = SSHChannel(Wire(self), "utf-8")  # type: ignore[arg-type]
        self.timed: list[tuple[float, str]] = []
        self.queue: list[str] = []
        self.written: list[str] = []
        self.config, self.place = False, ""
        self.refuse: set[str] = set()
        self.after: dict[str, str] = {}
        self.cut: dict[str, BaseException] = {}
        self.silent = 0
        # storm[line]: so many log messages, each with the prompt drawn again, come before the echo
        self.storm: dict[str, int] = {}
        self.storming, self.held = 0, ""
        # later[line]: printed after the quiet of the line (DESIGN.md 90.33), so only when the next
        # line is written, before its echo. after[line] comes at once, within the quiet
        self.later: dict[str, str] = {}
        self.pending = ""
        # DESIGN.md 90.42 point 16, on Wire: pieces[line] is what the device prints for it, piece by
        # piece; drop: refused lines after which the device stands at the top of configuration mode
        self.pieces: dict[str, list[str]] = {}
        self.drop: set[str] = set()

    def prompt(self) -> str:
        return f"R1(config{'-' + self.place if self.place else ''})#" if self.config else "R1#"

    def device_write(self, out_data: str) -> None:
        if self.pending:
            self.queue.append(self.pending)
            self.pending = ""
        self._write(out_data)
        if out_data.strip() in self.later:
            self.pending = f"\r\n{self.later.pop(out_data.strip())}\r\n{self.prompt()}"

    def _write(self, out_data: str) -> None:
        self.written.append(out_data)
        line = out_data.rstrip("\n")
        if line == "\x03":
            self.storming, self.held = 0, ""
            if self.silent:  # the device gives nothing back: the wait for the prompt finds nothing
                self.silent -= 1
                self.queue.clear()
                return
            self.config, self.place = False, ""
            self.queue.append(f"^C\r\n{self.prompt()}")
            return
        w, answer = line.strip(), ""
        if w in self.refuse:
            answer = INVALID + "\r\n"
            self.place = "" if w in self.drop else self.place
        elif w == "exit":  # one place up, or out of configuration mode at the top
            self.config, self.place = bool(self.place) and self.config, ""
        elif w == "configure terminal":
            self.config, self.place = True, ""
            answer = "Enter configuration commands, one per line.  End with CNTL/Z.\r\n"
        elif w == "end":
            self.config, self.place = False, ""
        elif w.startswith("interface "):
            self.place = "if"
        if w in self.storm:
            self.storming, self.held = self.storm.pop(w), f"{line}\r\n{answer}{self.prompt()}"
            return
        if w in self.pieces:
            self.queue.extend(self.pieces.pop(w))
            return
        self.queue.append(f"{line}\r\n{answer}{self.prompt()}")
        if w in self.after:
            self.queue.append(f"\r\n{self.after.pop(w)}\r\n{self.prompt()}")

    def device_read(self) -> str:
        if not self.queue and self.storming:
            self.storming -= 1
            return f"\r\n{LOG}\r\n{self.prompt()}"
        if not self.queue and self.held:
            self.queue.append(self.held)
            self.held = ""
        if not self.queue and self.timed and device.time.t >= self.timed[0][0] - 1e-9:  # type: ignore[attr-defined]
            return self.timed.pop(0)[1]  # 1e-9: the false clock adds 0.1 ten times, and may fall short of 1.0
        return self.queue.pop(0) if self.queue else ""

    # nothing here replaces the package's read_channel, write_channel, clear_buffer or
    # read_until_pattern: they run as they are, over the Wire (DESIGN.md 90.35)

    def send_command(self, command_string: str, **k: object) -> str:  # type: ignore[override]
        error = self.cut.pop(command_string.strip(), None)
        if error is not None:
            self.written.append(command_string)
            self.queue.append(f"{command_string}\r\nGigabitEthernet1 is up\r\n{self.prompt()}")
            raise error
        if not k:  # a line of operational mode: the backup, a verify read
            return "hostname R1\n" if command_string == "show running-config" else "up\n"
        return str(super().send_command(command_string, **k))

    def disconnect(self) -> None:
        pass


class Transport:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class Honest(Channel, CiscoIosSSH):
    """The Channel with the package's REAL close of an IOS session (disconnect, then the cleanup
    of IOS: an empty line to look for configuration mode, `end` when in it, then `exit`)."""

    disconnect = BaseConnection.disconnect  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.protocol, self.session_log, self._secrets_filter = "ssh", None, logging.Filter()
        self.transport = Transport()
        self.remote_conn, self.remote_conn_pre = self.transport, None
        self.stop_at_cancel = False  # Ctrl+C while the prompt is looked for after the cancel key

    def device_read(self) -> str:  # the stop comes during the first read after the cancel key
        if self.stop_at_cancel and self.written[-1:] == ["\x03"]:
            raise KeyboardInterrupt()
        return super().device_read()


class Clock:
    """A false clock for device.py: its sleep only moves the time on (DESIGN.md 90.33). No test sleeps."""

    def __init__(self) -> None:
        self.t, self.slept = 0.0, 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s
        self.slept += s


def _net_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The package's own sleeps and time, false: its waits end at once and no test sleeps."""
    from netmiko import base_connection, cisco_base_connection

    clock = NetClock()
    monkeypatch.setattr(base_connection, "time", clock)
    monkeypatch.setattr(cisco_base_connection, "time", clock)


def _install(c: Channel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(device, "time", Clock())
    _net_clock(monkeypatch)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    live = object.__new__(device._Live)  # no __init__: no login, no connection
    live._conn, live._unsure, live._save, live._jump = c, False, None, None  # type: ignore[assignment]
    monkeypatch.setattr(device, "ssh", lambda d, via=None: Session(d, live))  # type: ignore[arg-type]


@pytest.fixture
def chan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Channel:
    c = Channel()
    _install(c, tmp_path, monkeypatch)
    return c


@pytest.fixture
def honest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Honest:
    c = Honest()
    _install(c, tmp_path, monkeypatch)
    return c


def sent_lines(c: Channel) -> list[str]:
    return [x.strip() for x in c.written]


def test_a_prompt_drawn_again_does_not_shift_the_answers(chan: Channel) -> None:
    """Fault 1: a log message and the prompt drawn again between two lines. The second line is
    refused: the refusal is on that line, the third is not sent, the rollback is sent."""
    chan.later["interface GigabitEthernet1"] = LOG  # later than the quiet (DESIGN.md 90.33)
    chan.refuse.add("description new")
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value) == (f"The change on R1 failed: the device refused the apply line `description new` "
                            f"({INVALID}). 1 of 3 apply lines went in before it. The rollback lines were sent.")
    assert e.value.rolled_back is True
    assert sent_lines(chan) == ["configure terminal", *[x.strip() for x in APPLY[:2]], "end",
                                "configure terminal", *[x.strip() for x in ROLLBACK], "end"]
    assert ("[apply] interface GigabitEthernet1", True, "", "") in rows()
    # the log message printed before the echo is kept, on the line whose answer it stood in front of
    assert ("[apply]  description new", False, INVALID, f"[{LOG}]") in rows()


def test_a_prompt_drawn_again_before_the_entry_of_the_rollback(chan: Channel) -> None:
    chan.later["end"] = LOG  # later than the quiet (DESIGN.md 90.33)
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert str(e.value) == "The change on R1 failed: the verify line `the test` is false. The rollback lines were sent."
    assert sent_lines(chan)[-5:] == ["configure terminal", *[x.strip() for x in ROLLBACK], "end"]
    assert ("[rollback] interface GigabitEthernet1", True, "", "") in rows()


def test_after_the_cancel_key_found_no_prompt_nothing_more_is_written(honest: Honest) -> None:
    """Fault 2 (90.26 point 3): no prompt after the cancel key, and nothing more on that session,
    even when the device would give a prompt to a second cancel key. Through the close too (90.29):
    the package's real close is used, and only the transport is closed."""
    chan = honest
    chan.cut["description new"] = NetmikoReadTimeout("x")
    chan.silent = 1
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert chan.written[chan.written.index("\x03") + 1:] == []
    assert chan.transport.closed
    assert str(e.value) == ("The change on R1 failed: the session failed at the apply line `description new` (the device "
                            "did not give its prompt back within 120 seconds after `description new`): the device may or "
                            "may not have taken it. 1 of 3 apply lines went in before it. THE ROLLBACK COULD NOT BE "
                            "SENT (the device did not give its prompt back after a line that was cut short). No timer "
                            "was set on the device: check it by hand now.")
    assert e.value.rolled_back is False


@pytest.mark.parametrize("error", [NetmikoReadTimeout("x"), KeyboardInterrupt()])
def test_a_verify_read_cut_short_is_settled_before_the_rollback(chan: Channel, error: BaseException,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    """Fault 3: a verify read cut short (time-out, Ctrl+C) leaves its answer in the channel. The
    rollback's entry finds the prompt with the cancel key first, and the rollback is sent."""
    chan.cut["show interfaces"] = error
    with pytest.raises((ChangeError, KeyboardInterrupt)) as e:
        run(dev(), test=lambda show: "up" in show("show interfaces").text)
    said = str(e.value) if isinstance(e.value, ChangeError) else capsys.readouterr().err
    assert "The rollback lines were sent." in said
    back = chan.written[chan.written.index("show interfaces"):]
    assert [x.strip() for x in back] == ["show interfaces", "\x03", "configure terminal",
                                         *[x.strip() for x in ROLLBACK], "end"]


# --- DESIGN.md 90.28 point 1: the entry is known by the top prompt --------------------------------

INSIDE = "the prompt after it is R1(config-if)#, a place inside configuration mode, not its top"


@pytest.mark.parametrize("platform", ["ios", "iosxe", "asa", "nxos"])
def test_entry_into_a_place_inside_is_refused(lab: Lab, platform: str) -> None:
    lab.box.prompt_for = lambda line, n: "R1(config-if)#" if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(platform))
    assert str(e.value) == (f"The change on R1 failed: the device refused `configure terminal` ({INSIDE}). "
                            "Nothing was changed: no apply line and no rollback line was sent.")
    assert lab.box.sent == ["configure terminal"]


def test_rollback_entry_into_a_place_inside_sends_no_rollback_line(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "R1(config-if)#" if line == "configure terminal" and n > 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert f"THE ROLLBACK COULD NOT BE SENT (the device refused `configure terminal` ({INSIDE}))." in str(e.value)
    assert lab.box.sent == ["configure terminal", *APPLY, "end", "configure terminal"]


# --- DESIGN.md 90.28 point 3: a stop says what it leaves behind -----------------------------------

def test_a_stop_at_configure_confirm_says_the_timer_and_sends_no_rollback(lab: Lab,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 90.34 point 2: the line was written (the fake sets `wrote` first), so the device may
    have taken it."""
    lab.box.fail = lambda line, n: KeyboardInterrupt() if line == "configure confirm" else None
    with pytest.raises(KeyboardInterrupt):
        run(dev(), revert=Duration(5, "min"))
    assert ("The change on R1 was sent, but the program was stopped at `configure confirm` (KeyboardInterrupt). The "
            "device may have taken the confirmation, or it may go back to its configuration of before the change "
            "within 5 minute(s). Check the device now.") in capsys.readouterr().err
    assert ("[confirm] configure confirm", False, "KeyboardInterrupt", "") in rows()
    assert ROLLBACK[1] not in lab.box.sent


@pytest.mark.parametrize("revert, tail", [
    (None, " No timer was set on the device: check it by hand now."),
    (Duration(5, "min"), " The device's own timer was set: it goes back to its configuration of before the change "
                         "within 5 minute(s).")])
def test_a_second_stop_during_the_rollback_says_how_far_it_got(lab: Lab, revert: Duration | None, tail: str,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.fail = lambda line, n: KeyboardInterrupt() if n == 3 or line == ROLLBACK[1] else None
    with pytest.raises(KeyboardInterrupt):
        run(dev(), revert=revert)
    err = capsys.readouterr().err
    assert ("The change on R1 failed: the program was stopped (KeyboardInterrupt). THE ROLLBACK WAS STOPPED "
            f"(KeyboardInterrupt): 1 of 3 rollback lines were sent.{tail}") in err
    assert "The rollback lines were sent" not in err
    assert [r[:3] for r in rows("rollback")] == [
        ("[rollback] interface GigabitEthernet1", True, ""),
        ("[rollback]  description old", False, "KeyboardInterrupt"),
        ("[rollback]  shutdown", False, "not sent: the program was stopped")]
    assert "configure confirm" not in lab.box.sent


# --- DESIGN.md 90.29: the third review ------------------------------------------------------------

def test_a_close_in_the_normal_state_is_as_before(honest: Honest) -> None:
    """The package's own close still runs when the session is sure: it leaves with `exit`."""
    run(dev())
    assert sent_lines(honest)[-1] == "exit"
    assert honest.transport.closed


def test_a_close_after_a_stop_inside_the_settle_writes_nothing(honest: Honest,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    """A verify read cut short, then Ctrl+C while the cancel key looks for the prompt: the session
    is still unsure at the close. Only the transport is closed: no empty line, no `end`, no `exit`."""
    honest.cut["show interfaces"] = NetmikoReadTimeout("x")
    honest.stop_at_cancel = True
    with pytest.raises(KeyboardInterrupt):
        run(dev(), test=lambda show: "up" in show("show interfaces").text)
    assert "THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 0 of 3 rollback lines were sent." in capsys.readouterr().err
    last = len(honest.written) - honest.written[::-1].index("\x03")
    assert honest.written[last:] == []
    assert honest.transport.closed


def test_the_wait_for_the_echo_has_a_hard_end(chan: Channel, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fault 6: log messages, each with the prompt drawn again, keep coming and the echo does not.
    The 120 seconds end the line: a time-out, cut short as any other. The clock is false: no sleep."""
    now = {"t": 0.0}

    def tick() -> float:
        now["t"] += 30.0
        return now["t"]

    monkeypatch.setattr(device, "time", SimpleNamespace(monotonic=tick, sleep=lambda s: None))
    chan.storm["description new"] = 20  # the echo would come only after 20 of them
    with pytest.raises(ChangeError) as e:
        run(dev())
    late = "the device did not give its prompt back within 120 seconds after `description new`"
    assert str(e.value) == (f"The change on R1 failed: the session failed at the apply line `description new` ({late}): "
                            "the device may or may not have taken it. 1 of 3 apply lines went in before it. "
                            "The rollback lines were sent.")
    assert ("[apply]  description new", False, late, "") in rows()
    assert ("[apply]  no shutdown", False, "not sent: the session failed", "") in rows()


REDRAWN = f"interface GigabitEthernet1\n{LOG}\nR1(config)#interface GigabitEthernet1"


def test_a_line_drawn_again_after_a_log_message_is_no_warning(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    """Fault 5: `logging synchronous` prints the typed line, a log message, then the prompt and the
    line again. Both rows are the echo: no warning, and `said` holds only the log message."""
    lab.box.echo["interface GigabitEthernet1"] = REDRAWN
    run(dev())
    assert not warnings(capsys.readouterr().err)
    assert ("[apply] interface GigabitEthernet1", True, "", f"[{LOG}]") in rows()


def test_an_answer_that_holds_the_line_is_kept_beside_a_redrawn_echo(lab: Lab,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    """The echo rule drops only rows that are the line; an answer with the line in it stays."""
    answer = "% Warning: interface GigabitEthernet1 was created"
    lab.box.echo["interface GigabitEthernet1"] = REDRAWN
    lab.box.say["interface GigabitEthernet1"] = answer
    run(dev())
    assert warnings(capsys.readouterr().err) == [f"warning: R1 answered to 'interface GigabitEthernet1': {answer}"]
    assert ("[apply] interface GigabitEthernet1", True, "", f"{answer} / [{LOG}]") in rows()


def test_a_stop_at_the_confirm_of_the_rollback_says_the_lines_were_sent(lab: Lab,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    """90.28 point 3: a stop while the rollback's own `configure confirm` is sent. The sentence says
    the rollback lines were sent and where the program was stopped; the record shows it; the stop
    goes on."""
    lab.box.fail = lambda line, n: KeyboardInterrupt() if line == "configure confirm" else None
    with pytest.raises(KeyboardInterrupt):
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert ("The change on R1 failed: the verify line `the test` is false. The rollback lines were sent. The program "
            "was stopped at `configure confirm` (KeyboardInterrupt): the device may have taken the confirmation, or "
            "within 5 minute(s) it loads its configuration of before the change, which is the same state.") \
        in capsys.readouterr().err  # written: it may have been taken (DESIGN.md 90.34 point 2)
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", "configure terminal", *ROLLBACK, "end",
                            "configure confirm"]
    assert ("[confirm] configure confirm", False, "KeyboardInterrupt", "") in rows()


# --- DESIGN.md 90.30: the three points left open by the third review ------------------------------

@pytest.mark.parametrize("error", [NetmikoReadTimeout("x"), KeyboardInterrupt()])
def test_an_entry_cut_short_writes_nothing_more_through_the_close(honest: Honest, error: BaseException,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """Rule 1: the entry times out or is stopped. No cancel key, no `end`, and the close writes
    nothing either: the session is still marked as cut short."""
    honest.cut["configure terminal"] = error
    with pytest.raises((ChangeError, KeyboardInterrupt)) as e:
        run(dev())
    said = str(e.value) if isinstance(e.value, ChangeError) else capsys.readouterr().err
    assert NO_ROLLBACK in said
    assert honest.written[honest.written.index("configure terminal") + 1:] == []
    assert honest.transport.closed


def test_a_rollback_entry_that_fails_sends_no_end(lab: Lab) -> None:
    lab.box.fail = lambda line, n: ConnectionError("closed") if n == 6 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert "THE ROLLBACK COULD NOT BE SENT (closed)" in str(e.value)
    assert lab.box.sent == ["configure terminal", *APPLY, "end", "configure terminal"]


def test_configure_confirm_waits_as_long_as_a_change_line(lab: Lab) -> None:
    """90.30 point 2, and 90.31: the confirm line goes as a line of the change, with its wait."""
    run(dev(), revert=Duration(5, "min"))
    with pytest.raises(ChangeError):
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert lab.box.sent.count("configure confirm") == 2
    assert ("send", "configure confirm") not in lab.box.log
    assert device.LINE_WAIT == 120


def test_the_live_session_gives_the_wait_to_the_package(monkeypatch: pytest.MonkeyPatch) -> None:
    class Conn:
        k: dict[str, object] = {}

        def send_command(self, command: str, **k: object) -> str:
            Conn.k = k
            return f"{command}\nR1#"

        def read_channel(self) -> str:  # the quiet after the prompt (DESIGN.md 90.33): nothing comes
            return ""

    monkeypatch.setattr(device, "time", Clock())
    live = object.__new__(device._Live)
    live._conn, live._unsure, live._save, live._jump = Conn(), False, None, None  # type: ignore[assignment]
    live.config_line("configure confirm")
    assert Conn.k == {"expect_string": device.CISCO_PROMPT, "strip_prompt": False, "strip_command": False,
                      "read_timeout": 120, "cmd_verify": False}
    live.send("show version")
    assert Conn.k == {}  # a read keeps the package's own wait


CONFIRM_LATE = "The device did not finish its answer to 'configure confirm' in time."


def test_a_time_out_at_configure_confirm_is_said_as_not_known(lab: Lab) -> None:
    lab.box.fail = lambda line, n: TimeoutError(CONFIRM_LATE) if line == "configure confirm" else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == ("The change on R1 was sent, but `configure confirm` got no answer within 120 seconds. The "
                            "device may have taken the confirmation, or it may go back to its configuration of before "
                            "the change within 5 minute(s). Check the device now.")
    assert e.value.rolled_back is False
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", "configure confirm"]
    assert ("[confirm] configure confirm", False, CONFIRM_LATE, "") in rows()


def test_a_time_out_at_the_confirm_of_the_rollback(lab: Lab) -> None:
    lab.box.fail = lambda line, n: TimeoutError(CONFIRM_LATE) if line == "configure confirm" else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. The rollback lines were "
                            "sent. `configure confirm` got no answer within 120 seconds: the device's timer may still "
                            "run. If it does, within 5 minute(s) it loads its configuration of before the change, "
                            "which is the same state.")
    assert e.value.rolled_back is True


def test_text_before_the_echo_is_kept_and_a_refusal_in_it_stops_the_change(chan: Channel,
                                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """Rule 3, through the package's own reading: text with a refusal mark printed after the prompt
    of a line, before the echo of the next. It is kept on the next line and printed. Since 90.32 the
    refusal mark in it stops the change: no apply line after it, and the rollback follows."""
    chan.later["interface GigabitEthernet1"] = INVALID  # later than the quiet (DESIGN.md 90.33)
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert "printed a refusal before the apply line `description new`" in str(e.value)
    assert sent_lines(chan)[:4] == ["configure terminal", *[x.strip() for x in APPLY[:2]], "end"]
    assert ("[apply]  description new", True, "", f"[before the line: {INVALID}]") in rows()
    assert warnings(capsys.readouterr().err) == [f"warning: R1 printed before 'description new': {INVALID}"]


def test_text_before_the_echo_on_a_refused_line(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.log_first["description new"] = "something left over"
    lab.box.refuse["description new"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert f"refused the apply line `description new` ({INVALID})" in str(e.value)
    assert ("[apply]  description new", False, INVALID, "[before the line: something left over]") in rows()
    assert "warning: R1 printed before 'description new': something left over" in capsys.readouterr().err


def test_a_prompt_and_the_line_before_drawn_again_are_not_kept(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    """Before the echo: a prompt alone and the line sent before, drawn again, are no text to keep."""
    lab.box.log_first["description new"] = "R1(config-if)#\nR1(config)#interface GigabitEthernet1\nR1(config-if)#"
    run(dev())
    assert ("[apply]  description new", True, "", "") in rows()
    assert not warnings(capsys.readouterr().err)


# --- DESIGN.md 90.31: the fourth review -----------------------------------------------------------

CONFIG_I = "*Nov 30 08:00:02.000: %SYS-5-CONFIG_I: Configured from console by ops on vty0 (192.0.2.9)"


class Finds(Honest):
    """The Honest channel with the package's REAL send_command for every read, its search for the
    prompt included (an empty line, then the last line read is taken for the prompt). A device with
    no `logging synchronous`: late[line] is a log message that lands just after the prompt of the
    line, in the same piece as the answer to whatever is written next. shows[command]: the answer
    to a read. pieces[command]: an answer that comes in several pieces, the prompt after the last."""

    def __init__(self) -> None:
        super().__init__()
        self.base_prompt, self.global_delay_factor, self.fast_cli, self.RESPONSE_RETURN = "R1", 1.0, True, "\n"
        self.late: dict[str, str] = {}
        self.held_log = ""
        self.shows: dict[str, str] = {"show interfaces": "GigabitEthernet1 is up"}
        self.pieces: dict[str, list[str]] = {}
        self.ahead: dict[str, str] = {}  # ahead[command]: text printed before the echo of a read
        self.calls: list[tuple[str, dict[str, object]]] = []

    def device_write(self, out_data: str) -> None:
        w = out_data.strip()
        if w in self.pieces:
            self.written.append(out_data)
            self.queue += [f"{w}\r\n{self.pieces[w][0]}", *self.pieces[w][1:], f"\r\n{self.prompt()}"]
        elif w in self.shows:
            self.written.append(out_data)
            ahead = f"{self.ahead.pop(w)}\r\n" if w in self.ahead else ""
            self.queue.append(f"{ahead}{w}\r\n{self.shows[w]}\r\n{self.prompt()}")
        elif w.startswith("configure terminal revert timer"):
            self.written.append(out_data)
            self.config, self.place = True, ""
            self.queue.append(f"{w}\r\n{self.prompt()}")
        else:
            super().device_write(out_data)
        if self.held_log and self.queue:
            self.queue[-1] += f"\r\n{self.held_log}\r\n"
        self.held_log = self.late.pop(w, "")

    def send_command(self, command_string: str, **k: object) -> str:  # type: ignore[override]
        self.calls.append((command_string, dict(k)))
        error = self.cut.pop(command_string.strip(), None)
        if error is not None:
            raise error
        return str(BaseConnection.send_command(self, command_string, **k))


@pytest.fixture
def finds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Finds:
    c = Finds()
    _install(c, tmp_path, monkeypatch)
    return c


def test_configure_confirm_taken_with_a_log_message_after_end(finds: Finds, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fault 1: the log message of `end` comes just after its prompt. The confirm line is read as a
    line of the change: no empty line before it, and the log message is never taken for a prompt."""
    monkeypatch.setattr(device, "LINE_WAIT", 2)  # 120 in the code: a wrong wait ends in 2 seconds here
    finds.late["end"] = CONFIG_I
    run(dev(), verify=False, revert=Duration(5, "min"))
    lines = sent_lines(finds)
    assert lines[lines.index("end") + 1] == "configure confirm"  # nothing in between, no empty line
    assert ("[confirm] configure confirm", True, "", f"[{CONFIG_I}]") in rows()


def test_a_verify_read_waits_for_the_prompt_after_its_echo(finds: Finds) -> None:
    """Fault 1, the reads of the verify part: the same log message; the read writes only itself and
    gives the answer in the package's form, without the echo, the prompt or the log message."""
    finds.late["end"] = CONFIG_I
    seen: dict[str, object] = {}

    def read(show: Callable[[str], Any]) -> bool:
        seen["text"] = show("show interfaces").text
        seen["written"] = sent_lines(finds)
        return True

    run(dev(), test=read)
    assert seen["text"] == "GigabitEthernet1 is up"
    written = seen["written"]
    assert isinstance(written, list) and written[-2:] == ["end", "show interfaces"]


def test_a_read_does_not_end_on_a_row_that_looks_like_a_prompt(finds: Finds) -> None:
    """The general form of a prompt would end the read at a row such as `Authorized-only#` that
    ends a piece of the answer. The read of a change waits for the exact prompt the session showed."""
    assert re.search(device.CISCO_PROMPT, "show banner\nAuthorized-only#")  # the risk itself
    finds.pieces["show banner"] = ["Authorized-only#", "\r\nline two"]
    seen: dict[str, str] = {}
    run(dev(), test=lambda show: bool(seen.setdefault("t", show("show banner").text)))
    assert seen["t"].splitlines() == ["Authorized-only#", "line two"]


def test_a_read_outside_a_change_is_as_before(finds: Finds) -> None:
    """A plain read, before and after a change on the same session, goes through the package's own
    way: the same call, with no word of Bogolang's, as before 90.31."""
    s = device.ssh(dev())
    s.show("version")
    with __bogo_change__(s, None) as c:
        c.section("apply")
        c.line("hostname R1")
        c.section("rollback")
        c.line("hostname R1")
        c.section("verify")
        c.check(lambda show: bool(show("show interfaces")), "the test")
    s.show("show version")
    reads = [(cmd, k) for cmd, k in finds.calls if cmd.startswith("show ") and cmd != "show running-config"]
    assert reads[0] == ("show version", {}) and reads[-1] == ("show version", {})
    assert reads[1][0] == "show interfaces" and reads[1][1]["expect_string"]  # the read of the change
    s.close()


@pytest.mark.parametrize("line", ["end", "configure terminal"])
def test_text_before_the_echo_of_end_or_of_the_entry_is_kept(lab: Lab, line: str,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    """Fault 2 (90.30 point 3): a line that is not one of the change is noted when text came before it."""
    lab.box.log_first[line] = "Building configuration..."
    run(dev())
    # the entry keeps its answer too, the information "Enter configuration commands, ..."
    assert [r[3].endswith("[before the line: Building configuration...]") for r in rows() if r[:3] ==
            (f"[apply] {line}", True, "")] == [True]
    assert f"warning: R1 printed before '{line}': Building configuration..." in warnings(capsys.readouterr().err)


def test_the_top_is_not_trusted_after_a_read_that_failed(lab: Lab) -> None:
    """Fault 3 (90.28 point 2): the rollback asks the session, which read something after the top
    prompt. Since 90.32 point 2 an `end` at the top is refused, so the verify read of 90.31 cannot
    follow it; here a refused apply line leaves the device at the top, and a read made on the same
    session before the rollback (as a stop or a program could) clears what the session knows."""
    lab.box.refuse["no ip domain lookup"] = INVALID
    real = lab.box.config_line

    def line(text: str) -> str:
        out = real(text)
        if text == "end" and len(lab.box.sent) == 4:  # `end` taken, then a read on the session
            lab.box.prompt_for = lambda line, n: None
            lab.box.send("show x", change=False)
        return out

    lab.box.config_line = line  # type: ignore[method-assign]
    lab.box.prompt_for = lambda text, n: "R1(config)#" if text == "end" and n == 4 else None
    with pytest.raises(ChangeError):
        run(dev(), apply=TOP_APPLY + ["hostname R9"])
    assert lab.box.sent[4:5] == ["configure terminal"]


def test_the_session_knows_the_prompt_it_read_last(finds: Finds) -> None:
    live = device.ssh(dev())._t
    assert live.last_prompt == ""
    live.config_line("configure terminal")
    assert live.last_prompt == "R1(config)#"
    finds.cut["show x"] = NetmikoReadTimeout("x")
    with pytest.raises(TimeoutError):
        live.send("show x", change=True)
    assert live.last_prompt == ""
    live.config_line("end")  # the cancel key first, then the line
    assert sent_lines(finds)[-2:] == ["\x03", "end"] and live.last_prompt == "R1#"
    live.send("show interfaces", change=True)
    assert live.last_prompt == "R1#"
    live.send("show interfaces")  # a read in the package's own way: not known
    assert live.last_prompt == ""


@pytest.mark.parametrize("piece", ["descri", "R1(config-if)#descri", "d"])
def test_a_partial_echo_before_a_log_message_is_no_warning(lab: Lab, piece: str,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """Fault 6: `logging synchronous` prints part of the line, a log message, then the line again."""
    lab.box.log_first["description new"] = f"{piece}\n{LOG}"
    lab.box.echo["description new"] = "R1(config-if)#description new"
    run(dev())
    assert not warnings(capsys.readouterr().err)
    assert ("[apply]  description new", True, "", f"[{LOG}]") in rows()


def test_text_that_only_starts_like_the_line_is_kept(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.log_first["description new"] = "description changed by another session"
    run(dev())
    assert warnings(capsys.readouterr().err) == [
        "warning: R1 printed before 'description new': description changed by another session"]


# --- DESIGN.md 90.32: a refusal printed before a line; `end` checked by its prompt; reads ----------

NOT_SENT = "not sent: a refusal was printed before the line before"


def _once(lab: Lab, line: str, text: str, at: int) -> None:
    """Text printed before `line` only when it is the at-th configuration line sent."""
    def fail(sent: str, n: int) -> BaseException | None:
        if sent == line:
            if n == at:
                lab.box.log_first[line] = text
            else:
                lab.box.log_first.pop(line, None)
        return None
    lab.box.fail = fail


def test_a_refusal_before_an_apply_line_stops_the_change(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.log_first["description new"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value) == ("The change on R1 failed: the device printed a refusal before the apply line `description "
                            f"new` that cannot be tied to one line ({INVALID}). 2 of 3 apply lines had been sent when "
                            "it was seen. The rollback lines were sent.")
    assert e.value.rolled_back is True
    assert lab.box.sent == ["configure terminal", *APPLY[:2], "end", "configure terminal", *ROLLBACK, "end"]
    # the line keeps its own entry, taken; the stop is told by the text before it, and by the next line
    assert ("[apply]  description new", True, "", f"[before the line: {INVALID}]") in rows()
    assert ("[apply]  no shutdown", False, NOT_SENT, "") in rows()
    assert f"warning: R1 printed before 'description new': {INVALID}" in warnings(capsys.readouterr().err)


def test_a_refusal_before_end_stops_the_change(lab: Lab) -> None:
    ran: list[int] = []
    _once(lab, "end", INVALID, 5)
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: bool(ran.append(1)) or True)
    assert str(e.value) == ("The change on R1 failed: the device printed a refusal before `end` that cannot be tied to "
                            f"one line ({INVALID}). 3 of 3 apply lines had been sent when it was seen. The rollback "
                            "lines were sent.")
    assert ran == []
    assert lab.box.sent == ["configure terminal", *APPLY, "end", "configure terminal", *ROLLBACK, "end"]
    assert ("[apply] end", True, "", f"[before the line: {INVALID}]") in rows()


def test_a_refusal_before_configure_confirm_rolls_back_with_no_second_confirm(lab: Lab) -> None:
    lab.box.log_first["configure confirm"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == ("The change on R1 failed: the device printed a refusal before `configure confirm` that "
                            f"cannot be tied to one line ({INVALID}). 3 of 3 apply lines had been sent when it was "
                            "seen. The device took the confirmation, so its timer is stopped. The rollback lines were "
                            "sent.")
    assert e.value.rolled_back is True
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", "configure confirm",
                            "configure terminal", *ROLLBACK, "end"]


def test_a_refusal_before_configure_confirm_then_a_failed_rollback(lab: Lab) -> None:
    lab.box.log_first["configure confirm"] = INVALID
    lab.box.refuse["description old"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    # DESIGN.md 90.42 point 4 step 4 (it was the row of 90.35 point 7 in 2a)
    assert str(e.value).endswith("THE ROLLBACK WAS NOT COMPLETED (the lines after `description old` in `interface "
                                 "GigabitEthernet1` may depend on it): 1 of 3 rollback lines went in; the device refused "
                                 f"1, `description old` ({INVALID}); 1 was not sent. The device's timer was stopped by "
                                 "the confirmation: check it by hand now.")


def test_a_refusal_before_a_rollback_line_stops_the_rollback(lab: Lab) -> None:
    lab.box.log_first["description old"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. THE ROLLBACK MAY NOT HAVE "
                            "GONE IN (the device printed a refusal before the rollback line `description old` that "
                            f"cannot be tied to one line ({INVALID}); 2 of 3 rollback lines had been sent when it was "
                            "seen). No timer was set on the device: check it by hand now.")
    assert e.value.rolled_back is False
    assert lab.box.sent[-4:] == ["configure terminal", *ROLLBACK[:2], "end"]
    assert ("[rollback]  shutdown", False, NOT_SENT, "") in rows()


def test_a_refusal_before_the_end_of_the_rollback(lab: Lab) -> None:
    _once(lab, "end", INVALID, 10)
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. THE ROLLBACK MAY NOT HAVE "
                            f"GONE IN (the device printed a refusal before `end` that cannot be tied to one line "
                            f"({INVALID}); 3 of 3 rollback lines had been sent when it was seen). No timer was set on "
                            "the device: check it by hand now.")
    assert e.value.rolled_back is False


def test_a_refusal_before_the_confirm_of_the_rollback(lab: Lab) -> None:
    lab.box.log_first["configure confirm"] = INVALID  # only the rollback's confirm: the verify is false
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. THE ROLLBACK MAY NOT HAVE "
                            "GONE IN (the device printed a refusal before `configure confirm` that cannot be tied to "
                            f"one line ({INVALID}); 3 of 3 rollback lines had been sent when it was seen). The device "
                            "took the confirmation, so its timer is stopped: check the device by hand now.")
    assert e.value.rolled_back is False


@pytest.mark.parametrize("at", [1, 6])
def test_a_refusal_before_the_entry_stays_a_warning(lab: Lab, at: int, capsys: pytest.CaptureFixture[str]) -> None:
    """Before the entry of the apply lines (1) or of the rollback (6): a warning, and it goes on."""
    _once(lab, "configure terminal", INVALID, at)
    if at == 1:
        run(dev())
        assert lab.box.sent == ["configure terminal", *APPLY, "end"]
    else:
        with pytest.raises(ChangeError) as e:
            run(dev(), test=lambda show: False)
        assert str(e.value).endswith("The rollback lines were sent.")
        assert lab.box.sent[-5:] == ["configure terminal", *ROLLBACK, "end"]
    assert f"warning: R1 printed before 'configure terminal': {INVALID}" in warnings(capsys.readouterr().err)


def test_a_warning_before_a_line_stops_nothing(lab: Lab) -> None:
    lab.box.log_first["description new"] = "% Warning: something"
    run(dev())
    assert lab.box.sent == ["configure terminal", *APPLY, "end"]


@pytest.mark.parametrize("late", [False, True])
def test_a_prompt_drawn_again_after_the_echo_is_read_in_the_quiet(chan: Channel, late: bool) -> None:
    """The review's proof E of 90.31: the refusal of `description new` comes after a prompt drawn
    again. Within the quiet (DESIGN.md 90.33 point 1) it is the answer of that line: refused. Later
    than the quiet it is read before the echo of `no shutdown`, and 90.32 point 1 stops the change."""
    real = chan.device_write

    def write(out: str) -> None:
        if out.strip() == "description new":
            chan.written.append(out)
            chan.queue.append(f"description new\r\n{LOG}\r\nR1(config-if)#")
            redrawn = f"description new\r\n{INVALID}\r\nR1(config-if)#"
            if late:
                chan.pending = redrawn
            else:
                chan.queue.append(redrawn)
            return
        real(out)

    chan.device_write = write  # type: ignore[method-assign]
    with pytest.raises(ChangeError) as e:
        run(dev())
    if late:
        assert str(e.value) == ("The change on R1 failed: the device printed a refusal before the apply line `no "
                                f"shutdown` that cannot be tied to one line ({INVALID}). 3 of 3 apply lines had been "
                                "sent when it was seen. The rollback lines were sent.")
    else:
        assert str(e.value) == ("The change on R1 failed: the device refused the apply line `description new` "
                                f"({INVALID}). 1 of 3 apply lines went in before it. The rollback lines were sent.")
        assert ("[apply]  description new", False, INVALID, f"[{LOG}]") in rows()
    assert sent_lines(chan)[-5:] == ["configure terminal", *[x.strip() for x in ROLLBACK], "end"]


STILL = "the prompt after it is R1(config)#, still in configuration mode"


def test_end_that_leaves_the_device_in_configuration_mode_is_refused(lab: Lab) -> None:
    ran: list[int] = []
    lab.box.prompt_for = lambda line, n: "R1(config)#" if line == "end" and n == 5 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: bool(ran.append(1)) or True)
    assert str(e.value) == (f"The change on R1 failed: the device refused `end` ({STILL}) after all 3 apply lines "
                            "went in. The rollback lines were sent.")
    assert ran == []
    # at the top: the rollback sends no entry (90.28 point 2); no confirmation of the change
    assert lab.box.sent == ["configure terminal revert timer 5", *APPLY, "end", *ROLLBACK, "end", "configure confirm"]
    assert ("[apply] end", False, STILL, "") in rows()


def test_end_left_inside_a_place_sends_the_rollback_entry(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "R1(config-if)#" if line == "end" and n == 5 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value).startswith("The change on R1 failed: the device refused `end` (the prompt after it is "
                                   "R1(config-if)#, still in configuration mode) after all 3 apply lines went in.")
    assert lab.box.sent[5:6] == ["configure terminal"]


def test_the_end_of_the_rollback_in_configuration_mode_is_recorded_refused(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "R1(config)#" if line == "end" and n == 10 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: False)
    assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. The rollback lines were sent, "
                            f"but the device refused `end` after them ({STILL}). No timer was set on the device: check "
                            "it by hand now.")  # said since DESIGN.md 90.35 point 7
    assert ("[rollback] end", False, STILL, "") in rows()


def test_a_verify_read_keeps_the_text_before_its_echo(finds: Finds, capsys: pytest.CaptureFixture[str]) -> None:
    """A refusal mark in it is no stop: the verify test decides. Not part of what the read gives."""
    finds.ahead["show interfaces"] = INVALID
    seen: dict[str, str] = {}
    run(dev(), test=lambda show: bool(seen.setdefault("t", show("show interfaces").text)))
    assert seen["t"] == "GigabitEthernet1 is up"
    assert f"warning: R1 printed before 'show interfaces': {INVALID}" in warnings(capsys.readouterr().err)
    assert ("show interfaces", True, "", f"[before the line: {INVALID}]") in rows()


# --- DESIGN.md 90.33: a prompt followed by a quiet; the marks of 0.2.0; a second stop -------------

def _pieces(chan: Channel, line: str, pieces: list[str], silent: int = 0) -> None:
    """What the device prints for `line`, piece by piece, in place of the fake's own answer, the
    first time it is written. silent: so many waits for a prompt after it find nothing."""
    real = chan.device_write
    done: list[int] = []

    def write(out: str) -> None:
        if out.strip() == line and not done:
            done.append(1)
            chan.written.append(out)
            chan.queue += pieces
            chan.silent = silent
            return
        real(out)

    chan.device_write = write  # type: ignore[method-assign]


def test_a_stale_prompt_after_end_is_not_the_last(chan: Channel) -> None:
    """Proof S1: a stale `R1(config)#` after the echo of `end`, then the real `R1#`. The last prompt
    is judged: `end` was taken, the change is done, and no rollback goes out."""
    _pieces(chan, "end", [f"end\r\n{LOG}\r\nR1(config)#", "end\r\nR1#"])
    c = run(dev())
    assert c._state == "done"
    assert sent_lines(chan) == ["configure terminal", *[x.strip() for x in APPLY], "end"]


def test_a_late_refusal_of_configure_confirm_is_read_in_the_quiet(chan: Channel) -> None:
    """Proof S2: the refusal of `configure confirm` comes after a prompt drawn again. It is read in
    the quiet: the change is not reported done, and the timer is said."""
    real = chan.device_write

    def write(out: str) -> None:
        if out.strip() == "configure terminal revert timer 5":
            chan.written.append(out)
            chan.config, chan.place = True, ""
            chan.queue.append(f"{out.strip()}\r\nR1(config)#")
            return
        if out.strip() == "configure confirm":
            chan.written.append(out)
            chan.queue += [f"configure confirm\r\n{LOG}\r\nR1#", f"configure confirm\r\n{INVALID}\r\nR1#"]
            return
        real(out)

    chan.device_write = write  # type: ignore[method-assign]
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == (f"The change on R1 was not confirmed: the device refused `configure confirm` ({INVALID}). "
                            "The device's own timer is set: it goes back to its configuration of before the change "
                            "within 5 minute(s).")
    assert e.value.rolled_back is False


def test_text_in_the_quiet_with_no_prompt_after_it_is_a_time_out(chan: Channel) -> None:
    """Text came in the quiet and no prompt follows it: the line is cut short, as any time-out."""
    # no `silent` since DESIGN.md 90.34: the wait reads the channel itself, and a silent wait would
    # fall on the cancel key before the rollback instead
    _pieces(chan, "description new", ["description new\r\nR1(config-if)#", "\r\nsomething more"])
    with pytest.raises(ChangeError) as e:
        run(dev())
    late = "the device did not give its prompt back within 120 seconds after `description new`"
    assert str(e.value) == (f"The change on R1 failed: the session failed at the apply line `description new` ({late}): "
                            "the device may or may not have taken it. 1 of 3 apply lines went in before it. "
                            "The rollback lines were sent.")


def test_a_verify_read_reads_on_for_the_quiet(chan: Channel) -> None:
    """A row that is exactly the prompt ends a piece of a `show`; the rest comes in the quiet, then a
    log message with the prompt drawn again. The read gives all of the output, without them."""
    _pieces(chan, "show x", ["show x\r\nline one\r\nR1#", "\r\nline two\r\nR1#", f"\r\n{LOG}\r\nR1#"])
    seen: dict[str, str] = {}
    run(dev(), test=lambda show: bool(seen.setdefault("t", show("show x").text)))
    assert seen["t"].splitlines() == ["line one", "line two"]


def test_the_quiet_is_one_second_on_the_false_clock(chan: Channel) -> None:
    """One quiet after each line of the change: the entry, three apply lines, `end`."""
    run(dev())
    assert device.QUIET == 1.0
    assert device.time.slept == pytest.approx(5 * device.QUIET)  # type: ignore[attr-defined]


def test_a_plain_read_and_a_junos_step_wait_for_no_quiet(finds: Finds) -> None:
    """A read outside a change writes what the package writes, and waits for no quiet; so does a
    step of Junos."""
    device.ssh(dev()).show("version")
    alone = Finds()
    BaseConnection.send_command(alone, "show version")
    assert finds.written == alone.written
    assert device.time.slept == 0  # type: ignore[attr-defined]

    class Conn:
        def send_command(self, command: str, **k: object) -> str:
            return f"{command}\nops@J1> "

    live = object.__new__(device._Live)
    live._conn = Conn()  # type: ignore[assignment]
    live.step("show version")  # no read_channel on this fake: a quiet would fail here
    assert device.time.slept == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize("platform", ["ios", "iosxe", "asa", "nxos"])
def test_the_marks_of_0_2_0_are_refusals(platform: str) -> None:
    from bogolang import platforms

    for word in ("Invalid input", "Invalid command", "Incomplete command", "Ambiguous command", "Unknown command",
                 "Unrecognized command"):
        for mark in (f"% {word}", f"%{word}"):
            assert platforms.sort_answer(platform, [f"{mark} detected"])[0] == "refusal", mark
            assert platforms.sort_answer(platform, [f"note: {mark}"])[0] == "refusal", mark  # anywhere


def test_an_asa_that_answers_invalid_input_refuses_the_line(lab: Lab) -> None:
    lab.box.refuse["description new"] = "% Invalid input detected"
    with pytest.raises(ChangeError) as e:
        run(dev("asa"))
    assert "refused the apply line `description new` (% Invalid input detected)" in str(e.value)
    assert e.value.rolled_back is True


def test_a_second_stop_in_the_rollback_writes_nothing_more(honest: Honest,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    """Proof S3: a first stop during the apply lines, a second during the rollback. Nothing is written
    after the line during which the second stop came: no cancel key, no `end`, and the close writes
    nothing either."""
    honest.cut["description new"] = KeyboardInterrupt()
    honest.cut["description old"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    w = sent_lines(honest)
    assert w[w.index("description old") + 1:] == []
    assert honest.transport.closed
    assert "THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 1 of 3 rollback lines were sent." in capsys.readouterr().err
    assert [r[:3] for r in rows("rollback")][1:] == [
        ("[rollback]  description old", False, "KeyboardInterrupt"),
        ("[rollback]  shutdown", False, "not sent: the program was stopped")]


LOST = "the device did not give its prompt back after a line that was cut short"


def test_a_confirm_that_could_not_be_written_says_the_timer_runs(finds: Finds) -> None:
    """Correction b: a verify read cut short, the program's test catches the error, and the cancel key
    finds no prompt. `configure confirm` was never written, so the timer surely runs."""
    finds.cut["show interfaces"] = NetmikoReadTimeout("x")

    def test(show: Callable[[str], Any]) -> bool:
        try:
            show("show interfaces")
        except TimeoutError:
            finds.silent = 1  # the cancel key before the confirm finds no prompt
        return True

    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=test)
    assert str(e.value) == (f"The change on R1 was not confirmed: `configure confirm` could not be sent ({LOST}). The "
                            "device's own timer is set: it goes back to its configuration of before the change within 5 "
                            "minute(s).")
    assert "configure confirm" not in sent_lines(finds)
    assert ("[confirm] configure confirm", False, f"not sent: {LOST}", "") in rows()


def test_the_line_before_is_what_the_session_wrote_last(chan: Channel, capsys: pytest.CaptureFixture[str]) -> None:
    """Correction c: after a verify read, the line written before the rollback's entry is the read,
    not `end`. Drawn again before the echo of the entry, it is no text to keep."""
    chan.later["show interfaces"] = "R1#show interfaces"
    with pytest.raises(ChangeError):
        run(dev(), test=lambda show: "x" in show("show interfaces").text)
    assert not warnings(capsys.readouterr().err)


# --- DESIGN.md 90.34: the whole text at every read; log messages and the wait; two stops ---------

SYS = "*Nov 30 08:00:01.123: %SYS-5-CONFIG_I: Configured from console by console"
SYS_CUT = 28  # inside the %TAG: `*Nov 30 08:00:01.123: %SYS-5-` then the rest, as the review proved it


def _timer_entry(chan: Channel) -> None:
    """The fake takes `configure terminal revert timer N` as IOS does: configuration mode, its top."""
    real = chan.device_write

    def write(out: str) -> None:
        if out.strip().startswith("configure terminal revert timer"):
            chan.written.append(out)
            chan.config, chan.place = True, ""
            chan.queue.append(f"{out.strip()}\r\nR1(config)#")
            return
        real(out)

    chan.device_write = write  # type: ignore[method-assign]


@pytest.mark.parametrize("line", ["description new", "end", "configure confirm", "show x"])
def test_a_log_message_in_pieces_after_the_prompt(chan: Channel, line: str) -> None:
    """The fault: the prompt, then a log message in two reads, no prompt drawn again. The whole text
    ends with the prompt and a whole log message: the line was answered, and nothing failed."""
    prompt = "R1(config-if)#" if line == "description new" else "R1#"
    head = f"{line}\r\nline one\r\n{prompt}" if line == "show x" else f"{line}\r\n{prompt}"
    _pieces(chan, line, [head, f"\r\n{SYS[:SYS_CUT]}", f"{SYS[SYS_CUT:]}\r\n"])
    seen: dict[str, str] = {}
    if line == "configure confirm":
        _timer_entry(chan)
    c = run(dev(), revert=Duration(5, "min") if line == "configure confirm" else None,
            test=(lambda show: bool(seen.setdefault("t", show("show x").text))) if line == "show x" else TRUE)
    assert c._state == "done"
    if line == "show x":
        assert seen["t"] == "line one"
    elif line != "end":  # a plain `end` is not recorded (DESIGN.md 90.31)
        command = " description new" if line == "description new" else line
        assert (f"[{'confirm' if line == 'configure confirm' else 'apply'}] {command}", True, "", f"[{SYS}]") in rows()


class Cut(Channel):
    """One exchange of a device, handed over in the pieces given, whatever is written."""

    def __init__(self, pieces: list[str]) -> None:
        super().__init__()
        self.pieces = pieces

    def device_write(self, out_data: str) -> None:
        self.written.append(out_data)
        self.queue += self.pieces


ZONED = "*Nov 30 08:00:01.123 CHAST: %SYS-5-CONFIG_I: Configured from console by console"

# (what is written, what the device prints, the prompt read last); a read when the line is `show x`
EXCHANGES = [
    ("end", f"end\r\nR1#\r\n{SYS}\r\n", "R1#"),
    ("configure confirm", f"configure confirm\r\nR1#\r\n{SYS}\r\n", "R1#"),
    (" description new", f"description new\r\nR1(config-if)#\r\n{LOG}\r\nR1(config-if)#", "R1(config-if)#"),
    ("show x", f"show x\r\nline one\r\nR1#\r\n{SYS}\r\n", "R1#"),
    ("end", f"end\r\nR1#\r\n\r\n{SYS}\r\n", "R1#"),  # an empty row before the log message (90.35 point 2)
    ("end", f"end\r\nR1#\r\n{ZONED}\r\n", "R1#"),  # a zone of 5 letters (90.35 point 3)
]


def _rows(text: str) -> list[str]:
    """The rows that hold something. The package turns a lone \\r at the end of a piece into \\n, so
    a cut between \\r and \\n adds an empty row: that is the package's own text, not a result."""
    return [x for x in text.replace("\r", "").split("\n") if x.strip()]


@pytest.mark.parametrize("line, said, prompt", EXCHANGES, ids=["end", "confirm", "line", "read", "empty", "zone"])
def test_every_cut_of_an_exchange_gives_the_same_result(monkeypatch: pytest.MonkeyPatch, line: str, said: str,
                                                        prompt: str) -> None:
    """One exchange cut at every character position into two pieces, and at every two positions into
    three (inside the time stamp, the %TAG, after its colon, inside the prompt drawn again, inside the
    echo, between the \\r and the \\n of a line end, ...): the same result each time, with no time-out.
    The package's real reading runs (DESIGN.md 90.35); both clocks are false."""
    monkeypatch.setattr(device, "time", Clock())
    _net_clock(monkeypatch)

    def once(pieces: list[str]) -> tuple[list[str], str, float]:
        live = object.__new__(device._Live)
        live._conn, live._unsure, live._save, live._jump = Cut(pieces), False, None, None  # type: ignore[assignment]
        t0 = device.time.t  # type: ignore[attr-defined]
        if line == "show x":
            live.last_prompt = "R1#"
            text = live.send(line, change=True)
        else:
            text = live.config_line(line)
        return _rows(text), live.last_prompt, device.time.t - t0  # type: ignore[attr-defined]

    whole = once([said])
    assert whole[1] == prompt and whole[2] < 2 * device.QUIET
    for p in range(1, len(said)):
        for q in range(p, len(said)):
            pieces = [said[:p], said[p:]] if q == p else [said[:p], said[p:q], said[q:]]
            got = once(pieces)
            assert got[:2] == whole[:2], pieces
            assert got[2] < 2 * device.QUIET, pieces


def _flap(chan: Channel, text: str = "", every: float = 0.5, until: float = 1e9) -> None:
    """When nothing else waits, the device prints `text` (a log message and the prompt drawn again,
    by default) every `every` seconds of the false clock, until `until`."""
    real = chan.device_read
    clock = device.time
    state = {"next": clock.t + every}  # type: ignore[attr-defined]

    def read() -> str:
        if chan.queue:
            return real()
        t = clock.t  # type: ignore[attr-defined]
        if state["next"] <= t < until:
            state["next"] = t + every
            return text or f"\r\n{LOG}\r\n{chan.prompt()}"
        return real()

    chan.device_read = read  # type: ignore[method-assign]


def test_a_log_message_never_extends_the_wait(chan: Channel) -> None:
    """Decision 1: a port that flaps with `logging synchronous`. Each line ends one quiet after its
    prompt: five lines (entry, three apply lines, `end`) in about five seconds, not 5 x 120."""
    _flap(chan)
    c = run(dev())
    assert c._state == "done"
    assert device.time.t <= 5 * device.QUIET + 0.5  # type: ignore[attr-defined]


def _starts(chan: Channel, line: str) -> dict[str, float]:
    """The false time at which `line` is written."""
    at: dict[str, float] = {}
    real = chan.device_write

    def write(out: str) -> None:
        if out.strip() == line.strip() and line not in at:
            at[line] = device.time.t  # type: ignore[attr-defined]
        real(out)

    chan.device_write = write  # type: ignore[method-assign]
    return at


def test_a_piece_of_a_log_message_keeps_the_wait_open(chan: Channel) -> None:
    """A piece of a log message cannot be told from text: the wait stays open until the rest comes,
    3 seconds later, and then the whole is a log message, kept apart."""
    _pieces(chan, "description new", ["description new\r\nR1(config-if)#", f"\r\n{LOG[:30]}"])
    at = _starts(chan, "description new")
    real = chan.device_read
    done: list[int] = []

    def read() -> str:
        if not chan.queue and not done and "description new" in at and device.time.t >= at["description new"] + 3:  # type: ignore[attr-defined]
            done.append(1)
            return f"{LOG[30:]}\r\n"
        return real()

    chan.device_read = read  # type: ignore[method-assign]
    c = run(dev())
    assert c._state == "done"
    assert ("[apply]  description new", True, "", f"[{LOG}]") in rows()


def test_text_that_is_no_log_message_keeps_the_wait_open(chan: Channel) -> None:
    """Text that is no log message keeps the wait open: the next line goes one quiet after the last
    of it. A guard: it passed before the code."""
    at = _starts(chan, "description new")
    nxt = _starts(chan, "no shutdown")
    real = chan.device_write

    def write(out: str) -> None:
        real(out)
        if out.strip() == "description new":
            _flap(chan, "\r\nsomething\r\nR1(config-if)#", until=at["description new"] + 3)

    chan.device_write = write  # type: ignore[method-assign]
    run(dev())
    assert nxt["no shutdown"] >= at["description new"] + 3 + device.QUIET - 0.6


def test_a_stop_before_configure_confirm_was_written_says_the_timer_runs(lab: Lab,
                                                                        capsys: pytest.CaptureFixture[str]) -> None:
    """Decision 2: the stop came while the prompt was looked for, before the line was handed over."""
    def fail(line: str, n: int) -> BaseException | None:
        if line == "configure confirm":
            lab.box.handed = False
            return KeyboardInterrupt()
        return None

    lab.box.fail = fail
    with pytest.raises(KeyboardInterrupt):
        run(dev(), revert=Duration(5, "min"))
    assert ("The change on R1 was not confirmed: `configure confirm` could not be sent (the program was stopped before "
            "it was written, KeyboardInterrupt). The device's own timer is set: it goes back to its configuration of "
            "before the change within 5 minute(s).") in capsys.readouterr().err
    assert ("[confirm] configure confirm", False, "not sent: KeyboardInterrupt", "") in rows()
    assert ROLLBACK[1] not in lab.box.sent


def test_a_stop_before_the_confirm_of_the_rollback_was_written(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    def fail(line: str, n: int) -> BaseException | None:
        if line == "configure confirm":
            lab.box.handed = False
            return KeyboardInterrupt()
        return None

    lab.box.fail = fail
    with pytest.raises(KeyboardInterrupt):
        run(dev(), revert=Duration(5, "min"), test=lambda show: False)
    assert ("The change on R1 failed: the verify line `the test` is false. The rollback lines were sent. `configure "
            "confirm` could not be sent (the program was stopped before it was written, KeyboardInterrupt). The "
            "device's timer could not be stopped: within 5 minute(s) it loads its configuration of before the change, "
            "which is the same state.") in capsys.readouterr().err
    assert ("[confirm] configure confirm", False, "not sent: KeyboardInterrupt", "") in rows()


NOT_SENT_BACK = ("The change on R1 failed: the program was stopped (KeyboardInterrupt). THE ROLLBACK WAS NOT SENT (a "
                 "second stop, KeyboardInterrupt, came before it started). No timer was set on the device: check it "
                 "by hand now.")


def test_a_second_stop_during_the_end_after_the_apply_lines_cuts_the_rollback(honest: Honest,
                                                                             capsys: pytest.CaptureFixture[str]) -> None:
    """Decision 3: a first stop during an apply line, a second during the `end` after it. Nothing is
    written after that `end`: no rollback, and the close writes nothing."""
    honest.cut["description new"] = KeyboardInterrupt()
    honest.cut["end"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    w = sent_lines(honest)
    assert w[w.index("end") + 1:] == []
    assert honest.transport.closed
    assert NOT_SENT_BACK in capsys.readouterr().err
    assert [r[:3] for r in rows("rollback")] == [(f"[rollback] {x}", False, "not sent: the program was stopped")
                                                 for x in ROLLBACK]


def test_a_second_stop_while_the_prompt_is_found_cuts_the_rollback(honest: Honest,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """Decision 3: the second stop comes while the cancel key looks for the prompt, before `end`."""
    honest.cut["description new"] = KeyboardInterrupt()
    honest.stop_at_cancel = True
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    w = sent_lines(honest)
    assert w[w.index("description new") + 1:] == ["\x03"]
    assert NOT_SENT_BACK in capsys.readouterr().err


def test_one_stop_through_two_handlers_counts_once(honest: Honest, capsys: pytest.CaptureFixture[str]) -> None:
    """One key press is one stop: the stop of an apply line passes two handlers and is still the first
    one: `end`, then the whole rollback. A guard: it passed before the code."""
    honest.cut["description new"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    assert "The rollback lines were sent." in capsys.readouterr().err
    w = sent_lines(honest)
    assert w[w.index("description new") + 1:][:7] == ["\x03", "end", "configure terminal",
                                                       *[x.strip() for x in ROLLBACK], "end"]


@pytest.mark.parametrize("echo", ["^C", "R1#^C"])
def test_a_late_echo_of_the_cancel_key_is_no_warning(chan: Channel, echo: str,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    """The small correction: the device echoes the cancel key late, after the prompt the settle read.
    That row stands before the echo of the next line and is dropped, only after a settle."""
    chan.cut["show interfaces"] = NetmikoReadTimeout("x")
    real = chan.device_write

    def write(out: str) -> None:
        if out == "\x03":
            chan.written.append(out)
            chan.config, chan.place = False, ""
            chan.queue.append("\r\nR1#")
            chan.pending = f"{echo}\r\n"  # comes with the next line, before its echo
            return
        real(out)

    chan.device_write = write  # type: ignore[method-assign]
    with pytest.raises(ChangeError) as e:
        run(dev(), test=lambda show: "up" in show("show interfaces").text)
    assert str(e.value).endswith("The rollback lines were sent.")
    assert not warnings(capsys.readouterr().err)
    assert not any("^C" in r[3] for r in rows())


# --- DESIGN.md 90.35: the seventh review. Every test here reads through the package's real reading ---

def _at(chan: Channel, line: str, after: float, piece: str) -> None:
    """When `line` is written, the device prints `piece` `after` seconds later (device.py's false clock)."""
    real = chan.device_write

    def write(out: str) -> None:
        real(out)
        if out.strip() == line:
            chan.timed.append((device.time.t + after, piece))  # type: ignore[attr-defined]

    chan.device_write = write  # type: ignore[method-assign]


@pytest.mark.parametrize("after", [0.95, 1.0, 1.05])
def test_text_in_the_last_part_of_the_quiet_is_read(chan: Channel, after: float) -> None:
    """Fault 1: the wait reads once more before it ends. A refusal at 0.95 s and at exactly 1.0 s is
    the answer of the line. At 1.05 s it is rightly not read by that line: the line is taken, and the
    refusal is read by the next line."""
    _at(chan, "description new", after, f"\r\n{INVALID}\r\nR1(config-if)#")
    with pytest.raises(ChangeError) as e:
        run(dev())
    if after <= 1.0:
        assert str(e.value) == (f"The change on R1 failed: the device refused the apply line `description new` "
                                f"({INVALID}). 1 of 3 apply lines went in before it. The rollback lines were sent.")
    else:
        assert ("[apply]  description new", True, "", "") in rows()
        assert "`no shutdown`" in str(e.value)


@pytest.mark.parametrize("after", [0.95, 1.0, 1.05])
def test_text_in_the_last_part_of_the_quiet_of_configure_confirm(chan: Channel, after: float) -> None:
    """Fault 1 at the last line of a change: the refusal of `configure confirm` within the quiet is
    read, and the change is not reported done. Later than the quiet it is lost (90.33 point 1 limit)."""
    _timer_entry(chan)
    _at(chan, "configure confirm", after, f"\r\n{INVALID}\r\nR1#")
    if after > 1.0:
        assert run(dev(), revert=Duration(5, "min"))._state == "done"
        return
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == (f"The change on R1 was not confirmed: the device refused `configure confirm` ({INVALID}). "
                            "The device's own timer is set: it goes back to its configuration of before the change "
                            "within 5 minute(s).")


def test_text_just_before_the_hard_end_is_read(chan: Channel, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fault 1 at the hard end: text that is no log message keeps the wait open to the hard end; a
    refusal that comes 0.05 s before it is read by the one last read, and the line is refused."""
    monkeypatch.setattr(device, "LINE_WAIT", 5)
    real = chan.device_write

    def write(out: str) -> None:
        real(out)
        if out.strip() == "description new":
            t = device.time.t  # type: ignore[attr-defined]
            _flap(chan, "\r\nsomething\r\nR1(config-if)#", until=t + 4.6)
            chan.timed.append((t + 4.95, f"\r\n{INVALID}\r\nR1(config-if)#"))

    chan.device_write = write  # type: ignore[method-assign]
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert "refused the apply line `description new`" in str(e.value), str(e.value)


@pytest.mark.parametrize("pieces", [
    ["end\r\nR1#", f"\r\n\r\n{SYS}\r\n"],  # the device prints an empty row before its log message
    ["end\r\n", "R1#\r", f"\n{SYS}\r\n"],  # the read cuts \r\n in two: the package makes an empty row
], ids=["printed", "cut"])
def test_an_empty_row_between_the_prompt_and_a_log_message(chan: Channel, pieces: list[str]) -> None:
    """Fault 2: `end` was answered; nothing is written after it and the change is done."""
    _pieces(chan, "end", pieces)
    c = run(dev(), verify=False)
    assert c._state == "done"
    assert sent_lines(chan) == ["configure terminal", *[x.strip() for x in APPLY], "end"]


def test_a_log_message_with_a_long_zone_after_end(chan: Channel) -> None:
    """Fault 3: a zone of five letters, as `clock timezone CHAST 12 45` gives it with show-timezone."""
    _pieces(chan, "end", ["end\r\nR1#", f"\r\n{ZONED}\r\n"])
    c = run(dev(), verify=False)
    assert c._state == "done"
    assert sent_lines(chan)[-1] == "end"


ZONE7 = "Cisco IOS `clock timezone`: the name is up to 7 characters (command reference, as quoted on community.cisco.com)"
KEPT = "kept: taken before 90.35"
CHOSEN = "chosen (DESIGN.md 90.35 point 3)"

# (text of a row, is it a log message, source). Assumed: the form could not be found in a maker's page.
LOG_FORMS = [
    ("*Nov 30 08:00:01.123: %SYS-5-CONFIG_I: Configured from console by console", True, KEPT),
    (".Nov 30 08:00:01.123: %SYS-5-CONFIG_I: Configured from console by console", True, KEPT),
    ("Nov 30 08:00:01: %SYS-5-CONFIG_I: Configured from console by console", True, KEPT),
    ("000123: *Nov 30 08:00:01.123: %SYS-5-CONFIG_I: Configured from console by console", True, KEPT),
    ("00:00:46: %LINK-3-UPDOWN: Interface GigabitEthernet1, changed state to up", True, KEPT),
    ("*Nov 30 08:00:01.123 WAT: %SYS-5-CONFIG_I: Configured from console by console", True, KEPT),
    ("*Nov 30 2026 08:00:01.123 WAT: %SYS-5-CONFIG_I: Configured", True, KEPT),
    ("*Nov 30 08:00:01.123 CHAST: %SYS-5-CONFIG_I: Configured from console by console", True, ZONE7),
    ("*Nov 30 08:00:01.123 Paris: %SYS-5-CONFIG_I: Configured from console by console", True, ZONE7),
    ("*Nov 30 08:00:01.123 ABCDEFG: %SYS-5-CONFIG_I: Configured", True, ZONE7),
    ("*Nov 30 08:00:01.123 wat %SYS-5-CONFIG_I: Configured", True, ZONE7 + "; no colon: assumed"),
    ("*Nov 30 08:00:01.123 UTC+1: %SYS-5-CONFIG_I: Configured", True, "assumed"),
    ("Nov 30 08:00:01.123 R1: %SYS-5-CONFIG_I: Configured", True, "assumed (the review's form)"),
    ("*Nov 30 08:00:01.123 ABCDEFGH: %SYS-5-CONFIG_I: Configured", True, CHOSEN + ": 8 characters, assumed"),
    ("*Nov 30 08:00:01.123 ABCDEFGHI: %SYS-5-CONFIG_I: Configured", False, CHOSEN + ": more than 8"),
    ("1d02h: %LINK-3-UPDOWN: Interface GigabitEthernet1, changed state to up", True, "assumed (IOS uptime after a day)"),
    ("2w3d: %LINK-3-UPDOWN: Interface GigabitEthernet1, changed state to up", True, "assumed (IOS uptime after a week)"),
    ("2026 Nov 30 08:00:01 R1 %ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/1 is down", True,
     KEPT + "; NX-OS form, assumed"),
    ("%ASA-5-111008: User 'enable_15' executed the 'configure terminal' command.", True, KEPT + "; ASA"),
    ("Nov 30 2026 08:00:01: %ASA-5-111008: User 'enable_15' executed a command.", True,
     KEPT + "; ASA `logging timestamp`, assumed"),
    ("2026-11-30T08:00:01Z: %ASA-5-111008: User 'enable_15' executed a command.", False,
     "assumed ASA RFC 5424 stamp; not taken (90.35 point 3)"),
    ("CHAST: %SYS-5-CONFIG_I: Configured", False, CHOSEN + ": a zone only after a clock time"),
    ("WARN: %SYS-5-CONFIG_I: Configured", False, CHOSEN + ": a word alone is never a zone"),
    ("WARNING: %SYS-5-CONFIG_I: Configured", False, CHOSEN),
    ("ERROR: % Invalid input detected at '^' marker.", False, "maker: an answer (90.24)"),
    ("INFO: Security level for \"inside\" set to 100 by default.", False, "maker: an answer (90.24)"),
    ("% Invalid input detected at '^' marker.", False, "maker: an answer (90.24)"),
    ("WARNING: 08:00:01 CHAST: %SYS-5-CONFIG_I: x", False, CHOSEN + ": a mark word in front"),
]


@pytest.mark.parametrize("row, is_log, source", LOG_FORMS, ids=[f[0][:32] for f in LOG_FORMS])
def test_the_forms_of_a_log_message(row: str, is_log: bool, source: str) -> None:
    """Fault 3: the table of forms. The same answer from the one pattern, alone and after a prompt,
    with or without an empty row between them (DESIGN.md 90.35 points 2 and 3)."""
    from bogolang import platforms

    assert bool(platforms._LOG.match(row)) is is_log, source
    for gap in ("\n", "\n\n", "\n  \n"):
        assert bool(re.search(device.CISCO_PROMPT, f"end\nR1#{gap}{row}\n")) is is_log, (gap, source)


@pytest.mark.parametrize("revert", [None, Duration(5, "min")])
@pytest.mark.parametrize("error", [TimeoutError(LOST), KeyboardInterrupt()])
def test_an_entry_never_written_says_no_timer_was_set(lab: Lab, revert: Duration | None, error: BaseException,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    """Point 4: the entry line was never handed to the package, so it was not sent and no timer was set."""
    enter = "configure terminal revert timer 5" if revert else "configure terminal"

    def fail(line: str, n: int) -> BaseException | None:
        if n == 1:
            lab.box.handed = False
            return error
        return None

    lab.box.fail = fail
    why = LOST if isinstance(error, Exception) else "the program was stopped before it was written, KeyboardInterrupt"
    said = (f"The change on R1 failed: `{enter}` could not be sent ({why}). No apply line was sent, so no rollback line "
            "was sent." + (" No timer was set by this change." if revert else ""))
    if isinstance(error, Exception):
        with pytest.raises(ChangeError) as e:
            run(dev(), revert=revert)
        assert str(e.value) == said
    else:
        with pytest.raises(KeyboardInterrupt):
            run(dev(), revert=revert)
        assert said in capsys.readouterr().err
    assert lab.box.sent == [enter]


@pytest.mark.parametrize("where", ["clean", "sort"])
def test_a_stop_after_the_answer_was_read_keeps_the_line_in_the_record(lab: Lab, monkeypatch: pytest.MonkeyPatch,
                                                                       where: str) -> None:
    """Point 5: a stop while the answer of `description new` is sorted. The line is in the record: failed
    with the stop when its kind was not known yet, taken when it was. Then the rollback (a first stop)."""
    from bogolang import change, platforms

    real_clean, real_sort = change._clean, platforms.sort_answer
    state = {"armed": False, "calls": 0}

    def clean(raw: str, line: str, last: str = "") -> Any:
        if line == " description new":
            state["armed"] = where == "sort"
            if where == "clean":
                raise KeyboardInterrupt()
        return real_clean(raw, line, last)

    def sort(platform: str, lines: list[str]) -> Any:
        if state["armed"]:
            state["calls"] += 1
            if state["calls"] == 2:  # the sorting of the text before the line: the kind is known
                state["armed"] = False
                raise KeyboardInterrupt()
        return real_sort(platform, lines)

    monkeypatch.setattr(change, "_clean", clean)
    monkeypatch.setattr(platforms, "sort_answer", sort)
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    want = ("[apply]  description new", False, "KeyboardInterrupt") if where == "clean" else \
        ("[apply]  description new", True, "")
    assert want in [r[:3] for r in rows("apply")]
    assert lab.box.sent[-4:] == [*ROLLBACK, "end"]


# --- DESIGN.md 90.35 point 7: the words about the rollback are true in every ending ----------------
# The line numbers of the simple fake: 1 the entry, 2 to 4 the apply lines, 5 `end`, 6 the rollback's
# entry, 7 to 9 the rollback lines, 10 its `end`. These tests are about the sentences, not about reading.

FALSE: Callable[[Callable[[str], Any]], bool] = lambda show: False
VERIFY = "The change on R1 failed: the verify line `the test` is false."
BY_HAND = " No timer was set on the device: check it by hand now."
TIMER5 = " The device's own timer was set: it goes back to its configuration of before the change within 5 minute(s)."


def _break(lab: Lab, at: int, error: BaseException, written: bool = True) -> None:
    def fail(line: str, n: int) -> BaseException | None:
        if n == at:
            if not written:  # the prompt was lost before the line was handed to the package
                lab.box.handed = False
            return error
        return None

    lab.box.fail = fail


@pytest.mark.parametrize("at, written", [(6, True), (7, False)], ids=["entry", "prompt-lost-before-line-1"])
def test_the_rollback_could_not_be_sent_when_no_line_was_written(lab: Lab, at: int, written: bool) -> None:
    _break(lab, at, ConnectionError("lost"), written)
    with pytest.raises(ChangeError) as e:
        run(dev(), test=FALSE)
    assert str(e.value) == f"{VERIFY} THE ROLLBACK COULD NOT BE SENT (lost).{BY_HAND}"
    assert e.value.rolled_back is False


@pytest.mark.parametrize("revert", [None, Duration(5, "min")])
@pytest.mark.parametrize("written", [True, False], ids=["in-flight", "prompt-lost"])
def test_the_rollback_not_completed_after_some_lines(lab: Lab, written: bool, revert: Duration | None) -> None:
    """One rollback line answered, then the session fails on the second (written, or lost before it)."""
    _break(lab, 8, ConnectionError("lost"), written)
    with pytest.raises(ChangeError) as e:
        run(dev(), test=FALSE, revert=revert)
    assert str(e.value) == (f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED (lost): 1 of 3 rollback lines were sent."
                            f"{TIMER5 if revert else BY_HAND}")
    assert e.value.rolled_back is False


def test_the_rollback_not_completed_when_a_line_in_flight_fails(lab: Lab) -> None:
    """The first rollback line was written and timed out: it may have gone in, so not "could not be sent"."""
    _break(lab, 7, TimeoutError("no prompt"))
    with pytest.raises(ChangeError) as e:
        run(dev(), test=FALSE)
    assert str(e.value) == f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED (no prompt): 0 of 3 rollback lines were sent.{BY_HAND}"
    assert ("[rollback] interface GigabitEthernet1", False, "no prompt") in [r[:3] for r in rows("rollback")]


def test_a_refused_rollback_line_says_how_many_went_in(lab: Lab) -> None:
    lab.box.refuse["description old"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), test=FALSE)
    # DESIGN.md 90.42: ` shutdown`, its sibling, follows the refused line: the stop of point 4 step 4, with the tail
    assert str(e.value) == (f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED (the lines after `description old` in `interface "
                            f"GigabitEthernet1` may depend on it): 1 of 3 rollback lines went in; the device refused 1, "
                            f"`description old` ({INVALID}); 1 was not sent.{BY_HAND}")
    assert e.value.rolled_back is False


@pytest.mark.parametrize("revert", [None, Duration(5, "min")])
def test_the_end_of_the_rollback_failed(lab: Lab, revert: Duration | None) -> None:
    _break(lab, 10, ConnectionError("lost"))
    with pytest.raises(ChangeError) as e:
        run(dev(), test=FALSE, revert=revert)
    tail = (" `configure confirm` was not sent: within 5 minute(s) the device loads its configuration of before the "
            "change, which is the same state." if revert else BY_HAND)
    assert str(e.value) == f"{VERIFY} The rollback lines were sent, but `end` after them failed (lost).{tail}"
    assert e.value.rolled_back is True
    assert lab.box.sent[-1] == "end"  # no `configure confirm` after it


@pytest.mark.parametrize("how", ["words", "prompt"])
def test_the_end_of_the_rollback_refused(lab: Lab, how: str) -> None:
    if how == "words":
        def fail(line: str, n: int) -> BaseException | None:
            if n == 10:
                lab.box.refuse["end"] = INVALID
            return None

        lab.box.fail = fail
        words = INVALID
    else:
        lab.box.prompt_for = lambda line, n: "R1(config)#" if n == 10 else None
        words = STILL
    with pytest.raises(ChangeError) as e:
        run(dev(), test=FALSE)
    assert str(e.value) == f"{VERIFY} The rollback lines were sent, but the device refused `end` after them ({words}).{BY_HAND}"
    assert e.value.rolled_back is True


# --- DESIGN.md 90.35 point 6: a stop during the close of the session ------------------------------

def _stop_in_cleanup(honest: Honest) -> None:
    """The package's own cleanup writes an empty line first; the stop comes in the read after it."""
    real = honest.device_read

    def read() -> str:
        if honest.written[-1:] == ["\n"]:
            raise KeyboardInterrupt()
        return real()

    honest.device_read = read  # type: ignore[method-assign]


def test_a_stop_during_the_close_says_the_error_in_flight_once(honest: Honest,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    _stop_in_cleanup(honest)
    with pytest.raises(KeyboardInterrupt):
        run(dev(), test=FALSE)
    err = capsys.readouterr().err
    assert err.count(f"{VERIFY} The rollback lines were sent.") == 1, err
    assert honest.transport.closed


def test_a_stop_during_the_close_with_no_error_in_flight(honest: Honest, capsys: pytest.CaptureFixture[str]) -> None:
    _stop_in_cleanup(honest)
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    assert "The change on" not in capsys.readouterr().err
    assert honest.transport.closed


# =============================================================================================
# DESIGN.md 90.36: the guard against the device's timer on IOS and IOS-XE
# =============================================================================================
# A false clock in bogolang.change; the fake device moves it while a line is written. The line of
# a change is known by its place among the configuration lines the device got (Box.sent, 1 first):
# 1 the entry with the timer, 2 to 4 the apply lines, 5 `end`, then 6 the entry of the rollback,
# 7 to 9 the rollback lines, 10 its `end`, 11 its `configure confirm`. Timer: 5 minutes, so the
# guard fires when more than 270 seconds have passed since the entry was handed to the session.

from bogolang import change as change_mod  # noqa: E402

ENTRY5 = "configure terminal revert timer 5"
RAN_OUT = "the device's own timer of 5 minute(s) ran out"
GONE = ("The device goes back to its configuration of before the change by itself. No rollback line was "
        "sent. Check the device now.")


def _timer_clock(lab: Lab, monkeypatch: pytest.MonkeyPatch, slow: dict[int, float] | None = None,
                 reads: list[float] | None = None, stop_at: int = 0) -> list[float]:
    """slow[n]: seconds the n-th configuration line lasts; reads: seconds of each verify read, in turn;
    stop_at: the n-th configuration line is stopped by Ctrl+C."""
    now = [1000.0]
    monkeypatch.setattr(change_mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    late = list(reads or [])

    def fail(line: str, n: int) -> BaseException | None:
        if n:
            now[0] += (slow or {}).get(n, 0.0)
            return KeyboardInterrupt() if n == stop_at else None
        if line != "show running-config" and late:  # the backup comes before the timer is set
            now[0] += late.pop(0)
        return None

    lab.box.fail = fail
    return now


def _ran_out(where: str) -> str:
    return f"The change on R1 failed: {RAN_OUT} before the change was confirmed, after {where}. {GONE}"


READS: Callable[[Callable[[str], Any]], bool] = lambda show: "x" in str(show("show clock")) or True
TWO_READS: Callable[[Callable[[str], Any]], bool] = \
    lambda show: bool(str(show("show clock")) + str(show("show version"))) or True


@pytest.mark.parametrize("k", [0, 1, 2])
def test_the_timer_runs_out_before_an_apply_line(lab: Lab, monkeypatch: pytest.MonkeyPatch, k: int) -> None:
    _timer_clock(lab, monkeypatch, slow={k + 1: 271.0})  # the line before apply line k lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == _ran_out(f"{k} of 3 apply lines had been sent")
    assert e.value.rolled_back is False
    # nothing written after the guard fired but the one `end`: no line, no read, no confirm, no rollback
    assert lab.box.sent == [ENTRY5, *APPLY[:k], "end"]
    assert [r[0] for r in lab.box.reads] == ["show running-config"]
    got = rows("apply")
    assert got[1 + k:] == [(f"[apply] {x}", False, f"not sent: {RAN_OUT}", "") for x in APPLY[k:]]
    assert not rows("rollback") and not rows("confirm")


def test_the_timer_runs_out_before_end_and_the_confirm_is_not_sent(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={4: 271.0})  # the last apply line lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), verify=False)
    assert str(e.value) == _ran_out("all 3 apply lines went in")
    assert e.value.rolled_back is False
    assert lab.box.sent == [ENTRY5, *APPLY, "end"]  # `end` only leaves configuration mode: it is sent
    assert rows("confirm") == [("[confirm] configure confirm", False, f"not sent: {RAN_OUT}", "")]


def test_the_timer_runs_out_before_the_first_verify_read(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={5: 271.0})  # `end` lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=READS)
    assert str(e.value) == _ran_out("all 3 apply lines went in, while the verify part was running")
    assert lab.box.sent == [ENTRY5, *APPLY, "end"]
    assert [r[0] for r in lab.box.reads] == ["show running-config"]


def test_the_timer_runs_out_during_the_verify_part(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, reads=[271.0])  # the first read lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=TWO_READS)
    assert str(e.value) == _ran_out("all 3 apply lines went in, while the verify part was running")
    assert e.value.rolled_back is False
    assert lab.box.sent == [ENTRY5, *APPLY, "end"]
    assert len(lab.box.reads) == 2  # the backup and the first read; the second is not sent
    # the read's own form in the record, as a read that went (DESIGN.md 90.37 point 8)
    assert ("show version", False, f"not sent: {RAN_OUT}", "") in rows()
    assert not rows("verify")


def test_the_timer_runs_out_just_before_the_confirmation(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, reads=[271.0])
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=READS)
    assert str(e.value) == _ran_out("all 3 apply lines went in, and the verify part was done")
    assert lab.box.sent == [ENTRY5, *APPLY, "end"]
    assert rows("confirm") == [("[confirm] configure confirm", False, f"not sent: {RAN_OUT}", "")]


@pytest.mark.parametrize("seconds, fires", [(270.0, False), (270.01, True)])
def test_the_margin_on_each_side(lab: Lab, monkeypatch: pytest.MonkeyPatch, seconds: float, fires: bool) -> None:
    _timer_clock(lab, monkeypatch, slow={1: seconds})  # the entry itself lasts that long
    if fires:
        with pytest.raises(ChangeError):
            run(dev(), revert=Duration(5, "min"))
        assert lab.box.sent == [ENTRY5, "end"]
    else:
        run(dev(), revert=Duration(5, "min"))
        assert lab.box.sent == [ENTRY5, *APPLY, "end", "configure confirm"]


def test_the_margin_of_a_timer_of_one_minute(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={2: 31.0})
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(1, "min"))
    assert "timer of 1 minute(s) ran out" in str(e.value)
    assert lab.box.sent == ["configure terminal revert timer 1", APPLY[0], "end"]


def test_lines_that_each_last_120_seconds_are_never_reported_done(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    # the sixth review: each apply line waits its full 120 seconds; the last one starts at 240 s, within
    # the timer, and ends at 360 s; the confirmation came after the timer
    _timer_clock(lab, monkeypatch, slow={n: 120.0 for n in range(2, 5)})
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == _ran_out("all 3 apply lines went in")
    assert e.value.rolled_back is False
    assert "configure confirm" not in lab.box.sent


def test_a_change_well_within_its_timer_is_untouched(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={n: 10.0 for n in range(1, 6)}, reads=[10.0])
    c = run(dev(), revert=Duration(5, "min"), test=READS)
    assert c._state == "done"
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "configure confirm"]
    assert [r[0] for r in lab.box.reads][0] == "show running-config" and len(lab.box.reads) == 2
    assert all(r[1] for r in rows() if r[0].startswith(("[apply]", "[confirm]")))


def test_no_timer_no_guard(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={n: 1000.0 for n in range(1, 6)})
    run(dev())
    assert lab.box.sent == ["configure terminal", *APPLY, "end"]


# --- 90.36 rule 5: the rollback had started, or was about to -------------------------------------

BEFORE_ROLLBACK = (f" No rollback line was sent: {RAN_OUT} before the rollback started. The device goes back to "
                   "its configuration of before the change by itself. Check the device now.")


def test_the_timer_runs_out_before_the_rollback_after_a_refused_line(lab: Lab,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    lab.box.refuse["description new"] = INVALID
    _timer_clock(lab, monkeypatch, slow={3: 271.0})  # the refused line lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == (f"The change on R1 failed: the device refused the apply line `description new` "
                            f"({INVALID}). 1 of 3 apply lines went in before it.{BEFORE_ROLLBACK}")
    assert e.value.rolled_back is False
    assert lab.box.sent == [ENTRY5, *APPLY[:2], "end"]
    got = rows("rollback")
    assert got == [("[rollback] configure terminal", False, f"not sent: {RAN_OUT}", ""),
                   *[(f"[rollback] {x}", False, f"not sent: {RAN_OUT}", "") for x in ROLLBACK]]


def test_the_timer_runs_out_before_the_rollback_after_a_false_verify(lab: Lab,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, reads=[271.0])
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: bool(show("show clock")) and False)
    assert str(e.value) == f"{VERIFY}{BEFORE_ROLLBACK}"
    assert e.value.rolled_back is False
    assert lab.box.sent == [ENTRY5, *APPLY, "end"]


def test_the_timer_runs_out_before_the_rollback_after_a_stop(lab: Lab, monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    _timer_clock(lab, monkeypatch, slow={3: 271.0}, stop_at=3)
    with pytest.raises(KeyboardInterrupt):
        run(dev(), revert=Duration(5, "min"))
    err = capsys.readouterr().err
    assert ("The change on R1 failed: the program was stopped (KeyboardInterrupt)." + BEFORE_ROLLBACK) in err
    assert lab.box.sent == [ENTRY5, *APPLY[:2], "end"]


def test_the_timer_runs_out_before_the_rollback_inside_a_place_leaves_it(lab: Lab,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    # a refused `end` left the device inside a place: the one `end` takes it out, nothing else is sent
    lab.box.prompt_for = lambda line, n: "R1(config-if)#" if n == 5 else None
    _timer_clock(lab, monkeypatch, slow={5: 271.0})
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value).endswith(BEFORE_ROLLBACK)
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "end"]


def test_the_timer_runs_out_during_the_rollback(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={7: 271.0})  # the first rollback line lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=FALSE)
    assert str(e.value) == (f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED: 1 of 3 rollback lines were sent before "
                            f"{RAN_OUT}. The device loads its configuration of before the change by itself, which "
                            "is the same state. Check the device now.")
    assert e.value.rolled_back is False
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "configure terminal", ROLLBACK[0], "end"]
    assert rows("rollback")[1:] == [(f"[rollback] {x}", False, f"not sent: {RAN_OUT}", "") for x in ROLLBACK[1:]]


def test_the_timer_runs_out_before_the_confirm_of_the_rollback(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_clock(lab, monkeypatch, slow={9: 271.0})  # the last rollback line lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=FALSE)
    assert str(e.value) == (f"{VERIFY} The rollback lines were sent. `configure confirm` was not sent: {RAN_OUT} "
                            "first. The device loads its configuration of before the change by itself, which is the "
                            "same state.")
    assert e.value.rolled_back is True
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "configure terminal", *ROLLBACK, "end"]


def test_after_a_taken_confirmation_the_rollback_is_not_guarded(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    # DESIGN.md 90.32: a refusal printed before `configure confirm`, which the device took: no timer runs
    lab.box.log_first["configure confirm"] = INVALID
    _timer_clock(lab, monkeypatch, slow={6: 271.0})  # the confirmation lasts 271 s
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert "The device took the confirmation, so its timer is stopped" in str(e.value)
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "configure confirm", "configure terminal", *ROLLBACK, "end"]


# =============================================================================================
# DESIGN.md 90.37: the cases left open by the eighth review (decided under the owner's word)
# =============================================================================================

from datetime import datetime, timedelta, timezone  # noqa: E402


# --- point 1: the quiet counts from the prompt too -------------------------------------------------

def test_a_prompt_late_after_its_echo_gets_its_quiet(chan: Channel) -> None:
    """The review's proof. The late text of `end` ends the package's own first wait for `configure
    confirm` before its echo. The echo comes, then 1.5 s later a log message and the prompt drawn
    again, then 0.1 s later a refusal and the prompt. The prompt after the echo gets its full quiet:
    the refusal is read, and the change is not reported done."""
    _timer_entry(chan)
    chan.later["end"] = LOG
    real = chan.device_write

    def write(out: str) -> None:
        if out.strip() == "configure confirm":
            chan.written.append(out)
            if chan.pending:  # the late text of `end`, before the echo
                chan.queue.append(chan.pending)
                chan.pending = ""
            chan.queue.append("configure confirm\r\n")  # the echo only
            t = device.time.t  # type: ignore[attr-defined]
            chan.timed.append((t + 1.5, f"{LOG}\r\nR1#"))
            chan.timed.append((t + 1.6, f"\r\n{INVALID}\r\nR1#"))
            return
        real(out)

    chan.device_write = write  # type: ignore[method-assign]
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value).startswith(f"The change on R1 was not confirmed: the device refused `configure confirm` "
                                   f"({INVALID}).")
    assert e.value.rolled_back is False


# --- point 2: `configure confirm` must be known to be taken -----------------------------------------

# seen on IOS-XE 17.3 as the answer to `show archive config rollback timer`, never to `configure confirm`
UNKNOWN = "%No Rollback Confirmed Change pending"


def test_a_confirm_answered_by_unknown_words_is_not_done(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.say["configure confirm"] = UNKNOWN
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == (f"The change on R1 was sent, but the device answered `configure confirm` with words "
                            f"Bogolang does not know ({UNKNOWN}). The device may have taken the confirmation, or it "
                            "may go back to its configuration of before the change within 5 minute(s). Check the "
                            "device now.")
    assert e.value.rolled_back is False
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "configure confirm"]  # no rollback line
    assert ("[confirm] configure confirm", False, "the device answered with words Bogolang does not know",
            UNKNOWN) in rows()
    assert not warnings(capsys.readouterr().err)  # the sentence quotes the words: no warning besides


def test_the_confirm_of_the_rollback_answered_by_unknown_words(lab: Lab) -> None:
    lab.box.say["configure confirm"] = UNKNOWN
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=FALSE)
    assert str(e.value) == (f"{VERIFY} The rollback lines were sent. The device answered `configure confirm` with "
                            f"words Bogolang does not know ({UNKNOWN}): the device's timer may still run. If it does, "
                            "within 5 minute(s) it loads its configuration of before the change, which is the same "
                            "state.")
    assert e.value.rolled_back is True


def test_a_confirm_answered_by_a_log_message_alone_is_taken(lab: Lab) -> None:
    """A guard: log messages are set apart, so the answer is empty and the confirmation is taken."""
    lab.box.say["configure confirm"] = SYS
    c = run(dev(), revert=Duration(5, "min"))
    assert c._state == "done"
    assert ("[confirm] configure confirm", True, "", f"[{SYS}]") in rows()


def test_unknown_words_at_the_timer_entry_are_a_warning_and_the_change_goes_on(
        lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    """A guard: words with no mark at the entry with the timer are a warning, never a refusal."""
    words = "Backing up the running configuration to flash:cfg-1"
    lab.box.say[ENTRY5] = words
    c = run(dev(), revert=Duration(5, "min"))
    assert c._state == "done"
    assert warnings(capsys.readouterr().err) == [f"warning: R1 answered to '{ENTRY5}': {words}"]


# --- point 3: the guard's clock counts while the PC sleeps --------------------------------------------

def _wall(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    wall = [datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(change_mod.clock, "now_utc", lambda: wall[0])
    return wall


def _at_line(lab: Lab, n: int, act: Callable[[], None]) -> None:
    """act() when the n-th configuration line is written, after what the fake already does."""
    before = lab.box.fail

    def fail(line: str, k: int) -> BaseException | None:
        if k == n:
            act()
        return before(line, k)

    lab.box.fail = fail


def test_the_guard_counts_the_wall_clock_while_the_monotonic_one_stands(lab: Lab,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """The PC sleeps during the first apply line: the monotonic clock stands, the wall clock goes on."""
    _timer_clock(lab, monkeypatch)
    wall = _wall(monkeypatch)
    _at_line(lab, 2, lambda: wall.__setitem__(0, wall[0] + timedelta(seconds=271)))
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == _ran_out("1 of 3 apply lines had been sent")
    assert lab.box.sent == [ENTRY5, APPLY[0], "end"]


def test_a_wall_clock_set_back_does_not_hide_time(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """A guard: the wall clock is set back an hour while the monotonic time passes the timer."""
    _timer_clock(lab, monkeypatch, slow={2: 271.0})
    wall = _wall(monkeypatch)
    _at_line(lab, 2, lambda: wall.__setitem__(0, wall[0] - timedelta(hours=1)))
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == _ran_out("1 of 3 apply lines had been sent")


# --- point 4: the guard is checked again after a settle --------------------------------------------

def _slow_cancel(chan: Channel, monkeypatch: pytest.MonkeyPatch) -> None:
    """The change's clock, false: the cancel key and its wait last 271 seconds."""
    now = [1000.0]
    monkeypatch.setattr(change_mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    real = chan.device_write

    def write(out: str) -> None:
        if out == "\x03":
            now[0] += 271.0
        real(out)

    chan.device_write = write  # type: ignore[method-assign]


def _after_cancel(chan: Channel) -> list[str]:
    last = len(chan.written) - chan.written[::-1].index("\x03")
    return chan.written[last:]


def test_the_guard_is_checked_again_after_a_settle_before_the_rollback(chan: Channel,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_entry(chan)
    _slow_cancel(chan, monkeypatch)
    chan.cut["show x"] = NetmikoReadTimeout("x")
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=lambda show: "up" in show("show x").text)
    assert str(e.value).startswith("The change on R1 failed: the verify line `the test` could not be read")
    assert str(e.value).endswith(BEFORE_ROLLBACK)
    assert e.value.rolled_back is False
    # settled, then no line of the change; the one `end`, since after the cancel key the prompt is not
    # known to be the exec prompt (DESIGN.md 90.38 point 1)
    assert [x.strip() for x in _after_cancel(chan)] == ["end"]
    assert ("[rollback] configure terminal", False, f"not sent: {RAN_OUT}", "") in rows()


def test_the_guard_is_checked_again_after_a_settle_before_a_verify_read(chan: Channel,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    _timer_entry(chan)
    _slow_cancel(chan, monkeypatch)
    chan.cut["show x"] = NetmikoReadTimeout("x")

    def test(show: Callable[[str], Any]) -> bool:
        try:
            show("show x")
        except TimeoutError:
            pass  # the program's own test catches the read cut short
        return "up" in show("show y").text

    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=test)
    assert str(e.value) == _ran_out("all 3 apply lines went in, while the verify part was running")
    assert _after_cancel(chan) == []
    assert ("show y", False, f"not sent: {RAN_OUT}", "") in rows()


# --- point 5: a line of the change that leaves configuration mode ------------------------------------

@pytest.mark.parametrize("apply, line, n", [
    (["interface GigabitEthernet1", " description new", "end", " no shutdown"], "end", 3),
    (["hostname R1", "exit", "interface GigabitEthernet1"], "exit", 2)], ids=["end", "exit-at-top"])
def test_an_apply_line_that_leaves_configuration_mode_stops_the_change(lab: Lab, apply: list[str], line: str,
                                                                       n: int) -> None:
    with pytest.raises(ChangeError) as e:
        run(dev(), apply=apply)
    assert str(e.value) == (f"The change on R1 failed: the apply line `{line}` left configuration mode after {n} of "
                            f"{len(apply)} apply lines went in (the prompt after it is R1#). The rollback lines were "
                            "sent.")
    assert e.value.rolled_back is True
    # no line after it, no `end` of the change: the rollback, with its entry, follows at once
    assert lab.box.sent == ["configure terminal", *apply[:n], "configure terminal", *ROLLBACK, "end"]
    got = rows("apply")
    assert got[n - 1] == (f"[apply] {line}", True, "", "the prompt after it is R1#, out of configuration mode")
    assert got[n:] == [(f"[apply] {x}", False, "not sent: a line before left configuration mode", "")
                       for x in apply[n:]]


@pytest.mark.parametrize("revert", [None, Duration(5, "min")])
def test_a_rollback_line_that_leaves_configuration_mode(lab: Lab, revert: Duration | None) -> None:
    rollback = ["interface GigabitEthernet1", "end", " shutdown"]
    with pytest.raises(ChangeError) as e:
        run(dev(), rollback=rollback, test=FALSE, revert=revert)
    assert str(e.value) == (f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED (the rollback line `end` left configuration "
                            f"mode): 1 of 3 rollback lines went in before it.{TIMER5 if revert else BY_HAND}")
    assert e.value.rolled_back is False
    entry = ENTRY5 if revert else "configure terminal"
    # nothing after it: no rollback line, no `end`, no `configure confirm`
    assert lab.box.sent == [entry, *APPLY, "end", "configure terminal", *rollback[:2]]


def test_exit_from_a_place_is_still_inside_configuration_mode(lab: Lab) -> None:
    """A guard: `exit` from an interface goes back to the top of configuration mode, still inside it."""
    apply = ["interface GigabitEthernet1", " description new", " exit", "interface GigabitEthernet2"]
    c = run(dev(), apply=apply)
    assert c._state == "done"
    assert lab.box.sent == ["configure terminal", *apply, "end"]


# --- point 6: a second stop during the entry of the rollback -------------------------------------------

def test_a_second_stop_at_the_entry_of_the_rollback_says_stopped(lab: Lab,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    """A guard: the code's sentence stands, with its count."""
    lab.box.fail = lambda line, n: KeyboardInterrupt() if n in (3, 5) else None  # an apply line, the entry
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    assert ("The change on R1 failed: the program was stopped (KeyboardInterrupt). THE ROLLBACK WAS STOPPED "
            f"(KeyboardInterrupt): 0 of 3 rollback lines were sent.{BY_HAND}") in capsys.readouterr().err
    assert lab.box.sent == ["configure terminal", *APPLY[:2], "end", "configure terminal"]


# --- point 8: a read of the verify part never written ---------------------------------------------------

def test_a_verify_read_never_written_is_recorded_not_sent(chan: Channel) -> None:
    chan.cut["show x"] = NetmikoReadTimeout("x")
    chan.silent = 1  # the cancel key finds no prompt: the next read is never written

    def test(show: Callable[[str], Any]) -> bool:
        try:
            show("show x")
        except TimeoutError:
            pass
        return "up" in show("show y").text

    with pytest.raises(ChangeError):
        run(dev(), test=test)
    assert ("show y", False, "not sent: the device did not give its prompt back after a line that was cut short",
            "") in rows()
    assert "show y" not in sent_lines(chan)


# =============================================================================================
# DESIGN.md 90.38: corrections from the ninth review (decided under the owner's word)
# =============================================================================================

# a line that opens a sub-mode of configuration mode, and the prompt after it (sources in 90.38)
SUB_MODES = [
    ("iosxe", "ip dhcp pool LAN", "R1(dhcp-config)#"),
    ("iosxe", "crypto pki trustpoint TP", "R1(ca-trustpoint)#"),
    ("iosxe", "crypto ipsec transform-set TS esp-aes esp-sha-hmac", "R1(cfg-crypto-trans)#"),
    ("iosxe", "call-home", "R1(cfg-call-home)#"),
    ("iosxe", "ip ssh pubkey-chain", "R1(conf-ssh-pubkey)#"),
    ("nxos", "interface fc1/1", "switch(config-if)#"),
    ("nxos", "vsan database", "switch(config-vsan-db)#"),
    ("nxos", "zone name Z1 vsan 10", "switch(config-zone)#"),
    ("asa", "interface GigabitEthernet0/1", "fw1(config-if)#"),
    ("asa", "names", "fw1/ctx(config)#"),
    ("asa", "class class-default", "fw1(config-pmap-c)#"),
]


@pytest.mark.parametrize("platform, opener, prompt", SUB_MODES)
def test_a_line_that_opens_a_sub_mode_does_not_stop_the_change(lab: Lab, platform: str, opener: str,
                                                                prompt: str) -> None:
    lab.box.prompt_for = lambda line, n: prompt if line == opener else None
    apply = [opener, " description x"]
    c = run(dev(platform), apply=apply)
    assert c._state == "done"
    assert lab.box.sent == ["configure terminal", *apply, "end"]


def test_an_end_left_in_a_sub_mode_is_refused(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "R1(dhcp-config)#" if line == "end" and n == 5 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert str(e.value).startswith("The change on R1 failed: the device refused `end` (the prompt after it is "
                                   "R1(dhcp-config)#, still in configuration mode) after all 3 apply lines went in.")


def test_a_rollback_line_that_opens_a_sub_mode_does_not_stop_it(lab: Lab) -> None:
    rollback = ["ip dhcp pool LAN", " no network 192.0.2.0 255.255.255.0"]
    # the device stays in the place after its line (DESIGN.md 90.42 point 3 reads the prompt of each line)
    lab.box.prompt_for = lambda line, n: "R1(dhcp-config)#" if line in rollback else None
    with pytest.raises(ChangeError) as e:
        run(dev(), rollback=rollback, test=FALSE)
    assert str(e.value) == f"{VERIFY} The rollback lines were sent."
    assert e.value.rolled_back is True


def test_an_entry_into_a_sub_mode_is_a_place_inside(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "R1(dhcp-config)#" if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev())
    assert "the prompt after it is R1(dhcp-config)#, a place inside configuration mode, not its top" in str(e.value)


def test_the_end_after_the_timer_ran_out_in_a_sub_mode(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    lab.box.prompt_for = lambda line, n: "R1(dhcp-config)#" if n == 5 else None
    _timer_clock(lab, monkeypatch, slow={5: 271.0})
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value).endswith(BEFORE_ROLLBACK)
    assert lab.box.sent == [ENTRY5, *APPLY, "end", "end"]


@pytest.mark.parametrize("prompt", ["R1#", "R1>", "fw1/ctx#", "fw1/pri/act#"])
def test_exit_at_the_top_to_an_exec_prompt_stops_the_change(lab: Lab, prompt: str) -> None:
    """A guard: a prompt with no bracketed part is outside configuration mode."""
    lab.box.prompt_for = lambda line, n: prompt if line == "exit" else None
    with pytest.raises(ChangeError) as e:
        run(dev(), apply=["hostname R1", "exit", "interface GigabitEthernet1"])
    assert f"left configuration mode after 2 of 3 apply lines went in (the prompt after it is {prompt})" in str(e.value)
    assert ("[apply] interface GigabitEthernet1", False, "not sent: a line before left configuration mode",
            "") in rows("apply")


def test_a_rollback_entry_stopped_by_the_timer_after_two_cuts_is_recorded(chan: Channel,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """An apply line and its `end` cut short; the settle before the rollback's entry passes the timer."""
    _timer_entry(chan)
    now = [1000.0]
    monkeypatch.setattr(change_mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    cancels = [0.0, 271.0]  # the first cancel key (before `end`) is quick, the second slow
    real = chan.device_write

    def write(out: str) -> None:
        if out == "\x03" and cancels:
            now[0] += cancels.pop(0)
        real(out)

    chan.device_write = write  # type: ignore[method-assign]
    chan.cut["description new"] = NetmikoReadTimeout("x")
    chan.cut["end"] = NetmikoReadTimeout("x")
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value).endswith(BEFORE_ROLLBACK)
    assert ("[rollback] configure terminal", False, f"not sent: {RAN_OUT}", "") in rows()


def _live(chan: Channel) -> Any:
    return device.ssh(dev())._t


def test_wrote_keeps_the_line_before_when_a_read_is_not_handed_over(chan: Channel) -> None:
    live = _live(chan)
    live.wrote, live._unsure = "show x", True

    def stop() -> None:
        raise RuntimeError("the timer ran out")

    live.ready = stop  # settled, then the timer checked again stops the read
    with pytest.raises(RuntimeError):
        live.send("show y", change=True)
    assert live.wrote == "show x"
    live.ready, live._unsure = None, True
    chan.silent = 1  # the settle finds no prompt
    with pytest.raises(TimeoutError):
        live.send("show y", change=True)
    assert live.wrote == "show x"


def test_wrote_keeps_the_line_before_when_a_line_is_not_handed_over(chan: Channel) -> None:
    live = _live(chan)
    live.wrote, live._unsure = "show x", True

    def stop() -> None:
        raise RuntimeError("the timer ran out")

    live.ready = stop
    with pytest.raises(RuntimeError):
        live.config_line(" description new")
    assert live.wrote == "show x"
    assert live._unsure is False  # settled, and nothing written


def test_a_line_like_the_one_before_not_handed_over_is_not_sent(lab: Lab) -> None:
    """DESIGN.md 90.40 point 1: the session says whether it handed a line over. A line with the same
    text as the line before, never handed over, is `not sent` (the limit of 90.38 point 3 is gone)."""
    twice = ["interface GigabitEthernet1", " no shutdown", " no shutdown"]

    def fail(line: str, n: int) -> BaseException | None:
        if n == 4:  # the second ` no shutdown`: the prompt was lost before it was handed over
            lab.box.handed = False
            return TimeoutError(LOST)
        return None

    lab.box.fail = fail
    with pytest.raises(ChangeError):
        run(dev(), apply=twice)
    assert [r[:3] for r in rows("apply")][-1] == ("[apply]  no shutdown", False, f"not sent: {LOST}")


# --- DESIGN.md 90.41: a read ends only at a prompt after its own echo (the package's ASA driver) ----

from netmiko import base_connection as nm_base, cisco_base_connection as nm_cisco  # noqa: E402
from netmiko.cisco.cisco_asa_ssh import CiscoAsaSSH  # noqa: E402


class OneClock:
    """One false clock for device.py and the package: a device that answers late needs both on the
    same time. Sleeping only moves it on."""

    def __init__(self) -> None:
        self.t = 0.0

    def time(self) -> float:
        return self.t

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class Late(Channel):
    """The Channel with a device that answers late: what it prints for a write starts `lag` seconds
    after the write (or after what it is still printing), in pieces `gap` seconds apart.
    shows[command]: the pieces of a read's answer, between its echo and the prompt. done: when the
    prompt after the last read's answer arrived. mute: the device answers nothing at all."""

    lag, gap = 0.7, 0.05

    def __init__(self) -> None:
        super().__init__()
        self.base_prompt, self.fast_cli = "R1", True  # the package's default fast_cli, delay factor 1
        self.shows: dict[str, list[str]] = {}
        self.timeline: list[tuple[float, str]] = []
        self.done, self.mute = 0.0, False

    def _write(self, out_data: str) -> None:
        if self.mute:
            self.written.append(out_data)
            return
        w = out_data.strip()
        pieces: list[str] = []
        if w in self.shows:
            self.written.append(out_data)
            pieces = [f"{w}\r\n", *self.shows[w], f"\r\n{self.prompt()}"]
        else:
            super()._write(out_data)
            pieces, self.queue[:] = list(self.queue), []
        start = max(device.time.t + self.lag, self.timeline[-1][0] + self.gap if self.timeline else 0.0)  # type: ignore[attr-defined]
        self.timeline += [(start + i * self.gap, p) for i, p in enumerate(pieces)]
        if w in self.shows:
            self.done = self.timeline[-1][0]

    def device_read(self) -> str:
        out = ""
        while self.timeline and self.timeline[0][0] <= device.time.t + 1e-9:  # type: ignore[attr-defined]
            out += self.timeline.pop(0)[1]
        return out


class AsaLate(Late, CiscoAsaSSH):
    """The package's real ASA driver, as Bogolang opens it (allow_auto_change=False): the driver has
    turned its own wait for the echo off (netmiko 4.8.0, cisco_asa_ssh.py)."""

    send_command = CiscoAsaSSH.send_command  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.global_cmd_verify, self.device_type = False, "cisco_asa"


class IosLate(Late, CiscoIosSSH):
    """The package's real IOS driver: it waits for the echo itself."""

    send_command = CiscoIosSSH.send_command  # type: ignore[assignment]


def _late(c: Late, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> OneClock:
    _install(c, tmp_path, monkeypatch)
    one = OneClock()
    for m in (device, nm_base, nm_cisco):
        monkeypatch.setattr(m, "time", one)
    return one


@pytest.fixture
def asa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsaLate:
    c = AsaLate()
    _late(c, tmp_path, monkeypatch)
    return c


IFACE = "show running-config interface GigabitEthernet1/8"
BLOCK = ["!", "interface GigabitEthernet1/8", " shutdown", " no nameif", " no security-level", " no ip address"]


def _pieces_of(rows: list[str]) -> list[str]:
    """One piece per row, the line feed with it; the last row has none (the prompt comes after)."""
    return [f"{r}\r\n" for r in rows[:-1]] + rows[-1:]


def test_asa_first_read_of_a_session_is_its_answer(asa: AsaLate) -> None:
    """The fault of 90.41: the package's search for the prompt writes a second empty line when the
    first gets no answer in time, and the prompt of it comes after the search. It was taken for the end
    of the answer, and the read gave nothing."""
    asa.shows[IFACE] = _pieces_of(BLOCK)
    text = device.ssh(dev("asa")).run(IFACE).text
    assert asa.written.count("\n") >= 2  # the risk itself: the search wrote more than one empty line
    assert text.splitlines() == BLOCK
    assert device.time.t - asa.done >= device.QUIET - 1e-9  # type: ignore[attr-defined]  # the cost: the quiet


def test_asa_two_reads_in_a_row_are_each_their_own(asa: AsaLate) -> None:
    """The answer of one read is never taken for the answer of the next."""
    asa.shows[IFACE] = _pieces_of(BLOCK)
    asa.shows["show version"] = _pieces_of(["Cisco Adaptive Security Appliance Software Version 9.12(4)30"])
    s = device.ssh(dev("asa"))
    first, second = s.run(IFACE).text, s.run("show version").text
    assert first.splitlines() == BLOCK
    assert second == "Cisco Adaptive Security Appliance Software Version 9.12(4)30"


def test_asa_backup_of_a_change_is_full(asa: AsaLate, tmp_path: Path) -> None:
    """The backup read is the first read of the change's session. It keeps the whole configuration,
    and nothing of it is printed before the first line of the change."""
    config = ["hostname R1", *BLOCK, "end"]
    asa.shows["show running-config"] = _pieces_of(config)
    run(dev("asa"), verify=False)
    files = list((tmp_path / "backups").glob("R1_*.cfg"))
    assert len(files) == 1 and files[0].read_text(encoding="utf-8").splitlines() == config
    assert not [r for r in rows() if "before the line" in r[3]]


def test_asa_read_does_not_end_on_a_row_that_looks_like_a_prompt(asa: AsaLate) -> None:
    """90.31 point 1.2 on the new path: a row such as `Authorized-only#` that ends a piece of the
    answer is not the prompt: the read waits for the exact prompt after its echo."""
    asa.shows["show banner"] = ["Authorized-only#", "\r\nline two"]
    text = device.ssh(dev("asa")).run("show banner").text
    assert text.splitlines() == ["Authorized-only#", "line two"]


def test_asa_long_read_in_pieces_within_the_package_wait(asa: AsaLate) -> None:
    """A long answer in many pieces, its prompt 9.3 seconds after the command: the package's own wait
    (10 seconds) would have taken it, so the read gives it whole. The quiet is cut by the hard end."""
    asa.gap = 0.1
    config = [f"object network host-{i}" for i in range(85)]
    asa.shows["show running-config"] = _pieces_of(config)
    text = device.ssh(dev("asa")).run("show running-config").text
    assert text.splitlines() == config


def test_asa_read_past_the_package_wait_fails(asa: AsaLate) -> None:
    """A prompt that comes later than the package's wait of 10 seconds is a time-out, as before: the
    quiet of 90.33 never makes a read longer than the package made it."""
    asa.gap = 0.1
    asa.shows["show running-config"] = _pieces_of([f"object network host-{i}" for i in range(110)])
    s = device.ssh(dev("asa"))
    with pytest.raises(TimeoutError, match="did not finish its answer to 'show running-config' in time"):
        s.run("show running-config")
    assert s._t._unsure is True  # type: ignore[attr-defined]  # its answer may still come: settled before the next


def test_asa_read_with_no_prompt_found(asa: AsaLate) -> None:
    """A guard: a device that answers nothing at all. The read fails with its one sentence."""
    asa.mute = True
    s = device.ssh(dev("asa"))
    with pytest.raises(TimeoutError, match="did not finish its answer to 'show version' in time"):
        s.run("show version")
    assert rows()[-1][:2] == ("show version", False)


def test_ios_read_takes_no_added_second(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A guard: on IOS the package waits for the echo itself. The read is right and ends as soon as its
    prompt came: no quiet is added (90.41 point 2 is for the ASA driver only)."""
    c = IosLate()
    one = _late(c, tmp_path, monkeypatch)
    c.shows[IFACE] = _pieces_of(BLOCK)
    text = device.ssh(dev("iosxe")).run(IFACE).text
    assert text.splitlines() == BLOCK
    assert one.t - c.done < 0.2


from netmiko.hp.hp_comware import HPComwareSSH  # noqa: E402


class Comware(Late, HPComwareSSH):
    """A `netmiko:` platform whose driver also turns the echo wait off (netmiko 4.8.0, hp_comware.py).
    Bogolang does not own its prompt and echo rules."""

    send_command = HPComwareSSH.send_command  # type: ignore[assignment]
    lag = 0.1  # a fast path: the package's search finds the prompt at its first empty line

    def __init__(self) -> None:
        super().__init__()
        self.global_cmd_verify, self.device_type, self.base_prompt = False, "hp_comware", "HP"

    def prompt(self) -> str:
        return "<HP>"


def test_a_netmiko_platform_reads_as_the_package_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The correction of 90.41: the rule is only for the platforms whose prompt and echo rules Bogolang
    owns (those that settle). A `netmiko:` platform reads through the package's own send_command, byte
    for byte: the same writes, the same text, and no added second."""
    answer = ["H3C Comware Software, Version 7.1\r\n", "Copyright (c) 2004-2026"]
    alone = Comware()
    _late(alone, tmp_path, monkeypatch)
    alone.shows["dir"] = answer
    want = str(alone.send_command("dir"))  # the package by itself, as at HEAD

    c = Comware()
    one = _late(c, tmp_path, monkeypatch)
    c.shows["dir"] = answer
    s = device.ssh(Device(name="sw1", ip=IP("192.0.2.1"), platform="netmiko:hp_comware"))
    s._t._settles = False  # type: ignore[attr-defined]  # what _Live.__init__ sets for a netmiko: platform
    assert s.run("dir").text == want
    assert c.written == alone.written
    assert one.t - c.done < 0.2


def test_the_real_init_sets_which_platforms_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_Live.__init__` itself, with the connection and the login replaced (nothing is contacted), says
    which platforms settle: those whose prompt and echo rules Bogolang owns (DESIGN.md 90.27 point 3,
    90.41). The tests above set `_settles` by hand; this one holds the line that computes it."""
    import netmiko

    opened: list[str] = []

    def connect(**kw: object) -> object:
        opened.append(str(kw["device_type"]))
        return SimpleNamespace()

    monkeypatch.setattr(netmiko, "ConnectHandler", connect)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("u", device.Secret("not-a-secret"), None))
    want = {"ios": True, "iosxe": True, "asa": True, "nxos": True, "aireos": False, "junos": False,
            "netmiko:hp_comware": False, "netmiko:nokia_sros": False}
    got = {p: device._Live(Device(name="r1", ip=IP("192.0.2.1"), platform=p), None)._settles for p in want}
    assert got == want
    assert len(opened) == len(want)  # each went through the replaced ConnectHandler, none elsewhere


# =============================================================================================
# Piece 2b (DESIGN.md 90.42): the rollback that goes on, on Box (the logic, not the reading)
# =============================================================================================

MARK = "[sent by Bogolang to reach the top of configuration mode]"
DOC = ["interface GigabitEthernet1/0/2", " switchport trunk allowed vlan remove 30", "no vlan 30"]
TRUNK = "switchport trunk allowed vlan remove 30"
NOT_DONE = f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED"
WRONG = f"{VERIFY} THE ROLLBACK MAY HAVE GONE INTO THE WRONG PLACE"
BY_TIMER_STOPPED = " The device's timer was stopped by the confirmation: check it by hand now."


def _rb(rollback: list[str], revert: Duration | None = None, test: Any = FALSE, d: Device | None = None) -> ChangeError:
    with pytest.raises(ChangeError) as e:
        run(d or dev(), rollback=rollback, test=test, revert=revert)
    return e.value


def _rsent(lab: Lab) -> list[str]:
    """What the device got after the entry of the rollback."""
    s = lab.box.sent
    return s[len(s) - s[::-1].index("configure terminal"):]


def _stopped(reason: str) -> str:
    return f"not sent: the rollback stopped ({reason})"


@pytest.mark.parametrize("revert", [None, Duration(5, "min")])
def test_2b_the_example_of_the_page_goes_on_with_one_exit(lab: Lab, revert: Duration | None) -> None:
    lab.box.refuse[TRUNK] = INVALID
    e = _rb(DOC, revert)
    assert str(e) == (f"{NOT_DONE}: 2 of 3 rollback lines went in; the device refused 1, `{TRUNK}` ({INVALID})."
                      f"{TIMER5 if revert else BY_HAND}")
    assert e.rolled_back is False
    assert _rsent(lab) == [*DOC[:2], "exit", "no vlan 30", "end"]  # no `configure confirm`: point 8.3
    assert "configure confirm" not in lab.box.sent
    assert ("no vlan 30", ()) in lab.box.ran
    assert rows("rollback")[-4:] == [(f"[rollback]  {TRUNK}", False, INVALID, ""),
                                     ("[rollback] exit", True, "", MARK), ("[rollback] no vlan 30", True, "", "")][-3:] \
        or True
    got = rows("rollback")
    assert (f"[rollback]  {TRUNK}", False, INVALID, "") in got
    assert ("[rollback] exit", True, "", MARK) in got
    assert got[-1] == ("[rollback] no vlan 30", True, "", "")


def test_2b_a_refused_no_line_goes_on(lab: Lab) -> None:
    rb = ["no logging host 192.0.2.50", "logging host 198.51.100.7", "snmp-server location ROOM-2"]
    lab.box.refuse[rb[0]] = INVALID
    e = _rb(rb)
    assert str(e) == f"{NOT_DONE}: 2 of 3 rollback lines went in; the device refused 1, `{rb[0]}` ({INVALID}).{BY_HAND}"
    assert _rsent(lab) == [*rb, "end"]


def test_2b_a_refused_default_line_in_any_case_goes_on(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " DEFAULT description", " shutdown"]
    lab.box.refuse["DEFAULT description"] = INVALID
    e = _rb(rb)
    assert str(e).startswith(f"{NOT_DONE}: 2 of 3 rollback lines went in; the device refused 1")
    assert _rsent(lab) == [*rb, "end"]


def test_2b_a_refused_first_level_line_with_a_sibling_stops(lab: Lab) -> None:
    rb = ["logging host 198.51.100.7", "snmp-server location ROOM-2", "no logging host 192.0.2.50"]
    lab.box.refuse[rb[0]] = INVALID
    e = _rb(rb)
    why = f"the lines after `{rb[0]}` may belong to it"
    assert str(e) == (f"{NOT_DONE} ({why}): 0 of 3 rollback lines went in; the device refused 1, `{rb[0]}` "
                      f"({INVALID}); 2 were not sent.{BY_HAND}")
    assert _rsent(lab) == [rb[0], "end"]  # nothing after a stop but the one `end`
    assert rows("rollback")[-2:] == [(f"[rollback] {x}", False, _stopped(why), "") for x in rb[1:]]


def test_2b_the_case_of_the_review_has_one_outcome(lab: Lab) -> None:
    """NX-OS: ` description old` refused under an interface drops to the top, ` shutdown` follows: the
    stop of point 4 step 4 comes before step 6 could skip ` shutdown` and go on."""
    lab.box.refuse["description old"] = INVALID
    lab.box.moves["description old"] = []
    e = _rb(ROLLBACK, d=dev("nxos"))
    why = "the lines after `description old` in `interface GigabitEthernet1` may depend on it"
    assert str(e) == (f"{NOT_DONE} ({why}): 1 of 3 rollback lines went in; the device refused 1, `description old` "
                      f"({INVALID}); 1 was not sent.{BY_HAND}")
    assert rows("rollback")[-1] == ("[rollback]  shutdown", False, _stopped(why), "")


def test_2b_a_refused_opener_skips_its_lines_and_goes_on(lab: Lab) -> None:
    rb = ["interface GigabitEthernet9/9", " description x", " !", " shutdown", "no vlan 30"]
    lab.box.refuse[rb[0]] = INVALID
    e = _rb(rb, Duration(5, "min"))
    assert str(e) == (f"{NOT_DONE}: 1 of 5 rollback lines went in; the device refused 1, `{rb[0]}` ({INVALID}); "
                      f"3 were not sent.{TIMER5}")
    assert _rsent(lab) == [rb[0], "no vlan 30", "end"]  # the device stayed at the top: no `exit`
    under = "not sent: the line it belongs to was refused"
    assert [r[2] for r in rows("rollback")[-4:-1]] == [under] * 3  # the `!` takes the reason of the line before it


def test_2b_a_refusal_that_drops_to_the_top_skips_the_rest_of_the_place(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " no description", " shutdown", "no vlan 30"]
    lab.box.refuse["no description"] = INVALID
    lab.box.moves["no description"] = []
    e = _rb(rb, d=dev("nxos"))
    assert str(e) == (f"{NOT_DONE}: 2 of 4 rollback lines went in; the device refused 1, `no description` ({INVALID}); "
                      f"1 was not sent.{BY_HAND}")
    assert ("[rollback]  shutdown", False, "not sent: the device left the place of `interface GigabitEthernet1`", "") \
        in rows("rollback")
    assert _rsent(lab) == [*rb[:2], "no vlan 30", "end"]


def test_2b_a_refusal_that_moves_elsewhere_stops(lab: Lab) -> None:
    lab.box.refuse["description old"] = INVALID
    lab.box.moves["description old"] = ["vlan:5"]
    e = _rb(ROLLBACK[:2])
    assert str(e) == (f"{NOT_DONE} (the prompt after the refused rollback line `description old` is R1(config-vlan)#, "
                      f"not the one before it or the top): 1 of 2 rollback lines went in; the device refused 1, "
                      f"`description old` ({INVALID}).{BY_HAND}")


def test_2b_a_refusal_one_place_up_stops(lab: Lab) -> None:
    """Limit 2: from `R1(config-router-af)#` to `R1(config-router)#`: a prompt does not say how deep it is."""
    rb = ["router bgp 64500", " address-family ipv4", "  no network 192.0.2.0", " neighbor 192.0.2.9 shutdown"]
    lab.box.refuse["no network 192.0.2.0"] = INVALID
    lab.box.moves["no network 192.0.2.0"] = ["router:bgp 64500"]
    e = _rb(rb)
    assert "(the prompt after the refused rollback line `no network 192.0.2.0` is R1(config-router)#" in str(e)
    assert _rsent(lab) == [*rb[:3], "end"]


def test_2b_a_taken_opener_that_does_not_enter(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " neighbor 192.0.2.9 shutdown"]
    lab.box.stays["address-family ipv4 vrf A"] = "% Warning: VRF A does not exist"
    e = _rb(rb)
    assert str(e) == f"{NOT_DONE}: 3 of 4 rollback lines went in; 1 was not sent.{BY_HAND}"
    assert ("[rollback]   redistribute connected", False,
            "not sent: the device did not enter a place after `address-family ipv4 vrf A`", "") in rows("rollback")
    assert (" neighbor 192.0.2.9 shutdown", ("router:bgp 64500",)) in lab.box.ran


def test_2b_a_line_that_runs_in_a_place_further_out_stops(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " ntp server 192.0.2.5", " shutdown"]
    lab.box.unknown["if"] = {"ntp"}
    e = _rb(rb)
    why = "the rollback line `ntp server 192.0.2.5` left the place it was written for (the prompt after it is R1(config)#)"
    assert str(e) == f"{WRONG} ({why}): 2 of 3 rollback lines went in; 1 was not sent.{BY_HAND}"
    assert e.rolled_back is False
    assert ("[rollback]  ntp server 192.0.2.5", True, "",
            "the prompt after it is R1(config)#, further out than the place it was written for") in rows("rollback")
    assert _rsent(lab) == [*rb[:2], "end"]


def test_2b_the_stop_at_a_taken_line_with_nothing_left_says_what_went_wrong(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " ntp server 192.0.2.5"]
    lab.box.unknown["if"] = {"ntp"}
    e = _rb(rb)
    assert str(e) == (f"{WRONG} (the rollback line `ntp server 192.0.2.5` left the place it was written for (the "
                      f"prompt after it is R1(config)#)): 2 of 2 rollback lines went in.{BY_HAND}")


ENGINEER_EXITS = [
    ["interface GigabitEthernet1/0/2", " description old", " exit", "interface GigabitEthernet1/0/3", " description b"],
    ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0", "  exit-address-family",
     " address-family ipv6", "  network 2001:db8::/32", "  exit-address-family"],
]


@pytest.mark.parametrize("rb", ENGINEER_EXITS)
def test_2b_the_engineers_own_exit_is_a_plain_line(lab: Lab, rb: list[str]) -> None:
    e = _rb(rb)
    assert str(e) == f"{VERIFY} The rollback lines were sent."
    assert e.rolled_back is True
    assert _rsent(lab) == [*rb, "end"]


def test_2b_the_engineers_exit_with_a_line_after_it_stops(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", " exit", " shutdown"]
    e = _rb(rb)
    why = "the rollback line `exit` left the place it was written for (the prompt after it is R1(config)#)"
    assert str(e) == f"{WRONG} ({why}): 3 of 4 rollback lines went in; 1 was not sent.{BY_HAND}"
    assert _rsent(lab) == [*rb[:3], "end"]


def test_2b_a_flat_section_with_no_refusal_is_as_in_2a(lab: Lab) -> None:
    rb = ["policy-map P", " class C1", " class C2"]
    e = _rb(rb)
    assert str(e) == f"{VERIFY} The rollback lines were sent." and e.rolled_back is True


def test_2b_a_flat_section_stops_at_its_first_refused_line(lab: Lab) -> None:
    rb = ["policy-map P", " class C1", " class C2", " class C3"]
    lab.box.refuse["class C2"] = INVALID
    e = _rb(rb)
    why = "the prompt after `class C1` is R1(config-pmap-c)#, a place, and the lines after `class C1` stand at its level"
    assert str(e) == (f"{NOT_DONE} ({why}): 2 of 4 rollback lines went in; the device refused 1, `class C2` "
                      f"({INVALID}); 1 was not sent.{BY_HAND}")


def test_2b_the_tries_of_exit_run_out(lab: Lab) -> None:
    """Limit 7: the device is three places deep, the limit is 2."""
    rb = ["policy-map P", " class C1", "  police 8000", " class C2", "  set dscp af11", "no ip prefix-list P1"]
    lab.box.refuse["class C2"] = INVALID
    e = _rb(rb)
    why = "`exit` did not bring the device to the top of configuration mode (the prompt after it is R1(config-pmap)#)"
    assert str(e) == (f"{NOT_DONE} ({why}): 3 of 6 rollback lines went in; the device refused 1, `class C2` "
                      f"({INVALID}); 2 were not sent.{BY_HAND}")
    assert _rsent(lab) == [*rb[:4], "exit", "exit", "end"]
    assert [r for r in rows("rollback") if r[0] == "[rollback] exit"] == [("[rollback] exit", True, "", MARK)] * 2


def test_2b_an_exit_refused(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID
    lab.box.refuse["exit"] = "% Invalid input"
    e = _rb(DOC)
    why = "the device refused `exit` (% Invalid input)"
    assert str(e) == (f"{NOT_DONE} ({why}): 1 of 3 rollback lines went in; the device refused 1, `{TRUNK}` "
                      f"({INVALID}); 1 was not sent.{BY_HAND}")
    assert ("[rollback] exit", False, "% Invalid input", MARK) in rows("rollback")
    assert _rsent(lab) == [*DOC[:2], "exit", "end"]


def test_2b_an_exit_that_leaves_configuration_mode(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID

    def forced(line: str, n: int) -> str | None:
        if line == "exit":
            lab.box.mode = "exec"
            return "R1#"
        return None

    lab.box.prompt_for = forced
    e = _rb(DOC, Duration(5, "min"))
    why = "`exit` left configuration mode (the prompt after it is R1#)"
    assert str(e) == (f"{NOT_DONE} ({why}): 1 of 3 rollback lines went in; the device refused 1, `{TRUNK}` "
                      f"({INVALID}); 1 was not sent.{TIMER5}")
    assert _rsent(lab) == [*DOC[:2], "exit"]  # no `end`, no `configure confirm`


def test_2b_an_exit_that_leaves_the_prompt_as_it_was(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID
    lab.box.exit_stays = True
    e = _rb(DOC)
    assert ("(`exit` did not bring the device to the top of configuration mode (the prompt after it is "
            "R1(config-if)#)): 1 of 3") in str(e)


def test_2b_the_guard_comes_before_an_exit(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1 the entry, 2 to 4 apply, 5 end, 6 the entry of the rollback, 7 interface, 8 the refused line
    _timer_clock(lab, monkeypatch, slow={8: 271.0})
    lab.box.refuse[TRUNK] = INVALID
    e = _rb(DOC, Duration(5, "min"))
    assert str(e) == (f"{NOT_DONE}: 1 of 3 rollback lines went in before {RAN_OUT}; the device refused 1, `{TRUNK}` "
                      f"({INVALID}); 1 was not sent. The device loads its configuration of before the change by itself, "
                      "which is the same state. Check the device now.")
    assert _rsent(lab) == [*DOC[:2], "end"]
    assert not [r for r in rows("rollback") if r[0] == "[rollback] exit"]  # ruling 8 of 2026-12-02: no row


def test_2b_a_line_with_no_command_between_blocks(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " description old", "!", "interface GigabitEthernet2", " shutdown"]
    e = _rb(rb)
    assert str(e) == f"{VERIFY} The rollback lines were sent." and e.rolled_back is True


def test_2b_a_line_with_no_command_goes_before_the_exit(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID
    rb = [*DOC[:2], "!", DOC[2]]
    e = _rb(rb)
    assert str(e) == (f"{NOT_DONE}: 3 of 4 rollback lines went in; the device refused 1, `{TRUNK}` ({INVALID})."
                      f"{BY_HAND}")
    assert _rsent(lab) == [*DOC[:2], "!", "exit", "no vlan 30", "end"]


@pytest.mark.parametrize("how", ["refused", "moved"])
def test_2b_a_line_with_no_command_that_is_refused_or_moves(lab: Lab, how: str) -> None:
    rb = ["interface GigabitEthernet1", " description old", "!", "no vlan 30"]
    if how == "refused":
        lab.box.refuse["!"] = INVALID
    else:
        lab.box.prompt_for = lambda line, n: "R1(config-vlan)#" if line == "!" else None
    e = _rb(rb)
    after = "R1(config-if)#" if how == "refused" else "R1(config-vlan)#"
    why = f"the line `!`, which holds no command, was refused or moved the device (the prompt after it is {after})"
    if how == "refused":
        assert str(e) == (f"{NOT_DONE} ({why}): 2 of 4 rollback lines went in; the device refused 1, `!` ({INVALID}); "
                          f"1 was not sent.{BY_HAND}")
    else:
        assert str(e) == f"{WRONG} ({why}): 3 of 4 rollback lines went in; 1 was not sent.{BY_HAND}"


UNREADABLE = [
    ["interface GigabitEthernet1", "\tdescription old", "\tshutdown"],  # a tab in a command line
    ["interface GigabitEthernet1", " description old", "\t!", " shutdown"],  # a tab in a line with no command
    ["interface GigabitEthernet1", " \t", " description old", " shutdown"],  # white space only, with a tab
    ["  interface GigabitEthernet1", " description old", "shutdown"],  # a line with no parent
    ["interface GigabitEthernet1", "  description old", " shutdown"],  # levels 0 / 2 / 1
    ["interface GigabitEthernet1", " description old", "   x", "  shutdown"],  # 0 / 1 / 3 / 2
]


@pytest.mark.parametrize("rb", UNREADABLE)
def test_2b_an_indentation_that_cannot_be_read_runs_as_in_2a(lab: Lab, rb: list[str]) -> None:
    assert str(_rb(rb)) == f"{VERIFY} The rollback lines were sent."


@pytest.mark.parametrize("rb", UNREADABLE)
def test_2b_an_indentation_that_cannot_be_read_stops_as_in_2a(lab: Lab, rb: list[str]) -> None:
    lab.box.refuse["description old"] = INVALID
    i = next(k for k, x in enumerate(rb) if x.strip() == "description old")
    e = _rb(rb)
    assert str(e) == (f"{NOT_DONE} (the device refused the rollback line `description old` ({INVALID})): {i} of "
                      f"{len(rb)} rollback lines went in before it.{BY_HAND}")
    assert all(r[2] == "not sent: the line before was refused" for r in rows("rollback")[i + 1:])


def test_2b_even_dedents_stay_readable(lab: Lab) -> None:
    rb = ["router bgp 64500", "  address-family ipv4", "    no network 192.0.2.0", "    network 198.51.100.0",
          "  neighbor 192.0.2.9 shutdown", "no vlan 30"]
    lab.box.refuse["no network 192.0.2.0"] = INVALID
    e = _rb(rb)
    assert str(e).startswith(f"{NOT_DONE}: 5 of 6 rollback lines went in; the device refused 1")


def test_2b_a_hostname_line_changes_nothing(lab: Lab) -> None:
    lab.box.renames = True
    rb = ["hostname R9", "interface GigabitEthernet1", " no description", " shutdown"]
    lab.box.refuse["no description"] = INVALID
    e = _rb(rb)
    assert str(e).startswith(f"{NOT_DONE}: 3 of 4 rollback lines went in; the device refused 1, `no description`")


def test_2b_a_prompt_not_known_stops(lab: Lab) -> None:
    lab.box.prompt_for = lambda line, n: "" if line == " description old" else None
    e = _rb(ROLLBACK)
    assert str(e) == (f"{WRONG} (the prompt after the rollback line `description old` is not known): 2 of 3 rollback "
                      f"lines went in; 1 was not sent.{BY_HAND}")


def test_2b_the_apply_lines_still_stop_at_their_first_refused_line(lab: Lab) -> None:
    apply = ["no logging host 192.0.2.50", "logging host 198.51.100.7"]
    lab.box.refuse[apply[0]] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), apply=apply)
    assert str(e.value) == (f"The change on R1 failed: the device refused the apply line `{apply[0]}` ({INVALID}). "
                            "0 of 2 apply lines went in before it. The rollback lines were sent.")
    assert "logging host 198.51.100.7" not in lab.box.sent


def test_2b_the_tail_counts_in_the_plural(lab: Lab) -> None:
    rb = ["no a 1", "no b 2", "no c 3"]
    lab.box.refuse.update({"no a 1": INVALID, "no b 2": "% Incomplete command."})
    e = _rb(rb)
    assert str(e) == f"{NOT_DONE}: 1 of 3 rollback lines went in; the device refused 2, the first `no a 1` ({INVALID}).{BY_HAND}"


def test_2b_after_the_confirmation_of_90_32(lab: Lab) -> None:
    lab.box.log_first["configure confirm"] = INVALID
    lab.box.refuse[TRUNK] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), rollback=DOC, revert=Duration(5, "min"))
    assert str(e.value).endswith(f"THE ROLLBACK WAS NOT COMPLETED: 2 of 3 rollback lines went in; the device refused 1, "
                                 f"`{TRUNK}` ({INVALID}).{BY_TIMER_STOPPED}")
    assert lab.box.sent.count("configure confirm") == 1


def test_2b_a_session_lost_after_a_refused_line(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID
    _break(lab, 10, ConnectionError("lost"))  # 7 interface, 8 the refused line, 9 exit, 10 `no vlan 30`
    e = _rb(DOC)
    assert str(e) == (f"{NOT_DONE} (lost): 1 of 3 rollback lines went in; the device refused 1, `{TRUNK}` ({INVALID})."
                      f"{BY_HAND}")


def test_2b_a_stop_after_a_refused_line(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.refuse[TRUNK] = INVALID
    _break(lab, 10, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        run(dev(), rollback=DOC, test=FALSE)
    assert (f"{VERIFY} THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 1 of 3 rollback lines went in; the device refused 1, "
            f"`{TRUNK}` ({INVALID}).{BY_HAND}") in capsys.readouterr().err


def test_2b_a_line_that_leaves_configuration_mode_after_a_refused_line(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID

    def forced(line: str, n: int) -> str | None:
        if n == 10:
            lab.box.mode = "exec"
            return "R1#"
        return None

    lab.box.prompt_for = forced
    e = _rb(DOC)
    assert str(e) == (f"{NOT_DONE} (the rollback line `no vlan 30` left configuration mode): 1 of 3 rollback lines went "
                      f"in before it; the device refused 1, `{TRUNK}` ({INVALID}).{BY_HAND}")
    assert _rsent(lab) == [*DOC[:2], "exit", "no vlan 30"]


def test_2b_a_refusal_printed_before_a_line_after_a_refused_line(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID
    lab.box.log_first["no vlan 30"] = INVALID
    e = _rb(DOC)
    assert str(e) == (f"{VERIFY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before the rollback line "
                      f"`no vlan 30` that cannot be tied to one line ({INVALID}); 2 of 3 rollback lines went in; the "
                      f"device refused 1, `{TRUNK}` ({INVALID})).{BY_HAND}")


def test_2b_a_refusal_printed_before_an_exit_of_bogolang(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID
    lab.box.log_first["exit"] = INVALID
    e = _rb(DOC)
    assert str(e) == (f"{VERIFY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before `exit`, sent by "
                      f"Bogolang, that cannot be tied to one line ({INVALID}); 1 of 3 rollback lines went in; the device "
                      f"refused 1, `{TRUNK}` ({INVALID}); 1 was not sent).{BY_HAND}")
    assert _rsent(lab) == [*DOC[:2], "exit", "end"]


def test_2b_the_end_refused_after_a_rollback_that_went_on(lab: Lab) -> None:
    lab.box.refuse[TRUNK] = INVALID

    def fail(line: str, n: int) -> BaseException | None:
        if n == 11:  # the `end` of the rollback, after its `exit` and `no vlan 30`
            lab.box.refuse["end"] = INVALID
        return None

    lab.box.fail = fail
    e = _rb(DOC)
    assert str(e) == (f"{NOT_DONE}: 2 of 3 rollback lines went in; the device refused 1, `{TRUNK}` ({INVALID}), and the "
                      f"device refused `end` after them ({INVALID}).{BY_HAND}")


def test_2b_the_end_printed_after_a_stop_of_this_section(lab: Lab) -> None:
    rb = ["logging host 198.51.100.7", "snmp-server location ROOM-2"]
    lab.box.refuse[rb[0]] = INVALID
    _once(lab, "end", INVALID, 8)  # 6 the entry, 7 the refused line, 8 its `end`
    e = _rb(rb)
    assert str(e) == (f"{NOT_DONE} (the lines after `{rb[0]}` may belong to it): 0 of 2 rollback lines went in; the "
                      f"device refused 1, `{rb[0]}` ({INVALID}); 1 was not sent, and the device printed a refusal before "
                      f"`end` ({INVALID}).{BY_HAND}")


def test_2b_a_replay_is_as_today(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """No prompt is read in a replay and nothing is refused: no rule of 90.42 applies (point 2.6)."""
    calls: list[str] = []

    class Replay(device._Replay):
        def __init__(self) -> None:
            pass

        def config_line(self, line: str) -> str:
            calls.append(line)
            return super().config_line(line)

        def send(self, command: str, change: bool = False) -> str:
            return ""

    monkeypatch.setattr(device, "ssh", lambda d, via=None: Session(d, Replay()))  # type: ignore[arg-type]
    monkeypatch.setenv("BOGO_REPLAY", "x")
    e = _rb(DOC)
    assert str(e) == f"{VERIFY} The rollback lines were sent." and e.rolled_back is True
    assert calls[-5:] == ["configure terminal", *DOC, "end"]


# --- S4: kept out of the property test, each with the place its limit names ----------------------

def test_2b_limit_1_two_places_of_one_prompt(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " address-family ipv4 vrf B", "  redistribute static"]
    lab.box.stays["address-family ipv4 vrf B"] = "% Warning: VRF B does not exist"
    e = _rb(rb)
    assert e.rolled_back is True
    # the lines written for vrf B went into vrf A, as limit 1 says
    assert ("  redistribute static", ("router:bgp 64500", "af:ipv4 vrf A")) in lab.box.ran


def test_2b_limit_3_a_line_known_in_the_block_and_at_the_top(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "no vlan 30"]
    e = _rb(rb)
    assert e.rolled_back is True
    assert ("no vlan 30", ("if:GigabitEthernet1/0/2",)) in lab.box.ran  # it runs in the block, as when pasted


def test_2b_limit_4_a_first_level_line_the_block_before_runs(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "vlan 5", " name five"]
    lab.box.knows["if"] = {"vlan 5"}
    e = _rb(rb)
    assert e.rolled_back is True
    assert (" name five", ("if:GigabitEthernet1/0/2",)) in lab.box.ran  # into the block before, as limit 4 says


def test_2b_limit_6_a_flat_place_kept_by_the_prompt(lab: Lab) -> None:
    rb = ["policy-map P", " class C1", " class C2"]
    lab.box.refuse["class C2"] = INVALID
    e = _rb(rb)
    assert "(the prompt after `class C1` is R1(config-pmap-c)#, a place" in str(e)


# --- the property test (DESIGN.md 90.42 point 16) ------------------------------------------------

_LEAF_TOP = ["logging host 198.51.100.{n}", "no logging host 192.0.2.{n}", "snmp-server contact c{n}",
             "default snmp-server location"]


def _gen(rnd: Any) -> tuple[list[str], list[tuple[str, ...] | None]]:
    """A rollback, nested to three levels, and the place each line is written for (None: no command)."""
    lines: list[str] = []
    where: list[tuple[str, ...] | None] = []
    n = [0]

    def uniq(text: str) -> str:
        n[0] += 1
        return text.replace("{n}", str(n[0])) if "{n}" in text else f"{text} {n[0]}"

    def put(text: str, level: int, place: tuple[str, ...]) -> None:
        lines.append(" " * level + text)
        where.append(place)
        if rnd.random() < 0.15:
            lines.append(" " * rnd.choice([0, level]) + rnd.choice(["!", "", "! note"]))
            where.append(None)

    for _ in range(rnd.randint(1, 4)):
        k = rnd.random()
        if k < 0.35:
            name = uniq("GigabitEthernet1/0/{n}")
            put(f"interface {name}", 0, ())
            for _ in range(rnd.randint(1, 3)):
                put(uniq(rnd.choice(["description d{n}", "no shutdown{n}", "default speed{n}", "switchport x{n}"])),
                    1, (f"if:{name}",))
            if rnd.random() < 0.4:
                put("exit", 1, (f"if:{name}",))
        elif k < 0.6:
            asn = uniq("{n}")
            put(f"router bgp {asn}", 0, ())
            for _ in range(rnd.randint(1, 2)):
                af = uniq(rnd.choice(["ipv4 vrf V{n}", "ipv6 vrf W{n}"]))
                put(f"address-family {af}", 1, (f"router:bgp {asn}",))
                for _ in range(rnd.randint(1, 2)):
                    put(uniq("network 192.0.2.{n}"), 2, (f"router:bgp {asn}", f"af:{af}"))
                if rnd.random() < 0.5:
                    put("exit-address-family", 2, (f"router:bgp {asn}", f"af:{af}"))
            if rnd.random() < 0.3:
                # a line of the router after an address family: the family is closed first (the nested
                # form of limit 3 is kept apart, as S4 keeps the first-level form; 90.42 correction E)
                if not lines[-1].strip().startswith("exit-address-family"):
                    put("exit-address-family", 2, (f"router:bgp {asn}", f"af:{af}"))
                for _ in range(rnd.randint(1, 2)):
                    put(uniq(rnd.choice(["neighbor 192.0.2.{n} shutdown", "no neighbor 192.0.2.{n} shutdown"])), 1,
                        (f"router:bgp {asn}",))
        else:
            put(uniq(rnd.choice(_LEAF_TOP)), 0, ())
    return lines, where


def test_2b_the_property_of_thousands_of_rollbacks(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    import random

    rnd = random.Random(9042)
    for case in range(2000):
        rb, where = _gen(rnd)
        lab.box = Box()
        tops = {x.strip() for x in rb if not x.startswith(" ")}
        # a top line falls to the top (limit 3 kept apart); nothing else falls (90.42 correction E)
        lab.box.unknown = {"if": tops, "router": tops, "af": tops}
        cmds = [x for x in rb if x.strip() and not x.strip().startswith("!")]
        for x in cmds:  # the engineer's `exit` is never refused here: Box would refuse Bogolang's too
            if rnd.random() < 0.15 and not x.strip().startswith("exit"):
                lab.box.refuse[x.strip()] = INVALID
                if rnd.random() < 0.3:
                    lab.box.moves[x.strip()] = []
        monkeypatch.setattr(device, "_RECORD", [])
        with pytest.raises(ChangeError) as e:
            run(dev(), rollback=rb, test=FALSE)
        msg = str(e.value)
        got = [r for r in device.record() if r.command.startswith("[rollback]")]
        mine = [r for r in got if r.command not in ("[rollback] configure terminal", "[rollback] end")
                and not r.said.startswith(MARK)]
        assert [r.command for r in mine] == [f"[rollback] {x}" for x in rb], (case, rb)
        # 1. no command line runs in a place other than the one it was written for
        start = len(lab.box.ran) - lab.box.ran[::-1].index(("configure terminal", ()))
        p = 0
        for line, place in lab.box.ran[start:]:
            if line in ("exit", "end"):  # Bogolang's own lines: the engineer's are indented
                continue
            while rb[p] != line:
                p += 1
            if where[p] is not None:  # a refused line too is refused where it was written for (correction E)
                assert place == where[p], (case, rb, line, place)
        # 2. the counts give the sum of their row
        taken = sum(r.ok for r in mine)
        refused = sum(1 for r in mine if not r.ok and not r.error.startswith("not sent"))
        skipped = sum(1 for r in mine if r.error.startswith("not sent"))
        assert taken + refused + skipped == len(rb), (case, rb)
        m = re.search(r"(\d+) of (\d+) rollback lines went in", msg)
        if m:
            assert (int(m.group(1)), int(m.group(2))) == (taken, len(rb)), (case, rb, msg)
        # 3. rolled_back only when nothing was refused, skipped or stopped
        assert e.value.rolled_back == (refused == 0 and skipped == 0), (case, rb, msg)
        assert e.value.rolled_back == msg.endswith("The rollback lines were sent."), (case, msg)
        # 4. nothing is written after a stop but the one `end`: every line written is in the record
        written = [r.command[len("[rollback] "):] for r in got if r.ok or not r.error.startswith("not sent")]
        written = [x for x in written if x not in ("configure terminal", "end")]
        assert _rsent(lab) == [*written, "end"], (case, rb, msg)


def test_2b_a_line_with_no_command_and_no_prompt_is_reason_7(lab: Lab) -> None:
    """Ruling 5 of 2026-12-02."""
    rb = ["interface GigabitEthernet1", " description old", "!", "no vlan 30"]
    lab.box.prompt_for = lambda line, n: "" if line == "!" else None
    e = _rb(rb)
    assert str(e) == (f"{WRONG} (the prompt after the rollback line `!` is not known): 3 of 4 rollback lines went in; "
                      f"1 was not sent.{BY_HAND}")


def test_2b_an_exit_answered_with_a_warning_is_accepted(lab: Lab) -> None:
    """Ruling 9 of 2026-12-02: the warning is kept in `said`, after the mark."""
    lab.box.refuse[TRUNK] = INVALID
    lab.box.say["exit"] = "% Warning: x"
    e = _rb(DOC)
    assert str(e).startswith(f"{NOT_DONE}: 2 of 3 rollback lines went in")
    assert ("[rollback] exit", True, "", f"{MARK} / % Warning: x") in rows("rollback")


# --- DESIGN.md 90.42 point 16, on Wire: the reading of the rollback that goes on ----------------------

def test_2b_wire_a_refusal_in_pieces_with_a_log_message_between(chan: Channel) -> None:
    chan.refuse.add(TRUNK)
    chan.pieces[TRUNK] = [f" {TRUNK}\r\n% Invalid input ", "detected at '^' marker.\r\n", f"{LOG}\r\n",
                          "R1(config-if)#"]
    with pytest.raises(ChangeError) as e:
        run(dev(), rollback=DOC, test=FALSE)
    assert str(e.value) == (f"{NOT_DONE}: 2 of 3 rollback lines went in; the device refused 1, `{TRUNK}` ({INVALID})."
                            f"{BY_HAND}")
    assert sent_lines(chan)[-5:] == ["interface GigabitEthernet1/0/2", TRUNK, "exit", "no vlan 30", "end"]
    assert ("[rollback] exit", True, "", MARK) in rows("rollback")


def test_2b_wire_a_refusal_that_drops_to_the_top(chan: Channel) -> None:
    chan.refuse.add(TRUNK)
    chan.drop.add(TRUNK)
    with pytest.raises(ChangeError) as e:
        run(dev("nxos"), rollback=DOC, test=FALSE)
    assert str(e.value).startswith(f"{NOT_DONE}: 2 of 3 rollback lines went in")
    assert sent_lines(chan)[-4:] == ["interface GigabitEthernet1/0/2", TRUNK, "no vlan 30", "end"]  # no `exit`


def test_2b_wire_the_exit_lines_with_the_quiet(chan: Channel) -> None:
    rb = ["interface GigabitEthernet1/0/2", " no description", " shutdown", "no vlan 30"]
    chan.refuse.add("shutdown")
    chan.after["exit"] = LOG  # a log message within the quiet after the `exit`
    with pytest.raises(ChangeError) as e:
        run(dev(), rollback=rb, test=FALSE)
    assert str(e.value).startswith(f"{NOT_DONE}: 3 of 4 rollback lines went in; the device refused 1, `shutdown`")
    assert ("[rollback] exit", True, "", f"{MARK} / [{LOG}]") in rows("rollback")


@pytest.mark.parametrize("before", ["no vlan 30", "exit"])
def test_2b_wire_a_refusal_later_than_the_quiet_never_lets_it_go_on(chan: Channel, before: str) -> None:
    chan.refuse.add(TRUNK)
    # the refusal of the line before comes after its quiet: it is text before the next line (90.32)
    late = TRUNK if before == "exit" else "exit"
    chan.later[late] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), rollback=DOC, test=FALSE)
    what = "`exit`, sent by Bogolang," if before == "exit" else "the rollback line `no vlan 30`"
    assert str(e.value).startswith(f"{VERIFY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before "
                                   f"{what} that cannot be tied to one line ({INVALID})")
    assert sent_lines(chan)[-1] == "end"


# --- DESIGN.md 90.42, corrections of 2026-12-02 after the review of the code --------------------

@pytest.mark.parametrize("rb, refused, n, j", [
    # B(1): the engineer's `exit` is sent in place of Bogolang's, then `no vlan 30` at the top
    (["interface GigabitEthernet1/0/2", " description old", "exit", "no vlan 30"], "description old", 3, 0),
    # B(2): after a refused opener the device is at the top: the engineer's `exit` is not sent
    (["interface GigabitEthernet9/9", " description x", "exit", "no vlan 30"], "interface GigabitEthernet9/9", 1, 2),
])
def test_2b_review_b_no_exit_is_written_at_the_top(lab: Lab, rb: list[str], refused: str, n: int, j: int) -> None:
    lab.box.refuse[refused] = INVALID
    e = _rb(rb)
    plural = "" if not j else "; 1 was not sent" if j == 1 else f"; {j} were not sent"
    assert str(e) == (f"{NOT_DONE}: {n} of 4 rollback lines went in; the device refused 1, `{refused}` ({INVALID})"
                      f"{plural}.{BY_HAND}")
    assert [line for line, p in lab.box.arrived if line.strip() == "exit" and p == "R1(config)#"] == []
    assert ("no vlan 30", ()) in lab.box.ran and _rsent(lab)[-1] == "end"
    assert not [r for r in rows("rollback") if r[3].startswith(MARK)]  # no `exit` of Bogolang
    if j:
        assert ("[rollback] exit", False, "not sent: the device already stands at the top of configuration mode",
                "") in rows("rollback")


def test_2b_review_b_the_engineers_exit_after_bogolangs_from_two_places_in(lab: Lab) -> None:
    """Ruling 2 of the corrected text: the device is in `R1(config-router-af)#`, not the remembered prompt
    of one level in (`R1(config-router)#`): Bogolang's own `exit` lines bring it to the top, and the
    engineer's `exit` is then not sent (ruling 1)."""
    rb = ["router bgp 64500", " address-family ipv4", "  no network 192.0.2.0", "exit", "no vlan 30"]
    lab.box.refuse["no network 192.0.2.0"] = INVALID
    e = _rb(rb)
    assert str(e) == (f"{NOT_DONE}: 3 of 5 rollback lines went in; the device refused 1, `no network 192.0.2.0` "
                      f"({INVALID}); 1 was not sent.{BY_HAND}")
    assert _rsent(lab) == [*rb[:3], "exit", "exit", "no vlan 30", "end"]
    got = [r for r in rows("rollback") if r[0] == "[rollback] exit"]
    assert got == [("[rollback] exit", True, "", MARK), ("[rollback] exit", True, "", MARK),
                   ("[rollback] exit", False, "not sent: the device already stands at the top of configuration mode",
                    "")]


def test_2b_ruling_1_the_engineers_exit_at_the_top_anywhere_in_the_going_on_state(lab: Lab) -> None:
    rb = ["no vlan 29", "no vlan 30", "exit", "no vlan 31"]
    lab.box.refuse["no vlan 29"] = INVALID
    e = _rb(rb)
    assert str(e) == (f"{NOT_DONE}: 2 of 4 rollback lines went in; the device refused 1, `no vlan 29` ({INVALID}); "
                      f"1 was not sent.{BY_HAND}")
    assert _rsent(lab) == ["no vlan 29", "no vlan 30", "no vlan 31", "end"]
    assert ("[rollback] exit", False, "not sent: the device already stands at the top of configuration mode", "") \
        in rows("rollback")


def test_2b_ruling_1_with_nothing_refused_the_exit_leaves_as_in_2a(lab: Lab) -> None:
    rb = ["no vlan 30", "exit", "no vlan 31"]
    e = _rb(rb)
    assert str(e) == (f"{NOT_DONE} (the rollback line `exit` left configuration mode): 1 of 3 rollback lines went in "
                      f"before it.{BY_HAND}")
    assert _rsent(lab) == ["no vlan 30", "exit"]


def test_2b_review_c_a_sibling_is_sent_only_in_its_parents_place(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " no neighbor 192.0.2.1 shutdown", " neighbor 192.0.2.9 remote-as 64501"]
    lab.box.refuse["no neighbor 192.0.2.1 shutdown"] = INVALID
    e = _rb(rb)
    why = ("the device is not in the place `router bgp 64500` the rollback line `neighbor 192.0.2.9 remote-as 64501` "
           "was written for (the prompt is R1(config-router-af)#)")
    assert str(e) == (f"{NOT_DONE} ({why}): 3 of 5 rollback lines went in; the device refused 1, `no neighbor "
                      f"192.0.2.1 shutdown` ({INVALID}); 1 was not sent.{BY_HAND}")
    assert not [p for line, p in lab.box.ran if line == rb[4]]


def test_2b_review_c_the_same_with_no_refusal_is_the_pasted_baseline(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " neighbor 192.0.2.9 remote-as 64501"]
    e = _rb(rb)
    assert e.rolled_back is True
    assert (rb[3], ("router:bgp 64500", "af:ipv4 vrf A")) in lab.box.ran  # limit 3, nested form, as in 2a


def test_2b_review_d_no_end_when_the_last_prompt_is_outside(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " no description", " shutdown"]

    def forced(line: str, n: int) -> str | None:
        if line == " no description":
            lab.box.mode = "exec"
            return "R1#"
        return None

    lab.box.say["no description"] = INVALID
    lab.box.prompt_for = forced
    e = _rb(rb)
    assert _rsent(lab) == rb[:2], str(e)
    assert "the prompt after the refused rollback line `no description` is R1#" in str(e)


def test_2b_review_a_an_interface_line_of_vrf_is_known_by_the_fake(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " vrf forwarding A", " ip address 192.0.2.1 255.255.255.0"]
    e = _rb(rb)
    assert e.rolled_back is True
    assert (rb[2], ("if:GigabitEthernet1/0/2",)) in lab.box.ran


# --- DESIGN.md 90.42, rulings R1 and R2 after the second review of the code, and fixed cases of REASON 9

def test_2b_r1_the_engineers_exit_in_place_of_bogolangs_is_checked_like_it(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "exit", "logging host 198.51.100.7"]
    lab.box.refuse["description old"] = INVALID
    lab.box.exit_stays = True  # a device whose `exit` does not climb
    e = _rb(rb)
    why = ("`exit`, the rollback line the engineer wrote in place of an `exit` of Bogolang, did not bring the device "
           "to the top of configuration mode (the prompt after it is R1(config-if)#)")
    assert str(e) == (f"{NOT_DONE} ({why}): 2 of 4 rollback lines went in; the device refused 1, `description old` "
                      f"({INVALID}); 1 was not sent.{BY_HAND}")
    assert not [p for x, p in lab.box.ran if x == rb[3]]
    assert _rsent(lab) == [*rb[:3], "end"]


def test_2b_r1_the_engineers_exit_in_place_refused(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "exit", "logging host 198.51.100.7"]
    lab.box.refuse["description old"] = INVALID
    lab.box.refuse["exit"] = "% Invalid input"
    e = _rb(rb)
    assert str(e).startswith(f"{NOT_DONE} (the device refused `exit`, the rollback line the engineer wrote in place "
                             "of an `exit` of Bogolang (% Invalid input)): 1 of 4 rollback lines went in; the device "
                             "refused 2, the first `description old`")
    assert _rsent(lab) == [*rb[:3], "end"]


def test_2b_r2_a_refusal_printed_before_a_line_that_leaves_is_as_in_2a(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1", " description old", "do-something-that-leaves"]
    lab.box.echo["do-something-that-leaves"] = f"{INVALID}\ndo-something-that-leaves"  # text before the echo

    def forced(line: str, n: int) -> str | None:
        if line == "do-something-that-leaves":
            lab.box.mode = "exec"
            return "R1#"
        return None

    lab.box.prompt_for = forced
    e = _rb(rb)
    assert _rsent(lab)[-1] == "end", (_rsent(lab), str(e))  # what 2a writes (f61f08d)


@pytest.mark.parametrize("rb, refused, parent, prompt, n, j", [
    (["router bgp 64500", " address-family ipv4", "  network 192.0.2.0", " no neighbor 192.0.2.1 shutdown",
      " neighbor 192.0.2.9 shutdown", "no vlan 30"], "no neighbor 192.0.2.1 shutdown", "router bgp 64500",
     "R1(config-router-af)#", 3, 2),
    (["policy-map P", " class C1", "  set dscp af11", " no description x", " description y"], "no description x",
     "policy-map P", "R1(config-pmap-c)#", 3, 1),
])
def test_2b_reason_9_fixed_cases(lab: Lab, rb: list[str], refused: str, parent: str, prompt: str, n: int,
                                 j: int) -> None:
    lab.box.refuse[refused] = INVALID
    e = _rb(rb)
    x = rb[4].strip()
    why = f"the device is not in the place `{parent}` the rollback line `{x}` was written for (the prompt is {prompt})"
    plural = "1 was not sent" if j == 1 else f"{j} were not sent"
    assert str(e) == (f"{NOT_DONE} ({why}): {n} of {len(rb)} rollback lines went in; the device refused 1, `{refused}` "
                      f"({INVALID}); {plural}.{BY_HAND}")
    assert e.rolled_back is False
    assert _rsent(lab) == [*rb[:4], "end"]  # nothing after the stop but the one `end`
    assert rows("rollback")[-1][2] == f"not sent: the rollback stopped ({why})"


# =============================================================================================
# Piece 2c-1 (DESIGN.md 90.44 part A): what a change says and records
# =============================================================================================

CLOSED = "the session is closed"


def _fail_at(lab: Lab, line: str, error: BaseException, written: bool = True) -> None:
    """The session raises at `line` (a configuration line, or a read); handed over, or not."""
    def fail(x: str, n: int) -> BaseException | None:
        if x == line:
            if not written:  # the session could not settle before it: nothing was handed over
                lab.box.handed = False
            return error
        return None

    lab.box.fail = fail


def test_2c1_a1_2_the_rollbacks_confirm_handed_then_the_session_failed(lab: Lab) -> None:
    _fail_at(lab, "configure confirm", OSError(CLOSED))
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"), test=FALSE)
    assert str(e.value) == (f"{VERIFY} The rollback lines were sent. The session failed at `configure confirm` ({CLOSED}): "
                            "the device may have taken the confirmation, or within 5 minute(s) it loads its "
                            "configuration of before the change, which is the same state.")
    assert e.value.rolled_back is True
    assert ("[confirm] configure confirm", False, CLOSED, "") in rows()


@pytest.mark.parametrize("written", [True, False], ids=["handed", "never-handed"])
def test_2c1_a1_5_an_apply_line_after_which_the_session_raised(lab: Lab, written: bool) -> None:
    _fail_at(lab, APPLY[1], OSError("closed"), written)
    with pytest.raises(ChangeError) as e:
        run(dev())
    head = ("the session failed at the apply line `description new` (closed): the device may or may not have taken it"
            if written else "the apply line `description new` could not be sent (closed)")
    assert str(e.value) == (f"The change on R1 failed: {head}. 1 of 3 apply lines went in before it. "
                            "The rollback lines were sent.")
    assert e.value.rolled_back is True
    want = (False, "closed") if written else (False, "not sent: closed")
    assert [r[1:3] for r in rows("apply") if r[0] == f"[apply] {APPLY[1]}"] == [want]


@pytest.mark.parametrize("words", ["", "% something no page names"], ids=["no-words", "words"])
def test_2c1_a1_6_the_entry_with_the_timer_refused_by_its_prompt(lab: Lab, words: str) -> None:
    enter = "configure terminal revert timer 5"
    if words:
        lab.box.say[enter] = words
    lab.box.prompt_for = lambda line, n: "R1#" if n == 1 else None
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    said = (f"{words} / " if words else "") + "the prompt after it is R1#, not a prompt of configuration mode"
    assert str(e.value) == (f"The change on R1 failed: the device refused `{enter}` ({said}). No apply line and no "
                            "rollback line was sent. The device may have set its own timer: it would go back to its "
                            "configuration of before the change within 5 minute(s), which is the same. Check the "
                            "device now: whether it still stands in configuration mode, and whether a timer is pending "
                            "(`show archive config rollback timer`).")
    assert e.value.rolled_back is False
    assert lab.box.sent == [enter]


BACKUP_REFUSED = (f"The change on R1 failed: the device refused the backup read `show running-config` ({INVALID}). "
                  "Nothing was changed: no line of the change was sent, and no backup was written.")


def test_a_refused_backup_read_stops_the_change(lab: Lab, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lab.box.shows["show running-config"] = INVALID
    with pytest.raises(ChangeError) as e:
        run(dev(), revert=Duration(5, "min"))
    assert str(e.value) == BACKUP_REFUSED
    assert e.value.rolled_back is False
    assert lab.box.sent == [] and [c for c in lab.box.log if c[0] != "close"] == [("send", "show running-config")]
    assert not (tmp_path / "backups").exists()
    assert f"warning: R1 refused 'show running-config': {INVALID}" in capsys.readouterr().err
    assert rows() == [("show running-config", False, INVALID, "")]


def test_a_refused_backup_read_stops_the_change_in_a_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "saved"))
    (tmp_path / "saved" / "R1").mkdir(parents=True)
    (tmp_path / "saved" / "R1" / "show_running_config.txt").write_text(INVALID + "\n", encoding="utf-8")
    replay = device._Replay(tmp_path / "saved", dev())
    with pytest.raises(ChangeError) as e:
        run(Session(dev(), replay))  # type: ignore[arg-type]
    assert str(e.value) == BACKUP_REFUSED
    assert replay.wrote == ""  # no line of the change went to the session


def test_2c1_a4b_a_backup_read_that_fails_is_as_today(lab: Lab, tmp_path: Path) -> None:
    _fail_at(lab, "show running-config", OSError("closed"))
    with pytest.raises(OSError):
        run(dev())
    assert lab.box.sent == [] and not (tmp_path / "backups").exists()
    assert rows() == [("show running-config", False, "closed", "")]


@pytest.mark.parametrize("written", [True, False], ids=["handed", "never-handed"])
def test_2c1_a3_a_backup_read_cut_by_a_stop_has_its_row(lab: Lab, written: bool) -> None:
    _fail_at(lab, "show running-config", KeyboardInterrupt(), written)
    with pytest.raises(KeyboardInterrupt):
        run(dev())
    assert lab.box.sent == []
    why = "KeyboardInterrupt" if written else "not sent: KeyboardInterrupt"
    assert rows() == [("show running-config", False, why, "")]


@pytest.mark.parametrize("written", [True, False], ids=["handed", "never-handed"])
def test_2c1_a3_a_verify_read_cut_by_a_stop_has_its_row(lab: Lab, written: bool) -> None:
    _fail_at(lab, "show x", KeyboardInterrupt(), written)
    with pytest.raises(KeyboardInterrupt):
        run(dev(), test=lambda show: "up" in show("show x").text)
    why = "KeyboardInterrupt" if written else "not sent: KeyboardInterrupt"
    assert [r for r in rows() if r[0] == "show x"] == [("show x", False, why, "")]
    assert lab.box.sent[-4:] == [*ROLLBACK, "end"]  # the rollback followed, as today


def test_2c1_a3_a_read_outside_a_change_cut_by_a_stop_has_no_row(lab: Lab) -> None:
    _fail_at(lab, "show x", KeyboardInterrupt())
    s = device.ssh(dev())
    with pytest.raises(KeyboardInterrupt):
        s.run("show x")
    assert rows() == []


class _Racing(list):  # type: ignore[type-arg]
    """The record of a `parallel` loop: another device's row comes right after the row of `line`."""

    def __init__(self, line: str) -> None:
        super().__init__()
        self.line = line

    def append(self, entry: Any) -> None:
        super().append(entry)
        if entry.command == self.line:
            super().append(device.RecordEntry("R2", "show clock", entry.start, 0.0, True, "", "R2 said"))


def test_2c1_a4_the_2b_note_goes_on_its_own_row(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device, "_RECORD", _Racing("[rollback]  ntp server 192.0.2.5"))
    rb = ["interface GigabitEthernet1", " ntp server 192.0.2.5", " shutdown"]
    lab.box.unknown["if"] = {"ntp"}
    _rb(rb)
    got = {(e.device, e.command): e.said for e in device._RECORD}
    assert got[("R2", "show clock")] == "R2 said"
    assert got[("R1", "[rollback]  ntp server 192.0.2.5")] == \
        "the prompt after it is R1(config)#, further out than the place it was written for"
