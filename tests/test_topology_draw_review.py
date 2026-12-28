"""Tests added by the code review of part 6 (DESIGN.md 91.26), for the planted faults that no other file caught and for
the faults the review found. The expected places are worked out here from the words of section 4, not from the code.
Nothing is contacted. The networks and the small helpers are those of test_topology_draw_independent.py.
"""
from __future__ import annotations

import copy
import math
import pickle
import random
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("matplotlib")

from bogolang import report as rep  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.report import Picture, report  # noqa: E402
from bogolang.topology import Link, Topology  # noqa: E402
from test_topology_draw_independent import (CAMPUS, S, TEN, Net, lay, named, nth, pairs, random_net,  # noqa: E402
                                            sound, width)

Rect = tuple[float, float, float, float]


# ================================================================ 6-34: where each port name stands


def _along(path: Any, d: float) -> tuple[float, float]:
    for p, q in zip(path, path[1:]):
        s = math.dist(p, q)
        if s and d <= s:
            return p[0] + (q[0] - p[0]) * d / s, p[1] + (q[1] - p[1]) * d / s
        d -= s
    return path[-1][0], path[-1][1]


def _touch(a: Any, b: Any) -> bool:
    return bool((a[2] + b[2]) / 2 - abs(a[0] - b[0]) > 1e-6 and (a[3] + b[3]) / 2 - abs(a[1] - b[1]) > 1e-6)


def _over(path: Any, r: Any) -> bool:
    for p, q in zip(path, path[1:]):
        t0, t1 = 0.0, 1.0
        for i in (0, 1):
            lo, hi, d = r[i] - r[i + 2] / 2 + 1e-6, r[i] + r[i + 2] / 2 - 1e-6, q[i] - p[i]
            if d:
                a, b = sorted(((lo - p[i]) / d, (hi - p[i]) / d))
                t0, t1 = max(t0, a), min(t1, b)
            elif not lo < p[i] < hi:
                t1 = -1.0
        if t1 - t0 > 1e-9:
            return True
    return False


def port_places(r: Any) -> dict[tuple[int, int], Rect]:
    """The rectangle of the name at each end (0 or 1) of each link, by 6-34, from the boxes and the lines alone."""
    names = [(k[1], k[3]) for k in r.links]
    pair = [frozenset((k[0], k[2])) for k in r.links]
    room = [width(a, 5) + width(b, 5) for a, b in names]
    ends = [(p, p[::-1]) for p in r.paths]
    stacked = {}  # link: the end that stands in a stack. Its line comes flat into the left edge of a box
    for i, (k, two) in enumerate(zip(r.links, ends)):
        for e in (0, 1):
            (x, y), before = two[e][0], two[e][1]
            box = r.boxes[k[2 * e]]
            other = r.boxes[k[2 - 2 * e]]
            if len(two[e]) >= 4 and abs(x - box[0] + box[2] / 2) < 2e-6 and before[1] == y and abs(other[1] - box[1]) > 1:
                stacked[i] = e
    edge = {i: ends[i][e][0][0] for i, e in stacked.items()}
    out: dict[tuple[int, int], Rect] = {}

    def put(i: int, e: int, x: float, y: float) -> None:
        if names[i][e]:
            out[i, e] = (x, y, width(names[i][e], 5), .085)

    for i, k in enumerate(r.links):  # 1: the fixed places
        path, (w0, w1) = r.paths[i], (width(t, 5) for t in names[i])
        if k[0] == k[2]:
            lo, hi = min(p[0] for p in path), max(p[0] for p in path)
            top = min(p[1] for p in path)
            put(i, 0, lo - .04 - w0 / 2, top)
            put(i, 1, hi + .04 + w1 / 2, top)
        elif i in stacked:
            piece = max([1.15, *(room[j] + .17 for j in stacked if abs(edge[j] - edge[i]) < 1e-5)])
            e = stacked[i]
            w, up = width(names[i][e], 5), width(names[i][1 - e], 5)
            put(i, 1 - e, edge[i] - piece + .02 + up / 2, ends[i][e][0][1])
            put(i, e, edge[i] - .05 - w / 2, ends[i][e][0][1])
        elif len(path) == 4 and path[1][1] == path[2][1] and pair.count(pair[i]) > 1 and path[0][1] == path[3][1]:
            s = 1 if path[0][0] < path[3][0] else -1
            put(i, 0, path[0][0] + s * (.17 + w0 / 2), path[1][1])
            put(i, 1, path[3][0] - s * (.17 + w1 / 2), path[1][1])
        else:
            out[i, 0] = out[i, 1] = (0, 0, 0, 0)  # below
    moved = [q for q, v in out.items() if v == (0, 0, 0, 0)]
    for q in moved:
        del out[q]
    for i, e in moved:  # 2 and 3: by link, the first end then the second
        if not names[i][e]:
            continue
        path, w = ends[i][e], width(names[i][e], 5)
        most = .46 * sum(math.dist(p, q) for p, q in zip(path, path[1:]))
        tries = []
        for n in range(14):
            d = .2 + .11 * n
            x, y = _along(path, min(d, most))
            look = (x, y, w + .03, .1)
            bad = sum(_touch(look, b) for b in [*r.boxes.values(), *out.values()])
            lines = sum(_over(r.paths[j], look) for j, k in enumerate(r.links) if j != i and r.links[i][2 * e] in (k[0], k[2]))
            tries.append((bad, lines, n, x, y))
            if d >= most:
                break
        free = [t for t in tries if t[:2] == (0, 0)]
        out[i, e] = (*(free[0] if free else min(tries))[3:], w, .085)
    return out


