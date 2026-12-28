"""The change block over an open NETCONF session, on Junos (step 5c of 0.4.0, DESIGN.md 91.23). The server of
tests/test_netconf.py with a small configuration behind it, on 127.0.0.1 and ::1 only. What it answers has the
forms seen on one virtual switch; every name in it is made up. K and CM numbers are those of the contract, CX
its cases, CF its planted faults."""
from __future__ import annotations

import copy
import pickle
import re
import subprocess
import sys
import textwrap
import threading
import time
import types
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

from conftest import PROJECT, code, in_main, make_build, where

pytest.importorskip("paramiko")

import test_netconf as part4  # noqa: E402
from bogolang import change, clock, device, netconf as ncm  # noqa: E402
from bogolang.change import Change, ChangeError, __bogo_change__, _forget_all, _waits  # noqa: E402
from bogolang.device import Device, Session  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.netconf import NetconfSession, netconf  # noqa: E402
from bogolang.units import Duration  # noqa: E402
from test_junos_change_independent import until as untils  # noqa: E402
from test_netconf import B10, B11, PW, Server, answer, both, framings, serve, store  # noqa: E402, F401

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
NEED = [f"urn:ietf:params:netconf:capability:{x}:1.0" for x in ("candidate", "confirmed-commit", "validate")] + [
    "http://xml.juniper.net/netconf/junos/1.0"]
CAPS = [B10, B11, *NEED]
A, D, B = "set interfaces ge-0/0/5 description spare", "delete interfaces ge-0/0/5 description spare", "rollback 1"
MIN = Duration(1, "min")
KI = KeyboardInterrupt
LEAVE = ["discard", "unlock"]
GONE = [*LEAVE, "close"]
APPLY = ["get-config", "lock", f"load {A}", "compare", "validate"]
MADE = [*APPLY, "confirmed 60"]
BACK = [f"load {B}", "compare"]


def err(message: str, tag: str = "operation-failed", more: str = "") -> str:
    return (f"<rpc-error><error-type>protocol</error-type><error-tag>{tag}</error-tag><error-severity>error"
            f"</error-severity><error-message>{message}</error-message>{more}</rpc-error>")


BAD = err("\nsyntax error\n", more="<error-info><bad-element>x</bad-element></error-info>")
SAID = "operation-failed (protocol), syntax error"
REVOKED = err("access has been revoked.")
WARN = "<rpc-error><error-severity>warning</error-severity><error-message>\nstatement not found\n</error-message></rpc-error>"
ENGINE = "<commit-results><routing-engine><name>localre</name>{}</routing-engine></commit-results>"


class Box:
    """The device: a configuration, a draft, a lock, the commits, and a timer that the test ends by hand.
    on: for a request, what each arrival of it does, in order: an answer, "cut", "mute", a function; None: the
    usual answer."""

    def __init__(self, serve: Any, host: str = "127.0.0.1", caps: list[str] | None = None, **kw: Any) -> None:
        self.running, self.before = ["set system host-name R1"], [["set system host-name old"]]
        self.draft = list(self.running)
        self.locked = self.revoked = False
        self.timer: list[str] | None = None
        self.ops: list[str] = []
        self.on: dict[str, list[Any]] = {}
        self.rows = 0
        self.texts: list[str] = []
        self.s: Server = serve(host, caps=CAPS if caps is None else caps, reply=self.reply, **kw)

    def cut(self) -> None:
        for t in self.s.transports:
            t.close()

    def fire(self) -> None:
        """The timer ends: the old configuration is active, and the lock is taken away (F43, F44)."""
        assert self.timer is not None
        self.before.insert(0, self.running)
        self.running, self.timer = self.timer, None
        self.draft, self.revoked, self.locked = list(self.running), self.locked, False

    def reply(self, text: str, mid: str) -> bytes | None:
        self.texts.append(text)
        e = list(ET.fromstring(text))[0]
        op, arg = self.read(e)
        self.ops.append(f"{op} {arg}".strip())
        act = (self.on.get(op) or [None]).pop(0)
        if callable(act):
            act = act(self)
        if act == "cut":
            self.cut()
        if act in ("cut", "mute"):
            return None
        if isinstance(act, bytes):
            return act
        return self.s.frame(answer(self.do(op, arg) if act is None else act, mid))

    @staticmethod
    def read(e: ET.Element) -> tuple[str, str]:
        name = e.tag.rsplit("}", 1)[-1]
        if name == "load-configuration":
            return "load", f"rollback {e.get('rollback')}" if e.get("rollback") else "".join(e.itertext())
        if name == "commit" and len(e):
            return "confirmed", "".join(e.itertext())
        return {"get-configuration": "compare", "discard-changes": "discard", "close-session": "close"}.get(name, name), ""

    def do(self, op: str, arg: str) -> str:
        if op in ("get-config", "get"):
            return f"<data><configuration>{''.join(f'<l>{escape(x)}</l>' for x in self.running)}</configuration></data>"
        if op == "lock":
            self.locked = True
        elif op == "load":
            w = arg.split(" ", 1)
            if w[0] == "rollback":
                self.draft = list(self.before[int(w[1]) - 1])
            elif w[0] == "set":
                self.draft += [arg] if arg not in self.draft else []
            elif "set " + w[1] in self.draft:
                self.draft.remove("set " + w[1])
            else:
                return WARN + "<ok/>"
        elif op == "compare":
            new, old = [] if self.revoked else self.draft, [] if self.revoked else self.running
            lines = [f"+  {x[4:]};" for x in new if x not in old] + [f"-  {x[4:]};" for x in old if x not in new]
            shown = "\n".join(["\n[edit]", *lines, ""]) if lines else "\n"
            return f"<configuration-information><configuration-output>{escape(shown)}</configuration-output></configuration-information>"
        elif op in ("confirmed", "commit"):
            self.rows += 1
            if op == "confirmed":
                self.timer = list(self.running)
            else:
                self.timer = None
            self.before.insert(0, self.running)
            self.running = list(self.draft)
            return ENGINE.format("") + "<ok/>"
        elif op == "discard":
            if self.revoked:
                return REVOKED
            self.draft = list(self.running)
        elif op == "unlock":
            self.locked, self.draft = False, list(self.running)
        return "<ok/>"


@pytest.fixture
def box(serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Box]:  # noqa: F811
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(change, "_local", lambda t: t.astimezone(timezone(timedelta(hours=1))))
    return lambda *a, **kw: Box(serve, *a, **kw)


