"""Independent tests of the topology as a text, third file: programs, `bogo check`, the pages (DESIGN.md 91.27, step 6g).

Written from the words of the contract, before the code existed. Each test names its case (YX...). A program is
checked, then run in a child process on saved answers. Nothing is contacted, no socket. `tree` and `read` are in
test_topology_tree_independent.py, `compare` in test_topology_compare_independent.py.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import PROJECT, code, in_main, make_build, run_prog, show

SAVED = Path(__file__).resolve().parent / "page_outputs" / "neighbors" / "saved"

# the program of section 6, to the letter
PLAN = code('''\
    from pathlib import Path


    class Plan:
        @staticmethod
        def main(args: list[str]) -> None:
            sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
            sw2: Device = Device(name="access-sw2", ip=192.0.2.2, platform="iosxe")
            live: Topology = topology([sw1, sw2])
            if not Path("plan.txt").exists():
                if live.failed:
                    print("No plan was written. Not read:", live.failed)
                    return
                Path("plan.txt").write_text(live.tree("core-sw1"))
            plan: Topology = Topology.read(Path("plan.txt").read_text())
            moved: TopologyDiff = compare(plan, live)
            print(moved)
            if moved.links_removed:
                print(len(moved.links_removed), "links of the plan are not seen")
    ''')


def test_YX110_the_program_of_the_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved, plan = tmp_path / "saved", tmp_path / "plan.txt"
    shutil.copytree(SAVED, saved)
    monkeypatch.setenv("BOGO_REPLAY", str(saved))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    b = make_build(tmp_path, {"plan.bogo": "edition 2027\n" + PLAN}, "plan.bogo")
    assert b.ok, show(b)

    def run() -> list[str]:
        r = run_prog(tmp_path, "plan.bogo")
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout.splitlines()

    shutil.move(str(saved / "access-sw2"), str(tmp_path / "away"))
    first = run()
    assert len(first) == 1 and first[0].startswith("No plan was written. Not read: [('access-sw2', ") and not plan.exists()

    shutil.move(str(tmp_path / "away"), str(saved / "access-sw2"))
    assert run() == ["No difference."]
    written = plan.read_bytes().decode("utf-8").replace("\r\n", "\n")
    assert written == "core-sw1\n├─ Gi1/0/1 ── Gi1/0/49  access-sw2\n└─ Gi1/0/48 ── Gi0/0/0  edge-rt1"
    assert run() == ["No difference."] and plan.read_bytes().decode("utf-8").replace("\r\n", "\n") == written

    shutil.move(str(saved / "access-sw2"), str(tmp_path / "gone"))  # not rmtree: the copy may be read-only
    last = run()
    assert "Not read" in last and any(x.startswith("  after: access-sw2: ") for x in last)
    assert not any("links of the plan" in x or x.startswith("  - ") for x in last)


GOOD = '''\
plan: Topology = Topology.read("""
    # the two cores and the internet edge
    core-sw1
    |- Te1/1/1 -- Te1/1/1  core-sw2
    `- Gi1/0/48 -- Gi0/0/0  edge-rt1
""")
print(plan.nodes, len(plan.links))
shown: str = plan.tree("core-sw1", ascii=True)
print(shown)
moved: TopologyDiff = compare(a=plan, b=Topology.read(shown))
print(moved, bool(moved))
added: list[Link] = moved.links_added + moved.links_removed + moved.links_not_read
changed: list[tuple[Link, Link]] = moved.links_changed
gone: list[str] = moved.nodes_added + moved.nodes_removed
bad: list[tuple[str, str]] = moved.failed_before + moved.failed_after
print(added, changed, gone, bad)
found: list[TopologyDiff] = list(map(compare, [plan], [plan]))
print(found)
'''


def test_YX37_YX135_a_program_with_a_plan_in_it(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(GOOD)})
    assert b.ok, show(b)
    r = run_prog(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [
        "['core-sw1', 'core-sw2', 'edge-rt1'] 2", "core-sw1", "|- Gi1/0/48 -- Gi0/0/0  edge-rt1", "`- Te1/1/1 -- Te1/1/1  core-sw2",
        "No difference. False", "[] [] [] []", "[TopologyDiff(no difference)]"]


SNAPSHOTS = '''\
class Work:
    @staticmethod
    def look(x: Snapshot, y: Snapshot) -> SnapshotDiff:
        first: SnapshotDiff = compare(x, y)
        named: SnapshotDiff = compare(a=x, b=y)
        way: Callable[[Snapshot, Snapshot], SnapshotDiff] = compare
        many: list[SnapshotDiff] = list(map(compare, [x], [y]))
        return first or named or way(x, y) or many[0]
'''


def test_YX135_the_calls_of_0_3_0_pass_the_check(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("print(Work.look)\n", "from collections.abc import Callable\n" + SNAPSHOTS)})
    assert b.ok, show(b)


