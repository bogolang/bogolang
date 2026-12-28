"""Independent tests of the drawing of a topology, first file: the layout (DESIGN.md 91.26, step 6e).

Written from the words of the contract, before the code existed. Each test names its case (TX...).
The places come from `bogolang.drawing._layout(nodes, links, lines, ports, top)`, the private function
that section 4 of the contract names and lets a tester call. The expected numbers are those of section 5,
written here as data. "Sound" is worked out by `sound()` below, from the five points of section 8.
Nothing is contacted and no picture is made here: see test_topology_draw_picture_independent.py.
"""
from __future__ import annotations

import math
import os
import random
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from typing import Any

import pytest

from conftest import PROJECT
from bogolang.topology import Link

Net = tuple[list[str], list[Link]]  # nodes, links
Rect = tuple[float, float, float, float]  # middle x, middle y, width, height
T40 = "x" * 40
TEN = "TenGigabitEthernet1/0/"


def lay(net: Net, top: list[str] | None = None, lines: dict[str, tuple[str, ...]] | None = None,
        ports: bool = True) -> Any:
    from bogolang.drawing import _layout  # late: without it each test fails by itself

    return _layout(net[0], net[1], lines or {}, ports, top)


# ================================================================ the networks of section 5


def pairs(text: str) -> list[tuple[str, str]]:
    return [(p.split("-")[0], p.split("-")[1]) for p in text.split()]


def nth(ends: Iterable[tuple[str, str]], prefix: str = "") -> list[Link]:
    """The n-th link end of a device, in the order of the list, has the port `prefix` and n."""
    count: Counter[str] = Counter()
    links = []
    for a, b in ends:
        count[a] += 1
        x = count[a]
        count[b] += 1
        links.append(Link(a, f"{prefix}{x}", b, f"{prefix}{count[b]}"))
    return links


def rule_p(ends: Iterable[tuple[str, str]]) -> list[Link]:
    return [Link(a, f"Gi0/{i}", b, f"Gi0/{i + 20}") for i, (a, b) in enumerate(ends, 1)]


def named(links: Iterable[Link], *alone: str) -> Net:
    """The network as topology() gives it: every name in the nodes."""
    links = list(links)
    return sorted({n for k in links for n in (k.a, k.b)} | set(alone)), links


def bare(text: str, *alone: str) -> Net:
    return named([Link(a, "", b, "") for a, b in pairs(text)], *alone)


def _campus(pre: str = "") -> list[Link]:
    links = [("core-sw1", "Te1/1/1", "core-sw2", "Te1/1/1"), ("core-sw1", "Te1/1/2", "core-sw2", "Te1/1/2")]
    links += [(f"dist-sw{p}a", "Te1/0/48", f"dist-sw{p}b", "Te1/0/48") for p in range(1, 5)]
    for n, d in enumerate([f"dist-sw{p}{x}" for p in range(1, 5) for x in "ab"], 1):
        links += [("core-sw1", f"Te1/0/{n}", d, "Te1/0/1"), ("core-sw2", f"Te1/0/{n}", d, "Te1/0/2")]
    for p in range(1, 5):
        links += [(f"dist-sw{p}a", f"Gi1/0/{i}", f"access-sw{p}{i}", "Gi1/0/49") for i in range(1, 6)]
        links.append((f"dist-sw{p}b", "Gi1/0/1", f"access-sw{p}1", "Gi1/0/50"))
    return [Link(pre + a, x, pre + b, y) for a, x, b, y in links]


def _big(n: int) -> Net:
    q = n // 9
    m = n - 2 - q
    ends = [("c1", "c2")] + [(c, f"d{i}") for i in range(1, q + 1) for c in ("c1", "c2")]
    for i in range(1, m + 1):
        ends.append((f"d{(i - 1) % q + 1}", f"x{i}"))
        if i % 2:
            ends.append((f"d{i % q + 1}", f"x{i}"))
    return named(nth(ends + [(f"x{i}", f"x{i + 1}") for i in range(1, m, 30)], "Gi1/0/"))


def _far(n: int, k: int) -> Net:
    ds = [f"d{i}" for i in range(1, n + 1)]
    return named(nth([("c1", "c2"), *[("c1", d) for d in ds], *[("c2", d) for d in ds],
                      *[("c1", f"d{n}")] * (k - 1), *[(d, "x" + d[1:]) for d in ds]]))


def _wide(k: int) -> Net:
    return named(nth([("hub-sw1", f"acc-sw{i}") for i in range(1, 31) for _ in range(k)], "Gi1/0/"))


def _ring(n: int) -> Net:
    return named(rule_p((f"ring-rt{i}", f"ring-rt{i % n + 1}") for i in range(1, n + 1)))


def ring_parallel(n: int) -> Net:
    return named(nth([(f"r{i}", f"r{i % n + 1}") for i in range(1, n + 1) for _ in range(1 + i % 3)], "Gi1/0/"))


def _hub(n: int, closed: bool = False) -> Net:
    ends = [("hub-sw1", f"spoke-rt{i}") for i in range(1, n + 1)]
    return named(rule_p(ends + [(f"spoke-rt{i}", f"spoke-rt{i % n + 1}") for i in range(1, n + 1) if closed]))


def _tree() -> Net:
    low = {1: 4, 2: 1, 3: 2}
    links = [Link("root-rt1", f"Gi0/{i}", f"mid-sw{i}", "Gi0/24") for i in low]
    for i, count in low.items():
        for j in range(1, count + 1):
            links.append(Link(f"mid-sw{i}", f"Gi0/{j}", f"low-sw{i}{j}", "Gi0/24"))
            links += [Link(f"low-sw{i}{j}", f"Gi0/{m}", f"end-sw{i}{j}{m}", "Gi0/24") for m in range(1, i * j % 4 + 1)]
    return named(links)


WANS = ["a-wan-rt1", "b-wan-rt1"]
CORES4 = ["a-core-sw1", "a-core-sw2", "b-core-sw1", "b-core-sw2"]
CAMPUS = named(_campus())
TWO = named([*_campus("a-"), *_campus("b-"),
             *[Link(f"{s}-core-sw{i}", "Te1/0/24", f"{s}-wan-rt1", f"Gi0/0/{i - 1}") for s in "ab" for i in (1, 2)],
             Link("a-wan-rt1", "Gi0/0/2", "b-wan-rt1", "Gi0/0/2")])
