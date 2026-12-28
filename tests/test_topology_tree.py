"""A topology as a text, read back, and two topologies compared (DESIGN.md 91.27). The YX numbers are its cases.

Every answer is a saved one or a topology made by hand. No socket, nothing connects.
"""
from __future__ import annotations

import io
import os
import pickle
import random
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from bogolang.device import Device
from bogolang.net import IP
from bogolang.snapshot import Snapshot, compare
from bogolang.topology import Link, Topology, TopologyDiff, topology
from conftest import PROJECT, build_and_run, in_main, make_build

HERE = Path(__file__).parent


def net(links: str, nodes: str = "", failed: list[tuple[str, str]] | None = None) -> Topology:
    """"a1 1 b1 2, a1 2 c1 1": four words for one link. "-" is an empty port."""
    found = [Link(*("" if w == "-" else w for w in k.split())) for k in links.split(",") if k.strip()]
    return Topology(nodes.split(), found, failed or [])


def reads(text: str) -> list[str]:
    """The links of a text, as net() writes them, then the devices without one."""
    t = Topology.read(text)
    ends = {n for k in t.links for n in (k.a, k.b)}
    return [" ".join(w or "-" for w in k) for k in t.links] + [n for n in t.nodes if n not in ends]


def refused(text: str) -> tuple[str, int]:
    """The message of the error, by the number of the contract, and the line it names."""
    with pytest.raises(ValueError) as e:
        Topology.read(text)
    said = str(e.value)
    assert said.isascii() and said.isprintable(), said  # YX107: also with an e acute in the text
    if said == "Topology.read: this text holds no device.":
        return "YM3", 0
    head, _, rest = said.partition(": ")
    kinds = {"this line cannot be read": "YM4", "this line starts further left": "YM5", "no device above": "YM6",
             "the line above it marks": "YM7", "this line has the sign of a last": "YM11",
             "this line has the sign of a middle": "YM12", "the bars at the left": "YM13", "an empty line stands": "YM14"}
    kind = next((v for k, v in kinds.items() if rest.startswith(k)),
                "YM8" if " is already shown in full on line " in rest else "YM9" if "stands nowhere in full" in rest else rest)
    assert head.startswith("Topology.read, line ")
    return kind, int(head.removeprefix("Topology.read, line "))


# --- the texts of section 4 --------------------------------------------------------------------

E1 = net("core-sw1 Te1/1/1 core-sw2 Te1/1/1, core-sw1 Te1/1/2 core-sw2 Te1/1/2, core-sw1 Te1/0/1 dist-sw1 Te1/0/1, "
         "core-sw2 Te1/0/1 dist-sw1 Te1/0/2, dist-sw1 Gi1/0/2 access-sw2 Gi1/0/49, "
         "dist-sw1 Gi1/0/10 access-sw10 Gi1/0/49, core-sw1 Gi1/0/48 edge-rt1 Gi0/0/0", "spare-sw9")
T1 = """\
core-sw1
├─ Gi1/0/48 ── Gi0/0/0  edge-rt1
├─ Te1/0/1 ── Te1/0/1  dist-sw1
│  ├─ Gi1/0/2 ── Gi1/0/49  access-sw2
│  ├─ Gi1/0/10 ── Gi1/0/49  access-sw10
│  └─ Te1/0/2 ── Te1/0/1  core-sw2 (*)
├─ Te1/1/1 ── Te1/1/1  core-sw2
└─ Te1/1/2 ── Te1/1/2  core-sw2 (*)

spare-sw9"""
T2 = """\
edge-rt1
`- Gi0/0/0 -- Gi1/0/48  core-sw1
   |- Te1/0/1 -- Te1/0/1  dist-sw1
   |  |- Gi1/0/2 -- Gi1/0/49  access-sw2
   |  |- Gi1/0/10 -- Gi1/0/49  access-sw10
   |  `- Te1/0/2 -- Te1/0/1  core-sw2 (*)
   |- Te1/1/1 -- Te1/1/1  core-sw2
   `- Te1/1/2 -- Te1/1/2  core-sw2 (*)

spare-sw9"""
RING = net("a1 Gi0/1 b1 Gi0/2, b1 Gi0/1 c1 Gi0/2, c1 Gi0/1 d1 Gi0/2, d1 Gi0/1 a1 Gi0/2")
T3 = """\
a1
├─ Gi0/1 ── Gi0/2  b1
│  └─ Gi0/1 ── Gi0/2  c1
└─ Gi0/2 ── Gi0/1  d1
   └─ Gi0/2 ── Gi0/1  c1 (*)"""
T11 = """\
c1
├─ Gi0/1 ── Gi0/2  d1
│  └─ Gi0/1 ── Gi0/2  a1
└─ Gi0/2 ── Gi0/1  b1
   └─ Gi0/2 ── Gi0/1  a1 (*)"""
E4 = net("r1 Gi0/1 s1 Gi0/9, r1 Gi0/2 s2 Gi0/9, s1 Gi0/2 s2 Gi0/2")
T4 = """\
r1
├─ Gi0/1 ── Gi0/9  s1
│  └─ Gi0/2 ── Gi0/2  s2 (*)
└─ Gi0/2 ── Gi0/9  s2"""
E5 = net("a1 1 b1 1, m1 1 n1 1, m1 2 o1 1", "z10 z2")
T5 = """\
m1
├─ 1 ── 1  n1
└─ 2 ── 1  o1

a1
└─ 1 ── 1  b1

z2

z10"""
E6 = Topology([], [Link("sw 1", "", "é", "Port 1"), Link("é", "1", "é", "2")], [])
T6 = 'é\n├─ 1 ── 2  é (*)\n└─ "Port 1" ── ?  "sw 1"'
T6A = '"\\u00e9"\n|- 1 -- 2  "\\u00e9" (*)\n`- "Port 1" -- ?  "sw 1"'
E8 = net("a1 Gi0/1 c1 Gi0/1, a1 Gi0/1 b1 Gi0/1")
E12 = net("a1 1 b1 1, z1 1 z1 2")
T12 = "a1\n└─ 1 ── 1  b1\n\nz1\n└─ 1 ── 2  z1 (*)"

