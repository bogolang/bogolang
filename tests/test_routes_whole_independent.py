"""Independent tests of DESIGN.md 90.61: routes read whole or not at all.

Written from the contract only (DESIGN.md 90.61), by a worker who never read the code under test. The
builder may not edit this file: a disagreement goes to the orchestrator with both readings.

Each test carries the number of its case (X1 to X61, section 4). Cases of unchanged behaviour (X1, X2,
X21, X27, X30, X33, X36, X44, X48, X49, X53, X56 to X58, X60, X61 and the rows half of X51) pass
today; the cases of new behaviour fail today. X52 (every saved answer of the repository) belongs to
the builder's test file (section 4); X54 checks only that the conformance case exists.

Nothing is contacted: every read is a saved answer under BOGO_REPLAY. Answers use the ranges kept for
documents, but the copies of tests/vrf_golden, which are read as they are.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import pytest
import textfsm

from bogolang import device, platforms
from bogolang.device import Device, ssh
from bogolang.net import IP
from bogolang.routes import routes
from bogolang.snapshot import load_snapshot, snapshot

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
GOLDEN = TESTS / "vrf_golden"

R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("192.0.2.102"), platform="ios")
N1 = Device(name="N1", ip=IP("192.0.2.105"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.106"), platform="asa")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")

IOS_CMD, ASA_CMD = "show ip route", "show route"
JUNOS_CMD = "show route active-path | display xml"
SNAP = " snapshot() returned nothing."

# --- the answers ----------------------------------------------------------------------------------

LEGEND_OLD = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       N1 - OSPF NSSA external type 1, N2 - OSPF NSSA external type 2
       E1 - OSPF external type 1, E2 - OSPF external type 2
       i - IS-IS, su - IS-IS summary, L1 - IS-IS level-1, L2 - IS-IS level-2
       ia - IS-IS inter area, * - candidate default, U - per-user static route
       o - ODR, P - periodic downloaded static route, H - NHRP, l - LISP
       a - application route
       + - replicated route, % - next hop override, p - overrides from PfR"""

LEGEND_NEW = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       N1 - OSPF NSSA external type 1, N2 - OSPF NSSA external type 2
       E1 - OSPF external type 1, E2 - OSPF external type 2, m - OMP
       n - NAT, Ni - NAT inside, No - NAT outside, Nd - NAT DIA
       i - IS-IS, su - IS-IS summary, L1 - IS-IS level-1, L2 - IS-IS level-2
       ia - IS-IS inter area, * - candidate default, U - per-user static route
       H - NHRP, G - NHRP registered, g - NHRP registration summary
       o - ODR, P - periodic downloaded static route, l - LISP
       a - application route
       + - replicated route, % - next hop override, p - overrides from PfR
       & - replicated local route overrides by connected"""

GATEWAY = "Gateway of last resort is 192.0.2.1 to network 0.0.0.0"

# X1: every known kind
FULL = [
    "S*    0.0.0.0/0 [1/0] via 192.0.2.1",
    "      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks",
    "C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0",
    "L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0",
    "      198.51.100.0/24 is variably subnetted, 4 subnets, 3 masks",
    "O        198.51.100.0/26 [110/2] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0",
    "O IA     198.51.100.64/26 [110/20] via 192.0.2.2, 00:01:02, GigabitEthernet0/0/0",
    "                      [110/20] via 192.0.2.3, 00:01:02, GigabitEthernet0/0/0",
    "O E2     198.51.100.128/25 ",
    "           [110/20] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0",
    "D        198.51.100.0/24 is a summary, 00:12:01, Null0",
    "      203.0.113.0/28 is subnetted, 2 subnets",
    "C        203.0.113.0 is directly connected, GigabitEthernet0/0/2",
    "S        203.0.113.16 [1/0] via 192.0.2.1",
    "i L2     203.0.113.64/26",
    "           [115/20] via 192.0.2.4, 1w2d, GigabitEthernet0/0/1",
    "B        203.0.113.128/25 [20/0] via 192.0.2.1, 1w2d",
]
FULL_ROWS = [
    ["0.0.0.0/0", "S", "192.0.2.1", "", 1, 0],
    ["192.0.2.0/24", "C", "None", "GigabitEthernet0/0/0", 0, 0],
    ["192.0.2.10/32", "L", "None", "GigabitEthernet0/0/0", 0, 0],
    ["198.51.100.0/26", "O", "192.0.2.2", "GigabitEthernet0/0/0", 110, 2],
    ["198.51.100.64/26", "O IA", "192.0.2.2", "GigabitEthernet0/0/0", 110, 20],
    ["198.51.100.64/26", "O IA", "192.0.2.3", "GigabitEthernet0/0/0", 110, 20],
    ["198.51.100.128/25", "O E2", "192.0.2.2", "GigabitEthernet0/0/0", 110, 20],
    ["198.51.100.0/24", "D", "None", "Null0", 0, 0],  # as today: a summary gets no distance
    ["203.0.113.0/28", "C", "None", "GigabitEthernet0/0/2", 0, 0],
    ["203.0.113.16/28", "S", "192.0.2.1", "", 1, 0],
    ["203.0.113.64/26", "i L2", "192.0.2.4", "GigabitEthernet0/0/1", 115, 20],
    ["203.0.113.128/25", "B", "192.0.2.1", "", 20, 0],
]

GOOD_A = "O        203.0.113.0/24 [110/2] via 192.0.2.2, 00:01:02, GigabitEthernet0/0/1"
GOOD_B = "C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0"
ROW_A = ["203.0.113.0/24", "O", "192.0.2.2", "GigabitEthernet0/0/1", 110, 2]
ROW_B = ["192.0.2.0/24", "C", "None", "GigabitEthernet0/0/0", 0, 0]

L_X3 = "B  +     198.51.100.64/26 [20/0] via 192.0.2.1, 1w2d"
L_X4 = "O   %    203.0.113.0/24 [110/1001] via 192.0.2.5, 01:02:03, Tunnel0"
L_X5 = "m &      198.51.100.64/26 [251/0] via 192.0.2.9, 1d02h"
L_NET = "B        198.51.100.64/26"

CARET = "                         ^\n% Invalid input detected at '^' marker."
LOG_IOS = "*Dec  8 10:01:02.345: %LINK-3-UPDOWN: Interface GigabitEthernet0/0/1, changed state to up"
LOG_NXOS = "2026 Dec  8 10:01:02 N1 %ETHPORT-5-IF_UP: Interface Ethernet1/1 is up in mode access"
LOG_ASA = "Dec 08 2026 10:01:02: %ASA-4-411001: Line protocol on Interface inside, changed state to up"

NXOS_HEAD = """\
IP Route Table for VRF "{vrf}"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>
"""
NXOS_ROUTES = [
    "0.0.0.0/0, ubest/mbest: 1/0",
    "    *via 192.0.2.1, [1/0], 3w2d, static",
    "198.51.100.0/24, ubest/mbest: 2/0",
    "    *via 192.0.2.2, Eth1/1, [110/41], 2d01h, ospf-1, intra",
    "    *via 192.0.2.3, Eth1/2, [110/41], 2d01h, ospf-1, intra",
]
NXOS_ROWS = [
    ["0.0.0.0/0", "static", "192.0.2.1", "", 1, 0],
    ["198.51.100.0/24", "ospf-1 intra", "192.0.2.2", "Eth1/1", 110, 41],
    ["198.51.100.0/24", "ospf-1 intra", "192.0.2.3", "Eth1/2", 110, 41],
]

ASA_HEAD = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       * - candidate default, U - per-user static route, o - ODR
       P - periodic downloaded static route, + - replicated route

Gateway of last resort is 198.51.100.1 to network 0.0.0.0
"""
ASA_ROUTES = [
    "S*       0.0.0.0 0.0.0.0 [1/0] via 198.51.100.1, outside",
    "C        192.0.2.0 255.255.255.0 is directly connected, inside",
    "S        203.0.113.0 255.255.255.0 [1/0] via 192.0.2.2, inside",
]
ASA_ROWS = [
    ["0.0.0.0/0", "S", "198.51.100.1", "outside", 1, 0],
    ["192.0.2.0/24", "C", "None", "inside", 0, 0],
    ["203.0.113.0/24", "S", "192.0.2.2", "inside", 1, 0],
]