MESH6 = named(rule_p((f"pe-rt{i}", f"pe-rt{j}") for i in range(1, 7) for j in range(i + 1, 7)))
CHAIN10 = named(rule_p((f"hop-rt{i:02}", f"hop-rt{i + 1:02}") for i in range(1, 10)))
SIXTEEN = named([Link("core-sw1", f"Te1/1/{n}", "core-sw2", f"Te1/1/{n}") for n in range(1, 17)])
LOW4 = named(rule_p([("hub-sw1", "left-sw1"), ("hub-sw1", "right-sw1"), *[("left-sw1", "low-sw1")] * 4,
                     ("right-sw1", "low-sw2")]))

S: dict[str, Net] = {
    "S1": (["a1"], []),
    "S2": named([Link("a1", "Gi1", "b1", "Gi2")]),
    "S3": named([Link("a1", "Gi1", "b1", "Gi2"), Link("b1", "Gi3", "c1", "Gi4")]),
    "S4": named([Link("h1", "1", s, "1") for s in ("s1", "s2", "s3")]),
    "S5": named(nth(pairs("a1-b1 b1-c1 c1-d1 d1-a1"))),
    "S6": named([Link("a1", p, "b1", p) for p in ("Te1/1/2", "Te1/1/10")]),
    "S7": named([Link("a1", "1", "a1", "2")]),
    "S8": (["r1", "r2", "r10"], []),
    "S9": ([f"r{i}" for i in range(1, 8)], []),
    "S10": bare("h1-s1 h1-s2 h1-s3 s1-s3"),
    "S11": bare("a1-b1 c1-d1 d1-e1", "x9"),
    "S12": named([Link("h1", str(i), f"s{i}", "1") for i in range(1, 31)]),
    "S13": named([Link("a1", "1", "b1", "1")]),
    "S14": named(nth(pairs("c1-c2 c1-d2 c1-d3 c1-d4 c2-d2 c2-d3 c2-d4 c1-r1"))),
    "S15": named(nth((a, b) for a in ("s1", "s2") for b in ("l1", "l2", "l3"))),
    "S16": named(nth(pairs("c1-c2 c1-d1 c1-d2 c2-d1 c2-d2 d1-d2 x1-d1 x1-d2"))),
    "S17": named(nth(pairs("c1-c2 c1-d1 c1-d2 c2-d1 c2-d2 x1-d1 x2-d1 x3-d1"))),
    "S18": named(nth((f"s{i}", f"l{j}") for i in range(1, 5) for j in range(1, 5))),
    "S20": _ring(8),
    "S21": named(nth(pairs("a1-b1 b1-c1 c1-d1 d1-e1"))),
    "S22": named(nth(pairs("h2-p1 h10-p2 p1-q1 p2-q1"))),
    "S23": named(nth(pairs("a1-b1 b1-c1 d1-e1 e1-f1")), "x9"),
    "S24": named(nth(pairs("h1-y1 h2-x1 y1-z1 x1-z1"))),
    "S26": named(nth(pairs("a1-c1 a1-d1 a1-e1 b1-c1 c1-e1 d1-e1"))),
    "S27": named(nth(pairs("a1-d1 a1-f1 b1-e1 b1-f1 c1-d1 c1-e1 d1-e1"))),
    "S28": named(nth(pairs("a1-d1 a1-f1 b1-c1 b1-d1 b1-e1 b1-f1"))),
    "S29": named(nth(pairs("c1-c2 c1-d1 c1-d2 c2-d1 c2-d2 d1-d2") + [(d, f"x{i}") for d in ("d1", "d2") for i in range(1, 5)])),
    "S30": named(nth(pairs("h1-s1 h1-s2") + [("s1", "s2")] * 9 + pairs("s1-u1 u1-u1 u1-v1"))),
    "S31": named(nth([("h1", f"e{i}") for i in range(1, 41)] + [(f"e{i}", f"e{i + 1}") for i in range(1, 40)])),
    "S32": named(nth([("c1", "c2")] + [(f"x{i}", c) for i in range(1, 25) for c in ("c1", "c1", "c2", "c2")])),
    "S33": _far(8, 5),
    "S34": named([Link("h1", f"{TEN}{n}", f"s{n}", f"{TEN}1") for n in range(1, 31)]),
    "S35": named([Link("a1", "1", "a1", "2"), Link("a1", "3", "a1", "4")]),
    "S36": named(nth(pairs("a1-b1 b1-c1 c1-a1"), TEN)),
    "S37": named([*[Link("core-main1", str(n), "core-main2", str(n)) for n in range(1, 8)],
                  Link("core-main2", "8", "core-main3", "1"), Link("core-main1", "8", "core-main3", "2")]),
}
# the networks of TX20 to TX28, by the case that names them
N: dict[str, Net] = {
    "TX20 campus": CAMPUS, "TX21 ring 8": _ring(8), "TX22 hub 12": _hub(12), "TX22 hub 100": _hub(100),
    "TX23 mesh 6": MESH6, "TX24 two sites": TWO, "TX25 chain 10": CHAIN10, "TX26 tree": _tree(),
    "TX27 16 links": SIXTEEN, "TX27 low": LOW4, "TX28 big 60": _big(60), "TX28 big 250": _big(250),
}
LINES13 = {"a1": ("192.0.2.1", "2001:db8::1")}
TO18 = [f"S{i}" for i in range(1, 19)]
TO37 = [f"S{i}" for i in range(26, 38)]

Places = dict[str, tuple[float, ...]]


def row(y: float, **xs: float) -> Places:
    return {name: (x, y) for name, x in xs.items()}


def steps(prefix: str, first: int, last: int, x: float, step: float, y: float) -> Places:
    return {f"{prefix}{i}": (round(x + step * (i - first), 4), y) for i in range(first, last + 1)}


