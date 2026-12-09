"""The last stage: run a checked program.  python -m bogolang._exec ROOT GEN ENTRY [args...]

The Python text comes from GEN, but every file is compiled under the name of its .bogo
file and with the .bogo line numbers, so a traceback shows the .bogo file and line.
"""
from __future__ import annotations

import ast
import importlib.abc
import importlib.machinery
import importlib.util
import os
import re
import sys
import traceback
import types
from pathlib import Path
from typing import TYPE_CHECKING, cast

from . import diag, flow, listen

if TYPE_CHECKING:
    from _typeshed.importlib import LoaderProtocol


def _code(root: Path, gen: Path, bogo: Path) -> types.CodeType:
    text = (gen / bogo.relative_to(root).with_suffix(".py")).read_text(encoding="utf-8")
    from .checker import quiet_parse  # the check has said what Python warns of

    tree = quiet_parse(text)
    # the checker added one line that imports the built-in names: give the lines below it
    # their .bogo numbers back
    added = next((n.lineno for n in tree.body
                  if isinstance(n, ast.ImportFrom) and n.module == "bogolang.prelude"), None)
    if added is not None:
        for node in ast.walk(tree):
            if getattr(node, "lineno", 0) > added:
                node.lineno -= 1  # type: ignore[attr-defined]
                node.end_lineno -= 1  # type: ignore[attr-defined]
    if added is not None:
        _home(tree, bogo, text.split("\n")[:added - 1] + text.split("\n")[added:])
    return compile(ast.fix_missing_locations(_Loops().visit(tree)), str(bogo), "exec")


def _home(tree: ast.Module, bogo: Path, lines: list[str]) -> None:
    """Carry the places of the written Python back to the .bogo file through the writer's map, so
    the marks under a line of a traceback stand under the right characters (DESIGN.md 76.23 C.7).
    lines: the generated text without its added line. The file is read again to have the map; when
    it does not give this text (it changed since its check), the places are left as they are."""
    from .checker import quiet_parse, tests_added
    from .diag import BogoError
    from .reader import read_source

    try:
        src = read_source(bogo)
        text, added = tests_added(src.text, quiet_parse(src.text))
    except (OSError, UnicodeDecodeError, BogoError, SyntaxError):
        return
    if text.split("\n") != lines:
        return
    original = src.text.split("\n")
    shown = [s.removesuffix("\r") for s in bogo.read_text(encoding="utf-8-sig").split("\n")]

    def back(line: int, offset: int) -> tuple[int, int]:
        """A place of the generated text (a byte column) as a place of the written text (characters)."""
        col = len(lines[line - 1].encode("utf-8")[:offset].decode("utf-8", "replace"))
        for at, size in sorted(added.get(line, [])):
            if col < at:
                break
            col = max(at, col - size)  # inside what the check put in: its place
        return line, min(col, len(original[line - 1]))

    def byte(line: int, col: int) -> int:
        return len(shown[line - 1][:col].encode("utf-8")) if line <= len(shown) else col

    for node in ast.walk(tree):
        line: int = getattr(node, "lineno", 0)
        if not 1 <= line <= len(lines):
            continue
        col: int = getattr(node, "col_offset", 0)
        end_line: int = getattr(node, "end_lineno", None) or line
        a = back(line, col)
        b = back(end_line, getattr(node, "end_col_offset", None) or col) if end_line <= len(lines) else a
        p = src.place(*a, *b) if b > a else src.place(*a)
        setattr(node, "lineno", p.line)
        setattr(node, "col_offset", byte(p.line, p.col))
        setattr(node, "end_lineno", p.end_line)
        setattr(node, "end_col_offset", byte(p.end_line, p.end_col))


def class_key(name: str) -> str:
    """What is compared between the name of a file and the name of its class (DESIGN.md 53.4):
    the letters and digits, in small letters. link_check, LinkCheck and link-check are one."""
    return re.sub(r"[^0-9a-z]", "", name.lower())


def class_name(stem: str) -> str:
    """The class name to suggest for a file: link_check -> LinkCheck. A class name cannot start
    with a digit, so 1st_check gives _1stCheck: the underscore is not compared, and the name matches."""
    words = [w for w in re.split(r"[^0-9A-Za-z]+", stem) if w]
    name = "".join(w[:1].upper() + w[1:] for w in words) or "Main"
    return name if not name[0].isdigit() else "_" + name


