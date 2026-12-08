"""Independent tests of `bogo pack` on a project with added packages.

Written from the pages only (docs/tools.md, docs/language.md, docs/first-program.md,
docs/not-proven.md), without reading bogolang/pack.py or bogolang/packed.py. The pages say that
"a packed project with packages added by `bogo add`" is not proven yet; these tests try it.

The two package files are not in the repository. The test finds their folder through the
environment variable BOGOLANG_PACK_WHEELS and skips when it is not set or the files for this
system are not there. Nothing here contacts anything: every run that could reach an address
carries --replay with saved answers made by the test, and --dry.

A pack is slow and heavy. The whole file makes ONE pack of the good project (a module fixture).
Before any pack it waits until no other pack or PyInstaller process runs on the machine.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import PROJECT

WINDOWS = sys.platform == "win32"
WHEELS_VAR = "BOGOLANG_PACK_WHEELS"
PACK_TIMEOUT = 30 * 60
STEP_TIMEOUT = 10 * 60
RUN_TIMEOUT = 3 * 60
WAIT_FOR_OTHER_PACK = 20 * 60


def _wheels() -> Path:
    """The folder of the two package files, or a skip with the reason."""
    folder = os.environ.get(WHEELS_VAR, "")
    if not folder:
        pytest.skip(f"{WHEELS_VAR} is not set: it names the folder of the tabulate and markupsafe files")
    root = Path(folder)
    compiled = "*win_amd64.whl" if WINDOWS else "*manylinux*x86_64*.whl"
    if not list(root.glob("tabulate-*.whl")):
        pytest.skip(f"no tabulate package file in {root}")
    if not list(root.glob(f"markupsafe-*{compiled}")):
        pytest.skip(f"no markupsafe package file for this system ({compiled}) in {root}")
    return root


def _bogo() -> str:
    exe = Path(sys.executable).parent / ("bogo.exe" if WINDOWS else "bogo")
    if exe.exists():
        return str(exe)
    found = shutil.which("bogo")
    if not found:
        pytest.skip("the command bogo is not found beside this Python or on the PATH")
    return found


# ---------------------------------------------------------------------------------------------
# Processes: every one ends or is killed with its children
# ---------------------------------------------------------------------------------------------


@dataclass
class Result:
    code: int
    out: str
    err: str

    def show(self) -> str:
        return f"exit code {self.code}\n--- out\n{self.out}\n--- err\n{self.err}"


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=60)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()


def _run(cmd: list[str], cwd: Path, timeout: float = RUN_TIMEOUT, env: dict[str, str] | None = None) -> Result:
    extra: dict[str, object] = {} if WINDOWS else {"start_new_session": True}
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **extra,  # type: ignore[arg-type]
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        raise AssertionError(f"{cmd} did not end in {timeout} s and was killed with its children")
    except BaseException:
        _kill_tree(proc)
        raise

    def text(b: bytes) -> str:
        return b.decode("utf-8", errors="replace").replace("\r\n", "\n")

    return Result(proc.returncode, text(out), text(err))


def _command_lines() -> list[tuple[int, str]]:
    """(process id, command line) of every process of this machine."""
    if WINDOWS:
        ps = [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress",
        ]
        r = subprocess.run(ps, capture_output=True, timeout=120)
        rows = json.loads(r.stdout.decode("utf-8", errors="replace") or "[]")
        if isinstance(rows, dict):
            rows = [rows]
        return [(int(x["ProcessId"]), x.get("CommandLine") or "") for x in rows]
    found = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                raw = (d / "cmdline").read_bytes()
            except OSError:
                continue
            found.append((int(d.name), raw.replace(b"\0", b" ").decode("utf-8", errors="replace")))
    return found


def _wait_for_no_other_pack() -> None:
    """Another worker may pack on this machine at the same time. Never start a pack beside it."""
    end = time.monotonic() + WAIT_FOR_OTHER_PACK
    while True:
        busy = [
            line
            for pid, line in _command_lines()
            if pid != os.getpid() and ("pyinstaller" in line.lower() or " pack " in f" {line} ")
        ]
        if not busy:
            return
        if time.monotonic() > end:
            raise AssertionError(
                f"another pack still runs after {WAIT_FOR_OTHER_PACK} s, so no pack was started:\n" + "\n".join(busy)
            )
        time.sleep(15)


def _pack(args: list[str], cwd: Path) -> Result:
    _wait_for_no_other_pack()
    return _run([_bogo(), "pack", *args], cwd, timeout=PACK_TIMEOUT)


# ---------------------------------------------------------------------------------------------
# The project of the test
# ---------------------------------------------------------------------------------------------

HELPER = """\
edition 2027
from tabulate import tabulate
import markupsafe
from markupsafe import _speedups


