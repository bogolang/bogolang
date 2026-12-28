"""Independent tests of DESIGN.md 91.25, second file: the package's own close, a console, the endings with no stop, Junos,
and a real key press. Cases IX49 and IX50 again, IX60, IX62, IX63, IX68, IX69, IX79.

Written from the contract before the code existed. The rig is that of `test_ios_stop_independent.py`.

`ios_stop_golden/endings.json` and `ios_stop_golden/junos.json` hold what Bogolang did at commit e142f51, before the step.
They were made by this file (`python tests/test_ios_stop_wire_independent.py`). Never made again.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_change_result_independent as tcr  # the endings of 90.44, not edited
import test_ios_stop_independent as ix
import test_netconf as part4  # the child and the helper of a real key press, not edited
from conftest import code, make_build
from test_ios_stop_independent import (APPLY, CONFIRM, END, IM11, IM14, KI, RB, READ, VERIFY, A1, End, Rig, Steps, Watch, cut,
                                       enter, forms, im1, im4, quiet, raises, stopped)

from bogolang import device
from bogolang.change import __bogo_change__, __bogo_result__, _forget_all

GOLDEN = Path(__file__).parent / "ios_stop_golden"
PLATFORMS = ["ios", "iosxe", "nxos", "asa"]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path, wire=True)


# =============================================================================================
# The package's own close (IX68, and IX49, IX50 on it)
# =============================================================================================

def shut(ends: list[End]) -> None:
    """The connection is closed, and nothing was written after the stop but the rollback: `whole` and `quiet` looked."""
    assert ends and all(e.dev.transport.closed for e in ends)


def split_handed(ends: list[End]) -> tuple[list[End], list[End]]:
    """Ruling D6, the limit of section 2.1: "handed" is noted just before the write. A stop in the few instructions between
    the two finds the first apply line called sent, though it never arrived, and the rollback goes: at most the last 5 k."""
    tail = [e for e in ends if e.res.state == "rolled back"]
    assert len(tail) <= 5 and tail == ends[len(ends) - len(tail):], ix.table(ends)
    for e in tail:
        ix.rolled(0, stopped())(e)
        assert A1 not in e.lines, e.lines
    return ends[:len(ends) - len(tail)], tail


def test_ix68_ix7_after_the_entry_line(rig: Rig) -> None:
    ends = rig.sweep(arm=enter(0))
    forms(split_handed(ends)[0], quiet("not made", "none", lambda e: ix.b4(e, 0)), quiet("not made", "none", im4()))
    shut(ends)


def test_ix68_ix23_on_the_way_out(rig: Rig) -> None:
    ends = rig.sweep(arm="out", until=ix.nothing_ends_it)
    forms(ends, quiet("done", "none", im1(), printed=False))
    shut(ends)


def test_ix68_ix36_a_false_verify_line(rig: Rig) -> None:
    ends = ix.ix36(rig)
    shut(ends)


def test_ix68_ix39_in_the_second_rollback_line(rig: Rig) -> None:
    shut([ix.ix39(rig)])


def test_ix68_ix40_after_the_end_of_the_rollback(rig: Rig) -> None:
    shut(ix.ix40(rig))


@ix.T
def test_ix68_ix14_after_its_rollback(rig: Rig, t: int) -> None:
    e = rig.play(timer=t, plan=raises((A1, 1)))
    ix.rolled(t, stopped())(e)  # nothing after its last line: no empty line, no `end`, no `exit`
    shut([e])


@pytest.mark.parametrize("verify", ["true", "false"])
def test_ix49_ix50_in_a_write_of_the_close(rig: Rig, verify: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop comes as the package's own close writes its first text. Nothing more is written, the connection is closed."""
    hit: list[int] = []

    def write(self: ix.Net, text: str, real: Callable[[ix.Net, str], None] = ix.Net.device_write) -> None:
        ends = 2 if verify == "false" else 1
        if self.w.seen.get(END, 0) >= ends and not hit and text.strip() in ("", "exit"):
            hit.append(1)
            self.w.mark()
            raise KeyboardInterrupt
        real(self, text)

    monkeypatch.setattr(ix.Net, "device_write", write)
    e = rig.play(verify=verify)
    assert hit
    if verify == "true":
        quiet("done", "none", im1(), printed=False)(e)
    else:
        quiet("rolled back", "none", VERIFY + ix.SENT)(e)
    shut([e])


# =============================================================================================
# An open session of the program, and a console (IX69, IX79)
# =============================================================================================

def goes_on(e: End) -> None:
    """The program catches the stop, then (1) reads and (2) closes the session."""
    before = len(e.w.log)
    try:
        e.session.show("show version")
    except Exception as x:  # the prompt may not be found: only what was written counts here
        e.notes = [repr(x)]  # type: ignore[attr-defined]
    e.first = e.w.log[before:before + 1]  # type: ignore[attr-defined]


