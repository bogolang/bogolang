"""Independent tests of part 5 of the parser: three limits lifted (DESIGN.md 76.21).

Written from the contract (76.21, with 76.12, 76.13 and 76.16 for the interface) and from the
reference (sections 2, 4, 8.1, 12 and 13) and docs/language.md, before the code was read.

A. A literal in the braces of an f-string. Tested by meaning: the written text is run with the
   names every program gets, and the text of the f-string is compared with the one built by
   hand with the constructors. Plain Python f-strings must come back sign for sign (A.6).
B. `where` in a comprehension. Tested by meaning against the same comprehension with `if`.
   `where` as a plain name must come back sign for sign and run as Python.
C. The warning for a name read after a parallel loop, through `bogo check --json` on small
   programs that contact nothing (plain lists and prints only).

The exact words of the new messages are not fixed by the contract: the tests assert the level,
the line, and that the message names the name concerned.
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
from bogolang import net as N
from bogolang.parser import parse
from bogolang.writer import write

EDITION = "edition 2027\n"


# --- helpers ------------------------------------------------------------------------------------


def lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").split("\n")


def src_of(body: str) -> str:
    """A Bogolang file: the edition line, then `body` in the body of class A, 4 columns in.
    Body line k is file line k + 2."""
    return EDITION + "class A:\n" + textwrap.indent(textwrap.dedent(body).strip("\n") + "\n", "    ")


def hand_of(body: str) -> str:
    """The same as plain Python, written by hand. Line 1 is empty so the lines match."""
    return "\nclass A:\n" + textwrap.indent(textwrap.dedent(body).strip("\n") + "\n", "    ")


def base_ns() -> dict:
    """The names every program gets, with the helpers of the statements."""
    ns: dict = {}
    exec("from bogolang.prelude import *\nfrom bogolang.flow import *\n", ns)
    return ns


EXTRA = {
    "x": 3.14159,
    "n": 42,
    "w": 10,
    "p": 2,
    "c": True,
    "lan": N.Net("192.0.2.0/24"),
    "g": U.Gain(10, "dB"),
}


def W(src: str):
    """Write `src`, with the checks that hold for every valid source: the count of lines is kept
    and the written text is Python."""
    w = write(parse(src))
    assert len(lines(w.text)) == len(lines(src)), w.text
    ast.parse(w.text)
    return w


def outcome(text: str, extra: dict | None = None, attr: str = "s") -> tuple:
    """Run a text and give ("ok", A.<attr>) or ("raise", kind, message)."""
    ns = base_ns()
    ns.update(EXTRA)
    ns.update(extra or {})
    try:
        exec(compile(text, "<t>", "exec"), ns)
        return ("ok", getattr(ns["A"], attr))
    except Exception as e:  # the same mistake on both sides is the same meaning
        return ("raise", type(e).__name__, str(e))


def P(w, line: int, col: int) -> tuple[int, int, int, int]:
    p = w.place(line, col)
    return (p.line, p.col, p.end_line, p.end_col)


def literal_tokens(src: str) -> list:
    return [t for t in parse(src).tokens if t.kind == "literal"]


# --- A. literals in the braces of an f-string ----------------------------------------------------

# (id, the Bogolang body, the same by hand)
A_CASES = [
    # each kind of literal of section 4, alone in braces (A.1)
    ("ip", 's = f"{192.0.2.1}"', "s = f\"{IP('192.0.2.1')}\""),
    ("net", 's = f"{192.0.2.0/24}"', "s = f\"{Net('192.0.2.0/24')}\""),
    ("ifaddr", 's = f"{192.0.2.10/24}"', "s = f\"{IfAddr('192.0.2.10/24')}\""),
    ("mac_in_brackets", 's = f"{(00:1a:2b:3c:4d:5e)}"', "s = f\"{(MAC('00:1a:2b:3c:4d:5e'))}\""),
    ("rate", 's = f"{20Mbps}"', "s = f\"{Rate(20, 'Mbps')}\""),
    ("duration", 's = f"{1.5s}"', "s = f\"{Duration(1.5, 's')}\""),
    ("duration_min", 's = f"{5min}"', "s = f\"{Duration(5, 'min')}\""),
    ("distance", 's = f"{3km}"', "s = f\"{Distance(3, 'km')}\""),
    ("power", 's = f"{0dBm}"', "s = f\"{Power(0, 'dBm')}\""),
    ("gain", 's = f"{3dB}"', "s = f\"{Gain(3, 'dB')}\""),
    ("frequency", 's = f"{2.4GHz}"', "s = f\"{Frequency(2.4, 'GHz')}\""),
    ("wavelength", 's = f"{1550nm}"', "s = f\"{Wavelength(1550, 'nm')}\""),
    ("size", 's = f"{1.5GB}"', "s = f\"{Size(1.5, 'GB')}\""),
    ("size_kib", 's = f"{4KiB}"', "s = f\"{Size(4, 'KiB')}\""),
    ("percent", 's = f"{50pct}"', "s = f\"{Percent(50, 'pct')}\""),
    ("traffic", 's = f"{2erl}"', "s = f\"{Traffic(2, 'erl')}\""),
    ("packetrate", 's = f"{100pps}"', "s = f\"{PacketRate(100, 'pps')}\""),
    # prefixed texts: the quote inside the braces (A.3)
    ("prefixed_ip6", 's = f"{ip"2001:db8::1"}"', "s = f\"{IP('2001:db8::1')}\""),
    ("prefixed_ip6_other_quote", 's = f"{ip\'2001:db8::1\'}"', "s = f\"{IP('2001:db8::1')}\""),
    ("prefixed_net6", 's = f"{ip"2001:db8::/32"}"', "s = f\"{Net('2001:db8::/32')}\""),
    ("prefixed_time", 's = f"{time"04:00"}"', "s = f\"{ClockTime('04:00')}\""),
    ("prefixed_mac", 's = f"{mac"00-1A-2B-3C-4D-5E"}"', "s = f\"{MAC('00-1A-2B-3C-4D-5E')}\""),
    ("prefixed_intf", 's = f"{intf"Gi1/0/24"}"', "s = f\"{Intf('Gi1/0/24')}\""),
    ("prefixed_vlan", 's = f"{vlan"10-20,30"}"', "s = f\"{VlanSet('10-20,30')}\""),
    # expressions of literals
    ("sum", 's = f"up for {5min + 30s}"', "s = f\"up for {Duration(5, 'min') + Duration(30, 's')}\""),
    ("in_lan", 's = f"{192.0.2.1 in lan}"', "s = f\"{IP('192.0.2.1') in lan}\""),
    ("in_v6", 's = f"{ip"2001:db8::1" in ip"2001:db8::/32"}"',
     "s = f\"{IP('2001:db8::1') in Net('2001:db8::/32')}\""),
    ("times_two", 's = f"{20Mbps * 2}"', "s = f\"{Rate(20, 'Mbps') * 2}\""),
    ("list", 's = f"{[1s, 250ms]}"', "s = f\"{[Duration(1, 's'), Duration(250, 'ms')]}\""),
    ("spaces", 's = f"{ 20Mbps }"', "s = f\"{ Rate(20, 'Mbps') }\""),
    # two fields, text before, between and after
    ("two_fields", 's = f"{20Mbps}{5min}"', "s = f\"{Rate(20, 'Mbps')}{Duration(5, 'min')}\""),
    ("text_around", 's = f"link {20Mbps} up {5min} ok"',
     "s = f\"link {Rate(20, 'Mbps')} up {Duration(5, 'min')} ok\""),
    # a signed literal (4.2.4: after an opening bracket the minus belongs to the literal)
    ("signed_power", 's = f"{-18.5dBm}"', "s = f\"{Power(-18.5, 'dBm')}\""),
    ("signed_gain", 's = f"{-3dB}"', "s = f\"{Gain(-3, 'dB')}\""),
    ("subtraction", 's = f"{g - 3dB}"', "s = f\"{g - Gain(3, 'dB')}\""),
    # the format part (A.2)
    ("format_plain", 's = f"{x:10.2f}"', 's = f"{x:10.2f}"'),
    ("format_n", 's = f"{n:>8}"', 's = f"{n:>8}"'),
    ("format_variable", 'r = 20Mbps\ns = f"{r:>12}"', "r = Rate(20, 'Mbps')\ns = f\"{r:>12}\""),
    ("format_literal", 's = f"{20Mbps:>12}"', "s = f\"{Rate(20, 'Mbps'):>12}\""),
    ("format_literal_str", 's = f"{20Mbps!s:>12}"', "s = f\"{Rate(20, 'Mbps')!s:>12}\""),
    ("format_digits_look_like_units", 's = f"{n:5d}"', 's = f"{n:5d}"'),
    ("brace_in_format", 's = f"{x:{w}}"', 's = f"{x:{w}}"'),
    ("braces_in_format", 's = f"{x:{w}.{p}f}"', 's = f"{x:{w}.{p}f}"'),
    ("literal_in_format_brace", 's = f"{x:{len(str(20Mbps))}}"',
     "s = f\"{x:{len(str(Rate(20, 'Mbps')))}}\""),
    # conversions
    ("conv_r", 's = f"{20Mbps!r}"', "s = f\"{Rate(20, 'Mbps')!r}\""),
    ("conv_s", 's = f"{20Mbps!s}"', "s = f\"{Rate(20, 'Mbps')!s}\""),
    ("conv_r_format", 's = f"{5min!r:>40}"', "s = f\"{Duration(5, 'min')!r:>40}\""),
    # doubled braces beside a field
    ("doubled", 's = f"{{ {20Mbps} }}"', "s = f\"{{ {Rate(20, 'Mbps')} }}\""),
    ("doubled_tight", 's = f"{{{20Mbps}}}"', "s = f\"{{{Rate(20, 'Mbps')}}}\""),
    # nested f-strings
    ("nested_other_quote", "s = f\"{f'{20Mbps}'}\"", "s = f\"{f'{Rate(20, \"Mbps\")}'}\""),
    ("nested_same_quote", 's = f"{f"{5min}"}"', "s = f\"{f\"{Duration(5, 'min')}\"}\""),
    # three quotes over several lines, the field on the second line
    ("triple", 's = f"""first\nsecond {20Mbps}\nthird"""',
     "s = f\"\"\"first\nsecond {Rate(20, 'Mbps')}\nthird\"\"\""),
    ("triple_field_second_line_alone", 's = f"""a\n{5min}"""', "s = f\"\"\"a\n{Duration(5, 'min')}\"\"\""),
    # raw f-strings: the backslash stays as written
    ("raw", r's = rf"\d {20Mbps} \n"', r"s = rf'\d {Rate(20, " + '"Mbps"' + r")} \n'"),
    ("raw_fr", r"s = fr'\w{5min}'", r"s = fr'\w{Duration(5, " + '"min"' + r")}'"),
]


@pytest.mark.parametrize("case", A_CASES, ids=[c[0] for c in A_CASES])
def test_a_literal_in_braces_has_its_meaning(case) -> None:
    _, body, hand = case
    w = W(src_of(body))
    got = outcome(w.text)
    want = outcome(hand_of(hand))
    assert want[0] == "ok" or case[0].startswith("format_"), want  # a slip of the test itself
    assert got == want, (w.text, got, want)


def test_a_signed_literal_in_braces_is_one_literal() -> None:
    # 4.2.4: after an opening bracket a minus belongs to the literal. `{` opens the braces.
    toks = literal_tokens(src_of('s = f"{-18.5dBm}"'))
    assert [t.text for t in toks] == ["-18.5dBm"], [(t.text, t.type) for t in toks]


def test_a_quantity_with_a_format_part_is_what_python_does_with_the_object() -> None:
    # A.2: nothing of the format part is read. A quantity has no format of its own, so
    # `{20Mbps:>12}` gives what Python gives for Rate(20, "Mbps") with ">12", and the same with `!s`
    # works on its text. Both are compared with the hand form in A_CASES; here the text is pinned.
    w = W(src_of('s = f"{20Mbps!s:>12}"'))
    assert outcome(w.text) == ("ok", f"{str(U.Rate(20, 'Mbps')):>12}")


def test_a_mac_without_brackets_is_not_a_mac() -> None:
    # A.2: without the brackets it is read as Python reads it today. Only "no MAC is made" is
    # asserted: what Python then does with `00` and the format part is Python's.
    src = src_of('s = f"{00:1a:2b:3c:4d:5e}"')
    assert not [t for t in literal_tokens(src) if t.type == "MAC"]
    w = write(parse(src))
    assert "MAC(" not in w.text, w.text
    assert lines(w.text)[1:] == lines(src)[1:], w.text


def test_a_format_part_is_never_read() -> None:
    # A.2: `5d`, `3s` and `2h` in the format part look like quantities; they are format text.
    for body in ('s = f"{n:5d}"', 's = f"{st:3s}"', 's = f"{n:2h}"', 's = f"{n:>{w}}"',
                 's = f"{t:%H:%M}"', 's = f"{n:10}s"'):
        src = src_of(body)
        assert literal_tokens(src) == [], body
        assert lines(W(src).text)[1:] == lines(src)[1:], body


def test_a_template_string_keeps_the_value_of_the_literal() -> None:
    w = W(src_of('s = t"rate {20Mbps} for {5min}"'))
    kind, tpl = outcome(w.text)
    assert kind == "ok", tpl
    assert [i.value for i in tpl.interpolations] == [U.Rate(20, "Mbps"), U.Duration(5, "min")]
    assert tpl.strings == ("rate ", " for ", "")


def test_a_equals_form_runs_and_shows_the_value_of_the_literal() -> None:
    # A.4: the text before `=` is the written Python, a stated limit. Only the value is asserted.
    w = W(src_of('s = f"{20Mbps=}"'))
    kind, text = outcome(w.text)
    assert kind == "ok", text
    assert text.endswith("=" + repr(U.Rate(20, "Mbps"))), text


def test_a_equals_form_with_a_format_part() -> None:
    w = W(src_of('s = f"{20Mbps=!s}"'))
    kind, text = outcome(w.text)
    assert kind == "ok" and text.endswith("=20Mbps"), text


# The map: every column of what a literal in braces was written as gives the literal's span.

MAP_CASES = [
    ('s = f"{20Mbps}"', "20Mbps"),
    ('s = f"a {30s * 2} b"', "30s"),
    ('s = f"{ip"2001:db8::1"}"', 'ip"2001:db8::1"'),
    ('s = f"{time"04:00"}"', 'time"04:00"'),
    ('s = f"{(00:1a:2b:3c:4d:5e)}"', "00:1a:2b:3c:4d:5e"),
    ('s = f"{x:{len(str(20Mbps))}}"', "20Mbps"),
    ('s = f"{{ {192.0.2.0/24} }}"', "192.0.2.0/24"),
]


@pytest.mark.parametrize("body,lit", MAP_CASES, ids=[m[1] for m in MAP_CASES])
def test_a_map_of_a_literal_in_braces(body: str, lit: str) -> None:
    src = src_of(body)
    w = W(src)
    ln = 3
    s_line = lines(src)[ln - 1]
    col = s_line.index(lit)
    end = col + len(lit)
    prefix, suffix = s_line[:col], s_line[end:]
    w_line = lines(w.text)[ln - 1]
    assert w_line.startswith(prefix) and w_line.endswith(suffix), (s_line, w_line)
    w_end = len(w_line) - len(suffix)
    assert w_end > col, w_line
    for c in range(col, w_end):
        assert P(w, ln, c) == (ln, col, ln, end), (c, w_line)


def test_a_map_on_the_second_line_of_a_triple_quoted_fstring() -> None:
    src = src_of('s = f"""first\nsecond {20Mbps}\nthird"""')
    w = W(src)
    s_line = lines(src)[3]  # file line 4: "second {20Mbps}"
    col = s_line.index("20Mbps")
    w_line = lines(w.text)[3]
    assert w_line.startswith(s_line[:col]) and w_line.endswith("}"), w_line
    assert P(w, 4, col) == (4, col, 4, col + 6)
    assert lines(w.text)[2] == lines(src)[2] and lines(w.text)[4] == lines(src)[4]


# A.6 on our own sources: plain Python f-strings come back sign for sign, with no literal.

PLAIN_FSTRINGS = [
    's = f"{x:10.2f}"',
    's = f"{a/b}"',
    's = f"{d["k"]}"',
    's = f"{x!r:>10}"',
    's = f"{y:{w}.{p}}"',
    "s = f\"{'a' if c else 'b'}\"",
    's = f"{(lambda v: v * 2)(n)}"',
    's = f"{(z := n + 1)}"',
    's = f"{st[1:2]}"',
    "s = f\"{({'k': 1})['k']}\"",
    's = f"{fn(n, k=2)}"',
    's = f"{x=}"',
    's = f"{x = }"',
    's = f"{1e3}"',
    's = f"{2.5e-3}"',
    's = f"{0x1F}"',
    's = f"{3j}"',
    's = f"{1_000}"',
    's = f"{n:5d}"',
    's = f"{n:3d}h"',
    's = f"{t:%H:%M}"',
    's = f"{t:%Y-%m-%d}"',
    's = f"{n:,}"',
    's = f"{n:08.3f}"',
    's = f"{x:.2%}"',
    's = f"{n:>{w}}"',
    's = f"{{n}} {n}"',
    's = f"{n:x}"',
    's = f"{0b101:b}"',
    's = f"{0o17}"',
    's = f"{n - 3}"',
    's = f"{st!s:10}"',
    's = f"{3:5d}"',
    's = f"{n:02d}:{n:02d}"',
    's = f"{12:30}"',
    r's = rf"\d{n}"',
    's = f"""{n}\n{x}"""',
    's = t"{n} {x:.1f}"',
    "s = f'{n!r}' f\"{x}\"",
    's = f"{[i for i in range(3) if i]}"',
]


@pytest.mark.parametrize("body", PLAIN_FSTRINGS)
def test_a6_plain_fstring_comes_back_sign_for_sign(body: str) -> None:
    src = src_of(body)
    assert literal_tokens(src) == [], [(t.text, t.type) for t in literal_tokens(src)]
    w = W(src)
    # the edition line is written as an empty line (76.16, rule 4); the rest sign for sign
    assert lines(w.text)[0] == ""
    assert lines(w.text)[1:] == lines(src)[1:], w.text


# --- B. `where` in a comprehension ---------------------------------------------------------------

LINK = types.SimpleNamespace
B_EXTRA = {
    "xs": [1, 2, 3, 4, 5, 6],
    "ys": [2, 3, 4],
    "rows": [[0, 1, 2], [], [3, 0]],
    "pairs": {"a": 1, "b": 0, "c": 3},
    "links": [LINK(name="a", speed=U.Rate(10, "Mbps")), LINK(name="b", speed=U.Rate(100, "Mbps")),
              LINK(name="c", speed=U.Rate(1, "Gbps"))],
}

B_CASES = [
    ("list", "v = [x for x in xs where x > 2]", "v = [x for x in xs if x > 2]"),
    ("set", "v = {x % 3 for x in xs where x > 1}", "v = {x % 3 for x in xs if x > 1}"),
    ("dict", "v = {k: n for k, n in pairs.items() where n}", "v = {k: n for k, n in pairs.items() if n}"),
    ("sum_generator", "v = sum(x for x in xs where x % 2)", "v = sum(x for x in xs if x % 2)"),
    ("any_generator", "v = any(x > 5 for x in xs where x != 6)", "v = any(x > 5 for x in xs if x != 6)"),
    ("generator_in_brackets", "v = list((x for x in xs where x < 3))", "v = list((x for x in xs if x < 3))"),
    ("two_for_each_where", "v = [(a, b) for a in xs where a > 3 for b in ys where b != a]",
     "v = [(a, b) for a in xs if a > 3 for b in ys if b != a]"),
    ("where_then_if", "v = [x for x in xs where x > 1 if x < 5]", "v = [x for x in xs if x > 1 if x < 5]"),
    ("if_then_where", "v = [x for x in xs if x > 1 where x < 5]", "v = [x for x in xs if x > 1 if x < 5]"),
    ("two_where", "v = [x for x in xs where x > 1 where x < 5]", "v = [x for x in xs if x > 1 if x < 5]"),
    ("literal_in_condition", "v = [d.name for d in links where d.speed > 20Mbps]",
     "v = [d.name for d in links if d.speed > Rate(20, 'Mbps')]"),
    ("after_closing_bracket", "v = [x for x in list(xs) where x > 4]", "v = [x for x in list(xs) if x > 4]"),
    ("after_a_text", 'v = [c for c in "abc" where c != "b"]', 'v = [c for c in "abc" if c != "b"]'),
    ("after_a_number", "v = [i for i in range(5) where i]", "v = [i for i in range(5) if i]"),
    ("after_a_literal", "v = [r for r in [1s, 2s] where r > 1s]",
     "v = [r for r in [Duration(1, 's'), Duration(2, 's')] if r > Duration(1, 's')]"),
    ("multiline_where_opens_a_line", "v = [x\n     for x in xs\n     where x > 2]",
     "v = [x\n     for x in xs\n     if x > 2]"),
    ("nested", "v = [[y for y in r where y] for r in rows where r]",
     "v = [[y for y in r if y] for r in rows if r]"),
    ("in_fstring_braces", 'v = f"{[x for x in xs where x > 4]}"', 'v = f"{[x for x in xs if x > 4]}"'),
]


@pytest.mark.parametrize("case", B_CASES, ids=[c[0] for c in B_CASES])
def test_b_where_means_if(case) -> None:
    _, body, hand = case
    w = W(src_of(body))
    got = outcome(w.text, B_EXTRA, "v")
    want = outcome(hand_of(hand), B_EXTRA, "v")
    assert want[0] == "ok", want
    assert got == want, (w.text, got, want)


def test_b_where_in_the_header_of_a_for_where_statement() -> None:
    src = EDITION + (
        "class A:\n"
        "    @staticmethod\n"
        "    def main(args: list[str]) -> None:\n"
        "        for a in [x for x in xs where x > 1] where a < 5:\n"
        "            out.append(a)\n"
    )
    w = W(src)
    ns = base_ns()
    ns.update(B_EXTRA)
    ns["out"] = []
    exec(compile(w.text, "<t>", "exec"), ns)
    ns["A"].main([])
    assert ns["out"] == [2, 3, 4], w.text


# `where` as a plain name: sign for sign, and it runs as Python (B.2).

class _Where:
    x = 7

    def __iter__(self):
        return iter([1, 2])

    def __call__(self, v):
        return v > 1

    def __bool__(self):
        return True


PLAIN_WHERE = [
    "v = [x for x in where]",
    "v = [where for where in xs]",
    "v = [x for x in xs if where]",
    "v = [x for x in xs if where(x)]",
    "where = 3",
    "v = fn(where)",
    "v = dd[where]",
    "v = where.x",
    "v = where",
    "v = [where.x for x in xs]",
    "v = {where: 1 for _ in xs}",
    "v = [x for x in xs if x if where]",
]


@pytest.mark.parametrize("body", PLAIN_WHERE)
def test_b_where_as_a_plain_name(body: str) -> None:
    src = src_of(body)
    w = W(src)
    assert lines(w.text)[1:] == lines(src)[1:], w.text
    wh = _Where()
    ns = base_ns()
    ns.update({"where": wh, "xs": [1, 2, 3], "fn": lambda v: v, "dd": {wh: 9}})
    exec(compile(w.text, "<t>", "exec"), ns)


@pytest.mark.parametrize("body,line", [
    ("v = [x for x in xs where x > 2]", 3),
    ("v = [x\n     for x in xs\n     where x > 2]", 5),
])
def test_b_map_of_the_written_word(body: str, line: int) -> None:
    src = src_of(body)
    w = W(src)
    s_line = lines(src)[line - 1]
    col = s_line.index("where")
    w_line = lines(w.text)[line - 1]
    assert w_line[:col] == s_line[:col], w_line
    assert P(w, line, col) == (line, col, line, col + 5), w_line


def test_b_parallel_in_a_comprehension_is_refused_by_parse_or_check(checks) -> None:
    # B.3. Found in parse, or else in the check (program "parallel_comprehension" of part C).
    src = in_main("xs: list[int] = [1, 2, 3]\nys: list[int] = [x for x in xs parallel 4]\n")
    line = 6
    from_parse = [m for m in parse(src).errors if getattr(m, "level", "error") == "error" and m.line == line]
    r, found = checks["parallel_comprehension"]
    from_check = [f for f in found if f["level"] == "error" and f["line"] == line]
    assert from_parse or from_check, (r.stdout, r.stderr)
    assert r.returncode == 1, (r.stdout, r.stderr)


# --- C. a name read after a parallel loop --------------------------------------------------------

TOP_BOX = """\
class Box:
    def __init__(self) -> None:
        self.n: int = 0
