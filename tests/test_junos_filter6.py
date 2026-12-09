"""Junos `family inet6` filters in the access-list test (DESIGN.md 90.52, step 2b).

The builder's own tests: the fixture cases of 15.2 on the set form and the braces form, and the
hand cases J-T1 to J-T22 of 15.3. The independent evaluator is
tests/test_junos_filter6_independent.py. The fixture text is held here inline, word for word as
the contract gives it (J-F1, J-F2).
"""
from __future__ import annotations

import pickle

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP


def cfg(text: str) -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform="junos"), text, "")


def res(c: Config, name: str, src: str, dst: str, proto: str = "ip", port: object = 0, sport: object = 0) -> str:
    """The answer as text, or the exception type and its words."""
    try:
        v = acl(c, name).permits(IP(src), IP(dst), port=port, protocol=proto, src_port=sport)  # type: ignore[arg-type]
        return str(v)
    except (AclError, ValueError) as e:
        return f"{type(e).__name__}: {e}"


def made(c: Config, name: str) -> str:
    try:
        f = acl(c, name)
        return f"{f!r} {f.kind} {list(f.lines)}"
    except (AclError, ValueError) as e:
        return f"{type(e).__name__}: {e}"


# --- the sentences of section 13 -------------------------------------------------------------------

def W(t: str = "a", f: str = "G") -> str:
    return f"term {t} of filter {f}"


def PREFIX6(w: str, t: str = "a", f: str = "G") -> str:
    return f"AclError: The filter test cannot read the IPv6 prefix '{w}' in {W(t, f)}."


def BITS6(w: str, t: str = "a", f: str = "G") -> str:
    return (f"AclError: The prefix '{w}' in {W(t, f)} has bits set after its length. "
            "The filter test does not know how the device reads it.")


def MIX(lst: str, w: str) -> str:
    return (f"AclError: The prefix list '{lst}' of {W()} holds the IPv4 prefix '{w}'. "
            "The filter test does not know how an IPv6 filter reads it.")


def EXT(w: str) -> str:
    return (f"AclError: The {W()} names the IPv6 extension header '{w}'. "
            "The test cannot say which extension headers the traffic carries.")


ICMP4 = ("AclError: The term a of filter G names the protocol 'icmp'. The test is not certain whether the "
         "device reads it as ICMP for IPv4 or for IPv6. In an IPv6 filter write icmp6.")


def END_ICMP(f: str = "G") -> str:
    return (f"AclError: The flow reaches the end of filter {f}, where the device discards the traffic. The test "
            "is not certain that the device discards ICMP neighbour discovery there too. The test cannot say "
            "which kind of ICMP you mean.")


def END_IP(f: str = "G") -> str:
    return (f"AclError: The flow reaches the end of filter {f}, where the device discards the traffic. The test "
            "is not certain that the device discards ICMP neighbour discovery there too. Say which protocol you "
            'mean, for example protocol="tcp", port=443.')


def FAM6(f: str = "G") -> str:
    return f"AclError: '{f}' is an IPv6 filter. Ask it with IPv6 addresses."


def ZONE(ip: str) -> str:
    return f"ValueError: The access-list test takes addresses without a zone index, not '{ip}'."


def UNPROTO(w: str, t: str = "a", f: str = "G") -> str:
    return f"AclError: The filter test does not know the protocol '{w}' in {W(t, f)}."


def COND(c: str, t: str = "a", f: str = "G") -> str:
    return f"AclError: The filter test does not understand the condition '{c}' in {W(t, f)}."


def ONLY(protos: str, t: str = "a", f: str = "G") -> str:
    return (f"AclError: The {W(t, f)} decides only {protos} traffic between these addresses. "
            'Say which protocol you mean, for example protocol="tcp", port=443.')


def PORTNAME(v: str) -> str:
    return f"AclError: The filter test does not know the port '{v}' in {W()}."


def GIVE(which: str, t: str = "a", f: str = "G") -> str:
    return f"AclError: The {W(t, f)} decides by port. Give {which}=... to the test."


def EITHER(t: str = "a", f: str = "G") -> str:
    return f"AclError: The {W(t, f)} decides by either port. Give port=... and src_port=... to the test."


BYPORT = 'AclError: The term a of filter G decides by port. Say protocol="tcp" or protocol="udp" and the port.'


def NOFILTER(name: str, found: str) -> str:
    return f"ValueError: There is no firewall filter '{name}' in the configuration of r1. Filters found: {found}."


A_, B_ = "denied by line 1: a", "permitted by line 2: b"
IMPLICIT = "denied: implicit discard"
S0, D0 = "2001:db8:1::1", "2001:db8:2::1"
G = "set firewall family inet6 filter G "


def probe(*conds: str, extra: str = "") -> Config:
    """Term a with the conditions given and `then discard`, then term b with `then accept`."""
    lines = [f"{G}term a from {c}" for c in conds]
    return cfg(extra + "\n".join(lines + [f"{G}term a then discard", f"{G}term b then accept"]) + "\n")


def four(c: Config) -> list[str]:
    """tcp 22, udp 53, icmp, ip, from S0 to D0."""
    return [res(c, "G", S0, D0, "tcp", 22), res(c, "G", S0, D0, "udp", 53), res(c, "G", S0, D0, "icmp"),
            res(c, "G", S0, D0)]


# --- the fixture (15.1, 15.2) ----------------------------------------------------------------------

