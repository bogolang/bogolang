"""Independent tests of DESIGN.md 89.35: a package with no types, used through its name.

Written from the design section alone (its table of forms and its points 1 to 4 and 7), with the
pages docs/language.md, docs/language-reference.md (rules 6.5 to 6.9, 10.4.1, 11.3, 11.4),
docs/tools.md and docs/vscode.md, before the code of the check was read.

The packages are made here by hand, as small wheel files in a temporary folder, and added to ONE
project with `bogo add NAME --from FOLDER`. Nothing is downloaded and nothing is contacted.

In a project `bogo check` covers every `.bogo` file of the project (tools.md), so each test
writes its own file, checks it, and takes it away again before the next test.

Most refused rows are compared with the `from` form of the same use: the design says "Every
message of a refused row is the one the `from` form gives for the same use". The reference is
computed by checking the `from` form here, never written by heart.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from conftest import in_main

WIN = sys.platform == "win32"
STEP_TIMEOUT = 5 * 60
CHECK_TIMEOUT = 3 * 60


def _bogo() -> list[str]:
    exe = Path(sys.executable).parent / ("bogo.exe" if WIN else "bogo")
    if exe.exists():
        return [str(exe)]
    return [sys.executable, "-m", "bogolang"]


# =============================================================================================
# Processes: every one has a timeout and is killed with its children
# =============================================================================================


@dataclass
class Result:
    code: int
    out: str
    err: str

    def show(self) -> str:
        return f"exit code {self.code}\n--- out\n{self.out}\n--- err\n{self.err}"


def kill_tree(p: subprocess.Popen[bytes]) -> None:
    """End a process and its children: a plain kill ends only the launcher on Windows."""
    if p.poll() is None:
        if WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=30)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def start(cmd: list[str], cwd: Path | None = None, **kw: Any) -> subprocess.Popen[bytes]:
    if not WIN:
        kw["start_new_session"] = True  # so the whole group can be killed
    return subprocess.Popen(cmd, cwd=cwd, **kw)


def run(cmd: list[str], cwd: Path, timeout: float = CHECK_TIMEOUT) -> Result:
    proc = start(cmd, cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        raise AssertionError(f"{cmd} did not end in {timeout} s and was killed with its children")
    except BaseException:
        kill_tree(proc)
        raise

    def text(b: bytes) -> str:
        return b.decode("utf-8", errors="replace").replace("\r\n", "\n")

    return Result(proc.returncode, text(out), text(err))


# =============================================================================================
# The wheel files, made by hand
# =============================================================================================


def make_wheel(folder: Path, dist: str, files: dict[str, str], version: str = "1.0") -> Path:
    """A wheel is a zip with the package files and NAME-VERSION.dist-info holding METADATA, WHEEL
    and RECORD."""
    under = dist.replace("-", "_")
    info = f"{under}-{version}.dist-info"
    entries = dict(files)
    entries[f"{info}/METADATA"] = f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\nSummary: a test package\n"
    entries[f"{info}/WHEEL"] = "Wheel-Version: 1.0\nGenerator: by-hand\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    record = []
    for name, text in entries.items():
        data = text.encode("utf-8")
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{name},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    entries[f"{info}/RECORD"] = "\n".join(record) + "\n"
    path = folder / f"{under}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in entries.items():
            z.writestr(name, text)
    return path


OLDPKG_INIT = '''\
CONST = 3
ITEMS = ["a", "b"]


def banner():
    return "old banner"


def number():
    return 42


class Conn:
    def __init__(self, host):
        self.host = host

    def read_banner(self):
        return "banner of " + self.host


def connect(host):
    return Conn(host)
'''

OLDPKG_SUB = '''\
SUBCONST = 7
SUBITEMS = ["x", "y"]


def subnum():
    return 41


def subtext():
    return "sub text"


class SubConn:
    def __init__(self, host):
        self.host = host

    def read_banner(self):
        return "sub banner " + self.host


def subconnect(host):
    return SubConn(host)
'''

TYPED_INIT = '''\
VALUE: int = 9


def size() -> int:
    return 5


def label() -> str:
    return "typed"
'''

UNTYPED_SAME = '''\
VALUE = 9


def size():
    return 5


def label():
    return "typed"
'''

STUBS_PYI = '''\
VALUE: int


def size() -> int: ...


def label() -> str: ...
'''

PACKAGES: dict[str, dict[str, str]] = {
    # no types: no py.typed
    "oldpkg": {"oldpkg/__init__.py": OLDPKG_INIT, "oldpkg/sub.py": OLDPKG_SUB},
    # with types
    "typedpkg": {"typedpkg/__init__.py": TYPED_INIT, "typedpkg/py.typed": ""},
    # py.typed says partial, one typed module and nothing else
    "partpkg": {"partpkg/__init__.py": TYPED_INIT, "partpkg/py.typed": "partial\n"},
    # no types, with its stubs installed beside it
    "oldpkg2": {"oldpkg2/__init__.py": UNTYPED_SAME},
    "oldpkg2-stubs": {"oldpkg2-stubs/__init__.pyi": STUBS_PYI},
    # no types, shadowed by a local .py file of the same name in one test
    "shadowpkg": {"shadowpkg/__init__.py": "def size():\n    return 99\n"},
}


@dataclass
class Project:
    root: Path
    adds: dict[str, Result]

    def need(self, *names: str) -> None:
        for n in names:
            r = self.adds.get(n)
            if r is None or r.code != 0:
                pytest.skip(f"the package {n} could not be added, see test_every_package_is_added")


@pytest.fixture(scope="module")
def proj(tmp_path_factory: pytest.TempPathFactory) -> Project:
    base = tmp_path_factory.mktemp("untyped")
    wheels = base / "wheels"
    wheels.mkdir()
    for dist, files in PACKAGES.items():
        make_wheel(wheels, dist, files)
    r = run([*_bogo(), "new", "demo"], base, STEP_TIMEOUT)
    assert r.code == 0, r.show()
    root = base / "demo"
    adds = {name: run([*_bogo(), "add", name, "--from", str(wheels)], root, STEP_TIMEOUT) for name in PACKAGES}
    return Project(root, adds)


# =============================================================================================
# Checking and running one file
# =============================================================================================


@dataclass
class Checked:
    name: str
    text: str
    result: Result
    diags: list[dict[str, Any]]  # the mistakes of this file only

    @property
    def errors(self) -> list[dict[str, Any]]:
        return [d for d in self.diags if d.get("level") == "error"]

    def lines(self) -> set[int]:
        return {d["line"] for d in self.errors}

    def show(self) -> str:
        src = self.text.splitlines()
        rows = [f"  {d['line']}:{d['col']}-{d.get('end_col')} {d['level']}: {d['message']} | {d.get('hint', '')}"
                f"\n      {src[d['line'] - 1] if 0 < d['line'] <= len(src) else ''}" for d in self.diags]
        return f"{self.name}:\n" + "\n".join(rows) + "\n" + self.result.show() + "\n--- program\n" + self.text


def class_of(fname: str) -> str:
    return "".join(part.capitalize() for part in Path(fname).stem.split("_"))


def parse_json(out: str) -> list[dict[str, Any]]:
    found = []
    for line in out.splitlines():
        if line.strip():
            found.append(json.loads(line))
    return found


@contextmanager
def placed(proj: Project, files: dict[str, str]) -> Iterator[None]:
    """The files stand in the project for the time of the block only."""
    paths = [proj.root / n for n in files]
    try:
        for p, text in zip(paths, files.values()):
            p.write_text(text, encoding="utf-8")
        yield
    finally:
        for p in paths:
            p.unlink(missing_ok=True)


def _check_here(proj: Project, fname: str, text: str) -> Checked:
    r = run([*_bogo(), "check", "--json", fname], proj.root)
    assert r.code in (0, 1), r.show()
    diags = [d for d in parse_json(r.out) if Path(d["file"]).name == fname]
    return Checked(fname, text, r, diags)


def check(proj: Project, fname: str, text: str, extra: dict[str, str] | None = None) -> Checked:
    with placed(proj, {fname: text, **(extra or {})}):
        return _check_here(proj, fname, text)


def check_and_run(proj: Project, fname: str, text: str) -> tuple[Checked, Result | None]:
    """Check the file; run it only when the check is clean."""
    with placed(proj, {fname: text}):
        c = _check_here(proj, fname, text)
        if c.result.code != 0:
            return c, None
        return c, run([*_bogo(), "run", fname], proj.root)


def assert_clean(c: Checked) -> None:
    assert c.result.code == 0 and not c.errors, c.show()


def assert_refused_at(c: Checked, line: int) -> None:
    assert c.result.code == 1, c.show()
    assert line in c.lines(), f"no error at line {line}\n" + c.show()


# =============================================================================================
# The forms of the table
# =============================================================================================

ROOT = {"banner": "banner", "number": "number", "CONST": "CONST", "ITEMS": "ITEMS", "connect": "connect", "Conn": "Conn"}
SUB = {"banner": "subtext", "number": "subnum", "CONST": "SUBCONST", "ITEMS": "SUBITEMS", "connect": "subconnect", "Conn": "SubConn"}

# form: (import line, prefix of each name, names)
FORMS: dict[str, tuple[str, str, dict[str, str]]] = {
    "import": ("import oldpkg", "oldpkg.", ROOT),
    "as": ("import oldpkg as p", "p.", ROOT),
    "from": ("from oldpkg import banner, number, CONST, ITEMS, connect, Conn", "", ROOT),
    "dotted": ("import oldpkg.sub", "oldpkg.sub.", SUB),
    "dotted_as": ("import oldpkg.sub as s", "s.", SUB),
    "fromsub": ("from oldpkg.sub import subtext, subnum, SUBCONST, SUBITEMS, subconnect, SubConn", "", SUB),
}
REFERENCE = {"import": "from", "as": "from", "dotted": "fromsub", "dotted_as": "fromsub"}


def names(form: str) -> dict[str, str]:
    _, prefix, table = FORMS[form]
    return {k: prefix + v for k, v in table.items()}


def program(form: str, body: str, cls: str, top: str = "") -> str:
    """A program in the class form: the import of the form, then `top`, then main with `body`.
    The body names the package's things as {banner}, {CONST} and so on."""
    head = FORMS[form][0] + "\n\n\n" + top
    return in_main(body.format(**names(form)), top=head, name=cls)


