"""Independent tests of part 3 of the parser: the writer and the map (DESIGN.md 76.5, 76.6,
76.13, 76.15, 76.16).

Written from the contract and from the language reference (sections 2, 3, 4, 5 and 8) before
the code of the writer was read. The helper form of a statement of section 8 is not fixed by
the contract ("as today"), so no test here asserts the written text of a statement. What is
asserted: the lines kept one for one, plain Python sign for sign, literals by their meaning
and by the text around them, the edition line, the copied expressions of a header, the device
lines, and the answers of the map.

Every source text of this file is kept in SOURCES, and one checker (the last test) runs the
rules that hold for all of them: the same count of lines, `ast.parse` of the written text for
a valid program, and `place` at every line and column.
"""

from __future__ import annotations

import ast
import io
import re
import textwrap
import tokenize

import pytest

from bogolang import net, units, writer
from bogolang.parser import parse
from bogolang.tree import DeviceLine, Statement, walk

write = writer.write

SOURCES: list[tuple[str, bool]] = []  # (source, valid)


def V(text: str) -> str:
    """Keep a valid source for the checker, and give it back."""
    SOURCES.append((text, True))
    return text


def X(text: str) -> str:
    """Keep a source with a mistake for the checker, and give it back."""
    SOURCES.append((text, False))
    return text


EDITION = "edition 2027\n"
HEAD = EDITION + "class A:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"


def M(body: str, keep=V) -> str:
    """A program with `body` in its main method, 8 columns in. Body line k is file line k + 4."""
    return keep(HEAD + textwrap.indent(body.strip("\n") + "\n", " " * 8))


def C(body: str, keep=V) -> str:
    """A program with `body` in the body of class A, 4 columns in. Body line k is file line k + 2."""
    return keep(EDITION + "class A:\n" + textwrap.indent(body.strip("\n") + "\n", " " * 4))


def lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").split("\n")


def W(src: str):
    return write(parse(src))


def P(w, line: int, col: int) -> tuple[int, int, int, int]:
    p = w.place(line, col)
    return (p.line, p.col, p.end_line, p.end_col)


def namespace() -> dict:
    ns: dict = {}
    for mod in (net, units):
        for k in mod.__all__:
            ns[k] = getattr(mod, k)
    return ns


# Rule 2 of the text: plain Python sign for sign ----------------------------------------------

PLAIN = [
    "x = 1\n",
    "class Box:\n    def __init__(self, n: int) -> None:\n        self.n = n\n\n    def size(self) -> int:\n        return self.n * 2\n",
    "squares = [i * i for i in range(10) if i % 2]\nd = {k: v for k, v in zip('ab', 'cd')}\ns = {x for x in 'abc'}\ng = (y for y in range(3))\n",
    "cfg = {\n    'a': 1,\n    \"b\": [1, 2, 3],\n}\n",
    "f = lambda a, *b, c=1, **d: (a, b, c, d)\n",
    "match cmd:\n    case [\"go\", direction]:\n        pass\n    case {\"k\": v} if v > 1:\n        pass\n    case Point(x=0) | None:\n        pass\n    case _:\n        pass\n",
    "@other.attr(1, k=2)\n@decorate\ndef f():\n    pass\n",
    "async def fetch(u):\n    async with s as c:\n        async for r in c:\n            await r\n",
    'doc = """first line\n  second line with 192.0.2.1 and 20Mbps\nlast"""\n',
    "# top comment\nx = 1  # trailing 192.0.2.1\n    # odd indented comment\n",
    "x = 1\t# tab before comment\ny =\t2\n",
    "x = 1   \ny = 2\t\n",
    "total = 1 + \\\n    2 + \\\n    3\n",
    "\n\nx = 1\n",
    "x = 1\n\n\n\ny = 2\n",
    "x = 1\n\n\n",
    "x = 1",
    "x = 1\n\x0cy = 2\n",
    "caf\u00e9 = '\u00e9'  # \u00fc\nna\u00efve = \"\u65e5\u672c\u8a9e\"\n",
    's = f"{x} and {y!r} and {z:>10} and {w:{width}.{prec}f}"\n',
    's = f"{{literal}} {x} {{{y}}}"\n',
    "s = f\"{f'{x}'} and {f'{{y}}'}\"\n",
    's = f"{x=}"\n',
    't1 = t"hello {name}"\nt2 = t"{{a}} {b!r:>4}"\n',
    "s = rb'raw\\d' + b'x' + r'\\n' + u'y'\n",
    "every = 3\nwatch(x)\nretry(3)\nchange = {'on': 1}\nwait = only = rule = on = alert = None\n",
    "for x in items:\n    if x:\n        continue\n    elif not x:\n        break\n    else:\n        pass\nelse:\n    pass\n",
    "while True:\n    try:\n        pass\n    except* ValueError as e:\n        raise\n    finally:\n        pass\n",
    "with open('a') as f, open('b') as g:\n    pass\n",
    "x = 0x1F + 0o17 + 0b101 + 2.5e3 + 3j + 1_000 + 1.5\n",
    "a = b if c else d\nx = y[1:2, ::3]\nz = -w ** 2\nq = not a and b or c\n",
    "type Pair = tuple[int, int]\ndef g[T](x: T) -> T:\n    return x\n",
    "x: int = 1\ny: list[str]\n",
    "if a: b = 1\nelse: b = 2\n",
    "import os, sys\nfrom a.b import (c,\n    d)\n",
    "x = [\n    1,\n    -2,\n]\n",
    "global_name = 1; other = 2\n",
    "print('one', end='')  ;print('two')\n",
    "def f(a, /, b, *, c):\n    return a\n",
    "x = 'it''s'\n",
    'x = f"""\n{{a}}\n{y}\n"""\n',
    "if x:\n\ty = 1\n\tz = 2\n",
    "x = 1 if y else -2\nassert x, 'msg'\ndel x\n",
    "x = ...\ny = None\nprint(*a, **k)\nx = a @ b\n",
    "x = 'text with # hash'  # real comment\n",
    "s = '192.0.2.1' + \"20Mbps\"  # 00:1a:2b:3c:4d:5e\n",
    "s = f\"{d['k']} 192.0.2.1 {n:>{w}}\"\n",
    "def f():\n    \"\"\"Doc\n    over lines.\n    \"\"\"\n    return (\n        1,\n    )\n",
]
for _p in PLAIN:
    V(_p)


