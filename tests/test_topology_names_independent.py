"""Independent tests of the names of devices in `topology()`, `neighbors()` and `compare` (DESIGN.md 91.28).

Written from the words of the contract, before the code existed. Each test names its case (TNX...). Most cases run twice:
on false rows in the place of the private `bogolang.topology._neighbors`, and on made-up answers read with BOGO_REPLAY.
Ordinary names are held against the rule of 0.3.0, written here a second time (`cut_at_the_first_dot`), and odd names
against `devices_of`, written here from TN-1 to TN-7. Nothing is contacted: no socket, no session.
"""
from __future__ import annotations

import copy
import dataclasses
import pickle
import random
import re
import sys
from collections.abc import Iterable
from itertools import permutations
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from bogolang import device
from bogolang import topology as T
from bogolang.device import Device
from bogolang.net import IP, MAC, Intf
from bogolang.snapshot import compare
from bogolang.topology import Link, Neighbor, Topology, neighbors, topology
from test_topology_compare_independent import T as net_of
from test_topology_compare_independent import fields, gives, same

A, B = "sw1.site-a.example.com", "sw1.site-b.example.com"
CA, CB, CC = (f"core.site-{x}.example.com" for x in "abc")
M, FULL = "sw1.mgmt.example.net", "sw1.example.net"
Row = tuple[str, ...]  # local port, name, far port, then the addresses announced


def tnm1(x: str, y: str, more: int = 0) -> str:
    tail = "" if not more else " 1 more pair is like this." if more == 1 else f" {more} more pairs are like this."
    return (f"topology(): {x!r} and {y!r} may be one device. Nothing in the answers shows that they are, "
            f"so they are kept as two.{tail}\n")


def L(*texts: str) -> list[Link]:
    """Links written `a 1 - b 2`, as topology() gives them: the smaller end first, in sorted order, each once."""
    ends = [sorted(tuple(e.split()) for e in t.split(" - ")) for t in texts]
    return sorted(Link(*x, *y) for x, y in ends)


# ================================================================ the two ways to give an answer


def cdp(row: Row) -> str:
    local, name, far, *ips = row
    lines = "".join(f"  IPv6 address: {a}  ({'link-local' if a.startswith('fe80') else 'global unicast'})\n" if ":" in a
                    else f"  IP address: {a}\n" for a in ips)
    return (f"-------------------------\nDevice ID: {name}\nEntry address(es):\n{lines}Platform: cisco C9300-48P,  "
            f"Capabilities: Router Switch IGMP\nInterface: {local.replace("Gi", "GigabitEthernet")},  Port ID (outgoing port): {far}\nHoldtime : 150 "
            "sec\n\nVersion :\nCisco IOS Software, Version 17.9.4a, RELEASE SOFTWARE (fc3)\n\nadvertisement version: 2\n"
            f"Duplex: full\nManagement address(es):\n{lines}\n")


def lldp(row: Row) -> str:
    local, name, far, *ips = row
    lines = "".join(f"    {'IPV6' if ':' in a else 'IP'}: {a}\n" for a in ips)
    return (f"------------------------------------------------\nLocal Intf: {local}\nChassis id: 00aa.bb00.0201\nPort id: {far}\n"
            f"Port Description: uplink\nSystem Name: {name}\n\nSystem Description:\nCisco IOS Software, Version 17.3.4a, "
            "RELEASE SOFTWARE (fc3)\n\nTime remaining: 101 seconds\nSystem Capabilities: B,R\nEnabled Capabilities: R\n"
            + (f"Management Addresses:\n{lines}" if ips else "Management Addresses - not advertised\n")
            + "Auto Negotiation - not supported\nPhysical media capabilities - not advertised\nMedia Attachment Unit type - not "
            "advertised\nVlan ID: - not advertised\n\n")


def put(root: Path, name: str, by_cdp: Iterable[Row] = (), by_lldp: Iterable[Row] = ()) -> None:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    c, l = list(by_cdp), list(by_lldp)
    (folder / "show_cdp_neighbors_detail.txt").write_text(
        "".join(map(cdp, c)) + f"\nTotal cdp entries displayed : {len(c)}\n", encoding="utf-8")
    (folder / "show_lldp_neighbors_detail.txt").write_text(
        "".join(map(lldp, l)) + f"\nTotal entries displayed: {len(l)}\n", encoding="utf-8")


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "saved"
    root.mkdir()
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", lambda *a, **k: pytest.fail("a live session"))
    return root


def neighbour(d: str, row: Row) -> Neighbor:
    ips = tuple(IP(a) for a in row[3:])
    return Neighbor(d, Intf(row[0]), row[1], row[2], "", ips[0] if ips else None, "cdp", ips)


def false_rows(monkeypatch: pytest.MonkeyPatch, net: dict[str, list[Row] | None]) -> None:
    def fake(d: Device) -> tuple[list[Neighbor], bool]:
        rows = net[d.name]
        if rows is None:
            raise RuntimeError("no answer")
        return [neighbour(d.name, r) for r in rows], False

    monkeypatch.setattr(T, "_neighbors", fake)


def listed(names: Iterable[str], ips: dict[str, str]) -> list[Device]:
    """Every device has an address of its own that nobody announces, unless the case gives one."""
    return [Device(name=n, ip=IP(ips.get(n, "203.0.113.250" if n == "dist" else f"203.0.113.{i}")), platform="iosxe")
            for i, n in enumerate(names, 1)]


# ================================================================ the cases


class Case(NamedTuple):
    no: str
    net: dict[str, list[Row] | None]  # the list, in its order, with what each device hears; None: it fails
    nodes: list[str]
    links: list[Link] | None = None
    line: str = ""
    ips: dict[str, str] = {}
    addresses: dict[str, list[str]] = {}
    replay: bool = True


def G(i: int) -> str:
    return f"Gi1/0/{i}"


def dist(no: str, hears: list[Any], nodes: list[str], links: list[Link] | None = None, line: str = "", back: Iterable[str] = (),
         lonely: Iterable[str] = (), more: dict[str, list[Row] | None] | None = None, ips: dict[str, str] | None = None,
         **rest: Any) -> Case:
    """`dist` hears the names, first on Gi1/0/1. back: name=place in that order, or the name alone for the first place."""
    rows: list[Row] = [(G(i), n, G(24)) if isinstance(n, str) else (G(i), n[0], G(24), *n[1:]) for i, n in enumerate(hears, 1)]
    net: dict[str, list[Row] | None] = {"dist": rows}
    for b in back:
        name, _, place = b.partition("=")
        net[name] = [(G(24), "dist", G(int(place or 1)))]
    net.update({n: [] for n in lonely})
    net.update(more or {})
    return Case(no, net, ["dist", *nodes], links, line, ips or {}, **rest)