def ios(lines: list[str], legend: str = LEGEND_OLD, gateway: str = GATEWAY) -> str:
    """Legend (9 lines), blank, Gateway (line 11), blank, the routes from line 13."""
    return legend + "\n\n" + gateway + "\n\n" + "\n".join(lines) + "\n"


def nxos(lines: list[str], vrf: str = "default") -> str:
    """Header (5 lines), blank, the routes from line 7."""
    return NXOS_HEAD.format(vrf=vrf) + "\n" + "\n".join(lines) + "\n"


def asa(lines: list[str]) -> str:
    """Legend (5 lines), blank, Gateway (line 6), blank, the routes from line 8."""
    return ASA_HEAD + "\n" + "\n".join(lines) + "\n"


def junos_xml(rts: str, table: str = "inet.0") -> str:
    return ('<rpc-reply xmlns:junos="http://xml.juniper.net/junos/24.4R1/junos">\n'
            '    <route-information xmlns="http://xml.juniper.net/junos/24.4R1/junos-routing">\n'
            f'        <route-table>\n            <table-name>{table}</table-name>\n{rts}'
            '        </route-table>\n    </route-information>\n    <cli>\n        <banner></banner>\n'
            '    </cli>\n</rpc-reply>\n')


def rt(dest: str | None, entry: bool = True) -> str:
    d = "" if dest is None else f"                <rt-destination>{dest}</rt-destination>\n"
    e = ("                <rt-entry>\n                    <active-tag>*</active-tag>\n"
         "                    <protocol-name>Static</protocol-name>\n                    <preference>5</preference>\n"
         "                    <nh><to>192.0.2.1</to><via>ge-0/0/1.0</via></nh>\n"
         "                </rt-entry>\n") if entry else ""
    return f'            <rt junos:style="brief">\n{d}{e}            </rt>\n'


# --- helpers --------------------------------------------------------------------------------------

def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def put(root: Path, name: str, command: str, text: str) -> Path:
    (root / name).mkdir(parents=True, exist_ok=True)
    p = root / name / f"{slug(command)}.txt"
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


def saved(root: Path | str, name: str, command: str) -> str:
    return str(Path(root) / name / (slug(command) + ".txt"))


def n_of(text: str, line: str) -> int:
    """N of 2.5: the line number from 1, with str.splitlines() of the answer as received."""
    found = [i + 1 for i, x in enumerate(text.splitlines()) if x == line]
    assert len(found) == 1, f"the test answer must hold {line!r} once"
    return found[0]


def shown(line: str) -> str:
    """LINE of 2.5: spaces at the end removed, in front kept, cut at 120 with ... after a cut one."""
    s = line.rstrip()
    return s if len(s) <= 120 else s[:120] + "..."


def more(k: int) -> str:
    return "" if k == 0 else f", and {k} more"


def tail(command: str) -> str:
    return (" A table read without it could lack routes, so no table is given. This version of Bogolang does "
            "not read this form of line. The whole answer is the .text of s.show(\"" + command + "\") on a "
            "session from ssh(d).")


def suffix(root: Path | str, name: str, command: str) -> str:
    return f" Under --replay this answer is the saved file {saved(root, name, command)}."


def m1(d: Device, c: str, n: int, line: str, k: int = 0) -> str:
    return f"{d.name} answered '{c}' with a line the known layout cannot read, line {n}: '{shown(line)}'{more(k)}." + tail(c)


def m2(d: Device, c: str, n: int, line: str, rest: str, k: int = 0) -> str:
    return (f"{d.name} answered '{c}' with a route line the known layout reads only in part, line {n}: "
            f"'{shown(line)}'{more(k)}. Its end '{rest}' is not read." + tail(c))


def m3(d: Device, c: str, n: int, line: str, k: int = 0) -> str:
    return f"{d.name} answered '{c}' with a network line that no route line follows, line {n}: '{shown(line)}'{more(k)}." + tail(c)


def m4(d: Device, c: str, n: int, line: str, k: int = 0) -> str:
    return f"{d.name} answered '{c}' with a via line under no network, line {n}: '{shown(line)}'{more(k)}." + tail(c)


def m5(d: Device, c: str, n: int, line: str, k: int = 0) -> str:
    return (f"{d.name} answered '{c}' with a route that has no mask and no 'is subnetted' line above it, line {n}: "
            f"'{shown(line)}'{more(k)}." + tail(c))


def m6(d: Device, c: str, first: str | None) -> str:
    said = "It said nothing." if first is None else f"It said: '{first}'."
    return (f"{d.name} did not answer '{c}' with a whole routing table: it holds no line 'Gateway of last resort', "
            f"and it is not the answer of a device with no IP routing. {said} A table read from it could lack "
            "routes, so no table is given. Read it again.")


def m7(d: Device, c: str, n: int, line: str, k: int = 0) -> str:
    return (f"{d.name} answered '{c}' with a route whose network Bogolang cannot read as a subnet, line {n}: "
            f"'{shown(line)}'{more(k)}." + tail(c))


def m8(d: Device, c: str, table: str, dest: str) -> str:
    return (f"{d.name} answered '{c}' with a route of the table {table} that Bogolang cannot read, destination "
            f"'{dest}'. A table read without it could lack routes, so no table is given.")


def m9(d: Device, c: str, n: int, line: str) -> str:
    return (f"warning: {d.name} printed a log message inside its answer to '{c}', line {n}; it is not part of the "
            f"table: '{shown(line)}'")


def m10(c: str, platform: str, n: int, line: str) -> str:
    return (f"The known layout for '{c}' on platform {platform} cannot read this answer, line {n}: '{shown(line)}'. "
            ".text and .lines hold the raw output.")


def route_list(t: Any) -> list[list[Any]]:
    return [[str(r.net), r.protocol, str(r.next_hop), r.interface, r.distance, r.metric] for r in t]


def rows() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def refused(fn: Callable[[], Any]) -> str:
    """2.3: each failure is a ValueError, not a VrfError. Returns its words."""
    try:
        got = fn()
    except ValueError as e:
        assert type(e).__name__ != "VrfError", f"expected a plain ValueError, got VrfError: {e}"
        return str(e)
    pytest.fail(f"expected ValueError, the call returned {got!r}")


def warnings_of(err: str) -> list[str]:
    return [x for x in err.splitlines() if x.startswith("warning:")]