def test_windows_line_ends_become_plain() -> None:
    src = V("x = 1\r\nif x:\r\n    y = [1,\r\n         2]\r\n")
    assert W(src).text == src.replace("\r\n", "\n")


def test_a_class_form_program_of_plain_python() -> None:
    src = V(EDITION + "class Hello:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
            "        names = [a.upper() for a in args]  # loud\n"
            "        print(f\"{len(names)} names\", *names, sep='\\t')\n")
    w = W(src)
    assert lines(w.text)[0] == ""
    assert lines(w.text)[1:] == lines(src)[1:]


# Rule 4: the edition line -----------------------------------------------------------------------


def test_edition_line_written_empty() -> None:
    src = V(EDITION + "class A:\n    pass\n")
    out = lines(W(src).text)
    assert out[0] == ""
    assert out[1:] == lines(src)[1:]


def test_edition_after_blank_and_comment_lines() -> None:
    src = V("\n# about this file\nedition 2027\n\n\nclass A:\n    pass\n")
    out = lines(W(src).text)
    assert out[2] == ""
    assert out[:2] == ["", "# about this file"]
    assert out[3:] == lines(src)[3:]


# Rule 3: literals, by meaning, and the text around them sign for sign ----------------------------

IP, Net, IfAddr, MAC, Intf, VlanSet = net.IP, net.Net, net.IfAddr, net.MAC, net.Intf, net.VlanSet
U = units

LITS = [
    ("192.0.2.1", IP("192.0.2.1")),
    ("192.0.2.0/24", Net("192.0.2.0/24")),
    ("192.0.2.10/24", IfAddr("192.0.2.10/24")),
    ("0.0.0.0/0", Net("0.0.0.0/0")),
    ("255.255.255.255", IP("255.255.255.255")),
    ("00:1a:2b:3c:4d:5e", MAC("00:1a:2b:3c:4d:5e")),
    ("AA:BB:CC:DD:EE:FF", MAC("AA:BB:CC:DD:EE:FF")),
    ("20Mbps", U.Rate(20, "Mbps")),
    ("1.5Gbps", U.Rate(1.5, "Gbps")),
    ("64kbps", U.Rate(64, "kbps")),
    ("9600bps", U.Rate(9600, "bps")),
    ("250ms", U.Duration(250, "ms")),
    ("1.5s", U.Duration(1.5, "s")),
    ("2min", U.Duration(2, "min")),
    ("3h", U.Duration(3, "h")),
    ("1d", U.Duration(1, "d")),
    ("10km", U.Distance(10, "km")),
    ("5m", U.Distance(5, "m")),
    ("3ft", U.Distance(3, "ft")),
    ("2mi", U.Distance(2, "mi")),
    ("-18.5dBm", U.Power(-18.5, "dBm")),
    ("3dBW", U.Power(3, "dBW")),
    ("10mW", U.Power(10, "mW")),
    ("2W", U.Power(2, "W")),
    ("3dB", U.Gain(3, "dB")),
    ("24dBi", U.Gain(24, "dBi")),
    ("50Hz", U.Frequency(50, "Hz")),
    ("100kHz", U.Frequency(100, "kHz")),
    ("10MHz", U.Frequency(10, "MHz")),
    ("2.4GHz", U.Frequency(2.4, "GHz")),
    ("1550nm", U.Wavelength(1550, "nm")),
    ("10B", U.Size(10, "B")),
    ("4kB", U.Size(4, "kB")),
    ("2MB", U.Size(2, "MB")),
    ("1.5GB", U.Size(1.5, "GB")),
    ("1KiB", U.Size(1, "KiB")),
    ("512MiB", U.Size(512, "MiB")),
    ("1GiB", U.Size(1, "GiB")),
    ("5pct", U.Percent(5, "pct")),
    ("2erl", U.Traffic(2, "erl")),
    ("1000pps", U.PacketRate(1000, "pps")),
    ('ip"192.0.2.1"', IP("192.0.2.1")),
    ('ip"2001:db8::1"', IP("2001:db8::1")),
    ('ip"2001:db8::/32"', Net("2001:db8::/32")),
    ("ip'192.0.2.0/24'", Net("192.0.2.0/24")),
    ('mac"001a.2b3c.4d5e"', MAC("001a.2b3c.4d5e")),
    ('intf"Gi0/1"', Intf("Gi0/1")),
    ('vlan"10,20-30"', VlanSet("10,20-30")),
    ('time"04:00"', U.ClockTime("04:00")),
    ("-3dB", U.Gain(-3, "dB")),
    ("- 3dB", U.Gain(-3, "dB")),  # 76.13 ruling 1
    ("[1s, -3dB]", [U.Duration(1, "s"), U.Gain(-3, "dB")]),
    ("[192.0.2.1,192.0.2.2]", [IP("192.0.2.1"), IP("192.0.2.2")]),
    ("list((192.0.2.1,))", [IP("192.0.2.1")]),
    ("dict(k=20Mbps)", {"k": U.Rate(20, "Mbps")}),
    ("{'k': -2dB}", {"k": U.Gain(-2, "dB")}),
    ("(192.0.2.1, 20Mbps)", (IP("192.0.2.1"), U.Rate(20, "Mbps"))),
    ('("192.0.2.1", 192.0.2.2)', ("192.0.2.1", IP("192.0.2.2"))),
    ("('20Mbps', 20Mbps)  # 20Mbps", ("20Mbps", U.Rate(20, "Mbps"))),
    ("192.0.2.1  # was 192.0.2.2", IP("192.0.2.1")),
    ("(20Mbps)", U.Rate(20, "Mbps")),
    ("1.5s if True else 2s", U.Duration(1.5, "s")),
    ("[\n    192.0.2.1,\n    -3dB,\n]", [IP("192.0.2.1"), U.Gain(-3, "dB")]),
    ("(1s,\n -2dBm)", (U.Duration(1, "s"), U.Power(-2, "dBm"))),
]


