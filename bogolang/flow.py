"""The run-time side of the statements Bogolang adds (DESIGN.md 6.1 and 6.5).

The reader turns each new statement into a call to one of the __bogo_...__ names
below. Two of them, the parallel loop and retry, are only markers in the text that the
type checker sees: bogolang._exec rebuilds those two loops before the program runs.
"""
from __future__ import annotations

import io
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import TypeVar

from . import clock, device
from .reach import Moment
from .units import ClockTime, Duration

__all__ = ["Failure", "last_failures", "confirm", "dry_run", "BogoTimeout", "BogoWindowError","__bogo_parallel__", "__bogo_run_parallel__",
           "__bogo_wait__", "__bogo_retry__", "__bogo_window__", "__bogo_every__", "Alert", "__bogo_alert__"]

T = TypeVar("T")
_FIVE_SECONDS = Duration(5, "s")
_NO_PAUSE = Duration(0, "s")


class BogoTimeout(TimeoutError):
    """A `wait until` did not come true in time."""


class BogoWindowError(RuntimeError):
    """An `only between` block was reached outside its hours."""


# ------------------------------------------------------------------ parallel loop

class Failure:
    """One item of a parallel loop whose run ended with an error."""
    __slots__ = ("item", "error", "kind")

    def __init__(self, item: object, error: str, kind: str) -> None:
        self.item = item
        self.error = error
        self.kind = kind

    def __repr__(self) -> str:
        return f"Failure({self.item!r}, {self.kind}: {self.error})"


_local = threading.local()
_last: list[Failure] = []  # failures of the latest parallel loop
_unread: list[Failure] = []  # failures the program has not asked about


class _Out(io.TextIOBase):
    """Standard output that holds what a parallel run prints until the run is shown."""

    def __init__(self, real: io.TextIOBase) -> None:
        self.real = real

    def write(self, s: str) -> int:
        held: io.StringIO | None = getattr(_local, "held", None)
        return held.write(s) if held is not None else self.real.write(s)

    def flush(self) -> None:
        self.real.flush()


def __bogo_parallel__(items: Iterable[T], workers: int) -> Iterable[T]:
    """Marker: `for x in __bogo_parallel__(items, n):` is a parallel loop."""
    return items


def __bogo_run_parallel__(body: Callable[[T], None], items: Iterable[T], workers: int) -> None:
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError(f"parallel needs a whole number of 1 or more, not {workers!r}")
    if not isinstance(sys.stdout, _Out):
        sys.stdout = _Out(sys.stdout)  # type: ignore[arg-type]

    def one(item: T) -> tuple[str, Failure | None]:
        _local.held = io.StringIO()
        failure = None
        try:
            body(item)
        except Exception as e:
            failure = Failure(item, str(e), type(e).__name__)
        text: str = _local.held.getvalue()
        _local.held = None
        return text, failure

    global _last
    _last = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in [pool.submit(one, item) for item in list(items)]:
            text, failure = future.result()  # in the order of the list, whatever finishes first
            sys.stdout.write(text)
            if failure is not None:
                _last.append(failure)
    _unread.extend(_last)


def last_failures() -> list[Failure]:
    """The items of the latest parallel loop that ended with an error."""
    _unread.clear()
    return list(_last)


def finish() -> int:
    """Called when the program ends. Failures nobody asked about are shown, and fail the run."""
    if not _unread:
        return 0
    print(f"{len(_unread)} item(s) of a parallel loop failed:", file=sys.stderr)
    for f in _unread:
        print(f"  {f.item}: {f.kind}: {f.error}", file=sys.stderr)
    print("Call last_failures() after the loop to handle them in the program.", file=sys.stderr)
    return 1


# ------------------------------------------------------------------ wait, retry, window, every

def __bogo_wait__(test: Callable[[], bool], timeout: Duration, every: Duration = _FIVE_SECONDS) -> None:
    end = time.monotonic() + timeout.value
    while not test():
        left = end - time.monotonic()
        if left <= 0:
            raise BogoTimeout(f"the condition was still false after {timeout}")
        time.sleep(min(every.value, left))


class _Try:
    """One try of a retry block."""
    __slots__ = ("last", "pause")

    def __init__(self, last: bool, pause: float) -> None:
        self.last = last
        self.pause = pause

    def failed(self, error: Exception) -> None:
        if self.last:
            raise error
        time.sleep(self.pause)