def use_line(text: str) -> int:
    """The line marked `# USE`."""
    for i, line in enumerate(text.splitlines(), 1):
        if "# USE" in line:
            return i
    raise AssertionError("no line marked # USE")


def same_text(text: str, form: str) -> str:
    """A message with the names written as the `from` form writes them.

    design unclear: 89.35 says the message is "the one the from form gives for the same use".
    Should a message quote a name, the import form spells it `oldpkg.Conn` where the from form
    spells it `Conn`. Read as: the same message, so the prefix of the form is taken away before
    the texts are compared. Nothing else is changed."""
    _, prefix, table = FORMS[form]
    if not prefix:
        return text
    return re.sub(re.escape(prefix) + r"(?=(" + "|".join(table.values()) + r")\b)", "", text)


def messages(c: Checked, form: str) -> list[tuple[int, str, str]]:
    return sorted((d["line"], same_text(d["message"], form), same_text(d.get("hint") or "", form)) for d in c.errors)


# ---------------------------------------------------------------------------------------------
# The rows that are right
# ---------------------------------------------------------------------------------------------

RIGHT_BODY = """\
a: str = {banner}()
n: int = {CONST}
k: int = {number}()
f: Untyped = {banner}
c: Untyped = {connect}("192.0.2.1")
o: Untyped = {Conn}("192.0.2.2")
b: str = c.read_banner()
b2: str = o.read_banner()
g: str = f()
print("A", a)
print("N", n)
print("K", k)
print("B", b)
print("B2", b2)
print("G", g)
"""

