"""Independent tests of step 1j of 0.4.0: protocol 0 in a Junos filter (DESIGN.md 91.2, section 4).

Written from the contract only (91.2 sections 4, 8 M27, 10 item 8, 11 X21 to X24, 12 PF44 and PF45),
without reading bogolang/junosacl.py. The cases that the contract leaves "as today" or "unchanged"
are compared with tests/junos_proto0_golden/today.json, captured at 2e904ce before any code of step
1j. The new answers come from the words of the contract, never from running the code.

A = 192.0.2.10, B = 198.51.100.20 (IPv4); 2001:db8:a::5, 2001:db8:b::10 (IPv6). The question goes
from the first to the second. Qt tcp 80, Qu udp 53, Qi icmp, Qp ip.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

GOLDEN = json.loads((Path(__file__).parent / "junos_proto0_golden" / "today.json").read_text(encoding="utf-8"))
CASES = GOLDEN["cases"]
QUESTIONS = {q: tuple(v) for q, v in GOLDEN["questions"].items()}
ALL4 = ("Qt", "Qu", "Qi", "Qp")


def m27(term: str = "a", filt: str = "F") -> list[object]:
    """M27, word for word (91.2 section 8); the quotes around the names as 91.6 J1 confirms."""
    return ["AclError", f"Term '{term}' of filter '{filt}' names the protocol number 0. "
                        "The filter test does not know what the device makes of it."]


def ask(case: str, q: str) -> list[object]:
    c = CASES[case]
    proto, port = QUESTIONS[q]
    src, dst = GOLDEN["src4"] if c["family"] == 4 else GOLDEN["src6"]
    cfg = Config(Device(name="j1", ip=IP("192.0.2.1"), platform="junos"), c["text"], "")
    try:
        v = acl(cfg, "F").permits(IP(src), IP(dst), port=port, protocol=proto)
    except AclError as e:
        assert type(e) is AclError, type(e)
        return ["AclError", str(e)]
    except ValueError as e:
        return ["ValueError", str(e)]
    return ["answer", v.permitted, v.number, v.line]


def today(case: str, q: str) -> list[object]:
    return list(CASES[case]["answers"][q])


def test_golden_is_the_record_of_2e904ce() -> None:
    assert GOLDEN["commit"] == "2e904ce"
    # the record shows what moves: today a matching protocol 0 term is passed over for TCP
    assert today("z-match", "Qt") == ["answer", True, 2, "b"]


# ------------------------------------------------------------------------------------------------
# 1j-1, X21, X24: protocol 0, the term is reached and its addresses match: M27 for every question
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ALL4)
@pytest.mark.parametrize("case", ["z-noaddr", "z-match", "z-match-braces", "z-oldform", "z-address-kind",
                                  "z-prefix-list-match"])
def test_X21_X24_protocol_0_addresses_match_is_M27(case: str, q: str) -> None:
    # X21 is Qt on z-match; X24 is Qp. Qu and Qi: 1j-1 says "the test stops" whatever the question.
    assert ask(case, q) == m27()


@pytest.mark.parametrize("q", ALL4)
def test_1j_1_accept_term_alone_is_M27_not_implicit_discard(q: str) -> None:
    assert ask("z-accept-alone", q) == m27()


def test_1j_1_earlier_term_decides_first() -> None:
    # The walk is unchanged: the first term that decides wins; term a is reached only after t.
    assert ask("z-earlier-term", "Qt") == today("z-earlier-term", "Qt") == ["answer", True, 1, "t"]
    assert ask("z-earlier-term", "Qp") == today("z-earlier-term", "Qp")
    assert ask("z-earlier-term", "Qu") == m27()
    assert ask("z-earlier-term", "Qi") == m27()


@pytest.mark.parametrize("case", ["z-list-tcp0", "z-list-tcp0-braces"])
@pytest.mark.parametrize("q", ["Qu", "Qi", "Qp"])
def test_1j_1_protocol_list_holding_0_other_question_is_M27(case: str, q: str) -> None:
    assert ask(case, q) == m27()


@pytest.mark.parametrize("case", ["z-list-tcp0", "z-list-tcp0-braces"])
def test_1j_1_protocol_list_tcp_and_0_tcp_question(case: str) -> None:
    # DESIGN.md 91.6 J1: a protocol condition that holds 0, also beside tcp, gives M27 for a TCP
    # question too (the words of 1j-1 as written).
    assert ask(case, "Qt") == m27()


# ------------------------------------------------------------------------------------------------
# 1j-1, X22: the addresses do not match: passed over, as today (PF44)
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ALL4)
@pytest.mark.parametrize("case", ["p-src-nomatch", "p-dst-nomatch", "p-except", "p-address-nomatch",
                                  "p-prefix-list-nomatch"])
def test_X22_addresses_do_not_match_passed_over(case: str, q: str) -> None:
    assert today(case, q) == ["answer", True, 2, "b"]
    assert ask(case, q) == today(case, q)


@pytest.mark.parametrize("q", ALL4)
def test_1j_1_addresses_cannot_be_read(q: str) -> None:
    # DESIGN.md 91.6 J1: addresses that cannot be read keep the reader's own message (90.62 P5
    # point 3), never M27.
    assert ask("u-missing-list", q) == today("u-missing-list", q)
    assert today("u-missing-list", q)[0] == "AclError"


# ------------------------------------------------------------------------------------------------
# 1j-3: a leading zero, unchanged
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ALL4)
@pytest.mark.parametrize("case", ["l-06", "l-00"])
def test_1j_3_leading_zero_unchanged(case: str, q: str) -> None:
    assert ask(case, q) == today(case, q)


# ------------------------------------------------------------------------------------------------
# 1j-2, X23: family inet6 next-header 0 and payload-protocol 0, unchanged (PF45); IPv6 side
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ALL4)
@pytest.mark.parametrize("case", ["v6-nh0", "v6-pp0", "v6-nh0-nomatch", "v6-pp0-match"])
def test_X23_inet6_header_0_unchanged(case: str, q: str) -> None:
    assert ask(case, q) == today(case, q)
    assert ask(case, q) != m27()


@pytest.mark.parametrize("q", ALL4)
def test_inet_filter_with_protocol_0_asked_with_ipv6_unchanged(q: str) -> None:
    # The family rule comes before any term: an inet filter asked with IPv6 addresses stays a ValueError.
    assert today("x-inet-asked-v6", q)[0] == "ValueError"
    assert ask("x-inet-asked-v6", q) == today("x-inet-asked-v6", q)


# ------------------------------------------------------------------------------------------------
# Rulings of 2026-12-09 (DESIGN.md 91.6 J1, J2). Filters written here, not in the golden: the
# expected answers come from the rulings, and "passed over" means the verdict of term b, the term
# that follows (number 2), as the same filter without term a gives.
# ------------------------------------------------------------------------------------------------

S = "set firewall family inet filter F term "
S6 = "set firewall family inet6 filter F term "
TB = S + "b then accept\n"
TB6 = S6 + "b then accept\n"
PASSED_OVER = ["answer", True, 2, "b"]


def braces(cond: str, fam: str = "inet") -> str:
    return ("firewall {\n    family " + fam + " {\n        filter F {\n            term a {\n"
            "                from {\n" + "".join(f"                    {c};\n" for c in cond.split("\n"))
            + "                }\n                then discard;\n            }\n"
            "            term b {\n                then accept;\n            }\n        }\n    }\n}\n")


def ask_text(text: str, q: str, fam: int = 4) -> list[object]:
    proto, port = QUESTIONS[q]
    src, dst = GOLDEN["src4"] if fam == 4 else GOLDEN["src6"]
    cfg = Config(Device(name="j1", ip=IP("192.0.2.1"), platform="junos"), text, "")
    try:
        v = acl(cfg, "F").permits(IP(src), IP(dst), port=port, protocol=proto)
    except AclError as e:
        assert type(e) is AclError, type(e)
        return ["AclError", str(e)]
    return ["answer", v.permitted, v.number, v.line]


@pytest.mark.parametrize("port", ["80", "81"])
def test_J1_a_protocol_0_with_a_port_condition_is_M27(port: str) -> None:
    # 91.6 J1: a port condition does not stop M27; M27 comes before the ports are read. So the
    # answer of a later term is never given, whether the port matches (80) or not (81).
    text = (S + "a from source-address 192.0.2.0/24\n" + S + "a from protocol 0\n"
            + S + f"a from destination-port {port}\n" + S + "a then discard\n" + TB)
    assert ask_text(text, "Qt") == m27()


@pytest.mark.parametrize("q", ALL4)
def test_J1_b_unknown_condition_speaks_before_M27(q: str) -> None:
    # 91.6 J1 (90.62 P5 point 5): a condition the test does not understand in the same term speaks
    # first; never M27, never a verdict. The words are today's, as docs/planning-routes-acl.md shows
    # them for 'icmp-type echo-request'.
    text = S + "a from protocol 0\n" + S + "a from dscp ef\n" + S + "a then discard\n" + TB
    assert ask_text(text, q) == ["AclError",
                                 "The filter test does not understand the condition 'dscp ef' in term a of filter F."]


def m27_name(term: str = "a", filt: str = "F") -> list[object]:
    """M27 for the name hop-by-hop, word for word (DESIGN.md 91.6 J2)."""
    return ["AclError", f"Term '{term}' of filter '{filt}' names the protocol 'hop-by-hop' (number 0). "
                        "The filter test does not know what the device makes of it."]


HBH_MATCH = {
    "set": S + "a from source-address 192.0.2.0/24\n" + S + "a from protocol hop-by-hop\n" + S + "a then discard\n" + TB,
    "braces": braces("source-address 192.0.2.0/24\nprotocol hop-by-hop"),
    "set-list": S + "a from protocol tcp\n" + S + "a from protocol hop-by-hop\n" + S + "a then discard\n" + TB,
    "braces-list": braces("protocol [ tcp hop-by-hop ]"),
}
HBH_NOMATCH = {
    "set": S + "a from source-address 203.0.113.0/24\n" + S + "a from protocol hop-by-hop\n" + S + "a then discard\n" + TB,
    "braces": braces("destination-address 203.0.113.0/24\nprotocol hop-by-hop"),
    "set-list": S + "a from source-address 203.0.113.0/24\n" + S + "a from protocol tcp\n"
                + S + "a from protocol hop-by-hop\n" + S + "a then discard\n" + TB,
    "braces-list": braces("source-address 203.0.113.0/24\nprotocol [ tcp hop-by-hop ]"),
}


@pytest.mark.parametrize("q", ALL4)
@pytest.mark.parametrize("form", list(HBH_MATCH))
def test_J2_X119_hop_by_hop_addresses_match_is_M27(form: str, q: str) -> None:
    # 91.6 J2: in family inet the name hop-by-hop is treated exactly as 0 (also in a list, as J1).
    assert ask_text(HBH_MATCH[form], q) == m27_name()


@pytest.mark.parametrize("q", ALL4)
@pytest.mark.parametrize("form", list(HBH_NOMATCH))
def test_J2_X119_hop_by_hop_addresses_do_not_match_passed_over(form: str, q: str) -> None:
    assert ask_text(HBH_NOMATCH[form], q) == PASSED_OVER


@pytest.mark.parametrize("q", ALL4)
def test_J2_inet6_next_header_hop_by_hop_unchanged(q: str) -> None:
    # DESIGN.md 91.6 J2: family inet6 is unchanged. The text below is the 0.3.0 text, observed at
    # 2e904ce (today.json does not hold this case); it must not change.
    text = S6 + "a from next-header hop-by-hop\n" + S6 + "a then discard\n" + TB6
    assert ask_text(text, q, fam=6) == [
        "AclError", "The term a of filter F names the IPv6 extension header 'hop-by-hop'. "
                    "The test cannot say which extension headers the traffic carries."]


def test_J2_both_words_the_first_written_is_named() -> None:
    # DESIGN.md 91.6 J2: when a term holds both 0 and hop-by-hop, the first written is named.
    zero_first = S + "a from protocol 0\n" + S + "a from protocol hop-by-hop\n" + S + "a then discard\n" + TB
    name_first = S + "a from protocol hop-by-hop\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB
    assert ask_text(zero_first, "Qt") == m27()
    assert ask_text(name_first, "Qt") == m27_name()
