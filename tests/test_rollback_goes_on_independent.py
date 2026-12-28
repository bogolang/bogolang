"""Piece 2b of 0.3.0 (DESIGN.md 90.42): the rollback that goes on. Independent tests.

Written from the contract (DESIGN.md 90.42, with 90.25 to 90.41 for the words of piece 2a) before
the code of piece 2b, by a worker that did not read the rollback code of bogolang/change.py.

Nothing here connects anywhere. Most tests run on `Rack`, a fake device that keeps a TRUE place: a
stack of places (`if:GigabitEthernet1/0/2`, `router:bgp 64500`, `af:ipv4 vrf A`), each with its
prompt text. It knows where each line really ran (`arrived`), so a test can say "this line ran in
the place it was written for" without trusting the prompt. The few tests about reading (DESIGN.md
90.42 point 16, "On `Wire`") run the SSH package's real reading over the honest fake `Wire` of
tests/test_change_record_independent.py, imported, not edited.

Where the contract gives one outcome, the test asserts it word for word. Where it leaves a choice,
the test takes the most literal reading and says so in a comment marked AMBIGUOUS.
"""
from __future__ import annotations

import random
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import in_main, make_build
from netmiko.exceptions import ReadTimeout as NetmikoReadTimeout
from test_junos_change_independent import TIMER3, until

from bogolang import change as change_mod
from bogolang import device
from bogolang.change import ChangeError, __bogo_change__
from bogolang.device import Device, Session
from bogolang.diag import render
from bogolang.net import IP
from bogolang.units import Duration

INVALID = "% Invalid input detected at '^' marker."
ENTER = "Enter configuration commands, one per line.  End with CNTL/Z."

# --- the places the fake knows ---------------------------------------------------------------------
# (first words, kind of place, mode text in the prompt). A line that starts with `no` or `default`
# never opens a place.
TOP_OPENERS = [("ip access-list", "acl", "config-ext-nacl"), ("vsan database", "vsandb", "config-vsan-db"),
               ("interface", "if", "config-if"), ("vlan", "vlan", "config-vlan"),
               ("router", "router", "config-router"), ("policy-map", "pmap", "config-pmap"),
               ("line", "line", "config-line"), ("object", "obj", "config-network-object")]
CHILD_OPENERS = {"router": [("address-family", "af", "config-router-af")],
                 "pmap": [("class", "pmapc", "config-pmap-c")],
                 "pmapc": [("police", "police", "config-pmap-c-police")]}


def _opener(text: str, table: list[tuple[str, str, str]]) -> tuple[str, str, str] | None:
    """(place id, kind, mode) when the line opens a place of this table, else None."""
    words = text.split()
    if not words or words[0].lower() in ("no", "default"):
        return None
    for first, kind, mode in table:
        fw = first.split()
        if [w.lower() for w in words[:len(fw)]] == fw:
            return f"{kind}:{' '.join(words[len(fw):])}", kind, mode
    return None


def place_id(text: str) -> str:
    """The id the fake gives the place a line opens (top openers and child openers alike)."""
    for table in [TOP_OPENERS, *CHILD_OPENERS.values()]:
        got = _opener(text.strip(), table)
        if got:
            return got[0]
    raise AssertionError(f"not an opener: {text!r}")


class Rack:
    """A Cisco-like device with a true place (DESIGN.md 90.42 point 16).

    It echoes each line, prints its answer, then the prompt of where it stands. Behaviours are set
    per line (keys are the line without its leading white space):
      refuse[k]      the device refuses the line, with these words
      refuse_to[k]   where a refused line leaves the device: "stay" (default), "top", "up" (one place up)
      refuse_at[(k, n)]  the n-th time only
      say[k]         taken, with these words (a warning); the line does what it does
      no_enter[k]    taken with these words, runs where the device is, opens nothing
      top_only       lines known only at the top: from a place they fall through to the top
      known_in[k]    the kind of place ("if", "router", ... or "top") that knows the line; it runs in the
                     nearest such place, and opens nothing
      moves[k]       "top": after this taken line the device stands at the top
      exit_do[n]     what the n-th `exit` does: "up" (default), "stay", "top", "out", "refuse"
      prompt_at[(k, n)]  the prompt printed after the n-th such line ("" = none); the place is unchanged
      raise_at[(k, n)]   an error raised when the n-th such line is written
      unhanded       (k, n) whose prompt was lost before the line was handed over (not written)
      before_at[(k, n)]  text printed before the echo of the n-th such line
      cost_at[(k, n)]    seconds the n-th such line lasts, on the false clock of the timer guard
    `arrived` holds (line, true place, "ran" or "refused") for every configuration line.
    """

    def __init__(self, name: str = "R1") -> None:
        self.name = name
        self.platform = "iosxe"
        self.mode = "exec"
        self.stack: list[tuple[str, str, str]] = []  # (place id, kind, mode), deepest last
        self.refuse: dict[str, str] = {}
        self.refuse_to: dict[str, str] = {}
        self.refuse_at: dict[tuple[str, int], str] = {}
        self.say: dict[str, str] = {}
        self.no_enter: dict[str, str] = {}
        self.top_only: set[str] = set()
        self.known_in: dict[str, str] = {}
        self.moves: dict[str, str] = {}
        self.exit_do: dict[int, str] = {}
        self.prompt_at: dict[tuple[str, int], str] = {}
        self.raise_at: dict[tuple[str, int], BaseException] = {}
        self.unhanded: set[tuple[str, int]] = set()
        self.before_at: dict[tuple[str, int], str] = {}
        self.cost_at: dict[tuple[str, int], float] = {}
        self.clock: list[float] | None = None
        self.exits = 0
        self.seen: dict[str, int] = {}
        self.sent: list[str] = []
        self.arrived: list[tuple[str, tuple[str, ...], str]] = []
        self.reads: list[tuple[str, bool]] = []
        self.log: list[tuple[str, ...]] = []
        self.shows: dict[str, str] = {"show running-config": "hostname R1\n!\nend\n"}
        # what the session reads on its transport (as on Box, DESIGN.md 90.31 to 90.40)
        self.last_prompt = ""
        self.before: tuple[str, ...] = ()
        self.wrote = ""
        self.handed = False

    def prompt(self) -> str:
        if self.mode == "exec":
            return f"{self.name}#"
        return f"{self.name}({self.stack[-1][2] if self.stack else 'config'})#"

    def here(self) -> tuple[str, ...]:
        return tuple(p[0] for p in self.stack)

    def _arr(self, line: str, verdict: str) -> None:
        self.arrived.append((line, self.here(), verdict))

    def _target(self, key: str) -> list[tuple[str, str, str]] | None:
        """The stack the line would run in (before it opens anything), or None: known nowhere here."""
        words = key.lower().split()
        if not words or words[0].startswith("!") or words[0] == "exit" or words[0].startswith("exit-"):
            return list(self.stack)
        if key in self.known_in:
            kind = self.known_in[key]
            if kind == "top":
                return []
            found = [i for i, p in enumerate(self.stack) if p[1] == kind]
            return self.stack[:found[-1] + 1] if found else None
        if _opener(key, TOP_OPENERS) is not None or key in self.top_only:
            return []
        kinds = [k for k, table in CHILD_OPENERS.items() if _opener(key, table)]
        if kinds:
            found = [i for i, p in enumerate(self.stack) if p[1] in kinds]
            return self.stack[:found[-1] + 1] if found else None
        return list(self.stack)

    def _run(self, line: str, key: str, occ: int) -> str:
        low = key.lower()
        words = low.split()
        first = words[0] if words else ""
        if key.startswith("configure terminal"):
            if self.mode == "config":  # refused inside configuration mode, as on Box (90.28)
                self._arr(line, "refused")
                return INVALID
            self.mode, self.stack = "config", []
            self._arr(line, "ran")
            return "" if self.platform == "asa" else ENTER
        if key == "configure confirm":
            self._arr(line, "ran")
            return ""
        words_refused = self.refuse_at.get((key, occ), self.refuse.get(key))
        if words_refused is not None:
            # refused in the place where it would run (its fall-through), the device stays where it was
            # unless a drop is set (DESIGN.md 90.42, correction E)
            target = self._target(key)
            place = tuple(p[0] for p in (self.stack if target is None else target))
            self.arrived.append((line, place, "refused"))
            to = self.refuse_to.get(key, "stay")
            if to == "top":
                self.stack = []
            elif to == "up" and self.stack:
                self.stack.pop()
            return words_refused
        if key == "end":
            self._arr(line, "ran")
            self.mode, self.stack = "exec", []
            return ""
        if not words or first.startswith("!"):  # a line with no command
            self._arr(line, "ran")
            if self.moves.get(key) == "top":
                self.stack = []
            return ""
        if first == "exit":
            self.exits += 1
            do = self.exit_do.get(self.exits, "up")
            self._arr(line, "refused" if do == "refuse" else "ran")
            if do == "refuse":
                return INVALID
            if do == "top":
                self.stack = []
            elif do == "out":
                self.mode, self.stack = "exec", []
            elif do == "up":
                if self.stack:
                    self.stack.pop()
                else:
                    self.mode = "exec"
            return self.say.get(key, "")
        if first.startswith("exit-"):
            if not self.stack:
                self._arr(line, "refused")
                return INVALID
            self._arr(line, "ran")
            self.stack.pop()
            return ""
        if key in self.no_enter:
            self._arr(line, "ran")
            return self.no_enter[key]
        if first == "hostname" and len(words) > 1:
            self._arr(line, "ran")
            self.name = key.split()[1]
            return self.say.get(key, "")
        top = _opener(key, TOP_OPENERS)
        child: tuple[str, str, str] | None = None
        if key in self.known_in:
            kind = self.known_in[key]
            if kind == "top":
                self.stack = []
            else:
                found = [i for i, p in enumerate(self.stack) if p[1] == kind]
                if not found:
                    self._arr(line, "refused")
                    return INVALID
                self.stack = self.stack[:found[-1] + 1]
            top = None
        elif top is not None or key in self.top_only:
            self.stack = []  # known at the top only: it falls through to the top
        else:
            kinds = [k for k, table in CHILD_OPENERS.items() if _opener(key, table)]
            if kinds:
                found = [i for i, p in enumerate(self.stack) if p[1] in kinds]
                if not found:  # a child opener known in no place it stands in
                    self._arr(line, "refused")
                    return INVALID
                self.stack = self.stack[:found[-1] + 1]
                child = _opener(key, CHILD_OPENERS[self.stack[-1][1]])
        self._arr(line, "ran")
        if top is not None:
            self.stack = [top]
        elif child is not None:
            self.stack.append(child)
        if self.moves.get(key) == "top":
            self.stack = []
        return self.say.get(key, "")

    def config_line(self, line: str) -> str:
        self.log.append(("line", line))
        self.sent.append(line)
        self.last_prompt, self.wrote, self.handed = "", line, True
        key = line.strip()
        occ = self.seen[key] = self.seen.get(key, 0) + 1
        if self.clock is not None:
            self.clock[0] += self.cost_at.get((key, occ), 0.0)
        if (key, occ) in self.unhanded:
            self.handed = False
        error = self.raise_at.get((key, occ))
        if error is not None:
            raise error
        answer = self._run(line, key, occ)
        forced = self.prompt_at.get((key, occ))
        prompt = self.prompt() if forced is None else forced
        early = self.before_at.get((key, occ), "")
        parts = [x for x in (early, line, answer, prompt) if x]
        self.last_prompt = prompt
        return "\n".join(parts)

    def send(self, command: str, change: bool = False) -> str:
        self.log.append(("send", command))
        self.reads.append((command, change))
        self.last_prompt, self.wrote, self.handed = "", command, True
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
        return ""

    def send(self, command: str) -> str:
        return "set system host-name edge1\n"

    def close(self) -> None:
        pass


class Lab:
    def __init__(self) -> None:
        self.rack = Rack()
        self.junos = Junos()

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        if d.platform == "junos":
            return Session(d, self.junos)  # type: ignore[arg-type]
        self.rack.platform = d.platform
        return Session(d, self.rack)  # type: ignore[arg-type]


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-02T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_live)
    fake = Lab()
    monkeypatch.setattr(device, "ssh", fake.ssh)
    return fake


# --- driving a change, and reading what it says ---------------------------------------------------

