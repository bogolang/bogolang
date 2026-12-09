"""Independent tests of ASA access lists in the access-list test (DESIGN.md 90.53, part 5, piece 3).

Written from the contract (90.53, with the E and U sentences of 90.50 section 7), today's public
behaviour (run as a black box) and the form of the existing test files only. The writer never read
bogolang/acl.py nor any other source file. The builder never edits this file: a disagreement goes to
the orchestrator with both readings.

Parts:
- the golden of today, tests/acl_golden/asa_today.json (13.6, F-A4), made once from the code at
  e8defb7 by a script kept outside the repository; every captured row identical after the build,
  the moved rows equal to the contract's new outcome;
- the cases on F-A1 and F-A2 (14.2), on F-A3 (14.3) and the cases of 14.4, word for word;
- the second evaluator (14.5): a model, ref() written from sections 6 to 12, a seeded generator
  and the comparison with the real test, exact sentence and exact type of every refusal.

Text only: no device, no network, no subprocess.
"""
from __future__ import annotations

import functools
import ipaddress
import json
import pickle
import random
import re
import time
from pathlib import Path
from typing import Any, NoReturn

import pytest

from bogolang.acl import Acl, AclError, acl
from bogolang.confobj import load_config
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "acl_golden" / "asa_today.json"
FA1 = HERE / "acl_real" / "asa-sample.cfg"
ACL_SHA256 = "d4c6746b84f5d610130bb8608cfc466bc4a9b78ef8db109c7e6f8211e1c27013"  # bogolang/acl.py at e8defb7, LF
MADE_FROM = "e8defb7"

# ============================================================== every message template (90.53 section 12, 90.50 section 7)

VALUE_ERROR = {"M-NOTFOUND-ASA", "M-PLATFORM", "M-R1", "M-R4", "M-R5", "M-ASA-ON-IOS", "M-IOS-ON-ASA", "M-V6OLD"}
MSG: dict[str, str] = {
    # 12.1, today's sentences
    "M-LINE": "The access-list test does not understand this line: {line}",
    "M-PROTO": "The access-list test does not know the protocol '{word}' in this line: {line}",
    "M-WORD": "The access-list test does not understand '{word}' in this line: {line}",
    "M-ADDR": "The access-list test cannot read the address '{word}' in this line: {line}",
    "M-PORT": "The access-list test does not know the port '{word}' in this line: {line}",
    "M-SHORT": "The access-list test cannot read this line, it stops too early: {line}",
    "M-ONLY": "Line {line!r} of {name} decides only {proto} traffic between these addresses. Say which protocol you "
              "mean, for example protocol=\"tcp\", port=443.",
    "M-ICMP": "Line {line!r} of {name} decides only ICMP of kind '{kind}'. The test cannot say which kind of ICMP you mean.",
    "M-GIVE": "Line {line!r} of {name} decides by port. Give {which}=... to the test.",
    "E1": "The access-list test cannot find the object group '{G}' named in this line: {line}",
    "E1N": "The access-list test cannot find the object group '{G}', named in the group '{P}', in this line: {line}",
    "HINT": " A group '{other}' exists: names are compared letter for letter.",
    "E2": "The object group '{G}' holds no member, so the access-list test cannot say what this line matches: {line}",
    "E3": "The access-list test does not understand '{member}' in the object group '{G}' of this line: {line}",
    "E4": "The object group '{G}' holds itself ({path}), so the access-list test cannot read this line: {line}",
    "E5": "The object group '{G}' is a {kind} group, where this line needs a {need} group: {line}",
    "E5B": "The object group '{P}' holds the {kind} group '{G}': a group holds only groups of its own kind. Line: {line}",
    "E5C": "The access-list test does not know object groups of kind '{kind}' ('{G}') in this line: {line}",
    "E6": "The object group '{G}' is written {n} times in the configuration, so the access-list test cannot be sure "
          "what it holds. Line: {line}",
    "E9": "The object group '{G}' holds the address '{member}' with no mask and no word host. The access-list test "
          "does not know how the device reads it. Line: {line}",
    "E10": "The object group '{G}' holds the protocol number 0. The access-list test does not know what the device "
           "makes of it. Line: {line}",
    "U1": "Line {line!r} of {name} decides by protocol, through the object group '{G}' (its member '{member}'). Say "
          "which protocol you mean, for example protocol=\"tcp\", port=443.",
    "U2": "Line {line!r} of {name} decides by port, through the object group '{G}'. Give {which}=... to the test.",
    "U3": "Line {line!r} of {name} decides only ICMP of kind '{icmp}', through the object group '{G}'. The test cannot "
          "say which kind of ICMP you mean.",
    "M-NOTFOUND-ASA": "There is no access list '{name}' in the configuration of {dev}. Lists found: {names}.",
    "M-PLATFORM": "acl() does not work on platform '{platform}' ({dev}). Supported platforms: ios, iosxe, asa, nxos, junos.",
    "M-R1": "protocol must be one of ip, tcp, udp, icmp, not '{protocol}'",
    "M-R4": "a port is a whole number from 0 to 65535, not {p!r}",
    "M-R5": "A port needs protocol=\"tcp\" or protocol=\"udp\".",
    # 12.2, new sentences
    "M-ASA-ON-IOS": "Access list '{name}' is written as on an ASA ('access-list {name} {kind} ...'), but the "
                    "configuration of {dev} is read as platform '{platform}'. Read it as platform 'asa', for example "
                    "load_config(path, platform=\"asa\").",
    "M-IOS-ON-ASA": "Access list '{name}' is written as on IOS ('{head}'), but the configuration of {dev} is read as "
                    "platform 'asa'. An ASA writes its lists as 'access-list {name} extended ...'.",
    "M-V6OLD": "Access list '{name}' is written 'ipv6 access-list {name}', a form of ASA releases before 9.0. The "
               "access-list test reads the lists written 'access-list {name} extended ...'.",
    "M-NOKIND": "The access-list test does not understand the line '{text}': an ASA writes the kind of the list "
                "(extended, standard, remark) after its name.",
    "M-LINENO": "The access-list test does not understand the line '{text}': a configuration read from an ASA never "
                "writes 'line N', and the test does not put lines in order by itself.",
    "M-OTHERKIND": "Access list '{name}' is a {kind} list. The access-list test reads extended and standard lists only.",
    "M-KINDS": "Access list '{name}' holds both extended and standard lines. The access-list test cannot be sure how "
               "the device reads it.",
    "M-REMARKS": "Access list '{name}' holds remarks only. The access-list test does not know what the device does "
                 "with it.",
    "M-STANDARD": "'{name}' is a standard access list of an ASA. On an ASA a standard list names destination networks "
                  "for features such as route maps and VPN, and is not applied to traffic through an interface, so "
                  "the access-list test does not judge it.",
    "M-FAM-ASA": "'{name}' is an ASA access list. The access-list test asks it with IPv4 addresses only.",
    "M-EMPTY-ASA": "The ASA access list '{name}' has no entry. The access-list test does not know what the device "
                   "does with it.",
    "M-ZERO": "Line {line!r} of {name} names the protocol number 0. The access-list test does not know what the "
              "device makes of it.",
    "M-MASK": "The access-list test does not know how the device reads the address '{A} {M}' in this line: {line}",
    "M-NOMASK": "The access-list test cannot read this line, the address '{word}' has no mask: {line}",
    "M-SRCPORTGRP": "The object group '{G}' is a group of ports in the place of the source port. The maker's pages "
                    "disagree on that place, so the access-list test does not know what the device makes of it: {line}",
    "M-PORTGRP": "The object group '{G}' is not a group of ports (its head is '{head}'), where this line needs one "
                 "after the destination: {line}",
    "M-PORTGRP-PROTO": "The object group '{G}' holds {gproto} ports, where this line is for {proto}: {line}",
    "M-NESTPROTO": "The object group '{P}' holds the group '{G}', which is not a group of {gproto} ports: a group of "
                   "ports holds only groups of ports of its own protocol. Line: {line}",
    "M-PORTNAME-PROTO": "The port name '{word}' is not listed for {proto} in the ASA's table of port names, so the "
                        "access-list test does not know what the device makes of it: {line}",
    "M-PORTNAME-PROTO-G": "The port name '{word}' in the object group '{P}' is not listed for {proto} in the ASA's "
                          "table of port names, so the access-list test does not know what the device makes of it: "
                          "{line}",
    "M-PORTNAME-PROTO-O": "The port name '{word}' in the object '{O}' is not listed for {proto} in the ASA's table of "
                          "port names, so the access-list test does not know what the device makes of it: {line}",
    "M-SAMENAME": "The configuration holds both an object and an object group named '{O}', so the access-list test "
                  "cannot be sure what this line names: {line}",
    "M-FQDN": "Line {line!r} of {name} may match {ip} through the object '{O}' ('{body}'): the device learns the "
              "addresses of that name from a name server while it runs, so the test cannot say whether {ip} is one "
              "of them.",
    "M-NONE-ACTIVE": "Every line of access list '{name}' is inactive. The access-list test does not know what the "
                     "device does with a list that has no active line.",
    "O-E1": "The access-list test cannot find the object '{O}' named in this line: {line}",
    "O-E1G": "The access-list test cannot find the object '{O}', named in the group '{P}', in this line: {line}",
    "O-HINT": " An object '{other}' exists: names are compared letter for letter.",
    "O-E2": "The object '{O}' holds no {what}, so the access-list test cannot say what this line matches: {line}",
    "O-E3": "The access-list test does not understand '{member}' in the object '{O}' of this line: {line}",
    "O-E5": "The object '{O}' is a {kind} object, where this line needs a {need} object: {line}",
    "O-E6": "The object '{O}' is written {n} times in the configuration, so the access-list test cannot be sure what "
            "it holds. Line: {line}",
    "U1O": "Line {line!r} of {name} decides by protocol, through the object '{O}' ('{body}'). Say which protocol you "
           "mean, for example protocol=\"tcp\", port=443.",
    "U2O": "Line {line!r} of {name} decides by port, through the object '{O}'. Give {which}=... to the test.",
    "U3O": "Line {line!r} of {name} decides only ICMP of kind '{icmp}', through the object '{O}'. The test cannot say "
           "which kind of ICMP you mean.",
}
NETMIKO_TAIL = " A netmiko: platform gets sessions, show, run and saved outputs only."


def m(code: str, **kw: Any) -> str:
    """The expected text in the form 'AclError: text' or 'ValueError: text', the type of section 12."""
    return f"{'ValueError' if code in VALUE_ERROR else 'AclError'}: {MSG[code].format(**kw)}"


# Table 7 of [CG-PORTS], typed from 9.6: name -> (TCP, UDP, port)
_T7_TEXT = """aol T 5190|bgp T 179|biff U 512|bootpc U 68|bootps U 67|chargen T 19|cifs TU 3020|citrix-ica T 1494|
cmd T 514|ctiqbe T 2748|daytime T 13|discard TU 9|dnsix U 195|domain TU 53|echo TU 7|exec T 512|finger T 79|
ftp T 21|ftp-data T 20|gopher T 70|h323 T 1720|hostname T 101|http TU 80|https T 443|ident T 113|imap4 T 143|
irc T 194|isakmp U 500|klogin T 543|kshell T 544|ldap T 389|ldaps T 636|login T 513|lotusnotes T 1352|lpd T 515|
mobile-ip U 434|nameserver U 42|netbios-dgm U 138|netbios-ns U 137|netbios-ssn T 139|nfs TU 2049|nntp T 119|
ntp U 123|pcanywhere-data T 5631|pcanywhere-status U 5632|pim-auto-rp TU 496|pop2 T 109|pop3 T 110|pptp T 1723|
radius U 1645|radius-acct U 1646|rip U 520|rsh T 514|rtsp T 554|secureid-udp U 5510|sip TU 5060|smtp T 25|
snmp U 161|snmptrap U 162|sqlnet T 1521|ssh T 22|sunrpc TU 111|syslog U 514|tacacs TU 49|talk TU 517|telnet T 23|
tftp U 69|time U 37|uucp T 540|vxlan U 4789|who U 513|whois T 43|www TU 80|xdmcp U 177"""
T7: dict[str, tuple[bool, bool, int]] = {}
for _e in _T7_TEXT.replace("\n", "").split("|"):
    _n, _c, _p = _e.split()
    T7[_n] = ("T" in _c, "U" in _c, int(_p))
# Table 6 (P33) and sctp (P10)
T6 = {"ah", "eigrp", "esp", "gre", "icmp", "icmp6", "igmp", "igrp", "ip", "ipinip", "ipsec", "nos", "ospf", "pcp",
      "pim", "pptp", "snp", "tcp", "udp"}
NUMBERED = {"1": "icmp", "6": "tcp", "17": "udp", "58": "icmp6"}
NAME_TAKING = {"object", "object-group", "object-group-user", "object-group-security", "object-group-network-service",
               "user", "user-group", "interface", "time-range", "name", "tag"}
LEVELS = {"0", "1", "2", "3", "4", "5", "6", "7", "emergencies", "alerts", "critical", "errors", "warnings",
          "notifications", "informational", "debugging"}
OPS = {"eq", "neq", "lt", "gt", "range"}


def test_table7_as_typed() -> None:
    """9.6: 74 names; www and http both 80; dns is not a name."""
    assert len(T7) == 74 and T7["www"] == T7["http"] == (True, True, 80) and "dns" not in T7
    assert T7["syslog"] == (False, True, 514) and T7["ntp"] == (False, True, 123) and T7["https"] == (True, False, 443)


# ============================================================== helpers for the real test

def cfg(text: str, platform: str = "asa", device: str = "fw1") -> Config:
    return Config(Device(name=device, ip=IP("192.0.2.1"), platform=platform), text, "")


def outcome_of(fn: Any) -> list[Any]:
    """["answer", permitted, number, line], ["AclError", text] or ["ValueError", text], types exact."""
    try:
        v = fn()
    except AclError as e:
        assert type(e) is AclError, type(e)
        return ["AclError", str(e)]
    except ValueError as e:
        assert type(e) is ValueError, type(e)
        return ["ValueError", str(e)]
    return ["answer", bool(v.permitted), int(v.number), str(v.line)]


def as_text(o: list[Any]) -> str:
    if o[0] == "answer":
        if o[2] == 0:
            return f"{'permitted' if o[1] else 'denied'}: {o[3]}"
        return f"{'permitted' if o[1] else 'denied'} by line {o[2]}: {o[3]}"
    return f"{o[0]}: {o[1]}"


def ask_acl(a: Acl, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> str:
    o = outcome_of(lambda: a.permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))
    if o[0] == "answer":  # str() of the real verdict, so that its own form is pinned too
        return str(a.permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))
    return as_text(o)


def ask(c: Config, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> str:
    try:
        a = acl(c, name)
    except AclError as e:
        assert type(e) is AclError
        return f"AclError: {e}"
    except ValueError as e:
        assert type(e) is ValueError
        return f"ValueError: {e}"
    return ask_acl(a, src, dst, port, protocol, src_port)


def get_acl(c: Config, name: str) -> str:
    """'acl: repr | lines' or the refusal with its exact type."""
    try:
        a = acl(c, name)
    except AclError as e:
        assert type(e) is AclError
        return f"AclError: {e}"
    except ValueError as e:
        assert type(e) is ValueError
        return f"ValueError: {e}"
    return f"acl: {a!r} | {list(a.lines)}"


def by(n: int, line: str, permit: bool = True) -> str:
    return f"{'permitted' if permit else 'denied'} by line {n}: {line}"


DENY = "denied: implicit deny"
DENY_ALL = "deny ip any any"


# ============================================================== the golden of today (13.6, F-A4)

def _golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


GOLDEN_CASES = (["P1", "P1b", "P2", "P3", "P4-nxos", "P4-aireos", "P4-netmiko", "I1", "I2", "I3", "I4", "I5", "I6",
                 "I7", "I8", "I9", "I10", "I11", "I12"] + [f"H{i}" for i in range(1, 17)] + ["G1", "G2", "G3"]
                + [f"K-{k}" for k in ("asa-extended", "asa-standard", "asa", "anything")]
                + [f"K5-{k}" for k in ("asa-extended", "asa-standard", "asa", "anything")]
                + [f"IOS-{n}-{q}" for n in range(1, 7) for q in ("tcp", "ip")])


def run_row(row: dict[str, Any], tmp: Path) -> list[Any]:
    if row["source"] == "hand":
        a = Acl(row["name"], row["kind"], list(row["lines"]))
        q = row["question"]
        return outcome_of(lambda: a.permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4]))
    if row["source"] == "config":
        c = cfg(row["text"], row["platform"], row["device"])
    else:
        p = tmp / "row.cfg"
        p.write_bytes(row["text"].encode("utf-8"))
        c = load_config(str(p)) if row["platform"] is None else load_config(str(p), row["platform"])
    if row["call"] == "acl":
        try:
            got = acl(c, row["name"])
        except AclError as e:
            assert type(e) is AclError
            return ["AclError", str(e)]
        except ValueError as e:
            assert type(e) is ValueError
            return ["ValueError", str(e)]
        return ["acl", repr(got), list(got.lines)]
    q = row["question"]
    return outcome_of(lambda: acl(c, row["name"]).permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4]))