class Clocks:
    """The two clocks of change.py only, moved by hand (section 17)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.s, self.w = 1000.0, datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc)
        self.stop: list[int] = []  # the readings of the steady clock left before it raises
        real = clock

        class Wall:
            now_utc = staticmethod(lambda: self.w)

            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

        monkeypatch.setattr(change, "time", types.SimpleNamespace(monotonic=self.steady))
        monkeypatch.setattr(change, "clock", Wall())

    def steady(self) -> float:
        return self.s

    def move(self, s: float, w: float | None = None) -> None:
        self.s += s
        self.w += timedelta(seconds=s if w is None else w)


@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Clocks:
    return Clocks(monkeypatch)


def until(text: str) -> str:
    """The time of a sentence taken out."""
    return re.sub(r"(Try again in [^,]*, after ).*?(?=\. )", r"\1UNTIL", untils(text))


def opened(b: Box, **kw: Any) -> NetconfSession:
    return part4.opened(b.s, **kw)


def go(nc: Any, tests: list[Callable[[], object]] | None = None, apply: list[str] | None = None,
       rollback: list[str] | None = None, revert: Duration | None = MIN) -> tuple[BaseException | None, Change]:
    """What the written block does: what came out of it, and its result. The door is shut after it."""
    result = Change()
    door = nc._door if isinstance(nc, NetconfSession) else None
    try:
        with __bogo_change__(nc, revert, result) as c:
            c.section("apply")
            for x in [A] if apply is None else apply:
                c.line(x)
            c.section("rollback")
            for x in [B] if rollback is None else rollback:
                c.line(x)
            if tests:
                c.section("verify")
                for t in tests:
                    c.check(lambda show, t=t: t(), "T")  # type: ignore[misc]
    except BaseException as e:
        if isinstance(e, ChangeError):
            assert e.change is result and str(e) == result.why and e.rolled_back is result.rolled_back
            assert e.__cause__ is None and (e.__suppress_context__ or e.__context__ is None)
        return e, result
    finally:
        if isinstance(nc, NetconfSession):
            assert nc._door is door
    return None, result


def stop_at(nc: NetconfSession, op: str, n: int = 1, after: bool = False, kind: type[BaseException] = KI) -> None:
    """A stop while the nth request of this name runs, or just after its good answer (moment 3)."""
    real, seen = nc._asked, [0]

    def asked(name: str, *a: Any, **k: Any) -> Any:
        seen[0] += name == op
        if name != op or seen[0] != n:
            return real(name, *a, **k)
        if after:
            real(name, *a, **k)
        raise kind

    nc._asked = asked  # type: ignore[method-assign]


def false() -> bool:
    return False


UNTIL = "commit nothing on this device until UNTIL. Check the device."
TIMER = ("The device's own timer of 1 minute(s) takes the change back by itself. The change may still be active until "
         f"then: {UNTIL}")
LATE = ("by the clock of this computer, the device's own timer of 1 minute(s) is over or near its end. The device takes "
        f"the change back by itself. The change may still be active until then: {UNTIL}")
OR = f"If it did not, its own timer of 1 minute(s) takes the change back by itself: {UNTIL}"
CLOSED = " The NETCONF session was closed, so that nothing more sent on it can confirm the change."
CM33 = " The program was stopped (KeyboardInterrupt) while Bogolang released the configuration."
HAD = (" The device refused to empty the draft (operation-failed (protocol), access has been revoked): it had taken the "
       "configuration lock away from this session, as happens when its own timer takes a change back.")
EMPTY, CHECK = " Nothing was left to empty.", " Check that no draft is left on the device."
KIS = "the program was stopped (KeyboardInterrupt)"
NOT = "The change on R1 was not made: "
FAIL = "The change on R1 failed: the verify line `T` is false. "
FREES = " If the device still holds the draft and the lock, it frees them when it ends the session."
HOLD = "NO LINE"
LOST = "the device closed the session before it finished its answer to "


def cm31(why: str) -> str:
    return (f"warning: R1 did not release its configuration ({why}). It may stay locked for others, and a draft may be "
            "left with it, until the device ends the session.\n")


CUT = cm31("the session was cut")
# name: what the server does, the verify lines, a stop (request, which, after its answer), the seconds the clocks move
# in the verify part, then what is expected: the ending of the result, the requests, the sentence, CM31
Row = tuple[dict[str, Any], tuple[str, bool, str], list[str], str, str]
ENDS: dict[str, Row] = {
    "K1": ({}, ("done", False, "confirmed"), [*MADE, "commit", "unlock"], "", ""),
    "K1 R9 lost": ({"on": {"unlock": ["cut"]}}, ("done", False, "confirmed"), [*MADE, "commit", "unlock"], "",
                   cm31(LOST + "the release")),
    "K1 R9 refused": ({"on": {"unlock": [BAD]}}, ("done", False, "confirmed"), [*MADE, "commit", "unlock"], "",
                      cm31(SAID)),
    "K1s": ({"stop": ("unlock",)}, ("done", False, "confirmed"), [*MADE, "commit"],
            "The change on R1 was made and confirmed." + CM33, cm31(KIS)),
    "K2 line": ({"on": {"load": [BAD + "<ok/>"]}}, ("not made", False, "none"), [*APPLY[:3], *LEAVE],
                f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied: the draft was emptied.", ""),
    "K2 line, ok first": ({"on": {"load": ["<ok/>" + BAD]}}, ("not made", False, "none"), [*APPLY[:3], *LEAVE],
                          f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied: the draft was "
                          "emptied.", ""),
    "K2 compare": ({"on": {"compare": [BAD]}}, ("not made", False, "none"), [*APPLY[:4], *LEAVE],
                   f"{NOT}the device refused the read of what will change ({SAID}). Nothing was applied: the draft was "
                   "emptied.", ""),
    "K2 check": ({"on": {"validate": [ENGINE.format(BAD)]}}, ("not made", False, "none"), [*APPLY, *LEAVE],
                 f"{NOT}the device refused the check of the draft ({SAID}). Nothing was applied: the draft was emptied.",
                 ""),
    "K2 commit": ({"on": {"confirmed": [BAD]}}, ("not made", False, "none"), [*MADE, *LEAVE],
                  f"{NOT}the device refused the commit ({SAID}). Nothing was applied: the draft was emptied.", ""),
    "K2 R9 refused": ({"on": {"load": [BAD], "unlock": [BAD]}}, ("not made", False, "none"), [*APPLY[:3], *LEAVE],
                      f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied: the draft was emptied.",
                      cm31(SAID)),
    "K2 stop in R9": ({"on": {"load": [BAD]}, "stop": ("unlock",)}, ("not made", False, "none"), [*APPLY[:3], "discard"],
                      f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied: the draft was emptied."
                      + CM33, cm31(KIS)),
    "K2f": ({"on": {"load": [BAD], "discard": [BAD]}}, ("not made", False, "none"), [*APPLY[:3], *LEAVE],
            f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied. The device refused to empty the draft "
            f"({SAID}), and the lock was given back. Check that no draft is left on the device.", ""),
    "K2f revoked": ({"on": {"load": [BAD], "discard": [REVOKED]}}, ("not made", False, "none"), [*APPLY[:3], *LEAVE],
                    f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied.{HAD}{CHECK}", ""),
    "K2d line": ({"on": {"load": ["cut"]}}, ("not made", False, "none"), APPLY[:3],
                 f"{NOT}{LOST}the line `{A}`. Nothing was applied.{FREES}", ""),
    "K2d neither": ({"on": {"validate": ["<x/>"]}}, ("not made", False, "none"), APPLY,
                    f"{NOT}the answer to the check cannot be used: it holds neither an ok nor an error. Nothing was "
                    f"applied.{FREES}", ""),
    "K2d no output": ({"on": {"compare": ["<ok/>"]}}, ("not made", False, "none"), APPLY[:4],
                      f"{NOT}the answer to the read of what will change cannot be used: it holds no "
                      f"configuration-output. Nothing was applied.{FREES}", ""),
    "K2d stop": ({"stop": ("load",)}, ("not made", False, "none"), APPLY[:2], f"{NOT}{KIS}. Nothing was applied.{FREES}",
                 ""),
    "K2d R8 lost": ({"on": {"load": [BAD], "discard": ["cut"]}}, ("not made", False, "none"), [*APPLY[:3], "discard"],
                    f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied. The draft could not be emptied "
                    f"({LOST}the release).{FREES}", ""),
    "K2d R8 stop": ({"on": {"load": [BAD]}, "stop": ("discard-changes",)}, ("not made", False, "none"), APPLY[:3],
                    f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied. The draft could not be emptied "
                    f"({KIS}).{FREES}", ""),
    "K2d R8 R9 refused": ({"on": {"load": [BAD], "discard": [REVOKED], "unlock": [BAD]}}, ("not made", False, "none"),
                          [*APPLY[:3], *LEAVE], f"{NOT}the device refused the line `{A}` ({SAID}). Nothing was applied. The "
                          f"draft could not be emptied (operation-failed (protocol), access has been revoked).{FREES}", ""),
    "K3 CM40": ({"on": {"lock": [err("\nconfiguration database\nMODIFIED\n")]}}, ("not made", False, "none"), APPLY[:2],
                f"{NOT}the device holds changes that somebody made and did not commit (operation-failed (protocol), "
                "configuration database MODIFIED). They are still there, as they were. Commit them or take them away on the device, "
                "then run the change again. Bogolang sent no line.", ""),
    "K3 CM39": ({"on": {"lock": [err("\nconfiguration database locked by:\n op1 terminal p0 (pid 12)\n", "lock-denied")]}},
                ("not made", False, "none"), APPLY[:2],
                f"{NOT}another session holds the configuration of the device (lock-denied (protocol), configuration "
                "database locked by: op1 terminal p0 (pid 12)). Run it again when that session has left. Bogolang touched no work "
                "of others, and sent no line.", ""),
    "K3 CM10": ({"on": {"lock": [err("permission denied", "access-denied")]}}, ("not made", False, "none"), APPLY[:2],
                f"{NOT}the device did not lock its configuration (access-denied (protocol), permission denied). Somebody else may "
                "hold it or may have left changes that were not committed, or this login may not configure. Bogolang "
                "touched no work of others, and sent no line.", ""),
    "K3d cut": ({"on": {"lock": ["cut"]}}, ("not made", False, "none"), APPLY[:2],
                f"{NOT}{LOST}the lock. No line was sent. If the device made the lock, it keeps it until it ends the "
                "session.", ""),
    "K3d both": ({"on": {"lock": [BAD + "<ok/>"]}}, ("not made", False, "none"), APPLY[:2],
                 f"{NOT}the answer to the lock cannot be used: it says both yes and no ({SAID}). No line was sent. If the "
                 "device made the lock, it keeps it until it ends the session.", ""),
    "K3d stop after": ({"stop": ("lock", 1, True)}, ("not made", False, "none"), APPLY[:2],
                       f"{NOT}{KIS}. No line was sent. If the device made the lock, it keeps it until it ends the session.",
                       ""),
}


def cm16(what: str, why: str) -> str:
    return (f"The change on R1 is not confirmed: {what} while the commit was sent ({why}). The device may have made the "
            "commit. If it did, its own timer of 1 minute(s) takes the change back by itself. The change may still be "
            f"active until then: {UNTIL}")


CANNOT = "the answer to the commit cannot be used: "
UNSURE, RUNS = ("in doubt", False, "unsure"), ("not confirmed", False, "runs")
BACKS, DOUBT = ("not rolled back", False, "runs"), ("not rolled back", False, "unsure")
ERR_X = '<x:error xmlns:x="http://xml.example/1"><x:message>odd</x:message></x:error>'
for n, body, why in (("both", BAD + "<ok/>", f"it says both yes and no ({SAID})"),
                     ("neither", "<x/>", "it holds neither an ok nor an error"),
                     ("other form", ENGINE.format(ERR_X), "it holds an error in a form that is not known (odd)"),
                     ("rollback words", err("commit confirmed will be Automatically\nROLLED\n back in 10 minutes"),
                      "it refuses the commit and speaks of a rollback (operation-failed (protocol), commit confirmed will be "
                      "Automatically ROLLED back in 10 minutes)")):
    ENDS[f"K4 {n}"] = ({"on": {"confirmed": [body]}}, UNSURE, MADE, cm16("the answer was not clear", CANNOT + why), CUT)
ENDS |= {
    "K4 cut": ({"on": {"confirmed": ["cut"]}}, UNSURE, MADE, cm16("the session failed", LOST + "the commit"), CUT),
    "K4 stop": ({"stop": ("commit confirmed", 1, True)}, UNSURE, MADE, cm16("the program was stopped", "KeyboardInterrupt"),
                CUT),
    "K5": ({"move": 31}, RUNS, [*MADE, *GONE], f"The change on R1 was not confirmed: {LATE}{CLOSED}", ""),
    "K5 revoked": ({"move": 90, "fire": True}, RUNS, [*MADE, *GONE],
                   f"The change on R1 was not confirmed: {LATE}{HAD}{EMPTY}{CLOSED}", ""),
    "K5 closed": ({"move": 31, "hang": True}, RUNS, MADE, f"The change on R1 was not confirmed: {LATE}", ""),
    "K5 stop in R8": ({"move": 31, "stop": ("discard-changes",)}, RUNS, MADE,
                      f"The change on R1 was not confirmed: {LATE}{CLOSED}{CM33}", cm31(KIS)),
    "K6": ({"on": {"commit": [BAD]}}, RUNS, [*MADE, "commit", *GONE],
           f"The change on R1 could not be confirmed: the device refused the confirming commit ({SAID}). {TIMER}{CLOSED}", ""),
    "K6 R9 refused": ({"on": {"commit": [BAD], "unlock": [BAD]}}, RUNS, [*MADE, "commit", *LEAVE],
                      f"The change on R1 could not be confirmed: the device refused the confirming commit ({SAID}). {TIMER}"
                      f"{CLOSED}", cm31(SAID)),
    "K6 R8 lost": ({"on": {"commit": [BAD], "discard": ["cut"]}}, RUNS, [*MADE, "commit", "discard"],
                   f"The change on R1 could not be confirmed: the device refused the confirming commit ({SAID}). {TIMER}", CUT),
    "K6 R9 lost": ({"on": {"commit": [BAD], "unlock": ["cut"]}}, RUNS, [*MADE, "commit", *LEAVE],
                   f"The change on R1 could not be confirmed: the device refused the confirming commit ({SAID}). {TIMER}",
                   cm31(LOST + "the release")),
    "K6 R8 neither": ({"on": {"commit": [BAD], "discard": ["<x/>"]}}, RUNS, [*MADE, "commit", "discard"],
                   f"The change on R1 could not be confirmed: the device refused the confirming commit ({SAID}). {TIMER}"
                   f"{CLOSED}", CUT),
    "K6n": ({"hang": True}, RUNS, MADE, "The change on R1 was not confirmed: the session was closed before the confirming "
            f"commit was sent. {TIMER}", ""),
    "K7 cut": ({"on": {"commit": ["cut"]}}, UNSURE, [*MADE, "commit"], "The change on R1 may be confirmed: the session "
               f"failed while the confirming commit was sent ({LOST}the confirming commit). The device may have made the "
               f"commit. {OR}", CUT),
    "K7 both": ({"on": {"commit": [BAD + "<ok/>"]}}, UNSURE, [*MADE, "commit"], "The change on R1 may be confirmed: the "
                "answer was not clear while the confirming commit was sent (the answer to the confirming commit cannot be "
                f"used: it says both yes and no ({SAID})). The device may have made the commit. {OR}", CUT),
    "K7s": ({"stop": ("commit", 1, True)}, UNSURE, [*MADE, "commit"], "The change on R1 was sent, but the program was "
            f"stopped at the confirming commit (KeyboardInterrupt). The device may have made the commit. {OR}", CUT),
    "K7t": ({"on": {"commit": ["slow"]}}, UNSURE, [*MADE, "commit", "unlock"],
            "The change on R1 may be confirmed: the device took the confirming commit, but by the clock of this computer its "
            "own timer of 1 minute(s) may have ended first. If it did, the device went back, and the commit may have done "
            "nothing or made the change again. Check the device.", ""),
    "K8": ({"tests": [false]}, ("rolled back", True, "confirmed"), [*MADE, *BACK, "commit", "unlock"],
           f"{FAIL}The rollback lines were sent.", ""),
    "K8 R9 lost": ({"tests": [false], "on": {"unlock": ["cut"]}}, ("rolled back", True, "confirmed"),
                   [*MADE, *BACK, "commit", "unlock"], f"{FAIL}The rollback lines were sent.", cm31(LOST + "the release")),
    "K8t": ({"tests": [false], "move": 31}, BACKS, [*MADE, *GONE], f"{FAIL}NO ROLLBACK LINE WAS SENT: {LATE}{CLOSED}", ""),
    "K8t revoked": ({"tests": [false], "move": 90, "fire": True}, BACKS, [*MADE, *GONE],
                    f"{FAIL}NO ROLLBACK LINE WAS SENT: {LATE}{HAD}{EMPTY}{CLOSED}", ""),
    "K8t closed": ({"tests": [false], "move": 31, "hang": True}, BACKS, MADE, f"{FAIL}NO ROLLBACK LINE WAS SENT: {LATE}", ""),
    "K8c": ({"tests": [false], "on": {"load": [None, "slow"]}}, BACKS, [*MADE, *BACK, *GONE],
            f"{FAIL}THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED: {LATE}{CLOSED}", ""),
    "K9": ({"tests": [false], "on": {"load": [None, BAD]}}, BACKS, [*MADE, f"load {B}", *GONE],
           f"{FAIL}THE ROLLBACK WAS NOT COMMITTED: the device refused the rollback line `{B}` ({SAID}). {TIMER}{CLOSED}", ""),
    "K9 compare": ({"tests": [false], "on": {"compare": [None, BAD]}}, BACKS, [*MADE, *BACK, *GONE],
                   f"{FAIL}THE ROLLBACK WAS NOT COMMITTED: the device refused the read of what the rollback changes ({SAID}). "
                   f"{TIMER}{CLOSED}", ""),
    "K9c": ({"tests": [false], "on": {"commit": [BAD]}}, BACKS, [*MADE, *BACK, "commit", *GONE],
            f"{FAIL}THE ROLLBACK WAS NOT COMMITTED: the device refused its commit ({SAID}). {TIMER}{CLOSED}", ""),
    "K9c revoked": ({"tests": [false], "on": {"commit": [BAD], "discard": [REVOKED]}}, BACKS,
                    [*MADE, *BACK, "commit", *GONE], f"{FAIL}THE ROLLBACK WAS NOT COMMITTED: the device refused its commit "
                    f"({SAID}). {TIMER}{HAD}{CHECK}{CLOSED}", ""),
    "K10": ({"tests": [false], "hang": True}, BACKS, MADE, f"{FAIL}THE ROLLBACK COULD NOT BE SENT (the device closed the "
            f"session before the line `{B}` was sent). {TIMER}", ""),
    "K10p": ({"tests": [false], "on": {"load": [None, "cut"]}}, BACKS, [*MADE, f"load {B}"],
             f"{FAIL}THE ROLLBACK WAS NOT COMMITTED ({LOST}the line `{B}`). {TIMER}", CUT),
    "K10p compare": ({"tests": [false], "on": {"compare": [None, "<ok/>"]}}, BACKS, [*MADE, *BACK],
                     f"{FAIL}THE ROLLBACK WAS NOT COMMITTED (the answer to the read of what will change cannot be used: it "
                     f"holds no configuration-output). {TIMER}", CUT),
    "K11": ({"tests": [false], "on": {"commit": ["cut"]}}, DOUBT, [*MADE, *BACK, "commit"],
            f"{FAIL}THE ROLLBACK MAY NOT HAVE GONE IN: the session failed while its commit was sent ({LOST}the commit). The "
            f"device may have made that commit. {OR[:-1]} now.", CUT),
    "K12": ({"tests": [false], "stop": ("load rollback",)}, BACKS, MADE,
            f"{FAIL}THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit, and nothing of it was applied. {TIMER}",
            CUT),
    "K12c": ({"tests": [false], "stop": ("commit", 1, True)}, DOUBT, [*MADE, *BACK, "commit"],
             f"{FAIL}THE ROLLBACK MAY NOT HAVE GONE IN: {KIS} while its commit was sent. The device may have made that commit. "
             f"{OR[:-1]} now.", CUT),
    "K13": ({"same": True}, ("done", False, "none"), [*APPLY[:4], *LEAVE], "The change on R1: the device showed no "
            "difference between the lines and its active configuration, so no commit was made.", ""),
    "K13 R8 lost": ({"same": True, "on": {"discard": ["cut"]}}, ("done", False, "none"), [*APPLY[:4], "discard"],
                    "The change on R1: the device showed no difference between the lines and its active configuration, so no "
                    "commit was made.", CUT),
    "K13 revoked": ({"same": True, "on": {"discard": [REVOKED]}}, ("not made", False, "none"), [*APPLY[:4], *LEAVE],
                    f"{NOT}the device took the configuration lock away before the change ended. Nothing was applied.{HAD}"
                    f"{CHECK}", ""),
    "K14": ({"same": True, "tests": [false]}, ("not made", False, "none"), [*APPLY[:4], *LEAVE],
            f"{FAIL}The device showed no difference between its lines and the active configuration. No commit was made and no "
            "rollback line was sent.", ""),
    "K15": ({"tests": [false], "rollback": ["delete interfaces ge-0/0/6 description spare"]}, BACKS,
            [*MADE, "load delete interfaces ge-0/0/6 description spare", "compare", *GONE],
            f"{FAIL}THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED: the device showed no difference between them and its "
            f"active configuration, so their `commit` could have kept the change. {TIMER}{CLOSED}", ""),
}
WAITS = {"K4", "K5", "K6", "K6n", "K7", "K7s", "K8t", "K8c", "K9", "K9c", "K10", "K10p", "K11", "K12", "K12c", "K15"}
SEVEN = {"K5", "K6", "K8t", "K8c", "K9", "K9c", "K15"}


@pytest.mark.parametrize("name", ENDS)
def test_every_ending(name: str, box: Any, clocks: Clocks, capsys: pytest.CaptureFixture[str]) -> None:
    """CX111, and with it CX43 to CX53, CX58 to CX72, CX120, CX141, CX158: the result, the requests, the sentence once,
    CM31, the memory, the door (in go), and what becomes of the session."""
    how, (state, back, timer), ops, text, left = ENDS[name]
    b, k = box(), name.split()[0]
    on = {op: list(acts) for op, acts in how.get("on", {}).items()}
    for acts in on.values():
        for i, act in enumerate(acts):
            if act == "slow":
                acts[i] = lambda _: clocks.move(61)
    if how.get("same"):
        b.running.append(A)
        b.draft.append(A)
    b.on = on
    nc = opened(b)
    if "stop" in how:
        stop_at(nc, *how["stop"])

    def passes() -> bool:
        clocks.move(how.get("move", 0))
        if how.get("fire"):
            b.fire()
        if how.get("hang"):
            b.cut()
            end = time.monotonic() + 5
            while nc._link is not None and not nc._link.idle_closed() and time.monotonic() < end:
                time.sleep(0.01)
        return True

    e, c = go(nc, [passes, *how.get("tests", [])], rollback=how.get("rollback"))
    said = capsys.readouterr().err
    assert (c.state, c.rolled_back, c.timer) == (state, back, timer), c.why
    assert until(c.why) == text and b.ops == ops
    assert c.stopped == ("KeyboardInterrupt" if "stop" in how else "")
    if "stop" in how:
        assert type(e) is KI and until(said).count(text) == (name != "K1s")
    else:
        assert (e is None) == (state == "done") and (e is None or type(e) is ChangeError)
        assert until(said).count(text) == (k == "K13" and state == "done" or not text and len(said) + 1)
    assert said.count("did not release") == bool(left) and (not left or said.endswith(left)), said
    assert bool(_waits(IP(b.s.host))) == (k in WAITS)
    assert bool(c.applied) == (k not in {"K2", "K2f", "K2d", "K3", "K3d", "K4", "K13", "K14"})
    assert ("UNTIL" in until(c.why)) == (timer in ("runs", "unsure") and k != "K7t")
    assert not re.search(r"within \d|at once", c.why) and "<" not in c.why
    assert ("was emptied" in c.why) == (k == "K2")
    dropped = bool(left) or k in SEVEN or k in {"K2d", "K3d", "K6n", "K10"}
    assert nc._over is dropped
    if not dropped:
        assert nc.get_config().text
    else:
        with pytest.raises(RuntimeError, match="is closed"):
            nc.get_config()
    if k in SEVEN or k in {"K10", "K10p", "K6n"} and b.timer:
        assert b.timer is not None or b.revoked  # nothing confirmed it
        if b.timer is not None:
            b.fire()
        assert A not in b.running


# --- the header, the lines, what is refused before the lock ------------------------------------------

LOAD = '<load-configuration action="set" format="text"><configuration-set>{}</configuration-set></load-configuration>'
DRAFT = "<nc:target><nc:candidate/></nc:target>"


@both
@framings
def test_the_good_change_in_bytes(host: str, caps: list[str], box: Any, tmp_path: Path,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    """CX17, CX18, CX20 to CX25, CX30."""
    odd = 'set system x "<&>\'" ]]>]]> </configuration-set> 192.0.2.7 2001:db8::7 é \U0001f600 |'.replace(" |", ' "|"')
    b = box(host, caps=[*caps, *NEED])
    nc, seen = opened(b), []
    e, c = go(nc, [lambda: seen.append(nc._door is change._WRITES) or nc.get_config().text], apply=[A, odd],
              revert=Duration(5, "min"))
    assert (e, c.state, c.timer, c.rolled_back, seen) == (None, "done", "confirmed", False, [True]), e
    inner = [re.fullmatch(r"<nc:rpc xmlns:nc=\"[^\"]*\" message-id=\"\d+\">(.*)</nc:rpc>", re.sub(r"^<\?xml.*?\?>", "", x),
                          re.S) for x in b.texts]
    esc = odd.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    assert [m and m[1] for m in inner if m and "get-config>" not in m[0]] == [
        f"<nc:lock>{DRAFT}</nc:lock>", LOAD.format(A), LOAD.format(esc),
        '<get-configuration compare="rollback" rollback="0" format="text"/>',
        "<nc:validate><nc:source><nc:candidate/></nc:source></nc:validate>",
        "<nc:commit><nc:confirmed/><nc:confirm-timeout>300</nc:confirm-timeout></nc:commit>", "<nc:commit/>",
        f"<nc:unlock>{DRAFT}</nc:unlock>"]
    assert b.ops == ["get-config", "lock", f"load {A}", f"load {odd}", "compare", "validate", "confirmed 300",
                     "get-config", "commit", "unlock"]
    assert odd in b.running and b.draft == b.running and not b.locked and b.timer is None
    file = list((tmp_path / "backups").iterdir())
    assert [f.name for f in file] == [Path(str(c.backup)).name] and re.fullmatch(r"R1_\d{8}T\d{6}Z\.xml", file[0].name)
    kept = file[0].read_bytes().decode()
    assert "<l>set system host-name R1</l>" in kept and "message-id" not in kept and A not in kept
    err_text = capsys.readouterr().err
    assert "Junos R1 will change:\n[edit]\n+  interfaces ge-0/0/5 description spare;\n+" in err_text
    want = ["netconf get-config running", "[enter] netconf lock candidate", f"[apply] {A}", f"[apply] {odd}",
            "[compare] netconf compare candidate", "[check] netconf validate candidate",
            "[commit] netconf commit confirmed 300 s", "netconf get-config running", "[confirm] netconf commit",
            "[leave] netconf unlock candidate"]
    assert [r[0] for r in part4.rows()] == ["netconf", *want] and all(r[1] for r in part4.rows())
    assert [x.text for x in c.lines] == ["T" if i == 7 else re.sub(r"^\[\w+\] ", "", w) for i, w in enumerate(want)]
    assert c.applied == [A, odd] and "<" not in "".join(x.answer for x in c.lines)
    assert go(nc, apply=["set system y 1"])[1].state == "done" and nc.get().text  # the session is left as it was


@pytest.mark.parametrize("revert, sent", [(Duration(90, "s"), 120), (None, 600), (Duration(5, "min"), 300)])
def test_the_timer_in_seconds(revert: Duration | None, sent: int, box: Any) -> None:
    b = box()
    assert go(opened(b), revert=revert)[1].state == "done" and f"confirmed {sent}" in b.ops


@pytest.mark.parametrize("n", range(4))
def test_a_capability_that_is_not_there(n: int, box: Any) -> None:
    b = box(caps=[B10, B11, *NEED[:n], *NEED[n + 1:]])
    e, c = go(opened(b))
    what = ["candidate", "confirmed-commit", "validate", f"the requests of Junos ({NEED[3]})"][n]
    assert str(e) == f"{NOT}over NETCONF the device does not offer {what}, which a change needs. Nothing was sent."
    assert (c.state, c.timer, b.ops) == ("not made", "none", [])
    old = [x.replace("params:netconf", "params:xml:ns:netconf") + "?a=b" for x in NEED[:3]]
    for caps in ([x.replace(":1.0", ":1.1") for x in NEED[:3]], old):
        assert go(opened(box(caps=[B10, *caps, NEED[3]])))[1].state == "done"


def test_what_is_refused_before_the_lock(box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX2, CX13 to CX15, CX2 in a dry run too."""
    b = box()
    for dry in ("", "1"):
        monkeypatch.setenv("BOGO_DRY", dry)
        with netconf(Device(name="R1", ip=IP(b.s.host), platform="iosxe"), port=b.s.port) as other:
            e, c = go(other)
            assert type(e) is ValueError and (c.device, c.name) == (other.device, "R1") and str(e) == (
                "A change over NETCONF works on platform 'junos' only in this version. R1 has platform 'iosxe'. Write change "
                "on the device itself: it goes over SSH.")
        nc = opened(b)
        e, _ = go(nc, revert=Duration(59, "s"))
        assert type(e) is ValueError and str(e) == "revert_after needs at least 1 minute: the device counts in whole minutes."
        for kw in ({"apply": []}, {"rollback": []}):
            assert str(go(nc, **kw)[0]) == "The change on R1 has no apply lines or no rollback lines. Nothing was sent."
    monkeypatch.setenv("BOGO_DRY", "")
    nc.close()
    e, c = go(nc)
    assert type(e) is RuntimeError and str(e) == ("The NETCONF session to R1 is closed. Open a new one with netconf(d).")
    assert c.state == "not made" and c.why == str(e) and set(b.ops) == {"close"}