def check_ports(r: Any) -> None:
    got: dict[int, list[Any]] = {}
    for p in r.ports:
        got.setdefault(p[5] - 1, []).append(p)
    assert len(r.ports) == len(want := port_places(r))
    for (i, e), w in want.items():
        text = r.links[i][1 + 2 * e]
        assert any(p[4] == text and p[:4] == pytest.approx(w, abs=2e-5) for p in got[i]), (r.links[i], e, w, got[i])


LOOPS = named([Link("h1", "1", "a1", "1"), Link("h1", "2", "a1", "2"), Link("a1", "3", "a1", "TenGigabitEthernet1/0/4"),
               Link("a1", "5", "a1", "6"), Link("g1", "1", "a1", "7"), Link("g1", "2", "a1", "8")])
UNEQUAL = named([Link("a1", "1", "b1", "Gi1/0/11"), Link("a1", "Te1/1/12", "b1", "2")])
TO_THE_STACK = named([Link(a, x, b, y) for i in range(1, 41) for a, x, b, y in
                      (("zz", f"Gi{i}", f"s{i}", "1"), ("a1", f"{TEN}{i}", f"s{i}", "Te2"))][:-3])


@pytest.mark.parametrize("name", ["S3", "S6", "S7", "S12", "S16", "S30", "S32", "S33", "S34", "S35", "S36", "S37", "campus",
                                  "loops", "unequal", "to the stack"])
def test_every_port_name_by_the_rule(name: str) -> None:
    net = {"campus": CAMPUS, "loops": LOOPS, "unequal": UNEQUAL, "to the stack": TO_THE_STACK}.get(name) or S[name]
    r = lay(net)
    assert not sound(r)
    check_ports(r)


def test_port_names_of_random_networks_by_the_rule() -> None:
    for seed in range(40):
        rng = random.Random(seed)
        net = random_net(rng, seed % 3 == 0)
        check_ports(lay(net, rng.sample(net[0], min(len(net[0]), 2)) if seed % 2 else None))


def test_a_self_link_is_one_line_for_a_port_name() -> None:
    """The review: a self link counted as two lines, so another place was the one with "the fewest lines"."""
    ends = [("h", "a")] * 2 + [("a", "a")] * 2 + [("g", "a")] * 3
    r = lay(named(nth(ends, "Gi1/0/")), ["g", "h"])
    check_ports(r)


# ================================================================ 6-29: how deep a stack is


def deep_enough(n: int, loops: int, w: float) -> int:
    """The number of columns of a hub with n ends of the width w, by 6-29. loops: the self links of the hub."""
    over = .28 + .24 * (loops - 1) if loops else 0.0
    for d in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32):
        cols = [min(d, n - i) for i in range(0, n, d)]
        wide = sum(w + (1.15 + .07 * c if c > 1 else 0) for c in cols) + .3 * (len(cols) - 1)
        most = max(cols)
        high = over + .24 + max(1.3, min(.09 * wide, 4.0)) + .24 * most + .14 * (most - 1)
        if wide <= 14 or wide <= 1.8 * high:
            break
    return len(cols)


@pytest.mark.parametrize("loops", [0, 1, 3, 6])
def test_the_depth_of_the_stacks_of_a_hub(loops: int) -> None:
    # with short names two or three never win: one row holds as many. With long ones they do
    for n, s in [*((n, "s") for n in (*range(20, 130, 3), 200, 230, 260, 300, 400)), *((n, "access-switch-") for n in range(5, 40))]:
        r = lay(named([*(Link("h1", "1", f"{s}{i}", "1") for i in range(500, 500 + n)), *[Link("h1", "2", "h1", "3")] * loops]))
        columns = {round(b[0], 4) for d, b in r.boxes.items() if d != "h1"}
        assert len(columns) == deep_enough(n, loops, width(f"{s}500", 7) + .16), (n, s)


