"""Independent tests of part 6 of the parser: the places and the words (DESIGN.md 76.23).

Written from the contract (76.23) and from the reference (sections 2, 4, 5, 8 and 10), before
the code was read.

The one idea of this file: THE TEXT UNDER THE PLACE. For each mistake or warning, the place the
check gives is cut out of the source, and the test says what that text is.

What the JSON of `bogo check --json` means, found on 2026-11-23 with a tiny program before this
file was written: `col` counts from 1, and `end_col` is the column (from 1) of the LAST character
of the place, so the text under one line is `line[col - 1:end_col]`. Seen on
`        z: int = 192.0.2.300`: col 18, end_col 28, and the literal is 11 characters long.
The field `end_line` is new in part 6 (C.1); where it is missing the place is taken as one line.

Programs that contact nothing: plain values only, `bogo run` always with `--replay` and `--dry`
before the file. The exact words of the new messages are the builder's: they are not asserted.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import textwrap
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import PROJECT, in_main

from bogolang import units as U
from bogolang.parser import parse
from bogolang.writer import write


# --- helpers ------------------------------------------------------------------------------------


def lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").split("\n")


def prog(main: str, cls: str = "", top: str = "") -> str:
    """A program: edition line, `top`, class Main with `cls` in its body and `main` in main."""
    top = textwrap.dedent(top)
    body = textwrap.indent(textwrap.dedent(cls), "    ") if cls else ""
    return ("edition 2027\n" + top + "class Main:\n" + body
            + "    @staticmethod\n    def main(args: list[str]) -> None:\n"
            + textwrap.indent(textwrap.dedent(main), "        "))


def end_line(m: dict) -> int:
    return int(m.get("end_line", m["line"]))


def under(src: str, m: dict) -> str:
    """The text under the place of message `m`, over several lines when end_line is greater."""
    ls = lines(src)
    a, b = m["line"], end_line(m)
    c, e = m["col"], m["end_col"]
    if a == b:
        return ls[a - 1][c - 1:e]
    return "\n".join([ls[a - 1][c - 1:], *ls[a:b - 1], ls[b - 1][:e]])


def line_of(src: str, snippet: str) -> int:
    hits = [i for i, l in enumerate(lines(src), 1) if snippet in l]
    if len(hits) > 1:  # the snippet is also the start or the end of a longer one: take it whole
        whole = re.compile(r"(?<![\w:])" + re.escape(snippet) + r"(?![\w:])")
        hits = [i for i in hits if whole.search(lines(src)[i - 1])]
    assert len(hits) == 1, (snippet, hits)  # a slip of the test itself
    return hits[0]


def bogo(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update({"PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"})
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


def shown(r: subprocess.CompletedProcess[str], src: str = "") -> str:
    out = f"exit {r.returncode}\n{r.stdout}{r.stderr}"
    if src:
        found = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
        out += "\nunder each place:\n" + "\n".join(
            f"  {m['line']}:{m['col']}-{end_line(m)}:{m['end_col']} {m['level']}: {under(src, m)!r}"
            for m in found)
    return out


# --- the programs -------------------------------------------------------------------------------

LINK = """\
class Link:
    def __init__(self, rx: Power) -> None:
        self.rx: Power = rx
"""
DEVS = 'devs: list[Device] = [Device(name="r1", ip=192.0.2.1, platform="iosxe")]\n\n'

# T: mistakes of the type check, one per line. Each unknown name is used once.
T_SRC = prog(
    top=LINK,
    cls=DEVS + """\
rule "r1" for d where nosuch_rule_where:
    nosuch_rule_test

on syslog port nosuch_on_port from devs:
    print(1)

""",
    main="""\
xs: list[int] = [1, 2]
rx: Power = -20dBm
dev: Device = Main.devs[0]
x1: Rate = 192.0.2.1
s1: str = "éé"; x2: Rate = 192.0.2.2
s2: str = "日本語"; x3: Rate = 192.0.2.3
café: int = 1; x4: Rate = 192.0.2.4
wait until nosuch_until timeout 5s
wait until rx > rx timeout nosuch_timeout
wait until rx > rx timeout 5s every nosuch_wait_every
retry nosuch_retry_number every 1s:
    pass
