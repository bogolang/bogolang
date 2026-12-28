"""Made-up answers of the independent tests of pair two of the second half of part 1 of 0.4.0 (steps 1f-a and
1d-b; DESIGN.md 91.10 sections 4.2, 6, 8, 11, 12, and the amendment V19a). Written by the independent test writer
from the contract and from the forms of the saved answers of the repository (tests/ipv6_lab, tests/routes6_golden,
tests/vrf_golden, tests/tables_golden, tests/junos_real). Document ranges only.

Read by tests/pair2_golden/capture.py (once, at 9371b88) and by the two test files. Never change a text here once
the golden is captured: the golden records what Bogolang did with these very texts before the step.

An answer set is: platform, device name, the base folder of saved answers it starts from, the files it changes
(None removes a file), and the vrfs asked of snapshot().
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS / "pair1_golden"))

import p1_answers as P1  # noqa: E402

LAB = TESTS / "ipv6_lab"
LAB6 = TESTS / "routes6_golden" / "lab" / "R1"
VRFG = TESTS / "vrf_golden" / "answers"
TABLES = TESTS / "tables_golden" / "answers"

read = P1.read


def read_crlf(p: Path) -> str:
    """A saved answer of tests/routes6_golden/lab with CR LF line ends on every system. Those files have no
    .gitattributes line: git stores them with LF, and a Windows checkout (core.autocrlf) writes CR LF. The golden
    was captured on Windows from the CR LF texts; a Linux checkout gives LF. (Added 2026-12-14 at the close of
    pair two: on Linux the module stopped at `assert DEAD in LAB_V6_ROUTES`. The texts are those captured.)"""
    return read(p).replace("\r\n", "\n").replace("\n", "\r\n")

V4 = "show ip interface brief"
V6 = "show ipv6 interface brief"
R6 = "show ipv6 route"
J_IF = "show interfaces terse | display xml"
J_ROUTES = "show route active-path | display xml"
J_CONFIG = "show configuration"


def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower()) + ".txt"


# --- the base folders ------------------------------------------------------------------------------

def base_files(base: str) -> dict[str, str]:
    """slug file name -> text of a base folder. 'lab': tests/ipv6_lab/R1 with tests/routes6_golden/lab/R1 (91.10
    section 14: a lab snapshot of R1 under --replay); 'vrfg:NAME': tests/vrf_golden/answers/NAME (a folder saved by
    0.3.0); 'tables:NAME': tests/tables_golden/answers/NAME."""
    if base == "lab":
        folders = [LAB / "R1", LAB6]
    elif base.startswith("vrfg:"):
        folders = [VRFG / base[5:]]
    elif base.startswith("tables:"):
        folders = [TABLES / base[7:]]
    else:
        raise ValueError(base)
    out: dict[str, str] = {}
    for f in folders:
        names = sorted(p.name for p in f.iterdir() if p.suffix == ".txt")
        if not names:
            raise AssertionError(f"no saved answer in {f}: the base folder is empty or missing")
        for n in names:
            if n != "show_ipv6_interface_brief_vrf_blue.txt":  # the refusal of 'vrf BLUE' is not a command sent
                out[n] = read_crlf(f / n) if f == LAB6 else read(f / n)
    return out


# --- the two IOS interface lists ---------------------------------------------------------------------

V4_HEAD = "Interface              IP-Address      OK? Method Status                Protocol"


def v4brief(*rows: tuple[str, str, str, str]) -> str:
    """show ip interface brief of the lab form (tests/ipv6_lab/R1/show_ip_interface_brief.txt): name, address,
    status, protocol."""
    out = [V4_HEAD]
    for name, ip, status, proto in rows:
        method = "unset " if ip == "unassigned" else "TFTP  "
        pad = f"{name:<23}" if len(name) < 23 else name + " "
        out.append(f"{pad}{ip:<16}YES {method} {status:<22}{proto}")
    return "\r\n".join(out) + "\r\n"


def v6brief(*entries: tuple[str, str, list[str]]) -> str:
    """show ipv6 interface brief of the lab form: name, state pair, addresses ([] is 'unassigned')."""
    out = []
    for name, state, addrs in entries:
        pad = f"{name:<23}" if len(name) < 23 else name + " "
        out.append(f"{pad}[{state}]")
        out += [f"    {a}" for a in addrs] or ["    unassigned"]
    return "\r\n".join(out) + "\r\n"


def lines6(*lines: str) -> str:
    return "\r\n".join(lines) + "\r\n"


# the made-up pair of lists every reader case starts from (in the lab form)
N4 = [("Ethernet0/0", "192.0.2.1", "up", "up"), ("Ethernet0/1", "192.0.2.5", "administratively down", "down"),
      ("Loopback0", "192.0.2.101", "up", "up")]
N6 = [("Ethernet0/0", "up/up", ["FE80::1", "2001:DB8:0:1::1"]),
      ("Ethernet0/1", "administratively down/down", []),
      ("Loopback0", "up/up", ["FE80::2"])]
N6_EXPECT = ["FE80::1 2001:DB8:0:1::1", "", "FE80::2"]

LOG = "*Dec 14 09:00:00.123: %LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up"
LOAD = "Load for five secs: 1%/0%; one minute: 1%; five minutes: 1%"
TIME = "Time source is NTP, 09:00:00.000 WAT Mon Dec 14 2026"
REFUSED = "                    ^\r\n% Invalid input detected at '^' marker.\r\n\r\n"

OK6 = v6brief(*N6)
OK4 = v4brief(*N4)


def u14_state(state: str) -> str:
    """The made-up list with Ethernet0/1 in this state pair, one address line under it (line 4 and line 5)."""
    return v6brief(N6[0], ("Ethernet0/1", state, []), N6[2])


# each reader case: name -> (show ip interface brief, show ipv6 interface brief); every line number is 1-based
READER: dict[str, tuple[str, str]] = {
    "ok": (OK4, OK6),
    "ok order": (OK4, v6brief(N6[2], N6[0], N6[1])),  # the merge does not depend on the order of the IPv6 list
    "R2 lists": (read(LAB / "R2" / "show_ip_interface_brief.txt"), read(LAB / "R2" / "show_ipv6_interface_brief.txt")),
    # X132: the device-look shape, every interface unassigned (made up; the looks themselves are outside)
    "looks": (v4brief(("GigabitEthernet1/0/1", "unassigned", "up", "up"),
                      ("GigabitEthernet1/0/2", "unassigned", "administratively down", "down"),
                      ("Vlan1", "unassigned", "administratively down", "down"),
                      ("Vlan10", "192.0.2.65", "up", "up")),
              v6brief(("GigabitEthernet1/0/1", "up/up", []), ("GigabitEthernet1/0/2", "administratively down/down", []),
                      ("Vlan1", "administratively down/down", []), ("Vlan10", "up/up", []))),
    # X133: Te1/0/1 and TenGigabitEthernet1/0/1, Et0/1.100 and Ethernet0/1.100 (F-B15)
    "te": (v4brief(("TenGigabitEthernet1/0/1", "192.0.2.17", "up", "up"), ("Ethernet0/1.100", "192.0.2.9", "up", "up")),
           v6brief(("Te1/0/1", "up/up", ["FE80::17", "2001:DB8:17::1"]), ("Et0/1.100", "up/up", ["FE80::9"]))),
    "te reverse": (v4brief(("Te1/0/1", "192.0.2.17", "up", "up")),
                   v6brief(("TenGigabitEthernet1/0/1", "up/up", ["FE80::17"]))),
    # X134: U16
    "u16 v4 first": (v4brief(*N4, ("Loopback9", "192.0.2.109", "up", "up")),
                     v6brief(*N6, ("Tunnel1", "up/up", ["FE80::31"]))),
    "u16 v6 only": (OK4, v6brief(*N6, ("Tunnel1", "up/up", ["FE80::31"]))),
    "u16 two v4 rows": (v4brief(("Te1/0/1", "192.0.2.17", "up", "up"),
                                ("TenGigabitEthernet1/0/1", "192.0.2.18", "up", "up")),
                        v6brief(("Te1/0/1", "up/up", ["FE80::17"]))),
    "u16 first in v4 order": (v4brief(*N4, ("Loopback8", "192.0.2.108", "up", "up"),
                                      ("Loopback9", "192.0.2.109", "up", "up")),
                              v6brief(*N6)),
    "u16 first in v6 order": (OK4, v6brief(N6[0], ("Tunnel2", "up/up", ["FE80::32"]), N6[1], N6[2],
                                           ("Tunnel1", "up/up", ["FE80::31"]))),
    # X135: U14
    "u14 unknown lines": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "    2001:DB8:0:1::1",
                                      "Some line Bogolang never saw",
                                      "Ethernet0/1            [administratively down/down]", "    unassigned",
                                      "Another line never seen", "Loopback0              [up/up]", "    FE80::2")),
    "u14 address first": (OK4, lines6("    FE80::9", *OK6.rstrip("\r\n").split("\r\n"))),
    "u14 unassigned first": (OK4, lines6("    unassigned", *OK6.rstrip("\r\n").split("\r\n"))),
    "u14 unassigned and address": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "    2001:DB8:0:1::1",
                                               "Ethernet0/1            [administratively down/down]", "    unassigned",
                                               "    FE80::3", "Loopback0              [up/up]", "    FE80::2")),
    "u14 address and unassigned": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "    unassigned",
                                               "Ethernet0/1            [administratively down/down]", "    unassigned",
                                               "Loopback0              [up/up]", "    FE80::2")),
    "u14 unassigned twice": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1",
                                         "Ethernet0/1            [administratively down/down]", "    unassigned",
                                         "    unassigned", "Loopback0              [up/up]", "    FE80::2")),
    "u14 nothing under": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1",
                                      "Ethernet0/1            [administratively down/down]",
                                      "Loopback0              [up/up]", "    FE80::2")),
    "u14 nothing under last": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1",
                                           "Ethernet0/1            [administratively down/down]", "    unassigned",
                                           "Loopback0              [up/up]")),
    "u14 down/up": (OK4, u14_state("down/up")),
    "u14 administratively down/up": (OK4, u14_state("administratively down/up")),
    "u14 deleted": (OK4, u14_state("deleted")),
    "u14 testing": (OK4, u14_state("testing")),
    "u14 down/down": (OK4, u14_state("down/down")),
    "u14 subnet": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1",
                               "    2001:DB8:0:1::1, subnet is 2001:DB8:0:1::/64",
                               *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 global first": (OK4, lines6("Ethernet0/0            [up/up]", "    2001:DB8:0:1::1", "    FE80::1",
                                     *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 three spaces": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "   2001:DB8:0:1::1",
                                     *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 zone": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "    FE80::1%Ethernet0/0",
                             *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 ipv4 address": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "    192.0.2.1",
                                     *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 same interface twice": (OK4, v6brief(N6[0], N6[1], N6[2], ("Ethernet0/0", "up/up", ["FE80::5"]))),
    "u14 same interface twice by Intf": (v4brief(("TenGigabitEthernet1/0/1", "192.0.2.17", "up", "up")),
                                         v6brief(("TenGigabitEthernet1/0/1", "up/up", ["FE80::17"]),
                                                 ("Te1/0/1", "up/up", ["FE80::18"]))),
    "u14 load after the first interface": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1",
                                                       "    2001:DB8:0:1::1", LOAD,
                                                       *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 no-break space line": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", " ",
                                            *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    "u14 no-break space after the state": (OK4, lines6("Ethernet0/0            [up/up] ", "    FE80::1",
                                                       *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    # X137: a name of 23 characters
    "23 one space": (v4brief(("GigabitEthernet1/0/1.23", "192.0.2.23", "up", "up")),
                     lines6("GigabitEthernet1/0/1.23 [up/up]", "    FE80::23")),
    "23 no space": (v4brief(("GigabitEthernet1/0/1.23", "192.0.2.23", "up", "up")),
                    lines6("GigabitEthernet1/0/1.23[up/up]", "    FE80::23")),
    # X136: U15, U6, M9
    "u15 empty": (OK4, ""),
    "u15 load and time only": (OK4, lines6(LOAD, TIME)),
    "u6 refused": (OK4, REFUSED),
    "u6 refused after a log line": (OK4, LOG + "\r\n" + REFUSED),
    "log line among the interfaces": (OK4, lines6("Ethernet0/0            [up/up]", "    FE80::1", "    2001:DB8:0:1::1",
                                                  LOG, *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    # X184
    "load and time before": (OK4, lines6(LOAD, TIME, *OK6.rstrip("\r\n").split("\r\n"))),
    "blank and log inside an interface": (OK4, lines6("Ethernet0/0            [up/up]", "", LOG, "    FE80::1", " \t",
                                                      "    2001:DB8:0:1::1",
                                                      *v6brief(N6[1], N6[2]).rstrip("\r\n").split("\r\n"))),
    # V19a (D77): [up/down] is read
    "up/down": (v4brief(*N4, ("Tunnel61", "unassigned", "up", "down")),
                v6brief(*N6, ("Tunnel61", "up/down", ["FE80::A8BB:CCFF:FE00:100"]))),
    # the IPv4 list not read (1a): the 0.3.0 error, nothing IPv6 sent (G10, 1f-5)
    "v4 list not read": ("Interface              IP-Address      OK? Method Status                Protocol\r\n"
                         "Ethernet0/0            192.0.2.1       YES TFTP   up                    up      \r\n"
                         "a line no layout reads\r\n", OK6),
}

# where the U14 of each case falls: (line number, the line as written, the number of other failing lines)
U14_AT: dict[str, tuple[int, str, int]] = {
    "u14 unknown lines": (4, "Some line Bogolang never saw", 1),
    "u14 address first": (1, "    FE80::9", 0),
    "u14 unassigned first": (1, "    unassigned", 0),
    # READING5: unassigned beside an address, or twice, fails the rule "exactly one V20 line, or one V21 line or
    # more" and is U14 on the interface line (4.2 Checks: "else U14 on the interface line")
    "u14 unassigned and address": (4, "Ethernet0/1            [administratively down/down]", 0),
    "u14 address and unassigned": (1, "Ethernet0/0            [up/up]", 0),
    "u14 unassigned twice": (3, "Ethernet0/1            [administratively down/down]", 0),
    "u14 nothing under": (3, "Ethernet0/1            [administratively down/down]", 0),
    "u14 nothing under last": (5, "Loopback0              [up/up]", 0),
    # READING6: the address line under an interface line that is not read has no interface line above it, and is
    # a failing line too (counted in MORE), as the via lines under a route line not read are U3 in 1b (91.7 B1)
    "u14 down/up": (4, "Ethernet0/1            [down/up]", 1),
    "u14 administratively down/up": (4, "Ethernet0/1            [administratively down/up]", 1),
    "u14 deleted": (4, "Ethernet0/1            [deleted]", 1),
    "u14 testing": (4, "Ethernet0/1            [testing]", 1),
    "u14 down/down": (4, "Ethernet0/1            [down/down]", 1),
    "u14 subnet": (3, "    2001:DB8:0:1::1, subnet is 2001:DB8:0:1::/64", 0),
    # 2026-12-14, fix round: 1 more, not 0, by ruling R3 (reversible by the owner): a D55 line, and the second line of
    # the same interface, end their block, so the address line after each counts in MORE (READING6 widened)
    "u14 global first": (2, "    2001:DB8:0:1::1", 1),
    "u14 three spaces": (3, "   2001:DB8:0:1::1", 0),
    "u14 zone": (3, "    FE80::1%Ethernet0/0", 0),
    "u14 ipv4 address": (3, "    192.0.2.1", 0),
    "u14 same interface twice": (8, "Ethernet0/0            [up/up]", 1),  # R3, as above
    "u14 same interface twice by Intf": (3, f"{'Te1/0/1':<23}[up/up]", 1),  # R3, as above
    "u14 load after the first interface": (4, LOAD, 0),
    "u14 no-break space line": (3, " ", 0),
    # 2026-12-14, merge: 1 more, not 0, by ruling READING6 (reversible by the owner): the FE80::1 line under the unread
    # interface line counts in MORE
    "u14 no-break space after the state": (1, "Ethernet0/0            [up/up] ", 1),
    "23 no space": (1, "GigabitEthernet1/0/1.23[up/up]", 1),  # READING6 for its address line
}


def ios_reader_set(case: str) -> dict[str, Any]:
    v4, v6 = READER[case]
    return {"platform": "iosxe", "device": "R1", "base": "lab", "vrfs": [],
            "files": {slug(V4): v4, slug(V6): v6}}


# --- the IOS route answers of the lab, changed -------------------------------------------------------

LAB_V6_ROUTES = read_crlf(LAB6 / "show_ipv6_route.txt")
LAB_BLUE4 = read_crlf(LAB6 / "show_ip_route_vrf_blue.txt")
LAB_BLUE6 = read_crlf(LAB6 / "show_ipv6_route_vrf_blue.txt")
RED4 = LAB_BLUE4.replace("Routing Table: BLUE", "Routing Table: RED")
RED6 = LAB_BLUE6.replace("IPv6 Routing Table - BLUE -", "IPv6 Routing Table - RED -")
RED6_GONE = "% IPv6 routing table RED does not exist\r\n"  # V15 of 1b-6: no IPv6 row
assert RED4 != LAB_BLUE4 and RED6 != LAB_BLUE6

# X175: the after side: one IPv6 route gone, one IPv6 address changed, one address added to an unassigned
# interface, one interface added and one removed (in both lists)
DEAD = "S   2001:DB8:DEAD::/48 [1/0]\r\n     via Null0, directly connected\r\n"
assert DEAD in LAB_V6_ROUTES
AFTER_V6_ROUTES = LAB_V6_ROUTES.replace(DEAD, "").replace("default - 21 entries", "default - 20 entries")
LAB_V4 = read(LAB / "R1" / "show_ip_interface_brief.txt")
LAB_V6 = read(LAB / "R1" / "show_ipv6_interface_brief.txt")
_V4L = LAB_V4.split("\r\n")  # the last item is "" (the file ends with a line end)
_V6L = LAB_V6.split("\r\n")
assert _V4L[-2].startswith("Loopback3 ") and _V6L[-4].startswith("Loopback3 "), "the lab lists end with Loopback3"
AFTER_V4 = ("\r\n".join(_V4L[:-2]) + "\r\n"
            + "Loopback7              192.0.2.107     YES TFTP   up                    up      \r\n")
AFTER_V6 = (("\r\n".join(_V6L[:-4]) + "\r\n")
            .replace("Ethernet0/0            [up/up]\r\n    unassigned",
                     "Ethernet0/0            [up/up]\r\n    FE80::5\r\n    2001:DB8::5")
            .replace("    2001:DB8:0:B::1", "    2001:DB8:0:B::9")
            + "Loopback7              [up/up]\r\n    FE80::7\r\n    2001:DB8:7::1")
assert AFTER_V6 != LAB_V6 and "Loopback3" not in AFTER_V6 and "2001:DB8:0:B::9" in AFTER_V6
# X177: an IPv4 interface change on the side that did not read IPv6
LO0_CHANGED_V4 = LAB_V4.replace("Loopback0              192.0.2.101  ", "Loopback0              192.0.2.111  ")
assert LO0_CHANGED_V4 != LAB_V4


def lab_set(files: dict[str, str | None] | None = None, vrfs: list[str] | None = None,
            platform: str = "iosxe") -> dict[str, Any]:
    return {"platform": platform, "device": "R1", "base": "lab", "vrfs": vrfs or [], "files": files or {}}


IOS_SETS: dict[str, dict[str, Any]] = {
    "lab": lab_set(),
    "lab ios": lab_set(platform="ios"),
    "lab BLUE": lab_set(vrfs=["BLUE"]),
    "lab BLUE RED": lab_set({slug("show ip route vrf RED"): RED4, slug("show ipv6 route vrf RED"): RED6},
                            vrfs=["BLUE", "RED"]),
    "lab BLUE RED, RED has no IPv6 table": lab_set({slug("show ip route vrf RED"): RED4,
                                                    slug("show ipv6 route vrf RED"): RED6_GONE}, vrfs=["BLUE", "RED"]),
    "lab BLUE RED, BLUE IPv6 refused": lab_set({slug("show ip route vrf RED"): RED4,
                                                slug("show ipv6 route vrf BLUE"): REFUSED,
                                                slug("show ipv6 route vrf RED"): RED6}, vrfs=["BLUE", "RED"]),
    "lab IPv6 routes refused": lab_set({slug(R6): REFUSED}),
    "lab IPv6 routes refused BLUE": lab_set({slug(R6): REFUSED}, vrfs=["BLUE"]),
    # X165: the global IPv6 table read, the interface list not read (U14 on line 5), vrfs=["BLUE"]
    "lab IPv6 list U14 BLUE": lab_set({slug(V6): LAB_V6.replace("    2001:DB8:0:A::1",
                                                                "    2001:DB8:0:A::1, subnet is 2001:DB8:0:A::/64")},
                                      vrfs=["BLUE"]),
    "lab no IPv6 list file": lab_set({slug(V6): None}),
    "lab after X175": lab_set({slug(R6): AFTER_V6_ROUTES, slug(V4): AFTER_V4, slug(V6): AFTER_V6}),
    "lab Loopback0 changed, IPv6 refused": lab_set({slug(V4): LO0_CHANGED_V4, slug(R6): REFUSED}),
    "lab Loopback0 changed": lab_set({slug(V4): LO0_CHANGED_V4}),
    "lab BLUE IPv6 refused": lab_set({slug(R6): REFUSED}, vrfs=["BLUE"]),
    "vrfg R1": {"platform": "iosxe", "device": "R1", "base": "vrfg:R1", "vrfs": [], "files": {}},
    "vrfg R1 BLUE": {"platform": "iosxe", "device": "R1", "base": "vrfg:R1", "vrfs": ["BLUE"], "files": {}},
    "vrfg R2 ios": {"platform": "ios", "device": "R2", "base": "vrfg:R2", "vrfs": [], "files": {}},
}
for _case in READER:
    IOS_SETS[f"reader {_case}"] = ios_reader_set(_case)

# --- Junos ------------------------------------------------------------------------------------------

J_BASE_IF = read(VRFG / "sw1" / "show_interfaces_terse_display_xml.txt")
FEC0 = "fec0::a:0:0:4/64"
assert FEC0 in J_BASE_IF
J_IF_V4_IN_INET6 = J_BASE_IF.replace(FEC0, "192.0.2.1/24")  # X186: an inet6 ifa-local that is not IPv6
J_IF_129 = J_BASE_IF.replace(FEC0, "2001:db8::1/129")
J_ROUTES_NO_INET6 = re.sub(r"<route-table>\s*<table-name>inet6\.0</table-name>.*?</route-table>\s*", "",
                           read(VRFG / "sw1" / "show_route_active_path_display_xml.txt"), flags=re.DOTALL)
assert "inet6.0" not in J_ROUTES_NO_INET6
VRF6 = LAB / "vrf6" / "SW1"


def j_set(files: dict[str, str | None] | None = None, vrfs: list[str] | None = None) -> dict[str, Any]:
    return {"platform": "junos", "device": "sw1", "base": "vrfg:sw1", "vrfs": vrfs or [], "files": files or {}}


JUNOS_SETS: dict[str, dict[str, Any]] = {
    "j": j_set(),
    "j BLUE": j_set(vrfs=["BLUE"]),
    "j BOGO-A": j_set({slug(P1.cmd4("BOGO-A")): P1.F2, slug(P1.cmd6("BOGO-A")): P1.V6_A}, vrfs=["BOGO-A"]),
    "j lab BOGO-A BOTH46": j_set({p.name: read(p) for p in sorted(VRF6.iterdir())}, vrfs=["BOGO-A", "BOTH46"]),
    "j no inet6.0": j_set({slug(J_ROUTES): J_ROUTES_NO_INET6}),
    "j no inet6.0, bad inet6, BOGO-A": j_set({slug(J_ROUTES): J_ROUTES_NO_INET6, slug(J_IF): J_IF_V4_IN_INET6,
                                              slug(P1.cmd4("BOGO-A")): P1.F2, slug(P1.cmd6("BOGO-A")): P1.V6_A},
                                             vrfs=["BOGO-A"]),
    "j bad inet6 BOGO-A": j_set({slug(J_IF): J_IF_V4_IN_INET6, slug(P1.cmd4("BOGO-A")): P1.F2,
                                 slug(P1.cmd6("BOGO-A")): P1.V6_A}, vrfs=["BOGO-A"]),
    "j inet6 /129": j_set({slug(J_IF): J_IF_129}),
    "j X152": j_set({slug(P1.JLLDP): P1.J_X152}),
    "j X152 no inet6.0": j_set({slug(P1.JLLDP): P1.J_X152, slug(J_ROUTES): J_ROUTES_NO_INET6}),
    "j X188": j_set({slug(P1.JLLDP): P1.J_X188}),
    "j v4 then v6": j_set({slug(P1.JLLDP): P1.J_V4_THEN_V6}),
    "j link-local only": j_set({slug(P1.JLLDP): P1.J_X152_LL}),
    # X191: no inet6.0 and the configuration not read (its saved answer missing: the 0.3.0 error)
    "j no inet6.0, configuration not read": j_set({slug(J_ROUTES): J_ROUTES_NO_INET6, slug(J_CONFIG): None}),
}

# --- nxos, asa, aireos: IPv6 answers wait in the folder, so a command sent would show in the record --------

IPV6_BAIT = {slug(R6): LAB_V6_ROUTES, slug(V6): LAB_V6, slug("show ipv6 route vrf BLUE"): LAB_BLUE6}
OTHER_SETS: dict[str, dict[str, Any]] = {
    "nxos": {"platform": "nxos", "device": "N1", "base": "vrfg:N1", "vrfs": [], "files": dict(IPV6_BAIT)},
    "nxos BLUE": {"platform": "nxos", "device": "N1", "base": "vrfg:N1", "vrfs": ["BLUE"], "files": dict(IPV6_BAIT)},
    "asa": {"platform": "asa", "device": "FW1", "base": "vrfg:FW1", "vrfs": [], "files": dict(IPV6_BAIT)},
    "aireos": {"platform": "aireos", "device": "W1", "base": "tables:wlc-clean", "vrfs": [], "files": dict(IPV6_BAIT)},
}

SETS: dict[str, dict[str, Any]] = {**IOS_SETS, **JUNOS_SETS, **OTHER_SETS}


def files_of(name: str) -> dict[str, str]:
    """slug file name -> text of an answer set, the base with its changes."""
    s = SETS[name]
    out = base_files(s["base"])
    for k, v in s["files"].items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = v
    return out


def write_set(root: Path, name: str) -> Path:
    """Write the answer set into root/<device>/ and give that folder."""
    folder = root / SETS[name]["device"]
    folder.mkdir(parents=True, exist_ok=True)
    for k, v in files_of(name).items():
        with open(folder / k, "w", encoding="utf-8", newline="") as f:
            f.write(v)
    return folder
