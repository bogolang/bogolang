"""The colours of a .bogo file in VS Code (DESIGN.md 87.8): the grammars of editors/vscode run
through the colouring engine of VS Code, on the cases of tests/vscode_colours.js.

That needs three things the repository does not carry, and the test downloads none of them:
- Node;
- the two packages vscode-textmate and vscode-oniguruma, found as Node finds a package. Set
  BOGOLANG_NODE_MODULES to a folder node_modules that holds them (it is handed to Node as
  NODE_PATH), or install them where Node looks by itself;
- the Python grammar of a VS Code, which ours includes. Set BOGOLANG_VSCODE to the folder of
  VS Code, or the test looks beside the command code and in the usual places.
With one of them missing the test is skipped, and the reason names it."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SYNTAXES = REPO / "editors" / "vscode" / "syntaxes"
SCRIPT = Path(__file__).resolve().parent / "vscode_colours.js"
GRAMMAR = Path("extensions") / "python" / "syntaxes" / "MagicPython.tmLanguage.json"


def python_grammar() -> Path | None:
    roots = [os.environ.get("BOGOLANG_VSCODE")]
    code = shutil.which("code")  # found, never started
    if code:
        roots.append(str(Path(code).resolve().parent.parent))
    roots += [str(Path(os.environ.get("LOCALAPPDATA", "-")) / "Programs" / "Microsoft VS Code"),
              str(Path(os.environ.get("ProgramFiles", "-")) / "Microsoft VS Code"),
              "/usr/share/code", "/snap/code/current/usr/share/code",
              "/Applications/Visual Studio Code.app/Contents/Resources/app"]
    for root in (Path(r) for r in roots if r):
        # VS Code puts its files in resources/app, or in a folder named after its commit since 2025
        for found in [root / GRAMMAR, root / "resources" / "app" / GRAMMAR,
                      *sorted(root.glob(f"*/resources/app/{GRAMMAR.as_posix()}"))]:
            if found.is_file():
                return found
    return None


def node_env() -> dict[str, str]:
    env = dict(os.environ)
    if os.environ.get("BOGOLANG_NODE_MODULES"):
        env["NODE_PATH"] = os.environ["BOGOLANG_NODE_MODULES"]
    return env


def missing() -> str | None:
    """Why the colouring test cannot run here, or None."""
    node = shutil.which("node")
    if node is None:
        return "needs Node, a tool of the build machine"
    probe = subprocess.run([node, "-e", "require.resolve('vscode-textmate'); require.resolve('vscode-oniguruma')"],
                           cwd=SCRIPT.parent, env=node_env(), capture_output=True, timeout=60)
    if probe.returncode != 0:
        return ("needs the Node packages vscode-textmate and vscode-oniguruma: "
                "set BOGOLANG_NODE_MODULES to a folder node_modules that holds them")
    if python_grammar() is None:
        return "needs the Python grammar of a VS Code: set BOGOLANG_VSCODE to the folder of VS Code"
    return None


def test_the_colours_of_each_case() -> None:
    why = missing()
    if why:
        pytest.skip(why)
    r = subprocess.run([shutil.which("node") or "node", str(SCRIPT), str(SYNTAXES), str(python_grammar()),
                        str(REPO / "examples")],
                       cwd=SCRIPT.parent, env=node_env(), capture_output=True, text=True, encoding="utf-8", timeout=300)
    rows = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]
    assert rows and "cases" in rows[-1], r.stdout + r.stderr
    wrong = [row for row in rows[:-1] if not row.get("ok", False)]
    assert wrong == [], "\n".join(json.dumps(w) for w in wrong)  # an example with an invalid token is listed here too
    assert r.returncode == 0 and rows[-1]["failed"] == 0


def test_the_grammar_has_exactly_the_units_longest_first() -> None:
    """The unit list of the grammar is units.UNITS, no more, no less, and a longer unit comes
    before a shorter one, so that 5ms is not read as 5m and a name s."""
    from bogolang import units
    grammar = json.loads((SYNTAXES / "bogo.tmLanguage.json").read_text(encoding="utf-8"))
    found = re.search(r"\)\(([^()]+)\)\(\?!", grammar["repository"]["quantity"]["match"])
    assert found is not None
    have = found[1].split("|")
    assert sorted(have) == sorted(units.UNITS), "make the unit list of the grammar again (editors/vscode/README.md)"
    assert [len(u) for u in have] == sorted((len(u) for u in have), reverse=True)