_F = "set firewall family inet6 filter BOGO-V6 term "
J_F1 = "\n".join([
    "set policy-options prefix-list BOGO-V6-PL 2001:db8:bad::/48",
    "set policy-options prefix-list BOGO-V6-PL 2001:db8:bad:1::1/128",
    _F + "t-ssh from source-address 2001:db8:a::/48",
    _F + "t-ssh from next-header tcp",
    _F + "t-ssh from destination-port ssh",
    _F + "t-ssh then accept",
    _F + "t-num from destination-address 2001:0db8:0000:0000:0000:0000:0000:000b/128",
    _F + "t-num from next-header 6",
    _F + "t-num from source-port 1024-65535",
    _F + "t-num from destination-port 80",
    _F + "t-num from destination-port 443",
    _F + "t-num from destination-port 8080-8081",
    _F + "t-num then count BOGO-V6-NUM",
    _F + "t-num then accept",
    _F + "t-nd from next-header icmp6",
    _F + "t-nd from icmp-type neighbor-solicit",
    _F + "t-nd from icmp-type neighbor-advertisement",
    _F + "t-nd then accept",
    _F + "t-icmpnum from next-header 58",
    _F + "t-icmpnum from icmp-type 128",
    _F + "t-icmpnum from icmp-code 0",
    _F + "t-icmpnum then accept",
    _F + "t-nolen from source-address 2001:db8:f::1/128",
    _F + "t-nolen then count BOGO-V6-NOLEN",
    _F + "t-nolen then next term",
    _F + "t-exc from address 2001:db8:e::/48",
    _F + "t-exc from address 2001:db8:e:1::/64 except",
    _F + "t-exc then discard",
    _F + "t-pl from source-prefix-list BOGO-V6-PL",
    _F + "t-pl from destination-prefix-list BOGO-V6-PL except",
    _F + "t-pl then reject",
    _F + "t-udp from next-header udp",
    _F + "t-udp from port domain",
    _F + "t-udp then syslog",
    _F + "t-udp then discard",
    _F + "t-bits from source-address 2001:db8:c::1/48",
    _F + "t-bits then count BOGO-V6-BITS",
    _F + "t-hop from hop-limit 255",
    _F + "t-hop then accept",
    _F + "t-tc from traffic-class ef",
    _F + "t-tc then accept",
    _F + "t-est from next-header tcp",
    _F + "t-est from tcp-established",
    _F + "t-est then accept",
    _F + "t-flags from next-header tcp",
    _F + 't-flags from tcp-flags "syn & !ack"',
    _F + "t-flags then accept",
    _F + "t-pp from payload-protocol tcp",
    _F + "t-pp then accept",
    _F + "t-nhx from next-header-except tcp",
    _F + "t-nhx then accept",
]) + "\n"


def _term_block(name: str, frm: list[str], then: list[str], block: bool = False) -> list[str]:
    out = [f"            term {name} {{", "                from {"]
    out += [f"                    {x}" for x in frm]
    out.append("                }")
    if len(then) == 1 and not block:
        out.append(f"                then {then[0]}")
    else:
        out += ["                then {"] + [f"                    {x}" for x in then] + ["                }"]
    out.append("            }")
    return out


def _addr(word: str, *values: str) -> list[str]:
    return [f"{word} {{"] + [f"    {v};" for v in values] + ["}"]


J_F2 = "\n".join(
    ["policy-options {", "    prefix-list BOGO-V6-PL {", "        2001:db8:bad::/48;", "        2001:db8:bad:1::1/128;",
     "    }", "}", "firewall {", "    family inet6 {", "        filter BOGO-V6 {"]
    + _term_block("t-ssh", _addr("source-address", "2001:db8:a::/48") + ["next-header tcp;", "destination-port ssh;"],
                  ["accept;"])
    + _term_block("t-num", _addr("destination-address", "2001:0db8:0000:0000:0000:0000:0000:000b/128")
                  + ["next-header 6;", "source-port 1024-65535;", "destination-port [ 80 443 8080-8081 ];"],
                  ["count BOGO-V6-NUM;", "accept;"])
    + _term_block("t-nd", ["next-header icmp6;", "icmp-type [ neighbor-solicit neighbor-advertisement ];"], ["accept;"])
    + _term_block("t-icmpnum", ["next-header 58;", "icmp-type 128;", "icmp-code 0;"], ["accept;"])
    + _term_block("t-nolen", _addr("source-address", "2001:db8:f::1/128"), ["count BOGO-V6-NOLEN;", "next term;"])
    + _term_block("t-exc", _addr("address", "2001:db8:e::/48", "2001:db8:e:1::/64 except"), ["discard;"])
    + _term_block("t-pl", _addr("source-prefix-list", "BOGO-V6-PL") + _addr("destination-prefix-list", "BOGO-V6-PL except"),
                  ["reject;"], block=True)
    + _term_block("t-udp", ["next-header udp;", "port domain;"], ["syslog;", "discard;"])
    + _term_block("t-bits", _addr("source-address", "2001:db8:c::1/48"), ["count BOGO-V6-BITS;"])
    + _term_block("t-hop", ["hop-limit 255;"], ["accept;"])
    + _term_block("t-tc", ["traffic-class ef;"], ["accept;"])
    + _term_block("t-est", ["next-header tcp;", "tcp-established;"], ["accept;"])
    + _term_block("t-flags", ["next-header tcp;", 'tcp-flags "syn & !ack";'], ["accept;"])
    + _term_block("t-pp", ["payload-protocol tcp;"], ["accept;"])
    + _term_block("t-nhx", ["next-header-except tcp;"], ["accept;"])
    + ["        }", "    }", "}"]) + "\n"

TERMS = ["t-ssh", "t-num", "t-nd", "t-icmpnum", "t-nolen", "t-exc", "t-pl", "t-udp", "t-bits", "t-hop", "t-tc",
         "t-est", "t-flags", "t-pp", "t-nhx"]
VARIANTS = {"V0": [], "V1": ["t-bits"], "V2": ["t-bits", "t-hop", "t-tc"],
            "V3": ["t-bits", "t-hop", "t-tc", "t-est", "t-flags"],
            "V4": ["t-bits", "t-hop", "t-tc", "t-est", "t-flags", "t-pp", "t-nhx"],
            "V5": ["t-bits", "t-hop", "t-tc", "t-est", "t-flags", "t-pp", "t-nhx", "t-nd", "t-icmpnum"]}


