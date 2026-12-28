"""Made-up answers of the independent tests of pair one of the second half of part 1 of 0.4.0 (steps 1c, 1e,
1d-a; DESIGN.md 91.10). Written by the independent test writer from the contract and from the forms of the saved
answers of the repository (tests/junos_real, tests/ipv6_lab, tests/tables_golden). Document ranges only.

Read by tests/pair1_golden/capture.py (once, at 10c2979) and by the three test files. Never change a text here
once the golden is captured: the golden records what 0.3.0 did with these very texts.
"""
from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
REAL = TESTS / "junos_real"
LAB = TESTS / "ipv6_lab"


def read(p: Path) -> str:
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()


# ==============================================================================================
# Step 1c: Junos routes
# ==============================================================================================

ROUTES = "show route active-path | display xml"


def cmd4(vrf: str) -> str:
    return f"show route active-path table {vrf}.inet.0 | display xml"


def cmd6(vrf: str) -> str:
    return f"show route active-path table {vrf}.inet6.0 | display xml"


GLOBAL = read(REAL / "show_route_active_path_display_xml.txt")  # F-B17: inet.0 then inet6.0
GLOBAL_F1 = read(REAL / "vrf" / "global_with_instances.txt")  # inet.0, BOGO-A.inet.0, BOGO-B.inet.0, inet6.0
F2 = read(REAL / "vrf" / "table_BOGO-A.txt")
F3 = read(REAL / "vrf" / "table_BOGO-B.txt")
F6 = read(REAL / "vrf" / "table_mgmt_junos_empty.txt")  # J2 form
F7 = read(REAL / "vrf" / "table_NOPE-X_error.txt")  # J3 form
F8 = read(REAL / "vrf" / "table_BOGO_two_tables.txt")  # J1, two tables
F9 = read(REAL / "vrf" / "instance.txt")

_INET6 = re.compile(r"<table-name>inet6\.0</table-name>")
_INET4 = re.compile(r"<table-name>inet\.0</table-name>")

# X124: a whole answer with no route-table named inet6.0
NO_INET6 = re.sub(r"<route-table>\s*<table-name>inet6\.0</table-name>.*?</route-table>\s*", "", GLOBAL,
                  flags=re.DOTALL)
assert "inet6.0" not in NO_INET6 and "inet.0" in NO_INET6

# READING 1: a table inet6.0 that holds no rt at all
EMPTY_INET6 = re.sub(r"(<table-name>inet6\.0</table-name>).*?(</route-table>)", r"\1\n        \2", GLOBAL,
                     flags=re.DOTALL)

NOENTRY6_DEST = "2001:db8:6::/64"
RT_NOENTRY6 = f"<rt><rt-destination>{NOENTRY6_DEST}</rt-destination></rt>"
# X122: an rt of inet6.0 with no rt-entry
BAD6_NOENTRY = _INET6.sub(lambda m: m[0] + "\n" + RT_NOENTRY6, GLOBAL, count=1)

V4DEST = "192.0.2.0/24"
RT_V4_IN_6 = (f"<rt><rt-destination>{V4DEST}</rt-destination><rt-entry><active-tag>*</active-tag><current-active/>"
              "<protocol-name>Static</protocol-name><preference>5</preference><nh-type>Discard</nh-type></rt-entry>"
              "</rt>")
# X122, second form: an inet6.0 route whose destination is version 4
BAD6_V4DEST = _INET6.sub(lambda m: m[0] + "\n" + RT_V4_IN_6, GLOBAL, count=1)

NOENTRY4_DEST = "198.51.100.128/25"
# X123: an rt of inet.0 with no rt-entry (the inet6.0 part is whole)
BAD4_NOENTRY = _INET4.sub(lambda m: m[0] + f"\n<rt><rt-destination>{NOENTRY4_DEST}</rt-destination></rt>", GLOBAL,
                          count=1)


def junos_table(*tables: tuple[str, str]) -> str:
    """A route-information answer holding these route-tables (name, rt elements), in order."""
    body = "".join(f"        <route-table>\n            <table-name>{n}</table-name>\n{rts}        </route-table>\n"
                   for n, rts in tables)
    return ('<rpc-reply xmlns:junos="http://xml.juniper.net/junos/26.2R1.7/junos">\n'
            '    <route-information xmlns="http://xml.juniper.net/junos/26.2R0/junos-routing">\n'
            "        <!-- keepalive -->\n" + body + "    </route-information>\n"
            "    <cli>\n        <banner></banner>\n    </cli>\n</rpc-reply>\n")