TEXTS = [(E1, None, False, T1), (E1, "core-sw1", False, T1), (E1, "edge-rt1", True, T2), (RING, "a1", False, T3),
         (RING, "c1", False, T11), (E4, "r1", False, T4), (E5, None, False, T5), (E6, None, False, T6),
         (E6, None, True, T6A), (net("", "a1"), None, False, "a1"),
         (E8, "a1", False, "a1\n├─ Gi0/1 ── Gi0/1  b1\n└─ Gi0/1 ── Gi0/1  c1"), (E12, None, False, T12)]


@pytest.mark.parametrize("t, root, ascii_, text", TEXTS, ids=range(len(TEXTS)))
def test_YX1_to_10_33_106_the_texts_of_the_contract(t: Topology, root: str | None, ascii_: bool, text: str) -> None:
    assert t.tree(root, ascii_) == text
    u = Topology.read(text)
    ends = [n for k in t.links for n in (k.a, k.b)]
    assert u.nodes == sorted({*t.nodes, *ends}) and len(u.links) == len(t.links)
    assert not compare(u, t) and u.failed == [] and u.addresses == {}


def test_YX7_root_of_another_part() -> None:
    assert E5.tree("z10").split("\n\n") == ["z10", *T5.split("\n\n")[:2], "z2"]


def test_YX11_13_14_15_16_the_order_of_lines() -> None:
    assert net("a1 Gi1/0/10 b1 1, a1 Te1/0/1 c1 1, a1 Gi1/0/2 d1 1, a1 - e1 1").tree("a1", True).split("\n")[1:] == [
        "|- ? -- 1  e1", "|- Gi1/0/2 -- 1  d1", "|- Gi1/0/10 -- 1  b1", "`- Te1/0/1 -- 1  c1"]
    assert net("b1 2 a1 2, a1 1 b1 1, a1 3 b1 3").tree("a1", True) == "a1\n|- 1 -- 1  b1\n|- 2 -- 2  b1 (*)\n`- 3 -- 3  b1 (*)"
    assert net("a1 2 a1 1", "b1").tree(ascii=True) == "a1\n`- 1 -- 2  a1 (*)\n\nb1"
    assert net("a1 1 b1 1, b1 1 a1 1").tree(ascii=True) == "a1\n|- 1 -- 1  b1\n`- 1 -- 1  b1 (*)"


def test_YX12_32_the_input_order_changes_nothing_and_nothing_is_changed() -> None:
    turned = Topology(E1.nodes[::-1], [Link(k.b, k.b_port, k.a, k.a_port) for k in E1.links[::-1]], [])
    before = pickle.dumps(E1)
    assert turned.tree() == T1 == E1.tree()
    assert pickle.dumps(E1) == before


def test_YX17_18_19_20_devices_and_refusals() -> None:
    assert net("a1 1 b1 1", "", [("c1", "timed out")]).tree(ascii=True) == "a1\n`- 1 -- 1  b1\n\nc1"
    assert Topology([], [], [("c1", "x")]).tree() == "c1"
    assert Topology(["sw1.a.example"], [], [("sw1.b.example", "x")]).tree() == "sw1.a.example\n\nsw1.b.example"  # YX29
    with pytest.raises(ValueError, match=r"^tree: the topology holds no device\. There is nothing to show\.$"):
        Topology([], [], []).tree()
    for root in ("nope", "A1", ""):
        with pytest.raises(ValueError, match=f"^'{root}' is not a node of this topology\\.$"):
            net("a1 1 b1 1").tree(root)


ODD = ["(*)", "x (*)", "b1(*)", "?", "──", "--", "├─ x", "#1", '"', "\\", "sw 1", " a", "a ", "+-", "a\nb", "a\tb", "a\u2028b",
       "a\u00a0b", "a\u202eb", "a\x7fb", "a\x1bb", "a\ud800b", "é東 1", "\ufeffa", "a\rb"]
PLAIN = ["é東", "Gi1/0/1", "Te1/0/10", "0", "x" * 300, "Port-channel1.5", "a\\b"]


@pytest.mark.parametrize("ascii_", [False, True])
@pytest.mark.parametrize("name", ODD + PLAIN)
def test_YX21_to_25_a_name_is_quoted_when_it_must_be(name: str, ascii_: bool) -> None:
    text = Topology([], [Link("a1", name, name, "")], []).tree("a1", ascii_)
    assert text.count("\n") == 1 and text.replace("\n", "").isprintable()
    assert ('"' in text) == (name in ODD or ascii_ and not name.isascii())
    assert text.isascii() or not ascii_
    assert Topology.read(text).links == [min(Link("a1", name, name, ""), Link(name, "", "a1", name))]


def test_YX22_23_how_a_sign_is_written() -> None:
    def shown(name: str, ascii_: bool = False) -> str:
        return Topology([name], [], []).tree(ascii=ascii_)

    assert [shown("a\nb"), shown("a\tb"), shown("é\u2028"), shown("a\x7f")] == [
        r'"a\nb"', r'"a\tb"', r'"\u00e9\u2028"', r'"a\u007f"']
    assert [shown("é東"), shown("é東 1"), shown("é東", True), shown("é東 1", True)] == [
        "é東", '"é東 1"', r'"\u00e9\u6771"', r'"\u00e9\u6771 1"']
    assert [shown(""), shown("?")] == ['""', '"?"']