def test_the_order_in_the_stacks() -> None:
    """6-29: grouped by the first upper neighbour, sorted by the list of neighbours, then by name."""
    both, one, two = [f"s{i}" for i in range(1, 60, 3)], [f"s{i}" for i in range(2, 60, 3)], [f"s{i}" for i in range(3, 61, 3)]
    r = lay(named(nth([*(("c1", s) for s in both + one), *(("c2", s) for s in both + two), ("c1", "c2")])))
    got: dict[float, list[str]] = {}
    for d in sorted((d for d in r.boxes if d[0] == "s"), key=lambda d: r.boxes[d][1]):
        got.setdefault(round(r.boxes[d][0] - r.boxes[d][2] / 2, 4), []).append(d)
    deep = max(map(len, got.values()))
    assert deep > 1
    first = one + both  # ["c1"] is before ["c1", "c2"]
    want = [g[i:i + deep] for g in (first, two) for i in range(0, len(g), deep)]
    assert sorted(got.values()) == sorted(want)


# ================================================================ 6-33: a line that leaves a high row


def test_a_line_leaves_a_high_row_straight_down() -> None:
    """The row of m1 holds stacks, so it is higher than its box: its lines go down to the bottom of the row first."""
    net = named(nth([*(("h1", f"s{i}") for i in range(1, 61)), ("h1", "m1"), ("m1", "z1"), ("m1", "z1"), ("z1", "z1"),
                     *(("m1", f"y{i}") for i in range(1, 9))]))
    r = lay(net, ["h1"])
    assert not sound(r)
    x, y, _, h = r.boxes["m1"]
    bottom = max(b[1] + b[3] / 2 for d, b in r.boxes.items() if d[0] == "s")
    mine = [p for k, p in zip(r.links, r.paths) if k[0] == "m1"]
    assert len(mine) == 10 and bottom > y + h
    for p in mine:
        assert p[0] == pytest.approx((x, y + h / 2), abs=1e-5) and p[1] == pytest.approx((x, bottom), abs=1e-5), p


# ================================================================ the reports: the errors of 0.3.0 come first (6-46)


def _word(folder: Path, *texts: str, cell: str = "") -> str:
    docx = pytest.importorskip("docx")
    d = docx.Document()
    for t in texts:
        d.add_paragraph(t)
    if cell:
        d.add_table(rows=1, cols=1).cell(0, 0).text = cell
    d.save(str(folder / "t.docx"))
    return str(folder / "t.docx")


HOLES: list[tuple[str, tuple[str, ...], str, dict[str, int], str]] = [
    ("a value with no hole", ("{a}",), "", {"b": 1}, "has no hole {b}. Holes: a."),
    ("a hole with no value", ("{a}", "{b}"), "", {}, "The hole {b} in "),
    ("a malformed hole", ("{a}", "{b"), "", {}, "paragraph 2"),
    ("in a table", (), "{a}", {}, "is in a table, a header or a footer, where only text goes. A picture needs"),
    ("not alone", ("Site: {a}",), "", {}, "becomes a picture, so it must stand alone in its paragraph."),
]


@pytest.mark.parametrize("ending", ["docx", "pdf"])
@pytest.mark.parametrize("case,texts,cell,values,said", HOLES, ids=[h[0] for h in HOLES])
def test_the_errors_of_the_template_come_before_the_svg(case: str, texts: tuple[str, ...], cell: str, values: dict[str, int],
                                                        said: str, ending: str, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rep, "_pdf_tool", lambda: "some tool")
    monkeypatch.setattr(rep, "_convert", lambda *a: pytest.fail("no converter should run"))
    template, out = _word(tmp_path, *texts, cell=cell), tmp_path / f"r.{ending}"
    out.write_bytes(b"older")
    messages = []
    for name in ("x.png", "x.svg"):  # a picture that a Word report takes gives the error of 0.3.0
        with pytest.raises(ValueError) as e:
            report(template, str(out), a=Picture(str(tmp_path / name)), **values)
        messages.append(str(e.value))
    assert messages[0] == messages[1] and said in messages[1]
    assert out.read_bytes() == b"older"


