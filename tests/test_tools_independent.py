"""Independent tests of the three tools of step 11: bogo fmt, bogo shell, bogo test (DESIGN.md 40).

Written from the contract only, before reading bogolang/fmt.py, shell.py, _test.py or the cmd_*
functions of cli.py. Nothing here contacts anything but 127.0.0.1.
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from bogolang import fmt, project, shell
from bogolang.device import _slug
from bogolang.diag import BogoError
from bogolang.reader import source_of

from conftest import PROJECT, code, in_main

# =============================================================================================
# 1. bogo fmt
# =============================================================================================

P = Path("t.bogo")
ERRORS = (BogoError, SyntaxError)


def _neutral(py: str) -> str:
    """The Python of a Bogolang text, as a syntax tree dump, with line numbers and docstring spaces
    neutralised (the two differences the contract allows)."""
    py = re.sub(r"__bogo_on_\d+__", "__bogo_on_N__", py)
    py = re.sub(r"(__bogo_alert__\(__name__,\s*)\d+", r"\g<1>0", py)
    tree = ast.parse(py)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
            c = body[0].value
            if isinstance(c, ast.Constant) and isinstance(c.value, str):
                c.value = " ".join(c.value.split())
    return ast.dump(tree)


def _same_program(before: str, after: str) -> None:
    a = source_of(P, before, "2027").text
    b = source_of(P, after, "2027").text
    assert _neutral(a) == _neutral(b), f"the program changed:\n--- before\n{before}\n--- after\n{after}"


def _tidy(text: str) -> str:
    """tidy, with the guarantee and idempotence checked every time."""
    out = fmt.tidy(P, text)
    _same_program(text, out)
    assert fmt.tidy(P, out) == out, f"not idempotent:\n{out}"
    return out


def test_width_is_100() -> None:
    assert fmt.WIDTH == 100


def test_black_layout_is_applied() -> None:
    out = _tidy("edition 2027\nx:int=1\ny:str='a'\n")
    assert "x: int = 1" in out
    assert 'y: str = "a"' in out
    assert "'a'" not in out


def test_two_blank_lines_around_top_level_function() -> None:
    out = _tidy("edition 2027\nx: int = 1\ndef f() -> int:\n    return 1\ny: int = f()\n")
    assert "x: int = 1\n\n\ndef f() -> int:\n    return 1\n\n\ny: int = f()\n" in out


def test_long_call_wrapped_at_100() -> None:
    args = ", ".join(f'"argument_number_{i}"' for i in range(12))
    text = f"edition 2027\nxs: list[str] = list([{args}])\n"
    assert len(text.splitlines()[1]) > 100
    out = _tidy(text)
    assert all(len(line) <= 100 for line in out.splitlines()), out
    assert len(out.splitlines()) > 2


def test_tidy_text_ends_with_one_newline() -> None:
    out = _tidy("edition 2027\nx: int = 1\n\n\n\n")
    assert out.endswith("x: int = 1\n")


@pytest.mark.parametrize("lit", [
    "10.20.30.0/24", "10.0.0.1", "aa:bb:cc:dd:ee:ff", "20Mbps", "-18.5dBm", "5min",
    'intf"Gi1/0/24"', 'vlan"10-20"', 'time"02:00"', 'ip"2001:db8::/32"', "10.0.0.1/24",
])
def test_literal_survives_exactly(lit: str) -> None:
    out = _tidy(f"edition 2027\na={lit}\nb=[ {lit} ,{lit}]\n")
    assert f"a = {lit}\n" in out, out
    assert f"b = [{lit}, {lit}]\n" in out, out


def test_literal_in_long_call_survives() -> None:
    text = ("edition 2027\nxs = list([10.20.30.0/24, 10.20.31.0/24, 10.20.32.0/24, 10.20.33.0/24, "
            "10.20.34.0/24, 10.20.35.0/24, -18.5dBm, 5min])\n")
    out = _tidy(text)
    for lit in ("10.20.30.0/24", "10.20.35.0/24", "-18.5dBm", "5min"):
        assert lit in out


def test_subtraction_of_units_keeps_meaning() -> None:
    # "x -3dB" is a subtraction; "x = -3dB" a negative value. Both must keep their meaning.
    _tidy("edition 2027\na = 3dB\nb=a -3dB\nc = [ -3dB ]\nd = a-3dB\n")


def test_edition_line_stays_first() -> None:
    out = _tidy("edition 2027\nx=1\n")
    assert out.splitlines()[0] == "edition 2027"


def test_edition_after_comment_stays() -> None:
    out = _tidy("# head comment\nedition 2027\nx=1\n")
    lines = out.splitlines()
    assert lines[0] == "# head comment"
    assert lines[1] == "edition 2027"


def test_comments_survive() -> None:
    out = _tidy("edition 2027\n# top comment\nx=1  # after x\ndef f() -> None:\n    # inside f\n    pass\n")
    for c in ("# top comment", "# after x", "# inside f"):
        assert c in out


def test_text_inside_strings_untouched() -> None:
    out = _tidy("edition 2027\ns = \"10.0.0.1/24 is x\"\nt = 'aa:bb  5min'\n")
    assert '"10.0.0.1/24 is x"' in out
    assert '"aa:bb  5min"' in out


DEVS = 'devs: list[Device] = [Device(name="r1", ip=192.0.2.1, platform="iosxe")]\nd = devs[0]\n'
OK = "def ok() -> bool:\n    return True\n"

# (header, body lines, code needed before)
HEADERS = [
    ("for d in devs where d.name == 'r1' parallel 4:", ["print( d )"], ""),
    ("for d in devs where d.name == \"r1\"   parallel 4:", ["print( d )"], ""),
    ("retry 3 every 5s:", ["print( 'a' )"], ""),
    ("retry 3:", ["print( 'a' )"], ""),
    ('only between time"02:00" and time"04:00" WAT:', ["print( 'w' )"], ""),
    ("every 5min:", ["print( 'tick' )", "break"], ""),
    ('on syslog from devs matching "UPDOWN" as e:', ["print( e )"], ""),
    ("on trap from 192.0.2.1:", ["print( 'trap' )"], ""),
]


@pytest.mark.parametrize("header, body, pre", HEADERS)
def test_new_statement_header_kept_body_tidied(header: str, body: list[str], pre: str) -> None:
    text = "edition 2027\n" + DEVS + OK + pre + header + "\n" + "".join(f"    {b}\n" for b in body)
    out = _tidy(text)
    lines = [ln.strip() for ln in out.splitlines()]
    assert header in lines, out
    assert "print( " not in out, out  # the body is tidied
    assert "'a'" not in out and "'w'" not in out


@pytest.mark.parametrize("line", [
    "wait until ok() timeout 2min",
    "wait until ok()   timeout 2s every 50ms",
    "watch x every 1s for 5min",
])
def test_one_line_statement_kept(line: str) -> None:
    text = "edition 2027\n" + OK + "x = 1\n" + line + "\n"
    out = _tidy(text)
    assert line in out.splitlines(), out


def test_alert_header_kept_inside_every() -> None:
    text = "edition 2027\n" + DEVS + code("""\
        every 1s:
            for d in devs parallel 2:
                alert when d.name=="r1" for 3min per d as a:
                    print( a.raised )
            break
        """)
    out = _tidy(text)
    assert 'alert when d.name=="r1" for 3min per d as a:' in [ln.strip() for ln in out.splitlines()], out
    assert "print(a.raised)" in out


def test_alert_line_number_moves_with_blank_lines() -> None:
    # Black adds two blank lines after a function: the alert moves down. The guarantee allows it.
    text = "edition 2027\ndef f() -> None:\n    pass\nx = 3\nevery 1s:\n    alert when x > 2 for 0s as a:\n        print(a.raised)\n    break\n"
    out = _tidy(text)
    assert "    alert when x > 2 for 0s as a:" in out


def test_on_block_line_number_moves_with_blank_lines() -> None:
    text = "edition 2027\ndef f() -> None:\n    pass\non trap from 192.0.2.1 as t:\n    print( t )\n"
    out = _tidy(text)
    assert "on trap from 192.0.2.1 as t:" in out
    assert "print(t)" in out


CHANGE = code("""\
    change on d revert_after 5min:
        apply:
            interface Gi1/0/1
             description  link to 'core'   x=1
             ip address 10.0.0.1   255.255.255.0
            ! a device comment
        rollback:
            interface Gi1/0/1
             no ip address
        verify:
            "up"  in show('ip interface brief')
            1==1
    """)


def test_change_block_untouched() -> None:
    text = "edition 2027\n" + DEVS + "x=1\n" + CHANGE + "y=2\n"
    out = _tidy(text)
    assert CHANGE in out, out
    assert "x = 1" in out and "y = 2" in out


def test_change_block_shifted_as_whole() -> None:
    inner = "".join(("  " + ln if ln else ln) + "\n" for ln in CHANGE.splitlines())
    text = "edition 2027\n" + DEVS + "if True:\n  x=1\n" + inner
    out = _tidy(text)
    # Black uses 4 spaces: the block moves as a whole, each line keeps its place against the others.
    shifted = "".join(("    " + ln if ln else ln) + "\n" for ln in CHANGE.splitlines())
    assert shifted in out, out
    assert "ip address 10.0.0.1   255.255.255.0" in out


def test_change_in_function_untouched() -> None:
    text = "edition 2027\n" + DEVS + "def go() -> None:\n" + "".join(
        ("    " + ln if ln else ln) + "\n" for ln in CHANGE.splitlines()) + "go()\n"
    out = _tidy(text)
    assert "description  link to 'core'   x=1" in out
    assert "\"up\"  in show('ip interface brief')" in out


RULE = code("""\
    rule "name" for d where d.role == "x":
        "hostname"   in d.config
        'ntp server' in d.config
    """)


def test_rule_block_untouched() -> None:
    text = "edition 2027\nx=1\n" + RULE + "y=2\n"
    out = _tidy(text)
    assert RULE in out, out


RICH = "edition 2027\n# a program with everything\n" + DEVS + OK + code("""\
    x:int=1
    net = 10.20.30.0/24
    mac=aa:bb:cc:dd:ee:ff
    p = -18.5dBm
    def helper( a:int ) -> int:
        '''   A docstring
              with odd   spacing.   '''
        return a+1
    for d in devs where d.name == "r1" parallel 4:
        print( d )
    wait until ok() timeout 2min
    retry 3 every 5s:
        print('a')
    only between time"02:00" and time"04:00" WAT:
        print("w")
    every 5min:
        alert when x > 2 for 3min as a:
            print(a.raised)
        break
    watch x every 1s for 5min
    on syslog from devs matching "UPDOWN" as e:
        print(e)
    """) + CHANGE + RULE


@pytest.mark.parametrize("text", [
    # a comment at the end of a header
    "edition 2027\nretry 3 every 5s:  # three tries\n    print( 'a' )\n",
    # new statements nested in a function and in an else branch
    "edition 2027\n" + OK + "def go( n:int ) -> None:\n  if n>1:\n    retry 2 every 1s:\n      print( n )\n"
    "  else:\n    wait until ok() timeout 2s\n    for i in [1,2] where i>1:\n      print( i )\ngo(2)\n",
    # a text of several lines with device text and literal-like words
    'edition 2027\ncfg = """\ninterface Gi1\n ip address 10.0.0.1   255.255.255.0\n  5min  x\n"""\nprint( cfg )\n',
    # literals in a dict, a lambda, a slice and a comparison
    "edition 2027\nm = {10.0.0.1:'a',10.0.0.2 : 'b'}\nf = lambda x: x+3dB\nok = 10.0.0.1 in 10.0.0.0/8\n",
    # a subtraction written without spaces after a bracket
    "edition 2027\na = 3dB\nb = (a)-3dB\nc = [a][0] -3dB\n",
    # a change block with a blank line and a comment inside
    "edition 2027\n" + DEVS + "change on d:\n    apply:\n        interface Gi1\n\n         shutdown   # dev note\n"
    "    rollback:\n        interface Gi1\n         no shutdown\n",
    # a magic trailing comma
    "edition 2027\nxs = [\n    10.0.0.1,\n]\n",
])
def test_harder_cases_guarantee(text: str) -> None:
    _tidy(text)


def test_header_comment_kept() -> None:
    out = _tidy("edition 2027\nretry 3 every 5s:  # three tries\n    print( 'a' )\n")
    assert "retry 3 every 5s:  # three tries" in out


def test_multiline_text_untouched() -> None:
    text = 'edition 2027\ncfg = """\ninterface Gi1\n ip address 10.0.0.1   255.255.255.0\n  5min  x\n"""\n'
    assert _tidy(text) == text


def test_change_blank_line_and_comment_kept() -> None:
    block = ("change on d:\n    apply:\n        interface Gi1\n\n         shutdown   # dev note\n"
             "    rollback:\n        interface Gi1\n         no shutdown\n")
    out = _tidy("edition 2027\n" + DEVS + block)
    assert block in out, out


def test_rich_program_guarantee_and_idempotence() -> None:
    out = _tidy(RICH)
    assert "def helper(a: int) -> int:" in out


def test_crlf_text_is_handled() -> None:
    out = fmt.tidy(P, RICH.replace("\n", "\r\n"))
    _same_program(RICH, out.replace("\r\n", "\n"))


@pytest.mark.parametrize("bad", [
    "edition 2027\nx = (1,\n",
    "edition 2027\ndef f(:\n    pass\n",
    "edition 2027\nd = 5parsecs\n",
    "edition 2027\n" + DEVS + "change on d:\n    apply:\n        interface Gi1\n",
    "edition 9999\nx = 1\n",
])
def test_bad_file_raises_and_is_not_written(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ERRORS):  # our own check that the sample is bad
        ast.parse(source_of(P, bad, "2027").text)
    with pytest.raises(ERRORS):
        fmt.tidy(P, bad)
    f = tmp_path / "bad.bogo"
    f.write_bytes(bad.encode("utf-8"))
    with pytest.raises(ERRORS):
        fmt.tidy_file(f)
    assert f.read_bytes() == bad.encode("utf-8")
    with pytest.raises(ERRORS):
        fmt.tidy_file(f, check=True)
    assert f.read_bytes() == bad.encode("utf-8")


def test_notsafe_is_runtime_error() -> None:
    assert issubclass(fmt.NotSafe, RuntimeError)


def test_tidy_file_changes_and_reports(tmp_path: Path) -> None:
    f = tmp_path / "a.bogo"
    f.write_text("edition 2027\nx:int=1\n", encoding="utf-8")
    assert fmt.tidy_file(f) is True
    assert f.read_text(encoding="utf-8") == "edition 2027\nx: int = 1\n"
    assert fmt.tidy_file(f) is False
    assert fmt.tidy_file(f, check=True) is False


def test_tidy_file_check_writes_nothing(tmp_path: Path) -> None:
    f = tmp_path / "a.bogo"
    raw = b"edition 2027\nx:int=1\n"
    f.write_bytes(raw)
    mtime = f.stat().st_mtime_ns
    assert fmt.tidy_file(f, check=True) is True
    assert f.read_bytes() == raw
    assert f.stat().st_mtime_ns == mtime


def test_tidy_file_keeps_crlf(tmp_path: Path) -> None:
    f = tmp_path / "a.bogo"
    f.write_bytes(b"edition 2027\r\nx:int=1\r\ndef f() -> None:\r\n    pass\r\n")
    assert fmt.tidy_file(f) is True
    raw = f.read_bytes()
    assert b"x: int = 1\r\n" in raw
    assert raw.count(b"\n") == raw.count(b"\r\n"), raw
    assert fmt.tidy_file(f) is False


def test_tidy_file_keeps_bom(tmp_path: Path) -> None:
    f = tmp_path / "a.bogo"
    f.write_bytes(b"\xef\xbb\xbfedition 2027\nx:int=1\n")
    assert fmt.tidy_file(f) is True
    raw = f.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbfedition 2027\n"), raw
    assert raw.count(b"\xef\xbb\xbf") == 1
    assert b"x: int = 1\n" in raw


def test_tidy_file_change_block_bytes(tmp_path: Path) -> None:
    f = tmp_path / "a.bogo"
    text = "edition 2027\n" + DEVS + "x=1\n" + CHANGE
    f.write_text(text, encoding="utf-8")
    fmt.tidy_file(f)
    assert CHANGE in f.read_text(encoding="utf-8")


# =============================================================================================
# 2. bogo shell
# =============================================================================================

NAMES = {"ping", "show"}


def test_translate_rewrites_literals() -> None:
    out = shell.translate("x = 10.0.0.1", NAMES)
    assert out is not None and 'IP("10.0.0.1")' in out
    out = shell.translate("t = 5min", NAMES)
    assert out is not None and 'Duration(5, "min")' in out


def test_translate_brackets_left_out() -> None:
    out = shell.translate("ping 10.0.0.1", NAMES)
    assert out is not None and out.strip() == 'ping(IP("10.0.0.1"))'
    out = shell.translate('show d, "show version"', NAMES)
    assert out is not None and out.strip() == 'show(d, "show version")'


@pytest.mark.parametrize("line", ["ping(x)", "ping - 1", "ping = 3", "ping", "show", "ping.count", "ping, show"])
def test_translate_valid_python_untouched(line: str) -> None:
    out = shell.translate(line, NAMES)
    assert out is not None and out.strip() == line


def test_translate_unknown_name_not_wrapped() -> None:
    try:
        out = shell.translate("foo x", NAMES)
    except (ValueError, SyntaxError):
        return  # refusing it is fine; wrapping it is not
    assert out is None or "foo(x)" not in out


@pytest.mark.parametrize("src", ["for i in range(3):", "x = (1,", "if True:\n    x = 1", 's = """abc'])
def test_translate_needs_more_lines(src: str) -> None:
    assert shell.translate(src, NAMES) is None


