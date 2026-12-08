"""DESIGN.md 87.6: what the pages show is made again and compared.

The pages are not marked. The folder tests/page_outputs says, for each fenced block of a page that
is not a block of code, what it is:

- made again: the program that makes it (a block of code of the page, or a file of the folder), the
  files it reads, its saved answers and the command. The block must stand in the output, line for
  line, as in tests/test_examples.py;
- compared by the example tests (tests/test_examples.py);
- not an output: a command, a form of the syntax, a signature, a file to read;
- excused, with the reason.

A block of a page that the folder does not name fails the test, and so does an entry that names no
block. A message quoted inside a sentence (messages.toml) must stand in what this test or the
catalogue of 87.5 (tests/test_message_catalogue.py) prints, or be excused with its reason.

Each program runs in a child process of its own, one after the other, so this file stays small in
memory. Every run carries --replay and --dry, but an entry marked dry = false, which carries
--replay alone (Bernard, 2026-11-25: what only such a run prints); unsafe() refuses any other
form. Only programs that end by themselves are run: the two
examples with a watch and a listener end on their saved answers (`watch ... for 3s`, `every` with
`break`, a listener that reads a saved file), as tests/test_examples.py already runs them. A
program that would not end (`every` with no `break`, `watch` with no `for`, a listener on the
network) is only checked. Every run has a time limit, and the whole set has one too; on the limit
the child and all it started are killed.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import time
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from conftest import in_main
from test_examples import SHOWN

REPO = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent / "page_outputs"
DOCS = REPO / "docs"
# decisions.md is the history; reference.md is made from the code and compared with it by test_docs
PAGES = sorted(p for p in DOCS.glob("*.md") if p.name not in ("decisions.md", "reference.md"))
BLOCKS: list[dict[str, Any]] = tomllib.loads((HERE / "blocks.toml").read_text(encoding="utf-8"))["block"]
MESSAGES: dict[str, Any] = tomllib.loads((HERE / "messages.toml").read_text(encoding="utf-8"))

HOW = {"made", "made by a test", "example", "not output", "excused"}
ONE_RUN = 120  # seconds for one program
ALL_RUNS = 1500  # seconds for the whole set
_RUN = ("run", "shell")  # the commands that run a program
DEFAULT = "run --replay saved --dry page.bogo"


# ---------------------------------------------------------------- the blocks of the pages

def fenced(page: Path) -> list[tuple[str, int, list[str]]]:
    """Every fenced block of a page: (its info word, its line, its lines without their right end).
    A fence may be indented, as in a list."""
    out: list[tuple[str, int, list[str]]] = []
    lines = page.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        s = lines[i].lstrip()
        if s.startswith("```"):
            indent = len(lines[i]) - len(s)
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("```"):
                j += 1
            body = [x[indent:] if x[:indent].strip() == "" else x for x in lines[i + 1:j]]
            out.append((s[3:].strip(), i + 1, [x.rstrip() for x in body]))
            i = j + 1
        else:
            i += 1
    return out


def shown(page: Path) -> list[tuple[int, list[str]]]:
    """The blocks that are not code: every fence but ```bogo."""
    return [(n, b) for info, n, b in fenced(page) if not info.startswith("bogo")]


def find(page: str, first: str, nth: int = 1, code: bool = False) -> tuple[int, list[str]]:
    """The block of a page whose first line is `first` (the nth such block)."""
    blocks = [(n, b) for info, n, b in fenced(DOCS / page) if info.startswith("bogo") is code]
    hits = [(n, b) for n, b in blocks if b and b[0].rstrip() == first.rstrip()]
    assert len(hits) >= nth, f"{page} has no {'code ' if code else ''}block that starts with: {first}"
    return hits[nth - 1]


def ident(e: dict[str, Any]) -> str:
    return f"{e['page']}:{e['first'][:40]}" + (f"#{e['nth']}" if e.get("nth", 1) > 1 else "")


MADE = [e for e in BLOCKS if e["how"] == "made"]


def test_the_entries_are_well_formed() -> None:
    for e in BLOCKS:
        assert e["how"] in HOW, ident(e)
        if e["how"] in ("not output", "excused"):
            assert e.get("reason"), f"{ident(e)}: a reason is needed"
        if e["how"] == "example":
            assert SHOWN.get(e["example"]) == e["page"], f"{ident(e)}: tests/test_examples.py does not compare it"
        if e["how"] == "made by a test":
            assert callable(globals().get(e["test"])), f"{ident(e)}: no test {e['test']} in this file"
    for e in MADE + MESSAGES.get("program", []):
        assert not unsafe(e), f"{unsafe(e)}: {e}"


@pytest.mark.parametrize("e, why", [
    ({"command": "run --dry page.bogo", "dry": False}, "a run needs --replay FOLDER"),
    ({"command": "run page.bogo", "dry": False}, "a run needs --replay FOLDER"),
    ({"command": "run --replay --dry page.bogo"}, "a run needs --replay FOLDER"),
    ({"command": "run --replay saved page.bogo"}, "a run needs --dry, or the mark dry = false"),
    ({"command": "run --replay saved page.bogo", "dry": "false"}, "dry is true or false"),
    ({"command": "run --replay saved --dry page.bogo", "dry": False}, "marked dry = false and carries --dry"),
    ({"command": "run --replay saved --save-replay s page.bogo", "dry": False}, "--save-replay runs for real"),
    ({"command": "shell", "dry": False}, "a run needs --replay FOLDER"),
    ({"env": {"BOGO_REPLAY": ""}}, "an entry sets no BOGO_ setting"),
    ({"command": "run --replay saved page.bogo", "dry": False}, ""),
    ({}, ""),
], ids=range(11))
def test_the_guard_refuses_a_run_that_could_act(e: dict[str, Any], why: str) -> None:
    assert unsafe(e) == why


def test_every_block_of_the_pages_is_known() -> None:
    """87.6: a block that is neither made again, compared, not an output, nor excused fails."""
    known: dict[tuple[str, int], str] = {}
    for e in BLOCKS:
        n, _ = find(e["page"], e["first"], e.get("nth", 1))
        assert (e["page"], n) not in known, f"two entries name {e['page']}:{n}"
        known[(e["page"], n)] = e["how"]
    missing = [f"{p.name}:{n}: {b[0] if b else ''}" for p in PAGES for n, b in shown(p) if (p.name, n) not in known]
    assert missing == [], "blocks that tests/page_outputs/blocks.toml does not name:\n" + "\n".join(missing)


# ---------------------------------------------------------------- the runs

def unsafe(e: dict[str, Any]) -> str:
    """Why an entry must not run, or "". A run contacts nothing: it always reads saved answers
    (--replay FOLDER), and it carries --dry unless the entry is marked dry = false (Bernard,
    2026-11-25). A replayed run sends nothing: a change, a webhook and a mail stop at their replay
    guard (DESIGN.md 87.15). Never --save-replay, which runs for real; never a BOGO_ setting."""
    words = e.get("command", DEFAULT).split()
    if any(k.startswith("BOGO_") for k in e.get("env", {})):
        return "an entry sets no BOGO_ setting"
    if words[0] not in _RUN:
        return ""
    k = words.index("--replay") if "--replay" in words else -1
    if k < 0 or k + 1 >= len(words) or words[k + 1].startswith("-"):
        return "a run needs --replay FOLDER"
    if "--save-replay" in words:
        return "--save-replay runs for real"
    dry = e.get("dry", True)
    if dry is not True and dry is not False:
        return "dry is true or false"
    if words[0] == "shell":
        return ""
    if dry is False:
        return "" if "--dry" not in words else "marked dry = false and carries --dry"
    return "" if "--dry" in words else "a run needs --dry, or the mark dry = false"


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


def bogo(folder: Path, args: list[str], stdin: str = "", now: str = "", limit: float = ONE_RUN,
         more: dict[str, str] | None = None) -> str:
    """Run bogo in a child process; standard output and error in one text, in their order."""
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
           "NO_COLOR": "1"}
    for name in ("BOGO_NOW", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY", "BOGO_YES"):
        env.pop(name, None)
    if now:
        env["BOGO_NOW"] = now
    env.update(more or {})
    extra: dict[str, Any] = {"start_new_session": True} if os.name != "nt" else {}
    p = subprocess.Popen([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **extra)
    try:
        out, _ = p.communicate(stdin.encode("utf-8"), timeout=max(limit, 1))
    except subprocess.TimeoutExpired:
        _kill(p)
        return f"(stopped after {limit:.0f} s)"
    return out.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _prepare(e: dict[str, Any], folder: Path) -> list[str]:
    """The run folder of an entry, and the words of its command. A shared folder is made by its
    first entry and grows with the next ones."""
    if "example" in e:
        shutil.copytree(REPO / "examples" / e["example"], folder, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".bogo", "out", "__pycache__"))
    folder.mkdir(parents=True, exist_ok=True)
    if "case" in e:
        shutil.copytree(HERE / e["case"], folder, dirs_exist_ok=True)
    for name, first in e.get("files", {}).items():
        _write(folder / name, find(e["page"], first)[1])
    for name, first, nth in e.get("code_files", []):
        _write(folder / name, find(e["page"], first, nth, code=True)[1])
    if "code" in e:
        _, b = find(e["page"], e["code"], e.get("code_nth", 1), code=True)
        code = "\n".join(b) + "\n"
        text = code if code.lstrip().startswith(("edition", '"""')) else in_main(code.rstrip("\n"), name="Page")
        (folder / "page.bogo").write_text(text, encoding="utf-8", newline="\n")
    words = e.get("command", DEFAULT).split()
    if "--replay" in words:
        (folder / words[words.index("--replay") + 1]).mkdir(exist_ok=True)
    return words


_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d")
_CLOCK = re.compile(r"\b\d\d:\d\d:\d\d\b")


def echo(text: str, typed: str) -> str:
    """A terminal shows each typed line after its prompt; a pipe does not. Put them back."""
    parts = text.split(">>> ")
    lines = typed.splitlines()
    return parts[0] + "".join(">>> " + (lines[k] + "\n" if k < len(lines) else "") + p
                              for k, p in enumerate(parts[1:]))


def cover(text: str, how: list[str], folder: Path) -> str:
    """What changes from run to run, made the same on both sides (87.6)."""
    if "name" in how:  # a file of this run is shown by its name
        for f in (str(folder), str(folder.resolve())):
            text = text.replace(f + os.sep, "")
    if "path" in how:  # a folder of this run is shown as ... and its signs as on the page
        for f in (str(folder), str(folder.resolve())):
            text = text.replace(f, "...")
        text = re.sub(r"\.\.\.[^\s]*", lambda m: m[0].replace("/", "\\"), text)
    if "record" in how:  # the two time columns of the run record, and how long a command took
        text = re.sub(_STAMP.pattern + "  " + _STAMP.pattern + r"  \d+\.\d\d ", "TIME  TIME  S.SS ", text)
    if "clock" in how:  # a time of day
        text = _CLOCK.sub("HH:MM:SS", text)
    if "moment" in how:  # a moment shown in the zone of the computer
        text = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \S+", "MOMENT", text)
    return text


_DEADLINE: list[float] = []


def make(e: dict[str, Any], folder: Path) -> str:
    if not _DEADLINE:
        _DEADLINE.append(time.monotonic() + ALL_RUNS)
    if unsafe(e):  # the second lock: an entry that is not safe never runs, whatever the order of the tests
        return f"(not run: {unsafe(e)})"
    words = _prepare(e, folder)
    out = bogo(folder, words, e.get("stdin", ""), e.get("now", ""), min(ONE_RUN, _DEADLINE[0] - time.monotonic()),
               e.get("env"))
    if "echo" in e.get("cover", []):
        out = echo(out, e.get("stdin", ""))
    if "output" in e:
        f = folder / e["output"]
        out = f.read_text(encoding="utf-8") if f.is_file() else f"(no file {e['output']})\n" + out
    return out


@pytest.fixture(scope="module")
def outputs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    """Every block made again, and every program of messages.toml, each run once."""
    done: dict[str, str] = {}
    shared: dict[str, Path] = {}
    for e in MADE:
        if "shared" in e:
            folder = shared.setdefault(e["shared"], tmp_path_factory.mktemp(e["shared"]) / "run")
        else:
            folder = tmp_path_factory.mktemp("page") / "run"
        done[ident(e)] = cover(make(e, folder), e.get("cover", []), folder)
    for k, e in enumerate(MESSAGES.get("program", [])):
        folder = tmp_path_factory.mktemp("message") / "run"
        done[f"message program {k}: {e.get('command', DEFAULT)}"] = cover(make(e, folder), e.get("cover", []), folder)
    return done


def _lines(text: str) -> list[str]:
    lines = [x.rstrip() for x in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return lines


def _same(want: str, got: str) -> bool:
    """A line of a page that ends with ... stands for a line that starts with the text before it."""
    return got == want or (want.endswith("...") and got.startswith(want[:-3]))


def _stands_in(want: list[str], got: list[str], part: bool, order: bool = False) -> bool:
    if order:  # the lines of a parallel loop come in any order: each line of the block, once
        return not Counter(want) - Counter(got)
    if not part:
        return len(want) == len(got) and all(map(_same, want, got))
    return any(all(map(_same, want, got[i:i + len(want)])) for i in range(len(got) - len(want) + 1))


@pytest.mark.parametrize("e", MADE, ids=ident)
def test_a_block_is_what_its_program_prints(e: dict[str, Any], outputs: dict[str, str]) -> None:
    n, block = find(e["page"], e["first"], e.get("nth", 1))
    got = _lines(outputs[ident(e)])
    want = _lines(cover("\n".join(block), e.get("cover", []), Path("/nothing")))
    assert _stands_in(want, got, e.get("part", False), "order" in e.get("cover", [])), (
        f"{e['page']}:{n} is not {'in ' if e.get('part') else ''}the output:\n" + "\n".join(got))


# ---------------------------------------------------------------- the quoted messages

def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# a word of a page that stands for a value: it matches any text
_PLACE = re.compile(r"\b(NAME|N|ROUTER|COMMAND|WORD|FILE|FOLDER|PROFILE)\b|\\\.\\\.\\\.")


def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(_PLACE.sub(".+?", re.escape(_flat(text))))


def _catalogue() -> str:
    from test_message_catalogue import CASES, SYNTAX

    said = [s for c in CASES.values() for s in c[4]] + [s for c in SYNTAX.values() for s in c[2]]
    return "\n".join(f"{m}\n{h}" for _, _, m, h in said)


QUOTED = MESSAGES.get("message", [])


def test_every_quoted_message_stands_on_its_page() -> None:
    for m in QUOTED:
        page = _flat((DOCS / m["page"]).read_text(encoding="utf-8"))
        assert _flat(m["text"]) in page, f"{m['page']} no longer quotes: {m['text']}"


@pytest.mark.parametrize("m", [m for m in QUOTED if "excused" not in m], ids=lambda m: f"{m['page']}:{m['text'][:50]}")
def test_a_quoted_message_is_printed(m: dict[str, Any], outputs: dict[str, str]) -> None:
    corpus = _flat("\n".join(outputs.values()) + "\n" + _catalogue())
    assert _pattern(m["text"]).search(corpus), f"{m['page']} quotes words nothing prints: {m['text']}"


def test_an_excused_message_says_why() -> None:
    assert all(m["excused"].strip() for m in QUOTED if "excused" in m)


# ---------------------------------------------------------------- bogo shell (87.7)

def test_a_class_in_the_shell_holds_what_rule_5_2_1_allows(tmp_path: Path) -> None:
    """tools.md: a describing text, ..., pass, fields with and without a type, a type alias, a
    method, a class and a rule stand in the body of a class typed in the shell; a loose line does
    not. `on` is left out here: it would open a listener as the class is read."""
    page = _flat((DOCS / "tools.md").read_text(encoding="utf-8"))
    assert "its body holds what rule 5.2.1 of the reference allows" in page
    (tmp_path / "saved").mkdir()
    typed = textwrap.dedent('''\
        class K:
            """A describing text."""
            ...
            pass
            a: int = 1
            b = 2
            type Pair = tuple[int, int]
            def f(self) -> int:
                return 3
            class Inner:
                pass
            rule "named" for d:
                d.name != ""

        print(K.a, K.b, K().f(), K.Inner.__name__)
        class L:
            print("loose")

        exit
        ''')
    out = bogo(tmp_path, ["shell", "--replay", "saved"], typed)
    assert "1 2 3 Inner" in out, out
    assert out.count("this line cannot stand in the body of a class") == 1, out


# ---------------------------------------------------------------- bogo uninstall (87.7)

class _Keyboard:
    def __init__(self, there: bool) -> None:
        self.there = there

    def isatty(self) -> bool:
        return self.there


def uninstall(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], *,
              yes: bool = False, keyboard: bool = True, answers: tuple[str, ...] = (),
              sudo: str = "works") -> tuple[int, str, list[list[str]]]:
    """bogo uninstall of a Linux layout made in tmp_path, with the file of the ping setting there.
    Nothing of this machine is removed: the folder, the setting file, the keyboard and sudo are
    those of the test. sudo: "works", "fails" (it ends with an error) or "missing" (not on the
    system). Gives the exit code, what was printed, with the folders as the page names them, and
    the commands it ran."""
    import argparse
    from types import SimpleNamespace

    from bogolang import cli

    home = tmp_path / "share" / "bogolang"
    (home / "engine").mkdir(parents=True)
    conf = tmp_path / "60-bogolang-ping.conf"
    conf.write_text("net.ipv4.ping_group_range = 0 2147483647\n", encoding="utf-8")
    ran: list[list[str]] = []

    def run(cmd: list[str], *a: object, **k: object) -> SimpleNamespace:
        ran.append(cmd)
        if sudo == "missing":
            raise FileNotFoundError(2, "No such file or directory", cmd[0])
        return SimpleNamespace(returncode=0 if sudo == "works" else 1)

    typed = iter(answers)
    monkeypatch.setattr(cli, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(cli.project, "install_dir", lambda: home)
    monkeypatch.setattr(cli, "PING_SETTING", conf)
    monkeypatch.setattr(cli, "_typed", lambda: next(typed, ""))
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=_Keyboard(keyboard), stderr=sys.stderr))
    monkeypatch.setattr(cli, "subprocess", SimpleNamespace(run=run))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    code = cli.cmd_uninstall(argparse.Namespace(yes=yes))
    out = capsys.readouterr()
    text = (out.out + out.err).replace(str(home), "/home/USER/.local/share/bogolang")
    text = text.replace(str(conf), Path("/etc/sysctl.d/60-bogolang-ping.conf").as_posix())
    assert not home.exists(), "Bogolang is removed in every case of this test"
    return code, text, ran


TO_REMOVE = find("install.md", "To remove it: sudo rm /etc/sysctl.d/60-bogolang-ping.conf")[1][0]


def test_the_page_names_the_setting_file_of_the_code() -> None:
    from bogolang import cli

    assert cli.PING_SETTING.as_posix() == TO_REMOVE.split()[-1]


@pytest.mark.parametrize("case", [
    {"yes": True},                                       # with --yes it does not ask
    {"keyboard": False, "answers": ("y", "y")},          # no keyboard: "y" comes from a pipe; no second question
    {"answers": ("y", "n")},                             # an answer other than yes
    {"answers": ("y", "")},                              # an empty answer is no
    {"answers": ("y", "y"), "sudo": "fails"},            # the removal fails
    {"answers": ("y", "y"), "sudo": "missing"},          # no sudo on the system (87.7: tried first)
], ids=["yes", "no keyboard", "no", "empty answer", "removal fails", "no sudo"])
def test_bogo_uninstall_prints_the_line_to_type(case: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
                                                 tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """87.7: `To remove it:` comes in the four cases install.md names, when the file is there."""
    code, text, ran = uninstall(monkeypatch, tmp_path, capsys, **case)
    assert code == 0, text
    assert text.rstrip().endswith(TO_REMOVE), text  # after the question when one was asked: Enter ends its line
    assert "Traceback" not in text


def test_bogo_uninstall_says_what_the_page_shows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    """install.md: the question, naming the folder in full; and on yes to both questions, the file
    is removed with sudo and the line to type is not printed."""
    code, text, ran = uninstall(monkeypatch, tmp_path, capsys, answers=("y", "y"))
    question = find("install.md", "Remove Bogolang from /home/USER/.local/share/bogolang?")[1]
    assert text.startswith("\n".join(question)), text
    assert code == 0 and ran == [["sudo", "rm", "-f", str(tmp_path / "60-bogolang-ping.conf")]]
    assert "To remove it:" not in text and "The file is removed." in text
