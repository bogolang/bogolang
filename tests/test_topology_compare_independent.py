"""Independent tests of `compare` on two topologies and of `TopologyDiff` (DESIGN.md 91.27, step 6g).

Written from the words of the contract, before the code existed. Each test names its case (YX...). The random trials
compare with `second()`, a comparison written here from the rulings Y-33 to Y-46 alone. What `compare` gives for two
snapshots is held against tests/compare_golden, captured before the step. Nothing is contacted, no socket. The
programs that `bogo check` reads are in test_topology_text_programs_independent.py.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import random
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP, MAC, Intf
from bogolang.snapshot import SnapshotDiff, compare
from bogolang.topology import Link, Topology, topology

GOLDEN = Path(__file__).resolve().parent / "compare_golden"
FIELDS = ["links_added", "links_removed", "links_changed", "links_not_read", "nodes_added", "nodes_removed", "failed_before",
          "failed_after"]


def L(text: str) -> Link:
    """`a1 Gi0/1 - b1 Gi0/2`; a port `?` is a port not known."""
    (a, x), (b, y) = (end.split() for end in text.strip().split(" - "))
    return Link(a, x.replace("?", ""), b, y.replace("?", ""))


def T(links: str = "", *alone: str, failed: tuple[str, ...] = ()) -> Topology:
    """The network of these links, in the order given. The names in `failed` failed with the reason `t`."""
    ks = [L(x) for x in links.split(";") if x.strip()]
    return Topology(sorted({n for k in ks for n in (k.a, k.b)} | set(alone)), ks, [(n, "t") for n in failed])


def cmp(a: Topology, b: Topology) -> Any:
    return compare(a, b)  # type: ignore[call-overload,arg-type,unused-ignore]


def fields(d: Any) -> dict[str, Any]:
    """The fields that hold something; every field must be there, and a list."""
    assert all(isinstance(getattr(d, f), list) for f in FIELDS)
    return {f: getattr(d, f) for f in FIELDS if getattr(d, f)}


def same(a: Topology, b: Topology) -> None:
    for x, y in ((a, b), (b, a)):
        d = cmp(x, y)
        assert fields(d) == {} and not d
        assert (str(d), repr(d)) == ("No difference.", "TopologyDiff(no difference)")


def gives(a: Topology, b: Topology, **want: Any) -> Any:
    """The fields of compare(a, b): links written as `a1 1 - b1 1`, pairs as `... > ...`."""
    def put(f: str, v: Any) -> Any:
        if f == "links_changed":
            return [(L(p.split(" > ")[0]), L(p.split(" > ")[1])) for p in v]
        return [L(x) for x in v] if f.startswith("links") else v

    d = cmp(a, b)
    assert fields(d) == {f: put(f, v) for f, v in want.items()}
    assert bool(d) is bool(want)
    assert repr(d) == ("TopologyDiff(changes)" if want else "TopologyDiff(no difference)")
    return d


# ================================================================ two snapshots: as before


def capture() -> Any:
    spec = importlib.util.spec_from_file_location("compare_golden_capture", GOLDEN / "capture.py")
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_YX91_two_snapshots_give_what_they_gave() -> None:
    want = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))
    got = json.loads(json.dumps(capture().look()))
    assert len(want) == 81
    for pair in want:
        assert got[pair] == want[pair], pair
    assert got.keys() == want.keys()


def test_YX91_YX135_the_parameters_and_the_ways_to_call() -> None:
    make = capture().side
    assert list(inspect.signature(compare).parameters) == ["a", "b"]
    assert str(compare(b=make("moved"), a=make("base"))) == str(compare(make("base"), make("moved")))
    both: Callable[..., SnapshotDiff] = compare
    got = list(map(both, [make("base"), make("base")], [make("again"), make("moved")]))
    assert [type(d) for d in got] == [SnapshotDiff, SnapshotDiff] and [bool(d) for d in got] == [False, True]


def test_YX135_two_topologies_by_name() -> None:
    d = compare(b=T("a 1 - b 1"), a=T("a 1 - b 1", "c"))  # type: ignore[call-overload,arg-type,unused-ignore]
    assert d.nodes_removed == ["c"]


# ================================================================ the texts of section 6

BEFORE = T("core-sw1 Gi1/0/1 - access-sw2 Gi1/0/49; core-sw1 Gi1/0/2 - access-sw3 Gi1/0/49; core-sw1 Gi1/0/4 - access-sw4 Gi1/0/49")
AFTER = Topology(["access-sw3", "access-sw4", "access-sw9", "core-sw1"],
                 [L("core-sw1 Gi1/0/3 - access-sw3 Gi1/0/49"), L("core-sw1 Gi1/0/5 - access-sw9 Gi0/1")], [("access-sw4", "timed out")])
E10 = """\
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