def fixture(form: str, variant: str) -> Config:
    off = VARIANTS[variant]
    if form == "set":
        return cfg(J_F1 + "".join(f"deactivate firewall family inet6 filter BOGO-V6 term {t}\n" for t in off))
    text = J_F2
    for t in off:
        text = text.replace(f"            term {t} {{", f"            inactive: term {t} {{")
    return cfg(text)


def test_fixture_both_forms_read_the_same() -> None:
    # J-F2 is built here by helpers; it must give the 51 statements of J-F1, in the same order (15.1)
    from bogolang import junos
    assert len(J_F1.splitlines()) == 51
    assert [s.path for s in junos._read(J_F2)[0]] == [s.path for s in junos._read(J_F1)[0]]


A, B, Z = "2001:db8:a::5", "2001:db8::b", "2001:db8:9::9"
E, E1, X, X1 = "2001:db8:e::5", "2001:db8:e:1::5", "2001:db8:bad::7", "2001:db8:bad:1::1"
F_, C_ = "2001:db8:f::1", "2001:db8:c::5"
BLONG = "2001:0DB8:0000:0000:0000:0000:0000:000B"


def FW(t: str) -> str:
    return f"term {t} of filter BOGO-V6"


FBITS = ("AclError: The prefix '2001:db8:c::1/48' in term t-bits of filter BOGO-V6 has bits set after its "
         "length. The filter test does not know how the device reads it.")
FND = COND("icmp-type neighbor-solicit", "t-nd", "BOGO-V6")
FQ3, FQ10, FQ11, FQ12, FQ19 = (A, Z, "tcp", 23, 40000), (Z, Z, "udp", 123, 456), (Z, Z, "icmp", 0, 0), \
    (Z, Z, "ip", 0, 0), (F_, Z, "tcp", 22, 40000)

FIXTURE_CASES = [
    ("V0", (A, Z, "tcp", 22, 40000), "permitted by line 1: t-ssh"),
    ("V0", (A, Z, "tcp", 22, 0), "permitted by line 1: t-ssh"),
    ("V0", FQ3, FBITS),
    ("V0", (Z, B, "tcp", 443, 50000), "permitted by line 2: t-num"),
    ("V0", (Z, BLONG, "tcp", 443, 50000), "permitted by line 2: t-num"),
    ("V0", (Z, B, "tcp", 443, 0), GIVE("src_port", "t-num", "BOGO-V6")),
    ("V0", (Z, B, "tcp", 8082, 1024), FBITS),
    ("V0", (Z, B, "udp", 53, 5353), "denied by line 8: t-udp"),
    ("V0", (Z, Z, "udp", 123, 0), EITHER("t-udp", "BOGO-V6")),
    ("V0", FQ10, FBITS),
    ("V0", FQ11, FND),
    ("V0", FQ12, FND),
    ("V0", (A, Z, "ip", 0, 0), ONLY("tcp", "t-ssh", "BOGO-V6")),
    ("V0", (Z, B, "ip", 0, 0), ONLY("tcp", "t-num", "BOGO-V6")),
    ("V0", (E, Z, "tcp", 80, 1024), "denied by line 6: t-exc"),
    ("V0", (E1, Z, "tcp", 80, 1024), FBITS),
    ("V0", (Z, E, "udp", 53, 53), "denied by line 6: t-exc"),
    ("V0", (X, X1, "tcp", 80, 1024), FBITS),
    ("V0", FQ19, FBITS),
    ("V0", (A, Z, "icmp", 0, 0), FND),
    ("V0", ("192.0.2.1", "198.51.100.1", "tcp", 22, 0), FAM6("BOGO-V6")),
    ("V0", (A, "192.0.2.1", "tcp", 22, 0), FAM6("BOGO-V6")),
    ("V0", ("2001:db8:a::5%eth0", Z, "tcp", 22, 0), ZONE("2001:db8:a::5%eth0")),
    ("V1", FQ3, COND("hop-limit 255", "t-hop", "BOGO-V6")),
    ("V1", FQ19, COND("hop-limit 255", "t-hop", "BOGO-V6")),
    ("V1", (C_, Z, "tcp", 22, 40000), COND("hop-limit 255", "t-hop", "BOGO-V6")),
    ("V2", FQ3, COND("tcp-established", "t-est", "BOGO-V6")),
    ("V2", FQ10, COND("next-header-except tcp", "t-nhx", "BOGO-V6")),
    ("V3", FQ3, "permitted by line 9: t-pp"),
    ("V3", FQ10, COND("next-header-except tcp", "t-nhx", "BOGO-V6")),
    ("V4", FQ3, IMPLICIT),
    ("V4", FQ10, IMPLICIT),
    ("V4", FQ12, FND),
    ("V5", FQ11, END_ICMP("BOGO-V6")),
    ("V5", FQ12, ONLY("udp", "t-udp", "BOGO-V6")),
    ("V5", FQ3, IMPLICIT),
]


@pytest.mark.parametrize("form", ["set", "braces"])
@pytest.mark.parametrize("variant,q,expected", FIXTURE_CASES)
def test_fixture_cases(form: str, variant: str, q: tuple[str, str, str, int, int], expected: str) -> None:
    src, dst, proto, port, sport = q
    assert res(fixture(form, variant), "BOGO-V6", src, dst, proto, port, sport) == expected


