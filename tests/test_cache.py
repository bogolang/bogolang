"""The cache of lone programs (DESIGN.md 77): what it gives back is right, and it stays bounded.

The proofs of 77.2 run the real command, `bogo check`, in its own process, with a Bogolang home
in a temporary folder. The second proof first failed within one second, on every layout
(DESIGN.md 77.4); the generated files now get a time made from their text, and it passes."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import in_main

REPO = Path(__file__).resolve().parent.parent
DAY = 24 * 3600

# Two programs with the same file name, each with its own mistake at its own line.
WRONG_A = in_main("gw: IP = 192.0.2.1\nspeed: Rate = gw\nprint(speed)")  # line 6
WRONG_B = in_main("gw: IP = 192.0.2.1\nprint(gw)\nn: int = 'x'\nprint(n)")  # line 7
RIGHT = in_main("gw: IP = 192.0.2.1\nprint(gw)")
# The same size, one right and one wrong.
GOOD = in_main("x: int = 12\nprint(x)")
BAD = in_main("x: str = 12\nprint(x)")
_ERROR = re.compile(r"^(.*):(\d+):\d+: error: ", re.M)


def _env(home: Path) -> dict[str, str]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"}
    env["BOGOLANG_HOME"] = str(home)
    return env


def _start(file: Path, home: Path) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-m", "bogolang", "check", str(file)], cwd=file.parent,
                            env=_env(home), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")


Result = tuple[int, set[tuple[Path, int]], str]


def _errors(p: subprocess.Popen[str]) -> Result:
    """The exit code, the (file, line) of every error, and the full output of a finished check."""
    out, err = p.communicate(timeout=300)
    found = {(Path(m[1]).resolve(), int(m[2])) for m in _ERROR.finditer(err)}
    return p.returncode, found, out + err


def _check(file: Path, home: Path) -> Result:
    return _errors(_start(file, home))


def _same(got: Result, want: tuple[int, set[tuple[Path, int]]]) -> None:
    """A check gave the exit code and the mistakes wanted. If not, the message holds its full output."""
    assert got[:2] == want, f"got {got[:2]}, wanted {want}\n--- full output of the check ---\n{got[2]}"


def _program(folder: Path, text: str, name: str = "main.bogo") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_text(text, encoding="utf-8")
    return f.resolve()


# 77.2, first proof: two programs of the same name, checked in turn
# =============================================================================================

def test_same_name_in_two_folders(tmp_path: Path) -> None:
    home = tmp_path / "home"
    a = _program(tmp_path / "a", WRONG_A)
    b = _program(tmp_path / "b", WRONG_B)
    for _ in range(3):
        _same(_check(a, home), (1, {(a, 6)}))
        _same(_check(b, home), (1, {(b, 7)}))
    # The very same text in another folder: the type checker keeps its messages with the path they
    # were found at, so this one gave the mistake at the path of the other folder (found 2026-11-23).
    same = _program(tmp_path / "same", WRONG_A)
    for _ in range(2):
        _same(_check(same, home), (1, {(same, 6)}))
        _same(_check(a, home), (1, {(a, 6)}))
    right = _program(tmp_path / "c", RIGHT)
    for _ in range(3):
        _same(_check(right, home), (0, set()))
        _same(_check(a, home), (1, {(a, 6)}))


# 77.2, second proof: a change between two checks is seen
# =============================================================================================

def test_change_is_seen(tmp_path: Path) -> None:
    home = tmp_path / "home"
    f = _program(tmp_path / "p", GOOD)
    assert len(GOOD) == len(BAD)
    stamp = f.stat().st_mtime
    for text, want in ((GOOD, (0, set())), (BAD, (1, {(f, 5)})), (GOOD, (0, set())),
                       (WRONG_A, (1, {(f, 6)})), (GOOD, (0, set()))):
        f.write_text(text, encoding="utf-8")
        if len(text) == len(GOOD):
            os.utime(f, (stamp, stamp))  # the same size and the same time as the first text
        _same(_check(f, home), want)


@pytest.mark.parametrize("lone", [True, False], ids=["lone", "project"])
def test_change_within_one_second_is_seen(tmp_path: Path, lone: bool) -> None:
    """Checks of the same program within one second, each after a change of the same size
    (DESIGN.md 77.4: before the fix, 7 of 14 gave the old answer). The command needs more than a
    second to start, so this is done in this process: on the shared cache, and on the own cache
    of a project made by bogo new."""
    from bogolang import checker, project

    if lone:
        root = tmp_path / "p"
        f = _program(root, GOOD)
        gen = project.home() / "cache" / "x" / "gen"
    else:
        p = project.new(tmp_path, "demo")
        root, gen = p.root, p.root / ".bogo" / "gen"
        f = _program(root, GOOD)
    checker.build(f, root, gen, lone=lone)
    same, wrong, before = 0, [], -1
    for n in range(24):
        text = GOOD if n % 2 else BAD
        f.write_text(text, encoding="utf-8")
        now = int(time.time())
        same += now == before
        before = now
        if checker.build(f, root, gen, lone=lone).ok != (text is GOOD):
            wrong.append(n)
    if not same:
        pytest.skip("no two checks fell within the same second")
    assert not wrong, f"checks {wrong} gave the answer of the text before"


# 77.2, third proof: two checks at the same moment
# =============================================================================================

def test_checks_at_once(tmp_path: Path) -> None:
    """Four checks started together, each round on a new empty home, so all four would fill the
    shared cache at once. Found on Linux on 2026-11-23: the type checker then failed with
    "sqlite3.OperationalError: database is locked". The lock of the cache makes them wait."""
    texts = [(WRONG_A, {6}), (WRONG_B, {7}), (RIGHT, set()), (WRONG_A, {6})]
    for n in range(10):
        home = tmp_path / f"home{n}"
        files = [_program(tmp_path / f"r{n}p{i}", text) for i, (text, _) in enumerate(texts)]
        started = [_start(f, home) for f in files]
        for f, p, (_, want) in zip(files, started, texts):
            _same(_errors(p), (1 if want else 0, {(f, line) for line in want}))


_PROJECT_CHECK = ("import sys\nfrom pathlib import Path\nfrom bogolang import checker\nfrom bogolang.diag import render\n"
                  "f = Path(sys.argv[1]).resolve()\n"
                  "b = checker.build(f, f.parent, f.parent / '.bogo' / 'gen', project_edition='2027')\n"
                  "for d in b.diags:\n    print(render(d), file=sys.stderr)\nsys.exit(0 if b.ok else 1)\n")


def test_one_project_checked_at_once(tmp_path: Path) -> None:
    """The same project checked four times at once. Before the lock this failed both ways: the
    database of the type checker was locked (seen on Linux), and one check emptied the generated
    files of another (seen on Windows: "the type checker failed"). A check through bogo check
    would first make the project's environment, so this calls the checker as bogo check does."""
    for n in range(10):
        f = _program(tmp_path / f"proj{n}", WRONG_A)
        (f.parent / "bogo.toml").write_text('[project]\nname = "p"\nedition = "2027"\nengine = "3.15"\n',
                                            encoding="utf-8")
        started = [subprocess.Popen([sys.executable, "-c", _PROJECT_CHECK, str(f)], cwd=f.parent,
                                    env=_env(tmp_path / "home"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace") for _ in range(4)]
        for p in started:
            _same(_errors(p), (1, {(f, 6)}))


_HOLD = ("import sys, time\nfrom pathlib import Path\nfrom bogolang import checker\n"
         "with checker._lock(Path(sys.argv[1]), 0) as got:\n    print('held' if got else 'not held', flush=True)\n"
         "    time.sleep(600)\n")


def test_a_lock_never_let_go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another process holds the lock and never lets go: the check waits, then goes on with a
    cache of its own, gives the right answer, and leaves no such cache behind."""
    import tempfile

    from bogolang import checker, project

    lock = project.home() / "cache" / "mypy.lock"
    holder = subprocess.Popen([sys.executable, "-c", _HOLD, str(lock)], env=_env(project.home()),
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        monkeypatch.setattr(checker, "LOCK_WAIT", 0.5)
        before = set(Path(tempfile.gettempdir()).glob("bogo-mypy-*"))
        f = _program(tmp_path / "p", WRONG_A)
        t = time.monotonic()
        b = checker.build(f, f.parent, project.home() / "cache" / "held" / "gen", lone=True)
        assert {(d.path.resolve(), d.line) for d in b.diags if d.level == "error"} == {(f, 6)}
        assert time.monotonic() - t >= 0.5
        assert set(Path(tempfile.gettempdir()).glob("bogo-mypy-*")) == before
    finally:
        holder.kill()
        holder.wait()


# More proofs of the shared cache: many folders write one cache
# =============================================================================================

SIX = [RIGHT, WRONG_A, WRONG_B, GOOD, BAD, in_main("n: int = 1\nm: str = n\nprint(m)")]
SIX_WANT = [set(), {6}, {7}, set(), {5}, {6}]


def test_six_programs_twice(tmp_path: Path) -> None:
    home = tmp_path / "home"
    files = [_program(tmp_path / f"f{n}", text) for n, text in enumerate(SIX)]
    for _ in range(2):
        for f, want in zip(files, SIX_WANT):
            _same(_check(f, home), (1 if want else 0, {(f, line) for line in want}))


HELPER_A = "edition 2027\nclass Helper:\n    @staticmethod\n    def value() -> int:\n        return 1\n"
HELPER_B = "edition 2027\nclass Helper:\n    @staticmethod\n    def value() -> str:\n        return 'one'\n"
USES_INT = in_main("n: int = Helper.value()\nprint(n)", top="from helper import Helper")  # line 6 if wrong


@pytest.mark.parametrize("suffix", [".bogo", ".py"])
def test_helpers_of_the_same_name(tmp_path: Path, suffix: str) -> None:
    """Two folders, each with its own helper of the same name: each check sees its own helper."""
    home = tmp_path / "home"
    a = _program(tmp_path / "a", USES_INT)
    b = _program(tmp_path / "b", USES_INT)
    for folder, text in ((a.parent, HELPER_A), (b.parent, HELPER_B)):
        if suffix == ".py":
            text = text.replace("edition 2027\n", "")
        (folder / f"helper{suffix}").write_text(text, encoding="utf-8")
    for _ in range(2):
        _same(_check(a, home), (0, set()))
        _same(_check(b, home), (1, {(b, 6)}))


# DESIGN.md 82: runs at once in one folder. The folder gen is shared and is never emptied
# =============================================================================================

SLEEPY = ("edition 2027\nimport time\nclass A:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
          "        time.sleep(1.5)\n        from helper import Helper\n        print('A', Helper.value())\n")


def _plain(name: str) -> str:
    return in_main(f"print('{name}')", name=name)


def _run(folder: Path, name: str, home: Path) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-m", "bogolang", "run", f"{name}.bogo"], cwd=folder,
                            env=_env(home), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")


def _ended(p: subprocess.Popen[str], want: str) -> None:
    out, err = p.communicate(timeout=300)
    assert (p.returncode, out.strip()) == (0, want), f"exit {p.returncode}, out {out!r}\n{err}"


def test_runs_at_once_in_one_folder(tmp_path: Path) -> None:
    """Found in real use on 2026-11-24 (DESIGN.md 81.2): two programs of one folder started
    together, and the first crashed: the build of the second emptied the generated files they
    share. 5 failures of 5 before the cure. Here, each round: A sleeps, then imports a helper
    lazily; B and a second run of A start while A is built; C is built while A sleeps."""
    for n in range(3):
        folder = tmp_path / f"r{n}"
        _program(folder, SLEEPY, "A.bogo")
        _program(folder, _plain("B"), "B.bogo")
        _program(folder, _plain("C"), "C.bogo")
        _program(folder, HELPER_A, "helper.bogo")
        runs = [(_run(folder, "A", tmp_path / "home"), "A 1")]
        time.sleep(0.3)
        runs += [(_run(folder, "B", tmp_path / "home"), "B"), (_run(folder, "A", tmp_path / "home"), "A 1")]
        time.sleep(1.0)
        runs.append((_run(folder, "C", tmp_path / "home"), "C"))
        for p, want in runs:
            _ended(p, want)


@pytest.mark.parametrize("lone", [True, False], ids=["lone", "project"])
def test_a_lazy_import_after_another_build(tmp_path: Path, lone: bool) -> None:
    """A long run imports a file of its folder late, after another program of the folder was
    built: the generated file it needs is still there. In this process, as test_change_within_one_second."""
    from bogolang import checker, project

    if lone:
        root, gen = tmp_path / "p", project.home() / "cache" / "lazy" / "gen"
    else:
        p = project.new(tmp_path, "demo")
        root, gen = p.root, p.root / ".bogo" / "gen"
    a = _program(root, SLEEPY, "A.bogo")
    _program(root, HELPER_A, "helper.bogo")
    b = _program(root, _plain("B"), "B.bogo")
    assert checker.build(a, root, gen, lone=lone, main=True).ok
    assert checker.build(b, root, gen, lone=lone, main=True).ok
    assert (gen / "A.py").is_file() and (gen / "helper.py").is_file()


@pytest.mark.parametrize("lone", [True, False], ids=["lone", "project"])
def test_no_stale_module(tmp_path: Path, lone: bool) -> None:
    """What the emptying of gen gave (DESIGN.md 77, 82) still holds: the type checker reads a folder
    of its own, emptied at each check, so a source removed or renamed is not found by a later
    check. gen is not emptied: a file whose text did not change is not written again, and a check
    with an error leaves the last clean text in place."""
    from bogolang import checker, project

    if lone:
        root, gen = tmp_path / "p", project.home() / "cache" / "stale" / "gen"
    else:
        p = project.new(tmp_path, "demo")
        root, gen = p.root, p.root / ".bogo" / "gen"
    main = _program(root, USES_INT, "main.bogo")
    helper = _program(root, HELPER_A, "helper.bogo")
    assert checker.build(main, root, gen, lone=lone, main=True).ok
    ident = (gen / "main.py").stat().st_ino
    assert checker.build(main, root, gen, lone=lone, main=True).ok
    assert (gen / "main.py").stat().st_ino == ident, "the same text was written again"
    helper.rename(root / "helper2.bogo")
    b = checker.build(main, root, gen, lone=lone, main=True)
    assert not b.ok, "the check found the module of a source that is gone"
    assert not (gen.with_name("gen-check") / "helper.py").exists()
    assert (gen / "main.py").stat().st_ino == ident, "a check with an error changed what the runs read"


# 77.1: the removal rule
# =============================================================================================

def _folders(home: Path, ages: list[float]) -> list[Path]:
    """Folders under the cache, each last used that many days ago."""
    made = []
    for n, age in enumerate(ages):
        d = home / "cache" / f"old{n:04d}"
        (d / "gen").mkdir(parents=True)
        (d / "gen" / "main.py").write_text("x = 1\n", encoding="utf-8")
        t = time.time() - age * DAY
        os.utime(d, (t, t))
        made.append(d)
    return made


def test_old_folders_removed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    old, recent = _folders(home, [31, 5])
    f = _program(tmp_path / "p", RIGHT)
    _same(_check(f, home), (0, set()))
    assert not old.exists() and recent.exists()


def test_only_200_kept(tmp_path: Path) -> None:
    home = tmp_path / "home"
    made = _folders(home, [1 + n / 100 for n in range(200)])  # the last is the oldest
    f = _program(tmp_path / "p", RIGHT)
    _same(_check(f, home), (0, set()))
    assert not made[-1].exists() and all(d.exists() for d in made[:-1])
    assert len([d for d in (home / "cache").iterdir() if d.is_dir() and d.name != "mypy"]) == 200
    assert (home / "cache" / "mypy").is_dir()


def test_old_layout_loses_its_own_cache(tmp_path: Path) -> None:
    home = tmp_path / "home"
    f = _program(tmp_path / "p", RIGHT)
    _same(_check(f, home), (0, set()))
    mine = next(d for d in (home / "cache").iterdir() if d.is_dir() and d.name != "mypy")
    (mine / "mypy_cache" / "3.15").mkdir(parents=True)  # as 0.1.0 left it
    _same(_check(f, home), (0, set()))
    assert not (mine / "mypy_cache").exists() and (mine / "gen").is_dir()


def test_no_removal_when_the_folder_is_known(tmp_path: Path) -> None:
    """Only a check that makes a new folder removes others. A folder is marked used at each check."""
    home = tmp_path / "home"
    f = _program(tmp_path / "p", RIGHT)
    _same(_check(f, home), (0, set()))
    mine = next(d for d in (home / "cache").iterdir() if d.is_dir() and d.name != "mypy")
    os.utime(mine, (0, 0))
    old, = _folders(home, [40])
    _same(_check(f, home), (0, set()))
    assert old.exists() and time.time() - mine.stat().st_mtime < DAY


def test_held_or_missing_folder_passed_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import cli

    top = tmp_path / "cache"
    held, gone = _folders(tmp_path, [40, 40])
    with open(held / "gen" / "main.py", encoding="utf-8"):  # held open: Windows refuses to remove it
        real = Path.iterdir
        monkeypatch.setattr(Path, "iterdir", lambda self: iter([*real(self), top / "never-there"]))
        cli._prune(top, top / "mine")
    assert not gone.exists()


def test_the_folder_being_checked_is_kept(tmp_path: Path) -> None:
    from bogolang import cli

    mine, other = _folders(tmp_path, [40, 40])
    shared = tmp_path / "cache" / "mypy"
    shared.mkdir()
    t = time.time() - 400 * DAY
    os.utime(shared, (t, t))
    cli._prune(tmp_path / "cache", mine, keep=1)
    assert mine.exists() and shared.exists() and not other.exists()


def test_nothing_outside_the_cache(tmp_path: Path) -> None:
    """A link in the cache that points elsewhere is not followed: what it points to stays."""
    from bogolang import cli

    outside = tmp_path / "outside"
    (outside / "keep").mkdir(parents=True)
    (outside / "keep" / "file.txt").write_text("mine", encoding="utf-8")
    top = tmp_path / "cache"
    top.mkdir()
    link = top / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name == "nt":  # a junction needs no special right on Windows
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
        if not link.exists():
            pytest.skip("this system does not let this user make a link")
    t = time.time() - 40 * DAY
    os.utime(outside, (t, t))  # old, seen through the link
    try:
        os.utime(link, (t, t), follow_symlinks=False)
    except NotImplementedError:
        pass  # Windows cannot set the time of the link itself
    cli._prune(top, top / "mine")
    assert (outside / "keep" / "file.txt").read_text(encoding="utf-8") == "mine"


# 77.3: the tests have a home of their own
# =============================================================================================

def test_tests_have_their_own_home() -> None:
    real = Path.home() / ".bogolang"
    assert Path(os.environ["BOGOLANG_HOME"]).resolve() != real.resolve()
