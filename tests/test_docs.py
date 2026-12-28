"""The pages of the folder docs (DESIGN.md 60.3): the reference is made from the code, and the
code shown in the pages passes the check.

A block that opens with ```bogo is checked. One that starts with `edition` is a full program;
any other is taken as lines of a method. A block that opens with ```bogo skip is shown and not
checked: for lines that need names the page does not define. Few blocks may be skipped.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from bogolang import docs, prelude
from conftest import in_main

REPO = Path(__file__).resolve().parent.parent
# decisions.md is the history of the project as it was written, not a page that teaches: it is not checked
PAGES = sorted(p for p in (REPO / "docs").glob("*.md") if p.name != "decisions.md") if (REPO / "docs").is_dir() else []
_BLOCK = re.compile(r"^```bogo([^\n]*)\n(.*?)^```\s*$", re.M | re.S)


def blocks(skipped: bool) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        for m in _BLOCK.finditer(text):
            if (m[1].strip() == "skip") is skipped:
                out.append((f"{page.name}:{text.count(chr(10), 0, m.start()) + 1}", m[2]))
    return out


def bogo(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


def test_the_program_of_the_front_page_passes_the_check(tmp_path: Path) -> None:
    found = re.search(r"^```\n(edition.*?)^```", (REPO / "README.md").read_text(encoding="utf-8"), re.M | re.S)
    assert found is not None
    (tmp_path / "morning.bogo").write_text(found[1], encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "morning.bogo")
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_reference_page_is_made_from_this_code() -> None:
    page = REPO / "docs" / "reference.md"
    assert page.read_text(encoding="utf-8") == docs.reference(), "run: python tools/make_reference.py"


def test_the_statement_words_name_headings_of_the_reference() -> None:
    # DESIGN.md 89.6: the hover of a statement word must not drift from the reference
    page = (REPO / "docs" / "language-reference.md").read_text(encoding="utf-8")
    headings = dict(re.findall(r"^### (8\.\d+) `([^`]+)`$", page, re.M))
    found = docs.words()
    assert set(found) == {"for", "wait", "retry", "every", "only", "watch", "alert", "change", "rule", "on"}
    assert sorted(s for _, _, s in found.values()) == sorted(headings)  # each heading 8.1 to 8.10 once
    for kind, (form, text, section) in found.items():
        assert section in headings, (kind, section)
        assert form.split()[0] == headings[section].split()[0] == kind, (kind, headings[section])
        assert "\n" not in form and text.count(". ") <= 1 and "—" not in text, kind


def test_every_built_in_name_has_an_entry_with_a_text() -> None:
    assert set(docs.names()) == {n for n in prelude.__all__ if not n.startswith("__")}
    without = [n for n in docs.names() if not getattr(getattr(prelude, n), "__doc__", None)]
    assert without == [], "these built-in names have no text"


def test_plain_fields_and_whole_module_summaries() -> None:
    # DESIGN.md 74.5: a class with plain fields lists them; a module summary is its first paragraph
    flow = docs.entry("Flow")
    assert "  .bytes\n" in flow and "  .src_port\n" in flow
    ping = docs.entry("PingResult")
    assert "  .loss\n" in ping and ping.count("  .ok\n") == 1  # a property is not listed twice
    assert "._" not in ping
    page = docs.reference().splitlines()
    summaries = [page[i + 2] for i, line in enumerate(page) if line.startswith("## ")]
    assert all(s.rstrip().endswith((".", "?", ")")) for s in summaries), summaries


def test_bogo_doc(tmp_path: Path) -> None:
    r = bogo(tmp_path, "doc", "ping_all")
    assert r.returncode == 0 and r.stdout.startswith("ping_all(hosts:") and "count: int = 3" in r.stdout
    r = bogo(tmp_path, "doc", "pingall")
    assert r.returncode != 0 and "ping_all" in r.stdout + r.stderr
    r = bogo(tmp_path, "doc")
    assert r.returncode == 0 and "dry_run" in r.stdout and "__bogo" not in r.stdout


def test_few_blocks_are_skipped() -> None:
    checked, skipped = len(blocks(False)), len(blocks(True))
    assert skipped <= 0.3 * (checked + skipped)


def test_no_private_name_and_no_long_dash() -> None:
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        assert "—" not in text, page.name
        for found in re.findall(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", text):
            assert re.match(r"(192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|127\.|10\.|0\.|255\.|224\.|239\.|100\.64\.)", found), \
                f"{page.name} holds {found}"


@pytest.mark.parametrize("where,code", blocks(False), ids=[w for w, _ in blocks(False)])
def test_the_code_of_a_page_passes_the_check(where: str, code: str, tmp_path: Path) -> None:
    text = code if code.lstrip().startswith(("edition", '"""')) else in_main(code.rstrip("\n"), name="Page")
    (tmp_path / "page.bogo").write_text(text, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "page.bogo")
    assert r.returncode == 0, f"{where}\n{r.stdout}{r.stderr}"