retry 3 every nosuch_retry_every:
    pass
for a in nosuch_items where a > 1:
    pass
for b in xs where nosuch_where:
    pass
for c in xs where c > 1 parallel nosuch_parallel:
    pass
watch nosuch_watch every 1s for 2s
watch rx every nosuch_watch_every for 2s
watch rx every 1s for nosuch_watch_for
only between nosuch_between_start and time"04:00" UTC:
    pass
only between time"22:00" and nosuch_between_end UTC:
    pass
change on nosuch_device:
    apply:
        description {nosuch_brace}
    rollback:
        no description
    verify:
        nosuch_verify
change on dev revert_after nosuch_revert:
    apply:
        vlan 30
    rollback:
        no vlan 30
    verify:
        True
wait until (True and
        nosuch_cont) timeout 5s
x5: Rate = IP(
    "192.0.2.5")
wait until rx > rx timeout 7
retry "3" every 1s:
    pass
for e in xs parallel "4":
    pass
change on dev revert_after 11:
    apply:
        vlan 31
    rollback:
        no vlan 31
    verify:
        True
every 9:
    break
every nosuch_every:
    break
every 1min:
    alert when nosuch_when for 1min:
        pass
    alert when rx > -70dBm for nosuch_alert_for:
        pass
    for f in xs:
        alert when rx > -70dBm for 1min per nosuch_per:
            pass
    break
""")

T_NAMES = ["nosuch_rule_where", "nosuch_rule_test", "nosuch_on_port", "nosuch_until",
           "nosuch_timeout", "nosuch_wait_every", "nosuch_retry_number", "nosuch_retry_every",
           "nosuch_items", "nosuch_where", "nosuch_parallel", "nosuch_watch", "nosuch_watch_every",
           "nosuch_watch_for", "nosuch_between_start", "nosuch_between_end", "nosuch_device",
           "nosuch_brace", "nosuch_verify", "nosuch_revert", "nosuch_cont", "nosuch_every",
           "nosuch_when", "nosuch_alert_for", "nosuch_per"]
# (a text that names the line, the text that must be under the place)
T_TYPES = [
    ("x1: Rate", "192.0.2.1"),
    ("x2: Rate", "192.0.2.2"),     # two letters of two bytes before it
    ("x3: Rate", "192.0.2.3"),     # three letters of three bytes before it
    ("x4: Rate", "192.0.2.4"),     # a name with a letter outside ASCII before it
    ("timeout 7", "7"),
    ('retry "3"', '"3"'),
    ('parallel "4"', '"4"'),
    ("revert_after 11", "11"),
    ("every 9:", "9"),
]

# W: 8.0.2 and 4.2.4: `True` is a value, so `timeout` after it is the word of the statement.
W_SRC = prog(main="wait until True timeout 5s\nwait until False or True timeout 5s every 1s\n")

# R: the name of a rule. Alone, in case a name that is not a text is a mistake of the reading.
R_SRC = prog(cls=DEVS + "rule nosuch_rule_name for d:\n    True\n\n", main="pass\n")

# L: mistakes of the reading (literals and headers), all in one program.
L_SRC = prog(
    cls=DEVS + """\
rule "r2" for d where 192.0.2.310 == d.ip:
    20Mbz > 1Mbps

on syslog port 99zz from devs:
    print(1)

""",
    main="""\
g: Gain = 3dB
wait until g > g timeout 5xyz
wait until 192.0.2.301 == 192.0.2.1 timeout 5s
every 20Mbs:
    break
retry 3 every 1sx:
    pass
for a in [192.0.2.302] where True:
    pass
for b in [1] where b > 2kmz:
    pass
watch 1 every 2zz
s: str = "éé"; z: IP = 192.0.2.303
t: str = "日本語"; y: Rate = 7Mbq
h: Gain = g - 5xyq
wait until g > 1dB
change on Main.devs[0]:
    apply:
        description {192.0.2.304}
    rollback:
        no description
    verify:
        192.0.2.305 == 192.0.2.1