RT6_A = ("            <rt junos:style=\"brief\">\n"
         "                <rt-destination>2001:db8:a::1/128</rt-destination>\n"
         "                <rt-entry>\n"
         "                    <active-tag>*</active-tag>\n"
         "                    <current-active/>\n"
         "                    <protocol-name>Direct</protocol-name>\n"
         "                    <preference>0</preference>\n"
         "                    <nh>\n"
         "                        <selected-next-hop/>\n"
         "                        <via>lo0.1</via>\n"
         "                    </nh>\n"
         "                </rt-entry>\n"
         "            </rt>\n")

RT6_Y = RT6_A.replace("2001:db8:a::1/128", "2001:db8:b::/48").replace("lo0.1", "lo0.2")

V6_A = junos_table(("BOGO-A.inet6.0", RT6_A))  # X125
V6_J2 = F6  # X126: a route-information with no table and no error
V6_J3 = F7  # X127: a route-table-error, "No routing tables matching specification."
V6_ERRLINE = "error: syntax error, expecting <command>: inet6\n"  # X127: not the XML asked, a refusal line
V6_NOTXML = "this is not an answer\n"  # X127: not the XML asked, no refusal line
V6_Y = junos_table(("Y.inet6.0", RT6_Y))  # X128
V6_YZ = junos_table(("Y.inet6.0", RT6_Y), ("Z.inet6.0", RT6_Y))  # X128
V6_A_AND_Y = junos_table(("Y.inet6.0", RT6_Y), ("BOGO-A.inet6.0", RT6_A))  # READING 6
V6_A_BAD = junos_table(("BOGO-A.inet6.0", RT6_A + "            " + RT_NOENTRY6 + "\n"))  # U11 in a VRF
V6_A_V4DEST = junos_table(("BOGO-A.inet6.0", "            " + RT_V4_IN_6 + "\n"))  # U11 in a VRF

# ==============================================================================================
# Step 1e: neighbours
# ==============================================================================================

CDP = "show cdp neighbors detail"
LLDP = "show lldp neighbors detail"
JLLDP = "show lldp neighbors detail | display xml"
CDP_OFF = "% CDP is not enabled\n"
LLDP_OFF = "% LLDP is not enabled\n"

LAB_CDP_R1 = read(LAB / "R1" / "show_cdp_neighbors_detail.txt")
LAB_LLDP_R1 = read(LAB / "R1" / "show_lldp_neighbors_detail.txt")


def cdp_entry(name: str, entry: list[str], mgmt: list[str] | None, local: str = "Ethernet0/1",
              port: str = "Ethernet0/1") -> str:
    """One IOS CDP entry of the lab form (tests/ipv6_lab/R1/show_cdp_neighbors_detail.txt). entry and mgmt: the
    address lines, written whole (two spaces in front). mgmt None: no Management address(es) block."""
    out = ["-------------------------", f"Device ID: {name}", "Entry address(es): ", *entry,
           "Platform: Linux Unix,  Capabilities: Router ",
           f"Interface: {local},  Port ID (outgoing port): {port}", "Holdtime : 139 sec", "", "Version :",
           "Cisco IOS Software [IOSXE], Linux Software (X86_64BI_LINUX-ADVENTERPRISEK9-M), Version 26.02.1, "
           "RELEASE SOFTWARE (fc3)", "", "advertisement version: 2", "Duplex: full"]
    if mgmt is not None:
        out += ["Management address(es): ", *mgmt]
    return "\n".join(out) + "\n\n"


def cdp(*entries: str) -> str:
    return "".join(entries) + f"\nTotal cdp entries displayed : {len(entries)}\n"


def lldp_entry(name: str, addresses: list[str], local: str = "Et0/1", port: str = "Et0/1") -> str:
    """One IOS LLDP entry of the lab form. addresses: the lines under Management Addresses:, written whole."""
    out = ["------------------------------------------------", f"Local Intf: {local}",
           "Local Intf service instance: -", "Chassis id: aabb.cc00.0200", f"Port id: {port}",
           f"Port Description: {port}", f"System Name: {name}", "", "System Description: ",
           "Cisco IOS Software [IOSXE], Linux Software (X86_64BI_LINUX-ADVENTERPRISEK9-M), Version 26.02.1, "
           "RELEASE SOFTWARE (fc3)", "", "Time remaining: 90 seconds", "System Capabilities: B,R",
           "Enabled Capabilities: R", "Management Addresses:", *addresses, "Auto Negotiation - not supported",
           "Physical media capabilities - not advertised", "Media Attachment Unit type - not advertised",
           "Vlan ID: - not advertised", "Peer Source MAC: aabb.cc00.0210", ""]
    return "\n".join(out) + "\n"


