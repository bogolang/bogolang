"""Independent tests of the topology as a text, first file: `Topology.tree` and `Topology.read` (DESIGN.md 91.27, step 6g).

Written from the words of the contract, before the code existed. Each test names its case (YX...). The texts of
section 4 stand here as data, and so do the messages of section 7, to the letter. `writer()` is a second `tree`,
written from the rulings Y-10 to Y-24 alone: the random trials compare with it. Nothing is contacted: the answers of
YX35 are saved ones. No socket. Programs that pass `bogo check` are in test_topology_text_programs_independent.py,
`compare` in test_topology_compare_independent.py.
"""
from __future__ import annotations

import inspect
import io
import json
import random
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.topology import Link, Topology, topology

HERE = Path(__file__).resolve().parent


# ================================================================ helpers


def L(text: str) -> Link:
    """`a1 Gi0/1 - b1 Gi0/2`; a port `?` is a port not known."""
    (a, x), (b, y) = (end.split() for end in text.strip().split(" - "))
    return Link(a, x.replace("?", ""), b, y.replace("?", ""))


def T(links: str = "", *alone: str, failed: tuple[str, ...] = ()) -> Topology:
    """The network of these links, each once in .nodes, sorted, as topology() gives it."""
    ks = [L(x) for x in links.split(";") if x.strip()]
    return Topology(sorted({n for k in ks for n in (k.a, k.b)} | set(alone)), ks, [(n, "timed out") for n in failed])


def low(k: Link) -> Link:
    """The lower end first, by the plain order of texts, as topology() does (Y-32)."""
    return k if (k.a, k.a_port) <= (k.b, k.b_port) else Link(k.b, k.b_port, k.a, k.a_port)


def devices(t: Topology) -> list[str]:
    """The devices of Y-10, sorted."""
    return sorted({*t.nodes, *(n for k in t.links for n in (k.a, k.b)), *(n for n, _ in t.failed)})


def shape(t: Topology) -> tuple[list[str], list[Link]]:
    return devices(t), sorted(low(k) for k in t.links)


def read(text: str) -> Topology:
    return Topology.read(text)


def text(*lines: str) -> str:
    return "\n".join(lines)


def reads(lines: str, links: str, *alone: str) -> None:
    """The text reads as this network, nodes and links, in the order of Y-32."""
    u, want = read(lines), T(links, *alone)
    assert u.nodes == want.nodes
    assert u.links == sorted(low(k) for k in want.links)


def refused(lines: str) -> str:
    with pytest.raises(ValueError) as e:
        read(lines)
    assert type(e.value) is ValueError
    return str(e.value)


# ================================================================ the messages of section 7


def cut(line: str) -> str:
    """LINE: ascii() of the line, of its first 80 signs when it is longer."""
    return ascii(line[:80])


def name(n: str) -> str:
    """NAME: as Y-22 writes it with ascii=True, always in quotes."""
    return json.dumps(n, ensure_ascii=True).replace("\x7f", "\\u007f")


YM1 = "tree: the topology holds no device. There is nothing to show."
YM3 = "Topology.read: this text holds no device."


def ym4(n: int, line: str) -> str:
    return (f"Topology.read, line {n}: this line cannot be read: {cut(line)}. A link is written as  "
            "|- Gi1/0/1 -- Gi1/0/49  access-sw2  and a device that starts a tree as its name alone. A name with a space or "
            'a sign such as " stands in double quotes.')


def ym5(n: int, line: str) -> str:
    return (f"Topology.read, line {n}: this line starts further left than the first device, or with other spaces: "
            f"{cut(line)}. Give every line the same indentation.")


def ym6(n: int, line: str) -> str:
    return (f"Topology.read, line {n}: no device above holds this branch: {cut(line)}. A branch stands three signs to the "
            "right of the branch of its device.")


def ym7(n: int, d: str) -> str:
    return (f"Topology.read, line {n}: the line above it marks {name(d)} with (*), so no link can hang there. Write it "
            f"where {name(d)} stands without (*).")


def ym8(n: int, d: str, m: int) -> str:
    return f"Topology.read, line {n}: {name(d)} is already shown in full on line {m}. Write (*) after it here."


def ym9(n: int, d: str) -> str:
    return (f"Topology.read, line {n}: {name(d)} (*) stands nowhere in full. Is the name right? Else take (*) away on one "
            "of its lines.")


def ym11(m: int, n: int) -> str:
    return (f"Topology.read, line {m}: this line has the sign of a last line (`-), but line {n} is one more link of the "
            f"same device. Write the sign of a middle line (|-) on line {m}, and bars under it. Or a line is missing "
            "between the two.")


def ym12(m: int) -> str:
    return (f"Topology.read, line {m}: this line has the sign of a middle line (|-), but no more link of the same device "
            "follows. Write the sign of a last line (`-). Or lines are missing after it.")


def ym13(n: int, line: str) -> str:
    return (f"Topology.read, line {n}: the bars at the left do not fit the lines above: {cut(line)}. Under a middle line "
            "(|-) stands a bar, under a last line (`-) three spaces. Or a line is missing above.")


def ym14(n: int, line: str) -> str:
    return (f"Topology.read, line {n}: an empty line stands before this branch: {cut(line)}. An empty line ends a tree, and "
            "the next tree starts with a device alone. Take the empty line away, or write the missing device.")


# ================================================================ the texts of section 4

NET1 = ("core-sw1 Te1/1/1 - core-sw2 Te1/1/1; core-sw1 Te1/1/2 - core-sw2 Te1/1/2; core-sw1 Te1/0/1 - dist-sw1 Te1/0/1;"
        "core-sw2 Te1/0/1 - dist-sw1 Te1/0/2; dist-sw1 Gi1/0/2 - access-sw2 Gi1/0/49;"
        "dist-sw1 Gi1/0/10 - access-sw10 Gi1/0/49; core-sw1 Gi1/0/48 - edge-rt1 Gi0/0/0")
RING = "a1 Gi0/1 - b1 Gi0/2; b1 Gi0/1 - c1 Gi0/2; c1 Gi0/1 - d1 Gi0/2; d1 Gi0/1 - a1 Gi0/2"
NET5 = "a1 1 - b1 1; m1 1 - n1 1; m1 2 - o1 1"
NET6 = [Link("sw 1", "", "é", "Port 1"), Link("é", "1", "é", "2")]

E1 = """\
core-sw1
├─ Gi1/0/48 ── Gi0/0/0  edge-rt1
├─ Te1/0/1 ── Te1/0/1  dist-sw1
│  ├─ Gi1/0/2 ── Gi1/0/49  access-sw2
│  ├─ Gi1/0/10 ── Gi1/0/49  access-sw10
│  └─ Te1/0/2 ── Te1/0/1  core-sw2 (*)
├─ Te1/1/1 ── Te1/1/1  core-sw2
└─ Te1/1/2 ── Te1/1/2  core-sw2 (*)

spare-sw9"""
E2 = """\
edge-rt1
`- Gi0/0/0 -- Gi1/0/48  core-sw1
   |- Te1/0/1 -- Te1/0/1  dist-sw1
   |  |- Gi1/0/2 -- Gi1/0/49  access-sw2
   |  |- Gi1/0/10 -- Gi1/0/49  access-sw10
   |  `- Te1/0/2 -- Te1/0/1  core-sw2 (*)
   |- Te1/1/1 -- Te1/1/1  core-sw2
   `- Te1/1/2 -- Te1/1/2  core-sw2 (*)

spare-sw9"""
E3 = """\
a1
├─ Gi0/1 ── Gi0/2  b1
│  └─ Gi0/1 ── Gi0/2  c1
└─ Gi0/2 ── Gi0/1  d1
   └─ Gi0/2 ── Gi0/1  c1 (*)"""