def closes(e: End) -> None:
    before = len(e.w.log)
    e.session.close()
    e.last = [x for x in e.w.log[before:] if x[0] != "close"]  # type: ignore[attr-defined]


OPEN: dict[str, dict[str, Any]] = {
    "IX7": {"arm": enter(0)},
    "IX36": {"verify": "false", "arm": (READ, 1), "until": ix.first_rollback},
    "IX39": {"verify": "false", "plan": raises((RB[1], 1))},
}


def ending(case: str, e: End) -> bool:
    """The form B of the case. Its sentence ends with IM11, but where the last `end` was judged good (IS-26, ruling D7)."""
    if case == "IX7":
        if e.res.why == im4() + IM11:
            quiet("not made", "none", im4() + IM11)(e)
            return True
        quiet("not made", "none", ix.b4(e, 0) + IM11)(e)
    elif case == "IX36":
        if e.res.state == "not rolled back":
            told = e.res.why.endswith(IM11)
            cut(0, 0, VERIFY, stopped(), last=IM14 + IM11 if told else IM14)(e)
            assert told or e.lines[-1] == END, (e.k, e.lines)  # once the rollback's entry arrived, IM11 is there
            return True
        assert e.res.state == "rolled back", e.short
    else:
        cut(1, 0, VERIFY, last=IM14 + IM11)(e)
        return True
    return False


@pytest.mark.parametrize("what", ["reads", "closes"])
@pytest.mark.parametrize(("case", "serial"), [("IX7", False), ("IX36", False), ("IX39", False), ("IX39", True)],
                         ids=["IX7", "IX36", "IX39", "IX39-console"])
def test_ix69_ix79_an_open_session(rig: Rig, case: str, serial: bool, what: str) -> None:
    rig = rig.of(session=True, serial=serial, later=goes_on if what == "reads" else closes)
    ends = [rig.play(**OPEN[case])] if case == "IX39" else rig.sweep(**OPEN[case])
    if serial:
        for e in ends:  # the device of a console session is named after its port
            assert "The change on COM3 " in e.res.why
            fields = {f: getattr(e.res, f) for f in ("state", "timer", "stopped", "done", "dry", "rolled_back", "why")}
            e.res = SimpleNamespace(**{**fields, "why": e.res.why.replace("COM3", "R1")})
            e.err = e.err.replace("COM3", "R1")
    if case == "IX7":
        ends, _ = split_handed(ends)
    hits = [e for e in ends if ending(case, e)]
    assert hits and hits[-1].res.why.endswith(IM11), ix.table(ends)
    if case == "IX36":  # IM11 before the entry arrived: only the few k where it was handed and not written (section 2.1)
        early = [e.k for e in hits if e.res.why.endswith(IM11) and e.lines[-1] == END]
        assert len(early) <= 5, early
        told = [e.res.why.endswith(IM11) for e in hits]
        assert told == sorted(told), ix.table(hits)  # once there, it stays
    for e in hits:
        if what == "reads":
            assert e.first == [("write", "\x03")], (e.k, e.first)  # type: ignore[attr-defined]
        else:
            assert e.last == [], (e.k, e.last)  # type: ignore[attr-defined]
            assert e.dev.transport.closed


# =============================================================================================
# Every ending with no stop (IX60)
# =============================================================================================

def plain(x: Any) -> Any:
    """A value of a result in words that a JSON file keeps."""
    if isinstance(x, (str, int, bool, type(None))):
        return x
    if isinstance(x, (list, tuple)):
        return [plain(y) for y in x]
    return str(x)


def result(r: Any, tmp: Path) -> dict[str, Any]:
    clean = lambda v: json.loads(json.dumps(plain(v)).replace(json.dumps(str(tmp))[1:-1], "TMP"))  # noqa: E731
    got = {f: clean(getattr(r, f)) for f in tcr.CHANGE_FIELDS if f not in (*tcr.LIST_FIELDS, "start", "lasted")}
    if got["backup"]:  # the golden was made on Windows: its path has backslashes
        got["backup"] = got["backup"].replace(os.sep, "\\")
    got["lines"] = [{f: clean(getattr(x, f)) for f in tcr.LINE_FIELDS if f not in ("start", "lasted")} for x in r.lines]
    return got


