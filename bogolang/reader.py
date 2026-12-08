"""Stage 1: the text of a .bogo file into Python text (DESIGN.md 76.18).

A thin front on the parser: parse reads the file into its tree, write gives the Python text, line
for line with the file. It keeps the names the check, the run and the tests call, and it raises
the mistakes the reader of 0.1.0 raised. The mistakes of the top of a file, of the body of a class
and of the place of on are left to the check, which finds them itself. Every place is exact: a
mistake of the parser stands on its own tokens, and a place in the Python text is carried back
through the writer's map (DESIGN.md 76.23 C).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .diag import BogoError, Diag, text_of
from .lexer import Mistake
from .parser import EDITIONS, parse
from .writer import Place, Written, write

__all__ = ["EDITIONS", "NEWEST", "Source", "read", "read_source", "source_of"]

NEWEST: str = EDITIONS[-1]
_FRONT = ("literal", "edition", "header", "change", "rule", "comprehension", "parallel")  # the mistakes the front raises


@dataclass
class Source:
    text: str  # Python text, line for line with the .bogo file
    edition: str
    warnings: list[Diag] = field(default_factory=list)
    # the first stop of the tokenizer, in Bogolang's words: the check says it in place of Python's
    # words for the same fault (DESIGN.md 76.23 D.1)
    stop: Diag | None = None
    _written: Written | None = field(default=None, repr=False)

    @property
    def lines(self) -> list[str]:
        """The lines of the .bogo text this was read from, the line end of Windows made plain; none
        without the writer's map."""
        return self._written.lines if self._written is not None else []

    def place(self, line: int, col: int, end_line: int = 0, end_col: int = -1) -> Place:
        """The place in the .bogo text of a place in the Python text: the writer's map. Columns
        count characters from 0. With an end (not part of the place), the place runs from the start
        of what holds the first character to the end of what holds the last one. The place is never
        empty and never runs past the end of its lines."""
        if self._written is None:
            return Place(line, col, line, col + 1)
        w = self._written
        p = w.place(line, col)
        if end_col >= 0:
            q = w.place(end_line or line, max(end_col - 1, col if (end_line or line) == line else 0))
            if (q.end_line, q.end_col) > (p.end_line, p.end_col):
                p = Place(p.line, p.col, q.end_line, q.end_col)
        return _inside(p, w.lines)


def _inside(p: Place, lines: list[str]) -> Place:
    """The place made to lie in its lines, one character at least where the line has one."""
    def fit(n: int, c: int) -> int:
        return min(c, len(lines[n - 1])) if 1 <= n <= len(lines) else c

    col, end_col = fit(p.line, p.col), fit(p.end_line, p.end_col)
    if (p.end_line, end_col) <= (p.line, col):  # empty: the sign at it, or the last of the line
        size = len(lines[p.line - 1]) if 1 <= p.line <= len(lines) else 0
        col = min(col, max(size - 1, 0))
        return Place(p.line, col, p.line, col + 1)
    return Place(p.line, col, p.end_line, end_col)


def read_source(path: Path, project_edition: str | None = None) -> Source:
    """Read a .bogo file. Raise BogoError when it cannot be read."""
    return source_of(path, text_of(path), project_edition)


def source_of(path: Path, raw: str, project_edition: str | None = None) -> Source:
    """The same from the text of the file. path is only named in the messages."""
    f = parse(raw.replace("\r\n", "\n"), str(path))
    w = write(f)
    mine = [m for m in f.errors if m.origin in _FRONT]
    wrong = [m for m in mine if m.origin == "edition" and m.level == "error"]
    if wrong:  # an unknown edition: nothing else is read, as in 0.1.0
        raise BogoError([_diag(path, wrong[0], w)])
    errors = [_diag(path, m, w) for m in mine if m.level == "error"]
    if errors:
        raise BogoError(sorted(errors, key=lambda d: (d.line, d.col)))
    warnings = [_diag(path, m, w) for m in mine if m.level != "error"
                and not (m.origin == "edition" and project_edition is not None)]
    stop = next((_diag(path, m, w) for m in f.errors if m.origin == "syntax"), None)
    return Source(w.text, f.version or project_edition or NEWEST, warnings, stop, w)


def read(path: Path, project_edition: str | None = None) -> tuple[str, str, list[Diag]]:
    """Return (python_text, edition, warnings). Raise BogoError if the file cannot be read."""
    s = read_source(path, project_edition)
    return s.text, s.edition, s.warnings


def _diag(path: Path, m: Mistake, w: Written) -> Diag:
    """A mistake as a message, at its own place (DESIGN.md 76.23 C.4)."""
    end_line = m.end_line or m.line
    p = _inside(Place(m.line, m.col, end_line, m.end_col), w.lines)
    return Diag(path, p.line, p.col + 1, p.end_col, m.level, m.message, m.hint, p.end_line)
