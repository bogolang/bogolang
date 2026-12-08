"""New statements (DESIGN.md 3.3, 6.1, 6.5), written from the step 4 rules, not the code.

No program here contacts any address. Every statement is tested with plain values,
local functions and time.sleep.

The programs are in the class form (DESIGN.md 53.4, 56): the statements stand in main.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from conftest import PROJECT, build_and_run, in_main, make_build, show, where


def _names_line(out: str, line: int, name: str = "main.bogo") -> bool:
    """True when the output points at name and line, as a traceback or as file:line."""
    return re.search(rf'{re.escape(name)}["\']?(?:, line |:){line}\b', out) is not None


def _run(tmp_path: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Like conftest.run_prog, with extra environment variables and no keyboard (stdin is empty)."""
    root = tmp_path / "src"
    gen = tmp_path / "gen"
    full = {k: v for k, v in os.environ.items() if k not in ("BOGO_NOW", "BOGO_YES")}
    full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), full.get("PYTHONPATH")]))
    full["PYTHONIOENCODING"] = "utf-8"
    full.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "bogolang._exec", str(root), str(gen), str(root / "main.bogo"), *args],
        cwd=tmp_path,
        env=full,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _lines(out: str) -> list[str]:
    return [s.strip() for s in out.splitlines() if s.strip()]


def _build_ok(tmp_path: Path, text: str) -> None:
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)


# Line numbers below: with in_main and an empty top, line k of the body is line k + 4 of the
# program. Each line of top adds one.

# Rule 1: where keeps only the items whose condition is true.

