"""Independent tests of DESIGN.md 87.21, written from the wanted behaviour before the cure.

An error in `bogo shell` is shown as a run shows it (`_exec.main`): the header, the user's own
lines (typed in the shell, file "<shell>", or of a file the user imported), then the error line,
with a Bogolang error class named without its module. No line of the inside of Bogolang, none of
Python's pool of threads, and no chained part, since a run shows none. A syntax error keeps its
form, and the shell goes on after an error.

Each shell gets its input from a pipe that ends, a timeout, and on a timeout every process it
started is killed. Nothing is sent: the child gets stand-ins for the socket test and for the
system `ping` (as tests/test_ping_cannot_run_independent.py), which refuse as in DESIGN.md 78.3.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from conftest import PROJECT

PACKAGE = PROJECT / "bogolang"

STANDIN = '''\
import subprocess

from bogolang import icmp, shell

icmp.available = lambda: False  # the ping setting of the system is closed


def refused(cmd, **kw):
    assert cmd[0] == "ping", cmd  # nothing else may be started, and nothing is sent
    return subprocess.CompletedProcess(cmd, 2, b"", b"ping: socket: Operation not permitted")


subprocess.run = refused
shell.main()
'''

SAID = ("RuntimeError: the system tool 'ping' could not run here (it ended with code 2: ping: socket: "
        "Operation not permitted). No packet was sent, so nothing is known about the target. On Linux, "
        "open the ping setting of the system: see the page install.")
HEAD = "Traceback (most recent call last):"
TYPED = '  File "<shell>", line 1, in <module>'


def _kill(p: subprocess.Popen[bytes]) -> None:
    """The child and every process it started: on Windows a timeout kills only the launcher."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    p.wait()


def _shell(tmp_path: Path, typed: str) -> str:
    """The shell in a child process, fed through a pipe that ends with exit. Output and errors in one text."""
    (tmp_path / "standin.py").write_text(STANDIN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update(PYTHONPATH=str(PROJECT), PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", NO_COLOR="1",
               BOGOLANG_HOME=str(tmp_path))
    extra: dict[str, object] = {"start_new_session": True} if os.name != "nt" else {}
    p = subprocess.Popen([sys.executable, str(tmp_path / "standin.py")], cwd=tmp_path, env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         **extra)  # type: ignore[call-overload]
    try:
        out, _ = p.communicate((typed + "\nexit\n").encode("utf-8"), timeout=60)
    except subprocess.TimeoutExpired:
        _kill(p)
        raise AssertionError("the shell did not end in 60 s") from None
    return out.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _block(out: str) -> list[str]:
    """The lines from the first header to the first line that is not part of a traceback: the error."""
    lines = [re.sub(r"^((>>>|\.\.\.) )+", "", line) for line in out.split("\n")]  # the prompts of a pipe
    while lines and lines[0] != HEAD:
        lines.pop(0)
    assert lines, out
    end = 1
    while lines[end].startswith("  "):
        end += 1
    return lines[:end + 1]


def _no_inside(out: str) -> None:
    for line in out.splitlines():
        assert str(PACKAGE) not in line and "concurrent" not in line, out
        if line.strip().startswith("File "):
            name = line.split('"')[1]
            assert not Path(name).resolve().is_relative_to(PACKAGE.resolve()), out


def test_a_plain_python_error(tmp_path: Path) -> None:
    out = _shell(tmp_path, "1/0")
    assert _block(out) == [HEAD, TYPED, "ZeroDivisionError: division by zero"], out
    _no_inside(out)


def test_a_built_in_that_refuses_its_argument(tmp_path: Path) -> None:
    out = _shell(tmp_path, "ping(192.0.2.1, count=0)")
    assert _block(out) == [HEAD, TYPED, "ValueError: count must be 1 or more, got 0."], out
    _no_inside(out)


def test_the_ping_that_cannot_run(tmp_path: Path) -> None:
    """87.20 in the shell: the sentence of 78.3, with no line of Python's pool."""
    out = _shell(tmp_path, "ping(192.0.2.10, count=1)")
    assert _block(out) == [HEAD, TYPED, SAID], out
    _no_inside(out)


def test_the_same_without_brackets(tmp_path: Path) -> None:
    out = _shell(tmp_path, "ping 192.0.2.10")
    assert _block(out) == [HEAD, TYPED, SAID], out
    _no_inside(out)


def test_an_error_inside_a_function_defined_in_the_shell(tmp_path: Path) -> None:
    out = _shell(tmp_path, "def first(x):\n    return x[5]\n\nfirst([1])")
    assert _block(out) == [HEAD, TYPED, '  File "<shell>", line 2, in first',
                           "IndexError: list index out of range"], out
    _no_inside(out)


def test_an_error_in_an_imported_helper_file(tmp_path: Path) -> None:
    (tmp_path / "helper.py").write_text('def bad() -> int:\n    return {}["k"]\n', encoding="utf-8")
    out = _shell(tmp_path, "import helper\nhelper.bad()")
    block = _block(out)
    assert block[:2] == [HEAD, TYPED] and block[-1] == "KeyError: 'k'", out
    assert block[2] == f'  File "{tmp_path / "helper.py"}", line 2, in bad', out
    _no_inside(out)


def test_a_bogolang_error_class_has_no_module_prefix(tmp_path: Path) -> None:
    out = _shell(tmp_path, 'raise AclError("not certain")')
    assert _block(out) == [HEAD, TYPED, "AclError: not certain"], out
    assert "bogolang." not in out, out


def test_a_chained_error_shows_its_last_part_only_as_a_run(tmp_path: Path) -> None:
    out = _shell(tmp_path, 'try:\n    1/0\nexcept ZeroDivisionError:\n    raise ValueError("second")\n')
    assert _block(out) == [HEAD, '  File "<shell>", line 4, in <module>', "ValueError: second"], out
    assert "During handling" not in out and "ZeroDivisionError" not in out, out
    assert out.count(HEAD) == 1, out


def test_a_syntax_error_keeps_its_form(tmp_path: Path) -> None:
    out = _shell(tmp_path, "x = = 1")
    assert HEAD not in out, out
    assert '  File "<shell>", line 1\n' in out and "SyntaxError: invalid syntax" in out, out
    _no_inside(out)


def test_the_shell_goes_on_after_an_error(tmp_path: Path) -> None:
    out = _shell(tmp_path, '1/0\nping(192.0.2.10, count=1)\nprint("still" + " here")')
    assert out.count(HEAD) == 2 and "\nstill here\n" in out.replace(">>> ", "\n"), out
    _no_inside(out)
