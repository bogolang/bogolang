"""The conformance set (DESIGN.md 68.2): the programs of the folder conformance, each tied to a
rule of docs/language-reference.md, each with what must happen. conformance/README.md gives the
format. A case marked `# open: A` or `# open: B` is a known disagreement between the reference
and the code: it is run as a strict expected failure, so it fails loudly the day it passes.

Each case costs one to three `bogo` processes. They are started a few at a time, once, for the
cases that pytest selected (BOGO_CONFORMANCE_WORKERS, 4 by default), and each test then reads
its own results.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CONF = REPO / "conformance"
REFERENCE = REPO / "docs" / "language-reference.md"
CASES = sorted(CONF.glob("[0-9]*/*.bogo"))
WORKERS = int(os.environ.get("BOGO_CONFORMANCE_WORKERS", "4"))
_LOCATED = re.compile(r'(error|warning)(?:\s+(?:(\S+\.bogo):)?(\d+))?(?:\s+"(.*)")?$')
_RUN = ("output", "raises", "prints", "not prints")
Done = subprocess.CompletedProcess[str]


def header(case: Path) -> dict[str, list[str]]:
    """The `# key: value` lines and the `# |` lines before the first line of code."""
    keys: dict[str, list[str]] = {}
    for line in case.read_text(encoding="utf-8-sig").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            break
        if line.startswith("# |"):
            keys.setdefault("|", []).append(line[4:])
        elif m := re.match(r"# (rule|says|expect|args|with|run|open): ?(.*)$", line):
            keys.setdefault(m[1], []).append(m[2].strip())
    return keys


_EXPECT_WORDS = ("ok", "only", "no warning", "output", "raises", "test ok", "test fails")


def unreadable(case: Path) -> list[str]:
    """The lines of the header that the runner cannot read. Such a line would be passed over in
    silence, so a case would test less than it says. The header ends at the first empty line: a
    comment after it belongs to the program of the case (e01)."""
    bad: list[str] = []
    for line in case.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or not line.lstrip().startswith("#"):
            break
        if line.startswith("# |"):
            continue
        m = re.match(r"# (rule|says|expect|args|with|run|open): ?(.*)$", line)
        if m is None:
            bad.append(line)
        elif m[1] == "expect":
            e = m[2].strip()
            if not (e in _EXPECT_WORDS or re.match(r"raises \S+$", e) or re.match(r'(not )?prints "(.*)"$', e)
                    or _LOCATED.match(e)):
                bad.append(line)
        elif m[1] == "rule" and not re.fullmatch(r"\d+(\.\d+)*(\s*,\s*\d+(\.\d+)*)*", m[2].strip()):
            bad.append(line)
        elif m[1] == "run" and m[2].strip() != "no-dry":
            bad.append(line)
    return bad


def rules_of_reference() -> tuple[set[str], set[str]]:
    """Every rule number of the reference, and those that are paragraphs (not headings)."""
    text = REFERENCE.read_text(encoding="utf-8")
    paragraphs = set(re.findall(r"^(\d+\.\d+(?:\.\d+)*) ", text, re.M))
    headings = set(re.findall(r"^#+ (\d+\.\d+(?:\.\d+)*) ", text, re.M))
    return paragraphs | headings, paragraphs


def cited(case: Path) -> list[str]:
    return [r.strip() for line in header(case).get("rule", []) for r in line.split(",") if r.strip()]


def bogo(folder: Path, *args: str) -> Done:
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300)


def execute(case: Path) -> dict[str, Done]:
    """Check the case in a new folder, then run it or test it when its header asks for that."""
    h = header(case)
    expect = h["expect"]
    out: dict[str, Done] = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "case"
        work.mkdir()
        shutil.copyfile(case, work / case.name)
        for extra in h.get("with", []):
            shutil.copytree(CONF / "_with" / extra, work, dirs_exist_ok=True)
        out["check"] = bogo(work, "check", "--json", case.name)
        if any(e.startswith(_RUN) for e in expect):
            replay = next((p for p in (work / "saved", case.parent / "saved") if p.is_dir()), Path(tmp) / "empty")
            replay.mkdir(exist_ok=True)
            dry = [] if "no-dry" in h.get("run", []) else ["--dry"]
            words = " ".join(h.get("args", [])).split()
            out["run"] = bogo(work, "run", "--replay", str(replay), *dry, case.name, *words)
        if "test ok" in expect or "test fails" in expect:
            out["test"] = bogo(work, "test", case.name)
    return out


@pytest.fixture(scope="session")
def results(request: pytest.FixtureRequest) -> dict[Path, dict[str, Done]]:
    chosen = [i.callspec.params["case"] for i in request.session.items
              if getattr(i, "callspec", None) is not None and "case" in i.callspec.params]
    with ThreadPoolExecutor(WORKERS) as pool:
        return dict(zip(chosen, pool.map(execute, chosen)))


def _param(case: Path) -> object:
    opened = header(case).get("open")
    marks = [pytest.mark.xfail(strict=True, reason=f"open {opened[0]}")] if opened else []
    return pytest.param(case, id=case.relative_to(CONF).as_posix(), marks=marks)


def _shown(r: Done) -> str:
    return f"exit {r.returncode}\n{r.stdout}{r.stderr}"


@pytest.mark.parametrize("case", [_param(c) for c in CASES])
def test_case(case: Path, results: dict[Path, dict[str, Done]]) -> None:
    h = header(case)
    expect = h["expect"]
    done = results[case]
    r = done["check"]
    found = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]

    def located(level: str) -> list[tuple[str, int | None, str]]:
        return [(m[2] or case.name, int(m[3]) if m[3] else None, m[4] or "")
                for e in expect if (m := _LOCATED.match(e)) and m[1] == level]

    def has(level: str, file: str, line: int | None, text: str) -> bool:
        return any(f["level"] == level and Path(f["file"]).name == file and (line is None or f["line"] == line)
                   and text in f["message"] + "\n" + f.get("hint", "") for f in found)

    errors = [f for f in found if f["level"] == "error"]
    want_errors = located("error")
    if want_errors:
        assert r.returncode == 1, _shown(r)
        for file, line, text in want_errors:
            assert has("error", file, line, text), f"no error at {file}:{line} holding {text!r}\n{_shown(r)}"
        if "only" in expect:
            assert len(errors) == len(want_errors), f"other errors too\n{_shown(r)}"
    else:
        assert r.returncode == 0 and not errors, _shown(r)
    for file, line, text in located("warning"):
        assert has("warning", file, line, text), f"no warning at {file}:{line} holding {text!r}\n{_shown(r)}"
    if "no warning" in expect:
        assert not [f for f in found if f["level"] == "warning"], _shown(r)

    if "run" in done:
        r = done["run"]
        fails = bool(want_errors) or any(e.startswith("raises") for e in expect)
        assert (r.returncode != 0) == fails, _shown(r)
        for e in expect:
            if e == "output":
                assert r.stdout.splitlines() == h.get("|", []), _shown(r)
            elif e.startswith("raises "):
                assert e.split()[1] in r.stdout + r.stderr, _shown(r)
            elif m := re.match(r'(not )?prints "(.*)"$', e):
                assert (m[2] in r.stdout) != bool(m[1]), _shown(r)

    if "test" in done:
        assert (done["test"].returncode == 0) == ("test ok" in expect), _shown(done["test"])


def test_every_case_has_its_header() -> None:
    assert len(CASES) > 100
    for case in CASES:
        h = header(case)
        assert h.get("rule") and h.get("says") and h.get("expect"), case.name
        assert all(v in ("A", "B") or v.startswith(("A ", "B ")) for v in h.get("open", [])), case.name


def test_every_header_line_is_read() -> None:
    bad = [f"{c.relative_to(CONF).as_posix()}: {line}" for c in CASES for line in unreadable(c)]
    assert bad == [], "header lines the runner cannot read:\n" + "\n".join(bad)


def test_every_cited_rule_exists() -> None:
    known, _ = rules_of_reference()
    unknown = sorted({f"{c.name}: {r}" for c in CASES for r in cited(c) if r not in known})
    assert unknown == []


def test_every_rule_of_sections_3_to_8_has_a_case() -> None:
    _, paragraphs = rules_of_reference()
    wanted = {r for r in paragraphs if 3 <= int(r.split(".")[0]) <= 8}
    covered = {r for c in CASES for r in cited(c)}
    missing = sorted(wanted - covered, key=lambda r: [int(p) for p in r.split(".")])
    assert missing == [], f"rules with no case: {', '.join(missing)}"