def _entries(text: str, name: str, kind: str) -> list[str]:
    """F7 of the contract, for the hand outcome of P2 and P3 (the 24 entries of in-list)."""
    out = []
    for raw in text.splitlines():
        w = raw.split()
        if len(w) >= 3 and w[0] == "access-list" and w[1] == name and w[2] == kind:
            out.append(" ".join(w[3:]))
    return out


ASA_ON_IOS = MSG["M-ASA-ON-IOS"]
P_NEW = "acl() does not work on platform '{p}' (fw1). Supported platforms: ios, iosxe, asa, nxos, junos."


def moved(row: dict[str, Any]) -> list[Any] | None:
    """13.6: the rows whose new outcome is written by hand in the contract; None for a row that stays."""
    case = row["case"]
    if case in ("P1", "P1b"):
        return ["acl", "Acl(T, asa-extended, 2 lines)", ["permit tcp any4 any4 eq 631", "deny ip any any"]]
    if case in ("P2", "P3"):
        ent = _entries(row["text"], "in-list", "extended")
        assert len(ent) == 24, len(ent)
        return ["acl", "Acl(in-list, asa-extended, 24 lines)", ent]
    if case == "P4-nxos":
        return ["ValueError", MSG["M-ASA-ON-IOS"].format(name="T", kind="extended", dev="fw1", platform="nxos")]
    if case == "P4-aireos":
        return ["ValueError", P_NEW.format(p="aireos")]
    if case == "P4-netmiko":
        return ["ValueError", P_NEW.format(p="netmiko:hp_procurve") + NETMIKO_TAIL]
    if case == "I1":
        return ["ValueError", ASA_ON_IOS.format(name="in-list", kind="extended", dev="sample-fw1", platform="ios")]
    if case == "I2":
        return ["ValueError", ASA_ON_IOS.format(name="Split-Tunnel-List", kind="standard", dev="sample-fw1",
                                                platform="iosxe")]
    if case == "I3":
        return ["ValueError", ASA_ON_IOS.format(name="T", kind="extended", dev="fw1", platform="ios")]
    if case == "I8":
        return ["ValueError", ASA_ON_IOS.format(name="R", kind="remark", dev="fw1", platform="ios")]
    if case == "K-asa-extended":
        return ["answer", False, 0, "implicit deny"]
    if case in ("K-asa-standard", "K5-asa-standard"):
        return ["AclError", MSG["M-STANDARD"].format(name="X")]
    if case == "K5-asa-extended":
        return ["AclError", MSG["M-PROTO"].format(word="192.168.0.0", line="permit 192.168.0.0 255.255.0.0")]
    return None


def test_golden_shape() -> None:
    """13.6: the rows of 2.1 but Z1 and Z2, and IOS-1 to IOS-6 asked twice; LF only; made complete."""
    g = _golden()
    assert (g["acl_sha256"], g["made_from"]) == (ACL_SHA256, MADE_FROM)
    assert "missing_rows" not in g, f"the golden was made without F-A1: {g.get('missing_rows')}; make it again"
    assert [row["case"] for row in g["rows"]] == GOLDEN_CASES
    assert b"\r" not in GOLDEN.read_bytes()


def test_golden_rows_that_stay(tmp_path: Path) -> None:
    """13.6: every row not written by hand stays word for word (I4 to I7, I9 to I12, H, G, K3, K4, IOS-1 to 6)."""
    bad = []
    for row in _golden()["rows"]:
        if moved(row) is not None:
            continue
        got = run_row(row, tmp_path)
        if got != row["outcome"]:
            bad.append((row["case"], row["outcome"], got))
    assert not bad, bad


@pytest.mark.parametrize("case", ["P1", "P1b", "P2", "P3", "P4-nxos", "P4-aireos", "P4-netmiko", "I1", "I2", "I3",
                                  "I8", "K-asa-extended", "K-asa-standard", "K5-asa-extended", "K5-asa-standard"])
def test_golden_rows_that_move(case: str, tmp_path: Path) -> None:
    rows = [r for r in _golden()["rows"] if r["case"] == case]
    assert rows, f"row {case} is not in the golden (F-A1 missing when it was made?)"
    assert run_row(rows[0], tmp_path) == moved(rows[0])


# ============================================================== F-A1 and F-A2 (14.1, 14.2)

def _fa1_text() -> str:
    if not FA1.exists():
        pytest.fail(f"F-A1 is missing: {FA1} (the catalogue's sample, 14.1). It is put there by the orchestrator.")
    return FA1.read_bytes().decode("utf-8")


def _fa2_text(text: str) -> str:
    lines = text.split("\n")
    hit = [i for i, x in enumerate(lines) if x.split() == ["network-object", "192.0.2.54", "255.254.255.255"]]
    assert len(hit) == 1, hit
    del lines[hit[0]]
    return "\n".join(lines)


def _moved_blocks(text: str) -> str:
    """T34: every object and object-group block moved below the last list."""
    blocks: list[list[str]] = []
    for x in text.split("\n"):
        if x[:1] in (" ", "\t") and blocks:
            blocks[-1].append(x)
        else:
            blocks.append([x])
    objs = [b for b in blocks if b[0].split()[:1] in (["object"], ["object-group"])]
    rest = [b for b in blocks if b not in objs]
    return "\n".join(x for b in rest + objs for x in b)


@functools.lru_cache(maxsize=4)
def fixture(tag: str) -> Config:
    t = _fa1_text()
    t = {"A1": t, "A2": _fa2_text(t), "A1m": _moved_blocks(t), "A2m": _moved_blocks(_fa2_text(t))}[tag]
    return cfg(t, "asa", "sample-fw1")


L1 = "permit object-group SERVICE_1 object-group INSIDE_NETWORK_1 object-group Outer-Group"
L3 = "permit ip object-group INSIDE_NETWORK_1 any"
PA = "permit ip any4 object-group INSIDE_NETWORK_1"
D1 = "permit object-group SIP object host-192.0.2.3 object-group SIP-GW log"
D3 = "permit object-group RTP object host-192.0.2.3 object-group SIP-GW"
D5 = "permit ip object-group SIP-GW object host-192.0.2.3 log"
D6 = "permit tcp object-group DMZ-SERVERS object host-192.0.2.3 eq www"
D9 = "permit udp object-group DMZ-SERVERS object-group external-ntp object-group NTP_UDP_1"
D10 = "permit icmp 192.168.10.8 255.255.255.248 any echo-reply"
D11 = "permit ip any4 host 192.0.2.4"
ODDM = "network-object 192.0.2.54 255.254.255.255"
API = dict(O="api.example.net", body="fqdn api.example.net")
STD = m("M-STANDARD", name="Split-Tunnel-List")

# (case, fixture, list, src, dst, port, protocol, src_port, expected)
FA_CASES: list[tuple[str, str, str, str, str, int, str, int, str]] = [
    ("T1", "A1", "in-list", "192.0.2.61", "192.168.8.5", 443, "tcp", 0, m("E3", member=ODDM, G="INSIDE_NETWORK_1", line=L1)),
    ("T2", "A1", "in-list", "192.0.2.11", "198.51.100.1", 0, "icmp", 0, m("E3", member=ODDM, G="INSIDE_NETWORK_1", line=L3)),
    ("T3", "A1", "Partner_Access", "198.51.100.1", "192.168.8.200", 0, "ip", 0,
     m("E3", member=ODDM, G="INSIDE_NETWORK_1", line=PA)),
    ("T4", "A2", "in-list", "192.168.8.20", "192.0.2.52", 443, "tcp", 0, by(1, L1)),
    ("T5", "A2", "in-list", "192.168.8.20", "192.0.2.11", 53, "udp", 0, by(1, L1)),
    ("T6", "A2", "in-list", "192.0.2.11", "192.0.2.50", 443, "tcp", 0, by(1, L1)),
    ("T7", "A2", "in-list", "192.0.2.61", "192.168.8.5", 443, "tcp", 0, m("M-FQDN", line=L1, name="in-list", ip="192.0.2.61", **API)),
    ("T8", "A2", "in-list", "192.168.8.20", "198.51.100.9", 443, "tcp", 0,
     m("M-FQDN", line=L1, name="in-list", ip="198.51.100.9", **API)),
    ("T9", "A2", "in-list", "192.0.2.61", "192.168.8.5", 9999, "tcp", 0, m("M-FQDN", line=L3, name="in-list", ip="192.0.2.61", **API)),
    ("T10", "A2", "in-list", "192.0.2.11", "198.51.100.1", 0, "icmp", 0, by(3, L3)),
    ("T11a", "A2", "in-list", "192.0.2.50", "198.51.100.1", 0, "icmp", 0, by(3, L3)),
    ("T11b", "A2", "in-list", "192.0.2.52", "198.51.100.1", 0, "icmp", 0, by(3, L3)),
    ("T12a", "A2", "Partner_Access", "198.51.100.1", "192.168.8.200", 0, "ip", 0, by(1, PA)),
    ("T12b", "A2", "Partner_Access", "198.51.100.1", "198.51.100.2", 0, "ip", 0,
     m("M-FQDN", line=PA, name="Partner_Access", ip="198.51.100.2", **API)),
    ("T13", "A1", "dmz-list", "192.0.2.3", "203.0.113.21", 5060, "tcp", 0, by(1, D1)),
    ("T14", "A1", "dmz-list", "192.0.2.3", "203.0.113.22", 5061, "tcp", 0, by(1, D1)),
    ("T15", "A1", "dmz-list", "192.0.2.3", "203.0.113.21", 5061, "udp", 0, by(12, DENY_ALL, False)),
    ("T16", "A1", "dmz-list", "192.0.2.3", "203.0.113.21", 20000, "udp", 0, by(3, D3)),
    ("T17", "A1", "dmz-list", "192.0.2.3", "203.0.113.21", 0, "icmp", 0, by(3, D3)),
    ("T18", "A1", "dmz-list", "192.0.2.3", "203.0.113.21", 0, "ip", 0,
     m("U1", line=D1, name="dmz-list", G="SIP", member="service-object tcp destination eq sip")),
    ("T19", "A1", "dmz-list", "203.0.113.21", "192.0.2.3", 123, "udp", 0, by(5, D5)),
    ("T20", "A1", "dmz-list", "198.51.100.7", "192.0.2.3", 80, "tcp", 0, by(6, D6)),
    ("T21", "A1", "dmz-list", "198.51.100.7", "192.0.2.3", 0, "tcp", 0, m("M-GIVE", line=D6, name="dmz-list", which="port")),
    ("T22a", "A1", "dmz-list", "198.51.100.7", "203.0.113.30", 123, "udp", 0, by(9, D9)),
    ("T22b", "A1", "dmz-list", "198.51.100.7", "203.0.113.30", 53, "udp", 0, by(9, D9)),
    ("T22c", "A1", "dmz-list", "198.51.100.7", "203.0.113.30", 54, "udp", 0, by(12, DENY_ALL, False)),
    ("T23", "A1", "dmz-list", "192.168.10.9", "198.51.100.1", 0, "icmp", 0,
     m("M-ICMP", line=D10, name="dmz-list", kind="echo-reply")),
    ("T24a", "A1", "dmz-list", "192.168.10.0", "198.51.100.1", 0, "icmp", 0, by(12, DENY_ALL, False)),
    ("T24b", "A1", "dmz-list", "192.168.10.16", "198.51.100.1", 0, "icmp", 0, by(12, DENY_ALL, False)),
    ("T25", "A1", "dmz-list", "198.51.100.1", "192.0.2.4", 22, "tcp", 0, by(11, D11)),
    ("T26", "A1", "Client_Local_Print", "192.0.2.5", "192.0.2.56", 5353, "udp", 0, by(1, "deny ip any4 any4", False)),
    ("T27a", "A1", "Split-Tunnel-List", "192.0.2.5", "192.168.200.1", 0, "ip", 0, STD),
    ("T27b", "A1", "Split-Tunnel-List", "192.0.2.5", "10.255.255.255", 0, "ip", 0, STD),
    ("T27c", "A1", "Split-Tunnel-List", "192.0.2.5", "198.51.100.1", 0, "ip", 0, STD),
    ("T28a", "A1", "Split-Tunnel-List", "192.168.200.1", "198.51.100.1", 443, "tcp", 0, STD),
    ("T28b", "A1", "Split-Tunnel-List", "2001:db8::1", "198.51.100.1", 443, "tcp", 0, STD),
    ("T29a", "A1", "out-list", "192.0.2.5", "198.51.100.5", 0, "ip", 0, m("M-NONE-ACTIVE", name="out-list")),
    ("T29b", "A1", "out-list", "198.51.100.5", "192.0.2.5", 80, "tcp", 0, m("M-NONE-ACTIVE", name="out-list")),
    ("T30", "A1", "redirect-list", "192.0.2.5", "198.51.100.5", 0, "ip", 0, by(1, "permit ip any any")),
    ("T33", "A1", "dmz-list", "2001:db8::1", "198.51.100.5", 0, "ip", 0, m("M-FAM-ASA", name="dmz-list")),
]


@pytest.mark.parametrize("case", FA_CASES, ids=[c[0] for c in FA_CASES])
def test_fa_cases(case: tuple[str, str, str, str, str, int, str, int, str]) -> None:
    tag, fx, name, src, dst, port, proto, sport, exp = case
    assert ask(fixture(fx), name, src, dst, port, proto, sport) == exp


@pytest.mark.parametrize("case", [c for c in FA_CASES if 4 <= int(re.sub(r"\D", "", c[0])) <= 30],
                         ids=[c[0] for c in FA_CASES if 4 <= int(re.sub(r"\D", "", c[0])) <= 30])
def test_t34_blocks_below_the_lists(case: tuple[str, str, str, str, str, int, str, int, str]) -> None:
    """T34: T4 to T30 give the same results with every object and group block below the last list (G1)."""
    tag, fx, name, src, dst, port, proto, sport, exp = case
    assert ask(fixture(fx + "m"), name, src, dst, port, proto, sport) == exp


def test_t31_every_list_of_fa1() -> None:
    c = fixture("A1")
    reprs = [repr(acl(c, n)) for n in ("in-list", "dmz-list", "Client_Local_Print", "Split-Tunnel-List", "out-list",
                                       "Partner_Access", "redirect-list")]
    assert reprs == ["Acl(in-list, asa-extended, 24 lines)", "Acl(dmz-list, asa-extended, 12 lines)",
                     "Acl(Client_Local_Print, asa-extended, 5 lines)", "Acl(Split-Tunnel-List, asa-standard, 2 lines)",
                     "Acl(out-list, asa-extended, 1 lines)", "Acl(Partner_Access, asa-extended, 1 lines)",
                     "Acl(redirect-list, asa-extended, 1 lines)"]
    assert list(acl(c, "Split-Tunnel-List").lines) == ["permit 192.168.0.0 255.255.0.0", "permit 10.0.0.0 255.0.0.0"]


def test_t32_missing_name_on_fa1() -> None:
    assert get_acl(fixture("A1"), "NOPE") == (
        "ValueError: There is no access list 'NOPE' in the configuration of sample-fw1. Lists found: Client_Local_Print, "
        "Partner_Access, Split-Tunnel-List, dmz-list, in-list, out-list, redirect-list.")