def test_rule1_where_filters_items_and_tuple_targets(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        nums: list[int] = [1, 2, 3, 4, 5, 6]
        for n in nums where n % 2 == 0:
            print("even", n)
        pairs: list[tuple[int, int]] = [(1, 2), (3, 1), (2, 5), (4, 4)]
        for a, b in pairs where a < b:
            print("pair", a, b)
        total = 0
        for k in nums:
            total += k
        print("total", total, k)
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["even 2", "even 4", "even 6", "pair 1 2", "pair 2 5", "total 21 6"], p.stdout


# Rule 2: parallel.

def test_rule2_parallel_scope_outside_reads_append_and_continue(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        nums: list[int] = [1, 2, 3, 4]
        factor = 10
        results: list[int] = []
        for n in nums parallel 4:
            if n == 2:
                continue
            mine = n
            time.sleep(0.05 * (5 - n))
            results.append(mine * factor)
            print("run", n, mine)
        print(sorted(results))
        print("mine" in dir(), "n" in dir())
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    # mine stays per run: a shared one would be overwritten by the other runs while sleeping.
    # In main, dir() lists the names of main: neither the loop name nor mine is one of them.
    assert _lines(p.stdout) == ["run 1 1", "run 3 3", "run 4 4", "[10, 30, 40]", "False False"], p.stdout


def test_rule2_break_and_return_refused_on_their_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        nums: list[int] = [1, 2, 3]
        for n in nums parallel 2:
            if n == 2:
                break

        def first(xs: list[int]) -> int:
            for x in xs parallel 2:
                return x
            return 0

        for n2 in nums parallel 2:
            for k in range(3):
                if k == 1:
                    break
        for n3 in nums where n3 > 1 parallel 1:
            break
        """)})
    assert not b.ok
    assert where(b) == {("main.bogo", 8), ("main.bogo", 12), ("main.bogo", 20)}, show(b)


# DESIGN.md 76.21 C (reference 8.1.4): a name given a value in a parallel block and read after the
# loop gets a warning at its first reading. Read through the front and the rule alone: no type check.

def _read_after(body: str) -> list[tuple[int, int, int, str]]:
    import ast

    from bogolang.checker import _parallel_reads
    from bogolang.reader import source_of

    s = source_of(Path("main.bogo"), in_main(body))
    return [(d.line - 4, d.col - 8, d.end_col - 8, d.message) for d in _parallel_reads(Path("main.bogo"), ast.parse(s.text), s)]


def _said(body: str) -> list[tuple[int, int, str, int]]:
    """(line in the body, column from 1 in the body, name, line of the loop) of each warning."""
    out = []
    for line, col, _, msg in _read_after(body):
        m = re.match(r'"(\w+)" is read after the parallel loop of line (\d+), but the value its block gave it is not kept$', msg)
        assert m, msg
        out.append((line, col, m[1], int(m[2]) - 4))
    return out


_LOOP = "for a in [1, 2] parallel 2:\n"


def test_c_each_form_of_giving_a_value_is_warned() -> None:
    forms = {"y = a": "y", "y: int = a": "y", "y = 0\n    y += a": "y", "for y in [a]:\n        pass": "y",
             "with open('f') as y:\n        pass": "y", "if (y := a):\n        pass": "y", "import json as y": "y",
             "import os.path": "os", "def y() -> None:\n        pass": "y", "class y:\n        pass": "y",
             "try:\n        pass\n    except ValueError as y:\n        pass": "y",
             "match a:\n        case y:\n            pass": "y"}
    for form, name in forms.items():
        body = _LOOP + "    " + form + f"\nprint({name})"
        last = body.count("\n") + 1
        assert _said(body) == [(last, 7, name, 1)], form


def test_c_the_loop_name_and_its_place_and_words() -> None:
    got = _read_after(_LOOP + "    pass\nx = 1\nprint(x, a)")
    assert got == [(4, 10, 10, '"a" is read after the parallel loop of line 5, but the value its block gave it is not kept')]


def test_c_the_hint_says_what_to_do() -> None:
    from bogolang.checker import READ_AFTER_HINT

    assert "add to it" in READ_AFTER_HINT and "last_failures()" in READ_AFTER_HINT and "next edition" in READ_AFTER_HINT


def test_c_no_warning_in_the_certain_cases_only() -> None:
    quiet = [
        "s: list[int] = []\n" + _LOOP + "    s.append(a)\nprint(s)",  # a list from outside, added to
        _LOOP + "    y = 1\ny = 5\nprint(y)",  # a new value given before the reading
        _LOOP + "    y = 1\nif args:\n    y = 3\nprint(y)",  # on one branch only (ruling 5)
        _LOOP + "    y = 1\nfor y in [3]:\n    pass\nprint(y)",  # a plain for
        _LOOP + "    y = 1\nwith open('f') as y:\n    pass\nprint(y)",  # a with
        _LOOP + "    y = 1\nfor y in [1]: print(y)",  # the target is given before the body reads it
        _LOOP + "    y = 1\nf = lambda: y",  # a lambda may never run (ruling 4)
        _LOOP + "    y = 1\ndef g() -> None:\n    print(y)",  # nor a nested def
        "while True:\n    print(y)\n    " + _LOOP.replace("\n", "\n    ") + "    y = 1\n    break",  # before the loop
        _LOOP + "    y = 1\ndel y",  # del gives no value
        _LOOP + "    y = 1\nprint([y for y in [2]])",  # the comprehension's own y
        _LOOP + "    y = 1\nfor b in [1] parallel 2:\n    y = 2\n    print(y)",  # the later block's own y
        _LOOP + "    print(a)\nprint('done')",  # read inside the block only
    ]
    for body in quiet:
        assert _said(body) == [], body


def test_c_the_rulings_of_the_designer() -> None:
    two = _LOOP + "    y = 1\nfor b in [1] parallel 2:\n    y = 2\nprint(y)"
    assert _said(two) == [(5, 7, "y", 1), (5, 7, "y", 3)]  # ruling 2: one for each loop
    assert _said(_LOOP + "    y = 1\nfor e in [y] parallel 2:\n    pass") == [(3, 11, "y", 1)]  # ruling 3: a header
    assert _said(_LOOP + "    y = 1\ny += 1") == [(3, 1, "y", 1)]  # ruling 6
    assert _said(_LOOP + "    y = 1\ny = y + 1") == [(3, 5, "y", 1)]  # read before it is given
    nested = _LOOP + "    for b in [1] parallel 2:\n        y = 1\n    print(y)"
    assert _said(nested) == [(4, 11, "y", 2)]  # ruling 7
    assert _said(_LOOP + "    y = 1\nprint(y)\nprint(y)") == [(3, 7, "y", 1)]  # the first reading only
    assert _said(_LOOP + "    y = 1\nprint([z for z in [y] where z])") == [(3, 20, "y", 1)]


def test_c_global_and_nonlocal_get_no_warning() -> None:
    assert _said(_LOOP + "    global y\n    y = 1\nprint(y)") == []
    assert _said("h = 0\ndef inner() -> None:\n    " + _LOOP.replace("\n", "\n    ")
                 + "    nonlocal h\n        h = a\n    print(h)") == []


def test_c_the_check_gives_it_as_a_warning_and_the_program_is_ok(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(_LOOP + "    y = a\nprint(y)\n")})
    assert b.ok, show(b)
    assert where(b, "warning") == {("main.bogo", 7)}, show(b)


def test_rule2_output_held_per_run_and_shown_in_list_order(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["a1", "b2", "c3", "d4"]
        delays: dict[str, float] = {"a1": 0.6, "b2": 0.4, "c3": 0.2, "d4": 0.0}
        for n in names parallel 4:
            print("start", n)
            time.sleep(delays[n])
            print("end", n)
        print("after")
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    want: list[str] = []
    for n in ["a1", "b2", "c3", "d4"]:
        want += [f"start {n}", f"end {n}"]
    assert _lines(p.stdout) == want + ["after"], p.stdout


def test_rule2_runs_really_at_the_same_time(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        nums: list[int] = [1, 2, 3, 4]
        start = time.monotonic()
        for n in nums parallel 4:
            time.sleep(0.5)
        elapsed = time.monotonic() - start
        print("elapsed", elapsed)
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    m = re.search(r"elapsed ([0-9.]+)", p.stdout)
    assert m, p.stdout
    assert 0.45 <= float(m.group(1)) < 1.5, p.stdout


def test_rule2_failures_stop_one_run_and_last_failures_lists_them(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["alpha", "bravo", "charlie", "delta"]
        for n in names parallel 4:
            print("clean", n)
        print("count", len(last_failures()))
        for m in names parallel 4:
            if m == "bravo":
                raise ValueError("boom " + m)
            if m == "delta":
                raise KeyError(m)
            print("ran", m)
        for f in last_failures():
            print("failed", f.item, f.kind, "boom" in f.error)
        print("end")
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    out = _lines(p.stdout)
    assert out == ["clean alpha", "clean bravo", "clean charlie", "clean delta", "count 0",
                   "ran alpha", "ran charlie",
                   "failed bravo ValueError True", "failed delta KeyError False", "end"], p.stdout


def test_rule2_unread_failures_give_a_summary_and_exit_1(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["alpha", "bravo", "charlie", "delta"]
        for m in names parallel 2:
            if m == "bravo" or m == "delta":
                raise ValueError("boom")
            print("ran", m)
        print("after")
        """)})
    assert p.returncode == 1, p.stdout + p.stderr
    assert _lines(p.stdout) == ["ran alpha", "ran charlie", "after"], p.stdout
    assert "bravo" in p.stderr and "delta" in p.stderr, p.stderr