def test_YX74_the_comparison_of_the_contract() -> None:
    for after in (AFTER, Topology([], AFTER.links, AFTER.failed)):
        d = cmp(BEFORE, after)
        assert type(d).__name__ == "TopologyDiff"
        assert fields(d) == {
            "links_added": [L("core-sw1 Gi1/0/5 - access-sw9 Gi0/1")], "links_removed": [L("core-sw1 Gi1/0/1 - access-sw2 Gi1/0/49")],
            "links_changed": [(L("core-sw1 Gi1/0/2 - access-sw3 Gi1/0/49"), L("core-sw1 Gi1/0/3 - access-sw3 Gi1/0/49"))],
            "links_not_read": [L("core-sw1 Gi1/0/4 - access-sw4 Gi1/0/49")], "nodes_added": ["access-sw9"],
            "nodes_removed": ["access-sw2"], "failed_after": [("access-sw4", "timed out")]}
        assert d.failed_before == []
        assert str(d) == E10
        assert repr(d) == "TopologyDiff(changes)" and bool(d) is True


def test_YX112_the_failed_device_seen_on_another_port() -> None:
    before = T("core-sw1 Gi1/0/4 - access-sw4 Gi1/0/49")
    after = Topology(before.nodes, [L("core-sw1 Gi1/0/5 - access-sw4 Gi1/0/49")], [("access-sw4", "timed out")])
    d = cmp(before, after)
    assert fields(d) == {"links_not_read": [*before.links, *after.links], "failed_after": [("access-sw4", "timed out")]}
    assert str(d) == """\
Links
  ? access-sw4 Gi1/0/49 -- core-sw1 Gi1/0/4: seen before only. Not read after: access-sw4.
  ? access-sw4 Gi1/0/49 -- core-sw1 Gi1/0/5: seen after only. Not read after: access-sw4.
Not read
  after: access-sw4: timed out"""


# ================================================================ links


def test_YX75_other_order_and_links_turned() -> None:
    a = T("a 1 - b 1; b 2 - c 1; a 3 - a 4", "z")
    b = Topology(["z", "c", "b", "a"], [L("a 4 - a 3"), L("c 1 - b 2"), L("b 1 - a 1")], [])
    same(a, b)
    same(a, a)


def test_YX76_long_and_short_port_names() -> None:
    same(T("a GigabitEthernet1/0/1 - b TenGigabitEthernet1/1/1"), T("a Gi1/0/1 - b Te1/1/1"))
    same(T("a ge-0/0/1 - b xe-0/1/0"), T("b xe-0/1/0 - a ge-0/0/1"))
    port = [Topology([], [Link("a", x, "b", "Port 1")], []) for x in ("Gi1/0/1", "GigabitEthernet1/0/1")]
    same(*port)


def test_YX77_a_channel_and_a_unit_are_two_ports() -> None:
    gives(T("a et-0/0/48:1 - b 1"), T("a et-0/0/48.1 - b 1"), links_changed=["a et-0/0/48:1 - b 1 > a et-0/0/48.1 - b 1"])


def test_YX78_a_changed_port() -> None:
    d = gives(T("a 1 - b 1"), T("a 1 - b 2"), links_changed=["a 1 - b 1 > a 1 - b 2"])
    assert str(d) == "Links\n  ~ a 1 -- b 1, now a 1 -- b 2"
    d = gives(T("a 1 - b 1"), T("a 2 - b 2"), links_added=["a 2 - b 2"], links_removed=["a 1 - b 1"])
    assert str(d) == "Links\n  + a 2 -- b 2\n  - a 1 -- b 1"


def test_YX79_two_possible_partners_after() -> None:
    gives(T("a 1 - b 1"), T("a 1 - b 2; a 1 - b 3"), links_removed=["a 1 - b 1"], links_added=["a 1 - b 2", "a 1 - b 3"])


def test_YX80_a_cable_moved_to_another_device() -> None:
    gives(T("a 1 - b 1", "c"), T("a 1 - c 1", "b"), links_removed=["a 1 - b 1"], links_added=["a 1 - c 1"])
    gives(T("a 1 - b 1"), T("a 1 - c 1", "b"), links_removed=["a 1 - b 1"], links_added=["a 1 - c 1"], nodes_added=["c"])


def test_YX81_a_port_not_known_on_one_side() -> None:
    d = gives(T("a ? - b 1"), T("a 7 - b 1"), links_changed=["a ? - b 1 > a 7 - b 1"])
    assert str(d) == "Links\n  ~ a ? -- b 1, now a 7 -- b 1"


def test_YX82_an_end_not_known_is_no_end_in_common() -> None:
    gives(T("a ? - b 1"), T("a ? - b 2"), links_removed=["a ? - b 1"], links_added=["a ? - b 2"])


def test_YX83_links_are_counted() -> None:
    gives(T("a 1 - b 1; a 1 - b 1"), T("a 1 - b 1"), links_removed=["a 1 - b 1"])
    gives(T("a 1 - b 1"), T("a 1 - b 1; b 1 - a 1; a 1 - b 1"), links_added=["a 1 - b 1", "b 1 - a 1"])


def test_YX131_a_port_not_known_on_both_sides() -> None:
    same(T("a ? - b 1"), T("b 1 - a ?"))
    same(T("a ? - b ?"), T("a ? - b ?"))