def lldp(*entries: str) -> str:
    return "".join(entries) + f"\nTotal entries displayed: {len(entries)}\n"


def ip4(a: str) -> str:
    return f"  IP address: {a}"


def ip6(a: str, kind: str = "global unicast") -> str:
    return f"  IPv6 address: {a}  ({kind})"


# X145: the made-up entries
CDP_MGMT_OTHER = cdp(cdp_entry("R2.lab.example", [ip4("192.0.2.2"), ip6("2001:DB8:0:A::2"),
                                                  ip6("FE80::A8BB:CCFF:FE00:210", "link-local")], [ip4("192.0.2.99")]))
CDP_MGMT_ONLY4 = cdp(cdp_entry("R2.lab.example", [ip6("FE80::98", "link-local")], [ip4("192.0.2.98")]))
# READING 4: a global IPv6 address in Entry address(es), an IPv4 one only in Management address(es)
CDP_MGMT_ONLY4_GLOBAL6 = cdp(cdp_entry("R2.lab.example", [ip6("2001:DB8::97")], [ip4("192.0.2.97")]))
# X146
CDP_G6_LL = cdp(cdp_entry("R3.lab.example", [ip6("2001:DB8::3"), ip6("FE80::3", "link-local")], None))
CDP_LL_ONLY = cdp(cdp_entry("R3.lab.example", [ip6("FE80::3", "link-local")], None))
CDP_ULA = cdp(cdp_entry("R3.lab.example", [ip6("FE80::3", "link-local"), ip6("FD00::1", "unique local")], None))
CDP_MCAST = cdp(cdp_entry("R3.lab.example", [ip6("FF02::1", "multicast")], None))
CDP_LOOPBACK6 = cdp(cdp_entry("R3.lab.example", [ip6("::1", "loopback")], None))
CDP_ZONE = cdp(cdp_entry("R3.lab.example", [ip6("2001:DB8::3"), ip6("FE80::1%Vlan1", "link-local")], None))
# 1e-1 "each once (by IP equality)": the same address in two writings
CDP_SAME_TWICE = cdp(cdp_entry("R3.lab.example", [ip4("192.0.2.3"), ip6("2001:DB8::3")],
                               [ip4("192.0.2.3"), "  IPv6 address: 2001:db8:0:0::3  (global unicast)"]))
# X147
LLDP_V6_ONLY = lldp(lldp_entry("R4.lab.example", ["    IPV6: 2001:DB8::4"]))
LLDP_TWO = lldp(lldp_entry("R4.lab.example", ["    IP: 192.0.2.41", "    IPV6: 2001:DB8::41"], "Et0/1", "Et0/1"),
                lldp_entry("R5.lab.example", ["    IP: 192.0.2.51", "    IPV6: 2001:DB8::51"], "Et0/2", "Et0/2"))
LLDP_OID = lldp(lldp_entry("R4.lab.example", ["    IP: 192.0.2.40", "    OID:", "        1.3.6.1.4.1.9.5.1.4.1.1",
                                              "    IPV6: 2001:DB8::40"]))
# X148: CDP IPv4 only and LLDP IPv6 only, one port
CDP_V4_ONLY = cdp(cdp_entry("R6.lab.example", [ip4("192.0.2.6")], None))
LLDP_V6_ONLY_R6 = lldp(lldp_entry("R6.lab.example", ["    IPV6: 2001:DB8::6"]))
# X148, second form (PF100): CDP link-local only, LLDP a global IPv6 address
CDP_LL_ONLY_R6 = cdp(cdp_entry("R6.lab.example", [ip6("FE80::6", "link-local")], None))
# X149: an IOS LLDP entry with two IP: lines
LLDP_TWO_IP = lldp(lldp_entry("R7.lab.example", ["    IP: 192.0.2.71", "    IP: 192.0.2.72"]))


def nx_cdp_entry(name: str, iface: list[str] | None, mgmt: list[str] | None, local: str = "Ethernet1/7") -> str:
    """One NX-OS CDP entry of the form of tests/tables_golden/answers/nxc-clean. iface, mgmt: the address lines
    (four spaces in front); None: no such block."""
    out = ["----------------------------------------", f"Device ID:{name}(FOC12345677)", f"System Name: {name}", ""]
    if iface is not None:
        out += ["Interface address(es):", *iface]
    out += ["Platform: N9K-C93180YC-EX, Capabilities: Router Switch IGMP Filtering Supports-STP-Dispute",
            f"Interface: {local}, Port ID (outgoing port): Ethernet1/7", "Holdtime: 170 sec", "", "Version:",
            "Cisco Nexus Operating System (NX-OS) Software, Version 9.3(8)", "", "Advertisement Version: 2", "",
            "Native VLAN: 1", "Duplex: full", "", "MTU: 1500", "Physical Location: lab"]
    if mgmt is not None:
        out += ["Mgmt address(es):", *mgmt]
    return "\n".join(out) + "\n"


