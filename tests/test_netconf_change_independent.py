"""Independent tests of step 5c of part 5 of 0.4.0: the `change` block over an open NETCONF session, on Junos.

Written from DESIGN.md 91.23 (and 91.22 subsections 16 to 19 for the shared memory) before the code existed, by a
tester who read neither `bogolang/change.py` nor `bogolang/netconf.py`. The numbers in the names are those of the
contract: CX a case, CM a message, K an ending. `READING n` marks a place that can be read two ways.

The device (`Junos`) stands on the server of tests/test_netconf_4c_independent.py, on 127.0.0.1 and ::1 only. It keeps
a candidate, a lock, a running configuration, a list of commits and a timer that runs by the clocks of the test. It
answers as the contract says the lab switch did (F23 to F47). Keys and passwords are made up at run time. The two clocks
are replaced inside `bogolang.change` only, so a request keeps its real time limit.
"""
from __future__ import annotations

import _thread
import datetime as dt
import re
import signal
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("paramiko")

from bogolang import change as change_module  # noqa: E402
from bogolang import clock, device  # noqa: E402
from bogolang.change import ChangeError, __bogo_change__, __bogo_result__  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.units import Duration  # noqa: E402

change: Any = change_module  # the names the step adds are not there yet

from test_netconf_4c_independent import (  # noqa: E402, F401  (the fixtures too)
    B10, B11, EC, MIB, Conn, Env, N, Server, call_rpc, env, err, host, key_line, known_hosts, named, need_v6, reply,
    strict, until)

pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

# === private names. A merge sets them here, in one place ==================================================
# Given by the contract: change.time, change.clock, change._local, change._WRITES, change._WAITING, change._forget_all,
# change._remember, change._forget, netconf._SHUT, netconf._MAX_REPLY, and `_door`, `_ip`, `_rpc` of a session.
COMMIT_WAIT = "_COMMIT_WAIT"  # in change.py: the 120 s of 5-15. NOT given by the contract
RELEASE_WAIT = "_RELEASE_WAIT"  # in change.py: the 30 s of 5-45. NOT given by the contract
REMEMBER, FORGET = "_remember", "_forget"  # in change.py: the way in and the way out of the memory (91.22 section 17)

# === the words of the contract ============================================================================
A = "set interfaces ge-0/0/5 description spare"
A2 = "set interfaces ge-0/0/6 description spare"
B = "rollback 1"
D = "delete interfaces ge-0/0/5 description"
NOTHING = "delete interfaces ge-0/0/9 description"  # a rollback line that changes nothing
PORT = "configuration/interfaces/interface[name=ge-0/0/5]"
KEY = "KeyboardInterrupt"
FALSE_T = "the verify line `T` is false"
STOPPED = f"the program was stopped ({KEY})"
MIN = Duration(1, "min")
JUNOS = "http://xml.juniper.net/netconf/junos/1.0"
CAP = "urn:ietf:params:netconf:capability:"
J0 = [B10, CAP + "candidate:1.0", CAP + "confirmed-commit:1.0", CAP + "validate:1.0",
      CAP + "url:1.0?scheme=http,ftp,file", JUNOS]
J1 = [B10, B11, *J0[1:]]
GO = ["backup", "lock", f"load {A}", "compare", "validate", "confirmed 60"]
OUT = ["discard", "unlock"]
SHUT = [*OUT, "close"]  # the release of the seven endings


def oneline(text: str) -> str:
    return " ".join(text.split())


def words(message: str, tag: str = "operation-failed") -> str:
    return f"{tag} (protocol), {oneline(message).rstrip('.')}"


def no(message: str, tag: str = "operation-failed", more: str = "") -> str:
    return err(message, tag, "protocol", more=more)


SYNTAX = no("syntax error", more="<error-info><bad-element>spare</bad-element></error-info>")
BAD_LOAD = f"<load-configuration-results>{SYNTAX}<ok/></load-configuration-results>"  # F24
W_SYNTAX = words("syntax error")
GONE_PATH = "statement not found: description"
WARN = err(GONE_PATH, path="[edit interfaces ge-0/0/5]", severity="warning")  # F25: no type and no tag
DENIED_TEXT = ("\nconfiguration database locked by:\n  oper1 terminal pts/1 (pid 4242) on since 2026-12-24 09:00:00 UTC"
               "\n      exclusive [edit]\n")
MODIFIED_TEXT = "\nconfiguration database modified\n"
REVOKED_TEXT = "\naccess has been revoked.\n"
FILTER = ("\nReferenced filter 'NONE' is not defined\n", "\nreferences to it cannot be kept\n",
          "\ncommit-check failed\n", "\nconfiguration check-out failed\n")
F46 = "".join(no(m) for m in FILTER)
F45 = f"<commit-results>{F46}</commit-results>"
W_FILTER = words(FILTER[0])  # the first error alone
NO = no("not now")
W_NO = words("not now")
RE0 = "<routing-engine><name>re0</name></routing-engine>"


def ended(what: str) -> str:
    return f"the device closed the session before it finished its answer to {what}"


def unsent(what: str) -> str:
    return f"the device closed the session before {what} was sent"


def slow(what: str) -> str:
    return f"the device did not finish its answer to {what} in {{T}}"


def unusable(what: str, why: str = "{ANY}") -> str:
    return f"the answer to {what} cannot be used: {why}"


def line(text: str = A) -> str:
    return f"the line `{text}`"


def until_(n: int = 1) -> str:
    return f"<UNTIL {n}>"


def timer(n: int = 1) -> str:
    return (f" The device's own timer of {n} minute(s) takes the change back by itself. The change may still be active until"
            f" then: commit nothing on this device until {until_(n)}. Check the device.")


def late_(n: int = 1) -> str:
    return (f" by the clock of this computer, the device's own timer of {n} minute(s) is over or near its end. The device"
            " takes the change back by itself. The change may still be active until then: commit nothing on this device"
            f" until {until_(n)}. Check the device.")


CLOSED = " The NETCONF session was closed, so that nothing more sent on it can confirm the change."


def own(n: int = 1, last: str = "Check the device.") -> str:
    return (f"If it did not, its own timer of {n} minute(s) takes the change back by itself: commit nothing on this device"
            f" until {until_(n)}. {last}")


def cm10(w: str) -> str:
    return (f"The change on R1 was not made: the device did not lock its configuration ({w}). Somebody else may hold it or"
            " may have left changes that were not committed, or this login may not configure. Bogolang touched no work of"
            " others, and sent no line.")


def cm11(why: str) -> str:
    return (f"The change on R1 was not made: {why}. No line was sent. If the device made the lock, it keeps it until it ends"
            " the session.")


def cm12(why: str) -> str:
    return f"The change on R1 was not made: {why}. Nothing was applied: the draft was emptied."


def cm13(why: str, reason: str) -> str:
    return (f"The change on R1 was not made: {why}. Nothing was applied. The device refused to empty the draft ({reason}),"
            " and the lock was given back. Check that no draft is left on the device.")


def cm13b(why: str) -> str:
    return f"The change on R1 was not made: {why}. Nothing was applied.{cm50('draft')}"


def cm14(why: str, reason: str = "") -> str:
    draft = f" The draft could not be emptied ({reason})." if reason else ""
    return (f"The change on R1 was not made: {why}. Nothing was applied.{draft} If the device still holds the draft and the"
            " lock, it frees them when it ends the session.")


def cm15(n: int = 1) -> str:
    return ("The change on R1 was not confirmed: the session was closed before the confirming commit was sent."
            + timer(n))


def cm16(what: str, why: str, n: int = 1) -> str:
    return (f"The change on R1 is not confirmed: {what} while the commit was sent ({why}). The device may have made the"
            f" commit. If it did, its own timer of {n} minute(s) takes the change back by itself. The change may still be"
            f" active until then: commit nothing on this device until {until_(n)}. Check the device.")


def cm17(why: str = FALSE_T) -> str:
    return (f"The change on R1 failed: {why}. The device showed no difference between its lines and the active"
            " configuration. No commit was made and no rollback line was sent.")


def cm18(n: int = 1, closed: str = CLOSED) -> str:
    return f"The change on R1 was not confirmed:{late_(n)}{closed}"


def cm19(w: str, n: int = 1, mid: str = "") -> str:
    return (f"The change on R1 could not be confirmed: the device refused the confirming commit ({w}).{timer(n)}{mid}"
            f"{CLOSED}")


def cm20(what: str, why: str, n: int = 1) -> str:
    return (f"The change on R1 may be confirmed: {what} while the confirming commit was sent ({why}). The device may have"
            f" made the commit. {own(n)}")


def cm21(n: int = 1) -> str:
    return (f"The change on R1 was sent, but the program was stopped at the confirming commit ({KEY}). The device may have"
            f" made the commit. {own(n)}")


def cm22(why: str = FALSE_T) -> str:
    return f"The change on R1 failed: {why}. The rollback lines were sent."


def cm23(why: str = FALSE_T, n: int = 1, mid: str = "", closed: str = CLOSED) -> str:
    return f"The change on R1 failed: {why}. NO ROLLBACK LINE WAS SENT:{late_(n)}{mid}{closed}"


def cm24(what: str, why: str = FALSE_T, n: int = 1, mid: str = "") -> str:
    return f"The change on R1 failed: {why}. THE ROLLBACK WAS NOT COMMITTED: the device refused {what}.{timer(n)}{mid}{CLOSED}"


def cm26(reason: str = "the session is closed", why: str = FALSE_T, n: int = 1) -> str:
    return f"The change on R1 failed: {why}. THE ROLLBACK COULD NOT BE SENT ({reason}).{timer(n)}"


def cm27(reason: str, why: str = FALSE_T, n: int = 1) -> str:
    return f"The change on R1 failed: {why}. THE ROLLBACK WAS NOT COMMITTED ({reason}).{timer(n)}"


def cm28(what: str, reason: str, why: str = FALSE_T, n: int = 1) -> str:
    return (f"The change on R1 failed: {why}. THE ROLLBACK MAY NOT HAVE GONE IN: {what} while its commit was sent ({reason})."
            f" The device may have made that commit. {own(n, 'Check the device now.')}")


def cm29(why: str = FALSE_T, n: int = 1) -> str:
    return (f"The change on R1 failed: {why}. THE ROLLBACK WAS STOPPED ({KEY}) before its commit, and nothing of it was"
            f" applied.{timer(n)}")


def cm30(why: str = FALSE_T, n: int = 1) -> str:
    return (f"The change on R1 failed: {why}. THE ROLLBACK MAY NOT HAVE GONE IN: the program was stopped ({KEY}) while its"
            f" commit was sent. The device may have made that commit. {own(n, 'Check the device now.')}")


def cm31(reason: str) -> str:
    return (f"warning: R1 did not release its configuration ({reason}). It may stay locked for others, and a draft may be"
            " left with it, until the device ends the session.")


CM32 = (f"The change on R1 was made and confirmed. The program was stopped ({KEY}) while Bogolang released the"
        " configuration.")
CM33 = f" The program was stopped ({KEY}) while Bogolang released the configuration."


def cm37(when: str) -> str:
    return f"The change on R1 was not made: the program was stopped ({KEY}) {when}"


def cm39(w: str) -> str:
    return (f"The change on R1 was not made: another session holds the configuration of the device ({w}). Run it again when"
            " that session has left. Bogolang touched no work of others, and sent no line.")


def cm40(w: str) -> str:
    return (f"The change on R1 was not made: the device holds changes that somebody made and did not commit ({w}). They are"
            " still there, as they were. Commit them or take them away on the device, then run the change again. Bogolang"
            " sent no line.")


def cm41(why: str = FALSE_T, n: int = 1, mid: str = "") -> str:
    return (f"The change on R1 failed: {why}. THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED: the device showed no"
            " difference between them and its active configuration, so their `commit` could have kept the change."
            f"{timer(n)}{mid}{CLOSED}")


def cm42(why: str = FALSE_T, n: int = 1, mid: str = "") -> str:
    return f"The change on R1 failed: {why}. THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED:{late_(n)}{mid}{CLOSED}"


def cm43(n: int = 1) -> str:
    return ("The change on R1 may be confirmed: the device took the confirming commit, but by the clock of this computer its"
            f" own timer of {n} minute(s) may have ended first. If it did, the device went back, and the commit may have done"
            " nothing or made the change again. Check the device.")


def cm45(n: int = 1) -> str:
    return f"not sent: the device's own timer of {n} minute(s) ran out"


def cm46(address: str, left: str = "3 minutes", n: int = 1, last: str = "Nothing was sent.", name: str = "R1") -> str:
    return (f"The change on {name} was not made: an earlier change of this program on this device ({address}) is not"
            " confirmed, and the device's own timer may still take it back. A commit now could keep it. Try again in"
            f" {left}, after {until_(n)}. {last}")


CM47 = ("The change on R1: the device showed no difference between the lines and its active configuration, so no commit was"
        " made.")
CM48_BOTH = ("The configuration was locked. The draft was emptied and the lock was given back. No line of the change was"
             " sent.")
CM48_LOCK = "The configuration was locked and given back. No line of the change was sent."
CM48_LEFT = "The configuration was locked. No line of the change was sent."
CM49 = "not sent: an earlier change may still wait on the device's own timer"
TAKEN_AWAY = "the device took the configuration lock away before the change ended"  # 5-78


def cm50(end: str, message: str = REVOKED_TEXT) -> str:
    last = "Nothing was left to empty." if end == "nothing" else "Check that no draft is left on the device."
    return (f" The device refused to empty the draft ({words(message)}): it had taken the configuration lock away from this"
            f" session, as happens when its own timer takes a change back. {last}")


# === the clocks, in change.py only ========================================================================

class Clocks:
    """`steady` stands for time.monotonic and `wall` for clock.now_utc, for the module `change` alone."""

    def __init__(self) -> None:
        self.steady = 5000.0
        self.wall = dt.datetime(2026, 12, 24, 8, 0, 0, tzinfo=dt.timezone.utc)
        self.on_read: Callable[[], None] | None = None  # called once, at the next reading of the wall clock
        self.answered = self.steady  # for the false device of the tests of 91.22

    def move(self, s: float, w: float | None = None) -> None:
        self.steady += s
        self.wall += dt.timedelta(seconds=s if w is None else w)

    def monotonic(self) -> float:
        return self.steady

    def now_utc(self) -> dt.datetime:
        f, self.on_read = self.on_read, None
        if f is not None:
            f()
        return self.wall

    def until(self, n: int) -> str:
        """UNTIL when the time of the memory has just started (5-71), for a computer one hour ahead of UTC."""
        return self.shown(self.wall + dt.timedelta(seconds=n * 60 + 120))

    def shown(self, moment: dt.datetime) -> str:
        zone = dt.timezone(dt.timedelta(hours=1))
        if moment.microsecond:
            moment = moment.replace(microsecond=0) + dt.timedelta(seconds=1)
        end, now = moment.astimezone(zone), self.wall.astimezone(zone)
        return end.strftime("%H:%M:%S UTC+01:00" if end.date() == now.date() else "%Y-%m-%d %H:%M:%S UTC+01:00")


class _In:
    """A module seen through a stand-in: the names given are replaced, the others are the real ones."""

    def __init__(self, real: Any, **names: Any) -> None:
        self.__dict__.update(names)
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


# === the device ===========================================================================================