class Helper:
    @staticmethod
    def table() -> str:
        rows: list[list[str]] = [["r1", "192.0.2.1"], ["r2", "198.51.100.7"]]
        drawn: Untyped = tabulate(rows, headers=["name", "address"], tablefmt="grid")
        text: str = drawn.strip()
        return text

    @staticmethod
    def escaped() -> str:
        safe: str = str(markupsafe.escape("<b>a & b</b>"))
        return safe

    @staticmethod
    def speedups() -> str:
        where: str = str(_speedups.__file__)
        inner: object = getattr(markupsafe, "_escape_inner")
        used: str = getattr(inner, "__module__", "")
        return f"{used} {where}"
"""

MAIN = """\
edition 2027
import sys
from helper import Helper


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        mode: str = args[0] if args else "show"
        if mode == "show":
            print(Helper.table())
            print("ESCAPED " + Helper.escaped())
            print("SPEEDUPS " + Helper.speedups())
        elif mode == "args":
            print("ARGS " + "|".join(args))
        elif mode == "dry":
            print(f"DRY {dry_run()}")
        elif mode == "ping":
            r: PingResult = ping(192.0.2.1, count=3)
            print(f"PING {r.ok} {r.received}")
        elif mode == "fail":
            raise ValueError("this program fails on purpose")
        elif mode == "code":
            sys.exit(3)
