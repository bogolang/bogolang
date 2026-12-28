"""The interface and neighbour tables read whole or not at all (DESIGN.md 91.2, step 1a): the builder's own
tests, on saved answers (replay). Nothing here opens a connection. Answers use the ranges kept for documents."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import device, junosxml
from bogolang.device import Device, Output, _interface_rows
from bogolang.net import IP
from bogolang.snapshot import snapshot
from bogolang.topology import _whole_rows, neighbors, topology

R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
N1 = Device(name="N1", ip=IP("192.0.2.103"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.104"), platform="asa")
W1 = Device(name="W1", ip=IP("192.0.2.106"), platform="aireos")
SW1 = Device(name="SW1", ip=IP("192.0.2.105"), platform="junos")

IF_TAIL = (" A list read without it could lack interfaces, so no list is given. The whole answer is the .text of "
           "s.show(\"{}\") on a session from ssh(d).")
NB_TAIL = " The whole answer is the .text of s.show(\"{}\") on a session from ssh(d)."
IF_C, CDP_C, LLDP_C = "show ip interface brief", "show cdp neighbors detail", "show lldp neighbors detail"


def _pad(rows: list[str]) -> str:
    return "".join(r.ljust(80) + "\n" for r in rows)


IOS_IF = _pad(["Interface              IP-Address      OK? Method Status                Protocol",
               "GigabitEthernet0/0     192.0.2.1       YES NVRAM  up                    up",
               "Te1/0/1                unassigned      YES unset  down                  down",
               "Vlan10                 198.51.100.1    YES manual administratively down down"])
NX_IF = """\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               192.0.2.1       protocol-up/link-up/admin-up

IP Interface Status for VRF "blue"(3)
Interface            IP Address      Interface Status
Eth1/1               198.51.100.1    protocol-up/link-up/admin-up
mti6                 unnumbered      protocol-up/link-up/admin-up
                     (loopback0)
Eth1/2               203.0.113.1     protocol-down/link-down/admin-up
"""
ASA_IF = """\
Interface                  IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0         192.0.2.1       YES CONFIG up                    up
"""
WLC_IF = """\
Number of Interfaces.......................... 1

