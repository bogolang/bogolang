"""Independent tests of DESIGN.md 87.20, written from 78.3 and docs/reach.md before the code path.

A Linux whose ICMP socket is closed to the user, and whose system `ping` cannot run either. The
program must stop with the sentence of 78.3, in the form of every other run error: the lines of
the .bogo file, then the error. No line of Python's own files. Nothing is sent: the child process
gets stand-ins for the socket test and for the system `ping`, which refuses as in 78.3.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from conftest import PROJECT, in_main, make_build, show

STANDIN = '''\
import subprocess
import sys

from bogolang import _exec, icmp

icmp.available = lambda: False  # the ping setting of the system is closed


def refused(cmd, **kw):
    assert cmd[0] == "ping", cmd  # nothing else may be started, and nothing is sent
    return subprocess.CompletedProcess(cmd, 2, b"", b"ping: socket: Operation not permitted")


subprocess.run = refused
_exec.main(sys.argv[1:])
'''

SAID = ("RuntimeError: the system tool 'ping' could not run here (it ended with code 2: ping: socket: "
        "Operation not permitted). No packet was sent, so nothing is known about the target. On Linux, "
        "open the ping setting of the system: see the page install.")
NOTE = "bogo: this system does not allow Bogolang's own ping to this user"


def _run(tmp_path: Path, program: str) -> subprocess.CompletedProcess[str]:
    b = make_build(tmp_path, {"main.bogo": program})
    assert b.ok, show(b)
    (tmp_path / "standin.py").write_text(STANDIN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY")}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    src = tmp_path / "src"
    return subprocess.run([sys.executable, str(tmp_path / "standin.py"), str(src), str(tmp_path / "gen"),
                           str(src / "main.bogo")], cwd=tmp_path, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def _files(err: str) -> list[str]:
    return [line.strip() for line in err.splitlines() if line.strip().startswith("File ")]


def test_ping_that_cannot_run_is_a_plain_run_error(tmp_path: Path) -> None:
    r = _run(tmp_path, in_main('print("before")\nr: PingResult = ping(192.0.2.10, count=1)\nprint("never")\n'))
    assert r.returncode == 1, r.stderr
    assert r.stdout == "before\n"
    err = r.stderr.splitlines()
    assert err[:2] == [NOTE + ", so the ping command of the system is used.",  # the block of docs/reach.md
                       '      To allow it, an administrator runs once: sudo sysctl -w net.ipv4.ping_group_range="0 2147483647"']
    assert err[2] == "Traceback (most recent call last):"
    assert _files(r.stderr) == ['File "' + str(tmp_path / "src" / "main.bogo") + '", line 6, in main']
    assert err[-1] == SAID
    assert "concurrent" not in r.stderr and "futures" not in r.stderr and "thread.py" not in r.stderr


def test_ping_all_and_scan_say_the_same(tmp_path: Path) -> None:
    for i, line in enumerate(("got: list[PingResult] = ping_all([192.0.2.10, 192.0.2.11], count=1)",
                              "up: list[IP] = scan(192.0.2.0/30)")):
        r = _run(tmp_path / str(i), in_main(line + "\n"))
        assert r.returncode == 1, r.stderr
        assert _files(r.stderr) == ['File "' + str(tmp_path / str(i) / "src" / "main.bogo") + '", line 5, in main']
        assert r.stderr.splitlines()[-1] == SAID


def test_the_same_form_as_a_wrong_input_of_ping(tmp_path: Path) -> None:
    """The form of every run error of a built-in: here a count of zero, refused before any packet."""
    r = _run(tmp_path, in_main("r: PingResult = ping(192.0.2.10, count=0)\n"))
    assert r.returncode == 1
    assert r.stderr.splitlines()[0] == "Traceback (most recent call last):"
    assert _files(r.stderr) == ['File "' + str(tmp_path / "src" / "main.bogo") + '", line 5, in main']
    assert r.stderr.splitlines()[-1] == "ValueError: count must be 1 or more, got 0."


def test_a_fault_of_the_program_keeps_its_traceback(tmp_path: Path) -> None:
    """A KeyError of the engineer's own code, also inside a pool of threads of their own, is shown as before."""
    top = ("from concurrent.futures import ThreadPoolExecutor\n"
           "class Table:\n"
           "    @staticmethod\n"
           "    def get(k: str) -> int:\n"
           "        d: dict[str, int] = {}\n"
           "        return d[k]\n")
    r = _run(tmp_path, in_main("with ThreadPoolExecutor(2) as pool:\n"
                               '    got: list[int] = list(pool.map(Table.get, ["vlan"]))\n', top=top))
    assert r.returncode == 1
    files = _files(r.stderr)
    assert files[0].endswith("line 12, in main") and files[-1].endswith("line 7, in get")
    assert any("concurrent" in f for f in files)  # Python's lines between the two stay, as today
    assert r.stderr.splitlines()[-1] == "KeyError: 'vlan'"