class _Always(list[Any]):
    """The server of 4c takes one answer from its list for each request: here every one is the same function."""

    def __init__(self, f: Callable[[Conn, str], None]) -> None:
        super().__init__()
        self.f = f

    def __bool__(self) -> bool:
        return True

    def pop(self, i: Any = -1) -> Any:
        return self.f


@dataclass
class Do:
    """What happens at one request. First `then`, then the clocks move, then the device acts, then it answers.

    how: "" an answer; "cut" the line ends with no answer; "half" in the middle of it; "after" just after it;
    "never" no answer; "stop" no answer, and a Ctrl+C comes. did: the device does what was asked (when None: only if
    its answer is its own)."""

    body: str | bytes | None = None
    how: str = ""
    s: float = 0
    w: float | None = None
    did: bool | None = None
    then: Callable[[], None] | None = None
    wait: float = 0  # real seconds before the answer


Plan = dict[str, list[Do]]
OLD = ["interfaces ge-0/0/1 mtu 9000", "system host-name lab-a"]


class Junos:
    """A Junos switch as F23 to F47 describe it. `plan` names what is special: backup, lock, load, compare, validate,
    confirmed; then roll, compare2, undo (the rollback part), confirm; read, discard, unlock, close."""

    def __init__(self, env_: Env, clocks: Clocks) -> None:
        self.env, self.clocks, self.mutex = env_, clocks, threading.RLock()
        self.plan: Plan = {}
        self.running = list(OLD)
        self.draft = list(OLD)
        self.commits = [list(OLD), ["interfaces ge-0/0/1 mtu 1500"]]  # rollback 1 is an older one of somebody
        self.holder: Conn | None = None
        self.revoked: set[int] = set()
        self.left: float | None = None  # what is left of the timer
        self.old: list[str] = []
        self.by: Conn | None = None  # the session that made the confirmed commit
        self.seen = clocks.steady
        self.foreign = False  # somebody else's draft
        self.held = False  # somebody else's lock
        self.keeps = False  # an ended session keeps its lock
        self.stands = self.waits = False  # the timer stands still, or its return waits, while a lock is held (CX185)
        self.goes_back_at_end = False  # F6
        self.check_confirms = False  # CX184
        self.unlock_leaves = False  # CX148
        self.lines: list[tuple[Conn, str]] = []  # every request, in order
        self.phase: dict[int, str] = {}  # of a connection: "" , "confirmed", "rolled"
        self.servers: list[Server] = []

    def listen(self, host: str = "127.0.0.1", caps: list[str] = J1, **kw: Any) -> Server:
        return self.on(self.env.server(host, caps=caps, **kw))

    def on(self, s: Server) -> Server:
        s.answers = _Always(self.handle)
        s.on_close = self.close
        self.servers.append(s)
        return s

    # -- what a test looks at
    def got(self, n: int = 0) -> list[str]:
        """The requests of the n-th session, in short words."""
        conns: list[Conn] = [c for s in self.servers for c in s.conns if c.chan is not None]
        conns.sort(key=lambda c: next((i for i, (d, _) in enumerate(self.lines) if d is c), 1 << 30))
        return [w for c, w in self.lines if c is conns[n]] if n < len(conns) else []

    @property
    def everything(self) -> list[str]:
        return [w for _, w in self.lines]

    # -- time
    def tick(self) -> None:
        with self.mutex:
            now = self.clocks.steady
            if self.left is not None and not (self.stands and self.locked()):
                self.left -= now - self.seen
            self.seen = now
            if self.left is not None and self.left <= 0 and not (self.waits and self.locked()):
                self.fire()

    def locked(self) -> bool:
        return self.holder is not None and (self.keeps or not self.holder.gone())

    def fire(self) -> None:
        """The timer ends: the old configuration is a new first row (F37), and the lock is taken away (F43)."""
        with self.mutex:
            if self.left is not None:
                self.running, self.left = list(self.old), None
                self.commits.insert(0, list(self.old))
            if self.holder is not None:
                self.revoked.add(id(self.holder))
                self.holder = None
            self.draft = list(self.running)

    def ends(self, c: Conn) -> None:
        with self.mutex:
            if self.holder is c and not self.keeps:
                self.holder, self.draft = None, list(self.running)
            if self.goes_back_at_end and self.left is not None and self.by is c:
                self.fire()

    def reset(self) -> None:
        """As at the start: the old configuration, no lock, no timer."""
        with self.mutex:
            self.running, self.draft, self.holder, self.left = list(OLD), list(OLD), None, None
            self.commits = [list(OLD), ["interfaces ge-0/0/1 mtu 1500"]]

    # -- the requests
    def parse(self, c: Conn, request: bytes) -> tuple[str, str, str]:
        op = ET.fromstring(request)[0]
        name = op.tag.split("}")[-1]
        phase = self.phase.get(id(c), "")
        if name == "get-config":
            whole = len(op) == 1
            return ("backup" if whole and self.holder is not c else "read", ) * 2 + ("",)
        if name == "load-configuration":
            key = "roll" if phase else "load"
            if op.get("rollback") is not None:
                return f"rollback {op.get('rollback')}", key, f"rollback {op.get('rollback')}"
            text = op[0].text or ""
            return f"load {text}", key, text
        if name == "get-configuration":
            return "compare", "compare2" if phase else "compare", ""
        if name == "validate":
            return "validate", "validate", ""
        if name == "commit":
            t = [x.text or "" for x in op if x.tag.endswith("confirm-timeout")]
            if t:
                return f"confirmed {t[0]}", "confirmed", t[0]
            return "commit", "undo" if phase == "rolled" else "confirm", ""
        return {"discard-changes": ("discard", "discard", ""), "unlock": ("unlock", "unlock", ""),
                "lock": ("lock", "lock", "")}.get(name, (name, name, ""))

    def handle(self, c: Conn, mid: str) -> None:
        with self.mutex:
            word, key, arg = self.parse(c, c.requests[-1])
            self.lines.append((c, word))
            do = self.plan[key].pop(0) if self.plan.get(key) else Do()
            if key == "confirmed":
                self.phase[id(c)] = "confirmed"
            elif key == "roll":
                self.phase[id(c)] = "rolled"
        if do.then is not None:
            do.then()
        self.clocks.move(do.s, do.w)
        acts = (do.body is None and do.how in ("", "after")) if do.did is None else do.did
        self.tick()
        own_words = self.act(c, key, arg) if acts else ""
        self.answer(c, mid, do, own_words)

    def answer(self, c: Conn, mid: str, do: Do, own_words: str) -> None:
        if do.how == "stop":
            time.sleep(0.1)
            _thread.interrupt_main()
            return
        if do.how == "never":
            return
        if do.how == "cut":
            c.hang()
            return
        body = own_words if do.body is None else do.body
        whole = (reply(body) if isinstance(body, str) else body).replace(b"%ID%", mid.encode())
        if do.how == "half":
            c.raw(b"\n#900\n" + whole[:-12] if c.s.v11 else whole[:-12])
            c.hang()
            return
        time.sleep(do.wait)
        c.send(whole)
        if do.how == "after":
            c.hang()

    def close(self, c: Conn, mid: str) -> None:
        with self.mutex:
            self.lines.append((c, "close"))
            do = self.plan["close"].pop(0) if self.plan.get("close") else Do("<ok/>", did=True)
        if do.then is not None:
            do.then()
        if do.how == "stop":
            self.answer(c, mid, do, "")
            return
        if do.did is not False:
            self.ends(c)
        self.answer(c, mid, do, "<ok/>")
        if not do.how:
            c.hang()

    def act(self, c: Conn, key: str, arg: str) -> str:
        with self.mutex:
            return self._act(c, key, arg)

    def _act(self, c: Conn, key: str, arg: str) -> str:
        if key in ("backup", "read", "get"):
            return f"<data><configuration>{self.as_xml()}</configuration></data>"
        if key == "lock":
            h = self.holder
            if h is not None and h is not c and until(h.gone, 1.0):
                self.ends(h)
            if self.held or (self.holder is not None and self.holder is not c):
                return no(DENIED_TEXT, "lock-denied")
            if self.foreign:
                return no(MODIFIED_TEXT)
            self.holder, self.draft = c, list(self.running)
            self.phase[id(c)] = ""
            self.revoked.discard(id(c))
            return "<ok/>"
        taken = id(c) in self.revoked
        if key in ("load", "roll"):
            return f"<load-configuration-results>{self.load(arg)}<ok/></load-configuration-results>"
        if key in ("compare", "compare2"):
            text = "" if taken else self.difference()
            return ("<configuration-information><configuration-output>\n"
                    f"{text}</configuration-output></configuration-information>")
        if key == "validate":
            if self.check_confirms:
                self.left = None
            return f"<commit-results>{RE0}</commit-results><ok/>"
        if key in ("confirmed", "confirm", "undo"):
            before = self.running
            self.running = list(self.draft)
            self.commits.insert(0, list(self.draft))
            self.left = None  # any commit confirms (F33)
            if key == "confirmed":
                self.left, self.old, self.seen, self.by = int(arg) + 17.0, list(before), self.clocks.steady, c
            return RE0 + "<ok/>"
        if key == "discard":
            if taken:
                return no(REVOKED_TEXT)
            self.draft = list(self.running)
            return "<ok/>"
        if key == "unlock":
            if self.holder is c:
                self.holder = None
                if not self.unlock_leaves:
                    self.draft = list(self.running)
            return "<ok/>"
        return no("syntax error")

    def load(self, text: str) -> str:
        first, _, rest = text.partition(" ")
        if first == "rollback":
            self.draft = list(self.commits[int(rest)])
        elif first == "set":
            if rest not in self.draft:
                self.draft.append(rest)
        elif first == "delete":
            kept = [x for x in self.draft if not x.startswith(rest)]
            if kept == self.draft:
                return err(f"statement not found: {rest.split()[-1]}", path="[edit]", severity="warning")
            self.draft = kept
        else:
            self.draft.append(text)
        return ""

    def difference(self) -> str:
        rows = [f"-  {x};" for x in self.running if x not in self.draft]
        rows += [f"+  {x};" for x in self.draft if x not in self.running]
        text = "[edit]\n" + "\n".join(rows) + "\n" if rows else ""
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def as_xml(self) -> str:
        ports = [re.fullmatch(r"interfaces (\S+) description (\S+)", x) for x in self.running]
        rows = "".join(f"<interface><name>{m[1]}</name><description>{m[2]}</description></interface>" for m in ports if m)
        return f"<version>26.2</version><interfaces>{rows}</interfaces>"


# === one change ===========================================================================================

Check = Callable[[Any], bool]


@dataclass
class End:
    """How a change ended: the result, what came out of the block, the error output, the rows, and UNTIL."""

    res: Any
    error: BaseException | None
    err: str
    out: str
    rows: list[tuple[str, str, bool, str]]
    until: Callable[[int], str]

    def pattern(self, want: str) -> str:
        want = re.sub(r"<UNTIL (\d+)>", lambda m: self.until(int(m[1])), want)
        return re.escape(want).replace(r"\{T\}", r"[\d.]+ ?(?:ms|s|min)").replace(r"\{ANY\}", r"[^\n]+?")


def is_(end: End, text: str, want: str) -> None:
    p = end.pattern(want)
    assert re.fullmatch(p, text), f"\n{text}\n{want}"


def count(end: End, want: str) -> int:
    return len(re.findall(end.pattern(want), end.err))


def block(target: Any, checks: list[Check], apply: list[str], rollback: list[str], after: Duration | None,
          inside: Callable[[], None] = lambda: None, last: Callable[[], None] = lambda: None) -> tuple[Any, BaseException | None]:
    """A `change on nc` block, in the form the writer gives it. Any thread may run it."""
    res: Any = None
    try:
        with __bogo_result__() as res, __bogo_change__(target, after, result=res) as c:
            c.section("apply")
            for x in apply:
                c.line(x)
            inside()
            c.section("rollback")
            for x in rollback:
                c.line(x)
            if checks:
                c.section("verify")
                for n, test in enumerate(checks):
                    c.check(test, "T" if n == len(checks) - 1 else f"T{n}")
            last()
    except BaseException as e:
        return res, e
    return res, None


class Lab:
    """One device, its clocks, and the changes of a test."""

    def __init__(self, env_: Env, host: str, clocks: Clocks) -> None:
        self.env, self.host, self.clocks = env_, host, clocks
        self.dev = Junos(env_, clocks)
        self._server: Server | None = None
        self.nc: Any = None

    @property
    def server(self) -> Server:
        if self._server is None:
            self._server = self.dev.listen(self.host)
        return self._server

    def use(self, caps: list[str]) -> None:
        self._server = self.dev.listen(self.host, caps)

    def open(self, timeout: Duration | None = None, name: str = "R1", server: Server | None = None,
             platform: str = "junos") -> Any:
        s = server or self.server
        d = self.env.device(s.host, name, platform)
        self.nc = N.netconf(d, port=s.port, timeout=timeout or Duration(20, "s"))
        return self.nc

    def run(self, checks: list[Check] | Check | None = None, apply: list[str] | None = None,
            rollback: list[str] | None = None, nc: Any = None, after: Duration | None = MIN, **kw: Any) -> End:
        target = nc or self.open()
        self.env.capsys.readouterr()
        first = len(self.env.rows)
        res, error = block(target, [checks] if callable(checks) else checks or [], [A] if apply is None else apply,
                           [B] if rollback is None else rollback, after, **kw)
        cap = self.env.capsys.readouterr()
        end = End(res, error, cap.err, cap.out, self.env.rows[first:], self.clocks.until)
        self.env.seen += [str(error), cap.err, cap.out, *(f"{x.text} {x.why} {x.said}" for x in getattr(res, "lines", []))]
        return end

    def small(self, commit: float | None = None, release: float | None = None) -> None:
        """Short real limits in the place of 120 s (5-15) and 30 s (5-45)."""
        for name, value in ((COMMIT_WAIT, commit), (RELEASE_WAIT, release)):
            if value is not None:
                now = getattr(change, name, None)
                self.env.mp.setattr(change, name, Duration(value, "s") if isinstance(now, Duration) else value)

    def client_sees_the_end(self) -> None:
        """Wait until the client's own transport has seen that the line is gone."""
        d = self.env.dials[-1]
        assert until(lambda: d.sock is None or d.sock.fileno() == -1, 5)
        time.sleep(0.05)

    def device_leaves(self) -> None:
        for c in self.server.conns:
            c.hang()
        self.client_sees_the_end()