NX4 = "    IPv4 Address: {}".format
NX6 = "    IPv6 Address: {}".format
# X150
NXC_X150 = nx_cdp_entry("SW7", [NX4("198.51.100.7")], [NX6("2001:DB8::7"), NX4("192.0.2.7")])
NXC_X150_NO4 = nx_cdp_entry("SW7", [NX4("198.51.100.7")], [NX6("2001:DB8::7")])
NXC_X150_EMPTY = nx_cdp_entry("SW7", [NX4("198.51.100.7")], [])


def nx_lldp(value: str) -> str:
    """NX-OS LLDP of the form of tests/tables_golden/answers/nxc-clean, one entry, its Management Address."""
    return ("Capability codes:\n  (R) Router, (B) Bridge, (T) Telephone, (C) DOCSIS Cable Device\n"
            "  (W) WLAN Access Point, (P) Repeater, (S) Station, (O) Other\n"
            "Device ID            Local Intf      Hold-time  Capability  Port ID\n\n"
            "Chassis id: 0050.5600.0011\nPort id: Ethernet1/1\nLocal Port id: Eth1/1\nPort Description: uplink\n"
            "System Name: SW8\nSystem Description: Cisco Nexus Operating System (NX-OS) Software 9.3(8)\n"
            "Time remaining: 99 seconds\nSystem Capabilities: B, R\nEnabled Capabilities: B, R\n"
            f"Management Address: {value}\nManagement Address IPV6: not advertised\nVlan ID: 1\n\n"
            "Total entries displayed: 1\n")


NXL_X189_V4 = nx_lldp("192.0.2.6")
NXL_X189_V6 = nx_lldp("2001:db8::6")

# X151: AireOS CDP with a link-local IPv6 line after the IPv4 one (91.2 X20)
WLC_X151 = read(TESTS / "tables_golden" / "answers" / "wlc-x20" / "show_cdp_neighbors_detail.txt")

# Junos LLDP (tests/junos_real/lab-sw1_..., its management block replaced)
_JLAB = read(REAL / "lab-sw1_show_lldp_neighbors_detail_display_xml.txt")


def junos_lldp(*addresses: tuple[str, str]) -> str:
    """The lab-sw1 answer with one lldp-remote-management-address-info per (text, type word), in order."""
    blocks = "".join(
        "            <lldp-remote-management-address-info>\r\n"
        f"                <lldp-remote-management-address>{a}</lldp-remote-management-address>\r\n"
        f"                <lldp-remote-management-address-type>{t}</lldp-remote-management-address-type>\r\n"
        "                <lldp-remote-management-address-port-id>1</lldp-remote-management-address-port-id>\r\n"
        "            </lldp-remote-management-address-info>\r\n" for a, t in addresses)
    out = re.sub(r"[ \t]*<lldp-remote-management-address-info>.*?</lldp-remote-management-address-info>\r?\n",
                 lambda m: blocks, _JLAB, count=1, flags=re.DOTALL)
    assert out != _JLAB or not addresses
    return out


J_X152 = junos_lldp(("2001:db8::5", "IPv6(2)"), ("192.0.2.5", "IPv4(1)"))
J_X152_LL = junos_lldp(("fe80::5", "IPv6(2)"))
J_X188 = junos_lldp(("not-an-address", "IPv4(1)"), ("192.0.2.5", "IPv4(1)"))
J_V4_THEN_V6 = junos_lldp(("192.0.2.5", "IPv4(1)"), ("2001:db8::5", "IPv6(2)"))
# D62: the family by the text, not by the type word
J_WRONG_TYPE = junos_lldp(("2001:db8::5", "IPv4(1)"), ("192.0.2.5", "IPv6(2)"))
# X154: a CDP answer read in part (an address line Bogolang cannot read), with an IPv6 line
CDP_PART = cdp(cdp_entry("R9.lab.example", [ip4("192.0.2.9"), ip6("2001:DB8::9"),
                                            "  IPv6 address: 2001:DB8::9 (anycast) extra"], None))

# ==============================================================================================
# Step 1d-a: the configuration object
# ==============================================================================================

X138 = """interface GigabitEthernet0/1
 ip address 192.0.2.1 255.255.255.0
 ipv6 address 2001:DB8:0:A::1/64
 ipv6 address FE80::1 link-local
 ipv6 address 2001:DB8:0:100::/64 eui-64
"""
