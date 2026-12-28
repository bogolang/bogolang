"""Which names are one device: topology(), neighbors() and compare (DESIGN.md 91.28). The TNX numbers are its cases.

Every row of neighbors() is made here, or read from a saved answer. No socket, nothing connects.
"""
from __future__ import annotations

import itertools
import pickle
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

import bogolang.topology as module
from bogolang.device import Device
from bogolang.net import IP, Intf
from bogolang.snapshot import compare
from bogolang.topology import Link, Neighbor, Topology, neighbors, topology
from test_topology import CDP_OFF, LLDP_OFF, _write, cdp, cdp_out, lldp, lldp_out, replay  # noqa: F401  (replay: the fixture)

A, B, C = (f"sw1.site-{x}.example.com" for x in "abc")
CA, CB, CC = (f"core.site-{x}.example.com" for x in "abc")
SA, SB = "sw2.site-a.example.com", "sw2.site-b.example.com"
M, E, OOB = "sw1.mgmt.example.net", "sw1.example.net", "sw1.oob.example.net"
V1, V2, V9 = "192.0.2.1", "192.0.2.2", "192.0.2.9"
Row = tuple[Any, ...]  # local port, name, far port, then the addresses announced


def G(i: int) -> str:
    return f"Gi1/0/{i}"


def hear(*names: str | Row) -> list[Row]:
    """The names heard on Gi1/0/1, Gi1/0/2 and so on, each from its Gi1/0/24. A name, or (name, address, ...)."""
    rows = [(n,) if isinstance(n, str) else n for n in names]
    return [(G(i), n[0], G(24), *n[1:]) for i, n in enumerate(rows, 1)]


def back(i: int) -> list[Row]:
    return [(G(24), "dist", G(i))]


def line(a: str, b: str, more: str = "") -> str:
    return f"topology(): {a!r} and {b!r} may be one device. Nothing in the answers shows that they are, so they are kept as two.{more}\n"


def row(d: str, local: str, name: str, port: str, *ips: str) -> Neighbor:
    a = tuple(IP(x) for x in ips)
    return Neighbor(d, Intf(local), name, port, "", a[0] if a else None, "cdp", a)


Net = dict[str, "list[Row] | None"]


def build(mp: pytest.MonkeyPatch, net: Net, ips: dict[str, str] | None = None, parallel: int = 10) -> Topology:
    """topology() on rows made here. None: the device fails. A device without an address in ips has one nobody announces."""
    def rows(d: Device) -> tuple[list[Neighbor], bool]:
        found = net[d.name]
        if found is None:
            raise ValueError("no answer")
        return [row(d.name, *e) for e in found], False

    mp.setattr(module, "_neighbors", rows)
    own = {n: f"203.0.113.{i}" for i, n in enumerate(sorted(net), 1)} | (ips or {})
    return topology([Device(name=n, ip=IP(own[n]), platform="iosxe") for n in net], parallel)


def two(a: str, b: str) -> tuple[Net, dict[str, str], list[str], None, str]:
    return {"dist": hear(a, b)}, {}, ["dist", a, b], None, ""


def one(a: str, b: str) -> tuple[Net, dict[str, str], list[str], None, str]:
    return {"dist": hear(a, b)}, {}, ["dist", min(a, b)], None, ""


