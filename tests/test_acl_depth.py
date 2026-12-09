"""The depth of nested object groups in the access-list test (DESIGN.md 90.57): a walk reads groups down to
level 100 below the group a line names, the same in every process. Cases D1 to D9 of the contract, in three
situations: S1 Python's recursion limit as found, S2 the limit raised to 16384, S3 a caller 500 frames deep.
D10 and D11 were added by the code review. Text only, no device."""
from __future__ import annotations

import sys
import traceback
from typing import Callable

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

IN, OUT, DST = "192.0.2.1", "192.0.2.5", "203.0.113.1"
LINE = "permit ip object-group G0 any"
P = f"permitted by line 1: {LINE}"
N = "denied: implicit deny"
E11 = (f"The object group 'G0' holds groups nested too deep for the access-list test to follow, so it cannot "
       f"read this line: {LINE}")
PLATFORMS = ["ios", "asa"]
SITUATIONS = ["S1", "S2", "S3"]


def make(plat: str, text: str, line: str = LINE) -> Config:
    if plat == "ios":
        text += f"ip access-list extended A\n {line}\n"
    else:
        text += f"access-list A extended {line}\n"
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform=plat), "hostname r1\n" + text, "")


def chain(n: int, plat: str, bottom: str | None = None, write_last: bool = True) -> Config:
    """G0 to Gn: Gi holds `group-object G(i+1)`; Gn holds the host 192.0.2.1, or `bottom`, or is not written."""
    host = "host 192.0.2.1" if plat == "ios" else "network-object host 192.0.2.1"
    text = "".join(f"object-group network G{i}\n group-object G{i + 1}\n" for i in range(n))
    if write_last:
        text += f"object-group network G{n}\n {bottom or host}\n"
    return make(plat, text)


def ask(c: Config, src: str) -> str:
    try:
        return str(acl(c, "A").permits(IP(src), IP(DST)))
    except AclError as e:
        assert type(e) is AclError
        return str(e)


def deep(k: int, f: Callable[[], str]) -> str:  # call f from k extra frames
    return f() if k == 0 else deep(k - 1, f)


def near_limit(k: int, f: Callable[[], str]) -> str:  # call f when the stack is k frames under the limit
    d, fr = 0, sys._getframe()
    while fr is not None:
        d, fr = d + 1, fr.f_back
    return f() if d >= sys.getrecursionlimit() - k else near_limit(k, f)


def run(situation: str, f: Callable[[], str]) -> str:
    if situation == "S1":
        return f()
    if situation == "S3":
        return deep(500, f)
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(16384)
    try:
        return f()
    finally:
        sys.setrecursionlimit(old)


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d1_chain_of_5(plat: str, situation: str) -> None:
    assert run(situation, lambda: ask(chain(5, plat), IN)) == P
    assert run(situation, lambda: ask(chain(5, plat), OUT)) == N


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d2_chain_of_100_is_answered(plat: str, situation: str) -> None:
    assert run(situation, lambda: ask(chain(100, plat), IN)) == P
    assert run(situation, lambda: ask(chain(100, plat), OUT)) == N


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("n", [101, 1000])
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d3_chain_past_100_is_e11(plat: str, n: int, situation: str) -> None:
    assert run(situation, lambda: ask(chain(n, plat), IN)) == E11
    assert run(situation, lambda: ask(chain(n, plat), OUT)) == E11


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d4_missing_group_at_level_100(plat: str, situation: str) -> None:
    assert run(situation, lambda: ask(chain(100, plat, write_last=False), IN)) == (
        f"The access-list test cannot find the object group 'G100', named in the group 'G99', in this line: {LINE}")


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d5_missing_group_at_level_101_is_e11(plat: str, situation: str) -> None:
    assert run(situation, lambda: ask(chain(101, plat, write_last=False), IN)) == E11
    assert run(situation, lambda: ask(chain(100, plat, bottom="group-object G9999"), IN)) == E11


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d6_loop(plat: str, situation: str) -> None:
    c = make(plat, "object-group network G0\n group-object G1\nobject-group network G1\n group-object G0\n")
    assert run(situation, lambda: ask(c, IN)) == (
        f"The object group 'G0' holds itself (G0 > G1 > G0), so the access-list test cannot read this line: {LINE}")


