"""Independent tests of DESIGN.md 89.38: a program stopped by Ctrl+C ends with one line on the
error output, `bogo: stopped by Ctrl+C.`, no traceback, and exit code 130. The run record is
still written. A program that catches KeyboardInterrupt itself keeps its own end.

Written from the contract, before the code was read. Every run carries --replay and contacts
nothing: the programs only wait, print or raise."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import PROJECT, in_main

LINE = "bogo: stopped by Ctrl+C."

# A program that says it is running, then waits until it is stopped.
WAITS = in_main("""\
    print("ready", flush=True)
    n: int = 5
    watch n every 1s
""")


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    env["NO_COLOR"] = "1"
    return env


def _write(tmp_path: Path, text: str) -> Path:
    file = tmp_path / "Main.bogo"
    file.write_text(text, encoding="utf-8")
    return file


def _cmd(file: Path) -> list[str]:
    return [sys.executable, "-m", "bogolang", "run", "--replay", "saved", "--record-file", "rec.csv", file.name]


def _stopped_well(code: int, err: str, tmp_path: Path) -> None:
    assert "Traceback" not in err, err
    assert err.rstrip().endswith(LINE), err
    assert err.count(LINE) == 1, err
    assert code == 130, (code, err)
    rec = tmp_path / "rec.csv"
    assert rec.is_file(), "the run record was not written"
    assert rec.read_text(encoding="utf-8").startswith("device,command"), rec.read_text(encoding="utf-8")


def _run(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    file = _write(tmp_path, text)
    return subprocess.run(_cmd(file), cwd=tmp_path, env=_env(), stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300)


def test_main_raises_keyboard_interrupt(tmp_path: Path) -> None:
    r = _run(tmp_path, in_main('print("before")\nraise KeyboardInterrupt'))
    assert r.stdout.startswith("before"), r.stdout
    _stopped_well(r.returncode, r.stderr, tmp_path)


def test_program_that_catches_it_keeps_its_own_end(tmp_path: Path) -> None:
    r = _run(tmp_path, in_main("""\
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt:
            print("caught")
    """))
    assert r.returncode == 0, (r.returncode, r.stderr)
    assert r.stdout.strip() == "caught", r.stdout
    assert LINE not in r.stderr and "Traceback" not in r.stderr, r.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT is the stop of Linux; Windows has its own test")
def test_real_sigint_on_linux(tmp_path: Path) -> None:
    file = _write(tmp_path, WAITS)
    p = subprocess.Popen(_cmd(file), cwd=tmp_path, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                         start_new_session=True)
    try:
        assert p.stdout is not None
        assert p.stdout.readline().strip() == "ready"
        time.sleep(1.5)
        # A key press reaches every process of the terminal's group: bogo run and the run it waits for.
        os.killpg(p.pid, signal.SIGINT)
        out, err = p.communicate(timeout=60)
    finally:
        if p.poll() is None:
            p.kill()
    _stopped_well(p.returncode, err, tmp_path)
    assert "readings" in out, out  # the summary of the watch came first


# On Windows, CTRL_C_EVENT cannot be sent to a new process group: the group starts with Ctrl+C
# disabled. So a small helper runs in a console of its own, with no window. It starts bogo run
# there, waits for "ready", then sends CTRL_C_EVENT to its whole console, as a key press does:
# bogo run and the run both get it. The helper ignores it itself and reports what it saw.
_HELPER = r"""
import ctypes, json, subprocess, sys, time
cmd, out_path = json.loads(sys.argv[1]), sys.argv[2]
k = ctypes.windll.kernel32
# A process started in a new process group passes "Ctrl+C ignored" to all it starts. Turn it
# back on before the run starts, as in a console where a person types: the run inherits it.
k.SetConsoleCtrlHandler(None, False)
# Files, not pipes: a run left behind cannot hold the helper.
with open("out.txt", "w") as out, open("err.txt", "w") as err:
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
ready = False
for _ in range(600):
    if "ready" in open("out.txt", encoding="utf-8", errors="replace").read():
        ready = True
        break
    time.sleep(0.5)
sent = False
if ready:
    time.sleep(1.5)
    k.SetConsoleCtrlHandler(None, True)  # the helper itself lets the key pass
    sent = bool(k.GenerateConsoleCtrlEvent(0, 0))
try:
    code = p.wait(timeout=60)
except subprocess.TimeoutExpired:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    code = "did not end"
read = lambda n: open(n, encoding="utf-8", errors="replace").read()
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({"ready": ready, "sent": sent, "code": code, "out": read("out.txt"), "err": read("err.txt")}, f)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="the console event of Windows")
def test_real_ctrl_c_event_on_windows(tmp_path: Path) -> None:
    import json

    file = _write(tmp_path, WAITS)
    helper = tmp_path / "helper.py"
    helper.write_text(_HELPER, encoding="utf-8")
    result = tmp_path / "result.json"
    # CREATE_NO_WINDOW: a console of its own, with no window, so the test's own console gets nothing.
    h = subprocess.run([sys.executable, str(helper), json.dumps(_cmd(file)), str(result)], cwd=tmp_path,
                       env=_env(), creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
                       capture_output=True, text=True, timeout=300)
    assert result.is_file(), (h.returncode, h.stderr)
    got = json.loads(result.read_text(encoding="utf-8"))
    assert got["ready"], got
    if not got["sent"]:
        pytest.skip("the console event CTRL_C could not be sent in a console of its own on this PC")
    _stopped_well(got["code"], got["err"], tmp_path)
    assert "readings" in got["out"], got["out"]  # the summary of the watch came first
