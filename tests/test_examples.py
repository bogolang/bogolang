"""The programs of the folder examples (DESIGN.md 60.2): each one is checked, run and tested.

A run here can contact nothing: it always carries --replay and --dry. An example with no saved
answers gets an empty folder for --replay, so a session it would open fails instead of connecting.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
EXAMPLES = sorted(p for p in (REPO / "examples").iterdir() if p.is_dir()) if (REPO / "examples").is_dir() else []

# An example that cannot end by itself is checked and tested, not run. The reason stands beside it.
NOT_RUN: dict[str, str] = {}

# What may stand in an example: the address blocks kept for documents, and the machine itself.
_ALLOWED = re.compile(r"^(192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|127\.|10\.|0\.|255\.)")


def bogo(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


@pytest.fixture
def copy(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """The example in a folder of its own, so what it writes stays out of the project."""
    src: Path = request.param
    dst = tmp_path / src.name
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".bogo", "out", "__pycache__"))
    return dst


def test_there_are_examples() -> None:
    assert len(EXAMPLES) >= 14


@pytest.mark.parametrize("folder", EXAMPLES, ids=lambda p: p.name)
def test_layout(folder: Path) -> None:
    program = folder / f"{folder.name}.bogo"
    assert program.is_file(), "the program is named after its folder"
    text = program.read_text(encoding="utf-8")
    assert text.startswith("edition 2027\n")
    assert re.search(r"^class Test\w*", text, re.M), "an example holds its own tests"
    readme = (folder / "README.md").read_text(encoding="utf-8")
    assert "bogo run" in readme
    if (folder / "saved").is_dir():
        assert "--replay saved" in readme
    assert "—" not in readme + text


@pytest.mark.parametrize("folder", EXAMPLES, ids=lambda p: p.name)
def test_only_document_addresses(folder: Path) -> None:
    for f in folder.rglob("*"):
        if not f.is_file() or f.suffix in {".xlsx", ".docx", ".png", ".pcap"}:
            continue
        for found in re.findall(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", f.read_text(encoding="utf-8", errors="replace")):
            assert _ALLOWED.match(found), f"{f.relative_to(REPO)} holds {found}"


@pytest.mark.parametrize("copy", EXAMPLES, ids=lambda p: p.name, indirect=True)
def test_check_run_and_tests(copy: Path, tmp_path: Path) -> None:
    program = f"{copy.name}.bogo"
    r = bogo(copy, "check", program)
    assert r.returncode == 0, r.stdout + r.stderr
    r = bogo(copy, "test", program)
    assert r.returncode == 0, r.stdout + r.stderr
    if copy.name in NOT_RUN:
        return
    saved = copy / "saved"
    if not saved.is_dir():
        saved = tmp_path / "nothing-saved"
        saved.mkdir()
    r = bogo(copy, "run", "--replay", str(saved), "--dry", program)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip(), "an example shows something"
    _shown_output_agrees(copy.name, r.stdout)


# The pages that show the output of an example. The READMEs show only the commands; the output
# an engineer reads is in these pages, so it is compared there.
SHOWN: dict[str, str] = {
    "acl_test": "planning-routes-acl.md", "address_plan": "planning-routes-acl.md",
    "audit_rules": "config-audit-templates.md", "backup_diff": "devices.md", "change_vlan": "changes.md",
    "meraki_inventory": "apis-platforms.md", "radio_link": "telecom-optics.md", "reach_hosts": "reach.md",
    "watch_alert": "watch-listen.md",
}
# Not compared: syslog_listener prints its times in the zone of the computer, and the page shows
# them in one zone; report_chart and device_table show no output block; snapshot_compare prints
# the time its snapshots were taken.


def _blocks(text: str) -> list[list[str]]:
    """The plain blocks of a page (``` with no language), as lists of lines without their right end."""
    found: list[list[str]] = []
    block: list[str] | None = None
    plain = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            if block is None:  # an opening fence; only a plain one is kept
                block, plain = [], line.strip() == "```"
            else:
                if plain:
                    found.append(block)
                block = None
        elif block is not None:
            block.append(line.rstrip())
    return found


# How long an alert lasted (`a.lasted` in watch_alert) is measured on the real clock, even in a
# replay (DESIGN.md 29.3, 29.11, 87.19): a slow turn makes it 2.1s or 3s in place of 2s. It is made
# the same on both sides.
_LASTED = re.compile(r"^((?:ALERT .* for|CLEAR .* after) )\d+(?:\.\d+)?(?:ms|s|min)$", re.M)


def _shown_output_agrees(name: str, out: str) -> None:
    """An example whose output a page or its README shows: one block of three lines or more must stand
    in the output as it is, line for line. A block of times of day, which change each run, cannot."""
    pages = [REPO / "examples" / name / "README.md"] + ([REPO / "docs" / SHOWN[name]] if name in SHOWN else [])
    joined = _LASTED.sub(r"\1N", "\n".join(x.rstrip() for x in out.splitlines()))
    found = [b for p in pages for b in _blocks(p.read_text(encoding="utf-8"))
             if len(b) >= 3 and not b[0].startswith("bogo ")]
    if name not in SHOWN and not found:
        return
    assert any("\n" + _LASTED.sub(r"\1N", "\n".join(b)) + "\n" in "\n" + joined + "\n" for b in found), (
        f"no block of {', '.join(p.name for p in pages)} is the output of {name} as it runs now:\n{out}")


def test_a_late_turn_still_agrees() -> None:
    """87.19: a first turn made 20 ms late gave `for 3s`; it agrees. Any other change does not."""
    shown = "Alert when the loss stays above 5pct for 2s:\nALERT 198.51.100.20: loss 50pct for {}\nDone after 4 turns.\n"
    for lasted in ("2s", "2.4s", "3s"):
        _shown_output_agrees("watch_alert", shown.format(lasted))
    with pytest.raises(AssertionError):
        _shown_output_agrees("watch_alert", shown.format("2s").replace("50pct", "40pct"))


def test_every_shown_example_is_named() -> None:
    assert set(SHOWN) <= {p.name for p in EXAMPLES}


def _snapshot_without_times(path: Path) -> dict[str, object]:
    data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if k not in ("taken", "config_taken")}


