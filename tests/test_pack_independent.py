"""Independent tests of `bogo pack` and of the packed file, written from the contract only.

Contract read: docs/tools.md (section `bogo pack`, and `bogo run` for the safety options that a
packed file takes "as for bogo run"), docs/install.md ("A PC with no internet", "What the
installation carries", "Without the installer"), docs/not-proven.md, docs/language.md (the start
class), docs/language-reference.md 10, DESIGN.md 40.7, 51, 52, 53.7, 55, 57.1. The code of
`bogo pack` was not read before these tests were written.

Two packed files are made, once per test session: a project and a lone program (with --name and,
on Windows, --icon). Everything else is tested without a build. Every run contacts this machine
only: the one ping that is really sent goes to 127.0.0.1, the other answers come from --replay.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

WINDOWS = sys.platform == "win32"
EXE = ".exe" if WINDOWS else ""
# the command, started through this Python: a source tree run from PYTHONPATH has no bogo script
BOGO = [sys.executable, "-m", "bogolang"]
SLOW = 900  # seconds: a real pack takes a few minutes (tools.md)

try:
    import PyInstaller  # noqa: F401

    HAVE_PYINSTALLER = True
except ImportError:
    HAVE_PYINSTALLER = False

needs_pyinstaller = pytest.mark.skipif(
    not HAVE_PYINSTALLER,
    reason="PyInstaller is not installed in this Python (install.md: a source install adds it by hand)",
)


# ---------------------------------------------------------------- helpers


def bogo_env(home: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["BOGOLANG_HOME"] = str(home)
    env.pop("BOGO_YES", None)
    return env


def bogo(cwd: Path, *args: str, env: dict[str, str] | None = None, timeout: int = SLOW) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*BOGO, *args], cwd=cwd, env=env or bogo_env(cwd / ".home"), capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=timeout, encoding="utf-8", errors="replace",
    )


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


MAIN = """\
edition 2027
import sys
from helper import twice
from lib import Greeter
from sub.deep import deep_word


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        print("args:", args)
        print("dry:", dry_run())
        print("helper:", twice(21))
        print("lib:", Greeter.hello())
        print("deep:", deep_word())
        if len(args) > 0 and args[0] == "confirm":
            print("yes:", confirm("go on?"))
        if len(args) > 0 and args[0] == "ping":
            print("ping:", ping(192.0.2.1, count=3).ok)
        if len(args) > 0 and args[0] == "ping_local":
            print("local:", ping(127.0.0.1, count=1).sent)
        if len(args) > 0 and args[0] == "exit":
            sys.exit(3)
        if len(args) > 0 and args[0] == "fail":
            Main.boom()

    @staticmethod
    def boom() -> None:
        raise ValueError("planned failure")
