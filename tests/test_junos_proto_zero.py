"""Step 1j of 0.4.0: protocol `0` in a Junos filter of family inet (DESIGN.md 91.2 section 4, M27, X21 to X24).

The builder's own tests. The independent evaluator is written apart from the code.
"""
from __future__ import annotations

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

A, B, C = "192.0.2.10", "198.51.100.20", "203.0.113.5"


def cfg(text: str) -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform="junos"), text, "")


def res(text: str, src: str = A, dst: str = B, proto: str = "tcp", port: int = 0, name: str = "F") -> str:
    try:
        return str(acl(cfg(text), name).permits(IP(src), IP(dst), port=port, protocol=proto))
    except (AclError, ValueError) as e:
        return f"{type(e).__name__}: {e}"


def M27(t: str = "z", f: str = "F") -> str:
    return (f"AclError: Term '{t}' of filter '{f}' names the protocol number 0. "
            "The filter test does not know what the device makes of it.")


def inet(term_lines: str, root: str = "set firewall family inet filter F") -> str:
    lines = [f"{root} {line}" for line in term_lines.strip().splitlines()]
    lines += [f"{root} term last then accept"]
    return "\n".join(lines) + "\n"


ZERO_DENY = inet(f"""
term z from source-address {A}/32
term z from protocol 0
term z then discard
""")


@pytest.mark.parametrize("proto", ["tcp", "udp", "icmp"])
def test_x21_addresses_match(proto: str) -> None:
    assert res(ZERO_DENY, proto=proto) == M27()


def test_x24_ip_question() -> None:
    assert res(ZERO_DENY, proto="ip") == M27()


@pytest.mark.parametrize("proto", ["ip", "tcp", "udp", "icmp"])
def test_x22_addresses_do_not_match(proto: str) -> None:
    assert res(ZERO_DENY, src=C, proto=proto) == "permitted by line 2: last"


def test_no_address_condition_matches_every_question() -> None:
    assert res(inet("term z from protocol 0\nterm z then discard")) == M27()


def test_destination_mismatch_passed_over() -> None:
    text = inet(f"term z from destination-address {C}/32\nterm z from protocol 0\nterm z then discard")
    assert res(text) == "permitted by line 2: last"


def test_older_form_and_braces() -> None:
    assert res(inet("term z from protocol 0\nterm z then discard", root="set firewall filter F")) == M27()
    braces = ("firewall {\n    family inet {\n        filter F {\n            term z {\n"
              "                from {\n                    protocol 0;\n                }\n"
              "                then discard;\n            }\n        }\n    }\n}\n")
    assert res(braces) == M27()


def test_zero_among_other_protocols() -> None:
    text = inet("term z from protocol tcp\nterm z from protocol 0\nterm z then accept")
    assert res(text, proto="udp") == M27()
    assert res(text, proto="tcp") == M27()


def test_term_name_and_filter_name_in_message() -> None:
    text = inet("term web-0 from protocol 0\nterm web-0 then accept", root="set firewall family inet filter EDGE-IN")
    assert res(text, name="EDGE-IN") == M27("web-0", "EDGE-IN")


def test_earlier_term_decides_first() -> None:
    text = inet("term a from protocol tcp\nterm a then accept\nterm z from protocol 0\nterm z then discard")
    assert res(text, proto="tcp") == "permitted by line 1: a"
    assert res(text, proto="udp") == M27()


def test_unreadable_addresses_keep_their_own_message() -> None:
    # reading kept (as-built point 1): a read error of the addresses comes first, as 90.62 P5 step 3
    text = inet("term z from source-prefix-list MISSING\nterm z from protocol 0\nterm z then discard")
    assert res(text) == ("AclError: The prefix list 'MISSING' of term z of filter F "
                         "is not in this configuration.")


def test_unknown_condition_first() -> None:
    # reading kept (as-built point 2): an unknown condition of the same term speaks first, as 90.62 P5 step 5
    text = inet("term z from protocol 0\nterm z from dscp ef\nterm z then discard")
    assert res(text) == ("AclError: The filter test does not understand the condition 'dscp ef' "
                         "in term z of filter F.")


@pytest.mark.parametrize("word", ["00", "000"])
def test_1j_3_leading_zero_unchanged(word: str) -> None:
    text = inet(f"term z from protocol {word}\nterm z then discard")
    assert res(text, proto="tcp") == "permitted by line 2: last"
    assert res(text, proto="ip") == (f"AclError: The term z of filter F decides only {word} traffic between these "
                                     "addresses. Say which protocol you mean, for example protocol=\"tcp\", port=443.")


def test_other_numbers_unchanged() -> None:
    text = inet("term z from protocol 47\nterm z then discard")
    assert res(text, proto="tcp") == "permitted by line 2: last"


A6, B6 = "2001:db8::10", "2001:db8:1::20"


@pytest.mark.parametrize("kind", ["next-header", "payload-protocol"])
def test_x23_inet6_zero_unchanged(kind: str) -> None:
    text = (f"set firewall family inet6 filter F term z from {kind} 0\n"
            "set firewall family inet6 filter F term z then discard\n"
            "set firewall family inet6 filter F term last then accept\n")
    words = ("AclError: The term z of filter F names the IPv6 extension header '0'. "
             "The test cannot say which extension headers the traffic carries.")
    assert res(text, src=A6, dst=B6, proto="tcp") == words
    assert res(text, src=A6, dst=B6, proto="ip") == words


# --- rulings of 2026-12-09 (DESIGN.md 91.6): J2, hop-by-hop is the name of number 0; a port condition

def HBH(t: str = "z", f: str = "F") -> str:
    return (f"AclError: Term '{t}' of filter '{f}' names the protocol 'hop-by-hop' (number 0). "
            "The filter test does not know what the device makes of it.")


HBH_SET = inet(f"""
term z from source-address {A}/32
term z from protocol hop-by-hop
term z then discard
""")
HBH_BRACES = f"""firewall {{
    family inet {{
        filter F {{
            term z {{
                from {{
                    source-address {A}/32;
                    protocol [ tcp hop-by-hop ];
                }}
                then discard;
            }}
            term last {{
                then accept;
            }}
        }}
    }}
}}
"""


@pytest.mark.parametrize("proto", ["ip", "tcp", "udp", "icmp"])
@pytest.mark.parametrize("text", [HBH_SET, HBH_BRACES], ids=["set", "braces"])
def test_x119_hop_by_hop(text: str, proto: str) -> None:
    assert res(text, proto=proto) == HBH()
    assert res(text, src=C, proto=proto) == "permitted by line 2: last"


def test_x119_list_in_set_form() -> None:
    text = inet(f"""
term z from source-address {A}/32
term z from protocol tcp
term z from protocol hop-by-hop
term z then discard
""")
    assert res(text, proto="udp") == HBH()


def test_inet6_next_header_hop_by_hop_unchanged() -> None:
    text = """set firewall family inet6 filter F term z from next-header hop-by-hop
set firewall family inet6 filter F term z then discard
set firewall family inet6 filter F term last then accept
"""
    assert res(text, src=A6, dst=B6, proto="tcp") == (
        "AclError: The term z of filter F names the IPv6 extension header 'hop-by-hop'. "
        "The test cannot say which extension headers the traffic carries.")


def test_zero_with_a_port_condition() -> None:
    text = inet("""
term z from protocol 0
term z from destination-port 80
term z then discard
""")
    assert res(text, proto="tcp", port=80) == M27()
    assert res(text, proto="tcp", port=443) == M27()