RIGHT_OUT = {
    "root": ["A old banner", "N 3", "K 42", "B banner of 192.0.2.1", "B2 banner of 192.0.2.2", "G old banner"],
    "sub": ["A sub text", "N 7", "K 41", "B sub banner 192.0.2.1", "B2 sub banner 192.0.2.2", "G sub text"],
}


# Table rows "right": a: str = pkg.func(...), n: int = pkg.CONST, f: Untyped = pkg.func,
# c: Untyped = pkg.connect(...) or pkg.Conn(...), then b: str = c.read_banner(); import pkg.sub
# then pkg.sub.func(...) or pkg.sub.CONST; import pkg as p / import pkg.sub as p. Each on its own
# line, so a failure names its row by its line. The values are seen at run (6.5, "tested at run").
# The forms `from` and `fromsub` do not change in 0.2.0: they must pass today already.
@pytest.mark.parametrize("form", ["from", "fromsub", "import", "as", "dotted", "dotted_as"])
def test_right_rows_pass_and_run(proj: Project, form: str) -> None:
    proj.need("oldpkg")
    fname = f"right_{form}.bogo"
    text = program(form, RIGHT_BODY, class_of(fname))
    c, r = check_and_run(proj, fname, text)
    assert_clean(c)
    assert r is not None
    assert r.code == 0, r.show()
    want = RIGHT_OUT["sub" if FORMS[form][2] is SUB else "root"]
    assert r.out.splitlines() == want, r.show()


WRONG_AT_RUN = """\
print("before")
n: int = {banner}()  # USE
print("after", n)
"""


# 6.5: "That line is tested when the program runs: a value of another type stops the program
# there." The table: `a: str = pkg.func(...)` and `n: int = pkg.CONST` are "right, tested at run".
# With a wrong written type the check is clean and the run stops on that line.
# design unclear: the pages do not name the error of 6.5 (language.md says only "the program
# stops there with a clear message"; conformance t19 says `raises` with no name). Read as: exit
# code 1 (tools.md: an error the program does not catch ends it with 1), "after" never printed,
# and the error output names the file and the line and speaks of a type.
@pytest.mark.parametrize("form", ["from", "import", "as", "dotted"])
def test_wrong_written_type_stops_at_run(proj: Project, form: str) -> None:
    proj.need("oldpkg")
    fname = f"wrong_run_{form}.bogo"
    text = program(form, WRONG_AT_RUN, class_of(fname))
    line = use_line(text)
    c, r = check_and_run(proj, fname, text)
    assert_clean(c)
    assert r is not None
    assert r.code == 1, r.show()
    assert "before" in r.out and "after" not in r.out, r.show()
    both = r.out + r.err
    assert fname in both and re.search(rf"\b{line}\b", both), f"the line {line} is not named\n" + r.show()
    assert "type" in both.lower(), r.show()


# ---------------------------------------------------------------------------------------------
# The rows that are refused
# ---------------------------------------------------------------------------------------------

HELPER = """\
class Helper:
    @staticmethod
    def take(items: list[str]) -> int:
        return len(items)


"""


@dataclass
class Row:
    body: str
    value: str = ""  # the value the mark must cover ("marked on the whole value")
    top: str = ""