def __bogo_retry__(tries: int, every: Duration = _NO_PAUSE) -> Iterator[_Try]:
    """Marker and helper: bogolang._exec wraps the loop body so that an error leads to the next try."""
    if isinstance(tries, bool) or not isinstance(tries, int) or tries < 1:
        raise ValueError(f"retry needs a whole number of 1 or more, not {tries!r}")
    for n in range(tries):
        yield _Try(n == tries - 1, every.value)


def __bogo_window__(start: ClockTime, end: ClockTime, zone: str) -> bool:
    """True inside the window. Outside it, an error: the block must not run."""
    now = clock.now_utc().astimezone(clock.zone(zone))
    t, s, e = now.hour * 60 + now.minute, start.hour * 60 + start.minute, end.hour * 60 + end.minute
    inside = s <= t < e if s < e else (t >= s or t < e) if s > e else False
    if not inside and os.environ.get("BOGO_DRY") == "1":
        print(f"DRY RUN: outside the window {start} to {end} {zone}. The block is skipped.")
        return False
    if not inside:
        raise BogoWindowError(f"this block may only run between {start} and {end} {zone}. "
                              f"It is now {now.hour:02d}:{now.minute:02d} {zone}.")
    return True


def __bogo_every__(period: Duration) -> Iterator[int]:
    """Count for ever, one step each period, measured from the start of the step before."""
    n = 0
    while True:
        started = time.monotonic()
        yield n
        n += 1
        time.sleep(max(0.0, period.value - (time.monotonic() - started)))


# ------------------------------------------------------------------ alert when (DESIGN.md 29.3)

class Alert:
    """What an alert block is told: whether it runs for the raise or for the clear."""
    __slots__ = ("raised", "since", "lasted")

    def __init__(self, raised: bool, since: Moment, lasted: Duration) -> None:
        self.raised = raised
        self.since = since    # when the condition became true
        self.lasted = lasted  # from then to now

    @property
    def cleared(self) -> bool:
        """True when the block runs because the condition is no longer true. The opposite of .raised."""
        return not self.raised

    def __repr__(self) -> str:
        return f"Alert({'raised' if self.raised else 'cleared'}, since {self.since}, lasted {self.lasted})"


# (module, line of the statement, kind and text of the `per` value) -> [true since, raised]
_ALERTS: dict[tuple[str, int, str, str], tuple[datetime, bool]] = {}
_ALERT_LOCK = threading.Lock()


def _forget_alerts() -> None:
    with _ALERT_LOCK:
        _ALERTS.clear()


def __bogo_alert__(module: str, line: int, condition: object, period: Duration, key: object = None) -> Alert | None:
    """One turn of one alert statement. An Alert when the condition has just been true for the
    whole period, and when it clears after that. None on every other turn. The memory lives in
    the running program: it is lost when the program stops."""
    if period.value < 0:
        raise ValueError(f"alert when: the time {period} is less than zero.")
    now = clock.now_utc()
    who = "" if key is None else str(key)
    slot = (module, line, "" if key is None else type(key).__name__, who)
    with _ALERT_LOCK:  # the turns of a parallel loop come here together
        since, raised = _ALERTS.get(slot, (now, False))
        if condition:
            if raised or (now - since).total_seconds() < period.value:
                _ALERTS[slot] = (since, raised)
                return None
            _ALERTS[slot] = (since, True)
        else:
            _ALERTS.pop(slot, None)
            if not raised:
                return None
    word = "raised" if condition else "cleared"
    device._RECORD.append(device.RecordEntry(who or "alert", f"alert {word} (line {line})", now, 0.0, True, ""))
    return Alert(bool(condition), Moment(since.astimezone(clock.zone("local"))),
                 Duration(round((now - since).total_seconds(), 1), "s"))


def dry_run() -> bool:
    """True when this run sends nothing: bogo run --dry, bogo test, a packed program started with --dry.
    A program asks it to say "would add" and not "added"."""
    return os.environ.get("BOGO_DRY") == "1"


def confirm(question: str) -> bool:
    """Ask yes or no at the keyboard. No keyboard means no. BOGO_YES=1 (bogo run --yes) means yes."""
    if os.environ.get("BOGO_YES") == "1":
        return True
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    # the question goes to standard error, so it never mixes with what the program prints
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        return input().strip().lower() in ("y", "yes", "o", "oui")
    except EOFError:  # the keyboard was closed: the same as no keyboard
        print(file=sys.stderr)
        return False