@pytest.mark.parametrize("form", ["set", "braces"])
def test_fixture_find(form: str) -> None:
    c = fixture(form, "V0")
    f = acl(c, "BOGO-V6")
    assert (repr(f), f.kind, list(f.lines)) == ("Acl(BOGO-V6, filter6, 15 terms)", "filter6", TERMS)
    assert repr(acl(c, " BOGO-V6 ")) == "Acl(BOGO-V6, filter6, 15 terms)"
    assert made(c, "BOGO-V6-PL") == NOFILTER("BOGO-V6-PL", "none")
    lines = {v: list(acl(fixture(form, v), "BOGO-V6").lines) for v in VARIANTS}
    assert lines["V1"].index("t-hop") == 8
    assert lines["V2"][8:] == ["t-est", "t-flags", "t-pp", "t-nhx"]
    assert lines["V3"][8:] == ["t-pp", "t-nhx"] and len(lines["V4"]) == 8
    assert lines["V5"] == ["t-ssh", "t-num", "t-nolen", "t-exc", "t-pl", "t-udp"]


# --- J-T1 to J-T7: finding, family, zone, the question -----------------------------------------------

G_SET = f"{G}term a from next-header tcp\n{G}term a then accept\n{G}term b then discard\n"
G_BRACES = ("firewall {\n    family inet6 {\n        filter G {\n            term a {\n                from {\n"
            "                    next-header tcp;\n                }\n                then accept;\n            }\n"
            "            term b {\n                then discard;\n            }\n        }\n    }\n}\n")


@pytest.mark.parametrize("text", [G_SET, G_BRACES])
def test_j_t1_find(text: str) -> None:
    for name in ("G", " G "):
        assert made(cfg(text), name) == "Acl(G, filter6, 2 terms) filter6 ['a', 'b']"


def test_j_t2_one_name_in_both_families() -> None:
    c = cfg("set firewall family inet filter G term x then accept\n" + G_SET)
    assert made(c, "G") == "Acl(G, filter, 1 terms) filter ['x']"
    assert res(c, "G", "192.0.2.1", "198.51.100.1") == "permitted by line 1: x"
    assert res(c, "G", S0, D0) == "ValueError: The access-list test reads IPv4 lists only."
    off_set = cfg("set firewall family inet filter G term x then accept\n" + G_SET
                  + "deactivate firewall family inet filter G\n")
    off_braces = cfg("firewall {\n    family inet {\n        inactive: filter G {\n            term x {\n"
                     "                then accept;\n            }\n        }\n    }\n}\n" + G_BRACES)
    for c in (off_set, off_braces):
        assert made(c, "G") == "Acl(G, filter6, 2 terms) filter6 ['a', 'b']"
        assert res(c, "G", S0, D0, "tcp", 22) == "permitted by line 1: a"


def test_j_t3_missing_name() -> None:
    assert made(cfg(G_SET), "NOPE") == NOFILTER("NOPE", "none")
    assert made(cfg(G_SET + "set firewall family inet filter F term x then accept\n"), "NOPE") == NOFILTER("NOPE", "F")


def test_j_t4_switched_off() -> None:
    gone = NOFILTER("G", "none")
    assert made(cfg(G_SET + "deactivate firewall family inet6 filter G\n"), "G") == gone
    assert made(cfg(G_BRACES.replace("        filter G {", "        inactive: filter G {")), "G") == gone
    c = cfg(G_SET + "deactivate firewall family inet6 filter G term a\n")
    assert list(acl(c, "G").lines) == ["b"]
    assert res(c, "G", S0, D0, "tcp", 22) == "denied by line 1: b"
    c = cfg(G_SET + "deactivate firewall family inet6 filter G term a from next-header tcp\n")
    assert res(c, "G", S0, D0, "udp", 53) == "permitted by line 1: a"
    c = cfg(G_SET + "deactivate firewall family inet6 filter G term a\ndeactivate firewall family inet6 filter G term b\n")
    assert made(c, "G") == "Acl(G, filter6, 0 terms) filter6 []"
    assert res(c, "G", S0, D0, "tcp", 22) == IMPLICIT
    assert res(c, "G", S0, D0, "icmp") == END_ICMP()
    assert made(cfg(G_SET + "deactivate firewall family inet6\n"), "G") == gone
    assert made(cfg(G_SET + "deactivate firewall\n"), "G") == gone
    assert made(cfg(G_SET + "set firewall family inet filter F term x then accept\ndeactivate firewall\n"), "G") == gone


def test_j_t5_family() -> None:
    c = cfg(G_SET)
    assert res(c, "G", "192.0.2.1", D0) == FAM6()
    assert res(c, "G", S0, "198.51.100.1") == FAM6()
    assert res(c, "G", "192.0.2.1", "198.51.100.1") == FAM6()
    with pytest.raises(AclError) as e:
        acl(c, "G").permits(IP("192.0.2.1"), IP(D0))
    assert type(e.value) is AclError
    inet = cfg("set firewall family inet filter F term x then accept\n")
    assert res(inet, "F", S0, D0) == "ValueError: The access-list test reads IPv4 lists only."


def test_j_t6_zone() -> None:
    c = cfg(G_SET)
    assert res(c, "G", "2001:db8:1::1%eth0", D0) == ZONE("2001:db8:1::1%eth0")
    assert res(c, "G", S0, "2001:db8:2::1%7") == ZONE("2001:db8:2::1%7")
    assert res(c, "G", "2001:db8:1::1%eth0", "2001:db8:2::1%7") == ZONE("2001:db8:1::1%eth0")


def test_j_t7_question_order() -> None:
    c = cfg(G_SET)
    assert res(c, "G", "192.0.2.1", D0, "gre") == "ValueError: protocol must be one of ip, tcp, udp, icmp, not 'gre'"
    assert res(c, "G", "192.0.2.1", D0, "tcp", 70000) == FAM6()
    assert res(c, "G", "2001:db8:1::1%eth0", D0, "tcp", 70000) == ZONE("2001:db8:1::1%eth0")
    assert res(c, "G", S0, D0, "tcp", 70000) == "ValueError: a port is a whole number from 0 to 65535, not 70000"
    assert res(c, "G", S0, D0, "icmp", 80) == 'ValueError: A port needs protocol="tcp" or protocol="udp".'
    assert res(c, "G", S0, D0, "ip", 80) == 'ValueError: A port needs protocol="tcp" or protocol="udp".'
    assert res(c, "G", S0, D0, "tcp", True) == "ValueError: a port is a whole number from 0 to 65535, not True"