"""

PROJECT_FILES = {
    "main.bogo": MAIN,
    "helper.py": "def twice(n: int) -> int:\n    return n * 2\n",
    "lib.bogo": 'edition 2027\n\n\nclass Greeter:\n    @staticmethod\n    def hello() -> str:\n        return "hello from lib"\n',
    "sub/deep.py": 'def deep_word() -> str:\n    return "deep ok"\n',
    # a project file that nothing imports: DESIGN 51.3 says every .py of a project travels
    "sub/unused_marker_q7.py": "X: int = 1\n",
    # these must stay out (DESIGN 51.3): dist, build, tests, folders that start with a dot, data files
    "tests/in_tests_marker_q7.py": "X: int = 1\n",
    "build/in_build_marker_q7.py": "X: int = 1\n",
    ".hidden/in_dot_marker_q7.py": "X: int = 1\n",
    "beside_data_marker_q7.csv": "host,addr\nr1,192.0.2.1\n",
    "saved/reach/ping_192.0.2.1.txt": '{"sent": 3, "times_ms": [1.2, 1.4, 1.1], "reason": ""}\n',
}

LONE_FILES = {
    "hello.bogo": (
        "edition 2027\nfrom lone_helper import word\n\n\nclass Hello:\n    @staticmethod\n"
        "    def main(args: list[str]) -> None:\n        print(\"lone:\", word(), args)\n"
    ),
    "lone_helper.py": 'def word() -> str:\n    return "helper beside"\n',
    "lone_data_marker_q7.csv": "a,b\n1,2\n",
}

LONE_NAME = "hello tool-1.0_x"


def make_ico(path: Path, seed: int) -> bytes:
    """A 16x16 32-bit icon with pseudo-random pixels. Returns the image data (as it sits in the exe)."""
    rnd = random.Random(seed)
    pixels = bytes(rnd.randrange(256) for _ in range(16 * 16 * 4))
    header = struct.pack("<IiiHHIIiiII", 40, 16, 32, 1, 32, 0, len(pixels) + 64, 0, 0, 0, 0)
    image = header + pixels + bytes(64)
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(image), 22) + image
    path.write_bytes(ico)
    return image


def ico_images(path: Path) -> list[bytes]:
    data = path.read_bytes()
    count = struct.unpack_from("<H", data, 4)[0]
    out = []
    for i in range(count):
        size, offset = struct.unpack_from("<II", data, 6 + 16 * i + 8)
        out.append(data[offset:offset + size])
    return out


def pe_icons(path: Path) -> list[bytes]:
    """The RT_ICON resources of a Windows program: the icon it shows, not a file it carries."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.LoadLibraryExW.restype = wintypes.HMODULE
    k32.FindResourceW.restype = wintypes.HANDLE
    k32.FindResourceW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
    k32.LoadResource.restype = wintypes.HANDLE
    k32.LoadResource.argtypes = [wintypes.HMODULE, wintypes.HANDLE]
    k32.LockResource.restype = ctypes.c_void_p
    k32.LockResource.argtypes = [wintypes.HANDLE]
    k32.SizeofResource.argtypes = [wintypes.HMODULE, wintypes.HANDLE]
    k32.FreeLibrary.argtypes = [wintypes.HMODULE]
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    k32.EnumResourceNamesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, proc, ctypes.c_void_p]
    mod = k32.LoadLibraryExW(str(path), None, 0x2)  # LOAD_LIBRARY_AS_DATAFILE
    assert mod, ctypes.get_last_error()
    out: list[bytes] = []

    def one(m: int, typ: int, name: int, _: int) -> bool:
        h = k32.FindResourceW(m, name, typ)
        out.append(ctypes.string_at(k32.LockResource(k32.LoadResource(m, h)), k32.SizeofResource(m, h)))
        return True

    try:
        k32.EnumResourceNamesW(mod, 3, proc(one), None)  # RT_ICON
    finally:
        k32.FreeLibrary(mod)
    return out


def archive_names(packed: Path) -> list[str]:
    from PyInstaller.archive.readers import pkg_archive_contents

    return [str(n) for n in pkg_archive_contents(str(packed), recursive=True)]


def bogolang_icon() -> Path:
    import bogolang

    return Path(bogolang.__file__).parent / "data" / "icon.ico"


# ---------------------------------------------------------------- the two builds (once per session)


