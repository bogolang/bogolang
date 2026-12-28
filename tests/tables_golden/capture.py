"""Capture of the goldens of step 1a of 0.4.0 (DESIGN.md 91.2, section 3 and section 14 point 1).

CAPTURED AT COMMIT 9da1301, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEP 1a EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of step 1a (or later) is in the tree: the files it wrote
are the record of what Bogolang did before step 1a, right or wrong, and the independent tests
(tests/test_tables_whole_independent.py) compare the new code against them. The builder may not
regenerate them.

What it writes, in the folder of this script:
- answers/<device>/<slug>.txt: made-up device answers, written by the independent test writer from
  the pages, the contract's facts and the layouts of ntc-templates (document ranges only:
  192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32). One device name per case, so that
  each case has its own saved files. The Junos route, interface and configuration answers are copied
  from tests/vrf_golden/answers/sw1 (themselves frozen).
- today.json: for every call of the list CALLS, what HEAD answered: the result shaped as plain data
  (or the type name and text of the exception), the run-record rows it added
  ([device, command, ok, error]) and what it wrote on standard error. The folder of the answers is
  written <ANSWERS> in every text.

Run it from the root of the tree:

    python tests/tables_golden/capture.py

Nothing is contacted: every read is a saved answer (BOGO_REPLAY), and the live transport is replaced
by a function that fails. Running it twice gives the same files.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))
ANSWERS = HERE / "answers"

os.environ["BOGO_NOW"] = "2026-12-09T09:00:00+01:00"
for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY"):
    os.environ.pop(k, None)

from bogolang import device  # noqa: E402
from bogolang.device import Device, ssh  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.snapshot import snapshot  # noqa: E402
from bogolang.topology import neighbors, topology  # noqa: E402


def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


# ---------------------------------------------------------------------------------------------
# The answers
# ---------------------------------------------------------------------------------------------

IOS_ROUTE = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area

Gateway of last resort is 192.0.2.1 to network 0.0.0.0

S*    0.0.0.0/0 [1/0] via 192.0.2.1
      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0
L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0
"""

NXOS_ROUTE = """\
IP Route Table for VRF "default"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

0.0.0.0/0, ubest/mbest: 1/0
    *via 192.0.2.1, [1/0], 3w2d, static
192.0.2.0/24, ubest/mbest: 1/0, attached
    *via 192.0.2.10, Vlan10, [0/0], 3w2d, direct
"""

ASA_ROUTE = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       * - candidate default, U - per-user static route, o - ODR
       P - periodic downloaded static route, + - replicated route

Gateway of last resort is 198.51.100.1 to network 0.0.0.0

S*       0.0.0.0 0.0.0.0 [1/0] via 198.51.100.1, outside
C        198.51.100.0 255.255.255.0 is directly connected, outside
L        198.51.100.10 255.255.255.255 is directly connected, outside
"""

CONFIG = "!\nhostname {name}\n!\nend\n"

# --- IOS and IOS-XE interface lists (1a-1, X1 to X5) -------------------------------------------

HEADER = "Interface              IP-Address      OK? Method Status                Protocol"


def pad(line: str) -> str:
    """F-A4: each row padded to 80 characters."""
    return line.ljust(80)


IOS_ROWS = [
    "GigabitEthernet0/0/0   192.0.2.10      YES NVRAM  up                    up",
    "GigabitEthernet0/0/1   198.51.100.1    YES manual up                    up",
    "GigabitEthernet0/0/2   unassigned      YES unset  administratively down down",
    "Te1/0/1                unassigned      YES unset  down                  down",
    "Loopback0              203.0.113.1     YES NVRAM  up                    up",
]

IF_X1 = "\n".join(
    ["Load for five secs: 2%/0%; one minute: 3%; five minutes: 3%",
     "Time source is NTP, 09:00:00.123 WAT Wed Dec 9 2026",
     "", pad(HEADER)] + [pad(r) for r in IOS_ROWS]) + "\n"
IF_X1B = "\n".join([HEADER] + IOS_ROWS) + "\n"
UNKNOWN_IF = "Interface GigabitEthernet0/0/3 is being reset"
IF_X2 = "\n".join([HEADER] + IOS_ROWS[:2] + [UNKNOWN_IF] + IOS_ROWS[2:]) + "\n"
IF_X2M = "\n".join([HEADER] + IOS_ROWS[:2] + [UNKNOWN_IF] + IOS_ROWS[2:4] + ["--More--"] + IOS_ROWS[4:]) + "\n"
IF_X3A = "\n".join([HEADER] + IOS_ROWS[:2]
                   + ["GigabitEthernet0/0/3   unassigned      YES unset  up                    testing"]
                   + IOS_ROWS[2:]) + "\n"
IF_X3B = "\n".join([HEADER] + IOS_ROWS[:2]
                   + ["GigabitEthernet0/0/3   unassigned      YES unset  down                  downstream"]
                   + IOS_ROWS[2:]) + "\n"
LOG_LINE = "%LINK-3-UPDOWN: Interface GigabitEthernet0/0/2, changed state to down"
IF_X4 = "\n".join([HEADER] + IOS_ROWS[:2] + [LOG_LINE] + IOS_ROWS[2:]) + "\n"
IF_X5 = ""
IF_X5B = "\n\n"
IF_HEADER_ONLY = HEADER + "\n"
IF_SAID = "Interface information is not available\n"

# --- NX-OS interface lists (1a-2, X6, X7) --------------------------------------------------------

NX_IF_CLEAN = """\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.10      protocol-up/link-up/admin-up
Eth1/49              198.51.100.10   protocol-down/link-down/admin-up

