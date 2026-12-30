"""`change on ... as NAME`, step B-ii (DESIGN.md 90.44 B2, B3, B12): the header, its written form, the
five refusals, the rule of `__bogo_result__()` and NAME in a program run on saved answers. False
devices and saved answers only; example names and documentation addresses only.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import re

from conftest import in_main, make_build, show, where
from test_change import R1, Live, _build_run, _lines, _save, live  # noqa: F401  (live: the fixture)

from bogolang import device, fmt, parser, prelude, writer
from bogolang.change import __bogo_change__, __bogo_result__
from bogolang.device import Device

HEAD = "change on sw revert_after 5min as c:"
BLOCK = """\
    apply:
        interface Gi1
    rollback:
        default interface Gi1
"""


def _errors(header: str) -> list[str]:
    f = parser.parse(f"{header}\n{BLOCK}", shell=True)
    return [e.message for e in f.errors if e.level == "error"]


# --- the written form (B2.4) --------------------------------------------------------------------------

@pytest.mark.parametrize("header, head, tail", [
    ("change on sw as c:", "with __bogo_result__() as c, __bogo_change__(sw, result=c)", ""),
    (HEAD, "with __bogo_result__() as c, __bogo_change__(sw, ", ", result=c)"),
    ("change on sw:", "with __bogo_change__(sw)", ""),
])
def test_the_written_form_binds_the_name_first(header: str, head: str, tail: str) -> None:
    w = writer.write(parser.parse(f"{header}\n{BLOCK}", shell=True))
    first = w.text.splitlines()[0]
    assert first.startswith(head) and first.endswith(f"{tail} as __bogo_c__:"), first
    assert len(w.text.splitlines()) == len(f"{header}\n{BLOCK}".splitlines())  # one source line, the map kept


def test_a_header_with_as_is_one_statement_and_fmt_keeps_both_forms(tmp_path: Path) -> None:
    text = in_main(f"""\
        sw = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        {HEAD}
            apply:
                interface Gi1
            rollback:
                default interface Gi1
        change on sw:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
        """)
    assert fmt.tidy(tmp_path / "main.bogo", text) == text


# --- the five refusals, in their order (B2.3) ----------------------------------------------------------

AS_NAME = "as needs one plain name"
LAST = "as comes last in change on"
SHOW = "show is the name a verify line reads the device with"
BOGO = "a name that starts with __bogo_ belongs to Bogolang"
USED = "the name after as is also used in this header"


@pytest.mark.parametrize("header, message", [
    ("change on sw as:", AS_NAME), ("change on sw as None:", AS_NAME), ("change on sw as (a):", AS_NAME),
    ("change on sw as a.b:", AS_NAME), ("change on sw as a(b):", AS_NAME), ("change on sw as a 5:", AS_NAME),
    ("change on sw as c revert_after 5min:", LAST), ("change on sw as a b:", LAST),
    ("change on sw as show:", SHOW), ("change on sw as __bogo_x:", BOGO),
    ("change on c as c:", USED), ("change on devs[c] as c:", USED), ("change on pick(devs, (c,)) as c:", USED),
    ("change on sw revert_after c as c:", USED), ('change on lookup(f"{c}") as c:', USED),
    ("change on f(c == 1) as c:", USED), ("change on pick(lambda c: c) as c:", USED),
    ("change on first([c for c in xs]) as c:", USED),
])
def test_each_refusal_says_its_words(header: str, message: str) -> None:
    assert _errors(header) == [message]


@pytest.mark.parametrize("header", ['change on PICK(f"{1, c=}") as c:', "change on c.x as c:"])
def test_a_real_read_of_the_name_is_refused(header: str) -> None:
    # the review of 2c-2: `c=` in the braces of an f-string is a read (its debug mark), and so is the
    # name that starts an attribute chain
    assert _errors(header) == [USED]


@pytest.mark.parametrize("header", ["change on x.c as c:", "change on f(c=1) as c:", 'change on lookup("c") as c:',
                                    "change on cc as c:", HEAD, "change on pick(c=1) as c:",
                                    "change on Duration(c=1) as c:", "change on pick(lambda a, c=1: a) as c:"])
def test_a_name_that_is_not_read_in_the_header_is_allowed(header: str) -> None:
    assert _errors(header) == []


# --- __bogo_result__() and its __exit__ (B2.4, row A1) --------------------------------------------------

def test_the_result_is_new_until_a_change_takes_it() -> None:
    with __bogo_result__() as r:
        assert (r.state, r.device, r.name) == ("new", None, "")
    assert r.state == "new"  # no error: untouched


def test_a_device_expression_that_raises_leaves_not_made() -> None:
    box: list[Any] = []
    with pytest.raises(KeyError) as e:
        with __bogo_result__() as r:
            box.append(r)
            raise KeyError("sw9")
    r = box[0]
    assert (r.state, r.timer, r.device, r.name, r.why) == ("not made", "none", None, "", str(e.value))


def test_a_stop_before_the_change_could_start() -> None:
    box: list[Any] = []
    with pytest.raises(KeyboardInterrupt):
        with __bogo_result__() as r:
            box.append(r)
            raise KeyboardInterrupt
    assert (box[0].state, box[0].stopped, box[0].why) == (
        "not made", "KeyboardInterrupt",
        "The change was not made: the program was stopped (KeyboardInterrupt) before it could start.")


def test_a_stop_after_the_checks_and_before_the_block_is_not_made_on_the_device() -> None:
    # the review of 2c-2, G1: the change object is made, then a stop comes before its __enter__
    box: list[Any] = []
    with pytest.raises(KeyboardInterrupt):
        with __bogo_result__() as r:
            box.append(r)
            __bogo_change__(R1, result=r)
            raise KeyboardInterrupt
    assert (box[0].state, box[0].stopped, box[0].why) == (
        "not made", "KeyboardInterrupt",
        "The change on R1 was not made: the program was stopped (KeyboardInterrupt) before it could start.")


class Odd(Exception):
    def __str__(self) -> str:
        raise RuntimeError("no words")


def test_an_error_whose_words_cannot_be_read_goes_on_as_it_is(live: Live) -> None:
    # the review of 2c-2, F2: the error itself goes on, never another one made while reading its words
    box: list[Any] = []
    with pytest.raises(Odd):
        with __bogo_result__() as r:
            box.append(r)
            raise Odd()
    assert (box[0].state, box[0].why) == ("not made", "Odd")
    with pytest.raises(Odd):
        with __bogo_change__(R1) as c:
            box.append(c)
            c.section("apply")
            raise Odd()
    assert box[1]._result.why == ("The change on R1 was not made: the block ended with an error before anything "
                                  "was sent (Odd).")


def test_a_program_with_no_as_and_an_odd_error_runs_as_before(tmp_path: Path) -> None:
    p = _build_run(tmp_path, """\