FIVE = ["c1", "c2", "d1", "d2", "x1"]
# (shape, top, page, places: x, y and sometimes width, height), the tables of section 5
FIRST: list[tuple[str, list[str] | None, tuple[float, float], Places]] = [
    ("S1", None, (.8844, .84), row(.42, a1=.4422)),
    ("S2", None, (2.5189, .84), row(.42, a1=.4422, b1=2.0767)),
    ("S3", None, (1.4689, 2.38), row(.42, b1=.7344) | row(1.96, a1=.4422, c1=1.0267)),
    ("S4", None, (2.0533, 2.38), row(.42, h1=1.0267) | row(1.96, s1=.4422, s2=1.0267, s3=1.6111)),
    ("S5", None, (3.8844, 3.84), dict(a1=(1.9422, .42), b1=(3.4422, 1.92), c1=(1.9422, 3.42), d1=(.4422, 1.92))),
    ("S6", None, (2.5189, .84), row(.42, a1=.4422, b1=2.0767)),
    ("S7", None, (1.1689, 1.1625), dict(a1=(.5844, .7425, .48, .24))),
    ("S8", None, (2.4089, .84), row(.42, r1=.4422, r2=1.1889, r10=1.9356)),
    ("S9", None, (4.3067, 1.38), steps("r", 1, 6, .4422, .68444, .42) | row(.96, r7=.4422)),
    ("S10", None, (2.0533, 2.68), row(.42, h1=1.0267) | row(2.26, s1=.4422, s2=1.0267, s3=1.6111)),
    ("S11", None, (2.5189, 4.46), row(.42, d1=.7344) | row(1.96, c1=.4422, e1=1.0267) | row(3.0, a1=.4422, b1=2.0767)
     | row(4.04, x9=.4422)),
    ("S12", None, (11.2861, 4.28), dict(h1=(5.6007, .42), s1=(1.9772, 1.96), s2=(1.9772, 2.34), s3=(1.9772, 2.72),
                                        s30=(10.8128, 3.86))),
    ("S13", None, (2.8833, 1.04), dict(a1=(.6244, .52, .6489, .44), b1=(2.4411, .52, .2844, .44))),
]
WITH_TOP: list[tuple[str, list[str] | None, tuple[float, float], Places]] = [
    ("S16", None, (5.7878, 2.73), row(.77, c1=.4422, c2=2.0767, d1=3.7111, d2=5.3456) | row(2.31, x1=4.5283)),
    ("S16", ["c1", "c2"], (2.5189, 3.92), row(.42, c1=.4422, c2=2.0767) | row(1.96, d1=.4422, d2=2.0767)
     | row(3.5, x1=1.2594)),
    ("S16", FIVE, (7.4222, 1.19), row(.77, c1=.4422, c2=2.0767, d1=3.7111, d2=5.3456, x1=6.98)),
    ("S17", None, (4.2722, 3.92), row(.42, d1=2.4511) | row(1.96, c1=.4422, c2=2.0767, x1=2.6611, x2=3.2456, x3=3.83)
     | row(3.5, d2=1.2594)),
    ("S17", ["c1", "c2"], (2.5783, 3.92), row(.42, c1=.5017, c2=2.1361) | row(1.96, d1=1.0267, d2=1.6111)
     | row(3.5, x1=.4422, x2=1.0267, x3=1.6111)),
    ("S18", ["s1", "s2", "s3", "s4"], (2.6378, 2.38), row(.42, s1=.4422, s2=1.0267, s3=1.6111, s4=2.1956)
     | row(1.96, l1=.4422, l2=1.0267, l3=1.6111, l4=2.1956)),
    ("S5", ["c1"], (1.4689, 3.92), row(.42, c1=.7344) | row(1.96, b1=.4422, d1=1.0267) | row(3.5, a1=.7344)),
    ("S20", ["ring-rt3"], (2.2156, 7.0), {
        "ring-rt3": (1.1078, .42), "ring-rt2": (.6289, 1.96), "ring-rt1": (.6289, 3.5), "ring-rt8": (.6289, 5.04),
        "ring-rt4": (1.5867, 1.96), "ring-rt5": (1.5867, 3.5), "ring-rt6": (1.5867, 5.04), "ring-rt7": (1.1078, 6.58)}),
    ("S21", ["a1", "e1"], (1.4689, 3.92), row(.42, a1=.4422, e1=1.0267) | row(1.96, b1=.4422, d1=1.0267)
     | row(3.5, c1=.7344)),
    ("S22", ["h10", "h2"], (1.5311, 3.92), row(.42, h2=.4422, h10=1.0578) | row(1.96, p1=.4578, p2=1.0422)
     | row(3.5, q1=.75)),
    ("S23", ["a1"], (2.5533, 4.96), row(.42, a1=.4422, e1=1.8189) | row(1.96, b1=.4422, d1=1.5267, f1=2.1111)
     | row(3.5, c1=.4422) | row(4.54, x9=.4422)),
    ("S24", ["h2", "h1"], (1.4689, 3.92), row(.42, h1=.4422, h2=1.0267) | row(1.96, y1=.4422, x1=1.0267)
     | row(3.5, z1=.7344)),
]
MORE: list[tuple[str, list[str] | None, tuple[float, float], Places]] = [
    ("S26", None, (4.1533, 2.68), row(.72, c1=.4422, a1=2.0767, e1=3.7111) | row(2.26, b1=.4422, d1=2.8939)),
    ("S27", None, (2.5189, 3.92), row(.42, d1=.4422, e1=2.0767) | row(1.96, a1=.675, c1=1.2594, b1=1.8439)
     | row(3.5, f1=1.2594)),
    ("S28", None, (2.6378, 2.38), row(.42, a1=.7344, b1=1.3189) | row(1.96, d1=.4422, f1=1.0267, c1=1.6111, e1=2.1956)),
    ("S29", None, (4.8567, 2.38), row(.42, d1=1.9611, d2=3.5956)
     | row(1.96, c1=.4422, c2=2.0767, x1=2.6611, x2=3.2456, x3=3.83, x4=4.4144)),
    ("S29", ["c1", "c2"], (2.6378, 3.92), row(.42, c1=.5017, c2=2.1361) | row(1.96, d1=.5017, d2=2.1361)
     | row(3.5, x1=.4422, x2=1.0267, x3=1.6111, x4=2.1956)),
    ("S30", ["h1"], (2.6611, 6.62), dict(h1=(1.4017, .42), s1=(.5844, 2.4), s2=(2.2189, 2.4), u1=(.5844, 4.66, .48, .24),
                                         v1=(.5844, 6.2))),
    ("S31", None, (66.5567, 5.08), dict(h1=(33.0613, .42), e1=(.4422, 4.66), e40=(66.0833, 4.66))),
    ("S32", None, (14.1094, 4.9375), dict(c1=(6.1967, .42), c2=(7.8311, .42), x1=(3.2372, 2.0125, .2844, .345),
                                          x2=(3.2372, 2.4975), x7=(6.6517, 2.0125), x24=(13.6361, 4.4375))),
    ("S33", None, (4.9756, 3.92), row(.42, c1=1.6706, c2=3.305) | steps("d", 1, 8, .4422, .58444, 1.96)),
    ("S34", None, (14.2139, 5.04), dict(h1=(6.7514, .42), s1=(3.265, 1.96), s30=(13.7406, 3.86))),
    ("S35", None, (1.3289, 1.4025), dict(a1=(.6644, .9825, .64, .24))),
    ("S36", None, (4.0375, 3.1889), dict(a1=(2.0188, .42), b1=(3.3749, 2.7689), c1=(.6627, 2.7689))),
    ("S37", None, (4.0153, 3.09), {"core-main1": (2.0076, .42), "core-main2": (3.3067, 2.67), "core-main3": (.7086, 2.67)}),
]