def test_YX136_two_possible_partners_before() -> None:
    gives(T("a 1 - b 1; a 2 - b 2"), T("a 1 - b 2"), links_removed=["a 1 - b 1", "a 2 - b 2"], links_added=["a 1 - b 2"])
    # a partner that itself has another partner: no pair at all, not a chain settled by a choice
    gives(T("a 1 - b 1"), T("a 1 - b 2; a 2 - b 1"), links_removed=["a 1 - b 1"], links_added=["a 1 - b 2", "a 2 - b 1"])


def test_Y37_equal_links_are_taken_away_before_the_pairs() -> None:
    gives(T("a 1 - b 1; a 1 - b 2"), T("a 1 - b 1; a 1 - b 3"), links_changed=["a 1 - b 2 > a 1 - b 3"])


def test_Y37_a_self_link_with_a_changed_port() -> None:
    gives(T("a 1 - a 2"), T("a 3 - a 1"), links_changed=["a 1 - a 2 > a 3 - a 1"])


def test_YX127_the_last_copy_is_the_one_listed() -> None:
    for links in ("a Gi1/0/1 - b 1; a GigabitEthernet1/0/1 - b 1", "a GigabitEthernet1/0/1 - b 1; a Gi1/0/1 - b 1"):
        gives(T(links), T("a Gi1/0/1 - b 1"), links_removed=["a GigabitEthernet1/0/1 - b 1"])
        gives(T(links), T("a GigabitEthernet1/0/1 - b 1"), links_removed=["a GigabitEthernet1/0/1 - b 1"])


def test_YX128_the_same_link_in_both_turns() -> None:
    for links in ("a 1 - b 1; b 1 - a 1", "b 1 - a 1; a 1 - b 1"):
        for one in ("a 1 - b 1", "b 1 - a 1"):
            gives(T(links), T(one), links_removed=["b 1 - a 1"])
            gives(T(one), T(links), links_added=["b 1 - a 1"])


def test_YX129_a_changed_pair_turned() -> None:
    d = gives(T("b 1 - a 1"), T("a 2 - b 1"), links_changed=["b 1 - a 1 > a 2 - b 1"])
    assert str(d) == "Links\n  ~ a 1 -- b 1, now a 2 -- b 1"


def shuffled(t: Topology, rng: random.Random) -> Topology:
    return Topology(rng.sample(t.nodes, len(t.nodes)), rng.sample(t.links, len(t.links)), t.failed)


def test_YX126_the_order_of_each_list() -> None:
    n = [2, 9, 10, 100]
    before = T(";".join([*(f"r Gi1/0/{i} - gone{i} 1" for i in n), *(f"r Te1/0/{i} - s Te1/0/{i}" for i in n),
                         *(f"r Hu1/0/{i} - dead 1" for i in n)]), "gone1", "s", "dead")
    after = T(";".join([*(f"r Gi2/0/{i} - new{i} 1" for i in n), *(f"s Te1/0/{i} - r Te2/0/{i}" for i in n),
                        *(f"r Hu2/0/{i} - dead 1" for i in n)]), "new1", "s", failed=("dead", "b2", "b10", "a1"))
    rng = random.Random(5)
    for _ in range(40):
        d = cmp(shuffled(before, rng), shuffled(after, rng))
        # sorted by the lower device first: gone2 before gone9, then its port, then r and its port
        assert d.links_removed == [L(f"r Gi1/0/{i} - gone{i} 1") for i in n]
        assert d.links_added == [L(f"r Gi2/0/{i} - new{i} 1") for i in n]
        assert d.links_changed == [(L(f"r Te1/0/{i} - s Te1/0/{i}"), L(f"s Te1/0/{i} - r Te2/0/{i}")) for i in n]
        assert d.links_not_read == [L(f"r Hu1/0/{i} - dead 1") for i in n] + [L(f"r Hu2/0/{i} - dead 1") for i in n]
        assert d.nodes_removed == ["gone1", "gone2", "gone9", "gone10", "gone100"]
        assert d.nodes_added == ["a1", "b2", "b10", "new1", "new2", "new9", "new10", "new100"]
        assert [x for x, _ in d.failed_after] == ["dead", "b2", "b10", "a1"]  # as in .failed, not sorted


# ================================================================ devices that failed


def test_YX84_a_missing_link_of_a_failed_device() -> None:
    before = T("a 1 - b 1")
    d = gives(before, T("", "a", failed=("b",)), links_not_read=["a 1 - b 1"], failed_after=[("b", "t")])
    assert str(d) == "Links\n  ? a 1 -- b 1: seen before only. Not read after: b.\nNot read\n  after: b: t"
    d = gives(before, T("", failed=("b", "a")), links_not_read=["a 1 - b 1"], failed_after=[("b", "t"), ("a", "t")])
    assert str(d).split("\n")[1] == "  ? a 1 -- b 1: seen before only. Not read after: a, b."  # the order of the link
    d = gives(T("a 1 - b 1", failed=("a",)), T("", "a"), links_not_read=["a 1 - b 1"], failed_before=[("a", "t")])
    assert str(d) == "Links\n  ? a 1 -- b 1: seen before only. Not read before: a.\nNot read\n  before: a: t"


