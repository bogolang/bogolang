"""The configuration object reads a text indented to any depth, the same in every process (DESIGN.md 90.58).
Cases T1 to T13, in three situations: S1 Python's recursion limit as found, S2 the limit a check leaves in its
process (16384), S3 the limit set low (300). Two cases of the code review at the end. Made-up texts only,
no device."""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import pytest

from conftest import code, make_build, in_main, run_prog, show

from bogolang.acl import acl
from bogolang.device import Config, Device
from bogolang.net import IP

N = 5000
PLATFORMS = ["ios", "iosxe", "asa", "nxos"]
SITUATIONS = ["S1", "S2", "S3"]
CHECKED = 16384  # the limit the check leaves in its own process (DESIGN.md 90.57)


def stair(n: int, head: str = "a0", word: str = "a") -> str:
    """head at column 0, then n lines, line k indented k spaces."""
    return head + "\n" + "".join(" " * k + word + str(k) + "\n" for k in range(1, n + 1))


STAIR = stair(N)


def cfg(text: str, p: str) -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform=p), text, "")


@pytest.fixture(scope="module")
def checked(tmp_path_factory: pytest.TempPathFactory) -> int:
    """Check one small program in this process, as the suite does, and read the limit it leaves."""
    old = sys.getrecursionlimit()
    try:
        b = make_build(tmp_path_factory.mktemp("chk"), {"main.bogo": in_main('print("x")\n')})
        assert b.ok, show(b)
        left = sys.getrecursionlimit()
    finally:
        sys.setrecursionlimit(old)
    assert left == CHECKED
    return left


def run(situation: str, f: Callable[[], Any], limit: int) -> Any:
    if situation == "S1":
        return f()
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(limit if situation == "S2" else 300)
    try:
        return f()
    finally:
        sys.setrecursionlimit(old)


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t1_find(p: str, situation: str, checked: int) -> None:
    assert run(situation, lambda: cfg(STAIR, p).find("a"), checked) == [f"a{k}" for k in range(N + 1)]


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t2_has(p: str, situation: str, checked: int) -> None:
    c = cfg(STAIR, p)
    assert run(situation, lambda: (c.has(f"a{N}"), c.has("zz")), checked) == (True, False)


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t3_section_lines(p: str, situation: str, checked: int) -> None:
    def f() -> tuple[int, str, list[str]]:
        s = cfg(STAIR, p).section("a0")
        return len(s), s[0].line, s[0].lines
    assert run(situation, f, checked) == (1, "a0", [" " * j + f"a{j + 1}" for j in range(N)])


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t4_section_in_the_middle(p: str, situation: str, checked: int) -> None:
    def f() -> tuple[str, int, str]:
        s = cfg(STAIR, p).section("a600")[0]
        return s.line, len(s.lines), s.lines[0]
    assert run(situation, f, checked) == ("a600", N - 600, "a601")


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t5_inner_section(p: str, situation: str, checked: int) -> None:
    f = lambda: [s.line for s in cfg(STAIR, p).section("a0")[0].section("a")]  # noqa: E731
    assert run(situation, f, checked) == [f"a{k}" for k in range(1, N + 1)]


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t6_interface(p: str, situation: str, checked: int) -> None:
    text = stair(N, "interface GigabitEthernet1/0/1", "d")

    def f() -> tuple[int, str, int, int]:
        i = cfg(text, p).interfaces
        return len(i), str(i[0].name), len(i[0].lines), len(i[0].find("d"))
    assert run(situation, f, checked) == (1, "Gi1/0/1", N, N)


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t7_lines_after_the_staircase(p: str, situation: str, checked: int) -> None:
    c = cfg(STAIR + "hostname H1\ninterface GigabitEthernet1/0/2\n description up\n", p)
    want = (["hostname H1", "interface GigabitEthernet1/0/2", "description up"], "H1")
    assert run(situation, lambda: (c.find("")[-3:], c.hostname), checked) == want


