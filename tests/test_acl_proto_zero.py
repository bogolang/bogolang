"""Protocol 0, and every other odd number, on a plain IOS list line (DESIGN.md 90.62): the addresses are read
first; a line whose addresses certainly do not match is passed over, else the test refuses. The builder's own
tests. Text only, no device."""
from __future__ import annotations

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

A, B, C = "192.0.2.10", "198.51.100.20", "203.0.113.5"
QUESTIONS = [dict(port=80, protocol="tcp"), dict(port=53, protocol="udp"), dict(protocol="icmp"),
             dict(protocol="ip")]
LINE2 = "permitted by line 2: permit ip any any"


def ask(lines: list[str], q: dict[str, object], plat: str = "ios", head: str = "ip access-list extended T",
        name: str = "T", src: str = A) -> str:
    text = "hostname r1\n" + (head + "\n" + "".join(f" {x}\n" for x in lines) if head else
                              "".join(f"{x}\n" for x in lines))
    c = Config(Device(name="r1", ip=IP("192.0.2.1"), platform=plat), text, "")
    try:
        return str(acl(c, name).permits(IP(src), IP(B), **q))  # type: ignore[arg-type]
    except AclError as e:
        assert type(e) is AclError
        return str(e)


def zero(line: str, name: str = "T") -> str:
    return (f"Line {line!r} of {name} names the protocol number 0. The access-list test does not know what the "
            "device makes of it.")


def proto(word: str, line: str) -> str:
    return f"The access-list test does not know the protocol '{word}' in this line: {line}"


@pytest.mark.parametrize("plat", ["ios", "iosxe"])
@pytest.mark.parametrize("q", QUESTIONS)
def test_zero_that_matches_is_refused(plat: str, q: dict[str, object]) -> None:
    line = f"deny 0 host {A} host {B}"
    assert ask([line, "permit ip any any"], q, plat) == zero(line)
    assert ask(["permit 0 any any", "deny ip any any"], q, plat) == zero("permit 0 any any")
    assert ask(["10 deny 0 any any", "20 permit ip any any"], q, plat) == zero("deny 0 any any")


@pytest.mark.parametrize("q", QUESTIONS)
def test_zero_numbered(q: dict[str, object]) -> None:
    for n in ("101", "2001"):
        lines = [f"access-list {n} deny 0 any any", f"access-list {n} permit ip any any"]
        assert ask(lines, q, head="", name=n) == zero("deny 0 any any", n)


@pytest.mark.parametrize("q", QUESTIONS)
def test_zero_that_does_not_match_is_passed_over(q: dict[str, object]) -> None:
    assert ask([f"deny 0 host {C} any", "permit ip any any"], q) == LINE2
    assert ask([f"deny 0 any host {C}", "permit ip any any"], q) == LINE2
    assert ask([f"deny 0 host {C} any eq 80", "permit ip any any"], q) == LINE2
    assert ask([f"deny 0 host {C} any fragments", "permit ip any any"], q) == LINE2


@pytest.mark.parametrize("q", QUESTIONS)
def test_zero_unknown_word_and_read_errors_come_first(q: dict[str, object]) -> None:
    assert ask(["deny 0 any any eq 80", "permit ip any any"], q) == \
        "The access-list test does not understand 'eq' in this line: deny 0 any any eq 80"
    assert ask([f"deny 0 host {C} eq 80 any", "permit ip any any"], q) == \
        f"The access-list test cannot read the address 'eq' in this line: deny 0 host {C} eq 80 any"
    assert ask(["deny 0 object-group MISSING any", "permit ip any any"], q) == \
        ("The access-list test cannot find the object group 'MISSING' named in this line: "
         "deny 0 object-group MISSING any")
    assert ask([f"deny 0 host {A} host {B} log", "permit ip any any"], q) == zero(f"deny 0 host {A} host {B} log")


ODD = ["00", "06", "017", "256", "999", "²", "٦", "６", "0" * 5000, "1" * 5000]


@pytest.mark.parametrize("q", QUESTIONS)
@pytest.mark.parametrize("word", ODD)
def test_odd_numbers(word: str, q: dict[str, object]) -> None:
    line = f"deny {word} host {A} host {B}"
    assert ask([line, "permit ip any any"], q) == proto(word, line)
    assert ask([f"deny {word} host {C} any", "permit ip any any"], q) == LINE2


def test_order_and_first_line_decides() -> None:
    lines = ["permit tcp any any", "deny 0 any any"]
    assert ask(lines, QUESTIONS[0]) == "permitted by line 1: permit tcp any any"
    assert ask(lines, QUESTIONS[1]) == zero("deny 0 any any")
    lines = [f"deny ip host {A} host {B}", "deny 0 object-group MISSING any"]
    for q in QUESTIONS:
        assert ask(lines, q) == f"denied by line 1: deny ip host {A} host {B}"


def test_plain_numbers_and_names_unchanged() -> None:
    line = f"deny 255 host {A} host {B}"
    for q in QUESTIONS[:3]:
        assert ask([line, "permit ip any any"], q) == LINE2
        assert ask([f"deny 255 host {C} eq 80 any", "permit ip any any"], q) == LINE2
    assert ask([line, "permit ip any any"], QUESTIONS[3]).startswith(f"Line {line!r} of T decides only 255 traffic")
    assert ask([f"deny 6 host {A} host {B}", "permit ip any any"], QUESTIONS[0]).startswith("denied by line 1")
    for q in QUESTIONS:
        assert ask([f"deny hopopt host {C} any", "permit ip any any"], q) == \
            proto("hopopt", f"deny hopopt host {C} any")


def test_zero_message_shows_the_line_by_repr() -> None:  # the code review: a quote in the line
    assert ask([f"deny 0 host {A} host {B} log a'b", "permit ip any any"], QUESTIONS[0]) == (
        "Line \"deny 0 host 192.0.2.10 host 198.51.100.20 log a'b\" of T names the protocol number 0. "
        "The access-list test does not know what the device makes of it.")


def test_asa_unchanged() -> None:
    lines = [f"access-list T extended deny 0 host {C} any", "access-list T extended permit ip any any"]
    for q in QUESTIONS:
        assert ask(lines, q, "asa", head="") == zero(f"deny 0 host {C} any")
