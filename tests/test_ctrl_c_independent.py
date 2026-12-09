"""Independent tests of DESIGN.md 89.38: a program stopped by Ctrl+C ends with one line on the
error output, `bogo: stopped by Ctrl+C.`, no traceback, and exit code 130. The run record is
still written. A program that catches KeyboardInterrupt itself keeps its own end.

DESIGN.md 90.18 adds: one key press is one stop (a second signal within 0.5 s is dropped), every
command ends a stop with the same line and 130, bogo test waits quietly, bogo pack and bogo
upgrade leave no half-made file. Its table "What is tried, and where" is the list of the tests
below the line of 90.18.

Written from the contract, before the code was read. Every run carries --replay and contacts
nothing: the programs only wait, print or raise."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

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

# A packed file on Linux is two processes: the starter of the packing tool, and the program. The
# program ends with 130 and takes no other signal while it ends (DESIGN.md 90.19). The starter then
# removes its unpack folder; a second signal that finds it at that work ends it by the signal (-2,
# which a shell also shows as 130) and can leave the folder. That part is the packing tool's.
PACKED_STOP = (130, -2)


def _stopped_well(code: int, err: str, tmp_path: Path, codes: tuple[int, ...] = (130,)) -> None:
    assert "Traceback" not in err, err
    assert err.rstrip().endswith(LINE), err
    assert err.count(LINE) == 1, err
    assert code in codes, (code, err)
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


def _console_stop(cwd: Path, cmd: list[str], env: dict[str, str] | None = None) -> dict[str, object]:
    """Run cmd through the helper in cwd and press Ctrl+C after "ready". What the helper saw."""
    import json

    helper = cwd / "helper.py"
    helper.write_text(_HELPER, encoding="utf-8")
    result = cwd / "result.json"
    # CREATE_NO_WINDOW: a console of its own, with no window, so the test's own console gets nothing.
    h = subprocess.run([sys.executable, str(helper), json.dumps(cmd), str(result)], cwd=cwd,
                       env=env or _env(), creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
                       capture_output=True, text=True, timeout=600)
    assert result.is_file(), (h.returncode, h.stderr)
    got: dict[str, object] = json.loads(result.read_text(encoding="utf-8"))
    assert got["ready"], got
    if not got["sent"]:
        pytest.skip("the console event CTRL_C could not be sent in a console of its own on this PC")
    return got


@pytest.mark.skipif(sys.platform != "win32", reason="the console event of Windows")
def test_real_ctrl_c_event_on_windows(tmp_path: Path) -> None:
    file = _write(tmp_path, WAITS)
    got = _console_stop(tmp_path, _cmd(file))
    _stopped_well(got["code"], str(got["err"]), tmp_path)  # type: ignore[arg-type]
    assert "readings" in str(got["out"]), got["out"]  # the summary of the watch came first


# ------------------------------------------------------------------ DESIGN.md 90.18

LINUX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="SIGINT to a process group is the stop of Linux")
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="the console event of Windows")
EXE = ".exe" if sys.platform == "win32" else ""


def _start(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.Popen[str]:
    # A new session, as a terminal makes: a signal to its group reaches every process of it.
    # And the signal at its default, as a terminal gives it: a suite started in the background of a
    # shell runs with SIGINT ignored, and a program started so would never see the stop.
    more: dict[str, Any] = {"preexec_fn": _default_stop} if os.name == "posix" else {}
    return subprocess.Popen(cmd, cwd=cwd, env=env or _env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                            start_new_session=True, **more)


def _default_stop() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def _end(p: subprocess.Popen[str]) -> tuple[str, str]:
    try:
        return p.communicate(timeout=120)
    finally:
        if p.poll() is None:
            p.kill()


def _wait_ready(p: subprocess.Popen[str]) -> str:
    assert p.stdout is not None
    seen = ""
    while True:
        line = p.stdout.readline()
        assert line, f"the program ended before it said ready: {seen}"
        seen += line
        if line.strip() == "ready":
            return seen


@LINUX_ONLY
def test_two_signals_50_ms_apart_are_one_stop(tmp_path: Path) -> None:
    # 90.18, 1 and 3: one key press can arrive as two signals; the second is dropped.
    file = _write(tmp_path, WAITS)
    p = _start(_cmd(file), tmp_path)
    _wait_ready(p)
    time.sleep(1.5)
    os.killpg(p.pid, signal.SIGINT)
    time.sleep(0.05)
    os.killpg(p.pid, signal.SIGINT)
    out, err = _end(p)
    _stopped_well(p.returncode, err, tmp_path)
    assert "readings" in out, out  # the summary of the watch came first


CATCHES = in_main("""\
    print("ready", flush=True)
    try:
        every 1s:
            pass
    except KeyboardInterrupt:
        print("caught", flush=True)
    every 1s:
        pass