# Table rows "refused". `value` is set where the design says "marked on the whole value".
ROWS: dict[str, Row] = {
    "no_type": Row('x = {banner}()  # USE\n'),
    "print_call": Row('print({banner}())  # USE\n', value="{banner}()"),
    "print_const": Row('print({CONST})  # USE\n', value="{CONST}"),
    "fstring": Row('t: str = f"{{{CONST}}}"  # USE\nprint(t)\n', value="{CONST}"),
    "if_const": Row('if {CONST}:  # USE\n    print("yes")\n', value="{CONST}"),
    "for_items": Row('for x in {ITEMS}:  # USE\n    print("item")\n'),
    "len_items": Row('n: int = len({ITEMS})  # USE\nprint(n)\n'),
    "typed_input": Row('n: int = Helper.take({ITEMS})  # USE\nprint(n)\n', top=HELPER),
    "chain": Row('b: str = {connect}("192.0.2.1").read_banner()  # USE\nprint(b)\n'),
    "isinstance": Row('v: object = 1\nok: bool = isinstance(v, {Conn})  # USE\nprint(ok)\n'),
    "type_written": Row('c: {Conn} = {connect}("192.0.2.1")  # USE\n'),
    "untyped_result": Row('t: Untyped = {connect}("192.0.2.1")\nn = t.read_banner()  # USE\n'),
}

# The forms of `import pkg.sub` are tried on a few rows, to keep the number of checks small.
SUB_ROWS = ["no_type", "print_call", "for_items", "chain"]

CASES = [(row, form) for row in ROWS for form in ("import", "as")] + [
    (row, form) for row in SUB_ROWS for form in ("dotted", "dotted_as")
]


def refused_program(row: str, form: str) -> str:
    r = ROWS[row]
    return program(form, r.body, "Main", top=r.top)


@functools.cache
def _reference(root: str, row: str, ref_form: str) -> Checked:
    proj = Project(Path(root), {})
    return check(proj, f"ref_{row}_{ref_form}.bogo", refused_program(row, ref_form))


def reference(proj: Project, row: str, form: str) -> Checked:
    """The check of the `from` form of the same use. It does not change in 0.2.0, so it must be
    refused today on the line of the use, as the table's last column says."""
    ref_form = REFERENCE[form]
    ref = _reference(str(proj.root), row, ref_form)
    assert_refused_at(ref, use_line(ref.text))
    return ref


def covers(c: Checked, line: int, value: str) -> bool:
    src = c.text.splitlines()[line - 1]
    start = src.index(value) + 1
    end = start + len(value) - 1
    return any(d["line"] == line and d.get("end_line", line) == line and d["col"] <= start and d["end_col"] >= end
               for d in c.errors)


# Every refused row, in each import form, beside the `from` form: refused on the line of the use,
# with the same messages ("Every message of a refused row is the one the from form gives for the
# same use"), and where the design says "marked on the whole value", the mark covers the whole
# value, not only the name of the package.
@pytest.mark.parametrize(("row", "form"), CASES, ids=[f"{r}-{f}" for r, f in CASES])
def test_refused_row_is_refused_like_the_from_form(proj: Project, row: str, form: str) -> None:
    proj.need("oldpkg")
    ref = reference(proj, row, form)
    text = refused_program(row, form)
    c = check(proj, f"row_{row}_{form}.bogo", text)
    line = use_line(text)
    assert_refused_at(c, line)
    assert messages(c, form) == messages(ref, REFERENCE[form]), (
        "not the messages of the from form\n--- this form\n" + c.show() + "\n--- from form\n" + ref.show())
    value = ROWS[row].value
    if value:
        v = value.format(**names(form))
        assert covers(c, line, v), f"no mark covers the whole value {v!r}\n" + c.show()
        # the reference itself is marked so: the test reads the design as the from form shows it
        assert covers(ref, line, value.format(**names(REFERENCE[form]))), ref.show()


# ---------------------------------------------------------------------------------------------
# The kept form, the stated limit
# ---------------------------------------------------------------------------------------------


# Table: "`m: Untyped = pkg`, the module itself | right | right (kept ...)".
def test_kept_form_module_given_to_untyped(proj: Project) -> None:
    proj.need("oldpkg")
    c = check(proj, "kept_module.bogo", program("import", 'm: Untyped = oldpkg\nprint("ok")\n', "Main"))
    assert_clean(c)


# design unclear: the kept form is written `m: Untyped = pkg`; whether an alias `p` of
# `import pkg as p` is the same form is not said. Read as yes: "import pkg as p ... behave
# exactly as" the plain form, and the alias is the name of the package in that file.
def test_kept_form_with_alias(proj: Project) -> None:
    proj.need("oldpkg")
    c = check(proj, "kept_alias.bogo", program("as", 'm: Untyped = p\nprint("ok")\n', "Main"))
    assert_clean(c)


# 89.35: the message taken out for the kept form "is a message of its own, so nothing else of the
# line can hide behind it; a test shows so". Here: the kept line, and on another line a refused use;
# the second is still refused, with the message of the from form, and the kept line has no error.
def test_kept_form_hides_nothing_on_another_line(proj: Project) -> None:
    proj.need("oldpkg")
    text = program("import", 'm: Untyped = oldpkg\nprint(oldpkg.banner())  # USE\n', "Main")
    c = check(proj, "kept_and_use.bogo", text)
    line = use_line(text)
    assert_refused_at(c, line)
    assert c.lines() == {line}, c.show()
    ref = reference(proj, "print_call", "import")
    want = {(m, h) for (_, m, h) in messages(ref, "from")}
    got = {(m, h) for (_, m, h) in messages(c, "import")}
    assert got == want, c.show() + "\n--- from form\n" + ref.show()
    assert covers(c, line, "oldpkg.banner()"), c.show()


