"""The drawing of a topology (DESIGN.md 91.26): the places of boxes, lines and port names, then the file.

_layout() is geometry only: plain Python, no random number, no matplotlib, places in inches with y
growing downwards. The numbers in it are the rulings 6-19 to 6-35 and 6-47 to 6-50.
draw() is the run side of Topology.draw. matplotlib is imported only there, and never pyplot.
"""
from __future__ import annotations

import io
import math
import sys
import warnings
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from bogolang.device import _missing
from bogolang.report import Picture, _turn
from bogolang.topology import Topology, _natural, _usable

_Point = tuple[float, float]
_Rect = tuple[float, float, float, float]  # the middle (x, y), the width, the height
_Ends = tuple[str, str, str, str]  # a device, its port, the other device, its port
_Label = tuple[float, float, float, float, str, int]  # a rectangle, its text, the number of its link

_NAME, _PORT, _TITLE = 7.0, 5.0, 10.0  # points
_LEGEND = "not read"
_BLUE, _GREY = "#1f3864", "#808080"
_LANE = 0.07  # between two lines that go down beside a stack
_FLAT = 0.105  # between the flat ends of the lines of one stacked device
_TOUCH = 1e-6  # less than this over each other is not touching (6-34)


class _Layout(NamedTuple):
    width: float
    height: float
    boxes: dict[str, _Rect]
    links: list[_Ends]
    paths: list[list[_Point]]
    ports: list[_Label]


class _Net(NamedTuple):
    """What the placing needs to know of the whole network. Its numbers count the links of a device."""

    adj: dict[str, list[str]]  # the neighbours by name, never the device itself
    size: dict[str, _Point]  # width and height of a box
    room: dict[tuple[str, str], float]  # the widest pair of port names between two devices, both ways round
    many: Counter[tuple[str, str]]  # the links between two devices, the lower name first
    joined: Counter[str]  # the links to other devices
    loops: Counter[str]  # the links to itself


class _Placed(NamedTuple):
    """The boxes of one part, and what its lines need. On a circle only boxes is filled."""

    boxes: dict[str, _Rect]
    level: dict[str, int]  # the row of a device
    bottom: list[float]  # the lower edge of each row
    stack: dict[str, tuple[str, ...]]  # a stacked device: the devices of its column, top first
    piece: dict[tuple[str, ...], float]  # a column: the flat end of its lines (6-29)
    width: float
    height: float


# --- text (6-20 to 6-25) -------------------------------------------------------------------------

def _width(text: str, size: float) -> float:
    """An estimate on purpose: the same on every system."""
    return sum(1.0 if c in "MWmw@%" or ord(c) > 126 else 0.84 if c.isupper() or c in "#&+<=>^~" else 0.64
               for c in text) * size / 72


def _key(names: Sequence[str]) -> list[tuple[list[object], str]]:
    return [_natural(n) for n in names]


def _by_name(names: Iterable[str]) -> list[str]:
    return sorted(names, key=_natural)