def test_dual_stack_reads_both_families_and_names_the_lost_ipv6_route(tmp_path: Path) -> None:
    """X179 (DESIGN.md 91.10, 1i-3): the fourteenth example, under --replay, prints both families
    on both devices and the IPv6 route lost; its snapshot `before` is what `saved_before` gives."""
    folder = tmp_path / "dual_stack"
    shutil.copytree(REPO / "examples" / "dual_stack", folder, ignore=shutil.ignore_patterns(".bogo", "__pycache__"))
    r = bogo(folder, "test", "dual_stack.bogo")
    assert r.returncode == 0, r.stdout + r.stderr
    r = bogo(folder, "run", "--replay", "saved", "--dry", "dual_stack.bogo")
    assert r.returncode == 0 and r.stderr == "", r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert lines[0] == "== edge-rt1: families (4, 6), 21 IPv4 and 24 IPv6 routes"
    assert lines[3] == "== core-sw2, routing instance BOTH46: families (4, 6), 1 IPv4 and 3 IPv6 routes"
    assert [x.split(" -> ")[0] for x in lines if " -> " in x] == [
        "203.0.113.40", "2001:db8:f1::9", "192.0.2.162", "2001:db8:62::1"]
    assert "no route" not in r.stdout
    assert lines[-1] == "IPv6 routes lost: 2001:DB8:E1::/64"
    kept = _snapshot_without_times(folder / "before" / "edge-rt1.json")
    (folder / "before" / "edge-rt1.json").unlink()
    r = bogo(folder, "run", "--replay", "saved_before", "--dry", "dual_stack.bogo", "before")
    assert r.returncode == 0 and r.stdout == "saved before/edge-rt1.json, families (4, 6)\n", r.stdout + r.stderr
    assert _snapshot_without_times(folder / "before" / "edge-rt1.json") == kept
    assert kept["version"] == 3 and kept["families"] == [4, 6]


def test_the_examples_are_in_the_tidy_layout() -> None:
    files = [str(f) for d in EXAMPLES for f in d.glob("*.bogo")]
    r = bogo(REPO, "fmt", "--check", *files)
    assert r.returncode == 0, r.stdout + r.stderr  # run: bogo fmt examples/*/*.bogo