def mesh(n: int) -> Topology:
    return Topology([], [Link(f"pe{i}", f"Gi0/{j}", f"pe{j}", f"Gi0/{i}") for i in range(1, n + 1)
                         for j in range(i + 1, n + 1)], [])


def test_YX27_28_a_mesh_and_a_long_chain() -> None:
    lines = mesh(20).tree().split("\n")
    assert len(lines) == 191 and sum(x.endswith(" (*)") for x in lines) == 171
    chain = Topology([], [Link(f"hop{i}", "1", f"hop{i + 1}", "2") for i in range(1, 2000)], [])
    text = chain.tree("hop1")
    assert text.count("\n") == 1999 and not compare(Topology.read(text), chain)


def test_YX30_the_terminal_plays_no_part(monkeypatch: pytest.MonkeyPatch) -> None:
    for out in (io.TextIOWrapper(io.BytesIO(), encoding="cp1252"), None):
        monkeypatch.setattr(sys, "stdout", out)
        assert E1.tree() == T1
    monkeypatch.undo()


def test_YX34_133_134_random_networks() -> None:
    rnd = random.Random(5)
    names = [*ODD, *PLAIN, "", "sw1", "SW1.example.net", "b1", "c1"]
    for _ in range(2000):
        some = rnd.sample([n for n in names if n], rnd.randint(1, 8))
        t = Topology(some, [Link(rnd.choice(some), rnd.choice(names), rnd.choice(some), rnd.choice(names))
                            for _ in range(rnd.randint(0, 10))], [])
        root, ascii_ = rnd.choice([None, *some]), rnd.random() < 0.5
        text = t.tree(root, ascii_)
        u = Topology.read(text)
        assert u.nodes == sorted(some)
        assert u.links == sorted(min(k, Link(k.b, k.b_port, k.a, k.a_port)) for k in t.links)
        assert u.tree(root, ascii_) == text and not compare(u, t)
        # two networks, exchanged, and in another input order
        few = ["sw1", "SW1.example.net", "b1", "B1", "192.0.2.5", "2001:db8::1"]
        a, b = (Topology([], [Link(rnd.choice(few), rnd.choice("12"), rnd.choice(few), rnd.choice(["1", "2", ""]))
                              for _ in range(rnd.randint(0, 5))], [("b1", "x")] if rnd.random() < 0.3 else []) for _ in "ab")
        there, back = compare(a, b), compare(b, a)
        assert (there.links_added, there.links_removed, there.nodes_added, there.nodes_removed) == (
            back.links_removed, back.links_added, back.nodes_removed, back.nodes_added)
        # the order of the pairs is that of their link of before, so it can change (Y-38)
        assert Counter((y, x) for x, y in there.links_changed) == Counter(back.links_changed)
        assert Counter(there.links_not_read) == Counter(back.links_not_read)
        for x in (a, b):
            rnd.shuffle(x.links)
        assert str(compare(a, b)) == str(there)


@pytest.mark.parametrize("folder, names", [("ipv6_lab", ("R1", "R2")),
                                           ("page_outputs/neighbors/saved", ("core-sw1", "access-sw2"))])
def test_YX35_from_saved_answers(folder: str, names: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(HERE / folder))
    texts = set()
    for ips in (("192.0.2.1", "192.0.2.2"), ("2001:db8::1", "2001:db8::2")):  # the family of the device plays no part
        t = topology([Device(name=n, ip=IP(i), platform="iosxe") for n, i in zip(names, ips)])
        assert t.links and t.failed == []
        u = Topology.read(t.tree())
        assert (u.nodes, u.links) == (t.nodes, t.links) and str(compare(u, t)) == "No difference."
        texts.add(t.tree())
    assert len(texts) == 1


# --- reading ------------------------------------------------------------------------------------

PLANT = "core-1\n├─ Te1/0/2 ── Te1/0/1  dist-1\n│  └─ Gi1/0/1 ── Gi1/0/49  access-1\n" \
        "└─ Te1/0/10 ── Te1/0/1  dist-2\n   └─ Gi1/0/11 ── Gi1/0/49  access-4"
B1 = ["a1 1 b1 1"]


@pytest.mark.parametrize("text, links", [
    ("a1\r\n`- 1 -- 1  b1\r\n", B1), ("a1\n`- 1 -- 1  b1\r", B1), ("\ufeffa1 \t\n`- 1 -- 1  b1  \t\n", B1),  # YX36
    ('\n    # both\n    a1\n    |- 1 -- 1  b1\n    `- 2 -- "x"  c1\n', ["a1 1 b1 1", "a1 2 c1 x"]),  # YX37
    ("\ta1\n\t`- 1 -- 1  b1", B1), ("  # x\na1\n#\n      # y\n`- 1 -- 1  b1", B1),  # YX38, YX47, YX99
    ("a1\n|- 1 ── 1  b1\n└─ 2 -- 1  c1", ["a1 1 b1 1", "a1 2 c1 1"]),  # YX39
    ("a1\n`-   1   --  1 b1", B1), ("a1\n`- 1 -- 1    b1", B1),  # YX40
    ("a1\n|- 1 -- 1  b1\n`- 2 -- 1  c1", ["a1 1 b1 1", "a1 2 c1 1"]),  # YX41
    ("a1\n`- 1 -- 1  b1\n   |- 3 -- 1  d1 (*)\n   `- 2 -- 1  c1\n      `- 2 -- 2  d1", ["a1 1 b1 1", "b1 2 c1 1", "b1 3 d1 1", "c1 2 d1 2"]),
    ("a1\nb1", ["a1", "b1"]), ("a1\n\n\nb1\n\n", ["a1", "b1"]),  # YX45
    ('a1\n`- ? -- ""  "core-sw1"', ["a1 - core-sw1 -"]),  # YX56, YX69
    ("a1\n`- GigabitEthernet1/0/1 -- 1  b1", ["a1 GigabitEthernet1/0/1 b1 1"]),  # YX70
    ("a1\n|- 1 -- 1  b1\n`- 1 -- 1  b1 (*)", B1 * 2),  # YX71
    ("r\n├─ 1 ── 1  a\n│  └─ 2 ── 1  c\n└─ 3 ── 1  d", ["a 1 r 1", "a 2 c 1", "d 1 r 3"]),  # YX100, a stated limit
    ("\n".join(PLANT.split("\n")[:4]), ["access-1 Gi1/0/49 dist-1 Gi1/0/1", "core-1 Te1/0/10 dist-2 Te1/0/1",
                                       "core-1 Te1/0/2 dist-1 Te1/0/1"]),  # YX101
])
def test_read(text: str, links: list[str]) -> None:
    assert reads(text) == links


