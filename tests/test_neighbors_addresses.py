"""Step 1e of 0.4.0: Neighbor.addresses and Neighbor.ip on both families (DESIGN.md 91.10 section 5, cases X145 to
X155, X188, X189). Saved answers only (replay); nothing connects. The lab answers are those of tests/ipv6_lab."""
from __future__ import annotations

import dataclasses
import pickle
from pathlib import Path

import pytest

from bogolang import device, junosxml, platforms, topology
from bogolang.device import Device, Output, Row
from bogolang.net import IP, Intf
from bogolang.topology import Neighbor, _whole_rows, neighbors

LAB = Path(__file__).parent / "ipv6_lab"
JUNOS = Path(__file__).parent / "junos_real" / "lab-sw1_show_lldp_neighbors_detail_display_xml.txt"
R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
N1 = Device(name="N1", ip=IP("192.0.2.103"), platform="nxos")
W1 = Device(name="W1", ip=IP("192.0.2.106"), platform="aireos")
SW1 = Device(name="SW1", ip=IP("192.0.2.105"), platform="junos")
OFF = {"cdp": "% CDP is not enabled\n", "lldp": "% LLDP is not enabled\n"}


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def put(folder: Path, d: Device, cdp: str | None = None, lldp: str | None = None) -> list[Neighbor]:
    for kind, text in (("cdp", cdp), ("lldp", lldp)):
        c = platforms.command(d, kind)
        if c:
            f = folder / d.name / f"{device._slug(c)}.txt"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes((text if text is not None else OFF[kind]).encode("utf-8"))
    return neighbors(d)


def ips(*texts: str) -> tuple[IP, ...]:
    return tuple(IP(t) for t in texts)


def cdp(entries: list[tuple[str, str, str]]) -> str:
    """IOS CDP entries: (local port, Entry address(es) lines, Management address(es) lines)."""
    out = ""
    for k, (local, entry, mgmt) in enumerate(entries):
        out += (f"-------------------------\nDevice ID: R{k + 2}.example\nEntry address(es): \n{entry}"
                f"Platform: Linux Unix,  Capabilities: Router \nInterface: {local},  Port ID (outgoing port): Et0/1\n"
                "Holdtime : 139 sec\n\nVersion :\nCisco IOS Software [IOSXE]\n\nadvertisement version: 2\n"
                f"Management address(es): \n{mgmt}\n")
    return out + f"\nTotal cdp entries displayed : {len(entries)}\n"


def lldp(entries: list[tuple[str, str]]) -> str:
    """IOS LLDP entries: (local port, Management Addresses lines)."""
    out = ""
    for k, (local, addr) in enumerate(entries):
        out += ("------------------------------------------------\n"
                f"Local Intf: {local}\nChassis id: aabb.cc00.020{k}\nPort id: Et0/{k}\nPort Description: Ethernet0/{k}\n"
                f"System Name: R{k + 2}.example\n\nSystem Description: \nCisco IOS Software\n\n"
                f"Time remaining: 90 seconds\nSystem Capabilities: B,R\nEnabled Capabilities: R\nManagement Addresses:\n"
                f"{addr}Auto Negotiation - not supported\nPhysical media capabilities - not advertised\n"
                "Media Attachment Unit type - not advertised\nVlan ID: - not advertised\n\n")
    return out + f"\nTotal entries displayed: {len(entries)}\n"


def nx_cdp(iface: str, mgmt: str) -> str:
    """One NX-OS CDP entry, the Interface address(es) block first (F-B21)."""
    return ("----------------------------------------\nDevice ID:SW7\nSystem Name: SW7\n\nInterface address(es):\n"
            f"{iface}Platform: N9K-C93180YC-EX, Capabilities: Router Switch IGMP Filtering\n"
            "Interface: Ethernet1/1, Port ID (outgoing port): Ethernet1/1\nHoldtime: 170 sec\n\n"
            "Version:\nCisco Nexus Operating System (NX-OS) Software, Version 9.3(8)\n\nAdvertisement Version: 2\n\n"
            f"Native VLAN: 1\nDuplex: full\n\nMTU: 1500\nMgmt address(es):\n{mgmt}")


def test_x145_lab_cdp(saved: Path) -> None:
    got = put(saved, R1, cdp=(LAB / "R1" / "show_cdp_neighbors_detail.txt").read_bytes().decode("utf-8"))
    by = {str(n.local_port): n for n in got}
    n = next(n for n in got if n.local_port == Intf("Et0/1"))
    assert n.addresses == ips("192.0.2.2", "2001:db8:0:a::2", "fe80::a8bb:ccff:fe00:210")
    assert n.ip == IP("192.0.2.2") and len(by) == 3
    assert all(len(n.addresses) == 3 and n.ip is not None and n.ip.version == 4 for n in got)


