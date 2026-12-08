"""bogo shell: an interactive prompt with the built-in names (DESIGN.md 40.3).

python -m bogolang.shell

Each entry goes through stage 1, so the literals and the new statements work. Types are not
checked here. The change block is refused: a change is written in a file.
"""
from __future__ import annotations

import ast
import code
import codeop
import dataclasses
import sys
from pathlib import Path

import bogolang

from . import _exec
from .parser import parse
from .tree import Statement, walk
from .writer import write

NO_CHANGE = ("A change is not made from the shell. Write it in a file and run it with bogo run: "
             "there the checker demands its rollback, and the backup is kept.")
# The mistakes the shell shows, by where they come from, the first kind first. body is the rule of
# the body of a class (reference 5.2): the shell holds a class to it since DESIGN.md 76.19, which
# closed the open point of 76.15. Take body out of this line and the shell runs no such rule.
SHOWN = ("rule", "body", "literal", "header", "comprehension")


def translate(source: str, names: set[str]) -> str | None:
    """Shell text into Python text. None when more lines are needed.
    ValueError, with a sentence to show, for what the shell refuses or cannot read."""
    f = parse(source, shell=True)
    if any(isinstance(n, Statement) and n.kind == "change" for n in walk(f.body)):
        raise ValueError(NO_CHANGE)
    errors = sorted((e for e in f.errors if e.origin in SHOWN and e.level == "error"),
                    key=lambda e: SHOWN.index(e.origin))
    if any(e.origin in ("rule", "body") for e in errors) and not source.endswith("\n"):
        return None  # a rule or a class is still being typed
    if errors:
        d = errors[0]
        raise ValueError(d.message + (f"\n{d.hint}" if d.hint else ""))
    text = write(f).text
    # brackets may be left out after the name of a built-in function: ping 10.0.0.1
    one = text.strip()
    head, _, rest = one.partition(" ")
    if "\n" not in one and rest.strip() and head in names:
        try:
            ast.parse(one)
        except SyntaxError:
            call = f"{head}({rest.strip()})"
            try:
                ast.parse(call)
            except SyntaxError:
                pass  # not that either: let Python show the mistake in the line as typed
            else:
                return call
    try:
        if codeop.compile_command(text, "<shell>", "single") is None:
            return None  # a block or a bracket is still open
    except (SyntaxError, ValueError, OverflowError):
        pass  # the shell shows the mistake when it compiles the text
    return text


class Shell(code.InteractiveConsole):
    def __init__(self) -> None:
        names: dict[str, object] = {"__name__": "__main__"}
        exec("from bogolang.prelude import *", names)
        super().__init__(names, "<shell>")
        self.functions = {n for n, v in names.items()
                          if callable(v) and not isinstance(v, type) and not n.startswith("_")}
        sys.displayhook = self.show

    def show(self, value: object) -> None:
        """Show a result, and keep it in `_`. A list of rows is shown as table() shows it."""
        if value is None:
            return
        self.locals["_"] = value
        rows = value if isinstance(value, list) else None
        if rows and (dataclasses.is_dataclass(rows[0]) or isinstance(rows[0], dict)):
            from .output import table

            try:
                table(rows)
                return
            except Exception:
                pass  # rows that table() cannot draw are shown as Python shows them
        print(value if type(value).__module__.startswith("bogolang.") else repr(value))

    def runsource(self, source: str, filename: str = "<shell>", symbol: str = "single") -> bool:
        # a byte-order mark at the start of the input (a pipe of Windows PowerShell writes one) is no text
        source = source.removeprefix("﻿")
        if source.strip() in ("exit", "quit"):
            raise SystemExit(0)
        try:
            text = translate(source, self.functions)
        except ValueError as e:
            self.write(f"{e}\n")
            return False
        if text is None:
            return True
        try:
            if codeop.compile_command(text, filename, symbol) is None:
                return True  # more lines are needed
            tree = _exec._Loops().visit(ast.parse(text, filename, "single"))
            ready = compile(ast.fix_missing_locations(tree), filename, "single")
        except (SyntaxError, ValueError, OverflowError):
            self.showsyntaxerror(filename)
            return False
        self.runcode(ready)
        return False

    def showtraceback(self) -> None:
        """An error is shown as a run shows it, with the lines typed here and those of the user's own
        files only (DESIGN.md 87.21). KeyboardInterrupt and the like keep the form of Python's console."""
        e = sys.exception()
        if not isinstance(e, Exception) or e.__traceback__ is None:
            super().showtraceback()
            return
        # the first line is the console's own call (code.py), which Python's console drops too
        e = e.with_traceback(e.__traceback__.tb_next)
        sys.last_exc = sys.last_value = e  # what Python's console keeps, for pdb.pm()
        sys.last_type, sys.last_traceback = type(e), e.__traceback__
        self.write(_exec.error_text(e))


def main() -> None:
    from bogolang import project

    # the files beside the engineer stay importable, as in a program: an isolated engine does not add them
    p = project.find_project(Path.cwd())
    sys.path.insert(0, str(p.root if p else Path.cwd()))
    try:
        import readline  # noqa: F401  line editing and history, where the engine has it
    except ImportError:
        pass
    try:
        Shell().interact(banner=f"Bogolang {bogolang.__version__} shell. Device access is read-only. "
                                "Type exit to leave.", exitmsg="")
    except SystemExit:
        pass
    finally:
        _exec._wrap_up()


if __name__ == "__main__":
    main()