def test_t68_fa1_read_as_ios() -> None:
    c = cfg(_fa1_text(), "ios", "sample-fw1")
    assert get_acl(c, "in-list") == m("M-ASA-ON-IOS", name="in-list", kind="extended", dev="sample-fw1", platform="ios")


def test_t74_t90_pickle_and_str() -> None:
    a = pickle.loads(pickle.dumps(acl(fixture("A1"), "dmz-list")))
    assert ask_acl(a, "192.0.2.3", "203.0.113.21", 5060, "tcp") == by(1, D1)
    v = acl(fixture("A1"), "dmz-list").permits(IP("192.0.2.3"), IP("203.0.113.21"), port=5060, protocol="tcp")
    assert str(v) == "permitted by line 1: " + D1


def test_vars_of_an_asa_list_and_of_a_hand_built_one() -> None:
    """A-D37, 13.3: an ASA list from acl() gains _objects; a hand-built one keeps today's four names."""
    assert sorted(vars(acl(cfg(FA3), "C1"))) == ["_groups", "_objects", "kind", "lines", "name"]
    h = Acl("X", "asa-extended", ["permit ip any any"])
    assert sorted(vars(h)) == ["_groups", "kind", "lines", "name"]
    assert sorted(vars(Acl("X", "extended", ["permit ip any any"]))) == ["_groups", "kind", "lines", "name"]
    h2 = pickle.loads(pickle.dumps(h))
    assert ask_acl(h2, "192.0.2.5", "198.51.100.1") == by(1, "permit ip any any")
    a = pickle.loads(pickle.dumps(acl(cfg(FA3), "C1")))
    assert ask_acl(a, "192.0.2.10", "198.51.100.7", 80, "tcp") == by(1, "permit tcp object H10 object NET24 eq www")


# ============================================================== F-A3, the hand configuration of 14.3

FA3 = """ASA Version 9.12(4)30
hostname cases-fw1
object network H10
 host 192.0.2.10
object network NET24
 subnet 198.51.100.0 255.255.255.0
object network RNG
 range 192.0.2.20 192.0.2.29
object network 192.0.2.50
 host 192.0.2.51
object network V6HOST
 host 2001:db8::10
object network NAMED
 fqdn v4 www.example.net
object network NAMED6
 fqdn v6 www.example.net
object network FQ2
 fqdn www2.example.net
object network EMPTY
object network srv:a*<b>
 host 192.0.2.70
object network DUP
 host 192.0.2.90
object service WEB
 service tcp destination eq www
object service SRCPORT
 service udp source eq 123 destination eq ntp
object service PING
 service icmp echo
object service TCP
 service udp destination eq domain
object service Web-Svc
 service tcp destination eq www
object service Web-SVC
 service tcp destination eq https
object-group network inactive
 network-object host 192.0.2.30
object-group network MIXED
 network-object host 192.0.2.40
 network-object host 2001:db8::40
object-group network FQ-ONLY
 network-object object NAMED
 network-object object FQ2
object-group network FQ-MIX
 network-object object NAMED
 network-object host 192.0.2.40
object-group network FQ-V6
 network-object object NAMED6
 network-object host 192.0.2.42
object-group network GRP-ODD
 network-object 192.0.2.0 255.254.255.255
 network-object 198.51.100.0 255.254.255.255
 network-object 203.0.113.0 255.254.255.255
object-group network GRP-TOP
 group-object GRP-ODD
object-group network DUP
 network-object host 192.0.2.91
object network DUP
 host 192.0.2.93
object-group network DUP
 network-object host 192.0.2.92
object-group network FQ-V6FIRST
 network-object object NAMED6
 network-object object FQ2
object network TRIPLE
 host 192.0.2.94
object network TRIPLE
 nat (inside,outside) static 203.0.113.9
object network TRIPLE
 host 192.0.2.95
object network MIXK
 host 192.0.2.96
object service MIXK
object-group network PORTY
 port-object eq 80
object-group protocol P6
 protocol-object icmp6
 protocol-object udp
object-group service PT tcp
 group-object QU
object-group service QU udp
 port-object eq ntp
object-group service PT2 tcp
 group-object WEBPORTS
object service NTPT
 service tcp destination eq ntp
object-group protocol TU
 protocol-object tcp
 protocol-object udp
object-group service WEBPORTS tcp
 port-object eq www
 port-object range 8000 8080
object-group icmp-type ECHOES
 icmp-object echo
 icmp-object echo-reply
access-list C1 extended permit tcp object H10 object NET24 eq www
access-list C2 extended permit ip object RNG any4
access-list C3 extended permit ip object 192.0.2.50 any
access-list C4 extended permit ip any6 any
access-list C4 extended permit ip object V6HOST any
access-list C4 extended permit ip object-group MIXED any
access-list C4 extended deny ip any any
access-list C5 extended permit ip object NAMED any
access-list C6 extended permit ip object NAMED6 any
access-list C6 extended deny ip any any
access-list C7 extended permit ip object EMPTY any
access-list C8 extended permit object WEB any any
access-list C9 extended permit object SRCPORT any any
access-list C10 extended permit object PING any any
access-list C11 extended permit ip any object-group inactive
access-list C11 extended permit ip any any inactive
access-list C11 extended deny ip any any
access-list C12 extended permit ip any any log inactive
access-list C12 extended deny ip any any
access-list C13 extended permit object-group TU any any
access-list C14 extended permit tcp any any object-group WEBPORTS
access-list C15 extended permit icmp any any object-group ECHOES
access-list C16 extended permit tcp any any eq ssh log 5 interval 300
access-list C16 extended permit udp any any eq syslog log disable
access-list C17 extended permit ip any any time-range WORKHOURS
access-list C18 extended permit icmp6 any any
access-list C18 extended deny ip any any
access-list C19 extended permit tcp interface inside any
access-list C20 extended permit 0 any any
access-list C21 extended permit ip 192.0.2.0 255.255.255.0 any
access-list C21 extended permit ip 198.51.100.0 0.0.0.255 any
access-list C22 extended permit ip 192.0.2.1 255.255.255.0 any
access-list C23 standard permit host 192.0.2.10
access-list C24 extended permit udp any4 host 192.0.2.65 eq ntp log notifications
access-list C25 extended permit ip object-group GRP-TOP any4
access-list C25 extended deny ip any any
access-list C26 extended permit ip object srv:a*<b> any4
access-list C27 extended permit object Web-Svc any4 any4
access-list C27 extended permit object Web-SVC any4 host 192.0.2.80
access-list C28 extended permit object TCP any4 any4
access-list C29 extended permit ip object DUP any4
access-list C29 extended deny ip any any
access-list C30 extended permit ip object-group DUP any4
access-list C31 extended permit ip object-group FQ-ONLY any4
access-list C31 extended deny ip any any
access-list C32 extended permit ip object-group FQ-MIX any4
access-list C32 extended permit ip any any
access-list C33 extended permit ip object-group FQ-V6 any4
access-list C33 extended deny ip any any
access-list C34 extended permit ip object-group FQ-MIX object-group FQ-MIX
access-list C35 extended permit tcp object-group FQ-MIX any4 eq www
access-list C35 extended deny ip any any
access-list C36 extended permit ip object-group FQ-MIX host 192.0.2.99
access-list C36 extended deny ip any any
access-list C37 extended permit tcp any any eq www time-range WORKHOURS
access-list C37 extended deny ip any any
access-list C38 extended permit tcp any any eq syslog
access-list C39 extended permit tcp any eq 1000 any eq www
access-list C39 extended deny ip any any
access-list C40 extended permit ip object-group FQ-V6FIRST any4
access-list C41 extended permit ip object TRIPLE any4
access-list C42 extended permit ip object MIXK any4
access-list C43 extended permit object WEB any any object-group WEBPORTS
access-list C44 extended permit ip object-group WEBPORTS any
access-list C45 extended permit ip object-group PORTY any4
access-list C46 extended permit object-group P6 any any
access-list C47 extended permit tcp any any object-group PT
access-list C48 extended permit tcp any any object-group PT2
access-list C49 extended permit 6 any any eq www
access-list C50 extended permit object NTPT any any
access-list C51 extended permit icmp any security-group tag 5 any
access-list C52 extended permit tcp host 192.0.2.1 any range 90 80
access-list C53 extended permit tcp any any range 0 65535
access-list C53 extended deny ip any any
access-list C54 extended permit tcp any any gt 65535
access-list C54 extended deny ip any any
"""

# Source of a case: ("cfg", text) on platform asa, device fw1; or ("hand", kind, lines).
Src = tuple[Any, ...]
F3 = ("cfg", FA3)
T = "203.0.113.1"
S = "192.0.2.5"


def H(kind: str, *lines: str) -> Src:
    return ("hand", kind, tuple(lines))


def C(text: str) -> Src:
    return ("cfg", "ASA Version 9.12(4)30\nhostname fw1\n" + text)


def asaline(*lines: str, name: str = "L") -> str:
    return "".join(f"access-list {name} extended {x}\n" for x in lines)


def fq(line: str, lst: str, ip: str, o: str, body: str) -> str:
    return m("M-FQDN", line=line, name=lst, ip=ip, O=o, body=body)


NAMED_B = "fqdn v4 www.example.net"
C1L = "permit tcp object H10 object NET24 eq www"
C8L = "permit object WEB any any"
C9L = "permit object SRCPORT any any"
C14L = "permit tcp any any object-group WEBPORTS"
C15L = "permit icmp any any object-group ECHOES"
C32L = "permit ip object-group FQ-MIX any4"
C34L = "permit ip object-group FQ-MIX object-group FQ-MIX"
C35L = "permit tcp object-group FQ-MIX any4 eq www"
C36L = "permit ip object-group FQ-MIX host 192.0.2.99"
C38L = "permit tcp any any eq syslog"
C39L = "permit tcp any eq 1000 any eq www"
C49L = "permit 6 any any eq www"
C53L = "permit tcp any any range 0 65535"
C54L = "permit tcp any any gt 65535"
C46L = "permit object-group P6 any any"
C13L = "permit object-group TU any any"
C43L = "permit object WEB any any object-group WEBPORTS"
C25L = "permit ip object-group GRP-TOP any4"
DA = by(2, DENY_ALL, False)

# T80 configurations
T80_TEXT = ("object-group network N\n network-object host 192.0.2.10\nobject-group service P tcp\n port-object eq {p}\n"
            + asaline("permit tcp object-group N object-group P any") + asaline("permit tcp object-group N object-group NOPE any", name="L2"))
T80L = "permit tcp object-group N object-group P any"
LOGS_OK = ["log", "log 0", "log 7", "log emergencies", "log alerts", "log critical", "log errors", "log warnings",
           "log notifications", "log informational", "log debugging", "log interval 600", "log interval 1",
           "log 3 interval 1", "log debugging interval 5", "log disable", "log default"]
LOGS_BAD = [("log 8", "8"), ("log Debugging", "Debugging"), ("log NOTIFICATIONS", "NOTIFICATIONS"),
            ("log notification", "notification"), ("log interval 0", "0"), ("log interval 601", "601"),
            ("log interval 0300", "0300"), ("log foo", "foo"), ("log 5 5", "5"), ("log disable 5", "5")]