E4 = """\
r1
├─ Gi0/1 ── Gi0/9  s1
│  └─ Gi0/2 ── Gi0/2  s2 (*)
└─ Gi0/2 ── Gi0/9  s2"""
E5 = """\
m1
├─ 1 ── 1  n1
└─ 2 ── 1  o1

a1
└─ 1 ── 1  b1

z2

z10"""
E6 = """\
é
├─ 1 ── 2  é (*)
└─ "Port 1" ── ?  "sw 1\""""
E6_ASCII = """\
"\\u00e9"
|- 1 -- 2  "\\u00e9" (*)
`- "Port 1" -- ?  "sw 1\""""
E8 = """\
a1
├─ Gi0/1 ── Gi0/1  b1
└─ Gi0/1 ── Gi0/1  c1"""
E9 = '''
    # the two cores and the internet edge
    core-sw1
    |- Te1/1/1 -- Te1/1/1  core-sw2
    `- Gi1/0/48 -- Gi0/0/0  edge-rt1
'''
E11 = """\
c1
├─ Gi0/1 ── Gi0/2  d1
│  └─ Gi0/1 ── Gi0/2  a1
└─ Gi0/2 ── Gi0/1  b1
   └─ Gi0/2 ── Gi0/1  a1 (*)"""
E12 = """\
a1
└─ 1 ── 1  b1

z1
└─ 1 ── 2  z1 (*)"""


def net4() -> Topology:
    return T("r1 Gi0/1 - s1 Gi0/9; r1 Gi0/2 - s2 Gi0/9; s1 Gi0/2 - s2 Gi0/2")


def net6() -> Topology:
    return Topology(["sw 1", "é"], list(NET6), [])


# text, the network it stands for, the root that gives it (None: no root), ascii
SHOWN: list[tuple[str, str, Any, str | None, bool]] = [
    ("E1", E1, lambda: T(NET1, "spare-sw9"), None, False),
    ("E1 root", E1, lambda: T(NET1, "spare-sw9"), "core-sw1", False),
    ("E2", E2, lambda: T(NET1, "spare-sw9"), "edge-rt1", True),
    ("E3", E3, lambda: T(RING), "a1", False),
    ("E4", E4, net4, "r1", False),
    ("E5", E5, lambda: T(NET5, "z2", "z10"), None, False),
    ("E6", E6, net6, None, False),
    ("E6 ascii", E6_ASCII, net6, None, True),
    ("E7", "a1", lambda: Topology(["a1"], [], []), None, False),
    ("E8", E8, lambda: T("a1 Gi0/1 - c1 Gi0/1; a1 Gi0/1 - b1 Gi0/1"), "a1", False),
    ("E11", E11, lambda: T(RING), "c1", False),
    ("E12", E12, lambda: T("a1 1 - b1 1; z1 1 - z1 2"), None, False),
]


@pytest.mark.parametrize("which", SHOWN, ids=[x[0] for x in SHOWN])
def test_YX1_to_YX10_and_YX106_the_texts_of_the_contract(which: tuple[str, str, Any, str | None, bool]) -> None:
    _, want, net, root, plain = which
    assert net().tree(root, plain) == want
    assert net().tree(root=root, ascii=plain) == want


@pytest.mark.parametrize("which", SHOWN, ids=[x[0] for x in SHOWN])
def test_YX33_each_text_reads_as_its_network(which: tuple[str, str, Any, str | None, bool]) -> None:
    u = read(which[1])
    assert (u.nodes, u.links) == shape(which[2]())


def test_YX7_a_root_that_is_alone_comes_first() -> None:
    want = text("z10", "", "m1", "├─ 1 ── 1  n1", "└─ 2 ── 1  o1", "", "a1", "└─ 1 ── 1  b1", "", "z2")
    assert T(NET5, "z2", "z10").tree("z10") == want


def test_Y1_the_form_of_the_two_functions() -> None:
    """Y-1, Y-2: the names, the order and the defaults of the arguments; a method and a static method."""
    p = inspect.signature(Topology.tree).parameters
    assert [(n, x.default) for n, x in p.items()][1:] == [("root", None), ("ascii", False)]
    assert isinstance(inspect.getattr_static(Topology, "read"), staticmethod)
    assert list(inspect.signature(Topology.read).parameters) == ["text"]


# ================================================================ writing


def test_YX11_the_order_of_the_ports() -> None:
    t = T("r Te1/0/1 - d 1; r Gi1/0/10 - c 1; r Gi1/0/2 - b 1; r ? - z 1")
    assert t.tree("r") == text("r", "├─ ? ── 1  z", "├─ Gi1/0/2 ── 1  b", "├─ Gi1/0/10 ── 1  c", "└─ Te1/0/1 ── 1  d")


def test_Y14_then_the_other_device_then_the_other_port() -> None:
    t = T("r 1 - sw10 1; r 1 - sw2 10; r 1 - sw2 9; r 1 - sw2 ?")
    assert t.tree("r") == text("r", "├─ 1 ── ?  sw2", "├─ 1 ── 9  sw2 (*)", "├─ 1 ── 10  sw2 (*)", "└─ 1 ── 1  sw10")


def test_YX12_the_input_order_changes_nothing() -> None:
    t = T(NET1, "spare-sw9")
    u = Topology(t.nodes[::-1], [Link(k.b, k.b_port, k.a, k.a_port) for k in t.links[::-1]], [])
    assert u.tree() == E1
    assert u.tree("edge-rt1", True) == E2


def test_YX13_three_parallel_links() -> None:
    assert T("a 10 - b 1; a 9 - b 2; a 2 - b 3").tree() == text("a", "├─ 2 ── 3  b", "├─ 9 ── 2  b (*)", "└─ 10 ── 1  b (*)")


def test_YX14_a_self_link() -> None:
    want = text("a", "└─ 1 ── 2  a (*)")
    assert T("a 2 - a 1").tree() == want == T("a 1 - a 2").tree()


def test_Y16_a_self_link_in_the_natural_order() -> None:
    assert T("a 10 - a 9").tree() == text("a", "└─ 9 ── 10  a (*)")


def test_YX15_a_self_link_and_a_device_alone() -> None:
    assert T("z 1 - z 2", "a").tree() == text("z", "└─ 1 ── 2  z (*)", "", "a")


def test_YX16_a_link_given_twice() -> None:
    assert T("a 1 - b 1; a 1 - b 1").tree() == text("a", "├─ 1 ── 1  b", "└─ 1 ── 1  b (*)")
    assert T("a 1 - b 1; b 1 - a 1").tree() == text("a", "├─ 1 ── 1  b", "└─ 1 ── 1  b (*)")


def test_YX17_a_failed_device_and_one_only_in_the_links() -> None:
    t = Topology(["a"], [L("a 1 - b 1")], [("z", "timed out"), ("a", "refused")])
    assert t.tree() == text("a", "└─ 1 ── 1  b", "", "z")
    assert t.tree("b") == text("b", "└─ 1 ── 1  a", "", "z")  # a root is any device of Y-10 (Y-17)
    assert t.tree("z") == text("z", "", "a", "└─ 1 ── 1  b")