"""

TABLE = """\
+--------+--------------+
| name   | address      |
+========+==============+
| r1     | 192.0.2.1    |
+--------+--------------+
| r2     | 198.51.100.7 |
+--------+--------------+"""

ESCAPED = "ESCAPED &lt;b&gt;a &amp; b&lt;/b&gt;"

# The saved answer of a ping, as docs/first-program.md writes it.
PING_ANSWER = '{"sent": 3, "times_ms": [1.2, 1.4, 1.1], "reason": ""}\n'


@dataclass
class Made:
    project: Path
    elsewhere: Path
    home: Path
    add_out: list[Result]
    check: Result
    run_show: Result
    pack: Result
    dist_entries: list[str]
    packed: Path | None  # the copy in the other folder


def _file_name(stem: str) -> str:
    # pages unclear: tools.md says the file is made in `dist` with "the name of FILE", but not
    # whether it carries an extension. Natural reading: main.exe on Windows, main on Linux.
    return stem + (".exe" if WINDOWS else "")


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Made:
    wheels = _wheels()
    base = tmp_path_factory.mktemp("packproj")
    r = _run([_bogo(), "new", "demo"], base, STEP_TIMEOUT)
    assert r.code == 0, r.show()
    project = base / "demo"
    (project / "main.bogo").write_text(MAIN, encoding="utf-8")
    (project / "helper.bogo").write_text(HELPER, encoding="utf-8")
    adds = [_run([_bogo(), "add", name, "--from", str(wheels)], project, STEP_TIMEOUT) for name in ("tabulate", "markupsafe")]
    for a in adds:
        assert a.code == 0, a.show()
    check = _run([_bogo(), "check"], project, STEP_TIMEOUT)
    run_show = _run([_bogo(), "run", "main.bogo"], project, STEP_TIMEOUT)
    pack = _pack(["main.bogo"], project)
    dist = project / "dist"
    entries = sorted(p.name for p in dist.iterdir()) if dist.is_dir() else []
    elsewhere = base / "elsewhere"
    home = base / "otherhome"
    for d in (elsewhere / "saved" / "reach", elsewhere / "empty_saved", home / "tmp", home / "AppData" / "Local", home / "AppData" / "Roaming"):
        d.mkdir(parents=True, exist_ok=True)
    (elsewhere / "saved" / "reach" / "ping_192.0.2.1.txt").write_text(PING_ANSWER, encoding="utf-8")
    packed = None
    made_file = dist / _file_name("main")
    if made_file.is_file():
        packed = elsewhere / made_file.name
        shutil.copy2(made_file, packed)
    return Made(project, elsewhere, home, adds, check, run_show, pack, entries, packed)


def _clean_env(home: Path) -> dict[str, str]:
    """An environment where no Python and no Bogolang can be found: no PYTHON* or BOGO* variable,
    a PATH with the system folders only, another home folder."""
    if WINDOWS:
        root = os.environ.get("SystemRoot", r"C:\Windows")
        env = {
            "SystemRoot": root,
            "WINDIR": root,
            "SystemDrive": os.environ.get("SystemDrive", "C:"),
            "PATH": f"{root}\\System32;{root};{root}\\System32\\Wbem",
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "USERPROFILE": str(home),
            "HOMEDRIVE": home.drive,
            "HOMEPATH": str(home)[len(home.drive):],
            "APPDATA": str(home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "TEMP": str(home / "tmp"),
            "TMP": str(home / "tmp"),
            "USERNAME": "tester",
        }
    else:
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp"), "LANG": "C.UTF-8"}
    assert not [k for k in env if k.upper().startswith(("PYTHON", "BOGO"))]
    return env


def _packed(made: Made, *words: str) -> Result:
    if made.packed is None:
        pytest.fail("bogo pack made no file, see test_pack_makes_one_file_in_dist")
    return _run([str(made.packed), *words], made.elsewhere, env=_clean_env(made.home))


def _lines(text: str, drop: str = "SPEEDUPS ") -> list[str]:
    return [line for line in text.splitlines() if not line.startswith(drop)]


# ---------------------------------------------------------------------------------------------
# The project before the pack
# ---------------------------------------------------------------------------------------------


# tools.md: "`bogo add SPEC` | Install a package into the environment of the project and write it
# in `bogo.toml` and `bogo.lock`." and "`--from FOLDER` | For `add` and `sync`: install from
# package files in FOLDER, with no internet". "`bogo.lock` holds the packages the project added,
# at exact versions; its first line names the Bogolang release."
def test_add_from_folder_writes_toml_and_lock(made: Made) -> None:
    toml = (made.project / "bogo.toml").read_text(encoding="utf-8").lower()
    assert "tabulate" in toml and "markupsafe" in toml, toml
    lock = (made.project / "bogo.lock").read_text(encoding="utf-8")
    low = lock.lower()
    assert "tabulate==0.10.0" in low and "markupsafe==3.0.4" in low, lock
    assert "bogolang" in lock.splitlines()[0].lower(), lock


# tools.md: "In a project it checks every `.bogo` file of the project ... It prints
# `FILE: no errors`". Exit code 0.
def test_check_is_clean(made: Made) -> None:
    assert made.check.code == 0, made.check.show()
    assert "no errors" in made.check.out, made.check.show()


# tools.md: "`bogo run` ... Checks the file and, when the check finds no error, runs it."
def test_run_gives_the_expected_output(made: Made) -> None:
    r = made.run_show
    assert r.code == 0, r.show()
    assert TABLE in r.out, r.show()
    assert ESCAPED in r.out, r.show()
    assert "SPEEDUPS markupsafe._speedups " in r.out, r.show()


# ---------------------------------------------------------------------------------------------
# The pack
# ---------------------------------------------------------------------------------------------


# tools.md: "`bogo pack FILE` | Check the program, then make the file in the folder `dist`:
# `dist` of the project" and "`--name NAME` | Another name for the file (default: the name of
# FILE ...)" and "The exit code is 0 when the file is made".
def test_pack_makes_one_file_in_dist(made: Made) -> None:
    assert made.pack.code == 0, made.pack.show()
    # pages unclear: "Makes one file" is read as: dist holds that one file and nothing else.
    assert made.dist_entries == [_file_name("main")], made.dist_entries
    assert made.packed is not None


# tools.md: "A pack takes one to three minutes. The file is about 60 to 75 MB."
def test_pack_file_size_is_about_what_the_pages_say(made: Made) -> None:
    if made.packed is None:
        pytest.fail("no packed file")
    mb = made.packed.stat().st_size / 1_000_000
    # pages unclear: "about" is given no margin, and a project adds packages. Read as 40 to 100 MB.
    assert 40 <= mb <= 100, f"{mb:.1f} MB"


# tools.md: "Makes one file that runs on another computer of the same system, with no Bogolang
# and no Python there." The file runs from another folder with no Python and no Bogolang to find,
# and gives the same output as `bogo run`.
def test_packed_file_runs_alone_with_the_same_output(made: Made) -> None:
    r = _packed(made)
    assert r.code == 0, r.show()
    assert _lines(r.out) == _lines(made.run_show.out), r.show() + "\n--- bogo run gave\n" + made.run_show.out


# tools.md: "It holds the engine, the program, the built-in commands and the packages of the
# project." Both packages work inside it, and the compiled part of markupsafe is the one the
# file carries, not the one of the project environment or of the .venv of the repository.
def test_packed_file_carries_both_packages_and_the_compiled_module(made: Made) -> None:
    r = _packed(made)
    assert r.code == 0, r.show()
    assert TABLE in r.out, r.show()
    assert ESCAPED in r.out, r.show()
    line = next((x for x in r.out.splitlines() if x.startswith("SPEEDUPS ")), "")
    assert line.startswith("SPEEDUPS markupsafe._speedups "), r.show()
    where = line.split(" ", 2)[2]
    print(where)
    assert where.lower().endswith((".pyd", ".so")), where
    low = os.path.normcase(os.path.abspath(where))
    for forbidden in (made.project, made.project / ".bogo", PROJECT / ".venv"):
        assert not low.startswith(os.path.normcase(str(forbidden))), f"loaded from {where}"


# tools.md: "Makes one file that runs on another computer ... with no Bogolang and no Python
# there." So it needs nothing of the project: it still runs when the project folder and its
# environment (the folder `.bogo` inside it) are gone.
def test_packed_file_runs_with_the_project_renamed_away(made: Made) -> None:
    away = made.project.with_name(made.project.name + "_away")
    made.project.rename(away)
    try:
        r = _packed(made)
    finally:
        away.rename(made.project)
    assert r.code == 0, r.show()
    assert _lines(r.out) == _lines(made.run_show.out), r.show()
    assert "SPEEDUPS markupsafe._speedups " in r.out, r.show()


# ---------------------------------------------------------------------------------------------
# The options of a packed file
# ---------------------------------------------------------------------------------------------


# tools.md: "The packed file takes the safety options first, then the words for the program"
# with "`--replay FOLDER` ... As for `bogo run`", and for bogo run: "`--replay FOLDER` | Answer
# from saved outputs in FOLDER; connect to no device and send no probe". The saved answer is a
# file `reach/ping_ADDRESS.txt` (first-program.md).
def test_packed_replay_answers_from_saved_answers(made: Made) -> None:
    r = _packed(made, "--replay", str(made.elsewhere / "saved"), "--dry", "ping")
    assert r.code == 0, r.show()
    assert "PING True 3" in r.out, r.show()


# tools.md: "A command with no saved answer fails, and the message names the file it needs."
# With an empty replay folder the ping must fail and send nothing.
def test_packed_replay_with_no_saved_answer_fails_and_names_the_file(made: Made) -> None:
    r = _packed(made, "--replay", str(made.elsewhere / "empty_saved"), "--dry", "ping")
    assert r.code == 1, r.show()
    assert "PING" not in r.out, r.show()
    assert "ping_192.0.2.1.txt" in r.out + r.err, r.show()


# tools.md, --dry: "`dry_run()` | Gives `True`, so the program can say \"would add\"".
def test_packed_dry_sets_dry_run(made: Made) -> None:
    r = _packed(made, "--dry", "--replay", str(made.elsewhere / "empty_saved"), "dry")
    assert r.code == 0, r.show()
    assert "DRY True" in r.out, r.show()
    r = _packed(made, "--replay", str(made.elsewhere / "empty_saved"), "dry")
    assert r.code == 0, r.show()
    assert "DRY False" in r.out, r.show()


# tools.md: "`--record` | At the end, show every command sent ... `--record` prints it at the
# end, on the error stream". A ping is one line of the record.
def test_packed_record_goes_to_the_error_stream(made: Made) -> None:
    r = _packed(made, "--replay", str(made.elsewhere / "saved"), "--dry", "--record", "ping")
    assert r.code == 0, r.show()
    assert "192.0.2.1" in r.err and "ping" in r.err, r.show()
    assert "start_utc" not in r.out, r.show()


# tools.md (bogo run): "The exit code is 0 when the program ends well ... An error that the
# program does not catch ends it with 1", "and the code of the program otherwise".
# pages unclear: the exit code of a packed program is not given; the section on the packed file
# says only "As for `bogo run`" of its options. Read as: the same codes as `bogo run`.
def test_packed_exit_codes(made: Made) -> None:
    ok = _packed(made, "args")
    assert ok.code == 0, ok.show()
    fail = _packed(made, "fail")
    assert fail.code == 1, fail.show()
    assert "this program fails on purpose" in fail.err, fail.show()
    own = _packed(made, "code")
    assert own.code == 3, own.show()


# tools.md: "The packed file takes the safety options first, then the words for the program",
# and for bogo run: "Words after the file name go to the program, in `args`."
def test_packed_words_go_to_main_args(made: Made) -> None:
    r = _packed(made, "args", "north", "b c", "2027-01")
    assert r.code == 0, r.show()
    assert "ARGS args|north|b c|2027-01" in r.out, r.show()


# tools.md: "a safety option that stands after the first word for the program is refused: the
# file says so, runs nothing and ends with exit code 2."
def test_packed_late_safety_option_is_refused(made: Made) -> None:
    r = _packed(made, "args", "--dry")
    assert r.code == 2, r.show()
    assert "ARGS" not in r.out, r.show()
    assert "--dry" in r.out + r.err, r.show()


# tools.md: "A program that takes such a word for itself gets it after `--`: `report north --
# --dry`."
# pages unclear: they do not say whether the `--` itself reaches args. Read as: it does not.
def test_packed_word_after_double_dash_goes_to_the_program(made: Made) -> None:
    r = _packed(made, "args", "north", "--", "--dry")
    assert r.code == 0, r.show()
    assert "ARGS args|north|--dry" in r.out, r.show()


# tools.md: "`--help-options` | List these options, then stop".
def test_packed_help_options_lists_the_options(made: Made) -> None:
    r = _packed(made, "--help-options")
    assert r.code == 0, r.show()
    text = r.out + r.err
    for option in ("--dry", "--replay", "--save-replay", "--record", "--record-file", "--yes", "--login", "--logout", "--about", "--help-options"):
        assert option in text, f"{option} missing:\n{r.show()}"
    assert "ESCAPED" not in r.out and "ARGS" not in r.out


# tools.md: "`--about` | Say what the file holds, then stop".
# pages unclear: they do not say what the text holds nor its exit code. Read as: exit code 0,
# some text, and the program is not run.
def test_packed_about_says_something_and_stops(made: Made) -> None:
    r = _packed(made, "--about")
    assert r.code == 0, r.show()
    assert (r.out + r.err).strip(), r.show()
    assert "ESCAPED" not in r.out and "ARGS" not in r.out, r.show()


# tools.md: "`--login`, `--logout`, `--about` and `--help-options` work as the first word only."
# pages unclear: what happens to such a word elsewhere. Read as: it is a word for the program,
# since it is not one of the safety options that are refused there.
def test_packed_about_after_the_first_word_goes_to_the_program(made: Made) -> None:
    r = _packed(made, "args", "--about")
    assert r.code == 0, r.show()
    assert "ARGS args|--about" in r.out, r.show()


# ---------------------------------------------------------------------------------------------
# What bogo pack refuses. These make no file, so no pack is expected to run; each still waits for
# no other pack first, in case the refusal comes late.
# ---------------------------------------------------------------------------------------------

BAD_TYPES = """\
edition 2027


