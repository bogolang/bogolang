"""A package with no types, used through its name (DESIGN.md 89.35): what the conformance cases
t34 to t40 cannot hold. The fall-back when the finder fails, packages that get no stub, and the
stubs never reaching gen. Each test checks a few small programs; a package of its own is put on
the path of a `bogo` process of its own."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import in_main

from bogolang import checker, cli, typemap

REPO = Path(__file__).resolve().parent.parent


def _check(tmp_path: Path, body: str, top: str = "import yaml\n") -> checker.Build:
    src = tmp_path / "main.bogo"
    src.write_text(in_main(body, top), encoding="utf-8", newline="\n")
    return cli._build(src, show=False)[0]


def _said(b: checker.Build) -> list[tuple[int, str]]:
    return [(d.line, d.message) for d in b.diags if d.level == "error"]


def _stubs(b: checker.Build) -> list[str]:
    check = b.gen.with_name("gen-check")
    return sorted(p.relative_to(check).as_posix() for p in check.rglob("*.pyi"))


def test_when_the_finder_fails_the_check_is_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = 's: str = yaml.dump({"a": 1})\nprint(s)\n'
    b = _check(tmp_path, good)
    assert b.ok, b.diags
    assert _stubs(b) == ["yaml/__init__.pyi"]

    def fails(*args: object) -> list[str]:
        raise AttributeError("a later type checker")

    monkeypatch.setattr(typemap, "without_types", fails)
    b = _check(tmp_path, good)
    assert _said(b) == [(6, "the type of this value is unknown")] and _stubs(b) == []
    # m: Untyped = yaml passed before the stubs: it still passes with no stub
    assert _check(tmp_path, "m: Untyped = yaml\nprint(m)\n").ok
    monkeypatch.undo()
    # a failure while the stubs are written leaves none of them behind
    monkeypatch.setattr(checker, "_STUB", None)
    b = _check(tmp_path, good, "import yaml.resolver\n")
    assert _said(b) == [(6, "the type of this value is unknown")]
    assert not (b.gen.with_name("gen-check") / "yaml").exists()


def test_the_stubs_never_reach_gen(tmp_path: Path) -> None:
    b = _check(tmp_path, 'res: Untyped = r.Resolver()\ns: str = yaml.dump({"a": 1})\nprint(res, s)\n',
               "import yaml\nimport yaml.resolver as r\n")
    assert b.ok, b.diags
    assert _stubs(b) == ["yaml/__init__.pyi", "yaml/resolver/__init__.pyi"]
    assert [p.name for p in b.files] == ["main.py"]
    assert not list(b.gen.rglob("*.pyi")) and not (b.gen / "yaml").exists()


def test_the_module_given_to_untyped_is_the_one_message_taken_out(tmp_path: Path) -> None:
    assert _check(tmp_path, "m: Untyped = yaml\nn: int = m.safe_load('3')\nprint(n)\n").ok
    # the same line with an unknown value in it: that message stands
    b = _check(tmp_path, "m: Untyped = yaml; print(yaml.__version__)\n")
    assert _said(b) == [(6, "the type of this value is unknown")]
    # a value that is not the module itself is not taken out (refused before the stubs too)
    b = _check(tmp_path, "m: Untyped = yaml if len(args) else yaml\nprint(m)\n")
    assert [line for line, _ in _said(b)] == [6]
    # a module given to another type is not taken out
    b = _check(tmp_path, "m: int = yaml\nprint(m)\n")
    assert [line for line, _ in _said(b)] == [6]


def test_a_local_file_with_the_name_of_an_installed_package_keeps_its_types(tmp_path: Path) -> None:
    (tmp_path / "yaml.py").write_text("def dump(x: object) -> str:\n    return 'x'\n", encoding="utf-8")
    b = _check(tmp_path, "n: int = yaml.dump(1)\nprint(n)\n")
    assert _said(b) == [(6, "this value is a str, but the variable is declared as int")]
    assert _stubs(b) == []


@pytest.mark.skipif(importlib.util.find_spec("tabulate") is not None, reason="tabulate is installed here")
def test_a_package_that_is_not_installed_keeps_its_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the finder says of tabulate that its stubs are known but not installed, even where it is absent
    b = _check(tmp_path, "s: str = tabulate.tabulate([[1]])\nprint(s)\n", "import tabulate\n")
    assert _said(b) == [(2, "the package tabulate is not installed")]
    guarded = '''\
        try:
            import tabulate
            s: str = tabulate.tabulate([[1]])
        except ImportError:
            tabulate = None
            s = "none"
        print(s)
        '''
    b = _check(tmp_path, guarded, "")
    said = _said(b)
    assert _stubs(b) == []
    monkeypatch.setattr(typemap, "without_types", lambda *a: [])
    assert _said(_check(tmp_path, guarded, "")) == said  # the same as with no stub at all


def _site(root: Path) -> Path:
    """Packages of their own: one with no types, one with py.typed, one with its stubs beside
    it, one whose stubs say partial."""
    site = root / "site"
    files = {
        "plainpkg/__init__.py": "def size(x):\n    return 1\n",
        "plainpkg/sub.py": "def double(x):\n    return 2 * x\n",
        "typedpkg/__init__.py": "def size(x: object) -> int:\n    return 1\n",
        "typedpkg/py.typed": "",
        "stubbedpkg/__init__.py": "def size(x):\n    return 1\n",
        "stubbedpkg-stubs/__init__.pyi": "def size(x: object) -> int: ...\n",
        "partialpkg/__init__.py": "def size(x):\n    return 1\n",
        "partialpkg-stubs/__init__.pyi": "def size(x: object) -> int: ...\n",
        "partialpkg-stubs/py.typed": "partial\n",
    }
    for name, text in files.items():
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(text, encoding="utf-8")
    return site


def test_a_package_with_types_gets_no_stub(tmp_path: Path) -> None:
    site = _site(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    body = '''\
        a: int = plainpkg.size(1)
        b: int = plainpkg.sub.double(2)
        c: str = typedpkg.size(1)
        d: str = stubbedpkg.size(1)
        e: str = partialpkg.size(1)
        print(a, b, c, d, e)
        '''
    top = "import plainpkg\nimport plainpkg.sub\nimport typedpkg\nimport stubbedpkg\nimport partialpkg\n"
    (work / "main.bogo").write_text(in_main(body, top), encoding="utf-8", newline="\n")
    home = tmp_path / "home"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), str(site)]), "BOGOLANG_HOME": str(home),
           "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    r = subprocess.run([sys.executable, "-m", "bogolang", "check", "--json", "main.bogo"], cwd=work, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    found = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]
    said = [(d["line"], d["message"]) for d in found if d["level"] == "error"]
    # the three typed packages keep their types: each wrong line is refused by its type
    assert said == [(k, "this value is an int, but the variable is declared as str") for k in (12, 13, 14)], \
        r.stdout + r.stderr
    check = next(home.rglob("gen-check"))
    assert sorted(p.relative_to(check).as_posix() for p in check.rglob("*.pyi")) == [
        "plainpkg/__init__.pyi", "plainpkg/sub/__init__.pyi"]