# Table: "`from pkg import sub`, then `sub.func()` | refused | refused (a stated limit:
# `from pkg.sub import func` works)".
def test_stated_limit_from_pkg_import_sub_is_refused(proj: Project) -> None:
    proj.need("oldpkg")
    fname = "limit_sub.bogo"
    text = in_main("n: int = sub.subnum()  # USE\nprint(n)\n", top="from oldpkg import sub\n\n\n", name="Main")
    c = check(proj, fname, text)
    assert_refused_at(c, use_line(text))


def test_stated_limit_from_pkg_sub_import_func_passes(proj: Project) -> None:
    proj.need("oldpkg")
    fname = "limit_func.bogo"
    text = in_main("n: int = subnum()\nprint(n)\n", top="from oldpkg.sub import subnum\n\n\n", name=class_of(fname))
    c, r = check_and_run(proj, fname, text)
    assert_clean(c)
    assert r is not None and r.code == 0 and r.out.splitlines() == ["41"], r.show() if r else c.show()


# ---------------------------------------------------------------------------------------------
# A package that is not installed (point 3)
# ---------------------------------------------------------------------------------------------

MISSING = {
    "import": "import nosuchpkg_xyz",
    "as": "import nosuchpkg_xyz as q",
    "from": "from nosuchpkg_xyz import thing",
}


# Table: "a package that is not installed | "the package X is not installed" | the same", and
# 10.4.1: "An import of a package that is not installed is an error at the line of the import."
@pytest.mark.parametrize("form", list(MISSING))
def test_not_installed_package_keeps_its_message(proj: Project, form: str) -> None:
    text = in_main('print("x")\n', top=MISSING[form] + "\n\n\n", name="Main")
    c = check(proj, f"missing_{form}.bogo", text)
    assert_refused_at(c, 2)
    at = [d for d in c.errors if d["line"] == 2]
    words = " ".join(d["message"] + " " + (d.get("hint") or "") for d in at)
    assert "not installed" in words and "nosuchpkg_xyz" in words, c.show()


TRY_ONLY = 'try:\n    import nosuchpkg_xyz  # USE\n    print("found")\nexcept ImportError:\n    print("missing")\n'
TRY_USE = 'try:\n    import nosuchpkg_xyz\n    v: str = nosuchpkg_xyz.thing()  # USE\n    print(v)\nexcept ImportError:\n    print("missing")\n'


# Point 3: "A package that is not installed keeps its own message, also inside a try that catches
# the failure of the import." 10.4.1: "An import inside a try that catches ImportError is left to
# the program": no error on the import line, and the run takes the except branch.
def test_not_installed_inside_try_is_left_to_the_program(proj: Project) -> None:
    fname = "missing_try_only.bogo"
    text = in_main(TRY_ONLY, name=class_of(fname))
    c, r = check_and_run(proj, fname, text)
    assert_clean(c)
    assert r is not None and r.code == 0 and r.out.splitlines() == ["missing"], r.show() if r else ""


# design unclear: the rule "import pkg behaves exactly as from pkg import name" is given for a
# package with no types that is installed. The way says a stub is written for a package the
# finder finds with no types, and for "stubs are known but not installed" "only when the package
# itself is installed". Read as: no stub is ever written for a package that is not installed, so
# inside a try its name keeps the behaviour of before 0.2.0 (table: "the same"): no error on the
# import line, and a use through the name is refused on its own line as before. It is not let
# through as a stubbed module would be.
def test_not_installed_inside_try_gets_no_stub(proj: Project) -> None:
    text = in_main(TRY_USE, name="Main")
    c = check(proj, "missing_try_use.bogo", text)
    line = use_line(text)
    assert_refused_at(c, line)
    assert c.lines() == {line}, c.show()


# ---------------------------------------------------------------------------------------------
# Packages with types stay strict (point 2)
# ---------------------------------------------------------------------------------------------

TYPED_RIGHT = """\
n: int = {p}size()
x = {p}size()
s: str = {p}label()
v = {p}VALUE
print(n, x, s, v)
"""

TYPED_WRONG = """\
s: str = {p}size()  # USE
print(s)
"""


def typed_program(pkg: str, form: str, body: str, cls: str = "Main") -> str:
    imports = {
        "import": (f"import {pkg}", f"{pkg}."),
        "as": (f"import {pkg} as tp", "tp."),
        "from": (f"from {pkg} import size, label, VALUE", ""),
    }
    imp, prefix = imports[form]
    return in_main(body.format(p=prefix), top=imp + "\n\n\n", name=cls)


TYPED_CASES = [("typedpkg", f) for f in ("import", "as", "from")] + [
    (pkg, f) for pkg in ("partpkg", "oldpkg2") for f in ("import", "from")]