""")


@LINUX_ONLY
def test_a_second_signal_after_0_8_s_is_a_new_stop(tmp_path: Path) -> None:
    # 90.18, 1: a signal 0.5 s or more after the one before is a new stop.
    file = _write(tmp_path, CATCHES)
    p = _start(_cmd(file), tmp_path)
    _wait_ready(p)
    time.sleep(1.5)
    os.killpg(p.pid, signal.SIGINT)
    time.sleep(0.8)
    os.killpg(p.pid, signal.SIGINT)
    out, err = _end(p)
    assert "caught" in out, (out, err)
    _stopped_well(p.returncode, err, tmp_path)


# -- a packed program: built once for the module, as tests/test_pack_independent.py decides

try:
    import PyInstaller  # noqa: F401

    _NO_PACK = ""
except ImportError:
    _NO_PACK = "PyInstaller is not installed in this Python (install.md: a source install adds it by hand)"
if not _NO_PACK and sys.platform.startswith("linux"):
    import shutil

    if shutil.which("objdump") is None or shutil.which("objcopy") is None:
        _NO_PACK = "bogo pack needs objdump and objcopy on Linux (package binutils), and they are not here"


@pytest.fixture(scope="module")
def packed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if _NO_PACK:
        pytest.skip(_NO_PACK)
    base = tmp_path_factory.mktemp("packed")
    (base / "Main.bogo").write_text(WAITS, encoding="utf-8")
    env = _env()
    env["BOGOLANG_HOME"] = str(base / "home")
    r = subprocess.run([sys.executable, "-m", "bogolang", "pack", "Main.bogo"], cwd=base, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=900)
    made = base / "dist" / f"Main{EXE}"
    assert r.returncode == 0 and made.is_file(), r.stdout + r.stderr
    return made


def _packed_cmd(packed: Path) -> list[str]:
    return [str(packed), "--replay", "saved", "--record-file", "rec.csv"]


@LINUX_ONLY
@pytest.mark.parametrize("moment", [0.5, 0.9, 1.5, 2.6])
def test_packed_program_stopped_at_the_four_moments(packed: Path, tmp_path: Path, moment: float) -> None:
    # 90.18, 3: the four moments of 89.39, two signals 50 ms apart to the whole group, counted
    # from the start of the packed file.
    # TMPDIR: a packed file stopped while it unpacks leaves its unpack folder; it must not fill /tmp
    p = _start(_packed_cmd(packed), tmp_path, dict(_env(), TMPDIR=str(tmp_path)))
    time.sleep(moment)
    os.killpg(p.pid, signal.SIGINT)
    time.sleep(0.05)
    os.killpg(p.pid, signal.SIGINT)
    out, err = _end(p)
    if "ready" in out:
        _stopped_well(p.returncode, err, tmp_path, PACKED_STOP)
        assert " reading" in out, out  # the watch had begun: its summary comes first
    elif err.strip():  # stopped while Bogolang was starting: no run record is owed, the rest is the same
        assert "Traceback" not in err, err
        assert err.rstrip().endswith(LINE) and err.count(LINE) == 1, err
        assert p.returncode in PACKED_STOP, (p.returncode, err)
    else:  # stopped while the starter of the packing tool was still unpacking: Bogolang had not begun
        assert p.returncode == -2, (p.returncode, out)


@WINDOWS_ONLY
def test_packed_program_real_ctrl_c_event_on_windows(packed: Path, tmp_path: Path) -> None:
    got = _console_stop(tmp_path, _packed_cmd(packed))
    _stopped_well(got["code"], str(got["err"]), tmp_path)  # type: ignore[arg-type]
    assert "readings" in str(got["out"]), got["out"]


# -- bogo test

TEST_WAITS = """\
edition 2027