Interface Name                   Port Vlan Id  IP Address      Type    Ap Mgr Guest
-------------------------------- ---- -------- --------------- ------- ------ -----
management                       1    10       192.0.2.6       Static  Yes    No
"""


def _entry(name: str, addr: str, local: str, port: str, extra: str = "") -> str:
    return (f"-------------------------\nDevice ID: {name}\nEntry address(es): \n{addr}"
            f"Platform: cisco C9300-48P,  Capabilities: Switch IGMP \n"
            f"Interface: {local},  Port ID (outgoing port): {port}\nHoldtime : 150 sec\n\n"
            "Version :\nCisco IOS Software, Version 17.9.4a\n\nadvertisement version: 2\n"
            f"Management address(es): \n{addr}{extra}\n")


CDP2 = (_entry("SW1.example.net", "  IP address: 192.0.2.2\n", "GigabitEthernet0/0/1", "GigabitEthernet1/0/48")
        + _entry("RTR2", "  IP address: 192.0.2.3\n", "GigabitEthernet0/0/0", "GigabitEthernet0/0/2")
        + "\nTotal cdp entries displayed : 2\n")


def _nx_entry(name: str, mgmt: str, local: str = "Ethernet1/1", ifaddr: str = "Interface address(es):") -> str:
    return (f"----------------------------------------\nDevice ID:{name}\nSystem Name: {name}\n\n{ifaddr}\n"
            "    IPv4 Address: 192.0.2.20\nPlatform: N9K-C93180YC-EX, Capabilities: Router Switch IGMP Filtering\n"
            f"Interface: {local}, Port ID (outgoing port): Ethernet1/1\nHoldtime: 170 sec\n\n"
            "Version:\nCisco Nexus Operating System (NX-OS) Software, Version 9.3(8)\n\nAdvertisement Version: 2\n\n"
            f"Native VLAN: 1\nDuplex: full\n\nMTU: 1500\nMgmt address(es):\n{mgmt}")


def _lldp_entry(local: str, name: str | None, addr: str = "    IP: 192.0.2.30\n") -> str:
    sysname = f"System Name: {name}\n" if name is not None else ""
    return ("------------------------------------------------\n"
            f"Local Intf: {local}\nChassis id: 00aa.bb00.0201\nPort id: Gi0/0/0\nPort Description: GigabitEthernet0/0/0\n"
            f"{sysname}\nSystem Description:\nCisco IOS Software, Version 17.3.4a\n\nTime remaining: 101 seconds\n"
            f"System Capabilities: B,R\nEnabled Capabilities: R\nManagement Addresses:\n{addr}"
            "Auto Negotiation - not supported\nPhysical media capabilities - not advertised\n"
            "Media Attachment Unit type - not advertised\nVlan ID: - not advertised\n\n")


def _nx_lldp(name_line: str, local: str) -> str:
    return (f"Chassis id: 00aa.bb00.0301\nPort id: Ethernet1/1\nLocal Port id: {local}\nPort Description: uplink\n"
            f"{name_line}System Description: Cisco Nexus\nTime remaining: 99 seconds\nSystem Capabilities: B, R\n"
            "Enabled Capabilities: B, R\nManagement Address: 192.0.2.40\nVlan ID: 1\n\n")


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("NTC_TEMPLATES_DIR", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-09T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def _write(folder: Path, d: Device, command: str, text: str) -> Path:
    f = folder / d.name / f"{device._slug(command)}.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("utf-8"))
    return f


def _suffix(folder: Path, d: Device, command: str, snap: bool = True) -> str:
    return (f" Under --replay this answer is the saved file {folder / d.name / (device._slug(command) + '.txt')}."
            + (" snapshot() returned nothing." if snap else ""))


def _ifs(folder: Path, d: Device, text: str, command: str = IF_C) -> list[device.Row]:
    _write(folder, d, command, text)
    return _interface_rows(Output(text, command, d), snap=True)


def _if_error(folder: Path, d: Device, text: str, command: str = IF_C) -> str:
    with pytest.raises(ValueError) as e:
        _ifs(folder, d, text, command)
    assert type(e.value) is ValueError
    return str(e.value)


def _m20(d: str, n: int, line: str, more: str = "", kind: str = "M20", c: str = IF_C) -> str:
    head = {"M20": "a line Bogolang cannot read in its list of interfaces",
            "M21": "an interface the known layout leaves out"}[kind]
    return f"{d} answered '{c}' with {head}, line {n}: '{line}'{more}." + IF_TAIL.format(c)


def _plain(rows: list[device.Row]) -> list[dict[str, str]]:
    return [{c: r[c] for c in r.columns} for r in rows]


# --- 1a-1: ios and iosxe ----------------------------------------------------------------------

def test_x1_ios_rows_as_today(saved: Path) -> None:
    rows = _ifs(saved, R1, IOS_IF)
    assert _plain(rows) == _plain(Output(IOS_IF, IF_C, R1).table())
    assert [r.status for r in rows] == ["up", "down", "administratively down"]


def test_x1_header_only_is_an_empty_list(saved: Path) -> None:
    assert _ifs(saved, R1, IOS_IF.splitlines()[0] + "\n") == []


def test_load_for_before_rows_known_after_not(saved: Path) -> None:
    text = "Load for five secs: 1%/0%; one minute: 1%\nTime source is NTP, 09:00:00.000 WAT Wed Dec 9 2026\n\n" + IOS_IF
    assert len(_ifs(saved, R1, text)) == 3
    late = IOS_IF + "Load for five secs: 1%/0%; one minute: 1%\n"
    assert _if_error(saved, R1, late) == _m20("R1", 5, "Load for five secs: 1%/0%; one minute: 1%") + _suffix(saved, R1, IF_C)


def test_x2_unknown_line_m20_and_table_unchanged(saved: Path) -> None:  # PF37
    text = IOS_IF + "Some line of another form\n"
    assert _if_error(saved, R1, text) == _m20("R1", 5, "Some line of another form") + _suffix(saved, R1, IF_C)
    assert len(Output(text, IF_C, R1).table()) == 3  # PF56: Output.table() as today


def test_x3_protocol_word_not_up_or_down(saved: Path) -> None:
    for bad in ("Te1/0/2                unassigned      YES unset  up                    testing",
                "Te1/0/2                unassigned      YES unset  up                    downx"):
        assert _if_error(saved, R1, IOS_IF + bad + "\n") == _m20("R1", 5, bad) + _suffix(saved, R1, IF_C)


def test_m20_more_counts_the_others(saved: Path) -> None:
    text = "junk one\n" + IOS_IF + "junk two\njunk three\n"
    assert _if_error(saved, R1, text) == _m20("R1", 1, "junk one", ", and 2 more") + _suffix(saved, R1, IF_C)


def test_x4_log_line_m9_and_rows(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = "*Dec  9 09:00:00.123: %LINK-3-UPDOWN: Interface Gi0/1, changed state to up"
    lines = IOS_IF.splitlines()
    text = "\n".join([*lines[:2], log, *lines[2:]]) + "\n"
    assert len(_ifs(saved, R1, text)) == 3
    assert capsys.readouterr().err == (f"warning: R1 printed a log message inside its answer to '{IF_C}', line 3; it is "
                                       f"not part of the table: '{log}'\n")


def test_x5_empty_m22(saved: Path) -> None:
    assert _if_error(saved, R1, "") == (
        f"R1 did not answer '{IF_C}' with a list of interfaces. It said nothing. A list read from it could lack "
        "interfaces, so no list is given. Read it again." + _suffix(saved, R1, IF_C))


def test_m22_it_said(saved: Path) -> None:
    text = "Load for five secs: 1%/0%; one minute: 1%\n"
    assert _if_error(saved, R1, text) == (
        f"R1 did not answer '{IF_C}' with a list of interfaces. It said: 'Load for five secs: 1%/0%; one minute: 1%'. "
        "A list read from it could lack interfaces, so no list is given. Read it again." + _suffix(saved, R1, IF_C))


def test_crlf_line_numbers(saved: Path) -> None:
    text = IOS_IF.replace("\n", "\r\n") + "junk\r\n"
    assert _if_error(saved, R1, text).startswith(f"R1 answered '{IF_C}' with a line Bogolang cannot read in its list "
                                                 "of interfaces, line 5: 'junk'.")


# --- 1a-2: nxos, asa, aireos ------------------------------------------------------------------

def test_x6_nxos_unnumbered_one_row_in_order(saved: Path) -> None:  # PF38
    rows = _ifs(saved, N1, NX_IF)
    assert [(r.vrf, r.interface, r.ip_address, r.unnumbered) for r in rows] == [
        ("default", "Vlan10", "192.0.2.1", ""), ("blue", "Eth1/1", "198.51.100.1", ""),
        ("blue", "mti6", "", "loopback0"), ("blue", "Eth1/2", "203.0.113.1", "")]
    assert (rows[2].proto, rows[2].link, rows[2].status) == ("protocol-up", "link-up", "admin-up")
    assert rows[2].columns == rows[0].columns
    assert len(Output(NX_IF, IF_C, N1).table()) == 3  # the layout leaves it out, as today


def test_nxos_without_unnumbered_keeps_its_columns(saved: Path) -> None:
    text = NX_IF.replace("mti6                 unnumbered      protocol-up/link-up/admin-up\n"
                         "                     (loopback0)\n", "")
    assert _plain(_ifs(saved, N1, text)) == _plain(Output(text, IF_C, N1).table())


@pytest.mark.parametrize("change, n, line", [
    ("                     (loopback0)\n", 8, "mti6                 unnumbered      protocol-up/link-up/admin-up"),
    ("\n                     (loopback0)\n", 8, "mti6                 unnumbered      protocol-up/link-up/admin-up"),
])
def test_x6_unnumbered_without_its_bracket(saved: Path, change: str, n: int, line: str) -> None:
    text = NX_IF.replace(change, "", 1) if change.startswith(" ") else NX_IF.replace(
        "                     (loopback0)\n", change, 1)
    msg = _if_error(saved, N1, text)
    assert msg.startswith(_m20("N1", n, line, kind="M21").split(" A list")[0][:-1])


def test_x6_other_state_words_and_lone_bracket(saved: Path) -> None:
    other = NX_IF.replace("unnumbered      protocol-up/link-up/admin-up", "unnumbered      protocol-up/link-up")
    assert _if_error(saved, N1, other) == _m20("N1", 8, "mti6                 unnumbered      protocol-up/link-up",
                                               ", and 1 more", "M21") + _suffix(saved, N1, IF_C)
    lone = NX_IF + "                     (loopback1)\n"
    assert _if_error(saved, N1, lone) == _m20("N1", 11, "                     (loopback1)", kind="M21") + _suffix(
        saved, N1, IF_C)


def test_x7_asa_and_aireos_unknown_line_m10(saved: Path) -> None:
    for d, text, c in ((FW1, ASA_IF, "show interface ip brief"), (W1, WLC_IF, "show interface summary")):
        assert len(_ifs(saved, d, text, c)) == 1
        bad = text + "strange line\n"
        n = len(bad.splitlines())
        assert _if_error(saved, d, bad, c) == (
            f"The known layout for '{c}' on platform {d.platform} cannot read this answer, line {n}: 'strange line'. "
            ".text and .lines hold the raw output." + _suffix(saved, d, c))
        with pytest.raises(ValueError) as e:
            Output(bad, c, d).table()
        assert str(e.value) == (f"The known layout for '{c}' on platform {d.platform} cannot read this answer. "
                                ".text and .lines hold the raw output.")  # Output.table() as today


def test_nxos_empty_m22(saved: Path) -> None:
    assert _if_error(saved, N1, "").startswith(f"N1 did not answer '{IF_C}' with a list of interfaces. It said nothing.")


# --- 91.4: rulings on step 1a ---------------------------------------------------------------------

def _m22(d: Device, said: str, c: str = IF_C) -> str:
    return (f"{d.name} did not answer '{c}' with a list of interfaces. "
            + (f"It said: '{said}'." if said else "It said nothing.")
            + " A list read from it could lack interfaces, so no list is given. Read it again.")


def test_x104_aireos_empty_m22(saved: Path) -> None:
    c = "show interface summary"
    assert _if_error(saved, W1, "", c) == _m22(W1, "", c) + _suffix(saved, W1, c)


def test_pf82_unnumbered_column_only_with_an_unnumbered_row(saved: Path) -> None:  # T2
    text = NX_IF.replace("mti6                 unnumbered      protocol-up/link-up/admin-up\n"
                         "                     (loopback0)\n", "")
    assert all("unnumbered" not in r.columns for r in _ifs(saved, N1, text))
    assert all("unnumbered" in r.columns for r in _ifs(saved, N1, NX_IF))


LOG = "2026 Dec  9 09:00:00 N1 %ETHPORT-5-IF_UP: Interface Ethernet1/3 is up"


@pytest.mark.parametrize("d, text, c, at", [(N1, NX_IF, IF_C, 3), (FW1, ASA_IF, "show interface ip brief", 2),
                                            (W1, WLC_IF, "show interface summary", 4)])
def test_x105_log_line_on_nxos_asa_aireos(saved: Path, capsys: pytest.CaptureFixture[str], d: Device, text: str,
                                          c: str, at: int) -> None:
    lines = text.splitlines()
    with_log = "\n".join([*lines[:at - 1], LOG, *lines[at - 1:]]) + "\n"
    assert _plain(_ifs(saved, d, with_log, c)) == _plain(_ifs(saved, d, text, c))
    assert capsys.readouterr().err == (f"warning: {d.name} printed a log message inside its answer to '{c}', line {at}; "
                                       f"it is not part of the table: '{LOG}'\n")


@pytest.mark.parametrize("d, c", [(R1, IF_C), (N1, IF_C), (FW1, "show interface ip brief"),
                                  (W1, "show interface summary")])
def test_t6_21_log_lines_only_m9_each_then_m22(saved: Path, capsys: pytest.CaptureFixture[str], d: Device,
                                               c: str) -> None:
    second = LOG.replace("Ethernet1/3", "Ethernet1/4")
    assert _if_error(saved, d, f"\n{LOG}\n\n{second}\n", c) == _m22(d, "", c) + _suffix(saved, d, c)
    assert capsys.readouterr().err == "".join(
        f"warning: {d.name} printed a log message inside its answer to '{c}', line {n}; it is not part of the table: "
        f"'{x}'\n" for n, x in ((2, LOG), (4, second)))


def test_x110_asa_unknown_line_m10_and_ios_known_lines_m22(saved: Path) -> None:
    c = "show interface ip brief"
    assert _if_error(saved, FW1, "strange line\n", c) == (
        f"The known layout for '{c}' on platform asa cannot read this answer, line 1: 'strange line'. .text and .lines "
        "hold the raw output." + _suffix(saved, FW1, c))
    known = "\nLoad for five secs: 1%/0%; one minute: 1%\nTime source is NTP, 09:00:00.000 WAT Wed Dec 9 2026\n\n"
    assert _if_error(saved, R1, known) == _m22(R1, "Load for five secs: 1%/0%; one minute: 1%") + _suffix(saved, R1, IF_C)


def test_t6_22_known_lines_on_asa_are_m10(saved: Path) -> None:
    c = "show interface ip brief"
    assert _if_error(saved, FW1, "Load for five secs: 1%/0%; one minute: 1%\n", c).startswith(
        f"The known layout for '{c}' on platform asa cannot read this answer, line 1:")


# --- 1a-4 to 1a-6: CDP -----------------------------------------------------------------------

def _cdp(folder: Path, d: Device, text: str) -> list[device.Row]:
    _write(folder, d, CDP_C, text)
    return _whole_rows(Output(text, CDP_C, d), "cdp", snap=True)


def _cdp_error(folder: Path, d: Device, text: str, command: str = CDP_C) -> str:
    _write(folder, d, command, text)
    with pytest.raises(ValueError) as e:
        _whole_rows(Output(text, command, d), "cdp" if "cdp" in command else "lldp", snap=True)
    return str(e.value)


def test_x8_cdp_as_today(saved: Path) -> None:
    rows = _cdp(saved, R1, CDP2)
    assert _plain(rows) == _plain(Output(CDP2, CDP_C, R1).table())


def test_x9_cdp_entry_lost_m23(saved: Path) -> None:  # PF39
    lost = CDP2.replace("Version :\nCisco IOS Software, Version 17.9.4a\n", "", 1)
    assert _cdp_error(saved, R1, lost) == (
        f"R1 answered '{CDP_C}' with 2 neighbour entries, and the known layout read 1 of them. A list read from it "
        "could lack neighbours, so no list is given." + NB_TAIL.format(CDP_C) + _suffix(saved, R1, CDP_C))


def test_cdp_row_without_a_port_m23(saved: Path) -> None:
    text = CDP2.replace("Interface: GigabitEthernet0/0/0,  Port ID (outgoing port): GigabitEthernet0/0/2\n", "")
    assert "with 2 neighbour entries, and the known layout read 1 of them" in _cdp_error(saved, R1, text)


def test_x10_ipv6_first_then_ipv4(saved: Path) -> None:
    text = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                        "Entry address(es): \n  IPv6 address: FE80::1  (link-local)\n  IP address: 192.0.2.2\n", 1)
    assert Output(text, CDP_C, R1).table()[0].mgmt_address == ""  # today: lost
    assert [r.mgmt_address for r in _cdp(saved, R1, text)] == ["192.0.2.2", "192.0.2.3"]


def test_address_from_the_entry_block_only(saved: Path) -> None:  # PF40
    text = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                        "Entry address(es): \n  IPv6 address: 2001:DB8::1  (global unicast)\n"
                        "  IPv6 address: FE80::1  (link-local)\n  IP address: 192.0.2.9\n  IP address: 192.0.2.2\n", 1)
    assert [r.mgmt_address for r in _cdp(saved, R1, text)] == ["192.0.2.9", "192.0.2.3"]


def test_x11_clns_line_m24(saved: Path) -> None:
    text = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                        "Entry address(es): \n  IP address: 192.0.2.2\n  CLNS address: 49.0001.0000.0000.0001.00\n", 1)
    n = text.splitlines().index("  CLNS address: 49.0001.0000.0000.0001.00") + 1
    assert _cdp_error(saved, R1, text) == (
        f"R1 answered '{CDP_C}' with an address line Bogolang cannot read under the neighbour 'SW1.example.net', line "
        f"{n}: '  CLNS address: 49.0001.0000.0000.0001.00'. A list read without it could lack an address, so no list "
        "is given." + NB_TAIL.format(CDP_C) + _suffix(saved, R1, CDP_C))


def test_address_not_of_its_family_m24(saved: Path) -> None:  # X108
    text = CDP2.replace("  IP address: 192.0.2.3\n", "  IP address: 2001:db8::3\n", 1)
    n = text.splitlines().index("  IP address: 2001:db8::3") + 1
    assert f"under the neighbour 'RTR2', line {n}: '  IP address: 2001:db8::3'." in _cdp_error(saved, R1, text)


def test_x107_m23_before_m24(saved: Path) -> None:
    text = (CDP2.replace("Version :\nCisco IOS Software, Version 17.9.4a\n", "", 1)
            .replace("  IP address: 192.0.2.3\n", "  IP address: 192.0.2.3\n  CLNS address: 49.0001\n"))
    assert "with 2 neighbour entries, and the known layout read 1 of them." in _cdp_error(saved, R1, text)


def test_x20_aireos_ipv6_after_ipv4_and_blank_ends_block(saved: Path) -> None:  # PF42
    text = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                        "Entry address(es): \n  IP address: 192.0.2.2\n  IPv6 address: FE80::1  (link-local)\n", 1)
    assert [r.mgmt_address for r in _cdp(saved, W1, text)] == ["192.0.2.2", "192.0.2.3"]
    blank = CDP2.replace("Management address(es): \n  IP address: 192.0.2.2\n",
                         "Management address(es): \n  IP address: 192.0.2.2\n\n  IP address: 192.0.2.7\n", 1)
    n = blank.splitlines().index("  IP address: 192.0.2.7") + 1
    assert f"under the neighbour 'SW1.example.net', line {n}: '  IP address: 192.0.2.7'." in _cdp_error(
        saved, W1, blank)


def test_x19_nxos_cdp_count_and_ipv4_first(saved: Path) -> None:  # PF78
    text = _nx_entry("SW1", "    IPv6 Address: 2001:db8::11\n    IPv4 Address: 192.0.2.11\n",
                     ifaddr="Interface address(es): 1")
    assert Output(text, CDP_C, N1).table()[0].mgmt_address == "2001:db8::11"  # today: the first line of either family
    assert [r.mgmt_address for r in _cdp(saved, N1, text)] == ["192.0.2.11"]


def test_nxos_cdp_two_entries(saved: Path) -> None:
    text = (_nx_entry("SW1", "    IPv4 Address: 192.0.2.11\n") + "\n"
            + _nx_entry("SW2", "    IPv4 Address: 192.0.2.12\n", local="Ethernet1/2"))
    assert [(r.neighbor_name, r.mgmt_address) for r in _cdp(saved, N1, text)] == [("SW1", "192.0.2.11"),
                                                                                  ("SW2", "192.0.2.12")]


def test_cdp_off_is_no_neighbour(saved: Path) -> None:
    assert _cdp(saved, R1, "% CDP is not enabled\n") == []


# --- LLDP --------------------------------------------------------------------------------------

def _lldp_rows(text: str, d: Device) -> list[device.Row]:
    return _whole_rows(Output(text, LLDP_C, d), "lldp", snap=False)


def test_x18_ios_lldp_nameless_entry_read(saved: Path) -> None:  # PF41
    text = _lldp_entry("Gi1/0/48", "edge-rt1") + _lldp_entry("Gi1/0/47", None) + "\nTotal entries displayed: 2\n"
    rows = _lldp_rows(text, R1)
    assert [r.local_interface for r in rows] == ["Gi1/0/48", "Gi1/0/47"]
    assert [r.neighbor_name for r in rows] == ["edge-rt1", ""]


def test_x12_ios_lldp_unknown_address_line_m24(saved: Path) -> None:
    text = _lldp_entry("Gi1/0/48", "edge-rt1", "    IP: 192.0.2.30\n    NSAP: 49.0001\n") + "\nTotal entries displayed: 1\n"
    n = text.splitlines().index("    NSAP: 49.0001") + 1
    assert _cdp_error(saved, R1, text, LLDP_C).startswith(
        f"R1 answered '{LLDP_C}' with an address line Bogolang cannot read under the neighbour 'edge-rt1', line {n}: "
        "'    NSAP: 49.0001'.")


# --- 91.4 T4: Other: in an IOS LLDP address block ----------------------------------------------

OTHER = "    Other: 00 11 22 33 FF 44 55"


def test_x103_ios_lldp_other_line_passed_over(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:  # PF81
    for addr, want in (("    IP: 192.0.2.7\n" + OTHER + "\n", "192.0.2.7"), (OTHER + "\n", "")):
        text = (_lldp_entry("Gi1/0/48", "edge-rt1") + _lldp_entry("Gi1/0/47", "edge-rt2", addr)
                + "\nTotal entries displayed: 2\n")
        rows = _lldp_rows(text, R1)
        assert _plain(rows) == _plain(Output(text, LLDP_C, R1).table())
        assert [r.mgmt_address for r in rows] == ["192.0.2.30", want]
    assert capsys.readouterr().err == ""


def test_pf81_other_empty_on_cdp_and_outside_a_block(saved: Path) -> None:
    empty = _lldp_entry("Gi1/0/48", "edge-rt1", "    IP: 192.0.2.30\n    Other:\n") + "\nTotal entries displayed: 1\n"
    n = empty.splitlines().index("    Other:") + 1
    assert f"under the neighbour 'edge-rt1', line {n}: '    Other:'." in _cdp_error(saved, R1, empty, LLDP_C)
    cdp = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                       "Entry address(es): \n  IP address: 192.0.2.2\n  Other: 00 11 22\n", 1)
    assert "line 5: '  Other: 00 11 22'." in _cdp_error(saved, R1, cdp)
    outside = (_lldp_entry("Gi1/0/48", "edge-rt1").replace("Time remaining", OTHER + "\nTime remaining")
               + "\nTotal entries displayed: 1\n")
    assert [r.mgmt_address for r in _lldp_rows(outside, R1)] == ["192.0.2.30"]


def test_ios_lldp_ipv6_and_oid_read(saved: Path) -> None:
    addr = "    IP: 192.0.2.30\n    IPV6: 2001:DB8::30\n    OID:\n        0.1.3.6.1.4.1.9.5.42.\n"
    text = _lldp_entry("Gi1/0/48", "edge-rt1", addr) + "\nTotal entries displayed: 1\n"
    assert [r.mgmt_address for r in _lldp_rows(text, R1)] == ["192.0.2.30"]
    alone = _lldp_entry("Gi1/0/48", "edge-rt1", "    IP: 192.0.2.30\n    OID:\n") + "\nTotal entries displayed: 1\n"
    with pytest.raises(ValueError, match="under the neighbour 'edge-rt1'"):
        _lldp_rows(alone, R1)


def test_x108_oid_then_blank_names_the_oid_line(saved: Path) -> None:
    text = _lldp_entry("Gi1/0/48", "edge-rt1", "    IP: 192.0.2.30\n    OID:\n\n") + "\nTotal entries displayed: 1\n"
    n = text.splitlines().index("    OID:") + 1
    assert f"under the neighbour 'edge-rt1', line {n}: '    OID:'." in _cdp_error(saved, R1, text, LLDP_C)


def test_x16_nxos_lldp_entry_lost_m23(saved: Path) -> None:
    lost = _nx_lldp("System Name: sw2\n", "Eth1/1").replace("Vlan ID: 1\n", "")
    text = lost + _nx_lldp("System Name: sw3\n", "Eth1/2")
    with pytest.raises(ValueError) as e:
        _lldp_rows(text, N1)
    assert str(e.value).startswith(f"N1 answered '{LLDP_C}' with 2 neighbour entries, and the known layout read 1 of "
                                   "them.")


@pytest.mark.parametrize("name_line", ["", "System Name: not advertised\n", "System Name: two words\n"])
def test_x17_nxos_lldp_nameless_counted_as_read(saved: Path, name_line: str) -> None:  # PF77
    text = _nx_lldp("System Name: sw2\n", "Eth1/1") + _nx_lldp(name_line, "Eth1/2") + "Total entries displayed: 2\n"
    assert [r.neighbor_name for r in _lldp_rows(text, N1)] == ["sw2"]


# --- 1a-7: where -------------------------------------------------------------------------------

LLDP1 = _lldp_entry("Gi0/0/1", "SW1.example.net") + "\nTotal entries displayed: 1\n"


def test_x13_neighbors_partial_cdp_gives_m25(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:  # PF43
    lost = CDP2.replace("Version :\nCisco IOS Software, Version 17.9.4a\n", "", 1)
    _write(saved, R1, CDP_C, lost)
    _write(saved, R1, LLDP_C, LLDP1)
    found = neighbors(R1)
    assert [(n.name, n.source) for n in found] == [("SW1.example.net", "lldp")]
    assert capsys.readouterr().err == (
        f"neighbors(): the CDP answer of R1 could not be read whole: R1 answered '{CDP_C}' with 2 neighbour entries, "
        "and the known layout read 1 of them. It gives no neighbours.\n")


def test_x14_topology_both_unread_failed(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(saved, R1, CDP_C, CDP2.replace("Version :\nCisco IOS Software, Version 17.9.4a\n", "", 1))
    _write(saved, R1, LLDP_C, LLDP1.replace("    IP: 192.0.2.30\n", "    IP: 192.0.2.30\n    Odd: x\n"))
    t = topology([R1])
    assert t.failed == [("R1", "the neighbour answers could not be read")]
    assert capsys.readouterr().err.count("could not be read whole") == 2


def _snap_files(folder: Path, cdp: str = CDP2, ifs: str = IOS_IF) -> None:
    _write(folder, R1, "show ip route", "Codes: C - connected\n\nGateway of last resort is not set\n\n"
                                        "C        192.0.2.0/24 is directly connected, GigabitEthernet0/0\n")
    _write(folder, R1, CDP_C, cdp)
    _write(folder, R1, IF_C, ifs)
    _write(folder, R1, "show running-config", "hostname R1\n")


def test_snapshot_whole(saved: Path) -> None:
    _snap_files(saved)
    s = snapshot(R1)
    assert (len(s.neighbors), len(s.interfaces)) == (2, 3)


def test_snapshot_all_or_nothing(saved: Path) -> None:
    _snap_files(saved, ifs=IOS_IF + "junk\n")
    with pytest.raises(ValueError, match="line 5: 'junk'.* snapshot\\(\\) returned nothing.$"):
        snapshot(R1)
    _snap_files(saved, cdp=CDP2.replace("Version :\nCisco IOS Software, Version 17.9.4a\n", "", 1))
    with pytest.raises(ValueError, match="2 neighbour entries.* snapshot\\(\\) returned nothing.$"):
        snapshot(R1)


def test_x106_snapshot_sends_nothing_after_a_table_that_failed(saved: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # PF83
    for cdp, ifs, sent in ((CDP2, IOS_IF + "junk\n", ["show ip route", CDP_C, IF_C]),
                           (CDP2.replace("Version :\nCisco IOS Software, Version 17.9.4a\n", "", 1), IOS_IF,
                            ["show ip route", CDP_C])):
        monkeypatch.setattr(device, "_RECORD", [])
        _snap_files(saved, cdp=cdp, ifs=ifs)
        with pytest.raises(ValueError):
            snapshot(R1)
        assert [e.command for e in device.record()] == sent


# --- 1a-8: Junos -------------------------------------------------------------------------------

def test_x15_junos_lldp_entry_names_nothing(saved: Path) -> None:
    c = "show lldp neighbors detail | display xml"
    xml = ("<rpc-reply><lldp-neighbors-information><lldp-neighbor-information><lldp-local-port-id>ge-0/0/1"
           "</lldp-local-port-id><lldp-remote-system-name>sw2</lldp-remote-system-name></lldp-neighbor-information>"
           "<lldp-neighbor-information><lldp-local-port-id>ge-0/0/2</lldp-local-port-id></lldp-neighbor-information>"
           "</lldp-neighbors-information></rpc-reply>")
    _write(saved, SW1, c, xml)
    with pytest.raises(ValueError) as e:
        junosxml.lldp_rows(Output(xml, c, SW1), snap=True)
    assert str(e.value) == (
        f"SW1 answered '{c}' with an entry that names nothing: lldp-neighbor-information number 2 has no "
        "lldp-remote-system-name or lldp-remote-chassis-id. A list read without it could lack neighbours, so no list "
        "is given." + _suffix(saved, SW1, c))


def test_junos_physical_interface_without_name(saved: Path) -> None:
    c = "show interfaces terse | display xml"
    xml = ("<rpc-reply><interface-information><physical-interface><name>ge-0/0/0</name></physical-interface>"
           "<physical-interface><admin-status>up</admin-status></physical-interface></interface-information>"
           "</rpc-reply>")
    with pytest.raises(ValueError, match="physical-interface number 2 has no name. A list read without it could "
                                         "lack interfaces, so no list is given."):
        junosxml.interface_rows(Output(xml, c, SW1))


def test_x109_topology_junos_nameless_entry_failed(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    c = "show lldp neighbors detail | display xml"
    xml = ("<rpc-reply><lldp-neighbors-information><lldp-neighbor-information><lldp-local-port-id>ge-0/0/2"
           "</lldp-local-port-id></lldp-neighbor-information></lldp-neighbors-information></rpc-reply>")
    _write(saved, SW1, c, xml)
    t = topology([SW1])
    assert t.failed == [("SW1", f"SW1 answered '{c}' with an entry that names nothing: lldp-neighbor-information "
                                "number 1 has no lldp-remote-system-name or lldp-remote-chassis-id. A list read "
                                "without it could lack neighbours, so no list is given." + _suffix(saved, SW1, c, False))]
    assert capsys.readouterr().err == ""


# --- 91.5: rulings on the code review of step 1a ---------------------------------------------------

def _m23(d: Device, k: int, j: int, c: str) -> str:
    return (f"{d.name} answered '{c}' with {k} neighbour entries, and the known layout read {j} of them. A list read "
            "from it could lack neighbours, so no list is given." + NB_TAIL.format(c))


@pytest.mark.parametrize("name_line", ["", "System Name: not advertised\n"])
def test_x111_nxos_lldp_row_on_the_port_of_its_entry(saved: Path, name_line: str) -> None:  # PF84
    text = _nx_lldp("System Name: sw2\n", "Eth1/1").replace("Vlan ID: 1\n", "") + _nx_lldp(name_line, "Eth1/2")
    assert [(r.neighbor_name, r.local_interface) for r in Output(text, LLDP_C, N1).table()] == [("sw2", "Eth1/2")]
    assert _cdp_error(saved, N1, text, LLDP_C) == _m23(N1, 2, 1, LLDP_C) + _suffix(saved, N1, LLDP_C)


def test_r1_nxos_lldp_chassis_id_in_any_case(saved: Path) -> None:
    lost = _nx_lldp("System Name: sw2\n", "Eth1/1").replace("Vlan ID: 1\n", "")
    for chassis in ("chassis id:", "Chassis ID:"):
        text = lost + _nx_lldp("System Name: sw3\n", "Eth1/2").replace("Chassis id:", chassis)
        assert _cdp_error(saved, N1, text, LLDP_C).startswith(_m23(N1, 2, 1, LLDP_C).split(" A list")[0])


def test_x112_ios_lldp_entry_counted_by_its_chassis_id(saved: Path) -> None:
    tail = "\nTotal entries displayed: 1\n"
    no_local = _lldp_entry("Gi1/0/48", "edge-rt1").replace("Local Intf: Gi1/0/48\n", "") + tail
    assert _cdp_error(saved, R1, no_local, LLDP_C) == _m23(R1, 1, 0, LLDP_C) + _suffix(saved, R1, LLDP_C)
    cut = "------------------------------------------------\nLocal Intf: Gi1/0/48\n"
    assert _cdp_error(saved, R1, cut, LLDP_C) == _m23(R1, 1, 0, LLDP_C) + _suffix(saved, R1, LLDP_C)


def _m23a(d: Device, n: int, j: int, c: str) -> str:
    return (f"{d.name} answered '{c}' with a list that said {n} interfaces, and the known layout read {j} of them. "
            "A list read from it could lack interfaces, so no list is given. The whole answer is the .text of "
            f"s.show(\"{c}\") on a session from ssh(d).")


def test_x113_aireos_count_of_interfaces(saved: Path) -> None:  # PF85
    c = "show interface summary"
    two = WLC_IF.replace(".......... 1", ".......... 2")
    assert _if_error(saved, W1, two, c) == _m23a(W1, 2, 1, c) + _suffix(saved, W1, c)
    none = WLC_IF.replace(".......... 1", ".......... 3").replace(WLC_IF.splitlines()[-1] + "\n", "")
    assert _if_error(saved, W1, none, c) == _m23a(W1, 3, 0, c) + _suffix(saved, W1, c)
    no_count = WLC_IF.replace(WLC_IF.splitlines()[0] + "\n\n", "")
    assert [r.name for r in _ifs(saved, W1, no_count, c)] == ["management"]
    assert [r.name for r in _ifs(saved, W1, WLC_IF, c)] == ["management"]


def test_x114_oid_then_ip_names_the_oid_line(saved: Path) -> None:
    text = _lldp_entry("Gi1/0/48", "edge-rt1", "    OID:\n    IP: 192.0.2.31\n") + "\nTotal entries displayed: 1\n"
    n = text.splitlines().index("    OID:") + 1
    assert f"under the neighbour 'edge-rt1', line {n}: '    OID:'." in _cdp_error(saved, R1, text, LLDP_C)


def test_x115_oid_as_the_last_line(saved: Path) -> None:
    text = "------------------------------------------------\nLocal Intf: Gi1/0/48\nChassis id: 00aa.bb00.0201\n" \
           "System Name: edge-rt1\nManagement Addresses:\n    IP: 192.0.2.30\n    OID:\n"
    assert "under the neighbour 'edge-rt1', line 7: '    OID:'." in _cdp_error(saved, R1, text, LLDP_C)


def test_unnumbered_with_text_after_its_state_words(saved: Path) -> None:
    line = "mti6                 unnumbered      protocol-up/link-up/admin-up extra"
    text = NX_IF.replace("mti6                 unnumbered      protocol-up/link-up/admin-up", line)
    assert _if_error(saved, N1, text) == _m20("N1", 8, line, ", and 1 more", "M21") + _suffix(saved, N1, IF_C)


def test_lender_with_a_space_is_refused(saved: Path) -> None:
    text = NX_IF.replace("(loopback0)", "(loop back0)")
    assert _if_error(saved, N1, text) == _m20("N1", 8, "mti6                 unnumbered      protocol-up/link-up/"
                                              "admin-up", ", and 1 more", "M21") + _suffix(saved, N1, IF_C)


def test_nxos_vrf_line_and_header_with_no_row_is_an_empty_list(saved: Path) -> None:
    assert _ifs(saved, N1, "\n".join(NX_IF.splitlines()[:2]) + "\n") == []


def test_nxos_cdp_other_line_m24(saved: Path) -> None:
    text = _nx_entry("SW1", "    IPv4 Address: 192.0.2.11\n    Other: 00 11 22\n")
    n = text.splitlines().index("    Other: 00 11 22") + 1
    assert f"under the neighbour 'SW1', line {n}: '    Other: 00 11 22'." in _cdp_error(saved, N1, text)


def test_cdp_entry_with_an_empty_port_id_m23(saved: Path) -> None:
    text = CDP2.replace("Port ID (outgoing port): GigabitEthernet0/0/2", "Port ID (outgoing port): ")
    assert _cdp_error(saved, R1, text) == _m23(R1, 2, 1, CDP_C) + _suffix(saved, R1, CDP_C)


JUNOS_REAL = Path(__file__).parent / "junos_real"


@pytest.mark.parametrize("bad", ["lldp", "interfaces"])
def test_junos_m26_in_a_snapshot_ends_with_its_suffix(saved: Path, bad: str) -> None:
    routes = "show route active-path | display xml"
    lldp, terse = "show lldp neighbors detail | display xml", "show interfaces terse | display xml"
    _write(saved, SW1, routes, (JUNOS_REAL / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8"))
    _write(saved, SW1, lldp, "<rpc-reply><lldp-neighbors-information><lldp-neighbor-information><lldp-local-port-id>"
                             "ge-0/0/2</lldp-local-port-id></lldp-neighbor-information></lldp-neighbors-information>"
                             "</rpc-reply>" if bad == "lldp" else
                             "<rpc-reply><lldp-neighbors-information></lldp-neighbors-information></rpc-reply>")
    _write(saved, SW1, terse, "<rpc-reply><interface-information><physical-interface><admin-status>up</admin-status>"
                              "</physical-interface></interface-information></rpc-reply>")
    with pytest.raises(ValueError) as e:
        snapshot(SW1)
    c = lldp if bad == "lldp" else terse
    assert str(e.value).startswith(f"SW1 answered '{c}' with an entry that names nothing:")
    assert str(e.value).endswith(_suffix(saved, SW1, c))


# --- 91.5 R7: carriage returns before a line feed are one line end ---------------------------------

def _write_bytes(folder: Path, d: Device, command: str, data: bytes) -> str:
    f = folder / d.name / f"{device._slug(command)}.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)  # binary: text mode would change the line ends
    return f.read_bytes().decode("utf-8")


def test_x116_cdp_carriage_returns_make_no_blank_line(saved: Path) -> None:
    clean = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                         "Entry address(es): \n  IP address: 192.0.2.2\n  IPv6 address: FE80::1  (link-local)\n", 1)
    text = _write_bytes(saved, R1, CDP_C, clean.replace("  IP address: 192.0.2.2\n", "  IP address: 192.0.2.2\r\r\n",
                                                        1).encode("utf-8"))
    assert "\r\r\n" in text
    assert _plain(_whole_rows(Output(text, CDP_C, R1), "cdp", snap=True)) == _plain(_cdp(saved, R1, clean))


def test_pf86_a_true_blank_line_still_ends_a_block(saved: Path) -> None:
    text = _write_bytes(saved, R1, CDP_C, CDP2.replace(
        "Entry address(es): \n  IP address: 192.0.2.2\n",
        "Entry address(es): \n  IP address: 192.0.2.2\r\n\r\n  IP address: 192.0.2.7\n", 1).encode("utf-8"))
    with pytest.raises(ValueError, match="under the neighbour 'SW1.example.net', line 6: '  IP address: 192.0.2.7'."):
        _whole_rows(Output(text, CDP_C, R1), "cdp", snap=True)


def test_r7_interfaces_carriage_returns(saved: Path) -> None:
    un = "mti6                 unnumbered      protocol-up/link-up/admin-up\n"
    nx = _write_bytes(saved, N1, IF_C, NX_IF.replace(un, un[:-1] + "\r\r\n").encode("utf-8"))
    assert _plain(_interface_rows(Output(nx, IF_C, N1), snap=True)) == _plain(_ifs(saved, N1, NX_IF))
    ios = _write_bytes(saved, R1, IF_C, (IOS_IF + "junk\n").replace("\n", "\r\r\n").encode("utf-8"))
    with pytest.raises(ValueError, match="line 5: 'junk'"):
        _interface_rows(Output(ios, IF_C, R1), snap=True)



# --- 91.5 R8: a replay file gets the line ends of a live session -------------------------------------

R8_CASES = [b"a\r\r\nb\n", b"a\r\r\r\nb\n", b"a\r\nb\r\n", b"a\rb\n", b"a\n\rb\n", b"a\n\nb\n", b"a\r\r\r\r\nb\n",
            b"a\r\n\r\nb\r\n", b"a\nb"]


@pytest.mark.parametrize("data", R8_CASES)
def test_x117_replay_gives_the_line_ends_of_a_live_session(saved: Path, data: bytes) -> None:  # PF87
    from types import SimpleNamespace

    from netmiko.base_connection import BaseConnection
    _write_bytes(saved, R1, "show clock", data)
    with device.ssh(R1) as s:
        text = s.show("show clock").text
    live = BaseConnection.normalize_linefeeds(SimpleNamespace(RESPONSE_RETURN="\n"), data.decode())  # type: ignore[arg-type]
    assert text == live


def test_x117_examples(saved: Path) -> None:
    for data, want in ((b"a\r\r\nb\n", "a\nb\n"), (b"a\r\nb\r\n", "a\nb\n"), (b"a\rb\n", "a\nb\n"),
                       (b"a\n\nb\n", "a\n\nb\n")):
        _write_bytes(saved, R1, "show clock", data)
        with device.ssh(R1) as s:
            assert s.show("show clock").text == want


def test_x116_through_replay(saved: Path) -> None:
    clean = CDP2.replace("Entry address(es): \n  IP address: 192.0.2.2\n",
                         "Entry address(es): \n  IP address: 192.0.2.2\n  IPv6 address: FE80::1  (link-local)\n", 1)
    _write_bytes(saved, R1, CDP_C, clean.replace("  IP address: 192.0.2.2\n", "  IP address: 192.0.2.2\r\r\n",
                                                 1).encode("utf-8"))
    with device.ssh(R1) as s:
        rows = _whole_rows(s.show(CDP_C), "cdp", snap=True)
    assert _plain(rows) == _plain(_whole_rows(Output(clean, CDP_C, R1), "cdp", snap=True))



# --- 91.5 R9: NX-OS LLDP, each row with the port and chassis id of its own entry ---------------------

def _nx9(name_line: str, local: str, port: str = "Ethernet1/9", chassis: str = "00aa.bb00.0301",
         vlan: bool = True, mg: str = "192.0.2.40") -> str:
    return (f"Chassis id: {chassis}\nPort id: {port}\nLocal Port id: {local}\nPort Description: uplink\n"
            f"{name_line}System Description: Cisco Nexus\nTime remaining: 99 seconds\nSystem Capabilities: B, R\n"
            f"Enabled Capabilities: B, R\nManagement Address: {mg}\n" + ("Vlan ID: 1\n" if vlan else "") + "\n")


@pytest.mark.parametrize("b", [_nx9("", "Eth1/1", "Ethernet1/20", "00aa.bb00.0399", mg="192.0.2.41"),
                               _nx9("System Name: not advertised\n", "Eth1/1", "Ethernet1/20", mg="192.0.2.41")])
def test_x118_nxos_lldp_two_entries_on_one_local_port(saved: Path, b: str) -> None:  # PF88
    text = _nx9("System Name: ra\n", "Eth1/1", vlan=False) + b
    assert [(r.neighbor_name, r.local_interface, r.neighbor_interface) for r in Output(text, LLDP_C, N1).table()] == [
        ("ra", "Eth1/1", "Ethernet1/20")]
    assert _cdp_error(saved, N1, text, LLDP_C) == _m23(N1, 2, 1, LLDP_C) + _suffix(saved, N1, LLDP_C)


def test_r1_rows_matched_in_entry_order(saved: Path) -> None:
    text = (_nx9("System Name: ra\n", "Eth1/1", vlan=False) + _nx9("", "Eth1/2", "Ethernet1/7")
            + _nx9("System Name: rc\n", "Eth1/2", "Ethernet1/7"))
    assert _cdp_error(saved, N1, text, LLDP_C) == _m23(N1, 3, 2, LLDP_C) + _suffix(saved, N1, LLDP_C)


def test_r1_a_row_that_matches_none_moves_nothing(saved: Path) -> None:  # C with its own port and chassis id
    text = (_nx9("System Name: ra\n", "Eth1/1", vlan=False) + _nx9("", "Eth1/2", "Ethernet1/7", "00aa.bb00.0302")
            + _nx9("System Name: rc\n", "Eth1/2", "Ethernet1/8", "00aa.bb00.0303"))
    assert _cdp_error(saved, N1, text, LLDP_C) == _m23(N1, 3, 2, LLDP_C) + _suffix(saved, N1, LLDP_C)


def test_r1_two_different_local_port_lines(saved: Path) -> None:
    text = _nx9("System Name: ra\n", "Eth1/1").replace("Local Port id: Eth1/1\n",
                                                        "Local Port id: Eth1/1\nLocal Port id: Eth1/2\n")
    assert _cdp_error(saved, N1, text, LLDP_C) == _m23(N1, 1, 0, LLDP_C) + _suffix(saved, N1, LLDP_C)