def lit_src(expr: str) -> str:
    first, *rest = expr.split("\n")
    body = "    v = " + first + "".join("\n    " + r for r in rest)
    return EDITION + "class A:\n" + body + "\n"


# The literal programs are not in SOURCES: their test runs the checker on them itself.


def same(a: object, b: object) -> bool:
    if isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(b, dict):
        return type(a) is dict and a.keys() == b.keys() and all(same(a[k], b[k]) for k in b)
    return type(a) is type(b) and a == b


def expected_lines(src: str) -> tuple[list[str], list[tuple[int, int, int, object]]]:
    """The source lines with each literal replaced by its `python`, and for each literal the
    written line, the written start, the written end and the token."""
    f = parse(src)
    out = lines(src)
    if src.startswith(EDITION):
        out[0] = ""  # rule 4
    spots: list[tuple[int, int, int, object]] = []
    by_line: dict[int, list] = {}
    for t in f.tokens:
        if t.kind == "literal":
            by_line.setdefault(t.line, []).append(t)
    for n, toks in by_line.items():
        s = out[n - 1]
        new, shift = s, 0
        for t in sorted(toks, key=lambda t: t.col):
            a, b = t.col + shift, t.end_col + shift
            new = new[:a] + t.python + new[b:]
            spots.append((n, a, a + len(t.python), t))
            shift += len(t.python) - (t.end_col - t.col)
        out[n - 1] = new
    return out, spots


@pytest.mark.parametrize("expr,value", LITS, ids=[e for e, _ in LITS])
def test_literal_meaning_text_and_map(expr: str, value: object) -> None:
    src = lit_src(expr)
    f = parse(src)
    assert any(t.kind == "literal" for t in f.tokens), "the case holds no literal"
    w = write(f)
    # the meaning
    ns = namespace()
    exec(compile(w.text, "<written>", "exec"), ns)
    assert same(ns["A"].v, value), (ns["A"].v, value)
    # everything that is not the literal is unchanged, sign for sign (rules 2 and 3)
    want, spots = expected_lines(src)
    assert lines(w.text) == want
    check_all(src, True)
    # the map, rule 2: every column of what a literal was written as gives the whole literal
    for n, a, b, t in spots:
        for c in range(a, b):
            assert P(w, n, c) == (t.line, t.col, t.end_line, t.end_col), (n, c)


def test_minus_at_line_start_in_brackets_is_a_subtraction() -> None:
    # 76.12, the first difference allowed: line ends inside brackets are passed over
    src = V(EDITION + "class A:\n    v = (a\n         -3dB)\n")
    ns = namespace()
    ns["a"] = U.Gain(10, "dB")
    exec(compile(W(src).text, "<written>", "exec"), ns)
    assert same(ns["A"].v, U.Gain(7, "dB"))


def test_minus_after_a_line_continuation_is_a_subtraction() -> None:
    # 76.13: a minus after a line continuation is decided by the token before it
    src = V(EDITION + "class A:\n    v = a \\\n        -3dB\n")
    ns = namespace()
    ns["a"] = U.Gain(10, "dB")
    exec(compile(W(src).text, "<written>", "exec"), ns)
    assert same(ns["A"].v, U.Gain(7, "dB"))


def test_minus_after_a_value_on_the_same_line() -> None:
    src = V(EDITION + "class A:\n    v = a -3dB\n    w = a - 3dB\n")
    ns = namespace()
    ns["a"] = U.Gain(10, "dB")
    exec(compile(W(src).text, "<written>", "exec"), ns)
    assert same(ns["A"].v, U.Gain(7, "dB"))
    assert same(ns["A"].w, U.Gain(7, "dB"))