# Table: "a package with types | checked in full | checked in full, unchanged", and point 2: one
# with py.typed, one whose py.typed says partial, one with its stubs installed beside it.
# A right use passes; a value with no written type passes where the package gives the type.
@pytest.mark.parametrize(("pkg", "form"), TYPED_CASES, ids=[f"{p}-{f}" for p, f in TYPED_CASES])
def test_typed_package_right_use_passes(proj: Project, pkg: str, form: str) -> None:
    proj.need(pkg, *(["oldpkg2-stubs"] if pkg == "oldpkg2" else []))
    c = check(proj, f"typed_ok_{pkg}_{form}.bogo", typed_program(pkg, form, TYPED_RIGHT))
    assert_clean(c)


# A wrong written type is refused BY THE CHECK, on its line, with the message of the from form.
@pytest.mark.parametrize(("pkg", "form"), TYPED_CASES, ids=[f"{p}-{f}" for p, f in TYPED_CASES])
def test_typed_package_wrong_type_refused_by_check(proj: Project, pkg: str, form: str) -> None:
    proj.need(pkg, *(["oldpkg2-stubs"] if pkg == "oldpkg2" else []))
    text = typed_program(pkg, form, TYPED_WRONG)
    c = check(proj, f"typed_bad_{pkg}_{form}.bogo", text)
    assert_refused_at(c, use_line(text))
    if form != "from":
        ref = check(proj, f"typed_bad_{pkg}_from.bogo", typed_program(pkg, "from", TYPED_WRONG))
        assert_refused_at(ref, use_line(text))
        strip = (lambda t: t.replace(f"{pkg}.", "").replace("tp.", ""))
        assert sorted((d["line"], strip(d["message"])) for d in c.errors) == sorted(
            (d["line"], d["message"]) for d in ref.errors), c.show() + "\n--- from form\n" + ref.show()


# ---------------------------------------------------------------------------------------------
# Local .py files (point 4)
# ---------------------------------------------------------------------------------------------

LOCAL_TYPED = "def size() -> int:\n    return 11\n"
LOCAL_PLAIN = "LIMIT = 2\n\n\ndef size():\n    return 4\n"


def local_program(mod: str, form: str, body: str, cls: str = "Main") -> str:
    imp, prefix = (f"import {mod}", f"{mod}.") if form == "import" else (f"from {mod} import size", "")
    return in_main(body.format(p=prefix), top=imp + "\n\n\n", name=cls)


# Point 4: "A local .py file or folder with the name of an installed package keeps its own types."
# The installed shadowpkg has no types; the local shadowpkg.py has them. Both forms give the same
# answers: a right use passes, a value with no written type passes (its type is known), a wrong
# written type is refused by the check. The run uses the local file (Python finds the folder of
# the program first).
@pytest.mark.parametrize("form", ["import", "from"])
def test_local_file_with_name_of_installed_package_keeps_its_types(proj: Project, form: str) -> None:
    proj.need("shadowpkg")
    local = {"shadowpkg.py": LOCAL_TYPED}
    fname = f"shadow_ok_{form}.bogo"
    good = local_program("shadowpkg", form, "n: int = {p}size()\nx = {p}size()\nprint(n, x)\n", class_of(fname))
    with placed(proj, local):
        c, r = check_and_run(proj, fname, good)
    assert_clean(c)
    assert r is not None and r.code == 0 and r.out.splitlines() == ["11 11"], r.show() if r else ""
    bad = local_program("shadowpkg", form, "s: str = {p}size()  # USE\nprint(s)\n")
    cb = check(proj, f"shadow_bad_{form}.bogo", bad, extra=local)
    assert_refused_at(cb, use_line(bad))


# Table: "a local .py file with no types ... unchanged". 89.35, what was seen: "A plain .py file of
# the project with no types works in both forms." 11.4: a plain .py file beside a program can be
# imported. So the import form and the from form give the same answers, today and after.
@pytest.mark.parametrize("body", ["n: int = {p}size()\nprint(n)\n", "x = {p}size()  # USE\nprint(x)\n"],
                         ids=["typed-line", "no-written-type"])
def test_local_plain_file_same_in_both_forms(proj: Project, body: str) -> None:
    local = {"plainmod.py": LOCAL_PLAIN}
    ci = check(proj, "plain_import.bogo", local_program("plainmod", "import", body), extra=local)
    cf = check(proj, "plain_from.bogo", local_program("plainmod", "from", body), extra=local)
    assert ci.result.code == cf.result.code, ci.show() + "\n--- from form\n" + cf.show()
    assert sorted((d["line"], d["message"]) for d in ci.errors) == sorted(
        (d["line"], d["message"]) for d in cf.errors), ci.show() + "\n--- from form\n" + cf.show()
    if "# USE" not in body:
        assert_clean(ci)  # "works in both forms"


# ---------------------------------------------------------------------------------------------
# The standard library and the built-in names are unchanged
# ---------------------------------------------------------------------------------------------


# 6.5 (`count: int = json.loads(text)`), types-and-units.md (literals as types).
def test_standard_library_and_builtins_pass(proj: Project) -> None:
    body = """\
d: dict[str, int] = json.loads('{"a": 1}')
n: int = d["a"]
s: str = json.dumps(d)
r: Rate = 10Mbps
t: Duration = 5s
total: Rate = r + 2Mbps
print(n, s, r, t, total)
"""
    c = check(proj, "std_ok.bogo", in_main(body, top="import json\n\n\n"))
    assert_clean(c)


