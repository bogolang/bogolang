"""Written.forward, the place in the Python text of a place in the source (DESIGN.md 89.5, 89.21
proof B). Its rule: for every copied sign p, place(forward(p)) gives p back, and the Python text
holds the same sign there. A sign inside a written piece goes to the first sign of a piece that
holds it; a sign written as nothing goes to the start of its line.

Light on memory: the 13 examples and every 4th file of the conformance set, parsed only. The full
proof of part 1 ran on 462 files."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang.parser import parse
from bogolang.writer import write

REPO = Path(__file__).resolve().parent.parent
FILES = sorted((REPO / "examples").glob("*/*.bogo")) + sorted((REPO / "conformance").rglob("*.bogo"))[::4]
MADE = ('edition 2027\n"""Résumé 😀."""\n\n\nclass Unicode:\n    @staticmethod\n'
        '    def main(args: list[str]) -> None:\n        café: str = "état 😀"  # é\n'
        '        débit: Rate = 20Mbps\n        print(f"{café} {débit} {192.0.2.1} 😀 {débit > 1Mbps}")\n'
        '        for n in [1, 2]\twhere n > 1\tparallel 2:  # é\n            print(n)\n'
        '        wait until 1 < 2 timeout 1s every 10ms\n'
        '        for h in [192.0.2.1,\n                  192.0.2.2] where h != 192.0.2.9 \\\n'
        '                parallel 2:\n            print(h)\n')


def _prove(text: str) -> tuple[int, int, int]:
    w = write(parse(text))
    py = w.text.split("\n")
    copied = {(sl, sc + k) for line in w._segs for start, end, fixed, sl, sc in line if fixed is None
              for k in range(end - start)}
    counts = [0, 0, 0]
    for n, line in enumerate(w.lines, start=1):
        for c in range(len(line)):
            q = w.forward(n, c)
            r = w.place(*q)
            if (n, c) in copied:
                counts[0] += 1
                assert (r.line, r.col) == (n, c), (n, c, q, r)
                assert py[q[0] - 1][q[1]] == line[c], (n, c, q)
            elif (r.line, r.col) <= (n, c) < (r.end_line, r.end_col) and q[1] < len(py[q[0] - 1]):
                counts[1] += 1  # inside a written piece: the first sign of the piece
                assert w.place(q[0], q[1] - 1) != r or q[1] == 0, (n, c, q)
            else:
                counts[2] += 1  # written as nothing: the start of its line
                assert q == (n, 0), (n, c, q, r)
    return counts[0], counts[1], counts[2]


@pytest.mark.parametrize("path", FILES, ids=[str(p.relative_to(REPO)) for p in FILES])
def test_forward_gives_each_copied_sign_back(path: Path) -> None:
    copied, _, _ = _prove(path.read_text(encoding="utf-8-sig").replace("\r\n", "\n"))
    assert copied > 0


def test_forward_with_tabs_signs_outside_ascii_and_a_header_over_lines() -> None:
    copied, inside, nothing = _prove(MADE)
    assert copied and inside and nothing  # the edition line is written as nothing


def test_forward_on_the_written_pieces() -> None:
    w = write(parse(MADE))
    py = w.text.split("\n")
    assert w.forward(1, 3) == (1, 0)  # the edition line
    line = w.lines[8].index("20Mbps")
    q = w.forward(9, line + 3)  # inside a literal: the first sign of what it is written as
    assert py[q[0] - 1][q[1]:].startswith("Rate(")
    wait = w.lines[12].index("timeout")
    q = w.forward(13, wait)  # a word of a header: the first sign of its helper form
    assert py[q[0] - 1][q[1]:].startswith("__bogo_wait__(")