@pytest.mark.parametrize("word", ["None", "True", "False", "..."])
def test_minus_after_a_value_word_is_no_sign(word: str) -> None:
    # 76.13 ruling 5
    src = V(EDITION + f"class A:\n    v = [{word} -1dB]\n")
    w = W(src)
    assert len(lines(w.text)) == len(lines(src))
    assert "Gain(-1" not in w.text
    assert "Gain(" in w.text


def test_capital_prefix_leaves_the_text_alone() -> None:
    # 76.13: IP"..." is refused; the text inside is not rewritten
    src = X(EDITION + 'class A:\n    v = IP"192.0.2.1"\n')
    out = lines(W(src).text)
    assert '"192.0.2.1"' in out[2]
    assert 'IP("192.0.2.1")' not in out[2]


def test_a_literal_in_the_braces_of_an_fstring() -> None:
    # 76.16 rule 9 kept them off "until part 5"; 76.21 A.1 reads them: the literal is written as
    # its constructor inside the braces, and the rest of the line is as it was.
    src = X(EDITION + 'class A:\n    v = f"{ 20Mbps } at {x}"\n')
    out = lines(W(src).text)
    assert len(out) == len(lines(src))
    assert out[2].count("Rate(") == 1 and "20Mbps" not in out[2]
    assert out[2].endswith(' at {x}"')


# Statements of section 8 -------------------------------------------------------------------------

# (id, source, statement word, copied expressions that must appear on their own written line)
STMTS: list[tuple[str, str, str, list[str]]] = []


def ST(id_: str, src: str, word: str, copies: list[str]) -> None:
    STMTS.append((id_, src, word, copies))


MK = 'print("body-marker")'

ST("for_where", M('for dev in fleet_items where dev.role != "server":\n    ' + MK), "for",
   ["fleet_items", 'dev.role != "server"'])
ST("for_parallel", M("for dev in fleet_items parallel 4:\n    " + MK), "for", ["fleet_items"])
ST("for_where_parallel", M("for dev in fleet_items where dev.up parallel 8:\n    " + MK), "for",
   ["fleet_items", "dev.up"])
ST("for_parallel_expr", M("for dev in fleet_items parallel width_n:\n    " + MK), "for", ["fleet_items"])
ST("for_tuple_target", M('for name, dev in pairs_list where name.startswith("core"):\n    ' + MK),
   "for", ["pairs_list", 'name.startswith("core")'])
ST("for_where_else", M("for dev in fleet_items where dev.up:\n    " + MK + '\nelse:\n    print("none")'),
   "for", ["fleet_items", "dev.up"])
ST("wait", M("wait until probe_ready(target_host) timeout 2min"), "wait", ["probe_ready(target_host)"])
ST("wait_every", M("wait until probe_ready(target_host) timeout 2min every 10s"), "wait",
   ["probe_ready(target_host)"])
ST("wait_names", M("wait until probe_ready(target_host) timeout limit_time every step_time"), "wait",
   ["probe_ready(target_host)"])
ST("retry", M("retry 3:\n    " + MK), "retry", [])
ST("retry_every", M("retry 3 every 5s:\n    " + MK), "retry", [])
ST("retry_names", M("retry attempts_count every pause_time:\n    " + MK), "retry", [])
ST("every", M("every 1min:\n    " + MK), "every", [])
ST("every_name", M("every period_time:\n    " + MK), "every", [])
ST("only_utc", M('only between time"22:00" and time"04:00" UTC:\n    ' + MK), "only", [])
ST("only_zone_text", M('only between time"22:00" and time"04:00" "Europe/Paris":\n    ' + MK), "only", [])
ST("only_wat", M('only between time"06:00" and time"18:00" WAT:\n    ' + MK), "only", [])
ST("watch", M("watch link_load(core_dev) every 5s"), "watch", ["link_load(core_dev)"])
ST("watch_for", M("watch link_load(core_dev) every 5s for 1min"), "watch", ["link_load(core_dev)"])
ST("alert", M("every 1min:\n    alert when loss_now() > limit_val for 3min:\n        " + MK), "alert",
   ["loss_now() > limit_val"])
ST("alert_per_as", M("every 1min:\n    for d in fleet_items:\n        alert when d.loss > 5pct for 3min per d.name as event_a:\n"
                     "            print(event_a.raised)\n            " + MK), "alert", [])
ST("alert_as", M("every 1min:\n    alert when loss_now() > limit_val for 3min as event_a:\n        " + MK), "alert",
   ["loss_now() > limit_val"])
CHANGE_BASIC = M('change on edge_dev:\n    apply:\n        vlan 30\n         name users\n    rollback:\n'
                 '        no vlan 30\n    verify:\n        "30" in show("vlan brief").text')
ST("change", CHANGE_BASIC, "change", ["edge_dev"])
ST("change_revert", M("change on edge_dev revert_after 10min:\n    apply:\n        vlan 30\n    rollback:\n"
                      "        no vlan 30\n    verify:\n        edge_dev.up"), "change", ["edge_dev"])