def test_YX18_an_empty_topology() -> None:
    for args in ((), ("a1",), (None, True)):
        with pytest.raises(ValueError) as e:
            Topology([], [], []).tree(*args)  # type: ignore[arg-type,unused-ignore]
        assert str(e.value) == YM1


def test_YX19_only_a_failed_name() -> None:
    assert Topology([], [], [("sw 9", "no answer")]).tree() == '"sw 9"'


@pytest.mark.parametrize("root", ["x9", "CORE-SW1", "", "core-sw1 ", "é\n"])
def test_YX20_a_root_that_is_not_a_device(root: str) -> None:
    with pytest.raises(ValueError) as e:
        T(NET1).tree(root)
    assert str(e.value) == f"'{root}' is not a node of this topology."


QUOTED = ["(*)", "x (*)", "b1(*)", "?", "──", "--", "├─ x", "#1", '"', "\\", "sw 1", " a", "", "a ", 'a"b', "|- 1 -- 1  b", "-a", "_a",
          "a│b", "a\u2500", "a\u257f"]
# the name, and how its quoted form must read (Y-22)
HIDDEN = [("a\nb", '"a\\nb"'), ("a\tb", '"a\\tb"'), ("a\u2028b", '"a\\u2028b"'), ("a\u00a0b", '"a\\u00a0b"'), ("\u202ex", '"\\u202ex"'),
          ("a\x7f", '"a\\u007f"'), ("\x1b[1m", '"\\u001b[1m"'), ("a\ud800", '"a\\ud800"'), ("é\n", '"\\u00e9\\n"'), ("\U000e0001", '"\\udb40\\udc01"')]
BARE = ["a", "sw1.example", "192.0.2.5", "2001:db8::1", "a--b", "a#b", "1", "a\\b", "x(1)", "Gi1/0/1", "a|b", "a`-", "a?"]


def both(n: str, plain: bool = False) -> str:
    """The text of a network where n is a device and a port."""
    return Topology([], [Link("r", n, n, n)], []).tree("r", plain) if n != "r" else ""


def form(n: str, plain: bool) -> str:
    dash = "`- %s -- %s  %s" if plain else "└─ %s ── %s  %s"
    q = json.dumps(n, ensure_ascii=plain or not n.isprintable()).replace("\x7f", "\\u007f")
    return "r\n" + dash % (q if n else "?", q if n else "?", q)


@pytest.mark.parametrize("n", QUOTED, ids=ascii)
def test_YX21_names_that_are_quoted(n: str) -> None:
    for plain in (False, True):
        got = both(n, plain)
        assert got == form(n, plain)
        assert read(got).links == [low(Link("r", n, n, n))]
        assert Topology([n], [], []).tree(None, plain) == form(n, plain).rsplit("  ", 1)[1] if "  " not in n else True


@pytest.mark.parametrize("n,quoted", HIDDEN, ids=[ascii(n) for n, _ in HIDDEN])
def test_YX22_signs_that_cannot_be_printed(n: str, quoted: str) -> None:
    for plain, dash in ((False, f"└─ {quoted} ── {quoted}  {quoted}"), (True, f"`- {quoted} -- {quoted}  {quoted}")):
        got = both(n, plain)
        assert got == "r\n" + dash
        assert read(got).links == [low(Link("r", n, n, n))]


def test_YX23_letters_beyond_ascii() -> None:
    assert both("é東") == "r\n└─ é東 ── é東  é東"
    assert both("é東 1") == 'r\n└─ "é東 1" ── "é東 1"  "é東 1"'
    assert both("é東", True) == 'r\n`- "\\u00e9\\u6771" -- "\\u00e9\\u6771"  "\\u00e9\\u6771"'
    assert both("é東 1", True) == 'r\n`- "\\u00e9\\u6771 1" -- "\\u00e9\\u6771 1"  "\\u00e9\\u6771 1"'
    for n in ("é東", "é東 1"):
        assert [read(both(n, p)).nodes for p in (False, True)] == [sorted(["r", n])] * 2


@pytest.mark.parametrize("n", BARE)
def test_Y21_names_that_stay_bare(n: str) -> None:
    assert both(n) == f"r\n└─ {n} ── {n}  {n}"
    assert both(n, True) == f"r\n`- {n} -- {n}  {n}"
    assert read(both(n)).nodes == sorted([n, "r"])


def test_YX24_only_ascii() -> None:
    for n in [*QUOTED, *(x for x, _ in HIDDEN), "é東", "é東 1"]:
        assert both(n, True).isascii()


def test_YX25_a_long_name_is_whole() -> None:
    assert Topology(["x" * 300], [], []).tree() == "x" * 300
    assert read(both("x" * 300)).nodes == ["r", "x" * 300]


def big(whole: bool) -> Topology:
    """The "big of 250" of 91.26: two cores, 27 devices under both, 221 more. The contract counts 387 links, which
    is this network without its last rule (`xi` to `x(i + 1)`); by the whole rule of 91.26 it has 395."""
    q, m = 27, 221
    ends = [("c1", "c2")] + [(c, f"d{i}") for i in range(1, q + 1) for c in ("c1", "c2")]
    for i in range(1, m + 1):
        ends.append((f"d{(i - 1) % q + 1}", f"x{i}"))
        if i % 2:
            ends.append((f"d{i % q + 1}", f"x{i}"))
    ends += [(f"x{i}", f"x{i + 1}") for i in range(1, m, 30) if whole]
    links = [Link(a, f"Gi1/0/{i}", b, f"Gi1/0/{i}") for i, (a, b) in enumerate(ends)]
    return Topology(sorted({n for e in ends for n in e}), links, [])


@pytest.mark.parametrize("whole,links", [(False, 387), (True, 395)])
def test_YX26_big_of_250(whole: bool, links: int) -> None:
    t = big(whole)
    assert (len(t.nodes), len(t.links)) == (250, links)
    for plain in (False, True):
        got = t.tree(None, plain)
        assert len(got.split("\n")) == links + 1
        assert shape(read(got)) == shape(t)


def test_YX27_a_full_mesh_of_20() -> None:
    t = T(";".join(f"m{i} {j} - m{j} {i}" for i in range(20) for j in range(i + 1, 20)))
    lines = t.tree().split("\n")
    assert (len(lines), sum(x.endswith(" (*)") for x in lines)) == (191, 171)


def test_YX28_a_chain_of_2000() -> None:
    t = Topology([], [Link(f"n{i}", "2", f"n{i + 1}", "1") for i in range(1, 2000)], [])
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(max(200, len(inspect.stack()) + 120))
    try:
        got = t.tree("n1")
        u = read(got)
    finally:
        sys.setrecursionlimit(before)
    lines = got.split("\n")
    assert len(lines) == 2000 and lines[-1] == " " * 3 * 1998 + "└─ 2 ── 1  n2000"
    assert shape(u) == shape(t)