def test_YX85_an_extra_link_of_a_failed_device() -> None:
    after = T("a 1 - b 1")
    d = gives(T("", "a", failed=("b",)), after, links_not_read=["a 1 - b 1"], failed_before=[("b", "t")])
    assert str(d) == "Links\n  ? a 1 -- b 1: seen after only. Not read before: b.\nNot read\n  before: b: t"
    gives(T("", "a"), T("a 1 - b 1", failed=("a",)), links_not_read=["a 1 - b 1"], failed_after=[("a", "t")])


def test_YX86_no_link_differs_and_a_device_failed() -> None:
    d = gives(T("a 1 - b 1"), T("a 1 - b 1", failed=("b",)), failed_after=[("b", "t")])
    assert str(d) == "Not read\n  after: b: t"
    d = gives(T("a 1 - b 1", failed=("b",)), T("a 1 - b 1", failed=("a",)), failed_before=[("b", "t")], failed_after=[("a", "t")])
    assert str(d) == "Not read\n  before: b: t\n  after: a: t"


def test_YX87_devices_with_no_link() -> None:
    d = gives(T("", "a", "sw10", "sw2"), T("", "a", "new 1"), nodes_removed=["sw2", "sw10"], nodes_added=["new 1"])
    assert str(d) == 'Devices\n  + "new 1"\n  - sw2\n  - sw10'


def test_YX89_a_live_network_that_failed_whole() -> None:
    gives(T("", "a"), T("", failed=("a",)), failed_after=[("a", "t")])


@pytest.mark.parametrize("args", [("", ("x",), ()), ("a 1 - b 1", (), ("c",)), ("", (), ())])
def test_Y34_true_when_a_side_failed(args: Any) -> None:
    links, alone, failed = args
    t = T(links, *alone, failed=failed)
    assert bool(cmp(t, t)) is bool(failed)


def test_Y35_a_new_link_to_a_failed_device_is_not_an_extra_link() -> None:
    """The cost that Y-35 states, with an old link of the same device that did not move."""
    gives(T("a 1 - b 1"), T("a 1 - b 1; b 2 - c 1", failed=("b",)), links_not_read=["b 2 - c 1"], failed_after=[("b", "t")])


def test_YX114_each_side_is_named() -> None:
    before = T("a1 1 - b1 1", failed=("a1",))
    after = T("a1 1 - b1 2", failed=("b1", "a1"))
    d = cmp(before, after)
    assert str(d) == """\
Links
  ? a1 1 -- b1 1: seen before only. Not read before: a1. Not read after: a1, b1.
  ? a1 1 -- b1 2: seen after only. Not read before: a1. Not read after: a1, b1.
Not read
  before: a1: t
  after: b1: t
  after: a1: t"""


def test_Y39_a_name_once_when_a_link_joins_a_device_to_itself() -> None:
    d = cmp(T("a 2 - a 1"), T("", failed=("a",)))
    assert str(d).split("\n")[1] == "  ? a 1 -- a 2: seen before only. Not read after: a."


def test_YX137_another_device_failed() -> None:
    gives(T("a 1 - b 1; c 1 - d 1"), T("a 1 - b 2; c 1 - d 1", failed=("d",)), links_changed=["a 1 - b 1 > a 1 - b 2"],
          failed_after=[("d", "t")])


def test_YX92_reasons_and_names_stay_on_one_line() -> None:
    before = Topology(["sw 1"], [Link("sw 1", "Port 1", "a\nb", "")], [("a\nb", "one\ntwo\r\nthree")])
    after = Topology(["é\u202e"], [], [("x y", "z")])
    d = cmp(before, after)
    assert str(d) == """\
Links
  ? "a\\nb" ? -- "sw 1" "Port 1": seen before only. Not read before: "a\\nb".
Devices
  + "x y"
  + "\\u00e9\\u202e"
Not read
  before: "a\\nb": one / two / three
  after: "x y": z"""
    assert d.failed_before == [("a\nb", "one\ntwo\r\nthree")]  # the value keeps the reason as it was


def test_Y39_a_name_beyond_ascii_stands_as_it_is() -> None:
    assert str(cmp(T("", "é東"), T("", "a"))) == "Devices\n  + a\n  - é東"


# ================================================================ names


def test_YX88_one_device_in_two_spellings() -> None:
    same(T("sw1.example.net 1 - a 1"), T("SW1 1 - a 1"))
    same(T("", "sw1.example.net"), T("", "SW1"))
    gives(T("", "sw1.example.net"), T("", failed=("SW1",)), failed_after=[("SW1", "t")])


@pytest.mark.parametrize("x,y", [("192.0.2.5", "192.0.2.6"), ("0011.2233.4455", "0011.2233.9999"), ("192", "192.0.2.5"),
                                 ("0011", "0011.2233.4455")])