OWN = '''\
class TopologyDiff:
    def __init__(self) -> None:
        self.note: str = "my own"


class Mine(Topology):
    def tree(self, root: str | None = None, ascii: bool = False) -> str:
        return "my tree"

    @staticmethod
    def read(text: str) -> Topology:
        return Topology([text], [], [])
'''


def test_YX138_the_names_of_the_program_win(tmp_path: Path) -> None:
    body = 'd: TopologyDiff = TopologyDiff()\nm: Mine = Mine([], [], [])\nprint(d.note, m.tree(), Mine.read("a (*)").nodes)\n'
    b = make_build(tmp_path, {"main.bogo": in_main(body, OWN)})
    assert b.ok, show(b)
    r = run_prog(tmp_path)
    assert (r.returncode, r.stdout) == (0, "my own my tree ['a (*)']\n"), r.stderr


# one program holds every wrong form, since each check takes seconds
WRONG_TOP = """\
from pathlib import Path
class MyTree(Topology):
    def tree(self) -> list[str]:
        return []


class MyRead(Topology):
    def read(self, path: str) -> None:
        print(path)


class Work:
    @staticmethod
    def look(t: Topology, s: Snapshot) -> None:
        print(compare(t, s))
        print(compare(s, t))
"""
WRONG = """\
print(Topology.read(Path("plan.txt")))
print(Topology.read(b"a1"))
print(Work.look, MyTree, MyRead)
"""


def test_YX90_YX139_and_section_7_what_the_check_refuses(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(WRONG, WRONG_TOP)})
    lines = (tmp_path / "src" / "main.bogo").read_text(encoding="utf-8").split("\n")
    got = {lines[d.line - 1].strip(): d.message for d in b.diags if d.level == "error"}
    want = {
        "def tree(self) -> list[str]:": "tree does not take the same parameters as the tree of Topology that it replaces",  # YX139
        "def read(self, path: str) -> None:": "read gives back a None, but the read of Topology that it replaces gives back a Topology",
        "print(compare(t, s))": "compare() cannot take a Topology and a Snapshot",  # YX90
        "print(compare(s, t))": "compare() cannot take a Snapshot and a Topology",
        'print(Topology.read(Path("plan.txt")))': "",  # section 7: refused, in the words of the check
        'print(Topology.read(b"a1"))': "",
    }
    assert got.keys() == want.keys(), show(b)
    for line, words in want.items():
        assert words in got[line], show(b)


def test_YX31_a_dry_run_and_a_run_on_saved_answers(tmp_path: Path) -> None:
    """The same text in each way to run, and no row in the run record."""
    (tmp_path / "saved").mkdir()
    (tmp_path / "main.bogo").write_text(in_main('print(Topology.read("a1\\n`- 1 -- 2  b1").tree())\n'), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    for options in (["--replay", "saved"], ["--replay", "saved", "--dry"]):
        r = subprocess.run([sys.executable, "-m", "bogolang", "run", *options, "--record-file", "r.txt", "main.bogo"], cwd=tmp_path, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        assert (r.returncode, r.stdout) == (0, "a1\n└─ 1 ── 2  b1\n"), r.stderr
        kept = (tmp_path / "r.txt").read_text(encoding="utf-8") if (tmp_path / "r.txt").exists() else ""
        assert "tree" not in kept and "read" not in kept and "a1" not in kept


# ================================================================ the pages


def page(name: str) -> str:
    return re.sub(r"\s+", " ", (PROJECT / "docs" / name).read_text(encoding="utf-8"))


def test_section_9_rule_12_2() -> None:
    assert ("A `Topology` has two more methods, `tree` and `read`. A class of the program made from `Topology` that has its own `tree` "
            "or `read` keeps it when it takes and gives the same types. One of another form is refused by the check, and needs "
            "another name.") in page("language-reference.md")


def test_section_9_the_upgrade_notes() -> None:
    notes = page("roadmap.md")
    assert ("`Topology` has two new methods, `tree` and `read`. A class of your own made from `Topology` that has a `tree` or a `read` "
            "of another form is refused by `bogo check`: give it another name.") in notes
    assert ("`compare` takes two topologies too, and gives a `TopologyDiff`, a new built-in name. A name of your own wins. For a wrong "
            "argument of `compare`, `bogo check` says `compare() cannot take ...` where it said `compare() wants a Snapshot ...`.") in notes


def test_YX140_the_reference() -> None:
    from bogolang import docs, prelude

    assert hasattr(prelude, "TopologyDiff")
    made = docs.reference()
    assert (PROJECT / "docs" / "reference.md").read_text(encoding="utf-8") == made
    for words in ("TopologyDiff", "tree(root: str | None = None, ascii: bool = False) -> str", "read(text: str) -> Topology"):
        assert words in made


def test_Y48_the_seven_points_of_the_page() -> None:
    """Not the words, which are the page's own: only that each point is there."""
    text = page("logs-topology.md")
    for words in ("├─", "└─", "PowerShell", "UTF-16", ".failed", "plan.links", "TopologyDiff", "IPv4 and IPv6"):
        assert words in text, words
