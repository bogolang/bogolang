"""Made-up answers and answer sets of step 1f-b of 0.4.0 (a VRF that has IPv6 only; contract draft-1fb-v3, to become
DESIGN.md 91.10 section 18 or a section after it). Read by tests/step1fb_golden/capture.py and by
tests/test_vrf_ipv6_only_independent.py. Written from the contract; imports nothing of the code of the step.

Every answer here is MADE UP in the shape of an answer seen in the lab look of 2026-12-14 (kept outside the
repository; its addresses are lab addresses and are never copied) or of a saved answer of this repository. The shape
each one takes is named beside it ("as I/06" is the raw IOS-XE file 06 of that look, "as J/04" the raw Junos file 04).
Document ranges only. Device names are made up: R9 (iosxe), R8 (ios), SW9 (junos), N9 (nxos), FW9 (asa).

Line ends: the saved answers of the repository are read as bytes and their line ends made CR LF here (read_crlf), so
the text is the same on Windows and on Linux whatever git did to the file at checkout. The made-up answers are written
with CR LF, as the lab answers are (F-B41).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parents[1]
LAB = TESTS / "ipv6_lab"
LAB6 = TESTS / "routes6_golden" / "lab" / "R1"
JREAL = TESTS / "junos_real"
VRFG = TESTS / "vrf_golden" / "answers"


def read_crlf(p: Path) -> str:
    """A saved answer of the repository with CR LF line ends on every system (bytes read, so no checkout rule moves
    it). An empty or missing file stops the import: a golden built on nothing would pass in silence."""
    text = p.read_bytes().decode("utf-8")
    if not text.strip():
        raise AssertionError(f"{p} is empty")
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def slug(command: str) -> str:
    """The name of a saved file: device._slug of the command, then .txt (90.48; written here, not imported)."""
    return re.sub(r"[^a-z0-9]+", "_", command.lower()) + ".txt"


# --- IOS and IOS-XE ----------------------------------------------------------------------------------------------

SHOW_VRF = crlf(  # as I/04: a dual VRF, an IPv4 one, one with no family (empty Protocols), one with ipv6 alone
    "  Name                             Default RD                  Protocols   Interfaces\n"
    "  BLUE                             <not set>                   ipv4,ipv6   Et0/1.100\n"
    "  MGMT                             <not set>                   ipv4        Et0/0\n"
    "  NOAF                             <not set>                               \n"
    "  V6ONLY                           <not set>                   ipv6        Lo61\n")
SHOW_VRF_030 = crlf(  # the same with no IPv6-only row and no row with no family: nothing moves (1f-1)
    "  Name                             Default RD                  Protocols   Interfaces\n"
    "  BLUE                             <not set>                   ipv4,ipv6   Et0/1.100\n"
    "  MGMT                             <not set>                   ipv4        Et0/0\n")
SHOW_VRF_OLD = crlf(  # X205: exactly two rows, BLUE then V6ONLY
    "  Name                             Default RD                  Protocols   Interfaces\n"
    "  BLUE                             <not set>                   ipv4,ipv6   Et0/1.100\n"
    "  V6ONLY                           <not set>                   ipv6        Lo61\n")
REFUSED = "                    ^\r\n% Invalid input detected at '^' marker.\r\n\r\n"  # the IOS refusal, with its caret
LOG = "*Dec 14 09:00:00.123: %LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up"  # a log line (V7)


def sent4(vrf: str) -> str:
    """as I/06, I/12, I/14: the IPv4 answer of a VRF with IPv6 only, with no family, or of a name that does not exist"""
    return f"% IP routing table vrf {vrf} does not exist\r\n"


def sent6(vrf: str) -> str:
    """as I/13, I/15 (V15): the IPv6 answer of a VRF with no family, or of a name that does not exist"""
    return f"% IPv6 routing table {vrf} does not exist\r\n"


V6_LEGEND = ("Codes: C - Connected, L - Local, S - Static, U - Per-user Static route\n"
             "       B - BGP, R - RIP, H - NHRP, HG - NHRP registered\n"
             "       O - OSPF Intra, OI - OSPF Inter, OE1 - OSPF ext 1, OE2 - OSPF ext 2\n")
V6_ROUTES = ("C   2001:DB8:61::/64 [0/0]\n"
             "     via Loopback61, directly connected\n"
             "L   2001:DB8:61::1/128 [0/0]\n"
             "     via Loopback61, receive\n"
             "S   2001:DB8:6100::/48 [1/0]\n"
             "     via Null0, directly connected\n"
             "L   FF00::/8 [0/0]\n"
             "     via Null0, receive\n")
# X196, X207: one route of V6ONLY in a form 1b does not read (U1): the route line and its via line made one line
V6_BAD_LINE = "S   2001:DB8:6100::/48 [1/0] via Null0"
V6_ROUTES_BAD = V6_ROUTES.replace("S   2001:DB8:6100::/48 [1/0]\n     via Null0, directly connected\n",
                                  V6_BAD_LINE + "\n")


def v6table(name: str = "V6ONLY", routes: str = V6_ROUTES) -> str:
    """as I/07: the IPv6 table of an IPv6-only VRF, headed with the name as given (four routes: C, L, S to Null0,
    L FF00::/8)"""
    return crlf(f"IPv6 Routing Table - {name} - 4 entries\n" + V6_LEGEND + routes)


# the line number of V6_BAD_LINE in v6table(routes=V6_ROUTES_BAD): header, three legend lines, C and its via, L and
# its via, then the line
V6_BAD_N = 9

LAB_IP_ROUTE = read_crlf(LAB6 / "show_ip_route.txt")
LAB_BLUE4 = read_crlf(LAB6 / "show_ip_route_vrf_blue.txt")
LAB_IPV6_ROUTE = read_crlf(LAB6 / "show_ipv6_route.txt")  # headed 'IPv6 Routing Table - default - N entries'
LAB_BLUE6 = read_crlf(LAB6 / "show_ipv6_route_vrf_blue.txt")
MGMT4 = LAB_BLUE4.replace("Routing Table: BLUE", "Routing Table: MGMT")
OTHER4 = LAB_BLUE4.replace("Routing Table: BLUE", "Routing Table: OTHER")  # a': the table of another vrf
LAB_CDP = read_crlf(LAB / "R1" / "show_cdp_neighbors_detail.txt")
LAB_CONFIG = read_crlf(LAB / "R1" / "show_running_config.txt")
LAB_IF4 = read_crlf(LAB / "R1" / "show_ip_interface_brief.txt")
LAB_IF6 = read_crlf(LAB / "R1" / "show_ipv6_interface_brief.txt")
# X170 (6): the IPv4 list with the lines of Loopback61 and Tunnel61 in the form of I/10 lines 11 and 12
IF4_V6ONLY = (LAB_IF4.rstrip("\r\n") + "\r\n"
              + "Loopback61             unassigned      YES unset  up                    up      \r\n"
              + "Tunnel61               unassigned      YES unset  up                    down    \r\n")
# X170 (9): the IPv6 list in the form of I/11, with the same interfaces as (6)
IF6_V6ONLY = (LAB_IF6.rstrip("\r\n") + "\r\n"
              + "Loopback61             [up/up]\r\n    FE80::A8BB:CCFF:FE00:9\r\n    2001:DB8:61::1\r\n"
              + "Tunnel61               [up/down]\r\n    FE80::A8BB:CCFF:FE00:9\r\n")
if "Loopback61" in LAB_IF4 or "Loopback61" in LAB_IF6:
    raise AssertionError("tests/ipv6_lab/R1 already names Loopback61: X170's made-up lists would name it twice")

IOS = {"V4": "show ip route", "CDP": "show cdp neighbors detail", "IF4": "show ip interface brief",
       "CONF": "show running-config", "V6": "show ipv6 route", "IF6": "show ipv6 interface brief",
       "VRFS": "show vrf"}


def v4(vrf: str) -> str:
    return f"show ip route vrf {vrf}"


def v6(vrf: str) -> str:
    return f"show ipv6 route vrf {vrf}"


# X170: exactly ten answers, one per command, in the order sent (1) to (10)
X170 = {IOS["V4"]: LAB_IP_ROUTE, v4("BLUE"): LAB_BLUE4, v4("V6ONLY"): sent4("V6ONLY"), v6("V6ONLY"): v6table(),
        IOS["CDP"]: LAB_CDP, IOS["IF4"]: IF4_V6ONLY, IOS["CONF"]: LAB_CONFIG, IOS["V6"]: LAB_IPV6_ROUTE,
        IOS["IF6"]: IF6_V6ONLY, v6("BLUE"): LAB_BLUE6}
X170_ORDER = [IOS["V4"], v4("BLUE"), v4("V6ONLY"), v6("V6ONLY"), IOS["CDP"], IOS["IF4"], IOS["CONF"], IOS["V6"],
              IOS["IF6"], v6("BLUE")]
X170_BLUE = {k: v for k, v in X170.items() if "V6ONLY" not in k}  # a snapshot of BLUE alone: nothing of 1f-b

# --- Junos ---------------------------------------------------------------------------------------------------------

J = {"ROUTES": "show route active-path | display xml", "LLDP": "show lldp neighbors detail | display xml",
     "IF": "show interfaces terse | display xml", "CONF": "show configuration",
     "VRFS": "show route instance | display xml"}


def jt(table: str) -> str:
    return f"show route active-path table {table} | display xml"


_HEAD = '<rpc-reply xmlns:junos="http://xml.juniper.net/junos/26.2R1.7/junos">\n'
_INFO = '    <route-information xmlns="http://xml.juniper.net/junos/26.2R0/junos-routing">\n'
_TAIL = "    <cli>\n        <banner></banner>\n    </cli>\n</rpc-reply>\n"
J2 = crlf(_HEAD + _INFO + "        <!-- keepalive -->\n    </route-information>\n" + _TAIL)  # as J/04, J/09, J/14


def j3(text: str = "No routing tables matching specification.") -> str:
    """as J/10, J/11 (the console lines of the lab are not there: F-B39)"""
    inner = f"        <route-table-error-str>{text}</route-table-error-str>\n" if text else ""
    return crlf(_HEAD + "    <route-table-error>\n" + inner + "    </route-table-error>\n" + _TAIL)


def _rt(dest: str, proto: str, pref: str, nh: str) -> str:
    return (f'            <rt junos:style="brief">\n                <rt-destination>{dest}</rt-destination>\n'
            "                <rt-entry>\n                    <active-tag>*</active-tag>\n"
            "                    <current-active/>\n                    <last-active/>\n"
            f"                    <protocol-name>{proto}</protocol-name>\n"
            f"                    <preference>{pref}</preference>\n"
            '                    <age junos:seconds="51">00:00:51</age>\n' + nh + "                </rt-entry>\n"
            "            </rt>\n")


_VIA = ("                    <nh>\n                        <selected-next-hop/>\n"
        "                        <via>lo0.61</via>\n                    </nh>\n")
J6_ROUTES = [  # as J/05: four routes, in answer order
    _rt("2001:db8:61::1/128", "Direct", "0", _VIA),
    _rt("2001:db8:6100::/48", "Static", "5", "                    <nh-type>Discard</nh-type>\n"),
    _rt("fe80::a8bb:ccff:fe00:9/128", "Direct", "0", _VIA),
    _rt("ff02::2/128", "INET6", "0", "                    <nh-type>MultiRecv</nh-type>\n")]
J6_NETS = ["2001:db8:61::1/128", "2001:db8:6100::/48", "fe80::a8bb:ccff:fe00:9/128", "ff02::2/128"]
# X201: the second route with no rt-entry (made up from J/05)
J6_NO_ENTRY = ('            <rt junos:style="brief">\n'
               '                <rt-destination>2001:db8:6100::/48</rt-destination>\n            </rt>\n')


def jtable(*tables: tuple[str, list[str]]) -> str:
    """as J/05: a route-information holding these tables (name, routes)"""
    body = "".join(f"        <route-table>\n            <table-name>{n}</table-name>\n"
                   f"            <destination-count>{len(r)}</destination-count>\n" + "".join(r)
                   + "        </route-table>\n"
                   for n, r in tables)
    return crlf(_HEAD + _INFO + "        <!-- keepalive -->\n" + body + "    </route-information>\n" + _TAIL)


def instances(*names: tuple[str, list[str]]) -> str:
    """as J/03: the instance list; each (name, irib names); an instance with no irib has no instance-rib"""
    cores = "".join(f"        <instance-core>\n            <instance-name>{n}</instance-name>\n"
                    "            <instance-type>virtual-router</instance-type>\n"
                    + "".join(f"            <instance-rib>\n                <irib-name>{r}</irib-name>\n"
                              "                <irib-active-count>1</irib-active-count>\n            </instance-rib>\n"
                              for r in ribs) + "        </instance-core>\n" for n, ribs in names)
    return crlf(_HEAD + '    <instance-information xmlns="http://xml.juniper.net/junos/26.2R0/junos-routing" '
                'junos:style="terse">\n' + cores + "    </instance-information>\n" + _TAIL)


INSTANCES = instances(  # as J/03 lines 41 to 60 and 93 to 102
    ("master", ["inet.0", "inet6.0"]), ("BOGO-A", ["BOGO-A.inet.0"]), ("BOGO-B", ["BOGO-B.inet.0"]),
    ("BOTH46", ["BOTH46.inet.0", "BOTH46.inet6.0"]), ("V6ONLY", ["V6ONLY.inet6.0"]),
    ("__juniper_private1__", ["__juniper_private1__.inet.0", "__juniper_private1__.inet6.0"]),
    ("__juniper_private4__", []), ("__master.anon__", []), ("mgmt_junos", []))
INSTANCES_030 = instances(("master", ["inet.0", "inet6.0"]), ("BOGO-A", ["BOGO-A.inet.0"]),
                          ("BOTH46", ["BOTH46.inet.0", "BOTH46.inet6.0"]))
INSTANCES_OLD = instances(("master", ["inet.0", "inet6.0"]), ("V6ONLY", ["V6ONLY.inet6.0"]),
                          ("BOGO-A", ["BOGO-A.inet.0"]))  # X205

J_ROUTES = read_crlf(JREAL / "show_route_active_path_display_xml.txt")
J_LLDP = read_crlf(VRFG / "sw1" / "show_lldp_neighbors_detail_display_xml.txt")
J_IF = read_crlf(JREAL / "show_interfaces_terse_display_xml.txt")
J_CONF = read_crlf(JREAL / "show_configuration.txt")
BOGO_A4 = read_crlf(JREAL / "vrf" / "table_BOGO-A.txt")  # as J/08
BOGO_A_OTHER_CASE = read_crlf(JREAL / "vrf" / "table_bogo-a_other_case.txt")
MASTER_J3 = read_crlf(JREAL / "vrf" / "table_master_error.txt")
V6ONLY6 = jtable(("V6ONLY.inet6.0", J6_ROUTES))  # as J/05, J/06
BOTH46_4 = BOGO_A4.replace("BOGO-A.inet.0", "BOTH46.inet.0")
BOTH46_6 = jtable(("BOTH46.inet6.0", J6_ROUTES[:2]))

# X203: exactly eight answers, in send order
X203 = {J["ROUTES"]: J_ROUTES, jt("V6ONLY.inet.0"): J2, jt("V6ONLY.inet6.0"): V6ONLY6, jt("BOGO-A.inet.0"): BOGO_A4,
        J["LLDP"]: J_LLDP, J["IF"]: J_IF, J["CONF"]: J_CONF, jt("BOGO-A.inet6.0"): J2}
X203_ORDER = list(X203)
X203_BOGO = {k: v for k, v in X203.items() if "V6ONLY" not in k}

# --- NX-OS and ASA: the folders of tests/vrf_golden, IPv6 answers left there as bait -------------------------------

NX_VRF = crlf("VRF-Name                           VRF-ID State   Reason                        \n"
              "BLUE                                    3 Up      --                            \n"
              "V6ONLY                                  4 Up      --                            \n"
              "default                                 1 Up      --                            \n")


def folder(name: str) -> dict[str, str]:
    p = VRFG / name
    out = {f.name: read_crlf(f) for f in sorted(p.iterdir()) if f.is_file()}
    if not out:
        raise AssertionError(f"{p} holds no answer")
    return out


BAIT6 = {IOS["V6"]: LAB_IPV6_ROUTE, IOS["IF6"]: LAB_IF6, v6("BLUE"): LAB_BLUE6, v6("NOSUCH"): sent6("NOSUCH"),
         v6("V6ONLY"): v6table()}

# --- the answer sets -------------------------------------------------------------------------------------------------
# name -> platform, device, call, files (command -> text), raw (file name -> text, written as is)
# call: ["routes", vrf], ["vrfs"], ["snapshot", [names]], ["snapshot_vrfs"] (snapshot(d, vrfs=vrfs(d))),
#       ["loop"] ([routes(d, vrf=n) for n in vrfs(d)])

SETS: dict[str, dict[str, Any]] = {}


def _add(name: str, platform: str, device: str, call: list[Any], files: dict[str, str],
         raw: dict[str, str] | None = None) -> None:
    if name in SETS:
        raise AssertionError(f"answer set {name} twice")
    SETS[name] = {"platform": platform, "device": device, "call": call, "files": files, "raw": raw or {}}


for _p, _d in (("iosxe", "R9"), ("ios", "R8")):
    _add(f"{_p} vrfs", _p, _d, ["vrfs"], {IOS["VRFS"]: SHOW_VRF})
    _add(f"{_p} vrfs 030", _p, _d, ["vrfs"], {IOS["VRFS"]: SHOW_VRF_030})
    _add(f"{_p} vrfs refused", _p, _d, ["vrfs"], {IOS["VRFS"]: REFUSED})
    _add(f"{_p} routes BLUE", _p, _d, ["routes", "BLUE"], {v4("BLUE"): LAB_BLUE4, v6("BLUE"): LAB_BLUE6})
    _add(f"{_p} routes BLUE no v6 file", _p, _d, ["routes", "BLUE"], {v4("BLUE"): LAB_BLUE4})
    _add(f"{_p} routes MGMT v15", _p, _d, ["routes", "MGMT"], {v4("MGMT"): MGMT4, v6("MGMT"): sent6("MGMT")})
    _add(f"{_p} routes V6ONLY", _p, _d, ["routes", "V6ONLY"], {v4("V6ONLY"): sent4("V6ONLY"), v6("V6ONLY"): v6table()})
    _add(f"{_p} routes V6ONLY no v6 file", _p, _d, ["routes", "V6ONLY"], {v4("V6ONLY"): sent4("V6ONLY")})
    _add(f"{_p} routes NOSUCH", _p, _d, ["routes", "NOSUCH"],
         {v4("NOSUCH"): sent4("NOSUCH"), v6("NOSUCH"): sent6("NOSUCH")})
    _add(f"{_p} routes NOSUCH other words", _p, _d, ["routes", "NOSUCH"],  # the form of tests/vrf_golden
         {v4("NOSUCH"): "% IP routing table NOSUCH does not exist\r\n", v6("NOSUCH"): sent6("NOSUCH")})
    _add(f"{_p} routes V6ONLY sentence of OTHER", _p, _d, ["routes", "V6ONLY"],
         {v4("V6ONLY"): sent4("OTHER"), v6("V6ONLY"): v6table()})
    _add(f"{_p} routes V6ONLY sentence and a line", _p, _d, ["routes", "V6ONLY"],
         {v4("V6ONLY"): sent4("V6ONLY") + "% Use show vrf to list them\r\n", v6("V6ONLY"): v6table()})
    _add(f"{_p} routes V6ONLY refused", _p, _d, ["routes", "V6ONLY"], {v4("V6ONLY"): REFUSED, v6("V6ONLY"): v6table()})
    _add(f"{_p} routes V6ONLY table of OTHER", _p, _d, ["routes", "V6ONLY"],
         {v4("V6ONLY"): OTHER4, v6("V6ONLY"): v6table()})
    for _g in ("default", "global", "all"):
        _add(f"{_p} routes {_g}", _p, _d, ["routes", _g], {v4(_g): sent4(_g), v6(_g): LAB_IPV6_ROUTE})
    _add(f"{_p} snapshot BLUE", _p, _d, ["snapshot", ["BLUE"]], dict(X170_BLUE))
    _add(f"{_p} snapshot BLUE V6ONLY", _p, _d, ["snapshot", ["BLUE", "V6ONLY"]], dict(X170))
    _add(f"{_p} snapshot NOSUCH BLUE", _p, _d, ["snapshot", ["NOSUCH", "BLUE"]],
         {**{k: v for k, v in X170.items() if "V6ONLY" not in k}, v4("NOSUCH"): sent4("NOSUCH"),
          v6("NOSUCH"): sent6("NOSUCH")})
    _add(f"{_p} snapshot default", _p, _d, ["snapshot", ["default"]],
         {**X170_BLUE, v4("default"): sent4("default"), v6("default"): LAB_IPV6_ROUTE})
    _old = {IOS["VRFS"]: SHOW_VRF_OLD, IOS["V4"]: LAB_IP_ROUTE, v4("BLUE"): LAB_BLUE4,
            **{k: X170[k] for k in (IOS["CDP"], IOS["CONF"])}, IOS["IF4"]: LAB_IF4}
    _add(f"{_p} old folder snapshot", _p, _d, ["snapshot_vrfs"], dict(_old))
    _add(f"{_p} old folder loop", _p, _d, ["loop"], dict(_old))
    _add(f"{_p} old folder b snapshot", _p, _d, ["snapshot_vrfs"], {**_old, v4("V6ONLY"): sent4("V6ONLY")})
    _add(f"{_p} old folder b loop", _p, _d, ["loop"], {**_old, v4("V6ONLY"): sent4("V6ONLY")})

_add("junos vrfs", "junos", "SW9", ["vrfs"], {J["VRFS"]: INSTANCES})
_add("junos vrfs 030", "junos", "SW9", ["vrfs"], {J["VRFS"]: INSTANCES_030})
_add("junos routes BOGO-A", "junos", "SW9", ["routes", "BOGO-A"],
     {jt("BOGO-A.inet.0"): BOGO_A4, jt("BOGO-A.inet6.0"): J2})
_add("junos routes BOTH46", "junos", "SW9", ["routes", "BOTH46"],
     {jt("BOTH46.inet.0"): BOTH46_4, jt("BOTH46.inet6.0"): BOTH46_6})
_add("junos routes V6ONLY", "junos", "SW9", ["routes", "V6ONLY"],
     {jt("V6ONLY.inet.0"): J2, jt("V6ONLY.inet6.0"): V6ONLY6})
_add("junos routes V6ONLY no v6 file", "junos", "SW9", ["routes", "V6ONLY"], {jt("V6ONLY.inet.0"): J2})
_add("junos routes NOSUCH", "junos", "SW9", ["routes", "NOSUCH"],
     {jt("NOSUCH.inet.0"): j3(), jt("NOSUCH.inet6.0"): j3()})
_add("junos routes V6ONLY J1", "junos", "SW9", ["routes", "V6ONLY"],
     {jt("V6ONLY.inet.0"): BOGO_A4, jt("V6ONLY.inet6.0"): V6ONLY6})
_add("junos routes bogo-a other case", "junos", "SW9", ["routes", "bogo-a"],
     {jt("bogo-a.inet.0"): BOGO_A_OTHER_CASE, jt("bogo-a.inet6.0"): J2})
for _g in ("default", "global"):
    _add(f"junos routes {_g}", "junos", "SW9", ["routes", _g],
         {jt(f"{_g}.inet.0"): J2, jt(f"{_g}.inet6.0"): jtable((f"{_g}.inet6.0", J6_ROUTES))})
_add("junos routes master", "junos", "SW9", ["routes", "master"],
     {jt("master.inet.0"): MASTER_J3, jt("master.inet6.0"): jtable(("master.inet6.0", J6_ROUTES))})
_add("junos snapshot BOGO-A", "junos", "SW9", ["snapshot", ["BOGO-A"]], dict(X203_BOGO))
_add("junos snapshot V6ONLY BOGO-A", "junos", "SW9", ["snapshot", ["V6ONLY", "BOGO-A"]], dict(X203))
_add("junos snapshot NOSUCH6", "junos", "SW9", ["snapshot", ["NOSUCH6"]],
     {**{k: X203[k] for k in (J["ROUTES"], J["LLDP"], J["IF"], J["CONF"])}, jt("NOSUCH6.inet.0"): J2,
      jt("NOSUCH6.inet6.0"): J2})
_add("junos snapshot v6only", "junos", "SW9", ["snapshot", ["v6only"]],  # X199, snapshot form
     {J["ROUTES"]: J_ROUTES, jt("v6only.inet.0"): J2, jt("v6only.inet6.0"): V6ONLY6})
_jold = {J["VRFS"]: INSTANCES_OLD, J["ROUTES"]: J_ROUTES, jt("BOGO-A.inet.0"): BOGO_A4,
         **{k: X203[k] for k in (J["LLDP"], J["IF"], J["CONF"])}}
_add("junos old folder snapshot", "junos", "SW9", ["snapshot_vrfs"], dict(_jold))
_add("junos old folder loop", "junos", "SW9", ["loop"], dict(_jold))
_add("junos old folder b snapshot", "junos", "SW9", ["snapshot_vrfs"], {**_jold, jt("V6ONLY.inet.0"): J2})

_n1 = folder("N1")
_add("nxos vrfs", "nxos", "N9", ["vrfs"], {IOS["VRFS"]: NX_VRF}, raw=_n1)
for _v in ("BLUE", "NOSUCH", "default", "all", "V6ONLY"):
    _add(f"nxos routes {_v}", "nxos", "N9", ["routes", _v], {**BAIT6, v4("V6ONLY"): sent4("V6ONLY")}, raw=_n1)
_add("nxos routes EMPTY", "nxos", "N9", ["routes", "EMPTY"], {**BAIT6, v4("EMPTY"): "\r\n"}, raw=_n1)
_add("nxos snapshot BLUE", "nxos", "N9", ["snapshot", ["BLUE"]], dict(BAIT6), raw=_n1)
_add("nxos snapshot NOSUCH", "nxos", "N9", ["snapshot", ["NOSUCH"]], dict(BAIT6), raw=_n1)
_add("nxos snapshot EMPTY", "nxos", "N9", ["snapshot", ["EMPTY"]], {**BAIT6, v4("EMPTY"): "\r\n"}, raw=_n1)
_fw = folder("FW1")
_add("asa routes", "asa", "FW9", ["routes", ""], dict(BAIT6), raw=_fw)
_add("asa routes BLUE", "asa", "FW9", ["routes", "BLUE"], dict(BAIT6), raw=_fw)
_add("asa vrfs", "asa", "FW9", ["vrfs"], dict(BAIT6), raw=_fw)
_add("asa snapshot BLUE", "asa", "FW9", ["snapshot", ["BLUE"]], dict(BAIT6), raw=_fw)

IPS = {"R9": "192.0.2.9", "R8": "192.0.2.8", "SW9": "192.0.2.19", "N9": "192.0.2.29", "FW9": "192.0.2.39"}


def write_set(root: Path, name: str) -> Path:
    """Write the answers of a set into root/<device>/ and give that device folder."""
    s = SETS[name]
    dev = root / s["device"]
    dev.mkdir(parents=True, exist_ok=True)
    for fname, text in s["raw"].items():
        with open(dev / fname, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    for command, text in s["files"].items():
        with open(dev / slug(command), "w", encoding="utf-8", newline="") as f:
            f.write(text)
    return dev