# ================================================================ the checker, from the five points of section 8


def over(a: Any, b: Any) -> bool:
    """The rectangles overlap by more than 0.000001 both ways ("touches", 6-34)."""
    return bool((a[2] + b[2]) / 2 - abs(a[0] - b[0]) > 1e-6 and (a[3] + b[3]) / 2 - abs(a[1] - b[1]) > 1e-6)


def crosses(p: Any, q: Any, box: Any, less: float = .001) -> bool:
    """The piece from p to q has a point inside the box, made smaller by `less` on each side."""
    t0, t1 = 0.0, 1.0
    for i in (0, 1):
        lo, hi = box[i] - box[i + 2] / 2 + less, box[i] + box[i + 2] / 2 - less
        d = q[i] - p[i]
        if d == 0:
            if not lo < p[i] < hi:
                return False
        else:
            a, b = sorted(((lo - p[i]) / d, (hi - p[i]) / d))
            t0, t1 = max(t0, a), min(t1, b)
    return t0 < t1


def sound(r: Any) -> list[str]:
    bad = []
    boxes: dict[str, Rect] = r.boxes
    names = list(boxes)
    for i, a in enumerate(names):  # 1
        bad += [f"box {a} on box {b}" for b in names[i + 1:] if over(boxes[a], boxes[b])]
    seen = set()
    assert len(r.links) == len(r.paths)
    for link, path in zip(r.links, r.paths):
        for (x, y), d in ((path[0], link[0]), (path[-1], link[2])):  # 2
            u, v = abs(x - boxes[d][0]) - boxes[d][2] / 2, abs(y - boxes[d][1]) - boxes[d][3] / 2
            if not (u < .001 and v < .001 and max(u, v) > -.001):
                bad.append(f"{link}: an end is not on the edge of {d}: {u:.4f} {v:.4f}")
        x0, x1 = min(p[0] for p in path), max(p[0] for p in path)
        y0, y1 = min(p[1] for p in path), max(p[1] for p in path)
        for d, b in boxes.items():  # 3
            if b[0] + b[2] / 2 < x0 or b[0] - b[2] / 2 > x1 or b[1] + b[3] / 2 < y0 or b[1] - b[3] / 2 > y1:
                continue
            if any(crosses(p, q, b) for p, q in zip(path, path[1:])):
                bad.append(f"{link}: its line passes through {d}")
        key = tuple((round(x, 3), round(y, 3)) for x, y in path)  # 4
        if key in seen or key[::-1] in seen:
            bad.append(f"{link}: the line of another link")
        seen.add(key)
        if x0 < 0 or y0 < 0 or x1 > r.width or y1 > r.height:  # 5
            bad.append(f"{link}: off the page")
    for q in [*boxes.values(), *r.ports]:
        if q[0] < q[2] / 2 - 2e-6 or q[1] < q[3] / 2 - 2e-6 or q[0] + q[2] / 2 > r.width + 2e-6 or q[1] + q[3] / 2 > r.height + 2e-6:
            bad.append(f"{q}: off the page")
    return bad


def touching(r: Any) -> list[str]:
    """The port names that touch another port name or a box."""
    bad = [f"{a[4:]} on {b[4:]}" for i, a in enumerate(r.ports) for b in r.ports[i + 1:] if over(a, b)]
    return bad + [f"{a[4:]} on the box {d}" for a in r.ports for d, b in r.boxes.items() if over(a, b)]


def rows(r: Any, *names: str) -> list[list[str]]:
    """The names (default: all) by the y of their boxes, from the top, each row from left to right."""
    ys: dict[float, list[str]] = {}
    for d in names or tuple(r.boxes):
        ys.setdefault(round(r.boxes[d][1], 3), []).append(d)
    return [sorted(ys[y], key=lambda d: r.boxes[d][0]) for y in sorted(ys)]


def is_circle(r: Any, names: Iterable[str]) -> bool:
    ps = [r.boxes[d][:2] for d in names]
    c = [math.fsum(p[i] for p in ps) / len(ps) for i in (0, 1)]
    ds = [math.dist(c, p) for p in ps]
    return max(ds) - min(ds) < .001 and min(ds) > 1


def near(got: Any, want: Any) -> bool:
    return len(got) >= len(want) and all(abs(g - w) <= .001 for g, w in zip(got, want))


def same_places(r: Any, page: tuple[float, float], places: Places) -> None:
    bad = {d: (r.boxes.get(d), want) for d, want in places.items() if d not in r.boxes or not near(r.boxes[d], want)}
    assert not bad
    assert near((r.width, r.height), page), (r.width, r.height)


def number(r: Any, a: str, b: str, nth_: int = 0) -> int:
    """The number, from 1, of a link between a and b: the first, or the nth_ after it."""
    return [i for i, k in enumerate(r.links, 1) if {k[0], k[2]} == {a, b}][nth_]


def port(r: Any, text: str, link: int, which: int = 0) -> tuple[float, float]:
    x, y = [p for p in r.ports if p[4] == text and p[5] == link][which][:2]
    return x, y


def middle(path: Any) -> tuple[float, float]:
    if len(path) == 17:
        return path[8][0], path[8][1]
    assert len(path) == 2  # by 0: the straight line, with two points
    return (path[0][0] + path[1][0]) / 2, (path[0][1] + path[1][1]) / 2