# --- J-T8 to J-T13: addresses and prefix lists -------------------------------------------------------

@pytest.mark.parametrize("word,src,expected", [
    ("2001:DB8:1::/48", S0, A_), ("2001:DB8:1::/48", D0, B_),
    ("2001:0db8:0001:0000:0000:0000:0000:0001/128", S0, A_),
    ("2001:0db8:0001:0000:0000:0000:0000:0001/128", "2001:db8:1::2", B_),
    ("2001:db8:1::1", S0, A_), ("2001:db8:1::1", "2001:db8:1::2", B_),
    ("::/0", S0, A_),
    ("2001:db8:1::/127", "2001:db8:1::", A_), ("2001:db8:1::/127", S0, A_),
    ("2001:db8:1::/127", "2001:db8:1::2", B_),
    ("::ffff:192.0.2.0/120", "::ffff:192.0.2.9", A_), ("::ffff:192.0.2.0/120", "::ffff:198.51.100.9", B_),
    ("2001:db8::/32", "2001:DB8:1::1", A_),
])
def test_j_t8_addresses(word: str, src: str, expected: str) -> None:
    assert res(probe(f"source-address {word}"), "G", src, D0, "tcp", 22) == expected


@pytest.mark.parametrize("word", ["192.0.2.0/24", "192.0.2.1", "2001:db8::/129", "2001:db8::/064", "2001:db8::/+32",
                                  "2001:db8::/", "2001:db8::/32/64", "2001:db8::1%1/128", "2001:db8:::/48",
                                  "2001:db8::/３２", "2001:ｄb8::/32", "g::/16", "2001:db8::/1e2",
                                  "2001:db8::/" + "1" * 5000])
def test_j_t9_not_readable(word: str) -> None:
    assert res(probe(f"source-address {word}"), "G", S0, D0, "tcp", 22) == PREFIX6(word)


@pytest.mark.parametrize("word", ["2001:db8::1/32", "2001:db8:c::1/48", "2001:db8::/0", "2001:db8::1/127"])
def test_j_t10_host_bits(word: str) -> None:
    assert res(probe(f"source-address {word}"), "G", S0, D0, "tcp", 22) == BITS6(word)


def test_j_t10_addresses_before_protocol() -> None:
    c = probe("source-address 2001:db8::1/32", "next-header udp")
    assert res(c, "G", S0, D0, "tcp", 22) == BITS6("2001:db8::1/32")


def accept_a(*conds: str) -> Config:
    lines = [f"{G}term a from {x}" for x in conds]
    return cfg("\n".join(lines + [f"{G}term a then accept", f"{G}term b then discard"]) + "\n")


def test_j_t11_longest_prefix_and_except() -> None:
    pa, db = "permitted by line 1: a", "denied by line 2: b"
    c = accept_a("address 2001:db8::/32", "address 2001:db8:1::/48 except")
    assert res(c, "G", S0, D0, "tcp", 22) == pa
    assert res(c, "G", S0, "2001:db8:1::2", "tcp", 22) == db
    c = accept_a("source-address 2001:db8:1::/48 except")
    assert res(c, "G", S0, D0, "tcp", 22) == db
    assert res(c, "G", "2001:db8:9::1", D0, "tcp", 22) == db
    c = accept_a("source-address 2001:db8:1::/48", "source-address 2001:db8:1::/48 except")
    assert res(c, "G", S0, D0, "tcp", 22) == db
    c = accept_a("source-address 2001:db8:1::/48", "destination-address 2001:db8:2::/48")
    assert res(c, "G", S0, D0, "tcp", 22) == pa
    assert res(c, "G", D0, S0, "tcp", 22) == db
    c = accept_a("source-address 2001:db8:1::/48", "source-address 2001:db8:1:5::/64 except",
                 "source-address 2001:db8:1:5:5::/80")
    assert res(c, "G", "2001:db8:1:5:5::1", D0, "tcp", 22) == pa
    assert res(c, "G", "2001:db8:1:5::1", D0, "tcp", 22) == db


def plist(*entries: str) -> str:
    return "".join(f"set policy-options prefix-list P {e}\n" for e in entries)


def test_j_t12_prefix_lists() -> None:
    def ask(extra: str, src: str = S0) -> str:
        return res(probe("source-prefix-list P", extra=extra), "G", src, D0, "tcp", 22)

    assert ask(plist("2001:db8:1::/48")) == A_
    assert ask(plist("2001:db8:1::/48"), "2001:db8:9::1") == B_
    assert ask(plist("2001:db8:1::1")) == A_
    assert ask(plist("2001:db8:1::1"), "2001:db8:1::2") == B_
    assert ask(plist("2001:DB8:1::/48")) == A_
    assert ask("") == "AclError: The prefix list 'P' of term a of filter G is not in this configuration."
    assert ask("set policy-options prefix-list P\n") == \
        "AclError: The prefix list 'P' of term a of filter G is empty. The test cannot say what it matches."
    path = 'apply-path "interfaces <*> unit <*> family inet6 address <*>"'
    assert ask(plist(path)) == PREFIX6(path)
    assert ask(plist("192.0.2.0/24", "2001:db8:1::/48")) == MIX("P", "192.0.2.0/24")
    assert ask(plist("2001:db8:1::/48", "192.0.2.0/24")) == MIX("P", "192.0.2.0/24")
    assert ask(plist("192.0.2.1/24")) == MIX("P", "192.0.2.1/24")
    assert ask(plist("2001:db8:1::1/48")) == BITS6("2001:db8:1::1/48")
    assert ask("set groups X policy-options prefix-list P 2001:db8:1::/48\n") == \
        "AclError: The prefix list 'P' of term a of filter G is not in this configuration."