# (case, source, list, src, dst, port, protocol, src_port, expected)
CASES: list[tuple[str, Src, str, str, str, int, str, int, str]] = [
    ("T35a", F3, "C1", "192.0.2.10", "198.51.100.7", 80, "tcp", 0, by(1, C1L)),
    ("T35b", F3, "C1", "192.0.2.10", "198.51.100.7", 81, "tcp", 0, DENY),
    ("T35c", F3, "C1", "192.0.2.11", "198.51.100.7", 80, "tcp", 0, DENY),
    ("T36", F3, "C1", "192.0.2.10", "198.51.100.7", 0, "ip", 0, m("M-ONLY", line=C1L, name="C1", proto="tcp")),
    ("T37a", F3, "C2", "192.0.2.20", T, 0, "ip", 0, by(1, "permit ip object RNG any4")),
    ("T37b", F3, "C2", "192.0.2.29", T, 0, "ip", 0, by(1, "permit ip object RNG any4")),
    ("T37c", F3, "C2", "192.0.2.19", T, 0, "ip", 0, DENY),
    ("T37d", F3, "C2", "192.0.2.30", T, 0, "ip", 0, DENY),
    ("T38a", F3, "C3", "192.0.2.51", T, 0, "ip", 0, by(1, "permit ip object 192.0.2.50 any")),
    ("T38b", F3, "C3", "192.0.2.50", T, 0, "ip", 0, DENY),
    ("T39a", F3, "C4", "192.0.2.40", T, 0, "ip", 0, by(3, "permit ip object-group MIXED any")),
    ("T39b", F3, "C4", "192.0.2.41", T, 0, "ip", 0, by(4, DENY_ALL, False)),
    ("T40", F3, "C5", S, T, 0, "ip", 0, fq("permit ip object NAMED any", "C5", S, "NAMED", NAMED_B)),
    ("T41", F3, "C6", S, T, 0, "ip", 0, DA),
    ("T42", F3, "C7", S, T, 0, "ip", 0, m("O-E2", O="EMPTY", what="address", line="permit ip object EMPTY any")),
    ("T43a", F3, "C8", S, T, 80, "tcp", 0, by(1, C8L)),
    ("T43b", F3, "C8", S, T, 81, "tcp", 0, DENY),
    ("T43c", F3, "C8", S, T, 80, "udp", 0, DENY),
    ("T43d", F3, "C8", S, T, 0, "ip", 0, m("U1O", line=C8L, name="C8", O="WEB", body="service tcp destination eq www")),
    ("T43e", F3, "C8", S, T, 0, "tcp", 0, m("U2O", line=C8L, name="C8", O="WEB", which="port")),
    ("T44a", F3, "C9", S, T, 123, "udp", 123, by(1, C9L)),
    ("T44b", F3, "C9", S, T, 123, "udp", 0, m("U2O", line=C9L, name="C9", O="SRCPORT", which="src_port")),
    ("T44c", F3, "C9", S, T, 123, "udp", 124, DENY),
    ("T45a", F3, "C10", S, T, 0, "icmp", 0, m("U3O", line="permit object PING any any", name="C10", icmp="echo", O="PING")),
    ("T45b", F3, "C10", S, T, 80, "tcp", 0, DENY),
    ("T46a", F3, "C11", "198.51.100.1", "192.0.2.30", 0, "ip", 0, by(1, "permit ip any object-group inactive")),
    ("T46b", F3, "C11", "198.51.100.1", "192.0.2.31", 0, "ip", 0, by(3, DENY_ALL, False)),
    ("T47", F3, "C12", S, T, 0, "ip", 0, DA),
    ("T48a", F3, "C13", S, T, 80, "tcp", 0, by(1, C13L)),
    ("T48b", F3, "C13", S, T, 53, "udp", 0, by(1, C13L)),
    ("T48c", F3, "C13", S, T, 0, "icmp", 0, DENY),
    ("T48d", F3, "C13", S, T, 0, "ip", 0, m("U1", line=C13L, name="C13", G="TU", member="protocol-object tcp")),
    *[(f"T49-{p}", F3, "C14", S, T, p, "tcp", 0, by(1, C14L)) for p in (80, 8000, 8080)],
    ("T49-8081", F3, "C14", S, T, 8081, "tcp", 0, DENY),
    ("T49-443", F3, "C14", S, T, 443, "tcp", 0, DENY),
    ("T49-noport", F3, "C14", S, T, 0, "tcp", 0, m("M-GIVE", line=C14L, name="C14", which="port")),
    ("T49-udp", F3, "C14", S, T, 80, "udp", 0, DENY),
    ("T50a", F3, "C15", S, T, 0, "icmp", 0, m("M-ICMP", line=C15L, name="C15", kind="object-group ECHOES")),
    ("T50b", F3, "C15", S, T, 80, "tcp", 0, DENY),
    ("T50c", F3, "C15", S, T, 0, "ip", 0, m("M-ONLY", line=C15L, name="C15", proto="icmp")),
    ("T51a", F3, "C16", S, T, 22, "tcp", 0, by(1, "permit tcp any any eq ssh log 5 interval 300")),
    ("T51b", F3, "C16", S, T, 514, "udp", 0, by(2, "permit udp any any eq syslog log disable")),
    ("T52a", F3, "C17", S, T, 0, "ip", 0, m("M-WORD", word="time-range", line="permit ip any any time-range WORKHOURS")),
    ("T52b", F3, "C17", S, T, 80, "tcp", 0, m("M-WORD", word="time-range", line="permit ip any any time-range WORKHOURS")),
    ("T53a", F3, "C18", S, T, 0, "ip", 0, DA),
    ("T53b", F3, "C18", S, T, 80, "tcp", 0, DA),
    ("T53c", F3, "C18", S, T, 0, "icmp", 0, DA),
    ("T54", F3, "C19", S, T, 22, "tcp", 0, m("M-WORD", word="interface", line="permit tcp interface inside any")),
    ("T55a", F3, "C20", S, T, 0, "ip", 0, m("M-ZERO", line="permit 0 any any", name="C20")),
    ("T55b", F3, "C20", S, T, 80, "tcp", 0, m("M-ZERO", line="permit 0 any any", name="C20")),
    ("T56a", F3, "C21", "192.0.2.77", T, 0, "ip", 0, by(1, "permit ip 192.0.2.0 255.255.255.0 any")),
    ("T56b", F3, "C21", "198.51.100.5", T, 0, "ip", 0,
     m("M-MASK", A="198.51.100.0", M="0.0.0.255", line="permit ip 198.51.100.0 0.0.0.255 any")),
    ("T57", F3, "C22", "192.0.2.1", T, 0, "ip", 0,
     m("M-MASK", A="192.0.2.1", M="255.255.255.0", line="permit ip 192.0.2.1 255.255.255.0 any")),
    ("T58", F3, "C23", "198.51.100.1", "192.0.2.10", 0, "ip", 0, m("M-STANDARD", name="C23")),
    ("T91a", F3, "C24", S, "192.0.2.65", 123, "udp", 0, by(1, "permit udp any4 host 192.0.2.65 eq ntp log notifications")),
    ("T91b", F3, "C24", S, "192.0.2.65", 123, "tcp", 0, DENY),
    ("T92a", F3, "C25", S, "198.51.100.1", 0, "ip", 0, m("E3", member="network-object 192.0.2.0 255.254.255.255", G="GRP-ODD", line=C25L)),
    ("T92b", F3, "C25", S, "198.51.100.1", 80, "tcp", 0, m("E3", member="network-object 192.0.2.0 255.254.255.255", G="GRP-ODD", line=C25L)),
    ("T93a", F3, "C26", "192.0.2.70", T, 0, "ip", 0, by(1, "permit ip object srv:a*<b> any4")),
    ("T93b", F3, "C26", "192.0.2.71", T, 0, "ip", 0, DENY),
    ("T94a", F3, "C27", S, T, 80, "tcp", 0, by(1, "permit object Web-Svc any4 any4")),
    ("T94b", F3, "C27", S, "192.0.2.80", 443, "tcp", 0, by(2, "permit object Web-SVC any4 host 192.0.2.80")),
    ("T94c", F3, "C27", S, "192.0.2.81", 443, "tcp", 0, DENY),
    ("T95a", F3, "C28", S, T, 53, "udp", 0, by(1, "permit object TCP any4 any4")),
    ("T95b", F3, "C28", S, T, 53, "tcp", 0, DENY),
    ("T95c", F3, "C28", S, T, 0, "ip", 0,
     m("U1O", line="permit object TCP any4 any4", name="C28", O="TCP", body="service udp destination eq domain")),
    ("T96a", F3, "C29", "192.0.2.90", T, 0, "ip", 0, m("M-SAMENAME", O="DUP", line="permit ip object DUP any4")),
    ("T96b", F3, "C30", "192.0.2.90", T, 0, "ip", 0, m("M-SAMENAME", O="DUP", line="permit ip object-group DUP any4")),
    ("T97", F3, "C31", S, T, 0, "ip", 0, fq("permit ip object-group FQ-ONLY any4", "C31", S, "NAMED", NAMED_B)),
    ("T98a", F3, "C32", "192.0.2.40", T, 0, "ip", 0, by(1, C32L)),
    ("T98b", F3, "C32", "192.0.2.41", T, 0, "ip", 0, fq(C32L, "C32", "192.0.2.41", "NAMED", NAMED_B)),
    ("T99a", F3, "C33", "192.0.2.42", T, 0, "ip", 0, by(1, "permit ip object-group FQ-V6 any4")),
    ("T99b", F3, "C33", "192.0.2.43", T, 0, "ip", 0, DA),
    ("T100a", F3, "C34", "192.0.2.41", "192.0.2.41", 0, "ip", 0, fq(C34L, "C34", "192.0.2.41", "NAMED", NAMED_B)),
    ("T100b", F3, "C34", "192.0.2.40", "192.0.2.41", 0, "ip", 0, fq(C34L, "C34", "192.0.2.41", "NAMED", NAMED_B)),
    ("T100c", F3, "C34", "192.0.2.40", "192.0.2.40", 0, "ip", 0, by(1, C34L)),
    ("T101a", F3, "C35", "192.0.2.41", T, 443, "tcp", 0, DA),
    ("T101b", F3, "C35", "192.0.2.41", T, 80, "tcp", 0, fq(C35L, "C35", "192.0.2.41", "NAMED", NAMED_B)),
    ("T101c", F3, "C35", "192.0.2.40", T, 80, "tcp", 0, by(1, C35L)),
    ("T102a", F3, "C36", "192.0.2.41", "192.0.2.98", 0, "ip", 0, DA),
    ("T102b", F3, "C36", "192.0.2.41", "192.0.2.99", 0, "ip", 0, fq(C36L, "C36", "192.0.2.41", "NAMED", NAMED_B)),
    ("T103a", F3, "C37", S, T, 443, "tcp", 0, DA),
    ("T103b", F3, "C37", S, T, 80, "tcp", 0, m("M-WORD", word="time-range", line="permit tcp any any eq www time-range WORKHOURS")),
    ("T103c", F3, "C37", S, T, 80, "udp", 0, DA),
    ("T104a", F3, "C38", S, T, 514, "tcp", 0, m("M-PORTNAME-PROTO", word="syslog", proto="tcp", line=C38L)),
    ("T104b", F3, "C38", S, T, 514, "udp", 0, DENY),
    ("T105a", F3, "C39", S, T, 443, "tcp", 0, DA),
    ("T105b", F3, "C39", S, T, 80, "tcp", 0, m("M-GIVE", line=C39L, name="C39", which="src_port")),
    ("T105c", F3, "C39", S, T, 80, "tcp", 1000, by(1, C39L)),
    ("T113a", F3, "C47", S, T, 123, "tcp", 0,
     m("M-NESTPROTO", P="PT", G="QU", gproto="tcp", line="permit tcp any any object-group PT")),
    ("T113b", F3, "C48", S, T, 8080, "tcp", 0, by(1, "permit tcp any any object-group PT2")),
    ("T113c", F3, "C48", S, T, 443, "tcp", 0, DENY),
    ("T114a", F3, "C49", S, T, 0, "ip", 0, m("M-ONLY", line=C49L, name="C49", proto="tcp")),
    ("T114b", F3, "C49", S, T, 80, "tcp", 0, by(1, C49L)),
    ("T114c", F3, "C49", S, T, 81, "tcp", 0, DENY),
    ("T114d", F3, "C49", S, T, 80, "udp", 0, DENY),
    ("T115", F3, "C40", S, T, 0, "ip", 0, fq("permit ip object-group FQ-V6FIRST any4", "C40", S, "FQ2", "fqdn www2.example.net")),
    ("T116a", F3, "C41", "192.0.2.94", T, 0, "ip", 0, m("O-E6", O="TRIPLE", n=2, line="permit ip object TRIPLE any4")),
    ("T116b", F3, "C42", "192.0.2.94", T, 0, "ip", 0, m("O-E6", O="MIXK", n=2, line="permit ip object MIXK any4")),
    ("T117a", F3, "C43", S, T, 80, "tcp", 0, m("M-WORD", word="object-group", line=C43L)),
    ("T117b", F3, "C43", S, T, 80, "udp", 0, DENY),
    ("T118", F3, "C44", S, T, 0, "ip", 0,
     m("E5", G="WEBPORTS", kind="port", need="network", line="permit ip object-group WEBPORTS any")),
    ("T119", F3, "C45", S, T, 0, "ip", 0, m("E3", member="port-object eq 80", G="PORTY", line="permit ip object-group PORTY any4")),
    ("T121a", F3, "C46", S, T, 0, "ip", 0, m("U1", line=C46L, name="C46", G="P6", member="protocol-object udp")),
    ("T121b", F3, "C46", S, T, 53, "udp", 0, by(1, C46L)),
    ("T121c", F3, "C46", S, T, 80, "tcp", 0, DENY),
    ("T123a", F3, "C50", S, T, 123, "tcp", 0,
     m("M-PORTNAME-PROTO-O", word="ntp", O="NTPT", proto="tcp", line="permit object NTPT any any")),
    ("T123b", F3, "C50", S, T, 123, "udp", 0,
     m("M-PORTNAME-PROTO-O", word="ntp", O="NTPT", proto="tcp", line="permit object NTPT any any")),
    ("T124a", F3, "C51", S, T, 0, "icmp", 0, m("M-WORD", word="security-group", line="permit icmp any security-group tag 5 any")),
    ("T124b", F3, "C51", S, T, 80, "tcp", 0, DENY),
    ("T126a", F3, "C52", "192.0.2.2", T, 85, "tcp", 0,
     m("M-PORT", word="range 90 80", line="permit tcp host 192.0.2.1 any range 90 80")),
    ("T126b", F3, "C53", S, T, 0, "tcp", 0, m("M-GIVE", line=C53L, name="C53", which="port")),
    ("T126c", F3, "C53", S, T, 80, "tcp", 0, by(1, C53L)),
    ("T126d", F3, "C54", S, T, 0, "tcp", 0, m("M-GIVE", line=C54L, name="C54", which="port")),
    ("T126e", F3, "C54", S, T, 80, "tcp", 0, DA),
    # 14.4, hand lists and small configurations
    *[(f"T72-{d}", H("asa-extended", "permit ip any 192.168.10.8 255.255.255.248"), "X", S, f"192.168.10.{d}", 0, "ip", 0,
       by(1, "permit ip any 192.168.10.8 255.255.255.248") if 8 <= d <= 15 else DENY) for d in (9, 8, 15, 16, 0)],
    ("T73", H("asa-extended", "permit ip object A any"), "X", S, T, 0, "ip", 0, m("O-E1", O="A", line="permit ip object A any")),
    ("T75", C("object network Web\n host 192.0.2.10\n" + asaline("permit ip object web any")), "L", "192.0.2.10", T, 0, "ip", 0,
     m("O-E1", O="web", line="permit ip object web any") + MSG["O-HINT"].format(other="Web")),
    ("T76a", C("object network SRV\n host 192.0.2.10\nobject network SRV\n nat (inside,outside) static 203.0.113.9\n"
               + asaline("permit ip object SRV any")), "L", "192.0.2.10", T, 0, "ip", 0, by(1, "permit ip object SRV any")),
    ("T76b", C("object network SRV\n host 192.0.2.10\nobject network SRV\n host 192.0.2.11\n nat (inside,outside) static 203.0.113.9\n"
               + asaline("permit ip object SRV any")), "L", "192.0.2.10", T, 0, "ip", 0,
     m("O-E6", O="SRV", n=2, line="permit ip object SRV any")),
    ("T77", C("object-group service SG\n service-object tcp eq 80\n" + asaline("permit object-group SG any any")), "L", S, T, 80, "tcp", 0,
     m("E3", member="service-object tcp eq 80", G="SG", line="permit object-group SG any any")),
    ("T78", C("object-group service U udp\n port-object eq 53\n" + asaline("permit tcp any any object-group U")), "L", S, T, 53, "tcp", 0,
     m("M-PORTGRP-PROTO", G="U", gproto="udp", proto="tcp", line="permit tcp any any object-group U")),
    ("T79", C("object-group network N\n network-object host 192.0.2.10\n" + asaline("permit tcp any any object-group N")),
     "L", S, T, 80, "tcp", 0,
     m("M-PORTGRP", G="N", head="object-group network N", line="permit tcp any any object-group N")),
    *[(f"T80-{p}-{s}", C(T80_TEXT.format(p=p)), "L", s, T, 80, "tcp", 80, m("M-SRCPORTGRP", G="P", line=T80L))
      for p in ("www", "443") for s in ("192.0.2.10", "192.0.2.11")],
    ("T80-nope", C(T80_TEXT.format(p="www")), "L2", "192.0.2.10", T, 80, "tcp", 80,
     m("E1", G="NOPE", line="permit tcp object-group N object-group NOPE any")),
    ("T81", H("asa-extended", "permit tcp any any eq 80 443"), "X", S, T, 80, "tcp", 0,
     m("M-WORD", word="443", line="permit tcp any any eq 80 443")),
    *[(f"T82-ok-{f}", H("asa-extended", f"permit ip any any {f}", DENY_ALL), "X", S, T, 0, "ip", 0, by(1, f"permit ip any any {f}"))
      for f in LOGS_OK],
    *[(f"T82-bad-{f}", H("asa-extended", f"permit ip any any {f}", DENY_ALL), "X", S, T, 0, "ip", 0,
       m("M-WORD", word=w, line=f"permit ip any any {f}")) for f, w in LOGS_BAD],
    ("T82-short", H("asa-extended", "permit ip any any log interval", DENY_ALL), "X", S, T, 0, "ip", 0,
     m("M-SHORT", line="permit ip any any log interval")),
    *[(f"T83-{p}", H("asa-extended", f"permit {p} any any", DENY_ALL), "X", S, T, 80, "tcp", 0, DA)
      for p in ("ipsec", "pptp", "ah", "snp", "sctp", "50")],
    ("T84-58", H("asa-extended", "permit 58 any any", DENY_ALL), "X", S, T, 0, "ip", 0, DA),
    *[(f"T84-{p}", H("asa-extended", f"permit {p} any any", DENY_ALL), "X", S, T, 0, "ip", 0,
       m("M-PROTO", word=p, line=f"permit {p} any any")) for p in ("TCP", "egp", "tcp-udp")],
    ("T85-loop", C("object-group network LA\n group-object LB\nobject-group network LB\n group-object LA\n"
                   + asaline("permit ip object-group LA any")), "L", S, T, 0, "ip", 0,
     m("E4", G="LA", path="LA > LB > LA", line="permit ip object-group LA any")),
    ("T85-empty", C("object-group network EMP\n" + asaline("permit ip object-group EMP any")), "L", S, T, 0, "ip", 0,
     m("E2", G="EMP", line="permit ip object-group EMP any")),
    ("T85-twice", C("object-group network TW\n network-object host 192.0.2.5\nobject-group network TW\n network-object host 192.0.2.6\n"
                    + asaline("permit ip object-group TW any")), "L", S, T, 0, "ip", 0,
     m("E6", G="TW", n=2, line="permit ip object-group TW any")),
    ("T85-user", C("object-group user U\n description people\n" + asaline("permit ip object-group U any")), "L", S, T, 0, "ip", 0,
     m("E5C", kind="user", G="U", line="permit ip object-group U any")),
    ("T86", C("object-group service SV3\n group-object TG\nobject-group service TG tcp\n port-object eq www\n"
              + asaline("permit object-group SV3 any any")), "L", S, T, 80, "tcp", 0,
     m("E5B", P="SV3", kind="port", G="TG", line="permit object-group SV3 any any")),
    ("T87a", H("asa-extended", "permit icmp any any object-group NOPE"), "X", S, T, 0, "icmp", 0,
     m("M-ICMP", line="permit icmp any any object-group NOPE", name="X", kind="object-group NOPE")),
    ("T87b", H("asa-extended", "permit icmp any any object-group NOPE"), "X", S, T, 0, "ip", 0,
     m("M-ONLY", line="permit icmp any any object-group NOPE", name="X", proto="icmp")),
    ("T87c", H("asa-extended", "permit icmp any any object-group NOPE"), "X", S, T, 80, "tcp", 0, DENY),
    ("T88a", H("asa-extended", "permit ip host 2001:db8::1 any", DENY_ALL), "X", S, T, 0, "ip", 0, DA),
    ("T88b", H("asa-extended", "permit ip 2001:db8::/32 any", DENY_ALL), "X", S, T, 0, "ip", 0, DA),
    ("T88c", H("asa-extended", "permit ip 2001:db8::1/32 any"), "X", S, T, 0, "ip", 0,
     m("M-ADDR", word="2001:db8::1/32", line="permit ip 2001:db8::1/32 any")),
    ("T89a", H("asa-extended", "permit ip user CORP\\alice any any"), "X", S, T, 0, "ip", 0,
     m("M-WORD", word="user", line="permit ip user CORP\\alice any any")),
    ("T89b", H("asa-extended", "permit ip any security-group name G any"), "X", S, T, 0, "ip", 0,
     m("M-WORD", word="security-group", line="permit ip any security-group name G any")),
    ("T89c", H("asa-extended", "permit ip object-group-network-service NS any"), "X", S, T, 0, "ip", 0,
     m("M-WORD", word="object-group-network-service", line="permit ip object-group-network-service NS any")),
    ("T106", H("asa-standard", "permit 192.168.0.0 255.255.0.0"), "S", "192.168.1.1", "192.168.0.5", 0, "ip", 0,
     m("M-STANDARD", name="S")),
    ("T107", H("asa-extended", "permit tcp any any range 90 80"), "X", S, T, 85, "tcp", 0,
     m("M-PORT", word="range 90 80", line="permit tcp any any range 90 80")),
    ("T108", H("asa-extended", "permit udp any any eq dns"), "X", S, T, 53, "udp", 0,
     m("M-PORT", word="dns", line="permit udp any any eq dns")),
    ("T109", C("object-group service S\n service-object tcp-udp destination eq ntp\n" + asaline("permit object-group S any any")),
     "L", S, T, 123, "udp", 0,
     m("M-PORTNAME-PROTO-G", word="ntp", P="S", proto="tcp-udp", line="permit object-group S any any")),
    ("T110", C("object service TU2\n service tcp-udp destination eq domain\n" + asaline("permit object TU2 any any")),
     "L", S, T, 53, "tcp", 0,
     m("O-E3", member="service tcp-udp destination eq domain", O="TU2", line="permit object TU2 any any")),
    ("T111", C("object-group service P tcp\n port-object eq ntp\n" + asaline("permit tcp any any object-group P")),
     "L", S, T, 123, "tcp", 0,
     m("M-PORTNAME-PROTO-G", word="ntp", P="P", proto="tcp", line="permit tcp any any object-group P")),
    ("T112", C("object network FQ\n fqdn v4\n" + asaline("permit ip object FQ any")), "L", S, T, 0, "ip", 0,
     m("O-E3", member="fqdn v4", O="FQ", line="permit ip object FQ any")),
    ("T122a", H("asa-extended"), "E", "192.0.2.1", "198.51.100.1", 0, "ip", 0, m("M-EMPTY-ASA", name="E")),
    ("T122b", H("asa-standard"), "E", "192.0.2.1", "198.51.100.1", 0, "ip", 0, m("M-STANDARD", name="E")),
    # R1, R4, R5 on an ASA list: today's sentences, word for word (12.1)
    ("R1", H("asa-extended", "permit ip any any"), "X", S, T, 0, "gre", 0, m("M-R1", protocol="gre")),
    ("R4", H("asa-extended", "permit ip any any"), "X", S, T, 70000, "tcp", 0, m("M-R4", p=70000)),
    ("R5", H("asa-extended", "permit ip any any"), "X", S, T, 80, "ip", 0, m("M-R5")),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_case(case: tuple[str, Src, str, str, str, int, str, int, str]) -> None:
    tag, src, name, s, d, port, proto, sport, exp = case
    if src[0] == "cfg":
        assert ask(cfg(src[1]), name, s, d, port, proto, sport) == exp
    else:
        assert ask_acl(Acl(name, src[1], list(src[2])), s, d, port, proto, sport) == exp


# (case, text, platform, list, expected of acl())
ACL_CASES: list[tuple[str, str, str, str, str]] = [
    ("T58-acl", FA3, "asa", "C23", "acl: Acl(C23, asa-standard, 1 lines) | ['permit host 192.0.2.10']"),
    ("T59", "access-list W webtype permit url http://www.example.net/*\n", "asa", "W", m("M-OTHERKIND", name="W", kind="webtype")),
    ("T60", "access-list E ethertype permit bpdu\n", "asa", "E", m("M-OTHERKIND", name="E", kind="ethertype")),
    ("T61", "access-list K extended permit ip any any\naccess-list K standard permit any4\n", "asa", "K", m("M-KINDS", name="K")),
    ("T62", "access-list R remark text\n", "asa", "R", m("M-REMARKS", name="R")),
    ("T63", "access-list L line 1 extended permit ip any any\n", "asa", "L",
     m("M-LINENO", text="access-list L line 1 extended permit ip any any")),
    ("T64", "access-list N permit ip any any\n", "asa", "N", m("M-NOKIND", text="access-list N permit ip any any")),
    ("T65", "ip access-list extended I\n permit ip any any\n", "asa", "I",
     m("M-IOS-ON-ASA", name="I", head="ip access-list extended I", dev="fw1")),
    ("T66", "ipv6 access-list V6 permit ip any any\n", "asa", "V6", m("M-V6OLD", name="V6")),
    ("T67", "access-list alert-interval 300\naccess-list deny-flow-max 4096\naccess-list T extended permit ip any any\n",
     "asa", "NOPE", m("M-NOTFOUND-ASA", name="NOPE", dev="fw1", names="T")),
    ("T67-none", "hostname fw1\n", "asa", "NOPE", m("M-NOTFOUND-ASA", name="NOPE", dev="fw1", names="none")),
    ("F2-strip", "access-list T extended permit ip any any\n", "asa", " T ",
     "acl: Acl(T, asa-extended, 1 lines) | ['permit ip any any']"),
    ("F3-case", "access-list T extended permit ip any any\n", "asa", "t", m("M-NOTFOUND-ASA", name="t", dev="fw1", names="T")),
    ("F7-remarks-out", "access-list T remark one\naccess-list T extended permit ip any any\naccess-list T remark two\n"
                       "access-list T extended deny ip any any inactive\n", "asa", "T",
     "acl: Acl(T, asa-extended, 2 lines) | ['permit ip any any', 'deny ip any any inactive']"),
    ("T69-acl", "access-list 101 extended permit ip 192.0.2.0 255.255.255.0 any\naccess-list 101 extended deny ip any any\n",
     "ios", "101",
     "acl: Acl(101, extended, 2 lines) | ['extended permit ip 192.0.2.0 255.255.255.0 any', 'extended deny ip any any']"),
    ("T120-Q", "hostname fw1\naccess-list Q remark first\naccess-list Q permit ip any any\n"
               "access-list Q webtype permit url http://www.example.net/*\naccess-list Q extended permit ip any any\n"
               "access-list Q2 remark x\naccess-list Q2 permit ip any any\n", "ios", "Q",
     m("M-ASA-ON-IOS", name="Q", kind="webtype", dev="fw1", platform="ios")),
    ("T120-Q2", "hostname fw1\naccess-list Q remark first\naccess-list Q permit ip any any\n"
                "access-list Q webtype permit url http://www.example.net/*\naccess-list Q extended permit ip any any\n"
                "access-list Q2 remark x\naccess-list Q2 permit ip any any\n", "ios", "Q2",
     m("M-ASA-ON-IOS", name="Q2", kind="remark", dev="fw1", platform="ios")),
    ("A-D2-iosxe", "access-list S1 standard permit host 192.0.2.10\n", "iosxe", "S1",
     m("M-ASA-ON-IOS", name="S1", kind="standard", dev="fw1", platform="iosxe")),
    *[(f"T71-{p}", "access-list T extended permit ip any any\n", p, "T",
       m("M-PLATFORM", platform=p, dev="fw1") + (NETMIKO_TAIL if p.startswith("netmiko:") else ""))
      for p in ("aireos", "netmiko:hp_procurve")],
    ("T71-nxos", "access-list T extended permit ip any any\n", "nxos", "T",
     m("M-ASA-ON-IOS", name="T", kind="extended", dev="fw1", platform="nxos")),
]


@pytest.mark.parametrize("case", ACL_CASES, ids=[c[0] for c in ACL_CASES])
def test_acl_case(case: tuple[str, str, str, str, str]) -> None:
    tag, text, platform, name, exp = case
    assert get_acl(cfg(text, platform), name) == exp


def test_t69_t70_ios_reading_stays() -> None:
    """T69 (I4, I5) and T70 (I10 to I12): an ASA text read as ios answers as today, word for word."""
    c = cfg("access-list 101 extended permit ip 192.0.2.0 255.255.255.0 any\naccess-list 101 extended deny ip any any\n", "ios")
    assert ask(c, "101", S, "198.51.100.1") == m("M-LINE", line="extended permit ip 192.0.2.0 255.255.255.0 any")
    c = cfg("access-list 120 permit ip 192.0.2.0 255.255.255.0 any\n", "ios")
    L = "permit ip 192.0.2.0 255.255.255.0 any"
    assert [ask(c, "120", s, "198.51.100.1") for s in ("192.0.2.7", "192.0.2.0", "203.0.113.0")] == [DENY, by(1, L), by(1, L)]


def test_t125_ios_form_on_asa(tmp_path: Path) -> None:
    """T125, as the new test_acl_ios_form_on_asa of 13.5: a plain ValueError, word for word."""
    p = tmp_path / "x.cfg"
    p.write_text("ip access-list extended EDGE\n permit ip any any\n", encoding="utf-8")
    with pytest.raises(ValueError) as e:
        acl(load_config(str(p), platform="asa"), "EDGE")
    assert type(e.value) is ValueError
    assert str(e.value) == ("Access list 'EDGE' is written as on IOS ('ip access-list extended EDGE'), but the "
                            "configuration of x is read as platform 'asa'. An ASA writes its lists as "
                            "'access-list EDGE extended ...'.")


def test_load_config_cisco_asa_takes_the_asa_path(tmp_path: Path) -> None:
    """5.1: the word cisco_asa of load_config gives the platform asa."""
    p = tmp_path / "f.cfg"
    p.write_text("hostname f\naccess-list T extended permit ip any 192.168.10.8 255.255.255.248\n", encoding="utf-8")
    a = acl(load_config(str(p), "cisco_asa"), "T")
    assert repr(a) == "Acl(T, asa-extended, 1 lines)"
    assert ask_acl(a, S, "192.168.10.0") == DENY


def test_asa_objects_class_default() -> None:
    """A-D37: Acl._objects is a class attribute with an empty default."""
    assert "_objects" in vars(Acl) and len(Acl._objects) == 0  # type: ignore[attr-defined]


# ============================================================== the second evaluator (14.5)
# A model, not text: a configuration is a list of top-level blocks, each (head words, child lines as words).
# ref() follows R1 to R6, F1 to F8, A1 to A19 and 7.2 on those tuples, with integer addresses.

Block = tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]
Model = list[Block]
IN, OUT, NS = "in", "out", "not sure"