def _plain(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def _shown(name: str) -> str:
    name = _plain(name)
    return name if len(name) <= 40 else name[:37] + "..."


# --- the rows (6-28, 6-47) -----------------------------------------------------------------------

def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def _hops(adj: dict[str, list[str]], starts: Iterable[str]) -> dict[str, int]:
    far = dict.fromkeys(starts, 0)
    todo = deque(far)
    while todo:
        here = todo.popleft()
        for n in adj[here]:
            if n not in far:
                far[n] = far[here] + 1
                todo.append(n)
    return far


def _rows(adj: dict[str, list[str]], part: list[str], named: list[str]) -> list[list[str]] | None:
    """The rows of a part, the top one first. None when it has no centre: a ring, a full mesh."""
    top = set(named)
    if not named:
        total = {n: sum(_hops(adj, [n]).values()) for n in part}
        least = min(total.values())
        top = {n for n in part if total[n] == least}
        if len(top) == len(part) > 2:
            return None
        first = _by_name(top)[0]
        for n in part:  # the twin of the first top device: a second core with one link more or less
            a, b = set(adj[first]) - {n}, set(adj[n]) - {first}
            if len(a & b) >= 2 and 2 * len(a & b) >= len(a | b):
                top.add(n)
    far = _hops(adj, _by_name(top))
    rows: list[list[str]] = [[] for _ in range(max(far.values()) + 1)]
    for n in _by_name(far):
        rows[far[n]].append(n)
    return rows


# --- the places of one part (6-29 to 6-32) -------------------------------------------------------

def _settle(want: list[float], need: list[float]) -> list[float]:
    """The places that keep the order and the distances `need`, with the smallest sum of squares to `want`."""
    shift = [0.0]
    for d in need:
        shift.append(shift[-1] + d)
    blocks: list[tuple[float, int]] = []  # the mean of a run of places that touch, and how many they are
    for w, s in zip(want, shift):
        blocks.append((w - s, 1))
        while len(blocks) > 1 and blocks[-2][0] >= blocks[-1][0]:
            (u, k), (v, c) = blocks[-2:]
            blocks[-2:] = [((u * k + v * c) / (k + c), k + c)]
    flat = [v for v, c in blocks for _ in range(c)]
    return [f + s for f, s in zip(flat, shift)]


def _columns(net: _Net, row: list[str], level: dict[str, int], deep: int) -> list[tuple[str, ...]]:
    """The columns of a row in the order of names. deep: how many end devices may stand one under the other."""
    groups: dict[str, list[str]] = defaultdict(list)
    out: list[tuple[str, ...]] = []
    for n in row:
        up = level[n] > 0 and not net.loops[n] and all(level[m] < level[n] for m in net.adj[n])
        if up and deep > 1:
            groups[net.adj[n][0]].append(n)
        else:
            out.append((n,))
    for g in groups.values():
        g.sort(key=lambda n: (_key(net.adj[n]), _natural(n)))
        out += [tuple(g[i:i + deep]) for i in range(0, len(g), deep)]
    return sorted(out, key=_key)


def _in_rows(net: _Net, rows: list[list[str]], deep: int, named: bool) -> _Placed:
    level = {n: i for i, r in enumerate(rows) for n in r}
    cols = [_columns(net, r, level, deep) for r in rows]
    of = {n: c for line in cols for c in line for n in c}
    stack = {n: c for n, c in of.items() if len(c) > 1}
    piece = {c: max([1.15, *(net.room[m, n] + 0.17 for n in c for m in net.adj[n])]) for c in set(of.values())}
    box = {c: max(net.size[n][0] for n in c) for c in piece}  # the widest box of a column
    wide = {c: box[c] + (piece[c] + _LANE * sum(net.joined[n] for n in c) if len(c) > 1 else 0) for c in piece}

    def apart(a: tuple[str, ...], b: tuple[str, ...]) -> float:
        between = 0.3
        if len(a) == len(b) == 1 and b[0] in net.adj[a[0]]:
            between = max(1.35, net.room[a[0], b[0]] + 0.5)
        return (wide[a] + wide[b]) / 2 + between

    x: dict[tuple[str, ...], float] = {}
    for line in cols:
        at = -(sum(wide[c] for c in line) + 0.3 * (len(line) - 1)) / 2
        for c in line:
            x[c] = at + wide[c] / 2
            at += wide[c] + 0.3

    def look(i: int, other: int) -> None:
        """Place row i, looking at the row `other` just above or below it."""
        want: dict[tuple[str, ...], float] = {}
        for c in cols[i]:
            near = [x[of[m]] for n in c for m in net.adj[n] if level[m] == other]
            want[c] = round(sum(near) / len(near) if near else x[c], 6)
        if not (named and i == 0):  # equal ones keep the order they had
            cols[i].sort(key=lambda c: want[c])
        line = cols[i]
        x.update(zip(line, _settle([want[c] for c in line], [apart(a, b) for a, b in zip(line, line[1:])])))

    for _ in range(6):
        for i in range(1, len(cols)):
            look(i, i - 1)
        for i in range(max(len(cols) - 2, 0), -1, -1):
            look(i, i + 1)
    left = min(x[c] - wide[c] / 2 for c in x)
    span = max(x[c] + wide[c] / 2 for c in x) - left

    # the heights (6-31): over and under each row, the room for the lines beside it
    high = max(net.size[n][1] for n in level)
    tall = {n: max(high, _FLAT * (net.joined[n] - 1) + 0.03) if n in stack else high for n in level}
    over, under = [0.0] * len(cols), [0.0] * len(cols)
    for (a, b), k in net.many.items():
        if a not in level or level[a] != level[b]:
            continue
        i = level[a]
        lo, hi = sorted((x[of[a]], x[of[b]]))
        passed = sum(lo < x[c] < hi for c in cols[i])
        if a == b:
            over[i] = max(over[i], 0.28 + 0.24 * (k - 1))
        elif passed:
            over[i] = max(over[i], 0.25 + 0.05 * passed + 0.2 * (k - 1))
        else:
            over[i] = max(over[i], _LANE * (k - 1) - high / 2)
            under[i] = max(under[i], _LANE * (k - 1) - high / 2)
    boxes: dict[str, _Rect] = {}
    bottom: list[float] = []
    y = 0.0
    for i, line in enumerate(cols):
        y += over[i]
        for c in line:
            at = y
            for n in c:
                w = net.size[n][0]
                mid = x[c] if len(c) == 1 else x[c] + wide[c] / 2 - box[c] + w / 2
                boxes[n] = (mid - left, at + tall[n] / 2, w, tall[n])
                at += tall[n] + 0.14
        bottom.append(y + max(sum(tall[n] + 0.14 for n in c) - 0.14 for c in line))
        y = bottom[i] + under[i] + max(1.3, min(0.09 * span, 4.0))
    return _Placed(boxes, level, bottom, stack, piece, span, bottom[-1])


def _on_circle(net: _Net, part: list[str]) -> _Placed:
    order: dict[str, None] = {}  # the walk: always to the first neighbour by name not yet visited
    todo = [part[0]]
    while todo:
        n = todo.pop()
        if n not in order:
            order[n] = None
            todo += [m for m in reversed(net.adj[n]) if m not in order]
    w, h = max(net.size[n][0] for n in part), max(net.size[n][1] for n in part)
    room = max(net.room[n, m] for n in part for m in net.adj[n])
    turn = 2 * math.pi / len(order)
    r = max(1.5, (w + max(1.0, room + 0.3)) / (2 * math.sin(turn / 2)))
    boxes = {n: (r * math.sin(i * turn), -r * math.cos(i * turn), net.size[n][0], h) for i, n in enumerate(order)}
    return _Placed(boxes, {}, [], {}, {}, 0.0, 0.0)


# --- lines (6-33) --------------------------------------------------------------------------------

def _curve(p: _Point, m: _Point, q: _Point) -> list[_Point]:
    return [((1 - t) ** 2 * p[0] + 2 * t * (1 - t) * m[0] + t * t * q[0],
             (1 - t) ** 2 * p[1] + 2 * t * (1 - t) * m[1] + t * t * q[1]) for t in (i / 16 for i in range(17))]


def _bow(p: _Point, q: _Point, by: float) -> list[_Point]:
    """From p to q, its middle pushed aside by `by`, square to the line."""
    if not by:
        return [p, q]
    dx, dy = q[0] - p[0], q[1] - p[1]
    d = math.hypot(dx, dy)
    return _curve(p, ((p[0] + q[0]) / 2 - dy / d * by * 2, (p[1] + q[1]) / 2 + dx / d * by * 2), q)


def _push(p: _Point, q: _Point, by: float) -> list[_Point]:
    """The same, pushed along x only: the line stays between its two rows."""
    return _curve(p, ((p[0] + q[0]) / 2 - by * 2, (p[1] + q[1]) / 2), q) if by else [p, q]


def _leave(path: list[_Point], b: _Rect) -> list[_Point]:
    """The part of a line from the middle of box b that lies outside it, from the edge on."""
    i = next(i for i, p in enumerate(path) if abs(p[0] - b[0]) > b[2] / 2 or abs(p[1] - b[1]) > b[3] / 2)
    (x0, y0), (x1, y1) = path[i - 1], path[i]
    dx, dy = x1 - x0, y1 - y0
    t = min((mid + math.copysign(half, d) - at) / d
            for mid, half, at, d in ((b[0], b[2] / 2, x0, dx), (b[1], b[3] / 2, y0, dy)) if d)
    return [(x0 + dx * t, y0 + dy * t), *path[i:]]


def _length(path: list[_Point]) -> float:
    return sum(math.dist(p, q) for p, q in zip(path, path[1:]))


def _along(path: list[_Point], d: float) -> _Point:
    for p, q in zip(path, path[1:]):
        s = math.dist(p, q)
        if s and d <= s:
            return p[0] + (q[0] - p[0]) * d / s, p[1] + (q[1] - p[1]) * d / s
        d -= s
    return path[-1]


def _lines(net: _Net, at: _Placed, links: list[_Ends]) -> tuple[list[list[_Point]], dict[int, list[_Label]]]:
    """The line of each link, and the port names whose places are fixed (6-34, 1), by link."""
    paths: list[list[_Point]] = []
    fixed: dict[int, list[_Label]] = {}
    seen: Counter[tuple[str, str]] = Counter()  # the links already drawn between two devices
    lane: Counter[str] = Counter()  # the same, to a stacked device

    def names(num: int, *some: tuple[float, float, str]) -> None:
        fixed[num] = [(x, y, _width(t, _PORT), 0.085, t, num) for x, y, t in some if t]

    for num, (a, ap, b, bp) in enumerate(links):
        i, k = seen[_pair(a, b)], net.many[_pair(a, b)]
        seen[_pair(a, b)] += 1
        A, B = at.boxes[a], at.boxes[b]
        aw, bw = _width(ap, _PORT) / 2, _width(bp, _PORT) / 2
        by = (i - (k - 1) / 2) * min(0.26, 1.04 / max(k - 1, 1))
        if a == b:  # a square loop over the box
            foot, half = A[1] - A[3] / 2, 0.2 + 0.08 * i
            top = foot - 0.28 - 0.24 * i
            lo, hi = A[0] - half, A[0] + half
            paths.append([(lo, foot), (lo, top), (hi, top), (hi, foot)])
            names(num, (lo - aw - 0.04, top, ap), (hi + bw + 0.04, top, bp))
        elif not at.level:  # on a circle
            paths.append(_leave(_leave(_bow(A[:2], B[:2], by), A)[::-1], B)[::-1])
        elif at.level[a] != at.level[b]:
            down = at.level[a] < at.level[b]
            U, D, low = (A, B, b) if down else (B, A, a)
            start = [(U[0], U[1] + U[3] / 2), (U[0], at.bottom[at.level[a if down else b]])]
            if start[1][1] - start[0][1] <= 1e-9:
                start.pop()
            if low in at.stack:
                col = at.stack[low]
                piece, edge = at.piece[col], D[0] - D[2] / 2
                before = sum(net.joined[n] for n in col[:col.index(low)])
                x = edge - piece - (before + lane[low] + 0.5) * _LANE
                y = D[1] + (lane[low] - (net.joined[low] - 1) / 2) * _FLAT
                lane[low] += 1
                first = at.boxes[col[0]]
                path = [*start, (x, first[1] - first[3] / 2 - 0.12), (x, y), (edge, y)]
                (up_text, up_w), (low_text, low_w) = ((ap, aw), (bp, bw)) if down else ((bp, bw), (ap, aw))
                names(num, (edge - piece + 0.02 + up_w, y, up_text), (edge - 0.05 - low_w, y, low_text))
            else:
                path = start[:-1] + _push(start[-1], (D[0], D[1] - D[3] / 2), by)
            paths.append(path if down else path[::-1])
        else:  # in one row
            s = 1 if A[0] < B[0] else -1
            row = {at.stack.get(n, (n,)) for n, lev in at.level.items() if lev == at.level[a]}
            passed = sum(min(A[0], B[0]) < at.boxes[c[0]][0] < max(A[0], B[0]) for c in row)
            u, v = (A[0] + s * A[2] / 2, A[1]), (B[0] - s * B[2] / 2, B[1])
            if passed:  # over the boxes between them
                paths.append(_bow((A[0], A[1] - A[3] / 2), (B[0], B[1] - B[3] / 2),
                                  -s * (0.25 + 0.05 * passed + 0.2 * i)))
            elif k > 1:  # flat lines, one under the other
                off = (i - (k - 1) / 2) * 0.14
                paths.append([u, (u[0] + s * 0.14, u[1] + off), (v[0] - s * 0.14, v[1] + off), v])
                names(num, (u[0] + s * (0.17 + aw), u[1] + off, ap), (v[0] - s * (0.17 + bw), v[1] + off, bp))
            else:
                paths.append([u, v])
    return paths, fixed


# --- port names (6-34) ---------------------------------------------------------------------------

def _touch(a: _Rect, b: _Rect) -> bool:
    return (a[2] + b[2]) / 2 - abs(a[0] - b[0]) > _TOUCH and (a[3] + b[3]) / 2 - abs(a[1] - b[1]) > _TOUCH


def _crosses(path: list[_Point], r: _Rect) -> bool:
    """Whether the line passes over the rectangle."""
    for p, q in zip(path, path[1:]):
        t0, t1 = 0.0, 1.0  # the part of the piece p-q that is inside, in x and then in y
        for d, off, half in ((q[0] - p[0], r[0] - p[0], r[2] / 2 - _TOUCH), (q[1] - p[1], r[1] - p[1], r[3] / 2 - _TOUCH)):
            if d:
                a, b = sorted(((off - half) / d, (off + half) / d))
                t0, t1 = max(t0, a), min(t1, b)
            elif abs(off) >= half:
                t1 = -1.0
        if t1 - t0 > 1e-9:
            return True
    return False


def _port_names(boxes: dict[str, _Rect], links: list[_Ends], paths: list[list[_Point]],
                fixed: dict[int, list[_Label]]) -> list[_Label]:
    out = [label for some in fixed.values() for label in some]
    beside: dict[str, list[int]] = defaultdict(list)  # the links of a device: its port names keep off their lines
    for num, (a, _, b, _) in enumerate(links):
        beside[a].append(num)
        if b != a:  # a self link is one line
            beside[b].append(num)
    cells: dict[_Point, list[_Rect]] = defaultdict(list)  # what is already taken, by square of one inch

    def squares(r: _Rect) -> list[_Point]:
        return [(i, j) for i in range(math.floor(r[0] - r[2] / 2), math.floor(r[0] + r[2] / 2) + 1)
                for j in range(math.floor(r[1] - r[3] / 2), math.floor(r[1] + r[3] / 2) + 1)]

    def take(r: _Rect) -> None:
        for s in squares(r):
            cells[s].append(r)

    for r in [*boxes.values(), *(label[:4] for label in out)]:
        take(r)
    for num, (a, ap, b, bp) in enumerate(links):
        for name, text, path in () if num in fixed else ((a, ap, paths[num]), (b, bp, paths[num][::-1])):
            if not text:
                continue
            w, most = _width(text, _PORT), 0.46 * _length(path)
            tries: list[tuple[tuple[int, int], _Rect]] = []
            for i in range(14):
                d = min(0.2 + 0.11 * i, most)
                x, y = _along(path, d)
                look = (x, y, w + 0.03, 0.1)
                bad = sum(_touch(look, o) for o in {o for s in squares(look) for o in cells[s]})
                tries.append(((bad, sum(_crosses(paths[o], look) for o in beside[name] if o != num)), (x, y, w, 0.085)))
                if tries[-1][0] == (0, 0) or d == most:
                    break
            best = min(tries, key=lambda t: t[0])[1]  # min gives the first of equal ones
            out.append((*best, text, num))
            take(best)
    return out


# --- the page (6-27, 6-35) -----------------------------------------------------------------------

def _layout(nodes: Iterable[str], links: Iterable[Sequence[str]], lines: dict[str, Sequence[str]] | None,
            ports: bool, top: Sequence[str] | None = None) -> _Layout:
    """The places of a network, in inches. lines: the address texts of a box, by name. top: already checked."""
    lines, wanted = lines or {}, set(top or ())
    ordered = sorted((min((a, x, b, y), (b, y, a, x), key=_key) for a, x, b, y in links), key=_key)
    names = _by_name({*nodes, *(k[0] for k in ordered), *(k[2] for k in ordered)})
    texts = [(a, _shown(x) if ports else "", b, _shown(y) if ports else "") for a, x, b, y in ordered]
    near: dict[str, set[str]] = {n: set() for n in names}
    room: dict[tuple[str, str], float] = defaultdict(float)
    many = Counter(_pair(a, b) for a, _, b, _ in texts)
    count: Counter[str] = Counter()
    loops: Counter[str] = Counter()
    for a, x, b, y in texts:
        if a == b:
            loops[a] += 1
            continue
        near[a].add(b)
        near[b].add(a)
        count.update((a, b))
        room[a, b] = room[b, a] = max(room[a, b], _width(x, _PORT) + _width(y, _PORT))
    size = {}
    for n in names:
        more = lines.get(n, ())
        w = max([_width(_shown(n), _NAME), *(_width(t, _PORT) for t in more)]) + 0.16
        size[n] = (max(w, 0.48 + 0.16 * (loops[n] - 1)) if loops[n] else w, 0.24 + 0.1 * len(more))
    net = _Net({n: _by_name(near[n]) for n in names}, size, room, many, count, loops)

    parts: list[list[str]] = []
    left = dict.fromkeys(n for n in names if near[n] or loops[n])
    alone = [n for n in names if n not in left]
    while left:
        parts.append(_by_name(_hops(net.adj, [next(iter(left))])))
        for n in parts[-1]:
            del left[n]
    parts.sort(key=lambda p: (-len(p), _natural(p[0])))
    where = {n: i for i, p in enumerate(parts) for n in p}
    mine: list[list[int]] = [[] for _ in parts]
    for num, k in enumerate(texts):
        mine[where[k[0]]].append(num)

    done: list[tuple[dict[str, _Rect], list[int], list[list[_Point]], list[_Label]]] = []
    for part, nums in zip(parts, mine):
        rows = [part] if len(part) == 1 else _rows(net.adj, part, [n for n in part if n in wanted])
        if rows is None:
            placed = _on_circle(net, part)
        else:
            for deep in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32):
                placed = _in_rows(net, rows, deep, any(n in wanted for n in part))
                if placed.width <= 14 or placed.width <= 1.8 * placed.height:
                    break
        own = [texts[i] for i in nums]
        paths, fixed = _lines(net, placed, own)
        done.append((placed.boxes, nums, paths, _port_names(placed.boxes, own, paths, fixed)))
    if alone:  # the devices with no link: a block of their own, after the parts
        w, h = max(size[n][0] for n in alone) + 0.4, max(size[n][1] for n in alone)
        k6 = len(alone) if len(alone) <= 6 else 3 * math.ceil(math.sqrt(len(alone) / 3))
        done.append(({n: (i % k6 * w, i // k6 * (h + 0.3), size[n][0], h) for i, n in enumerate(alone)}, [], [], []))

    edges: list[_Rect] = []  # of each part: left, top, right, bottom
    for boxes, _, paths, labels in done:
        rects = [*boxes.values(), *(t[:4] for t in labels), *((x, y, 0.0, 0.0) for p in paths for x, y in p)]
        edges.append((min(r[0] - r[2] / 2 for r in rects), min(r[1] - r[3] / 2 for r in rects),
                      max(r[0] + r[2] / 2 for r in rects), max(r[1] + r[3] / 2 for r in rects)))
    shelf = max([e[2] - e[0] for e in edges]
                + [math.sqrt(2 * sum((e[2] - e[0]) * (e[3] - e[1]) for e in edges))])
    across = down = tall = width = 0.0
    all_boxes: dict[str, _Rect] = {}
    all_paths: list[list[_Point]] = [[] for _ in texts]
    all_ports: list[_Label] = []
    for (boxes, nums, paths, labels), edge in zip(done, edges):
        wide, high = edge[2] - edge[0], edge[3] - edge[1]
        if across and across + wide > shelf + 1e-9:
            across, down, tall = 0.0, down + tall + 0.8, 0.0
        dx, dy = across - edge[0] + 0.3, down - edge[1] + 0.3
        for n, r in boxes.items():
            all_boxes[n] = (round(r[0] + dx, 6), round(r[1] + dy, 6), round(r[2], 6), round(r[3], 6))
        for num, path in zip(nums, paths):
            all_paths[num] = [(round(u + dx, 6), round(v + dy, 6)) for u, v in path]
        all_ports += [(round(u + dx, 6), round(v + dy, 6), round(w, 6), h, t, nums[i] + 1)
                      for u, v, w, h, t, i in labels]
        width, across, tall = max(width, across + wide), across + wide + 0.8, max(tall, high)
    return _Layout(round(width + 0.6, 6), round(down + tall + 0.6, 6), all_boxes, ordered, all_paths, all_ports)


# --- the picture (6-36 to 6-46) ------------------------------------------------------------------

def _page(at: _Layout, title: str, legend: bool) -> tuple[float, float, float]:
    """The width and the height of the page, and the band of the title over the drawing."""
    band = 0.4 if title else 0.0
    width = max(at.width, _width(title, _TITLE) + 0.6 if title else 0.0,
                _width(_LEGEND, _NAME) + 1.05 if legend else 0.0)
    return width, at.height + band + (0.3 if legend else 0.0), band


def _picture(at: _Layout, kind: str, title: str, lines: dict[str, Sequence[str]],
             dashed: set[str]) -> tuple[bytes, list[str]]:
    """The bytes of the file, and the texts that hold a sign the font lacks (6-41)."""
    try:
        import matplotlib  # type: ignore[import-not-found,unused-ignore]
        from matplotlib import font_manager
        from matplotlib.backends.backend_agg import FigureCanvasAgg  # type: ignore[import-not-found,unused-ignore]
        # by name: matplotlib finds it by a name made at run time, which the packer cannot see
        from matplotlib.backends.backend_svg import FigureCanvasSVG  # type: ignore[import-not-found,unused-ignore]
        from matplotlib.figure import Figure  # type: ignore[import-not-found,unused-ignore]
        from matplotlib.patches import FancyBboxPatch  # type: ignore[import-not-found,unused-ignore]
    except ImportError:
        raise _missing("matplotlib") from None
    width, height, band = _page(at, title, bool(dashed))
    with _turn(), warnings.catch_warnings(), matplotlib.rc_context():
        warnings.filterwarnings("ignore", message=r"Glyph .* missing from font")
        matplotlib.rcdefaults()
        matplotlib.rcParams.update({"svg.fonttype": "none", "svg.hashsalt": "bogolang"})
        font: Any = font_manager.get_font(font_manager.findfont("DejaVu Sans"))
        have = font.get_charmap()

        def drawable(t: str) -> str:
            return t if kind == "svg" else "".join(c if ord(c) in have else "\u25a1" for c in t)

        texts = [title, *(_shown(n) for n in _by_name(at.boxes)), *_by_name({p[4] for p in at.ports})]
        lost = [t for t in dict.fromkeys(texts) if drawable(t) != t]
        fig: Any = Figure(figsize=(width, height))
        (FigureCanvasSVG if kind == "svg" else FigureCanvasAgg)(fig)  # these draw to a file only: no window
        ax = fig.add_axes((0, 0, 1, 1))
        ax.set_axis_off()
        ax.set_xlim(0, width)
        ax.set_ylim(height - band, -band)

        def write(x: float, y: float, t: str, size: float, ink: str, **more: Any) -> None:
            ax.text(x, y, drawable(t), **{"fontsize": size, "color": ink, "ha": "center", "va": "center",
                    "zorder": 4, "family": "DejaVu Sans", "parse_math": False, **more})

        def box(x: float, y: float, w: float, h: float, name: str, off: bool) -> None:
            ax.add_patch(FancyBboxPatch((x - w / 2 + 0.04, y - h / 2 + 0.04), w - 0.08, h - 0.08,
                                        boxstyle="round,pad=.04", fc="white" if off else _BLUE, ec=_BLUE,
                                        ls="--" if off else "-", zorder=3, gid=name))

        for num, path in enumerate(at.paths, 1):
            ax.plot([p[0] for p in path], [p[1] for p in path], color=_GREY, lw=0.7, zorder=1, gid=f"link-{num}")
        for x, y, _, _, t, _ in at.ports:
            write(x, y, t, _PORT, "black", zorder=2, bbox={"fc": "white", "ec": "none", "pad": 0.4})
        for n, (x, y, w, h) in at.boxes.items():
            off, more = n in dashed, lines.get(n, ())
            ink = _BLUE if off else "white"
            box(x, y, w, h, "device-" + _plain(n), off)
            y -= 0.05 * len(more)
            write(x, y, _shown(n), _NAME, ink)
            for i, t in enumerate(more):
                write(x, y + 0.12 + 0.1 * i, t, _PORT, ink)
        if title:
            write(0.3, 0.3 - band, title, _TITLE, _BLUE, ha="left")
        if dashed:
            box(0.475, at.height, 0.35, 0.16, "legend", True)
            write(0.75, at.height, _LEGEND, _NAME, _BLUE, ha="left")
        made = io.BytesIO()
        fig.savefig(made, format=kind, dpi=110, metadata={"Date": None} if kind == "svg" else None)
    return made.getvalue(), lost


def _address_lines(t: Topology) -> dict[str, Sequence[str]]:
    """The first IPv4 and the first IPv6 address of each device that a person can use (6-42)."""
    out: dict[str, Sequence[str]] = {}
    field = getattr(t, "addresses", None)  # a class of the program may have none, or its own (DESIGN.md 91.26, 11)
    for name, known in field.items() if isinstance(field, dict) else ():
        out[name] = [str(a) for v in (4, 6) for a in [a for a in known if a.version == v and _usable(a)][:1]]
    return out


def draw(t: Topology, path: str, title: str, ports: bool, addresses: bool, top: list[str] | None) -> Picture:
    """The run side of Topology.draw."""
    ending = Path(path).suffix.lower()
    if ending not in (".png", ".svg"):
        raise ValueError(f"'{path}': a topology is drawn as .png or .svg. For .json, .csv or .dot use save.")
    dashed = {n for n, _ in t.failed}
    drawn = {*t.nodes, *(k[0] for k in t.links), *(k[2] for k in t.links), *dashed}
    if not drawn:
        raise ValueError("draw: the topology holds no device. There is nothing to draw.")
    if top is not None:
        wrong: list[object] = [n for n in top if not isinstance(n, str)] if isinstance(top, (list, tuple)) else [top]
        if wrong:
            raise ValueError('draw: top takes a list of device names, such as ["core-sw1", "core-sw2"], '
                             f"not {wrong[0]!r}.")
        for n in top:
            if n not in drawn:
                raise ValueError(f"draw: '{n}' in top is not a device of this topology.")
    if not Path(path).parent.is_dir():
        raise FileNotFoundError(f"The folder of '{path}' does not exist.")
    if Path(path).is_dir():
        raise IsADirectoryError(f"'{path}' is a folder, not a picture file.")
    lines = _address_lines(t) if addresses else {}
    at = _layout(drawn, t.links, lines, ports, top)
    if len(at.boxes) > 200 or max(at.width, at.height) > 40.0:
        print(f"draw(): {path} holds {len(at.boxes)} devices on {at.width:.0f} x {at.height:.0f} inches. "
              "Its names can be read on a screen with zoom, not on paper.", file=sys.stderr)
    made, lost = _picture(at, ending[1:], _plain(title), lines, dashed)
    Path(path).write_bytes(made)
    if lost and ending == ".png":
        print(f"draw(): the font of a .png lacks signs of {len(lost)} text(s) in {path}, the first '{lost[0]}'. "
              "They show as empty squares. An .svg keeps them.", file=sys.stderr)
    return Picture(path)