"""

# name -> (body of main, top). `# W name` marks the line where a warning for that name is due.
C_PROGRAMS: dict[str, tuple[str, str]] = {
    "assigned": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            qval = dq * 2
        print(qval)  # W qval
        """, ""),
    "annotated": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            qann: int = dq * 2
        print(qann)  # W qann
        """, ""),
    "loop_name": ("""\
        xs: list[int] = [1, 2, 3]
        for qloop in xs parallel 2:
            print(qloop)
        print(qloop)  # W qloop
        """, ""),
    "inner_for": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            for qinner in range(dq):
                pass
        print(qinner)  # W qinner
        """, ""),
    "with_as": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            with contextlib.nullcontext(dq) as qwith:
                pass
        print(qwith)  # W qwith
        """, "import contextlib\n"),
    "walrus": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            if (qwal := dq * 2) > 0:
                pass
        print(qwal)  # W qwal
        """, ""),
    "before_and_in_block": ("""\
        xs: list[int] = [1, 2, 3]
        qold: int = 0
        for dq in xs parallel 2:
            qold = dq
        print(qold)  # W qold
        """, ""),
    "read_three_times": ("""\
        xs: list[int] = [1, 2, 3]
        qthree: int = 0
        for dq in xs parallel 2:
            qthree = dq
        print(qthree)  # W qthree
        print(qthree)
        print(qthree + 1)
        """, ""),
    "two_names": ("""\
        xs: list[int] = [1, 2, 3]
        qa: int = 0
        qb: int = 0
        for dq in xs parallel 2:
            qa = dq
            qb = dq + 1
        print(qb)  # W qb
        print(qa)  # W qa
        """, ""),
    "where_and_parallel": ("""\
        xs: list[int] = [1, 2, 3]
        qwp: int = 0
        for dq in xs where dq > 1 parallel 2:
            qwp = dq
        print(qwp)  # W qwp
        """, ""),
    "later_parallel_header": ("""\
        xs: list[int] = [1, 2, 3]
        qhead: int = 0
        for dq in xs parallel 2:
            qhead = dq
        for e in [qhead] parallel 2:  # W qhead
            print(e)
        """, ""),
    "two_loops_read_after": ("""\
        xs: list[int] = [1, 2, 3]
        qtwin: int = 0
        for dq in xs parallel 2:
            qtwin = dq
        for e in xs parallel 2:
            qtwin = e
        print(qtwin)  # W qtwin
        """, ""),
    # no warning
    "list_from_outside": ("""\
        xs: list[int] = [1, 2, 3]
        qlist: list[int] = []
        for dq in xs parallel 2:
            qlist.append(dq)
        print(sorted(qlist))
        """, ""),
    "field_from_outside": ("""\
        xs: list[int] = [1, 2, 3]
        box: Box = Box()
        for dq in xs parallel 2:
            box.n = dq
        print(box.n)
        """, TOP_BOX),
    "new_value_after_loop": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            qnew = dq
        qnew = 5
        print(qnew)
        """, ""),
    "never_read_after": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            qnever = dq
            print(qnever)
        print("done")
        """, ""),
    "block_only_reads": ("""\
        xs: list[int] = [1, 2, 3]
        qbase: int = 10
        for dq in xs parallel 2:
            print(dq + qbase)
        print(qbase)
        """, ""),
    "plain_for": ("""\
        xs: list[int] = [1, 2, 3]
        qplain: int = 0
        for dq in xs:
            qplain = dq
        print(qplain)
        print(dq)
        """, ""),
    "for_where_no_parallel": ("""\
        xs: list[int] = [1, 2, 3]
        qfw: int = 0
        for dq in xs where dq > 1:
            qfw = dq
        print(qfw)
        """, ""),
    "two_loops_same_name_no_read": ("""\
        xs: list[int] = [1, 2, 3]
        for dq in xs parallel 2:
            qtwo = dq
            print(qtwo)
        for dq in xs parallel 2:
            qtwo = dq + 1
            print(qtwo)
        print("done")
        """, ""),
    "nonlocal_in_block": ("""\
        xs: list[int] = [1, 2, 3]
        qnl: int = 0
        def inner() -> None:
            for dq in xs parallel 2:
                nonlocal qnl
                qnl = dq
            print(qnl)
        inner()
        """, ""),
    # parts A and B through the whole check, and B.3
    "a_and_b_through_check": ("""\
        xs: list[int] = [1, 2, 3]
        big: list[int] = [x for x in xs where x > 1]
        print(f"{20Mbps} {big} {ip"2001:db8::1"}")
        """, ""),
    "parallel_comprehension": ("""\
        xs: list[int] = [1, 2, 3]
        ys: list[int] = [x for x in xs parallel 4]
        """, ""),
}