def test_j_t13_lists_shared_and_either_side() -> None:
    lists = "set policy-options prefix-list P4 192.0.2.0/24\nset policy-options prefix-list P6 2001:db8:1::/48\n"
    c = cfg(lists + "set firewall family inet filter F term x from source-prefix-list P4\n"
            "set firewall family inet filter F term x then accept\n")
    assert res(c, "F", "192.0.2.1", "198.51.100.1", "tcp", 22) == "permitted by line 1: x"
    assert res(probe("source-prefix-list P6", extra=lists), "G", S0, D0, "tcp", 22) == A_
    k8 = cfg("set policy-options prefix-list P 192.0.2.0/24\nset policy-options prefix-list P 2001:db8::/32\n"
             "set firewall family inet filter F term a from source-prefix-list P\n"
             "set firewall family inet filter F term a then discard\n")
    assert res(k8, "F", "192.0.2.1", "198.51.100.1") == \
        "AclError: The filter test cannot read the IPv4 prefix '2001:db8::/32' in term a of filter F."
    c = probe("prefix-list P6", extra=lists)
    assert res(c, "G", S0, D0, "tcp", 22) == A_
    assert res(c, "G", D0, S0, "tcp", 22) == A_
    assert res(c, "G", "2001:db8:9::1", "2001:db8:9::2", "tcp", 22) == B_
    assert res(probe("destination-prefix-list P6 except", extra=lists), "G", D0, S0, "tcp", 22) == B_


# --- J-T14 to J-T19: protocols and conditions --------------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    ("tcp", [A_, B_, B_, ONLY("tcp")]), ("6", [A_, B_, B_, ONLY("tcp")]),
    ("udp", [B_, A_, B_, ONLY("udp")]), ("17", [B_, A_, B_, ONLY("udp")]),
    ("icmp6", [B_, B_, A_, ONLY("icmp6")]), ("58", [B_, B_, A_, ONLY("icmp6")]),
    ("icmp", [B_, B_, ICMP4, ONLY("icmp")]), ("1", [B_, B_, B_, ONLY("1")]),
] + [(v, [B_, B_, B_, ONLY(v)]) for v in ("egp", "esp", "gre", "igmp", "ipip", "ipv6", "no-next-header", "ospf",
                                            "pim", "rsvp", "sctp", "vrrp", "2", "47", "50", "59", "255")])
def test_j_t14_next_header(value: str, expected: list[str]) -> None:
    assert four(probe(f"next-header {value}")) == expected


@pytest.mark.parametrize("value", ["hop-by-hop", "routing", "fragment", "dstopts", "ah", "0", "43", "44", "51", "60",
                                   "135"])
def test_j_t15_extension_headers(value: str) -> None:
    assert four(probe(f"next-header {value}")) == [EXT(value)] * 4


@pytest.mark.parametrize("value", ["icmpv6", "mobility", "TCP", "Tcp", "06", "00", "256", "1000", "6-17", "６",
                                   "-1", "9" * 5000])
def test_j_t15_unknown(value: str) -> None:
    assert four(probe(f"next-header {value}")) == [UNPROTO(value)] * 4


def test_j_t16_ext_only_when_reached() -> None:
    c = probe("source-address 2001:db8:9::/48", "next-header routing")
    assert res(c, "G", S0, D0, "tcp", 22) == B_
    assert res(c, "G", "2001:db8:9::1", D0, "tcp", 22) == EXT("routing")
    c = probe("next-header tcp", "next-header routing")
    assert res(c, "G", S0, D0, "udp", 53) == EXT("routing")
    assert res(c, "G", S0, D0, "tcp", 22) == EXT("routing")
    c = probe("source-address 2001:db8:9::/48", "next-header icmp")
    assert res(c, "G", S0, D0, "icmp") == B_
    assert res(c, "G", "2001:db8:9::1", D0, "icmp") == ICMP4
    assert res(probe("next-header icmp", "next-header routing"), "G", S0, D0, "icmp") == EXT("routing")
    assert res(probe("next-header routing", "next-header icmp"), "G", S0, D0, "icmp") == EXT("routing")


def braces_probe(cond: str) -> Config:
    return cfg("firewall {\n    family inet6 {\n        filter G {\n            term a {\n                from {\n"
               f"                    {cond};\n                }}\n                then discard;\n            }}\n"
               "            term b {\n                then accept;\n            }\n        }\n    }\n}\n")


def test_j_t17_payload_protocol() -> None:
    assert four(probe("payload-protocol tcp")) == [A_, B_, B_, ONLY("tcp")]
    assert four(probe("next-header tcp", "payload-protocol udp")) == [B_, B_, B_, ONLY("tcp, udp")]
    assert four(probe("next-header tcp", "payload-protocol tcp")) == [A_, B_, B_, ONLY("tcp")]
    assert four(probe("payload-protocol 58")) == [B_, B_, A_, ONLY("icmp6")]
    assert four(probe("payload-protocol fragment")) == [EXT("fragment")] * 4
    assert four(probe("next-header udp", "payload-protocol routing")) == [B_, EXT("routing"), B_, EXT("routing")]
    assert four(probe("payload-protocol mobility")) == [UNPROTO("mobility")] * 4
    assert four(probe("next-header-except tcp")) == [COND("next-header-except tcp")] * 4
    assert four(probe("payload-protocol-except tcp")) == [COND("payload-protocol-except tcp")] * 4
    assert four(probe("payload-protocol icmp")) == [B_, B_, ICMP4, ONLY("icmp")]
    assert four(probe("next-header icmp6", "payload-protocol icmp")) == [B_, B_, ICMP4, ONLY("icmp6, icmp")]
    assert four(braces_probe("next-header [ tcp udp ]")) == [A_, A_, B_, ONLY("tcp, udp")]
    assert four(braces_probe("payload-protocol [ tcp udp ]")) == [A_, A_, B_, ONLY("tcp, udp")]


