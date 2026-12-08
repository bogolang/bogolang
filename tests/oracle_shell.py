# The frozen shell.py: the front as it was just before the parser, that is 0.1.0 with the
# corrections of DESIGN.md 74. Kept as the judge of the new parser (DESIGN.md 76.18, 76.20).
# Only its import lines and these comment lines were changed. It is not installed.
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

from bogolang import _exec
import oracle_reader as reader, oracle_statements as statements

_HERE = Path("<shell>")
NO_CHANGE = ("A change is not made from the shell. Write it in a file and run it with bogo run: "
             "there the checker demands its rollback, and the backup is kept.")


def translate(source: str, names: set[str]) -> str | None:
    """Shell text into Python text. None when more lines are needed.
    ValueError, with a sentence to show, for what the shell refuses or cannot read."""
    if any(statements._change_header(line) for line in source.split("\n")):
        raise ValueError(NO_CHANGE)
    text, _, errors = statements.rewrite_rules(_HERE, source)
    if errors and not source.endswith("\n"):
        return None  # a rule block is still being typed
    text, _, more, inside = reader._rewrite(_HERE, text)
    text, _, last = statements.rewrite(_HERE, text, inside)
    errors = errors + more + last
    if errors:
        d = errors[0]
        raise ValueError(d.message + (f"\n{d.hint}" if d.hint else ""))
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
            from bogolang.output import table

            try:
                table(rows)
                return
            except Exception:
                pass  # rows that table() cannot draw are shown as Python shows them
        print(value if type(value).__module__.startswith("bogolang.") else repr(value))

    def runsource(self, source: str, filename: str = "<shell>", symbol: str = "single") -> bool:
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