# DESIGN.md 91.10, 1i-1 (90.65 section 10): the five corrected sentences, as (page, old words, new words).
# The prompt sentence stood in changes.md too, and is corrected there the same way.
CORRECTED = [
    ("tools.md", "70 to 71 MB on Linux", "about 75 MB on Linux"),
    ("install.md", "about 362 MB", "about 364 MB, measured for 0.4.0"),  # the sizes of 0.4.0: DESIGN.md 91.29
    ("language-reference.md", "at any depth of brackets", "inside any number of nested brackets"),
    ("not-proven.md", "the places whose prompt has no `config` in it",
     "the places where the prompt does not hold the word `config`"),
    ("changes.md", "the places whose prompt has no `config` in it",
     "the places where the prompt does not hold the word `config`"),
    ("not-proven.md", "a line of an ASA taken under `ERROR:`", "a line that an ASA accepts while it prints `ERROR:`"),
]
# The record of 0.1.2 in the roadmap gives the size measured then; it is history, not a corrected sentence.
_KEPT = {("roadmap.md", "about 362 MB")}


def _joined(page: Path) -> str:
    """X180: the lines of a page joined with one space, so a sentence split over two lines is found."""
    return " ".join(line.strip() for line in page.read_text(encoding="utf-8").splitlines())


@pytest.mark.parametrize("page,old,new", CORRECTED, ids=[f"{p}:{n[:20]}" for p, _, n in CORRECTED])
def test_a_corrected_sentence_stands_once_and_its_old_words_nowhere(page: str, old: str, new: str) -> None:
    """X180 (DESIGN.md 91.10, 1i-1)."""
    assert _joined(REPO / "docs" / page).count(new) == 1
    for p in PAGES:
        if (p.name, old) not in _KEPT:
            assert old not in _joined(p), f"{p.name} still holds: {old}"


# DESIGN.md 91.10, 1i-2: the pages of the IPv6 audit (row 74), and devices.md, each with an IPv6 example
# in a fenced block. The roadmap shows its IPv6 examples in its text, and has no block of code.
DUAL_PAGES = ["apis-platforms.md", "changes.md", "config-audit-templates.md", "editors.md", "first-program.md",
              "language.md", "logs-topology.md", "telecom-optics.md", "tools.md", "vscode.md", "watch-listen.md",
              "devices.md"]


@pytest.mark.parametrize("page", DUAL_PAGES)
def test_a_page_of_addresses_shows_ipv6_beside_ipv4(page: str) -> None:
    text = (REPO / "docs" / page).read_text(encoding="utf-8")
    fenced = "\n".join(re.findall(r"^\s*```.*?^\s*```", text, re.M | re.S))
    assert re.search(r"2001:db8:", fenced, re.I), f"{page}: no IPv6 address in a block"


def test_watch_listen_shows_the_ipv6_watch() -> None:
    """1i fix R8: watch-listen.md held IPv6 addresses in a block before step 1i (the listener warnings),
    so the test above passes there without the step; this one names the line the step added."""
    text = (REPO / "docs" / "watch-listen.md").read_text(encoding="utf-8")
    fenced = "\n".join(re.findall(r"^\s*```.*?^\s*```", text, re.M | re.S))
    assert 'watch ping(ip"2001:db8::10")' in fenced


def test_the_roadmap_shows_ipv6_in_its_text() -> None:
    """A statement of fact only: the roadmap already showed IPv6 in its text before step 1i, and step 1i
    added nothing there (DESIGN.md 91.18); this test does not fail without the step."""
    assert "2001:db8" in (REPO / "docs" / "roadmap.md").read_text(encoding="utf-8")