APPLY = ["interface GigabitEthernet1/0/48", " description new"]
TRUE: Callable[[Callable[[str], Any]], bool] = lambda show: True
FALSE: Callable[[Callable[[str], Any]], bool] = lambda show: False


def dev(platform: str = "iosxe", name: str = "R1") -> Device:
    return Device(name=name, ip=IP("192.0.2.1"), platform=platform)


def run(d: Device, apply: list[str], rollback: list[str], verify: bool = True, revert: Duration | None = None,
        test: Callable[[Callable[[str], Any]], bool] = FALSE) -> Any:
    """What the rewritten block does (as in tests/test_change_record_independent.py)."""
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


def go(lab: Lab, rollback: list[str], platform: str = "iosxe", revert: Duration | None = None,
       apply: list[str] = APPLY, test: Callable[[Callable[[str], Any]], bool] = FALSE) -> ChangeError:
    with pytest.raises(ChangeError) as e:
        run(dev(platform), apply, rollback, revert=revert, test=test)
    return e.value


def rows(section: str = "") -> list[tuple[str, bool, str, str]]:
    """(command, ok, error, said) of the record, for one section or all."""
    return [(e.command, e.ok, e.error, getattr(e, "said", "<no said>")) for e in device.record()
            if not section or e.command.startswith(f"[{section}]")]


def rb_rows() -> list[tuple[str, bool, str, str]]:
    """The rows of the rollback, without the entry and `end` of the change."""
    return [r for r in rows("rollback") if r[0] not in ("[rollback] configure terminal", "[rollback] end")]


def row(line: str) -> tuple[str, bool, str, str]:
    got = [r for r in rows("rollback") if r[0] == f"[rollback] {line}"]
    assert len(got) == 1, (line, rows("rollback"))
    return got[0]


def after_entry(rack: Rack) -> list[str]:
    """What the device got after the entry of the rollback (the last plain `configure terminal`)."""
    i = max(n for n, x in enumerate(rack.sent) if x == "configure terminal")
    return rack.sent[i + 1:]


def place_of(rack: Rack, line: str) -> tuple[str, ...]:
    got = [p for (x, p, v) in rack.arrived if x == line and v == "ran"]
    assert got, (line, rack.arrived)
    return got[-1]


def arrived_lines(rack: Rack) -> list[str]:
    return [x for (x, p, v) in rack.arrived]


WHY = "The change on R1 failed: the verify line `the test` is false."
HAND = "No timer was set on the device: check it by hand now."
TIMER5 = "The device's own timer was set: it goes back to its configuration of before the change within 5 minute(s)."
CONFIRMED = "The device's timer was stopped by the confirmation: check it by hand now."
SENT_2A = f"{WHY} The rollback lines were sent."
EXIT_MARK = "[sent by Bogolang to reach the top of configuration mode]"
RAN_OUT = "the device's own timer of 5 minute(s) ran out"


def tail(k: int = 0, first: str = "", words: str = INVALID, j: int = 0) -> str:
    """The tail of point 9: each part only when its count is above zero."""
    s = ""
    if k == 1:
        s += f"; the device refused 1, `{first}` ({words})"
    elif k > 1:
        s += f"; the device refused {k}, the first `{first}` ({words})"
    if j == 1:
        s += "; 1 was not sent"
    elif j > 1:
        s += f"; {j} were not sent"
    return s


def not_done(n: int, m: int, tl: str = "", reason: str = "", e: str = "", t: str = HAND, why: str = WHY) -> str:
    head = "THE ROLLBACK WAS NOT COMPLETED" + (f" ({reason})" if reason else "")
    return f"{why} {head}: {n} of {m} rollback lines went in{tl}{e}. {t}"


def wrong_place(n: int, m: int, tl: str, reason: str, e: str = "", t: str = HAND) -> str:
    return f"{WHY} THE ROLLBACK MAY HAVE GONE INTO THE WRONG PLACE ({reason}): {n} of {m} rollback lines went in{tl}{e}. {t}"


def stopped(reason: str) -> str:
    return f"not sent: the rollback stopped ({reason})"