@pytest.fixture
def clocks(env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Clocks:  # noqa: F811
    c = Clocks()
    monkeypatch.setattr(change, "time", _In(time, monotonic=c.monotonic))
    monkeypatch.setattr(change, "clock", _In(clock, now_utc=c.now_utc))
    monkeypatch.setattr(change, "_local", lambda m: m.astimezone(dt.timezone(dt.timedelta(hours=1))))
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.delenv("BOGO_NOW", raising=False)
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    monkeypatch.setattr(sys, "_bogo_old_sigint", old, raising=False)
    return c


@pytest.fixture
def lab(env: Env, host: str, clocks: Clocks) -> Any:  # noqa: F811
    yield Lab(env, host, clocks)
    signal.signal(signal.SIGINT, sys._bogo_old_sigint)  # type: ignore[attr-defined]


# --- what a verify line does ------------------------------------------------------------------------------

Make = Callable[[Lab], Check]


def true(lab: Lab) -> Check:
    return lambda show: True


def false(lab: Lab) -> Check:
    return lambda show: False


def later(s: float, answer: bool = False, w: float | None = None) -> Make:
    def make(lab: Lab) -> Check:
        def test(show: Any) -> bool:
            lab.clocks.move(s, w)
            return answer
        return test
    return make


def reads(lab: Lab) -> Check:
    def test(show: Any) -> bool:
        lab.nc.get_config(PORT)
        return False
    return test


def closes(lab: Lab) -> Check:
    def test(show: Any) -> bool:
        lab.nc.close()
        return False
    return test


def leaves(answer: bool, s: float = 0) -> Make:
    def make(lab: Lab) -> Check:
        def test(show: Any) -> bool:
            lab.clocks.move(s)
            lab.device_leaves()
            return answer
        return test
    return make


def stops(lab: Lab) -> Check:
    def test(show: Any) -> bool:
        raise KeyboardInterrupt
    return test


def after_commit(op: str, nth: int, what: Callable[[], None]) -> Callable[[Lab], None]:
    """`what` runs when the nth `_rpc` of that name has given back its good answer, before the change has it (CX124)."""
    def arm(lab: Lab) -> None:
        real, seen = N.NetconfSession._rpc, [0]

        def spy(self: Any, name: str, *a: Any, **k: Any) -> Any:
            got = real(self, name, *a, **k)
            if name == op:
                seen[0] += 1
                if seen[0] == nth:
                    what()
            return got

        lab.env.mp.setattr(N.NetconfSession, "_rpc", spy)
    return arm


def press() -> None:
    raise KeyboardInterrupt


class Loud:
    """The error output, that breaks once when a text goes to it."""

    def __init__(self, at: str, what: BaseException) -> None:
        self.real, self.at, self.what = sys.stderr, at, what
        self.armed = True

    def write(self, text: str) -> int:
        if self.armed and self.at in text:
            self.armed = False
            raise self.what
        return self.real.write(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


def loud(at: str, what: BaseException) -> Callable[[Lab], None]:
    return lambda lab: lab.env.mp.setattr(sys, "stderr", Loud(at, what))


def another_change_fails(lab: Lab) -> Callable[[], None]:
    """While this change stands in its backup read, another session makes a change that ends in K8t (CX174)."""
    def go() -> None:
        kept, lab.dev.plan = lab.dev.plan, {}
        mine = lab.nc
        try:
            other = lab.open()
            block(other, [later(31)(lab)], [A2], [B], MIN)
        finally:
            lab.dev.plan, lab.nc = kept, mine
    return go


# === the endings (section 10) =============================================================================

NOT_MADE, DOUBT, NOT_CONF, NOT_BACK = "not made", "in doubt", "not confirmed", "not rolled back"
CUT = "the session was cut"


@dataclass
class Ending:
    message: str  # CM, "" when nothing is said
    state: str
    timer: str
    got: list[str]
    plan: Callable[[Lab], Plan] = lambda lab: {}
    check: Make = true
    rollback: str = B
    stop: str = ""
    applied: bool = False
    counts: tuple[int, int, int] = (0, 0, 0)
    cm31: str = ""  # the REASON of CM31, "" when it is not printed
    stays: bool = False  # the memory holds the device after it
    seven: bool = False
    open: bool = False  # the session still reads
    already: bool = False  # the line is active before the change
    before: Callable[[Lab], None] = lambda lab: None
    commit_wait: float | None = None


def p(**k: Do | list[Do]) -> Callable[[Lab], Plan]:
    return lambda lab: {n: list(v) if isinstance(v, list) else [v] for n, v in k.items()}


L = GO[:3]
LINE_NO = f"the device refused the line `{A}` ({W_SYNTAX})"
YES_NO = "it says both yes and no ({ANY})"
BOTH = no("odd") + "<ok/>"
TO_COMMIT, TO_CONFIRM = "the commit", "the confirming commit"
CONFIRM = [*GO, "commit"]
ROLL = [*GO, "rollback 1", "compare"]
UNDO = [*ROLL, "commit"]
ENDINGS: dict[str, Callable[[str], Ending]] = {
    "K1": lambda h: Ending("", "done", "confirmed", [*CONFIRM, "unlock"], applied=True, open=True),
    "K1s": lambda h: Ending(CM32, "done", "confirmed", [*CONFIRM, "unlock"], p(unlock=Do(how="stop")), stop=KEY,
                            applied=True, cm31=STOPPED),
    "K2 line": lambda h: Ending(cm12(LINE_NO), NOT_MADE, "none", [*L, *OUT], p(load=Do(BAD_LOAD)), open=True),
    "K2 compare": lambda h: Ending(cm12(f"the device refused the read of what will change ({W_NO})"), NOT_MADE, "none",
                                   [*GO[:4], *OUT], p(compare=Do(NO)), open=True),
    "K2 check": lambda h: Ending(cm12(f"the device refused the check of the draft ({W_FILTER})"), NOT_MADE, "none",
                                 [*GO[:5], *OUT], p(validate=Do(F45)), open=True),
    "K2 commit": lambda h: Ending(cm12(f"the device refused the commit ({W_FILTER})"), NOT_MADE, "none", [*GO, *OUT],
                                  p(confirmed=Do(F46)), open=True),
    "K2 stop": lambda h: Ending(cm12(STOPPED), NOT_MADE, "none", [*GO[:4], *OUT], stop=KEY, open=True,
                                before=loud("will change:", KeyboardInterrupt())),
    "K2 R9 refused": lambda h: Ending(cm12(LINE_NO), NOT_MADE, "none", [*L, *OUT], p(load=Do(BAD_LOAD), unlock=Do(NO)),
                                      cm31=W_NO),
    "K2f": lambda h: Ending(cm13(LINE_NO, W_NO), NOT_MADE, "none", [*L, *OUT], p(load=Do(BAD_LOAD), discard=Do(NO)),
                            open=True),
    "K2f taken away": lambda h: Ending(cm13b(LINE_NO), NOT_MADE, "none", [*L, *OUT],
                                       lambda lab: {"load": [Do(BAD_LOAD, then=lab.dev.fire)]}, open=True),
    "K2d line": lambda h: Ending(cm14(ended(line())), NOT_MADE, "none", L, p(load=Do(how="cut"))),
    "K2d check": lambda h: Ending(cm14(ended("the check")), NOT_MADE, "none", GO[:5], p(validate=Do(how="cut"))),
    "K2d compare": lambda h: Ending(cm14(unusable("the read of what will change")), NOT_MADE, "none", GO[:4],
                                    p(compare=Do("<ok/>"))),
    "K2d stop": lambda h: Ending(cm14(STOPPED), NOT_MADE, "none", L, p(load=Do(how="stop")), stop=KEY),
    "K2d R8 lost": lambda h: Ending(cm14(LINE_NO, ended("the release")), NOT_MADE, "none", [*L, "discard"],
                                    p(load=Do(BAD_LOAD), discard=Do(how="cut"))),
    "K2d both refused": lambda h: Ending(cm14(LINE_NO, W_NO), NOT_MADE, "none", [*L, *OUT],
                                         p(load=Do(BAD_LOAD), discard=Do(NO), unlock=Do(NO))),
    "K2d R8 stopped": lambda h: Ending(cm14(LINE_NO, STOPPED), NOT_MADE, "none", [*L, "discard"],
                                       p(load=Do(BAD_LOAD), discard=Do(how="stop")), stop=KEY),
    "K3 held": lambda h: Ending(cm39(words(DENIED_TEXT, "lock-denied")), NOT_MADE, "none", GO[:2],
                                before=lambda lab: setattr(lab.dev, "held", True), open=True),
    "K3 draft": lambda h: Ending(cm40(words(MODIFIED_TEXT)), NOT_MADE, "none", GO[:2],
                                 before=lambda lab: setattr(lab.dev, "foreign", True), open=True),
    "K3 other": lambda h: Ending(cm10(W_NO), NOT_MADE, "none", GO[:2], p(lock=Do(NO)), open=True),
    "K3d cut": lambda h: Ending(cm11(ended("the lock")), NOT_MADE, "none", GO[:2], p(lock=Do(how="cut"))),
    "K3d doubt": lambda h: Ending(cm11(unusable("the lock", YES_NO)), NOT_MADE, "none", GO[:2], p(lock=Do(BOTH, did=True))),
    "K3d stop": lambda h: Ending(cm11(STOPPED), NOT_MADE, "none", GO[:2], p(lock=Do(how="stop")), stop=KEY),
    "K4 cut": lambda h: Ending(cm16("the session failed", ended(TO_COMMIT)), DOUBT, "unsure", GO,
                               p(confirmed=Do(how="cut", did=True)), cm31=CUT, stays=True),
    "K4 late": lambda h: Ending(cm16("the session failed", slow(TO_COMMIT)), DOUBT, "unsure", GO,
                                p(confirmed=Do(how="never", did=True)), cm31=CUT, stays=True, commit_wait=0.6),
    "K4 yes and no": lambda h: Ending(cm16("the answer was not clear", unusable(TO_COMMIT, YES_NO)), DOUBT, "unsure", GO,
                                      p(confirmed=Do(BOTH, did=True)), cm31=CUT, stays=True),
    "K4 neither": lambda h: Ending(cm16("the answer was not clear", unusable(TO_COMMIT)), DOUBT, "unsure", GO,
                                   p(confirmed=Do(RE0, did=True)), cm31=CUT, stays=True),
    "K4 stop": lambda h: Ending(cm16("the program was stopped", KEY), DOUBT, "unsure", GO,
                                p(confirmed=Do(how="stop", did=True)), stop=KEY, cm31=CUT, stays=True),
    "K5": lambda h: Ending(cm18(), NOT_CONF, "runs", [*GO, *SHUT], check=later(31, True), applied=True, stays=True,
                           seven=True),
    "K6": lambda h: Ending(cm19(W_NO), NOT_CONF, "runs", [*CONFIRM, *SHUT], p(confirm=Do(NO)), applied=True, stays=True,
                           seven=True),
    "K6n": lambda h: Ending(cm15(), NOT_CONF, "runs", GO, check=leaves(True), applied=True, stays=True),
    "K7 cut": lambda h: Ending(cm20("the session failed", ended(TO_CONFIRM)), DOUBT, "unsure", CONFIRM,
                               p(confirm=Do(how="cut")), applied=True, cm31=CUT, stays=True),
    "K7 yes and no": lambda h: Ending(cm20("the answer was not clear", unusable(TO_CONFIRM, YES_NO)), DOUBT, "unsure",
                                      CONFIRM, p(confirm=Do(BOTH)), applied=True, cm31=CUT, stays=True),
    "K7s": lambda h: Ending(cm21(), DOUBT, "unsure", CONFIRM, p(confirm=Do(how="stop")), stop=KEY, applied=True,
                            cm31=CUT, stays=True),
    "K7t": lambda h: Ending(cm43(), DOUBT, "unsure", [*CONFIRM, "unlock"], p(confirm=Do(s=61)), applied=True, open=True),
    "K8": lambda h: Ending(cm22(), "rolled back", "confirmed", [*UNDO, "unlock"], check=false, applied=True,
                           counts=(1, 0, 0), open=True),
    "K8t": lambda h: Ending(cm23(), NOT_BACK, "runs", [*GO, *SHUT], check=later(31), applied=True, counts=(0, 0, 1),
                            stays=True, seven=True),
    "K8c": lambda h: Ending(cm42(), NOT_BACK, "runs", [*ROLL, *SHUT], p(roll=Do(s=31)), false, applied=True, stays=True,
                            seven=True),
    "K9 line": lambda h: Ending(cm24(f"the rollback line `{B}` ({W_SYNTAX})"), NOT_BACK, "runs", [*ROLL[:-1], *SHUT],
                                p(roll=Do(BAD_LOAD)), false, applied=True, counts=(0, 1, 0), stays=True, seven=True),
    "K9 compare": lambda h: Ending(cm24(f"the read of what the rollback changes ({W_NO})"), NOT_BACK, "runs",
                                   [*ROLL, *SHUT], p(compare2=Do(NO)), false, applied=True, stays=True, seven=True),
    "K9c": lambda h: Ending(cm24(f"its commit ({W_NO})"), NOT_BACK, "runs", [*UNDO, *SHUT], p(undo=Do(NO)), false,
                            applied=True, stays=True, seven=True),
    "K10 read": lambda h: Ending(cm26(why="the verify line `T` could not be read ({ANY})"), NOT_BACK, "runs", [*GO, "read"],
                                 p(read=Do(how="cut")), reads, applied=True, counts=(0, 0, 1), cm31=CUT, stays=True),
    "K10 closed": lambda h: Ending(cm26(), NOT_BACK, "runs", [*GO, "close"], check=closes, applied=True, counts=(0, 0, 1),
                                   stays=True),
    "K10p line": lambda h: Ending(cm27(ended(line(B))), NOT_BACK, "runs", ROLL[:-1], p(roll=Do(how="cut")), false,
                                  applied=True, cm31=CUT, stays=True),
    "K10p compare": lambda h: Ending(cm27("{ANY}"), NOT_BACK, "runs", ROLL, p(compare2=Do(how="cut")), false,  # READING 2
                                     applied=True, cm31=CUT, stays=True),
    "K11 cut": lambda h: Ending(cm28("the session failed", ended("{ANY}")), NOT_BACK, "unsure", UNDO,
                                p(undo=Do(how="cut")), false, applied=True, cm31=CUT, stays=True),
    "K11 yes and no": lambda h: Ending(cm28("the answer was not clear", unusable("{ANY}", YES_NO)), NOT_BACK, "unsure",
                                       UNDO, p(undo=Do(BOTH)), false, applied=True, cm31=CUT, stays=True),
    "K12": lambda h: Ending(cm29(), NOT_BACK, "runs", ROLL[:-1], p(roll=Do(how="stop")), false, stop=KEY, applied=True,
                            cm31=CUT, stays=True),
    "K12 compare": lambda h: Ending(cm29(), NOT_BACK, "runs", ROLL, p(compare2=Do(how="stop")), false, stop=KEY,
                                    applied=True, cm31=CUT, stays=True),
    "K12c": lambda h: Ending(cm30(), NOT_BACK, "unsure", UNDO, p(undo=Do(how="stop")), false, stop=KEY, applied=True,
                             cm31=CUT, stays=True),
    "K13": lambda h: Ending(CM47, "done", "none", [*GO[:4], *OUT], already=True, open=True),
    "K14": lambda h: Ending(cm17(), NOT_MADE, "none", [*GO[:4], *OUT], check=false, already=True, open=True),
    "K15": lambda h: Ending(cm41(), NOT_BACK, "runs", [*GO, f"load {NOTHING}", "compare", *SHUT], check=false,
                            rollback=NOTHING, applied=True, stays=True, seven=True),
    "K16": lambda h: Ending(cm46(h, last=CM48_BOTH), NOT_MADE, "none", [*GO[:2], *OUT],
                            lambda lab: {"backup": [Do(then=another_change_fails(lab))]}, stays=True, open=True),
}
SEVEN = [n for n in ENDINGS if ENDINGS[n]("").seven]
STAYS = [n for n in ENDINGS if ENDINGS[n]("").stays]


def end_in(lab: Lab, name: str, nc: Any = None) -> tuple[End, Ending]:
    e = ENDINGS[name](lab.host)
    if e.already:
        lab.dev.running.append(A[4:])
        lab.dev.commits[0].append(A[4:])
    if e.commit_wait:
        lab.small(commit=e.commit_wait)
    e.before(lab)
    nc = nc or lab.open(Duration(500, "ms") if e.commit_wait else None)
    lab.nc = nc
    lab.dev.plan = e.plan(lab)
    return lab.run(e.check(lab), rollback=[e.rollback], nc=nc), e


def told(end: End, e: Ending) -> None:
    """The sentence at its one place, and the fields of the table of section 10."""
    r = end.res
    good = e.state == "done"
    if e.stop:
        assert type(end.error).__name__ == e.stop, end.error
        assert count(end, e.message) == (0 if good else 1), end.err
        assert end.err.count("The change on R1") == (0 if good else 1), end.err
    elif good:
        assert end.error is None, end.error
        assert end.err.count("The change on R1") == (1 if e.message else 0)
        assert not e.message or count(end, e.message) == 1
    else:
        assert isinstance(end.error, ChangeError), repr(end.error)
        is_(end, str(end.error), e.message)
        assert end.error.change is r and end.error.device == "R1"
        assert end.error.rolled_back is (e.state == "rolled back")
        assert "The change on R1" not in end.err
    is_(end, r.why, e.message)
    assert (r.state, r.timer, r.rolled_back, r.stopped) == (e.state, e.timer, e.state == "rolled back", e.stop)
    assert r.done is good


@pytest.mark.parametrize("name", ENDINGS)
def test_cx111_the_words_and_the_fields_of_each_ending(lab: Lab, name: str) -> None:
    end, e = end_in(lab, name)
    told(end, e)
    r = end.res
    assert r.applied == ([A] if e.applied else [])
    assert (r.rollback_went, r.rollback_refused, r.rollback_not_sent) == e.counts
    assert (r.apply_total, r.rollback_total) == (1, 1)
    assert r.backup is not None and r.backup.suffix == ".xml"


@pytest.mark.parametrize("name", ENDINGS)
def test_cx96_cx101_cx111_the_wire_and_the_door_of_each_ending(lab: Lab, name: str) -> None:
    end, e = end_in(lab, name)
    assert lab.dev.got() == e.got
    assert lab.nc._door is N._SHUT  # CX50, CX101
    assert len(lab.server.conns) == (2 if name == "K16" else 1)  # no session is opened to repair (5-12)
    assert "get-commit-information" not in lab.dev.everything  # CX195
    # 5-29, CX184: no check of the draft after the confirmed commit
    if "confirmed 60" in e.got:
        assert "validate" not in e.got[e.got.index("confirmed 60"):]
    call = lab.nc.get_config
    if e.open:
        assert "<version>" in call().text
        for op in change._WRITES:  # CX96, CX97
            assert lab.env.fails(PermissionError, lambda op=op: call_rpc(lab.nc, op)) == (  # type: ignore[misc]
                f"netconf is read-only: {op} is not get, get-config or close-session. Nothing was sent.")
        assert lab.dev.got()[len(e.got):] == ["backup"]
    else:  # CX117, CX121
        assert lab.env.fails(RuntimeError, call) == "The NETCONF session to R1 is closed. Open a new one with netconf(d)."


@pytest.mark.parametrize("name", ENDINGS)
def test_cx158_the_warning_on_a_lock_that_may_stay(lab: Lab, name: str) -> None:
    end, e = end_in(lab, name)
    assert lab.dev.got() == e.got
    assert end.err.count("did not release its configuration") == (1 if e.cm31 else 0), end.err
    if e.cm31:
        assert count(end, cm31(e.cm31)) == 1, end.err
        if e.stop and e.state != "done":  # behind the sentence of the ending
            assert end.err.index("The change on R1") < end.err.index("did not release")


@pytest.mark.parametrize("name", ENDINGS)
def test_cx118_cx128_cx141_what_no_sentence_says(lab: Lab, name: str) -> None:
    end, e = end_in(lab, name)
    told(end, e)
    text = " ".join([str(end.error or ""), end.err, end.res.why])
    assert not re.search(r"within \d+|at once", text)  # CX141
    if e.timer in ("runs", "unsure") and name != "K7t":
        assert re.search(r"until \d\d:\d\d:\d\d UTC\+01:00", text)
    if "emptied" in text.replace("could not be emptied", ""):  # CX118
        assert "discard" in e.got and "discard" not in lab.dev.plan
    rows = " ".join(f"{x.text} {x.why} {x.said}" for x in end.res.lines) + " ".join(f"{r[1]} {r[3]}" for r in end.rows)
    for part in ("<nc:", "<ok", "configuration-set", "<commit", "<load", "<rpc", "confirm-timeout"):  # CX128
        assert part not in text + rows


@pytest.mark.parametrize("name", ENDINGS)
def test_cx142_a_device_that_goes_back_when_the_session_ends(lab: Lab, name: str) -> None:
    lab.dev.goes_back_at_end = True
    told(*end_in(lab, name))
    if name in SEVEN:
        lab.dev.tick()
        assert lab.dev.running == OLD


# === the header and the refusals before the lock ==========================================================

def none_made(lab: Lab, end: End, kind: type[BaseException], want: str, got: list[str] | None = None) -> None:
    """K0: the error, the result `not made`, and nothing at the device but what is given."""
    assert type(end.error) is kind, repr(end.error)
    is_(end, str(end.error), want)
    is_(end, end.res.why, want)
    r = end.res
    assert (r.state, r.rolled_back, r.timer, r.applied, r.stopped) == (NOT_MADE, False, "none", [], "")
    assert lab.dev.got() == (got or [])
    assert lab.nc._door is N._SHUT


def test_cx2_iosxe_is_refused(lab: Lab) -> None:
    lab.open(platform="iosxe")
    none_made(lab, lab.run(nc=lab.nc), ValueError,
              "A change over NETCONF works on platform 'junos' only in this version. R1 has platform 'iosxe'. Write change on"
              " the device itself: it goes over SSH.")


def bad(section: str, text: str, second: str | None = None) -> str:
    more = ", or is `rollback N`" if section == "rollback" else ""
    second = second or ("A line starts with set, delete, activate, deactivate, rename, copy" + more
                        + ", is written with its full path, and holds no |.")
    return f"The change on R1 has {'an' if section == 'apply' else 'a'} {section} line Junos must not be sent: `{text}`. {second} Nothing was sent."


def refused_line(lab: Lab, section: str, text: str, *second: str) -> None:
    """READING 3: today's sentence says "a apply line" (91.22 section 7); the article and the order of the six words are
    not judged, the rest is."""
    end = lab.run(**{section: [text]})  # type: ignore[arg-type]
    shown = str(end.error).replace(f" has an {section} line", f" has a {section} line")
    assert isinstance(end.error, ChangeError), repr(end.error)
    assert shown.startswith(f"The change on R1 has a {section} line Junos must not be sent: ")
    assert shown.endswith("Nothing was sent.")
    for part in second:
        assert part in shown, shown
    assert (end.res.state, end.res.why) == (NOT_MADE, str(end.error))
    assert lab.dev.got() == [] and lab.nc._door is N._SHUT


SIX = ["set", "delete", "activate", "deactivate", "copy", "rename"]


@pytest.mark.parametrize("text", [A, D, "activate interfaces ge-0/0/1", "deactivate interfaces ge-0/0/1",
                                  "copy interfaces ge-0/0/1 to ge-0/0/7", "rename interfaces ge-0/0/1 to ge-0/0/7"])
def test_cx8_the_six_words(lab: Lab, text: str) -> None:
    if text == D:
        lab.dev.running.append(A[4:])
    end = lab.run(apply=[text])
    assert end.error is None, end.error
    assert f"load {text}" in lab.dev.got()


@pytest.mark.parametrize("text", ["edit interfaces", "up", "top", "run show version", "commit", "load merge x", B,
                                  "Set interfaces ge-0/0/5 disable", "set interfaces ge-0/0/5 | display set"])
def test_cx8_every_other_word(lab: Lab, text: str) -> None:
    refused_line(lab, "apply", text, f"`{text}`", *SIX)


def test_cx8_the_list_has_six_words(lab: Lab) -> None:
    end = lab.run(apply=["edit interfaces"])
    text = str(end.error).split("line starts with", 1)[1]
    assert "insert" not in text and "annotate" not in text


@pytest.mark.parametrize("text", ["", "   "])
def test_cx8_an_empty_line_is_never_sent(lab: Lab, text: str) -> None:
    """READING 4: an empty line is refused (CX8), or dropped so that the section is empty (CM4). Nothing arrives."""
    end = lab.run(apply=[text])
    assert isinstance(end.error, ChangeError) and end.res.state == NOT_MADE and lab.dev.got() == []


@pytest.mark.parametrize("section", ["apply", "rollback"])
@pytest.mark.parametrize("text", ["delete", "delete  "])
def test_cx9_a_bare_delete(lab: Lab, section: str, text: str) -> None:
    refused_line(lab, section, text, "A `delete` line names what it deletes.")


@pytest.mark.parametrize("sign", ["\t", "\x00", "\x85", "\x7f", "\ufffe", "\ud800"], ids=ascii)
def test_cx10_a_sign_that_must_not_go(lab: Lab, sign: str) -> None:
    text = f"set interfaces ge-0/0/5 description a{sign}b"
    end = lab.run(apply=[text])
    assert isinstance(end.error, ChangeError), repr(end.error)
    assert "A line holds no control character and no sign that XML cannot carry." in str(end.error)
    assert sign not in str(end.error) and str(end.error).endswith("Nothing was sent.")
    assert lab.dev.got() == [] and end.res.state == NOT_MADE


@pytest.mark.parametrize("n", [1, 49])
def test_cx11_cx60_a_rollback_by_its_number(lab: Lab, n: int) -> None:
    lab.dev.commits += [["interfaces ge-0/0/1 mtu 1400"]] * 49
    end = lab.run(false(lab), rollback=[f"rollback {n}"])
    told(end, ENDINGS["K8"](lab.host))
    request = next(x for x in lab.server.requests if b"rollback=" in x and b"load-configuration" in x)
    assert request.endswith(b'><load-configuration rollback="%d"/></nc:rpc>' % n)


@pytest.mark.parametrize("text", ["rollback 0", "rollback 00"])
def test_cx11_cx35_rollback_0(lab: Lab, text: str) -> None:
    refused_line(lab, "rollback", text, "`rollback 0` is the configuration with the change in it. Write `rollback 1`.")


@pytest.mark.parametrize("text", ["rollback 01", "rollback 50", "rollback 007", "rollback \u0661", "rollback -1", "rollback"])
def test_cx11_no_other_number(lab: Lab, text: str) -> None:
    refused_line(lab, "rollback", text)


def without(name: str) -> list[str]:
    return [c for c in J1 if name not in c]


@pytest.mark.parametrize("lacks, said", [
    ("candidate", "`candidate`"), ("confirmed-commit", "`confirmed-commit`"), ("validate", "`validate`"),
    ("juniper", "the requests of Junos (http://xml.juniper.net/netconf/junos/1.0)")])
def test_cx12_a_capability_that_is_missing(lab: Lab, lacks: str, said: str) -> None:
    lab.use(without(lacks))
    end = lab.run()
    shown = str(end.error).replace(said.strip("`"), said) if said not in str(end.error) else str(end.error)
    # READING 5: with or without the quotes of code around the name
    assert isinstance(end.error, ChangeError) and end.res.state == NOT_MADE
    assert shown == (f"The change on R1 was not made: over NETCONF the device does not offer {said}, which a change needs."
                     " Nothing was sent.")
    assert lab.dev.got() == [] and lab.nc._door is N._SHUT  # CX127


def test_cx12_the_first_one_that_is_missing_is_named(lab: Lab) -> None:
    lab.use([B10, B11])
    assert "does not offer" in str(lab.run().error) and "confirmed-commit" not in str(lab.nc)
    lab.use([B10, B11, CAP + "candidate:1.0", CAP + "validate:1.0"])
    text = str(lab.run().error)
    assert "confirmed-commit" in text and "juniper" not in text


@pytest.mark.parametrize("caps", [
    J0, J1, [c.replace("candidate:1.0", "candidate:1.1").replace("commit:1.0", "commit:1.1").replace(
        "validate:1.0", "validate:1.1") for c in J1],
    [c.replace("urn:ietf:params:netconf:capability", "urn:ietf:params:xml:ns:netconf:capability") for c in J0]],
    ids=["1.0", "base 1.1", "version 1.1", "older spelling"])
def test_cx12_what_passes(lab: Lab, caps: list[str]) -> None:
    lab.use(caps)
    told(lab.run(), ENDINGS["K1"](lab.host))


def test_cx13_a_closed_session(lab: Lab) -> None:
    lab.open().close()
    none_made(lab, lab.run(nc=lab.nc), RuntimeError, "The NETCONF session to R1 is closed. Open a new one with netconf(d).",
              ["close"])


def test_cx14_less_than_a_minute(lab: Lab) -> None:
    none_made(lab, lab.run(after=Duration(59, "s")), ValueError,
              "revert_after needs at least 1 minute: the device counts in whole minutes.")


@pytest.mark.parametrize("k", [{"apply": []}, {"rollback": []}], ids=str)
def test_cx15_an_empty_part(lab: Lab, k: dict[str, list[str]]) -> None:
    none_made(lab, lab.run(**k), ChangeError, "The change on R1 has no apply lines or no rollback lines. Nothing was sent.")  # type: ignore[arg-type]


def test_cx16_a_change_inside_verify(lab: Lab) -> None:
    inner: list[Any] = []

    def test(show: Any) -> bool:
        inner.append(block(lab.nc, [], [A2], [B], MIN))
        return False

    end = lab.run(test)
    told(end, ENDINGS["K8"](lab.host))
    assert lab.dev.got() == [*UNDO, "unlock"]
    res, error = inner[0]
    assert type(error) is RuntimeError
    assert str(error) == "A change already runs on this NETCONF session to R1. Nothing more was sent."
    assert res.state == NOT_MADE and lab.nc._door is N._SHUT


@pytest.mark.parametrize("word", ["insert interfaces ge-0/0/1 before ge-0/0/2", "annotate interfaces ge-0/0/1 \"x\""])
@pytest.mark.parametrize("title", ["apply", "rollback"])
@pytest.mark.parametrize("mode", ["live", "dry"])
def test_cx130_insert_and_annotate(lab: Lab, word: str, title: str, mode: str) -> None:
    nc = lab.open()
    if mode == "dry":
        lab.env.mp.setenv("BOGO_DRY", "1")
    none_made(lab, lab.run(nc=nc, **{title: [word]}), ChangeError,  # type: ignore[arg-type]
              f"The change on R1 has a {title} line that is not taken over NETCONF: `{word}`. `insert` and `annotate` work in"
              " a change over SSH only. Nothing was sent.")


def test_cx7_a_secret_in_a_line_is_refused_in_the_run(lab: Lab) -> None:
    from bogolang.secret import Secret

    end = lab.run(apply=[Secret("made-up-word")])  # type: ignore[list-item]
    assert end.error is not None and "made-up-word" not in str(end.error) + end.err
    assert lab.dev.got() == []


# === the good change ======================================================================================

RPC = '<nc:rpc xmlns:nc="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="%d">%s</nc:rpc>'
BACKUP = "<nc:get-config><nc:source><nc:running/></nc:source></nc:get-config>"
R1 = "<nc:lock><nc:target><nc:candidate/></nc:target></nc:lock>"
R2 = '<load-configuration action="set" format="text"><configuration-set>%s</configuration-set></load-configuration>'
R3 = '<load-configuration rollback="1"/>'
R4 = '<get-configuration compare="rollback" rollback="0" format="text"/>'
R5 = "<nc:validate><nc:source><nc:candidate/></nc:source></nc:validate>"
R6 = "<nc:commit><nc:confirmed/><nc:confirm-timeout>%d</nc:confirm-timeout></nc:commit>"
R7 = "<nc:commit/>"
R8 = "<nc:discard-changes/>"
R9 = "<nc:unlock><nc:target><nc:candidate/></nc:target></nc:unlock>"


def wire(*bodies: str) -> list[bytes]:
    return [(RPC % (i, b)).encode() for i, b in enumerate(bodies, 1)]


@pytest.mark.parametrize("caps", [J1, J0], ids=["1.1", "1.0"])
def test_cx17_cx18_cx20_the_requests_in_bytes(lab: Lab, caps: list[str]) -> None:
    lab.use(caps)
    end = lab.run(apply=[A, A2], after=Duration(5, "min"))
    assert lab.server.requests == wire(BACKUP, R1, R2 % A, R2 % A2, R4, R5, R6 % 300, R7, R9)
    assert end.error is None
    d = lab.dev
    assert d.running == [*OLD, A[4:], A2[4:]] == d.draft and d.holder is None and d.left is None
    assert (end.res.state, end.res.timer, end.res.applied) == ("done", "confirmed", [A, A2])
    assert "spare" in lab.nc.get_config().text


def test_cx59_the_rollback_in_bytes(lab: Lab) -> None:
    lab.run(false(lab), rollback=[D, B])
    assert lab.server.requests == wire(BACKUP, R1, R2 % A, R4, R5, R6 % 60, R2 % D, R3, R4, R7, R9)
    assert lab.dev.running == OLD and lab.dev.left is None


def test_the_release_in_bytes(lab: Lab) -> None:
    lab.dev.plan = {"load": [Do(BAD_LOAD)]}
    lab.run()
    assert lab.server.requests == wire(BACKUP, R1, R2 % A, R8, R9)


@pytest.mark.parametrize("after, seconds", [(Duration(5, "min"), 300), (Duration(90, "s"), 120), (None, 600),
                                            (Duration(1, "h"), 3600)], ids=str)
def test_cx19_the_timer_in_seconds(lab: Lab, after: Duration | None, seconds: int) -> None:
    lab.run(after=after)
    assert f"confirmed {seconds}" in lab.dev.got()


def test_cx21_a_second_change_on_the_same_session(lab: Lab) -> None:
    nc = lab.open()
    for text in (A, A2):
        told_ = lab.run(apply=[text], nc=nc)
        assert told_.error is None and told_.res.state == "done"
    assert lab.dev.running == [*OLD, A[4:], A2[4:]]


SIGNS = ['set system login message "a < b & c > d \'e\'"', 'set system login message "]]>]]>"',
         'set system login message "</configuration-set>"', 'set system login message "\u00e9\u4e2d\U0001f600"',
         'set system login message "&lt;&amp;"', 'set system login message "x  y"',
         "set policy-options prefix-list P 192.0.2.0/24", "set policy-options prefix-list P 2001:DB8:0::/48"]


@pytest.mark.parametrize("caps", [J1, J0], ids=["1.1", "1.0"])
def test_cx22_cx23_each_line_arrives_sign_for_sign(lab: Lab, caps: list[str]) -> None:
    lab.use(caps)
    end = lab.run(apply=SIGNS)
    assert end.error is None, end.error
    assert [x[5:] for x in lab.dev.got() if x.startswith("load ")] == SIGNS
    assert end.res.applied == SIGNS


def test_cx24_what_will_change_is_shown(lab: Lab) -> None:
    end = lab.run()
    assert "Junos R1 will change:\n" in end.err
    assert f"+  {A[4:]};" in end.err and "configuration-output" not in end.err


def test_cx25_the_backup(lab: Lab, tmp_path: Path) -> None:
    there: list[bool] = []
    lab.dev.plan = {"lock": [Do(then=lambda: there.append(any((tmp_path / "backups").glob("R1_*.xml"))))]}
    end = lab.run()
    assert there == [True]
    f = end.res.backup
    assert f.parent == tmp_path / "backups" and re.fullmatch(r"R1_\d{8}T\d{6}Z\.xml", f.name)
    text = f.read_text(encoding="utf-8")
    assert "<version>26.2</version>" in text and "spare" not in text and "message-id" not in text


def test_cx26_a_session_with_no_name(lab: Lab) -> None:
    end = lab.run(nc=lab.open())
    assert end.error is None and "close" not in lab.dev.got()
    assert "<version>" in lab.nc.get_config().text


def test_cx27_through_a_jump_host(env: Env, clocks: Clocks, host: str) -> None:  # noqa: F811
    _, behind, call = env.jumped(host, caps=J1)
    lab = Lab(env, host, clocks)
    lab.dev.on(behind)
    end = lab.run(nc=call())
    assert end.error is None, end.error
    assert end.res.state == "done" and lab.dev.got() == [*CONFIRM, "unlock"]


def test_cx28_in_a_strict_project(lab: Lab) -> None:
    known_hosts(key_line(named(lab.host, lab.server.port), EC))
    strict(lab.env)
    told(lab.run(), ENDINGS["K1"](lab.host))


def warnings(end: End) -> list[str]:
    return [x for x in end.err.splitlines() if x.startswith("warning: R1 answered to ")]


@pytest.mark.parametrize("where, body", [
    ("load", f"<load-configuration-results>{WARN}<ok/></load-configuration-results>"),
    ("validate", f"<commit-results>{RE0}{WARN}</commit-results><ok/>"),
    ("confirmed", f"{RE0}{WARN}<ok/>"), ("confirm", f"{RE0}{WARN}<ok/>")])
def test_cx29_cx132_cx166_a_warning_is_taken(lab: Lab, where: str, body: str) -> None:
    lab.dev.plan = {where: [Do(body, did=True)]}
    end = lab.run()
    told(end, ENDINGS["K1"](lab.host))
    assert len(warnings(end)) == 1 and warnings(end)[0].endswith(f"': {GONE_PATH}"), end.err
    section = {"load": "apply", "validate": "check", "confirmed": "commit", "confirm": "confirm"}[where]
    row = next(x for x in end.res.lines if x.section == section)
    assert (row.state, row.kind) == ("taken", "warning") and GONE_PATH in row.answer
    if where == "load":
        assert warnings(end) == [f"warning: R1 answered to '{A}': {GONE_PATH}"]


def test_cx132_a_delete_of_nothing(lab: Lab) -> None:
    end = lab.run(apply=[NOTHING, A])
    told_ = [x for x in end.res.lines if x.section == "apply"]
    assert end.error is None and [x.state for x in told_] == ["taken", "taken"]
    assert warnings(end) == [f"warning: R1 answered to '{NOTHING}': statement not found: description"]


def test_cx30_the_rows_of_a_good_change(lab: Lab) -> None:
    def test(show: Any) -> bool:
        return bool(lab.nc.get_config(PORT).value("description") == "spare")

    end = lab.run(test, after=Duration(5, "min"))
    assert end.error is None, end.error
    rows = ["netconf get-config running", "[enter] netconf lock candidate", f"[apply] {A}", "[compare] netconf compare candidate",
            "[check] netconf validate candidate", "[commit] netconf commit confirmed 300 s",
            f"netconf get-config running {PORT}", "[confirm] netconf commit", "[leave] netconf unlock candidate"]
    assert [r[1] for r in end.rows] == rows and all(r[2] for r in end.rows)
    assert [(x.section, x.text) for x in end.res.lines] == [
        ("read", rows[0]), ("enter", "netconf lock candidate"), ("apply", A), ("compare", "netconf compare candidate"),
        ("check", "netconf validate candidate"), ("commit", "netconf commit confirmed 300 s"), ("verify", "T"),
        ("confirm", "netconf commit"), ("leave", "netconf unlock candidate")]
    assert end.res.warnings == [] and [x.text for x in end.res.lines if not x.own] == [A, "T"]


def test_the_rows_of_a_rollback(lab: Lab) -> None:
    end = lab.run(false(lab))
    assert [r[1] for r in end.rows][-4:] == [f"[rollback] {B}", "[compare] netconf compare candidate",
                                             "[rollback] netconf commit", "[leave] netconf unlock candidate"]


def test_the_rows_of_a_refused_line(lab: Lab) -> None:
    lab.dev.plan = {"load": [Do(BAD_LOAD)]}
    end = lab.run()
    assert [(r[1], r[2]) for r in end.rows][-3:] == [
        (f"[apply] {A}", False), ("[leave] netconf discard-changes", True), ("[leave] netconf unlock candidate", True)]
    assert "syntax error" in end.rows[-3][3]


def test_the_row_of_a_request_cut_by_a_stop(lab: Lab) -> None:
    lab.dev.plan = {"validate": [Do(how="stop")]}
    end = lab.run()
    assert (end.rows[-1][1], end.rows[-1][2], end.rows[-1][3]) == ("[check] netconf validate candidate", False, KEY)


# === the answer of a write (section 9) ====================================================================

X = '<x:error xmlns:x="urn:example:x"><x:message>odd words</x:message></x:error>'
WRITES = {  # the plan name, the good body around %s, the ending when refused, and in doubt
    "lock": ("%s", "K3 other", "K3d doubt"), "load": ("%s", "K2 line", "K2d line"),
    "compare": ("%s", "K2 compare", "K2d compare"), "validate": ("%s", "K2 check", "K2d check"),
    "confirmed": ("%s", "K2 commit", "K4 neither"), "confirm": ("%s", "K6", "K7 cut"), "undo": ("%s", "K9c", "K11 cut")}


def answered(lab: Lab, where: str, body: str) -> End:
    lab.dev.plan = {where: [Do(body, did=True)]}
    return lab.run(false(lab) if where in ("undo", "roll", "compare2") else true(lab))


GOOD_FORMS = ["<ok/>", "<commit-results><ok/></commit-results>", "<load-error-count>0</load-error-count><ok/>",
              "<load-error-count>\n 0 \n</load-error-count><ok/>",
              '<x:warning xmlns:x="urn:example:x"><x:message>take care</x:message></x:warning><ok/>',
              "<some-error><severity>\n warning \n</severity><message>take care</message></some-error><ok/>",
              f"<commit-results>{RE0}</commit-results><ok/>"]


@pytest.mark.parametrize("where", ["lock", "load", "validate", "confirmed", "confirm", "undo"])
@pytest.mark.parametrize("body", GOOD_FORMS, ids=range(len(GOOD_FORMS)))
def test_cx31_cx33_cx39_cx157_cx167_a_good_answer(lab: Lab, where: str, body: str) -> None:
    end = answered(lab, where, body)
    assert end.res.state == ("rolled back" if where == "undo" else "done"), end.res.why
    if "take care" in body:
        assert end.err.count("take care") == 1


NOT_GOOD = {  # no commit is ever good or clearly refused by these (CX38, CX157); a line, a check are refused
    "error and ok": BOTH, "ok first": "<ok/>" + no("odd"), "another namespace": X, "another namespace and ok": X + "<ok/>",
    "some-error, deep": f"<commit-results><routing-engine><a><some-error>odd</some-error></a></routing-engine></commit-results>",
    "some-error, deep, and ok": "<commit-results><routing-engine><some-error>odd</some-error></routing-engine>"
                                "</commit-results><ok/>",
    "count 1": "<load-error-count>1</load-error-count>", "count 1 and ok": "<load-error-count>\n1\n</load-error-count><ok/>",
    "count no number": "<load-error-count>many</load-error-count><ok/>",
    "ok inside the error": "<rpc-error><error-severity>error</error-severity><ok/></rpc-error><ok/>"}


@pytest.mark.parametrize("name", NOT_GOOD)
@pytest.mark.parametrize("where, want", [("confirmed", DOUBT), ("confirm", DOUBT), ("undo", NOT_BACK)])
def test_cx38_cx157_at_a_commit_it_is_in_doubt(lab: Lab, where: str, want: str, name: str) -> None:
    end = answered(lab, where, NOT_GOOD[name])
    assert (end.res.state, end.res.timer, end.res.rolled_back) == (want, "unsure", False), end.res.why
    assert "the answer was not clear" in str(end.error)
    assert lab.dev.got()[-1] in ("commit", "confirmed 60")  # nothing follows


@pytest.mark.parametrize("name", NOT_GOOD)
@pytest.mark.parametrize("where", ["load", "validate"])
def test_cx32_cx33_cx38_cx157_a_line_or_the_check_is_refused(lab: Lab, where: str, name: str) -> None:
    end = answered(lab, where, NOT_GOOD[name])
    assert isinstance(end.error, ChangeError) and end.res.state == NOT_MADE
    assert str(end.error).endswith("Nothing was applied: the draft was emptied.")
    assert lab.dev.got()[-2:] == OUT and "confirmed 60" not in lab.dev.got()
    assert lab.dev.running == OLD == lab.dev.draft


@pytest.mark.parametrize("name", [n for n in NOT_GOOD if "ok" in n])
def test_cx146_at_the_lock_it_is_in_doubt(lab: Lab, name: str) -> None:
    end = answered(lab, "lock", NOT_GOOD[name])
    assert str(end.error).startswith("The change on R1 was not made: the answer to the lock cannot be used: ")
    assert lab.dev.got() == ["backup", "lock"]
    assert lab.run().res.state == "done"  # a second program gets the lock


@pytest.mark.parametrize("deep", [False, True])
@pytest.mark.parametrize("severity", ["error", None])
@pytest.mark.parametrize("where, ending", [(k, v[1]) for k, v in WRITES.items()])
def test_cx32_cx34_an_error_alone_is_a_refusal(lab: Lab, where: str, ending: str, severity: str | None, deep: bool) -> None:
    body = err("not now", "operation-failed", "protocol", severity=severity)
    end = answered(lab, where, f"<commit-results>{body}</commit-results>" if deep else body)
    e = ENDINGS[ending](lab.host)
    assert (end.res.state, end.res.timer) == (e.state, e.timer), end.res.why
    assert W_NO in str(end.error)
    assert lab.dev.got()[-1] == (e.got[-1])


NEITHER = ["", RE0, "<data/>", "<rpc-error><error-severity>warning</error-severity><ok/></rpc-error>"]


@pytest.mark.parametrize("body", NEITHER, ids=["empty", "engine", "data", "ok in a warning"])
@pytest.mark.parametrize("where, state, timer_", [("lock", NOT_MADE, "none"), ("load", NOT_MADE, "none"),
                                                  ("validate", NOT_MADE, "none"), ("confirmed", DOUBT, "unsure"),
                                                  ("confirm", DOUBT, "unsure"), ("undo", NOT_BACK, "unsure")])
def test_cx36_cx37_cx40_neither(lab: Lab, where: str, state: str, timer_: str, body: str) -> None:
    end = answered(lab, where, body)
    assert (end.res.state, end.res.timer) == (state, timer_), end.res.why
    assert "cannot be used" in str(end.error)
    n = len(lab.dev.got())
    lab.env.fails(RuntimeError, lab.nc.get_config)  # the line was dropped
    assert len(lab.dev.got()) == n and lab.dev.got()[-1] not in OUT


@pytest.mark.parametrize("where, what", [("lock", "the lock"), ("load", line()), ("validate", "the check"),
                                         ("compare", "the read of what will change"), ("confirmed", TO_COMMIT),
                                         ("confirm", TO_CONFIRM)])
def test_cx41_another_message_id(lab: Lab, where: str, what: str) -> None:
    body = reply("<ok/>").replace(b"%ID%", b"999")
    end = answered(lab, where, body)  # type: ignore[arg-type]
    assert f"the answer to {what} cannot be used: " in str(end.error)
    lab.env.fails(RuntimeError, lab.nc.get_config)


def test_cx42_an_answer_that_is_too_large(lab: Lab) -> None:
    lab.env.mp.setattr(N, "_MAX_REPLY", MIB)
    end = answered(lab, "load", "<x>" + "y" * MIB + "</x>")
    assert re.search(r"the answer to the line `[^`]+` is larger than (1|64) MiB\. Nothing was applied\.", str(end.error))
    assert "smaller part" not in str(end.error)


# === refusals and losses before the commit ================================================================

@pytest.mark.parametrize("message, tag, form", [
    (DENIED_TEXT, "lock-denied", cm39), (MODIFIED_TEXT, "operation-failed", cm40),
    ("\nCONFIGURATION\nDatabase  modified\n", "operation-failed", cm40),
    ("\nconfiguration database modified by oper1 (pid 4242)\n", "operation-failed", cm40),
    ("\npermission denied\n", "access-denied", cm10)])
def test_cx43_cx44_cx133_a_lock_that_is_refused(lab: Lab, message: str, tag: str, form: Callable[[str], str]) -> None:
    lab.dev.draft.append("system of-somebody-else")
    lab.dev.plan = {"lock": [Do(no(message, tag))]}
    end = lab.run()
    is_(end, str(end.error), form(words(message, tag)))
    assert lab.dev.got() == ["backup", "lock"]
    assert "<version>" in lab.nc.get_config().text
    lab.nc.close()
    assert "system of-somebody-else" in lab.dev.draft


THREE = [A, A2, "set interfaces ge-0/0/7 description spare"]


@pytest.mark.parametrize("n", [0, 1, 2])
@pytest.mark.parametrize("ok_first", [False, True])
def test_cx45_cx131_a_refused_line(lab: Lab, n: int, ok_first: bool) -> None:
    body = f"<load-configuration-results><ok/>{SYNTAX}</load-configuration-results>" if ok_first else BAD_LOAD
    lab.dev.plan = {"load": [Do()] * n + [Do(body)]}
    end = lab.run(apply=THREE)
    is_(end, str(end.error), cm12(f"the device refused the line `{THREE[n]}` ({W_SYNTAX})"))
    assert lab.dev.got() == ["backup", "lock", *(f"load {x}" for x in THREE[:n + 1]), *OUT]
    states = [x.state for x in end.res.lines if x.section == "apply"]
    assert states == ["taken"] * n + ["refused"] + ["not sent"] * (2 - n)
    assert (end.res.refused, end.res.applied, end.res.apply_total) == (THREE[n], [], 3)
    assert lab.dev.draft == OLD == lab.dev.running


LOST = {"cut": "the device closed the session before it finished", "half": "the device closed the session before it finished",
        "never": "the device did not finish"}


@pytest.mark.parametrize("how", LOST)
@pytest.mark.parametrize("where, what", [("lock", "the lock"), ("load", line()), ("compare", "the read of what will change"),
                                         ("validate", "the check")])
def test_cx51_cx52_a_request_that_gets_no_answer(lab: Lab, where: str, what: str, how: str) -> None:
    nc = lab.open(Duration(500, "ms"))
    lab.dev.plan = {where: [Do(how=how)]}
    end = lab.run(nc=nc)
    why = slow(what) if how == "never" else ended(what)
    is_(end, str(end.error), cm11(why) if where == "lock" else cm14(why))
    if how == "never":
        assert "in 500ms" in str(end.error)
    word = f"load {A}" if where == "load" else where
    assert lab.dev.got()[-1] == word and lab.dev.running == OLD
    lab.env.fails(RuntimeError, nc.get_config)


def test_cx53_the_device_leaves_before_the_lock(lab: Lab) -> None:
    lab.dev.plan = {"backup": [Do(how="after")]}

    # the backup is written between the read and the lock: the look at the clock is not needed there
    real = Path.write_bytes, Path.write_text

    def slow_write(f: Callable[..., int]) -> Callable[..., int]:
        def g(self: Path, *a: Any, **k: Any) -> int:
            n = f(self, *a, **k)
            if self.suffix == ".xml":
                lab.client_sees_the_end()
            return n
        return g

    lab.env.mp.setattr(Path, "write_bytes", slow_write(real[0]))
    lab.env.mp.setattr(Path, "write_text", slow_write(real[1]))
    end = lab.run()
    assert "the device closed the session before " in str(end.error), end.error
    assert end.res.state == NOT_MADE and lab.dev.got() == ["backup"]


BACKUP_READ = "get-config of the whole configuration"


def test_cx54_the_backup_is_refused(lab: Lab, tmp_path: Path) -> None:
    lab.dev.plan = {"backup": [Do(no("not for you", "access-denied"))]}
    end = lab.run()
    is_(end, str(end.error), f"The change on R1 failed: the device refused the backup read `{BACKUP_READ}`"
        f" ({words('not for you', 'access-denied')}). Nothing was changed: no line of the change was sent, and no backup was"
        " written.")
    assert lab.dev.got() == ["backup"] and end.res.backup is None and not list(tmp_path.glob("backups/*"))


@pytest.mark.parametrize("do, why", [(Do(how="cut"), ended("the backup read")), (Do(how="never"), slow("the backup read")),
                                     (Do("<ok/>"), unusable("the backup read"))], ids=["cut", "late", "not usable"])
def test_cx55_the_backup_is_lost(lab: Lab, do: Do, why: str) -> None:
    lab.dev.plan = {"backup": [do]}
    end = lab.run(nc=lab.open(Duration(500, "ms")))
    is_(end, str(end.error), f"The change on R1 was not made: {why}. No line was sent, and no backup was written.")
    assert lab.dev.got() == ["backup"] and end.res.backup is None and end.res.state == NOT_MADE


def test_cx56_the_backup_file_cannot_be_written(lab: Lab, tmp_path: Path) -> None:
    (tmp_path / "backups").write_text("in the way", encoding="utf-8")
    end = lab.run()
    assert isinstance(end.error, OSError) and not isinstance(end.error, ChangeError)
    assert end.res.state == NOT_MADE and end.res.backup is None and lab.dev.got() == ["backup"]


def test_cx57_a_configuration_that_is_too_large(lab: Lab) -> None:
    lab.env.mp.setattr(N, "_MAX_REPLY", MIB)
    end = answered(lab, "backup", "<data>" + "x" * MIB + "</data>")
    assert re.fullmatch(r"The change on R1 failed: its configuration is larger than (1|64) MiB, so no backup can be kept, and"
                        r" no line was sent\.", str(end.error)), end.error
    assert lab.dev.got() == ["backup"]


def test_cx119_a_stop_during_the_backup_read(lab: Lab) -> None:
    lab.dev.plan = {"backup": [Do(how="stop")]}
    end = lab.run()
    want = cm37("during the backup read. Nothing was sent.")
    assert isinstance(end.error, KeyboardInterrupt) and end.res.why == want and end.err.count(want) == 1
    assert (end.res.state, end.res.stopped) == (NOT_MADE, KEY) and lab.dev.got() == ["backup"]


def test_cx119_a_stop_between_the_backup_and_the_lock(lab: Lab) -> None:
    after_commit("get-config", 1, press)(lab)  # READING 6: the answer was there, so either sentence is true
    end = lab.run()
    assert isinstance(end.error, KeyboardInterrupt) and lab.dev.got() == ["backup"]
    assert end.res.why in (cm37("before the lock. No line was sent."), cm37("during the backup read. Nothing was sent."))
    assert end.err.count(end.res.why) == 1


def test_an_error_of_the_program_before_anything_was_sent(lab: Lab) -> None:
    def broken() -> None:
        raise ZeroDivisionError("mine")

    end = lab.run(inside=broken)
    assert isinstance(end.error, ZeroDivisionError) and lab.dev.got() == []  # CM35
    assert end.res.why == ("The change on R1 was not made: the block ended with an error before anything was sent"
                           " (ZeroDivisionError: mine).")
    assert lab.nc._door is N._SHUT


def test_cx49_r9_is_lost_after_a_refused_line(lab: Lab) -> None:
    lab.dev.plan = {"load": [Do(BAD_LOAD)], "unlock": [Do(how="cut")]}
    end = lab.run()
    is_(end, str(end.error), cm12(LINE_NO))
    assert count(end, cm31(ended("the release"))) == 1, end.err


def test_cx148_r8_comes_first_where_unlock_leaves_the_draft(lab: Lab) -> None:
    lab.dev.unlock_leaves = True
    lab.dev.plan = {"load": [Do(), Do(BAD_LOAD)]}
    lab.run(apply=[A, A2])
    assert lab.dev.got()[-3:] == [f"load {A2}", *OUT]
    assert lab.dev.draft == OLD == lab.dev.running


# === a change that changes nothing (5-54) =================================================================

@pytest.mark.parametrize("text", [None, "", " \n\t "], ids=["its own", "empty", "white space"])
def test_cx109_the_lines_are_there_already(lab: Lab, text: str | None) -> None:
    if text is not None:
        lab.dev.plan = {"compare": [Do(f"<configuration-output>{text}</configuration-output>")]}
    lab.dev.running.append(A[4:])
    end = lab.run(true(lab))
    assert end.error is None and end.err.count(CM47) == 1 and "(nothing)" in end.err
    assert (end.res.state, end.res.timer, end.res.applied, end.res.why) == ("done", "none", [], CM47)
    assert lab.dev.got() == [*GO[:4], *OUT] and lab.dev.left is None


def test_cx112_somebodys_older_change_stays(lab: Lab) -> None:
    lab.dev.running.append(A[4:])
    now = list(lab.dev.running)
    end = lab.run(false(lab))
    is_(end, str(end.error), cm17())
    assert "rollback 1" not in lab.dev.got() and lab.dev.running == now
    assert [x for x in end.res.lines if x.section == "rollback"] == []


@pytest.mark.parametrize("what", ["stop", "stop at a read", "lost"])
def test_cx116_what_ends_verify_there(lab: Lab, what: str) -> None:
    lab.dev.running.append(A[4:])
    lab.dev.plan = {"read": [Do(how="cut" if what == "lost" else "stop")]}
    end = lab.run(stops(lab) if what == "stop" else reads(lab))
    assert end.res.state == NOT_MADE and end.res.timer == "none"
    assert not {"rollback 1", "commit", "confirmed 60"} & set(lab.dev.got())
    if what == "stop":
        assert count(end, cm12(STOPPED)) == 1 and lab.dev.got()[-2:] == OUT
    else:  # K2d: the draft was never emptied
        assert "it frees them when it ends the session" in end.res.why and "discard" not in lab.dev.got()


def test_cx159_a_change_that_only_moves_something(lab: Lab) -> None:
    lab.dev.running.append(A[4:])
    end = lab.run(true(lab), apply=[D, A])
    assert end.error is None and end.err.count(CM47) == 1 and lab.dev.draft == lab.dev.running


@pytest.mark.parametrize("answer", [True, False])
@pytest.mark.parametrize("how", ["refused", "lost"])
def test_cx160_r8_fails_in_k13_and_k14(lab: Lab, answer: bool, how: str) -> None:
    lab.dev.running.append(A[4:])
    lab.dev.plan = {"discard": [Do(NO) if how == "refused" else Do(how="cut")]}
    end = lab.run(true(lab) if answer else false(lab))
    assert end.res.state == ("done" if answer else NOT_MADE)
    is_(end, end.res.why, CM47 if answer else cm17())
    assert lab.dev.got() == [*GO[:4], "discard", *(["unlock"] if how == "refused" else [])]
    assert end.err.count("did not release") == (0 if how == "refused" else 1)


# === after the commit =====================================================================================

@pytest.mark.parametrize("how", ["cut", "half", "never"])
@pytest.mark.parametrize("where, state", [("confirmed", DOUBT), ("confirm", DOUBT), ("undo", NOT_BACK)])
def test_cx58_cx68_cx70_a_commit_whose_answer_is_lost(lab: Lab, where: str, state: str, how: str) -> None:
    lab.small(commit=0.6)
    lab.dev.plan = {where: [Do(how=how, did=True)]}
    end = lab.run(false(lab) if where == "undo" else true(lab), nc=lab.open(Duration(400, "ms")))
    assert (end.res.state, end.res.timer) == (state, "unsure"), end.res.why
    assert "the session failed" in str(end.error)
    assert lab.dev.got()[-1] in ("commit", "confirmed 60") and len(lab.server.conns) == 1


def test_cx61_a_verify_line_that_raises(lab: Lab) -> None:
    def test(show: Any) -> bool:
        raise KeyError("no such row")

    end = lab.run(test)
    is_(end, str(end.error), cm22("the verify line `T` could not be read (KeyError: 'no such row')"))


def test_cx62_a_read_that_is_refused(lab: Lab) -> None:
    lab.dev.plan = {"read": [Do(NO)]}
    end = lab.run(reads(lab))
    is_(end, str(end.error), cm22("the verify line `T` could not be read ({ANY})"))
    assert lab.dev.got() == [*GO, "read", *UNDO[len(GO):], "unlock"]


def test_cx5_show_in_verify_is_refused_in_the_run(lab: Lab) -> None:
    seen: list[BaseException] = []

    def test(show: Any) -> bool:
        try:
            show("version")
        except BaseException as e:
            seen.append(e)
            raise
        return True

    end = lab.run(test)
    assert end.res.state == "rolled back"
    assert type(seen[0]) is PermissionError and str(seen[0]) == (
        "show() does not work in a change over NETCONF. Read with nc.get_config(path), or with ssh(d).show(\"...\").")


def test_cx71_cx72_the_release_is_lost(lab: Lab) -> None:
    for check, ending in ((true, "K1"), (false, "K8")):
        lab.dev.reset()
        lab.dev.plan = {"unlock": [Do(how="cut")]}
        end = lab.run(check(lab))
        told(end, ENDINGS[ending](lab.host))
        assert count(end, cm31(ended("the release"))) == 1, end.err


def test_cx73_an_error_of_the_program_after_the_commit(lab: Lab) -> None:
    """READING 7: a block whose sections are all given ends with an error of the program: before anything was sent, or
    after the commit. Which one it is depends on when the change is sent. It is never `done`, and never left waiting."""
    def broken() -> None:
        raise ZeroDivisionError("mine")

    end = lab.run([true(lab)], last=broken)
    assert end.error is not None and end.res.state in ("rolled back", NOT_MADE)
    assert lab.dev.running == OLD and lab.dev.left is None and lab.nc._door is N._SHUT
    if "confirmed 60" in lab.dev.got():
        assert "the program was stopped (ZeroDivisionError)" in end.res.why


@pytest.mark.parametrize("name", SEVEN)
@pytest.mark.parametrize("lost", ["discard", "unlock"])
def test_cx120_a_lost_release_in_the_seven(lab: Lab, name: str, lost: str) -> None:
    nc = lab.open()
    e = ENDINGS[name](lab.host)
    plan = e.plan(lab)
    e.plan = lambda lab: {**plan, lost: [Do(how="cut")]}
    lab.dev.plan = e.plan(lab)
    end = lab.run(e.check(lab), rollback=[e.rollback], nc=nc)
    assert (end.res.state, end.res.timer) == (e.state, e.timer)
    assert lab.dev.got()[-1] == lost and count(end, cm31(CUT if lost == "discard" else ended("the release"))) == 1, end.err
    assert "The NETCONF session was closed" not in str(end.error)  # CLOSED: only when Bogolang closed an open session


@pytest.mark.parametrize("name", SEVEN)
def test_cx120_the_lock_is_free_and_the_timer_does_its_work(lab: Lab, name: str) -> None:
    end, _ = end_in(lab, name)
    assert str(end.error).endswith(CLOSED)
    assert lab.dev.holder is None and lab.dev.left is not None
    second = lab.run(nc=lab.nc)  # CX121
    assert str(second.error) == "The NETCONF session to R1 is closed. Open a new one with netconf(d)."
    lab.clocks.move(78)
    lab.dev.tick()
    assert lab.dev.running == OLD


def test_cx123_the_device_leaves_before_the_rollbacks_commit(lab: Lab) -> None:
    lab.dev.plan = {"compare2": [Do(how="after", then=lambda: setattr(lab.clocks, "on_read", lab.client_sees_the_end))]}
    end = lab.run(false(lab))
    is_(end, str(end.error), cm27(unsent("{ANY}")))
    assert (end.res.state, end.res.timer) == (NOT_BACK, "runs") and lab.dev.got() == ROLL


# === the timer ============================================================================================

@pytest.mark.parametrize("clock_", ["both", "steady", "wall"])
@pytest.mark.parametrize("left, state", [(29, NOT_CONF), (30, "done"), (31, "done")])
def test_cx74_cx75_before_the_confirm(lab: Lab, clock_: str, left: int, state: str) -> None:
    s = 60 - left
    end = lab.run(later(0 if clock_ == "wall" else s, True, 0 if clock_ == "steady" else s)(lab))
    assert end.res.state == state, end.res.why
    if state == NOT_CONF:
        is_(end, str(end.error), cm18())
        assert "commit" not in lab.dev.got()


@pytest.mark.parametrize("answer, ending", [(True, "K5"), (False, "K8t")])
def test_cx76_the_time_counts_from_the_sending(lab: Lab, answer: bool, ending: str) -> None:
    lab.dev.plan = {"confirmed": [Do(s=40)]}
    end = lab.run(later(0, answer)(lab))
    told(end, ENDINGS[ending](lab.host))
    assert end.res.applied == [A]


def test_time_before_the_sending_does_not_count(lab: Lab) -> None:
    lab.dev.plan = {k: [Do(s=50)] for k in ("backup", "lock", "load", "compare", "validate")}
    told(lab.run(), ENDINGS["K1"](lab.host))


def test_cx77_each_rollback_line_has_its_row(lab: Lab) -> None:
    end = lab.run(later(31)(lab), rollback=[D, B])
    assert [(x.section, x.text, x.state, x.why) for x in end.res.lines if x.section == "rollback"] == [
        ("rollback", D, "not sent", cm45()), ("rollback", B, "not sent", cm45())]
    assert "[rollback]" not in " ".join(r[1] for r in end.rows) and lab.dev.got() == [*GO, *SHUT]


def test_cx78_the_last_line_takes_the_time_away(lab: Lab) -> None:
    lab.dev.plan = {"roll": [Do(), Do(s=31)]}
    end = lab.run(false(lab), rollback=[D, B])
    is_(end, str(end.error), cm42())
    assert lab.dev.got() == [*GO, f"load {D}", B, "compare", *SHUT]
    rows = [(x.section, x.state) for x in end.res.lines if x.section in ("rollback", "compare")]
    assert rows == [("compare", "taken"), ("rollback", "taken"), ("rollback", "taken"), ("compare", "taken")]


def test_cx79_the_old_configuration_stays(lab: Lab) -> None:
    end = lab.run(later(80)(lab))
    assert end.res.state == NOT_BACK and lab.dev.running == OLD
    assert "rollback 1" not in lab.dev.got()


@pytest.mark.parametrize("where", ["confirmed", "confirm"])
@pytest.mark.parametrize("timeout, commit", [(400, 5.0), (5000, 0.3)], ids=["timeout below", "timeout above"])
def test_cx80_the_limit_of_a_commit(lab: Lab, where: str, timeout: int, commit: float) -> None:
    lab.small(commit=commit)
    lab.dev.plan = {where: [Do(wait=1)]}
    told(lab.run(nc=lab.open(Duration(timeout, "ms"))), ENDINGS["K1"](lab.host))


def seconds(value: Any) -> float:
    return float(value.to("s")) if isinstance(value, Duration) else float(value)


def test_the_two_limits() -> None:
    assert (seconds(getattr(change, COMMIT_WAIT)), seconds(getattr(change, RELEASE_WAIT))) == (120, 30)


@pytest.mark.parametrize("where", ["discard", "unlock"])
@pytest.mark.parametrize("timeout, release", [(Duration(10, "min"), 0.6), (Duration(600, "ms"), 30.0)], ids=["long", "short"])
def test_cx125_the_limit_of_the_release(lab: Lab, where: str, timeout: Duration, release: float) -> None:
    if release < 30:
        lab.small(release=release)
    lab.dev.plan = {"load": [Do(BAD_LOAD)], where: [Do(how="never")]}
    nc = lab.open(timeout)
    t0 = time.monotonic()
    end = lab.run(nc=nc)
    assert 0.5 < time.monotonic() - t0 < 5
    if where == "discard":
        is_(end, str(end.error), cm14(LINE_NO, slow("the release")))
    else:
        assert count(end, cm31(slow("the release"))) == 1, end.err


@pytest.mark.parametrize("s, w", [(61, 61), (61, 0), (0, 61)])
def test_cx139_an_answer_to_the_confirm_after_the_end(lab: Lab, s: int, w: int) -> None:
    lab.dev.plan = {"confirm": [Do(s=s, w=w)]}
    told(lab.run(), ENDINGS["K7t"](lab.host))


def test_cx139_at_the_end_and_after_other_commits(lab: Lab) -> None:
    lab.dev.plan = {"confirm": [Do(s=60)]}
    assert lab.run().res.state == "done"
    lab.dev.reset()
    lab.dev.plan = {"undo": [Do(s=61)]}
    told(lab.run(false(lab)), ENDINGS["K8"](lab.host))
    lab.dev.reset()
    lab.dev.plan = {"confirm": [Do(NO, s=61)]}
    end = lab.run()
    assert (end.res.state, end.res.timer) == (NOT_CONF, "runs")


@pytest.mark.parametrize("s, answer, want", [
    (31, False, cm23(closed="")), (31, True, cm18(closed="")), (0, False, cm26(unsent(line(B)))), (0, True, cm15())])
def test_cx122_cx140_the_device_left_during_verify(lab: Lab, s: int, answer: bool, want: str) -> None:
    end = lab.run(leaves(answer, s)(lab))
    is_(end, str(end.error), want)
    assert lab.dev.got() == GO


# === the compare before the rollback's commit =============================================================

SHOWS = "<configuration-information><configuration-output>\n%s\n</configuration-output></configuration-information>"


@pytest.mark.parametrize("text", ["[edit]", "?  something new", "x"])
def test_cx135_any_text_before_the_commit_goes_on(lab: Lab, text: str) -> None:
    lab.dev.plan = {"compare": [Do(SHOWS % text)]}
    told(lab.run(), ENDINGS["K1"](lab.host))


@pytest.mark.parametrize("text, state", [("[edit]", "runs"), ("", "runs"), ("?  x", "runs"), ("+  x", "confirmed"),
                                         ("[edit]\n  -  x", "confirmed"), ("!  inactive: x", "confirmed")])
def test_cx136_cx145_what_counts_as_a_difference(lab: Lab, text: str, state: str) -> None:
    lab.dev.plan = {"compare2": [Do(SHOWS % text)]}
    end = lab.run(false(lab))
    assert end.res.timer == state
    if state == "runs":
        is_(end, str(end.error), cm41())
        assert lab.dev.got() == [*ROLL, *SHUT]
        lab.clocks.move(78)
        lab.dev.tick()
        assert lab.dev.running == OLD
    else:
        assert end.res.rolled_back is True


def test_cx134_a_compare_with_no_text_element(lab: Lab) -> None:
    lab.dev.plan = {"compare2": [Do("<configuration-information/>")]}
    end = lab.run(false(lab))
    is_(end, str(end.error), cm27(unusable("{ANY}")))
    assert lab.dev.got() == ROLL


@pytest.mark.parametrize("rollback, ending", [(B, "K8c"), (NOTHING, "K15")])
def test_cx138_the_compare_takes_the_time(lab: Lab, rollback: str, ending: str) -> None:
    lab.dev.plan = {"compare2": [Do(s=31)]}
    told(lab.run(false(lab), rollback=[rollback]), ENDINGS[ending](lab.host))


# === Ctrl+C ===============================================================================================

def test_cx91_a_stop_between_two_lines(lab: Lab) -> None:
    lab.dev.plan = {"load": [Do(f"<load-configuration-results>{WARN}<ok/></load-configuration-results>", did=True)]}
    loud("answered to", KeyboardInterrupt())(lab)
    end = lab.run(apply=[A, A2])
    assert isinstance(end.error, KeyboardInterrupt) and count(end, cm12(STOPPED)) == end.err.count("The change on R1") == 1, end.err
    assert lab.dev.got() == [*GO[:3], *OUT] and end.res.stopped == KEY


def test_a_stop_in_verify_starts_the_rollback(lab: Lab) -> None:
    end = lab.run(stops(lab))
    assert isinstance(end.error, KeyboardInterrupt) and count(end, cm22(STOPPED)) == end.err.count("The change on R1") == 1
    assert (end.res.state, end.res.stopped) == ("rolled back", KEY) and lab.dev.got() == [*UNDO, "unlock"]


@pytest.mark.parametrize("where, want", [("roll", cm29), ("undo", cm30)])
def test_cx92_a_second_stop(lab: Lab, where: str, want: Callable[[str], str]) -> None:
    lab.dev.plan = {where: [Do(how="stop")]}
    end = lab.run(stops(lab))
    assert isinstance(end.error, KeyboardInterrupt) and count(end, want(STOPPED)) == end.err.count("The change on R1") == 1, end.err
    assert end.res.stopped == KEY and lab.dev.got()[-1] in (B, "commit")


@pytest.mark.parametrize("late", [False, True])
def test_a_stop_in_a_read_of_verify(lab: Lab, late: bool) -> None:
    lab.dev.plan = {"read": [Do(how="stop", s=31 if late else 0)]}
    end = lab.run(reads(lab))
    assert isinstance(end.error, KeyboardInterrupt)
    assert count(end, cm23(STOPPED, closed="") if late else cm26(why=STOPPED)) == 1, end.err
    assert end.err.count("The change on R1") == 1, end.err
    assert lab.dev.got() == [*GO, "read"]


STOP_AT_RELEASE = [n for n in ("K2 line", "K7t", "K8", "K13", "K14", "K16", *SEVEN)]


@pytest.mark.parametrize("where", ["discard", "unlock"])
@pytest.mark.parametrize("name", STOP_AT_RELEASE)
def test_cx94_cx175_a_stop_in_the_release(lab: Lab, name: str, where: str) -> None:
    e = ENDINGS[name](lab.host)
    if where not in e.got:
        pytest.skip("this ending sends no discard-changes")
    if e.already:
        lab.dev.running.append(A[4:])
    lab.open()
    lab.dev.plan = {**e.plan(lab), where: [Do(how="stop")]}
    if name == "K16":  # the other change has its own release
        lab.dev.plan = {**e.plan(lab)}
        lab.dev.plan[where] = [Do(how="stop")]
    end = lab.run(e.check(lab), rollback=[e.rollback], nc=lab.nc)
    assert isinstance(end.error, KeyboardInterrupt), repr(end.error)
    assert end.res.stopped == KEY and end.res.state == e.state
    if name == "K2 line" and where == "discard":
        want = cm14(LINE_NO, STOPPED)
        assert "did not release" not in end.err and CM33 not in end.err
    else:
        base = cm46(lab.host, last=CM48_LEFT) if name == "K16" else e.message
        want = base + CM33
        assert count(end, cm31(STOPPED)) == 1, end.err
        assert end.err.count(CM33) == 1 and end.err.index("The change on R1") < end.err.index("did not release")
    assert count(end, want) == 1 and end.err.count("The change on R1") == 1, end.err
    assert lab.dev.got()[-1] == where


@pytest.mark.parametrize("op, nth, ending, check", [("lock", 1, "K3d stop", true), ("commit confirmed", 1, "K4 stop", true),
                                                    ("commit", 1, "K7s", true), ("commit", 1, "K12c", false)])
def test_cx124_a_stop_after_a_good_answer(lab: Lab, op: str, nth: int, ending: str, check: Make) -> None:
    after_commit(op, nth, press)(lab)
    end = lab.run(check(lab))
    told(end, ENDINGS[ending](lab.host))
    lab.env.fails(RuntimeError, lab.nc.get_config)
    assert until(lambda: lab.server.conns[0].gone(), 3)  # so a second program gets the lock


@pytest.mark.parametrize("place, message, got", [("first", cm29, GO), ("second", cm29, ROLL), ("confirm", lambda why: cm21(), CONFIRM)])
def test_cx147_a_stop_while_the_clock_is_read(lab: Lab, place: str, message: Callable[[str], str], got: list[str]) -> None:
    arm: Callable[[], None] = lambda: setattr(lab.clocks, "on_read", press)  # noqa: E731

    def test(show: Any) -> bool:
        if place == "first":
            arm()
        return place == "confirm"

    if place != "first":
        lab.dev.plan = {"compare2" if place == "second" else "confirm": [Do(then=arm)]}
    end = lab.run(test)
    assert isinstance(end.error, KeyboardInterrupt), repr(end.error)
    assert count(end, message(FALSE_T)) == 1 and end.err.count("The change on R1") == 1, end.err
    assert lab.dev.got() == got
    lab.env.fails(RuntimeError, lab.nc.get_config)


@pytest.mark.parametrize("how", ["stop", "never", "cut"])
def test_cx162_the_close_of_the_seven(lab: Lab, how: str) -> None:
    lab.dev.plan = {"close": [Do(how=how)]}
    t0 = time.monotonic()
    end = lab.run(later(31)(lab))
    assert time.monotonic() - t0 < 9
    if how == "stop":
        assert isinstance(end.error, KeyboardInterrupt)
        assert count(end, cm23() + CM33) == 1 and end.err.count("The change on R1") == 1, end.err
    else:
        is_(end, str(end.error), cm23())
    assert until(lambda: lab.server.conns[0].gone(), 3)
    lab.env.fails(RuntimeError, lab.nc.get_config)


@pytest.mark.parametrize("at, where, state", [("will change:", "compare", NOT_MADE), ("answered to", "confirmed", "rolled back"),
                                              ("answered to", "confirm", "done")])
def test_cx161_the_error_output_breaks(lab: Lab, at: str, where: str, state: str) -> None:
    if where != "compare":
        lab.dev.plan = {where: [Do(f"{RE0}{WARN}<ok/>", did=True)]}
    loud(at, OSError("no room"))(lab)
    end = lab.run()
    assert end.res.state == state, end.res.why
    want = {"compare": [*GO[:4], *OUT], "confirmed": [*UNDO, "unlock"], "confirm": [*CONFIRM, "unlock"]}[where]
    assert lab.dev.got() == want
    if where == "confirm":
        assert isinstance(end.error, OSError) and end.res.applied == [A]


# === the wall =============================================================================================

def test_cx97_each_write_outside_a_block(lab: Lab) -> None:
    assert set(change._WRITES) == {"lock", "load", "load rollback", "compare", "validate", "commit confirmed", "commit",
                                   "discard-changes", "unlock"}
    nc = lab.open()
    for op in change._WRITES:
        assert lab.env.fails(PermissionError, lambda op=op: call_rpc(nc, op)) == (  # type: ignore[misc]
            f"netconf is read-only: {op} is not get, get-config or close-session. Nothing was sent.")
    nc.get()
    assert lab.dev.got() == ["get"]


def test_cx98_what_stays(lab: Lab) -> None:
    assert N.READ == frozenset({"get", "get-config", "close-session"})
    source = Path(N.__file__).read_text(encoding="utf-8")  # counted, not read by the tester
    assert source.count("sendall") == 2
    for word in ("discard-changes", "confirm-timeout", "load-configuration", "nc:lock", "nc:commit", "edit-config"):
        assert word not in source


def test_cx99_a_read_while_the_door_is_open(lab: Lab) -> None:
    def test(show: Any) -> bool:
        lab.nc.get_config()
        return True

    lab.run(test)
    assert lab.server.requests[6] == wire(*[""] * 6, BACKUP)[6]


def test_cx100_the_door_cannot_be_changed_in_place(lab: Lab) -> None:
    lab.open()
    for table in (lab.nc._door, N._SHUT, change._WRITES):
        with pytest.raises(TypeError):
            table["lock"] = lambda text: "<x/>"
    assert len(N._SHUT) == 0


def test_cx126_a_text_never_becomes_an_element(lab: Lab) -> None:
    evil = '</configuration-set></load-configuration><nc:commit/><load-configuration><configuration-set>'

    def test(show: Any) -> bool:
        for name in ("load", "lock", "commit", "unlock"):
            try:
                lab.nc._rpc(name, evil)
            except Exception:
                pass
        return True

    assert lab.run(test).res.applied == [A]
    for request in lab.server.requests:
        assert len(ET.fromstring(request)) == 1
        assert request.count(b"<nc:commit/>") <= 1
    assert all(x in (*CONFIRM, *SHUT, f"load {evil}") for x in lab.dev.got())


def test_cx127_the_door_while_the_block_runs(lab: Lab) -> None:
    seen: list[Any] = []
    look: Callable[[], None] = lambda: seen.append(lab.nc._door)  # noqa: E731
    lab.dev.plan = {"backup": [Do(then=look)]}

    def test(show: Any) -> bool:
        look()
        return True

    lab.open()
    lab.run(test, nc=lab.nc, inside=look)
    assert [x is N._SHUT for x in seen] == [True, True, False] and seen[2] is change._WRITES


def test_cx102_another_session_cannot_write(lab: Lab) -> None:
    other = lab.open()

    def test(show: Any) -> bool:
        return other._door is N._SHUT and lab.env.fails(PermissionError, lambda: call_rpc(other, "commit")) != ""

    assert lab.run(test, nc=lab.open()).res.state == "done"


def test_cx163_the_door_is_looked_at_again(lab: Lab) -> None:
    lab.open()
    lab.dev.plan = {"backup": [Do(then=lambda: setattr(lab.nc, "_door", change._WRITES))]}
    end = lab.run(nc=lab.nc)
    assert type(end.error) is RuntimeError
    assert str(end.error) == "A change already runs on this NETCONF session to R1. Nothing more was sent."
    assert lab.nc._door is change._WRITES and lab.dev.got() == ["backup"]


@pytest.mark.parametrize("state", ["open", "closed"])
def test_cx164_no_copy_of_a_session(lab: Lab, state: str) -> None:
    import copy
    import pickle

    nc = lab.open()
    if state == "closed":
        nc.close()
    for f in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            f(nc)


# === dry run, replay, saved answers =======================================================================

def test_cx101_cx103_a_dry_run(lab: Lab) -> None:
    nc = lab.open()
    lab.env.mp.setenv("BOGO_DRY", "1")
    doors: list[bool] = []
    end = lab.run(true(lab), nc=nc, after=Duration(5, "min"), inside=lambda: doors.append(nc._door is N._SHUT))
    assert end.error is None and end.res.state == "dry" and lab.dev.got() == [] and doors == [True]
    assert end.out == (f"DRY RUN: change on R1. Nothing is sent.\n  apply:\n    {A}\n    commit confirmed 300 s\n"
                       f"  confirm:\n    commit\n  rollback:\n    {B}\n")  # READING 8: the order of 91.22 (SX48)
    assert nc._door is N._SHUT


@pytest.mark.parametrize("k", [{"apply": ["edit x"]}, {"rollback": ["rollback 0"]}, {"apply": ["delete"]}], ids=str)
def test_cx104_a_bad_line_in_a_dry_run(lab: Lab, k: dict[str, list[str]]) -> None:
    nc = lab.open()
    lab.env.mp.setenv("BOGO_DRY", "1")
    end = lab.run(nc=nc, **k)  # type: ignore[arg-type]
    assert isinstance(end.error, ChangeError) and end.res.state == NOT_MADE and "DRY RUN" not in end.out


def save(lab: Lab, folder: Path) -> list[str]:
    """A live change under --save-replay. Gives the names of the files."""
    lab.env.mp.setenv("BOGO_SAVE_REPLAY", str(folder))

    def test(show: Any) -> bool:
        return bool(lab.nc.get_config(PORT).value("description") == "spare")

    assert lab.run(test).error is None
    lab.env.mp.delenv("BOGO_SAVE_REPLAY")
    return sorted(x.name for x in folder.rglob("*") if x.is_file())


def test_cx108_what_is_saved(lab: Lab, tmp_path: Path) -> None:
    files = save(lab, tmp_path / "saved")
    assert len(files) == 3 and "hello.txt" in files and "get_config_all_da39a3ee.xml" in files
    assert all(x == "hello.txt" or x.startswith("get_config") for x in files)


def replayed(lab: Lab, folder: Path) -> Any:
    lab.env.mp.setenv("BOGO_REPLAY", str(folder))
    lab.nc = N.netconf(lab.env.device(lab.host))
    return lab.nc


def test_cx105_a_replay(lab: Lab, tmp_path: Path) -> None:
    save(lab, tmp_path / "saved")
    dials, backups = len(lab.env.dials), len(list(tmp_path.glob("backups/*")))
    nc = replayed(lab, tmp_path / "saved")
    end = lab.run(lambda show: nc.get_config(PORT).value("description") == "spare", nc=nc)
    assert end.error is None, end.error
    assert (end.res.state, end.res.timer, end.res.applied, end.res.backup) == ("done", "confirmed", [A], None)
    assert [r[1] for r in end.rows] == [
        "netconf get-config running", "[enter] netconf lock candidate", f"[apply] {A}", "[compare] netconf compare candidate",
        "[check] netconf validate candidate", "[commit] netconf commit confirmed 60 s", f"netconf get-config running {PORT}",
        "[confirm] netconf commit", "[leave] netconf unlock candidate"]
    assert len(lab.env.dials) == dials and len(list(tmp_path.glob("backups/*"))) == backups and nc._door is N._SHUT


def test_cx143_a_replay_with_a_false_line(lab: Lab, tmp_path: Path) -> None:
    save(lab, tmp_path / "saved")
    end = lab.run(false(lab), nc=replayed(lab, tmp_path / "saved"))
    is_(end, str(end.error), cm22())
    assert end.res.rolled_back is True
    assert "[compare] netconf compare candidate" in [r[1] for r in end.rows][-3:]


def test_cx106_a_missing_file(lab: Lab, tmp_path: Path) -> None:
    folder = tmp_path / "saved" / "R1" / "netconf"
    folder.mkdir(parents=True)
    with pytest.raises(RuntimeError, match="Replay mode has no saved NETCONF hello of R1"):
        replayed(lab, tmp_path / "saved")
    (folder / "hello.txt").write_text("".join(c + "\n" for c in J1), encoding="utf-8")
    end = lab.run(nc=replayed(lab, tmp_path / "saved"))
    assert "Replay mode has no saved answer for " in str(end.error)  # READING 9: NM35 as it is, or inside CM36
    assert end.res.state == NOT_MADE and lab.nc._door is N._SHUT


def test_cx107_a_replay_with_a_hello_that_lacks_something(lab: Lab, tmp_path: Path) -> None:
    folder = tmp_path / "saved" / "R1" / "netconf"
    folder.mkdir(parents=True)
    (folder / "hello.txt").write_text("".join(c + "\n" for c in without("validate")), encoding="utf-8")
    assert "does not offer" in str(lab.run(nc=replayed(lab, tmp_path / "saved")).error)


# === secrets ==============================================================================================

@pytest.mark.parametrize("where", ["load", "validate", "confirmed", "confirm", "undo", "lock"])
@pytest.mark.parametrize("kind", ["error", "warning"])
def test_cx110_the_password_in_the_words_of_the_device(lab: Lab, where: str, kind: str) -> None:
    word = lab.env.passwords["default"]
    body = err(f"near {word} here", "operation-failed", "protocol", severity=kind)
    end = answered(lab, where, body + ("<ok/>" if kind == "warning" else ""))
    shown = " ".join([str(end.error), end.err, end.res.why, *(f"{x.text} {x.why} {x.said} {x.answer}" for x in end.res.lines),
                      *(f"{r[1]} {r[3]}" for r in end.rows)])
    assert word not in shown and "near " in shown


# === the lock that the device took away (5-77, 5-78) ======================================================

def test_cx191_after_the_end_of_the_timer(lab: Lab) -> None:
    for answer, want in ((False, cm23(mid=cm50("nothing"))), (True, cm18(closed=cm50("nothing") + CLOSED))):
        change._forget_all()
        end = lab.run(later(80, answer)(lab))
        is_(end, str(end.error), want)
        assert lab.dev.got(-1 if answer else 0)[-3:] == SHUT and "did not release" not in end.err
        assert "given back" not in str(end.error) and "emptied" not in str(end.error)
        assert lab.dev.running == OLD


TAKEN = {"K6": lambda m: cm19(W_NO, mid=m), "K8c": lambda m: cm42(mid=m),
         "K9 line": lambda m: cm24(f"the rollback line `{B}` ({W_SYNTAX})", mid=m),
         "K9c": lambda m: cm24(f"its commit ({W_NO})", mid=m), "K15": lambda m: cm41(mid=m)}


@pytest.mark.parametrize("message", [REVOKED_TEXT, "ACCESS has\n been  Revoked."])
@pytest.mark.parametrize("name", TAKEN)
def test_cx192_the_timer_ends_just_before_the_release(lab: Lab, name: str, message: str) -> None:
    e = ENDINGS[name](lab.host)
    lab.dev.plan = {**e.plan(lab), "discard": [Do(no(message), then=lab.dev.fire)]}
    end = lab.run(e.check(lab), rollback=[e.rollback])
    is_(end, str(end.error), TAKEN[name](cm50("nothing" if name == "K6" else "draft", message)))
    assert (end.res.state, end.res.timer, end.res.rolled_back) == (e.state, e.timer, False)
    assert "did not release" not in end.err


@pytest.mark.parametrize("unlock_", [None, NO])
def test_cx192_other_words_and_a_refused_unlock(lab: Lab, unlock_: str | None) -> None:
    lab.dev.plan = {"discard": [Do(NO if unlock_ is None else no(REVOKED_TEXT))], "unlock": [Do(unlock_)]}
    end = lab.run(later(31)(lab))
    assert end.res.state == NOT_BACK
    assert ("access has been revoked" in str(end.error)) is (unlock_ is not None)
    assert end.err.count("did not release") == (0 if unlock_ is None else 1)


@pytest.mark.parametrize("unlock_, answer", [(None, True), ("refused", True), ("lost", True), (None, False)])
def test_cx193_somebody_elses_timer_takes_the_lock_away(lab: Lab, unlock_: str | None, answer: bool) -> None:
    lab.dev.running.append(A[4:])
    lab.dev.plan = {"compare": [Do(SHOWS % "", then=lab.dev.fire)]}
    if unlock_:
        lab.dev.plan["unlock"] = [Do(NO) if unlock_ == "refused" else Do(how="cut")]
    end = lab.run(true(lab) if answer else false(lab))
    assert isinstance(end.error, ChangeError), repr(end.error)
    want = cm17() + cm50("draft") if not answer else cm14(TAKEN_AWAY, words(REVOKED_TEXT)) if unlock_ else cm13b(TAKEN_AWAY)
    is_(end, str(end.error), want)
    assert (end.res.state, end.res.timer) == (NOT_MADE, "none") and CM47 not in end.err
    assert "did not release" not in end.err


@pytest.mark.parametrize("how", ["cut", "stop"])
def test_cx193_r8_itself_is_lost(lab: Lab, how: str) -> None:
    lab.dev.running.append(A[4:])
    lab.dev.plan = {"compare": [Do(SHOWS % "", then=lab.dev.fire)], "discard": [Do(how=how)]}
    end = lab.run(true(lab))
    assert end.res.state == "done" and end.err.count("did not release") == 1 and CM47 in end.res.why


@pytest.mark.parametrize("message", ["commit confirmed will be automatically rolled back in 10 minutes unless confirmed",
                                     "COMMIT CONFIRMED WILL BE AUTOMATICALLY ROLLED BACK IN 10 MINUTES", "is rolled\n  back",
                                     "commit confirmed, rollback in 5mins", "rollback pending"])
@pytest.mark.parametrize("form", ["error", "warning beside", "two elements"])
def test_cx176_a_refused_commit_that_speaks_of_a_rollback(lab: Lab, message: str, form: str) -> None:
    if form == "error":
        body = no(message)
    elif form == "warning beside":
        body = NO + err(message, severity="warning")
    else:
        first, _, rest = oneline(message).rpartition(" ")
        body = f"<rpc-error><error-severity>error</error-severity><error-message>{first}</error-message><a>{rest}</a></rpc-error>"
        if not re.search(r"rolled back|rollback in|rollback pending", oneline(f"{first} {rest}").lower()):
            pytest.skip("the words are not split here")
    end = answered(lab, "confirmed", body)
    is_(end, str(end.error), cm16("the answer was not clear",
                                  "{ANY}it refuses the commit and speaks of a rollback ({ANY})"))
    assert (end.res.state, end.res.applied) == (DOUBT, []) and lab.dev.got() == GO


def test_cx177_a_refused_commit_in_the_form_of_a_line(lab: Lab) -> None:
    assert answered(lab, "confirmed", SYNTAX + "<ok/>").res.state == DOUBT


def test_cx144_the_lock_is_free_at_once_or_much_later(lab: Lab) -> None:
    said: list[str] = []
    for keeps in (False, True):
        change._forget_all()
        lab.dev.reset()
        lab.dev.keeps = keeps
        lab.dev.plan = {"roll": [Do(how="cut")]}
        said.append(str(lab.run(false(lab)).error))
        lab.clocks.wall = dt.datetime(2026, 12, 24, 8, 0, 0, tzinfo=dt.timezone.utc)
    assert said[0] == said[1] and "until 09:03:00 UTC+01:00" in said[0]