class Bad:
    @staticmethod
    def main(args: list[str]) -> None:
        speed = 20Mbps
        level = -18.5dBm
        total = speed + level
        print(total)
"""

LIBRARY = """\
edition 2027


class Something:
    @staticmethod
    def twice(n: int) -> int:
        return 2 * n
"""

GOOD_SMALL = """\
edition 2027


class Small:
    @staticmethod
    def main(args: list[str]) -> None:
        print("small")
"""


# tools.md: "A program with an error is not packed." and "The exit code is ... 1 when the program
# has an error". The message is the one of the check (first-program.md: "cannot use + between
# Rate and Power").
def test_pack_refuses_a_program_with_an_error(tmp_path: Path) -> None:
    (tmp_path / "bad.bogo").write_text(BAD_TYPES, encoding="utf-8")
    r = _pack(["bad.bogo"], tmp_path)
    assert r.code == 1, r.show()
    assert "cannot use + between Rate and Power" in r.out + r.err, r.show()
    assert not (tmp_path / "dist").exists() or not any((tmp_path / "dist").iterdir())


# language.md: "The start class is asked for only of the file that is run (`bogo run`,
# `bogo FILE.bogo`, `bogo pack`)." and "`bogo run link_check.bogo` on it says
# `link_check.bogo:1:1: error: this file has no class LinkCheck with a main method`".
# pages unclear: the message for bogo pack is not given. Read as: the same as bogo run, exit 1.
def test_pack_refuses_a_file_with_no_start_class(tmp_path: Path) -> None:
    (tmp_path / "link_check.bogo").write_text(LIBRARY, encoding="utf-8")
    r = _pack(["link_check.bogo"], tmp_path)
    assert r.code == 1, r.show()
    assert "no class LinkCheck with a main method" in r.out + r.err, r.show()
    assert not (tmp_path / "dist").exists() or not any((tmp_path / "dist").iterdir())


# tools.md (bogo run): "In a project the check covers every `.bogo` file of the project ... a
# project is kept whole. So a file with an error anywhere in the project stops the run."
# pages unclear: the section on bogo pack says only "Check the program". Read as: a project is
# kept whole for bogo pack too, so an error in another file of the project stops the pack.
def test_pack_refuses_a_project_with_an_error_in_another_file(tmp_path: Path) -> None:
    r = _run([_bogo(), "new", "small"], tmp_path, STEP_TIMEOUT)
    assert r.code == 0, r.show()
    small = tmp_path / "small"
    (small / "draft.bogo").write_text(BAD_TYPES.replace("class Bad", "class Draft"), encoding="utf-8")
    r = _pack(["main.bogo"], small)
    assert r.code == 1, r.show()
    assert "draft.bogo" in r.out + r.err, r.show()
    assert not (small / "dist").exists() or not any((small / "dist").iterdir())


# tools.md: "2 when the work could not start ...: FILE or the icon not found, a name that cannot
# be used". "`--name NAME` ... Letters, digits, spaces, dots, `-` and `_`".
@pytest.mark.parametrize(
    "args",
    [
        ["missing.bogo"],
        ["--name", "bad*name", "small.bogo"],
        ["--name", "a/b", "small.bogo"],
        # pages unclear: "On Linux it [--icon] has no effect", yet "the icon not found" gives 2.
        # Tried on Windows only, so a Linux run never starts a real pack here.
        pytest.param(["--icon", "missing.ico", "small.bogo"], marks=pytest.mark.skipif(not WINDOWS, reason="--icon has no effect on Linux")),
    ],
    ids=["file-not-found", "name-with-star", "name-with-slash", "icon-not-found"],
)
def test_pack_cannot_start(tmp_path: Path, args: list[str]) -> None:
    (tmp_path / "small.bogo").write_text(GOOD_SMALL, encoding="utf-8")
    r = _pack(args, tmp_path)
    assert r.code == 2, r.show()
    assert (r.out + r.err).strip(), r.show()
    assert not (tmp_path / "dist").exists() or not any((tmp_path / "dist").iterdir())
