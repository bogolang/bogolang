"""The drawing of a topology and Topology.addresses (DESIGN.md 91.26). No case compares pixels. Nothing connects.

The places are read from bogolang.drawing._layout; the numbers are those of section 5 of 91.26.
"""
from __future__ import annotations

import _thread
import base64
import copy
import hashlib
import itertools
import pickle
import random
import re
import signal
import struct
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path

import docx
import matplotlib
import pytest

from bogolang import device, drawing, report
from bogolang.device import Device
from bogolang.drawing import _Layout, _layout
from bogolang.net import IP
from bogolang.report import Picture, chart
from bogolang.topology import Link, Topology, topology
from conftest import in_main, make_build, where
from test_topology import CDP_OFF, LLDP_OFF, _write, cdp, cdp_out, lldp, lldp_out

Ends = tuple[str, str, str, str]


# --- the networks ----------------------------------------------------------------------------

def net(text: str, port: str = "") -> list[Ends]:
    """"a1-b1 b1-c1": the n-th link end of a device has the port n."""
    seen: Counter[str] = Counter()
    out = []
    for pair in text.split():
        a, b = pair.split("-")
        seen[a] += 1
        ap = f"{port}{seen[a]}"
        seen[b] += 1
        out.append((a, ap, b, f"{port}{seen[b]}"))
    return out


def rule_p(pairs: list[tuple[str, str]]) -> list[Ends]:
    return [(a, f"Gi0/{n}", b, f"Gi0/{n + 20}") for n, (a, b) in enumerate(pairs, 1)]


def ring(n: int) -> list[Ends]:
    return rule_p([(f"ring-rt{i}", f"ring-rt{i % n + 1}") for i in range(1, n + 1)])


def campus(pre: str = "") -> list[Ends]:
    c1, c2 = pre + "core-sw1", pre + "core-sw2"
    out = [(c1, f"Te1/1/{i}", c2, f"Te1/1/{i}") for i in (1, 2)]
    out += [(f"{pre}dist-sw{p}a", "Te1/0/48", f"{pre}dist-sw{p}b", "Te1/0/48") for p in range(1, 5)]
    for n, d in enumerate((f"{pre}dist-sw{p}{x}" for p in range(1, 5) for x in "ab"), 1):
        out += [(c1, f"Te1/0/{n}", d, "Te1/0/1"), (c2, f"Te1/0/{n}", d, "Te1/0/2")]
    for p in range(1, 5):
        out += [(f"{pre}dist-sw{p}a", f"Gi1/0/{i}", f"{pre}access-sw{p}{i}", "Gi1/0/49") for i in range(1, 6)]
        out.append((f"{pre}dist-sw{p}b", "Gi1/0/1", f"{pre}access-sw{p}1", "Gi1/0/50"))
    return out


def two_sites() -> list[Ends]:
    out = campus("a-") + campus("b-")
    for s in "ab":
        out += [(f"{s}-core-sw{i}", "Te1/0/24", f"{s}-wan-rt1", f"Gi0/0/{i - 1}") for i in (1, 2)]
    return [*out, ("a-wan-rt1", "Gi0/0/2", "b-wan-rt1", "Gi0/0/2")]


def far(n: int, k: int) -> list[Ends]:
    """Two cores, n distribution switches, k links from the first core to the last switch."""
    text = "c1-c2 " + " ".join(f"{c}-d{i}" for c in ("c1", "c2") for i in range(1, n + 1))
    return net(text + f" c1-d{n}" * (k - 1) + "".join(f" d{i}-x{i}" for i in range(1, n + 1)))


def wide_hub(k: int) -> list[Ends]:
    return net(" ".join(f"hub_sw1-acc_sw{i}" for i in range(1, 31) for _ in range(k)), "Gi1/0/")