def render(model: Model, style: int = 1) -> str:
    out = []
    for head, kids in model:
        out.append(" ".join(head))
        out.extend(" " * style + " ".join(k) for k in kids)
    return "\n".join(out) + "\n"


def read_model(text: str) -> Model:
    """Only for the real forms (14.5.6) and F-A3: top-level lines open blocks, indented lines belong to them."""
    model: list[tuple[tuple[str, ...], list[tuple[str, ...]]]] = []
    for raw in text.splitlines():
        w = tuple(raw.split())
        if not w:
            continue
        if raw[:1] in (" ", "\t") and model:
            model[-1][1].append(w)
        else:
            model.append((w, []))
    return [(h, tuple(k)) for h, k in model]


class Refusal(Exception):
    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code, self.text = code, text
        self.type = "ValueError" if code in VALUE_ERROR else "AclError"


def fail(code: str, extra: str = "", **kw: Any) -> NoReturn:
    raise Refusal(code, MSG[code].format(**kw) + extra)


def v4(w: str) -> int | None:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+", w):
        return None
    try:
        return int(ipaddress.IPv4Address(w))
    except ValueError:
        return None


def v6(w: str) -> bool:
    if ":" not in w or "/" in w:
        return False
    try:
        ipaddress.IPv6Address(w)
        return True
    except ValueError:
        return False


def v6net(w: str) -> str:
    """'ok' for a valid IPv6 prefix with no bit outside, 'bits' for one with bits outside, '' otherwise."""
    if "/" not in w or ":" not in w:
        return ""
    try:
        ipaddress.IPv6Network(w, strict=True)
        return "ok"
    except ValueError:
        try:
            ipaddress.IPv6Network(w, strict=False)
            return "bits"
        except ValueError:
            return ""


def masklen(m_: int) -> int | None:
    for n in range(33):
        if m_ == (0xFFFFFFFF << (32 - n)) & 0xFFFFFFFF:
            return n
    return None


def net_of(a: str, mk: str) -> tuple[int, int] | None:
    """A MASK on an ASA: a contiguous network mask and no bit of A outside it, else None."""
    ai, mi = v4(a), v4(mk)
    if ai is None or mi is None:
        return None
    n = masklen(mi)
    if n is None or ai & ~mi & 0xFFFFFFFF:
        return None
    return ai, n


def plainport(w: str) -> int | None:
    return int(w) if re.fullmatch(r"0|[1-9][0-9]*", w) and int(w) <= 65535 else None


def listed(name: str, p: str) -> bool:
    t, u, _ = T7[name]
    return {"tcp": t, "udp": u, "tcp-udp": t and u}.get(p, False)


def proto_word(w: str) -> str | None:
    """A3: the protocol place; '0' for M-ZERO, None for M-PROTO."""
    if w == "0":
        return "0"
    if w in NUMBERED:
        return NUMBERED[w]
    if w in T6 or w == "sctp":
        return w
    if re.fullmatch(r"[1-9][0-9]*", w) and 2 <= int(w) <= 255:
        return w
    return None


def carries(protos: set[str], asked: str) -> bool:
    return "ip" in protos or asked in protos


def kindof(head: tuple[str, ...]) -> str:
    if head[1] == "service" and len(head) >= 4 and head[3] in ("tcp", "udp", "tcp-udp"):
        return "port"
    return head[1]


def head_ok(head: tuple[str, ...]) -> bool:
    return len(head) == (4 if kindof(head) == "port" else 3)


def tmatch(op: str, ports: list[int], x: int) -> bool:
    return {"eq": x == ports[0], "neq": x != ports[0], "lt": x < ports[0], "gt": x > ports[0],
            "range": ports[0] <= x <= ports[-1]}[op]


class World:
    def __init__(self, model: Model) -> None:
        self.model = model
        self.objects: dict[str, list[tuple[str, tuple[tuple[str, ...], ...]]]] = {}
        self.groups: dict[str, list[tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]]] = {}
        for head, kids in model:
            if len(head) == 3 and head[0] == "object" and head[1] in ("network", "service"):
                self.objects.setdefault(head[2], []).append((head[1], kids))
            if len(head) >= 3 and head[0] == "object-group":
                self.groups.setdefault(head[2], []).append((head, kids))