ST("change_no_verify", M("change on edge_dev:\n    apply:\n        vlan 30\n    rollback:\n        no vlan 30"),
   "change", ["edge_dev"])
ST("change_index", M("change on fleet_items[0]:\n    apply:\n        vlan 30\n    rollback:\n        no vlan 30"),
   "change", ["fleet_items[0]"])
CHANGE_BRACES = M("change on edge_dev:\n    apply:\n        vlan 30\n         name users-{len(args)}\n"
                  "        banner motd {{ welcome }}\n        description {{x}} {edge_dev.name}\n"
                  "    rollback:\n        no vlan 30")
ST("change_braces", CHANGE_BRACES, "change", ["edge_dev"])
CHANGE_ODD = M("change on edge_dev:\n    apply:\n        description it's a \"quoted\" \\ back ( open [\n"
               "        ip access-list extended ACL-1\n         permit tcp any any eq 22 ! note # hash\n\n"
               "        end'''\n    rollback:\n        no ip access-list extended ACL-1\n    verify:\n"
               "        edge_dev.up")
ST("change_odd_text", CHANGE_ODD, "change", ["edge_dev"])
ST("change_in_only", M('only between time"22:00" and time"04:00" UTC:\n    change on edge_dev:\n        apply:\n'
                       "            vlan 30\n        rollback:\n            no vlan 30\n    " + MK), "change", ["edge_dev"])
ST("change_section_comment", M("change on edge_dev:\n    apply:  # note\n        vlan 30\n    rollback:\n"
                               "        no vlan 30"), "change", ["edge_dev"])
ST("rule", C('rule "no telnet" for d:\n    not config.has("transport input telnet")'), "rule", [])
ST("rule_where", C('rule "no telnet" for d where d.role != "server":\n    not config.has("telnet")\n'
                   '    config.has("ssh")'), "rule", ['d.role != "server"'])
ST("rule_in_method", M('rule "up" for dev:\n    dev.up'), "rule", [])
ST("on_syslog", C('devices: list[Device] = []\n\non syslog port 5514 from devices matching "UPDOWN" as e:\n'
                  "    print(e.message)\n    " + MK), "on", [])
ST("on_trap", C('devices: list[Device] = []\non trap from devices matching "1.3.6.1.6.3.1.1.5" as t:\n    ' + MK),
   "on", [])
ST("on_netflow", C("devices: list[Device] = []\non netflow port 2055 from devices as f:\n    " + MK), "on", [])
ST("on_address", C("devices: list[Device] = []\non syslog address 192.0.2.1 from devices as e:\n    " + MK), "on", [])
ST("on_plain", C("devices: list[Device] = []\non syslog from devices:\n    " + MK), "on", [])
# headers continued over lines (76.15, the difference allowed): each copied token on its own line
ST("ml_wait2", M("wait until probe_ready(\n    target_host) timeout 2min"), "wait", ["probe_ready(", "target_host)"])
ST("ml_wait3", M("wait until probe_ready(\n    target_host,\n    other_host) timeout 2min every 10s"), "wait",
   ["probe_ready(", "target_host,", "other_host)"])
ST("ml_for", M("for dev in fleet_items where (dev.up and\n        dev.fast):\n    " + MK), "for",
   ["fleet_items", "(dev.up and", "dev.fast)"])
ST("ml_change", M("change on fleet_items[\n        0]:\n    apply:\n        vlan 30\n    rollback:\n        no vlan 30"),
   "change", ["fleet_items["])
ST("ml_rule", C('rule "x" for dev where (dev.up and\n        dev.fast):\n    dev.ok'), "rule",
   ["(dev.up and", "dev.fast)"])
ST("ml_alert", M("every 1min:\n    alert when (loss_now() >\n            limit_val) for 3min:\n        " + MK), "alert",
   ["(loss_now() >", "limit_val)"])
ST("ml_watch", M("watch link_load(\n    core_dev) every 5s"), "watch", ["link_load(", "core_dev)"])
ST("ml_retry", M("retry (\n    attempts_count) every 5s:\n    " + MK), "retry", ["attempts_count"])
ST("ml_on", C("on syslog from (dev_a +\n        dev_b) as e:\n    " + MK), "on", ["(dev_a +", "dev_b)"])
# the eighth difference: a bracket after the word
ST("retry_bracket", M("retry (3) every 5s:\n    " + MK), "retry", [])
ST("every_bracket", M("every (5min):\n    " + MK), "every", [])