L = "a1\n`- 1 -- 1  b1"


@pytest.mark.parametrize("text, kind, line", [
    ("", "YM3", 0), (" \n\t\n", "YM3", 0), ("# a1\n  # b", "YM3", 0),  # YX46
    (L + " # x", "YM4", 2), ("a1\n`- 1 - 1  b1", "YM4", 2), ("a1\n`- Port 1 -- 1  b1", "YM4", 2),  # YX48 to YX50
    ("a1\n`- 1 --  b1", "YM4", 2), ("a1\n`-  b1", "YM4", 2), (L + " (*) x", "YM4", 2), (L + " (*", "YM4", 2),  # YX51
    ("a1 b1", "YM4", 1), ("a1 (*)", "YM4", 1), (L + "(*)", "YM4", 2),  # YX52, YX53
    ('"\\q"', "YM4", 1), ('"a', "YM4", 1), ('"a"b', "YM4", 1), ('"a\tb"', "YM4", 1),  # YX54
    ("?", "YM4", 1), ("a1\n`- 1 -- 1  ?", "YM4", 2), ("a1\n|-1 -- 1  b1", "YM4", 2), ("a1\n│", "YM4", 2),  # YX55, 57, 58
    ("a1\n|- 1 -- 1  b1\n|\t`- 1 -- 1  c1", "YM4", 3), ("a1\n|- 1 -- 1  b1\n| `- 1 -- 1  c1", "YM4", 3),  # YX59, YX60
    ("a1\n|- 1 -- 1  b1\n|   `- 1 -- 1  c1", "YM4", 3), ("a1\x0cb1", "YM4", 1), ("a1\rb1", "YM4", 1),  # YX60, YX102
    ('"a\u2028b"', "YM4", 1), ('"a\u200bb"', "YM4", 1), ('a1\n`- 1 -- 1  "b\nc"', "YM4", 2), ("a1\n   b1", "YM4", 2),  # YX103, 104
    ("a1\n├- 1 -- 1  b1", "YM4", 2), ("a1\n`─ 1 -- 1  b1", "YM4", 2), ("a1\n`- 1 -─ 1  b1", "YM4", 2),  # YX105
    (L + ' "x', "YM4", 2), (L + ' (*) "', "YM4", 2), ('a1 "', "YM4", 1),
    ("a1\n├─", "YM4", 2), ("a1\n`- 1 -- 1  b1  c1  d1", "YM4", 2),
    ("  a1\n `- 1 -- 1  b1", "YM5", 2), ("  a1\n\t`- 1 -- 1  b1", "YM5", 2),  # YX61
    ("`- 1 -- 1  b1", "YM6", 1), ("\n\n`- 1 -- 1  b1", "YM6", 3), ("a1\n   `- 1 -- 1  b1", "YM6", 2),  # YX62
    ("r\n├─ 1 ── 1  a\n│  └─ 1 ── 1  b\n└─ 2 ── 1  c\n      └─ 1 ── 1  d", "YM6", 5),  # YX96
    ("a1\n`- 1 -- 1  b1 (*)\n   `- 2 -- 1  c1", "YM7", 3),  # YX63
    (L + "\n   `- 2 -- 2  a1", "YM8", 3), ("a1\n|- 1 -- 1  b1\n`- 2 -- 2  b1", "YM8", 3), ("a1\n\na1", "YM8", 3),  # YX64
    ("a1\n|- 1 -- 1  b1\n`- 2 -- 2  bb1 (*)", "YM9", 3),  # YX65
    ("a\n|- 1 -- 1  zz (*)\n|- 2 -- 1  b\n|- 3 - 1  c\n|- 4 -- 1  d\n|- 5 -- 1  e\n`- 6 -- 1", "YM4", 4),  # YX66
    ("# x\n\na1\n# y\n`- 1 - 1  b1", "YM4", 5),  # YX67
    ("a1\n`- 1 -- 1  b1\n`- 2 -- 1  c1", "YM11", 2),  # YX41
    (PLANT.replace("│", " "), "YM13", 3), (PLANT.replace("\n   └", "\n│  └"), "YM13", 5),  # YX42
    (L + "\n   |- 1 -- 1  c1\n   |  |- 1 -- 1  d1\n   |     `- 1 -- 1  e1", "YM13", 5),  # YX42, the second column only
    (PLANT.replace("└─ Te1/0/10 ── Te1/0/1  dist-2\n", ""), "YM13", 4),  # YX93
    (T5.replace("a1\n", ""), "YM14", 5), (T5.replace("\na1\n", ""), "YM11", 3),  # YX94
    ("\n".join(x.lstrip() for x in PLANT.split("\n")), "YM11", 4),  # YX95
    ("a\n`- 1 -- 1  b\n   `- 2 -- 1  c\n`- 2 -- 1  d", "YM11", 2),  # YX97
    ("a\n|- 1 -- 1  b", "YM12", 2), ("a\n|- 1 -- 1  b\n\nc", "YM12", 2),  # YX98
    ("a\n|- 1 -- 1  b\n|  |- 2 -- 1  c\n`- 2 -- 1  d", "YM12", 3), ("r\n├─ 1 ── 1  a\n│  ├─ 1 ── 1  b", "YM12", 2),
    ("a\n|- 1 -- 1  b\n\n`- 2 -- 1  c", "YM14", 4), ("a\n\n# x\n`- 1 -- 1  b", "YM14", 4),  # YX99
    ("\n".join(PLANT.split("\n")[:2]), "YM12", 2), ("\n".join(PLANT.split("\n")[:3]), "YM12", 2),  # YX101
    ("é\n`- 1 -- 1  é", "YM8", 2), ("é\n`- 1 -- 1  東 (*)\n   `- 1 -- 1  x", "YM7", 3), ("é\n`- 1 -- 1  東 (*)", "YM9", 2),  # YX107
])
def test_read_refuses(text: str, kind: str, line: int) -> None:
    assert refused(text) == (kind, line)