IP Interface Status for VRF "blue"(3)
Interface            IP Address      Interface Status
Vlan20               203.0.113.10    protocol-up/link-up/admin-up
"""

NX_UNNUM_FIRST = "mti6                 unnumbered      protocol-up/link-up/admin-up"
NX_UNNUM_BRACKET = "                     (loopback0)"

NX_IF_X6 = f"""\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.10      protocol-up/link-up/admin-up

IP Interface Status for VRF "blue"(3)
Interface            IP Address      Interface Status
Vlan20               203.0.113.10    protocol-up/link-up/admin-up
{NX_UNNUM_FIRST}
{NX_UNNUM_BRACKET}
Vlan30               203.0.113.30    protocol-down/link-down/admin-down
"""

NX_IF_X6A = f"""\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.10      protocol-up/link-up/admin-up
{NX_UNNUM_FIRST}
Vlan30               203.0.113.30    protocol-down/link-down/admin-down
"""

NX_IF_X6B = f"""\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.10      protocol-up/link-up/admin-up
{NX_UNNUM_FIRST}

{NX_UNNUM_BRACKET}
Vlan30               203.0.113.30    protocol-down/link-down/admin-down
"""

NX_UNNUM_TWO_STATES = "mti6                 unnumbered      protocol-up/link-up"
NX_IF_X6C = f"""\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.10      protocol-up/link-up/admin-up
{NX_UNNUM_TWO_STATES}
{NX_UNNUM_BRACKET}
"""

NX_IF_X6D = f"""\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.10      protocol-up/link-up/admin-up
{NX_UNNUM_BRACKET}
Vlan30               203.0.113.30    protocol-down/link-down/admin-down
"""

NX_UNKNOWN = "Interface Vlan40 is being created"
NX_IF_X7 = NX_IF_CLEAN.replace("Eth1/49 ", NX_UNKNOWN + "\nEth1/49 ")

# --- ASA and AireOS interface lists (X7) ---------------------------------------------------------

ASA_IF_CLEAN = """\
Interface                  IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0         198.51.100.10   YES CONFIG up                    up
GigabitEthernet0/1         192.0.2.1       YES CONFIG up                    up
GigabitEthernet0/2         unassigned      YES unset  administratively down down
Management0/0              unassigned      YES unset  down                  down
"""
ASA_UNKNOWN = "Interface GigabitEthernet0/3 is being reset"
ASA_IF_X7 = ASA_IF_CLEAN.replace("GigabitEthernet0/2 ", ASA_UNKNOWN + "\nGigabitEthernet0/2 ")

WLC_IF_CLEAN = """\

 Number of Interfaces.......................... 3