def test_translate_complete_block() -> None:
    out = shell.translate("for i in range(3):\n    print(i)\n", NAMES)
    assert out is not None and "print(i)" in out


@pytest.mark.parametrize("src", [
    "change on d:",
    "change on d revert_after 5min:",
    "if True:\n    change on d:\n",
    "for d in devs:\n    change on d:\n        apply:\n            interface Gi1\n        rollback:\n            no interface Gi1\n\n",
])
def test_translate_refuses_change(src: str) -> None:
    with pytest.raises(ValueError) as e:
        shell.translate(src, NAMES)
    assert str(e.value) == shell.NO_CHANGE


def test_no_change_is_a_sentence() -> None:
    assert isinstance(shell.NO_CHANGE, str) and shell.NO_CHANGE.strip().endswith(".")
    assert "change" in shell.NO_CHANGE.lower()


def test_translate_unknown_unit() -> None:
    with pytest.raises(ValueError):
        shell.translate("d = 5parsecs", NAMES)


@pytest.fixture
def sh() -> Iterator[shell.Shell]:
    hook = sys.displayhook
    try:
        yield shell.Shell()
    finally:
        sys.displayhook = hook


def _push(s: shell.Shell, *lines: str) -> bool:
    more = False
    for line in lines:
        more = s.push(line)
    return more