ONE1 = {"sw1": "192.0.2.1"}
FIVE = [f"sw1.s{i}.example.com" for i in range(1, 6)]
SA, SB = "sw2.site-a.example.com", "sw2.site-b.example.com"
RACK, OLD, NEW = "192.rack.example.org", "sw1.a-old.example.org", "sw1.z-new.example.org"
V6 = "2001:db8::192"
NOTHING = ["fe80::1", "127.0.0.1", "127.9.9.9", "::1", "0.0.0.0", "::"]  # addresses that prove nothing
REAL = ["192.0.2.1", "2001:db8::1"]
LAB_N, LAB_C = "sw1.lab.example.net", "sw1.lab.example.com"
ESC_A, ESC_B = "sw1\x1b[31m.a", "sw1\x1b[31m.b\nx"
CASES = [
    # the names
    dist("TNX1", [("192.0.2.5", "192.0.2.5"), ("192.0.2.6", "192.0.2.6")], ["192.0.2.5", "192.0.2.6"],
         L("192.0.2.5 Gi1/0/24 - dist Gi1/0/1", "192.0.2.6 Gi1/0/24 - dist Gi1/0/2"),
         addresses={"192.0.2.5": ["192.0.2.5"], "192.0.2.6": ["192.0.2.6"], "dist": ["203.0.113.250"]}),
    dist("TNX4", ["2001:db8::192.0.2.5", "2001:db8::192.0.2.6"], ["2001:db8::192.0.2.5", "2001:db8::192.0.2.6"]),
    dist("TNX5", ["2001:db8::5", "2001:db8::6"], ["2001:db8::5", "2001:db8::6"]),
    dist("TNX6", ["2001:db8::5", "2001:DB8::5"], ["2001:DB8::5"]),
    dist("TNX7", ["2001:db8::5", "2001:db8:0::5"], ["2001:db8::5", "2001:db8:0::5"]),
    dist("TNX8", ["fe80::1%Vlan10", "fe80::1%Vlan20"], ["fe80::1%Vlan10", "fe80::1%Vlan20"]),
    dist("TNX9", ["fe80::1%ge-0/0/0", "fe80::1%ge-0/0/0.0"], ["fe80::1%ge-0/0/0"]),
    dist("TNX10", ["::ffff:192.0.2.5", "192.0.2.5"], ["::ffff:192.0.2.5", "192.0.2.5"]),
    dist("TNX11", ["SW1.example.net"], ["sw1"], L("dist Gi1/0/1 - sw1 Gi1/0/24"), back=["sw1"]),
    dist("TNX12", ["sw1.example.net."], ["sw1"], L("dist Gi1/0/1 - sw1 Gi1/0/24"), back=["sw1"]),
    dist("TNX13", [A, B], [A, B], L(f"dist Gi1/0/1 - {A} Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24"), back=[A, B + "=2"]),
    dist("TNX14", [A, B], [A, B]),
    dist("TNX15", ["bldg1.sw1.example.net", "bldg1.sw2.example.net"], ["bldg1.sw1", "bldg1.sw2.example.net"],
         L("dist Gi1/0/1 - bldg1.sw1 Gi1/0/24", "dist Gi1/0/2 - bldg1.sw2.example.net Gi1/0/24"), back=["bldg1.sw1"]),
    dist("TNX16", ["core.1", "core.2"], ["core.1", "core.2"]),
    dist("TNX17", ["AP001a.2b3c.4d5e", "AP001a.2b99.0001"], ["AP001a.2b3c.4d5e", "AP001a.2b99.0001"]),
    dist("TNX18", ["0011.2233.4455", "0011.2299.0001"], ["0011.2233.4455", "0011.2299.0001"]),
    dist("TNX19", ["001a.2b3c.4d5e", "001A.2B3C.4D5E"], ["001A.2B3C.4D5E"]),
    dist("TNX20", ["001a.2b3c.4d5e", "00:1a:2b:3c:4d:5e"], ["001a.2b3c.4d5e", "00:1a:2b:3c:4d:5e"]),
    dist("TNX20 three forms", ["001a.2b3c.4d5e", "00:1a:2b:3c:4d:5e", "00-1a-2b-3c-4d-5e"],
         ["001a.2b3c.4d5e", "00:1a:2b:3c:4d:5e", "00-1a-2b-3c-4d-5e"]),
    dist("TNX21", ["sw1", "sw1.example", FULL], ["sw1"]),
    dist("TNX22", ["sw1", "sw1.lab", "sw1.lab.example.net", "sw1.lab.example.com"],
         ["sw1", "sw1.lab", "sw1.lab.example.net", "sw1.lab.example.com"]),
    dist("TNX23", ["sw1", "sw10.example.net"], ["sw1", "sw10.example.net"]),
    dist("TNX24", ["sw1", A, B], ["sw1", A, B]),
    dist("TNX25", ["192", "192.0.2.5"], ["192", "192.0.2.5"]),
    dist("TNX26", ["192.0.2.5.example.net"], ["192.0.2.5"], L("dist Gi1/0/1 - 192.0.2.5 Gi1/0/24"), back=["192.0.2.5"]),
    dist("TNX27", ["192", "192.0.2.5.example.net"], ["192"]),
    dist("TNX29", ["n9k(FDO1)", "n9k"], ["n9k(FDO1)", "n9k"]),
    dist("TNX30", ["n9k.example.net(FDO1)", "n9k.example.net(FDO2)"], ["n9k.example.net(FDO1)"]),
    dist("TNX31", ["n9k.example.net", "n9k.example.net(FDO1).", "n9k.example.net(FDO1)(x)"], ["n9k.example.net"]),
    dist("TNX32", ["192.0.2.5(FDO1)", "192.0.2.5"], ["192.0.2.5"]),
    dist("TNX33", ["S\u00c91.example.net", "s\u00e91"], ["S\u00c91.example.net"]),
    dist("TNX34", ["sw1", "SW1.example.net "], ["SW1.example.net "], replay=False),
    # with the two full names: `sw1` is a beginning of the other name whatever stands at its end
    dist("TNX12 two full names", ["sw1.example.net.", "SW1.example.net", "sw1.example.net . "], ["SW1.example.net"], replay=False),
    dist("TNX34 two full names", ["SW1.example.net ", " sw1.example.net"], [" sw1.example.net"], replay=False),
    # a device and what it hears
    Case("TNX35", {"core": [(G(1), CB, G(2), "192.0.2.2")]}, ["core", CB], L(f"core Gi1/0/1 - {CB} Gi1/0/2"), ips={"core": "192.0.2.1"}),
    Case("TNX36", {"core": [(G(1), CB, G(1), "192.0.2.2")]}, ["core", CB], L(f"core Gi1/0/1 - {CB} Gi1/0/1"), ips={"core": "192.0.2.1"}),
    Case("TNX37", {"sw1": [(G(1), FULL, G(2)), (G(2), FULL, G(1))]}, ["sw1"], L("sw1 Gi1/0/1 - sw1 Gi1/0/2")),
    Case("TNX38", {"sw1": [(G(1), FULL, G(2)), (G(2), FULL, G(1)), (G(3), FULL, G(4))]}, ["sw1", FULL],
         L(*(f"sw1 Gi1/0/{x} - {FULL} Gi1/0/{y}" for x, y in ((1, 2), (2, 1), (3, 4))))),
    Case("TNX39", {CA: [(G(1), CB, G(2), "192.0.2.1")]}, [CA, CB], L(f"{CA} Gi1/0/1 - {CB} Gi1/0/2"), tnm1(CA, CB), {CA: "192.0.2.1"}),
    Case("TNX40", {CA: [(G(1), "core", G(2))]}, [CA, "core"], L(f"{CA} Gi1/0/1 - core Gi1/0/2")),
    Case("TNX41", {"core": [(G(1), CB, G(2))], "dist": [(G(1), CA, G(3))]}, ["core", CB, "dist"],
         L(f"core Gi1/0/1 - {CB} Gi1/0/2", "core Gi1/0/3 - dist Gi1/0/1")),
    Case("TNX42", {"sw1": [(G(1), "sw1.lab", G(2))], "dist": [(G(1), "sw1.lab.example.net", G(24))]}, ["sw1", "sw1.lab", "dist"],
         L("sw1 Gi1/0/1 - sw1.lab Gi1/0/2", "dist Gi1/0/1 - sw1.lab Gi1/0/24")),
    Case("TNX43", {"sw1": [(G(1), "SW1.example.net", G(2))], "SW1.example.net": [(G(2), "sw1", G(1))]}, ["sw1", "SW1.example.net"],
         L("sw1 Gi1/0/1 - SW1.example.net Gi1/0/2")),
    *(Case(f"TNX98 {ip}", {"sw1": [(G(9), FULL, G(9), ip), (G(24), "dist", G(1))], "dist": [(G(1), FULL, G(24), ip)]},
           ["dist", "sw1", FULL], L("dist Gi1/0/1 - sw1 Gi1/0/24", f"dist Gi1/0/1 - {FULL} Gi1/0/24", f"sw1 Gi1/0/9 - {FULL} Gi1/0/9"),
           tnm1("sw1", FULL), {"sw1": ip}) for ip in ("192.0.2.1", "2001:db8::1")),
    Case("TNX99 no address", {"sw1": [(G(9), FULL, G(9))]}, ["sw1", FULL], L(f"sw1 Gi1/0/9 - {FULL} Gi1/0/9")),
    Case("TNX99 link-local", {"sw1": [(G(9), FULL, G(9), "fe80::1")]}, ["sw1", FULL], L(f"sw1 Gi1/0/9 - {FULL} Gi1/0/9"),
         ips={"sw1": "fe80::1"}),
    Case("TNX100", {"sw1": [(G(1), "rt9", G(2), "192.0.2.1")]}, ["sw1", "rt9"], L("sw1 Gi1/0/1 - rt9 Gi1/0/2"), ips=ONE1),
    Case("TNX101 each its own", {"sw1": [(G(1), FULL, G(1), "192.0.2.2")], FULL: [(G(1), "sw1", G(1), "192.0.2.1")]}, ["sw1", FULL],
         L(f"sw1 Gi1/0/1 - {FULL} Gi1/0/1"), "", {"sw1": "192.0.2.1", FULL: "192.0.2.2"}),
    Case("TNX101", {"sw1": [(G(1), FULL, G(1), "192.0.2.1")], FULL: [(G(1), "sw1", G(1), "192.0.2.2")]}, ["sw1", FULL],
         L(f"sw1 Gi1/0/1 - {FULL} Gi1/0/1"), tnm1("sw1", FULL), {"sw1": "192.0.2.1", FULL: "192.0.2.2"}),
    Case("TNX102", {"core": [(G(1), CB, G(2), "192.0.2.2")], "dist": [(G(1), CC, G(3), "192.0.2.3")]}, ["core", CB, "dist"],
         L(f"core Gi1/0/1 - {CB} Gi1/0/2", "core Gi1/0/3 - dist Gi1/0/1"), ips={"core": "192.0.2.1"}),
    Case("TNX103 crossed", {"core": [(G(1), CB, G(2)), (G(2), CB, G(1))]}, ["core"], L("core Gi1/0/1 - core Gi1/0/2")),
    Case("TNX103 straight", {"core": [(G(1), CB, G(1)), (G(2), CB, G(2))]}, ["core", CB],
         L(f"core Gi1/0/1 - {CB} Gi1/0/1", f"core Gi1/0/2 - {CB} Gi1/0/2")),
    # two names of the list
    *(Case(f"TNX90 {i}", dict.fromkeys(two, []), ["sw1", "SW1.example.net"], [], "", {"sw1": "192.0.2.1", "SW1.example.net": "192.0.2.2"},
           {"sw1": ["192.0.2.1"], "SW1.example.net": ["192.0.2.2"]})
      for i, two in enumerate((("sw1", "SW1.example.net"), ("SW1.example.net", "sw1")), 1)),
    Case("TNX91", {"core": [], CB: []}, ["core", CB], [], ips={"core": "2001:db8::1", CB: "2001:db8::5"}),
    Case("TNX92", {"sw1": [(G(24), "dist", G(1))], FULL: [(G(24), "dist", G(1))], "dist": [(G(1), FULL, G(24), "192.0.2.1", "192.0.2.2")]},
         [FULL, "dist"], L("dist Gi1/0/1 - sw1 Gi1/0/24", f"dist Gi1/0/1 - {FULL} Gi1/0/24"), "", {"sw1": "192.0.2.1", FULL: "192.0.2.2"},
         {FULL: ["192.0.2.2", "192.0.2.1"]}),
    Case("TNX93", {"sw1": [], "sw1.lab": [], "sw1.lab.example.net": []}, ["sw1.lab", "sw1.lab.example.net"], [],
         ips={"sw1": "192.0.2.1", "sw1.lab": "192.0.2.1", "sw1.lab.example.net": "192.0.2.3"}),
    dist("TNX104", [CB], ["core"], L("dist Gi1/0/1 - core Gi1/0/24"), lonely=["core"]),
    dist("TNX105", [B], ["sw1", A], L("dist Gi1/0/1 - sw1 Gi1/0/24"), lonely=["sw1", A]),
    # TN-4 "not one device", TN-5 "also by way of a third name": 192 has no way to 192.0.2.5 but the name heard
    dist("TNX93 by a third name", ["192.0.2.5.example.net"], ["192", "192.0.2.5"], L("dist Gi1/0/1 - 192.0.2.5 Gi1/0/24"),
         lonely=["192", "192.0.2.5"]),
    # a device that hears itself, under its own name, on a port looped to itself: the same name is not another name
    Case("one name, its own address", {"sw1": [(G(1), "sw1", G(1), "192.0.2.1")]}, ["sw1"], L("sw1 Gi1/0/1 - sw1 Gi1/0/1"), ips=ONE1),
    # one device that the list holds as an address and as a name: a name, by its longest form (TN-6)
    dist("an address and a name", [(RACK, "192.0.2.9")], ["192.0.2.5.example.net"], L("dist Gi1/0/1 - 192.0.2.5.example.net Gi1/0/24"),
         lonely=["192.0.2.5", "192.0.2.5.example.net"], ips={"192.0.2.5": "192.0.2.9", "192.0.2.5.example.net": "192.0.2.9"}),
    dist("an address alone", [(RACK, "192.0.2.9")], ["192.0.2.5", RACK], lonely=["192.0.2.5"], ips={"192.0.2.5": "192.0.2.9"}),
    # two devices of the list, one hears the other, and one candidate announces the ip of both: neither takes it (TN-6)
    Case("one candidate, both announced", {CA: [(G(1), CB, G(1))], CB: [(G(1), CA, G(1))], "dist": [(G(1), CC, G(24), "192.0.2.1")]},
         [CA, CB, CC, "dist"], L(f"{CA} Gi1/0/1 - {CB} Gi1/0/1", f"dist Gi1/0/1 - {CC} Gi1/0/24"), ips=dict.fromkeys((CA, CB), "192.0.2.1")),
    Case("one candidate, both announced and in doubt",
         {"sw1": [(G(1), "sw1.lab", G(1))], "sw1.lab": [(G(1), "sw1", G(1))],
          "dist": [(G(1), LAB_N, G(24), "192.0.2.1"), (G(2), LAB_C, G(24))]},
         ["sw1", "sw1.lab", LAB_N, LAB_C, "dist"], None, tnm1("sw1", LAB_C, 3), dict.fromkeys(("sw1", "sw1.lab"), "192.0.2.1")),
    *(Case(f"one candidate, one announced, {ip}",
           {M: [(G(1), "sw1", G(1))], "sw1": [], "dist": [(G(1), A, G(24), ip), (G(2), B, G(24))]},
           ["sw1", M, A, B, "dist"], L(f"sw1 Gi1/0/1 - {M} Gi1/0/1", f"dist Gi1/0/1 - {A} Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24"),
           tnm1("sw1", A, 3), dict.fromkeys((M, "sw1"), ip)) for ip in ("192.0.2.1", "2001:db8::1")),
    # the same network, the other device before and behind sw1.lab in the natural order: its domain decides nothing
    *(Case(f"one candidate, one announced, {x}",
           {"sw1.lab": [], x: [(G(1), "sw1.lab", G(1))], "dist": [(G(1), LAB_N, G(24), "192.0.2.1"), (G(2), LAB_C, G(24))]},
           ["sw1.lab", x, LAB_N, LAB_C, "dist"],
           L(f"{x} Gi1/0/1 - sw1.lab Gi1/0/1", f"dist Gi1/0/1 - {LAB_N} Gi1/0/24", f"dist Gi1/0/2 - {LAB_C} Gi1/0/24"),
           tnm1(first, LAB_C, 3), dict.fromkeys((x, "sw1.lab"), "192.0.2.1")) for x, first in ((OLD, OLD), (NEW, "sw1.lab"))),
    # an address that proves nothing: no proof for two names of the list (TN-4), none for a name heard (TN-6)
    *(Case(f"a listed pair, {ip}", {"sw1": [], FULL: []}, ["sw1", FULL], [], ips=dict.fromkeys(("sw1", FULL), ip)) for ip in NOTHING),
    *(Case(f"a listed pair, {ip}", {"sw1": [], FULL: []}, [FULL], [], ips=dict.fromkeys(("sw1", FULL), ip)) for ip in REAL),
    *(dist(f"a name heard, {ip}", [(FULL, ip)], [M, FULL], L(f"dist Gi1/0/1 - {FULL} Gi1/0/24", f"dist Gi1/0/1 - {M} Gi1/0/24"),
           tnm1(M, FULL), back=[M], ips={M: ip}) for ip in NOTHING),
    *(dist(f"a name heard, {ip}", [(FULL, ip)], [M], L(f"dist Gi1/0/1 - {M} Gi1/0/24"), back=[M], ips={M: ip}) for ip in REAL),
    # what a neighbour announces for a name of the list counts in TN-4 too, but not such an address
    *(dist(f"a listed pair, {ip} announced", [("sw1", ip)], ["sw1", FULL], lonely=["sw1", FULL], ips={FULL: ip}) for ip in NOTHING),
    *(dist(f"a listed pair, {ip} announced", [("sw1", ip)], [FULL], lonely=["sw1", FULL], ips={FULL: ip}) for ip in REAL),
    # TN-7 (a), "the domain of some name": the list holds `dist`, which has none, and `sw1` has none. Only sw1.b loses its line
    dist("no domain is no domain", ["sw1", "sw1.b", "sw8.a"], ["sw1.a", "sw9.b", "sw1", "sw1.b", "sw8.a"], line=tnm1("sw1.a", "sw1"),
         lonely=["sw1.a", "sw9.b"]),
    # an IPv6 address with an IPv4 tail is not cut
    dist("an IPv4 tail", [V6, V6 + ".0.2.5"], [V6, V6 + ".0.2.5"], L(f"dist Gi1/0/1 - {V6} Gi1/0/24", f"dist Gi1/0/2 - {V6}.0.2.5 Gi1/0/24")),
    dist("an IPv4 tail, listed", [(V6 + ".0.2.5", "192.0.2.1")], [V6, V6 + ".0.2.5"], L(f"dist Gi1/0/1 - {V6}.0.2.5 Gi1/0/24"),
         lonely=[V6], ips={V6: "192.0.2.1"}, replay=False),
    Case("an IPv4 tail, both listed", {V6: [], V6 + ".0.2.5": []}, [V6, V6 + ".0.2.5"], [],
         ips=dict.fromkeys((V6, V6 + ".0.2.5"), "192.0.2.1"), replay=False),
    # TNM1 when the list has two forms of one device: the longest one counts, the pair once
    dist("two forms, one pair", [FULL], ["sw1.lab", FULL], line=tnm1("sw1.lab", FULL), lonely=["sw1.lab.rack", "sw1.lab"],
         ips=dict.fromkeys(("sw1.lab.rack", "sw1.lab"), "192.0.2.1")),
    dist("two forms, the domain of the longest", [FULL, "sw9.lab.rack"], ["sw1.lab", FULL, "sw9.lab.rack", "sw8.example.net"],
         lonely=["sw1.lab.rack", "sw1.lab", "sw8.example.net"], ips=dict.fromkeys(("sw1.lab.rack", "sw1.lab"), "192.0.2.1")),
    dist("two forms, the domain of the short one", [FULL, "sw9.lab"], ["sw1.lab", FULL, "sw9.lab", "sw8.example.net"],
         line=tnm1("sw1.lab", FULL), lonely=["sw1.lab.rack", "sw1.lab", "sw8.example.net"],
         ips=dict.fromkeys(("sw1.lab.rack", "sw1.lab"), "192.0.2.1")),
    dist("two forms, the order of the longest", ["sw1.c.example"], ["sw1.a", "sw1.a-b", "sw1.c.example"],  # .a before .a-b before .a.z
         line=tnm1("sw1.a-b", "sw1.c.example", 1), lonely=["sw1.a.z", "sw1.a", "sw1.a-b"],
         ips=dict.fromkeys(("sw1.a.z", "sw1.a"), "192.0.2.1")),
    Case("two forms, one echo", {n: [(G(i), B, G(i), "192.0.2.1")] for i, n in ((2, "sw1.lab"), (1, "sw1"))}, ["sw1", B],
         L(f"sw1 Gi1/0/1 - {B} Gi1/0/1", f"sw1.lab Gi1/0/2 - {B} Gi1/0/2"), tnm1("sw1", B), dict.fromkeys(("sw1.lab", "sw1"), "192.0.2.1")),
    # TN-7 (b) gives no line when one of the two is an address
    *(Case(f"no echo of an address {i}", {x: [(G(1), y, G(1), "192.0.2.1")]}, [x, y], L(f"{x} Gi1/0/1 - {y} Gi1/0/1"), ips={x: "192.0.2.1"},
           replay=":" not in x)
      for i, (x, y) in enumerate((("192.0.2.5", "192.0.7.7"), ("192", "192.0.7.7"), ("192.0.2.5", RACK),
                                  ("2001:db8::192.0.2.5", "2001:db8::192.0.7.7"), ("0011.2233.4455", "0011.2299.0001")), 1)),
    Case("an echo of a number that is no address", {"192": [(G(1), RACK, G(1), "192.0.2.1")]}, ["192", RACK],
         L(f"192 Gi1/0/1 - {RACK} Gi1/0/1"), tnm1("192", RACK), {"192": "192.0.2.1"}),
    # the address
    *(dist(f"{no}", [(A, x), (B, y)], ["sw1", B], L("dist Gi1/0/1 - sw1 Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24"), back=["sw1"],
           ips={"sw1": x}, addresses={"sw1": [x], B: [y]})
      for no, x, y in (("TNX45", "192.0.2.1", "192.0.2.2"), ("TNX46", "2001:db8::1", "2001:db8::2"))),
    dist("TNX47", [(FULL, "192.0.2.1")], [M], L(f"dist Gi1/0/1 - {M} Gi1/0/24"), back=[M], ips={M: "192.0.2.1"}),
    dist("TNX48", [(A, "192.0.2.1"), (B, "192.0.2.2")], ["sw1", "dist2", B],
         L("dist Gi1/0/1 - sw1 Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24", "dist2 Gi1/0/1 - sw1 Gi1/0/23"), back=["sw1"], ips=ONE1,
         more={"dist2": [(G(1), "sw1", G(23), "192.0.2.1")]}),
    dist("TNX49", [(A, "192.0.2.1"), (B, "192.0.2.1")], ["sw1", A, B], line=tnm1("sw1", A, 1), back=["sw1"], ips=ONE1),
    dist("TNX50", [(FULL, "fe80::1")], [M, FULL], line=tnm1(M, FULL), back=[M], ips={M: "fe80::1"}),
    dist("TNX51", [(FULL, "192.0.2.1")], [M, FULL], line=tnm1(M, FULL), back=[M], ips={M: "2001:db8::1"}),
    dist("TNX52", [A, (B, "192.0.2.1")], [A, B], back=[A], ips={A: "192.0.2.1"}),
    dist("TNX53", [(FULL, "192.0.2.1", "192.0.2.9")], ["sw1.oob.example.net"], L("dist Gi1/0/1 - sw1.oob.example.net Gi1/0/24"),
         lonely=[M, "sw1.oob.example.net"], ips={M: "192.0.2.1", "sw1.oob.example.net": "192.0.2.9"}),
    dist("TNX53 taken by the other", [(FULL, "192.0.2.1")], [M, "sw1.oob.example.net"], L(f"dist Gi1/0/1 - {M} Gi1/0/24"),
         lonely=[M, "sw1.oob.example.net"], ips={M: "192.0.2.1", "sw1.oob.example.net": "192.0.2.9"}),
    dist("TNX54", [(FULL, "192.0.2.1")], [M], L(f"dist Gi1/0/1 - {M} Gi1/0/24"), more={M: None}, ips={M: "192.0.2.1"}),
    dist("TNX55", [(FULL, "192.0.2.1")], [M.upper()], L(f"dist Gi1/0/1 - {M.upper()} Gi1/0/24"), lonely=[M, M.upper()],
         ips={M: "192.0.2.1", M.upper(): "192.0.2.9"}),
    Case("TNX56", {"sw1": [], A: [], B: []}, ["sw1", A, B], []),
    dist("TNX57", [("sw5.example.net", "192.0.2.5")], ["192.0.2.5", "sw5.example.net"], back=["192.0.2.5"], ips={"192.0.2.5": "192.0.2.5"}),
    dist("TNX57 an address is no candidate", [("192.0.2.5", "192.0.2.1")], ["192", "192.0.2.5"], lonely=["192"], ips={"192": "192.0.2.1"}),
    dist("TNX57 another first part", [("rt9.example.net", "192.0.2.1")], ["sw7", "rt9.example.net"], lonely=["sw7"],
         ips={"sw7": "192.0.2.1"}),
    dist("TNX89", [(A, "192.0.2.1"), (B, "192.0.2.2")], ["sw1", A, B], line=tnm1("sw1", B), lonely=["sw1", A],
         ips={"sw1": "192.0.2.1", A: "192.0.2.1"}),
    # the message
    dist("TNX58", [A, B], ["sw1", A, B], L("dist Gi1/0/1 - sw1 Gi1/0/24", f"dist Gi1/0/1 - {A} Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24"),
         tnm1("sw1", A, 1), back=["sw1"]),
    dist("TNX59", [FULL], [M, FULL], line=tnm1(M, FULL), back=[M]),
    dist("TNX59 as .nodes spells them", ["SW1.example.net"], [M.upper(), "SW1.example.net"], line=tnm1(M.upper(), "SW1.example.net"),
         back=[M.upper()]),
    dist("TNX60", [A, "sw1", B], ["sw1", A, B], line=tnm1("sw1", A, 1), lonely=["sw1"]),
    dist("TNX61", FIVE, ["sw1", *FIVE], line=tnm1("sw1", FIVE[0], 4), lonely=["sw1"]),
    dist("TNX62", ["sw10.b.example", "sw10.a.example", "sw2.b.example", "sw2.a.example"],
         ["sw10", "sw2", "sw10.b.example", "sw10.a.example", "sw2.b.example", "sw2.a.example"], line=tnm1("sw2", "sw2.a.example", 3),
         lonely=["sw10", "sw2"]),
    Case("TNX63", {CA: [(G(1), CB, G(2))]}, [CA, CB], L(f"{CA} Gi1/0/1 - {CB} Gi1/0/2")),
    Case("TNX64", {"bldg1.sw1": [(G(1), "bldg1.core", G(2))], "bldg1.sw2": [(G(1), "bldg1.core", G(3))]},
         ["bldg1.sw1", "bldg1.sw2", "bldg1.core"], L("bldg1.sw1 Gi1/0/1 - bldg1.core Gi1/0/2", "bldg1.sw2 Gi1/0/1 - bldg1.core Gi1/0/3")),
    dist("TNX65", [B], [A, B], line=tnm1(A, B), lonely=[A]),
    dist("TNX94", [B, SA], [A, B, SA, SB], lonely=[A, SB]),
    dist("TNX95", [B, SA], [A, B, SA], line=tnm1(A, B), lonely=[A]),
    dist("TNX96", [B], [A, B, SB], line=tnm1(A, B), lonely=[A, SB]),
    dist("TNX97", ["sw1.lab.example.net", "sw1.lab.example.com", "sw3.lab"],
         ["sw1.lab", "sw2.lab.example.net", "sw1.lab.example.net", "sw1.lab.example.com", "sw3.lab"],
         line=tnm1("sw1.lab", "sw1.lab.example.com", 1), lonely=["sw1.lab", "sw2.lab.example.net"]),
    dist("TNX66", [ESC_B], [ESC_A, ESC_B], line=tnm1(ESC_A, ESC_B), lonely=[ESC_A], replay=False),
    # the spelling
    *(Case(f"TNX67 {i}", dict.fromkeys(two, []), [two[1]], [], "", dict.fromkeys(two, "192.0.2.1"), {two[1]: ["192.0.2.1"]})
      for i, two in enumerate((("sw1", "SW1.example.net"), ("SW1.example.net", "sw1")), 1)),
]
WAYS = [pytest.param(c, way, id=f"{c.no}-{way}") for c in CASES for way in ("rows", "replay") if c.replay or way == "rows"]


