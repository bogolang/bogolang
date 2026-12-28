"""Tests added by the code review of the names of devices (DESIGN.md 91.28): the faults it found, and the planted faults
that no other file caught. False rows or saved answers, no socket, nothing contacted.
"""
from __future__ import annotations

from itertools import permutations
from pathlib import Path

import pytest

from bogolang.device import Device
from bogolang.net import IP
from bogolang.snapshot import compare
from bogolang.topology import Link, Topology, neighbors, topology
from test_topology_names_independent import CB, FULL, M, A, B, G, Row, junos, false_rows, listed, put, saved, tnm1  # noqa: F401

OUT = "203.0.113.250"


def told(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], net: dict[str, list[Row] | None],
         ips: dict[str, str] | None = None) -> tuple[Topology, str]:
    false_rows(monkeypatch, net)
    t = topology(listed(net, ips or {}))
    return t, capfd.readouterr().err


# ---------------------------------------------------------------- the faults of the review


ONE_PORT: list[Row] = [(G(1), "sw1", G(5)), (G(1), "sw1.site-a", G(5)), (G(1), A, G(6))]


@pytest.mark.parametrize("by_cdp,by_lldp", [((), (0, 2)), ((0, 2), ()), ((0,), (0, 2)), ((0,), (1, 2)), ((), (0, 1, 2)), ((0, 1), (0, 2)), ((2,), (0,)),
                                            ((2,), (1,)), ((2, 0), (1,))])
@pytest.mark.parametrize("other", [B, "sw1.site-a.example.net"])
def test_the_order_of_the_rows_of_one_port(other: str, by_cdp: tuple[int, ...], by_lldp: tuple[int, ...],
                                           saved: Path) -> None:  # noqa: F811
    """TN-8, TN-10: one entry stands for the names of one device on a port. The longest is kept, in whatever order they come,
    so `sw1` on Gi1/0/1 is never the device of Gi1/0/2."""
    if other != B and 2 not in by_cdp + by_lldp:
        return  # `sw1.site-a` alone fits it: one device
    d = Device(name="dist", ip=IP(OUT), platform="iosxe")
    for c in permutations(by_cdp):
        for l in permutations(by_lldp):
            put(saved, "dist", [ONE_PORT[i] for i in c], [*(ONE_PORT[i] for i in l), (G(2), other, G(7))])
            t = topology([d])
            assert len(t.nodes) == 3 and "dist" in t.nodes and other in t.nodes, (c, l)
            assert [k for k in t.links if other in k] == [Link("dist", G(2), other, G(7))]
            first = ONE_PORT[(c or l)[0]][1]  # what neighbors() shows stays: the first entry, CDP before LLDP
            assert [n.name for n in neighbors(d)] == [first, other]