def cdp(n: str, local: str, port: str) -> str:
    return (f"-------------------------\nDevice ID: {n}\nEntry address(es):\nPlatform: cisco C9300-48P,  Capabilities: Router "
            f"Switch IGMP\nInterface: {local},  Port ID (outgoing port): {port}\nHoldtime : 150 sec\n\nVersion :\nCisco IOS "
            "Software, Version 17.9.4a, RELEASE SOFTWARE (fc3)\n\nadvertisement version: 2\nDuplex: full\n\n")


def saved(root: Path, d: str, *entries: str) -> None:
    (root / d).mkdir(parents=True, exist_ok=True)
    total = "\nTotal cdp entries displayed : "
    (root / d / "show_cdp_neighbors_detail.txt").write_text("".join(entries) + f"{total}{len(entries)}\n", encoding="utf-8")
    (root / d / "show_lldp_neighbors_detail.txt").write_text("\nTotal entries displayed: 0\n", encoding="utf-8")


def replay(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])


def dev(n: str, ip: str) -> Device:
    return Device(name=n, ip=IP(ip), platform="iosxe")


def test_YX29_two_devices_of_the_list_with_one_short_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved(tmp_path, "sw1.a.example", cdp("sw2", "GigabitEthernet1/0/1", "GigabitEthernet1/0/2"))
    replay(monkeypatch, tmp_path)
    t = topology([dev("sw1.a.example", "192.0.2.1"), dev("sw1.b.example", "2001:db8::2")])
    assert [n for n, _ in t.failed] == ["sw1.b.example"]
    got = t.tree()
    for n in ("sw1.a.example", "sw1.b.example", "sw2"):
        assert len(re.findall(rf"(?:^|  ){re.escape(n)}$", got, re.M)) == 1
    assert read(got).nodes == ["sw1.a.example", "sw1.b.example", "sw2"]


def test_YX30_the_output_does_not_matter(monkeypatch: pytest.MonkeyPatch) -> None:
    t = T(NET1, "spare-sw9")
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    assert t.tree() == E1
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setenv("PYTHONIOENCODING", "ascii")
    assert t.tree() == E1
    assert t.tree("edge-rt1", True) == E2


