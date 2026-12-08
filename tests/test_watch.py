"""The watch statement (DESIGN.md 29.2). No reading contacts anything: values are plain lambdas."""
from __future__ import annotations

import io
import re
from collections.abc import Callable, Iterator

import pytest
from rich.console import Console

from bogolang import watch
from bogolang.reach import PingResult
from bogolang.units import Duration, Percent, Power, Rate

S = Duration(1, "s")


class Clock:
    """A fake monotonic clock: _sleep moves it on, nothing really waits."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


@pytest.fixture
def clk(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clock]:
    c = Clock()
    monkeypatch.setattr(watch, "monotonic", c.monotonic)
    monkeypatch.setattr(watch, "_sleep", c.sleep)
    monkeypatch.setenv("BOGO_NOW", "2026-01-02T10:00:00+00:00")
    yield c


def seq(*values: object) -> Callable[[], object]:
    """value() giving each value in turn; an exception instance is raised."""
    it = iter(values)

    def value() -> object:
        v = next(it)
        if isinstance(v, BaseException):
            raise v
        return v
    return value


def ping(loss: float, avg_ms: float | None) -> PingResult:
    d = None if avg_ms is None else Duration(avg_ms, "ms")
    return PingResult(5, 0 if d is None else 5, Percent(loss, "pct"), d, d, d)


def run_plain(capsys: pytest.CaptureFixture[str], value: Callable[[], object],
              lasting: Duration | None, every: Duration = S) -> list[str]:
    watch._run(value, every, lasting, "x", None)
    return capsys.readouterr().out.splitlines()


def test_numbers_one_line_per_reading_then_summary(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq(1, 2, 3, 4, 5.5), Duration(5, "s"))
    assert len(out) == 6
    assert re.fullmatch(r"\d\d:\d\d:\d\d x 1", out[0])
    assert out[4].endswith(" x 5.5")
    assert out[5] == "x: 5 readings; lowest 1, average 3.1, highest 5.5"
    assert "\x1b" not in "".join(out)


def test_lasting_ends_on_time_and_one_reading_always(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[int] = []
    run_plain(capsys, lambda: calls.append(1) or 1, Duration(5, "s"), Duration(2, "s"))
    assert len(calls) == 3  # turns at 0, 2, 4; then wait to 5 and stop
    assert clk.t == 1005.0
    calls.clear()
    out = run_plain(capsys, lambda: calls.append(1) or 7, Duration(0, "s"))
    assert len(calls) == 1 and out[-1] == "x: 1 reading; lowest 7, average 7, highest 7"


def test_wait_counts_from_start_of_turn(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    def slow() -> int:
        clk.t += 0.25
        return 1
    run_plain(capsys, slow, Duration(3, "s"))
    assert clk.sleeps[0] == pytest.approx(0.75)


def test_quantities_keep_their_unit(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq(Rate(10, "Mbps"), Rate(20, "Mbps"), Rate(1.5, "Gbps")), Duration(3, "s"))
    assert out[0].endswith(" x 10Mbps")
    assert out[-1] == "x: 3 readings; lowest 10Mbps, average 510Mbps, highest 1.5Gbps"
    out = run_plain(capsys, seq(Power(-20, "dBm"), Power(-18, "dBm")), Duration(2, "s"))
    assert out[-1].endswith("lowest -20dBm, average -19dBm, highest -18dBm")


def test_change_of_kind_starts_statistics_again(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq(1, 2, Rate(5, "Mbps"), Rate(7, "Mbps")), Duration(4, "s"))
    assert out[-1] == "x: 4 readings; lowest 5Mbps, average 6Mbps, highest 7Mbps"


def test_ping(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq(ping(0, 10), ping(100, None), ping(20, 30)), Duration(3, "s"))
    assert out[0].endswith(" x loss 0%, latency 10ms")
    assert out[1].endswith(" x loss 100%, latency no reply")
    assert out[-1] == ("x: 3 readings; loss lowest 0%, average 40%, highest 100%; "
                       "latency lowest 10ms, average 20ms, highest 30ms")


def test_bool_and_text_show_last_change(clk: Clock, capsys: pytest.CaptureFixture[str],
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    times = iter(["2026-01-02T10:00:00+00:00", "2026-01-02T10:00:01+00:00",
                  "2026-01-02T10:00:02+00:00"])
    w = watch._Watch("up")
    for v in (True, True, False):
        monkeypatch.setenv("BOGO_NOW", next(times))
        w.turn(lambda: v)
    line = w.lines["up"]
    assert line.now == "no" and line.since.endswith(":02")
    assert w.summary() == ["up: 3 readings; last no"]
    w2 = watch._Watch("state")
    for v2 in ("up", "up"):
        w2.turn(lambda: v2)
    assert w2.lines["state"].detail().startswith("up, since ")


def test_error_is_shown_and_left_out(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq(1, OSError("no route\nto host"), 3), Duration(3, "s"))
    assert out[1].endswith(" x error: no route to host")
    assert out[-2] == "x: 2 readings; lowest 1, average 2, highest 3"
    assert out[-1] == "x: 1 turn with an error"


def test_only_errors(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq(ValueError(), ValueError()), Duration(2, "s"))
    assert out[0].endswith("x error: ValueError")
    assert out[-2:] == ["x: 0 readings", "x: 2 turns with an error"]


def test_ctrl_c_prints_summary_then_ends(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(KeyboardInterrupt):
        watch._run(seq(1, 2, KeyboardInterrupt()), S, None, "x", None)
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "x: 2 readings; lowest 1, average 1.5, highest 2"


def test_no_end_without_for(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    n = 0

    def value() -> int:
        nonlocal n
        n += 1
        if n > 50:
            raise KeyboardInterrupt
        return n
    with pytest.raises(KeyboardInterrupt):
        run_plain(capsys, value, None)
    assert n == 51


def test_dict_lines_appear_and_go(clk: Clock, capsys: pytest.CaptureFixture[str]) -> None:
    out = run_plain(capsys, seq({"a": 1}, {"a": 2, "b": True}, {"b": False}), Duration(3, "s"))
    body = [line[9:] for line in out]
    assert body[:5] == ["a 1", "a 2", "b yes", "a gone", "b no"]
    assert out[5:] == ["a: 2 readings; lowest 1, average 1.5, highest 2", "b: 2 readings; last no"]


def test_bad_periods(clk: Clock) -> None:
    with pytest.raises(ValueError, match="more than zero"):
        watch._run(lambda: 1, Duration(0, "s"), None, "x", None)
    with pytest.raises(ValueError, match="not be negative"):
        watch._run(lambda: 1, S, Duration(-1, "s"), "x", None)


def test_sparkline(monkeypatch: pytest.MonkeyPatch) -> None:
    class Out(io.StringIO):
        def __init__(self, enc: str) -> None:
            super().__init__()
            self._enc = enc

        @property
        def encoding(self) -> str:
            return self._enc

    from collections import deque
    hist: deque[float | None] = deque([0.0, 4.0, None, 8.0])
    monkeypatch.setattr("sys.stdout", Out("utf-8"))
    assert watch._spark(hist) == " ▄x█"
    assert watch._spark(deque([3.0, 3.0])) == "▄▄"
    monkeypatch.setattr("sys.stdout", Out("ascii"))
    assert watch._spark(hist) == " =x@"


def test_history_keeps_last_40() -> None:
    s = watch._Series()
    for i in range(50):
        s.add(float(i))
    assert len(s.hist) == 40 and s.hist[0] == 10.0 and s.count == 50


def test_terminal_redraws_with_rich(clk: Clock) -> None:
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, width=200, color_system=None)
    watch._run(seq({"192.0.2.1": ping(0, 10)}, {"192.0.2.1": ping(0, 20), "192.0.2.2": Rate(5, "Mbps")}),
               S, Duration(2, "s"), "rtt", con)
    text = buf.getvalue()
    assert "\x1b[" in text  # drawn in place: cursor moves
    assert "192.0.2.1  loss 0%, latency 20ms  (loss lowest 0%" in text
    assert "192.0.2.2  5Mbps  (lowest 5Mbps, average 5Mbps, highest 5Mbps)" in text
    assert text.rstrip().endswith("192.0.2.2: 1 reading; lowest 5Mbps, average 5Mbps, highest 5Mbps")


def test_terminal_shows_error_and_gone(clk: Clock) -> None:
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, width=200, color_system=None)
    with pytest.raises(KeyboardInterrupt):
        watch._run(seq({"a": "up"}, {}, RuntimeError("timed out"), KeyboardInterrupt()), S, None, "s", con)
    text = buf.getvalue()
    assert "a  up, since " in text and "(gone)" in text
    assert "s  error: timed out" in text
    assert "a: 1 reading; last up" in text


def test_entry_point_prints_plain_when_not_a_terminal(clk: Clock, capsys: pytest.CaptureFixture[str],
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watch, "_terminal", lambda: False)
    watch.__bogo_watch__(lambda: 4, S, Duration(1, "s"), "n")
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert out.splitlines()[-1] == "n: 1 reading; lowest 4, average 4, highest 4"