@pytest.fixture(scope="session")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    if not HAVE_PYINSTALLER:
        pytest.skip("PyInstaller is not installed in this Python")
    base = tmp_path_factory.mktemp("packbuild")
    shipped = base / "shipped"
    shipped.mkdir()
    facts: dict[str, Any] = {}

    # 1. a project, packed with no option
    work = base / "work"
    work.mkdir()
    env = bogo_env(base / "home")
    r = bogo(work, "new", "proj", env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    proj = work / "proj"
    write(proj, PROJECT_FILES)
    r = bogo(proj, "pack", "main.bogo", env=env)
    facts["proj_result"] = r
    target = proj / "dist" / f"main{EXE}"
    facts["proj_in_dist"] = target.is_file()
    if target.is_file():
        facts["proj_size"] = target.stat().st_size
        facts["proj_names"] = archive_names(target)
        facts["proj"] = shutil.copy2(target, shipped / target.name)
        shutil.copytree(proj / "saved", shipped / "saved")
    # the packed file must not lean on its sources: they are gone before it runs
    shutil.rmtree(proj, ignore_errors=True)

    # 2. a lone program, with --name and (Windows) --icon
    lone = work / "lone"
    write(lone, LONE_FILES)
    args = ["pack", "--name", LONE_NAME]
    if WINDOWS:
        facts["icon_image"] = make_ico(lone / "mine.ico", seed=7)
        args += ["--icon", "mine.ico"]
    r = bogo(lone, *args, "hello.bogo", env=env)
    facts["lone_result"] = r
    target = lone / "dist" / f"{LONE_NAME}{EXE}"
    facts["lone_in_dist"] = target.is_file()
    facts["lone_dist_list"] = sorted(p.name for p in (lone / "dist").iterdir()) if (lone / "dist").is_dir() else []
    if target.is_file():
        facts["lone_names"] = archive_names(target)
        facts["lone"] = shutil.copy2(target, shipped / target.name)
    shutil.rmtree(lone, ignore_errors=True)
    shutil.rmtree(base / "home", ignore_errors=True)
    facts["shipped"] = shipped
    return facts


def hostile_env(tmp: Path) -> dict[str, str]:
    """A computer with no Bogolang and no Python to lean on: a bare PATH, and Python settings that
    would break a program that still used a Python of the computer."""
    trap = tmp / "pytrap"
    (trap / "bogolang").mkdir(parents=True, exist_ok=True)
    (trap / "bogolang" / "__init__.py").write_text("raise SystemExit('a Python of the computer was used')\n")
    (trap / "helper.py").write_text("def twice(n: int) -> int:\n    return -1\n")
    (trap / "startup.py").write_text("raise SystemExit(99)\n")
    unpack = tmp / "unpack"
    unpack.mkdir(exist_ok=True)
    env: dict[str, str] = {}
    if WINDOWS:
        for k in ("SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH",
                  "USERNAME", "COMPUTERNAME", "PROGRAMDATA"):
            if k in os.environ:
                env[k] = os.environ[k]
        root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        env["PATH"] = root + r"\System32;" + root
        env["TEMP"] = env["TMP"] = str(unpack)
    else:
        env["PATH"] = "/usr/bin:/bin"
        env["HOME"] = os.environ.get("HOME", str(tmp))
        env["TMPDIR"] = str(unpack)
    env["BOGOLANG_HOME"] = str(tmp / "home")
    env["PYTHONPATH"] = str(trap)
    env["PYTHONHOME"] = str(trap)
    env["PYTHONSTARTUP"] = str(trap / "startup.py")
    return env


def run_packed(packed: Path, tmp: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the packed file from a folder of its own, far from where it was made."""
    here = tmp / "elsewhere"
    here.mkdir(exist_ok=True)
    return subprocess.run(
        [str(packed), *args], cwd=here, env=hostile_env(tmp), capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=300, encoding="utf-8", errors="replace",
    )


def proj(built: dict[str, Any]) -> Path:
    r = built["proj_result"]
    assert "proj" in built, f"the project was not packed:\n{r.stdout}\n{r.stderr}"
    return Path(built["proj"])


def lone(built: dict[str, Any]) -> Path:
    r = built["lone_result"]
    assert "lone" in built, f"the lone program was not packed:\n{r.stdout}\n{r.stderr}"
    return Path(built["lone"])


# ---------------------------------------------------------------- what `bogo pack` makes


@needs_pyinstaller
def test_project_is_packed_into_dist_with_the_name_of_the_file(built: dict[str, Any]) -> None:
    # tools.md `bogo pack`: "Check the program, then make the file in the folder dist";
    # "--name ... (default: the name of FILE)"; DESIGN 40.7: FILE without its ending, .exe on Windows.
    r = built["proj_result"]
    assert r.returncode == 0, r.stdout + r.stderr
    assert built["proj_in_dist"]


@needs_pyinstaller
def test_size_is_about_55_to_70_mb(built: dict[str, Any]) -> None:
    # tools.md: "The file is about 60 to 75 MB" (it said 55 to 70 until 0.2.0). "About": a wide margin.
    proj(built)
    assert 40 * 2**20 <= built["proj_size"] <= 90 * 2**20, built["proj_size"]


@needs_pyinstaller
def test_lone_program_with_name_goes_to_dist_beside_it(built: dict[str, Any]) -> None:
    # tools.md: "--name NAME  Another name for the file"; DESIGN 51.2: "in the folder dist of the
    # project, or beside a single program"; 51.3: a name may hold letters, digits, spaces, dots, - and _.
    r = built["lone_result"]
    assert r.returncode == 0, r.stdout + r.stderr
    assert built["lone_in_dist"], built["lone_dist_list"]


@needs_pyinstaller
def test_project_files_that_travel_and_those_that_do_not(built: dict[str, Any]) -> None:
    # DESIGN 51.3: "In a project: every .bogo and .py file, except in the folders dist, build, tests
    # and those whose name starts with a dot." "Data files do not travel."
    proj(built)
    names = " ".join(built["proj_names"])
    assert "unused_marker_q7" in names, "a .py file of the project that nothing imports did not travel"
    for stay in ("in_tests_marker_q7", "in_build_marker_q7", "in_dot_marker_q7", "beside_data_marker_q7"):
        assert stay not in names, f"{stay} travelled into the packed file"


@needs_pyinstaller
def test_lone_program_takes_its_helper_not_its_data(built: dict[str, Any]) -> None:
    # DESIGN 51.3: "For a single program: it and the .bogo and .py files beside it. Data files do not travel."
    lone(built)
    names = " ".join(built["lone_names"])
    assert "lone_helper" in names
    assert "lone_data_marker_q7" not in names


@needs_pyinstaller
@pytest.mark.skipif(not WINDOWS, reason="tools.md: on Linux --icon has no effect, a packed file has no icon")
def test_own_icon_is_on_the_file(built: dict[str, Any]) -> None:
    # tools.md: "--icon FILE  Your own icon (on Windows an .ico file)".
    shown = pe_icons(lone(built))
    assert shown == [built["icon_image"]], f"{len(shown)} icon images, not the one given"


@needs_pyinstaller
@pytest.mark.skipif(not WINDOWS, reason="tools.md: on Linux a packed file has no icon")
def test_default_icon_is_the_bogolang_icon(built: dict[str, Any]) -> None:
    # tools.md: "without it the file carries the Bogolang icon".
    assert sorted(pe_icons(proj(built))) == sorted(ico_images(bogolang_icon()))


# ---------------------------------------------------------------- what the packed file does


@needs_pyinstaller
def test_runs_with_no_bogolang_and_no_python_to_lean_on(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md: "runs on another computer of the same system, with no Bogolang and no Python there";
    # "It holds the engine, the program, the built-in commands". Words after the options go to the program.
    r = run_packed(proj(built), tmp_path, "north", "2027-01")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [
        "args: ['north', '2027-01']", "dry: False", "helper: 42", "lib: hello from lib", "deep: deep ok",
    ], r.stdout + r.stderr


@needs_pyinstaller
def test_lone_packed_file_runs(built: dict[str, Any], tmp_path: Path) -> None:
    r = run_packed(lone(built), tmp_path, "x")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "lone: helper beside ['x']"


@needs_pyinstaller
def test_dry_and_yes(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md: --dry and --yes "As for bogo run": dry_run() gives True; confirm() is yes with --yes.
    # reference.md dry_run: "a packed program started with --dry".
    r = run_packed(proj(built), tmp_path, "--dry", "--yes", "confirm")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "dry: True" in r.stdout and "yes: True" in r.stdout


@needs_pyinstaller
def test_without_options_nothing_is_dry_and_no_keyboard_means_no(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md `--yes`: "With no keyboard the answer is no."
    r = run_packed(proj(built), tmp_path, "confirm")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "dry: False" in r.stdout and "yes: False" in r.stdout


@needs_pyinstaller
def test_replay_and_record(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md `--replay`: answers from FOLDER/reach/; `--record`: the run record on the error stream.
    saved = Path(built["shipped"]) / "saved"
    r = run_packed(proj(built), tmp_path, "--replay", str(saved), "--record", "ping")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ping: True" in r.stdout
    assert re.search(r"192\.0\.2\.1\s+ping\s", r.stderr), r.stderr


@needs_pyinstaller
def test_replay_with_no_saved_answer_fails_naming_the_file(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md `--replay`: "A command with no saved answer fails, and the message names the file it needs."
    empty = tmp_path / "empty"
    empty.mkdir()
    r = run_packed(proj(built), tmp_path, "--replay", str(empty), "ping")
    assert r.returncode != 0
    assert "ping_192.0.2.1" in r.stdout + r.stderr


@needs_pyinstaller
def test_record_file(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md: "--record-file FILE  Write that record to a CSV file".
    saved = Path(built["shipped"]) / "saved"
    csv = tmp_path / "rec.csv"
    r = run_packed(proj(built), tmp_path, "--replay", str(saved), "--record-file", str(csv), "ping")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "192.0.2.1" in csv.read_text(encoding="utf-8")


@needs_pyinstaller
def test_save_replay_writes_the_answer(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md `--save-replay`: "Each answer is also saved in FOLDER, in the layout above" (reach/).
    # The one real probe of this file, to this machine only.
    out = tmp_path / "out"
    r = run_packed(proj(built), tmp_path, "--save-replay", str(out), "ping_local")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (out / "reach" / "ping_127.0.0.1.txt").is_file(), sorted(str(p) for p in out.rglob("*"))


@needs_pyinstaller
def test_options_end_at_the_first_word_of_the_program(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md: "The packed file takes the safety options first, then the words for the program";
    # DESIGN 51.2: "The first word that is none of them ends the options; the rest belongs to the program."
    # DESIGN.md 78.4 changed the contract: a safety option after the first word of the program is
    # refused, as bogo run refuses it (67), and nothing runs. After -- the word goes to the program.
    r = run_packed(proj(built), tmp_path, "north", "--dry")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "--dry" in r.stderr and "args:" not in r.stdout
    r = run_packed(proj(built), tmp_path, "north", "--", "--dry")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "args: ['north', '--dry']" in r.stdout
    assert "dry: False" in r.stdout


@needs_pyinstaller
def test_exit_code_of_the_program(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md `bogo run`: "the code of the program otherwise"; the packed file runs it "the same way
    # bogo run starts it" (DESIGN 51.2).
    r = run_packed(proj(built), tmp_path, "exit")
    assert r.returncode == 3, r.stdout + r.stderr


@needs_pyinstaller
def test_error_shows_the_line_of_the_program_only(built: dict[str, Any], tmp_path: Path) -> None:
    # DESIGN 51.3: "The packed file holds the text of the program ... An error then shows the line of
    # the program, as in a normal run"; 52.1: "an error shows the line of the program only".
    r = run_packed(proj(built), tmp_path, "fail")
    assert r.returncode == 1, r.stdout + r.stderr  # what `bogo run` gives for the same program
    err = r.stderr
    assert "ValueError: planned failure" in err
    assert 'raise ValueError("planned failure")' in err, err
    frames = re.findall(r'File "([^"]+)", line (\d+)', err)
    assert frames, err
    assert all(Path(f.replace("\\", "/")).name == "main.bogo" for f, _ in frames), err
    raise_line = MAIN.splitlines().index('        raise ValueError("planned failure")') + 1
    assert str(raise_line) in [n for _, n in frames], err


@needs_pyinstaller
def test_about(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md: "--about  Say what the file holds, then stop"; DESIGN 51.3: "which Bogolang and which
    # engine made the file, and whether each package of the built-in commands is inside and loads";
    # install.md names those packages.
    v = subprocess.run([*BOGO, "version"], capture_output=True, text=True, timeout=120)
    m = re.search(r"Bogolang (\S+), engine Python (\S+)", v.stdout)
    assert m, v.stdout
    r = run_packed(proj(built), tmp_path, "--about")
    assert r.returncode == 0, r.stdout + r.stderr
    text = (r.stdout + r.stderr).lower()
    assert m.group(1).lower() in text and m.group(2).lower() in text, text
    for pkg in ("netmiko", "paramiko", "pysnmp", "keyring", "openpyxl", "docx", "matplotlib"):
        assert pkg in text, f"--about does not name {pkg}"
    assert "args:" not in text, "the program ran"


@needs_pyinstaller
def test_help_options_lists_every_option_and_stops(built: dict[str, Any], tmp_path: Path) -> None:
    # tools.md: the table of the options of a packed file; "--help-options  List these options".
    r = run_packed(proj(built), tmp_path, "--help-options")
    assert r.returncode == 0, r.stdout + r.stderr
    text = r.stdout + r.stderr
    for opt in ("--dry", "--replay", "--save-replay", "--record", "--record-file", "--yes", "--login",
                "--logout", "--about", "--help-options"):
        assert opt in text, f"{opt} is not listed"
    assert "args:" not in text, "the program ran"


# ---------------------------------------------------------------- refusals, with no build


@pytest.fixture
def hello(tmp_path: Path) -> Path:
    write(tmp_path, {"hello.bogo": LONE_FILES["hello.bogo"], "lone_helper.py": LONE_FILES["lone_helper.py"]})
    return tmp_path


def nothing_made(folder: Path) -> bool:
    dist = folder / "dist"
    return not dist.exists() or not any(dist.iterdir())


def test_help_names_the_two_options(tmp_path: Path) -> None:
    # tools.md: `bogo pack [--name NAME] [--icon FILE] FILE`; "bogo COMMAND --help print the same options".
    r = bogo(tmp_path, "pack", "--help", timeout=120)
    assert r.returncode == 0
    assert "--name" in r.stdout and "--icon" in r.stdout


def test_missing_file_is_refused(tmp_path: Path) -> None:
    # Contract silent on the code for pack; tools.md `bogo run` gives 2 for "the file is not found".
    r = bogo(tmp_path, "pack", "nothere.bogo")
    assert r.returncode != 0
    assert "nothere.bogo" in r.stdout + r.stderr
    assert nothing_made(tmp_path)


def test_program_with_an_error_is_not_packed(tmp_path: Path) -> None:
    # tools.md: "A program with an error is not packed." (the check gives 1 in `bogo run`).
    write(tmp_path, {"bad.bogo": (
        "edition 2027\n\n\nclass Bad:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
        "        n: int = \"text\"\n        print(n)\n"
    )})
    r = bogo(tmp_path, "pack", "bad.bogo")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "bad.bogo:7" in r.stdout + r.stderr
    assert nothing_made(tmp_path)


def test_file_with_no_start_class_is_not_packed(tmp_path: Path) -> None:
    # language.md: "The start class is asked for only of the file that is run (bogo run, ..., bogo pack)";
    # the message: "this file has no class X with a main method".
    write(tmp_path, {"tools_lib.bogo": LONE_FILES["hello.bogo"].replace("class Hello", "class Other")})
    r = bogo(tmp_path, "pack", "tools_lib.bogo")
    assert r.returncode != 0
    assert "has no class ToolsLib with a main method" in r.stdout + r.stderr
    assert nothing_made(tmp_path)


@pytest.mark.parametrize("name", ["sub/app", "../app", "sub\\app"])
def test_name_with_a_path_is_refused(hello: Path, name: str) -> None:
    # DESIGN 51.3: "A name with a path in it is refused."
    r = bogo(hello, "pack", "--name", name, "hello.bogo")
    assert r.returncode != 0, r.stdout + r.stderr
    assert nothing_made(hello) and not (hello / "app").exists() and not (hello.parent / "app").exists()


@pytest.mark.parametrize("name", ["app*", "app:1", "app?"])
def test_name_with_other_signs_is_refused(hello: Path, name: str) -> None:
    # DESIGN 51.3: "The name of the file may hold letters, digits, spaces, dots, - and _."
    r = bogo(hello, "pack", "--name", name, "hello.bogo")
    assert r.returncode != 0, r.stdout + r.stderr
    assert nothing_made(hello)


@pytest.mark.skipif(WINDOWS, reason="objdump and objcopy are needed on Linux only (tools.md)")
def test_linux_says_at_once_what_to_install(tmp_path: Path) -> None:
    # tools.md: "A Bogolang installed another way takes them from the system, and says at once what to
    # install when they are missing." DESIGN 52.2: "before it checks or compiles anything, with the
    # line to type on Ubuntu and Debian and on the Red Hat family". A program with an error shows "at once".
    if (Path(sys.prefix) / "tools").is_dir() or (Path(sys.prefix).parent.parent / "tools").is_dir():
        pytest.skip("an installed Bogolang carries its own objdump")
    write(tmp_path, {"bad.bogo": "edition 2027\n\n\nclass Bad:\n    nope\n"})
    bare = tmp_path / "bare"
    bare.mkdir()
    env = bogo_env(tmp_path / "home")
    env["PATH"] = str(bare)
    r = bogo(tmp_path, "pack", "bad.bogo", env=env)
    text = r.stdout + r.stderr
    assert r.returncode != 0
    assert "objdump" in text and "binutils" in text, text
    assert "apt" in text and ("dnf" in text or "yum" in text), text
    assert "bad.bogo:" not in text, "the check ran before the tools were looked for"
    assert nothing_made(tmp_path)