REFUSED = ["apply-groups G1", "apply-groups-except G1", "destination-class C1", "destination-class-except C1",
           "destination-port-except 22", "ecn 1", "flexible-match-mask M1", "flexible-match-range R1",
           "forwarding-class FC1", "forwarding-class-except FC1", "hop-limit 255", "hop-limit-except 255",
           "icmp-code 0", "icmp-code-except 0", "icmp-type echo-request", "icmp-type-except echo-request",
           "interface ge-0/0/1.0", "interface-group 1", "interface-group-except 1", "interface-set S1",
           "loss-priority high", "loss-priority-except high", "next-header-except tcp", "packet-length 100",
           "packet-length-except 100", "payload-protocol-except tcp", "policy-map P1", "policy-map-except P1",
           "port-except 22", "service-filter-hit", "source-class C1", "source-class-except C1",
           "source-port-except 22", "tcp-established", 'tcp-flags "syn & !ack"', "tcp-initial", "traffic-class ef",
           "traffic-class-except ef", "vxlan V1", "protocol tcp", "protocol-except tcp", "extension-headers routing",
           "flow-label 1", "is-fragment", "destination-port [ 22 80 ]", "next-header [ tcp udp ]"]


@pytest.mark.parametrize("cond", REFUSED)
def test_j_t18_conditions_refused(cond: str) -> None:
    assert res(probe(cond), "G", S0, D0, "tcp", 22) == COND(cond)
    assert res(probe(cond, "source-address 2001:db8:9::/48"), "G", S0, D0, "tcp", 22) == B_


def test_j_t19_icmp_type() -> None:
    c = probe("next-header icmp6", "icmp-type echo-request")
    assert res(c, "G", S0, D0, "tcp", 22) == B_
    assert res(c, "G", S0, D0, "icmp") == COND("icmp-type echo-request")
    assert res(c, "G", S0, D0) == COND("icmp-type echo-request")
    assert res(probe("icmp-type neighbor-solicit"), "G", S0, D0, "tcp", 22) == COND("icmp-type neighbor-solicit")


# --- J-T20 to J-T22: ports, actions, the end ---------------------------------------------------------

def test_j_t20_ports() -> None:
    c = probe("next-header tcp", "destination-port ssh")
    assert res(c, "G", S0, D0, "tcp", 22, 1000) == A_
    assert res(c, "G", S0, D0, "tcp", 23) == B_
    assert res(c, "G", S0, D0, "tcp", 22, 0) == A_
    c = probe("next-header tcp", "destination-port 1024-2048")
    assert res(c, "G", S0, D0, "tcp", 1024) == A_
    assert res(c, "G", S0, D0, "tcp", 2049) == B_
    c = probe("next-header tcp", "source-port 1024-65535")
    assert res(c, "G", S0, D0, "tcp", 80, 0) == GIVE("src_port")
    assert res(c, "G", S0, D0, "tcp", 80, 1023) == B_
    c = probe("next-header udp", "port domain")
    assert res(c, "G", S0, D0, "udp", 53, 0) == A_
    assert res(c, "G", S0, D0, "udp", 123, 0) == EITHER()
    assert res(c, "G", S0, D0, "udp", 123, 53) == A_
    assert res(c, "G", S0, D0, "udp", 123, 456) == B_
    c = probe("destination-port 22")
    assert res(c, "G", S0, D0, "icmp") == BYPORT
    assert res(c, "G", S0, D0) == BYPORT
    for v in ("２２", "²", "99999", "1" * 6000, "nosuch", "ssh-http", "２２-８０",
              "000000000000000000022-" + "9" * 5000):
        assert res(probe("next-header tcp", f"destination-port {v}"), "G", S0, D0, "tcp", 22) == PORTNAME(v)
    assert res(probe("next-header tcp", "destination-port 2048-1024"), "G", S0, D0, "tcp", 22) == \
        "AclError: The filter test cannot read the ports '2048-1024' in term a of filter G."
    assert res(probe("next-header tcp", "destination-port 0080"), "G", S0, D0, "tcp", 80) == A_
    assert res(probe("next-header tcp", "destination-port 0000000000022"), "G", S0, D0, "tcp", 22) == A_


def test_j_t20_thousands_of_leading_zeros() -> None:
    """J-D25: leading zeros are kept, the value is the number; never Python's own error (code review)."""
    z = "0" * 6000
    c = probe("next-header tcp", f"destination-port {z}22")
    assert res(c, "G", S0, D0, "tcp", 22) == A_
    assert res(c, "G", S0, D0, "tcp", 23) == B_
    c = probe("next-header tcp", f"destination-port {z}20-{z}25")
    assert res(c, "G", S0, D0, "tcp", 22) == A_
    assert res(c, "G", S0, D0, "tcp", 26) == B_


def test_j_t5_family_before_zone() -> None:
    """A question that mixes the families is J-FAM6, even when one address has a zone index."""
    c = cfg(G_SET)
    assert res(c, "G", "fe80::1%a", "192.0.2.1", "tcp", 22) == FAM6()
    assert res(c, "G", "192.0.2.1", "fe80::1%a", "tcp", 22) == FAM6()