NO_MAIN = "This file has no class {name} with a main method."


def _marked(node: ast.For, name: str) -> bool:
    return isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Name) and node.iter.func.id == name


class _Skips(ast.NodeTransformer):
    """In the body of a parallel block, `continue` ends the run of the current item."""

    def visit_Continue(self, node: ast.Continue) -> ast.AST:
        return ast.copy_location(ast.Return(value=None), node)

    def _keep(self, node: ast.AST) -> ast.AST:
        return node  # an inner loop or function keeps its own continue

    visit_For = visit_While = visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = visit_ClassDef = _keep


class _Loops(ast.NodeTransformer):
    """Rebuild the two loops that the text only marks (see bogolang.flow)."""

    def visit_For(self, node: ast.For) -> ast.AST | list[ast.stmt]:
        self.generic_visit(node)
        if _marked(node, "__bogo_parallel__"):
            # for x in __bogo_parallel__(items, n): BODY
            #   becomes   def run(item): x = item; BODY      then   __bogo_run_parallel__(run, items, n)
            assert isinstance(node.iter, ast.Call)
            name = f"__bogo_block_{node.lineno}_{node.col_offset}__"
            take = ast.Assign(targets=[node.target], value=ast.Name("__bogo_item__", ast.Load()))
            body = [take] + [_Skips().visit(s) for s in node.body]
            run = ast.FunctionDef(name=name, body=body, decorator_list=[], type_params=[],
                                  args=ast.arguments(posonlyargs=[], args=[ast.arg("__bogo_item__")],
                                                     kwonlyargs=[], kw_defaults=[], defaults=[]))
            call = ast.Expr(ast.Call(ast.Name("__bogo_run_parallel__", ast.Load()),
                                     [ast.Name(name, ast.Load()), *node.iter.args], []))
            return [ast.copy_location(run, node), ast.copy_location(call, node)]
        if _marked(node, "__bogo_rule__"):
            # for d, config, show in __bogo_rule__(name, where): TESTS
            #   becomes   def rule(d, config, show): TESTS      then   __bogo_add_rule__(rule, name, where)
            assert isinstance(node.iter, ast.Call) and isinstance(node.target, ast.Tuple)
            name = f"__bogo_rule_{node.lineno}_{node.col_offset}__"
            names = [t.id for t in node.target.elts if isinstance(t, ast.Name)]
            run = ast.FunctionDef(name=name, body=node.body, decorator_list=[], type_params=[],
                                  args=ast.arguments(posonlyargs=[], args=[ast.arg(n) for n in names],
                                                     kwonlyargs=[], kw_defaults=[], defaults=[]))
            call = ast.Expr(ast.Call(ast.Name("__bogo_add_rule__", ast.Load()),
                                     [ast.Name(name, ast.Load()), *node.iter.args], []))
            return [ast.copy_location(run, node), ast.copy_location(call, node)]
        if _marked(node, "__bogo_retry__"):
            # the body becomes:  try: BODY   except Exception as e: __bogo_try__.failed(e)   else: break
            failed = ast.Expr(ast.Call(ast.Attribute(ast.Name("__bogo_try__", ast.Load()), "failed", ast.Load()),
                                       [ast.Name("__bogo_error__", ast.Load())], []))
            handler = ast.ExceptHandler(type=ast.Name("Exception", ast.Load()), name="__bogo_error__", body=[failed])
            node.body = [ast.copy_location(ast.Try(body=node.body, handlers=[handler], orelse=[ast.Break()],
                                                   finalbody=[]), node)]
        return node


def _own_frames(tb: types.TracebackType | None) -> list[traceback.FrameSummary]:
    """The program's own lines, without the inside of Bogolang."""
    own = str(Path(__file__).resolve().parent)
    frames = []
    for f in traceback.extract_tb(tb):
        if f.filename.startswith((own, "<frozen ")) or Path(f.filename).parts[:1] == ("bogolang",):
            continue  # the inside of Bogolang (in a packed program its files have no full path)
        frames.append(f)
    # a built-in that works in threads (ping through the system's tool, scan, audit) raises through
    # Python's pool: those lines come after the program's last own line and say nothing to it (DESIGN.md 87.20)
    while frames and Path(frames[-1].filename).parent.parts[-2:] == ("concurrent", "futures"):
        frames.pop()
    return frames