def test_rule2_parallel_1_is_sequential_with_the_same_rules(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        names: list[str] = ["a1", "b2", "c3", "d4"]
        active: list[int] = []
        most: list[int] = [0]
        for n in names parallel 1:
            if n == "c3":
                continue
            active.append(1)
            most.append(len(active))
            mine = n
            time.sleep(0.05)
            active.pop()
            if n == "b2":
                raise ValueError("bad " + mine)
            print("ran", n, mine)
        print("most", max(most))
        print("mine" in dir(), "n" in dir())
        for f in last_failures():
            print("failed", f.item, f.kind)
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["ran a1 a1", "ran d4 d4", "most 1", "False False",
                                "failed b2 ValueError"], p.stdout


DEVICE = """\
class Device:
    def __init__(self, name: str, up: bool) -> None:
        self.name = name
        self.up = up

"""


def test_rule2_rule10_where_and_parallel_together_with_typed_items(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        devices: list[Device] = [Device("r1", True), Device("r2", False), Device("r3", True)]
        for d in devices where d.up parallel 2:
            label: str = d.name
            print("up", label)
        """, top=DEVICE)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["up r1", "up r3"], p.stdout


# Rule 3: wait until.

def test_rule3_wait_until_true_continues(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        calls: list[int] = []

        def ready() -> bool:
            calls.append(1)
            return len(calls) >= 3

        def now_ready() -> bool:
            return True

        start = time.monotonic()
        wait until ready() timeout 2s every 50ms
        elapsed = time.monotonic() - start
        print("calls", len(calls), elapsed >= 0.09, elapsed < 1.5)
        start = time.monotonic()
        wait until now_ready() timeout 1s
        print("fast", time.monotonic() - start < 1.0)
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["calls 3 True True", "fast True"], p.stdout


def test_rule3_wait_until_timeout_is_an_error_on_its_line(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        def never() -> bool:
            return False

        print("before")
        wait until never() timeout 300ms every 50ms
        print("after")
        """)})
    out = p.stdout + p.stderr
    assert p.returncode != 0, out
    assert _lines(p.stdout) == ["before"], p.stdout
    assert _names_line(out, 9), out