edition 2027


class Odd(Exception):
    def __str__(self) -> str:
        raise RuntimeError("no words")


class Main:
    @staticmethod
    def bad() -> str:
        raise Odd()

    @staticmethod
    def main(args: list[str]) -> None:
        d = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        try:
            change on d:
                apply:
                    vlan {Main.bad()}
                rollback:
                    no vlan 30
                verify:
                    1 < 2
        except Odd:
            print("Odd passed")
        except RuntimeError as e:
            print("REPLACED", e)
""", {"BOGO_REPLAY": str(tmp_path / "empty")})
    assert p.returncode == 0 and _lines(p.stdout) == ["Odd passed"], p.stdout + p.stderr


def test_the_program_of_the_page_goes_on_after_a_switch_that_does_not_answer(
        live: Live, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # the review of 2c-2, F1: the program of docs/changes.md, The result of a change, run on false devices
    page = (Path(__file__).parent.parent / "docs" / "changes.md").read_text(encoding="utf-8")
    body = re.search(r"```bogo\n(.*?)```", page[page.index("## The result of a change"):], re.S)
    assert body is not None
    text = writer.write(parser.parse(in_main(body[1]))).text
    live.outputs["show vlan brief"] = "VLAN Name Status Ports\n30   CAMERAS   active\n"
    good = live.ssh

    def ssh(d: Device, via: Device | None = None) -> device.Session:
        if d.name == "access-sw1":
            raise TimeoutError("access-sw1 (192.0.2.21, port 22) did not answer: no session after 5.0 seconds.")
        return good(d, via)

    monkeypatch.setattr(device, "ssh", ssh)
    ns: dict[str, Any] = {n: getattr(prelude, n) for n in prelude.__all__}
    exec(compile(text, str(tmp_path / "main.bogo"), "exec"), ns)
    ns["Main"].main([])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Change on access-sw1: not made, nothing was applied", out
    assert out[2].startswith("Change on access-sw2: done, 2 of 2 apply lines went in"), out
    assert [c[2] for c in live.log if c[0] == "config"] == ["configure terminal revert timer 5"]  # the second one


# --- NAME in a program (B3) ------------------------------------------------------------------------------

def test_name_in_verify_after_the_block_and_in_except(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    for name in ("R1", "R2"):
        _save(folder, name, "show running-config", "hostname x\n")
        _save(folder, name, "show interfaces description", "Gi1 up up\n")
    p = _build_run(tmp_path, in_main("""\
        devs: list[Device] = [Device(name="R1", ip=192.0.2.1, platform="iosxe"),
                              Device(name="R2", ip=192.0.2.2, platform="iosxe")]
        for d in devs:
            try:
                change on d as c:
                    apply:
                        interface Gi1
                    rollback:
                        default interface Gi1
                    verify:
                        c.state == "applied"
                        d.name == "R1"
                print(c.name, c.state, c.done)
            except ChangeError as e:
                print(e.change is c, c.name, c.state, c.rolled_back)
        """), {"BOGO_REPLAY": str(folder)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["R1 done True", "True R2 rolled back True"], p.stdout


def test_a_loop_turn_that_cannot_start_is_its_own_not_made(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R1", "show running-config", "hostname x\n")
    p = _build_run(tmp_path, in_main("""\
        devs: dict[str, Device] = {"R1": Device(name="R1", ip=192.0.2.1, platform="iosxe")}
        for key in ["R1", "R9"]:
            try:
                change on devs[key] as c:
                    apply:
                        interface Gi1
                    rollback:
                        default interface Gi1
            except KeyError:
                pass
            print(c.state, c.device is None, repr(c.why))
        """), {"BOGO_REPLAY": str(folder)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["done False ''", "not made True \"'R9'\""], p.stdout


@pytest.mark.parametrize("case, line, col", [
    ("f118_change_as_brackets_device_error", 12, 20), ("f120_change_as_backslash_device_error", 12, 19),
    ("f119_change_as_brackets_name_error", 11, 9), ("f121_change_as_backslash_name_error", 11, 9)])
def test_a_header_over_lines_keeps_the_place_of_its_error(tmp_path: Path, case: str, line: int, col: int) -> None:
    # the place of the error against the source line and column (B14 B-ii point 5); columns from 1: the
    # name of the device, or the word change where the header's own error is shown
    text = (Path(__file__).parent.parent / "conformance" / "08_statements" / f"{case}.bogo").read_text(encoding="utf-8")
    b = make_build(tmp_path, {f"{case}.bogo": text}, entry=f"{case}.bogo")
    assert [(d.line, d.col) for d in b.diags if d.level == "error"] == [(line, col)], show(b)


def test_name_is_typed_change_for_the_check(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        sw = Device(name="R1", ip=192.0.2.1, platform="iosxe")
        change on sw as c:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
        n: str = c.state
        bad: int = c.state
        """)})
    assert not b.ok and where(b) == {("main.bogo", 12)}, show(b)