def test_x145_made_up_management_blocks(saved: Path) -> None:
    got = put(saved, R1, cdp=cdp([("Et0/1", "  IP address: 192.0.2.2\n", "  IP address: 192.0.2.99\n"),
                                  ("Et0/2", "  IPv6 address: FE80::2  (link-local)\n", "  IP address: 192.0.2.98\n")]))
    assert got[0].addresses == ips("192.0.2.2", "192.0.2.99") and got[0].ip == IP("192.0.2.2")
    assert got[1].addresses == ips("fe80::2", "192.0.2.98") and got[1].ip is None  # rule 4, P9


@pytest.mark.parametrize("lines, ip", [
    ("  IPv6 address: 2001:DB8::5  (global unicast)\n  IPv6 address: FE80::5  (link-local)\n", "2001:db8::5"),
    ("  IPv6 address: FE80::5  (link-local)\n", None),
    ("  IPv6 address: FD00::1  (global unicast)\n", "fd00::1"),
    ("  IPv6 address: FF02::1  (global unicast)\n", None),
])
def test_x146_ipv6_only(saved: Path, lines: str, ip: str | None) -> None:
    n = put(saved, R1, cdp=cdp([("Et0/1", lines, "")]))[0]
    assert n.ip == (IP(ip) if ip else None)


def test_x146_zone_cut_off(saved: Path) -> None:
    n = put(saved, R1, cdp=cdp([("Et0/1", "  IPv6 address: FE80::1%Vlan1  (link-local)\n"
                                          "  IPv6 address: 2001:DB8::1  (global unicast)\n", "")]))[0]
    assert n.addresses == ips("fe80::1", "2001:db8::1") and str(n.addresses[0]) == "fe80::1"
    assert n.ip == IP("2001:db8::1")


