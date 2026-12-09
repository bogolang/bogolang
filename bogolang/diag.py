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


# The one line of a stop by Ctrl+C (DESIGN.md 89.38), for the run and for every command (90.18).
STOPPED = "bogo: stopped by Ctrl+C."


def one_stop_per_key() -> None:
    """DESIGN.md 90.18, 1: SIGINT raises KeyboardInterrupt as Python's handling does, but a signal
    less than 0.5 s after the one before is the same key press and is dropped. Set only in the main
    thread, and only over Python's own handling: an ignored signal, or a program's own, is kept."""
    import signal
    import threading
    import time

    if threading.current_thread() is not threading.main_thread():
        return
    if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
        return
    last = [-1.0]

    def stop(signum: int, frame: object) -> None:
        now = time.monotonic()
        if last[0] >= 0 and now - last[0] < 0.5:
            return  # counted from the last stop that was raised: a key held down still stops, each half second
        last[0] = now
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, stop)


def stop_under_way() -> None:
    """A command that is ending on a stop takes no other signal: a late one, of the same key press or
    of a new one, would kill it while it writes its record, its line or its exit code (DESIGN.md 90.19)."""
    import signal
    import threading

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, signal.SIG_IGN)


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


def remade(cls: type[BaseException], args: tuple[object, ...]) -> BaseException:
    """An error made again by pickle or copy without its __init__; pickle and copy then give it its
    state through __setstate__ (DESIGN.md 90.49)."""
    e = cls.__new__(cls, *args)
    if isinstance(e, OSError):
        OSError.__init__(e, *args)  # errno, strerror and args, as OSError's own __init__ sets them
    return e


def state(e: BaseException) -> dict[str, object]:
    """The attributes of an error, those kept in __slots__ included (DESIGN.md 90.49)."""
    s = dict(vars(e))
    for c in type(e).__mro__:
        for n in c.__dict__.get("__slots__", ()):
            if n not in ("__dict__", "__weakref__") and hasattr(e, n):
                s[n] = getattr(e, n)
    return s


class BogoError(Exception):
    """Raised when a program cannot be read or checked. Carries the messages."""

    def __init__(self, diags: list[Diag]) -> None:
        super().__init__("; ".join(d.message for d in diags))
        self.diags = diags

    def __reduce__(self) -> tuple[object, ...]:
        return (remade, (type(self), self.args), state(self))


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