def some_network(r: random.Random) -> tuple[list[str], list[Ends]]:
    names = [r.choice(["sw", "rt", "core_sw", "a_long_name_here_"]) + str(i) for i in range(r.randint(1, 25))]
    pairs = [f"{names[r.randrange(max(0, i - 6), i)]}-{names[i]}" for i in range(1, len(names)) if r.random() < 0.95]
    if len(names) > 1:
        pairs += ["-".join(r.sample(names, 2)) for _ in range(len(names) // 3)]
    most = r.choice([1, 4, 8])
    pairs = [p for p in pairs for _ in range(r.randint(1, most) if r.random() < 0.3 else 1)]
    if r.random() < 0.3:
        pairs += [f"{names[0]}-{names[0]}"] * r.randint(1, 3)
    return names, net(" ".join(pairs), r.choice(["", "Gi1/0/"]))


SITE = net("c1-c2 c1-d1 c1-d2 c2-d1 c2-d2 d1-d2" + "".join(f" d1-x{i} d2-x{i}" for i in range(1, 5)))
S16 = net("c1-c2 c1-d1 c1-d2 c2-d1 c2-d2 d1-d2 x1-d1 x1-d2")
S17 = net("c1-c2 c1-d1 c1-d2 c2-d1 c2-d2 x1-d1 x2-d1 x3-d1")
S34 = net(" ".join(f"h1-s{i}" for i in range(1, 31)), "TenGigabitEthernet1/0/")
S37 = ([("core-main1", str(n), "core-main2", str(n)) for n in range(1, 8)]
       + [("core-main2", "8", "core-main3", "1"), ("core-main1", "8", "core-main3", "2")])

# name, devices, links, top, page, some of the boxes
SHAPES: list[tuple[str, list[str], list[Ends], list[str], tuple[float, float], dict[str, tuple[float, ...]]]] = [
    ("S1", ["a1"], [], [], (0.8844, 0.84), {"a1": (0.4422, 0.42, 0.2844, 0.24)}),
    ("S2", [], [("a1", "Gi1", "b1", "Gi2")], [], (2.5189, 0.84), {"a1": (0.4422, 0.42), "b1": (2.0767, 0.42)}),
    ("S3", [], [("a1", "Gi1", "b1", "Gi2"), ("b1", "Gi3", "c1", "Gi4")], [], (1.4689, 2.38),
     {"b1": (0.7344, 0.42), "a1": (0.4422, 1.96), "c1": (1.0267, 1.96)}),
    ("S5", [], net("a1-b1 b1-c1 c1-d1 d1-a1"), [], (3.8844, 3.84),
     {"a1": (1.9422, 0.42), "b1": (3.4422, 1.92), "c1": (1.9422, 3.42), "d1": (0.4422, 1.92)}),
    ("S7", [], [("a1", "1", "a1", "2")], [], (1.1689, 1.1625), {"a1": (0.5844, 0.7425, 0.48, 0.24)}),
    ("S8", ["r10", "r1", "r2"], [], [], (2.4089, 0.84), {"r1": (0.4422, 0.42), "r2": (1.1889, 0.42), "r10": (1.9356, 0.42)}),
    ("S9", [f"r{i}" for i in range(1, 8)], [], [], (4.3067, 1.38), {"r6": (3.8644, 0.42), "r7": (0.4422, 0.96)}),
    ("S11", ["x9"], net("a1-b1 c1-d1 d1-e1"), [], (2.5189, 4.46),
     {"d1": (0.7344, 0.42), "e1": (1.0267, 1.96), "b1": (2.0767, 3.0), "x9": (0.4422, 4.04)}),
    ("S12", [], [("h1", str(i), f"s{i}", "1") for i in range(1, 31)], [], (11.2861, 4.28),
     {"h1": (5.6007, 0.42), "s1": (1.9772, 1.96), "s3": (1.9772, 2.72), "s30": (10.8128, 3.86)}),
    ("S16", [], S16, [], (5.7878, 2.73), {"c1": (0.4422, 0.77), "d2": (5.3456, 0.77), "x1": (4.5283, 2.31)}),
    ("S16 top", [], S16, ["c2", "c1", "c2"], (2.5189, 3.92), {"c2": (2.0767, 0.42), "d2": (2.0767, 1.96), "x1": (1.2594, 3.5)}),
    ("S16 all", [], S16, ["c1", "c2", "d1", "d2", "x1"], (7.4222, 1.19), {"x1": (6.98, 0.77)}),
    ("S17", [], S17, [], (4.2722, 3.92), {"d1": (2.4511, 0.42), "x3": (3.83, 1.96), "d2": (1.2594, 3.5)}),
    ("S19", [], net("a1-b1 b1-c1 c1-d1 d1-a1"), ["c1"], (1.4689, 3.92), {"c1": (0.7344, 0.42), "a1": (0.7344, 3.5)}),
    ("S20", [], ring(8), ["ring-rt3"], (2.2156, 7.0), {"ring-rt8": (0.6289, 5.04), "ring-rt7": (1.1078, 6.58)}),
    ("S23", ["x9"], net("a1-b1 b1-c1 d1-e1 e1-f1"), ["a1"], (2.5533, 4.96),
     {"c1": (0.4422, 3.5), "e1": (1.8189, 0.42), "x9": (0.4422, 4.54)}),
    ("S24", [], net("h1-y1 h2-x1 y1-z1 x1-z1"), ["h2", "h1"], (1.4689, 3.92), {"y1": (0.4422, 1.96), "x1": (1.0267, 1.96)}),
    ("S26", [], net("a1-c1 a1-d1 a1-e1 b1-c1 c1-e1 d1-e1"), [], (4.1533, 2.68), {"c1": (0.4422, 0.72), "d1": (2.8939, 2.26)}),
    ("S27", [], net("a1-d1 a1-f1 b1-e1 b1-f1 c1-d1 c1-e1 d1-e1"), [], (2.5189, 3.92), {"b1": (1.8439, 1.96)}),
    ("S28", [], net("a1-d1 a1-f1 b1-c1 b1-d1 b1-e1 b1-f1"), [], (2.6378, 2.38), {"b1": (1.3189, 0.42), "f1": (1.0267, 1.96)}),
    ("S29", [], SITE, [], (4.8567, 2.38), {"d1": (1.9611, 0.42), "c1": (0.4422, 1.96), "x4": (4.4144, 1.96)}),
    ("S29 top", [], SITE, ["c1", "c2"], (2.6378, 3.92), {"c1": (0.5017, 0.42), "d2": (2.1361, 1.96), "x4": (2.1956, 3.5)}),
    ("S30", [], net("h1-s1 h1-s2" + " s1-s2" * 9 + " s1-u1 u1-u1 u1-v1"), ["h1"], (2.6611, 6.62),
     {"s1": (0.5844, 2.4), "u1": (0.5844, 4.66, 0.48, 0.24), "v1": (0.5844, 6.2)}),
    ("S31", [], net(" ".join([f"h1-e{i}" for i in range(1, 41)] + [f"e{i}-e{i + 1}" for i in range(1, 40)])), [],
     (66.5567, 5.08), {"h1": (33.0613, 0.42), "e40": (66.0833, 4.66)}),
    ("S32", [], net("c1-c2 " + " ".join(f"{c}-x{i}" for i in range(1, 25) for c in ("c1", "c1", "c2", "c2"))), [],
     (14.1094, 4.9375), {"c1": (6.1967, 0.42), "x1": (3.2372, 2.0125, 0.2844, 0.345), "x24": (13.6361, 4.4375)}),
    ("S33", [], far(8, 5), [], (4.9756, 3.92), {"c1": (1.6706, 0.42), "d8": (4.5333, 1.96)}),
    ("S34", [], S34, [], (14.2139, 5.04), {"h1": (6.7514, 0.42), "s1": (3.265, 1.96), "s30": (13.7406, 3.86)}),
    ("S35", [], [("a1", "1", "a1", "2"), ("a1", "3", "a1", "4")], [], (1.3289, 1.4025), {"a1": (0.6644, 0.9825, 0.64, 0.24)}),
    ("S36", [], net("a1-b1 b1-c1 c1-a1", "TenGigabitEthernet1/0/"), [], (4.0375, 3.1889), {"b1": (3.3749, 2.7689)}),
    ("S37", [], S37, [], (4.0153, 3.09), {"core-main1": (2.0076, 0.42), "core-main2": (3.3067, 2.67)}),
]
BY_NAME = {s[0]: s for s in SHAPES}
SOUND: dict[str, tuple[list[Ends], list[str]]] = {
    "campus": (campus(), []), "campus all on top": (campus(), sorted({k[0] for k in campus()} | {k[2] for k in campus()})),
    "ring8": (ring(8), []), "two sites": (two_sites(), []),
    "two sites, cores": (two_sites(), [f"{s}-core-sw{i}" for s in "ab" for i in (1, 2)]),
    "hub100": (rule_p([("hub-sw1", f"spoke-rt{i}") for i in range(1, 101)]), []),
    "mesh6": (rule_p([(f"pe-rt{i}", f"pe-rt{j}") for i in range(1, 7) for j in range(i + 1, 7)]), []),
    "16 links": ([("core-sw1", f"Te1/1/{i}", "core-sw2", f"Te1/1/{i}") for i in range(1, 17)], []),
    "loops": (net("a1-a1 a1-a1 a1-a1 a1-b1 a1-c1 b1-b1 b1-b1 b1-b1", "Gi1/0/"), []),
    **{f"far {n} {k}": (far(n, k), []) for n in (6, 8, 12) for k in (2, 5, 8)},
    **{f"wide hub {k}": (wide_hub(k), []) for k in (2, 4, 8)},
    **{f"ring {n} with parallel links": (net(" ".join(
        f"r{i}-r{i % n + 1}" for i in range(1, n + 1) for _ in range(1 + i % 3)), "Gi1/0/"), []) for n in (3, 5, 13)},
}


# --- "sound" (section 8 of 91.26), worked out from the result alone --------------------------

def over(a: Sequence[float], b: Sequence[float]) -> bool:
    return (a[2] + b[2]) / 2 - abs(a[0] - b[0]) > 1e-6 and (a[3] + b[3]) / 2 - abs(a[1] - b[1]) > 1e-6


def passes(p: tuple[float, float], q: tuple[float, float], r: Sequence[float]) -> bool:
    """Whether the piece p-q has a point inside the box r made smaller by 0.001 on each side."""
    lo, hi = 0.0, 1.0
    for i in (0, 1):
        half, d, off = r[i + 2] / 2 - 0.001, q[i] - p[i], r[i] - p[i]
        if d == 0:
            if abs(off) >= half:
                return False
        else:
            a, b = sorted(((off - half) / d, (off + half) / d))
            lo, hi = max(lo, a), min(hi, b)
    return lo < hi


def check_sound(g: _Layout) -> None:
    for a, b in itertools.combinations(g.boxes, 2):
        assert not over(g.boxes[a], g.boxes[b]), (a, b)
    for k, path in zip(g.links, g.paths, strict=True):
        for name, p in ((k[0], path[0]), (k[2], path[-1])):
            x, y, w, h = g.boxes[name]
            u, v = abs(p[0] - x) - w / 2, abs(p[1] - y) - h / 2
            assert u < 0.001 and v < 0.001 and max(u, v) > -0.001, (k, name)
        for name, r in g.boxes.items():
            assert not any(passes(p, q, r) for p, q in zip(path, path[1:])), (k, name)
    rounded = [tuple((round(x, 3), round(y, 3)) for x, y in p) for p in g.paths]
    assert len({min(p, p[::-1]) for p in rounded}) == len(rounded)
    for r in [*g.boxes.values(), *(p[:4] for p in g.ports), *((x, y, 0, 0) for p in g.paths for x, y in p)]:
        assert 0 <= r[0] - r[2] / 2 and r[0] + r[2] / 2 <= g.width and 0 <= r[1] - r[3] / 2 and r[1] + r[3] / 2 <= g.height


def touching(g: _Layout) -> int:
    return (sum(over(a, b) for a, b in itertools.combinations(g.ports, 2))
            + sum(over(p, b) for p in g.ports for b in g.boxes.values()))


def rows(g: _Layout) -> list[list[str]]:
    """The devices by the middle of their box, from the top, each row from left to right."""
    out: dict[float, list[str]] = defaultdict(list)
    for n in sorted(g.boxes, key=lambda n: g.boxes[n][0]):
        out[g.boxes[n][1]].append(n)
    return [out[y] for y in sorted(out)]


# --- the places ------------------------------------------------------------------------------

@pytest.mark.parametrize("name", BY_NAME)
def test_the_shapes_of_the_design(name: str) -> None:
    _, nodes, links, top, page, places = BY_NAME[name]
    g = _layout(nodes, links, {}, True, top)
    assert (g.width, g.height) == pytest.approx(page, abs=0.001)
    for n, want in places.items():
        assert g.boxes[n][:len(want)] == pytest.approx(want, abs=0.001), n
    check_sound(g)


def test_lines_and_port_names_of_the_design() -> None:
    g = _layout([], BY_NAME["S2"][2], {}, True)
    assert [p[0] for p in g.paths[0]] == pytest.approx([0.5844, 1.9344], abs=0.001)
    assert [(p[4], p[5]) for p in g.ports] == [("Gi1", 1), ("Gi2", 1)]
    assert [p[0] for p in g.ports] == pytest.approx([0.7844, 1.7344], abs=0.001)
    two = _layout([], [("b1", "Te1/1/10", "a1", "Te1/1/10"), ("a1", "Te1/1/2", "b1", "Te1/1/2")], {}, True)
    assert [k[1] for k in two.links] == ["Te1/1/2", "Te1/1/10"]  # numbers in a name compare as numbers
    assert [p[1][1] for p in two.paths] == pytest.approx([0.35, 0.49], abs=0.001)
    hub = _layout([], BY_NAME["S12"][2], {}, True)
    assert [hub.paths[i][2][0] for i in range(3)] == pytest.approx([0.65, 0.58, 0.51], abs=0.001)
    channel = _layout([], far(8, 5), {}, True)
    mine = [p[8] if len(p) == 17 else ((p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2) for k, p in zip(channel.links, channel.paths)
            if (k[0], k[2]) == ("c1", "d8")]
    assert [x for x, _ in mine] == pytest.approx([3.6219, 3.3619, 3.1019, 2.8419, 2.5819], abs=0.001)
    assert {round(y, 5) for _, y in mine} == {1.19}  # pushed along x only
    num = next(i for i, k in enumerate(channel.links, 1) if (k[0], k[2]) == ("c2", "d8"))
    last = next(p for p in channel.ports if p[5] == num and p[4] == "2")  # the last try, at 46 %
    assert last[:2] == pytest.approx((3.9683, 1.242), abs=0.001)
    circle = _layout([], S37, {}, True)
    assert (*circle.paths[0][0], *circle.paths[0][-1]) == pytest.approx((2.2737, 0.54, 3.3212, 2.55), abs=0.001)


def test_addresses_make_the_boxes_of_a_part_higher() -> None:
    g = _layout([], [("a1", "1", "b1", "1")], {"a1": ["192.0.2.1", "2001:db8::1"]}, True)
    assert (g.width, g.height) == pytest.approx((2.8833, 1.04), abs=0.001)
    assert g.boxes["a1"][2:] == pytest.approx((0.6489, 0.44), abs=0.001) and g.boxes["b1"][3] == 0.44


@pytest.mark.parametrize("name", SOUND)
def test_sound(name: str) -> None:
    links, top = SOUND[name]
    g = _layout([], links, {}, True, top)
    check_sound(g)
    if name in ("campus", "ring8", "mesh6", "hub100", "16 links") or name.startswith("wide hub"):
        assert touching(g) == 0
    r = random.Random(name)
    turned = [k if r.random() < 0.5 else (k[2], k[3], k[0], k[1]) for k in links]
    r.shuffle(turned)
    assert _layout([], turned, {}, True, top[::-1] * 2) == g  # equal, not only close


def test_the_rows() -> None:
    g = _layout([], campus(), {}, True)
    assert (g.width, g.height) == pytest.approx((12.94, 5.44), abs=0.001)
    assert rows(g)[0] == ["core-sw1", "core-sw2"] and len(rows(g)[1]) == 8
    assert g == _layout([], campus(), {}, True, ["core-sw2", "core-sw1"]) == _layout([], campus(), {}, True, [])
    bare = _layout([], campus(), {}, False)
    assert bare.ports == [] and bare.width == g.width
    sites = _layout([], two_sites(), {}, True)
    assert (sites.width, sites.height) == pytest.approx((27.5711, 10.3622), abs=0.001)
    assert rows(sites)[0] == ["a-wan-rt1", "b-wan-rt1"]
    assert sites == _layout([], two_sites(), {}, True, ["b-wan-rt1", "a-wan-rt1"])
    round_ = _layout([], ring(8), {}, True).boxes
    assert min(round_, key=lambda n: round_[n][1]) == "ring-rt1"
    assert round_["ring-rt2"][0] > round_["ring-rt1"][0]  # clockwise, the first neighbour by name next


def test_random_networks_are_sound_in_any_order() -> None:
    r = random.Random(9126)
    for _ in range(300):
        nodes, links = some_network(r)
        top = r.sample(nodes, r.randint(0, min(5, len(nodes))))
        g = _layout(nodes, links, {}, True, top)
        check_sound(g)
        mixed = [k if r.random() < 0.5 else (k[2], k[3], k[0], k[1]) for k in links]
        r.shuffle(mixed)
        assert _layout(r.sample(nodes, len(nodes)), mixed, {}, True, top[::-1]) == g


def test_names_of_any_kind_have_a_place() -> None:
    long = "x" * 60
    g = _layout(["sw2", "sw02", "sw10", "SW1", "n" + "9" * 5000, "x" * 40, long, "sw2"], [], {}, True)
    assert list(g.boxes) == ["SW1", "n" + "9" * 5000, "sw02", "sw2", "sw10", "x" * 40, long]
    assert g.boxes[long][2] == g.boxes["x" * 40][2]  # 37 signs and "..." take the place of 40


# --- the picture -----------------------------------------------------------------------------

def made(links: list[Ends], failed: Sequence[str] = (), nodes: Sequence[str] = (),
         addresses: dict[str, tuple[IP, ...]] | None = None) -> Topology:
    names = sorted({*nodes, *(k[0] for k in links), *(k[2] for k in links)})
    return Topology(names, [Link(*k) for k in links], [(n, "no answer") for n in failed], addresses)


CAMPUS = made(campus())


def svg(t: Topology, folder: Path, title: str = "", ports: bool = True, addresses: bool = False,
        top: list[str] | None = None) -> tuple[ET.Element, list[str], list[str]]:
    """The file as XML, its texts, and its ids that Bogolang gives."""
    t.draw(str(folder / "t.svg"), title, ports, addresses, top)
    root = ET.fromstring((folder / "t.svg").read_bytes())
    ids = [i for e in root.iter() if (i := e.get("id") or "").startswith(("link-", "device-", "legend"))]
    return root, ["".join(e.itertext()) for e in root.iter() if e.tag.endswith("}text")], ids


def size(root: ET.Element) -> tuple[float, float]:
    return float((root.get("width") or "").removesuffix("pt")) / 72, float((root.get("height") or "").removesuffix("pt")) / 72


def test_both_kinds_of_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, texts, ids = svg(CAMPUS, tmp_path)
    assert size(root) == pytest.approx((12.94, 5.44), abs=0.001)
    assert ids == [f"link-{i}" for i in range(1, 47)] + [i for i in ids if i.startswith("device-")] and len(ids) == 76
    assert Counter(texts) == Counter([*CAMPUS.nodes, *(p for k in campus() for p in (k[1], k[3]))])
    p = CAMPUS.draw(str(tmp_path / "net.PNG"))
    assert isinstance(p, Picture) and p.path == str(tmp_path / "net.PNG")
    data = (tmp_path / "net.PNG").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == pytest.approx((12.94 * 110, 5.44 * 110), abs=1)
    assert capsys.readouterr() == ("", "")


def test_the_svg_is_the_same_byte_for_byte(tmp_path: Path) -> None:
    CAMPUS.draw(str(tmp_path / "a.svg"), "Site A")
    turned = made([(k[2], k[3], k[0], k[1]) for k in reversed(campus())])
    time.sleep(1.1)
    turned.draw(str(tmp_path / "b.svg"), "Site A")
    data = (tmp_path / "a.svg").read_bytes()
    assert data == (tmp_path / "b.svg").read_bytes()
    assert b"\r" not in data and b"dc:date" not in data
    if matplotlib.__version__ != "3.11.2":
        pytest.skip(f"the sum was made with matplotlib 3.11.2, not {matplotlib.__version__}")
    assert hashlib.sha256(data).hexdigest() == "ea2eee6c19af9b60b1d5c3599855814603401744a01c7b259deb7fe614e5102f"  # one sum for Windows and Linux


@pytest.mark.parametrize("name", ["cost$a$b", r"a$\frac$", "under_score", "up^link^2", "back\\slash", "a<b>&\"c'",
                                  "]]><script>", 'x" onload="', "-->", "Жук-é-Ω", "核心-sw1"])
def test_any_text_is_plain_text(name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = made([(name, name, "b1", "1")])
    root, texts, ids = svg(t, tmp_path, title=name)
    assert texts.count(name) == 3 and f"device-{name}" in ids
    plain, _, _ = svg(made([("a1", "1", "b1", "1")]), tmp_path, title="a1")
    assert Counter(e.tag for e in root.iter()) == Counter(e.tag for e in plain.iter())
    assert not any(k.lower().startswith("on") for e in root.iter() for k in e.keys())
    assert capsys.readouterr().err == ""
    t.draw(str(tmp_path / "t.png"), name)
    wrong = "核" in name
    assert ("signs of 1 text(s)" in capsys.readouterr().err) is wrong


def test_signs_that_cannot_be_printed_and_long_names(tmp_path: Path) -> None:
    long = "core-" + "x" * 55
    _, texts, ids = svg(made([("a\nb", "p\x1b", "c\td", "\ud800q")], nodes=["\ufffee", long]), tmp_path, title="x\ny")
    assert {"a b", "p ", "c d", " q", " e", "x y", long[:37] + "..."} == set(texts)
    assert "device-" + long in ids
    _, texts, ids = svg(made([], nodes=["a\tb", "a b"]), tmp_path)
    assert texts == ["a b", "a b"] and ids == ["device-a b"] * 2


def test_a_font_without_the_signs_is_said_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = made([("核心-sw1", "口1", "核心-sw2", "Gi1")])
    path = str(tmp_path / "t.png")
    t.draw(path, "网")
    assert capsys.readouterr().err == (f"draw(): the font of a .png lacks signs of 4 text(s) in {path}, the first '网'. "
                                       "They show as empty squares. An .svg keeps them.\n")


def test_title_legend_and_failed_devices(tmp_path: Path) -> None:
    t = made([("a1", "1", "b1", "1")], failed=["zz9", "zz9"])
    root, texts, ids = svg(t, tmp_path)
    assert ids == ["link-1", "device-a1", "device-b1", "device-zz9", "legend"] and texts[-1] == "not read"
    dashed = [e.get("id") for e in root.iter()
              if any("stroke-dasharray" in (p.get("style") or "") for p in e.findall("{*}path")) and e.get("id")]
    assert dashed == ["device-zz9", "legend"]
    high = size(root)[1]
    root, texts, _ = svg(made(t.links and campus()[:1], failed=[]), tmp_path)
    assert "not read" not in texts and "stroke-dasharray" not in (tmp_path / "t.svg").read_text(encoding="utf-8")
    assert size(svg(t, tmp_path, title="T")[0])[1] == pytest.approx(high + 0.4, abs=0.001)
    assert size(svg(made([], failed=["a1"]), tmp_path)[0]) == pytest.approx((1.5478, 1.14), abs=0.001)
    wide = size(svg(made([], nodes=["a1"]), tmp_path, title="W" * 72)[0])
    assert wide == pytest.approx((10.6, 1.24), abs=0.001)


def test_the_addresses_drawn(tmp_path: Path) -> None:
    def ips(*texts: str) -> tuple[IP, ...]:
        return tuple(IP(t) for t in texts)

    t = made([], nodes=["a1", "b1", "c1", "d1"], addresses={
        "a1": ips("fe80::1", "169.254.1.1", "127.0.0.1", "::1", "ff02::1", "0.0.0.0", "::", "2001:db8::7", "2001:db8::8"),
        "b1": ips("2001:db8::1", "192.0.2.1", "192.0.2.2"), "c1": ()})
    assert svg(t, tmp_path)[1] == ["a1", "b1", "c1", "d1"]
    assert svg(t, tmp_path, addresses=True)[1] == ["a1", "2001:db8::7", "b1", "192.0.2.1", "2001:db8::1", "c1", "d1"]


def test_large_networks_get_one_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = str(tmp_path / "t.svg")
    alone = [f"sw{i}" for i in range(201)]
    made([], nodes=alone[:200]).draw(path)
    assert capsys.readouterr().err == ""
    made([], nodes=alone).draw(path)
    assert re.fullmatch(re.escape(f"draw(): {path} holds 201 devices on ") + r"\d+ x \d+ inches\. "
                        r"Its names can be read on a screen with zoom, not on paper\.\n", capsys.readouterr().err)
    made(rule_p([(f"hop-rt{i:02}", f"hop-rt{i + 1:02}") for i in range(1, 60)])).draw(path)  # 45 inches high
    assert "holds 60 devices" in capsys.readouterr().err
    made([], nodes=["a1"]).draw(path, "W" * 450)  # the title does not count
    assert capsys.readouterr().err == ""


# --- the refusals ----------------------------------------------------------------------------

def test_the_refusals(tmp_path: Path) -> None:
    def said(kind: type[Exception], text: str, t: Topology, path: Path | str, top: object = None) -> None:
        with pytest.raises(kind) as e:
            t.draw(str(path), top=top)  # type: ignore[arg-type]
        assert type(e.value) is kind and str(e.value) == text

    empty, gone = Topology([], [], []), tmp_path / "no" / "x.svg"
    for bad in ("net.json", "net.jpg", "net", "", ".png", str(tmp_path / ".svg")):
        said(ValueError, f"'{bad}': a topology is drawn as .png or .svg. For .json, .csv or .dot use save.", empty, bad)
    said(ValueError, "draw: the topology holds no device. There is nothing to draw.", empty, gone, 5)
    sw = Device(name="core-sw1", ip=IP("192.0.2.1"))
    for top, shown in (("core-sw1", "'core-sw1'"), ([sw], repr(sw)), (["nobody", 7], "7"), (5, "5")):
        said(ValueError, 'draw: top takes a list of device names, such as ["core-sw1", "core-sw2"], not ' + shown + ".",
             CAMPUS, gone, top)
    said(ValueError, "draw: 'nobody' in top is not a device of this topology.", CAMPUS, gone, ["core-sw1", "nobody", "x"])
    said(ValueError, "draw: 'CORE-SW1' in top is not a device of this topology.", CAMPUS, gone, ["CORE-SW1"])
    said(FileNotFoundError, f"The folder of '{gone}' does not exist.", CAMPUS, gone, ["core-sw1"])
    (tmp_path / "x.png").mkdir()
    said(IsADirectoryError, f"'{tmp_path / 'x.png'}' is a folder, not a picture file.", CAMPUS, tmp_path / "x.png")
    assert [p.name for p in tmp_path.iterdir()] == ["x.png"]
    CAMPUS.draw(str(tmp_path / "a.svg"), top=["core-sw2"])
    CAMPUS.draw(str(tmp_path / "b.svg"), top=("core-sw2", "core-sw2"))  # type: ignore[arg-type]
    assert (tmp_path / "a.svg").read_bytes() == (tmp_path / "b.svg").read_bytes()


def test_no_matplotlib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "matplotlib", None)
    with pytest.raises(RuntimeError, match=r"^The package matplotlib is not installed\. Run bogo sync to install it\.$"):
        CAMPUS.draw(str(tmp_path / "x.svg"))
    assert not list(tmp_path.iterdir())


def test_a_stop_leaves_the_older_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from matplotlib.figure import Figure

    def stop(*a: object, **k: object) -> None:
        raise KeyboardInterrupt

    old = tmp_path / "x.png"
    old.write_bytes(b"old")
    monkeypatch.setitem(matplotlib.rcParams, "axes.facecolor", "yellow")
    with monkeypatch.context() as m:
        m.setattr(Figure, "savefig", stop)
        with pytest.raises(KeyboardInterrupt):
            CAMPUS.draw(str(old))
    assert old.read_bytes() == b"old" and matplotlib.rcParams["axes.facecolor"] == "yellow"
    assert not report._LOCK.locked()
    CAMPUS.draw(str(old))
    assert old.read_bytes()[:4] == b"\x89PNG"


# --- the process: settings, lock, threads ----------------------------------------------------

def test_the_settings_of_the_program_change_nothing_and_stay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    CAMPUS.draw(str(tmp_path / "a.svg"))
    own = {"savefig.bbox": "tight", "font.family": ["serif"], "svg.fonttype": "path", "text.usetex": True}
    for k, v in own.items():
        monkeypatch.setitem(matplotlib.rcParams, k, v)
    CAMPUS.draw(str(tmp_path / "b.svg"))
    assert (tmp_path / "a.svg").read_bytes() == (tmp_path / "b.svg").read_bytes()
    assert {k: matplotlib.rcParams[k] for k in own} == own


def test_ctrl_c_is_taken_while_it_waits(tmp_path: Path) -> None:
    freed: list[bool] = []

    def free() -> None:  # the stop never came: the drawing goes on, and the test fails instead of waiting for ever
        freed.append(True)
        report._LOCK.release()

    stop, guard, stopped = threading.Timer(0.5, _thread.interrupt_main), threading.Timer(10, free), False
    before = signal.signal(signal.SIGINT, signal.default_int_handler)  # a shell can start a suite with Ctrl+C ignored
    report._LOCK.acquire()
    begin = time.monotonic()
    try:
        guard.start()
        stop.start()
        CAMPUS.draw(str(tmp_path / "x.svg"))
    except KeyboardInterrupt:
        stopped = True
    finally:
        took = time.monotonic() - begin
        guard.cancel()
        guard.join()
        if not freed:
            report._LOCK.release()
        signal.signal(signal.SIGINT, before)
    assert stopped and not freed, "the stop did not reach the drawing that waits for the lock"
    assert took < 3
    assert not list(tmp_path.iterdir()) and not report._LOCK.locked()


def test_drawings_and_charts_at_the_same_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(matplotlib.rcParams, "axes.facecolor", "#ffee00")
    points = [{"x": 1, "y": 2}, {"x": 2, "y": 5}]
    chart(points, "x", "y", str(tmp_path / "alone.png"))
    CAMPUS.draw(str(tmp_path / "alone.svg"))
    wrong: list[BaseException] = []

    def go(i: int) -> None:
        try:
            if i % 2:
                chart(points, "x", "y", str(tmp_path / f"{i}.png"))
            else:
                CAMPUS.draw(str(tmp_path / f"{i}.svg"))
        except BaseException as e:
            wrong.append(e)

    turns = [threading.Thread(target=go, args=(i,)) for i in range(12)]
    for t in turns:
        t.start()
    for t in turns:
        t.join()
    assert wrong == []
    for i in range(12):
        end = "png" if i % 2 else "svg"
        assert (tmp_path / f"{i}.{end}").read_bytes() == (tmp_path / f"alone.{end}").read_bytes()


def test_what_is_loaded(tmp_path: Path) -> None:
    program = ("import sys, bogolang.prelude\nfrom bogolang.topology import Topology, topology\ntopology([])\n"
               "print(any(m.startswith('matplotlib') for m in sys.modules))\n"
               "Topology(['a1'], [], []).draw(sys.argv[1])\nprint('matplotlib.pyplot' in sys.modules)")
    r = subprocess.run([sys.executable, "-c", program, str(tmp_path / "x.svg")], capture_output=True, text=True, timeout=120)
    assert r.stdout.split() == ["False", "False"], r.stderr


# --- reports ---------------------------------------------------------------------------------

def test_a_drawing_in_a_report(tmp_path: Path) -> None:
    pics = {k: CAMPUS.draw(str(tmp_path / f"net.{k}")) for k in ("png", "svg", "SVG")}
    page, word = tmp_path / "t.html", tmp_path / "t.docx"
    page.write_text("{a}\n{b}\n", encoding="utf-8")
    report.report(str(page), str(tmp_path / "r.html"), a=pics["png"], b=pics["svg"])
    text = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "data:image/png;base64," in text
    assert "data:image/svg+xml;base64," + base64.b64encode((tmp_path / "net.svg").read_bytes()).decode() in text
    d = docx.Document()
    d.add_paragraph("{a}")
    d.save(str(word))
    out = tmp_path / "r.docx"
    report.report(str(word), str(out), a=pics["png"])
    old = out.read_bytes()
    for kind, target in (("svg", out), ("SVG", out), ("svg", tmp_path / "r.pdf")):
        with pytest.raises(ValueError) as e:
            report.report(str(word), str(target), a=pics[kind])
        assert str(e.value) == (f"The picture {pics[kind].path} is an .svg file, and a Word report cannot hold one. "
                                "Draw it as .png.")
    assert out.read_bytes() == old and not (tmp_path / "r.pdf").exists()
    with pytest.raises(FileNotFoundError, match="The template"):  # the errors of before come first
        report.report(str(tmp_path / "no.docx"), str(out), a=pics["svg"])


# --- Topology.addresses ----------------------------------------------------------------------

@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def answers(folder: Path, name: str, c: str = CDP_OFF, ll: str = LLDP_OFF) -> None:
    _write(folder, name, "show cdp neighbors detail", c)
    _write(folder, name, "show lldp neighbors detail", ll)


def test_the_addresses_of_topology(replay: Path, tmp_path: Path) -> None:
    answers(replay, "sw10", cdp_out(cdp("SW3.example.net", "Gi1/0/1", "GigabitEthernet1/0/1", "198.51.100.3"),
                                    cdp("AP-1", "Gi1/0/2", "GigabitEthernet0")))
    answers(replay, "sw2", cdp_out(cdp("sw3", "Gi1/0/1", "GigabitEthernet1/0/2", "203.0.113.3")),
            lldp_out(lldp("sw3", "Gi1/0/1", "Gi1/0/2", "192.0.2.3"), lldp("sw10", "Gi1/0/9", "Gi1/0/9", "192.0.2.10")))
    devices = [Device(name=n, ip=IP(ip), platform="ios")  # sw3 has no saved answer: it fails
               for n, ip in (("sw10", "2001:db8::10"), ("sw2", "192.0.2.2"), ("sw3", "192.0.2.3"))]
    t = topology(devices)
    want = {"AP-1": (), "sw10": (IP("2001:db8::10"), IP("192.0.2.10")), "sw2": (IP("192.0.2.2"),),
            "sw3": (IP("192.0.2.3"), IP("203.0.113.3"), IP("198.51.100.3"))}  # sw2 speaks before sw10
    assert t.addresses == want and list(t.addresses) == t.nodes
    assert topology(devices[::-1], parallel=1).addresses == want
    assert {e.command for e in device.record()} == {"show cdp neighbors detail", "show lldp neighbors detail"}
    bare = Topology(t.nodes, t.links, t.failed)
    for end in ("json", "csv", "dot"):
        t.save(str(tmp_path / f"a.{end}"))
        bare.save(str(tmp_path / f"b.{end}"))
        assert (tmp_path / f"a.{end}").read_bytes() == (tmp_path / f"b.{end}").read_bytes()
    assert repr(t) == repr(bare)
    assert "device-sw3" in svg(t, tmp_path, addresses=True)[2]


def test_two_devices_with_one_short_name(replay: Path, tmp_path: Path) -> None:
    answers(replay, "SW1.example.net", cdp_out(cdp("r1", "Gi1/0/1", "GigabitEthernet0/1", "192.0.2.9")))
    pair = [Device(name="sw1", ip=IP("192.0.2.1"), platform="ios"),
            Device(name="SW1.example.net", ip=IP("192.0.2.2"), platform="ios")]
    t = topology(pair)
    for x in (t, topology(pair[::-1])):  # two addresses: two devices (91.28 TN-4)
        assert x.nodes == ["SW1.example.net", "r1", "sw1"]
        assert x.addresses == {"SW1.example.net": (IP("192.0.2.2"),), "r1": (IP("192.0.2.9"),), "sw1": (IP("192.0.2.1"),)}
    assert {"device-sw1", "device-SW1.example.net", "device-r1", "legend"} <= set(svg(t, tmp_path)[2])


def test_two_entries_of_one_device(replay: Path, tmp_path: Path) -> None:
    answers(replay, "SW1.example.net", cdp_out(cdp("r1", "Gi1/0/1", "GigabitEthernet0/1", "192.0.2.9")))
    pair = [Device(name=n, ip=IP("192.0.2.1"), platform="ios") for n in ("sw1", "SW1.example.net")]
    for order in (pair, pair[::-1]):  # one address: one device, in the spelling of the last (6-52)
        t = topology(order)
        assert t.nodes == sorted([order[1].name, "r1"])
        assert t.addresses == {order[1].name: (IP("192.0.2.1"),), "r1": (IP("192.0.2.9"),)}
        assert {"device-sw1", "device-SW1.example.net", "device-r1", "legend"} <= set(svg(t, tmp_path)[2])


def test_the_field_is_its_own(tmp_path: Path) -> None:
    a, b = Topology(["a1"], [], []), Topology(["a1"], [], [])
    a.addresses["a1"] = (IP("192.0.2.1"),)
    assert b.addresses == {}
    for c in (copy.deepcopy(a), pickle.loads(pickle.dumps(a))):
        assert c.__dict__ == a.__dict__ and c.addresses is not a.addresses
    assert copy.copy(a).__dict__ == a.__dict__
    old = Topology.__new__(Topology)
    old.__dict__.update(nodes=["a1"], links=[], failed=[])  # as 0.3.0 made it
    one, two = pickle.loads(pickle.dumps(old)), pickle.loads(pickle.dumps(old))
    assert one.addresses == {} and one.addresses is not two.addresses
    one.draw(str(tmp_path / "x.svg"), addresses=True)


class _Bare(Topology):
    def __init__(self) -> None:  # never calls that of Topology
        self.nodes, self.links, self.failed = ["a1"], [], []


class _Own(_Bare):
    def addresses(self) -> list[str]:  # type: ignore[override]
        return []


class _Slots(Topology):
    __slots__ = ("site",)


def test_classes_of_the_program(tmp_path: Path) -> None:
    assert svg(_Bare(), tmp_path, addresses=True)[1] == ["a1"] == svg(_Own(), tmp_path, addresses=True)[1]
    s = _Slots(["a1"], [], [])
    s.site = "north"
    assert pickle.loads(pickle.dumps(s)).site == copy.copy(s).site == "north"

    class Fixed(Topology):
        addresses = property(lambda self: {})  # type: ignore[assignment]

    with pytest.raises(AttributeError):
        Fixed(["a1"], [], [])


# --- in a program ----------------------------------------------------------------------------

def test_the_check_and_a_run(tmp_path: Path) -> None:
    body = """\
        t: Topology = Topology(["core-sw1", "sw2"], [Link("core-sw1", "Gi1", "sw2", "Gi2")], [])
        p: Picture = t.draw("net.svg", title="Site A", addresses=True, top=["core-sw1"])
        known: dict[str, tuple[IP, ...]] = t.addresses
        print(p.path, known)
    """
    good = in_main(body)
    assert make_build(tmp_path / "check", {"main.bogo": good}).diags == []
    bad = make_build(tmp_path / "bad", {"main.bogo": in_main(body.replace('top=["core-sw1"]', 'top="core-sw1"')
                                                             .replace("dict[str, tuple[IP, ...]]", "list[str]"))})
    assert where(bad) == {("main.bogo", 6), ("main.bogo", 7)}
    (tmp_path / "main.bogo").write_text(good, encoding="utf-8")
    (tmp_path / "saved").mkdir()
    r = subprocess.run([sys.executable, "-m", "bogolang", "run", "--replay", "saved", "--dry", "--record", "main.bogo"],
                       cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0 and "net.svg {}" in r.stdout, r.stderr
    assert (tmp_path / "net.svg").is_file() and "draw" not in r.stdout + r.stderr


def test_drawing_module_is_named_for_the_packer() -> None:
    """matplotlib finds its SVG part by a name made at run time; a packed program needs it by name."""
    assert "from matplotlib.backends.backend_svg import" in Path(drawing.__file__).read_text(encoding="utf-8")