# the examples of the reference
REF_8 = V('''edition 2027


class Page:
    devices: list[Device] = [Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")]

    rule "no telnet on the vty lines" for d where d.role != "server":
        not config.has("transport input telnet")

    on syslog port 5514 from devices matching "UPDOWN" as e:
        print(e.received, e.device, e.message)

    @staticmethod
    def main(args: list[str]) -> None:
        for d in Page.devices where d.platform == "iosxe" parallel 4:
            print(d.name)
        wait until tcping(192.0.2.1, 22) timeout 2min every 10s
        retry 3 every 5s:
            print(ping(192.0.2.1, count=2))
        only between time"22:00" and time"04:00" UTC:
            change on Page.devices[0]:
                apply:
                    vlan 30
                     name users-{len(args)}
                rollback:
                    no vlan 30
                verify:
                    "30" in show("vlan brief").text
        every 1min:
            for d in Page.devices:
                r: PingResult = ping(d.ip, count=4)
                alert when r.loss > 5pct for 3min per d.name as a:
                    print(d.name, "raised" if a.raised else "cleared")
''')
REF_5 = V('''edition 2027
"""Says which hosts answer."""


class Page:
    hosts: list[IP] = [192.0.2.1, 192.0.2.10]

    @staticmethod
    def main(args: list[str]) -> None:
        for h in Page.hosts:
            print(h, tcping(h, 22))
''')
REF_4 = V('''edition 2027
class Page:
    core: IP = 192.0.2.1
    lan: Net = 192.0.2.0/24
    gw: IfAddr = 192.0.2.1/24
    link: Rate = 20Mbps
    low: Power = -18.5dBm
    v6: Net = ip"2001:db8::/32"
    both = (core in lan, gw.net == lan, link, low, v6.version, [1s, 250ms])
''')

SIDS = [s[0] for s in STMTS]


def header_lines(src: str, word: str) -> tuple[int, int, int]:
    """(first line, column of the word, last line) of the first header that opens with word."""
    out = lines(src)
    for i, s in enumerate(out):
        st = s.lstrip()
        if re.match(re.escape(word) + r"[ (]", st):
            depth = 0
            for j in range(i, len(out)):
                depth += sum(out[j].count(c) for c in "([{") - sum(out[j].count(c) for c in ")]}")
                if depth <= 0:
                    return i + 1, len(s) - len(st), j + 1
    raise AssertionError("no header " + word)


def code_end(s: str) -> str:
    """A line without its comment (no # in the texts of these headers)."""
    return s.split("#")[0].rstrip()


@pytest.mark.parametrize("id_,src,word,copies", STMTS, ids=SIDS)
def test_statement_copied_and_body(id_: str, src: str, word: str, copies: list[str]) -> None:
    """Rule 5: a copied expression of a header stands on the written line of its source line,
    with the same characters; the map gives its first token its own place (map rule 1). A plain
    Python line in the body comes back sign for sign at its line. (The count of lines and
    `ast.parse` of each of these sources are in the checker at the end.)"""
    w = W(src)
    out, srcl = lines(w.text), lines(src)
    first, _, last = header_lines(src, word)
    for text in copies:
        n = next(i for i in range(first, last + 1) if text in srcl[i - 1])
        assert text in out[n - 1], (text, out[n - 1])
        scol = srcl[n - 1].index(text)
        tok = re.match(r"\w+|\S", text).group()
        lead = len(text) - len(text.lstrip())
        want = (n, scol + lead, n, scol + lead + len(tok))
        found = [P(w, n, m.start() + lead) for m in re.finditer(re.escape(text), out[n - 1])]
        assert want in found, (text, want, found)
    if MK in src:
        n = next(i for i, s in enumerate(srcl) if "body-marker" in s)
        assert out[n] == srcl[n], "body line"


@pytest.mark.parametrize("id_,src,word,copies", STMTS, ids=SIDS)
def test_statement_header_map(id_: str, src: str, word: str, copies: list[str]) -> None:
    """Map rule 3: on the header line, some written column is no copied token (the statement is
    not Python), and it gives the header from its word to its colon."""
    w = W(src)
    first, wcol, last = header_lines(src, word)
    srcl = lines(src)
    end = code_end(srcl[last - 1])
    if end.endswith(":"):
        ends = {len(end) - 1, len(end)}
    else:
        ends = {len(end)}
    want = {(first, wcol, last, e) for e in ends}
    row = lines(w.text)[first - 1]
    got = {P(w, first, c) for c in range(len(row))}
    assert got & want, (want, sorted(got))


def test_header_of_three_lines_keeps_three_lines() -> None:
    src = [s for s in STMTS if s[0] == "ml_wait3"][0][1]
    out, srcl = lines(W(src).text), lines(src)
    assert len(out) == len(srcl)
    # the line after the header is not part of it, and the header lines are not empty
    assert all(out[i].strip() for i in range(4, 7))


DEVICE_SOURCES = [CHANGE_BASIC, CHANGE_BRACES, CHANGE_ODD, REF_8]


@pytest.mark.parametrize("src", DEVICE_SOURCES)
def test_device_lines_map_to_their_line(src: str) -> None:
    """Map rule 4: a device line answers with its piece or the whole device line: line N."""
    f = parse(src)
    w = write(f)
    out = lines(w.text)
    dl = [n.line for n in walk(f.body) if isinstance(n, DeviceLine)]
    assert dl
    for n in dl:
        for c in range(len(out[n - 1]) + 1):
            p = w.place(n, c)
            assert (p.line, p.end_line) == (n, n), (n, c)


def test_device_line_expression_and_braces() -> None:
    """Rule 6 of the text and 8.8.3: {expr} gives expr; {{ and }} give one brace."""
    out, srcl = lines(W(CHANGE_BRACES).text), lines(CHANGE_BRACES)
    n1 = next(i for i, s in enumerate(srcl) if "users-{len(args)}" in s)
    assert "len(args)" in out[n1]
    assert "users-" in out[n1]
    n2 = next(i for i, s in enumerate(srcl) if "banner motd" in s)
    assert "{ welcome }" in out[n2]
    assert "{{" not in out[n2] and "}}" not in out[n2]
    n3 = next(i for i, s in enumerate(srcl) if "description {{x}}" in s)
    assert "{x}" in out[n3] and "edge_dev.name" in out[n3]
    assert "{{" not in out[n3]


