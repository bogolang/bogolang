"""The `watch` statement (DESIGN.md 29.2).

`watch EXPR every 1s for 5min` is rewritten into
__bogo_watch__(lambda: (EXPR), Duration(1, "s"), Duration(5, "min"), "EXPR").
Each turn reads the value, draws it, then waits until `every` after the
start of the turn. On a terminal the drawing is redrawn in place with rich;
elsewhere one plain line is printed per reading. At the end one summary line
per watched name stays.
"""
from __future__ import annotations

import math
import sys
import time
from collections import deque
from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING

from bogolang import clock
from bogolang.reach import PingResult
from bogolang.units import Duration, _num, _Quantity

if TYPE_CHECKING:
    from rich.console import Console

__all__ = ["__bogo_watch__"]

BLOCKS = " ▁▂▃▄▅▆▇█"
ASCII = " ._-=+*#@"
HISTORY = 40


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _terminal() -> bool:
    return sys.stdout is not None and sys.stdout.isatty()


def _ladder() -> str:
    try:
        BLOCKS.encode(getattr(sys.stdout, "encoding", None) or "ascii")
        return BLOCKS
    except (UnicodeEncodeError, LookupError):
        return ASCII


def _spark(hist: deque[float | None]) -> str:
    """The history line. A turn without a value (a ping with no reply) is an x."""
    ladder = _ladder()
    known = [x for x in hist if x is not None]
    lo, hi = (min(known), max(known)) if known else (0.0, 0.0)
    out = ""
    for x in hist:
        if x is None:
            out += "x"
        elif hi == lo:
            out += ladder[4]
        else:
            out += ladder[round((x - lo) / (hi - lo) * 8)]
    return out


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _show(kind: type, v: float) -> str:
    if issubclass(kind, _Quantity):
        return str(kind(v, kind._BASE))
    return _num(v)


def _pct(v: float) -> str:
    return _num(v) + "%"


def _ms(v: float) -> str:
    return str(Duration(v, "s"))


def _kind(r: object) -> type:
    """Readings of one kind share their statistics. int and float are one kind."""
    if isinstance(r, bool):
        return bool
    if isinstance(r, (PingResult, _Quantity)):
        return type(r)
    if isinstance(r, (int, float)):
        return float
    return str


class _Series:
    """Lowest, average, highest and the last readings of one number."""

    def __init__(self) -> None:
        self.count = 0
        self.total = 0.0
        self.low = math.inf
        self.high = -math.inf
        self.hist: deque[float | None] = deque(maxlen=HISTORY)

    def add(self, x: float | None) -> None:
        self.hist.append(x)
        if x is not None:
            self.count += 1
            self.total += x
            self.low = min(self.low, x)
            self.high = max(self.high, x)

    def stats(self, show: Callable[[float], str]) -> str:
        if not self.count:
            return "no value"
        return (f"lowest {show(self.low)}, average {show(self.total / self.count)}, "
                f"highest {show(self.high)}")


class _Line:
    """One watched name: the value, or one key of a dict."""

    def __init__(self) -> None:
        self.readings = 0
        self.gone = False
        self.now = ""
        self._reset(None, "")

    def _reset(self, kind: type | None, at: str) -> None:
        self.kind = kind
        self.a = _Series()  # the number, or the loss of a ping
        self.b = _Series()  # the latency of a ping
        self.last: str | None = None
        self.since = at

    def add(self, r: object, at: str) -> None:
        self.readings += 1
        self.gone = False
        kind = _kind(r)
        if kind is not self.kind:
            self._reset(kind, at)
        if isinstance(r, PingResult):
            self.a.add(r.loss.value)
            self.b.add(None if r.avg is None else r.avg.value)
            latency = "no reply" if r.avg is None else str(r.avg)
            self.now = f"loss {_pct(r.loss.value)}, latency {latency}"
        elif kind is bool or kind is str:
            text = ("yes" if r else "no") if kind is bool else str(r)
            if text != self.last:
                self.last = text
                self.since = at
            self.now = text
        elif isinstance(r, _Quantity):
            self.a.add(r.value)
            self.now = str(r)
        elif isinstance(r, (int, float)):
            self.a.add(float(r))
            self.now = _num(float(r))

    def detail(self) -> str:
        """What the terminal shows for this name."""
        kind = self.kind
        assert kind is not None
        if kind is PingResult:
            text = (f"{self.now}  (loss {self.a.stats(_pct)}; latency {self.b.stats(_ms)})"
                    f"  {_spark(self.b.hist)}")
        elif kind is bool or kind is str:
            text = f"{self.now}, since {self.since}"
        else:
            text = f"{self.now}  ({self.a.stats(lambda v: _show(kind, v))})  {_spark(self.a.hist)}"
        return text + "  (gone)" if self.gone else text

    def summary(self, name: str) -> str:
        kind = self.kind
        head = f"{name}: {_count(self.readings, 'reading')}"
        if kind is PingResult:
            return f"{head}; loss {self.a.stats(_pct)}; latency {self.b.stats(_ms)}"
        if kind is bool or kind is str:
            return f"{head}; last {self.now}"
        assert kind is not None
        return f"{head}; {self.a.stats(lambda v: _show(kind, v))}"