FIVE = [f"sw1.s{i}.example.com" for i in range(1, 6)]
SW10 = [f"sw{i}.{x}.example" for i in (10, 2) for x in "ba"]
N9K = "n9k.example.net"
LAB = ["sw1", "sw1.lab", "sw1.lab.example.net", "sw1.lab.example.com"]
# number: the devices and what they hear, their addresses, .nodes, .links (None: not looked at), the error output
CASES: dict[str, tuple[Net, dict[str, str], list[str], list[str] | None, str]] = {
    # --- the names
    "1": ({"dist": hear(("192.0.2.5", "192.0.2.5"), ("192.0.2.6", "192.0.2.6"))}, {}, ["dist", "192.0.2.5", "192.0.2.6"],
          ["192.0.2.5 Gi1/0/24 dist Gi1/0/1", "192.0.2.6 Gi1/0/24 dist Gi1/0/2"], ""),
    "4": two("2001:db8::192.0.2.5", "2001:db8::192.0.2.6"), "5": two("2001:db8::5", "2001:db8::6"),
    "6": one("2001:db8::5", "2001:DB8::5"), "7": two("2001:db8::5", "2001:db8:0::5"),
    "8": two("fe80::1%Vlan10", "fe80::1%Vlan20"), "9": one("fe80::1%ge-0/0/0", "fe80::1%ge-0/0/0.0"),
    "10": two("::ffff:192.0.2.5", "192.0.2.5"),
    "11": ({"dist": hear("SW1.example.net"), "sw1": back(1)}, {}, ["dist", "sw1"], ["dist Gi1/0/1 sw1 Gi1/0/24"], ""),
    "12": ({"dist": hear("sw1.example.net."), "sw1": back(1)}, {}, ["dist", "sw1"], ["dist Gi1/0/1 sw1 Gi1/0/24"], ""),
    "13": ({"dist": hear(A, B), A: back(1), B: back(2)}, {}, ["dist", A, B], [f"dist Gi1/0/1 {A} Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24"], ""),
    "14": two(A, B),
    "15": ({"dist": hear("bldg1.sw1.example.net", "bldg1.sw2.example.net"), "bldg1.sw1": back(1)}, {},
           ["dist", "bldg1.sw1", "bldg1.sw2.example.net"], None, ""),
    "16": two("core.1", "core.2"), "17": two("AP001a.2b3c.4d5e", "AP001a.2b99.0001"), "18": two("0011.2233.4455", "0011.2299.0001"),
    "19": one("001a.2b3c.4d5e", "001A.2B3C.4D5E"), "20": two("001a.2b3c.4d5e", "00:1a:2b:3c:4d:5e"),
    "21": ({"dist": hear("sw1", "sw1.example", E)}, {}, ["dist", "sw1"], None, ""),
    "22": ({"dist": hear(*LAB)}, {}, ["dist", *LAB], None, ""),
    "23": two("sw1", "sw10.example.net"), "24": ({"dist": hear("sw1", A, B)}, {}, ["dist", "sw1", A, B], None, ""),
    "25": two("192", "192.0.2.5"),
    "26": ({"dist": hear("192.0.2.5.example.net"), "192.0.2.5": back(1)}, {}, ["dist", "192.0.2.5"], None, ""),
    "27": one("192", "192.0.2.5.example.net"), "29": two("n9k(FDO1)", "n9k"), "30": one(N9K + "(FDO1)", N9K + "(FDO2)"),
    "31": ({"dist": hear(N9K, N9K + "(FDO1).", N9K + "(FDO1)(x)")}, {}, ["dist", N9K], None, ""),
    "32": one("192.0.2.5(FDO1)", "192.0.2.5"), "33": one("S\u00c91.example.net", "s\u00e91"), "34": one("sw1", "SW1.example.net "),
    # --- a device and what it hears itself (TN-5)
    "35": ({"core": [(G(1), CB, G(2), V2)]}, {"core": V1}, ["core", CB], [f"core Gi1/0/1 {CB} Gi1/0/2"], ""),
    "36": ({"core": [(G(1), CB, G(1))]}, {}, ["core", CB], [f"core Gi1/0/1 {CB} Gi1/0/1"], ""),
    "37": ({"sw1": [(G(1), E, G(2)), (G(2), E, G(1))]}, {}, ["sw1"], ["sw1 Gi1/0/1 sw1 Gi1/0/2"], ""),
    "38": ({"sw1": [(G(1), E, G(2)), (G(2), E, G(1)), (G(3), E, G(4))]}, {}, ["sw1", E],
           [f"sw1 Gi1/0/{p} {E} Gi1/0/{q}" for p, q in ((1, 2), (2, 1), (3, 4))], ""),
    "39": ({CA: [(G(1), CB, G(2), V1)]}, {CA: V1}, [CA, CB], [f"{CA} Gi1/0/1 {CB} Gi1/0/2"], line(CA, CB)),
    "40": ({CA: [(G(1), "core", G(2))]}, {}, [CA, "core"], [f"core Gi1/0/2 {CA} Gi1/0/1"], ""),
    "41": ({"core": [(G(1), CB, G(2))], "dist": [(G(1), CA, G(3))]}, {}, ["core", CB, "dist"],
           [f"core Gi1/0/1 {CB} Gi1/0/2", "core Gi1/0/3 dist Gi1/0/1"], ""),
    "42": ({"sw1": [(G(1), "sw1.lab", G(2))], "dist": [(G(1), "sw1.lab.example.net", G(3))]}, {}, ["sw1", "sw1.lab", "dist"], None, ""),
    "43": ({"sw1": [(G(1), "SW1.example.net", G(2))], "SW1.example.net": [(G(2), "sw1", G(1))]}, {}, ["sw1", "SW1.example.net"],
           ["SW1.example.net Gi1/0/2 sw1 Gi1/0/1"], ""),
    "98": ({"sw1": [(G(9), E, G(9), V1), *back(1)], "dist": [(G(1), E, G(24), V1)]}, {"sw1": V1}, ["dist", "sw1", E],
           ["dist Gi1/0/1 sw1 Gi1/0/24", f"dist Gi1/0/1 {E} Gi1/0/24", f"sw1 Gi1/0/9 {E} Gi1/0/9"], line("sw1", E)),
    "98 IPv6": ({"sw1": [(G(9), E, G(9), "2001:db8::1")]}, {"sw1": "2001:db8::1"}, ["sw1", E], None, line("sw1", E)),
    "99": ({"sw1": [(G(9), E, G(9))]}, {}, ["sw1", E], None, ""),
    "99 link-local": ({"sw1": [(G(9), E, G(9), "fe80::1")]}, {"sw1": "fe80::1"}, ["sw1", E], None, ""),
    "100": ({"sw1": [(G(9), "rt9", G(9), V1)]}, {"sw1": V1}, ["sw1", "rt9"], None, ""),
    "101": ({"sw1": [(G(1), E, G(1), V1)], E: [(G(1), "sw1", G(1), V2)]}, {"sw1": V1, E: V2}, ["sw1", E], [f"sw1 Gi1/0/1 {E} Gi1/0/1"],
            line("sw1", E)),
    "102": ({"core": [(G(1), CB, G(2), V2)], "dist": [(G(1), CC, G(3), "192.0.2.3")]}, {"core": V1}, ["core", CB, "dist"],
            [f"core Gi1/0/1 {CB} Gi1/0/2", "core Gi1/0/3 dist Gi1/0/1"], ""),  # a stated limit
    "103 crossed": ({"core": [(G(1), CB, G(2)), (G(2), CB, G(1))]}, {}, ["core"], ["core Gi1/0/1 core Gi1/0/2"], ""),  # a stated limit
    "103 straight": ({"core": [(G(1), CB, G(1)), (G(2), CB, G(2))]}, {}, ["core", CB], [f"core Gi1/0/{i} {CB} Gi1/0/{i}" for i in (1, 2)], ""),
    # --- two names of the list (TN-4)
    "90": ({"sw1": [], "SW1.example.net": []}, {"sw1": V1, "SW1.example.net": V2}, ["sw1", "SW1.example.net"], [], ""),
    "91": ({"core": [], CB: []}, {"core": "2001:db8::1", CB: "2001:db8::5"}, ["core", CB], [], ""),
    "92": ({"dist": hear((E, V1, V2)), "sw1": back(1), E: back(1)}, {"sw1": V1, E: V2}, ["dist", E],
           [f"dist Gi1/0/1 {E} Gi1/0/24", "dist Gi1/0/1 sw1 Gi1/0/24"], ""),
    "93": ({"sw1": [], "sw1.lab": [], "sw1.lab.example.net": []}, {"sw1": V1, "sw1.lab": V1, "sw1.lab.example.net": V9},
           ["sw1.lab", "sw1.lab.example.net"], [], ""),
    "104": ({"core": [], "dist": hear(CB)}, {}, ["core", "dist"], ["core Gi1/0/24 dist Gi1/0/1"], ""),  # a stated limit
    "105": ({"sw1": [], A: [], "dist": hear(B)}, {}, ["dist", "sw1", A], ["dist Gi1/0/1 sw1 Gi1/0/24"], ""),
    # --- the address (TN-6)
    "45": ({"dist": hear((A, V1), (B, V2)), "sw1": back(1)}, {"sw1": V1}, ["dist", "sw1", B],
           ["dist Gi1/0/1 sw1 Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24"], ""),
    "46": ({"dist": hear((A, "2001:db8::1"), (B, "2001:db8::2")), "sw1": back(1)}, {"sw1": "2001:db8::1"}, ["dist", "sw1", B],
           ["dist Gi1/0/1 sw1 Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24"], ""),
    "47": ({"dist": hear((E, V1)), M: back(1)}, {M: V1}, ["dist", M], [f"dist Gi1/0/1 {M} Gi1/0/24"], ""),
    "48": ({"sw1": back(1), "dist": hear((A, V1), (B, V2)), "dist2": [(G(1), "sw1", G(23), V1)]}, {"sw1": V1}, ["sw1", "dist", "dist2", B],
           ["dist Gi1/0/1 sw1 Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24", "dist2 Gi1/0/1 sw1 Gi1/0/23"], ""),
    "49": ({"dist": hear((A, V1), (B, V1)), "sw1": back(1)}, {"sw1": V1}, ["dist", "sw1", A, B], None, line("sw1", A, " 1 more pair is like this.")),
    "50": ({"dist": hear((E, "fe80::1")), M: back(1)}, {M: "fe80::1"}, ["dist", M, E], None, line(M, E)),
    "51": ({"dist": hear((E, V1)), M: back(1)}, {M: "2001:db8::1"}, ["dist", M, E], None, line(M, E)),
    "52": ({"dist": hear(A, (B, V1)), A: back(1)}, {A: V1}, ["dist", A, B], None, ""),
    "53": ({M: [], OOB: [], "dist": hear((E, V1, V9))}, {M: V1, OOB: V9}, ["dist", OOB], None, ""),
    "53 one address": ({M: [], OOB: [], "dist": hear((E, V1))}, {M: V1}, ["dist", M, OOB], None, ""),  # E is M: nothing is left to say of OOB
    "54": ({"dist": hear((E, V1)), M: None}, {M: V1}, ["dist", M], [f"dist Gi1/0/1 {M} Gi1/0/24"], ""),
    "55": ({M: [], M.upper(): [], "dist": hear((E, V1))}, {M: V1, M.upper(): V9}, ["dist", M.upper()], None, ""),
    "56": ({"sw1": [], A: [], B: []}, {}, ["sw1", A, B], [], ""),
    "57": ({"dist": hear(("sw5.example.net", "192.0.2.5")), "192.0.2.5": back(1)}, {"192.0.2.5": "192.0.2.5"},
           ["dist", "192.0.2.5", "sw5.example.net"], None, ""),
    "89": ({"sw1": [], A: [], "dist": hear((A, V1), (B, V2))}, {"sw1": V1, A: V1}, ["dist", "sw1", A, B], None, line("sw1", B)),
    # --- the message (TN-7)
    "58": ({"dist": hear(A, B), "sw1": back(1)}, {}, ["dist", "sw1", A, B],
           ["dist Gi1/0/1 sw1 Gi1/0/24", f"dist Gi1/0/1 {A} Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24"], line("sw1", A, " 1 more pair is like this.")),
    "59": ({"dist": hear(E), M: back(1)}, {}, ["dist", M, E], None, line(M, E)),
    "60": ({"sw1": [], "dist": hear(A, "sw1", B)}, {}, ["dist", "sw1", A, B], None, line("sw1", A, " 1 more pair is like this.")),
    "61": ({"sw1": [], "dist": hear(*FIVE)}, {}, ["dist", "sw1", *FIVE], None, line("sw1", FIVE[0], " 4 more pairs are like this.")),
    "62": ({"sw10": [], "sw2": [], "dist": hear(*SW10)}, {}, ["dist", "sw10", "sw2", *SW10], None,
           line("sw2", "sw2.a.example", " 3 more pairs are like this.")),
    "63": ({CA: [(G(1), CB, G(2))]}, {}, [CA, CB], None, ""),
    "64": ({"bldg1.sw1": [(G(1), "bldg1.core", G(2))], "bldg1.sw2": [(G(1), "bldg1.core", G(3))]}, {}, ["bldg1.core", "bldg1.sw1", "bldg1.sw2"], None, ""),
    "65": ({A: [], "dist": hear(B)}, {}, ["dist", A, B], None, line(A, B)),
    "66": ({"sw1\x1b[31m.a": [], "dist": hear("sw1\x1b[31m.b\nx")}, {}, ["dist", "sw1\x1b[31m.a", "sw1\x1b[31m.b\nx"], None,
           line("sw1\x1b[31m.a", "sw1\x1b[31m.b\nx")),
    "94": ({A: [], SB: [], "dist": hear(B, SA)}, {}, ["dist", A, B, SA, SB], None, ""),
    "95": ({A: [], "dist": hear(B, SA)}, {}, ["dist", A, B, SA], None, line(A, B)),
    "96": ({A: [], SB: [], "dist": hear(B)}, {}, ["dist", A, B, SB], None, line(A, B)),
    "97": ({"sw1.lab": [], "sw2.lab.example.net": [], "dist": hear(LAB[2], LAB[3], "sw3.lab")}, {},
           ["dist", "sw1.lab", "sw2.lab.example.net", LAB[2], LAB[3], "sw3.lab"], None, line("sw1.lab", LAB[3], " 1 more pair is like this.")),
    # --- the merge and the fix round (91.28, 15)
    "106": ({"sw1": [(G(1), "sw1", G(1), V1)]}, {"sw1": V1}, ["sw1"], ["sw1 Gi1/0/1 sw1 Gi1/0/1"], ""),
    "106 capitals": ({"sw1": [(G(1), "SW1.", G(2), V1)]}, {"sw1": V1}, ["sw1"], None, ""),
    "107": ({"192": [], "192.0.2.5": [], "dist": hear("192.0.2.5.example.net")}, {}, ["dist", "192", "192.0.2.5"],
            ["192.0.2.5 Gi1/0/24 dist Gi1/0/1"], ""),
    "107 MAC": ({"0011": [], "0011.2233.4455": [], "dist": hear("0011.2233.4455.example.net")}, {}, ["dist", "0011", "0011.2233.4455"],
                ["0011.2233.4455 Gi1/0/24 dist Gi1/0/1"], ""),
    "107 one ip": ({"192": [], "192.0.2.5": [], "dist": hear("192.0.2.5.example.net")}, {"192": V1, "192.0.2.5": V1}, ["dist", "192.0.2.5"], None, ""),
    "108": ({"dist": hear((B, "2001:db8::1")), "sw1.site-a": [(G(1), "sw1", G(1), V2)]}, {"sw1.site-a": "2001:db8::1"},
            ["dist", "sw1.site-a", B], [f"dist Gi1/0/1 {B} Gi1/0/24", f"sw1.site-a Gi1/0/1 {B} Gi1/0/1"], ""),
    "110": ({"192.0.2.5": [], "192.0.2.5.example.net": [], "dist": hear(("192.lab", V1))},
            {"192.0.2.5": V1, "192.0.2.5.example.net": V1}, ["dist", "192.0.2.5.example.net"], None, ""),
    "110 the address alone": ({"192.0.2.5": [], "dist": hear(("192.lab", V1))}, {"192.0.2.5": V1}, ["dist", "192.0.2.5", "192.lab"], None, ""),
    "111 both announced": ({CA: [(G(1), CB, G(1))], CB: [(G(1), CA, G(1))], "dist": hear((CC, V1, V2))}, {CA: V1, CB: V2},
                           ["dist", CA, CB, CC], None, ""),
    "111 one announced": ({CB: [], CA: [(G(1), CB, G(1))], "dist": hear((CC, V1, V2))}, {CA: V1, CB: V2}, ["dist", CA, CB], None, ""),
    "111 one announced, in doubt": ({M: [(G(1), "sw1", G(1))], "sw1": [], "dist": hear((A, V1), B)}, {M: V1, "sw1": V1}, ["dist", "sw1", M, A, B],
                                    [f"sw1 Gi1/0/1 {M} Gi1/0/1", f"dist Gi1/0/1 {A} Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24"],
                                    line("sw1", A, " 3 more pairs are like this.")),
    "111 both announced and in doubt": ({"sw1": [(G(1), "sw1.lab", G(1))], "sw1.lab": [(G(1), "sw1", G(1))], "dist": hear((LAB[2], V1), LAB[3])},
                                        {"sw1": V1, "sw1.lab": V1}, ["dist", *LAB], None, line("sw1", LAB[3], " 3 more pairs are like this.")),
    "112": ({"sw1.lab.rack": [], "sw1.lab": [], "dist": hear(E)}, {"sw1.lab.rack": V1, "sw1.lab": V1}, ["dist", "sw1.lab", E], None,
            line("sw1.lab", E)),
    "112 by the address": ({"sw1.site-a": [(G(1), "sw1", G(1), V1, V2)], A: [], B: []}, {"sw1.site-a": V1, A: V9, B: V2}, ["sw1.site-a", A, B],
                           None, line("sw1.site-a", B)),  # sw1 is B by its address, and B is the longest form
    "112 two of one length": ({"sw1.ab": [(G(1), "sw1.b.xx", G(1), V1, V2)], "sw1.a.xx": []}, {"sw1.ab": V1, "sw1.a.xx": V2}, ["sw1.a.xx", "sw1.ab"],
                              None, line("sw1.a.xx", "sw1.ab")),
    "112 the list first": ({"sw1.b": [(G(1), "sw1.a", G(1), V1)]}, {"sw1.b": V1}, ["sw1.a", "sw1.b"], None, line("sw1.b", "sw1.a")),
    **{f"115 {a}": ({"core": [], CB: []}, {"core": a, CB: a}, ["core", CB], None, "") for a in ("fe80::1", "127.0.0.1", "::1", "0.0.0.0", "::")},
    "116": ({"sw1": [], E: [], "dist": hear(("sw1", V2))}, {"sw1": V1, E: V2}, ["dist", E], None, ""),
    "116 capitals": ({"sw1": [], "SW1": []}, {"sw1": V1, "SW1": V2}, ["SW1"], None, ""),
    "113": ({"192.0.2.5": [(G(1), "192.0.7.7", G(1), V1)]}, {"192.0.2.5": V1}, ["192.0.2.5", "192.0.7.7"], None, ""),
    "113 the name heard": ({"192": [(G(1), "192.0.2.5", G(1), V1)]}, {"192": V1}, ["192", "192.0.2.5"], None, ""),
    "113 the name in the list": ({"192.0.2.5": [(G(1), "192.lab", G(1), V1)]}, {"192.0.2.5": V1}, ["192.0.2.5", "192.lab"], None, ""),
    "113 IPv6": ({"2001:db8::192.0.2.5": [(G(1), "2001:db8::192.0.2.6", G(1), "2001:db8::1")]}, {"2001:db8::192.0.2.5": "2001:db8::1"},
                 ["2001:db8::192.0.2.5", "2001:db8::192.0.2.6"], None, ""),
    "113 no address": ({"192": [(G(1), "192.lab", G(1), V1)]}, {"192": V1}, ["192", "192.lab"], None, line("192", "192.lab")),
}