class TestWait:
    def test_first(self) -> None:
        assert 1 == 1

    def test_waits(self) -> None:
        print("ready", flush=True)
        every 1s:
            pass
"""

TEST_NEXT = """\
edition 2027


class TestNext:
    def test_never_run(self) -> None:
        print("NEXT-FILE-RAN")
"""


def _test_project(tmp_path: Path) -> tuple[Path, list[str], dict[str, str]]:
    from bogolang import project

    project.new(tmp_path, "demo")
    root = tmp_path / "demo"
    for old in (root / "tests").glob("test_*.bogo"):
        old.unlink()
    (root / "tests" / "test_a.bogo").write_text(TEST_WAITS, encoding="utf-8")
    (root / "tests" / "test_b.bogo").write_text(TEST_NEXT, encoding="utf-8")
    env = _env()
    env["BOGOLANG_HOME"] = str(tmp_path / "home")
    return root, [sys.executable, "-m", "bogolang", "test"], env


def _test_stopped_well(code: object, out: str, err: str) -> None:
    assert "Traceback" not in err + out, err + out
    assert err.rstrip().endswith(LINE) and err.count(LINE) == 1, err
    assert code == 130, (code, out, err)
    assert " passed, " not in out, out  # no totals
    assert "NEXT-FILE-RAN" not in out and "test_b" not in out, out  # no other file was run
    assert "TestWait.test_waits" not in out, out  # the test that was running is not counted
    assert "passed  TestWait.test_first" in out, out


@LINUX_ONLY
def test_bogo_test_stopped_while_a_test_waits_linux(tmp_path: Path) -> None:
    root, cmd, env = _test_project(tmp_path)
    p = _start(cmd, root, env)
    seen = _wait_ready(p)
    time.sleep(1.5)
    os.killpg(p.pid, signal.SIGINT)
    out, err = _end(p)
    _test_stopped_well(p.returncode, seen + out, err)


@WINDOWS_ONLY
def test_bogo_test_stopped_while_a_test_waits_windows(tmp_path: Path) -> None:
    root, cmd, env = _test_project(tmp_path)
    got = _console_stop(root, cmd, env)
    _test_stopped_well(got["code"], str(got["out"]), str(got["err"]))


# -- the top of the command, and bogo pack and bogo upgrade, with no signal sent

@pytest.fixture
def keep_sigint() -> Iterator[None]:
    """The command sets its own handling of SIGINT: give pytest its own back after each test."""
    before = signal.getsignal(signal.SIGINT)
    yield None
    signal.signal(signal.SIGINT, before)


def _raises(*_: object, **__: object) -> int:
    raise KeyboardInterrupt


def _main(words: list[str]) -> int:
    from bogolang import cli

    try:
        return cli.main(words)
    except KeyboardInterrupt:  # caught here, or it would stop pytest itself
        pytest.fail("KeyboardInterrupt reached the top of the command: no line, no 130")


@pytest.mark.parametrize("words", [["check", "x.bogo"], ["fmt", "x.bogo"], ["doc"], ["version"], ["new", "p"],
                                   ["env"], ["login"], ["upgrade", "--check"]])
def test_every_command_ends_a_stop_with_the_line_and_130(words: list[str], keep_sigint: object,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import cli

    name = {"upgrade": "cmd_upgrade", "login": "cmd_login"}.get(words[0], f"cmd_{words[0]}")
    monkeypatch.setattr(cli, name, _raises)
    code = _main(words)
    got = capsys.readouterr()
    assert code == 130, (code, got.err)
    assert got.err == LINE + "\n", got.err
    assert "Traceback" not in got.out


def test_a_stop_in_the_check_of_bogo_run_gives_the_line_once(tmp_path: Path, keep_sigint: object,
                                                            monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    # No run was started yet: the command itself says it (90.18, 2).
    from bogolang import cli

    file = _write(tmp_path, WAITS)
    monkeypatch.setattr(cli, "_build", _raises)
    assert _main(["run", "--replay", "saved", str(file)]) == 130
    assert capsys.readouterr().err == LINE + "\n"


def _pack_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                  capsys: pytest.CaptureFixture[str]) -> tuple[int, str, Path]:
    """bogo pack, with the step that makes the file replaced by one that writes half a file where
    it was told to, then raises KeyboardInterrupt."""
    from bogolang import cli, pack

    real = subprocess.run

    def fake(cmd: list[str], *a: object, **k: object) -> object:
        if "PyInstaller" in cmd and "--distpath" in cmd:
            dist = Path(cmd[cmd.index("--distpath") + 1])
            dist.mkdir(parents=True, exist_ok=True)
            (dist / (cmd[cmd.index("--name") + 1] + EXE)).write_bytes(b"half a file")
            raise KeyboardInterrupt
        if "-c" in cmd and "import PyInstaller" in cmd:
            return subprocess.CompletedProcess(cmd, 0)
        return real(cmd, *a, **k)  # type: ignore[call-overload]

    monkeypatch.setattr(pack.subprocess, "run", fake)
    monkeypatch.setattr(pack, "system_lacks", lambda: "")
    monkeypatch.setenv("BOGOLANG_HOME", str(tmp_path / "home"))
    file = _write(tmp_path, WAITS)
    code = _main(["pack", str(file)])
    return code, capsys.readouterr().err, tmp_path / "dist" / f"Main{EXE}"


def test_bogo_pack_stopped_leaves_no_file(tmp_path: Path, keep_sigint: object, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    code, err, made = _pack_stopped(tmp_path, monkeypatch, capsys)
    assert code == 130, err
    assert err.rstrip().endswith(LINE) and err.count(LINE) == 1 and "Traceback" not in err, err
    assert not made.exists(), "a half-made file was left at the place of the packed file"


def test_bogo_pack_stopped_leaves_an_earlier_file_as_it_was(tmp_path: Path, keep_sigint: object,
                                                            monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    earlier = tmp_path / "dist" / f"Main{EXE}"
    earlier.parent.mkdir()
    earlier.write_bytes(b"an earlier, finished pack")
    code, err, made = _pack_stopped(tmp_path, monkeypatch, capsys)
    assert code == 130, err
    assert made.read_bytes() == b"an earlier, finished pack"


def test_bogo_upgrade_stopped_during_the_download_leaves_no_installer(tmp_path: Path, keep_sigint: object,
                                                                      monkeypatch: pytest.MonkeyPatch,
                                                                      capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import cli, upgrade

    end = "windows-x64.exe" if os.name == "nt" else "linux-x64.run"
    name = f"bogolang-99.0.0-{end}"

    def download(url: str, to: Path, seconds: float = 60.0) -> None:
        if url.endswith("SHA256SUMS"):
            to.write_text(f"{'a' * 64}  {name}\n", encoding="utf-8")
            return
        to.write_bytes(b"half an installer")
        raise KeyboardInterrupt

    monkeypatch.setenv("BOGO_RELEASES", "http://127.0.0.1:9/")  # never contacted: download is replaced
    monkeypatch.setattr(upgrade.project, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(upgrade.project, "install_dir", lambda: tmp_path / "installed")
    monkeypatch.setattr(upgrade.web, "download", download)
    monkeypatch.setattr(upgrade, "_signature_fault", lambda *a: "")
    monkeypatch.setattr(upgrade, "start", lambda file: pytest.fail("started"))
    code = _main(["upgrade", "--yes"])
    err = capsys.readouterr().err
    assert code == 130, err
    assert err.rstrip().endswith(LINE) and err.count(LINE) == 1, err
    folder = tmp_path / "home" / "upgrade"
    assert not (folder / name).exists(), sorted(p.name for p in folder.iterdir())