change on Main.devs[-1]:
    apply:
        vlan 30
""")
L_LITERALS = ["192.0.2.310", "20Mbz", "99zz", "5xyz", "192.0.2.301", "20Mbs", "1sx", "192.0.2.302",
              "2kmz", "2zz", "192.0.2.303", "7Mbq", "5xyq", "192.0.2.304", "192.0.2.305"]

# D.2: three mistakes with a message of their own.
D2_SRC = prog(main="""\
a: Net = 192.0.2.0/33
b: IP = 192.0.2.1000
c: IP = 1192.0.2.1
m1: MAC = 00:1a:2b:3c:4d:5e:6f
m2: MAC = 00:1a:2b:3c:4d
m3: MAC = 0:1a:2b:3c:4d:5e
""")
D2_CASES = ["192.0.2.0/33", "192.0.2.1000", "1192.0.2.1", "00:1a:2b:3c:4d:5e:6f", "00:1a:2b:3c:4d",
            "0:1a:2b:3c:4d:5e"]

# What must not be caught.
N_SRC = prog(top="from typing import Callable\n", main="""\
xs: list[int] = [1, 2, 3, 4]
ys: list[int] = xs[1:2:3]
d: dict[int, int] = {1: 2, 3: 4}
x: int = 1
t: ClockTime = time"04:00"
n: int = 5
s: str = f"{n:02d}"
sq: Callable[[int], int] = lambda v: v * 2
zs: list[int] = [sq(v) for v in xs]
m: MAC = 00:1a:2b:3c:4d:5e
ip1: IP = 192.0.2.1
net1: Net = 192.0.2.0/24
print(ys, d, x, t, s, zs, m, ip1, net1)
""")

# D.3: a mistake of plain Python.
D3_SRC = prog(main="y: int = 1\nx = = 3\n")

# A: the else of a parallel loop, and the else blocks that get no warning.
A_SRC = prog(main="""\
xs: list[int] = [1, 2]
for i in xs parallel 2:
    print(i)
else:
    print("parallel else")
for j in xs:
    pass
else:
    print("plain else")
for k in xs where k > 1:
    pass
else:
    print("where else")
n: int = 0
while n < 1:
    n += 1
else:
    print("while else")
for m in xs parallel 2:
    if m > 1:
        pass
    else:
        pass
    try:
        pass
    except ValueError:
        pass
    else:
        pass
print("end")
""")

# B: a minus that opens a part of a header, through the whole check.
B_SRC = prog(top=LINK, main="""\
links: list[Link] = [Link(-80dBm), Link(-60dBm)]
rx: Power = -60dBm
dev: Device = Device(name="r1", ip=192.0.2.1, platform="iosxe")
for d in links where -70dBm < d.rx:
    print(d.rx)
for e in links where -70dBm < e.rx parallel 2:
    print(e.rx)
v: list[Link] = [f for f in links where -70dBm < f.rx]
wait until -70dBm < rx timeout -5s + 10s every -1s + 2s
retry 3 every -1s + 2s:
    pass
watch rx every -1s + 2s for -1s + 3s
change on dev revert_after -1min + 5min:
    apply:
        vlan 30
    rollback:
        no vlan 30
    verify:
        True
where: Gain = 5dB
k: Gain = where - 3dB
every -5s + 10s:
    alert when -70dBm > rx for -1s + 2min:
        pass
    for q in links:
        alert when -70dBm > q.rx for 1min per -70dBm:
            pass
    break