def test_shell_net_and_attribute(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    assert _push(sh, "x = 10.0.0.0/24") is False
    assert capsys.readouterr().out == ""  # an assignment prints nothing
    _push(sh, "x.size")
    assert capsys.readouterr().out.strip() == "256"
    assert sh.locals["_"] == 256


def test_shell_untyped_assignment(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "y = 5", "y + 1")
    cap = capsys.readouterr()
    assert cap.out.strip() == "6" and cap.err == ""
    assert sh.locals["_"] == 6


def test_shell_units(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "a = 3dB", "-20dBm + a")
    assert capsys.readouterr().out.strip() == "-17dBm"
    _push(sh, "-20dBm + 3dB")
    assert capsys.readouterr().out.strip() == "-17dBm"


def test_shell_multi_line_block(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    assert sh.push("for i in range(3):") is True
    assert sh.push("    print(i * 10)") is True
    assert sh.push("") is False
    assert capsys.readouterr().out.split() == ["0", "10", "20"]


def test_shell_refuses_change(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "d = 1")
    capsys.readouterr()
    assert sh.push("change on d:") is False
    cap = capsys.readouterr()
    assert shell.NO_CHANGE in cap.err
    assert cap.out == ""
    # the shell goes on after the refusal
    _push(sh, "d + 1")
    assert capsys.readouterr().out.strip() == "2"


def test_shell_refuses_change_inside_block(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "ran = []", "if True:", "    ran.append(1)", "    change on d:")
    lines = ["        apply:", "            interface Gi1", "        rollback:", "            no interface Gi1", ""]
    for ln in lines:
        sh.push(ln)
    cap = capsys.readouterr()
    assert shell.NO_CHANGE in cap.err
    _push(sh, "ran")
    assert capsys.readouterr().out.strip() == "[]"  # nothing of the block ran


@pytest.mark.parametrize("word", ["exit", "quit", "exit()", "quit()"])
def test_shell_exit(sh: shell.Shell, word: str) -> None:
    with pytest.raises(SystemExit):
        sh.push(word)


def test_shell_none_prints_nothing(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "None", "x = None", "x")
    assert capsys.readouterr().out == ""


def test_shell_error_goes_to_stderr(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    assert sh.push("1 / 0") is False
    cap = capsys.readouterr()
    assert "ZeroDivisionError" in cap.err and cap.out == ""
    assert sh.push("d = 5parsecs") is False
    cap = capsys.readouterr()
    assert "parsecs" in cap.err and cap.out == ""
    assert "d" not in sh.locals


def test_shell_rows_shown_as_table(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "from dataclasses import dataclass", "@dataclass", "class Port:",
          "    port_name: str", "    speed_mbps: int", "")
    capsys.readouterr()
    _push(sh, 'rows = [Port("Gi1", 1000), Port("Gi2", 100)]', "rows")
    out = capsys.readouterr().out
    assert "port_name" in out and "speed_mbps" in out and "Gi2" in out
    assert "Port(" not in out


def test_shell_retry_statement(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "retry 2 every 0s:", '    print("done once")', "")
    cap = capsys.readouterr()
    assert cap.out.split("\n").count("done once") == 1, cap


def test_shell_for_where(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "for x in [1, 2, 3] where x > 1:", "    print(x)", "")
    assert capsys.readouterr().out.split() == ["2", "3"]


def test_shell_builtins_loaded(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    # every built-in name is there, with no import
    _push(sh, "IP", "Device")
    cap = capsys.readouterr()
    assert cap.err == "", cap.err
    _push(sh, 'now "UTC"')  # brackets left out on a real built-in
    cap = capsys.readouterr()
    assert "UTC" in cap.out and cap.err == "", cap


def test_shell_last_result_kept(sh: shell.Shell, capsys: pytest.CaptureFixture[str]) -> None:
    _push(sh, "10.0.0.0/24", "_.size")
    assert capsys.readouterr().out.split() == ["10.0.0.0/24", "256"]


def test_shell_as_module_on_stdin() -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([sys.executable, "-m", "bogolang.shell"],
                       input="x = 10.0.0.0/24\nx.size\nchange on d:\n", env=env, capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    assert "256" in p.stdout, p.stdout + p.stderr
    assert shell.NO_CHANGE in p.stderr
    assert p.returncode == 0, p.stderr


# =============================================================================================
# 3. bogo test
# =============================================================================================

NOW = "2027-01-15T10:00:00+01:00"


def _bogo(cwd: Path, home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """cli.main(["test", ...]) in its own process, so that its output and any child's are caught."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOGOLANG_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-c", "import sys\nfrom bogolang import cli\nsys.exit(cli.main(sys.argv[1:]))", "test", *args],
        cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)


TEST_A = code("""\
    edition 2027
    from os.path import join as test_join


    class Helpers:
        @staticmethod
        def helper() -> int:
            return 2


    class TestA:
        shared: list[int] = []

        def test_first(self) -> None:
            assert Helpers.helper() == 2

        def test_fails(self) -> None:
            x: int = 1
            assert x == 2, "x is not two"

        def test_now(self) -> None:
            t = now("UTC")
            assert t.date == "2027-01-15" and t.hour == 9, str(t)

        def test_confirm(self) -> None:
            assert confirm("go on?")

        def test_mail_and_webhook(self) -> None:
            mail("ops@example.com", "subject", "body")
            webhook("hook1", "a text")

        def test_shared_one(self) -> None:
            TestA.shared.append(1)

        def test_shared_two(self) -> None:
            assert Helpers.helper() + len(TestA.shared) >= 2

        # TestA is the start class of test_a.bogo: bogo test must not call its main. It takes
        # the place of the old `if __name__ == "__main__":` block at the top of the file.
        @staticmethod
        def main(args: list[str]) -> None:
            print("MAIN-BLOCK-RAN")
            raise RuntimeError("main block ran")
    """)

TEST_B = code("""\
    edition 2027


    class TestB:
        def test_bad_type(self) -> None:
            x: int = "a"
    """)

TEST_C = code("""\
    edition 2027


    class TestC:
        def test_ping(self) -> None:
            ping(10.0.0.1)

        def test_tcping(self) -> None:
            tcping(10.0.0.1, 22)

        def test_trace(self) -> None:
            trace(10.0.0.1)

        def test_resolve(self) -> None:
            resolve("example.com")

        def test_scan(self) -> None:
            scan(10.0.0.0/30)
    """)

TEST_D = code("""\
    edition 2027


    class TestD:
        def test_syntax(self -> None:
            pass
    """)

TEST_E = code("""\
    edition 2027


    class TestE:
        d: Device = Device(name="R1", ip=10.20.30.101, platform="iosxe")

        def test_show_saved(self) -> None:
            with ssh(TestE.d) as s:
                out = s.show("version")
            assert "Cisco IOS XE" in out.text

        def test_show_missing(self) -> None:
            with ssh(TestE.d) as s:
                s.show("clock detail")

        def test_change_is_dry(self) -> None:
            change on TestE.d:
                apply:
                    interface Gi1
                     description test
                rollback:
                    default interface Gi1
                verify:
                    1 == 1
    """)


@pytest.fixture(scope="module")
def proj(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, subprocess.CompletedProcess[str]]:
    """One project, run once with --now: most points of the contract are read from this run."""
    base = tmp_path_factory.mktemp("proj")
    home = base / "home"
    project.new(base, "demo")
    root = base / "demo"
    for name, text in (("test_a", TEST_A), ("test_b", TEST_B), ("test_c", TEST_C), ("test_d", TEST_D),
                       ("test_e", TEST_E)):
        (root / "tests" / f"{name}.bogo").write_text(text, encoding="utf-8")
    (root / "tests" / "helpers.bogo").write_text(
        "edition 2027\n\n\nclass TestHelpers:\n    def test_not_a_test_file(self) -> None:\n"
        "        raise RuntimeError('ran')\n", encoding="utf-8")
    saved = root / "tests" / "replay" / "R1"
    saved.mkdir(parents=True)
    (saved / f"{_slug('show version')}.txt").write_text("Cisco IOS XE Software, Version 17.9.4\n", encoding="utf-8")
    (saved / f"{_slug('show running-config')}.txt").write_text("hostname R1\n!\nend\n", encoding="utf-8")
    return root, _bogo(root, home, "--now", NOW)


def _block(out: str, file: str) -> list[str]:
    """The lines of one file's section of the output, from its name line to the next file line."""
    lines = out.splitlines()
    assert file in [ln.strip() for ln in lines], out
    i = [ln.strip() for ln in lines].index(file)
    rest = []
    for ln in lines[i + 1:]:
        if re.fullmatch(r"\S.*\.bogo", ln.strip()) and not ln.startswith(" "):
            break
        rest.append(ln)
    return rest


def _results(block: list[str]) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for ln in block if (m := re.fullmatch(r"  (passed|FAILED)  (\S+)", ln))]


def _detail(block: list[str], name: str) -> str:
    """The indented lines under a FAILED line."""
    i = block.index(f"  FAILED  {name}")
    out = []
    for ln in block[i + 1:]:
        if re.fullmatch(r"  (passed|FAILED)  \S+", ln):
            break
        out.append(ln)
    return "\n".join(out)


def test_run_exit_code_and_totals(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = proj
    assert p.returncode == 1, p.stdout + p.stderr
    last = p.stdout.strip().splitlines()[-1]
    # passed: first, now, confirm, mail_and_webhook, shared_one, shared_two, show_saved, change_is_dry = 8
    # failed: fails, test_b, 5 contacts, test_d, show_missing = 9
    assert last == "8 passed, 9 failed", p.stdout + p.stderr


def test_run_order_and_lines_of_file_a(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = proj
    got = _results(_block(p.stdout, "tests/test_a.bogo"))
    assert got == [("passed", "TestA.test_first"), ("FAILED", "TestA.test_fails"), ("passed", "TestA.test_now"),
                   ("passed", "TestA.test_confirm"), ("passed", "TestA.test_mail_and_webhook"),
                   ("passed", "TestA.test_shared_one"), ("passed", "TestA.test_shared_two")], p.stdout


def test_run_failure_detail(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = proj
    detail = _detail(_block(p.stdout, "tests/test_a.bogo"), "TestA.test_fails")
    line_no = TEST_A.splitlines().index('        assert x == 2, "x is not two"') + 1
    assert re.search(rf"test_a\.bogo:{line_no}: +assert x == 2, \"x is not two\"", detail), detail
    assert "AssertionError: x is not two" in detail
    assert all(ln.startswith(" ") for ln in detail.splitlines()), detail
    assert ".py:" not in detail, "a generated or engine file is shown"


def test_run_main_block_and_import_and_helper_not_run(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = proj
    assert "MAIN-BLOCK-RAN" not in p.stdout + p.stderr
    assert "test_join" not in p.stdout
    assert not [n for _, n in _results(p.stdout.splitlines()) if "helper" in n.lower() or n.endswith(".main")]
    assert "helpers.bogo" not in p.stdout and "test_not_a_test_file" not in p.stdout


@pytest.mark.parametrize("f, line", [("test_b.bogo", 6), ("test_d.bogo", 5)])
def test_run_check_error_file_not_run(proj: tuple[Path, subprocess.CompletedProcess[str]], f: str, line: int) -> None:
    _, p = proj
    both = p.stdout + p.stderr
    if f == "test_b.bogo":  # the file is not run
        assert ("passed", "TestB.test_bad_type") not in _results(p.stdout.splitlines()), p.stdout
    assert re.search(rf"{re.escape(f)}:{line}\b", both), both  # the error is shown on its line


@pytest.mark.parametrize("f", ["tests/test_b.bogo", "tests/test_d.bogo"])
def test_run_check_error_file_has_its_line(proj: tuple[Path, subprocess.CompletedProcess[str]], f: str) -> None:
    # "Output on stdout, for each file: a line with the file path relative to the project root"
    _, p = proj
    assert f in [ln.strip() for ln in p.stdout.splitlines()], p.stdout


def test_run_contacts_nothing(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = proj
    block = _block(p.stdout, "tests/test_c.bogo")
    names = ["TestC.test_ping", "TestC.test_tcping", "TestC.test_trace", "TestC.test_resolve", "TestC.test_scan"]
    assert _results(block) == [("FAILED", n) for n in names], p.stdout
    for n in names:
        # DESIGN.md 42: these commands answer from saved outputs too; with none saved, the test fails
        assert "no saved answer" in _detail(block, n).lower(), (n, _detail(block, n))


def test_run_replay_and_dry_change(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = proj
    block = _block(p.stdout, "tests/test_e.bogo")
    assert _results(block) == [("passed", "TestE.test_show_saved"), ("FAILED", "TestE.test_show_missing"),
                               ("passed", "TestE.test_change_is_dry")], p.stdout
    assert "show clock detail" in _detail(block, "TestE.test_show_missing")


def test_run_nothing_written_in_project(proj: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    root, _ = proj
    assert not (root / "backups").exists() and not (root / "tests" / "backups").exists()


def test_run_k_filter_with_file(proj: tuple[Path, subprocess.CompletedProcess[str]], tmp_path: Path) -> None:
    root, _ = proj
    p = _bogo(root, tmp_path / "home", "tests/test_a.bogo", "-k", "shared", "--now", NOW)
    assert p.returncode == 0, p.stdout + p.stderr
    assert _results(p.stdout.splitlines()) == [("passed", "TestA.test_shared_one"), ("passed", "TestA.test_shared_two")]
    assert p.stdout.strip().splitlines()[-1] == "2 passed, 0 failed"


def test_run_without_now_the_time_is_real(proj: tuple[Path, subprocess.CompletedProcess[str]], tmp_path: Path) -> None:
    root, _ = proj
    p = _bogo(root, tmp_path / "home", "tests/test_a.bogo", "-k", "now")
    assert ("FAILED", "TestA.test_now") in _results(p.stdout.splitlines()), p.stdout  # 2027-01-15 is not today
    assert p.returncode == 1


@pytest.mark.parametrize("bad", ["yesterday", "2027-13-45T10:00", "10:00"])
def test_bad_now_refused(proj: tuple[Path, subprocess.CompletedProcess[str]], tmp_path: Path, bad: str) -> None:
    root, _ = proj
    p = _bogo(root, tmp_path / "home", "--now", bad)
    assert p.returncode == 2, p.stdout + p.stderr
    assert not _results(p.stdout.splitlines())
    assert "passed" not in p.stdout


def test_file_outside_project(tmp_path: Path) -> None:
    (tmp_path / "t.bogo").write_text(code("""\
        edition 2027


        class TestNet:
            def test_net(self) -> None:
                n = 10.0.0.0/24
                assert n.size == 256
        """), encoding="utf-8")
    p = _bogo(tmp_path, tmp_path / "home", "t.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert ("passed", "TestNet.test_net") in _results(p.stdout.splitlines())
    assert p.stdout.strip().splitlines()[-1] == "1 passed, 0 failed"


def test_no_file_outside_project_refused(tmp_path: Path) -> None:
    p = _bogo(tmp_path, tmp_path / "home")
    assert p.returncode != 0
    assert p.stderr.strip() or p.stdout.strip()


def test_no_test_function(tmp_path: Path) -> None:
    (tmp_path / "t.bogo").write_text("edition 2027\n\n\nclass Tools:\n    @staticmethod\n    def helper() -> None:\n        pass\n", encoding="utf-8")
    p = _bogo(tmp_path, tmp_path / "home", "t.bogo")
    assert p.returncode != 0
    msg = (p.stdout + p.stderr).strip()
    assert msg and msg.endswith(".") or "." in msg, msg


def test_error_in_non_test_file_runs_no_test(tmp_path: Path) -> None:
    project.new(tmp_path, "demo")
    root = tmp_path / "demo"
    (root / "main.bogo").write_text(in_main('x: int = "a"\n'), encoding="utf-8")
    (root / "tests" / "test_ok.bogo").write_text(
        "edition 2027\n\n\nclass TestOk:\n    def test_ok(self) -> None:\n        assert True\n", encoding="utf-8")
    p = _bogo(root, tmp_path / "home")
    assert p.returncode != 0, p.stdout + p.stderr
    assert not _results(p.stdout.splitlines()), p.stdout


def test_relative_path_from_subfolder(tmp_path: Path) -> None:
    project.new(tmp_path, "demo")
    root = tmp_path / "demo"
    (root / "tests" / "test_ok.bogo").write_text(
        "edition 2027\n\n\nclass TestOk:\n    def test_ok(self) -> None:\n        assert True\n", encoding="utf-8")
    p = _bogo(root / "tests", tmp_path / "home")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "tests/test_ok.bogo" in [ln.strip() for ln in p.stdout.splitlines()], p.stdout
    assert p.stdout.strip().splitlines()[-1] == "1 passed, 0 failed"