def test_the_words_of_the_messages() -> None:
    """One text for each message of section 7, to the letter."""
    said = {}
    for text in ("a1\n`- é - 1  b1", "  a1\nb1", "`- 1 -- 1  b1", "é\n`- 1 -- 1  b1 (*)\n   `- 2 -- 1  c1", "a1\n\na1",
                 "é\n`- 1 -- 1  東 (*)", "a1\n`- 1 -- 1  b1\n`- 2 -- 1  c1", "a1\n|- 1 -- 1  b1",
                 "a1\n|- 1 -- 1  b1\n   `- 1 -- 1  c1", "a1\n\n`- 1 -- 1  b1"):
        with pytest.raises(ValueError) as e:
            Topology.read(text)
        said[refused(text)[0]] = str(e.value)
    assert said == {
        "YM4": r"Topology.read, line 2: this line cannot be read: '`- \xe9 - 1  b1'. A link is written as  |- Gi1/0/1 -- "
               "Gi1/0/49  access-sw2  and a device that starts a tree as its name alone. A name with a space or a sign "
               'such as " stands in double quotes.',
        "YM5": "Topology.read, line 2: this line starts further left than the first device, or with other spaces: 'b1'. "
               "Give every line the same indentation.",
        "YM6": "Topology.read, line 1: no device above holds this branch: '`- 1 -- 1  b1'. A branch stands three signs to "
               "the right of the branch of its device.",
        "YM7": 'Topology.read, line 3: the line above it marks "b1" with (*), so no link can hang there. Write it where '
               '"b1" stands without (*).',
        "YM8": 'Topology.read, line 3: "a1" is already shown in full on line 1. Write (*) after it here.',
        "YM9": r'Topology.read, line 2: "\u6771" (*) stands nowhere in full. Is the name right? Else take (*) away on '
               "one of its lines.",
        "YM11": "Topology.read, line 2: this line has the sign of a last line (`-), but line 3 is one more link of the same "
                "device. Write the sign of a middle line (|-) on line 2, and bars under it. Or a line is missing between "
                "the two.",
        "YM12": "Topology.read, line 2: this line has the sign of a middle line (|-), but no more link of the same device "
                "follows. Write the sign of a last line (`-). Or lines are missing after it.",
        "YM13": "Topology.read, line 3: the bars at the left do not fit the lines above: '   `- 1 -- 1  c1'. Under a "
                "middle line (|-) stands a bar, under a last line (`-) three spaces. Or a line is missing above.",
        "YM14": "Topology.read, line 3: an empty line stands before this branch: '`- 1 -- 1  b1'. An empty line ends a tree, "
                "and the next tree starts with a device alone. Take the empty line away, or write the missing device."}


def test_YX68_a_long_bad_line_is_cut() -> None:
    with pytest.raises(ValueError) as e:
        Topology.read("a1\n`- é\x1b" + "x " * 250)
    assert "'`- \\xe9\\x1b" + "x " * 37 + "x'. A link" in str(e.value)


def test_YX72_73_108_109_the_result_is_a_plain_topology(tmp_path: Path) -> None:
    class Mine(Topology):
        def __init__(self, site: str) -> None:
            super().__init__([], [], [])

    t = Mine.read(L)
    assert type(t) is Topology and t.failed == [] and t.addresses == {} and t.addresses is not Topology.read(L).addresses
    assert t.path("b1", "a1") == ["b1", "a1"] and t.neighbors_of("a1") == ["b1"]
    t.save(str(tmp_path / "t.json"))
    t.draw(str(tmp_path / "t.svg"))
    with pytest.raises(ValueError, match=r"a topology is saved as \.json, \.csv or \.dot\."):
        t.save(str(tmp_path / "plan.txt"))
    assert not (tmp_path / "plan.txt").exists()
    assert t == t and t != Topology.read(L) and {t: 1}[t] == 1


def test_YX111_a_file_in_utf_16(tmp_path: Path) -> None:
    (tmp_path / "plan.txt").write_text(T2, encoding="utf-16")
    with pytest.raises(UnicodeDecodeError):
        (tmp_path / "plan.txt").read_text(encoding="utf-8")
    assert not compare(Topology.read((tmp_path / "plan.txt").read_text(encoding="utf-16")), E1)


# --- comparing ----------------------------------------------------------------------------------

E10 = net("core-sw1 Gi1/0/1 access-sw2 Gi1/0/49, core-sw1 Gi1/0/2 access-sw3 Gi1/0/49, core-sw1 Gi1/0/4 access-sw4 Gi1/0/49")


