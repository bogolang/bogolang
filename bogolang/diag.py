"""Error and warning messages, in the one format of DESIGN.md section 11."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Diag:
    path: Path
    line: int  # 1-based
    col: int  # 1-based, first character of the problem
    end_col: int  # 1-based, last character of the problem, on end_line
    level: str  # "error" or "warning"
    message: str
    hint: str = ""
    end_line: int = 0  # the line the problem ends on; 0 is the line itself (DESIGN.md 76.23 C.1)

    def __post_init__(self) -> None:
        if self.end_line < self.line:
            object.__setattr__(self, "end_line", self.line)


# Text checked in place of a file on the disk: the editor gives the text being typed
# (bogo check --stdin NAME, DESIGN.md 60.4). Keys are resolved paths.
GIVEN: dict[Path, str] = {}


def text_of(path: Path) -> str:
    """The text of a .bogo file: the one given for it, or the file on the disk."""
    given = GIVEN.get(path.resolve())
    return given if given is not None else path.read_text(encoding="utf-8-sig")


def as_json(d: Diag) -> dict[str, object]:
    """One mistake as `bogo check --json` prints it (DESIGN.md 65.1); the language server sends the same."""
    return {"file": str(d.path.resolve()), "line": d.line, "col": d.col, "end_col": d.end_col,
            "level": d.level, "message": d.message, "hint": d.hint, "end_line": d.end_line}


class BogoError(Exception):
    """Raised when a program cannot be read or checked. Carries the messages."""

    def __init__(self, diags: list[Diag]) -> None:
        super().__init__("; ".join(d.message for d in diags))
        self.diags = diags


def render(d: Diag) -> str:
    """file:line:col: level: message, then the source line, carets and the hint. A problem that
    goes on to another line has its carets to the end of its first line."""
    out = [f"{d.path}:{d.line}:{d.col}: {d.level}: {d.message}"]
    try:
        text = text_of(d.path).splitlines()[d.line - 1]
    except (OSError, IndexError, UnicodeDecodeError):
        text = ""
    if text.strip():
        lead = len(text) - len(text.lstrip())
        start = max(d.col - 1, lead)
        width = max(1, (min(d.end_col, len(text)) if d.end_line == d.line else len(text)) - start)
        out.append("    " + text[lead:])
        out.append("    " + " " * (start - lead) + "^" * width)
    if d.hint:
        out.extend("    " + h for h in d.hint.splitlines())
    return "\n".join(out)