def shuffled(net: Net, rng: random.Random) -> Net:
    nodes, links = list(net[0]), list(net[1])
    rng.shuffle(nodes)
    rng.shuffle(links)
    turn = set(rng.sample(range(len(links)), len(links) // 2)) if len(links) > 1 else {0}
    return nodes, [Link(k.b, k.b_port, k.a, k.a_port) if i in turn else k for i, k in enumerate(links)]


def width(text: str, points: float) -> float:
    """The width of a text by 6-25."""
    ones = sum(c in "MWmw@%" or not " " <= c <= "~" for c in text)
    caps = sum(("A" <= c <= "Z" and c not in "MW") or c in "#&+<=>^~" for c in text)
    return (ones + .84 * caps + .64 * (len(text) - ones - caps)) * points / 72


# ================================================================ TX16, TX93, TX114: the numbers


def _id(v: object) -> str | None:
    return "auto" if v is None else "+".join(v) if isinstance(v, list) else v if isinstance(v, str) else ""


@pytest.mark.parametrize("shape,top,page,places", FIRST, ids=_id)
def test_TX16_first_shapes(shape: str, top: list[str] | None, page: tuple[float, float], places: Places) -> None:
    same_places(lay(S[shape], top, LINES13 if shape == "S13" else None), page, places)


def test_TX16_S2_line_and_ports() -> None:
    r = lay(S["S2"])
    assert near(r.paths[0][0], (.5844, .42)) and near(r.paths[0][-1], (1.9344, .42))
    assert abs(port(r, "Gi1", 1)[0] - .7844) <= .001 and abs(port(r, "Gi2", 1)[0] - 1.7344) <= .001


def test_TX16_S3_ports() -> None:
    r = lay(S["S3"])
    for text, link, want in (("Gi1", 1, (.4861, 1.6449)), ("Gi2", 1, (.6665, .8425)), ("Gi3", 2, (.8266, .9498)),
                             ("Gi4", 2, (.9828, 1.6449))):
        assert near(port(r, text, link), want), (text, port(r, text, link))


def test_TX16_S5_radius() -> None:
    r = lay(S["S5"])
    assert all(abs(math.dist(b[:2], (1.9422, 1.92)) - 1.5) <= .001 for b in r.boxes.values())


def test_TX16_S6_two_links() -> None:
    r = lay(S["S6"])
    assert [k[1] for k in r.links] == ["Te1/1/2", "Te1/1/10"]
    for i, y, xs in ((1, .35, (.9169, 1.6019)), (2, .49, (.9392, 1.5797))):
        assert [q[1] for q in r.paths[i - 1][1:3]] == [pytest.approx(y, abs=.001)] * 2
        got = sorted(p[0] for p in r.ports if p[5] == i)
        assert near(got, xs), got


def test_TX16_S7_loop() -> None:
    r = lay(S["S7"])
    xs, ys = [p[0] for p in r.paths[0]], [p[1] for p in r.paths[0]]
    assert near((min(xs), max(xs), min(ys)), (.3844, .7844, .3425))
    assert abs(port(r, "1", 1)[0] - .3222) <= .001 and abs(port(r, "2", 1)[0] - .8467) <= .001


def test_TX16_S10_line_over_the_row() -> None:
    r = lay(S["S10"])
    assert near(middle(r.paths[number(r, "s1", "s3") - 1]), (1.0267, 1.84))


def test_TX16_S12_lanes() -> None:
    r = lay(S["S12"])
    lanes = [min(p[0] for p in r.paths[number(r, "h1", s) - 1]) for s in ("s1", "s2", "s3")]
    assert near(lanes, (.65, .58, .51)), lanes


@pytest.mark.parametrize("shape,top,page,places", WITH_TOP, ids=_id)
def test_TX93_shapes_with_top(shape: str, top: list[str] | None, page: tuple[float, float], places: Places) -> None:
    same_places(lay(S[shape], top), page, places)


@pytest.mark.parametrize("shape,top,page,places", MORE, ids=_id)
def test_TX114_more_shapes(shape: str, top: list[str] | None, page: tuple[float, float], places: Places) -> None:
    r = lay(S[shape], top)
    same_places(r, page, places)
    assert not sound(r)


def test_TX114_S30_gap() -> None:
    r = lay(S["S30"], ["h1"])
    s1, u1 = r.boxes["s1"], r.boxes["u1"]
    assert u1[1] - u1[3] / 2 - s1[1] - s1[3] / 2 == pytest.approx(1.3 + .44 + .28, abs=.001)


def test_TX114_S32_lanes_and_ends() -> None:
    r = lay(S["S32"])
    mine = sorted((p if k[2] == "x1" else p[::-1] for k, p in zip(r.links, r.paths) if "x1" in (k[0], k[2])),
                  key=lambda p: p[-1][1])
    assert [p[-1][0] for p in mine] == [pytest.approx(3.095, abs=.001)] * 4
    assert near([p[-1][1] for p in mine], (1.855, 1.96, 2.065, 2.17))
    assert near([p[-2][0] for p in mine], (1.91, 1.84, 1.77, 1.7)), [p[-2][0] for p in mine]


def test_TX114_S33_middles_and_last_try() -> None:
    r = lay(S["S33"])
    five = [middle(p) for k, p in zip(r.links, r.paths) if {k[0], k[2]} == {"c1", "d8"}]
    assert near([x for x, _ in five], (3.6219, 3.3619, 3.1019, 2.8419, 2.5819)), five
    assert [y for _, y in five] == [pytest.approx(1.19, abs=.001)] * 5
    assert near(port(r, "2", number(r, "c2", "d8")), (3.9683, 1.242)), port(r, "2", number(r, "c2", "d8"))
    assert not touching(r)  # section 13: "S33 has none"


def test_TX114_S34_ports() -> None:
    r = lay(S["S34"])
    xs = sorted(p[0] for p in r.ports if p[5] == number(r, "h1", "s1"))
    assert near(xs, (1.3769, 2.5408)), xs


def test_TX114_S35_loops() -> None:
    r = lay(S["S35"])
    for path, feet, top in zip(r.paths, ((.4644, .8644), (.3844, .9444)), (.5825, .3425)):
        assert near(sorted((path[0][0], path[-1][0])), feet) and abs(min(p[1] for p in path) - top) <= .001


def test_TX114_S37_link_1() -> None:
    r = lay(S["S37"])
    assert tuple(r.links[0]) == ("core-main1", "1", "core-main2", "1")
    assert near(r.paths[0][0], (2.2737, .54)) and near(r.paths[0][-1], (3.3212, 2.55))


# ================================================================ TX17 to TX19: rows, order


@pytest.mark.parametrize("shape,want", [
    ("S14", ["c1 c2", "d2 d3 d4 r1"]), ("S15", ["s1 s2", "l1 l2 l3"]), ("S16", ["c1 c2 d1 d2", "x1"]),
    ("S17", ["d1", "c1 c2 x1 x2 x3", "d2"])])
def test_TX17_rows(shape: str, want: list[str]) -> None:
    assert [" ".join(sorted(x)) for x in rows(lay(S[shape]))] == want


def test_TX17_S18_circle() -> None:
    r = lay(S["S18"])
    assert len(r.boxes) == 8 and is_circle(r, r.boxes)


@pytest.mark.parametrize("name", [*TO18, *TO37, *N])
def test_TX18_any_order(name: str) -> None:
    net = S[name] if name in S else N[name]
    lines = LINES13 if name == "S13" else None
    want, rng = lay(net, None, lines), random.Random(name)
    for _ in range(20):
        assert lay(shuffled(net, rng), None, lines) == want


def test_TX19_two_processes() -> None:
    program = ("import sys; sys.path.insert(0, 'tests')\n"
               "import test_topology_draw_independent as t\n"
               "print([repr(t.lay(n)) for n in (*t.S.values(), t.CAMPUS, t.TWO, t.MESH6)])")
    outs = []
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(PROJECT)}
        p = subprocess.run([sys.executable, "-c", program], cwd=PROJECT, env=env, capture_output=True, text=True, timeout=300)
        assert p.returncode == 0, p.stderr
        outs.append(p.stdout)
    assert outs[0] == outs[1] and len(outs[0]) > 10_000


# ================================================================ TX20 to TX45: the automatic rule


def test_TX20_campus() -> None:
    r = lay(CAMPUS)
    assert not sound(r) and not touching(r)
    assert rows(r)[0] == ["core-sw1", "core-sw2"]
    # three rows: the access switches stand in columns, so a row is a level here, not one y
    in_levels(r, [rows(r)[0], [d for d in CAMPUS[0] if d.startswith("dist")], [d for d in CAMPUS[0] if d.startswith("acc")]])
    assert near((r.width, r.height), (12.94, 5.44))


def test_TX21_ring() -> None:
    r = lay(_ring(8))
    assert not sound(r) and is_circle(r, r.boxes)
    x, y = r.width / 2, sum(b[1] for b in r.boxes.values()) / 8
    clockwise = sorted(r.boxes, key=lambda d: math.atan2(r.boxes[d][0] - x, y - r.boxes[d][1]) % (2 * math.pi - 1e-3))
    assert clockwise == [f"ring-rt{i}" for i in range(1, 9)]


@pytest.mark.parametrize("n", [12, 100])
def test_TX22_hub(n: int) -> None:
    r = lay(_hub(n))
    assert not sound(r) and not touching(r)
    assert rows(r)[0] == ["hub-sw1"]
    columns = Counter(round(b[0] + b[2] / 2, 3) for d, b in r.boxes.items() if d != "hub-sw1")
    assert max(columns.values()) == 1 if n == 12 else max(columns.values()) > 1


def test_TX23_mesh() -> None:
    r = lay(MESH6)
    assert not sound(r) and not touching(r) and is_circle(r, r.boxes)


def test_TX24_two_sites() -> None:
    r = lay(TWO)
    assert not sound(r) and rows(r)[0] == WANS
    assert near((r.width, r.height), (27.5711, 10.3622))


def test_TX25_chain() -> None:
    r = lay(CHAIN10)
    got = rows(r)
    assert not sound(r) and len(got) == 5 and got[0] == ["hop-rt05", "hop-rt06"]


def test_TX26_tree() -> None:
    net = _tree()
    r = lay(net)
    assert not sound(r)
    levels = [["root-rt1"], *[[d for d in net[0] if d.startswith(p)] for p in ("mid", "low", "end")]]
    assert len(net[0]) == sum(map(len, levels))
    in_levels(r, levels)


def in_levels(r: Any, levels: list[list[str]]) -> None:
    """Each level starts on one line, at least 1.3 under the lowest box of the level before (6-31)."""
    low = None
    for level in levels:
        tops = [r.boxes[d][1] - r.boxes[d][3] / 2 for d in level]
        if low is not None:
            assert min(tops) >= low + 1.3 - .001, level
        low = max(r.boxes[d][1] + r.boxes[d][3] / 2 for d in level)


def test_TX27_parallel_links() -> None:
    r = lay(SIXTEEN)
    assert not sound(r) and not touching(r)
    ys = [p[1][1] for p in r.paths]  # the flat piece
    assert ys == sorted(ys) and len(set(ys)) == 16
    assert [k[1] for k in r.links] == [f"Te1/1/{n}" for n in range(1, 17)]
    r = lay(LOW4)
    assert not sound(r) and not touching(r)


@pytest.mark.parametrize("n,page", [(60, (18.5822, 7.9468)), (250, (89.035, 13.9))])
def test_TX28_big(n: int, page: tuple[float, float]) -> None:
    r = lay(_big(n))
    assert len(r.boxes) == n and not sound(r)
    assert near((r.width, r.height), page), (r.width, r.height)
    print(f"big network of {n}: {len(touching(r))} touching port names")


def random_net(rng: random.Random, many: bool) -> Net:
    """1 to 25 devices; links between different pairs at most twice the devices; up to 3 self links on a device;
    1 to 8 links between two devices, with 5 or more somewhere when `many`."""
    n = rng.randint(2 if many else 1, 25)
    start = rng.choice(["sw", "r", "core-sw", "MAIN-ROUTER-", "site-a-access-switch-"])
    names = [f"{start}{i}" for i in range(1, n + 1)]
    ends: list[tuple[str, str]] = []
    kind = rng.choice("tree hub two".split())
    for i in range(1, n):
        if rng.random() < .1:
            continue  # several parts, and devices with no link
        ups = names[:min(i, 3)] if kind != "tree" else names[:i]
        ends += [(u, names[i]) for u in rng.sample(ups, min(len(ups), 2 if kind == "two" else 1))]
    ends += [(names[a], names[b]) for a, b in (rng.sample(range(n), 2) for _ in range(rng.randint(0, n // 3) if n > 1 else 0))]
    different = list(dict.fromkeys((min(e), max(e)) for e in ends))[:2 * n]
    if many and not different:
        different = [(names[0], names[1])]
    counts = [rng.randint(1, 8) if rng.random() < .2 else 1 for _ in different]
    if many:
        counts[0] = rng.randint(5, 8)
    all_ends = [e for e, k in zip(different, counts) for _ in range(k)]
    all_ends += [(d, d) for d in names if rng.random() < .1 for _ in range(rng.randint(1, 3))]
    return names, nth(all_ends, rng.choice(["", "Gi1/0/", TEN]))


@pytest.mark.parametrize("ten", range(30))
def test_TX29_random(ten: int) -> None:
    for i in range(10):
        rng = random.Random(1000 * ten + i)
        net = random_net(rng, i % 3 == 0)
        r = lay(net)
        assert not sound(r), net
        assert set(r.boxes) == set(net[0]) and len(r.paths) == len(net[1])
        assert lay(shuffled(net, rng)) == r, net


def test_TX30_two_cores_without_a_link() -> None:
    net = named([*_campus()[2:], Link("core-sw1", "Te1/0/30", "edge-rt1", "Gi0/0"),
                 *[Link("edge-rt1", f"Gi0/{i}", f"branch-rt{i}", "Gi0/0") for i in range(1, 13)]])
    r = lay(net)
    assert not sound(r) and rows(r)[0] == ["core-sw1", "core-sw2"]


def test_TX31_port_order() -> None:
    links = [Link("a1", f"Te1/1/{n}", "b1", f"Te1/1/{n}") for n in range(1, 17)]
    r = lay((["a1", "b1"], sorted(links)))
    left = sorted((p for p in r.ports if p[0] < r.width / 2), key=lambda p: p[1])
    assert [p[4] for p in left] == [f"Te1/1/{n}" for n in range(1, 17)]


def test_TX32_device_order() -> None:
    r = lay((sorted(f"sw{i}" for i in range(1, 13)), []))
    assert rows(r) == [[f"sw{i}" for i in range(1, 7)], [f"sw{i}" for i in range(7, 13)]]


def test_TX33_odd_numbers() -> None:
    long = "sw" + "1" * 5000
    r = lay((["sw10", "sw2", long, "sw02"], []))
    assert rows(r) == [["sw02", "sw2", "sw10", long]]  # 6-20: `sw02` before `sw2`
    links = [Link("a1", p, "b1", "x") for p in ("1", "Gi" + "9" * 5000, "01")]
    r = lay(named(links))
    assert [k[1] for k in r.links] == ["01", "1", "Gi" + "9" * 5000]
    assert lay(named(links[::-1])) == r


def test_TX34_self_links() -> None:
    r = lay(named(nth(pairs("a1-a1 a1-a1 a1-a1 a1-b1 a1-c1 b1-b1 b1-b1 b1-b1"), "Gi1/0/")))
    assert not sound(r)
    assert r.boxes["a1"][2] == r.boxes["b1"][2] == pytest.approx(.8, abs=.001)
    for d in ("a1", "b1"):
        tops = [min(q[1] for q in p) for k, p in zip(r.links, r.paths) if k[0] == k[2] == d]
        edge = r.boxes[d][1] - r.boxes[d][3] / 2
        assert near([edge - t for t in tops], (.28, .52, .76)), tops  # 6-33: 0.28 + 0.24 x i, in the order of 6-21


def test_TX35_long_link_over_the_row() -> None:
    r = lay(_hub(12, closed=True))
    assert not sound(r)
    line = r.paths[number(r, "spoke-rt1", "spoke-rt12") - 1]
    b = r.boxes["spoke-rt1"]
    assert min(p[1] for p in line) < b[1] - b[3] / 2 - .25  # over the row, more than 0.25


def test_TX36_names_outside_and_twice() -> None:
    r = lay((["a1", "a1", "b1"], [Link("a1", "1", "z9", "1")]))
    assert sorted(r.boxes) == ["a1", "b1", "z9"]
    assert r == lay((["a1", "b1", "z9"], [Link("a1", "1", "z9", "1")]))


def test_TX37_same_link_twice() -> None:
    r = lay((["a1", "b1"], [Link("a1", "1", "b1", "2")] * 2))
    assert len(r.paths) == 2 and r.paths[0] != r.paths[1] and not sound(r)


def test_TX38_no_ports() -> None:
    r = lay(CAMPUS, None, None, False)
    empty = lay((CAMPUS[0], [Link(k.a, "", k.b, "") for k in CAMPUS[1]]))
    assert list(r.ports) == [] and not sound(r)
    assert r.boxes == empty.boxes and (r.width, r.height) == (empty.width, empty.height)
    assert abs(r.width - 12.94) <= .001
    # the lines too; links between the same two devices can be numbered otherwise, since the order is by port
    assert Counter(repr(p) for p in r.paths) == Counter(repr(p) for p in empty.paths)


def test_TX39_long_port_name() -> None:
    r = lay(named([Link("a1", T40, "b1", "1")]))
    gap = width(T40, 5) + width("1", 5) + .5
    assert r.boxes["b1"][0] - r.boxes["a1"][0] == pytest.approx(gap + r.boxes["a1"][2], abs=.001)
    assert gap > 1.35 and not sound(r) and not touching(r)


def test_TX40_self_link_not_in_a_stack() -> None:
    hub = [("h1", f"s{i}") for i in range(1, 61)]
    x = lay(named(nth(hub))).boxes
    r = lay(named(nth([*hub, ("s2", "s2")])))
    column = Counter(round(b[0] + b[2] / 2, 3) for b in x.values())
    assert column[round(x["s2"][0] + x["s2"][2] / 2, 3)] > 1  # without the self link it stands in one
    edge = r.boxes["s2"][0] - r.boxes["s2"][2] / 2, r.boxes["s2"][0] + r.boxes["s2"][2] / 2
    alone = [d for d, b in r.boxes.items() if d not in ("s2", "h1") and edge[0] < b[0] + b[2] / 2 and b[0] - b[2] / 2 < edge[1]]
    assert alone == [] and max(Counter(round(b[0], 3) for b in r.boxes.values()).values()) > 1


def test_TX41_triangle_and_pair() -> None:
    r = lay(named(nth(pairs("a1-b1 b1-c1 c1-a1"))))
    assert is_circle(r, r.boxes) and r.boxes["a1"][1] < r.boxes["b1"][1] == r.boxes["c1"][1]
    assert rows(lay(S["S2"])) == [["a1", "b1"]]


def test_TX42_long_names() -> None:
    for n in (40, 41, 60):
        name = "a" * n
        (key, box), = lay(([name], [])).boxes.items()
        assert key == name  # the whole name
        assert box[2] == pytest.approx(width("a" * 40, 7) + .16, abs=1e-5), n  # "..." is as wide as three "a"
    for n, text in ((40, "W" * 40), (41, "W" * 37 + "...")):  # a wide letter tells the two apart
        assert lay((["W" * n], [])).boxes["W" * n][2] == pytest.approx(width(text, 7) + .16, abs=1e-5), n


@pytest.mark.parametrize("name,want", [("W" * 12, 12 * 7 / 72), ("CORE-ROUTER-01", (10 * .84 + 4 * .64) * 7 / 72),
                                       ("iiii", 4 * .64 * 7 / 72)])
def test_TX43_widths(name: str, want: float) -> None:
    assert lay(([name], [])).boxes[name][2] == pytest.approx(want + .16, abs=2e-6)


@pytest.mark.parametrize("n,per", [(7, 6), (12, 6), (13, 9), (28, 12)])
def test_TX44_devices_with_no_link(n: int, per: int) -> None:
    got = rows(lay(([f"r{i}" for i in range(1, n + 1)], [])))
    assert [d for x in got for d in x] == [f"r{i}" for i in range(1, n + 1)]
    assert [len(x) for x in got] == [per] * (n // per) + ([n % per] if n % per else [])


def test_TX45_one_height() -> None:
    r = lay(S["S4"], None, {"h1": (), "s1": ("192.0.2.1",), "s2": ("192.0.2.2", "2001:db8::2")})
    assert {b[3] for b in r.boxes.values()} == {.44}


# ================================================================ TX94 to TX104: `top`


@pytest.mark.parametrize("name", [*TO18, *N])
def test_TX94_no_top(name: str) -> None:
    from bogolang.drawing import _layout

    nodes, links = S[name] if name in S else N[name]
    lines = LINES13 if name == "S13" else {}
    assert _layout(nodes, links, lines, True) == lay((nodes, links), None, lines) == lay((nodes, links), [], lines)


@pytest.mark.parametrize("name,top", [*[(s, t) for s, t, _, _ in WITH_TOP if t], ("two sites", CORES4), ("two sites", WANS),
                                      ("campus", ["core-sw1", "core-sw2"])], ids=_id)
def test_TX95_any_order_with_top(name: str, top: list[str]) -> None:
    net = {"two sites": TWO, "campus": CAMPUS}.get(name) or S[name]
    want, rng = lay(net, top), random.Random(name)
    for _ in range(20):
        names = top + rng.sample(top, rng.randint(0, len(top)))
        rng.shuffle(names)
        assert lay(shuffled(net, rng), names) == want


def test_TX96_wan_routers_named() -> None:
    assert lay(TWO, WANS) == lay(TWO)


def test_TX97_four_cores() -> None:
    r = lay(TWO, CORES4)
    got = rows(r)
    assert not sound(r) and got[0] == CORES4
    assert set(WANS) <= set(got[1]) and "a-dist-sw1a" in got[1]


def test_TX98_mesh_with_top() -> None:
    r = lay(MESH6, ["pe-rt3"])
    assert not sound(r) and rows(r)[0] == ["pe-rt3"] and len(rows(r)) == 2


def test_TX99_hub_end_on_top() -> None:
    r = lay(_hub(12), ["spoke-rt5"])
    in_levels(r, [["spoke-rt5"], ["hub-sw1"], [f"spoke-rt{i}" for i in range(1, 13) if i != 5]])
    assert rows(r)[:2] == [["spoke-rt5"], ["hub-sw1"]] and [len(x) for x in rows(r)] == [1, 1, 11]


def test_TX100_two_rings() -> None:
    one, two = ["a1", "a2", "a3", "a4"], ["b1", "b2", "b3", "b4"]
    net = named(nth([(p + str(i), p + str(i % 4 + 1)) for p in "ab" for i in range(1, 5)]))
    r, plain = lay(net, ["b3"]), lay(net)
    assert is_circle(r, one) and rows(r, *two) == [["b3"], ["b2", "b4"], ["b1"]]
    for x in (r, plain):  # the parts by first name, the first ring first, in both drawings
        assert (min(x.boxes[d][0] for d in one), min(x.boxes[d][1] for d in one)) == pytest.approx((.4422, .42), abs=.001)
        assert min(x.boxes[d][0] for d in two) > max(x.boxes[d][0] for d in one) or \
            min(x.boxes[d][1] for d in two) > max(x.boxes[d][1] for d in one)


def test_TX101_and_TX102_device_with_no_link() -> None:
    net = (["lone-sw1", *CAMPUS[0]], CAMPUS[1])
    assert lay(net, ["lone-sw1"]) == lay(net)  # TX101
    r = lay(net, ["lone-sw1", "core-sw2"])  # TX102
    assert rows(r, *CAMPUS[0])[0] == ["core-sw2"] and r == lay(net, ["core-sw2"])
    assert r.boxes["lone-sw1"][1] == max(b[1] for b in r.boxes.values())


def test_TX103_every_device_on_top() -> None:
    r = lay(CAMPUS, CAMPUS[0])
    assert not sound(r) and len(rows(r)) == 1
    assert rows(r)[0][:3] == ["access-sw11", "access-sw12", "access-sw13"]


@pytest.mark.parametrize("ten", range(30))
def test_TX104_random_with_top(ten: int) -> None:
    for i in range(10):
        rng = random.Random(500_000 + 1000 * ten + i)
        net = random_net(rng, i % 3 == 0)
        top = rng.sample(net[0], min(len(net[0]), rng.randint(0, 5)))
        r = lay(net, top)
        assert not sound(r), (net, top)
        near_: dict[str, set[str]] = {d: set() for d in net[0]}
        for k in net[1]:
            if k.a != k.b:
                near_[k.a].add(k.b)
                near_[k.b].add(k.a)
        left = [d for d in net[0] if near_[d]]
        while left:
            part = [left[0]]
            for d in part:
                part += [x for x in near_[d] if x not in part]
            left = [d for d in left if d not in part]
            level = [d for d in net[0] if d in part and d in top]  # net[0] is in the order of names
            if not level:
                continue
            assert rows(r, *level) == [level], (net, top)
            levels, done = [], set()
            while level:
                levels.append(level)
                done |= set(level)
                level = [d for d in part if d not in done and near_[d] & done]
            in_levels(r, levels)


# ================================================================ TX115 to TX117: many links


@pytest.mark.parametrize("n", [6, 8, 12])
@pytest.mark.parametrize("k", range(2, 9))
def test_TX115_far_channel(n: int, k: int) -> None:
    r = lay(_far(n, k))
    assert not sound(r)
    bottom, top = r.boxes["c1"][1] + r.boxes["c1"][3] / 2, r.boxes["d1"][1] - r.boxes["d1"][3] / 2
    for link, path in zip(r.links, r.paths):
        if link[0] in ("c1", "c2") and link[2].startswith("d"):
            assert all(bottom - 1e-5 <= y <= top + 1e-5 for _, y in path), link


@pytest.mark.parametrize("k", range(2, 9))
def test_TX116_wide_hub(k: int) -> None:
    r = lay(_wide(k))
    assert not sound(r) and not touching(r)
    heights = [b[3] for d, b in r.boxes.items() if d != "hub-sw1"]
    assert min(heights) > .24 if k >= 4 else set(heights) == {.24}


def test_TX117_ports_of_40_signs() -> None:
    hub = [Link("h1", "x" * 38 + f"{n:02}", f"s{n}", T40) for n in range(1, 31)]
    triangle = [Link(a, T40, b, "y" * 40) for a, b in pairs("a1-b1 b1-c1 c1-a1")]
    for links in (hub, triangle):
        r = lay(named(links))
        assert not sound(r) and not touching(r)
