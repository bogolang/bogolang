"""Shared helpers for the reader, checker and run tests."""
from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from typing import TYPE_CHECKING

import pytest

from bogolang.diag import render

if TYPE_CHECKING:
    from bogolang.checker import Build

PROJECT = Path(__file__).resolve().parents[1]

# DESIGN.md 77.3: a test run has a Bogolang home of its own, so no test writes in the real one.
# It is set here, before any test file is imported, and the processes the tests start inherit it.
# A test that sets BOGOLANG_HOME itself still wins.
_HOME = tempfile.mkdtemp(prefix="bogohome-")
os.environ["BOGOLANG_HOME"] = _HOME
atexit.register(shutil.rmtree, _HOME, True)


@pytest.fixture(autouse=True)
def only_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may send a ping or a trace probe to another machine (the rule of this project: tests
    contact 127.0.0.1 only). Bogolang's own probes leave from bogolang.icmp: here it refuses, in
    every test, any target that is not this machine itself."""
    import ipaddress

    from bogolang import icmp

    echo, hops = icmp.echo_many, icmp.trace_hops

    def check(target: str) -> None:
        if not ipaddress.ip_address(target).is_loopback:
            raise AssertionError(f"a test tried to send a probe to {target}. Tests contact this machine only.")

    def echo_many(targets: list[str], *a: object, **k: object) -> object:
        for target in targets:
            check(target)
        return echo(targets, *a, **k)  # type: ignore[arg-type]

    def trace_hops(target: str, *a: object, **k: object) -> object:
        check(target)
        return hops(target, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(icmp, "echo_many", echo_many)
    monkeypatch.setattr(icmp, "trace_hops", trace_hops)


@pytest.fixture(autouse=True)
def no_change_waits() -> None:
    """A failed Junos change is remembered until the device's timer has ended (DESIGN.md 91.22 section 16).
    That memory lasts as long as the process: it is emptied before each test."""
    from bogolang.change import _forget_all

    _forget_all()


def code(text: str) -> str:
    """Dedent a test program. Write it as code(\"\"\"\\ so line 1 is the first line."""
    return textwrap.dedent(text)


def in_main(body: str, top: str = "", name: str = "Main") -> str:
    """A class-form program (DESIGN.md 53.4, 56) from the lines of its main method.

    Line 1 is `edition 2027`, then `top` (imports, other classes), then the class `name` with
    its main, then `body` inside main. With an empty top, line k of body is line k + 4 of the
    program, and its columns are 8 further right. Each line of top adds one."""
    top = textwrap.dedent(top)
    if top and not top.endswith("\n"):
        top += "\n"
    head = f"edition 2027\n{top}class {name}:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
    return head + textwrap.indent(textwrap.dedent(body), "        ")


def write_tree(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def make_build(tmp_path: Path, files: dict[str, str], entry: str = "main.bogo") -> Build:
    """Write files under tmp_path/src, build into tmp_path/gen."""
    from bogolang.checker import build  # late, so the reader tests run without it

    root = tmp_path / "src"
    gen = tmp_path / "gen"
    write_tree(root, files)
    b = build(root / entry, root, gen)
    # The contract says every message points to a .bogo file, never a generated one.
    for d in b.diags:
        assert Path(d.path).suffix == ".bogo", render(d)
    return b


def where(b: Build, level: str = "error") -> set[tuple[str, int]]:
    """(file name, line) of every message of that level."""
    return {(Path(d.path).name, d.line) for d in b.diags if d.level == level}


def show(b: Build) -> str:
    return "\n".join(render(d) for d in b.diags) or "(no messages)"


def run_prog(tmp_path: Path, entry: str = "main.bogo", *args: str) -> subprocess.CompletedProcess[str]:
    """Run a built program with bogolang._exec, from a folder that is not the project."""
    root = tmp_path / "src"
    gen = tmp_path / "gen"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "bogolang._exec", str(root), str(gen), str(root / entry), *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def build_and_run(tmp_path: Path, files: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """Build (it must pass the checker), then run main.bogo."""
    b = make_build(tmp_path, files)
    assert b.ok, show(b)
    return run_prog(tmp_path, "main.bogo", *args)