@pytest.mark.parametrize("case,way", WAYS)
def test_a_case(case: Case, way: str, saved: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    if way == "rows":
        false_rows(monkeypatch, case.net)
    else:
        for name, rows in case.net.items():
            if rows is not None:
                put(saved, name, rows)
    t = topology(listed(case.net, case.ips))
    got = capfd.readouterr()
    assert (t.nodes, got.out, got.err) == (sorted(case.nodes), "", case.line)
    if case.links is None:
        rows = case.net["dist"] or []
        assert {p for k in t.links for n, p in ((k.a, k.a_port), (k.b, k.b_port)) if n == "dist"} == {r[0] for r in rows}
    else:
        assert t.links == case.links
    assert list(t.addresses) == t.nodes
    for name, want in case.addresses.items():
        assert [str(a) for a in t.addresses[name]] == want
    assert [n for n, _ in t.failed] == [n for n, rows in case.net.items() if rows is None]


def test_every_case_of_the_table_is_here() -> None:
    """The cases with a test of their own stand below."""
    own = {2, 3, 28, 44, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, *range(78, 89)}
    there = {int(m[1]) for c in CASES if (m := re.match(r"TNX(\d+)", c.no))}
    assert there | own == set(range(1, 106)) and not there & own


def test_TNX2_no_way_through_two_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    false_rows(monkeypatch, {"sw-a": [(G(1), "192.0.2.5", G(24))], "sw-b": [(G(1), "192.0.2.6", G(24))]})
    assert topology(listed(["sw-a", "sw-b"], {})).path("sw-a", "sw-b") == []


def test_one_line_is_one_write(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: list[str] = []

    class Err:
        def write(self, text: str) -> int:
            writes.extend([text] if text else [])  # print(..., end="") writes an empty text of its own
            return len(text)

        def flush(self) -> None:
            pass

    false_rows(monkeypatch, {"dist": [(G(1), A, G(24)), (G(2), B, G(24))], "sw1": []})
    monkeypatch.setattr(sys, "stderr", Err())
    ds = listed(["dist", "sw1"], {})
    topology(ds)
    assert writes == [tnm1("sw1", A, 1)]
    topology(ds)
    assert writes == [tnm1("sw1", A, 1)] * 2  # once for each call


def test_a_device_listed_twice_each_entry_alone(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """TN-5: the loop cable is judged by the rows of each entry alone."""
    loop: list[Row] = [(G(1), FULL, G(2)), (G(2), FULL, G(1))]
    none: list[Row] = []
    for one_, two, alone in ((loop, none, True), (loop, loop, True), (loop[:1], loop[1:], False), (loop[:1], none, False),
                             (loop, loop[:1], False), (loop, [(G(3), FULL, G(3))], False)):
        for rows in ([one_, two], [two, one_]):
            ds = [Device(name="sw1", ip=IP(f"203.0.113.{i}"), platform="iosxe") for i in (1, 2)]
            of = {str(d.ip): r for d, r in zip(ds, rows)}
            monkeypatch.setattr(T, "_neighbors", lambda d: ([neighbour(d.name, r) for r in of[str(d.ip)]], False))
            assert topology(ds).nodes == (["sw1"] if alone else ["sw1", FULL]), rows
    assert capfd.readouterr().err == ""  # FULL announces no address


def test_TN12_the_old_key_is_gone() -> None:
    assert not hasattr(T, "_key")


# ================================================================ neighbors()


def shown(ns: list[Neighbor]) -> list[tuple[str, str, str, str]]:
    return [(str(n.local_port), n.name, n.port, n.source) for n in ns]


def one(root: Path, by_cdp: Iterable[Row], by_lldp: Iterable[Row] = (), name: str = "x") -> Device:
    put(root, name, by_cdp, by_lldp)
    return Device(name=name, ip=IP("203.0.113.1"), platform="iosxe")


@pytest.mark.parametrize("x,y", [("192.0.2.5", "192.0.2.6"), ("2001:db8::192.0.2.5", "2001:db8::192.0.2.6"), (A, B),
                                 ("0011.2233.4455", "0011.2299.0001")])
def test_TNX3_two_neighbours_on_one_port(x: str, y: str, saved: Path) -> None:
    d = one(saved, [(G(1), x, G(24)), (G(1), y, G(24))])
    assert shown(neighbors(d)) == [("Gi1/0/1", n, G(24), "cdp") for n in sorted((x, y), key=str.lower)]
    t = topology([d])
    assert t.nodes == sorted(["x", x, y]) and t.links == L(f"x Gi1/0/1 - {x} Gi1/0/24", f"x Gi1/0/1 - {y} Gi1/0/24")


@pytest.mark.parametrize("no,by_cdp,by_lldp,want", [
    ("TNX28", ["n9k.example.net(FDO1)"], ["n9k.example.net"], [("n9k.example.net(FDO1)", "cdp+lldp")]),
    ("TNX71", [A, B], ["sw1"], [("sw1", "lldp"), (A, "cdp"), (B, "cdp")]),
    ("TNX72", [A], ["SW1"], [(A, "cdp+lldp")]),
    ("TNX68", ["sw1"], [A], [("sw1", "cdp+lldp")]),
    ("TNX29", ["n9k(FDO1)"], ["n9k"], [("n9k", "lldp"), ("n9k(FDO1)", "cdp")]),
    ("one domain by each", [A], [B], [(A, "cdp"), (B, "lldp")]),
    ("an address", ["192.0.2.5"], ["192.0.2.6"], [("192.0.2.5", "cdp"), ("192.0.2.6", "lldp")]),
    ("one name twice", [A, A.upper()], [], [(A, "cdp")]),
])
def test_neighbors_on_one_port(no: str, by_cdp: list[str], by_lldp: list[str], want: list[Any], saved: Path,
                               capfd: pytest.CaptureFixture[str]) -> None:
    d = one(saved, [(G(1), n, G(24)) for n in by_cdp], [(G(1), n, G(24)) for n in by_lldp])
    assert [(n.name, n.source) for n in neighbors(d)] == want
    assert capfd.readouterr() == ("", "")


def test_TN9_a_port_knows_only_its_own_names(saved: Path) -> None:
    """`sw1` fits A and B in the whole answer; on Gi1/0/1 only A, on Gi1/0/2 only B."""
    d = one(saved, [(G(1), "sw1", G(24)), (G(2), "sw1", G(24))], [(G(1), A, G(24)), (G(2), B, G(24))])
    assert shown(neighbors(d)) == [("Gi1/0/1", "sw1", G(24), "cdp+lldp"), ("Gi1/0/2", "sw1", G(24), "cdp+lldp")]


@pytest.mark.parametrize("no,second", [("TNX68", ([(G(2), B, G(24))], [])), ("TNX69", ([(G(2), "sw1", G(24))], [(G(2), B, G(24))]))])
def test_TNX68_TNX69_the_full_name_of_lldp_is_not_lost(no: str, second: tuple[list[Row], list[Row]], saved: Path,
                                                       capfd: pytest.CaptureFixture[str]) -> None:
    d = one(saved, [(G(1), "sw1", G(24)), *second[0]], [(G(1), A, G(24)), *second[1]], "dist")
    t = topology([d])
    assert t.nodes == sorted(["dist", A, B]) and t.links == L(f"dist Gi1/0/1 - {A} Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24")
    assert capfd.readouterr().err == ""


@pytest.mark.parametrize("by", ["cdp", "lldp"])
def test_TN8_one_protocol_gives_two_names_on_one_port(by: str, saved: Path, capfd: pytest.CaptureFixture[str]) -> None:
    """`sw1` and A on Gi1/0/1 are one device. The row that comes first must not make B `sw1`."""
    for rows in permutations([(G(1), "sw1", G(24)), (G(1), A, G(24)), (G(2), B, G(24))]):
        d = one(saved, rows if by == "cdp" else (), rows if by == "lldp" else (), "dist")
        assert [n.local_port.short for n in neighbors(d)] == [G(1), G(2)], rows
        t = topology([d])
        assert (t.nodes, t.links) == (["dist", A, B], L(f"dist Gi1/0/1 - {A} Gi1/0/24", f"dist Gi1/0/2 - {B} Gi1/0/24")), rows
    assert capfd.readouterr() == ("", "")


def private(n: Neighbor) -> list[str]:
    """The names of the attributes of a Neighbor that are no field."""
    return [k for k in vars(n) if k not in {f.name for f in dataclasses.fields(n)}]


def test_TNX70_the_name_of_cdp_and_what_a_neighbor_shows(saved: Path) -> None:
    d = one(saved, [(G(1), "SW1", G(24), "192.0.2.1"), (G(2), "sw2", G(24))], [(G(1), FULL, G(24), "2001:db8::1")], "dist")
    n, _ = neighbors(d)
    assert topology([d]).nodes == ["SW1", "dist", "sw2"]
    by_hand = Neighbor("dist", Intf(G(1)), "SW1", G(24), n.platform, IP("192.0.2.1"), "cdp+lldp", (IP("192.0.2.1"), IP("2001:db8::1")))
    assert repr(n) == repr(by_hand) == "Neighbor(dist Gi1/0/1 -> SW1 Gi1/0/24, cdp+lldp)"
    assert n == by_hand and dataclasses.asdict(n) == dataclasses.asdict(by_hand)
    assert [f.name for f in dataclasses.fields(Neighbor)] == ["device", "local_port", "name", "port", "platform", "ip", "source", "addresses"]
    holds = [k for k in private(n) if vars(n)[k] == FULL]
    assert len(holds) == 1 and holds[0].startswith("_")
    for c in (copy.copy(n), copy.deepcopy(n), pickle.loads(pickle.dumps(n))):
        assert c == n and repr(c) == repr(n) and getattr(c, holds[0]) == FULL
    gone = dataclasses.replace(n)
    assert gone == n and getattr(gone, holds[0]) != FULL


def test_a_topology_carries_no_other_name(saved: Path) -> None:
    d = one(saved, [(G(1), "SW1", G(24))], [(G(1), FULL, G(24))], "dist")
    t = topology([d])
    for c in (t, copy.copy(t), copy.deepcopy(t), pickle.loads(pickle.dumps(t))):
        assert set(vars(c)) == {"nodes", "links", "failed", "addresses"} and FULL not in repr(vars(c))
        assert vars(c) == vars(t)


# ================================================================ Junos: a port announced as a number


def junos(root: Path, name: str, rows: list[tuple[str, int, str, int, str]]) -> None:
    """Local port, its number, the neighbour, its port as a number, its address."""
    entries = "".join(f"""
        <lldp-neighbor-information>
            <lldp-local-port-id>{number}</lldp-local-port-id>
            <lldp-local-interface>{port}</lldp-local-interface>
            <lldp-remote-chassis-id-subtype>Mac address</lldp-remote-chassis-id-subtype>
            <lldp-remote-chassis-id>00:00:5e:00:53:10</lldp-remote-chassis-id>
            <lldp-remote-port-id-subtype>Locally assigned</lldp-remote-port-id-subtype>
            <lldp-remote-port-id>{far}</lldp-remote-port-id>
            <lldp-remote-system-name>{other}</lldp-remote-system-name>
            <lldp-remote-management-address-info>
                <lldp-remote-management-address>{ip}</lldp-remote-management-address>
            </lldp-remote-management-address-info>
        </lldp-neighbor-information>""" for port, number, other, far, ip in rows)
    (root / name).mkdir()
    (root / name / f"{device._slug('show lldp neighbors detail | display xml')}.txt").write_text(
        f'<rpc-reply xmlns:junos="http://xml.juniper.net/junos/24.4R1/junos">\n    <lldp-neighbors-information junos:style="detail">'
        f"{entries}\n    </lldp-neighbors-information>\n</rpc-reply>\n", encoding="utf-8")


def junos_topology(ips: dict[str, str]) -> Topology:
    return topology([Device(name=n, ip=IP(i), platform="junos") for n, i in ips.items()])


def test_TNX44_a_loop_cable_told_by_numbers(saved: Path, capfd: pytest.CaptureFixture[str]) -> None:
    junos(saved, "jn1", [("ge-0/0/1", 511, "jn1.example.net", 512, "2001:db8::1"), ("ge-0/0/2", 512, "jn1.example.net", 511, "2001:db8::1")])
    t = junos_topology({"jn1": "2001:db8::1"})
    assert (t.nodes, t.links) == (["jn1"], L("jn1 ge-0/0/1 - jn1 ge-0/0/2")) and capfd.readouterr().err == ""


def test_TNX73_the_port_numbers_of_two_sites(saved: Path) -> None:
    ja, jb = "jn1.site-a.example.com", "jn1.site-b.example.com"
    junos(saved, "core", [("ge-0/0/1", 511, ja, 531, "2001:db8::a"), ("ge-0/0/2", 512, jb, 531, "2001:db8::b")])
    junos(saved, ja, [("ge-0/0/7", 531, "core", 511, "2001:db8::c")])
    junos(saved, jb, [("xe-0/1/0", 531, "core", 512, "2001:db8::c")])
    t = junos_topology({"core": "2001:db8::c", ja: "2001:db8::a", jb: "2001:db8::b"})
    assert t.links == L(f"core ge-0/0/1 - {ja} ge-0/0/7", f"core ge-0/0/2 - {jb} xe-0/1/0") and t.nodes == ["core", ja, jb]


# ================================================================ ordinary names: the results of 0.3.0


def cut_at_the_first_dot(devices: list[Device], heard: dict[str, list[Row] | None]) -> tuple[Any, ...]:
    """What topology() of 0.3.0 gives, and .addresses of 91.26 6-15, written a second time: nodes, links, failed, addresses."""
    def short(n: str) -> str:
        return n.strip().lower().partition(".")[0]

    say: dict[str, str] = {short(d.name): d.name for d in devices}
    for d in devices:
        for n in sorted(r[1] for r in heard[d.name] or []):
            say.setdefault(short(n), n)
    ends = [(d.name, r[0], say[short(r[1])], r[2]) for d in devices for r in heard[d.name] or []]
    links = {tuple(sorted(((a, p), (b, q)))) for a, p, b, q in ends}  # two ends that name each other are one pair already
    addresses: dict[str, list[str]] = {n: [] for n in sorted(say.values())}
    for d in devices:
        addresses[say[short(d.name)]].append(str(d.ip))
    for d in sorted(devices, key=lambda d: natural(d.name)):
        for r in heard[d.name] or []:
            addresses[say[short(r[1])]] += [a for a in r[3:] if a not in addresses[say[short(r[1])]]]
    return (sorted(say.values()), sorted(Link(*x, *y) for x, y in links), [d.name for d in devices if heard[d.name] is None], addresses)


@pytest.mark.parametrize("part", range(4))
def test_TNX74_ordinary_names_do_not_move(part: int, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    rng = random.Random(7 if not part else 7000 + part)
    for _ in range(1000 if not part else 200):
        names = rng.sample(["core", "sw1", "sw2", "sw10", "edge-rt1", "ap-01", "fw_1", "192", "n9k"], rng.randint(2, 7))
        full = {n: n + rng.choice([".example.net", ".site-a.example.com"]) for n in names}
        used = dict.fromkeys(names, 0)
        rows: dict[str, list[tuple[str, str, str]]] = {n: [] for n in names}
        for _ in range(rng.randint(1, 9)):
            x, y = rng.sample(names, 2)
            used[x] += 1
            used[y] += 1
            rows[x].append((G(used[x]), y, G(used[y])))
            rows[y].append((G(used[y]), x, G(used[x])))
        say = {n: rng.choice([n, full[n]]) for n in rng.sample(names, rng.randint(1, len(names)))}
        ips = {n: f"192.0.2.{i}" if i % 2 else f"2001:db8::{i}" for i, n in enumerate(names, 1)}
        heard: dict[str, list[Row] | None] = {}
        for n, name in say.items():
            forms = [(p, rng.choice([o, full[o], o.upper(), full[o].upper(), full[o] + ".", full[o] + "(FDO1)"]), q,
                      *([ips[o]] if rng.random() < .5 else [])) for p, o, q in rows[n]]
            heard[name] = None if rng.random() < .1 else forms
        ds = [Device(name=name, ip=IP(ips[n]), platform="iosxe") for n, name in say.items()]
        false_rows(monkeypatch, heard)
        t = topology(ds)
        got = (t.nodes, t.links, [n for n, _ in t.failed], {n: [str(a) for a in v] for n, v in t.addresses.items()})
        assert got == cut_at_the_first_dot(ds, heard), heard
    assert capfd.readouterr().err == ""


# ================================================================ odd names: a second writing of TN-1 to TN-7


def proves(a: IP) -> bool:
    """TN-6: whether the address can show that two names are one device."""
    return not str(a).startswith(("fe80:", "127.")) and str(a) not in ("::1", "::", "0.0.0.0")


def is_address(name: str) -> bool:
    for kind in (IP, MAC):
        try:
            kind(name)
            return True
        except ValueError:
            pass
    return False


def form(name: str) -> str:
    """TN-1."""
    text = re.sub(r"[. ]+$", "", name.strip(" ").lower())
    m = re.match(r"([^(]*\.[^(]*)((?:\([^()]*\)[. ]*)+)$", text)
    return re.sub(r"[. ]+$", "", m[1]) if m else text


def begins(short: str, long: str) -> bool:
    return long.startswith(short + ".") and not is_address(long)  # TN-2: an address has no beginning


def devices_of(ds: list[Device], heard: list[list[Row]]) -> tuple[dict[str, str], list[tuple[str, str]] | None]:
    """Per form its device, and the pairs of TNM1 as forms. None: two longest forms of one device, nothing says which orders it."""
    mine: dict[str, set[IP]] = {}
    for d in ds:
        mine.setdefault(form(d.name), set()).update(filter(proves, [d.ip]))
    told: dict[str, set[IP]] = {}
    cables: dict[tuple[str, str], list[set[tuple[str, str]]]] = {}  # per entry of the list that hears the name
    for d, rows in zip(ds, heard):
        own: dict[str, set[tuple[str, str]]] = {}
        for p, n, q, *ips in rows:
            told.setdefault(form(n), set()).update(filter(proves, map(IP, ips)))
            own.setdefault(form(n), set()).add((p, q))
        for x, c in own.items():
            if x != form(d.name):
                cables.setdefault((form(d.name), x), []).append(c)
    out: set[frozenset[str]] = set()  # TN-5
    for pair, sets in cables.items():
        if not all(p != q and (q, p) in c for c in sets for p, q in c):  # each entry alone
            out.add(frozenset(pair))
    has = {f: mine[f] | told.get(f, set()) for f in mine}
    apart = {frozenset((x, y)) for x in mine for y in mine if x != y and not has[x] & has[y]}  # TN-4
    of: dict[str, str] = {}
    doubt = set()
    for f in sorted({*mine, *told}, key=len, reverse=True):
        may = {of[y] for y in of if begins(f, y)} - {of[y] for y in of if frozenset((f, y)) in out | apart}
        of[f] = min(may) if len(may) == 1 else f
        if len(may) > 1:
            doubt.add(f)
    group: dict[str, set[str]] = {}
    for f, g in of.items():
        group.setdefault(g, set()).add(f)

    def hears(g: str, h: str) -> bool:
        return any(frozenset((x, y)) in out for x in group[g] for y in group[h])

    def domain(f: str) -> str:
        return f.partition(".")[2]

    ours = {g for g in group if group[g] & mine.keys()}
    wish: dict[str, str] = {}
    asked: list[tuple[str, str]] = []
    for g in ours:
        in_list = [f for f in group[g] if f in mine]
        if is_address(max(group[g], key=len)) or group[g] & told.keys() and g not in doubt:
            continue
        near = [h for h in group if h not in ours and not is_address(h) and h.split(".")[0] == g.split(".")[0] and not hears(g, h)]
        wanted = {a for f in in_list for a in mine[f]}
        hit = [h for h in near if any(wanted & told[f] for f in group[h])]
        wish[g] = hit[0] if len(hit) == 1 else ""
        asked += [(g, h) for h in near]
    # two that hear each other never take one name: neither gets it
    moves = {g: h for g, h in wish.items() if h and not any(k != g and wish[k] == h and hears(g, k) for k in wish)}
    asked = [(g, h) for g, h in asked if g not in moves]
    last = {f: moves.get(g, g) for f, g in of.items()}
    pairs = [(g, h) for g, h in asked if h not in moves.values() and (
        g in doubt or not (domain(g) in {domain(f) for f in told} - {""} and domain(h) in {domain(f) for f in mine} - {""}))]
    whole: dict[str, list[str]] = {}  # device: its forms, the longest first
    for f in sorted(last, key=len, reverse=True):
        whole.setdefault(last[f], []).append(f)
    said = {(last[g], last[h]) for g, h in pairs}
    for d_, n in (p for o in out for p in permutations(o)):  # TN-7 (b)
        if d_ in mine and d_.split(".")[0] == n.split(".")[0] and mine[d_] & told.get(n, set()) and not is_address(d_) and not is_address(n):
            said.add((last[d_], last[n]))
    if any(len(w) > 1 and len(w[0]) == len(w[1]) for g in {x for p in said for x in p} for w in [whole[g]]):
        return last, None
    both = {last[f] for f in mine}
    ends = {(whole[g][0], whole[h][0]) for g, h in said}
    ends = {tuple(sorted(p, key=natural)) if {last[f] for f in p} <= both else p for p in ends}  # type: ignore[misc]
    return last, sorted(ends, key=lambda p: (natural(p[0]), natural(p[1])))


def natural(text: str) -> list[Any]:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", text)]


ODD = ["sw1", "SW1", "sw1.", A, B, "sw1.site-a", M, "192", "192.0.2.5", "192.0.2.5.example.net", "core", "core.1", "core.1.2", "n9k",
       "n9k.example.net", "n9k.example.net(FDO1)", "0011.2233.4455", "2001:db8::5"]
SOME = ["192.0.2.1", "192.0.2.2", "2001:db8::1", "2001:db8::2", "fe80::1", "127.0.0.1"]


@pytest.mark.parametrize("part", range(4))
def test_TNX75_the_order_changes_no_device(part: int, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """Every row announces a mark, an address that nothing else has, and every device stands in the list a second time,
    with a mark for its ip and no neighbours. So `.addresses` says on which node each name is."""
    rng = random.Random(9 + 100 * part)
    settled = lines = 0
    for _ in range(500):
        entries: list[Device] = []
        heard: list[list[Row]] = []
        marks: dict[IP, str] = {}
        for i, name in enumerate(rng.sample(ODD, rng.randint(1, 5)), 1):
            rows = [(G(rng.randint(0, 4)), rng.choice(ODD), G(rng.randint(0, 4)), f"2001:db8:f::{i}:{k}",
                     *([rng.choice(SOME)] if rng.random() < .6 else [])) for k in range(1, rng.randint(1, 5))]
            twin = IP(f"198.51.100.{i}")
            entries += [Device(name=name, ip=IP(rng.choice(SOME)), platform="iosxe"), Device(name=name, ip=twin, platform="iosxe")]
            heard += [rows, []]
            marks |= {twin: name, **{IP(r[3]): r[1] for r in rows}}
        rows_of = {id(d): rows for d, rows in zip(entries, heard)}
        monkeypatch.setattr(T, "_neighbors", lambda d: ([neighbour(d.name, r) for r in rng.sample(rows_of[id(d)], len(rows_of[id(d)]))], False))
        want, pairs = devices_of(entries, heard)
        seen = set()
        for turn in range(3):
            t = topology(entries if not turn else rng.sample(entries, len(entries)), parallel=10 if turn == 1 else 1)
            err = capfd.readouterr().err
            on = {a: n for n, v in t.addresses.items() for a in v if a in marks}
            assert sum(a in marks for v in t.addresses.values() for a in v) == len(marks)
            node: dict[str, str] = {}
            for a, name in marks.items():
                assert node.setdefault(form(name), on[a]) == on[a], (entries, heard)
            groups: dict[str, set[str]] = {}
            for f, n in node.items():
                groups.setdefault(n, set()).add(f)
            seen.add(frozenset(map(frozenset, groups.values())))
            assert all((node[x] == node[y]) is (want[x] == want[y]) for x in want for y in want), (entries, heard)
            if pairs is not None:
                line = tnm1(node[pairs[0][0]], node[pairs[0][1]], len(pairs) - 1) if pairs else ""
                assert err == line, (entries, heard)
        assert len(seen) == 1, (entries, heard)
        settled += pairs is not None
        lines += bool(pairs)
        for d, rows in zip(entries, heard):  # TN-5, without the second writing
            for x in {form(r[1]) for r in rows} - {form(d.name)}:
                c = {(r[0], r[2]) for r in rows if form(r[1]) == x}
                assert node[x] != node[form(d.name)] or all(p != q and (q, p) in c for p, q in c), (entries, heard)
    assert settled > 450 and lines > 20, (settled, lines)  # the trial meets what it is for


@pytest.mark.parametrize("no", ["TNX45", "TNX58", "TNX62"])
def test_TNX76_the_list_turned_round_and_parallel(no: str, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    (case,) = [c for c in CASES if c.no == no]
    false_rows(monkeypatch, case.net)
    ds = listed(case.net, case.ips)
    got = []
    for use in (ds, ds[::-1]):
        for parallel in (1, 10):
            t = topology(use, parallel=parallel)
            got.append((t.nodes, t.links, t.addresses, list(t.addresses), capfd.readouterr().err))
    assert got == [got[0]] * 4 and got[0][0] == sorted(case.nodes) and got[0][4] == case.line


LAST = {"TNX42", "TNX53", "TNX55", "TNX67 1", "TNX67 2", "TNX92", "TNX93", "an address and a name", "two forms, one pair",
        "two forms, the domain of the longest", "two forms, the domain of the short one", "two forms, the order of the longest",
        "two forms, one echo",
        *(f"a listed pair, {ip}{more}" for ip in REAL for more in ("", " announced"))}  # the last spelling, or the first that hears it


@pytest.mark.parametrize("case", [pytest.param(c, id=c.no) for c in CASES if c.no not in LAST])
def test_a_case_with_the_list_and_the_rows_turned(case: Case, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    false_rows(monkeypatch, {n: rows and rows[::-1] for n, rows in case.net.items()})
    t = topology(listed(case.net, case.ips)[::-1])
    assert (t.nodes, capfd.readouterr().err) == (sorted(case.nodes), case.line)
    assert case.links is None or t.links == case.links


# ================================================================ nothing else moves


def test_TNX77_the_same_commands(saved: Path) -> None:
    put(saved, "dist", [(G(1), "192.0.2.5", G(24), "192.0.2.5"), (G(2), "192.0.2.6", G(24), "192.0.2.6")])
    before = sorted(p.name for p in saved.rglob("*"))
    topology(listed(["dist"], {}))
    assert sorted((e.device, e.command) for e in device.record()) == [("dist", "show cdp neighbors detail"),
                                                                     ("dist", "show lldp neighbors detail")]
    assert sorted(p.name for p in saved.rglob("*")) == before


def test_TNX77_a_neighbor_of_0_3_0(monkeypatch: pytest.MonkeyPatch) -> None:
    old = object.__new__(Neighbor)
    old.__dict__.update(device="dist", local_port=Intf(G(1)), name=FULL, port=G(24), platform="", ip=IP("192.0.2.1"), source="cdp")
    back = pickle.loads(pickle.dumps(old))
    assert "addresses" not in vars(back)
    monkeypatch.setattr(T, "_neighbors", lambda d: ([back] if d.name == "dist" else [], False))
    t = topology(listed(["dist", "sw1"], {}))
    assert t.nodes == ["dist", "sw1"] and t.links == L("dist Gi1/0/1 - sw1 Gi1/0/24")
    assert [str(a) for a in t.addresses["sw1"]] == ["203.0.113.2", "192.0.2.1"]
    monkeypatch.setattr(T, "_neighbors", lambda d: ([back] if d.name == "dist" else [], False))
    assert topology(listed(["dist", M], {M: "192.0.2.1"})).nodes == ["dist", M]  # TN-6: its `ip` alone is announced


# ================================================================ compare of two topologies


@pytest.mark.parametrize("x,y", [
    ("2001:db8::1", "2001:DB8::1"), ("aabb.cc00.0100", "AABB.CC00.0100"), ("fe80::1%12", "FE80::1%12"),  # TNX78
    ("n9k.example.net(FDO1)", "n9k.example.net"),  # TNX80
    ("bldg1.sw1", "bldg1.sw1.example.net"),  # TNX81
    ("core.1", "core.1.2"),  # TNX84, a stated limit
    ("192.0.2.5", "192.0.2.5.example.net"), ("192.0.2.5(FDO1)", "192.0.2.5"), ("sw1.example.net.", "SW1.example.net"),  # TN-1, TN-2
    ("n9k.example.net(FDO1).", "N9K.example.net(FDO2) (x)"),
])
def test_compare_equal(x: str, y: str) -> None:
    same(net_of("", x), net_of("", y))
    links = [Topology(["r", n], [Link("r", "1", n, "1")], []) for n in (x, y)]
    same(*links)


def test_TNX85_a_space_at_the_end() -> None:
    same(net_of("", "SW1.a.example "), net_of("", "sw1.a.example"))


@pytest.mark.parametrize("x,y", [("2001:db8::5", "2001:db8:0::5"), ("192", "192.0.2.5"), ("0011", "0011.2233.4455"),  # TNX79
                                 (A, B), ("n9k(FDO1)", "n9k"), ("sw1", "sw10.example.net"), ("192.0.2.5", "192.0.2.6"),  # TNX83
                                 (V6, V6 + ".0.2.5"),
                                 ("001a.2b3c.4d5e", "00:1a:2b:3c:4d:5e"), ("00-1a-2b-3c-4d-5e", "00:1a:2b:3c:4d:5e")])
def test_compare_two_devices(x: str, y: str) -> None:
    for a, b in ((x, y), (y, x)):
        gives(net_of("", a), net_of("", b), nodes_removed=[a], nodes_added=[b])


def test_TNX82_a_short_name_that_fits_two() -> None:
    d = gives(net_of("", "sw1"), net_of("", A, B), nodes_removed=["sw1"], nodes_added=[A, B])
    assert str(d) == f"Devices\n  + {A}\n  + {B}\n  - sw1"


def test_TNX86_a_failed_name_by_the_same_rule() -> None:
    d = gives(net_of("a1 1 - n9k.example.net 1"), net_of("", "a1", failed=("n9k.example.net(FDO1)",)),
              links_not_read=["a1 1 - n9k.example.net 1"], failed_after=[("n9k.example.net(FDO1)", "t")])
    assert "? a1 1 -- n9k.example.net 1: seen before only. Not read after: n9k.example.net.\n" in str(d)


def test_TN11_a_failed_name_that_fits_two_devices() -> None:
    """Y-35 with the rule of TN-3: a beginning that holds a dot stands for both."""
    gives(net_of("a1 1 - bldg1.sw1.a.example 1; a1 2 - bldg1.sw1.b.example 1"), net_of("", "a1", failed=("BLDG1.sw1",)),
          links_not_read=["a1 1 - bldg1.sw1.a.example 1", "a1 2 - bldg1.sw1.b.example 1"], nodes_added=["BLDG1.sw1"],
          failed_after=[("BLDG1.sw1", "t")])


def test_TNX87_two_domains_when_one_reader_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    net: dict[str, list[Row] | None] = {"a1": [("Gi0/1", "sw9.site-a.example", "Gi0/1")], "b1": [("Gi0/1", "sw9.site-b.example", "Gi0/2")]}
    false_rows(monkeypatch, net)
    before = topology(listed(net, {}))
    false_rows(monkeypatch, {**net, "a1": None})
    after = topology(listed(net, {}))
    d = compare(before, after)
    assert fields(d) == {"links_not_read": L("a1 Gi0/1 - sw9.site-a.example Gi0/1"), "failed_after": after.failed}
    assert str(d).split("\n")[:3] == ["Links", "  ? a1 Gi0/1 -- sw9.site-a.example Gi0/1: seen before only. Not read after: a1.", "Not read"]


def test_TNX88_a_stated_limit_who_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    net: dict[str, list[Row] | None] = {"dist": [(G(1), A, G(24))], "dist2": [(G(1), B, G(24))], "sw1": [(G(24), "dist", G(1))]}
    false_rows(monkeypatch, net)
    before = topology(listed(net, {}))
    false_rows(monkeypatch, {**net, "dist2": None})
    after = topology(listed(net, {}))
    d = compare(before, after)
    assert fields(d) == {"links_removed": L(f"dist Gi1/0/1 - {A} Gi1/0/24"), "links_not_read": L(f"dist2 Gi1/0/1 - {B} Gi1/0/24"),
                         "nodes_removed": [A], "failed_after": after.failed}
    lines = str(d).split("\n")
    assert f"  - dist Gi1/0/1 -- {A} Gi1/0/24" in lines and f"  - {A}" in lines[lines.index("Devices"):]


def test_compare_writes_no_line(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    compare(net_of("", "sw1", M), net_of("", A, B))
    assert capfd.readouterr() == ("", "")