# language.md: "A value from code with no types, such as json.loads(...) | the type of this value
# is unknown".
def test_standard_library_value_with_no_type_refused(proj: Project) -> None:
    text = in_main('x = json.loads("{}")  # USE\nprint(x)\n', top="import json\n\n\n")
    c = check(proj, "std_bad.bogo", text)
    line = use_line(text)
    assert_refused_at(c, line)
    assert any(d["line"] == line and "the type of this value is unknown" in d["message"] for d in c.errors), c.show()


# types-and-units.md: "`20Mbps + -18.5dBm` | `cannot use + between Rate and Power`".
def test_builtin_wrong_sum_refused(proj: Project) -> None:
    text = in_main("bad = 20Mbps + -18.5dBm  # USE\nprint(bad)\n")
    c = check(proj, "units_bad.bogo", text)
    line = use_line(text)
    assert_refused_at(c, line)
    assert any(d["line"] == line and "cannot use + between Rate and Power" in d["message"] for d in c.errors), c.show()


# ---------------------------------------------------------------------------------------------
# The adds themselves, and where the stubs live
# ---------------------------------------------------------------------------------------------


def test_every_package_is_added(proj: Project) -> None:
    bad = {n: r.show() for n, r in proj.adds.items() if r.code != 0}
    assert not bad, bad
    toml = (proj.root / "bogo.toml").read_text(encoding="utf-8").lower()
    for n in PACKAGES:
        assert n in toml or n.replace("-", "_") in toml, toml


STUB_LINE = "def __getattr__(name: str) -> Any"


def stub_files(roots: list[Path]) -> list[Path]:
    """Files that hold the one-line stub of 89.35, outside the installed packages."""
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            if p.suffix not in (".py", ".pyi") or not p.is_file():
                continue
            low = [x.lower() for x in p.parts]
            if "site-packages" in low or "engines" in low:
                continue
            try:
                if STUB_LINE in p.read_text(encoding="utf-8", errors="replace"):
                    found.append(p)
            except OSError:
                continue
    return found


# 89.35: "The stubs live in `gen-check` only. They never reach `gen` and are never run." After a
# `bogo run` of a right program, no stub stands in a folder named `gen`. That the run gave the
# right values already shows the stub was not run (a stub's `__getattr__` gives no function).
# A package with types is never given a stub (point 2): no stub carries the name of one.
# design unclear: the pages do not say where `gen` and `gen-check` are. Read as: folders of
# those names somewhere under the project or the Bogolang home (BOGOLANG_HOME).
def test_stubs_never_reach_the_run_folder(proj: Project) -> None:
    proj.need("oldpkg")
    fname = "stub_where.bogo"
    c, r = check_and_run(proj, fname, program("import", RIGHT_BODY, class_of(fname)))
    assert_clean(c)
    assert r is not None and r.code == 0 and r.out.splitlines() == RIGHT_OUT["root"], r.show() if r else ""
    roots = [proj.root, Path(os.environ.get("BOGOLANG_HOME", proj.root))]
    found = stub_files(roots)
    print("stub files found:", *[str(p) for p in found] or ["none"], sep="\n  ")
    in_gen = [p for p in found if "gen" in [x.lower() for x in p.parts]]
    assert not in_gen, f"stubs in the folder of the run: {in_gen}"
    outside = [p for p in found if "gen-check" not in [x.lower() for x in p.parts]]
    assert not outside, f"stubs outside gen-check: {outside}"
    typed = [p for p in found if any(n in [x.lower() for x in p.parts] or p.stem == n
                                     for n in ("typedpkg", "partpkg", "oldpkg2", "shadowpkg"))]
    assert not typed, f"a package with types got a stub: {typed}"


# =============================================================================================
# The language server (point 7). The small client is copied from tests/test_lsp_independent.py.
# =============================================================================================

LSP = [sys.executable, "-m", "bogolang", "lsp"]
CHECK_WAIT = 120.0
WAIT = 20.0
OUT_HEADER = re.compile(rb"Content-Length: (\d+)\r\n\r\n")
Msg = dict[str, Any]


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def path_of(uri: str) -> str:
    u = urlparse(uri)
    if u.scheme != "file":
        return ""
    return norm(url2pathname(u.path))


def alive(pid: int) -> bool:
    if WIN:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=30).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_pid(pid: int) -> None:
    if WIN:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=30)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