SIX = "set, delete, activate, deactivate, copy, rename"
ENDING = f"A line starts with {SIX}{{}}, is written with its full path, and holds no |. Nothing was sent."
ZERO = "`rollback 0` is the configuration with the change in it. Write `rollback 1`. Nothing was sent."
SIGNS = "A line holds no control character and no sign that XML cannot carry. Nothing was sent."
FORBID = [(x, "apply", ENDING.format("")) for x in ("edit system", "up", "top", "run show version", "commit", "load x",
                                                  "rollback 1", "Set system x", " ", "", "set system x | save y",
                                                  'set system x "open')]
FORBID += [(x, "rollback", ENDING.format(", or is `rollback N`")) for x in (
    "rollback 01", "rollback 50", "rollback 007", "rollback ١", "rollback", "rollback 1 2")]
FORBID += [(x, "rollback", ZERO) for x in ("rollback 0", "rollback 00")]
FORBID += [(x, "apply", "A `delete` line names what it deletes. Nothing was sent.") for x in ("delete", "delete  ")]
FORBID += [(x, "apply", SIGNS) for x in ("set a\tb", "set a\0", "set a\x85", "set a\ufffe", "set a\ud800")]


@pytest.mark.parametrize("mode", ["live", "dry"])
def test_the_lines(mode: str, box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX8 to CX11, CX104, CX130."""
    b = box()
    nc = opened(b)
    monkeypatch.setenv("BOGO_DRY", "1" if mode == "dry" else "")
    for text, title, why in FORBID:
        e, c = go(nc, **{title: [A, text]})
        shown = repr(text) if why == SIGNS else text
        assert str(e) == f"The change on R1 has a {title} line Junos must not be sent: `{shown}`. {why}", text
        str(e).encode()
        assert (c.state, c.timer) == ("not made", "none")
    for word in ("insert", "annotate"):
        for title in ("apply", "rollback"):
            assert str(go(nc, **{title: [f"{word} x"]})[0]) == (
                f"The change on R1 has a {title} line that is not taken over NETCONF: `{word} x`. `insert` and `annotate` work "
                "in a change over SSH only. Nothing was sent.")
    assert b.ops == []
    monkeypatch.setenv("BOGO_DRY", "")
    b.on["load"] = [None, *["<ok/>"] * 7]
    good = ["set a", "delete a", "activate a", "deactivate a", "rename a to b", "copy a to b"]
    assert go(nc, [false], apply=good, rollback=["rollback 49", *good[:1]])[0]
    assert [x for x in b.ops if x.startswith("load")] == [f"load {x}" for x in [*good, "rollback 49", "set a"]]


def test_a_change_in_a_change(box: Any) -> None:
    """CX16: the inner one sends nothing, and the outer one still goes back."""
    b = box()
    nc = opened(b)
    inner: list[Any] = []

    def test() -> bool:
        inner.append(go(nc))
        raise inner[0][0]

    e, c = go(nc, [test])
    assert str(inner[0][0]) == "A change already runs on this NETCONF session to R1. Nothing more was sent."
    assert inner[0][1].state == "not made" and c.state == "rolled back" and b.ops == [*MADE, *BACK, "commit", "unlock"]


# --- the answers -------------------------------------------------------------------------------------

@pytest.mark.parametrize("op, inner, good, bad", [
    ("load", "<ok/>", True, ""), ("load", "<a><ok/></a>", True, ""), ("load", f"<a>{BAD}</a>", False, ""),
    ("load", "<load-error-count>\n1\n</load-error-count>", False, ""), ("load", "<load-error-count>0</load-error-count><ok/>",
                                                                       True, ""),
    ("load", "<load-error-count> many </load-error-count><ok/>", False, ""), ("load", "<load-error-count>\n0\n</load-error-count>"
                                                                              "<ok/>", True, ""),
    ("load", "<rpc-error><error-message>x</error-message></rpc-error><ok/>", False, ""),
    ("lock", "<rpc-error><ok/></rpc-error>", False, ""), ("lock", WARN + "<ok/>", True, ""),
    ("commit", "<commit-results/><ok/>", True, ""), ("commit", f"<routing-engine>{ERR_X}</routing-engine><ok/>", False, "both"),
    ("commit", "<commit-results><a><some-error/></a></commit-results>", False, "form"),
    ("commit", f"<load-error-count>2</load-error-count>{BAD}", False, "form"), ("commit", BAD, False, ""),
    ("commit", "<warning><message>w</message></warning><ok/>", True, ""), ("commit", "", False, "neither"),
    ("commit", err("will be rolled back"), False, ""), ("commit confirmed", err("rollback pending"), False, "speaks"),
    ("commit confirmed", err("commit confirmed, rollback in 5mins"), False, "speaks"),
    ("commit confirmed", f"<warning>was rolled\nBACK</warning>{BAD}", False, "speaks"),
    ("commit confirmed", f"{BAD}<a><b>rolled</b>\n<c>back</c></a>", False, "speaks"), ("commit confirmed", BAD, False, ""),
    ("compare", "<configuration-output/>", True, ""), ("compare", "<ok/>", False, "output"),
    ("compare", f"<configuration-output>+</configuration-output>{BAD}", False, ""), ("discard-changes", BAD, False, "")])
def test_when_a_write_is_good(op: str, inner: str, good: bool, bad: str) -> None:
    """Section 9; CX31 to CX34, CX38 to CX40, CX134, CX157, CX167, CX176, CX177."""
    got = change._judge(op, ET.fromstring(answer(inner)), [])
    assert (got.good, bool(got.bad)) == (good, bool(bad)) and bad.replace("both", "yes and no") in got.bad, got
    if "count" in inner and not good and BAD not in inner:
        assert got.words == f"the device counted {re.findall('>(.*?)<', inner, re.S)[0].strip()} error(s)"


def test_warnings_are_taken_shown_and_recorded(box: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """CX29, CX132, CX166."""
    b = box()
    for op in ("validate", "confirmed", "commit"):
        b.on[op] = [lambda x, op=op: WARN + x.do(op, "") if op != "confirmed" else WARN + x.do(op, "60")]
    e, c = go(opened(b), apply=["delete system none", A])
    said = capsys.readouterr().err
    assert e is None and said.count("warning: R1 answered to '") == 4 and "()" not in said
    for line in ("delete system none", "netconf validate candidate", "netconf commit confirmed 60 s", "netconf commit"):
        assert f"warning: R1 answered to '{line}': statement not found\n" in said
        [x] = [x for x in c.lines if x.text == line]
        assert (x.state, x.kind, x.answer) == ("taken", "warning", "statement not found")


@pytest.mark.parametrize("op", ["lock", "load", "compare", "validate", "confirmed", "commit"])
def test_an_answer_that_never_comes_or_is_another(op: str, box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX41, CX42, CX52, CX80: nothing arrives after it, and the limit of a commit is the larger one."""
    monkeypatch.setattr(change, "_COMMIT_WAIT", 0.6)
    monkeypatch.setattr(change, "_RELEASE_WAIT", 0.3)
    b = box()
    b.on[op] = ["mute"]
    t0 = time.monotonic()
    e, c = go(opened(b, timeout=Duration(0.3, "s")))
    took = time.monotonic() - t0
    long = op in ("confirmed", "commit")
    assert "did not finish its answer to " in c.why and f" in {600 if long else 300}ms" in c.why, c.why
    assert took >= (0.6 if long else 0.3) and b.ops[-1].split()[0] == op
    _forget_all()
    b = box()
    b.on[op] = [b.s.frame(answer("<ok/>", "other-id"))]
    e, c = go(opened(b))
    assert " cannot be used: " in c.why and b.ops[-1].split()[0] == op
    _forget_all()
    b = box()
    b.on[op] = [f"<x>{'y' * 5000}</x>"]
    nc = opened(b)
    monkeypatch.setattr(ncm, "_MAX_REPLY", 4096)
    assert "larger than " in go(nc)[1].why and b.ops[-1].split()[0] == op


@pytest.mark.parametrize("seconds, limit", [(9, 2), (0.3, 0.3)])
def test_the_release_has_its_own_limit(seconds: float, limit: float, box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX125, and a slow commit that is taken with a long timeout (CX80)."""
    monkeypatch.setattr(change, "_RELEASE_WAIT", 2.0)
    for op in ("discard", "unlock"):
        b = box()
        b.on = {"load": [BAD], op: ["mute"]}
        t0 = time.monotonic()
        go(opened(b, timeout=Duration(seconds, "s")))
        assert limit <= time.monotonic() - t0 < limit + 1.5
    monkeypatch.setattr(change, "_COMMIT_WAIT", 0.01)
    b = box()
    b.on["confirmed"] = [lambda x: time.sleep(0.15) or x.do("confirmed", "60")]
    assert go(opened(b, timeout=Duration(9, "s")))[1].state == "done"


# --- the backup (step 3) -----------------------------------------------------------------------------

@pytest.mark.parametrize("act, text, kind", [
    (BAD, f"The change on R1 failed: the device refused the backup read `get-config of the whole configuration` ({SAID}). "
     "Nothing was changed: no line of the change was sent, and no backup was written.", "refused"),
    ("cut", f"{NOT}{LOST}the backup read. No line was sent, and no backup was written.", "failed"),
    ("<x/>", None, "failed"),
    ("big", "The change on R1 failed: its configuration is larger than 4096 bytes, so no backup can be kept, and no line "
     "was sent.", "failed")])
def test_a_backup_that_cannot_be_read(act: str, text: str | None, kind: str, box: Any, tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    b = box()
    b.on["get-config"] = [f"<data>{'x' * 5000}</data>" if act == "big" else act]
    nc = opened(b)
    if act == "big":
        monkeypatch.setattr(ncm, "_MAX_REPLY", 4096)
        monkeypatch.setattr(ncm, "_most", lambda: "4096 bytes")
    e, c = go(nc)
    assert type(e) is ChangeError and (c.state, c.timer, b.ops) == ("not made", "none", ["get-config"])
    assert str(e) == text or text is None and "the answer to the backup read cannot be used: " in str(e)
    assert [(x.section, x.state) for x in c.lines][:1] == [("read", kind)] and not (tmp_path / "backups").exists()
    assert len(part4.rows()) == 2  # the opening and the read, once


def test_a_stop_before_the_lock_and_a_backup_that_is_not_written(box: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    """CX56, CX119."""
    b = box()
    nc = opened(b)
    stop_at(nc, "get-config")
    e, c = go(nc)
    assert type(e) is KI and c.why == f"{NOT}{KIS} during the backup read. Nothing was sent." and c.stopped
    assert capsys.readouterr().err.count(c.why) == 1 and nc._over
    b = box()
    with monkeypatch.context() as m:
        m.setattr(change._NetconfChange, "_save", once(change._NetconfChange._save))
        e, c = go(opened(b))
    assert type(e) is KI and c.why == f"{NOT}{KIS} before the lock. No line was sent." and b.ops == ["get-config"]
    (tmp_path / "backups").write_text("a file", encoding="utf-8")
    b = box()
    e, c = go(opened(b))
    assert isinstance(e, OSError) and b.ops == ["get-config"] and (c.state, c.timer) == ("not made", "none")


# --- the timer ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("s, w, state", [(31, 0, "not confirmed"), (0, 31, "not confirmed"), (30, 30, "done"),
                                         (29, 29, "done")])
def test_the_guard_by_each_clock(s: float, w: float, state: str, box: Any, clocks: Clocks) -> None:
    """CX74, CX75."""
    b = box()
    assert go(opened(b), [lambda: clocks.move(s, w) or True])[1].state == state
    assert ("commit" in b.ops) == (state == "done")


def test_the_time_counts_from_the_sending(box: Any, clocks: Clocks) -> None:
    """CX76, CX138, CX139, CX79."""
    slow = lambda n: lambda x: clocks.move(n) or x.do("confirmed", "60")  # noqa: E731
    for tests, state in ((None, "not confirmed"), ([false], "not rolled back")):
        _forget_all()
        b = box()
        b.on["confirmed"] = [slow(40)]
        c = go(opened(b), tests)[1]
        assert (c.state, c.applied) == (state, [A]) and b.ops == [*MADE, *GONE]
    assert [(x.state, x.why) for x in c.lines if x.section == "rollback"] == [
        ("not sent", "not sent: the device's own timer of 1 minute(s) ran out")]
    for n, state in ((60, "done"), (61, "in doubt")):
        for wall in (0, n):
            _forget_all()
            b = box()
            b.on["commit"] = [lambda x, n=n, wall=wall: clocks.move(n - wall, wall) or x.do("commit", "")]
            assert go(opened(b))[1].state == state
    _forget_all()
    b = box()
    b.on["commit"] = [lambda x: clocks.move(61) or BAD]
    assert go(opened(b))[1].state == "not confirmed"
    _forget_all()
    b = box()
    b.on["commit"] = [lambda x: clocks.move(61) or x.do("commit", "")]
    assert go(opened(b), [false])[1].state == "rolled back"
    _forget_all()
    b = box()
    b.on["compare"] = [None, lambda x: clocks.move(61) or "<configuration-output>\n[edit]\n</configuration-output>"]
    c = go(opened(b), [false])[1]
    assert "showed no difference between them" in c.why and "commit" not in b.ops
    _forget_all()
    b = box()
    b.on["compare"] = [None, lambda x: clocks.move(61) or x.do("compare", "")]
    c = go(opened(b), [false])[1]
    assert "LOADED AND NOT COMMITTED: by the clock" in c.why and "commit" not in b.ops


# --- a stop between two requests, and at the notes -----------------------------------------------------

def once(real: Callable[..., Any], after: bool = False, n: int = 1, kind: type[BaseException] = KI) -> Callable[..., Any]:
    left = [n]

    def call(*a: Any, **k: Any) -> Any:
        left[0] -= 1
        if left[0] == 0:
            if after:
                real(*a, **k)
            raise kind
        return real(*a, **k)
    return call


def test_a_stop_between_two_requests(box: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """CX91, CX161: at the row of the lock, of a line; at what will change."""
    for n in (1, 2, 3):  # the rows: lock, line, compare
        b = box()
        nc = opened(b)
        with monkeypatch.context() as m:
            m.setattr(change._Change, "_note", once(change._Change._note, n=n))
            e, c = go(nc)
        assert type(e) is KI and c.why == f"{NOT}{KIS}. Nothing was applied: the draft was emptied." and b.ops[-2:] == LEAVE
        assert capsys.readouterr().err.count(c.why) == 1 and not nc._over

    class Full:
        def __init__(self, word: str) -> None:
            self.word, self.real = word, sys.stderr

        def write(self, text: str) -> int:
            if self.word in text:
                raise OSError("full")
            return len(text)

        def flush(self) -> None:
            pass

    for word, op, state, end in (("will change", "", "not made", LEAVE), ("commit confirmed", "confirmed", "rolled back",
                                                                          [*BACK, "commit", "unlock"]),
                                 ("netconf commit'", "commit", "done", ["commit", "unlock"])):
        b = box()
        if op:
            b.on[op] = [lambda x, op=op: WARN + x.do(op, "60")]
        with monkeypatch.context() as m:
            m.setattr(sys, "stderr", Full(word))
            e, c = go(opened(b))
        assert c.state == state and b.ops[-len(end):] == end and isinstance(e, (OSError, ChangeError)), (word, e, c.why)


def test_a_change_that_changes_nothing(box: Any) -> None:
    """CX109, CX116, CX135."""
    def stop() -> bool:
        raise KI

    def wrong() -> bool:
        raise ValueError("x")

    for how, kind, ops, why in ((stop, KI, LEAVE, f"{NOT}{KIS}. Nothing was applied: the draft was emptied."),
                                (wrong, ChangeError, LEAVE, "The device showed no difference"),
                                (None, ChangeError, [], f"{NOT}")):
        b = box()
        b.on["compare"] = ["<configuration-output> \n </configuration-output>"]
        nc = opened(b)
        e, c = go(nc, [how or (lambda: nc.close() or False)])
        assert type(e) is kind and why in c.why and c.state == "not made" and c.applied == [], c.why
        assert [x for x in b.ops[4:] if x != "close"] == ops and (how is not None or c.why.endswith(FREES))
    for shown in ("\n[edit]\n", "[edit]\n?  x;\n"):
        b = box()
        b.on["compare"] = [f"<configuration-output>{shown}</configuration-output>"]
        assert go(opened(b))[1].state == "done" and b.ops == [*MADE, "commit", "unlock"]


def test_a_stop_in_the_memory_and_at_the_marks(box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX124, CX178, CX179, CX180, CX190."""
    def run(name: str, tests: Any = None, on: Any = None, **kw: Any) -> tuple[Change, bool, bool]:
        _forget_all()
        b = box()
        b.on = on or {}
        nc = opened(b)
        with monkeypatch.context() as m:
            m.setattr(change, name, once(getattr(change, name), **kw))
            e, c = go(nc, tests)
        assert type(e) is KI
        return c, nc._over, bool(_waits(IP(b.s.host)))

    for after in (False, True):
        assert [run("_forget", after=after)[i] for i in (1, 2)] == [True, not after]
        c = run("_forget", after=after)[0]
        assert (c.state, c.timer) == ("in doubt", "unsure") and "was sent, but the program was stopped" in c.why
        c, gone, waits = run("_forget", [false], after=after)
        assert (c.state, c.timer, gone, waits) == ("not rolled back", "unsure", True, not after)
        assert "MAY NOT HAVE GONE IN" in c.why
        c, gone, waits = run("_forget", on={"confirmed": [BAD]}, after=after)
        assert (c.state, c.timer, gone, waits) == ("not made", "none", False, not after)
        c, gone, waits = run("_remember", after=after)  # just after the mark of the sending
        assert (c.state, c.timer, gone, waits) == ("in doubt", "unsure", True, True)
    for n, tests, state in ((1, None, "not made"), (5, None, "in doubt"), (6, None, "in doubt"),
                            (8, [false], "not rolled back")):  # the answer is there, and not judged yet
        _forget_all()
        b = box()
        nc = opened(b)
        with monkeypatch.context() as m:
            m.setattr(change, "_judge", once(change._judge, n=n))
            e, c = go(nc, tests)
        assert type(e) is KI and c.state == state and nc._over and b.ops[-1] != "unlock", c.why
        assert c.timer == ("none" if n == 1 else "unsure") and bool(_waits(IP(b.s.host))) == (n > 1)
    _forget_all()
    b = box()
    nc = opened(b)
    real = nc._asked

    def asked(name: str, *a: Any, **k: Any) -> Any:
        if name == "commit confirmed":
            b.cut()
            while nc._link is not None and not nc._link.idle_closed():
                time.sleep(0.01)
        return real(name, *a, **k)

    nc._asked = asked  # type: ignore[method-assign]
    _forget_all()
    e, c = go(nc)
    assert c.why == f"{NOT}the device closed the session before the commit was sent. Nothing was applied.{FREES}"
    assert b.ops == APPLY and not _waits(IP(b.s.host))
    b = box()  # an error with no note: the request may have gone out
    nc = opened(b)
    stop_at(nc, "commit confirmed", kind=RuntimeError)
    assert go(nc)[1].state == "in doubt" and _waits(IP(b.s.host))


def test_a_stop_while_the_clock_is_read(box: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """CX147."""
    real = change._NetconfChange._ran_out
    for tests, n, state, timer in ((None, 2, "in doubt", "unsure"), ([false], 1, "not rolled back", "runs"),
                                   ([false], 2, "not rolled back", "runs"), (None, 1, "rolled back", "confirmed")):
        _forget_all()
        b = box()
        nc = opened(b)
        with monkeypatch.context() as m:
            m.setattr(change._NetconfChange, "_ran_out", once(real, n=n))
            e, c = go(nc, tests)
        assert type(e) is KI and (c.state, c.timer) == (state, timer), c.why
        assert capsys.readouterr().err.count(c.why) == 1 and nc._over is (state != "rolled back")


# --- the wall and the door ----------------------------------------------------------------------------

def test_the_wall(box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX96 to CX100, CX126, CX127, CX163, CX164, CX168."""
    b = box()
    nc = opened(b)
    assert ncm.READ == {"get", "get-config", "close-session"} and not ncm._SHUT and nc._door is ncm._SHUT
    for name in change._WRITES:
        with pytest.raises(PermissionError):
            nc._rpc(name)
    for table in (ncm._SHUT, change._WRITES):
        with pytest.raises(TypeError):
            table["get"] = str  # type: ignore[index]
    assert b.ops == []
    seen: list[Any] = []

    def look() -> bool:
        seen.append(nc._door)
        nc._rpc("get-config")
        nc._rpc("load", "set x</configuration-set><nc:commit/>", limit=5)
        nc._rpc("load", "set y", "<nc:kill-session/>", limit=5)  # type: ignore[call-overload]
        with pytest.raises(PermissionError):
            nc._rpc("kill-session")
        return True

    real = nc.get_config
    monkeypatch.setattr(nc, "get_config", lambda: seen.append(nc._door) or real())
    assert go(nc, [look])[1].state == "done"
    assert not any("nc:kill-session" in x for x in b.texts)
    assert seen == [ncm._SHUT, change._WRITES] and "load set x</configuration-set><nc:commit/>" in b.ops
    for call in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError, match="cannot be copied or pickled"):
            call(nc)
    monkeypatch.setattr(nc, "get_config", lambda: setattr(nc, "_door", change._WRITES) or real())
    ops = len(b.ops)
    c = Change()
    with pytest.raises(RuntimeError, match="A change already runs"):
        with __bogo_change__(nc, MIN, c) as x:
            for title, line in (("apply", A), ("rollback", B)):
                x.section(title)
                x.line(line)
    assert nc._door is change._WRITES and b.ops[ops:] == ["get-config"] and c.state == "not made"


def test_two_sessions_have_two_doors(box: Any) -> None:
    b = box()
    nc, other = opened(b), opened(b)

    def look() -> bool:
        with pytest.raises(PermissionError):
            other._rpc("commit")
        return other._door is ncm._SHUT

    assert go(nc, [look])[1].state == "done"


def test_a_password_is_hidden(box: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """CX110."""
    for on in ({"load": [err(f"bad {PW} here")]}, {"confirmed": [err(f"bad {PW}")]},
               {"validate": [f"<warning><message>w {PW}</message></warning><ok/>"]},
               {"commit": [f"<a-error><message>{PW}</message></a-error>"]}):
        _forget_all()
        b = box()
        b.on = on
        c = go(opened(b))[1]
        assert PW not in f"{c.why}{c.lines}{part4.rows()}{capsys.readouterr().err}"


# --- the memory ----------------------------------------------------------------------------------------

def wait_words(host: str, left: str = "3 minutes") -> str:
    return (f"{NOT}an earlier change of this program on this device ({host}) is not confirmed, and the device's own timer may "
            f"still take it back. A commit now could keep it. Try again in {left}, after UNTIL.")


@both
def test_a_failed_change_is_remembered(host: str, box: Any, clocks: Clocks, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX150, CX152, CX170, CX181, CX182, CX188."""
    b = box(host)
    c = go(opened(b), [lambda: clocks.move(1200) or False])[1]
    assert "NO ROLLBACK LINE WAS SENT" in c.why
    at = re.search(r"until (.*?)\. Check", c.why)
    want = ((clocks.w + timedelta(minutes=3)) + timedelta(hours=1)).strftime("%H:%M")
    assert at and want in at[1], (c.why, want)  # the whole time after the release, and not in the past
    ops = len(b.ops)
    e, c = go(opened(b))
    assert until(str(e)) == wait_words(host) + " Nothing was sent." and b.ops[ops:] == []
    assert (c.state, c.timer) == ("not made", "none")
    nc = opened(b)
    for kw, said in (({"apply": ["edit x"]}, "must not be sent"), ({"rollback": ["rollback 0"]}, "`rollback 1`"),
                     ({"apply": []}, "no apply lines")):
        assert said in str(go(nc, **kw)[0])
    with monkeypatch.context() as m:
        m.setattr(device, "ssh", lambda *a, **k: pytest.fail("a session was opened"))
        e, _ = go(Device(name="R1", ip=IP(host), platform="junos"))
        assert "an earlier change of this program" in str(e)
        m.setenv("BOGO_DRY", "1")
        assert go(nc)[0] is None
    clocks.move(179, 3600)
    assert "Try again in 1 second," in str(go(nc)[0])
    clocks.move(1, 0)
    assert go(nc)[1].state == "done" and go(nc)[1].state == "done"


def test_a_change_beside_one_that_runs(box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX154, CX26, CX170: in the verify part of one, another session and the way over SSH are refused; two good ones."""
    b = box()
    seen: list[str] = []
    monkeypatch.setattr(device, "ssh", lambda *a, **k: pytest.fail("a session was opened"))

    def others() -> bool:
        ops = len(b.ops)
        seen.extend(str(go(x)[0]) for x in (opened(b), Device(name="R1", ip=IP(b.s.host), platform="junos")))
        return b.ops[ops:] == []

    assert go(opened(b), [others])[1].state == "done"
    assert [until(x) for x in seen] == [wait_words(b.s.host) + " Nothing was sent."] * 2
    nc = opened(b)
    assert [go(nc, apply=[f"set system x {i}"])[1].state for i in range(2)] == ["done", "done"]


@pytest.mark.parametrize("how", ["stop", "between", "no answer"])
def test_the_close_after_a_failed_change(how: str, box: Any, clocks: Clocks, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    """CX162."""
    b = box()
    nc = opened(b)
    if how == "stop":
        stop_at(nc, "close-session")
    elif how == "between":
        monkeypatch.setattr(nc, "close", once(nc.close))
    else:
        monkeypatch.setattr(ncm, "_CLOSE_WAIT", 0.3)
        b.on["close"] = ["mute"]
    e, c = go(nc, [lambda: clocks.move(31) or True])
    assert nc._over and until(c.why) == f"The change on R1 was not confirmed: {LATE}{CLOSED}" + (
        "" if how == "no answer" else CM33)
    said = capsys.readouterr().err
    assert type(e) is (ChangeError if how == "no answer" else KI) and said.count(c.why) == (how != "no answer")
    assert "did not release" not in said and "an earlier change" in str(go(opened(b))[0])


def test_the_address_is_that_of_the_session(box: Any) -> None:
    """CX173."""
    b = box()
    d = Device(name="R1", ip=IP(b.s.host), platform="junos")
    nc = netconf(d, port=b.s.port)
    d.ip = IP("192.0.2.9")
    b.on["commit"] = [BAD]
    assert go(nc)[1].state == "not confirmed" and _waits(IP(b.s.host)) and not _waits(IP("192.0.2.9"))
    d.ip = IP(b.s.host)
    nc = netconf(d, port=b.s.port)
    d.ip = IP("192.0.2.9")
    assert "Nothing was sent." in str(go(nc)[0])


def test_the_time_starts_again_when_the_line_drops(box: Any, clocks: Clocks, monkeypatch: pytest.MonkeyPatch) -> None:
    """CX188: also behind a slow request; and no sentence names a time that is over."""
    for tests in (None, [false]):
        _forget_all()
        b = box()
        b.on["commit"] = [lambda x: clocks.move(25) or "cut"]
        c = go(opened(b), tests)[1]
        assert c.timer == "unsure" and _waits(IP(b.s.host)) == 180
    _forget_all()
    b, seen = box(), []
    b.on = {"commit": [lambda x: clocks.move(25) or BAD],
            "discard": [lambda x: seen.append(_waits(IP(b.s.host))) or clocks.move(20) or x.do("discard", "")]}
    nc = opened(b)
    stop_at(nc, "unlock")
    assert type(go(nc)[0]) is KI and seen == [180] and _waits(IP(b.s.host)) == 180
    _forget_all()
    b = box()
    b.on["commit"] = [lambda x: clocks.move(600) or x.do("commit", "")]
    with monkeypatch.context() as m:
        m.setattr(change, "_forget", once(change._forget, after=True))
        c = go(opened(b))[1]
    until_then = (clocks.w + timedelta(minutes=3, hours=1)).strftime("until %H:%M:%S")
    assert c.state == "in doubt" and until_then in c.why


def test_a_stop_just_behind_the_entry_of_a_rollback(box: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The device took the rollback's commit and the entry is out: a second stop must still say so."""
    b = box()
    monkeypatch.setattr(change, "_forget", once(change._forget, after=True))
    monkeypatch.setattr(change._NetconfChange, "_back_cut", once(change._NetconfChange._back_cut))
    e, c = go(opened(b), [false])
    assert type(e) is KI and (c.state, c.rolled_back, c.timer) == ("rolled back", True, "confirmed")
    assert "The rollback lines were sent." in c.why and not _waits(IP(b.s.host))


def late_wait(b: Box) -> Callable[[Box], str]:
    """At the lock an earlier change has just begun to wait: the second look finds it."""
    def lock(x: Box) -> str:
        w = change._Wait(1)
        change._remember(IP(b.s.host), w)
        return x.do("lock", "")
    return lock


HELD = " The configuration was locked{}. No line of the change was sent."
BOTH_WAYS = HELD.format(". The draft was emptied and the lock was given back")


@pytest.mark.parametrize("on, stop, ops, tail, left", [
    ({}, None, LEAVE, BOTH_WAYS, ""),
    ({"discard": [BAD]}, None, LEAVE, HELD.format(" and given back"), ""),
    ({"discard": [REVOKED]}, None, LEAVE, HELD.format("") + HAD + EMPTY, ""),
    ({"discard": ["cut"]}, None, ["discard"], HELD.format(""), CUT),
    ({"unlock": [BAD]}, None, LEAVE, HELD.format(""), cm31(SAID)),
    ({"unlock": ["cut"]}, None, LEAVE, HELD.format(""), cm31(LOST + "the release")),
    ({}, ("discard-changes",), [], HELD.format("") + CM33, cm31(KIS)),
    ({}, ("unlock",), ["discard"], HELD.format("") + CM33, cm31(KIS)),
    ({}, "look", [], HELD.format("") + CM33, cm31(KIS))])
def test_the_second_look(on: Any, stop: Any, ops: list[str], tail: str, left: str, box: Any, clocks: Clocks,
                         monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """K16; CX174, CX175, CX189, CX193."""
    b = box()
    b.on = {"lock": [late_wait(b)], **{k: list(v) for k, v in on.items()}}
    nc = opened(b)
    if stop == "look":
        monkeypatch.setattr(change._NetconfChange, "_wait_words", once(change._NetconfChange._wait_words))
    elif stop:
        stop_at(nc, *stop)
    e, c = go(nc)
    assert until(c.why) == wait_words(b.s.host) + tail and b.ops == ["get-config", "lock", *ops], c.why
    assert (c.state, c.timer, c.rolled_back) == ("not made", "none", False) and type(e) is (KI if stop else ChangeError)
    assert [(x.section, x.state, x.why) for x in c.lines if not x.own] == [
        ("apply", "not sent", "not sent: an earlier change may still wait on the device's own timer")]
    said = capsys.readouterr().err
    assert until(said).endswith(left) and ("did not release" in said) == bool(left) and nc._over == bool(left)
    if not left:
        clocks.move(181)
        assert go(nc)[1].state == "done"


def test_the_entry_while_the_change_runs(box: Any, clocks: Clocks) -> None:
    """CX155: it is in when the first commit is on its way, and counts from its answer during the verify part."""
    b, seen = box(), []

    def slow(x: Box) -> str:
        seen.append(_waits(IP(b.s.host)))
        clocks.move(20)
        return x.do("confirmed", "60")

    b.on["confirmed"] = [slow]
    assert go(opened(b), [lambda: seen.append(_waits(IP(b.s.host))) or True])[1].state == "done"
    assert seen == [180, 180] and not _waits(IP(b.s.host))


def test_the_look_decides_and_the_release_is_slow(box: Any, clocks: Clocks) -> None:
    """CX174 at its end, CX155, CX188: 5 s are left at the look; a slow release starts the time again."""
    b = box()
    real = late_wait(b)
    b.on = {"lock": [lambda x: (real(x), clocks.move(175))[0]], "discard": [lambda x: clocks.move(10) or x.do("discard", "")]}
    assert "Try again in 5 seconds" in go(opened(b))[1].why
    _forget_all()
    b = box()
    b.on = {"commit": [BAD], "unlock": [lambda x: clocks.move(20) or x.do("unlock", "")]}
    go(opened(b))
    assert _waits(IP(b.s.host)) == 180
    _forget_all()
    b = box()
    b.on = {"confirmed": [BAD], "unlock": [lambda x: clocks.move(20) or x.do("unlock", "")]}
    go(opened(b))
    assert not _waits(IP(b.s.host))


# --- dry run, replay, saved answers, the check, the key press ------------------------------------------

def test_a_dry_run(box: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """CX103, CX101."""
    b = box()
    nc = opened(b)
    monkeypatch.setenv("BOGO_DRY", "1")
    assert go(nc, [false], revert=Duration(5, "min"))[0] is None and b.ops == [] and not _waits(IP(b.s.host))
    out = capsys.readouterr()
    text = out.out + out.err
    assert "DRY RUN: change on R1. Nothing is sent." in text and "commit confirmed 300 s" in text and "commit\n" in text


def test_replay_and_saved_answers(box: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    """CX105 to CX108, CX143, CX153, CX172."""
    b = box()
    saved = tmp_path / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(saved))
    with opened(b) as nc:
        assert go(nc, [lambda: nc.get_config("configuration/system").text])[1].state == "done"
    files = sorted(f.name for f in saved.rglob("*") if f.is_file())
    assert len(files) == 3 and "hello.txt" in files and "get_config_all_da39a3ee.xml" in files
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(saved))
    count, kept = b.s.connections, len(list((tmp_path / "backups").iterdir()))

    def at(ip: str) -> NetconfSession:
        return netconf(Device(name="R1", ip=IP(ip), platform="junos"))

    device._RECORD.clear()
    e, c = go(at("192.0.2.1"))
    assert (e, c.state) == (None, "done")
    assert [r[0] for r in part4.rows()] == ["netconf", "netconf get-config running", "[enter] netconf lock candidate",
                                          f"[apply] {A}", "[compare] netconf compare candidate",
                                          "[check] netconf validate candidate", "[commit] netconf commit confirmed 60 s",
                                          "[confirm] netconf commit", "[leave] netconf unlock candidate"]
    e, c = go(at("192.0.2.1"), [false])
    assert c.state == "rolled back" and [x.section for x in c.lines][-4:] == ["rollback", "compare", "rollback", "leave"]
    move = Clocks(monkeypatch)
    assert "NO ROLLBACK LINE" in go(at("192.0.2.1"), [lambda: move.move(31) or False])[1].why
    assert "(::ffff:192.0.2.1)" in str(go(at("::ffff:192.0.2.1"))[0]) and go(at("2001:db8::1"))[1].state == "done"
    assert b.s.connections == count and len(list((tmp_path / "backups").iterdir())) == kept
    _forget_all()
    hello = next(saved.rglob("hello.txt"))
    text = hello.read_text(encoding="utf-8")
    hello.write_text(text.replace(NEED[2], "x"), encoding="utf-8")
    assert "does not offer validate" in str(go(at("192.0.2.1"))[0])
    hello.write_text(text, encoding="utf-8")
    next(saved.rglob("get_config_all*")).unlink()
    e, c = go(at("192.0.2.1"))
    assert not isinstance(e, ChangeError) and "get_config_all_da39a3ee.xml" in str(e) and c.state == "not made"


CHECKED = """\
r1: Device = Device(name="R1", ip=192.0.2.1, platform="junos")
back: str = "rollback 0"
with {} as nc:
    change on nc:
        apply:
            set system x
        rollback:
            {}
        verify:
            {}
"""


def test_the_check(tmp_path: Path) -> None:
    """CX1, CX3 to CX7, CX35."""
    def said(n: int, *parts: str) -> list[tuple[int, str, str]]:
        b = make_build(tmp_path / str(n), {"main.bogo": in_main(CHECKED.format(*parts))})
        return [(d.line, d.message, d.hint) for d in b.diags if d.level == "error"]

    show = 'show("show version").text == "x"'
    zero = (12, "`rollback 0` cannot undo a change over NETCONF: it is the configuration with the change in it",
            "Write `rollback 1`.")
    assert said(1, "netconf(r1)", "rollback 1", 'nc.get().text == "x"') == []
    assert said(2, "netconf(r1)", "rollback 0", show) == [zero, (
        14, "show() does not work in a change over NETCONF", 'Read with nc.get_config(path), or with ssh(d).show("...").')]
    assert said(3, "ssh(r1)", "rollback 0", show) == [] and said(4, "netconf(r1)", "{back}", "True") == []
    [(line, text, _)] = said(5, "netconf(r1)", "rollback 1", "5")
    assert (line, text) == (14, "a test of verify must be true or false, but this one is an int")
    no_back = CHECKED.format("netconf(r1)", "x", "True").replace("        rollback:\n            x\n", "")
    b = make_build(tmp_path / "6", {"main.bogo": in_main(no_back)})
    assert not b.ok and "rollback" in b.diags[0].message


def test_show_in_the_run(box: Any) -> None:
    """CX5."""
    b = box()
    nc, c = opened(b), Change()
    with pytest.raises(ChangeError, match=r"show\(\) does not work in a change over NETCONF"):
        with __bogo_change__(nc, MIN, c) as x:
            for title, line in (("apply", A), ("rollback", B)):
                x.section(title)
                x.line(line)
            x.section("verify")
            x.check(lambda show: bool(show("show version")), "T")
    assert c.state == "rolled back"


PRESS = {"lock": ("lock", "", NOT), "backup": ("get-config", "", "during the backup read"),
         "line": ("load", "", "Nothing was applied"), "check": ("validate", "", "Nothing was applied"),
         "commit": ("confirmed", "", "is not confirmed"), "wait": ("", "wait", "The rollback lines were sent"),
         "read": ("get", "read", "COULD NOT BE SENT"), "confirm": ("commit", "", "stopped at the confirming commit"),
         "back": ("load2", "false", "ROLLBACK WAS STOPPED"), "back commit": ("commit", "false", "MAY NOT HAVE GONE IN")}


@both
@pytest.mark.parametrize("case", PRESS)
def test_a_key_press_in_a_run(host: str, case: str, box: Any, tmp_path: Path) -> None:
    """CX82 to CX90, CX95: a real Ctrl+C in a child program."""
    import json
    import os

    op, test, words = PRESS[case]
    b, reached = box(host), threading.Event()

    def held(x: Box) -> str:
        reached.set()
        return "mute"

    b.on = {"load": [None, held]} if op == "load2" else {op: [held]} if op else {
        "confirmed": [lambda x: threading.Timer(0.5, reached.set).start() or x.do("confirmed", "60")]}
    verify = {"wait": "Main.idle()", "read": 'nc.get().text == "x"', "false": "len(args) == 5"}.get(test, "1 == 1")
    program = make_build(tmp_path, {"main.bogo": code(f"""\
        edition 2027
        import time
        class Main:
            @staticmethod
            def idle() -> bool:
                time.sleep(60)
                return True
            @staticmethod
            def main(args: list[str]) -> None:
                with netconf(Device(name="R1", ip=ip"{host}", platform="junos"), port={b.s.port}) as nc:
                    change on nc revert_after 1min:
                        apply:
                            {A}
                        rollback:
                            {B}
                        verify:
                            {verify}
        """)})
    assert program.ok, program.diags
    (tmp_path / "child.py").write_text(part4.CHILD, encoding="utf-8")
    (tmp_path / "helper.py").write_text(part4.HELPER, encoding="utf-8")
    cmd = [sys.executable, "child.py", str(tmp_path / "src"), str(tmp_path / "gen"), str(tmp_path / "src/main.bogo")]
    threading.Thread(target=lambda: reached.wait(80) and time.sleep(0.3) is None and (tmp_path / "go").touch(),
                     daemon=True).start()
    r = subprocess.run([sys.executable, "helper.py", json.dumps(cmd)], cwd=tmp_path, capture_output=True, text=True,
                       env={**os.environ, "BOGO_HERE": str(PROJECT), "PYTHONPATH": str(PROJECT), "MADE_UP": PW}, timeout=200,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    got, seconds, text = json.loads(r.stdout)
    assert got == 130 and seconds < 2 and text.endswith("bogo: stopped by Ctrl+C.\n") and "Traceback" not in text, text
    assert text.count(words) == 1 and text.count("KeyboardInterrupt") >= 1, text
    assert b.ops[-1].split()[0] == ("unlock" if case == "wait" else op.rstrip("2")), b.ops