class _Watch:
    def __init__(self, label: str) -> None:
        self.label = label
        self.lines: dict[str, _Line] = {}
        self.error = ""
        self.errors = 0

    def turn(self, value: Callable[[], object]) -> list[str]:
        """Take one reading. Returns the plain lines of this turn."""
        at = clock.now_utc().astimezone().strftime("%H:%M:%S")
        try:
            r = value()
        except Exception as e:  # KeyboardInterrupt is not an Exception: it goes through
            self.errors += 1
            self.error = "error: " + (" ".join(str(e).split()) or type(e).__name__)
            return [f"{at} {self.label} {self.error}"]
        self.error = ""
        readings = ({str(k): v for k, v in r.items()} if isinstance(r, dict)
                    else {self.label: r})
        out = []
        for name, line in self.lines.items():
            if name not in readings and not line.gone:
                line.gone = True
                out.append(f"{at} {name} gone")
        for name, v in readings.items():
            line = self.lines.setdefault(name, _Line())
            line.add(v, at)
            out.append(f"{at} {name} {line.now}")
        return out

    def draw(self) -> str:
        rows = [f"{self.label}  {self.error}"] if self.error else []
        rows += [f"{name}  {line.detail()}" for name, line in self.lines.items()]
        return "\n".join(rows)

    def summary(self) -> list[str]:
        rows = [line.summary(name) for name, line in self.lines.items()]
        if not rows:
            rows = [f"{self.label}: 0 readings"]
        if self.errors:
            rows.append(f"{self.label}: {_count(self.errors, 'turn')} with an error")
        return rows


def _run(value: Callable[[], object], every: Duration, lasting: Duration | None, label: str,
         console: Console | None) -> None:
    """The watch itself. console None prints plain lines; a Console redraws in place."""
    if every.value <= 0:
        raise ValueError(f"watch: the time after 'every' must be more than zero, got {every}")
    if lasting is not None and lasting.value < 0:
        raise ValueError(f"watch: the time after 'for' must not be negative, got {lasting}")
    w = _Watch(label)
    live = None
    if console is not None:
        from rich.live import Live
        from rich.text import Text

        live = Live(Text(""), console=console, auto_refresh=False)
        live.start()
    start = monotonic()
    try:
        while True:
            began = monotonic()
            lines = w.turn(value)
            if live is not None:
                live.update(Text(w.draw()), refresh=True)
            else:
                for line in lines:
                    print(line, flush=True)
            wait = every.value - (monotonic() - began)
            if lasting is not None:
                left = start + lasting.value - monotonic()
                if left <= wait:  # no turn starts once the time is up
                    _sleep(max(0.0, left))
                    break
            _sleep(max(0.0, wait))
    finally:  # also on Ctrl+C: the summary first, then the KeyboardInterrupt goes on
        if live is not None and console is not None:
            live.stop()
            for row in w.summary():
                console.print(Text(row))
        else:
            for row in w.summary():
                print(row, flush=True)


def __bogo_watch__(value: Callable[[], object], every: Duration, lasting: Duration | None,
                   label: str) -> None:
    console = None
    if _terminal():
        from rich.console import Console

        console = Console()
    _run(value, every, lasting, label, console)