def test_YX74_the_text_of_the_contract() -> None:
    down = [("access-sw4", "timed out")]
    d = compare(E10, net("core-sw1 Gi1/0/3 access-sw3 Gi1/0/49, core-sw1 Gi1/0/5 access-sw9 Gi0/1", "", down))
    assert str(d) == """\
Links
  + access-sw9 Gi0/1 -- core-sw1 Gi1/0/5
  - access-sw2 Gi1/0/49 -- core-sw1 Gi1/0/1
  ~ access-sw3 Gi1/0/49 -- core-sw1 Gi1/0/2, now access-sw3 Gi1/0/49 -- core-sw1 Gi1/0/3
  ? access-sw4 Gi1/0/49 -- core-sw1 Gi1/0/4: seen before only. Not read after: access-sw4.
Devices
  + access-sw9
  - access-sw2
Not read
  after: access-sw4: timed out"""
    one, two, three = E10.links
    assert d.links_added == [Link("core-sw1", "Gi1/0/5", "access-sw9", "Gi0/1")] and d.links_removed == [one]
    assert d.links_changed == [(two, Link("core-sw1", "Gi1/0/3", "access-sw3", "Gi1/0/49"))] and d.links_not_read == [three]
    assert (d.nodes_added, d.nodes_removed, d.failed_before, d.failed_after) == (["access-sw9"], ["access-sw2"], [], down)
    assert d and repr(d) == "TopologyDiff(changes)" and str(pickle.loads(pickle.dumps(d))) == str(d)


def test_a_diff_made_by_a_program_shows_its_unread_links() -> None:
    assert str(TopologyDiff([], [], [], [Link("a1", "1", "b1", "1")], [], [], [], [])) == "Links\n  ? a1 1 -- b1 1"


def test_YX112_a_failed_device_seen_on_another_port() -> None:
    assert str(compare(net("access-sw4 Gi1/0/49 core-sw1 Gi1/0/4"),
                       net("access-sw4 Gi1/0/49 core-sw1 Gi1/0/5", "", [("access-sw4", "timed out")]))) == """\
Links
  ? access-sw4 Gi1/0/49 -- core-sw1 Gi1/0/4: seen before only. Not read after: access-sw4.
  ? access-sw4 Gi1/0/49 -- core-sw1 Gi1/0/5: seen after only. Not read after: access-sw4.
Not read
  after: access-sw4: timed out"""


def lines(before: Topology, after: Topology) -> list[str]:
    """The lines of the comparison without their heads and spaces; [] for no difference."""
    d = compare(before, after)
    assert bool(d) == (str(d) != "No difference.") and repr(d) == f"TopologyDiff({'changes' if d else 'no difference'})"
    return [x.strip() for x in str(d).split("\n") if x.startswith("  ")]


F = [("a1", "timed out")]