BANNER = STAIR + "banner motd ^C\ninterface Loopback9\n^C\nhostname H2\n"


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p, want", [("ios", ([], "H2", ["interface Loopback9", "^C"])),
                                     ("asa", (["interface Loopback9"], "H2", []))])
def test_t8_t9_banner(p: str, want: tuple[Any, ...], situation: str, checked: int) -> None:
    c = cfg(BANNER, p)
    f = lambda: (c.find("interface"), c.hostname, c.section("banner motd")[0].lines)  # noqa: E731
    assert run(situation, f, checked) == want


LISTS = {"ios": "ip access-list extended X\n permit ip any any\n",
         "iosxe": "ip access-list extended X\n permit ip any any\n",
         "asa": "access-list X extended permit ip any any\n",
         "nxos": "ip access-list X\n  10 permit ip any any\n"}


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("p", PLATFORMS)
def test_t10_acl_beside_the_staircase(p: str, situation: str, checked: int) -> None:
    f = lambda: str(acl(cfg(LISTS[p] + STAIR, p), "X").permits(IP("192.0.2.1"), IP("203.0.113.1")))  # noqa: E731
    want = "permitted by line 1: " + ("10 " if p == "nxos" else "") + "permit ip any any"
    assert run(situation, f, checked) == want


@pytest.mark.parametrize("situation", SITUATIONS)
def test_t11_acl_staircase_in_an_object_group(situation: str, checked: int) -> None:
    text = ("object-group network G\n" + "".join(" " * k + f"host 192.0.2.{k % 250 + 1}\n" for k in range(1, N + 1))
            + "ip access-list extended X\n permit ip object-group G any\n")
    a = lambda src: str(acl(cfg(text, "ios"), "X").permits(IP(src), IP("203.0.113.1")))  # noqa: E731
    want = ("permitted by line 1: permit ip object-group G any", "denied: implicit deny")
    assert run(situation, lambda: (a("192.0.2.5"), a("198.51.100.1")), checked) == want


def test_t12_audit_in_a_checked_program(tmp_path: Path) -> None:
    folder = tmp_path / "cfgs"
    folder.mkdir()
    (folder / "r1.cfg").write_text(stair(N), encoding="utf-8")
    b = make_build(tmp_path, {"main.bogo": code(f"""\
        edition 2027
        class Main:
            rule "deep" for dev:
                config.has("a{N}")

            @staticmethod
            def main(args: list[str]) -> None:
                devices: list[Device] = [Device(name="r1", ip=192.0.2.1, platform="ios")]
                result = audit(devices, configs="{folder.as_posix()}")
                print([(r.device, r.rule, r.passed, r.detail) for r in result.rows])
        """)})
    assert b.ok, show(b)
    p = run_prog(tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip() == "[('r1', 'deep', True, '')]", p.stdout


def test_t13_flat_text_in_file_order() -> None:
    rows = ["hostname BIG"]
    for i in range(20000):
        rows += [f"interface GigabitEthernet{i // 48 + 1}/0/{i % 48 + 1}", f" description port {i}", " no shutdown", "!"]
    assert cfg("\n".join(rows) + "\n", "ios").find("description") == [f"description port {i}" for i in range(20000)]


# Two cases of the code review (DESIGN.md 90.58).
def test_the_walks_leave_the_limit_as_they_found_it() -> None:
    c = cfg(STAIR, "ios")
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(300)
    try:
        assert len(c.find("a")) == N + 1
        assert len(c.section("a0")[0].lines) == N
        assert sys.getrecursionlimit() == 300  # read before the finally below sets it back
    finally:
        sys.setrecursionlimit(old)


def test_many_threads_at_once() -> None:
    texts = ["".join(f"{' ' * (k % 7)}x{i}_{k}\n" for k in range(6000)) for i in range(16)]
    want = [cfg(t, "ios").find("x") for t in texts]
    with ThreadPoolExecutor(8) as ex:
        for _ in range(5):
            assert list(ex.map(lambda t: cfg(t, "ios").find("x"), texts)) == want
