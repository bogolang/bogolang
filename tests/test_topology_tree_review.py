"""Tests added by the code review of step 6g (DESIGN.md 91.27): the fault it found, and the planted faults that no other
file caught. Each test names the ruling it holds. Nothing is contacted, no socket."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang.snapshot import compare
from bogolang.topology import Link, Topology, TopologyDiff


def net(*links: tuple[str, str, str, str], alone: tuple[str, ...] = (), failed: tuple[str, ...] = ()) -> Topology:
    return Topology([*alone], [Link(*k) for k in links], [(n, "timed out") for n in failed])


# ================================================================ the fault the review found


def test_Y39_what_is_known_stays_with_its_link_when_the_program_changes_the_list() -> None:
    """A program may leave out the links of the phones, or sort the list, before it prints the value."""
    d = compare(net(("a", "1", "b", "1"), ("a", "2", "c", "1")), net(alone=("a",), failed=("b", "c")))
    first, second = d.links_not_read
    lines = {first: "  ? a 1 -- b 1: seen before only. Not read after: b.", second: "  ? a 2 -- c 1: seen before only. Not read after: c."}
    d.links_not_read = [second]
    assert str(d).split("\n")[1] == lines[second]
    d.links_not_read = [second, first]
    assert str(d).split("\n")[1:3] == [lines[second], lines[first]]


# ================================================================ planted faults that no other file caught


@pytest.mark.parametrize("seen,failed", [("192", "192.0.2.5"), ("192.0.2.5", "192"), ("0011", "0011.2233.4455"), ("0011.2233.4455", "0011")])
def test_Y35_Y44_a_failed_address_stands_for_itself_only(seen: str, failed: str) -> None:
    d = compare(net(("r", "1", seen, "1")), net(alone=("r",), failed=(failed,)))
    assert (d.links_removed, d.links_not_read) == ([Link("r", "1", seen, "1")], [])
    d = compare(net(("r", "1", seen, "1")), net(alone=("r",), failed=(seen,)))
    assert (d.links_removed, d.links_not_read) == ([], [Link("r", "1", seen, "1")])


@pytest.mark.parametrize("seen,failed", [("2001:db8::1", "2001:DB8::1"), ("fe80::1%A", "fe80::1%a")])
def test_Y35_a_failed_address_in_other_capitals(seen: str, failed: str) -> None:  # 91.28 TN-1; before 91.28 the link was removed
    for name in (seen, failed):
        d = compare(net(("r", "1", seen, "1")), net(alone=("r",), failed=(name,)))
        assert (d.links_removed, d.links_not_read) == ([], [Link("r", "1", seen, "1")])


@pytest.mark.parametrize("x,y", [("ge-0/0/1", "ge-0/0/1.0"), ("Gi0/0/1", "Gi0/0/1.10"), ("GigabitEthernet0/0/1.10", "Gi0/0/1.20")])
def test_Y36_a_port_and_its_unit_are_two_ports(x: str, y: str) -> None:
    for a, b in ((x, y), (y, x)):
        d = compare(net(("r", a, "s", "1")), net(("r", b, "s", "1")))
        assert d.links_changed == [(Link("r", a, "s", "1"), Link("r", b, "s", "1"))]


def test_Y33_one_field_that_holds_something_is_enough() -> None:
    k = Link("a", "1", "b", "1")
    held: list[object] = [k, k, (k, k), k, "a", "a", ("a", "t"), ("a", "t")]
    for i, one in enumerate(held):
        d = TopologyDiff(*[[one] if j == i else [] for j in range(8)])  # type: ignore[arg-type]
        assert bool(d) is True and str(d) != "No difference." and repr(d) == "TopologyDiff(changes)", i
    assert not TopologyDiff([], [], [], [], [], [], [], [])


def test_Y44_a_space_at_the_end_is_no_part_of_the_name() -> None:  # 91.28 TN-1; before 91.28 one removed and one added
    d = compare(net(alone=("SW1.a.example ",)), net(alone=("sw1.a.example",)))
    assert (d.nodes_removed, d.nodes_added) == ([], []) and not d


def test_Y33_the_value_does_not_move_with_the_topology() -> None:
    t = net(alone=("a",), failed=("a",))
    d = compare(t, t)
    t.failed.clear()
    assert d.failed_before == d.failed_after == [("a", "timed out")] and d


def test_Y4_a_class_of_the_program_made_from_topology() -> None:
    class Mine(Topology):
        pass

    a, b = Mine(["a", "b"], [Link("a", "1", "b", "1")], []), Mine(["a", "b"], [Link("a", "1", "b", "2")], [])
    for x, y in ((a, b), (Topology(a.nodes, a.links, []), b), (a, Topology(b.nodes, b.links, []))):
        assert compare(x, y).links_changed == [(a.links[0], b.links[0])]


@pytest.mark.parametrize("n", ["a(*)b", "a(*)", "(*)b"])
def test_Y21_the_mark_inside_a_name(n: str) -> None:
    t = net((n, n, "z", "1"))
    assert t.tree(n) == f'"{n}"\n└─ "{n}" ── 1  z'
    assert Topology.read(t.tree(n)).links == t.links
    for text in (n, f"z\n└─ {n} ── 1  a", f"z\n└─ 1 ── {n}  a", f"z\n└─ 1 ── 1  {n}"):
        with pytest.raises(ValueError, match="this line cannot be read"):
            Topology.read(text)


def test_Y31_a_mark_between_quotes_is_no_mark() -> None:
    good = "a\n├─ 1 ── 1  b\n└─ 2 ── 2  b (*)"
    assert len(Topology.read(good).links) == 2
    with pytest.raises(ValueError, match="^Topology.read, line 3: this line cannot be read"):
        Topology.read(good.replace("(*)", '"(*)"'))


@pytest.mark.parametrize("text", ["a\r\r\n└─ 1 ── 1  b", "a\n└─ 1 ── 1  b\r\r", "a \r \n"])
def test_Y45_one_cr_at_the_end_of_a_line_only(text: str) -> None:
    with pytest.raises(ValueError, match="this line cannot be read"):
        Topology.read(text)
