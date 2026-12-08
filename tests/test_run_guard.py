"""An option of bogo written after the file is refused before anything runs (DESIGN.md 67).

Without the guard, `bogo run FILE --replay saved` gives `--replay` to the program and runs live.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import in_main

REPO = Path(__file__).resolve().parent.parent
PROGRAM = in_main('Path("ran.txt").write_text("ran")\nprint(args)', name="Page", top="from pathlib import Path")


def bogo(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=180)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "page.bogo").write_text(PROGRAM, encoding="utf-8", newline="\n")
    (tmp_path / "saved").mkdir()
    return tmp_path


@pytest.mark.parametrize("late", [
    ["--replay", "saved"], ["--dry"], ["--replay=saved"], ["--yes"], ["--record"], ["--save-replay", "x"],
    ["--record-file", "r.csv"], ["one", "--dry"], ["--replay", "saved", "--dry"],
])
def test_an_option_after_the_file_runs_nothing(folder: Path, late: list[str]) -> None:
    for start in (["run", "page.bogo"], ["page.bogo"]):  # the long form and the short one
        r = bogo(folder, *start, *late)
        assert r.returncode == 2, r.stdout + r.stderr
        assert "stands after the file" in r.stderr and "Nothing was run" in r.stderr
        assert r.stdout == "" and not (folder / "ran.txt").exists()


def test_options_before_the_file_and_plain_words_after_it_still_work(folder: Path) -> None:
    r = bogo(folder, "run", "--replay", "saved", "--dry", "page.bogo", "one", "-v", "--verbose", "two")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "['one', '-v', '--verbose', 'two']"  # words that are not options of bogo pass


def test_after_two_dashes_the_program_gets_the_very_word(folder: Path) -> None:
    r = bogo(folder, "run", "--replay", "saved", "page.bogo", "one", "--", "--dry", "--replay", "x")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "['one', '--dry', '--replay', 'x']"
    # also when -- stands right after the file, and in the short form of the command
    r = bogo(folder, "run", "--replay", "saved", "page.bogo", "--", "--dry")
    assert r.returncode == 0 and r.stdout.strip() == "['--dry']", r.stderr
    r = bogo(folder, "page.bogo", "--", "--yes", "--", "x")
    assert r.returncode == 0 and r.stdout.strip() == "['--yes', '--', 'x']", r.stderr  # only the first -- is taken