def test_YX116_an_address_fits_nothing(x: str, y: str) -> None:
    for a, b in ((x, y), (y, x)):
        gives(T("", a), T("", b), nodes_removed=[a], nodes_added=[b])
        gives(T(f"r 1 - {a} 1"), T(f"r 1 - {b} 1"), links_removed=[f"r 1 - {a} 1"], links_added=[f"r 1 - {b} 1"], nodes_removed=[a],
              nodes_added=[b])


@pytest.mark.parametrize("x,y", [("2001:db8::1", "2001:DB8::1"), ("fe80::1%12", "FE80::1%12"), ("aabb.cc00.0100", "AABB.CC00.0100")])
def test_YX116_an_address_in_other_capitals_is_the_same(x: str, y: str) -> None:
    """DESIGN.md 91.28, TN-2 and TN-11 (Y-44 told them apart)."""
    same(T("", x), T("", y))
    same(T(f"r 1 - {x} 1"), T(f"r 1 - {y} 1"))


def test_Y44_twelve_hexadecimal_signs_are_a_name() -> None:
    same(T("", "deadbeefcafe"), T("", "DEADBEEFCAFE.example"))
    same(T("", "192.0.2.5"), T("", "192.0.2.5"))


# before, after, removed, added
PAIRS: list[tuple[str, tuple[str, ...], tuple[str, ...], list[str], list[str]]] = [
    ("YX117", ("sw1.example.net", "SW1"), ("Sw1",), ["SW1", "sw1.example.net"], ["Sw1"]),
    ("YX118", ("sw1", "SW1.example.net"), ("sw1",), ["SW1.example.net"], []),
    ("YX120", ("sw1.site-a.example",), ("sw1.site-b.example",), ["sw1.site-a.example"], ["sw1.site-b.example"]),
    ("YX121", ("SW1.site-a.example",), ("sw1.SITE-A.example",), [], []),
    ("YX122", ("sw1.site-a.example", "sw1.site-b.example"), ("SW1", "sw1.site-b.example"), ["sw1.site-a.example"], ["SW1"]),
    ("YX123 a stated limit", ("SW1",), ("sw1.site-b.example",), [], []),
    ("two short, one long", ("sw1", "SW1"), ("Sw1.example",), ["SW1", "sw1"], ["Sw1.example"]),
    ("a device with another short name", ("sw1.example",), ("sw10",), ["sw1.example"], ["sw10"]),
    ("the second part is no short name", ("example",), ("sw1.example",), ["example"], ["sw1.example"]),
]


@pytest.mark.parametrize("case,before,after,removed,added", PAIRS, ids=[p[0] for p in PAIRS])
def test_YX117_to_YX123_which_device_is_which(case: str, before: tuple[str, ...], after: tuple[str, ...], removed: list[str],
                                               added: list[str]) -> None:
    def want(f: str, v: list[str]) -> dict[str, list[str]]:
        return {f: v} if v else {}

    gives(T("", *before), T("", *after), **want("nodes_removed", removed), **want("nodes_added", added))
    gives(T("", *after), T("", *before), **want("nodes_removed", added), **want("nodes_added", removed))


def test_YX118_the_links_follow_the_match_to_the_letter() -> None:
    gives(T("a 1 - sw1 1; a 2 - SW1.example.net 1"), T("a 1 - sw1 1"), links_removed=["a 2 - SW1.example.net 1"],
          nodes_removed=["SW1.example.net"])


def test_YX119_a_failed_name_in_another_spelling() -> None:
    d = gives(T("a1 1 - sw9.example.net 1"), T("", "a1", failed=("SW9",)), links_not_read=["a1 1 - sw9.example.net 1"],
              failed_after=[("SW9", "t")])
    assert str(d) == """\
Links
  ? a1 1 -- sw9.example.net 1: seen before only. Not read after: sw9.example.net.
Not read
  after: SW9: t"""


def test_YX125_a_failed_name_that_fits_two_devices() -> None:
    before = T("a1 1 - sw9.site-a.example 1; a1 2 - sw9.site-b.example 1")
    d = gives(before, T("", "a1", failed=("SW9",)), links_not_read=["a1 1 - sw9.site-a.example 1", "a1 2 - sw9.site-b.example 1"],
              nodes_added=["SW9"], failed_after=[("SW9", "t")])
    assert str(d) == """\
Links
  ? a1 1 -- sw9.site-a.example 1: seen before only. Not read after: sw9.site-a.example.
  ? a1 2 -- sw9.site-b.example 1: seen before only. Not read after: sw9.site-b.example.
Devices
  + SW9
Not read
  after: SW9: t"""


def test_Y35_two_domains_do_not_fit() -> None:
    """A failed name with another domain says nothing about this device."""
    gives(T("a1 1 - sw9.site-a.example 1"), T("", "a1", failed=("sw9.site-b.example",)), links_removed=["a1 1 - sw9.site-a.example 1"],
          nodes_removed=["sw9.site-a.example"], nodes_added=["sw9.site-b.example"], failed_after=[("sw9.site-b.example", "t")])