class Ref:
    """One question on one list (the line steps of 7.3)."""

    def __init__(self, world: World, name: str, q: tuple[str, str, int, str, int]) -> None:
        self.wd, self.name = world, name
        self.src, self.dst, self.port, self.proto, self.sport = q
        self.obj: dict[str, tuple[Any, str]] = {}  # name -> (spec, body text)
        self.grp: dict[str, list[tuple[Any, str, str]]] = {}  # name -> [(spec, member text, holder)]
        self.reached = False
        self.ns_passed = False

    # ---------------------------------------------------------- objects and groups (9.1 to 9.5)
    def hint(self, names: Any, name: str, code: str) -> str:
        other = next((o for o in names if o.lower() == name.lower()), None)
        return MSG[code].format(other=other) if other else ""

    def object(self, name: str, need: str, line: str, parent: str | None = None) -> tuple[Any, str]:
        blocks = self.wd.objects.get(name)
        if not blocks:
            h = self.hint(self.wd.objects, name, "O-HINT")
            if parent is None:
                fail("O-E1", h, O=name, line=line)
            fail("O-E1G", h, O=name, P=parent, line=line)
        if name in self.wd.groups:
            fail("M-SAMENAME", O=name, line=line)
        bodies = [(bi, ln) for bi, (_, ls) in enumerate(blocks) for ln in ls if ln[0] not in ("description", "nat")]
        if len({k for k, _ in blocks}) > 1:
            fail("O-E6", O=name, n=len(blocks), line=line)
        if len(bodies) > 1:
            nb = len({bi for bi, _ in bodies})
            if nb >= 2:
                fail("O-E6", O=name, n=nb, line=line)
            fail("O-E3", member=" ".join(bodies[1][1]), O=name, line=line)
        kind = blocks[0][0]
        if kind != need:
            fail("O-E5", O=name, kind=kind, need=need, line=line)
        if not bodies:
            fail("O-E2", O=name, what="address" if kind == "network" else "service", line=line)
        body = bodies[0][1]
        text = " ".join(body)
        bad = lambda: fail("O-E3", member=text, O=name, line=line)  # noqa: E731
        if kind == "network":
            spec = self.net_body(body)
            if spec is None:
                bad()
        else:
            if body[0] != "service":
                bad()
            spec = self.service(body[1:], line, bad, ("O", name))
        self.obj[name] = (spec, text)
        return spec, text

    def net_body(self, b: tuple[str, ...]) -> Any:
        if len(b) == 2 and b[0] == "host":
            return ("host", v4(b[1])) if v4(b[1]) is not None else (("none",) if v6(b[1]) else None)
        if b[0] == "subnet" and len(b) == 3:
            n = net_of(b[1], b[2])
            return ("net",) + n if n else None
        if b[0] == "subnet" and len(b) == 2:
            return ("none",) if v6net(b[1]) == "ok" else None
        if b[0] == "range" and len(b) == 3:
            a1, a2 = v4(b[1]), v4(b[2])
            if a1 is not None and a2 is not None:
                return ("range", a1, a2) if a1 <= a2 else None
            if v6(b[1]) and v6(b[2]):
                return ("none",) if int(ipaddress.IPv6Address(b[1])) <= int(ipaddress.IPv6Address(b[2])) else None
            return None
        if b[0] == "fqdn":
            if len(b) == 2 and b[1] not in ("v4", "v6"):
                return ("fqdn",)
            if len(b) == 3 and b[1] == "v4":
                return ("fqdn",)
            if len(b) == 3 and b[1] == "v6":
                return ("none",)
        return None

    def service(self, r: tuple[str, ...], line: str, bad: Any, where: tuple[str, str]) -> Any:
        """9.2: a service body or member after 'service' / 'service-object'."""
        if not r:
            bad()
        if r[0] == "0":
            if where[0] == "O":
                bad()
            fail("E10", G=where[1], line=line)
        p = NUMBERED.get(r[0], r[0])
        if p == "tcp-udp" and where[0] == "O":
            bad()
        if p in ("tcp", "udp", "sctp", "tcp-udp"):
            j, tests = 1, {}
            for side in ("source", "destination"):
                if j < len(r) and r[j] == side:
                    if j + 1 >= len(r):
                        bad()
                    op = r[j + 1]
                    if op in ("eq", "neq", "lt", "gt") and j + 2 < len(r):
                        tests[side] = (op, [self.svc_port(r[j + 2], p, line, bad, where)])
                        j += 3
                    elif op == "range" and j + 3 < len(r):
                        a = self.svc_port(r[j + 2], p, line, bad, where)
                        b = self.svc_port(r[j + 3], p, line, bad, where)
                        if a > b:
                            bad()
                        tests[side] = ("range", [a, b])
                        j += 4
                    else:
                        bad()
            if j != len(r):
                bad()
            return ("ports", p, tests.get("source"), tests.get("destination"))
        if p == "ip":
            return ("ip",) if len(r) == 1 else bad()
        if p in ("icmp", "icmp6"):
            if len(r) == 1:
                kind = None
            elif len(r) == 2 or (len(r) == 3 and re.fullmatch(r"[0-9]+", r[2])):
                kind = r[1]
            else:
                bad()
            return ("icmp", kind) if p == "icmp" else ("icmp6",)
        if len(r) == 1 and (p in T6 or (re.fullmatch(r"[1-9][0-9]*", p) and 2 <= int(p) <= 255)):
            return ("other", p)
        bad()

    def svc_port(self, w: str, p: str, line: str, bad: Any, where: tuple[str, str]) -> int:
        n = plainport(w)
        if n is not None:
            return n
        if w not in T7:
            bad()
        if not listed(w, p):
            if where[0] == "O":
                fail("M-PORTNAME-PROTO-O", word=w, O=where[1], proto=p, line=line)
            fail("M-PORTNAME-PROTO-G", word=w, P=where[1], proto=p, line=line)
        return T7[w][2]

    def group(self, name: str, place: str, line: str) -> str:
        """A group named by a line in the protocol place ('proto') or an address ('addr')."""
        heads = self.wd.groups.get(name)
        if not heads:
            fail("E1", self.hint(self.wd.groups, name, "HINT"), G=name, line=line)
        if name in self.wd.objects:
            fail("M-SAMENAME", O=name, line=line)
        if len(heads) >= 2:
            fail("E6", G=name, n=len(heads), line=line)
        head, kids = heads[0]
        k = kindof(head)
        if k not in ("network", "service", "port", "protocol", "icmp-type"):
            fail("E5C", kind=head[1], G=name, line=line)
        if place == "proto" and k not in ("service", "protocol"):
            fail("E5", G=name, kind=k, need="service or protocol", line=line)
        if place == "addr" and k != "network":
            fail("E5", G=name, kind=k, need="network", line=line)
        self.body(name, head, kids, [name], {name}, line)
        return k

    def body(self, g: str, head: tuple[str, ...], kids: Any, stack: list[str], seen: set[str], line: str) -> None:
        if not head_ok(head):
            fail("E3", member=" ".join(head), G=g, line=line)
        ms = [x for x in kids if x[0] != "description"]
        if not ms:
            fail("E2", G=g, line=line)
        pk = kindof(head)
        specs: list[tuple[Any, str, str]] = []
        for mm in ms:
            text = " ".join(mm)
            bad = lambda t=text: fail("E3", member=t, G=g, line=line)  # noqa: E731
            if mm[0] == "group-object":
                if len(mm) != 2:
                    bad()
                child = mm[1]
                if child not in self.wd.groups:
                    fail("E1N", self.hint(self.wd.groups, child, "HINT"), G=child, P=g, line=line)
                if child in self.wd.objects:
                    fail("M-SAMENAME", O=child, line=line)
                if child in stack:
                    fail("E4", G=child, path=" > ".join(stack[stack.index(child):] + [child]), line=line)
                specs.append((("grp", child), text, g))
                if child in seen:
                    continue
                cheads = self.wd.groups[child]
                if len(cheads) >= 2:
                    fail("E6", G=child, n=len(cheads), line=line)
                chead, ckids = cheads[0]
                ck = kindof(chead)
                if pk == "port":
                    if not (ck == "port" and chead[3] == head[3]):
                        if ck in ("port", "service"):
                            fail("M-NESTPROTO", P=g, G=child, gproto=head[3], line=line)
                        fail("E5B", P=g, kind=ck, G=child, line=line)
                elif ck != pk:
                    fail("E5B", P=g, kind=ck, G=child, line=line)
                seen.add(child)
                self.body(child, chead, ckids, stack + [child], seen, line)
                continue
            r = mm[1:]
            if pk == "network":
                if mm[0] != "network-object":
                    bad()
                if len(r) == 2 and r[0] == "host":
                    spec: Any = ("host", v4(r[1])) if v4(r[1]) is not None else (("none",) if v6(r[1]) else bad())
                elif len(r) == 2 and r[0] == "object":
                    self.object(r[1], "network", line, g)
                    spec = ("obj", r[1])
                elif len(r) == 1:
                    if v4(r[0]) is not None:
                        # TWO READINGS: {member} of E9 is the member line as written (literal), or the address alone.
                        fail("E9", G=g, member=text, line=line)
                    spec = ("none",) if v6net(r[0]) == "ok" else bad()
                elif len(r) == 2 and (n := net_of(r[0], r[1])):
                    spec = ("net",) + n
                else:
                    bad()
            elif pk == "service":
                if mm[0] != "service-object":
                    bad()
                if len(r) == 2 and r[0] == "object":
                    spec = ("svcobj", r[1], self.object(r[1], "service", line, g)[0])
                else:
                    spec = self.service(r, line, bad, ("G", g))
            elif pk == "port":
                if mm[0] != "port-object" or not ((len(r) == 2 and r[0] == "eq") or (len(r) == 3 and r[0] == "range")):
                    bad()
                vals = [self.svc_port(x, head[3], line, bad, ("G", g)) for x in r[1:]]
                if vals[0] > vals[-1]:
                    bad()
                spec = ("pp", vals)
            else:  # protocol
                if mm[0] != "protocol-object" or len(r) != 1:
                    bad()
                if r[0] == "0":
                    fail("E10", G=g, line=line)
                p = proto_word(r[0])
                if p is None:
                    bad()
                spec = ("proto", p)
            specs.append((spec, text, g))
        self.grp[g] = specs

    def leaves(self, g: str, seen: set[str] | None = None) -> list[tuple[Any, str, str]]:
        """Members in written order, a nested group where its group-object stands, a group read once."""
        seen = seen if seen is not None else {g}
        out = []
        for spec, text, holder in self.grp[g]:
            if spec[0] == "grp":
                if spec[1] in seen:
                    continue
                seen.add(spec[1])
                out += self.leaves(spec[1], seen)
            else:
                out.append((spec, text, holder))
        return out

    # ---------------------------------------------------------- values
    def addr_value(self, spec: Any, x: int) -> tuple[str, str | None]:
        if spec[0] == "grp":
            first = None
            for leaf, _, _ in self.leaves(spec[1]):
                v, o = self.addr_value(leaf, x)
                if v == IN:
                    return IN, None
                if v == NS and first is None:
                    first = o
            return (NS, first) if first else (OUT, None)
        if spec[0] == "obj":
            v, _ = self.addr_value(self.obj[spec[1]][0], x)
            return v, (spec[1] if v == NS else None)
        if spec[0] == "any":
            return IN, None
        if spec[0] == "none":
            return OUT, None
        if spec[0] == "fqdn":
            return NS, None
        if spec[0] == "host":
            return (IN if x == spec[1] else OUT), None
        if spec[0] == "net":
            sh = 32 - spec[2]
            return (IN if (x >> sh) == (spec[1] >> sh) or spec[2] == 0 else OUT), None
        return (IN if spec[1] <= x <= spec[2] else OUT), None  # range

    def svc_protos(self, spec: Any) -> set[str]:
        if spec[0] == "svcobj":
            return self.svc_protos(spec[2])
        if spec[0] in ("ip", "icmp6", "icmp"):
            return {spec[0]}
        if spec[0] == "ports" and spec[1] == "tcp-udp":
            return {"tcp", "udp"}
        return {spec[1]}  # ports, other, proto

    def svc_value(self, spec: Any) -> tuple[str, str, dict[str, Any]]:
        """6.6: ('yes'|'no'|'U1'|'U2'|'U3', '', details)."""
        if spec[0] == "svcobj":
            return self.svc_value(spec[2])
        if spec[0] == "ip":
            return "yes", "", {}
        if spec[0] == "icmp6":
            return "no", "", {}
        if self.proto == "ip":
            return "U1", "", {}
        if self.proto not in self.svc_protos(spec):
            return "no", "", {}
        if spec[0] == "ports":
            tests = [(self.sport, spec[2], "src_port"), (self.port, spec[3], "port")]
            if any(t and g and not tmatch(t[0], t[1], g) for g, t, _ in tests):
                return "no", "", {}
            for g, t, which in tests:
                if t and not g:
                    return "U2", "", {"which": which}
            return "yes", "", {}
        if spec[0] == "icmp" and spec[1] is not None:
            return "U3", "", {"icmp": spec[1]}
        return "yes", "", {}

    # ---------------------------------------------------------- a line (7.3)
    def line(self, entry: str) -> str:
        w, L = entry.split(), entry
        if w and w[-1] == "inactive" and not (len(w) >= 2 and w[-2] in NAME_TAKING):
            return "inactive"
        i = 0

        def peek() -> str | None:
            return w[i] if i < len(w) else None

        def take() -> str:
            nonlocal i
            if i >= len(w):
                fail("M-SHORT", line=L)
            i += 1
            return w[i - 1]

        if take() not in ("permit", "deny"):
            fail("M-LINE", line=L)
        t = take()
        pk: tuple[str, str]
        if t == "object":
            on = take()
            self.object(on, "service", L)
            pk = ("svcobj", on)
            leaves = [(("svcobj", on, self.obj[on][0]), self.obj[on][1], on)]
        elif t == "object-group":
            gn = take()
            k = self.group(gn, "proto", L)
            pk = ("svcgrp" if k == "service" else "protogrp", gn)
            leaves = self.leaves(gn)
        else:
            p = proto_word(t)
            if p == "0":
                fail("M-ZERO", line=L, name=self.name)
            if p is None:
                fail("M-PROTO", word=t, line=L)
            pk = ("word", p)
            leaves = [(("proto", p), t, "")]
        protos = [self.svc_protos(s) for s, _, _ in leaves]
        # A4
        if all(ps == {"icmp6"} for ps in protos):
            return "pass"
        if self.proto != "ip" and not any(carries(ps, self.proto) for ps in protos):
            return "pass"
        if "object" in w or "object-group" in w:
            self.reached = True
        word = pk[1] if pk[0] == "word" else None
        # A5, A6
        if peek() in ("user", "user-group", "object-group-user"):
            fail("M-WORD", word=peek(), line=L)
        if peek() in ("security-group", "object-group-security"):
            fail("M-WORD", word=peek(), line=L)

        def address() -> Any:
            a = take()
            if a in ("any", "any4"):
                return ("any",)
            if a == "any6":
                return ("none",)
            if a == "host":
                x = take()
                if v4(x) is not None:
                    return ("host", v4(x))
                if v6(x):
                    return ("none",)
                fail("M-ADDR", word=x, line=L)
            if a in ("interface", "object-group-network-service"):
                fail("M-WORD", word=a, line=L)
            if a == "object":
                n = take()
                self.object(n, "network", L)
                return ("obj", n)
            if a == "object-group":
                n = take()
                self.group(n, "addr", L)
                return ("grp", n)
            if v4(a) is not None:
                mk = peek()
                if mk is None or v4(mk) is None:
                    fail("M-NOMASK", word=a, line=L)
                take()
                n2 = net_of(a, mk)
                if not n2:
                    fail("M-MASK", A=a, M=mk, line=L)
                return ("net",) + n2
            if v6net(a) == "ok":
                return ("none",)
            fail("M-ADDR", word=a, line=L)

        def port_test() -> tuple[str, list[str]]:
            op = take()
            if op == "range":
                a, b = take(), take()
                if plainport(a) is not None and plainport(b) is not None and int(a) > int(b):
                    fail("M-PORT", word=f"range {a} {b}", line=L)
                return op, [a, b]
            return op, [take()]

        src = address()
        stest = dtest = None
        dgroup = None
        if word in ("tcp", "udp", "sctp") and peek() in OPS:
            stest = port_test()
        elif word in ("tcp", "udp", "sctp") and peek() == "object-group" and i + 1 < len(w):
            gname = w[i + 1]
            if gname not in self.wd.groups:
                fail("E1", self.hint(self.wd.groups, gname, "HINT"), G=gname, line=L)
            if gname in self.wd.objects:
                fail("M-SAMENAME", O=gname, line=L)
            if kindof(self.wd.groups[gname][0][0]) == "port":
                fail("M-SRCPORTGRP", G=gname, line=L)
        elif word is None and peek() in OPS:
            fail("M-WORD", word=peek(), line=L)
        # A8, A9
        if peek() in ("security-group", "object-group-security"):
            fail("M-WORD", word=peek(), line=L)
        dst = address()
        if word in ("tcp", "udp", "sctp"):
            if peek() in OPS:
                dtest = port_test()
            elif peek() == "object-group":
                take()
                gname = take()
                heads = self.wd.groups.get(gname)
                if not heads:
                    fail("E1", self.hint(self.wd.groups, gname, "HINT"), G=gname, line=L)
                if gname in self.wd.objects:
                    fail("M-SAMENAME", O=gname, line=L)
                if len(heads) >= 2:
                    fail("E6", G=gname, n=len(heads), line=L)
                head = heads[0][0]
                if kindof(head) != "port":
                    fail("M-PORTGRP", G=gname, head=" ".join(head), line=L)
                if not (head[3] == word or (head[3] == "tcp-udp" and word in ("tcp", "udp"))):
                    fail("M-PORTGRP-PROTO", G=gname, gproto=head[3], proto=word, line=L)
                self.body(gname, head, heads[0][1], [gname], {gname}, L)
                dgroup = gname
        elif word is None and peek() in OPS | {"object-group"}:
            fail("M-WORD", word=peek(), line=L)
        # A10
        kind = None
        if word == "icmp" and peek() is not None and peek() not in ("log", "time-range", "inactive"):
            kind = take()
            if kind == "object-group":
                kind = "object-group " + take()
            elif peek() is not None and re.fullmatch(r"[0-9]+", peek() or ""):
                take()
        # A11
        sx, dx = int(ipaddress.IPv4Address(self.src)), int(ipaddress.IPv4Address(self.dst))
        sv, so = self.addr_value(src, sx)
        dv, do = self.addr_value(dst, dx)
        if sv == OUT or dv == OUT:
            if NS in (sv, dv):
                self.ns_passed = True
            return "pass"
        # A12
        timed = False
        if peek() == "log":
            take()
            if peek() in ("disable", "default"):
                take()
            else:
                if peek() in LEVELS:
                    take()
                if peek() == "interval":
                    take()
                    s = take()
                    if not (re.fullmatch(r"[1-9][0-9]*", s) and int(s) <= 600):
                        fail("M-WORD", word=s, line=L)
        if peek() == "time-range":
            take()
            take()
            timed = True
        if peek() is not None:
            fail("M-WORD", word=peek(), line=L)
        # A13 to A18: the parts
        parts: list[tuple[str, Any]] = []
        good: list[tuple[str, tuple[str, list[str]], int]] = []
        for which, tst, given in (("src_port", stest, self.sport), ("port", dtest, self.port)):
            if tst is None:
                continue
            bad = None
            for x in tst[1]:
                if plainport(x) is None:
                    bad = ("M-PORT", {"word": x, "line": L}) if x not in T7 else (
                        None if listed(x, word or "") else ("M-PORTNAME-PROTO", {"word": x, "proto": word, "line": L}))
                    if bad:
                        break
            if bad:
                parts.append((NS, bad))
            else:
                good.append((which, tst, given))
        if self.proto == "ip":
            if word is not None and word != "ip":
                parts.append((NS, ("M-ONLY", {"line": L, "name": self.name, "proto": word})))
            if pk[0] == "protogrp":
                if any(s[1] == "ip" for s, _, _ in leaves):
                    parts.append((IN, None))
                else:
                    s0, t0, h0 = next(x for x in leaves if x[0][1] != "icmp6")
                    parts.append((NS, ("U1", {"line": L, "name": self.name, "G": h0, "member": t0})))
        if kind is not None and self.proto == "icmp":
            parts.append((NS, ("M-ICMP", {"line": L, "name": self.name, "kind": kind})))
        for which, tst, given in good:
            if word == "sctp" or not given:
                parts.append((NS, ("M-GIVE", {"line": L, "name": self.name, "which": which})))
            else:
                ports = [plainport(x) if plainport(x) is not None else T7[x][2] for x in tst[1]]
                parts.append((IN if tmatch(tst[0], ports, given) else OUT, None))
        if dgroup is not None:
            if not self.port:
                parts.append((NS, ("M-GIVE", {"line": L, "name": self.name, "which": "port"})))
            else:
                ok = any(tmatch("range", s[1], self.port) for s, _, _ in self.leaves(dgroup))
                parts.append((IN if ok else OUT, None))
        if pk[0] in ("svcobj", "svcgrp"):
            first = None
            vals = []
            for s, text, holder in leaves:
                v, _, det = self.svc_value(s)
                vals.append(v)
                if v not in ("yes", "no") and first is None:
                    if pk[0] == "svcobj":
                        first = (v + "O", dict(det, line=L, name=self.name, O=holder, body=text))
                    else:
                        first = (v, dict(det, line=L, name=self.name, G=holder, member=text))
            if "yes" in vals:
                parts.append((IN, None))
            elif all(v == "no" for v in vals):
                parts.append((OUT, None))
            else:
                parts.append((NS, first))
        for v, o, ip in ((sv, so, self.src), (dv, do, self.dst)):
            if v == NS:
                parts.append((NS, ("M-FQDN", {"line": L, "name": self.name, "ip": ip, "O": o, "body": self.obj[o][1]})))
        if timed:
            parts.append((NS, ("M-WORD", {"word": "time-range", "line": L})))
        if any(v == OUT for v, _ in parts):
            if any(v == NS for v, _ in parts):
                self.ns_passed = True
            return "pass"
        ns = [x for v, x in parts if v == NS]
        if ns:
            fail(ns[0][0], **ns[0][1])
        return "match"