""")

# D.1: each stop of the tokenizer stops the reading, so each has a program of its own.
# name -> (main body, the text that names the line, the text the place must start at)
D1: dict[str, tuple[str, str, str | None]] = {
    "text_one_line": ('t: str = "éé"; s: str = "abc\n', 's: str = "abc', '"abc'),
    "text_three_quotes": ('x: int = 1\ns: str = """abc\ny: int = 2\n', 's: str = """abc', '"""abc'),
    "round_alone": ("x: int = 1\ny: int = (1 + 2\n", "y: int = (1", "(1 + 2"),
    "square_alone": ("x: int = 1\ny: list[int] = [1, 2\n", "y: list[int] = [1", "[1, 2"),
    "curly_alone": ("x: int = 1\ny: set[int] = {1, 2\n", "y: set[int] = {1", "{1, 2"),
    "square_nested": ("y: list[tuple[int, int]] = [(1, 2)\n", "y: list", "[(1, 2)"),
    "curly_nested": ("y: dict[int, list[int]] = {(1): [2]\n", "y: dict", "{(1): [2]"),
    "round_nested": ("y: tuple[list[int], set[int]] = ([1], {2}\n", "y: tuple", "([1], {2}"),
    "closing_none_open": ("x: int = 1)\n", "x: int = 1)", ")"),
    "closing_wrong_kind": ("x: int = (1]\n", "x: int = (1]", "]"),
    "number_0o8": ("x: int = 0o8\n", "x: int = 0o8", None),
    "indentation": ("if True:\n    x: int = 1\n  y: int = 2\n", "  y: int = 2", None),
}
PYTHON_WORDS = ["unterminated string literal", "unterminated triple-quoted string literal",
                "'(' was never closed", "'[' was never closed", "'{' was never closed",
                "unmatched ", "closing parenthesis", "unindent does not match", "invalid digit",
                "invalid syntax", "invalid decimal literal", "invalid character"]

CHECKED: dict[str, str] = {
    "T": T_SRC, "W": W_SRC, "R": R_SRC, "L": L_SRC, "D2": D2_SRC, "N": N_SRC, "D3": D3_SRC, "A": A_SRC,
    "B": B_SRC, **{"D1_" + k: prog(main=v[0]) for k, v in D1.items()},
}