def no_stop(platform: str, case: Any, base: Path) -> dict[str, Any] | None:
    """One ending of 90.44 on one platform. None: a stop is part of it."""
    import dataclasses

    def setup(b: Any, mp: pytest.MonkeyPatch) -> dict[str, Any]:
        return {"d": tcr.rdev(platform=platform), **case.setup(b, mp)}

    tmp = base / platform
    tmp.mkdir(exist_ok=True)
    o = tcr.play(dataclasses.replace(case, setup=setup), tmp)
    if o.error is not None and not isinstance(o.error, Exception):
        return None
    folder = tmp / case.id
    words = lambda s: s.replace(str(folder), "TMP")  # noqa: E731
    return {"error": [type(o.error).__name__, words(str(o.error))], "err": words(o.err), "out": words(o.out),
            "log": plain(o.kit.log), "result": result(tcr.result_of(o.cms[0]), folder) if o.cms else None,
            "record": [[e.command, e.ok, words(e.error)] for e in o.record]}


def own_close(verify: str, tmp: Path) -> dict[str, Any]:
    """The change through the package's own close, `exit` included."""
    e = Rig(tmp, wire=True).play(verify=verify)
    return {"error": [type(e.error).__name__, str(e.error)], "err": e.err, "log": [list(x) for x in e.w.log],
            "written": e.dev.written, "state": e.res.state, "why": e.res.why, "closed": e.dev.transport.closed}


def golden(name: str) -> Any:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


ENDINGS: dict[str, Any] = golden("endings.json") if (GOLDEN / "endings.json").is_file() else {}


@pytest.mark.parametrize("key", [k for k in ENDINGS if not k.startswith("own close")])
def test_ix60_an_ending_with_no_stop(key: str, tmp_path: Path) -> None:
    platform, case = key.split(" ", 1)
    assert no_stop(platform, tcr.BY_ID[case], tmp_path) == ENDINGS[key]


@pytest.mark.parametrize("verify", ["true", "false"])
def test_ix60_the_own_close_with_no_stop(verify: str, tmp_path: Path) -> None:
    got = own_close(verify, tmp_path)
    assert got == ENDINGS[f"own close {verify}"]
    assert got["closed"] and got["log"][-1] == ["write", "exit"], got["log"]
    assert got["state"] == ("done" if verify == "true" else "rolled back")


def test_ix60_the_golden_is_whole() -> None:
    assert len(ENDINGS) > 100 and {k.split()[0] for k in ENDINGS} == {*PLATFORMS, "own"}


# =============================================================================================
# Junos, as before the step (IX63)
# =============================================================================================

def junos(case: str, named: bool, k: int, tmp: Path) -> tuple[bool, list[Any]]:
    """One change on `junos` over SSH, with a stop at the k-th line of the package. Returns whether it came, and the ending."""
    return next(_junos(case, named, k, tmp))


def _junos(case: str, named: bool, k: int, tmp: Path) -> Any:
    _forget_all()
    limit = case.startswith("IX77")
    w = Watch(ix.Plan(), None, ix.nothing_ends_it)
    w.steps = Steps([(k, KeyboardInterrupt)], limit, w.mark)
    out, err = io.StringIO(), io.StringIO()
    error: BaseException | None = None
    res: Any = None
    cm: Any = None
    with pytest.MonkeyPatch.context() as mp:
        b = tcr.fresh(mp, tmp)
        kw = dict(tcr.J_DEFAULT)
        if case == "IX11":
            b.j.queue["configure exclusive"] = ["error: configuration database locked by another user"]
        real = b.j.answer

        def answer(cmd: str) -> str:
            w.steps.off()
            w.at = len(b.j.log) if not w.steps.fired else w.at
            try:
                return real(cmd)
            finally:
                if case == "IX11" and cmd == "configure exclusive":
                    w.steps.arm()

        b.j.answer = answer  # type: ignore[method-assign]
        w.mark = lambda: setattr(w, "at", len(b.j.log))  # type: ignore[method-assign]
        w.steps.mark = w.mark

        def false(show: Callable[[str], Any]) -> bool:
            show("configuration system ntp")
            w.steps.arm()
            return False

        checks = [(false, "the test")] if case == "IX36" else kw["checks"]

        def block(c: Any) -> None:
            try:
                c.section("apply")
                for x in kw["apply"]:
                    c.line(x)
                c.section("rollback")
                for x in kw["rollback"]:
                    c.line(x)
                c.section("verify")
                for test, text in checks:
                    c.check(test, text)
            finally:
                w.steps.leave()
                if case in ("IX23", "IX77"):
                    w.steps.arm()

        with redirect_stdout(out), redirect_stderr(err), w.steps:
            try:
                if named:
                    with __bogo_result__() as res, __bogo_change__(kw["d"], kw["revert"], result=res) as c:
                        cm = c
                        block(c)
                else:
                    with __bogo_change__(kw["d"], kw["revert"]) as c:
                        cm = c
                        block(c)
            except BaseException as e:
                error = e
            w.steps.off()
        r = res if res is not None else getattr(cm, ix.RESULT)
        yield bool(w.steps.fired), [type(error).__name__, r.state, r.timer, r.rolled_back, r.stopped, r.why, err.getvalue(),
                                    [list(x) for x in b.j.log[w.at:]]]