class Client:
    """A small LSP client on `bogo lsp`."""

    def __init__(self, cwd: Path) -> None:
        self.proc = start(LSP, cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.err = bytearray()
        self.msgs: list[Msg] = []
        self.faults: list[str] = []
        self.workers: set[int] = set()
        self.done = False
        self.cond = threading.Condition()
        self.next_id = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        while chunk := self.proc.stderr.read1(4096):
            self.err += chunk

    def _read(self) -> None:
        assert self.proc.stdout is not None
        buf = b""
        broken = False
        while chunk := self.proc.stdout.read1(65536):
            if broken:
                continue
            buf += chunk
            while True:
                i = buf.find(b"\r\n\r\n")
                if i < 0:
                    break
                m = OUT_HEADER.fullmatch(buf[: i + 4])
                if not m:
                    self.faults.append(f"not an exact header: {buf[: i + 4]!r}")
                    broken = True
                    break
                n = int(m.group(1))
                if len(buf) < i + 4 + n:
                    break
                body, buf = buf[i + 4 : i + 4 + n], buf[i + 4 + n :]
                try:
                    msg = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    self.faults.append(f"a body that is not JSON in UTF-8: {body[:200]!r}")
                    broken = True
                    break
                with self.cond:
                    self.msgs.append(msg)
                    self.cond.notify_all()
        with self.cond:
            self.done = True
            self.cond.notify_all()

    def tail(self) -> str:
        return "\nstandard error of the server:\n" + bytes(self.err[-3000:]).decode("utf-8", "replace")

    def count(self) -> int:
        with self.cond:
            return len(self.msgs)

    def wait_for(self, pred: Callable[[Msg], bool], timeout: float = WAIT, start: int = 0, what: str = "message") -> Msg:
        end = time.monotonic() + timeout
        with self.cond:
            i = start
            while True:
                while i < len(self.msgs):
                    if pred(self.msgs[i]):
                        return self.msgs[i]
                    i += 1
                left = end - time.monotonic()
                if left <= 0 or self.done:
                    pytest.fail(f"no {what} within {timeout} s (output ended: {self.done})" + self.tail())
                self.cond.wait(min(left, 0.5))

    def send(self, obj: Msg) -> None:
        assert self.proc.stdin is not None
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def request(self, method: str, params: Any = None, timeout: float = WAIT) -> Msg:
        start_at = self.count()
        self.next_id += 1
        rid = self.next_id
        msg: Msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.wait_for(lambda m: m.get("id") == rid and "method" not in m, timeout, start_at, f"answer to {rid}")

    def notify(self, method: str, params: Any = None) -> None:
        msg: Msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)

    def initialize(self, opts: Any = None) -> None:
        params: Msg = {"processId": os.getpid(), "rootUri": None, "capabilities": {}}
        if opts is not None:
            params["initializationOptions"] = opts
        r = self.request("initialize", params)
        assert "result" in r, r
        self.notify("initialized", {})

    def status(self) -> None:
        r = self.request("bogolang/status")
        res = r.get("result")
        if isinstance(res, dict) and isinstance(res.get("worker"), int):
            self.workers.add(res["worker"])

    def open(self, path: Path, text: str, version: int = 1) -> None:
        self.notify("textDocument/didOpen", {"textDocument": {"uri": path.as_uri(), "languageId": "bogolang",
                                                              "version": version, "text": text}})

    def published(self, path: Path, version: int | None = None, timeout: float = CHECK_WAIT) -> list[Msg]:
        p = norm(path)

        def ok(m: Msg) -> bool:
            if m.get("method") != "textDocument/publishDiagnostics":
                return False
            prm = m.get("params") or {}
            return path_of(prm.get("uri", "")) == p and (version is None or prm.get("version") == version)

        got = self.wait_for(ok, timeout, 0, f"publishDiagnostics for {path.name}")
        return got["params"]["diagnostics"]

    def kill(self) -> None:
        try:
            if self.proc.poll() is None and not self.done:
                self.status()
        except BaseException:
            pass
        kill_tree(self.proc)
        for pid in self.workers:
            if alive(pid):
                kill_pid(pid)
        self.reader.join(10)
        for f in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                if f:
                    f.close()
            except OSError:
                pass


LSP_FILES = {
    "lsp_right.bogo": program("import", RIGHT_BODY, "LspRight"),
    "lsp_bare.bogo": program("import", ROWS["print_call"].body, "LspBare"),
    "lsp_notype.bogo": program("import", ROWS["no_type"].body, "LspNotype"),
}


# Point 7: "The language server gives the same mistakes as `bogo check` on these forms." One right
# form and two refused ones; the lines and the messages of the server are those of
# `bogo check --json` (the extension shows message, then hint on the next line: vscode.md).
def test_language_server_gives_the_mistakes_of_check(proj: Project) -> None:
    proj.need("oldpkg")
    with placed(proj, LSP_FILES):
        r = run([*_bogo(), "check", "--json", "lsp_right.bogo"], proj.root)
        assert r.code in (0, 1), r.show()
        want: dict[str, list[tuple[int, str]]] = {n: [] for n in LSP_FILES}
        for d in parse_json(r.out):
            n = Path(d["file"]).name
            if n in want:
                want[n].append((d["line"] - 1, d["message"] + ("\n" + d["hint"] if d.get("hint") else "")))
        assert not want["lsp_right.bogo"], r.show()
        assert want["lsp_bare.bogo"] and want["lsp_notype.bogo"], r.show()
        c = Client(proj.root)
        try:
            c.initialize({"checkDelay": 100})
            for n, text in LSP_FILES.items():
                c.open(proj.root / n, text)
            for n in LSP_FILES:
                got = c.published(proj.root / n, version=1)
                pairs = sorted((d["range"]["start"]["line"], d["message"]) for d in got)
                assert pairs == sorted(want[n]), f"{n}: server {pairs} check {sorted(want[n])}" + c.tail()
            assert not c.faults, c.faults
        finally:
            c.kill()