def test_a_candidate_with_no_domain_keeps_its_line(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """TN-7 (a): `sw1` is in no domain, so another short name in the list does not say that the list uses its domain."""
    net: dict[str, list[Row] | None] = {A: [], "sw9.site-b.example.com": [],
                                        "dist": [(G(1), "sw1", G(24)), (G(2), B, G(24)), (G(3), "sw8.site-a.example.com", G(24))]}
    t, err = told(monkeypatch, capfd, net)
    assert t.nodes == sorted([*net, "sw1", B, "sw8.site-a.example.com"]) and err == tnm1(A, "sw1")
    more = {**net, "dist": [*(net["dist"] or []), (G(4), "sw7", G(24))]}  # and a short name heard changes nothing
    assert told(monkeypatch, capfd, more)[1] == tnm1(A, "sw1")


# ---------------------------------------------------------------- the planted faults that nothing caught


@pytest.mark.parametrize("x,y", [("sw1.example.net . ", "SW1.example.net"), ("sw1.example.net..", "sw1.example.net"),
                                 ("n9k.example.net (FDO1)", "n9k.example.net"), ("n9k.example.net. (FDO1) . (x) .", "n9k.example.net")])
def test_one_form(x: str, y: str) -> None:
    """TN-1: dots and spaces at the end off, in any mixture, also before the bracket."""
    assert not compare(Topology([x], [], []), Topology([y], [], [])) and not compare(Topology([y], [], []), Topology([x], [], []))


@pytest.mark.parametrize("x,y", [("n9k.example.net(FDO1)x", "n9k.example.net"), ("n9k.example.net(FDO1", "n9k.example.net"),
                                 ("n9k(FDO1.x)", "n9k"), (".x", "x"), ("stra\u00dfe", "strasse"), ("192.0.2.5.", "192"), ("2001:db8::192.0.2.5", "2001:db8::192"),
                                 ("0011.2233.4455(FDO1)", "0011")])
def test_two_forms(x: str, y: str) -> None:
    """TN-1: only a tail of brackets after a domain is off, small letters are not more than that. TN-2: an address is known by
    its form, not by the text around it."""
    assert compare(Topology([x], [], []), Topology([y], [], [])).nodes_removed == [x]


@pytest.mark.parametrize("cdp_name,lldp_name,other,nodes", [
    ("sw1", "SW1.Site-A.example.com", B, ["SW1.Site-A.example.com", B]),  # shown as it was announced
    ("n9k.a(FDO123456789012345)", "n9k.a.example.net", "n9k.a.example.com", ["n9k.a.example.net", "n9k.a.example.com"]),  # by the form
])
def test_TN10_the_longer_name(cdp_name: str, lldp_name: str, other: str, nodes: list[str], saved: Path) -> None:  # noqa: F811
    put(saved, "dist", [(G(1), cdp_name, G(24)), (G(2), other, G(24))], [(G(1), lldp_name, G(24))])
    assert topology([Device(name="dist", ip=IP(OUT), platform="iosxe")]).nodes == sorted(["dist", *nodes])


def test_TN2_an_ipv6_address_with_an_ipv4_tail_is_whole(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """2001:db8::192 is an address too, and no beginning of 2001:db8::192.0.2.5."""
    x, y = "2001:db8::192", "2001:DB8::192.0.2.5"
    net: dict[str, list[Row] | None] = {"dist": [(G(1), x, G(24)), (G(2), y, G(24))]}
    assert told(monkeypatch, capfd, net)[0].nodes == sorted(["dist", x, y])


def test_TN10_the_link_and_the_address_go_to_the_longer_name(saved: Path, capfd: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    """`sw1` is a device of its own, in doubt. CDP says `sw1` on Gi1/0/1 too, and LLDP says there that it is A."""
    put(saved, "dist", [(G(1), "sw1", G(24), "192.0.2.7"), (G(2), B, G(24)), (G(3), "sw1", G(24), "2001:db8::7")], [(G(1), A, G(24))])
    t = topology([Device(name="dist", ip=IP(OUT), platform="iosxe")])
    assert t.links == [Link("dist", G(1), A, G(24)), Link("dist", G(2), B, G(24)), Link("dist", G(3), "sw1", G(24))]
    assert (list(map(str, t.addresses[A])), list(map(str, t.addresses["sw1"]))) == (["192.0.2.7"], ["2001:db8::7"])
    assert t.nodes == ["dist", "sw1", A, B] and capfd.readouterr().err == ""


def test_TN10_topology_goes_by_the_longer_name(saved: Path, capfd: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    """What an entry announces, what a device hears itself and the domains of the network: all by the longer name."""
    put(saved, "dist", [(G(1), "sw1", G(24), "192.0.2.1"), (G(2), B, G(24))], [(G(1), A, G(24))])  # the address is announced for A
    put(saved, M)
    assert topology(listed(["dist", M], {M: "192.0.2.1"})).nodes == sorted(["dist", M, B])
    put(saved, "core", [(G(1), "core", G(1))], [(G(1), CB, G(1))])  # `core` hears B's core, though CDP says `core`
    assert topology(listed(["core"], {})).nodes == ["core", CB]
    put(saved, A)
    put(saved, "sw2.site-b.example.com")
    put(saved, "dist", [(G(1), B, G(24)), (G(2), "sw3", G(24))], [(G(2), "sw3.site-a.example.com", G(24))])  # site-a is heard by LLDP only
    assert len(topology(listed(["dist", A, "sw2.site-b.example.com"], {})).nodes) == 5
    assert capfd.readouterr().err == ""


def test_TN5_the_ports_in_their_short_form(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    net: dict[str, list[Row] | None] = {"sw1": [(G(1), FULL, "GigabitEthernet1/0/2"), (G(2), FULL, "GigabitEthernet1/0/1")]}
    assert told(monkeypatch, capfd, net)[0].nodes == ["sw1"]
    same: dict[str, list[Row] | None] = {"sw1": [(G(1), FULL, "GigabitEthernet1/0/1")]}
    assert told(monkeypatch, capfd, same)[0].nodes == ["sw1", FULL]


def test_the_port_numbers_of_a_device_that_the_list_holds_twice(saved: Path) -> None:  # noqa: F811
    """The number is looked for under the device, not under one of its two names. `jn1` answers, `JN1.example.net` is shown."""
    junos(saved, "core", [("ge-0/0/1", 511, "jn1", 531, "2001:db8::1")])
    junos(saved, "jn1", [("ge-0/0/7", 531, "core", 511, "2001:db8::c")])
    junos(saved, "JN1.example.net", [])
    t = topology([Device(name=n, ip=IP(a), platform="junos") for n, a in
                  (("core", "2001:db8::c"), ("jn1", "2001:db8::1"), ("JN1.example.net", "2001:db8::1"))])
    assert t.nodes == ["JN1.example.net", "core"] and Link("JN1.example.net", "ge-0/0/7", "core", "ge-0/0/1") in t.links


def test_TN4_what_is_taken_out_makes_no_doubt(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """`sw1.lab` hears two longer names itself. Nothing is left that it fits, so it is not in doubt; it is announced, so no
    address is asked."""
    n, c = "sw1.lab.example.net", "sw1.lab.example.com"
    net: dict[str, list[Row] | None] = {"sw1.lab": [(G(1), n, G(2)), (G(2), c, G(2))],
                                        "dist": [(G(1), "sw1.lab", G(3)), (G(2), M, G(3), "192.0.2.1")]}
    t, err = told(monkeypatch, capfd, net, {"sw1.lab": "192.0.2.1"})
    assert (t.nodes, err) == (sorted([*net, n, c, M]), "")


def test_TN4_a_link_local_address_joins_no_two_names_of_the_list(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    for a in ("fe80::1", "127.0.0.1", "ff02::1", "0.0.0.0"):
        net: dict[str, list[Row] | None] = {"sw1": [], FULL: [], "dist": [(G(1), "sw1", G(24), a), (G(2), FULL, G(24), a)]}
        t, err = told(monkeypatch, capfd, net)
        assert (t.nodes, err) == (sorted(net), ""), a


def test_TN6_joins_two_names_of_the_list_with_two_addresses(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """TN-4 keeps `sw1.lab` and `sw1.lab.rack` apart, and that does not bind TN-6: one device announces both addresses."""
    for one, two in (("192.0.2.1", "192.0.2.9"), ("2001:db8::1", "2001:db8::9")):
        net: dict[str, list[Row] | None] = {"sw1.lab": [], "sw1.lab.rack": [], "dist": [(G(1), FULL, G(24), one, two)]}
        t, err = told(monkeypatch, capfd, net, {"sw1.lab": one, "sw1.lab.rack": two})
        assert (t.nodes, err) == (["dist", "sw1.lab.rack"], "")


def test_TN15_two_devices_that_hear_each_other_with_two_candidates(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """They claim nothing in common: each takes its own."""
    net: dict[str, list[Row] | None] = {M: [(G(1), "sw1", G(1))], "sw1": [], "dist": [(G(1), A, G(24), "192.0.2.1"), (G(2), B, G(24), "192.0.2.2")]}
    t, err = told(monkeypatch, capfd, net, {"sw1": "192.0.2.1", M: "192.0.2.2"})
    assert (t.nodes, err) == (["dist", "sw1", M], "")
    assert t.links == [Link("dist", G(1), "sw1", G(24)), Link("dist", G(2), M, G(24)), Link("sw1", G(1), M, G(1))]


def test_TN15_who_loses_its_candidate_stays_alone(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """Both are announced and in doubt, and both claim the one that announces their address. The only other name that is left,
    with another domain, is taken by none of them."""
    n, c, o = "sw1.lab.example.net", "sw1.lab.example.com", "sw1.other.example.org"
    net: dict[str, list[Row] | None] = {"sw1": [(G(1), "sw1.lab", G(1))], "sw1.lab": [(G(1), "sw1", G(1))],
                                        "dist": [(G(1), n, G(24), "192.0.2.1"), (G(2), c, G(24)), (G(3), o, G(24))]}
    t, err = told(monkeypatch, capfd, net, dict.fromkeys(("sw1", "sw1.lab"), "192.0.2.1"))
    assert (t.nodes, err) == (sorted([*net, n, c, o]), tnm1("sw1", c, 5))


def test_TN16_the_longest_of_three_forms_orders_the_pair(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """`sw1.c` announces the addresses of `sw1.aaaa` and `sw1.bb`: one device, `sw1.aaaa` for the order, which is before `sw1.b`."""
    net: dict[str, list[Row] | None] = {"sw1.aaaa": [], "sw1.bb": [], "sw1.b": [(G(1), "sw1.c", G(1), "192.0.2.1", "192.0.2.2", "192.0.2.3")]}
    ips = {"sw1.aaaa": "192.0.2.1", "sw1.bb": "192.0.2.2", "sw1.b": "192.0.2.3"}
    t, err = told(monkeypatch, capfd, net, ips)
    assert (t.nodes, err) == (["sw1.b", "sw1.bb"], tnm1("sw1.bb", "sw1.b"))


def test_TN7_b_two_of_the_list_in_the_natural_order(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    net: dict[str, list[Row] | None] = {"sw1.10": [(G(1), "sw1.2", G(1), "192.0.2.1")], "sw1.2": []}
    assert told(monkeypatch, capfd, net, {"sw1.10": "192.0.2.1"})[1] == tnm1("sw1.2", "sw1.10")


def test_TN7_a_candidate_in_doubt_goes_by_the_domains(monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """Only a name of the list that is in doubt keeps its line whatever the domains are."""
    net: dict[str, list[Row] | None] = {A: [], "sw9.lab": [], "dist": [(G(i), n, G(24)) for i, n in enumerate(
        ("sw1.lab", "sw1.lab.example.net", "sw1.lab.example.com", "sw8.site-a.example.com"), 1)]}
    assert told(monkeypatch, capfd, net)[1] == tnm1(A, "sw1.lab.example.com", 1)