Interface Name                   Port Vlan Id  IP Address      Type    Ap Mgr Guest
-------------------------------- ---- -------- --------------- ------- ------ -----
management                       1    10       192.0.2.20      Static  Yes    No
service-port                     N/A  N/A      198.51.100.20   Static  No     No
virtual                          N/A  N/A      203.0.113.1     Static  No     No
"""
WLC_UNKNOWN = "Interface guest-lan is being created"
WLC_IF_X7 = WLC_IF_CLEAN.replace("service-port ", WLC_UNKNOWN + "\nservice-port ")

# --- CDP on IOS and IOS-XE (1a-4 to 1a-6, X8 to X14) -------------------------------------------


def ios_cdp_entry(name: str, local: str, remote: str, entry_lines: list[str], *, version: bool = True,
                  mgmt_lines: list[str] | None = None, interface_line: bool = True) -> str:
    lines = ["-------------------------", f"Device ID: {name}", "Entry address(es): "]
    lines += entry_lines
    lines += ["Platform: cisco C9300-48P,  Capabilities: Switch IGMP"]
    if interface_line:
        lines += [f"Interface: {local},  Port ID (outgoing port): {remote}"]
    lines += ["Holdtime : 150 sec", ""]
    if version:
        lines += ["Version :",
                  "Cisco IOS Software [Cupertino], Catalyst L3 Switch Software (CAT9K_IOSXE), Version 17.9.4a, "
                  "RELEASE SOFTWARE (fc3)",
                  "Copyright (c) 1986-2023 by Cisco Systems, Inc.", ""]
    lines += ["advertisement version: 2", "Duplex: full", "Management address(es): "]
    lines += mgmt_lines if mgmt_lines is not None else entry_lines
    lines += [""]
    return "\n".join(lines) + "\n"


def ios_cdp(*entries: str) -> str:
    return "".join(entries) + f"\nTotal cdp entries displayed : {len(entries)}\n"


A2 = ["  IP address: 192.0.2.2"]
A254 = ["  IP address: 192.0.2.254"]

CDP_X8 = ios_cdp(
    ios_cdp_entry("access-sw2.example.net", "GigabitEthernet1/0/1", "GigabitEthernet1/0/49", A2),
    ios_cdp_entry("edge-rt1", "GigabitEthernet1/0/48", "GigabitEthernet0/0/0", A254))
CDP_X9 = ios_cdp(
    ios_cdp_entry("access-sw2.example.net", "GigabitEthernet1/0/1", "GigabitEthernet1/0/49", A2, version=False),
    ios_cdp_entry("edge-rt1", "GigabitEthernet1/0/48", "GigabitEthernet0/0/0", A254))
V6_FIRST = ["  IPv6 address: FE80::2  (link-local)", "  IPv6 address: 2001:DB8::2  (global unicast)",
            "  IP address: 192.0.2.2"]
CDP_X10 = ios_cdp(
    ios_cdp_entry("access-sw2.example.net", "GigabitEthernet1/0/1", "GigabitEthernet1/0/49", V6_FIRST),
    ios_cdp_entry("edge-rt1", "GigabitEthernet1/0/48", "GigabitEthernet0/0/0", A254))
CLNS = "  CLNS address: 49.0001.0000.0000.0002.00"
CDP_X11 = ios_cdp(
    ios_cdp_entry("access-sw2.example.net", "GigabitEthernet1/0/1", "GigabitEthernet1/0/49", A2 + [CLNS]),
    ios_cdp_entry("edge-rt1", "GigabitEthernet1/0/48", "GigabitEthernet0/0/0", A254))
CDP_NOPORT = ios_cdp(
    ios_cdp_entry("access-sw2.example.net", "GigabitEthernet1/0/1", "GigabitEthernet1/0/49", A2,
                  interface_line=False),
    ios_cdp_entry("edge-rt1", "GigabitEthernet1/0/48", "GigabitEthernet0/0/0", A254))
CDP_V6_AFTER = ios_cdp(
    ios_cdp_entry("access-sw2.example.net", "GigabitEthernet1/0/1", "GigabitEthernet1/0/49",
                  ["  IP address: 192.0.2.2", "  IPv6 address: FE80::2  (link-local)"]))

# --- LLDP on IOS and IOS-XE (X12, X13, X18) ------------------------------------------------------

DASH = "------------------------------------------------"


def ios_lldp_entry(local: str, name: str | None, port: str, addr_lines: list[str]) -> list[str]:
    lines = [f"Local Intf: {local}", "Chassis id: 0050.5600.0001", f"Port id: {port}",
             f"Port Description: {port}"]
    if name is not None:
        lines += [f"System Name: {name}"]
    lines += ["", "System Description: ",
              "Cisco IOS Software [Amsterdam], ISR Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), Version 17.3.4a",
              "Copyright (c) 1986-2021 by Cisco Systems, Inc.", "",
              "Time remaining: 101 seconds",
              "System Capabilities: B,R",
              "Enabled Capabilities: R",
              "Management Addresses:"]
    lines += addr_lines
    lines += ["Auto Negotiation - not supported",
              "Physical media capabilities - not advertised",
              "Media Attachment Unit type - not advertised",
              "Vlan ID: - not advertised", ""]
    return lines


def ios_lldp(*entries: list[str], dashes: bool = True) -> str:
    lines: list[str] = []
    for e in entries:
        if dashes or not lines:
            lines.append(DASH)
        lines += e
    lines += ["", f"Total entries displayed: {len(entries)}", ""]
    return "\n".join(lines)


LLDP_CLEAN = ios_lldp(
    ios_lldp_entry("Gi1/0/48", "edge-rt1", "Gi0/0/0", ["    IP: 192.0.2.254", "    OID:",
                                                         "        1.3.6.1.4.1.9.5.1."]),
    ios_lldp_entry("Gi1/0/2", "access-sw3", "Gi1/0/50", ["    IP: 192.0.2.3", "    IPV6: 2001:DB8::3"]))
LLDP_X18 = ios_lldp(
    ios_lldp_entry("Gi1/0/48", "edge-rt1", "Gi0/0/0", ["    IP: 192.0.2.254"]),
    ios_lldp_entry("Gi1/0/2", None, "Gi1/0/50", ["    IP: 192.0.2.3"]))
NSAP = "    NSAP: 49.0001.0000.0000.0003.00"
LLDP_X12 = ios_lldp(
    ios_lldp_entry("Gi1/0/48", "edge-rt1", "Gi0/0/0", ["    IP: 192.0.2.254"]),
    ios_lldp_entry("Gi1/0/2", "access-sw3", "Gi1/0/50", ["    IP: 192.0.2.3", NSAP]))
LLDP_LOST = ios_lldp(
    ios_lldp_entry("Gi1/0/48", "edge-rt1", "Gi0/0/0", ["    IP: 192.0.2.254"]),
    ios_lldp_entry("Gi1/0/2", "access-sw3", "Gi1/0/50", ["    IP: 192.0.2.3"]), dashes=False)
LLDP_OTHER_PORT = ios_lldp(
    ios_lldp_entry("Gi1/0/2", "access-sw3", "Gi1/0/50", ["    IP: 192.0.2.3"]))

# --- NX-OS CDP (X19) ----------------------------------------------------------------------------


def nx_cdp_entry(chassis: str, name: str, local: str, remote: str, iface_head: str, iface_lines: list[str],
                 mgmt_lines: list[str]) -> str:
    lines = ["----------------------------------------", f"Device ID:{chassis}", f"System Name: {name}", "",
             iface_head] + iface_lines + [
        "Platform: N9K-C93180YC-EX, Capabilities: Router Switch IGMP Filtering Supports-STP-Dispute",
        f"Interface: {local}, Port ID (outgoing port): {remote}",
        "Holdtime: 170 sec", "",
        "Version:",
        "Cisco Nexus Operating System (NX-OS) Software, Version 9.3(8)", "",
        "Advertisement Version: 2", "",
        "Native VLAN: 1",
        "Duplex: full", "",
        "MTU: 1500",
        "Physical Location: lab",
        "Mgmt address(es):"] + mgmt_lines
    return "\n".join(lines) + "\n"


NXC_CLEAN = nx_cdp_entry("SW1(FOC12345678)", "SW1", "Ethernet1/1", "Ethernet1/1", "Interface address(es):",
                         ["    IPv4 Address: 192.0.2.11"], ["    IPv4 Address: 198.51.100.11"])
NXC_X19A = nx_cdp_entry("SW1(FOC12345678)", "SW1", "Ethernet1/1", "Ethernet1/1", "Interface address(es): 1",
                        ["    IPv4 Address: 192.0.2.11"], ["    IPv4 Address: 198.51.100.11"])
NXC_X19B = nx_cdp_entry("SW1(FOC12345678)", "SW1", "Ethernet1/1", "Ethernet1/1", "Interface address(es):",
                        ["    IPv4 Address: 192.0.2.11"],
                        ["    IPv6 Address: 2001:db8::11", "    IPv4 Address: 198.51.100.11"])

# --- NX-OS LLDP (X16, X17) ----------------------------------------------------------------------


def nx_lldp_entry(local: str, name_line: str | None, port: str, vlan: bool = True) -> list[str]:
    lines = ["Chassis id: 0050.5600.0011", f"Port id: {port}", f"Local Port id: {local}",
             "Port Description: uplink"]
    if name_line is not None:
        lines.append(name_line)
    lines += ["System Description: Cisco Nexus Operating System (NX-OS) Software 9.3(8)",
              "Time remaining: 99 seconds",
              "System Capabilities: B, R",
              "Enabled Capabilities: B, R",
              "Management Address: 192.0.2.12",
              "Management Address IPV6: not advertised"]
    if vlan:
        lines.append("Vlan ID: 1")
    lines.append("")
    return lines


def nx_lldp(*entries: list[str]) -> str:
    lines = ["Capability codes:",
             "  (R) Router, (B) Bridge, (T) Telephone, (C) DOCSIS Cable Device",
             "  (W) WLAN Access Point, (P) Repeater, (S) Station, (O) Other",
             "Device ID            Local Intf      Hold-time  Capability  Port ID", ""]
    for e in entries:
        lines += e
    lines += [f"Total entries displayed: {len(entries)}", ""]
    return "\n".join(lines)


NXL_CLEAN = nx_lldp(nx_lldp_entry("Eth1/1", "System Name: SW2", "Ethernet1/1"),
                    nx_lldp_entry("Eth1/2", "System Name: SW3", "Ethernet1/2"))
NXL_X16 = nx_lldp(nx_lldp_entry("Eth1/1", "System Name: SW2", "Ethernet1/1", vlan=False),
                  nx_lldp_entry("Eth1/2", "System Name: SW3", "Ethernet1/2"))
NXL_X17A = nx_lldp(nx_lldp_entry("Eth1/1", "System Name: SW2", "Ethernet1/1"),
                   nx_lldp_entry("Eth1/2", None, "Ethernet1/2"))
NXL_X17B = nx_lldp(nx_lldp_entry("Eth1/1", "System Name: SW2", "Ethernet1/1"),
                   nx_lldp_entry("Eth1/2", "System Name: not advertised", "Ethernet1/2"))
NXL_X17C = nx_lldp(nx_lldp_entry("Eth1/1", "System Name: SW2", "Ethernet1/1"),
                   nx_lldp_entry("Eth1/2", "System Name: lab switch", "Ethernet1/2"))
NXL_CASE = nx_lldp([ln.replace("Chassis id:", "Chassis ID:") for ln in
                    nx_lldp_entry("Eth1/1", "System Name: SW2", "Ethernet1/1", vlan=False)],
                   nx_lldp_entry("Eth1/2", "System Name: SW3", "Ethernet1/2"))

# --- AireOS CDP (X20) ---------------------------------------------------------------------------


def wlc_cdp_entry(name: str, entry_lines: list[str]) -> str:
    lines = [f"Device ID: {name}", "Entry address(es): "] + entry_lines + [
        "Platform: cisco WS-C3850-24P,  Capabilities: Router Switch IGMP ",
        "Interface: 1,  Port ID (outgoing port): GigabitEthernet1/0/10",
        "Holdtime : 155 sec", "",
        "Version :",
        "Cisco IOS Software, IOS-XE Software, Catalyst L3 Switch Software (CAT3K_CAA-UNIVERSALK9-M), Version 16.9.5",
        "",
        "advertisement version: 2",
        "Duplex: full", ""]
    return "\n".join(lines) + "\n"


WLC_CDP_CLEAN = wlc_cdp_entry("core-sw1.example.net", ["  IP address: 192.0.2.1"])
WLC_CDP_X20 = wlc_cdp_entry("core-sw1.example.net",
                            ["  IP address: 192.0.2.1", "  IPv6 address: FE80::1  (link-local)"])
WLC_CDP_X20B = wlc_cdp_entry("core-sw1.example.net",
                             ["  IP address: 192.0.2.1", "", "  IP address: 192.0.2.99"])

# --- Junos (X15, 1a-8) --------------------------------------------------------------------------

JUNOS_HEAD = ('<rpc-reply xmlns:junos="http://xml.juniper.net/junos/26.2R1.7/junos">\n'
              '    <lldp-neighbors-information xmlns="http://xml.juniper.net/junos/26.2R0/lldp-mtx" '
              'junos:style="detail">\n')
JUNOS_TAIL = ("    </lldp-neighbors-information>\n    <cli>\n        <banner></banner>\n    </cli>\n"
              "</rpc-reply>\n")


def junos_entry(local: str, name: str | None, chassis: str | None, port: str, addr: str) -> str:
    lines = ["        <lldp-neighbor-information>",
             f"            <lldp-local-interface>{local}</lldp-local-interface>",
             "            <lldp-index>1</lldp-index>"]
    if chassis is not None:
        lines.append(f"            <lldp-remote-chassis-id>{chassis}</lldp-remote-chassis-id>")
    lines += ["            <lldp-remote-port-id-subtype>Interface name</lldp-remote-port-id-subtype>",
              f"            <lldp-remote-port-id>{port}</lldp-remote-port-id>"]
    if name is not None:
        lines.append(f"            <lldp-remote-system-name>{name}</lldp-remote-system-name>")
    lines += ["            <lldp-remote-management-address-info>",
              f"                <lldp-remote-management-address>{addr}</lldp-remote-management-address>",
              "                <lldp-remote-management-address-type>IPv4(1)</lldp-remote-management-address-type>",
              "            </lldp-remote-management-address-info>",
              "        </lldp-neighbor-information>"]
    return "\n".join(lines) + "\n"


JUNOS_LLDP_CLEAN = JUNOS_HEAD + junos_entry("ge-0/0/0", "lab-sw2", "00:00:5e:00:53:10", "ge-0/0/1",
                                            "192.0.2.15") + JUNOS_TAIL
JUNOS_LLDP_X15 = JUNOS_HEAD + junos_entry("ge-0/0/0", "lab-sw2", "00:00:5e:00:53:10", "ge-0/0/1",
                                          "192.0.2.15") + junos_entry("ge-0/0/1", None, None, "ge-0/0/2",
                                                                      "192.0.2.16") + JUNOS_TAIL
JUNOS_LLDP_CHASSIS_ONLY = JUNOS_HEAD + junos_entry("ge-0/0/0", "lab-sw2", "00:00:5e:00:53:10", "ge-0/0/1",
                                                   "192.0.2.15") + junos_entry(
    "ge-0/0/1", None, "00:00:5e:00:53:11", "ge-0/0/2", "192.0.2.16") + JUNOS_TAIL

SW1 = TREE / "tests" / "vrf_golden" / "answers" / "sw1"


def junos_terse_no_name() -> str:
    text = (SW1 / "show_interfaces_terse_display_xml.txt").read_text(encoding="utf-8")
    first = "            <name>lc-0/0/0</name>\n"
    assert first in text
    return text.replace(first, "", 1)


# ---------------------------------------------------------------------------------------------
# The devices of each case: name -> (platform, {command: answer})
# ---------------------------------------------------------------------------------------------

IOS_CMD = {"route": "show ip route", "cdp": "show cdp neighbors detail", "lldp": "show lldp neighbors detail",
           "if": "show ip interface brief", "cfg": "show running-config"}


def ios_dev(name: str, platform: str = "iosxe", *, ifs: str = IF_X1B, cdp: str = CDP_X8,
            lldp: str | None = None) -> tuple[str, dict[str, str]]:
    files = {"show ip route": IOS_ROUTE, "show cdp neighbors detail": cdp, "show ip interface brief": ifs,
             "show running-config": CONFIG.format(name=name)}
    if lldp is not None:
        files["show lldp neighbors detail"] = lldp
    return platform, files


def nx_dev(name: str, *, ifs: str = NX_IF_CLEAN, cdp: str = NXC_CLEAN, lldp: str | None = None
           ) -> tuple[str, dict[str, str]]:
    files = {"show ip route": NXOS_ROUTE, "show cdp neighbors detail": cdp, "show ip interface brief": ifs,
             "show running-config": CONFIG.format(name=name)}
    if lldp is not None:
        files["show lldp neighbors detail"] = lldp
    return "nxos", files


def asa_dev(name: str, ifs: str) -> tuple[str, dict[str, str]]:
    return "asa", {"show route": ASA_ROUTE, "show interface ip brief": ifs,
                   "show running-config": CONFIG.format(name=name)}


def wlc_dev(name: str, *, ifs: str = WLC_IF_CLEAN, cdp: str = WLC_CDP_CLEAN) -> tuple[str, dict[str, str]]:
    return "aireos", {"show cdp neighbors detail": cdp, "show interface summary": ifs,
                      "show run-config commands": "config sysname " + name + "\n"}


def junos_dev(lldp: str, terse: str | None = None) -> tuple[str, dict[str, str]]:
    return "junos", {
        "show route active-path | display xml": (SW1 / "show_route_active_path_display_xml.txt").read_text(
            encoding="utf-8"),
        "show lldp neighbors detail | display xml": lldp,
        "show interfaces terse | display xml": terse if terse is not None else (
            SW1 / "show_interfaces_terse_display_xml.txt").read_text(encoding="utf-8"),
        "show configuration": (SW1 / "show_configuration.txt").read_text(encoding="utf-8"),
    }


DEVICES: dict[str, tuple[str, dict[str, str]]] = {
    # interfaces, ios and iosxe
    "if-x1": ios_dev("if-x1", ifs=IF_X1),
    "if-x1b": ios_dev("if-x1b", "ios", ifs=IF_X1B),
    "if-x2": ios_dev("if-x2", ifs=IF_X2),
    "if-x2m": ios_dev("if-x2m", ifs=IF_X2M),
    "if-x2ios": ios_dev("if-x2ios", "ios", ifs=IF_X2),
    "if-x3a": ios_dev("if-x3a", ifs=IF_X3A),
    "if-x3b": ios_dev("if-x3b", ifs=IF_X3B),
    "if-x4": ios_dev("if-x4", ifs=IF_X4),
    "if-x5": ios_dev("if-x5", ifs=IF_X5),
    "if-x5b": ios_dev("if-x5b", ifs=IF_X5B),
    "if-hdr": ios_dev("if-hdr", ifs=IF_HEADER_ONLY),
    "if-said": ios_dev("if-said", ifs=IF_SAID),
    # interfaces, nxos
    "nx-clean": nx_dev("nx-clean"),
    "nx-x6": nx_dev("nx-x6", ifs=NX_IF_X6),
    "nx-x6a": nx_dev("nx-x6a", ifs=NX_IF_X6A),
    "nx-x6b": nx_dev("nx-x6b", ifs=NX_IF_X6B),
    "nx-x6c": nx_dev("nx-x6c", ifs=NX_IF_X6C),
    "nx-x6d": nx_dev("nx-x6d", ifs=NX_IF_X6D),
    "nx-x7": nx_dev("nx-x7", ifs=NX_IF_X7),
    "nx-empty": nx_dev("nx-empty", ifs=""),
    # interfaces, asa and aireos
    "fw-clean": asa_dev("fw-clean", ASA_IF_CLEAN),
    "fw-x7": asa_dev("fw-x7", ASA_IF_X7),
    "fw-empty": asa_dev("fw-empty", ""),
    "wlc-clean": wlc_dev("wlc-clean"),
    "wlc-x7": wlc_dev("wlc-x7", ifs=WLC_IF_X7),
    # CDP and LLDP, ios and iosxe
    "cdp-x8": ios_dev("cdp-x8", cdp=CDP_X8, lldp=LLDP_CLEAN),
    "cdp-x9": ios_dev("cdp-x9", cdp=CDP_X9, lldp=LLDP_OTHER_PORT),
    "cdp-x10": ios_dev("cdp-x10", cdp=CDP_X10, lldp=LLDP_OTHER_PORT),
    "cdp-x11": ios_dev("cdp-x11", cdp=CDP_X11, lldp=LLDP_OTHER_PORT),
    "cdp-noport": ios_dev("cdp-noport", cdp=CDP_NOPORT, lldp=LLDP_OTHER_PORT),
    "cdp-v6after": ios_dev("cdp-v6after", "ios", cdp=CDP_V6_AFTER, lldp=LLDP_OTHER_PORT),
    "lldp-x12": ios_dev("lldp-x12", cdp=ios_cdp(), lldp=LLDP_X12),
    "lldp-lost": ios_dev("lldp-lost", cdp=ios_cdp(), lldp=LLDP_LOST),
    "lldp-x18": ios_dev("lldp-x18", cdp=ios_cdp(), lldp=LLDP_X18),
    "both-x14": ios_dev("both-x14", cdp=CDP_X9, lldp=LLDP_LOST),
    "good-x14": ios_dev("good-x14", cdp=CDP_X8, lldp=LLDP_CLEAN),
    # nxos CDP and LLDP
    "nxc-clean": nx_dev("nxc-clean", cdp=NXC_CLEAN, lldp=NXL_CLEAN),
    "nxc-x19a": nx_dev("nxc-x19a", cdp=NXC_X19A, lldp=NXL_CLEAN),
    "nxc-x19b": nx_dev("nxc-x19b", cdp=NXC_X19B, lldp=NXL_CLEAN),
    "nxl-x16": nx_dev("nxl-x16", cdp=NXC_CLEAN, lldp=NXL_X16),
    "nxl-x17a": nx_dev("nxl-x17a", cdp=NXC_CLEAN, lldp=NXL_X17A),
    "nxl-x17b": nx_dev("nxl-x17b", cdp=NXC_CLEAN, lldp=NXL_X17B),
    "nxl-x17c": nx_dev("nxl-x17c", cdp=NXC_CLEAN, lldp=NXL_X17C),
    "nxl-case": nx_dev("nxl-case", cdp=NXC_CLEAN, lldp=NXL_CASE),
    # aireos CDP
    "wlc-x20": wlc_dev("wlc-x20", cdp=WLC_CDP_X20),
    "wlc-x20b": wlc_dev("wlc-x20b", cdp=WLC_CDP_X20B),
    # junos
    "j-clean": junos_dev(JUNOS_LLDP_CLEAN),
    "j-x15": junos_dev(JUNOS_LLDP_X15),
    "j-chassis": junos_dev(JUNOS_LLDP_CHASSIS_ONLY),
    "j-ifname": junos_dev(JUNOS_LLDP_CLEAN, junos_terse_no_name()),
}

ADDRESSES = {"ios": "192.0.2.", "iosxe": "192.0.2.", "nxos": "198.51.100.", "asa": "198.51.100.",
             "aireos": "203.0.113.", "junos": "203.0.113."}


def dev(name: str) -> Device:
    platform = DEVICES[name][0]
    n = sorted(DEVICES).index(name) + 1
    return Device(name=name, ip=IP(f"{ADDRESSES[platform]}{n}"), platform=platform)


# ---------------------------------------------------------------------------------------------
# The calls and their shapes
# ---------------------------------------------------------------------------------------------


def row_dicts(rows: Any) -> list[dict[str, Any]]:
    return [{c: r[c] for c in r.columns} for r in rows]


def shape_snapshot(s: Any) -> dict[str, Any]:
    return {"neighbors": row_dicts(s.neighbors), "interfaces": row_dicts(s.interfaces)}


def shape_neighbors(ns: Any) -> list[list[Any]]:
    return [[n.device, str(n.local_port), n.name, n.port, n.platform, None if n.ip is None else str(n.ip),
             n.source] for n in ns]


def shape_topology(t: Any) -> dict[str, Any]:
    return {"nodes": list(t.nodes), "links": [[k.a, str(k.a_port), k.b, str(k.b_port)] for k in t.links],
            "failed": [list(f) for f in t.failed]}


def table_of(name: str, command: str) -> Callable[[], Any]:
    def go() -> Any:
        with ssh(dev(name)) as s:
            return s.show(command).table()
    return go


CALLS: list[tuple[str, Callable[[], Any], Callable[[Any], Any]]] = []
for _name in DEVICES:
    CALLS.append((f"snapshot {_name}", (lambda n=_name: snapshot(dev(n))), shape_snapshot))
    if DEVICES[_name][0] != "asa":
        CALLS.append((f"neighbors {_name}", (lambda n=_name: neighbors(dev(n))), shape_neighbors))
CALLS.append(("topology both-x14 good-x14", lambda: topology([dev("both-x14"), dev("good-x14")], parallel=1),
              shape_topology))
CALLS.append(("topology cdp-x9", lambda: topology([dev("cdp-x9")], parallel=1), shape_topology))
for _name, _cmd in (("if-x1", "show ip interface brief"), ("if-x2", "show ip interface brief"),
                    ("nx-x6", "show ip interface brief"), ("nx-x7", "show ip interface brief"),
                    ("fw-x7", "show interface ip brief"), ("wlc-x7", "show interface summary"),
                    ("cdp-x9", "show cdp neighbors detail"), ("cdp-x10", "show cdp neighbors detail"),
                    ("nxc-x19b", "show cdp neighbors detail"), ("nxl-x17a", "show lldp neighbors detail")):
    CALLS.append((f"table {_name} {_cmd}", table_of(_name, _cmd), row_dicts))


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def clean(text: str) -> str:
    return text.replace(str(ANSWERS), "<ANSWERS>")


def run(fn: Callable[[], Any], shape: Callable[[Any], Any]) -> dict[str, Any]:
    start = len(device.record())
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            out: dict[str, Any] = {"result": shape(fn())}
        except Exception as e:  # noqa: BLE001
            out = {"raises": [type(e).__name__, clean(str(e))]}
    out["record"] = [[e.device, e.command, e.ok, None if e.error is None else clean(str(e.error))]
                     for e in device.record()[start:]]
    out["stderr"] = clean(err.getvalue())
    return out


def main() -> None:
    if ANSWERS.exists():
        shutil.rmtree(ANSWERS)
    for name, (_platform, files) in DEVICES.items():
        (ANSWERS / name).mkdir(parents=True)
        for command, text in files.items():
            with open(ANSWERS / name / f"{slug(command)}.txt", "w", encoding="utf-8", newline="") as f:
                f.write(text)
    os.environ["BOGO_REPLAY"] = str(ANSWERS)
    device._Live = no_live  # type: ignore[assignment,misc]
    device._RECORD.clear()
    result: dict[str, Any] = {"commit": "9da1301",
                              "devices": {n: [p, str(dev(n).ip)] for n, (p, _f) in DEVICES.items()},
                              "calls": {}}
    for key, fn, shape in CALLS:
        result["calls"][key] = run(fn, shape)
    (HERE / "today.json").write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(CALLS)} calls captured into {HERE / 'today.json'}")


if __name__ == "__main__":
    main()