@pytest.mark.parametrize("situation", SITUATIONS)
def test_d7_each_walk_counts_on_its_own(situation: str) -> None:
    line = "permit ip object-group G0 object-group H0"
    text = "".join(f"object-group network G{i}\n group-object G{i + 1}\n" for i in range(60))
    text += "object-group network G60\n host 192.0.2.1\n"
    text += "".join(f"object-group network H{i}\n group-object H{i + 1}\n" for i in range(60))
    text += "object-group network H60\n host 203.0.113.1\n"
    assert run(situation, lambda: ask(make("ios", text, line), IN)) == f"permitted by line 1: {line}"


def test_d8_caller_near_the_limit() -> None:
    assert near_limit(50, lambda: ask(chain(60, "ios"), IN)) == E11
    assert near_limit(50, lambda: ask(chain(5, "ios"), IN)) == P


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("x_first", [True, False])
def test_d9_shared_group_first_read(x_first: bool, situation: str) -> None:
    lines = " group-object X\n group-object Y1\n" if x_first else " group-object Y1\n group-object X\n"
    text = "object-group network G0\n" + lines
    text += "".join(f"object-group network Y{i}\n group-object Y{i + 1}\n" for i in range(1, 100))
    text += "object-group network Y100\n group-object X\nobject-group network X\n host 192.0.2.1\n"
    assert run(situation, lambda: ask(make("ios", text), IN)) == (P if x_first else E11)


# kind: (platform, group head, bottom member, list line, protocol, port)
KINDS = {
    "ios-service": ("ios", "service G{i}", "tcp eq 80", "permit object-group G0 any any", "tcp", 80),
    "asa-service": ("asa", "service G{i}", "service-object tcp destination eq 80", "permit object-group G0 any any",
                    "tcp", 80),
    "asa-protocol": ("asa", "protocol G{i}", "protocol-object tcp", "permit object-group G0 any any", "tcp", 80),
    "asa-port": ("asa", "service G{i} tcp", "port-object eq 80", "permit tcp any any object-group G0", "tcp", 80),
}


@pytest.mark.parametrize("kind", list(KINDS))
def test_d10_every_kind_of_group_has_the_cap(kind: str) -> None:  # added by the code review
    plat, head, bottom, line, proto, port = KINDS[kind]

    def go(n: int) -> str:
        text = "".join(f"object-group {head.format(i=i)}\n group-object G{i + 1}\n" for i in range(n))
        c = make(plat, text + f"object-group {head.format(i=n)}\n {bottom}\n", line)
        try:
            return str(acl(c, "A").permits(IP(IN), IP(DST), port=port, protocol=proto))
        except AclError as e:
            return str(e)

    assert go(100) == f"permitted by line 1: {line}"
    assert go(101) == E11.replace(LINE, line)


def catch(f: Callable[[], object]) -> object:
    try:
        return f()
    except Exception as e:  # judged later, at a shallow depth
        return e


@pytest.mark.parametrize("limit", [0, 3000, 16384])  # 0: the limit as found
@pytest.mark.parametrize("plat", PLATFORMS)
def test_d11_no_bare_recursion_error_leaves_the_walk(plat: str, limit: int) -> None:  # added by the code review
    # The caller sits 0 to 40 frames under the limit. What leaves permits() must be an answer, E11, or a
    # RecursionError raised on the caller's side (in deep, the lambdas or permits before the walk): Python's own
    # error for any program that deep. A RecursionError whose traceback passes through Acl._group left the walk
    # bare: that is the fault. The gap where each case falls moves with the Python release and the limit (the
    # review saw the bare one only on asa with the limit raised), so the test sweeps them all and pins none.
    a, s, d = acl(chain(5, plat), "A"), IP(IN), IP(DST)  # made here: an IP made deep would fail first
    here, fr = 0, sys._getframe()
    while fr is not None:
        here, fr = here + 1, fr.f_back
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(limit or old)
    try:
        for gap in range(41):
            k = max(0, sys.getrecursionlimit() - here - gap)
            r = catch(lambda: deep(k, lambda: catch(lambda: a.permits(s, d))))
            if isinstance(r, RecursionError):
                names = [f.name for f in traceback.extract_tb(r.__traceback__)]
                assert "_group" not in names, (gap, names[-4:])
            elif isinstance(r, Exception):
                assert type(r) is AclError and str(r) == E11, (gap, r)
    finally:
        sys.setrecursionlimit(old)