def test_YX124_a_stated_limit_the_cable_of_another_device() -> None:
    for x, y, one in (("n9k.example.net(FDO1)", "n9k.example.net", True), ("sw9.site-a.example", "sw9.site-b.example", False)):
        before = T(f"a1 Gi0/1 - {x} Eth1/1; b1 Gi0/1 - {x} Eth1/2")
        after = T(f"b1 Gi0/1 - {y} Eth1/2", "a1", failed=("a1",))
        rest: dict[str, Any] = {} if one else {  # one: the serial does not count (DESIGN.md 91.28, TN-1 and TN-11)
            "links_removed": [f"b1 Gi0/1 - {x} Eth1/2"], "links_added": [f"b1 Gi0/1 - {y} Eth1/2"], "nodes_added": [y]}
        gives(before, after, links_not_read=[f"a1 Gi0/1 - {x} Eth1/1"], **rest, failed_after=[("a1", "t")])


def test_YX130_addresses_are_not_compared() -> None:
    a, b = T("a 1 - b 1"), T("a 1 - b 1")
    a.addresses, b.addresses = {"a": (IP("192.0.2.1"),)}, {"a": (IP("2001:db8::1"),)}
    same(a, b)


def test_YX132_a_device_only_in_the_links_or_only_failed() -> None:
    links = Topology([], [L("a 1 - b 1")], [])
    same(links, T("a 1 - b 1"))
    gives(T("", "a", "b"), Topology(["a"], [L("a 1 - b 1")], []), links_added=["a 1 - b 1"])
    gives(T("", "a"), Topology([], [L("a 1 - b 1")], []), links_added=["a 1 - b 1"], nodes_added=["b"])
    d = gives(T("", "a"), Topology(["a"], [], [("z", "t")]), nodes_added=["z"], failed_after=[("z", "t")])
    assert str(d) == "Devices\n  + z\nNot read\n  after: z: t"


# ================================================================ topology() on saved answers


def cdp(name: str, local: str, port: str) -> str:
    return (f"-------------------------\nDevice ID: {name}\nEntry address(es):\nPlatform: cisco C9300-48P,  Capabilities: "
            f"Router Switch IGMP\nInterface: {local},  Port ID (outgoing port): {port}\nHoldtime : 150 sec\n\nVersion :\nCisco "
            "IOS Software, Version 17.9.4a, RELEASE SOFTWARE (fc3)\n\nadvertisement version: 2\nDuplex: full\n\n")


def answer(root: Path, d: str, *entries: str) -> None:
    (root / d).mkdir(parents=True, exist_ok=True)
    (root / d / "show_cdp_neighbors_detail.txt").write_text(
        "".join(entries) + f"\nTotal cdp entries displayed : {len(entries)}\n", encoding="utf-8")
    (root / d / "show_lldp_neighbors_detail.txt").write_text("\nTotal entries displayed: 0\n", encoding="utf-8")


def seen(monkeypatch: pytest.MonkeyPatch, root: Path, platform: str, *names: str) -> Topology:
    """topology() of these devices on the answers in root; one with no answer fails. IPv4 and IPv6 in turn."""
    root.mkdir(exist_ok=True)
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    ips = ["192.0.2.1", "2001:db8::2", "192.0.2.3"]
    return topology([Device(name=n, ip=IP(i), platform=platform) for n, i in zip(names, ips)])


def junos(name: str, port: str) -> str:
    return f"""<rpc-reply xmlns:junos="http://xml.juniper.net/junos/24.4R1/junos">
    <lldp-neighbors-information junos:style="brief">
        <lldp-neighbor-information>
            <lldp-local-port-id>531</lldp-local-port-id>
            <lldp-local-interface>{port}</lldp-local-interface>
            <lldp-remote-chassis-id-subtype>Mac address</lldp-remote-chassis-id-subtype>
            <lldp-remote-chassis-id>02:00:00:00:00:01</lldp-remote-chassis-id>
            <lldp-remote-port-id-subtype>Locally assigned</lldp-remote-port-id-subtype>
            <lldp-remote-port-id>531</lldp-remote-port-id>
            <lldp-remote-system-name>{name}</lldp-remote-system-name>
        </lldp-neighbor-information>
    </lldp-neighbors-information>
</rpc-reply>
"""


def test_YX113_a_junos_port_that_is_a_number_when_the_other_end_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = f"{device._slug('show lldp neighbors detail | display xml')}.txt"
    for root, names in (("both", ("jn1", "jn2")), ("one", ("jn1",))):
        for n in names:
            (tmp_path / root / n).mkdir(parents=True)
            (tmp_path / root / n / file).write_text(junos({"jn1": "jn2", "jn2": "jn1"}[n], "ge-0/0/1"), encoding="utf-8")
    before = seen(monkeypatch, tmp_path / "both", "junos", "jn1", "jn2")
    after = seen(monkeypatch, tmp_path / "one", "junos", "jn1", "jn2")
    assert (before.links, before.failed) == ([L("jn1 ge-0/0/1 - jn2 ge-0/0/1")], [])
    assert after.links == [L("jn1 ge-0/0/1 - jn2 531")] and [n for n, _ in after.failed] == ["jn2"]
    d = cmp(before, after)
    assert fields(d) == {"links_not_read": [*before.links, *after.links], "failed_after": after.failed}
    assert str(d).split("\n")[:3] == ["Links", "  ? jn1 ge-0/0/1 -- jn2 ge-0/0/1: seen before only. Not read after: jn2.",
                                      "  ? jn1 ge-0/0/1 -- jn2 531: seen after only. Not read after: jn2."]