def test_a_template_that_word_cannot_open_comes_before_the_svg(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    (tmp_path / "t.docx").write_bytes(b"no package")
    said = []
    for name in ("x.png", "x.svg"):
        with pytest.raises(Exception) as e:
            report(str(tmp_path / "t.docx"), str(tmp_path / "r.docx"), a=Picture(name))
        said.append((type(e.value), str(e.value)))
    assert said[0] == said[1] and ".svg file" not in said[1][1]


def test_a_pdf_report_with_no_svg_still_asks_for_its_converter_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def none() -> str:
        raise RuntimeError("no converter")

    monkeypatch.setattr(rep, "_pdf_tool", none)
    with pytest.raises(RuntimeError, match="^no converter$"):
        report(_word(tmp_path, "{a}"), str(tmp_path / "r.pdf"), a=1, b=2)  # b has no hole: said later, as in 0.3.0


# ================================================================ a class of the program with its own `addresses`


class Mine(Topology):
    """It never calls the constructor of Topology, and has a member `addresses` of its own (section 11)."""

    def __init__(self) -> None:
        self.nodes, self.links, self.failed = ["a1"], [], []

    def addresses(self) -> list[str]:  # type: ignore[override]
        return ["mine"]


class Asks(Topology):
    """The same with a property that fails until the object is whole."""

    def __init__(self) -> None:
        self.nodes, self.links, self.failed = ["a1"], [], []

    @property
    def addresses(self) -> Any:  # type: ignore[override]
        raise AttributeError("not yet")


@pytest.mark.parametrize("way", [copy.copy, copy.deepcopy, lambda t: pickle.loads(pickle.dumps(t))])
def test_a_copy_keeps_the_member_of_the_class(way: Any) -> None:
    assert way(Mine()).addresses() == ["mine"]  # type: ignore[operator]
    assert way(Asks()).nodes == ["a1"]


# ================================================================ 6-30 and 6-31: the places in the rows


def _number(d: str) -> tuple[str, int]:
    """The order of names of a network whose names are a word and a number."""
    word = d.rstrip("0123456789")
    return word, int(d[len(word):] or -1)


def _nearest(want: list[float], need: list[float]) -> list[float]:
    """Step 6 of 6-30, as the greatest of the least means: another way than that of the code."""
    shift = [math.fsum(need[:i]) for i in range(len(want))]
    v = [w - s for w, s in zip(want, shift)]
    n = len(v)
    return [max(min(math.fsum(v[a:b + 1]) / (b + 1 - a) for b in range(i, n)) for a in range(i + 1)) + shift[i] for i in range(n)]


def check_rows(net: Net, top: list[str] | None) -> int:
    """The places of each part in rows with no stack, against 6-30 and 6-31. Gives how many parts were checked."""
    r = lay(net, top)
    near: dict[str, list[str]] = {d: [] for d in net[0]}
    room: dict[frozenset[str], float] = {}
    many: dict[frozenset[str], int] = {}
    for k in net[1]:
        p = frozenset((k.a, k.b))
        many[p] = many.get(p, 0) + 1
        if k.a != k.b:
            near[k.a] = sorted({*near[k.a], k.b}, key=_number)
            near[k.b] = sorted({*near[k.b], k.a}, key=_number)
            room[p] = max(room.get(p, 0), width(k.a_port, 5) + width(k.b_port, 5))
    left, checked = [d for d in net[0] if near[d]], 0
    over_top = {d: b[1] - b[3] / 2 for d, b in r.boxes.items()}
    while left:
        part = [left[0]]
        for d in part:
            part += [m for m in near[d] if m not in part]
        left = [d for d in left if d not in part]
        if not set(top or ()) & set(part) and all(len(near[d]) == 2 for d in part):
            continue  # a circle
        high = min(over_top[d] for d in part)
        level = {d: 0 for d in part if over_top[d] - high < 1e-5}
        walk = list(level)
        for d in walk:
            for m in near[d]:
                if m not in level:
                    level[m] = level[d] + 1
                    walk.append(m)
        rows = [sorted((d for d in part if level[d] == i), key=_number) for i in range(max(level.values()) + 1)]
        if any(max(over_top[d] for d in x) - min(over_top[d] for d in x) > 1e-5 for x in rows):
            continue  # a stack
        size = {d: r.boxes[d][2] for d in part}
        fixed = bool(top and set(top) & set(part))
        x: dict[str, float] = {}
        for row in rows:
            at = -(sum(size[d] for d in row) + .3 * (len(row) - 1)) / 2
            for d in row:
                x[d] = at + size[d] / 2
                at += size[d] + .3
        ways = [(i, i - 1) for i in range(1, len(rows))] + [(i, i + 1) for i in range(len(rows) - 2, -1, -1)]
        for i, other in (ways or [(0, 1)]) * 6:
            want = {}
            for d in rows[i]:
                seen = [x[m] for m in near[d] if level[m] == other]
                want[d] = round(math.fsum(seen) / len(seen) if seen else x[d], 6)
            if i or not fixed:
                rows[i].sort(key=lambda d: want[d])
            need = [0.0]
            for a, b in zip(rows[i], rows[i][1:]):
                p = frozenset((a, b))
                need.append((size[a] + size[b]) / 2 + (max(1.35, room[p] + .5) if p in room else .3))
            x.update(zip(rows[i], _nearest([want[d] for d in rows[i]], [math.fsum(need[:j + 1]) - math.fsum(need[:j]) for j in range(1, len(need))] + [0.0])
                         if len(rows[i]) > 1 else [want[rows[i][0]]]))
        first = min(part, key=lambda d: x[d] - size[d] / 2)
        for d in part:
            assert r.boxes[d][0] - r.boxes[first][0] == pytest.approx(x[d] - x[first], abs=1e-5), (d, net, top)
        wide = max(x[d] + size[d] / 2 for d in part) - min(x[d] - size[d] / 2 for d in part)
        tall = r.boxes[part[0]][3]
        over, under = [0.0] * len(rows), [0.0] * len(rows)
        for p, n in many.items():
            a, b = min(p, key=_number), max(p, key=_number)
            if a not in level or level[a] != level[b]:
                continue
            i = level[a]
            if a == b:
                over[i] = max(over[i], .28 + .24 * (n - 1))
                continue
            between = sum(min(x[a], x[b]) < x[d] < max(x[a], x[b]) for d in rows[i])
            if between:
                over[i] = max(over[i], .25 + .05 * between + .2 * (n - 1))
            else:
                over[i], under[i] = (max(v, .07 * (n - 1) - tall / 2) for v in (over[i], under[i]))
        for i in range(1, len(rows)):
            gap = over_top[rows[i][0]] - over_top[rows[i - 1][0]] - tall
            assert gap == pytest.approx(max(1.3, min(.09 * wide, 4.0)) + under[i - 1] + over[i], abs=1e-5), (i, net, top)
        checked += 1
    return checked


def test_the_rows_of_random_networks_by_the_rule() -> None:
    checked = 0
    for seed in range(120):
        rng = random.Random(7_000 + seed)
        net = random_net(rng, seed % 3 == 0)
        checked += check_rows(net, rng.sample(net[0], min(len(net[0]), 2)) if seed % 2 else None)
    assert checked > 60


@pytest.mark.parametrize("ends,top", [
    ("h1-a1 h1-b1" + " a1-b1" * 12 + " a1-c1 b1-d1", ["h1"]),  # the room under and over for links side by side
    ("h1-a1 h1-b1 h1-c1" + " a1-c1" * 5, ["h1"]),  # over the row, further links
    ("h1-a1 a1-b1" + " b1-b1" * 5, ["h1"]),  # further self links
])
def test_the_room_between_two_rows(ends: str, top: list[str]) -> None:
    assert check_rows(named(nth(pairs(ends))), top) == 1


# ================================================================ 6-37 to 6-44: every element of a picture


def _svg(file: Path) -> tuple[list[tuple[str, ...]], tuple[float, float]]:
    """What the file draws, in its order: lines, boxes and texts, with their looks, and the size of the page."""
    out: list[tuple[str, ...]] = []
    root = ET.parse(file).getroot()

    def style(e: Any) -> dict[str, str]:
        return dict((v.strip() for v in p.split(":", 1)) for p in e.get("style", "").split(";") if ":" in p)  # type: ignore[misc]

    def numbers(e: Any) -> list[float]:
        return [float(w) / 72 for w in e.get("d").split() if w[-1].isdigit()]

    for g in root.iter("{http://www.w3.org/2000/svg}g"):
        name = g.get("id", "")
        if name.startswith("link-") or name.startswith("device-") or name == "legend":
            path = g[0]
            n, s = numbers(path), style(path)
            place = (min(n[::2]), min(n[1::2]), max(n[::2]), max(n[1::2]))
            out.append((name, " ".join(f"{v:.2f}" for v in place), s["fill"], s["stroke"],
                        "dashed" if "stroke-dasharray" in s else "", s.get("stroke-width", "")))
        elif name.startswith("text_"):
            t = g[-1]
            s = style(t)
            ground = style(g[0][0])["fill"] if len(g) > 1 else ""
            out.append((t.text or "", f"{float(t.get('x', '')) / 72:.2f} {float(t.get('y', '')) / 72:.2f}", s["font-size"],
                        s.get("fill", "black"), s["text-anchor"], ground, s["font-family"]))
    w, h = (float(root.get(k, "0pt")[:-2]) / 72 for k in ("width", "height"))
    return out, (w, h)


def test_every_element_of_a_picture(tmp_path: Path) -> None:
    import matplotlib

    t = Topology(["a1", "b1"], [Link("a1", "Gi1", "b1", "Gi2")], [("b1", "no answer")],
                 {"a1": (IP("fe80::1"), IP("2001:db8::1"), IP("192.0.2.1"), IP("192.0.2.9")), "b1": (IP("192.0.2.2"),)})
    with matplotlib.rc_context({"font.family": "serif", "svg.fonttype": "path", "lines.linestyle": ":"}):  # of the program
        t.draw(str(tmp_path / "x.svg"), title="T", addresses=True)
    got, page = _svg(tmp_path / "x.svg")
    wa, wb = width("2001:db8::1", 5) + .16, width("192.0.2.2", 5) + .16  # 6-26: the widest line of the box
    gap = 1.35
    xa, xb, y, h = .3 + wa / 2, .3 + wa + gap + wb / 2, .4 + .3 + .22, .44
    font = "'DejaVu Sans'"
    blue, white = "#1f3864", "#ffffff"

    def text(t: str, x: float, y: float, size: int, ink: str, anchor: str = "middle", ground: str = "") -> tuple[str, ...]:
        base = y + size / 72 * .295  # the middle of the text to its base line; it differs a little by the signs
        return t, f"{x:.2f} {base:.2f}", f"{size}px", ink, anchor, ground, font

    bottom = .4 + h + .6  # the strip of the legend begins here; its middle is on this line less nothing
    want = [
        ("link-1", f"{.3 + wa:.2f} {y:.2f} {.3 + wa + gap:.2f} {y:.2f}", "none", "#808080", "", "0.7"),
        text("Gi1", .3 + wa + .2, y, 5, "black", ground=white), text("Gi2", .3 + wa + gap - .2, y, 5, "black", ground=white),
        ("device-a1", f"{.3:.2f} {y - .22:.2f} {.3 + wa:.2f} {y + .22:.2f}", blue, blue, "", ""),
        ("device-b1", f"{xb - wb / 2:.2f} {y - .22:.2f} {xb + wb / 2:.2f} {y + .22:.2f}", white, blue, "dashed", ""),
        ("legend", f"{.3:.2f} {bottom - .08:.2f} {.65:.2f} {bottom + .08:.2f}", white, blue, "dashed", ""),
        text("a1", xa, y - .1, 7, white), text("192.0.2.1", xa, y + .02, 5, white), text("2001:db8::1", xa, y + .12, 5, white),
        text("b1", xb, y - .05, 7, blue), text("192.0.2.2", xb, y + .07, 5, blue),
        text("T", .3, .3, 10, blue, "start"), text("not read", .75, bottom, 7, blue, "start"),
    ]
    assert page == pytest.approx((.6 + wa + gap + wb, bottom + .3), abs=.01)
    assert len(got) == len(want)
    for a, b in zip(got, want):
        assert (a[0], *a[2:]) == (b[0], *b[2:])
        assert [float(v) for v in a[1].split()] == pytest.approx([float(v) for v in b[1].split()], abs=.021), (a, b)


def test_another_warning_is_not_hidden_and_the_filter_goes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """6-41 hides the word of matplotlib on a missing sign, nothing else, and only while the picture is drawn."""
    from matplotlib.figure import Figure

    real = Figure.savefig

    def told(self: Any, *a: Any, **k: Any) -> Any:
        warnings.warn("something else")
        warnings.warn("Glyph 1 (x) missing from font(s) DejaVu Sans.")
        return real(self, *a, **k)

    monkeypatch.setattr(Figure, "savefig", told)
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        before = list(warnings.filters)
        Topology(["a1"], [], []).draw(str(tmp_path / "x.png"))
        assert [str(w.message) for w in seen] == ["something else"]
        assert list(warnings.filters) == before


# ================================================================ small rules that no other test held


def test_the_width_of_every_sign() -> None:
    """6-25, for each sign from space to ~ and three beyond it."""
    for c in [*map(chr, range(32, 127)), "\u00e9", "\u0416", "\u7db2"]:
        em = 1.0 if c in "MWmw@%" or ord(c) > 126 else .84 if "A" <= c <= "Z" or c in "#&+<=>^~" else .64
        r = lay(([f"a{c}b"], []))
        assert r.boxes[f"a{c}b"][2] == pytest.approx((1.28 + em) * 7 / 72 + .16, abs=2e-6), c


def test_equal_parts_by_the_order_of_names() -> None:
    r = lay(named(nth(pairs("sw10-x1 sw2-x2 sw9-x3"))))
    assert sorted(("sw10", "sw2", "sw9"), key=lambda d: r.boxes[d][1::-1]) == ["sw2", "sw9", "sw10"]  # shelf by shelf


def test_the_widest_link_gives_the_room() -> None:
    for links in ([Link("a1", "TenGigabitEthernet1/0/1", "b1", "Te1"), Link("a1", "U1", "b1", "U2")],
                  [Link("a1", "Gi1", "b1", "Gi1"), Link("a1", "TenGigabitEthernet1/0/1", "b1", "Te1")]):
        r = lay(named(links))
        a, b = r.boxes["a1"], r.boxes["b1"]
        assert b[0] - b[2] / 2 - a[0] - a[2] / 2 == pytest.approx(width("TenGigabitEthernet1/0/1Te1", 5) + .5, abs=1e-5)


def test_top_in_one_part_leaves_the_other_part_as_it_is() -> None:
    """6-48: only the part with a device of `top` has a fixed first row."""
    links = nth(pairs("a-b a-c b-d c-e b-e a-d"))  # its first row is a and b, and b moves to the left of a
    alone = lay(named(links)).boxes
    both = lay(named([*links, Link("y", "1", "z", "1")]), ["y"]).boxes
    assert alone["a"][1] == alone["b"][1] and alone["b"][0] < alone["a"][0]
    for d in alone:
        assert [both[d][i] - both[min(alone)][i] for i in (0, 1)] == pytest.approx(
            [alone[d][i] - alone[min(alone)][i] for i in (0, 1)], abs=3e-6), d


def test_lone_devices_are_all_as_high_as_the_highest() -> None:
    r = lay((["a1", "a2"], []), lines={"a2": ("192.0.2.1", "2001:db8::1")})
    assert r.boxes["a1"][3] == r.boxes["a2"][3] == pytest.approx(.44)


def test_a_drawing_in_the_words_of_the_program() -> None:
    """6-23: the cut is for the eye. Two devices that look the same are two boxes, and each line goes to its own."""
    long = ["core-" + "x" * 40 + s for s in "ab"]
    r = lay(named([Link(long[0], "1", "z1", "1"), Link(long[1], "1", "z1", "2")]))
    assert sorted(r.boxes) == sorted([*long, "z1"]) and {(k[0], k[2]) for k in r.links} == {(n, "z1") for n in long}


@pytest.mark.parametrize("wide", ["a1", "b1", "c1"])
def test_a_circle_takes_the_largest_box(wide: str) -> None:
    """6-32: every box as high as the highest, and the circle as large as the widest needs."""
    r = lay(named(nth(pairs("a1-b1 b1-c1 c1-d1 d1-e1 e1-f1 f1-g1 g1-h1 h1-a1"))), lines={wide: ("192.0.2.1", "2001:db8:1111:2222::1")})
    assert {b[3] for b in r.boxes.values()} == {.44}
    w = width("2001:db8:1111:2222::1", 5) + .16  # it is more than the least radius of 1.5 needs
    assert math.dist(r.boxes["a1"][:2], r.boxes["b1"][:2]) == pytest.approx(w + 1, abs=1e-5)


def test_every_number_is_rounded_once_at_the_end() -> None:
    """Section 4: also the size of the page, so that two systems write the same file."""
    for net in (S["S3"], S["S14"], CAMPUS):
        r = lay(net)
        numbers = [r.width, r.height, *(v for b in r.boxes.values() for v in b), *(v for p in r.paths for q in p for v in q),
                   *(v for p in r.ports for v in p[:4])]
        assert numbers == [round(v, 6) for v in numbers]


def test_the_first_of_parallel_links_is_the_lowest_bow() -> None:
    """6-33: a line over the boxes of its row, n for the number of the link between the two devices."""
    r = lay(named([Link("a", "1", "b", "1"), Link("b", "2", "c", "1"), *(Link("a", f"{n + 2}", "c", f"{n + 2}") for n in range(4))]),
            ["a", "b", "c"])
    foot = r.boxes["a"][1] - r.boxes["a"][3] / 2
    high = {int(k[1]): foot - min(y for _, y in p) for k, p in zip(r.links, r.paths) if (k[0], k[2]) == ("a", "c")}
    assert high == {n + 2: pytest.approx(.3 + .2 * n, abs=2e-6) for n in range(4)}


def test_the_line_for_a_large_drawing_counts_the_boxes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """TM5: what is drawn counts, also names that stand only in .failed or in a link."""
    out = str(tmp_path / "x.svg")
    Topology(["a1"], [], [(f"d{i}", "no answer") for i in range(200)]).draw(out)
    assert capsys.readouterr().err.startswith(f"draw(): {out} holds 201 devices on ")
    Topology([f"d{i}" for i in range(199)] + ["d1", "d2"], [], []).draw(out)  # a name that stands twice is one box
    assert capsys.readouterr().err == ""


def test_the_line_for_a_large_drawing_comes_before_the_work(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import drawing

    seen = []
    monkeypatch.setattr(drawing, "_picture", lambda *a: seen.append(capsys.readouterr().err) or (b"", []))
    Topology([f"d{i}" for i in range(201)], [], []).draw(str(tmp_path / "x.svg"))
    assert "holds 201 devices on " in seen[0] and capsys.readouterr().err == ""


def test_the_line_for_lost_signs_speaks_of_what_is_drawn(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """TM6 names the text as it is shown, once the file is there. A sign that is cut away is not lost."""
    out = tmp_path / "x.png"
    Topology(["a" * 45 + "\u7db2"], [], []).draw(str(out))
    assert capsys.readouterr().err == ""
    Topology(["\u7db2" + "a" * 45], [], []).draw(str(out))
    assert f"lacks signs of 1 text(s) in {out}, the first '\u7db2{'a' * 36}...'. " in capsys.readouterr().err
    out.unlink()
    monkeypatch.setattr(Path, "write_bytes", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError, match="^full$"):
        Topology(["\u7db2"], [], []).draw(str(out))
    assert capsys.readouterr().err == ""


def test_the_first_lost_port_name_is_the_first_by_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    links = [Link("a1", f"\u7db2{12 - n}", f"b{n}", "1") for n in range(1, 11)]
    Topology(["a1", *(f"b{n}" for n in range(1, 11))], links, []).draw(str(tmp_path / "x.png"))
    assert "lacks signs of 10 text(s) in " in (said := capsys.readouterr().err) and "the first '\u7db22'. " in said


def test_a_lost_sign_is_the_square_of_the_font(tmp_path: Path) -> None:
    """6-41: the picture is the one of the same name written with U+25A1."""
    made = []
    for name in ("a\u7db2b", "a\u25a1b"):
        Topology([name], [], []).draw(str(tmp_path / "x.png"))
        made.append((tmp_path / "x.png").read_bytes())
    assert made[0] == made[1]


def test_the_ip_of_a_neighbour_comes_before_its_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    """6-15: also when the answer gives an IPv6 address first."""
    from bogolang import topology as T
    from bogolang.device import Device
    from bogolang.net import Intf

    v4, v6 = IP("192.0.2.2"), IP("2001:db8::2")
    seen = T.Neighbor("a1", Intf("Gi0/1"), "b1", "Gi0/2", "", v4, "lldp", (v6, v4))
    monkeypatch.setattr(T, "_one", lambda d: [seen])
    t = T.topology([Device(name="a1", ip=IP("192.0.2.1"), platform="iosxe")])
    assert t.addresses == {"a1": (IP("192.0.2.1"),), "b1": (v4, v6)}


def test_the_constructor_keeps_the_dict_it_is_given() -> None:
    """6-14: the field is set as the three others are, with no copy, also when it is empty."""
    given: dict[str, Any] = {}
    assert Topology([], [], [], given).addresses is given


def test_the_file_is_made_while_the_lock_is_held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """6-51: matplotlib finds the font and the looks of a text when the file is made, so that is in the turn too."""
    from matplotlib.figure import Figure

    real, held = Figure.savefig, []

    def told(self: Any, *a: Any, **k: Any) -> Any:
        held.append(rep._LOCK.locked())
        return real(self, *a, **k)

    monkeypatch.setattr(Figure, "savefig", told)
    rep.chart([{"x": 1, "y": 2}], x="x", y="y", path=str(tmp_path / "c.png"))
    Topology(["a1"], [], []).draw(str(tmp_path / "x.png"))
    assert held == [True, True] and not rep._LOCK.locked()


def test_without_port_names_there_is_no_room_for_them() -> None:
    long = "TenGigabitEthernet1/0/1"
    r = lay(named([Link("a1", long, "b1", long)]), ports=False)
    a, b = r.boxes["a1"], r.boxes["b1"]
    assert b[0] - b[2] / 2 - a[0] - a[2] / 2 == pytest.approx(1.35, abs=1e-5) and r.ports == []