def m33_u8(folder: Path, d: Device = R1, vrf: str = "") -> str:
    """DESIGN.md 91.2 section 10, item 6: a 0.3.0 replay folder gives the IPv4 table, U8 and M33 (step 1b)."""
    c = f"show ipv6 route vrf {vrf}" if vrf else "show ipv6 route"
    of = f" of the vrf '{vrf}'" if vrf else ""
    path = folder / d.name / (re.sub(r"[^a-z0-9]+", "_", c.lower()) + ".txt")
    return (f"warning: {d.name}: the IPv6 routing table{of} was not read: there is no saved answer for '{c}' under "
            f"--replay (the file needed is {path}; save the answers again with --save-replay to see the IPv6 routes). "
            "The IPv4 table is given; an IPv6 lookup on it is an error.")


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "answers"
    shutil.copytree(GOLDEN / "answers", folder)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.delenv("NTC_TEMPLATES_DIR", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-08T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def read_ios(replay: Path, text: str, d: Device = R1) -> str:
    put(replay, d.name, IOS_CMD, text)
    return refused(lambda: routes(d))


def test_log_lines_of_this_file_are_log_messages() -> None:
    # K7: the log lines used below are log messages by platforms.LOG_MESSAGE (a check of the test itself)
    for line in (LOG_IOS, LOG_NXOS, LOG_ASA):
        assert re.match(platforms.LOG_MESSAGE, line), line


# === X1, X2: unchanged ===========================================================================

@pytest.mark.parametrize("legend", [LEGEND_OLD, LEGEND_NEW], ids=["legend-16", "legend-17"])
def test_X1_full_table_every_known_kind(replay: Path, capsys: pytest.CaptureFixture[str], legend: str) -> None:
    put(replay, "R1", IOS_CMD, ios(FULL, legend=legend))
    assert route_list(routes(R1)) == FULL_ROWS
    assert rows() == [["R1", IOS_CMD, True, ""]]
    assert warnings_of(capsys.readouterr().err) == [m33_u8(replay)]


def test_X2_unknown_code_in_a_usual_shape(replay: Path) -> None:
    put(replay, "R1", IOS_CMD, ios([GOOD_B, "Z        198.51.100.0/24 [1/0] via 192.0.2.1"]))
    assert route_list(routes(R1)) == [ROW_B, ["198.51.100.0/24", "Z", "192.0.2.1", "", 1, 0]]


# === X3 to X15: lines refused on ios and iosxe ===================================================

@pytest.mark.parametrize("case, bad", [("X3", L_X3), ("X4", L_X4), ("X5", L_X5)])
def test_X3_X4_X5_flag_after_spaces(replay: Path, case: str, bad: str) -> None:
    text = ios([GOOD_A, bad, GOOD_B])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, bad) + suffix(replay, "R1", IOS_CMD)


def test_X6_static_then_directly_connected(replay: Path) -> None:
    cont = "                is directly connected, Dialer1"
    text = ios(["S*    0.0.0.0/0 [1/0] via 192.0.2.1", cont, GOOD_B])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, cont) + suffix(replay, "R1", IOS_CMD)


def test_X7_two_directly_connected_lines(replay: Path) -> None:
    cont = "                         is directly connected, GigabitEthernet0/0/2"
    text = ios(["S        198.51.100.0/24 is directly connected, GigabitEthernet0/0/1", cont, GOOD_A])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, cont) + suffix(replay, "R1", IOS_CMD)


def test_X8_line_cut_in_two(replay: Path) -> None:
    text = ios(["O        203.0.113.0/24 [110/2] via 192.0.2.2, 00:01:02, GigabitEthe", "rnet0/0/1", GOOD_B])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, "rnet0/0/1") + suffix(replay, "R1", IOS_CMD)


def test_X9_line_cut_before_its_via(replay: Path) -> None:
    first = "B        198.51.100.64/26 [20/0]"
    text = ios([GOOD_B, first, " via 192.0.2.1, 1d00h", GOOD_A])
    assert read_ios(replay, text) == m2(R1, IOS_CMD, 14, first, "[20/0]", 1) + suffix(replay, "R1", IOS_CMD)


def test_X10_ipv6_route_in_an_ipv4_answer(replay: Path) -> None:
    first = "B   2001:DB8:1::/48 [20/0]"
    text = ios([GOOD_B, first, "     via 2001:DB8::1", GOOD_A])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, first, 1) + suffix(replay, "R1", IOS_CMD)


def test_X11_ipv4_route_with_an_ipv6_next_hop(replay: Path) -> None:
    bad = "B        198.51.100.0/24 [20/0] via 2001:DB8::1, 1d00h"
    text = ios([GOOD_B, bad, GOOD_A])
    assert read_ios(replay, text) == (m2(R1, IOS_CMD, 14, bad, "[20/0] via 2001:DB8::1, 1d00h")
                                      + suffix(replay, "R1", IOS_CMD))


def test_X12_network_alone_then_a_route_line(replay: Path) -> None:
    text = ios([GOOD_B, L_NET, GOOD_A])
    assert read_ios(replay, text) == m3(R1, IOS_CMD, 14, L_NET) + suffix(replay, "R1", IOS_CMD)


def test_X13_network_alone_as_the_last_line(replay: Path) -> None:
    text = ios([GOOD_A, GOOD_B, L_NET])
    assert read_ios(replay, text) == m3(R1, IOS_CMD, 15, L_NET) + suffix(replay, "R1", IOS_CMD)


def test_X14_via_line_as_the_first_route(replay: Path) -> None:
    via = "                      [110/3] via 192.0.2.3, 00:01:02, GigabitEthernet0/0/1"
    text = ios([via, GOOD_A])
    assert read_ios(replay, text) == m4(R1, IOS_CMD, 13, via) + suffix(replay, "R1", IOS_CMD)


def test_X15_via_line_just_after_a_subnetted_header(replay: Path) -> None:
    via = "                      [110/3] via 192.0.2.3, 00:01:02, GigabitEthernet0/0/1"
    text = ios([GOOD_A, "      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks", via, GOOD_B])
    assert read_ios(replay, text) == m4(R1, IOS_CMD, 15, via) + suffix(replay, "R1", IOS_CMD)


# === X16 to X20: log messages ====================================================================