# Rule 4: retry.

def test_rule4_retry_until_success_keeps_block_variables(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        tries: list[int] = []
        start = time.monotonic()
        retry 3 every 50ms:
            tries.append(1)
            if len(tries) < 3:
                raise ValueError("not yet")
            result = len(tries) * 10
        elapsed = time.monotonic() - start
        print(result, len(tries), elapsed >= 0.09)
        once: list[int] = []
        retry 4:
            once.append(1)
            got = "first"
        print(got, len(once))
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["30 3 True", "first 1"], p.stdout


def test_rule4_rule9_retry_all_fail_raises_last_error_on_its_line(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        count: list[int] = []
        retry 3:
            count.append(1)
            print("try", len(count))
            if len(count) > 0:
                raise ValueError("failure number " + str(len(count)))
        print("after")
        """)})
    out = p.stdout + p.stderr
    assert p.returncode != 0, out
    assert _lines(p.stdout) == ["try 1", "try 2", "try 3"], p.stdout
    assert "failure number 3" in p.stderr, p.stderr
    assert _names_line(p.stderr, 10), p.stderr


# Rule 5: only between. One build, many clock settings. The mode is the first word after
# the file name, which main gets in args.

ONLY = in_main("""\
    mode = args[0]
    print("start")
    if mode == "wat":
        only between time"02:00" and time"04:00" WAT:
            print("inside")
    elif mode == "utc":
        only between time"22:00" and time"04:00" UTC:
            print("inside")
    else:
        only between time"02:00" and time"04:00" "Africa/Lagos":
            print("inside")
    print("end")
    """)
ONLY_LINE = {"wat": 8, "utc": 11, "quoted": 14}


def _has_zone(name: str) -> bool:
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(name)
        return True
    except Exception:
        return False


def test_rule5_only_between_window_edges_zones_and_midnight(tmp_path: Path) -> None:
    _build_ok(tmp_path, ONLY)
    cases = [
        ("wat", "2026-11-16T03:00:00+01:00", True),
        ("wat", "2026-11-16T02:00:00+01:00", True),    # the start is inside
        ("wat", "2026-11-16T03:59:00+01:00", True),
        ("wat", "2026-11-16T04:00:00+01:00", False),   # the end is not
        ("wat", "2026-11-16T01:59:00+01:00", False),
        ("wat", "2026-11-16T03:00:00+00:00", False),   # 04:00 WAT
        ("wat", "2026-11-16T01:30:00+00:00", True),    # 02:30 WAT
        ("utc", "2026-11-16T23:00:00+00:00", True),
        ("utc", "2026-11-16T22:00:00+00:00", True),
        ("utc", "2026-11-17T03:59:00+00:00", True),
        ("utc", "2026-11-17T04:00:00+00:00", False),
        ("utc", "2026-11-16T21:59:00+00:00", False),
        ("utc", "2026-11-16T12:00:00+00:00", False),
        ("utc", "2026-11-16T23:30:00+01:00", True),    # 22:30 UTC
    ]
    if _has_zone("Africa/Lagos"):
        cases += [("quoted", "2026-11-16T02:30:00+00:00", True),   # 03:30 in Lagos
                  ("quoted", "2026-11-16T03:30:00+00:00", False)]  # 04:30 in Lagos
    bad = []
    for mode, now, inside in cases:
        p = _run(tmp_path, mode, env={"BOGO_NOW": now})
        out = p.stdout + p.stderr
        if inside:
            ok = p.returncode == 0 and _lines(p.stdout) == ["start", "inside", "end"]
        else:
            ok = (p.returncode != 0 and _lines(p.stdout) == ["start"]
                  and _names_line(out, ONLY_LINE[mode]))
        if not ok:
            bad.append(f"{mode} {now} expected inside={inside}: rc={p.returncode}\n{out}")
    assert not bad, "\n".join(bad)


# Rule 6: every.

def test_rule6_every_repeats_and_break_leaves(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        count: list[int] = []
        start = time.monotonic()
        every 50ms:
            count.append(1)
            if len(count) == 3:
                break
        elapsed = time.monotonic() - start
        print("runs", len(count), elapsed >= 0.09, elapsed < 1.5)
        """, top="import time")})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["runs 3 True True"], p.stdout