def test_device_line_text_keeps_its_words() -> None:
    out, srcl = lines(W(CHANGE_BASIC).text), lines(CHANGE_BASIC)
    for word in ("vlan 30", "name users", "no vlan 30"):
        n = next(i for i, s in enumerate(srcl) if s.strip() == word)
        assert word in out[n], (word, out[n])


def test_device_address_stays_text() -> None:
    # 8.8.3: an address in device text stays text
    src = M("change on edge_dev:\n    apply:\n        ip address 192.0.2.1 255.255.255.0\n"
            "    rollback:\n        no ip address 192.0.2.1 255.255.255.0")
    out = lines(W(src).text)
    assert "IP(" not in "\n".join(out[5:])
    assert "192.0.2.1 255.255.255.0" in out[6]


# The faults of today that are gone (76.9, 76.13, 76.15) --------------------------------------------


def test_change_inside_a_triple_quoted_text_is_left_alone() -> None:
    src = C('doc = """\nchange on edge_dev:\n    apply:\n        vlan 30\n    rollback:\n        no vlan 30\n"""')
    assert lines(W(src).text)[1:] == lines(src)[1:]


def test_rule_and_wait_inside_a_text_are_left_alone() -> None:
    src = C("doc = '''\nrule \"x\" for d:\n    d.up\nwait until x timeout 5s\n'''")
    assert lines(W(src).text)[1:] == lines(src)[1:]


def test_statement_words_inside_brackets_are_python() -> None:
    src = C("items = [\n    wait,\n    every,\n    watch,\n]\ncalls = f(\n    retry)")
    assert lines(W(src).text)[1:] == lines(src)[1:]


def test_fstring_with_a_quote_inside_its_braces() -> None:
    src = C('s = f"{names["core"]} and {cfg["k"]!r}"\nt = f"{x["a"]} wait until y timeout 5s"')
    assert lines(W(src).text)[1:] == lines(src)[1:]


@pytest.mark.parametrize("body", ["retry (3) every 5s:\n    " + MK, "every (5min):\n    " + MK])
def test_bracket_after_the_word_is_a_statement(body: str) -> None:
    src = M(body)
    out, srcl = lines(W(src).text), lines(src)
    ast.parse("\n".join(out))
    assert out[4] != srcl[4]


def test_retry_call_with_no_colon_is_python() -> None:
    src = M("retry(3)\nevery(5)")
    assert lines(W(src).text)[1:] == lines(src)[1:]


# Rule 8: files with mistakes ------------------------------------------------------------------------

BAD = [
    X("x = (1,\n"),
    X(EDITION + "class A:\n    x = 192.0.2.256\n"),
    X(EDITION + "class A:\n    x = 5foo\n"),
    X("edition 1999\nclass A:\n    pass\n"),
    X("x = 1\nprint(x)\n"),
    M("change on edge_dev:\n    apply:\n        vlan 30", keep=X),
    M("change on edge_dev:\n    apply:\n        vlan 30\n    rollback:\n    verify:\n        edge_dev.up", keep=X),
    M("change on edge_dev:\n    print(1)\n    apply:\n        vlan 30\n    rollback:\n        no vlan 30", keep=X),
    M("change on edge_dev:\n    apply:\n        name {oops\n    rollback:\n        no vlan 30", keep=X),
    M("change on edge_dev:\n    apply:\n        vlan 30\n    apply:\n        vlan 31\n    rollback:\n        no vlan 30",
      keep=X),
    M("change on edge_dev:\n    apply:\n        vlan 30\n    # a comment\n    rollback:\n        no vlan 30", keep=X),
    M("wait until probe_ready(target_host)", keep=X),
    M("every:\n    pass", keep=X),
    M("retry:\n    pass", keep=X),
    M("for x in y where:\n    pass", keep=X),
    C("on netflow from devices matching \"x\" as f:\n    pass", keep=X),
    X(EDITION + "on syslog from devices as e:\n    pass\n"),
    C('rule "empty" for d:\n    pass\n', keep=X),
    C('rule "block" for d:\n    if d.up:\n        d.ok', keep=X),
    X('x = "abc\ny = 1\n'),
    X('x = """abc\n\ny = 1\n'),
    X("class A:\nx = 1\n"),
    X("class A:\n    x = 1\n  y = 2\n"),
    X("if x:\n\ty = 1\n        z = 2\n"),
    X("$$$ ???\n"),
    X(""),
    X("\n"),
    X("x = 1\x00\n"),
    X("x = )\n"),
    X(EDITION + "class A:\n    v = [1, 192.0.2.300, 5foo,\n"),
]


@pytest.mark.parametrize("src", BAD)
def test_mistakes_are_written(src: str) -> None:
    w = W(src)
    assert isinstance(w.text, str)
    assert len(lines(w.text)) == len(lines(src))