def test_X16_log_between_two_routes(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = ios([GOOD_A, LOG_IOS, GOOD_B])
    put(replay, "R1", IOS_CMD, text)
    assert route_list(routes(R1)) == [ROW_A, ROW_B]
    assert warnings_of(capsys.readouterr().err) == [m9(R1, IOS_CMD, 14, LOG_IOS), m33_u8(replay)]
    assert rows() == [["R1", IOS_CMD, True, ""]]


def test_X17_log_between_a_network_line_and_its_via(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = ios(["O E2     198.51.100.128/25", LOG_IOS, "           [110/20] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0"])
    put(replay, "R1", IOS_CMD, text)
    assert route_list(routes(R1)) == [["198.51.100.128/25", "O E2", "192.0.2.2", "GigabitEthernet0/0/0", 110, 20]]
    assert warnings_of(capsys.readouterr().err) == [m9(R1, IOS_CMD, 14, LOG_IOS), m33_u8(replay)]


def test_X18_log_inside_the_legend(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lines = LEGEND_OLD.splitlines()
    legend = "\n".join(lines[:3] + [LOG_IOS] + lines[3:])
    put(replay, "R1", IOS_CMD, ios([GOOD_A, GOOD_B], legend=legend))
    assert route_list(routes(R1)) == [ROW_A, ROW_B]
    assert warnings_of(capsys.readouterr().err) == [m9(R1, IOS_CMD, 4, LOG_IOS), m33_u8(replay)]


def test_X19_log_inside_a_vrf_answer(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    blue = (GOLDEN / "answers" / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
    lines = blue.splitlines()
    text = "\n".join(lines[:7] + [LOG_IOS] + lines[7:]) + "\n"
    put(replay, "R1", "show ip route vrf BLUE", text)
    assert len(routes(R1, vrf="BLUE")) == 3
    assert warnings_of(capsys.readouterr().err) == [m9(R1, "show ip route vrf BLUE", 8, LOG_IOS),
                                                    m33_u8(replay, vrf="BLUE")]


def test_X20_log_that_cuts_a_route_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Q8: the exact texts
    piece1 = "O        203.0.113.0/24 [110/2] via 198.51.100.2, 00:0"
    log = ("*Dec  8 10:00:00.123: %LINEPROTO-5-UPDOWN: Line protocol on Interface GigabitEthernet0/0/2, "
           "changed state to up")
    piece2 = "1:02, GigabitEthernet0/0/1"
    assert re.match(platforms.LOG_MESSAGE, log)
    text = ios([GOOD_B, piece1, log, piece2])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 16, piece2) + suffix(replay, "R1", IOS_CMD)
    assert warnings_of(capsys.readouterr().err) == [m9(R1, IOS_CMD, 15, log)]


# === X21, X22: refusal lines ======================================================================

def test_X21_caret_and_refusal_first_then_a_table(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Q11: the record row and the warning of today, word for word
    legend = ("Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP\n"
              "       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area")
    put(replay, "R1", IOS_CMD, CARET + "\n\n" + ios([GOOD_A, GOOD_B], legend=legend))
    assert route_list(routes(R1)) == [ROW_A, ROW_B]
    error = ("% Invalid input detected at '^' marker. Codes: L - local, C - connected, S - static, R - RIP, "
             "M - mobile, B - BGP D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area")
    assert warnings_of(capsys.readouterr().err) == [f"warning: R1 refused 'show ip route': {error}", m33_u8(replay)]
    assert rows() == [["R1", IOS_CMD, False, error]]


def test_X22_refusal_line_in_the_middle(replay: Path) -> None:
    bad = "% Invalid input detected at '^' marker."
    text = ios([GOOD_A, bad, GOOD_B])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, bad) + suffix(replay, "R1", IOS_CMD)


# === X23 to X32: whole answers ===================================================================

def test_X23_no_gateway_line(replay: Path) -> None:
    text = LEGEND_OLD + "\n\n" + GOOD_A + "\n" + GOOD_B + "\n"
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 11, GOOD_A, 1) + suffix(replay, "R1", IOS_CMD)


def test_X24_the_legend_only(replay: Path) -> None:
    first = "Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP"
    assert read_ios(replay, LEGEND_OLD + "\n") == m6(R1, IOS_CMD, first) + suffix(replay, "R1", IOS_CMD)


def test_X25_an_empty_answer(replay: Path) -> None:
    assert read_ios(replay, "") == m6(R1, IOS_CMD, None) + suffix(replay, "R1", IOS_CMD)


def test_X26_maskless_line_after_a_host_route_no_header(replay: Path) -> None:
    bad = "C        192.0.2.0 is directly connected, GigabitEthernet0/0/0"
    text = ios(["L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0", bad])
    assert read_ios(replay, text) == m5(R1, IOS_CMD, 14, bad) + suffix(replay, "R1", IOS_CMD)


def test_X27_maskless_lines_under_is_subnetted(replay: Path) -> None:
    put(replay, "R1", IOS_CMD, ios(["      203.0.113.0/28 is subnetted, 2 subnets",
                                    "C        203.0.113.0 is directly connected, GigabitEthernet0/0/2",
                                    "S        203.0.113.16 [1/0] via 192.0.2.1"]))
    assert route_list(routes(R1)) == [["203.0.113.0/28", "C", "None", "GigabitEthernet0/0/2", 0, 0],
                                      ["203.0.113.16/28", "S", "192.0.2.1", "", 1, 0]]


def test_X28_maskless_line_with_a_next_hop_vrf(replay: Path) -> None:
    bad = "S        203.0.113.32 [1/0] via 192.0.2.1 (red), 00:01:02, GigabitEthernet0/0/1"
    text = ios(["      203.0.113.0/27 is subnetted, 2 subnets",
                "S        203.0.113.0 [1/0] via 192.0.2.1", bad])
    assert read_ios(replay, text) == (m2(R1, IOS_CMD, 15, bad, "(red), 00:01:02, GigabitEthernet0/0/1")
                                      + suffix(replay, "R1", IOS_CMD))


def test_X29_more_prompt_left_in_the_text(replay: Path) -> None:
    text = ios([GOOD_A, "--More--", GOOD_B])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, "--More--") + suffix(replay, "R1", IOS_CMD)


NO_ROUTING = [
    "Default gateway is 192.0.2.1\n\nHost               Gateway           Last Use    Total Uses  Interface\n"
    "ICMP redirect cache is empty\n",
    "Default gateway is 192.0.2.1\n\nHost               Gateway           Last Use    Total Uses  Interface\n"
    "198.51.100.7       192.0.2.2         0:01        3           Vlan10\n"
    "203.0.113.9        192.0.2.2         0:05        12          Vlan10\n",
    "Load for five secs: 1%/0%; one minute: 1%; five minutes: 1%\nTime source is NTP, 10:01:02.345 WAT Tue Dec 8 2026\n\n"
    "Default gateway is 192.0.2.1\n\nHost               Gateway           Last Use    Total Uses  Interface\n"
    "ICMP redirect cache is empty\n",
]


@pytest.mark.parametrize("text", NO_ROUTING, ids=["empty-cache", "two-rows", "load-for"])
def test_X30_device_with_no_ip_routing(replay: Path, capsys: pytest.CaptureFixture[str], text: str) -> None:
    put(replay, "R2", IOS_CMD, text)
    assert repr(routes(R2)) == "RouteTable(0 routes)"
    assert warnings_of(capsys.readouterr().err) == [m33_u8(replay, R2)]
    assert rows() == [["R2", IOS_CMD, True, ""]]


def test_X31_default_gateway_then_a_route_line(replay: Path) -> None:
    # Q1: not K9 as a whole, so line 1 is unknown and first; the route line is the 1 more
    text = "Default gateway is 192.0.2.1\n\nC        198.51.100.0/24 is directly connected, Vlan1\n"
    assert read_ios(replay, text, R2) == (m1(R2, IOS_CMD, 1, "Default gateway is 192.0.2.1", 1)
                                          + suffix(replay, "R2", IOS_CMD))


def test_X32_two_tables_in_one_answer(replay: Path) -> None:
    # Q2: the exact eleven lines; line 6 known (K3), line 7 named, line 9 the 1 more
    text = ("Codes: C - connected\n\nGateway of last resort is not set\n\n"
            "O        203.0.113.0/24 [110/2] via 192.0.2.2, 1d, Gi0/0\n"
            "Routing Table: red\nCodes: L - local\n\nGateway of last resort is not set\n\n"
            "C        198.51.100.0/24 is directly connected, Gi0/2\n")
    assert len(text.splitlines()) == 11
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 7, "Codes: L - local", 1) + suffix(replay, "R1", IOS_CMD)


def test_X33_routing_table_line_with_a_space_in_front(replay: Path) -> None:
    blue = (GOLDEN / "answers" / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
    put(replay, "R1", "show ip route vrf BLUE", blue.replace("Routing Table: BLUE", " Routing Table: BLUE"))
    assert len(routes(R1, vrf="BLUE")) == 3


# === X34 to X41: asa, nxos, junos =================================================================

ASA_NAME = "S        branch-net 255.255.0.0 [1/0] via 192.0.2.2, inside"


def test_X34_asa_name_in_place_of_an_address(replay: Path) -> None:
    put(replay, "FW1", ASA_CMD, asa([ASA_ROUTES[0], ASA_NAME, ASA_ROUTES[1]]))
    assert refused(lambda: routes(FW1)) == m7(FW1, ASA_CMD, 9, ASA_NAME) + suffix(replay, "FW1", ASA_CMD)


def test_X35_ios_maskless_first_route_no_header(replay: Path) -> None:
    bad = "S        203.0.113.16 [1/0] via 192.0.2.1"
    text = ios([bad, GOOD_A])
    assert read_ios(replay, text) == m5(R1, IOS_CMD, 13, bad) + suffix(replay, "R1", IOS_CMD)


def test_X36_nxos_route_not_found(replay: Path) -> None:
    put(replay, "N1", IOS_CMD, nxos(["Route not found"]))
    assert repr(routes(N1)) == "RouteTable(0 routes)"


def test_X37_nxos_via_line_before_any_network_line(replay: Path) -> None:
    via = "    *via 192.0.2.9, [1/0], 3w2d, static"
    put(replay, "N1", IOS_CMD, nxos([via] + NXOS_ROUTES))
    assert refused(lambda: routes(N1)) == m7(N1, IOS_CMD, 7, via) + suffix(replay, "N1", IOS_CMD)


NXOS_BAD = "this line is not a route"


def test_X38_nxos_unknown_line(replay: Path) -> None:
    put(replay, "N1", IOS_CMD, nxos(NXOS_ROUTES[:2] + [NXOS_BAD] + NXOS_ROUTES[2:]))
    assert refused(lambda: routes(N1)) == m10(IOS_CMD, "nxos", 9, NXOS_BAD) + suffix(replay, "N1", IOS_CMD)


def test_X39_asa_unknown_line(replay: Path) -> None:
    put(replay, "FW1", ASA_CMD, asa(ASA_ROUTES[:1] + [NXOS_BAD] + ASA_ROUTES[1:]))
    assert refused(lambda: routes(FW1)) == m10(ASA_CMD, "asa", 9, NXOS_BAD) + suffix(replay, "FW1", ASA_CMD)


def test_X40_nxos_log_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(replay, "N1", IOS_CMD, nxos(NXOS_ROUTES[:2] + [LOG_NXOS] + NXOS_ROUTES[2:]))
    assert route_list(routes(N1)) == NXOS_ROWS
    assert warnings_of(capsys.readouterr().err) == [m9(N1, IOS_CMD, 9, LOG_NXOS)]
    assert rows() == [["N1", IOS_CMD, True, ""]]


def test_X40_asa_log_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(replay, "FW1", ASA_CMD, asa(ASA_ROUTES[:2] + [LOG_ASA] + ASA_ROUTES[2:]))
    assert route_list(routes(FW1)) == ASA_ROWS
    assert warnings_of(capsys.readouterr().err) == [m9(FW1, ASA_CMD, 10, LOG_ASA)]
    assert rows() == [["FW1", ASA_CMD, True, ""]]


JUNOS_BAD = [
    ("no-rt-entry", rt("198.51.100.0/24", entry=False), "198.51.100.0/24"),
    ("no-slash", rt("198.51.100.0"), "198.51.100.0"),
    ("no-destination", rt(None), ""),
    ("not-a-subnet", rt("198.51.100.0/33"), "198.51.100.0/33"),
]


@pytest.mark.parametrize("rts, dest", [(r, d) for _, r, d in JUNOS_BAD], ids=[i for i, _, _ in JUNOS_BAD])
def test_X41_junos_rt_that_cannot_be_read(replay: Path, rts: str, dest: str) -> None:
    put(replay, "sw1", JUNOS_CMD, junos_xml(rt("192.0.2.0/24") + rts))
    assert refused(lambda: routes(SW1)) == m8(SW1, JUNOS_CMD, "inet.0", dest) + suffix(replay, "sw1", JUNOS_CMD)


def test_X41_junos_vrf_table(replay: Path) -> None:
    cmd = "show route active-path table BLUE.inet.0 | display xml"
    put(replay, "sw1", cmd, junos_xml(rt("192.0.2.0/24") + rt("198.51.100.0/24", entry=False), table="BLUE.inet.0"))
    assert refused(lambda: routes(SW1, vrf="BLUE")) == (m8(SW1, cmd, "BLUE.inet.0", "198.51.100.0/24")
                                                       + suffix(replay, "sw1", cmd))


# === X42, X43: the suffixes =======================================================================

X42_CASES: list[tuple[str, Device, str, str]] = [
    ("X3", R1, IOS_CMD, ios([GOOD_A, L_X3, GOOD_B])),
    ("X25", R1, IOS_CMD, ""),
    ("X34", FW1, ASA_CMD, asa([ASA_ROUTES[0], ASA_NAME, ASA_ROUTES[1]])),
    ("X38", N1, IOS_CMD, nxos(NXOS_ROUTES[:2] + [NXOS_BAD] + NXOS_ROUTES[2:])),
    ("X41", SW1, JUNOS_CMD, junos_xml(rt("192.0.2.0/24") + rt("198.51.100.0/24", entry=False))),
]


@pytest.mark.parametrize("d, command, text", [c[1:] for c in X42_CASES], ids=[c[0] for c in X42_CASES])
def test_X42_replay_suffix_names_the_saved_file(replay: Path, monkeypatch: pytest.MonkeyPatch, d: Device,
                                               command: str, text: str) -> None:
    # 2.5: PATH as _fail builds it: the replay folder as given (here relative), the device, the slug, .txt
    put(replay, d.name, command, text)
    monkeypatch.chdir(replay.parent)
    monkeypatch.setenv("BOGO_REPLAY", "answers")
    words = refused(lambda: routes(d))
    assert words.endswith(" Under --replay this answer is the saved file "
                          + str(Path("answers") / d.name / (slug(command) + ".txt")) + ".")
    assert words.count(" Under --replay") == 1


BLUE_IOS = (GOLDEN / "answers" / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
BLUE_NXOS = (GOLDEN / "answers" / "N1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")


def _snap_cases() -> list[tuple[str, Device, str, list[str], str, Callable[[Path], str]]]:
    vb = "show ip route vrf BLUE"
    g_x3 = ios([GOOD_A, L_X3, GOOD_B])
    g_x12 = ios([GOOD_B, L_NET, GOOD_A])
    g_x38 = nxos(NXOS_ROUTES[:2] + [NXOS_BAD] + NXOS_ROUTES[2:])
    v_x3 = BLUE_IOS + L_X3 + "\n"           # line 11
    v_x12 = BLUE_IOS + L_NET + "\n"         # line 11
    v_x38 = BLUE_NXOS + NXOS_BAD + "\n"     # line 18
    assert n_of(v_x3, L_X3) == 11 and n_of(v_x38, NXOS_BAD) == 18
    return [
        ("X3-global", R1, IOS_CMD, [], g_x3, lambda r: m1(R1, IOS_CMD, 14, L_X3) + suffix(r, "R1", IOS_CMD)),
        ("X12-global", R1, IOS_CMD, [], g_x12, lambda r: m3(R1, IOS_CMD, 14, L_NET) + suffix(r, "R1", IOS_CMD)),
        ("X38-global", N1, IOS_CMD, [], g_x38,
         lambda r: m10(IOS_CMD, "nxos", 9, NXOS_BAD) + suffix(r, "N1", IOS_CMD)),
        ("X3-vrf", R1, vb, ["BLUE"], v_x3, lambda r: m1(R1, vb, 11, L_X3) + suffix(r, "R1", vb)),
        ("X12-vrf", R1, vb, ["BLUE"], v_x12, lambda r: m3(R1, vb, 11, L_NET) + suffix(r, "R1", vb)),
        ("X38-vrf", N1, vb, ["BLUE"], v_x38, lambda r: m10(vb, "nxos", 18, NXOS_BAD) + suffix(r, "N1", vb)),
    ]


SNAP_CASES = _snap_cases()


@pytest.mark.parametrize("d, command, vrfs, text, words", [c[1:] for c in SNAP_CASES], ids=[c[0] for c in SNAP_CASES])
def test_X43_snapshot_returns_nothing(replay: Path, d: Device, command: str, vrfs: list[str], text: str,
                                      words: Callable[[Path], str]) -> None:
    # Q9: the error with the suffix, so that no Snapshot reaches the program
    put(replay, d.name, command, text)
    got: list[Any] = []
    assert refused(lambda: got.append(snapshot(d, vrfs=vrfs))) == words(replay) + SNAP
    assert got == []


def test_X44_vrf_not_proved_with_an_unknown_line_is_vrf_error(replay: Path) -> None:
    put(replay, "R1", "show ip route vrf GREEN", "% IP routing table GREEN does not exist\n" + L_X3 + "\n")
    with pytest.raises(ValueError) as e:
        routes(R1, vrf="GREEN")
    assert type(e.value).__name__ == "VrfError"


# === X45 to X47: the words ========================================================================

def test_X45_three_failing_lines(replay: Path) -> None:
    text = ios([GOOD_A, L_X3, GOOD_B, L_X4, L_X5])
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, L_X3, 2) + suffix(replay, "R1", IOS_CMD)


def test_X46_long_line_keeps_its_spaces_in_front(replay: Path) -> None:
    long = "    " + "q" * 146
    assert len(long) == 150
    text = ios([GOOD_A, long])
    want = f"R1 answered 'show ip route' with a line the known layout cannot read, line 14: '    {'q' * 116}...'."
    assert read_ios(replay, text) == want + tail(IOS_CMD) + suffix(replay, "R1", IOS_CMD)


def test_X47_crlf_line_ends(replay: Path) -> None:
    text = ios([GOOD_A, L_X3, GOOD_B]).replace("\n", "\r\n")
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 14, L_X3) + suffix(replay, "R1", IOS_CMD)


def test_X47_lone_carriage_return_inside_a_line(replay: Path) -> None:
    text = ios([GOOD_A, "   \r   ", L_X3, GOOD_B])
    assert text.splitlines()[16 - 1] == L_X3  # str.splitlines(): the lone CR makes two lines
    assert read_ios(replay, text) == m1(R1, IOS_CMD, 16, L_X3) + suffix(replay, "R1", IOS_CMD)


# === X48 to X51: what does not change, and the reader =============================================

def _table(d: Device, command: str) -> list[dict[str, Any]]:
    with ssh(d) as s:
        out = s.show(command)
    return [{c: r[c] for c in r.columns} for r in out.table()]


@pytest.mark.parametrize("text", [ios([GOOD_A, L_X3, GOOD_B]), ios([GOOD_B, L_NET, GOOD_A])], ids=["X3", "X12"])
def test_X48_output_table_unchanged_ios(replay: Path, text: str) -> None:
    from ntc_templates.parse import parse_output
    put(replay, "R2", IOS_CMD, text)
    assert _table(R2, IOS_CMD) == parse_output(platform="cisco_ios", command=IOS_CMD, data=text)


def test_X48_output_table_unchanged_nxos(replay: Path) -> None:
    put(replay, "N1", IOS_CMD, nxos(NXOS_ROUTES[:2] + [NXOS_BAD] + NXOS_ROUTES[2:]))
    with pytest.raises(ValueError) as e:
        _table(N1, IOS_CMD)
    assert str(e.value) == ("The known layout for 'show ip route' on platform nxos cannot read this answer. "
                            ".text and .lines hold the raw output.")


def test_X49_routes_of_an_old_snapshot_file(tmp_path: Path) -> None:
    for name, extra in (("asa", {"protocol": "S", "type": "", "network": "branch-net", "netmask": "255.255.0.0",
                                 "distance": "1", "metric": "0", "nexthopip": "192.0.2.2", "nexthopif": "inside",
                                 "uptime": ""}),
                        ("nxos", None)):
        data = json.loads((GOLDEN / f"{name}-1.json").read_text(encoding="utf-8"))
        if extra is None:  # the nxos row of `Route not found`: every column empty but the vrf
            extra = {k: "" for k in data["routes"][0]}
            extra["vrf"] = "default"
        before = route_list(routes(load_snapshot(str(GOLDEN / f"{name}-1.json"))))
        data["routes"].insert(1, extra)
        p = tmp_path / f"{name}-old.json"
        p.write_text(json.dumps(data, indent=1), encoding="utf-8")
        assert route_list(routes(load_snapshot(str(p)))) == before


def test_X50_parent_parsetext_sees_no_line(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = ios(FULL)
    put(replay, "R1", IOS_CMD, text)
    monkeypatch.setattr(textfsm.TextFSM, "ParseText", lambda self, text, eof=True: [])
    pinned = re.search(r"^textfsm==(\S+)\s*$", (REPO / "tools" / "versions.txt").read_text(encoding="utf-8"), re.M)
    assert pinned
    # Q6: W is the constant _TEXTFSM_PINNED of bogolang/device.py, equal to tools/versions.txt
    assert getattr(device, "_TEXTFSM_PINNED", None) == pinned.group(1), "_TEXTFSM_PINNED missing or not pinned"
    v = getattr(textfsm, "__version__", None) or "unknown"
    with pytest.raises(RuntimeError) as e:
        routes(R1)
    assert str(e.value) == (
        f"R1: the reader of tables did not see every line of the answer to 'show ip route' "
        f"(0 of {len(text.splitlines())} lines), so no table is given. The textfsm in use, version {v}, does not "
        f"work as this version of Bogolang expects; Bogolang carries textfsm {pinned.group(1)}. A project that "
        "installs its own textfsm or ntc-templates can cause this: remove it from bogo.toml and run bogo sync."
        + suffix(replay, "R1", IOS_CMD))


@pytest.fixture(scope="module")
def templates(tmp_path_factory: pytest.TempPathFactory) -> Path:
    import ntc_templates
    src = Path(ntc_templates.__file__).resolve().parent / "templates"
    return src


def _copy_templates(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def test_X51_comment_lines_added_same_rows(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          templates: Path) -> None:
    folder = _copy_templates(templates, tmp_path / "tpl")
    f = folder / "cisco_ios_show_ip_route.textfsm"
    f.write_text("# a comment line added at the top\n# a second one\n" + f.read_text(encoding="utf-8"),
                 encoding="utf-8")
    monkeypatch.setenv("NTC_TEMPLATES_DIR", str(folder))
    put(replay, "R1", IOS_CMD, ios(FULL))
    assert route_list(routes(R1)) == FULL_ROWS


def test_X51_comment_lines_added_same_refusals(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              templates: Path) -> None:
    folder = _copy_templates(templates, tmp_path / "tpl")
    f = folder / "cisco_ios_show_ip_route.textfsm"
    f.write_text("# a comment line added at the top\n# a second one\n" + f.read_text(encoding="utf-8"),
                 encoding="utf-8")
    monkeypatch.setenv("NTC_TEMPLATES_DIR", str(folder))
    for text, want in ((ios([GOOD_A, L_X3, GOOD_B]), m1(R1, IOS_CMD, 14, L_X3)),
                       (ios([GOOD_B, L_NET, GOOD_A]), m3(R1, IOS_CMD, 14, L_NET)),
                       (ios(["S        203.0.113.16 [1/0] via 192.0.2.1", GOOD_A]),
                        m5(R1, IOS_CMD, 13, "S        203.0.113.16 [1/0] via 192.0.2.1"))):
        assert read_ios(replay, text) == want + suffix(replay, "R1", IOS_CMD)


# === X53 to X61 ===================================================================================

GOLDEN_HASH = "99df723575984922f202dc1276c0cd2fc356e1e2a4a6a46cdbe62b8a86e139c6"  # tests/vrf_golden at acf0996


def test_X53_goldens_untouched() -> None:
    h = hashlib.sha256()
    for p in sorted(x for x in GOLDEN.rglob("*") if x.is_file() and "__pycache__" not in x.parts):
        h.update(p.relative_to(GOLDEN).as_posix().encode())
        h.update(b"\0")
        h.update(p.read_bytes().replace(b"\r", b""))
        h.update(b"\0")
    assert h.hexdigest() == GOLDEN_HASH


@pytest.mark.parametrize("name", ["test_vrf_independent.py", "test_vrf_snapshot_independent.py",
                                  "test_vrf_junos_independent.py", "test_vrf_snapshot.py"])
def test_X53_tests_of_the_goldens_pass(name: str) -> None:
    # Q10: each of the four files, unchanged, in its own process
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(TESTS / name)],
                       capture_output=True, text=True, cwd=str(REPO), timeout=1800)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


def test_X54_conformance_case_exists() -> None:
    # X54: a new case in conformance/09_builtins (after f125, the last at acf0996) calls routes on a saved
    # answer with an unknown line and ends with ValueError
    found = []
    for p in sorted((REPO / "conformance" / "09_builtins").glob("*.bogo")):
        m = re.match(r"[a-z](\d+)_", p.name)
        if m and int(m.group(1)) > 125:
            t = p.read_text(encoding="utf-8")
            if "routes(" in t and "ValueError" in t:
                found.append(p.name)
    assert found, "no conformance case of 90.61 in conformance/09_builtins"


def test_X55_refused_table_leaves_the_record_ok(replay: Path) -> None:
    read_ios(replay, ios([GOOD_A, L_X3, GOOD_B]))
    assert rows() == [["R1", IOS_CMD, True, ""]]


def test_X56_ecmp_via_lines_under_a_one_line_route(replay: Path) -> None:
    put(replay, "R1", IOS_CMD, ios([
        "O        203.0.113.0/24 [110/3] via 192.0.2.2, 00:01:02, GigabitEthernet0/0/1",
        "                      [110/3] via 192.0.2.3, 00:01:02, GigabitEthernet0/0/2",
        "                      [110/3] via 192.0.2.4, 00:01:02, GigabitEthernet0/0/3"]))
    assert route_list(routes(R1)) == [["203.0.113.0/24", "O", f"192.0.2.{i}", f"GigabitEthernet0/0/{i - 1}", 110, 3]
                                      for i in (2, 3, 4)]


def test_X57_wrap_form_with_o_and_i_l2(replay: Path) -> None:
    put(replay, "R1", IOS_CMD, ios([
        "O        198.51.100.0/25",
        "           [110/20] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0",
        "i L2     198.51.100.128/25",
        "           [115/20] via 192.0.2.4, 1w2d, GigabitEthernet0/0/1"]))
    assert route_list(routes(R1)) == [["198.51.100.0/25", "O", "192.0.2.2", "GigabitEthernet0/0/0", 110, 20],
                                      ["198.51.100.128/25", "i L2", "192.0.2.4", "GigabitEthernet0/0/1", 115, 20]]


def test_X58_spaces_at_the_end_of_a_route_line_and_a_legend_line(replay: Path) -> None:
    legend = LEGEND_OLD.replace("E2 - OSPF external type 2", "E2 - OSPF external type 2   ")
    put(replay, "R1", IOS_CMD, ios([GOOD_A + "   ", GOOD_B + " "], legend=legend))
    assert route_list(routes(R1)) == [ROW_A, ROW_B]


def test_X59_index_names_two_layouts(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                     templates: Path) -> None:
    folder = _copy_templates(templates, tmp_path / "tpl")
    shutil.copy(folder / "cisco_ios_show_ip_route.textfsm", folder / "cisco_ios_show_ip_route_b.textfsm")
    index = folder / "index"
    old = "cisco_ios_show_ip_route.textfsm, .*, cisco_ios, sh[[ow]] ip r[[oute]]"
    body = index.read_text(encoding="utf-8")
    assert body.count(old) == 1
    index.write_text(body.replace(old, "cisco_ios_show_ip_route.textfsm:cisco_ios_show_ip_route_b.textfsm, .*, "
                                       "cisco_ios, sh[[ow]] ip r[[oute]]"), encoding="utf-8")
    monkeypatch.setenv("NTC_TEMPLATES_DIR", str(folder))
    put(replay, "R1", IOS_CMD, ios(FULL))
    with pytest.raises(RuntimeError) as e:
        routes(R1)
    assert str(e.value) == (f"R1: the layouts folder {folder} names 2 layouts for 'show ip route' on platform iosxe. "
                            "Bogolang reads a routing table with one layout only, so no table is given."
                            + suffix(replay, "R1", IOS_CMD))


def test_X60_nxos_via_line_with_a_tail(replay: Path) -> None:
    text = nxos(["198.51.100.0/24, ubest/mbest: 1/0",
                 "    *via 192.0.2.1, Eth1/1, [110/41], 1w2d, ospf-1, intra, extra words"])
    put(replay, "N1", IOS_CMD, text)
    assert route_list(routes(N1)) == [["198.51.100.0/24", "ospf-1 intra", "192.0.2.1", "Eth1/1", 110, 41]]
    t = _table(N1, IOS_CMD)
    assert len(t) == 1 and t[0]["network"] == "198.51.100.0" and t[0]["nexthop_ip"] == "192.0.2.1"


def test_X61_asa_directly_connected_with_a_tail(replay: Path) -> None:
    put(replay, "FW1", ASA_CMD, asa(["C    192.0.2.0 255.255.255.0 is directly connected, inside extra words"]))
    assert route_list(routes(FW1)) == [["192.0.2.0/24", "C", "None", "inside", 0, 0]]


# === X62 to X69: the interface-only line (Q13) ====================================================

Q13_FIRST = "S*    0.0.0.0/0 [1/0] via 192.0.2.1"
Q13_LAST = "C        203.0.113.0/24 is directly connected, GigabitEthernet0/0/1"
Q13_HEAD = "      198.51.100.0/32 is subnetted, 2 subnets"
Q13_157 = "S        198.51.100.157 [1/0] via 192.0.2.1"
Q13_LINE = "S        198.51.100.158 [0/0], TLS-VIF0"


def q13(*middle: str) -> str:
    """Legend, Gateway (line 11), the S* route (line 13), the middle from line 14, the C route."""
    return ios([Q13_FIRST, *middle, Q13_LAST])


Q13_X62 = q13(Q13_HEAD, Q13_157, Q13_LINE)
Q13_ROWS = [["0.0.0.0/0", "S", "192.0.2.1", "", 1, 0],
            ["198.51.100.157/32", "S", "192.0.2.1", "", 1, 0],
            ["198.51.100.158/32", "S", "None", "TLS-VIF0", 0, 0],
            ["203.0.113.0/24", "C", "None", "GigabitEthernet0/0/1", 0, 0]]


@pytest.mark.parametrize("code", ["S", "B"], ids=["X62", "X63"])
def test_X62_X63_interface_only_line_is_read(replay: Path, code: str) -> None:
    put(replay, "R1", IOS_CMD, Q13_X62.replace(Q13_LINE, code + Q13_LINE[1:]))
    t = routes(R1)
    want = [r[:] for r in Q13_ROWS]
    want[2][1] = code
    assert route_list(t) == want
    if code == "S":
        assert str(list(t)[2]) == "S 198.51.100.158/32 is directly connected, TLS-VIF0"


def test_X64_interface_only_line_under_variably_subnetted(replay: Path) -> None:
    text = q13("      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks", Q13_LINE)
    assert read_ios(replay, text) == m5(R1, IOS_CMD, 15, Q13_LINE) + suffix(replay, "R1", IOS_CMD)


def test_X65_via_line_right_after_the_interface_only_line(replay: Path) -> None:
    via = "                [1/0] via 192.0.2.9"
    text = q13(Q13_HEAD, Q13_157, Q13_LINE, via)
    assert read_ios(replay, text) == m4(R1, IOS_CMD, 17, via) + suffix(replay, "R1", IOS_CMD)


@pytest.mark.parametrize("line, rest", [
    ("S        198.51.100.158/32 [0/0], TLS-VIF0", "[0/0], TLS-VIF0"),
    (Q13_LINE + " extra", "[0/0], TLS-VIF0 extra"),
], ids=["X66", "X67"])
def test_X66_X67_wider_forms_are_read_in_part(replay: Path, line: str, rest: str) -> None:
    text = q13(Q13_HEAD, Q13_157, line)
    assert read_ios(replay, text) == m2(R1, IOS_CMD, 16, line, rest) + suffix(replay, "R1", IOS_CMD)


def test_X68_output_table_has_no_row_for_the_line(replay: Path) -> None:
    put(replay, "R1", IOS_CMD, Q13_X62)
    assert [r["network"] for r in _table(R1, IOS_CMD)] == ["0.0.0.0", "198.51.100.157", "203.0.113.0"]


def test_X69_snapshot_holds_the_row(replay: Path) -> None:
    put(replay, "R1", IOS_CMD, Q13_X62)
    s = snapshot(R1)
    want = {"vrf": "", "protocol": "S", "type": "", "flag": "", "network": "198.51.100.158",
            "prefix_length": "32", "distance": "0", "metric": "0", "nexthop_ip": "", "nexthop_vrf": "",
            "nexthop_if": "TLS-VIF0", "uptime": ""}
    assert [{c: r[c] for c in r.columns} for r in s.routes if r["network"] == "198.51.100.158"] == [want]
    assert route_list(routes(s)) == Q13_ROWS


# === X70 to X76 (Q14 e) ===========================================================================

Q14_L = "Codes: C - connected\n\nGateway of last resort is not set\n\n"


def test_X70_lone_default_gateway_line(replay: Path) -> None:
    text = "Default gateway is 192.0.2.1\n"
    assert read_ios(replay, text) == (m1(R1, IOS_CMD, 1, "Default gateway is 192.0.2.1")
                                      + suffix(replay, "R1", IOS_CMD))


def test_X71_default_gateway_not_set(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(replay, "R1", IOS_CMD, "Default gateway is not set\n\nHost               Gateway           Last Use    "
                               "Total Uses  Interface\nICMP redirect cache is empty\n")
    assert repr(routes(R1)) == "RouteTable(0 routes)"
    assert warnings_of(capsys.readouterr().err) == [m33_u8(replay)]
    assert rows() == [["R1", IOS_CMD, True, ""]]


def test_X72_junos_snapshot_suffixes(replay: Path) -> None:
    sw = Device(name="SW1", ip=IP("192.0.2.14"), platform="junos")
    if not (replay / "SW1").exists():  # a file system that tells SW1 from sw1: the saved answers of sw1
        shutil.copytree(replay / "sw1", replay / "SW1")
    put(replay, "SW1", JUNOS_CMD, junos_xml(rt("198.51.100.0/24", entry=False) + rt("203.0.113.0/24")))
    assert refused(lambda: snapshot(sw)) == (
        "SW1 answered 'show route active-path | display xml' with a route of the table inet.0 that Bogolang "
        "cannot read, destination '198.51.100.0/24'. A table read without it could lack routes, so no table "
        "is given." + suffix(replay, "SW1", JUNOS_CMD) + SNAP)


def test_X73_two_log_lines_two_warnings(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log6 = "*Dec  8 10:00:00.123: %LINK-3-UPDOWN: Interface Gi0/1, changed state to up"
    log8 = "*Dec  8 10:00:01.456: %LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/1, changed state to up"
    put(replay, "R1", IOS_CMD, Q14_L + "C        198.51.100.0/24 is directly connected, Gi0/0\n" + log6 + "\n"
        + "C        203.0.113.0/24 is directly connected, Gi0/1\n" + log8 + "\n")
    assert route_list(routes(R1)) == [["198.51.100.0/24", "C", "None", "Gi0/0", 0, 0],
                                      ["203.0.113.0/24", "C", "None", "Gi0/1", 0, 0]]
    assert warnings_of(capsys.readouterr().err) == [m9(R1, IOS_CMD, 6, log6), m9(R1, IOS_CMD, 8, log8),
                                                    m33_u8(replay)]
    assert rows() == [["R1", IOS_CMD, True, ""]]


def test_X74_snapshot_row_that_is_no_subnet(replay: Path) -> None:
    bad = "C        198.51.100.300/24 is directly connected, GigabitEthernet0/0/1"
    put(replay, "R1", IOS_CMD, Q14_L + bad + "\nC        203.0.113.0/24 is directly connected, Gi0/1\n")
    assert refused(lambda: snapshot(R1)) == m7(R1, IOS_CMD, 5, bad) + suffix(replay, "R1", IOS_CMD) + SNAP


def _rename_result(monkeypatch: pytest.MonkeyPatch) -> None:
    """X75's stub: the pinned textfsm with TextFSM._result renamed (to _rows) in every method of the
    class that names it, for the duration of the test (monkeypatch restores them)."""
    import types

    def renamed(code: types.CodeType) -> types.CodeType:
        consts = tuple(renamed(c) if isinstance(c, types.CodeType) else c for c in code.co_consts)
        names = tuple("_rows" if n == "_result" else n for n in code.co_names)
        return code.replace(co_names=names, co_consts=consts)

    hits = 0
    for name, fn in list(vars(textfsm.TextFSM).items()):
        if isinstance(fn, types.FunctionType):
            new = renamed(fn.__code__)
            if new.co_names != fn.__code__.co_names or new.co_consts != fn.__code__.co_consts:
                g = types.FunctionType(new, fn.__globals__, fn.__name__, fn.__defaults__, fn.__closure__)
                g.__kwdefaults__ = fn.__kwdefaults__
                g.__qualname__, g.__doc__ = fn.__qualname__, fn.__doc__
                monkeypatch.setattr(textfsm.TextFSM, name, g)
                hits += 1
    assert hits, "the pinned textfsm names no _result: the stub would be no stub"


def test_X75_guard_against_a_textfsm_with_no_result(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = Q14_L + "C        198.51.100.0/24 is directly connected, Gi0/0\n"
    assert len(text.splitlines()) == 5
    put(replay, "R1", IOS_CMD, text)
    _rename_result(monkeypatch)
    v = getattr(textfsm, "__version__", None) or "unknown"
    with pytest.raises(RuntimeError) as e:
        routes(R1)
    assert str(e.value) == (
        "R1: the reader of tables did not see every line of the answer to 'show ip route' (0 of 5 lines), so no "
        f"table is given. The textfsm in use, version {v}, does not work as this version of Bogolang expects; "
        "Bogolang carries textfsm 2.1.1. A project that installs its own textfsm or ntc-templates can cause "
        "this: remove it from bogo.toml and run bogo sync." + suffix(replay, "R1", IOS_CMD))


def test_X76_refusal_only_is_m6(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    words = "% Invalid input detected at '^' marker."
    put(replay, "R1", IOS_CMD, "                ^\n" + words + "\n")
    got = refused(lambda: routes(R1))
    assert warnings_of(capsys.readouterr().err) == [f"warning: R1 refused 'show ip route': {words}"]
    assert rows() == [["R1", IOS_CMD, False, words]]
    assert got == m6(R1, IOS_CMD, "% Invalid input detected at '^' marker") + suffix(replay, "R1", IOS_CMD)