# Rule 7: confirm.

def test_rule7_confirm_without_keyboard_and_with_bogo_yes(tmp_path: Path) -> None:
    _build_ok(tmp_path, in_main("""\
        answer: bool = confirm("Go ahead?")
        print("answer", answer)
        """))
    p = _run(tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "answer False" in _lines(p.stdout), p.stdout
    p = _run(tmp_path, env={"BOGO_YES": "1"})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "answer True" in _lines(p.stdout), p.stdout


# Rule 8: the new words stay ordinary names elsewhere.

def test_rule8_new_words_are_ordinary_names(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        def wait(until: int) -> int:
            return until + 1

        def retry(n: int) -> int:
            return n * 2

        every: list[int] = [7, 8]
        total = 0
        for x in every:
            total += x
        retry(3)
        print("calls", wait(4), retry(3), total)

        def names() -> None:
            where = 1
            parallel = 2
            wait = 5
            wait += 1
            until = 3
            timeout = 4
            retry = 6
            every = 7
            only = 8
            between = 9
            print("names", where, parallel, wait, until, timeout, retry, every, only, between)

        names()
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["calls 5 6 15", "names 1 2 6 3 4 6 7 8 9"], p.stdout


# Rule 9: type errors keep their own line.

def test_rule9_type_errors_inside_new_blocks_keep_their_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        nums: list[int] = [1, 2]
        for n in nums parallel 2:
            a: int = "x"
        retry 2:
            b: int = "y"
        only between time"02:00" and time"04:00" WAT:
            c: int = "z"
        every 1s:
            d: int = "w"
            break
        for m in nums where m.nope:
            pass
        """)})
    assert not b.ok
    assert where(b) == {("main.bogo", n) for n in (7, 9, 11, 13, 15)}, show(b)


# Rule 10: types flow into the loop variable and the where condition.

def test_rule10_types_flow_through_where_and_parallel(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        devices: list[Device] = [Device("r1", True), Device("r2", False)]
        for d in devices where d.up parallel 2:
            print(d.nope)
        for e in devices where e.missing:
            print(e.name)
        for g in devices where unknown_name:
            print(g.name)
        for h in devices where h.up parallel 2:
            count: int = h.name
        """, top=DEVICE)})
    assert not b.ok
    assert where(b) == {("main.bogo", n) for n in (12, 13, 15, 18)}, show(b)


# watch (DESIGN.md 29.2): the statement side. The drawing is tested in test_watch.py.

def test_watch_runs_for_its_time_and_the_program_goes_on(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        n = 0
        def level() -> Power:
            nonlocal n
            n += 1
            return -18dBm - 1dB * n
        watch level() every 20ms for 50ms
        watch {"a": n} every 20ms for 0s
        print("after", n >= 3)
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    out = _lines(p.stdout)
    assert out[-1] == "after True" and any("level()" in x and "-19dBm" in x for x in out), p.stdout
    assert any(x.startswith("level():") and "lowest" in x for x in out), p.stdout


def test_watch_stays_an_ordinary_name(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        def watch(x: int) -> int:
            return x + 1
        every = 2
        print(watch(every))
        """)})
    assert p.returncode == 0 and _lines(p.stdout) == ["3"], p.stdout + p.stderr


def test_watch_mistakes_are_refused(tmp_path: Path) -> None:
    for i, line in enumerate(["watch 3", "watch 3 every 1s:", "watch 3 every 1s for", 'watch "x" every "soon"']):
        b = make_build(tmp_path / str(i), {"main.bogo": in_main(line + "\n")})
        assert not b.ok, line
        # Refused for the mistake on that line (line 5), not for where it stands.
        assert where(b) == {("main.bogo", 5)}, show(b)
        assert "inside a class" not in show(b), show(b)


def test_alert_in_a_while_loop_needs_per(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        every 1s:
            i = 0
            while i < 2:
                i += 1
                alert when i > 0 for 1min:
                    print(i)
        """)})
    assert not b.ok and "no per" in show(b)