def timer(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """A false clock for the guard of DESIGN.md 90.36; the fake moves it by cost_at. BOGO_NOW keeps the
    wall clock still (90.37 point 3)."""
    now = [1000.0]
    monkeypatch.setattr(change_mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    lab.rack.clock = now
    return now


# The example rollback of docs/changes.md (DESIGN.md 90.42 point 9)
DOCS = ["interface GigabitEthernet1/0/2", " switchport trunk allowed vlan remove 30", "no vlan 30"]
SWITCHPORT = "switchport trunk allowed vlan remove 30"


# =============================================================================================
# Point 2: what does not change
# =============================================================================================

ALL_TAKEN = ["interface GigabitEthernet1/0/2", " description old", " shutdown", "!",
             "interface GigabitEthernet1/0/3", " description b",
             "router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0",
             " exit-address-family", "no vlan 30"]


def test_nothing_refused_or_skipped_gives_the_2a_words_and_the_same_record(lab: Lab) -> None:
    """Point 2.5 (decision 10): K = 0, S = 0, no stop: sent, said and recorded as in 2a, word for word."""
    lab.rack.top_only.add("no vlan 30")
    e = go(lab, ALL_TAKEN)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert after_entry(lab.rack) == [*ALL_TAKEN, "end"]  # no `exit` of Bogolang
    assert rb_rows() == [(f"[rollback] {x}", True, "", "") for x in ALL_TAKEN]
    # decision 3, A: the second interface block is entered, and each line ran where it was written
    assert place_of(lab.rack, " description b") == ("if:GigabitEthernet1/0/3",)
    assert place_of(lab.rack, "  network 192.0.2.0 mask 255.255.255.0") == ("router:bgp 64500", "af:ipv4")
    assert place_of(lab.rack, "no vlan 30") == ()


def test_nothing_refused_with_a_timer_confirms_as_in_2a(lab: Lab) -> None:
    lab.rack.top_only.add("no vlan 30")
    e = go(lab, ALL_TAKEN, revert=Duration(5, "min"))
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert after_entry(lab.rack) == [*ALL_TAKEN, "end", "configure confirm"]


def test_apply_lines_still_stop_at_their_first_refused_line_even_a_no_line(lab: Lab) -> None:
    """Point 2.1: the branch of the apply lines is not touched; decision 5 is for the rollback only."""
    lab.rack.refuse["no vlan 30"] = INVALID
    e = go(lab, ["vlan 31"], apply=["no vlan 30", "no vlan 31"], test=TRUE)
    assert str(e) == ("The change on R1 failed: the device refused the apply line `no vlan 30` "
                      f"({INVALID}). 0 of 2 apply lines went in before it. The rollback lines were sent.")
    assert lab.rack.sent[:3] == ["configure terminal", "no vlan 30", "end"]
    assert "no vlan 31" not in lab.rack.sent


def test_an_apply_line_that_ran_further_out_does_not_stop_the_apply_lines(lab: Lab) -> None:
    """Point 3 step 5 is for the rollback only (decision 9, A); the apply lines are as in 2a."""
    apply = ["interface GigabitEthernet1/0/48", " logging host 198.51.100.7", " description new"]
    lab.rack.top_only.add("logging host 198.51.100.7")
    run(dev(), apply, ["no logging host 198.51.100.7"], test=TRUE)
    assert lab.rack.sent == ["configure terminal", *apply, "end"]


def test_a_replay_rollback_is_as_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point 2.6: a replay reads no prompt and refuses nothing; no rule of 2b applies to it."""
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "show_running_config.txt").write_text("hostname R1\n", encoding="utf-8")
    for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    with pytest.raises(ChangeError) as e:
        run(dev(), APPLY, DOCS)
    assert str(e.value) == SENT_2A
    assert e.value.rolled_back is True
    assert rb_rows() == [(f"[rollback] {x}", True, "", "") for x in DOCS]


# =============================================================================================
# Point 3: after a taken command line
# =============================================================================================

def test_p3_step1_a_first_level_exit_at_the_top_is_the_2a_stop(lab: Lab) -> None:
    """Step 1: P outside: 90.37 point 5 as in 2a. K = 0, S = 0: the 2a words, word for word."""
    e = go(lab, ["no vlan 30", "exit", "no vlan 31"])
    assert str(e) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED (the rollback line `exit` left configuration mode): "
                      f"1 of 3 rollback lines went in before it. {HAND}")
    assert e.rolled_back is False
    assert after_entry(lab.rack) == ["no vlan 30", "exit"]  # no `end`


def test_ruling_1_after_a_refusal_a_first_level_exit_at_the_top_is_not_sent_wherever_it_stands(lab: Lab) -> None:
    """Ruling 1 on the corrected text: K > 0, so the `exit` that would be sent at the top is not sent,
    counts in J, and the rollback goes on (it no longer leaves configuration mode)."""
    lab.rack.refuse["no vlan 29"] = INVALID
    e = go(lab, ["no vlan 29", "no vlan 30", "exit", "no vlan 31"], revert=Duration(5, "min"))
    assert str(e) == not_done(2, 4, tail(1, "no vlan 29", j=1), t=TIMER5)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == ["no vlan 29", "no vlan 30", "no vlan 31", "end"]  # no `configure confirm`
    assert row("exit")[1:] == (False, "not sent: the device already stands at the top of configuration mode", "")


def test_p3_step2_a_prompt_not_known_after_a_taken_line_stops_in_the_wrong_place_row(lab: Lab) -> None:
    """Step 2: REASON 7 after a taken line: the row "MAY HAVE GONE INTO THE WRONG PLACE"."""
    rb = ["interface GigabitEthernet1/0/2", " description old", " shutdown"]
    lab.rack.prompt_at[("description old", 1)] = ""
    e = go(lab, rb)
    reason = "the prompt after the rollback line `description old` is not known"
    assert str(e) == wrong_place(2, 3, tail(j=1), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:2], "end"]
    assert row(" shutdown") == ("[rollback]  shutdown", False, stopped(reason), "")


def test_p3_step2_a_one_line_rollback_with_no_prompt_after_it(lab: Lab) -> None:
    """Case C9: J = 0, the stop still says what went wrong."""
    lab.rack.prompt_at[("no vlan 30", 1)] = ""
    e = go(lab, ["no vlan 30"])
    assert str(e) == wrong_place(1, 1, "", "the prompt after the rollback line `no vlan 30` is not known")
    assert e.rolled_back is False


def test_p3_step3_a_first_level_opener_that_enters_nothing_skips_its_lines(lab: Lab,
                                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """Case (a): P is the same as Q (the top). The lines under it are not sent; the next line by point 5."""
    rb = ["interface GigabitEthernet1/0/2", " description old", "no vlan 30"]
    lab.rack.no_enter["interface GigabitEthernet1/0/2"] = "% Warning: the interface is not there yet"
    e = go(lab, rb)
    assert str(e) == not_done(2, 3, tail(j=1))
    assert e.rolled_back is False
    assert after_entry(lab.rack) == ["interface GigabitEthernet1/0/2", "no vlan 30", "end"]
    assert row(" description old") == ("[rollback]  description old", False,
                                       "not sent: the device did not enter a place after `interface GigabitEthernet1/0/2`",
                                       "")
    assert "% Warning: the interface is not there yet" in capsys.readouterr().err


BGP = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
       "  network 192.0.2.0 mask 255.255.255.0", " address-family ipv4 vrf B", "  redistribute static",
       "no ip prefix-list P1"]


def test_p3_step3_a_nested_opener_answered_by_a_warning_skips_its_lines(lab: Lab) -> None:
    """Case C3d: L2 taken with a warning, prompt still that of router bgp: L3, L4 not sent, L5 sent."""
    lab.rack.no_enter["address-family ipv4 vrf A"] = "% VRF A does not have an RD configured."
    lab.rack.top_only.add("no ip prefix-list P1")
    e = go(lab, BGP)
    assert str(e) == not_done(5, 7, tail(j=2))
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [BGP[0], BGP[1], BGP[4], BGP[5], BGP[6], "end"]
    skipped = "not sent: the device did not enter a place after `address-family ipv4 vrf A`"
    assert row(BGP[2])[1:] == (False, skipped, "") and row(BGP[3])[1:] == (False, skipped, "")
    assert place_of(lab.rack, "  redistribute static") == ("router:bgp 64500", "af:ipv4 vrf B")


def test_p3_step3_exit_address_family_at_the_level_of_address_family_is_a_plain_line(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0",
          " exit-address-family", " address-family ipv6", "  network 2001:db8::/32", " exit-address-family"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert place_of(lab.rack, "  network 2001:db8::/32") == ("router:bgp 64500", "af:ipv6")


def test_p3_step3_an_exit_at_the_first_level_after_a_block_is_a_plain_line(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "exit", "interface GigabitEthernet1/0/3",
          " description b"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert after_entry(lab.rack) == [*rb, "end"]
    assert not [r for r in rows("rollback") if r[3].startswith(EXIT_MARK)]


# --- step 4: the engineer's own `exit` (S1) ------------------------------------------------------------

S1_FIRST = ["interface GigabitEthernet1/0/2", " description old", " exit", "interface GigabitEthernet1/0/3",
            " description b"]
S1_SECOND = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0",
             "  exit-address-family", " address-family ipv6", "  network 2001:db8::/32", "  exit-address-family"]


@pytest.mark.parametrize("rb", [S1_FIRST, S1_SECOND], ids=["exit", "exit-address-family"])
def test_limit_5_s1_the_engineers_own_exit_at_the_end_of_its_block_is_accepted(lab: Lab, rb: list[str]) -> None:
    """The two rollbacks worked in point 3: all sent, rolled_back true, the words of 2a."""
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert after_entry(lab.rack) == [*rb, "end"]  # Bogolang sends no `exit` of its own
    assert rb_rows() == [(f"[rollback] {x}", True, "", "") for x in rb]


def test_s1_exit_in_any_letter_case_and_as_the_last_line(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", " EXIT"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True


def test_s1_an_exit_with_a_sibling_after_it_stops_by_reason_6(lab: Lab) -> None:
    """Case N1 variant: the `exit` falls to step 5; the line after it was written for the place left."""
    rb = ["interface GigabitEthernet1/0/2", " description old", " exit", " shutdown",
          "interface GigabitEthernet1/0/3", " description b"]
    e = go(lab, rb)
    reason = "the rollback line `exit` left the place it was written for (the prompt after it is R1(config)#)"
    assert str(e) == wrong_place(3, 6, tail(j=3), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:3], "end"]
    r = row(" exit")
    assert r[1] is True and "the prompt after it is R1(config)#, further out than the place it was written for" in r[3]
    assert row(" shutdown")[2] == stopped(reason)


def test_s1_an_exit_that_goes_two_places_out_stops_by_reason_6(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0", "  exit",
          "no ip prefix-list P1"]
    lab.rack.exit_do[1] = "top"
    e = go(lab, rb)
    reason = "the rollback line `exit` left the place it was written for (the prompt after it is R1(config)#)"
    assert str(e) == wrong_place(4, 5, tail(j=1), reason)
    assert e.rolled_back is False


def test_s1_an_exit_that_does_not_move_is_a_plain_line(lab: Lab) -> None:
    """Point 3 step 3: P the same as Q, nothing under it."""
    lab.rack.exit_do[1] = "stay"
    e = go(lab, ["interface GigabitEthernet1/0/2", " description old", " exit"])
    assert str(e) == SENT_2A
    assert e.rolled_back is True


# --- step 5: the device moved up, out of the place (case b, REASON 6) --------------------------------

def test_p3_step5_a_taken_line_that_ran_at_the_top_stops_the_rollback(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " logging host 198.51.100.7", " description old"]
    lab.rack.top_only.add("logging host 198.51.100.7")
    e = go(lab, rb)
    reason = ("the rollback line `logging host 198.51.100.7` left the place it was written for (the prompt after "
              "it is R1(config)#)")
    assert str(e) == wrong_place(2, 3, tail(j=1), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:2], "end"]
    assert ("the prompt after it is R1(config)#, further out than the place it was written for"
            in row(" logging host 198.51.100.7")[3])
    assert " description old" not in after_entry(lab.rack)


def test_p3_step5_the_stop_at_a_taken_line_with_nothing_left_still_says_what_went_wrong(lab: Lab) -> None:
    """S5: the line is in N, and with J = 0 the words still say what went wrong."""
    rb = ["interface GigabitEthernet1/0/2", " description old", " logging host 198.51.100.7"]
    lab.rack.top_only.add("logging host 198.51.100.7")
    e = go(lab, rb)
    reason = ("the rollback line `logging host 198.51.100.7` left the place it was written for (the prompt after "
              "it is R1(config)#)")
    assert str(e) == wrong_place(3, 3, "", reason)
    assert e.rolled_back is False


def test_p3_step5_a_nested_line_that_ran_in_its_grandparent_place(lab: Lab) -> None:
    """Case C3e: P is the place prompt of an ancestor of L's parent."""
    lab.rack.known_in["redistribute connected"] = "router"
    e = go(lab, BGP)
    reason = ("the rollback line `redistribute connected` left the place it was written for (the prompt after it "
              "is R1(config-router)#)")
    assert str(e) == wrong_place(3, 7, tail(j=4), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*BGP[:3], "end"]


# --- step 6: case c, a place; flat (decision 6) ------------------------------------------------------

FLAT = ["interface GigabitEthernet1/0/2", "description old", "shutdown"]


def test_p3_step6_flat_with_nothing_refused_is_the_2a_rollback(lab: Lab) -> None:
    e = go(lab, FLAT)
    assert str(e) == SENT_2A
    assert e.rolled_back is True


def test_p3_step6_flat_then_a_refused_line_stops_by_reason_4(lab: Lab) -> None:
    lab.rack.refuse["description old"] = INVALID
    e = go(lab, FLAT)
    reason = ("the prompt after `interface GigabitEthernet1/0/2` is R1(config-if)#, a place, and the lines after "
              "`interface GigabitEthernet1/0/2` stand at its level")
    assert str(e) == not_done(1, 3, tail(1, "description old", j=1), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*FLAT[:2], "end"]
    assert row("shutdown")[1:] == (False, stopped(reason), "")


def test_p3_step6_flat_then_a_refused_no_line_still_stops(lab: Lab) -> None:
    """Point 4 step 1 comes before step 4: flat stops even a `no` line."""
    rb = ["interface GigabitEthernet1/0/2", "no description", "shutdown"]
    lab.rack.refuse["no description"] = INVALID
    e = go(lab, rb)
    assert "THE ROLLBACK WAS NOT COMPLETED (the prompt after `interface GigabitEthernet1/0/2` is R1(config-if)#" in str(e)
    assert "shutdown" not in after_entry(lab.rack)


def test_p3_step6_flat_nested(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4", " network 192.0.2.0 mask 255.255.255.0",
          " neighbor 192.0.2.9 remote-as 64501"]
    lab.rack.refuse["network 192.0.2.0 mask 255.255.255.0"] = INVALID
    e = go(lab, rb)
    reason = ("the prompt after `address-family ipv4` is R1(config-router-af)#, a place, and the lines after "
              "`address-family ipv4` stand at its level")
    assert str(e) == not_done(2, 4, tail(1, "network 192.0.2.0 mask 255.255.255.0", j=1), reason)


# =============================================================================================
# Point 4: after a refused command line
# =============================================================================================

def test_p4_step2_a_prompt_not_known_after_a_refused_line(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.prompt_at[("no vlan 30", 1)] = ""
    e = go(lab, ["no vlan 30", "no vlan 31"])
    reason = "the prompt after the rollback line `no vlan 30` is not known"
    assert str(e) == not_done(0, 2, tail(1, "no vlan 30", j=1), reason)
    assert e.rolled_back is False


def test_limit_2_a_refusal_that_moves_the_device_one_place_up_stops_by_reason_1(lab: Lab) -> None:
    """Decision 2: only "the same" and "the top" let the rollback go on."""
    rb = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0", "no ip prefix-list P1"]
    lab.rack.refuse["network 192.0.2.0 mask 255.255.255.0"] = INVALID
    lab.rack.refuse_to["network 192.0.2.0 mask 255.255.255.0"] = "up"
    e = go(lab, rb)
    reason = ("the prompt after the refused rollback line `network 192.0.2.0 mask 255.255.255.0` is "
              "R1(config-router)#, not the one before it or the top")
    assert str(e) == not_done(2, 4, tail(1, "network 192.0.2.0 mask 255.255.255.0", j=1), reason)
    assert after_entry(lab.rack) == [*rb[:3], "end"]


def test_limit_8_decision_5_a_refused_first_level_line_with_a_sibling_stops(lab: Lab) -> None:
    """The second example of point 4, and case C4."""
    rb = ["logging host 198.51.100.7", "snmp-server location ROOM-2", "no logging host 192.0.2.50"]
    lab.rack.refuse["logging host 198.51.100.7"] = INVALID
    e = go(lab, rb)
    reason = "the lines after `logging host 198.51.100.7` may belong to it"
    assert str(e) == not_done(0, 3, tail(1, "logging host 198.51.100.7", j=2), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [rb[0], "end"]
    assert rb_rows() == [(f"[rollback] {rb[0]}", False, INVALID, ""),
                         (f"[rollback] {rb[1]}", False, stopped(reason), ""),
                         (f"[rollback] {rb[2]}", False, stopped(reason), "")]


def test_decision_5_a_refused_no_line_at_the_first_level_goes_on(lab: Lab) -> None:
    """The first example of point 4."""
    rb = ["no logging host 192.0.2.50", "logging host 198.51.100.7", "snmp-server location ROOM-2"]
    lab.rack.refuse["no logging host 192.0.2.50"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(2, 3, tail(1, "no logging host 192.0.2.50"))
    assert e.rolled_back is False  # decision 1: Bogolang cannot pair it with an apply line
    assert after_entry(lab.rack) == [*rb, "end"]


@pytest.mark.parametrize("line, goes_on", [
    ("no vlan 30", True), ("NO vlan 30", True), ("No vlan 30", True), ("default interface Vlan30", True),
    ("DEFAULT interface Vlan30", True),
    ("nonsense 30", False), ("no-auto vlan 30", False), ("defaults vlan 30", False), ("vlan 30 no", False),
])
def test_decision_5_the_whole_first_word_in_any_case(lab: Lab, line: str, goes_on: bool) -> None:
    rb = [line, "no vlan 31"]
    lab.rack.refuse[line] = INVALID
    e = go(lab, rb)
    if goes_on:
        assert str(e) == not_done(1, 2, tail(1, line))
        assert "no vlan 31" in after_entry(lab.rack)
    else:
        assert str(e) == not_done(0, 2, tail(1, line, j=1), f"the lines after `{line}` may belong to it")
        assert "no vlan 31" not in after_entry(lab.rack)


def test_decision_5_nested_a_refused_line_with_a_sibling_stops(lab: Lab) -> None:
    """Case C2; and the 2a test test_rollback_line_refused_stops_it keeps its outcome (point 16)."""
    rb = ["interface GigabitEthernet1/0/2", f" {SWITCHPORT}", " description old"]
    lab.rack.refuse[SWITCHPORT] = INVALID
    e = go(lab, rb)
    reason = f"the lines after `{SWITCHPORT}` in `interface GigabitEthernet1/0/2` may depend on it"
    assert str(e) == not_done(1, 3, tail(1, SWITCHPORT, j=1), reason)
    assert after_entry(lab.rack) == [*rb[:2], "end"]
    assert row(" description old")[1:] == (False, stopped(reason), "")


def test_decision_5_nested_a_refused_no_line_goes_on_in_its_place(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " no description", " shutdown"]
    lab.rack.refuse["no description"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(2, 3, tail(1, "no description"))
    assert place_of(lab.rack, " shutdown") == ("if:GigabitEthernet1/0/2",)


def test_p4_step5_a_refused_opener_its_lines_are_not_sent_and_the_next_block_goes(lab: Lab) -> None:
    """Case C1."""
    rb = ["interface GigabitEthernet9/0/99", " description a", "interface GigabitEthernet1/0/3", " description b"]
    lab.rack.refuse["interface GigabitEthernet9/0/99"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(2, 4, tail(1, "interface GigabitEthernet9/0/99", j=1))
    assert after_entry(lab.rack) == [rb[0], rb[2], rb[3], "end"]
    assert row(" description a")[1:] == (False, "not sent: the line it belongs to was refused", "")
    assert place_of(lab.rack, " description b") == ("if:GigabitEthernet1/0/3",)


def test_p4_step5_a_refused_opener_after_a_taken_block_needs_one_exit(lab: Lab) -> None:
    """Case C1b: the refusal leaves the device in the place before; one `exit`, then the next block."""
    rb = ["interface GigabitEthernet1/0/3", " description b", "interface GigabitEthernet9/0/99", " description a",
          "interface GigabitEthernet1/0/4", " description c"]
    lab.rack.refuse["interface GigabitEthernet9/0/99"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(4, 6, tail(1, "interface GigabitEthernet9/0/99", j=1))
    assert after_entry(lab.rack) == [*rb[:3], "exit", *rb[4:], "end"]
    assert place_of(lab.rack, " description c") == ("if:GigabitEthernet1/0/4",)


def test_p4_step5_a_nested_refused_opener_then_its_sibling(lab: Lab) -> None:
    """Case C3b: point 5 step 4, the sibling is sent where the device stood before."""
    lab.rack.refuse["address-family ipv4 vrf A"] = INVALID
    lab.rack.top_only.add("no ip prefix-list P1")
    e = go(lab, BGP)
    assert str(e) == not_done(4, 7, tail(1, "address-family ipv4 vrf A", j=2))
    assert after_entry(lab.rack) == [BGP[0], BGP[1], BGP[4], BGP[5], BGP[6], "end"]
    assert place_of(lab.rack, "  redistribute static") == ("router:bgp 64500", "af:ipv4 vrf B")


def test_p4_step5_and_6_a_nested_opener_refused_to_the_top(lab: Lab) -> None:
    """Its lines are not sent (step 5), then the rest of the place it left (step 6), then the top."""
    rb = ["router bgp 64500", " address-family ipv4 vrf Z", "  network 192.0.2.0 mask 255.255.255.0",
          " neighbor 192.0.2.9 remote-as 64501", "no vlan 30"]
    lab.rack.refuse["address-family ipv4 vrf Z"] = INVALID
    lab.rack.refuse_to["address-family ipv4 vrf Z"] = "top"
    e = go(lab, rb)
    assert str(e) == not_done(2, 5, tail(1, "address-family ipv4 vrf Z", j=2))
    assert after_entry(lab.rack) == [rb[0], rb[1], "no vlan 30", "end"]  # the top: no `exit`
    assert row(rb[2])[1:] == (False, "not sent: the line it belongs to was refused", "")
    assert row(rb[3])[1:] == (False, "not sent: the device left the place of `router bgp 64500`", "")


def test_p4_step6_a_refused_no_line_that_drops_to_the_top(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " no description", " shutdown", "no vlan 30"]
    lab.rack.refuse["no description"] = INVALID
    lab.rack.refuse_to["no description"] = "top"
    e = go(lab, rb)
    assert str(e) == not_done(2, 4, tail(1, "no description", j=1))
    assert after_entry(lab.rack) == [rb[0], rb[1], "no vlan 30", "end"]
    assert row(" shutdown")[1:] == (False, "not sent: the device left the place of `interface GigabitEthernet1/0/2`",
                                    "")


def test_p4_the_case_of_the_review_two_steps_meet_one_outcome_the_stop(lab: Lab) -> None:
    """Case C7, NX-OS: refused under an interface, dropped to the top, a sibling after: step 4 stops."""
    lab.rack.name = "switch"
    rb = ["interface Ethernet1/5", " description old", " shutdown", "no vlan 30"]
    lab.rack.refuse["description old"] = "% Invalid command at '^' marker."
    lab.rack.refuse_to["description old"] = "top"
    e = go(lab, rb, platform="nxos")
    reason = "the lines after `description old` in `interface Ethernet1/5` may depend on it"
    assert str(e) == not_done(1, 4, tail(1, "description old", "% Invalid command at '^' marker.", j=2), reason)
    assert after_entry(lab.rack) == [rb[0], rb[1], "end"]


# =============================================================================================
# Point 5: the next line, after a refused line or a line not sent
# =============================================================================================

def test_p5_step1_a_refused_last_line_needs_no_exit(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " shutdown", " description old"]
    lab.rack.refuse["description old"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(2, 3, tail(1, "description old"))
    assert after_entry(lab.rack) == [*rb, "end"]


@pytest.mark.parametrize("platform, name", [("ios", "R1"), ("iosxe", "R1"), ("nxos", "switch"), ("asa", "fw1"),
                                            ("asa", "fw1/ctx"), ("asa", "fw1/pri/act")])
def test_p5_step3_the_example_of_the_page_one_exit_then_the_top(lab: Lab, platform: str, name: str) -> None:
    """The example of point 9, word for word, on each platform and prompt form (90.38 point 1)."""
    lab.rack.name = name
    lab.rack.refuse[SWITCHPORT] = INVALID
    e = go(lab, DOCS, platform=platform)
    assert str(e) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED: 2 of 3 rollback lines went in; the device refused 1, "
                      f"`{SWITCHPORT}` ({INVALID}). {HAND}")
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*DOCS[:2], "exit", "no vlan 30", "end"]
    assert place_of(lab.rack, "no vlan 30") == ()
    assert rb_rows() == [(f"[rollback] {DOCS[0]}", True, "", ""),
                         (f"[rollback] {DOCS[1]}", False, INVALID, ""),
                         ("[rollback] exit", True, "", EXIT_MARK),
                         (f"[rollback] {DOCS[2]}", True, "", "")]


def test_p5_step5_a_less_indented_line_after_a_refused_line_stops_by_reason_5(lab: Lab) -> None:
    """Case C3c2."""
    lab.rack.refuse["network 192.0.2.0 mask 255.255.255.0"] = INVALID
    e = go(lab, BGP)
    reason = ("the rollback line `address-family ipv4 vrf B` follows a refused or skipped line and belongs to an "
              "outer place that Bogolang cannot check")
    assert str(e) == not_done(3, 7, tail(1, "network 192.0.2.0 mask 255.255.255.0", j=3), reason)
    assert after_entry(lab.rack) == [*BGP[:4], "end"]


def test_p5_step5_a_less_indented_line_after_skipped_lines_stops_by_reason_5(lab: Lab) -> None:
    rb = ["policy-map P", " class C1", "  police 8000", "   conform-action transmit", " class C2", "  set dscp af11"]
    lab.rack.no_enter["police 8000"] = "% Warning: police not entered"
    e = go(lab, rb)
    reason = ("the rollback line `class C2` follows a refused or skipped line and belongs to an outer place that "
              "Bogolang cannot check")
    assert str(e) == not_done(3, 6, tail(j=3), reason)
    assert after_entry(lab.rack) == [*rb[:3], "end"]


def test_p5_two_exits_reach_the_top_within_the_limit(lab: Lab) -> None:
    """Case C3c3: the limit (2) is reached at the top, so no stop."""
    lab.rack.refuse["redistribute static"] = INVALID
    e = go(lab, BGP)
    assert str(e) == not_done(6, 7, tail(1, "redistribute static"))
    assert after_entry(lab.rack) == [*BGP[:6], "exit", "exit", BGP[6], "end"]
    assert place_of(lab.rack, BGP[6]) == ()
    assert [r[0] for r in rb_rows()].count("[rollback] exit") == 2


# --- correction C: point 5 step 4 and REASON 9 -----------------------------------------------------------

def test_correction_c_a_sibling_after_a_refused_no_line_is_sent_only_from_its_parents_place(lab: Lab) -> None:
    """` no bgp log-neighbor-changes` is sent while the device is still in the place of `vrf A` (limit 3,
    nested form), refused there, and goes on (`no`). Its sibling ` neighbor ...` is written for the place
    of `router bgp 64500`, but the prompt is that of `vrf A`: REASON 9, a stop before a line."""
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " no bgp log-neighbor-changes", " neighbor 192.0.2.9 remote-as 64501"]
    lab.rack.refuse["no bgp log-neighbor-changes"] = INVALID
    e = go(lab, rb)
    reason = ("the device is not in the place `router bgp 64500` the rollback line `neighbor 192.0.2.9 remote-as "
              "64501` was written for (the prompt is R1(config-router-af)#)")
    assert str(e) == not_done(3, 5, tail(1, "no bgp log-neighbor-changes", j=1), reason)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:4], "end"]
    assert row(rb[4])[1:] == (False, stopped(reason), "")


def test_correction_c_the_sibling_is_sent_when_the_prompt_is_its_parents_place(lab: Lab) -> None:
    rb = ["router bgp 64500", " no bgp log-neighbor-changes", " neighbor 192.0.2.9 remote-as 64501"]
    lab.rack.refuse["no bgp log-neighbor-changes"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(2, 3, tail(1, "no bgp log-neighbor-changes"))
    assert place_of(lab.rack, rb[2]) == ("router:bgp 64500",)


def test_limit_3_nested_a_line_at_the_level_of_the_opener_is_sent_from_the_deeper_place(lab: Lab) -> None:
    """Limit 3, nested form (correction C): with nothing refused, ` neighbor ...` is sent while the device
    is in the place of `vrf A`, as a paste would send it; here the fake runs it there."""
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " neighbor 192.0.2.9 remote-as 64501"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert place_of(lab.rack, rb[3]) == ("router:bgp 64500", "af:ipv4 vrf A")


# --- correction B: the engineer's first-level `exit` in the going-on state ---------------------------------

def _exit_rows() -> list[tuple[str, bool, str, str]]:
    return [r for r in rb_rows() if r[0] == "[rollback] exit"]


def test_correction_b_the_engineers_exit_takes_the_place_of_bogolangs_exit(lab: Lab) -> None:
    """(1) The device stands one level in: the engineer's `exit` is sent, no `exit` of Bogolang."""
    rb = ["interface GigabitEthernet1/0/2", " description old", "exit", "interface GigabitEthernet1/0/3",
          " description b"]
    lab.rack.refuse["description old"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(4, 5, tail(1, "description old"))
    assert after_entry(lab.rack) == [*rb, "end"]  # one `exit` only: the engineer's
    assert _exit_rows() == [("[rollback] exit", True, "", "")]  # no mark: it is the engineer's line
    assert place_of(lab.rack, " description b") == ("if:GigabitEthernet1/0/3",)


def test_ruling_2_deeper_bogolangs_exits_go_to_the_top_and_the_engineers_is_not_sent(lab: Lab) -> None:
    """Ruling 2 on the corrected text: when the `exit` is due the device is deeper than one level in, so
    Bogolang's own `exit` lines, each checked, bring it to the top; the engineer's is then not sent."""
    rb = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0", "exit",
          "no ip prefix-list P1"]
    lab.rack.refuse["network 192.0.2.0 mask 255.255.255.0"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(3, 5, tail(1, "network 192.0.2.0 mask 255.255.255.0", j=1))
    assert after_entry(lab.rack) == [*rb[:3], "exit", "exit", "no ip prefix-list P1", "end"]
    got = _exit_rows()
    assert [r[3] for r in got] == [EXIT_MARK, EXIT_MARK, ""]
    assert got[2] == ("[rollback] exit", False, "not sent: the device already stands at the top of configuration mode",
                      "")
    assert place_of(lab.rack, "no ip prefix-list P1") == ()


NOT_AT_TOP = "not sent: the device already stands at the top of configuration mode"


@pytest.mark.parametrize("how", ["refused", "skipped"])
def test_correction_b_at_the_top_the_engineers_exit_is_not_sent_and_it_goes_on(lab: Lab, how: str) -> None:
    """(2) After a refused (or skipped) opener the device stands at the top: the `exit` is not sent, is
    counted in J, and the rollback goes on with the line after it."""
    rb = ["interface GigabitEthernet9/0/99", " description a", "exit", "no vlan 30"]
    if how == "refused":
        lab.rack.refuse["interface GigabitEthernet9/0/99"] = INVALID
        want = not_done(1, 4, tail(1, "interface GigabitEthernet9/0/99", j=2))
    else:
        lab.rack.no_enter["interface GigabitEthernet9/0/99"] = "% Warning: not entered"
        want = not_done(2, 4, tail(j=2))
    e = go(lab, rb)
    assert str(e) == want
    assert after_entry(lab.rack) == [rb[0], "no vlan 30", "end"]
    assert _exit_rows() == [("[rollback] exit", False, NOT_AT_TOP, "")]


def test_correction_b_bogolangs_exits_reach_the_top_before_one_level_in_was_seen(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0", "exit",
          "no ip prefix-list P1"]
    lab.rack.refuse["network 192.0.2.0 mask 255.255.255.0"] = INVALID
    lab.rack.exit_do[1] = "top"  # the first `exit` of Bogolang takes the device to the top at once
    e = go(lab, rb)
    assert str(e) == not_done(3, 5, tail(1, "network 192.0.2.0 mask 255.255.255.0", j=1))
    assert after_entry(lab.rack) == [*rb[:3], "exit", "no ip prefix-list P1", "end"]
    got = _exit_rows()
    assert [r[3] for r in got] == [EXIT_MARK, ""]
    assert got[1] == ("[rollback] exit", False, NOT_AT_TOP, "")


def test_correction_b_with_nothing_refused_or_skipped_it_is_as_in_2a(lab: Lab) -> None:
    """The first-level `exit` after a block, and at the top, as in 2a byte for byte."""
    rb = ["interface GigabitEthernet1/0/2", " description old", "exit", "no vlan 30"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert after_entry(lab.rack) == [*rb, "end"]


# --- correction D: no `end` when the last prompt read is outside -------------------------------------------

def test_correction_d_no_end_after_a_refused_line_that_left_configuration_mode(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.prompt_at[("no vlan 30", 1)] = "R1#"
    e = go(lab, ["no vlan 30", "no vlan 31"])
    reason = "the prompt after the refused rollback line `no vlan 30` is R1#, not the one before it or the top"
    assert str(e) == not_done(0, 2, tail(1, "no vlan 30", j=1), reason)
    assert after_entry(lab.rack) == ["no vlan 30"]  # no `end`


# =============================================================================================
# Point 6: the `exit` of Bogolang
# =============================================================================================

def test_limit_7_the_device_deeper_than_the_writing_runs_out_of_exits(lab: Lab) -> None:
    """Case N5 and limit 7: two `exit` lines reach R1(config-pmap)#, the limit is 2: REASON 2."""
    rb = ["policy-map P", " class C1", "  police 8000", " class C2", "  set dscp af11", "no ip prefix-list P1"]
    lab.rack.refuse["class C2"] = INVALID
    e = go(lab, rb)
    reason = "`exit` did not bring the device to the top of configuration mode (the prompt after it is R1(config-pmap)#)"
    assert str(e) == not_done(3, 6, tail(1, "class C2", j=2), reason)
    assert after_entry(lab.rack) == [*rb[:4], "exit", "exit", "end"]
    assert [r[0] for r in rb_rows()].count("[rollback] exit") == 2
    assert row("  set dscp af11")[1:] == (False, "not sent: the line it belongs to was refused", "")
    assert row("no ip prefix-list P1")[1:] == (False, stopped(reason), "")


@pytest.mark.parametrize("do, reason, end", [
    ("refuse", f"the device refused `exit` ({INVALID})", True),
    ("stay", "`exit` did not bring the device to the top of configuration mode (the prompt after it is "
             "R1(config-if)#)", True),
    ("out", "`exit` left configuration mode (the prompt after it is R1#)", False),
])
def test_p6_step4_each_way_an_exit_can_fail(lab: Lab, do: str, reason: str, end: bool) -> None:
    lab.rack.refuse[SWITCHPORT] = INVALID
    lab.rack.exit_do[1] = do
    e = go(lab, DOCS, revert=Duration(5, "min"))
    assert str(e) == not_done(1, 3, tail(1, SWITCHPORT, j=1), reason, t=TIMER5)
    assert e.rolled_back is False
    # after `exit` left configuration mode: no `end` and no `configure confirm`
    assert after_entry(lab.rack) == [*DOCS[:2], "exit", *(["end"] if end else [])]
    r = row("exit")
    assert r[3].startswith(EXIT_MARK)
    assert r[1] is (do != "refuse")
    if do == "refuse":
        assert r[2] == INVALID
    assert row("no vlan 30")[1:] == (False, stopped(reason), "")


def test_p6_step4_a_prompt_not_known_after_an_exit_is_reason_7(lab: Lab) -> None:
    lab.rack.refuse[SWITCHPORT] = INVALID
    lab.rack.prompt_at[("exit", 1)] = ""
    e = go(lab, DOCS)
    assert str(e) == not_done(1, 3, tail(1, SWITCHPORT, j=1), "the prompt after `exit` is not known")
    assert e.rolled_back is False


def test_p6_an_exit_is_never_sent_from_the_top(lab: Lab) -> None:
    """Point 6.1: P the top, X is sent (case C1)."""
    lab.rack.refuse["no vlan 30"] = INVALID
    go(lab, ["no vlan 30", "interface GigabitEthernet1/0/2", " shutdown"])
    assert "exit" not in after_entry(lab.rack)


def test_p6_the_guard_against_the_timer_fires_between_two_exits(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point 6.3: each `exit` is checked by the guard before it is written; the row of 90.36 point 5 with
    the tail; the one `end`; no `configure confirm`."""
    rb = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0", "no ip prefix-list P1"]
    lab.rack.refuse["network 192.0.2.0 mask 255.255.255.0"] = INVALID
    timer(lab, monkeypatch)
    lab.rack.cost_at[("exit", 1)] = 271.0
    e = go(lab, rb, revert=Duration(5, "min"))
    assert str(e) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED: 2 of 4 rollback lines went in before {RAN_OUT}"
                      f"{tail(1, 'network 192.0.2.0 mask 255.255.255.0', j=1)}. The device loads its configuration of "
                      "before the change by itself, which is the same state. Check the device now.")
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:3], "exit", "end"]
    assert row("no ip prefix-list P1")[1:] == (False, f"not sent: {RAN_OUT}", "")
    # ruling 8 of 2026-12-02: the `exit` the guard stopped gets no record row; only the one that went
    assert [r[0] for r in rb_rows()].count("[rollback] exit") == 1


def test_p6_an_exit_answered_by_a_warning_that_moved_one_place_out_is_accepted(lab: Lab) -> None:
    """Ruling 9 of 2026-12-02: the warning is kept in `said` after the mark."""
    lab.rack.refuse[SWITCHPORT] = INVALID
    lab.rack.say["exit"] = "% Warning: something about the interface"
    e = go(lab, DOCS)
    assert str(e) == not_done(2, 3, tail(1, SWITCHPORT))
    assert after_entry(lab.rack) == [*DOCS[:2], "exit", "no vlan 30", "end"]
    r = row("exit")
    assert r[1:3] == (True, "")
    # the joining words between the mark and the warning are not fixed by the contract
    assert r[3].startswith(EXIT_MARK) and r[3].endswith("% Warning: something about the interface"), r


def test_p6_a_second_stop_during_an_exit(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    """Point 6.5: the row of 90.28 point 3.2 with the tail; the `exit` in flight counts in no N, K or J."""
    lab.rack.refuse[SWITCHPORT] = INVALID
    lab.rack.raise_at[("description new", 1)] = KeyboardInterrupt()
    lab.rack.raise_at[("exit", 1)] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(dev(), APPLY, DOCS, test=TRUE)
    err = capsys.readouterr().err
    assert ("The change on R1 failed: the program was stopped (KeyboardInterrupt). THE ROLLBACK WAS STOPPED "
            f"(KeyboardInterrupt): 1 of 3 rollback lines went in{tail(1, SWITCHPORT, j=1)}. {HAND}") in err
    assert row("exit")[1] is False
    assert row("no vlan 30")[1:] == (False, "not sent: the program was stopped", "")
    assert "no vlan 30" not in after_entry(lab.rack)


def test_p6_the_session_lost_during_an_exit(lab: Lab) -> None:
    lab.rack.refuse[SWITCHPORT] = INVALID
    lab.rack.raise_at[("exit", 1)] = ConnectionError("lost")
    e = go(lab, DOCS)
    assert str(e) == not_done(1, 3, tail(1, SWITCHPORT, j=1), "lost")
    assert e.rolled_back is False


def test_p6_a_refusal_printed_before_an_exit_of_bogolang(lab: Lab) -> None:
    """Point 6.3 and 2.3: the row of 90.32, LINE "`exit`, sent by Bogolang,"."""
    lab.rack.refuse[SWITCHPORT] = INVALID
    lab.rack.before_at[("exit", 1)] = INVALID
    e = go(lab, DOCS)
    assert str(e) == (f"{WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before `exit`, sent by "
                      f"Bogolang, that cannot be tied to one line ({INVALID}); 1 of 3 rollback lines went in"
                      f"{tail(1, SWITCHPORT, j=1)}). {HAND}")
    assert e.rolled_back is False
    assert "no vlan 30" not in after_entry(lab.rack)


# =============================================================================================
# Point 7: lines with no command
# =============================================================================================

def test_p7_a_bang_line_between_two_blocks_is_sent_and_counted(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "!", "interface GigabitEthernet1/0/3", " description b"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert after_entry(lab.rack) == [*rb, "end"]


def test_p7_a_bang_line_at_the_start_is_sent_first_at_the_top(lab: Lab) -> None:
    rb = ["!", "interface GigabitEthernet1/0/2", " description old"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert after_entry(lab.rack)[0] == "!"
    assert place_of(lab.rack, "!") == ()


def test_p7_a_bang_line_goes_before_the_exit_for_the_next_line(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "!", "no vlan 30"]
    lab.rack.refuse["description old"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(3, 4, tail(1, "description old"))  # the `!` the device took is in N
    assert after_entry(lab.rack) == [*rb[:3], "exit", "no vlan 30", "end"]


def test_p7_a_bang_line_after_a_line_not_sent_is_not_sent_with_its_reason(lab: Lab) -> None:
    rb = ["interface GigabitEthernet9/0/99", " description old", " !", "no vlan 30"]
    lab.rack.refuse["interface GigabitEthernet9/0/99"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(1, 4, tail(1, "interface GigabitEthernet9/0/99", j=2))
    assert row(" !")[1:] == (False, "not sent: the line it belongs to was refused", "")
    assert after_entry(lab.rack) == [rb[0], "no vlan 30", "end"]


def test_p7_a_bang_line_after_a_stop_is_not_sent_with_the_stop(lab: Lab) -> None:
    rb = ["logging host 198.51.100.7", "snmp-server location ROOM-2", "!"]
    lab.rack.refuse["logging host 198.51.100.7"] = INVALID
    e = go(lab, rb)
    reason = "the lines after `logging host 198.51.100.7` may belong to it"
    assert str(e) == not_done(0, 3, tail(1, "logging host 198.51.100.7", j=2), reason)
    assert row("!")[1:] == (False, stopped(reason), "")


def test_p7_a_refused_bang_line_stops_by_reason_8(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "!", "interface GigabitEthernet1/0/3", " description b"]
    lab.rack.refuse["!"] = INVALID
    e = go(lab, rb)
    reason = "the line `!`, which holds no command, was refused or moved the device (the prompt after it is R1(config-if)#)"
    assert str(e) == not_done(2, 5, tail(1, "!", j=2), reason)
    assert after_entry(lab.rack) == [*rb[:3], "end"]


def test_p7_a_bang_line_that_moves_the_device_stops_by_reason_8_in_the_wrong_place_row(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "!", "interface GigabitEthernet1/0/3", " description b"]
    lab.rack.moves["!"] = "top"
    e = go(lab, rb)
    reason = "the line `!`, which holds no command, was refused or moved the device (the prompt after it is R1(config)#)"
    assert str(e) == wrong_place(3, 5, tail(j=2), reason)


def test_p7_a_bang_line_with_no_prompt_after_it_stops_by_reason_7(lab: Lab) -> None:
    """Ruling 5 of 2026-12-02: REASON 7; the `!` was taken, so the row of a stop at a taken line."""
    rb = ["interface GigabitEthernet1/0/2", " description old", "!", "interface GigabitEthernet1/0/3", " description b"]
    lab.rack.prompt_at[("!", 1)] = ""
    e = go(lab, rb)
    assert str(e) == wrong_place(3, 5, tail(j=2), "the prompt after the rollback line `!` is not known")
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:3], "end"]


def test_p7_a_blank_line_counts_in_m_and_n(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    e = go(lab, ["no vlan 30", "", "no vlan 31"])
    assert str(e) == not_done(2, 3, tail(1, "no vlan 30"))


# =============================================================================================
# Point 8 and decision 7: the end of the rollback lines, `configure confirm`
# =============================================================================================

def test_decision_7_no_configure_confirm_after_a_refused_line(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    e = go(lab, ["no vlan 30", "no vlan 31"], revert=Duration(5, "min"))
    assert str(e) == not_done(1, 2, tail(1, "no vlan 30"), t=TIMER5)
    assert e.rolled_back is False
    assert after_entry(lab.rack) == ["no vlan 30", "no vlan 31", "end"]
    assert "configure confirm" not in lab.rack.sent


def test_decision_7_no_configure_confirm_after_a_skipped_line(lab: Lab) -> None:
    lab.rack.no_enter["interface GigabitEthernet1/0/2"] = "% Warning: not entered"
    e = go(lab, ["interface GigabitEthernet1/0/2", " description old", "no vlan 30"], revert=Duration(5, "min"))
    assert str(e) == not_done(2, 3, tail(j=1), t=TIMER5)
    assert "configure confirm" not in lab.rack.sent


def test_decision_7_no_configure_confirm_after_a_stop(lab: Lab) -> None:
    lab.rack.refuse["logging host 198.51.100.7"] = INVALID
    go(lab, ["logging host 198.51.100.7", "no vlan 30"], revert=Duration(5, "min"))
    assert "configure confirm" not in lab.rack.sent
    assert after_entry(lab.rack)[-1] == "end"


def test_p8_after_the_confirmation_of_90_32_the_timer_sentence_says_stopped(lab: Lab) -> None:
    lab.rack.before_at[("configure confirm", 1)] = INVALID
    lab.rack.refuse["no vlan 30"] = INVALID
    e = go(lab, ["no vlan 30", "no vlan 31"], revert=Duration(5, "min"), test=TRUE)
    why = (f"The change on R1 failed: the device printed a refusal before `configure confirm` that cannot be tied to "
           f"one line ({INVALID}). 2 of 2 apply lines had been sent when it was seen. The device took the "
           "confirmation, so its timer is stopped.")
    assert str(e) == not_done(1, 2, tail(1, "no vlan 30"), t=CONFIRMED, why=why)
    assert lab.rack.sent.count("configure confirm") == 1


# =============================================================================================
# Point 9: the table of endings, the tail, E
# =============================================================================================

def test_p9_two_refused_lines_the_plural_and_the_first(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.refuse["no vlan 31"] = "% Incomplete command."  # a refusal by platforms.MARKS, other words
    e = go(lab, ["no vlan 30", "no vlan 31", "no vlan 32"])
    assert str(e) == not_done(1, 3, tail(2, "no vlan 30"))


def test_p9_cut_short_with_nothing_refused_keeps_the_2a_words(lab: Lab) -> None:
    lab.rack.raise_at[("no vlan 31", 1)] = ConnectionError("lost")
    e = go(lab, ["no vlan 30", "no vlan 31", "no vlan 32"])
    assert str(e) == f"{WHY} THE ROLLBACK WAS NOT COMPLETED (lost): 1 of 3 rollback lines were sent. {HAND}"


@pytest.mark.parametrize("written, j", [(True, 1), (False, 2)], ids=["in-flight", "prompt-lost-before-it"])
def test_p9_session_lost_after_a_refused_line_with_the_tail(lab: Lab, written: bool, j: int) -> None:
    """Sum M - 1 with the line in flight, M when it was never written."""
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.raise_at[("no vlan 31", 1)] = ConnectionError("lost")
    if not written:
        lab.rack.unhanded.add(("no vlan 31", 1))
    e = go(lab, ["no vlan 30", "no vlan 31", "no vlan 32"])
    assert str(e) == not_done(0, 3, tail(1, "no vlan 30", j=j), "lost")
    assert e.rolled_back is False


def test_p9_a_stop_at_a_rollback_line_after_a_refused_one(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.raise_at[("no vlan 31", 1)] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(dev(), APPLY, ["no vlan 30", "no vlan 31", "no vlan 32"])
    assert (f"{WHY} THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 0 of 3 rollback lines went in"
            f"{tail(1, 'no vlan 30', j=1)}. {HAND}") in capsys.readouterr().err


def test_p9_e_end_failed_after_a_rollback_with_a_tail(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.raise_at[("end", 2)] = ConnectionError("lost")
    e = go(lab, ["no vlan 30", "no vlan 31"])
    assert str(e) == not_done(1, 2, tail(1, "no vlan 30"), e=", and `end` after them failed (lost)")
    assert e.rolled_back is False


def test_p9_e_end_refused_by_its_words(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.refuse_at[("end", 2)] = INVALID
    e = go(lab, ["no vlan 30", "no vlan 31"])
    assert str(e) == not_done(1, 2, tail(1, "no vlan 30"), e=f", and the device refused `end` after them ({INVALID})")


def test_p9_e_end_refused_by_its_prompt(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.prompt_at[("end", 2)] = "R1(config)#"
    e = go(lab, ["no vlan 30", "no vlan 31"])
    assert str(e) == not_done(1, 2, tail(1, "no vlan 30"), e=", and the device refused `end` after them (the prompt "
                              "after it is R1(config)#, still in configuration mode)")


def test_p9_e_a_refusal_printed_before_end_after_a_stop(lab: Lab) -> None:
    rb = ["logging host 198.51.100.7", "snmp-server location ROOM-2", "no logging host 192.0.2.50"]
    lab.rack.refuse["logging host 198.51.100.7"] = INVALID
    lab.rack.before_at[("end", 2)] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(0, 3, tail(1, "logging host 198.51.100.7", j=2),
                              "the lines after `logging host 198.51.100.7` may belong to it",
                              e=f", and the device printed a refusal before `end` ({INVALID})")


def test_p9_the_row_of_90_32_before_end_with_no_stop_has_the_tail(lab: Lab) -> None:
    lab.rack.refuse["no vlan 30"] = INVALID
    lab.rack.before_at[("end", 2)] = INVALID
    e = go(lab, ["no vlan 30", "no vlan 31"])
    # AMBIGUOUS (DESIGN.md 90.42 table of point 9, row of 90.32): written `")." + T`; read as one space
    # between, as every 2a sentence has it
    assert str(e) == (f"{WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before `end` that cannot "
                      f"be tied to one line ({INVALID}); 1 of 2 rollback lines went in{tail(1, 'no vlan 30')}). {HAND}")
    assert e.rolled_back is False


def test_p9_the_row_of_90_32_before_a_rollback_line_with_the_tail(lab: Lab) -> None:
    """Case C8: the line before which the refusal was printed counts by its own answer."""
    rb = ["no logging host 192.0.2.50", "logging host 198.51.100.7", "snmp-server location ROOM-2",
          "no ntp server 198.51.100.5"]
    lab.rack.refuse["no logging host 192.0.2.50"] = INVALID
    lab.rack.before_at[("snmp-server location ROOM-2", 1)] = "% Invalid input detected at a later place"
    e = go(lab, rb)
    assert str(e) == (f"{WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before the rollback line "
                      "`snmp-server location ROOM-2` that cannot be tied to one line (% Invalid input detected at a "
                      f"later place); 2 of 4 rollback lines went in{tail(1, 'no logging host 192.0.2.50', j=1)}). {HAND}")
    assert row("no ntp server 198.51.100.5")[1:] == (False, "not sent: a refusal was printed before the line before", "")


def test_p9_no_rollback_line_written_keeps_the_2a_words(lab: Lab) -> None:
    lab.rack.raise_at[("configure terminal", 2)] = ConnectionError("lost")
    e = go(lab, DOCS)
    assert str(e) == f"{WHY} THE ROLLBACK COULD NOT BE SENT (lost). {HAND}"
    assert e.rolled_back is False


def test_p9_a_hostname_line_changes_nothing_in_the_rules(lab: Lab) -> None:
    """Point 1: the name in front of the bracket is never compared."""
    rb = ["hostname R9", "interface GigabitEthernet1/0/2", " description old", "no vlan 30"]
    lab.rack.refuse["description old"] = INVALID
    e = go(lab, rb)
    assert str(e) == not_done(3, 4, tail(1, "description old"))
    assert after_entry(lab.rack) == [*rb[:3], "exit", "no vlan 30", "end"]


def test_p9_a_hostname_line_with_nothing_refused(lab: Lab) -> None:
    rb = ["hostname R9", "interface GigabitEthernet1/0/2", " description old"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True


# =============================================================================================
# Point 1, S2 and R4: an indentation that cannot be read runs the whole rollback as in 2a
# =============================================================================================

UNREADABLE = {
    "tab-in-a-command-line": ["interface GigabitEthernet1/0/2", "\tdescription old", " shutdown", "no vlan 30"],
    "tab-in-a-bang-line": ["interface GigabitEthernet1/0/2", " description old", "\t!", " shutdown", "no vlan 30"],
    "only-white-space-with-a-tab": ["interface GigabitEthernet1/0/2", " description old", "  \t", " shutdown",
                                    "no vlan 30"],
    "no-parent": ["  description old", "interface GigabitEthernet1/0/2", "  shutdown", "no vlan 30"],
    "levels-0-2-1": ["interface GigabitEthernet1/0/2", "  description old", " shutdown", "no vlan 30"],
    "levels-0-1-3-2": ["router bgp 64500", " address-family ipv4", "   description old", "  shutdown", "no vlan 30"],
}


@pytest.mark.parametrize("name", list(UNREADABLE))
def test_s2_unreadable_with_nothing_refused_is_the_2a_rollback(lab: Lab, name: str) -> None:
    rb = UNREADABLE[name]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert after_entry(lab.rack) == [*rb, "end"]


@pytest.mark.parametrize("name", list(UNREADABLE))
def test_s2_unreadable_with_a_refused_line_stops_there_with_the_2a_words(lab: Lab, name: str) -> None:
    rb = UNREADABLE[name]
    lab.rack.refuse["description old"] = INVALID
    i = [x.strip() for x in rb].index("description old")
    e = go(lab, rb)
    assert str(e) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED (the device refused the rollback line `description old` "
                      f"({INVALID})): {i} of {len(rb)} rollback lines went in before it. {HAND}")
    assert e.rolled_back is False
    assert after_entry(lab.rack) == [*rb[:i + 1], "end"]  # no `exit`, no line after it
    assert [r[1:] for r in rb_rows()[i + 1:]] == [(False, "not sent: the line before was refused", "")] * (len(rb) - i - 1)


def test_s2_the_test_is_made_on_all_lines_before_the_first_is_sent(lab: Lab) -> None:
    """A tab in a LATER line turns the going-on off: the refused `no` line stops the rollback as in 2a."""
    rb = ["no vlan 29", "no vlan 30", "interface GigabitEthernet1/0/2", "\tdescription old"]
    lab.rack.refuse["no vlan 29"] = INVALID
    e = go(lab, rb)
    assert str(e) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED (the device refused the rollback line `no vlan 29` "
                      f"({INVALID})): 0 of 4 rollback lines went in before it. {HAND}")
    assert after_entry(lab.rack) == ["no vlan 29", "end"]


def test_limit_11_uneven_indentation_runs_as_before_2b(lab: Lab) -> None:
    """The example of limit 11, word for word as in 2a."""
    rb = ["interface GigabitEthernet1/0/2", "  description old", " shutdown"]
    lab.rack.refuse["description old"] = INVALID
    e = go(lab, rb)
    assert str(e) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED (the device refused the rollback line `description old` "
                      f"({INVALID})): 1 of 3 rollback lines went in before it. {HAND}")


def test_s2_even_dedents_0_2_4_2_0_stay_readable(lab: Lab) -> None:
    """Readable: the refused `no` line goes on (in 2a it would stop)."""
    rb = ["router bgp 64500", "  address-family ipv4", "    no network 192.0.2.0 mask 255.255.255.0",
          "    network 198.51.100.0 mask 255.255.255.0", "  exit-address-family", "no ip prefix-list P1"]
    lab.rack.refuse["no network 192.0.2.0 mask 255.255.255.0"] = INVALID
    lab.rack.top_only.add("no ip prefix-list P1")
    e = go(lab, rb)
    assert str(e) == not_done(5, 6, tail(1, "no network 192.0.2.0 mask 255.255.255.0"))
    assert after_entry(lab.rack) == [*rb, "end"]


# =============================================================================================
# Point 12: the stated limits, each shown as the contract states it
# =============================================================================================

def test_limit_1_two_places_with_the_same_prompt_lines_go_into_the_sibling_place(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected",
          " address-family ipv4 vrf B", "  redistribute static"]
    lab.rack.no_enter["address-family ipv4 vrf B"] = "% VRF B does not have an RD configured."
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    # the limit: the line written for vrf B ran in vrf A
    assert place_of(lab.rack, "  redistribute static") == ("router:bgp 64500", "af:ipv4 vrf A")


def test_limit_1_closed_by_exit_address_family_every_move_is_checked(lab: Lab) -> None:
    rb = ["router bgp 64500", " address-family ipv4 vrf A", "  redistribute connected", "  exit-address-family",
          " address-family ipv4 vrf B", "  redistribute static", "  exit-address-family"]
    lab.rack.no_enter["address-family ipv4 vrf B"] = "% VRF B does not have an RD configured."
    e = go(lab, rb)
    assert str(e) == not_done(5, 7, tail(j=2))
    assert "  redistribute static" not in arrived_lines(lab.rack)


def test_limit_3_a_top_level_line_after_a_block_runs_at_the_top_when_only_the_top_knows_it(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "no vlan 30"]
    lab.rack.top_only.add("no vlan 30")
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert after_entry(lab.rack) == [*rb, "end"]  # no `exit`: sent while the device is in the block
    assert place_of(lab.rack, "no vlan 30") == ()


def test_limit_3_a_line_known_in_the_block_and_at_the_top_runs_in_the_block(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "shutdown"]
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert place_of(lab.rack, "shutdown") == ("if:GigabitEthernet1/0/2",)


def test_limit_4_a_first_level_line_the_block_before_knows_its_lines_go_into_that_block(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "track-group 7", " member 1"]
    lab.rack.known_in["track-group 7"] = "if"
    e = go(lab, rb)
    assert str(e) == SENT_2A
    assert e.rolled_back is True
    assert place_of(lab.rack, " member 1") == ("if:GigabitEthernet1/0/2",)


def test_limit_6_a_top_line_that_keeps_the_place_prompt_makes_the_rollback_flat(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "no vlan 30", "no vlan 31"]
    lab.rack.top_only |= {"no vlan 30", "no vlan 31"}
    lab.rack.prompt_at[("no vlan 30", 1)] = "R1(config-if)#"
    lab.rack.refuse["no vlan 31"] = INVALID
    e = go(lab, rb)
    reason = ("the prompt after `no vlan 30` is R1(config-if)#, a place, and the lines after `no vlan 30` stand at "
              "its level")
    assert str(e) == not_done(3, 4, tail(1, "no vlan 31"), reason)


def test_limit_6_with_nothing_refused_it_is_the_2a_rollback(lab: Lab) -> None:
    rb = ["interface GigabitEthernet1/0/2", " description old", "no vlan 30", "no vlan 31"]
    lab.rack.top_only |= {"no vlan 30", "no vlan 31"}
    lab.rack.prompt_at[("no vlan 30", 1)] = "R1(config-if)#"
    e = go(lab, rb)
    assert str(e) == SENT_2A


# =============================================================================================
# Point 10: Junos stops at the first refused line, with its new sentence
# =============================================================================================

EDGE = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
J_APPLY = ["set system ntp server 192.0.2.123"]
J_ROLLBACK = ["delete system ntp server 192.0.2.123", "set system ntp server 192.0.2.124",
              "set system ntp server 192.0.2.125"]


@pytest.mark.parametrize("revert, d", [(None, 10), (Duration(5, "min"), 5)])
def test_p10_junos_a_refused_rollback_line(lab: Lab, revert: Duration | None, d: int) -> None:
    lab.junos.say[J_ROLLBACK[1]] = "syntax error."
    with pytest.raises(ChangeError) as e:
        run(EDGE, J_APPLY, J_ROLLBACK, revert=revert)
    assert until(str(e.value)) == ("The change on edge1 failed: the verify line `the test` is false. THE ROLLBACK WAS "
                                   f"NOT COMMITTED (the device refused the rollback line `{J_ROLLBACK[1]}`): Bogolang "
                                   "emptied the draft and committed nothing. "
                                   + TIMER3.replace("10 minute", f"{d} minute"))
    assert e.value.rolled_back is False
    log = lab.junos.log
    i = log.index(J_ROLLBACK[1])
    assert J_ROLLBACK[2] not in log
    assert "rollback 0" in log[i + 1:]
    assert not [x for x in log[i + 1:] if x.startswith("commit")]


# =============================================================================================
# Point 11: the warnings of `bogo check`
# =============================================================================================

W_STOP = "this rollback will stop at its first refused line"


def _check(tmp_path: Path, apply: list[str], rollback: list[str]) -> tuple[bool, list[str]]:
    body = ('d = Device(name="R1", ip=192.0.2.1, platform="iosxe")\n'
            "change on d:\n    apply:\n" + "".join(f"        {x}\n" for x in apply) +
            "    rollback:\n" + "".join(f"        {x}\n" for x in rollback) +
            "    verify:\n        1 == 1\n")
    b = make_build(tmp_path, {"main.bogo": in_main(body)})
    return b.ok, [render(d) for d in b.diags if d.level == "warning"]


def opener_words(line: str) -> str:
    """The words of correction A (3)."""
    return (f"the lines after `{line}` stand at its level; if they belong to it, write them under it; if `{line}` "
            "is refused, this rollback stops there")


def test_p11_an_opener_with_nothing_under_it_and_a_sibling_after_it_warns_in_the_rollback_only(
        tmp_path: Path) -> None:
    """Correction A (1) and (3): the section rollback only, the new words."""
    ok, warns = _check(tmp_path, ["vlan 30", "name users"], ["interface GigabitEthernet1/0/2", "description old"])
    assert ok, warns  # a warning, never a refusal
    # ruling 3 on the corrected text: at the opener line (body line 7, program line 11)
    assert [w for w in warns if opener_words("interface GigabitEthernet1/0/2") in w and "main.bogo:11:" in w], warns
    assert not [w for w in warns if "vlan 30" in w], warns  # nothing on the apply section
    assert not [w for w in warns if "indent the lines" in w], warns  # the old words are gone


@pytest.mark.parametrize("line", [" vrf forwarding A", " ip vrf forwarding A", " vrf member A", " crypto map VPN"])
def test_p11_no_warning_for_interface_lines_that_open_nothing(tmp_path: Path, line: str) -> None:
    """Correction A (2): below another line, only `address-family` and `class` open a place."""
    ok, warns = _check(tmp_path, ["no vlan 31"], ["interface GigabitEthernet1/0/2", line, " description old"])
    assert ok
    assert not [w for w in warns if "stand at its level" in w], warns


def test_p11_no_opener_warning_when_it_is_not_needed(tmp_path: Path) -> None:
    rollback = ["interface GigabitEthernet1/0/2",  # the sibling is itself on the list
                "interface GigabitEthernet1/0/3", " shutdown",
                "vlan 30",  # the sibling starts with `no`
                "no vlan 31",
                "vlan 32",  # the sibling starts with `default`
                "default interface GigabitEthernet1/0/4",
                "router bgp 64500",  # even dedents 0 / 2 / 4 / 2 / 0, every opener with lines under it
                "  address-family ipv4", "    network 192.0.2.0 mask 255.255.255.0", "  exit-address-family",
                "no ip prefix-list P1"]
    ok, warns = _check(tmp_path, ["no vlan 31"], rollback)
    assert ok
    assert not [w for w in warns if "stand at its level" in w or W_STOP in w], warns


def test_p11_an_opener_nested_with_a_sibling_after_it_warns(tmp_path: Path) -> None:
    ok, warns = _check(tmp_path, ["no vlan 31"], ["router bgp 64500", " address-family ipv4",
                                                  " neighbor 192.0.2.9 remote-as 64501",
                                                  "policy-map P", " class C1", " description legacy", " class C2",
                                                  "  set dscp af11"])
    assert ok
    # at the opener lines: `address-family ipv4` on program line 11, `class C1` on line 14
    assert [w for w in warns if opener_words("address-family ipv4") in w and "main.bogo:11:" in w], warns
    assert [w for w in warns if opener_words("class C1") in w and "main.bogo:14:" in w], warns
    # `class C2` has lines under it: no warning for it
    assert not [w for w in warns if "`class C2`" in w], warns


def test_p11_no_opener_warning_on_the_apply_section(tmp_path: Path) -> None:
    ok, warns = _check(tmp_path, ["interface GigabitEthernet1/0/2", "description new", "vlan 30", "name users"],
                       ["no vlan 30"])
    assert ok
    assert not [w for w in warns if "stand at its level" in w], warns


# With one apply line, rollback line k (1 first) stands on line 9 + k of the program (in_main adds 4).
@pytest.mark.parametrize("rollback, words, line", [
    (["interface GigabitEthernet1/0/2", "\tdescription old", " shutdown", "\tno shutdown"],
     "a tab in the indentation", 11),  # the first line with a tab
    (["interface GigabitEthernet1/0/2", "  description old", " shutdown"], "uneven indentation", 12),
], ids=["tab", "uneven"])
def test_p11_an_indentation_that_cannot_be_read_warns(tmp_path: Path, rollback: list[str], words: str,
                                                      line: int) -> None:
    body = ('d = Device(name="R1", ip=192.0.2.1, platform="iosxe")\n'
            "change on d:\n    apply:\n        no vlan 31\n"
            "    rollback:\n" + "".join(f"        {x}\n" for x in rollback) +
            "    verify:\n        1 == 1\n")
    b = make_build(tmp_path, {"main.bogo": in_main(body)})
    warns = [(d.line, render(d)) for d in b.diags if d.level == "warning"]
    assert b.ok, warns  # a warning, not an error: such a script worked before
    # rulings 2 and 3 of 2026-12-02: one warning holding both parts, at the offending line
    assert [n for n, w in warns if words in w and W_STOP in w] == [line], warns


def test_p11_a_line_with_no_line_above_it_stays_the_error_of_the_check(tmp_path: Path) -> None:
    """Ruling 4 of 2026-12-02: the existing error stays; this case is not a warning of point 11. At run
    time (a filled template, the Python interface) it runs as in 2a: see UNREADABLE["no-parent"]."""
    body = ('d = Device(name="R1", ip=192.0.2.1, platform="iosxe")\n'
            "change on d:\n    apply:\n        no vlan 31\n"
            "    rollback:\n          description old\n        interface GigabitEthernet1/0/2\n"
            "         shutdown\n    verify:\n        1 == 1\n")
    b = make_build(tmp_path, {"main.bogo": in_main(body)})
    assert not b.ok
    errors = [(d.line, render(d)) for d in b.diags if d.level == "error"]
    assert [n for n, w in errors if "this line starts to the left of the first line of its section" in w] == [11, 12], errors
    assert not [d for d in b.diags if d.level == "warning" and W_STOP in render(d)]


# =============================================================================================
# Section 16: the property test, small and seeded
# =============================================================================================
# Kept out of the generator as the contract says (S4): flat sections, openers that enter nothing,
# sibling places of the same prompt, a line known in a place and at the top, the line of limit 4.

def _generate(rnd: random.Random) -> tuple[list[str], list[tuple[str, ...] | None], Rack]:
    lines: list[str] = []
    places: list[tuple[str, ...] | None] = []  # the place each line was written for; None: no command
    rack = Rack()
    count = [0]

    def u() -> int:
        count[0] += 1
        return count[0]

    def add(text: str, place: tuple[str, ...] | None) -> None:
        lines.append(text)
        places.append(place)

    used: set[str] = set()
    for _ in range(rnd.randint(1, 5)):
        kind = rnd.choice(["global", "global", "if", "if", "bgp", "pmap", "bang"])
        if kind in used and kind in ("bgp", "pmap"):
            kind = "if"
        used.add(kind)
        n = u()
        if kind == "global":
            text = rnd.choice([f"no vlan {n}", f"no ip prefix-list P{n}", f"no logging host 203.0.113.{n}",
                               f"logging host 198.51.100.{n}"])
            rack.top_only.add(text)
            add(text, ())
        elif kind == "bang":
            add(f"! note {n}", None)
        elif kind == "if":
            opener = f"interface GigabitEthernet1/0/{n}"
            add(opener, ())
            here = (place_id(opener),)
            for k in range(rnd.randint(1, 3)):
                m = u()
                choices = [f" description d{m}", f" mtu {1400 + m}", f" no switchport access vlan {m}"]
                if k:
                    choices.append(f" ! c{m}")
                text = rnd.choice(choices)
                add(text, None if text.strip().startswith("!") else here)
            if "exit" not in used and rnd.random() < 0.3:
                used.add("exit")
                add(" exit", here)
        elif kind == "bgp":
            add("router bgp 64500", ())
            r = (place_id("router bgp 64500"),)
            for _af in range(rnd.randint(1, 2)):
                m = u()
                af = f" address-family ipv4 vrf V{m}"
                add(af, r)
                a = (*r, place_id(af))
                for _c in range(rnd.randint(1, 2)):
                    q = u()
                    add(rnd.choice([f"  network 192.0.2.{q} mask 255.255.255.255",
                                    f"  redistribute static route-map RM{q}",
                                    f"  no neighbor 198.51.100.{q} activate"]), a)
                if "exitaf" not in used and rnd.random() < 0.4:
                    used.add("exitaf")
                    add("  exit-address-family", a)
        else:
            pm = f"policy-map PM{n}"
            add(pm, ())
            p = (place_id(pm),)
            for _c in range(rnd.randint(1, 2)):
                m = u()
                cl = f" class C{m}"
                add(cl, p)
                c = (*p, place_id(cl))
                for _d in range(rnd.randint(1, 2)):
                    q = u()
                    add(rnd.choice([f"  bandwidth {100 + q}", f"  no set dscp cs{q}"]), c)
    for text, place in zip(lines, places):
        if place is not None and rnd.random() < 0.2:
            rack.refuse[text.strip()] = INVALID
            rack.refuse_to[text.strip()] = rnd.choice(["stay", "stay", "top", "up"])
    return lines, places, rack


PARSE = re.compile(r": (\d+) of (\d+) rollback lines went in"
                   r"(?:; the device refused (\d+), (?:the first )?`[^`]*` \([^)]*\))?"
                   r"(?:; (\d+) (?:was|were) not sent)?"
                   r"\. No timer was set on the device: check it by hand now\.$")


def test_property_no_line_runs_in_another_place_and_the_counts_add_up(lab: Lab) -> None:
    rnd = random.Random(20261202)
    for case in range(300):
        lines, places, rack = _generate(rnd)
        lab.rack = rack
        device._RECORD.clear()  # type: ignore[attr-defined]
        with pytest.raises(ChangeError) as e:
            run(dev(), APPLY, lines)
        msg = str(e.value)
        where = f"case {case}: {lines!r}\n{msg}\nrefused {rack.refuse_to!r}\n{rack.sent!r}"
        start = max(i for i, a in enumerate(rack.arrived) if a[0] == "configure terminal")
        got = [a for a in rack.arrived[start + 1:] if a[0] not in ("exit", "end")]
        index = {text: i for i, text in enumerate(lines)}
        ran = refused = 0
        for text, place, verdict in got:
            assert text in index, where
            want = places[index[text]]
            if verdict == "ran":
                ran += 1
            else:
                refused += 1
            # no command line runs, or is refused (correction E), in a place other than the one it was
            # written for
            if want is not None:
                assert place == want, f"{text!r} {verdict} in {place}, written for {want}\n{where}"
        m = len(lines)
        j = m - ran - refused
        if refused == 0 and ran == m:
            assert msg == SENT_2A and e.value.rolled_back is True, where
        else:
            assert e.value.rolled_back is False, where
            p = PARSE.search(msg)
            assert p, where
            assert (int(p.group(1)), int(p.group(2))) == (ran, m), where
            assert int(p.group(3) or 0) == refused, where
            assert int(p.group(4) or 0) == j, where
        # nothing written after a stop but the one `end`; a line recorded `not sent` never arrived
        assert rack.sent[-1] == "end" and "configure confirm" not in rack.sent, where
        texts = [a[0] for a in got]
        for command, ok, error, _said in rb_rows():
            if error.startswith("not sent"):
                assert command[len("[rollback] "):] not in texts, where


# =============================================================================================
# Section 16, "On `Wire`": the reading, through the package's real send_command and read_channel
# =============================================================================================

import test_change_record_independent as rec  # noqa: E402  the honest fake below the package, not edited

LOG = rec.LOG


class WireRack(rec.Channel):  # type: ignore[misc]
    """The Channel of the 2a tests, with nested places, `exit`, and a refusal that drops to the top.
    pieces[line]: the device's whole output for that line, in pieces (echo included); the place stays.
    drop: refused lines after which the device stands at the top."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.pieces: dict[str, list[str]] = {}
        self.drop: set[str] = set()
        self.exit_hook: Callable[[str], bool] | None = None

    def prompt(self) -> str:
        return f"R1(config{'-' + self.stack[-1] if self.stack else ''})#" if self.config else "R1#"

    def _write(self, out_data: str) -> None:
        line = out_data.rstrip("\n")
        if line == "\x03":
            self.written.append(out_data)
            self.config, self.stack = False, []
            self.queue.append(f"^C\r\n{self.prompt()}")
            return
        w = line.strip()
        if w == "exit" and self.exit_hook is not None and self.exit_hook(line):
            self.written.append(out_data)
            return
        self.written.append(out_data)
        if w in self.pieces:
            self.queue.extend(self.pieces.pop(w))
            return
        answer = ""
        if w in self.refuse:
            answer = INVALID + "\r\n"
            if w in self.drop:
                self.stack = []
        elif w == "configure terminal":
            self.config, self.stack = True, []
            answer = ENTER + "\r\n"
        elif w == "end":
            self.config, self.stack = False, []
        elif w == "exit":
            if self.stack:
                self.stack.pop()
            else:
                self.config = False
        elif w.startswith("interface "):
            self.stack = ["if"]
        self.queue.append(f"{line}\r\n{answer}{self.prompt()}")
        if w in self.after:
            self.queue.append(f"\r\n{self.after.pop(w)}\r\n{self.prompt()}")


@pytest.fixture
def wire(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WireRack:
    c = WireRack()
    rec._install(c, tmp_path, monkeypatch)
    return c


@pytest.fixture
def wire1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WireRack:
    """The same, with ONE false clock for device.py and the package (as rec.OneClock in the 90.41
    tests): a device that answers late needs both waits on the same time, as on a real device."""
    c = WireRack()
    rec._install(c, tmp_path, monkeypatch)
    one = rec.OneClock()
    for m in (device, rec.nm_base, rec.nm_cisco):
        monkeypatch.setattr(m, "time", one)
    return c


W_APPLY = ["interface GigabitEthernet1", " description new"]
W_ROLLBACK = ["interface GigabitEthernet1", " description old", "no vlan 30"]


def _wire_run(rollback: list[str]) -> ChangeError:
    with pytest.raises(ChangeError) as e:
        run(dev(), W_APPLY, rollback)
    return e.value


def _order(c: WireRack, *lines: str) -> bool:
    got = rec.sent_lines(c)
    start = max(i for i, x in enumerate(got) if x == "configure terminal")
    idx = [got.index(x, start) if x in got[start:] else -1 for x in lines]
    return -1 not in idx and idx == sorted(idx)


def test_wire_a_refusal_in_pieces_with_a_log_message_between(wire: WireRack) -> None:
    wire.pieces["description old"] = [" description old\r\n", "% Invalid input detected", " at '^' marker.\r\n",
                                      f"{LOG}\r\n", "R1(config-if)#"]
    e = _wire_run(W_ROLLBACK)
    assert str(e) == not_done(2, 3, tail(1, "description old"))
    assert _order(wire, "description old", "exit", "no vlan 30")


def test_wire_a_refusal_that_moves_the_prompt_to_the_top(wire: WireRack) -> None:
    rb = ["interface GigabitEthernet1", " no description", " shutdown", "no vlan 30"]
    wire.refuse.add("no description")
    wire.drop.add("no description")
    e = _wire_run(rb)
    assert str(e) == not_done(2, 4, tail(1, "no description", j=1))
    got = rec.sent_lines(wire)
    start = max(i for i, x in enumerate(got) if x == "configure terminal")
    assert "shutdown" not in got[start:] and "exit" not in got[start:]
    assert _order(wire, "no description", "no vlan 30")


def _exit_answers(c: WireRack, pieces: list[tuple[float, str]], pop: bool) -> None:
    """The `exit` of Bogolang: its echo at once, then each piece at its time after the write."""
    def hook(line: str) -> bool:
        if pop and c.stack:
            c.stack.pop()
        c.queue.append(f"{line}\r\n")
        t = device.time.t  # type: ignore[attr-defined]
        for after, piece in pieces:
            c.timed.append((t + after, piece))
        return True

    c.exit_hook = hook


def test_wire_the_exit_with_its_prompt_late_within_the_quiet(wire1: WireRack) -> None:
    """The `exit` of Bogolang: its echo at once, its prompt 0.5 s later. It reaches the top: X is sent."""
    wire1.refuse.add("description old")
    _exit_answers(wire1, [(0.5, "R1(config)#")], pop=True)
    e = _wire_run(W_ROLLBACK)
    assert str(e) == not_done(2, 3, tail(1, "description old"))
    assert _order(wire1, "description old", "exit", "no vlan 30")


def test_wire_the_exit_refused_late_within_the_quiet(wire1: WireRack) -> None:
    """The `exit` of Bogolang: its prompt at 0.1 s, then its refusal at 0.9 s, inside the quiet of the
    prompt (90.33, 90.37 point 1): the refusal is read, REASON 2."""
    wire1.refuse.add("description old")
    _exit_answers(wire1, [(0.1, "R1(config-if)#"), (0.9, f"\r\n{INVALID}\r\nR1(config-if)#")], pop=False)
    e = _wire_run(W_ROLLBACK)
    assert str(e) == not_done(1, 3, tail(1, "description old", j=1), f"the device refused `exit` ({INVALID})")
    assert not _order(wire1, "no vlan 30")


def test_wire_a_late_refusal_of_a_no_line_never_lets_the_rollback_go_on(wire: WireRack) -> None:
    """Later than the quiet, it is text before the next line: 90.32 stops the rollback (K = 0: 2a words)."""
    wire.later["no vlan 30"] = INVALID
    e = _wire_run(["no vlan 30", "no vlan 31", "no vlan 32"])
    assert str(e) == (f"{WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before the rollback line "
                      f"`no vlan 31` that cannot be tied to one line ({INVALID}); 2 of 3 rollback lines had been sent "
                      f"when it was seen). {HAND}")
    assert not _order(wire, "no vlan 32")


def test_wire_a_late_refusal_before_an_exit_of_bogolang(wire: WireRack) -> None:
    wire.refuse.add("description old")
    wire.later["description old"] = INVALID
    e = _wire_run(W_ROLLBACK)
    assert str(e) == (f"{WHY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before `exit`, sent by "
                      f"Bogolang, that cannot be tied to one line ({INVALID}); 1 of 3 rollback lines went in"
                      f"{tail(1, 'description old', j=1)}). {HAND}")
    assert not _order(wire, "no vlan 30")


def test_wire_a_line_cut_short_after_an_earlier_refusal(wire: WireRack) -> None:
    wire.refuse.add("no vlan 30")
    wire.cut["no vlan 31"] = NetmikoReadTimeout("Pattern not detected")
    e = _wire_run(["no vlan 30", "no vlan 31", "no vlan 32"])
    msg = str(e)
    # the 2a row "cut short" with the tail; its REASON is the words of 2a, not fixed here
    assert msg.startswith(f"{WHY} THE ROLLBACK WAS NOT COMPLETED ("), msg
    assert msg.endswith(f"): 0 of 3 rollback lines went in{tail(1, 'no vlan 30', j=1)}. {HAND}"), msg
    assert e.rolled_back is False