def junos_all(case: str, named: bool, tmp: Path) -> list[Any]:
    """The endings of a sweep, in order, the same ones in a row put together."""
    got: list[Any] = []
    for k in (1, 2) if case == "IX77" else range(1, 5000):
        fired, e = junos(case, named, k, tmp)
        if not fired:
            break
        if not got or got[-1] != e:
            got.append(json.loads(json.dumps(e)))
    return got


def here(x: Any) -> Any:
    """The golden was made on a machine at UTC+01:00: its UNTIL in the zone of this machine (the rig's day is 2026-11-18)."""
    if isinstance(x, list):
        return [here(y) for y in x]
    if not isinstance(x, str):
        return x
    return re.sub(r"\d\d:\d\d:\d\d UTC\+01:00", lambda m: dt.datetime.strptime(
        "2026-11-18 " + m[0], "%Y-%m-%d %H:%M:%S UTC%z").astimezone().strftime("%H:%M:%S UTC%:z"), x)


J_CASES = ["IX11", "IX23", "IX36", "IX77"]
JUNOS: dict[str, Any] = ({k: here(v) for k, v in golden("junos.json").items()}
                         if (GOLDEN / "junos.json").is_file() else {})


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
@pytest.mark.parametrize("case", J_CASES)
def test_ix63_junos_is_as_before(case: str, named: bool, tmp_path: Path) -> None:
    got, want = junos_all(case, named, tmp_path), JUNOS[f"{case} {named}"]
    if case == "IX77":  # a build may have fewer lines before its guard: then the ending of IX23
        assert all(x in want + JUNOS[f"IX23 {named}"] for x in got), got
    else:
        assert got == want


# =============================================================================================
# A real Ctrl+C (IX62)
# =============================================================================================

CHILD = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import test_change_record_independent as rec
from bogolang import _exec, device

class Slow(rec.Box):
    def config_line(self, line):
        if line.strip() == "configure confirm":
            self.sent.append(line)
            self.handed, self.wrote = True, line
            Path("sent.txt").write_text("\\n".join(self.sent), encoding="utf-8")
            Path("go").touch()
            time.sleep(60)
        return super().config_line(line)

box = Slow()
def no_live(*a, **k):
    raise AssertionError("a real connection was attempted")
device._Live = device._login = no_live
def ssh(d, via=None, **k):
    box.name, box.platform = d.name, d.platform
    return device.Session(d, box)
device.ssh = ssh
sys.exit(_exec.main(sys.argv[1:]))
"""


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
def test_ix62_a_real_key_press(ip: str, tmp_path: Path) -> None:
    program = make_build(tmp_path, {"main.bogo": code(f"""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                change on Device(name="R1", ip=ip"{ip}", platform="iosxe") revert_after 5min:
                    apply:
                        interface GigabitEthernet1
                         description new
                    rollback:
                        interface GigabitEthernet1
                         no description
                    verify:
                        1 == 1
        """)})
    assert program.ok, program.diags
    (tmp_path / "child.py").write_text(CHILD, encoding="utf-8")
    (tmp_path / "helper.py").write_text(part4.HELPER, encoding="utf-8")
    here = Path(__file__).parent
    cmd = [sys.executable, "child.py", str(here), str(tmp_path / "src"), str(tmp_path / "gen"), str(tmp_path / "src/main.bogo")]
    env = {k: v for k, v in os.environ.items() if k not in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY")}
    r = subprocess.run([sys.executable, "helper.py", json.dumps(cmd)], cwd=tmp_path, capture_output=True, text=True,
                       env={**env, "PYTHONPATH": str(here.parent)}, timeout=200,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    got, _, text = json.loads(r.stdout)
    assert got == 130 and text.endswith("bogo: stopped by Ctrl+C.\n") and "Traceback" not in text, (got, text)
    assert text.count(ix.c6()) == 1 and text.count("The change on R1") == 1, text
    assert (tmp_path / "sent.txt").read_text(encoding="utf-8").splitlines()[-1] == CONFIRM


def make(base: Path) -> None:
    """The two goldens, once, on the code of before the step."""
    GOLDEN.mkdir()
    got: dict[str, Any] = {}
    for platform in PLATFORMS:
        for case in tcr.IOS_CASES:
            one = no_stop(platform, case, base)
            if one is not None:
                got[f"{platform} {case.id}"] = one
    for verify in ("true", "false"):
        got[f"own close {verify}"] = own_close(verify, base / "wire")
    j = {f"{c} {n}": junos_all(c, n, base) for c in J_CASES for n in (False, True)}
    for name, data in (("endings.json", got), ("junos.json", j)):
        (GOLDEN / name).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "wire").mkdir()
        make(Path(folder).resolve())