NO_WARNING = ["list_from_outside", "field_from_outside", "new_value_after_loop", "never_read_after",
              "block_only_reads", "plain_for", "for_where_no_parallel", "two_loops_same_name_no_read",
              "nonlocal_in_block", "a_and_b_through_check"]
# programs that run today (each name has a value before the loop): they must keep exit code 0 (C.5)
RUNS_TODAY = ["before_and_in_block", "read_three_times", "two_names", "where_and_parallel",
              "later_parallel_header", "two_loops_read_after"]


def program(name: str) -> str:
    body, top = C_PROGRAMS[name]
    return in_main(body, top)


def due(text: str) -> list[tuple[int, str]]:
    """(line, name) of each `# W name` mark."""
    return [(i, m[1]) for i, l in enumerate(lines(text), 1) if (m := re.search(r"# W (\w+)", l))]


def bogo(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
    env.update({"PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"})
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


@pytest.fixture(scope="module")
def checks(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """`bogo check --json` on every program of C_PROGRAMS, each in its own folder."""
    root = tmp_path_factory.mktemp("part5")

    def one(name: str):
        folder = root / name
        folder.mkdir()
        (folder / "main.bogo").write_text(program(name), encoding="utf-8")
        r = bogo(folder, "check", "--json", "main.bogo")
        found = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
        return name, (r, found)

    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(one, C_PROGRAMS))


def shown(r, found) -> str:
    return f"exit {r.returncode}\n{r.stdout}{r.stderr}"


def names(message: str, name: str) -> bool:
    return re.search(rf"\b{re.escape(name)}\b", message) is not None


WARN_CASES = [n for n in C_PROGRAMS if due(program(n))]


@pytest.mark.parametrize("name", WARN_CASES)
def test_c_warning_at_the_first_reading(name: str, checks: dict) -> None:
    r, found = checks[name]
    warnings = [f for f in found if f["level"] == "warning"]
    for line, var in due(program(name)):
        mine = [f for f in warnings if names(f["message"], var)]
        assert mine, f"no warning naming {var}\n{shown(r, found)}"
        assert Path(mine[0]["file"]).name == "main.bogo"
        if name == "two_loops_read_after":
            # one warning or two (one per loop): the contract does not settle it, see the report
            assert {f["line"] for f in mine} == {line}, shown(r, found)
        else:
            # one warning for each such name and loop, at its first reading
            assert [f["line"] for f in mine] == [line], shown(r, found)


@pytest.mark.parametrize("name", RUNS_TODAY)
def test_c_a_program_that_runs_today_passes_the_check(name: str, checks: dict) -> None:
    # C.5 and 10.2: a warning does not stop anything; the exit code is that of no error, 0.
    r, found = checks[name]
    assert r.returncode == 0, shown(r, found)
    assert not [f for f in found if f["level"] == "error"], shown(r, found)


@pytest.mark.parametrize("name", NO_WARNING)
def test_c_no_warning(name: str, checks: dict) -> None:
    r, found = checks[name]
    assert r.returncode == 0, shown(r, found)
    assert not [f for f in found if f["level"] in ("warning", "error")], shown(r, found)


def test_c_the_warning_does_not_stop_the_run(tmp_path: Path) -> None:
    # C.1: after the loop the name is as it was before the loop. C.5: the program keeps running.
    body = """\
        xs: list[int] = [1, 2, 3]
        qold: int = 0
        for dq in xs parallel 2:
            qold = dq
        print("after", qold)
        """
    (tmp_path / "main.bogo").write_text(in_main(body), encoding="utf-8")
    empty = tmp_path / "nothing-saved"
    empty.mkdir()
    r = bogo(tmp_path, "run", "--replay", str(empty), "--dry", "main.bogo")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == ["after 0"], r.stdout + r.stderr