class _Loader(importlib.abc.Loader):
    def __init__(self, root: Path, gen: Path, bogo: Path) -> None:
        self.root, self.gen, self.bogo = root, gen, bogo

    def exec_module(self, module: types.ModuleType) -> None:
        module.__file__ = str(self.bogo)
        exec(_code(self.root, self.gen, self.bogo), module.__dict__)


class _Finder(importlib.abc.MetaPathFinder):
    """`import a.b` loads ROOT/a/b.bogo when that file exists."""

    def __init__(self, root: Path, gen: Path) -> None:
        self.root, self.gen = root, gen

    def find_spec(self, fullname: str, path: object = None, target: object = None) -> importlib.machinery.ModuleSpec | None:
        bogo = self.root.joinpath(*fullname.split(".")).with_suffix(".bogo")
        if not bogo.is_file():
            return None
        # Python 3.15 took load_module out of a loader; the type checker's own notes still ask for it
        loader = cast("LoaderProtocol", _Loader(self.root, self.gen, bogo))
        return importlib.util.spec_from_loader(fullname, loader, origin=str(bogo))


def for_packed(text: str) -> str:
    """Inside a packed program there is no bogo command (DESIGN.md 40.7). An error that tells the
    engineer to run one names the file's own option instead."""
    if not getattr(sys, "frozen", False):
        return text
    app = Path(sys.executable).name
    return (text.replace("bogo login", f"{app} --login").replace("bogo logout", f"{app} --logout")
            .replace("Run bogo sync to install it.", f"Run {app} --about to see what this file holds."))


def error_text(e: BaseException) -> str:
    """An error as a run shows it: the program's own lines only, not the inside of Bogolang, then the
    error. No chained part. bogo shell shows its errors through it too (DESIGN.md 87.21)."""
    frames = _own_frames(e.__traceback__)
    said = "".join(traceback.format_exception_only(e))
    if type(e).__module__.startswith("bogolang."):  # BogoWindowError, not bogolang.flow.BogoWindowError
        said = said.removeprefix(type(e).__module__ + ".")
    return "Traceback (most recent call last):\n" + "".join(traceback.format_list(frames)) + for_packed(said)


def main(argv: list[str]) -> None:
    diag.one_stop_per_key()  # DESIGN.md 90.18, 1; a packed program comes here too
    root, gen, entry = (Path(a).resolve() for a in argv[:3])
    sys.meta_path.insert(0, _Finder(root, gen))
    sys.path.insert(0, str(root))  # plain .py files beside the program stay importable
    sys.argv = [str(entry), *argv[3:]]
    module = types.ModuleType("__main__")
    module.__file__ = str(entry)
    sys.modules["__main__"] = module
    code = 0
    stopped = False
    try:
        exec(_code(root, gen, entry), module.__dict__)
        # the program starts in main, a static method of the class named after the file (DESIGN.md 53.4)
        starts = [v for v in list(module.__dict__.values()) if isinstance(v, type) and v.__module__ == "__main__"
                  and class_key(v.__name__) == class_key(entry.stem) and callable(vars(v).get("main"))]
        if not starts:
            print(NO_MAIN.format(name=class_name(entry.stem)), file=sys.stderr)
            sys.exit(2)
        getattr(starts[0], "main")(argv[3:])
        code = listen.at_end()  # open listeners keep the program alive (DESIGN.md 29.5)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0 if e.code is None else 1
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
    except Exception as e:
        print(error_text(e), end="", file=sys.stderr)
        code = 1
    except KeyboardInterrupt:  # Ctrl+C is a stop, not an error (DESIGN.md 89.38)
        diag.stop_under_way()
        code, stopped = 130, True
    finally:
        _wrap_up()
    if stopped:  # after the run record, as 89.38 orders it
        print(diag.STOPPED, file=sys.stderr)
    sys.exit(code or flow.finish())


def _wrap_up() -> None:
    """What a run owes at its end, whether it worked or not: the run record (DESIGN.md 6.4)."""
    target = os.environ.get("BOGO_RECORD")
    if target is not None:
        from . import device

        device.write_record("" if target == "-" else target)


if __name__ == "__main__":
    main(sys.argv[1:])