@pytest.fixture(scope="module")
def checks(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """`bogo check --json` on every program, each in its own folder; T also in the terminal form."""
    root = tmp_path_factory.mktemp("part6")

    def one(name: str):
        folder = root / name
        folder.mkdir()
        (folder / "main.bogo").write_text(CHECKED[name], encoding="utf-8")
        r = bogo(folder, "check", "--json", "main.bogo")
        found = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
        return name, (r, found)

    with ThreadPoolExecutor(4) as pool:
        got = dict(pool.map(one, CHECKED))
    got["T_terminal"] = bogo(root / "T", "check", "main.bogo")
    return got


def at(found: list[dict], line: int, level: str = "error") -> list[dict]:
    return [m for m in found if m["line"] == line and m["level"] == level]


# --- C. the places ------------------------------------------------------------------------------


def test_c1_json_has_end_line(checks: dict) -> None:
    # C.1: "The output of `bogo check --json` gains `end_line`".
    r, found = checks["T"]
    assert found, shown(r)
    assert all("end_line" in m for m in found), shown(r)


@pytest.mark.parametrize("name", T_NAMES)
def test_c3_unknown_name_in_a_header_or_a_change(name: str, checks: dict) -> None:
    # C.3, C.4: a message stands on the expression it is about, not on the whole line.
    r, found = checks["T"]
    ln = line_of(T_SRC, name)
    mine = at(found, ln)
    assert mine, f"no error at line {ln}\n{shown(r, T_SRC)}"
    assert name in [under(T_SRC, m) for m in mine], shown(r, T_SRC)


@pytest.mark.parametrize("snippet,want", T_TYPES, ids=[t[0] for t in T_TYPES])
def test_c3_wrong_type_on_a_line_and_in_a_header(snippet: str, want: str, checks: dict) -> None:
    # C.8: "The text under a place is what the message is about." With letters outside ASCII
    # earlier on the line (x2, x3, x4) the place must still be right.
    r, found = checks["T"]
    ln = line_of(T_SRC, snippet)
    mine = at(found, ln)
    assert mine, f"no error at line {ln}\n{shown(r, T_SRC)}"
    assert want in [under(T_SRC, m) for m in mine], shown(r, T_SRC)


def test_c_a_mistake_over_two_lines(checks: dict) -> None:
    # C.1 and C.6: a mistake has a start and an end, each a line and a column.
    r, found = checks["T"]
    first = line_of(T_SRC, "x5: Rate = IP(")
    mine = at(found, first)
    assert mine, shown(r, T_SRC)
    i = T_SRC.index("IP(\n")
    j = T_SRC.index('"192.0.2.5")') + len('"192.0.2.5")')
    want = T_SRC[i:j]
    assert [end_line(m) for m in mine] == [first + 1], shown(r, T_SRC)
    assert under(T_SRC, mine[0]) == want, shown(r, T_SRC)


def test_timeout_after_true_is_the_word(checks: dict) -> None:
    # Found while writing this file: not a rule of part 6, but of 8.0.2 ("between the end of one
    # value and the start of the next") and 4.2.4 (`True` is a value).
    r, found = checks["W"]
    assert not [m for m in found if m["level"] == "error"], shown(r, W_SRC)


def test_c_the_rule_name(checks: dict) -> None:
    r, found = checks["R"]
    ln = line_of(R_SRC, "nosuch_rule_name")
    mine = at(found, ln)
    assert mine, shown(r, R_SRC)
    # The form is `rule "NAME"` (8.9), so a bare name may be refused as Python's mistake. Only
    # that the place lies inside the name is asserted.
    i = lines(R_SRC)[ln - 1].index("nosuch_rule_name")
    assert any(i + 1 <= m["col"] and end_line(m) == ln and m["end_col"] <= i + 16 for m in mine), \
        shown(r, R_SRC)


@pytest.mark.parametrize("lit", L_LITERALS)
def test_c4_a_wrong_literal_stands_on_its_tokens(lit: str, checks: dict) -> None:
    # C.4: "A mistake of a header and of a literal inside a change or a rule stands on its own
    # tokens". C.5 for 5xyq: the quantity after a subtraction, not the minus.
    r, found = checks["L"]
    ln = line_of(L_SRC, lit)
    mine = at(found, ln)
    assert mine, f"no error at line {ln}\n{shown(r, L_SRC)}"
    assert [under(L_SRC, m) for m in mine] == [lit], shown(r, L_SRC)


def test_c3_a_header_mistake_about_no_expression(checks: dict) -> None:
    # 8.2.3: no timeout is an error. C.3: "or on the header from its word to its colon when it
    # is about no expression". `wait until` has no colon: the place must start at `wait`.
    r, found = checks["L"]
    ln = line_of(L_SRC, "wait until g > 1dB")
    mine = at(found, ln)
    assert mine, shown(r, L_SRC)
    assert all(under(L_SRC, m).startswith("wait until") for m in mine), shown(r, L_SRC)


def test_c3_a_change_with_no_rollback_stands_on_its_header(checks: dict) -> None:
    # 8.8.2 and C.3: about no expression, so from the word to the colon.
    r, found = checks["L"]
    ln = line_of(L_SRC, "change on Main.devs[-1]:")
    mine = at(found, ln)
    assert mine, shown(r, L_SRC)
    assert "change on Main.devs[-1]:" in [under(L_SRC, m) for m in mine], shown(r, L_SRC)


def test_several_mistakes_of_bogolang_in_one_check(checks: dict) -> None:
    # A wrong literal, a header with no timeout and a change with no rollback: all in one check.
    r, found = checks["L"]
    want = {line_of(L_SRC, "192.0.2.303"), line_of(L_SRC, "wait until g > 1dB"),
            line_of(L_SRC, "change on Main.devs[-1]:")}
    assert want <= {m["line"] for m in found if m["level"] == "error"}, shown(r, L_SRC)
    assert r.returncode == 1, shown(r)


def test_c8_no_place_leaves_its_line(checks: dict) -> None:
    # C.8: "stand on another line than the mistake, run past the end of a line, end before it
    # starts": never. Over every message of every program of this file.
    bad = []
    for name, src in CHECKED.items():
        r, found = checks[name]
        ls = lines(src)
        for m in found:
            a, b, c, e = m["line"], end_line(m), m["col"], m["end_col"]
            ok = (Path(m["file"]).name == "main.bogo" and 1 <= a <= b <= len(ls) and c >= 1
                  and c <= len(ls[a - 1]) + 1 and e <= len(ls[b - 1])
                  and (b > a or e >= c - 1))
            if not ok:
                bad.append((name, m, ls[a - 1] if 1 <= a <= len(ls) else None))
    assert not bad, "\n".join(map(repr, bad))


def terminal_blocks(out: str) -> dict[int, list[tuple[str, str]]]:
    """line -> [(the shown line, the marks line)] of the terminal form."""
    ls = out.splitlines()
    got: dict[int, list[tuple[str, str]]] = {}
    for i, l in enumerate(ls):
        m = re.search(r"main\.bogo:(\d+):(\d+): (error|warning): ", l)
        if m and i + 2 < len(ls):
            got.setdefault(int(m[1]), []).append((ls[i + 1], ls[i + 2]))
    return got


def marked(shown_line: str, marks: str) -> tuple[int, int]:
    idx = [i for i, ch in enumerate(marks) if ch in "^~"]
    assert idx, (shown_line, marks)
    return idx[0], idx[-1]


@pytest.mark.parametrize("snippet,want", [("x1: Rate", "192.0.2.1"), ("x2: Rate", "192.0.2.2"),
                                          ("nosuch_until", "nosuch_until"),
                                          ("nosuch_brace", "nosuch_brace"),
                                          ("revert_after 11", "11")])
def test_c6_terminal_marks_under_the_text(snippet: str, want: str, checks: dict) -> None:
    # C.6: "its first line, with the marks under it from its start to its end".
    r = checks["T_terminal"]
    blocks = terminal_blocks(r.stdout + r.stderr)
    ln = line_of(T_SRC, snippet)
    assert ln in blocks, shown(r)
    texts = []
    for s, marks in blocks[ln]:
        a, b = marked(s, marks)
        texts.append(s[a:b + 1])
    assert want in texts, (texts, shown(r))


def test_c6_terminal_marks_run_to_the_end_of_the_first_line(checks: dict) -> None:
    # C.6: "or to the end of that line when it goes on".
    r = checks["T_terminal"]
    blocks = terminal_blocks(r.stdout + r.stderr)
    ln = line_of(T_SRC, "x5: Rate = IP(")
    assert ln in blocks, shown(r)
    s, marks = blocks[ln][0]
    a, b = marked(s, marks)
    assert s[a:] == "IP(" and b == len(s.rstrip()) - 1, (s, marks)


def test_c7_marks_of_a_run_time_error(tmp_path: Path) -> None:
    # C.7: "The marks of a run-time error stand under the right characters of the file too".
    # When the traceback shows no marks, nothing is asserted (see the report).
    src = prog(main="""\
xs: list[IP] = [192.0.2.1]
y: bool = 192.0.2.1 in 192.0.2.0/24 and xs[5] == 192.0.2.1
""")
    (tmp_path / "main.bogo").write_text(src, encoding="utf-8")
    empty = tmp_path / "nothing-saved"
    empty.mkdir()
    r = bogo(tmp_path, "run", "--replay", str(empty), "--dry", "main.bogo")
    assert r.returncode != 0 and "IndexError" in r.stderr, shown(r)
    ls = r.stderr.splitlines()
    i = next(k for k, l in enumerate(ls) if "y: bool = 192.0.2.1" in l)
    assert "IP(" not in ls[i], ls[i]  # the line of the file is shown, not the written Python
    if i + 1 < len(ls) and re.fullmatch(r"\s*[\^~]+[\s\^~]*", ls[i + 1]):
        a, b = marked(ls[i], ls[i + 1])
        assert ls[i][a:b + 1] == "xs[5]", (ls[i], ls[i + 1])


# --- A. the else of a parallel loop -------------------------------------------------------------


def test_a_warning_at_the_else_of_a_parallel_loop(checks: dict) -> None:
    # A: "The check now gives a warning at the word `else`: the block is not run."
    r, found = checks["A"]
    want = line_of(A_SRC, 'print("parallel else")') - 1
    warns = [m for m in found if m["level"] == "warning"]
    assert [(m["line"], under(A_SRC, m)) for m in warns] == [(want, "else")], shown(r, A_SRC)
    assert not [m for m in found if m["level"] == "error"], shown(r, A_SRC)
    assert r.returncode == 0, shown(r)  # a warning stops nothing (10.3); exit code 0 as in part 5


def test_a_the_run_is_not_changed(tmp_path: Path) -> None:
    # A: "The run is not changed". Before part 6 this program printed (seen on 2026-11-23):
    # 1 and 2 in some order, then "plain else", "where else", "while else", "end".
    (tmp_path / "main.bogo").write_text(A_SRC, encoding="utf-8")
    empty = tmp_path / "nothing-saved"
    empty.mkdir()
    r = bogo(tmp_path, "run", "--replay", str(empty), "--dry", "main.bogo")
    assert r.returncode == 0, shown(r)
    out = r.stdout.splitlines()
    assert sorted(out[:2]) == ["1", "2"], shown(r)
    assert out[2:] == ["plain else", "where else", "while else", "end"], shown(r)


# --- B. a minus that opens a part of a header ---------------------------------------------------


def written_form(literal: str) -> str:
    """How the writer writes `literal` alone after `=` (4.2.4: one signed literal there)."""
    w = write(parse(in_main(f"x = {literal}\n")))
    return lines(w.text)[4].split("= ", 1)[1].strip()


B_HEADERS = [
    ("for_where", "for d in links where -70dBm < d.rx:\n    pass\n", "-70dBm"),
    ("for_where_parallel", "for d in links where -70dBm < d.rx parallel 2:\n    pass\n", "-70dBm"),
    ("until", "wait until -70dBm < rx timeout 5s\n", "-70dBm"),
    ("timeout", "wait until rx > rx timeout -5s + 10s\n", "-5s"),
    ("wait_every", "wait until rx > rx timeout 5s every -1s + 2s\n", "-1s"),
    ("retry_every", "retry 3 every -1s + 2s:\n    pass\n", "-1s"),
    ("every", "every -5s + 10s:\n    break\n", "-5s"),
    ("when", "every 1s:\n    alert when -70dBm > rx for 1min:\n        pass\n    break\n", "-70dBm"),
    ("alert_for", "every 1s:\n    alert when rx > rx for -1s + 2min:\n        pass\n    break\n", "-1s"),
    ("per", "every 1s:\n    for q in xs:\n        alert when rx > rx for 1min per -70dBm:\n"
            "            pass\n    break\n", "-70dBm"),
    ("watch_every", "watch rx every -1s + 2s for 3s\n", "-1s"),
    ("watch_for", "watch rx every 1s for -1s + 3s\n", "-1s"),
    ("revert_after", "change on dev revert_after -1min + 5min:\n    apply:\n        vlan 30\n"
                     "    rollback:\n        no vlan 30\n    verify:\n        True\n", "-1min"),
    ("comprehension", "v = [d for d in links where -70dBm < d.rx]\n", "-70dBm"),
]


@pytest.mark.parametrize("case", B_HEADERS, ids=[c[0] for c in B_HEADERS])
def test_b_minus_after_a_header_word_is_a_sign(case) -> None:
    _, body, lit = case
    src = in_main(body)
    w = write(parse(src))
    ast.parse(w.text)
    signed = written_form(lit)
    plain = written_form(lit[1:])
    assert signed in w.text, (signed, w.text)
    assert "-" + plain not in w.text and "- " + plain not in w.text, (plain, w.text)


def test_b_minus_after_where_of_a_rule() -> None:
    src = 'edition 2027\nclass Main:\n    rule "r" for d where -70dBm < d.rx:\n        True\n'
    w = write(parse(src))
    ast.parse(w.text)
    assert written_form("-70dBm") in w.text, w.text
    assert "-" + written_form("70dBm") not in w.text, w.text


def run_main(body: str, extra: dict) -> dict:
    ns: dict = {}
    exec("from bogolang.prelude import *\nfrom bogolang.flow import *\n", ns)
    ns.update(extra)
    w = write(parse(in_main(body)))
    exec(compile(w.text, "<t>", "exec"), ns)
    ns["Main"].main([])
    return ns


LINKS = [types.SimpleNamespace(rx=U.Power(-80, "dBm")), types.SimpleNamespace(rx=U.Power(-60, "dBm"))]


def test_b_meaning_of_for_where_with_a_signed_power() -> None:
    out: list = []
    run_main("for d in links where -70dBm < d.rx:\n    out.append(d)\n", {"links": LINKS, "out": out})
    assert out == [LINKS[1]]


def test_b_meaning_of_where_in_a_comprehension_with_a_signed_power() -> None:
    out: list = []
    run_main("out.extend([d for d in links where -70dBm < d.rx])\n", {"links": LINKS, "out": out})
    assert out == [LINKS[1]]


def test_b_a_variable_named_where_stays_a_subtraction() -> None:
    out: list = []
    run_main("where = 5dB\nx = where - 3dB\nout.append(x)\n", {"out": out})
    assert out == [U.Gain(2, "dB")]


def test_b_the_check_takes_a_signed_power_in_every_header(checks: dict) -> None:
    # B: "`alert when -70dBm > rx:` ... Until now it was read as a subtraction from the word,
    # and on a `Power` the line was refused."
    r, found = checks["B"]
    assert not [m for m in found if m["level"] == "error"], shown(r, B_SRC)
    assert r.returncode == 0, shown(r)


# --- D. the words -------------------------------------------------------------------------------


def bare(message: str) -> str:
    m = message.strip()
    if m.lower().startswith("this is not valid syntax:"):
        m = m[len("this is not valid syntax:"):].strip()
    return m.lower()


@pytest.mark.parametrize("name", list(D1))
def test_d1_a_stop_of_the_tokenizer_in_bogolangs_words(name: str, checks: dict) -> None:
    body, snippet, start = D1[name]
    src = CHECKED["D1_" + name]
    r, found = checks["D1_" + name]
    errors = [m for m in found if m["level"] == "error"]
    assert len(errors) == 1, shown(r, src)
    m = errors[0]
    assert r.returncode == 1, shown(r)
    assert not any(bare(m["message"]).startswith(w) for w in PYTHON_WORDS), m["message"]
    assert m["hint"], m  # D.1: "with a hint"
    ln = line_of(src, snippet)
    assert m["line"] == ln, shown(r, src)
    text = lines(src)[ln - 1]
    got = under(src, m)
    if name == "indentation":
        # "an indentation that fits no line above": the start of the line or its indentation
        assert m["col"] in (1, len(text) - len(text.lstrip()) + 1), shown(r, src)
    elif name == "number_0o8":
        i = text.index("0o8")
        assert i + 1 <= m["col"] and m["end_col"] <= i + 3 and got, shown(r, src)
    else:
        assert m["col"] == text.index(start) + 1, shown(r, src)
        assert got[:1] == start[:1], shown(r, src)  # the opening quote, the bracket


@pytest.mark.parametrize("lit", D2_CASES)
def test_d2_one_mistake_on_the_whole_text(lit: str, checks: dict) -> None:
    r, found = checks["D2"]
    ln = line_of(D2_SRC, lit)
    mine = [m for m in found if m["line"] == ln]
    assert [(m["level"], under(D2_SRC, m)) for m in mine] == [("error", lit)], shown(r, D2_SRC)
    msg = mine[0]["message"].lower()
    if lit.endswith("/33"):
        assert "prefix" in msg and "interface" not in msg, msg
    if ":" in lit:
        assert "unit" not in msg, msg


def test_d2_what_must_not_be_caught(checks: dict) -> None:
    r, found = checks["N"]
    assert not [m for m in found if m["level"] == "error"], shown(r, N_SRC)
    assert r.returncode == 0, shown(r)


def test_d3_a_mistake_of_python_is_still_pythons(checks: dict) -> None:
    r, found = checks["D3"]
    ln = line_of(D3_SRC, "x = = 3")
    mine = at(found, ln)
    assert mine, shown(r, D3_SRC)
    assert mine[0]["message"].startswith("this is not valid syntax"), mine[0]
