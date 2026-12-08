"""Independent tests of DESIGN.md 87.4: `==`, `!=`, `in` and `not in` between two kinds of value
that are never equal.

Written from 87.4, 87.10 (decision 4: a unit against a plain number or a text warns; decision 5:
a class made from a unit is the same kind as the unit) and the pages on units and addresses,
before the code of the rule was read. Where 87.4 says nothing the case is taken as silent: a
false alarm is worse than a miss.

A line tagged `# W` must get exactly one warning, `# W2` exactly two, and every other line none.
One big program holds most cases, since each check costs seconds."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import code, in_main, make_build, show

from bogolang import checker, typemap

REPO = Path(__file__).resolve().parent.parent
HINT = "Compare two values of the same kind.\nIn the next edition this is an error."

OLD = code("""\
    class Conn:
        speed = 5

    def connect():
        return Conn()
    """)

TOP = '''\
import old


class Uplink(Rate):
    """A rate made from the unit."""


class Downlink(Rate):
    """Another rate made from the unit."""


class Src:
    @staticmethod
    def maybe() -> Duration | None:
        return None

    @staticmethod
    def either() -> Rate | Duration:
        return 1s

    @staticmethod
    def thing() -> object:
        return 1s

    @staticmethod
    def same[T](a: T, b: Rate) -> bool:
        return a == b  # S a letter of a generic class
'''

BODY = '''\
conn: Untyped = old.connect()
r: Rate = 20Mbps
r2: Rate = 1Gbps
t: Duration = 5min
mt: Duration | None = Src.maybe()
rt: Rate | Duration = Src.either()
ip: IP = 192.0.2.1
n: Net = 192.0.2.0/24
ia: IfAddr = 192.0.2.1/24
m: MAC = 00:1a:2b:3c:4d:5e
p: Intf = intf"Gi1/0/1"
v: VlanSet = vlan"100-110"
c: ClockTime = time"02:00"
rates: list[Rate] = [r, r2]
ips: set[IP] = {ip}
by_rate: dict[Rate, str] = {r: "a"}
names: list[str] = ["a"]
k: int = 300
x: float = 1.5
s: str = "192.0.2.1"
up: Uplink = Uplink(1, "Gbps")
down: Downlink = Downlink(1, "Gbps")
ups: list[Uplink] = [up]
o: object = Src.thing()
pair: tuple[Rate, Duration] = (r, t)
print(t == r)  # W
print(r != t)  # W
print(t in rates)  # W
print(t not in rates)  # W
print(mt == r)  # W
print(-18.5dBm == 2.5dB)  # W
print(ip == n)  # W
print(ia == ip)  # W
print(m == p)  # W
print(up == t)  # W
print(t == 300)  # W
print(300 == t)  # W
print(k != t)  # W
print(x == r)  # W
print(5pct == 0.05)  # W
print(ip == s)  # W
print(ip == "192.0.2.1")  # W
print(names[0] == ip)  # W
print(ip in names)  # W
print("a" in by_rate)  # W
print(t in {r: 1})  # W
print(t in [1, 2])  # W
print(t in range(5))  # W
print([q for q in rates where q == t])  # W
assert t != r  # W
print(r == r2 == t)  # W
print(t == r, ip == n)  # W2
print(t == 5min, r != r2, r in rates, r not in rates)
print(mt == None, mt is None, mt == t, t != mt)
print(rt == r, r == rt, rt in rates)
print(k == x, x == 1, s == "a", s in "abc", s in names, 1 in [1.5])
print(up == r, r == up, up in rates, r in ups, up != down)
print(ip in n, n in n, 105 in v, ip in ips, ip == ip, c == time"03:00")
print(conn == t, conn.speed == r, r == conn.speed, conn in rates)
print(o == r, r == o, o in rates)
print(r in pair, t in pair)
print(Src.same(t, r))
print(by_rate.get(r) == "a", r in by_rate)
print(rates == [r], [t] == rates)
'''


def _say(b: checker.Build) -> list[checker.Diag]:
    return [d for d in b.diags if d.message.startswith("this is always")]


@pytest.fixture(scope="module")
def big(tmp_path_factory: pytest.TempPathFactory) -> tuple[checker.Build, list[str]]:
    text = in_main(BODY, top=TOP)
    b = make_build(tmp_path_factory.mktemp("big"), {"old.py": OLD, "main.bogo": text})
    return b, text.splitlines()


def _line(lines: list[str], snippet: str) -> int:
    (n,) = [i for i, s in enumerate(lines, 1) if snippet in s]
    return n


def test_the_program_passes_the_check(big: tuple[checker.Build, list[str]]) -> None:
    b, _ = big
    assert b.ok, show(b)  # a warning never stops the program (87.4)
    assert b.types is not None


def test_each_tagged_line_gets_its_warnings_and_no_other_line_any(big: tuple[checker.Build, list[str]]) -> None:
    b, lines = big
    want: dict[int, int] = {}
    for i, s in enumerate(lines, 1):
        if s.endswith("# W"):
            want[i] = 1
        elif s.endswith("# W2"):
            want[i] = 2
    got: dict[int, int] = {}
    for d in _say(b):
        got[d.line] = got.get(d.line, 0) + 1
    wrong = {lines[i - 1].strip(): (want.get(i, 0), got.get(i, 0)) for i in set(want) | set(got)
             if want.get(i, 0) != got.get(i, 0)}
    assert wrong == {}, show(b)  # line: (wanted, got)


def test_every_finding_is_a_warning_with_the_hint(big: tuple[checker.Build, list[str]]) -> None:
    b, _ = big
    found = _say(b)
    assert found
    assert {d.level for d in found} == {"warning"}
    assert {d.hint for d in found} == {HINT}


WORDS = {
    "print(t == r)  # W": "this is always False: a Duration is never equal to a Rate",
    "print(r != t)  # W": "this is always True: a Rate is never equal to a Duration",
    "print(t in rates)  # W": "this is always False: a Duration is never in a list of Rate",
    "print(t == 300)  # W": "this is always False: a Duration is never equal to a number",
    "print(ip == s)  # W": "this is always False: an IP is never equal to a text",
}


def test_the_words_of_87_4(big: tuple[checker.Build, list[str]]) -> None:
    b, lines = big
    for snippet, words in WORDS.items():
        n = _line(lines, snippet)
        assert [d.message for d in _say(b) if d.line == n] == [words], show(b)


def test_the_message_names_the_class_made_from_the_unit(big: tuple[checker.Build, list[str]]) -> None:
    b, lines = big
    n = _line(lines, "print(up == t)  # W")
    (d,) = [d for d in _say(b) if d.line == n]
    assert "Uplink" in d.message and "Duration" in d.message and "units" not in d.message


def test_two_comparisons_on_one_line_are_placed_at_their_own_columns(big: tuple[checker.Build, list[str]]) -> None:
    b, lines = big
    n = _line(lines, "# W2")
    cols = sorted(d.col for d in _say(b) if d.line == n)
    text = lines[n - 1]
    assert len(cols) == 2 and cols[0] <= text.index("t == r") + 1 <= cols[1] <= text.index("ip == n") + 1, show(b)


def test_a_line_with_an_error_gets_no_warning(tmp_path: Path) -> None:
    text = in_main("r: Rate = 20Mbps\nt: Duration = 5min\nprint(t == r, nowhere)\nprint(r == t)\n")
    b = make_build(tmp_path, {"main.bogo": text})
    lines = text.splitlines()
    assert not b.ok
    assert [d.line for d in _say(b)] == [_line(lines, "print(r == t)")], show(b)


def test_without_the_map_the_check_is_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*args: object) -> None:
        raise RuntimeError("no build function")

    monkeypatch.setattr(typemap, "run", fails)
    b = make_build(tmp_path, {"main.bogo": in_main("r: Rate = 20Mbps\nt: Duration = 5min\nprint(t == r)\n")})
    assert b.types is None
    assert _say(b) == [] and b.ok, show(b)


def test_bogo_check_exits_0_and_json_says_warning(tmp_path: Path) -> None:
    (tmp_path / "page.bogo").write_text(in_main("r: Rate = 20Mbps\nt: Duration = 5min\nprint(t == r)\n",
                                                name="Page"), encoding="utf-8", newline="\n")
    env = {**os.environ, "PYTHONPATH": str(REPO), "NO_COLOR": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "bogolang", "check", "--json", "page.bogo"], cwd=tmp_path,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=180)
    except subprocess.TimeoutExpired:
        if sys.platform == "win32":  # a timeout kills only the launcher on Windows
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        proc.kill()
        raise
    found = [json.loads(line) for line in out.decode("ascii").splitlines()]
    assert proc.returncode == 0, out + err
    assert [(f["level"], f["message"]) for f in found] == [
        ("warning", "this is always False: a Duration is never equal to a Rate")], out