G = "GigabitEthernet0/1"


def test_YX115_a_neighbour_that_changes_its_spelling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for root, names in (("both", ("a1", "b1")), ("one", ("b1",))):
        for n in names:
            answer(tmp_path / root, n, cdp(*{"a1": ("edge-rt1.example.net", G, "GigabitEthernet0/0"), "b1": ("EDGE-RT1", G, G)}[n]))
    before = seen(monkeypatch, tmp_path / "both", "iosxe", "a1", "b1")
    after = seen(monkeypatch, tmp_path / "one", "iosxe", "a1", "b1")
    assert "edge-rt1.example.net" in before.nodes and "EDGE-RT1" in after.nodes
    d = cmp(before, after)
    assert fields(d) == {"links_not_read": [L("a1 Gi0/1 - edge-rt1.example.net Gi0/0")], "failed_after": after.failed}
    assert "Devices" not in str(d)


def test_YX124_through_topology_two_domains_are_two_devices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for root, names in (("both", ("a1", "b1")), ("one", ("b1",))):
        for n in names:
            answer(tmp_path / root, n, cdp(*{"a1": ("sw9.site-a.example", G, "Gi0/1"), "b1": ("sw9.site-b.example", G, "Gi0/2")}[n]))
    d = cmp(seen(monkeypatch, tmp_path / "both", "iosxe", "a1", "b1"), seen(monkeypatch, tmp_path / "one", "iosxe", "a1", "b1"))
    assert d.links_removed == d.links_added == []  # DESIGN.md 91.28, TN-4 (TNX87)
    assert d.links_not_read == [L("a1 Gi0/1 - sw9.site-a.example Gi0/1")]


# ================================================================ a second comparison, and the random trials


def nat(s: str) -> Any:
    return [(int(p) if i % 2 else p) for i, p in enumerate(re.split("([0-9]+)", s))], s


def address(n: str) -> bool:
    for kind in (IP, MAC):
        try:
            kind(n)
            return True
        except ValueError:
            pass
    return False


def fit(x: str, y: str) -> bool:
    """The names of DESIGN.md 91.28, TN-1 to TN-3, which stand in the place of the rule of Y-44 (TN-11)."""
    def parts(n: str) -> list[str]:
        n = re.sub(r"[. ]+$", "", n.strip(" ").lower())
        while (cut := re.match(r"([^(]*\..*?)[. ]*\([^()]*\)$", n)) and "." in cut[1].partition("(")[0]:
            n = re.sub(r"[. ]+$", "", cut[1])
        return [n] if address(n) else n.split(".")

    short, long = sorted((parts(x), parts(y)), key=len)
    if len(short) == 1 and address(short[0]) and len(long) > 1:  # an address can be the beginning of a longer name
        short = short[0].split(".")
    return long[:len(short)] == short


def names(t: Topology) -> list[str]:
    return sorted({*t.nodes, *(n for k in t.links for n in (k.a, k.b)), *(n for n, _ in t.failed)}, key=nat)


def turn(k: Link) -> Link:
    return k if (nat(k.a), nat(k.a_port)) <= (nat(k.b), nat(k.b_port)) else Link(k.b, k.b_port, k.a, k.a_port)


def second(before: Topology, after: Topology) -> dict[str, Any]:
    sides = (before, after)
    B, A = names(before), names(after)
    partner = {n: n for n in A if n in B}  # a device of after -> its device of before
    for x in [x for x in B if x not in A]:
        mine = [y for y in A if fit(x, y)]
        if len(mine) == 1 and mine[0] not in partner and [z for z in B if fit(z, mine[0])] == [x]:
            partner[mine[0]] = x

    def who(n: str, side: int) -> str:
        return "=" + n if side == 0 else "=" + partner[n] if n in partner else "+" + n

    def short(p: str) -> str:
        try:
            return Intf(p).short
        except ValueError:
            return p

    def ends(k: Link, side: int) -> list[tuple[str, str]]:
        return sorted([(who(k.a, side), short(k.a_port)), (who(k.b, side), short(k.b_port))])

    def order(k: Link) -> Any:
        return [nat(x) for x in turn(k)], [nat(x) for x in k]

    left: tuple[list[Link], list[Link]] = ([], [])
    for side in (0, 1):
        there = [ends(k, 1 - side) for k in sides[1 - side].links]
        for k in sorted(sides[side].links, key=order):
            if ends(k, side) in there:
                there.remove(ends(k, side))
            else:
                left[side].append(k)

    def down(n: str, side: int, failed_side: int) -> bool:
        return any(f == n or fit(f, n) or who(f, failed_side) == who(n, side) for f, _ in sides[failed_side].failed)

    unread = [[k for k in left[s] if any(down(n, s, f) for n in (k.a, k.b) for f in (0, 1))] for s in (0, 1)]
    rest = [[k for k in left[s] if k not in unread[s]] for s in (0, 1)]

    def pair(k: Link, m: Link) -> bool:
        e, f = ends(k, 0), ends(m, 1)
        common = sum((Counter(e) & Counter(f)).values())
        return [d for d, _ in e] == [d for d, _ in f] and common == 1 and all(p for _, p in (Counter(e) & Counter(f)))

    grid = [(i, j) for i, k in enumerate(rest[0]) for j, m in enumerate(rest[1]) if pair(k, m)]
    grid = [(i, j) for i, j in grid if [x for x, _ in grid].count(i) == [y for _, y in grid].count(j) == 1]
    said = [{n for k in unread[s] for n in (k.a, k.b)} for s in (0, 1)]
    return {
        "links_added": [m for j, m in enumerate(rest[1]) if j not in [y for _, y in grid]],
        "links_removed": [k for i, k in enumerate(rest[0]) if i not in [x for x, _ in grid]],
        "links_changed": [(rest[0][i], rest[1][j]) for i, j in grid],
        "links_not_read": unread[0] + unread[1],
        "nodes_added": [n for n in A if n not in partner and n not in said[1]],
        "nodes_removed": [n for n in B if n not in partner.values() and n not in said[0]],
        "failed_before": before.failed, "failed_after": after.failed,
    }