@pytest.mark.parametrize("src,n", [
    (EDITION + "class A:\n    x = 192.0.2.256\n", 3),
    (HEAD + "        wait until probe_ready(target_host)\n", 5),
    ("x = 1\nprint(x)\n", 2),
])
def test_a_line_with_a_mistake_is_written_as_its_tokens(src: str, n: int) -> None:
    # rule 8, and 76.15 ruling 2 (a header with a mistake keeps its tokens as a PyLine)
    assert lines(W(src).text)[n - 1] == lines(src)[n - 1]


# The map on plain Python ---------------------------------------------------------------------------

SKIP = {tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
MIDDLE = {getattr(tokenize, n) for n in ("FSTRING_MIDDLE", "TSTRING_MIDDLE") if hasattr(tokenize, n)}


@pytest.mark.parametrize("src", PLAIN)
def test_plain_python_sign_for_sign_and_map(src: str) -> None:
    """Rule 2 of the text: plain Python comes back sign for sign. Map rule 1: in a copied token,
    the same character of the source and the end of the token."""
    ast.parse(src)  # the case itself is Python
    w = W(src)
    assert w.text == src
    srcl = lines(src)
    for t in tokenize.generate_tokens(io.StringIO(src).readline):
        if t.type in SKIP:
            continue
        if t.type in MIDDLE and ("{" in t.string or "}" in t.string or "\n" in t.string):
            continue  # the tokenizer gives a doubled brace as one, at a place that does not fit
        (sl, sc), (el, ec) = t.start, t.end
        if sl == el:
            for c in range(sc, ec):
                assert P(w, sl, c) == (sl, c, el, ec), (t, c)
        else:
            assert P(w, sl, sc) == (sl, sc, el, ec), t
            for ln in range(sl + 1, el):
                if srcl[ln - 1]:
                    assert P(w, ln, 0) == (ln, 0, el, ec), (t, ln)
            if ec:
                assert P(w, el, ec - 1) == (el, ec - 1, el, ec), t


def test_map_space_between_tokens() -> None:
    """Map rule 5, as ruled in DESIGN.md 76.17: a space copied from the source gives itself, the
    same character, as today's map does. "The token before it" is for space the writer puts in."""
    src = V("x  =  1\nif x:\n    y = 2\n")
    w = W(src)
    for line, col in ((1, 1), (1, 4), (3, 2)):
        p = w.place(line, col)
        assert (p.line, p.col, p.end_line, p.end_col) == (line, col, line, col + 1)


def test_map_past_the_end_of_a_line() -> None:
    """Map rule 6: a column past the end of a line gives the end of that line."""
    src = V("x = 1  # c\ny = 22\n")
    w = W(src)
    for n, s in ((1, "x = 1  # c"), (2, "y = 22")):
        for c in (len(s), len(s) + 1, len(s) + 500):
            p = w.place(n, c)
            assert p.line == n and p.end_line == n
            assert p.col <= len(s) and p.end_col <= len(s)


def test_map_after_a_wide_literal() -> None:
    """A literal written longer than it was moves the columns after it; the map follows them."""
    src = V(EDITION + "class A:\n    v = [20Mbps, after_name]\n")
    w = W(src)
    out = lines(w.text)[2]
    c = out.index("after_name")
    scol = lines(src)[2].index("after_name")
    assert P(w, 3, c) == (3, scol, 3, scol + len("after_name"))
    assert P(w, 3, c + 4) == (3, scol + 4, 3, scol + len("after_name"))


# The checker over every source of this file (keep this last) --------------------------------------


def statement_ranges(f) -> list[tuple[int, int]]:
    return [(n.line, n.end_line) for n in walk(f.body) if isinstance(n, Statement)]


@pytest.mark.parametrize("i", range(len(SOURCES)))
def test_every_source_lines_python_and_map(i: int) -> None:
    check_all(*SOURCES[i])


def check_all(src: str, valid: bool) -> None:
    f = parse(src)
    w = write(f)
    srcl = lines(src)
    out = lines(w.text)
    # rule 1 of the text: the lines of the source, one for one
    assert len(out) == len(srcl)
    # a valid program is written as Python
    if valid:
        ast.parse(w.text)
    # map rule 6: an answer for every line and every column
    ranges = statement_ranges(f)
    count = len(out) - 1 if w.text.endswith("\n") else len(out)
    for n in range(1, count + 1):
        row = out[n - 1]
        for c in [*range(len(row) + 2), len(row) + 80]:
            p = w.place(n, c)
            where = (n, c, p.line, p.col, p.end_line, p.end_col)
            assert 1 <= p.line <= p.end_line <= len(srcl), where
            assert 0 <= p.col <= len(srcl[p.line - 1]), where
            assert 0 <= p.end_col <= len(srcl[p.end_line - 1]), where
            if p.line == p.end_line:
                assert p.end_col >= p.col, where
            assert p.line == n or any(a <= n <= b and a <= p.line <= b for a, b in ranges), where


def test_valid_sources_read_clean() -> None:
    """A guard on the cases of this file: the parser finds no error in the valid programs (plain
    Python at the top of a file is valid Python but not a valid program, 5.1.2)."""
    bad = []
    for src, valid in SOURCES:
        if valid and src.startswith(EDITION):
            errs = [e for e in parse(src).errors if getattr(e, "level", "error") == "error"]
            if errs:
                bad.append((src.splitlines()[:6], [(e.line, e.message) for e in errs]))
    assert not bad, bad