@pytest.mark.parametrize("no", CASES)
def test_topology(no: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    net, ips, nodes, links, said = CASES[no]
    t = build(monkeypatch, net, ips)
    out = capsys.readouterr()
    assert t.nodes == sorted(nodes)
    assert out.err == said and out.err.count("\n") == (1 if said else 0) and out.out == ""
    if links is not None:
        assert sorted(" ".join(k) for k in t.links) == sorted(links)
    assert [n for n, _ in t.failed] == [n for n, rows in net.items() if rows is None]


def test_TNX1_TNX45_TNX90_each_device_has_its_own_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    t = build(monkeypatch, *CASES["1"][:2])
    assert (t.addresses["192.0.2.5"], t.addresses["192.0.2.6"]) == ((IP("192.0.2.5"),), (IP("192.0.2.6"),))
    t = build(monkeypatch, *CASES["45"][:2])
    assert (t.addresses["sw1"], t.addresses[B]) == ((IP(V1),), (IP(V2),))
    assert build(monkeypatch, *CASES["90"][:2]).addresses == {"sw1": (IP(V1),), "SW1.example.net": (IP(V2),)}


def test_TNX2_no_way_over_two_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    assert build(monkeypatch, {"sw-a": hear("192.0.2.5"), "sw-b": hear("192.0.2.6")}).path("sw-a", "sw-b") == []


def test_TNX67_two_entries_with_one_address(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for names in (["sw1", "SW1.example.net"], ["SW1.example.net", "sw1"]):
        t = build(monkeypatch, {n: [] for n in names}, dict.fromkeys(names, V1))
        assert t.nodes == names[1:] and t.addresses == {names[1]: (IP(V1),)}
    assert capsys.readouterr().err == ""


def test_TNX109_a_device_listed_twice(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """TN-13: a loop cable is judged by the rows of each entry alone."""
    there, home = row("sw1", G(1), E, G(2)), row("sw1", G(2), E, G(1))
    for first, second, nodes in (([there, home], [], ["sw1"]), ([there], [home], ["sw1", E]), ([there, home], [there], ["sw1", E])):
        for rows in ([first, second], [second, first]):
            devices = [Device(name="sw1", ip=IP(V1), platform="iosxe") for _ in rows]
            known = module._names(devices, [*rows])
            assert sorted(set(known.values())) == nodes
    assert capsys.readouterr().err == ""


def test_TNX76_the_order_of_the_list_and_parallel(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for no in ("45", "58", "62", "98", "101"):
        net, ips = CASES[no][:2]
        seen = set()
        for order, parallel in itertools.product(itertools.permutations(net), (1, 10)):
            t = build(monkeypatch, {n: net[n] for n in order}, ips, parallel)
            found = {frozenset(((k.a, k.a_port), (k.b, k.b_port))) for k in t.links}
            seen.add((tuple(t.nodes), frozenset(found), str(t.addresses), capsys.readouterr().err))
        assert len(seen) == 1, no


# ================================================================ saved answers: neighbors(), and both protocols on one port


def port(replay: Path, name: str, c: list[tuple[int, str]], ll: list[tuple[int, str]]) -> Device:
    far = "GigabitEthernet1/0/24"
    _write(replay, name, "show cdp neighbors detail", cdp_out(*(cdp(n, f"GigabitEthernet1/0/{i}", far) for i, n in c)) if c else CDP_OFF)
    _write(replay, name, "show lldp neighbors detail", lldp_out(*(lldp(n, G(i), G(24)) for i, n in ll)) if ll else LLDP_OFF)
    return Device(name=name, ip=IP("203.0.113.1"), platform="iosxe")


@pytest.mark.parametrize("no, c, ll, want", [
    ("3", ["192.0.2.5", "192.0.2.6"], [], ["192.0.2.5 cdp", "192.0.2.6 cdp"]),
    ("28", [N9K + "(FDO1)"], [N9K], [N9K + "(FDO1) cdp+lldp"]),
    ("70", ["SW1"], [E], ["SW1 cdp+lldp"]),
    ("71", [A, B], ["sw1"], ["sw1 lldp", A + " cdp", B + " cdp"]),
    ("72", [A], ["SW1"], [A + " cdp+lldp"]),
    ("two domains", [E], ["sw1.example.com"], ["sw1.example.com lldp", E + " cdp"]),
])
def test_neighbors_on_one_port(replay: Path, no: str, c: list[str], ll: list[str], want: list[str],  # noqa: F811
                               capsys: pytest.CaptureFixture[str]) -> None:
    d = port(replay, "x", [(1, n) for n in c], [(1, n) for n in ll])
    assert [f"{n.name} {n.source}" for n in neighbors(d)] == want
    t = topology([d])
    assert t.nodes == sorted({"x", *(w.split()[0] for w in want)}) and len(t.links) == len(want)
    assert capsys.readouterr().err == ""


def test_TNX68_TNX69_the_longer_name_of_lldp(replay: Path) -> None:  # noqa: F811
    want = [f"dist Gi1/0/1 {A} Gi1/0/24", f"dist Gi1/0/2 {B} Gi1/0/24"]
    for c, ll in (([(1, "sw1"), (2, B)], [(1, A)]), ([(1, "sw1"), (2, "sw1")], [(1, A), (2, B)])):
        d = port(replay, "dist", c, ll)
        t = topology([d])
        assert t.nodes == ["dist", A, B] and [" ".join(k) for k in t.links] == want
        n = neighbors(d)[0]
        assert (n.name, repr(n)) == ("sw1", "Neighbor(dist Gi1/0/1 -> sw1 GigabitEthernet1/0/24, cdp+lldp)")
        assert n == Neighbor("dist", Intf(G(1)), "sw1", "GigabitEthernet1/0/24", n.platform, None, "cdp+lldp")
    assert topology([port(replay, "dist", [(1, "SW1"), (2, "sw2")], [(1, E)])]).nodes == ["SW1", "dist", "sw2"]


# ================================================================ Junos: a far port announced as a number


def numbered(d: str, p: str, n: str, q: str, mine: str) -> Neighbor:
    x = Neighbor(d, Intf.exact(p), n, q, "", None, "lldp")
    x._local_id, x._remote_id = mine, q
    return x


def junos(mp: pytest.MonkeyPatch, net: dict[str, list[Neighbor]]) -> Topology:
    mp.setattr(module, "_neighbors", lambda d: (net[d.name], False))
    return topology([Device(name=n, ip=IP(f"2001:db8::{i}"), platform="junos") for i, n in enumerate(net, 1)])


def test_TNX44_a_loop_cable_with_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    t = junos(monkeypatch, {"jn1": [numbered("jn1", "ge-0/0/1", "jn1.example.net", "512", "511"),
                                    numbered("jn1", "ge-0/0/2", "jn1.example.net", "511", "512")]})
    assert t.nodes == ["jn1"] and [tuple(k) for k in t.links] == [("jn1", "ge-0/0/1", "jn1", "ge-0/0/2")]


def test_TNX73_each_device_gives_the_name_of_its_own_port(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = "jn1.site-a.example.com", "jn1.site-b.example.com"
    t = junos(monkeypatch, {"core": [numbered("core", "ge-0/0/1", a, "531", "511"), numbered("core", "ge-0/0/2", b, "531", "512")],
                            a: [numbered(a, "ge-0/0/7", "core", "511", "531")], b: [numbered(b, "xe-0/1/0", "core", "512", "531")]})
    assert [tuple(k) for k in t.links] == [("core", "ge-0/0/1", a, "ge-0/0/7"), ("core", "ge-0/0/2", b, "xe-0/1/0")]


# ================================================================ random lists


def test_TNX74_ordinary_names_do_not_move(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    r = random.Random(7)
    for _ in range(1000):
        short = [f"{r.choice(['sw', 'rt', 'AP', 'core-sw'])}{i}" for i in range(r.randint(2, 7))]
        full = {x: x + r.choice([".example.net", ".site-a.example.com"]) for x in short}
        net: Net = {r.choice([x, full[x]]): [] for x in r.sample(short, r.randint(1, len(short)))}
        used: dict[str, int] = defaultdict(int)
        cables = []
        for _ in range(r.randint(1, 9)):
            a, b = r.sample(short, 2)
            used[a] += 1
            used[b] += 1
            cables.append((a, G(used[a]), b, G(used[b])))
        for d in net:
            rows = net[d] = []
            for a, p, b, q in cables:
                for x, i, y, j in ((a, p, b, q), (b, q, a, p)):
                    if x == d.split(".")[0]:
                        rows.append((i, r.choice([y, y.upper(), full[y], full[y].upper(), full[y] + ".", full[y] + "(FDO1)"]), j))
            if r.random() < .1:
                net[d] = None
        name = {d.split(".")[0].lower(): d for d in net}  # the spelling by TN-8
        for rows_ in net.values():
            for n in sorted(e[1] for e in rows_ or []):
                name.setdefault(n.split(".")[0].lower(), n)
        read = {d.split(".")[0].lower() for d, x in net.items() if x is not None}
        links = sorted(sorted([(name[a.lower()], p), (name[b.lower()], q)]) for a, p, b, q in cables if {a.lower(), b.lower()} & read)
        t = build(monkeypatch, net)
        assert t.nodes == sorted(name.values()) and [n for n, _ in t.failed] == [n for n, x in net.items() if x is None]
        assert sorted(sorted([(k.a, k.a_port), (k.b, k.b_port)]) for k in t.links) == links
        assert {n: len(v) for n, v in t.addresses.items()} == {n: int(n in net) for n in t.nodes}
    assert capsys.readouterr().err == ""


POOL = ["sw1", "SW1", "sw1.", A, B, "sw1.site-a", M, "192", "192.0.2.5", "192.0.2.5.example.net", "core", "core.1", "core.1.2", "n9k", N9K,
        N9K + "(FDO1)", "0011.2233.4455", "2001:db8::5"]


def test_TNX75_the_order_never_changes_which_names_are_one_device() -> None:
    r = random.Random(9)
    for _ in range(2000):
        names = r.sample(POOL, r.randint(1, 5))
        both = [(Device(name=n, ip=IP(f"192.0.2.{r.randint(1, 4)}"), platform="iosxe"),
                 [row(n, G(r.randint(0, 4)), r.choice(POOL), G(r.randint(0, 4)), *([f"192.0.2.{r.randint(1, 4)}"] if r.random() < .6 else []))
                  for _ in range(r.randint(0, 4))]) for n in names]
        seen = set()
        for _ in range(3):
            known = module._names([d for d, _ in both], [r.sample(x, len(x)) for _, x in both])
            groups: dict[str, set[str]] = defaultdict(set)
            for n, k in known.items():
                groups[k].add(n)
            seen.add(frozenset(map(frozenset, groups.values())))
            r.shuffle(both)
        assert len(seen) == 1, names
        for d, x in both:
            for e in x:  # TN-5: two names, one device: only over a loop cable seen from both ports
                if module._form(e.name) != module._form(d.name) and known[e.name] == known[d.name]:
                    cable = {(m.local_port.short, m.port) for m in x if module._form(m.name) == module._form(e.name)}
                    assert all(p != q and (q, p) in cable for p, q in cable), (d, x)


def test_TNX77_a_neighbor_of_version_0_3_0(monkeypatch: pytest.MonkeyPatch) -> None:
    old = object.__new__(Neighbor)
    old.__dict__.update(device="dist", local_port=Intf(G(1)), name="SW1.example.net", port=G(24), platform="", ip=IP(V1), source="cdp")
    n = pickle.loads(pickle.dumps(old))
    monkeypatch.setattr(module, "_neighbors", lambda d: ([n], False))
    t = topology([Device(name="dist", ip=IP(V9), platform="iosxe")])
    assert t.nodes == ["SW1.example.net", "dist"] and t.addresses["SW1.example.net"] == (IP(V1),)


# ================================================================ compare


def made(name: str, link: bool) -> Topology:
    return Topology([], [Link("r", "1", name, "1")], []) if link else Topology([name], [], [])


@pytest.mark.parametrize("link", [False, True])
@pytest.mark.parametrize("a, b, same", [
    ("2001:db8::1", "2001:DB8::1", True), ("aabb.cc00.0100", "AABB.CC00.0100", True), ("fe80::1%12", "FE80::1%12", True),  # TNX78
    ("2001:db8::5", "2001:db8:0::5", False), ("192", "192.0.2.5", False), ("0011", "0011.2233.4455", False),  # TNX79
    (N9K + "(FDO1)", N9K, True), ("bldg1.sw1", "bldg1.sw1.example.net", True), (A, B, False),  # TNX80, 81, 83
    ("core.1", "core.1.2", True), ("SW1.a.example ", "sw1.a.example", True),  # TNX84 (a stated limit), 85
])
def test_TNX78_to_TNX85_compare(a: str, b: str, same: bool, link: bool) -> None:
    for x, y in ((a, b), (b, a)):
        d = compare(made(x, link), made(y, link))
        assert (d.nodes_removed, d.nodes_added) == (([], []) if same else ([x], [y]))
        assert bool(d) is not same and len(d.links_removed) == len(d.links_added) == (link and not same)


def test_TNX82_a_short_name_that_fits_two() -> None:
    d = compare(Topology(["sw1"], [], []), Topology([A, B], [], []))
    assert (d.nodes_removed, d.nodes_added) == (["sw1"], [A, B])


def test_TNX114_a_failed_name_that_fits_two() -> None:
    links = [Link("a1", "1", "bldg1.sw1.example.com", "1"), Link("a1", "2", "bldg1.sw1.example.net", "1")]
    d = compare(Topology([], links, []), Topology(["a1"], [], [("BLDG1.sw1", "no answer")]))
    assert d.links_not_read == links and not d.links_removed


def test_TNX86_a_failed_name_with_a_serial() -> None:
    d = compare(Topology([], [Link("a1", "1", N9K, "1")], []), Topology(["a1"], [], [(N9K + "(FDO1)", "no answer")]))
    assert d.links_not_read == [Link("a1", "1", N9K, "1")] and not d.links_removed


def test_TNX87_two_domains_and_a_failed_device(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = "sw9.site-a.example", "sw9.site-b.example"
    net: Net = {"a1": [("Gi0/1", a, "Gi0/1")], "b1": [("Gi0/1", b, "Gi0/2")]}
    d = compare(build(monkeypatch, net), build(monkeypatch, net | {"a1": None}))
    assert str(d).split("\n")[:2] == ["Links", f"  ? a1 Gi0/1 -- {a} Gi0/1: seen before only. Not read after: a1."]
    assert not (d.links_removed or d.links_added or d.nodes_removed or d.nodes_added)


def test_TNX88_who_answers_can_change_which_devices_are_one(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    net: Net = {"dist": hear(A), "dist2": hear(B), "sw1": back(1)}  # a stated limit
    d = compare(build(monkeypatch, net), build(monkeypatch, net | {"dist2": None}))
    assert d.links_removed == [Link("dist", G(1), A, G(24))] and d.nodes_removed == [A]
    assert d.links_not_read == [Link("dist2", G(1), B, G(24))] and not d.links_added
    assert capsys.readouterr().err == line("sw1", A, " 1 more pair is like this.")


def test_the_two_forms_of_the_rule_agree() -> None:
    names = [*POOL, "a", "a.b", "a.b.c", ".", ".x", "n(F)", "n", "192.0.2.5(FDO1)", "fe80::1%x/0", "fe80::1%x/0.1", "x y", "SW1.example.net "]
    for x, y in itertools.product(names, names):
        assert (y in module._fitting([x], names)[x]) == module._fits(x, y) == module._fits(y, x), (x, y)
        assert module._form(module._form(x)) == module._form(x)