@pytest.mark.parametrize("before, after, want", [
    (net("a1 1 b1 2, c1 1 a1 2", "d1"), net("a1 2 c1 1, b1 2 a1 1", "d1 b1"), []),  # YX75
    (net("a1 GigabitEthernet1/0/1 b1 ge-0/0/1.0"), net("a1 Gi1/0/1 b1 ge-0/0/1.0"), []),  # YX76
    (net("a1 et-0/0/48:1 b1 1"), net("a1 et-0/0/48.1 b1 1"), ["~ a1 et-0/0/48:1 -- b1 1, now a1 et-0/0/48.1 -- b1 1"]),  # YX77
    (net("a1 1 b1 1"), net("a1 2 b1 2"), ["+ a1 2 -- b1 2", "- a1 1 -- b1 1"]),  # YX78
    (net("a1 1 b1 1"), net("a1 1 b1 2, a1 1 b1 3"), ["+ a1 1 -- b1 2", "+ a1 1 -- b1 3", "- a1 1 -- b1 1"]),  # YX79
    (net("a1 1 b1 2, a1 1 b1 3"), net("a1 1 b1 1"), ["+ a1 1 -- b1 1", "- a1 1 -- b1 2", "- a1 1 -- b1 3"]),  # YX136
    (net("a1 1 b1 1", "c1"), net("a1 1 c1 1", "b1"), ["+ a1 1 -- c1 1", "- a1 1 -- b1 1"]),  # YX80
    (net("a1 1 b1 -"), net("a1 1 b1 2"), ["~ a1 1 -- b1 ?, now a1 1 -- b1 2"]),  # YX81
    (net("a1 1 b1 -"), net("a1 2 b1 -"), ["+ a1 2 -- b1 ?", "- a1 1 -- b1 ?"]),  # YX82
    (net("a1 1 b1 1, a1 1 b1 1"), net("b1 1 a1 1"), ["- a1 1 -- b1 1"]),  # YX83
    (net("a1 1 b1 1"), net("", "b1", F), ["? a1 1 -- b1 1: seen before only. Not read after: a1.", "after: a1: timed out"]),  # YX84
    (net("a1 1 b1 1"), net("", "c1", [("a1", "x"), ("b1", "y")]),
     ["? a1 1 -- b1 1: seen before only. Not read after: a1, b1.", "+ c1", "after: a1: x", "after: b1: y"]),
    (net("a1 1 b1 1", "", F), net("", "a1"), ["? a1 1 -- b1 1: seen before only. Not read before: a1.", "before: a1: timed out"]),
    (net("", "a1", F), net("a1 1 b1 1"), ["? a1 1 -- b1 1: seen after only. Not read before: a1.", "before: a1: timed out"]),  # YX85
    (net("", "a1"), net("a1 1 b1 1", "", F), ["? a1 1 -- b1 1: seen after only. Not read after: a1.", "after: a1: timed out"]),
    (net("a1 1 b1 1"), net("a1 1 b1 1", "", F), ["after: a1: timed out"]),  # YX86
    (net("", "a1 b1"), net("", "a1"), ["- b1"]),  # YX87
    (net("sw1.example.net 1 b1 1"), net("SW1 1 b1 1"), []),  # YX88
    (net("", "a1"), net("", "", F), ["after: a1: timed out"]),  # YX89
    (net("", "a1"), net("", "a1", [("a1", "one\ntwo\r\nthree")]), ["after: a1: one / two / three"]),  # YX92
    (net("a1 1 b1 1", "", F), net("a1 2 b1 1", "", [("b1", "y"), ("a1", "z")]),  # YX114
     ["? a1 1 -- b1 1: seen before only. Not read before: a1. Not read after: a1, b1.",
      "? a1 2 -- b1 1: seen after only. Not read before: a1. Not read after: a1, b1.",
      "before: a1: timed out", "after: b1: y", "after: a1: z"]),
    (net("a1 1 edge-rt1.example.net 1, b1 1 edge-rt1.example.net 2"), net("EDGE-RT1 2 b1 1", "a1", F),  # YX115
     ["? a1 1 -- edge-rt1.example.net 1: seen before only. Not read after: a1.", "after: a1: timed out"]),
    (net("jn1 ge-0/0/1 jn2 ge-0/0/1"), net("jn1 ge-0/0/1 jn2 531", "", [("jn2", "x")]),  # YX113
     ["? jn1 ge-0/0/1 -- jn2 ge-0/0/1: seen before only. Not read after: jn2.",
      "? jn1 ge-0/0/1 -- jn2 531: seen after only. Not read after: jn2.", "after: jn2: x"]),
    (net("", "sw1.example.net SW1"), net("", "Sw1"), ["+ Sw1", "- SW1", "- sw1.example.net"]),  # YX117
    (net("", "sw1 SW1.example.net"), net("", "sw1"), ["- SW1.example.net"]),  # YX118
    (net("a1 1 sw9.example.net 1"), net("", "a1", [("SW9", "x")]),  # YX119
     ["? a1 1 -- sw9.example.net 1: seen before only. Not read after: sw9.example.net.", "after: SW9: x"]),
    (net("", "sw1.site-a.example"), net("", "sw1.site-b.example"), ["+ sw1.site-b.example", "- sw1.site-a.example"]),  # YX120
    (net("", "SW1.site-a.example"), net("", "sw1.SITE-A.example"), []),  # YX121
    (net("", "sw1.site-a.example sw1.site-b.example"), net("", "SW1 sw1.site-b.example"), ["+ SW1", "- sw1.site-a.example"]),  # YX122
    (net("", "SW1"), net("", "sw1.site-b.example"), []),  # YX123, a stated limit
    (net("b1 1 n9k.example.net(FDO1) 2"), net("b1 1 n9k.example.net 2", "a1", F),  # YX124: the serial is no part of the name (91.28 TN-1)
     ["+ a1", "after: a1: timed out"]),
    (net("a1 1 sw9.site-a.example 1, a1 2 sw9.site-b.example 1"), net("", "a1", [("SW9", "x")]),  # YX125
     ["? a1 1 -- sw9.site-a.example 1: seen before only. Not read after: sw9.site-a.example.",
      "? a1 2 -- sw9.site-b.example 1: seen before only. Not read after: sw9.site-b.example.", "+ SW9", "after: SW9: x"]),
    (net("a1 Gi1/0/1 b1 1, a1 GigabitEthernet1/0/1 b1 1"), net("a1 Gi1/0/1 b1 1"), ["- a1 GigabitEthernet1/0/1 -- b1 1"]),  # YX127
    (net("z1 1 a1 1"), net("a1 1 z1 2"), ["~ a1 1 -- z1 1, now a1 1 -- z1 2"]),  # YX129
    (net("a1 1 b1 -"), net("b1 - a1 1"), []),  # YX131
    (net("a1 1 b1 1", "", [("c1", "x")]), net("", "a1"), ["- a1 1 -- b1 1", "- b1", "- c1", "before: c1: x"]),  # YX132
    (net("a1 1 b1 1", "c1"), net("a1 2 b1 1", "c1", [("c1", "x")]), ["~ a1 1 -- b1 1, now a1 2 -- b1 1", "after: c1: x"]),  # YX137
    (net("a1 1 a1 2"), net("", "a1", F), ["? a1 1 -- a1 2: seen before only. Not read after: a1.", "after: a1: timed out"]),
])
def test_compare(before: Topology, after: Topology, want: list[str]) -> None:
    assert lines(before, after) == want


@pytest.mark.parametrize("one, two", [("192.0.2.5", "192.0.2.6"), ("2001:db8::1", "2001:db8:0::1"), ("0011.2233.4455", "0011.2233.9999"),
                                      ("192", "192.0.2.5"), ("0011", "0011.2233.4455")])
def test_YX116_an_address_is_matched_whole(one: str, two: str) -> None:
    for a, b in ((one, two), (two, one)):
        d = compare(net("", a), net("", b))
        assert (d.nodes_added, d.nodes_removed) == ([b], [a])


def test_YX116_an_address_in_other_capitals_is_the_same() -> None:  # 91.28 TN-1; before 91.28 one added and one removed
    for a, b in (("2001:db8::1", "2001:DB8::1"), ("2001:DB8::1", "2001:db8::1")):
        d = compare(net("", a), net("", b))
        assert (d.nodes_added, d.nodes_removed) == ([], [])


def test_YX90_a_topology_and_a_snapshot() -> None:
    s, t = Snapshot.__new__(Snapshot), net("", "a1")
    wrong: Any = compare
    for a, b in ((s, t), (t, s)):
        with pytest.raises(ValueError, match=r"^compare takes two snapshots or two topologies, not one of each\.$"):
            wrong(a, b)