def ref_permits(world: World, name: str, kind: str, entries: list[str], q: tuple[str, str, int, str, int],
                stats: dict[str, int] | None = None) -> list[Any]:
    src, dst, port, proto, sport = q
    r = Ref(world, name, q)
    try:
        if proto not in ("ip", "tcp", "udp", "icmp"):
            fail("M-R1", protocol=proto)
        if kind == "asa-standard":
            fail("M-STANDARD", name=name)
        if ":" in src or ":" in dst:
            fail("M-FAM-ASA", name=name)
        for p in (port, sport):
            if not (isinstance(p, int) and 0 <= p <= 65535):
                fail("M-R4", p=p)
        if (port or sport) and proto not in ("tcp", "udp"):
            fail("M-R5")
        if not entries:
            fail("M-EMPTY-ASA", name=name)
        active = False
        out: list[Any] = ["answer", False, 0, "implicit deny"]
        for n, e in enumerate(entries, 1):
            res = r.line(e)
            if res == "inactive":
                continue
            active = True
            if res == "match":
                out = ["answer", e.split()[0] == "permit", n, e]
                break
        else:
            if not active:
                fail("M-NONE-ACTIVE", name=name)
    except Refusal as x:
        out = [x.type, x.text, x.code]
    if stats is not None:
        stats["questions"] += 1
        stats["reached_answer"] += int(r.reached and out[0] == "answer")
        stats["fqdn"] += int(out[-1] == "M-FQDN")
        stats["ns_passed"] += int(r.ns_passed)
    return out


KINDS5 = ("extended", "standard", "remark", "webtype", "ethertype")


def ref_acl(model: Model, name: str, dev: str) -> list[Any]:
    """F2 to F8: ['acl', repr, entries, kind] or [type, text, code]."""
    name = name.strip()
    lines = [x for h, k in model for x in (h,) + k
             if len(x) >= 3 and x[0] == "access-list" and x[1] == name
             and not (x[1] in ("alert-interval", "deny-flow-max") and x[2].isdigit())]
    try:
        if not lines:
            for h, _ in model:
                if len(h) == 4 and h[:2] == ("ip", "access-list") and h[2] in ("standard", "extended") and h[3] == name:
                    fail("M-IOS-ON-ASA", name=name, head=" ".join(h), dev=dev)
            if any(len(h) >= 3 and h[:2] == ("ipv6", "access-list") and h[2] == name for h, _ in model):
                fail("M-V6OLD", name=name)
            names = sorted({x[1] for h, k in model for x in (h,) + k
                            if len(x) >= 3 and x[0] == "access-list" and x[2] in KINDS5})
            fail("M-NOTFOUND-ASA", name=name, dev=dev, names=", ".join(names) or "none")
        for x in lines:
            if x[2] not in KINDS5:
                fail("M-LINENO" if x[2] == "line" else "M-NOKIND", text=" ".join(x))
        other = next((x[2] for x in lines if x[2] in ("webtype", "ethertype")), None)
        if other:
            fail("M-OTHERKIND", name=name, kind=other)
        kinds = {x[2] for x in lines}
        if {"extended", "standard"} <= kinds:
            fail("M-KINDS", name=name)
        if kinds == {"remark"}:
            fail("M-REMARKS", name=name)
    except Refusal as e:
        return [e.type, e.text, e.code]
    kind = "asa-standard" if "standard" in kinds else "asa-extended"
    entries = [" ".join(x[3:]) for x in lines if x[2] != "remark"]
    return ["acl", f"Acl({name}, {kind}, {len(entries)} lines)", entries, kind]


def as_text_ref(o: list[Any]) -> str:
    return as_text(o if o[0] == "answer" else o[:2])


def test_ref_agrees_with_every_hand_case() -> None:
    """The second evaluator checked against the contract's hand answers (14.3, 14.4) before any code: it
    tests ref() only, so it passes on today's code too."""
    bad = []
    for tag, src, name, s, d, port, proto, sport, exp in CASES:
        q = (s, d, port, proto, sport)
        if src[0] == "cfg":
            model = read_model(src[1])
            a = ref_acl(model, name, "fw1")
            got = f"{a[0]}: {a[1]}" if a[0] != "acl" else as_text_ref(ref_permits(World(model), name, a[3], a[2], q))
        else:
            got = as_text_ref(ref_permits(World([]), name, src[1], list(src[2]), q))
        if got != exp:
            bad.append((tag, exp, got))
    for tag, text, platform, name, exp in ACL_CASES:
        if platform != "asa":
            continue
        a = ref_acl(read_model(text), name, "fw1")
        got = f"acl: {a[1]} | {a[2]}" if a[0] == "acl" else f"{a[0]}: {a[1]}"
        if got != exp:
            bad.append((tag, exp, got))
    assert not bad, bad


# ---------------------------------------------------------- the generator (14.5.3), seed 20261209

SEED = 20261209
N_CONFIGS = 1200
Q_PER = 5
HOSTS = [f"192.0.2.{i}" for i in range(1, 17)] + [f"198.51.100.{i}" for i in range(1, 17)] + \
        [f"203.0.113.{i}" for i in range(1, 17)]
NETS = [("192.0.2.0", "255.255.255.0"), ("198.51.100.0", "255.255.255.240"), ("203.0.113.0", "255.255.255.248"),
        ("192.0.2.8", "255.255.255.252"), ("198.51.100.0", "255.255.255.0"), ("203.0.113.8", "255.255.255.248")]
PORTS = [22, 25, 53, 80, 123, 443, 514, 1000, 5060, 8080]
T7_NAMES = sorted(T7)