def test_YX31_no_row_in_the_record_and_nothing_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capfd: pytest.CaptureFixture[str]) -> None:
    replay(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    for dry in ("", "1"):
        monkeypatch.setenv("BOGO_DRY", dry)
        assert T(NET1, "spare-sw9").tree() == E1
        assert shape(read(E1)) == shape(T(NET1, "spare-sw9"))
    assert device.record() == [] and list(tmp_path.iterdir()) == []
    assert capfd.readouterr() == ("", "")


def test_YX32_the_topology_is_not_changed() -> None:
    t = Topology(["b", "a"], [L("b 2 - a 1"), L("a 0 - a 9")], [("z", "x")], {"a": (IP("192.0.2.1"), IP("2001:db8::1"))})
    held = (list(t.nodes), list(t.links), list(t.failed), dict(t.addresses))
    t.tree()
    t.tree("z", True)
    assert (t.nodes, t.links, t.failed, t.addresses) == held


def test_Y47_no_address_in_the_text() -> None:
    t = Topology(["a"], [], [], {"a": (IP("192.0.2.1"), IP("2001:db8::1"))})
    assert t.tree() == "a"
    assert Topology(["2001:db8::1", "192.0.2.1"], [], []).tree() == "192.0.2.1\n\n2001:db8::1"


# ================================================================ a second writer, and the random trials


def nat(s: str) -> Any:
    """The natural order of 6-20: runs of the digits 0 to 9 as numbers, equal ones settled by the plain text."""
    return [(int(p) if i % 2 else p) for i, p in enumerate(re.split("([0-9]+)", s))], s


def writer(t: Topology, root: str | None, plain: bool) -> str:
    def q(n: str, port: bool = False) -> str:
        if port and n == "":
            return "?"
        bare = n != "" and n[0].isalnum() and n.isprintable() and "(*)" not in n and not set(n) & {" ", '"'} \
            and not any("\u2500" <= c <= "\u257f" for c in n) and (n.isascii() or not plain)
        return n if bare else json.dumps(n, ensure_ascii=plain or not n.isprintable()).replace("\x7f", "\\u007f")

    left, out = set(devices(t)), []
    unwritten = list(enumerate(t.links))

    def seen_from(d: str) -> list[tuple[Any, Any, Any, str, str, str, int]]:
        ways = []
        for i, k in unwritten:
            ends = [(k.a, k.a_port), (k.b, k.b_port)]
            if k.a == k.b:
                ends.sort(key=lambda e: nat(e[1]))
            if ends[0][0] != d:
                ends.reverse()
            if ends[0][0] == d:
                mine, other, theirs = ends[0][1], ends[1][0], ends[1][1]
                ways.append((nat(mine), nat(other), nat(theirs), mine, other, theirs, i))
        return sorted(ways, key=lambda w: w[:3])

    while left:
        top = root if root in left else min(left, key=lambda d: (-len(seen_from(d)), nat(d)))
        left.discard(top)
        under: dict[str, list[tuple[str, str | None]]] = {}
        todo = deque([top])
        while todo:
            d = todo.popleft()
            under[d] = []
            for *_, mine, other, theirs, i in seen_from(d):
                unwritten = [w for w in unwritten if w[0] != i]
                new = other in left
                under[d].append((q(mine, True) + (" -- " if plain else " ── ") + q(theirs, True) + "  " + q(other)
                                 + ("" if new else " (*)"), other if new else None))
                if new:
                    left.discard(other)
                    todo.append(other)

        def block(d: str) -> list[str]:
            lines = []
            for n, (line, child) in enumerate(under[d], 1):
                last = n == len(under[d])
                lines.append((("`- " if plain else "└─ ") if last else ("|- " if plain else "├─ ")) + line)
                lines += [("   " if last else "|  " if plain else "│  ") + x for x in (block(child) if child is not None else [])]
            return lines

        out.append("\n".join([q(top), *block(top)]))
    return "\n\n".join(out)


NAMES = [*QUOTED, *(n for n, _ in HIDDEN), *BARE, "é東", "é東 1", "SW1", "sw1", "sw10", "sw2", "└─ 1 ── 1  b", "\ufeffa", "a\r", "²", "a\u0301",
         "`- x", "02", "2"]
NAMES = list(dict.fromkeys(NAMES))


def random_net(rng: random.Random, names: list[str] = NAMES, ports: list[str] = NAMES) -> Topology:
    nodes = rng.sample(names, rng.randint(1, 9))
    links = [Link(rng.choice(nodes), rng.choice(ports), rng.choice(nodes), rng.choice(ports)) for _ in range(rng.randint(0, 14))]
    if links and rng.random() < .3:
        links.append(rng.choice(links))
    return Topology(rng.sample(nodes, rng.randint(0, len(nodes))) if links else nodes, links, [])


@pytest.mark.parametrize("part", range(10))
def test_YX34_round_trip_of_random_networks(part: int) -> None:
    from bogolang.snapshot import compare

    rng = random.Random(9127 + part)
    simple = [f"sw{i}" for i in range(1, 13)]
    for i in range(200):
        t = random_net(rng) if i % 2 else random_net(rng, simple, ["1", "2", "10", "", "Gi1/0/2", "Gi1/0/10"])
        root = rng.choice([None, *devices(t)])
        plain = rng.random() < .5
        shown = t.tree(root, plain)
        assert shown == writer(t, root, plain)
        branches = [x for x in shown.split("\n") if re.search("^(?:│  |[|]  |   )*(?:[├└]─|[|]-|`-) ", x)]
        assert len(branches) == len(t.links)  # Y-11
        u = read(shown)
        assert (u.nodes, u.links) == shape(t)  # points 1 and 2
        first = shown.split("\n")[0]
        assert u.tree(root if root is not None else None, plain) == shown  # point 3
        assert first == u.tree(root, plain).split("\n")[0]
        assert not compare(u, t) and str(compare(t, u)) == "No difference."  # type: ignore[call-overload,arg-type,unused-ignore]
        odd = "\ufeff" + "\r\n".join("\t " + x if x else x for x in shown.split("\n")) + "\r\n"
        assert shape(read(odd)) == shape(t)


@pytest.mark.parametrize("ips", [("192.0.2.1", "192.0.2.2"), ("2001:db8::1", "2001:db8::2")])
@pytest.mark.parametrize("folder,names", [("ipv6_lab", ("R1", "R2")), ("page_outputs/neighbors/saved", ("core-sw1", "access-sw2"))])
def test_YX35_what_topology_gives(folder: str, names: tuple[str, str], ips: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang.snapshot import compare

    replay(monkeypatch, HERE / folder)
    t = topology([dev(n, ip) for n, ip in zip(names, ips)])
    assert t.failed == [] and t.links
    for plain in (False, True):
        for root in (None, *t.nodes):
            u = read(t.tree(root, plain))
            assert (u.nodes, u.links) == (t.nodes, t.links)  # point 4
            assert u.tree(root, plain) == t.tree(root, plain) == writer(t, root, plain)
            assert not compare(u, t)  # type: ignore[call-overload,arg-type,unused-ignore]
    other = topology([dev(n, ip) for n, ip in zip(names, ("198.51.100.1", "2001:db8:1::2"))])
    assert other.tree() == t.tree()


# ================================================================ reading: what is taken


NET3 = "r 1 - a 1; r 2 - b 1; a 2 - c 1"
PLAN = text("r", "├─ 1 ── 1  a", "│  └─ 2 ── 1  c", "└─ 2 ── 1  b")


@pytest.mark.parametrize("change", [
    lambda s: s.replace("\n", "\r\n"), lambda s: s + "\r", lambda s: s + "\n", lambda s: s + "\r\n\r\n", lambda s: "\ufeff" + s,
    lambda s: "\ufeff\r\n" + s, lambda s: s.replace("\n", " \t \n") + "  ", lambda s: s.replace("\n", "\t\r\n") + "\t",
    lambda s: "\ufeff" + s.replace("\n", "\r\n"), lambda s: "\n \n\t\n" + s], ids=range(10))
def test_YX36_line_ends_and_the_first_sign(change: Any) -> None:
    reads(change(PLAN), NET3)


def test_YX36_a_second_first_sign_is_not_passed_over() -> None:
    assert refused("\ufeff\ufeffr").startswith("Topology.read, line 1: this line cannot be read: ")


def test_YX37_a_plan_between_three_quotes() -> None:
    u = read(E9)
    assert u.nodes == ["core-sw1", "core-sw2", "edge-rt1"]
    assert u.links == [L("core-sw1 Gi1/0/48 - edge-rt1 Gi0/0/0"), L("core-sw1 Te1/1/1 - core-sw2 Te1/1/1")]


@pytest.mark.parametrize("ind", ["\t", "\t\t", " \t ", "  ", "   ", "      "])
def test_YX38_an_indentation(ind: str) -> None:
    reads("\n".join(ind + x for x in PLAN.split("\n")), NET3)


def test_YX39_both_forms_in_one_text() -> None:
    reads(text("r", "|- 1 ── 1  a", "│  `- 2 -- 1  c", "└─ 2 -- 1  b"), NET3)
    reads(text("r", "├─ 1 ── 1  a", "|  ├─ 2 ── 1  c", "│  └─ 3 ── 1  d", "`- 2 ── 1  b"), NET3 + "; a 3 - d 1")
    reads(text("r", "├─ 1 ── 1  a", "|  └─ 2 ── 1  c", "│     └─ 3 ── 1  d", "`- 2 ── 1  b"), NET3 + "; c 3 - d 1")


def test_YX40_more_spaces() -> None:
    reads(text("r", "├─ 1 ── 1 a", "│  └─    2  ──   1     c  ", "└─ 2 ── 1    b   (*)", "", "b"), NET3)


def test_YX41_a_line_added_at_the_end() -> None:
    bad = PLAN + "\n└─ 3 ── 1  d"
    assert refused(bad) == ym11(4, 5)
    reads(bad.replace("└─ 2 ── 1  b", "├─ 2 ── 1  b"), NET3 + "; r 3 - d 1")


def test_YX43_another_order_of_the_lines() -> None:
    u = read(text("r", "├─ 2 ── 1  b", "└─ 1 ── 1  a", "   └─ 2 ── 1  c"))
    assert shape(u) == shape(T(NET3))
    assert u.tree("r") == PLAN


def test_YX44_a_depth_that_is_not_the_hops() -> None:
    reads(text("r", "├─ 1 ── 1  a", "│  └─ 2 ── 2  b", "└─ 2 ── 1  b (*)"), "r 1 - a 1; r 2 - b 1; a 2 - b 2")


def test_YX45_two_devices_on_two_lines() -> None:
    reads("a1\nb1", "", "a1", "b1")
    reads("a1\n\n\nb1\n", "", "a1", "b1")
    reads("a1\n└─ 1 ── 1  b1\nc1\n└─ 1 ── 1  d1", "a1 1 - b1 1; c1 1 - d1 1")


@pytest.mark.parametrize("t", ["", "   ", "\n\n", "\ufeff", "# a comment", "# one\n\n   # two\r\n\t", "\r\n"], ids=ascii)
def test_YX46_no_device(t: str) -> None:
    assert refused(t) == YM3


def test_YX47_comments_anywhere() -> None:
    reads("      # far in\n  r\n# at the left\n  └─ 1 ── 1  a\n\t#tab\n     # inside\n     └─ 2 ── 1  c", "r 1 - a 1; a 2 - c 1")


def test_YX56_a_port_not_known() -> None:
    assert read('r\n├─ ? ── ""  a\n└─ "" ── "?"  b').links == [Link("a", "", "r", ""), Link("b", "?", "r", "")]


def test_YX69_quotes_that_were_not_needed() -> None:
    reads('"core-sw1"\n└─ "1" ── "Gi1/0/1"  "b"', "core-sw1 1 - b Gi1/0/1")
    assert read('"\\u0061\\/b"').nodes == ["a/b"]  # as JSON reads it


def test_YX70_a_port_is_kept_to_the_letter() -> None:
    assert read("a\n└─ GigabitEthernet1/0/1 ── ethernet 1".replace("ethernet 1", "gi1/0/2") + "  b").links == [
        Link("a", "GigabitEthernet1/0/1", "b", "gi1/0/2")]


def test_YX71_the_same_link_twice() -> None:
    assert read("a\n├─ 1 ── 1  b\n└─ 1 ── 1  b (*)").links == [L("a 1 - b 1")] * 2


def test_YX72_read_on_a_class_of_the_program() -> None:
    class Mine(Topology):
        def __init__(self, site: str) -> None:
            super().__init__([], [], [])

    assert type(Mine.read(PLAN)) is Topology
    assert type(Mine("x").read(PLAN)) is Topology


def test_YX73_the_result(tmp_path: Path) -> None:
    u, v = read(PLAN), read(PLAN)
    assert (u.failed, u.addresses) == ([], {}) and isinstance(u.nodes, list) and isinstance(u.links, list)
    assert u.failed is not v.failed and u.addresses is not v.addresses
    assert u.path("b", "c") == ["b", "r", "a", "c"] and u.neighbors_of("a") == ["c", "r"]
    u.save(str(tmp_path / "t.json"))
    held = json.loads((tmp_path / "t.json").read_text(encoding="utf-8"))
    assert held["nodes"] == ["a", "b", "c", "r"] and len(held["links"]) == 3
    u.draw(str(tmp_path / "t.svg"))
    assert (tmp_path / "t.svg").stat().st_size > 0
    assert all(type(k) is Link for k in u.links)


def test_Y32_links_turned_and_sorted_as_topology_does() -> None:
    u = read("z\n├─ 1 ── 9  b\n├─ 2 ── 10  b (*)\n└─ 3 ── 1  a")
    assert u.links == [Link("a", "1", "z", "3"), Link("b", "10", "z", "2"), Link("b", "9", "z", "1")]
    assert read("a\n└─ 9 ── 10  a (*)").links == [Link("a", "10", "a", "9")]


# ================================================================ reading: what is refused


R = "r\n"
BAD4: list[tuple[str, int]] = [  # text, the number of the line that cannot be read
    ("r\n└─ 1 ── 1  a  # the edge", 2),  # YX48
    ("r\n`- Gi1/0/1 - Gi1/0/49  a", 2),  # YX49
    ("r\n└─ Port 1 ── 1  a", 2), ("r\n└─ 1 ── Port 1  a", 2),  # YX50
    ("r\n└─ 1 ──  a", 2), ("r\n└─ 1 ── a", 2), ("r\n└─ ──  a", 2), ("r\n└─ a", 2), ("r\n└─", 2), ("r\n└─ 1 ── 1", 2),
    ("r\n└─ 1 ── 1  r (*) x", 2), ("r\n└─ 1 ── 1  r (*) (*)", 2),  # YX51
    ("two words", 1), ("r (*)", 1), ("a1\nb1 (*)", 2),  # YX52
    ("r\n└─ 1 ── 1  b1(*)", 2), ("b1(*)", 1),  # YX53
    ('"\\q"', 1), ('"a', 1), ('"a"b', 1), ('"a\tb"', 1), ('r\n└─ "\\q" ── 1  a', 2), ('r\n└─ 1 ── 1  "a', 2), ('a"b', 1),
    ('"\\u12"', 1), ("'a b'", 1),  # YX54
    ("?", 1), ("r\n└─ 1 ── 1  ?", 2),  # YX55
    ("r\n|-1 -- 1  b1", 2), ("r\n└─1 ── 1  b1", 2), ("r\n└─ 1── 1  b1", 2),  # YX57
    ("r\n├─ 1 ── 1  a\n│\n└─ 2 ── 1  b", 3), ("r\n|", 2), ("│", 1), ("r\n│  │", 2),  # YX58
    ("r\n├─ 1 ── 1  a\n│\t└─ 1 ── 1  c\n└─ 2 ── 1  b", 3), ("r\n└─ 1 ── 1  a\n\t└─ 1 ── 1  c", 3),  # YX59
    ("r\n├─ 1 ── 1  a\n│ └─ 1 ── 1  c\n└─ 2 ── 1  b", 3), ("r\n├─ 1 ── 1  a\n│   └─ 1 ── 1  c\n└─ 2 ── 1  b", 3),
    ("r\n└─ 1 ── 1  a\n    └─ 1 ── 1  c", 3), ("r\n└─ 1 ── 1  a\n  └─ 1 ── 1  c", 3),  # YX60
    ("a1\x0cb1", 1), ("a1\rb1", 1), ("a1\x0b", 1), ("a1\u2028b1", 1), ("a1\x85b1", 1), ("a1\n\x0c\nb1", 2),  # YX102
    ('"a\u2028b"', 1), ('"a\u200bb"', 1), ('r\n└─ 1 ── 1  "a\nb"', 2), ('"a\u00a0b"', 1), ('r\n└─ "\u202e1" ── 1  a', 2),  # YX103
    ("a1\n   b1", 2), ("  a1\n   b1", 2),  # YX104
    ("a1\n├- 1 -- 1  b1", 2), ("a1\n`─ 1 -- 1  b1", 2), ("a1\n|- 1 -─ 1  b1", 2), ("a1\n└─ 1 ─- 1  b1", 2), ("a1\n└─ 1 ─── 1  b1", 2),
    ("a1\n└─ 1 - 1  b1", 2), ("a1\n|─ 1 -- 1  b1", 2), ("a1\n└- 1 -- 1  b1", 2),  # YX105
    ("_a", 1), ("-a", 1), ("a│b", 1), ("a\u200bb", 1), ("a\u00a0", 1), ("r\n└─ -- ── 1  a", 2),  # Y-21
    ("r\n└─ 1\t── 1  a", 2), ("r\n└─ 1 ── 1\ta", 2), ("r\n└─\t1 ── 1  a", 2),  # a tab is not a space of the grammar (Y-30)
    ("r\n+- 1 -- 1  a", 2), ("r\n\\- 1 -- 1  a", 2), ("r\n└─ 1 → 1  a", 2),
]


@pytest.mark.parametrize("t,n", BAD4, ids=[ascii(t) for t, _ in BAD4])
def test_YX48_to_YX60_YX102_to_YX105_a_line_that_cannot_be_read(t: str, n: int) -> None:
    assert refused(t) == ym4(n, t.split("\n")[n - 1])


def test_YX61_the_indentation() -> None:
    assert refused("  r\n└─ 1 ── 1  a") == ym5(2, "└─ 1 ── 1  a")
    assert refused("  r\n  └─ 1 ── 1  a\n b") == ym5(3, " b")
    assert refused("    r\n\t└─ 1 ── 1  a") == ym5(2, "\t└─ 1 ── 1  a")
    assert refused("\tr\n        └─ 1 ── 1  a") == ym5(2, "        └─ 1 ── 1  a")


@pytest.mark.parametrize("t,n", [
    ("|- 1 -- 1  b", 1), ("\n|- 1 -- 1  b", 2), ("# c\n\n\n   └─ 1 ── 1  b\n   r", 4), ("\n\n# c\n└─ 1 ── 1  b", 4),
    ("a\n   `- 1 -- 1  b", 2), ("r\n├─ 1 ── 1  a\n│     └─ 1 ── 1  b\n└─ 2 ── 1  c", 3)], ids=range(6))
def test_YX62_a_branch_that_nothing_holds(t: str, n: int) -> None:
    assert refused(t) == ym6(n, t.split("\n")[n - 1])


def test_YX63_a_line_under_a_mark() -> None:
    assert refused("a\n├─ 1 ── 1  b\n└─ 2 ── 2  b (*)\n   └─ 3 ── 1  c") == ym7(4, "b")
    assert refused('"sw 1"\n└─ 1 ── 2  "sw 1" (*)\n   └─ 3 ── 1  c') == ym7(3, "sw 1")


def test_YX64_a_device_twice_in_full() -> None:
    assert refused("r\n├─ 1 ── 1  a\n└─ 2 ── 2  a") == ym8(3, "a", 2)
    assert refused("r\n└─ 1 ── 1  a\n   └─ 2 ── 2  r") == ym8(3, "r", 1)
    assert refused("r\n└─ 1 ── 1  a\n\na") == ym8(4, "a", 2)
    assert refused("a\n\nb\n\na") == ym8(5, "a", 1)
    assert refused("a\n└─ 1 ── 1  a") == ym8(2, "a", 1)


def test_YX65_a_mark_that_stands_nowhere_in_full() -> None:
    assert refused("r\n├─ 1 ── 1  sw1\n└─ 2 ── 2  sw2 (*)") == ym9(3, "sw2")
    assert refused("r\n├─ 1 ── 1  sw1\n└─ 2 ── 2  SW1 (*)") == ym9(3, "SW1")  # names are read to the letter
    assert refused("r\n├─ 1 ── 1  x (*)\n└─ 2 ── 2  y (*)") == ym9(2, "x")  # the first one


def test_YX66_the_first_fault_speaks() -> None:
    lines = ["r", "├─ 1 ── 1  x (*)", "├─ 2 ── 1  b", "├─ 3 - 1  c", "├─ 4 ── 1  d", "├─ 5 ── 1  e", "└─ 6 ── 1  b"]
    assert refused(text(*lines)) == ym4(4, lines[3])
    lines[3] = "├─ 3 ── 1  c"
    assert refused(text(*lines)) == ym8(7, "b", 3)
    lines[6] = "└─ 6 ── 1  f"
    assert refused(text(*lines)) == ym9(2, "x")


def test_YX67_the_number_counts_every_line() -> None:
    top = "\n# one\r\n\n   # two\n"
    assert refused(top + "r\n└─ 1 - 1  a") == ym4(6, "└─ 1 - 1  a")
    assert refused(top + "r\n# c\n└─ 1 ── 1  a\n\n\nr") == ym8(10, "r", 5)
    assert refused(top + "r\n# c\n├─ 1 ── 1  a\n# c\n") == ym12(7)
    assert refused(top + "r\n└─ 1 ── 1  a\n# c\n└─ 2 ── 1  b") == ym11(6, 8)
    assert refused(top + "r\n└─ 1 ── 1  a (*)") == ym9(6, "a")
    assert refused(top + "└─ 1 ── 1  a") == ym6(5, "└─ 1 ── 1  a")


def test_YX68_a_bad_line_in_a_message() -> None:
    line = "é\x1b[31m" + "x y" * 170
    got = refused("r\n" + line)
    assert got == ym4(2, line)
    assert got.isascii() and "\n" not in got and "\x1b" not in got and len(got) < 500
    just, more = "a " + "b" * 78, "a " + "b" * 79
    assert ascii(just) in refused(just) and ascii(more[:80]) + "." in refused(more)


def test_YX68_the_line_is_shown_as_it_stands() -> None:
    """My reading of LINE: the line without its line end alone, so its spaces at both ends are shown."""
    assert refused("  r\n  a b \t\r\n") == ym4(2, "  a b \t")


# ================================================================ damaged texts

DAMAGED = ["core-1", "├─ Te1/0/2 ── Te1/0/1  dist-1", "│  └─ Gi1/0/1 ── Gi1/0/49  access-1", "└─ Te1/0/10 ── Te1/0/1  dist-2",
           "   └─ Gi1/0/11 ── Gi1/0/49  access-4"]


def test_YX42_a_bar_that_does_not_fit() -> None:
    assert refused("r\n├─ 1 ── 1  a\n   └─ 1 ── 1  c\n└─ 2 ── 1  b") == ym13(3, "   └─ 1 ── 1  c")
    assert refused("r\n└─ 1 ── 1  a\n│  ├─ 1 ── 1  c\n│  └─ 2 ── 1  d") == ym13(3, "│  ├─ 1 ── 1  c")
    deep = ["r", "├─ 1 ── 1  a", "│  ├─ 1 ── 1  b", "│  │  └─ 1 ── 1  c", "│  │     └─ 1 ── 1  d", "│  └─ 2 ── 1  e", "└─ 2 ── 1  f"]
    reads(text(*deep), "r 1 - a 1; a 1 - b 1; b 1 - c 1; c 1 - d 1; a 2 - e 1; r 2 - f 1")
    for i, line in ((4, "│        └─ 1 ── 1  d"), (4, "│  │  │  └─ 1 ── 1  d"), (3, "│     └─ 1 ── 1  c"), (4, "   │     └─ 1 ── 1  d")):
        assert refused(text(*deep[:i], line, *deep[i + 1:])) == ym13(i + 1, line)


def test_YX93_the_line_of_a_device_lost() -> None:
    assert refused(text(*DAMAGED[:3], DAMAGED[4])) == ym13(4, DAMAGED[4])


def test_YX94_a_first_line_lost() -> None:
    lines = E5.split("\n")
    assert refused(text(*lines[:4], *lines[5:])) == ym14(5, "└─ 1 ── 1  b1")
    assert refused(text(*lines[:3], *lines[5:])) == ym11(3, 4)


def test_YX95_the_spaces_at_the_left_lost() -> None:
    assert refused(text(*(x.lstrip() for x in DAMAGED))) == ym11(4, 5)


def test_YX96_a_jump_of_two_depths() -> None:
    lines = ["r", "├─ 1 ── 1  a", "│  └─ 1 ── 1  b", "└─ 2 ── 1  c", "      └─ 1 ── 1  d"]
    assert refused(text(*lines)) == ym6(5, lines[4])


def test_YX97_one_more_line_after_a_last_one() -> None:
    assert refused("r\n└─ 1 ── 1  a\n   ├─ 1 ── 1  b\n   └─ 2 ── 1  c\n└─ 2 ── 1  d") == ym11(2, 5)
    assert refused("r\n└─ 1 ── 1  a\n   └─ 1 ── 1  b\n├─ 2 ── 1  d\n└─ 3 ── 1  e") == ym11(2, 4)


def test_YX98_a_middle_line_that_nothing_follows() -> None:
    assert refused("r\n├─ 1 ── 1  a") == ym12(2)
    assert refused("r\n├─ 1 ── 1  a\n\nz") == ym12(2)
    assert refused("r\n├─ 1 ── 1  a\nz") == ym12(2)
    assert refused("r\n├─ 1 ── 1  a\n│  ├─ 1 ── 1  b\n└─ 2 ── 1  c") == ym12(3)
    assert refused("r\n├─ 1 ── 1  a\n│  ├─ 1 ── 1  b") == ym12(2)


def test_YX99_an_empty_line_inside_a_tree() -> None:
    lines = PLAN.split("\n")
    assert refused(text(*lines[:2], "", *lines[2:])) == ym14(4, lines[2])
    assert refused(text(*lines[:2], " \t", *lines[2:])) == ym14(4, lines[2])
    reads(text(*lines[:2], "# here", *lines[2:]), NET3)
    assert refused(text(*lines[:2], "", "# here", *lines[2:])) == ym14(5, lines[2])
    assert refused(text(*lines[:2], "# here", "", *lines[2:])) == ym14(5, lines[2])


def test_YX100_a_stated_limit_a_wrong_link_is_read() -> None:
    lines = ["r", "├─ 1 ── 1  a", "├─ 2 ── 1  b", "│  └─ 2 ── 1  c", "└─ 3 ── 1  d"]
    reads(text(*lines), "r 1 - a 1; r 2 - b 1; b 2 - c 1; r 3 - d 1")
    reads(text(*lines[:2], *lines[3:]), "r 1 - a 1; a 2 - c 1; r 3 - d 1")


def test_YX101_a_text_cut_between_two_lines() -> None:
    reads(text(*DAMAGED[:1]), "", "core-1")
    assert refused(text(*DAMAGED[:2])) == ym12(2)
    assert refused(text(*DAMAGED[:3])) == ym12(2)
    reads(text(*DAMAGED[:4]), "core-1 Te1/0/2 - dist-1 Te1/0/1; dist-1 Gi1/0/1 - access-1 Gi1/0/49; core-1 Te1/0/10 - dist-2 Te1/0/1")


def test_Y31_the_order_of_the_faults_of_one_line() -> None:
    """YM5, YM4, YM14, YM6, YM13, YM12, YM11, YM7, YM8: for each neighbouring pair that one line can hold."""
    assert refused("  r\n a b") == ym5(2, " a b")  # YM5 before YM4
    assert refused("r\n\n└─ 1 - 1  a") == ym4(3, "└─ 1 - 1  a")  # YM4 before YM14
    assert refused("r\n\n      └─ 1 ── 1  a") == ym14(3, "      └─ 1 ── 1  a")  # YM14 before YM6
    line = "      └─ 1 ── 1  a"
    assert refused("r\n├─ 1 ── 1  b\n" + line) == ym6(3, line)  # YM6 before YM13
    line = "      └─ 2 ── 1  d"
    assert refused(f"r\n├─ 1 ── 1  a\n│  ├─ 1 ── 1  b\n│  │  ├─ 1 ── 1  c\n{line}") == ym13(5, line)  # YM13 before YM12
    assert refused("r\n└─ 1 ── 1  a\n   ├─ 1 ── 1  b\n└─ 2 ── 1  c") == ym12(3)  # YM12 before YM11
    assert refused("r\n└─ 1 ── 1  r (*)\n   └─ 1 ── 1  b\n   └─ 2 ── 1  c") == ym7(3, "r")  # an earlier line speaks first
    assert refused("r\n└─ 1 ── 1  a\n└─ 2 ── 1  a") == ym11(2, 3)  # YM11 before YM8
    assert refused("r\n└─ 1 ── 2  r (*)\n   └─ 3 ── 1  r") == ym7(3, "r")  # YM7 before YM8
    assert refused("r\n├─ 1 ── 1  a\nr") == ym12(2)  # YM12 before YM8, on a line that starts a tree
    assert refused("r\n├─ 1 ── 1  x (*)") == ym12(2)  # YM12 of the last tree before YM9
    assert refused("r\n├─ 1 ── 1  a\n\n│  └─ 1 ── 1  b") == ym14(4, "│  └─ 1 ── 1  b")  # YM14 before YM12


def test_YX107_every_message_is_ascii() -> None:
    e = "é\u202e"
    q = '"é\\u202e"'
    cases = {
        f"é\n├─ 1 ── 1  {q}\n└─ 2 ── 2  {q} (*)\n   └─ 3 ── 1  c": ym7(4, e),
        f"é\n├─ 1 ── 1  {q}\n└─ 2 ── 2  {q}": ym8(3, e, 2),
        f"é\n└─ 2 ── 2  {q} (*)": ym9(2, e),
        "é\n└─ é ── 1  a\n└─ é ── 1  b": ym11(2, 3),
        "é\n├─ é ── 1  a": ym12(2),
        "é\n├─ 1 ── 1  a\n   └─ é ── 1  b\n└─ 2 ── 1  c": ym13(3, "   └─ é ── 1  b"),
        "é\n\n└─ é ── 1  a": ym14(3, "└─ é ── 1  a"),
        "└─ é ── 1  a": ym6(1, "└─ é ── 1  a"),
        "  é\né": ym5(2, "é"),
    }
    for t, want in cases.items():
        got = refused(t)
        assert got == want and got.isascii() and got.isprintable()


@pytest.mark.parametrize("n", ["\x7f", "a\nb", 'a"b', "\ud800"], ids=ascii)
def test_Y22_a_name_in_a_message(n: str) -> None:
    q = json.dumps(n).replace("\x7f", "\\u007f")
    assert refused(f"r\n└─ 1 ── 1  {q} (*)") == ym9(2, n)


@pytest.mark.parametrize("part", range(4))
def test_Y31_never_another_error(part: int) -> None:
    """A damaged text reads or gives one of our errors, with a line that exists: nothing else comes out."""
    rng = random.Random(part)
    signs = list("│├└─|`- \t\n\r\"\\?(*)#a1é\u2028\x00\ud800\ufeff")
    for _ in range(1500):
        t = random_net(rng).tree(None, rng.random() < .5)
        for _ in range(rng.randint(1, 4)):
            i = rng.randrange(len(t) + 1)
            t = t[:i] + rng.choice(["", rng.choice(signs), rng.choice(signs) * 3]) + t[i + rng.randint(0, 3):]
        try:
            u = read(t)
        except ValueError as e:
            got = str(e)
            m = re.match(r"Topology\.read(?:, line (\d+))?: ", got)
            assert type(e) is ValueError and m and got.isascii() and "\n" not in got
            assert m[1] is None and got == YM3 or 1 <= int(m[1] or 0) <= t.count("\n") + 1
        else:
            assert shape(read(u.tree())) == (u.nodes, u.links)


# ================================================================ files, and what does not change


def test_YX108_save_does_not_write_a_text(tmp_path: Path) -> None:
    p = tmp_path / "plan.txt"
    with pytest.raises(ValueError) as e:
        read(PLAN).save(str(p))
    assert str(e.value) == f"'{p}': a topology is saved as .json, .csv or .dot."
    assert not p.exists()


def test_YX109_no_equality() -> None:
    t = T(NET3)
    copy = read(t.tree())
    assert t == t and not t == copy and t != copy
    assert {t: 1}[t] == 1 and len({t, copy}) == 2


def test_YX111_a_file_in_utf_16(tmp_path: Path) -> None:
    p = tmp_path / "plan.txt"
    p.write_bytes(T(NET1, "spare-sw9").tree("edge-rt1", True).replace("\n", "\r\n").encode("utf-16"))
    with pytest.raises(UnicodeDecodeError):
        read(p.read_text(encoding="utf-8"))
    assert shape(read(p.read_text(encoding="utf-16"))) == shape(T(NET1, "spare-sw9"))


def test_Y8_a_file_written_by_the_program(tmp_path: Path) -> None:
    p = tmp_path / "plan.txt"
    p.write_text(E1, encoding="utf-8")
    assert p.read_bytes().count("├─".encode()) == 5
    assert shape(read(p.read_text(encoding="utf-8"))) == shape(T(NET1, "spare-sw9"))


@pytest.mark.parametrize("what", [Path("plan.txt"), b"a1", None, 7])
def test_section_7_what_is_not_a_text(what: Any) -> None:
    call: Any = Topology.read  # outside the block: the name itself must exist
    with pytest.raises((AttributeError, TypeError)):
        call(what)