def test_YX126_128_the_order_of_the_lists() -> None:
    before = net("a1 Gi1/0/10 b1 1, a1 Gi1/0/2 b1 2, c1 1 a1 Gi1/0/1, d2 1 a1 7, d10 1 a1 8", "x10 x2 x1")
    got = {str(compare(Topology(n, k, []), net("", "a1"))) for n, k in
           ((before.nodes, before.links), (before.nodes[::-1], before.links[::-1]))}
    assert len(got) == 1
    d = compare(before, net("", "a1"))
    assert [k.a_port if k.a == "a1" else k.b_port for k in d.links_removed] == ["7", "8", "Gi1/0/1", "Gi1/0/2", "Gi1/0/10"]
    assert d.nodes_removed == ["b1", "c1", "d2", "d10", "x1", "x2", "x10"]
    for links in ("a 1 b 1, b 1 a 1", "b 1 a 1, a 1 b 1"):
        assert compare(net(links), net("a 1 b 1")).links_removed == [Link("b", "1", "a", "1")]
    three = compare(net("a1 1 b1 1, a1 2 b1 2, a1 10 b1 10"), net("a1 1 b1 11, a1 2 b1 12, a1 10 b1 20"))
    assert [x.a_port for x, _ in three.links_changed] == ["1", "2", "10"]


def test_YX130_the_addresses_are_not_compared() -> None:
    a, b = (Topology(["a1"], [], [], {"a1": (IP(i),)}) for i in ("192.0.2.1", "2001:db8::1"))
    assert not compare(a, b)


# --- in a program -------------------------------------------------------------------------------

PLAN = '''\
edition 2027
from pathlib import Path


class Plan:
    @staticmethod
    def main(args: list[str]) -> None:
        sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
        sw2: Device = Device(name="access-sw2", ip=192.0.2.2, platform="iosxe")
        live: Topology = topology([sw1, sw2])
        if not Path("plan.txt").exists():
            if live.failed:
                print("No plan was written. Not read:", live.failed)
                return
            Path("plan.txt").write_text(live.tree("core-sw1"))
        plan: Topology = Topology.read(Path("plan.txt").read_text())
        moved: TopologyDiff = compare(plan, live)
        print(moved)
        if moved.links_removed:
            print(len(moved.links_removed), "links of the plan are not seen")
'''


def test_YX31_110_the_program_of_the_contract(tmp_path: Path) -> None:
    (tmp_path / "Plan.bogo").write_text(PLAN, encoding="utf-8")
    saved = HERE / "page_outputs" / "neighbors" / "saved"
    shutil.copytree(saved, tmp_path / "both")
    shutil.copytree(saved / "core-sw1", tmp_path / "one" / "core-sw1")
    env = {**os.environ, "PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8"}

    def run(folder: str, *more: str) -> str:
        r = subprocess.run([sys.executable, "-m", "bogolang", "run", "--replay", folder, *more, "Plan.bogo"], cwd=tmp_path, env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout

    assert "No plan was written. Not read: [('access-sw2', " in run("one") and not (tmp_path / "plan.txt").exists()
    assert "No difference." in run("both") and "No difference." in run("both", "--dry")
    assert (tmp_path / "plan.txt").read_text(encoding="utf-8").startswith("core-sw1\n├─ ")
    failed = run("one")
    assert "Not read\n  after: access-sw2: " in failed and "links of the plan" not in failed


def test_YX37_135_138_a_program_that_passes_the_check(tmp_path: Path) -> None:
    text = in_main('''
        plan: Topology = Topology.read("""
            # the two cores and the internet edge
            core-sw1
            |- Te1/1/1 -- Te1/1/1  core-sw2
            `- Gi1/0/48 -- Gi0/0/0  edge-rt1
        """)
        d: TopologyDiff = compare(a=plan, b=plan)
        name: str = Mine([], [], []).tree()
        print(len(plan.links), d, name, Own().x)
    ''', top='''\
        from collections.abc import Callable

        class Mine(Topology):
            def tree(self, root: str | None = None, ascii: bool = False) -> str:
                return "mine"

            @staticmethod
            def read(text: str) -> Topology:
                return Topology(["mine"], [], [])

        class Own:
            x: int = 1

            def two(self, a: list[Snapshot], b: list[Snapshot]) -> list[SnapshotDiff]:
                f: Callable[[Snapshot, Snapshot], SnapshotDiff] = compare
                print(f)
                return list(map(compare, a, b))
    ''')
    r = build_and_run(tmp_path, {"main.bogo": text})
    assert r.returncode == 0 and r.stdout.split() == ["2", "No", "difference.", "mine", "1"], r.stderr


def test_YX90_138_139_what_the_check_refuses_and_a_name_of_the_program(tmp_path: Path) -> None:
    own = in_main("d: TopologyDiff = TopologyDiff()\nprint(d.x)", top="class TopologyDiff:\n    x: int = 1\n")
    assert make_build(tmp_path / "own", {"main.bogo": own}).ok
    bad = in_main("t: Topology = Topology([], [], [])\ns: Snapshot = load_snapshot('x')\nprint(compare(t, s))", top='''\
        class A(Topology):
            def tree(self) -> list[str]:
                return []

        class B(Topology):
            def read(self, path: str) -> None:
                pass
    ''')
    said = " ".join(d.message for d in make_build(tmp_path / "bad", {"main.bogo": bad}).diags if d.level == "error")
    assert "tree does not take the same parameters as the tree of Topology that it replaces" in said
    assert "read gives back a None, but the read of Topology that it replaces gives back a Topology" in said
    assert "compare() cannot take a Topology and a Snapshot" in said