@pytest.mark.parametrize("actions,expected", [
    (["reject"], "denied by line 1: a"), (["reject tcp-reset"], "denied by line 1: a"),
    (["reject address-unreachable"], "denied by line 1: a"), (["count C1"], "permitted by line 1: a"),
    (["next term"], "permitted by line 2: b"), (["count C1", "discard"], "denied by line 1: a"),
    (["log", "accept"], "permitted by line 1: a"),
    (["accept", "discard"], "AclError: The filter test cannot read term a of filter G: it has more than one final action."),
    (["policer P1"], "AclError: The filter test does not understand the action 'policer P1' in term a of filter G."),
    (["routing-instance R1"],
     "AclError: The filter test does not understand the action 'routing-instance R1' in term a of filter G."),
])
def test_j_t21_actions(actions: list[str], expected: str) -> None:
    lines = [f"{G}term a from source-address 2001:db8:1::/48"] + [f"{G}term a then {x}" for x in actions]
    c = cfg("\n".join(lines + [f"{G}term b then accept"]) + "\n")
    assert res(c, "G", S0, D0, "tcp", 22) == expected


def test_j_t22_the_end_and_order() -> None:
    c = cfg(f"{G}term a from source-address 2001:db8:9::/48\n{G}term a then discard\n")
    assert four(c) == [IMPLICIT, IMPLICIT, END_ICMP(), END_IP()]
    c = cfg(f"{G}interface-specific\n")
    assert repr(acl(c, "G")) == "Acl(G, filter6, 0 terms)"
    assert four(c) == [IMPLICIT, IMPLICIT, END_ICMP(), END_IP()]
    c = cfg(f"{G}term a then next term\n")
    assert [res(c, "G", S0, D0, "tcp", 22), res(c, "G", S0, D0, "icmp")] == [IMPLICIT, END_ICMP()]
    c = cfg(f"{G}term a filter H\n{G}term a from source-address 2001:db8:9::/48\n")
    assert res(c, "G", S0, D0, "tcp", 22) == \
        "AclError: The filter test does not understand 'filter H' in term a of filter G."
    assert made(cfg(f"{G}accounting-profile P1\n{G}term a then accept\n"), "G") == \
        "AclError: The filter test does not understand 'accounting-profile P1' in filter G."
    assert res(probe("next-header mobility", "hop-limit 5"), "G", S0, D0, "tcp", 22) == UNPROTO("mobility")
    assert res(probe("hop-limit 5", "next-header mobility"), "G", S0, D0, "tcp", 22) == COND("hop-limit 5")
    assert res(probe("next-header routing", "hop-limit 5"), "G", S0, D0, "tcp", 22) == COND("hop-limit 5")
    assert res(probe("hop-limit 5", "next-header routing"), "G", S0, D0, "tcp", 22) == COND("hop-limit 5")
    assert res(probe("next-header routing", "destination-port nosuch"), "G", S0, D0, "tcp", 22) == EXT("routing")
    assert res(probe("next-header tcp", "destination-port nosuch"), "G", S0, D0) == PORTNAME("nosuch")
    assert res(probe("next-header udp", "hop-limit 5"), "G", S0, D0, "tcp", 22) == B_
    assert res(probe("next-header mobility", "next-header tcp"), "G", S0, D0, "udp", 53) == UNPROTO("mobility")
    assert res(probe("source-address 192.0.2.0/24", "next-header udp"), "G", S0, D0, "tcp", 22) == \
        PREFIX6("192.0.2.0/24")
    assert res(probe("source-prefix-list P", extra=plist("2001:db8::1/32", "192.0.2.0/24")), "G", S0, D0, "tcp", 22) \
        == BITS6("2001:db8::1/32")
    assert res(probe("source-prefix-list P", extra=plist("192.0.2.0/24", "2001:db8::1/32")), "G", S0, D0, "tcp", 22) \
        == MIX("P", "192.0.2.0/24")
    c = probe("next-header udp", "destination-port nosuch")
    assert res(c, "G", S0, D0, "tcp", 22) == B_
    assert res(c, "G", S0, D0, "udp", 53, 9) == PORTNAME("nosuch")
    assert res(probe("next-header icmp", "hop-limit 5"), "G", S0, D0, "icmp") == COND("hop-limit 5")
    assert res(probe("hop-limit 5", "next-header icmp"), "G", S0, D0, "icmp") == COND("hop-limit 5")


def test_j_t22_pickle() -> None:
    f = acl(cfg(G_SET), "G")
    g = pickle.loads(pickle.dumps(f))
    assert (repr(g), g.kind, list(g.lines)) == (repr(f), "filter6", ["a", "b"])
    for q in ((S0, D0, "tcp", 22), (S0, D0, "udp", 53), (S0, D0, "icmp", 0)):
        assert str(g.permits(IP(q[0]), IP(q[1]), port=q[3], protocol=q[2])) == \
            str(f.permits(IP(q[0]), IP(q[1]), port=q[3], protocol=q[2]))
    errors = [probe("source-address 2001:db8::1/32"), probe("source-address g::/16"), probe("next-header routing"),
              probe("source-prefix-list P", extra=plist("192.0.2.0/24"))]
    for c in errors:
        with pytest.raises(AclError) as e:
            acl(c, "G").permits(IP(S0), IP(D0), port=22, protocol="tcp")
        back = pickle.loads(pickle.dumps(e.value))
        assert (type(back), str(back)) == (AclError, str(e.value))
    for src in ("192.0.2.1", "2001:db8::1%1"):
        with pytest.raises(ValueError) as e:
            f.permits(IP(src), IP(D0))
        back = pickle.loads(pickle.dumps(e.value))
        assert (type(back), str(back)) == (type(e.value), str(e.value))


def test_inet_filter_keeps_its_kind_and_repr() -> None:
    f = acl(cfg("set firewall family inet filter F term x then accept\n"), "F")
    assert (repr(f), f.kind) == ("Acl(F, filter, 1 terms)", "filter")
    c = cfg("set firewall family inet filter F term a then accept\nset firewall family inet filter F term a then discard\n"
            "set firewall family inet filter F term b then accept\n")
    assert res(c, "F", "192.0.2.1", "198.51.100.1", "tcp", 22) == \
        "AclError: The filter test cannot read term a of filter F: it has more than one final action."