POOL = ["sw1", "SW1", "sw1.a.example", "Sw1.A.example", "sw1.b.example", "sw2", "sw2.a.example", "sw10", "192.0.2.5", "2001:db8::1", "x y",
        "2001:DB8::1", "n9k.a.example(FDO1)", "N9K.a.example", "bldg1.sw1", "bldg1.sw1.a.example", "192", "192.0.2.5.example",
        "sw2.a.example "]
PORTS = ["", "1", "2", "10", "Gi1/0/1", "GigabitEthernet1/0/1", "Port 1"]


def random_pair(rng: random.Random) -> tuple[Topology, Topology]:
    pool = POOL if rng.random() < .6 else ["a1", "b1", "c1"]

    def one(use: list[str]) -> Topology:
        links = [Link(rng.choice(use), rng.choice(PORTS), rng.choice(use), rng.choice(PORTS)) for _ in range(rng.randint(0, 5))]
        return Topology(rng.sample(use, rng.randint(0, 3)), links, [(n, "t") for n in rng.sample(use, rng.choice([0, 0, 0, 1, 2]))])

    use = rng.sample(pool, 3)
    before = one(use)
    if rng.random() < .3:
        return before, one(rng.sample(pool, 3))
    links = [k for k in before.links if rng.random() < .8]
    links = [k if rng.random() < .7 else k._replace(b_port=rng.choice(PORTS)) for k in links] + one(use).links[:rng.choice([0, 0, 1, 2])]
    return before, Topology(before.nodes, links, one(use).failed)


@pytest.mark.parametrize("part", range(10))
def test_YX133_and_YX134_random_pairs(part: int) -> None:
    rng = random.Random(6127 + part)
    kinds: Counter[str] = Counter()
    for _ in range(200):
        a, b = random_pair(rng)
        d = cmp(a, b)
        want = second(a, b)
        assert {f: getattr(d, f) for f in FIELDS} == want
        assert bool(d) is any(want.values()) and (str(d) == "No difference.") is not bool(d)
        kinds.update(f for f in FIELDS if want[f])
        back = cmp(b, a)  # YX133
        assert (back.links_added, back.links_removed) == (d.links_removed, d.links_added)
        assert (back.nodes_added, back.nodes_removed) == (d.nodes_removed, d.nodes_added)
        assert (back.failed_before, back.failed_after) == (d.failed_after, d.failed_before)
        assert Counter(back.links_changed) == Counter((y, x) for x, y in d.links_changed)
        assert Counter(back.links_not_read) == Counter(d.links_not_read)
        other = cmp(shuffled(a, rng), shuffled(b, rng))  # YX134
        assert str(other) == str(d) and {f: getattr(other, f) for f in FIELDS} == want
    assert all(kinds[f] > 3 for f in FIELDS), kinds  # the trial meets each list


def test_Y33_the_topologies_are_not_changed_and_a_result_stands_alone() -> None:
    a, b = T("b 1 - a 1; a 2 - b 2", failed=("z",)), T("a 1 - b 3", failed=("y",))
    held = [(list(t.nodes), list(t.links), list(t.failed)) for t in (a, b)]
    d = cmp(a, b)
    first = str(d)
    assert str(d) == first and [(t.nodes, t.links, t.failed) for t in (a, b)] == held


@pytest.mark.parametrize("turned", [False, True])
def test_YX90_a_topology_and_a_snapshot(turned: bool) -> None:
    two: list[Any] = [T("a 1 - b 1"), capture().side("base")]
    a, b = two[::-1] if turned else two
    with pytest.raises(ValueError) as e:
        compare(a, b)
    assert type(e.value) is ValueError
    assert str(e.value) == "compare takes two snapshots or two topologies, not one of each."