def test_x147_lab_lldp_and_two_entries(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The lab answer as saved: 0.3.0 could not read it (its "Age: 327 seconds" lines); since the ruling of 2026-12-14
    # on E3 (DESIGN.md 91.12 E9) the IOS and IOS-XE LLDP read passes over that line form, so it reads.
    lab = (LAB / "R1" / "show_lldp_neighbors_detail.txt").read_bytes().decode("utf-8")
    got = put(saved, R1, lldp=lab)
    assert capsys.readouterr().err == ""
    assert [(str(n.local_port), n.ip, n.addresses[:2]) for n in got] == [
        (str(Intf("Et0/1")), IP("192.0.2.2"), ips("192.0.2.2", "2001:db8:0:a::2")),
        (str(Intf("Et0/2")), IP("192.0.2.6"), ips("192.0.2.6", "2001:db8:0:b::2")),
        (str(Intf("Et0/3")), IP("198.51.100.2"), ips("198.51.100.2", "2001:db8:0:100::2"))]
    got = put(saved, R1, lldp=lldp([("Et0/3", "    IP: 198.51.100.2\n    IPV6: 2001:DB8:0:100::2\n"),
                                    ("Et0/2", "    IP: 192.0.2.6\n    IPV6: 2001:DB8:0:B::2\n")]))
    n = next(n for n in got if n.local_port == Intf("Et0/3"))
    assert n.addresses == ips("198.51.100.2", "2001:db8:0:100::2") and n.ip == IP("198.51.100.2")
    assert {str(n.local_port): n.addresses for n in got} == {
        str(Intf("Et0/3")): ips("198.51.100.2", "2001:db8:0:100::2"), str(Intf("Et0/2")): ips("192.0.2.6", "2001:db8:0:b::2")}
    only6 = put(saved, R1, lldp=lldp([("Et0/1", "    IPV6: 2001:DB8::9\n")]))[0]
    assert only6.addresses == ips("2001:db8::9") and only6.ip == IP("2001:db8::9")


def test_x148_merge(saved: Path) -> None:
    got = put(saved, R1, cdp=cdp([("Et0/0", "  IP address: 192.0.2.2\n", "")]),
              lldp=lldp([("Et0/0", "    IPV6: 2001:DB8::2\n")]).replace("R2.example", "r2.example"))
    assert len(got) == 1 and got[0].source == "cdp+lldp"
    assert got[0].addresses == ips("192.0.2.2", "2001:db8::2") and got[0].ip == IP("192.0.2.2")
    only6 = put(saved, R1, cdp=cdp([("Et0/0", "  IPv6 address: FE80::2  (link-local)\n", "")]),
                lldp=lldp([("Et0/0", "    IPV6: 2001:DB8::2\n")]))[0]
    assert only6.source == "cdp+lldp" and only6.addresses == ips("fe80::2", "2001:db8::2")
    assert only6.ip == IP("2001:db8::2")  # computed on the merged entry, not on CDP alone (PF100)


def test_x149_two_ip_lines_keep_the_layouts(saved: Path) -> None:
    n = put(saved, R1, lldp=lldp([("Et0/1", "    IP: 192.0.2.30\n    IP: 192.0.2.31\n")]))[0]
    assert n.addresses == ips("192.0.2.30", "192.0.2.31")
    assert n.ip == IP("192.0.2.31")  # the layout's, as 0.3.0 (G15)


def test_x150_nxos_cdp(saved: Path) -> None:
    n = put(saved, N1, cdp=nx_cdp("    IPv4 Address: 198.51.100.7\n",
                                  "    IPv6 Address: 2001:DB8::7\n    IPv4 Address: 192.0.2.7\n"))[0]
    assert n.addresses == ips("2001:db8::7", "192.0.2.7", "198.51.100.7") and n.ip == IP("192.0.2.7")
    n = put(saved, N1, cdp=nx_cdp("    IPv4 Address: 198.51.100.7\n", "    IPv6 Address: 2001:DB8::7\n"))[0]
    assert n.ip is None  # rule 6 as ruled on 2026-12-14 (DESIGN.md 91.12 E8): addresses holds an IPv4 address
    n = put(saved, N1, cdp=nx_cdp("    IPv4 Address: 198.51.100.7\n", ""))[0]
    assert n.ip is None and n.addresses == ips("198.51.100.7")


def test_x151_aireos_cdp(saved: Path) -> None:
    n = put(saved, W1, cdp=cdp([("1", "  IP address: 192.0.2.2\n  IPv6 address: FE80::1  (link-local)\n",
                                 "")]))[0]
    assert n.addresses == ips("192.0.2.2", "fe80::1") and n.ip == IP("192.0.2.2")


def junos(folder: Path, *addresses: str) -> Neighbor:
    text = JUNOS.read_text(encoding="utf-8")
    info = ("<lldp-remote-management-address-info>\n"
            "                <lldp-remote-management-address>192.0.2.15</lldp-remote-management-address>")
    assert info in text
    new = "<lldp-remote-management-address-info>" + "".join(
        f"\n                <lldp-remote-management-address>{a}</lldp-remote-management-address>" for a in addresses)
    return put(folder, SW1, lldp=text.replace(info, new, 1))[0]


def test_junos_as_today(saved: Path) -> None:
    n = junos(saved, "192.0.2.15")
    assert n.addresses == ips("192.0.2.15") and n.ip == IP("192.0.2.15")


def test_x152_junos(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    n = junos(saved, "2001:db8::15", "192.0.2.15")
    assert n.addresses == ips("2001:db8::15", "192.0.2.15") and n.ip == IP("192.0.2.15")
    n = junos(saved, "fe80::15")
    assert n.addresses == ips("fe80::15") and n.ip is None
    n = junos(saved, "2001:db8::15", "fe80::15")
    assert n.ip == IP("2001:db8::15")


def test_x152_x188_junos_row_stays(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = JUNOS.read_text(encoding="utf-8").replace(
        "<lldp-remote-management-address>192.0.2.15</lldp-remote-management-address>",
        "<lldp-remote-management-address>2001:db8::15</lldp-remote-management-address>"
        "<lldp-remote-management-address>192.0.2.15</lldp-remote-management-address>", 1)
    row = junosxml.lldp_rows(Output(text, platforms.command(SW1, "lldp") or "", SW1))[0]
    assert row.mgmt_address == "2001:db8::15"  # D67: as 0.3.0
    n = junos(saved, "not-an-address", "192.0.2.5")  # X188
    assert n.addresses == ips("192.0.2.5") and n.ip is None
    assert capsys.readouterr().err == ""


def test_x153_pickled_by_030() -> None:
    n = Neighbor("r1", Intf("Gi0/1"), "r2", "Gi0/2", "", IP("192.0.2.2"), "cdp")
    del n.__dict__["addresses"]  # a 0.3.0 object has no such field
    assert pickle.loads(pickle.dumps(n)).addresses == ()


def test_x154_read_in_part(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = cdp([("Et0/1", "  IP address: 192.0.2.2\n  IPv6 address: FE80::2  (link-local)\n", ""),
                ("Et0/2", "  IP address: 192.0.2.6\n", "")]).replace(
        "Interface: Et0/2,  Port ID (outgoing port): Et0/1\n", "", 1)
    assert put(saved, R1, cdp=text) == []
    assert "could not be read whole" in capsys.readouterr().err


def test_x155_seven_arguments() -> None:
    n = Neighbor("r1", Intf("Gi0/1"), "r2", "Gi0/2", "C9300", None, "cdp")
    assert n.addresses == () and len(dataclasses.fields(n)) == 8
    assert [f.name for f in dataclasses.fields(n)][-1] == "addresses"


def test_x189_nxos_lldp(saved: Path) -> None:
    def nx(addr: str) -> str:
        # the form of tests/test_tables_whole.py (_nx_lldp)
        return ("Chassis id: 00aa.bb00.0301\nPort id: Ethernet1/1\nLocal Port id: Eth1/1\nPort Description: uplink\n"
                "System Name: sw9\nSystem Description: Cisco Nexus\nTime remaining: 99 seconds\n"
                f"System Capabilities: B, R\nEnabled Capabilities: B, R\nManagement Address: {addr}\nVlan ID: 1\n\n")
    n = put(saved, N1, lldp=nx("192.0.2.6"))
    assert n[0].addresses == ips("192.0.2.6") and n[0].ip == IP("192.0.2.6")
    # the layout gives "" for an IPv6 text, so the made-up row of X189 is written by hand
    row = Row({"neighbor_name": "sw9", "local_interface": "Eth1/1", "neighbor_interface": "Ethernet1/1",
               "mgmt_address": "2001:db8::6"})
    n6 = topology._read(N1, ([row], None), "lldp")
    assert n6[0].addresses == () and n6[0].ip == IP("2001:db8::6")


def test_snapshot_rows_unchanged(saved: Path) -> None:
    # 1e adds no column to a snapshot row (the column of 1e-5 belongs to step 1f-a)
    text = cdp([("Et0/1", "  IP address: 192.0.2.2\n  IPv6 address: 2001:DB8::2\n", "")])
    rows = _whole_rows(Output(text, "show cdp neighbors detail", R1), "cdp", True)
    assert [r.columns for r in rows] == [r.columns for r in Output(text, "show cdp neighbors detail", R1).table()]


# ---- Fix round of 2026-12-14 (DESIGN.md 91.12 R6, R7): the line Age:, the rules of ip in a merge ----

def with_age(text: str, line: str = "Age: 5 seconds\n", before: str = "Auto Negotiation") -> str:
    assert text.count(before) >= 1
    return text.replace(before, line + before, 1)


@pytest.mark.parametrize("line", ["Age:\u00a05 seconds\n", "Age: \u0665 seconds\n", "Age: 5\u2003seconds\n",
                                  "Age: 5 seconds\u00a0\n", "Age: 5 seconds\x0c\n"],
                         ids=["nbsp", "arabic-digit", "em-space", "nbsp-after", "form-feed"])
def test_age_line_ascii_spaces_and_tabs_only(saved: Path, line: str, capsys: pytest.CaptureFixture[str]) -> None:
    # R6: only ASCII digits, spaces and tabs; any other form of the line still leaves the answer unread, as 0.3.0
    assert put(saved, R1, lldp=with_age(lldp([("Et0/1", "    IP: 192.0.2.2\n")]), line)) == []
    assert "the LLDP answer of R1 could not be read" in capsys.readouterr().err


def test_age_line_with_tabs_and_cr_lf_reads(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = put(saved, R1, lldp=with_age(lldp([("Et0/1", "    IP: 192.0.2.2\n")]), "Age:\t5\tseconds \t\r\n"))
    assert [n.ip for n in got] == [IP("192.0.2.2")] and capsys.readouterr().err == ""


def test_age_line_left_to_the_layout_but_on_ios_lldp(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # E9: the line is taken out only for LLDP on ios and iosxe [E-age-cdp, E-age-all-platforms]. On CDP and on NX-OS
    # LLDP the layout gets the answer as it came (no neighbour differs there: those layouts pass over the line).
    seen: list[str] = []
    real = Output.table

    def spy(self: Output, *a: object, **k: object) -> object:
        seen.append(self.text)
        return real(self, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Output, "table", spy)
    put(saved, R1, cdp=with_age(cdp([("Et0/1", "  IP address: 192.0.2.2\n", "")]), before="Holdtime"))
    assert len(seen) == 1 and "Age: 5 seconds" in seen[0]
    nx = ("Chassis id: 00aa.bb00.0301\nPort id: Ethernet1/1\nLocal Port id: Eth1/1\nPort Description: uplink\n"
          "System Name: sw9\nSystem Description: Cisco Nexus\nAge: 5 seconds\nTime remaining: 99 seconds\n"
          "System Capabilities: B, R\nEnabled Capabilities: B, R\nManagement Address: 192.0.2.6\nVlan ID: 1\n\n")
    seen.clear()
    put(saved, N1, lldp=nx)
    assert len(seen) == 1 and "Age: 5 seconds" in seen[0]
    seen.clear()
    put(saved, R1, lldp=with_age(lldp([("Et0/1", "    IP: 192.0.2.2\n")])))
    assert len(seen) == 1 and "Age:" not in seen[0]  # the control: taken out on IOS LLDP


def test_age_line_whole_check_counts_the_lines_as_they_came(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # E9: the whole check of 1a reads the answer as it came, so its line numbers are those of the answer
    # [E-whole-on-filtered]
    text = with_age(lldp([("Et0/1", "    IP: 192.0.2.2\n    IP: 192.0.2.300\n")]), before="Time remaining")
    n = text.splitlines().index("    IP: 192.0.2.300") + 1
    assert put(saved, R1, lldp=text) == []
    assert (f"with an address line Bogolang cannot read under the neighbour 'R2.example', line {n}: "
            "'    IP: 192.0.2.300'.") in capsys.readouterr().err


def test_merge_rule5_not_applied(saved: Path) -> None:
    # 1e-3, E4 [E-rule5-merge]: an IPv4 address of CDP's Management address(es) block never fills ip, not even in a
    # merged entry, and as addresses holds an IPv4 address no IPv6 one does either (rule 4, E8)
    n = put(saved, R1, cdp=cdp([("Et0/0", "", "  IP address: 192.0.2.99\n")]),
            lldp=lldp([("Et0/0", "    IPV6: 2001:DB8::2\n")]))[0]
    assert n.source == "cdp+lldp" and n.addresses == ips("192.0.2.99", "2001:db8::2") and n.ip is None


def test_merge_ip_from_lldp_when_cdp_has_none(saved: Path) -> None:
    # 1e-3 [PF100]: 0.3.0's merged value is CDP's, else LLDP's: an LLDP IPv4 address fills ip of a merged entry
    n = put(saved, R1, cdp=cdp([("Et0/0", "", "")]), lldp=lldp([("Et0/0", "    IP: 192.0.2.7\n")]))[0]
    assert n.source == "cdp+lldp" and n.ip == IP("192.0.2.7")


def test_merge_nxos_keeps_lldp_value(saved: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    # E1 [E-keep-merge]: in a merged NX-OS entry where CDP gives no 0.3.0 value, rule 1 keeps LLDP's, even IPv6 (a row
    # built by hand, E11: the NX-OS layout gives "" for an IPv6 text)
    row = Row({"neighbor_name": "SW7", "local_interface": "Eth1/1", "neighbor_interface": "Ethernet1/1",
               "mgmt_address": "2001:db8::6"})
    real = topology._rows
    monkeypatch.setattr(topology, "_rows", lambda out, protocol, name: ([row], None) if protocol == "LLDP"
                        else real(out, protocol, name))
    got = put(saved, N1, cdp=nx_cdp("    IPv6 Address: FE80::7\n", ""), lldp="")
    assert len(got) == 1, capsys.readouterr().err
    n = got[0]
    assert n.source == "cdp+lldp" and n.addresses == ips("fe80::7") and n.ip == IP("2001:db8::6")


def test_unspecified_never_ip(saved: Path) -> None:
    # 1e-2 rule 6 [E-nounspec]: :: is not taken, as link-local, multicast and loopback are not
    n = junos(saved, "::")
    assert n.addresses == ips("::") and n.ip is None


def test_lldp_row_with_no_local_port_takes_no_addresses(saved: Path) -> None:
    # 91.10 5.2 [E-lldp-noport]: on IOS LLDP only the rows with a local port take the addresses of an entry, in order;
    # a row the layout gives with no local port (here a lone "System Name:" between two dashed lines) takes none
    text = lldp([("Et0/1", "    IP: 192.0.2.2\n"), ("Et0/2", "    IP: 192.0.2.6\n    IPV6: 2001:DB8::6\n")]).replace(
        "------------------------------------------------\nLocal Intf: Et0/2",
        "------------------------------------------------\nSystem Name: X9.example\n"
        "------------------------------------------------\nLocal Intf: Et0/2", 1)
    got = put(saved, R1, lldp=text)
    assert {str(n.local_port): n.addresses for n in got} == {
        str(Intf("Et0/1")): ips("192.0.2.2"), str(Intf("Et0/2")): ips("192.0.2.6", "2001:db8::6")}