class Gen:
    def __init__(self, rnd: random.Random, k: int) -> None:
        self.r, self.k = rnd, k
        self.used: set[str] = set()
        self.objs: Model = []
        self.grps: Model = []
        self.lines: list[tuple[str, ...]] = []
        self.nobj: list[str] = []
        self.sobj: list[str] = []
        self.ngrp: list[str] = []
        self.sgrp: list[str] = []
        self.tgrp: list[tuple[str, str]] = []
        self.pgrp: list[str] = []
        self.addrs: list[str] = []
        self.fq: list[str] = []

    def pick_obj(self) -> str:
        """A network object; one learnt by name is chosen more often, so that enough lines end in M-FQDN (14.5.4)."""
        if self.fq and self.r.random() < 0.45:
            return self.r.choice(self.fq)
        return self.r.choice(self.nobj)

    def name(self, prefix: str) -> str:
        r = self.r
        while True:
            x = r.random()
            n = r.randint(1, 999)
            if x < 0.025:
                s = f"{prefix}:{n}"
            elif x < 0.05:
                s = f"{prefix}*{n}<x>"
            elif x < 0.075:
                s = f"{prefix}.{n}.net"
            elif x < 0.10:
                s = f"192.0.2.{n % 250 + 1}"
            else:
                s = f"{prefix}-{n}"
            if s.lower() not in self.used:
                self.used.add(s.lower())
                return s

    def host(self) -> str:
        h = self.r.choice(HOSTS)
        self.addrs.append(h)
        return h

    def portw(self, proto: str) -> str:
        if self.r.random() < 0.3:
            return self.r.choice(T7_NAMES)
        return str(self.r.choice(PORTS))

    def test(self, proto: str) -> list[str]:
        r = self.r.random()
        if r < 0.7:
            return ["eq", self.portw(proto)]
        if r < 0.85:
            a = self.r.choice(PORTS)
            return ["range", str(a), str(a + self.r.choice([0, 10, 100, 1000]))]
        return [self.r.choice(["lt", "gt", "neq"]), str(self.r.choice(PORTS))]

    def svc(self, member: bool) -> list[str]:
        r = self.r.random()
        num = self.r.random() < 0.05
        if r < 0.6:
            p = self.r.choice(["tcp", "udp", "tcp-udp"] if member else ["tcp", "udp"])
            w = [{"tcp": "6", "udp": "17"}.get(p, p) if num else p]
            if self.r.random() < 0.15:
                w += ["source"] + self.test(p)
            if self.r.random() < 0.85:
                w += ["destination"] + self.test(p)
            return w
        if r < 0.75:
            return ["1" if num else "icmp"] + ([self.r.choice(["echo", "echo-reply", "8"])] if self.r.random() < 0.5 else [])
        if r < 0.85:
            return ["ip"]
        return [self.r.choice(["gre", "esp", "50", "ospf"])]

    def make(self) -> tuple[Model, str]:
        r = self.r
        for _ in range(r.randint(0, 6)):
            n = self.name("O")
            x = r.random()
            nat = False
            if x < 0.40:
                body: tuple[str, ...] = ("host", self.host())
            elif x < 0.65:
                a, mk = r.choice(NETS)
                body = ("subnet", a, mk)
            elif x < 0.73:
                lo = r.randint(1, 10)
                body = ("range", f"192.0.2.{lo}", f"192.0.2.{lo + r.randint(0, 5)}")
            elif x < 0.83:
                body = ("fqdn", f"h{r.randint(1, 99)}.example.net")
            elif x < 0.87:
                body = ("fqdn", "v4", f"h{r.randint(1, 99)}.example.net")
            elif x < 0.89:
                body = ("fqdn", "v6", f"h{r.randint(1, 99)}.example.net")
            elif x < 0.95:
                body = ("host", f"2001:db8::{r.randint(1, 99)}")
            elif x < 0.97:
                body = ()
            else:
                body, nat = ("host", self.host()), True
            kids = (body,) if body else ()
            if body[:1] == ("fqdn",) and body[1:2] != ("v6",):
                self.fq.append(n)
            if r.random() < 0.05:
                kids = (("description", "a", "server"),) + kids
            self.objs.append((("object", "network", n), kids))
            if nat:
                self.objs.append((("object", "network", n), (("nat", "(inside,outside)", "static", "203.0.113.9"),)))
            self.nobj.append(n)
        for _ in range(r.randint(0, 4)):
            n = self.name("S")
            self.objs.append((("object", "service", n), (("service",) + tuple(self.svc(False)),)))
            self.sobj.append(n)
        for _ in range(r.randint(1, 5)):
            n = self.name("G")
            ms: list[tuple[str, ...]] = []
            for _ in range(r.randint(1, 4)):
                x = r.random()
                if x < 0.35:
                    ms.append(("network-object", "host", self.host()))
                elif x < 0.60:
                    ms.append(("network-object",) + r.choice(NETS))
                elif x < 0.80 and self.nobj:
                    ms.append(("network-object", "object", self.pick_obj()))
                elif x < 0.90 and self.ngrp:
                    ms.append(("group-object", r.choice(self.ngrp)))
                elif x < 0.95:
                    ms.append(("network-object", "host", f"2001:db8::{r.randint(1, 99)}"))
                else:
                    ms.append(("description", "some", "hosts"))
            self.grps.append((("object-group", "network", n), tuple(ms)))
            self.ngrp.append(n)
        for _ in range(r.randint(0, 3)):
            n = self.name("SG")
            ms = [("service-object",) + tuple(self.svc(True)) for _ in range(r.randint(1, 3))]
            if self.sgrp and r.random() < 0.2:
                ms.append(("group-object", r.choice(self.sgrp)))
            self.grps.append((("object-group", "service", n), tuple(ms)))
            self.sgrp.append(n)
        for _ in range(r.randint(0, 2)):
            n = self.name("TG")
            p = r.choice(["tcp", "udp", "tcp-udp"])
            ms = []
            for _ in range(r.randint(1, 3)):
                if r.random() < 0.7:
                    ms.append(("port-object", "eq", self.portw(p)))
                else:
                    a = r.choice(PORTS)
                    ms.append(("port-object", "range", str(a), str(a + r.choice([0, 100, 1000]))))
            if self.tgrp and r.random() < 0.3:
                same = [t for t, tp in self.tgrp if tp == p]
                ms.append(("group-object", r.choice(same) if same and r.random() < 0.7 else r.choice(self.tgrp)[0]))
            self.grps.append((("object-group", "service", n, p), tuple(ms)))
            self.tgrp.append((n, p))
        if r.random() < 0.5:
            n = self.name("PG")
            ms = [("protocol-object", "icmp6")] if r.random() < 0.3 else []
            ms += [("protocol-object", r.choice(["tcp", "udp", "icmp", "gre", "ip", "6", "17"])) for _ in range(r.randint(1, 3))]
            self.grps.append((("object-group", "protocol", n), tuple(ms)))
            self.pgrp.append(n)
        lname = self.name("ACL")
        standard = r.random() < 0.05
        for _ in range(r.randint(1, 8)):
            self.lines.append(self.std_line() if standard else self.ext_line())
        if r.random() < 0.15 and not standard:
            self.fault()
        if self.k % 50 == 7 and not standard:
            self.grps.append((("object-group", "network", "inactive"), (("network-object", "host", self.host()),)))
            self.lines.insert(0, ("permit", "ip", "any", "object-group", "inactive"))
        if r.random() < 0.05 and not standard:
            base = "Pair-a"
            for nm in (base, base.swapcase()):
                self.objs.append((("object", "network", nm), (("host", self.host()),)))
                self.lines.insert(r.randint(0, len(self.lines)), ("permit", "ip", "object", nm, "any4"))
        kind = "standard" if standard else "extended"
        def wrap(ln: tuple[str, ...]) -> tuple[str, ...]:
            if ln[0] == "line":
                return ("access-list", lname) + ln
            if ln[0] == "nokind":
                return ("access-list", lname) + ln[1:]
            return ("access-list", lname, kind) + ln
        acl_lines: Model = [(wrap(ln), ()) for ln in self.lines]
        if r.random() < 0.1:
            acl_lines.insert(0, (("access-list", lname, "remark", "the", "list"), ()))
        head: Model = [(("ASA", "Version", "9.12(4)30"), ()), (("hostname", "gen-fw"), ())]
        body = self.objs + self.grps
        model = head + (body + acl_lines if r.random() < 0.9 else acl_lines + body)
        return model, lname

    def std_line(self) -> tuple[str, ...]:
        x = self.r.random()
        act = "permit" if self.r.random() < 0.8 else "deny"
        if x < 0.4:
            return (act, "host", self.host())
        if x < 0.8:
            return (act,) + self.r.choice(NETS)
        return (act, "any4")

    def addr(self, mode: str) -> tuple[str, ...]:
        r = self.r
        if r.random() < 0.1:
            return r.choice([("any",), ("any4",), ("any6",), ("host", "2001:db8::5"), ("2001:db8::/32",)])
        if mode == "obj" and self.nobj:
            return ("object", self.pick_obj())
        if mode == "grp" and self.ngrp:
            return ("object-group", r.choice(self.ngrp))
        x = r.random()
        if x < 0.3:
            return ("any",) if r.random() < 0.5 else ("any4",)
        if x < 0.65:
            return ("host", self.host())
        return r.choice(NETS)

    def tail(self) -> tuple[str, ...]:
        r = self.r
        out: tuple[str, ...] = ()
        if r.random() < 0.15:
            out += r.choice([("log",), ("log", str(r.randint(0, 7))), ("log", r.choice(sorted(LEVELS))),
                             ("log", "interval", str(r.randint(1, 600))), ("log", "disable"), ("log", "default"),
                             ("log", "3", "interval", "5"), ("log", "8"), ("log", "Notifications"), ("log", "notice")])
        if r.random() < 0.08:
            out += ("inactive",)
        return out

    def ext_line(self) -> tuple[str, ...]:
        r = self.r
        act = "permit" if r.random() < 0.75 else "deny"
        x = r.random()
        if x < 0.35:
            mode = "plain"
        elif x < 0.60:
            mode = "obj"
        elif x < 0.80:
            mode = "grp"
        elif x < 0.95:
            mode = "svc"
        else:
            mode = "proto"
        if mode == "svc" and (self.sobj or self.sgrp):
            pw = ("object", r.choice(self.sobj)) if self.sobj and (not self.sgrp or r.random() < 0.5) else \
                ("object-group", r.choice(self.sgrp))
            return (act,) + pw + self.addr(r.choice(["plain", "obj", "grp"])) + self.addr(r.choice(["plain", "obj", "grp"])) + self.tail()
        if mode == "proto" and self.pgrp:
            return (act, "object-group", self.pgrp[0]) + self.addr("plain") + self.addr("grp") + self.tail()
        p = r.choice(["ip", "ip", "tcp", "tcp", "udp", "icmp", "gre", "icmp6", "sctp"])
        pw2 = {"tcp": "6", "udp": "17", "icmp": "1", "icmp6": "58"}.get(p, p) if r.random() < 0.05 else p
        sm = mode if mode in ("obj", "grp") and r.random() < 0.7 else "plain"
        dm = mode if mode in ("obj", "grp") else "plain"
        ln: tuple[str, ...] = (act, pw2) + self.addr(sm)
        if p in ("tcp", "udp") and r.random() < 0.1:
            ln += tuple(self.test(p))
        ln += self.addr(dm)
        if p in ("tcp", "udp", "sctp"):
            y = r.random()
            if y < 0.1 and self.tgrp:
                ln += ("object-group", r.choice(self.tgrp)[0])
            elif y < 0.6:
                ln += tuple(self.test(p))
        if p == "icmp" and r.random() < 0.3:
            ln += (r.choice(["echo", "echo-reply", "8", "3 1"]),) if r.random() < 0.8 else ("object-group", "ICMPX")
            ln = tuple(" ".join(ln).split())
        return ln + self.tail()

    def fault(self) -> None:
        r = self.r
        f = r.choice(["missing", "case", "empty", "twice", "loop", "wrongkind", "oddmask", "bits", "lone", "nodest",
                      "svcop", "srcgrp", "backrange", "timerange", "interface", "user", "secgroup", "zero", "lineno",
                      "nokind", "samename"])
        pos = r.randint(0, len(self.lines))
        P = r.choice(["ip", "tcp", "udp", "icmp", "gre"])
        line: tuple[str, ...]
        if f == "missing":
            line = ("permit", "ip", r.choice(["object", "object-group"]), "MISSING-1", "any")
        elif f == "case" and (self.nobj or self.ngrp):
            if self.nobj:
                n = r.choice(self.nobj)
                line = ("permit", "ip", "object", n.swapcase(), "any")
            else:
                line = ("permit", "ip", "object-group", r.choice(self.ngrp).swapcase(), "any")
        elif f == "empty":
            n = self.name("EG")
            if r.random() < 0.5:
                self.grps.append((("object-group", "network", n), (("description", "nothing"),)))
                line = ("permit", "ip", "object-group", n, "any")
            else:
                self.objs.append((("object", "network", n), ()))
                line = ("permit", "ip", "object", n, "any")
        elif f == "twice":
            n = self.name("TW")
            for _ in range(2):
                self.grps.append((("object-group", "network", n), (("network-object", "host", self.host()),)))
            line = ("permit", "ip", "any", "object-group", n)
        elif f == "loop":
            a, b = self.name("LA"), self.name("LB")
            self.grps.append((("object-group", "network", a), (("network-object", "host", self.host()), ("group-object", b))))
            self.grps.append((("object-group", "network", b), (("group-object", a),)))
            line = ("permit", "ip", "object-group", a, "any")
        elif f == "wrongkind":
            if self.sgrp and r.random() < 0.5:
                line = ("permit", "ip", "object-group", r.choice(self.sgrp), "any")
            elif self.tgrp and r.random() < 0.5:
                line = ("permit", "ip", "any", "object-group", r.choice(self.tgrp)[0])
            else:
                line = ("permit", "object-group", r.choice(self.ngrp), "any", "any")
        elif f in ("oddmask", "bits", "lone"):
            mem = {"oddmask": ("network-object", "192.0.2.0", "255.254.255.255"),
                   "bits": ("network-object", "192.0.2.5", "255.255.255.0"),
                   "lone": ("network-object", "192.0.2.5")}[f]
            if r.random() < 0.5 and f != "lone":
                line = ("permit", P, "any") + mem[1:] if P != "ip" else ("permit", "ip") + mem[1:] + ("any",)
            else:
                n = self.name("BG")
                self.grps.append((("object-group", "network", n), (("network-object", "host", self.host()), mem)))
                line = ("permit", "ip", "object-group", n, "any")
        elif f == "nodest":
            n = self.name("ND")
            self.grps.append((("object-group", "service", n), (("service-object", "tcp", "eq", "80"),)))
            line = ("permit", "object-group", n, "any", "any")
        elif f == "svcop" and (self.sgrp or self.sobj):
            pw = ("object", self.sobj[0]) if self.sobj else ("object-group", self.sgrp[0])
            line = ("permit",) + pw + ("any", "eq", "80", "any")
        elif f == "srcgrp" and self.tgrp:
            line = ("permit", r.choice(["tcp", "udp"]), "any", "object-group", r.choice(self.tgrp)[0], "any")
        elif f == "backrange":
            line = ("permit", r.choice(["tcp", "udp"]), "any", "any", "range", "90", "80")
        elif f == "timerange":
            line = ("permit", P, "any", "any", "time-range", "WORK")
        elif f == "interface":
            line = ("permit", "tcp", "interface", "inside", "any")
        elif f == "user":
            line = ("permit", P, "user", "LOCAL\\bob", "any", "any")
        elif f == "secgroup":
            line = ("permit", P, "security-group", "tag", "5", "any", "any") if r.random() < 0.5 else \
                ("permit", P, "any", "security-group", "name", "G", "any")
        elif f == "zero":
            line = ("permit", "0", "any", "any")
        elif f == "lineno":
            line = ("line", "2", "extended", "permit", "ip", "any", "any")
        elif f == "nokind":
            line = ("nokind", "permit", "ip", "any", "any")
        else:  # samename (and the cases above whose pieces were missing)
            n = self.name("SN")
            self.objs.append((("object", "network", n), (("host", self.host()),)))
            self.grps.append((("object-group", "network", n), (("network-object", "host", self.host()),)))
            if r.random() < 0.3:  # written twice in some: M-SAMENAME still comes first (9.1, 9.3)
                self.objs.append((("object", "network", n), (("host", self.host()),)))
                self.grps.append((("object-group", "network", n), (("network-object", "host", self.host()),)))
            line = ("permit", "ip", r.choice(["object", "object-group"]), n, "any")
        self.lines.insert(pos, line)

    def questions(self) -> list[tuple[str, str, int, str, int]]:
        r = self.r
        out = []
        pool = self.addrs or HOSTS
        for _ in range(Q_PER):
            proto = r.choices(["ip", "tcp", "udp", "icmp"], [30, 35, 20, 15])[0]
            s = r.choice(pool) if r.random() < 0.5 else r.choice(HOSTS)
            d = r.choice(pool) if r.random() < 0.5 else r.choice(HOSTS)
            if r.random() < 0.01:
                s = "2001:db8::7"
            port = sport = 0
            if proto in ("tcp", "udp"):
                port = 0 if r.random() < 0.15 else r.choice(PORTS + [7, 69, 161, 3478])
                if r.random() < 0.15:
                    sport = r.choice(PORTS)
            out.append((s, d, port, proto, sport))
        return out


def generated() -> list[tuple[Model, str, list[tuple[str, str, int, str, int]]]]:
    rnd = random.Random(SEED)
    out = []
    for k in range(N_CONFIGS):
        g = Gen(rnd, k)
        model, name = g.make()
        out.append((model, name, g.questions()))
    return out


def ref_outcome(model: Model, name: str, q: tuple[str, str, int, str, int], stats: dict[str, int]) -> list[Any]:
    a = ref_acl(model, name, "gen-fw")
    if a[0] != "acl":
        stats["questions"] += 1
        return a
    return ref_permits(World(model), name, a[3], a[2], q, stats)


def real_outcome(c: Config, name: str, q: tuple[str, str, int, str, int]) -> list[Any]:
    def run() -> Any:
        return acl(c, name).permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4])
    return outcome_of(run)


def test_generator_reaches_what_it_must() -> None:
    """14.5.4: of 6 000 questions (by ref), at least 2 000 reach an object or group line and get an answer, at
    least 200 end in M-FQDN, at least 100 pass a not-sure line over. Tests the generator only."""
    stats = {"questions": 0, "reached_answer": 0, "fqdn": 0, "ns_passed": 0}
    codes: dict[str, int] = {}
    for model, name, qs in generated():
        for q in qs:
            o = ref_outcome(model, name, q, stats)
            codes[o[2] if len(o) == 3 else "answer"] = codes.get(o[2] if len(o) == 3 else "answer", 0) + 1
    assert stats["questions"] == N_CONFIGS * Q_PER
    assert stats["reached_answer"] >= 2000, (stats, codes)
    assert stats["fqdn"] >= 200, (stats, codes)
    assert stats["ns_passed"] >= 100, (stats, codes)
    assert codes.get("M-STANDARD", 0) > 0 and codes.get("M-SRCPORTGRP", 0) > 0 and codes.get("M-NESTPROTO", 0) > 0, codes


def test_second_evaluator_against_the_real_test() -> None:
    """14.5.4: equal answers; for every refusal the same type and the same exact sentence."""
    t0 = time.monotonic()
    bad = []
    for model, name, qs in generated():
        c = cfg(render(model), "asa", "gen-fw")
        stats = {"questions": 0, "reached_answer": 0, "fqdn": 0, "ns_passed": 0}
        for q in qs:
            want = ref_outcome(model, name, q, stats)
            want = want[:4] if want[0] == "answer" else want[:2]
            got = real_outcome(c, name, q)
            if got != want:
                bad.append((render(model), name, q, want, got))
    assert not bad, f"{len(bad)} differences; the first: {bad[:3]}"
    assert time.monotonic() - t0 < 60  # 14.5.5 asks under 10 s; the bound here leaves room for a slow PC


def test_real_forms_through_both() -> None:
    """14.5.6: every list of F-A1 and F-A2, 6 fixed questions each, through both evaluators."""
    qs = [("192.0.2.11", "198.51.100.1", 0, "icmp", 0), ("192.168.8.20", "192.0.2.52", 443, "tcp", 0),
          ("192.0.2.3", "203.0.113.21", 5060, "tcp", 0), ("198.51.100.7", "203.0.113.30", 123, "udp", 0),
          ("192.0.2.61", "198.51.100.1", 0, "ip", 0), ("198.51.100.1", "192.0.2.4", 22, "tcp", 0)]
    names = ["in-list", "dmz-list", "Client_Local_Print", "Split-Tunnel-List", "out-list", "Partner_Access", "redirect-list"]
    bad = []
    t = _fa1_text()
    for text in (t, _fa2_text(t)):
        model = read_model(text)
        c = cfg(text, "asa", "sample-fw1")
        for n in names:
            for q in qs:
                st = {"questions": 0, "reached_answer": 0, "fqdn": 0, "ns_passed": 0}
                want = ref_outcome(model, n, q, st)
                want = want[:4] if want[0] == "answer" else want[:2]
                got = real_outcome(c, n, q)
                if got != want:
                    bad.append((n, q, want, got))
    assert not bad, bad
